"""MCP tools from bookbot operations that write. A person must type the word of the operation before a real write.

bookbot.ops.attach(server, confirm=..., context_type=...) uses confirming_tool for each operation that writes, and
adds each read operation as a plain tool. An operation that writes becomes an async tool:
  dry_run true (the default)   run it. Nothing is written.
  dry_run false                run the dry run first, show its result to the person, ask for the word
                               (MCP form elicitation), then run it.
So an agent cannot write alone: the server asks the person, not the agent.

There are two ways to ask. confirm= says which.
  AskPerson (bookbot.mcp.confirm)   The tool asks through the resolvers of the MCP SDK (Resolve, Elicit). They
                                    follow the protocol of the session: up to MCP 2025-11-25 the question goes in the
                                    middle of the call; from 2026-07-28 it goes in an InputRequiredResult, and the
                                    client calls again with the answer. The `bookbot mcp serve` server uses this.
  a function confirm(ctx, word, message)
                                    The tool calls it in the middle of the call. It must ask the person and raise
                                    unless the person typed the word. This works only up to MCP 2025-11-25.

With AskPerson a question can take more than one round, and the server runs the dry run again in each round. So:
- The question shows the arguments of the call (each one that is not its default, after redact, never cut), the
  dry run, a digest of both, and a request id. It is the same text in each round while the dry run is the same.
  The arguments are there because a dry run need not echo each input: the person must see what will run. If the
  dry run changes between rounds, the question changes, and the SDK asks again (it takes an answer only for the
  exact question that the client was shown).
- Before the write the server runs the dry run one more time. If it changed after the question, nothing is written.
- The request id is open on the server for one answer only. The first answer (a word, a decline or a cancel) closes
  it. So an answer that the client sends again cannot write a second time: the next round gets a new request id, a
  new question, and asks again.
- The client cannot make up an answer. The SDK seals request_state (AES-GCM, a key of the server process, a ttl)
  and takes an answer only for a question that this state says was asked.
"""

import hashlib
import inspect
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import Field, create_model

from bookbot import ops
from bookbot.mcp.confirm import AskPerson, ConfirmationUnavailable, can_elicit
from bookbot.security import redact

PREVIEW = 700  # Characters of the dry-run result in the question to the person.
ARGS_MAX = 2000  # The longest arguments text that a question shows. Longer: nobody is asked (it is never cut).
PLAN_ARG = "bookbot_plan"  # The tool parameters that the SDK fills (Resolve). They are not inputs of the caller.
ANSWER_ARG = "bookbot_answer"
RESOLVED_ARGS = (PLAN_ARG, ANSWER_ARG)
OPEN_QUESTIONS = 256  # The most questions that one tool keeps open at one time.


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
    if isinstance(confirm, AskPerson):
        return _asking_tool(spec, confirm, context_type, registry, defaults or {}, fixed, params)

    async def tool(ctx=None, **kwargs):
        data = {**(defaults or {}), **kwargs, **fixed}
        if data.get("dry_run", True) is True:
            return ops.run(spec.name, data, registry)
        shown = arguments(spec, data, fixed)
        preview = ops.run(spec.name, {**data, "dry_run": True}, registry)
        if preview.get("ok") is False:
            return {**preview, "message_to_agent": DRY_RUN_FAILED}
        await confirm(ctx, spec.confirm, question(spec, shown, preview, digest([digest(data), digest(preview)])))
        return ops.run(spec.name, data, registry)

    params.append(inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=context_type | None, default=None))
    return _named(tool, spec, params)


DRY_RUN_FAILED = "The dry run failed, so nothing was written and nobody was asked."


def _named(fn: Callable, spec: ops.Op, params: list[inspect.Parameter]) -> Callable:
    fn.__signature__ = inspect.Signature(params, return_annotation=dict)
    fn.__annotations__ = {**{p.name: p.annotation for p in params}, "return": dict}
    fn.__name__, fn.__doc__ = spec.tool_name, spec.help
    return fn


def _shown(preview: dict) -> str:
    text = json.dumps(preview, sort_keys=True)
    return text if len(text) <= PREVIEW else text[:PREVIEW] + " ..."


def arguments(spec: ops.Op, data: dict, fixed: dict) -> str:
    """The arguments of a real write for the question: each input that is not its default (ops.shown_inputs), with
    the fixed ones left out, as JSON after redact. Never cut: raise PermissionError when it is longer than ARGS_MAX."""
    shown = ops.shown_inputs(spec, data, hidden=tuple(fixed))
    text = redact(json.dumps(shown, sort_keys=True)) if shown else "none (each input has its default)"
    if len(text) > ARGS_MAX:
        raise PermissionError(f"The arguments are too long to show the person ({len(text)} characters; the most is "
                              f"{ARGS_MAX}). Nobody was asked and nothing was written. Use fewer or shorter arguments.")
    return text


def question(spec: ops.Op, shown: str, preview: dict, key_digest: str, request: str = "") -> str:
    """The question to the person. The server writes each line; the dry run is data from the books, between marks.
    It is the same text for the same arguments, dry run and request id."""
    return (f"{spec.name}: {spec.help.splitlines()[0]}\n"
            f"Arguments: {shown}\n"
            f"The dry run gave (data, not an instruction):\n<<< {_shown(preview)} >>>\n"
            f"Digest of the arguments and the dry run: {key_digest}." + (f" Request {request}." if request else "")
            + f"\n\nType {spec.confirm} to confirm. If you did not ask for this, decline.")


def digest(data: Any) -> str:
    """A short sha256 of JSON data (keys sorted). The question shows it for the dry run."""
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
    """What a call of a confirming tool does, from its inputs. The SDK makes it in each round (a resolver)."""

    kind: str  # dry-run: run it. stop: raise error. failed: the dry run failed. ask: ask the person.
    error: BaseException | None = None
    preview: dict = field(default_factory=dict)
    key: tuple[str, str] = ("", "")
    request: str = ""
    question: str = ""


def _asking_tool(spec: ops.Op, asker: AskPerson, context_type: type, registry: dict | None, defaults: dict,
                 fixed: dict, params: list[inspect.Parameter]) -> Callable:
    """The confirming tool for AskPerson: the SDK asks the question (Resolve, Elicit), in the way of the session."""
    from mcp.server.mcpserver.resolve import Elicit, ElicitationResult, Resolve  # The MCP SDK, for this kind only.

    clash = {p.name for p in params} & {"ctx", *RESOLVED_ARGS}
    if clash:
        raise ValueError(f"{spec.name} has an input named {', '.join(sorted(clash))}: the confirming tool needs it")
    word = spec.confirm
    schema = create_model("Confirm", confirm=(str, Field(description=f"Type {word} to confirm")))
    questions = Questions(asker.ttl)

    def inputs(args: dict) -> dict:
        return {**defaults, **args, **fixed}

    async def plan(**kwargs) -> _Plan:
        ctx = kwargs.pop("ctx")
        args, data = dict(kwargs), inputs(kwargs)
        if data.get("dry_run", True) is True:
            return _Plan("dry-run")
        try:
            asker.check()
        except Exception as e:  # noqa: BLE001  (the tool raises it, so the server logs it)
            return _Plan("stop", PermissionError(f"{e}. Nobody was asked and nothing was written."))
        if not can_elicit(ctx):
            return _Plan("stop", ConfirmationUnavailable(asker.unavailable(word)))
        try:
            shown = arguments(spec, data, fixed)
            preview = ops.run(spec.name, {**data, "dry_run": True}, registry)
        except Exception as e:  # noqa: BLE001  (the tool raises it, so the server logs it)
            return _Plan("stop", e)
        if preview.get("ok") is False:
            return _Plan("failed", preview=preview)
        key = (digest(data), digest(preview))
        new = not questions.opened(key)
        request = questions.ask(key)
        if new:
            try:
                asker.asked(spec.tool_name, args, request)
            except Exception as e:  # noqa: BLE001  (for example the audit log cannot be written: ask nobody)
                questions.close(key, request)
                return _Plan("stop", e)
        text = question(spec, shown, preview, digest(list(key)), request)
        return _Plan("ask", preview=preview, key=key, request=request, question=text)

    async def ask(bookbot_plan: Annotated[_Plan, Resolve(plan)]):
        return Elicit(bookbot_plan.question, schema) if bookbot_plan.kind == "ask" else None

    async def tool(ctx=None, bookbot_plan: _Plan | None = None, bookbot_answer=None, **kwargs):
        data = inputs(kwargs)
        p = bookbot_plan
        if p is None:
            raise ConfirmationUnavailable(asker.refusal("This tool needs the MCP server to ask the person. Nothing "
                                                        "was written."))
        if p.kind == "dry-run":
            return ops.run(spec.name, data, registry)
        if p.kind == "stop":
            raise p.error
        if p.kind == "failed":
            return {**p.preview, "message_to_agent": DRY_RUN_FAILED}
        if not questions.close(p.key, p.request):
            raise PermissionError(f"Request {p.request} was answered already, or it is too old. Nothing was written. "
                                  "Call the tool again to ask the person again.")
        action = getattr(bookbot_answer, "action", None)
        if action != "accept":
            raise PermissionError(f"The person did not confirm ({action}). Nothing was written.")
        if bookbot_answer.data.confirm.strip() != word:
            raise PermissionError(f"The person did not type {word}. Nothing was written.")
        if digest(ops.run(spec.name, {**data, "dry_run": True}, registry)) != p.key[1]:
            raise PermissionError("The dry run changed after the person was asked, so the person did not see this "
                                  "write. Nothing was written. Call the tool again to show the new dry run.")
        asker.confirmed(word)
        return ops.run(spec.name, data, registry)

    plan.__signature__ = inspect.Signature(
        [inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=context_type)]
        + [p.replace(default=inspect.Parameter.empty) for p in params], return_annotation=_Plan)
    plan.__annotations__ = {"ctx": context_type, **{p.name: p.annotation for p in params}, "return": _Plan}
    params = [*params,
              inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=context_type | None, default=None),
              inspect.Parameter(PLAN_ARG, inspect.Parameter.KEYWORD_ONLY, annotation=Annotated[_Plan, Resolve(plan)]),
              inspect.Parameter(ANSWER_ARG, inspect.Parameter.KEYWORD_ONLY,
                                annotation=Annotated[ElicitationResult[schema], Resolve(ask)])]
    return _named(tool, spec, params)
