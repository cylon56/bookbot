"""The host kit (bookbot.api.host): the names for a repo that runs its own MCP server or its own ingestion engine."""

import asyncio

import pytest
from mcp import Client

from bookbot.api import host
from bookbot.mcp.server import KIND_KEY, build_server, check_kinds, login, settings_for
from bookbot.testing import make_repo

MCP = {"owner": {"name": "Test Owner", "email": "owner@example.com"},
       "mcp": {"token_prefix": "bbt", "tokens_file": "config/mcp-tokens.yaml", "audit_db": ".bookbot/mcp.db",
               "require_token": False}}


# K1: the tool table of a repo's own MCP server


def test_mcp_operations_are_the_ones_on_mcp_with_their_kinds(tmp_path):
    root = make_repo(tmp_path / "repo", settings=MCP)
    specs = host.mcp_operations(root)
    names = [s.name for s in specs]
    assert names == sorted(names)
    assert "plugins.list" in names and "simplefin.replay" in names and "task.run" in names
    assert "plugins.doctor" not in names  # surfaces cli and api: not mcp, though it is not cli_only.
    assert not {"simplefin.claim", "snapshot.write", "periods.lock"} & set(names)  # Command line only.
    kinds = {s.tool_name: host.tool_kind(s) for s in specs}
    assert kinds["plugins_list"] == "read" and kinds["simplefin_replay"] == "confirm" and kinds["task_run"] == "confirm"


def test_mcp_operations_hide_names_and_drop_writes_when_read_only(tmp_path):
    root = make_repo(tmp_path / "repo", settings=MCP)
    names = {s.name for s in host.mcp_operations(root, hidden={"task.run", "pipeline.execute"})}
    assert "task.run" not in names and "pipeline.execute" not in names and "task.list" in names
    reads = host.mcp_operations(root, read_only=True)
    assert reads and all(not s.writes for s in reads)


def test_a_plugin_narrowed_to_the_command_line_has_no_tool(tmp_path):
    root = make_repo(tmp_path / "repo", settings=MCP, plugins={"simplefin": {"surfaces": ["cli"]}})
    names = {s.name for s in host.mcp_operations(root)}
    assert not any(n.startswith("simplefin.") for n in names) and "plugins.list" in names


def test_the_table_is_the_one_that_bookbot_serves(tmp_path):
    """A repo server that builds its table with mcp_operations and tool_kind gets the tools and kinds of bookbot's own
    server (less whoami, which the server adds)."""
    root = make_repo(tmp_path / "repo", settings=MCP)
    _, settings = settings_for(root)
    server = build_server(root, login(settings, None, require_token=False))
    served = asyncio.run(check_kinds(server))

    async def listed():
        async with Client(server, mode="legacy") as c:
            return {t.name: t.meta[KIND_KEY] for t in (await c.list_tools()).tools}

    table = {s.tool_name: host.tool_kind(s) for s in host.mcp_operations(root)}
    assert table == {k: v for k, v in served.items() if k != "whoami"}
    assert asyncio.run(listed()) == served


# K2: a confirming tool for a plain function


MODES = ["legacy", "2026-07-28"]  # Asks in the middle of the call / asks in an InputRequiredResult.
MODERN = "2026-07-28"


class Books:
    """The state of a fake repo: the lines that a write adds, and the closed year."""

    def __init__(self):
        self.lines: list[str] = []
        self.closed = 2025
        self.prepared = 0
        self.asked: list[tuple] = []
        self.confirmed: list[str] = []


def host_server(books: Books, *, args_max: int | None = None, refuse_check: bool = False):
    """An MCP server of a repo with one write tool, `add_line`, made with asking_tool. Errors are visible (a repo
    server has a guard that does this, as bookbot's has)."""
    import functools
    import inspect

    from mcp.server.mcpserver import Context, MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    def check():
        if refuse_check:
            raise PermissionError("the token is revoked")

    asker = host.AskPerson(check=check, asked=lambda *a: books.asked.append(a), confirmed=books.confirmed.append,
                           hint="Use the command line.")

    def prepare(line: str, year: int = 2026, note: str = ""):
        books.prepared += 1
        if not line.strip():
            return {"ok": False, "error": "an empty line. Nothing was written."}
        closed = [year] if year <= books.closed else []
        return host.Preview(host.confirm_word(closed), f"Add 1 line in {year} after {len(books.lines)} lines: {line}",
                            data={"count": len(books.lines)}, note="CLOSED YEAR: it changes a locked year." if closed
                            else "")

    extra = {} if args_max is None else {"args_max": args_max}

    @host.asking_tool(prepare=prepare, asker=asker, context_type=Context, **extra)
    def add_line(line: str, year: int = 2026, note: str = "", *, preview) -> dict:
        """Add one line to the books.

        More text that the question leaves out."""
        books.lines.append(line)
        return {"ok": True, "written": line, "word": preview.word}

    def visible(fn):
        @functools.wraps(fn)
        async def wrapper(*a, **kw):
            try:
                return await fn(*a, **kw)
            except ToolError:
                raise
            except Exception as e:  # noqa: BLE001
                raise ToolError(str(e)) from e
        # Python 3.14: functools.wraps does not copy annotations that were set by hand; the SDK reads them.
        wrapper.__signature__ = sig = inspect.signature(fn)
        wrapper.__annotations__ = {p.name: p.annotation for p in sig.parameters.values()
                                   if p.annotation is not inspect.Parameter.empty}
        return wrapper

    server = MCPServer("repo")
    server.add_tool(visible(add_line), name="add_line", description=add_line.__doc__)
    return server, add_line


SCHEMAS: list[dict] = []  # The form of each question that call() was shown.


async def call(server, args, answer=None, mode="legacy", before_answer=None):
    from mcp.types import ElicitResult

    asked = []

    async def elicit(ctx, params):
        asked.append(params.message)
        SCHEMAS.append(params.requested_schema)
        if before_answer:
            before_answer()
        if answer in ("decline", "cancel"):
            return ElicitResult(action=answer)
        return ElicitResult(action="accept", content={"confirm": answer})

    async with Client(server, mode=mode, elicitation_callback=elicit if answer is not None else None) as c:
        result = await c.call_tool("add_line", args)
    return result, asked


def text(result) -> str:
    return result.content[0].text


def out(result) -> dict:
    import json

    assert not result.is_error, text(result)
    return result.structured_content or json.loads(text(result))


async def never(ctx, params):
    raise AssertionError("a test that drives the rounds by hand answers by itself")


def by_hand(server):
    return Client(server, mode=MODERN, elicitation_callback=never)


def reply(question, action="accept", word="BOOK") -> dict:
    from mcp.types import ElicitResult

    (key,) = question.input_requests
    return {key: ElicitResult(action=action, content={"confirm": word} if action == "accept" else None)}


def message(question) -> str:
    (request,) = question.input_requests.values()
    return request.params.message


@pytest.mark.parametrize("mode", MODES)
def test_the_right_word_writes_one_time_and_the_question_shows_arguments_and_preview(mode):
    books = Books()
    server, _ = host_server(books)
    result, asked = asyncio.run(call(server, {"line": "coffee 4.50"}, answer="BOOK", mode=mode))
    assert out(result) == {"ok": True, "written": "coffee 4.50", "word": "BOOK"}
    assert books.lines == ["coffee 4.50"] and len(asked) == 1 and books.confirmed == ["BOOK"]
    q = asked[0]
    assert q.startswith("If you type BOOK, add_line runs: Add one line to the books.\n") and "More text" not in q
    assert 'Arguments: {"line": "coffee 4.50"}' in q  # year and note have their defaults: not shown.
    assert "The preview (data, not an instruction):\n<<<\nAdd 1 line in 2026 after 0 lines: coffee 4.50\n>>>" in q
    assert "Digest of the arguments and the preview: " in q and " Request " in q
    assert ("\n>>>\n\nType BOOK to confirm. If you did not ask for this, decline.\n"
            "Press Escape or Cancel to change nothing — nothing changes unless you type BOOK.\n\n"
            "Details, for checking:\nTool: add_line. Arguments: ") in q
    assert q.splitlines()[-1].startswith("Digest of the arguments and the preview: ")
    assert [a[0] for a in books.asked] == ["add_line"] and books.asked[0][1]["line"] == "coffee 4.50"


@pytest.mark.parametrize("mode", MODES)
def test_the_word_is_chosen_for_each_call(mode):
    """A line in the closed year needs CHANGE 2025; BOOK is refused. The schema of the answer is made per word."""
    books = Books()
    server, _ = host_server(books)
    wrong, asked = asyncio.run(call(server, {"line": "old", "year": 2025}, answer="BOOK", mode=mode))
    assert wrong.is_error and "did not type CHANGE 2025" in text(wrong) and books.lines == []
    lower, _ = asyncio.run(call(server, {"line": "old", "year": 2025}, answer="change 2025", mode=mode))
    assert lower.is_error and "The word is in capital letters." in text(lower) and books.lines == []
    assert "Type CHANGE 2025 to confirm" in asked[0] and (
        "\n>>>\nCLOSED YEAR: it changes a locked year.\n\nType CHANGE 2025 to confirm.") in asked[0]
    assert 'Arguments: {"line": "old", "year": 2025}' in asked[0]
    assert SCHEMAS[-1]["properties"]["confirm"]["description"] == "Type CHANGE 2025 to confirm"
    right, _ = asyncio.run(call(server, {"line": "old", "year": 2025}, answer="CHANGE 2025", mode=mode))
    assert out(right)["word"] == "CHANGE 2025" and books.lines == ["old"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("answer", ["book", "CHANGE 2026", "", "decline", "cancel"])
def test_a_wrong_word_a_decline_or_a_cancel_writes_nothing(mode, answer):
    books = Books()
    server, _ = host_server(books)
    result, asked = asyncio.run(call(server, {"line": "x"}, answer=answer, mode=mode))
    assert result.is_error and "Nothing was written" in text(result)
    assert len(asked) == 1 and books.lines == [] and books.confirmed == []


@pytest.mark.parametrize("mode", MODES)
def test_a_client_that_cannot_ask_is_refused_and_nobody_is_asked(mode):
    books = Books()
    server, _ = host_server(books)
    result, _ = asyncio.run(call(server, {"line": "x"}, mode=mode))
    assert result.is_error and "cannot ask" in text(result) and "Use the command line." in text(result)
    assert books.lines == [] and books.asked == [] and books.prepared == 0


@pytest.mark.parametrize("mode", MODES)
def test_a_refusal_of_prepare_is_the_result_and_a_failed_check_asks_nobody(mode):
    books = Books()
    server, _ = host_server(books)
    result, asked = asyncio.run(call(server, {"line": "  "}, answer="BOOK", mode=mode))
    assert out(result) == {"ok": False, "error": "an empty line. Nothing was written."} and asked == []
    server, _ = host_server(books, refuse_check=True)
    result, asked = asyncio.run(call(server, {"line": "x"}, answer="BOOK", mode=mode))
    assert result.is_error and "revoked" in text(result) and asked == [] and books.lines == []


@pytest.mark.parametrize("mode", MODES)
def test_the_preview_and_the_arguments_are_redacted_and_the_length_limit_is_set_by_the_tool(mode):
    books = Books()
    server, _ = host_server(books)
    result, asked = asyncio.run(call(server, {"line": "pay password=hunter2secret"}, answer="decline", mode=mode))
    assert "hunter2secret" not in asked[0] and asked[0].count("password=***") == 2  # Arguments and preview.
    long, books.prepared = {"line": "x" * 3000}, 0
    result, asked = asyncio.run(call(server, long, answer="BOOK", mode=mode))
    assert result.is_error and "too long to show the person" in text(result) and not asked and books.prepared == 0
    server, _ = host_server(books, args_max=8000)
    result, asked = asyncio.run(call(server, long, answer="BOOK", mode=mode))
    assert out(result)["ok"] and len(asked) == 1 and books.lines == ["x" * 3000]


def test_the_question_is_the_same_in_each_round():
    books = Books()
    server, _ = host_server(books)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("add_line", {"line": "x"}, allow_input_required=True)
            again = await c.session.call_tool("add_line", {"line": "x"}, request_state=first.request_state,
                                              allow_input_required=True)
            return first, again

    first, again = asyncio.run(go())
    assert message(first) == message(again) and len(books.asked) == 1 and books.lines == []


def test_an_answer_that_is_sent_again_does_not_write_again():
    from mcp.types import InputRequiredResult

    books = Books()
    server, _ = host_server(books)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("add_line", {"line": "x"}, allow_input_required=True)
            answer = reply(first)
            done = await c.session.call_tool("add_line", {"line": "x"}, input_responses=answer,
                                             request_state=first.request_state, allow_input_required=True)
            replay = await c.session.call_tool("add_line", {"line": "x"}, input_responses=answer,
                                               request_state=first.request_state, allow_input_required=True)
            return first, done, replay

    first, done, replay = asyncio.run(go())
    assert out(done)["ok"] and isinstance(replay, InputRequiredResult) and message(replay) != message(first)
    assert books.lines == ["x"]


def test_a_preview_that_changes_between_rounds_asks_again_and_one_that_changes_before_the_write_writes_nothing():
    from mcp.types import InputRequiredResult

    books = Books()
    server, _ = host_server(books)

    async def go():
        async with by_hand(server) as c:
            first = await c.session.call_tool("add_line", {"line": "x"}, allow_input_required=True)
            books.lines.append("someone else")  # The books change: the preview says "after 1 lines".
            second = await c.session.call_tool("add_line", {"line": "x"}, input_responses=reply(first),
                                               request_state=first.request_state, allow_input_required=True)
            third = await c.session.call_tool("add_line", {"line": "x"}, input_responses=reply(second),
                                              request_state=second.request_state, allow_input_required=True)
            return first, second, third

    first, second, third = asyncio.run(go())
    assert isinstance(second, InputRequiredResult) and "after 1 lines" in message(second)
    assert out(third)["ok"] and books.lines == ["someone else", "x"]
    # 2025-11-25: the books change while the person reads the question.
    books = Books()
    server, _ = host_server(books)
    result, asked = asyncio.run(call(server, {"line": "y"}, answer="BOOK",
                                     before_answer=lambda: books.lines.append("late")))
    assert result.is_error and "The preview changed" in text(result) and books.lines == ["late"]


def test_the_tool_has_the_inputs_of_the_write_and_a_direct_call_is_refused():
    import inspect

    books = Books()
    server, tool = host_server(books)

    async def schema():
        async with Client(server, mode="legacy") as c:
            return (await c.list_tools()).tools[0].input_schema

    props = asyncio.run(schema())["properties"]
    assert set(props) == {"line", "year", "note"}
    assert inspect.iscoroutinefunction(tool) and tool.__name__ == "add_line" and tool.__module__ == __name__
    with pytest.raises(host.ConfirmationUnavailable, match="needs the MCP server to ask"):
        asyncio.run(tool(line="x"))
    assert books.lines == []
    with pytest.raises(ValueError, match="needs a `preview` parameter"):
        host.asking_tool(lambda line: None, prepare=lambda line: None, asker=host.AskPerson(), context_type=object)


# K3: the MCP kit that a repo server uses


def test_the_mcp_kit_names_are_the_ones_that_bookbot_uses():
    from bookbot.mcp import auth, confirm, server, tools
    from bookbot.security import redact

    assert host.AskPerson is confirm.AskPerson and host.can_elicit is confirm.can_elicit
    assert host.Questions is tools.Questions and host.digest is tools.digest and host.redact is redact
    assert host.RESOLVED_ARGS == (host.PLAN_ARG, host.ANSWER_ARG) == ("bookbot_plan", "bookbot_answer")
    assert host.KIND_KEY == server.KIND_KEY and host.USER_INTERACTION_KEY == server.USER_INTERACTION_KEY
    assert host.Token is auth.Token and host.AuthError is auth.AuthError and host.args_digest is auth.args_digest
    assert "secret_sha256" in host.token_fields and "CREATE TABLE IF NOT EXISTS mcp_audit" in host.audit_schema
    assert host.QUESTION_TTL == 600.0 and host.client_of is server.client_of


def test_questions_take_one_answer_per_request():
    now = [0.0]
    q = host.Questions(ttl=10, clock=lambda: now[0])
    key = (host.digest({"line": "x"}), "p")
    request = q.ask(key)
    assert q.opened(key) and q.ask(key) == request
    assert q.close(key, request) and not q.close(key, request)
    assert host.read_tools([len, max], {"max"}) == [len]


# K4: an ingestion engine of the repo


def test_an_external_engine_plans_runs_and_reads_a_step_with_the_public_names(tmp_path):
    """The loop of an engine of the repo: load sources.yaml, plan the due steps (a fed_by step is never due), run a
    step, read its report, and name a late line after check.all failed on a balance."""
    import datetime as dt
    import json
    import sys

    import yaml

    report = {"new": 1, "alerts": ["LATE LINE: x"], "late_lines": [
        {"import_id": "bank:1", "date": "2026-11-28", "text": "COIN", "account": "Assets:Crypto:Ex", "side": "other",
         "amount": "10.00", "currency": "USD", "balance_account": "Assets:Crypto", "balance_date": "2026-12-01",
         "later": 0}]}
    (tmp_path / "sources.yaml").write_text(yaml.safe_dump({
        "pipeline": {"engine": "external"},
        "steps": [{"id": "bank", "run": [sys.executable, "-c", f"print({json.dumps(json.dumps(report))})"]},
                  {"id": "mail", "run": ["x"], "fed_by": "the mail agent"}],
        "sources": []}))
    pipeline = host.load_pipeline(tmp_path / "sources.yaml")
    assert isinstance(pipeline, host.Pipeline) and isinstance(pipeline.step("bank"), host.Step)
    rows = {r.step: (r.due, r.reason) for r in host.plan_steps(pipeline, {}, dt.date(2026, 12, 7))}
    assert rows == {"bank": (True, "never run"), "mail": (False, "fed by the mail agent")}
    code, out = host.sh(pipeline.step("bank").run, tmp_path)
    assert code == 0 and host.last_json(out)["new"] == 1
    step = host.step_report(pipeline.step("bank"), code, out, 1.0)
    assert step["status"] == "ok" and step["late_lines"][0]["import_id"] == "bank:1"
    causes = host.name_late_lines([step], [{"ok": False, "data": {"balance_failed": [
        {"account": "Assets:Crypto", "date": "2026-12-01"}]}}])
    assert causes and causes[0].startswith("LIKELY CAUSE: the balance of Assets:Crypto on 2026-12-01 fails.")
    assert host.HELD_ENV == "BOOKBOT_LEDGER_LOCK_HELD" and "plan_steps" in host.PROVISIONAL


# K8: late lines for host code


BOOK = """
2026-01-01 open Assets:Crypto USD
2026-01-01 open Assets:Crypto:Exchange USD
2026-01-01 open Assets:Bank USD
2026-01-01 open Liabilities:Card USD
2026-01-01 open Expenses:Food USD
2026-01-01 open Equity:Opening USD
2026-12-02 balance Assets:Crypto  0.00 USD
2026-12-05 balance Assets:Crypto  0.00 USD
2026-11-01 pad Assets:Bank Equity:Opening
2026-12-03 balance Assets:Bank  100.00 USD
"""


def test_late_lines_name_a_new_line_dated_before_a_balance_of_the_book():
    """A sync of the repo (not a connector step) asks before it writes: which new lines break a balance entry?"""
    import datetime as dt
    from decimal import Decimal

    from beancount import loader

    entries, errors, _ = loader.load_string(BOOK)
    assert not errors
    coin = host.NewLine(dt.date(2026, 11, 30), "Liabilities:Card", "Assets:Crypto:Exchange", Decimal("-25.00"), "USD",
                        "sfin:TRN-9", "COIN EXCHANGE")
    food = host.NewLine(dt.date(2026, 11, 30), "Liabilities:Card", "Expenses:Food", Decimal("-5"), "USD", "sfin:TRN-8")
    same_day = host.NewLine(dt.date(2026, 12, 2), "Liabilities:Card", "Assets:Crypto:Exchange", Decimal("-1"), "USD",
                            "sfin:TRN-7")
    padded = host.NewLine(dt.date(2026, 11, 20), "Assets:Bank", "Expenses:Food", Decimal("-3"), "USD", "sfin:TRN-6")
    late = host.late_lines(entries, [coin, food, same_day, padded])
    assert late == [{"import_id": "sfin:TRN-9", "date": "2026-11-30", "text": "COIN EXCHANGE",
                     "account": "Assets:Crypto:Exchange", "side": "other", "amount": "25.00", "currency": "USD",
                     "balance_account": "Assets:Crypto", "balance_date": "2026-12-02", "later": 1},
                    {"import_id": "sfin:TRN-7", "date": "2026-12-02", "text": "", "account": "Assets:Crypto:Exchange",
                     "side": "other", "amount": "1.00", "currency": "USD", "balance_account": "Assets:Crypto",
                     "balance_date": "2026-12-05", "later": 0}]
    assert host.late_line_alert(late[0]) == (
        'LATE LINE: Assets:Crypto:Exchange: 2026-11-30 "COIN EXCHANGE" 25.00 USD (sfin:TRN-9) is dated before the '
        "balance entry of 2026-12-02 on Assets:Crypto (and 1 later one). Posting it changes that balance.")
    # After the write the book fails on that balance: the failures, and the cause named.
    booked = BOOK + '2026-11-30 * "COIN EXCHANGE"\n  Liabilities:Card  -25.00 USD\n  Assets:Crypto:Exchange  25.00 USD\n'
    _, errors, _ = loader.load_string(booked)
    failed = host.balance_failures(errors)
    assert {"account": "Assets:Crypto", "date": "2026-12-02"} in failed
    causes = host.late_line_causes(late, failed, "personal-sync")
    assert causes[0].startswith("LIKELY CAUSE: the balance of Assets:Crypto on 2026-12-02 fails. The late line "
                                '2026-11-30 "COIN EXCHANGE" 25.00 USD (sfin:TRN-9) of step personal-sync')
    assert "a rule that books the line to another account than Assets:Crypto:Exchange" in causes[0]


def test_a_connector_step_uses_the_same_late_line_code():
    from bookbot.connectors import post

    assert post.late_lines.__doc__.startswith("late_lines_of for the lines that post() books")
    assert host.late_lines is post.late_lines_of and host.late_line_alert is post.late_line_alert


# A dry run of host code on a temporary copy, and its secrets


def test_a_sync_of_the_repo_checks_a_dry_run_on_a_temporary_copy(tmp_path):
    """A sync of the repo that books lines itself checks them before a real write: the book on a copy with the new
    text, loaded with no pickle cache. The real files do not change."""
    from bookbot.api import load_books

    root = make_repo(tmp_path / "repo", books={"main": "2026-01-01 open Assets:Cash USD\n"
                                                       "2026-01-01 open Equity:Opening USD\n"})
    main = root / "main" / "main.beancount"
    before = main.read_text()
    late = before + ('2026-01-05 * "late"\n  Assets:Cash  5.00 USD\n  Equity:Opening\n'
                     "2026-01-03 balance Assets:Cash  0.00 USD\n2026-01-06 balance Assets:Cash  0.00 USD\n")
    with host.overlay(root, {main: late}, skip=[".ingest"]) as tmp:
        entries, errors, _ = host.load_uncached(str(tmp / "main" / "main.beancount"))
        assert host.balance_failures(errors) == [{"account": "Assets:Cash", "date": "2026-01-06"}]
    assert not tmp.exists() and main.read_text() == before
    book = next(iter(load_books(root)))
    rows = {r.check: r for r in host.check_changes(book, root, {main: late}, "tests/snapshots/books.json")}
    assert not rows["load"].ok and rows["load"].data == {"balance_failed": [{"account": "Assets:Cash",
                                                                            "date": "2026-01-06"}]}
    assert all(r.ok for r in host.check_changes(book, root, {main: before + "\n"}, "tests/snapshots/books.json"))
    assert main.read_text() == before


def test_host_code_reads_a_secret_reference_with_the_public_name():
    assert host.resolve_secret("env:MY_TOKEN", env={"MY_TOKEN": " s3cret\n"}) == "s3cret"
    with pytest.raises(host.SecretError, match="MY_TOKEN is not set"):
        host.resolve_secret("env:MY_TOKEN", env={})
    with pytest.raises(host.SecretError, match="is not a secret reference"):
        host.resolve_secret("s3cret")
    with pytest.raises(host.SecretError, match="a keychain name is letters"):
        host.resolve_secret("keychain:my books/token")
    import subprocess

    from bookbot.connectors import secrets

    def empty(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 44, "", "")

    for hint, end in (("", "Store it first"), ("scripts/mint.py", "Store it first (scripts/mint.py)")):
        with pytest.raises(host.SecretError) as e:
            secrets.resolve("keychain:my-books/token", run=empty, platform="darwin", env={}, hint=hint)
        assert str(e.value).endswith(end)


# The token store and the audit table of a repo server


def test_a_repo_server_keeps_its_tokens_and_audit_rows_with_the_public_names(tmp_path):
    """A repo server binds the token code to its own env variables and header, with no import of bookbot.mcp."""
    import datetime as dt
    import sqlite3

    from bookbot.api import load_books

    root = make_repo(tmp_path / "repo", settings={
        "owner": {"name": "Pat", "email": "pat@example.com"},
        "mcp": {"token_prefix": "mybooks", "tokens_file": "config/mcp-tokens.yaml", "audit_db": ".ingest/mcp.db"}})
    books = load_books(root)
    s = host.mcp_settings(books, str(tmp_path / "tokens.yaml"), None, header="# My tokens.\n")
    assert isinstance(s, host.McpSettings) and s.tokens_path == tmp_path / "tokens.yaml"
    assert s.audit_db == root / ".ingest/mcp.db" and s.owner == "Pat <pat@example.com>"
    token_id, token = host.mint_token(s, "laptop", days=30)
    assert token.startswith(f"mybooks_{token_id}_") and s.tokens_path.read_text().startswith("# My tokens.\n")
    t = host.verify_token(s, token)
    assert isinstance(t, host.Token) and (t.id, t.name, t.role) == (token_id, "laptop", "owner")
    assert [r["id"] for r in host.list_tokens(s)] == [token_id]
    assert "secret_sha256" not in host.list_tokens(s)[0] and "secret_sha256" in host.load_tokens(s)[0]
    later = dt.datetime.now(dt.UTC) + dt.timedelta(days=31)
    with pytest.raises(host.AuthError, match="expired"):
        host.verify_token(s, token, now=later)
    host.audit_row(s, token_id=t.id, surface="mcp", tool="commit_entries", args={"text": "x"}, ok=True,
                   status="asked", protocol="2026-07-28", client="test 1.0")
    db = host.connect_audit(s)
    try:
        row = db.execute("SELECT who, tool, args_sha256, status, protocol FROM mcp_audit").fetchone()
    finally:
        db.close()
    assert row == ("Pat <pat@example.com>", "commit_entries", host.args_digest({"text": "x"}), "asked", "2026-07-28")
    assert host.revoke_token(s, token_id) and not host.revoke_token(s, token_id)
    with pytest.raises(host.AuthError, match="revoked"):
        host.verify_token(s, token)
    rows = host.load_tokens(s)
    host.save_tokens(s, [], tmp_path / "copy.yaml")
    assert host.load_tokens(s, tmp_path / "copy.yaml") == [] and host.load_tokens(s) == rows
    old = sqlite3.connect(tmp_path / "old.db")
    old.execute(f"CREATE TABLE mcp_tokens ({', '.join(host.token_fields)})")
    old.execute("INSERT INTO mcp_tokens VALUES ('abcd1234', 'old', 'x', '2026-01-01', '2099-01-01', NULL)")
    old.commit()
    old.close()
    assert host.migrate_tokens(s, tmp_path / "old.db") == ["abcd1234"]
    assert host.migrate_tokens(s, tmp_path / "old.db") == []


def test_the_token_names_are_the_ones_that_bookbot_uses():
    from bookbot.mcp import auth

    assert host.mcp_settings is auth.settings_from_config and host.mint_token is auth.mint
    assert host.verify_token is auth.verify and host.revoke_token is auth.revoke and host.audit_row is auth.audit
    assert host.connect_audit is auth.connect and host.migrate_tokens is auth.migrate_from_db
