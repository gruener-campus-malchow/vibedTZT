"""Verbindet die aktive Session mit der Audio-Engine."""
from __future__ import annotations

import hashlib
import logging
import os
import subprocess
from pathlib import Path
import threading
import time

from .engine import AudioEngine, stretch
from .models import Button, Session
from . import live as livemod
from .images import ImageCache, stream_url
from .media import TrimCache
from .pingpong import PingPongCache
from .storage import Storage, is_image
from .video import MpvError, VideoPlayer, trim_spec

log = logging.getLogger(__name__)

# Kurzer Fade beim Verdrängen durch einen Knopf ohne Overlay (verhindert Knacken).
CUT_FADE = 0.05
# Trennzeichen für gestretchte Varianten im Sample-Cache: "datei.wav@x1.5000"
STRETCH_SEP = "@x"
# Schlüssel eines Bildes auf Ebene B (VideoPlayer.live["url"])
IMAGE_KEY = "image:"


class Player:
    def __init__(self, engine: AudioEngine, storage: Storage, video: VideoPlayer | None = None):
        self.engine = engine
        self.storage = storage
        self.video = video
        self.session: Session | None = None
        self.load_errors: dict[str, str] = {}
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self.pingpong = PingPongCache(storage.root / "cache" / "pingpong", on_ready=self._sync_video) if video else None
        self.pp_ready: set[str] = set()  # Knöpfe, deren Pingpong-Fassung bereitsteht
        # Stummschaltung während der Vorstellung (für alle Geräte gleich, nicht gespeichert)
        self.muted_buttons: set[str] = set()
        self.muted_banks: set[str] = set()
        # Schloss: sperrt die Schnell-Schalter auf den Knöpfen in allen Browsern
        self.locked = False
        # Zwei Video-Ebenen: A = normales Video, B = darüber gemischt (teilt sich den Platz
        # mit der Live-Ebene). Video-Knöpfe gehen auf die ausgewählte Ebene.
        self.layer_target = "A"
        self.layer_mode = "screen"
        self.layer_opacity = 1.0
        self._layer_timer: threading.Timer | None = None
        self.trims = TrimCache(storage.root / "cache" / "trim")
        self.images = ImageCache(storage.root / "cache" / "image")
        self.composing: str | None = None   # Datei, die gerade als Komposition gerechnet wird
        self.compose_error: str | None = None

    # ------------------------------------------------------------ Sessions

    def activate(self, session: Session | None) -> None:
        """Macht eine Session aktiv und lädt alle ihre Samples in den RAM."""
        with self._lock:
            self.engine.stop_all(CUT_FADE)
            if self.video:
                self.video.stop(0)
                self.video.live_off()
            self.muted_buttons.clear()
            self.muted_banks.clear()
            self.session = session
            self.storage.update_config(active_session=session.id if session else None)
        self._sync_samples()

    def session_updated(self, session: Session) -> None:
        """Nach dem Bearbeiten: neue Samples laden, laufende Sounds anpassen."""
        with self._lock:
            if not self.session or self.session.id != session.id:
                return
            self.session = session
            playing = {v.tag for v in self.engine.active()}
            for b in session.buttons():
                if b.kind == "live":
                    if self.video and self.video.live and self.video.live["button"] == b.id:
                        try:
                            self.video.live_update(b.id, self._live_url(b)[0], self._live_graph(b))
                        except (ValueError, MpvError) as e:
                            log.warning("Live-Ebene: %s", e)
                    continue
                if b.kind == "video" and self.video:
                    self._update_video(b)
                    continue
                if b.id in playing:
                    for v in self.engine.active():
                        if v.tag == b.id:
                            self.engine.set_volume(v.voice_id, self._volume(b))
                            if not b.keep_pitch:
                                self.engine.set_speed(v.voice_id, b.speed)
                            self.engine.set_loop(v.voice_id, b.loop)
            # Knöpfe, die gelöscht wurden, verstummen.
            ids = {b.id for b in session.buttons()}
            for tag in playing - ids:
                if tag:
                    self.engine.stop_tag(tag, CUT_FADE)
            if self.video and self.video.current and self.video.current["button"] not in ids:
                self.video.stop(0)
            if self.video and self.video.live and self.video.live["button"] not in ids:
                self.video.live_off()
        self._sync_samples()

    def pool_file_changed(self, name: str) -> None:
        """Eine Pool-Datei wurde ersetzt oder gelöscht."""
        for key in list(self.engine.samples):
            if key == name or key.startswith(name + STRETCH_SEP):
                self.engine.unload(key)
        self._sync_samples()

    @staticmethod
    def stretch_key(file: str, speed: float) -> str:
        return f"{file}{STRETCH_SEP}{speed:.4f}"

    def _sync_samples(self) -> None:
        """Lädt fehlende Samples, berechnet gestretchte Kopien, entfernt Unbenutztes.

        Läuft ohne die Abspiel-Sperre: Knöpfe bleiben währenddessen spielbar.
        Mehrere gleichzeitige Aufrufe werden nacheinander abgearbeitet.
        """
        with self._sync_lock:
            session = self.session
            stretched = session.stretched() if session else set()
            # Originale nur behalten, wenn ein Knopf sie ungestreckt abspielt
            plain = {b.file for b in session.audio_buttons()
                     if b.file and not (b.keep_pitch and b.speed != 1.0)} if session else set()
            wanted = plain | {self.stretch_key(f, sp) for f, sp in stretched}
            base_needed = plain | {f for f, _ in stretched}
            errors: dict[str, str] = {}

            for name in sorted(base_needed):
                if name in self.engine.samples:
                    continue
                try:
                    self.engine.load(name, self.storage.pool_path(name))
                except Exception as e:  # Datei fehlt, defekt, falsches Format ...
                    log.warning("Kann %s nicht laden: %s", name, e)
                    errors[name] = str(e)

            for file, speed in sorted(stretched):
                key = self.stretch_key(file, speed)
                if key in self.engine.samples or file not in self.engine.samples:
                    continue
                try:
                    t0 = time.perf_counter()
                    s = stretch.stretch(self.engine.samples[file], speed, name=file.rsplit("/", 1)[-1])
                    self.engine.put(key, s)
                    log.info("%s auf %.2fx gestreckt (Tonhöhe bleibt) in %.1f s", file, speed, time.perf_counter() - t0)
                except Exception as e:
                    log.warning("Time-Stretching für %s fehlgeschlagen: %s", file, e)
                    errors[key] = f"{file} ({speed:g}×, Tonhöhe beibehalten): {e}"

            # Originale, die nur zum Strecken gebraucht wurden, und alte Varianten freigeben
            for key in list(self.engine.samples):
                if key not in wanted:
                    self.engine.unload(key)
            self.load_errors = errors
        self._sync_video()

    def _video_path(self, b: Button):
        """Abzuspielende Datei eines Video-Knopfs: bei Pingpong-Loop die vorbereitete
        Fassung (vorwärts + rückwärts), solange sie fehlt das Original."""
        path = self.storage.pool_path(b.file)
        if b.loop and b.pingpong and self.pingpong:
            pp = self.pingpong.ready(path) if path.is_file() else None
            if pp:
                return pp, True
        return path, False

    @staticmethod
    def _is_image(b: Button) -> bool:
        return b.kind == "video" and bool(b.file) and is_image(b.file)

    def _image(self, b: Button) -> tuple[Path, Path]:
        """Vorbereitete Kopien (Ebene A, Ebene B) des Bildes eines Knopfs."""
        path = self.storage.pool_path(b.file)
        if not path.is_file():
            raise LookupError(f"Bild {b.file} fehlt im Pool")
        try:
            return self.images.get(path)
        except RuntimeError as e:
            raise LookupError(f"Bild {b.file} ist nicht lesbar: {e}") from e

    def _update_video(self, b: Button) -> None:
        if self._is_image(b):
            return  # Lautstärke, Speed und Loop gelten nicht für Bilder
        self.video.update(b.id, b.volume, b.speed, b.loop, b.mute or self.is_muted(b.id))

    @staticmethod
    def _trim(b: Button, is_pp: bool = False) -> tuple[float, float | None]:
        """Start/Ende eines Video-Knopfs (nicht für die vorbereitete Pingpong-Fassung)."""
        if is_pp:
            return 0.0, None
        end = b.end if (b.end is not None and b.end > b.start) else None
        return b.start, end

    def _sync_video(self) -> None:
        """Meldet dem Videoplayer, welche Video-Knöpfe vorgeladen werden sollen, und lässt
        fehlende Pingpong-Fassungen erzeugen."""
        if not self.video:
            return
        items, pp_wanted, pp_ready = [], [], set()
        for b in self.session.video_buttons() if self.session else ():
            if not b.file:
                continue
            if self._is_image(b):
                try:
                    flat, _ = self._image(b)
                except (LookupError, ValueError) as e:
                    log.warning("%s", e)
                    self.load_errors[b.file] = str(e)
                    continue
                if b.preload:
                    items.append((b.id, trim_spec(stream_url(flat), 0.0, b.image_time)))
                continue
            try:
                path, is_pp = self._video_path(b)
            except ValueError:
                continue
            if not path.is_file():
                continue
            if b.loop and b.pingpong:
                if is_pp:
                    pp_ready.add(b.id)
                else:
                    pp_wanted.append(path)
            if b.preload:
                s, e = self._trim(b, is_pp)
                items.append((b.id, trim_spec(str(path), s, e)))
        self.pp_ready = pp_ready
        if self.pingpong:
            self.pingpong.request(pp_wanted)
            for src, err in self.pingpong.errors.items():
                self.load_errors[f"pingpong:{src}"] = f"Pingpong für {Path(src).name}: {err}"
        self.video.set_preloads(items)

    # ----------------------------------------------------------- Abspielen

    def _button(self, button_id: str) -> Button:
        if not self.session:
            raise LookupError("Keine aktive Session")
        b = self.session.find_button(button_id)
        if b is None:
            raise LookupError("Knopf nicht gefunden")
        return b

    def midi_targets(self, key: str) -> tuple[list[str], bool]:
        """Knöpfe der aktiven Session mit dieser MIDI-Zuordnung und ob „Alles stoppen“ zugeordnet ist."""
        s = self.session
        if not s:
            return [], False
        return [b.id for b in s.buttons() if b.midi == key], s.midi_stop_all == key

    # ---------------------------------------------------------- Stumm

    def _bank_of(self, button_id: str) -> str | None:
        for bk in self.session.banks if self.session else ():
            if any(b.id == button_id for b in bk.buttons):
                return bk.id
        return None

    def is_muted(self, button_id: str) -> bool:
        return button_id in self.muted_buttons or self._bank_of(button_id) in self.muted_banks

    def _volume(self, b: Button) -> float:
        return 0.0 if self.is_muted(b.id) else b.volume

    def set_mute(self, button_id: str, muted: bool) -> None:
        """Einzelnen Knopf stumm schalten: laufende Sounds verstummen (weich), neue starten
        stumm und werden beim Aufheben hörbar."""
        with self._lock:
            self._button(button_id)
            (self.muted_buttons.add if muted else self.muted_buttons.discard)(button_id)
            self._apply_mutes()

    def set_bank_mute(self, bank_id: str, muted: bool) -> None:
        with self._lock:
            if not self.session or not any(bk.id == bank_id for bk in self.session.banks):
                raise LookupError("Bank nicht gefunden")
            (self.muted_banks.add if muted else self.muted_banks.discard)(bank_id)
            self._apply_mutes()

    def _apply_mutes(self) -> None:
        for v in self.engine.active():
            b = self.session.find_button(v.tag) if (self.session and v.tag) else None
            if b and not v.fading:
                self.engine.set_volume(v.voice_id, self._volume(b))
        if self.video and self.video.current:
            b = self.session.find_button(self.video.current["button"]) if self.session else None
            if b:
                self._update_video(b)

    def set_locked(self, locked: bool) -> None:
        with self._lock:
            self.locked = bool(locked)

    def mutes(self) -> dict:
        return {"buttons": sorted(self.muted_buttons), "banks": sorted(self.muted_banks),
                "locked": self.locked}

    def _again(self, b: Button) -> str:
        if b.again != "std":
            return b.again
        return self.session.again_default if self.session else "stop"

    def _audio_paused(self, button_id: str) -> bool:
        vs = [v for v in self.engine.active() if v.tag == button_id and not v.fading]
        return bool(vs) and all(v.paused for v in vs)

    def is_playing(self, button_id: str) -> bool:
        if self.video and self.video.is_playing(button_id):
            return True
        return any(v.tag == button_id and not v.fading for v in self.engine.active())

    def press(self, button_id: str, layer: str | None = None) -> str:
        """Knopfdruck. Rückgabe: 'started' oder 'stopped'.

        ``layer`` ("A"/"B") spielt einen Video-Knopf auf dieser Ebene, ohne die
        ausgewählte Ebene dauerhaft umzustellen (Ziehen auf A/B im Modus „Reduziert“)."""
        with self._lock:
            if layer in ("A", "B") and layer != self.layer_target:
                prev, self.layer_target = self.layer_target, layer
                try:
                    return self._press(button_id)
                finally:
                    self.layer_target = prev
            return self._press(button_id)

    def _press(self, button_id: str) -> str:
        with self._lock:
            b = self._button(button_id)
            if b.kind == "video":
                return self._press_video(b)
            if b.kind == "live":
                return self._press_live(b)
            if b.toggle and self.is_playing(button_id):
                again = self._again(b)
                if again == "pause":
                    paused = not self._audio_paused(button_id)
                    self.engine.pause_tag(button_id, paused)
                    return "paused" if paused else "resumed"
                if again == "restart":
                    self.engine.restart_tag(button_id)
                    return "restarted"
                self.engine.stop_tag(button_id, b.fade_out)
                return "stopped"
            if not b.file:
                raise LookupError("Dem Knopf ist keine Datei zugeordnet")
            key, speed = b.file, b.speed
            if b.keep_pitch and b.speed != 1.0:
                key, speed = self.stretch_key(b.file, b.speed), 1.0
            if key not in self.engine.samples:
                err = self.load_errors.get(key) or self.load_errors.get(b.file)
                if err:
                    raise LookupError(err)
                if key != b.file:
                    raise LookupError(f"{b.file} wird für {b.speed:g}× noch vorbereitet – gleich nochmal versuchen")
                raise LookupError(f"Datei {b.file} nicht geladen")
            if not b.overlay:
                self.engine.stop_all(CUT_FADE)
            self.engine.play(key, volume=self._volume(b), speed=speed, loop=b.loop,
                             fade_in=b.fade_in, tag=button_id)
            return "started"

    def _press_video(self, b: Button) -> str:
        if not self.video or not self.video.available:
            raise LookupError("Video ist am Server nicht verfügbar (mpv installieren: sudo apt install mpv)")
        on_b = self.video.live and self.video.live["button"] == b.id
        if on_b or (self.layer_target == "B" and not self.video.is_playing(b.id)):
            return self._press_video_b(b)
        image = self._is_image(b)
        again = self._again(b)
        if image and not b.image_time:
            again = "stop"  # Bild ohne Standzeit: Pause oder Neustart wären nicht zu sehen
        if b.toggle and self.video.is_playing(b.id) and not (image and again == "restart"):
            try:
                if again == "pause":
                    paused = not self.video.is_paused(b.id)
                    self.video.pause(b.id, paused)
                    return "paused" if paused else "resumed"
                if again == "restart":
                    self.video.restart(b.id)
                    return "restarted"
            except MpvError as e:
                raise LookupError(f"Video: {e}") from e
            self.video.stop(b.fade_out, b.id)
            return "stopped"
        if not b.file:
            raise LookupError("Dem Knopf ist keine Datei zugeordnet")
        if image:
            flat, _ = self._image(b)
            if not b.overlay:
                self.engine.stop_all(CUT_FADE)
            try:
                self.video.play(stream_url(flat), b.id, fade_in=b.fade_in, end=b.image_time, image=True,
                                fade_end=b.fade_out)
            except MpvError as e:
                raise LookupError(f"Bild: {e}") from e
            return "started"
        path, is_pp = self._video_path(b)
        if not path.is_file():
            raise LookupError(f"Video {b.file} fehlt im Pool")
        if not b.overlay:
            self.engine.stop_all(CUT_FADE)
        s, e = self._trim(b, is_pp)
        try:
            self.video.play(str(path), b.id, volume=b.volume, speed=b.speed, loop=b.loop,
                            fade_in=b.fade_in, hold=b.hold_last_frame, mute=b.mute or self.is_muted(b.id),
                            start=s, end=e)
        except MpvError as e:
            raise LookupError(f"Video: {e}") from e
        return "started"

    @staticmethod
    def _live_graph(b: Button):
        cfg = b.model_copy()
        src = livemod.source_graph(b.live_source)
        return lambda base, live: livemod.graph(cfg, base, live, src=src)

    @staticmethod
    def _live_url(b: Button) -> tuple[str, bool]:
        """Adresse bzw. Schlüssel der Live-Quelle und ob sie im Graphen steckt."""
        src = livemod.source_graph(b.live_source)
        return (src, True) if src else (livemod.source_url(b.live_source), False)

    # ------------------------------------------------------------ Ebene B

    def _layer_link(self, path: Path) -> str:
        """Pfad ohne Sonderzeichen (für den ffmpeg-Filter ``movie``): Verweis im Cache."""
        d = self.storage.root / "cache" / "layer"
        d.mkdir(parents=True, exist_ok=True)
        link = d / (hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:16] + (path.suffix or ".mp4"))
        if not (link.is_symlink() and os.readlink(link) == str(path.resolve())):
            link.unlink(missing_ok=True)
            link.symlink_to(path.resolve())
        return str(link)

    def _layer_graph(self, src: str):
        cfg = livemod.layer_cfg(self.layer_mode, self.layer_opacity)
        if src.startswith(IMAGE_KEY):
            def sized(base, live, size=None):
                img = livemod.image_source(src[len(IMAGE_KEY):], size or (1920, 1080), corner=cfg.live_mode == "pip")
                return livemod.graph(cfg, base, live, src=img, alpha=True)
            sized.sized = True
            return sized
        return lambda base, live: livemod.graph(cfg, base, live, src=src)

    def _press_video_b(self, b: Button) -> str:
        if self.video.live and self.video.live["button"] == b.id:
            self.video.live_off(b.id)
            self._cancel_layer_timer()
            return "stopped"
        if not b.file:
            raise LookupError("Dem Knopf ist keine Datei zugeordnet")
        if self._is_image(b):
            return self._press_image_b(b)
        path, is_pp = self._video_path(b)
        if not path.is_file():
            raise LookupError(f"Video {b.file} fehlt im Pool")
        if not b.overlay:
            self.engine.stop_all(CUT_FADE)
        s, e = self._trim(b, is_pp)
        if s or e:
            # Auf B loopt die ganze Datei: Ausschnitt vorab schneiden (bis dahin das Original)
            path = self.trims.get(path, s, e) or path
        src = livemod.file_source(self._layer_link(path), loop=b.loop, speed=b.speed)
        try:
            self.video.live_on(b.id, src, self._layer_graph(src), in_graph=True)
        except MpvError as e:
            raise LookupError(f"Ebene B: {e}") from e
        self._cancel_layer_timer()
        from .media import probe
        try:
            dur = probe(path)["duration"]
        except Exception:  # noqa: BLE001 - nur Komfort
            dur = None
        self.video.set_live_clip(b.id, dur, b.loop, b.speed)
        if not b.loop and not b.hold_last_frame:
            # Ohne Loop: nach der Laufzeit Ebene B wieder ausblenden
            if dur:
                self._start_layer_timer(b.id, dur / (b.speed or 1.0) + 0.1)
        return "started"

    def _press_image_b(self, b: Button) -> str:
        _, alpha = self._image(b)
        if not b.overlay:
            self.engine.stop_all(CUT_FADE)
        src = f"{IMAGE_KEY}{alpha}"
        try:
            self.video.live_on(b.id, src, self._layer_graph(src), in_graph=True)
        except MpvError as e:
            raise LookupError(f"Ebene B: {e}") from e
        self._cancel_layer_timer()
        self.video.set_live_clip(b.id, b.image_time, False, 1.0)
        if b.image_time:
            self._start_layer_timer(b.id, b.image_time)
        return "started"

    def _start_layer_timer(self, button_id: str, seconds: float) -> None:
        t = threading.Timer(seconds, self._layer_end, args=(button_id,))
        t.daemon = True
        self._layer_timer = t
        t.start()

    def _cancel_layer_timer(self) -> None:
        if self._layer_timer:
            self._layer_timer.cancel()
            self._layer_timer = None

    def _layer_end(self, button_id: str) -> None:
        if self.video and self.video.live and self.video.live["button"] == button_id:
            self.video.live_off(button_id)

    def set_layer(self, target: str | None = None, mode: str | None = None, opacity: float | None = None) -> None:
        with self._lock:
            if target is not None:
                if target not in ("A", "B"):
                    raise ValueError("Ebene muss A oder B sein")
                self.layer_target = target
            if mode is not None:
                if mode not in livemod.LAYER_MODES:
                    raise ValueError(f"Unbekannter Mischmodus {mode}")
                self.layer_mode = mode
            if opacity is not None:
                self.layer_opacity = max(0.0, min(1.0, float(opacity)))
            lv = self.video.live if self.video else None
            b = self.session.find_button(lv["button"]) if (lv and self.session) else None
            if (mode is not None or opacity is not None) and b and b.kind == "video":
                self.video.live_update(b.id, lv["url"], self._layer_graph(lv["url"]))

    # ------------------------------------------------------- Komposition speichern

    def compose(self, bank_name: str, on_done=None) -> str:
        """Rechnet die aktuelle Mischung A+B als neue Videodatei in den Pool:
        compositions/<Session>/<Bank>/<A>+<B>.mp4. Läuft im Hintergrund; gibt den
        Pool-Namen zurück. ``on_done(name, error)`` wird danach aufgerufen."""
        from .media import FF
        from .storage import safe_relpath
        with self._lock:
            if self.composing:
                raise LookupError(f"Es wird schon gespeichert: {self.composing}")
            lv = self.video.live if self.video else None
            cur = self.video.current if self.video else None
            bb = self.session.find_button(lv["button"]) if (lv and self.session) else None
            ab = self.session.find_button(cur["button"]) if (cur and self.session) else None
            if not bb:
                raise LookupError("Ebene B ist leer – erst ein Video auf B legen")
            if bb.kind != "video" or not bb.file:
                raise LookupError("Live-Quellen auf Ebene B lassen sich nicht speichern")
            if ab and (ab.kind != "video" or not ab.file):
                ab = None
            a_img, b_img = bool(ab) and self._is_image(ab), self._is_image(bb)
            b_path, b_pp = (self._image(bb)[1], False) if b_img else self._video_path(bb)
            b_s, b_e = (0.0, None) if b_img else self._trim(bb, b_pp)
            a_path, a_pp = (self._image(ab)[0], False) if a_img else self._video_path(ab) if ab else (None, False)
            a_s, a_e = self._trim(ab, a_pp) if ab and not a_img else (0.0, None)
            a_time, b_time = ab.image_time if a_img else None, bb.image_time if b_img else None
            cfg = livemod.layer_cfg(self.layer_mode, self.layer_opacity)
            stem = lambda f: Path(f).stem  # noqa: E731
            fname = f"{stem(ab.file) if ab else 'Schwarz'}+{stem(bb.file)}.mp4"
            session = self.session.name if self.session else "Session"
            rel = safe_relpath(f"compositions/{session}/{bank_name or 'Bank'}/{fname}")
            out = self.storage.pool_path(rel)
            n = 2
            while out.exists():
                rel = safe_relpath(f"compositions/{session}/{bank_name or 'Bank'}/{Path(fname).stem} ({n}).mp4")
                out = self.storage.pool_path(rel)
                n += 1
            self.composing, self.compose_error = rel, None
            b_loop, b_speed, b_hold = bb.loop, bb.speed, bb.hold_last_frame
            if b_img:  # ohne Standzeit bleibt das Bild bis zum Ende
                b_loop, b_speed, b_hold = False, 1.0, b_time is None

        def run():
            err = None
            try:
                bp = b_path
                if b_s or b_e:
                    bp = self.trims.get(b_path, b_s, b_e, wait=True) or b_path
                if a_img or (b_img and a_path is None):
                    # Bild unten bzw. Bild über Schwarz: Länge = Standzeit, sonst B, sonst 10 s
                    from .media import probe
                    dur = a_time or b_time or (None if b_img else probe(bp)["duration"]) or 10.0
                    if a_img and not a_time and not b_img and not b_loop:
                        dur /= b_speed or 1.0
                    a_in = (["-loop", "1", "-framerate", "25", "-t", f"{dur:.3f}", "-i", str(a_path)] if a_img else
                            ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "color=c=black:s=1920x1080:r=25"])
                elif a_path is not None:
                    a_in = ["-ss", f"{a_s:.3f}"] + (["-to", f"{a_e:.3f}"] if a_e else []) + ["-i", str(a_path)]
                else:
                    from .media import probe
                    dur = probe(bp)["duration"] or 10.0
                    if not b_loop:
                        dur = dur / (b_speed or 1.0)
                    a_in = ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "color=c=black:s=1920x1080:r=25"]
                b_in = (["-loop", "1", "-framerate", "25"] if b_img else ["-stream_loop", "-1"] if b_loop else []) + ["-i", str(bp)]
                sp = max(0.1, min(4.0, float(b_speed or 1.0)))
                vanish = a_path is not None and not b_loop and not b_hold
                g = livemod.graph(cfg, "a1" if vanish else "0:v", "bsrc", alpha=b_img)
                if vanish:
                    # Wie live: B ohne Loop und ohne „Letztes Bild“ verschwindet nach seinem Ende
                    from .media import probe
                    b_dur = b_time or (probe(bp)["duration"] or 0.0) / sp
                    g = ("[0:v]split[a1][a2];" + g.replace("[vo]", "[mix]") +
                         f";[mix][a2]overlay=0:0:enable='gte(t,{b_dur:.3f})':shortest=1[vo]")
                if b_img:
                    from .media import frame_size
                    size = frame_size(a_path) if a_path is not None else (1920, 1080)
                    pre = f"[1:v]{livemod.fit_filter(size, corner=cfg.live_mode == 'pip')}[bsrc];"
                else:
                    pre = f"[1:v]setpts=PTS/{sp:.4f}" + ("" if b_loop else ",tpad=stop=-1:stop_mode=clone") + "[bsrc];"
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = out.with_name(out.stem + ".part.mp4")
                args = FF + a_in + b_in + ["-filter_complex", pre + g, "-map", "[vo]"]
                if a_path is not None:
                    args += ["-map", "0:a?", "-c:a", "aac", "-b:a", "192k"]
                args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                         "-movflags", "+faststart", "-f", "mp4", str(tmp)]
                r = subprocess.run(args, capture_output=True, text=True, timeout=3 * 3600)
                if r.returncode != 0 or not tmp.exists():
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError((r.stderr or "ffmpeg Fehler").strip().splitlines()[-1])
                tmp.replace(out)
            except Exception as e:  # noqa: BLE001 - Fehler an die Oberfläche melden
                err = str(e)
                log.warning("Komposition %s: %s", rel, e)
            with self._lock:
                self.composing, self.compose_error = None, err
            if on_done:
                on_done(rel, err)

        threading.Thread(target=run, name="vibedtzt-compose", daemon=True).start()
        return rel

    def layers(self) -> dict:
        lv = self.video.live if self.video else None
        cur = self.video.current if self.video else None
        return {"target": self.layer_target, "mode": self.layer_mode, "opacity": round(self.layer_opacity, 3),
                "a": cur["button"] if cur else None, "b": lv["button"] if lv else None,
                "composing": self.composing, "compose_error": self.compose_error}

    def _press_live(self, b: Button) -> str:
        if not self.video or not self.video.available:
            raise LookupError("Video ist am Server nicht verfügbar (mpv installieren: sudo apt install mpv)")
        if self.video.live and self.video.live["button"] == b.id:
            self.video.live_off(b.id)
            return "stopped"
        try:
            url, in_graph = self._live_url(b)
            self.video.live_on(b.id, url, self._live_graph(b), in_graph)
        except ValueError as e:
            raise LookupError(str(e)) from e
        except MpvError as e:
            raise LookupError(str(e)) from e
        return "started"

    def stop(self, button_id: str, fade_out: float | None = None) -> None:
        with self._lock:
            b = self._button(button_id)
            fade = b.fade_out if fade_out is None else fade_out
            if b.kind == "video":
                if self.video:
                    if self.video.live and self.video.live["button"] == button_id:
                        self.video.live_off(button_id)
                        self._cancel_layer_timer()
                    self.video.stop(fade, button_id)
                return
            if b.kind == "live":
                if self.video:
                    self.video.live_off(button_id)
                return
            self.engine.stop_tag(button_id, fade)

    def stop_all(self, fade_out: float = 0.0) -> None:
        self.engine.stop_all(fade_out)
        if self.video:
            self.video.stop(fade_out)
            self.video.live_off()

    def state(self) -> list[dict]:
        return [
            {
                "voice": v.voice_id,
                "button": v.tag,
                "position": round(v.position, 2),
                "duration": round(v.duration, 2),
                "loop": v.loop,
                "fading": v.fading,
                "paused": v.paused,
            }
            for v in self.engine.active()
        ] + (self.video.state() if self.video else [])
