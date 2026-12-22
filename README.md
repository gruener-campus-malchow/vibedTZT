<img src="vibedtzt/web/icons/logo.svg" width="72" alt="vibedTZT-Logo" align="left">

# vibedTZT

*Name in Anlehnung an openTZT.*

Web-gesteuerter Soundplayer für das Theater: Audiodateien werden einer Knopf-Matrix
mit Bänken zugeordnet und über den Browser ausgelöst, gemeinsam von mehreren Geräten
im Team. Läuft in Python auf x86 und Raspberry Pi.

## Aufbau des Repos

```
vibedtzt/          Python-Paket (Server, Audio-Engine, Video, MIDI, Statusfenster)
  server.py        App-Aufbau, Live-Status, MIDI am Server
  hub.py           Hilfsklassen (Browser-Verwaltung, Fehlerprotokoll, Anfrage-Daten)
  api/             Routen: pool, sessions, play, ws (WebSocket), local (Statusfenster)
  engine/          Audio-Engine (Samples im RAM, Mixer)
  web/             Weboberfläche ohne Build-Schritt
    js/            JavaScript nach Bereichen, 01-core.js zuerst (Reihenfolge in index.html)
tests/             pytest-Tests
tools/             Hilfsprogramme (Latenztest, Demo, Video teilen)
install.sh         Installation (Linux Mint, Ubuntu, Debian, Raspberry Pi OS)
start.sh           Start mit virtueller Umgebung
pyproject.toml     Paketdaten, Abhängigkeiten, pytest-Einstellungen
```

Laufzeitdaten (`data/`: Pool, Sessions, Passwort, Zertifikat) und `versions/` liegen
nicht im Repo.

## Plan

1. **Audio-Engine** (fertig): Samples vorgeladen im RAM, eigener Mixer, beliebig
   viele überlagerte Sounds, pro Sound Loop, Lautstärke, Speed, Fade-in/-out.
2. **Server und Datenmodell** (fertig): FastAPI, gemeinsamer Medien-Pool, Sessions mit Bänken
   und Knöpfen (auf dem Server gespeichert), Passwort-Login, WebSocket-Live-Status.
3. **Weboberfläche** (fertig): Spielansicht mit Knopf-Matrix und Bänken, Bearbeitungsmodus,
   "Alles stoppen".
4. **Raspberry-Pi-Betrieb**: Autostart, Audioausgang, Netzwerk.
5. *Später*: Steuerung übers Internet mit eingeschränkter Publikumsansicht.

## Installation

### Laptop mit Linux Mint oder Ubuntu MATE (empfohlen)

Getestet mit Python 3.10 (Mint 21, Ubuntu 22.04) und 3.12 (Mint 22, Ubuntu 24.04).

```bash
cd RemoteAudioPlayer
./install.sh          # einmalig, fragt nach dem sudo-Passwort
./start.sh            # fragt beim ersten Mal nach dem Team-Passwort
```

`install.sh` erkennt das System, installiert per apt die Systembibliotheken
(`python3-venv`, `python3-pip`, `libportaudio2`), richtet die virtuelle
Python-Umgebung `.venv` ein und prüft am Ende, ob Audioausgabe möglich ist.
Mit `./install.sh --dev` kommen die Test-Pakete dazu. Danach genügt jedes Mal
`./start.sh`. Die Python-Pakete kommen hier bewusst per pip,
weil Mint und Ubuntu per apt zu alte Versionen haben (Pydantic 1.x statt 2.x,
kein `python3-sounddevice`). Das pip-Paket `soundfile` bringt eine aktuelle
libsndfile mit, damit klappt auch MP3 auf Mint 21.

**Tipps für den Einsatz auf dem Laptop**

- **Latenz:** Mint und Ubuntu MATE spielen Ton über PipeWire (Mint 21: PulseAudio).
  Der Player fordert dort automatisch kleine Puffer an. Messen mit
  `.venv/bin/python tools/latency_test.py`. Gute Werte liegen bei 10–20 ms gesamt.
  Gibt es Knackser, die Blockgröße erhöhen: `./start.sh --blocksize 512`.
- **Ausgang wählen** (z. B. USB-Interface): `./start.sh --list-devices`, dann
  `./start.sh --device <Nummer oder Name>`. Ohne Angabe nimmt er den Standardausgang
  des Systems, den man auch in den Toneinstellungen umstellen kann.
- **Energiesparen ausschalten:** In den Energieeinstellungen Bereitschaft und
  „Deckel schließen“ auf *Nichts tun* stellen und das Netzteil anschließen, sonst
  schläft der Laptop mitten in der Vorstellung ein.
- **Firewall:** Ist sie aktiv (Mint: „Firewall-Konfiguration“), Port 8000 freigeben:
  `sudo ufw allow 8000/tcp`.
- **Netz:** Handys/Tablets müssen im selben WLAN sein. Am stabilsten ist ein eigener
  WLAN-Router für die Technik; Laptop möglichst per Kabel anschließen.

### Debian 13 „Trixie“ / Raspberry Pi OS (Trixie-basiert), nur apt-Pakete

`./install.sh` erkennt Trixie und erledigt die folgenden Schritte automatisch.
Von Hand sieht das so aus. Fast alles kommt als Debian-Paket über apt:

```bash
sudo apt update
sudo apt install python3 python3-venv \
    python3-numpy python3-soundfile python3-cffi libportaudio2 libsndfile1 \
    python3-fastapi python3-pydantic python3-uvicorn python3-websockets python3-multipart
```

Einzige Ausnahme ist `sounddevice` (Python-Anbindung an PortAudio): Das Paket
`python3-sounddevice` gibt es erst ab Debian 14 „Forky“ bzw. in Sid. Bis dahin kommt
es per pip in eine virtuelle Umgebung, die die apt-Pakete mitbenutzt
(`--system-site-packages`). Es ist reines Python, es wird also nichts kompiliert:

```bash
cd RemoteAudioPlayer
python3 -m venv --system-site-packages .venv
.venv/bin/pip install sounddevice
```

Ab Debian 14 genügt stattdessen `sudo apt install python3-sounddevice`, dann ist
keine virtuelle Umgebung nötig und `python3 -m vibedtzt` läuft direkt.

Gestartet wird dann mit `.venv/bin/python -m vibedtzt` (oder vorher `. .venv/bin/activate`).

Für die Tests zusätzlich:

```bash
sudo apt install python3-pytest python3-httpx
.venv/bin/python -m pytest
```

Getestet mit den Versionen aus Trixie (FastAPI 0.115, Pydantic 2.10, Python 3.13).

Wichtig: Benutzer, die den Server starten, brauchen Zugriff auf die Soundkarte
(Gruppe `audio`): `sudo usermod -aG audio $USER`, danach neu anmelden.

### Andere Linux-Systeme (z. B. Debian 12)

Wie beim Laptop: `./install.sh`, dann `./start.sh`.

### macOS / Windows

`pip install -r requirements-dev.txt` genügt (PortAudio und libsndfile sind dort in
den Paketen enthalten).

## Bedienung im Browser

`http://<rechner>:8000` öffnen und mit dem Team-Passwort anmelden.

- **Spielen:** Knopf antippen (löst schon beim Herunterdrücken aus). Laufende Knöpfe
  leuchten und zeigen Fortschritt und Restzeit; Bank-Reiter mit laufenden Sounds sind
  grün unterstrichen. **Alles stoppen** (oder Esc) stoppt sofort, **Ausblenden** in 3 s.
- **Bearbeiten** (✎): leeres Feld antippen legt einen Knopf an, Knopf antippen öffnet
  den Editor, Knopf ziehen verschiebt ihn (auf belegtem Feld werden die Plätze
  getauscht). Bänke anlegen, umbenennen, sortieren, Raster ändern. Alles wird sofort
  auf dem Server gespeichert und erscheint live auf allen Geräten.
- **Knopf-Optionen:** Beschriftung, Datei, Farbe, Lautstärke und Speed (Regler oder
  Zahlenfeld, ↺ setzt auf 100 % bzw. 1,0× zurück), Loop, *Andere stoppen*, *Nochmal drücken stoppt*, Fade-in/-out. Abweichungen
  vom Standard stehen als kleine Tags oben auf dem Knopf (z. B. `⟳ Loop`, `⛔ Andere`,
  `🔊 80%`, `1.5×`, `↘ 2s`), der Dateiname klein unten.
- **Tonhöhe beibehalten:** Ist die Option an, ändert Speed nur das Tempo, nicht die
  Tonhöhe. Die Datei wird dafür beim Laden der Session bzw. nach einer Speed-Änderung
  einmalig mit Rubber Band (über das Paket `pedalboard`) umgerechnet und als Kopie im
  RAM gehalten; die Latenz beim Abspielen bleibt gleich. Das Tag zeigt dann z. B.
  `1.25× ♪`. Ohne die Option klingt Speed wie schnelleres/langsameres Band.
- **Datei wählen:** öffnet ein Popup mit Ordner-Navigation (Brotkrumen, „..“) und Suche
  im aktuellen Ordner samt Unterordnern (mehrere Suchwörter möglich), Filter „nur
  unbenutzte“, Anzeige wie oft eine Datei schon verwendet wird. Tastatur: ↑↓, Enter,
  ⌫ (eine Ebene höher), Esc.
- **Farben:** Jede Bank hat eine Hauptfarbe. Der Knopf-Editor bietet daraus ein Raster
  von Nuancen (je Zeile ein eigener Farbton, von links nach rechts heller) sowie eigene
  Presets, die für die ganze Session gelten (*+ Preset*, *Presets bearbeiten* zum
  Löschen). *🎨 Farben verteilen* in der Bankleiste färbt alle Knöpfe der Bank
  automatisch nach diesem Raster.
- **♫ Pool:** einzelne Dateien oder ganze Ordner hochladen (Knopf oder Drag & Drop).
  Die Ordnerstruktur wird auf dem Server unter `data/pool/` nachgebildet, Nicht-Audiodateien
  werden übersprungen. Ordner und Dateien lassen sich auch wieder löschen; was eine
  Session noch benutzt, ist vor versehentlichem Löschen geschützt.
- **Bänke wechseln:** über die Reiter oben. Passen sie nicht mehr in die Zeile (z. B. auf
  dem Handy oder bei vielen Bänken), erscheint stattdessen neben der Session-Auswahl
  eine Auswahlbox „Bänke“; Bänke mit laufenden Sounds sind dort mit ▶ markiert.
- **Instrumente rechts:** Untereinander zeigen kleine magische Augen (wie im
  Statusfenster) Pegel, Mixer-Last, CPU, RAM und Temperatur des Servers. Der Keil
  schließt sich mit steigendem Wert; grün, ab der Warnschwelle bernstein, kritisch rot.
  Pegel, Mixer und CPU werden gleitend gemittelt. Übersteuert die Summe aller Sounds,
  leuchtet oben **CLIP**, bis man es antippt.
- **Master-Lautstärke:** Der senkrechte Regler unter dem Pegel-Auge stellt die
  Lautstärke der Soundkarte am Server (0–150 %, Doppelklick: 100 %). Der Knopf darunter
  öffnet Feineinstellung und Stummschalten. Nutzt `pactl` (PipeWire/PulseAudio) oder
  `amixer` (ALSA).
- **⋯ Sessions:** anlegen, laden, umbenennen, kopieren, löschen, abmelden.

## Server starten

```bash
python3 -m vibedtzt --set-password          # einmalig: Team-Passwort festlegen
python3 -m vibedtzt                         # startet auf Port 8000, im ganzen Netz erreichbar
python3 -m vibedtzt --list-devices          # Audiogeräte anzeigen
python3 -m vibedtzt --device 2              # bestimmtes Audiogerät nutzen
python3 -m vibedtzt --audio null            # ohne Audiogerät (Entwicklung)
```

Daten liegen in `./data` (änderbar mit `--data`): `pool/` für alle Audiodateien (mit Unterordnern),
`sessions/` mit einer JSON-Datei pro Session, `config.json` mit Passwort-Hash.
Die API-Dokumentation ist unter `http://<rechner>:8000/docs` erreichbar.

### QR-Code- und Statusfenster beim Start

Beim Start öffnet sich ein Fenster im Retro-Look. In der Mitte sitzt das große
magische Auge (bis zur halben Fensterhöhe), im Halbkreis darunter die kleinen
Messinstrumente mit dem Pegel in der Mitte; Zustand und letzter Fehler stehen in einer
eigenen Leiste darüber. Links stehen die Video-Vorschau (nur ohne zweiten Bildschirm),
QR-Code und Zustand, rechts Fehlerprotokoll, Bänke, Dateien und Knöpfe, unten die
verbundenen Geräte. **Vollbild** (oder
F11) verdeckt alle anderen Fenster und Leisten; Esc beendet das Vollbild.

- **Betriebsanzeige** („magisches Auge“ wie in alten Radios): glimmt im Ruhezustand
  dunkelgrün und pulsiert leicht mit jedem Request, leuchtet hellgrün, solange Sounds
  laufen (der Schattenkeil schließt sich mit dem Pegel), und leuchtet rot auf bei
  Fehlern (fehlgeschlagener Knopfdruck, HTTP-Fehler, Datei nicht ladbar, Audio-Aussetzer,
  Übersteuerung). Darunter steht der letzte Fehler.
- **Messinstrumente** als kleine magische Augen: Pegel, Mixer-Last, CPU, RAM und
  Temperatur. Grün im Normalbereich, bernsteinfarben bei Warnung, rot ab der kritischen
  Schwelle. Pegel, Mixer-Last und CPU werden gleitend gemittelt.
- **Zustand**: aktive Session, Geräte, laufende Sounds, Latenz und Aussetzer der
  Soundkarte, CPU/Speicher des Servers, Audio-Cache, Laufzeit. Die Mixer-Last ist die
  Rechenzeit pro Audioblock; über 70 % drohen Aussetzer.
- **Verbundene Geräte**: Adresse, Gerät/Browser, angezeigte Session und Bank,
  Ping-Laufzeit (aktuell/Mittel/Maximum), verlorene Pings, Neuverbindungen und der
  letzte Request. Langsame oder stille Geräte werden rot.
- **Bänke** der aktiven Session, **Fehlerprotokoll** und **gecachte Dateien**.

Werte über den Warnschwellen erscheinen rot. Der **QR-Code** führt Tablets und
Handys zur Adresse im lokalen Netz. **Server beenden** stoppt den Server nach einer Sicherheitsabfrage. Tablets und Handys scannen ihn mit der Kamera und landen direkt auf der
Anmeldeseite. Hat der Rechner mehrere Netze (z. B. WLAN und Kabel), lässt sich neben dem QR-Code
umschalten. Das Fenster kann jederzeit geschlossen werden, der Server läuft weiter;
endet der Server, schließt es sich selbst. Ohne grafische Oberfläche (headless, z. B.
per SSH) erscheint nur eine Warnung mit der Adresse im Terminal. Abschalten mit
`--no-qr`, erneut öffnen mit `.venv/bin/python -m vibedtzt.qrwindow`.

### MIDI-Controller

MIDI-Geräte werden **am Server** angeschlossen, per USB oder Bluetooth. Der Server
öffnet alle MIDI-Eingänge und erkennt neu angesteckte Geräte nach wenigen Sekunden.
Zuordnen im Browser: Knopf bearbeiten → **MIDI → Lernen** → Taste, Pad oder Regler
am Controller betätigen. Möglich sind Noten, Controller (CC, löst beim Überschreiten
der Mitte aus) und Programmwechsel. Ein Signal kann mehrere Knöpfe auslösen. Unter
**⋯ → Alles stoppen per MIDI** lässt sich ein Not-Aus-Signal für die Session lernen.
Auf dem Knopf zeigt ein Tag (z. B. `🎹 C2`) die Zuordnung.

- Bluetooth-MIDI: Gerät in den Bluetooth-Einstellungen des Laptops koppeln. Es
  erscheint dann als MIDI-Eingang, wenn BlueZ mit MIDI-Unterstützung gebaut ist
  (prüfen mit `aconnect -l`). USB-MIDI funktioniert ohne Weiteres.
- Optionen: `--no-midi` schaltet MIDI ab, `--midi-port nanoPAD` öffnet nur Eingänge,
  deren Name den Text enthält.
- Benötigt `mido` und `python-rtmidi` (installiert `./install.sh`). Fehlen sie, läuft
  der Server ohne MIDI weiter.

### MIDI-Controller am Handy, Tablet oder Laptop (Web MIDI)

Steht der Server an der Bühne, kann ein Pad auch **am Bedien-Gerät** (z. B. am FOH)
stecken. Der Browser schickt die Signale an den Server, dort gelten dieselben
Zuordnungen wie für Controller am Server (auch „Lernen“ funktioniert so).

- Antippen von **🎹 MIDI** (oben bzw. in der Statusleiste) verbindet den Controller.
  Das Gerät merkt sich die Wahl.
- Geht nur in **Chrome, Edge oder Firefox** (Android, Linux, Windows, macOS).
  iPhone und iPad können kein Web MIDI.
- Browser erlauben MIDI nur auf **sicheren Seiten**. Deshalb läuft der Server
  zusätzlich mit HTTPS auf Port **8443**: `https://<rechner>:8443`. Der QR-Code
  zeigt diese Adresse.

### HTTPS und Zertifikat

Ohne weitere Angaben erzeugt der Server beim ersten Start ein **selbstsigniertes
Zertifikat** unter `data/tls/` (10 Jahre gültig, neu erzeugt, wenn sich die
IP-Adresse ändert). Jedes Gerät warnt beim ersten Aufruf einmal („Verbindung nicht
privat“ → *Erweitert* → *Weiter*). HTTP auf Port 8000 bleibt daneben erhalten.

- `--https-port 0` schaltet HTTPS ab, `--https-port 9443` wählt einen anderen Port.
- Eigenes Zertifikat (z. B. von Let's Encrypt): `--cert fullchain.pem --key privkey.pem`
  (oder Umgebungsvariablen `RAP_CERT`, `RAP_KEY`). Let's Encrypt braucht einen eigenen
  Domainnamen; im Theater-Netz ohne Internet geht das nur über die DNS-Bestätigung,
  und das Zertifikat muss regelmäßig erneuert werden.

### Ansicht: Reduziert, Komplex, Bearbeiten

Oben rechts (bzw. in der Statusleiste) wechselt der Umschalter die Ansicht. Jedes
Gerät merkt sich seine Wahl; Handys und Tablets starten ohne Wahl reduziert.

- **Reduziert** (für Handy und Tablet): nur die Knöpfe und eine Statusleiste, quer
  rechts, hochkant oben. Knöpfe ohne Beschriftung: Farbe, Vorschaubild, Dauer,
  Play-Balken und Rahmen (A rot, B blau). In der Leiste: Bänke, die Ebenen **A** und
  **B** mit laufendem Clip, Pegel und Status-LEDs (DSP, CPU, RAM, TEMP, AUDIO = Aussetzer,
  VIDEO, NETZ, FEHLER; mit der Maus darüber steht der Wert im Tooltip), MIDI, Sperren,
  Ausblenden, Alles stoppen.
  - Audio-Knopf antippen: spielt sofort.
  - Video-Knopf antippen: spielt beim Loslassen auf der eingestellten Ebene.
  - Video-Knopf festhalten und auf **A** oder **B** ziehen: spielt auf dieser Ebene.
  - Ebenen-Feld antippen: diese Ebene stoppt.
  - Pegel antippen: Soundkarte am Server stumm bzw. wieder an.
- **Komplex**: alle Leisten und Beschriftungen wie bisher.
- **Bearbeiten**: Knöpfe anlegen und einstellen (gesperrt, solange das Schloss zu ist).

### Tastatur und Bänke aus Ordnern

- **Tasten:** Jeder Knopf kann eine Taste bekommen (Editor: „Taste · Lernen“). Sie gilt in
  der gerade angezeigten Bank und steht groß als Tastenkappe oben rechts auf dem Knopf.
  Tasten wirken nicht, solange ein Eingabefeld oder ein Popup offen ist.
- **Tastaturzeilen:** Zeile 1 der Bank → `1 2 3 … 0`, Zeile 2 → `Q W E R T Z U I O P`,
  Zeile 3 → `A S D F G H J K L`, Zeile 4 → `Y X C V B N M` (deutsche Tastatur).
  „⌨ Tasten zuweisen“ verteilt die Tasten nach Position. Die Bank-Leiste zeigt grün
  „⌨ passt“, wenn jedes Feld eine Taste hat (1–2 Zeilen bis 10 Spalten, 3 Zeilen bis 9,
  4 Zeilen bis 7); „⌨ Raster …“ stellt ein passendes Raster ein. Neue Knöpfe in einer
  Bank mit Tasten bekommen automatisch die Taste ihres Feldes.
- **„📁 Aus Ordner“:** füllt die Bank mit allen Dateien eines Pool-Ordners (sortiert, mit
  Dateinamen beschriftet, Audio, Video oder Bild je nach Datei). Optional: Bank vorher leeren,
  Unterordner, kleinstes zur Tastatur passendes Raster, Tasten zuweisen, Bank nach dem
  Ordner benennen.

### Video-Knöpfe

Ein Knopf kann ein **Audio-Sample** oder ein **Video** sein. Im Bearbeiten-Modus zeigt
jedes leere Feld zwei Felder „♪ Audio“ und „🎞 Video/Bild“; im Editor lässt sich die Art
später umschalten. Audio-Knöpfe tragen eine matte Note im Hintergrund, Video-Knöpfe
ein 35-mm-Filmbild. Videodateien (MP4, MOV, MKV, WebM, AVI, MPEG) kommen wie Audio in
den Pool, werden aber nicht in den RAM geladen.

- **Ausgabe:** Der Server steuert einen dauerhaft laufenden **mpv**. Ist ein zweiter
  Bildschirm (Beamer) angeschlossen, läuft das Video dort im Vollbild. Ohne zweiten
  Bildschirm erscheint es als Vorschau im Statusfenster über dem QR-Code (ohne
  Statusfenster: kleines Fenster oben rechts). Wird ein Bildschirm an- oder abgesteckt,
  wechselt die Ausgabe, sobald gerade kein Video läuft.
- **Einstellungen:** Lautstärke, Speed (Tonhöhe bleibt erhalten), Loop, **Stumm**,
  „Audio stoppen“ (beendet beim Start laufende Audio-Sounds), „Nochmal drücken stoppt“,
  Fade-in/-out (Bild aus/in Schwarz, Ton mit), „Letztes Bild stehen lassen“ und MIDI.
- Es läuft immer höchstens ein Video; ein neues ersetzt das laufende. Am Ende (ohne
  Standbild) wird das Bild schwarz. Der Videoton geht direkt über PulseAudio/PipeWire
  und erscheint nicht in der Pegelanzeige.
- **Video vorladen (⚡, im Editor einschalten, Standard aus):** Für jeden solchen Knopf der aktiven Session hält
  ein eigenes mpv-Fenster die Datei pausiert auf dem ersten Bild bereit, verdeckt vom
  schwarzen Hauptfenster. Beim Druck wird es nur per „immer oben“ nach vorn geholt und
  gestartet; das Öffnen und Dekodieren der Datei entfällt (im Test mit Full-HD etwa
  0,15 s statt 0,45 s ohne Grafikbeschleunigung). Kosten: etwa 50–150 MB RAM je Knopf.
  Höchstens 6 Knöpfe gleichzeitig, änderbar mit `--video-preload N` (0 = aus). Das ⚡ auf
  dem Knopf ist blass, solange das Video noch geladen wird; das Statusfenster zeigt
  „Video · 2/3 vorgeladen“. Die Fenster werden beim Aktivieren oder Bearbeiten der
  Session angelegt – in diesem Moment kann ein Fenster kurz den Tastaturfokus nehmen.
- **Loop vorwärts/rückwärts (⇄):** Mit Loop spielt das Video erst vorwärts, dann
  rückwärts (Bild und Ton), immer im Wechsel und ohne Stocken an den Wendepunkten. Dafür
  rechnet der Server beim Laden der Session einmalig mit `ffmpeg` eine Fassung
  „vorwärts + rückwärts“ vor (in `data/cache/pingpong/`, etwa 1–2× Videolänge
  Rechenzeit). Bis sie fertig ist, ist das ⇄ blass und der Knopf spielt einen normalen Loop.
  (mpv kann zwar selbst rückwärts spielen, hängt aber beim Richtungswechsel über eine Sekunde.)
- **X11 und Wayland:** Unter Wayland (KDE Plasma, GNOME) läuft mpv über XWayland, weil
  nur dort ein Programm seine Fenster platzieren und nach vorn holen darf. XWayland
  markiert keinen Hauptbildschirm; als Publikumsbildschirm gilt dann der Bildschirm, der
  nicht das eingebaute Laptop-Display (eDP/LVDS) ist.
- mpv zeichnet mit `--vo=gpu-next`, weil die ältere Ausgabe `gpu` (mpv 0.37 in Mint 22 /
  Ubuntu 24.04) pausiert geladene Videos schwarz lässt. Eigene mpv-Optionen gehen über
  `RAP_MPV_ARGS`, z. B. `RAP_MPV_ARGS="--hwdec=no" ./start.sh`.
- Abschalten mit `--no-video`. Benötigt `mpv` und `xrandr`, optional `wmctrl` (hält die
  vorgeladenen Fenster aus Taskleiste und Alt+Tab heraus); alles installiert `./install.sh`.

### Bilder

Ein Video-Knopf spielt auch **Bilder** (JPG, PNG, WebP, BMP, TIFF): im Editor bei
„🎞 Video/Bild“ einfach eine Bilddatei wählen. Der Knopf zeigt sie mit weißem Rand.

- **Standzeit (s):** so lange steht das Bild. Leer (auf dem Knopf „∞“) bleibt es stehen,
  bis es gestoppt oder ersetzt wird. Die Playlist mit „Auto“ geht nach der Standzeit
  weiter; ohne Standzeit wartet sie auf GO.
- Fade-in/-out gelten auf Ebene A. Mit Standzeit liegt das Fade-out an ihrem Ende.
- Das Bild ist immer ganz zu sehen. Der Rand ist auf A schwarz, auf B durchsichtig;
  auch transparente PNGs lassen auf B das Bild darunter durch, in jedem Mischmodus.
- Der Server legt je Bild einmalig zwei Kopien in `data/cache/image/` an: 1920×1080 für A,
  höchstens 3840×2160 für B. Die Ausrichtung von Handyfotos (EXIF) wird dabei angewendet.
- Kompositionen (💾) gehen auch mit Bildern. Liegt ein Bild auf A, ist die Länge seine
  Standzeit, sonst die Länge von B, sonst 10 s.

### Live-Ebene (Kamera, Capture-Karte, Stream)

Dritte Knopfart „◉ Live“: legt eine Live-Quelle über das gerade laufende Video, ohne
Video über eine schwarze Fläche. Jeder Live-Knopf ist eine fertige Konfiguration aus
Quelle und Mischung; mehrere Knöpfe lassen sich vorbereiten und auch per MIDI schalten.
Nochmal drücken schaltet die Ebene aus, ein anderer Live-Knopf ersetzt sie, „Alles stoppen“
beendet sie.

- **Quelle:** Kamera oder HDMI-Capture-Karte am Server (`/dev/video0` …, die Auswahlliste
  zeigt die angeschlossenen Geräte), Netzwerk-Stream (`srt://`, `udp://`, `rtsp://`,
  `http://`, z. B. aus OBS oder TouchDesigner) oder `test` für ein Testbild.
- **Mischarten:** Aufhellen (Schwarz wird durchsichtig – ideal für Video-Kunst auf
  schwarzem Grund), Nur hellere Stellen, Addieren, Multiplizieren (Weiß wird
  durchsichtig), Differenz, Vollbild darüber, Bild im Bild (Größe, Ecke) und
  Chroma-Key (Farbe, Toleranz). Dazu Deckkraft und Spiegeln.
- Technik: mpv nimmt die Quelle als zweite Videospur und mischt sie mit einem
  ffmpeg-Filter (`lavfi-complex`) im Prozessor. Full-HD mit einer Live-Quelle schafft ein
  aktueller Laptop. Kamera/Capture: etwa 80–200 ms Verzögerung, Netzwerk: 0,3–1 s.
- Beim Wechsel des Videos wird die Quelle kurz neu geöffnet (eine Kamera kann nur ein
  Programm gleichzeitig benutzen). Bricht ein Stream ab, endet auch das Video darunter.
- Keine Fades für die Live-Ebene; Änderungen im Editor wirken sofort.

### Datenmodell

Session → Bänke (Name, Zeilen × Spalten) → Knöpfe. Pro Knopf: Beschriftung, Farbe,
Datei aus dem Pool, Position (Zeile/Spalte), Lautstärke (0–2), Speed (0,25–4),
Loop, Overlay (aus = stoppt beim Start alle anderen Sounds), Toggle (erneuter Druck
stoppt, sonst startet er zusätzlich), Fade-in und Fade-out in Sekunden.

### Live-Steuerung

Browser verbinden sich per WebSocket mit `/ws` und senden
`{"type": "press", "button": "<id>"}`, `{"type": "stop", "button": "<id>"}` oder
`{"type": "stop_all", "fade_out": 2}`. Der Server schickt alle 100 ms den Status
aller laufenden Sounds an alle Geräte, so sieht das ganze Team dasselbe.

## Engine ausprobieren

```bash
python3 tools/demo.py donner.wav regen.ogg musik.mp3   # Konsolen-Demo
python3 tools/latency_test.py --list                   # Audiogeräte anzeigen
python3 tools/latency_test.py                          # Latenz messen
python3 -m pytest                                      # Tests
```

## Warum keine VLC-Basis?

VLC öffnet und dekodiert Dateien erst beim Abspielen und ist für viele gleichzeitig
gesteuerte, überlagerte Sounds schwerfällig. Die eigene Engine dekodiert alle Samples
einer Session einmal beim Laden und hält sie im RAM; ein Klick startet nur noch eine
neue "Voice" im Mixer, die im nächsten Audioblock (bei 256 Frames/48 kHz ca. 5 ms)
erklingt.

Speicherbedarf: 1 Minute Stereo bei 48 kHz ≈ 23 MB RAM. Ein Raspberry Pi 4/5 mit
4 GB reicht damit für viele Stunden Material pro Session.

## Schnell-Schalter, Stumm und Schloss

- Unten auf jedem Knopf sitzt eine Leiste mit Dateiname und Schnell-Schaltern:
  **Loop**, bei Videos **Pingpong** (Punkt zwischen zwei Strichen, schaltet Loop mit ein)
  und **Letztes Bild stehen lassen** (Pfeil mit Rahmen), dazu der **Stumm**-Schalter.
  Ein stummer Knopf hat eine abgedunkelte Leiste mit rotem Lautsprecher.
- **Nochmal drücken** (größerer Schalter in der Leiste, antippen wechselt): Std → ■ stoppt →
  ❚❚ pausiert bzw. setzt fort → ⏮ springt an den Anfang. „Std“ (gestrichelt) folgt dem
  Session-Standard, der oben links in der Leiste **STD ■ ❚❚ ⏮** gewählt wird.
  „Startet zusätzlich“ gibt es im Editor.
- **🔊 Bank** in der rechten Leiste unter dem Lautstärkeregler schaltet die ganze Bank stumm. Stummschaltung gilt für
  alle Geräte, wird weich geblendet und beim Session-Wechsel aufgehoben.
- **🔓 Sperren** (Kopfzeile) sperrt auf allen Geräten Bearbeiten, Schnell-Schalter,
  Bank-Stumm und Playlist-Änderungen; Abspielen und GO bleiben möglich.
- Per HTTP: `POST /api/mute/{knopf}`, `/api/mute-bank/{bank}` (`{"muted": true}`),
  `/api/lock` (`{"locked": true}`).

## Vorschaubilder, Spieldauer, Tausch-Griff und Playlist

- Beim Laden einer Session legt der Server mit ffmpeg Vorschaubilder an (Video: Bild bei
  ca. 10 %, Audio: eingebettetes Cover oder Wellenform) und liest die Spieldauer aus
  (Cache: `data/cache/thumbs/`). Die Dauer steht unten links auf dem Knopf. Während des
  Spielens wird die Knopffarbe mit dem Fortschritt kräftiger.
- **Griff oben links:** Im Bearbeiten-Modus auf einen anderen Knopf ziehen, um beide zu
  tauschen (Taste und MIDI bleiben am Platz). Im Spielmodus hängt Antippen den Knopf an
  die Playlist an; der Griff zeigt dann die Position.
- **Playlist-Leiste** oben, links die Bedienung wie bei einem Player: ⏮ zurück und ⏭ vorwärts
  verschieben nur die Marke „als Nächstes“, ■ stoppt den laufenden Eintrag, ▶ GO (oder
  Leertaste) spielt den nächsten, ⏺ Aufnahme hängt jeden gespielten Knopf (Klick/Taste) an,
  🔁 Loop beginnt nach dem letzten Eintrag von vorn, ↪ Auto startet nach dem Ende den
  nächsten (nur auf diesem Gerät). Eintrag antippen = als Nächstes. 💾 speichert in der Session (für alle Geräte), Auswahl links lädt
  gespeicherte Playlists, Export als M3U, Ablaufliste (Text) oder JSON.

## Werkzeuge (`tools/`)

- `tools/video_split.py GROSS.mp4 [ZIELORDNER]` teilt ein langes Video in gleich lange
  Clips: fragt die Clip-Länge (30, 90s, 2m, 1:30), zeigt die Anzahl der Clips, fragt die
  Länge erneut (Enter übernimmt) und schneidet dann schnell (ohne Neukodieren) oder genau.

## Zwei Video-Ebenen (A/B)

- Rechts in der Playlist-Leiste: **A** (unten) und **B** (oben), dazwischen Mischmodus und
  Deckkraft von B. Video-Knöpfe gehen auf die ausgewählte Ebene; Live-Knöpfe liegen immer auf B.
- B wird in mpv per ffmpeg-Filter über A gemischt (eine Ausgabe, kein zweites Fenster).
  B loopt unabhängig von A (ohne Loop bleibt das letzte Bild stehen und B blendet nach
  der Laufzeit aus), läuft ohne Ton. Ohne Video auf A liegt B über Schwarz.
- Mischmodi: Überblenden (mit Deckkraft), Screen (Schwarz wird durchsichtig, ideal für
  Feuer/Regen/Partikel auf schwarzem Grund), Addieren, Multiplizieren (Weiß wird
  durchsichtig, für Schatten/Texturen), Aufhellen, Differenz, Bild im Bild.
- Kosten: das Mischen läuft auf der CPU (1080p etwa ein halber Kern).

## Start-/Endpunkt und Kompositionen speichern

- **Start (s) / Ende (s)** im Knopf-Editor (nur Video): Das Video beginnt am Startpunkt und
  endet am Endpunkt; Loop springt zurück zum Startpunkt. ⏱ übernimmt die aktuelle
  Spielposition des Knopfs. Die Werte stehen in der Session und bleiben über Neustarts erhalten.
  Das Vorschaubild zeigt den Startpunkt (ohne Startpunkt das erste Bild).
  Auf Ebene B wird dafür einmalig eine geschnittene Kopie in `data/cache/trim/` angelegt.
  Bei „Loop vorwärts/rückwärts“ gilt der Ausschnitt nicht.
- **💾 neben A/B** rechnet die aktuelle Mischung (Blend-Modus und Deckkraft) mit ffmpeg
  als neue Datei in den Pool: `compositions/<Session>/<Bank>/<A>+<B>.mp4`
  (existiert sie schon, mit „ (2)“ usw.). Die Länge richtet sich nach A (Start bis Ende);
  ist A leer, wird B über Schwarz gelegt. Der Ton kommt von A. Live-Quellen auf B lassen
  sich nicht speichern.
