"""Lock closed months. bean-check fails if a locked month changes.

A book loads this module as `plugin "bookbot.periods.month_lock" "<options>"`.

A lock is a custom entry, dated on the last day of its month:

  2026-01-31 custom "month-lock" "2026-01" "<sha256>"
    version: "1"

The digest covers the locked entries dated in that month only, so a change to one month breaks one lock. An entry
has the same locked text as in the year lock (year_lock.py, version 2): transactions, balances, pads, opens and
closes, with no metadata. Each lock has a fingerprint file next to the file that holds the lock
(locks/<YYYY-MM>.txt): one short hash for each entry, and no amounts or names. When a lock fails, the error names
the entries that changed (file and line).

Options, separated by ";":
  scope=<regex>        Lock only the entries with an account that matches.
  custom=<a>,<b>       Also lock the custom entries of these types.
  flag=<f>,<g>         Lock only the transactions with one of these flags (for example flag=* leaves out "!").
  meta=<key>           Lock only the transactions that have this metadata key (for example the key that records
                       who approved the entry). Write meta=<key>:<value> to ask for one value. Each meta part
                       must hold.
  lock_opens=<bool>    Set lock_opens=false to exclude Open and Close directives from the lock digest (default true).
The flag and meta options filter transactions only. They do not filter balances, pads, opens, closes and customs.

A book that cannot load the plugin yet can give the same options in one entry. The month snapshot
(bookbot.snapshot) reads it, and the plugin reads it when the plugin has no options of its own:

  2026-01-01 custom "month-lock-options" "flag=*;meta=decided_by"

To write a lock, with its fingerprint file and its period-close entry (a dry run first; see periods/ops.py):

  bookbot periods.lock --period 2026-01 --no-dry-run

This command prints the entry and writes nothing unless you give --prints-dir:

  python -m bookbot.periods.month_lock <main.beancount> 2026-01 --prints-dir <folder of the locks file>/locks

To change a locked month, the owner must approve it. Then relock it:
bookbot periods.lock --period 2026-01 --relock --reason '...' --no-dry-run
"""

import argparse
import calendar
import collections
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import NamedTuple, cast

from beancount import loader
from beancount.core import data

from bookbot.generated import write_generated
from bookbot.periods import year_lock as yl

__plugins__ = ["month_lock"]

LOCK_TYPE = "month-lock"
OPTIONS_TYPE = "month-lock-options"
VERSION = "1"
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

LockError = collections.namedtuple("LockError", "source message entry")


class Options(NamedTuple):
    scope: re.Pattern | None = None
    customs: frozenset[str] = frozenset()
    flags: frozenset[str] = frozenset()  # Empty: every flag.
    meta: tuple[tuple[str, str | None], ...] = ()  # (key, value). A value of None means "the key is there".
    lock_opens: bool = True  # False: exclude Open and Close directives from the lock digest.


NO_OPTIONS = Options()  # Lock every entry of the locked types.


def _parse_bool(value: str, key: str) -> bool:
    low = value.strip().lower()
    if low in ("true", "1", "yes"):
        return True
    if low in ("false", "0", "no"):
        return False
    raise ValueError(f"{key} must be true or false, not {value!r}")


def parse_options(config: str | None) -> Options:
    """The options of a config text. The scope and custom parts have the syntax of the year lock."""
    scope, customs = yl.parse_options(config)
    flags, meta = set(), []
    lock_opens = True
    for part in (config or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == "flag" and value:
            flags |= {x.strip() for x in value.split(",") if x.strip()}
        elif key == "meta" and value.strip():
            name, sep, want = value.strip().partition(":")
            meta.append((name.strip(), want.strip() if sep else None))
        elif key == "lock_opens":
            lock_opens = _parse_bool(value, key)
    return Options(scope, customs, frozenset(flags), tuple(meta), lock_opens)


def book_options(entries, options_map=None) -> str | None:
    """The option text of a book: that of the plugin if the book loads it with options, else that of the
    `custom "month-lock-options"` entry, else None."""
    for name, config in (options_map or {}).get("plugin", []):
        if name.endswith("month_lock") and config:
            return config
    for e in entries:
        if isinstance(e, data.Custom) and e.type == OPTIONS_TYPE and e.values:
            return str(e.values[0].value)
    return None


def covers(e, opts: Options) -> bool:
    """True when the lock covers this entry: its type is locked and it passes the scope, flag and meta options."""
    if isinstance(e, data.Custom):
        return e.type in opts.customs and e.type not in (LOCK_TYPE, OPTIONS_TYPE, "year-lock")
    if not opts.lock_opens and isinstance(e, (data.Open, data.Close)):
        return False
    if yl._line(e) is None:
        return False
    if opts.scope is not None and not any(opts.scope.search(a) for a in yl._accounts(e)):
        return False
    if isinstance(e, data.Transaction):
        if opts.flags and e.flag not in opts.flags:
            return False
        for key, want in opts.meta:
            if key not in (e.meta or {}) or (want is not None and str(e.meta[key]) != want):
                return False
    return True


def month_of(date: dt.date) -> str:
    return date.strftime("%Y-%m")


def last_day(month: str) -> dt.date:
    """The last day of a "YYYY-MM" month. A text that is not a month is a ValueError."""
    if not MONTH.match(month):
        raise ValueError(f"month must be YYYY-MM, not {month!r}")
    year, mon = int(month[:4]), int(month[5:])
    return dt.date(year, mon, calendar.monthrange(year, mon)[1])


def fingerprints(entries, month: str, opts: Options = NO_OPTIONS) -> list[tuple[str, object]]:
    """(fingerprint, entry) for each locked entry dated in the month. A fingerprint is that of the year lock."""
    out = []
    for e in entries:
        if month_of(e.date) != month or not covers(e, opts):
            continue
        line = cast(str, yl._line(e, opts.customs))  # covers(e): its type is locked, so it has a line.
        out.append((hashlib.sha256(line.encode()).hexdigest()[:16], e))
    return out


def lock_entry(entries, month: str, opts: Options = NO_OPTIONS) -> tuple[str, list[str]]:
    """The text of the lock entry of a month, and the sorted fingerprints for its fingerprint file."""
    day = last_day(month)
    prints = sorted(fp for fp, _ in fingerprints(entries, month, opts))
    text = f'{day.isoformat()} custom "{LOCK_TYPE}" "{month}" "{yl.digest_of(prints)}"\n  version: "{VERSION}"\n'
    return text, prints


def locks_of(entries) -> list:
    return [e for e in entries if isinstance(e, data.Custom) and e.type == LOCK_TYPE and len(e.values) >= 2]


class MonthLockPolicy:
    """A PeriodPolicy: a date is closed when its month has a month-lock entry."""

    def __init__(self, entries) -> None:
        self.months = frozenset(str(e.values[0].value) for e in locks_of(entries))

    def is_closed(self, date: dt.date) -> bool:
        return month_of(date) in self.months


def month_lock(entries, options_map, config=None):
    opts = parse_options(config or book_options(entries))
    errors = []
    for lock in locks_of(entries):
        month, expected = str(lock.values[0].value), str(lock.values[1].value)
        if lock.meta.get("version") != VERSION:
            detail = f"The lock has the version {lock.meta.get('version')!r}. This plugin knows version {VERSION!r}."
        else:
            current = fingerprints(entries, month, opts)
            if yl.digest_of(fp for fp, _ in current) == expected:
                continue
            detail = yl.changes(lock, current)
        errors.append(LockError(
            lock.meta,
            f"Month {month} is locked, but its entries changed. "
            f"Do not change {month} without owner approval. Undo the change, or after owner approval write a new "
            f"lock: bookbot periods.lock --period {month} --relock --reason '...' --no-dry-run. {detail}",
            lock))
    return entries, errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False,
                                 description="Print the lock entry of a month. It writes only the fingerprint file.")
    ap.add_argument("ledger", help="the main file of the book")
    ap.add_argument("month", help="YYYY-MM")
    ap.add_argument("--options", default=None, help="the plugin options (default: those of the book)")
    ap.add_argument("--prints-dir", default=None,
                    help="write the fingerprint file <month>.txt in this folder (the folder `locks` next to the "
                         "file that holds the lock entry)")
    args = ap.parse_args(argv)
    try:
        last_day(args.month)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    entries, _errors, options_map = loader.load_file(args.ledger)
    config = args.options if args.options is not None else book_options(entries, options_map)
    text, prints = lock_entry(entries, args.month, parse_options(config))
    out = {"ok": True, "month": args.month, "count": len(prints), "options": config or "", "entry": text}
    if args.prints_dir:
        path = Path(args.prints_dir) / f"{args.month}.txt"
        write_generated(path, "\n".join(prints) + "\n")
        out["prints_file"] = str(path)
    else:
        out["prints"] = prints
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
