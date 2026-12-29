"""The operation registry: one typed function gives the CLI command, the MCP tool and the JSON output."""

import inspect
import json

import pytest
from pydantic import BaseModel, Field

from bookbot import ops


class AddIn(BaseModel):
    a: int
    b: int = Field(2, description="the second number")
    tags: list[str] = []


class AddOut(BaseModel):
    ok: bool
    total: int


class WriteIn(BaseModel):
    text: str
    dry_run: bool = True


@pytest.fixture
def reg():
    registry: dict = {}

    @ops.op("math.add", AddIn, AddOut, registry=registry)
    def add(inp: AddIn) -> AddOut:
        """Add two numbers."""
        return AddOut(ok=inp.a + inp.b >= 0, total=inp.a + inp.b)

    @ops.op("note.write", WriteIn, AddOut, writes=True, registry=registry)
    def write(inp: WriteIn) -> AddOut:
        """Write a note."""
        return AddOut(ok=True, total=0 if inp.dry_run else 1)

    return registry


def test_run_validates_input_and_output(reg):
    assert ops.run("math.add", {"a": 1}, reg) == {"ok": True, "total": 3}
    with pytest.raises(ops.OpError, match="a: Field required"):
        ops.run("math.add", {}, reg)
    with pytest.raises(ops.OpError, match="no operation"):
        ops.run("nope", {}, reg)


def test_cli_prints_one_json_line_and_sets_the_exit_code(reg, capsys):
    assert ops.cli(["math.add", "--a", "1", "--b", "5", "--tags", "x", "y"], reg) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "total": 6}
    assert ops.cli(["math.add", "--json", '{"a": -9}'], reg) == 1  # ok is false
    capsys.readouterr()
    assert ops.cli(["math.add"], reg) == 2
    assert "bad input" in json.loads(capsys.readouterr().out)["error"]
    assert ops.cli(["help"], reg) == 0
    assert "(writes) Write a note." in capsys.readouterr().out


def test_a_write_is_a_dry_run_by_default(reg, capsys):
    assert ops.run("note.write", {"text": "x"}, reg)["total"] == 0
    assert ops.cli(["note.write", "--text", "x", "--no-dry-run"], reg) == 0
    assert json.loads(capsys.readouterr().out)["total"] == 1


def test_a_cli_write_needs_no_word(reg, capsys):
    """The command line is the surface of the person: --no-dry-run writes, with no terminal and no word."""
    assert ops.cli(["note.write", "--text", "x", "--no-dry-run"], reg) == 0
    assert json.loads(capsys.readouterr().out)["total"] == 1


def test_a_writing_operation_needs_a_dry_run_field():
    with pytest.raises(ValueError, match="dry_run"):
        @ops.op("bad.write", AddIn, AddOut, writes=True, registry={})
        def bad(inp):
            """Write."""


def test_an_operation_needs_a_docstring_and_a_unique_name(reg):
    with pytest.raises(ValueError, match="docstring"):
        ops.op("no.doc", AddIn, AddOut, registry={})(lambda inp: None)
    with pytest.raises(ValueError, match="two times"):
        @ops.op("math.add", AddIn, AddOut, registry=reg)
        def again(inp):
            """Again."""


def test_two_operations_never_share_one_mcp_tool_name():
    """`a.b_c` and `a_b.c` are both the tool `a_b_c`. The second one is refused when it registers."""
    registry: dict = {}

    @ops.op("a.b_c", AddIn, AddOut, registry=registry)
    def first(inp):
        """First."""

    with pytest.raises(ValueError, match="MCP tool name 'a_b_c'.*'a.b_c'"):
        @ops.op("a_b.c", AddIn, AddOut, registry=registry)
        def second(inp):
            """Second."""
    with pytest.raises(ValueError, match="MCP tool name 'a_b_c'"):
        @ops.op("a-b.c", AddIn, AddOut, registry=registry)
        def third(inp):
            """Third."""
    assert list(registry) == ["a.b_c"]


def test_attach_refuses_two_tools_with_one_name(reg):
    """A registry made by hand (not by op()) can still have two: attach() refuses it."""
    spec = reg["math.add"]
    hand = {"math.add": spec, "math_add": ops.Op("math_add", spec.fn, AddIn, AddOut, False, "Add.")}

    class Server:
        def add_tool(self, fn, name=None, description=None):
            pass

    with pytest.raises(ValueError, match="MCP tool name 'math_add'"):
        ops.attach(Server(), hand, read_only=True)


def test_as_tool_has_the_signature_of_the_input_model(reg):
    tool = ops.as_tool(reg["math.add"], reg)
    sig = inspect.signature(tool)
    assert list(sig.parameters) == ["a", "b", "tags"]
    assert sig.parameters["a"].default is inspect.Parameter.empty and sig.parameters["b"].default == 2
    assert tool(a=1, b=1) == {"ok": True, "total": 2} and tool.__name__ == "math_add"


def test_attach_adds_each_tool_and_read_only_skips_writes(reg):
    class Server:
        def __init__(self):
            self.tools = {}

        def add_tool(self, fn, name=None, description=None):
            self.tools[name] = fn

    server = Server()
    assert ops.attach(server, reg, unconfirmed_writes=True) == ["math_add", "note_write"]
    assert server.tools["math_add"](a=2) == {"ok": True, "total": 4}
    assert ops.attach(Server(), reg, read_only=True) == ["math_add"]
    with pytest.raises(ValueError, match="note.write writes"):  # No silent write tool (test_mcp.py).
        ops.attach(Server(), reg)


def test_attach_works_with_the_real_mcp_server(reg):
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("test")
    assert ops.attach(server, reg, read_only=True) == ["math_add"]


def test_render_docs_lists_each_operation(reg):
    text = ops.render_docs(reg)
    assert "| `math.add` | `math_add` | no | Add two numbers. | `a`, `b`?, `tags`? |" in text
    assert "| `note.write` | `note_write` | yes |" in text


def test_call_needs_the_word_for_a_real_write_on_the_api_and_ui(reg):
    assert ops.call("note.write", {"text": "x"}, registry=reg)["total"] == 0  # A dry run needs no word.
    with pytest.raises(ops.OpError, match="send the word 'BOOK'"):
        ops.call("note.write", {"text": "x", "dry_run": False}, registry=reg)
    with pytest.raises(ops.OpError, match="send the word"):
        ops.call("note.write", {"text": "x", "dry_run": False}, confirm="book", registry=reg)
    assert ops.call("note.write", {"text": "x", "dry_run": False}, confirm="BOOK", registry=reg)["total"] == 1
    assert ops.call("math.add", {"a": 1}, registry=reg) == ops.run("math.add", {"a": 1}, reg)


def test_the_interface_runs_only_operations_with_a_label(reg):
    with pytest.raises(ops.OpError, match="not an operation of the interface"):
        ops.call("math.add", {"a": 1}, surface="ui", registry=reg)
    with pytest.raises(ops.OpError, match="no surface"):
        ops.call("math.add", {"a": 1}, surface="fax", registry=reg)


def test_describe_gives_the_schema_for_an_api_client(reg):
    rows = {r["name"]: r for r in ops.describe(reg)}
    assert rows["note.write"]["writes"] and rows["note.write"]["confirm"] == "BOOK"
    assert rows["math.add"]["input"]["required"] == ["a"] and rows["math.add"]["confirm"] == ""
    assert ops.describe(reg, ui_only=True) == []


def test_a_fixed_field_is_not_in_the_signature_and_the_caller_cannot_set_it(reg):
    tool = ops.as_tool(reg["math.add"], reg, fixed={"b": 40, "not_a_field": 1})
    assert list(inspect.signature(tool).parameters) == ["a", "tags"]
    assert tool(a=1) == {"ok": True, "total": 41}
    assert tool(a=1, b=1) == {"ok": True, "total": 41}  # The fixed value wins over a value that a caller sends.


def test_attach_passes_the_fixed_fields_to_each_tool(reg):
    class Server:
        def __init__(self):
            self.tools = {}

        def add_tool(self, fn, name=None, description=None):
            self.tools[name] = fn

    server = Server()
    ops.attach(server, reg, fixed={"b": 10}, read_only=True)
    assert "b" not in inspect.signature(server.tools["math_add"]).parameters
    assert server.tools["math_add"](a=1)["total"] == 11


# For a wrapper of another repo


def test_help_json_lists_each_operation_with_its_writes_flag(reg, capsys):
    """A wrapper of another repo reads which operations write. It does not parse the help text."""
    import bookbot
    assert ops.cli(["help", "--json"], reg) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["bookbot_version"] == bookbot.__version__
    assert {o["name"]: o["writes"] for o in out["operations"]} == {"math.add": False, "note.write": True}
    assert all({"name", "writes", "help", "input", "output"} <= set(o) for o in out["operations"])
    assert ops.cli(["help"], reg) == 0 and "(writes) Write a note." in capsys.readouterr().out  # The text form stays.


def test_out_writes_the_same_line_to_a_file_in_one_step(reg, capsys, tmp_path):
    """`--out FILE`. The file is the printed line. No temporary file stays, and an old file is replaced whole."""
    target = tmp_path / "new" / "result.json"
    assert ops.cli(["math.add", "--a", "1", "--out", str(target)], reg) == 0
    assert target.read_text() == capsys.readouterr().out and json.loads(target.read_text()) == {"ok": True, "total": 3}
    assert ops.cli(["math.add", "--a", "-9", "--out", str(target)], reg) == 1  # Not ok: the file still has the result.
    assert json.loads(target.read_text())["ok"] is False
    assert ops.cli(["math.add", "--out", str(target)], reg) == 2  # Bad input: the file has the error.
    assert "bad input" in json.loads(target.read_text())["error"]
    assert [p.name for p in target.parent.iterdir()] == ["result.json"]
    assert "out" not in AddIn.model_fields and ops.OUT_DEST not in AddIn.model_fields


@pytest.mark.parametrize("surfaces,ui,expected", [
    (None, "", {"cli": True, "mcp": True, "api": True, "ui": False}),
    (None, "Add", {"cli": True, "mcp": True, "api": True, "ui": True}),
    (("cli",), "", {"cli": True, "mcp": False, "api": False, "ui": False}),
    (("cli", "api"), "", {"cli": True, "mcp": False, "api": True, "ui": False}),
    (("mcp",), "", {"cli": False, "mcp": True, "api": False, "ui": False}),
])
def test_each_surface_asks_on(surfaces, ui, expected, capsys):
    """One question for every surface: spec.on(surface). cli(), call() and attach() all ask it."""
    reg: dict = {}

    @ops.op("math.add", AddIn, AddOut, surfaces=surfaces, ui=ui, registry=reg)
    def add(inp):
        """Add."""
        return AddOut(ok=True, total=0)

    spec = reg["math.add"]
    assert {s: spec.on(s) for s in ops.SURFACES} == expected
    assert spec.cli_only is (surfaces == ("cli",))
    assert (ops.cli(["math.add", "--a", "1"], reg) == 0) is expected["cli"]
    capsys.readouterr()
    for surface in ("api", "ui"):
        if expected[surface]:
            assert ops.call("math.add", {"a": 1}, surface=surface, registry=reg)["ok"]
        else:
            with pytest.raises(ops.OpError):
                ops.call("math.add", {"a": 1}, surface=surface, registry=reg)

    class Server:
        def add_tool(self, fn, name=None, description=None):
            pass

    assert (ops.attach(Server(), reg, read_only=True) == ["math_add"]) is expected["mcp"]


def test_cli_only_is_short_for_the_cli_surface():
    reg: dict = {}

    @ops.op("x.y", AddIn, AddOut, cli_only=True, registry=reg)
    def fn(inp):
        """Do x."""

    assert reg["x.y"].surfaces == {"cli"} and reg["x.y"].cli_only
    assert ops.describe(reg)[0]["cli_only"] is True and ops.describe(reg)[0]["surfaces"] == ["cli"]
    with pytest.raises(ValueError, match="surfaces must be some of"):
        ops.op("x.z", AddIn, AddOut, surfaces=("cli", "fax"), registry=reg)
    with pytest.raises(ValueError, match="need ui"):
        @ops.op("x.w", AddIn, AddOut, surfaces=("cli", "api"), ui="W", registry=reg)
        def w(inp):
            """W."""


def test_the_surface_of_a_call_is_known_inside_the_operation_and_ends_with_it(reg):
    seen = []

    @ops.op("say.surface", AddIn, AddOut, ui="Say", registry=reg)
    def say(inp):
        """Say the surface."""
        seen.append(ops.current_surface())
        if inp.a < 0:
            raise ops.OpError("no")
        return AddOut(ok=True, total=0)

    ops.call("say.surface", {"a": 1}, surface="api", registry=reg)
    ops.call("say.surface", {"a": 1}, surface="ui", registry=reg)
    ops.cli(["say.surface", "--a", "1"], reg)
    ops.as_tool(reg["say.surface"], reg)(a=1)
    with pytest.raises(ops.OpError):
        ops.call("say.surface", {"a": -1}, registry=reg)
    assert seen == ["api", "ui", "cli", "", "api"] and ops.current_surface() == ""
