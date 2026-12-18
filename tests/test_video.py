import shutil
import subprocess
import time

import pytest

from vibedtzt import video
from test_server import PW, data_dir, wav_bytes  # noqa: F401  (Fixtures)

MONITORS = """Monitors: 2
 0: +*eDP-1 1920/344x1080/194+0+0  eDP-1
 1: +HDMI-1 1280/521x720/293+1920+0  HDMI-1
"""


def test_parse_monitors_and_external():
    mons = video.parse_monitors(MONITORS)
    assert [(m.name, m.width, m.height, m.x, m.primary) for m in mons] == [
        ("eDP-1", 1920, 1080, 0, True), ("HDMI-1", 1280, 720, 1920, False)]
    assert video.external_monitor(mons).name == "HDMI-1"
    assert video.external_monitor(mons[:1]) is None


needs_mpv = pytest.mark.skipif(not (shutil.which("mpv") and shutil.which("ffmpeg")), reason="mpv/ffmpeg fehlt")


@pytest.fixture
def clip(tmp_path_factory):
    out = tmp_path_factory.mktemp("vid") / "clip.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=25",
                    "-t", "1", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


@pytest.fixture
def vp():
    p = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    p.start()
    yield p
    p.shutdown()


@needs_mpv
def test_play_stop_and_end(vp, clip):
    assert vp.status()["running"]
    vp.play(str(clip), "b1", volume=0.5)
    time.sleep(0.4)
    assert vp.is_playing("b1") and vp.state()[0]["button"] == "b1"
    assert vp.mpv.command("get_property", "volume") == 50
    vp.stop(0, "b1")
    assert vp.state() == []
    vp.play(str(clip), "b1")
    time.sleep(1.8)  # Clip ist 1 s lang
    assert vp.state() == []


@needs_mpv
def test_loop_and_fade_out(vp, clip):
    vp.play(str(clip), "b2", loop=True, fade_in=0.2)
    time.sleep(1.5)
    assert vp.is_playing("b2")  # läuft in Schleife weiter
    assert vp.mpv.command("get_property", "brightness") == 0
    vp.stop(0.3, "b2")
    assert vp.state()[0]["fading"]
    time.sleep(0.6)
    assert vp.state() == []


@needs_mpv
def test_pause_and_restart(vp, clip):
    vp.play(str(clip), "b3", loop=True)
    time.sleep(0.6)
    vp.pause("b3", True)
    assert vp.is_paused("b3") and vp.state()[0]["paused"]
    assert vp.mpv.command("get_property", "pause") is True
    t = vp.position
    time.sleep(0.3)
    assert vp.position == t
    vp.pause("b3", False)
    assert vp.mpv.command("get_property", "pause") is False
    time.sleep(0.4)
    vp.restart("b3")
    time.sleep(0.15)
    assert vp.position < 0.3 and not vp.is_paused("b3")
    vp.stop(0, "b3")


@needs_mpv
def test_video_button_via_server(data_dir, clip):  # noqa: F811
    from fastapi.testclient import TestClient
    from vibedtzt.server import create_app

    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    app = create_app(data_dir, audio_backend="null", video=vp)
    with TestClient(app) as c:
        c.post("/api/login", json={"password": PW})
        c.post("/api/pool", files=[("files", ("donner.wav", wav_bytes(), "audio/wav")),
                                   ("files", ("clip.mp4", clip.read_bytes(), "video/mp4"))])
        pool = {f["name"]: f["kind"] for f in c.get("/api/pool").json()}
        assert pool == {"donner.wav": "audio", "clip.mp4": "video"}
        s = c.post("/api/sessions", json={"name": "Film"}).json()
        s["banks"][0]["buttons"] = [
            {"id": "a", "file": "donner.wav", "loop": True},
            {"id": "v", "kind": "video", "file": "clip.mp4", "loop": True, "overlay": False, "col": 1,
             "preload": True}]
        c.put(f"/api/sessions/{s['id']}", json=s)
        c.post(f"/api/sessions/{s['id']}/activate")
        assert list(app.state.player.engine.samples) == ["donner.wav"]  # Videos nicht im RAM-Cache
        assert wait_for(lambda: vp.is_preloaded("v"))  # „Video vorladen“ eingeschaltet
        assert c.post("/api/press/a").json()["result"] == "started"
        assert c.post("/api/press/v").json()["result"] == "started"
        assert vp.current["preloaded"]
        time.sleep(0.3)
        voices = {v["button"]: v for v in app.state.player.state()}
        assert voices["v"]["video"] and "a" not in voices  # „Andere stoppen“ beendet Audio
        assert c.post("/api/press/v").json()["result"] == "stopped"
        st = c.get("/api/local/status", headers={"X-RAP-Local": app.state.local_token}).json()
        assert st["video"]["running"] and st["video"]["target"] == "Testfenster"
        assert st["video"]["preloaded"] == ["v"]
        s["banks"][0]["buttons"][1]["preload"] = False
        c.put(f"/api/sessions/{s['id']}", json=s)
        assert wait_for(lambda: not vp.decks)


def test_external_monitor_without_primary():
    # XWayland (GNOME/KDE unter Wayland) markiert keinen Hauptbildschirm
    mons = video.parse_monitors("""Monitors: 2
 0: +HDMI-A-1 1280/521x720/293+0+0  HDMI-A-1
 1: +eDP-1 1920/344x1080/194+1280+0  eDP-1
""")
    assert not any(m.primary for m in mons)
    assert video.external_monitor(mons).name == "HDMI-A-1"
    mons = video.parse_monitors("""Monitors: 2
 0: +Meta-0 1366/361x768/203+0+0  Meta-0
 1: +Meta-1 1280/339x720/190+1366+0  Meta-1
""")
    assert video.external_monitor(mons).name == "Meta-1"


def test_mpv_env_uses_xwayland(monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":0")
    assert video.session_type() == "wayland"
    assert "WAYLAND_DISPLAY" not in video.mpv_env()
    monkeypatch.delenv("DISPLAY")
    assert video.mpv_env()["WAYLAND_DISPLAY"] == "wayland-0"  # ohne XWayland bleibt nur Wayland


def wait_for(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@needs_mpv
def test_preloaded_deck(vp, clip):
    vp.set_preloads([("p1", str(clip))])
    assert wait_for(lambda: vp.is_preloaded("p1"))
    deck = vp.decks["p1"]
    assert vp.shown is vp.main and vp.main.ontop and not deck.ontop
    assert deck.mpv.command("get_property", "pause") is True

    vp.play(str(clip), "p1", volume=0.8)
    assert vp.current["preloaded"] and vp.shown is deck and deck.ontop and not vp.main.ontop
    assert deck.mpv.command("get_property", "pause") is False
    assert deck.mpv.command("get_property", "volume") == 80
    time.sleep(0.3)
    assert vp.is_playing("p1") and vp.state()[0]["position"] > 0

    vp.stop(0, "p1")  # zurück auf Anfang, schwarz, Hauptdeck oben
    assert vp.shown is vp.main and vp.main.ontop and not deck.ontop
    assert deck.mpv.command("get_property", "pause") is True
    assert deck.mpv.command("get_property", "brightness") == -100
    assert wait_for(lambda: deck.mpv.command("get_property", "time-pos") < 0.1, 2)

    # Ein anderes Video über das Hauptdeck, danach wieder das vorgeladene bis zum Ende
    vp.play(str(clip), "other")
    assert not vp.current["preloaded"] and vp.shown is vp.main
    vp.play(str(clip), "p1")
    assert vp.shown is deck and vp.main.mpv.command("get_property", "idle-active")
    assert wait_for(lambda: vp.current is None, 3)  # Clip 1 s, Ende ohne Standbild
    assert vp.shown is vp.main and vp.is_preloaded("p1")

    # Mit Standbild bleibt das Deck oben, bis das nächste Video kommt
    vp.play(str(clip), "p1", hold=True)
    assert wait_for(lambda: vp.current is None, 3)
    assert vp.shown is deck
    vp.play(str(clip), "other")
    assert vp.shown is vp.main and not deck.ontop

    # Nicht mehr gewünscht: Deck wird geschlossen
    vp.set_preloads([])
    assert wait_for(lambda: not vp.decks)
    assert not deck.alive()


@needs_mpv
def test_preload_limit_and_off(clip):
    p = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window", preload_limit=1)
    p.start()
    try:
        p.set_preloads([("a", str(clip)), ("b", str(clip))])
        assert wait_for(lambda: p.is_preloaded("a"))
        time.sleep(0.3)
        assert list(p.decks) == ["a"] and p.status()["preload_wanted"] == 1
        p.play(str(clip), "b")  # nicht vorgeladen: Hauptdeck
        assert not p.current["preloaded"]
    finally:
        p.shutdown()
    off = video.VideoPlayer(force_target="window", preload_limit=0)
    off.set_preloads([("a", str(clip))])
    assert off.wanted == [] and off.status()["preload_limit"] == 0


needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg fehlt")


@needs_ffmpeg
def test_make_pingpong(tmp_path):
    from vibedtzt.pingpong import make_pingpong
    src = tmp_path / "ts.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=3",
                    "-f", "lavfi", "-i", "sine=d=3", "-pix_fmt", "yuv420p", "-shortest", str(src)], check=True)
    dst = tmp_path / "pp.mkv"
    make_pingpong(src, dst, segment=1.0)

    def probe(*a):
        return subprocess.run(["ffprobe", "-v", "error", *a, "-of", "csv=p=0", str(dst)],
                              capture_output=True, text=True).stdout.split()
    frames = probe("-count_frames", "-select_streams", "v", "-show_entries", "stream=nb_read_frames")
    assert frames == ["150"]  # 75 vorwärts + 75 rückwärts, keine Lücken
    pts = [float(x.strip(",")) for x in probe("-select_streams", "v", "-show_entries", "frame=pts_time")]
    assert max(b - a for a, b in zip(pts, pts[1:])) < 0.05
    assert probe("-select_streams", "a", "-show_entries", "stream=codec_name") == ["aac"]

    def frame(t):
        out = tmp_path / f"f{t}.png"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", str(t), "-i", str(dst), "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "gray", str(out)], check=True)
        return out.read_bytes()
    a, b, c = frame(0.8), frame(6 - 0.8 - 0.04), frame(2.0)
    diff = lambda x, y: sum(abs(p - q) for p, q in zip(x, y)) / len(x)  # noqa: E731
    assert diff(a, b) < 3 < diff(a, c)  # Spiegelbild in der Zeit


@needs_mpv
@needs_ffmpeg
def test_pingpong_button(data_dir, clip):  # noqa: F811
    from fastapi.testclient import TestClient
    from vibedtzt.server import create_app

    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    app = create_app(data_dir, audio_backend="null", video=vp)
    with TestClient(app) as c:
        c.post("/api/login", json={"password": PW})
        c.post("/api/pool", files=[("files", ("clip.mp4", clip.read_bytes(), "video/mp4"))])
        s = c.post("/api/sessions", json={"name": "PP"}).json()
        s["banks"][0]["buttons"] = [{"id": "p", "kind": "video", "file": "clip.mp4", "loop": True,
                                     "pingpong": True, "preload": True}]
        c.put(f"/api/sessions/{s['id']}", json=s)
        c.post(f"/api/sessions/{s['id']}/activate")
        player = app.state.player
        assert wait_for(lambda: "p" in player.pp_ready, 30)
        assert wait_for(lambda: vp.is_preloaded("p"))
        assert vp.decks["p"].path.endswith(".mkv") and "cache/pingpong" in vp.decks["p"].path
        assert c.post("/api/press/p").json()["result"] == "started"
        assert vp.current["preloaded"]


@needs_mpv
def test_two_layers_via_server(data_dir, clip):  # noqa: F811
    from fastapi.testclient import TestClient
    from vibedtzt.server import create_app

    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    app = create_app(data_dir, audio_backend="null", video=vp)
    with TestClient(app) as c:
        c.post("/api/login", json={"password": PW})
        c.post("/api/pool", files=[("files", ("unten.mp4", clip.read_bytes(), "video/mp4")),
                                   ("files", ("oben mit, Komma.mp4", clip.read_bytes(), "video/mp4"))])
        s = c.post("/api/sessions", json={"name": "Ebenen"}).json()
        s["banks"][0]["buttons"] = [
            {"id": "a", "kind": "video", "file": "unten.mp4", "loop": True},
            {"id": "b", "kind": "video", "file": "oben mit, Komma.mp4", "loop": True, "col": 1}]
        c.put(f"/api/sessions/{s['id']}", json=s)
        c.post(f"/api/sessions/{s['id']}/activate")
        assert c.post("/api/press/a").json()["result"] == "started"
        assert c.post("/api/layer", json={"target": "B", "mode": "multiply", "opacity": 0.5}).json()["target"] == "B"
        assert c.post("/api/press/b").json()["result"] == "started"
        assert wait_for(lambda: vp.live_deck and vp.live_deck.live_track)
        assert vp.live_error is None
        lay = app.state.player.layers()
        assert lay["a"] == "a" and lay["b"] == "b" and lay["mode"] == "multiply"
        assert "multiply" in vp.live_deck.mpv.command("get_property", "lavfi-complex")
        vb = [v for v in vp.state() if v["button"] == "b"][0]
        assert vb["layer"] == "B" and vb["duration"] > 0.5 and vb["loop"]
        assert [v for v in vp.state() if v["button"] == "a"][0]["layer"] == "A"
        time.sleep(1.5)  # Clip ist 1 s lang: B loopt, A läuft weiter
        assert [v for v in vp.state() if v["button"] == "b"][0]["position"] > 1.0
        assert vp.is_playing("a") and vp.live and vp.live["button"] == "b"
        c.post("/api/layer", json={"mode": "screen"})
        assert "screen" in vp.live_deck.mpv.command("get_property", "lavfi-complex")
        assert c.post("/api/layer", json={"mode": "quatsch"}).status_code == 400
        assert c.post("/api/press/b").json()["result"] == "stopped"
        assert vp.live is None and vp.is_playing("a")
        # Mit Ziel A geht ein Video-Knopf wieder auf die untere Ebene
        c.post("/api/layer", json={"target": "A"})
        assert c.post("/api/press/b").json()["result"] == "started"
        assert vp.current["button"] == "b"


def test_trim_spec_roundtrip():
    assert video.trim_spec("/x/a.mp4", 0.0, None) == "/x/a.mp4"
    spec = video.trim_spec("/x/a.mp4", 1.5, 3.0)
    assert video.parse_spec(spec) == ("/x/a.mp4", 1.5, 3.0)
    assert video.parse_spec("/x/a.mp4") == ("/x/a.mp4", 0.0, None)


@needs_mpv
def test_start_end_points(vp, tmp_path):
    src = tmp_path / "lang.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=4",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    vp.play(str(src), "k", start=2.0, end=2.6)
    assert wait_for(lambda: vp.is_playing("k"))
    # Endpunkt 2,6 s: nach knapp 1 s ist der Knopf fertig (ohne Loop)
    assert wait_for(lambda: not vp.is_playing("k"), timeout=3.0)


@needs_mpv
def test_composition_and_thumb_start(data_dir, clip):  # noqa: F811
    from fastapi.testclient import TestClient
    from vibedtzt.server import create_app

    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    app = create_app(data_dir, audio_backend="null", video=vp)
    with TestClient(app) as c:
        c.post("/api/login", json={"password": PW})
        c.post("/api/pool", files=[("files", ("unten.mp4", clip.read_bytes(), "video/mp4")),
                                   ("files", ("oben.mp4", clip.read_bytes(), "video/mp4"))])
        s = c.post("/api/sessions", json={"name": "Show 1"}).json()
        s["banks"][0]["buttons"] = [
            {"id": "a", "kind": "video", "file": "unten.mp4", "loop": True, "start": 0.2, "end": 0.9},
            {"id": "b", "kind": "video", "file": "oben.mp4", "loop": True, "col": 1, "start": 0.3}]
        c.put(f"/api/sessions/{s['id']}", json=s)
        # Start/Ende bleiben in der Session gespeichert
        got = c.get(f"/api/sessions/{s['id']}").json()["banks"][0]["buttons"][0]
        assert got["start"] == 0.2 and got["end"] == 0.9
        c.post(f"/api/sessions/{s['id']}/activate")
        assert c.post("/api/composition", json={"bank": "Bank 1"}).status_code == 409  # B leer
        assert c.post("/api/press/a").json()["result"] == "started"
        c.post("/api/layer", json={"target": "B", "mode": "screen", "opacity": 0.7})
        assert c.post("/api/press/b").json()["result"] == "started"
        assert wait_for(lambda: vp.live_deck and vp.live_deck.live_track)
        r = c.post("/api/composition", json={"bank": "Bank 1"})
        assert r.status_code == 200, r.text
        name = r.json()["name"]
        assert name == "compositions/Show 1/Bank 1/unten+oben.mp4"
        assert wait_for(lambda: app.state.player.composing is None, timeout=60)
        assert app.state.player.compose_error is None
        out = data_dir / "pool" / name
        assert out.is_file()
        info = c.get(f"/api/media-info/{name}").json()
        assert info["kind"] == "video" and 0.5 <= info["duration"] <= 0.9
        # Zweites Speichern legt eine neue Datei an
        name2 = c.post("/api/composition", json={"bank": "Bank 1"}).json()["name"]
        assert name2.endswith("unten+oben (2).mp4")
        assert wait_for(lambda: app.state.player.composing is None, timeout=60)
        # Vorschaubild am Startpunkt
        assert c.get("/api/thumb/unten.mp4?t=0.5").status_code == 200
        assert any(p.name.endswith("_500.jpg") for p in (data_dir / "cache" / "thumbs").iterdir())


def _mean_at(path, t):
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                          "-vf", "scale=8:8,format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return sum(out) / len(out)


@needs_mpv
@pytest.mark.parametrize("b_loop,hold,expect_white_late", [(False, False, False), (False, True, True), (True, False, True)])
def test_composition_b_shorter(data_dir, tmp_path, b_loop, hold, expect_white_late):  # noqa: F811
    from fastapi.testclient import TestClient
    from vibedtzt.server import create_app

    a = tmp_path / "schwarz.mp4"
    b = tmp_path / "weiss.mp4"
    for f, c, d in ((a, "black", 3), (b, "white", 1)):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={c}:s=160x90:r=25:d={d}",
                        "-pix_fmt", "yuv420p", str(f)], check=True)
    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    app = create_app(data_dir, audio_backend="null", video=vp)
    with TestClient(app) as c:
        c.post("/api/login", json={"password": PW})
        c.post("/api/pool", files=[("files", ("schwarz.mp4", a.read_bytes(), "video/mp4")),
                                   ("files", ("weiss.mp4", b.read_bytes(), "video/mp4"))])
        s = c.post("/api/sessions", json={"name": "K"}).json()
        s["banks"][0]["buttons"] = [
            {"id": "a", "kind": "video", "file": "schwarz.mp4", "loop": True},
            {"id": "b", "kind": "video", "file": "weiss.mp4", "loop": b_loop, "hold_last_frame": hold, "col": 1}]
        c.put(f"/api/sessions/{s['id']}", json=s)
        c.post(f"/api/sessions/{s['id']}/activate")
        c.post("/api/press/a")
        c.post("/api/layer", json={"target": "B", "mode": "screen", "opacity": 1.0})
        c.post("/api/press/b")
        assert wait_for(lambda: vp.live_deck and vp.live_deck.live_track)
        name = c.post("/api/composition", json={"bank": "B1"}).json()["name"]
        assert wait_for(lambda: app.state.player.composing is None, timeout=60)
        assert app.state.player.compose_error is None
        out = data_dir / "pool" / name
        assert _mean_at(out, 0.4) > 200
        assert (_mean_at(out, 2.2) > 200) == expect_white_late
