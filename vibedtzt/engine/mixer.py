"""Echtzeit-Mixer.

Der Mixer mischt beliebig viele gleichzeitig laufende "Voices" (eine Voice =
ein abspielender Knopf). Er wird aus dem Audio-Callback heraus mit
``render(frames)`` aufgerufen. Steuerbefehle aus anderen Threads (Webserver)
landen in einer Warteschlange und werden zu Beginn des nächsten Blocks
übernommen, so dass der Audio-Thread nie auf Sperren warten muss.
"""
from __future__ import annotations

import itertools
from collections import deque
from dataclasses import dataclass

import numpy as np

from .sample import Sample


@dataclass
class VoiceInfo:
    """Öffentlicher, unveränderlicher Zustand einer Voice für die Oberfläche."""

    voice_id: int
    sample: str
    tag: str | None
    position: float  # Sekunden
    duration: float  # Sekunden (Originalgeschwindigkeit)
    loop: bool
    volume: float
    speed: float
    fading: bool = False  # Fade-out läuft bereits
    paused: bool = False


@dataclass
class _Voice:
    voice_id: int
    sample: Sample
    tag: str | None
    volume: float
    speed: float
    loop: bool
    pos: float = 0.0
    gain: float = 0.0  # aktuell angewandte Lautstärke (für Rampen)
    fade_in_left: int = 0
    fade_in_total: int = 0
    fade_out_left: int = -1  # -1 = kein Fade-out aktiv
    fade_out_total: int = 0
    finished: bool = False
    paused: bool = False  # Pause angefordert
    halted: bool = False  # Pause erreicht (nach kurzer Abblende), Position steht


class Mixer:
    # Rampe bei Lautstärkeänderungen, verhindert Knacken (in Frames).
    RAMP_FRAMES = 256
    # Kurze Ab-/Aufblende bei Pause, Fortsetzen und Sprung an den Anfang (gegen Knackser)
    PAUSE_FRAMES = 480

    def __init__(self, samplerate: int = 48000, channels: int = 2, max_voices: int = 64):
        self.samplerate = samplerate
        self.channels = channels
        self.max_voices = max_voices
        self.master_volume = 1.0
        self._ids = itertools.count(1)
        self._commands: deque = deque()
        self._voices: dict[int, _Voice] = {}
        self._snapshot: tuple[VoiceInfo, ...] = ()
        self.finished_events: deque[int] = deque()
        # Pegelmessung: Spitzenwerte je Kanal seit der letzten Abfrage
        self._peak = [0.0] * channels
        self._clipped = 0  # Anzahl übersteuerter Blöcke seit der letzten Abfrage

    # ------------------------------------------------------------------ API
    # Diese Methoden sind aus beliebigen Threads aufrufbar.

    def play(
        self,
        sample: Sample,
        volume: float = 1.0,
        speed: float = 1.0,
        loop: bool = False,
        fade_in: float = 0.0,
        tag: str | None = None,
    ) -> int:
        if speed <= 0:
            raise ValueError("speed muss > 0 sein")
        voice_id = next(self._ids)
        self._commands.append(("play", voice_id, sample, float(volume), float(speed), bool(loop), float(fade_in), tag))
        return voice_id

    def stop(self, voice_id: int, fade_out: float = 0.0) -> None:
        self._commands.append(("stop", voice_id, float(fade_out)))

    def stop_tag(self, tag: str, fade_out: float = 0.0) -> None:
        self._commands.append(("stop_tag", tag, float(fade_out)))

    def stop_all(self, fade_out: float = 0.0) -> None:
        self._commands.append(("stop_all", float(fade_out)))

    def pause_tag(self, tag: str, paused: bool) -> None:
        """Pausiert alle Voices eines Knopfs (Position bleibt) bzw. setzt sie fort."""
        self._commands.append(("pause_tag", tag, bool(paused)))

    def restart_tag(self, tag: str) -> None:
        """Springt bei allen Voices eines Knopfs an den Anfang (und hebt eine Pause auf)."""
        self._commands.append(("restart_tag", tag))

    def set_volume(self, voice_id: int, volume: float) -> None:
        self._commands.append(("volume", voice_id, float(volume)))

    def set_speed(self, voice_id: int, speed: float) -> None:
        if speed <= 0:
            raise ValueError("speed muss > 0 sein")
        self._commands.append(("speed", voice_id, float(speed)))

    def set_loop(self, voice_id: int, loop: bool) -> None:
        self._commands.append(("loop", voice_id, bool(loop)))

    def take_levels(self) -> tuple[list[float], int]:
        """Spitzenpegel je Kanal (linear, 1.0 = 0 dBFS, >1 = übersteuert) und
        Anzahl übersteuerter Blöcke seit dem letzten Aufruf; setzt beides zurück."""
        peak, clipped = self._peak, self._clipped
        self._peak = [0.0] * self.channels
        self._clipped = 0
        return peak, clipped

    def active(self) -> tuple[VoiceInfo, ...]:
        """Momentaufnahme der laufenden Voices (Stand des letzten Blocks)."""
        return self._snapshot

    # ------------------------------------------------------- Audio-Thread

    def _frames(self, seconds: float) -> int:
        return max(0, int(seconds * self.samplerate))

    def _start_fade_out(self, v: _Voice, seconds: float) -> None:
        n = self._frames(seconds)
        if n == 0 or v.halted:
            v.finished = True
        elif v.fade_out_left < 0 or n < v.fade_out_left:
            v.fade_out_left = n
            v.fade_out_total = n

    def _apply_commands(self) -> None:
        while self._commands:
            cmd = self._commands.popleft()
            kind = cmd[0]
            if kind == "play":
                _, vid, sample, volume, speed, loop, fade_in, tag = cmd
                if len(self._voices) >= self.max_voices:
                    # Älteste Voice opfern, damit neue Klicks immer klingen.
                    oldest = min(self._voices)
                    del self._voices[oldest]
                    self.finished_events.append(oldest)
                n_in = self._frames(fade_in)
                self._voices[vid] = _Voice(
                    voice_id=vid, sample=sample, tag=tag, volume=volume, speed=speed, loop=loop,
                    gain=volume, fade_in_left=n_in, fade_in_total=n_in,
                )
            elif kind == "stop":
                v = self._voices.get(cmd[1])
                if v:
                    self._start_fade_out(v, cmd[2])
            elif kind == "stop_tag":
                for v in self._voices.values():
                    if v.tag == cmd[1]:
                        self._start_fade_out(v, cmd[2])
            elif kind == "stop_all":
                for v in self._voices.values():
                    self._start_fade_out(v, cmd[1])
            elif kind == "pause_tag":
                for v in self._voices.values():
                    if v.tag == cmd[1] and v.fade_out_left < 0:
                        v.paused = cmd[2]
                        if not v.paused and v.halted:
                            v.halted = False
                            v.fade_in_left = v.fade_in_total = self.PAUSE_FRAMES
            elif kind == "restart_tag":
                for v in self._voices.values():
                    if v.tag == cmd[1] and v.fade_out_left < 0:
                        v.pos = 0.0
                        v.paused = v.halted = False
                        v.fade_in_left = v.fade_in_total = self.PAUSE_FRAMES
            elif kind == "volume":
                v = self._voices.get(cmd[1])
                if v:
                    v.volume = cmd[2]
            elif kind == "speed":
                v = self._voices.get(cmd[1])
                if v:
                    v.speed = cmd[2]
            elif kind == "loop":
                v = self._voices.get(cmd[1])
                if v:
                    v.loop = cmd[2]

    def _envelope(self, v: _Voice, n: int) -> np.ndarray:
        """Hüllkurve aus Lautstärke-Rampe, Fade-in und Fade-out."""
        env = np.ones(n, dtype=np.float32)
        idx = np.arange(n, dtype=np.float32)
        # Lautstärke (mit Rampe zum Zielwert)
        if v.gain != v.volume:
            ramp_n = min(n, self.RAMP_FRAMES)
            step = (v.volume - v.gain) / self.RAMP_FRAMES
            gains = np.full(n, v.volume, dtype=np.float32)
            gains[:ramp_n] = v.gain + step * (idx[:ramp_n] + 1)
            reached = ramp_n == self.RAMP_FRAMES or abs(v.volume - gains[ramp_n - 1]) < 1e-6
            v.gain = v.volume if reached else float(gains[ramp_n - 1])
            env *= gains
        else:
            env *= v.volume
        if v.fade_in_left > 0:
            done = v.fade_in_total - v.fade_in_left
            fi = np.minimum(1.0, (done + idx + 1) / v.fade_in_total)
            env *= fi
            v.fade_in_left = max(0, v.fade_in_left - n)
        if v.fade_out_left >= 0:
            fo = np.maximum(0.0, (v.fade_out_left - idx - 1) / max(1, v.fade_out_total))
            env *= fo
            v.fade_out_left -= n
            if v.fade_out_left <= 0:
                v.finished = True
        return env

    def _render_voice(self, v: _Voice, out: np.ndarray) -> None:
        if v.halted:
            return
        n = out.shape[0]
        data = v.sample.data
        length = data.shape[0]
        if length == 0:
            v.finished = True
            return
        positions = v.pos + v.speed * np.arange(n, dtype=np.float64)
        if v.loop:
            positions = np.mod(positions, length)
            valid = n
        else:
            # Anzahl Frames, die noch im Sample liegen
            valid = int(np.searchsorted(positions, length - 1, side="right"))
            if valid < n:
                v.finished = True
            positions = positions[:valid]
        if valid == 0:
            v.finished = True
            return
        i0 = positions.astype(np.int64)
        frac = (positions - i0).astype(np.float32)[:, None]
        i1 = i0 + 1
        if v.loop:
            i1 %= length
        else:
            np.minimum(i1, length - 1, out=i1)
        chunk = data[i0] * (1.0 - frac) + data[i1] * frac
        env = self._envelope(v, valid)
        if v.paused:
            # Kurz abblenden, dann anhalten; die Position bleibt am Ende dieses Blocks stehen
            idx = np.arange(valid, dtype=np.float32)
            env *= np.maximum(0.0, 1.0 - (idx + 1) / self.PAUSE_FRAMES)
            v.halted = True
        out[:valid] += chunk * env[:, None]
        v.pos = v.pos + v.speed * n
        if v.loop:
            v.pos %= length

    def render(self, frames: int) -> np.ndarray:
        """Berechnet den nächsten Audioblock (frames x channels, float32)."""
        self._apply_commands()
        out = np.zeros((frames, self.channels), dtype=np.float32)
        for v in list(self._voices.values()):
            self._render_voice(v, out)
        for vid in [vid for vid, v in self._voices.items() if v.finished]:
            del self._voices[vid]
            self.finished_events.append(vid)
        if self.master_volume != 1.0:
            out *= self.master_volume
        peaks = np.abs(out).max(axis=0) if frames else np.zeros(self.channels)
        self._peak = [max(a, float(b)) for a, b in zip(self._peak, peaks)]
        if peaks.max(initial=0.0) > 1.0:
            self._clipped += 1
        np.clip(out, -1.0, 1.0, out=out)
        self._snapshot = tuple(
            VoiceInfo(
                voice_id=v.voice_id, sample=v.sample.name, tag=v.tag,
                position=v.pos / v.sample.samplerate, duration=v.sample.duration,
                loop=v.loop, volume=v.volume, speed=v.speed,
                fading=v.fade_out_left >= 0, paused=v.halted or v.paused,
            )
            for v in self._voices.values()
        )
        return out
