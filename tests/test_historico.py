import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

import historico
import panel
import thermo_cli as t

T0 = datetime(2026, 1, 10, 12).astimezone()
h = lambda n: T0 + timedelta(hours=n)
ev = lambda n, dps=None, clase="cambio", **x: {"t": h(n), "clase": clase, "dps": dps, **x}
TARIFA = {"iva": 0.21, "eur_kwh": {"gas": 0.05, "servicio": 0.005, "imp": 0.002},
          "eur_dia": {"fijo": 0.6, "alquiler": 0.02}, "factor_kwh_m3": 10.65, "kw_demanda": 10,
          "referencia": {"kwh": 6000, "dias": 60, "periodo": "p"}}


def test_intervalos_y_series():
    a = historico.analizar([ev(0, {"temp_current": 150, "temp_set": 150}, "inicial"),
                            ev(1, {"19": [None, "heating"], "4": [150, 160]}), ev(3, {"19": ["heating", "stop"]})])
    assert a["demanda"] == [(h(1), h(3))] and a["temperatura"] == [(h(0), 15.0), (h(1), 16.0)]


def test_corte_o_reinicio_solo_cuenta_lo_confirmado():
    for corte in (ev(9, {}, "inicial"), ev(9, None, "aviso", aviso="offline")):
        a = historico.analizar([ev(1, {"19": [None, "heating"]}), ev(2, None, "latido"), corte])
        assert a["demanda"] == [(h(1), h(2))]


def test_huecos_y_errores_no_cuentan_como_calor():
    base = [ev(0, None, "latido"), ev(0, {"19": [None, "heating"]})]
    for final in (ev(10, {"19": [None, "stop"]}), ev(0.1, None, "error")):
        assert historico.horas_entre(historico.analizar([*base, final])["demanda"], h(-1), h(20)) == 0


def test_dia_sin_escucha_sale_sin_datos_y_no_calibra():
    a = historico.analizar([ev(0, None, "latido"), ev(0.1, None, "latido"),
                            ev(50, {"19": [None, "heating"]}), ev(50.1, None, "latido")])
    lecturas = [[h(0).isoformat(), 100.0], [h(50).isoformat(), 120.0]]
    r = historico.resumen(a, {**TARIFA, "lecturas": lecturas}, h(50.1))
    assert [d["horas"] for d in r["dias"] if d["dia"] == "2026-01-11"] == [None]
    assert not r["calibrada"] and all(d["parcial"] for d in r["dias"])


def test_tarifa_incompleta_y_datos_viejos(tmp_path):
    f = tmp_path / "t.json"
    f.write_text("{}")
    assert historico.cargar_tarifa(f) is None
    assert historico.vista([ev(0, {"4": [1, 170]})], None, h(100), 24)["temperatura"] == []


def test_gasto_por_dia_reparte_en_medianoche():
    a = historico.analizar([ev(11, {"19": [None, "heating"]}), ev(14, {"19": [None, "stop"]})])
    r = historico.resumen(a, TARIFA, h(15))
    assert [(d["dia"], d["horas"]) for d in r["dias"]] == [("2026-01-11", 2.0), ("2026-01-10", 1.0)]
    assert r["dias"][0]["euros"] == round(20 * 0.057 * 1.21, 2)
    assert r["referencia"]["eur_dia"] == 7.65  # (100 kWh × 0,057 + 0,62) × 1,21


def test_contador_calibra_la_potencia():
    a = historico.analizar([ev(0, {}, "inicial"), ev(1, {"19": [None, "heating"]}),
                            ev(5, {"19": [None, "stop"]}), ev(48, None, "latido")])
    lecturas = [[h(0).isoformat(), 100.0], [h(48).isoformat(), 104.0]]
    r = historico.resumen(a, {**TARIFA, "lecturas": lecturas}, h(48))
    assert r["calibrada"] and r["kw"] == round(4 * 10.65 / 4, 1) and r["contador"]["dias"] == 2


def test_api_historico(tmp_path):
    (tmp_path / "vigilancia-1.jsonl").write_text(
        json.dumps({"t": datetime.now().astimezone().isoformat(), "clase": "cambio", "dps": {"4": [1, 170]}}) + "\nroto")
    c = TestClient(panel.crear_app(tmp_path / "estado.json"), base_url="http://localhost")
    d = c.get("/api/historico").json()
    assert d["temperatura"][0][1] == 17.0 and d["gasto"]["dias"][0]["euros"] is None
    assert c.get("/api/historico?horas=999").status_code == 422
    demo = TestClient(panel.crear_app(tmp_path / "estado.json", demo=True), base_url="http://localhost")
    assert demo.get("/api/historico?horas=168").json()["demanda"]


def test_lectura_de_contador(tmp_path, monkeypatch):
    f = tmp_path / "tarifa.local.json"
    f.write_text(json.dumps(TARIFA))
    monkeypatch.setattr(t, "TARIFA", f)
    assert t.main(["lectura", "100"]) == 0
    try:
        t.main(["lectura", "99"])
    except SystemExit:
        pass
    for mala in ("nan", "39000"):
        try:
            t.main(["lectura", mala])
        except SystemExit:
            pass
    assert len(json.loads(f.read_text())["lecturas"]) == 1
