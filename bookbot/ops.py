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
  bookbot books.show --book biz             -> one JSON line (cli), or a short text for a person at a terminal
  attach(server, confirm=f, context_type=C) -> each operation is an MCP tool (name books_show). A write asks a
                                            person for its word (see attach).
  render_docs()                             -> the Markdown tool list for agent docs

An operation that writes (writes=True) must have a `dry_run: bool = True` input field: a write is never the default.

One operation, four surfaces, the same result on each (call() is the one door for the API and the interface):
  cli   `bookbot <name>`. A person at a terminal. A real write needs --no-dry-run, and some also need --confirm with
        their word (needs_word, see cli).
  mcp   A tool for an agent. The server guards it (token, audit) and asks a person for the word of a real write.
  api   HTTP with JSON (the Fava extension bookbot.fava.ops_ext, or any server that calls call()).
  ui    A button in the interface, for the operations that have a `ui` label. It calls the api.
current_surface() says inside an operation where the call came from. The caller cannot name it: call() and cli() do.
On the api and ui surfaces a real write needs the confirmation word of the operation in the request. So a script or
a page cannot write by accident: a person sees the dry run first, then gives the word.

Each operation has `surfaces`: the ones where it may show and run (default: all four). Each surface asks
`spec.on(surface)`: attach() adds only the operations on mcp, call() refuses one that is not on its surface, cli()
one that is not on cli. cli_only=True is short for surfaces=("cli",): a command for a person at a terminal only (for
example one that reads a secret from the terminal). `Op.cli_only` stays as a property.

The operations of the repo and of plugins are checked one by one when they load (bookbot.plugins): a taken name or
MCP tool name refuses that one operation, not its module.
"""

import argparse
import contextlib
import contextvars
import inspect
import json
import sys
import types
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Union, cast, get_args, get_origin

from pydantic import BaseModel, ValidationError

from bookbot.config import find_root
from bookbot.generated import replace_file
from bookbot.mcp.confirm import AskPerson

SURFACES = ("cli", "mcp", "api", "ui")
ALL_SURFACES = frozenset(SURFACES)
CONFIRM_WORD = "BOOK"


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
    # The surfaces that may show and run it. The catalog narrows it for a plugin (its manifest and the books.yaml grant).
    surfaces: frozenset = ALL_SURFACES
    plugin: str = "core"  # Who registered it: core, repo (books.yaml `operations`), or the name of a plugin.

    @property
    def cli_only(self) -> bool:
        """True: the command line only. Never an MCP tool, never on the api or ui surface."""
        return self.surfaces == frozenset({"cli"})

    def on(self, surface: str) -> bool:
        """True when the operation may show and run on this surface. The ui surface also needs a button label."""
        return surface in self.surfaces and (surface != "ui" or bool(self.ui))

    @property
    def tool_name(self) -> str:
        return tool_name(self.name)


def tool_name(name: str) -> str:
    """The MCP tool name of an operation: `books.list` is `books_list`. Two operations never share one."""
    return name.replace(".", "_").replace("-", "_")


class OpError(Exception):
    """A problem that the caller can fix (bad input, unknown operation). The message says what to do."""


_REGISTRY: dict[str, Op] = {}
# While the catalog (bookbot.plugins) imports a module of the repo or of a plugin, op() adds each operation to this
# list, not to _REGISTRY. The catalog then checks each one on its own (name, namespace, MCP tool name, surfaces) and
# keeps it or refuses it. So a taken name refuses one operation, never the module.
STAGING: contextvars.ContextVar[list[Op] | None] = contextvars.ContextVar("bookbot_ops_staging", default=None)


_SURFACE: contextvars.ContextVar[str] = contextvars.ContextVar("bookbot_ops_surface", default="")


def current_surface() -> str:
    """The surface of the operation that runs now, as call() or cli() set it. "" when it is not known (run() alone, as
    an MCP tool or a script calls it): an operation then keeps to its strictest limit."""
    return _SURFACE.get()


@contextlib.contextmanager
def _on_surface(surface: str) -> Iterator[None]:
    token = _SURFACE.set(surface)
    try:
        yield
    finally:
        _SURFACE.reset(token)


def op(name: str, input: type[BaseModel], output: type[BaseModel], *, writes: bool = False, ui: str = "",
       confirm: str = CONFIRM_WORD, surfaces: Iterable[str] | None = None, cli_only: bool = False,
       registry: dict[str, Op] | None = None) -> Callable:
    """Register a function as an operation. The first line of its docstring is the help text.
    surfaces: where it may show and run (default: all of SURFACES). cli_only=True is short for surfaces=("cli",)."""
    allowed = frozenset(("cli",) if cli_only else SURFACES if surfaces is None else surfaces)
    if not allowed or not allowed <= ALL_SURFACES:
        raise ValueError(f"operation {name!r}: surfaces must be some of {', '.join(SURFACES)}, not {sorted(allowed)}")

    def register(fn: Callable) -> Callable:
        doc = inspect.getdoc(fn) or ""
        if not doc:
            raise ValueError(f"operation {name!r} needs a docstring: it is the help text of the tool")
        if writes:
            field = input.model_fields.get("dry_run")
            if field is None or field.annotation is not bool or field.default is not True:
                raise ValueError(f"operation {name!r} writes, so its input needs `dry_run: bool = True`")
        if ui and allowed == frozenset({"cli"}):
            raise ValueError(f"operation {name!r} is for the command line only, so it has no button")
        if ui and "ui" not in allowed:
            raise ValueError(f"operation {name!r} has a button label, so its surfaces need ui")
        spec = Op(name, fn, input, output, writes, doc, ui, confirm if writes else "", allowed)
        staged = STAGING.get() if registry is None else None
        if staged is not None:
            staged.append(spec)  # The catalog checks it (bookbot.plugins).
            return fn
        reg = _REGISTRY if registry is None else registry
        why = clash(reg, spec)
        if why:
            raise ValueError(why)
        reg[name] = spec
        return fn

    return register


def clash(registry: dict[str, Op], spec: Op) -> str:
    """Why spec cannot join the registry: its name is taken, or its MCP tool name. Empty: it can."""
    if spec.name in registry:
        return f"operation {spec.name!r} is registered two times"
    other = next((o for o in registry.values() if o.tool_name == spec.tool_name), None)
    if other is not None:  # Two names with one MCP tool name: an agent would call the wrong one.
        return (f"operation {spec.name!r} has the MCP tool name {spec.tool_name!r}, and so has {other.name!r} "
                f"({getattr(other.fn, '__module__', '?')}). Rename one of them.")
    return ""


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
    if not spec.on(surface):
        raise OpError(f"{name} is not on the {surface} surface (its surfaces: {', '.join(sorted(spec.surfaces))}). "
                      "For a plugin, books.yaml plugins.<name>.surfaces grants them.")
    data = dict(data or {})
    if spec.writes and data.get("dry_run", True) is not True and surface in ("api", "ui") and confirm != spec.confirm:
        raise OpError(f"{name} writes. Run it as a dry run first, then send the word {spec.confirm!r} to confirm.")
    with _on_surface(surface):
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
             "confirm": s.confirm, "cli_only": s.cli_only, "surfaces": sorted(s.surfaces), "plugin": s.plugin,
             "input": s.input.model_json_schema(), "output": s.output.model_json_schema()}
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


# Not input fields of an operation: the command line takes them away.
OUT_DEST = "cli_out_file"
JSON_DEST, JSON_FILE_DEST = "cli_json", "cli_json_file"
CONFIRM_DEST = "cli_confirm"
# The writes that need their word on the command line too: they came with 0.7. The older ones need only --no-dry-run,
# as the scripts of their users have it.
CLI_WORDS = frozenset({"plan.apply", "cash.add"})
CLI_WORDS_OF_PLUGINS = frozenset({"simplefin.connect"})  # The same, for a plugin that bookbot ships.


def write_out(path: str, text: str) -> None:
    """Write the result line to a file in one step: a reader never sees a file that is half written. The temp file
    has a random name, and a symlink at the path is replaced, not followed."""
    replace_file(path, text + "\n")


def needs_word(spec: Op) -> bool:
    """A real write of this operation needs --confirm and its word on the command line."""
    return spec.writes and (spec.name in CLI_WORDS or spec.name in CLI_WORDS_OF_PLUGINS)


def _parser(spec: Op) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"bookbot {spec.name}", allow_abbrev=False, description=spec.help)
    ap.add_argument("--json", dest=JSON_DEST, action="append", default=None, metavar="JSON",
                    help="the whole input as one JSON object; - reads it from standard input")
    ap.add_argument("--json-file", dest=JSON_FILE_DEST, action="append", default=None, metavar="PATH",
                    help="read the JSON object from this UTF-8 file (PowerShell takes the quotes out of --json)")
    ap.add_argument("--out", dest=OUT_DEST, default=None, metavar="FILE",
                    help="also write the JSON result to this file (the file changes in one step)")
    if needs_word(spec):
        ap.add_argument("--confirm", dest=CONFIRM_DEST, default=None, metavar="WORD",
                        help=f"the word of a real write: {spec.confirm}, together with --no-dry-run")
    for fname, field in spec.input.model_fields.items():
        flag, (kind, many) = "--" + fname.replace("_", "-"), _plain(field.annotation)
        text = field.description or ""
        if kind is bool:
            ap.add_argument(flag, dest=fname, action=argparse.BooleanOptionalAction, default=None, help=text)
        elif kind is not None:
            ap.add_argument(flag, dest=fname, type=kind, nargs="*" if many else None, default=None, help=text)
        # A field with a complex type is given with --json only.
    return ap


# The commands that are not operations (bookbot.__main__ runs them): `bookbot help` lists them first.
COMMANDS = (
    ("init", "Make a new books repo: bookbot init DIR [--household] [--demo] [--title TEXT]. It needs no "
             "books.yaml."),
    ("doctor", "Check the setup of this machine and of the books, and say what to fix."),
    ("mcp", "The MCP server, its tokens and its clients: bookbot mcp serve, bookbot mcp token mint|list|revoke, "
            "bookbot mcp setup, bookbot mcp lock-household."),
    ("view", "Write a read-only HTML page of the books and open it: bookbot view [--book ID] [--no-browser]."),
    ("export", "Write a CPA workpaper folder (CSV files, summary.html, manifest.json): bookbot export --out DIR."),
    ("open", "Open your books in the browser, and start them when they do not run: bookbot open [--book ID]."),
    ("fava", "Start Fava on 127.0.0.1 and open the dashboards: bookbot fava [--book ID] [--household | --read-only]."),
    ("shortcut", "Write a double-click launcher, My Books (a dry run first): bookbot shortcut [--no-dry-run]."),
    ("update", "Install a newer bookbot beside this one, check it and switch (a dry run first): bookbot update."),
)


def _decoded(raw: bytes, what: str) -> str:
    """The text of a JSON input: UTF-8, with or without a BOM."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise OpError(f"{what} is not UTF-8 text. In PowerShell, write it with: Set-Content -Encoding utf8") from None


def json_input(texts: list[str] | None, files: list[str] | None) -> dict:
    """The input that --json TEXT, --json - (standard input) or --json-file PATH gives; {} for none of them. OpError
    for two of them, and for a text that is not one JSON object."""
    given = [*(texts or []), *(files or [])]
    if len(given) > 1:
        raise OpError("give the input one time: --json, --json - or --json-file, not two of them. Nothing was done")
    if not given:
        return {}
    if files:
        what = "--json-file"
        try:
            text = _decoded(Path(files[0]).read_bytes(), f"the file {files[0]}")
        except OSError as e:
            raise OpError(f"cannot read --json-file {files[0]}: {e.strerror or type(e).__name__}") from None
    elif given[0] == "-":
        what = "the standard input (--json -)"
        stream = getattr(sys.stdin, "buffer", None)
        text = _decoded(stream.read(), what) if stream is not None else sys.stdin.read().removeprefix("\ufeff")
    else:
        what, text = "--json", given[0] or "{}"
    try:
        data = json.loads(text)
    except ValueError as e:
        raise OpError(f"{what} is not a JSON object: {e}") from None
    if not isinstance(data, dict):
        raise OpError(f"{what} is not a JSON object (give {{...}})")
    return data


# A result for a person at a terminal


def on_terminal() -> bool:
    """A person reads the output: it goes to a terminal, not to a pipe, a file or a program."""
    return sys.stdout.isatty()


SHOWN_ROWS = 20  # Lines of one list that an operation read. Then "and N more".
SHOWN_LINE = 200  # Characters of one such line.
# Fields that say nothing to a person: ids, places in a file, times and versions.
TECHNICAL = frozenset({"id", "hash", "short", "file", "line", "digest", "seconds", "at", "version", "pid"})


def _visible(value: object, limit: int = 0) -> str:
    """A value on one line, with no character that a terminal acts on or does not show (bank text is data). limit: the
    most characters (0: all of them)."""
    text = " ".join(str(value).split())
    text = "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in text)
    return text if not limit or len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _technical(key: str) -> bool:
    return key.rsplit("_", 1)[-1] in TECHNICAL


def _row_line(row: object) -> str:
    """One item of a list on one line: what it says to a person. `ok` reads as a word, another yes shows its name, a
    number shows its name too, and what is empty, no or 0 is left out."""
    if not isinstance(row, dict):
        return _visible(row, SHOWN_LINE)
    cells = []
    for key, value in row.items():
        name = key.replace("_", " ")
        if key == "ok":
            cells.append("fine" if value else "NOT RIGHT")
        elif not value or isinstance(value, (dict, list)) or _technical(key):
            continue
        elif isinstance(value, bool):
            cells.append(name)
        else:
            cells.append(f"{name}: {value}" if isinstance(value, (int, float)) else str(value))
    return _visible(", ".join(cells), SHOWN_LINE)


def _bullets(rows: list) -> list[str]:
    lines = [f"  - {line}" for line in (_row_line(r) for r in rows[:SHOWN_ROWS]) if line]
    return lines + ([f"  and {len(rows) - SHOWN_ROWS} more"] if len(rows) > SHOWN_ROWS else [])


def plain_text(spec: Op, out: dict, dry_run: bool = True) -> str:
    """The result of an operation as a short text for a person. Its own words come first (`summary` or `message`), then
    each change, what is wrong and what to look at. An operation that only reads, or that has no words of its own, also
    shows its fields and lists. dry_run: the call was a dry run (the result need not say it)."""
    if out.get("error"):
        return f"This did not work: {_visible(out['error'])}"
    ok = out.get("ok", True)
    dry_run = spec.writes and bool(out.get("dry_run", dry_run))
    head = next((out[k] for k in ("summary", "message") if isinstance(out.get(k), str) and out[k].strip()), "")
    lines = [_visible(head) or ("Something is not right." if not ok else "Everything is fine." if not spec.writes else
                                "This was a dry run: nothing changed." if dry_run else "Done.")]
    for key, title in (("sentences" if out.get("sentences") else "previews", ""), ("problems", "What is wrong:"),
                       ("warnings", "Please look at this:"), ("alerts", "Please look at this:")):
        rows = [r for r in out.get(key) or [] if isinstance(r, str) and r.strip()]
        lines += [title] if title and rows else []
        lines += [f"  - {_visible(r)}" for r in rows]
    flags = f"--no-dry-run --confirm {spec.confirm}" if needs_word(spec) else "--no-dry-run"
    hint = ([f"Nothing is saved yet. To save it, run the same command again with {flags}."] if ok and dry_run else
            [] if spec.writes else ['(Each detail as data: add --json "{}")'])
    if spec.writes and head:
        return "\n".join([*lines, *hint])
    shown = {"ok", "summary", "message", "dry_run", "sentences", "previews", "problems", "warnings", "alerts"}
    for key, value in out.items():
        name = key.replace("_", " ").capitalize()
        if key in shown or not value or _technical(key):
            continue
        if isinstance(value, dict):
            value = [f"{k}: {v}" for k, v in value.items() if v and not isinstance(v, (dict, list))]
        if isinstance(value, list):
            lines += [f"{name}:", *_bullets(value)] if value else []
        elif not head:
            lines.append(f"{name}: {_visible('yes' if value is True else value, SHOWN_LINE)}")
    return "\n".join([*lines, *hint])


def cli(argv: list[str] | None = None, registry: dict[str, Op] | None = None) -> int:
    """`bookbot <operation> [--field value ...] [--json '{...}' | --json - | --json-file PATH] [--out FILE]`. Exit 0, 1
    (not ok) or 2. It prints one JSON line. Only on a terminal, with no --json, no --json-file and no --out, it prints
    a short text in plain English instead (plain_text): a program always gets the JSON line. `--out FILE` also writes
    that line to a file (see write_out). `bookbot help --json` prints the operations as data: for each one its name,
    `writes`, help text and schemas (see describe).

    A real write needs --no-dry-run. The command line is the surface of the person: most writes ask for no word there.
    A few (needs_word) also need `--confirm WORD`, whatever the JSON says. It is a flag, never a question: a program
    that has no terminal gets the same answer."""
    argv = list(sys.argv[1:] if argv is None else argv)
    reg = _REGISTRY if registry is None else registry
    if argv and argv[0] in ("-h", "--help", "help") and "--json" in argv[1:]:
        from bookbot import __version__
        print(json.dumps({"ok": True, "bookbot_version": __version__, "operations": describe(reg),
                          "commands": [{"name": n, "help": h} for n, h in COMMANDS]}, sort_keys=True))
        return 0
    if not argv or argv[0] in ("-h", "--help", "help"):
        width = max([len(n) for n in reg] + [len(n) for n, _ in COMMANDS])
        for command, text in COMMANDS:
            print(f"{command:<{width}}  {text}")
        for spec in operations(reg):
            if spec.on("cli"):
                print(f"{spec.name:<{width}}  {'(writes) ' if spec.writes else ''}{spec.help.splitlines()[0]}")
        return 0
    name, rest = argv[0], argv[1:]
    if name not in reg:
        print(json.dumps({"ok": False, "error": f"no operation {name!r}. Run `bookbot help`."}))
        return 2
    if not reg[name].on("cli"):
        print(json.dumps({"ok": False, "error": f"{name} is not on the command line (its surfaces: "
                                                f"{', '.join(sorted(reg[name].surfaces))})"}))
        return 2
    args = vars(_parser(reg[name]).parse_args(rest))
    out_file = args.pop(OUT_DEST)
    texts, files = args.pop(JSON_DEST), args.pop(JSON_FILE_DEST)
    word = args.pop(CONFIRM_DEST, None)
    spec = reg[name]
    person = texts is None and files is None and out_file is None and on_terminal()

    def say(result: dict, **how) -> None:
        print(plain_text(spec, result, data.get("dry_run", True) is True) if person else json.dumps(result, **how))

    def refuse(why: str) -> int:
        out = {"ok": False, "error": why}
        say(out)
        if out_file:
            write_out(out_file, json.dumps(out))
        return 2

    data: dict = {}
    try:
        data = json_input(texts, files)
    except OpError as e:
        say({"ok": False, "error": str(e)})
        return 2
    if spec.writes and data.get("dry_run", True) is not True and args.get("dry_run") is None:
        # The flag is the one door of a real write on the command line: the deny rules of an agent
        # (Bash(*--no-dry-run*)) and SECURITY.md count on it.
        return refuse(f"{name}: a real write on the command line needs --no-dry-run, not only dry_run false in --json. "
                      "Nothing was written.")
    data.update({k: v for k, v in args.items() if v is not None})
    if needs_word(spec) and data.get("dry_run", True) is not True and word != spec.confirm:
        return refuse(f"{name}: a real write needs its word on the command line too: look at the dry run, then add "
                      f"--confirm {spec.confirm} to --no-dry-run"
                      f"{'' if word is None else ' (the word that you gave is another one)'}. Nothing was written.")
    try:
        with _on_surface("cli"):
            out = run(name, data, reg)
    except OpError as e:
        return refuse(str(e))
    say(out, sort_keys=True)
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
    and `trigger` are always fixed (see surface_fixed). An operation that is not on the mcp surface (cli_only, or a
    plugin whose grant leaves mcp out) is never a tool: ValueError."""
    if spec.cli_only:
        raise ValueError(f"{spec.name} is for the command line only: it is never an MCP tool")
    if not spec.on("mcp"):
        raise ValueError(f"{spec.name} is not on the mcp surface ({', '.join(sorted(spec.surfaces))}): "
                         "it is never a tool")
    fixed = surface_fixed(spec, fixed)

    def tool(**kwargs):
        return run(spec.name, {**kwargs, **fixed}, registry)

    params = [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY, annotation=f.annotation,
                                default=inspect.Parameter.empty if f.is_required() else f.get_default(
                                    call_default_factory=True))
              for n, f in spec.input.model_fields.items() if n not in fixed]
    cast(Any, tool).__signature__ = inspect.Signature(params, return_annotation=dict)
    tool.__annotations__ = {**{p.name: p.annotation for p in params}, "return": dict}
    tool.__name__, tool.__doc__ = spec.tool_name, spec.help
    return tool


def attach(server, registry: dict[str, Op] | None = None, wrap: Callable[[Callable], Callable] | None = None,
           read_only: bool = False, fixed: dict | None = None, *, confirm: "AskPerson | Callable | None" = None,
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
    writes = [s.name for s in operations(registry) if s.writes and s.on("mcp")]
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
        if not spec.on("mcp") or (read_only and spec.writes):
            continue
        if spec.tool_name in names:  # A registry made without op() can still have two.
            raise ValueError(f"two operations have the MCP tool name {spec.tool_name!r}, one of them {spec.name!r}. "
                             "Rename one of them.")
        if spec.writes and confirm is not None:
            from bookbot.mcp.tools import confirming_tool  # The kit has no MCP SDK import, so this is cheap.

            assert context_type is not None  # Checked above: confirm= needs context_type=.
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
        tool = f"`{spec.tool_name}`" if spec.on("mcp") else "none (command line only)" if spec.cli_only else "none"
        lines.append(f"| `{spec.name}` | {tool} | "
                     f"{'yes' if spec.writes else 'no'} | "
                     f"{spec.help.splitlines()[0]} | {fields or 'none'} |")
    return "\n".join(lines) + "\n"
