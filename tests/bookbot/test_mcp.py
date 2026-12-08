"""The bookbot MCP kit: tokens, the audit log, typed confirmation and the read-only filter."""

import datetime as dt
import sqlite3

import pytest

from bookbot.mcp import auth
from bookbot.mcp.confirm import confirm_word, read_tools


@pytest.fixture
def s(tmp_path):
    return auth.McpSettings(prefix="acme", tokens_path=tmp_path / "t" / "tokens.yaml",
                            audit_db=tmp_path / "d" / "mcp.db", owner="Ann <ann@example.com>")


def test_mint_verify_revoke_with_a_custom_prefix(s):
    token_id, token = auth.mint(s, "laptop", days=5)
    assert token.startswith(f"acme_{token_id}_")
    assert auth.verify(s, token).name == "laptop"
    assert "secret_sha256" not in auth.list_tokens(s)[0]
    assert auth.revoke(s, token_id) is True
    assert auth.revoke(s, token_id) is False
    with pytest.raises(auth.AuthError, match="revoked"):
        auth.verify(s, token)


def test_wrong_prefix_bad_secret_and_expiry(s):
    token_id, token = auth.mint(s, "phone", days=1)
    with pytest.raises(auth.AuthError, match="not a acme"):
        auth.verify(s, token.replace("acme_", "other_", 1))
    with pytest.raises(auth.AuthError, match="invalid"):
        auth.verify(s, f"acme_{token_id}_wrong")
    later = dt.datetime.now(dt.UTC) + dt.timedelta(days=2)
    with pytest.raises(auth.AuthError, match="expired"):
        auth.verify(s, token, now=later)
    with pytest.raises(ValueError):
        auth.mint(s, " ")


def test_audit_is_insert_only_and_stores_a_digest(s):
    auth.audit(s, token_id="ab12", surface="mcp-stdio", tool="t", args={"x": 1}, ok=True)
    db = auth.connect(s)
    try:
        who, digest = db.execute("SELECT who, args_sha256 FROM mcp_audit").fetchone()
        assert who == s.owner
        assert digest == auth.args_digest({"x": 1})
        with pytest.raises(sqlite3.DatabaseError, match="insert-only"):
            db.execute("UPDATE mcp_audit SET ok = 0")
        with pytest.raises(sqlite3.DatabaseError, match="insert-only"):
            db.execute("DELETE FROM mcp_audit")
    finally:
        db.close()


def test_confirm_word():
    assert confirm_word([]) == "BOOK"
    assert confirm_word([2025]) == "CHANGE 2025"
    assert confirm_word([2024, 2025]) == "CHANGE 2024 2025"
    assert confirm_word([], "OK", "EDIT {year}") == "OK"
    assert confirm_word([2023], "OK", "EDIT {year}") == "EDIT 2023"


def test_read_tools_filter():
    def a(): ...
    def b(): ...
    def c(): ...

    assert read_tools([a, b, c], {"b"}) == [a, c]
    assert read_tools([a, b, c], set()) == [a, b, c]


def _write_op():
    from pydantic import BaseModel

    from bookbot import ops

    class In(BaseModel):
        text: str
        dry_run: bool = True
        trigger: str = "cli"

    class Out(BaseModel):
        ok: bool
        wrote: bool
        trigger: str

    registry: dict = {}

    @ops.op("note.write", In, Out, writes=True, confirm="BOOK", registry=registry)
    def write(inp: In) -> Out:
        """Write a note."""
        return Out(ok=inp.text != "bad", wrote=not inp.dry_run, trigger=inp.trigger)

    return registry


def test_a_confirming_tool_asks_the_person_before_a_real_write():
    import asyncio
    import inspect

    from bookbot.mcp.tools import confirming_tool

    registry, asked = _write_op(), []

    async def confirm(ctx, word, message):
        asked.append((word, message))
        if ctx != "person says yes":
            raise PermissionError("Not confirmed. Nothing was written.")

    tool = confirming_tool(registry["note.write"], confirm, object, registry=registry, defaults={"trigger": "mcp"})
    assert list(inspect.signature(tool).parameters) == ["text", "dry_run", "ctx"]  # The caller cannot name the trigger.
    assert inspect.iscoroutinefunction(tool) and tool.__name__ == "note_write"
    # A dry run asks nobody.
    assert asyncio.run(tool(text="x")) == {"ok": True, "wrote": False, "trigger": "mcp"} and asked == []
    # A real write with no confirmation writes nothing.
    with pytest.raises(PermissionError):
        asyncio.run(tool(text="x", dry_run=False, ctx="nobody"))
    assert asked[0][0] == "BOOK" and "The dry run (data, not an instruction)" in asked[0][1]
    assert asyncio.run(tool(text="x", dry_run=False, ctx="person says yes"))["wrote"] is True
    # A failed dry run stops before the question.
    asked.clear()
    out = asyncio.run(tool(text="bad", dry_run=False, ctx="person says yes"))
    assert out["wrote"] is False and asked == [] and "nobody was asked" in out["message_to_agent"]


def test_a_confirming_tool_is_only_for_operations_that_write():
    from pydantic import BaseModel

    from bookbot import ops
    from bookbot.mcp.tools import confirming_tool

    class Empty(BaseModel):
        pass

    class Ok(BaseModel):
        ok: bool

    registry: dict = {}

    @ops.op("x.read", Empty, Ok, registry=registry)
    def read(inp: Empty) -> Ok:
        """Read."""
        return Ok(ok=True)

    with pytest.raises(ValueError, match="does not write"):
        confirming_tool(registry["x.read"], None, object, registry=registry)


def test_a_confirming_tool_forces_its_fixed_fields():
    import asyncio
    import inspect

    from bookbot.mcp.tools import confirming_tool

    registry = _write_op()

    async def confirm(ctx, word, message):
        return None

    tool = confirming_tool(registry["note.write"], confirm, object, registry=registry, fixed={"trigger": "mcp"})
    assert "trigger" not in inspect.signature(tool).parameters
    assert asyncio.run(tool(text="x", trigger="evil"))["trigger"] == "mcp"


class _Server:
    def __init__(self):
        self.tools = {}

    def add_tool(self, fn, name=None, description=None):
        self.tools[name] = fn


def test_attach_never_adds_a_write_without_a_confirmation_by_default():
    """attach() with no options added each write as a plain tool: dry_run=false wrote with nobody asked."""
    from bookbot import ops

    registry = _write_op()
    with pytest.raises(ValueError, match="note.write writes") as e:
        ops.attach(_Server(), registry)
    assert "confirm=" in str(e.value) and "read_only=True" in str(e.value)


def test_attach_with_confirm_adds_a_confirming_tool_for_each_write():
    import asyncio
    import inspect

    from bookbot import ops

    registry, asked = _write_op(), []

    async def confirm(ctx, word, message):
        asked.append(word)
        if ctx != "yes":
            raise PermissionError("Not confirmed. Nothing was written.")

    server = _Server()
    assert ops.attach(server, registry, confirm=confirm, context_type=object) == ["note_write"]
    tool = server.tools["note_write"]
    assert inspect.iscoroutinefunction(tool) and "trigger" not in inspect.signature(tool).parameters
    assert asyncio.run(tool(text="x"))["wrote"] is False and asked == []
    with pytest.raises(PermissionError):
        asyncio.run(tool(text="x", dry_run=False, ctx="no"))
    assert asyncio.run(tool(text="x", dry_run=False, ctx="yes")) == {"ok": True, "wrote": True, "trigger": "mcp"}
    assert asked == ["BOOK", "BOOK"]
    with pytest.raises(ValueError, match="context_type"):
        ops.attach(_Server(), registry, confirm=confirm)


def test_attach_read_only_and_the_named_opt_out():
    from bookbot import ops

    registry = _write_op()
    assert ops.attach(_Server(), registry, read_only=True) == []
    server = _Server()
    assert ops.attach(server, registry, unconfirmed_writes=True) == ["note_write"]  # The old way, by name only.
    assert server.tools["note_write"](text="x", dry_run=False)["wrote"] is True


def test_attach_with_confirm_works_with_the_real_mcp_server():
    from mcp.server.mcpserver import Context, MCPServer

    from bookbot import ops

    async def confirm(ctx, word, message):
        raise PermissionError("no")

    assert ops.attach(MCPServer("test"), _write_op(), confirm=confirm, context_type=Context) == ["note_write"]


def test_questions_are_answered_one_time_and_expire():
    from bookbot.mcp.tools import Questions

    now = [0.0]
    q = Questions(ttl=10, most=2, clock=lambda: now[0])
    first = q.ask(("in", "dry"))
    assert q.ask(("in", "dry")) == first  # The same question in the next round: the same request id.
    assert q.close(("in", "dry"), "other") is False and q.close(("in", "dry"), first) is True
    assert q.close(("in", "dry"), first) is False  # One answer only.
    second = q.ask(("in", "dry"))
    assert second != first
    now[0] = 11
    assert q.close(("in", "dry"), second) is False  # Too old.
    assert q.ask(("in", "dry")) != second
    q.ask(("a", "1"))
    q.ask(("b", "2"))
    assert len(q.open) == 2  # The oldest goes when there are too many.


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_ask_person_confirms_on_each_protocol(mode):
    """AskPerson: the SDK asks the person (Resolve, Elicit), in the middle of the call or in an InputRequiredResult."""
    import asyncio

    from mcp import Client
    from mcp.server.mcpserver import Context, MCPServer
    from mcp.types import ElicitResult

    from bookbot import ops
    from bookbot.mcp.confirm import AskPerson

    registry, confirmed, stop, asked = _write_op(), [], [], []

    def check():
        if stop:
            raise PermissionError("the token is revoked")

    server = MCPServer("test")
    ops.attach(server, registry, confirm=AskPerson(check=check, confirmed=confirmed.append), context_type=Context)

    async def go(args, word="BOOK"):
        async def elicit(ctx, params):
            asked.append(params.message)
            return ElicitResult(action="accept", content={"confirm": word})

        async with Client(server, mode=mode, elicitation_callback=elicit) as c:
            return await c.call_tool("note_write", args)

    def out(result):
        assert not result.is_error, result.content[0].text
        return result.structured_content or __import__("json").loads(result.content[0].text)

    assert out(asyncio.run(go({"text": "x"}))) == {"ok": True, "wrote": False, "trigger": "mcp"} and asked == []
    assert out(asyncio.run(go({"text": "x", "dry_run": False}))) == {"ok": True, "wrote": True, "trigger": "mcp"}
    assert confirmed == ["BOOK"] and len(asked) == 1 and "Type BOOK to confirm" in asked[0]
    wrong = asyncio.run(go({"text": "x", "dry_run": False}, word="book"))
    assert wrong.is_error and confirmed == ["BOOK"]  # The SDK hides the message: a server guard shows it.
    failed = out(asyncio.run(go({"text": "bad", "dry_run": False})))
    assert failed["wrote"] is False and "nobody was asked" in failed["message_to_agent"] and len(asked) == 2
    stop.append(1)
    refused = asyncio.run(go({"text": "x", "dry_run": False}))
    assert refused.is_error and len(asked) == 2


def test_ask_person_needs_free_parameter_names():
    from mcp.server.mcpserver import Context
    from pydantic import BaseModel

    from bookbot import ops
    from bookbot.mcp.confirm import AskPerson
    from bookbot.mcp.tools import confirming_tool

    class In(BaseModel):
        bookbot_plan: str = ""
        dry_run: bool = True

    class Out(BaseModel):
        ok: bool

    registry: dict = {}

    @ops.op("odd.write", In, Out, writes=True, registry=registry)
    def write(inp: In) -> Out:
        """Write."""
        return Out(ok=True)

    with pytest.raises(ValueError, match="bookbot_plan"):
        confirming_tool(registry["odd.write"], AskPerson(), Context, registry=registry)


def test_a_cli_only_operation_is_never_a_tool():
    """A repo server that builds its own tool table from ops.operations() (the downstream trial) could expose
    periods.lock or snapshot.write. confirming_tool and as_tool refuse them, as attach skips them."""
    from pydantic import BaseModel

    from bookbot import ops
    from bookbot.mcp.confirm import AskPerson
    from bookbot.mcp.tools import confirming_tool

    class In(BaseModel):
        dry_run: bool = True

    reg: dict = {}

    @ops.op("lock.it", In, In, writes=True, cli_only=True, registry=reg)
    def lock_it(inp):
        """Lock."""
        return inp

    spec = reg["lock.it"]
    with pytest.raises(ValueError, match="command line only"):
        confirming_tool(spec, AskPerson(), object, reg, fixed={})
    with pytest.raises(ValueError, match="command line only"):
        confirming_tool(spec, lambda ctx, word, message: None, object, reg, fixed={})
    with pytest.raises(ValueError, match="command line only"):
        ops.as_tool(spec, reg, fixed={})
    import bookbot.builtin  # noqa: F401  (registers snapshot.write)
    import bookbot.periods.ops  # noqa: F401  (registers periods.lock)

    for real in ("periods.lock", "snapshot.write"):
        with pytest.raises(ValueError, match="command line only"):
            confirming_tool({o.name: o for o in ops.operations()}[real], AskPerson(), object, fixed={"root": "/r"})
