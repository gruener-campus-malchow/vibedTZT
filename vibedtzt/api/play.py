"""API: Abspielen, Stoppen, Ebenen, Sperre, Stumm und Lautstärke der Soundkarte."""
from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI, HTTPException

from .. import hostvolume



from ..hub import CompositionBody, HostVolumeBody, LayerBody, LockBody, MuteBody, StopAllBody

log = logging.getLogger("vibedtzt.server")


def register(app: FastAPI, c) -> None:
    """Registriert die Routen; ``c`` enthält die gemeinsamen Objekte aus create_app."""
    activity, hub, player, protected = c.activity, c.hub, c.player, c.protected
    # ------------------------------------------------------------ Abspielen
    # Auch per REST verfügbar (z. B. für Skripte oder externe Controller).

    def run_cmd(fn, *args):
        try:
            return fn(*args)
        except LookupError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/press/{button_id}", dependencies=protected)
    async def press(button_id: str):
        return {"result": run_cmd(player.press, button_id)}

    @app.post("/api/stop/{button_id}", dependencies=protected)
    async def stop(button_id: str):
        run_cmd(player.stop, button_id)
        return {"ok": True}

    @app.post("/api/mute/{button_id}", dependencies=protected)
    async def mute_button(button_id: str, body: MuteBody):
        try:
            player.set_mute(button_id, body.muted)
        except LookupError as e:
            raise HTTPException(404, str(e))
        return player.mutes()

    @app.post("/api/layer", dependencies=protected)
    async def layer(body: LayerBody):
        """Ziel-Ebene für Video-Knöpfe (A/B), Mischmodus und Deckkraft von Ebene B."""
        try:
            await asyncio.to_thread(player.set_layer, body.target, body.mode, body.opacity)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return player.layers()

    @app.post("/api/composition", dependencies=protected)
    async def composition(body: CompositionBody):
        """Aktuelle Mischung A+B als Video in den Pool rechnen (im Hintergrund)."""
        loop = asyncio.get_running_loop()

        def done(name: str, err: str | None) -> None:
            if err:
                activity.error("Komposition", f"{name}: {err}")
            if loop.is_closed():
                return
            asyncio.run_coroutine_threadsafe(hub.send_all({"type": "composition", "name": name, "error": err}), loop)
            if not err:
                asyncio.run_coroutine_threadsafe(hub.send_all({"type": "pool_changed"}), loop)

        try:
            name = player.compose(body.bank, on_done=done)
        except (LookupError, ValueError) as e:
            raise HTTPException(409, str(e))
        return {"name": name}

    @app.post("/api/lock", dependencies=protected)
    async def lock(body: LockBody):
        """Schloss: sperrt die Schnell-Schalter auf den Knöpfen in allen Browsern."""
        player.set_locked(body.locked)
        return player.mutes()

    @app.post("/api/mute-bank/{bank_id}", dependencies=protected)
    async def mute_bank(bank_id: str, body: MuteBody):
        try:
            player.set_bank_mute(bank_id, body.muted)
        except LookupError as e:
            raise HTTPException(404, str(e))
        return player.mutes()

    @app.post("/api/stop_all", dependencies=protected)
    async def stop_all(body: StopAllBody | None = None):
        player.stop_all(body.fade_out if body else 0.0)
        return {"ok": True}

    # ------------------------------------------- Lautstärke der Soundkarte

    @app.get("/api/host-volume", dependencies=protected)
    async def get_host_volume():
        try:
            return await asyncio.to_thread(hostvolume.get_volume)
        except hostvolume.HostVolumeError as e:
            raise HTTPException(503, str(e))

    @app.post("/api/host-volume", dependencies=protected)
    async def set_host_volume(body: HostVolumeBody):
        vol = None if body.volume is None else max(0, min(150, body.volume))
        try:
            result = await asyncio.to_thread(hostvolume.set_volume, vol, body.muted)
        except hostvolume.HostVolumeError as e:
            raise HTTPException(503, str(e))
        await hub.send_all({"type": "host_volume", **result})
        return result

