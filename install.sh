#!/usr/bin/env bash
# Installiert alles, was vibedTZT braucht.
#
#   ./install.sh          Systempakete (apt) + Python-Umgebung (.venv)
#   ./install.sh --dev    zusätzlich die Pakete für die Tests
#
# Linux Mint, Ubuntu (MATE) und ältere Debian-Versionen:
#   apt installiert nur Systembibliotheken, die Python-Pakete kommen per pip in
#   .venv (apt hat dort zu alte Versionen, z. B. Pydantic 1 statt 2).
# Debian 13 "Trixie" / Raspberry Pi OS auf Trixie-Basis:
#   Python-Pakete kommen per apt, nur sounddevice per pip (gibt es dort nicht als
#   apt-Paket).
#
# Das Skript kann gefahrlos mehrfach ausgeführt werden.
# Mit "sh install.sh" gestartet? Dann neu mit bash ausführen.
if [ -z "${BASH_VERSION:-}" ]; then exec bash "$0" "$@"; fi
set -euo pipefail
cd "$(dirname "$0")"

DEV=0
for a in "$@"; do
  case "$a" in
    --dev) DEV=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Unbekannte Option: $a" >&2; exit 1 ;;
  esac
done

if ! command -v apt-get >/dev/null; then
  echo "Dieses Skript ist für Debian-basierte Systeme (apt). Siehe README für andere Systeme." >&2
  exit 1
fi

SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO="sudo"

# --- System erkennen --------------------------------------------------------
. /etc/os-release
CODENAME="${VERSION_CODENAME:-}"
MODE="pip"
if [ "${ID:-}" = "debian" ] || [ "${ID:-}" = "raspbian" ]; then
  case "$CODENAME" in
    trixie|forky|sid) MODE="apt" ;;
  esac
fi
echo "System: ${PRETTY_NAME:-unbekannt} -> Installationsart: $MODE"

# --- Systempakete -----------------------------------------------------------
if [ "$MODE" = "apt" ]; then
  PKGS=(python3 python3-venv python3-numpy python3-soundfile python3-cffi
        libportaudio2 libsndfile1 python3-fastapi python3-pydantic
        python3-uvicorn python3-websockets python3-multipart python3-tk
        python3-mido python3-rtmidi alsa-utils pulseaudio-utils bluez
        mpv x11-xserver-utils wmctrl ffmpeg)
  [ "$DEV" = 1 ] && PKGS+=(python3-pytest python3-httpx)
else
  PKGS=(python3 python3-venv python3-pip python3-tk libportaudio2 pulseaudio-utils alsa-utils bluez
        mpv x11-xserver-utils wmctrl ffmpeg)  # mpv: Video-Knöpfe, xrandr: zweiten Bildschirm erkennen, ffmpeg: Pingpong-Loops
fi

echo "Installiere Systempakete: ${PKGS[*]}"
$SUDO apt-get update
$SUDO apt-get install -y "${PKGS[@]}"

# --- Python-Umgebung --------------------------------------------------------
if [ -d .venv ] && ! .venv/bin/python -c "pass" 2>/dev/null; then
  echo "Defekte .venv gefunden, lege sie neu an."
  mv .venv ".venv.defekt.$(date +%s)"
fi

if [ "$MODE" = "apt" ]; then
  [ -d .venv ] || python3 -m venv --system-site-packages .venv
  .venv/bin/pip install --upgrade sounddevice segno pedalboard
else
  [ -d .venv ] || python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  if [ "$DEV" = 1 ]; then
    .venv/bin/pip install -r requirements-dev.txt
  else
    .venv/bin/pip install -r requirements.txt
  fi
  # MIDI ist optional: schlägt die Installation fehl, läuft der Server ohne MIDI.
  .venv/bin/pip install "mido>=1.3" "python-rtmidi>=1.5" \
    || echo "WARNUNG: MIDI-Pakete (mido, python-rtmidi) nicht installiert – MIDI ist deaktiviert."
fi

# --- Prüfen ------------------------------------------------------------------
echo
echo "Prüfe Installation …"
.venv/bin/python - <<'EOF'
import fastapi, pydantic, numpy, soundfile
print(f"  FastAPI {fastapi.__version__}, Pydantic {pydantic.VERSION}, NumPy {numpy.__version__}")
print(f"  libsndfile {soundfile.__libsndfile_version__}")
try:
    import sounddevice as sd
    print(f"  PortAudio: {sd.get_portaudio_version()[1]}")
    out = sd.query_devices(kind="output")
    print(f"  Standard-Ausgang: {out['name']}")
except Exception as e:
    print(f"  WARNUNG: Audioausgabe nicht verfügbar: {e}")
try:
    import pedalboard
    print(f"  Time-Stretching (Tonhöhe beibehalten): pedalboard {pedalboard.__version__}")
except ImportError:
    print("  Hinweis: pedalboard fehlt, „Tonhöhe beibehalten“ ist nicht verfügbar")
try:
    import mido
    mido.set_backend("mido.backends.rtmidi")
    names = mido.get_input_names()
    print(f"  MIDI: verfügbar, {len(names)} Eingang/Eingänge" + (": " + ", ".join(names) if names else ""))
except Exception as e:
    print(f"  Hinweis: MIDI nicht verfügbar ({e})")
import shutil
print("  Video (mpv): " + ("verfügbar" if shutil.which("mpv") else "FEHLT – sudo apt install mpv"))
try:
    import tkinter, segno
    print("  QR-Code-Fenster: verfügbar")
except ImportError as e:
    print(f"  Hinweis: QR-Code-Fenster nicht verfügbar ({e})")
EOF

echo
echo "Fertig. Starten mit: ./start.sh"
