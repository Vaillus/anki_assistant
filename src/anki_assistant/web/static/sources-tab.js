/* Source-tab data logic: corpus CRUD, vault autocompletion.
   Loaded after api.js; before app.js (which wires the events that call these). */

"use strict";

function entryOf(s) {
  const e = { kind: s.kind, target: s.target };
  if (s.id) e.id = s.id;
  if (s.pages) e.pages = s.pages;
  if (s.note) e.note = s.note;
  return e;
}

/** Own sources only (on_deck === selected deck). Inherited sources are not sent in PUT. */
function ownEntries() {
  return (((S.corpus || {}).sources) || [])
    .filter((s) => s.on_deck === S.deck)
    .map(entryOf);
}

async function saveSources(entries) {
  await API.putSources(S.deck, entries);
  await loadCorpus();
  await loadDecks();
  draw();
}

async function removeSource(i) {
  const sources = ((S.corpus || {}).sources) || [];
  const src = sources[i];
  if (!src) return;
  if (src.on_deck !== S.deck) return; // inherited — cannot remove from here
  const entries = ownEntries().filter((e) => e.id !== src.id);
  try {
    await saveSources(entries);
  } catch (e) {
    S.error = e.message;
    draw();
  }
}

async function saveNewSource() {
  const f = S.srcForm;
  if (!f) return;
  const target = String(f.target || "").trim();
  if (!target) {
    f.error = "Provide a target.";
    draw();
    return;
  }
  const base = ownEntries();
  const entry = { kind: SOURCE_KINDS.indexOf(f.kind) >= 0 ? f.kind : detectKind(target), target };
  if (entry.kind === "pdf" && String(f.pages || "").trim()) entry.pages = String(f.pages).trim();
  if (String(f.note || "").trim()) entry.note = String(f.note).trim();
  f.saving = true;
  f.error = "";
  draw();
  try {
    await saveSources(base.concat([entry]));
    S.srcForm = null;
    draw();
  } catch (e) {
    f.saving = false;
    f.error = e.message;
    draw();
  }
}

/** Mark the sources the Mac's vault has (`local`): this server may not have the vault itself.
    When the cockpit does not answer, the sources stay as the server sees them. */
async function markLocal(corpus) {
  const files = ((corpus || {}).sources || []).filter((s) => s.kind !== "web");
  if (!files.length) return;
  try {
    const has = await API.vaultFiles(files.map((s) => s.target));
    files.forEach((s) => {
      s.local = has[s.target] === true;
      if (s.local) s.exists = true;
    });
  } catch (e) {
    /* no cockpit on this machine */
  }
}

/** The text of the deck's vault notes, by source id, for one turn of the chat. */
async function vaultTexts() {
  const notes = ((S.corpus || {}).sources || []).filter((s) => s.kind === "obsidian" && s.local);
  if (!notes.length) return {};
  const texts = await API.vaultTexts(notes.map((s) => s.target));
  const byId = {};
  notes.forEach((s) => {
    if (s.target in texts) byId[s.id] = texts[s.target];
  });
  return byId;
}

async function openLocal(target) {
  try {
    await API.vaultOpen(target);
  } catch (e) {
    S.error = "Not opened: " + e.message;
    draw();
  }
}

/** Fetch the highlights not read yet, then draw. Called while drawing: it never draws at once. */
async function loadPassages(ids) {
  const missing = ids.filter((id) => !(id in S.passages));
  if (!missing.length) return;
  missing.forEach((id) => { S.passages[id] = "loading"; });
  try {
    const found = await API.passages(missing);
    missing.forEach((id) => { S.passages[id] = found.find((p) => p.id === id) || null; });
  } catch (e) {
    missing.forEach((id) => { S.passages[id] = null; });
  }
  draw();
}

/** A card's passages as Claude reads them: book, chapter, quote, Hugo's remark. */
function passagesForChat(card) {
  return passageIds(card)
    .map((id) => S.passages[id])
    .filter((p) => p && p !== "loading")
    .map((p) => p.book + ", « " + p.chapter + " »: « " + p.text + " »" + (p.remark ? " (reader's remark: " + p.remark + ")" : ""));
}

const lookupVaultNotes = debounce(async (query) => {
  if (!query || query.length < 2) return;
  try {
    const names = await API.vaultNotes(query);
    const dl = document.getElementById("vault-notes");
    if (!dl) return;
    dl.innerHTML = (names || [])
      .slice(0, 50)
      .map((n) => '<option value="' + esc(n) + '"></option>')
      .join("");
  } catch (e) {
    /* autocomplete is best-effort */
  }
}, 250);

const lookupVaultPdfs = debounce(async (query) => {
  if (!query || query.length < 2) return;
  try {
    const paths = await API.vaultPdfs(query);
    const dl = document.getElementById("vault-pdfs");
    if (!dl) return;
    dl.innerHTML = (paths || [])
      .slice(0, 50)
      .map((p) => '<option value="' + esc(p) + '"></option>')
      .join("");
  } catch (e) {
    /* autocomplete is best-effort */
  }
}, 250);
