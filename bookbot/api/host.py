"""The public API for code that runs bookbot itself: a repo's own MCP server, Fava extension or runner. Same rules
as bookbot.api (one API_VERSION). A plugin does not need these names. See docs/host-kit.md.

  from bookbot.api.host import load_catalog, attach, confirming_tool, mcp_operations, tool_kind
"""

from bookbot.api import API_VERSION as API_VERSION
from bookbot.api import _resolve

_NAMES = {
    # The operations of a repo.
    "load_operations": "bookbot.catalog:load_operations", "load_catalog": "bookbot.plugins:load_catalog",
    "current_catalog": "bookbot.plugins:current", "Catalog": "bookbot.plugins:Catalog",
    "Op": "bookbot.ops:Op", "operations": "bookbot.ops:operations", "call": "bookbot.ops:call",
    "describe": "bookbot.ops:describe", "cli": "bookbot.ops:cli", "render_docs": "bookbot.ops:render_docs",
    # MCP.
    "attach": "bookbot.ops:attach", "as_tool": "bookbot.ops:as_tool", "surface_fixed": "bookbot.ops:surface_fixed",
    "confirming_tool": "bookbot.mcp.tools:confirming_tool",
    # The tool table of a repo's own MCP server (API 1.1).
    "mcp_operations": "bookbot.mcp.table:mcp_operations", "tool_kind": "bookbot.mcp.table:tool_kind",
    # A confirming tool for a function that is not an operation (API 1.1).
    "asking_tool": "bookbot.mcp.tools:asking_tool", "Preview": "bookbot.mcp.tools:Preview",
    "Confirm": "bookbot.mcp.tools:Confirm", "confirm_schema": "bookbot.mcp.tools:confirm_schema",
    "arguments": "bookbot.mcp.tools:arguments", "question": "bookbot.mcp.tools:question",
    "ARGS_MAX": "bookbot.mcp.tools:ARGS_MAX", "AskPerson": "bookbot.mcp.confirm:AskPerson",
    "ConfirmationUnavailable": "bookbot.mcp.confirm:ConfirmationUnavailable",
    "confirm_word": "bookbot.mcp.confirm:confirm_word",
    # Fava.
    "fava_guard": "bookbot.fava.guard:check",
}
DEPRECATED: dict[str, str] = {}

__all__ = sorted(["API_VERSION", *_NAMES])


def __getattr__(name: str):
    value = _resolve(_NAMES, DEPRECATED, __name__, name)
    if name not in DEPRECATED:
        globals()[name] = value
    return value


def __dir__():
    return __all__
