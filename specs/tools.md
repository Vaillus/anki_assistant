# Anki tools

> What a Claude conversation outside the app can do with the collection: look decks and notes up, add notes, edit them. Reached over SSH; nothing is exposed.

The [chat](./chat.md) works inside the app, on an open workspace. The **Anki tools** are for Claude Code, in any folder: it runs `curl` on the server over SSH, and the request reaches the app already running there, on `127.0.0.1`. What it writes reaches the other [instance](./00-overview.md#instances) through the [collection sync](./00-overview.md#collection-sync).

**Who can call them.** Whoever can open an SSH session on the server, as for the rest of the main port. No port is opened, and the [phone port](./mobile.md#tailnet-gate) does not serve them. A connector in the Claude app would need an address on the public internet, which the app does not have.

**Why the running app, not the CLI.** Both would open the same collection file, and one would find it held by the other ([collection lock](./00-overview.md#anki)). Through the app, calls wait their turn.

## API

Each tool is a `POST` under `/api/tools` with a JSON object, on the main port only. An unknown argument is `422`.

| Route | Arguments | Effect |
|---|---|---|
| `list_decks` | `containing` | Deck names, optionally those containing a text (case ignored) |
| `list_note_types` | — | Note types and their field names |
| `search_notes` | `query`, `deck`, `limit` (20, at most 50), `offset` | An Anki search, optionally within a deck and its sub-decks: `total`, and the notes with their raw fields, tags, decks and whether they are flagged |
| `add_note` | `deck`, `note_type`, `fields`, `tags`, `create_deck` | Adds one note to a deck |
| `update_note` | `note_id`, `fields`, `tags` | Replaces the given fields, the tag list, or both |

**Nothing is deleted.** No tool deletes a note or a deck, moves a card, or answers one. Editing leaves the flags and the scheduling as they are: a flagged note edited here stays in the [queue](./review.md).

**What is refused**, with a `detail` Claude can act on (`502`, like any Anki refusal: [review.md § API](./review.md#api)):

- a deck that does not exist, unless `add_note` is given `create_deck`;
- a note whose first field another note of its type already has;
- a cloze note with no cloze;
- an edit that removes a cloze number: it would leave an empty card, which only a deletion can clean up;
- an edit that empties the first field.

`update_note` returns in `before` the values it replaced, so that Claude can put them back if asked: the app keeps no undo for it. The [backups](./00-overview.md#backups) cover the rest.

A write is in the instance's file when the tool answers; its sync runs after. When the last sync failed, the answer carries `sync_problem`.
