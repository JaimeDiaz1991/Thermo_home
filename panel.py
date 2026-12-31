"""Panel web de solo lectura. Lee el estado que escribe `vigilar`; no toca secretos ni la nube."""
from __future__ import annotations

import base64
import io
import ipaddress
import json
import math
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import acceso
import ahorro
import historico

ESTATICO = Path(__file__).resolve().parent / "estatico"
PUBLICAS = frozenset({"/entrar", "/entrar.js", "/estilo.css", "/api/entrar"})
CADUCA_S = 660  # `vigilar` consulta cada 300 s; dos fallos seguidos = sin escucha


def vista(estado: dict | None, ahora: datetime) -> dict:
    """Traduce el estado crudo a lo que se muestra. Lo que no se sabe va como None."""
    estado = estado or {}
    valores = estado.get("valores") or {}
    consultado = estado.get("consultado")
    fresco = bool(consultado) and (ahora - datetime.fromisoformat(consultado)).total_seconds() < CADUCA_S
    conexion = "sin_escucha" if not fresco else "desconectado" if estado.get("en_linea") is False else "conectado"
    decimas = lambda k: valores[k] / 10 if isinstance(valores.get(k), (int, float)) else None
    demanda = {"heating": "si", "stop": "no"}.get(estado.get("demanda"), "desconocida")
    return {
        "conexion": conexion,
        "temperatura": decimas("temp_current"),
        "consigna": decimas("temp_set"),
        "demanda": demanda if conexion == "conectado" else "desconocida",
        "encendido": valores.get("switch"),
        "modo": valores.get("mode"),
        "bateria": valores.get("battery_percentage"),
        "bloqueo": valores.get("child_lock"),
        "demanda_desde": estado.get("demanda_desde") if conexion == "conectado" else None,
        "dato": estado.get("dato"),
        "consultado": consultado,
    }


def estado_demo(t: float, ahora: datetime) -> dict:
    """Datos inventados y deterministas: la temperatura oscila y la demanda la sigue."""
    temp = round(190 + 12 * math.sin(t / 60))
    return {
        "valores": {"temp_current": temp, "temp_set": 195, "switch": True, "mode": "home",
                    "battery_percentage": 87, "child_lock": False},
        "demanda": "heating" if temp < 195 else "stop", "en_linea": True,
        "dato": (ahora - timedelta(seconds=int(t % 30))).isoformat(), "consultado": ahora.isoformat(),
    }


def host_permitido(cabecera: str) -> bool:
    """Solo IP, localhost o *.local: evita que una web externa lea los datos por DNS rebinding."""
    if not re.fullmatch(r"[A-Za-z0-9.:\[\]-]+", cabecera):
        return False
    nombre = cabecera.rsplit(":", 1)[0] if cabecera.count(":") == 1 else cabecera
    nombre = nombre.split("]")[0].lstrip("[").lower()
    if nombre == "localhost" or nombre.endswith(".local"):
        return True
    try:
        ipaddress.ip_address(nombre)
    except ValueError:
        return False
    return True


def qr_svg(texto: str) -> str:
    import qrcode
    from qrcode.image.svg import SvgPathFillImage

    salida = io.BytesIO()
    qrcode.make(texto, image_factory=SvgPathFillImage, border=3).save(salida)
    return "data:image/svg+xml;base64," + base64.b64encode(salida.getvalue()).decode()


def crear_app(fichero: Path, demo: bool = False, tarifa: Path | None = None,
              ubicacion: Path | None = None, claves: Path | None = None,
              certificado: Path | None = None, ip: str | None = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)  # la documentación usa CDN

    # La del certificado que se está sirviendo: otro proceso puede rehacer el fichero.
    huella = acceso.huella_certificado(certificado) if certificado else None

    @app.exception_handler(PermissionError)
    def prohibido(request: Request, error: PermissionError):
        return JSONResponse({"detail": str(error)}, status_code=403)

    @app.middleware("http")
    async def proteger(request: Request, seguir):
        if not host_permitido(request.headers.get("host", "")):
            return PlainTextResponse("Host no permitido", status_code=400)
        ruta = request.scope["path"]  # url.path se reconstruye con la cabecera Host
        if request.method == "POST":
            largo = request.headers.get("content-length", "")
            if not largo.isdigit() or int(largo) > 512:  # nada de cuerpos enormes
                return PlainTextResponse("Petición demasiado grande", status_code=413)
        equipo = acceso.nombre_equipo(request.headers.get("user-agent", ""))
        request.state.sesion = None
        if claves and ruta not in PUBLICAS:
            request.state.sesion = acceso.sesion(claves, request.cookies.get(acceso.COOKIE), equipo)
        if claves and ruta not in PUBLICAS and not request.state.sesion:
            if ruta.startswith("/api/"):
                return PlainTextResponse("Sin acceso", status_code=401)
            return RedirectResponse("/entrar", status_code=303)
        respuesta = await seguir(request)
        respuesta.headers["Content-Security-Policy"] = "default-src 'self'; img-src data:; frame-ancestors 'none'"
        respuesta.headers["Cache-Control"] = "no-store"
        return respuesta

    presencia_demo: list = []

    @app.get("/entrar")
    def puerta():
        return FileResponse(ESTATICO / "entrar.html")

    @app.post("/api/entrar")
    def entrar(request: Request, codigo: str = Body(embed=True, max_length=64), x_panel: str = Header()):
        equipo = acceso.nombre_equipo(request.headers.get("user-agent", ""))
        token = acceso.canjear(claves, codigo, equipo) if claves else None
        if not token:
            return PlainTextResponse("Código no válido", status_code=401)
        respuesta = JSONResponse({"ok": True})
        respuesta.set_cookie(acceso.COOKIE, token, max_age=acceso.SESION_S, httponly=True, samesite="strict",
                             secure=request.url.scheme == "https")
        return respuesta

    def estado_actual(ahora: datetime) -> dict | None:
        if demo:
            return estado_demo(time.time(), ahora)
        try:
            return json.loads(fichero.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @app.get("/api/estado")
    def leer(request: Request):
        ahora = datetime.now().astimezone()
        admin = bool(request.state.sesion and request.state.sesion["admin"])
        return JSONResponse({"demo": demo, "admin": admin, **vista(estado_actual(ahora), ahora)})

    def administrador(request: Request) -> dict:
        s = request.state.sesion
        if not s or not s["admin"]:
            raise HTTPException(403, "Solo un administrador puede gestionar accesos.")
        return s

    @app.get("/api/accesos")
    def accesos(s: dict = Depends(administrador)):
        return {"dispositivos": acceso.listar(claves, s["huella"]), "pendiente": acceso.invitacion_pendiente(claves)}

    @app.post("/api/accesos/invitar")
    def invitar(request: Request, nombre: str = Body(max_length=30), admin: bool = Body(False),
                x_panel: str = Header(), s: dict = Depends(administrador)):
        destino = request.headers["host"]
        if ip and request.url.hostname in ("localhost", "127.0.0.1", "::1"):
            destino = f"{ip}:{request.url.port or 443}"  # un QR con «localhost» no le sirve a otro móvil
        codigo = acceso.nuevo_codigo(claves, nombre.strip(), admin, quien=s["huella"])
        enlace = f"{request.url.scheme}://{destino}/entrar#{codigo}"
        return {"qr": qr_svg(enlace), "enlace": enlace, "caduca_s": acceso.CODIGO_S, "huella": huella}

    @app.post("/api/accesos/anular")
    def anular(x_panel: str = Header(), s: dict = Depends(administrador)):
        acceso.anular_codigo(claves, quien=s["huella"])
        return {"ok": True}

    @app.post("/api/accesos/quitar")
    def retirar(ident: str = Body(embed=True, max_length=16), x_panel: str = Header(),
                s: dict = Depends(administrador)):
        try:
            if not acceso.quitar(claves, ident, quien=s["huella"]):
                raise HTTPException(404, "Ese acceso ya no existe.")
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.get("/api/ahorro")
    def consejos():
        ahora = datetime.now().astimezone()
        if demo:
            eventos, presencia = historico.eventos_demo(ahora), presencia_demo
            calle = {"nombre": "Ciudad de ejemplo", "ahora": 8.0, "minima": 3.0, "maxima": 12.0,
                     "horas_sol": 6.0, "medias": {}}
        else:
            eventos = historico.cargar_eventos(fichero.parent)
            presencia = ahorro.cargar_presencia(fichero.parent / "presencia.jsonl")
            calle = ahorro.exterior(ubicacion, ahora)
        return JSONResponse(ahorro.vista(vista(estado_actual(ahora), ahora), historico.analizar(eventos),
                                         presencia, calle, ahora))

    # Única escritura del panel: un fichero local. Nunca llega al termostato.
    # La cabecera propia obliga a una comprobación CORS, así otra web no puede enviarlo.
    @app.post("/api/presencia")
    def presencia(en_casa: bool = Body(embed=True), x_panel: str = Header()):
        ahora = datetime.now().astimezone()
        if demo:
            presencia_demo.append((ahora, en_casa))
        else:
            ahorro.anotar_presencia(fichero.parent / "presencia.jsonl", en_casa, ahora)
        return {"en_casa": en_casa}

    @app.get("/api/historico")
    def pasado(horas: int = Query(24, ge=1, le=168)):
        ahora = datetime.now().astimezone()
        if demo:
            eventos, precios = historico.eventos_demo(ahora), historico.TARIFA_DEMO
        else:
            eventos, precios = historico.cargar_eventos(fichero.parent), historico.cargar_tarifa(tarifa)
        return JSONResponse(historico.vista(eventos, precios, ahora, horas))

    app.mount("/", StaticFiles(directory=ESTATICO, html=True))
    return app
