"use strict";
// --------------------------------------------------------- Sessions

function renderSessionSelect(active) {
  const sel = $("#session-select");
  sel.replaceChildren(
    ...(active ? [] : [el("option", { value: "", textContent: "— Session wählen —", selected: true })]),
    ...state.sessions.map((s) => el("option", { value: s.id, textContent: s.name, selected: s.id === active })),
  );
}

$("#session-select").addEventListener("change", async (e) => {
  const id = e.target.value;
  if (!id) return;
  if (state.voices.length && !confirm("Beim Wechsel der Session werden alle laufenden Sounds gestoppt. Fortfahren?")) {
    return loadSessions();
  }
  await activateSession(id);
});

async function activateSession(id) {
  try {
    toast("Lade Session …");
    const r = await api("POST", `/api/sessions/${id}/activate`);
    state.bankIndex = 0;
    await Promise.all([loadActive(), loadSessions()]);
    const errs = Object.keys(r.load_errors || {});
    toast(errs.length ? `Geladen, aber nicht ladbar: ${errs.join(", ")}` : "Session geladen", errs.length > 0);
  } catch (e) { handleError(e); }
}

function renderSessionList(active) {
  $("#session-list").replaceChildren(
    ...state.sessions.map((s) =>
      el("li", { class: s.id === active ? "active" : "" },
        el("span", { class: "name", textContent: s.name }),
        s.id === active ? null : el("button", { textContent: "Laden", onclick: () => activateSession(s.id) }),
        el("button", { textContent: "Umbenennen", onclick: () => renameSession(s) }),
        el("button", { textContent: "Kopie", onclick: () => duplicateSession(s) }),
        el("button", { class: "danger-text", textContent: "Löschen", onclick: () => deleteSession(s) }),
      )
    )
  );
}

async function renameSession(s) {
  const name = prompt("Neuer Name:", s.name);
  if (!name) return;
  try {
    const full = await api("GET", `/api/sessions/${s.id}`);
    full.name = name;
    await api("PUT", `/api/sessions/${s.id}`, full);
    if (state.session?.id === s.id) state.session.name = name;
    await loadSessions();
  } catch (e) { handleError(e); }
}

async function duplicateSession(s) {
  try {
    const full = await api("GET", `/api/sessions/${s.id}`);
    const copy = await api("POST", "/api/sessions", { name: `${full.name} (Kopie)` });
    copy.banks = full.banks;
    await api("PUT", `/api/sessions/${copy.id}`, copy);
    await loadSessions();
    toast("Kopie angelegt");
  } catch (e) { handleError(e); }
}

async function deleteSession(s) {
  if (!confirm(`Session „${s.name}“ endgültig löschen? (Die Audiodateien im Pool bleiben erhalten.)`)) return;
  try {
    await api("DELETE", `/api/sessions/${s.id}`);
    await Promise.all([loadSessions(), loadActive()]);
  } catch (e) { handleError(e); }
}

$("#session-new").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const s = await api("POST", "/api/sessions", { name: $("#session-new-name").value });
    $("#session-new-name").value = "";
    await activateSession(s.id);
    closePanels();
    state.editing = true;
    render();
  } catch (err) { handleError(err); }
});

$("#session-menu-btn").addEventListener("click", () => {
  const open = !$("#sessions").classList.contains("hidden");
  closePanels();
  if (!open) {
    $("#sessions").classList.remove("hidden");
    $("#stop-midi-text").textContent = midiText(state.session?.midi_stop_all);
    loadSessions().catch(handleError);
  }
  render();
});
$("#sessions-close").addEventListener("click", () => { closePanels(); render(); });

// ------------------------------------------------------------- Pool

state.openFolders = new Set(JSON.parse(localStorage.getItem("rap.openFolders") || "[]"));

function buildTree(files) {
  const root = { dirs: new Map(), files: [], size: 0, count: 0 };
  for (const f of files) {
    const parts = f.name.split("/");
    let node = root;
    node.size += f.size; node.count++;
    for (const [i, part] of parts.slice(0, -1).entries()) {
      if (!node.dirs.has(part)) {
        node.dirs.set(part, { path: parts.slice(0, i + 1).join("/"), dirs: new Map(), files: [], size: 0, count: 0 });
      }
      node = node.dirs.get(part);
      node.size += f.size; node.count++;
    }
    node.files.push(f);
  }
  return root;
}

function renderPool() {
  const used = new Set();
  for (const bk of state.session?.banks ?? []) for (const b of bk.buttons) if (b.file) used.add(b.file);

  const fileItem = (f) => el("li", {},
    el("span", { class: "name", textContent: ((f.kind || "audio") === "audio" ? "" : fileIcon(f) + " ") + baseName(f.name), title: f.name }),
    el("span", { class: "size", textContent: (used.has(f.name) ? "● " : "") + fmtSize(f.size),
      title: used.has(f.name) ? "Wird in der aktiven Session verwendet" : "" }),
    el("button", { class: "danger-text", textContent: "✕", title: "Datei löschen", onclick: () => deletePoolFile(f.name) }),
  );

  const renderNode = (node) => {
    const items = [];
    for (const [name, dir] of [...node.dirs].sort((a, b) => a[0].localeCompare(b[0], "de"))) {
      const det = el("details", { open: state.openFolders.has(dir.path) });
      det.addEventListener("toggle", () => {
        det.open ? state.openFolders.add(dir.path) : state.openFolders.delete(dir.path);
        localStorage.setItem("rap.openFolders", JSON.stringify([...state.openFolders]));
      });
      const del = el("button", { class: "danger-text", textContent: "✕", title: "Ordner löschen" });
      del.addEventListener("click", (e) => { e.preventDefault(); deletePoolFolder(dir.path, dir.count); });
      det.append(
        el("summary", {}, el("span", { class: "name", textContent: `📁 ${name}`, title: dir.path }),
          el("span", { class: "size", textContent: `${dir.count} · ${fmtSize(dir.size)}` }), del),
        el("ul", { class: "children" }, ...renderNode(dir)),
      );
      items.push(el("li", { class: "folder" }, det));
    }
    items.push(...node.files.map(fileItem));
    return items;
  };

  const q = $("#pool-search").value.trim().toLowerCase();
  const kind = $("#pool-kind").value;
  const unused = $("#pool-unused").checked;
  const files = state.pool.filter((f) => (!kind || (f.kind || "audio") === kind) && (!unused || !used.has(f.name)));
  const totalSize = state.pool.reduce((n, f) => n + f.size, 0);
  $("#pool-summary").textContent = `${state.pool.length} Dateien · ${fmtSize(totalSize)}`;
  const list = $("#pool-list");
  list.classList.toggle("flat", !!q);
  if (q) {
    // Suche: flache Trefferliste mit Ordnerpfad
    const hits = files.filter((f) => f.name.toLowerCase().includes(q));
    list.replaceChildren(...hits.map((f) => {
      const li = fileItem(f);
      const dir = f.name.includes("/") ? f.name.slice(0, f.name.lastIndexOf("/")) : "";
      if (dir) li.children[0].after(el("span", { class: "path", textContent: dir }));
      return li;
    }));
    if (!hits.length) list.append(el("li", { className: "hint", textContent: "Keine Treffer." }));
    return;
  }
  list.replaceChildren(...renderNode(buildTree(files)));
  if (!files.length) list.append(el("li", { className: "hint",
    textContent: state.pool.length ? "Keine Dateien für diesen Filter." : "Noch keine Dateien." }));
}

async function deleteWithForce(url, what) {
  try {
    await api("DELETE", url);
  } catch (e) {
    if (e.status === 409 && confirm(`${e.message}\n\nTrotzdem ${what} löschen? Die betroffenen Knöpfe bleiben dann ohne Ton.`)) {
      await api("DELETE", `${url}?force=true`).catch(handleError);
    } else if (e.status !== 409) handleError(e);
  }
  await loadPool().catch(handleError);
}

const encPath = (p) => p.split("/").map(encodeURIComponent).join("/");

function deletePoolFile(name) {
  if (!confirm(`„${name}“ aus dem Pool löschen?`)) return;
  deleteWithForce(`/api/pool/${encPath(name)}`, "die Datei");
}

function deletePoolFolder(path, count) {
  if (!confirm(`Ordner „${path}“ mit ${count} Datei(en) löschen?`)) return;
  deleteWithForce(`/api/pool-folder/${encPath(path)}`, "den Ordner");
}

const MEDIA_RE = /\.(wav|flac|ogg|oga|mp3|aiff?|mp4|m4v|mov|mkv|webm|avi|mpe?g|jpe?g|png|webp|bmp|tiff?)$/i;
const BATCH_FILES = 8;
const BATCH_BYTES = 64 * 1024 * 1024;

// items: [{file, path}] – path ist der relative Zielpfad im Pool
async function uploadItems(items) {
  try {
    $("#pool-status").textContent = `${items.length} Datei(en) ausgewählt …`;
    await doUpload(items);
  } catch (e) {
    $("#pool-progress").classList.add("hidden");
    $("#pool-status").textContent = `Upload fehlgeschlagen: ${e.message}`;
    handleError(e);
  }
}

async function doUpload(items) {
  const audio = items.filter((it) => MEDIA_RE.test(it.path));
  const ignored = items.length - audio.length;
  if (!audio.length) {
    if (ignored) toast(`Keine Audio-, Video- oder Bilddateien gefunden (${ignored} andere Dateien ignoriert)`, true);
    return;
  }
  const total = audio.reduce((s, it) => s + it.file.size, 0);
  const prog = $("#pool-progress");
  prog.classList.remove("hidden");
  let done = 0, sent = 0;
  const saved = [], skipped = [];
  // In Paketen hochladen: zeigt Fortschritt und vermeidet riesige Einzelanfragen.
  for (let i = 0; i < audio.length;) {
    const fd = new FormData();
    let n = 0, bytes = 0;
    while (i < audio.length && n < BATCH_FILES && (n === 0 || bytes + audio[i].file.size <= BATCH_BYTES)) {
      fd.append("files", audio[i].file, baseName(audio[i].path));
      fd.append("paths", audio[i].path);
      bytes += audio[i].file.size; n++; i++;
    }
    $("#pool-status").textContent = `Lade hoch … ${done} von ${audio.length} Dateien`;
    try {
      const r = await api("POST", "/api/pool", fd);
      saved.push(...(r.saved ?? []));
      skipped.push(...(r.skipped ?? []));
    } catch (e) {
      if (e instanceof AuthError) break;
      skipped.push({ name: `${n} Datei(en)`, reason: e.message });
    }
    done += n; sent += bytes;
    prog.value = total ? sent / total : 1;
  }
  prog.classList.add("hidden");
  const folders = new Set(saved.map(dirName).filter(Boolean));
  for (const f of folders) {
    // neu hochgeladene Ordner (und ihre Elternordner) aufklappen
    const parts = f.split("/");
    parts.forEach((_, k) => state.openFolders.add(parts.slice(0, k + 1).join("/")));
  }
  localStorage.setItem("rap.openFolders", JSON.stringify([...state.openFolders]));
  let msg = `${saved.length} Datei(en) hochgeladen`;
  if (ignored) msg += `, ${ignored} andere Datei(en) ignoriert`;
  if (skipped.length) msg += `, Fehler: ${skipped.map((s) => `${s.name} (${s.reason})`).join("; ")}`;
  $("#pool-status").textContent = msg;
  if (skipped.length) toast(msg, true);
  await loadPool().catch(handleError);
}

$("#pool-upload").addEventListener("change", (e) => {
  uploadItems([...e.target.files].map((f) => ({ file: f, path: f.name })));
  e.target.value = "";
});
$("#pool-upload-dir").addEventListener("change", (e) => {
  uploadItems([...e.target.files].map((f) => ({ file: f, path: f.webkitRelativePath || f.name })));
  e.target.value = "";
});

// Drag & Drop von Dateien und ganzen Ordnern
function readEntry(entry, prefix = "") {
  return new Promise((resolve) => {
    if (entry.isFile) {
      entry.file((f) => resolve([{ file: f, path: prefix + f.name }]), () => resolve([]));
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      const all = [];
      const readBatch = () => reader.readEntries(async (entries) => {
        if (!entries.length) {
          const nested = await Promise.all(all.map((en) => readEntry(en, `${prefix}${entry.name}/`)));
          resolve(nested.flat());
        } else {
          all.push(...entries);
          readBatch(); // readEntries liefert große Ordner in Teilen
        }
      }, () => resolve([]));
      readBatch();
    } else resolve([]);
  });
}

const zone = $("#upload-zone");
zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("dragover"); });
zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
zone.addEventListener("drop", async (e) => {
  e.preventDefault();
  zone.classList.remove("dragover");
  const entries = [...e.dataTransfer.items].map((it) => it.webkitGetAsEntry?.()).filter(Boolean);
  const items = entries.length
    ? (await Promise.all(entries.map((en) => readEntry(en)))).flat()
    : [...e.dataTransfer.files].map((f) => ({ file: f, path: f.name }));
  uploadItems(items);
});

function openPool() {
  $("#pool").classList.remove("hidden");
  renderPool();
}
function closePool() {
  $("#pool").classList.add("hidden");
}
$("#pool-btn").addEventListener("click", openPool);
$("#pool-close").addEventListener("click", closePool);
$("#pool-x").addEventListener("click", closePool);
$("#pool").addEventListener("click", (e) => { if (e.target.id === "pool") closePool(); });
$("#pool-search").addEventListener("input", renderPool);
$("#pool-kind").addEventListener("change", renderPool);
$("#pool-unused").addEventListener("change", renderPool);
