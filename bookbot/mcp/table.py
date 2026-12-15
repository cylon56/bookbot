"""The tool table of an MCP server: which operations are tools, and the kind of each. No MCP SDK import.

bookbot's own server (`bookbot mcp serve`) uses it, and so can the MCP server of a repo that builds its own tool table
(bookbot.api.host.mcp_operations and tool_kind):

  from bookbot.api.host import mcp_operations, tool_kind
  table = {spec.tool_name: tool_kind(spec) for spec in mcp_operations(ROOT, hidden={"task.run"})}

A server that keeps a fixed table of its tools (a safety check: each new tool must be named by hand) can compare it
with this one. A new version of bookbot can add operations (0.5 adds plugins.list and the operations of the
simplefin plugin); this function gives only the ones that may be tools.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path

from bookbot import ops

KINDS = ("read", "confirm")  # The kinds of the tool of an operation.
KIND_KEY = "bookbot/kind"  # The key in the `_meta` of each tool that holds its kind.
# In the `_meta` of each tool of kind confirm. Claude Code then asks the person before each call of the tool, also in
# its auto and bypassPermissions modes, and refuses the call where it cannot ask (claude -p). A second human gate,
# before the question of the server. Other clients ignore it.
USER_INTERACTION_KEY = "anthropic/requiresUserInteraction"


def tool_kind(spec: ops.Op) -> str:
    """The kind of the tool of an operation: "confirm" for one that writes (a confirming tool asks the person before
    a real write), "read" for one that does not."""
    return "confirm" if spec.writes else "read"


def mcp_operations(root: Path | str | None = None, *, hidden: Iterable[str] = (), read_only: bool = False,
                   registry: Mapping[str, ops.Op] | None = None) -> list[ops.Op]:
    """The operations that an MCP server of the repo at root may serve, in name order:
    - from the catalog of the repo (bookbot.plugins.current(root)): bookbot's operations, the ones of books.yaml
      `operations` and of each plugin that loaded. registry: use this one in place of the catalog.
    - only the ones on the mcp surface (Op.on("mcp")): never one for the command line only, never one of a plugin
      whose grant in books.yaml leaves mcp out;
    - not the ones named in hidden (operation names, for example {"task.run"});
    - read_only: not the ones that write.
    A write in this list must be a confirming tool (tool_kind gives "confirm"): bookbot.ops.attach or
    confirming_tool make it one."""
    if registry is None:
        from bookbot import plugins  # The catalog imports the operations of the repo: only when it is needed.

        registry = plugins.current(root).registry
    hide = set(hidden)
    return [o for o in ops.operations(dict(registry))
            if o.on("mcp") and o.name not in hide and not (read_only and o.writes)]


def tool_kinds(registry: Mapping[str, ops.Op] | None = None, root: Path | str | None = None) -> dict[str, str]:
    """Each MCP tool of the operations (mcp_operations: the catalog of the repo at root, or this registry) and its
    kind: tool name -> "read" or "confirm". A host MCP server that keeps a fixed table of its tool kinds can merge
    this one, so that a new bookbot operation does not break it."""
    return {o.tool_name: tool_kind(o) for o in mcp_operations(root, registry=registry)}
