/* Full re-render of the three columns from S. Same approach as the prototype: one draw()
   rebuilding #app; the workspace overlay (workspace.js) is appended when S.ws is set, and a
   narrower refreshChatLog() is used while a reply streams in. */

"use strict";


function draw() {
  const root = document.getElementById("app");
  if (!root) return;
  const scroll = captureScroll(root);
  const search = document.activeElement;
  const caret = search && search.getAttribute("data-input") === "deck-search" ? search.selectionStart : null;
  root.classList.toggle("has-notice", !!S.syncNotice);
  root.innerHTML =
    syncNotice() +
    '<div class="app">' + deckColumn() + queueColumn() + rightColumn() + "</div>" +
    themePicker() + wsOverlay();
  restoreScroll(root, scroll);
  if (caret !== null && !S.refocus) {
    const el = root.querySelector('[data-input="deck-search"]');
    if (el) {
      el.focus();
      el.setSelectionRange(caret, caret);
    }
  }
  if (S.refocus) {
    const el = root.querySelector('[data-focus="' + S.refocus + '"]');
    S.refocus = null;
    if (el) {
      el.focus();
      if (el.setSelectionRange && typeof el.value === "string") {
        el.setSelectionRange(el.value.length, el.value.length);
      }
    }
  }
  const log = root.querySelector("#chat-log");
  if (log) log.scrollTop = log.scrollHeight;
  typesetMath();
}

/* The last collection sync failed: a notice across the top until a sync succeeds. */
/* What this instance's file holds and the two directions of a full-sync choice. */
function fullSyncChoice() {
  const f = S.syncFull;
  if (!f) return "";
  const last = f.last_review ? new Date(f.last_review).toLocaleString() : "none";
  return (
    '<button data-act="full-sync" data-direction="upload">Send this collection</button>' +
    '<button data-act="full-sync" data-direction="download">Take the sync server\'s</button>' +
    " this collection: " + f.notes + " notes, " + f.cards + " cards, last review " + esc(last) +
    ", " + f.unsent + " changes not sent"
  );
}

function syncNotice() {
  if (!S.syncNotice) return "";
  return '<div class="sync-notice" role="status">' + esc(S.syncNotice) + fullSyncChoice() + "</div>";
}

function captureScroll(root) {
  const out = {};
  root.querySelectorAll("[data-scroll]").forEach((el) => {
    out[el.getAttribute("data-scroll")] = el.scrollTop;
  });
  return out;
}

function restoreScroll(root, scroll) {
  root.querySelectorAll("[data-scroll]").forEach((el) => {
    const key = el.getAttribute("data-scroll");
    if (scroll[key]) el.scrollTop = scroll[key];
  });
}

/* ---------------- column 1 — decks ---------------- */

function deckColumn() {
  return (
    '<div class="col" data-scroll="decks">' +
    '<div class="col-head">' +
    '<img class="logo" src="/static/star.svg" alt="" width="20" height="20">' +
    "<h2>Decks</h2><span class=\"grow\"></span>" +
    '<button class="ghost" data-act="alldecks">' +
    (S.showAllDecks ? "flagged only" : "all") +
    "</button>" +
    "</div>" +
    '<input class="deck-search" type="search" data-input="deck-search" placeholder="search a deck ( / )" ' +
    'aria-label="Search a deck" autocomplete="off" value="' + esc(S.deckQuery) + '">' +
    priorityRow() +
    '<button class="add-deck" data-act="new-deck">+ Add a deck</button>' +
    newDeckInput() +
    '<div id="deck-rows">' + deckRows() + "</div>" +
    "</div>"
  );
}

function deckRows() {
  const decks = visibleDecks();
  if (decks.length) return decks.map(deckRow).join("");
  return '<div class="empty">' + (S.deckQuery.trim() ? "No deck has that name" : "No flagged decks 🎉") + "</div>";
}

/* Only the rows are redrawn while typing: the field, and an accent being composed, stay. */
function refreshDeckRows() {
  const rows = document.getElementById("deck-rows");
  if (rows) rows.innerHTML = deckRows();
}

function priorityRow() {
  if (!S.priorityCount) return "";
  return (
    '<div class="deck priority' +
    (S.deck === PRIORITY_DECK ? " sel" : "") +
    '" data-act="priority">' +
    '<span class="name">Priority</span>' +
    '<span class="badge">' + S.priorityCount + "</span>" +
    "</div>"
  );
}

/* specs/review.md#theme — every Omarchy palette, grouped by mode. The selection
   repaints on change, so the list doubles as a way to try them on. */
function themePicker() {
  const cur = currentTheme();
  const group = (mode, label) =>
    '<optgroup label="' +
    label +
    '">' +
    THEMES.filter((t) => t.mode === mode)
      .map(
        (t) =>
          '<option value="' +
          t.slug +
          '"' +
          (t.slug === cur ? " selected" : "") +
          ">" +
          esc(t.label) +
          "</option>",
      )
      .join("") +
    "</optgroup>";
  return (
    '<select class="chip theme" data-input="theme" title="Theme" aria-label="Theme">' +
    group("dark", "dark") +
    group("light", "light") +
    "</select>"
  );
}

function newDeckInput() {
  if (!S.newDeck) return "";
  var opts = (S.decks || []).map(function (d) {
    return '<option value="' + esc(d.name) + '">';
  }).join("");
  return (
    '<div class="new-deck-form">' +
    '<input data-input="new-deck" data-focus="new-deck" list="deck-parents" ' +
    'placeholder="Parent::Nouveau paquet" value="' + esc(S.newDeck.value || "") + '">' +
    '<datalist id="deck-parents">' + opts + '</datalist>' +
    (S.newDeck.error
      ? '<div class="new-deck-error">' + esc(S.newDeck.error) + '</div>'
      : '') +
    '</div>'
  );
}

/* A row of the app's tree (specs/review.md#deck-tree-column-1): leaf name with its number
   prefix hidden, its label's color bar and name, draggable among its tree parent's decks. */
function deckRow(d) {
  const own = d.flagged_own || 0;
  const total = d.flagged_total || 0;
  const kinds = (d.source_kinds || [])
    .map((k) => '<span class="kind ' + esc(k) + '" title="' + esc(k) + '">' + esc(k.charAt(0)) + "</span>")
    .join("");
  const label = d.label;
  const color = label ? "var(--om-" + esc(label.color) + ")" : "";
  const chip =
    label && label.how !== "covered"
      ? '<span class="deck-label" style="color:' + color + '">' + esc(label.name) + "</span>"
      : "";
  return (
    '<div class="deck' +
    (d.name === S.deck ? " sel" : "") +
    (total ? "" : " dim") +
    (label ? " labeled" : "") +
    '" data-act="deck" draggable="true" data-deck="' +
    esc(d.name) +
    '" data-id="' + d.id + '" data-parent="' + d.parent_id +
    '" title="' +
    esc(d.name) +
    '" style="padding-left:' +
    (12 + (d.depth || 0) * 14) +
    "px" + (label ? ";--label:" + color : "") + '">' +
    '<span class="name">' +
    esc(d.leaf || d.name) +
    "</span>" +
    chip +
    kinds +
    (own ? '<span class="badge">' + own + "</span>" : "") +
    (total > own ? '<span class="badge sub">' + total + "</span>" : "") +
    "</div>"
  );
}

/* ---------------- column 2 — queue ---------------- */

function queueColumn() {
  const isPriority = S.deck === PRIORITY_DECK;
  const title = isPriority ? "Priority" : (S.deck ? esc(deckLeaf(S.deck)) : "Queue");
  const head =
    '<div class="col-head"><h2>' + title + "</h2>" +
    (S.notes
      ? '<span class="grow"></span><span class="muted small">' +
        (S.notes.flagged || 0) +
        " flagged / " +
        (S.notes.total || 0) +
        '</span>' +
        (isPriority ? "" :
          '<button class="ghost" data-act="onlyflagged">' +
          (S.onlyFlagged ? "show all" : "flagged only") +
          "</button>")
      : "") +
    (S.undoAvailable
      ? '<button class="ghost small" data-act="undo" title="undo the last validation"' +
        (S.busy ? " disabled" : "") +
        ">Undo last validation</button>"
      : "") +
    "</div>";

  let body;
  if (!S.deck) body = '<div class="empty">← pick a deck</div>';
  else if (!S.notes) body = '<div class="empty">loading…</div>';
  else {
    const vis = visibleNotes();
    body = vis.length
      ? vis.map(noteCard).join("")
      : '<div class="empty">' +
        (isPriority ? "No priority cards 🎉" : 'Nothing to review here 🎉' +
        '<br><button class="primary" data-act="open-ws" style="margin-top:12px">Open workspace</button>') +
        "</div>";
  }
  return (
    '<div class="col" data-scroll="queue">' + head + errorBanner() + body + "</div>"
  );
}

function errorBanner() {
  if (!S.error) return "";
  return (
    '<div class="banner"><span class="grow">' +
    esc(S.error) +
    '</span><button class="ghost" data-act="dismiss-error">×</button></div>'
  );
}

function noteCard(n) {
  const sel = n.note_id === S.selNote;
  const flagInfo = (n.flag_colors || []).join(", ");
  return (
    '<div class="note' +
    (sel ? " sel" : "") +
    (n.flagged ? "" : " unflagged") +
    '" data-act="note" data-note="' +
    n.note_id +
    '">' +
    '<div class="note-top">' +
    (n.flagged
      ? '<span class="badge" title="' + esc(flagInfo) + '">⚑' + flaggedLabels(n) + "</span>"
      : '<span class="badge zero">·</span>') +
    '<span class="tag">' +
    short(n.note_id) +
    " · " +
    esc(n.model) +
    " · " +
    nCards(n) +
    " card(s)" +
    ((n.tags || []).length ? " · " + esc((n.tags || []).join(" ")) : "") +
    (S.deck === PRIORITY_DECK && n.deck ? " · " + esc(n.deck) : "") +
    "</span><span class=\"grow\"></span>" +
    (n.flagged
      ? '<button class="ghost" data-act="keep" data-note="' +
        n.note_id +
        '" title="unflag without changes (g)"' +
        (S.busy ? " disabled" : "") +
        ">keep</button>"
      : "") +
    "</div>" +
    fieldsHtml(n) +
    reasonHtml(n) +
    revealHtml(n) +
    '<div class="open-hint muted small">click or Enter: open workspace</div>' +
    "</div>"
  );
}

/* « c2 » per flagged card, appended to the flag badge. Empty for non-cloze models with one card. */
function flaggedLabels(n) {
  const ns = flaggedClozes(n);
  if (!ns.length || (ns.length === 1 && nCards(n) <= 1)) return "";
  return " " + ns.map((k) => "c" + k).join(" ");
}

/* Question state toggle (specs/review.md#question-state). */
function revealHtml(n) {
  if (!hasHiddenClozes(n)) return "";
  const hidden = isHidden(n);
  return (
    '<div class="reveal"><button class="ghost" data-act="reveal" data-note="' +
    n.note_id +
    '" title="Espace">' +
    (hidden ? "Reveal answer" : "Hide again") +
    "</button>" +
    (hidden
      ? '<span class="muted small">the note as seen when flagged</span>'
      : "") +
    "</div>"
  );
}

/* The reason, below the fields — the only place « Back Extra » is shown in the queue. */
function reasonHtml(n) {
  const messages = n.flag_messages || [];
  if (!n.flagged || (!n.reason && !messages.length)) return "";
  return (
    '<div class="reason"><span class="reason-label">flag reason</span>' +
    nl2br(n.reason) +
    flagMessagesHtml(messages, nCards(n) > 1) +
    "</div>"
  );
}

function fieldsHtml(n) {
  const html = n.fields_html || {};
  const names = Object.keys(html);
  const hidden = isHidden(n);
  const ns = hidden ? flaggedClozes(n) : [];
  return names
    .map((name) => {
      if (name === REASON_FIELD) return "";
      const v = hidden ? hideClozes(html[name], ns) : html[name];
      if (!v) return "";
      return (
        '<div class="field-name">' + esc(name) + '</div><div class="field-val">' + v + "</div>"
      );
    })
    .join("");
}

/* ---------------- column 3 — Source ---------------- */

function rightColumn() {
  const head = '<div class="col-head"><h2>Source</h2></div>';
  return '<div class="col">' + head + sourcePane() + "</div>";
}

/* ---------- Source tab ---------- */

function sourcePane() {
  if (!S.deck) return '<div class="pane"><div class="empty">Pick a deck</div></div>';
  const passages = passageRows(selectedNote());
  if (S.deck === PRIORITY_DECK)
    return '<div class="pane">' + passages + '<div class="empty">Sources shown per deck</div></div>';
  if (S.corpusLoading && !S.corpus)
    return '<div class="pane"><div class="empty">loading…</div></div>';
  const c = S.corpus;
  const sources = (c && c.sources) || [];
  let body = passages;
  if (c && c.inherited_from) {
    body +=
      '<div class="banner info">Corpus inherited from <b>' +
      esc(c.inherited_from) +
      "</b></div>";
  }
  body += sources.length
    ? sources.map(sourceRow).join("")
    : '<div class="empty">No sources for this deck.</div>';
  body += S.srcForm ? sourceForm() : '<button data-act="add-src">+ add a source</button>';
  return '<div class="pane" data-scroll="source">' + body + "</div>";
}

/* The highlights the selected note was made from, above the deck's sources. */
function passageRows(n) {
  const ids = passageIds(n);
  loadPassages(ids);
  return ids
    .map((id) => {
      const p = S.passages[id];
      if (p === "loading") return "";
      if (!p) return '<div class="passage"><div class="warn">⚠ highlight ' + esc(id) + " not read: is the cockpit running?</div></div>";
      return (
        '<div class="passage"><div class="source-head"><span class="kind obsidian">passage</span> <b>' +
        esc(p.book) +
        '</b> <span class="muted small">· ' +
        esc(p.chapter) +
        '</span><span class="grow"></span><button class="ghost small" data-act="open-local" data-target="' +
        esc(p.target) +
        '">open ↗</button></div><blockquote>' +
        esc(p.text) +
        "</blockquote>" +
        (p.remark ? '<div class="muted small">' + esc(p.remark) + "</div>" : "") +
        "</div>"
      );
    })
    .join("");
}

function sourceRow(s, i) {
  const meta = [];
  if (s.pages) meta.push("pages " + esc(s.pages));
  if (s.note) meta.push(esc(s.note));
  if (s.n_pages) meta.push(s.n_pages + " p.");
  const inherited = s.on_deck && S.deck && s.on_deck !== S.deck;
  return (
    '<div class="source">' +
    '<div class="source-head">' +
    '<span class="kind ' +
    esc(s.kind) +
    '">' +
    esc(s.kind) +
    "</span> <b>" +
    esc(s.target) +
    "</b>" +
    (meta.length ? ' <span class="muted small">· ' + meta.join(" · ") + "</span>" : "") +
    '<span class="grow"></span>' +
    (s.local
      ? '<button class="ghost small" data-act="open-local" data-target="' + esc(s.target) + '">open ↗</button> '
      : s.kind === "pdf" && s.exists
      ? '<button class="ghost small" data-act="open-pdf" data-id="' +
        esc(s.id) +
        '">open ↗</button> '
      : s.uri
        ? '<a href="' +
          esc(s.uri) +
          '" class="small"' +
          (s.kind === "web" ? ' target="_blank" rel="noopener"' : "") +
          ">open ↗</a> "
        : "") +
    (inherited ? "" :
      '<button class="ghost small" data-act="remove-src" data-i="' +
      i +
      '">remove</button>') +
    "</div>" +
    (inherited ? '<div class="muted small">inherited from ' + esc(s.on_deck) + "</div>" : "") +
    (s.exists === false ? '<div class="warn">⚠ file not found</div>' : "") +
    (s.warning ? '<div class="warn">⚠ ' + esc(s.warning) + "</div>" : "") +
    "</div>"
  );
}

function sourceForm() {
  const f = S.srcForm || {};
  const kind = SOURCE_KINDS.indexOf(f.kind) >= 0 ? f.kind : "obsidian";
  const options = SOURCE_KINDS.map(
    (k) => '<option value="' + k + '"' + (k === kind ? " selected" : "") + ">" + k + "</option>",
  ).join("");
  return (
    '<div class="src-form">' +
    "<b>New source</b>" +
    (S.srcForm.error ? '<div class="banner">' + esc(S.srcForm.error) + "</div>" : "") +
    "<label>target (vault note, PDF path or URL)</label>" +
    '<input data-input="src-target" data-focus="src-target" list="' +
    (kind === "pdf" ? "vault-pdfs" : "vault-notes") +
    '" value="' +
    esc(f.target || "") +
    '" placeholder="My vault note · ~/doc.pdf · https://…">' +
    '<datalist id="vault-notes"></datalist>' +
    '<datalist id="vault-pdfs"></datalist>' +
    "<label>type</label>" +
    '<select data-input="src-kind">' +
    options +
    "</select>" +
    (kind === "pdf"
      ? "<label>pages (e.g. 12-19)</label>" +
        '<input data-input="src-pages" value="' +
        esc(f.pages || "") +
        '">'
      : "") +
    "<label>note</label>" +
    '<input data-input="src-note" value="' +
    esc(f.note || "") +
    '">' +
    '<div class="row" style="margin-top:10px;justify-content:flex-end">' +
    '<button data-act="src-cancel">Cancel</button>' +
    '<button class="primary" data-act="src-save"' +
    (f.saving ? " disabled" : "") +
    ">Save</button>" +
    "</div></div>"
  );
}
