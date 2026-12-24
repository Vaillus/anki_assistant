"""Tests for the Claude connector (connector/, specs/connector.md): the tools on a temporary
collection, the sign-in as Claude goes through it, and what the connector port serves."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from anki_assistant.client import AnkiError, SyncStatus
from anki_assistant.connector import auth as connector_auth
from anki_assistant.connector import tools
from anki_assistant.connector.auth import CLAUDE_CALLBACK, allowed_redirect
from anki_assistant.connector.server import (
    ConnectorSettings,
    connector_settings_from_env,
    create_connector_app,
)
from anki_assistant.web import main
from tests.anki_fixture import TempAnki

URL = "https://anki.example.ts.net"
PASSWORD = "correct horse battery"
VERIFIER = "v" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
)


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


# ---------- the settings ----------


def test_settings() -> None:
    assert connector_settings_from_env({}) is None
    settings = connector_settings_from_env(
        {"CONNECTOR_URL": URL + "/", "CONNECTOR_PASSWORD": PASSWORD}
    )
    assert settings is not None
    assert (settings.public_url, settings.port) == (URL, 5072)


@pytest.mark.parametrize(
    "env",
    [
        {"CONNECTOR_URL": URL},
        {"CONNECTOR_PASSWORD": PASSWORD},
        {"CONNECTOR_URL": URL, "CONNECTOR_PASSWORD": "short"},
        {"CONNECTOR_URL": "http://anki.example", "CONNECTOR_PASSWORD": PASSWORD},
        {"CONNECTOR_URL": URL + "/mcp", "CONNECTOR_PASSWORD": PASSWORD},
    ],
)
def test_a_half_made_setup_is_refused(env: dict[str, str]) -> None:
    with pytest.raises(AnkiError):
        connector_settings_from_env(env)


# ---------- the sign-in ----------


@pytest.fixture
def settings(tmp_path: Path) -> ConnectorSettings:
    return ConnectorSettings(URL, PASSWORD, tokens=tmp_path / "tokens.json")


@pytest.fixture
def web(anki: TempAnki, settings: ConnectorSettings) -> Iterator[TestClient]:
    with TestClient(
        create_connector_app(anki, settings), base_url=URL, follow_redirects=False
    ) as client:
        yield client


def register(web: TestClient, redirect: str = CLAUDE_CALLBACK) -> Any:
    return web.post(
        "/register",
        json={
            "client_name": "Claude",
            "redirect_uris": [redirect],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )


def start(web: TestClient, client_id: str, **changes: str) -> Any:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CLAUDE_CALLBACK,
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "s",
        "scope": "anki",
        "resource": f"{URL}/mcp",
        **changes,
    }
    return web.get("/authorize", params=params)


def query(location: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}


def sign_in_id(web: TestClient) -> tuple[str, str]:
    client_id = register(web).json()["client_id"]
    return client_id, query(start(web, client_id).headers["location"])["id"]


def get_tokens(web: TestClient) -> tuple[str, dict[str, Any]]:
    client_id, pending = sign_in_id(web)
    back = web.post("/sign-in", data={"id": pending, "password": PASSWORD})
    assert back.status_code == 303
    assert back.headers["location"].startswith(CLAUDE_CALLBACK + "?")
    answer = query(back.headers["location"])
    assert answer["state"] == "s"
    data = {
        "grant_type": "authorization_code",
        "code": answer["code"],
        "client_id": client_id,
        "redirect_uri": CLAUDE_CALLBACK,
        "code_verifier": VERIFIER,
    }
    res = web.post("/token", data=data)
    assert res.status_code == 200, res.text
    assert web.post("/token", data=data).json()["error"] == "invalid_grant"  # one use
    return client_id, res.json()


def rpc(web: TestClient, token: str | None, method: str, params: dict[str, Any]) -> Any:
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return web.post("/mcp", json=body, headers=headers)


def call(web: TestClient, token: str, name: str, **arguments: Any) -> dict[str, Any]:
    return rpc(web, token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]


def refresh(web: TestClient, client_id: str, token: str) -> Any:
    data = {"grant_type": "refresh_token", "refresh_token": token, "client_id": client_id}
    return web.post("/token", data=data)


def test_claude_signs_in_and_uses_the_tools(web: TestClient, anki: TempAnki) -> None:
    anki.add("Maths")
    _, tokens = get_tokens(web)
    token = tokens["access_token"]
    listed = rpc(web, token, "tools/list", {}).json()["result"]["tools"]
    assert {t["name"] for t in listed} == {
        "list_decks",
        "list_note_types",
        "search_notes",
        "add_note",
        "update_note",
    }
    out = call(
        web, token, "add_note", deck="Maths", note_type="Basic", fields={"Front": "q", "Back": "a"}
    )
    assert not out.get("isError"), out
    note = json.loads(out["content"][0]["text"])["note"]
    assert anki.notes[note["note_id"]]["fields"] == {"Front": "q", "Back": "a"}
    refused = call(web, token, "search_notes", deck="Nope")
    assert refused["isError"] and "No deck named" in refused["content"][0]["text"]


def test_no_tool_without_a_token(web: TestClient) -> None:
    for token in [None, "guess"]:
        res = rpc(web, token, "tools/list", {})
        assert res.status_code == 401
        assert "resource_metadata" in res.headers["www-authenticate"]
    metadata = web.get("/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource"] == f"{URL}/mcp"
    server = web.get("/.well-known/oauth-authorization-server").json()
    assert server["registration_endpoint"] == f"{URL}/register"


def test_another_host_is_refused(web: TestClient) -> None:
    _, tokens = get_tokens(web)
    headers = {"Authorization": f"Bearer {tokens['access_token']}", "Host": "evil.example"}
    assert web.post("/mcp", json={}, headers=headers).status_code == 421


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/cb",
        "https://claude.ai.evil.example/api/mcp/auth_callback",
        "https://claude.ai/other",
        "http://localhost@evil.example/cb",
        "http://localhost.evil.example/cb",
        "https://claude.ai@evil.example/api/mcp/auth_callback",
    ],
)
def test_only_claude_can_register(web: TestClient, uri: str) -> None:
    assert not allowed_redirect(uri)
    assert register(web, uri).status_code == 400


def test_claude_code_can_register() -> None:
    assert allowed_redirect("http://localhost:3118/callback")
    assert allowed_redirect("http://127.0.0.1:50000/callback")


def test_a_client_only_goes_back_where_it_registered(web: TestClient) -> None:
    client_id = register(web).json()["client_id"]
    assert start(web, client_id, redirect_uri="http://localhost:1/cb").status_code == 400
    refused = start(web, client_id, resource="https://other.example/mcp")
    assert query(refused.headers["location"])["error"] == "invalid_target"


def test_the_password_is_asked_for(web: TestClient) -> None:
    _, pending = sign_in_id(web)
    page = web.get("/sign-in", params={"id": pending})
    assert page.status_code == 200
    assert "claude.ai" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    wrong = web.post("/sign-in", data={"id": pending, "password": "wrong"})
    assert wrong.status_code == 403 and "location" not in wrong.headers
    assert web.get("/sign-in", params={"id": "<b>"}).status_code == 400
    # the same sign-in still works, once
    ok = {"id": pending, "password": PASSWORD}
    assert web.post("/sign-in", data=ok).status_code == 303
    assert web.post("/sign-in", data=ok).status_code == 400


def test_wrong_passwords_close_the_sign_in_for_a_while(
    web: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, tokens = get_tokens(web)
    _, pending = sign_in_id(web)
    for _ in range(connector_auth.MAX_FAILURES):
        assert web.post("/sign-in", data={"id": pending, "password": "x"}).status_code == 403
    right = {"id": pending, "password": PASSWORD}
    assert web.post("/sign-in", data=right).status_code == 429
    # who is already signed in is not affected
    assert rpc(web, tokens["access_token"], "tools/list", {}).status_code == 200
    monkeypatch.setattr(connector_auth, "FAILURE_WINDOW", -1.0)
    assert web.post("/sign-in", data=right).status_code == 303


def test_strangers_cannot_fill_the_app(web: TestClient, settings: ConnectorSettings) -> None:
    client_id, _ = get_tokens(web)
    for _ in range(connector_auth.MAX_PENDING + 1):
        register(web)
    assert start(web, client_id).status_code == 302  # the signed-in client is still known
    assert len(json.loads(settings.tokens.read_text())["clients"]) == 1


def test_refresh_tokens_are_used_once(web: TestClient) -> None:
    client_id, tokens = get_tokens(web)
    renewed = refresh(web, client_id, tokens["refresh_token"])
    assert renewed.status_code == 200
    assert rpc(web, renewed.json()["access_token"], "tools/list", {}).status_code == 200
    again = refresh(web, client_id, tokens["refresh_token"])
    assert again.json()["error"] == "invalid_grant"


def test_access_tokens_expire(web: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(connector_auth, "ACCESS_SECONDS", -10)
    _, tokens = get_tokens(web)
    assert rpc(web, tokens["access_token"], "tools/list", {}).status_code == 401


def test_tokens_survive_a_restart_but_not_a_new_password(
    web: TestClient, anki: TempAnki, settings: ConnectorSettings
) -> None:
    client_id, tokens = get_tokens(web)
    text = settings.tokens.read_text()
    assert stat.S_IMODE(settings.tokens.stat().st_mode) == 0o600
    for secret in (tokens["access_token"], tokens["refresh_token"], PASSWORD):
        assert secret not in text
    with TestClient(create_connector_app(anki, settings), base_url=URL) as restarted:
        assert rpc(restarted, tokens["access_token"], "tools/list", {}).status_code == 200
        assert refresh(restarted, client_id, tokens["refresh_token"]).status_code == 200
    changed = ConnectorSettings(URL, "another long password", tokens=settings.tokens)
    with TestClient(create_connector_app(anki, changed), base_url=URL) as restarted:
        assert rpc(restarted, tokens["access_token"], "tools/list", {}).status_code == 401


# ---------- the port ----------


@pytest.mark.parametrize("path", ["/", "/m", "/api/decks", "/api/notes", "/static/app.js", "/docs"])
def test_the_rest_of_the_app_is_not_served(web: TestClient, path: str) -> None:
    assert web.get(path).status_code == 404


def test_port_dispatch() -> None:
    seen: list[str] = []

    def app(name: str) -> Any:
        async def asgi(scope: Scope, receive: Receive, send: Send) -> None:
            seen.append(name)

        return asgi

    async def receive() -> Message:
        return {}

    async def send(message: Message) -> None:
        pass

    dispatch = main.PortDispatch(app("main"), app("phone"), 5071, app("connector"), 5072)
    for port in (5070, 5071, 5072):
        scope: Scope = {"type": "http", "server": ("127.0.0.1", port)}
        asyncio.run(dispatch(scope, receive, send))
    asyncio.run(dispatch({"type": "http", "server": None}, receive, send))
    assert seen == ["main", "phone", "connector", "phone"]
