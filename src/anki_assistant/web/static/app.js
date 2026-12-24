/* Event wiring, queue decisions, keyboard, boot.
   Loaded last; source-tab data logic is in sources-tab.js. */

"use strict";

/* ---------------- loading ---------------- */

async function loadDecks() {
  try {
    const res = await API.decks();
    S.decks = (res && res.decks) || [];
    S.labels = (res && res.labels) || [];
    S.priorityCount = (res && res.priority_count) || 0;
  } catch (e) {
    S.error = e.message;
  }
}

async function loadNotes() {
  const deck = S.deck;
  if (!deck) return;
  try {
    const n = await API.notes(deck);
    if (S.deck !== deck) return;
    S.notes = n || { deck, total: 0, flagged: 0, notes: [] };
    S.error = "";
    selectFirstFlagged();
  } catch (e) {
    if (S.deck !== deck) return;
    S.error = e.message;
    S.notes = { deck, total: 0, flagged: 0, notes: [] };
  }
  draw();
}

async function loadPriorityNotes() {
  try {
    const res = await API.priorityNotes();
    if (S.deck !== PRIORITY_DECK) return;
    const notes = (res && res.notes) || [];
    S.notes = { deck: PRIORITY_DECK, total: notes.length, flagged: notes.length, notes };
    S.priorityCount = notes.length;
    S.error = "";
    selectFirstFlagged();
  } catch (e) {
    if (S.deck !== PRIORITY_DECK) return;
    S.error = e.message;
    S.notes = { deck: PRIORITY_DECK, total: 0, flagged: 0, notes: [] };
  }
  draw();
}

async function selectPriority() {
  if (S.deck === PRIORITY_DECK || S.ws) return;
  S.deck = PRIORITY_DECK;
  S.notes = null;
  S.selNote = null;
  S.revealed = {};
  S.corpus = null;
  S.srcForm = null;
  S.error = "";
  draw();
  await loadPriorityNotes();
}

async function loadCorpus() {
  const deck = S.deck;
  if (!deck) return;
  S.corpusLoading = true;
  draw();
  try {
    const c = await API.corpus(deck);
    await markLocal(c);
    if (S.deck !== deck) return;
    S.corpus = c || { deck, inherited_from: null, sources: [] };
  } catch (e) {
    if (S.deck !== deck) return;
    S.corpus = { deck, inherited_from: null, sources: [] };
    S.error = e.message;
  } finally {
    S.corpusLoading = false;
  }
  draw();
}

async function selectDeck(name) {
  if (S.deck === name || S.ws) return;
  S.deck = name;
  S.notes = null;
  S.selNote = null;
  S.revealed = {};
  S.corpus = null;
  S.srcForm = null;
  S.error = "";
  draw();
  await Promise.all([loadNotes(), loadCorpus()]);
}

async function refreshUndoStatus() {
  try {
    const s = await API.undoStatus();
    S.undoAvailable = !!(s && s.available);
  } catch (e) {
    S.undoAvailable = false;
  }
}

/* ---------------- selection ---------------- */

function selectFirstFlagged() {
  const vis = visibleNotes();
  const first = vis.find((n) => n.flagged) || vis[0];
  S.selNote = first ? first.note_id : null;
}

function selectNextFlagged(fromIndex) {
  const vis = visibleNotes();
  if (!vis.length) {
    S.selNote = null;
    return;
  }
  const idx = Math.max(0, Math.min(fromIndex, vis.length - 1));
  const next = vis.slice(idx).find((n) => n.flagged) || vis.find((n) => n.flagged) || vis[idx];
  S.selNote = next ? next.note_id : null;
}

function moveSelection(delta) {
  const vis = visibleNotes();
  if (!vis.length) return;
  const i = vis.findIndex((n) => n.note_id === S.selNote);
  const next = i < 0 ? 0 : Math.max(0, Math.min(vis.length - 1, i + delta));
  S.selNote = vis[next].note_id;
  draw();
  const el = document.querySelector('.note[data-note="' + S.selNote + '"]');
  if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
}

/* ---------------- decisions (specs/review.md#decisions) ---------------- */

/* Called after every write and after a workspace closes: re-fetch the queue and the deck
   counts, then move on to the next flagged note. */
async function afterDecision(opts) {
  const o = opts || {};
  const vis = visibleNotes();
  const target = o.resolvedId || S.selNote;
  const prevIndex = Math.max(
    0,
    vis.findIndex((n) => n.note_id === target),
  );
  S.busy = true;
  draw();
  try {
    const isPriority = S.deck === PRIORITY_DECK;
    const notesFetch = isPriority ? API.priorityNotes() : API.notes(S.deck);
    const res = await Promise.all([notesFetch, API.decks()]);
    if (isPriority) {
      const notes = (res[0] && res[0].notes) || [];
      S.notes = { deck: PRIORITY_DECK, total: notes.length, flagged: notes.length, notes };
    } else {
      S.notes = res[0] || S.notes;
    }
    const decksRes = res[1];
    S.decks = (decksRes && decksRes.decks) || S.decks;
    S.labels = (decksRes && decksRes.labels) || S.labels;
    S.priorityCount = (decksRes && decksRes.priority_count) || 0;
    S.revealed = {};
    S.error = "";
  } catch (e) {
    S.error = e.message;
  }
  S.busy = false;
  if (!o.keepSelection || !noteById(S.selNote)) selectNextFlagged(prevIndex);
  draw();
}

/* Garder: the flag was a false alarm; clear it, change nothing else. */
async function keepNote(noteId) {
  const note = noteById(noteId);
  if (!note || S.busy || S.ws) return;
  S.busy = true;
  S.error = "";
  draw();
  try {
    await API.keep(noteId);
    S.busy = false;
    await afterDecision({ resolvedId: noteId });
  } catch (e) {
    S.error = e.message;
    S.busy = false;
    draw();
  }
}

/* ---------------- create deck (specs/review.md#creating-a-deck) ---------------- */

async function submitNewDeck() {
  if (!S.newDeck) return;
  var name = (S.newDeck.value || "").trim();
  if (!name) { S.newDeck.error = "Nom vide"; draw(); return; }
  var exists = (S.decks || []).some(function (d) { return d.name === name; });
  if (exists) { S.newDeck.error = "Ce paquet existe déjà"; draw(); return; }
  S.busy = true;
  S.newDeck.error = "";
  draw();
  try {
    await API.createDeck(name);
    S.newDeck = null;
    S.busy = false;
    await loadDecks();
    S.showAllDecks = true;
    await selectDeck(name);
  } catch (e) {
    S.busy = false;
    if (e.status === 409) S.newDeck.error = "Ce paquet existe déjà";
    else S.newDeck.error = e.message;
    draw();
  }
}

// specs/review.md#renaming-a-deck
async function renameDeck(row) {
  const typed = prompt("Nouveau nom du paquet", row.name);
  if (typed === null || !typed.trim() || typed.trim() === row.name) return;
  S.busy = true;
  draw();
  try {
    const res = await API.renameDeck(row.id, typed.trim());
    const old = row.name;
    const follows = S.deck === old || (S.deck && S.deck.indexOf(old + "::") === 0);
    const target = follows ? res.name + S.deck.slice(old.length) : null;
    S.busy = false;
    await loadDecks();
    if (target) { S.deck = null; await selectDeck(target); }
    else draw();
  } catch (e) {
    S.busy = false;
    alert(e.message);
    draw();
  }
}

async function deleteDeck(name) {
  if (!confirm("Supprimer le paquet « " + name + " » et toutes ses cartes ?")) return;
  S.busy = true;
  draw();
  try {
    await API.deleteDeck(name);
    if (S.deck === name) { S.deck = null; S.notes = null; S.corpus = null; }
    S.busy = false;
    await loadDecks();
    draw();
  } catch (e) {
    S.busy = false;
    S.error = e.message;
    draw();
  }
}

/* ---------------- delegated events ---------------- */

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-act]");
  if (!el) return;
  const act = el.getAttribute("data-act");
  const noteId = el.getAttribute("data-note") ? Number(el.getAttribute("data-note")) : null;

  if (act === "full-sync") { // the notice sits above the workspace overlay too
    chooseFullSync(el.getAttribute("data-direction"));
    return;
  }

  // Everything the workspace owns, plus the source chips it shares with nobody now.
  if (act.indexOf("ws-") === 0 || act === "attach-src" || act === "detach-src") {
    wsClick(act, el, e);
    return;
  }
  if (S.ws) return; // the page behind the overlay is inert

  if (act === "priority") {
    selectPriority();
  } else if (act === "deck") {
    selectDeck(el.getAttribute("data-deck"));
  } else if (act === "alldecks") {
    S.showAllDecks = !S.showAllDecks;
    draw();
  } else if (act === "onlyflagged") {
    S.onlyFlagged = !S.onlyFlagged;
    if (!noteById(S.selNote)) selectFirstFlagged();
    draw();
  } else if (act === "note") {
    // A hidden cloze reveals; anything else opens the workspace on the note.
    const cloze = e.target.closest(".cloze.hidden");
    S.selNote = noteId;
    if (cloze) {
      toggleReveal(noteId);
      draw();
    } else {
      openWorkspace(noteId);
    }
  } else if (act === "reveal") {
    e.stopPropagation();
    toggleReveal(noteId);
    draw();
  } else if (act === "keep") {
    e.stopPropagation();
    keepNote(noteId);
  } else if (act === "open-ws") {
    openWorkspace(null);
  } else if (act === "undo") {
    undoLastValidation();
  } else if (act === "dismiss-error") {
    S.error = "";
    draw();
  } else if (act === "remove-src") {
    removeSource(Number(el.getAttribute("data-i")));
  } else if (act === "add-src") {
    S.srcForm = { kind: "obsidian", target: "", pages: "", note: "", copyInherited: true };
    S.refocus = "src-target";
    draw();
  } else if (act === "src-cancel") {
    S.srcForm = null;
    draw();
  } else if (act === "src-save") {
    saveNewSource();
  } else if (act === "open-local") {
    openLocal(el.getAttribute("data-target"));
  } else if (act === "open-pdf") {
    API.openSourceFile((S.corpus || {}).deck || S.deck, el.getAttribute("data-id")).catch(() => {});
  } else if (act === "new-deck") {
    S.newDeck = { value: "", error: "" };
    S.refocus = "new-deck";
    draw();
  }
});

document.addEventListener("input", (e) => {
  const el = e.target.closest("[data-input]");
  if (!el) return;
  const key = el.getAttribute("data-input");
  if (key === "theme") {
    setTheme(el.value);
    return;
  }
  if (key === "deck-search") {
    S.deckQuery = el.value;
    refreshDeckRows();
    return;
  }
  if (key === "new-deck") {
    if (S.newDeck) S.newDeck.value = el.value;
    return;
  }
  if (S.ws) {
    wsInput(key, el);
    return;
  }
  if (!S.srcForm) return;
  if (key === "src-target") {
    S.srcForm.target = el.value;
    // Only auto-switch kind on a positive match (URL or .pdf); partial text like "attention"
    // must not force the kind back to obsidian when the user already picked pdf.
    const detected = detectKind(el.value);
    if (detected !== "obsidian" && detected !== S.srcForm.kind) {
      S.srcForm.kind = detected;
      const sel = document.querySelector('[data-input="src-kind"]');
      if (sel) sel.value = detected;
      S.refocus = "src-target";
      draw();
    }
    const kind = S.srcForm.kind;
    if (kind === "obsidian") lookupVaultNotes(el.value.trim());
    else if (kind === "pdf") lookupVaultPdfs(el.value.trim());
  } else if (key === "src-kind") {
    S.srcForm.kind = el.value;
    draw();
  } else if (key === "src-pages") {
    S.srcForm.pages = el.value;
  } else if (key === "src-note") {
    S.srcForm.note = el.value;
  }
});

/* A workspace field textarea losing focus goes back to its rendered form. */
document.addEventListener("focusout", (e) => {
  const el = e.target;
  if (el && el.getAttribute && el.getAttribute("data-input") === "ws-field") wsBlur(el);
});

/* ---------------- context menu (specs/review.md#creating-a-deck, #labels) ---------------- */

function deckByName(name) {
  return (S.decks || []).find((d) => d.name === name) || null;
}

/* Why setting the label `labelId` (null: a new one) on deck `d` is refused, or "": a deck under
   it carrying a group's label, or another label (specs/review.md#labels). */
function labelRefusal(d, labelId) {
  const prefix = d.name + "::";
  const carrier = (S.decks || []).find(
    (r) =>
      r.name.indexOf(prefix) === 0 &&
      r.label &&
      (r.label.how === "group" || (r.label.how === "set" && r.label.id !== labelId)),
  );
  return carrier ? carrier.leaf + " porte l'étiquette " + carrier.label.name : "";
}

function ctxItem(act, deck, text, opts) {
  const o = opts || {};
  return (
    '<div class="ctx-item' + (o.cls ? " " + o.cls : "") + (o.off ? " off" : "") + '"' +
    (o.off ? "" : ' data-act="' + act + '"') +
    ' data-deck="' + esc(deck) + '"' +
    (o.label ? ' data-label="' + esc(o.label) + '"' : "") +
    (o.note ? ' title="' + esc(o.note) + '"' : "") +
    ">" + esc(text) + "</div>" +
    (o.off && o.note ? '<div class="ctx-note">' + esc(o.note) + "</div>" : "")
  );
}

function labelItems(d) {
  if (d.label && d.label.how !== "set") {
    return ctxItem("", d.name, "Étiquette : " + d.label.name, {
      off: true,
      note: "Couvert par l'étiquette " + d.label.name,
    });
  }
  let out = ctxItem("", d.name, "Étiquette ▸", { off: true });
  (S.labels || []).forEach((l) => {
    if (d.label && d.label.id === l.id) return;
    const refused = labelRefusal(d, l.id);
    out += ctxItem("ctx-label", d.name, l.name, {
      cls: "ctx-sub", label: l.id, off: !!refused, note: refused,
    });
  });
  const refusedNew = labelRefusal(d, null);
  out += ctxItem("ctx-label-new", d.name, "Nouvelle étiquette…", {
    cls: "ctx-sub", off: !!refusedNew, note: refusedNew,
  });
  if (d.label && d.label.how === "set") {
    out += ctxItem("ctx-label-off", d.name, "Retirer l'étiquette", { cls: "ctx-sub" });
  }
  return out;
}

document.addEventListener("contextmenu", function (e) {
  var el = e.target.closest(".deck[data-deck]");
  if (!el || S.ws) return;
  e.preventDefault();
  // Remove any existing menu
  var old = document.getElementById("ctx-menu");
  if (old) old.remove();
  var deckName = el.getAttribute("data-deck");
  var d = deckByName(deckName);
  var menu = document.createElement("div");
  menu.id = "ctx-menu";
  menu.className = "ctx-menu";
  menu.innerHTML =
    ctxItem("ctx-new-child", deckName, "Nouveau sous-paquet") +
    (d ? labelItems(d) : "") +
    (d && d.can_group
      ? ctxItem("ctx-group-label", deckName, "Transformer en étiquette", {
          off: !!d.group_refused, note: d.group_refused || "",
        })
      : "") +
    ctxItem("ctx-rename-deck", deckName, "Renommer le paquet") +
    ctxItem("ctx-delete-deck", deckName, "Supprimer le paquet", { cls: "danger" });
  menu.style.left = e.clientX + "px";
  menu.style.top = e.clientY + "px";
  document.body.appendChild(menu);
  function dismiss() {
    menu.remove();
    document.removeEventListener("click", dismiss, true);
    document.removeEventListener("contextmenu", dismiss, true);
  }
  setTimeout(function () {
    document.addEventListener("click", dismiss, true);
    document.addEventListener("contextmenu", dismiss, true);
  }, 0);
  menu.addEventListener("click", function (ev) {
    var item = ev.target.closest("[data-act]");
    if (!item) return;
    dismiss();
    var act = item.getAttribute("data-act");
    var deck = item.getAttribute("data-deck");
    var row = deckByName(deck);
    if (act === "ctx-new-child") {
      S.newDeck = { value: deck + "::", error: "" };
      S.refocus = "new-deck";
      draw();
    } else if (act === "ctx-rename-deck" && row) {
      renameDeck(row);
    } else if (act === "ctx-delete-deck") {
      deleteDeck(deck);
    } else if (act === "ctx-label" && row) {
      deckLabel({ deck_id: row.id, label_id: item.getAttribute("data-label") });
    } else if (act === "ctx-label-new" && row) {
      var name = prompt("Nom de la nouvelle étiquette");
      if (name && name.trim()) deckLabel({ deck_id: row.id, name: name.trim() });
    } else if (act === "ctx-label-off" && row) {
      deckLabel({ deck_id: row.id });
    } else if (act === "ctx-group-label" && row) {
      groupLabel(row);
    }
  });
});

/* A write to the app's tree, then the tree reloaded. */
async function treeWrite(fn) {
  S.busy = true;
  S.error = "";
  draw();
  try {
    await fn();
  } catch (e) {
    S.error = e.message;
  }
  S.busy = false;
  await loadDecks();
  draw();
}

function deckLabel(body) {
  return treeWrite(() => API.setDeckLabel(body));
}

/* Turn a group into a label, after one confirmation stating what moves in Anki and what is
   shared (specs/review.md#labels). */
async function groupLabel(row) {
  let fx;
  try {
    fx = await API.groupLabelEffects(row.id);
  } catch (e) {
    S.error = e.message;
    draw();
    return;
  }
  if (fx.refused) {
    S.error = fx.refused;
    draw();
    return;
  }
  const lines = [];
  if (fx.own_cards) {
    lines.push(
      fx.own_cards + " cartes sont rangées directement dans " + row.leaf + ". Elles passent " +
        (fx.misc_exists ? "dans son sous-paquet " : "dans un nouveau sous-paquet, ") +
        fx.misc + ", dans Anki.",
    );
  }
  if (fx.sources) {
    lines.push(
      "Ses " + fx.sources + " sources sont partagées avec chacun de ses sous-paquets, puis retirées de " +
        row.leaf + ".",
    );
  }
  if (lines.length && !confirm("Transformer " + row.leaf + " en étiquette ?\n\n" + lines.join("\n\n"))) {
    return;
  }
  await treeWrite(async () => {
    await API.groupLabel(row.id);
    if (S.deck === row.name) {
      S.deck = null;
      S.notes = null;
      S.corpus = null;
    }
  });
}

/* ---------------- moving a deck (specs/review.md#moving-a-deck) ---------------- */

/* The deck of tree parent `parent` that `row` is, or sits under; null when it is outside. */
function childOf(row, parent, byId) {
  let r = row;
  while (r && r.parent_id !== parent) r = byId[r.parent_id];
  return r || null;
}

/* Where the dragged deck lands for the drop line above visible row `line`: { before } or
   { after, afterRow }, or null when the drop is refused. */
function dropPlace(line) {
  const drag = S.drag;
  if (!drag) return null;
  const vis = visibleDecks();
  const byId = {};
  (S.decks || []).forEach((d) => { byId[d.id] = d; });
  const below = vis[line];
  const above = vis[line - 1];
  if (below && below.parent_id === drag.parent) return { before: below.id };
  if (!above) return null;
  const last = childOf(above, drag.parent, byId);
  if (!last) return null;
  if (below && childOf(below, drag.parent, byId)) return null; // among a deck's sub-decks
  return { after: last.id, afterRow: above.id };
}

function clearDropLine() {
  document.querySelectorAll(".deck.drop-before, .deck.drop-after").forEach((el) => {
    el.classList.remove("drop-before", "drop-after");
  });
}

function dropLineAt(e) {
  const el = e.target.closest && e.target.closest(".deck[data-id]");
  if (!el) return null;
  const vis = visibleDecks();
  const id = Number(el.getAttribute("data-id"));
  const i = vis.findIndex((d) => d.id === id);
  if (i < 0) return null;
  const box = el.getBoundingClientRect();
  return e.clientY < box.top + box.height / 2 ? i : i + 1;
}

document.addEventListener("dragstart", (e) => {
  const el = e.target.closest && e.target.closest(".deck[data-id]");
  if (!el || S.ws || S.busy) return;
  S.drag = { id: Number(el.getAttribute("data-id")), parent: Number(el.getAttribute("data-parent")) };
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", el.getAttribute("data-deck"));
});

document.addEventListener("dragover", (e) => {
  if (!S.drag) return;
  const line = dropLineAt(e);
  const place = line === null ? null : dropPlace(line);
  clearDropLine();
  if (!place) return; // refused: no preventDefault, the browser shows no drop
  e.preventDefault();
  e.dataTransfer.dropEffect = "move";
  const sel = place.before !== undefined
    ? '.deck[data-id="' + place.before + '"]'
    : '.deck[data-id="' + place.afterRow + '"]';
  const target = document.querySelector(sel);
  if (target) target.classList.add(place.before !== undefined ? "drop-before" : "drop-after");
});

document.addEventListener("drop", (e) => {
  if (!S.drag) return;
  e.preventDefault();
  const line = dropLineAt(e);
  const place = line === null ? null : dropPlace(line);
  const id = S.drag.id;
  S.drag = null;
  clearDropLine();
  if (!place) return;
  const body = { deck_id: id };
  if (place.before !== undefined) body.before = place.before;
  else body.after = place.after;
  treeWrite(() => API.moveDeck(body));
});

document.addEventListener("dragend", () => {
  S.drag = null;
  clearDropLine();
});

/* ---------------- keyboard ---------------- */

document.addEventListener("keydown", (e) => {
  const active = document.activeElement;
  const tag = active && active.tagName;
  const inField = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

  if (S.ws) {
    // specs/workspace.md#keyboard
    if (e.key === "Escape") {
      e.preventDefault();
      if (inField) active.blur(); // a field first gives the focus back, a second Esc closes
      else if (S.ws.guidelines) closeGuidelines();
      else closeWorkspace(false);
      return;
    }
    if (
      e.key === "Enter" &&
      !e.shiftKey &&
      inField &&
      active.getAttribute("data-input") === "chat"
    ) {
      e.preventDefault();
      sendChat();
    }
    return;
  }

  if (inField && active.getAttribute("data-input") === "deck-search") {
    if (e.isComposing) return;
    if (e.key === "Enter") {
      e.preventDefault();
      const found = bestDeckMatch();
      active.blur();
      if (found) selectDeck(found.name);
    } else if (e.key === "Escape") {
      e.preventDefault();
      active.blur();
      S.deckQuery = "";
      draw();
    }
    return;
  }
  if (inField && active.getAttribute("data-input") === "new-deck") {
    if (e.key === "Enter") { e.preventDefault(); submitNewDeck(); }
    else if (e.key === "Escape") { e.preventDefault(); S.newDeck = null; draw(); }
    return;
  }
  if (inField) return;
  if (e.metaKey || e.ctrlKey || e.altKey) return;

  if (e.key === "j" || e.key === "ArrowDown") {
    e.preventDefault();
    moveSelection(1);
  } else if (e.key === "k" || e.key === "ArrowUp") {
    e.preventDefault();
    moveSelection(-1);
  } else if (e.key === "/") {
    e.preventDefault();
    const search = document.querySelector('[data-input="deck-search"]');
    if (search) { search.focus(); search.select(); }
  } else if (e.key === "g") {
    if (S.selNote) keepNote(S.selNote);
  } else if (e.key === "p") {
    moveSelection(1);
  } else if (e.key === "Enter") {
    if (S.selNote) {
      e.preventDefault();
      openWorkspace(S.selNote);
    }
  } else if (e.key === " ") {
    const sel = selectedNote();
    if (sel && hasHiddenClozes(sel)) {
      e.preventDefault();
      toggleReveal(sel.note_id);
      draw();
    }
  }
});

/* ---------------- boot ---------------- */

async function boot() {
  draw();
  await loadDecks();
  draw();
  API.models()
    .then((m) => {
      S.models = m || {};
    })
    .catch(() => {
      S.models = {};
    });
  API.chatStatus()
    .then((s) => {
      S.chatStatus = s || { configured: false };
      draw();
    })
    .catch(() => {
      S.chatStatus = { configured: false };
      draw();
    });
  refreshUndoStatus().then(draw);
  refreshSyncStatus();
}

boot();
