"use strict";
// ------------------------------------------------------- Tastatur

// Tastaturzeilen (deutsches QWERTZ): Zeile 1 der Bank → Ziffern, Zeile 2 → Q W E …
const KEY_ROWS = ["1234567890", "QWERTZUIOP", "ASDFGHJKL", "YXCVBNM"];
const keyFor = (row, col) => KEY_ROWS[row]?.[col] ?? null;
// Größte Spaltenzahl, bei der jede der ersten ``rows`` Zeilen ganz auf Tasten passt
const maxKbdCols = (rows) => (rows < 1 || rows > KEY_ROWS.length ? 0 : Math.min(...KEY_ROWS.slice(0, rows).map((r) => r.length)));

function kbdFit(bk) {
  let n = 0;
  for (let r = 0; r < bk.rows; r++) for (let c = 0; c < bk.cols; c++) if (keyFor(r, c)) n++;
  return { full: n === bk.rows * bk.cols, n, total: bk.rows * bk.cols };
}

function showKbdFit(bk) {
  const f = kbdFit(bk);
  const el_ = $("#kbd-fit");
  el_.className = "kbd-fit " + (f.full ? "ok" : f.n ? "part" : "none");
  el_.textContent = f.full ? "⌨ passt" : `⌨ ${f.n}/${f.total}`;
  el_.title = f.full
    ? "Jedes Feld hat eine eigene Taste (Zeilen 1–0, Q–P, A–L, Y–M)"
    : `Nur ${f.n} von ${f.total} Feldern haben eine Taste. Passend: höchstens 4 Zeilen und 1–2 Zeilen ≤ 10, 3 Zeilen ≤ 9, 4 Zeilen ≤ 7 Spalten.`;
  $("#bank-rows").classList.toggle("kbd-ok", f.full);
  $("#bank-cols").classList.toggle("kbd-ok", f.full);
  $("#bank-kbd-layout").value = "";
}

function normKey(ev) {
  if (ev.ctrlKey || ev.metaKey || ev.altKey) return null;
  const k = ev.key;
  if (/^F([1-9]|1[0-2])$/.test(k)) return k;
  if (k.length !== 1) return null;
  const u = k.toUpperCase();
  return /^[0-9A-ZÄÖÜ]$/.test(u) ? u : null;
}

function modalOpen() {
  return [...document.querySelectorAll(".modal")].some((m) => !m.classList.contains("hidden"));
}

function onKeyTrigger(ev) {
  const key = normKey(ev);
  if (!key || !state.session) return;
  if (state.keyLearn) {
    ev.preventDefault();
    return learnKey(key);
  }
  if (ev.target.matches?.("input, select, textarea") || modalOpen() || ev.repeat) return;
  const b = bank()?.buttons.find((x) => x.key === key);
  if (!b) return;
  ev.preventDefault();
  press(b.id);
  const btn = state.btnEls.get(b.id);
  if (btn) { btn.classList.remove("flash"); void btn.offsetWidth; btn.classList.add("flash"); }
}

state.keyLearn = null;  // Knopf-ID, der gerade eine Taste lernt
function setKeyLearn(id) {
  state.keyLearn = id;
  $("#ed-key-learn").classList.toggle("learning", !!id);
  $("#ed-key-learn").textContent = id ? "Taste drücken …" : "Lernen";
}
function learnKey(key) {
  const b = findButton(state.keyLearn);
  setKeyLearn(null);
  if (!b) return;
  const other = bank().buttons.find((x) => x.key === key && x.id !== b.id);
  if (other) { other.key = null; toast(`Taste ${key} von „${other.label || baseName(other.file || "") || "Knopf"}“ übernommen`); }
  else toast(`Taste ${key} zugeordnet`);
  b.key = key;
  scheduleSave(); render(); fillEditor();
}
$("#ed-key-learn").addEventListener("click", () => setKeyLearn(state.keyLearn ? null : state.selected));
$("#ed-key-clear").addEventListener("click", () => {
  const b = currentButton();
  if (!b) return;
  setKeyLearn(null);
  b.key = null;
  scheduleSave(); render(); fillEditor();
});

function assignKeys(bk, { confirmOverwrite = true } = {}) {
  const had = bk.buttons.filter((b) => b.key).length;
  if (confirmOverwrite && had && !confirm(`${had} Knöpfe haben schon Tasten. Alle Tasten der Bank nach Position neu zuweisen?`)) return null;
  let n = 0;
  for (const b of bk.buttons) {
    b.key = keyFor(b.row, b.col);
    if (b.key) n++;
  }
  return { n, missing: bk.buttons.length - n };
}

$("#bank-keys").addEventListener("click", () => {
  const bk = bank();
  if (!bk.buttons.length) return toast("Diese Bank hat noch keine Knöpfe");
  const r = assignKeys(bk);
  if (!r) return;
  render(); scheduleSave();
  toast(r.missing ? `${r.n} Tasten zugewiesen, ${r.missing} Knöpfe liegen außerhalb der Tastaturzeilen` : `${r.n} Tasten zugewiesen`);
});

$("#bank-kbd-layout").addEventListener("change", (e) => {
  const v = e.target.value;
  if (!v) return;
  const [rows, cols] = v.split("x").map(Number);
  const bk = bank();
  const outside = bk.buttons.filter((b) => b.row >= rows || b.col >= cols).length;
  if (outside && !confirm(`${outside} Knöpfe liegen dann außerhalb des Rasters (bleiben gespeichert, aber unsichtbar). Trotzdem?`)) {
    e.target.value = "";
    return;
  }
  bk.rows = rows; bk.cols = cols;
  render(); scheduleSave();
});

// --------------------------------------------- Bank aus Ordner füllen

// Kleinstes Raster für n Knöpfe, bei dem jedes Feld eine Taste hat (sonst 10 Spalten)
function kbdGridFor(n) {
  for (let rows = 1; rows <= KEY_ROWS.length; rows++) {
    const cols = Math.ceil(n / rows);
    if (cols <= maxKbdCols(rows)) return { rows, cols: Math.max(1, cols) };
  }
  return { rows: Math.min(16, Math.ceil(n / 10)), cols: 10 };
}

function poolFolders() {
  const map = new Map([["", { path: "", direct: 0, all: 0 }]]);
  for (const f of state.pool) {
    const parts = f.name.split("/");
    const dir = parts.slice(0, -1).join("/");
    for (let i = 0; i < parts.length; i++) {
      const p = parts.slice(0, i).join("/");
      if (!map.has(p)) map.set(p, { path: p, direct: 0, all: 0 });
      map.get(p).all++;
    }
    map.get(dir).direct++;
  }
  return [...map.values()].sort((a, b) => a.path.localeCompare(b.path, "de", { numeric: true }));
}

function openFolderFill() {
  renderFolderFill();
  $("#folder-fill").classList.remove("hidden");
}
function closeFolderFill() { $("#folder-fill").classList.add("hidden"); }

function renderFolderFill() {
  const sub = $("#ff-sub").checked;
  const items = poolFolders().filter((d) => (sub ? d.all : d.direct) > 0);
  $("#folder-list").replaceChildren(...items.map((d) => {
    const depth = d.path ? d.path.split("/").length - 1 : 0;
    const n = sub ? d.all : d.direct;
    const g = kbdGridFor(n);
    return el("li", { style: `padding-left:${10 + depth * 18}px`, onclick: () => fillBankFromFolder(d.path) },
      el("span", { class: "ico", textContent: "📁" }),
      el("span", { class: "name", textContent: d.path ? d.path.split("/").pop() : "(Hauptordner)", title: d.path || "/" }),
      el("span", { class: "meta", textContent: `${n} Datei${n === 1 ? "" : "en"}` +
        ($("#ff-grid").checked ? ` · ${g.rows}×${g.cols}` + (g.cols <= maxKbdCols(g.rows) ? " ⌨" : "") : "") }));
  }));
  if (!items.length) $("#folder-list").append(el("li", { class: "hint", textContent: "Der Pool ist leer." }));
}
for (const id of ["#ff-sub", "#ff-grid"]) $(id).addEventListener("change", renderFolderFill);
$("#folder-x").addEventListener("click", closeFolderFill);
$("#folder-fill").addEventListener("click", (e) => { if (e.target.id === "folder-fill") closeFolderFill(); });
$("#bank-folder").addEventListener("click", openFolderFill);

function fillBankFromFolder(path) {
  const sub = $("#ff-sub").checked;
  const prefix = path ? path + "/" : "";
  const files = state.pool
    .filter((f) => f.name.startsWith(prefix) && (sub || !f.name.slice(prefix.length).includes("/")))
    .sort((a, b) => a.name.localeCompare(b.name, "de", { numeric: true }));
  if (!files.length) return toast("Der Ordner enthält keine Dateien", true);
  const bk = bank();
  const clear = $("#ff-clear").checked;
  if (clear && bk.buttons.length && !confirm(`Die ${bk.buttons.length} Knöpfe der Bank „${bk.name}“ werden ersetzt. Weiter?`)) return;
  if (clear) bk.buttons = [];
  if ($("#ff-grid").checked) {
    const g = kbdGridFor(bk.buttons.length + files.length);
    bk.rows = Math.max(clear ? 1 : bk.rows, g.rows);
    bk.cols = clear ? g.cols : Math.max(bk.cols, Math.min(g.cols, 16));
  }
  // freie Felder zeilenweise belegen, bei Bedarf Zeilen anhängen
  const used = new Set(bk.buttons.map((b) => `${b.row},${b.col}`));
  const free = [];
  for (let r = 0; free.length < files.length && r < 16; r++) {
    for (let c = 0; c < bk.cols && free.length < files.length; c++) if (!used.has(`${r},${c}`)) free.push([r, c]);
  }
  bk.rows = Math.max(bk.rows, ...free.map(([r]) => r + 1));
  const pal = bankPalette(bk);
  const keysUsed = new Set(bk.buttons.map((b) => b.key).filter(Boolean));
  let placed = 0;
  for (const [i, f] of files.entries()) {
    if (!free[i]) break;
    const [row, col] = free[i];
    const k = $("#ff-keys").checked ? keyFor(row, col) : null;
    bk.buttons.push({
      id: newId(), kind: fitsKind(f, "video") ? "video" : "audio",
      label: baseName(f.name).replace(/\.[^.]+$/, "").replace(/[_]+/g, " ").trim(),
      color: pal[row]?.[col] ?? bk.color, file: f.name, row, col, volume: 1, speed: 1, loop: false,
      keep_pitch: false, overlay: true, toggle: true, fade_in: 0, fade_out: 0, midi: null,
      hold_last_frame: false, mute: false, key: k && !keysUsed.has(k) ? k : null,
    });
    if (k) keysUsed.add(k);
    placed++;
  }
  if ($("#ff-name").checked && path) bk.name = path.split("/").pop();
  closeFolderFill();
  render(); scheduleSave();
  const rest = files.length - placed;
  toast(`${placed} Knöpfe aus „${path || "Hauptordner"}“ angelegt` + (rest ? `, ${rest} passten nicht mehr (höchstens 16 Zeilen)` : ""), !!rest);
}

// ------------------------------------------------------------ Bänke

$("#bank-name").addEventListener("input", (e) => {
  bank().name = e.target.value || "Bank";
  $("#bank-tabs").children[state.bankIndex].textContent = bank().name;
  const opt = $("#bank-select").querySelector(`option[value="${state.bankIndex}"]`);
  if (opt) opt.textContent = bank().name;
  scheduleSave();
});
for (const [id, field] of [["#bank-rows", "rows"], ["#bank-cols", "cols"]]) {
  $(id).addEventListener("change", (e) => {
    bank()[field] = Math.min(16, Math.max(1, Math.round(num(e) || 1)));
    render();
    scheduleSave();
  });
}
$("#bank-color").addEventListener("input", (e) => {
  bank().color = e.target.value;
  $("#bank-tabs").children[state.bankIndex]?.style.setProperty("--bank", e.target.value);
  scheduleSave();
  if (state.selected) renderColorChoices(currentButton());
});
$("#bank-colorize").addEventListener("click", () => {
  const bk = bank();
  if (!bk.buttons.length) return toast("Diese Bank hat noch keine Knöpfe");
  if (!confirm(`Allen ${bk.buttons.length} Knöpfen der Bank „${bk.name}“ Nuancen der Bankfarbe geben?`)) return;
  const pal = bankPalette(bk);
  for (const b of bk.buttons) if (pal[b.row]?.[b.col]) b.color = pal[b.row][b.col];
  render();
  scheduleSave();
});
$("#bank-add").addEventListener("click", () => {
  const prev = bank();
  const [h, sat, l] = hexToHsl(prev?.color || "#3a6ea5");
  state.session.banks.push({ id: newId(), name: `Bank ${state.session.banks.length + 1}`,
    color: hslToHex(h + 47, sat, l),
    rows: prev?.rows ?? 4, cols: prev?.cols ?? 4, buttons: [] });
  setBankIndex(state.session.banks.length - 1);
  scheduleSave();
});
$("#bank-delete").addEventListener("click", () => {
  const banks = state.session.banks;
  if (banks.length <= 1) return toast("Die letzte Bank kann nicht gelöscht werden", true);
  const bk = bank();
  if (!confirm(`Bank „${bk.name}“ mit ${bk.buttons.length} Knöpfen löschen?`)) return;
  banks.splice(state.bankIndex, 1);
  setBankIndex(Math.max(0, state.bankIndex - 1));
  scheduleSave();
});
for (const [id, dir] of [["#bank-left", -1], ["#bank-right", 1]]) {
  $(id).addEventListener("click", () => {
    const banks = state.session.banks, i = state.bankIndex, j = i + dir;
    if (j < 0 || j >= banks.length) return;
    [banks[i], banks[j]] = [banks[j], banks[i]];
    setBankIndex(j);
    scheduleSave();
  });
}
