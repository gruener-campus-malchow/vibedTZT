import pytest

from vibedtzt import hostvolume


def fake_run_factory(outputs, log):
    def fake_run(*cmd):
        log.append(cmd)
        for prefix, out in outputs.items():
            if cmd[: len(prefix)] == prefix:
                return out
        return ""
    return fake_run


def test_pactl(monkeypatch):
    log = []
    monkeypatch.setattr(hostvolume.shutil, "which", lambda n: "/usr/bin/" + n if n == "pactl" else None)
    monkeypatch.setattr(hostvolume, "_run", fake_run_factory({
        ("pactl", "get-sink-volume"): "Volume: front-left: 45875 /  70% / -9.29 dB,   front-right: 45875 /  70% / -9.29 dB",
        ("pactl", "get-sink-mute"): "Mute: no",
        ("pactl", "get-default-sink"): "alsa_output.pci.analog-stereo\n",
    }, log))
    assert hostvolume.get_volume() == {"volume": 70, "muted": False, "backend": "pactl", "name": "alsa_output.pci.analog-stereo"}
    hostvolume.set_volume(85, True)
    assert ("pactl", "set-sink-volume", "@DEFAULT_SINK@", "85%") in log
    assert ("pactl", "set-sink-mute", "@DEFAULT_SINK@", "1") in log


def test_amixer(monkeypatch):
    log = []
    monkeypatch.setattr(hostvolume.shutil, "which", lambda n: "/usr/bin/amixer" if n == "amixer" else None)
    monkeypatch.setattr(hostvolume, "_run", fake_run_factory({
        ("amixer", "scontrols"): "Simple mixer control 'PCM',0\n",
        ("amixer", "sget"): "  Mono: Playback -1000 [80%] [-10.00dB] [on]",
    }, log))
    assert hostvolume.get_volume()["volume"] == 80
    hostvolume.set_volume(120)
    assert ("amixer", "-q", "sset", "PCM", "100%") in log


def test_no_backend(monkeypatch):
    monkeypatch.setattr(hostvolume.shutil, "which", lambda n: None)
    with pytest.raises(hostvolume.HostVolumeError):
        hostvolume.get_volume()
