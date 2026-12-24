"""What Claude can do with Anki from outside the app. Spec: specs/tools.md.

`web/routes_tools.py` is a thin HTTP shell over this module. Plain functions over an
`AnkiClient`: each is one action on the collection, returns JSON-ready data and raises
`AnkiError` with a message written for Claude. None of them deletes anything.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from anki_assistant.client import AnkiClient, AnkiError
from anki_assistant.models import Card, Note

MAX_NOTES = 50
_CLOZE = re.compile(r"\{\{c(\d+)::")


def _quote(value: str) -> str:
    """A deck name inside an Anki query, its wildcards taken literally."""
    escaped = re.sub(r'([\\"*_])', r"\\\1", value)
    return f'"deck:{escaped}"'


def _find_deck(anki: AnkiClient, name: str) -> str | None:
    """The deck's name as Anki spells it (case ignored, as Anki does), or None."""
    return next((d for d in anki.deck_names() if d.casefold() == name.strip().casefold()), None)


def _known_deck(anki: AnkiClient, name: str) -> str:
    deck = _find_deck(anki, name)
    if deck is None:
        raise AnkiError(f"No deck named « {name} ». Call list_decks for the exact names.")
    return deck


def _view(note: Note, cards: list[Card]) -> dict[str, Any]:
    return {
        "note_id": note.note_id,
        "decks": sorted({c.deck_name for c in cards}),
        "note_type": note.model_name,
        "tags": note.tags,
        "fields": note.fields,
        "cards": len(cards),
        "flagged": any(c.flag for c in cards),
    }


def _views(anki: AnkiClient, note_ids: list[int]) -> list[dict[str, Any]]:
    notes = anki.notes_info(note_ids)
    cards: dict[int, list[Card]] = {}
    for card in anki.cards_info([cid for note in notes for cid in note.card_ids]):
        cards.setdefault(card.note_id, []).append(card)
    return [_view(note, cards.get(note.note_id, [])) for note in notes]


def _clozes(fields: Mapping[str, str]) -> set[int]:
    return {int(n) for value in fields.values() for n in _CLOZE.findall(value)}


def _is_cloze(anki: AnkiClient, note_type: str) -> bool:
    return any("{{cloze:" in t["Front"] for t in anki.model_templates(note_type).values())


def _sync_problem(anki: AnkiClient) -> dict[str, Any]:
    """A write is in this instance's file at once; say so when it is not reaching the other."""
    if anki.last_sync is None or anki.last_sync.ok:
        return {}
    return {"sync_problem": f"Saved here, but the last sync failed: {anki.last_sync.message}"}


def list_decks(anki: AnkiClient, containing: str = "") -> dict[str, Any]:
    wanted = containing.strip().casefold()
    decks = [name for name in anki.deck_names() if wanted in name.casefold()]
    return {"decks": decks}


def list_note_types(anki: AnkiClient) -> dict[str, Any]:
    return {
        "note_types": [
            {"name": name, "fields": fields}
            for name, fields in anki.model_names_and_fields().items()
        ]
    }


def search_notes(
    anki: AnkiClient, query: str = "", deck: str = "", limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    if not 1 <= limit <= MAX_NOTES or offset < 0:
        raise AnkiError(f"limit goes from 1 to {MAX_NOTES}, offset starts at 0")
    with anki.action():
        parts = [_quote(_known_deck(anki, deck))] if deck.strip() else []
        if query.strip():
            parts.append(f"({query})" if parts else query)
        found = sorted(anki.find_note_ids(" ".join(parts)))
        return {"total": len(found), "notes": _views(anki, found[offset : offset + limit])}


def add_note(
    anki: AnkiClient,
    deck: str,
    note_type: str,
    fields: dict[str, str],
    tags: list[str] | None = None,
    create_deck: bool = False,
) -> dict[str, Any]:
    if not deck.strip():
        raise AnkiError("Name the deck the note goes to.")
    with anki.action():
        target = deck.strip() if create_deck else _known_deck(anki, deck)
        if _is_cloze(anki, note_type) and not _clozes(fields):
            raise AnkiError("A cloze note needs at least one {{c1::…}} in its text.")
        note_id = anki.add_note(target, note_type, fields, tags)
        return {"note": _views(anki, [note_id])[0], **_sync_problem(anki)}


def update_note(
    anki: AnkiClient,
    note_id: int,
    fields: dict[str, str] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    if not fields and tags is None:
        raise AnkiError("Nothing to change: give fields, tags, or both.")
    with anki.action():
        note = anki.note(note_id)
        before: dict[str, Any] = {}
        if fields:
            before["fields"] = {k: v for k, v in note.fields.items() if k in fields}
            after = {**note.fields, **fields}
            first = next(iter(note.fields))
            if not after[first].strip():
                raise AnkiError(f"The first field, « {first} », cannot be empty.")
            if _is_cloze(anki, note.model_name):
                lost = _clozes(note.fields) - _clozes(after)
                if lost:
                    names = ", ".join(f"c{n}" for n in sorted(lost))
                    raise AnkiError(
                        f"This would remove {names} and leave its card empty. Keep every cloze "
                        "number, or make the change in Anki Assistant."
                    )
        if tags is not None:
            before["tags"] = note.tags
        anki.update_note(note_id, fields=fields or None, tags=tags)
        return {"note": _views(anki, [note_id])[0], "before": before, **_sync_problem(anki)}
