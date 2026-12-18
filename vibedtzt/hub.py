"""Gemeinsame Hilfsklassen des Servers: Anfrage-Daten, Browser-Verwaltung, Fehlerprotokoll."""
from __future__ import annotations

import json
import re
import logging
import time
from collections import deque
from dataclasses import dataclass, field

from fastapi import WebSocket
from pydantic import BaseModel



log = logging.getLogger("vibedtzt.server")
MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GB pro Datei


class LoginBody(BaseModel):
    password: str


class NewSessionBody(BaseModel):
    name: str = "Neue Session"


class MuteBody(BaseModel):
    muted: bool = True


class LockBody(BaseModel):
    locked: bool = True


class CompositionBody(BaseModel):
    bank: str = "Bank"   # Name der Bank (Unterordner)


class LayerBody(BaseModel):
    target: str | None = None   # "A" oder "B"
    mode: str | None = None     # Mischmodus von Ebene B
    opacity: float | None = None


class VideoTargetBody(BaseModel):
    # Bildschirmbereich der Vorschaufläche im Statusfenster; None = Fenster geschlossen
    x: int | None = None
    y: int | None = None
    width: int | None = None
    height: int | None = None


class HostVolumeBody(BaseModel):
    volume: int | None = None
    muted: bool | None = None


class StopAllBody(BaseModel):
    fade_out: float = 0.0


def _pretty_key(key: str) -> str:
    """'datei.wav@x1.5000' -> 'datei.wav  (1.5×, Tonhöhe beibehalten)'"""
    if "@x" not in key:
        return key
    file, speed = key.rsplit("@x", 1)
    return f"{file}  ({float(speed):g}×, Tonhöhe beibehalten)"


def short_agent(ua: str) -> str:
    """Kurzer Gerätename aus dem User-Agent, z. B. 'Android · Chrome'."""
    ua = ua or ""
    system = next((name for key, name in [("iPad", "iPad"), ("iPhone", "iPhone"), ("Android", "Android"),
                                          ("Windows", "Windows"), ("Mac OS", "macOS"), ("CrOS", "ChromeOS"),
                                          ("Linux", "Linux")] if key in ua), "")
    browser = next((name for key, name in [("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                           ("Chrome/", "Chrome"), ("Safari/", "Safari")] if key in ua), "")
    if not system and not browser:
        return ua[:24] or "unbekannt"
    return " · ".join(x for x in (system, browser) if x)


@dataclass
class ClientInfo:
    """Was der Server über einen verbundenen Browser weiß."""
    addr: str
    agent: str
    connected: float = field(default_factory=time.time)
    session: str = ""  # Session-ID, die der Browser zeigt
    bank: str = ""  # Bank-ID, die der Browser zeigt
    last: float = field(default_factory=time.time)  # letzter Request (ohne Pings)
    last_what: str = "verbunden"
    seen: float = field(default_factory=time.time)  # letztes Lebenszeichen (auch Pings)
    rtts: deque = field(default_factory=lambda: deque(maxlen=30))  # Ping-Laufzeiten in ms
    lost: int = 0  # Pings ohne Antwort (vom Browser gemeldet)
    reconnects: int = 0  # Neuverbindungen seit dem Laden der Seite
    messages: int = 0

    def net(self) -> dict:
        r = list(self.rtts)
        return {
            "rtt": r[-1] if r else None,
            "rtt_avg": round(sum(r) / len(r), 1) if r else None,
            "rtt_max": max(r) if r else None,
            "lost": self.lost,
            "reconnects": self.reconnects,
            "messages": self.messages,
        }


class _HideLocalPolling(logging.Filter):
    """Die häufigen Abfragen des Statusfensters nicht ins Zugriffsprotokoll schreiben."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/api/local/" not in record.getMessage()


_access_log = logging.getLogger("uvicorn.access")
if not any(isinstance(f, _HideLocalPolling) for f in _access_log.filters):
    _access_log.addFilter(_HideLocalPolling())


MIDI_KEY_RE = re.compile(r"(note|cc|pc):(1[0-6]|[1-9]):(1[01][0-9]|12[0-7]|[1-9]?[0-9])")


class Activity:
    """Zähler und Fehlerprotokoll für Statusfenster und Fehlersuche."""

    def __init__(self):
        self.requests = 0
        self.error_seq = 0
        self.errors: deque[dict] = deque(maxlen=50)

    def error(self, source: str, message: str) -> None:
        self.error_seq += 1
        self.errors.append({"t": time.time(), "source": source, "message": message})
        log.warning("%s: %s", source, message)


class Hub:
    """Verwaltet alle verbundenen Browser und verteilt Nachrichten."""

    def __init__(self):
        self.clients: set[WebSocket] = set()
        self.info: dict[WebSocket, ClientInfo] = {}

    def discard(self, ws: WebSocket) -> None:
        self.clients.discard(ws)
        self.info.pop(ws, None)

    def touch_addr(self, addr: str, what: str) -> None:
        """HTTP-Request einem verbundenen Browser (gleiche Adresse) zuordnen."""
        now = time.time()
        for c in self.info.values():
            if c.addr == addr:
                c.last = c.seen = now
                c.last_what = what

    async def send_all(self, message: dict) -> None:
        text = json.dumps(message)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.discard(ws)
