"""Typed confirmation by the person (MCP elicitation) and the read-only filter for tools."""

from __future__ import annotations

from collections.abc import Callable, Iterable

QUESTION_TTL = 600.0  # Seconds that a question stays open. The MCP SDK seals request_state for 600 s by default.


class ConfirmationUnavailable(PermissionError):
    """The client cannot ask the person to type the word."""


class AskPerson:
    """confirm= for bookbot.ops.attach and confirming_tool: the person types the word, through MCP form elicitation.

    The tool asks in the way of the session (bookbot.mcp.tools). Up to MCP 2025-11-25 it asks in the middle of the
    call. From MCP 2026-07-28 it gives the question in an InputRequiredResult, and the client calls again with the
    answer. A plain function as confirm= can ask only in the middle of a call, so only the first works there.
      check       called before the dry run and the question. It raises to stop (for example for a revoked token).
                  Then nobody is asked and nothing is written.
      authorize   called with (tool name, arguments) after check() and before can_elicit/prepare/asked. It raises
                  to refuse unauthorized calls before any dry run or elicitation runs.
      confirmed   called with the word when the person typed it, just before the write (for example for the audit log).
                  If it raises, nothing is written.
      asked       called with (tool name, arguments, request id) when a new question goes to the person (the first
                  round). If it raises, nobody is asked.
      hint        a sentence at the end of a refusal (for example how to write without MCP).
      ttl         seconds that a question stays open. Make it the ttl of the request_state of the server.
    """

    def __init__(self, *, check: Callable[[], None] | None = None, confirmed: Callable[[str], None] | None = None,
                 hint: str = "", ttl: float = QUESTION_TTL, asked: Callable[[str, dict, str], None] | None = None,
                 authorize: Callable[[str, dict], None] | None = None):
        self.check = check or (lambda: None)
        self.confirmed = confirmed or (lambda word: None)
        self.asked = asked or (lambda tool, args, request: None)
        self.authorize = authorize or (lambda tool, args: None)
        self.hint = hint
        self.ttl = ttl

    def refusal(self, text: str) -> str:
        return f"{text} {self.hint}".strip()

    def unavailable(self, word: str = "") -> str:
        return self.refusal(f"This write needs the person to type {word or 'a word'} in their MCP client, and this "
                            "client cannot ask (it has no form elicitation). Nothing was written.")


def can_elicit(ctx) -> bool:
    """True when the client declared form-mode elicitation (an empty `elicitation: {}` counts)."""
    try:
        caps = ctx.request_context.session.client_capabilities
    except Exception:
        return False
    e = getattr(caps, "elicitation", None)
    return e is not None and (e.form is not None or e.url is None)


def confirm_word(years: list[int], book_word: str = "BOOK", change_word: str = "CHANGE {year}") -> str:
    """The word to type. book_word for an open period. change_word, with {year} filled in (several years are
    joined with a space), when the write touches a closed year."""
    if not years:
        return book_word
    return change_word.format(year=" ".join(str(y) for y in years))


def read_tools(tools: Iterable[Callable], write_names: set[str] | frozenset[str]) -> list[Callable]:
    """The tools that are not in write_names, in the same order. For a read-only server."""
    return [t for t in tools if t.__name__ not in write_names]
