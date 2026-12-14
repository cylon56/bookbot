"""Lock closed years. bean-check fails if a locked year changes.

The books load this module as `plugin "bookbot.periods.year_lock"`.

A lock is a custom entry in the book's locks file (for example books/biz/locks.beancount):

  2025-12-31 custom "year-lock" "2025" "<sha256>"
    version: "2"

Version 2: the digest covers the entries dated in that year only, so a change to one year breaks
one lock. It covers transactions, balances, pads, opens and closes: date, flag, payee, narration, tags, links, and
each posting (account, units, cost, price). Metadata is not in the digest, so a fix to descriptive metadata (for
example a payer name) does not break the lock. Each lock has a fingerprint file next to the locks file
(locks/<year>.txt): one short hash for each entry, and no amounts or names. When a lock fails, the error names the
entries that changed (file and line).

Version 1 (no version): the digest covers transactions and balances on or before the lock date, in all years.

Options (plugin "bookbot.periods.year_lock" "<options>"), separated by ";":
  scope=<regex>    Lock only the entries with an account that matches (for example only the accounts of a tax return).
  custom=<a>,<b>   Also lock the custom entries of these types (for example tax-return).

To change a locked year, the owner must approve it. Then write a new lock entry and a new fingerprint file with
the lock command of the repo. A repo can name that command in books.yaml (`names`, `year_relock_command`, with
`{year}` for the year). The error message of a broken lock then shows it.
"""

import collections
import datetime as dt
import hashlib
import re
from pathlib import Path
from typing import cast

from beancount.core import data
from beancount.core.amount import Amount

__plugins__ = ["year_lock"]

LockError = collections.namedtuple("LockError", "source message entry")
SHOW = 8  # Changed entries to name in an error.


def parse_options(config: str | None) -> tuple[re.Pattern | None, frozenset[str]]:
    scope: re.Pattern | None = None
    customs: frozenset[str] = frozenset()
    for part in (config or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == "scope" and value:
            scope = re.compile(value)
        elif key == "custom" and value:
            customs = frozenset(x.strip() for x in value.split(",") if x.strip())
    return scope, customs


def _posting(p: data.Posting) -> str:
    cost = ""
    if p.cost is not None:
        held = cast(data.Cost, p.cost)  # Loaded entries are booked: a Cost, not a CostSpec.
        cost = f"{{{held.number} {held.currency} {held.date}}}"
    price = f"@{p.price.number} {p.price.currency}" if p.price is not None else ""
    units = cast(Amount, p.units)  # Loaded entries are booked: each posting has its units.
    return f"{p.account}|{units.number}|{units.currency}|{cost}|{price}"


def _line_v1(e) -> str | None:
    if isinstance(e, data.Transaction):
        postings = sorted(_posting(p) for p in e.postings)
        return "|".join([e.date.isoformat(), "T", e.flag or "", e.payee or "", e.narration or "",
                         ",".join(sorted(e.tags or [])), ",".join(sorted(e.links or []))] + postings)
    if isinstance(e, data.Balance):
        return f"{e.date}|B|{e.account}|{e.amount.number}|{e.amount.currency}"
    return None


def _line(e, customs: frozenset[str] = frozenset()) -> str | None:
    """The locked text of an entry (version 2), or None when the entry type is not locked."""
    line = _line_v1(e)
    if line is not None:
        return line
    if isinstance(e, data.Pad):
        return f"{e.date}|P|{e.account}|{e.source_account}"
    if isinstance(e, data.Open):
        return f"{e.date}|O|{e.account}|{','.join(e.currencies or [])}|{e.booking or ''}"
    if isinstance(e, data.Close):
        return f"{e.date}|C|{e.account}"
    if isinstance(e, data.Custom) and e.type in customs:
        return f"{e.date}|X|{e.type}|" + "|".join(str(v.value) for v in e.values)
    return None


def _accounts(e) -> list[str]:
    if isinstance(e, data.Transaction):
        return [p.account for p in e.postings]
    if isinstance(e, data.Pad):
        return [e.account, e.source_account]
    account = getattr(e, "account", None)
    return [account] if account else []


def fingerprints(entries, year: int, scope=None, customs: frozenset[str] = frozenset()) -> list[tuple[str, object]]:
    """(fingerprint, entry) for each locked entry dated in the year."""
    out = []
    for e in entries:
        if e.date.year != year:
            continue
        if isinstance(e, data.Custom) and e.type == "year-lock":
            continue
        line = _line(e, customs)
        if line is None:
            continue
        if scope is not None and not isinstance(e, data.Custom) and not any(scope.search(a) for a in _accounts(e)):
            continue
        out.append((hashlib.sha256(line.encode()).hexdigest()[:16], e))
    return out


def digest_of(prints) -> str:
    """SHA-256 of the sorted fingerprints (so the file order does not matter)."""
    return hashlib.sha256("\n".join(sorted(prints)).encode()).hexdigest()


def digest(entries, last_day: dt.date) -> tuple[str, int]:
    """Version 1: SHA-256 of the transactions and balances on or before last_day, and their count."""
    lines = sorted(x for e in entries if e.date <= last_day and (x := _line_v1(e)) is not None)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest(), len(lines)


def prints_file(lock) -> Path:
    """The fingerprint file of a lock: locks/<year>.txt next to the file that holds the lock."""
    return Path(lock.meta["filename"]).parent / "locks" / f"{lock.values[0].value}.txt"


def read_prints(path: Path) -> list[str]:
    return [x.strip() for x in path.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith(";")]


def _where(e) -> str:
    where = f"{Path(e.meta.get('filename', '?')).name}:{e.meta.get('lineno', '?')}"
    what = getattr(e, "payee", None) or getattr(e, "narration", None) or getattr(e, "account", "") or ""
    return f"{where} {e.date} {what}".strip()


def changes(lock, current: list[tuple[str, object]]) -> str:
    """The entries that differ from the fingerprint file, as text for the error."""
    path = prints_file(lock)
    if not path.exists():
        return f"The fingerprint file {path.name} is missing."
    locked = read_prints(path)
    if digest_of(locked) != str(lock.values[1].value):
        return f"The fingerprint file {path.name} does not agree with the lock."
    left = collections.Counter(locked)
    new = []
    for fp, e in current:
        if left[fp]:
            left[fp] -= 1
        else:
            new.append(e)
    removed = sum(left.values())
    text = f"{len(new)} new or changed, {removed} removed or changed."
    if new:
        text += " New or changed: " + "; ".join(_where(e) for e in new[:SHOW]) + ("; ..." if len(new) > SHOW else "")
    return text


def relock_hint(lock, year: str) -> str:
    """What to do after owner approval: the command of the repo (books.yaml `names`), or a general text."""
    command = ""
    try:
        from bookbot.config import find_root, names_of
        command = names_of(find_root(Path(lock.meta["filename"]).parent)).year_relock_command
    except Exception:  # No books.yaml, or one that does not load: the general text.
        pass
    return f"run: {command.replace('{year}', year)}" if command else "write a new lock for the year"


class YearLockPolicy:
    """A PeriodPolicy: a date is closed when its year has a year-lock entry."""

    def __init__(self, entries) -> None:
        self.years = frozenset(int(e.values[0].value) for e in entries
                               if isinstance(e, data.Custom) and e.type == "year-lock")

    def is_closed(self, date: dt.date) -> bool:
        return date.year in self.years


def year_lock(entries, options_map, config=None):
    scope, customs = parse_options(config)
    errors = []
    for lock in (e for e in entries if isinstance(e, data.Custom) and e.type == "year-lock"):
        year, expected = str(lock.values[0].value), str(lock.values[1].value)
        if lock.meta.get("version") == "2":
            current = fingerprints(entries, int(year), scope, customs)
            if digest_of(fp for fp, _ in current) == expected:
                continue
            detail = changes(lock, current)
        else:
            actual, count = digest(entries, lock.date)
            if actual == expected:
                continue
            detail = f"{count} entries on or before {lock.date}."
        errors.append(LockError(
            lock.meta,
            f"Year {year} is locked, but its entries changed. "
            f"Do not change {year} without owner approval. Undo the change, or after owner approval "
            f"{relock_hint(lock, year)}. {detail}",
            lock))
    return entries, errors
