"""Systemauslastung ohne Zusatzpakete (liest /proc und /sys unter Linux).

Auf anderen Systemen liefern die Funktionen None statt Werten.
"""
from __future__ import annotations

import os
import time
from pathlib import Path


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text()
    except OSError:
        return None


class CpuMeter:
    """CPU-Auslastung zwischen zwei Aufrufen: gesamt und eigener Prozess (in %)."""

    def __init__(self):
        self._total = self._system_times()
        self._proc = (time.monotonic(), self._process_time())

    @staticmethod
    def _system_times() -> tuple[int, int] | None:
        txt = _read("/proc/stat")
        if not txt:
            return None
        vals = [int(x) for x in txt.split("\n", 1)[0].split()[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return sum(vals), idle

    @staticmethod
    def _process_time() -> float:
        t = os.times()
        return t.user + t.system

    def sample(self) -> dict:
        out: dict = {"cpu_total": None, "cpu_process": None, "cores": os.cpu_count() or 1}
        now = self._system_times()
        if now and self._total:
            dt, di = now[0] - self._total[0], now[1] - self._total[1]
            if dt > 0:
                out["cpu_total"] = round(100 * (1 - di / dt), 1)
        self._total = now
        t, p = time.monotonic(), self._process_time()
        if t > self._proc[0]:
            # 100 % = ein voller Kern
            out["cpu_process"] = round(100 * (p - self._proc[1]) / (t - self._proc[0]), 1)
        self._proc = (t, p)
        return out


def memory() -> dict:
    """RAM gesamt/verfügbar und Speicher des Serverprozesses (Bytes)."""
    out: dict = {"mem_total": None, "mem_available": None, "mem_process": None, "swap_used": None}
    txt = _read("/proc/meminfo")
    if txt:
        info = {}
        for line in txt.splitlines():
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts:
                info[key] = int(parts[0]) * 1024
        out["mem_total"] = info.get("MemTotal")
        out["mem_available"] = info.get("MemAvailable")
        if "SwapTotal" in info and "SwapFree" in info:
            out["swap_used"] = info["SwapTotal"] - info["SwapFree"]
    txt = _read("/proc/self/status")
    if txt:
        for line in txt.splitlines():
            if line.startswith("VmRSS:"):
                out["mem_process"] = int(line.split()[1]) * 1024
    return out


def temperature() -> float | None:
    """Höchste CPU-Temperatur in °C (Laptop, Raspberry Pi), sonst None."""
    best = None
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        kind = (_read(str(zone / "type")) or "").strip().lower()
        if kind and not any(k in kind for k in ("cpu", "x86_pkg", "soc", "acpitz", "coretemp", "k10temp")):
            continue
        raw = _read(str(zone / "temp"))
        try:
            val = int(raw) / 1000 if raw else None
        except ValueError:
            val = None
        if val is not None and 0 < val < 150:
            best = val if best is None else max(best, val)
    return best


def load_average() -> tuple[float, float, float] | None:
    try:
        return os.getloadavg()
    except OSError:
        return None
