"""QR-Code- und Statusfenster auf dem Server.

Zeigt die Adresse für Tablets und Handys als QR-Code sowie den Zustand des
Servers (Audio-Cache, Geräte, Sessions, Bänke) und einen Beenden-Knopf.

Der Server startet dieses Modul als eigenen Prozess (``python -m vibedtzt.qrwindow``),
damit das Fenster den Server nie blockiert und sich jederzeit schließen lässt.
Ohne grafische Oberfläche (headless) gibt es nur eine Warnung im Terminal.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import socket
import subprocess
import sys

log = logging.getLogger(__name__)
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "icons")


# ------------------------------------------------------------------ Adressen

def lan_addresses() -> list[str]:
    """IPv4-Adressen dieses Rechners im lokalen Netz, die wichtigste zuerst."""
    found: list[str] = []
    # Adresse der Standardroute ermitteln (es wird nichts gesendet).
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout
        found += out.split()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    result = []
    for ip in found:
        if ":" in ip or ip.startswith("127.") or ip.startswith("169.254.") or ip in result:
            continue
        result.append(ip)
    return result


def external_urls(host: str, port: int, scheme: str = "http") -> list[str]:
    if host not in ("0.0.0.0", "::", ""):
        return [f"{scheme}://{host}:{port}"]
    return [f"{scheme}://{ip}:{port}" for ip in lan_addresses()]


# ----------------------------------------------------------- Start aus Server

def gui_available() -> tuple[bool, str]:
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False, "keine grafische Oberfläche (DISPLAY/WAYLAND_DISPLAY nicht gesetzt)"
    if importlib.util.find_spec("tkinter") is None:
        return False, "tkinter fehlt (sudo apt install python3-tk)"
    if importlib.util.find_spec("segno") is None:
        return False, "Paket segno fehlt (./install.sh erneut ausführen)"
    return True, ""


def launch(host: str, port: int, token: str | None = None, https_port: int = 0) -> subprocess.Popen | None:
    """Zeigt QR-Code- und Statusfenster in einem eigenen Prozess. Gibt None
    zurück, wenn das nicht möglich ist (dann wurde eine Warnung ausgegeben).
    Mit HTTPS zeigt der QR-Code die https-Adresse (nötig für MIDI am Handy)."""
    urls = external_urls(host, https_port, "https") if https_port else external_urls(host, port)
    if not urls:
        log.warning("Keine Netzwerkadresse gefunden – Tablets/Handys können den Server nicht erreichen. "
                    "Lokal: http://localhost:%s", port)
    ok, reason = gui_available()
    if not ok:
        log.warning("QR-/Statusfenster nicht möglich: %s. Adresse für Tablets/Handys: %s",
                    reason, " oder ".join(urls) or f"http://localhost:{port}")
        return None
    try:
        pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [pkg_root, os.environ.get("PYTHONPATH")])))
        if token:
            env["RAP_LOCAL_TOKEN"] = token  # nicht in der Prozessliste sichtbar
        return subprocess.Popen(
            [sys.executable, "-m", "vibedtzt.qrwindow", "--parent", str(os.getpid()), "--port", str(port), *urls],
            stdin=subprocess.DEVNULL, env=env,
        )
    except OSError as e:
        log.warning("QR-/Statusfenster konnte nicht gestartet werden: %s", e)
        return None


# ------------------------------------------------------------------- Fenster

def _parent_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def fmt_bytes(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n / 1e3:.0f} kB"


def level_text(level: dict) -> str:
    import math

    peak = max(level.get("peak") or [0.0])
    db = 20 * math.log10(peak) if peak > 1e-5 else None
    txt = "Stille" if db is None else f"{db:+.1f} dBFS"
    return txt + ("   ⚠ ÜBERSTEUERT" if level.get("clip") else "")


class LocalApi:
    def __init__(self, port: int, token: str):
        self.base = f"http://127.0.0.1:{port}"
        self.token = token

    def call(self, path: str, method: str = "GET") -> dict:
        import json
        import urllib.request

        req = urllib.request.Request(self.base + path, method=method,
                                     headers={"X-RAP-Local": self.token}, data=b"" if method == "POST" else None)
        with urllib.request.urlopen(req, timeout=1.5) as r:
            return json.loads(r.read() or b"{}")

    def call_json(self, path: str, body: dict) -> dict:
        import json
        import urllib.request

        req = urllib.request.Request(self.base + path, method="POST", data=json.dumps(body).encode(),
                                     headers={"X-RAP-Local": self.token, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read() or b"{}")


# ------------------------------------------------------- Magisches Auge

def _rgb(hexcolor: str) -> tuple[float, float, float]:
    h = hexcolor.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in rgb)


def _mix(a, b, t: float):
    t = max(0.0, min(1.0, t))
    return tuple(x + (y - x) * t for x, y in zip(a, b))


class EyeModel:
    """Zustand der Anzeige wie bei einer Abstimmanzeige-Röhre („magisches Auge“).

    * Ruhe: dunkles Grün, das bei jedem Request leicht aufglimmt.
    * Wiedergabe: helles Grün, der Schattenkeil schließt sich mit dem Pegel.
    * Fehler: leuchtet rot auf und klingt in etwa zwei Sekunden ab.
    * Keine Verbindung zum Server: Röhre fast dunkel.
    """

    IDLE_DIM, IDLE_GLOW = _rgb("#123f18"), _rgb("#2e7f36")
    PLAY_DIM, PLAY_GLOW = _rgb("#4fd257"), _rgb("#c4ff9e")
    ERROR = _rgb("#ff3020")
    OFF = _rgb("#1a1d1a")
    MAX_SHADOW = 100.0  # Grad, Schattenkeil bei Stille

    def __init__(self):
        self.pulse = 0.0
        self.error = 0.0
        self.level = 0.0
        self.playing = 0
        self.online = False
        self.requests: int | None = None
        self.error_seq: int | None = None
        self.color = self.OFF
        self.shadow = self.MAX_SHADOW

    def update(self, data: dict | None) -> None:
        """Neue Daten vom Server (``/api/local/eye``) oder None bei Ausfall."""
        if data is None:
            self.online = False
            return
        self.online = True
        if self.requests is not None and data["requests"] > self.requests:
            self.pulse = min(1.0, self.pulse + 0.6 + 0.1 * (data["requests"] - self.requests))
        if self.error_seq is not None and data["error_seq"] > self.error_seq:
            self.error = 1.0
        self.requests, self.error_seq = data["requests"], data["error_seq"]
        self.playing = data["playing"]
        self.level = max(float(data["peak"]), self.level * 0.6)

    def step(self, dt: float) -> None:
        """Animation um ``dt`` Sekunden weiterrechnen."""
        self.pulse *= 0.04 ** dt  # fällt in ~0,25 s auf die Hälfte
        self.error = max(0.0, self.error - dt / 2.0)
        self.level *= 0.25 ** dt
        if not self.online:
            target, shadow = self.OFF, self.MAX_SHADOW
        elif self.playing:
            lvl = min(1.0, self.level * 1.4)
            target = _mix(self.PLAY_DIM, self.PLAY_GLOW, lvl)
            shadow = 8 + (self.MAX_SHADOW - 8) * (1 - lvl) * 0.8
        else:
            target = _mix(self.IDLE_DIM, self.IDLE_GLOW, 0.15 + 0.85 * self.pulse)
            shadow = self.MAX_SHADOW - 12 * self.pulse
        if self.error > 0:
            target = _mix(target, self.ERROR, min(1.0, self.error * 1.6))
        k = min(1.0, dt * 14)
        self.color = _mix(self.color, target, k)
        self.shadow += (shadow - self.shadow) * k

    @property
    def label(self) -> str:
        if not self.online:
            return "KEINE VERBINDUNG"
        if self.error > 0:
            return "FEHLER"
        if self.playing:
            return f"SPIELT ({self.playing})"
        return "BEREIT"


class GaugeModel:
    """Kleines magisches Auge als Messinstrument (CPU, RAM, Pegel …).

    Der Leuchtsektor zeigt den Wert wie ein Zifferblatt: 0 % bei 12 Uhr, 25 % bei
    3 Uhr, 50 % bei 6 Uhr, 100 % ganzer Kreis (``sweep`` in Grad). Bis ``warn`` leuchtet
    es grün, darüber bernsteinfarben, ab ``crit`` rot. Schnell schwankende Werte
    werden über die letzten ``avg`` Messungen gemittelt (gleitender Mittelwert).
    """

    GREEN_DIM, GREEN = _rgb("#1d5a24"), _rgb("#9cf28a")
    AMBER, RED, OFF = _rgb("#ffb020"), _rgb("#ff3020"), _rgb("#1a1d1a")
    def __init__(self, name: str, lo: float, hi: float, warn: float, crit: float, unit: str = "%",
                 avg: int = 1, fmt: str = "{:.0f}", below: str | None = None):
        from collections import deque

        self.name, self.lo, self.hi, self.warn, self.crit = name, lo, hi, warn, crit
        self.unit, self.fmt, self.below = unit, fmt, below
        self.samples: deque = deque(maxlen=max(1, avg))
        self.value: float | None = None  # gemittelter Messwert
        self.color = self.OFF
        self.sweep = 0.0  # leuchtender Bereich in Grad ab 12 Uhr im Uhrzeigersinn
        self._drawn: tuple | None = None

    def push(self, value: float | None) -> None:
        if value is None:
            self.samples.clear()
            self.value = None
            return
        self.samples.append(float(value))
        self.value = sum(self.samples) / len(self.samples)

    @property
    def fraction(self) -> float:
        if self.value is None:
            return 0.0
        return max(0.0, min(1.0, (self.value - self.lo) / (self.hi - self.lo)))

    @property
    def state(self) -> str:
        if self.value is None:
            return "off"
        return "crit" if self.value >= self.crit else "warn" if self.value >= self.warn else "ok"

    @property
    def text(self) -> str:
        if self.value is None:
            return "–"
        if self.below is not None and self.value <= self.lo:
            return self.below
        return self.fmt.format(self.value) + (" " + self.unit if self.unit else "")

    def step(self, dt: float) -> None:
        f, st = self.fraction, self.state
        if st == "off":
            target = self.OFF
        elif st == "crit":
            target = self.RED
        elif st == "warn":
            target = self.AMBER
        else:
            target = _mix(self.GREEN_DIM, self.GREEN, 0.25 + 0.75 * f)
        k = min(1.0, dt * 8)
        self.color = _mix(self.color, target, k)
        self.sweep += (360.0 * f - self.sweep) * k

    def needs_redraw(self) -> bool:
        key = (_hex(self.color), round(self.sweep))
        if key == self._drawn:
            return False
        self._drawn = key
        return True


def level_db(peak: float) -> float:
    import math

    return 20 * math.log10(peak) if peak > 1e-6 else -120.0


def draw_eye(canvas, model, size: int, x0: float = 0, y0: float = 0, tag: str = "eye") -> None:
    """Zeichnet ein magisches Auge (Durchmesser ``size``) bei ``x0``/``y0`` auf ``canvas``.
    Eine vorherige Zeichnung mit demselben ``tag`` wird ersetzt."""
    c = canvas
    c.delete(tag)
    kw = {"tags": (tag,)}
    ring = max(3, size // 28)
    m = ring + (2 if size >= 100 else 1)
    c.create_oval(x0 + m, y0 + m, x0 + size - m, y0 + size - m, fill="#0a0a08", outline="#8a6a3a", width=ring, **kw)
    c.create_oval(x0 + m + ring, y0 + m + ring, x0 + size - m - ring, y0 + size - m - ring,
                  outline="#c89b55", width=1, **kw)
    base = model.color
    r0 = size / 2 - m - ring - (4 if size >= 100 else 1)
    cx, cy = x0 + size / 2, y0 + size / 2
    box = (cx - r0, cy - r0, cx + r0, cy + r0)
    # Leuchtschirm mit Verlauf: außen dunkler, innen heller
    steps = 8 if size < 200 else 16
    for i in range(steps):
        t = i / (steps - 1)
        r = r0 * (1 - 0.55 * t)
        col = _mix(_mix(base, (0, 0, 0), 0.45), base, t ** 0.7)
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=_hex(col), outline="", **kw)
    # Leuchtstreifen (Fächer) wie bei der EM34
    for ang in range(0, 360, 30 if size >= 100 else 45):
        c.create_arc(*box, start=ang, extent=2 if size < 300 else 1.2, style="pieslice",
                     fill=_hex(_mix(base, (1, 1, 1), 0.18)), outline="", **kw)
    sweep = getattr(model, "sweep", None)
    if sweep is not None:
        # Messinstrument wie ein Zifferblatt: leuchtet ab 12 Uhr im Uhrzeigersinn,
        # 25 % = 3 Uhr, 50 % = 6 Uhr … Der Rest ist dunkel.
        dark = 360 - sweep
        if dark >= 359.5:
            c.create_oval(*box, fill="#070a07", outline="", **kw)
        elif dark > 0.5:
            c.create_arc(*box, start=90, extent=dark, style="pieslice", fill="#070a07", outline="", **kw)
        # Nullmarke bei 12 Uhr
        c.create_line(cx, cy - r0, cx, cy - r0 * 0.62, fill="#c89b55", width=max(1, size // 40), **kw)
    else:
        # Schattenkeil oben, schließt sich mit dem Wert
        ext = model.shadow
        if ext > 0.5:
            c.create_arc(*box, start=90 - ext / 2, extent=ext, style="pieslice", fill="#070a07", outline="", **kw)
    # Mittelkappe
    rc = r0 * 0.33
    c.create_oval(cx - rc, cy - rc, cx + rc, cy + rc, fill="#141210", outline="#3a2f22", width=2, **kw)
    c.create_oval(cx - rc * 0.45, cy - rc * 0.6, cx - rc * 0.05, cy - rc * 0.25, fill="#2b251d", outline="", **kw)


def dial_layout(width: float, height: float, window_height: float, n: int) -> dict:
    """Maße für das große Auge (Ziel: halbe Fensterhöhe) und ``n`` kleine Augen im
    Halbkreis darunter (von links nach rechts, das mittlere ganz unten)."""
    import math

    gauge = max(44.0, min(84.0, window_height * 0.085))
    label = 14  # Beschriftung über und Wert unter einem kleinen Auge
    gap = 10
    pad = 6
    # Höhe: Auge + Abstand + kleines Auge mit Beschriftung darunter
    by_height = height - 2 * pad - gap - gauge - 2 * label
    angles = [200 + i * 140 / max(1, n - 1) for i in range(n)]  # 200° … 340°
    spread = max(abs(math.cos(math.radians(a))) for a in angles)
    # Breite: äußere kleine Augen dürfen nicht über den Rand ragen
    by_width = (width / 2 - gauge / 2 - pad) / spread * 2 - 2 * (gap + gauge / 2 + label)
    eye = max(100.0, min(window_height * 0.5, by_height, by_width))
    radius = eye / 2 + gap + gauge / 2 + label
    cx = width / 2
    total = eye / 2 + radius + gauge / 2 + label
    cy = pad + eye / 2 + max(0.0, (height - 2 * pad - total - eye / 2) / 2)
    pos = [(cx + radius * math.cos(math.radians(a)), cy - radius * math.sin(math.radians(a))) for a in angles]
    return {"eye": eye, "gauge": gauge, "cx": cx, "cy": cy, "radius": radius, "gauges": pos}


# ------------------------------------------------------------------- Fenster

def _ago(t: float, now: float) -> str:
    d = max(0, int(now - t))
    if d < 60:
        return f"{d} s"
    if d < 3600:
        return f"{d // 60} min"
    return f"{d // 3600} h"


def format_client(c: dict, now: float) -> str:
    import time as _time

    last = _time.strftime("%H:%M:%S", _time.localtime(c["last"]))
    stale = "  ! still" if now - c.get("seen", c["last"]) > 15 else ""
    return (f"{c['addr']:<15} {c['agent'][:16]:<16} {(c['session'] or '-')[:12]:<12} "
            f"{(c['bank'] or '-')[:10]:<10} {format_net(c):<12} {c.get('lost', 0):>4} {c.get('reconnects', 0):>4}  "
            f"{last} {c['last_what'][:22]}{stale}")


def format_net(c: dict) -> str:
    """Ping-Laufzeit 'aktuell/Mittel/Maximum' in ms."""
    if c.get("rtt") is None:
        return "-"
    return f"{c['rtt']:.0f}/{c['rtt_avg']:.0f}/{c['rtt_max']:.0f}"


def net_warning(c: dict) -> bool:
    """Schlechte Verbindung: hohe Laufzeit, verlorene Pings oder Abbrüche."""
    return (c.get("rtt") or 0) > 150 or (c.get("rtt_max") or 0) > 500 or bool(c.get("lost"))


def system_detail(sy: dict) -> str:
    """Zusatzangaben zum Serverprozess: CPU, Speicher, Swap und Systemlast."""
    parts = []
    if sy.get("cpu_process") is not None:
        parts.append(f"{sy['cpu_process']:.0f} % CPU")
    if sy.get("mem_process"):
        parts.append(fmt_bytes(sy["mem_process"]))
    if sy.get("swap_used"):
        parts.append(f"Swap {fmt_bytes(sy['swap_used'])}")
    if sy.get("load"):
        parts.append(f"Last {sy['load'][0]:.1f}/{sy.get('cores', 1)}")
    return " · ".join(parts) or "?"


def midi_text(m: dict) -> tuple[str, bool]:
    """Kurzer MIDI-Zustand für das Statusfenster und ob er als Problem gilt."""
    from .midi import describe

    if not m.get("available"):
        return ("aus" if not m.get("error") else "nicht verfügbar"), False
    ports = m.get("ports") or []
    txt = f"{len(ports)} Gerät(e)" if ports else "kein Gerät"
    if m.get("last"):
        txt += " · zuletzt " + describe(m["last"]["key"])
    return txt, bool(m.get("error"))


def video_text(v: dict) -> tuple[str, bool]:
    """Kurzer Video-Zustand: Ausgabeziel und vorgeladene Knöpfe."""
    if not v.get("available"):
        return ("aus" if v.get("target") == "aus" else "mpv fehlt"), False
    target = "Beamer" if v.get("external") else ("Vorschau" if v.get("preview") else "Fenster")
    txt = target
    if v.get("preload_limit"):
        txt += f" · {len(v.get('preloaded') or [])}/{v.get('preload_wanted', 0)} vorgeladen"
    if v.get("session") == "wayland":
        txt += " · XWayland"
    errs = v.get("preload_errors") or {}
    return txt, bool(v.get("error") or errs or not v.get("running"))


def ram_percent(sy: dict) -> float | None:
    total, avail = sy.get("mem_total"), sy.get("mem_available")
    return 100 * (1 - avail / total) if total and avail is not None else None


CLIENT_HEADER = (f"{'ADRESSE':<15} {'GERÄT':<16} {'SESSION':<12} {'BANK':<10} "
                 f"{'PING ms':<12} {'VERL':>4} {'NEU':>4}  LETZTER REQUEST")
CLIENT_LEGEND = ("PING: aktuell/Mittel/Maximum · VERL: Pings ohne Antwort · "
                 "NEU: Neuverbindungen · rot = langsam oder still")


def format_error(e: dict) -> str:
    import time as _time

    return f"{_time.strftime('%H:%M:%S', _time.localtime(e['t']))}  {e['source']}: {e['message']}"


def show(urls: list[str], parent: int | None = None, port: int | None = None, token: str | None = None) -> int:
    import segno
    import threading
    import time
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import messagebox

    try:
        root = tk.Tk()
    except tk.TclError as e:
        print(f"WARNING: QR-/Statusfenster nicht möglich ({e}). Adresse: {urls[0] if urls else '-'}", file=sys.stderr)
        return 2

    # Retro-Look: Nussbaum-Gehäuse, Bernstein-Skala, Messing
    BG, PANEL, FG, MUTED = "#1d1610", "#2a2018", "#ffb547", "#b48a58"
    RED, PAPER, BRASS, WARN = "#ff5a3c", "#efe3c4", "#8a6a3a", "#ffd27a"
    families = set(tkfont.families(root))
    mono = next((f for f in ("DejaVu Sans Mono", "Liberation Mono", "Ubuntu Mono", "Courier New") if f in families),
                "TkFixedFont")
    F = lambda size, *style: (mono, size, *style)  # noqa: E731
    root.title("vibedTZT")
    root.configure(bg=BG)
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    w, h = min(1280, int(sw * 0.92)), min(780, int(sh * 0.88))
    root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
    root.minsize(900, 560)
    root.attributes("-topmost", True)
    root.after(3000, lambda: root.attributes("-topmost", root.attributes("-fullscreen")))
    root.option_add("*Font", F(10))

    def panel(parent_, title: str) -> tk.Frame:
        outer = tk.Frame(parent_, bg=PANEL, highlightbackground=BRASS, highlightthickness=2, bd=0)
        tk.Label(outer, text=title.upper(), bg=PANEL, fg=MUTED, font=F(9, "bold"), anchor="w").pack(fill="x", padx=8, pady=(5, 2))
        return outer

    def retro_button(parent_, text, command, danger=False) -> tk.Button:
        return tk.Button(parent_, text=text, command=command, font=F(10, "bold"),
                         bg="#5a1a12" if danger else "#3a2d20", fg="#ffd9a0" if danger else FG,
                         activebackground="#7a2418" if danger else "#4a3a29", activeforeground="#fff1d6",
                         relief="raised", bd=3, highlightthickness=0, padx=8, pady=3, cursor="hand2")

    def listbox(parent_, title: str, height: int, header: str | None = None, legend: str | None = None,
                width: int = 0, expand: bool = True) -> tk.Listbox:
        p = panel(parent_, title)
        p.pack(fill="both", expand=expand, pady=(0, 8))
        if header:
            tk.Label(p, text=header, bg=PANEL, fg=MUTED, font=F(9), anchor="w").pack(fill="x", padx=10)
        fr = tk.Frame(p, bg=PANEL)
        fr.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        lb = tk.Listbox(fr, height=height, width=width, activestyle="none", highlightthickness=1,
                        highlightbackground="#000", relief="sunken", bd=2, bg="#0e0b08", fg=FG,
                        selectbackground="#4a3a29", selectforeground="#fff1d6", font=F(9))
        sb = tk.Scrollbar(fr, command=lb.yview, bg="#3a2d20", troughcolor="#0e0b08", activebackground="#4a3a29")
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        if legend:
            tk.Label(p, text=legend, bg=PANEL, fg=MUTED, font=F(8), anchor="w").pack(fill="x", padx=10, pady=(0, 6))
        return lb

    # Aufbau: links Logo, QR-Code, Zustand und Bänke; in der Mitte das große Auge
    # mit den kleinen Augen im Kreis darum; rechts Fehler, Dateien und Knöpfe;
    # unten (unter Mitte und rechts) die verbundenen Geräte.
    # Feste Breiten: wechselnde Texte dürfen das Layout nicht verschieben
    LEFT_W, RIGHT_W = 330, 300
    left = tk.Frame(root, bg=BG, width=LEFT_W)
    left.grid(row=0, column=0, rowspan=2, sticky="ns", padx=(12, 6), pady=10)
    left.pack_propagate(False)
    center = tk.Frame(root, bg=BG)
    center.grid(row=0, column=1, sticky="nsew", pady=(10, 0))
    # Eigener Textbereich am oberen Rand für Zustand und letzten Fehler des großen Auges
    strip = tk.Frame(center, bg=PANEL, highlightbackground=BRASS, highlightthickness=2, height=48)
    strip.pack(fill="x", padx=6)
    strip.pack_propagate(False)
    eye_label = tk.Label(strip, text="…", bg=PANEL, fg=FG, font=F(14, "bold"), width=18, anchor="w")
    eye_label.pack(side="left", padx=(10, 6))
    eye_error = tk.Label(strip, text="", bg=PANEL, fg=MUTED, font=F(8), anchor="w", justify="left")
    eye_error.pack(side="left", fill="both", expand=True, padx=(0, 8))
    strip.bind("<Configure>", lambda e: eye_error.configure(wraplength=max(100, e.width - 260)))
    dial = tk.Canvas(center, bg=BG, highlightthickness=0)
    dial.pack(fill="both", expand=True)
    right = tk.Frame(root, bg=BG, width=RIGHT_W)
    right.grid(row=0, column=2, sticky="ns", padx=(6, 12), pady=10)
    right.pack_propagate(False)
    bottom = tk.Frame(root, bg=BG)
    bottom.grid(row=1, column=1, columnspan=2, sticky="nsew", padx=(6, 12), pady=(0, 2))
    root.columnconfigure(1, weight=1)
    root.rowconfigure(0, weight=1)

    # --- links -----------------------------------------------------------------
    head = tk.Frame(left, bg=BG)
    head.pack(fill="x", pady=(0, 8))
    try:
        icons = [tk.PhotoImage(file=os.path.join(ICON_DIR, name)) for name in ("icon-192.png", "logo-64.png")]
        root.iconphoto(True, *icons)
        logo = tk.PhotoImage(file=os.path.join(ICON_DIR, "logo-40.png"))
        tk.Label(head, image=logo, bg=BG).pack(side="left", padx=(0, 10))
        root._rap_images = icons + [logo]  # Referenzen halten, sonst räumt Tk die Bilder ab
    except tk.TclError:
        pass
    titles = tk.Frame(head, bg=BG)
    titles.pack(side="left")
    tk.Label(titles, text="vibedTZT", bg=BG, fg=FG, font=F(18, "bold")).pack(anchor="w")
    tk.Label(titles, text="SOUND UND VIDEO FÜRS THEATER", bg=BG, fg=MUTED, font=F(8)).pack(anchor="w")

    # Video-Vorschau (nur ohne zweiten Bildschirm): mpv zeichnet in diese Fläche
    VW, VH = LEFT_W - 24, (LEFT_W - 24) * 9 // 16
    vidp = panel(left, "Video (kein zweiter Bildschirm)")
    video_area = tk.Frame(vidp, bg="black", width=VW, height=VH)
    video_area.pack(padx=8, pady=(0, 8))
    video_state = {"shown": False, "rect": None, "pending": None}

    qrp = panel(left, "Scannen mit Tablet/Handy")
    qrp.pack(fill="x", pady=(0, 8))
    qrrow = tk.Frame(qrp, bg=PANEL)
    qrrow.pack(fill="x", padx=8, pady=(0, 8))
    canvas = tk.Canvas(qrrow, bg=PAPER, highlightthickness=0)
    canvas.pack(side="left")
    qrtext = tk.Frame(qrrow, bg=PANEL)
    qrtext.pack(side="left", fill="both", expand=True, padx=(8, 0))
    url_label = tk.Label(qrtext, bg=PANEL, fg=FG, font=F(9, "bold"), wraplength=170, justify="left", anchor="w")
    url_label.pack(fill="x")
    tk.Label(qrtext, text="Gerät muss im selben WLAN sein.", bg=PANEL, fg=MUTED, font=F(8),
             wraplength=150, justify="left", anchor="w").pack(fill="x", pady=(4, 0))

    def draw(url: str) -> None:
        qr = segno.make(url, error="m")
        size = qr.symbol_size(scale=1, border=3)[0]
        cell = max(2, 120 // size)
        canvas.configure(width=size * cell, height=size * cell)
        canvas.delete("all")
        for y, row in enumerate(qr.matrix_iter(scale=1, border=3)):
            for x, dark in enumerate(row):
                if dark:
                    canvas.create_rectangle(x * cell, y * cell, (x + 1) * cell, (y + 1) * cell, fill="black", outline="black")
        url_label.configure(text=url)

    if urls:
        draw(urls[0])
    else:
        url_label.configure(text="Keine Netzwerkadresse gefunden", fg=RED)
    if len(urls) > 1:
        frame = tk.Frame(qrtext, bg=PANEL)
        frame.pack(fill="x", pady=(4, 0))
        for u in urls:
            tk.Button(frame, text=u.split("//", 1)[1], command=lambda u=u: draw(u), font=F(8), bg="#3a2d20", fg=FG,
                      activebackground="#4a3a29", activeforeground=FG, relief="raised", bd=2).pack(fill="x", pady=1)

    infop = panel(left, "Zustand")
    infop.pack(fill="x", pady=(0, 8))
    rows: dict[str, tk.Label] = {}
    info = tk.Frame(infop, bg=PANEL)
    info.pack(fill="x", padx=8, pady=(0, 6))
    fields = [("session", "Session"), ("clients", "Geräte"), ("voices", "Sounds"), ("audio", "Audio"),
              ("midi", "MIDI"), ("video", "Video"), ("system", "System"), ("cache", "Cache"), ("uptime", "Laufzeit")]
    for i, (key, title) in enumerate(fields):
        tk.Label(info, text=title, bg=PANEL, fg=MUTED, anchor="nw").grid(row=i, column=0, sticky="nw", padx=(0, 8))
        rows[key] = tk.Label(info, text="…", bg=PANEL, fg=FG, font=F(9, "bold"), anchor="w",
                             width=30, justify="left")
        rows[key].grid(row=i, column=1, sticky="w")

    # --- rechts ----------------------------------------------------------------
    errors_lb = listbox(right, "Fehlerprotokoll (neueste oben)", 4, width=34)
    banks_lb = listbox(right, "Bänke (Knöpfe · Geräte · laufend)", 3, width=34)
    files_lb = listbox(right, "Gecachte Dateien", 3, width=34)
    buttons = tk.Frame(right, bg=BG)
    buttons.pack(fill="x")

    # --- unten: Geräte ---------------------------------------------------------
    clients_lb = listbox(bottom, "Verbundene Geräte", 4, CLIENT_HEADER, CLIENT_LEGEND, width=96, expand=False)

    # --- Mitte: großes Auge, kleine Augen im Kreis -----------------------------
    model = EyeModel()
    # Reihenfolge im Halbkreis von links nach rechts, der Pegel in der Mitte (ganz unten)
    gauges = {
        "dsp": GaugeModel("Mixer", 0, 100, 50, 70, avg=5),  # Spitzenlast, 5 s Mittel
        "cpu": GaugeModel("CPU", 0, 100, 70, 85, avg=5),
        "level": GaugeModel("Pegel", -60, 0, -6, -0.5, "dB", avg=5, below="Stille"),  # 0,5 s Mittel
        "ram": GaugeModel("RAM", 0, 100, 80, 90),
        "temp": GaugeModel("Temp.", 30, 100, 75, 85, "°C"),
    }
    geo: dict = {}

    def layout(_event=None) -> None:
        cw, ch = dial.winfo_width(), dial.winfo_height()
        if cw < 50 or ch < 50:
            return
        geo.clear()
        geo.update(dial_layout(cw, ch, root.winfo_height(), len(gauges)))
        dial.delete("all")
        g = geo["gauge"]
        for (key, gm), (x, y) in zip(gauges.items(), geo["gauges"]):
            dial.create_text(x, y - g / 2 - 9, text=gm.name.upper(), fill=MUTED, font=F(8), tags=("static",))
            dial.create_text(x, y + g / 2 + 9, text="–", fill=FG, font=F(9, "bold"), tags=(f"val-{key}",))
            gm._drawn = None
        model_drawn[0] = None

    model_drawn: list = [None]
    dial.bind("<Configure>", layout)

    fullscreen = {"on": False}

    def toggle_fullscreen(_event=None) -> None:
        fullscreen["on"] = not fullscreen["on"]
        root.attributes("-fullscreen", fullscreen["on"])
        root.attributes("-topmost", fullscreen["on"])  # verdeckt im Vollbild alle anderen Fenster und Leisten
        fs_button.configure(text="Vollbild beenden" if fullscreen["on"] else "Vollbild")

    def escape(_event=None) -> None:
        if fullscreen["on"]:
            toggle_fullscreen()
        else:
            close()

    def fill(lb: tk.Listbox, items: list[str], colors: list[str] | None = None) -> None:
        if list(lb.get(0, "end")) != items:
            top = lb.yview()[0]
            lb.delete(0, "end")
            for i, it in enumerate(items):
                lb.insert("end", it)
                if colors and colors[i]:
                    lb.itemconfigure(i, fg=colors[i])
            lb.yview_moveto(top)

    api = LocalApi(port, token) if port and token else None

    def refresh() -> None:
        if api is None:
            rows["session"].configure(text="(nicht verfügbar)")
            return
        try:
            st = api.call("/api/local/status")
        except Exception:
            rows["session"].configure(text="Server antwortet nicht", fg=RED)
            root.after(2000, refresh)
            return
        now = time.time()
        rows["session"].configure(text=st["active_session"] or "– keine –", fg=FG)
        rows["clients"].configure(text=str(st["clients"]))
        rows["cache"].configure(text=f"{fmt_bytes(st['cache_bytes'])} · {len(st['cached_files'])} Datei(en)")
        rows["voices"].configure(text=str(st["voices"]))
        lat = st.get("output_latency")
        xr = st.get("xruns", 0)
        rows["audio"].configure(text=(f"{lat * 1000:.0f} ms Latenz" if lat else "Latenz ?") + f" · {xr} Aussetzer",
                                fg=RED if xr else FG)
        up = int(st.get("uptime", 0))
        rows["uptime"].configure(text=f"{up // 3600}:{up // 60 % 60:02d}:{up % 60:02d} · {st.get('requests', 0)} Req.")
        text, bad = midi_text(st.get("midi") or {})
        rows["midi"].configure(text=text, fg=RED if bad else FG)
        update_video(st.get("video") or {})
        text, bad = video_text(st.get("video") or {})
        rows["video"].configure(text=text, fg=RED if bad else FG)
        sy = st.get("system") or {}
        rows["system"].configure(text=system_detail(sy))
        gauges["dsp"].push(sy.get("dsp_peak"))
        gauges["cpu"].push(sy.get("cpu_total"))
        gauges["ram"].push(ram_percent(sy))
        gauges["temp"].push(sy.get("temperature"))
        clients = st.get("client_list", [])
        fill(clients_lb, [format_client(c, now) for c in clients],
             [RED if now - c.get("seen", c["last"]) > 15 or net_warning(c) else "" for c in clients])
        fill(banks_lb, [f"{b['name'][:12]:<12} {b['buttons']:>2} Kn · {b['viewers']} Ger · {b['playing']} ▶"
                        for b in st["banks"]])
        errs = list(reversed(st.get("errors", [])))
        fill(errors_lb, [format_error(e) for e in errs] or ["– keine Fehler –"])
        load_errs = st.get("load_errors") or {}
        fill(files_lb, [f + ("  ⚠ nicht ladbar" if f in load_errs else "") for f in st["cached_files"]]
             + [f"{f}  ⚠ nicht ladbar" for f in load_errs if f not in st["cached_files"]])
        root.after(1000, refresh)

    # --- Abfrage in eigenem Thread, Animation im Tk-Takt -----------------------
    latest: dict = {"data": None, "new": False}
    stop = threading.Event()

    def poll() -> None:
        while not stop.is_set():
            try:
                latest["data"] = api.call("/api/local/eye") if api else None
            except Exception:
                latest["data"] = None
            latest["new"] = True
            stop.wait(0.1)

    threading.Thread(target=poll, daemon=True).start()
    last_tick = [time.monotonic()]

    def animate() -> None:
        now = time.monotonic()
        dt, last_tick[0] = now - last_tick[0], now
        if latest["new"]:
            latest["new"] = False
            data = latest["data"]
            model.update(data)
            gauges["level"].push(level_db(data["peak"]) if data else None)
            if data and data.get("last_error"):
                txt = "Zuletzt: " + format_error(data["last_error"])
                if eye_error.cget("text") != txt:
                    eye_error.configure(text=txt)
        model.step(dt)
        if geo:
            key = (_hex(model.color), round(model.shadow))
            if key != model_drawn[0]:
                model_drawn[0] = key
                e = geo["eye"]
                draw_eye(dial, model, int(e), geo["cx"] - e / 2, geo["cy"] - e / 2, tag="big")
            col = RED if model.error > 0 or not model.online else FG
            if eye_label.cget("text") != model.label or eye_label.cget("fg") != col:
                eye_label.configure(text=model.label, fg=col)
            g = geo["gauge"]
            for (k, gm), (x, y) in zip(gauges.items(), geo["gauges"]):
                gm.step(dt)
                if gm.needs_redraw():
                    draw_eye(dial, gm, int(g), x - g / 2, y - g / 2, tag=f"g-{k}")
                dial.itemconfigure(f"val-{k}", text=gm.text, fill={"crit": RED, "warn": WARN}.get(gm.state, FG))
        root.after(33, animate)

    def update_video(v: dict) -> None:
        """Vorschaufläche zeigen, wenn Video verfügbar ist und kein zweiter Bildschirm hängt."""
        show_it = bool(v.get("available")) and not v.get("external")
        if show_it and not video_state["shown"]:
            vidp.pack(fill="x", pady=(0, 8), before=qrp)
            video_state["shown"] = True
        elif not show_it and video_state["shown"]:
            vidp.pack_forget()
            video_state["shown"] = False
        if show_it:
            report_preview()

    def report_preview() -> None:
        """Meldet dem Server, wo die Vorschaufläche auf dem Bildschirm liegt."""
        if not api or not video_state["shown"] or not video_area.winfo_ismapped():
            return
        rect = (video_area.winfo_rootx(), video_area.winfo_rooty(),
                video_area.winfo_width(), video_area.winfo_height())
        if rect == video_state["rect"] or rect[2] < 16:
            return
        try:
            api.call_json("/api/local/video-target",
                          {"x": rect[0], "y": rect[1], "width": rect[2], "height": rect[3]})
            video_state["rect"] = rect
        except Exception:
            pass

    def on_root_configure(_event=None) -> None:
        # Fenster verschoben oder Größe geändert: Position kurz danach neu melden
        if video_state["pending"]:
            root.after_cancel(video_state["pending"])
        video_state["pending"] = root.after(600, report_preview)

    root.bind("<Configure>", on_root_configure, add="+")

    def close() -> None:
        if api and video_state["rect"] is not None:
            try:
                api.call_json("/api/local/video-target", {})
            except Exception:
                pass
        root.destroy()

    def quit_server() -> None:
        if not messagebox.askyesno("Server beenden",
                                   "Den Audio-Server wirklich beenden?\nAlle Sounds verstummen, Tablets und Handys verlieren die Verbindung.",
                                   icon="warning", parent=root):
            return
        try:
            if api:
                api.call("/api/local/shutdown", "POST")
        except Exception as e:
            messagebox.showerror("Fehler", f"Beenden fehlgeschlagen: {e}", parent=root)
            return
        root.destroy()

    fs_button = retro_button(buttons, "Vollbild", toggle_fullscreen)
    fs_button.pack(fill="x", pady=(0, 6))
    row2 = tk.Frame(buttons, bg=BG)
    row2.pack(fill="x")
    retro_button(row2, "Server beenden", quit_server, danger=True).pack(side="left")
    retro_button(row2, "Schließen", close).pack(side="right")
    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Escape>", escape)
    root.bind("<F11>", toggle_fullscreen)

    if parent:
        def watch():
            if not _parent_alive(parent):
                root.destroy()
            else:
                root.after(2000, watch)
        root.after(2000, watch)

    root.after(300, refresh)
    root.after(50, animate)
    try:
        root.mainloop()
    finally:
        stop.set()
    return 0


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m vibedtzt.qrwindow")
    ap.add_argument("--parent", type=int, default=None, help="Fenster schließen, wenn dieser Prozess endet")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("urls", nargs="*")
    args = ap.parse_args()
    urls = args.urls or external_urls("0.0.0.0", args.port)
    sys.exit(show(urls, args.parent, args.port, os.environ.get("RAP_LOCAL_TOKEN")))


if __name__ == "__main__":
    main()
