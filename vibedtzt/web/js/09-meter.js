"use strict";
// ------------------------------------------- Pegelanzeige und Soundkarte

function reportView(bankId) {
  const key = `${state.session?.id}/${bankId}`;
  if (bankId && state.lastView !== key && send({ type: "view", bank: bankId, session: state.session?.id })) state.lastView = key;
}

// Kleine magische Augen (wie im Statusfenster des Servers): Der dunkle Keil
// schließt sich mit steigendem Wert; grün im Normalbereich, bernstein bei
// Warnung, rot ab der kritischen Schwelle. Schnelle Werte werden gemittelt.
const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
const mixRgb = (a, b, t) => a.map((x, i) => x + (b[i] - x) * clamp(t, 0, 1));
const rgbCss = (c, f = 1) => `rgb(${c.map((x) => Math.round(clamp(x * f, 0, 1) * 255)).join(",")})`;
const EYE = {
  greenDim: hex("#1d5a24"), green: hex("#9cf28a"), amber: hex("#ffb020"), red: hex("#ff3020"), off: hex("#1a1d1a"),
};

class Gauge {
  constructor(key, { lo, hi, warn, crit, unit = "%", avg = 1, below = null }) {
    Object.assign(this, { key, lo, hi, warn, crit, unit, avg, below });
    this.samples = [];
    this.value = null;
    this.color = EYE.off;
    this.sweep = 0;
    this.drawn = "";
    this.root = document.querySelector(`.gauge[data-key="${key}"]`);
    this.canvas = this.root.querySelector("canvas");
    this.valEl = this.root.querySelector(".g-val");
  }
  push(v) {
    if (v === null || v === undefined || Number.isNaN(v)) { this.samples = []; this.value = null; return; }
    this.samples.push(v);
    if (this.samples.length > this.avg) this.samples.shift();
    this.value = this.samples.reduce((a, b) => a + b, 0) / this.samples.length;
  }
  get fraction() { return this.value === null ? 0 : clamp((this.value - this.lo) / (this.hi - this.lo), 0, 1); }
  get state() {
    if (this.value === null) return "off";
    return this.value >= this.crit ? "crit" : this.value >= this.warn ? "warn" : "ok";
  }
  get text() {
    if (this.value === null) return "–";
    if (this.below !== null && this.value <= this.lo) return this.below;
    return `${Math.round(this.value)}${this.unit === "%" ? " %" : " " + this.unit}`;
  }
  step(dt) {
    const st = this.state, f = this.fraction;
    const target = st === "off" ? EYE.off : st === "crit" ? EYE.red : st === "warn" ? EYE.amber
      : mixRgb(EYE.greenDim, EYE.green, 0.25 + 0.75 * f);
    const k = Math.min(1, dt * 8);
    this.color = mixRgb(this.color, target, k);
    this.sweep += (360 * f - this.sweep) * k;
  }
  draw(size) {
    const key = `${size}|${rgbCss(this.color)}|${Math.round(this.sweep)}`;
    if (key !== this.drawn) {
      this.drawn = key;
      drawEye(this.canvas, size, this.color, this.sweep);
    }
    if (this.valEl.textContent !== this.text) this.valEl.textContent = this.text;
    this.valEl.className = `g-val ${this.state}`;
  }
}

// sweepDeg: Messinstrument, leuchtet ab 12 Uhr im Uhrzeigersinn (25 % = 3 Uhr …)
function drawEye(canvas, size, color, sweepDeg) {
  const dpr = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(size * dpr)) {
    canvas.width = canvas.height = Math.round(size * dpr);
    canvas.style.width = canvas.style.height = `${size}px`;
  }
  const c = canvas.getContext("2d");
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, size, size);
  const cx = size / 2, cy = size / 2;
  const ring = Math.max(2, size / 22);
  const rOuter = size / 2 - 1;
  // Messingring
  const brass = c.createLinearGradient(0, 0, size, size);
  brass.addColorStop(0, "#f0c879"); brass.addColorStop(0.5, "#b8863f"); brass.addColorStop(1, "#6e4b1f");
  c.beginPath(); c.arc(cx, cy, rOuter, 0, Math.PI * 2); c.fillStyle = brass; c.fill();
  c.beginPath(); c.arc(cx, cy, rOuter - ring, 0, Math.PI * 2); c.fillStyle = "#0a0a08"; c.fill();
  const r0 = rOuter - ring - 1.5;
  // Leuchtschirm
  const g = c.createRadialGradient(cx, cy, r0 * 0.2, cx, cy, r0);
  g.addColorStop(0, rgbCss(mixRgb(color, [1, 1, 1], 0.25)));
  g.addColorStop(0.5, rgbCss(color));
  g.addColorStop(1, rgbCss(color, 0.5));
  c.beginPath(); c.arc(cx, cy, r0, 0, Math.PI * 2); c.fillStyle = g; c.fill();
  // Fächer
  c.strokeStyle = rgbCss(mixRgb(color, [1, 1, 1], 0.35));
  c.globalAlpha = 0.45; c.lineWidth = Math.max(0.6, size / 90);
  for (let a = 0; a < 360; a += 45) {
    const rad = (a * Math.PI) / 180;
    c.beginPath(); c.moveTo(cx, cy); c.lineTo(cx + r0 * Math.cos(rad), cy + r0 * Math.sin(rad)); c.stroke();
  }
  c.globalAlpha = 1;
  // Dunkler Rest: vom Ende des Leuchtsektors im Uhrzeigersinn zurück bis 12 Uhr
  const dark = 360 - sweepDeg;
  if (dark > 0.5) {
    const top = -Math.PI / 2, end = top + (sweepDeg * Math.PI) / 180;
    c.beginPath(); c.moveTo(cx, cy); c.arc(cx, cy, r0 + 0.5, end, top + Math.PI * 2); c.closePath();
    c.fillStyle = "#070a07"; c.fill();
  }
  // Nullmarke bei 12 Uhr
  c.beginPath(); c.moveTo(cx, cy - r0); c.lineTo(cx, cy - r0 * 0.62);
  c.strokeStyle = "#c89b55"; c.lineWidth = Math.max(1, size / 40); c.stroke();
  // Mittelkappe
  c.beginPath(); c.arc(cx, cy, r0 * 0.33, 0, Math.PI * 2);
  c.fillStyle = "#141210"; c.fill(); c.lineWidth = 1; c.strokeStyle = "#3a2f22"; c.stroke();
}

const gauges = {};
function initGauges() {
  if (gauges.level) return;
  gauges.level = new Gauge("level", { lo: -60, hi: 0, warn: -6, crit: -0.5, unit: "dB", avg: 5, below: "Stille" });
  gauges.dsp = new Gauge("dsp", { lo: 0, hi: 100, warn: 50, crit: 70, avg: 5 });
  gauges.cpu = new Gauge("cpu", { lo: 0, hi: 100, warn: 70, crit: 85, avg: 5 });
  gauges.ram = new Gauge("ram", { lo: 0, hi: 100, warn: 80, crit: 90 });
  gauges.temp = new Gauge("temp", { lo: 30, hi: 100, warn: 75, crit: 85, unit: "°C" });
  requestAnimationFrame(animateGauges);
}

let gaugeSize = 52, gaugeLast = 0;
function layoutGauges() {
  const m = $("#meter");
  if (m.classList.contains("hidden")) return;
  const w = m.clientWidth - 8;
  // Fünf Augen plus Regler müssen in die Höhe passen
  const free = m.clientHeight - 30 - 80 - 5 * 26;
  gaugeSize = Math.max(26, Math.floor(Math.min(w, free / 5)));
  for (const g of Object.values(gauges)) g.drawn = "";
}
window.addEventListener("resize", layoutGauges);

function animateGauges(t) {
  const dt = Math.min(0.1, (t - gaugeLast) / 1000 || 0.016);
  gaugeLast = t;
  if (!$("#meter").classList.contains("hidden")) {
    for (const g of Object.values(gauges)) { g.step(dt); g.draw(gaugeSize); }
  }
  requestAnimationFrame(animateGauges);
}

const meter = { clipLatched: false };
function updateMeter(level, sys) {
  initGauges();
  const peak = Math.max(0, ...(level.peak || [0]));
  gauges.level.push(peak > 1e-6 ? 20 * Math.log10(peak) : -120);
  if (sys) {
    for (const k of ["dsp", "cpu", "ram", "temp"]) {
      if (k in sys) {
        // Langsame Werte kommen nur einmal pro Sekunde neu: nur bei Änderung mitteln
        if (sys[k] !== gauges[k].lastRaw) { gauges[k].push(sys[k]); gauges[k].lastRaw = sys[k]; }
      }
    }
  }
  // Übersteuerung: LED bleibt an, bis sie angetippt wird
  if (level.clip > 0) meter.clipLatched = true;
  $("#clip-led").classList.toggle("on", meter.clipLatched);
}
$("#clip-led").addEventListener("click", () => {
  meter.clipLatched = false;
  $("#clip-led").classList.remove("on");
});

let hostVol = null;
function showHostVolume(v) {
  hostVol = v;
  $("#hostvol-val").textContent = v.muted ? "stumm" : `${v.volume}%`;
  $("#hostvol-btn").classList.toggle("muted", !!v.muted);
  if (document.activeElement !== $("#hostvol-range")) $("#hostvol-range").value = v.volume;
  if (document.activeElement !== $("#master-range")) $("#master-range").value = v.volume;
  $("#master-range").disabled = false;
  $("#hostvol-out").textContent = `${v.volume}%`;
  $("#hostvol-mute").classList.toggle("active", !!v.muted);
  $("#hostvol-mute").textContent = v.muted ? "🔈 Ton an" : "🔇 Stumm";
  $("#hostvol-name").textContent = `${v.name} (${v.backend})`;
  showRMuted();
}

async function loadHostVolume() {
  try {
    showHostVolume(await api("GET", "/api/host-volume"));
    $("#hostvol-btn").disabled = false;
  } catch (e) {
    $("#hostvol-val").textContent = "n/v";
    $("#master-range").disabled = true;
    $("#hostvol-btn").title = `Lautstärke der Soundkarte nicht verfügbar: ${e.message}`;
    hostVol = null;
  }
}

let hostVolTimer = null;
function setHostVolume(body, delay = 0) {
  clearTimeout(hostVolTimer);
  hostVolTimer = setTimeout(async () => {
    try { showHostVolume(await api("POST", "/api/host-volume", body)); } catch (e) { handleError(e); }
  }, delay);
}

$("#hostvol-btn").addEventListener("click", async () => {
  const box = $("#hostvol");
  if (!box.classList.contains("hidden")) return box.classList.add("hidden");
  await loadHostVolume();
  if (!hostVol) return toast($("#hostvol-btn").title, true);
  box.classList.remove("hidden");
});
$("#master-range").addEventListener("input", (e) => {
  $("#hostvol-val").textContent = `${e.target.value}%`;
  setHostVolume({ volume: Number(e.target.value) }, 120);
});
$("#master-range").addEventListener("dblclick", () => setHostVolume({ volume: 100 }));
$("#hostvol-range").addEventListener("input", (e) => {
  $("#hostvol-out").textContent = `${e.target.value}%`;
  setHostVolume({ volume: Number(e.target.value) }, 120);
});
$("#hostvol-mute").addEventListener("click", () => setHostVolume({ muted: !hostVol?.muted }));
$("#hostvol-100").addEventListener("click", () => setHostVolume({ volume: 100 }));
$("#hostvol-close").addEventListener("click", () => $("#hostvol").classList.add("hidden"));
