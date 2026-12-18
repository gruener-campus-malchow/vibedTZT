import shutil
import time
import types

import pytest

from vibedtzt import live, video
from test_server import PW, data_dir  # noqa: F401  (Fixtures)
from test_video import clip, wait_for  # noqa: F401


def cfg(**kw):
    base = dict(live_opacity=0.8, live_mirror=False, live_mode="screen", live_size=0.33, live_corner="br",
                live_key="#00ff00", live_similarity=0.25)
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_source_url():
    assert live.source_url("/dev/video0") == "av://v4l2:/dev/video0"
    assert live.source_url(" srt://10.0.0.5:9000 ") == "srt://10.0.0.5:9000"
    assert live.source_url("test") == live.TEST_SOURCE
    for bad in ("", "kamera"):
        with pytest.raises(ValueError):
            live.source_url(bad)


def test_graphs():
    g = live.graph(cfg(), "vid1", "vid2")
    assert g.startswith("[vid2]format=yuva420p") and "blend=all_mode=screen:all_opacity=0.800" in g and g.endswith("[vo]")
    g = live.graph(cfg(live_mode="pip", live_corner="tl", live_mirror=True), "vid3", "vid4")
    assert g.startswith("[vid4]hflip,") and "[vid3]scale2ref" in g and "overlay=x='W*0.03'" in g
    g = live.graph(cfg(live_mode="key", live_key="#0000ff"))
    assert "chromakey=0x0000ff:0.250" in g
    assert all(live.graph(cfg(live_mode=m)).endswith("[vo]") for m in live.MODES)


def test_list_sources_has_test():
    assert live.list_sources()[-1]["value"] == "test"


needs_mpv = pytest.mark.skipif(not (shutil.which("mpv") and shutil.which("ffmpeg")), reason="mpv/ffmpeg fehlt")


@needs_mpv
def test_live_layer_via_server(data_dir, clip):  # noqa: F811
    from fastapi.testclient import TestClient
    from vibedtzt.server import create_app

    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    app = create_app(data_dir, audio_backend="null", video=vp)
    with TestClient(app) as c:
        c.post("/api/login", json={"password": PW})
        c.post("/api/pool", files=[("files", ("clip.mp4", clip.read_bytes(), "video/mp4"))])
        s = c.post("/api/sessions", json={"name": "Live"}).json()
        s["banks"][0]["buttons"] = [
            {"id": "cam", "kind": "live", "live_source": "test", "live_mode": "pip"},
            {"id": "v", "kind": "video", "file": "clip.mp4", "col": 1},
            {"id": "bad", "kind": "live", "live_source": "", "col": 2}]
        c.put(f"/api/sessions/{s['id']}", json=s)
        c.post(f"/api/sessions/{s['id']}/activate")
        assert c.get("/api/live-sources").json()["sources"][-1]["value"] == "test"
        assert c.post("/api/press/bad").status_code >= 400

        # Ohne Video: Live über schwarzer Grundfläche
        assert c.post("/api/press/cam").json()["result"] == "started"
        ok = wait_for(lambda: vp.live_deck is vp.main and vp.main.live_track)
        assert ok, (vp.live, vp.live_error, vp.main.black, vp.main.live_pending, vp.main.live_track, vp.live_deck)
        assert vp.main.black
        assert "scale2ref" in vp.main.mpv.command("get_property", "lavfi-complex")
        assert any(v.get("live") for v in app.state.player.state())

        # Video starten: Live wandert mit ins Video
        c.post("/api/press/v")
        assert wait_for(lambda: vp.live_deck is vp.main and vp.main.live_track and not vp.main.black)
        # Video zu Ende (1 s): wieder Schwarz mit Live
        assert wait_for(lambda: vp.current is None and vp.main.black and vp.main.live_track, 5)

        # Einstellung ändern, während Live läuft
        s["banks"][0]["buttons"][0]["live_mode"] = "screen"
        c.put(f"/api/sessions/{s['id']}", json=s)
        assert wait_for(lambda: "blend=all_mode=screen" in vp.main.mpv.command("get_property", "lavfi-complex"))

        # Nochmal drücken: aus
        assert c.post("/api/press/cam").json()["result"] == "stopped"
        assert vp.live is None and vp.main.live_track is None
        time.sleep(0.2)
        assert vp.main.mpv.command("get_property", "idle-active")


@needs_mpv
def test_live_follows_preloaded_deck(clip):  # noqa: F811
    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    vp.start()
    try:
        vp.set_preloads([("p", str(clip))])
        assert wait_for(lambda: vp.is_preloaded("p"))
        vp.live_on("cam", live.TEST_SOURCE, lambda b, l: live.graph(cfg(live_mode="over"), b, l))
        assert wait_for(lambda: vp.live_deck is vp.main and vp.main.live_track)
        vp.play(str(clip), "p", loop=True)
        deck = vp.decks["p"]
        assert vp.live_deck is deck and deck.live_track and vp.main.live_track is None
        assert vp.main.mpv.command("get_property", "idle-active")  # Kamera nur einmal geöffnet
        vp.stop(0, "p")
        assert deck.live_track is None
        assert wait_for(lambda: vp.live_deck is vp.main and vp.main.live_track)
        vp.live_off()
        assert vp.live is None and vp.live_deck is None
    finally:
        vp.shutdown()
