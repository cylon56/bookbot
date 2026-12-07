"""The operation registry. One typed function gives the CLI command, the MCP tool and the JSON output.

The first principle: an operation is a plain, deterministic function. An agent and a person call the
same code. An MCP tool is only a wrapper, so no logic exists that the CLI does not have.

  class In(BaseModel):
      book: str
  class Out(BaseModel):
      ok: bool

  @op("books.show", In, Out)
  def show(inp: In) -> Out:
      "Show one book."
      ...

  run("books.show", {"book": "biz"})        -> dict (validated input, validated output)
  bookbot books.show --book biz             -> one JSON line (cli)
  attach(server, confirm=f, context_type=C) -> each operation is an MCP tool (name books_show). A write asks a
                                            person for its word (see attach).
  render_docs()                             -> the Markdown tool list for agent docs

An operation that writes (writes=True) must have a `dry_run: bool = True` input field: a write is never the default.

One operation, four surfaces, the same result on each (call() is the one door for the API and the interface):
  cli   `bookbot <name>`. A person at a terminal. A real write needs --no-dry-run, and the person types the word
        of the operation at the terminal (see cli). A process with no terminal cannot write, but for the
        scheduled run of the pipeline.
  mcp   A tool for an agent. The server guards it (token, audit) and asks a person for the word of a real write.
  api   HTTP with JSON (the Fava extension bookbot.fava.ops_ext, or any server that calls call()).
  ui    A button in the interface, for the operations that have a `ui` label. It calls the api.
On the api and ui surfaces a real write needs the confirmation word of the operation in the request. So a script or
a page cannot write by accident: a person sees the dry run first, then gives the word.

An operation with cli_only=True is a command for a person at a terminal only (for example one that reads a secret
from the terminal). attach() does not make it a tool, and call() refuses it on every surface.
"""

import argparse
import contextvars
import inspect
import json
import os
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError

from bookbot.config import find_root
from bookbot.generated import replace_file


@dataclass(frozen=True)
class Op:
    name: str
    fn: Callable[[Any], Any]
    input: type[BaseModel]
    output: type[BaseModel]
    writes: bool
    help: str
    ui: str = ""  # The label of its button in the interface. Empty: not in the interface.
    confirm: str = ""  # The word that a real write needs on the api and ui surfaces.
    cli_only: bool = False  # True: the command line only. Never an MCP tool, never on the api or ui surface.

    @property
    def tool_name(self) -> str:
        return tool_name(self.name)


def tool_name(name: str) -> str:
    """The MCP tool name of an operation: `books.list` is `books_list`. Two operations never share one."""
    return name.replace(".", "_").replace("-", "_")


class OpError(Exception):
    """A problem that the caller can fix (bad input, unknown operation). The message says what to do."""


_REGISTRY: dict[str, Op] = {}
# While the catalog imports a module of books.yaml `operations`, an operation whose name is taken is refused alone:
# the reason goes to this list, and the rest of the module loads. Outside of it, a taken name is a ValueError.
REFUSED: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("bookbot_ops_refused", default=None)


SURFACES = ("cli", "mcp", "api", "ui")
CONFIRM_WORD = "BOOK"


def op(name: str, input: type[BaseModel], output: type[BaseModel], *, writes: bool = False, ui: str = "",
       confirm: str = CONFIRM_WORD, cli_only: bool = False, registry: dict[str, Op] | None = None) -> Callable:
    """Register a function as an operation. The first line of its docstring is the help text."""

    def register(fn: Callable) -> Callable:
        reg = _REGISTRY if registry is None else registry
        if name in reg:
            refused = REFUSED.get()
            if refused is None:
                raise ValueError(f"operation {name!r} is registered two times")
            owner = getattr(reg[name].fn, "__module__", "?")
            refused.append(f"operation {name!r} of {getattr(fn, '__module__', '?')} is not loaded: {owner} already "
                           "has an operation of that name. Rename it.")
            return fn
        tool = tool_name(name)
        clash = next((o for o in reg.values() if o.tool_name == tool), None)
        if clash is not None:  # Two names with one MCP tool name: an agent would call the wrong one.
            why = (f"operation {name!r} has the MCP tool name {tool!r}, and so has {clash.name!r} "
                   f"({getattr(clash.fn, '__module__', '?')}). Rename one of them.")
            refused = REFUSED.get()
            if refused is None:
                raise ValueError(why)
            refused.append(f"{why} {name!r} is not loaded.")
            return fn
        doc = inspect.getdoc(fn) or ""
        if not doc:
            raise ValueError(f"operation {name!r} needs a docstring: it is the help text of the tool")
        if writes:
            field = input.model_fields.get("dry_run")
            if field is None or field.annotation is not bool or field.default is not True:
                raise ValueError(f"operation {name!r} writes, so its input needs `dry_run: bool = True`")
        if cli_only and ui:
            raise ValueError(f"operation {name!r} is for the command line only, so it has no button")
        reg[name] = Op(name, fn, input, output, writes, doc, ui, confirm if writes else "", cli_only)
        return fn

    return register


def operations(registry: dict[str, Op] | None = None) -> list[Op]:
    reg = _REGISTRY if registry is None else registry
    return [reg[k] for k in sorted(reg)]


def run(name: str, data: dict | None = None, registry: dict[str, Op] | None = None) -> dict:
    """Validate the input, call the operation, validate the output. The result is plain JSON data."""
    reg = _REGISTRY if registry is None else registry
    if name not in reg:
        raise OpError(f"no operation {name!r}. Operations: {', '.join(sorted(reg)) or 'none'}")
    spec = reg[name]
    try:
        inp = spec.input.model_validate(data or {})
    except ValidationError as e:
        raise OpError(f"{name}: bad input: " + "; ".join(
            f"{'.'.join(map(str, err['loc'])) or 'input'}: {err['msg']}" for err in e.errors())) from None
    out = spec.fn(inp)
    return spec.output.model_validate(out).model_dump(mode="json")


def call(name: str, data: dict | None = None, *, surface: str = "api", confirm: str = "",
         registry: dict[str, Op] | None = None) -> dict:
    """Run an operation for the api or ui surface. A real write (dry_run false) needs the confirmation word."""
    reg = _REGISTRY if registry is None else registry
    if surface not in SURFACES:
        raise OpError(f"no surface {surface!r}. Surfaces: {', '.join(SURFACES)}")
    spec = reg.get(name)
    if spec is None:
        raise OpError(f"no operation {name!r}. Operations: {', '.join(sorted(reg)) or 'none'}")
    if spec.cli_only:
        raise OpError(f"{name} is for the command line only. Run `bookbot {name}` in a terminal")
    if surface == "ui" and not spec.ui:
        raise OpError(f"{name} is not an operation of the interface")
    data = dict(data or {})
    if spec.writes and data.get("dry_run", True) is not True and surface in ("api", "ui") and confirm != spec.confirm:
        raise OpError(f"{name} writes. Run it as a dry run first, then send the word {spec.confirm!r} to confirm.")
    return run(name, data, reg)


def shown_inputs(spec: Op, data: dict, hidden: tuple[str, ...] | list[str] = ()) -> dict:
    """The inputs of a real write that a person must see before confirming it: each input that is not its default,
    as JSON data (keys sorted). `dry_run` and `hidden` (the fields that the surface fixes, such as `root` and
    `trigger` on MCP) are left out.

    A confirmation shows these next to the dry run. So an input that the dry run of an operation does not echo
    (for example `only` of pipeline.execute) is still in front of the person. Raise OpError for a bad input."""
    try:
        inp = spec.input.model_validate(data)
    except ValidationError as e:
        raise OpError(f"{spec.name}: bad input: " + "; ".join(
            f"{'.'.join(map(str, err['loc'])) or 'input'}: {err['msg']}" for err in e.errors())) from None
    skip = {"dry_run", *hidden}
    return {k: v for k, v in sorted(inp.model_dump(mode="json", exclude_defaults=True).items()) if k not in skip}


def describe(registry: dict[str, Op] | None = None, ui_only: bool = False) -> list[dict]:
    """Each operation as data: for an API client, and for the interface to draw a button and a form."""
    return [{"name": s.name, "tool": s.tool_name, "help": s.help, "writes": s.writes, "ui": s.ui,
             "confirm": s.confirm, "cli_only": s.cli_only, "input": s.input.model_json_schema(),
             "output": s.output.model_json_schema()}
            for s in operations(registry) if s.ui or not ui_only]


# The command line


def _plain(annotation) -> tuple[type | None, bool]:
    """(the simple type of a field or None, is it a list). Optional[X] counts as X."""
    if get_origin(annotation) in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        annotation = args[0] if len(args) == 1 else None
    if get_origin(annotation) is list:
        inner = get_args(annotation)[0] if get_args(annotation) else str
        return (inner if inner in (str, int, float) else None), True
    return (annotation if annotation in (str, int, float, bool) else None), False


OUT_DEST = "cli_out_file"  # Not an input field of an operation: the command line takes it away.


def write_out(path: str, text: str) -> None:
    """Write the result line to a file in one step: a reader never sees a file that is half written. The temp file
    has a random name, and a symlink at the path is replaced, not followed."""
    replace_file(path, text + "\n")


def _parser(spec: Op) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"bookbot {spec.name}", description=spec.help)
    ap.add_argument("--json", dest="json_input", default=None, help="the whole input as one JSON object")
    ap.add_argument("--out", dest=OUT_DEST, default=None, metavar="FILE",
                    help="also write the JSON result to this file (the file changes in one step)")
    for fname, field in spec.input.model_fields.items():
        flag, (kind, many) = "--" + fname.replace("_", "-"), _plain(field.annotation)
        text = field.description or ""
        if kind is bool:
            ap.add_argument(flag, dest=fname, action=argparse.BooleanOptionalAction, default=None, help=text)
        elif kind is not None:
            ap.add_argument(flag, dest=fname, type=kind, nargs="*" if many else None, default=None, help=text)
        # A field with a complex type is given with --json only.
    return ap


# A real write on the command line: the person types the word at the terminal


TTY = "/dev/tty"  # The terminal of the person. A test points it elsewhere.
STRONG_WORDS = {  # An input that makes a write stronger, and the word that it needs instead of the word of the op.
    "relock": lambda data: f"RELOCK {str(data.get('period', '')).strip()}".strip(),
    "allow_closed_change": lambda data: "CHANGE CLOSED",
    "first": lambda data: "SNAPSHOT FIRST",  # snapshot.write with no file: nothing to compare with.
}


class NoTerminal(Exception):
    """The process has no terminal to ask the person."""


def scheduled_run(spec: Op, data: dict) -> bool:
    """True for the one real write that needs no word on the command line: `pipeline.execute` with no `only` and no
    `everything`. It runs the steps that are due, as the scheduler (cron, launchd, a routine) and pipeline.run do.
    An agent that runs it does no more than the next scheduled run does."""
    return spec.name == "pipeline.execute" and not data.get("only") and not data.get("everything")


def cli_word(spec: Op, data: dict) -> str:
    """The word that a real write needs on the command line: the word of the operation, or a stronger one for
    a relock (RELOCK <period>) and for a change of a closed period (CHANGE CLOSED)."""
    for key, word in STRONG_WORDS.items():
        if data.get(key) not in (None, False, "", "false", "False", 0):
            return word(data)
    return spec.confirm


def ask_terminal(word: str, text: str) -> str:
    """Show text on the terminal of the person and read one line from it. Raise NoTerminal when the process has no
    terminal (cron, a pipe with no terminal, a tool of an agent that runs commands with no terminal)."""
    try:
        fd = os.open(TTY, os.O_RDWR | os.O_NOCTTY)
    except OSError:
        raise NoTerminal from None
    try:
        if not os.isatty(fd):
            raise NoTerminal
        os.write(fd, f"{text}\nType {word} to confirm (anything else stops): ".encode())
        line = b""
        while not line.endswith(b"\n") and len(line) < 1000:
            chunk = os.read(fd, 1000)
            if not chunk:
                break
            line += chunk
        return line.decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def confirm_on_terminal(spec: Op, data: dict, reg: dict[str, Op],
                        ask: Callable[[str, str], str]) -> tuple[dict, int] | None:
    """Run the dry run, show it with the arguments on the terminal, and ask the person for the word. None: the
    person typed it and the dry run did not change. Else (the result to print, the exit code): nothing was written.
    Raise OpError for a bad input."""
    preview = run(spec.name, {**data, "dry_run": True}, reg)
    if preview.get("ok") is False:
        return preview, 1  # The dry run is not ok: nobody is asked.
    word = cli_word(spec, data)
    shown = shown_inputs(spec, data)
    text = (f"bookbot {spec.name}: {spec.help.splitlines()[0]}\n"
            f"Arguments: {json.dumps(shown, sort_keys=True) if shown else 'none (each input has its default)'}\n"
            f"The dry run gave:\n{json.dumps(preview, sort_keys=True, indent=1)}")
    try:
        answer = ask(word, text)
    except NoTerminal:
        return {"ok": False, "error": (
            f"{spec.name} writes. On the command line a real write needs the person to type {word} at a terminal, and "
            "this process has none. Nothing was written. Run the command in your own terminal. (An agent gives the "
            "person the command; it does not run it.)")}, 2
    if answer.strip() != word:
        return {"ok": False, "error": f"The person did not type {word}. Nothing was written."}, 2
    if run(spec.name, {**data, "dry_run": True}, reg) != preview:
        return {"ok": False, "error": "The dry run changed after the question. Nothing was written. Run it again."}, 2
    return None


def cli(argv: list[str] | None = None, registry: dict[str, Op] | None = None,
        ask: Callable[[str, str], str] | None = None) -> int:
    """`bookbot <operation> [--field value ...] [--json '{...}'] [--out FILE]`. Prints one JSON line. Exit 0, 1 (not
    ok) or 2. `--out FILE` also writes that line to a file (see write_out). `bookbot help --json` prints the
    operations as data: for each one its name, `writes`, help text and schemas (see describe).

    A real write (--no-dry-run) shows the dry run on the terminal and needs the person to type a word there
    (confirm_on_terminal, ask_terminal): the word of the operation, RELOCK <period> for a relock, CHANGE CLOSED for
    --allow-closed-change. With no terminal it is refused (exit 2). The one exception is the scheduled run
    (scheduled_run). ask: a function (word, text) -> the typed line, in place of the terminal."""
    argv = list(sys.argv[1:] if argv is None else argv)
    reg = _REGISTRY if registry is None else registry
    if argv and argv[0] in ("-h", "--help", "help") and "--json" in argv[1:]:
        from bookbot import __version__
        print(json.dumps({"ok": True, "bookbot_version": __version__, "operations": describe(reg)}, sort_keys=True))
        return 0
    if not argv or argv[0] in ("-h", "--help", "help"):
        width = max((len(n) for n in reg), default=0)
        print(f"{'init':<{width}}  Make a new books repo: bookbot init DIR [--demo]. It needs no books.yaml.")
        print(f"{'mcp':<{width}}  The MCP server and its tokens: bookbot mcp serve, bookbot mcp token mint|list|revoke.")
        for spec in operations(reg):
            print(f"{spec.name:<{width}}  {'(writes) ' if spec.writes else ''}{spec.help.splitlines()[0]}")
        return 0
    name, rest = argv[0], argv[1:]
    if name not in reg:
        print(json.dumps({"ok": False, "error": f"no operation {name!r}. Run `bookbot help`."}))
        return 2
    args = vars(_parser(reg[name]).parse_args(rest))
    out_file = args.pop(OUT_DEST)
    data = json.loads(args.pop("json_input") or "{}")
    data.update({k: v for k, v in args.items() if v is not None})
    spec = reg[name]
    try:
        refused = None
        if spec.writes and data.get("dry_run", True) is not True and not scheduled_run(spec, data):
            refused = confirm_on_terminal(spec, data, reg, ask or ask_terminal)
        if refused is not None:
            print(json.dumps(refused[0], sort_keys=True))
            if out_file:
                write_out(out_file, json.dumps(refused[0], sort_keys=True))
            return refused[1]
        out = run(name, data, reg)
    except OpError as e:
        out = {"ok": False, "error": str(e)}
        print(json.dumps(out))
        if out_file:
            write_out(out_file, json.dumps(out))
        return 2
    print(json.dumps(out, sort_keys=True))
    if out_file:
        write_out(out_file, json.dumps(out, sort_keys=True))
    return 0 if out.get("ok", True) else 1


# MCP and docs


def surface_fixed(spec: Op, fixed: dict | None = None, trigger: str = "mcp") -> dict:
    """The input values that an MCP surface forces for an operation: `fixed`, and two fields that are never open.
      root     Not in `fixed`: the repo of the server (find_root(), read one time, here). A caller that can name the
               root can point an operation at a folder with its own books.yaml, and some operations run the commands
               that this file names.
      trigger  Not in `fixed`: the value of `trigger`. A caller that can name the trigger can run a step that the
               `triggers` of the step keep for another surface."""
    out = {k: v for k, v in (fixed or {}).items() if k in spec.input.model_fields}
    if "root" in spec.input.model_fields and "root" not in out:
        try:
            out["root"] = str(find_root())
        except FileNotFoundError as e:
            raise OpError(f"{spec.name} has a `root` input and a tool never leaves it open. {e}. "
                          "Give fixed={'root': <the repo root>}.") from None
    if "trigger" in spec.input.model_fields and "trigger" not in out:
        out["trigger"] = trigger
    return out


def as_tool(spec: Op, registry: dict[str, Op] | None = None, fixed: dict | None = None) -> Callable:
    """A function with one keyword parameter for each input field, so an MCP server can read its schema.
    fixed: input values that the surface sets and the caller cannot give (for example the repo root). A fixed field
    is not in the signature, so the caller cannot name it, and its value is forced at each call. The fields `root`
    and `trigger` are always fixed (see surface_fixed). An operation for the command line only (cli_only) is never a
    tool: ValueError."""
    if spec.cli_only:
        raise ValueError(f"{spec.name} is for the command line only: it is never an MCP tool")
    fixed = surface_fixed(spec, fixed)

    def tool(**kwargs):
        return run(spec.name, {**kwargs, **fixed}, registry)

    params = [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY, annotation=f.annotation,
                                default=inspect.Parameter.empty if f.is_required() else f.get_default(
                                    call_default_factory=True))
              for n, f in spec.input.model_fields.items() if n not in fixed]
    tool.__signature__ = inspect.Signature(params, return_annotation=dict)
    tool.__annotations__ = {**{p.name: p.annotation for p in params}, "return": dict}
    tool.__name__, tool.__doc__ = spec.tool_name, spec.help
    return tool


def attach(server, registry: dict[str, Op] | None = None, wrap: Callable[[Callable], Callable] | None = None,
           read_only: bool = False, fixed: dict | None = None, *, confirm: Callable | None = None,
           context_type: type | None = None, unconfirmed_writes: bool = False) -> list[str]:
    """Add each operation to an MCP server as a tool. Returns the tool names.

    wrap: the server's guard (auth, audit). It gets each tool function; a write tool with `confirm` is async.
    fixed: input values that the caller cannot give (see as_tool). A server fixes `root`. If it does not, the root is
    the repo of the server (find_root() at this call): a caller can never point an operation at another folder.

    An operation that writes needs a person to confirm each real write. Give one of:
      confirm=, context_type=   Each write is a confirming tool (bookbot.mcp.tools.confirming_tool): a dry run runs
                                at once; a real write runs the dry run, then asks the person for the word. confirm is
                                a bookbot.mcp.confirm.AskPerson (it asks on each MCP protocol version), or a function
                                confirm(ctx, word, message) (it asks in the middle of the call: MCP 2025-11-25 and
                                before only). context_type is the Context class of the MCP SDK.
      read_only=True            Add no write.
      unconfirmed_writes=True   Add each write as a plain tool: an agent can write with nobody asked. Do not use it
                                for a server that an agent calls. It exists for a test or a server that confirms in
                                its own way.
    With none of them, a registry that has a write is an error (ValueError). It is never a silent default."""
    writes = [s.name for s in operations(registry) if s.writes and not s.cli_only]
    if writes and not read_only:
        if confirm is None and not unconfirmed_writes:
            raise ValueError(
                f"{', '.join(writes)} {'writes' if len(writes) == 1 else 'write'}. A real write through MCP needs a "
                "person to confirm it. Give confirm= and context_type= (each write asks for its word), or "
                "read_only=True (no write tools). unconfirmed_writes=True adds them with no confirmation: an agent "
                "can then write alone.")
        if confirm is not None and context_type is None:
            raise ValueError("confirm= needs context_type=: the Context class of the MCP SDK (the server injects it)")
    names = []
    for spec in operations(registry):
        if spec.cli_only or (read_only and spec.writes):
            continue
        if spec.tool_name in names:  # A registry made without op() can still have two.
            raise ValueError(f"two operations have the MCP tool name {spec.tool_name!r}, one of them {spec.name!r}. "
                             "Rename one of them.")
        if spec.writes and confirm is not None:
            from bookbot.mcp.tools import confirming_tool  # The kit has no MCP SDK import, so this is cheap.

            fn = confirming_tool(spec, confirm, context_type, registry, fixed=fixed)
        else:
            fn = as_tool(spec, registry, fixed)
        server.add_tool(wrap(fn) if wrap else fn, name=spec.tool_name, description=spec.help)
        names.append(spec.tool_name)
    return names


def render_docs(registry: dict[str, Op] | None = None) -> str:
    """The Markdown list of the operations, for agent docs. It is generated, so it cannot go out of date."""
    lines = ["| Operation | MCP tool | Writes | What it does | Input |", "|---|---|---|---|---|"]
    for spec in operations(registry):
        fields = ", ".join(f"`{n}`" + ("" if f.is_required() else "?") for n, f in spec.input.model_fields.items())
        lines.append(f"| `{spec.name}` | {'none (command line only)' if spec.cli_only else f'`{spec.tool_name}`'} | "
                     f"{'yes' if spec.writes else 'no'} | "
                     f"{spec.help.splitlines()[0]} | {fields or 'none'} |")
    return "\n".join(lines) + "\n"
