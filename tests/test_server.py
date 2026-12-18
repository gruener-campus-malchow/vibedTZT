import io
import time

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from vibedtzt import auth
from vibedtzt.server import create_app
from vibedtzt.storage import Storage, safe_filename, safe_relpath

PW = "geheim123"


def wav_bytes(seconds=0.5, sr=44100):
    buf = io.BytesIO()
    t = np.arange(int(seconds * sr)) / sr
    sf.write(buf, (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), sr, format="WAV")
    return buf.getvalue()


@pytest.fixture
def data_dir(tmp_path):
    Storage(tmp_path).set_password(PW)
    return tmp_path


@pytest.fixture
def client(data_dir):
    app = create_app(data_dir, audio_backend="null")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def logged_in(client):
    assert client.post("/api/login", json={"password": PW}).status_code == 200
    return client


def make_session(c, filename="donner.wav", **button):
    c.post("/api/pool", files=[("files", (filename, wav_bytes(), "audio/wav"))])
    s = c.post("/api/sessions", json={"name": "Hamlet"}).json()
    s["banks"][0]["buttons"] = [{"label": "Donner", "file": filename, **button}]
    s = c.put(f"/api/sessions/{s['id']}", json=s).json()
    c.post(f"/api/sessions/{s['id']}/activate")
    return s, s["banks"][0]["buttons"][0]["id"]


def test_requires_login(client):
    assert client.get("/api/pool").status_code == 401
    assert client.get("/api/me").json() == {"logged_in": False, "password_set": True}


def test_wrong_password(client):
    assert client.post("/api/login", json={"password": "falsch"}).status_code == 401


def test_login_and_logout(logged_in):
    assert logged_in.get("/api/me").json()["logged_in"] is True
    logged_in.post("/api/logout")
    assert logged_in.get("/api/pool").status_code == 401


def test_token_invalid_after_password_change():
    tok = auth.make_token("s", "hash1")
    assert auth.check_token("s", "hash1", tok)
    assert not auth.check_token("s", "hash2", tok)
    assert not auth.check_token("s", "hash1", tok, now=time.time() + auth.LIFETIME + 10)


def test_safe_filename():
    assert safe_filename("../../etc/donner.wav") == "donner.wav"
    with pytest.raises(ValueError):
        safe_filename("script.sh")


def test_pool_upload_list_delete(logged_in):
    r = logged_in.post("/api/pool", files=[("files", ("regen.wav", wav_bytes(), "audio/wav"))])
    assert r.json() == {"saved": ["regen.wav"], "skipped": []}
    assert [f["name"] for f in logged_in.get("/api/pool").json()] == ["regen.wav"]
    assert logged_in.post("/api/pool", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))]).status_code == 400
    assert logged_in.delete("/api/pool/regen.wav").status_code == 200
    assert logged_in.get("/api/pool").json() == []


def test_pool_delete_protected_when_used(logged_in):
    make_session(logged_in)
    assert logged_in.delete("/api/pool/donner.wav").status_code == 409
    assert logged_in.delete("/api/pool/donner.wav?force=true").status_code == 200


def test_session_crud_and_persistence(logged_in, data_dir):
    s, _ = make_session(logged_in, color="#FF0000", volume=0.5, speed=1.5, loop=True)
    sessions = logged_in.get("/api/sessions").json()
    assert sessions["active"] == s["id"]
    loaded = Storage(data_dir).get_session(s["id"])
    b = loaded.banks[0].buttons[0]
    assert (b.color, b.volume, b.speed, b.loop) == ("#ff0000", 0.5, 1.5, True)
    assert logged_in.delete(f"/api/sessions/{s['id']}").status_code == 200
    assert logged_in.get("/api/sessions").json() == {"sessions": [], "active": None}


def test_invalid_button_rejected(logged_in):
    s = logged_in.post("/api/sessions", json={}).json()
    s["banks"][0]["buttons"] = [{"color": "rot"}]
    assert logged_in.put(f"/api/sessions/{s['id']}", json=s).status_code == 422


def test_press_toggle_and_overlay(logged_in):
    _, bid = make_session(logged_in, loop=True)
    assert logged_in.post(f"/api/press/{bid}").json() == {"result": "started"}
    time.sleep(0.05)
    assert [v["button"] for v in logged_in.get("/api/active").json()["voices"]] == [bid]
    assert logged_in.post(f"/api/press/{bid}").json() == {"result": "stopped"}
    time.sleep(0.05)
    assert logged_in.get("/api/active").json()["voices"] == []


def test_press_without_toggle_layers(logged_in):
    _, bid = make_session(logged_in, loop=True, toggle=False)
    logged_in.post(f"/api/press/{bid}")
    logged_in.post(f"/api/press/{bid}")
    time.sleep(0.05)
    assert len(logged_in.get("/api/active").json()["voices"]) == 2
    logged_in.post("/api/stop_all")
    time.sleep(0.05)
    assert logged_in.get("/api/active").json()["voices"] == []


def test_session_survives_restart(data_dir):
    with TestClient(create_app(data_dir, audio_backend="null")) as c:
        c.post("/api/login", json={"password": PW})
        _, bid = make_session(c)
    with TestClient(create_app(data_dir, audio_backend="null")) as c:
        c.post("/api/login", json={"password": PW})
        assert c.post(f"/api/press/{bid}").json() == {"result": "started"}


def test_websocket_requires_login(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            ws.receive_text()


def test_websocket_press_and_live_state(logged_in):
    _, bid = make_session(logged_in, loop=True)
    with logged_in.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "state"
        ws.send_json({"type": "press", "button": bid})
        msg = ws.receive_json()
        while msg["type"] != "pressed":
            msg = ws.receive_json()
        assert msg["result"] == "started"
        for _ in range(20):
            msg = ws.receive_json()
            if msg["type"] == "state" and msg["voices"]:
                break
        assert msg["voices"][0]["button"] == bid
        ws.send_json({"type": "press", "button": "gibtsnicht"})
        while (msg := ws.receive_json())["type"] != "error":
            pass
        assert "nicht gefunden" in msg["message"]


def test_web_ui_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "vibedTZT" in r.text
    assert client.get("/js/01-core.js").status_code == 200


def test_safe_relpath_keeps_folders_but_not_escapes():
    assert safe_relpath("Akt 1/Szene 2/donner.wav") == "Akt 1/Szene 2/donner.wav"
    assert safe_relpath("../../etc/x.wav") == "etc/x.wav"
    assert safe_relpath("/abs/a/../../../x.wav") == "abs/a/x.wav"
    assert safe_relpath("Akt1\\sub\\x.wav") == "Akt1/sub/x.wav"
    with pytest.raises(ValueError):
        safe_relpath("Akt1/notiz.txt")


def upload_folder(c, files):
    return c.post(
        "/api/pool",
        files=[("files", (p.rsplit("/", 1)[-1], data, "application/octet-stream")) for p, data in files],
        data={"paths": [p for p, _ in files]},
    )


def test_folder_upload_keeps_structure(logged_in, data_dir):
    r = upload_folder(logged_in, [
        ("Hamlet/Akt 1/donner.wav", wav_bytes()),
        ("Hamlet/Akt 2/regen.wav", wav_bytes()),
        ("Hamlet/liesmich.txt", b"hallo"),
    ])
    body = r.json()
    assert body["saved"] == ["Hamlet/Akt 1/donner.wav", "Hamlet/Akt 2/regen.wav"]
    assert [s["name"] for s in body["skipped"]] == ["Hamlet/liesmich.txt"]
    assert (data_dir / "pool" / "Hamlet" / "Akt 1" / "donner.wav").is_file()
    names = [f["name"] for f in logged_in.get("/api/pool").json()]
    assert names == ["Hamlet/Akt 1/donner.wav", "Hamlet/Akt 2/regen.wav"]
    assert logged_in.get("/api/pool/Hamlet/Akt 1/donner.wav").status_code == 200


def test_folder_upload_cannot_escape_pool(logged_in, data_dir):
    upload_folder(logged_in, [("../../boese.wav", wav_bytes())])
    assert (data_dir / "pool" / "boese.wav").is_file()
    assert not (data_dir.parent / "boese.wav").exists()


def test_play_file_in_subfolder(logged_in):
    upload_folder(logged_in, [("Akt 1/donner.wav", wav_bytes())])
    s = logged_in.post("/api/sessions", json={"name": "X"}).json()
    s["banks"][0]["buttons"] = [{"label": "D", "file": "Akt 1/donner.wav"}]
    s = logged_in.put(f"/api/sessions/{s['id']}", json=s).json()
    assert logged_in.post(f"/api/sessions/{s['id']}/activate").json()["load_errors"] == {}
    bid = s["banks"][0]["buttons"][0]["id"]
    assert logged_in.post(f"/api/press/{bid}").json() == {"result": "started"}


def test_delete_file_prunes_empty_folders(logged_in, data_dir):
    upload_folder(logged_in, [("A/B/x.wav", wav_bytes())])
    assert logged_in.delete("/api/pool/A/B/x.wav").status_code == 200
    assert not (data_dir / "pool" / "A").exists()


def test_delete_folder(logged_in, data_dir):
    upload_folder(logged_in, [("A/x.wav", wav_bytes()), ("A/B/y.wav", wav_bytes()), ("C/z.wav", wav_bytes())])
    s = logged_in.post("/api/sessions", json={"name": "X"}).json()
    s["banks"][0]["buttons"] = [{"file": "A/B/y.wav"}]
    logged_in.put(f"/api/sessions/{s['id']}", json=s)
    assert logged_in.delete("/api/pool-folder/A").status_code == 409
    r = logged_in.delete("/api/pool-folder/A?force=true")
    assert r.json() == {"ok": True, "deleted": 2}
    assert [f["name"] for f in logged_in.get("/api/pool").json()] == ["C/z.wav"]
    assert logged_in.delete("/api/pool-folder/gibtsnicht").status_code == 404
    assert logged_in.delete("/api/pool-folder/..").status_code != 200
    assert logged_in.delete("/api/pool-folder/%2E%2E").status_code != 200
    with pytest.raises(ValueError):
        Storage(data_dir).folder_path("..")
    assert (data_dir / "pool").is_dir()


def test_ui_not_cached(client):
    assert client.get("/js/01-core.js").headers["cache-control"] == "no-cache"


def test_bank_color_and_presets_saved(logged_in):
    s = logged_in.post("/api/sessions", json={"name": "Farben"}).json()
    s["banks"][0]["color"] = "#D4A017"
    s["color_presets"] = ["#FF0000", "#ff0000", "#00ff00"]
    saved = logged_in.put(f"/api/sessions/{s['id']}", json=s).json()
    assert saved["banks"][0]["color"] == "#d4a017"
    assert saved["color_presets"] == ["#ff0000", "#00ff00"]
    s["color_presets"] = ["gelb"]
    assert logged_in.put(f"/api/sessions/{s['id']}", json=s).status_code == 422


def test_host_volume_api(logged_in, monkeypatch):
    from vibedtzt import hostvolume
    calls = []
    monkeypatch.setattr(hostvolume, "get_volume", lambda: {"volume": 70, "muted": False, "backend": "pactl", "name": "x"})
    def fake_set(volume=None, muted=None):
        calls.append((volume, muted))
        return {"volume": volume or 70, "muted": bool(muted), "backend": "pactl", "name": "x"}
    monkeypatch.setattr(hostvolume, "set_volume", fake_set)
    assert logged_in.get("/api/host-volume").json()["volume"] == 70
    assert logged_in.post("/api/host-volume", json={"volume": 500}).json()["volume"] == 150
    logged_in.post("/api/host-volume", json={"muted": True})
    assert calls == [(150, None), (None, True)]


def test_host_volume_unavailable(logged_in, monkeypatch):
    from vibedtzt import hostvolume
    def boom():
        raise hostvolume.HostVolumeError("kein Mixer")
    monkeypatch.setattr(hostvolume, "get_volume", boom)
    r = logged_in.get("/api/host-volume")
    assert r.status_code == 503 and "kein Mixer" in r.text


def test_local_status_needs_token(client):
    assert client.get("/api/local/status").status_code == 403
    assert client.get("/api/local/status", headers={"X-RAP-Local": "falsch"}).status_code == 403


def test_local_status_and_views(logged_in):
    s, bid = make_session(logged_in, loop=True)
    token = logged_in.app.state.local_token
    with logged_in.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "view", "bank": s["banks"][0]["id"], "session": s["id"]})
        ws.send_json({"type": "press", "button": bid})
        while ws.receive_json()["type"] != "pressed":
            pass
        time.sleep(0.25)
        st = logged_in.get("/api/local/status", headers={"X-RAP-Local": token}).json()
    assert st["clients"] == 1
    assert st["active_session"] == "Hamlet"
    assert st["cached_files"] == ["donner.wav"] and st["cache_bytes"] > 0
    assert st["banks"] == [{"name": "Bank 1", "buttons": 1, "viewers": 1, "playing": 1}]
    assert st["sessions"] == [{"name": "Hamlet", "active": True}]
    assert st["level"]["peak"][0] > 0
    (c,) = st["client_list"]
    assert c["session"] == "Hamlet" and c["bank"] == "Bank 1" and c["last_what"] == "press"
    assert st["requests"] >= 3
    assert "cpu_total" in st["system"] and "dsp_load" in st["system"]


def test_ping_reports_network_stats(logged_in):
    token = logged_in.app.state.local_token
    with logged_in.websocket_connect("/ws") as ws:
        ws.receive_json()
        for rtt in (10, 30, 20):
            ws.send_json({"type": "ping", "t": 1, "rtt": rtt, "lost": 1, "reconnects": 2})
            while ws.receive_json()["type"] != "pong":
                pass
        st = logged_in.get("/api/local/status", headers={"X-RAP-Local": token}).json()
    (c,) = st["client_list"]
    assert (c["rtt"], c["rtt_avg"], c["rtt_max"], c["lost"], c["reconnects"]) == (20, 20, 30, 1, 2)
    assert c["last_what"] == "verbunden"  # Pings zählen nicht als Request


def test_local_eye_counts_requests_and_errors(logged_in):
    s, bid = make_session(logged_in, loop=True)
    hdr = {"X-RAP-Local": logged_in.app.state.local_token}
    e0 = logged_in.get("/api/local/eye", headers=hdr).json()
    assert e0["playing"] == 0
    logged_in.post(f"/api/press/{bid}")
    time.sleep(0.25)
    e1 = logged_in.get("/api/local/eye", headers=hdr).json()
    assert e1["playing"] == 1 and e1["peak"] > 0.2
    assert e1["requests"] == e0["requests"] + 1  # lokale Abfragen zählen nicht
    assert e1["error_seq"] == e0["error_seq"]
    with logged_in.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "press", "button": "gibtsnicht"})
        while ws.receive_json()["type"] != "error":
            pass
    e2 = logged_in.get("/api/local/eye", headers=hdr).json()
    assert e2["error_seq"] == e1["error_seq"] + 1 and e2["last_error"]["source"].startswith("Knopf")


def test_short_agent():
    from vibedtzt.hub import short_agent
    assert short_agent("Mozilla/5.0 (Linux; Android 14) AppleWebKit Chrome/120 Mobile Safari/537") == "Android · Chrome"
    assert short_agent("Mozilla/5.0 (iPad; CPU OS 17) AppleWebKit Version/17 Safari/605") == "iPad · Safari"


def test_state_message_contains_level(logged_in):
    _, bid = make_session(logged_in, loop=True)
    with logged_in.websocket_connect("/ws") as ws:
        ws.send_json({"type": "press", "button": bid})
        for _ in range(30):
            msg = ws.receive_json()
            if msg["type"] == "state" and msg.get("level", {}).get("peak", [0])[0] > 0:
                break
        assert 0.2 < msg["level"]["peak"][0] < 0.4  # Sinus mit Amplitude 0,3


def test_local_shutdown_sets_should_exit(logged_in):
    class FakeServer:
        should_exit = False
    logged_in.app.state.server = FakeServer()
    r = logged_in.post("/api/local/shutdown", headers={"X-RAP-Local": logged_in.app.state.local_token})
    assert r.status_code == 200 and logged_in.app.state.server.should_exit


def test_keep_pitch_stretches_and_plays(logged_in):
    pytest.importorskip("pedalboard")
    import numpy as np
    _, bid = make_session(logged_in, speed=1.5, keep_pitch=True)
    app = logged_in.app
    player, engine = app.state.player, app.state.player.engine
    key = player.stretch_key("donner.wav", 1.5)
    assert key in engine.samples and "donner.wav" not in engine.samples  # Original freigegeben
    orig_frames = int(0.5 * 48000)
    assert abs(engine.samples[key].frames - orig_frames / 1.5) < 200
    assert logged_in.post(f"/api/press/{bid}").json() == {"result": "started"}
    time.sleep(0.05)
    v = engine.active()[0]
    assert v.speed == 1.0  # Tempo steckt in der Kopie, Tonhöhe bleibt
    # Tonhöhe prüfen: 440-Hz-Sinus bleibt 440 Hz
    data = engine.samples[key].data[:, 0]
    peak = np.fft.rfftfreq(len(data), 1 / 48000)[np.abs(np.fft.rfft(data)).argmax()]
    assert abs(peak - 440) < 10
    st = logged_in.get("/api/local/status", headers={"X-RAP-Local": app.state.local_token}).json()
    assert st["cached_files"] == ["donner.wav  (1.5×, Tonhöhe beibehalten)"]


def test_keep_pitch_off_uses_original(logged_in):
    _, bid = make_session(logged_in, speed=1.5, keep_pitch=False)
    engine = logged_in.app.state.player.engine
    assert list(engine.samples) == ["donner.wav"]
    logged_in.post(f"/api/press/{bid}")
    time.sleep(0.05)
    assert engine.active()[0].speed == 1.5


def test_keep_pitch_speed_change_recomputes(logged_in):
    pytest.importorskip("pedalboard")
    s, bid = make_session(logged_in, speed=1.5, keep_pitch=True)
    s = logged_in.get(f"/api/sessions/{s['id']}").json()
    s["banks"][0]["buttons"][0]["speed"] = 0.8
    logged_in.put(f"/api/sessions/{s['id']}", json=s)
    player = logged_in.app.state.player
    assert list(player.engine.samples) == [player.stretch_key("donner.wav", 0.8)]


def test_keep_pitch_without_pedalboard(logged_in, monkeypatch):
    from vibedtzt.engine import stretch
    def missing(*a, **k):
        raise stretch.StretchUnavailable("pedalboard fehlt")
    monkeypatch.setattr(stretch, "stretch", missing)
    _, bid = make_session(logged_in, speed=1.5, keep_pitch=True)
    r = logged_in.post(f"/api/press/{bid}")
    assert r.status_code == 404 and "pedalboard fehlt" in r.text


def test_mute_button_and_bank(logged_in):
    import time as _t
    c = logged_in
    s, bid = make_session(c, loop=True)
    bank_id = s["banks"][0]["id"]
    engine = c.app.state.player.engine

    def vol():
        # Momentaufnahme der Engine abwarten (wird je Audioblock erneuert)
        last = None
        for _ in range(40):
            _t.sleep(0.05)
            cur = [v.volume for v in engine.active() if v.tag == bid and not v.fading]
            if cur and cur == last:
                return cur
            last = cur
        return last

    assert c.post(f"/api/press/{bid}").json()["result"] == "started"
    assert vol() == [1.0]
    assert c.post(f"/api/mute/{bid}", json={"muted": True}).json() == {"buttons": [bid], "banks": [], "locked": False}
    assert vol() == [0.0]
    c.post(f"/api/mute/{bid}", json={"muted": False})
    assert vol() == [1.0]
    # Bank stumm: auch neu gestartete Sounds bleiben stumm
    c.post(f"/api/mute-bank/{bank_id}", json={"muted": True})
    assert vol() == [0.0]
    c.post("/api/stop_all")
    while engine.active():  # Momentaufnahme der Engine abwarten
        _t.sleep(0.02)
    assert c.post(f"/api/press/{bid}").json()["result"] == "started"
    assert vol() == [0.0]
    assert c.app.state.player.is_muted(bid)
    c.post(f"/api/mute-bank/{bank_id}", json={"muted": False})
    assert vol() == [1.0]
    assert c.post("/api/mute/gibtsnicht", json={"muted": True}).status_code == 404


def test_lock_blocks_mute_over_websocket(logged_in):
    import time as _t
    c = logged_in
    s, bid = make_session(c)
    player = c.app.state.player
    r = c.post("/api/lock", json={"locked": True})
    assert r.json()["locked"] is True
    with c.websocket_connect("/ws") as ws:
        first = ws.receive_json()
        assert first["mutes"]["locked"] is True
        ws.send_json({"type": "mute", "button": bid, "muted": True})
        ws.send_json({"type": "mute_bank", "bank": s["banks"][0]["id"], "muted": True})
        ws.send_json({"type": "lock", "locked": False})
        for _ in range(50):
            if not player.locked:
                break
            _t.sleep(0.02)
        assert player.locked is False
        assert player.mutes()["buttons"] == [] and player.mutes()["banks"] == []
        ws.send_json({"type": "mute", "button": bid, "muted": True})
        for _ in range(50):
            if player.muted_buttons:
                break
            _t.sleep(0.02)
        assert player.mutes()["buttons"] == [bid]


def test_media_info_and_thumb(logged_in):
    import shutil
    c = logged_in
    make_session(c)
    if not shutil.which("ffmpeg"):
        assert c.get("/api/media-info/donner.wav").json()["duration"] is None
        return
    info = c.get("/api/media-info/donner.wav").json()
    assert info["duration"] and info["duration"] > 0
    assert info["kind"] == "wave"
    r = c.get("/api/thumb/donner.wav")
    if info["thumb"]:  # sehr leise Dateien bekommen kein Wellenbild
        assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    else:
        assert r.status_code == 404
    assert c.get("/api/media-info/fehlt.wav").status_code == 404
    assert c.get("/api/thumb/../geheim.wav").status_code in (400, 404)


def test_playlists_saved_in_session(logged_in):
    c = logged_in
    s, bid = make_session(c)
    s["playlists"] = [{"name": "Akt 1", "items": [bid, bid], "auto": True}]
    s = c.put(f"/api/sessions/{s['id']}", json=s).json()
    pl = c.get(f"/api/sessions/{s['id']}").json()["playlists"]
    assert pl[0]["name"] == "Akt 1" and pl[0]["items"] == [bid, bid] and pl[0]["auto"] is True and pl[0]["id"]


def test_press_again_modes(logged_in):
    import time as _t
    c = logged_in
    s, bid = make_session(c, loop=True, again="pause")
    player = c.app.state.player

    def state():
        for _ in range(50):
            _t.sleep(0.02)
        return player.state()

    assert c.post(f"/api/press/{bid}").json()["result"] == "started"
    state()
    assert c.post(f"/api/press/{bid}").json()["result"] == "paused"
    assert state()[0]["paused"] is True
    assert c.post(f"/api/press/{bid}").json()["result"] == "resumed"
    assert state()[0]["paused"] is False
    s["banks"][0]["buttons"][0]["again"] = "restart"
    c.put(f"/api/sessions/{s['id']}", json=s)
    assert c.post(f"/api/press/{bid}").json()["result"] == "restarted"
    s["banks"][0]["buttons"][0]["again"] = "stop"
    c.put(f"/api/sessions/{s['id']}", json=s)
    assert c.post(f"/api/press/{bid}").json()["result"] == "stopped"


def test_press_again_std_uses_session_default(logged_in):
    c = logged_in
    s, bid = make_session(c, loop=True)
    assert s["banks"][0]["buttons"][0]["again"] == "std" and s["again_default"] == "stop"
    s["again_default"] = "restart"
    c.put(f"/api/sessions/{s['id']}", json=s)
    import time as _t
    assert c.post(f"/api/press/{bid}").json()["result"] == "started"
    for _ in range(100):  # Momentaufnahme der Engine abwarten
        if c.app.state.player.is_playing(bid):
            break
        _t.sleep(0.01)
    assert c.post(f"/api/press/{bid}").json()["result"] == "restarted"
    s["again_default"] = "stop"
    c.put(f"/api/sessions/{s['id']}", json=s)
    assert c.post(f"/api/press/{bid}").json()["result"] == "stopped"


def test_again_stop_from_v049_becomes_std():
    from vibedtzt.models import Session
    s = Session.model_validate({"banks": [{"buttons": [{"again": "stop"}, {"again": "pause"}]}]})
    assert [b.again for b in s.banks[0].buttons] == ["std", "pause"]
    s = Session.model_validate({"again_default": "pause", "banks": [{"buttons": [{"again": "stop"}]}]})
    assert s.banks[0].buttons[0].again == "stop"


def test_websocket_browser_midi_triggers_button(logged_in):
    """MIDI-Controller am Browser (Web MIDI): Ereignis per WebSocket löst die Zuordnung aus."""
    s, bid = make_session(logged_in, midi="note:1:60", loop=True)
    with logged_in.websocket_connect("/ws") as ws:
        ws.receive_json()  # Anfangszustand
        ws.send_json({"type": "midi", "key": "note:1:60", "port": "nanoPAD2"})
        seen_midi = playing = False
        for _ in range(100):
            msg = ws.receive_json()
            if msg["type"] == "midi":
                assert msg["buttons"] == [bid] and "nanoPAD2" in msg["port"]
                seen_midi = True
            if msg["type"] == "state" and any(v["button"] == bid for v in msg["voices"]):
                playing = True
            if seen_midi and playing:
                break
        assert seen_midi and playing
        ws.send_json({"type": "midi", "key": "note:1:999"})
        for _ in range(50):
            msg = ws.receive_json()
            if msg["type"] == "error":
                break
        assert "MIDI" in msg["message"]


def test_state_contains_health(logged_in):
    make_session(logged_in)
    with logged_in.websocket_connect("/ws") as ws:
        for _ in range(50):
            msg = ws.receive_json()
            if msg["type"] == "state" and "health" in msg:
                break
        assert {"xruns", "video", "error_seq", "error"} <= set(msg["health"])
