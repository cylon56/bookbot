"""connectors.peek: a read-only look at a bank export file, or at a folder of them, before a connector step reads it.

  bookbot connectors.peek --path inbox/card/december.csv
  bookbot connectors.peek --path inbox                     (each export file under inbox/, at most MAX_FILES)

For each file it tells the kind (csv, ofx, qif, pdf, unknown), the encoding, the number of lines, the first and the
last day of the lines, and:
  csv   the header names, whether the file has a header row, and the presets of the csv connector that read it. A
        preset is suggested only when the csv connector itself reads the first rows with it
        (bookbot.connectors.csvfile), so a suggestion is never a guess by the header alone.
  ofx   the account keys of the ofx connector (`checking-9876`, `card-4321`): a known account type and the last four
        characters. A key of another shape is left out, with a note.
  qif   the list types of the file, as Quicken writes them (`Bank`, `CCard`): never the name of an account.
  pdf   nothing: a PDF is named and never read. An Excel file (.xlsx, .xls) is named the same way, with the kind
        `unknown`: both notes say to download a CSV from the bank.

It never gives one cell of a line: no payee, memo, amount, total, balance, account number or name, user name or bank
message, and no text of a row that cannot be read. It gives each file name as it is on the disk, so a file name that
holds an account number comes out whole (inbox.status hides such a name). The header names are the only text inside a
file that comes out:
  - A header row that a preset finds is cleaned (no control, format or bidirectional character, no `<` or `>`), a
    name with five digits in a row or with the words of an instruction is masked, and the names are cut.
  - A first row that no preset knows is a header only when each cell is a short label (letters, no number, no date,
    no amount, no `@ : { } < > " =`) and a later row of the same width has a date or an amount. Else the file has no
    header row, and no cell of its first row comes out.
  - In a header row that a preset finds, a name that the preset does not know must be such a label too. Else it is
    shown as "(name hidden)".

A locked household session may call it with no question (bookbot.mcp.household READ_TOOLS), so it reads bank export
files of the repo only, and it bounds its work:
  - The path is relative to the repo root: no absolute path, no `~`, no `..`, no drive, no `:` (a drive or an NTFS
    stream), no null byte, and no backslash (on Windows a backslash is a separator, and the result shows "/"). A
    part that starts with "." (.git, .env, .ingest, .claude) is refused.
  - A link (or a Windows junction) is followed only when its real target is inside the repo, is no hidden file and
    is an export file too. A file is opened with O_NOFOLLOW and O_NONBLOCK, and it must be the file that was checked
    (the same device and inode) and a regular file (never a named pipe or a device).
  - A file is read only when its name ends in .csv, .ofx, .qfx, .qbo or .qif (any case; a .pdf, .xlsx or .xls is
    named and never opened) and it is at most MAX_FILE_BYTES (read at each call). A folder scan reads at most
    MAX_SCAN_BYTES in all.
  - CSV: the presets are tried on the first SAMPLE_LINES lines; one pass with the best preset counts the rest. OFX
    and QIF: one pass over the text, with no tree and no list of lines. A CSV file is read to MAX_LINES lines.
  - A folder scan goes down the folder, skips hidden names and every link, and takes at most MAX_FILES export
    files, in the order of their paths. One file that cannot be read never stops it.
  - A folder scan gives the path of each file as it is on the disk: a name is data, as a header is. (inbox.status and
    the preview of sources.add show only the names that shown_name allows.)

Two notes say before an import what it would refuse: a quote mark that takes rows into one cell (CSV QUOTE, with the
line of the mark), and days more than FUTURE_DAYS after today (FUTURE DATE).

It writes nothing, starts no process and opens no socket. The same files give the same result on the same day.
"""

from __future__ import annotations

import codecs
import csv
import datetime as dt
import functools
import html
import io
import itertools
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from decimal import InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from bookbot.connectors import CURRENCY, Batch
from bookbot.connectors import ofx as ofx_format
from bookbot.connectors import qif as qif_format
from bookbot.connectors.csvfile import (
    DOCUMENT_ADVICE,
    PRESETS,
    CsvFile,
    DatedRow,
    QuoteProblem,
    RowTest,
    bare,
    checked_rows,
    filtered,
    header_line,
    parse_amount,
    parse_date,
    quote_reason,
    used_names,
    width_of,
)
from bookbot.connectors.csvfile import Options as CsvOptions
from bookbot.connectors.post import FUTURE_DAYS
from bookbot.ops import ALL_SURFACES, OpError, op

MAX_FILE_BYTES = 20 * 1024 * 1024  # The connectors read 20 MB by default (max_file_mb).
MAX_SCAN_BYTES = 40 * 1024 * 1024  # Read by one folder scan, in all.
MAX_FILES = 20  # Of one folder scan.
MAX_COLUMNS = 64  # Header names of one file.
MAX_COLUMN_CHARS = 80  # Of one header name.
MAX_HEADER_CHARS = 2000  # Of all the header names of one file.
MAX_LABEL_CHARS = 40  # Of one cell of a first row that no preset knows, for it to count as a name.
MAX_KEY_CHARS = 32  # Of one account key.
MAX_PATH_CHARS = 400
MAX_SCAN_ENTRIES = 20_000  # Folder entries that one scan looks at.
MAX_TEXT = 600  # Of the summary, of a note and of a warning.
SAMPLE_LINES = 300  # The lines of a CSV file on which each preset is tried.
MAX_LINES = 1_500_000  # Lines of one CSV file that are read (blank ones too).

KINDS = {".csv": "csv", ".ofx": "ofx", ".qfx": "ofx", ".qbo": "ofx", ".qif": "qif", ".pdf": "pdf", ".xlsx": "excel",
         ".xls": "excel"}  # excel: an inner name. The result says `unknown`, as for any file that bookbot cannot read.
NEVER_OPENED = ("pdf", "excel")
HIDDEN = "(name hidden)"
Kind = Literal["csv", "ofx", "qif", "pdf", "unknown"]
READ_KINDS: dict[str, Kind] = {"csv": "csv", "ofx": "ofx", "qif": "qif", "pdf": "pdf"}
# The QIF list types that the qif connector reads, as Quicken writes them (bookbot.connectors.qif LINE_TYPES).
QIF_TYPES = {"bank": "Bank", "card": "CCard", "cash": "Cash", "asset": "Oth A", "liability": "Oth L"}
# An OFX account key that may come out: a known account type, a dash and at most four letters or digits.
OFX_KEY = re.compile(r"\A(checking|savings|moneymrkt|creditline|cd|card|bank)-[0-9A-Za-z]{1,4}\Z")
OFX_START = re.compile(r"<OFX>", re.IGNORECASE)
OFX_STATEMENTS = frozenset({"STMTRS", "CCSTMTRS"})
UNSAFE = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})  # Control, format, surrogate, private use, separators.
CONTROLS = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")  # Cc, less tab, line ends and form feed.
DRIVE = re.compile(r"^[A-Za-z]:")
DATE_LIKE = re.compile(r"[0-9]{1,4}[-/.][0-9]{1,2}[-/.][0-9]{1,4}")
LONG_NUMBER = re.compile(r"[0-9]{5,}")
TWO_DIGITS = re.compile(r"\d\d")
LABEL_SIGNS = frozenset(" -_/.()#&%'*?+€$£¥")  # Besides letters and single digits, in a guessed header name.
# The words of an instruction to an agent, in a header name: the name is masked.
INSTRUCTION = re.compile(r"\b(system|assistant|developer|user)\s*:|\bignore\b.{0,40}\b(rules|instructions?|above)\b"
                         r"|\b(tx_add|tool_call|function_call)\b|\bprompt\b", re.IGNORECASE)
WEB_PAGE = re.compile(r"<\s*(?:!doctype\s+html|html|head|body)\b", re.IGNORECASE)
ISO_START = re.compile(r"\s*([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})(?:$|[T ])")
MONTH_FIRST = re.compile(r"\s*([0-9]{1,2})/([0-9]{1,2})/([0-9]{4}|[0-9]{2})\s*$")
DAY_DOTS = re.compile(r"\s*([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})\s*$")
ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"
PATH_HELP = ("an export file or a folder of them, from the repo root (inbox/card/dec.csv, inbox, or . for the whole "
             "repo)")


class PeekIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(strict=True, description=PATH_HELP)
    root: str | None = Field(default=None, strict=True, description=ROOT_HELP)


class PeekFile(BaseModel):
    path: str  # From the repo root, with "/".
    kind: Kind
    encoding: str = ""  # utf-8, utf-8-sig, utf-16, cp1252 or latin-1. Empty: not read as text.
    rows: int = 0  # The lines of the file (CSV: the data rows, OFX: STMTTRN, QIF: the records of its line lists).
    date_min: str = ""  # The first day of the lines (YYYY-MM-DD), or "".
    date_max: str = ""  # The last day of the lines, or "".
    columns: list[str] = Field(default_factory=list)  # CSV: the names of the header row. [] with no header row.
    has_header: bool = False
    suggested_presets: list[str] = Field(default_factory=list)  # CSV: the presets that read the file.
    # OFX: the keys of the ofx connector (checking-9876). QIF: the list types (Bank, CCard), not account names.
    account_keys: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class PeekOut(BaseModel):
    ok: bool
    files: list[PeekFile]
    summary: str
    warnings: list[str] = Field(default_factory=list)


class _Unread(Exception):
    """A file that is not read (too big, not a regular file, no permission). The message is safe to show."""


# Text that comes out.


def _safe(text: str, limit: int = MAX_TEXT) -> str:
    """Text with no unsafe character (control ones become a space), no `<<<`/`>>>` fence, one space between words, cut
    to `limit` characters."""
    out = "".join(" " if unicodedata.category(c) == "Cc" else c for c in text)
    out = "".join(c for c in out if unicodedata.category(c) not in UNSAFE)
    while True:
        cut = re.sub(r"<{2,}|>{2,}", "", out)
        if cut == out:
            break
        out = cut
    return " ".join(out.split())[:limit].strip()


# A name of a file or a folder that bookbot found on the disk, for inbox.status and the preview of sources.add: the
# name of a download can be written by anybody. So a name comes out only when its form allows it (an allow rule, never
# a list of bad words): ASCII; at most NAME_MAX characters of letters, digits, space and `. _ - ( )`; each word one of
# EXPORT_WORDS or a single letter (at most SINGLE_LETTERS of those); and at most MAX_NAME_DIGITS digits in all, besides
# one date and one copy counter. A bank name is hidden too.
NAME_MAX = 60  # Characters of the whole name.
NAME_CHARS = re.compile(r"[A-Za-z0-9 ._()-]+")
SINGLE_LETTERS = 2  # Single letters in one name: more could spell a message (s.e.n.d).
MONTHS_WORDS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                "november", "december")
EXPORT_WORDS = frozenset({
    "statement", "statements", "activity", "transaction", "transactions", "export", "download", "history", "checking",
    "savings", "credit", "debit", "card", "account", "accounts", "bank", "ledger", "sample", *MONTHS_WORDS,
    *(m[:3] for m in MONTHS_WORDS), "csv", "ofx", "qfx", "qbo", "qif", "pdf", "xls", "xlsx", "txt"})
# The parts of a name: at each sign, at each change from a small to a capital letter, and between letters and digits.
NAME_TOKEN = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
# The dates that a name may hold (YYYY-MM-DD, MM-DD-YYYY, YYYY-MM, YYYYMMDD, YYYYMM), and a copy counter "(1)" to
# "(99)".
NAME_DATES = (r"(?<![0-9])(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})(?![0-9])",
              r"(?<![0-9])(?P<m>[0-9]{2})-(?P<d>[0-9]{2})-(?P<y>[0-9]{4})(?![0-9])",
              r"(?<![0-9])(?P<y>[0-9]{4})-(?P<m>[0-9]{2})(?![0-9])",
              r"(?<![0-9])(?P<y>[0-9]{4})(?P<m>[0-9]{2})(?P<d>[0-9]{2})(?![0-9])",
              r"(?<![0-9])(?P<y>[0-9]{4})(?P<m>[0-9]{2})(?![0-9])")
COPY_COUNTER = re.compile(r"\((?:[1-9]|[1-9][0-9])\)")
MAX_NAME_DIGITS = 4  # Digits of a name in all, besides its one date and its one copy counter.
HIDDEN_NAME = "(name hidden {n})"


def _no_date(name: str) -> str:
    """The name with ONE date of NAME_DATES (the first valid one, years 1900 to 2100, in the order of NAME_DATES) and
    ONE copy counter put out (a space). A second date or counter stays: its digits count."""
    for pattern in NAME_DATES:
        for m in re.finditer(pattern, name):
            try:
                day = dt.date(int(m["y"]), int(m["m"]), int(m.groupdict().get("d") or 1))
            except ValueError:
                continue
            if 1900 <= day.year <= 2100:
                name = name[:m.start()] + " " + name[m.end():]
                return COPY_COUNTER.sub(" ", name, count=1)
    return COPY_COUNTER.sub(" ", name, count=1)


def shown_name(name: str) -> bool:
    """True when a name of the disk may come out by its form (see NAME_MAX): ASCII letters, digits and `. _ - ( )`,
    each word an export word (EXPORT_WORDS) or a single letter, and at most four digits in all besides one date and one
    copy counter. Anything else is hidden."""
    if not 0 < len(name) <= NAME_MAX or not NAME_CHARS.fullmatch(name):
        return False
    words = [t for t in NAME_TOKEN.findall(name) if not t.isdigit()]
    if any(len(w) > 1 and w.casefold() not in EXPORT_WORDS for w in words):
        return False
    if sum(len(w) == 1 for w in words) > SINGLE_LETTERS:
        return False
    return sum(c.isdigit() for c in _no_date(name)) <= MAX_NAME_DIGITS  # Every digit, wherever it is.


def shown_paths(paths: list[str], start: str) -> list[str]:
    """Paths as they may come out (the file list of the sources.add preview): each part below `start` that is not
    shown_name becomes "(name hidden N)", N counted in the list, so that each path stays one of its own."""
    out, hidden = [], 0
    for path in paths:
        head = f"{start}/" if start else ""
        parts = path[len(head):].split("/") if path.startswith(head) else path.split("/")
        shown = []
        for part in parts:
            if not shown_name(part):
                hidden += 1
                part = HIDDEN_NAME.format(n=hidden)
            shown.append(part)
        out.append(head + "/".join(shown))
    return out


def _safe_path(text: str) -> bool:
    return (0 < len(text) <= MAX_PATH_CHARS and _safe(text, MAX_PATH_CHARS) == text and "\\" not in text
            and ":" not in text)


# The path.


def _root(root: str | None) -> Path:
    from bookbot.config import find_root

    try:
        return find_root(Path(root) if root else None).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise OpError("connectors.peek: no books repo here (no books.yaml in the root or above the current "
                      "folder). Give --root, the folder of books.yaml") from None


def _parts(path: str) -> list[str]:
    """The parts of a path from the repo root. Raise OpError for a path that may lead out of the repo."""
    where = "connectors.peek: the path must be a file or folder inside the repo, relative to its root (such as " \
            "inbox/card/dec.csv)"
    if "\x00" in path:
        raise OpError(f"{where}: it has a null character")
    if sys.platform == "win32":
        path = path.replace("\\", "/")
    elif "\\" in path:
        raise OpError(f"{where}: it has a backslash (use /)")
    if path.startswith(("/", "~")) or DRIVE.match(path):
        raise OpError(f"{where}: an absolute path or a home path (~) is refused")
    if ":" in path:
        raise OpError(f"{where}: a `:` (a drive or a Windows file stream) is refused")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise OpError(f"{where}: `..` is refused")
    if any(p.startswith(".") for p in parts):
        raise OpError(f"{where}: a hidden file or folder (a name that starts with \".\", such as .git, .env or "
                      ".ingest) is never read")
    if parts and not _safe_path("/".join(parts)):
        raise OpError(f"{where}: the path is too long or has a character that is not allowed")
    return parts


def _inside(root: Path, real: Path) -> bool:
    """True when a real (resolved) path is in the repo and no part of it from the root is hidden."""
    return real.is_relative_to(root) and not any(p.startswith(".") for p in real.relative_to(root).parts)


def _target(root: Path, parts: list[str]) -> tuple[Path, os.stat_result]:
    """The real path of a file or folder of the repo, and its stat. Raise OpError when it is not there, is out of the
    repo (by a link or a junction), or is hidden."""
    shown = "/".join(parts) or "."
    try:
        real = root.joinpath(*parts).resolve(strict=True)
        st = os.stat(real)
    except (OSError, RuntimeError, ValueError):
        raise OpError(f"connectors.peek: {shown} is not there (no such file or folder in the repo, or a link that "
                      "goes nowhere)") from None
    if not real.is_relative_to(root):
        raise OpError(f"connectors.peek: {shown} is a link to a place out of the repo. It is not read")
    if not _inside(root, real):
        raise OpError(f"connectors.peek: {shown} is a link to a hidden file or folder of the repo. It is not read")
    return real, st


def _kind_of(name: str) -> str:
    return KINDS.get(os.path.splitext(name)[1].casefold(), "")


# Reading a file.


def _read(real: Path, expected: os.stat_result) -> bytes:
    """The bytes of a regular file of at most MAX_FILE_BYTES. A named pipe or a device is never opened for a read that
    waits (O_NONBLOCK), a link put in place after the check is not followed (O_NOFOLLOW), and the open file must be
    the one that was checked: the same device and inode, a regular file."""
    limit = MAX_FILE_BYTES  # Read at each call: a test (or a caller) may change it.
    flags = (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOFOLLOW", 0))
    try:
        fd = os.open(real, flags)
    except PermissionError:
        raise _Unread("it cannot be opened (no permission to read it)") from None
    except OSError:
        raise _Unread("it cannot be opened") from None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise _Unread("it is not a regular file (a named pipe or a device)")
        if st.st_ino and expected.st_ino and (st.st_dev, st.st_ino) != (expected.st_dev, expected.st_ino):
            raise _Unread("it changed between the check and the read, so it was not read")
        if st.st_size > limit:
            raise _Unread(_too_big(limit))
        try:
            data = f.read(limit + 1)  # At most one byte more: a file that grew after the stat.
        except OSError:
            raise _Unread("it cannot be read") from None
    if len(data) > limit:
        raise _Unread(_too_big(limit))
    return data


def _size(limit: int) -> str:
    return f"{limit // (1024 * 1024)} MB" if limit >= 1024 * 1024 else f"{limit} bytes"


def _too_big(limit: int) -> str:
    return f"it is too big: over the size limit of {_size(limit)}, so it was not read"


def _decode(data: bytes) -> tuple[str, str] | None:
    """(text, encoding), or None for bytes that are no text."""
    text, encoding = "", ""
    if data.startswith(codecs.BOM_UTF8):
        try:
            text, encoding = data.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            return None
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            text, encoding = data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            return None
    elif b"\x00" in data:
        return None
    else:
        for encoding in ("utf-8", "cp1252", "latin-1"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    if len(CONTROLS.findall(text)) > max(2, len(text) // 100):
        return None
    return text, encoding


def _lines(text: str) -> Iterator[str]:
    """The lines of a text with their ends (\\n, \\r\\n or \\r), one by one: no list of a big file."""
    return iter(io.StringIO(text, newline=""))


# What the result says of one file.


@dataclass
class _Facts:
    kind: str
    encoding: str = ""
    rows: int = 0
    first: dt.date | None = None
    last: dt.date | None = None
    columns: list[str] = field(default_factory=list)
    has_header: bool = False
    presets: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def see(self, day: dt.date) -> None:
        self.first = day if self.first is None or day < self.first else self.first
        self.last = day if self.last is None or day > self.last else self.last

    def file(self, path: str) -> PeekFile:
        kind: Kind = READ_KINDS[self.kind] if self.kind in READ_KINDS else "unknown"
        lines = kind in ("csv", "ofx", "qif")
        dated = lines and self.rows > 0 and self.first is not None and self.last is not None
        columns = self.columns if self.has_header and kind == "csv" else []
        return PeekFile(path=path, kind=kind, encoding="" if kind == "pdf" else self.encoding,
                        rows=self.rows if lines else 0,
                        date_min=self.first.isoformat() if dated and self.first else "",
                        date_max=self.last.isoformat() if dated and self.last else "",
                        columns=columns, has_header=bool(columns),
                        suggested_presets=self.presets if kind == "csv" else [],
                        account_keys=self.keys if kind in ("ofx", "qif") else [],
                        notes=[n for n in (_safe(x) for x in self.notes) if n])


def _look(name: str, data: bytes) -> _Facts:
    """The facts of the bytes of a file whose name says `name`. Never raises."""
    kind = _kind_of(name)
    if kind in NEVER_OPENED:
        what = "A PDF" if kind == "pdf" else "An Excel file"
        return _Facts(kind, notes=[f"{what}: nothing of it was read. {DOCUMENT_ADVICE}."])
    if not data:
        return _Facts(kind, notes=["The file is empty: it has no lines."])
    if data.startswith(b"%PDF-"):
        return _Facts("pdf", notes=[f"This file is a PDF, though its name says {kind.upper()}. bookbot does not read "
                                    "lines from a PDF: download the statement as CSV, OFX or QIF."])
    decoded = _decode(data)
    if decoded is None:
        return _Facts("unknown", notes=[f"The file is not text (binary data), so it is not a {kind.upper()} export. "
                                        "Download it again from the bank."])
    text, encoding = decoded
    if not text.strip():
        return _Facts(kind, encoding, notes=["The file has only blank lines: it has no lines to read."])
    if WEB_PAGE.search(text[:4096]):
        return _Facts(kind, encoding, notes=["The file is a web page (HTML), not an export: the bank session may "
                                             "have ended before the download. Sign in and download it again."])
    try:
        if kind == "ofx":
            facts = _ofx(text)
        elif kind == "qif":
            facts = _qif(text)
        else:
            facts = _csv(text)
    except Exception:  # noqa: BLE001  (a file of a stranger: no error of a parser comes out, and none stops a scan)
        facts = _Facts(kind, notes=[f"The file cannot be read as {kind.upper()}."])
    facts.encoding = encoding
    if facts.last is not None and (facts.last - dt.date.today()).days > FUTURE_DAYS:
        facts.notes.append(f"FUTURE DATE: some days are more than {FUTURE_DAYS} days after today. An import leaves "
                           "those lines out: check the dates, and which of the day and the month comes first.")
    if encoding == "utf-16":
        facts.notes.append("The file is UTF-16 text (often an Excel export). " + (
            "The ofx connector reads UTF-8 or Windows-1252 files only: save it again as UTF-8." if kind == "ofx" else
            "The connector reads it only with `encoding: utf-16` in the step options; or save it again as UTF-8."))
    return facts


# CSV.

_PRESET_OPTIONS: dict[str, CsvOptions] = {}


def _preset_options(name: str) -> CsvOptions:
    if name not in _PRESET_OPTIONS:
        _PRESET_OPTIONS[name] = CsvOptions.model_validate({"files": ["peek"], "out": "peek/{year}.beancount",
                                                          "preset": name})
    return _PRESET_OPTIONS[name]


@dataclass
class _Trial:
    """What one preset of the csv connector makes of the first lines of a file."""

    preset: str
    header: list[str] | None  # The header row of the file for this preset. None: the file has no header row.
    at: int  # The line of the header row (or of the first row, with no header row).
    good: int
    bad: int
    marked: bool  # A quote mark is in the name of a column that the preset uses.

    @property
    def reads(self) -> bool:
        return self.good > 0 and self.bad < self.good


def _header_at(lines: list[str], opts: CsvOptions) -> int:
    """The line where the csv connector looks for the header (after a summary, for header_starts_with)."""
    return header_line(lines, opts) or 0 if opts.header_starts_with else 0


def _first_record(lines: list[str], at: int, delimiter: str) -> list[str] | None:
    try:
        return next((r for r in csv.reader(lines[at:], delimiter=delimiter) if any(c.strip() for c in r)), None)
    except csv.Error:
        return None


def _trial(lines: list[str], preset: str) -> _Trial | None:
    """What the csv connector reads with a preset in the first lines: None when they do not have its columns, or (for
    a preset of a file with no header row, wells-fargo) when the first row is not a line of that exact shape."""
    opts = _preset_options(preset)
    reader = CsvFile()
    reader.check_quotes = False  # The lines are a sample, cut anywhere: _quote_note checks the whole file.
    try:
        at = _header_at(lines, opts)
        first = _first_record(lines, at, opts.delimiter)
        if first is None:
            return None
        header: list[str] | None = first
        if opts.header:
            if [c.strip().casefold() for c in first] != [h.strip().casefold() for h in opts.header]:
                header = None  # No header row: the first row must be a line of the shape of the preset.
                if not _fixed_shape(first, opts) or _guess_header(lines, ",") is not None:
                    return None
        # The parts of CsvFile.normalize that find the rows and read each one, with no account map: the same
        # header search, the same column check, the same date and amount rules.
        rows = reader._rows("".join(lines), "peek", opts, Batch())
        marked = header is not None and not opts.header and DatedRow(opts).marked(header)
        if rows is None and marked:  # Its columns are there, but for a quote mark in a name: the import refuses it.
            plain = csv.writer(out := io.StringIO())
            plain.writerow([bare(c) for c in header or []])
            if reader._rows(out.getvalue(), "peek", opts, Batch()) is not None:
                return _Trial(preset, header, at, 0, 0, marked)
        if rows is None:
            return None
        good = bad = 0
        occurrences: dict = {}
        for _, day, row in rows:
            try:
                txn, _, _ = reader._line(row, day, opts, {}, occurrences)
            except (ValueError, ArithmeticError):
                bad += 1
                continue
            if txn is not None:
                good += 1
        return _Trial(preset, header, at, good, bad, marked)
    except Exception:  # noqa: BLE001  (csv.Error of a cell over the field limit, or any other: no read)
        return None


def _fixed_shape(row: list[str], opts: CsvOptions) -> bool:
    """True when a first row is a line of a preset with fixed columns: as many cells, a date and an amount."""
    if len(row) != len(opts.header):
        return False
    names = [h.casefold() for h in opts.header]
    cols = opts.columns
    try:
        parse_date(row[names.index(cols.date.casefold())], opts.date_format)
        return parse_amount(row[names.index(cols.amount.casefold())]) is not None
    except (ValueError, IndexError):
        return False


def _money_out(preset: str) -> str:
    """How a preset reads the sign of a lone amount column: negative, positive, or "" (debit and credit, or a
    direction column)."""
    p = PRESETS[preset]
    cols = p.get("columns", {})
    if "amount" not in cols or "direction" in cols:
        return ""
    return str(p.get("money_out", "negative"))


def _csv(text: str) -> _Facts:
    facts = _Facts("csv")
    lines = list(itertools.islice(_lines(text), SAMPLE_LINES))
    trials = [t for t in (_trial(lines, p) for p in sorted(PRESETS)) if t is not None]
    reading = [t for t in trials if t.reads]
    facts.presets = [t.preset for t in reading]
    best = max(reading, key=lambda t: t.good) if reading else None  # The first of equals: sorted by name.
    known = best or next((t for t in trials if t.header is not None), None)
    # More than one preset can know a file. One that misses a column for a quote mark in its name says so.
    quote, quote_at = _quote_note(text, next((t for t in trials if t.marked), known), lines)
    header: list[str] | None
    delimiter = ","
    if best is not None:
        header = best.header
        bad = _preset_count(text, best, facts)
        if bad:
            facts.notes.append(f"{bad} row(s) have no valid date or lack cells for the preset {best.preset}: the csv "
                               "connector leaves them out and says BAD ROWS.")
        if header is None:
            facts.notes.append(f"The file has no header row: the preset {best.preset} names its columns.")
        if len({s for s in map(_money_out, facts.presets) if s}) > 1:
            facts.notes.append("The suggested presets differ on whether spending is positive or negative: check one "
                               "line in the dry run before you choose.")
    else:
        matched = next((t for t in trials if t.header is not None), None)  # Its columns, but no row it reads.
        delimiter = "," if matched is not None else _delimiter(lines)
        header = matched.header if matched is not None else _guess_header(lines, delimiter)
        src = _lines(text)
        records = _records(itertools.islice(src, matched.at if matched else 0, MAX_LINES), delimiter)
        if header is not None:
            next(records, None)  # The header row.
        _count(records, facts)
        _cut(src, facts)
        if header is None:
            facts.notes.append("The file has no header row that bookbot can show (its first row may be a line): a step "
                               "gives the column names (`header`) and which column holds what (`columns`).")
        if facts.rows and not quote:  # With a quote problem, the rows are not what a preset sees.
            facts.notes.append("No preset of the csv connector reads this file: give `columns` (and `date_format`) in "
                               "the step options.")
        if delimiter != ",":
            name = {";": "semicolon", "\t": "tab", "|": "vertical bar"}.get(delimiter, "other")
            facts.notes.append(f"The cells are split by a {name}, not a comma: give `delimiter` in the step options.")
    if header is not None:
        header = _names_only(text, header, known.at if known else 0, delimiter, quote_at)
        facts.columns = _columns(header, facts.notes, _known_names(known.preset) if known is not None else None)
        facts.has_header = bool(facts.columns)
    if not facts.rows and facts.has_header:
        facts.notes.append("The file has a header row and no line.")
    if quote:
        facts.notes.insert(0, quote)
    return facts


def _names_only(text: str, header: list[str], at: int, delimiter: str, quote_at: int) -> list[str]:
    """The cells of the header record that are names for certain. One wrong quote mark can join the first row to a
    header, with each mark in its place. So a header record of several lines gives the names before the first line end
    only, and none when a quote problem is in it (quote_at: its line) or a later line of it has a day."""
    src = _lines(text)
    reader = csv.reader(itertools.islice(src, at, None), delimiter=delimiter)
    try:
        next(r for r in reader if any(c.strip() for c in r))
    except (csv.Error, StopIteration):
        return []
    lines = list(itertools.islice(_lines(text), at, at + reader.line_num))
    if at < quote_at <= at + len(lines) or len(lines) > 1 and any(
            _day(c.strip()) is not None for line in lines[1:] for c in line.replace('"', "").split(delimiter)):
        return []
    return list(itertools.takewhile(lambda c: "\n" not in c and "\r" not in c, header))


def _quote_note(text: str, trial: _Trial | None, lines: list[str]) -> tuple[str, int]:
    """The note for a file that the csv connector refuses with CSV QUOTE (the same test: csvfile.checked_rows), with
    the line and no text of the file. trial: the preset that knows its columns, if any. ("", 0): none."""
    at, header = 0, None
    is_row: RowTest
    if trial is not None:
        opts = _preset_options(trial.preset)
        at, header, delimiter, is_row = trial.at, opts.header or None, opts.delimiter, DatedRow(opts)
    else:
        delimiter, is_row = _delimiter(lines), _AnyDay()
    src = _lines(text)
    first = itertools.islice(src, at, MAX_LINES)
    try:
        for _ in checked_rows(first, delimiter, header, is_row, at):
            pass
    except QuoteProblem as e:
        # When the text was cut at MAX_LINES, its last cell may be open for that reason only: no finding.
        if next(first, None) is not None or next(src, None) is None:
            return f"CSV QUOTE: {quote_reason(e)}. The csv connector imports no line of this file.", e.line
    return "", 0


class _AnyDay:
    """The csvfile.RowTest of a file that no preset knows: one of its cells is a day, and no column is the amount."""

    def marked(self, names: list[str]) -> bool:
        return False  # Nobody knows which names the step will use.

    def day(self, cell: str) -> bool:
        return _day(cell) is not None

    def dated(self, names: list[str], cells: list[str]) -> bool:
        return any(map(self.day, cells))

    def booked(self, names: list[str], cells: list[str]) -> None:
        return None


def _known_names(preset: str) -> set[str]:
    """The header names that a preset knows, in lower case: its columns, its filters and its own header."""
    opts = _preset_options(preset)
    own = (n.strip().casefold() for n in (*opts.header, *opts.header_starts_with.split(opts.delimiter)))
    return used_names(opts) | {n for n in own if n}


def _preset_count(text: str, trial: _Trial, facts: _Facts) -> int:
    """Count the lines of the whole file with one preset in one pass: its header, its date column and formats, its
    skip_when and only_when. Set the rows and the days of facts; return the rows with no valid date."""
    opts = _preset_options(trial.preset)
    src = _lines(text)
    records = _records(itertools.islice(src, trial.at, MAX_LINES), opts.delimiter)
    names = next(records, []) if trial.header is not None else list(opts.header)
    col = {(n or "").strip().casefold(): i for i, n in enumerate(names)}
    date_i = col.get(opts.columns.date.casefold())
    decide = [col.get(c.casefold()) for c in (opts.columns.direction, opts.columns.pending) if c]
    days: dict[str, dt.date | None] = {}
    bad = 0

    def named(row: list[str], name: str) -> str:
        return _cell(row, col.get(name.casefold()))
    head = [h.strip().casefold() for h in opts.header]
    for n, row in enumerate(records):
        if trial.header is None and n == 0 and [c.strip().casefold() for c in row] == head:
            continue  # The file has the header row after all.
        try:
            if filtered(opts, functools.partial(named, row)):
                bad += len(row) < width_of(names)  # As the connector: a row that lacks cells is named.
                continue
        except ValueError:  # A quote mark in the cell of the filter.
            bad += 1
            continue
        if any('"' in _cell(row, i) for i in decide):  # `deb"it`: the connector does not guess the sign.
            bad += 1
            continue
        text_day = _cell(row, date_i)
        if text_day in days:
            day = days[text_day]
        else:
            day = _parse_or_none(text_day, opts.date_format)
            if len(days) < 50_000:  # The days of a file repeat: one parse for each text.
                days[text_day] = day
        if day is None:
            bad += 1
            continue
        facts.rows += 1
        facts.see(day)
    _cut(src, facts)
    return bad


def _cut(src: Iterator[str], facts: _Facts) -> None:
    """A note when the lines of a file go on after MAX_LINES: the rest was not counted."""
    if next(src, None) is not None:
        facts.notes.append(f"Only the first {MAX_LINES} lines of the file were read: the rest is not counted.")


def _cell(row: list[str], i: int | None) -> str:
    return row[i].strip() if i is not None and i < len(row) else ""


def _parse_or_none(text: str, formats: list[str]) -> dt.date | None:
    try:
        return parse_date(text, formats)
    except ValueError:
        return None


def _columns(header: list[str], notes: list[str], known: set[str] | None = None) -> list[str]:
    """The header names that may come out: cleaned, with no `<` or `>`, a name with five digits in a row or with the
    words of an instruction masked, each one cut, and all of them cut to MAX_COLUMNS names and MAX_HEADER_CHARS.
    known: the names of the preset that found the header. Any other name must be a label (_label), else it is masked."""
    out: list[str] = []
    changed = masked = cut = False
    total = 0
    for raw in header:
        name = _safe(raw.replace("<", " ").replace(">", " "), 10_000)
        changed = changed or name != " ".join(raw.split())
        if not name:
            continue
        odd = known is not None and raw.strip().casefold() not in known and not _label(name)
        if odd or LONG_NUMBER.search(name) or INSTRUCTION.search(name):
            name, masked = HIDDEN, True
        if len(name) > MAX_COLUMN_CHARS:
            name, cut = name[:MAX_COLUMN_CHARS].strip(), True
        if len(out) >= MAX_COLUMNS or total + len(name) > MAX_HEADER_CHARS:
            notes.append(f"The header has more names than are shown here (at most {MAX_COLUMNS} names and "
                         f"{MAX_HEADER_CHARS} characters).")
            break
        out.append(name)
        total += len(name)
    if changed:
        notes.append("Some header names had control, hidden or `<` `>` characters: they were taken out here.")
    if masked:
        notes.append("Some header names hold a number or the words of an instruction, or do not look like the name of "
                     f"a column: they are shown as \"{HIDDEN}\".")
    if cut:
        notes.append(f"Some header names are longer than {MAX_COLUMN_CHARS} characters: they were cut here.")
    return out


def _records(lines: Iterable[str], delimiter: str) -> Iterator[list[str]]:
    """The rows of CSV lines that have a cell that is not empty. Stop quietly at a CSV error (a cell over the field
    limit of the csv module)."""
    try:
        for row in csv.reader(lines, delimiter=delimiter):
            if any(c.strip() for c in row):
                yield row
    except csv.Error:
        return


def _delimiter(lines: list[str]) -> str:
    first = next((line for line in lines if line.strip()), "")
    if "," in first:
        return ","
    counts = {d: first.count(d) for d in (";", "\t", "|")}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] else ","


def _label(cell: str) -> bool:
    """True when a cell can be a column name: short, with a letter, of letters, single digits, spaces and a few
    signs. Never a number, a date, an amount, an address or a message."""
    c = cell.strip()
    if not c:
        return True  # An empty name (Venmo starts with one).
    if len(c) > MAX_LABEL_CHARS or TWO_DIGITS.search(c) or not any(ch.isalpha() for ch in c):
        return False
    if not all(unicodedata.category(ch)[0] in "LM" or ch.isdigit() or ch in LABEL_SIGNS for ch in c):
        return False
    try:
        return parse_amount(c) is None
    except ValueError:
        return True


def _data_like(cell: str) -> bool:
    """True when a cell is a date or an amount."""
    c = cell.strip()
    if not c or not any(ch.isdigit() for ch in c):
        return False
    if _day(c) is not None:
        return True
    try:
        return parse_amount(c) is not None
    except ValueError:
        return False


def _guess_header(lines: list[str], delimiter: str) -> list[str] | None:
    """The first row as column names, when no preset knows the file. Default deny: every cell must be a label
    (_label), the row has two names or more, and one of the next 10 rows has as many cells (or one more, empty) and a
    date or an amount. Else None: the file has no header row that may come out."""
    records = _records(lines, delimiter)
    first = next(records, None)
    if first is None or len([c for c in first if c.strip()]) < 2 or not all(_label(c) for c in first):
        return None
    width = len(first)
    for row in itertools.islice(records, 10):
        same = len(row) == width or (len(row) == width + 1 and not row[-1].strip())
        if same and any(_data_like(c) for c in row[:width]):
            return first
    return None


def _day(cell: str) -> dt.date | None:
    """The day of a cell of a date column (ISO, month first, or day.month.year), or None."""
    try:
        m = ISO_START.match(cell)
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        m = MONTH_FIRST.match(cell)
        if m:
            year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
            return dt.date(year, int(m[1]), int(m[2]))
        m = DAY_DOTS.match(cell)
        if m:
            return dt.date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None
    return None


def _count(records: Iterator[list[str]], facts: _Facts) -> None:
    """The data rows and the days of the date column of a file that no preset reads, in one pass. The date column is
    the column with the most dates, where at least half of the rows have one."""
    rows = 0
    columns: dict[int, list] = {}  # column -> [count, first, last]
    for row in records:
        rows += 1
        for i, cell in enumerate(row[:MAX_COLUMNS]):
            day = _day(cell) if cell[:1].isdigit() or cell[:1] == " " else None
            if day is not None:
                seen = columns.setdefault(i, [0, day, day])
                seen[0] += 1
                seen[1], seen[2] = min(seen[1], day), max(seen[2], day)
    facts.rows = rows
    best = max(sorted(columns), key=lambda i: columns[i][0], default=None)
    if best is not None and 2 * columns[best][0] >= rows:
        facts.see(columns[best][1])
        facts.see(columns[best][2])


# OFX: one pass over the tags, as bookbot.connectors.ofx parses them, with no tree.


@dataclass
class _Statement:
    card: bool
    depth: int  # Its place in the stack of open aggregates.
    acct_depth: int = -1  # The place of its BANKACCTFROM or CCACCTFROM (the first one), or -1.
    acct: dict[str, str] = field(default_factory=dict)  # ACCTID, ACCTTYPE: the first of each.
    currency: str | None = None
    rows: int = 0
    bad: int = 0
    repeats: int = 0
    first: dt.date | None = None
    last: dt.date | None = None
    seen: set = field(default_factory=set)


@dataclass
class _Line:
    depth: int
    fields: dict[str, str] = field(default_factory=dict)


def _ofx(text: str) -> _Facts:
    facts = _Facts("ofx")
    start = OFX_START.search(text)
    if start is None:
        facts.notes.append("The file is not an OFX file that the ofx connector reads (no <OFX> tag).")
        return facts
    stack: list[str] = []  # The open aggregates.
    st: _Statement | None = None
    line: _Line | None = None
    counts = {"statements": 0, "unread": 0, "odd": 0, "short": 0}
    line_counts = [0, 0]  # Lines with no valid date or amount, lines that are there twice.
    keys: list[str] = []
    error = invest = False

    def end(st_: _Statement) -> None:
        counts["statements"] += 1
        number = re.sub(r"\s+", "", st_.acct.get("ACCTID", ""))
        currency = ofx_format.currency_of(st_.currency or "")
        if st_.acct_depth < 0 or not number or not CURRENCY.match(currency):
            counts["unread"] += 1  # The ofx connector does not read this statement.
            return
        kind = ofx_format.account_kind(st_.card, st_.acct.get("ACCTTYPE", ""))  # As the connector makes the key.
        key = f"{kind}-{number[-4:]}"
        if not OFX_KEY.fullmatch(key) or len(key) > MAX_KEY_CHARS:
            counts["odd"] += 1
        elif key not in keys:
            keys.append(key)
            counts["short"] += len(number) <= 4
        facts.rows += st_.rows
        for day in (st_.first, st_.last):
            if day is not None:
                facts.see(day)
        line_counts[0] += st_.bad
        line_counts[1] += st_.repeats

    def end_line(st_: _Statement, ln: _Line) -> None:
        try:
            day = ofx_format.ofx_date(ln.fields.get("DTPOSTED", ""))
            amount = ofx_format.ofx_amount(ln.fields.get("TRNAMT", ""))
        except (ValueError, InvalidOperation, ArithmeticError):
            st_.bad += 1
            return
        fitid = ln.fields.get("FITID", "")
        if fitid:
            same = (fitid, day, amount, ln.fields.get("NAME", ""), ln.fields.get("MEMO", ""))
            if same in st_.seen:
                st_.repeats += 1  # The same line twice: the ofx connector takes it once.
                return
            st_.seen.add(same)
        st_.rows += 1
        st_.first = day if st_.first is None or day < st_.first else st_.first
        st_.last = day if st_.last is None or day > st_.last else st_.last

    def close(to: int) -> None:
        nonlocal st, line
        for i in range(len(stack) - 1, to - 1, -1):
            if line is not None and st is not None and i == line.depth:
                end_line(st, line)
                line = None
            if st is not None and i == st.depth:
                end(st)
                st = None
        del stack[to:]

    for m in ofx_format.TAG.finditer(text, start.start()):
        closing, name, value = m.group(1), m.group(2).upper(), m.group(3).strip()
        if closing:
            for i in range(len(stack) - 1, -1, -1):
                if stack[i] == name:
                    close(i)
                    break
            continue
        if not value and name not in ofx_format.LEAVES:  # An aggregate opens.
            if len(stack) >= ofx_format.MAX_DEPTH:
                facts.notes.append("The file is not an OFX file that the ofx connector reads (nested too deep).")
                return _Facts("ofx", notes=facts.notes)
            stack.append(name)
            depth = len(stack) - 1
            if name in OFX_STATEMENTS and st is None:  # A statement in a statement is part of the first one.
                st = _Statement(card=name == "CCSTMTRS", depth=depth)
            elif (st is not None and st.acct_depth < 0 and depth == st.depth + 1
                  and name == ("CCACCTFROM" if st.card else "BANKACCTFROM")):
                st.acct_depth = depth
            elif name == "STMTTRN" and st is not None and line is None:
                line = _Line(depth)
            elif name == "INVSTMTRS":
                invest = True
            continue
        parent = len(stack) - 1
        text_value = html.unescape(value) if value else ""
        if name == "CODE" and stack and stack[-1] == "STATUS" and text_value not in ("", "0"):
            error = True
        if st is None:
            continue
        if parent == st.acct_depth and name in ("ACCTID", "ACCTTYPE"):
            st.acct.setdefault(name, text_value)
        elif parent == st.depth and name == "CURDEF" and st.currency is None:
            st.currency = text_value
        elif line is not None and parent == line.depth and name in ("DTPOSTED", "TRNAMT", "FITID", "NAME", "MEMO"):
            line.fields.setdefault(name, text_value)
    close(0)
    facts.keys = sorted(keys)
    if counts["unread"]:
        facts.notes.append(f"{counts['unread']} statement(s) of the file cannot be read (no account number, or a "
                           "currency that is not valid).")
    if counts["odd"]:
        facts.notes.append(f"Skipped an unrecognized OFX account type in {counts['odd']} statement(s): its key is not "
                           "shown. The dry run names it in a NOT MAPPED alert.")
    if counts["short"]:
        facts.notes.append("An account number of the file has 4 characters or fewer, so its key shows all of it.")
    if line_counts[0] or line_counts[1]:
        facts.notes.append(f"{line_counts[0] + line_counts[1]} line(s) are not counted: no valid date or amount, or "
                           "a line that is in the file twice.")
    if error:
        facts.notes.append("The file holds an error status of the bank. Its message is not shown here.")
    if invest:
        facts.notes.append("The file has an investment statement: the ofx connector reads bank and card statements "
                           "only.")
    if not counts["statements"] and not invest:
        facts.notes.append("The file has no bank or card statement.")
    return facts


# QIF: one pass over the lines, as bookbot.connectors.qif parses them, with no list of records.


def _qif(text: str) -> _Facts:
    facts = _Facts("qif")
    mode = ""
    keys: list[str] = []
    dates: list[str] = []  # The D field of each line of a line list ("" for none).
    open_record = False
    day: str | None = None
    splits = 0
    invest = False

    def close() -> None:
        nonlocal open_record, day, splits
        if open_record and mode in qif_format.LINE_TYPES:
            dates.append(day or "")
        open_record, day, splits = False, None, 0

    for raw in _lines(text.lstrip("\ufeff")):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("!"):
            close()
            kind = line[1:].strip().split(":", 1)
            name = kind[0].strip().casefold()
            what = "".join(kind[1].split()).casefold() if len(kind) == 2 else ""
            if name in ("option", "clear"):
                continue  # A mark for Quicken: the list does not change.
            if name == "account":
                mode = "account"
            elif name == "type" and what in qif_format.LINE_TYPES:
                mode = what
                key = QIF_TYPES[qif_format.LINE_TYPES[what]]
                if key not in keys:
                    keys.append(key)
            else:
                mode = "skip"
                invest = invest or (name == "type" and what in qif_format.INVESTMENT_TYPES)
            continue
        if mode not in qif_format.LINE_TYPES:
            continue
        code = line[0]
        if code == "^":
            close()
            continue
        open_record = True
        if code == "S":
            splits += 1
            if splits > qif_format.MAX_SPLITS:
                facts.notes.append("The file cannot be read as QIF (a line has too many splits).")
                return _Facts("qif", notes=facts.notes)
        elif code == "D" and day is None:
            day = line[1:].strip()
    close()
    facts.keys = keys
    day_first = any((m := qif_format.DATE.fullmatch("".join(d.split()))) and int(m[1]) > 12 for d in dates)
    bad = 0
    for d in dates:
        parsed = _qif_day(d, day_first)
        if parsed is None:
            bad += 1
            continue
        facts.rows += 1
        facts.see(parsed)
    if day_first:
        facts.notes.append("Dates appear to be day-first (DD/MM/YYYY): here they are read that way. The qif "
                           "connector does not read the file unless the step gives `date_format: \"%d/%m/%Y\"`.")
    if bad:
        facts.notes.append(f"{bad} line(s) have no date that the qif connector reads: they are not counted.")
    if invest:
        facts.notes.append("The file has an investment list: the qif connector does not read it.")
    if not keys:
        facts.notes.append("The file has no list of bank or card lines (!Type:Bank, !Type:CCard, ...).")
    return facts


def _qif_day(text: str, day_first: bool) -> dt.date | None:
    """The day of a QIF date. day_first: a date of the form D/M/Y (the whole file writes the day first)."""
    try:
        if not day_first:
            return qif_format.qif_date(text)
        s = "".join(text.split())
        m = qif_format.DATE.fullmatch(s)
        if m is None:
            return qif_format.qif_date(text)  # ISO, or no date.
        if m[3] is not None:
            year = int(m[3]) + (2000 if len(m[3]) <= 2 else 0)
        else:
            year = int(m[4]) + ((2000 if int(m[4]) < 70 else 1900) if len(m[4]) == 2 else 0)
        return dt.date(year, int(m[2]), int(m[1]))
    except ValueError:
        return None


# The folder scan.


@dataclass
class _Scan:
    files: list[tuple[str, Path, os.stat_result]] = field(default_factory=list)  # (path from the root, real, stat)
    links: int = 0
    odd_names: int = 0
    stopped: bool = False


def _scan(root: Path, folder: Path, shown: str) -> _Scan:
    """The export files under a folder, sorted by path. Hidden names, links, and folders or files whose real path is
    out of the repo or hidden (a Windows junction) are skipped."""
    out = _Scan()
    todo: list[tuple[Path, str]] = [(folder, shown)]
    seen = 0
    while todo:
        here, rel = todo.pop()
        try:
            with os.scandir(here) as entries:
                items = sorted(entries, key=lambda e: e.name)
        except OSError:
            continue
        for entry in items:
            seen += 1
            if seen > MAX_SCAN_ENTRIES:
                out.stopped = True
                todo.clear()
                break
            if entry.name.startswith("."):
                continue
            path = f"{rel}/{entry.name}" if rel else entry.name
            try:
                if entry.is_symlink():
                    out.links += 1
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                if not is_dir and (not entry.is_file(follow_symlinks=False) or not _kind_of(entry.name)):
                    continue
                real = Path(entry.path).resolve(strict=True)
                if not _inside(root, real):
                    out.links += 1  # A junction, or another way out of the repo.
                    continue
                if is_dir:
                    todo.append((real, path))
                    continue
                st = os.stat(real)
            except (OSError, RuntimeError, ValueError):
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if not _safe_path(path):
                out.odd_names += 1
                continue
            out.files.append((path, real, st))
    out.files.sort(key=lambda f: f[0])
    return out


def _peek_file(path: str, real: Path, st: os.stat_result, named: bool) -> PeekFile:
    """One file. A file that is named and cannot be read is an OpError; in a scan it is a file with a note."""
    data = b""
    if _kind_of(path) not in NEVER_OPENED:
        try:
            data = _read(real, st)
        except _Unread as e:
            if named:
                raise OpError(f"connectors.peek: {path}: {e}") from None
            return _Facts(_kind_of(path), notes=[f"Not read: {e}."]).file(path)
    return _look(path, data).file(path)


def _summary(files: list[PeekFile], where: str, folder: bool) -> str:
    if folder and not files:
        return f"No export file (CSV, OFX, QFX, QBO, QIF, PDF or Excel) in {where}."
    if not folder:
        f = files[0]
        what = {"csv": "a CSV file", "ofx": "an OFX file", "qif": "a QIF file", "pdf": "a PDF",
                "unknown": "not a file that bookbot reads"}[f.kind]
        text = f"{f.path} is {what}"
        if f.kind in ("csv", "ofx", "qif"):
            text += f" with {f.rows} line(s)" + (f" from {f.date_min} to {f.date_max}" if f.date_min else "")
        if f.suggested_presets:
            text += f". Presets of the csv connector that read it: {', '.join(f.suggested_presets)}"
        elif f.kind == "csv" and f.rows:
            text += ". No preset of the csv connector reads it"
        if f.account_keys:
            text += f". {'Account keys' if f.kind == 'ofx' else 'List types'}: {', '.join(f.account_keys)}"
        return text + "."
    kinds: dict[str, int] = {}
    for f in files:
        kinds[f.kind] = kinds.get(f.kind, 0) + 1
    parts = ", ".join(f"{n} {k.upper() if k != 'unknown' else 'unknown'}" for k, n in sorted(kinds.items()))
    return f"{len(files)} export file(s) in {where} ({parts}), {sum(f.rows for f in files)} line(s) in all."


def scan_folder(root: Path, real: Path, rel: str) -> tuple[list[PeekFile], list[str]]:
    """The files of a folder scan, with their paths as they are on the disk, and the warnings of the scan. rel: the
    folder from the root ("" the root). inbox.status screens the names (shown_name) before they come out."""
    scan = _scan(root, real, rel)
    budget, used, over = MAX_SCAN_BYTES, 0, 0  # Read at each call.
    files: list[PeekFile] = []
    for path, file, fst in scan.files[:MAX_FILES]:
        if _kind_of(path) not in NEVER_OPENED and used + fst.st_size > budget:
            over += 1
            files.append(_Facts(_kind_of(path), notes=[
                f"Not read: the scan already read {_size(budget)}, its limit. Name this file to read it."]
            ).file(path))
            continue
        used += fst.st_size if _kind_of(path) not in NEVER_OPENED else 0
        files.append(_peek_file(path, file, fst, named=False))
    warnings = []
    if len(scan.files) > MAX_FILES:
        warnings.append(f"The folder has {len(scan.files)} export files: only the first {MAX_FILES} (by path) are "
                        f"shown here, and {len(scan.files) - MAX_FILES} more are not. Name a smaller folder or one "
                        "file to see the rest.")
    if over:
        warnings.append(f"{over} file(s) were not read: a folder scan reads at most {_size(budget)} in all. Name a "
                        "file to read it.")
    if scan.stopped:
        warnings.append(f"The scan stopped after {MAX_SCAN_ENTRIES} folder entries: name a smaller folder.")
    if scan.links:
        warnings.append(f"{scan.links} link(s) were left out: a folder scan does not follow links. Name the file "
                        "to read it.")
    if scan.odd_names:
        warnings.append(f"{scan.odd_names} file(s) have a name that is too long or has characters that are not "
                        "allowed: they were left out.")
    return files, warnings


@op("connectors.peek", PeekIn, PeekOut, writes=False, ui="Inspect export file", surfaces=ALL_SURFACES)
def peek(inp: PeekIn) -> PeekOut:
    """Look at a bank export file, or a folder of them, and say what each one is without showing any of its lines.

    For a CSV, OFX, QFX, QBO or QIF file (a PDF or an Excel file is only named): its kind, its header names, the
    number of its lines, their first and last day, the csv presets that read it, and the account keys of an OFX file
    or the list types of a QIF file. It never shows a line of a file (no payee, memo, amount or account number of a
    line), and it reads files of the repo only (no hidden file, no link out of the repo, no file that is not a bank
    export). File names come out as they are: a name that holds an account number comes out whole. It writes
    nothing."""
    root = _root(inp.root)
    parts = _parts(inp.path)
    where = "/".join(parts) or "."
    real, st = _target(root, parts)
    if stat.S_ISDIR(st.st_mode):
        files, warnings = scan_folder(root, real, "/".join(parts))
        return PeekOut(ok=True, files=files, summary=_safe(_summary(files, where, True)),
                       warnings=[_safe(w) for w in warnings])
    if not stat.S_ISREG(st.st_mode):
        raise OpError(f"connectors.peek: {where} is not a regular file or a folder (a named pipe or a device). It is "
                      "not read")
    if not parts or not _kind_of(parts[-1]) or not _kind_of(real.name):
        raise OpError(f"connectors.peek: {where} is not a bank export file. It reads files whose name ends in .csv, "
                      ".ofx, .qfx, .qbo or .qif only (and names a .pdf, .xlsx or .xls)")
    f = _peek_file(where, real, st, named=True)
    return PeekOut(ok=True, files=[f], summary=_safe(_summary([f], where, False)))
