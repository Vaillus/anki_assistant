# Notes

> Defines the objects the app works on — note, card, note type, field — and the conventions it preserves when it reads or writes a field.

## Note, card, note type

An Anki **note** is the editable object: an ordered set of **fields** (name → raw HTML value), a list of **tags**, and a **note type**. A note is not a card.

A **card** is what Anki schedules and shows to the learner. Cards are generated from a note by its note type's templates — they are never edited directly. A single note can produce several cards (a Cloze note with three cloze deletions yields three cards).

A **note type** (Anki calls it "model") decides which fields a note has, how many cards it produces, and what those cards look like (front template, back template, CSS). The set of fields is fixed by the note type — every note of the same type has exactly the same field names in the same order.

## The review unit is the note

The app reviews notes, not cards. A note is **flagged** when any of its cards carries a flag; resolving a note clears the flag on all its cards. Flag colours carry no meaning — any flag means "to review."

## Fields are raw Anki HTML

A field value is stored as an HTML fragment written by Anki's editor: `<br>` for line breaks, `<div>`/`<p>` wrappers, `<img>` tags for rendered LaTeX (whose `alt` carries the source). Everything that reads or writes a field — the display renderer ([review.md § Rendering](./review.md#rendering)), the edit and split decisions, the chat proposals — works on that raw value. Rewriting a field means producing the same syntax, with the markers intact and the HTML valid.

## Note types the app handles

The app does not hardcode note type names — it iterates whatever fields Anki declares for the type. In practice, the collection uses two types:

| Note type | Fields | Cards produced |
|---|---|---|
| **Cloze** | `Text`, `Back Extra` | One card per cloze deletion in `Text`. Card ordinal (`ord`) 0 hides `c1`, ord 1 hides `c2`, etc. |
| **Basic** | `Front`, `Back`, `Back Extra` | One card: `Front` on the question side, `Back` on the answer side. |

Other types work — the app iterates whatever fields the type declares — but the review queue, the workspace and the chat prompt are designed around these two.

## Note type across versions

In the [workspace](./workspace.md), a card's note type can change across [versions](./workspace.md#versions). Each version has a note type — it decides which fields the version has and is the type [written to Anki](./workspace.md#validation) when the user validates.

The original fields from Anki (**v0**) are always of the note's original type. A [proposal](./chat.md#proposal-tools) that names a different type sets a new note type for that version, and the version's fields are the complete set of the new type — not a merge with the previous version's fields. A version that does not name a type — a [hand edit](./workspace.md#editing), a proposal without the `model` parameter, or a proposal naming the same type — inherits the note type of the version it starts from. [Fragments](./workspace.md#split) inherit the note type of the parent card's shown version unless the proposal names another.

## Reason (Back Extra)

`Back Extra` is the only field name the code knows by name. When a flagged note has a `Back Extra` field, its plain-text value is the **reason** — the text displayed prominently as "why this was flagged" and included in Claude's context. If the note type has no `Back Extra` field, or the note is not flagged, the reason is empty.

`Back Extra` is never shown among the editable fields (queue or workspace) and is never editable by hand. A checkbox at validation offers to clear it ("vider Back Extra"). See [workspace.md § Validation](./workspace.md#validation).

## Flag message

A **flag message** is a line of plain text attached to one flagged **card**, typed when the card is flagged during a review: from the [phone's flag sheet](./mobile.md#phone-page), or from any other client of the phone's [sync](./mobile.md#sync). It says why the card was flagged, at the moment the reviewer saw it. It is not part of the note: Anki shows it nowhere, and it never enters a field.

A card holds a list of flag messages, oldest first, each `{ "at": <ms since epoch>, "text": "…" }`. They live in the collection's config, one key per card, `ankiAssistantFlag:<card id>`, whose value is the list. The config travels with the [collection sync](./00-overview.md#collection-sync), so a message written on the reviews instance reaches the editing instance; Anki desktop and AnkiMobile carry the keys without reading them. One key per card, not one key for all cards, because the sync merges the config key by key, the last write winning: two instances touching two different cards between two syncs never overwrite each other.

A card's list follows its flag:

- **A flag with a message**, replayed by the [sync](./mobile.md#sync), appends the message to the list. When the card carried no flag before, the list starts again from that message alone: messages left from an earlier flag cleared outside the app are dropped.
- **A flag without a message**, replayed by the sync, leaves the list as it is on a flagged card, and empties it on a card that carried no flag.
- **Clearing a flag** through the app — « Keep », a workspace validation, any `set_flag` to `0` — empties the list of each card it clears.

Emptying writes an empty list rather than removing the key, so that the emptying travels through the sync like any other change of value. A key whose card no longer exists stays, empty or not, and is never read.

The flag messages of a note are those of its flagged cards, in the order of their instants. They are shown, and sent to Claude, next to the [reason](#reason-back-extra), each prefixed with its card's label (`c2`, the card's ordinal + 1) when the note has several cards, and its date: [review.md § Rendering](./review.md#rendering), [workspace.md § Card body](./workspace.md#card-body), [chat.md § What Claude sees](./chat.md#what-claude-sees). They are read-only everywhere: the user changes them by flagging again, and removes them by clearing the flag.

## Field syntax

### Cloze markers

A Cloze note's `Text` field contains one or more **cloze deletions**: `{{c1::answer}}` or `{{c1::answer::hint}}`. The number after `c` is the **cloze number**; each distinct number produces one card.

The main rule for producing cloze fields: numbers are contiguous starting from `c1`. The chat prompt states this and a few other constraints (balanced braces, at least one deletion, non-greedy answer) as facts to Claude.

The renderer (`render.py`) converts each cloze into a span the UI can toggle between two states: revealed (shows the answer) and hidden (shows the hint, or `[...]` if there is no hint).

### Context header

Many notes start with a **context header**: a short topic label in a `<div class="context">…</div>` as the first line of the field, so that a card read in isolation is not ambiguous. Example:

```html
<div class="context">Stone's Model - FAB and KKT Conditions:</div>There are {{c1::three}} conditions…
```

The renderer extracts the header and styles it separately from the body.
