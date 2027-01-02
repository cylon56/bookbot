"""Hosted Streamable HTTP MCP server with persisted state key, RBAC, entity scoping, and Access JWT auth.

Used by ``bookbot mcp serve --http [--host HOST] [--port PORT] [--path /mcp]``.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import os
import secrets
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from bookbot import ops
from bookbot.auth.access import ACCESS_JWT_HEADER, AccessConfigError, AccessError, AccessVerifier
from bookbot.auth.users import User, UserDirectory
from bookbot.config import ConfigError
from bookbot.generated import ignored_folder
from bookbot.mcp import auth
from bookbot.mcp.confirm import QUESTION_TTL
from bookbot.mcp.server import (
    NO_TOKEN,
    StartError,
    _active_caller,
    _message,
    build_server,
    check_kinds,
    repo_root,
    settings_for,
)
from bookbot.security import redact

STATE_KEY_ENV = "BOOKBOT_MCP_STATE_KEY"
STATE_KEY_FILE = "mcp_state.key"
HTTP_SURFACE = "mcp-http"

_TOKEN_ROLE_TO_USER_ROLE = {
    "owner": "owner",
    "bookkeeper": "bookkeeper",
    "reader": "viewer",
}

_ROLE_MCP_KINDS = {
    "owner": frozenset({"read", "dry-run", "draft", "confirm"}),
    "bookkeeper": frozenset({"read", "dry-run", "draft", "confirm"}),
    "cfo": frozenset({"read", "dry-run"}),
    "automation": frozenset({"read", "dry-run"}),
    "viewer": frozenset({"read"}),
}


def _decode_state_key(raw: str) -> bytes:
    """Decode a 32-byte secret key from 64 hex chars or base64/urlsafe-base64."""
    text = raw.strip()
    if len(text) == 64:
        try:
            key = bytes.fromhex(text)
            if len(key) == 32:
                return key
        except ValueError:
            pass
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        padded = text + ("=" * ((4 - len(text) % 4) % 4))
        with contextlib.suppress(binascii.Error, ValueError):
            key = decoder(padded)
            if len(key) == 32:
                return key
    raise StartError(f"{STATE_KEY_ENV} must decode to exactly 32 bytes (64 hex chars or base64)")


def load_or_create_state_key(state_dir: Path, environ: Mapping[str, str] | None = None) -> bytes:
    """Load the 32-byte ``RequestStateSecurity`` key from env or ``<state_dir>/mcp_state.key`` (mode 0600)."""
    env = os.environ if environ is None else environ
    env_val = (env.get(STATE_KEY_ENV) or "").strip()
    if env_val:
        return _decode_state_key(env_val)

    folder = ignored_folder(state_dir)
    key_path = folder / STATE_KEY_FILE
    if key_path.is_symlink():
        raise StartError(f"{key_path} must not be a symlink")
    if key_path.exists():
        data = key_path.read_bytes()
        if len(data) == 32:
            return data
        text = data.decode("ascii", errors="ignore").strip()
        if len(text) == 64:
            with contextlib.suppress(ValueError):
                return bytes.fromhex(text)
        raise StartError(f"{key_path} does not hold a valid 32-byte key")

    key = secrets.token_bytes(32)
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return load_or_create_state_key(state_dir, environ={})
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            key_path.unlink(missing_ok=True)
        raise
    with contextlib.suppress(OSError):
        os.chmod(key_path, 0o600)
    return key


@dataclass
class HttpCaller:
    """Authenticated per-request caller for the hosted Streamable HTTP MCP server."""

    settings: auth.McpSettings
    identity: str
    roles: frozenset[str]
    entities: frozenset[str]
    token: auth.Token | None = None
    allowed_kinds_override: frozenset[str] | None = None

    @property
    def token_id(self) -> str:
        if self.token is not None:
            return self.token.id
        return self.identity or NO_TOKEN

    @property
    def all_entities(self) -> bool:
        return "*" in self.entities

    @property
    def is_owner(self) -> bool:
        return "owner" in self.roles

    def allows_book(self, book_id: str) -> bool:
        return bool(book_id) and (self.all_entities or book_id in self.entities)

    def allows_kind(self, kind: str) -> bool:
        if self.allowed_kinds_override is not None:
            return kind in self.allowed_kinds_override
        return any(kind in _ROLE_MCP_KINDS.get(r, frozenset()) for r in self.roles)

    def check(self) -> None:
        if self.token is not None and auth.is_revoked_in_db(self.settings, self.token.id):
            raise auth.AuthError("token revoked")


@dataclass
class UnauthenticatedCaller:
    """Fail-closed fallback caller used on the HTTP MCP surface when ``_active_caller`` is unset."""

    settings: auth.McpSettings
    token: auth.Token | None = None

    @property
    def token_id(self) -> str:
        return ""

    @property
    def all_entities(self) -> bool:
        return False

    @property
    def is_owner(self) -> bool:
        return False

    def allows_book(self, book_id: str) -> bool:
        return False

    def allows_kind(self, kind: str) -> bool:
        return False

    def check(self) -> None:
        raise auth.AuthError("unauthenticated HTTP MCP request")


def _bind_http_principal(_ctx: Any) -> str | None:
    cur = _active_caller.get()
    if cur is None:
        return None
    identity = getattr(cur, "identity", "") or ""
    token_id = getattr(cur, "token_id", "") or ""
    if not identity and not token_id:
        return None
    return f"{identity}:{token_id}"


def _header(scope: Mapping[str, Any], name: bytes) -> str:
    target = name.lower()
    for key, value in scope.get("headers") or ():
        if key.lower() == target:
            return value.decode("latin-1", "replace").strip()
    return ""


def _bearer_token(scope: Mapping[str, Any]) -> str:
    auth_header = _header(scope, b"authorization")
    if not auth_header:
        return ""
    scheme, _, token = auth_header.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return token.strip()


async def _send_json_error(send, status: int, code: str, message: str) -> None:
    body = json.dumps({"ok": False, "code": code, "error": redact(message)}).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class McpAuthMiddleware:
    """ASGI authentication middleware for the hosted Streamable HTTP MCP endpoint."""

    def __init__(
        self,
        app: Any,
        *,
        settings: auth.McpSettings,
        mode: str,
        require_token: bool,
        verifier: AccessVerifier | None = None,
        users: UserDirectory | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        self.mode = mode
        self.require_token = require_token
        self.verifier = verifier
        self.users = users

    def authenticate_scope(self, scope: Mapping[str, Any]) -> HttpCaller:
        if self.mode == "cloudflare-access":
            assert self.verifier is not None and self.users is not None
            assertion = _header(scope, ACCESS_JWT_HEADER.encode("ascii"))
            if not assertion:
                raise AccessError("missing Cloudflare Access assertion")
            _claims, user = self.verifier.authenticate(assertion, self.users)
            token_obj: auth.Token | None = None
            raw_bearer = _bearer_token(scope)
            if raw_bearer:
                token_obj = auth.verify(self.settings, raw_bearer)
                user_kinds = frozenset().union(*(_ROLE_MCP_KINDS.get(r, frozenset()) for r in user.roles))
                token_role = _TOKEN_ROLE_TO_USER_ROLE.get(token_obj.role, "viewer")
                tok_kinds = _ROLE_MCP_KINDS.get(token_role, frozenset())
                return HttpCaller(
                    settings=self.settings,
                    identity=user.identity,
                    roles=user.roles,
                    entities=user.entities,
                    token=token_obj,
                    allowed_kinds_override=user_kinds & tok_kinds,
                )
            return self._caller_from_user(user)

        raw_bearer = _bearer_token(scope)
        if not raw_bearer:
            if self.require_token:
                raise auth.AuthError("missing bearer token")
            return HttpCaller(
                settings=self.settings,
                identity="local",
                roles=frozenset({"owner"}),
                entities=frozenset({"*"}),
            )
        token_obj = auth.verify(self.settings, raw_bearer)
        mapped_role = _TOKEN_ROLE_TO_USER_ROLE.get(token_obj.role, "viewer")
        return HttpCaller(
            settings=self.settings,
            identity=token_obj.name or token_obj.id,
            roles=frozenset({mapped_role}),
            entities=frozenset({"*"}),
            token=token_obj,
        )

    def _caller_from_user(self, user: User) -> HttpCaller:
        return HttpCaller(
            settings=self.settings,
            identity=user.identity,
            roles=user.roles,
            entities=user.entities,
        )

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        try:
            caller = self.authenticate_scope(scope)
        except AccessError as e:
            msg = str(e)
            status = 403 if "not authorized" in msg else 401
            auth.audit(self.settings, token_id="", surface=HTTP_SURFACE, tool="login", args={}, ok=False,
                       status="refused", error=redact(msg))
            await _send_json_error(send, status, "unauthorized" if status == 401 else "forbidden", msg)
            return
        except auth.AuthError as e:
            msg = str(e)
            auth.audit(self.settings, token_id="", surface=HTTP_SURFACE, tool="login", args={}, ok=False,
                       status="refused", error=redact(msg))
            await _send_json_error(send, 401, "unauthorized", msg)
            return

        from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
        from mcp.server.auth.provider import AccessToken

        issuer = self.verifier.issuer if self.verifier is not None else "bookbot-local"
        auth_user = AuthenticatedUser(
            AccessToken(
                token=caller.token_id,
                client_id=caller.token_id,
                scopes=sorted(caller.roles),
                subject=caller.identity,
                claims={"iss": issuer},
            )
        )
        authed_scope = {**scope, "user": auth_user}
        reset = _active_caller.set(caller)
        try:
            await self.app(authed_scope, receive, send)
        finally:
            _active_caller.reset(reset)


def _transport_security(bind_host: str, port: int, public_origin: str):
    from mcp.server.transport_security import TransportSecuritySettings

    allowed_hosts: list[str] = [bind_host, f"{bind_host}:{port}"]
    if bind_host in ("127.0.0.1", "localhost"):
        for h in ("127.0.0.1", "localhost"):
            allowed_hosts.extend([h, f"{h}:{port}", f"{h}:*"])
    allowed_origins: list[str] = [f"http://{bind_host}:{port}", f"https://{bind_host}:{port}"]
    if public_origin:
        origin = public_origin.strip().rstrip("/")
        parsed = urlsplit(origin)
        if parsed.netloc:
            allowed_hosts.append(parsed.netloc)
            if parsed.hostname:
                allowed_hosts.append(parsed.hostname)
        allowed_origins.append(origin)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(dict.fromkeys(allowed_hosts)),
        allowed_origins=list(dict.fromkeys(allowed_origins)),
    )


def build_http_app(
    root: str | Path | None = None,
    *,
    read_only: bool = False,
    host: str | None = None,
    port: int = 8080,
    path: str = "/mcp",
    environ: Mapping[str, str] | None = None,
    verifier: AccessVerifier | None = None,
    users: UserDirectory | None = None,
    registry: Mapping[str, ops.Op] | None = None,
) -> tuple[McpAuthMiddleware, str, int, Any]:
    """Build the hosted Streamable HTTP MCP ASGI app.

    Returns ``(asgi_app, bind_host, port, mcp_server)``.
    """
    folder = repo_root(root)
    books, settings = settings_for(folder)
    mode = books.hosting.mode
    bind_host = (host or books.hosting.bind_host or "127.0.0.1").strip()
    if mode == "local" and bind_host not in ("127.0.0.1", "localhost", "::1"):
        raise StartError(f"local MCP HTTP mode must bind to loopback, not {bind_host!r}")

    from mcp.server.request_state import RequestStateSecurity

    state_key = load_or_create_state_key(folder / books.names.lock_dir, environ)
    state_security = RequestStateSecurity(keys=[state_key], ttl=QUESTION_TTL, bind_principal=_bind_http_principal)

    access_verifier: AccessVerifier | None = None
    user_dir: UserDirectory | None = None
    if mode == "cloudflare-access":
        access_verifier = verifier or AccessVerifier(books.hosting.access, surface="mcp")  # type: ignore[arg-type]
        if users is not None:
            user_dir = users
        else:
            if not books.hosting.users_file:
                raise AccessConfigError("hosting.users_file is required in cloudflare-access mode")
            users_path = Path(books.hosting.users_file)
            if not users_path.is_absolute():
                users_path = folder / users_path
            user_dir = UserDirectory.from_file(users_path, known_books=books.books.keys())

    # Fail-closed fallback caller; McpAuthMiddleware always sets _active_caller per HTTP request.
    fallback = UnauthenticatedCaller(settings)
    server = build_server(
        folder,
        fallback,  # type: ignore[arg-type]
        read_only=read_only,
        registry=registry,
        request_state_security=state_security,
        surface=HTTP_SURFACE,
    )
    asyncio.run(check_kinds(server, read_only))

    security = _transport_security(bind_host, port, books.hosting.public_mcp_origin)
    starlette_app = server.streamable_http_app(
        streamable_http_path=path,
        transport_security=security,
        host=bind_host,
    )
    wrapped = McpAuthMiddleware(
        starlette_app,
        settings=settings,
        mode=mode,
        require_token=books.mcp.require_token if books.mcp else True,
        verifier=access_verifier,
        users=user_dir,
    )
    return wrapped, bind_host, port, server


def serve_http(
    root: str | Path | None = None,
    *,
    read_only: bool = False,
    host: str | None = None,
    port: int = 8080,
    path: str = "/mcp",
    environ: Mapping[str, str] | None = None,
) -> int:
    """Start the hosted Streamable HTTP MCP server with uvicorn."""
    try:
        app, bind_host, bind_port, _server = build_http_app(
            root,
            read_only=read_only,
            host=host,
            port=port,
            path=path,
            environ=environ,
        )
    except (StartError, ConfigError, AccessConfigError, ImportError, OSError, ValueError) as e:
        print(f"bookbot MCP HTTP: refusing to start: {redact(_message(e))}", file=sys.stderr)
        return 1
    try:
        import uvicorn
    except ImportError as e:
        print(f"bookbot MCP HTTP: uvicorn is required to serve HTTP ({e})", file=sys.stderr)
        return 1
    print(f"bookbot MCP: serving {path} on http://{bind_host}:{bind_port}{path}", file=sys.stderr)
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="warning")
    return 0
