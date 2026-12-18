"use strict";
// ------------------------------------------------------------ Stumm

state.mutes = { buttons: new Set(), banks: new Set(), locked: false };
function setMutes(m) {
  const key = JSON.stringify(m);
  if (key === state.mutesKey) return;
  state.mutesKey = key;
  state.mutes = { buttons: new Set(m.buttons), banks: new Set(m.banks), locked: !!m.locked };
  showMutes();
}
function showMutes() {
  const bk = bank();
  const bankMuted = !!bk && state.mutes.banks.has(bk.id);
  for (const [id, btn] of state.btnEls) {
    const own = state.mutes.buttons.has(id);
    btn.classList.toggle("muted", own || bankMuted);
    btn.classList.toggle("muted-own", own);
  }
  const bm = $("#bank-mute");
  bm.classList.toggle("active", bankMuted);
  bm.firstChild.textContent = bankMuted ? "🔇" : "🔊";
  bm.title = bankMuted ? "Bank ist stumm – antippen zum Aufheben" : "Ganze Bank stummschalten (für alle Geräte)";
  for (const t of $("#bank-tabs").children) t.classList.toggle("muted", state.mutes.banks.has(t.dataset.bank));
  const lk = $("#lock-btn");
  lk.classList.toggle("active", state.mutes.locked);
  lk.firstChild.textContent = state.mutes.locked ? "🔒" : "🔓";
  lk.querySelector(".txt").textContent = state.mutes.locked ? " Gesperrt" : " Sperren";
  showMode();
  updateRSide();
  lk.title = state.mutes.locked
    ? "Gesperrt: Bearbeiten, Schnell-Schalter, Bank-Stumm und Playlist-Änderungen sind geschützt – antippen zum Entsperren. Abspielen geht weiter."
    : "Sperren: schützt Bearbeiten, Schnell-Schalter, Bank-Stumm und Playlist gegen versehentliches Verstellen (für alle Geräte)";
  document.body.classList.toggle("locked", state.mutes.locked);
}
function flashLock() {
  const lk = $("#lock-btn");
  lk.classList.remove("shake"); void lk.offsetWidth; lk.classList.add("shake");
}
$("#lock-btn").addEventListener("click", () => {
  const locked = !state.mutes.locked;
  state.mutes.locked = locked;
  showMutes();
  if (!send({ type: "lock", locked })) api("POST", "/api/lock", { locked }).catch(handleError);
});
function toggleMute(id) {
  const muted = !state.mutes.buttons.has(id);
  muted ? state.mutes.buttons.add(id) : state.mutes.buttons.delete(id);
  showMutes();
  if (!send({ type: "mute", button: id, muted })) api("POST", `/api/mute/${id}`, { muted }).catch(handleError);
}
$("#bank-mute").addEventListener("click", () => {
  const bk = bank();
  if (!bk) return;
  if (state.mutes.locked) { flashLock(); return; }
  const muted = !state.mutes.banks.has(bk.id);
  muted ? state.mutes.banks.add(bk.id) : state.mutes.banks.delete(bk.id);
  showMutes();
  if (!send({ type: "mute_bank", bank: bk.id, muted })) api("POST", `/api/mute-bank/${bk.id}`, { muted }).catch(handleError);
});

// ------------------------------------------------------------ Video-Ebenen A/B
state.layers = { target: "A", mode: "screen", opacity: 1, a: null, b: null };
function setLayers(l) {
  const key = JSON.stringify(l);
  if (key === state.layersKey) return;
  state.layersKey = key;
  state.layers = l;
  showLayers();
}
function showLayers() {
  const l = state.layers;
  for (const [id, cur] of [["#layer-a", l.a], ["#layer-b", l.b]]) {
    const x = $(id);
    x.classList.toggle("active", l.target === x.dataset.layer);
    x.classList.toggle("busy", !!cur);
    x.querySelector(".ln").textContent = cur ? plLabel(cur) : "–";
  }
  if (document.activeElement !== $("#layer-mode")) $("#layer-mode").value = l.mode;
  if (!state.layerDragging) $("#layer-opacity").value = Math.round(l.opacity * 100);
  $("#layer-opacity").title = `Deckkraft von Ebene B: ${Math.round(l.opacity * 100)} %`;
  document.body.classList.toggle("target-b", l.target === "B");
  updateRSide();
  const sv = $("#layer-save");
  sv.classList.toggle("busy", !!l.composing);
  sv.disabled = !l.b && !l.composing;
  sv.textContent = l.composing ? "⏳" : "💾";
  sv.title = l.composing ? `Wird gespeichert: ${l.composing}`
    : "Komposition speichern: A + B mit Mischmodus als neues Video im Pool (compositions/Session/Bank/A+B.mp4)";
}
$("#layer-save").addEventListener("click", async () => {
  if (state.layers.composing) return toast(`Wird noch gespeichert: ${state.layers.composing}`);
  try {
    const r = await api("POST", "/api/composition", { bank: bank()?.name || "Bank" });
    toast(`Speichere Komposition: ${r.name} …`);
  } catch (e) { handleError(e); }
});
function sendLayer(patch) {
  Object.assign(state.layers, patch);
  state.layersKey = null;
  showLayers();
  if (!send({ type: "layer", ...patch })) api("POST", "/api/layer", patch).catch(handleError);
}
for (const id of ["#layer-a", "#layer-b"]) {
  $(id).addEventListener("click", (e) => sendLayer({ target: e.currentTarget.dataset.layer }));
}
$("#layer-mode").addEventListener("change", (e) => {
  if (state.mutes.locked) { flashLock(); return showLayers(); }
  sendLayer({ mode: e.target.value });
});
let layerOpTimer = 0;
$("#layer-opacity").addEventListener("input", (e) => {
  if (state.mutes.locked) { flashLock(); return showLayers(); }
  state.layerDragging = true;
  clearTimeout(layerOpTimer);
  layerOpTimer = setTimeout(() => sendLayer({ opacity: Number(e.target.value) / 100 }), 80);
});
$("#layer-opacity").addEventListener("change", (e) => {
  state.layerDragging = false;
  if (!state.mutes.locked) sendLayer({ opacity: Number(e.target.value) / 100 });
});
