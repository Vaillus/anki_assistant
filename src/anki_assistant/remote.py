"""The Anki client of an instance that holds no collection: every operation of `AnkiClient`
is sent to the instance that holds it. Spec: specs/00-overview.md#instances.

**Remote call.** One operation of `AnkiClient` run on the other instance: `POST
/api/anki/call` with `{"method": name, "args": [...], "kwargs": {...}}`, answered with
`{"result": value}` or `{"error": {"type": name, "message": text}}`. Only the **remote
operations** can be called: the public methods of `AnkiClient` that read or write the
collection (`REMOTE_OPERATIONS`).

**Wire value.** A value of a call or of its result, as JSON. JSON has no tuple, no bytes, no
dict with integer keys and no dataclass, so these four travel as `{"__t": kind, "v": ...}`;
decoding builds nothing else, and a dataclass only among the ones `AnkiClient` returns.
"""

from __future__ import annotations

import base64
import dataclasses
import inspect
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from anki_assistant.client import (
    AnkiClient,
    AnkiError,
    CollectionLocked,
    DeckLimits,
    Outcomes,
    QueuedCard,
    Replay,
    SyncStatus,
)
from anki_assistant.models import Card, Note, NoteType

CALL_PATH = "/api/anki/call"
#: Seconds one remote call may take (a write can wait for the other instance's AnkiWeb sync).
TIMEOUT = 60.0

_DATACLASSES: dict[str, type] = {
    cls.__name__: cls
    for cls in (Card, Note, NoteType, DeckLimits, Outcomes, QueuedCard, Replay, SyncStatus)
}
#: The errors a remote call carries back by name; any other comes back as an `AnkiError`.
_ERRORS: dict[str, type[Exception]] = {
    "AnkiError": AnkiError,
    "CollectionLocked": CollectionLocked,
    "ValueError": ValueError,
}
#: Methods of `AnkiClient` that are not operations on the collection.
_LOCAL_ONLY = {"action", "wait_for_sync", "login"}

REMOTE_OPERATIONS: frozenset[str] = frozenset(
    name
    for name, member in vars(AnkiClient).items()
    if inspect.isfunction(member) and not name.startswith("_") and name not in _LOCAL_ONLY
)


def encode(value: Any) -> Any:
    """A Python value as a wire value."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        name = type(value).__name__
        if name not in _DATACLASSES:
            raise TypeError(f"{name} is not a wire value")
        fields = {f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
        return {"__t": name, "v": fields}
    if isinstance(value, dict):
        return {"__t": "dict", "v": [[encode(k), encode(v)] for k, v in value.items()]}
    if isinstance(value, tuple):
        return {"__t": "tuple", "v": [encode(v) for v in value]}
    if isinstance(value, bytes):
        return {"__t": "bytes", "v": base64.b64encode(value).decode("ascii")}
    if isinstance(value, list):
        return [encode(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"{type(value).__name__} is not a wire value")


def decode(value: Any) -> Any:
    """A wire value as a Python value."""
    if isinstance(value, list):
        return [decode(v) for v in value]
    if not isinstance(value, dict):
        return value
    kind, inner = value.get("__t"), value.get("v")
    if kind == "dict":
        return {decode(k): decode(v) for k, v in inner}
    if kind == "tuple":
        return tuple(decode(v) for v in inner)
    if kind == "bytes":
        return base64.b64decode(inner)
    if kind in _DATACLASSES:
        return _DATACLASSES[kind](**{k: decode(v) for k, v in inner.items()})
    raise ValueError(f"unknown wire value kind {kind!r}")


def serve_call(anki: AnkiClient, body: dict[str, Any]) -> dict[str, Any]:
    """Run one remote call on `anki` (the instance that holds the collection) and return
    its answer. An operation's own failure is part of the answer; a call that names no
    remote operation raises `ValueError`."""
    method = body.get("method")
    if method not in REMOTE_OPERATIONS:
        raise ValueError(f"{method!r} is not a remote operation")
    args = decode(body.get("args") or [])
    kwargs = decode(body.get("kwargs") or {"__t": "dict", "v": []})
    try:
        return {"result": encode(getattr(anki, method)(*args, **kwargs))}
    except (AnkiError, ValueError) as exc:
        name = type(exc).__name__
        return {"error": {"type": name if name in _ERRORS else "AnkiError", "message": str(exc)}}


class RemoteAnkiClient(AnkiClient):
    """An `AnkiClient` with no collection file: each remote operation is one remote call to
    the instance at `url`. An action holds nothing: the other instance opens and closes its
    file for each call."""

    def __init__(self, url: str, *, http: Any = None) -> None:
        """`http`: the HTTP client to call with (an `httpx.Client`, or one with its `post`)."""
        self.url = url.rstrip("/")
        self.path = None
        self.auth = None
        self._http = http or httpx.Client(timeout=TIMEOUT)

    @property
    def last_sync(self) -> SyncStatus | None:
        """The other instance's sync status: it runs the AnkiWeb syncs."""
        return self.sync_status()

    @contextmanager
    def action(self) -> Iterator[Any]:
        yield None

    def wait_for_sync(self, timeout: float) -> bool:
        return True

    def _call(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        body = {"method": method, "args": encode(list(args)), "kwargs": encode(kwargs)}
        try:
            response = self._http.post(self.url + CALL_PATH, json=body)
        except httpx.HTTPError as exc:
            raise AnkiError(f"The instance at {self.url} does not answer: {exc}") from exc
        if response.status_code >= 400:
            raise AnkiError(
                f"The instance at {self.url} refused the call: "
                f"{response.status_code} {response.text[:200]}"
            )
        answer = response.json()
        error = answer.get("error")
        if error:
            raise _ERRORS.get(error.get("type"), AnkiError)(error.get("message") or "")
        return decode(answer.get("result"))


def _remote(name: str) -> Callable[..., Any]:
    def operation(self: RemoteAnkiClient, *args: Any, **kwargs: Any) -> Any:
        return self._call(name, args, kwargs)

    operation.__name__ = name
    operation.__doc__ = getattr(AnkiClient, name).__doc__
    return operation


for _name in REMOTE_OPERATIONS:
    setattr(RemoteAnkiClient, _name, _remote(_name))

__all__ = ["CALL_PATH", "REMOTE_OPERATIONS", "RemoteAnkiClient", "decode", "encode", "serve_call"]
