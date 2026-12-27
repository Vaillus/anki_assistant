"""Corrections: the flagged notes dealt with each Anki day. Spec: specs/study.md#corrected-notes.

Anki keeps no date for a cleared flag, so the app writes one line per correction to a file next
to the phone's review log. Other local apps (the cockpit) read the counts over
`/api/study/corrections`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from anki_assistant.client import AnkiClient
from anki_assistant.mobile import anki_day, from_epoch_ms
from anki_assistant.workspace import ApplyReport, Snapshot

DEFAULT_LOG = Path(__file__).resolve().parents[2] / "corrections.jsonl"
#: Every flagged note of the collection, whatever the flag's colour.
FLAGGED_QUERY = "-flag:0"


@dataclass(frozen=True)
class CorrectionDays:
    today: date
    #: The first day counted; None while the log was never started.
    since: date | None
    #: Notes still flagged, in the whole collection.
    flagged: int
    days: list[tuple[date, int]]


def _now_ms() -> int:
    return int(time.time() * 1000)


class CorrectionLog:
    """Append-only JSON lines: `{"started": ms}` once, then `{"at": ms, "corrected": [ids]}`,
    and `{"at": ms, "undone": [ids]}` when a validation is undone."""

    def __init__(self, path: Path = DEFAULT_LOG) -> None:
        self.path = path

    def start(self) -> None:
        """Mark the instant counting begins, once: a day before it is unknown, not empty."""
        if not self.path.exists():
            self._append({"started": _now_ms()})

    def corrected(self, note_ids: Iterable[int]) -> None:
        if ids := list(note_ids):
            self.start()
            self._append({"at": _now_ms(), "corrected": ids})

    def undone(self, note_ids: Iterable[int]) -> None:
        if ids := list(note_ids):
            self._append({"at": _now_ms(), "undone": ids})

    def read(self) -> tuple[int | None, list[tuple[int, int]]]:
        """When counting began, and the (instant, note id) of each correction still standing:
        an undo takes back the latest one of its notes."""
        started: int | None = None
        standing: list[tuple[int, int]] = []
        for entry in self._entries():
            if "started" in entry:
                started = int(entry["started"])
            for note_id in entry.get("corrected", []):
                standing.append((int(entry["at"]), int(note_id)))
            for note_id in entry.get("undone", []):
                last = next((c for c in reversed(standing) if c[1] == note_id), None)
                if last is not None:
                    standing.remove(last)
        return started, standing

    def _entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # a line cut short by a crash
            if isinstance(entry, dict):
                out.append(entry)
        return out

    def _append(self, entry: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def of_validation(report: ApplyReport, snap: Snapshot) -> list[int]:
    """The notes a validation corrected: flagged before it, resolved or deleted by it."""
    if not report.ok:
        return []
    return [nid for nid in report.resolved + report.deleted if snap.notes[nid].flagged_card_ids]


def correction_days(
    anki: AnkiClient, log: CorrectionLog, rollover_hour: int, now: datetime, days: int
) -> CorrectionDays:
    """The corrected notes of the last `days` Anki days, oldest first, none before counting
    began."""
    today = anki_day(now, rollover_hour)
    with anki.action():
        flagged = len(anki.find_note_ids(FLAGGED_QUERY))
    started, standing = log.read()
    if started is None:
        return CorrectionDays(today, None, flagged, [])
    since = anki_day(from_epoch_ms(started), rollover_hour)
    notes: dict[date, set[int]] = {}
    for at, note_id in standing:
        notes.setdefault(anki_day(from_epoch_ms(at), rollover_hour), set()).add(note_id)
    first = max(since, today - timedelta(days=days - 1))
    listed = [first + timedelta(days=k) for k in range((today - first).days + 1)]
    return CorrectionDays(today, since, flagged, [(d, len(notes.get(d, ()))) for d in listed])
