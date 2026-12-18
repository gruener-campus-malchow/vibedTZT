#!/usr/bin/env bash
# Startet vibedTZT. Beim ersten Aufruf wird ./install.sh
# ausgeführt und nach dem Team-Passwort gefragt.
# Weitere Optionen werden durchgereicht, z. B.: ./start.sh --device pipewire
# Mit "sh start.sh" gestartet? Dann neu mit bash ausführen.
if [ -z "${BASH_VERSION:-}" ]; then exec bash "$0" "$@"; fi
set -e
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "Noch nicht installiert, starte ./install.sh …"
  ./install.sh
fi

if ! grep -q '"password"' data/config.json 2>/dev/null; then
  echo "Noch kein Passwort gesetzt."
  .venv/bin/python -m vibedtzt --set-password
fi

PORT=8000
prev=""
for a in "$@"; do
  [ "$prev" = "--port" ] && PORT="$a"
  case "$a" in --port=*) PORT="${a#--port=}";; esac
  prev="$a"
done

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "Im Browser öffnen:  http://localhost:$PORT"
[ -n "$IP" ] && echo "Von anderen Geräten: http://$IP:$PORT"
[ -n "$IP" ] && echo "Mit MIDI-Controller am Handy/Tablet: https://$IP:8443 (Zertifikatswarnung einmal bestätigen)"
echo "Beenden mit Strg+C"
echo
exec .venv/bin/python -m vibedtzt "$@"
