"""Periods: which dates of a book are closed.

A PeriodPolicy answers one question: is this date closed? The year lock (year_lock.py) and the month close
(month_close.py) both satisfy it.
"""

import datetime as dt
from typing import Protocol


class PeriodPolicy(Protocol):
    def is_closed(self, date: dt.date) -> bool:
        """True when a change dated on this day needs approval."""
        ...
