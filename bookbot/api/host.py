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
    # The tool table of a repo's own MCP server.
    "mcp_operations": "bookbot.mcp.table:mcp_operations", "tool_kind": "bookbot.mcp.table:tool_kind",
    # A confirming tool for a function that is not an operation.
    "asking_tool": "bookbot.mcp.tools:asking_tool", "Preview": "bookbot.mcp.tools:Preview",
    "Confirm": "bookbot.mcp.tools:Confirm", "confirm_schema": "bookbot.mcp.tools:confirm_schema",
    "arguments": "bookbot.mcp.tools:arguments", "question": "bookbot.mcp.tools:question",
    "ARGS_MAX": "bookbot.mcp.tools:ARGS_MAX", "AskPerson": "bookbot.mcp.confirm:AskPerson",
    "ConfirmationUnavailable": "bookbot.mcp.confirm:ConfirmationUnavailable",
    "confirm_word": "bookbot.mcp.confirm:confirm_word",
    # The MCP kit that a repo server uses: its guard, its audit log, its tokens.
    "QUESTION_TTL": "bookbot.mcp.confirm:QUESTION_TTL", "can_elicit": "bookbot.mcp.confirm:can_elicit",
    "read_tools": "bookbot.mcp.confirm:read_tools", "Questions": "bookbot.mcp.tools:Questions",
    "digest": "bookbot.mcp.tools:digest", "PLAN_ARG": "bookbot.mcp.tools:PLAN_ARG",
    "ANSWER_ARG": "bookbot.mcp.tools:ANSWER_ARG", "RESOLVED_ARGS": "bookbot.mcp.tools:RESOLVED_ARGS",
    "KIND_KEY": "bookbot.mcp.table:KIND_KEY", "USER_INTERACTION_KEY": "bookbot.mcp.table:USER_INTERACTION_KEY",
    "client_of": "bookbot.mcp.server:client_of", "Token": "bookbot.mcp.auth:Token",
    "AuthError": "bookbot.mcp.auth:AuthError", "token_fields": "bookbot.mcp.auth:FIELDS",
    "audit_schema": "bookbot.mcp.auth:SCHEMA", "args_digest": "bookbot.mcp.auth:args_digest",
    "redact": "bookbot.security:redact",
    # The token store and the audit table of a repo server, with the settings of its books.yaml mcp: section.
    "mcp_settings": "bookbot.mcp.auth:settings_from_config", "McpSettings": "bookbot.mcp.auth:McpSettings",
    "load_tokens": "bookbot.mcp.auth:load_tokens", "save_tokens": "bookbot.mcp.auth:save_tokens",
    "mint_token": "bookbot.mcp.auth:mint", "verify_token": "bookbot.mcp.auth:verify",
    "list_tokens": "bookbot.mcp.auth:list_tokens", "revoke_token": "bookbot.mcp.auth:revoke",
    "migrate_tokens": "bookbot.mcp.auth:migrate_from_db", "connect_audit": "bookbot.mcp.auth:connect",
    "audit_row": "bookbot.mcp.auth:audit",
    # An ingestion engine of the repo (sources.yaml `engine: external`). Provisional.
    "load_pipeline": "bookbot.pipeline.sources:load_pipeline", "Pipeline": "bookbot.pipeline.sources:Pipeline",
    "Step": "bookbot.pipeline.sources:Step", "plan_steps": "bookbot.pipeline.due:plan",
    "last_good_runs": "bookbot.pipeline.status:last_good_runs", "log_entries": "bookbot.pipeline.status:log_entries",
    "source_status": "bookbot.pipeline.status:source_status", "input_date": "bookbot.pipeline.status:input_date",
    "last_json": "bookbot.pipeline.runner:last_json", "step_report": "bookbot.pipeline.runner:step_report",
    "name_late_lines": "bookbot.pipeline.runner:name_late_lines", "trim_log": "bookbot.pipeline.runner:trim_log",
    "alert_key": "bookbot.pipeline.alerts:alert_key", "alert_state": "bookbot.pipeline.alerts:alert_state",
    "join_alerts": "bookbot.pipeline.alerts:join_alerts", "run_alerts": "bookbot.pipeline.alerts:run_alerts",
    "sorted_runs": "bookbot.pipeline.alerts:sorted_runs", "alert_changes": "bookbot.pipeline.morning:alert_changes",
    "sh": "bookbot.pipeline.proc:sh", "stop_group": "bookbot.pipeline.proc:stop_group",
    "TIMED_OUT": "bookbot.pipeline.proc:TIMED_OUT", "tracked_files": "bookbot.pipeline.gitfiles:tracked",
    "stageable_files": "bookbot.pipeline.gitfiles:stageable", "HELD_ENV": "bookbot.write.lock:HELD_ENV",
    "names_of": "bookbot.config:names_of", "audit_commits": "bookbot.pipeline.audit:audit_commits",
    # Fetch a connector step with no posting. Provisional, as the connector types of bookbot.api.
    "fetch_step": "bookbot.connectors.run:fetch_step", "Fetched": "bookbot.connectors.run:Fetched",
    # Late lines: a line dated before a balance entry of the book.
    "NewLine": "bookbot.connectors.post:NewLine", "late_lines": "bookbot.connectors.post:late_lines_of",
    "late_line_alert": "bookbot.connectors.post:late_line_alert",
    "late_line_causes": "bookbot.connectors.post:late_line_causes",
    "balance_failures": "bookbot.checks:balance_failures",
    # A dry run of host code: the checks of a book on a temporary copy of the repo with some files changed.
    "overlay": "bookbot.write.overlay:overlay", "check_changes": "bookbot.checks:check_changes",
    "load_uncached": "bookbot.checks:load_uncached",
    # Secret references (keychain:NAME, keychain:SERVICE/ACCOUNT, env:NAME).
    "resolve_secret": "bookbot.connectors.secrets:read_secret", "SecretError": "bookbot.connectors.secrets:SecretError",
    # Fava.
    "fava_guard": "bookbot.fava.guard:check",
}
# The names of an ingestion engine of the repo may still change in a minor version until bookbot 1.0: the end state
# is a repo on bookbot's runner (engine: bookbot), with its own steps as runner options. See docs/host-kit.md.
# fetch_step and Fetched give the connector types, which are provisional too (bookbot.api.PROVISIONAL).
PROVISIONAL = frozenset({
    "load_pipeline", "Pipeline", "Step", "plan_steps", "last_good_runs", "log_entries", "source_status", "input_date",
    "last_json", "step_report", "name_late_lines", "trim_log", "alert_key", "alert_state", "join_alerts",
    "run_alerts", "sorted_runs", "alert_changes", "sh", "stop_group", "TIMED_OUT", "tracked_files",
    "stageable_files", "HELD_ENV", "names_of", "audit_commits", "fetch_step", "Fetched"})
DEPRECATED: dict[str, str] = {}

__all__ = sorted(["API_VERSION", "PROVISIONAL", *_NAMES])


def __getattr__(name: str):
    value = _resolve(_NAMES, DEPRECATED, __name__, name)
    if name not in DEPRECATED:
        globals()[name] = value
    return value


def __dir__():
    return __all__
