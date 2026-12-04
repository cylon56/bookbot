"""Month close: a `custom "period-close" "YYYY-MM"` entry closes that month.

  2026-02-05 custom "period-close" "2026-01"

Use it in a repo that closes months, not years. It satisfies PeriodPolicy.
"""

import datetime as dt
from collections.abc import Iterable

from beancount.core import data

CLOSE_TYPE = "period-close"


def closed_months(entries: Iterable) -> set[str]:
    """The months ("YYYY-MM") that have a period-close entry."""
    return {str(e.values[0].value) for e in entries
            if isinstance(e, data.Custom) and e.type == CLOSE_TYPE and e.values}


def is_closed(entries_or_months: Iterable, date: dt.date) -> bool:
    """True when the month of date is closed. Give the entries or a set of "YYYY-MM" months."""
    items = list(entries_or_months)
    months = set(items) if all(isinstance(x, str) for x in items) else closed_months(items)
    return date.strftime("%Y-%m") in months


class MonthClosePolicy:
    """A PeriodPolicy based on period-close entries."""

    def __init__(self, entries: Iterable) -> None:
        self.months = frozenset(closed_months(entries))

    def is_closed(self, date: dt.date) -> bool:
        return date.strftime("%Y-%m") in self.months
