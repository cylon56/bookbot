"""Guard for ledger writes: check proposed text, then write with a rollback.

The checks are generic. They hold for any Beancount book that an agent writes to.
- Proposed text may hold only a few directive types. It may not hold include, option, plugin, push or pop lines.
- A custom entry passes only when the caller lists its type. The default list is empty.
- Entries in a closed year need an explicit approval. So do entries in a closed month, when the caller passes the
  closed months (a repo that closes months, see bookbot.periods.month_close). The default is none.
- A repo can give validators: functions that see each proposed entry and can refuse it (for example "this entry
  does not belong to the entity of this book"). The default is none.
- A write backs up its files first. On any error, every file goes back to its old text.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from pathlib import Path

from beancount.core import data
from beancount.parser import parser

from bookbot.generated import replace_bytes

ALLOWED_DIRECTIVES = (data.Transaction, data.Balance, data.Price, data.Note, data.Custom)
# Lines that change what the loader reads. The server never writes them. An include in a year file would load
# any file (for example one that is not in git) into the book.
FORBIDDEN_LINE = re.compile(r"^(include|option|plugin|pushtag|poptag|pushmeta|popmeta)(\s|$)", re.I)


class WriteRejected(Exception):
    """A write that the guard refuses. The message says why."""


Validator = Callable[[object], "str | None"]  # An entry in; a refusal text out, or None (or "") when the entry is good.


def validate_entries(entries: Iterable, validators: Iterable[Validator]) -> None:
    """Call each validator for each entry. The first refusal raises WriteRejected, so the write stops.

    A validator returns a text that says why it refuses the entry, or None. It can also raise WriteRejected. Any
    other error of a validator also stops the write: a check that cannot run does not pass."""
    validators = list(validators)
    for e in entries:
        for check in validators:
            try:
                problem = check(e)
            except WriteRejected:
                raise
            except Exception as exc:
                name = getattr(check, "__name__", "validator")
                raise WriteRejected(f"The check {name} failed on an entry of {e.date}: {exc}") from exc
            if problem:
                raise WriteRejected(str(problem))


def parse_proposed(text: str, allowed_custom: Iterable[str] = (), validators: Iterable[Validator] = ()) -> list:
    """Parse proposed ledger text. Return the entries, or raise WriteRejected.

    validators: checks of the repo, called for every entry after the checks of the guard (see validate_entries).

    A custom entry is refused unless its type is in allowed_custom. A custom entry can load code (fava-extension),
    change a view (fava-option), lock a year (year-lock) or fake a log (ingest-run). The caller decides.
    """
    allowed_custom = frozenset(allowed_custom)
    for line in text.splitlines():
        m = FORBIDDEN_LINE.match(line)
        if m:
            raise WriteRejected(f"The {m.group(1).lower()} directive is not allowed. Change includes, options and "
                                "plugins by review.")
    entries, errors, options = parser.parse_string(text)
    if errors:
        raise WriteRejected("Parse error: " + "; ".join(e.message for e in errors[:5]))
    if options.get("include") or options.get("plugin") or options.get("plugin_processing_mode") == "raw":
        raise WriteRejected("Includes, options and plugins are not allowed. Change them by review.")
    if not entries:
        raise WriteRejected("No entries in the text.")
    for e in entries:
        if not isinstance(e, ALLOWED_DIRECTIVES):
            raise WriteRejected(f"{type(e).__name__} directives are not allowed. Change accounts or options by review.")
        if isinstance(e, data.Custom) and e.type not in allowed_custom:
            hint = " Lock a year with the lock command of the repo." if e.type == "year-lock" else ""
            raise WriteRejected(f'The custom type "{e.type}" is not allowed in a write.{hint}')
    validate_entries(entries, validators)
    return entries


def check_text(text: str, allowed_custom: Iterable[str] = (), validators: Iterable[Validator] = ()) -> list[str]:
    """Return the problems of proposed text. An empty list means that the text may be written."""
    try:
        parse_proposed(text, allowed_custom, validators)
    except WriteRejected as exc:
        return [str(exc)]
    return []


def closed_years_of(dates: Iterable, last_closed_year: int) -> list[int]:
    """The closed years (up to last_closed_year) that the dates touch, sorted."""
    return sorted({d.year for d in dates if d.year <= last_closed_year})


def closed_months_of(dates: Iterable, closed_months: Iterable[str]) -> list[str]:
    """The closed months ("YYYY-MM") that the dates touch, sorted."""
    closed = frozenset(closed_months)
    return sorted({m for d in dates if (m := d.strftime("%Y-%m")) in closed})


def check_closed_years(entries: Iterable, last_closed_year: int, allow_closed_years: bool,
                       closed_months: Iterable[str] = ()) -> None:
    """Raise WriteRejected if an entry is in a closed year or a closed month and the owner did not approve it.

    closed_months is the set of "YYYY-MM" months with a period-close entry (bookbot.periods.month_close.closed_months).
    The default is none, so a repo that closes years only sees no change. The message names the year or the month.
    """
    entries = list(entries)
    closed = closed_years_of((e.date for e in entries), last_closed_year)
    if closed and not allow_closed_years:
        raise WriteRejected(f"Entries in closed year(s) {closed}. The owner must approve a change to a closed year.")
    months = closed_months_of((e.date for e in entries), closed_months)
    if months and not allow_closed_years:
        raise WriteRejected(f"Entries in closed month(s) {months}. The owner must approve a change to a closed month.")


class FileBackup:
    """The bytes of some files, kept so that restore() can put them back exactly (a CRLF file stays CRLF). A file
    that did not exist is removed."""

    def __init__(self, paths: Iterable[Path]) -> None:
        self.data: dict[Path, bytes | None] = {Path(p): (Path(p).read_bytes() if Path(p).exists() else None)
                                               for p in paths}

    @property
    def texts(self) -> dict[Path, str | None]:
        """The kept files as text (UTF-8)."""
        return {p: None if b is None else b.decode("utf-8", errors="replace") for p, b in self.data.items()}

    def restore(self) -> None:
        for p, content in self.data.items():
            if content is None:
                if p.exists():
                    p.unlink()
            elif not p.exists() or p.read_bytes() != content:
                replace_bytes(p, content)  # In one step: a restore that stops in the middle leaves no half file.


def guarded_write(files: Iterable[Path], write: Callable[[], object], check: Callable[[], str]) -> object:
    """Run write(), then check(). check() returns an error text, or an empty string when all is well.

    On a failed check, raise WriteRejected. On any error, restore every file first, then raise the error.
    Return the result of write().
    """
    backup = FileBackup(files)
    try:
        result = write()
        error = check()
        if error:
            raise WriteRejected(error)
    except BaseException:
        backup.restore()
        raise
    return result
