"""Dashboard local de solo lectura para capturas JSONL del R13."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse


def estado_demo() -> dict:
    return {"temperatura": 20.4, "consigna": 21.0, "demanda": "heating",
            "conectado": True, "ultima_lectura": "Demo · ahora"}


def leer_estado(ruta: Path) -> dict:
    estado = {"temperatura": None, "consigna": None, "demanda": None,
              "conectado": False, "ultima_lectura": None}
    try:
        lineas = ruta.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return estado
    for linea in lineas:
        try:
            evento = json.loads(linea)
        except (json.JSONDecodeError, TypeError):
            continue
        clase = evento.get("clase")
        if clase == "error":
            estado["conectado"] = False
            estado["demanda"] = None
            continue
        if clase not in {"inicial", "cambio", "repetido"}:
            continue
        dps = evento.get("dps", {})
        if not isinstance(dps, dict):
            continue
        estado["conectado"] = True
        estado["ultima_lectura"] = evento.get("t")
        for dp, valor in dps.items():
            if dp == "4" and isinstance(valor, (int, float)) and not isinstance(valor, bool):
                estado["temperatura"] = valor / 10
            elif dp == "3" and isinstance(valor, (int, float)) and not isinstance(valor, bool):
                estado["consigna"] = valor / 10
            elif dp == "19" and valor in {"heating", "stop"}:
                estado["demanda"] = valor
    return estado


HTML = '''<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Termostato R13 · Demo</title><style>
*{box-sizing:border-box}body{margin:0;background:#101820;color:#f3f5f7;font:16px system-ui,sans-serif}.wrap{max-width:760px;margin:auto;padding:28px 18px}.tag{color:#8ed8ca;font-weight:700;letter-spacing:.08em;text-transform:uppercase}h1{font-size:clamp(1.7rem,6vw,2.6rem);margin:.4em 0}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px}.card{background:#1b2935;border:1px solid #314451;border-radius:16px;padding:20px;min-height:130px}.label{color:#b4c3ce}.value{font-size:clamp(1.8rem,8vw,2.5rem);font-weight:700;margin-top:12px}.note{color:#b4c3ce;font-size:.95rem;margin-top:20px}#connectivity{font-size:1.2rem}</style>
<main class="wrap"><div class="tag">R13 · Solo lectura · Demo POC</div><h1>Estado del termostato</h1><section class="grid">
<article class="card"><div class="label">Temperatura</div><div class="value" id="temp">—</div></article><article class="card"><div class="label">Consigna</div><div class="value" id="setpoint">—</div></article><article class="card"><div class="label">Conectividad</div><div class="value" id="connectivity">—</div></article><article class="card"><div class="label">Última lectura</div><div class="value" id="updated" style="font-size:1.05rem">—</div></article><article class="card"><div class="label">Demanda del termostato</div><div class="value" id="demand">Desconocida</div></article></section><p class="note">La demanda indica el estado solicitado por el termostato; no confirma actividad del quemador.</p></main>
<script>const fmt=v=>v==null?'—':Number(v).toFixed(1)+' °C';async function refresh(){try{const s=await(await fetch('/api/status')).json();document.querySelector('#temp').textContent=fmt(s.temperatura);document.querySelector('#setpoint').textContent=fmt(s.consigna);document.querySelector('#connectivity').textContent=s.conectado?'Conectado':'Sin conexión';document.querySelector('#updated').textContent=s.ultima_lectura||'Sin lecturas';document.querySelector('#demand').textContent=s.demanda||'Desconocida'}catch{document.querySelector('#connectivity').textContent='Sin conexión'}}refresh();setInterval(refresh,2000);</script></html>'''


def crear_app(demo: bool = False, capturas: Path | None = None) -> FastAPI:
    app = FastAPI(title="Termostato R13 · Dashboard POC", docs_url=None, redoc_url=None)

    @app.get("/", response_class=HTMLResponse)
    def pagina():
        etiqueta = "R13 · Solo lectura · Demo POC" if demo else "R13 · Solo lectura · Capturas locales"
        return HTML.replace("R13 · Solo lectura · Demo POC", etiqueta)

    @app.get("/api/status")
    def status():
        if demo:
            return estado_demo()
        ruta = capturas or Path("capturas")
        return leer_estado(max(ruta.glob("vigilancia-*.jsonl"), key=lambda p: p.stat().st_mtime, default=ruta / "ausente"))

    return app
