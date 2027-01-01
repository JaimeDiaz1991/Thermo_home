"""Acceso al panel: emparejado por QR con código de un solo uso, sesiones revocables y HTTPS propio."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

COOKIE = "panel"
CODIGO_S = 300
SESION_S = 180 * 86400


def _huella(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()  # nunca se guarda el secreto en claro


def _privado(ruta: Path, contenido: bytes) -> None:
    ruta.parent.mkdir(mode=0o700, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    fd = os.open(temporal, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(contenido)
    os.replace(temporal, ruta)


def _leer(fichero: Path) -> dict:
    try:
        return json.loads(fichero.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # sin fichero o ilegible: nadie tiene acceso


def _guardar(fichero: Path, datos: dict) -> None:
    _privado(fichero, json.dumps(datos).encode())


@contextlib.contextmanager
def _exclusivo(fichero: Path):
    """Leer y reescribir sin que otra petición o proceso se cuele en medio."""
    fichero.parent.mkdir(mode=0o700, exist_ok=True)
    with open(fichero.with_name(fichero.name + ".lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def nombre_equipo(agente: str) -> str:
    return next((n for n in ("iPhone", "iPad", "Android", "Macintosh", "Windows") if n in agente), "Dispositivo")


def _es_admin(sesion: dict) -> bool:
    return sesion.get("admin", True)  # las anteriores a los roles se emparejaron desde el Mac


def _vivas(datos: dict) -> list[dict]:
    """Las no caducadas. Si quedan invitados, el último administrador usado no caduca."""
    todas = datos.get("sesiones", [])
    vivas = [s for s in todas if s["caduca"] > time.time()]
    admins = [s for s in todas if _es_admin(s)]
    if vivas and admins and not any(map(_es_admin, vivas)):
        vivas.append(max(admins, key=lambda s: s.get("ultimo", 0)))
    return vivas


def _exigir_admin(datos: dict, quien: str | None) -> None:
    """Dentro del bloqueo: a quien pide algo pueden haberlo quitado mientras llegaba la petición."""
    if quien is None:
        return  # orden dada desde el propio Mac
    actual = _buscar(_vivas(datos), quien)
    if not actual or not _es_admin(actual):
        raise PermissionError("Ya no eres administrador.")


def nuevo_codigo(fichero: Path, nombre: str = "", admin: bool = True, quien: str | None = None) -> str:
    """Invitación de un solo uso. Solo hay una viva: la nueva anula la anterior."""
    codigo = secrets.token_urlsafe(16)
    with _exclusivo(fichero):
        datos = _leer(fichero)
        _exigir_admin(datos, quien)
        _guardar(fichero, {**datos, "codigo": {
            "huella": _huella(codigo), "caduca": time.time() + CODIGO_S, "nombre": nombre, "admin": admin}})
    return codigo


def anular_codigo(fichero: Path, quien: str | None = None) -> None:
    with _exclusivo(fichero):
        datos = _leer(fichero)
        _exigir_admin(datos, quien)
        _guardar(fichero, {"sesiones": _vivas(datos)})


def invitacion_pendiente(fichero: Path) -> bool:
    c = _leer(fichero).get("codigo")
    return bool(c) and time.time() <= c["caduca"]


def canjear(fichero: Path, codigo: str, equipo: str = "") -> str | None:
    """Cambia un código vigente por una sesión. El código queda gastado."""
    with _exclusivo(fichero):
        datos = _leer(fichero)
        c = datos.get("codigo")
        if not c or time.time() > c["caduca"] or not secrets.compare_digest(c["huella"], _huella(codigo)):
            return None
        token = secrets.token_urlsafe(32)
        _guardar(fichero, {"sesiones": [*_vivas(datos), {
            "huella": _huella(token), "caduca": time.time() + SESION_S, "nombre": c.get("nombre") or equipo,
            "admin": c.get("admin", True), "ultimo": time.time()}]})
    return token


def _buscar(sesiones: list[dict], huella: str) -> dict | None:
    return next((s for s in sesiones if secrets.compare_digest(s["huella"], huella)), None)


def sesion(fichero: Path, token: str | None, equipo: str = "") -> dict | None:
    """Devuelve la sesión vigente y anota su último uso (como mucho una vez por minuto)."""
    if not token:
        return None
    huella = _huella(token)
    actual = _buscar(_vivas(_leer(fichero)), huella)
    if actual and time.time() - actual.get("ultimo", 0) >= 60:
        with _exclusivo(fichero):
            datos = _leer(fichero)  # releer: pueden haberla quitado entretanto
            actual = _buscar(_vivas(datos), huella)
            if actual:
                actual["ultimo"] = time.time()
                actual["nombre"] = actual.get("nombre") or equipo
                if _es_admin(actual):
                    actual["caduca"] = time.time() + SESION_S  # usar el panel la renueva
                _guardar(fichero, datos)
    return {**actual, "admin": _es_admin(actual)} if actual else None


def listar(fichero: Path, propia: str) -> list[dict]:
    return [{"id": s["huella"][:16], "nombre": s.get("nombre") or "Sin nombre", "admin": _es_admin(s),
             "ultimo": s.get("ultimo"), "este": s["huella"] == propia} for s in _vivas(_leer(fichero))]


def quitar(fichero: Path, ident: str, quien: str | None = None) -> bool:
    """Quita un acceso y anula la invitación pendiente. Nunca deja el panel sin administrador."""
    with _exclusivo(fichero):
        datos = _leer(fichero)
        _exigir_admin(datos, quien)
        vivas = _vivas(datos)
        resto = [s for s in vivas if s["huella"][:16] != ident]
        if len(resto) == len(vivas):
            return False
        if not any(map(_es_admin, resto)):
            raise ValueError("Es el único administrador: invita antes a otro.")
        _guardar(fichero, {"sesiones": resto})
    return True


def revocar(fichero: Path) -> int:
    with _exclusivo(fichero):
        n = len(_leer(fichero).get("sesiones", []))
        _guardar(fichero, {})
    return n


def huella_certificado(cert: Path) -> str:
    """SHA-256 tal como lo enseña el navegador, para compararlo antes de aceptar el aviso."""
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    return hashlib.sha256(der).digest().hex(" ").upper()


def ip_local() -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # no envía nada; solo elige la interfaz
            return s.getsockname()[0]
        except OSError:
            return None


def nombre_red() -> str | None:
    """Nombre del Mac en la wifi (Bonjour). No cambia cuando el router le da otra IP."""
    try:
        nombre = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                                timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return f"{nombre}.local" if re.fullmatch(r"[A-Za-z0-9-]+", nombre) else None


def certificado(carpeta: Path, ip: str | None, nombre: str | None = None) -> tuple[Path, Path]:
    """Certificado autofirmado. Con nombre de red sobrevive a un cambio de IP; sin él, se rehace."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    cert, clave = carpeta / "web.crt", carpeta / "web.key"
    ahora = datetime.now(timezone.utc)
    direcciones = [ipaddress.ip_address(x) for x in ("127.0.0.1", ip) if x]
    try:
        actual = x509.load_pem_x509_certificate(cert.read_bytes())
        san = actual.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        cubre = (nombre in san.get_values_for_type(x509.DNSName) if nombre
                 else set(direcciones) <= set(san.get_values_for_type(x509.IPAddress)))
        if cubre and clave.exists() and actual.not_valid_after_utc > ahora + timedelta(days=7):
            return cert, clave
    except (OSError, ValueError, x509.ExtensionNotFound):
        pass
    llave = ec.generate_private_key(ec.SECP256R1())
    emisor = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Panel de calefaccion")])
    nuevo = (x509.CertificateBuilder().subject_name(emisor).issuer_name(emisor).public_key(llave.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(ahora - timedelta(days=1))
             .not_valid_after(ahora + timedelta(days=397))
             .add_extension(x509.SubjectAlternativeName(
                 [*(x509.DNSName(n) for n in ("localhost", nombre) if n), *(x509.IPAddress(d) for d in direcciones)]), critical=False)
             .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
             .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
             .sign(llave, hashes.SHA256()))
    _privado(clave, llave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    _privado(cert, nuevo.public_bytes(serialization.Encoding.PEM))
    return cert, clave
