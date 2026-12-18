"""API: Medien-Pool (Hochladen, Liste, Löschen, Vorschaubilder)."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..storage import safe_relpath



from ..hub import MAX_UPLOAD

log = logging.getLogger("vibedtzt.server")


def register(app: FastAPI, c) -> None:
    """Registriert die Routen; ``c`` enthält die gemeinsamen Objekte aus create_app."""
    hub, media, player, protected, storage = c.hub, c.media, c.player, c.protected, c.storage
    # ----------------------------------------------------------------- Pool

    @app.get("/api/pool", dependencies=protected)
    async def list_pool():
        return storage.list_pool()

    @app.post("/api/pool", dependencies=protected)
    async def upload(files: list[UploadFile], paths: list[str] | None = Form(None)):
        """Lädt Dateien hoch. `paths` (optional, gleiche Reihenfolge wie `files`)
        enthält relative Pfade wie "Akt 1/donner.wav"; so bleibt die
        Ordnerstruktur eines hochgeladenen Ordners erhalten. Dateien, die keine
        Audiodateien sind (z. B. Textdateien im Ordner), werden übersprungen."""
        if paths is not None and len(paths) != len(files):
            raise HTTPException(400, "Anzahl von paths und files stimmt nicht überein")
        saved, skipped = [], []
        for i, f in enumerate(files):
            rel = paths[i] if paths else (f.filename or "")
            try:
                safe_relpath(rel)
            except ValueError as e:
                skipped.append({"name": rel, "reason": str(e)})
                continue
            data = await f.read(MAX_UPLOAD + 1)
            if len(data) > MAX_UPLOAD:
                skipped.append({"name": rel, "reason": "Datei zu groß"})
                continue
            name = storage.save_pool_file(rel, data)
            await asyncio.to_thread(player.pool_file_changed, name)
            saved.append(name)
        if not saved and skipped:
            raise HTTPException(400, "; ".join(f"{s['name']}: {s['reason']}" for s in skipped))
        if saved:
            await hub.send_all({"type": "pool_changed"})
        return {"saved": saved, "skipped": skipped}

    @app.get("/api/pool/{name:path}", dependencies=protected)
    async def download(name: str):
        try:
            path = storage.pool_path(name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not path.is_file():
            raise HTTPException(404, "Datei nicht gefunden")
        return FileResponse(path)

    def pool_file_or_404(name: str) -> Path:
        try:
            path = storage.pool_path(name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not path.is_file():
            raise HTTPException(404, "Datei nicht gefunden")
        return path

    @app.get("/api/media-info/{name:path}", dependencies=protected)
    async def media_info(name: str):
        """Spieldauer und Vorschaubild einer Pool-Datei (legt beides bei Bedarf an)."""
        info = await asyncio.to_thread(media.info, pool_file_or_404(name))
        return {"duration": info.get("duration"), "thumb": bool(info.get("thumb")), "kind": info.get("kind")}

    @app.get("/api/thumb/{name:path}", dependencies=protected)
    async def thumb(name: str, t: float = 0.0):
        path = await asyncio.to_thread(media.thumb_path, pool_file_or_404(name), max(0.0, min(t, 86400.0)))
        if not path or not path.is_file():
            raise HTTPException(404, "Kein Vorschaubild")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    @app.delete("/api/pool/{name:path}", dependencies=protected)
    async def delete_pool(name: str, force: bool = False):
        try:
            storage.pool_path(name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        used = storage.sessions_using(name)
        if used and not force:
            raise HTTPException(409, f"Wird verwendet in: {', '.join(used)}")
        storage.delete_pool_file(name)
        await asyncio.to_thread(player.pool_file_changed, name)
        await hub.send_all({"type": "pool_changed"})
        return {"ok": True}

    @app.delete("/api/pool-folder/{name:path}", dependencies=protected)
    async def delete_pool_folder(name: str, force: bool = False):
        try:
            files = storage.files_in_folder(name)
            used = storage.sessions_using(*files)
            if used and not force:
                raise HTTPException(409, f"Dateien aus dem Ordner werden verwendet in: {', '.join(used)}")
            deleted = storage.delete_pool_folder(name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except FileNotFoundError:
            raise HTTPException(404, "Ordner nicht gefunden")
        for f in deleted:
            await asyncio.to_thread(player.pool_file_changed, f)
        await hub.send_all({"type": "pool_changed"})
        return {"ok": True, "deleted": len(deleted)}

