#!/usr/bin/env python3
"""Explorador local de solo lectura para dispositivos Tuya / Smart Life.

La capa de transporte rechaza cualquier trama que no sea consulta, latido o
negociación de sesión, así que esta herramienta no puede cambiar el dispositivo.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import getpass
import json
import math
import os
import plistlib
import queue
import select
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import tinytuya
from tinytuya.core import command_types as CT

RAIZ = Path(__file__).resolve().parent
SECRETOS = RAIZ / "secretos"
FICHERO = SECRETOS / "dispositivo.json"
CAPTURAS = RAIZ / "capturas"
SESION = SECRETOS / "sesion.json"  # token de TODA la cuenta; solo lo usa `vigilar`
ETIQUETA = "com.thermo.vigilar"
CLAVES_WEB = SECRETOS / "web.json"  # huellas de los móviles emparejados
UBICACION = RAIZ / "ubicacion.local.json"  # municipio para el tiempo exterior
TARIFA = RAIZ / "tarifa.local.json"  # precios y lecturas de contador; no se versiona
MARGEN_S = 60  # tras un evento, la consulta no pisa ese valor
HUECO_S = 90  # salto de reloj que delata una suspensión del equipo
AGENTES = Path.home() / "Library" / "LaunchAgents"
VERSIONES = (3.3, 3.4, 3.5, 3.1)
PERMITIDOS = frozenset({
    CT.DP_QUERY, CT.DP_QUERY_NEW, CT.HEART_BEAT,
    CT.SESS_KEY_NEG_START, CT.SESS_KEY_NEG_FINISH,
})
# Identificadores públicos del inicio de sesión por QR de Home Assistant.
HA_CLIENTE = "HA_3y9q4ak7g4ephrvke"
HA_ESQUEMA = "haauthorize"
POST_PERMITIDOS = frozenset({
    "/v1.0/m/life/ha/access/config",   # credenciales del canal de eventos
    "/v1.0/m/token/terminal/expire",   # cierre de sesión
})
GUION = (
    "sube la consigna un paso en el termostato",
    "baja la consigna un paso en el termostato",
    "sube la consigna 3 grados por encima de la temperatura actual (encenderá la calefacción)",
    "vuelve a la consigna de antes",
    "cambia de modo con el botón del termostato",
    "vuelve al modo anterior",
    "apaga el termostato",
    "enciéndelo",
    "activa el bloqueo infantil",
    "desactiva el bloqueo infantil",
    "cambia la consigna desde la app Smart Life y devuélvela a su valor",
)


class EscrituraBloqueada(RuntimeError):
    pass


class DispositivoSoloLectura(tinytuya.Device):
    """Device de TinyTuya que se niega a emitir órdenes (CONTROL, CONTROL_NEW...)."""

    @staticmethod
    def _exigir_lectura(cmd):
        if cmd not in PERMITIDOS:
            raise EscrituraBloqueada(f"Comando Tuya {cmd} bloqueado: solo lectura")

    def generate_payload(self, command, *args, **kwargs):
        self._exigir_lectura(command)  # falla de forma visible para quien llama
        return super().generate_payload(command, *args, **kwargs)

    def _encode_message(self, msg):
        self._exigir_lectura(msg.cmd)  # última barrera: TinyTuya captura excepciones más arriba
        return super()._encode_message(msg)


def ocultar(valor) -> str:
    texto = str(valor or "")
    return f"{texto[:4]}…{texto[-2:]}" if len(texto) > 8 else "…"


def ahora() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def guardar_secreto(datos: dict, ruta: Path | None = None) -> None:
    ruta = ruta or FICHERO
    SECRETOS.mkdir(mode=0o700, exist_ok=True)
    os.chmod(SECRETOS, 0o700)
    temporal = ruta.with_suffix(".tmp")  # sustitución atómica: nunca queda a medias
    fd = os.open(temporal, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.chmod(temporal, 0o600)
    os.replace(temporal, ruta)


def cargar() -> dict:
    if not FICHERO.exists():
        sys.exit("Faltan las credenciales locales: ejecuta antes `credenciales`.")
    return json.loads(FICHERO.read_text(encoding="utf-8"))


def _json(valor):
    if isinstance(valor, str):
        try:
            return json.loads(valor)
        except ValueError:
            return valor
    return valor


def esquema(dev) -> dict:
    """Une dpId, código, tipo, rango y permiso de escritura que declara el fabricante."""
    funciones = getattr(dev, "function", None) or {}
    rangos = getattr(dev, "status_range", None) or {}
    salida, vistos = {}, set()
    for dp, regla in (getattr(dev, "local_strategy", None) or {}).items():
        codigo = regla["status_code"]
        cfg = regla.get("config_item", {})
        vistos.add(codigo)
        salida[str(dp)] = {
            "codigo": codigo, "tipo": cfg.get("valueType"),
            "rango": _json(cfg.get("valueDesc")), "escribible_declarado": codigo in funciones,
        }
    for codigo in sorted((set(funciones) | set(rangos)) - vistos):
        d = rangos.get(codigo) or funciones[codigo]
        salida[f"?{codigo}"] = {  # el fabricante lo declara pero sin dpId local
            "codigo": codigo, "tipo": d.type, "rango": _json(d.values),
            "escribible_declarado": codigo in funciones,
        }
    return salida


def interpretar(dp: str, valor, esq: dict) -> dict:
    info = esq.get(str(dp), {})
    rango = info.get("rango")
    fila = {"dp": str(dp), "codigo": info.get("codigo"), "valor": valor,
            "tipo": info.get("tipo") or type(valor).__name__, "unidad": None,
            "escalado": None, "escribible_declarado": info.get("escribible_declarado")}
    if isinstance(rango, dict):
        fila["unidad"] = rango.get("unit") or None
        escala = rango.get("scale")
        if isinstance(valor, (int, float)) and not isinstance(valor, bool) and escala is not None:
            fila["escalado"] = valor / 10 ** int(escala)
    return fila


def diferencias(antes: dict, despues: dict) -> dict:
    return {k: [antes.get(k), v] for k, v in despues.items() if antes.get(k) != v or k not in antes}


def correlacionar(eventos: list[dict], ventana: float) -> list[dict]:
    """Asigna a cada marca los cambios posteriores, hasta la ventana o la marca siguiente."""
    marcas = [e for e in eventos if e["clase"] == "marca"]
    cambios = [e for e in eventos if e["clase"] == "cambio"]
    salida = []
    for i, m in enumerate(marcas):
        fin = m["mono"] + ventana
        if i + 1 < len(marcas):
            fin = min(fin, marcas[i + 1]["mono"])
        salida.append({"accion": m["texto"], "cambios": [
            {"retardo_s": round(c["mono"] - m["mono"], 2), "origen": c["origen"], "dps": c["dps"]}
            for c in cambios if m["mono"] <= c["mono"] < fin]})
    return salida


def buscar(max_s: int = 18) -> dict:
    return tinytuya.deviceScan(verbose=False, maxretry=max_s, color=False, poll=False)


def cmd_escanear(args) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            s.sendto(b"\0", ("255.255.255.255", 7000))
        except OSError as e:
            if e.errno in (errno.EHOSTUNREACH, errno.EPERM):
                print(f"El sistema rechaza el tráfico local ({e}). Un resultado vacío no será concluyente.")
                return 2
            raise
    encontrados = buscar(args.segundos)
    for ip, d in encontrados.items():
        print(json.dumps({"ip": ip, "id": ocultar(d.get("gwId") or d.get("id")),
                          "version": d.get("version"), "producto": d.get("productKey")}, ensure_ascii=False))
    print(f"{len(encontrados)} dispositivo(s) Tuya anunciándose en la red.")
    return 0


def solo_lectura(gestor):
    """Bloquea en la API de la nube todo lo que no sea consultar, suscribirse o cerrar sesión."""
    api = gestor.customer_api
    post = api.post

    def post_vigilado(path, *a, **k):
        if path not in POST_PERMITIDOS:
            raise EscrituraBloqueada(f"POST {path} bloqueado: solo lectura")
        return post(path, *a, **k)

    def prohibido(path, *a, **k):
        raise EscrituraBloqueada(f"Petición de escritura a {path} bloqueada")

    api.post, api.put, api.delete = post_vigilado, prohibido, prohibido
    return gestor


def entrar_con_qr() -> tuple[str, dict]:
    """Inicio de sesión por QR de Smart Life. Devuelve (código de usuario, datos de sesión)."""
    from qrcode import QRCode
    from tuya_sharing import LoginControl

    print("En Smart Life: Yo > Ajustes > Cuenta y seguridad > Código de usuario.")
    usuario = getpass.getpass("Código de usuario (no se muestra): ").strip()
    login = LoginControl()
    r = login.qr_code(HA_CLIENTE, HA_ESQUEMA, usuario)
    if not r.get("success"):
        sys.exit(f"Tuya rechazó la petición: {r.get('code')} {r.get('msg')}")
    token = r["result"]["qrcode"]
    qr = QRCode(border=2)
    qr.add_data("tuyaSmart--qrLogin?token=" + token)
    qr.print_ascii(invert=True)
    print("Escanéalo con el lector de Smart Life y confirma. Espero 2 minutos.")
    limite = time.monotonic() + 120
    while time.monotonic() < limite:
        ok, info = login.login_result(token, HA_CLIENTE, usuario)
        if ok:
            return usuario, info
        time.sleep(3)
    sys.exit("El QR ha caducado sin confirmarse. Vuelve a ejecutar el comando.")


def crear_gestor(sesion: dict, oyente=None):
    """Manager del SDK ya limitado a solo lectura."""
    from tuya_sharing import Manager

    return solo_lectura(Manager(
        HA_CLIENTE, sesion["usuario"], sesion["terminal_id"], sesion["endpoint"],
        dict(sesion["token"]), oyente))


def datos_de_sesion(usuario: str, info: dict) -> dict:
    return {
        "usuario": usuario, "terminal_id": info["terminal_id"], "endpoint": info["endpoint"],
        "token": {k: info[k] for k in ("t", "uid", "expire_time", "access_token", "refresh_token")},
    }


@contextlib.contextmanager
def sesion_nube():
    """Sesión efímera por QR. No guarda el token y la cierra al salir."""
    usuario, info = entrar_con_qr()
    gestor = crear_gestor(datos_de_sesion(usuario, info))
    try:
        gestor.update_device_cache()
        yield gestor
    finally:
        if gestor.mq:
            gestor.mq.stop()
        try:
            gestor.user_repository.unload(info["terminal_id"])
            print("Sesión de Tuya cerrada; no se ha guardado ningún token de la cuenta.")
        except Exception as e:  # el cierre remoto no debe ocultar el resultado
            print(f"No pude cerrar la sesión remota ({type(e).__name__}); caduca sola.")


class GuardarToken:
    """El SDK llama aquí al renovar el token; sin persistirlo la sesión guardada moriría."""

    def __init__(self, sesion: dict):
        self.sesion = sesion

    def update_token(self, token_info: dict) -> None:
        self.sesion["token"] = dict(token_info)
        guardar_secreto(self.sesion, SESION)


def cargar_sesion() -> dict:
    if not SESION.exists():
        sys.exit("No hay sesión guardada: ejecuta antes `vincular`.")
    return json.loads(SESION.read_text(encoding="utf-8"))


def cmd_vincular(args) -> int:
    usuario, info = entrar_con_qr()
    guardar_secreto(datos_de_sesion(usuario, info), SESION)
    print(f"Sesión guardada en {SESION} (permisos 600). Da acceso a toda la cuenta.")
    print("Para cerrarla y borrarla: `desvincular`.")
    return 0


def cmd_desvincular(args) -> int:
    sesion = cargar_sesion()
    try:
        crear_gestor(sesion, GuardarToken(sesion)).user_repository.unload(sesion["terminal_id"])
        print("Sesión cerrada en Tuya.")
    except Exception as e:
        print(f"No pude cerrar la sesión remota ({type(e).__name__}); revócala desde Smart Life.")
    SESION.unlink()
    print("Token borrado de este equipo.")
    return 0


def aplicar_mensaje(estado: dict, m: dict, esq: dict) -> None:
    """Actualiza el estado actual con un mensaje de la nube (datapoints por dpId o código)."""
    estado["consultado"] = ahora()
    if m["aviso"] in ("online", "offline"):
        estado["en_linea"] = m["aviso"] == "online"
        if not estado["en_linea"]:
            olvidar_demanda(estado)
    for clave, valor in m["dps"].items():
        estado["dato"], estado["en_linea"] = estado["consultado"], True
        codigo = (esq.get(clave) or {}).get("codigo", clave)
        if clave == "19":
            if estado.get("demanda") != valor:
                estado["demanda"], estado["demanda_desde"] = valor, estado["consultado"]
        elif not str(codigo).isdigit():
            estado["valores"][codigo] = valor


def olvidar_demanda(estado: dict) -> None:
    """Tras un hueco de escucha puede haberse perdido el cambio: mejor no saberlo que inventarlo."""
    estado["demanda"] = estado["demanda_desde"] = None


def aplicar_consulta(estado: dict, status: dict, en_linea, recientes: dict, mono: float) -> None:
    """La consulta manda, salvo en lo que un evento acaba de cambiar (puede venir cacheada)."""
    estado["valores"].update({k: v for k, v in status.items() if mono - recientes.get(k, -1e9) >= MARGEN_S})
    if en_linea is not None:
        estado["en_linea"] = en_linea
    if estado["en_linea"] is False:
        olvidar_demanda(estado)
    estado["consultado"] = ahora()


def publicar_estado(estado: dict) -> None:
    """Sustitución atómica de capturas/estado.json, que lee el panel web."""
    temporal = CAPTURAS / "estado.tmp"
    CAPTURAS.mkdir(mode=0o700, exist_ok=True)
    temporal.write_text(json.dumps(estado, ensure_ascii=False), encoding="utf-8")
    os.replace(temporal, CAPTURAS / "estado.json")


def cmd_lectura(args) -> int:
    """Apunta una lectura del contador de gas (m³) para medir el consumo real."""
    if not TARIFA.exists():
        sys.exit("Falta tarifa.local.json: copia tarifa.ejemplo.json y pon tus precios.")
    tarifa = json.loads(TARIFA.read_text(encoding="utf-8"))
    lecturas = tarifa.setdefault("lecturas", [])
    if not math.isfinite(args.m3) or args.m3 < 0:
        sys.exit("La lectura tiene que ser un número positivo.")
    if lecturas:
        ultima_t, ultima_m3 = max(lecturas, key=lambda x: x[1])
        dias = (datetime.now().astimezone() - datetime.fromisoformat(ultima_t)).total_seconds() / 86400
        if args.m3 > ultima_m3 + 50 + 30 * dias:  # más de 30 m³/día no es una casa
            sys.exit("La lectura sube demasiado; revisa la cifra.")
    if lecturas and args.m3 < max(m for _, m in lecturas):
        sys.exit("La lectura es menor que la anterior; revisa la cifra.")
    lecturas.append([ahora(), args.m3])
    TARIFA.write_text(json.dumps(tarifa, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Lectura {args.m3} m³ anotada ({len(lecturas)} en total).")
    return 0


def cmd_ubicacion(args) -> int:
    """Guarda el municipio para consultar el tiempo exterior en Open-Meteo."""
    import ahorro

    try:
        sitio = ahorro.localizar(args.municipio)
    except LookupError:
        sys.exit("No encuentro ese municipio.")
    except (OSError, ValueError):
        sys.exit("No puedo consultar Open-Meteo; comprueba la conexión.")
    UBICACION.write_text(json.dumps(sitio, ensure_ascii=False), encoding="utf-8")
    print(f"Guardado: {sitio['nombre']}.")
    return 0


def cmd_web(args) -> int:
    import uvicorn

    import acceso
    from panel import crear_app

    if args.sin_cifrado and not args.solo_local:
        sys.exit("--sin-cifrado solo se permite con --solo-local.")
    ip = None if args.solo_local else acceso.ip_local()
    nombre = None if args.solo_local else acceso.nombre_red()
    tls, cert = {}, None
    if not args.sin_cifrado:
        cert, clave = acceso.certificado(SECRETOS, ip, nombre)
        tls = {"ssl_certfile": str(cert), "ssl_keyfile": str(clave)}
        print(f"Huella del certificado (SHA-256): {acceso.huella_certificado(cert)}", flush=True)
    esquema_url = "http" if args.sin_cifrado else "https"
    for destino in filter(None, (nombre, ip)):
        print(f"Desde el móvil (misma wifi): {esquema_url}://{destino}:{args.puerto}", flush=True)
    print(f"En este equipo: {esquema_url}://localhost:{args.puerto}", flush=True)
    print("Para dar acceso a un móvil, en otra pestaña: thermo_cli.py emparejar", flush=True)
    uvicorn.run(crear_app(CAPTURAS / "estado.json", args.demo, TARIFA, UBICACION, CLAVES_WEB, cert, nombre or ip),
                host="127.0.0.1" if args.solo_local else "0.0.0.0", port=args.puerto, log_level="warning", **tls)
    return 0


def cmd_emparejar(args) -> int:
    """Muestra un QR de un solo uso (5 minutos) para dar acceso a un móvil."""
    from qrcode import QRCode

    import acceso

    ip = acceso.ip_local()
    if not ip:
        sys.exit("Sin red local.")
    nombre = acceso.nombre_red()
    cert, _ = acceso.certificado(SECRETOS, ip, nombre)
    print(f"Huella del certificado (SHA-256): {acceso.huella_certificado(cert)}")
    codigo = acceso.nuevo_codigo(CLAVES_WEB)
    qr = QRCode(border=2)
    qr.add_data(f"https://{nombre or ip}:{args.puerto}/entrar#{codigo}")
    qr.print_ascii(invert=True)
    print("Escanéalo con la cámara del móvil (misma wifi). Sirve una vez y caduca en 5 minutos.")
    print(f"Código, por si quieres pegarlo a mano: {codigo}")
    return 0


def cmd_revocar(args) -> int:
    import acceso

    print(f"Acceso retirado a {acceso.revocar(CLAVES_WEB)} dispositivo(s).")
    return 0


def cmd_vigilar(args) -> int:
    """Escucha continua con la sesión guardada. Solo anota cambios y avisos."""
    datos, sesion = cargar(), cargar_sesion()
    gestor = crear_gestor(sesion, GuardarToken(sesion))
    cola: queue.Queue = queue.Queue()

    def anotar(**e):
        e = {"t": ahora(), **e}
        CAPTURAS.mkdir(mode=0o700, exist_ok=True)
        with (CAPTURAS / f"vigilancia-{datetime.now():%Y%m%d}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
        print(e, flush=True)

    try:
        gestor.update_device_cache()
        d = gestor.device_map.get(datos["id"])
        if d is None:
            sys.exit("El termostato guardado ya no está en la cuenta. Repite `credenciales`.")
        d.set_up = True
        gestor.refresh_mq()
        gestor.mq.add_message_listener(lambda m: cola.put(extraer_informe(m, d.id)))
        previo_nube, previo_dp = dict(d.status), {}
        anotar(clase="inicial", dps=previo_nube)
        esq = datos.get("esquema") or {}
        # La demanda empieza desconocida: pudo cambiar mientras no se escuchaba.
        estado = {"valores": dict(previo_nube), "demanda": None, "demanda_desde": None,
                  "en_linea": getattr(d, "online", None), "dato": None, "consultado": ahora()}
        recientes: dict = {}  # código -> instante del último evento
        reloj = time.time()
        publicar_estado(estado)

        inicio = sondeo = time.monotonic()
        while not args.segundos or time.monotonic() - inicio < args.segundos:
            try:
                m = cola.get(timeout=1)
            except queue.Empty:
                m = None
            if time.time() - reloj > HUECO_S:  # el Mac ha dormido: monotonic() no lo ve
                olvidar_demanda(estado)
                sondeo = time.monotonic() - args.sondeo
            reloj = time.time()
            if m:
                aplicar_mensaje(estado, m, esq)
                for clave in m["dps"]:
                    recientes[(esq.get(clave) or {}).get("codigo", clave)] = time.monotonic()
                publicar_estado(estado)
            if m and m["dps"]:
                cambios = diferencias(previo_dp, m["dps"])
                previo_dp.update(m["dps"])
                if cambios:
                    anotar(clase="cambio", origen="evento", dps=cambios)
            elif m and m["aviso"]:
                anotar(clase="aviso", aviso=m["aviso"])
            if time.monotonic() - sondeo >= args.sondeo:
                sondeo = time.monotonic()
                try:
                    consulta = gestor.device_repository.query_devices_by_ids([d.id])[0]
                except Exception as e:
                    anotar(clase="error", detalle=type(e).__name__)
                    olvidar_demanda(estado)
                    publicar_estado(estado)
                    continue
                anotar(clase="latido")  # deja constancia de que se estaba escuchando
                if estado["en_linea"] is not False and getattr(consulta, "online", None) is False:
                    anotar(clase="aviso", aviso="offline")  # el aviso por eventos puede perderse
                nuevo = consulta.status
                aplicar_consulta(estado, nuevo, getattr(consulta, "online", None), recientes, time.monotonic())
                publicar_estado(estado)
                cambios = diferencias(previo_nube, nuevo)
                previo_nube = dict(nuevo)
                if cambios:
                    anotar(clase="cambio", origen="sondeo", dps=cambios)
    except KeyboardInterrupt:
        pass
    finally:
        if gestor.mq:
            gestor.mq.stop()  # la sesión guardada no se cierra
    return 0


def cmd_servicio(args) -> int:
    """Instala o quita el agente de launchd que mantiene `vigilar` en marcha."""
    plist = AGENTES / f"{ETIQUETA}.plist"
    dominio = f"gui/{os.getuid()}"
    parar = ["launchctl", "bootout", f"{dominio}/{ETIQUETA}"]
    if args.accion == "quitar":
        subprocess.run(parar, capture_output=True)
        plist.unlink(missing_ok=True)
        print("Servicio quitado.")
        return 0
    cargar(), cargar_sesion()
    CAPTURAS.mkdir(mode=0o700, exist_ok=True)
    registro = str(CAPTURAS / "servicio.log")
    AGENTES.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps({
        "Label": ETIQUETA,
        # -s: sin suspensión mientras esté enchufado; con batería no tiene efecto.
        "ProgramArguments": ["/usr/bin/caffeinate", "-s", sys.executable, str(RAIZ / "thermo_cli.py"), "vigilar"],
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 300,
        "StandardOutPath": registro, "StandardErrorPath": registro,
    }))
    subprocess.run(parar, capture_output=True)
    for _ in range(10):  # bootout es asíncrono: el primer intento puede fallar
        r = subprocess.run(["launchctl", "bootstrap", dominio, str(plist)], capture_output=True, text=True)
        if not r.returncode:
            break
        time.sleep(1)
    if r.returncode:
        sys.exit(f"launchctl falló: {r.stderr.strip()}")
    print(f"Servicio en marcha. Registro: {registro}")
    return 0


def cmd_credenciales(args) -> int:
    with sesion_nube() as gestor:
        lista = list(gestor.device_map.values())
        if not lista:
            sys.exit("La cuenta no devuelve dispositivos.")
        for i, d in enumerate(lista, 1):
            print(f"{i}. {d.name} | {d.product_name} | categoría {d.category} | {'en línea' if d.online else 'sin conexión'}")
        d = lista[int(input("Número del termostato: ")) - 1]
        guardar_secreto({
            "id": d.id, "local_key": d.local_key, "nombre": d.name, "producto": d.product_name,
            "product_id": d.product_id, "categoria": d.category, "soporte_local": d.support_local,
            "esquema": esquema(d), "estado_nube": d.status, "obtenido": ahora(),
        })
        print(f"Guardado solo ese dispositivo en {FICHERO} (permisos 600).")
    return 0


def puerto_abierto(ip: str) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((ip, 6668)) == 0


def extraer_informe(msg: dict, dev_id: str) -> dict | None:
    """Reduce un mensaje de la nube a sus datapoints, sin identificadores."""
    datos = msg.get("data") or {}
    biz = datos.get("bizData") or {}
    if dev_id not in (datos.get("devId"), biz.get("devId")):
        return None
    dps = {}
    for x in datos.get("status") or []:
        clave = x.get("dpId", x.get("code"))
        if clave is None:  # formato antiguo: {"<dpId>": valor, "code": ..}
            clave = next((k for k in x if str(k).isdigit()), None)
        if clave is not None:
            dps[str(clave)] = x.get("value", x.get(clave))
    return {"protocolo": msg.get("protocol"), "dps": dps, "aviso": datos.get("bizCode")}


def toca_avanzar(ahora_s: float, marca: float, cambio: float | None) -> bool:
    """Siguiente acción: 8 s de calma tras un cambio, o 60 s sin nada."""
    return ahora_s - marca >= 60 if cambio is None else ahora_s - cambio >= 8


def cmd_escuchar_nube(args) -> int:
    datos = cargar()
    ip = args.ip or datos.get("ip")
    cola: queue.Queue = queue.Queue()
    CAPTURAS.mkdir(exist_ok=True)
    ruta = CAPTURAS / f"nube-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    with sesion_nube() as gestor, ruta.open("w", encoding="utf-8") as f:
        d = gestor.device_map.get(datos["id"])
        if d is None:
            sys.exit("El termostato guardado ya no está en la cuenta. Repite `credenciales`.")

        def anotar(**e):
            e = {"t": ahora(), "mono": time.monotonic(), **e}
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.flush()
            print("  ·", {k: v for k, v in e.items() if k not in ("mono", "t")})

        d.set_up = True  # sin esto el SDK no se suscribe al dispositivo
        gestor.refresh_mq()
        gestor.mq.add_message_listener(lambda m: cola.put(extraer_informe(m, d.id)))
        previo_nube, previo_dp = dict(d.status), {}
        anotar(clase="inicial", dps=previo_nube)

        paso, abierto = -1, None
        sondeo = puerto = None
        marca = time.monotonic()
        cambio = None

        def siguiente():
            nonlocal paso, marca, cambio
            paso, marca, cambio = paso + 1, time.monotonic(), None
            if paso < len(GUION):
                anotar(clase="marca", texto=GUION[paso])
                print(f"\n>>> HAZ AHORA ({paso + 1}/{len(GUION)}): {GUION[paso]}")

        print("\nNo pulses nada: paso a la siguiente acción cuando llega el cambio (o a los 60 s).")
        print("Intro = saltar una acción que no puedas hacer. q e Intro = terminar.")
        siguiente()
        inicio = time.monotonic()
        try:
            while paso < len(GUION) and (not args.segundos or time.monotonic() - inicio < args.segundos):
                if select.select([sys.stdin], [], [], 0.2)[0]:
                    linea = sys.stdin.readline()
                    if linea.strip() == "q":
                        break
                    if linea.strip():
                        anotar(clase="marca", texto=linea.strip())
                    elif linea and sys.stdin.isatty():
                        siguiente()
                while not cola.empty():
                    m = cola.get()
                    if m is None:
                        continue
                    if m["dps"]:
                        cambios = diferencias(previo_dp, m["dps"])
                        previo_dp.update(m["dps"])
                        anotar(clase="cambio" if cambios else "repetido", origen="evento", dps=cambios or m["dps"])
                        cambio = time.monotonic()
                    else:
                        anotar(clase="aviso", protocolo=m["protocolo"], aviso=m["aviso"])
                t = time.monotonic()
                if sondeo is None or t - sondeo >= 30:
                    sondeo = t
                    try:
                        nuevo = gestor.device_repository.query_devices_by_ids([d.id])[0].status
                    except Exception as e:
                        anotar(clase="error", detalle=type(e).__name__)
                    else:
                        cambios = diferencias(previo_nube, nuevo)
                        previo_nube = dict(nuevo)
                        if cambios:
                            anotar(clase="cambio", origen="sondeo", dps=cambios)
                            cambio = time.monotonic()
                if toca_avanzar(time.monotonic(), marca, cambio):
                    if cambio is None:
                        print("    No ha llegado ningún cambio de esta acción.")
                    siguiente()
                if ip and (puerto is None or t - puerto >= 3):
                    puerto = t
                    estado = puerto_abierto(ip)
                    if estado != abierto:
                        abierto = estado
                        anotar(clase="puerto_local", abierto=estado)
        except KeyboardInterrupt:
            pass
    print(f"Captura: {ruta}")
    return 0


def cmd_ficha(args) -> int:
    datos = cargar()
    visibles = ("nombre", "producto", "product_id", "categoria", "soporte_local", "version", "esquema", "estado_nube", "obtenido")
    print(json.dumps({k: datos.get(k) for k in visibles}, ensure_ascii=False, indent=2))
    return 0


def abrir(datos: dict, version: float, persistente=False) -> DispositivoSoloLectura:
    d = DispositivoSoloLectura(datos["id"], datos["ip"], datos["local_key"], version=version,
                               persist=persistente, connection_timeout=5,
                               connection_retry_limit=1, connection_retry_delay=1)
    d.disabledetect = True  # el modo device22 consulta mediante CONTROL_NEW
    return d


def localizar(datos: dict, ip: str | None = None) -> dict:
    if ip:
        datos["ip"] = ip
    if not datos.get("ip") or not datos.get("version"):
        for dir_ip, d in buscar().items():
            if (d.get("gwId") or d.get("id")) == datos["id"]:
                datos["ip"] = dir_ip
                datos["version"] = float(d["version"])
    if not datos.get("ip"):
        sys.exit("No encuentro el termostato en la red. Prueba con --ip.")
    return datos


def conectar(datos: dict, persistente=False):
    errores = {}
    orden = [datos["version"]] if datos.get("version") else []
    for v in orden + [x for x in VERSIONES if x not in orden]:
        d = abrir(datos, v, persistente)
        r = d.status()
        if isinstance(r, dict) and r.get("dps"):
            datos["version"] = v
            guardar_secreto(datos)
            return d, r["dps"]
        errores[v] = (r or {}).get("Error", "sin respuesta") if isinstance(r, dict) or r is None else str(r)
        d.close()
    sys.exit(f"Sin lectura con ninguna versión: {json.dumps(errores, ensure_ascii=False)}")


def cmd_leer(args) -> int:
    datos = localizar(cargar(), args.ip)
    d, dps = conectar(datos)
    d.close()
    esq = datos.get("esquema", {})
    filas = [interpretar(k, dps[k], esq) for k in sorted(dps, key=int)]
    ausentes = {k: v for k, v in esq.items() if k not in dps}
    print(json.dumps({"ip": datos["ip"], "protocolo": datos["version"], "producto": datos.get("producto"),
                      "categoria": datos.get("categoria"), "momento": ahora(), "datapoints": filas,
                      "declarados_sin_valor_local": ausentes}, ensure_ascii=False, indent=2))
    return 0


def cmd_escuchar(args) -> int:
    datos = localizar(cargar(), args.ip)
    d, previo = conectar(datos, persistente=True)
    d.set_socketTimeout(1)
    CAPTURAS.mkdir(exist_ok=True)
    ruta = CAPTURAS / f"{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    print(f"Escuchando (protocolo {datos['version']}). Escribe la acción y pulsa Intro JUSTO ANTES de hacerla. Ctrl+C termina.")
    inicio = latido = sondeo = time.monotonic()
    teclado = True
    with ruta.open("w", encoding="utf-8") as f:
        def anotar(**e):
            e = {"t": ahora(), "mono": time.monotonic(), **e}
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
            f.flush()
            print({k: v for k, v in e.items() if k != "mono"})
        anotar(clase="inicial", dps=previo)
        try:
            while not args.segundos or time.monotonic() - inicio < args.segundos:
                if teclado and select.select([sys.stdin], [], [], 0)[0]:
                    linea = sys.stdin.readline()
                    teclado = bool(linea)
                    if linea.strip():
                        anotar(clase="marca", texto=linea.strip())
                origen, r = "evento", d.receive()
                t = time.monotonic()
                if not r and args.sondeo and t - sondeo >= args.sondeo:
                    origen, r, sondeo = "sondeo", d.status(), t
                elif t - latido >= 9:
                    d.heartbeat(nowait=True)
                    latido = t
                if isinstance(r, dict) and r.get("dps"):
                    cambios = diferencias(previo, r["dps"])
                    previo = {**previo, **r["dps"]}
                    if cambios:
                        anotar(clase="cambio", origen=origen, dps=cambios)
                    elif origen == "evento":
                        anotar(clase="repetido", origen=origen, dps=r["dps"])
                elif isinstance(r, dict) and r.get("Err") and r["Err"] != "904":
                    anotar(clase="error", detalle=r.get("Error"))
                    time.sleep(2)
        except KeyboardInterrupt:
            pass
        finally:
            d.close()
    print(f"Captura: {ruta}")
    return 0


def cmd_correlacionar(args) -> int:
    eventos = [json.loads(x) for x in Path(args.captura).read_text(encoding="utf-8").splitlines()]
    print(json.dumps(correlacionar(eventos, args.ventana), ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True)
    c = s.add_parser("escanear", help="busca dispositivos Tuya en la red (sin credenciales)")
    c.add_argument("--segundos", type=int, default=18)
    c.set_defaults(f=cmd_escanear)
    c = s.add_parser("credenciales", help="obtiene la clave local con un QR de Smart Life")
    c.set_defaults(f=cmd_credenciales)
    c = s.add_parser("escuchar-nube", help="eventos en tiempo real por la nube de Tuya (nuevo QR)")
    c.add_argument("--ip", help="vigila además si el puerto local se abre")
    c.add_argument("--segundos", type=int, default=0)
    c.set_defaults(f=cmd_escuchar_nube)
    c = s.add_parser("vincular", help="guarda la sesión de Tuya para escuchar de forma continua (QR)")
    c.set_defaults(f=cmd_vincular)
    c = s.add_parser("desvincular", help="cierra la sesión guardada y borra el token")
    c.set_defaults(f=cmd_desvincular)
    c = s.add_parser("vigilar", help="escucha continua con la sesión guardada")
    c.add_argument("--segundos", type=int, default=0)
    c.add_argument("--sondeo", type=int, default=300, help="segundos entre consultas de respaldo")
    c.set_defaults(f=cmd_vigilar)
    c = s.add_parser("servicio", help="deja `vigilar` en marcha al iniciar sesión en el Mac")
    c.add_argument("accion", choices=("instalar", "quitar"))
    c.set_defaults(f=cmd_servicio)
    c = s.add_parser("web", help="panel de solo lectura para el navegador y el móvil")
    c.add_argument("--demo", action="store_true", help="datos inventados, sin termostato")
    c.add_argument("--puerto", type=int, default=8000)
    c.add_argument("--solo-local", action="store_true", help="no lo abre a la red local")
    c.add_argument("--sin-cifrado", action="store_true", help="HTTP, solo junto a --solo-local")
    c.set_defaults(f=cmd_web)
    c = s.add_parser("emparejar", help="QR para dar acceso a un móvil")
    c.add_argument("--puerto", type=int, default=8000)
    c.set_defaults(f=cmd_emparejar)
    c = s.add_parser("revocar", help="retira el acceso a todos los móviles")
    c.set_defaults(f=cmd_revocar)
    c = s.add_parser("lectura", help="anota una lectura del contador de gas en m3")
    c.add_argument("m3", type=float)
    c.set_defaults(f=cmd_lectura)
    c = s.add_parser("ubicacion", help="municipio para el tiempo exterior")
    c.add_argument("municipio")
    c.set_defaults(f=cmd_ubicacion)
    c = s.add_parser("ficha", help="muestra lo que declara el fabricante, sin claves ni identificador")
    c.set_defaults(f=cmd_ficha)
    c = s.add_parser("leer", help="detecta el protocolo y lista los datapoints")
    c.add_argument("--ip")
    c.set_defaults(f=cmd_leer)
    c = s.add_parser("escuchar", help="registra eventos en tiempo real y tus acciones")
    c.add_argument("--ip")
    c.add_argument("--segundos", type=int, default=0)
    c.add_argument("--sondeo", type=int, default=30, help="segundos entre consultas; 0 las desactiva")
    c.set_defaults(f=cmd_escuchar)
    c = s.add_parser("correlacionar", help="relaciona acciones y cambios de una captura")
    c.add_argument("captura")
    c.add_argument("--ventana", type=float, default=20)
    c.set_defaults(f=cmd_correlacionar)
    args = p.parse_args(argv)
    return args.f(args)


if __name__ == "__main__":
    sys.exit(main())
