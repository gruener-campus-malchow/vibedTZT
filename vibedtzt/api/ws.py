"""WebSocket: Live-Steuerung und Live-Status der Browser."""
from __future__ import annotations

import asyncio
import json
import logging
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from .. import auth



from ..hub import MIDI_KEY_RE, ClientInfo, short_agent

log = logging.getLogger("vibedtzt.server")


def register(app: FastAPI, c) -> None:
    """Registriert die Routen; ``c`` enthält die gemeinsamen Objekte aus create_app."""
    activity, hub, logged_in, midi_in, on_midi, player, protected, video_player = c.activity, c.hub, c.logged_in, c.midi_in, c.on_midi, c.player, c.protected, c.video_player
    # ------------------------------------------------------------ WebSocket

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        if not logged_in(ws.cookies.get(auth.COOKIE)):
            await ws.close(code=4401)
            return
        await ws.accept()
        hub.clients.add(ws)
        info = hub.info[ws] = ClientInfo(addr=ws.client.host if ws.client else "?",
                                         agent=short_agent(ws.headers.get("user-agent", "")))
        await ws.send_text(json.dumps({"type": "state", "voices": player.state(), "mutes": player.mutes(),
                                       "layers": player.layers()}))
        try:
            while True:
                try:
                    msg = json.loads(await ws.receive_text())
                except json.JSONDecodeError:
                    continue
                kind = msg.get("type")
                activity.requests += 1
                info.seen = time.time()
                info.messages += 1
                if kind != "ping":
                    info.last, info.last_what = info.seen, str(kind)
                try:
                    if kind == "press":
                        result = player.press(str(msg["button"]), layer=msg.get("layer"))
                        await ws.send_text(json.dumps({"type": "pressed", "button": msg["button"], "result": result}))
                    elif kind == "stop":
                        player.stop(str(msg["button"]), msg.get("fade_out"))
                    elif kind == "stop_all":
                        player.stop_all(float(msg.get("fade_out", 0.0)))
                    elif kind == "layer":
                        if player.locked and ("mode" in msg or "opacity" in msg):
                            raise ValueError("Gesperrt")
                        player.set_layer(msg.get("target"), msg.get("mode"), msg.get("opacity"))
                    elif kind == "lock":
                        player.set_locked(bool(msg.get("locked", True)))
                    elif kind == "mute" and not player.locked:
                        player.set_mute(str(msg["button"]), bool(msg.get("muted", True)))
                    elif kind == "mute_bank" and not player.locked:
                        player.set_bank_mute(str(msg["bank"]), bool(msg.get("muted", True)))
                    elif kind == "midi":
                        # MIDI-Controller am Browser (Web MIDI): wie ein Controller am Server behandeln
                        key = str(msg.get("key", ""))
                        if not MIDI_KEY_RE.fullmatch(key):
                            raise ValueError(f"Ungültiges MIDI-Ereignis: {key!r}")
                        on_midi(key, f'{str(msg.get("port", "Browser"))[:60]} @ {info.addr}')
                    elif kind == "view":
                        info.bank = str(msg.get("bank", ""))
                        info.session = str(msg.get("session", info.session))
                    elif kind == "ping":
                        if isinstance(msg.get("rtt"), (int, float)):
                            info.rtts.append(min(float(msg["rtt"]), 60000.0))
                        info.lost = int(msg.get("lost") or 0)
                        info.reconnects = int(msg.get("reconnects") or 0)
                        await ws.send_text(json.dumps({"type": "pong", "t": msg.get("t")}))
                except (LookupError, KeyError, ValueError, TypeError) as e:
                    activity.error(f"Knopf ({info.addr})" if kind == "press" else f"WebSocket {kind}", str(e))
                    await ws.send_text(json.dumps({"type": "error", "message": str(e)}))
        except WebSocketDisconnect:
            pass
        finally:
            hub.discard(ws)

    @app.get("/api/midi", dependencies=protected)
    async def midi_status():
        return midi_in.status()

    @app.get("/api/live-sources", dependencies=protected)
    async def live_sources():
        """Kameras/Capture-Karten am Server und Mischarten für die Live-Ebene."""
        from .. import live as livemod
        return {"sources": await asyncio.to_thread(livemod.list_sources), "modes": livemod.MODES,
                "available": bool(video_player and video_player.available),
                "error": video_player.live_error if video_player else None}

