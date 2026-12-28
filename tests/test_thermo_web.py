import json

from fastapi.testclient import TestClient

import thermo_cli
from thermo_web import crear_app, leer_estado


def test_demo_api_y_pantalla_sin_recursos_externos():
    cliente = TestClient(crear_app(demo=True))
    pagina = cliente.get("/").text
    estado = cliente.get("/api/status").json()
    assert "R13" in pagina and "https://" not in pagina and "Demanda del termostato" in pagina
    assert estado == {"temperatura": 20.4, "consigna": 21.0, "demanda": "heating",
                      "conectado": True, "ultima_lectura": "Demo · ahora"}


def test_modo_real_sin_capturas(tmp_path):
    cliente = TestClient(crear_app(capturas=tmp_path))
    assert "Capturas locales" in cliente.get("/").text
    respuesta = cliente.get("/api/status").json()
    assert respuesta == {"temperatura": None, "consigna": None, "demanda": None,
                         "conectado": False, "ultima_lectura": None}


def test_jsonl_escalado_demanda_y_desconexion_hasta_siguiente_dp19(tmp_path):
    ruta = tmp_path / "vigilancia-20261228.jsonl"
    eventos = [
        {"clase": "inicial", "t": "2026-12-28T10:00:00+01:00", "dps": {"temp_current": 203, "temp_set": 215}},
        {"clase": "cambio", "origen": "evento", "dps": {"19": [None, "heating"]}},
        {"clase": "aviso", "aviso": "offline"},
        {"clase": "cambio", "origen": "evento", "t": "2026-12-28T10:01:00+01:00", "dps": {"4": [203, 204], "temp_set": [215, 216]}},
    ]
    ruta.write_text("\n".join(json.dumps(e) for e in eventos), encoding="utf-8")
    estado = leer_estado(ruta)
    assert estado == {"temperatura": 20.4, "consigna": 21.6, "demanda": None,
                      "conectado": True, "ultima_lectura": "2026-12-28T10:01:00+01:00"}
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write("\n" + json.dumps({"clase": "cambio", "t": "2026-12-28T10:02:00+01:00", "dps": {"19": ["heating", "stop"]}}) + "\n")
    assert leer_estado(ruta)["demanda"] == "stop"


def test_aviso_offline_y_online_no_restauran_la_demanda(tmp_path):
    ruta = tmp_path / "vigilancia.jsonl"
    eventos = [
        {"clase": "cambio", "dps": {"19": [None, "heating"]}},
        {"clase": "aviso", "aviso": "offline"},
        {"clase": "latido"},
        {"clase": "cambio", "origen": "sondeo", "dps": {"temp_current": [200, 201]}},
    ]
    ruta.write_text("\n".join(map(json.dumps, eventos)), encoding="utf-8")
    estado = leer_estado(ruta)
    assert estado["conectado"] is False
    assert estado["demanda"] is None
    with ruta.open("a", encoding="utf-8") as archivo:
        archivo.write('\n{"clase":"aviso","aviso":"online"}\n')
    estado = leer_estado(ruta)
    assert estado["conectado"] is True
    assert estado["demanda"] is None


def test_demanda_desconocida_antes_de_dp19_y_ignora_valor_invalido(tmp_path):
    ruta = tmp_path / "vigilancia.jsonl"
    ruta.write_text(json.dumps({"clase": "inicial", "t": "ahora", "dps": {"4": 205, "3": 220, "19": "on"}}), encoding="utf-8")
    assert leer_estado(ruta)["demanda"] is None


def test_cli_arranca_demo_en_localhost_y_permite_host_lan(monkeypatch):
    import uvicorn

    llamadas = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: llamadas.append(kwargs))
    assert thermo_cli.main(["web", "--demo"]) == 0
    assert llamadas[-1] == {"host": "127.0.0.1", "port": 8000}
    assert thermo_cli.main(["web", "--demo", "--host", "0.0.0.0", "--puerto", "8123"]) == 0
    assert llamadas[-1] == {"host": "0.0.0.0", "port": 8123}
