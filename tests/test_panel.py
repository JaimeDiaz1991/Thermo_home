import json
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

import panel
import thermo_cli as t

AHORA = datetime.now().astimezone()


def estado(**extra):
    return {"valores": {"temp_current": 154, "temp_set": 150, "switch": True}, "demanda": "heating",
            "en_linea": True, "dato": AHORA.isoformat(), "consultado": AHORA.isoformat(), **extra}


def test_vista_escala_y_demanda():
    v = panel.vista(estado(), AHORA)
    assert (v["temperatura"], v["consigna"], v["demanda"], v["conexion"]) == (15.4, 15.0, "si", "conectado")


def test_demanda_desconocida_sin_evento_o_sin_conexion():
    assert panel.vista(estado(demanda=None), AHORA)["demanda"] == "desconocida"
    for e in (estado(en_linea=False), estado(consultado=(AHORA - timedelta(hours=1)).isoformat())):
        assert panel.vista(e, AHORA)["demanda"] == "desconocida"
    assert panel.vista(None, AHORA)["conexion"] == "sin_escucha"


def test_mensajes_de_la_nube_actualizan_el_estado():
    e = estado(demanda=None)
    esq = {"3": {"codigo": "temp_set"}}
    t.aplicar_mensaje(e, {"dps": {"3": 220, "19": "heating", "104": "AAAA"}, "aviso": None}, esq)
    assert e["valores"]["temp_set"] == 220 and e["demanda"] == "heating" and "104" not in e["valores"]
    t.aplicar_mensaje(e, {"dps": {}, "aviso": "offline"}, esq)
    assert e["en_linea"] is False and e["demanda"] is None


def test_api_real_y_demo_sin_identificadores(tmp_path):
    fichero = tmp_path / "estado.json"
    c = TestClient(panel.crear_app(fichero), base_url="http://localhost")
    assert c.get("/api/estado").json()["conexion"] == "sin_escucha"
    fichero.write_text(json.dumps(estado()))
    assert c.get("/api/estado").json()["temperatura"] == 15.4
    d = TestClient(panel.crear_app(fichero, demo=True), base_url="http://192.168.1.5:8000").get("/api/estado").json()
    assert d["demo"] and d["temperatura"]


def test_pagina_sin_recursos_externos_y_host_ajeno_rechazado(tmp_path):
    c = TestClient(panel.crear_app(tmp_path / "x"), base_url="http://localhost")
    for ruta in ("/", "/app.js", "/estilo.css"):
        r = c.get(ruta)
        assert r.status_code == 200 and "http://" not in r.text and "https://" not in r.text
    assert c.get("/api/estado", headers={"host": "malo.example"}).status_code == 400
    assert c.post("/api/estado").status_code == 405
    assert c.get("/docs").status_code == 404


def test_consulta_corrige_eventos_perdidos_sin_pisar_los_recientes():
    e = estado(demanda=None)
    e["valores"]["temp_set"] = 160  # llegó el evento y se perdió la vuelta a 150
    t.aplicar_consulta(e, {"temp_set": 150}, True, {"temp_set": 1000.0}, 1010.0)
    assert e["valores"]["temp_set"] == 160
    t.aplicar_consulta(e, {"temp_set": 150}, True, {"temp_set": 1000.0}, 1400.0)
    assert e["valores"]["temp_set"] == 150


def test_demanda_con_hora_y_olvidada_si_falla_la_consulta(tmp_path, monkeypatch):
    def fallar(ids):
        raise OSError("sin red")

    def refrescar():
        g.mq = NS(stop=lambda: None, add_message_listener=lambda f: f(
            {"protocol": 4, "data": {"devId": "abc", "status": [{"dpId": 19, "value": "heating"}]}}))

    g = NS(device_map={"abc": NS(id="abc", status={}, set_up=False)}, mq=None, refresh_mq=refrescar,
           update_device_cache=lambda: None, device_repository=NS(query_devices_by_ids=fallar))
    monkeypatch.setattr(t, "CAPTURAS", tmp_path)
    monkeypatch.setattr(t, "cargar", lambda: {"id": "abc"})
    monkeypatch.setattr(t, "cargar_sesion", lambda: {})
    monkeypatch.setattr(t, "GuardarToken", lambda s: None)
    monkeypatch.setattr(t, "crear_gestor", lambda s, o=None: g)
    assert t.main(["vigilar", "--segundos", "1", "--sondeo", "0"]) == 0
    assert json.loads((tmp_path / "estado.json").read_text())["demanda"] is None
    e = estado(demanda=None)
    t.aplicar_mensaje(e, {"dps": {"19": "heating"}, "aviso": None}, {})
    assert e["demanda_desde"] and panel.vista(e, AHORA)["demanda_desde"]
