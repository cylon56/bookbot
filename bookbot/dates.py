"""Dates from Unix timestamps. Each call names a time zone. This module has no default time zone."""

import datetime as dt
from zoneinfo import ZoneInfo


def _zone(tz: str | dt.tzinfo) -> dt.tzinfo:
    return ZoneInfo(tz) if isinstance(tz, str) else tz


def book_date(stamp: int | float, tz: str | dt.tzinfo) -> dt.date:
    """The calendar date of a Unix timestamp in the time zone tz."""
    return dt.datetime.fromtimestamp(int(stamp), _zone(tz)).date()


def book_timestamp(day: dt.date, tz: str | dt.tzinfo) -> int:
    """The Unix timestamp of the start of a day in the time zone tz."""
    return int(dt.datetime.combine(day, dt.time(), _zone(tz)).timestamp())
