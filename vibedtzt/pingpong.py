"""Pingpong-Loops für Videos: erst vorwärts, dann rückwärts, nahtlos wiederholt.

mpv kann zwar rückwärts spielen, stockt aber beim Richtungswechsel spürbar (im Test
über eine Sekunde, weil es ein ganzes Keyframe-Intervall rückwärts dekodieren muss).
Deshalb rechnen wir beim Laden der Session mit ffmpeg einmalig eine Datei
„vorwärts + rückwärts“ vor, die dann als normaler Loop läuft.

Damit der Speicherbedarf klein bleibt, wird das Video in kurze Stücke zerlegt; nur
ein Stück wird jeweils im RAM umgedreht (ffmpeg-Filter ``reverse`` puffert alle Bilder).
Ergebnis liegt in ``data/cache/pingpong/`` und wird wiederverwendet, solange sich die
Quelldatei nicht ändert.
"""
from __future__ import annotations

import hashlib
import logging
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

SEGMENT_SECONDS = 2.0
VIDEO = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-bf", "0"]
AUDIO = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]


def _run(args: list[str]) -> None:
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip().splitlines()[-1:] or [f"ffmpeg Fehler {r.returncode}"])


def _has_audio(src: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                        "-of", "csv=p=0", str(src)], capture_output=True, text=True)
    return bool(r.stdout.strip())


def make_pingpong(src: Path, dst: Path, segment: float = SEGMENT_SECONDS) -> None:
    """Schreibt ``dst`` = ``src`` vorwärts, danach rückwärts (Bild und Ton).

    Das Bild wird in Stücken umgedreht und ohne Ton aneinandergehängt (so entstehen an
    den Stoßstellen keine Lücken), der Ton wird am Stück umgedreht (wenig Speicher)."""
    ff = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    audio = _has_audio(src)
    with tempfile.TemporaryDirectory(prefix="vibedtzt-pp-", dir=dst.parent) as tmp:
        t = Path(tmp)
        # 1) Bild neu kodieren und in gleich lange Stücke mit Keyframe am Anfang teilen
        _run(ff + ["-i", str(src), "-map", "0:v:0", "-an", *VIDEO,
                   "-force_key_frames", f"expr:gte(t,n_forced*{segment})",
                   "-f", "segment", "-segment_time", str(segment), "-reset_timestamps", "1",
                   str(t / "f%05d.mkv")])
        fwd = sorted(t.glob("f*.mkv"))
        if not fwd:
            raise RuntimeError("Video enthält keine Bilder")
        # 2) Jedes Stück einzeln umdrehen
        rev = []
        for f in fwd:
            r = t / ("r" + f.name[1:])
            _run(ff + ["-i", str(f), "-vf", "reverse", "-an", *VIDEO, str(r)])
            rev.append(r)
        # 3) Vorwärts-Stücke, dann die umgedrehten in umgekehrter Reihenfolge aneinanderhängen
        lst = t / "list.txt"
        lst.write_text("".join(f"file '{p.name}'\n" for p in fwd + rev[::-1]), encoding="utf-8")
        vid = t / "video.mkv"
        _run(ff + ["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(vid)])
        part = t / ("out" + dst.suffix)
        if audio:
            # 4) Ton: vorwärts + rückwärts am Stück, dazu das fertige Bild
            _run(ff + ["-i", str(vid), "-i", str(src), "-filter_complex",
                       "[1:a:0]asplit[a][b];[b]areverse[r];[a][r]concat=n=2:v=0:a=1[out]",
                       "-map", "0:v", "-map", "[out]", "-c:v", "copy", *AUDIO, str(part)])
        else:
            vid.replace(part)
        part.replace(dst)


class PingPongCache:
    """Erzeugt Pingpong-Fassungen im Hintergrund, eine nach der anderen."""

    def __init__(self, cache_dir: Path, on_ready: Callable[[], None] | None = None):
        self.dir = Path(cache_dir)
        self.on_ready = on_ready or (lambda: None)
        self.available = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
        self.errors: dict[str, str] = {}   # Quellpfad -> Fehlertext
        self.busy: str | None = None
        self._queue: list[Path] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def target(self, src: Path) -> Path:
        st = src.stat()
        key = hashlib.sha1(f"{src.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
        return self.dir / f"{src.stem[:40]}-{key}.mkv"

    def ready(self, src: Path) -> Path | None:
        try:
            p = self.target(src)
        except OSError:
            return None
        return p if p.is_file() else None

    def request(self, sources: list[Path]) -> None:
        """Diese Quellen sollen bereitstehen; fehlende werden der Reihe nach erzeugt."""
        if not self.available:
            return
        with self._lock:
            self._queue = [s for s in sources if not self.ready(s) and str(s) not in self.errors]
        if self._queue:
            if not self._thread:
                self._thread = threading.Thread(target=self._run, name="pingpong", daemon=True)
                self._thread.start()
            self._wake.set()

    def _run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            while True:
                with self._lock:
                    if not self._queue:
                        break
                    src = self._queue.pop(0)
                if self.ready(src):
                    continue
                self.busy = src.name
                try:
                    self.dir.mkdir(parents=True, exist_ok=True)
                    dst = self.target(src)
                    for old in self.dir.glob(f"{src.stem[:40]}-*.mkv"):
                        old.unlink(missing_ok=True)  # alte Fassung derselben Datei
                    log.info("Pingpong-Fassung für %s wird erzeugt …", src.name)
                    make_pingpong(src, dst)
                    log.info("Pingpong-Fassung für %s fertig", src.name)
                except Exception as e:
                    msg = e.args[0][0] if e.args and isinstance(e.args[0], list) and e.args[0] else str(e)
                    log.warning("Pingpong für %s fehlgeschlagen: %s", src.name, msg)
                    self.errors[str(src)] = str(msg)
                finally:
                    self.busy = None
                self.on_ready()
