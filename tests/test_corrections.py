"""Corrected notes (specs/study.md#corrected-notes): what counts, what an undo takes back, and
the counts per Anki day."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from anki_assistant import corrections
from anki_assistant.corrections import CorrectionLog
from anki_assistant.sources import SourceStore
from anki_assistant.web import main, routes_review, routes_study, routes_workspace
from tests.anki_fixture import TempAnki


@pytest.fixture
def anki(tmp_path: Path) -> TempAnki:
    return TempAnki(tmp_path)


@pytest.fixture
def log(tmp_path: Path) -> CorrectionLog:
    return CorrectionLog(tmp_path / "corrections.jsonl")


@pytest.fixture
def http(anki: TempAnki, log: CorrectionLog, tmp_path: Path) -> TestClient:
    app = FastAPI()
    app.state.anki = anki
    app.state.store = SourceStore(path=tmp_path / "sources.json")
    app.state.last_validation = None
    app.state.corrections = log
    app.state.rollover_hour = 4
    for module in (routes_review, routes_workspace, routes_study):
        app.include_router(module.router, prefix="/api")
    return TestClient(app, raise_server_exceptions=False)


def today(http: TestClient) -> tuple[int, int]:
    """Corrected today, still flagged."""
    body = http.get("/api/study/corrections").json()
    return body["days"][-1]["corrected"], body["flagged"]


def apply(http: TestClient, *cards: dict[str, Any]) -> dict[str, Any]:
    body = {"deck": "d", "cards": [{"wid": f"w{i}", **c} for i, c in enumerate(cards)]}
    res = http.post("/api/workspace/apply", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def test_a_validation_counts_the_flagged_notes_it_resolves_or_deletes(
    http: TestClient, anki: TempAnki, log: CorrectionLog
) -> None:
    log.start()
    edited, kept, deleted, deferred = (anki.add("d", flags=(1, 2)) for _ in range(4))
    clean, clean_deleted = anki.add("d"), anki.add("d")
    assert today(http) == (0, 4)
    text = {"Text": "{{c1::a}} {{c2::b}}", "Back Extra": ""}
    report = apply(
        http,
        {"action": "edit", "note_id": edited, "fields": text},
        {"action": "keep", "note_id": kept},
        {"action": "delete", "note_id": deleted},
        {"action": "defer", "note_id": deferred, "comment": "later"},
        {"action": "edit", "note_id": clean, "fields": text},
        {"action": "delete", "note_id": clean_deleted},
        {"action": "create", "model": "Cloze", "deck": "d", "fields": text},
    )
    assert report["ok"], report
    assert today(http) == (3, 1)


def test_undo_takes_the_corrections_back(http: TestClient, anki: TempAnki) -> None:
    nid = anki.add("d", flags=(1,))
    apply(http, {"action": "keep", "note_id": nid})
    assert today(http) == (1, 0)
    assert http.post("/api/workspace/undo").json()["ok"]
    assert today(http) == (0, 1)


def test_a_failed_validation_counts_nothing(http: TestClient, anki: TempAnki) -> None:
    nid = anki.add("d", flags=(1,))
    anki.fail_on = {"set_flag": 1}
    assert not apply(http, {"action": "keep", "note_id": nid})["ok"]
    assert http.get("/api/study/corrections").json()["days"] == []


def test_keep_counts_once_and_only_a_flagged_note(http: TestClient, anki: TempAnki) -> None:
    flagged, clean = anki.add("d", flags=(3,)), anki.add("d")
    for nid in (flagged, flagged, clean):
        assert http.post(f"/api/notes/{nid}/keep").status_code == 200
    assert today(http) == (1, 0)


def test_days_follow_the_rollover_and_start_with_the_log(
    anki: TempAnki, log: CorrectionLog
) -> None:
    now = datetime.fromisoformat("2026-12-29T12:00")
    empty = corrections.correction_days(anki, log, 4, now, 30)
    assert empty.since is None and empty.days == []

    def at(text: str) -> int:
        return int(datetime.fromisoformat(text).timestamp() * 1000)

    lines = [
        {"started": at("2026-12-27T10:00")},
        {"at": at("2026-12-27T11:00"), "corrected": [1, 2]},
        {"at": at("2026-12-27T12:00"), "corrected": [1]},  # again the same day: once
        {"at": at("2026-12-28T03:00"), "corrected": [3]},  # before the rollover: the 27th
        {"at": at("2026-12-29T09:00"), "corrected": [1]},
        {"at": at("2026-12-29T09:01"), "undone": [1]},  # today's only
    ]
    log.path.write_text("\n".join(json.dumps(line) for line in lines) + '\n{"at": 17')
    out = corrections.correction_days(anki, log, 4, now, 30)
    assert out.since == date(2026, 12, 27)
    assert [n for _, n in out.days] == [3, 0, 0]
    assert [d for d, _ in corrections.correction_days(anki, log, 4, now, 2).days] == [
        date(2026, 12, 28),
        date(2026, 12, 29),
    ]


def test_the_start_is_marked_once(log: CorrectionLog) -> None:
    log.start()
    before = log.path.read_text()
    log.start()
    assert log.path.read_text() == before


def test_counting_begins_when_the_app_starts(log: CorrectionLog) -> None:
    app = main.create_app()
    app.state.corrections = log
    with TestClient(main.PortDispatch(app, app, 5071)):
        assert log.read()[0] is not None
