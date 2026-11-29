# Overview

> Map of the system for the maintainer. The README covers usage; each spec covers one concept end-to-end. **Specs are the source of truth: edit the spec first, then the code.**

## What the app does

A personal, local web app to **empty the queue of flagged Anki cards efficiently**, deck by deck. For each deck the user sees the flagged [notes](./notes.md), the deck's [sources](./sources.md) (Obsidian notes, PDFs, web pages) side by side, and, once a note is opened in the [workspace](./workspace.md), a [conversation with Claude](./chat.md) that reads the deck's notes and sources on demand and proposes edits, splits and creations that land on the workspace as versions and cards. Everything is written into Anki's collection by the app itself, in one validation per workspace.

The user flags a card during an Anki review when something is wrong with it (too vague, wrong deck, should be split, needs a sibling card…). The reason is often typed into the note's `Back Extra` field ([notes.md § Reason](./notes.md#reason-back-extra)). This app is where those flags get resolved.

## Specs

| File | Concept |
|---|---|
| [notes.md](./notes.md) | Note, card, note type, field, reason, field syntax |
| [review.md](./review.md) | The three-column page: deck tree (app deck order, labels), queue, decisions, rendering, keyboard |
| [priority.md](./priority.md) | Priority queue: urgency criteria, study-deck budget filtering, deck tree row |
| [sources.md](./sources.md) | Corpus, source, anchors, extracted text, vault writes, Source tab |
| [workspace.md](./workspace.md) | The overlay: cards, versions, split, flag toggle, validation, undo |
| [chat.md](./chat.md) | The conversation: system prompt, guidelines, read tools, proposal tools, source proposals |
| [theme.md](./theme.md) | Visual identity: terminal look, Omarchy palettes, two-layer colour architecture, picker, logo |
| [mobile.md](./mobile.md) | Phone app: batch, Anki day, precomputed outcomes, phone queue, pending actions, sync, review log, tailnet gate |
| [study.md](./study.md) | Study days: the mobile deck's reviewed and planned cards per Anki day, for other local apps |

## Architecture

```mermaid
graph LR
    UI["Browser · vanilla JS · /static"] --> API["FastAPI · port 5070"]
    API --> Client["AnkiClient (client.py)"] --> Lib["anki library"] --> Col["collection.anki2 · Anki desktop closed"]
    Lib -- sync after a write --> AW["AnkiWeb"]
    API --> Sources["SourceStore (sources.py) · sources.json"]
    Sources -- read / create / replace --> Vault["~/Documents/Vault/*.md"]
    Sources --> PDF["PDF files · Docling / pypdf"]
    Sources -- fetch --> Web["Web pages · httpx"]
    API --> Chat["chat/ · Anthropic API"]
    Phone["iPhone · /m (offline)"] -- tailscale serve · HTTPS --> Gate["phone app · port 5071 · tailnet gate"]
    Gate --> Client
```

**Where things are stored.** Anki is the store for notes, and for the [app deck order and the labels](./review.md#where-the-app-stores-it), kept in the collection's config; `sources.json` is the store for corpora and anchors; `guidelines.md` is the store for the chat's [guidelines](./chat.md#guidelines); `review_log.jsonl` and `mobile_actions.jsonl` hold the phone's [review log](./mobile.md#review-log) and the action ids already synced; the workspace and its conversation live in browser memory and are dropped when the workspace closes. No database.

**Who writes to Anki.** Four paths only: « Keep » in the queue clears a flag ([review.md § Decisions](./review.md#decisions)); turning a group into a label moves the group's own cards to a `misc` sub-deck ([review.md § Labels](./review.md#labels)); the workspace's « Apply » writes all its changes or none, with snapshot and rollback ([workspace.md § Validation](./workspace.md#validation)); a phone [sync](./mobile.md#sync) replays answers, sets or clears the orange flag, suspends, and re-dates replayed cards. The server keeps one snapshot for « Undo last validation ».

**How the app reaches Anki.** See [Anki](#anki) below.

**Who writes to the vault.** Two operations only, both behind a user click: create a file, replace a passage ([sources.md § Writing to the vault](./sources.md#writing-to-the-vault)).

**Single user, two instances.** See [Instances](#instances) below. No login. One process listens on two ports, both bound to `127.0.0.1`: the main app on `5070`, the phone app alone on the [phone port](./mobile.md#tailnet-gate) `5071`. Only the phone port is exposed on the tailnet, through `tailscale serve`, and its tailnet gate refuses every request that does not carry the owner's Tailscale login.

## Instances

An **instance** is one running copy of the app. The app runs as two instances of the same code, told apart by their settings only:

| | Holding instance | Editing instance |
|---|---|---|
| Machine | a server that is always on | the Mac that holds the vault |
| Collection | the only collection file | none: env `ANKI_REMOTE` is the holding instance's URL |
| What is done there | the [phone app](./mobile.md), [study days](./study.md), the AnkiWeb sync | the flagged queue, the workspace, the chat, the sources, the vault writes |
| `sources.json`, `guidelines.md`, the vault | absent | present |
| `review_log.jsonl`, `mobile_actions.jsonl` | present | absent |

There is one collection, so nothing is synced between the two instances: an answer replayed by the holding instance and a note edited on the editing instance are writes to the same file.

A **remote call** is one operation of `AnkiClient` that the editing instance has the holding instance run: `POST /api/anki/call` on the holding instance's main port, with `{ "method", "args", "kwargs" }`, answered with `{ "result" }` or `{ "error": { "type", "message" } }`. On the editing instance, `AnkiClient` is a `RemoteAnkiClient` (`remote.py`): each of its operations is one remote call, so `review.py`, `workspace.py`, the chat's read tools and the deck order work unchanged. Only the **remote operations** can be called: the public methods of `AnkiClient` that read or write the collection, never `login` nor anything private. Values travel as JSON; a call names no class to build beyond the dataclasses `AnkiClient` returns.

What follows from it:

| Situation | What happens |
|---|---|
| The holding instance does not answer (the Mac is offline, the tunnel is down) | Every request of the editing instance that needs Anki fails with `502` and « The instance at … does not answer ». Sources stay readable. |
| An [action](#anki) on the editing instance | Holds nothing: the holding instance opens and closes its file for each remote call. A workspace validation is still all or nothing through its own snapshot and rollback ([workspace.md § Validation](./workspace.md#validation)), but another write, such as a phone sync, can land between two of its calls. |
| Pictures of a note | Read by a remote call from the holding instance's media folder. |
| Anki desktop on the Mac | Not involved: the Mac's own Anki profile is another file, which the app no longer reads. It gets the collection only through AnkiWeb, like any other device. |

The editing instance reaches the holding instance's main port through an SSH tunnel; that port stays bound to `127.0.0.1` on the server. An instance with `ANKI_REMOTE` unset and a collection file is a holding instance and can do everything by itself, as before.

## Anki

The **anki library** is Anki's own Python package (`anki` on PyPI), the code Anki desktop runs: it opens a collection file inside the calling process. It is a dependency pinned to Anki desktop's version (`anki==26.9.2`); the two are bumped together.

The **collection** is the file Anki desktop keeps for the profile, `collection.anki2`, with its media folder `collection.media` beside it. Env `ANKI_COLLECTION` is its path; unset, the app takes the only profile's under `~/Library/Application Support/Anki2/`. The app never creates a collection: a path with no file is an error.

**AnkiClient** (`client.py`) is the app's typed client for Anki: every read and write of the app goes through it, as anki library calls on the open collection. Its operations are named after what they do (`cards_info`, `update_note`, `set_flag`, `answer_card`…); the routes, `review.py`, `workspace.py` and `mobile.py` call nothing else. A media file is read straight from the media folder, without opening the collection.

The **collection lock** is Anki's exclusive hold on a collection file while one process has it open: no other process can open it until it is closed. Anki desktop holds it from the moment the profile is loaded until it is closed, so the app and Anki desktop **take turns** on the file.

The **holding policy** is when the app opens the file and closes it again: it opens it for one **action** — one HTTP request, one CLI command, one chat [read tool](./chat.md#read-tools) call — and closes it when the action is done. Opening takes a few milliseconds. An action that wrote keeps the file open for one more step, its [AnkiWeb sync](#ankiweb-sync), run in the background after the app has replied, and closes it when that sync ends. Another action arriving meanwhile waits for the file, then runs. So:

| Situation | What happens |
|---|---|
| Anki desktop open, the app acts (a click, a phone sync) | The action fails and writes nothing: `503` with `Close Anki desktop first`. Closing Anki desktop and retrying works. |
| The app running, Anki desktop opened | It opens normally, unless an app action or the AnkiWeb sync after it is running at that instant: then Anki desktop says the collection is already open, and a retry works. |
| A phone sync while Anki desktop is open | Fails like any action; the phone keeps its pending actions for the next sync. |

### AnkiWeb sync

The app and Anki desktop sync with AnkiWeb as **one device**: they share one file, and the sync state (which changes are uploaded, when the last sync ran) lives in that file. Anki marks each change it writes as not yet uploaded, and whoever syncs the file next sends the marked changes and clears the marks, so the two never conflict with each other.

The **AnkiWeb sync** is the sync the app itself runs after an action that wrote (a validation, a flag, a phone sync's replays), so that the other devices get the change within seconds with Anki desktop closed: one `sync_collection` on the still-open collection, then its media, in the background after the reply, then the file is closed. A failed sync (no network, AnkiWeb down) leaves the changes marked; the next sync, the app's or Anki desktop's, sends them, so nothing is lost.

The **sync delay** (env `ANKIWEB_SYNC_DELAY`, seconds, `0` by default) spaces the sync from the write: with a delay, an action that wrote closes the file at once, and one sync runs that many seconds after the last write, on the file opened again for it. Writes that follow each other closely then share one sync and do not wait for one another's. The holding instance sets it, since a workspace validation reaches it as several remote calls, each one an action that wrote; with no delay each would wait for the sync of the one before.

AnkiWeb is a copy of the collection kept outside the server, and the way Anki desktop or AnkiMobile can still read it. The app never needs anything from it.

A CLI command that wrote (`anki edit`, `flag`, `tag`) has no server process to run its sync after it: it waits up to 10 seconds for the sync, then exits. A sync that failed, or did not end within those seconds, is reported on stderr; its changes stay marked for the next sync. `--collection` changes only which file the command opens: the command keeps the AnkiWeb login from `.env` and syncs like any other.

The login is not in the file (Anki desktop keeps its own in its profile). The app logs in once with `uv run anki login`, which keeps the key AnkiWeb returns in `.env` as `ANKIWEB_HKEY` (and `ANKIWEB_ENDPOINT` when AnkiWeb names one), never the password. Without `ANKIWEB_HKEY` the app runs no AnkiWeb sync, and Anki desktop sends the app's changes at its next sync.

A **full sync** replaces one side's whole collection with the other's; Anki requires one after a schema change, such as the note-type change a validation or its undo can make. The app reads whether the file's schema changed since the last sync when it opens the file, before writing:

| What the sync answers | What the app does |
|---|---|
| no changes, normal sync | Done. |
| full upload (AnkiWeb holds nothing) | Uploads: nothing to lose. |
| full sync, schema unchanged at open and changed by the app's write | Uploads: the Mac's file wins; answers given on other devices since the last sync are lost. |
| full sync otherwise (Anki desktop changed the schema and did not sync, or another device forced it), full download | Sends nothing, and records « AnkiWeb needs a full sync: open Anki desktop to choose » as the sync's status; the app's writes stay in the file, unsent, until Anki desktop settles it. |

The **sync status** is the outcome of the app's last AnkiWeb sync, kept in memory (and a failure logged in the server's output): ok, or failed with a message — the failure's cause, or « AnkiWeb needs a full sync: open Anki desktop to choose » for the last row above. The sync runs after the reply, so its outcome cannot ride on that reply: `GET /api/anki/sync` returns the status, `{ "ok": true, "message": null }` before any sync. The main app's page asks for it at load and after each of its requests (again a few seconds after a request that can write, once its sync has had time to end), and while the last sync failed it shows a notice with its message across the top of the page, until a later sync succeeds. The phone page shows none: its own sync already reports offline.

### Undo

The workspace's « Undo last validation » stays the app's own snapshot ([workspace.md § Undo](./workspace.md#undo)): Anki's own undo list lives in the open collection and is lost at each close.

## Module map

| Path | Role | Spec |
|---|---|---|
| `src/anki_assistant/client.py` | `AnkiClient`: the collection through the anki library, holding policy | [§ Anki](#anki) |
| `src/anki_assistant/models.py` | `Card`, `Note` dataclasses | — |
| `src/anki_assistant/sources/` | `SourceStore`, corpora, anchors, text extraction, vault writes | [sources.md](./sources.md) |
| `src/anki_assistant/pdf_cache.py` | Sidecar cache, structural index, Docling extraction | [sources.md](./sources.md) |
| `src/anki_assistant/remote.py` | `RemoteAnkiClient`, remote calls and their wire values | [§ Instances](#instances) |
| `src/anki_assistant/deck_order.py` | The app's tree: app deck order, labels, number prefixes, their store in the collection's config | [review.md](./review.md#deck-tree-column-1) |
| `src/anki_assistant/review.py` | Note-level view of a deck, primitive writes, priority queue | [review.md](./review.md), [priority.md](./priority.md) |
| `src/anki_assistant/workspace.py` | Validation: plan, snapshot, ordered writes, rollback, undo | [workspace.md](./workspace.md) |
| `src/anki_assistant/chat/` | Prompt assembly, Anthropic call, tools, SSE streaming | [chat.md](./chat.md) |
| `src/anki_assistant/mobile.py` | Anki day, batch building, sync (replay, re-dating, dropped actions, review log) | [mobile.md](./mobile.md) |
| `src/anki_assistant/study.py` | Reviewed and planned cards per Anki day | [study.md](./study.md) |
| `src/anki_assistant/cli.py` | CLI over the same client (debugging tool, not specced) | — |
| `src/anki_assistant/web/main.py` | App factories (main app, phone app), static mount, router includes, port dispatch, entry point serving both ports | [mobile.md](./mobile.md#tailnet-gate) |
| `src/anki_assistant/web/routes_review.py` | `/api/decks`, `/api/notes…`, `/api/notes/priority`, `/api/anki/call` | [review.md](./review.md#api), [priority.md](./priority.md#api) |
| `src/anki_assistant/web/routes_workspace.py` | `/api/workspace/apply`, `/api/workspace/undo` | [workspace.md](./workspace.md#api) |
| `src/anki_assistant/web/routes_sources.py` | `/api/sources…`, `/api/vault/notes` | [sources.md](./sources.md#api) |
| `src/anki_assistant/web/routes_chat.py` | `/api/chat` (SSE) | [chat.md](./chat.md#api) |
| `src/anki_assistant/web/routes_mobile.py` | `/api/mobile/batch`, `/api/mobile/sync`, `/api/mobile/media/{filename}`, the page under `/m`, the phone port's shell files | [mobile.md](./mobile.md#api) |
| `src/anki_assistant/web/routes_study.py` | `/api/study/reviews` | [study.md](./study.md#api) |
| `src/anki_assistant/web/gate.py` | Tailnet gate middleware (phone app only) | [mobile.md](./mobile.md#tailnet-gate) |
| `src/anki_assistant/web/render.py` | Field display transform | [review.md](./review.md#rendering) |
| `src/anki_assistant/web/errors.py` | Error mapping; holds the collection for one request | [review.md](./review.md#api) |
| `src/anki_assistant/web/templates/index.html` | The main app's page | — |
| `src/anki_assistant/web/templates/mobile.html`, `mobile-sw.js` | The phone page and its service worker | [mobile.md](./mobile.md#phone-page) |
| `src/anki_assistant/web/static/` | Frontend: vanilla JS, no framework, no bundler; `mobile*.js`, `mobile.css` are the phone page's | [review.md](./review.md#frontend), [theme.md](./theme.md), [mobile.md](./mobile.md#phone-page) |
| `tests/` | pytest, each test on a temporary collection: an empty collection it creates in its temp folder with the anki library (`tests/anki_fixture.py`), never the user's | — |

## Conventions

English UI copy, code and specs.
