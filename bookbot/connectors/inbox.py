"""inbox.status: what the books have from each bank file, and what waits in inbox/. Read only.

  bookbot inbox.status                     (today)
  bookbot inbox.status --today 2026-12-17

For each step of sources.yaml that reads files (the csv, ofx and qif connectors) it says:
  - the last day of a line that the books have for the step: a transaction on an account that the step feeds (its
    `accounts`), on or before today;
  - the months that ended with no such line, as "No transactions found for October 2026: a quiet month, or a missing
    file." It never says that a file is missing: a quiet month looks the same. It looks at MONTHS months at most, and
    never before the first line on those accounts or the first day of the step (`since`);
  - the files of the step in inbox/ that have lines after that day (they wait for an import), and the files that
    bookbot cannot read or that have no line (a PDF, an Excel file, a CSV with a quote problem).
And the export files in inbox/ that no step reads: in the wrong place.

It has the privacy and the limits of connectors.peek, and uses its code: one folder scan of inbox/ (no hidden file,
no link out of the repo, at most MAX_FILES files and MAX_SCAN_BYTES read), its kind and days of each file. It shows
no payee, memo, amount, balance, account number or account name, no header name and no cell. It takes no path: it
looks in inbox/ only. A name of a file or a folder comes out only when peek.shown_name allows its form (export words,
single letters, dates, no long number), or when it is a folder that a step of sources.yaml names; else it shows as
"(name hidden N)", one number for each hidden name. Each reason is a fixed text of
bookbot, never text of a file. The step patterns (`files`) are matched to the paths of the scan in memory: it lists
no other folder. One load of each book. It writes nothing, starts no process and opens no socket.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import sys
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from bookbot.connectors.peek import (
    MAX_FILES,
    ROOT_HELP,
    PeekFile,
    _root,
    _safe,
    _target,
    scan_folder,
    shown_name,
)
from bookbot.ops import ALL_SURFACES, OpError, op

INBOX = "inbox"
MONTHS = 12  # The months that one step looks back on, at most.
MAX_STEPS = 50
FILE_CONNECTORS = {"csv": ("csv",), "ofx": ("ofx",), "qif": ("qif",)}  # Connector -> the kinds of peek it reads.
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")  # Not strftime: its names follow the locale.
QUIET = "No transactions found for {month}: a quiet month, or a missing file."
HIDDEN_NOTE = ("A name shows only when it is made of plain export words (statement, activity, transactions, export, "
               "card, a month, ...), single letters and dates: any other name, a bank's name too, shows as \"(name "
               "hidden N)\". Look in the folder.")
WHY_WAITS = "it has lines after the last day of the books for this step: it waits for an import"
WHY_FIRST = "it has lines, and the books have none for this step yet: it waits for an import"
WHY_PDF = "a PDF: bookbot does not read it. Download the statement from the bank as CSV (or OFX, QFX)"
WHY_UNKNOWN = "not a file that bookbot reads (an Excel file, or not text). Download a CSV from the bank"
WHY_KIND = "a file of a kind or a name that this step does not read (see `files` of the step)"
WHY_NO_LINE = "bookbot finds no line in it that it can read: connectors_peek on its folder says why"
WHY_QUOTE = ("a quote mark in it takes rows into one cell, so an import reads no line of it: connectors_peek on its "
             "folder gives the line")
WHY_NOT_READ = "not read (too big, or over the read limit of one look): connectors_peek on the file says why"
WHY_PLACE = ("no step reads this folder: move the file into the folder of its bank (inbox/<bank>/), or add the "
             "bank with /books-import")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TODAY_HELP = "the day to look from, YYYY-MM-DD (default: today). Only the months that ended before it count"


class InboxIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    today: str | None = Field(default=None, strict=True, description=TODAY_HELP)
    root: str | None = Field(default=None, strict=True, description=ROOT_HELP)


class FileRow(BaseModel):
    name: str  # The file name, or "(name hidden N)".
    folder: str  # Its folder from the repo root (inbox/card), each part screened as the name.
    kind: str  # csv, ofx, qif, pdf or unknown (connectors.peek).
    lines: int = 0
    first_day: str = ""
    last_day: str = ""
    why: str = ""  # A fixed text of bookbot.


class StepRow(BaseModel):
    step: str
    name: str = ""
    connector: str
    folders: list[str] = Field(default_factory=list)  # The inbox folders that its patterns name.
    last_day: str = ""  # The last day of a line of the books on its accounts (<= today). "": none.
    first_day: str = ""  # The first day of the months looked at. "": no month looked at.
    quiet_months: list[str] = Field(default_factory=list)  # YYYY-MM: ended months with no line, oldest first.
    waiting: list[FileRow] = Field(default_factory=list)
    unread: list[FileRow] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class InboxOut(BaseModel):
    ok: bool
    today: str
    summary: str
    steps: list[StepRow] = Field(default_factory=list)
    wrong_place: list[FileRow] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _today(text: str | None) -> dt.date:
    if text is None:
        return dt.date.today()
    try:
        if not DAY.fullmatch(text):
            raise ValueError(text)
        return dt.date.fromisoformat(text)
    except ValueError:
        raise OpError(f"inbox.status: --today {_safe(text, 40)!r} is not a day: give YYYY-MM-DD") from None


def _month(index: int) -> tuple[int, int]:
    return index // 12, index % 12 + 1


def _index(day: dt.date) -> int:
    return day.year * 12 + day.month - 1


def _month_name(index: int) -> str:
    year, month = _month(index)
    return f"{MONTH_NAMES[month - 1]} {year}"


def _norm(text: str) -> str:
    return os.path.normcase(text) if sys.platform == "win32" else text


def _matches(pattern: list[str], path: list[str]) -> bool:
    """True when a path of the scan matches a pattern of a step, part by part, as glob.glob (with no `**`) does."""
    return len(pattern) == len(path) and all(fnmatchcase(_norm(b), _norm(a))
                                             for a, b in zip(pattern, path, strict=True))


def _patterns(options: dict) -> tuple[list[list[str]], bool]:
    """(the patterns of a step under inbox/, split in parts; whether it has a pattern that is not under inbox/)."""
    raw = options.get("files")
    texts = [raw] if isinstance(raw, str) else [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else []
    inside, outside = [], False
    for text in texts:
        parts = [p for p in text.replace("\\", "/").split("/") if p not in ("", ".")]
        if len(parts) >= 2 and parts[0] == INBOX and ".." not in parts and not text.startswith(("/", "~")):
            inside.append(parts)
        else:
            outside = True
    return inside, outside


def _since(opts) -> dt.date | None:
    value = getattr(opts, "since", None)
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


class _Books:
    """The transactions of each book, loaded once: account -> the days of its lines."""

    def __init__(self, root: Path):
        from bookbot.config import load_books

        self.books = load_books(root)
        self.days: dict[str, dict[str, list[dt.date]]] = {}

    def of(self, book_id: str) -> dict[str, list[dt.date]]:
        if book_id not in self.days:
            from beancount.core import data

            from bookbot.checks import load_uncached

            entries, _errors, _options = load_uncached(str(self.books[book_id].main_path))
            days: dict[str, list[dt.date]] = {}
            for e in entries:
                if isinstance(e, data.Transaction):
                    for account in {p.account for p in e.postings}:
                        days.setdefault(account, []).append(e.date)
            self.days[book_id] = days
        return self.days[book_id]


def _accounts(root: Path, pipeline, step, books: _Books) -> tuple[str, set[str], dt.date | None] | None:
    """(the book, the accounts that the step feeds, its first day), or None when bookbot cannot tell."""
    from bookbot.connectors import check_options
    from bookbot.connectors.run import book_of

    try:
        opts = check_options(step.connector, step.options, root, step.id)
        book = book_of(root, pipeline, step, opts)
        books.of(book.id)
    except Exception:  # noqa: BLE001  (a step or a book that does not load: the step says so, the others go on)
        return None
    targets = {getattr(m, "account", "") for m in (getattr(opts, "accounts", {}) or {}).values()}
    return book.id, {t for t in targets if t}, _since(opts)


def _row(f: PeekFile, name: str, folder: str, why: str) -> FileRow:
    return FileRow(name=name, folder=folder, kind=f.kind, lines=f.rows, first_day=f.date_min, last_day=f.date_max,
                   why=why)


def _unread_why(f: PeekFile, kinds: tuple[str, ...]) -> str:
    if f.kind == "pdf":
        return WHY_PDF
    if f.kind == "unknown":
        return WHY_UNKNOWN
    if f.kind not in kinds:
        return WHY_KIND
    if any(n.startswith("CSV QUOTE") for n in f.notes):
        return WHY_QUOTE
    if not f.rows:
        return WHY_NOT_READ if any(n.startswith("Not read:") for n in f.notes) else WHY_NO_LINE
    return ""


def _months(days: list[dt.date], today: dt.date, since: dt.date | None) -> tuple[str, list[int]]:
    """(the first day looked at, the ended months with no line), for the days of the lines (all <= today)."""
    if not days:
        return "", []
    end = _index(today)  # This month has not ended: it is not looked at.
    start = max(_index(min(days)), end - MONTHS, _index(since) if since else 0, _index(dt.date.min))
    if start >= end:
        return "", []
    have = {_index(d) for d in days}
    year, month = _month(start)
    return dt.date(year, month, 1).isoformat(), [m for m in range(start, end) if m not in have]


def _step_row(step, pipeline, root: Path, books: _Books, today: dt.date, files: list[tuple[list[str], PeekFile]],
              names: dict[str, tuple[str, str]], used: set[str]) -> StepRow:
    patterns, outside = _patterns(step.options or {})
    kinds = FILE_CONNECTORS[step.connector]
    row = StepRow(step=_safe(step.id, 80), name=_safe(step.name or "", 80), connector=step.connector,
                  folders=sorted({_safe("/".join(p[:-1]), 200) for p in patterns}))
    if outside:
        row.notes.append("Some files of this step are not under inbox/: inbox.status does not look there.")
    found = _accounts(root, pipeline, step, books)
    days: list[dt.date] = []
    since = None
    if found is None:
        row.notes.append("bookbot cannot tell which account this step feeds (the step or its book does not load): "
                         "run check.all.")
    else:
        book_id, accounts, since = found
        by_account = books.of(book_id)
        days = [d for a in sorted(accounts) for d in by_account.get(a, ()) if d <= today]
    last = max(days, default=None)
    row.last_day = last.isoformat() if last else ""
    if found is not None and last is None:
        row.notes.append("The books have no line for this step yet.")
    row.first_day, quiet = _months(days, today, since)
    row.quiet_months = [f"{_month(m)[0]:04d}-{_month(m)[1]:02d}" for m in quiet]
    row.notes += [QUIET.format(month=_month_name(m)) for m in quiet]
    older = 0
    for parts, f in files:
        named = any(_matches(p, parts) for p in patterns)
        if not named and not any(_matches(p[:-1], parts[:-1]) for p in patterns):
            continue  # Not in a folder of this step.
        used.add(f.path)
        name, folder = names[f.path]
        why = _unread_why(f, kinds) or ("" if named else WHY_KIND)
        if why:
            row.unread.append(_row(f, name, folder, why))
        elif last is None:
            row.waiting.append(_row(f, name, folder, WHY_FIRST))
        elif f.date_max and f.date_max > last.isoformat():
            row.waiting.append(_row(f, name, folder, WHY_WAITS))
        else:
            older += 1
    if older:
        row.notes.append(f"{older} file(s) have no line after the last day of the books: an import would likely add "
                         "nothing (its dry run says for sure).")
    return row


def _known(steps) -> set[str]:
    """The folders that the steps of sources.yaml name in their patterns, with no wildcard (inbox/card): sources.yaml
    is code that the owner approved, so these show as they are."""
    out: set[str] = set()
    for step in steps:
        for parts in _patterns(step.options or {})[0]:
            for n in range(2, len(parts)):
                if not any(c in "*?[" for c in "".join(parts[:n])):
                    out.add(_norm("/".join(parts[:n])))
    return out


def _screened(files: list[PeekFile], known: set[str]) -> tuple[dict[str, tuple[str, str]], int]:
    """path -> (the name, the folder) as they may come out, and how many names are hidden. A part shows when
    peek.shown_name allows it, or when it is a folder of `known`. A hidden folder has one number for all its files."""
    out: dict[str, tuple[str, str]] = {}
    numbers: dict[str, int] = {}
    for f in files:
        parts = f.path.split("/")
        shown = [parts[0]]
        for n, part in enumerate(parts[1:], start=2):
            here = "/".join(parts[:n])
            last = n == len(parts)
            if not shown_name(part) and (last or _norm(here) not in known):
                part = f"(name hidden {numbers.setdefault(here, len(numbers) + 1)})"
            shown.append(part)
        out[f.path] = (shown[-1], "/".join(shown[:-1]))
    return out, len(numbers)


def _summary(steps: list[StepRow], wrong: list[FileRow]) -> str:
    waiting = sum(len(s.waiting) for s in steps)
    unread = sum(len(s.unread) for s in steps)
    quiet = sum(len(s.quiet_months) for s in steps)
    if not steps:
        text = "No step of sources.yaml reads bank files from inbox/ yet: add a bank with /books-import."
    else:
        text = (f"{len(steps)} bank file step(s): {waiting} file(s) wait for an import, {quiet} recent month(s) have "
                f"no transactions (a quiet month, or a missing file)")
        text += f", {unread} file(s) cannot be read" if unread else ""
        text += "."
    if wrong:
        text += f" {len(wrong)} file(s) in inbox/ are in a folder that no step reads."
    return text


@op("inbox.status", InboxIn, InboxOut, writes=False, surfaces=ALL_SURFACES)
def inbox_status(inp: InboxIn) -> InboxOut:
    """Say, for each bank file step, the last day that the books have, the recent months with no transactions, and
    the files in inbox/ that wait, that bookbot cannot read, or that are in the wrong folder.

    It reads inbox/ only, as connectors.peek does, and shows no payee, amount, balance or account number. A month
    with no transactions is "a quiet month, or a missing file": it never says that a file is missing. It writes
    nothing."""
    from bookbot.pipeline.sources import SOURCES_NAME, load_pipeline

    root, pipeline, warnings = _root(inp.root), None, []
    today = _today(inp.today)
    if (root / SOURCES_NAME).is_file():
        try:
            pipeline = load_pipeline(root / SOURCES_NAME)
        except (ValueError, OSError):
            warnings.append(f"{SOURCES_NAME} does not load: run check.all to see why.")
    return look(root, pipeline, today, warnings)


def look(root: Path, pipeline, today: dt.date, more: Sequence[str] = ()) -> InboxOut:
    """inbox.status for a pipeline that is loaded already (the household server loads its own, with the connectors of
    bookbot only). more: warnings to add."""
    warnings: list[str] = []
    files: list[PeekFile] = []
    try:
        real, st = _target(root, [INBOX])
    except OpError:
        warnings.append("There is no inbox/ folder in the books (or it is a link out of them): make it, and put "
                        "the files of each bank in inbox/<bank>/.")
    else:
        if real.is_dir():
            files, warnings = scan_folder(root, real, INBOX)
        else:
            warnings.append("inbox is not a folder.")
    warnings = [*warnings, *more]
    chosen = [s for s in pipeline.steps if s.connector in FILE_CONNECTORS and "files" in (s.options or {})] if (
        pipeline is not None) else []
    names, hidden = _screened(files, _known(chosen))
    if hidden:
        warnings.append(HIDDEN_NOTE)
    steps: list[StepRow] = []
    used: set[str] = set()
    split = [(f.path.split("/"), f) for f in files]
    if pipeline is not None:
        books = _Books(root)
        if len(chosen) > MAX_STEPS:
            warnings.append(f"Only the first {MAX_STEPS} of {len(chosen)} bank file steps are shown.")
        steps = [_step_row(s, pipeline, root, books, today, split, names, used) for s in chosen[:MAX_STEPS]]
    wrong = [_row(f, *names[f.path], WHY_PLACE) for f in files if f.path not in used]
    if len(files) >= MAX_FILES:
        warnings.append(f"inbox.status looks at {MAX_FILES} files at most: move the files that are imported out of "
                        "inbox/ to see the rest.")
    return InboxOut(ok=True, today=today.isoformat(), summary=_summary(steps, wrong), steps=steps,
                    wrong_place=wrong, warnings=[_safe(w) for w in warnings])
