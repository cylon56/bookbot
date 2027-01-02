"""Tests for hosted Streamable HTTP MCP, persisted state key, SQLite revocation, and role/entity scoping."""

from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
import stat
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client

from bookbot import config
from bookbot.auth import ACCESS_JWT_HEADER, AccessVerifier, UserDirectory
from bookbot.config import AccessConfig
from bookbot.mcp import auth
from bookbot.mcp.http_server import (
    STATE_KEY_ENV,
    STATE_KEY_FILE,
    HttpCaller,
    build_http_app,
    load_or_create_state_key,
)
from bookbot.mcp.server import _active_caller, settings_for


def _make_hosted_repo(tmp_path: Path):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    jwk.update({"kid": "m1", "use": "sig", "alg": "RS256"})
    jwks = {"keys": [jwk]}

    acme_dir = tmp_path / "books" / "acme"
    beta_dir = tmp_path / "books" / "beta"
    acme_dir.mkdir(parents=True)
    beta_dir.mkdir(parents=True)
    for folder, title in ((acme_dir, "Acme"), (beta_dir, "Beta")):
        (folder / "main.beancount").write_text(
            f'option "title" "{title}"\n'
            'option "operating_currency" "USD"\n'
            '2026-01-01 open Assets:Cash USD\n',
            encoding="utf-8",
        )
    users_file = tmp_path / "users.yaml"
    users_file.write_text(
        "users:\n"
        "  - email: alice@example.com\n"
        "    roles: [owner]\n"
        "    entities: ['*']\n"
        "  - email: bob@example.com\n"
        "    roles: [bookkeeper]\n"
        "    entities: [acme]\n"
        "  - email: carol@example.com\n"
        "    roles: [viewer]\n"
        "    entities: [acme]\n"
        "  - common_name: sync.example.com\n"
        "    roles: [automation]\n"
        "    entities: [acme]\n",
        encoding="utf-8",
    )
    (tmp_path / "books.yaml").write_text(
        "owner: {name: Alice, email: alice@example.com}\n"
        "mcp:\n"
        "  token_prefix: bbt\n"
        "  tokens_file: tokens.yaml\n"
        "  audit_db: .ingest/mcp.db\n"
        "  require_token: true\n"
        "hosting:\n"
        "  mode: cloudflare-access\n"
        "  public_mcp_origin: https://mcp.example.com\n"
        "  bind_host: 127.0.0.1\n"
        "  users_file: users.yaml\n"
        "  access:\n"
        "    team_domain: acme.cloudflareaccess.com\n"
        "    ui_aud: ui-aud-1\n"
        "    mcp_aud: mcp-aud-2\n"
        "books:\n"
        "  acme:\n"
        "    main: books/acme/main.beancount\n"
        "    ledger_dir: books/acme\n"
        "  beta:\n"
        "    main: books/beta/main.beancount\n"
        "    ledger_dir: books/beta\n",
        encoding="utf-8",
    )
    config._load.cache_clear()
    now = int(time.time())
    access = AccessConfig(team_domain="acme.cloudflareaccess.com", ui_aud="ui-aud-1", mcp_aud="mcp-aud-2")
    verifier = AccessVerifier(access, surface="mcp", fetch_jwks=lambda _u: jwks, clock=lambda: float(now))
    users = UserDirectory.from_file(users_file, known_books=["acme", "beta"])

    def sign(claims: dict, aud: str = "mcp-aud-2") -> str:
        return jwt.encode(
            {
                "sub": claims.get("email") or claims.get("common_name"),
                "iss": "https://acme.cloudflareaccess.com",
                "aud": aud,
                "iat": now - 5,
                "exp": now + 600,
                **claims,
            },
            priv,
            algorithm="RS256",
            headers={"kid": "m1"},
        )

    return tmp_path, verifier, users, sign


def test_persisted_state_key_file_and_env(tmp_path):
    state_dir = tmp_path / "state"
    k1 = load_or_create_state_key(state_dir, environ={})
    k2 = load_or_create_state_key(state_dir, environ={})
    assert len(k1) == 32 and k1 == k2
    key_file = state_dir / STATE_KEY_FILE
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600

    hex_key = "ab" * 32
    k_env = load_or_create_state_key(state_dir, environ={STATE_KEY_ENV: hex_key})
    assert k_env == bytes.fromhex(hex_key)

    with pytest.raises(Exception, match="32 bytes"):
        load_or_create_state_key(state_dir, environ={STATE_KEY_ENV: "tooshort"})


def test_sqlite_token_revocation_takes_effect_immediately(tmp_path):
    s = auth.McpSettings(
        prefix="bbt",
        tokens_path=tmp_path / "tokens.yaml",
        audit_db=tmp_path / "mcp.db",
        owner="Alice <alice@example.com>",
    )
    tid, tok = auth.mint(s, "ci-runner", days=5)
    assert auth.verify(s, tok).id == tid
    assert not auth.is_revoked_in_db(s, tid)

    auth.revoke_in_db(s, tid, reason="compromised")
    assert auth.is_revoked_in_db(s, tid)
    assert auth.list_db_revocations(s)[0]["token_id"] == tid
    with pytest.raises(auth.AuthError, match="revoked"):
        auth.verify(s, tok)


def test_http_mcp_auth_middleware_and_role_entity_scoping(tmp_path):
    root, verifier, users, sign = _make_hosted_repo(tmp_path)
    asgi_app, _host, _port, server = build_http_app(root, verifier=verifier, users=users)
    _, settings = settings_for(root)

    # Direct scope auth checks: missing assertion, wrong aud, valid email, valid service token.
    with pytest.raises(Exception, match="missing Cloudflare Access assertion"):
        asgi_app.authenticate_scope({"type": "http", "headers": []})

    with pytest.raises(Exception, match="audience"):
        bad_tok = sign({"email": "alice@example.com"}, aud="ui-aud-1")
        asgi_app.authenticate_scope({
            "type": "http",
            "headers": [(ACCESS_JWT_HEADER.lower().encode("ascii"), bad_tok.encode("ascii"))],
        })

    svc_tok = sign({"common_name": "sync.example.com"})
    svc_caller = asgi_app.authenticate_scope({
        "type": "http",
        "headers": [(ACCESS_JWT_HEADER.lower().encode("ascii"), svc_tok.encode("ascii"))],
    })
    assert svc_caller.identity == "sync.example.com"
    assert svc_caller.allows_book("acme") and not svc_caller.allows_book("beta")
    assert svc_caller.allows_kind("dry-run") and not svc_caller.allows_kind("confirm")

    # Revoked bearer token combined with valid Access JWT fails closed.
    tid, tok = auth.mint(settings, "bob-laptop", days=5, role="reader")
    auth.revoke_in_db(settings, tid, reason="lost")
    bob_tok = sign({"email": "bob@example.com"})
    with pytest.raises(auth.AuthError, match="revoked"):
        asgi_app.authenticate_scope({
            "type": "http",
            "headers": [
                (ACCESS_JWT_HEADER.lower().encode("ascii"), bob_tok.encode("ascii")),
                (b"authorization", f"Bearer {tok}".encode("ascii")),
            ],
        })

    # Active reader bearer token narrows bookkeeper Bob down to read-only.
    _tid2, reader_tok = auth.mint(settings, "bob-reader", days=5, role="reader")
    narrowed = asgi_app.authenticate_scope({
        "type": "http",
        "headers": [
            (ACCESS_JWT_HEADER.lower().encode("ascii"), bob_tok.encode("ascii")),
            (b"authorization", f"Bearer {reader_tok}".encode("ascii")),
        ],
    })
    assert narrowed.allows_kind("read") and not narrowed.allows_kind("dry-run")

    # End-to-end tool calls verifying entity + role scoping with _active_caller.
    async def exercise():
        async with Client(server, mode="legacy") as client:
            viewer = HttpCaller(settings, "carol@example.com", frozenset({"viewer"}), frozenset({"acme"}))
            tok_reset = _active_caller.set(viewer)
            try:
                bl = await client.call_tool("books_list", {})
                assert not bl.is_error
                books_data = bl.structured_content or json.loads(bl.content[0].text)
                assert [b["id"] for b in books_data["books"]] == ["acme"]

                denied_beta = await client.call_tool("periods_list", {"book": "beta"})
                assert denied_beta.is_error and "not authorized" in denied_beta.content[0].text

                denied_dry = await client.call_tool("accounts_add", {
                    "book": "acme",
                    "account": "Expenses:Test",
                    "open_date": "2026-01-01",
                    "dry_run": True,
                })
                assert denied_dry.is_error and "not permitted" in denied_dry.content[0].text

                # Narrowed check_all only checks acme (no beta).
                chk = await client.call_tool("check_all", {"commands": False})
                assert not chk.is_error
                chk_data = chk.structured_content or json.loads(chk.content[0].text)
                assert {r["book"] for r in chk_data["results"]} == {"acme"}
            finally:
                _active_caller.reset(tok_reset)

    asyncio.run(exercise())


def test_http_mcp_rejects_unauthenticated_http_request(tmp_path):
    uvicorn = pytest.importorskip("uvicorn")
    root, verifier, users, _sign = _make_hosted_repo(tmp_path)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    asgi_app, host, bind_port, _server = build_http_app(
        root, port=port, verifier=verifier, users=users
    )
    cfg = uvicorn.Config(asgi_app, host=host, port=bind_port, log_level="critical")
    srv = uvicorn.Server(cfg)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5.0
        while not srv.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert srv.started
        req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", method="POST", data=b"{}")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 401
    finally:
        srv.should_exit = True
        thread.join(timeout=5)


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_pre_preview_authz_blocks_unauthorized_book_and_viewer(tmp_path, monkeypatch, mode):
    from bookbot.mcp import tools as mcp_tools

    root, verifier, users, _sign = _make_hosted_repo(tmp_path)
    _asgi_app, _host, _port, server = build_http_app(root, verifier=verifier, users=users)
    _, settings = settings_for(root)

    dry_runs = 0
    real_preview = mcp_tools.dry_run_preview

    def spy_preview(*args, **kwargs):
        nonlocal dry_runs
        dry_runs += 1
        return real_preview(*args, **kwargs)

    monkeypatch.setattr(mcp_tools, "dry_run_preview", spy_preview)

    elicit_calls = 0

    async def elicit(_ctx, _params):
        nonlocal elicit_calls
        elicit_calls += 1
        from mcp.types import ElicitResult

        return ElicitResult(action="accept", content={"confirm": "ADD"})

    def audit_asked_count() -> int:
        if not settings.audit_db.is_file():
            return 0
        con = sqlite3.connect(f"{settings.audit_db.resolve().as_uri()}?mode=ro", uri=True)
        try:
            return con.execute("SELECT COUNT(*) FROM mcp_audit WHERE status='asked'").fetchone()[0]
        finally:
            con.close()

    async def exercise():
        async with Client(server, mode=mode, elicitation_callback=elicit) as client:
            # Bookkeeper Bob scoped to acme tries to write beta with dry_run=False.
            bob = HttpCaller(settings, "bob@example.com", frozenset({"bookkeeper"}), frozenset({"acme"}))
            reset = _active_caller.set(bob)
            try:
                args = {
                    "book": "beta",
                    "account": "Expenses:Test",
                    "open_date": "2026-01-01",
                    "dry_run": False,
                }
                res = await client.call_tool("accounts_add", args)
                assert res.is_error
                assert "not authorized" in res.content[0].text
                if mode == "2026-07-28":
                    raw = await client.session.call_tool("accounts_add", args, allow_input_required=True)
                    assert not getattr(raw, "input_required", None)
                    assert getattr(raw, "is_error", False)
            finally:
                _active_caller.reset(reset)

            # Viewer Carol tries to write acme with dry_run=False.
            carol = HttpCaller(settings, "carol@example.com", frozenset({"viewer"}), frozenset({"acme"}))
            reset = _active_caller.set(carol)
            try:
                args = {
                    "book": "acme",
                    "account": "Expenses:Test",
                    "open_date": "2026-01-01",
                    "dry_run": False,
                }
                res = await client.call_tool("accounts_add", args)
                assert res.is_error
                assert "not permitted" in res.content[0].text
                if mode == "2026-07-28":
                    raw = await client.session.call_tool("accounts_add", args, allow_input_required=True)
                    assert not getattr(raw, "input_required", None)
                    assert getattr(raw, "is_error", False)
            finally:
                _active_caller.reset(reset)

    asyncio.run(exercise())
    assert dry_runs == 0
    assert elicit_calls == 0
    assert audit_asked_count() == 0


def test_check_all_scoped_forces_commands_false_and_strips_token_warnings(tmp_path):
    import sys as _sys

    root, verifier, users, _sign = _make_hosted_repo(tmp_path)
    marker = root / "repo_check_ran.txt"
    books_yaml = (root / "books.yaml").read_text(encoding="utf-8")
    check_block = (
        "checks:\n"
        "  - id: repo_wide_marker\n"
        f'    run: ["{_sys.executable}", "-c", "from pathlib import Path; Path({str(marker)!r}).write_text(\'ran\', encoding=\'utf-8\')"]\n'
        "    books: []\n"
    )
    (root / "books.yaml").write_text(books_yaml + check_block, encoding="utf-8")
    config._load.cache_clear()

    _, settings = settings_for(root)
    auth.mint(settings, "expiring-laptop", days=5, role="owner")

    _asgi_app, _host, _port, server = build_http_app(root, verifier=verifier, users=users)

    async def exercise():
        async with Client(server, mode="legacy") as client:
            for caller in (
                HttpCaller(settings, "carol@example.com", frozenset({"viewer"}), frozenset({"acme"})),
                HttpCaller(settings, "bob@example.com", frozenset({"bookkeeper"}), frozenset({"acme"})),
            ):
                reset = _active_caller.set(caller)
                try:
                    # Omit `commands` (defaults to True) and `books` (defaults to all).
                    chk = await client.call_tool("check_all", {})
                    assert not chk.is_error
                    data = chk.structured_content or json.loads(chk.content[0].text)
                    assert {r["book"] for r in data["results"]} == {"acme"}
                    assert all(r["check"] != "repo_wide_marker" for r in data["results"])
                    assert not any("MCP token" in w for w in data.get("warnings", []))
                finally:
                    _active_caller.reset(reset)
            assert not marker.exists()

            # Owner with all entities still runs the repo-wide check and sees token warnings.
            alice = HttpCaller(settings, "alice@example.com", frozenset({"owner"}), frozenset({"*"}))
            reset = _active_caller.set(alice)
            try:
                chk = await client.call_tool("check_all", {})
                assert not chk.is_error
                data = chk.structured_content or json.loads(chk.content[0].text)
                assert any(r["check"] == "repo_wide_marker" for r in data["results"])
                assert any("MCP token" in w for w in data.get("warnings", []))
            finally:
                _active_caller.reset(reset)
            assert marker.exists()

    asyncio.run(exercise())


def test_sqlite_revocation_hash_path_and_corrupt_db_fail_closed(tmp_path):
    hash_dir = tmp_path / "dir#with#hash"
    hash_db = hash_dir / "mcp#audit.db"
    s = auth.McpSettings(
        prefix="bbt",
        tokens_path=tmp_path / "tokens.yaml",
        audit_db=hash_db,
        owner="Alice <alice@example.com>",
    )
    tid, tok = auth.mint(s, "device", days=5)
    auth.revoke_in_db(s, tid, reason="hash-path-test")
    assert auth.is_revoked_in_db(s, tid) is True
    assert auth.list_db_revocations(s)[0]["token_id"] == tid
    with pytest.raises(auth.AuthError, match="revoked"):
        auth.verify(s, tok)

    # Corrupt database fails closed with AuthError instead of returning False.
    corrupt_db = tmp_path / "corrupt#db.sqlite"
    corrupt_db.write_bytes(b"not a valid sqlite database file")
    s_bad = auth.McpSettings(
        prefix="bbt",
        tokens_path=s.tokens_path,
        audit_db=corrupt_db,
        owner="Alice <alice@example.com>",
    )
    with pytest.raises(auth.AuthError, match="revocation database"):
        auth.is_revoked_in_db(s_bad, tid)
    with pytest.raises(auth.AuthError, match="revocation database"):
        auth.verify(s_bad, tok)


def test_http_mcp_unset_active_caller_fails_closed(tmp_path):
    root, verifier, users, _sign = _make_hosted_repo(tmp_path)
    _asgi_app, _host, _port, server = build_http_app(root, verifier=verifier, users=users)

    async def exercise():
        async with Client(server, mode="legacy") as client:
            assert _active_caller.get() is None
            res = await client.call_tool("books_list", {})
            assert res.is_error and "unauthenticated" in res.content[0].text.lower()

            res_write = await client.call_tool("accounts_add", {
                "book": "acme",
                "account": "Expenses:Test",
                "open_date": "2026-01-01",
                "dry_run": False,
            })
            assert res_write.is_error and "unauthenticated" in res_write.content[0].text.lower()

    asyncio.run(exercise())


def test_http_mcp_session_ownership_enforced(tmp_path):
    uvicorn = pytest.importorskip("uvicorn")
    root, verifier, users, sign = _make_hosted_repo(tmp_path)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    asgi_app, host, bind_port, _server = build_http_app(
        root, port=port, verifier=verifier, users=users
    )
    cfg = uvicorn.Config(asgi_app, host=host, port=bind_port, log_level="critical")
    srv = uvicorn.Server(cfg)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5.0
        while not srv.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert srv.started

        url = f"http://127.0.0.1:{port}/mcp"
        alice_jwt = sign({"email": "alice@example.com"})
        bob_jwt = sign({"email": "bob@example.com"})

        init_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        }).encode("utf-8")
        init_req = urllib.request.Request(
            url,
            method="POST",
            data=init_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Mcp-Protocol-Version": "2025-11-25",
                ACCESS_JWT_HEADER: alice_jwt,
            },
        )
        with urllib.request.urlopen(init_req, timeout=5) as resp:
            assert resp.status == 200
            session_id = resp.headers.get("Mcp-Session-Id")
            assert session_id
            resp.read()

        list_body = json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        }).encode("utf-8")

        # Bob trying to use Alice's session ID MUST get 404.
        bob_req = urllib.request.Request(
            url,
            method="POST",
            data=list_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Mcp-Protocol-Version": "2025-11-25",
                "Mcp-Session-Id": session_id,
                ACCESS_JWT_HEADER: bob_jwt,
            },
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(bob_req, timeout=5)
        assert exc.value.code == 404

        # Alice using her own session ID succeeds.
        alice_req = urllib.request.Request(
            url,
            method="POST",
            data=list_body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Mcp-Protocol-Version": "2025-11-25",
                "Mcp-Session-Id": session_id,
                ACCESS_JWT_HEADER: alice_jwt,
            },
        )
        with urllib.request.urlopen(alice_req, timeout=5) as resp:
            assert resp.status in (200, 202)
            resp.read()
    finally:
        srv.should_exit = True
        thread.join(timeout=5)
