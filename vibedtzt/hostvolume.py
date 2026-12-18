"""Lautstärke der Soundkarte des Servers (System-Mixer) lesen und setzen.

Reihenfolge:
  1. pactl  – PipeWire (Mint 22, Ubuntu MATE 24.04) und PulseAudio (Mint 21)
  2. amixer – reines ALSA (z. B. Raspberry Pi ohne Desktop)
"""
from __future__ import annotations

import re
import shutil
import subprocess
import threading

_lock = threading.Lock()


class HostVolumeError(RuntimeError):
    pass


def _run(*cmd: str) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError) as e:
        raise HostVolumeError(str(e)) from e
    if r.returncode != 0:
        raise HostVolumeError((r.stderr or r.stdout).strip() or f"{cmd[0]} fehlgeschlagen")
    return r.stdout


def backend() -> str | None:
    if shutil.which("pactl"):
        try:
            _run("pactl", "get-sink-volume", "@DEFAULT_SINK@")
            return "pactl"
        except HostVolumeError:
            pass
    if shutil.which("amixer"):
        return "amixer"
    return None


_AMIXER_CONTROLS = ("Master", "PCM", "Speaker", "Headphone")


def _amixer_control() -> str:
    out = _run("amixer", "scontrols")
    for c in _AMIXER_CONTROLS:
        if f"'{c}'" in out:
            return c
    m = re.search(r"'([^']+)'", out)
    if not m:
        raise HostVolumeError("Kein ALSA-Regler gefunden")
    return m.group(1)


def get_volume() -> dict:
    """{'volume': 0..150 (Prozent), 'muted': bool, 'backend': str, 'name': str}"""
    with _lock:
        b = backend()
        if b == "pactl":
            vol = _run("pactl", "get-sink-volume", "@DEFAULT_SINK@")
            mute = _run("pactl", "get-sink-mute", "@DEFAULT_SINK@")
            perc = [int(x) for x in re.findall(r"(\d+)%", vol)]
            name = _run("pactl", "get-default-sink").strip()
            return {"volume": round(sum(perc) / len(perc)) if perc else 0,
                    "muted": "yes" in mute.lower() or "ja" in mute.lower(),
                    "backend": "pactl", "name": name}
        if b == "amixer":
            ctl = _amixer_control()
            out = _run("amixer", "sget", ctl)
            perc = [int(x) for x in re.findall(r"\[(\d+)%\]", out)]
            muted = "[off]" in out
            return {"volume": round(sum(perc) / len(perc)) if perc else 0, "muted": muted,
                    "backend": "amixer", "name": ctl}
        raise HostVolumeError("Weder pactl noch amixer gefunden (sudo apt install pulseaudio-utils oder alsa-utils)")


def set_volume(volume: int | None = None, muted: bool | None = None) -> dict:
    with _lock:
        b = backend()
        if b == "pactl":
            if volume is not None:
                _run("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{int(volume)}%")
            if muted is not None:
                _run("pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0")
        elif b == "amixer":
            ctl = _amixer_control()
            if volume is not None:
                _run("amixer", "-q", "sset", ctl, f"{min(100, int(volume))}%")
            if muted is not None:
                _run("amixer", "-q", "sset", ctl, "mute" if muted else "unmute")
        else:
            raise HostVolumeError("Weder pactl noch amixer gefunden")
    return get_volume()
