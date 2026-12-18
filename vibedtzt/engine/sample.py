"""Laden und Vorbereiten von Audio-Samples.

Alle Samples werden beim Laden einer Session vollständig dekodiert und in das
Engine-Format gebracht (float32, feste Abtastrate, feste Kanalzahl). Beim
Abspielen ist dann keine Datei- oder Dekodierarbeit mehr nötig, was die
Latenz zwischen Klick und Ton minimiert.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class Sample:
    """Ein vollständig dekodiertes Sample im Engine-Format."""

    name: str
    data: np.ndarray  # Form (frames, channels), float32
    samplerate: int

    @property
    def frames(self) -> int:
        return self.data.shape[0]

    @property
    def duration(self) -> float:
        return self.frames / self.samplerate


def _to_channels(data: np.ndarray, channels: int) -> np.ndarray:
    if data.ndim == 1:
        data = data[:, None]
    src = data.shape[1]
    if src == channels:
        return data
    if src == 1:
        return np.repeat(data, channels, axis=1)
    if channels == 1:
        return data.mean(axis=1, keepdims=True)
    # Mehr Kanäle als gewünscht: die ersten nehmen, weniger: auffüllen.
    if src > channels:
        return data[:, :channels]
    pad = np.repeat(data[:, -1:], channels - src, axis=1)
    return np.concatenate([data, pad], axis=1)


def _resample(data: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Einfache lineare Umrechnung der Abtastrate (einmalig beim Laden)."""
    if src_rate == dst_rate or data.shape[0] == 0:
        return data
    n_out = int(round(data.shape[0] * dst_rate / src_rate))
    x_old = np.arange(data.shape[0], dtype=np.float64)
    x_new = np.linspace(0, data.shape[0] - 1, n_out)
    out = np.empty((n_out, data.shape[1]), dtype=np.float32)
    for ch in range(data.shape[1]):
        out[:, ch] = np.interp(x_new, x_old, data[:, ch])
    return out


def prepare(name: str, data: np.ndarray, src_rate: int, samplerate: int, channels: int) -> Sample:
    """Bringt Rohdaten ins Engine-Format."""
    data = np.asarray(data, dtype=np.float32)
    data = _to_channels(data, channels)
    data = _resample(data, src_rate, samplerate)
    return Sample(name=name, data=np.ascontiguousarray(data, dtype=np.float32), samplerate=samplerate)


def load_file(path: str | Path, samplerate: int, channels: int) -> Sample:
    """Lädt eine Audiodatei (WAV, FLAC, OGG, MP3 je nach libsndfile)."""
    import soundfile as sf

    path = Path(path)
    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    return prepare(path.name, data, rate, samplerate, channels)
