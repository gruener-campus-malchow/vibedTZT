"""Einfache Konsolen-Demo der Engine, ganz ohne Webserver.

Aufruf:
    python tools/demo.py donner.wav regen.ogg musik.mp3

Danach Befehle eintippen und Enter drücken:
    1..9          Sample Nr. n abspielen (überlagert)
    l 2           Sample 2 als Loop starten
    s 2 1.5       Sample 2 mit Speed 1.5 abspielen
    v 0.5         Lautstärke für nächste Starts
    f 3           alles mit 3 s Fade-out stoppen
    x             alles sofort stoppen
    a             laufende Sounds anzeigen
    q             beenden
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vibedtzt.engine import AudioEngine  # noqa: E402


def main() -> None:
    files = sys.argv[1:]
    if not files:
        print(__doc__)
        return
    eng = AudioEngine()
    t0 = time.perf_counter()
    keys = []
    for i, f in enumerate(files, 1):
        s = eng.load(str(i), f)
        keys.append(str(i))
        print(f"{i}: {s.name} ({s.duration:.1f} s)")
    print(f"Geladen in {time.perf_counter() - t0:.2f} s, RAM: {eng.memory_bytes() / 1e6:.1f} MB")
    eng.start()
    volume = 1.0
    while True:
        try:
            parts = input("> ").split()
        except (EOFError, KeyboardInterrupt):
            break
        if not parts:
            continue
        cmd, rest = parts[0], parts[1:]
        try:
            if cmd in keys:
                eng.play(cmd, volume=volume)
            elif cmd == "l":
                eng.play(rest[0], volume=volume, loop=True)
            elif cmd == "s":
                eng.play(rest[0], volume=volume, speed=float(rest[1]))
            elif cmd == "v":
                volume = float(rest[0])
            elif cmd == "f":
                eng.stop_all(fade_out=float(rest[0]))
            elif cmd == "x":
                eng.stop_all()
            elif cmd == "a":
                for v in eng.active():
                    print(f"  #{v.voice_id} {v.sample} {v.position:.1f}/{v.duration:.1f}s"
                          f" vol={v.volume} speed={v.speed} loop={v.loop}")
            elif cmd == "q":
                break
            else:
                print("Unbekannter Befehl")
        except (IndexError, KeyError, ValueError) as e:
            print("Fehler:", e)
    eng.stop_stream()


if __name__ == "__main__":
    main()
