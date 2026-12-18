"""API: Sessions anlegen, ändern, aktivieren, löschen."""
from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI, HTTPException

from ..models import Session



from ..hub import NewSessionBody

log = logging.getLogger("vibedtzt.server")


def register(app: FastAPI, c) -> None:
    """Registriert die Routen; ``c`` enthält die gemeinsamen Objekte aus create_app."""
    hub, player, prepare_media, protected, storage = c.hub, c.player, c.prepare_media, c.protected, c.storage
    # ------------------------------------------------------------- Sessions

    def get_or_404(session_id: str) -> Session:
        try:
            s = storage.get_session(session_id)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if s is None:
            raise HTTPException(404, "Session nicht gefunden")
        return s

    @app.get("/api/sessions", dependencies=protected)
    async def list_sessions():
        return {"sessions": storage.list_sessions(), "active": storage.config.get("active_session")}

    @app.post("/api/sessions", dependencies=protected)
    async def create_session(body: NewSessionBody):
        s = storage.save_session(Session(name=body.name))
        await hub.send_all({"type": "sessions_changed"})
        return s

    @app.get("/api/sessions/{session_id}", dependencies=protected)
    async def get_session(session_id: str):
        return get_or_404(session_id)

    @app.put("/api/sessions/{session_id}", dependencies=protected)
    async def save_session(session_id: str, session: Session):
        get_or_404(session_id)
        session.id = session_id
        storage.save_session(session)
        await asyncio.to_thread(player.session_updated, session)
        prepare_media(session)
        await hub.send_all({"type": "session_changed", "id": session_id})
        return session

    @app.delete("/api/sessions/{session_id}", dependencies=protected)
    async def delete_session(session_id: str):
        get_or_404(session_id)
        if player.session and player.session.id == session_id:
            await asyncio.to_thread(player.activate, None)
        storage.delete_session(session_id)
        await hub.send_all({"type": "sessions_changed"})
        return {"ok": True}

    @app.post("/api/sessions/{session_id}/activate", dependencies=protected)
    async def activate(session_id: str):
        s = get_or_404(session_id)
        await asyncio.to_thread(player.activate, s)
        prepare_media(s)
        await hub.send_all({"type": "active_changed", "id": session_id})
        return {"ok": True, "load_errors": player.load_errors}

    @app.get("/api/active", dependencies=protected)
    async def active():
        return {"session": player.session, "load_errors": player.load_errors, "voices": player.state()}

