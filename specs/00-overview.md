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
| [connector.md](./connector.md) | Claude connector: the tools any Claude conversation can call, sign-in, connector port, public address |
| [theme.md](./theme.md) | Visual identity: terminal look, Omarchy palettes, two-layer colour architecture, picker, logo |
| [mobile.md](./mobile.md) | Phone app: batch, Anki day, precomputed outcomes, phone queue, pending actions, sync, review log, tailnet gate |
| [study.md](./study.md) | Study days: the mobile deck's reviewed and planned cards per Anki day, for other local apps |

## Architecture

```mermaid
graph LR
    UI["Browser · vanilla JS · /static"] --> API["FastAPI · port 5070"]
    API --> Client["AnkiClient (client.py)"] --> Lib["anki library"] --> Col["collection.anki2 · Anki desktop closed"]
    Lib -- collection sync --> AW["sync server"]
    API --> Sources["SourceStore (sources.py) · sources.json"]
    Sources -- read / create / replace --> Vault["~/Documents/Vault/*.md"]
    Sources --> PDF["PDF files · Docling / pypdf"]
    Sources -- fetch --> Web["Web pages · httpx"]
    API --> Chat["chat/ · Anthropic API"]
    Phone["iPhone · /m (offline)"] -- tailscale serve · HTTPS --> Gate["phone app · port 5071 · tailnet gate"]
    Gate --> Client
    Claude["Any Claude conversation"] -- Tailscale Funnel · HTTPS --> Connector["connector app · port 5072 · sign-in"]
    Connector --> Client
```

**Where things are stored.** Anki is the store for notes, and for the [app deck order and the labels](./review.md#where-the-app-stores-it) and the [flag messages](./notes.md#flag-message), kept in the collection's config; `sources.json` is the store for corpora and anchors; `guidelines.md` is the store for the chat's [guidelines](./chat.md#guidelines); `review_log.jsonl` and `mobile_actions.jsonl` hold the phone's [review log](./mobile.md#review-log) and the action ids already synced; the workspace and its conversation live in browser memory and are dropped when the workspace closes. No database.

**Who writes to Anki.** Six paths only: « Keep » in the queue clears a flag ([review.md § Decisions](./review.md#decisions)); the deck tree creates, renames and deletes decks ([review.md § Creating a deck](./review.md#creating-a-deck), [§ Renaming a deck](./review.md#renaming-a-deck)); turning a group into a label moves the group's own cards to a `misc` sub-deck ([review.md § Labels](./review.md#labels)); the workspace's « Apply » writes all its changes or none, with snapshot and rollback ([workspace.md § Validation](./workspace.md#validation)); a phone [sync](./mobile.md#sync) replays answers, sets or clears the orange flag and records flag messages, suspends, and re-dates replayed cards; the [Claude connector](./connector.md#tools) adds and edits notes. The server keeps one snapshot for « Undo last validation ».

**How the app reaches Anki.** See [Anki](#anki) below.

**Who writes to the vault.** Two operations only, both behind a user click: create a file, replace a passage ([sources.md § Writing to the vault](./sources.md#writing-to-the-vault)).

**Single user, two instances.** See [Instances](#instances) below. No login. One process listens on two ports, or three with the [Claude connector](./connector.md), all bound to `127.0.0.1`: the main app on `5070`, the phone app alone on the [phone port](./mobile.md#tailnet-gate) `5071`. Only the phone port is exposed on the tailnet, through `tailscale serve`, and its tailnet gate refuses every request that does not carry the owner's Tailscale login. The connector port is the only one meant for the internet, and asks for its own sign-in.

## Instances

An **instance** is one running copy of the app with its own collection file. The app runs as two instances of the same code, told apart by their settings only:

| | Reviews instance | Editing instance |
|---|---|---|
| Machine | a server that is always on | the Mac that holds the vault |
| What is done there | the [phone app](./mobile.md), [study days](./study.md), the [Claude connector](./connector.md): every answer is replayed into this instance's collection first | the flagged queue, the workspace, the chat, the sources, the vault writes |
| Works with no network | — | yes: it edits its own file, and its changes leave at the next [collection sync](#collection-sync) |
| `sources.json`, `guidelines.md`, the vault | absent | present |
| `review_log.jsonl`, `mobile_actions.jsonl` | present | absent |

The two instances never call each other. Each syncs its own collection file with the **sync server**: Anki's own sync server (`python -m anki.syncserver`, part of the anki library), run next to the reviews instance and reached by the editing instance through an SSH tunnel. It keeps its own copy of the collection and speaks the protocol AnkiWeb speaks; AnkiWeb itself is not used. Everything one instance must learn from the other travels through it: a card flagged on the phone reaches the editing instance, an edited note reaches the phone's next batch, the app deck order set on the editing instance reaches the batch builder.

Each instance's collection file is the app's own, not an Anki desktop profile's: Anki desktop is no part of this setup, and the [taking of turns](#anki) described below only matters to an instance pointed at a profile's file.

Nothing in the code forbids an instance the other's pages: the reviews instance still serves the main app (with no source to show), the editing instance still serves `/m`.

## Anki

The **anki library** is Anki's own Python package (`anki` on PyPI), the code Anki desktop runs: it opens a collection file inside the calling process. It is a dependency pinned to Anki desktop's version (`anki==26.9.2`); the two are bumped together.

The **collection** is the file Anki desktop keeps for the profile, `collection.anki2`, with its media folder `collection.media` beside it. Env `ANKI_COLLECTION` is its path; unset, the app takes the only profile's under `~/Library/Application Support/Anki2/`. An instance with a sync login (`ANKI_SYNC_HKEY`) must name its file: with neither `ANKI_COLLECTION` nor `--collection`, it refuses to start. The app never creates a collection: a path with no file is an error.

**AnkiClient** (`client.py`) is the app's typed client for Anki: every read and write of the app goes through it, as anki library calls on the open collection. Its operations are named after what they do (`cards_info`, `update_note`, `set_flag`, `answer_card`…); the routes, `review.py`, `workspace.py` and `mobile.py` call nothing else. A media file is read straight from the media folder, without opening the collection.

The **collection lock** is Anki's exclusive hold on a collection file while one process has it open: no other process can open it until it is closed. Anki desktop holds it from the moment the profile is loaded until it is closed, so the app and Anki desktop **take turns** on the file.

The **holding policy** is when the app opens the file and closes it again: it opens it for one **action** — one HTTP request, one CLI command, one chat [read tool](./chat.md#read-tools) call — and closes it when the action is done. Opening takes a few milliseconds. An action that wrote keeps the file open for one more step, its [collection sync](#collection-sync), run in the background after the app has replied, and closes it when that sync ends. Another action arriving meanwhile waits for the file, then runs. So:

| Situation | What happens |
|---|---|
| Anki desktop open, the app acts (a click, a phone sync) | The action fails and writes nothing: `503` with `Close Anki desktop first`. Closing Anki desktop and retrying works. |
| The app running, Anki desktop opened | It opens normally, unless an app action or the collection sync after it is running at that instant: then Anki desktop says the collection is already open, and a retry works. |
| A phone sync while Anki desktop is open | Fails like any action; the phone keeps its pending actions for the next sync. |

### Collection sync

The **sync server** is the server an instance syncs its collection file with ([Instances](#instances)): env `ANKI_SYNC_ENDPOINT` is its URL (unset: AnkiWeb). The login is not in the file: `uv run anki login <user>` logs in once and keeps the key the sync server returns in `.env` as `ANKI_SYNC_HKEY`, never the password. Without `ANKI_SYNC_HKEY` an instance runs no collection sync.

A **collection sync** is one `sync_collection` on the open collection, then its media. It goes both ways: Anki marks each change it writes as not yet sent, and a sync sends the file's marked changes, clears the marks, and receives the changes the other instance sent since this file's last sync. When both instances changed the same note or card, the more recently modified one is kept; changes to different notes or cards are all kept. An instance runs it at two moments:

- **The fetch**, at the start of an action, before the action reads the file, so that it works on the other instance's changes. An action starts with a fetch when the instance's last sync attempt, successful or not, is older than the **fetch interval** (60 seconds); a workspace validation and its undo start with one whatever its age. The fetch runs inside the request, whose duration it adds to. A failed fetch (no network, sync server down) is recorded as the [sync status](#sync-status) and the action goes on, on the file as it is: this is how the editing instance works with no network.
- **After a write**, when the action wrote (a validation, a flag, a phone sync's replays), so that the other instance gets the change at its next fetch: in the background after the reply, then the file is closed. A failed sync leaves the changes marked; the next sync sends them, so nothing is lost.

The **sync delay** (env `ANKI_SYNC_DELAY`, seconds, `0` by default) spaces the sync after a write from that write: with a delay, an action that wrote closes the file at once, and one sync runs that many seconds after the last write, on the file opened again for it, so writes that follow each other closely share one sync.

A CLI command that wrote (`anki edit`, `flag`, `tag`) has no server process to run its sync after it: it waits up to 10 seconds for the sync, then exits. A sync that failed, or did not end within those seconds, is reported on stderr; its changes stay marked for the next sync. `--collection` changes only which file the command opens: the command keeps the login from `.env` and syncs like any other.

A **full sync** replaces one side's whole collection with the other's; Anki requires one after a schema change, such as the note-type change a validation or its undo can make. The app reads whether the file's schema changed since the last sync when it opens the file, before writing. It makes a [backup](#backups) before any full sync, and runs none whose backup failed.

| What the sync answers | What the app does |
|---|---|
| no changes, normal sync | Done. |
| full upload (the sync server holds nothing) | Uploads: nothing to lose. |
| full sync, schema unchanged at open and changed by the app's write | Uploads: this instance's file wins. Changes the other instance sent after this instance's last sync are lost; the fetch a validation starts with brings that down to the changes sent during the validation itself. |
| full sync otherwise | Sends and receives nothing: the instance waits for a full-sync choice. The app's writes stay in the file, unsent. |

A **full-sync choice** is the direction the user gives a full sync that the action in progress did not cause: `upload`, this instance's file replaces the sync server's copy, or `download`, the sync server's copy replaces this instance's file and the changes this file had not sent are lost. While an instance waits for one, its [sync status](#sync-status) is failed with « The sync server needs a full sync: choose which collection to keep » and carries what this instance's file holds: its numbers of notes and cards, the instant of its last review, and how many notes, cards and reviews it has not sent. `POST /api/anki/sync/full` with `{ "direction": "upload" | "download" }` runs one collection sync with that choice and returns the sync status; it is `409` when the instance has no sync login.

The **full-sync setting** (env `ANKI_SYNC_FULL`: `leave` by default, `upload` or `download`) makes that choice in advance, for every such full sync, with nobody asked. Both instances take `leave`: a setting cannot tell a file that is behind (an instance left unused for weeks, a wrong `ANKI_COLLECTION`) from the one to keep, and would replace the other instance's collection with it.

After the editing instance uploaded for a schema change of its own, the reviews instance's next sync waits for a choice, and `download` is the one that keeps the change. An upload and a download can both lose answers given on the phone: the ones sent to the sync server after the uploading instance's last fetch, and the ones the downloading instance had not sent yet. They remain in `review_log.jsonl`, and are not replayed again.

<a id="sync-status"></a>The **sync status** is the outcome of the instance's last collection sync, a fetch or the sync after a write, kept in memory (and a failure logged in the server's output): ok, or failed with a message, and with what the file holds while the instance waits for a full-sync choice. The sync after a write runs after the reply, so its outcome cannot ride on that reply: `GET /api/anki/sync` returns the status, `{ "ok": true, "message": null }` before any sync. The main app's page asks for it at load and after each of its requests (again a few seconds after a request that can write, once its sync has had time to end), and while the last sync failed it shows a notice with its message across the top of the page, until a later sync succeeds. While the instance waits for a full-sync choice, the notice also shows what the file holds and two buttons, « Send this collection » (`upload`) and « Take the sync server's » (`download`); each asks for confirmation, and the page reloads after a download. The phone page shows none: its own sync already reports offline.

### Backups

A **backup** is a copy of the collection written by the anki library in Anki's own backup format (a `.colpkg` file, media not included, which Anki desktop imports), in the **backup folder**: env `ANKI_BACKUP_DIR`, by default `backups` beside the collection file. An instance makes one at two moments:

- **When an action opens the file**, before its fetch, if the collection changed since the last backup and that backup is more than 30 minutes old. A backup that fails is logged and the action goes on.
- **Before a full sync**, upload or download, whatever the age of the last backup, unless that backup already holds the file as it is.

Anki thins the folder after each backup, by the collection's own backup settings: 12 daily, 10 weekly and 9 monthly backups by default.

### Undo

The workspace's « Undo last validation » stays the app's own snapshot ([workspace.md § Undo](./workspace.md#undo)): Anki's own undo list lives in the open collection and is lost at each close.

## Module map

| Path | Role | Spec |
|---|---|---|
| `src/anki_assistant/client.py` | `AnkiClient`: the collection through the anki library, holding policy; the flag messages' store in the collection's config | [§ Anki](#anki), [notes.md](./notes.md#flag-message) |
| `src/anki_assistant/models.py` | `Card`, `Note`, `FlagMessage` dataclasses | — |
| `src/anki_assistant/sources/` | `SourceStore`, corpora, anchors, text extraction, vault writes | [sources.md](./sources.md) |
| `src/anki_assistant/pdf_cache.py` | Sidecar cache, structural index, Docling extraction | [sources.md](./sources.md) |
| `src/anki_assistant/deck_order.py` | The app's tree: app deck order, labels, number prefixes, their store in the collection's config | [review.md](./review.md#deck-tree-column-1) |
| `src/anki_assistant/review.py` | Note-level view of a deck, primitive writes, priority queue | [review.md](./review.md), [priority.md](./priority.md) |
| `src/anki_assistant/workspace.py` | Validation: plan, snapshot, ordered writes, rollback, undo | [workspace.md](./workspace.md) |
| `src/anki_assistant/chat/` | Prompt assembly, Anthropic call, tools, SSE streaming | [chat.md](./chat.md) |
| `src/anki_assistant/mobile.py` | Anki day, batch building, sync (replay, re-dating, dropped actions, review log) | [mobile.md](./mobile.md) |
| `src/anki_assistant/connector/` | The connector's tools, its sign-in and token file, its app | [connector.md](./connector.md) |
| `src/anki_assistant/study.py` | Reviewed and planned cards per Anki day | [study.md](./study.md) |
| `src/anki_assistant/cli.py` | CLI over the same client (debugging tool, not specced) | — |
| `src/anki_assistant/web/main.py` | App factories (main app, phone app), static mount, router includes, port dispatch, entry point serving the ports | [mobile.md](./mobile.md#tailnet-gate) |
| `src/anki_assistant/web/routes_review.py` | `/api/decks`, `/api/notes…`, `/api/notes/priority` | [review.md](./review.md#api), [priority.md](./priority.md#api) |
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
