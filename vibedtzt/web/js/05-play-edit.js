"use strict";
// --------------------------------------------------------- Abspielen

function press(id, fromPlaylist = false) {
  // Aufnahme: jeder gespielte Knopf wird an die Playlist angehängt
  if (state.plRec && !fromPlaylist && !state.editing) {
    const b = findButton(id);
    const stopping = b?.toggle && state.btnEls.get(id)?.classList.contains("playing");
    if (b && !stopping) plAdd(id);
  }
  if (!send({ type: "press", button: id })) {
    api("POST", `/api/press/${id}`).catch(handleError);
  }
}

function onButtonPointerDown(ev, b, btn) {
  if (ev.button !== 0 && ev.pointerType === "mouse") return;
  if (isReduced()) return reducedPointerDown(ev, b, btn);
  if (!state.editing) {
    ev.preventDefault();
    press(b.id);
    btn.classList.remove("flash");
    void btn.offsetWidth;
    btn.classList.add("flash");
    return;
  }
  startDrag(ev, b, btn);
}

$("#stop-all").addEventListener("pointerdown", (ev) => {
  ev.preventDefault();
  if (!send({ type: "stop_all", fade_out: 0 })) api("POST", "/api/stop_all", { fade_out: 0 }).catch(handleError);
});
$("#fade-all").addEventListener("click", () => {
  if (!send({ type: "stop_all", fade_out: 3 })) api("POST", "/api/stop_all", { fade_out: 3 }).catch(handleError);
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && state.keyLearn) return setKeyLearn(null);
  if (ev.key === "Escape" && !$("#picker").classList.contains("hidden")) return closePicker();
  if (ev.key === "Escape" && !$("#pool").classList.contains("hidden")) {
    if (ev.target.id === "pool-search" && ev.target.value) { ev.target.value = ""; return renderPool(); }
    return closePool();
  }
  if (ev.key === "Escape" && !$("#folder-fill").classList.contains("hidden")) return closeFolderFill();
  if (ev.key === "Escape" && !ev.target.matches("input, select, textarea")) {
    send({ type: "stop_all", fade_out: 0 });
    return;
  }
  if (ev.code === "Space" && !ev.repeat && state.pl.items.length && !state.editing
      && !ev.target.matches("input, select, textarea") && !(ev.target.matches("button") && !ev.target.classList.contains("btn"))
      && !modalOpen()) {
    ev.preventDefault();
    return plGo();
  }
  onKeyTrigger(ev);
});

// ---------------------------------------------- Bearbeiten: Ziehen & Klicken

function startDrag(ev, b, btn, gripOnly = false) {
  const startX = ev.clientX, startY = ev.clientY;
  let dragging = false, target = null;
  btn.setPointerCapture(ev.pointerId);

  const move = (e) => {
    if (!dragging && Math.hypot(e.clientX - startX, e.clientY - startY) > 8) {
      dragging = true;
      btn.style.opacity = "0.6";
    }
    if (!dragging) return;
    btn.style.transform = `translate(${e.clientX - startX}px, ${e.clientY - startY}px)`;
    btn.style.pointerEvents = "none";
    const under = document.elementFromPoint(e.clientX, e.clientY)?.closest(".cell");
    btn.style.pointerEvents = "";
    if (under !== target) {
      target?.classList.remove("drop-target");
      target = under;
      target?.classList.add("drop-target");
    }
  };
  const up = () => {
    btn.removeEventListener("pointermove", move);
    btn.removeEventListener("pointerup", up);
    btn.removeEventListener("pointercancel", up);
    target?.classList.remove("drop-target");
    btn.style.transform = "";
    btn.style.opacity = "";
    if (!dragging) return gripOnly ? undefined : openEditor(b.id);
    if (target) moveButton(b, Number(target.dataset.row), Number(target.dataset.col));
  };
  btn.addEventListener("pointermove", move);
  btn.addEventListener("pointerup", up);
  btn.addEventListener("pointercancel", up);
}

function moveButton(b, row, col) {
  if (b.row === row && b.col === col) return;
  const other = bank().buttons.find((x) => x.row === row && x.col === col && x.id !== b.id);
  if (other) {
    // Plätze tauschen; Taste und MIDI gehören zum Platz und bleiben dort
    other.row = b.row; other.col = b.col;
    [b.key, other.key] = [other.key ?? null, b.key ?? null];
    [b.midi, other.midi] = [other.midi ?? null, b.midi ?? null];
  }
  b.row = row; b.col = col;
  render();
  scheduleSave();
}

function createButton(row, col, kind = "audio") {
  const b = {
    id: newId(), kind, label: "", color: bankPalette(bank())[row]?.[col] ?? bank().color, file: null,
    row, col, volume: 1, speed: 1, loop: false, keep_pitch: false, overlay: true, toggle: true, fade_in: 0, fade_out: 0,
    midi: null, hold_last_frame: false, mute: false, image_time: null, key: null,
  };
  // Nutzt die Bank schon Tasten, bekommt der neue Knopf die Taste seiner Position
  const k = keyFor(row, col);
  if (k && bank().buttons.some((x) => x.key) && !bank().buttons.some((x) => x.key === k)) b.key = k;
  bank().buttons.push(b);
  scheduleSave();
  openEditor(b.id);
}


// ----------------------------------------------------------- Knopf-Editor

function openEditor(id) {
  closePanels();
  state.selected = id;
  $("#editor").classList.remove("hidden");
  render();
  showMidiStatus();
}

const baseName = (p) => p.split("/").pop();
const dirName = (p) => (p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "");

function updateFileButton(current) {
  const btn = $("#ed-file");
  const missing = current && !state.pool.some((f) => f.name === current);
  btn.replaceChildren(
    current
      ? el("span", {}, IMAGE_RE.test(current) ? "🖼 " : null, dirName(current) ? el("span", { class: "dir", textContent: `${dirName(current)}/` }) : null,
          baseName(current), missing ? " ⚠ fehlt im Pool" : "")
      : "📁 Datei wählen …",
  );
  btn.title = current || "Datei wählen";
}

function fillEditor() {
  const b = currentButton();
  if (!b) return closePanels();
  updateFileButton(b.file);
  renderColorChoices(b);
  if (document.activeElement?.closest("#editor") && document.activeElement.tagName !== "BUTTON") return;
  $("#ed-label").value = b.label;
  $("#ed-color").value = b.color;
  showVolume(b.volume);
  showSpeed(b.speed);
  $("#ed-keep-pitch").checked = !!b.keep_pitch;
  $("#ed-keep-pitch-hint").classList.toggle("hidden", !b.keep_pitch);
  $("#ed-loop").checked = b.loop;
  $("#ed-stop-others").checked = !b.overlay;
  $("#ed-again").value = b.toggle ? (b.again || "std") : "multi";
  $("#ed-fade-in").value = b.fade_in;
  $("#ed-fade-out").value = b.fade_out;
  $("#ed-start").value = b.start ? +(+b.start).toFixed(3) : "";
  $("#ed-image-time").value = b.image_time ?? "";
  $("#ed-end").value = b.end != null ? +(+b.end).toFixed(3) : "";
  $("#ed-midi-text").textContent = midiText(b.midi);
  $("#ed-key-text").textContent = b.key || "–";
  $("#ed-key-text").classList.toggle("empty", !b.key);
  showKind(b);
}

function showKind(b) {
  const video = b.kind === "video";
  $("#editor").classList.toggle("is-video", video);
  $("#editor").classList.toggle("is-image", isImage(b));
  $("#ed-preload-text").textContent = isImage(b) ? "⚡ Bild vorladen" : "⚡ Video vorladen";
  $("#editor").classList.toggle("is-live", b.kind === "live");
  if (b.kind === "live") showLive(b);
  for (const k of document.querySelectorAll(".kind-switch button")) {
    k.classList.toggle("active", k.dataset.kind === (b.kind || "audio"));
  }
  $("#ed-hold").checked = !!b.hold_last_frame;
  $("#ed-mute").checked = !!b.mute;
  $("#ed-preload").checked = !!b.preload;
  $("#ed-pingpong").checked = !!b.pingpong;
  $("#ed-pingpong").disabled = !b.loop;
  $("#ed-stop-others-label span").textContent = video ? "Audio stoppen" : "Andere stoppen";
  $("#ed-stop-others-label").title = video ? "Beim Start laufende Audio-Sounds stoppen" : "Beim Start alle anderen Sounds stoppen";
}

// ------------------------------------------------------------ Live-Ebene

async function loadLiveSources() {
  try {
    const r = await api("GET", "/api/live-sources");
    Object.assign(live, r, { loaded: true });
  } catch (e) { return; }
  $("#live-sources").replaceChildren(...live.sources.map((x) => el("option", { value: x.value, label: x.label })));
  const sel = $("#ed-live-mode");
  if (!sel.options.length) sel.replaceChildren(...Object.entries(live.modes).map(([v, t]) => el("option", { value: v, textContent: t })));
  const b = currentButton();
  if (b?.kind === "live") showLive(b);
}

function showLive(b) {
  if (!live.loaded) { loadLiveSources(); }
  if (document.activeElement !== $("#ed-live-source")) $("#ed-live-source").value = b.live_source || "";
  $("#ed-live-mode").value = b.live_mode || "screen";
  const op = b.live_opacity ?? 1;
  $("#ed-live-opacity").value = op;
  if (document.activeElement !== $("#ed-live-opacity-num")) $("#ed-live-opacity-num").value = Math.round(op * 100);
  $("#ed-live-opacity-reset").disabled = op === 1;
  $("#ed-live-size").value = String(b.live_size ?? 0.33);
  $("#ed-live-corner").value = b.live_corner || "br";
  $("#ed-live-key").value = b.live_key || "#00ff00";
  $("#ed-live-similarity").value = b.live_similarity ?? 0.25;
  $("#ed-live-mirror").checked = !!b.live_mirror;
  const f = $(".live-fields");
  f.classList.toggle("mode-pip", b.live_mode === "pip");
  f.classList.toggle("mode-key", b.live_mode === "key");
  $("#ed-live-error").textContent = live.available === false ? "Video (mpv) ist am Server nicht verfügbar." : (live.error || "");
}

function liveField(field, value) {
  editField(field, value);
  const b = currentButton();
  if (b) showLive(b);
}
$("#ed-live-source").addEventListener("change", (e) => liveField("live_source", e.target.value.trim()));
$("#ed-live-mode").addEventListener("change", (e) => liveField("live_mode", e.target.value));
$("#ed-live-opacity").addEventListener("input", (e) => liveField("live_opacity", +e.target.value));
$("#ed-live-opacity-num").addEventListener("change", (e) => liveField("live_opacity", clamp((+e.target.value || 0) / 100, 0, 1)));
$("#ed-live-opacity-reset").addEventListener("click", () => liveField("live_opacity", 1));
$("#ed-live-size").addEventListener("change", (e) => liveField("live_size", +e.target.value));
$("#ed-live-corner").addEventListener("change", (e) => liveField("live_corner", e.target.value));
$("#ed-live-key").addEventListener("change", (e) => liveField("live_key", e.target.value));
$("#ed-live-similarity").addEventListener("change", (e) => liveField("live_similarity", +e.target.value));
$("#ed-live-mirror").addEventListener("change", (e) => liveField("live_mirror", e.target.checked));

for (const k of document.querySelectorAll(".kind-switch button")) {
  k.addEventListener("click", () => {
    const b = currentButton();
    if (!b || (b.kind || "audio") === k.dataset.kind) return;
    b.kind = k.dataset.kind;
    // Datei passt nicht mehr zur Art? Dann entfernen.
    const f = b.file && state.pool.find((x) => x.name === b.file);
    if (b.file && (!f || !fitsKind(f, b.kind))) b.file = null;
    scheduleSave();
    render();
    fillEditor();
  });
}
