"""/api/tools routes: the Anki tools, for Claude Code over SSH. Spec: specs/tools.md.

Main port only. Arguments travel in a JSON body, never in the command line, so that no field
value meets a shell.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from anki_assistant import tools
from anki_assistant.client import AnkiClient
from anki_assistant.web.errors import anki_errors

router = APIRouter(prefix="/tools")


class _Body(BaseModel):
    """A misspelt argument is an error, not a default silently used."""

    model_config = ConfigDict(extra="forbid")


class ListDecks(_Body):
    containing: str = ""


class ListNoteTypes(_Body):
    pass


class SearchNotes(_Body):
    query: str = ""
    deck: str = ""
    limit: int = 20
    offset: int = 0


class AddNote(_Body):
    deck: str
    note_type: str
    fields: dict[str, str]
    tags: list[str] | None = None
    create_deck: bool = False


class UpdateNote(_Body):
    note_id: int
    fields: dict[str, str] | None = None
    tags: list[str] | None = None


def _anki(request: Request) -> AnkiClient:
    return request.app.state.anki


@router.post("/list_decks")
def list_decks(request: Request, body: ListDecks) -> dict[str, Any]:
    with anki_errors():
        return tools.list_decks(_anki(request), body.containing)


@router.post("/list_note_types")
def list_note_types(request: Request, body: ListNoteTypes) -> dict[str, Any]:
    with anki_errors():
        return tools.list_note_types(_anki(request))


@router.post("/search_notes")
def search_notes(request: Request, body: SearchNotes) -> dict[str, Any]:
    with anki_errors():
        return tools.search_notes(_anki(request), body.query, body.deck, body.limit, body.offset)


@router.post("/add_note")
def add_note(request: Request, body: AddNote) -> dict[str, Any]:
    with anki_errors():
        return tools.add_note(
            _anki(request),
            body.deck,
            body.note_type,
            body.fields,
            body.tags,
            create_deck=body.create_deck,
        )


@router.post("/update_note")
def update_note(request: Request, body: UpdateNote) -> dict[str, Any]:
    with anki_errors():
        return tools.update_note(_anki(request), body.note_id, body.fields, body.tags)
