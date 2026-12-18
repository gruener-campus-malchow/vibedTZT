import ssl

from vibedtzt.tls import ensure_self_signed


def test_self_signed_certificate_is_created_and_reused(tmp_path):
    cert, key = ensure_self_signed(tmp_path)
    assert cert.is_file() and key.is_file()
    assert oct(key.stat().st_mode & 0o777) == "0o600"
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)  # Paar passt zusammen
    before = cert.read_bytes()
    assert ensure_self_signed(tmp_path)[0].read_bytes() == before  # wird wiederverwendet
