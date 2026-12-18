from vibedtzt import qrwindow


def test_external_urls_for_specific_host():
    assert qrwindow.external_urls("192.168.1.20", 8000) == ["http://192.168.1.20:8000"]


def test_external_urls_skip_loopback(monkeypatch):
    monkeypatch.setattr(qrwindow, "lan_addresses", lambda: ["10.0.0.5"])
    assert qrwindow.external_urls("0.0.0.0", 8000) == ["http://10.0.0.5:8000"]


def test_lan_addresses_have_no_loopback():
    assert all(not ip.startswith("127.") and ":" not in ip for ip in qrwindow.lan_addresses())


def test_headless_only_warns(monkeypatch, caplog):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(qrwindow, "lan_addresses", lambda: ["10.0.0.5"])
    with caplog.at_level("WARNING"):
        assert qrwindow.launch("0.0.0.0", 8000) is None
    assert "http://10.0.0.5:8000" in caplog.text


def test_eye_model_states():
    m = qrwindow.EyeModel()
    m.update({"requests": 1, "error_seq": 0, "playing": 0, "peak": 0.0})
    for _ in range(30):
        m.step(0.033)
    idle = m.color
    assert m.label == "BEREIT" and idle[1] > idle[0]  # dunkles Grün
    m.update({"requests": 3, "error_seq": 0, "playing": 0, "peak": 0.0})
    m.step(0.033)
    m.step(0.033)
    assert m.color[1] > idle[1]  # Request lässt es aufglimmen
    m.update({"requests": 3, "error_seq": 0, "playing": 1, "peak": 0.5})
    for _ in range(10):
        m.step(0.033)
    assert m.label.startswith("SPIELT") and m.color[1] > 0.7 and m.shadow < 80
    m.update({"requests": 3, "error_seq": 1, "playing": 1, "peak": 0.5})
    for _ in range(5):
        m.step(0.033)
    assert m.label == "FEHLER" and m.color[0] > m.color[1]  # rot
    for _ in range(80):
        m.step(0.033)
    assert m.label != "FEHLER"
    m.update(None)
    assert m.label == "KEINE VERBINDUNG"


def test_format_client_and_system_rows():
    import time
    now = time.time()
    c = {"addr": "10.0.0.7", "agent": "Android · Chrome", "session": "Hamlet", "bank": "Akt 1",
         "last": now - 3, "seen": now - 1, "last_what": "press",
         "rtt": 12.0, "rtt_avg": 15.2, "rtt_max": 40.0, "lost": 1, "reconnects": 2}
    line = qrwindow.format_client(c, now)
    assert "Hamlet" in line and "Akt 1" in line and "12/15/40        1    2" in line and line.endswith("press")
    assert qrwindow.net_warning(c)
    sy = {"cpu_total": 20.0, "cpu_process": 5.0, "cores": 4, "load": (0.5, 0.4, 0.3),
          "mem_total": 8e9, "mem_available": 6e9, "mem_process": 120e6}
    assert qrwindow.system_detail(sy) == "5 % CPU · 120.0 MB · Last 0.5/4"
    assert qrwindow.ram_percent(sy) == 25


def test_gauge_moving_average_and_states():
    g = qrwindow.GaugeModel("CPU", 0, 100, 70, 85, avg=3)
    assert g.state == "off" and g.text == "–"
    for v in (10, 20, 90):
        g.push(v)
    assert g.value == 40 and g.state == "ok" and g.text == "40 %"
    g.push(90)
    g.push(90)
    assert g.value == 90 and g.state == "crit"
    for _ in range(40):
        g.step(0.033)
    assert g.color[0] > 0.9 and abs(g.sweep - 324) < 2  # rot, 90 % = 324° ab 12 Uhr
    q = qrwindow.GaugeModel("RAM", 0, 100, 70, 85)
    q.push(25)
    for _ in range(60):
        q.step(0.033)
    assert abs(q.sweep - 90) < 1  # 25 % = Viertelkreis bis 3 Uhr
    g.push(None)
    assert g.state == "off"


def test_sysinfo_on_linux():
    from vibedtzt import sysinfo
    m = sysinfo.CpuMeter()
    sum(range(200000))
    s = m.sample()
    assert s["cores"] >= 1
    mem = sysinfo.memory()
    assert mem["mem_process"] is None or mem["mem_process"] > 1e6


def test_dial_layout_semicircle_below_eye():
    geo = qrwindow.dial_layout(900, 700, 780, 5)
    e, cy = geo["eye"], geo["cy"]
    assert 200 < e <= 390  # höchstens halbe Fensterhöhe
    xs = [x for x, _ in geo["gauges"]]
    ys = [y for _, y in geo["gauges"]]
    assert xs == sorted(xs) and all(y > cy for y in ys)  # Halbkreis unterhalb, von links nach rechts
    assert ys[2] == max(ys)  # mittleres Auge (Pegel) ganz unten
    assert max(ys) + geo["gauge"] / 2 + 14 <= 700 and min(xs) - geo["gauge"] / 2 >= 0


def test_video_text():
    from vibedtzt.qrwindow import video_text
    assert video_text({"available": False, "target": "aus"}) == ("aus", False)
    txt, bad = video_text({"available": True, "running": True, "external": "HDMI-1", "preload_limit": 6,
                           "preload_wanted": 3, "preloaded": ["a", "b"], "session": "wayland"})
    assert txt == "Beamer · 2/3 vorgeladen · XWayland" and not bad
    assert video_text({"available": True, "running": True, "preview": True, "preload_errors": {"a": "x"}})[1]
