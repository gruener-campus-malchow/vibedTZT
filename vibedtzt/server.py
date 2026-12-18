"""FastAPI-Server: REST-API, WebSocket-Live-Steuerung und Auslieferung der Weboberfläche."""
from __future__ import annotations

import asyncio
import secrets
import contextlib
import logging
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles

from . import auth, sysinfo
from .midi import MidiInput, describe as describe_midi
from .video import VideoPlayer
from .engine import AudioEngine
from .models import Session
from .media import MediaCache
from .player import Player
from .storage import Storage

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"
STATE_INTERVAL = 0.1  # Sekunden zwischen Live-Status-Updates

from .api import local as api_local, play as api_play, pool as api_pool, sessions as api_sessions, ws as api_ws
from .hub import Activity, Hub, LoginBody, _pretty_key


def create_app(
    data_dir: str | Path = "data",
    audio_backend: str = "sounddevice",
    engine: AudioEngine | None = None,
    secure_cookie: bool = False,
    midi: bool = False,
    midi_port: str | None = None,
    video: VideoPlayer | bool | int = False,
) -> FastAPI:
    storage = Storage(data_dir)
    engine = engine or AudioEngine()
    if video is True:
        video = VideoPlayer()
    elif isinstance(video, int) and not isinstance(video, bool):
        video = VideoPlayer(preload_limit=video)
    video_player: VideoPlayer | None = video or None
    player = Player(engine, storage, video_player)
    hub = Hub()
    media = MediaCache(storage.root / "cache" / "thumbs")

    def prepare_media(session: Session | None) -> None:
        """Vorschaubilder und Spieldauer für alle Knöpfe im Hintergrund anlegen."""
        if not session:
            return
        files = []
        for b in session.buttons():
            if b.file:
                try:
                    path = storage.pool_path(b.file)
                except ValueError:
                    continue
                files.append(path)
                if b.kind == "video" and b.start > 0:
                    files.append((path, b.start))
        media.prepare(files)

    activity = Activity()

    async def state_loop():
        xruns, known_errors, last_clip = engine.xruns, set(), 0.0
        tick = 0
        while True:
            await asyncio.sleep(STATE_INTERVAL)
            tick += 1
            if tick % 10 == 1:
                await asyncio.to_thread(sample_system)
            peak, clipped = engine.mixer.take_levels()
            app.state.last_level = {"peak": [round(p, 4) for p in peak], "clip": clipped}
            app.state.peak_hold = max(app.state.peak_hold, *peak) if peak else app.state.peak_hold
            now = time.time()
            if clipped and now - last_clip > 2:
                last_clip = now
                activity.error("Pegel", "Übersteuerung (CLIP)")
            if engine.xruns > xruns:
                activity.error("Audio", f"{engine.xruns - xruns} Aussetzer (Buffer-Underrun)")
                xruns = engine.xruns
            errs = player.load_errors
            for name in set(errs) - known_errors:
                activity.error("Laden", errs[name])
            known_errors = set(errs)
            if hub.clients:
                await hub.send_all({"type": "state", "voices": player.state(), "level": app.state.last_level,
                                    "sys": gauge_values(app.state.system or {}),
                                    "ready": video_player.status()["preloaded"] if video_player else [],
                                    "pingpong": sorted(player.pp_ready), "mutes": player.mutes(),
                                    "layers": player.layers(), "health": health()})

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.loop = asyncio.get_running_loop()
        engine.start(audio_backend)
        if midi:
            midi_in.start()
        if video_player:
            await asyncio.to_thread(video_player.start)
        active = storage.config.get("active_session")
        if active and (s := storage.get_session(active)):
            await asyncio.to_thread(player.activate, s)
            prepare_media(s)
        task = asyncio.create_task(state_loop())
        yield
        task.cancel()
        midi_in.stop()
        if video_player:
            await asyncio.to_thread(video_player.shutdown)
        engine.stop_stream()

    # ------------------------------------------------------------------ MIDI

    def on_midi(key: str, port: str) -> None:
        """Wird im MIDI-Thread aufgerufen: Knöpfe auslösen und Browser informieren."""
        activity.requests += 1
        buttons, stop_all = player.midi_targets(key)
        if stop_all:
            player.stop_all(0.0)
        for bid in buttons:
            try:
                player.press(bid)
            except (LookupError, ValueError) as e:
                activity.error(f"MIDI {describe_midi(key)}", str(e))
        loop = getattr(app.state, "loop", None)
        if loop is not None:
            msg = {"type": "midi", "key": key, "text": describe_midi(key), "port": port,
                   "buttons": buttons, "stop_all": stop_all}
            loop.call_soon_threadsafe(lambda: asyncio.ensure_future(hub.send_all(msg)))

    midi_in = MidiInput(on_midi, midi_port)

    app = FastAPI(title="vibedTZT", lifespan=lifespan)
    app.state.midi = midi_in

    @app.middleware("http")
    async def no_stale_ui(request: Request, call_next):
        # Browser sollen Oberfläche und API-Antworten immer neu prüfen, damit nach
        # einem Update nicht alte JavaScript-Dateien aus dem Cache laufen.
        path = request.url.path
        local = path.startswith("/api/local/")
        if not local:
            activity.requests += 1
        try:
            response = await call_next(request)
        except Exception as e:
            activity.error("Server", f"{request.method} {path}: {e}")
            raise
        if not local:
            if path.startswith("/api/") and request.client:
                hub.touch_addr(request.client.host, f"{request.method} {path}")
            expected = path.startswith("/api/host-volume") and response.status_code == 503  # kein Mixer: kein Fehler
            if not expected and (response.status_code >= 500
                                 or response.status_code in (400, 403, 404, 409, 413, 422) and path.startswith("/api/")):
                activity.error("HTTP", f"{response.status_code} bei {request.method} {path}")
        response.headers.setdefault("Cache-Control", "no-cache")
        return response
    app.state.storage = storage
    app.state.player = player
    app.state.hub = hub
    app.state.local_token = secrets.token_hex(16)  # für das Statusfenster auf dem Server
    app.state.server = None  # wird von __main__ gesetzt (uvicorn.Server)
    app.state.last_level = {"peak": [0.0] * engine.channels, "clip": 0}
    app.state.peak_hold = 0.0  # höchster Pegel seit der letzten Abfrage des Statusfensters
    app.state.activity = activity
    app.state.started = time.time()
    app.state.system = None
    cpu_meter = sysinfo.CpuMeter()

    # ---------------------------------------------------------------- Login

    def pw_hash() -> str:
        return storage.config.get("password", {}).get("hash", "")

    def logged_in(token: str | None) -> bool:
        return storage.has_password() and auth.check_token(storage.config["secret"], pw_hash(), token)

    def require_login(request: Request) -> None:
        if not logged_in(request.cookies.get(auth.COOKIE)):
            raise HTTPException(401, "Nicht angemeldet")

    @app.post("/api/login")
    async def login(body: LoginBody, response: Response):
        if not storage.has_password():
            raise HTTPException(503, "Noch kein Passwort gesetzt (python -m vibedtzt --set-password)")
        if not storage.check_password(body.password):
            await asyncio.sleep(1.0)  # bremst Rateversuche
            raise HTTPException(401, "Falsches Passwort")
        response.set_cookie(
            auth.COOKIE, auth.make_token(storage.config["secret"], pw_hash()),
            max_age=auth.LIFETIME, httponly=True, samesite="strict", secure=secure_cookie,
        )
        return {"ok": True}

    @app.post("/api/logout")
    async def logout(response: Response):
        response.delete_cookie(auth.COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    async def me(request: Request):
        return {"logged_in": logged_in(request.cookies.get(auth.COOKIE)),
                "password_set": storage.has_password()}

    protected = [Depends(require_login)]

    def status() -> dict:
        voices = player.state()
        playing = {v["button"] for v in voices}
        s = player.session
        banks = []
        if s:
            for bk in s.banks:
                ids = {b.id for b in bk.buttons}
                banks.append({
                    "name": bk.name,
                    "buttons": len(bk.buttons),
                    "viewers": sum(1 for c in hub.info.values() if c.bank == bk.id),
                    "playing": len(ids & playing),
                })
        return {
            "cache_bytes": engine.memory_bytes(),
            "cached_files": sorted(_pretty_key(k) for k in engine.samples),
            "load_errors": player.load_errors,
            "clients": len(hub.clients),
            "sessions": [{"name": x["name"], "active": bool(s and x["id"] == s.id)} for x in storage.list_sessions()],
            "active_session": s.name if s else None,
            "banks": banks,
            "voices": len(voices),
            "level": app.state.last_level,
            "client_list": client_list(),
            "midi": midi_in.status(),
            "video": video_player.status() if video_player else {"available": False, "target": "aus"},
            "xruns": engine.xruns,
            "output_latency": engine.output_latency,
            "uptime": time.time() - app.state.started,
            "requests": activity.requests,
            "errors": list(activity.errors)[-10:],
            "system": app.state.system or sample_system(),
        }

    def sample_system() -> dict:
        """CPU, RAM, Temperatur und Mixer-Last; einmal pro Sekunde im state_loop gemessen."""
        sy = {
            **cpu_meter.sample(),
            **sysinfo.memory(),
            "temperature": sysinfo.temperature(),
            "load": sysinfo.load_average(),
            "dsp_load": round(engine.dsp_load * 100, 1),
            "dsp_peak": round(engine.take_dsp_peak() * 100, 1),
        }
        app.state.system = sy
        return sy

    def health() -> dict:
        """Kurzwerte für die Status-LEDs im Browser (Modus „Reduziert“)."""
        errs = list(activity.errors)
        return {
            "xruns": engine.xruns,
            "video": None if not video_player else bool(video_player.status().get("available")),
            "error_seq": activity.error_seq,
            "error_t": errs[-1]["t"] if errs else 0,
            "error": f'{errs[-1]["source"]}: {errs[-1]["message"]}' if errs else "",
            "midi_ports": len(midi_in.status().get("ports") or []),
        }

    def gauge_values(sy: dict) -> dict:
        """Kurzform für die kleinen Augen im Browser."""
        total, avail = sy.get("mem_total"), sy.get("mem_available")
        return {
            "dsp": sy.get("dsp_peak"),
            "cpu": sy.get("cpu_total"),
            "ram": round(100 * (1 - avail / total), 1) if total and avail is not None else None,
            "temp": sy.get("temperature"),
        }

    def client_list() -> list[dict]:
        names: dict[str, str] = {x["id"]: x["name"] for x in storage.list_sessions()}
        bank_names: dict[str, str] = {}
        s = player.session
        if s:
            bank_names = {bk.id: bk.name for bk in s.banks}
        out = []
        for c in sorted(hub.info.values(), key=lambda c: c.connected):
            out.append({
                "addr": c.addr,
                "agent": c.agent,
                "session": names.get(c.session, "") if c.session else "",
                "bank": bank_names.get(c.bank, "") if c.bank else "",
                "last": c.last,
                "last_what": c.last_what,
                "seen": c.seen,
                "connected": c.connected,
                **c.net(),
            })
        return out

    # ------------------------------------------------------- API-Routen
    ctx = SimpleNamespace(**locals())
    for module in (api_pool, api_sessions, api_play, api_ws, api_local):
        module.register(app, ctx)

    # ------------------------------------------------------- Weboberfläche

    if WEB_DIR.is_dir():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")

    return app
