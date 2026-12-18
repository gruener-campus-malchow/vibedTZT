"""HTTPS für vibedTZT: selbstsigniertes Zertifikat erzeugen oder ein eigenes verwenden.

Browser erlauben Web MIDI (MIDI-Controller am Handy/Tablet) nur auf sicheren
Seiten (HTTPS oder localhost). Ohne eigenes Zertifikat erzeugt der Server beim
ersten Start ein selbstsigniertes unter <data>/tls/. Der Browser warnt dann
einmal pro Gerät („Verbindung nicht privat“ -> Erweitert -> Weiter).

Ein „richtiges“ Zertifikat (z. B. Let's Encrypt für einen eigenen Domainnamen)
kann mit --cert/--key angegeben werden.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

VALID_DAYS = 3650


def _names_and_ips() -> tuple[list[str], list[str]]:
    from .qrwindow import lan_addresses

    host = socket.gethostname()
    names = list(dict.fromkeys([host, f"{host}.local", "localhost"]))
    ips = list(dict.fromkeys(["127.0.0.1", *lan_addresses()]))
    return names, ips


def _covers(cert: Path, ips: list[str]) -> bool:
    """Prüft, ob das vorhandene Zertifikat die aktuellen LAN-Adressen enthält (sonst neu erzeugen)."""
    try:
        from cryptography import x509
    except ImportError:
        return True  # ohne cryptography nicht prüfbar – vorhandenes behalten
    try:
        c = x509.load_pem_x509_certificate(cert.read_bytes())
        san = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = {str(x) for x in san.get_values_for_type(x509.IPAddress)}
        return set(ips) <= have
    except Exception:  # noqa: BLE001 – kaputte Datei: neu erzeugen
        return False


def _make_with_cryptography(cert: Path, key: Path, names: list[str], ips: list[str]) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    k = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0]),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "vibedTZT")])
    now = dt.datetime.now(dt.timezone.utc)
    san = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    c = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
         .public_key(k.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=VALID_DAYS))
         .add_extension(x509.SubjectAlternativeName(san), critical=False)
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .sign(k, hashes.SHA256()))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))


def _make_with_openssl(cert: Path, key: Path, names: list[str], ips: list[str]) -> None:
    exe = shutil.which("openssl")
    if not exe:
        raise RuntimeError("Weder das Python-Paket 'cryptography' noch 'openssl' ist installiert "
                           "(sudo apt install openssl)")
    san = ",".join([f"DNS:{n}" for n in names] + [f"IP:{i}" for i in ips])
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "req.cnf"
        cfg.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                       f"[dn]\nCN={names[0]}\nO=vibedTZT\n"
                       f"[ext]\nsubjectAltName={san}\nbasicConstraints=critical,CA:FALSE\n")
        subprocess.run([exe, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-days", str(VALID_DAYS), "-keyout", str(key), "-out", str(cert),
                        "-config", str(cfg)], check=True, capture_output=True)


def ensure_self_signed(data_dir: str | Path) -> tuple[Path, Path]:
    """Liefert (Zertifikat, Schlüssel) unter <data>/tls/ und erzeugt sie bei Bedarf neu."""
    d = Path(data_dir) / "tls"
    d.mkdir(parents=True, exist_ok=True)
    cert, key = d / "cert.pem", d / "key.pem"
    names, ips = _names_and_ips()
    if cert.is_file() and key.is_file() and _covers(cert, ips):
        return cert, key
    try:
        _make_with_cryptography(cert, key, names, ips)
    except ImportError:
        _make_with_openssl(cert, key, names, ips)
    key.chmod(0o600)
    log.info("Selbstsigniertes HTTPS-Zertifikat erzeugt: %s (für %s)", cert, ", ".join(names + ips))
    return cert, key
