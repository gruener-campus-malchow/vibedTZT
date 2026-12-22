"use strict";
// ------------------------------------------------------------ Playlist
// Entwurf je Gerät (localStorage), gespeicherte Playlists in der Session (für alle).
const plEmpty = () => ({ id: null, name: "", items: [], pos: -1, auto: false, loop: false });
state.pl = plEmpty();
const plKey = () => `rap.pl.${state.session?.id}`;
function plLoadDraft() {
  state.plSession = state.session?.id;
  state.plRun = null;
  try {
    const d = JSON.parse(localStorage.getItem(plKey()) || "null");
    state.pl = d && Array.isArray(d.items) ? { ...plEmpty(), ...d } : plEmpty();
  } catch { state.pl = plEmpty(); }
}
function plChanged() {
  localStorage.setItem(plKey(), JSON.stringify(state.pl));
  renderPlaylist();
  refreshGrips();
}
const plSaved = () => state.session?.playlists?.find((p) => p.id === state.pl.id) || null;
function plDirty() {
  const sv = plSaved();
  if (!sv) return state.pl.items.length > 0;
  return sv.name !== (state.pl.name || sv.name) || sv.auto !== state.pl.auto || !!sv.loop !== !!state.pl.loop
    || sv.items.length !== state.pl.items.length || sv.items.some((x, i) => x !== state.pl.items[i]);
}
function plLabel(id) {
  const b = findButton(id);
  if (!b) return "(gelöscht)";
  return b.label || (b.kind === "live" ? liveSourceName(b.live_source) || "Live" : b.file ? baseName(b.file).replace(/\.[^.]+$/, "") : "—");
}
function plBankOf(id) { return state.session?.banks.find((bk) => bk.buttons.some((b) => b.id === id)); }
function plAdd(id) {
  state.pl.items.push(id);
  plChanged();
  const chips = $("#pl-items").querySelectorAll(".pl-chip");
  chips[chips.length - 1]?.scrollIntoView({ block: "nearest", inline: "nearest" });
}
function plRemove(i) {
  if (state.mutes.locked) return flashLock();
  state.pl.items.splice(i, 1);
  if (state.pl.pos >= i) state.pl.pos--;
  plChanged();
}
// Index des nächsten Eintrags (mit Loop nach dem Ende wieder von vorn), sonst -1
function plNextIndex() {
  const n = state.pl.pos + 1;
  if (n < state.pl.items.length) return n;
  return state.pl.loop && state.pl.items.length ? 0 : -1;
}
function plGo() {
  const n = plNextIndex();
  if (n < 0) { toast("Ende der Playlist"); return; }
  state.pl.pos = n;
  const id = state.pl.items[n];
  if (findButton(id)) {
    press(id, true);
    state.plRun = { id, t: Date.now(), seen: false };
  }
  plChanged();
}
// Auto: wenn der laufende Eintrag endet, startet der nächste
function plWatch(byButton) {
  const run = state.plRun;
  if (!run) return;
  const playing = (byButton.get(run.id) || []).some((v) => !v.fading);
  if (playing) { if (!run.seen) { run.seen = true; $("#pl-stop").disabled = false; } return; }
  if (!run.seen) { if (Date.now() - run.t > 4000) state.plRun = null; return; }
  state.plRun = null;
  $("#pl-stop").disabled = true;
  if (state.pl.auto && state.pl.items[state.pl.pos] === run.id) plGo();
}
function renderPlaylist() {
  const pl = state.pl;
  const sel = $("#pl-select");
  const saved = state.session?.playlists || [];
  sel.replaceChildren(el("option", { value: "", textContent: saved.length ? "Playlist …" : "Playlists" }),
    ...saved.map((p) => el("option", { value: p.id, textContent: `${p.name} (${p.items.length})` })));
  sel.value = plSaved() ? pl.id : "";
  if (document.activeElement !== $("#pl-name")) $("#pl-name").value = pl.name || "";
  const items = $("#pl-items");
  if (!pl.items.length) {
    items.replaceChildren(el("span", { class: "pl-hint", textContent: "＋ am Knopf hängt ihn an" }));
  } else {
    items.replaceChildren(...pl.items.map((id, i) => {
      const bk = plBankOf(id);
      return el("span", {
        class: "pl-chip" + (i === pl.pos ? " current" : "") + (i === plNextIndex() ? " next" : "") + (i < pl.pos ? " done" : "")
          + (findButton(id) ? "" : " gone"),
        style: `--c:${findButton(id)?.color || "#555"}`,
        title: `${i + 1}. ${plLabel(id)}${bk ? ` · ${bk.name}` : ""}\nAntippen: als Nächstes spielen`,
        onclick: () => { state.pl.pos = i - 1; plChanged(); },
      },
        el("b", { textContent: String(i + 1) }), el("span", { class: "t", textContent: plLabel(id) }),
        el("span", { class: "x", textContent: "×", title: "Aus der Playlist entfernen",
          onclick: (ev) => { ev.stopPropagation(); plRemove(i); } }));
    }));
    items.querySelector(".next, .current")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  const ni = plNextIndex();
  const next = pl.items[ni];
  $("#pl-go").disabled = ni < 0;
  $("#pl-go").title = ni >= 0 ? `Als Nächstes: ${ni + 1}. ${plLabel(next)} (Leertaste)` : "Ende der Playlist";
  $("#pl-prev").disabled = pl.pos < 0;
  $("#pl-next").disabled = ni < 0;
  $("#pl-stop").disabled = !state.plRun;
  $("#pl-loop").classList.toggle("active", !!pl.loop);
  $("#pl-auto").classList.toggle("active", !!pl.auto);
  $("#pl-save").classList.toggle("dirty", plDirty());
  $("#pl-delete").classList.toggle("hidden", !plSaved());
  $("#pl-clear").disabled = !pl.items.length;
}
$("#pl-go").addEventListener("click", plGo);
$("#pl-prev").addEventListener("click", () => { if (state.pl.pos >= 0) { state.pl.pos--; plChanged(); } });
$("#pl-next").addEventListener("click", () => {
  const n = plNextIndex();
  if (n >= 0) { state.pl.pos = n; plChanged(); }
});
$("#pl-stop").addEventListener("click", () => {
  const id = state.plRun?.id ?? state.pl.items[state.pl.pos];
  state.plRun = null;
  if (id && !send({ type: "stop", button: id })) api("POST", `/api/stop/${id}`).catch(handleError);
  renderPlaylist();
});
state.plRec = false;
$("#pl-rec").addEventListener("click", () => {
  if (state.mutes.locked && !state.plRec) return flashLock();
  state.plRec = !state.plRec;
  $("#pl-rec").classList.toggle("active", state.plRec);
  document.body.classList.toggle("pl-recording", state.plRec);
  if (state.plRec) toast("Aufnahme: jeder gespielte Knopf wird an die Playlist angehängt");
});
$("#pl-loop").addEventListener("click", () => { state.pl.loop = !state.pl.loop; plChanged(); });
$("#pl-auto").addEventListener("click", () => { state.pl.auto = !state.pl.auto; plChanged(); });
$("#pl-name").addEventListener("input", (e) => { state.pl.name = e.target.value; localStorage.setItem(plKey(), JSON.stringify(state.pl)); $("#pl-save").classList.toggle("dirty", plDirty()); });
$("#pl-select").addEventListener("change", (e) => {
  const p = state.session?.playlists?.find((x) => x.id === e.target.value);
  if (plDirty() && state.pl.items.length && !confirm("Ungespeicherte Änderungen an der Playlist verwerfen?")) { renderPlaylist(); return; }
  state.pl = p ? { id: p.id, name: p.name, items: [...p.items], pos: -1, auto: !!p.auto, loop: !!p.loop } : plEmpty();
  state.plRun = null;
  plChanged();
});
$("#pl-save").addEventListener("click", () => {
  if (state.mutes.locked) return flashLock();
  const s = state.session;
  if (!s || !state.pl.items.length) return toast("Die Playlist ist leer.", true);
  s.playlists ||= [];
  const name = (state.pl.name || "").trim() || `Playlist ${s.playlists.length + 1}`;
  let p = plSaved();
  if (!p) { p = { id: newId() }; s.playlists.push(p); }
  Object.assign(p, { name, items: [...state.pl.items], auto: !!state.pl.auto, loop: !!state.pl.loop });
  state.pl.id = p.id; state.pl.name = name;
  scheduleSave();
  plChanged();
  toast(`Playlist „${name}“ gespeichert`);
});
$("#pl-clear").addEventListener("click", () => {
  if (state.mutes.locked) return flashLock();
  if (state.pl.items.length > 3 && plDirty() && !confirm("Playlist leeren?")) return;
  state.pl = { ...plEmpty(), auto: state.pl.auto, loop: state.pl.loop };
  state.plRun = null;
  plChanged();
});
$("#pl-delete").addEventListener("click", () => {
  if (state.mutes.locked) return flashLock();
  const p = plSaved();
  if (!p || !confirm(`Gespeicherte Playlist „${p.name}“ löschen?`)) return;
  state.session.playlists = state.session.playlists.filter((x) => x !== p);
  state.pl.id = null;
  scheduleSave();
  plChanged();
});
$("#pl-export").addEventListener("change", (e) => {
  const fmt = e.target.value;
  e.target.value = "";
  if (!fmt) return;
  if (!state.pl.items.length) return toast("Die Playlist ist leer.", true);
  const name = (state.pl.name || "").trim() || "Playlist";
  const rows = state.pl.items.map((id, i) => {
    const b = findButton(id);
    const info = b?.file ? state.media.get(b.file) : null;
    const dur = isImage(b) ? b.image_time : info && info !== "pending" && info.duration ? info.duration / (b.speed || 1) : null;
    return { pos: i + 1, label: plLabel(id), bank: plBankOf(id)?.name || "", kind: b?.kind || "", key: b?.key || "",
      file: b?.kind === "live" ? null : b?.file || null, live_source: b?.kind === "live" ? b.live_source : undefined,
      duration: dur ? Math.round(dur * 10) / 10 : null, loop: !!b?.loop };
  });
  let text, mime, ext;
  if (fmt === "m3u") {
    text = "#EXTM3U\n#PLAYLIST:" + name + "\n" + rows.map((r) => r.file
      ? `#EXTINF:${r.duration ? Math.round(r.duration) : -1},${r.label}\n${r.file}` : `# ${r.pos}. ${r.label} (Live: ${r.live_source || "–"})`).join("\n") + "\n";
    mime = "audio/x-mpegurl"; ext = "m3u";
  } else if (fmt === "txt") {
    const total = rows.reduce((a, r) => a + (r.loop ? 0 : r.duration || 0), 0);
    text = `${name}\nSession: ${state.session?.name || ""}\n\n` + rows.map((r) =>
      `${String(r.pos).padStart(3)}. ${r.label}${r.key ? ` [${r.key}]` : ""}  ·  ${r.bank}  ·  ${r.loop ? "Loop" : r.duration ? fmtTime(r.duration) : "–"}${r.file ? `  ·  ${r.file}` : ""}`
    ).join("\n") + `\n\nGesamtdauer (ohne Loops): ${fmtTime(total)}\n`;
    mime = "text/plain"; ext = "txt";
  } else {
    text = JSON.stringify({ name, session: state.session?.name, auto: state.pl.auto, loop: state.pl.loop, items: rows }, null, 2);
    mime = "application/json"; ext = "json";
  }
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: mime + ";charset=utf-8" })),
    download: `${name.replace(/[\\/:*?"<>|]+/g, "_")}.${ext}` });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
});
