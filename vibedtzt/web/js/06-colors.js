"use strict";
// ------------------------------------------------------------- Farben

function hexToHsl(hex) {
  const n = parseInt(hex.slice(1), 16);
  const r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, s, l];
}

function hslToHex(h, s, l) {
  h = ((h % 360) + 360) % 360;
  const k = (n) => (n + h / 30) % 12;
  const a = s * Math.min(l, 1 - l);
  const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  return "#" + [f(0), f(8), f(4)].map((x) => Math.round(x * 255).toString(16).padStart(2, "0")).join("");
}

const clamp = (x, a, b) => Math.min(b, Math.max(a, x));

// Nuancen der Bankfarbe: jede Zeile hat einen leicht anderen Farbton,
// innerhalb der Zeile verläuft die Helligkeit von dunkel nach hell.
// Helligkeit bleibt so begrenzt, dass weiße Schrift lesbar ist.
function bankPalette(bk) {
  const [h, s0, l0] = hexToHsl(bk.color || "#3a6ea5");
  const s = Math.max(s0, 0.35);
  const lc = clamp(l0, 0.34, 0.5);
  const hueSpread = bk.rows > 1 ? Math.min(26, 8 * (bk.rows - 1)) : 0;
  const lightSpread = bk.cols > 1 ? 0.24 : 0;
  const rows = [];
  for (let r = 0; r < bk.rows; r++) {
    const dh = bk.rows > 1 ? -hueSpread / 2 + (hueSpread * r) / (bk.rows - 1) : 0;
    const row = [];
    for (let c = 0; c < bk.cols; c++) {
      const dl = bk.cols > 1 ? -lightSpread / 2 + (lightSpread * c) / (bk.cols - 1) : 0;
      row.push(hslToHex(h + dh, clamp(s + (r % 2 ? -0.08 : 0), 0.25, 0.9), clamp(lc + dl, 0.2, 0.6)));
    }
    rows.push(row);
  }
  return rows;
}

function setButtonColor(c) {
  $("#ed-color").value = c;
  editField("color", c);
  renderColorChoices(currentButton());
}

function renderColorChoices(b) {
  if (!b) return;
  const bk = bank();
  const pal = bankPalette(bk);
  const grid = $("#ed-nuances");
  grid.style.gridTemplateColumns = `repeat(${bk.cols}, minmax(0, 1fr))`;
  grid.replaceChildren(...pal.flatMap((row, r) => row.map((c, k) =>
    el("button", { type: "button", style: `background:${c}`, title: `Zeile ${r + 1}, Spalte ${k + 1}: ${c}`,
      class: c === b.color ? "current" : "", onclick: () => setButtonColor(c) }))));

  const presets = state.session.color_presets || [];
  const deleting = $("#ed-preset-edit").classList.contains("active");
  const box = $("#ed-presets");
  box.classList.toggle("deleting", deleting);
  box.replaceChildren(...presets.map((c) =>
    el("button", { type: "button", style: `background:${c}`, title: deleting ? `${c} löschen` : c,
      class: c === b.color ? "current" : "",
      onclick: () => {
        if ($("#ed-preset-edit").classList.contains("active")) {
          state.session.color_presets = presets.filter((x) => x !== c);
          scheduleSave();
          renderColorChoices(currentButton());
        } else setButtonColor(c);
      } })));
  $("#ed-presets-hint").textContent = presets.length ? "Eigene Presets:" : "Eigene Presets: noch keine (Farbe wählen, dann „+ Preset“).";
  $("#ed-preset-edit").classList.toggle("hidden", !presets.length && !deleting);
}

$("#ed-preset-add").addEventListener("click", () => {
  const b = currentButton();
  if (!b) return;
  const presets = state.session.color_presets ||= [];
  if (presets.includes(b.color)) return toast("Diese Farbe ist schon ein Preset");
  presets.push(b.color);
  scheduleSave();
  renderColorChoices(b);
});
$("#ed-preset-edit").addEventListener("click", (e) => {
  e.currentTarget.classList.toggle("active");
  e.currentTarget.textContent = e.currentTarget.classList.contains("active") ? "Fertig" : "Presets bearbeiten";
  renderColorChoices(currentButton());
});

function editField(field, value) {
  const b = currentButton();
  if (!b) return;
  b[field] = value;
  if (field === "label" && !value && b.file) { /* Leere Beschriftung zeigt Dateinamen */ }
  scheduleSave();
  const btn = state.btnEls.get(b.id);
  if (btn) {
    const fresh = makeButton(b);
    btn.replaceWith(fresh);
    updateLive();
  }
}

const num = (e) => Number(e.target.value);
$("#ed-label").addEventListener("input", (e) => editField("label", e.target.value));
function chooseFile(file) {
  const b = currentButton();
  if (b && file && !b.label) {
    b.label = baseName(file).replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
    $("#ed-label").value = b.label;
  }
  editField("file", file);
  updateFileButton(file);
  if (b) showKind(b);
}
$("#ed-file").addEventListener("click", () => openPicker(currentButton()?.file));
$("#ed-file-clear").addEventListener("click", () => chooseFile(null));
$("#ed-color").addEventListener("input", (e) => editField("color", e.target.value));
$("#ed-color").addEventListener("change", () => renderColorChoices(currentButton()));
// Lautstärke und Speed: Regler, Zahlenfeld und Zurücksetzen bleiben synchron
const round2 = (x) => Math.round(x * 100) / 100;

function showVolume(v, except) {
  if (except !== "range") $("#ed-volume").value = v;
  if (except !== "num") $("#ed-volume-num").value = Math.round(v * 100);
  $("#ed-volume-reset").classList.toggle("is-default", v === 1);
}
function showSpeed(v, except) {
  if (except !== "range") $("#ed-speed").value = v;
  if (except !== "num") $("#ed-speed-num").value = round2(v);
  $("#ed-speed-reset").classList.toggle("is-default", v === 1);
}

function setVolume(v, from) {
  v = clamp(round2(v), 0, 2);
  showVolume(v, from);
  editField("volume", v);
}
function setSpeed(v, from) {
  v = clamp(round2(v), 0.25, 4);
  showSpeed(v, from);
  editField("speed", v);
}

const numValue = (e) => parseFloat(String(e.target.value).replace(",", "."));
$("#ed-volume").addEventListener("input", (e) => setVolume(num(e), "range"));
$("#ed-speed").addEventListener("input", (e) => setSpeed(num(e), "range"));
// Während des Tippens nur gültige Werte übernehmen, beim Verlassen korrigieren
$("#ed-volume-num").addEventListener("input", (e) => {
  const v = numValue(e);
  if (Number.isFinite(v) && v >= 0 && v <= 200) setVolume(v / 100, "num");
});
$("#ed-volume-num").addEventListener("change", (e) => {
  const v = numValue(e);
  setVolume(Number.isFinite(v) ? v / 100 : currentButton()?.volume ?? 1);
});
$("#ed-speed-num").addEventListener("input", (e) => {
  const v = numValue(e);
  if (Number.isFinite(v) && v >= 0.25 && v <= 4) setSpeed(v, "num");
});
$("#ed-speed-num").addEventListener("change", (e) => {
  const v = numValue(e);
  setSpeed(Number.isFinite(v) ? v : currentButton()?.speed ?? 1);
});
for (const id of ["#ed-volume-num", "#ed-speed-num"]) {
  $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") e.target.blur(); });
}
$("#ed-hold").addEventListener("change", (e) => editField("hold_last_frame", e.target.checked));
$("#ed-mute").addEventListener("change", (e) => editField("mute", e.target.checked));
$("#ed-preload").addEventListener("change", (e) => editField("preload", e.target.checked));
$("#ed-pingpong").addEventListener("change", (e) => editField("pingpong", e.target.checked));
$("#ed-keep-pitch").addEventListener("change", (e) => {
  $("#ed-keep-pitch-hint").classList.toggle("hidden", !e.target.checked);
  editField("keep_pitch", e.target.checked);
});
$("#ed-volume-reset").addEventListener("click", () => setVolume(1));
$("#ed-speed-reset").addEventListener("click", () => setSpeed(1));
$("#ed-volume").addEventListener("dblclick", () => setVolume(1));
$("#ed-speed").addEventListener("dblclick", () => setSpeed(1));
$("#ed-loop").addEventListener("change", (e) => {
  editField("loop", e.target.checked);
  $("#ed-pingpong").disabled = !e.target.checked;
});
$("#ed-stop-others").addEventListener("change", (e) => editField("overlay", !e.target.checked));
$("#ed-again").addEventListener("change", (e) => {
  const v = e.target.value;
  const b = currentButton();
  if (!b) return;
  if (v === "multi") return editField("toggle", false);
  b.toggle = true;
  editField("again", v);
});
$("#ed-fade-in").addEventListener("change", (e) => editField("fade_in", Math.max(0, num(e) || 0)));
$("#ed-fade-out").addEventListener("change", (e) => editField("fade_out", Math.max(0, num(e) || 0)));
// Start/Ende (Video): leer = Dateianfang bzw. -ende
$("#ed-image-time").addEventListener("change", (e) => {
  const v = num(e);
  editField("image_time", v > 0 ? clamp(v, 0.1, 86400) : null);
  if (!(v > 0)) e.target.value = "";
});
$("#ed-start").addEventListener("change", (e) => editField("start", Math.max(0, num(e) || 0)));
$("#ed-end").addEventListener("change", (e) => {
  const v = e.target.value === "" ? null : Math.max(0, num(e));
  const b = currentButton();
  if (b && v != null && v <= (b.start || 0)) { toast("Ende muss nach dem Start liegen.", true); e.target.value = b.end ?? ""; return; }
  editField("end", v);
});
function videoPosition(id) {
  const v = state.voices.find((x) => x.button === id && x.video);
  return v ? Math.round(v.position * 1000) / 1000 : null;
}
for (const [btnId, field] of [["#ed-start-now", "start"], ["#ed-end-now", "end"]]) {
  $(btnId).addEventListener("click", () => {
    const b = currentButton();
    const pos = b && videoPosition(b.id);
    if (pos == null) return toast("Das Video dieses Knopfs läuft gerade nicht auf Ebene A.", true);
    if (field === "end" && pos <= (b.start || 0)) return toast("Ende muss nach dem Start liegen.", true);
    editField(field, pos);
    fillEditor();
  });
}

$("#ed-test").addEventListener("click", async () => {
  await saveNow();
  press(state.selected);
});
$("#ed-duplicate").addEventListener("click", () => {
  const b = currentButton();
  const bk = bank();
  const taken = new Set(bk.buttons.map((x) => `${x.row},${x.col}`));
  for (let r = 0; r < bk.rows; r++) for (let c = 0; c < bk.cols; c++) {
    if (!taken.has(`${r},${c}`)) {
      const copy = { ...b, id: newId(), row: r, col: c, midi: null };
      bk.buttons.push(copy);
      scheduleSave();
      return openEditor(copy.id);
    }
  }
  toast("Kein freier Platz in dieser Bank", true);
});
$("#ed-delete").addEventListener("click", () => {
  const b = currentButton();
  if (!b || !confirm(`Knopf „${b.label || b.file || "ohne Namen"}“ löschen?`)) return;
  for (const bk of state.session.banks) bk.buttons = bk.buttons.filter((x) => x.id !== b.id);
  state.selected = null;
  closePanels();
  render();
  scheduleSave();
});
$("#ed-close").addEventListener("click", () => { closePanels(); render(); });

function closePanels() {
  for (const p of document.querySelectorAll(".panel")) p.classList.add("hidden");
  state.selected = null;
  if (state.midiLearn) setMidiLearn(null);
  if (state.keyLearn) setKeyLearn(null);
}
