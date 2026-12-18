"""API nur für das Statusfenster auf dem Server (127.0.0.1, mit Token)."""
from __future__ import annotations

import asyncio
import os
import secrets
import signal
import logging

from fastapi import Depends, FastAPI, HTTPException, Request




from ..hub import VideoTargetBody

log = logging.getLogger("vibedtzt.server")


def register(app: FastAPI, c) -> None:
    """Registriert die Routen; ``c`` enthält die gemeinsamen Objekte aus create_app."""
    activity, engine, status, video_player = c.activity, c.engine, c.status, c.video_player
    # ------------------------------- Statusfenster auf dem Server (nur lokal)

    def require_local(request: Request) -> None:
        host = request.client.host if request.client else ""
        if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            raise HTTPException(403, "Nur lokal erreichbar")
        if not secrets.compare_digest(request.headers.get("X-RAP-Local", ""), app.state.local_token):
            raise HTTPException(403, "Ungültiges Token")

    @app.get("/api/local/status", dependencies=[Depends(require_local)])
    async def local_status():
        return status()

    @app.get("/api/local/eye", dependencies=[Depends(require_local)])
    async def local_eye():
        """Kleiner, häufig abgefragter Status für das „magische Auge“."""
        peak, app.state.peak_hold = app.state.peak_hold, 0.0
        return {
            "requests": activity.requests,
            "error_seq": activity.error_seq,
            "last_error": activity.errors[-1] if activity.errors else None,
            "playing": sum(1 for v in engine.active() if not v.fading)
            + (1 if video_player and video_player.current and not video_player.current["fading"] else 0),
            "peak": round(peak, 4),
        }

    @app.post("/api/local/video-target", dependencies=[Depends(require_local)])
    async def local_video_target(body: VideoTargetBody):
        """Das Statusfenster meldet seine Vorschaufläche für Videos (oder None beim Schließen)."""
        if video_player:
            rect = None
            if None not in (body.x, body.y, body.width, body.height) and body.width > 16 and body.height > 9:
                rect = (body.x, body.y, body.width, body.height)
            await asyncio.to_thread(video_player.set_preview, rect)
            return video_player.status()
        return {"available": False}

    @app.post("/api/local/shutdown", dependencies=[Depends(require_local)])
    async def local_shutdown():
        log.info("Beenden über das Statusfenster angefordert")
        engine.stop_all(0.05)
        servers = getattr(app.state, "servers", None) or ([app.state.server] if app.state.server else [])
        if servers:
            for srv in servers:
                srv.should_exit = True
        else:
            os.kill(os.getpid(), signal.SIGINT)
        return {"ok": True}

