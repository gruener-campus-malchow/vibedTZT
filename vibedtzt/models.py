"""Datenmodell: Session -> Bänke -> Knöpfe. Wird als JSON auf dem Server gespeichert."""
from __future__ import annotations

import re
import uuid

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
# MIDI-Zuordnung: "note:<kanal 1-16>:<nummer 0-127>", ebenso "cc:…" und "pc:…"
# Tastatur-Taste eines Knopfs: Ziffer, Buchstabe (inkl. Umlaute) oder F1–F12
KEY_RE = re.compile(r"^([0-9A-ZÄÖÜ]|F([1-9]|1[0-2]))$")
MIDI_RE = re.compile(r"^(note|cc|pc):([1-9]|1[0-6]):([0-9]{1,3})$")


def _check_midi(v: str | None) -> str | None:
    if v in (None, ""):
        return None
    m = MIDI_RE.match(v)
    if not m or int(m.group(3)) > 127:
        raise ValueError(f"Ungültige MIDI-Zuordnung: {v}")
    return v


def new_id() -> str:
    return uuid.uuid4().hex[:10]


class Button(BaseModel):
    id: str = Field(default_factory=new_id)
    # Audio-Sample, Video oder Bild (zweiter Bildschirm) oder Live-Ebene (Kamera/Stream über dem Video)
    kind: Literal["audio", "video", "live"] = "audio"
    label: str = ""
    color: str = "#3a6ea5"
    file: str | None = None  # Dateiname im Audio-Pool
    row: int = Field(0, ge=0)
    col: int = Field(0, ge=0)
    volume: float = Field(1.0, ge=0.0, le=2.0)
    speed: float = Field(1.0, ge=0.25, le=4.0)
    loop: bool = False
    # keep_pitch=True: Speed ändert nur das Tempo, nicht die Tonhöhe (vorab berechnet)
    keep_pitch: bool = False
    # overlay=True: spielt über laufende Sounds. False: stoppt beim Start alle anderen.
    overlay: bool = True
    # toggle=True: erneuter Druck stoppt den laufenden Sound dieses Knopfs.
    # toggle=False: erneuter Druck startet ihn zusätzlich noch einmal.
    toggle: bool = True
    # Was ein erneuter Druck bei toggle=True macht: stoppen, pausieren/fortsetzen,
    # an den Anfang springen oder "std" = Standard der Session (Session.again_default).
    again: Literal["std", "stop", "pause", "restart"] = "std"
    # Video: Start- und Endpunkt in Sekunden (auch für Vorschaubild und Kompositionen)
    start: float = Field(0.0, ge=0.0, le=86400.0)
    end: float | None = Field(None, ge=0.0, le=86400.0)
    # Nur Bild (Video-Knopf mit Bilddatei): Standzeit in Sekunden, None = bis gestoppt/ersetzt
    image_time: float | None = Field(None, ge=0.1, le=86400.0)
    fade_in: float = Field(0.0, ge=0.0, le=60.0)
    fade_out: float = Field(0.0, ge=0.0, le=60.0)
    midi: str | None = None  # MIDI-Signal, das diesen Knopf auslöst, z. B. "note:1:60"
    key: str | None = None   # Taste im Browser (gilt in der angezeigten Bank), z. B. "Q"
    # Nur Video: am Ende das letzte Bild stehen lassen statt Schwarz
    hold_last_frame: bool = False
    mute: bool = False  # Nur Video: ohne Ton abspielen
    # Nur Video: eigenes mpv-Fenster hält die Datei pausiert bereit (startet ohne Ladezeit)
    preload: bool = False
    # Nur Video, mit Loop: abwechselnd vorwärts und rückwärts (vorab mit ffmpeg berechnet)
    pingpong: bool = False
    # Nur Live-Ebene: Quelle (/dev/videoN, srt://…, udp://…, rtsp://…, test) und Mischung
    live_source: str = Field("", max_length=500)
    live_mode: Literal["screen", "lighten", "add", "multiply", "difference", "over", "pip", "key"] = "screen"
    live_opacity: float = Field(1.0, ge=0.0, le=1.0)
    live_size: float = Field(0.33, ge=0.05, le=1.0)  # Bild im Bild: Anteil der Breite
    live_corner: Literal["tl", "tr", "bl", "br", "c"] = "br"
    live_key: str = "#00ff00"  # Chroma-Key-Farbe
    live_similarity: float = Field(0.25, ge=0.01, le=1.0)
    live_mirror: bool = False

    @field_validator("midi")
    @classmethod
    def _midi(cls, v: str | None) -> str | None:
        return _check_midi(v)

    @field_validator("key")
    @classmethod
    def _key(cls, v: str | None) -> str | None:
        if v in (None, ""):
            return None
        v = v.upper()
        if not KEY_RE.match(v):
            raise ValueError(f"Ungültige Taste: {v}")
        return v

    @field_validator("color", "live_key")
    @classmethod
    def _color(cls, v: str) -> str:
        return _check_color(v)


def _check_color(v: str) -> str:
    if not COLOR_RE.match(v):
        raise ValueError("Farbe muss im Format #rrggbb sein")
    return v.lower()


class Bank(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str = "Bank"
    color: str = "#3a6ea5"  # Hauptfarbe der Bank, Knopffarben sind Nuancen davon
    rows: int = Field(4, ge=1, le=16)
    cols: int = Field(4, ge=1, le=16)
    buttons: list[Button] = Field(default_factory=list)

    @field_validator("color")
    @classmethod
    def _color(cls, v: str) -> str:
        return _check_color(v)


class Playlist(BaseModel):
    """Ablauf: verkettete Knöpfe (IDs, auch aus verschiedenen Bänken; Wiederholung erlaubt)."""
    id: str = Field(default_factory=new_id)
    name: str = Field("Playlist", max_length=80)
    items: list[str] = Field(default_factory=list, max_length=500)
    auto: bool = False  # nach dem Ende eines Eintrags automatisch den nächsten starten
    loop: bool = False  # nach dem letzten Eintrag wieder von vorn


class Session(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str = "Neue Session"
    banks: list[Bank] = Field(default_factory=lambda: [Bank(name="Bank 1")])
    # Eigene Farb-Presets, für alle im Team gleich
    color_presets: list[str] = Field(default_factory=list, max_length=64)
    midi_stop_all: str | None = None  # MIDI-Signal für „Alles stoppen“
    playlists: list[Playlist] = Field(default_factory=list, max_length=100)
    # Standard für Knöpfe mit again="std"
    again_default: Literal["stop", "pause", "restart"] = "stop"

    @model_validator(mode="before")
    @classmethod
    def _migrate_again(cls, data):
        # v0.4.9 speicherte again="stop" als Vorgabe, kannte aber noch keinen Session-Standard:
        # solche Knöpfe folgen jetzt dem Standard ("std").
        if isinstance(data, dict) and "again_default" not in data:
            for bank in data.get("banks") or []:
                for b in (bank.get("buttons") or []) if isinstance(bank, dict) else []:
                    if isinstance(b, dict) and b.get("again") == "stop":
                        b["again"] = "std"
        return data

    @field_validator("midi_stop_all")
    @classmethod
    def _midi_stop(cls, v: str | None) -> str | None:
        return _check_midi(v)

    @field_validator("color_presets")
    @classmethod
    def _presets(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for c in v:
            c = _check_color(c)
            if c not in out:
                out.append(c)
        return out

    def buttons(self):
        for bank in self.banks:
            yield from bank.buttons

    def find_button(self, button_id: str) -> Button | None:
        return next((b for b in self.buttons() if b.id == button_id), None)

    def files(self) -> set[str]:
        return {b.file for b in self.buttons() if b.file}

    def video_buttons(self):
        return (b for b in self.buttons() if b.kind == "video")

    def audio_buttons(self):
        return (b for b in self.buttons() if b.kind == "audio")

    def stretched(self) -> set[tuple[str, float]]:
        """(Datei, Speed) für alle Knöpfe, die mit gleicher Tonhöhe abgespielt werden."""
        return {(b.file, b.speed) for b in self.audio_buttons() if b.file and b.keep_pitch and b.speed != 1.0}
