"""Beancount text helpers, and the one rule of a line that waits for a decision (is_waiting)."""

import re

# The one rule of an account name in bookbot: a root, then one or more parts. A part starts with a capital letter or
# a digit (Beancount takes both: Assets:US:401k, Assets:Bank:1234, Expenses:Taxes:2026), then letters, digits or "-".
# Anchored (\A ... \Z): a .match() never takes a text with a new line after a valid name.
ACCOUNT = re.compile(r"\A(Assets|Liabilities|Equity|Income|Expenses)(:[A-Z0-9][A-Za-z0-9-]*)+\Z")

# An account of lines that wait: Expenses:Uncategorized, Income:Uncategorized (or an account below them), or any
# account whose last part is Uncategorized (Expenses:Food:Uncategorized).
UNCATEGORIZED = re.compile(r"^(?:(?:Expenses|Income):Uncategorized(?::.*)?|.*:Uncategorized)$")


def is_uncategorized(account: str) -> bool:
    return bool(UNCATEGORIZED.match(str(account)))


def is_waiting(entry) -> bool:
    """A transaction waits for a decision of the owner: the flag ! or a posting to an Uncategorized account. The one
    rule of review.list, periods.lock, report.determinism, export.summary and bookbot view."""
    return getattr(entry, "flag", None) == "!" or any(is_uncategorized(p.account)
                                                      for p in getattr(entry, "postings", None) or ())


def quote(s, *, apostrophe: bool = False, oneline: bool = False, backslash: bool = True) -> str:
    """Make a Beancount string literal.

    backslash: double each backslash.
    apostrophe: change each double quote to an apostrophe. Else escape it with a backslash.
    oneline: change each newline to a space.
    """
    s = str(s)
    if backslash:
        s = s.replace("\\", "\\\\")
    s = s.replace('"', "'" if apostrophe else '\\"')
    if oneline:
        s = s.replace("\n", " ")
    return '"' + s + '"'
