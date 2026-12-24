"""The connector's sign-in: who may call the Anki tools. Spec: specs/connector.md#sign-in.

The connector is on the public internet, so every tool call carries an access token, and a
token is only issued after the owner typed the connector password. The OAuth endpoints come
from the MCP SDK; this module is the store behind them and the password check.

Anyone can reach the registration and sign-in pages. What a stranger can make the app keep is
bounded and in memory; only a client the owner let in is written to the token file.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

log = logging.getLogger(__name__)

SCOPE = "anki"
#: Where Claude's web, desktop and mobile apps take the user back after a sign-in.
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1")

ACCESS_SECONDS = 3600
REFRESH_SECONDS = 90 * 86_400
CODE_SECONDS = 300
SIGN_IN_SECONDS = 600
#: Clients and sign-ins kept in memory before the owner's password was given.
MAX_PENDING = 100
#: Wrong passwords accepted within the window before every sign-in is refused.
MAX_FAILURES = 5
FAILURE_WINDOW = 900.0


class SignInExpired(LookupError):
    """No sign-in in progress with that id: unknown, used, or too old."""


class TooManyFailures(RuntimeError):
    """Too many wrong passwords lately: no password is checked for now."""


@dataclass
class SignIn:
    """A sign-in waiting for the owner's password."""

    client: OAuthClientInformationFull
    params: AuthorizationParams
    expires_at: float

    @property
    def returns_to(self) -> str:
        """The host the browser goes back to, shown on the sign-in page."""
        return urlsplit(str(self.params.redirect_uri)).netloc


def allowed_redirect(uri: str) -> bool:
    """Claude's own callback, or a loopback address (Claude Code, on the user's machine)."""
    if uri == CLAUDE_CALLBACK:
        return True
    parts = urlsplit(uri)
    return parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS and parts.username is None


def _digest(token: str) -> str:
    """Tokens are random and long: a plain hash is enough to keep them out of the file."""
    return hashlib.sha256(token.encode()).hexdigest()


def _derive(password: str, salt: str) -> str:
    raw = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return raw.hex()


class ConnectorAuth(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    """OAuth clients, sign-ins and tokens of the connector, for its single owner."""

    def __init__(self, *, public_url: str, password: str, path: Path) -> None:
        self.public_url = public_url
        self.resource = f"{public_url}/mcp"
        self.path = path
        self._password = password
        self._pending_clients: OrderedDict[str, OAuthClientInformationFull] = OrderedDict()
        self._sign_ins: OrderedDict[str, SignIn] = OrderedDict()
        self._codes: dict[str, AuthorizationCode] = {}
        self._failures: deque[float] = deque()
        #: client id -> client, access / refresh token digest -> token data. In the token file.
        self._clients: dict[str, dict[str, Any]] = {}
        self._access: dict[str, dict[str, Any]] = {}
        self._refresh: dict[str, dict[str, Any]] = {}
        self._salt = secrets.token_hex(16)
        self._load()

    # -------------------------------------------------------------- token file

    def _load(self) -> None:
        """Read the token file. One written under another password is ignored: changing the
        password signs every client out."""
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not hmac.compare_digest(_derive(self._password, data["salt"]), data["password"]):
            log.warning("connector password changed: every client has to sign in again")
            return
        self._salt = data["salt"]
        self._clients = data["clients"]
        self._access = data["access"]
        self._refresh = data["refresh"]

    def _save(self) -> None:
        now = time.time()
        self._access = {k: v for k, v in self._access.items() if v["expires_at"] > now}
        self._refresh = {k: v for k, v in self._refresh.items() if v["expires_at"] > now}
        signed_in = {v["client_id"] for v in self._refresh.values()}
        signed_in |= {code.client_id for code in self._codes.values()}  # about to get a token
        self._clients = {k: v for k, v in self._clients.items() if k in signed_in}
        data = {
            "salt": self._salt,
            "password": _derive(self._password, self._salt),
            "clients": self._clients,
            "access": self._access,
            "refresh": self._refresh,
        }
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.unlink(missing_ok=True)
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            json.dump(data, out)
        temp.replace(self.path)

    # ----------------------------------------------------------------- clients

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if client_id in self._clients:
            return OAuthClientInformationFull.model_validate(self._clients[client_id])
        return self._pending_clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(uri) for uri in client_info.redirect_uris or []]
        if not uris or not all(allowed_redirect(uri) for uri in uris):
            raise RegistrationError("invalid_redirect_uri", "Only Claude can use this connector")
        assert client_info.client_id is not None
        self._pending_clients[client_info.client_id] = client_info
        while len(self._pending_clients) > MAX_PENDING:
            self._pending_clients.popitem(last=False)

    # ----------------------------------------------------------------- sign-in

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """Start a sign-in; the browser goes to the page that asks for the password."""
        if params.resource and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_target", "Unknown resource")
        sign_in_id = secrets.token_urlsafe(32)
        self._sign_ins[sign_in_id] = SignIn(client, params, time.time() + SIGN_IN_SECONDS)
        while len(self._sign_ins) > MAX_PENDING:
            self._sign_ins.popitem(last=False)
        return f"{self.public_url}/sign-in?id={sign_in_id}"

    def sign_in(self, sign_in_id: str) -> SignIn:
        found = self._sign_ins.get(sign_in_id)
        if found is None or found.expires_at < time.time():
            raise SignInExpired(sign_in_id)
        return found

    def check_password(self, password: str) -> bool:
        """Whether this is the connector password. Wrong ones are counted for everybody
        together: behind Funnel the app cannot tell one sender from another."""
        now = time.monotonic()
        while self._failures and self._failures[0] < now - FAILURE_WINDOW:
            self._failures.popleft()
        if len(self._failures) >= MAX_FAILURES:
            raise TooManyFailures
        if hmac.compare_digest(password.encode(), self._password.encode()):
            self._failures.clear()
            return True
        self._failures.append(now)
        log.warning("connector: wrong password at sign-in")
        return False

    def complete(self, sign_in_id: str) -> str:
        """The owner gave the password: issue a code, and return where the browser goes."""
        pending = self.sign_in(sign_in_id)
        del self._sign_ins[sign_in_id]
        now = time.time()
        self._codes = {k: v for k, v in self._codes.items() if v.expires_at > now}
        client_id = pending.client.client_id
        assert client_id is not None
        code = AuthorizationCode(
            code=secrets.token_urlsafe(32),
            scopes=[SCOPE],
            expires_at=now + CODE_SECONDS,
            client_id=client_id,
            code_challenge=pending.params.code_challenge,
            redirect_uri=pending.params.redirect_uri,
            redirect_uri_provided_explicitly=pending.params.redirect_uri_provided_explicitly,
            resource=self.resource,
        )
        self._codes[code.code] = code
        # Kept from now on, whatever strangers register meanwhile.
        self._clients[client_id] = pending.client.model_dump(mode="json")
        return construct_redirect_uri(
            str(pending.params.redirect_uri), code=code.code, state=pending.params.state
        )

    # ------------------------------------------------------------------ tokens

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        return self._codes.get(authorization_code)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if self._codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "authorization code already used")
        return self._issue(authorization_code.client_id)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        data = self._refresh.get(_digest(refresh_token))
        return RefreshToken(token=refresh_token, **data) if data else None

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        if self._refresh.pop(_digest(refresh_token.token), None) is None:
            raise TokenError("invalid_grant", "refresh token already used")
        return self._issue(refresh_token.client_id)

    async def load_access_token(self, token: str) -> AccessToken | None:
        data = self._access.get(_digest(token))
        if data is None or data["expires_at"] < time.time():
            return None
        return AccessToken(token=token, **data)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        """Sign the client out: every token it holds."""
        for tokens in (self._access, self._refresh):
            for key in [k for k, v in tokens.items() if v["client_id"] == token.client_id]:
                del tokens[key]
        self._save()

    def _issue(self, client_id: str) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(time.time())
        common = {"client_id": client_id, "scopes": [SCOPE], "resource": self.resource}
        self._access[_digest(access)] = {**common, "expires_at": now + ACCESS_SECONDS}
        self._refresh[_digest(refresh)] = {**common, "expires_at": now + REFRESH_SECONDS}
        self._save()
        return OAuthToken(
            access_token=access,
            token_type="Bearer",
            expires_in=ACCESS_SECONDS,
            refresh_token=refresh,
            scope=SCOPE,
        )
