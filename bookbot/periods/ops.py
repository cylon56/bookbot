"""Lock a closed period, relock it after an owner-approved change, and list the locks.

  bookbot periods.list                                          each lock of each book, and whether it holds
  bookbot periods.lock --period 2025                            show the lock of 2025 (a dry run: it writes nothing)
  bookbot periods.lock --period 2025 --reason "Return filed" --no-dry-run
  bookbot periods.lock --period 2026-01 --no-dry-run            close and lock a month
  bookbot periods.lock --period 2025 --relock --reason "Owner approved: a fixed refund" --no-dry-run

A year lock is the entry that the plugin bookbot.periods.year_lock checks (version 2), and its fingerprint file
locks/<year>.txt next to the locks file of the book (books.yaml `locks`). A month lock is the entry that the plugin
bookbot.periods.month_lock checks, and locks/<YYYY-MM>.txt, and a `custom "period-close"` entry for the month (the
month snapshot and the write guard read it). The digests are those of the plugins: this module adds no format.

periods.lock is for the command line only. It is never an MCP tool and never a button: only the owner locks or
relocks a period. It refuses when the book has load errors, when the period has not ended, when a line of the period
waits for a decision (flag "!"), when the period is locked already (a relock needs --relock and --reason), and when a
relock would change nothing. It writes under the ledger lock, then loads the book again. When that load has an
error, every file goes back to its old text. A relock keeps the old digest and the reason in a comment line.

One approved change can break two locks: a month and its year are both locks of the same entries. Each is relocked by
its own command, so a relock tolerates the broken lock of a period that overlaps its own (overlapping), and `next` names
the command for the one that is still broken. Any other load error stops it, and a first lock tolerates nothing.

After a lock, write the snapshot (bookbot snapshot.write --no-dry-run), then commit.
"""

import datetime as dt
import re
from contextlib import nullcontext
from pathlib import Path
from typing import Literal

from beancount import loader
from beancount.core import data
from pydantic import BaseModel, Field

from bookbot.bean import is_waiting, quote
from bookbot.config import Book, BookSet, load_books
from bookbot.dates import date_of
from bookbot.generated import write_generated
from bookbot.ops import OpError, op
from bookbot.periods import month_close, month_lock
from bookbot.periods import year_lock as yl
from bookbot.write.guard import WriteRejected, guarded_write, parse_proposed
from bookbot.write.lock import ledger_lock

YEAR = re.compile(r"^\d{4}$")
CONFIRM = "LOCK"
ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"
HEADER = ("; Locked periods. Written by `bookbot periods.lock`. Do not edit by hand.\n"
          "; bean-check fails when an entry of a locked period changes. The fingerprints of each lock are in\n"
          "; locks/<period>.txt next to this file: short hashes only, no amounts and no names.\n")
LOCK_TYPES = ("year-lock", "month-lock", month_close.CLOSE_TYPE)
NEXT = "Write the snapshot (bookbot snapshot.write --no-dry-run), run bookbot check.all, then commit."
NEXT_FIRST = ("Write the first snapshot (bookbot snapshot.write --first --no-dry-run: the repo has no snapshot file "
              "yet), run bookbot check.all, then commit.")


def book_of(books: BookSet, book_id: str | None) -> Book:
    """The book with this id, or the only book of the repo."""
    if book_id:
        try:
            return books[book_id]
        except KeyError as e:
            raise OpError(str(e.args[0])) from None
    all_books = list(books)
    if len(all_books) != 1:
        raise OpError(f"the repo has {len(all_books)} books. Give --book ({', '.join(b.id for b in all_books)})")
    return all_books[0]


def _plugin_config(options, suffix: str) -> tuple[bool, str | None]:
    """(the book loads the plugin, its option text)."""
    for name, config in options.get("plugin", []):
        if name.endswith(suffix):
            return True, config
    return False, None


def _year_locks(entries) -> list:
    return [e for e in entries if isinstance(e, data.Custom) and e.type == "year-lock" and len(e.values) >= 2]


def _holds_year(entries, lock, scope, customs) -> tuple[bool, int]:
    """(the year lock holds, the entries it covers now)."""
    expected = str(lock.values[1].value)
    if lock.meta.get("version") == "2":
        prints = [fp for fp, _ in yl.fingerprints(entries, int(lock.values[0].value), scope, customs)]
        return yl.digest_of(prints) == expected, len(prints)
    actual, count = yl.digest(entries, lock.date)
    return actual == expected, count


def _holds_month(entries, lock, opts) -> tuple[bool, int]:
    prints = [fp for fp, _ in month_lock.fingerprints(entries, str(lock.values[0].value), opts)]
    holds = lock.meta.get("version") == month_lock.VERSION and yl.digest_of(prints) == str(lock.values[1].value)
    return holds, len(prints)


def file_lines(text: str) -> list[str]:
    """The lines of a ledger text with their line ends, split at a line feed only: the lines that Beancount counts. Do
    not use str.splitlines for this: it also splits at U+2028, U+0085, a form feed and others, which can be in a payee,
    and then each line number below is wrong."""
    lines = [line + "\n" for line in text.split("\n")]
    lines[-1] = lines[-1][:-1]
    return lines if lines[-1] else lines[:-1]


def _remove_block(text: str, lineno: int) -> tuple[str, int]:
    """The text without the entry that starts on line lineno (1-based) and its indented lines, and the index of the
    first removed line."""
    lines = file_lines(text)
    start = end = lineno - 1
    end += 1
    while end < len(lines) and lines[end].startswith((" ", "\t")) and lines[end].strip():
        end += 1
    return "".join(lines[:start] + lines[end:]), start


def _insert(text: str, at: int, block: str) -> str:
    lines = file_lines(text)
    return "".join(lines[:at]) + block + "".join(lines[at:])


def _meta_lines(on: dt.date, reason: str, count: int, at: str = "") -> str:
    """The metadata of a lock entry. at: when it was made, in UTC (locked_at): the real time, apart from the day
    that --on may give."""
    return (f'  locked_on: "{on.isoformat()}"\n' + (f'  locked_at: "{at}"\n' if at else "")
            + (f"  reason: {quote(reason, oneline=True)}\n" if reason else "") + f'  entries: "{count}"\n')


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _same_file(a, b: Path) -> bool:
    try:
        return Path(a).resolve() == b.resolve()
    except (OSError, TypeError):
        return False


# The locks that cover the same days


def _year_cover(lock) -> tuple[dt.date, dt.date]:
    """The days of a year lock: its year (version 2), or every day up to its date (version 1)."""
    if lock.meta.get("version") == "2":
        year = int(str(lock.values[0].value))
        return dt.date(year, 1, 1), dt.date(year, 12, 31)
    return dt.date.min, lock.date


def overlapping(entries, kind: str, period: str, cover: tuple[dt.date, dt.date]) -> list[tuple[str, str, object]]:
    """(kind, period, lock) of each other lock that covers a day of `cover`: the year of a month, the months of a year,
    and a version-1 year lock, which covers every entry up to its date."""
    out: list[tuple[str, str, object]] = []
    for lock in _year_locks(entries):
        other = str(lock.values[0].value)
        if YEAR.match(other) and (kind, period) != ("year", other):
            first, last = _year_cover(lock)
            if first <= cover[1] and cover[0] <= last:
                out.append(("year", other, lock))
    for lock in month_lock.locks_of(entries):
        other = str(lock.values[0].value)
        if month_lock.MONTH.match(other) and (kind, period) != ("month", other):
            last = month_lock.last_day(other)
            if last.replace(day=1) <= cover[1] and cover[0] <= last:
                out.append(("month", other, lock))
    return out


def _lock_error(kind: str, period: str) -> str:
    """The start of the message of the plugins for a lock that does not hold."""
    return f"{'Year' if kind == 'year' else 'Month'} {period} is locked, but its entries changed."


# Lock and relock


class LockIn(BaseModel):
    period: str = Field(description="the year (YYYY) or the month (YYYY-MM) to lock")
    book: str | None = Field(None, description="the book id (default: the only book of the repo)")
    reason: str = Field("", description="why the period is locked; kept on the lock. A relock needs it")
    relock: bool = Field(False, description="replace the lock of a locked period (only after the owner approved the "
                                            "change)")
    on: str | None = Field(None, description="the date of the lock, YYYY-MM-DD (default: today)")
    dry_run: bool = Field(True, description="show the lock entry and write nothing")
    root: str | None = Field(None, description=ROOT_HELP)


class LockOut(BaseModel):
    ok: bool
    dry_run: bool
    written: bool
    book: str
    kind: Literal["year", "month"]
    period: str
    entries: int  # The entries that the lock covers.
    digest: str
    old_digest: str = ""  # A relock: the digest that it replaces.
    text: str  # The text that goes into the locks file.
    locks_file: str
    prints_file: str
    warnings: list[str] = Field(default_factory=list)
    next: str = ""


@op("periods.lock", LockIn, LockOut, writes=True, confirm=CONFIRM, cli_only=True)
def periods_lock(inp: LockIn) -> LockOut:
    """Lock a closed year or month of a book, or relock it after an owner-approved change. The command line only."""
    books = load_books(inp.root)
    book = book_of(books, inp.book)
    with nullcontext() if inp.dry_run else ledger_lock(books.root, purpose=f"periods.lock {inp.period}"):
        return _lock(books, book, inp)


def _lock(books: BookSet, book: Book, inp: LockIn) -> LockOut:
    period, reason = inp.period.strip(), " ".join(inp.reason.split())
    kind: Literal["year", "month"]
    if YEAR.match(period):
        kind, first, last = "year", dt.date(int(period), 1, 1), dt.date(int(period), 12, 31)
    else:
        try:
            last = month_lock.last_day(period)
        except ValueError:
            raise OpError(f"the period is a year (YYYY) or a month (YYYY-MM), not {inp.period!r}") from None
        kind, first = "month", last.replace(day=1)
    today = dt.date.today()
    on = date_of(inp.on, "lock date (--on)") if inp.on else today
    if on > today:
        raise OpError(f"the lock date {on} is in the future (today is {today}): a lock records the day it was made. "
                      "Leave out --on, or give today or a past day")
    locks = book.locks_path
    if locks is None:
        raise OpError(f"the book {book.id} has no locks file: give `locks:` in books.yaml (for example "
                      f"{book.ledger_dir}/locks.beancount), and include that file in {book.main}")
    if inp.relock and not reason:
        raise OpError("a relock needs --reason: why the owner approved the change of the locked period")
    if on <= last or today <= last:
        raise OpError(f"{period} has not ended: the lock date is {on}, today is {today}, and its last day is {last}. "
                      "Lock a period after its last day")

    entries, errors, options = loader.load_file(str(book.main_path))
    if kind == "year":
        old = [e for e in _year_locks(entries) if str(e.values[0].value) == period]
    else:
        old = [e for e in month_lock.locks_of(entries) if str(e.values[0].value) == period]
    if old and not inp.relock:
        raise OpError(f"{period} is locked already. To change a locked period, the owner approves the change; then "
                      f"run: bookbot periods.lock --book {book.id} --period {period} --relock --reason '...' "
                      "--no-dry-run")
    if inp.relock and not old:
        raise OpError(f"{period} is not locked. Lock it without --relock")
    if len(old) > 1:
        raise OpError(f"{period} has {len(old)} lock entries. Keep one, by hand, then relock")
    others: list[tuple[str, str, object]] = []
    if inp.relock:  # The broken lock of this period is why the owner relocks: it is not a load error here. The same
        # change breaks the locks that cover the same days (a month and its year): each has its own relock.
        cover = _year_cover(old[0]) if kind == "year" else (first, last)
        others = overlapping(entries, kind, period, (min(cover[0], first), max(cover[1], last)))
        known = tuple(_lock_error(k, p) for k, p in [(kind, period), *((k, p) for k, p, _ in others)])
        errors = [e for e in errors if not str(e.message).startswith(known)]
    if errors:
        raise OpError(f"the book {book.id} has {len(errors)} load errors. Fix them first. "
                      f"The first: {' '.join(str(errors[0].message).split())}")
    if kind == "year":
        loaded, config = _plugin_config(options, "year_lock")
        scope, customs = yl.parse_options(config)
        wait_scope = scope
        month_opts = month_lock.NO_OPTIONS
    else:
        loaded, _ = _plugin_config(options, "month_lock")
        month_opts = month_lock.parse_options(month_lock.book_options(entries, options))
        scope, customs = None, frozenset()
        wait_scope = None
    waiting = [e for e in entries if isinstance(e, data.Transaction) and first <= e.date <= last and is_waiting(e)
               and (wait_scope is None or any(wait_scope.search(a) for a in yl._accounts(e)))]
    if waiting:
        one = len(waiting) == 1
        lines = "line that still waits" if one else "lines that still wait"
        raise OpError(f"{period} has {len(waiting)} {lines} for a "
                      "decision (flag \"!\" or an Uncategorized account). Decide them first (bookbot review.list, "
                      "then review.decide), then lock")

    warnings = []
    if kind == "year":
        prints = sorted(fp for fp, _ in yl.fingerprints(entries, int(period), scope, customs))
        digest = yl.digest_of(prints)
        same = bool(old) and old[0].meta.get("version") == "2" and str(old[0].values[1].value) == digest
        text = (f'{last.isoformat()} custom "year-lock" "{period}" "{digest}"\n  version: "2"\n'
                + _meta_lines(on, reason, len(prints), utc_now()))
        plugin = "bookbot.periods.year_lock"
    else:
        opts = month_opts
        entry, prints = month_lock.lock_entry(entries, period, opts)
        digest = yl.digest_of(prints)
        same = bool(old) and old[0].meta.get("version") == month_lock.VERSION and str(old[0].values[1].value) == digest
        text = entry + _meta_lines(on, reason, len(prints), utc_now())
        if period not in month_close.closed_months(entries):
            text = f'{on.isoformat()} custom "{month_close.CLOSE_TYPE}" "{period}"\n' + text
        plugin = "bookbot.periods.month_lock"
    broken = []  # The overlapping locks that the same change broke, and that this relock does not repair.
    if others:
        ys, yc = yl.parse_options(_plugin_config(options, "year_lock")[1])
        mo = month_lock.parse_options(month_lock.book_options(entries, options))
        broken = [p for k, p, lock in others if not (
            _holds_year(entries, lock, ys, yc) if k == "year" else _holds_month(entries, lock, mo))[0]]
    if broken:
        one = len(broken) == 1
        warnings.append(f"the lock{'' if one else 's'} of {', '.join(broken)} cover{'s' if one else ''} the same days "
                        f"and {'is' if one else 'are'} still broken: bookbot check.all fails until "
                        f"{'it is' if one else 'they are'} relocked too (see `next`)")
    if not loaded:
        warnings.append(f"{book.main} does not load the plugin {plugin}, so bean-check does not check this lock "
                        f"(bookbot check.all does). Add: plugin \"{plugin}\"")
    if same:
        raise OpError(f"the lock of {period} holds: its entries did not change, so a relock has nothing to do")
    if old and not _same_file(old[0].meta.get("filename"), locks):
        raise OpError(f"the lock of {period} is in {old[0].meta.get('filename')}, not in the locks file {book.locks}. "
                      "Move it there by hand first")
    try:
        parse_proposed(text, allowed_custom=LOCK_TYPES)
    except WriteRejected as e:  # The guard of every write: the text is one lock, and nothing else.
        raise OpError(f"the lock text does not pass the write guard: {e}") from None

    prints_path = locks.parent / "locks" / f"{period}.txt"
    out = LockOut(ok=True, dry_run=inp.dry_run, written=False, book=book.id, kind=kind, period=period,
                  entries=len(prints), digest=digest, old_digest=str(old[0].values[1].value) if old else "",
                  text=text, locks_file=_rel(books, locks), prints_file=_rel(books, prints_path), warnings=warnings,
                  next=" ".join([*(f"Relock {p} too: bookbot periods.lock --book {book.id} --period {p} --relock "
                                   f"--reason '...' --no-dry-run" + "." for p in broken),
                                 NEXT if (books.root / books.names.snapshot_file).is_file() else NEXT_FIRST]))
    if inp.dry_run:
        return out

    current = HEADER
    if locks.exists():
        with open(locks, encoding="utf-8", newline="") as f:  # Its line ends as they are.
            current = f.read()
    eol = "\r\n" if "\r\n" in current else "\n"
    text = text.replace("\n", eol)
    if old:
        note = f"; {on.isoformat()}: relocked {period}. Old digest {out.old_digest}. Reason: {reason}{eol}"
        current, at = _remove_block(current, int(old[0].meta["lineno"]))
        new_text = _insert(current, at, note + text)
    else:
        new_text = current.rstrip("\r\n") + eol + eol + text
    header = f"; Fingerprints of the locked entries of {period}. Written by `bookbot periods.lock`. Do not edit.\n"

    def write() -> None:
        write_generated(prints_path, header + "".join(f"{p}\n" for p in prints))
        write_generated(locks, new_text)

    def check() -> str:
        after, errs, _ = loader.load_file(str(book.main_path))
        # The locks in `broken` still wait for their own relock. This one must hold now (below).
        waits = tuple(_lock_error("year" if YEAR.match(p) else "month", p) for p in broken)
        errs = [e for e in errs if not str(e.message).startswith(waits)]
        if errs:
            return f"the book does not load after the lock: {' '.join(str(errs[0].message).split())}"
        if kind == "year":
            now = [e for e in _year_locks(after) if str(e.values[0].value) == period]
            ok = len(now) == 1 and _holds_year(after, now[0], scope, customs)[0]
        else:
            now = [e for e in month_lock.locks_of(after) if str(e.values[0].value) == period]
            ok = len(now) == 1 and _holds_month(after, now[0], opts)[0]
        return "" if ok else f"the new lock of {period} does not hold after the write (is the locks file included?)"

    try:
        guarded_write([locks, prints_path], write, check)
    except WriteRejected as e:
        raise OpError(f"nothing written: {e}") from None
    return out.model_copy(update={"written": True})


def _rel(books: BookSet, path: Path) -> str:
    try:
        return str(path.relative_to(books.root))
    except ValueError:
        return str(path)


# List


class ListIn(BaseModel):
    book: str | None = Field(None, description="the book id (default: every book)")
    root: str | None = Field(None, description=ROOT_HELP)


class LockRow(BaseModel):
    book: str
    kind: Literal["year", "month"]
    period: str
    version: str
    holds: bool
    entries: int  # The entries that the lock covers now.
    locked_on: str = ""
    reason: str = ""
    where: str = ""  # file:line of the lock entry, from the repo root.


class ListOut(BaseModel):
    ok: bool  # True when every lock holds.
    locks: list[LockRow]


@op("periods.list", ListIn, ListOut, ui="Locks")
def periods_list(inp: ListIn) -> ListOut:
    """List the year and month locks of each book, with the date, the reason, and whether each lock holds."""
    books = load_books(inp.root)
    chosen = [book_of(books, inp.book)] if inp.book else list(books)
    rows = []
    for book in chosen:
        entries, _errors, options = loader.load_file(str(book.main_path))
        scope, customs = yl.parse_options(_plugin_config(options, "year_lock")[1])
        opts = month_lock.parse_options(month_lock.book_options(entries, options))
        for lock in _year_locks(entries):
            holds, count = _holds_year(entries, lock, scope, customs)
            rows.append(_row(books, book, "year", lock, holds, count, lock.meta.get("version", "1")))
        for lock in month_lock.locks_of(entries):
            holds, count = _holds_month(entries, lock, opts)
            rows.append(_row(books, book, "month", lock, holds, count, str(lock.meta.get("version", ""))))
    rows.sort(key=lambda r: (r.book, r.period))
    return ListOut(ok=all(r.holds for r in rows), locks=rows)


def _row(books: BookSet, book: Book, kind, lock, holds: bool, count: int, version) -> LockRow:
    meta = lock.meta or {}
    where = f"{_rel(books, Path(meta['filename']))}:{meta.get('lineno', '?')}" if meta.get("filename") else ""
    return LockRow(book=book.id, kind=kind, period=str(lock.values[0].value), version=str(version), holds=holds,
                   entries=count, locked_on=str(meta.get("locked_on", "")), reason=str(meta.get("reason", "")),
                   where=where)
