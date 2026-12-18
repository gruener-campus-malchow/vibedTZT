import time

import numpy as np
import pytest

from vibedtzt.engine import AudioEngine, Mixer, prepare

SR = 48000


def tone(seconds=0.5, freq=440.0, sr=SR, amp=0.5):
    t = np.arange(int(seconds * sr)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def ones(frames, amp=0.25):
    return np.full(frames, amp, dtype=np.float32)


def make_engine(**kw):
    return AudioEngine(samplerate=SR, channels=2, blocksize=256, **kw)


def test_prepare_mono_to_stereo_and_resample():
    s = prepare("x", tone(1.0, sr=44100), 44100, SR, 2)
    assert s.data.shape == (SR, 2)
    assert s.data.dtype == np.float32
    assert np.allclose(s.data[:, 0], s.data[:, 1])


def test_sound_starts_in_first_block():
    eng = make_engine()
    eng.add("a", ones(1000), SR)
    eng.play("a")
    block = eng.mixer.render(256)
    assert np.allclose(block[0], 0.25)


def test_overlay_sums_voices():
    eng = make_engine()
    eng.add("a", ones(2000), SR)
    eng.play("a")
    eng.play("a")
    block = eng.mixer.render(256)
    assert np.allclose(block, 0.5)
    assert len(eng.active()) == 2


def test_non_loop_ends_and_reports():
    eng = make_engine()
    eng.add("a", ones(300), SR)
    vid = eng.play("a")
    out = eng.run_offline(0.05)
    assert np.allclose(out[:299], 0.25)
    assert np.allclose(out[400:], 0.0)
    assert eng.active() == ()
    assert vid in eng.mixer.finished_events


def test_loop_keeps_playing():
    eng = make_engine()
    eng.add("a", ones(300), SR)
    eng.play("a", loop=True)
    out = eng.run_offline(0.1)
    assert np.allclose(out, 0.25)
    assert len(eng.active()) == 1


def test_volume():
    eng = make_engine()
    eng.add("a", ones(2000, amp=0.5), SR)
    eng.play("a", volume=0.5)
    assert np.allclose(eng.mixer.render(256), 0.25)


def test_volume_change_is_ramped():
    eng = make_engine()
    eng.add("a", ones(SR, amp=1.0), SR)
    vid = eng.play("a", volume=1.0)
    eng.mixer.render(256)
    eng.set_volume(vid, 0.0)
    block = eng.mixer.render(256)
    assert block[0, 0] > 0.9  # kein harter Sprung
    assert block[-1, 0] < 0.01


def test_speed_double_halves_duration():
    eng = make_engine()
    eng.add("a", ones(4800), SR)  # 0.1 s
    eng.play("a", speed=2.0)
    out = eng.run_offline(0.1)
    nonzero = np.count_nonzero(out[:, 0])
    assert 2350 <= nonzero <= 2410


def test_speed_raises_pitch():
    eng = make_engine()
    eng.add("a", tone(1.0, 440), SR)
    eng.play("a", speed=1.5)
    out = eng.run_offline(0.5)[:, 0]
    spectrum = np.abs(np.fft.rfft(out))
    peak = np.fft.rfftfreq(len(out), 1 / SR)[spectrum.argmax()]
    assert abs(peak - 660) < 5


def test_fade_out_then_stop():
    eng = make_engine()
    eng.add("a", ones(SR, amp=1.0), SR)
    vid = eng.play("a", loop=True)
    eng.mixer.render(256)
    eng.stop(vid, fade_out=0.01)  # 480 Frames
    out = eng.run_offline(0.02)
    assert out[0, 0] > 0.9
    assert out[240, 0] == pytest.approx(0.5, abs=0.02)
    assert np.allclose(out[480:], 0.0)
    assert eng.active() == ()


def test_fade_in():
    eng = make_engine()
    eng.add("a", ones(SR, amp=1.0), SR)
    eng.play("a", fade_in=0.01)
    out = eng.run_offline(0.02)
    assert out[0, 0] < 0.01
    assert out[240, 0] == pytest.approx(0.5, abs=0.02)
    assert out[600, 0] == pytest.approx(1.0)


def test_stop_all_and_tag():
    eng = make_engine()
    eng.add("a", ones(SR), SR)
    eng.play("a", loop=True, tag="btn1")
    eng.play("a", loop=True, tag="btn2")
    eng.mixer.render(256)
    eng.stop_tag("btn1")
    eng.mixer.render(256)
    assert [v.tag for v in eng.active()] == ["btn2"]
    eng.stop_all()
    eng.mixer.render(256)
    assert eng.active() == ()


def test_max_voices_drops_oldest():
    m = Mixer(SR, 2, max_voices=2)
    s = prepare("a", ones(SR), SR, SR, 2)
    first = m.play(s)
    m.play(s)
    m.play(s)
    m.render(64)
    ids = [v.voice_id for v in m.active()]
    assert first not in ids and len(ids) == 2


def test_output_is_clipped():
    eng = make_engine()
    eng.add("a", ones(1000, amp=0.9), SR)
    for _ in range(3):
        eng.play("a")
    assert eng.mixer.render(128).max() <= 1.0


def test_render_is_fast_enough_for_realtime():
    """20 gleichzeitige Voices müssen deutlich schneller als Echtzeit sein."""
    eng = make_engine()
    eng.add("a", tone(5.0), SR)
    for i in range(20):
        eng.play("a", speed=0.8 + i * 0.02, loop=True)
    blocks = 200
    t0 = time.perf_counter()
    for _ in range(blocks):
        eng.mixer.render(256)
    elapsed = time.perf_counter() - t0
    realtime = blocks * 256 / SR
    assert elapsed < realtime * 0.5, f"{elapsed:.3f}s für {realtime:.3f}s Audio"


def test_load_wav_file(tmp_path):
    import soundfile as sf

    path = tmp_path / "test.wav"
    sf.write(str(path), tone(0.5, sr=44100), 44100)
    eng = make_engine()
    s = eng.load("t", path)
    assert s.name == "test.wav"
    assert s.data.shape == (SR // 2, 2)


def test_levels_and_clipping():
    eng = make_engine()
    eng.add("a", ones(4000, amp=0.5), SR)
    eng.play("a")
    eng.mixer.render(256)
    peak, clipped = eng.mixer.take_levels()
    assert peak == pytest.approx([0.5, 0.5]) and clipped == 0
    eng.play("a"); eng.play("a")
    eng.mixer.render(256)
    peak, clipped = eng.mixer.take_levels()
    assert peak[0] == pytest.approx(1.5) and clipped == 1
    assert eng.mixer.take_levels() == ([0.0, 0.0], 0)


def test_pause_resume_and_restart():
    eng = make_engine()
    eng.add("a", ones(SR), SR)
    eng.play("a", tag="k")
    eng.mixer.render(1024)
    eng.pause_tag("k", True)
    eng.mixer.render(1024)               # Abblenden, danach Stillstand
    (v,) = eng.active()
    assert v.paused
    pos = v.position
    silent = eng.mixer.render(1024)
    assert np.allclose(silent, 0.0)
    assert eng.active()[0].position == pos
    eng.pause_tag("k", False)
    block = eng.mixer.render(1024)
    assert not eng.active()[0].paused and block[-1, 0] == pytest.approx(0.25)
    assert eng.active()[0].position > pos
    eng.restart_tag("k")
    eng.mixer.render(256)
    assert eng.active()[0].position == pytest.approx(256 / SR)


def test_stop_while_paused_ends_voice():
    eng = make_engine()
    eng.add("a", ones(SR), SR)
    eng.play("a", tag="k")
    eng.pause_tag("k", True)
    eng.mixer.render(1024)
    eng.mixer.render(256)
    eng.stop_tag("k", 2.0)               # Fade-out würde nie laufen: sofort beenden
    eng.mixer.render(256)
    assert eng.active() == ()
