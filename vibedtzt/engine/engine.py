"""AudioEngine: Sample-Cache + Mixer + Audioausgabe.

Beispiel::

    eng = AudioEngine()
    eng.start()
    eng.load("donner", "pool/donner.wav")
    vid = eng.play("donner", volume=0.8, speed=1.0, loop=False)
    eng.stop(vid, fade_out=2.0)
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np

from .mixer import Mixer, VoiceInfo
from .sample import Sample, load_file, prepare


class AudioEngine:
    def __init__(
        self,
        samplerate: int = 48000,
        channels: int = 2,
        blocksize: int = 256,
        device: int | str | None = None,
        latency: str | float = "low",
        max_voices: int = 64,
    ):
        self.samplerate = samplerate
        self.channels = channels
        self.blocksize = blocksize
        self.device = device
        self.latency = latency
        self.mixer = Mixer(samplerate, channels, max_voices)
        self.samples: dict[str, Sample] = {}
        self._stream = None
        self._lock = threading.Lock()
        self.xruns = 0  # Anzahl Aussetzer, die PortAudio gemeldet hat
        # Mixer-Last: Rechenzeit pro Block im Verhältnis zur Blockdauer (1.0 = 100 %)
        self.dsp_load = 0.0
        self.dsp_peak = 0.0

    # ------------------------------------------------------------ Samples

    def load(self, key: str, path: str | Path) -> Sample:
        """Lädt und dekodiert eine Datei in den RAM-Cache."""
        sample = load_file(path, self.samplerate, self.channels)
        with self._lock:
            self.samples[key] = sample
        return sample

    def add(self, key: str, data: np.ndarray, samplerate: int) -> Sample:
        """Fügt bereits vorhandene Audiodaten hinzu (z. B. für Tests)."""
        sample = prepare(key, data, samplerate, self.samplerate, self.channels)
        with self._lock:
            self.samples[key] = sample
        return sample

    def put(self, key: str, sample: Sample) -> None:
        """Legt ein fertiges Sample (z. B. eine gestretchte Kopie) in den Cache."""
        with self._lock:
            self.samples[key] = sample

    def unload(self, key: str) -> None:
        with self._lock:
            self.samples.pop(key, None)

    def memory_bytes(self) -> int:
        return sum(s.data.nbytes for s in self.samples.values())

    # ----------------------------------------------------------- Abspielen

    def play(self, key: str, volume: float = 1.0, speed: float = 1.0, loop: bool = False,
             fade_in: float = 0.0, tag: str | None = None) -> int:
        return self.mixer.play(self.samples[key], volume, speed, loop, fade_in, tag)

    def stop(self, voice_id: int, fade_out: float = 0.0) -> None:
        self.mixer.stop(voice_id, fade_out)

    def stop_tag(self, tag: str, fade_out: float = 0.0) -> None:
        self.mixer.stop_tag(tag, fade_out)

    def stop_all(self, fade_out: float = 0.0) -> None:
        self.mixer.stop_all(fade_out)

    def pause_tag(self, tag: str, paused: bool) -> None:
        self.mixer.pause_tag(tag, paused)

    def restart_tag(self, tag: str) -> None:
        self.mixer.restart_tag(tag)

    def set_volume(self, voice_id: int, volume: float) -> None:
        self.mixer.set_volume(voice_id, volume)

    def set_speed(self, voice_id: int, speed: float) -> None:
        self.mixer.set_speed(voice_id, speed)

    def set_loop(self, voice_id: int, loop: bool) -> None:
        self.mixer.set_loop(voice_id, loop)

    def active(self) -> tuple[VoiceInfo, ...]:
        return self.mixer.active()

    # ------------------------------------------------------------ Ausgabe

    def _callback(self, outdata, frames, time_info, status):  # Audio-Thread
        if status.output_underflow:
            self.xruns += 1
        t0 = time.perf_counter()
        outdata[:] = self.mixer.render(frames)
        self._measure(time.perf_counter() - t0, frames)

    def _measure(self, seconds: float, frames: int) -> None:
        ratio = seconds * self.samplerate / max(1, frames)
        self.dsp_load += (ratio - self.dsp_load) * 0.05
        self.dsp_peak = max(self.dsp_peak, ratio)

    def take_dsp_peak(self) -> float:
        peak, self.dsp_peak = self.dsp_peak, 0.0
        return peak

    def start(self, backend: str = "sounddevice") -> None:
        """Startet die Ausgabe.

        backend="sounddevice": echtes Audiogerät über PortAudio.
        backend="null": kein Ton, der Mixer läuft trotzdem in Echtzeit
        (für Rechner ohne Audiogerät, Entwicklung und Tests).
        """
        if backend == "null":
            self._start_null()
            return
        import sounddevice as sd

        self._stream = sd.OutputStream(
            samplerate=self.samplerate,
            channels=self.channels,
            dtype="float32",
            blocksize=self.blocksize,
            device=self.device,
            latency=self.latency,
            callback=self._callback,
        )
        self._stream.start()

    def _start_null(self) -> None:
        stop = threading.Event()

        def run():
            period = self.blocksize / self.samplerate
            nxt = time.perf_counter()
            while not stop.is_set():
                t0 = time.perf_counter()
                self.mixer.render(self.blocksize)
                self._measure(time.perf_counter() - t0, self.blocksize)
                nxt += period
                delay = nxt - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                else:
                    nxt = time.perf_counter()

        thread = threading.Thread(target=run, name="null-audio", daemon=True)
        thread.start()
        self._null = (thread, stop)

    def stop_stream(self) -> None:
        null = getattr(self, "_null", None)
        if null is not None:
            null[1].set()
            null[0].join(1.0)
            self._null = None
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    @property
    def output_latency(self) -> float | None:
        """Vom Treiber gemeldete Ausgangslatenz in Sekunden."""
        return None if self._stream is None else self._stream.latency

    def run_offline(self, seconds: float) -> np.ndarray:
        """Rendert ohne Audiogerät (für Tests und zum Export)."""
        blocks = []
        total = int(seconds * self.samplerate)
        done = 0
        while done < total:
            n = min(self.blocksize, total - done)
            blocks.append(self.mixer.render(n))
            done += n
        return np.concatenate(blocks) if blocks else np.zeros((0, self.channels), np.float32)


def list_devices() -> str:
    import sounddevice as sd

    return str(sd.query_devices())

