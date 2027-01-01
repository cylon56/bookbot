"""The parts that the ledger edits share (bookbot.edit.ops, bookbot.edit.history).

- A tx_id: 16 hex characters of a sha256 over the file, the line, the date, the flag, the payee, the narration and
  the postings of a transaction. Any change of the entry, or of the lines above it, gives a new id: an edit that
  names an old id finds nothing and writes nothing (it fails closed).
- An import-id: the metadata key that an import gave the entry. It stays the same for the life of the entry, so it
  still names the entry after an edit of it or above it (locate). `was` (the date and the amount that the caller saw)
  guards it.
- The locked periods of a book: the years up to its last year lock, the months with a month lock or a period-close
  entry. An edit never touches them.
- Text edits of one entry: its block of lines (the first line and the indented lines below it) changes, and nothing
  else of the file. A line ends at a line feed only, as Beancount counts lines (file_lines). Each edited block is
  parsed again and compared with what the edit meant to do.
- A checked write (Plan, apply_plan): a dry run checks the book on a temporary copy with the change; a real write
  holds the ledger lock, writes, runs check.all (no pickle cache) and puts every file back when a check fails. With
  commit it commits only the files that it wrote, and refuses when one of them had changes that were not committed. A
  commit that fails, and a stop of the process before it (Ctrl-C, SIGTERM), put every file back too. The commit holds
  the very bytes that were checked, right after the last commit that the write started from, on the same branch, or it
  is never on a branch (gitfiles.OwnCommit). When another program commits in that time, the write is taken back and the
  commit of the other one stays. A text that somebody else saves in that time is never committed, and never lost: each
  file is replaced only while it has the bytes that bookbot knows (gitfiles.install).
- The books of the commit pass the checks too, not only the ones in the folder (commit_checks): the built-in checks run
  on a folder with exactly the files that the commit gives. So a file that is not committed (an accounts file with a new
  account, whatever its name is), a filter of git, or a file that a commit hook adds, never makes a commit that does not
  load. The command checks of books.yaml run one time for each write with a commit, on the files of the commit, with a
  git repo of their own: they never see a file that is not in the commit, and what they stage or write in .git does not
  come into the repo. (With no commit they run in the folder.) A dry run starts none of them.
"""

from __future__ import annotations

import datetime as dt
import decimal
import fnmatch
import hashlib
import json
import os
import re
import signal
import subprocess
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import cast

import yaml
from beancount.core import data
from beancount.parser import parser, printer
from pydantic import BaseModel, ConfigDict, Field

from bookbot import bean, checks, dates, platform
from bookbot.config import Book, BookSet, Check, load_books
from bookbot.ops import OpError
from bookbot.periods import month_close, month_lock
from bookbot.periods.closed import last_closed_year
from bookbot.periods.ops import book_of, file_lines
from bookbot.pipeline import gitfiles
from bookbot.rules import exact_key
from bookbot.security import redact
from bookbot.write.guard import FORBIDDEN_LINE, guarded_write
from bookbot.write.lock import LedgerBusy, ledger_lock

ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"
BOOK_HELP = "the book id (default: the only book of the repo)"
COMMIT_HELP = "after the checks pass, commit the changed file(s), and only them"
DRY_HELP = "show what would change and write nothing"

ACCOUNT = bean.ACCOUNT  # The one account rule (fullmatch): a part may start with a digit (Assets:US:401k).
CURRENCY = re.compile(r"^[A-Z][A-Z0-9'._-]{0,22}$")
NUMBER = re.compile(r"^-?[0-9]{1,18}(\.[0-9]{1,28})?$")  # ASCII digits only.
DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
TX_ID = re.compile(r"^[0-9a-f]{16}$")
IMPORT_ID = "import-id"
BANK_PAYEE = "bank-payee"  # The text of the bank, kept when a person renames an imported line. No identity reads it.
CASH_KEY = "cash-key"  # The name that the caller gave a cash entry: a second request with it adds nothing.
CASH_SETTLED = "cash-settled"  # A person said that this line is a cash withdrawal, and what became of the cash.
SETTLED = ("wallet", "spent", "untracked")  # The values of CASH_SETTLED.
EDITED_FROM = "edited-from"  # The tx_ids that an entry had before edits of plan.apply: a second request finds it.
EDITED_FROM_VALUE = re.compile(r"[0-9a-f]{16}(?: [0-9a-f]{16})*")  # With fullmatch.
# The metadata that says what a line is and where it came from. A decision is never written in its place.
SOURCE_META = frozenset({IMPORT_ID, BANK_PAYEE, CASH_KEY, CASH_SETTLED, EDITED_FROM, "raw-description", "transacted",
                         "category", "rule", "filename", "lineno"})
UNCATEGORIZED = bean.UNCATEGORIZED  # Expenses:Uncategorized, Income:Uncategorized, ...:Uncategorized.
CATEGORY = ("Expenses:", "Income:")
FUNDING = ("Assets:", "Liabilities:")
TRANSFERS = "Assets:Transfers:"  # A transfer account (a card payment meets here): a review or mapping target too.
CASH = "Assets:Cash"  # Cash in a wallet (an ATM withdrawal): a review or mapping target too.
TEXT_MAX = 200  # The longest payee, narration or note.
INCLUDE = re.compile(r'^include\s+"([^"]+)"', re.M)

# The parts of an entry block.
HEAD = re.compile(r"^(\d{4}-\d{2}-\d{2})([ \t]+)(\*|!|txn)(?=[ \t]|$)(.*)$")
LEADING_STRING = re.compile(r'[ \t]*"((?:[^"\\\n]|\\.)*)"')
POSTING = re.compile(r"^([ \t]+)(?:([*!])[ \t]+)?([A-Z][^\s:;\"]*(?::[^\s;\"]+)+)(.*)$")
META = re.compile(r"^([ \t]+)([a-z][A-Za-z0-9_-]*):")
# The value of a metadata line, and what comes after it on the line (spaces, a comment). With fullmatch.
META_VALUE = re.compile(r'([ \t]*)("(?:[^"\\]|\\.)*"|[^";]*?)([ \t]*(?:;.*)?)')
# Refused in a text: control (Cc), format (Cf: zero-width spaces, BOM, soft hyphen, bidirectional controls that make a
# text read in another order than it is), surrogate (Cs), private use (Co), unassigned (Cn), line and paragraph
# separators (Zl, Zp).
REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def today() -> dt.date:
    return dt.date.today()


class NoGit(OpError, platform.GitNotFound):
    """git cannot be started. An OpError, so each surface shows its message; an OSError too, so code that goes on
    without git (an export) still does."""


class GitNotStarted(OpError, OSError):
    """git is there, and the system did not start it (a command that is too long, no memory, no right to run it)."""


def git(root: Path, *args: str, timeout: int = 120, data: str | None = None) -> subprocess.CompletedProcess:
    """A git command in the repo at root. Never raises for an exit code: the caller reads returncode. At the timeout
    git ends and leaves no lock file (gitfiles.run), then subprocess.TimeoutExpired is raised. A git that is not there
    is a NoGit: an OpError that says so, with the step to fix it. One that does not start is a GitNotStarted. data: the
    text of its standard input."""
    quiet = () if args[:1] == ("commit",) else gitfiles.QUIET  # The hooks of the repo are for the commit.
    try:
        return gitfiles.run(["git", *quiet, "-c", "core.quotepath=off", "-C", str(root), *args], timeout, root, data)
    except OSError as e:
        why = platform.git_not_started(e)
        raise (NoGit if why == platform.git_missing() else GitNotStarted)(why) from None


def is_git_repo(root: Path) -> bool:
    """True when the folder is in the work tree of a git repo that git can read. False says nothing about why: a
    message to a person takes the reason from git_top_problem or gitfiles.problem."""
    return not gitfiles.problem(root)


def git_top_problem(root: Path) -> str:
    """Why a commit or an undo may not run git in this repo, or "" when it may: the folder is a git repo, and its top
    level is the books root itself. When the books are a subfolder of a larger repo, git paths are from another
    folder than the books paths, so the edits fail closed. With no git, it says that, not "not a git repo"."""
    why = gitfiles.problem(root)
    if why:
        return why
    r = git(root, "rev-parse", "--show-toplevel")
    top = Path(r.stdout.strip()).resolve() if r.returncode == 0 and r.stdout.strip() else None
    if top != Path(root).resolve():
        return (f"the books folder {Path(root).resolve()} is inside the git repo {top}, not its top level. bookbot "
                "commits and undoes only in a repo whose top level is the books folder")
    return ""


def read_exact(path: Path) -> str:
    """The text of a file with its line ends as they are (no CRLF to LF): an edit changes only its own lines."""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


# Text in: one line, no control characters


def clean_text(value: str | None, what: str, *, required: bool = False, limit: int = TEXT_MAX) -> str:
    """The text of a payee, a narration or a note, checked: one line of visible text (no character of
    REFUSED_CATEGORIES: no line break, no control, no zero-width or bidirectional character, no lone surrogate), at
    most `limit` characters. Spaces at the ends go. It is quoted later (quoted), so a quote or a backslash in it
    stays text. Raise OpError for a text that is refused."""
    text = "" if value is None else str(value)
    bad = sorted({f"U+{ord(c):04X}" for c in text if unicodedata.category(c) in REFUSED_CATEGORIES})
    if bad:
        raise OpError(f"the {what} has a line break or a control character, or an invisible or unassigned one "
                      f"({', '.join(bad[:5])}). Give it on one line, as plain text")
    text = text.strip()
    if required and not text:
        raise OpError(f"the {what} is empty")
    if len(text) > limit:
        raise OpError(f"the {what} has {len(text)} characters; the most is {limit}")
    return text


def quoted(text: str) -> str:
    """A Beancount string literal of a checked text (clean_text): backslash and quote escaped."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def number_of(text: str, what: str) -> Decimal:
    """An amount as a Decimal: plain digits with an optional sign and point ("-12.50"). No exponent, no comma."""
    value = str(text).strip()
    if not NUMBER.fullmatch(value):
        raise OpError(f"the {what} must be a plain number such as 12.50 or -12.50, not {text!r}")
    return Decimal(value)


def amount_text(n: Decimal) -> str:
    """Plain digits, at least two after the point."""
    exponent = cast(int, n.as_tuple().exponent)  # An int for every finite Decimal.
    if exponent > -2:
        with decimal.localcontext() as ctx:
            ctx.prec = max(ctx.prec, 64)
            n = n.quantize(Decimal("0.01"))
    return format(n, "f")


def date_of(text: str, what: str = "date") -> dt.date:
    """A day YYYY-MM-DD, ASCII digits only: bookbot.dates.date_of, the one parser of a date that a person gives."""
    return dates.date_of(text, what)


# The book as loaded


@dataclass
class Ledger:
    books: BookSet
    book: Book
    entries: list
    errors: list
    options: dict
    opens: dict[str, dt.date] = field(default_factory=dict)
    closes: dict[str, dt.date] = field(default_factory=dict)
    last_locked_year: int | None = None
    locked_months: frozenset[str] = frozenset()
    _rels: dict = field(default_factory=dict, repr=False)  # filename -> rel_path (resolved once per file).
    _ids: dict | None = field(default=None, repr=False)  # tx_id -> transaction, built once (by_id).
    _twins: dict = field(default_factory=dict, repr=False)  # tx_id -> its transactions, when it has two or more.
    _imports: dict | None = field(default=None, repr=False)  # import-id -> its transactions, built once.
    _edited: dict | None = field(default=None, repr=False)  # A tx_id before an edit -> the transactions it became.
    _root: Path | None = field(default=None, repr=False)

    @property
    def root(self) -> Path:
        if self._root is None:
            self._root = self.books.root.resolve()
        return self._root

    def rel(self, filename) -> str:
        """rel_path(self.root, filename), resolved once for each file of the book."""
        key = str(filename or "")
        found = self._rels.get(key)
        if found is None:
            found = self._rels[key] = rel_path(self.root, filename)
        return found

    def tx_id(self, e) -> str:
        """The tx_id of a transaction of this book: the same as tx_id(root, e), with the paths resolved once."""
        return tx_id(self.root, e, self.rel)

    def by_id(self) -> dict:
        """tx_id -> transaction, built once for this load (an edit loads the book again after it writes). An id of two
        transactions (never in practice) gives the first one here, and by_id_all gives them all."""
        if self._ids is None:
            ids: dict = {}
            for e in self.transactions():
                first = ids.setdefault(self.tx_id(e), e)
                if first is not e:
                    self._twins.setdefault(self.tx_id(e), [first]).append(e)
            self._ids = ids
        return self._ids

    def by_id_all(self, wanted: str) -> list:
        """Each transaction with this tx_id: an edit needs exactly one."""
        one = self.by_id().get(wanted)
        return self._twins.get(wanted, [one]) if one is not None else []

    def by_old_id(self, wanted: str) -> list:
        """The transactions that an edit of a plan made from the entry that had this tx_id (old_ids)."""
        if self._edited is None:
            self._edited = {}
            for e in self.transactions():
                for old in dict.fromkeys(old_ids(e)):
                    self._edited.setdefault(old, []).append(e)
        return self._edited.get(wanted, [])

    def by_import_id(self) -> dict:
        """import-id -> the transactions that have it (more than one: a copy that a person made), built once."""
        if self._imports is None:
            self._imports = {}
            for e in self.transactions():
                if import_id_of(e):
                    self._imports.setdefault(import_id_of(e), []).append(e)
        return self._imports

    def transactions(self) -> list:
        return [e for e in self.entries if isinstance(e, data.Transaction)]

    def locked(self, day: dt.date) -> str:
        """Why the day is in a locked period, or "" when it is open."""
        if self.last_locked_year is not None and day.year <= self.last_locked_year:
            return f"{day.year} is a locked year (the books are locked up to {self.last_locked_year})"
        month = day.strftime("%Y-%m")
        if month in self.locked_months:
            return f"{month} is a locked month"
        return ""

    def inactive(self, account: str, day: dt.date) -> str:
        """Why an entry of `day` cannot post to the account, or "" when it can."""
        opens = self.opens.get(account)
        if opens is None:
            return f"{account} is not an account of the book {self.book.id} (it has no open entry)"
        if day < opens:
            return f"{account} opens on {opens}, after {day}"
        closes = self.closes.get(account)
        if closes is not None and day > closes:
            return f"{account} was closed on {closes}"
        return ""

    def open_categories(self, on: dt.date | None = None) -> list[str]:
        """The Expenses and Income accounts that are open on the day (default: today), Uncategorized left out."""
        on = on or today()
        return sorted(a for a in self.opens if a.startswith(CATEGORY) and not UNCATEGORIZED.match(a)
                      and not self.inactive(a, on))

    def currency(self) -> str:
        found = self.options.get("operating_currency") or []
        return str(found[0]) if found else ""

    def loaded(self) -> set[Path]:
        return {Path(p).resolve() for p in self.options.get("include", [])}


def load_ledger(books: BookSet, book_id: str) -> Ledger:
    """The book, loaded with no pickle cache (an edit must see the files as they are now)."""
    book = book_of(books, book_id or None)
    entries, errors, options = checks.load_uncached(str(book.main_path))
    ledger = Ledger(books=books, book=book, entries=entries, errors=errors, options=options)
    years = []
    for e in entries:
        if isinstance(e, data.Open):
            ledger.opens.setdefault(e.account, e.date)
        elif isinstance(e, data.Close):
            ledger.closes[e.account] = e.date
        elif isinstance(e, data.Custom) and e.type == "year-lock" and e.values:
            try:
                years.append(int(str(e.values[0].value)))
            except ValueError:
                pass
    file_year = last_closed_year(book)
    if file_year is not None:
        years.append(file_year)
    ledger.last_locked_year = max(years) if years else None
    ledger.locked_months = frozenset(month_close.closed_months(entries)
                                     | {str(e.values[0].value) for e in month_lock.locks_of(entries)})
    return ledger


# Transactions and their ids


def rel_path(root: Path, filename: str | Path | None) -> str:
    """The path from the repo root (POSIX), or the path as it is when it is outside the repo."""
    if not filename:
        return ""
    path = Path(filename).resolve()
    try:
        return path.relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _units(p) -> tuple[str, str]:
    """(number, currency) of a posting as text. A posting with no amount (the parser gives MISSING) is ("", "")."""
    number = getattr(p.units, "number", None)
    currency = getattr(p.units, "currency", None)
    return (str(number) if isinstance(number, Decimal) else "", currency if isinstance(currency, str) else "")


def tx_id(root: Path, e, rel: Callable[[str | None], str] | None = None) -> str:
    """The id of a transaction: it changes when the entry or its place changes, so a stale id finds nothing. rel: a
    rel_path of the root that keeps its answers (Ledger.rel), for many ids at once."""
    meta = e.meta or {}
    place = rel(meta.get("filename")) if rel is not None else rel_path(root, meta.get("filename"))
    payload = [place, int(meta.get("lineno") or 0), e.date.isoformat(), e.flag or "",
               e.payee or "", e.narration or "",
               [[p.account, *_units(p), p.flag or ""] for p in e.postings]]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def is_transfer_target(account: str) -> bool:
    """An account that a decision or a category map may book a line to besides a category: a transfer account
    (Assets:Transfers:...) or cash (Assets:Cash and below). Never another bank, card or equity account."""
    return account.startswith(TRANSFERS) or account == CASH or account.startswith(CASH + ":")


def waiting(e) -> bool:
    """A line waits for a decision of the owner: the flag ! or an Uncategorized posting (bean.is_waiting)."""
    return bean.is_waiting(e)


def import_id_of(e) -> str:
    """The import-id of an entry, or "" (an entry that a person made)."""
    return str((e.meta or {}).get(IMPORT_ID) or "").strip()


def mark_is_ours(key: str, value: object) -> bool:
    """The metadata EDITED_FROM or CASH_SETTLED has a value that bookbot writes. A person or another program may use the
    same key for a text of its own: that text says nothing here, and no edit takes its place."""
    if not isinstance(value, str):
        return False
    return value in SETTLED if key == CASH_SETTLED else bool(EDITED_FROM_VALUE.fullmatch(value))


def old_ids(e) -> list[str]:
    """The tx_ids that an entry had before edits of plans (EDITED_FROM), the oldest first."""
    value = (e.meta or {}).get(EDITED_FROM)
    return str(value).split(" ") if mark_is_ours(EDITED_FROM, value) else []


def bank_text(e) -> str:
    """What the bank wrote for an entry: `bank-payee` when a person renamed it, else its payee, or, when the bank gave
    no payee, its description (kept as raw-description when a rule gave the entry another narration)."""
    meta = e.meta or {}
    if BANK_PAYEE in meta:  # Empty: the bank gave no name at all, whatever a person called the line since.
        return str(meta[BANK_PAYEE] or "")
    return str(e.payee) if exact_key(e.payee or "") else str(meta.get("raw-description") or e.narration or "")


def own_sides(postings) -> list[int]:
    """The indexes of the postings on the bank or card side: the ones that an edit never changes. In a line that goes
    to a transfer account or to cash, that account is the other side. Between cash and a transfer account, cash is the
    side that paid: a transfer account only passes money on."""
    side = [i for i, p in enumerate(postings) if p.account.startswith(FUNDING)]
    own = [i for i in side if not is_transfer_target(postings[i].account)]
    return own or [i for i in side if not postings[i].account.startswith(TRANSFERS)] or side


def main_posting(e):
    """The posting that a list shows for an entry: its bank or card side, else its first posting that a decision does
    not change. None for an entry with no posting."""
    side = own_sides(e.postings)
    if side:
        return e.postings[side[0]]
    c = counter(e)
    return next((p for p in e.postings if p is not c), e.postings[0] if e.postings else None)


def funding(e) -> list:
    """The postings to a bank, card or other asset or liability account."""
    return [p for p in e.postings if p.account.startswith(FUNDING)]


def counter(e):
    """The posting that a decision changes: the one Uncategorized posting, else the one posting that is not a
    funding posting. None when there is not exactly one."""
    unc = [p for p in e.postings if UNCATEGORIZED.match(p.account)]
    if unc:
        return unc[0] if len(unc) == 1 else None
    others = [p for p in e.postings if not p.account.startswith(FUNDING)]
    return others[0] if len(others) == 1 else None


def tx_id_of(text: str) -> str:
    """A tx_id that a caller gave, checked."""
    wanted = str(text).strip().lower()
    if not TX_ID.fullmatch(wanted):
        raise OpError(f"a tx_id is 16 hex characters (from review.list or tx.find), not {wanted!r}")
    return wanted


def find(ledger: Ledger, wanted: str, what: str = "transaction"):
    """The transaction with this tx_id. OpError when there is none: it changed since it was listed, or it never
    existed."""
    wanted = tx_id_of(wanted)
    found = ledger.by_id_all(wanted)
    if len(found) > 1:
        raise OpError(f"{len(found)} entries of the book {ledger.book.id} have the tx_id {wanted} "
                      f"({', '.join(str(e.date) for e in found[:5])}), so it does not say which one. Give the "
                      "import_id of an imported line, or edit the file by hand. Nothing was written")
    if found:
        return found[0]
    raise OpError(f"no {what} with tx_id {wanted} in the book {ledger.book.id}: it changed since it was listed (an "
                  "edit changes the id of the entry, and may change the ids below it), or it never existed. Run "
                  "review.list or tx.find again and use the new id. Nothing was written")


class Was(BaseModel):
    """What the caller saw of an entry. An edit of another state is refused."""

    model_config = ConfigDict(extra="forbid")
    date: str = Field(description="the date of the entry, YYYY-MM-DD")
    amount: str = Field(description="the amount of the bank or card side, as review.list and tx.find give it (-38.99)")


def locate(ledger: Ledger, *, tx_id: str = "", import_id: str = "", was: Was | None = None,
           what: str = "transaction"):
    """The one transaction that a tx_id or an import_id names. OpError for both, for neither, for an import-id that no
    entry or more than one entry has, and for an entry that is not as `was` says."""
    tx_id, import_id = str(tx_id or "").strip(), str(import_id or "").strip()
    if tx_id and import_id:
        raise OpError("give tx_id or import_id, not both. Nothing was written")
    if not tx_id and not import_id:
        raise OpError("give the tx_id or the import_id of the entry (review.list and tx.find have both). Nothing was "
                      "written")
    if tx_id:
        e = find(ledger, tx_id, what)
    else:
        found = ledger.by_import_id().get(import_id, [])
        if not found:
            raise OpError(f"no {what} with the import_id {import_id[:120]!r} in the book {ledger.book.id}. Run "
                          "review.list or tx.find again. Nothing was written")
        if len(found) > 1:
            raise OpError(f"{len(found)} entries of the book {ledger.book.id} have the import_id "
                          f"{import_id[:120]!r} ({', '.join(str(e.date) for e in found[:5])}), so it does not say "
                          "which one. Give the tx_id. Nothing was written")
        e = found[0]
    if was is not None:
        main = main_posting(e)
        number = _units(main)[0] if main is not None else ""
        seen = number_of(was.amount, "amount of `was`")
        if date_of(was.date, "date of `was`") != e.date or not number or Decimal(number) != seen:
            raise OpError(f"the entry is not as you saw it: it is dated {e.date} with the amount {number or 'none'}, "
                          f"and `was` says {was.date} and {was.amount}. Run review.list or tx.find again. Nothing was "
                          "written")
    return e


def amount_line(p) -> str:
    number, currency = _units(p)
    return f"{number} {currency}".strip()


def one_line(e) -> str:
    """A transaction on one line: date, flag, payee, narration, each posting."""
    who = " / ".join(x for x in (e.payee, e.narration) if x) or "(no payee)"
    legs = "; ".join(f"{p.account} {amount_line(p)}".strip() for p in e.postings)
    return f"{e.date}  {'! ' if e.flag == '!' else ''}{who}  [{legs}]"


# The block of one entry in its file


@dataclass
class Block:
    path: Path
    text: str  # The whole file.
    start: int  # Index of the first line of the entry.
    end: int  # Index after its last line.
    lines: list[str]  # The lines of the file, with their line ends.

    @property
    def body(self) -> list[str]:
        return self.lines[self.start:self.end]

    def eol(self) -> str:
        return "\r\n" if self.lines[self.start].endswith("\r\n") else "\n"

    def replaced(self, new_body: list[str]) -> str:
        return "".join(self.lines[:self.start] + new_body + self.lines[self.end:])


def editable(ledger: Ledger, path: Path) -> str:
    """Why an edit may not write this ledger file, or "" when it may: a .beancount file of the book (in its ledger
    folder or next to its main file) that is not the main file and not the locks file."""
    path = path.resolve()
    root = ledger.root
    if not path.is_relative_to(root):
        return f"{path} is outside the repo"
    if path.suffix != ".beancount":
        return f"{rel_path(root, path)} is not a .beancount file"
    book = ledger.book
    if path == book.main_path.resolve():
        return f"{book.main} is the main file of the book (includes, options and plugins): change it by review"
    if book.locks_path is not None and path == book.locks_path.resolve():
        return f"{book.locks} is the locks file: only bookbot periods.lock writes it"
    if not (path.is_relative_to(book.ledger_path.resolve()) or path.is_relative_to(book.main_path.resolve().parent)):
        return f"{rel_path(root, path)} is not in the folder of the book {book.id}"
    return ""


def block_of(ledger: Ledger, e) -> Block:
    """The lines of the entry in its file. OpError when the file is not one an edit may write, or the entry is not
    where the book says it is."""
    meta = e.meta or {}
    filename, lineno = meta.get("filename"), meta.get("lineno")
    if not filename or not isinstance(lineno, int) or lineno < 1:
        raise OpError("the entry has no place in a file (a plugin made it): it cannot be edited")
    path = Path(filename)
    why = editable(ledger, path)
    if why:
        raise OpError(f"the entry cannot be edited here: {why}")
    text = read_exact(path)
    lines = file_lines(text)
    start = lineno - 1
    if start >= len(lines) or not lines[start].startswith(e.date.isoformat()):
        raise OpError(f"{rel_path(ledger.root, path)}:{lineno} is not the entry of {e.date}: the file changed. "
                      "Run the list again")
    end = start + 1
    while end < len(lines) and lines[end][:1] in (" ", "\t") and lines[end].strip():
        end += 1
    return Block(path=path.resolve(), text=text, start=start, end=end, lines=lines)


def parse_block(body: list[str] | str) -> data.Transaction:
    """The one transaction of a block of text. OpError for anything else."""
    text = body if isinstance(body, str) else "".join(body)
    for line in text.splitlines():  # Every line end that Python knows, not only a line feed: the stricter scan.
        if FORBIDDEN_LINE.match(line):
            raise OpError("the entry text has an include, option or plugin line: refused")
    entries, errors, _ = parser.parse_string(text if text.endswith("\n") else text + "\n")
    if errors:
        raise OpError("the entry text does not parse: " + "; ".join(str(x.message) for x in errors[:3]))
    txns = [x for x in entries if isinstance(x, data.Transaction)]
    if len(entries) != 1 or len(txns) != 1:
        raise OpError("the entry text is not exactly one transaction")
    return txns[0]


def same_entry(parsed, e) -> bool:
    """The parsed block is the entry of the book: the same date, flag, payee, narration and accounts."""
    return (parsed.date == e.date and parsed.flag == e.flag and (parsed.payee or "") == (e.payee or "")
            and (parsed.narration or "") == (e.narration or "")
            and [p.account for p in parsed.postings] == [p.account for p in e.postings])


def posting_lines(body: list[str]) -> list[int]:
    """The indexes (in the block) of the posting lines."""
    return [i for i, line in enumerate(body) if i > 0 and POSTING.match(line.rstrip("\r\n"))]


KEEP = object()  # A head part that stays as it is.


def rewrite_head(line: str, *, flag: str | None = None, payee=KEEP, narration=KEEP) -> str:
    """The first line of an entry with a new flag, payee or narration. Tags, links and a comment at its end stay. A
    part that does not change keeps its exact text."""
    eol = line[len(line.rstrip("\r\n")):]
    m = HEAD.match(line.rstrip("\r\n"))
    if not m:
        raise OpError("the first line of the entry is not a transaction line")
    day, _space, old_flag, rest = m.groups()
    literals: list[str] = []
    pos = 0
    while len(literals) < 2:
        s = LEADING_STRING.match(rest, pos)
        if not s:
            break
        literals.append(s.group(0).strip(" \t"))
        pos = s.end()
    tail = rest[pos:]
    old_payee, old_narration = (literals[0], literals[1]) if len(literals) == 2 else (
        (None, literals[0]) if literals else (None, None))
    new_payee = old_payee if payee is KEEP else (quoted(payee) if payee else None)
    new_narration = old_narration if narration is KEEP else quoted(narration)
    if new_payee is not None and new_narration is None:
        new_narration = '""'
    out = f"{day} {flag or old_flag}"
    out += "".join(f" {x}" for x in (new_payee, new_narration) if x is not None)
    if tail and not tail[:1].isspace():
        tail = " " + tail
    return out + tail + eol


def replace_account(line: str, account: str) -> str:
    """A posting line with another account. The amount keeps its column when it can (two spaces at least)."""
    eol = line[len(line.rstrip("\r\n")):]
    body = line.rstrip("\r\n")
    m = POSTING.match(body)
    if not m:
        raise OpError("not a posting line")
    head, rest = body[:m.start(3)], m.group(4)
    tail = rest.lstrip(" \t")
    if not tail:
        return head + account + eol
    column = m.end(3) + (len(rest) - len(tail))
    pad = max(2, column - len(head) - len(account))
    return head + account + " " * pad + tail + eol


def indent_of(body: list[str]) -> str:
    for line in body[1:]:
        m = re.match(r"^([ \t]+)", line)
        if m:
            return m.group(1)
    return "  "


def set_meta(body: list[str], key: str, literal: str) -> list[str]:
    """The block with the entry metadata `key: literal` set: the value on an existing line of that key changes (a
    comment after it stays), else a new line goes after the entry metadata, before the first posting. OpError when the
    old value does not end on its line."""
    eol = "\r\n" if body[0].endswith("\r\n") else "\n"
    indent = indent_of(body)
    new = f"{indent}{key}: {literal}{eol}"
    first_posting = next(iter(posting_lines(body)), len(body))
    for i in range(1, first_posting):
        m = META.match(body[i])
        if m and m.group(2) == key:
            line = body[i].rstrip("\r\n")
            rest = META_VALUE.fullmatch(line, m.end())
            if rest is None:
                raise OpError(f"the metadata `{key}` of the entry has a form that bookbot cannot change safely (a text "
                              "of more than one line). Nothing was written")
            now = f"{line[:m.end()]}{rest.group(1) or ' '}{literal}{rest.group(3)}{body[i][len(line):]}"
            return body[:i] + [now] + body[i + 1:]
    return body[:first_posting] + [new] + body[first_posting:]


def amount_end(line: str) -> int | None:
    """The column after the number of a posting line (to keep new lines aligned with it), or None."""
    m = POSTING.match(line.rstrip("\r\n"))
    if not m:
        return None
    n = re.match(r"[ \t]+-?[\d,]*\.?\d+", m.group(4))
    return m.start(4) + n.end() if n else None


def posting_text(indent: str, account: str, number: Decimal, currency: str, eol: str = "\n",
                 end: int | None = None) -> str:
    """A posting line. end: the column where the number ends (default: the account in 40 columns, the number in 12)."""
    amount = amount_text(number)
    if end is None:
        return f"{indent}{account:<40} {amount:>12} {currency}{eol}"
    pad = max(2, end - len(indent) - len(account) - len(amount))
    return f"{indent}{account}{' ' * pad}{amount} {currency}{eol}"


# A checked write


@dataclass
class Plan:
    """What a write does. changes: path -> the new text of the file. head: what a real run would do, in a few words,
    written by bookbot (no bank text): it is the first line of the MCP question. done: the same, said after the
    write. previews: one plain line for each change (bank text is fine here: the question shows it as data).
    message: the subject of the commit. validate: more checks of the new texts (an empty list: they pass). refused:
    why nothing of it may be written, one text for each row that is refused. With no changes there is nothing to do:
    `done` says why, and nothing is written or committed."""

    changes: dict[Path, str]
    head: str
    done: str
    previews: list[str]
    message: str
    extra: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    validate: Callable[[], list[str]] | None = None
    refused: list[str] = field(default_factory=list)


class WriteOut(BaseModel):
    ok: bool
    dry_run: bool
    written: bool = False  # True: the files changed on disk (and check.all passed).
    committed: str = ""  # The short hash of the commit, when one was made.
    book: str = ""
    files: list[str] = Field(default_factory=list)  # The files that change, from the repo root.
    summary: str = ""  # In plain words. A dry run starts "Dry run: nothing changed. A real run would ...".
    previews: list[str] = Field(default_factory=list)  # One plain line for each change.
    problems: list[str] = Field(default_factory=list)  # Why the checks fail (then nothing is written).
    warnings: list[str] = Field(default_factory=list)


def commit_ready(root: Path, rels: list[str]) -> None:
    """Refuse a commit in a folder that is not the top of its git repo, and a commit that would take changes that
    this write did not make."""
    why = git_top_problem(root)
    if why:
        raise OpError(f"commit is refused: {why}. Run it without commit. Nothing was written")
    dirty = sorted(gitfiles.changed(root) & set(rels) | set(gitfiles.unlike(root, gitfiles.head(root), rels)))
    if dirty:
        raise OpError(f"{', '.join(dirty)} has changes that are not committed. A commit of this write would take "
                      "them too. Commit or undo them first, or run it without commit. Nothing was written")


COMMIT_TIMEOUT = 600  # Seconds for git commit (its hooks and the signing run in it).


def _checks_in(tree: Path) -> list[str]:
    """The failing built-in checks of the books in a folder that a commit filled (OwnCommit.checkout)."""
    rows = []
    try:
        books = load_books(tree)
        for book in books:
            rows += checks.check_book(book, tree / books.names.snapshot_file, load=checks.load_uncached)
        bad = failing(rows)
    except (OSError, ValueError) as e:  # books.yaml, or the snapshot, does not load.
        bad = [" ".join(str(e).split())]
    return _in_commit(tree, bad)


def _in_commit(tree: Path, texts: list[str]) -> list[str]:
    """The texts with no path of the temporary folder in them."""
    return [x.replace(str(tree / "x")[:-1], "").replace(str(tree), "the commit") for x in texts]


# What git tells the programs that it starts. In a check, it would lead a git command away from the folder of the check.
_GIT_PLACES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR", "GIT_PREFIX",
               "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")


def _commands_in(tree: Path, commands: list[Check]) -> dict[str, str]:
    """Check id -> its failing row, of these command checks in a folder with its own git repo (OwnCommit.apart)."""
    kept = {name: os.environ.pop(name) for name in _GIT_PLACES if name in os.environ}
    try:
        rows = [checks.run_command(c.id, c.run, tree, ",".join(c.books) or "all") for c in commands]
    finally:
        os.environ.update(kept)
    return {r.check: text for r in rows if not r.ok for text in _in_commit(tree, failing([r]))}


def _inputs(root: Path) -> set[str]:
    """The files that the books of a folder load, as Beancount says it after a load, and books.yaml and what it names,
    from the root, with the links followed. Whatever their names are: an include takes any file."""
    try:
        books = load_books(root)
    except (OSError, ValueError):
        return {"books.yaml"}
    found = {"books.yaml", rel_path(root, root / books.names.snapshot_file)}
    for book in books:
        options = checks.load_uncached(str(book.main_path))[2]
        found |= {rel_path(root, p) for p in (book.main_path, *(options.get("include") or []),
                                              *(root / r for r in book.rules))}
    return found


def _meaning(name: str, text: bytes | None) -> object:
    """What a file says to bookbot: two texts of one meaning have other spaces or comments only."""
    if text is None:
        return None
    plain = text.replace(b"\r\n", b"\n")
    said = plain.decode("utf-8", "replace")
    if name.endswith((".yaml", ".yml")):
        try:
            return yaml.safe_load(said)
        except yaml.YAMLError:
            return plain
    if not name.endswith(".beancount"):
        return plain
    entries, errors, _ = parser.parse_string(said)
    return (Counter(printer.format_entry(e) for e in entries), len(errors),
            [x.split() for x in said.splitlines() if FORBIDDEN_LINE.match(x)])


def hook_files(own: gitfiles.OwnCommit, sha: str) -> str:
    """Why the files that a commit hook put in the commit (own.extra) may not stay in it, or "": one that the books
    load, or loaded, is a part of the books, and nothing checked it. With the others the books still pass the checks."""
    after, why = own.checkout("after", sha)
    before, failed = own.checkout("start", own.start.sha)
    if why or failed:
        return why or failed
    loaded = _inputs(after) | _inputs(before)
    bad = [p for p in own.extra if {p, rel_path(after, after / p), rel_path(before, before / p)} & loaded]
    if bad:
        return gitfiles.hook_changed(bad)
    rows = _checks_in(after)
    return f"{gitfiles.hook_changed(own.extra[:5])}: {'; '.join(rows[:3])}" if rows and not set(rows) <= set(
        _checks_in(before)) else ""


def commit_checks(own: gitfiles.OwnCommit, ours: Mapping[str, bytes | None] | None = None,
                  commands: list[Check] | None = None) -> tuple[str, str]:
    """(why the commit may not be made, a warning). The checks of a write read the files in the folder. This checks the
    files that the commit gives in a new folder, always: what the folder has now says nothing about what it had while
    the checks ran. ours: the bytes that were checked; the commit must give them back with the same meaning (a filter of
    git can change a text). commands: the command checks. They run on those files too, in a copy with a git repo of its
    own; one that fails runs again in such a copy of the folder, to say why.

    The commit is refused when its books fail, but for one case: the last commit fails in the same way already, and no
    file that the books load has a change that git would take (their owner keeps a file out of git, or out of the
    folder)."""
    tree, why = own.checkout("check")
    if why:
        return why, ""
    other = [p for p, text in (ours or {}).items() if (now := gitfiles.content(tree / p)) != text
             and _meaning(p, now) != _meaning(p, text)]
    if other:
        return (f"git would not keep {', '.join(other[:5])} as it was checked: a filter of this folder "
                "(.gitattributes) changes what it says. Correct the filter, then try again"), ""
    bad = _checks_in(tree)
    failed = _commands_in(own.apart("check"), commands) if commands else {}
    if not bad and not failed:
        return "", ""
    if failed:  # One that fails in the folder too fails for the change itself.
        here = _commands_in(own.beside("folder"), [c for c in commands or [] if c.id in failed])
        if here:
            return "check.all fails after the write: " + "; ".join([*here.values()][:5]), ""
    outside = gitfiles.unlike(own.root, own.start.sha, [p for p in _inputs(own.root) if not Path(p).is_absolute()
                                                        and p not in own.paths])
    dirty = own.left_out()
    open_ = [p for p in outside if p in dirty]
    said = "; ".join([*bad, *failed.values()][:3])
    if not open_:
        before, why = own.checkout("start", own.start.sha)
        if (not why and set(bad) <= set(_checks_in(before))
                and set(failed) <= (set(_commands_in(own.apart("start"), commands or [])) if failed else set())):
            names = ", ".join((outside or dirty)[:5])
            return "", (f"the books in git do not pass the checks on their own, before this change too ({said})"
                        + (f": {names} is not in git" if names else ""))
    names = ", ".join((open_ or outside or dirty)[:5])
    if not names and not bad:
        return (f"a command check of books.yaml passes in this folder, and not on the files of the commit: {said}. It "
                "needs a file that is not in git (.gitignore names it). Put that file in git, or change the check, "
                "then try again"), ""
    if not names:
        return (f"the files of the commit do not pass the checks: {said}. A file that the books load was another one "
                "while the checks ran. Look at it, then try again"), ""
    return (f"the books pass the checks only with changes that are not committed ({names}), so a commit without them "
            f"would not load as it was checked: {said}. Commit them first, then try again"), ""


def commit_files(root: Path, rels: list[str], message: str, timeout: int = COMMIT_TIMEOUT,
                 own: gitfiles.OwnCommit | None = None, ours: Mapping[str, bytes | None] | None = None,
                 notes: list[str] | None = None, commands: list[Check] | None = None) -> tuple[str, str]:
    """Commit only these files. (short hash, "") or ("", why it failed, in plain words: gitfiles.commit_problem); after
    a failure the repo and its index are as before. The repo's hooks and signing apply.

    ours: the bytes of each file that the commit holds, whatever the file has by now (default: as it is now). own: the
    commit, from where the write began (default: from now); a caller that is stopped asks it whether the commit was
    made. See gitfiles.OwnCommit. notes: the books are a part of the commit, so commit_checks looks at them, and its
    warning goes in here. commands: the command checks that it runs (checks_apart)."""
    if own is None:
        with gitfiles.OwnCommit(root, rels) as own:
            return commit_files(root, rels, message, timeout, own, ours, notes, commands)
    own.review = hook_files
    ours = {rel: gitfiles.content(root / rel) for rel in rels} if ours is None else ours
    late = ""
    try:
        # It changes nothing: it says whether git takes these files, and whether another program holds the index.
        r = git(root, "add", "--dry-run", "--", *gitfiles.literal(rels))
        why = gitfiles.commit_problem(r.stderr) if r.returncode != 0 else own.prepare_bytes(ours)
        if not why and notes is not None:
            why, note = commit_checks(own, ours, commands)
            notes += [note] if note else []
        if why:
            return "", why
        with own.committing():
            # The message goes through standard input: the one of a big plan is longer than an argument may be.
            r = git(root, "commit", "-q", "-F", "-", timeout=timeout, data=redact(message))
    except gitfiles.GitFailed as e:
        late = str(e)
    except subprocess.TimeoutExpired:
        late = f"git commit did not end in {timeout} s (a hook, or the signing asked for a passphrase)"
    sha = own.made()
    if sha:
        return short_hash(root, sha), ""
    return "", "; ".join(x for x in (late, own.why) if x) or gitfiles.commit_problem(f"{r.stdout}\n{r.stderr}")


def short_hash(root: Path, sha: str) -> str:
    """The short hash of a commit that was made. Never "": that says that there is none."""
    return git(root, "rev-parse", "--short", sha).stdout.strip() or sha[:7]


@contextmanager
def stop_as_exception() -> Iterator[None]:
    """In this block a polite stop of the process (SIGTERM, or SIGHUP of a terminal that closes) raises SystemExit, as
    Ctrl-C raises KeyboardInterrupt: the block can then put its files back. Only in the main thread, and only where the
    program did not set a handler of its own."""
    changed = {}

    def stop(number, _frame) -> None:
        raise SystemExit(128 + number)

    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGHUP"):
            number = getattr(signal, name, None)
            if number is not None and signal.getsignal(number) == signal.SIG_DFL:
                changed[number] = signal.signal(number, stop)
    try:
        yield
    finally:
        for number, old in changed.items():
            signal.signal(number, old)


def failing(rows) -> list[str]:
    return [f"{r.book} {r.check}: {r.detail}" for r in rows if not r.ok]


def check_all_now(books: BookSet) -> list[str]:
    """The failing rows of check.all over every book, loaded with no pickle cache."""
    return failing(checks.run_checks(books, list(books), commands=True, load=checks.load_uncached))


def checks_apart(books: BookSet, own: gitfiles.OwnCommit | None) -> tuple[BookSet, list[Check]]:
    """(the books for check_all_now, the command checks for commit_checks): each command runs one time. In the folder it
    could see a file that is not in the commit, and what it stages there would stay after a commit that fails. So a
    write with a commit runs it on the files of the commit."""
    if own is None or not books.checks:
        return books, []
    return books.model_copy(update={"checks": []}), books.checks


def run_plan(inp, purpose: str, make: Callable[[Ledger], Plan], *, commit: bool | None = None) -> dict:
    """Make the plan of an edit and run it: a dry run on a copy, or a real write under the ledger lock. inp has
    root, book and dry_run, and commit when the caller may choose. commit: an operation that always commits gives it."""
    books = load_books(inp.root)
    commit = bool(getattr(inp, "commit", False)) if commit is None else commit
    try:
        lock = nullcontext() if inp.dry_run else ledger_lock(books.root, purpose=purpose)
        with lock:
            start = None
            if commit and not inp.dry_run:
                with suppress(OSError):  # With no git, commit_ready says so.
                    start = gitfiles.tip(books.root)
            ledger = load_ledger(books, getattr(inp, "book", ""))
            seen = {path: gitfiles.content(path) for path in ledger.loaded()}
            plan = make(ledger)
            return apply_plan(ledger, plan, dry_run=inp.dry_run, commit=commit, start=start, seen=seen)
    except LedgerBusy as e:
        raise OpError(f"{e} Try again when it is done. Nothing was written") from None


def _saved_by_others(names: Iterable[str]) -> str:
    return f"{', '.join(sorted(names))} was saved in another program at the same time"


def apply_plan(ledger: Ledger, plan: Plan, *, dry_run: bool, commit: bool, start: gitfiles.Tip | None = None,
               seen: Mapping[Path, bytes | None] | None = None) -> dict:
    """Run a plan: a dry run checks the book on a copy with the change; a real write (the caller holds the ledger
    lock) writes, runs check.all, and puts every file back when it fails. The result is the data of a WriteOut, with
    the `extra` fields of the plan. start: the branch and its last commit when the book was loaded (default: now).
    seen: the bytes that the files had before the plan was made of them (default: as they are now)."""
    books, root = ledger.books, ledger.root
    for path in plan.changes:
        if not Path(path).resolve().is_relative_to(root):
            raise OpError(f"{path} is outside the repo: refused")
    rels = [rel_path(root, p) for p in plan.changes]
    result = {**WriteOut(ok=True, dry_run=dry_run, book=ledger.book.id, files=rels, previews=plan.previews,
                         warnings=plan.warnings).model_dump(), **plan.extra}
    if plan.refused:
        more = f" (and {len(plan.refused) - 3} more)" if len(plan.refused) > 3 else ""
        return {**result, "ok": False, "files": [], "problems": plan.refused,
                "summary": f"Nothing was written. {'; '.join(plan.refused[:3])}{more}"}
    if not plan.changes:
        return {**result, "summary": f"Nothing is left to do: {plan.done}. Nothing was written."}
    old: dict[str, bytes | None] = {}  # Read before commit_ready says that git has the same.
    for path, rel in zip(plan.changes, rels, strict=True):
        known = Path(path).resolve()
        old[rel] = seen[known] if seen and known in seen else gitfiles.content(root / rel)
    if commit:
        commit_ready(root, rels)
    problems = list(plan.validate() if plan.validate else [])
    ours: dict[str, bytes | None] = {}
    for rel, text in zip(rels, plan.changes.values(), strict=True):
        was, data = old[rel], text.encode("utf-8")
        # The same text with other line ends: the file keeps its bytes.
        same = was is not None and was.decode("utf-8", "replace").replace("\r\n", "\n") == text
        ours[rel] = was if same else data
    if dry_run:
        if not problems:
            problems = failing(checks.check_changes(ledger.book, books.root, plan.changes, books.names.snapshot_file,
                                                    skip=(books.names.lock_dir,)))
        if not problems and commit:
            with gitfiles.OwnCommit(root, rels, start, trial=True) as trial:
                why = trial.stage(ours)[1]
                why, note = (why, "") if why else commit_checks(trial, ours)
            problems += [why] if why else []
            result["warnings"] = [*result["warnings"], *([note] if note else [])]
        rest = ("The checks pass on a copy of the books with the change." if not problems else
                "The checks fail on a copy of the books with the change, so a real run would write nothing: "
                + "; ".join(problems[:3]) + ".")
        then = " and commit it" if commit else ""
        return {**result, "ok": not problems, "problems": problems,
                "summary": f"Dry run: nothing changed. A real run would {plan.head}{then}. {rest}"}
    if problems:
        return {**result, "ok": False, "problems": problems,
                "summary": "Nothing was written: " + "; ".join(problems[:3]) + "."}

    newer: dict[str, bytes | None] = {}  # What somebody else saved while this ran: it is never lost.
    late: list[str] = []  # The files of it that stopped the write.
    stopped: list[BaseException] = []  # An error, or a stop, in the write or the checks.
    problem = ""

    def others() -> dict[str, bytes | None]:
        """The files that have a text of somebody else now."""
        now = {rel: gitfiles.content(root / rel) for rel in rels}
        return {rel: data for rel, data in now.items() if data not in (old[rel], ours[rel])}

    def write() -> None:
        try:
            for rel in rels:
                if not gitfiles.install(root / rel, ours[rel], old[rel]):
                    late.append(rel)
                    return
        except BaseException as e:
            stopped.append(e)

    def check() -> str:
        """guarded_write puts its copies back when it hears of a problem, also over a text that somebody saved at that
        moment. So it hears of none, and put_back, which never loses such a text, takes back a write that does not pass
        or that was stopped."""
        nonlocal problem
        if late:
            problem = _saved_by_others(late)
        if late or stopped:
            return ""
        try:
            bad = check_all_now(live)
        except BaseException as e:
            stopped.append(e)
            return ""
        newer.update(others())
        changed = [rel for rel in rels if gitfiles.content(root / rel) != ours[rel]]
        if changed:  # The checks read that text, not the one of the plan.
            problem = f"{_saved_by_others(changed)}, while the checks ran"
        elif bad:
            problem = "check.all fails after the write: " + "; ".join(bad[:5])
        return ""

    if commit and start is None:
        start = gitfiles.tip(root)

    def put_back(saved: gitfiles.Saved) -> str:
        """Every file as it was, or as a commit that another program made in this time has it, or as somebody else
        saved it. Says so."""
        left, failed = gitfiles.put_back(root, start if commit else None, saved, ours)
        names = ", ".join(sorted({*left, *failed}))
        return (f"This change is not saved as a commit of its own. {names} is as another program saved it in this "
                "time, so look at it" if names else "Nothing was written (every file is back as it was)")

    # A commit that was asked for and fails puts the files back too.
    notes: list[str] = []
    with (gitfiles.Saved(root, rels) as saved,
          gitfiles.OwnCommit(root, rels, start) if commit else nullcontext() as own, stop_as_exception()):
        written = False
        try:
            live, commands = checks_apart(books, own)
            guarded_write(list(plan.changes), write, check)
            written = True
            if stopped:
                raise stopped[0]
            if problem:
                return {**result, "ok": False, "problems": [problem], "summary": f"{put_back(saved)}: {problem}."}
            if own is None:
                return {**result, "written": True, "summary": f"Done: {plan.done}. check.all passes."}
            committed, why = commit_files(root, rels, plan.message, own=own, ours=ours, notes=notes,
                                          commands=commands)
        except BaseException:
            if not written:  # guarded_write has put its own copies back over them.
                for rel, text_now in newer.items():
                    gitfiles.install(root / rel, text_now, gitfiles.content(root / rel))
            if own is None or not own.made():  # A commit that was made before the stop stays, with its files.
                put_back(saved)
            raise
        if not committed:
            return {**result, "ok": False, "problems": [why],
                    "summary": f"{put_back(saved)}: the commit failed: {why}."}
        late = [rel for rel in rels if gitfiles.content(root / rel) != ours[rel]]
    result["warnings"] = [*result["warnings"], *notes, *own.notes(), *(
        [f"{_saved_by_others(late)}: that text stays, it is not in the commit {committed}, and no check saw it. It may "
         "not have this change. Look at it"] if late else [])]
    return {**result, "written": True, "committed": committed,
            "summary": f"Done: {plan.done}. check.all passes. Commit {committed}."}


def includes_match(ledger: Ledger, path: Path) -> bool:
    """True when an include line of the main file matches the path (a glob such as years/*.beancount)."""
    main = ledger.book.main_path
    text = main.read_text(encoding="utf-8") if main.exists() else ""
    target = str(path.resolve())
    return any(fnmatch.fnmatchcase(target, str((main.parent / pattern).resolve())) for pattern in INCLUDE.findall(text))
