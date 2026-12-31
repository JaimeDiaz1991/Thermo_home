"""Consejos de ahorro, tiempo exterior (Open-Meteo, sin clave) y lo que se aprende de la casa."""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import historico

DIAS_APRENDIZAJE = 14
CADUCA_EXTERIOR_S = 1800
REINTENTO_EXTERIOR_S = 300
_cache: dict = {}


def pedir(url: str, parametros: dict) -> dict:
    with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(parametros)}", timeout=6) as r:
        return json.load(r)


def localizar(ciudad: str) -> dict:
    """Solo envía el nombre del municipio. Guarda coordenadas con ~1 km de precisión."""
    r = pedir("https://geocoding-api.open-meteo.com/v1/search",
              {"name": ciudad, "count": 1, "language": "es"}).get("results")
    if not r:
        raise LookupError(ciudad)
    return {"nombre": r[0]["name"], "lat": round(r[0]["latitude"], 2), "lon": round(r[0]["longitude"], 2)}


def resumir_exterior(d: dict, nombre: str, ahora: datetime) -> dict:
    fechas = d["daily"]["time"]
    i = fechas.index(ahora.date().isoformat())
    por_dia: dict = {}
    for t, v in zip(d["hourly"]["time"], d["hourly"]["temperature_2m"]):
        if v is not None:
            por_dia.setdefault(t[:10], []).append(v)
    return {"nombre": nombre, "ahora": d["current"]["temperature_2m"],
            "minima": d["daily"]["temperature_2m_min"][i], "maxima": d["daily"]["temperature_2m_max"][i],
            "horas_sol": round(d["daily"]["sunshine_duration"][i] / 3600, 1),
            "medias": {k: round(sum(v) / len(v), 1) for k, v in por_dia.items()}}


def exterior(fichero: Path | None, ahora: datetime) -> dict | None:
    """None: no hay municipio. {"error": True}: lo hay, pero no se pudo consultar."""
    try:
        sitio = json.loads(fichero.read_text(encoding="utf-8"))
        clave = (sitio["lat"], sitio["lon"])
    except (AttributeError, KeyError, ValueError, TypeError, OSError):
        return None
    caduca, dato = _cache.get(clave, (0.0, None))
    if time.time() < caduca:
        return dato
    try:
        bruto = pedir("https://api.open-meteo.com/v1/forecast", {
            "latitude": sitio["lat"], "longitude": sitio["lon"], "timezone": "auto",
            "current": "temperature_2m", "hourly": "temperature_2m", "past_days": 14, "forecast_days": 1,
            "daily": "temperature_2m_min,temperature_2m_max,sunshine_duration"})
        dato = resumir_exterior(bruto, sitio["nombre"], ahora)
        if None in (dato["ahora"], dato["minima"], dato["maxima"]):
            raise ValueError("respuesta incompleta")
        dura = CADUCA_EXTERIOR_S
    except Exception:  # red, HTTP o formato: el resto del panel sigue funcionando
        dato, dura = {"error": True}, REINTENTO_EXTERIOR_S
    _cache[clave] = (time.time() + dura, dato)
    return dato


def cargar_presencia(fichero: Path) -> list[tuple[datetime, bool]]:
    salida = []
    if fichero.exists():
        for linea in fichero.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(linea)
                salida.append((datetime.fromisoformat(e["t"]), bool(e["en_casa"])))
            except (ValueError, KeyError, TypeError):
                continue
    return salida


def anotar_presencia(fichero: Path, en_casa: bool, ahora: datetime) -> None:
    fichero.parent.mkdir(mode=0o700, exist_ok=True)
    with fichero.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": ahora.isoformat(), "en_casa": en_casa}) + "\n")


def ritmos(a: dict) -> dict:
    """Cuánto pierde la casa por hora sin pedir calor y cuánto sube pidiéndolo (°C/h)."""
    puntos = a["temperatura"]
    # Sin constancia de escucha no se sabe si hubo calefacción.
    oido = lambda ini, fin: historico.horas_entre(a["escuchado"], ini, fin) >= 0.9 * (fin - ini).total_seconds() / 3600
    bajada = horas_bajada = 0.0
    for (t0, v0), (t1, v1) in zip(puntos, puntos[1:]):
        h = (t1 - t0).total_seconds() / 3600
        if 0 < h <= 2.5 and oido(t0, t1) and not historico.horas_entre(a["demanda"], t0, t1):
            bajada, horas_bajada = bajada + v0 - v1, horas_bajada + h
    subida = horas_subida = 0.0
    for ini, fin in a["demanda"]:
        h = (fin - ini).total_seconds() / 3600
        antes = [v for t, v in puntos if ini - timedelta(hours=2.5) <= t <= ini]
        despues = [v for t, v in puntos if t <= fin + timedelta(minutes=10)]
        if h >= 1 and antes and despues:
            subida, horas_subida = subida + despues[-1] - antes[-1], horas_subida + h
    valido = lambda total, h, minimo: round(total / h, 2) if h >= minimo and total > 0 else None
    return {"pierde": valido(bajada, horas_bajada, 4), "gana": valido(subida, horas_subida, 2)}


def consejos(v: dict, en_casa: bool | None, fuera: dict | None, ritmo: dict, ahora: datetime) -> list[dict]:
    """Reglas sencillas con las recomendaciones del IDAE (día 20-21 °C, noche 15-17 °C)."""
    salida = []
    pon = lambda icono, titulo, texto: salida.append({"icono": icono, "titulo": titulo, "texto": texto})
    # Con datos viejos o el termostato apagado no se opina sobre la consigna.
    vivo = v.get("conexion", "conectado") == "conectado" and v.get("encendido") is not False
    consigna, temp = (v.get("consigna"), v.get("temperatura")) if vivo else (None, None)
    noche = ahora.hour >= 23 or ahora.hour < 7
    if consigna is not None:
        if en_casa is False and consigna > 16:
            pon("🚪", "No estás: baja a 15 °C", f"La consigna está en {consigna:g} °C. Con la casa vacía no hace falta.")
        elif noche and consigna > 17:
            pon("🌙", "Para dormir, 15-17 °C", f"La consigna está en {consigna:g} °C y es de noche.")
        elif consigna > 21:
            pon("💸", f"Baja de {consigna:g} a 20-21 °C", "Cada grado por encima de 21 sube el gasto en torno a un 7 %.")
        elif en_casa and not noche and temp is not None and temp < 18 and consigna < 19:
            pon("🧣", "Estás en casa y hace fresco", f"Hay {temp:g} °C. Con 20 °C estarás a gusto sin disparar el gasto.")
    if en_casa and not noche and temp is not None and ritmo["gana"] and temp < 19.5:
        pon("⏱️", "Cuánto tarda en calentar", f"Para llegar a 20 °C, unas {max(0, 20 - temp) / ritmo['gana']:.1f} h con la calefacción.")
    if en_casa is False and ritmo["pierde"]:
        pon("📉", "Lo que pierde tu casa", f"Unos {ritmo['pierde']:g} °C por hora. Enciende antes de volver, no la dejes puesta.")
    if fuera and not fuera.get("error") and en_casa is not False:
        if fuera["horas_sol"] >= 4 and 9 <= ahora.hour < 17:
            pon("☀️", "Sube las persianas", f"Hoy hay unas {fuera['horas_sol']:g} h de sol: calor gratis.")
        if ahora.hour >= 17 or ahora.hour < 7:
            pon("🪟", "Baja persianas y corre cortinas", f"La mínima de hoy es de {fuera['minima']:g} °C.")
        elif 11 <= ahora.hour < 17:
            pon("🌬️", "Ventila ahora, 10 minutos", f"Son las horas templadas (máxima {fuera['maxima']:g} °C). Con la calefacción apagada.")
    pon("🔥", "Radiadores libres", "Sin ropa encima ni muebles delante. Si gorgotean, púrgalos.")
    return salida[:4]


def diario(a: dict, presencia: list, fuera: dict | None, ahora: datetime) -> list[dict]:
    """Un renglón por día: calor pedido, temperatura en la calle y horas fuera de casa."""
    ausente = [(t, presencia[i + 1][0] if i + 1 < len(presencia) else ahora)
               for i, (t, casa) in enumerate(presencia) if not casa]
    filas = historico.resumen(a, None, ahora, DIAS_APRENDIZAJE + 1)["dias"]  # hoy nunca está completo
    for f in filas:
        ini = datetime.fromisoformat(f["dia"]).astimezone()
        f["calle"] = (fuera or {}).get("medias", {}).get(f["dia"])
        f["fuera_h"] = round(historico.horas_entre(ausente, ini, ini + timedelta(days=1)), 1) if presencia and ini + timedelta(days=1) > presencia[0][0] else None
    return filas


def vista(v: dict, a: dict, presencia: list, fuera: dict | None, ahora: datetime) -> dict:
    en_casa = presencia[-1][1] if presencia else None
    ritmo = ritmos(a)
    filas = diario(a, presencia, fuera, ahora)
    return {"en_casa": en_casa, "exterior": fuera and {k: x for k, x in fuera.items() if k != "medias"},
            "consejos": consejos(v, en_casa, fuera, ritmo, ahora), "ritmo": ritmo, "dias": filas[:7],
            "aprendizaje": {"completos": min(DIAS_APRENDIZAJE, sum(not f["parcial"] for f in filas)), "objetivo": DIAS_APRENDIZAJE}}
