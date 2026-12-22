"use strict";
// ------------------------------------------------- Datei-Auswahl (Popup)

const picker = { dir: "", focus: 0, items: [] };

function usageCounts() {
  const n = new Map();
  for (const bk of state.session?.banks ?? []) for (const b of bk.buttons) if (b.file) n.set(b.file, (n.get(b.file) || 0) + 1);
  return n;
}

function openPicker(current) {
  picker.kind = currentButton()?.kind || "audio";
  $("#picker h2").textContent = picker.kind === "video" ? "Video oder Bild wählen" : "Audiodatei wählen";
  picker.dir = current ? dirName(current) : (picker.dir || "");
  // Ordner existiert nicht mehr? Dann zur obersten Ebene.
  if (picker.dir && !state.pool.some((f) => f.name.startsWith(picker.dir + "/"))) picker.dir = "";
  picker.current = current;
  $("#picker-search").value = "";
  $("#picker").classList.remove("hidden");
  renderPicker();
  $("#picker-search").focus();
}

function closePicker() {
  $("#picker").classList.add("hidden");
}

function highlight(text, words) {
  if (!words.length) return [text];
  const re = new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "ig");
  return text.split(re).map((part, i) => (i % 2 ? el("mark", { textContent: part }) : part));
}

function renderPicker() {
  const query = $("#picker-search").value.trim().toLowerCase();
  const words = query.split(/\s+/).filter(Boolean);
  const unused = $("#picker-unused").checked;
  const uses = usageCounts();
  const prefix = picker.dir ? picker.dir + "/" : "";
  const inDir = state.pool.filter((f) => f.name.startsWith(prefix) && fitsKind(f, picker.kind || "audio"));
  const items = [];

  if (words.length) {
    // Suche: alle Dateien im aktuellen Ordner und allen Unterordnern
    for (const f of inDir) {
      const rel = f.name.slice(prefix.length).toLowerCase();
      if (!words.every((w) => rel.includes(w))) continue;
      if (unused && uses.has(f.name)) continue;
      items.push({ type: "file", f });
      if (items.length >= 300) break;
    }
  } else {
    if (picker.dir) items.push({ type: "up" });
    const sub = new Map();
    for (const f of inDir) {
      const rest = f.name.slice(prefix.length);
      if (rest.includes("/")) {
        const d = rest.split("/")[0];
        const e = sub.get(d) || { count: 0, size: 0 };
        e.count++; e.size += f.size;
        sub.set(d, e);
      } else if (!(unused && uses.has(f.name))) {
        items.push({ type: "file", f });
      }
    }
    const dirs = [...sub].sort((a, b) => a[0].localeCompare(b[0], "de"))
      .map(([d, e]) => ({ type: "dir", name: d, ...e }));
    items.splice(picker.dir ? 1 : 0, 0, ...dirs);
  }
  picker.items = items;
  picker.focus = Math.min(picker.focus, Math.max(0, items.length - 1));

  // Brotkrumen
  const segs = picker.dir ? picker.dir.split("/") : [];
  $("#picker-crumbs").replaceChildren(
    el("button", { textContent: "🏠 Pool", onclick: () => pickerGo("") }),
    ...segs.flatMap((seg, i) => [" / ", el("button", { textContent: seg, onclick: () => pickerGo(segs.slice(0, i + 1).join("/")) })]),
  );

  $("#picker-list").replaceChildren(...items.map((it, i) => {
    let li;
    if (it.type === "up") {
      li = el("li", { class: "dir" }, el("span", { class: "ico", textContent: "↰" }), el("span", { class: "name", textContent: ".. (eine Ebene höher)" }));
    } else if (it.type === "dir") {
      li = el("li", { class: "dir" }, el("span", { class: "ico", textContent: "📁" }),
        el("span", { class: "name", textContent: it.name }),
        el("span", { class: "meta", textContent: `${it.count} Datei(en) · ${fmtSize(it.size)}` }));
    } else {
      const rel = it.f.name.slice(prefix.length);
      const n = uses.get(it.f.name) || 0;
      li = el("li", { class: it.f.name === picker.current ? "current" : "" },
        el("span", { class: "ico", textContent: fileIcon(it.f) }),
        el("span", { class: "name" }, ...highlight(baseName(rel), words),
          dirName(rel) && words.length ? el("div", { class: "path" }, ...highlight(dirName(rel) + "/", words)) : null),
        n ? el("span", { class: "meta used", textContent: `● ${n}× benutzt` }) : null,
        el("span", { class: "meta", textContent: fmtSize(it.f.size) }));
    }
    if (i === picker.focus) li.classList.add("focus");
    li.addEventListener("click", () => pickerActivate(i));
    return li;
  }));

  const total = inDir.length;
  $("#picker-info").textContent = words.length
    ? `${items.length} Treffer in ${total} Dateien${items.length >= 300 ? " (Anzeige begrenzt)" : ""}`
    : `${total} Datei(en) in diesem Ordner und darunter · ↑↓ wählen, Enter übernehmen, ⌫ eine Ebene höher`;
  if (!items.length) $("#picker-list").append(el("li", { class: "hint", textContent: words.length ? "Nichts gefunden." : "Leer." }));
}

function pickerGo(dir) {
  picker.dir = dir;
  picker.focus = 0;
  $("#picker-search").value = "";
  renderPicker();
  $("#picker-search").focus();
}

function pickerActivate(i) {
  const it = picker.items[i];
  if (!it) return;
  if (it.type === "up") pickerGo(dirName(picker.dir));
  else if (it.type === "dir") pickerGo((picker.dir ? picker.dir + "/" : "") + it.name);
  else {
    chooseFile(it.f.name);
    closePicker();
  }
}

$("#picker-search").addEventListener("input", () => { picker.focus = 0; renderPicker(); });
$("#picker-unused").addEventListener("change", renderPicker);
$("#picker-close").addEventListener("click", closePicker);
$("#picker").addEventListener("click", (e) => { if (e.target.id === "picker") closePicker(); });
$("#picker-search").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    picker.focus = clamp(picker.focus + (e.key === "ArrowDown" ? 1 : -1), 0, picker.items.length - 1);
    renderPicker();
    $("#picker-list .focus")?.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter") {
    e.preventDefault();
    pickerActivate(picker.focus);
  } else if (e.key === "Backspace" && !e.target.value && picker.dir) {
    e.preventDefault();
    pickerGo(dirName(picker.dir));
  } else if (e.key === "Escape") {
    e.preventDefault();
    closePicker();
  }
});
