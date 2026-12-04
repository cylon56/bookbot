"""Typed confirmation by the person (MCP elicitation) and the read-only filter for tools."""

from __future__ import annotations

from collections.abc import Callable, Iterable


class ConfirmationUnavailable(PermissionError):
    """The client cannot ask the person to type the word."""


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
