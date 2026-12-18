"""MIDI-Eingang am Server: Controller per USB oder Bluetooth lösen Knöpfe aus.

Nutzt ``mido`` mit dem Backend ``python-rtmidi`` (ALSA). Alle MIDI-Eingänge
werden geöffnet; neu angesteckte oder gekoppelte Geräte werden alle paar Sekunden
erkannt. Fehlt eines der Pakete, läuft der Server ohne MIDI weiter.

Ein MIDI-Ereignis wird als kurzer Text beschrieben, z. B. ``note:1:60``
(Note 60 auf Kanal 1), ``cc:10:7`` oder ``pc:1:3``. Genau dieser Text steht in
der Knopf-Zuordnung (``Button.midi``).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

RESCAN_INTERVAL = 3.0  # Sekunden zwischen Suchen nach neuen Geräten
CC_THRESHOLD = 64  # Controller lösen aus, wenn der Wert diese Schwelle überschreitet

# Eigene Ports von RAP oder Systemdurchreichungen nicht öffnen
_IGNORE = ("Midi Through", "RtMidi", "RAP ")


def event_key(msg) -> str | None:
    """Übersetzt eine mido-Nachricht in den Zuordnungstext oder None (nicht auslösend)."""
    kind = getattr(msg, "type", "")
    ch = getattr(msg, "channel", 0) + 1
    if kind == "note_on" and msg.velocity > 0:
        return f"note:{ch}:{msg.note}"
    if kind == "control_change" and msg.value >= CC_THRESHOLD:
        return f"cc:{ch}:{msg.control}"
    if kind == "program_change":
        return f"pc:{ch}:{msg.program}"
    return None


def describe(key: str | None) -> str:
    """'note:1:60' -> 'Note C4 (60) · Kanal 1'"""
    if not key:
        return "–"
    kind, ch, num = key.split(":")
    n = int(num)
    if kind == "note":
        names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
        return f"Note {names[n % 12]}{n // 12 - 1} ({n}) · Kanal {ch}"
    if kind == "cc":
        return f"CC {n} · Kanal {ch}"
    return f"Programm {n} · Kanal {ch}"


class MidiInput:
    """Hört auf alle MIDI-Eingänge und ruft ``on_event(key, port)`` auf."""

    def __init__(self, on_event: Callable[[str, str], None], port_filter: str | None = None):
        self.on_event = on_event
        self.port_filter = port_filter
        self.available = False
        self.error: str | None = None
        self.ports: dict[str, object] = {}
        self.last_event: dict | None = None
        self.events = 0
        # Controller mit Wert-Schwelle: erst wieder auslösen, wenn der Wert darunter war
        self._cc_down: set[tuple[str, int, int]] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._mido = None

    # ------------------------------------------------------------ Start/Stopp

    def start(self) -> bool:
        try:
            import mido
            mido.set_backend("mido.backends.rtmidi", load=True)
            mido.get_input_names()
        except Exception as e:  # ImportError oder kein ALSA-Sequencer
            self.error = f"MIDI nicht verfügbar: {e}"
            log.warning("%s (Pakete: mido, python-rtmidi)", self.error)
            return False
        self._mido = mido
        self.available = True
        self._thread = threading.Thread(target=self._run, name="midi", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        for port in list(self.ports.values()):
            try:
                port.close()
            except Exception:
                pass
        self.ports.clear()

    # ----------------------------------------------------------------- Ablauf

    def _wanted(self, name: str) -> bool:
        if any(name.startswith(x) for x in _IGNORE):
            return False
        return not self.port_filter or self.port_filter.lower() in name.lower()

    def rescan(self) -> None:
        try:
            names = [n for n in self._mido.get_input_names() if self._wanted(n)]
        except Exception as e:
            self.error = f"MIDI-Geräte nicht lesbar: {e}"
            return
        self.error = None
        for name in list(self.ports):
            if name not in names:
                log.info("MIDI-Gerät getrennt: %s", name)
                try:
                    self.ports.pop(name).close()
                except Exception:
                    pass
        for name in names:
            if name in self.ports:
                continue
            try:
                self.ports[name] = self._mido.open_input(
                    name, callback=lambda msg, name=name: self.handle(msg, name))
                log.info("MIDI-Gerät verbunden: %s", name)
            except Exception as e:
                log.warning("MIDI-Gerät %s nicht zu öffnen: %s", name, e)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.rescan()
            self._stop.wait(RESCAN_INTERVAL)

    def handle(self, msg, port: str = "") -> str | None:
        """Verarbeitet eine Nachricht (wird vom rtmidi-Thread aufgerufen)."""
        if getattr(msg, "type", "") == "control_change":
            cc = (port, msg.channel, msg.control)
            if msg.value < CC_THRESHOLD:
                self._cc_down.discard(cc)
                return None
            if cc in self._cc_down:
                return None  # Regler bleibt oben: nicht dauernd auslösen
            self._cc_down.add(cc)
        key = event_key(msg)
        if key is None:
            return None
        self.events += 1
        self.last_event = {"key": key, "port": port, "t": time.time()}
        try:
            self.on_event(key, port)
        except Exception as e:  # Fehler im Empfänger dürfen den MIDI-Thread nicht beenden
            log.warning("MIDI-Ereignis %s: %s", key, e)
        return key

    def status(self) -> dict:
        return {
            "available": self.available,
            "error": self.error,
            "ports": sorted(self.ports),
            "events": self.events,
            "last": self.last_event,
        }
