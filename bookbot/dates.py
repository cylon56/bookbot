"""Dates from Unix timestamps (each call names a time zone: this module has no default time zone), and the one
parser of a date that a person gives (date_of)."""

import datetime as dt
import re
from zoneinfo import ZoneInfo

DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def date_of(text, what: str = "date") -> dt.date:
    """A day YYYY-MM-DD that a person or an agent gave, ASCII digits only (fromisoformat alone also takes 20250101
    and other forms). OpError (one line, no traceback) when it is not one."""
    from bookbot.ops import OpError

    value = str(text).strip()
    try:
        if not DATE.fullmatch(value):
            raise ValueError(value)
        return dt.date.fromisoformat(value)
    except ValueError:
        raise OpError(f"the {what} must be a date YYYY-MM-DD, not {text!r}") from None


def _zone(tz: str | dt.tzinfo) -> dt.tzinfo:
    return ZoneInfo(tz) if isinstance(tz, str) else tz


def book_date(stamp: int | float, tz: str | dt.tzinfo) -> dt.date:
    """The calendar date of a Unix timestamp in the time zone tz."""
    return dt.datetime.fromtimestamp(int(stamp), _zone(tz)).date()


def book_timestamp(day: dt.date, tz: str | dt.tzinfo) -> int:
    """The Unix timestamp of the start of a day in the time zone tz."""
    return int(dt.datetime.combine(day, dt.time(), _zone(tz)).timestamp())
