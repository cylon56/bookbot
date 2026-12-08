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
    # The MCP kit that a repo server uses: its guard, its audit log, its tokens (API 1.1).
    "QUESTION_TTL": "bookbot.mcp.confirm:QUESTION_TTL", "can_elicit": "bookbot.mcp.confirm:can_elicit",
    "read_tools": "bookbot.mcp.confirm:read_tools", "Questions": "bookbot.mcp.tools:Questions",
    "digest": "bookbot.mcp.tools:digest", "PLAN_ARG": "bookbot.mcp.tools:PLAN_ARG",
    "ANSWER_ARG": "bookbot.mcp.tools:ANSWER_ARG", "RESOLVED_ARGS": "bookbot.mcp.tools:RESOLVED_ARGS",
    "KIND_KEY": "bookbot.mcp.table:KIND_KEY", "USER_INTERACTION_KEY": "bookbot.mcp.table:USER_INTERACTION_KEY",
    "client_of": "bookbot.mcp.server:client_of", "Token": "bookbot.mcp.auth:Token",
    "AuthError": "bookbot.mcp.auth:AuthError", "token_fields": "bookbot.mcp.auth:FIELDS",
    "audit_schema": "bookbot.mcp.auth:SCHEMA", "args_digest": "bookbot.mcp.auth:args_digest",
    "redact": "bookbot.security:redact",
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
