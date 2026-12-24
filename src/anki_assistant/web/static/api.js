/* Thin wrappers over the HTTP API. Every call rejects with an Error carrying the
   server's `detail` (502 Anki refused / 503 collection held by Anki desktop / 404 unknown note). */

"use strict";

async function jfetch(url, opts) {
  if (url !== SYNC_STATUS_URL && url.indexOf(COCKPIT) !== 0) afterRequest(opts && opts.method);
  let res;
  try {
    res = await fetch(url, opts);
  } catch (e) {
    throw new Error("Server unreachable (" + (e && e.message ? e.message : "network") + ")");
  }
  if (res.status === 204) return null;
  const ct = res.headers.get("content-type") || "";
  let data = null;
  try {
    data = ct.indexOf("application/json") >= 0 ? await res.json() : await res.text();
  } catch (e) {
    data = null;
  }
  if (!res.ok) {
    let detail = data && typeof data === "object" ? data.detail : data;
    if (detail && typeof detail === "object") detail = JSON.stringify(detail);
    if (!detail || typeof detail !== "string") detail = res.status + " " + res.statusText;
    const err = new Error(String(detail).slice(0, 500));
    err.status = res.status;
    throw err;
  }
  return data;
}

function jsonBody(method, body) {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

const q = encodeURIComponent;

/* ---------- sync status (specs/00-overview.md#collection-sync) ----------
   The app's collection sync runs after a write has replied, so its outcome is asked for
   separately: after each request (coalesced), and again a few seconds after one that can
   write, once its sync has had time to end. A failed sync shows as a notice at the top. */

const SYNC_STATUS_URL = "/api/anki/sync";
const SYNC_SETTLE_MS = 5000;
let syncPollTimer = null;

function afterRequest(method) {
  pollSyncStatus(300);
  if (method && method !== "GET") setTimeout(() => pollSyncStatus(0), SYNC_SETTLE_MS);
}

function pollSyncStatus(delay) {
  clearTimeout(syncPollTimer);
  syncPollTimer = setTimeout(refreshSyncStatus, delay);
}

async function refreshSyncStatus() {
  let status;
  try {
    status = await jfetch(SYNC_STATUS_URL);
  } catch (e) {
    return; // the server is down: the request that failed already says so
  }
  applySyncStatus(status);
}

function applySyncStatus(status) {
  const notice = status && !status.ok ? status.message || "collection sync failed" : null;
  const full = (notice && status.full_sync) || null;
  if (notice === S.syncNotice && JSON.stringify(full) === JSON.stringify(S.syncFull)) return;
  S.syncNotice = notice;
  S.syncFull = full;
  draw();
}

/* A full-sync choice (specs/00-overview.md#collection-sync): asked twice, since one side's
   whole collection is replaced. After a download every note on the page is stale. */
async function chooseFullSync(direction) {
  const question = direction === "upload"
    ? "Send this collection? It replaces the sync server's copy, and the other instance's at its next full sync."
    : "Take the sync server's collection? It replaces this one; changes not sent yet are lost.";
  if (!window.confirm(question)) return;
  let status;
  try {
    status = await jfetch("/api/anki/sync/full", jsonBody("POST", { direction }));
  } catch (e) {
    window.alert("Full sync failed: " + (e && e.message ? e.message : e));
    return;
  }
  if (status.ok && direction === "download") {
    window.location.reload();
    return;
  }
  applySyncStatus(status);
}

const API = {
  // review
  decks: () => jfetch("/api/decks"),
  createDeck: (name) => jfetch("/api/decks", jsonBody("POST", { name })),
  deleteDeck: (name) => jfetch("/api/decks?name=" + q(name), { method: "DELETE" }),
  renameDeck: (deckId, name) => jfetch("/api/decks/rename", jsonBody("POST", { deck_id: deckId, name })),
  // the app's tree (specs/review.md#deck-tree-column-1)
  moveDeck: (body) => jfetch("/api/decks/move", jsonBody("POST", body)),
  setDeckLabel: (body) => jfetch("/api/decks/label", jsonBody("PUT", body)),
  groupLabelEffects: (deckId) => jfetch("/api/decks/group-label?deck_id=" + deckId),
  groupLabel: (deckId) => jfetch("/api/decks/group-label", jsonBody("POST", { deck_id: deckId })),
  notes: (deck) => jfetch("/api/notes?deck=" + q(deck)),
  priorityNotes: () => jfetch("/api/notes/priority"),
  note: (id) => jfetch("/api/notes/" + id),
  models: () => jfetch("/api/models"),
  keep: (id) => jfetch("/api/notes/" + id + "/keep", { method: "POST" }),
  patch: (id, body) => jfetch("/api/notes/" + id, jsonBody("PATCH", body)),
  split: (id, body) => jfetch("/api/notes/" + id + "/split", jsonBody("POST", body)),
  create: (body) => jfetch("/api/notes", jsonBody("POST", body)),
  move: (id, deck) => jfetch("/api/notes/" + id + "/move", jsonBody("POST", { deck })),
  remove: (id) => jfetch("/api/notes/" + id, { method: "DELETE" }),
  lookup: (noteIds) => jfetch("/api/notes/lookup", jsonBody("POST", { note_ids: noteIds })),

  // workspace (specs/workspace.md#api)
  wsApply: (plan) => jfetch("/api/workspace/apply", jsonBody("POST", plan)),
  wsUndo: () => jfetch("/api/workspace/undo", { method: "POST" }),
  undoStatus: () => jfetch("/api/workspace/undo"),

  // sources — the deck goes in the query string, deck names contain "::"
  corpus: (deck) => jfetch("/api/sources/corpus?deck=" + q(deck)),
  putSources: (deck, entries) => jfetch("/api/sources?deck=" + q(deck), jsonBody("PUT", entries)),
  addSource: (deck, entry) => jfetch("/api/sources?deck=" + q(deck), jsonBody("POST", entry)),
  vaultNotes: (query) => jfetch("/api/vault/notes?q=" + q(query)),
  vaultPdfs: (query) => jfetch("/api/vault/pdfs?q=" + q(query)),

  // the vault, asked to the cockpit on this Mac (specs/sources.md#the-vault-from-the-page)
  vaultFiles: (targets) => jfetch(COCKPIT + "/api/shared-vault/files", jsonBody("POST", { targets })),
  vaultTexts: (targets) => jfetch(COCKPIT + "/api/shared-vault/texts", jsonBody("POST", { targets })),
  vaultOpen: (target) => jfetch(COCKPIT + "/api/shared-vault/open", jsonBody("POST", { target })),
  passages: (ids) => jfetch(COCKPIT + "/api/shared-vault/passages?" + ids.map((i) => "id=" + q(i)).join("&")),

  anchors: (noteId) => jfetch("/api/sources/anchors?note_id=" + noteId),
  createSourceNote: (body) => jfetch("/api/sources/notes", jsonBody("POST", body)),
  openSourceFile: (deck, id) =>
    jfetch("/api/sources/" + q(id) + "/open?deck=" + q(deck), { method: "POST" }),
  patchSourceText: (deck, id, body) =>
    jfetch("/api/sources/" + q(id) + "/text?deck=" + q(deck), jsonBody("PATCH", body)),

  // chat
  chatStatus: () => jfetch("/api/chat/status"),
  getGuidelines: () => jfetch("/api/guidelines"),
  putGuidelines: (text) => jfetch("/api/guidelines", jsonBody("PUT", { text })),
  editGuidelines: (body) => jfetch("/api/guidelines/edit", jsonBody("POST", body)),
};

/* POST /api/chat and parse the SSE response off the ReadableStream.
   EventSource cannot POST, so the framing is parsed by hand.
   `onEvent(name, data)` is called for each `event:`/`data:` pair. */
async function streamChat(body, onEvent) {
  let res;
  try {
    res = await fetch("/api/chat", jsonBody("POST", body));
  } catch (e) {
    throw new Error("Server unreachable (" + (e && e.message ? e.message : "network") + ")");
  }
  if (!res.ok) {
    let detail = "";
    try {
      const j = await res.json();
      detail = (j && j.detail) || "";
    } catch (e) {
      detail = "";
    }
    const err = new Error(detail || res.status + " " + res.statusText);
    err.status = res.status;
    throw err;
  }
  if (!res.body) throw new Error("Response has no stream");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const step = await reader.read();
    if (step.done) break;
    buf += decoder.decode(step.value, { stream: true });
    buf = buf.replace(/\r\n/g, "\n");
    let cut;
    while ((cut = buf.indexOf("\n\n")) >= 0) {
      const raw = buf.slice(0, cut);
      buf = buf.slice(cut + 2);
      const parsed = parseSseChunk(raw);
      if (parsed) onEvent(parsed.event, parsed.data);
    }
  }
  const tail = parseSseChunk(buf);
  if (tail) onEvent(tail.event, tail.data);
}

function parseSseChunk(raw) {
  const lines = String(raw || "").split("\n");
  let event = "message";
  const dataLines = [];
  for (const line of lines) {
    if (!line || line.charAt(0) === ":") continue;
    if (line.indexOf("event:") === 0) event = line.slice(6).trim();
    else if (line.indexOf("data:") === 0) dataLines.push(line.slice(5).replace(/^ /, ""));
  }
  if (!dataLines.length) return null;
  let data = null;
  try {
    data = JSON.parse(dataLines.join("\n"));
  } catch (e) {
    data = { raw: dataLines.join("\n") };
  }
  return { event, data };
}
