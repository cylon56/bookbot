"""MCP tools from bookbot operations that write. A person must type the word of the operation before a real write.

bookbot.ops.attach(server, confirm=..., context_type=...) uses confirming_tool for each operation that writes, and
adds each read operation as a plain tool. An operation that writes becomes an async tool:
  dry_run true (the default)   run it. Nothing is written.
  dry_run false                run the dry run first, show its result to the person, ask for the word
                               (MCP elicitation, through the `confirm` function of the server), then run it.
So an agent cannot write alone: the server asks the person, not the agent.
"""

import inspect
import json
from collections.abc import Awaitable, Callable
from typing import Any

from bookbot import ops

PREVIEW = 700  # Characters of the dry-run result in the question to the person.


def confirming_tool(spec: ops.Op, confirm: Callable[[Any, str, str], Awaitable[None]], context_type: type,
                    registry: dict[str, ops.Op] | None = None, defaults: dict | None = None,
                    fixed: dict | None = None) -> Callable:
    """An async tool function for an operation that writes. confirm(ctx, word, message) must raise unless the
    person typed the word. context_type: the Context class of the MCP SDK (the server injects it as `ctx`).
    defaults: input values for this surface, which the caller can replace. fixed: input values that the caller cannot
    give (for example the repo root): a fixed field is not in the signature and its value is forced. The fields
    `root` and `trigger` are always fixed (bookbot.ops.surface_fixed): `root` is the repo of the server, and
    `trigger` is the `trigger` of defaults, or "mcp"."""
    if not spec.writes:
        raise ValueError(f"{spec.name} does not write: use bookbot.ops.attach")

    fixed = ops.surface_fixed(spec, fixed, trigger=str((defaults or {}).get("trigger", "mcp")))

    async def tool(ctx=None, **kwargs):
        data = {**(defaults or {}), **kwargs, **fixed}
        if data.get("dry_run", True) is True:
            return ops.run(spec.name, data, registry)
        preview = ops.run(spec.name, {**data, "dry_run": True}, registry)
        if preview.get("ok") is False:
            return {**preview, "message_to_agent": "The dry run failed, so nothing was written and nobody was asked."}
        text = json.dumps(preview, sort_keys=True)
        await confirm(ctx, spec.confirm, f"{spec.name}: {spec.help.splitlines()[0]}\nThe dry run gave: "
                      + (text if len(text) <= PREVIEW else text[:PREVIEW] + " ..."))
        return ops.run(spec.name, data, registry)

    params = [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY, annotation=f.annotation,
                                default=inspect.Parameter.empty if f.is_required() else f.get_default(
                                    call_default_factory=True))
              for n, f in spec.input.model_fields.items() if n not in fixed]
    params.append(inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=context_type | None, default=None))
    tool.__signature__ = inspect.Signature(params, return_annotation=dict)
    tool.__annotations__ = {**{p.name: p.annotation for p in params}, "return": dict}
    tool.__name__, tool.__doc__ = spec.tool_name, spec.help
    return tool
