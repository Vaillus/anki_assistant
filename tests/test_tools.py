"""Tests for the Anki tools (tools.py, web/routes_tools.py, specs/tools.md), on a temporary
collection."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from anki_assistant import tools
from anki_assistant.client import AnkiError, SyncStatus
from anki_assistant.web import main
from tests.anki_fixture import TempAnki


@pytest.fixture
def anki(tmp_path: Path) -> TempAnki:
    return TempAnki(tmp_path)


# ---------- the tools ----------


def test_list_decks_filters_ignoring_case(anki: TempAnki) -> None:
    anki.add("Maths::Algebra")
    anki.add("History")
    assert tools.list_decks(anki)["decks"] == ["History", "Maths", "Maths::Algebra"]
    assert tools.list_decks(anki, "ALG")["decks"] == ["Maths::Algebra"]
    assert tools.list_decks(anki, "chemistry")["decks"] == []


def test_search_is_limited_to_the_deck_whatever_the_query(anki: TempAnki) -> None:
    inside = anki.add("Maths::Algebra", fields={"Text": "{{c1::ring}}"}, tags=["t"], flags=(1,))
    anki.add("History", fields={"Text": "{{c1::ring}}"})
    found = tools.search_notes(anki, "ring or field", deck="maths")
    assert found["total"] == 1
    (note,) = found["notes"]
    assert note["note_id"] == inside
    assert note["decks"] == ["Maths::Algebra"]
    assert note["fields"]["Text"] == "{{c1::ring}}"
    assert note["tags"] == ["t"]
    assert note["flagged"] is True
    assert tools.search_notes(anki, "ring")["total"] == 2


def test_deck_wildcards_are_literal(anki: TempAnki) -> None:
    anki.add("a_b")
    anki.add("axb")
    assert tools.search_notes(anki, deck="a_b")["total"] == 1


def test_search_pages(anki: TempAnki) -> None:
    ids = [anki.add("D", fields={"Text": f"{{{{c1::{i}}}}}"}) for i in range(3)]
    page = tools.search_notes(anki, deck="D", limit=2, offset=1)
    assert page["total"] == 3
    assert [n["note_id"] for n in page["notes"]] == sorted(ids)[1:]
    with pytest.raises(AnkiError):
        tools.search_notes(anki, limit=51)


def test_unknown_deck_is_said_and_never_created(anki: TempAnki) -> None:
    with pytest.raises(AnkiError, match="No deck named"):
        tools.search_notes(anki, deck="Nope")
    with pytest.raises(AnkiError, match="No deck named"):
        tools.add_note(anki, "Nope", "Basic", {"Front": "a", "Back": "b"})
    assert anki.decks == []


def test_add_note(anki: TempAnki) -> None:
    fields = {"Front": "2+2", "Back": "4"}
    added = tools.add_note(anki, "Maths", "Basic", fields, ["new"], create_deck=True)["note"]
    assert added["decks"] == ["Maths"]
    assert anki.notes[added["note_id"]]["fields"] == fields
    assert anki.notes[added["note_id"]]["tags"] == ["new"]
    with pytest.raises(AnkiError, match="duplicate"):
        tools.add_note(anki, "maths", "Basic", fields)
    with pytest.raises(AnkiError, match="not in note type"):
        tools.add_note(anki, "Maths", "Basic", {"Recto": "x"})
    with pytest.raises(AnkiError, match="cloze"):
        tools.add_note(anki, "Maths", "Cloze", {"Text": "no cloze"})
    assert len(anki.notes) == 1


def test_update_note_keeps_flags_and_returns_what_it_replaced(anki: TempAnki) -> None:
    nid = anki.add("D", fields={"Text": "{{c1::old}}"}, tags=["a"], flags=(1,))
    out = tools.update_note(anki, nid, {"Text": "{{c1::new}}"}, ["b"])
    assert out["note"]["fields"]["Text"] == "{{c1::new}}"
    assert out["before"] == {"fields": {"Text": "{{c1::old}}"}, "tags": ["a"]}
    assert anki.flags_of(nid) == [1]


def test_update_note_refuses_to_empty_a_card(anki: TempAnki) -> None:
    text = "{{c1::a}} {{c2::b}}"
    nid = anki.add("D", fields={"Text": text}, flags=(0, 0))
    with pytest.raises(AnkiError, match="c2"):
        tools.update_note(anki, nid, {"Text": "{{c1::a}} b"})
    with pytest.raises(AnkiError, match="cannot be empty"):
        tools.update_note(anki, nid, {"Text": " "})
    with pytest.raises(AnkiError, match="Nothing to change"):
        tools.update_note(anki, nid)
    with pytest.raises(AnkiError, match="No note"):
        tools.update_note(anki, 1, tags=[])
    assert anki.notes[nid]["fields"]["Text"] == text


def test_a_write_says_when_the_sync_is_failing(anki: TempAnki) -> None:
    nid = anki.add("D")
    anki.last_sync = SyncStatus(ok=False, message="server down")
    assert "server down" in tools.update_note(anki, nid, tags=["x"])["sync_problem"]


# ---------- the routes ----------


@pytest.fixture
def web(anki: TempAnki) -> TestClient:
    app = main.create_app()
    app.state.anki = anki
    return TestClient(app)


def test_the_tools_over_http(web: TestClient, anki: TempAnki) -> None:
    anki.add("Maths")
    assert web.post("/api/tools/list_decks", json={}).json() == {"decks": ["Maths"]}
    types = web.post("/api/tools/list_note_types", json={}).json()["note_types"]
    assert {"name": "Basic", "fields": ["Front", "Back"]} in types
    fields = {"Front": "l'été « 2 < 3 »", "Back": "$x"}
    body = {"deck": "Maths", "note_type": "Basic", "fields": fields}
    note = web.post("/api/tools/add_note", json=body).json()["note"]
    assert note["fields"] == fields
    found = web.post("/api/tools/search_notes", json={"deck": "Maths", "query": "été"}).json()
    assert [n["note_id"] for n in found["notes"]] == [note["note_id"]]
    edit = {"note_id": note["note_id"], "fields": {"Back": "y"}}
    assert web.post("/api/tools/update_note", json=edit).json()["before"] == {
        "fields": {"Back": "$x"}
    }


def test_a_refusal_says_why(web: TestClient) -> None:
    res = web.post("/api/tools/search_notes", json={"deck": "Nope"})
    assert res.status_code == 502
    assert "No deck named" in res.json()["detail"]


def test_a_misspelt_argument_is_refused(web: TestClient, anki: TempAnki) -> None:
    anki.add("Maths")
    res = web.post("/api/tools/search_notes", json={"deck_name": "Maths"})
    assert res.status_code == 422


def test_the_phone_port_does_not_serve_the_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOBILE_OWNER_LOGIN", "me@example.com")
    phone = TestClient(main.create_phone_app(main.create_app()))
    headers = {"Tailscale-User-Login": "me@example.com"}
    assert phone.post("/api/tools/list_decks", json={}, headers=headers).status_code == 404
