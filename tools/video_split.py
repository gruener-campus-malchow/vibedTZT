#!/usr/bin/env python3
"""Teilt eine große Videodatei in gleich lange Clips (mit ffmpeg).

Aufruf:   python3 tools/video_split.py GROSSES_VIDEO.mp4 [ZIELORDNER]

Ablauf:
  1. Frage nach der Clip-Länge (z. B. "30", "1:30", "90s", "2m").
  2. Zeigt, wie viele Clips daraus entstehen (und wie lang der letzte wird).
  3. Fragt erneut nach der Länge: Enter übernimmt sie, eine neue Zahl rechnet neu.
  4. Fragt, ob schnell (ohne Neukodieren, Schnitt an Keyframes, Längen ±1–2 s)
     oder genau (neu kodiert, bildgenau, dauert länger) geschnitten werden soll.

Die Clips landen in ZIELORDNER (Standard: "<name>_clips" neben der Quelle) als
<name>_001.mp4, <name>_002.mp4, … und lassen sich direkt in den Pool hochladen.
Benötigt: ffmpeg und ffprobe (sudo apt install ffmpeg).
"""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import sys
from pathlib import Path


def fmt(seconds: float) -> str:
    s = int(round(seconds))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_length(text: str) -> float | None:
    """ "30" / "30s" = 30 s, "2m" = 120 s, "1:30" = 90 s, "1:02:03" = 3723 s."""
    t = text.strip().lower().replace(",", ".")
    if not t:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(s|sek|m|min|h)?", t)
    if m:
        unit = {"m": 60, "min": 60, "h": 3600}.get(m.group(2) or "", 1)
        return float(m.group(1)) * unit
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}(\.\d+)?", t):
        value = 0.0
        for part in t.split(":"):
            value = value * 60 + float(part)
        return value
    raise ValueError(f"„{text}“ verstehe ich nicht – z. B. 30, 90s, 2m oder 1:30")


def duration_of(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        sys.exit(f"Konnte die Länge von {path} nicht lesen: {r.stderr.strip() or 'unbekanntes Format'}")


def plan(total: float, length: float) -> tuple[int, float]:
    """Anzahl der Clips und Länge des letzten Clips."""
    count = max(1, math.ceil(total / length - 1e-6))
    return count, total - (count - 1) * length


def ask_length(total: float, previous: float | None = None) -> float:
    while True:
        hint = f" [Enter = {fmt(previous)}]" if previous else ""
        try:
            text = input(f"Länge je Clip{hint}: ")
        except EOFError:
            sys.exit(1)
        try:
            value = parse_length(text)
        except ValueError as e:
            print(e)
            continue
        if value is None:
            if previous:
                return previous
            continue
        if value <= 0:
            print("Die Länge muss größer als 0 sein.")
        elif value >= total:
            print(f"Das Video ist nur {fmt(total)} lang – bitte kürzer wählen.")
        else:
            return value


def split(src: Path, out_dir: Path, length: float, count: int, exact: bool) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    digits = max(3, len(str(count)))
    pattern = out_dir / f"{src.stem}_%0{digits}d{src.suffix if not exact else '.mp4'}"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-nostdin", "-i", str(src),
           "-map", "0:v:0", "-map", "0:a?"]
    if exact:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-force_key_frames", f"expr:gte(t,n_forced*{length})", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-c", "copy"]
    cmd += ["-f", "segment", "-segment_time", f"{length}", "-reset_timestamps", "1",
            "-segment_start_number", "1", str(pattern)]
    print("\nSchneide …")
    r = subprocess.run(cmd)
    if r.returncode != 0:
        sys.exit("ffmpeg ist mit einem Fehler beendet worden.")


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0 if len(sys.argv) > 1 else 1)
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        sys.exit("ffmpeg/ffprobe fehlt: sudo apt install ffmpeg")
    src = Path(sys.argv[1]).expanduser()
    if not src.is_file():
        sys.exit(f"Datei nicht gefunden: {src}")
    out_dir = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else src.with_name(f"{src.stem}_clips")

    total = duration_of(src)
    print(f"{src.name}: {fmt(total)} ({total:.1f} s)")

    length = ask_length(total)
    while True:
        count, last = plan(total, length)
        note = "" if abs(last - length) < 0.05 else f", der letzte nur {fmt(last)}"
        print(f"→ {count} Clips à {fmt(length)}{note}.")
        new = ask_length(total, previous=length)
        if abs(new - length) < 1e-9:
            break
        length = new

    try:
        mode = input("Schnell (ohne Neukodieren, Schnitt an Keyframes) oder genau (neu kodieren)? [S/g]: ")
    except EOFError:
        sys.exit(1)
    exact = mode.strip().lower().startswith("g")
    if out_dir.exists() and any(out_dir.iterdir()):
        ans = input(f"{out_dir} ist nicht leer, gleichnamige Clips werden überschrieben. Weiter? [j/N]: ")
        if not ans.strip().lower().startswith("j"):
            sys.exit("Abgebrochen.")
    split(src, out_dir, length, count, exact)
    clips = sorted(out_dir.glob(f"{src.stem}_*"))
    print(f"Fertig: {len(clips)} Clips in {out_dir}")


if __name__ == "__main__":
    main()
