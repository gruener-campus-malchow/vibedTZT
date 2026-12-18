"""Misst die Latenz der Audio-Engine auf dem aktuellen Rechner.

Aufruf:
    python tools/latency_test.py                 # Standardgerät
    python tools/latency_test.py --list          # Geräte anzeigen
    python tools/latency_test.py --device 2 --blocksize 128

Gemessen werden:
  * Reaktionszeit: Zeit vom play()-Aufruf bis der Mixer den Ton in einen
    Audioblock schreibt (Software-Anteil).
  * Treiberlatenz: von PortAudio gemeldete Ausgangslatenz (Puffer bis DAC).
Die Summe ist eine gute Schätzung für "Klick bis Ton" ohne Netzwerk.
"""
from __future__ import annotations

import argparse
import statistics
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vibedtzt.engine import AudioEngine, list_devices  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="Audiogeräte auflisten")
    ap.add_argument("--device", default=None, help="Gerätenummer oder -name")
    ap.add_argument("--samplerate", type=int, default=48000)
    ap.add_argument("--blocksize", type=int, default=256)
    ap.add_argument("--runs", type=int, default=20)
    args = ap.parse_args()

    if args.list:
        print(list_devices())
        return

    import os
    os.environ.setdefault("PIPEWIRE_LATENCY", f"{args.blocksize}/{args.samplerate}")
    os.environ.setdefault("PULSE_LATENCY_MSEC", str(max(5, round(args.blocksize / args.samplerate * 2000))))

    device = int(args.device) if args.device and args.device.isdigit() else args.device
    eng = AudioEngine(samplerate=args.samplerate, blocksize=args.blocksize, device=device)

    # Kurzer Klick (5 ms, 1 kHz)
    t = np.arange(int(0.005 * args.samplerate)) / args.samplerate
    eng.add("click", (0.3 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32), args.samplerate)

    heard = threading.Event()
    original_render = eng.mixer.render

    def render(frames):
        block = original_render(frames)
        if not heard.is_set() and np.any(block):
            heard.set()
        return block

    eng.mixer.render = render
    eng.start()
    time.sleep(0.5)

    reactions = []
    for _ in range(args.runs):
        heard.clear()
        t0 = time.perf_counter()
        eng.play("click")
        heard.wait(1.0)
        reactions.append((time.perf_counter() - t0) * 1000)
        time.sleep(0.15)

    driver = (eng.output_latency or 0) * 1000
    eng.stop_stream()

    block_ms = args.blocksize / args.samplerate * 1000
    print(f"Blockgröße:        {args.blocksize} Frames = {block_ms:.1f} ms")
    print(f"Reaktionszeit:     Median {statistics.median(reactions):.1f} ms, max {max(reactions):.1f} ms")
    print(f"Treiberlatenz:     {driver:.1f} ms")
    print(f"Geschätzt gesamt:  ~{statistics.median(reactions) + driver:.1f} ms (ohne Netzwerk)")
    print(f"Aussetzer (xruns): {eng.xruns}")


if __name__ == "__main__":
    main()
