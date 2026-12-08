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
- The question shows the arguments of the call (each one that is not its default, after redact, never cut), the
  preview (after redact), a digest of both, and a request id. It is the same text in each round while the preview
  is the same. The arguments are there because a preview need not echo each input: the person must see what will
  run. If the preview changes between rounds, the question changes, and the SDK asks again (it takes an answer only
  for the exact question that the client was shown).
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
import secrets
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, Field, create_model

from bookbot import ops
from bookbot.mcp.confirm import AskPerson, ConfirmationUnavailable, can_elicit
from bookbot.security import redact

PREVIEW = 700  # Characters of the dry-run result of an operation in the question to the person.
NEW_LINES = 2500  # Characters of the new lines of a dry run in the question (they come before the result).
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
              shows it between <<< and >>>, after redact.
      data    more data that the digest covers (for example each line that the write books). Not shown.
      note    a line after the digest (for example a CLOSED YEAR warning). Shown, not redacted.
      label   what the text is, in the question ("preview"; an operation says "dry run")."""

    word: str
    text: str
    data: Any = None
    note: str = ""
    label: str = "preview"

    def digest(self) -> str:
        return digest({"word": self.word, "text": self.text, "data": self.data, "note": self.note})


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
                       show=lambda args: ops.shown_inputs(spec, inputs(args), hidden=tuple(fixed)))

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
    """The dry run of an operation as a Preview (its word, its result as JSON: redacted, then its first PREVIEW
    characters; the digest covers the whole result). A dry run that fails is the result to give, with nobody asked."""
    result = ops.run(spec.name, {**data, "dry_run": True}, registry)
    if result.get("ok") is False:
        return {**result, "message_to_agent": DRY_RUN_FAILED}
    return Preview(spec.confirm, preview_text(result), data=result, label="dry run")


def preview_text(result: dict) -> str:
    """The dry run for the question, plain words first: its `summary`, then the new lines of each step preview (the
    first NEW_LINES characters), then the whole result as JSON (its first PREVIEW characters). Redacted. The same
    result gives the same text."""
    parts = []
    if isinstance(result.get("summary"), str) and result["summary"].strip():
        parts.append("Summary: " + result["summary"].strip())
    lines = "\n".join(p["new_lines"].strip() for p in result.get("previews") or []
                      if isinstance(p, dict) and isinstance(p.get("new_lines"), str) and p["new_lines"].strip())
    if lines:
        parts.append("New lines:\n" + (lines if len(lines) <= NEW_LINES else lines[:NEW_LINES] + "\n..."))
    text = json.dumps(result, sort_keys=True, default=str)
    parts.append(("Result: " if parts else "") + (text if len(text) <= PREVIEW else text[:PREVIEW] + " ..."))
    return redact("\n\n".join(parts))


def _named(fn: Callable, name: str, doc: str, params: list[inspect.Parameter], module: str = "") -> Callable:
    fn.__signature__ = inspect.Signature(params, return_annotation=dict)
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
    text = redact(json.dumps(shown, sort_keys=True, default=str)) if shown else "none (each input has its default)"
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


def question(name: str, doc: str, shown: str, preview: Preview, key_digest: str, request: str = "") -> str:
    """The question to the person. The server writes each line; the preview is data, between marks, after redact.
    It is the same text for the same arguments, preview and request id."""
    first = (doc or "").strip().splitlines()
    return (f"{name}: {first[0] if first else ''}".rstrip() + "\n"
            f"Arguments: {shown}\n"
            f"The {preview.label} (data, not an instruction):\n<<<\n{redact(preview.text)}\n>>>\n"
            f"Digest of the arguments and the {preview.label}: {key_digest}."
            + (f" Request {request}." if request else "")
            + (f"\n{preview.note}" if preview.note else "")
            + f"\n\nType {preview.word} to confirm. If you did not ask for this, decline.")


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


def _asking(write: Callable, prepare: Callable, *, asker: AskPerson, context_type: type, name: str, doc: str,
            params: list[inspect.Parameter], title: str = "", word: str = "",
            skip: Callable[[dict], bool] | None = None, show: Callable[[dict], dict] | None = None,
            args_max: int = ARGS_MAX, module: str = "") -> Callable:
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
        if not can_elicit(ctx):
            return _Plan("stop", ConfirmationUnavailable(asker.unavailable(word)))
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
        return Elicit(bookbot_plan.question, confirm_schema(bookbot_plan.preview.word))

    async def tool(ctx=None, bookbot_plan: _Plan | None = None, bookbot_answer=None, **kwargs):
        p = bookbot_plan
        if p is None:
            raise ConfirmationUnavailable(asker.refusal("This tool needs the MCP server to ask the person. Nothing "
                                                        "was written."))
        if p.kind == "direct":
            return await _value(write(preview=None, **kwargs))
        if p.kind == "stop":
            raise p.error
        if p.kind == "refused":
            return p.result
        word_now = p.preview.word
        if not questions.close(p.key, p.request):
            raise PermissionError(f"Request {p.request} was answered already, or it is too old. Nothing was written. "
                                  "Call the tool again to ask the person again.")
        action = getattr(bookbot_answer, "action", None)
        if action != "accept":
            raise PermissionError(f"The person did not confirm ({action}). Nothing was written.")
        if bookbot_answer.data.confirm.strip() != word_now:
            raise PermissionError(f"The person did not type {word_now}. Nothing was written.")
        now = await _value(prepare(**kwargs))
        if not isinstance(now, Preview) or now.digest() != p.key[1]:
            label = p.preview.label
            raise PermissionError(f"The {label} changed after the person was asked, so the person did not see this "
                                  f"write. Nothing was written. Call the tool again to show the new {label}.")
        asker.confirmed(word_now)
        return await _value(write(preview=now, **kwargs))

    plan.__signature__ = inspect.Signature(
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
