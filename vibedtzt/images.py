"""Bilder für die Video-Ebenen: einmalig vorbereitete Kopien im Cache.

mpv zeigt Bilder nicht direkt aus dem Pool, sondern aus einer Kopie:

* ``flat``  – 1920×1080, Bild ganz sichtbar, Rest schwarz (Ebene A).
* ``alpha`` – mit Transparenz, höchstens 3840×2160 (Ebene B; auf die Größe des Videos
  darunter wird erst beim Einblenden eingepasst, siehe ``live.image_source``).

Dabei wird die Ausrichtung von Handyfotos (EXIF) angewendet, die der ffmpeg-Filter
``movie`` ignoriert. Abgespielt wird das Bild als endloser Strom mit 25 Bildern/s: Bei
einem einzelnen Standbild zeichnet mpv Blenden nicht neu und ein Video auf B steht still.
"""
from __future__ import annotations

import hashlib
import subprocess
import threading
from pathlib import Path

from .media import FF, _key

CANVAS = (1920, 1080)
MAX_ALPHA = (3840, 2160)
STREAM = "loop=loop=-1:size=1:start=0,setpts=N/25/TB"
# EXIF-Ausrichtung -> ffmpeg-Filter
ORIENT = {2: "hflip,", 3: "hflip,vflip,", 4: "vflip,", 5: "transpose=0,", 6: "transpose=1,",
          7: "transpose=3,", 8: "transpose=2,"}


def exif_orientation(src: Path) -> int:
    """EXIF-Ausrichtung (1–8) einer JPEG-Datei, sonst 1."""
    try:
        with open(src, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return 1
            while True:
                head = f.read(4)
                if len(head) < 4 or head[0] != 0xFF or head[1] == 0xDA:
                    return 1
                data = f.read(int.from_bytes(head[2:], "big") - 2)
                if head[1] == 0xE1 and data[:6] == b"Exif\0\0":
                    break
    except (OSError, ValueError):
        return 1
    t = data[6:]
    order = {b"II": "little", b"MM": "big"}.get(t[:2])
    if not order:
        return 1
    num = lambda a, n: int.from_bytes(t[a:a + n], order)  # noqa: E731
    ifd = num(4, 4)
    for i in range(min(num(ifd, 2), 200)):
        entry = ifd + 2 + 12 * i
        if num(entry, 2) == 0x0112:
            v = num(entry + 8, 2)
            return v if 1 <= v <= 8 else 1
    return 1


def orient_filter(src: Path) -> str:
    return ORIENT.get(exif_orientation(src), "")


def stream_url(flat: Path) -> str:
    """Adresse für mpv: das vorbereitete Bild als endloser Strom."""
    return f"av://lavfi:movie={flat},{STREAM}"


class ImageCache:
    def __init__(self, cache_dir: Path):
        self.dir = cache_dir
        self._lock = threading.Lock()

    def get(self, src: Path) -> tuple[Path, Path]:
        """(flat, alpha) – legt die Kopien bei Bedarf an (dauert meist deutlich unter 1 s).
        Löst RuntimeError aus, wenn das Bild nicht lesbar ist."""
        k = hashlib.sha1(f"{_key(src)}|img1".encode()).hexdigest()[:20]
        flat, alpha = self.dir / f"{k}_a.png", self.dir / f"{k}_b.png"
        with self._lock:
            if not (flat.exists() and alpha.exists()):
                self.dir.mkdir(parents=True, exist_ok=True)
                self._make(src, flat, alpha)
        return flat, alpha

    @staticmethod
    def _make(src: Path, flat: Path, alpha: Path) -> None:
        w, h = CANVAS
        mw, mh = MAX_ALPHA
        tmp = [p.with_name(p.stem + ".part.png") for p in (flat, alpha)]
        graph = (f"[0:v]{orient_filter(src)}format=rgba,split[x][y];"
                 f"[x]format=gbrap,premultiply=inplace=1,format=rgb24,"
                 f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
                 f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[a];"
                 f"[y]scale='min(iw,{mw})':'min(ih,{mh})':force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[b]")
        args = FF + ["-noautorotate", "-i", str(src), "-filter_complex", graph,
                     "-map", "[a]", "-frames:v", "1", str(tmp[0]), "-map", "[b]", "-frames:v", "1", str(tmp[1])]
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=60)
            if r.returncode != 0 or not all(p.exists() for p in tmp):
                raise RuntimeError(((r.stderr or "").strip().splitlines() or ["ffmpeg Fehler"])[-1])
            tmp[0].replace(flat)
            tmp[1].replace(alpha)
        except (OSError, subprocess.SubprocessError) as e:
            raise RuntimeError(f"ffmpeg: {e}") from e
        finally:
            for p in tmp:
                p.unlink(missing_ok=True)
