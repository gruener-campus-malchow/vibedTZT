"""Einfacher Passwort-Login mit signiertem Cookie (ein gemeinsames Passwort fürs Team)."""
from __future__ import annotations

import hashlib
import hmac
import time

COOKIE = "rap_token"
LIFETIME = 60 * 60 * 24 * 30  # 30 Tage, damit Geräte während der Spielzeit eingeloggt bleiben


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(secret: str, pw_hash: str, now: float | None = None) -> str:
    expires = int((now or time.time()) + LIFETIME)
    # Der Passwort-Hash fließt mit ein: Passwort ändern meldet alle Geräte ab.
    return f"{expires}.{_sign(secret, f'{expires}.{pw_hash}')}"


def check_token(secret: str, pw_hash: str, token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    expires, sig = token.split(".", 1)
    if not expires.isdigit() or int(expires) < (now or time.time()):
        return False
    return hmac.compare_digest(sig, _sign(secret, f"{expires}.{pw_hash}"))
