# Claude connector

> Anki tools for any Claude conversation: look decks and notes up, add notes, edit them. An MCP server on a port of its own, reachable from the internet, behind a password.

The [chat](./chat.md) works inside the app, on an open workspace. The **connector** is for every other conversation, on the web, on the phone or in a cloud session: Claude calls its tools on the collection directly. It is an MCP server added once to Claude as a custom connector, and served by the [reviews instance](./00-overview.md#instances), the one that is always on; what it writes reaches the editing instance through the [collection sync](./00-overview.md#collection-sync).

It is off by default: with neither `CONNECTOR_URL` nor `CONNECTOR_PASSWORD` set, its port is not opened. With only one of them, an address that is not `https://<host>`, or a password under 16 characters, the app refuses to start.

## Tools

| Tool | Effect |
|---|---|
| `list_decks` | Deck names, optionally those containing a text (case ignored) |
| `list_note_types` | Note types and their field names |
| `search_notes` | An Anki search, optionally within a deck and its sub-decks: the number of notes found, and at most 50 of them with their raw fields, tags and decks |
| `add_note` | Adds one note to a deck |
| `update_note` | Replaces the given fields, the tag list, or both |

**Nothing is deleted.** No tool deletes a note or a deck, moves a card, or answers one. Editing leaves the flags and the scheduling as they are: a flagged note edited here stays in the [queue](./review.md).

**What is refused**, with a message Claude can act on:

- a deck that does not exist, unless `add_note` is told to create it, which its description reserves for when the user wants a new deck;
- a note whose first field another note of its type already has;
- a cloze note with no cloze;
- an edit that removes a cloze number: it would leave an empty card, which only a deletion can clean up;
- an edit that empties the first field.

`update_note` returns the values it replaced, so that Claude can put them back if asked: the app keeps no undo for it. The [backups](./00-overview.md#backups) cover the rest.

Each call is one action on the collection ([holding policy](./00-overview.md#anki)). A write is in the instance's file when the tool answers; its sync runs after. When the last sync failed, the answer says so.

## Connector port

The **connector port** is a third local port, env `CONNECTOR_PORT` (default `5072`), bound to `127.0.0.1` like the others and served by the same process, told apart by the socket a request arrived on ([mobile.md § Tailnet gate](./mobile.md#tailnet-gate)). It serves the MCP endpoint `/mcp`, the sign-in, and `404` for anything else: neither the main app nor the phone app is reachable through it. `/mcp` also refuses a request whose `Host` is not the one of `CONNECTOR_URL`.

## Sign-in

The tailnet gate cannot protect this port: Funnel's requests come from the internet and carry no Tailscale login. Every call to `/mcp` needs an **access token** instead, obtained through OAuth, as Claude's connectors expect:

1. Claude registers itself (`/register`). Only clients that return to Claude's own callback, `https://claude.ai/api/mcp/auth_callback`, or to a loopback address (Claude Code, on the user's machine) are accepted.
2. The browser opens the **sign-in page**, which names where it will go back and asks for the **connector password**, env `CONNECTOR_PASSWORD`.
3. The right password sends the browser back to Claude, which gets its tokens.

An access token lasts one hour. Claude renews it with a refresh token, which serves once and lasts 90 days: a connector unused that long asks for the password again.

**Wrong passwords.** After 5 within 15 minutes, no password is accepted until the oldest is 15 minutes old. The count is common to every sender, since the app cannot tell them apart: a stranger can hold up a new sign-in this way, not a client already signed in.

**Token file.** Env `CONNECTOR_TOKENS`, by default `connector_tokens.json` beside `sources.json` (gitignored, readable by its owner only). It keeps the signed-in clients across restarts, tokens as hashes. Changing the password signs every client out. What a stranger can make the app keep, registrations and unfinished sign-ins, stays in memory, 100 of each at most.

## Public address

Claude reaches a custom connector from Anthropic's servers, on a public HTTPS address on port 443. [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) gives one without a domain name. A port of a Tailscale node is either private (`serve`) or public (`funnel`), and the server's 443 already serves the phone app privately; so the connector gets a **second node** on the same machine, with its own name, run in a container ([`scripts/connector/`](../scripts/connector/compose.yaml)). Starting the container publishes nothing: its right to use Funnel is checked first, then a separate command opens the address. The phone app keeps its address, and its data on the phone.

The steps are in the [README](../README.md#claude-connector).
