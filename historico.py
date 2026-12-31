"""Histórico y gasto a partir de las capturas de `vigilar`. Funciones puras, sin red ni secretos."""
from __future__ import annotations

import json
import math
from datetime import datetime, time, timedelta
from pathlib import Path

CAMPOS = {"4": "temperatura", "temp_current": "temperatura", "3": "consigna", "temp_set": "consigna"}
KW_SUPUESTOS = 10.0  # potencia media de gas mientras pide calor, sin calibrar
HUECO_S = 660  # con latidos cada 300 s, más silencio significa que no se escuchaba


def cargar_eventos(carpeta: Path) -> list[dict]:
    eventos = []
    for fichero in sorted(carpeta.glob("vigilancia-*.jsonl")):
        for linea in fichero.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(linea)
                e["t"] = datetime.fromisoformat(e["t"])
            except (ValueError, KeyError, TypeError):
                continue  # una línea a medio escribir no debe tumbar el panel
            eventos.append(e)
    return sorted(eventos, key=lambda e: e["t"])


def analizar(eventos: list[dict]) -> dict:
    """Series, intervalos en que pidió calor e intervalos en que consta que se escuchaba."""
    series = {"temperatura": [], "consigna": []}
    intervalos, escuchado, abierto, anterior = [], [], None, None
    con_latidos = fuera = False
    for e in eventos:
        dps = e.get("dps") or {}
        offline = e.get("aviso") == "offline"
        # Las capturas anteriores al primer latido no permiten saber si hubo huecos.
        corte = (e.get("clase") in ("inicial", "error")
                 or bool(con_latidos and anterior and (e["t"] - anterior).total_seconds() > HUECO_S))
        if abierto and (corte or offline):  # solo cuenta lo confirmado hasta la anotación anterior
            intervalos.append((abierto, max(abierto, anterior)))
            abierto = None
        if anterior and not corte and not fuera:
            escuchado.append((anterior, e["t"]))
        if offline:
            fuera = True
        elif dps or e.get("aviso") == "online":
            fuera = False
        con_latidos = con_latidos or e.get("clase") == "latido"
        for clave, valor in dps.items():
            if e.get("clase") != "inicial" and isinstance(valor, list) and len(valor) == 2:
                valor = valor[1]
            if clave in CAMPOS and isinstance(valor, (int, float)):
                series[CAMPOS[clave]].append((e["t"], valor / 10))
            elif clave == "19":
                if valor == "heating" and not abierto:
                    abierto = e["t"]
                elif valor == "stop" and abierto:
                    intervalos.append((abierto, e["t"]))
                    abierto = None
        anterior = e["t"]
    if abierto:
        intervalos.append((abierto, anterior))
    return {**series, "demanda": intervalos, "escuchado": escuchado,
            "desde": eventos[0]["t"] if eventos else None, "hasta": anterior}


def horas_entre(intervalos, ini: datetime, fin: datetime) -> float:
    return sum(max(0.0, (min(b, fin) - max(a, ini)).total_seconds()) for a, b in intervalos) / 3600


def cargar_tarifa(fichero: Path | None) -> dict | None:
    try:
        tarifa = json.loads(fichero.read_text(encoding="utf-8"))
        precios(tarifa), float(tarifa["factor_kwh_m3"])  # incompleta = como si no hubiera
        return tarifa
    except (AttributeError, KeyError, TypeError, OSError, ValueError):
        return None


def precios(tarifa: dict) -> tuple[float, float]:
    """(€ por kWh, € fijos por día), impuestos incluidos."""
    iva = 1 + tarifa["iva"]
    return sum(tarifa["eur_kwh"].values()) * iva, sum(tarifa["eur_dia"].values()) * iva


def contador(tarifa: dict, analisis: dict) -> dict | None:
    """Consumo real entre la primera y la última lectura del contador (todo el gas de la casa)."""
    lecturas = sorted((datetime.fromisoformat(t), m3) for t, m3 in tarifa.get("lecturas", []))
    if len(lecturas) < 2 or lecturas[-1][0] <= lecturas[0][0]:
        return None
    (t0, m0), (t1, m1) = lecturas[0], lecturas[-1]
    kwh = (m1 - m0) * tarifa["factor_kwh_m3"]
    dias = (t1 - t0).total_seconds() / 86400
    kwh_precio, fijo = precios(tarifa)
    horas = horas_entre(analisis["demanda"], t0, t1)
    cubierto = horas_entre(analisis["escuchado"], t0, t1) >= 0.9 * dias * 24
    return {"kwh": round(kwh, 1), "dias": round(dias, 1), "euros": round(kwh * kwh_precio + dias * fijo, 2),
            "kw": round(kwh / horas, 1) if cubierto and dias >= 1 and horas >= 3 else None}


def resumen(analisis: dict, tarifa: dict | None, ahora: datetime, dias: int = 7) -> dict:
    """Un renglón por día natural con datos, el más reciente primero."""
    real = contador(tarifa, analisis) if tarifa else None
    kw = (real and real["kw"]) or (tarifa or {}).get("kw_demanda") or KW_SUPUESTOS
    precio = precios(tarifa)[0] if tarifa else None
    filas = []
    for n in range(dias):
        fecha = ahora.date() - timedelta(days=n)
        # Cada medianoche con su propio desfase horario (cambios de verano e invierno).
        ini, fin = (datetime.combine(f, time()).astimezone() for f in (fecha, fecha + timedelta(days=1)))
        desde, hasta = analisis["desde"], analisis["hasta"]
        if not desde or fin <= desde or ini > hasta:
            continue
        cobertura = horas_entre(analisis["escuchado"], ini, fin)
        horas = horas_entre(analisis["demanda"], ini, fin) if cobertura else None
        filas.append({"dia": fecha.isoformat(),
                      "horas": None if horas is None else round(horas, 2),
                      "kwh": None if horas is None else round(horas * kw, 1),
                      "euros": round(horas * kw * precio, 2) if precio and horas is not None else None,
                      "parcial": n == 0 or cobertura < 23})
    ref = None
    if tarifa and tarifa.get("referencia"):
        r, fijo = tarifa["referencia"], precios(tarifa)[1]
        ref = {"eur_dia": round(r["kwh"] / r["dias"] * precio + fijo, 2),
               "kwh_dia": round(r["kwh"] / r["dias"]), "periodo": r["periodo"]}
    return {"dias": filas, "kw": kw, "calibrada": bool(real and real["kw"]), "contador": real,
            "referencia": ref, "fijo_dia": round(precios(tarifa)[1], 2) if tarifa else None}


def vista(eventos: list[dict], tarifa: dict | None, ahora: datetime, horas: int) -> dict:
    a = analizar(eventos)
    ini = ahora - timedelta(hours=horas)
    ms = lambda t: int(t.timestamp() * 1000)

    def serie(puntos):
        if not a["hasta"] or a["hasta"] < ini:
            return []
        previos = [p for p in puntos if p[0] < ini]
        dentro = [p for p in puntos if p[0] >= ini]
        if previos:  # el valor vigente al empezar la ventana
            dentro.insert(0, (ini, previos[-1][1]))
        if dentro and a["hasta"] > dentro[-1][0]:
            dentro.append((a["hasta"], dentro[-1][1]))
        return [[ms(t), v] for t, v in dentro]

    return {"desde": ms(ini), "hasta": ms(ahora), "inicio": ms(a["desde"]) if a["desde"] else None,
            "temperatura": serie(a["temperatura"]), "consigna": serie(a["consigna"]),
            "demanda": [[ms(max(x, ini)), ms(y)] for x, y in a["demanda"] if y > ini],
            "gasto": resumen(a, tarifa, ahora)}


TARIFA_DEMO = {"iva": 0.21, "eur_kwh": {"gas": 0.06}, "eur_dia": {"fijo": 0.65}, "factor_kwh_m3": 10.65,
               "referencia": {"kwh": 7000, "dias": 60, "periodo": "ejemplo"}}


def eventos_demo(ahora: datetime) -> list[dict]:
    eventos, calienta = [], False
    for i in range(7 * 48, -1, -1):
        t = ahora - timedelta(minutes=30 * i)
        consigna = 205 if 7 <= t.hour < 9 or 17 <= t.hour < 23 else 165
        temp = round(consigna - 8 + 14 * math.sin(i / 3))
        quiere = temp < consigna
        dps = {"4": [None, temp], "3": [None, consigna]}
        if quiere != calienta:
            calienta, dps["19"] = quiere, [None, "heating" if quiere else "stop"]
        eventos.append({"t": t, "clase": "cambio", "dps": dps})
    return eventos
