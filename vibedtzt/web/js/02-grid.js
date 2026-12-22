"use strict";
// ------------------------------------------------------------ Rendern

function render() {
  document.body.classList.toggle("editing", state.editing);
  showMode();
  const grid = $("#grid");
  grid.replaceChildren();
  state.btnEls.clear();
  const s = state.session;
  const hint = $("#empty-hint");

  if (!s) {
    $("#bank-tabs").replaceChildren();
    $("#bank-select").replaceChildren();
    document.body.classList.remove("compact-banks");
    hint.textContent = state.sessions.length
      ? "Keine aktive Session. Wähle oben eine Session aus."
      : "Noch keine Session vorhanden. Lege über ⋯ eine neue an.";
    hint.classList.remove("hidden");
    $("#notice").classList.add("hidden");
    return;
  }
  hint.classList.add("hidden");
  if (state.plSession !== s.id) plLoadDraft();
  renderPlaylist();
  renderAgainStd();
  if (state.bankIndex >= s.banks.length) state.bankIndex = 0;

  // Bank-Reiter
  $("#bank-tabs").replaceChildren(
    ...s.banks.map((bk, i) =>
      el("button", { class: i === state.bankIndex ? "active" : "", textContent: bk.name, dataset: { bank: bk.id },
        style: `--bank:${bk.color || "transparent"}`,
        onclick: () => setBankIndex(i) })
    )
  );

  renderBankSelect();
  updateBankMode();

  const bk = bank();
  reportView(bk.id);
  $("#bank-name").value = bk.name;
  $("#bank-rows").value = bk.rows;
  $("#bank-color").value = bk.color || "#3a6ea5";
  $("#bank-cols").value = bk.cols;
  grid.style.setProperty("--rows", bk.rows);
  grid.style.setProperty("--cols", bk.cols);
  showKbdFit(bk);

  const byCell = new Map();
  let outside = 0;
  for (const b of bk.buttons) {
    if (b.row >= bk.rows || b.col >= bk.cols) { outside++; continue; }
    const key = `${b.row},${b.col}`;
    if (!byCell.has(key)) byCell.set(key, b);
  }

  for (let r = 0; r < bk.rows; r++) {
    for (let c = 0; c < bk.cols; c++) {
      const b = byCell.get(`${r},${c}`);
      const cell = el("div", { class: b ? "cell" : "cell empty", dataset: { row: r, col: c } });
      if (b) cell.append(makeButton(b));
      else if (state.editing) {
        // Leeres Feld: als Audio- oder Video-Knopf anlegen
        cell.append(el("div", { class: "new-choice three" },
          el("button", { class: "new-audio", title: "Neuer Audio-Knopf", onclick: () => createButton(r, c, "audio") },
            el("span", { class: "big", textContent: "♪" }), el("span", { textContent: "Audio" })),
          el("button", { class: "new-video", title: "Neuer Video- oder Bild-Knopf", onclick: () => createButton(r, c, "video") },
            el("span", { class: "big", textContent: "🎞" }), el("span", { textContent: "Video/Bild" })),
          el("button", { class: "new-live", title: "Neue Live-Ebene (Kamera, Capture-Karte, Stream)", onclick: () => createButton(r, c, "live") },
            el("span", { class: "big", textContent: "◉" }), el("span", { textContent: "Live" }))));
      }
      grid.append(cell);
    }
  }

  // Hinweise
  const notes = [];
  const missing = Object.keys(state.loadErrors);
  if (missing.length) notes.push(`Nicht ladbar: ${missing.join(", ")}`);
  if (outside && state.editing) notes.push(`${outside} Knopf/Knöpfe liegen außerhalb des Rasters (Zeilen/Spalten vergrößern).`);
  $("#notice").textContent = notes.join(" · ");
  $("#notice").classList.toggle("hidden", !notes.length);

  updateLive();
  showMutes();
  renderReduced();
  if (state.selected) fillEditor();
}

// ---------------------------------------------------------------- MIDI

const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
function midiText(key, short = false) {
  if (!key) return "–";
  const [kind, ch, num] = key.split(":");
  const n = Number(num);
  if (kind === "note") {
    const name = `${NOTE_NAMES[n % 12]}${Math.floor(n / 12) - 1}`;
    return short ? name : `Note ${name} (${n}) · Kanal ${ch}`;
  }
  if (kind === "cc") return short ? `CC${n}` : `CC ${n} · Kanal ${ch}`;
  return short ? `PC${n}` : `Programm ${n} · Kanal ${ch}`;
}

// Lernmodus: das nächste MIDI-Signal wird dem Knopf (oder „Alles stoppen“) zugeordnet
state.midiLearn = null; // { target: "button", id } | { target: "stop_all" }

function setMidiLearn(learn) {
  state.midiLearn = learn;
  $("#ed-midi-learn").classList.toggle("learning", learn?.target === "button");
  $("#ed-midi-learn").textContent = learn?.target === "button" ? "Warte auf MIDI …" : "Lernen";
  $("#stop-midi-learn").classList.toggle("learning", learn?.target === "stop_all");
  $("#stop-midi-learn").textContent = learn?.target === "stop_all" ? "Warte auf MIDI …" : "Lernen";
}

function onMidi(msg) {
  const learn = state.midiLearn;
  if (learn && state.session) {
    if (learn.target === "button") {
      const b = findButton(learn.id);
      if (b) { b.midi = msg.key; scheduleSave(); render(); fillEditor(); }
    } else {
      state.session.midi_stop_all = msg.key;
      scheduleSave();
      $("#stop-midi-text").textContent = midiText(msg.key);
    }
    setMidiLearn(null);
    toast(`MIDI zugeordnet: ${msg.text}`);
    return;
  }
  const hint = $("#ed-midi-hint");
  if (!$("#editor").classList.contains("hidden")) {
    hint.textContent = `Zuletzt empfangen: ${msg.text} (${msg.port})` +
      (msg.buttons.length || msg.stop_all ? "" : " – keinem Knopf zugeordnet");
  }
}

async function showMidiStatus() {
  const hint = $("#ed-midi-hint");
  try {
    const st = await api("GET", "/api/midi");
    hint.textContent = !st.available ? (st.error || "MIDI ist am Server nicht verfügbar.")
      : st.ports.length ? `Verbunden: ${st.ports.join(", ")}`
      : "Kein MIDI-Gerät am Server verbunden (USB anstecken oder per Bluetooth koppeln).";
  } catch { hint.textContent = ""; }
}

$("#ed-midi-learn").addEventListener("click", () => {
  setMidiLearn(state.midiLearn?.target === "button" ? null : { target: "button", id: state.selected });
});
$("#ed-midi-clear").addEventListener("click", () => {
  setMidiLearn(null);
  editField("midi", null);
  $("#ed-midi-text").textContent = "–";
});
$("#stop-midi-learn").addEventListener("click", () => {
  setMidiLearn(state.midiLearn?.target === "stop_all" ? null : { target: "stop_all" });
});
$("#stop-midi-clear").addEventListener("click", () => {
  if (!state.session) return;
  setMidiLearn(null);
  state.session.midi_stop_all = null;
  scheduleSave();
  $("#stop-midi-text").textContent = "–";
});

const LIVE_SHORT = { screen: "Aufhellen", lighten: "Heller", add: "Addieren", multiply: "Multipl.", difference: "Differenz",
  over: "Darüber", pip: "Bild im Bild", key: "Key" };

function liveSourceName(src) {
  const s = (live.sources || []).find((x) => x.value === src);
  return s ? s.label : src;
}

// Bild = Video-Knopf mit Bilddatei
const IMAGE_RE = /\.(jpe?g|png|webp|bmp|tiff?)$/i;
const isImage = (b) => b?.kind === "video" && !!b.file && IMAGE_RE.test(b.file);
// Passt eine Pool-Datei zur Knopfart? (Video-Knöpfe nehmen Videos und Bilder)
const fitsKind = (f, kind) => (f.kind || "audio") === kind || (kind === "video" && f.kind === "image");
const fileIcon = (f) => (f.kind === "video" ? "🎞" : f.kind === "image" ? "🖼" : "♪");

function buttonTags(b) {
  const t = [];
  if (b.kind === "live") {
    t.push([`◉ ${LIVE_SHORT[b.live_mode] || b.live_mode}`, "Mischart der Live-Ebene"]);
    if (b.live_opacity < 1) t.push([`${Math.round(b.live_opacity * 100)}%`, "Deckkraft"]);
    if (b.live_mirror) t.push(["⇋", "Gespiegelt"]);
    if (b.midi) t.push([`🎹 ${midiText(b.midi, true)}`, `MIDI: ${midiText(b.midi)}`]);
    return t;
  }
  if (!b.overlay) t.push(["⛔ Andere", b.kind === "video" ? "Stoppt laufende Audio-Sounds" : "Andere stoppen"]);
  const image = isImage(b);
  if (b.volume !== 1 && !image) t.push([`🔊 ${Math.round(b.volume * 100)}%`, "Lautstärke"]);
  const video = b.kind === "video";
  if (b.speed !== 1 && !image) t.push(video ? [`${+b.speed.toFixed(2)}×`, "Speed"] : b.keep_pitch
    ? [`${+b.speed.toFixed(2)}× ♪`, "Speed, Tonhöhe bleibt"]
    : [`${+b.speed.toFixed(2)}×`, "Speed (mit Tonhöhe)"]);
  if (video && b.mute && !image) t.push(["🔇 stumm", "Video ohne Ton"]);
  if (video && b.preload && b.file) t.push(["⚡", "Vorgeladen (startet ohne Ladezeit); blass = wird gerade geladen", "preload"]);
  if (b.fade_in > 0) t.push([`↗ ${+b.fade_in.toFixed(1)}s`, "Fade-in"]);
  if (b.fade_out > 0) t.push([`↘ ${+b.fade_out.toFixed(1)}s`, "Fade-out"]);
  if (b.midi) t.push([`🎹 ${midiText(b.midi, true)}`, `MIDI: ${midiText(b.midi)}`]);
  return t;
}

function makeButton(b) {
  const tags = buttonTags(b);
  const info = b.kind !== "live" && b.file ? mediaFor(b.file) : null;
  const image = isImage(b);
  const dur = image ? b.image_time : info?.duration ? info.duration / (b.speed || 1) : null;
  const btn = el("button", {
    class: `btn kind-${b.kind || "audio"}` + (image ? " kind-image" : "") + (b.key ? " has-key" : "") + (info?.thumb ? ` has-thumb thumb-${info.kind === "image" ? "video" : info.kind}` : "") + ((b.kind === "live" ? b.live_source : b.file) ? "" : " nofile") + (state.selected === b.id && state.editing ? " selected" : ""),
    style: `--c:${b.color}`,
    title: [b.label || (b.kind === "live" ? (b.live_source || "Keine Live-Quelle") : b.file ? baseName(b.file) : "Keine Datei zugeordnet"),
      b.kind === "live" ? b.live_source : b.file, ...tags.map((t) => t[1] + ": " + t[0])]
      .filter(Boolean).join("\n"),
    dataset: { id: b.id },
  },
    ...(info?.thumb ? [el("img", { class: "thumb", alt: "", draggable: false,
      src: `/api/thumb/${encPath(b.file)}` + (b.kind === "video" && !image && b.start > 0 ? `?t=${(+b.start).toFixed(3)}` : ""),
      onerror: (e) => e.target.remove() })] : []),
    el("span", { class: "progress" }),
    makeGrip(b),
    el("span", { class: "tags" }, ...tags.map(([txt, , cls]) => el("span", { class: "tag" + (cls ? " " + cls : ""), textContent: txt }))),
    el("span", { class: "count hidden" }),
    ...(b.key ? [el("span", { class: "key", textContent: b.key, title: `Taste ${b.key}` })] : []),
    el("span", { class: "label", textContent: b.label || (b.kind === "live" ? liveSourceName(b.live_source) || "Live"
      : b.file ? baseName(b.file).replace(/\.[^.]+$/, "") : "—") }),
    el("span", { class: "time" }),
    el("span", { class: "quick" },
      el("span", { class: "dur", textContent: dur ? fmtTime(dur) : image ? "∞" : "",
        title: image ? (dur ? `Standzeit ${fmtTime(dur)}` : "Bleibt stehen, bis es gestoppt oder ersetzt wird") : dur ? `Spieldauer ${fmtTime(dur)}` : "" }),
      el("span", { class: "fname", textContent: b.kind === "live" ? (b.live_source ? "◉ " + b.live_source : "keine Quelle")
        : b.file ? baseName(b.file) : "keine Datei" }),
      ...quickSwitches(b)),
  );
  btn.addEventListener("pointerdown", (ev) => onButtonPointerDown(ev, b, btn));
  btn.addEventListener("contextmenu", (ev) => ev.preventDefault());
  state.btnEls.set(b.id, btn);
  return btn;
}

// Griff oben links: Bearbeiten = zum Tauschen ziehen, Spielen = an die Playlist hängen
function makeGrip(b) {
  const pos = [];
  state.pl.items.forEach((id, i) => { if (id === b.id) pos.push(i + 1); });
  const g = el("span", {
    class: "grip" + (pos.length ? " in-pl" : "") + (pos.includes(state.pl.pos + 2) ? " pl-next" : ""),
    title: (pos.length ? `In der Playlist an Position ${pos.join(", ")}\n` : "") +
      "Spielen: antippen hängt den Knopf an die Playlist an\nBearbeiten: ziehen, um mit einem anderen Knopf zu tauschen",
    onpointerdown: (ev) => {
      ev.stopPropagation(); ev.preventDefault();
      if (ev.button !== 0 && ev.pointerType === "mouse") return;
      const btn = ev.currentTarget.closest(".btn");
      if (state.editing) return startDrag(ev, b, btn, true);
      if (state.mutes.locked) return flashLock();
      plAdd(b.id);
    },
  },
    el("span", { class: "g-edit", textContent: "⇄" }),
    el("span", { class: "g-play", textContent: pos.length ? (pos.length > 1 ? `${pos[0]}+` : String(pos[0])) : "＋" }));
  return g;
}

// Vorschaubild und Spieldauer vom Server (einmal je Datei, danach zwischengespeichert)
state.media = new Map();
function mediaFor(file) {
  const m = state.media.get(file);
  if (m) return m === "pending" ? null : m;
  state.media.set(file, "pending");
  api("GET", `/api/media-info/${encPath(file)}`)
    .then((info) => { state.media.set(file, info); refreshButtonsWith(file); })
    .catch(() => state.media.set(file, { duration: null, thumb: false }));
  return null;
}
function refreshButtonsWith(file) {
  let changed = false;
  for (const [id, btn] of state.btnEls) {
    const b = findButton(id);
    if (b?.file === file && b.kind !== "live") { btn.replaceWith(makeButton(b)); changed = true; }
  }
  if (changed) { updateLive(); showMutes(); }
}
function refreshGrips() {
  for (const [id, btn] of state.btnEls) {
    const b = findButton(id);
    if (b) btn.querySelector(".grip")?.replaceWith(makeGrip(b));
  }
}

// Schnell-Schalter in der unteren Leiste des Knopfs (Loop, Pingpong, Standbild, Stumm)
function quickSwitches(b) {
  if (b.kind === "live") return [];
  const video = b.kind === "video", image = isImage(b);
  const sw = (cls, on, title, action) => el("span", {
    class: `q ${cls}` + (on ? " on" : ""), title,
    onpointerdown: (ev) => {
      ev.stopPropagation(); ev.preventDefault();
      if (state.mutes.locked) { flashLock(); return; }
      action();
    },
  });
  const list = image ? [] : [sw("q-loop", b.loop, b.loop ? "Loop an – antippen zum Ausschalten" : "Loop aus – antippen zum Einschalten",
    () => quickToggle(b, "loop"))];
  if (video && !image) {
    const pp = b.loop && b.pingpong;
    list.push(sw("q-pp", pp,
      pp ? "Loop vorwärts/rückwärts an (blass = wird noch vorbereitet)" : "Loop vorwärts/rückwärts einschalten (schaltet Loop mit ein)",
      () => quickToggle(b, "pingpong")));
    list.push(sw("q-hold", b.hold_last_frame, b.hold_last_frame ? "Letztes Bild bleibt stehen – antippen zum Ausschalten"
      : "Letztes Bild stehen lassen", () => quickToggle(b, "hold_last_frame")));
  }
  if (image && !b.image_time) {
    list.push(sw("q-again again-stop", true, "Nochmal drücken: stoppt (Bild ohne Standzeit)",
      () => toast("Ein Bild ohne Standzeit wird mit „Nochmal drücken“ immer gestoppt")));
    return list;
  }
  const mode = b.toggle ? (b.again || "std") : "multi";
  const eff = mode === "std" ? againDefault() : mode;
  list.push(sw(`q-again again-${eff}` + (mode === "std" ? " is-std" : ""), true,
    (mode === "std" ? `Std – Standard der Session: ${AGAIN_TITLES[eff]}` : AGAIN_TITLES[mode])
      + "\nAntippen wechselt: Std → Stopp → Pause → An den Anfang", () => quickAgain(b)));
  if (!image) list.push(sw("mute", false, "Diesen Knopf stummschalten (für alle Geräte)", () => toggleMute(b.id)));
  return list;
}
const AGAIN_TITLES = {
  stop: "Nochmal drücken: stoppt",
  pause: "Nochmal drücken: pausiert / setzt fort",
  restart: "Nochmal drücken: springt an den Anfang",
  std: "Nochmal drücken: Standard der Session",
  multi: "Nochmal drücken: startet zusätzlich",
};
const AGAIN_CYCLE = { std: "stop", stop: "pause", pause: "restart", restart: "std", multi: "std" };
const againDefault = () => state.session?.again_default || "stop";
function quickAgain(b) {
  const mode = b.toggle ? (b.again || "std") : "multi";
  b.toggle = true;
  b.again = AGAIN_CYCLE[mode];
  scheduleSave();
  const btn = state.btnEls.get(b.id);
  if (btn) { btn.replaceWith(makeButton(b)); updateLive(); showMutes(); }
  if (state.selected === b.id && state.editing) fillEditor();
  toast(b.again === "std" ? `Std (Standard): ${AGAIN_TITLES[againDefault()]}` : AGAIN_TITLES[b.again]);
}
// Standard-Leiste oben links: gilt für alle Knöpfe auf „Std“
function renderAgainStd() {
  const cur = againDefault();
  for (const x of $("#again-std").querySelectorAll("button")) x.classList.toggle("active", x.dataset.again === cur);
}
$("#again-std").addEventListener("click", (e) => {
  const x = e.target.closest("button[data-again]");
  if (!x || !state.session) return;
  if (state.mutes.locked) return flashLock();
  if (state.session.again_default === x.dataset.again) return;
  state.session.again_default = x.dataset.again;
  scheduleSave();
  render();
  toast(`Standard: ${AGAIN_TITLES[x.dataset.again]}`);
});
function quickToggle(b, field) {
  if (field === "pingpong") {
    const on = !(b.loop && b.pingpong);
    b.pingpong = on;
    if (on) b.loop = true;
  } else {
    b[field] = !b[field];
  }
  scheduleSave();
  const btn = state.btnEls.get(b.id);
  if (btn) { btn.replaceWith(makeButton(b)); updateLive(); showMutes(); }
  if (state.selected === b.id && state.editing) fillEditor();
}

// Bank-Auswahl: Reiter, oder Select-Box "Bänke", wenn die Reiter nicht passen
function renderBankSelect() {
  const s = state.session;
  const sel = $("#bank-select");
  sel.replaceChildren(
    el("optgroup", { label: "Bänke" },
      ...s.banks.map((bk, i) => el("option", { value: i, textContent: bk.name, selected: i === state.bankIndex }))),
  );
  sel.style.setProperty("--bank", bank()?.color || "#3a3f4a");
}
$("#bank-select").addEventListener("change", (e) => setBankIndex(Number(e.target.value)));

function updateBankMode() {
  const body = document.body;
  const tabs = $("#bank-tabs");
  if (!state.session) return;
  // Mit sichtbaren Reitern messen
  body.classList.remove("compact-banks");
  const header = $("header");
  const left = $("header .left");
  const right = $("header .right");
  const needed = [...tabs.children].reduce((w, t) => w + t.offsetWidth + 6, 0);
  const cs = getComputedStyle(header);
  const inner = header.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  // Passt die rechte Knopfgruppe mit in die erste Zeile? Dann teilt sie sich den Platz.
  const rightInRow = right.offsetTop === left.offsetTop;
  const free = inner - left.offsetWidth - (rightInRow ? right.offsetWidth + 10 : 0) - 10;
  body.classList.toggle("compact-banks", needed > free);
}
let bankModeTimer;
window.addEventListener("resize", () => {
  clearTimeout(bankModeTimer);
  bankModeTimer = setTimeout(updateBankMode, 100);
});

// Live-Status (Fortschritt, leuchtende Knöpfe)
function updateLive() {
  const byButton = new Map();
  for (const v of state.voices) {
    if (!byButton.has(v.button)) byButton.set(v.button, []);
    byButton.get(v.button).push(v);
  }
  for (const [id, btn] of state.btnEls) {
    const vs = byButton.get(id) || [];
    const active = vs.filter((v) => !v.fading);
    btn.classList.toggle("playing", active.length > 0);
    btn.classList.toggle("paused", active.length > 0 && active.every((v) => v.paused));
    btn.classList.toggle("vready", !!state.videoReady?.has(id));
    btn.classList.toggle("ppready", !!state.pingpongReady?.has(id));
    btn.classList.toggle("fading", vs.length > 0 && active.length === 0);
    btn.classList.toggle("on-a", active.some((v) => v.layer === "A"));
    btn.classList.toggle("on-b", active.some((v) => v.layer === "B"));
    const count = btn.querySelector(".count");
    count.classList.toggle("hidden", vs.length < 2);
    count.textContent = `×${vs.length}`;
    const v = vs[vs.length - 1];
    const prog = btn.querySelector(".progress");
    const time = btn.querySelector(".time");
    if (v && v.duration > 0) {
      const pos = v.loop ? v.position % v.duration : v.position;
      const frac = Math.min(1, pos / v.duration);
      prog.style.width = `${frac * 100}%`;
      btn.style.setProperty("--p", frac.toFixed(3));
      const b = findButton(id);
      const speed = b?.speed || 1;
      time.textContent = v.loop ? `⟳ ${fmtTime(pos / speed)}` : `-${fmtTime((v.duration - pos) / speed)}`;
    } else {
      prog.style.width = "0";
      time.textContent = "";
      btn.style.removeProperty("--p");
    }
  }
  plWatch(byButton);
  updateRSide();
  // Bank-Reiter markieren, in denen etwas läuft
  if (state.session) {
    for (const tab of $("#bank-tabs").children) {
      const bk = state.session.banks.find((x) => x.id === tab.dataset.bank);
      tab.classList.toggle("playing", !!bk?.buttons.some((b) => byButton.has(b.id)));
    }
    for (const opt of $("#bank-select").querySelectorAll("option")) {
      const bk = state.session.banks[Number(opt.value)];
      if (!bk) continue;
      const txt = (bk.buttons.some((b) => byButton.has(b.id)) ? "▶ " : "") + bk.name;
      if (opt.textContent !== txt) opt.textContent = txt;
    }
  }
}
