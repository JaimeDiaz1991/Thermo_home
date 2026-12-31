from datetime import datetime, timedelta

from fastapi.testclient import TestClient

import ahorro
import historico
import panel

T0 = datetime(2026, 1, 10, 12).astimezone()
h = lambda n: T0 + timedelta(hours=n)
CALLE = {"nombre": "X", "ahora": 8, "minima": 2, "maxima": 12, "horas_sol": 6, "medias": {"2026-01-10": 7.5}}
titulos = lambda v, casa, ahora=T0: [c["titulo"] for c in ahorro.consejos(v, casa, CALLE, {"pierde": 0.4, "gana": 1.0}, ahora)]


def test_consejos_segun_presencia_hora_y_consigna():
    assert "No estás: baja a 15 °C" in titulos({"consigna": 21, "temperatura": 20}, False)
    assert "Baja de 23 a 20-21 °C" in titulos({"consigna": 23, "temperatura": 22}, True)
    assert "Para dormir, 15-17 °C" in titulos({"consigna": 20, "temperatura": 19}, True, h(12))
    assert "Estás en casa y hace fresco" in titulos({"consigna": 15, "temperatura": 15}, True)
    assert not any("No estás" in t for t in titulos({"consigna": 21, "temperatura": 20}, None))


def test_no_se_contradice_de_noche_ni_opina_con_datos_viejos():
    assert "Cuánto tarda en calentar" not in titulos({"consigna": 20, "temperatura": 18}, True, h(12))
    for v in ({"conexion": "sin_escucha"}, {"encendido": False}):
        assert titulos({"consigna": 25, "temperatura": 15, **v}, True) == ["Sube las persianas", "Ventila ahora, 10 minutos", "Radiadores libres"]
    assert "Ventila ahora, 10 minutos" not in titulos({"consigna": 15, "temperatura": 15}, False)


def test_sin_red_no_es_lo_mismo_que_sin_municipio(tmp_path, monkeypatch):
    def fallar(*a):
        raise OSError

    f = tmp_path / "u.json"
    assert ahorro.exterior(f, T0) is None
    f.write_text('{"nombre": "X", "lat": 1, "lon": 2}')
    monkeypatch.setattr(ahorro, "pedir", fallar)
    assert ahorro.exterior(f, T0) == {"error": True}


def test_ritmos_de_la_casa():
    ev = lambda n, dps: {"t": h(n), "clase": "cambio", "dps": dps}
    ev0 = [{"t": h(0), "clase": "cambio", "dps": {}}]
    a = historico.analizar([*ev0, ev(0, {"4": [0, 200]}), ev(2, {"4": [0, 192]}), ev(4, {"4": [0, 184]}),
                            ev(4, {"19": [None, "heating"]}), ev(6, {"4": [0, 204], "19": [None, "stop"]})])
    assert ahorro.ritmos(a) == {"pierde": 0.4, "gana": 1.0}
    assert ahorro.ritmos(historico.analizar([])) == {"pierde": None, "gana": None}


def test_diario_cruza_calle_y_ausencias():
    a = historico.analizar([{"t": h(0), "clase": "latido"}, {"t": h(0.1), "clase": "latido"}])
    fila = ahorro.diario(a, [(h(1), False), (h(4), True)], CALLE, h(5))[0]
    assert (fila["calle"], fila["fuera_h"]) == (7.5, 3.0)


def test_presencia_exige_cabecera_propia_y_no_requiere_red(tmp_path):
    c = TestClient(panel.crear_app(tmp_path / "estado.json", ubicacion=tmp_path / "no"), base_url="http://localhost")
    assert c.post("/api/presencia", json={"en_casa": False}).status_code == 422
    assert not (tmp_path / "presencia.jsonl").exists()
    assert c.post("/api/presencia", json={"en_casa": False}, headers={"x-panel": "1"}).status_code == 200
    d = c.get("/api/ahorro").json()
    assert d["en_casa"] is False and d["exterior"] is None and d["consejos"]


def test_resumen_del_tiempo():
    bruto = {"current": {"temperature_2m": 8}, "hourly": {"time": ["2026-01-10T00:00", "2026-01-10T01:00"], "temperature_2m": [4, 6]},
             "daily": {"time": ["2026-01-10"], "temperature_2m_min": [1], "temperature_2m_max": [9], "sunshine_duration": [7200]}}
    r = ahorro.resumir_exterior(bruto, "X", T0)
    assert (r["minima"], r["horas_sol"], r["medias"]["2026-01-10"]) == (1, 2.0, 5.0)
