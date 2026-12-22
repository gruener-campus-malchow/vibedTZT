"""Bilder auf den Video-Ebenen."""
import subprocess
import time

import pytest

from vibedtzt import images, live, video
from vibedtzt.storage import media_kind, safe_relpath
from test_server import PW, data_dir  # noqa: F401  (Fixtures)
from test_video import needs_ffmpeg, needs_mpv, wait_for

FF = ["ffmpeg", "-loglevel", "error", "-y"]


def make(path, src, vf="null"):
    subprocess.run(FF + ["-f", "lavfi", "-i", src, "-vf", vf, "-frames:v", "1", str(path)], check=True)
    return path


def pixel(path, x, y, t=0.0):
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-vf",
                          f"format=rgba,crop=2:2:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
                         capture_output=True, check=True).stdout
    return tuple(out[:4])


def near(a, b, tol=12):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def with_exif(jpg, orientation):
    """Setzt vor ein JPEG einen EXIF-Block mit der angegebenen Ausrichtung."""
    d = jpg.read_bytes()
    tiff = b"MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01" + bytes([0, orientation]) + b"\0\0\0\0\0\0"
    body = b"Exif\0\0" + tiff
    jpg.write_bytes(d[:2] + b"\xff\xe1" + (len(body) + 2).to_bytes(2, "big") + body + d[2:])
    return jpg


def test_kinds():
    assert media_kind("a/b.JPG") == "image" and media_kind("a.mp4") == "video" and media_kind("a.wav") == "audio"
    assert safe_relpath("Akt 1/plakat.png") == "Akt 1/plakat.png"


@needs_ffmpeg
def test_exif_and_fit(tmp_path):
    # 160×80, links rot, rechts blau; Ausrichtung 6 = um 90° im Uhrzeigersinn drehen
    src = make(tmp_path / "f.jpg", "color=red:s=160x80", "drawbox=x=80:w=80:h=80:color=blue:t=fill")
    assert images.exif_orientation(src) == 1
    with_exif(src, 6)
    assert images.exif_orientation(src) == 6
    flat, alpha = images.ImageCache(tmp_path / "c").get(src)
    assert near(pixel(flat, 960, 200)[:3], (255, 0, 0)) and near(pixel(flat, 960, 900)[:3], (0, 0, 255))
    assert near(pixel(flat, 100, 500)[:3], (0, 0, 0))  # Hochformat: Rand schwarz
    assert near(pixel(alpha, 40, 20)[:3], (255, 0, 0)) and near(pixel(alpha, 40, 140)[:3], (0, 0, 255))
    with pytest.raises(RuntimeError):
        bad = tmp_path / "kaputt.png"
        bad.write_text("kein Bild")
        images.ImageCache(tmp_path / "c").get(bad)


@needs_ffmpeg
@pytest.mark.parametrize("mode,inside", [("over", (255, 255, 0)), ("multiply", (0, 128, 0)), ("screen", (255, 255, 128))])
def test_layer_graph_keeps_base_beside_image(tmp_path, mode, inside):
    """Hochformat auf B: innen gemischt, daneben bleibt A in jedem Mischmodus unverändert."""
    png = make(tmp_path / "hoch.png", "color=yellow:s=60x120")
    cfg = live.layer_cfg(mode, 1.0)
    out = tmp_path / "o.png"
    g = live.graph(cfg, "0:v", "", src=live.image_source(str(png), (320, 240)), alpha=True)
    subprocess.run(FF + ["-f", "lavfi", "-i", "color=0x008080:s=320x240:r=25:d=1", "-filter_complex", g,
                         "-map", "[vo]", "-frames:v", "1", str(out)], check=True, timeout=30)
    assert near(pixel(out, 160, 120)[:3], inside, 16)
    assert near(pixel(out, 20, 120)[:3], (0, 128, 128), 16)


@pytest.fixture
def app_client(data_dir, tmp_path):  # noqa: F811
    from fastapi.testclient import TestClient
    from vibedtzt.server import create_app

    vp = video.VideoPlayer(extra_args=["--vo=null", "--ao=null"], force_target="window")
    app = create_app(data_dir, audio_backend="null", video=vp)
    img = make(tmp_path / "x.png", "color=red:s=320x180").read_bytes()
    hoch = make(tmp_path / "y.jpg", "color=blue:s=90x160").read_bytes()
    clip = tmp_path / "c.mp4"
    subprocess.run(FF + ["-f", "lavfi", "-i", "color=lime:s=160x120:r=25:d=1", "-pix_fmt", "yuv420p", str(clip)], check=True)
    with TestClient(app) as c:
        c.post("/api/login", json={"password": PW})
        c.post("/api/pool", files=[("files", ("bild, eins.png", img, "image/png")),
                                   ("files", ("hoch.jpg", hoch, "image/jpeg")),
                                   ("files", ("clip.mp4", clip.read_bytes(), "video/mp4"))])

        def setup(*buttons, **session):
            s = c.post("/api/sessions", json={"name": "Bilder"}).json()
            s["banks"][0]["buttons"] = [{"kind": "video", "col": i, **b} for i, b in enumerate(buttons)]
            s.update(session)
            assert c.put(f"/api/sessions/{s['id']}", json=s).status_code == 200
            c.post(f"/api/sessions/{s['id']}/activate")
            return s
        yield c, app.state.player, vp, setup, data_dir


def press(c, b):
    r = c.post(f"/api/press/{b}")
    assert r.status_code == 200, r.text
    return r.json()["result"]


@needs_mpv
def test_image_on_a(app_client):
    c, player, vp, setup, _ = app_client
    setup({"id": "i", "file": "bild, eins.png"}, {"id": "t", "file": "hoch.jpg", "image_time": 1.2, "fade_out": 0.4},
          again_default="pause")
    name = next(f for f in c.get("/api/pool").json() if f["name"].startswith("bild"))
    assert name["kind"] == "image"
    info = c.get("/api/media-info/hoch.jpg").json()
    assert info == {"duration": None, "thumb": True, "kind": "image"}
    # ohne Standzeit: bleibt stehen, erneuter Druck stoppt auch bei Standard „Pause“
    assert press(c, "i") == "started"
    time.sleep(1.0)
    v = vp.state()[0]
    assert v["button"] == "i" and v["position"] > 0.3 and v["duration"] == 0 and vp.error is None
    assert press(c, "i") == "stopped" and vp.state() == []
    # mit Standzeit: blendet am Ende aus und gilt bis dahin als laufend
    t0 = time.monotonic()
    assert press(c, "t") == "started"
    assert vp.state()[0]["duration"] == 1.2
    assert wait_for(lambda: vp.current and vp.current.get("ending"), 3)
    assert not any(v["fading"] for v in vp.state())
    assert wait_for(lambda: vp.current is None, 3)
    assert 1.0 < time.monotonic() - t0 < 2.4
    # Pause hält die Standzeit an
    press(c, "t")
    time.sleep(0.4)
    assert press(c, "t") == "paused"
    time.sleep(1.3)
    assert vp.current and press(c, "t") == "resumed"
    assert wait_for(lambda: vp.current is None, 3)


@needs_mpv
def test_image_preloaded_twice(app_client):
    c, player, vp, setup, _ = app_client
    setup({"id": "p", "file": "hoch.jpg", "preload": True, "image_time": 0.6}, {"id": "v", "file": "clip.mp4", "loop": True})
    for _ in range(2):  # nach dem Ende wird der Bildstrom neu geladen
        assert wait_for(lambda: vp.is_preloaded("p") and not vp.decks["p"].dirty)
        assert press(c, "p") == "started" and vp.current["preloaded"]
        assert wait_for(lambda: vp.current is None, 3)
    press(c, "v")
    assert press(c, "p") == "started" and vp.shown is vp.decks["p"]


@needs_mpv
def test_image_on_b(app_client):
    c, player, vp, setup, _ = app_client
    setup({"id": "a", "file": "clip.mp4", "loop": True}, {"id": "b", "file": "hoch.jpg"},
          {"id": "t", "file": "bild, eins.png", "image_time": 0.8})
    press(c, "a")
    c.post("/api/layer", json={"target": "B", "mode": "screen"})
    assert press(c, "b") == "started"
    assert wait_for(lambda: vp.live_deck and vp.live_deck.live_track)
    graph = lambda: vp.live_deck.mpv.command("get_property", "lavfi-complex")  # noqa: E731
    assert "pad=160:120" in graph() and "alphamerge" in graph()  # Größe des Videos darunter
    time.sleep(1.5)  # A hat geloopt, B steht noch
    assert vp.live_error is None and vp.is_playing("a") and vp.live["button"] == "b"
    c.post("/api/layer", json={"mode": "pip"})
    assert "ow-iw:oh-ih" in graph()
    # A stoppen: Bild steht über Schwarz
    c.post("/api/stop/a")
    assert wait_for(lambda: vp.live_deck is vp.main and "pad=1920:1080" in graph())
    assert press(c, "t") == "started"
    assert [v["duration"] for v in vp.state()] == [0.8]
    assert wait_for(lambda: vp.live is None, 3)
    # Bild auf A, Video auf B
    c.post("/api/layer", json={"target": "A", "mode": "over"})
    press(c, "b")
    c.post("/api/layer", json={"target": "B"})
    press(c, "a")
    assert wait_for(lambda: vp.live_deck and vp.live_deck.live_track)
    p = vp.position
    time.sleep(0.8)
    assert vp.position > p + 0.3 and vp.live_error is None


@needs_mpv
@pytest.mark.parametrize("a,b,dur,checks", [
    ("v", "bt", 1.0, {(80, 60, 0.1): (0, 0, 255), (80, 60, 0.8): (0, 255, 0), (5, 60, 0.1): (0, 255, 0)}),
    ("it", "vb", 1.4, {(960, 540, 0.1): (0, 255, 0), (960, 540, 1.2): (255, 0, 0)}),
    (None, "bt", 0.5, {(960, 540, 0.1): (0, 0, 255), (20, 540, 0.1): (0, 0, 0)}),
])
def test_image_composition(app_client, a, b, dur, checks):
    c, player, vp, setup, data = app_client
    setup({"id": "v", "file": "clip.mp4", "loop": True}, {"id": "vb", "file": "clip.mp4"},
          {"id": "it", "file": "bild, eins.png", "image_time": 1.4}, {"id": "bt", "file": "hoch.jpg", "image_time": 0.5})
    c.post("/api/layer", json={"mode": "over", "opacity": 1})
    if a:
        press(c, a)
    c.post("/api/layer", json={"target": "B"})
    press(c, b)
    name = c.post("/api/composition", json={"bank": "B"}).json()["name"]
    assert wait_for(lambda: player.composing is None, 60)
    assert player.compose_error is None
    out = data / "pool" / name
    assert abs(c.get(f"/api/media-info/{name}").json()["duration"] - dur) < 0.15
    for (x, y, t), want in checks.items():
        assert near(pixel(out, x, y, t)[:3], want, 25), (x, y, t)
