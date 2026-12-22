"""Live-Ebene: Kamera, Capture-Karte oder Netzwerk-Stream über dem laufenden Video.

mpv mischt die Live-Quelle als zweite Videospur mit einem ffmpeg-Filtergraphen
(``lavfi-complex``) in das gerade sichtbare Videofenster. Läuft kein Video, liegt die
Ebene über einer schwarzen Fläche. Dieses Modul baut Quell-Adresse und Filtergraph.
"""
from __future__ import annotations

import re
from pathlib import Path

TEST_SOURCE = "av://lavfi:testsrc2=s=1280x720:r=25"
BLACK_BASE = "av://lavfi:color=c=black:s=1920x1080:r=25"

MODES = {
    "screen": "Aufhellen (Schwarz wird durchsichtig)",
    "lighten": "Nur hellere Stellen",
    "add": "Addieren",
    "multiply": "Multiplizieren (Weiß wird durchsichtig)",
    "difference": "Differenz",
    "over": "Vollbild darüber",
    "pip": "Bild im Bild",
    "key": "Farbe ausstanzen (Chroma-Key)",
}
BLEND_MODES = {"screen": "screen", "lighten": "lighten", "add": "addition", "multiply": "multiply",
               "difference": "difference"}
CORNERS = {
    "tr": ("W-w-W*0.03", "H*0.03"), "tl": ("W*0.03", "H*0.03"),
    "br": ("W-w-W*0.03", "H-h-H*0.03"), "bl": ("W*0.03", "H-h-H*0.03"),
    "c": ("(W-w)/2", "(H-h)/2"),
}


def source_url(source: str) -> str:
    """Eingabe im Editor -> Adresse für mpv."""
    s = (source or "").strip()
    if not s:
        raise ValueError("Keine Live-Quelle eingetragen")
    if s.lower() in ("test", "testbild"):
        return TEST_SOURCE
    if s.startswith("/dev/video"):
        return f"av://v4l2:{s}"
    if "://" in s:
        return s
    raise ValueError(f"Unbekannte Live-Quelle „{s}“ (erwartet /dev/videoN, srt://…, udp://…, rtsp://… oder test)")


def source_graph(source: str) -> str | None:
    """Quelle als ffmpeg-Quellfilter direkt im Filtergraphen (statt als zweite Spur).

    Eine zweite Spur würde mpv beim Loopen des Videos darunter mit zurückspulen; Kamera
    und Testbild lassen sich nicht spulen und wären danach verschwunden. Im Graphen
    laufen sie unabhängig weiter. Netzwerk-Streams bleiben eine Spur (None)."""
    s = (source or "").strip()
    if s.lower() in ("test", "testbild"):
        return "testsrc2=s=1280x720:r=25"
    if re.fullmatch(r"/dev/video\d+", s):
        return f"movie={s}:f=v4l2"
    return None


def file_source(path: str, loop: bool = True, speed: float = 1.0) -> str:
    """Videodatei als Quellfilter: loopt unabhängig vom Video darunter. Ohne Loop bleibt
    das letzte Bild stehen (sonst endete mit ``shortest=1`` auch das Video darunter).
    ``path`` darf keine Sonderzeichen enthalten (Verweis im Cache verwenden)."""
    sp = max(0.1, min(4.0, float(speed or 1.0)))
    pts = "N/FRAME_RATE/TB" if sp == 1 else f"N/FRAME_RATE/TB/{sp:.4f}"
    tail = "" if loop else ",tpad=stop=-1:stop_mode=clone"
    return f"movie={path}:loop={0 if loop else 1},setpts={pts}{tail}"


def image_source(path: str, size: tuple[int, int], corner: bool = False) -> str:
    """Bild als endloser Quellfilter, unverzerrt eingepasst in ``size`` (Größe des Videos
    darunter); der Rand ist durchsichtig. ``corner``: unten rechts statt mittig anlegen."""
    from .images import STREAM
    return f"movie={path},{fit_filter(size, corner)},{STREAM}"


def fit_filter(size: tuple[int, int], corner: bool = False) -> str:
    w, h = size
    x, y = ("ow-iw", "oh-ih") if corner else ("(ow-iw)/2", "(oh-ih)/2")
    return (f"format=rgba,scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:{x}:{y}:color=black@0,setsar=1")


def graph(cfg, base: str = "vid1", live: str = "vid2", src: str | None = None,
          alpha: bool = False) -> str:
    """Filtergraph für ``lavfi-complex``. ``cfg`` ist ein Knopf (Button) mit live_*-Feldern.
    ``src``: Quellfilter im Graphen statt der Spur ``live``.
    ``alpha``: Quelle hat Transparenz (Bild) – auch die Mischmodi lassen dort A unverändert.
    ``shortest=1``: endet das Video darunter, endet auch die Mischung (sonst liefe sie ewig)."""
    op = max(0.0, min(1.0, float(cfg.live_opacity)))
    pre = (f"{src}," if src else f"[{live}]") + ("hflip," if cfg.live_mirror else "") + "format=yuva420p[l0];"
    mode = cfg.live_mode
    if mode == "pip":
        s = max(0.05, min(1.0, float(cfg.live_size)))
        x, y = CORNERS.get(cfg.live_corner, CORNERS["br"])
        return (pre + f"[l0][{base}]scale2ref=w='trunc(main_w*{s:.3f}/2)*2':h='trunc(main_w*{s:.3f}*ih/iw/2)*2'[l1][b];"
                f"[l1]colorchannelmixer=aa={op:.3f}[l2];[b][l2]overlay=x='{x}':y='{y}':format=auto:shortest=1,format=yuv420p[vo]")
    if mode in ("over", "key"):
        key = ""
        if mode == "key":
            col = cfg.live_key.lstrip("#")
            sim = max(0.01, min(1.0, float(cfg.live_similarity)))
            key = f"chromakey=0x{col}:{sim:.3f}:0.08,"
        return (pre + f"[l0][{base}]scale2ref[l1][b];[l1]{key}colorchannelmixer=aa={op:.3f}[l2];"
                f"[b][l2]overlay=0:0:format=auto:shortest=1,format=yuv420p[vo]")
    blend = BLEND_MODES.get(mode, "screen")
    # Mischen in RGB, damit Aufhellen/Multiplizieren auch farblich stimmen
    if alpha:
        return (pre + f"[l0][{base}]scale2ref[l1][b];[l1]format=yuva420p,split[c][m];[m]alphaextract[al];[c]format=gbrp[l2];"
                f"[b]format=gbrp,split[b2][b3];[b2][l2]blend=all_mode={blend}:all_opacity={op:.3f}:shortest=1,"
                f"format=gbrap[mx];[mx][al]alphamerge[ma];"
                f"[b3][ma]overlay=0:0:format=gbrp:shortest=1,format=yuv420p[vo]")
    return (pre + f"[l0][{base}]scale2ref[l1][b];[l1]format=gbrp[l2];[b]format=gbrp[b2];"
            f"[b2][l2]blend=all_mode={blend}:all_opacity={op:.3f}:shortest=1,format=yuv420p[vo]")


LAYER_MODES = ("over", "screen", "add", "multiply", "lighten", "difference", "pip")


def layer_cfg(mode: str, opacity: float):
    """Mischeinstellungen der Ebene B im Format eines Live-Knopfs (für ``graph``)."""
    import types
    return types.SimpleNamespace(live_mode=mode if mode in LAYER_MODES else "over",
                                 live_opacity=max(0.0, min(1.0, float(opacity))), live_mirror=False,
                                 live_size=0.33, live_corner="br", live_key="#00ff00", live_similarity=0.25)


def list_sources() -> list[dict]:
    """Kameras und Capture-Karten am Server (nur der Bild-Eingang je Gerät)."""
    out = []
    base = Path("/sys/class/video4linux")
    for d in sorted(base.glob("video*"), key=lambda p: int(p.name[5:]) if p.name[5:].isdigit() else 999):
        try:
            if (d / "index").read_text().strip() not in ("", "0"):
                continue  # zweiter Knoten derselben Kamera (Metadaten)
            name = (d / "name").read_text().strip()
        except OSError:
            name = d.name
        out.append({"value": f"/dev/{d.name}", "label": name})
    out.append({"value": "test", "label": "Testbild (zum Ausprobieren)"})
    return out
