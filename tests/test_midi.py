import time

import pytest

from vibedtzt import midi
from test_server import client, data_dir, logged_in, make_session  # noqa: F401  (Fixtures)

mido = pytest.importorskip("mido")


def test_event_keys():
    assert midi.event_key(mido.Message("note_on", channel=0, note=60, velocity=100)) == "note:1:60"
    assert midi.event_key(mido.Message("note_on", channel=0, note=60, velocity=0)) is None  # = Note aus
    assert midi.event_key(mido.Message("note_off", channel=0, note=60)) is None
    assert midi.event_key(mido.Message("control_change", channel=9, control=7, value=127)) == "cc:10:7"
    assert midi.event_key(mido.Message("program_change", channel=2, program=5)) == "pc:3:5"
    assert midi.describe("note:1:60") == "Note C4 (60) · Kanal 1"
    assert midi.describe("cc:10:7") == "CC 7 · Kanal 10"


def test_cc_triggers_once_until_released():
    seen = []
    m = midi.MidiInput(lambda key, port: seen.append(key))
    cc = lambda v: mido.Message("control_change", channel=0, control=20, value=v)  # noqa: E731
    for v in (0, 70, 100, 127, 10, 90):
        m.handle(cc(v), "pad")
    assert seen == ["cc:1:20", "cc:1:20"]


def test_start_without_alsa_does_not_raise():
    m = midi.MidiInput(lambda k, p: None)
    ok = m.start()
    m.stop()
    assert ok in (True, False)
    if not ok:
        assert "MIDI nicht verfügbar" in m.error and not m.status()["available"]


def test_midi_presses_button_and_stop_all(logged_in):
    s, bid = make_session(logged_in, loop=True, midi="note:1:36")
    s["midi_stop_all"] = "cc:1:64"
    assert logged_in.put(f"/api/sessions/{s['id']}", json=s).status_code == 200
    app = logged_in.app
    m = app.state.midi
    with logged_in.websocket_connect("/ws") as ws:
        ws.receive_json()
        m.handle(mido.Message("note_on", note=36, velocity=90), "Testpad")
        for _ in range(50):
            msg = ws.receive_json()
            if msg["type"] == "midi":
                break
        assert msg["key"] == "note:1:36" and msg["buttons"] == [bid] and msg["port"] == "Testpad"
        time.sleep(0.05)
        assert len(app.state.player.engine.active()) == 1
        m.handle(mido.Message("control_change", control=64, value=127), "Testpad")
        time.sleep(0.1)
    assert all(v.fading for v in app.state.player.engine.active())
    st = logged_in.get("/api/local/status", headers={"X-RAP-Local": app.state.local_token}).json()
    assert st["midi"]["events"] == 2 and st["midi"]["last"]["key"] == "cc:1:64"


def test_invalid_midi_mapping_rejected(logged_in):
    s, _ = make_session(logged_in)
    s["banks"][0]["buttons"][0]["midi"] = "note:17:200"
    assert logged_in.put(f"/api/sessions/{s['id']}", json=s).status_code == 422
