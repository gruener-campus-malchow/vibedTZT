"""Geschwindigkeit ändern, ohne die Tonhöhe zu verändern (Time-Stretching).

Nutzt Pedalboard (Spotify), das intern die Rubber-Band-Bibliothek verwendet.
Die Berechnung passiert einmalig beim Laden; beim Abspielen wird nur noch die
fertige Kopie ausgelesen, die Latenz bleibt also unverändert.
"""
from __future__ import annotations

import numpy as np

from .sample import Sample


class StretchUnavailable(RuntimeError):
    pass


def available() -> bool:
    try:
        import pedalboard  # noqa: F401
    except ImportError:
        return False
    return True


def stretch(sample: Sample, speed: float, name: str | None = None) -> Sample:
    """Gibt eine Kopie zurück, die `speed`-mal so schnell abläuft, bei gleicher Tonhöhe."""
    if speed == 1.0:
        return sample
    try:
        import pedalboard
    except ImportError as e:
        raise StretchUnavailable("Für „Tonhöhe beibehalten“ fehlt das Paket pedalboard (./install.sh erneut ausführen)") from e
    data = np.ascontiguousarray(sample.data.T)  # (Kanäle, Frames)
    out = pedalboard.time_stretch(data, float(sample.samplerate), stretch_factor=float(speed))
    out = np.ascontiguousarray(np.asarray(out, dtype=np.float32).T)
    return Sample(name=name or sample.name, data=out, samplerate=sample.samplerate)
