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
    assert asked[0][0] == "BOOK" and "The dry run gave" in asked[0][1]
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
