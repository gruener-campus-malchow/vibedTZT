"use strict";
/* vibedTZT – Weboberfläche (ohne Build-Schritt, ohne externe Abhängigkeiten) */

const $ = (sel) => document.querySelector(sel);
const el = (tag, props = {}, ...children) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v;
    else if (k === "dataset") Object.assign(e.dataset, v);
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e[k] = v;
  }
  for (const c of children) if (c != null) e.append(c);
  return e;
};


const state = {
  session: null,          // aktive Session (vom Server)
  sessions: [],
  pool: [],
  loadErrors: {},
  bankIndex: Number(localStorage.getItem("rap.bank") || 0),
  editing: false,
  selected: null,         // Knopf-ID im Editor
  voices: [],
  btnEls: new Map(),      // Knopf-ID -> DOM-Element
  ws: null,
  saveTimer: null,
  savePending: false,
};

// ------------------------------------------------------------------ API

class AuthError extends Error {}

const live = { sources: [], modes: {}, loaded: false };  // Live-Ebene: Quellen und Mischarten vom Server

async function api(method, path, body) {
  const opts = { method, headers: {}, credentials: "same-origin" };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  if (r.status === 401 && path !== "/api/login") {
    showLogin();
    throw new AuthError("Nicht angemeldet");
  }
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) {
    let msg = data?.detail ?? r.statusText;
    if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join(", ");
    const err = new Error(msg);
    err.status = r.status;
    throw err;
  }
  return data;
}

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("err", isError);
  t.classList.remove("hidden");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.add("hidden"), isError ? 5000 : 2500);
}

function handleError(e) {
  if (!(e instanceof AuthError)) toast(e.message, true);
}

// ---------------------------------------------------------------- Login

function showLogin() {
  $("#main").classList.add("hidden");
  $("#meter").classList.add("hidden");
  $("#hostvol").classList.add("hidden");
  document.body.classList.remove("with-meter");
  closePanels();
  $("#login").classList.remove("hidden");
  $("#login-pw").focus();
  if (state.ws) { state.ws.onclose = null; state.ws.close(); state.ws = null; }
}

$("#login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#login-error").textContent = "";
  try {
    await api("POST", "/api/login", { password: $("#login-pw").value });
    $("#login-pw").value = "";
    await start();
  } catch (e) {
    $("#login-error").textContent = e.message;
  }
});

$("#logout").addEventListener("click", async () => {
  await api("POST", "/api/logout").catch(() => {});
  showLogin();
});

// ------------------------------------------------------------ WebSocket

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  state.ws = ws;
  ws.onopen = () => {
    state.lastView = null;
    net.reconnects++;
    net.sent = net.received = 0;
    if (state.session) reportView(bank()?.id);
    $("#conn").classList.add("ok");
    $("#conn").title = "Verbunden";
  };
  ws.onclose = (ev) => {
    $("#conn").classList.remove("ok");
    $("#conn").title = "Getrennt – verbinde neu …";
    if (ev.code === 4401) return showLogin();
    setTimeout(() => { if (state.ws === ws) connect(); }, 1000);
  };
  ws.onmessage = (ev) => onMessage(JSON.parse(ev.data));
}

function send(msg) {
  if (state.ws?.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify(msg));
    return true;
  }
  return false;
}

// Netzwerkstatistik für das Statusfenster: Laufzeit des letzten Pings,
// verlorene Pings und Neuverbindungen werden beim nächsten Ping mitgeschickt.
const net = { rtt: null, sent: 0, received: 0, reconnects: -1 };
setInterval(() => {
  if (send({ type: "ping", t: performance.now(), rtt: net.rtt, lost: Math.max(0, net.sent - net.received - 1),
             reconnects: Math.max(0, net.reconnects) })) net.sent++;
}, 2000);

async function onMessage(msg) {
  switch (msg.type) {
    case "state":
      state.voices = msg.voices;
      if (msg.ready) state.videoReady = new Set(msg.ready);
      if (msg.pingpong) state.pingpongReady = new Set(msg.pingpong);
      if (msg.mutes) setMutes(msg.mutes);
      if (msg.layers) setLayers(msg.layers);
      updateLive();
      if (msg.level) { updateMeter(msg.level, msg.sys); updateRMeter(msg.level); }
      updateLeds(msg.sys, msg.health);
      break;
    case "host_volume":
      showHostVolume(msg);
      break;
    case "pong": {
      const rtt = performance.now() - msg.t;
      net.rtt = Math.round(rtt * 10) / 10;
      net.received++;
      $("#conn").title = `Verbunden – Netzwerk-Laufzeit ${rtt.toFixed(0)} ms`;
      break;
    }
    case "error":
      toast(msg.message, true);
      break;
    case "midi":
      onMidi(msg);
      break;
    case "session_changed":
      if (state.session && msg.id === state.session.id && !state.savePending) loadActive().catch(handleError);
      break;
    case "active_changed":
      await loadActive().catch(handleError);
      await loadSessions().catch(handleError);
      break;
    case "sessions_changed":
      loadSessions().catch(handleError);
      break;
    case "pool_changed":
      loadPool().catch(handleError);
      break;
    case "composition":
      toast(msg.error ? `Komposition fehlgeschlagen: ${msg.error}` : `Komposition gespeichert: ${msg.name}`, !!msg.error);
      break;
  }
}

// --------------------------------------------------------------- Laden

async function loadActive() {
  const data = await api("GET", "/api/active");
  state.session = data.session;
  state.loadErrors = data.load_errors || {};
  state.voices = data.voices || [];
  render();
}

async function loadSessions() {
  const data = await api("GET", "/api/sessions");
  state.sessions = data.sessions;
  renderSessionSelect(data.active);
  renderSessionList(data.active);
}

async function loadPool() {
  state.pool = await api("GET", "/api/pool");
  renderPool();
  if (state.selected) updateFileButton(currentButton()?.file);
  if (!$("#picker").classList.contains("hidden")) renderPicker();
}

async function start() {
  $("#login").classList.add("hidden");
  $("#main").classList.remove("hidden");
  $("#meter").classList.remove("hidden");
  document.body.classList.add("with-meter");
  initGauges();
  layoutGauges();
  loadHostVolume();
  await Promise.all([loadActive(), loadSessions(), loadPool()]);
  connect();
}

// ------------------------------------------------------------ Speichern

function scheduleSave() {
  state.savePending = true;
  state.saveSeq = (state.saveSeq || 0) + 1;
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(saveNow, 300);
}

async function saveNow() {
  clearTimeout(state.saveTimer);
  if (!state.session || !state.savePending) return;
  const seq = state.saveSeq;
  try {
    // Die lokale Kopie ist maßgeblich; der Server prüft und speichert sie.
    await api("PUT", `/api/sessions/${state.session.id}`, state.session);
  } catch (e) {
    handleError(e);
    state.savePending = false;
    await loadActive().catch(() => {});
    return;
  }
  if (seq === state.saveSeq) state.savePending = false;
}

// ------------------------------------------------------------ Hilfen

const bank = () => state.session?.banks[Math.min(state.bankIndex, state.session.banks.length - 1)];
const currentButton = () => bank()?.buttons.find((b) => b.id === state.selected) ?? findButton(state.selected);
const findButton = (id) => {
  for (const bk of state.session?.banks ?? []) for (const b of bk.buttons) if (b.id === id) return b;
  return null;
};
const newId = () => Math.random().toString(16).slice(2, 12);
const fmtTime = (s) => {
  s = Math.max(0, Math.round(s));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};
const fmtSize = (n) => (n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.round(n / 1e3)} kB`);

function setBankIndex(i) {
  state.bankIndex = i;
  localStorage.setItem("rap.bank", i);
  render();
}
