"""Video-Wiedergabe über mpv: Vollbild auf dem zweiten Bildschirm.

Der Server startet einen mpv-Prozess im Leerlauf (schwarzes Bild, „Hauptdeck“) und
steuert ihn über dessen JSON-IPC-Schnittstelle. Video-Knöpfe mit „Video vorladen“
bekommen zusätzlich je ein eigenes mpv-Fenster am selben Ort, das die Datei pausiert
auf dem ersten Bild bereithält. Beim Knopfdruck wird dieses Fenster nur per „immer oben“
nach vorn geholt und gestartet – ohne Öffnen und Dekodieren der Datei.

Wohin das Bild geht:

* Ist ein zweiter Bildschirm angeschlossen (xrandr), läuft mpv dort im Vollbild.
* Sonst als kleine Vorschau im Statusfenster über dem QR-Code: Das Statusfenster
  meldet die Bildschirmposition seiner Vorschaufläche, mpv legt dort ein rahmenloses
  Fenster darüber. Ohne Statusfenster erscheint ein kleines Fenster oben rechts.

Unter Wayland läuft mpv über XWayland, weil nur X11-Fenster sich selbst platzieren und
nach oben holen können. Steckt man während des Betriebs einen Bildschirm an oder ab,
wechselt die Ausgabe, sobald gerade kein Video läuft.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)
IN_GRAPH = -1  # Deck.live_track: Live-Quelle steckt als Quellfilter im Graphen
TRIM_SEP = "#t="


def trim_spec(path: str, start: float = 0.0, end: float | None = None) -> str:
    """Schlüssel aus Datei und Start/Ende (für vorgeladene Decks)."""
    if not start and not end:
        return str(path)
    return f"{path}{TRIM_SEP}{float(start or 0):.3f},{'' if end is None else f'{float(end):.3f}'}"


def parse_spec(spec: str) -> tuple[str, float, float | None]:
    if TRIM_SEP not in spec:
        return spec, 0.0, None
    path, t = spec.rsplit(TRIM_SEP, 1)
    s, _, e = t.partition(",")
    return path, float(s or 0), (float(e) if e else None)


def _opt(v: float | None) -> str:
    return "none" if v is None else f"{v:.3f}"

VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".mpg", ".mpeg"}
WATCH_INTERVAL = 3.0
FADE_STEPS_PER_S = 30


def is_video(name: str) -> bool:
    return Path(name).suffix.lower() in VIDEO_EXTENSIONS


# ----------------------------------------------------------------- Monitore

@dataclass
class Monitor:
    name: str
    width: int
    height: int
    x: int
    y: int
    primary: bool


def parse_monitors(text: str) -> list[Monitor]:
    """Wertet ``xrandr --listmonitors`` aus."""
    out = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        flags, geo, name = parts[1], parts[2], parts[-1]
        try:
            w, rest = geo.split("/", 1)
            h = rest.split("x", 1)[1].split("/", 1)[0]
            _, x, y = rest.split("+")
            out.append(Monitor(name, int(w), int(h), int(x), int(y), "*" in flags))
        except (ValueError, IndexError):
            continue
    return out


def list_monitors() -> list[Monitor]:
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return []
    try:
        txt = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_monitors(txt)


INTERNAL_PANELS = ("eDP", "LVDS", "DSI")


def external_monitor(monitors: list[Monitor]) -> Monitor | None:
    """Der Bildschirm für das Publikum: der erste, der nicht der Hauptbildschirm ist.

    Unter Wayland (XWayland) und manchmal unter X11 ist kein Bildschirm als Hauptbildschirm
    markiert; dann gilt das eingebaute Laptop-Display (eDP/LVDS/DSI) als Hauptbildschirm.
    """
    if len(monitors) < 2:
        return None
    main = next((m for m in monitors if m.primary), None) \
        or next((m for m in monitors if m.name.startswith(INTERNAL_PANELS)), None) or monitors[0]
    return next(m for m in monitors if m is not main)


# ------------------------------------------------------------- Grafiksitzung

def session_type() -> str | None:
    """'x11', 'wayland' oder None (kein Bildschirm)."""
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland":
        return "wayland"
    return "x11" if os.environ.get("DISPLAY") else None


def mpv_env() -> dict:
    """Umgebung für mpv. Unter Wayland läuft mpv über XWayland: Nur dort kann ein Programm
    Fenster selbst platzieren und „immer oben“ umschalten (das Statusfenster läuft als
    Tk-Programm ohnehin über XWayland, die Koordinaten passen also zusammen)."""
    env = dict(os.environ)
    if env.get("DISPLAY"):
        env.pop("WAYLAND_DISPLAY", None)
    return env


# ---------------------------------------------------------------- mpv-IPC

class MpvError(RuntimeError):
    pass


class Mpv:
    """Ein mpv-Prozess mit JSON-IPC über einen Unix-Socket."""

    def __init__(self, binary: str, args: list[str], on_event: Callable[[dict], None], env: dict | None = None):
        self.binary, self.args, self.on_event, self.env = binary, args, on_event, env
        self._dir = tempfile.mkdtemp(prefix="vibedtzt-mpv-")
        self.sock_path = os.path.join(self._dir, "ipc.sock")
        self.proc: subprocess.Popen | None = None
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()
        self._pending: dict[int, list] = {}
        self._next_id = 1

    def start(self, timeout: float = 8.0) -> None:
        self.proc = subprocess.Popen(
            [self.binary, *self.args, f"--input-ipc-server={self.sock_path}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=self.env)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                err = (self.proc.stderr.read() or b"").decode(errors="replace").strip()
                raise MpvError(f"mpv beendet sich sofort: {err[-300:] or self.proc.returncode}")
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(self.sock_path)
                self._sock = s
                break
            except OSError:
                time.sleep(0.05)
        else:
            self.close()
            raise MpvError("mpv antwortet nicht")
        threading.Thread(target=self._reader, name="mpv-ipc", daemon=True).start()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self._sock is not None

    def _reader(self) -> None:
        buf = b""
        sock = self._sock
        while True:
            try:
                chunk = sock.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                rid = msg.get("request_id")
                if rid in self._pending:
                    slot = self._pending.pop(rid)
                    slot[1] = msg
                    slot[0].set()
                elif "event" in msg:
                    try:
                        self.on_event(msg)
                    except Exception as e:
                        log.warning("mpv-Ereignis %s: %s", msg.get("event"), e)
        self._sock = None
        for slot in list(self._pending.values()):
            slot[0].set()

    def command(self, *args, timeout: float = 2.0):
        if not self.alive():
            raise MpvError("mpv läuft nicht")
        with self._lock:
            rid = self._next_id
            self._next_id += 1
            slot = [threading.Event(), None]
            self._pending[rid] = slot
            self._sock.sendall(json.dumps({"command": list(args), "request_id": rid}).encode() + b"\n")
        if not slot[0].wait(timeout):
            self._pending.pop(rid, None)
            raise MpvError(f"mpv: keine Antwort auf {args[0]}")
        msg = slot[1]
        if msg is None:
            raise MpvError("mpv-Verbindung getrennt")
        if msg.get("error") not in (None, "success"):
            raise MpvError(f"mpv {args[0]}: {msg['error']}")
        return msg.get("data")

    def set(self, prop: str, value) -> None:
        self.command("set_property", prop, value)

    def close(self) -> None:
        try:
            if self.alive():
                self.command("quit", timeout=1.0)
        except MpvError:
            pass
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        shutil.rmtree(self._dir, ignore_errors=True)


# ------------------------------------------------------------ Videoplayer

BASE_ARGS = [
    "--no-config", "--idle=yes", "--force-window=yes", "--no-terminal", "--really-quiet",
    "--no-osc", "--osd-level=0", "--no-input-default-bindings", "--input-vo-keyboard=no",
    "--cursor-autohide=always", "--hwdec=auto-safe", "--volume-max=200", "--keep-open=no",
    "--audio-pitch-correction=yes", "--stop-screensaver=yes", "--title=vibedTZT Video",
    "--image-display-duration=inf",
]
# Vorgeladene Decks: Datei geladen, pausiert, stumm, schwarz; bleibt am Ende geladen.
PRELOAD_ARGS = ["--pause=yes", "--keep-open=yes", "--volume=0", "--brightness=-100",
                "--title=vibedTZT Video (vorgeladen)", "--x11-name=vibedtzt-video-preload"]
DEFAULT_PRELOAD = 6
BLACK_BASE = "av://lavfi:color=c=black:s=1920x1080:r=25"  # Grundfläche für die Live-Ebene


def default_vo(binary: str | None) -> list[str]:
    """mpv 0.37 (Mint 22, Ubuntu 24.04) zeichnet mit der Standardausgabe „gpu“ ein pausiert
    geladenes Video nicht – das vorgeladene Fenster bliebe schwarz. „gpu-next“ (libplacebo,
    ab mpv 0.39 ohnehin Standard) hat das Problem nicht. Eigene mpv-Optionen gehen über
    die Umgebungsvariable RAP_MPV_ARGS, z. B. RAP_MPV_ARGS="--vo=gpu --hwdec=no"."""
    if not binary:
        return []
    try:
        out = subprocess.run([binary, "--no-config", "--vo=help"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return ["--vo=gpu-next"] if "gpu-next" in out else []


class Deck:
    """Ein mpv-Fenster am Ausgabeziel.

    Das Hauptdeck (button=None) lädt Dateien erst beim Knopfdruck und zeigt im Leerlauf
    Schwarz. Ein vorgeladenes Deck hält die Datei eines Knopfs pausiert auf dem ersten
    Bild bereit; beim Druck wird es nur nach oben geholt und gestartet.
    Sichtbar ist immer das Deck, das „immer oben“ hat (VideoPlayer.shown).
    """

    def __init__(self, player: "VideoPlayer", button: str | None = None, path: str | None = None):
        self.player, self.button, self.path = player, button, path
        self.mpv: Mpv | None = None
        self.ontop = False
        self.ready = False   # Datei geladen, erstes Bild bereit
        self.dirty = False   # wurde abgespielt, steht nicht mehr am Anfang
        self.failed: str | None = None
        self.key: str | None = None  # Ausgabeziel, für das das Fenster angelegt wurde
        self.live_track: int | None = None  # ID der zugeschalteten Live-Videospur
        self.live_base: int | None = None   # ID der eigenen Videospur darunter
        self.live_pending = False           # Live-Ebene nach dem Laden der Datei zuschalten
        self.black = False                  # Hauptdeck zeigt die schwarze Grundfläche für Live
        self.t0 = 0.0                       # Startpunkt der vorgeladenen Datei

    @property
    def main(self) -> bool:
        return self.button is None

    def alive(self) -> bool:
        return self.mpv is not None and self.mpv.alive()

    def start(self, key: str, args: list[str], ontop: bool) -> None:
        p = self.player
        extra = ["--ontop"] if ontop else []
        if not self.main:
            extra += PRELOAD_ARGS
        self.mpv = Mpv(p.binary, BASE_ARGS + args + extra + p.extra_args,
                       lambda msg: p._on_event(self, msg), env=mpv_env())
        self.mpv.start()
        self.ontop, self.key = ontop, key
        for prop in ("time-pos", "duration", "eof-reached"):
            self.mpv.command("observe_property", 0, prop)
        if self.path:
            path, start, end = parse_spec(self.path)
            self.t0 = start
            self.mpv.set("start", _opt(start or None))
            self.mpv.set("end", _opt(end))
            self.mpv.command("loadfile", path, "replace")

    def set_ontop(self, on: bool) -> None:
        if self.ontop != on and self.alive():
            self.mpv.set("ontop", on)
            self.ontop = on

    def close(self) -> None:
        if self.mpv:
            self.mpv.close()
        self.mpv = None


class VideoPlayer:
    """Spielt Video-Knöpfe ab. Es läuft immer höchstens ein Video.

    Video-Knöpfe mit „Video vorladen“ bekommen ein eigenes, pausiertes mpv-Fenster
    (höchstens ``preload_limit``), die übrigen laufen über das Hauptdeck.
    """

    def __init__(self, on_change: Callable[[], None] | None = None, extra_args: list[str] | None = None,
                 force_target: str | None = None, preload_limit: int = DEFAULT_PRELOAD):
        self.binary = shutil.which("mpv")
        self.on_change = on_change or (lambda: None)
        self.extra_args = default_vo(self.binary) + (extra_args or []) + os.environ.get("RAP_MPV_ARGS", "").split()
        self.force_target = force_target  # für Tests: "window"
        self.preload_limit = max(0, preload_limit)
        self.session = session_type()
        self.main: Deck | None = None
        self.decks: dict[str, Deck] = {}   # Knopf-ID -> vorgeladenes Deck
        self.shown: Deck | None = None     # das Deck, das gerade oben liegt
        self.wanted: list[tuple[str, str]] = []  # (Knopf-ID, Pfad) in Reihenfolge der Session
        self.target_key: str | None = None
        self.target_args: list[str] = []
        self.target_text = "–"
        self.external: Monitor | None = None
        self.preview: tuple[int, int, int, int] | None = None  # x, y, Breite, Höhe
        self.error: str | None = None
        self.current: dict | None = None  # {"button", "deck", "loop", "fading", "hold", ...}
        self.live: dict | None = None     # {"button", "url", "graph"}: aktive Live-Ebene
        self.live_deck: Deck | None = None
        self.live_error: str | None = None
        self.position = 0.0
        self.duration = 0.0
        self._gen = 0  # erhöht sich bei jedem Start/Stopp, beendet laufende Fades
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._sync = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def available(self) -> bool:
        return self.binary is not None

    @property
    def mpv(self) -> Mpv | None:
        """mpv des Hauptdecks."""
        return self.main.mpv if self.main else None

    @property
    def can_preload(self) -> bool:
        """Vorladen braucht „immer oben“, das gibt es nur unter X11/XWayland."""
        return self.preload_limit > 0 and (self.force_target == "window" or bool(os.environ.get("DISPLAY")))

    # --------------------------------------------------------- Ausgabeziel

    def _target(self) -> tuple[str, list[str], str]:
        """(Schlüssel, mpv-Argumente, Beschreibung) für das aktuelle Ausgabeziel."""
        if self.force_target == "window":
            return "window", ["--geometry=320x180"], "Testfenster"
        monitors = list_monitors()
        ext = external_monitor(monitors)
        self.external = ext
        if ext:
            return (f"screen:{ext.name}:{ext.width}x{ext.height}",
                    ["--fs", f"--screen-name={ext.name}", f"--fs-screen-name={ext.name}"],
                    f"Vollbild auf {ext.name} ({ext.width}×{ext.height})")
        small = ["--no-border", "--no-keepaspect-window"]
        if self.preview:
            x, y, w, h = self.preview
            return (f"preview:{x},{y},{w},{h}", [f"--geometry={w}x{h}+{x}+{y}", *small],
                    "Vorschau im Statusfenster")
        return ("window", ["--geometry=384x216-24+24", *small], "kleines Fenster (kein zweiter Bildschirm)")

    def _ensure(self, restart_if_changed: bool = True) -> Mpv:
        with self._lock:
            if not self.available:
                raise MpvError("mpv ist nicht installiert (sudo apt install mpv)")
            key, args, text = self._target()
            if self.main and self.main.alive() and (key == self.target_key or not restart_if_changed):
                return self.main.mpv
            if self.main:
                log.info("Video-Ausgabe wechselt zu: %s", text)
            self._close_all()
            main = Deck(self)
            try:
                main.start(key, args, ontop=True)
            except MpvError as e:
                self.error = str(e)
                main.close()
                raise
            self.main = self.shown = main
            self.target_key, self.target_args, self.target_text, self.error = key, args, text, None
            self._sync.set()  # vorgeladene Decks am neuen Ziel neu anlegen
            self.live_deck = None
            if self.live and not self.current:
                self._live_to_main()
            self.on_change()
            return main.mpv

    def _close_all(self) -> None:
        decks = list(self.decks.values()) + ([self.main] if self.main else [])
        self.decks, self.main, self.shown = {}, None, None
        for d in decks:
            d.close()

    def set_preview(self, rect: tuple[int, int, int, int] | None) -> None:
        """Bildschirmbereich der Vorschaufläche im Statusfenster (None: Fenster geschlossen).
        Die Ausgabe wechselt sofort, wenn gerade kein Video läuft, sonst danach."""
        self.preview = tuple(rect) if rect else None
        if not self.current:
            self._watch_once()

    # ------------------------------------------------------------ Vorladen

    def set_preloads(self, items: list[tuple[str, str]]) -> None:
        """Welche Knöpfe vorgeladen sein sollen: (Knopf-ID, Pfad), wichtigste zuerst."""
        with self._lock:
            self.wanted = list(items)[: self.preload_limit] if self.can_preload else []
        self._sync.set()

    def _sync_once(self) -> None:
        """Gleicht die vorgeladenen Decks mit ``wanted`` ab. Startet mpv außerhalb der Sperre,
        damit Knöpfe währenddessen spielbar bleiben."""
        with self._lock:
            if not (self.main and self.main.alive()):
                return
            wanted = dict(self.wanted)
            key, args = self.target_key, self.target_args
            playing = self.current["deck"] if self.current else None
            remove = []
            for b, d in list(self.decks.items()):
                if (wanted.get(b) != d.path or not d.alive() or d.key != key) and d is not playing \
                        and d is not self.shown:
                    remove.append(self.decks.pop(b))
            missing = [(b, p) for b, p in wanted.items() if b not in self.decks]
        for d in remove:
            d.close()
        for b, p in missing:
            if self._stop.is_set():
                return
            deck = Deck(self, b, p)
            try:
                deck.start(key, args, ontop=False)
            except MpvError as e:
                log.warning("Video %s kann nicht vorgeladen werden: %s", p, e)
                deck.close()
                continue
            with self._lock:
                if self.target_key != key or dict(self.wanted).get(b) != p or b in self.decks:
                    stale = True
                else:
                    self.decks[b] = deck
                    stale = False
            if stale:
                deck.close()
        self.on_change()

    def _preload_loop(self) -> None:
        while not self._stop.is_set():
            self._sync.wait()
            self._sync.clear()
            if self._stop.is_set():
                break
            try:
                self._sync_once()
            except Exception as e:  # darf den Thread nie beenden
                log.warning("Vorladen: %s", e)

    def _skip_taskbar(self, deck: Deck) -> None:
        """Vorgeladene Fenster aus Taskleiste und Alt+Tab heraushalten (wenn wmctrl da ist)."""
        if not shutil.which("wmctrl") or not deck.alive():
            return
        try:
            wid = deck.mpv.command("get_property", "window-id")
            subprocess.run(["wmctrl", "-i", "-r", hex(int(wid)), "-b", "add,skip_taskbar,skip_pager"],
                           env=mpv_env(), timeout=2, capture_output=True)
        except (MpvError, OSError, subprocess.SubprocessError, TypeError, ValueError):
            pass

    # --------------------------------------------------------------- Start

    def start(self) -> None:
        if not self.available:
            self.error = "mpv ist nicht installiert (sudo apt install mpv)"
            log.warning("Video nicht verfügbar: %s", self.error)
            return
        if self.session == "wayland":
            log.info("Wayland-Sitzung: Videos laufen über XWayland%s",
                     "" if os.environ.get("DISPLAY") else " – nicht verfügbar, Vorladen ist aus")
        try:
            self._ensure()
            log.info("Video-Ausgabe: %s", self.target_text)
        except MpvError as e:
            log.warning("Video-Ausgabe nicht verfügbar: %s", e)
        self._thread = threading.Thread(target=self._watch, name="video-watch", daemon=True)
        self._thread.start()
        atexit.register(self.shutdown)  # keine verwaisten mpv-Fenster, falls der Server abstürzt
        threading.Thread(target=self._preload_loop, name="video-preload", daemon=True).start()

    def _watch_once(self) -> None:
        try:
            with self._lock:
                if self.current is None:
                    self._ensure()
                    if any(not d.alive() for d in self.decks.values()):
                        self._sync.set()
        except MpvError as e:
            log.debug("Video: %s", e)

    def _watch(self) -> None:
        while not self._stop.wait(WATCH_INTERVAL):
            self._watch_once()

    def shutdown(self) -> None:
        self._stop.set()
        self._sync.set()
        with self._lock:
            self._close_all()

    # -------------------------------------------------------------- Abspielen

    def _on_event(self, deck: Deck, msg: dict) -> None:
        ev = msg.get("event")
        cur = self.current
        mine = bool(cur and cur["deck"] is deck)
        if ev == "property-change":
            name, data = msg.get("name"), msg.get("data")
            if name == "time-pos" and data is not None and mine:
                self.position = float(data)
                if cur.get("fade_end") and not cur["fading"] and self.position >= cur["length"] - cur["fade_end"]:
                    fade, cur["fade_end"], cur["ending"] = cur["fade_end"], 0.0, True
                    threading.Thread(target=self._fade_before_end, args=(cur, fade), daemon=True).start()
            elif name == "duration" and data is not None and mine:
                self.duration = float(data)
            elif name == "eof-reached" and data and mine:
                if cur.get("hold"):
                    self.current = None  # letztes Bild bleibt stehen, Knopf gilt als fertig
                    self.on_change()
                elif not deck.main:
                    # Nie im IPC-Lesethread sperren oder auf mpv warten: der Thread müsste
                    # selbst die Antworten lesen (sonst Zeitüberschreitung).
                    threading.Thread(target=self._end_preloaded, args=(cur,), daemon=True).start()
        elif ev == "file-loaded" and deck.main and deck.live_pending:
            deck.live_pending = False
            # nicht im IPC-Lesethread auf Antworten warten
            threading.Thread(target=self._live_attach_locked, args=(deck,), daemon=True).start()
        elif ev == "file-loaded" and not deck.main:
            deck.ready, deck.failed = True, None
            threading.Thread(target=self._skip_taskbar, args=(deck,), daemon=True).start()
            self.on_change()
        elif ev == "end-file" and msg.get("reason") in ("eof", "error"):
            if msg.get("reason") == "error":
                err = f"Video konnte nicht abgespielt werden ({msg.get('file_error', 'Fehler')})"
                if deck.main:
                    self.error = err
                else:
                    deck.failed, deck.ready = err, False
            if deck.main and mine:
                threading.Thread(target=self._end_main, args=(cur,), daemon=True).start()
            self.on_change()

    def _show(self, deck: Deck) -> None:
        """Holt ein Deck nach oben; das bisher oben liegende geht darunter.
        Erst das neue hoch, dann das alte runter: so blitzt nichts dazwischen auf."""
        old = self.shown
        if old is deck:
            return
        try:
            deck.set_ontop(True)
        except MpvError:
            pass
        self.shown = deck
        if old:
            try:
                old.set_ontop(False)
            except MpvError:
                pass

    def _park(self, deck: Deck) -> None:
        """Ein Deck nach dem Abspielen in den Ruhezustand: Hauptdeck leer, vorgeladenes
        Deck schwarz, stumm und pausiert zurück auf den Anfang."""
        if not deck.alive():
            return
        try:
            if deck.main:
                deck.mpv.command("stop")
                deck.mpv.set("lavfi-complex", "")
                deck.mpv.set("brightness", 0)
                deck.black, deck.live_track, deck.live_pending = False, None, False
                if self.live_deck is deck:
                    self.live_deck = None
            else:
                deck.mpv.set("pause", True)
                deck.mpv.set("volume", 0)
                deck.mpv.set("brightness", -100)
                if deck.dirty:
                    path = parse_spec(deck.path)[0]
                    if path.startswith("av://"):  # Bildstrom: nicht spulbar, neu laden
                        deck.mpv.command("loadfile", path, "replace")
                    else:
                        deck.mpv.command("seek", deck.t0, "absolute+exact")
                    deck.dirty = False
        except MpvError:
            pass

    def play(self, path: str, button: str, volume: float = 1.0, speed: float = 1.0, loop: bool = False,
             fade_in: float = 0.0, hold: bool = False, mute: bool = False,
             start: float = 0.0, end: float | None = None, image: bool = False, fade_end: float = 0.0) -> None:
        """``image``: ``path`` ist ein endloser Bildstrom, ``end`` die Standzeit; ``fade_end``
        blendet so viele Sekunden vor ihrem Ende aus."""
        spec = trim_spec(path, start, end)
        with self._lock:
            self._ensure(restart_if_changed=self.current is None)
            deck = self.decks.get(button)
            if not (deck and deck.path == spec and deck.alive() and not deck.failed):
                deck = self.main
            elif image and deck.dirty:
                deck = self.main  # läuft gerade; Bildströme lassen sich nicht zurückspulen
            self._gen += 1
            gen = self._gen
            vol = max(0.0, min(200.0, volume * 100))
            mpv = deck.mpv
            mpv.set("brightness", -100 if fade_in > 0 else 0)
            mpv.set("volume", 0 if fade_in > 0 else vol)
            mpv.set("speed", speed)
            mpv.set("loop-file", "inf" if loop else "no")
            mpv.set("mute", bool(mute))
            if deck.main:
                mpv.set("keep-open", "yes" if hold else "no")
                mpv.set("pause", False)
            elif deck.dirty:
                mpv.command("seek", deck.t0, "absolute+exact")
            old_shown = self.shown
            if self.live_deck and self.live_deck is not deck:
                self._live_detach(self.live_deck)  # Kamera erst freigeben, dann neu öffnen
            self.position, self.duration = 0.0, 0.0
            self.current = {"button": button, "deck": deck, "loop": loop, "fading": False, "hold": hold,
                            "volume": vol, "started": time.monotonic(), "preloaded": not deck.main,
                            "image": image, "length": end if image else None,
                            "fade_end": min(fade_end, end) if image and end else 0.0}
            self._show(deck)
            if deck.main:
                deck.black = False
                deck.live_track = None
                deck.live_pending = bool(self.live)
                if self.live_deck is deck:
                    self.live_deck = None
                # Filtergraph der Live-Ebene gilt sonst auch für die neue Datei (Spur fehlt dort)
                mpv.set("lavfi-complex", "")
                mpv.set("start", _opt(start or None))
                mpv.set("end", _opt(end))
                mpv.command("loadfile", str(path), "replace")
            else:
                deck.dirty = True
                mpv.set("pause", False)
                if self.live and self.live_deck is not deck:
                    self._live_attach(deck)
            if old_shown and old_shown is not deck:
                self._park(old_shown)
        if fade_in > 0:
            self._fade(gen, deck, fade_in, (-100, 0), (0, vol))

    def update(self, button: str, volume: float, speed: float, loop: bool, mute: bool = False) -> None:
        """Einstellungen des gerade laufenden Videos ändern (nach dem Bearbeiten)."""
        with self._lock:
            c = self.current
            if not c or c["button"] != button or not c["deck"].alive():
                return
            mpv = c["deck"].mpv
            vol = max(0.0, min(200.0, volume * 100))
            try:
                if not c["fading"]:
                    mpv.set("volume", vol)
                mpv.set("speed", speed)
                mpv.set("loop-file", "inf" if loop else "no")
                mpv.set("mute", bool(mute))
            except MpvError:
                return
            c.update(volume=vol, loop=loop)

    def is_paused(self, button: str) -> bool:
        c = self.current
        return bool(c and c["button"] == button and c.get("paused"))

    def pause(self, button: str, paused: bool) -> None:
        """Laufendes Video anhalten (Bild bleibt stehen) bzw. fortsetzen."""
        with self._lock:
            c = self.current
            if not c or c["button"] != button or c["fading"] or not c["deck"].alive():
                return
            c["deck"].mpv.set("pause", bool(paused))
            c["paused"] = bool(paused)

    def restart(self, button: str) -> None:
        """Laufendes Video an den Anfang setzen und (weiter) abspielen."""
        with self._lock:
            c = self.current
            if not c or c["button"] != button or c["fading"] or not c["deck"].alive():
                return
            mpv = c["deck"].mpv
            mpv.command("seek", 0, "absolute+exact")
            mpv.set("pause", False)
            c["paused"] = False
            self.position = 0.0

    def stop(self, fade_out: float = 0.0, button: str | None = None) -> None:
        with self._lock:
            if not self.current or (button and self.current["button"] != button):
                return
            self._gen += 1
            gen = self._gen
            if fade_out <= 0:
                self._stop_now()
                return
            self.current["fading"] = True
            vol = self.current["volume"]
            deck = self.current["deck"]
        self._fade(gen, deck, fade_out, (0, -100), (vol, 0), then_stop=True)

    def _fade_before_end(self, cur: dict, fade: float) -> None:
        with self._lock:
            if self.current is cur and not cur["fading"]:
                self.stop(fade)

    def _stop_now(self) -> None:
        c, self.current = self.current, None
        deck = c["deck"] if c else self.main
        if deck and not deck.main and self.main:
            self._show(self.main)  # Hauptdeck (schwarz) nach oben
        if deck:
            if self.live_deck is deck and not deck.main:
                self._live_detach(deck)
            self._park(deck)
            if self.live and self.main:
                self._live_to_main()
        self._sync.set()  # aufgeschobene Änderungen an den vorgeladenen Decks nachholen
        self.on_change()

    def _fade(self, gen: int, deck: Deck, seconds: float, bright: tuple, vol: tuple, then_stop: bool = False) -> None:
        def run():
            steps = max(1, int(seconds * FADE_STEPS_PER_S))
            for i in range(1, steps + 1):
                time.sleep(seconds / steps)
                if gen != self._gen:
                    return  # inzwischen neu gestartet oder gestoppt
                t = i / steps
                try:
                    deck.mpv.set("brightness", round(bright[0] + (bright[1] - bright[0]) * t))
                    deck.mpv.set("volume", vol[0] + (vol[1] - vol[0]) * t)
                except (MpvError, AttributeError):
                    return
            if then_stop:
                with self._lock:
                    if gen == self._gen:
                        self._stop_now()
        threading.Thread(target=run, name="video-fade", daemon=True).start()

    # ------------------------------------------------------------ Live-Ebene

    def live_on(self, button: str, url: str, graph_fn: Callable[[str, str], str], in_graph: bool = False) -> None:
        """Live-Ebene einschalten (ersetzt eine andere). ``graph_fn(base, live)`` liefert den
        Filtergraphen für die Spur-Bezeichner, z. B. ("vid1", "vid2")."""
        with self._lock:
            self._ensure(restart_if_changed=self.current is None)
            if self.live_deck:
                self._live_detach(self.live_deck)
            # in_graph: Quelle steckt als Quellfilter im Graphen (url ist dann nur ein Schlüssel)
            self.live = {"button": button, "url": url, "graph": graph_fn, "in_graph": in_graph,
                         "t0": time.monotonic(), "clip": None}
            self.live_error = None
            target = self.shown or self.main
            if target is self.main and not self.current:
                self._live_to_main()
            else:
                self._live_attach(target, raise_errors=True)
        self.on_change()

    def live_update(self, button: str, url: str, graph_fn: Callable[[str, str], str]) -> None:
        """Einstellungen der laufenden Live-Ebene ändern (nach dem Bearbeiten)."""
        with self._lock:
            if not self.live or self.live["button"] != button:
                return
            if self.live["url"] != url:
                self.live_on(button, url, graph_fn, self.live.get("in_graph", False))
                return
            self.live["graph"] = graph_fn
            d = self.live_deck
            if d and d.alive() and d.live_track:
                try:
                    d.mpv.set("lavfi-complex", self._live_graph(d, graph_fn, f"vid{d.live_track}"))
                    if self.live.get("in_graph"):
                        self.live["t0"] = time.monotonic()  # Quellfilter beginnt von vorn
                except MpvError as e:
                    self.live_error = str(e)

    @staticmethod
    def _live_graph(deck: Deck, graph_fn: Callable, live: str) -> str:
        """Filtergraph; Bilder (``graph_fn.sized``) brauchen dazu die Größe des Videos darunter."""
        base = f"vid{deck.live_base}"
        if not getattr(graph_fn, "sized", False):
            return graph_fn(base, live)
        size = None
        for t in deck.mpv.command("get_property", "track-list") or []:
            if t.get("type") == "video" and t.get("id") == deck.live_base and t.get("demux-w") and t.get("demux-h"):
                size = (t["demux-w"], t["demux-h"])
        return graph_fn(base, live, size)

    def set_live_clip(self, button: str, duration: float | None, loop: bool, speed: float) -> None:
        """Laufzeit-Infos der Datei auf Ebene B (für den Fortschrittsbalken)."""
        with self._lock:
            if self.live and self.live["button"] == button:
                self.live["clip"] = {"duration": duration or 0.0, "loop": loop, "speed": speed or 1.0}

    def live_off(self, button: str | None = None) -> None:
        with self._lock:
            if not self.live or (button and self.live["button"] != button):
                return
            self.live = None
            d = self.live_deck
            if d:
                self._live_detach(d)
            if self.main and self.main.black and not self.current:
                self._park(self.main)
        self.on_change()

    def _live_to_main(self) -> None:
        """Kein Video sichtbar: schwarze Grundfläche ins Hauptdeck laden, Live darüber."""
        main = self.main
        if not main or not main.alive():
            return
        self._show(main)
        main.black, main.live_track, main.live_pending = True, None, True
        try:
            main.mpv.set("brightness", 0)
            main.mpv.set("volume", 0)
            main.mpv.set("loop-file", "inf")
            main.mpv.set("pause", False)
            main.mpv.set("lavfi-complex", "")
            main.mpv.set("start", "none")
            main.mpv.set("end", "none")
            main.mpv.command("loadfile", BLACK_BASE, "replace")
        except MpvError as e:
            self.live_error = str(e)

    def _end_preloaded(self, cur: dict) -> None:
        with self._lock:
            if self.current is cur:
                self._stop_now()

    def _end_main(self, cur: dict) -> None:
        """Video im Hauptdeck ist zu Ende (oder fehlerhaft)."""
        with self._lock:
            if self.current is not cur or cur.get("started", 0) > time.monotonic() - 0.2:
                return
            self.current = None
            if self.main:
                self.main.live_track = None
            if self.live_deck is self.main:
                self.live_deck = None
            if self.live:  # Live-Ebene bleibt über Schwarz stehen
                self._live_to_main()
        self.on_change()

    def _live_attach_locked(self, deck: Deck) -> None:
        with self._lock:
            if self.live and deck.alive() and self.live_deck is not deck:
                self._live_attach(deck)
            self.on_change()

    def _live_attach(self, deck: Deck, raise_errors: bool = False) -> None:
        lv = self.live
        if not lv or not deck.alive():
            return
        mpv = deck.mpv
        try:
            base = mpv.command("get_property", "vid")
            if not isinstance(base, int):
                base = 1
            if lv.get("in_graph"):
                deck.live_base, deck.live_track = base, IN_GRAPH
                mpv.set("lavfi-complex", self._live_graph(deck, lv["graph"], ""))
                lv["t0"] = time.monotonic()  # Quellfilter beginnt von vorn
                self.live_deck = deck
                self.live_error = None
                return
            mpv.command("video-add", lv["url"], "auto", timeout=8.0)
            tracks = mpv.command("get_property", "track-list") or []
            ext = [t["id"] for t in tracks if t.get("type") == "video" and t.get("external")]
            if not ext:
                raise MpvError("Live-Quelle liefert kein Bild")
            deck.live_base, deck.live_track = base, ext[-1]
            mpv.set("lavfi-complex", lv["graph"](f"vid{base}", f"vid{ext[-1]}"))
            self.live_deck = deck
            self.live_error = None
        except MpvError as e:
            self.live_error = f"Live-Quelle: {e}"
            log.warning("%s", self.live_error)
            self._live_detach(deck)
            if raise_errors:
                self.live = None
                raise MpvError(self.live_error) from e

    def _live_detach(self, deck: Deck) -> None:
        if self.live_deck is deck:
            self.live_deck = None
        if not deck.alive() or deck.live_track is None:
            deck.live_track = None
            return
        try:
            deck.mpv.set("lavfi-complex", "")
            # Spur neu wählen: bleibt "vid" gleich, schaltet mpv das Bild nicht wieder auf (Standbild)
            deck.mpv.set("vid", "no")
            deck.mpv.set("vid", deck.live_base or 1)
            if deck.live_track != IN_GRAPH:
                deck.mpv.command("video-remove", deck.live_track)
        except MpvError:
            pass
        deck.live_track = None

    # ------------------------------------------------------------------ Status

    def is_playing(self, button: str) -> bool:
        c = self.current
        if self.live and self.live["button"] == button:
            return True
        return bool(c and c["button"] == button and not c["fading"])

    def is_preloaded(self, button: str) -> bool:
        d = self.decks.get(button)
        return bool(d and d.ready and d.alive() and not d.failed)

    def state(self) -> list[dict]:
        c, lv = self.current, self.live
        out = []
        if c:
            # Bild: Dauer = Standzeit (0 = unbegrenzt). Das Ausblenden an ihrem Ende gehört noch dazu.
            duration = (c.get("length") or 0.0) if c.get("image") else self.duration
            out.append({"voice": -1, "button": c["button"], "position": round(self.position, 2),
                        "duration": round(duration, 2), "loop": c["loop"],
                        "fading": c["fading"] and not c.get("ending"), "video": True, "layer": "A",
                        "paused": bool(c.get("paused"))})
        if lv:
            clip = lv.get("clip")  # Datei auf Ebene B: Position aus der Laufzeit geschätzt
            pos = dur = 0.0
            loop = True
            if clip and clip.get("duration"):
                dur, loop = clip["duration"], clip["loop"]
                pos = (time.monotonic() - lv.get("t0", time.monotonic())) * clip["speed"]
                if not loop:
                    pos = min(pos, dur)
            out.append({"voice": -2, "button": lv["button"], "position": round(pos, 2), "duration": round(dur, 2),
                        "loop": loop, "fading": False, "live": True, "layer": "B"})
        return out

    def status(self) -> dict:
        decks = list(self.decks.values())
        return {
            "available": self.available,
            "running": bool(self.main and self.main.alive()),
            "target": self.target_text,
            "external": self.external.name if self.external else None,
            "preview": bool(self.target_key and self.target_key.startswith("preview:")),
            "playing": self.current["button"] if self.current else None,
            "error": self.error,
            "session": self.session,
            "preload_limit": self.preload_limit if self.can_preload else 0,
            "preload_wanted": len(self.wanted),
            "preloaded": [d.button for d in decks if d.ready and d.alive() and not d.failed],
            "preload_errors": {d.button: d.failed for d in decks if d.failed},
            "live": self.live["button"] if self.live else None,
            "live_error": self.live_error,
        }
