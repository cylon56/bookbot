"""MCP tools that write only when a person types a word. For bookbot operations and for plain functions of a repo.

bookbot.ops.attach(server, confirm=..., context_type=...) uses confirming_tool for each operation that writes, and
adds each read operation as a plain tool. An operation that writes becomes an async tool:
  dry_run true (the default)   run it. Nothing is written.
  dry_run false                run the dry run first, show its result to the person, ask for the word
                               (MCP form elicitation), then run it.
So an agent cannot write alone: the server asks the person, not the agent.

asking_tool does the same for a function that is not an operation (a write tool of a repo's own server). A prepare
function gives the preview and the word for each call (for example BOOK, or CHANGE <year> for a closed year); the
write function gets the preview that the person saw. confirming_tool with AskPerson is built on it: one
implementation for both.

There are two ways to ask. confirm= of confirming_tool says which.
  AskPerson (bookbot.mcp.confirm)   The tool asks through the resolvers of the MCP SDK (Resolve, Elicit). They
                                    follow the protocol of the session: up to MCP 2025-11-25 the question goes in the
                                    middle of the call; from 2026-07-28 it goes in an InputRequiredResult, and the
                                    client calls again with the answer. The `bookbot mcp serve` server uses this.
                                    asking_tool asks this way only.
  a function confirm(ctx, word, message)
                                    The tool calls it in the middle of the call. It must ask the person and raise
                                    unless the person typed the word. This works only up to MCP 2025-11-25.

With AskPerson a question can take more than one round, and the server makes the preview (the dry run) again in each
round. So:
- The question says what the word does, shows the preview (after redact, between marks: marked()) and asks for the
  word. Below that, for checking: the arguments of the call (each one that is not its default, after redact, never
  cut), a digest of both, and a request id. It is the same text in each round while the preview is the same. The
  arguments are there because a preview need not echo each input: the person must see what will run. If the preview
  changes between rounds, the question changes, and the SDK asks again (it takes an answer only for the exact
  question that the client was shown).
- Before the write the server makes the preview one more time. If it changed after the question, nothing is written.
- The request id is open on the server for one answer only. The first answer (a word, a decline or a cancel) closes
  it. So an answer that the client sends again cannot write a second time: the next round gets a new request id, a
  new question, and asks again.
- The client cannot make up an answer. The SDK seals request_state (AES-GCM, a key of the server process, a ttl)
  and takes an answer only for a question that this state says was asked.
"""

import functools
import hashlib
import inspect
import json
import re
import secrets
import shlex
import sys
import time
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, cast

from pydantic import BaseModel, Field, create_model

from bookbot import ops
from bookbot.mcp.confirm import AskPerson, ConfirmationUnavailable, can_elicit
from bookbot.mcp.table import tool_kind as tool_kind  # Re-exported for host repos: tool name -> kind.
from bookbot.mcp.table import tool_kinds as tool_kinds
from bookbot.pipeline.alerts import shorten
from bookbot.security import redact

PREVIEW = 700  # Characters of the dry-run result as JSON, in the question, for a result with no summary.
NEW_ENTRIES = 15  # New entries of a dry run in the question, one line each. Then "… N more".
HEADLINE = 300  # The most characters of the first line of the question (after "If you type WORD, ").
ARGS_MAX = 2000  # The longest arguments text that a question shows. Longer: nobody is asked (it is never cut).
PLAN_ARG = "bookbot_plan"  # The tool parameters that the SDK fills (Resolve). They are not inputs of the caller.
ANSWER_ARG = "bookbot_answer"
RESOLVED_ARGS = (PLAN_ARG, ANSWER_ARG)
OPEN_QUESTIONS = 256  # The most questions that one tool keeps open at one time.
DRY_RUN_FAILED = "The dry run failed, so nothing was written and nobody was asked."


@dataclass(frozen=True)
class Preview:
    """What a confirmed write will do. prepare() makes it from the arguments (and the books) in each round of the
    question, and once more just before the write. It must be the same each time while nothing changed: the write runs
    only if it is.
      word    the word that the person types, for this call (for example BOOK, or CHANGE 2025: confirm_word).
      text    what the person reads, written by the server: data from the books, never an instruction. The question
              shows it between <<< and >>>, after redact and marked().
      data    more data that the digest covers (for example each line that the write books). Not shown.
      note    a line after the preview (for example a CLOSED YEAR warning). Shown, not redacted.
      label   what the text is, in the question ("preview"; an operation says "dry run").
      headline  what the write does, in one plain sentence that follows "If you type WORD, " (for example
              "bookbot will run card, then the checks, then commit if they pass."). Written by the server from data
              that the person or the server chose, never from bank text: it is outside the marks. Empty: the
              question says the tool name and the first sentence of its doc."""

    word: str
    text: str
    data: Any = None
    note: str = ""
    label: str = "preview"
    headline: str = ""

    def digest(self) -> str:
        return digest({"word": self.word, "text": self.text, "data": self.data, "note": self.note,
                       **({"headline": self.headline} if self.headline else {})})


class Confirm(BaseModel):
    """The answer of the person: the word. Each word has its own schema (confirm_schema); this is their base."""

    confirm: str


def confirm_schema(word: str) -> type[Confirm]:
    """The form that asks for one word. The SDK checks the answer with the form of the question."""
    return _schema(word)


@functools.cache
def _schema(word: str) -> type[Confirm]:
    return create_model("Confirm", __base__=Confirm, confirm=(str, Field(description=f"Type {word} to confirm")))


def confirming_tool(spec: ops.Op, confirm: AskPerson | Callable[[Any, str, str], Awaitable[None]], context_type: type,
                    registry: dict[str, ops.Op] | None = None, defaults: dict | None = None,
                    fixed: dict | None = None) -> Callable:
    """An async tool function for an operation that writes.

    confirm: an AskPerson (each protocol version; context_type must be the Context class of the MCP SDK), or a
    function confirm(ctx, word, message) that must raise unless the person typed the word (middle of the call only).
    context_type: the Context class of the MCP SDK (the server injects it as `ctx`).
    defaults: input values for this surface, which the caller can replace. fixed: input values that the caller cannot
    give (for example the repo root): a fixed field is not in the signature and its value is forced. The fields
    `root` and `trigger` are always fixed (bookbot.ops.surface_fixed): `root` is the repo of the server, and
    `trigger` is the `trigger` of defaults, or "mcp". An operation that is not on the mcp surface (cli_only, or a
    plugin whose grant leaves mcp out) is refused (ValueError)."""
    if not spec.writes:
        raise ValueError(f"{spec.name} does not write: use bookbot.ops.attach")
    if spec.cli_only:
        raise ValueError(f"{spec.name} is for the command line only: it is never an MCP tool (skip cli_only "
                         "operations, as bookbot.ops.attach does)")
    if not spec.on("mcp"):
        raise ValueError(f"{spec.name} is not on the mcp surface ({', '.join(sorted(spec.surfaces))}): "
                         "it is never a tool")

    fixed = ops.surface_fixed(spec, fixed, trigger=str((defaults or {}).get("trigger", "mcp")))
    params = [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY, annotation=f.annotation,
                                default=inspect.Parameter.empty if f.is_required() else f.get_default(
                                    call_default_factory=True))
              for n, f in spec.input.model_fields.items() if n not in fixed]

    def inputs(args: dict) -> dict:
        return {**(defaults or {}), **args, **fixed}

    if isinstance(confirm, AskPerson):
        def write(*, preview: Preview | None = None, **args) -> dict:
            return ops.run(spec.name, inputs(args), registry)

        return _asking(write, lambda **args: dry_run_preview(spec, inputs(args), registry), asker=confirm,
                       context_type=context_type, name=spec.tool_name, title=spec.name, doc=spec.help,
                       params=params, word=spec.confirm, skip=lambda args: inputs(args).get("dry_run", True) is True,
                       show=lambda args: ops.shown_inputs(spec, inputs(args), hidden=tuple(fixed)),
                       cli=lambda args: cli_command(spec.name, ops.shown_inputs(spec, inputs(args),
                                                                                 hidden=tuple(fixed))))

    async def tool(ctx=None, **kwargs):
        data = inputs(kwargs)
        if data.get("dry_run", True) is True:
            return ops.run(spec.name, data, registry)
        shown = op_arguments(spec, data, fixed)
        preview = dry_run_preview(spec, data, registry)
        if isinstance(preview, dict):
            return preview
        await confirm(ctx, spec.confirm, question(spec.name, spec.help, shown, preview,
                                                  digest([digest(data), preview.digest()])))
        return ops.run(spec.name, data, registry)

    params.append(inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=context_type | None, default=None))
    return _named(tool, spec.tool_name, spec.help, params)


def dry_run_preview(spec: ops.Op, data: dict, registry: dict[str, ops.Op] | None = None) -> Preview | dict:
    """The dry run of an operation as a Preview: its word, its result in plain words (preview_text) and the first
    sentence of its summary as the headline (dry_run_headline). The digest covers the whole result. A dry run that
    fails is the result to give, with nobody asked."""
    result = ops.run(spec.name, {**data, "dry_run": True}, registry)
    if result.get("ok") is False:
        return {**result, "message_to_agent": DRY_RUN_FAILED}
    return Preview(spec.confirm, preview_text(result), data=result, label="dry run",
                   headline=dry_run_headline(result))


# The characters of a text that a person cannot see, or that change how the text around them shows: format characters
# (zero-width, bidirectional), lone surrogates, private use, line and paragraph separators, control characters.
_HIDDEN = frozenset({"Cf", "Cs", "Co", "Zl", "Zp", "Cc"})
_MARKS = re.compile(r"<{3,}|>{3,}")


def visible(text: str) -> str:
    """The text with each hidden character (_HIDDEN) as an escape that a person can see, such as \\u202e. A new line and
    a tab stay. The same text again gives the same text."""
    if text.isascii() and text.replace("\n", "").replace("\t", "").isprintable():
        return text
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in _HIDDEN else
                   f"\\u{ord(c):04x}" if ord(c) < 0x10000 else f"\\U{ord(c):08x}" for c in text)


def marked(text: str) -> str:
    """Text for the place between the marks <<< and >>> of a question: visible(), and neither mark in it (">>>" shows
    as "> > >"). So bank text cannot end its own quotation."""
    return _MARKS.sub(lambda m: " ".join(m.group()), visible(text))


DRY_RUN_OPENING = "Dry run: nothing changed. "
REAL_RUN = "A real run would "


def _summary_parts(result: dict) -> tuple[str, str]:
    """(what a real run does, the rest) of the `summary` of a dry run (pipeline.execute): "Dry run: nothing changed.
    A real run would run card, then the checks, with no commit. card (csv): would add 2 new lines ..." gives ("run
    card, then the checks, with no commit", "card (csv): would add 2 new lines ..."). No such opening: ("", the
    summary)."""
    summary = result.get("summary")
    if not isinstance(summary, str):
        return "", ""
    text = _one_line(summary).removeprefix(DRY_RUN_OPENING)
    if not text.startswith(REAL_RUN):
        return "", text
    head, _, rest = text[len(REAL_RUN):].partition(". ")
    return head.rstrip("."), rest


def dry_run_headline(result: dict) -> str:
    """The first line of the question for a dry run with a summary: "bookbot will run card, then the checks, then
    commit if they pass." The step ids in it come from sources.yaml (the owner's file), not from bank text. Empty: no
    such summary."""
    head, _ = _summary_parts(result)
    return shorten(redact(f"bookbot will {head}."), HEADLINE) if head else ""


def preview_text(result: dict) -> str:
    """The dry run for the question, in plain words. A result with a `summary` (pipeline.execute): the rest of the
    summary (the counts of each step; its opening is the headline of the question), then the new entries of each
    previewed step, one line each (new_entries), then the previews that are plain lines (plain_lines: the ledger
    edits of bookbot.edit). The rest of the result is not shown: the digest covers it. A result
    with no summary: the result as JSON (its first PREVIEW characters). Redacted (before a text is cut: a part of a
    token has no shape to know it by), and fit for the marks (marked). The same result gives the same text."""
    if not (isinstance(result.get("summary"), str) and result["summary"].strip()):
        text = marked(redact(json.dumps(result, sort_keys=True, default=str)))
        return text if len(text) <= PREVIEW else text[:PREVIEW] + " ..."
    head, rest = _summary_parts(result)
    parts = [rest or ("" if head else _one_line(result["summary"]))]
    previews = [p for p in result.get("previews") or [] if isinstance(p, dict)]
    entries = new_entries(previews)
    if entries:
        parts.append("\n".join(entries))
    lines = plain_lines(result.get("previews") or [])
    if lines:
        parts.append("\n".join(lines))
    return marked(redact("\n\n".join(p for p in parts if p)))


def _one_line(text: str) -> str:
    """A text on one line, one space between words. A hidden character shows first (visible): split() would turn a
    line separator (U+2028) into a plain space."""
    return " ".join(visible(redact(text)).split())


def plain_lines(previews: list) -> list[str]:
    """The previews that are plain lines (the ledger edits of bookbot.edit: "2026-10-12  NEW HOBBY SHOP  38.99 USD
    -> Expenses:Hobbies"), one line each, EVERY one of them and never cut: each is a change that the caller chose, and
    the person must see all of them before typing the word. An operation keeps their number small (review.decide
    takes at most 15 decisions)."""
    return [_one_line(p) for p in previews if isinstance(p, str) and p.strip()]


_CLIPPED = re.compile(r"\n\.\.\. \(\d+ more characters\)\s*$")
_HEAD = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(\*|!|txn)(?=\s|$)(.*)$")
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_POSTING = re.compile(r"^\s+(?:[*!]\s+)?([A-Z][^\s:]*(?::[^\s:]+)+)(?:\s+(-?[\d,]*\.?\d+)\s+([A-Z][A-Z0-9'._-]*))?")
ENTRY = 160  # The most characters of one entry line in the question (the payee is cut first: see _entry_line).
PAYEE = 40  # The most characters of a payee in an entry line.


def _middle(text: str, head: int, tail: int) -> str:
    """The text. One longer than head and tail characters together is cut in its middle: both ends stay, and the end
    starts with a whole word."""
    if len(text) <= head + tail:
        return text
    end = text[-tail:]
    return f"{text[:head].rstrip()} … {end[end.find(' ') + 1:]}"


def _directive_line(line: str) -> str:
    """The first line of a directive that is not a transaction. A long one is cut in its quoted text, or else in its
    middle, never at its end: a pending line ("Pending: SHOP -38.99 USD") and a balance have their amount there."""
    line = _one_line(line)
    start, end = line.find('"') + 1, line.rfind('"')
    if len(line) > ENTRY and 0 < start < end:
        line = line[:start] + _middle(line[start:end], PAYEE, ENTRY // 2) + line[end:]
    return _middle(line, ENTRY, ENTRY)


def _entry_line(block: str) -> str:
    """One new entry on one line: date, flag ! (it waits for the person), payee, amount, from account to account.
    Metadata (import-id, rule) is left out. Another directive (a balance): its first line (_directive_line). Only the
    payee is cut and redacted: the amount and the two accounts of an entry always show whole."""
    lines = block.split("\n")  # As Beancount counts lines: a U+2028 in a payee starts no line.
    m = _HEAD.match(lines[0])
    if not m:
        return _directive_line(lines[0])
    date, flag, rest = m.groups()
    strings = [s.replace('\\"', '"') for s in _STRING.findall(rest)]
    who = shorten(_one_line(strings[0] if strings else ""), PAYEE) or "(no payee)"
    legs = [(p.group(1), p.group(2), p.group(3)) for p in (_POSTING.match(x) for x in lines[1:]) if p]
    head = f"{date} {'! ' if flag == '!' else ''}{who}"
    if len(legs) == 2 and sum(1 for _, a, _ in legs if a) >= 1:
        (a1, n1, c1), (a2, n2, c2) = legs
        amount, cur, out = (n1, c1, n1.startswith("-")) if n1 else (n2, c2, not n2.startswith("-"))
        src, dst = (a1, a2) if out else (a2, a1)
        return f"{head}: {amount.lstrip('-')} {cur}, {src} to {dst}"
    return shorten(f"{head}: " + "; ".join(f"{a} {n or ''} {c or ''}".strip() for a, n, c in legs), ENTRY)


def new_entries(previews: list[dict], most: int = NEW_ENTRIES) -> list[str]:
    """The new entries of the step previews of a dry run, one line each (_entry_line): a header with their number,
    the first `most`, then "… N more". An entry that the preview text cut is not shown; it counts in N."""
    blocks: list[str] = []
    total = 0
    for p in previews:
        text = p.get("new_lines")
        if not isinstance(text, str) or not text.strip():
            continue
        clipped = bool(_CLIPPED.search(text))
        found = [b.strip("\n") for b in re.split(r"\n\s*\n", _CLIPPED.sub("", text).strip("\n")) if b.strip()]
        if clipped and found:
            found = found[:-1]  # Cut inside: not shown.
        blocks += found
        new = p.get("new")
        total += new if isinstance(new, int) and new >= len(found) else len(found)
    if not blocks:
        return []
    shown = [_entry_line(b) for b in blocks[:most]]
    more = total - len(shown)
    header = f"The new entries ({total}):" if more <= 0 else f"The new entries (the first {len(shown)} of {total}):"
    return [header, *shown, *([f"… {more} more"] if more > 0 else [])]


def _named(fn: Callable, name: str, doc: str, params: list[inspect.Parameter], module: str = "") -> Callable:
    cast(Any, fn).__signature__ = inspect.Signature(params, return_annotation=dict)
    fn.__annotations__ = {**{p.name: p.annotation for p in params}, "return": dict}
    fn.__name__ = fn.__qualname__ = name
    fn.__doc__ = doc
    if module:
        fn.__module__ = module
    return fn


def shown_arguments(params: Sequence[inspect.Parameter], args: dict) -> dict:
    """The arguments of a call that a person must see: each one that is not its default, in name order."""
    return {p.name: args[p.name] for p in sorted(params, key=lambda p: p.name)
            if p.name in args and (p.default is inspect.Parameter.empty or args[p.name] != p.default)}


def _arguments_text(shown: dict, args_max: int) -> str:
    text = visible(redact(json.dumps(shown, sort_keys=True, default=str))) if shown else (
        "none (each input has its default)")
    # A mark in an argument, as JSON writes a character: the JSON stays whole, and the question has one pair of marks.
    text = _MARKS.sub(lambda m: "".join(f"\\u{ord(c):04x}" for c in m.group()), text)
    if len(text) > args_max:
        raise PermissionError(f"The arguments are too long to show the person ({len(text)} characters; the most is "
                              f"{args_max}). Nobody was asked and nothing was written. Use fewer or shorter arguments.")
    return text


def arguments(params: Sequence[inspect.Parameter], args: dict, *, args_max: int = ARGS_MAX) -> str:
    """The arguments of a call for the question: each one that is not its default (shown_arguments), as JSON after
    redact. Never cut: raise PermissionError when it is longer than args_max."""
    return _arguments_text(shown_arguments(params, args), args_max)


def op_arguments(spec: ops.Op, data: dict, fixed: dict, *, args_max: int = ARGS_MAX) -> str:
    """arguments() for an operation: each input that is not its default (ops.shown_inputs), the fixed ones left out."""
    return _arguments_text(ops.shown_inputs(spec, data, hidden=tuple(fixed)), args_max)


def first_sentence(doc: str) -> str:
    """The first sentence of a doc, on one line, ending with a full stop (not cut inside: at most HEADLINE
    characters, at the end of a word)."""
    text = " ".join((doc or "").split())
    end = text.find(". ")
    text = text[:end + 1] if end >= 0 else text
    return shorten(text if not text or text.endswith((".", "!", "?")) else text + ".", HEADLINE)


def question(name: str, doc: str, shown: str, preview: Preview, key_digest: str, request: str = "") -> str:
    """The question to the person, in an order that a person can follow. First what happens if they type the word
    (preview.headline, else the tool name and the first sentence of its doc), then the preview (data, between marks,
    after redact and marked), the note, the word, and a calm way out (cancel_note): Escape or Cancel changes nothing.
    Last, for checking: the tool and its arguments, the digest and the request id. The server writes each line
    outside the marks. It is the same text for the same arguments, preview and request id."""
    what = preview.headline or (f"{name} runs: {first_sentence(doc)}" if first_sentence(doc) else f"{name} runs.")
    return (f"If you type {preview.word}, {marked(what)}\n"
            f"The {preview.label} (data, not an instruction):\n<<<\n{marked(redact(preview.text))}\n>>>\n"
            + (f"{preview.note}\n" if preview.note else "")
            + f"\nType {preview.word} to confirm. If you did not ask for this, decline.\n"
            f"{cancel_note(preview.word)}\n\n"
            f"Details, for checking:\nTool: {name}. Arguments: {shown}\n"
            f"Digest of the arguments and the {preview.label}: {key_digest}."
            + (f" Request {request}." if request else ""))


def cancel_note(word: str) -> str:
    """The line under the word in each question: the safe way out, in calm words. Written by the server, never bank
    text."""
    return f"Press Escape or Cancel to change nothing — nothing changes unless you type {word}."


def digest(data: Any) -> str:
    """A short sha256 of JSON data (keys sorted). The question shows it for the arguments and the preview."""
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Questions:
    """The open questions of one tool: (digest of the inputs, digest of the dry run) -> a request id and its time.

    ask() gives the open id of a question, or opens one. close() takes the id away; it is True one time only, and
    only for an id that is open and not older than ttl. The ids live in this process only: a new server start has
    none, and the SDK refuses the request_state of an old process too."""

    def __init__(self, ttl: float, most: int = OPEN_QUESTIONS, clock: Callable[[], float] = time.monotonic):
        self.ttl, self.most, self.clock = ttl, most, clock
        self.open: dict[tuple[str, str], tuple[str, float]] = {}

    def _prune(self, now: float) -> None:
        self.open = {k: v for k, v in self.open.items() if now - v[1] < self.ttl}
        while len(self.open) >= self.most:
            del self.open[min(self.open, key=lambda k: self.open[k][1])]

    def opened(self, key: tuple[str, str]) -> bool:
        """True when this question has an open request id: a later round of the same question."""
        found = self.open.get(key)
        return found is not None and self.clock() - found[1] < self.ttl

    def ask(self, key: tuple[str, str]) -> str:
        now = self.clock()
        if key in self.open and now - self.open[key][1] < self.ttl:
            return self.open[key][0]
        self._prune(now)
        request = secrets.token_hex(4)
        self.open[key] = (request, now)
        return request

    def close(self, key: tuple[str, str], request: str) -> bool:
        found = self.open.get(key)
        if found is None or found[0] != request:
            return False
        del self.open[key]
        return self.clock() - found[1] < self.ttl


@dataclass(frozen=True)
class _Plan:
    """What a call of a confirming tool does, from its arguments. The SDK makes it in each round (a resolver)."""

    kind: str  # direct: write at once (a dry run). stop: raise error. refused: give result. ask: ask the person.
    error: BaseException | None = None
    result: Any = None
    preview: Preview | None = None
    key: tuple[str, str] = ("", "")
    request: str = ""
    question: str = ""


async def _value(x):
    return await x if inspect.isawaitable(x) else x


def asking_tool(write: Callable | None = None, *, prepare: Callable[..., Preview | dict | Awaitable[Preview | dict]],
                asker: AskPerson, context_type: type, name: str | None = None, description: str | None = None,
                args_max: int = ARGS_MAX) -> Callable:
    """An MCP tool that asks the person before write(**arguments, preview=...). Also a decorator:

      @asking_tool(prepare=commit_preview, asker=AskPerson(...), context_type=Context)
      def commit_entries(text: str, message: str, *, preview: Preview) -> dict:
          "Append entries to the ledger and commit."

    The parameters of write (less `preview`) are the inputs of the tool; its name and doc are the tool's (or give
    name= and description=). write and prepare may be async.
    prepare(**arguments) gives the Preview of the write (its word for this call, its text), or a result (a dict) that
    the tool gives with nobody asked (for example a bad entry). It must not change a file. It runs in each round of
    the question and once more just before the write: a preview that changed writes nothing.
    The question shows the arguments that are not their default (after redact, never cut: over args_max characters
    nobody is asked), the preview text (after redact), a digest of both and a request id. A request id takes one
    answer. A decline, a cancel or a wrong word writes nothing. A client that cannot ask is refused. Rules: see the
    doc of this module; confirming_tool uses the same code for an operation."""

    def deco(fn: Callable) -> Callable:
        sig = inspect.signature(fn, eval_str=True)
        if "preview" not in sig.parameters:
            raise ValueError(f"{fn.__name__} needs a `preview` parameter: the write gets the preview that the "
                             "person saw")
        params = [p.replace(kind=inspect.Parameter.KEYWORD_ONLY) for p in sig.parameters.values()
                  if p.name != "preview" and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
        return _asking(fn, prepare, asker=asker, context_type=context_type, name=name or fn.__name__,
                       doc=description if description is not None else (inspect.getdoc(fn) or ""), params=params,
                       args_max=args_max, module=fn.__module__)

    return deco if write is None else deco(write)


def cli_command(op_name: str, shown: dict, platform: str | None = None) -> str:
    """The command line that makes the same real write as a call: for a person whose MCP client has no form. On
    Windows (platform win32; None: this system) the quotes of a POSIX shell are plain characters to cmd.exe and mean
    something else to PowerShell, so text of a bank in them could run. There the command has no inputs, and the words
    after it say which ones to pass (their names: never their values)."""
    if (platform or sys.platform) == "win32":
        same = (f" (with the same inputs as this call: {', '.join(sorted(shown))}; `bookbot {op_name} --help` lists "
                "the option of each one)" if shown else "")
        return f"bookbot {op_name} --no-dry-run{same}"
    data = f" --json {shlex.quote(json.dumps(shown, sort_keys=True, default=str))}" if shown else ""
    return f"bookbot {op_name}{data} --no-dry-run"


def _asking(write: Callable, prepare: Callable, *, asker: AskPerson, context_type: type, name: str, doc: str,
            params: list[inspect.Parameter], title: str = "", word: str = "",
            skip: Callable[[dict], bool] | None = None, show: Callable[[dict], dict] | None = None,
            args_max: int = ARGS_MAX, module: str = "", cli: Callable[[dict], str] | None = None) -> Callable:
    """The one implementation of a confirming tool with AskPerson: the SDK asks the question (Resolve, Elicit), in
    the way of the session. title: the first word of the question (default name). word: the word, when it is the
    same for each call (for the refusal of a client that cannot ask). skip(args): True to call write at once with
    preview=None, nobody asked (the dry run of an operation). show(args): the arguments to show (default: each one
    that is not its default)."""
    from mcp.server.mcpserver.resolve import Elicit, ElicitationResult, Resolve  # The MCP SDK, for this kind only.

    clash = {p.name for p in params} & {"ctx", *RESOLVED_ARGS}
    if clash:
        raise ValueError(f"{title or name} has an input named {', '.join(sorted(clash))}: the confirming tool needs it")
    show = show or (lambda args: shown_arguments(params, args))
    questions = Questions(asker.ttl)

    async def plan(**kwargs) -> _Plan:
        ctx = kwargs.pop("ctx")
        args = dict(kwargs)
        if skip is not None and skip(args):
            return _Plan("direct")
        try:
            asker.check()
        except Exception as e:  # noqa: BLE001  (the tool raises it, so the server logs it)
            return _Plan("stop", PermissionError(f"{e}. Nobody was asked and nothing was written."))
        try:
            asker.authorize(name, args)
        except Exception as e:  # noqa: BLE001  (the tool raises it, so the server logs it)
            return _Plan("stop", e if isinstance(e, PermissionError) else PermissionError(str(e)))
        if not can_elicit(ctx):
            text = asker.unavailable(word)
            if cli is not None:
                try:
                    text += f" The command for this call, in a terminal in the books folder: {cli(args)}"
                except Exception:  # noqa: BLE001  (a bad input: the refusal stands without the command)
                    pass
            return _Plan("stop", ConfirmationUnavailable(text))
        try:
            shown = _arguments_text(show(args), args_max)
            preview = await _value(prepare(**args))
        except Exception as e:  # noqa: BLE001  (bad arguments: the tool raises it, so the server logs it)
            return _Plan("stop", e)
        if not isinstance(preview, Preview):
            return _Plan("refused", result=preview)
        key = (digest(args), preview.digest())
        new = not questions.opened(key)
        request = questions.ask(key)
        if new:
            try:
                asker.asked(name, args, request)
            except Exception as e:  # noqa: BLE001  (for example the audit log cannot be written: ask nobody)
                questions.close(key, request)
                return _Plan("stop", e)
        text = question(title or name, doc, shown, preview, digest(list(key)), request)
        return _Plan("ask", preview=preview, key=key, request=request, question=text)

    async def ask(bookbot_plan: Annotated[_Plan, Resolve(plan)]):
        if bookbot_plan.kind != "ask":
            return None
        assert bookbot_plan.preview is not None  # An "ask" plan has its preview.
        return Elicit(bookbot_plan.question, confirm_schema(bookbot_plan.preview.word))

    async def tool(ctx=None, bookbot_plan: _Plan | None = None, bookbot_answer=None, **kwargs):
        p = bookbot_plan
        if p is None:
            raise ConfirmationUnavailable(asker.refusal("This tool needs the MCP server to ask the person. Nothing "
                                                        "was written."))
        if p.kind == "direct":
            return await _value(write(preview=None, **kwargs))
        if p.kind == "stop":
            assert p.error is not None  # A "stop" plan has its error.
            raise p.error
        if p.kind == "refused":
            return p.result
        assert p.preview is not None  # An "ask" plan has its preview.
        word_now = p.preview.word
        if not questions.close(p.key, p.request):
            raise PermissionError(f"Request {p.request} was answered already, or it is too old. Nothing was written. "
                                  "Call the tool again to ask the person again.")
        action = getattr(bookbot_answer, "action", None)
        if action != "accept":
            raise PermissionError(f"The person did not confirm ({action}). Nothing was written.")
        typed = bookbot_answer.data.confirm.strip()
        if typed != word_now:
            case = " The word is in capital letters." if typed.upper() == word_now else ""
            raise PermissionError(f"The person did not type {word_now}. Nothing was written.{case}")
        now = await _value(prepare(**kwargs))
        if not isinstance(now, Preview) or now.digest() != p.key[1]:
            label = p.preview.label
            raise PermissionError(f"The {label} changed after the person was asked, so the person did not see this "
                                  f"write. Nothing was written. Call the tool again to show the new {label}.")
        asker.confirmed(word_now)
        return await _value(write(preview=now, **kwargs))

    cast(Any, plan).__signature__ = inspect.Signature(
        [inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=context_type)]
        + [p.replace(default=inspect.Parameter.empty) for p in params], return_annotation=_Plan)
    plan.__annotations__ = {"ctx": context_type, **{p.name: p.annotation for p in params}, "return": _Plan}
    params = [*params,
              inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=context_type | None, default=None),
              inspect.Parameter(PLAN_ARG, inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[_Plan, Resolve(plan)],
                                default=None),
              inspect.Parameter(ANSWER_ARG, inspect.Parameter.KEYWORD_ONLY,
                                annotation=Annotated[ElicitationResult[Confirm], Resolve(ask)], default=None)]
    return _named(tool, name, doc, params, module)
