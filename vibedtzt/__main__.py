"""Startpunkt: python -m vibedtzt [--host 0.0.0.0] [--port 8000] [--data data]

Erster Start:
    python -m vibedtzt --set-password        # Passwort fürs Team festlegen
    python -m vibedtzt                       # Server starten, dann http://<rechner>:8000
                                        # oder https://<rechner>:8443 (für MIDI am Handy)
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import os
import sys


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m vibedtzt", description="vibedTZT")
    ap.add_argument("--host", default="0.0.0.0", help="Netzwerkadresse (Standard: alle)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--data", default=os.environ.get("RAP_DATA", "data"), help="Datenverzeichnis")
    ap.add_argument("--audio", choices=["sounddevice", "null"], default="sounddevice",
                    help="'null' = ohne Audiogerät (Test)")
    ap.add_argument("--device", default=None, help="Audiogerät (Nummer oder Name)")
    ap.add_argument("--blocksize", type=int, default=256)
    ap.add_argument("--samplerate", type=int, default=48000)
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--set-password", action="store_true")
    ap.add_argument("--no-qr", action="store_true", help="kein QR-/Statusfenster beim Start")
    ap.add_argument("--no-midi", action="store_true", help="MIDI-Eingänge nicht verwenden")
    ap.add_argument("--midi-port", default=None, help="nur MIDI-Eingänge, deren Name dies enthält")
    ap.add_argument("--no-video", action="store_true", help="keine Video-Ausgabe (mpv) starten")
    ap.add_argument("--video-preload", type=int, default=6, metavar="N",
                    help="höchstens N Video-Knöpfe vorgeladen bereithalten (0 = aus, Standard 6)")
    ap.add_argument("--secure-cookie", action="store_true", help="Cookie nur über HTTPS senden")
    ap.add_argument("--https-port", type=int, default=int(os.environ.get("RAP_HTTPS_PORT", 8443)),
                    help="zusätzlich HTTPS auf diesem Port (nötig für MIDI-Controller am Handy/Tablet; 0 = aus, Standard 8443)")
    ap.add_argument("--cert", default=os.environ.get("RAP_CERT"),
                    help="eigenes Zertifikat (PEM, z. B. Let's Encrypt fullchain.pem); sonst selbstsigniert")
    ap.add_argument("--key", default=os.environ.get("RAP_KEY"), help="Schlüssel zum eigenen Zertifikat (PEM)")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if args.list_devices:
        from .engine import list_devices
        print(list_devices())
        return

    from .storage import Storage

    storage = Storage(args.data)
    env_pw = os.environ.get("RAP_PASSWORD")
    if args.set_password:
        pw = env_pw or getpass.getpass("Neues Passwort: ")
        if not env_pw and pw != getpass.getpass("Wiederholen: "):
            sys.exit("Passwörter stimmen nicht überein.")
        storage.set_password(pw)
        print("Passwort gespeichert.")
        return
    if not storage.has_password():
        if env_pw:
            storage.set_password(env_pw)
        else:
            sys.exit("Noch kein Passwort gesetzt. Bitte zuerst: python -m vibedtzt --set-password")

    # Desktop-Linux (Mint, Ubuntu MATE): Audio läuft dort über PipeWire bzw.
    # PulseAudio. Ohne Vorgabe wählen diese große Puffer (spürbare Verzögerung).
    # Wir fordern daher kleine Puffer passend zur Blockgröße an.
    os.environ.setdefault("PIPEWIRE_LATENCY", f"{args.blocksize}/{args.samplerate}")
    os.environ.setdefault("PULSE_LATENCY_MSEC", str(max(5, round(args.blocksize / args.samplerate * 2000))))

    import uvicorn

    from .engine import AudioEngine
    from .server import create_app

    device = int(args.device) if args.device and args.device.isdigit() else args.device
    engine = AudioEngine(samplerate=args.samplerate, blocksize=args.blocksize, device=device)
    app = create_app(args.data, args.audio, engine, args.secure_cookie,
                     midi=not args.no_midi, midi_port=args.midi_port,
                     video=False if args.no_video else args.video_preload)
    servers = [uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="info"))]
    https_port = 0
    if args.https_port:
        try:
            if args.cert:
                cert, key = args.cert, args.key or args.cert
            else:
                from .tls import ensure_self_signed
                cert, key = ensure_self_signed(args.data)
            # Lifespan (Audio, MIDI, Video) läuft nur einmal, im HTTP-Server
            servers.append(uvicorn.Server(uvicorn.Config(
                app, host=args.host, port=args.https_port, log_level="info", lifespan="off",
                ssl_certfile=str(cert), ssl_keyfile=str(key))))
            https_port = args.https_port
        except Exception as e:  # noqa: BLE001 – ohne HTTPS weiterlaufen
            logging.getLogger("vibedtzt").warning("HTTPS nicht möglich (%s) – nur HTTP", e)
    app.state.server = servers[0]
    app.state.servers = servers
    if not args.no_qr:
        from . import qrwindow
        qrwindow.launch(args.host, args.port, app.state.local_token, https_port=https_port)
    asyncio.run(serve_all(servers))


async def serve_all(servers) -> None:
    """Startet HTTP (und ggf. HTTPS) im selben Prozess; endet einer, enden alle."""
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for s in servers:
        s.should_exit = True
    await asyncio.gather(*tasks, return_exceptions=True)

if __name__ == "__main__":
    main()
