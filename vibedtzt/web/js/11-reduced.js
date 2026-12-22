"use strict";
// ------------------------------------------------- Ansicht: Reduziert / Komplex / Bearbeiten

// Reduziert ist für Handy und Tablet gedacht: ohne gespeicherte Wahl startet ein
// Touch-Gerät reduziert, ein Rechner mit Maus in der komplexen Ansicht.
state.view = localStorage.getItem("rap.view")
  || (matchMedia("(pointer: coarse)").matches ? "reduced" : "complex");
const isReduced = () => state.view === "reduced" && !state.editing;

function setMode(mode) {
  if (mode === "edit") {
    if (state.editing) return;
    if (state.mutes.locked) return flashLock();
    state.editing = true;
  } else {
    state.view = mode;
    localStorage.setItem("rap.view", mode);
    if (state.editing) { state.editing = false; closePanels(); }
  }
  render();
}
for (const b of document.querySelectorAll(".mode-switch button")) {
  b.addEventListener("click", () => setMode(b.dataset.mode));
}
function showMode() {
  const cur = state.editing ? "edit" : state.view;
  document.body.classList.toggle("reduced", isReduced());
  $("#rside").classList.toggle("hidden", !isReduced());
  for (const b of document.querySelectorAll(".mode-switch button")) {
    b.classList.toggle("on", b.dataset.mode === cur);
    if (b.dataset.mode === "edit") b.classList.toggle("locked-out", state.mutes.locked && !state.editing);
  }
}

function renderReduced() {
  showMode();
  const s = state.session;
  $("#r-banks").replaceChildren(...(s?.banks || []).map((bk, i) =>
    el("button", { class: i === state.bankIndex ? "active" : "", textContent: String(i + 1), title: bk.name,
      dataset: { bank: bk.id }, style: `--bank:${bk.color || "#3a6ea5"}`, onclick: () => setBankIndex(i) })));
  updateRSide();
}

// Ebenen-Felder A/B: Vorschaubild, Restzeit und Balken des laufenden Clips
function updateRSide() {
  if (!isReduced()) return;
  const l = state.layers || {};
  for (const [id, cur] of [["#r-layer-a", l.a], ["#r-layer-b", l.b]]) {
    const slot = $(id);
    const b = cur ? findButton(cur) : null;
    slot.classList.toggle("busy", !!cur);
    const img = slot.querySelector(".r-thumb");
    const src = b?.file && mediaFor(b.file)?.thumb ? `/api/thumb/${encPath(b.file)}` + (b.start > 0 && !isImage(b) ? `?t=${(+b.start).toFixed(3)}` : "") : "";
    if ((img.getAttribute("src") || "") !== src) src ? img.setAttribute("src", src) : img.removeAttribute("src");
    slot.style.background = b ? (b.color || "#1e2026") : "";
    const v = cur ? state.voices.filter((x) => x.button === cur).pop() : null;
    let frac = 0, txt = "";
    if (v && v.duration > 0) {
      const pos = v.loop ? v.position % v.duration : v.position;
      frac = Math.min(1, pos / v.duration);
      const sp = b?.speed || 1;
      txt = v.loop ? `⟳ ${fmtTime(pos / sp)}` : fmtTime((v.duration - pos) / sp);
    } else if (cur) txt = b?.kind === "live" ? "◉" : isImage(b) ? "∞" : "";
    slot.querySelector("u i").style.width = `${frac * 100}%`;
    slot.querySelector(".r-time").textContent = txt;
    slot.title = (cur ? `Ebene ${slot.dataset.layer}: ${plLabel(cur)} – antippen stoppt` : `Ebene ${slot.dataset.layer} ist frei`) +
      "\nClip hierher ziehen spielt ihn auf dieser Ebene";
  }
  for (const t of $("#r-banks").children) {
    const bk = state.session?.banks.find((x) => x.id === t.dataset.bank);
    t.classList.toggle("playing", !!bk?.buttons.some((b) => state.voices.some((v) => v.button === b.id)));
    t.classList.toggle("muted", state.mutes.banks.has(t.dataset.bank));
  }
  const lk = $("#r-lock");
  lk.classList.toggle("active", state.mutes.locked);
  lk.textContent = state.mutes.locked ? "🔒 Gesperrt" : "🔓 Sperren";
}
for (const id of ["#r-layer-a", "#r-layer-b"]) {
  $(id).addEventListener("click", (e) => {
    const cur = state.layers?.[e.currentTarget.dataset.layer.toLowerCase()];
    if (cur && !send({ type: "stop", button: cur })) api("POST", `/api/stop/${cur}`).catch(handleError);
  });
}
$("#r-lock").addEventListener("click", () => $("#lock-btn").click());
$("#r-fade").addEventListener("click", () => $("#fade-all").click());
$("#r-stop").addEventListener("pointerdown", (ev) => {
  ev.preventDefault();
  if (!send({ type: "stop_all", fade_out: 0 })) api("POST", "/api/stop_all", { fade_out: 0 }).catch(handleError);
});

// Pegel (L/R) – antippen schaltet die Soundkarte am Server stumm
const rPeak = [0, 0];
function updateRMeter(level) {
  if (!isReduced()) return;
  const bars = document.querySelectorAll("#r-meter .r-bar i");
  const portrait = matchMedia("(orientation: portrait)").matches;
  (level.peak || []).slice(0, 2).forEach((p, i) => {
    const db = p > 1e-6 ? 20 * Math.log10(p) : -120;
    const v = clamp((db + 60) / 60, 0, 1);
    rPeak[i] = Math.max(v, rPeak[i] * 0.85);  // schnell hoch, langsam runter
    const rest = `${((1 - rPeak[i]) * 100).toFixed(1)}%`;
    if (portrait) { bars[i].style.width = rest; bars[i].style.height = ""; }
    else { bars[i].style.height = rest; bars[i].style.width = ""; }
  });
  if ((level.peak || []).length === 1) bars[1].style.cssText = bars[0].style.cssText;
}
$("#r-meter").addEventListener("click", () => {
  if (!hostVol) return toast("Lautstärke der Soundkarte am Server ist nicht verfügbar", true);
  setHostVolume({ muted: !hostVol.muted });
});
function showRMuted() { $("#r-meter").classList.toggle("muted", !!hostVol?.muted); }

// Status-LEDs: grün = gut, gelb = Achtung, rot = Problem, grau = unbekannt
state.health = {};
let lastXruns = null, xrunAt = 0, lastSys = {};
function ledLevel(v, warn, bad) { return v == null ? "" : v >= bad ? "r" : v >= warn ? "y" : "g"; }
function updateLeds(sys, health) {
  if (sys) lastSys = sys;
  if (health) {
    if (lastXruns !== null && health.xruns > lastXruns) xrunAt = Date.now();
    lastXruns = health.xruns;
    state.health = health;
  }
  if (!isReduced()) return;
  const h = state.health, sy = lastSys, now = Date.now();
  const ws = state.ws?.readyState === WebSocket.OPEN;
  const leds = {
    dsp: [ledLevel(sy.dsp, 50, 75), `Mixer-Last ${sy.dsp ?? "–"} %`],
    cpu: [ledLevel(sy.cpu, 70, 90), `CPU ${sy.cpu ?? "–"} %`],
    ram: [ledLevel(sy.ram, 80, 92), `RAM ${sy.ram ?? "–"} %`],
    temp: [ledLevel(sy.temp, 70, 85), sy.temp == null ? "Temperatur unbekannt" : `CPU-Temperatur ${sy.temp} °C`],
    audio: [h.xruns == null ? "" : now - xrunAt < 10000 ? "r" : "g",
      now - xrunAt < 10000 ? "Audio-Aussetzer in den letzten 10 s" : `Audio ok (Aussetzer gesamt: ${h.xruns ?? "–"})`],
    video: [h.video == null ? "" : h.video ? "g" : "r", h.video == null ? "Video aus" : h.video ? "Video (mpv) bereit" : "Video nicht verfügbar"],
    net: [!ws ? "r" : net.rtt == null ? "g" : ledLevel(net.rtt, 60, 250), ws ? `Verbunden, Laufzeit ${net.rtt ?? "–"} ms` : "Keine Verbindung zum Server"],
    err: [h.error_t && Date.now() / 1000 - h.error_t < 60 ? "r" : "g", h.error ? `Letzter Fehler: ${h.error}` : "Keine Fehler"],
  };
  for (const p of $("#r-leds").children) {
    const [cls, title] = leds[p.dataset.led];
    p.className = cls;
    p.title = title;
  }
}

// Clip auf Ebene A/B ziehen. Video-Knöpfe starten im Modus „Reduziert“ beim
// Loslassen (damit Ziehen möglich ist); Audio startet sofort beim Antippen.
function reducedPointerDown(ev, b, btn) {
  ev.preventDefault();
  if (b.kind !== "video") {
    press(b.id);
    btn.classList.remove("flash"); void btn.offsetWidth; btn.classList.add("flash");
    return;
  }
  const x0 = ev.clientX, y0 = ev.clientY;
  const ghost = $("#r-ghost");
  let dragging = false, over = null;
  btn.setPointerCapture(ev.pointerId);
  const slotAt = (x, y) => document.elementFromPoint(x, y)?.closest(".r-slot");
  const move = (e) => {
    if (!dragging && Math.hypot(e.clientX - x0, e.clientY - y0) > 12) {
      dragging = true;
      btn.classList.add("lifted");
      const thumb = btn.querySelector(".thumb");
      ghost.replaceChildren(...(thumb ? [el("img", { src: thumb.src, alt: "" })] : []));
      ghost.style.setProperty("--c", b.color);
      ghost.classList.remove("hidden");
    }
    if (!dragging) return;
    ghost.style.left = `${e.clientX}px`;
    ghost.style.top = `${e.clientY}px`;
    const s = slotAt(e.clientX, e.clientY);
    if (s !== over) { over?.classList.remove("drop"); over = s; over?.classList.add("drop"); }
  };
  const up = (e) => {
    btn.removeEventListener("pointermove", move);
    btn.removeEventListener("pointerup", up);
    btn.removeEventListener("pointercancel", up);
    ghost.classList.add("hidden");
    btn.classList.remove("lifted");
    over?.classList.remove("drop");
    if (e.type === "pointercancel") return;
    if (!dragging) {
      press(b.id);
      btn.classList.remove("flash"); void btn.offsetWidth; btn.classList.add("flash");
    } else if (over) {
      const layer = over.dataset.layer;
      if (!send({ type: "press", button: b.id, layer })) {
        api("POST", "/api/layer", { target: layer })
          .then(() => api("POST", `/api/press/${b.id}`)).catch(handleError);
      }
    }
  };
  btn.addEventListener("pointermove", move);
  btn.addEventListener("pointerup", up);
  btn.addEventListener("pointercancel", up);
}
