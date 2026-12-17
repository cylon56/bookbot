"""The parts that the ledger edits share (bookbot.edit.ops, bookbot.edit.history).

- A tx_id: 16 hex characters of a sha256 over the file, the line, the date, the flag, the payee, the narration and
  the postings of a transaction. Any change of the entry, or of the lines above it, gives a new id: an edit that
  names an old id finds nothing and writes nothing (it fails closed).
- The locked periods of a book: the years up to its last year lock, the months with a month lock or a period-close
  entry. An edit never touches them.
- Text edits of one entry: its block of lines (the first line and the indented lines below it) changes, and nothing
  else of the file. A line ends at a line feed only, as Beancount counts lines (file_lines). Each edited block is
  parsed again and compared with what the edit meant to do.
- A checked write (Plan, apply_plan): a dry run checks the book on a temporary copy with the change; a real write
  holds the ledger lock, writes, runs check.all (no pickle cache) and puts every file back when a check fails. With
  commit it commits only the files that it wrote, and refuses when one of them had changes that were not committed.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import json
import re
import subprocess
import unicodedata
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import cast

from beancount.core import data
from beancount.parser import parser
from pydantic import BaseModel, Field

from bookbot import bean, checks, dates
from bookbot.config import Book, BookSet, load_books
from bookbot.generated import write_generated
from bookbot.ops import OpError
from bookbot.periods import month_close, month_lock
from bookbot.periods.closed import last_closed_year
from bookbot.periods.ops import book_of, file_lines
from bookbot.pipeline import gitfiles
from bookbot.security import redact
from bookbot.write.guard import FORBIDDEN_LINE, FileBackup, WriteRejected, guarded_write
from bookbot.write.lock import LedgerBusy, ledger_lock

ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"
BOOK_HELP = "the book id (default: the only book of the repo)"
COMMIT_HELP = "after the checks pass, commit the changed file(s), and only them"
DRY_HELP = "show what would change and write nothing"

ACCOUNT = bean.ACCOUNT  # The one account rule (fullmatch): a part may start with a digit (Assets:US:401k).
CURRENCY = re.compile(r"^[A-Z][A-Z0-9'._-]{0,22}$")
NUMBER = re.compile(r"^-?[0-9]{1,15}(\.[0-9]{1,10})?$")  # ASCII digits only.
DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
TX_ID = re.compile(r"^[0-9a-f]{16}$")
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
# Refused in a text: control (Cc), format (Cf: zero-width spaces, BOM, soft hyphen, bidirectional controls that make a
# text read in another order than it is), surrogate (Cs), private use (Co), unassigned (Cn), line and paragraph
# separators (Zl, Zp).
REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def today() -> dt.date:
    return dt.date.today()


def git(root: Path, *args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    """A git command in the repo at root. Never raises for an exit code: the caller reads returncode. At the timeout
    git ends and leaves no lock file (gitfiles.run), then subprocess.TimeoutExpired is raised."""
    return gitfiles.run(["git", "-c", "core.quotepath=off", "-C", str(root), *args], timeout, root)


def is_git_repo(root: Path) -> bool:
    try:
        r = git(root, "rev-parse", "--is-inside-work-tree")
    except OSError:
        return False
    return r.returncode == 0 and r.stdout.strip() == "true"


def git_top_problem(root: Path) -> str:
    """Why a commit or an undo may not run git in this repo, or "" when it may: the folder is a git repo, and its top
    level is the books root itself. When the books are a subfolder of a larger repo, git paths are from another
    folder than the books paths, so the edits fail closed."""
    if not is_git_repo(root):
        return "the books folder is not a git repo"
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
    return format(n.quantize(Decimal("0.01")) if exponent > -2 else n, "f")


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
        """tx_id -> transaction, built once for this load (an edit loads the book again after it writes)."""
        if self._ids is None:
            ids: dict = {}
            for e in self.transactions():
                ids.setdefault(self.tx_id(e), e)  # Two equal ids (never in practice): the first, as find did.
            self._ids = ids
        return self._ids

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


def find(ledger: Ledger, wanted: str, what: str = "transaction"):
    """The transaction with this tx_id. OpError when there is none: it changed since it was listed, or it never
    existed."""
    wanted = str(wanted).strip().lower()
    if not TX_ID.fullmatch(wanted):
        raise OpError(f"a tx_id is 16 hex characters (from review.list or tx.find), not {wanted!r}")
    found = ledger.by_id().get(wanted)
    if found is not None:
        return found
    raise OpError(f"no {what} with tx_id {wanted} in the book {ledger.book.id}: it changed since it was listed (an "
                  "edit changes the id of the entry, and may change the ids below it), or it never existed. Run "
                  "review.list or tx.find again and use the new id. Nothing was written")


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
    """The block with the entry metadata `key: literal` set: an existing line of that key changes, else a new line
    goes after the entry metadata, before the first posting."""
    eol = "\r\n" if body[0].endswith("\r\n") else "\n"
    indent = indent_of(body)
    new = f"{indent}{key}: {literal}{eol}"
    first_posting = next(iter(posting_lines(body)), len(body))
    for i in range(1, first_posting):
        m = META.match(body[i])
        if m and m.group(2) == key:
            return body[:i] + [new] + body[i + 1:]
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
    message: the subject of the commit. validate: more checks of the new texts (an empty list: they pass)."""

    changes: dict[Path, str]
    head: str
    done: str
    previews: list[str]
    message: str
    extra: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    validate: Callable[[], list[str]] | None = None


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
    dirty = sorted(gitfiles.changed(root) & set(rels))
    if dirty:
        raise OpError(f"{', '.join(dirty)} has changes that are not committed. A commit of this write would take "
                      "them too. Commit or undo them first, or run it without commit. Nothing was written")


COMMIT_TIMEOUT = 600  # Seconds for git commit (its hooks and the signing run in it).


def _head(root: Path) -> str:
    return git(root, "rev-parse", "-q", "--verify", "HEAD").stdout.strip()


def commit_files(root: Path, rels: list[str], message: str, timeout: int = COMMIT_TIMEOUT) -> tuple[str, str]:
    """Commit only these files. (short hash, "") or ("", why it failed, in plain words: gitfiles.commit_problem); after
    a failure nothing of them stays staged. The repo's hooks and signing apply. A git that times out: when HEAD moved,
    the commit was made."""
    before = _head(root)
    try:
        r = git(root, "add", "--", *rels)
        if r.returncode != 0:
            git(root, "reset", "-q", "--", *rels)
            return "", gitfiles.commit_problem(r.stderr)
        r = git(root, "commit", "-q", "-m", redact(message), "--", *rels, timeout=timeout)
    except subprocess.TimeoutExpired:
        if _head(root) != before:
            return git(root, "rev-parse", "--short", "HEAD").stdout.strip(), ""
        git(root, "reset", "-q", "--", *rels)
        return "", f"git commit did not end in {timeout} s (a hook, or the signing asked for a passphrase)"
    if r.returncode != 0:
        git(root, "reset", "-q", "--", *rels)
        return "", gitfiles.commit_problem(f"{r.stdout}\n{r.stderr}")
    return git(root, "rev-parse", "--short", "HEAD").stdout.strip(), ""


def failing(rows) -> list[str]:
    return [f"{r.book} {r.check}: {r.detail}" for r in rows if not r.ok]


def check_all_now(books: BookSet) -> list[str]:
    """The failing rows of check.all over every book, loaded with no pickle cache."""
    return failing(checks.run_checks(books, list(books), commands=True, load=checks.load_uncached))


def run_plan(inp, purpose: str, make: Callable[[Ledger], Plan]) -> dict:
    """Make the plan of an edit and run it: a dry run on a copy, or a real write under the ledger lock. inp has
    root, book, dry_run and commit (commit is optional)."""
    books = load_books(inp.root)
    commit = bool(getattr(inp, "commit", False))
    try:
        lock = nullcontext() if inp.dry_run else ledger_lock(books.root, purpose=purpose)
        with lock:
            ledger = load_ledger(books, getattr(inp, "book", ""))
            plan = make(ledger)
            return apply_plan(ledger, plan, dry_run=inp.dry_run, commit=commit)
    except LedgerBusy as e:
        raise OpError(f"{e} Try again when it is done. Nothing was written") from None


def apply_plan(ledger: Ledger, plan: Plan, *, dry_run: bool, commit: bool) -> dict:
    """Run a plan: a dry run checks the book on a copy with the change; a real write (the caller holds the ledger
    lock) writes, runs check.all, and puts every file back when it fails. The result is the data of a WriteOut, with
    the `extra` fields of the plan."""
    books, root = ledger.books, ledger.root
    for path in plan.changes:
        if not Path(path).resolve().is_relative_to(root):
            raise OpError(f"{path} is outside the repo: refused")
    rels = [rel_path(root, p) for p in plan.changes]
    if commit:
        commit_ready(root, rels)
    result = {**WriteOut(ok=True, dry_run=dry_run, book=ledger.book.id, files=rels, previews=plan.previews,
                         warnings=plan.warnings).model_dump(), **plan.extra}
    problems = list(plan.validate() if plan.validate else [])
    if dry_run:
        if not problems:
            problems = failing(checks.check_changes(ledger.book, books.root, plan.changes, books.names.snapshot_file,
                                                    skip=(books.names.lock_dir,)))
        rest = ("The checks pass on a copy of the books with the change." if not problems else
                "The checks fail on a copy of the books with the change, so a real run would write nothing: "
                + "; ".join(problems[:3]) + ".")
        then = " and commit it" if commit else ""
        return {**result, "ok": not problems, "problems": problems,
                "summary": f"Dry run: nothing changed. A real run would {plan.head}{then}. {rest}"}
    if problems:
        return {**result, "ok": False, "problems": problems,
                "summary": "Nothing was written: " + "; ".join(problems[:3]) + "."}

    def write() -> None:
        for path, text in plan.changes.items():
            write_generated(path, text)

    def check() -> str:
        bad = check_all_now(books)
        return ("check.all fails after the write: " + "; ".join(bad[:5])) if bad else ""

    backup = FileBackup(list(plan.changes))  # A commit that was asked for and fails puts the files back too.
    try:
        guarded_write(list(plan.changes), write, check)
    except WriteRejected as e:
        return {**result, "ok": False, "problems": [str(e)],
                "summary": f"Nothing was written (every file is back as it was): {e}."}
    if not commit:
        return {**result, "written": True, "summary": f"Done: {plan.done}. check.all passes."}
    try:
        committed, why = commit_files(root, rels, plan.message)
    except BaseException:
        backup.restore()
        raise
    if not committed:
        backup.restore()
        return {**result, "ok": False, "problems": [why],
                "summary": f"Nothing was written (every file is back as it was): the commit failed: {why}."}
    return {**result, "written": True, "committed": committed,
            "summary": f"Done: {plan.done}. check.all passes. Commit {committed}."}


def includes_match(ledger: Ledger, path: Path) -> bool:
    """True when an include line of the main file matches the path (a glob such as years/*.beancount)."""
    main = ledger.book.main_path
    text = main.read_text(encoding="utf-8") if main.exists() else ""
    target = str(path.resolve())
    return any(fnmatch.fnmatchcase(target, str((main.parent / pattern).resolve())) for pattern in INCLUDE.findall(text))
