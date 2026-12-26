import stat
from itertools import count
from types import SimpleNamespace as NS

import pytest
from tinytuya.core import command_types as CT
from tinytuya.core.message_helper import MessagePayload

import thermo_cli as t


@pytest.fixture(params=[3.1, 3.3, 3.4, 3.5])
def disp(request):
    d = t.DispositivoSoloLectura("x" * 20, "127.0.0.1", "k" * 16, version=request.param)
    d.disabledetect = True
    return d


@pytest.mark.parametrize("cmd", [CT.CONTROL, CT.CONTROL_NEW, CT.UNBIND, CT.UPDATEDPS, CT.AP_CONFIG])
def test_bloquea_comandos(disp, cmd):
    with pytest.raises(t.EscrituraBloqueada):
        disp._encode_message(MessagePayload(cmd, b"{}"))


def test_consulta_y_latido_permitidos(disp):
    for cmd in (CT.DP_QUERY, CT.HEART_BEAT):
        assert disp._encode_message(disp.generate_payload(cmd))


def test_api_de_escritura_no_llega_a_la_red(disp, monkeypatch):
    enviados = []
    sock = NS(sendall=enviados.append, close=lambda: None, recv=lambda n: b"")
    monkeypatch.setattr(disp, "_get_socket", lambda renew: setattr(disp, "socket", sock) or True)
    with pytest.raises(t.EscrituraBloqueada):
        disp.set_value(1, True)
    assert enviados == []


def test_secreto_con_permisos_600(tmp_path, monkeypatch):
    monkeypatch.setattr(t, "SECRETOS", tmp_path / "s")
    monkeypatch.setattr(t, "FICHERO", tmp_path / "s" / "d.json")
    t.guardar_secreto({"a": 1})
    assert stat.S_IMODE(t.FICHERO.stat().st_mode) == 0o600
    assert t.cargar() == {"a": 1}


def test_esquema_e_interpretacion():
    d = NS(function={"consigna": NS(type="Integer", values="{}")},
           status_range={"huerfano": NS(type="Boolean", values="{}")},
           local_strategy={2: {"status_code": "consigna", "config_item": {
               "valueType": "Integer", "valueDesc": '{"unit":"°C","scale":1}'}}})
    e = t.esquema(d)
    f = t.interpretar("2", 215, e)
    assert (f["escalado"], f["unidad"], f["escribible_declarado"]) == (21.5, "°C", True)
    assert e["?huerfano"]["escribible_declarado"] is False
    assert t.interpretar("99", True, e)["codigo"] is None


def test_diferencias_y_correlacion():
    assert t.diferencias({"1": True}, {"1": True, "2": None}) == {"2": [None, None]}
    ev = [{"clase": "marca", "mono": 0, "texto": "subir"},
          {"clase": "cambio", "mono": 1.5, "origen": "evento", "dps": {"2": [1, 2]}},
          {"clase": "marca", "mono": 5, "texto": "apagar"},
          {"clase": "cambio", "mono": 6, "origen": "evento", "dps": {"1": [True, False]}},
          {"clase": "cambio", "mono": 40, "origen": "sondeo", "dps": {"3": [1, 2]}}]
    r = t.correlacionar(ev, 20)
    assert [len(x["cambios"]) for x in r] == [1, 1]
    assert r[0]["cambios"][0]["retardo_s"] == 1.5


def test_oculta_identificadores():
    assert "567890" not in t.ocultar("bf1234567890abcdef")


def test_ficha_no_muestra_secretos(monkeypatch, capsys):
    monkeypatch.setattr(t, "cargar", lambda: {"id": "IDSECRETO", "local_key": "CLAVESECRETA", "nombre": "Salón"})
    assert t.main(["ficha"]) == 0
    s = capsys.readouterr().out
    assert "Salón" in s and "SECRET" not in s


def test_nube_bloquea_escrituras():
    hechos = []
    api = NS(post=lambda p, *a, **k: hechos.append(p), put=None, delete=None)
    t.solo_lectura(NS(customer_api=api))
    api.post("/v1.0/m/token/terminal/expire")
    for llamada in (api.post, api.put, api.delete):
        with pytest.raises(t.EscrituraBloqueada):
            llamada("/v1.1/m/thing/abc/commands")
    assert hechos == ["/v1.0/m/token/terminal/expire"]


def test_escuchar_nube_registra_eventos_y_cierra(tmp_path, monkeypatch):
    oyentes, cerrado = [], []
    disp = NS(id="abc", status={"temp_set": 150}, set_up=False)

    def refrescar():
        g.mq = NS(add_message_listener=lambda f: (oyentes.append(f), f(
            {"protocol": 4, "data": {"devId": "abc", "status": [{"dpId": 3, "value": 155, "t": 1}]}})))

    g = NS(device_map={"abc": disp}, refresh_mq=refrescar, mq=None,
           device_repository=NS(query_devices_by_ids=lambda ids: [NS(status={"temp_set": 155})]))

    @t.contextlib.contextmanager
    def falsa():
        yield g
        cerrado.append(True)

    monkeypatch.setattr(t, "sesion_nube", falsa)
    monkeypatch.setattr(t, "cargar", lambda: {"id": "abc"})
    monkeypatch.setattr(t, "CAPTURAS", tmp_path)
    reloj = count(start=0.0, step=0.1)
    monkeypatch.setattr(t, "time", NS(monotonic=lambda: next(reloj)))
    monkeypatch.setattr(t.select, "select", lambda *a: ([], [], []))
    assert t.main(["escuchar-nube", "--segundos", "1"]) == 0
    texto = next(tmp_path.glob("nube-*.jsonl")).read_text()
    assert '"evento"' in texto and '"sondeo"' in texto and "abc" not in texto
    assert disp.set_up and cerrado


def test_informe_ignora_otros_dispositivos():
    assert t.extraer_informe({"data": {"devId": "otro", "status": []}}, "abc") is None


def test_avance_del_guion():
    assert not t.toca_avanzar(59, 0, None) and t.toca_avanzar(60, 0, None)
    assert not t.toca_avanzar(20, 0, 15) and t.toca_avanzar(23, 0, 15)


INFO = {"usuario": "U", "terminal_id": "T", "endpoint": "https://x",
        "token": {"t": 1, "uid": "u", "expire_time": 2, "access_token": "A", "refresh_token": "R"}}


@pytest.fixture
def secretos(tmp_path, monkeypatch):
    monkeypatch.setattr(t, "SECRETOS", tmp_path / "secretos")
    monkeypatch.setattr(t, "SESION", tmp_path / "secretos" / "sesion.json")
    monkeypatch.setattr(t, "CAPTURAS", tmp_path / "capturas")
    monkeypatch.setattr(t, "AGENTES", tmp_path / "agentes")
    return tmp_path


def test_vincular_guarda_token_privado_y_renovado(secretos, monkeypatch, capsys):
    info = {"terminal_id": "T", "endpoint": "https://x", **INFO["token"]}
    monkeypatch.setattr(t, "entrar_con_qr", lambda: ("U", info))
    assert t.main(["vincular"]) == 0
    assert t.SESION.stat().st_mode & 0o777 == 0o600
    assert INFO["token"]["refresh_token"] + "\n" not in capsys.readouterr().out
    s = t.cargar_sesion()
    t.GuardarToken(s).update_token({**INFO["token"], "refresh_token": "NUEVO"})
    assert t.cargar_sesion()["token"]["refresh_token"] == "NUEVO"
    assert t.SESION.stat().st_mode & 0o777 == 0o600


def test_vigilar_anota_cambios_y_no_cierra_la_sesion(secretos, monkeypatch):
    parado = []

    def refrescar():
        g.mq = NS(stop=lambda: parado.append(True), add_message_listener=lambda f: f(
            {"protocol": 4, "data": {"devId": "abc", "status": [{"dpId": 19, "value": "heating"}]}}))

    g = NS(device_map={"abc": NS(id="abc", status={}, set_up=False)}, mq=None,
           refresh_mq=refrescar, update_device_cache=lambda: None,
           device_repository=NS(query_devices_by_ids=lambda ids: [NS(status={"temp_set": 1})]))
    monkeypatch.setattr(t, "cargar", lambda: {"id": "abc"})
    monkeypatch.setattr(t, "cargar_sesion", lambda: dict(INFO))
    monkeypatch.setattr(t, "crear_gestor", lambda s, o=None: g)
    assert t.main(["vigilar", "--segundos", "1", "--sondeo", "0"]) == 0
    texto = next(t.CAPTURAS.glob("vigilancia-*.jsonl")).read_text()
    assert '"heating"' in texto and '"sondeo"' in texto and "abc" not in texto
    assert parado  # y no hay user_repository: nunca llama a unload


def test_servicio_instala_y_quita(secretos, monkeypatch):
    ordenes = []
    monkeypatch.setattr(t.subprocess, "run",
                        lambda a, **k: ordenes.append(a[1]) or NS(returncode=0, stderr=""))
    monkeypatch.setattr(t, "cargar", lambda: {"id": "abc"})
    monkeypatch.setattr(t, "cargar_sesion", lambda: dict(INFO))
    assert t.main(["servicio", "instalar"]) == 0
    plist = t.AGENTES / f"{t.ETIQUETA}.plist"
    assert b"vigilar" in plist.read_bytes() and b'"R"' not in plist.read_bytes()
    assert t.main(["servicio", "quitar"]) == 0
    assert not plist.exists() and ordenes == ["bootout", "bootstrap", "bootout"]


def test_sin_sesion_guardada_avisa(secretos):
    with pytest.raises(SystemExit, match="vincular"):
        t.cargar_sesion()


def test_instalar_sin_sesion_no_detiene_servicio(secretos, monkeypatch):
    monkeypatch.setattr(t, "cargar", lambda: {"id": "abc"})

    def launchctl_inesperado(*args, **kwargs):
        pytest.fail("No debe llamar a launchctl sin una sesión guardada")

    monkeypatch.setattr(t.subprocess, "run", launchctl_inesperado)
    with pytest.raises(SystemExit, match="vincular"):
        t.main(["servicio", "instalar"])
