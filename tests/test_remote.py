"""Tests for remote.py: the Anki client of an instance with no collection, against the
instance that holds one (specs/00-overview.md#instances). The two talk through an in-process
HTTP client; the collection is a temporary one."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from anki_assistant import deck_order, remote, review
from anki_assistant.client import AnkiError, CollectionLocked, Outcomes, anki_client_from_env
from anki_assistant.models import Card
from anki_assistant.remote import RemoteAnkiClient, decode, encode
from anki_assistant.web import routes_review
from tests.anki_fixture import TempAnki


@pytest.fixture
def anki(tmp_path: Path) -> TempAnki:
    return TempAnki(tmp_path)


@pytest.fixture
def far(anki: TempAnki) -> RemoteAnkiClient:
    """A remote client whose calls reach `anki` through the holding instance's route."""
    app = FastAPI()
    app.state.anki = anki
    app.include_router(routes_review.router, prefix="/api")
    return RemoteAnkiClient("http://testserver", http=TestClient(app))


def test_wire_values_round_trip() -> None:
    card = Card(1, 2, "d", "Basic", {"Front": "a"}, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8)
    value = {
        "by_id": {3: Outcomes(seconds=[60, None], labels=["1m", ""])},
        "pairs": [("d", 1), ("e", 2)],
        "bytes": b"\x00\xff",
        "card": card,
    }
    assert decode(encode(value)) == value


def test_an_unknown_kind_or_class_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown wire value kind"):
        decode({"__t": "Path", "v": "/etc"})
    with pytest.raises(TypeError, match="not a wire value"):
        encode(Path("/etc"))


def test_reads_and_writes_reach_the_collection(anki: TempAnki, far: RemoteAnkiClient) -> None:
    note_id = anki.add("d::a")
    assert far.all_decks() == anki.all_decks()
    assert far.notes_info([note_id]) == anki.notes_info([note_id])
    cards = far.find_cards("deck:d::a")
    assert [c.note_id for c in cards] == [note_id] and isinstance(cards[0], Card)

    far.update_note(note_id, fields={"Text": "better {{c1::x}}"})
    far.set_flag([cards[0].card_id], 2)
    assert anki.note(note_id).fields["Text"] == "better {{c1::x}}"
    assert anki.card(cards[0].card_id).flag == 2


def test_an_operations_failure_comes_back_as_the_same_error(
    anki: TempAnki, far: RemoteAnkiClient
) -> None:
    with pytest.raises(AnkiError, match="No note with id 5"):
        far.note(5)
    with pytest.raises(ValueError, match="flag must be between"):
        far.set_flag([1], 9)


def test_a_collection_held_elsewhere_is_reported_as_locked(
    tmp_path: Path, anki: TempAnki, far: RemoteAnkiClient
) -> None:
    from anki.collection import Collection

    assert anki.path is not None
    desktop = Collection(str(anki.path))
    try:
        with pytest.raises(CollectionLocked):
            far.deck_names()
    finally:
        desktop.close()


def test_only_remote_operations_can_be_called(far: RemoteAnkiClient) -> None:
    assert "login" not in remote.REMOTE_OPERATIONS and "action" not in remote.REMOTE_OPERATIONS
    with pytest.raises(AnkiError, match="refused the call"):
        far._call("login", ("me", "secret"), {})
    with pytest.raises(AnkiError, match="refused the call"):
        far._call("_open", (), {})


def test_an_instance_that_does_not_answer_is_an_anki_error() -> None:
    gone = RemoteAnkiClient("http://127.0.0.1:9")
    with pytest.raises(AnkiError, match="does not answer"):
        gone.deck_names()


def test_the_review_page_and_the_deck_order_work_over_remote_calls(
    anki: TempAnki, far: RemoteAnkiClient
) -> None:
    for deck in ("d::a", "d::b"):
        anki.add(deck)
    with far.action():
        tree = review.app_tree(far, None)
    assert [r.leaf for r in tree.rows] == ["d", "a", "b"]

    store = deck_order.CollectionDeckOrder(far)
    tree = deck_order.build_tree(far.all_decks(), store)
    deck_order.move(store, tree, tree.by_name["d::b"], before=tree.by_name["d::a"])
    held = deck_order.CollectionDeckOrder(anki)  # the instance that holds the collection
    rows = [r.leaf for r in deck_order.build_tree(anki.all_decks(), held).rows]
    assert rows == ["d", "b", "a"]


def test_client_from_env_picks_the_remote_client(tmp_path: Path) -> None:
    client = anki_client_from_env({"ANKI_REMOTE": "http://localhost:5072/"})
    assert isinstance(client, RemoteAnkiClient) and client.url == "http://localhost:5072"
    local = anki_client_from_env(
        {"ANKI_REMOTE": "http://localhost:5072"}, collection=tmp_path / "c.anki2"
    )
    assert not isinstance(local, RemoteAnkiClient)
