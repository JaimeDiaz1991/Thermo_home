from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

import acceso
import panel
import thermo_cli as t

CAB = {"x-panel": "1"}


@pytest.fixture
def web(tmp_path):
    claves = tmp_path / "web.json"
    app = panel.crear_app(tmp_path / "estado.json", claves=claves)
    return claves, TestClient(app, base_url="https://localhost", follow_redirects=False)


def test_sin_emparejar_no_se_ve_nada(web):
    _, c = web
    for ruta in ("/api/estado", "/api/historico", "/api/ahorro"):
        assert c.get(ruta).status_code == 401
    assert c.post("/api/presencia", json={"en_casa": False}, headers=CAB).status_code == 401
    for ruta in ("/", "/index.html", "/app.js"):
        assert c.get(ruta).headers["location"] == "/entrar"
    assert c.get("/entrar").status_code == 200 and c.get("/estilo.css").status_code == 200


def test_codigo_de_un_solo_uso_y_revocable(web):
    claves, c = web
    codigo = acceso.nuevo_codigo(claves)
    assert codigo not in claves.read_text() and claves.stat().st_mode & 0o777 == 0o600
    r = c.post("/api/entrar", json={"codigo": codigo}, headers=CAB)
    galleta = r.headers["set-cookie"].lower()
    assert r.status_code == 200 and "httponly" in galleta and "secure" in galleta and "samesite=strict" in galleta
    assert c.get("/api/estado").status_code == 200
    assert c.post("/api/entrar", json={"codigo": codigo}, headers=CAB).status_code == 401
    assert acceso.revocar(claves) == 1
    assert c.get("/api/estado").status_code == 401


def test_codigo_caducado(web, monkeypatch):
    claves, c = web
    codigo = acceso.nuevo_codigo(claves)
    ahora = acceso.time.time()
    monkeypatch.setattr(acceso.time, "time", lambda: ahora + 301)
    assert c.post("/api/entrar", json={"codigo": codigo}, headers=CAB).status_code == 401


def _entrar(c, codigo, agente="iPhone"):
    c.cookies.clear()
    assert c.post("/api/entrar", json={"codigo": codigo}, headers={**CAB, "user-agent": agente}).status_code == 200
    return c.cookies.get(acceso.COOKIE)


def test_solo_el_administrador_invita_y_quita(web):
    claves, c = web
    jefe = _entrar(c, acceso.nuevo_codigo(claves))
    assert c.get("/api/estado").json()["admin"] is True
    r = c.post("/api/accesos/invitar", json={"nombre": " Ana "}, headers=CAB)
    assert r.status_code == 200 and r.json()["qr"].startswith("data:image/svg+xml;base64,")
    enlace = r.json()["enlace"]
    assert "/entrar#" in enlace
    _entrar(c, enlace.split("#")[1])
    assert c.get("/api/estado").json()["admin"] is False
    assert c.get("/api/accesos").status_code == 403
    assert c.post("/api/accesos/invitar", json={"nombre": "x", "admin": True}, headers=CAB).status_code == 403
    assert c.post("/api/accesos/quitar", json={"ident": "0"}, headers=CAB).status_code == 403
    assert c.post("/api/accesos/anular", json={}, headers=CAB).status_code == 403
    ana = c.cookies.get(acceso.COOKIE)
    c.cookies.clear()
    c.cookies.set(acceso.COOKIE, jefe)
    lista = c.get("/api/accesos").json()["dispositivos"]
    assert [(d["nombre"], d["admin"], d["este"]) for d in lista] == [("iPhone", True, True), ("Ana", False, False)]
    assert c.post("/api/accesos/quitar", json={"ident": lista[0]["id"]}, headers=CAB).status_code == 409
    assert c.post("/api/accesos/quitar", json={"ident": lista[1]["id"]}, headers=CAB).status_code == 200
    c.cookies.clear()
    c.cookies.set(acceso.COOKIE, ana)
    assert c.get("/api/estado").status_code == 401


def test_quitar_o_anular_invalida_la_invitacion_pendiente(web):
    claves, c = web
    _entrar(c, acceso.nuevo_codigo(claves))
    otro = acceso.nuevo_codigo(claves, "otro", True)
    assert c.post("/api/accesos/anular", json={}, headers=CAB).status_code == 200
    assert acceso.canjear(claves, otro) is None
    segundo = acceso.canjear(claves, acceso.nuevo_codigo(claves, "dos", True))
    pendiente = acceso.nuevo_codigo(claves, "tres", True)
    ident = acceso.listar(claves, "")[1]["id"]
    assert acceso.quitar(claves, ident) and acceso.canjear(claves, pendiente) is None
    assert acceso.sesion(claves, segundo) is None


def test_sesion_anterior_a_los_roles_es_administradora(web):
    claves, c = web
    claves.write_text(acceso.json.dumps({"sesiones": [
        {"huella": acceso._huella("vieja"), "caduca": acceso.time.time() + 100}]}))
    c.cookies.set(acceso.COOKIE, "vieja")
    assert c.get("/api/estado", headers={"user-agent": "Mozilla iPhone"}).json()["admin"] is True
    assert c.get("/api/accesos").json()["dispositivos"][0]["nombre"] == "iPhone"


def test_quitado_con_la_peticion_a_medias_no_puede_hacer_nada(web):
    claves, c = web
    _entrar(c, acceso.nuevo_codigo(claves))
    _entrar(c, acceso.nuevo_codigo(claves, "dos", True))
    lista = acceso.listar(claves, "")
    segundo = acceso._leer(claves)["sesiones"][1]["huella"]
    assert acceso.quitar(claves, lista[1]["id"])  # lo quitan después de pasar el control de entrada
    for orden in (lambda: acceso.nuevo_codigo(claves, "x", True, quien=segundo),
                  lambda: acceso.anular_codigo(claves, quien=segundo),
                  lambda: acceso.quitar(claves, lista[0]["id"], quien=segundo)):
        with pytest.raises(PermissionError):
            orden()


def test_nunca_quedan_invitados_sin_administrador(web, monkeypatch):
    claves, c = web
    inicio = acceso.time.time()
    reloj = [inicio]
    monkeypatch.setattr(acceso.time, "time", lambda: reloj[0])
    jefe = acceso.canjear(claves, acceso.nuevo_codigo(claves))
    reloj[0] = inicio + 100 * 86400
    acceso.canjear(claves, acceso.nuevo_codigo(claves, "invitado", False))
    reloj[0] = inicio + 200 * 86400
    assert [d["admin"] for d in acceso.listar(claves, "")] == [False, True]
    assert acceso.sesion(claves, jefe)["caduca"] == reloj[0] + acceso.SESION_S


def test_los_cambios_de_accesos_exigen_la_cabecera_propia(web):
    claves, c = web
    _entrar(c, acceso.nuevo_codigo(claves))
    for ruta, cuerpo in (("invitar", {"nombre": "x"}), ("anular", {}), ("quitar", {"ident": "0"})):
        assert c.post("/api/accesos/" + ruta, json=cuerpo).status_code == 422
    assert "frame-ancestors 'none'" in c.get("/api/estado").headers["content-security-policy"]


def test_certificado_privado_y_se_rehace_al_cambiar_de_ip(tmp_path):
    cert, clave = acceso.certificado(tmp_path, "192.168.1.2")
    antes = cert.read_bytes()
    assert clave.stat().st_mode & 0o777 == 0o600
    assert acceso.certificado(tmp_path, "192.168.1.2")[0].read_bytes() == antes
    assert acceso.certificado(tmp_path, "192.168.1.3")[0].read_bytes() != antes


def test_con_nombre_de_red_el_certificado_sobrevive_al_cambio_de_ip(tmp_path):
    cert, _ = acceso.certificado(tmp_path, "192.168.1.2", "Mi-Mac.local")
    antes = cert.read_bytes()
    assert acceso.certificado(tmp_path, "192.168.1.3", "Mi-Mac.local")[0].read_bytes() == antes
    assert acceso.certificado(tmp_path, "192.168.1.3", "Otro.local")[0].read_bytes() != antes


def test_la_invitacion_usa_la_direccion_estable(tmp_path):
    claves = tmp_path / "web.json"
    app = panel.crear_app(tmp_path / "estado.json", claves=claves, anfitrion="Mi-Mac.local")
    c = TestClient(app, base_url="https://192.168.1.2:8000")
    _entrar(c, acceso.nuevo_codigo(claves))
    r = c.post("/api/accesos/invitar", json={"nombre": "x"}, headers=CAB)
    assert r.json()["enlace"].startswith("https://Mi-Mac.local:8000/entrar#")


def test_host_raro_y_cuerpo_enorme_rechazados(web):
    _, c = web
    assert c.get("/api/estado", headers={"host": "localhost:/entrar?"}).status_code == 400
    assert c.post("/api/entrar", json={"codigo": "x" * 5000}, headers=CAB).status_code == 413


def test_sin_cifrado_solo_en_local():
    with pytest.raises(SystemExit):
        t.main(["web", "--sin-cifrado"])
