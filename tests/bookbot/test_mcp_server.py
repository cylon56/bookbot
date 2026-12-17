"""The MCP server (`bookbot mcp serve`), end to end through the client of the MCP SDK.

Most tests connect in memory. The tests of writes run with each protocol family: 2025-11-25 (mode="legacy"), where
the server asks the person in the middle of the call, and 2026-07-28, where the question comes in an
InputRequiredResult and the client calls again with the answer. Some tests drive those rounds by hand, to send an
answer again, a changed dry run, or a request_state that the server did not make. The tests at the end start the
server as a process on stdio (marker `subprocess`).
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
from mcp.shared.exceptions import MCPError
from mcp.types import ElicitResult, InputRequiredResult

from bookbot import config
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

TOUCH = "open('touched.txt', 'a').write('x')"  # One x for each run: a second write shows.
MODES = ["legacy", "2026-07-28"]  # Asks in the middle of the call / asks in an InputRequiredResult.
MODERN = "2026-07-28"
WRITE = {"name": "touch", "dry_run": False}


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


async def call(server, tool, args=None, answer=None, mode="legacy", before_answer=None):
    """Call a tool. answer: what the person types when the server asks, or "decline" or "cancel" (None: the client
    cannot ask). before_answer: a function that runs when the question is shown, before the answer."""
    asked = []

    async def elicit(ctx, params):
        asked.append(params.message)
        if before_answer:
            before_answer()
        if answer in ("decline", "cancel"):
            return ElicitResult(action=answer)
        return ElicitResult(action="accept", content={"confirm": answer})

    async with Client(server, mode=mode, elicitation_callback=elicit if answer is not None else None) as c:
        result = await c.call_tool(tool, args or {})
    return result, asked


def reply(question: InputRequiredResult, action: str = "accept", word: str = "RUN") -> dict:
    """The input_responses that answer the one question of an InputRequiredResult."""
    (key,) = question.input_requests
    return {key: ElicitResult(action=action, content={"confirm": word} if action == "accept" else None)}


def message(question: InputRequiredResult) -> str:
    (request,) = question.input_requests.values()
    return request.params.message


async def never(ctx, params):  # The client can ask, but in these tests the test answers by hand.
    raise AssertionError("a test that drives the rounds by hand answers by itself")


def by_hand(server):
    """A 2026-07-28 client whose rounds the test drives: c.session.call_tool(..., allow_input_required=True)."""
    return Client(server, mode=MODERN, elicitation_callback=never)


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


@pytest.mark.parametrize("mode", MODES)
def test_a_dry_run_asks_nobody_and_writes_nothing(repo, mode):
    root = repo[0]
    result, asked = run(call(server_for(repo), "task_run", {"name": "touch"}, answer="RUN", mode=mode))
    assert data(result)["ran"] is False and asked == []
    assert not (root / "touched.txt").exists()


@pytest.mark.parametrize("mode", MODES)
def test_a_write_is_refused_when_the_client_cannot_ask(repo, mode):
    root, settings, _ = repo
    result, _ = run(call(server_for(repo), "task_run", WRITE, mode=mode))
    assert result.is_error and "cannot ask" in text(result) and "Nothing was written" in text(result)
    assert "The command for this call, in a terminal in the books folder: bookbot task.run --json " in text(result)
    assert text(result).rstrip().endswith("--no-dry-run")
    assert not (root / "touched.txt").exists()
    assert audit_rows(settings)[-1][3:5] == ("task_run", 0)


@pytest.mark.parametrize("mode", MODES)
def test_on_windows_the_refusal_names_the_inputs_and_holds_no_value(repo, mode, monkeypatch):
    from types import SimpleNamespace

    from bookbot.mcp import tools

    monkeypatch.setattr(tools, "sys", SimpleNamespace(platform="win32"))
    result, _ = run(call(server_for(repo), "task_run", WRITE, mode=mode))
    assert result.is_error and "bookbot task.run --no-dry-run (with the same inputs as this call: name;" in text(result)
    assert "--json" not in text(result) and "touch" not in text(result).split("The command for this call")[1]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("answer", ["BOOK", "run", "decline", "cancel"])
def test_a_wrong_word_a_decline_or_a_cancel_writes_nothing(repo, answer, mode):
    root, settings, _ = repo
    result, asked = run(call(server_for(repo), "task_run", WRITE, answer=answer, mode=mode))
    assert result.is_error and "Nothing was written" in text(result)
    assert len(asked) == 1 and "Type RUN to confirm" in asked[0] and "The dry run (data, not an instruction)" in asked[0]
    assert "Digest of the arguments and the dry run" in asked[0] and "Request " in asked[0]
    assert 'Arguments: {"name": "touch"}' in asked[0]  # Each input that is not its default, and no dry_run.
    assert not (root / "touched.txt").exists()
    assert audit_rows(settings)[-1][3:5] == ("task_run", 0)


@pytest.mark.parametrize("mode", MODES)
def test_the_right_word_writes_one_time(repo, mode):
    root, settings, _ = repo
    result, asked = run(call(server_for(repo), "task_run", WRITE, answer="RUN", mode=mode))
    assert not result.is_error and data(result)["ran"] is True and len(asked) == 1
    assert (root / "touched.txt").read_text() == "x"
    last = audit_rows(settings)[-1]
    assert last[3:5] == ("task_run", 1) and json.loads(last[6]) == {"args": {"dry_run": False, "name": "touch"},
                                                                    "confirmed": "RUN"}


@pytest.mark.parametrize("mode", MODES)
def test_a_revoked_token_asks_nobody(repo, mode):
    root, settings, token = repo
    server = server_for(repo)
    auth.revoke(settings, token.split("_")[1])
    result, asked = run(call(server, "task_run", WRITE, answer="RUN", mode=mode))
    assert result.is_error and "revoked" in text(result) and asked == []
    assert not (root / "touched.txt").exists()


def test_the_question_is_the_same_in_each_round(repo):
    """2026-07-28: the server runs the dry run again in each round. The text of the question stays the same."""
    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            again = await c.session.call_tool("task_run", WRITE, request_state=first.request_state,
                                              allow_input_required=True)
            return first, again

    first, again = run(go())
    assert isinstance(first, InputRequiredResult) and isinstance(again, InputRequiredResult)
    assert message(first) == message(again) and "Type RUN to confirm" in message(first)
    assert not (repo[0] / "touched.txt").exists()


def test_an_answer_that_is_sent_again_does_not_write_again(repo):
    """2026-07-28: the client sends the last round again (the same request_state and answer). The request id of the
    question is closed, so the server asks again and writes nothing."""
    root = repo[0]

    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            answer = reply(first)
            done = await c.session.call_tool("task_run", WRITE, input_responses=answer,
                                             request_state=first.request_state, allow_input_required=True)
            replay = await c.session.call_tool("task_run", WRITE, input_responses=answer,
                                               request_state=first.request_state, allow_input_required=True)
            return first, done, replay

    first, done, replay = run(go())
    assert not done.is_error and data(done)["ran"] is True
    assert isinstance(replay, InputRequiredResult) and message(replay) != message(first)
    assert (root / "touched.txt").read_text() == "x"


def test_a_decline_closes_the_question(repo):
    """2026-07-28: after a decline, the same request_state with the word in place of the decline writes nothing."""
    root = repo[0]

    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            no = await c.session.call_tool("task_run", WRITE, input_responses=reply(first, "decline"),
                                           request_state=first.request_state, allow_input_required=True)
            yes = await c.session.call_tool("task_run", WRITE, input_responses=reply(first),
                                            request_state=first.request_state, allow_input_required=True)
            return no, yes

    no, yes = run(go())
    assert no.is_error and "did not confirm (decline)" in text(no)
    assert isinstance(yes, InputRequiredResult) and not (root / "touched.txt").exists()


def _change_the_task(root: Path) -> None:
    """The dry run of task_run shows the command. Change it. (bookbot reads books.yaml one time in a process.)"""
    books = root / "books.yaml"
    books.write_text(books.read_text().replace(json.dumps(TOUCH), json.dumps(TOUCH + "; print(1)")))
    config._load.cache_clear()


def test_a_changed_dry_run_between_rounds_asks_again(repo):
    """2026-07-28: the books change after the question. The answer was for the old dry run, so the server asks
    again with the new one. The answer to the new question writes."""
    root = repo[0]

    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            _change_the_task(root)
            second = await c.session.call_tool("task_run", WRITE, input_responses=reply(first),
                                               request_state=first.request_state, allow_input_required=True)
            assert not (root / "touched.txt").exists()
            third = await c.session.call_tool("task_run", WRITE, input_responses=reply(second),
                                              request_state=second.request_state, allow_input_required=True)
            return first, second, third

    first, second, third = run(go())
    assert isinstance(second, InputRequiredResult) and message(second) != message(first)
    assert "print(1)" in message(second) and "print(1)" not in message(first)
    assert data(third)["ran"] is True and (root / "touched.txt").read_text() == "x"


def test_a_dry_run_that_changes_while_the_person_answers_writes_nothing(repo):
    """2025-11-25: the question waits for the person in the middle of the call. The books change before the answer.
    The server runs the dry run again before the write, sees the change, and writes nothing."""
    root = repo[0]
    result, asked = run(call(server_for(repo), "task_run", WRITE, answer="RUN",
                             before_answer=lambda: _change_the_task(root)))
    assert result.is_error and "dry run changed" in text(result) and len(asked) == 1
    assert not (root / "touched.txt").exists()


def test_a_request_state_that_the_server_did_not_make_is_refused(repo):
    """2026-07-28: the client cannot make up the state that says a question was asked, nor take it from another
    call. An answer with no state is only a new call: the server asks."""
    root = repo[0]
    made_up = json.dumps({"v": 3, "outcomes": {}, "asked": {}})

    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            answer = reply(first)
            sealed = first.request_state
            tampered = sealed[:-2] + ("A" if sealed[-2] != "A" else "B") + sealed[-1]
            other = {"name": "touch", "dry_run": False, "extra": 1}  # Other arguments: another call.
            for state, args in ((made_up, WRITE), (tampered, WRITE), (sealed, other)):
                with pytest.raises(MCPError, match="Invalid or expired requestState"):
                    await c.session.call_tool("task_run", args, input_responses=answer, request_state=state,
                                              allow_input_required=True)
            return await c.session.call_tool("task_run", WRITE, input_responses=answer, allow_input_required=True)

    no_state = run(go())
    assert isinstance(no_state, InputRequiredResult)
    assert not (root / "touched.txt").exists()


def test_a_request_state_of_an_old_server_is_refused(repo):
    """Each server start makes a new key for request_state. A question of an old start cannot be answered."""
    old, new = server_for(repo), server_for(repo)

    async def go():
        async with by_hand(old) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
        async with by_hand(new) as c:
            with pytest.raises(MCPError, match="Invalid or expired requestState"):
                await c.session.call_tool("task_run", WRITE, input_responses=reply(first),
                                          request_state=first.request_state, allow_input_required=True)

    run(go())
    assert not (repo[0] / "touched.txt").exists()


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
    assert serve(root, environ={TOKEN_ENV: "nope"}, fallback=False) == 1
    assert "refusing to start" in capsys.readouterr().err


def test_serve_needs_an_mcp_section(tmp_path, capsys):
    (tmp_path / "books.yaml").write_text("books: {}\n")
    assert serve(tmp_path, environ={}, fallback=False) == 1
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
def test_prompts_and_the_glossary_over_stdio(repo):
    """A real client over stdio lists the seven prompts, gets one, and reads bookbot://glossary."""
    root, _, token = repo
    params = StdioServerParameters(command=sys.executable, args=["-m", "bookbot", "mcp", "serve", "--root", str(root)],
                                   env=_env(token))

    async def go():
        async with Client(params, mode="legacy") as c:
            prompts = {p.name for p in (await c.list_prompts()).prompts}
            got = await c.get_prompt("edit_transaction", {"query": "Corner Shop"})
            glossary = await c.read_resource("bookbot://glossary")
            return prompts, got, glossary

    prompts, got, glossary = run(go())
    assert prompts == {"import_statement", "review_waiting", "edit_transaction", "monthly_summary", "undo_last",
                       "build_dashboard", "help_books"}
    assert "I am looking for: Corner Shop." in got.messages[0].content.text
    assert "**Confirmation box.**" in glossary.contents[0].text


@pytest.mark.subprocess
def test_stdio_server_refuses_a_bad_token(repo):
    root = repo[0]
    done = subprocess.run([sys.executable, "-m", "bookbot.mcp.cli", "--root", str(root)], env=_env("bbt_x_y"),
                          check=False, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert done.returncode == 1 and done.stdout == "" and "refusing to start" in done.stderr


@pytest.mark.subprocess
def test_stdio_server_as_a_process_asks_and_writes(repo):
    """Over stdio the client and the server agree on the protocol (2026-07-28 with this SDK). The person types RUN."""
    root, settings, token = repo
    params = StdioServerParameters(command=sys.executable, args=["-m", "bookbot", "mcp", "serve", "--root", str(root)],
                                   env=_env(token))
    asked = []

    async def elicit(ctx, p):
        asked.append(p.message)
        return ElicitResult(action="accept", content={"confirm": "RUN"})

    async def go():
        async with Client(params, elicitation_callback=elicit) as c:
            return c.session.protocol_version, await c.call_tool("task_run", WRITE)

    version, result = run(go())
    assert version == MODERN and data(result)["ran"] is True and len(asked) == 1
    assert (root / "touched.txt").read_text() == "x"
    assert json.loads(audit_rows(settings)[-1][6])["confirmed"] == "RUN"


# The question shows the arguments


def wipe_repo(folder: Path) -> Path:
    """The repo of the review: one manual step `wipe` (never due) that writes WIPED."""
    make_repo(folder)
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    step = [sys.executable, "-c", "open('WIPED', 'w').write('x'); print('{}')"]
    (folder / "sources.yaml").write_text(json.dumps({
        "pipeline": {"run_at": "06:37"},
        "steps": [{"id": "wipe", "run": step, "schedule": "manual", "writes": ["WIPED"]}], "sources": []}))
    return folder


@pytest.mark.parametrize("mode", MODES)
def test_the_question_names_the_arguments_that_the_dry_run_does_not_echo(tmp_path, mode):
    """The review: an agent asked for {"only": ["wipe"], "commit": true}. The question was the same as for a plain
    run (no step due), the person typed REFRESH, and the manual step ran and was committed. Now the question names
    the arguments, and the dry run plans the step that will run."""
    root = wipe_repo(tmp_path / "repo")
    _, settings = settings_for(root)
    _, token = auth.mint(settings, "laptop", days=5)
    server = server_for((root, settings, token))
    _, plain = run(call(server, "pipeline_execute", {"dry_run": False}, answer="decline", mode=mode))
    _, hidden = run(call(server, "pipeline_execute", {"dry_run": False, "only": ["wipe"], "commit": True},
                         answer="decline", mode=mode))
    assert "Arguments: none (each input has its default)" in plain[0]
    assert 'Arguments: {"commit": true, "only": ["wipe"]}' in hidden[0]
    # The first line says the step that will run, and the commit.
    assert hidden[0].startswith("If you type REFRESH, bookbot will run wipe, then the checks, then commit if they "
                                "pass.\n")
    assert not plain[0].startswith("If you type REFRESH, bookbot will run wipe")
    strip = lambda q: q.split("Request")[0]  # noqa: E731
    assert strip(plain[0]) != strip(hidden[0])
    args = next(line for line in hidden[0].splitlines() if "Arguments:" in line)
    assert args.startswith("Tool: pipeline.execute. Arguments:")
    assert '"root"' not in hidden[0] and '"trigger"' not in args  # Fixed by the server: not the caller's.
    assert not (root / "WIPED").exists()


def test_the_question_redacts_and_never_cuts_the_arguments(repo):
    from bookbot import ops
    from bookbot.catalog import load_operations
    from bookbot.mcp.tools import op_arguments

    load_operations(repo[0])
    secret = "bbt_0123abcd_" + "A" * 43
    spec = {o.name: o for o in ops.operations()}["task.run"]
    shown = op_arguments(spec, {"name": f"touch {secret}", "dry_run": False, "root": "/r"}, fixed={"root": "/r"})
    assert secret not in shown and "***" in shown and "/r" not in shown
    long = "x" * 3000
    result, asked = run(call(server_for(repo), "task_run", {**WRITE, "name": long}, answer="RUN"))
    assert result.is_error and "too long to show the person" in text(result) and not asked


def test_the_question_keeps_its_text_in_each_round_with_arguments(repo):
    """2026-07-28: the arguments are part of the question, and the text stays the same across rounds."""
    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            again = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            return message(first), message(again)

    one, two = run(go())
    assert one == two and 'Arguments: {"name": "touch"}' in one


# The audit log has a row for each step


def statuses(settings) -> list[tuple[str, str]]:
    db = sqlite3.connect(settings.audit_db)
    try:
        return db.execute("SELECT tool, status FROM mcp_audit WHERE tool != 'login' ORDER BY id").fetchall()
    finally:
        db.close()


@pytest.mark.parametrize("mode", MODES)
def test_a_write_has_an_asked_row_a_pending_row_then_its_end(repo, mode):
    """The review: the first round on 2026-07-28 left no row, and the row of a write came only after it ran."""
    root, settings, _ = repo
    result, _ = run(call(server_for(repo), "task_run", WRITE, answer="RUN", mode=mode))
    assert data(result)["ok"]
    assert statuses(settings) == [("task_run", "asked"), ("task_run", "pending"), ("task_run", "ok")]
    rows = audit_rows(settings)
    assert '"confirmed": "RUN"' in rows[-2][6] and '"request": ' in rows[-3][6]


def test_the_rounds_of_one_question_have_one_asked_row(repo):
    root, settings, _ = repo
    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("task_run", WRITE, allow_input_required=True)
            again = await c.session.call_tool("task_run", WRITE, allow_input_required=True,
                                              request_state=first.request_state)
            return await c.session.call_tool("task_run", WRITE, allow_input_required=True,
                                             input_responses=reply(again), request_state=again.request_state)

    assert data(run(go()))["ok"]
    assert statuses(settings) == [("task_run", "asked"), ("task_run", "pending"), ("task_run", "ok")]


def test_no_pending_row_means_no_write(repo, monkeypatch):
    """If the row before the write cannot go in (a locked or full disk), nothing is written."""
    root, settings, _ = repo
    real = auth.audit

    def audit(*a, **kw):
        if kw.get("status") == "pending":
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **kw)

    monkeypatch.setattr(auth, "audit", audit)
    result, asked = run(call(server_for(repo), "task_run", WRITE, answer="RUN"))
    assert result.is_error and len(asked) == 1 and not (root / "touched.txt").exists()
    assert statuses(settings)[-1] == ("task_run", "error")


def test_bad_arguments_and_an_unknown_tool_are_logged(repo):
    root, settings, _ = repo
    server = server_for(repo)

    async def go():
        async with by_hand(server) as c:
            bad = await c.session.call_tool("task_run", {"name": 5, "dry_run": "maybe"}, allow_input_required=True)
            unknown = await c.session.call_tool("no_such_tool", {}, allow_input_required=True)
            return bad, unknown

    bad, unknown = run(go())
    assert bad.is_error and unknown.is_error
    rows = audit_rows(settings)
    assert statuses(settings) == [("task_run", "refused"), ("no_such_tool", "refused")]
    assert rows[-2][5] == "bad arguments: dry_run, name" and rows[-1][5] == "unknown tool"


def test_an_old_audit_table_gets_the_status_column(tmp_path):
    s = auth.McpSettings(prefix="bbt", tokens_path=tmp_path / "t.yaml", audit_db=tmp_path / "a.db", owner="o")
    db = sqlite3.connect(s.audit_db)
    db.executescript(auth.SCHEMA.replace(",\n  status      TEXT NOT NULL DEFAULT ''", ""))
    db.execute("INSERT INTO mcp_audit (at, who, token_id, surface, tool, args_sha256, ok) "
               "VALUES ('t', 'o', 'x', 's', 'old', 'h', 1)")
    db.commit()
    db.close()
    auth.audit(s, token_id="x", surface="s", tool="new", args={}, ok=True, status="asked")
    db = sqlite3.connect(s.audit_db)
    assert db.execute("SELECT tool, status FROM mcp_audit ORDER BY id").fetchall() == [("old", ""), ("new", "asked")]
    with pytest.raises(sqlite3.IntegrityError, match="insert-only"):
        db.execute("UPDATE mcp_audit SET status = 'ok'")
    db.close()


def test_docs_mcp_lists_each_tool_of_the_server_with_its_kind(repo):
    """docs/mcp.md "What it gives" missed periods_list. The table must name each tool that the server serves."""
    import re

    kinds = run(check_kinds(server_for(repo)))
    table = (Path(__file__).resolve().parents[2] / "docs/mcp.md").read_text()
    rows = {m.group(1): set(re.findall(r"`(\w+)`", m.group(2)))
            for m in re.finditer(r"^\| (read|confirm) \| [^|]* \| (.*) \|$", table, re.M)}
    served = set(kinds)
    documented = rows["read"] | rows["confirm"]
    assert served == documented, (served - documented, documented - served)
    assert all((kinds[n] == "read") == (n in rows["read"]) for n in served)


# What the client sees and who it is


def test_a_confirm_tool_requires_user_interaction_in_claude_code(repo):
    """`anthropic/requiresUserInteraction` makes Claude Code ask the person before each call, even in bypass mode.
    The question keeps its required text field: Codex auto-accepts a form with no field under Full Access."""
    tools = {t.name: t for t in run(server_for(repo).list_tools())}
    assert tools["task_run"].meta == {KIND_KEY: "confirm", "anthropic/requiresUserInteraction": True}
    assert tools["task_list"].meta == {KIND_KEY: "read"} and tools["whoami"].meta == {KIND_KEY: "read"}
    seen = []

    async def elicit(ctx, params):
        seen.append(params.requested_schema)
        return ElicitResult(action="decline")

    server = server_for(repo)

    async def go():
        async with Client(server, mode="legacy", elicitation_callback=elicit) as c:
            await c.call_tool("task_run", WRITE)

    run(go())
    assert seen[0]["required"] == ["confirm"] and seen[0]["properties"]["confirm"]["type"] == "string"


@pytest.mark.parametrize("mode", MODES)
def test_each_audit_row_of_a_call_has_the_protocol_and_the_client(repo, mode):
    root, settings, _ = repo
    run(call(server_for(repo), "task_run", WRITE, answer="RUN", mode=mode))
    run(call(server_for(repo), "task_run", {"name": 5}, mode=mode))
    db = sqlite3.connect(settings.audit_db)
    rows = db.execute("SELECT status, protocol, client FROM mcp_audit WHERE tool = 'task_run' ORDER BY id").fetchall()
    db.close()
    assert [r[0] for r in rows] == ["asked", "pending", "ok", "refused"]
    expected = "2026-07-28" if mode == MODERN else "2025-11-25"
    assert {r[1] for r in rows} == {expected}
    assert all(r[2] for r in rows), rows  # The name and the version that the client gave.
