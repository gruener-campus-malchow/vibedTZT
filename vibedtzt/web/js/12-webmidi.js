"use strict";
// ------------------------------------------------- MIDI-Controller am Browser (Web MIDI)

// Ein Controller am Handy/Tablet/Laptop wird wie einer am Server behandelt:
// Ereignisse gehen an den Server, der die Zuordnungen der Session auslöst.
const webMidi = { access: null, inputs: [], error: "" };
function webMidiKey(data) {
  const [st, d1, d2] = data;
  const type = st & 0xf0, ch = (st & 0x0f) + 1;
  if (type === 0x90 && d2 > 0) return `note:${ch}:${d1}`;
  if (type === 0xb0 && d2 >= 64) return `cc:${ch}:${d1}`;
  if (type === 0xc0) return `pc:${ch}:${d1}`;
  return null;
}
function webMidiBind() {
  const a = webMidi.access;
  webMidi.inputs = a ? [...a.inputs.values()].filter((i) => i.state !== "disconnected") : [];
  for (const inp of webMidi.inputs) {
    inp.onmidimessage = (m) => {
      const key = webMidiKey(m.data);
      if (key) send({ type: "midi", key, port: inp.name || "Browser-MIDI" });
    };
  }
  showWebMidi();
}
function showWebMidi() {
  const names = webMidi.inputs.map((i) => i.name).filter(Boolean);
  const on = names.length > 0;
  const txt = on ? names.join(", ") : webMidi.access ? "kein Gerät" : "aus";
  for (const b of document.querySelectorAll(".midi-btn")) {
    b.classList.toggle("on", on);
    b.classList.toggle("off", !webMidi.access);
    b.title = webMidi.error ? `MIDI am Gerät: ${webMidi.error}`
      : on ? `MIDI-Controller an diesem Gerät: ${txt}` : webMidi.access
      ? "MIDI ist an, aber kein Controller an diesem Gerät gefunden (USB/Bluetooth anschließen)"
      : "MIDI-Controller an diesem Gerät verbinden (antippen)";
  }
  $("#r-midi span").textContent = `MIDI: ${txt}`;
}
async function enableWebMidi(quiet = false) {
  if (!navigator.requestMIDIAccess) {
    webMidi.error = !window.isSecureContext
      ? "nur über HTTPS möglich – Seite über https://…:8443 öffnen"
      : "dieser Browser kann kein Web MIDI (Chrome, Edge oder Firefox verwenden; iPhone/iPad gehen nicht)";
    showWebMidi();
    if (!quiet) toast(`MIDI am Gerät: ${webMidi.error}`, true);
    return;
  }
  try {
    webMidi.access = await navigator.requestMIDIAccess({ sysex: false });
    webMidi.error = "";
    webMidi.access.onstatechange = webMidiBind;
    localStorage.setItem("rap.webmidi", "1");
    webMidiBind();
    if (!quiet) toast(webMidi.inputs.length ? `MIDI verbunden: ${webMidi.inputs.map((i) => i.name).join(", ")}`
      : "MIDI ist an – Controller anschließen");
  } catch (e) {
    webMidi.error = `Zugriff verweigert (${e.message || e})`;
    localStorage.removeItem("rap.webmidi");
    showWebMidi();
    if (!quiet) toast(`MIDI am Gerät: ${webMidi.error}`, true);
  }
}
function disableWebMidi() {
  for (const i of webMidi.inputs) i.onmidimessage = null;
  if (webMidi.access) webMidi.access.onstatechange = null;
  webMidi.access = null;
  webMidi.inputs = [];
  localStorage.removeItem("rap.webmidi");
  showWebMidi();
  toast("MIDI an diesem Gerät aus");
}
for (const b of document.querySelectorAll(".midi-btn")) {
  b.addEventListener("click", () => (webMidi.access ? disableWebMidi() : enableWebMidi()));
}
if (localStorage.getItem("rap.webmidi")) enableWebMidi(true);
else showWebMidi();
