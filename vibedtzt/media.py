"""Vorschaubilder und Spieldauer für Pool-Dateien (über ffmpeg/ffprobe).

- Video: das erste Bild bzw. das Bild am Startpunkt des Knopfs.
- Bild: das Bild selbst (EXIF-Ausrichtung angewendet).
- Audio: eingebettetes Cover, sonst eine Wellenform (weiß auf transparent).

Ergebnisse liegen in ``data/cache/thumbs/`` und gelten, solange sich Größe und
Änderungszeit der Quelle nicht ändern. Fehlt ffmpeg, gibt es einfach keine Bilder.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .storage import is_image

log = logging.getLogger(__name__)

THUMB_WIDTH = 320
FF = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]


def _key(src: Path) -> str:
    st = src.stat()
    return hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}|v2".encode()).hexdigest()[:20]


def probe(src: Path) -> dict:
    """Dauer (s), ob Video- und ob Cover-Bild vorhanden ist."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type:stream_disposition=attached_pic",
                        "-of", "json", str(src)], capture_output=True, text=True, timeout=30)
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams", [])
    pics = [s for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic")]
    video = [s for s in streams if s.get("codec_type") == "video" and s not in pics]
    try:
        duration = float(data.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        duration = None
    if is_image(src.name):
        duration = None  # ffprobe meldet für JPEG 0,04 s
    return {"duration": duration, "video": bool(video), "cover": bool(pics),
            "audio": any(s.get("codec_type") == "audio" for s in streams)}


def frame_size(src: Path) -> tuple[int, int]:
    """Breite und Höhe des Bildes, wie ffmpeg es ausgibt (Drehung von Handyvideos beachtet)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(src), "-frames:v", "1",
                        "-c:v", "pgm", "-pix_fmt", "gray", "-f", "image2pipe", "-"], capture_output=True, timeout=30)
    try:
        w, h = r.stdout[:40].split()[1:3]
        return int(w), int(h)
    except (ValueError, IndexError):
        return 1920, 1080


def make_thumb(src: Path, dst: Path, info: dict, t: float = 0.0) -> None:
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    if is_image(src.name):
        from .images import orient_filter
        args = FF + ["-noautorotate", "-i", str(src), "-frames:v", "1",
                     "-vf", f"{orient_filter(src)}scale={THUMB_WIDTH}:-2,format=gbrap,premultiply=inplace=1,format=rgb24",
                     str(tmp)]
    elif info["video"]:
        args = FF + ["-ss", f"{max(0.0, t):.3f}", "-i", str(src), "-frames:v", "1", "-an",
                     "-vf", f"scale={THUMB_WIDTH}:-2", str(tmp)]
    elif info["cover"]:
        args = FF + ["-i", str(src), "-map", "0:v:0", "-frames:v", "1",
                     "-vf", f"scale={THUMB_WIDTH}:-2", str(tmp)]
    else:
        args = FF + ["-i", str(src), "-filter_complex",
                     "aformat=channel_layouts=mono,showwavespic=s=480x120:colors=white:scale=sqrt",
                     "-frames:v", "1", str(tmp)]
    r = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError((r.stderr or "ffmpeg Fehler").strip().splitlines()[-1])
    tmp.replace(dst)


class MediaCache:
    """Erzeugt Vorschaubilder/Dauer bei Bedarf und auf Vorrat (im Hintergrund)."""

    def __init__(self, cache_dir: Path):
        self.dir = cache_dir
        self.available = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
        self._lock = threading.Lock()
        self._busy: dict[str, threading.Event] = {}
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vibedtzt-thumb")

    def _paths(self, src: Path) -> tuple[Path, Path, Path]:
        k = _key(src)
        return self.dir / f"{k}.json", self.dir / f"{k}.jpg", self.dir / f"{k}.png"

    def info(self, src: Path) -> dict:
        """Dauer und Bildart; legt dabei auch das Vorschaubild an."""
        if not self.available or not src.is_file():
            return {"duration": None, "thumb": None}
        meta, jpg, png = self._paths(src)
        if meta.exists():
            try:
                return json.loads(meta.read_text())
            except (OSError, ValueError):
                pass
        with self._lock:
            ev = self._busy.get(meta.name)
            mine = ev is None
            if mine:
                ev = self._busy[meta.name] = threading.Event()
        if not mine:
            ev.wait(130)
            return self.info(src) if meta.exists() else {"duration": None, "thumb": None}
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            p = probe(src)
            dst = jpg if (p["video"] or p["cover"]) else png
            thumb = None
            if p["video"] or p["cover"] or p["audio"]:
                try:
                    make_thumb(src, dst, p)
                    # Stille ergibt ein leeres Bild: dann lieber das Typ-Symbol zeigen
                    thumb = dst.name if dst.suffix != ".png" or dst.stat().st_size > 600 else None
                except (RuntimeError, subprocess.TimeoutExpired) as e:
                    log.info("Kein Vorschaubild für %s: %s", src.name, e)
            out = {"duration": p["duration"], "thumb": thumb,
                   "kind": "image" if is_image(src.name) else "video" if p["video"] else ("cover" if p["cover"] else "wave")}
            meta.write_text(json.dumps(out))
            return out
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            log.info("Medien-Info für %s fehlgeschlagen: %s", src.name, e)
            return {"duration": None, "thumb": None}
        finally:
            with self._lock:
                self._busy.pop(meta.name, None)
            ev.set()

    def thumb_path(self, src: Path, t: float = 0.0) -> Path | None:
        """Vorschaubild; bei Videos auf Wunsch am Zeitpunkt ``t`` (Startpunkt des Knopfs)."""
        info = self.info(src)
        if not info.get("thumb"):
            return None
        if info.get("kind") != "video" or t <= 0:
            return self.dir / info["thumb"]
        dst = self.dir / f"{_key(src)}_{int(round(t * 1000))}.jpg"
        if not dst.exists():
            try:
                make_thumb(src, dst, {"video": True, "cover": False, "duration": info.get("duration")}, t)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                log.info("Kein Vorschaubild für %s bei %.2f s: %s", src.name, t, e)
                return self.dir / info["thumb"]
        return dst

    def prepare(self, files: list[Path | tuple[Path, float]]) -> None:
        """Im Hintergrund vorbereiten (z. B. beim Laden einer Session). Einträge sind Pfade
        oder (Pfad, Startpunkt)."""
        if self.available:
            for f in files:
                if isinstance(f, tuple):
                    self._pool.submit(self.thumb_path, *f)
                else:
                    self._pool.submit(self.info, f)


def make_trim(src: Path, dst: Path, start: float, end: float | None) -> None:
    """Ausschnitt eines Videos (nur Bild, neu kodiert, bildgenau) – für Ebene B."""
    tmp = dst.with_name(dst.stem + ".part.mp4")
    args = FF + ["-ss", f"{start:.3f}"] + (["-to", f"{end:.3f}"] if end else []) + [
        "-i", str(src), "-map", "0:v:0", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", str(tmp)]
    r = subprocess.run(args, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise RuntimeError((r.stderr or "ffmpeg Fehler").strip().splitlines()[-1])
    tmp.replace(dst)


class TrimCache:
    """Geschnittene Fassungen für Ebene B (die Datei loopt dort als Ganzes)."""

    def __init__(self, cache_dir: Path):
        self.dir = cache_dir
        self._lock = threading.Lock()
        self._busy: set[str] = set()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vibedtzt-trim")

    def path(self, src: Path, start: float, end: float | None) -> Path:
        k = hashlib.sha1(f"{_key(src)}|{start:.3f}|{end}".encode()).hexdigest()[:20]
        return self.dir / f"{k}.mp4"

    def get(self, src: Path, start: float, end: float | None, wait: bool = False) -> Path | None:
        """Fertige Fassung, sonst None (und im Hintergrund anlegen). ``wait``: gleich anlegen."""
        dst = self.path(src, start, end)
        if dst.exists():
            return dst
        if wait:
            self._make(src, start, end)
            return dst if dst.exists() else None
        with self._lock:
            if dst.name in self._busy:
                return None
            self._busy.add(dst.name)
        self._pool.submit(self._make, src, start, end)
        return None

    def _make(self, src: Path, start: float, end: float | None) -> None:
        dst = self.path(src, start, end)
        try:
            if not dst.exists():
                self.dir.mkdir(parents=True, exist_ok=True)
                make_trim(src, dst, start, end)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            log.warning("Ausschnitt von %s nicht möglich: %s", src.name, e)
        finally:
            with self._lock:
                self._busy.discard(dst.name)
