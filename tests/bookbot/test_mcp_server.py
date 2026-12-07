"""The MCP server (`bookbot mcp serve`), end to end through the client of the MCP SDK.

Most tests connect in memory. The client asks for protocol 2025-11-25 (mode="legacy"), where the server can ask the
person in the middle of a call. One test shows that a 2026-07-28 session, which has no such back-channel, gets a
refusal. The tests at the end start the server as a process on stdio (marker `subprocess`).
"""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer
from mcp.types import ElicitResult

from bookbot.mcp import auth
from bookbot.mcp.cli import main as mcp_cli
from bookbot.mcp.server import (
    KIND_KEY,
    TOKEN_ENV,
    Registrar,
    StartError,
    build_server,
    check_kinds,
    login,
    serve,
    settings_for,
)

TOUCH = "open('touched.txt', 'w').write('x')"


def make_repo(folder: Path, require_token: bool = True, task: str = "touch") -> Path:
    """A repo with one task that writes a file (a harmless write for task.run) and an `mcp:` section."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "books.yaml").write_text(textwrap.dedent(f"""\
        owner: {{name: Test Owner, email: owner@example.com}}
        mcp:
          token_prefix: bbt
          tokens_file: config/mcp-tokens.yaml
          audit_db: .bookbot/mcp.db
          require_token: {str(require_token).lower()}
        tasks:
          - id: {task}
            help: Write touched.txt.
            writes: true
            run: [{json.dumps(sys.executable)}, "-c", {json.dumps(TOUCH)}]
        books: {{}}
        """))
    return folder


@pytest.fixture
def repo(tmp_path):
    root = make_repo(tmp_path / "repo")
    _, settings = settings_for(root)
    _, token = auth.mint(settings, "laptop", days=5)
    return root, settings, token


def server_for(repo, read_only=False):
    root, settings, token = repo
    server = build_server(root, login(settings, token), read_only)
    asyncio.run(check_kinds(server, read_only))
    return server


def run(coro):
    return asyncio.run(coro)


async def call(server, tool, args=None, answer=None, mode="legacy"):
    """Call a tool. answer: what the person types when the server asks (None: the client cannot ask)."""
    asked = []

    async def elicit(ctx, params):
        asked.append(params.message)
        if answer == "decline":
            return ElicitResult(action="decline")
        return ElicitResult(action="accept", content={"confirm": answer})

    async with Client(server, mode=mode, elicitation_callback=elicit if answer is not None else None) as c:
        result = await c.call_tool(tool, args or {})
    return result, asked


def text(result) -> str:
    return result.content[0].text


def data(result) -> dict:
    """The JSON result of a tool (the SDK gives a dict result as JSON text)."""
    assert not result.is_error, text(result)
    return result.structured_content or json.loads(text(result))


def audit_rows(settings):
    db = sqlite3.connect(settings.audit_db)
    try:
        return db.execute("SELECT who, token_id, surface, tool, ok, error, detail FROM mcp_audit ORDER BY id").fetchall()
    finally:
        db.close()


# Tools and kinds


def test_each_tool_has_a_kind_and_no_tool_takes_root_or_trigger(repo):
    server = server_for(repo)

    async def tools():
        async with Client(server, mode="legacy") as c:
            return (await c.list_tools()).tools

    listed = {t.name: t for t in run(tools())}
    assert {"task_list", "task_run", "pipeline_run", "books_list", "whoami"} <= set(listed)
    for t in listed.values():
        assert t.meta[KIND_KEY] in ("read", "confirm"), t.name
        assert not {"root", "trigger"} & set(t.input_schema.get("properties", {})), t.name
        assert t.annotations.read_only_hint is (t.meta[KIND_KEY] == "read")
    assert listed["task_run"].meta[KIND_KEY] == "confirm" and "type RUN" in listed["task_run"].description
    assert listed["task_list"].meta[KIND_KEY] == "read"


def test_read_tools_work(repo):
    result, _ = run(call(server_for(repo), "task_list"))
    assert not result.is_error
    assert [t["id"] for t in data(result)["tasks"]] == ["touch"]
    who, _ = run(call(server_for(repo), "whoami"))
    assert data(who)["token_name"] == "laptop" and data(who)["tools"]["task_run"] == "confirm"


def test_the_caller_cannot_set_root_or_trigger(repo, tmp_path):
    """An extra `root` names another repo (with another task). The server ignores it: the root is fixed at start."""
    make_repo(tmp_path / "other", task="other-task")
    result, _ = run(call(server_for(repo), "task_list", {"root": str(tmp_path / "other")}))
    assert [t["id"] for t in data(result)["tasks"]] == ["touch"]
    result, _ = run(call(server_for(repo), "task_run", {"name": "other-task", "root": str(tmp_path / "other"),
                                                         "trigger": "cli"}))
    assert result.is_error and "no task 'other-task'" in text(result)


def test_a_server_with_a_tool_that_has_no_kind_does_not_start(repo):
    server = server_for(repo)
    server.add_tool(lambda: {"ok": True}, name="sneaky")
    with pytest.raises(StartError, match="sneaky"):
        run(check_kinds(server))
    with pytest.raises(StartError, match="no kind"):
        Registrar(MCPServer("x"), {}).add_tool(lambda: None, name="loose")


# Writes


def test_a_dry_run_asks_nobody_and_writes_nothing(repo):
    root = repo[0]
    result, asked = run(call(server_for(repo), "task_run", {"name": "touch"}, answer="RUN"))
    assert data(result)["ran"] is False and asked == []
    assert not (root / "touched.txt").exists()


def test_a_write_is_refused_when_the_client_cannot_ask(repo):
    root = repo[0]
    result, _ = run(call(server_for(repo), "task_run", {"name": "touch", "dry_run": False}))
    assert result.is_error and "cannot ask" in text(result) and "Nothing was written" in text(result)
    assert not (root / "touched.txt").exists()


def test_a_session_with_no_back_channel_is_refused(repo):
    """MCP 2026-07-28 carries a question in an InputRequiredResult. This server does not ask that way yet."""
    root = repo[0]
    result, asked = run(call(server_for(repo), "task_run", {"name": "touch", "dry_run": False}, answer="RUN",
                             mode="auto"))
    assert result.is_error and "no back-channel" in text(result) and asked == []
    assert not (root / "touched.txt").exists()


@pytest.mark.parametrize("answer", ["BOOK", "run", "decline"])
def test_a_wrong_word_or_a_decline_writes_nothing(repo, answer):
    root = repo[0]
    result, asked = run(call(server_for(repo), "task_run", {"name": "touch", "dry_run": False}, answer=answer))
    assert result.is_error and "Nothing was written" in text(result)
    assert len(asked) == 1 and "Type RUN to confirm" in asked[0] and "The dry run gave" in asked[0]
    assert not (root / "touched.txt").exists()


def test_the_right_word_writes(repo):
    root, settings, _ = repo
    result, asked = run(call(server_for(repo), "task_run", {"name": "touch", "dry_run": False}, answer="RUN"))
    assert not result.is_error and data(result)["ran"] is True and len(asked) == 1
    assert (root / "touched.txt").read_text() == "x"
    last = audit_rows(settings)[-1]
    assert last[3:5] == ("task_run", 1) and json.loads(last[6]) == {"args": {"dry_run": False, "name": "touch"},
                                                                    "confirmed": "RUN"}


def test_read_only_mode_has_no_write_tools(repo):
    server = server_for(repo, read_only=True)

    async def go():
        async with Client(server, mode="legacy") as c:
            names = {t.name for t in (await c.list_tools()).tools}
            return names, await c.call_tool("task_run", {"name": "touch", "dry_run": False})

    names, result = run(go())
    assert "task_list" in names and not {"task_run", "pipeline_run", "pipeline_execute"} & names
    assert result.is_error and not (repo[0] / "touched.txt").exists()


# Audit


def test_each_call_is_in_the_audit_log_with_redacted_arguments(repo):
    _, settings, token = repo
    run(call(server_for(repo), "task_list"))
    run(call(server_for(repo), "task_run", {"name": f"password={token}"}))  # A secret in an argument.
    rows = audit_rows(settings)
    tools = [(r[3], r[4]) for r in rows]
    assert ("task_list", 1) in tools and ("task_run", 0) in tools and ("login", 1) in tools
    assert all(r[0] == "Test Owner <owner@example.com>" and r[2] == "mcp-stdio" for r in rows)
    whole = json.dumps(rows)
    assert token not in whole and token.split("_", 2)[2] not in whole and "password=***" in whole
    db = sqlite3.connect(settings.audit_db)
    with pytest.raises(sqlite3.DatabaseError, match="insert-only"):
        db.execute("DELETE FROM mcp_audit")
    db.close()


# Tokens


def test_a_bad_missing_or_reader_token_is_refused_and_logged(repo):
    _, settings, token = repo
    with pytest.raises(StartError, match="invalid token"):
        login(settings, token[:-2] + "xx")
    with pytest.raises(StartError, match="no token"):
        login(settings, "")
    _, reader = auth.mint(settings, "tablet", days=5, role="reader")
    with pytest.raises(StartError, match="owner tokens only"):
        login(settings, reader)
    refused = [r for r in audit_rows(settings) if r[3] == "login" and r[4] == 0]
    assert len(refused) == 3 and all(r[1] == "" for r in refused)


def test_no_token_only_when_books_yaml_says_so(tmp_path):
    root = make_repo(tmp_path / "open", require_token=False)
    books, settings = settings_for(root)
    caller = login(settings, None, books.mcp.require_token)
    assert caller.token is None and caller.token_id == "none"
    server = build_server(root, caller)
    result, _ = run(call(server, "task_list"))
    assert not result.is_error
    with pytest.raises(StartError, match="invalid token"):  # A token that is given is still checked.
        login(settings, "bbt_00000000_" + "x" * 43, books.mcp.require_token)


def test_a_revoked_token_stops_at_the_next_call(repo):
    _, settings, token = repo
    server = server_for(repo)
    assert not run(call(server, "task_list"))[0].is_error
    auth.revoke(settings, token.split("_")[1])
    result, _ = run(call(server, "task_list"))
    assert result.is_error and "revoked" in text(result)
    assert audit_rows(settings)[-1][3:5] == ("task_list", 0)


def test_serve_refuses_to_start_with_a_bad_token(repo, capsys):
    root = repo[0]
    assert serve(root, environ={TOKEN_ENV: "nope"}) == 1
    assert "refusing to start" in capsys.readouterr().err


def test_serve_needs_an_mcp_section(tmp_path, capsys):
    (tmp_path / "books.yaml").write_text("books: {}\n")
    assert serve(tmp_path, environ={}) == 1
    assert "needs an `owner:` and an `mcp:` section" in capsys.readouterr().err


# The token command


def test_token_mint_list_revoke(tmp_path, capsys):
    root = make_repo(tmp_path / "repo")
    assert mcp_cli(["token", "mint", "--name", "laptop", "--days", "3", "--root", str(root)]) == 0
    out = capsys.readouterr()
    token = out.out.strip()
    assert token.startswith("bbt_") and "\n" not in token and "shown one time" in out.err
    stored = (root / "config/mcp-tokens.yaml").read_text()
    assert token.split("_", 2)[2] not in stored and "role: owner" in stored
    _, settings = settings_for(root)
    assert auth.verify(settings, token).name == "laptop"
    assert mcp_cli(["token", "list", "--root", str(root)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["ok"] and listed["tokens"][0]["name"] == "laptop" and "secret_sha256" not in listed["tokens"][0]
    token_id = token.split("_")[1]
    assert mcp_cli(["token", "revoke", token_id, "--root", str(root)]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "id": token_id}
    assert mcp_cli(["token", "revoke", token_id, "--root", str(root)]) == 1
    capsys.readouterr()
    (tmp_path / "bare").mkdir()
    (tmp_path / "bare" / "books.yaml").write_text("books: {}\n")
    assert mcp_cli(["token", "list", "--root", str(tmp_path / "bare")]) == 2
    assert "mcp: section" in json.loads(capsys.readouterr().out)["error"]


# stdio, as a process


def _env(token: str) -> dict:
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "SYSTEMROOT", "TMPDIR", "LANG")}
    return keep | {TOKEN_ENV: token}


@pytest.mark.subprocess
def test_stdio_server_as_a_process(repo):
    root, settings, token = repo
    params = StdioServerParameters(command=sys.executable, args=["-m", "bookbot", "mcp", "serve", "--root", str(root)],
                                   env=_env(token))

    async def go():
        async with Client(params, mode="legacy") as c:
            names = {t.name for t in (await c.list_tools()).tools}
            return names, await c.call_tool("task_list", {})

    names, result = run(go())
    assert "task_run" in names and [t["id"] for t in data(result)["tasks"]] == ["touch"]
    assert ("task_list", 1) in [(r[3], r[4]) for r in audit_rows(settings)]


@pytest.mark.subprocess
def test_stdio_server_refuses_a_bad_token(repo):
    root = repo[0]
    done = subprocess.run([sys.executable, "-m", "bookbot.mcp.cli", "--root", str(root)], env=_env("bbt_x_y"),
                          check=False, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert done.returncode == 1 and done.stdout == "" and "refusing to start" in done.stderr
