"""CSV files: lines from a CSV export of a bank, a card or an app (Rocket Money, Venmo, YNAB...). No network.

The step options say which column holds what (`columns`), or name a preset. A person drops the export in a folder (the
`files` globs), and each run reads every file that matches. A line that the book has is skipped by its import-id, so a
file can stay in the folder, and two exports can overlap.

  options:
    files: ["data/inbox/card/*.csv"]
    preset: ""                       # a name of PRESETS (apple-card, venmo, ynab, ...) | "" (give columns)
    columns: {date: Date, amount: Amount, description: Description}
    date_format: "%m/%d/%Y"
    money_out: negative              # the sign of money out in the amount column
    accounts: {default: {account: Liabilities:Card}}

The import-id is `csv:<account>/<id>`. <account> is the value of the account column, or `account_ref` (default
"default") when the file has no account column. <id> is the id column of the file, or else `sha256:` and 16 hex
digits of the date, the amount cells and the description. The n-th line with the same id in one file gets "-n" (n of 2
or more): three equal charges on one day stay three, and the same three in a second export are the same three. The
files of one run are merged by id, as in the ofx connector: a line that two files hold is taken once. So two exports
that overlap give each line once, also when they come in the same run.

A category column and a `categories` map suggest the other account (`extra["to"]`). A rule of the step wins over it.
The file text is saved in the snapshot (mode 0600, not in git), so a replay needs no file.

A file with lines before its header (a bank summary, a statement title) names the header by its start
(`header_starts_with`): the lines before the first line that starts with it are left out, however many there are. A
file with no header row gives its column names (`header`). `only_when` keeps the rows whose cell is one of the values
(a status of "Completed"); `skip_when` leaves rows out. In both, the value "" stands for an empty cell.

A quote mark that opens a cell and is never closed takes the rows after it into that cell, and the csv module of Python
says nothing. So the quote marks of each row are checked (checked_rows), and a file with one out of place is refused as
a whole, with a CSV QUOTE alert that names the line. A memo of several lines is still read.
"""

from __future__ import annotations

import csv
import datetime as dt
import fnmatch
import glob
import hashlib
import io
import itertools
import re
from collections.abc import Callable, Iterable, Iterator
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bookbot.connectors import (
    ACCOUNT,
    CURRENCY,
    BalanceObs,
    Batch,
    FetchContext,
    ImportedTxn,
    PostingOptions,
    Snapshot,
    clean_text,
)
from bookbot.connectors.identity import LEGACY, for_account, identity_text, is_ignored, legacy_id, line_id

# Presets: the columns of an app export. A key of the step options wins over the preset.
PRESETS: dict[str, dict[str, Any]] = {
    # Rocket Money, Settings > Transactions > Export. Positive amounts are money out.
    "rocket-money": {
        "columns": {"date": "Date", "amount": "Amount", "description": ["Description"],
                    "payee": ["Custom Name", "Name"], "account": ["Institution Name", "Account Name"],
                    "category": "Category"},
        "date_format": ["%Y-%m-%d", "%m/%d/%Y"],
        "money_out": "positive",
    },
    # Mint, Transactions > Export. The amount has no sign: "Transaction Type" says debit or credit.
    "mint": {
        "columns": {"date": "Date", "amount": "Amount", "description": ["Original Description", "Description"],
                    "payee": ["Description"], "account": ["Account Name"], "category": "Category",
                    "direction": "Transaction Type"},
        "date_format": ["%m/%d/%Y", "%Y-%m-%d"],
        "out_values": ["debit"],
    },
    # The presets below follow the column layout that each service exports today. A service can change its export:
    # a file whose columns differ gives a CSV COLUMNS alert, never a wrong line. Check one export before you rely on it.
    #
    # US banks and cards.
    # Apple Card, Wallet > Card Balance > a statement > Export Transactions (CSV). Purchases are positive.
    "apple-card": {
        "columns": {"date": "Transaction Date", "amount": "Amount (USD)", "description": ["Description"],
                    "payee": ["Merchant"], "category": "Category"},
        "date_format": ["%m/%d/%Y", "%Y-%m-%d"],
        "money_out": "positive",
    },
    # Chase credit card, Account activity > Download (CSV). Purchases are negative.
    "chase-card": {
        "columns": {"date": "Transaction Date", "amount": "Amount", "description": ["Description"],
                    "category": "Category"},
        "date_format": ["%m/%d/%Y"],
        "money_out": "negative",
    },
    # Chase checking or savings, Account activity > Download (CSV). Money out is negative; Balance is after the line.
    "chase-bank": {
        "columns": {"date": "Posting Date", "amount": "Amount", "description": ["Description"], "balance": "Balance"},
        "date_format": ["%m/%d/%Y"],
        "money_out": "negative",
    },
    # Bank of America checking or savings, Download transactions (Microsoft Excel format, a CSV). A summary comes
    # before the header; the first row ("Beginning balance as of ...") has no amount and is left out.
    "bofa": {
        "columns": {"date": "Date", "amount": "Amount", "description": ["Description"], "balance": "Running Bal."},
        "header_starts_with": "Date,Description,Amount",
        "date_format": ["%m/%d/%Y"],
        "money_out": "negative",
        "skip_when": {"Amount": [""]},
    },
    # Capital One credit card, Download transactions (CSV). Separate Debit (a purchase) and Credit (a payment) columns.
    "capital-one": {
        "columns": {"date": "Transaction Date", "debit": "Debit", "credit": "Credit", "description": ["Description"],
                    "category": "Category"},
        "date_format": ["%Y-%m-%d", "%m/%d/%Y"],
    },
    # American Express, Statements & Activity > Download (CSV). Purchases are positive, payments negative.
    "amex": {
        "columns": {"date": "Date", "amount": "Amount", "description": ["Description"], "category": "Category"},
        "date_format": ["%m/%d/%Y"],
        "money_out": "positive",
    },
    # Citi, Download transactions (CSV). Separate Debit and Credit columns; Status "Pending" is a pending line.
    "citi": {
        "columns": {"date": "Date", "debit": "Debit", "credit": "Credit", "description": ["Description"],
                    "pending": "Status"},
        "date_format": ["%m/%d/%Y"],
        "pending_values": ["pending"],
    },
    # Wells Fargo, Download account activity (Comma delimited). The file has no header row: five columns, the
    # amount signed (money out negative). A file that does start with this header row is read the same way.
    "wells-fargo": {
        "columns": {"date": "Date", "amount": "Amount", "description": ["Description"]},
        "header": ["Date", "Amount", "Star", "Check Number", "Description"],
        "date_format": ["%m/%d/%Y"],
        "money_out": "negative",
    },
    # Discover card, Activity > Export (CSV). Purchases are positive, payments and credits negative.
    "discover": {
        "columns": {"date": "Trans. Date", "amount": "Amount", "description": ["Description"], "category": "Category"},
        "date_format": ["%m/%d/%Y"],
        "money_out": "positive",
    },
    # Payment apps.
    # Venmo, Statements > Download CSV. A title and a heading come before the header; the amounts look like
    # "+ $25.00" and "- $12.50". The rows of the beginning and the ending balance (no ID) and pending, failed or
    # cancelled rows are left out; a transfer to a bank ("Issued") is a line. A payment funded by a card or a bank
    # does not change the Venmo balance: see the docs.
    "venmo": {
        "columns": {"date": "Datetime", "amount": "Amount (total)", "description": ["Note", "Type"], "id": "ID"},
        "header_starts_with": "ID,Datetime",
        "date_format": ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y"],
        "money_out": "negative",
        "skip_when": {"ID": [""], "Status": ["Pending", "Failed", "Cancelled", "Canceled"]},
    },
    # PayPal, Activity > Download (CSV). Net is the money that moved, after the fee. Only completed rows are lines,
    # and a row whose Balance Impact is "Memo" (an authorization or a hold, which the payment counts again) is not.
    "paypal": {
        "columns": {"date": "Date", "amount": "Net", "description": ["Type"], "payee": ["Name"],
                    "id": "Transaction ID", "currency": "Currency"},
        "date_format": ["%m/%d/%Y", "%Y-%m-%d"],
        "money_out": "negative",
        "only_when": {"Status": ["Completed"]},
        "skip_when": {"Balance Impact": ["Memo"]},
    },
    # Budgeting apps (a move to bookbot, with the history).
    # Monarch Money, Transactions > Export. Expenses are negative.
    "monarch": {
        "columns": {"date": "Date", "amount": "Amount", "description": ["Original Statement", "Merchant"],
                    "payee": ["Merchant"], "account": ["Account"], "category": "Category"},
        "date_format": ["%Y-%m-%d", "%m/%d/%Y"],
        "money_out": "negative",
    },
    # YNAB, Export plan (the register CSV). Separate Outflow and Inflow columns, with a currency sign ("$12.50").
    "ynab": {
        "columns": {"date": "Date", "debit": "Outflow", "credit": "Inflow", "description": ["Memo", "Payee"],
                    "payee": ["Payee"], "account": ["Account"], "category": "Category Group/Category"},
        "date_format": ["%m/%d/%Y", "%Y-%m-%d"],  # A plan with day-first dates gives date_format: "%d/%m/%Y".
    },
    # Copilot Money, Transactions > Export. Expenses are positive; the status "pending" is a pending line.
    "copilot": {
        "columns": {"date": "date", "amount": "amount", "description": ["name"], "payee": ["name"],
                    "account": ["account"], "category": "category", "pending": "status"},
        "date_format": ["%Y-%m-%d", "%m/%d/%Y"],
        "money_out": "positive",
        "pending_values": ["pending"],
    },
}


class Columns(BaseModel):
    """The header names of the columns. A list: the first column with a value (payee, description), or all values
    joined with " - " (account)."""

    model_config = ConfigDict(extra="forbid")
    date: str
    amount: str = ""  # One signed amount. Or debit and credit.
    debit: str = ""  # Money out, as a positive number.
    credit: str = ""  # Money in, as a positive number.
    direction: str = ""  # A column that says in or out (see out_values). The amount then has no sign.
    description: list[str] = Field(default_factory=list)
    payee: list[str] = Field(default_factory=list)
    id: str = ""  # A line id of the service. Empty: a hash of the line.
    account: list[str] = Field(default_factory=list)  # Empty: every line is of `account_ref`.
    currency: str = ""
    balance: str = ""  # The balance after the line.
    category: str = ""
    pending: str = ""  # A column whose value is one of pending_values for a pending line.

    @field_validator("description", "payee", "account", mode="before")
    @classmethod
    def _list(cls, v):
        return [v] if isinstance(v, str) else v

    @model_validator(mode="after")
    def _amount(self):
        if not self.amount and not (self.debit or self.credit):
            raise ValueError("give `amount`, or `debit` and `credit`")
        if self.amount and (self.debit or self.credit):
            raise ValueError("give `amount` or `debit` and `credit`, not both")
        if self.direction and not self.amount:
            raise ValueError("`direction` needs `amount`")
        if not self.description and not self.payee:
            raise ValueError("give `description` (or `payee`)")
        return self


class Options(PostingOptions):
    files: list[str]  # Globs, from the repo root (or absolute, or with ~).
    preset: str = ""  # A name of PRESETS, or "".
    columns: Columns
    date_format: list[str] = Field(default_factory=lambda: ["%Y-%m-%d"])  # Tried in order.
    money_out: Literal["negative", "positive"] = "negative"
    out_values: list[str] = Field(default_factory=lambda: ["debit"])  # Values of the direction column for money out.
    pending_values: list[str] = Field(default_factory=lambda: ["pending"])
    decimal_comma: bool = False  # True: "1.234,56".
    delimiter: str = Field(default=",", min_length=1, max_length=1)
    encoding: str = "utf-8-sig"
    skip_lines: int = Field(default=0, ge=0)  # Lines before the header.
    # Text at the start of the header line: the lines before it are left out (a summary of the bank). The text is
    # compared with no case, after the delimiters and spaces at the start of the line. Empty: the header is the first
    # line (after skip_lines).
    header_starts_with: str = Field(default="", max_length=200)
    header: list[str] = Field(default_factory=list)  # The column names of a file with no header row.
    # Column -> values that leave the line out. "*": any value. "": an empty cell.
    skip_when: dict[str, list[str]] = Field(default_factory=dict)
    # Column -> values: a row whose cell is none of them is left out (only "Completed" rows). "": an empty cell.
    only_when: dict[str, list[str]] = Field(default_factory=dict)
    currency: str = "USD"
    account_ref: str = "default"  # The account of every line when the file has no account column.
    categories: dict[str, str] = Field(default_factory=dict)  # Category -> book account.
    since: dt.date | None = None  # Leave out the lines before this day (for example, before another feed starts).
    until: dt.date | None = None  # Leave out the lines after this day.
    max_file_mb: int = Field(default=20, ge=1, le=200)
    raw_keep_days: int = Field(default=90, ge=1)

    @model_validator(mode="before")
    @classmethod
    def _preset(cls, data: Any) -> Any:
        if not isinstance(data, dict) or not data.get("preset"):
            return data
        preset = PRESETS.get(data["preset"])
        if preset is None:
            return data  # _preset_name gives the error.
        out = {**preset, **data}
        out["columns"] = {**preset.get("columns", {}), **(data.get("columns") or {})}
        return out

    @field_validator("preset")
    @classmethod
    def _preset_name(cls, v: str) -> str:
        if v and v not in PRESETS:
            raise ValueError(f"no preset {clean_text(v, 40)!r}. Presets: {', '.join(sorted(PRESETS))}. Or leave "
                             "`preset` out and give `columns`")
        return v

    @field_validator("date_format", "out_values", "pending_values", mode="before")
    @classmethod
    def _list(cls, v):
        return [v] if isinstance(v, str) else v

    @field_validator("categories")
    @classmethod
    def _categories(cls, v: dict[str, str]) -> dict[str, str]:
        for name, account in v.items():
            if not ACCOUNT.fullmatch(account):
                raise ValueError(f"category {name!r}: {account!r} is not a Beancount account name")
        return v

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        if not CURRENCY.fullmatch(v):
            raise ValueError(f"{v!r} is not a Beancount currency")
        return v


# Reading the files. The OFX connector uses this too.


def find_files(root: Path, patterns: list[str]) -> list[Path]:
    """The files that match the globs, sorted, each one once."""
    found: set[Path] = set()
    for pattern in patterns:
        base = Path(pattern).expanduser()
        full = base if base.is_absolute() else Path(root) / base
        found |= {Path(p) for p in glob.glob(str(full), recursive=True) if Path(p).is_file()}
    return sorted(found)


def read_files(ctx: FetchContext, name: str, patterns: list[str], max_mb: int, encoding: str) -> Snapshot:
    """A snapshot with the text of each file: {"what": "file", "params": {"name", "sha256"}, "body": text}."""
    now = ctx.now or dt.datetime.now().astimezone()
    snap = Snapshot(connector=name, step=ctx.step, fetched_at=now.isoformat(timespec="seconds"),
                    start=str(ctx.today - dt.timedelta(days=max(1, ctx.days))), days=ctx.days)
    for path in find_files(ctx.root, patterns):
        rel = _rel(path, ctx.root)
        limit = max_mb * 1024 * 1024
        if path.stat().st_size > limit:  # Before the read: a huge file never comes into memory.
            snap.alerts.append(f"FILE TOO BIG: {rel} is over {max_mb} MB. It was not read.")
            continue
        with path.open("rb") as f:
            raw = f.read(limit + 1)  # At most one byte more: a file that grew after the stat.
        if len(raw) > limit:
            snap.alerts.append(f"FILE TOO BIG: {rel} is over {max_mb} MB. It was not read.")
            continue
        if raw.startswith(DOCUMENT_STARTS):  # A PDF or an Excel file, whatever its name says.
            snap.alerts.append(document_alert(_rel(path.parent, ctx.root), [path.name]))
            continue
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            text = raw.decode("cp1252", "replace")
        snap.responses.append({"what": "file", "params": {"name": rel, "sha256": hashlib.sha256(raw).hexdigest()},
                               "status": 200, "body": text})
    if not snap.responses:
        snap.skipped = True  # Nothing to read: an empty inbox is normal.
    snap.alerts += unread_files(ctx.root, patterns, read_nothing=not snap.responses)
    snap.alerts += unread_documents(ctx.root, patterns)
    return snap


MAGIC = re.compile(r"[*?[]")
SHOWN = 10  # Names in one NOT READ alert.
INBOX = "inbox"  # The folder of the exports in a starter repo: a folder in it for each bank.
DOCUMENTS = frozenset({".pdf", ".xlsx", ".xls"})  # What a person downloads by mistake: no connector reads them.
EXPORTS = frozenset({".csv", ".ofx", ".qfx", ".qbo", ".qif"})
DOCUMENT_STARTS = (b"%PDF-", b"PK\x03\x04", b"\xd0\xcf\x11\xe0")  # PDF, Excel (.xlsx is a zip), old Excel.
DOCUMENT_ADVICE = ("bookbot does not read PDF or Excel files. Download the same days from the bank as a CSV file (or "
                   "OFX, QFX or QIF), into the folder of that bank")


def step_globs(root: Path, own: list[str]) -> list[str]:
    """The file globs of every step of sources.yaml, and `own` (those of this step)."""
    try:
        raw = yaml.safe_load((Path(root) / "sources.yaml").read_text(encoding="utf-8"))
        steps = raw.get("steps") if isinstance(raw, dict) else None
        found = [f for s in steps or [] if isinstance(s, dict) and isinstance(s.get("options"), dict)
                 for f in s["options"].get("files") or [] if isinstance(f, str)]
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        found = []  # No sources file here (a test, a replay), or one that the loader of the pipeline refuses.
    return list(dict.fromkeys([*own, *found]))


def _full(root: Path, pattern: str) -> Path:
    base = Path(pattern).expanduser()
    return base if base.is_absolute() else Path(root) / base


def document_alert(folder: str, names: list[str]) -> str:
    """The alert for PDF and Excel files of one folder. Its text is the same for each step, so a run says it once."""
    return f"NOT READ: {', '.join(f'{folder}/{n}' for n in names)}: {DOCUMENT_ADVICE}."


def unread_documents(root: Path, patterns: list[str]) -> list[str]:
    """NOT READ alerts for the files that a person put in the inbox and no step can read, also when the step found its
    own files: each PDF and Excel file in a folder of the repo that a step reads, and each bank file directly in
    inbox/, where no step looks. A file that a glob of any step matches is not one of them. The text depends on the
    folder and not on the step, so a run with many steps says it once. Each file is named, SHOWN in one alert."""
    root = Path(root).resolve()
    globs = [_full(root, g) for g in step_globs(root, patterns)]
    taken = {Path(p).resolve() for g in globs for p in glob.glob(str(g), recursive=True)}
    top = [g.name for g in globs if g.parent.resolve() == root / INBOX]
    folders: set[Path] = set()
    for pattern in patterns:
        parent = _full(root, pattern).parent
        for found in glob.glob(str(parent), recursive=True) if MAGIC.search(str(parent)) else [str(parent)]:
            folder = Path(found).resolve()
            if folder.is_dir() and folder != root and folder.is_relative_to(root):  # Never the Downloads folder.
                folders.add(folder)
    alerts = []

    def files(folder: Path, kinds: frozenset[str]) -> list[str]:
        return sorted(p.name for p in folder.iterdir() if p.suffix.casefold() in kinds and p.is_file()
                      and not p.name.startswith((".", "~$")) and p.resolve() not in taken)

    for folder in sorted(folders | {root / INBOX}):
        if not folder.is_dir():
            continue
        names = files(folder, DOCUMENTS)
        alerts += [document_alert(_rel(folder, root), names[i:i + SHOWN]) for i in range(0, len(names), SHOWN)]
    if (root / INBOX).is_dir():
        names = [n for n in files(root / INBOX, EXPORTS) if _other_case(n, top) is None]  # unread_files names those.
        alerts += [f"NOT READ: {', '.join(f'{INBOX}/{n}' for n in names[i:i + SHOWN])}: directly in {INBOX}/, and no "
                   f"step reads it there. Move it into the folder of its bank (for example {INBOX}/card/)."
                   for i in range(0, len(names), SHOWN)]
    return alerts


def unread_files(root: Path, patterns: list[str], read_nothing: bool = False) -> list[str]:
    """A NOT READ alert for each folder of a glob that has a file that no glob matches. A file whose name matches a
    glob in another case (STATEMENT.CSV for *.csv) is always named: that is a mistake, not another file (on Windows
    the glob reads it, so it is not named there). Any other file is named only when the step read nothing
    (read_nothing), so that "0 new" is never silent; a folder that other steps share stays quiet when this step found
    its files. A file of another step is never named, and the globs of all the steps that read the folder are in the
    text. Dot files are left out, and so are the files of unread_documents. Only globs whose last part
    is the only part with a wildcard are looked at (not `**`)."""
    mine = _folders(root, patterns)
    every = _folders(root, step_globs(root, patterns))
    alerts = []
    for folder in sorted(mine):
        names = every[folder]
        if not folder.is_dir():
            continue
        found = []
        for path in sorted(folder.iterdir()):
            if path.name.startswith(".") or not path.is_file():
                continue
            if any(fnmatch.fnmatch(path.name, n) for n in names):  # As glob does: on Windows any case matches.
                continue
            case = _other_case(path.name, names)
            if case is not None:
                stem, dot, ext = case.rpartition(".")
                same_ext = dot and path.suffix[1:].casefold() == ext.casefold() and not MAGIC.search(ext)
                glob_ = _rel(folder, root) + "/" + (f"{stem}.{path.suffix[1:]}" if same_ext else path.name)
                found.append(f"{path.name} (the case of its name differs from {case}: add \"{glob_}\" to files)")
            elif read_nothing and not _has_own_alert(path, root):
                found.append(path.name)
        if found:
            rel = _rel(folder, root)
            shown = ", ".join(found[:SHOWN]) + (f", and {len(found) - SHOWN} more" if len(found) > SHOWN else "")
            alerts.append(f"NOT READ: {rel}/ has {len(found)} file(s) that `files` does not match "
                          f"({', '.join(rel + '/' + n for n in names)}), so they were not read: {shown}.")
    return alerts


def _folders(root: Path, patterns: list[str]) -> dict[Path, list[str]]:
    """Folder -> the names with a wildcard that the globs look for in it."""
    folders: dict[Path, list[str]] = {}
    for pattern in patterns:
        full = _full(root, pattern)
        if MAGIC.search(str(full.parent)) or not MAGIC.search(full.name):
            continue
        folders.setdefault(full.parent, []).append(full.name)
    return folders


def _other_case(name: str, names: Iterable[str]) -> str | None:
    """The glob that a file name matches only in another case, or None."""
    return next((n for n in names if fnmatch.fnmatchcase(name.casefold(), n.casefold())), None)


def _has_own_alert(path: Path, root: Path) -> bool:
    """True for a file that unread_documents names: a PDF or an Excel file, or a bank file directly in inbox/."""
    kind = path.suffix.casefold()
    folder = path.parent.resolve()
    if kind in DOCUMENTS:
        return folder != Path(root).resolve() and folder.is_relative_to(Path(root).resolve())
    return kind in EXPORTS and folder == Path(root).resolve() / INBOX


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return path.name


# Values.


# A number after its sign, currency sign and spaces are gone. Grouping must be in threes: "-12,50" is not 1250, and
# "1.234,56" is not a number unless decimal_comma says so. No exponent ("1e5"), and no letters ("12.00 CR").
POINT_NUMBER = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?|\.[0-9]+")
COMMA_NUMBER = re.compile(r"[0-9]{1,3}(?:\.[0-9]{3})+(?:,[0-9]+)?|[0-9]+(?:,[0-9]+)?|,[0-9]+")
MONEY_SIGNS = re.compile(r"[\s$€£¥]")


def parse_amount(text: str, decimal_comma: bool = False) -> Decimal | None:
    """A number of a CSV cell: "1,234.56", "$-5.00", "- $12.50", "(12.00)", "12.00-"; with decimal_comma "1.234,56".
    None for an empty cell. Raise ValueError for anything else: letters, an exponent, or a grouping that is not in
    threes (a comma decimal in a file that the step reads with a point is refused, not read as a number 100 times
    too big)."""
    s = MONEY_SIGNS.sub("", (text or "").replace("−", "-"))
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    if s.endswith("-") and len(s) > 1:
        neg, s = not neg, s[:-1]
    if s[:1] in ("+", "-"):
        neg, s = neg != (s[0] == "-"), s[1:]
    if not (COMMA_NUMBER if decimal_comma else POINT_NUMBER).fullmatch(s):
        raise ValueError("not a number")
    s = s.replace(".", "").replace(",", ".") if decimal_comma else s.replace(",", "")
    try:
        n = Decimal(s)
    except InvalidOperation:
        raise ValueError("not a number") from None
    return -n if neg else n


def parse_date(text: str, formats: list[str]) -> dt.date:
    s = (text or "").strip()
    for f in formats:
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            continue
    raise ValueError(f"no date format matches {clean_text(s, 20)!r}")


def canon(n: Decimal) -> str:
    return format(n.normalize(), "f")


# The connector.

_Options = Options  # The class attribute CsvFile.Options shadows the name in the annotations of its methods.


class CsvFile:
    name = "csv"
    source = "csv"
    needs_secret = False
    offline = True  # It reads local files only: a dry run of pipeline.execute previews it.
    Options = Options
    check_quotes = True  # False (connectors.peek): the text is only the start of a file, so it can end in a cell.

    def fetch(self, ctx: FetchContext) -> Snapshot:
        opts = ctx.options
        return read_files(ctx, self.name, opts.files, opts.max_file_mb, opts.encoding)

    def normalize(self, snap: Snapshot, opts: _Options) -> Batch:
        """The records of a snapshot. Pure."""
        batch = Batch(alerts=list(snap.alerts), skipped=snap.skipped)
        balances: dict[str, tuple[dt.date, int, Decimal, str]] = {}  # ref -> (day, file number, balance, currency)
        unmapped: dict[str, int] = {}  # Account -> rows not read.
        cats = {k.casefold(): v for k, v in opts.categories.items()}
        first_day: dt.date | None = None
        taken: set[str] = set()  # The ids of the files before: a line in two files (two exports that overlap).
        for number, r in enumerate(snap.responses):
            if r.get("what") != "file" or not isinstance(r.get("body"), str):
                continue
            name = str((r.get("params") or {}).get("name") or "?")
            rows = self._rows(r["body"], name, opts, batch)
            if rows is None:
                continue
            descending = len(rows) > 1 and rows[0][1] > rows[-1][1]
            occurrences: dict[tuple[str, str], int] = {}
            bad: list[int] = []
            newest: dict[str, tuple[dt.date, Decimal, str]] = {}  # ref -> the balance after its newest line
            day_sum: dict[tuple[str, dt.date], Decimal] = {}
            for line, day, row in (reversed(rows) if descending else rows):
                try:
                    txn, balance, own_currency = self._line(row, day, opts, cats, occurrences)
                except ValueError:
                    bad.append(line)
                    continue
                if txn is None:  # skip_when or only_when. A row that lacks cells is no reason to be silent.
                    if getattr(row, "whole", True):
                        batch.counts["left_out"] = batch.counts.get("left_out", 0) + 1
                    else:
                        bad.append(line)
                    continue
                if (opts.since and day < opts.since) or (opts.until and day > opts.until):
                    batch.counts["outside"] = batch.counts.get("outside", 0) + 1
                    continue
                ref = txn.account_ref
                if not txn.pending:
                    batch.seen |= {txn.import_id, legacy_id(txn.extra.get(LEGACY, txn.import_id))}
                    first_day = min(first_day or day, day)
                if is_ignored(opts.ignore_accounts, ref):
                    continue
                m = for_account(opts.accounts, ref)
                if m is None:
                    unmapped[ref] = unmapped.get(ref, 0) + 1
                    continue
                sign = Decimal(-1) if m.invert else Decimal(1)
                # The currency column of the file wins; the currency of the account map is for a line with none.
                cur = txn.currency if own_currency else (m.currency or txn.currency)
                if txn.import_id not in taken:  # The balance of this file still counts the line (below).
                    taken.add(txn.import_id)
                    batch.txns.append(ImportedTxn(
                        import_id=txn.import_id, account_ref=ref, date=day, amount=txn.amount * sign, currency=cur,
                        narration=txn.narration, payee=txn.payee, pending=txn.pending, extra=txn.extra))
                if not txn.pending:
                    day_sum[(ref, day)] = day_sum.get((ref, day), Decimal(0)) + txn.amount * sign
                    if balance is not None and (ref not in newest or day >= newest[ref][0]):
                        newest[ref] = (day, balance * sign, cur)
            # The balance at the start of the newest day: the balance after its last line, less the lines of that
            # day. A line of that day that comes in a later file then does not make the balance entry wrong.
            for ref, (day, amount, cur) in newest.items():
                if ref not in balances or (day, number) > balances[ref][:2]:
                    balances[ref] = (day, number, amount - day_sum[(ref, day)], cur)
            if bad:
                shown = ", ".join(map(str, bad[:5])) + (" ..." if len(bad) > 5 else "")
                batch.alerts.append(f"BAD ROWS: {name}: {len(bad)} row(s) with no valid date or amount, or "
                                    f"with cells missing or moved (lines {shown}). They were not imported.")
        for ref in sorted(unmapped):
            batch.counts["unmapped"] = batch.counts.get("unmapped", 0) + 1
            batch.counts["unmapped_rows"] = batch.counts.get("unmapped_rows", 0) + unmapped[ref]
            n = unmapped[ref]
            batch.alerts.append(f"NOT MAPPED: CSV account {clean_text(ref, 80)!r}: {n} row{'s' if n != 1 else ''}"
                                " not read. Map it with mapping.set (accounts: the account key -> an Assets or "
                                "Liabilities account), or list it in ignore_accounts.")
        for ref, (day, _, amount, cur) in sorted(balances.items()):
            batch.balances.append(BalanceObs(account_ref=ref, on=day, amount=amount, currency=cur))
        batch.window_start = first_day
        return batch

    def _rows(self, text: str, name: str, opts: _Options, batch: Batch) -> list[tuple[int, dt.date, dict]] | None:
        """(line number, date, row) for each row with a date, in file order. None: the file cannot be read (an alert
        says why)."""
        lines = list(io.StringIO(text, newline=""))[opts.skip_lines:]  # A line ends with \n, \r\n or \r.
        before = opts.skip_lines  # Lines before the first line that the reader gets.
        if opts.header_starts_with:
            at = header_line(lines, opts)
            if at is None:
                batch.alerts.append(f"CSV COLUMNS: {name} has no header line that starts with "
                                    f"{clean_text(opts.header_starts_with, 60)!r}. Check `header_starts_with` (or "
                                    "`preset`) of the step.")
                return None
            lines, before = lines[at:], before + at
        records = checked_rows(lines, opts.delimiter, opts.header or None, DatedRow(opts), before,
                               sample=not self.check_quotes)
        try:
            names = list(opts.header) or next(records, (0, []))[1]
            rows = self._read(records, names, before, opts, batch, name)
        except QuoteProblem as e:
            batch.alerts.append(f"CSV QUOTE: {name}: {quote_reason(e)}. No line of this file was imported.")
            return None
        return rows

    def _read(self, records: Iterator[tuple[int, list[str]]], names: list[str], before: int, opts: _Options,
              batch: Batch, name: str) -> list[tuple[int, dt.date, dict]] | None:
        """The rows of _rows, from the header names and the records after the header."""
        header = {(h or "").strip().casefold(): h for h in names}
        cols = opts.columns
        need = [cols.date, *(c for c in (cols.amount, cols.debit, cols.credit, cols.direction) if c)]
        # A filter column that is gone would leave out every row (only_when) or every row of an empty cell
        # (skip_when ""): it must be in the file, so a changed export is an alert, not 0 lines.
        need += [c for c in opts.only_when if c.casefold() not in {n.casefold() for n in need}]
        need += [c for c, v in opts.skip_when.items() if "" in v and c.casefold() not in {n.casefold() for n in need}]
        missing = [c for c in need if c.casefold() not in header]
        if missing:
            batch.alerts.append(f"CSV COLUMNS: {name} has no column {', '.join(map(repr, missing))}. Check `columns` "
                                "and `skip_lines` of the step.")
            return None
        out: list[tuple[int, dt.date, dict]] = []
        for n, cells in records:
            raw = dict(zip(names, cells, strict=False))
            row = Row((k, (raw.get(h) or "").strip()) for k, h in header.items())
            row.whole = len(cells) >= width_of(names)  # And no more than the file is wide: checked_rows refuses that.
            if not any(row.values()):
                continue
            if opts.header and n == before + 1 and all(row.get(k, "").casefold() == k for k in header):
                continue  # The file has the header row after all.
            try:
                day = parse_date(row.get(cols.date.casefold(), ""), opts.date_format)
            except ValueError:
                day = dt.date.min  # _line refuses it: a bad row.
            out.append((n, day, row))
        return out

    def _line(self, row: dict, day: dt.date, opts: _Options, cats: dict, occurrences: dict
              ) -> tuple[ImportedTxn | None, Decimal | None, bool]:
        """The line of a row, the balance after it, and whether the file gave its currency. (None, None, False): a
        row that skip_when or only_when leaves out. Raise ValueError for a bad row."""
        cols = opts.columns

        def cell(name: str) -> str:
            return row.get(name.casefold(), "") if name else ""

        def first(names: list[str]) -> str:
            return next((cell(c) for c in names if cell(c)), "")

        if filtered(opts, cell):  # Before the date: a summary row has none.
            return None, None, False
        if day == dt.date.min:
            raise ValueError("date")
        # `deb"it` is none of out_values, so money out would be money in, and `Pend"ing` would be posted.
        if '"' in cell(cols.direction) + cell(cols.pending):
            raise ValueError("mark")
        if cols.amount:
            amount = parse_amount(cell(cols.amount), opts.decimal_comma)
            if amount is None:
                raise ValueError("amount")
            if cols.direction:
                amount = -abs(amount) if cell(cols.direction).casefold() in {v.casefold() for v in opts.out_values} \
                    else abs(amount)
            elif opts.money_out == "positive":
                amount = -amount
            cells = [cell(cols.amount), cell(cols.direction)]
        else:
            debit = parse_amount(cell(cols.debit), opts.decimal_comma)
            credit = parse_amount(cell(cols.credit), opts.decimal_comma)
            if debit is None and credit is None:
                raise ValueError("amount")
            amount = abs(credit or Decimal(0)) - abs(debit or Decimal(0))
            cells = [cell(cols.debit), cell(cols.credit)]
        balance = parse_amount(cell(cols.balance), opts.decimal_comma) if cols.balance else None
        payee = clean_text(first(cols.payee)) or None
        description = clean_text(first(cols.description)) or payee or "(no description)"
        # Identity, not display: the ref is in the import-id and in the account map (bookbot.connectors.identity).
        ref = identity_text(" - ".join(cell(c) for c in cols.account if cell(c)), 80) if cols.account else ""
        ref = ref or opts.account_ref
        own_currency = bool(cell(cols.currency))
        currency = cell(cols.currency).upper() or opts.currency
        if not CURRENCY.fullmatch(currency):
            raise ValueError("currency")
        raw_key = cell(cols.id)
        key = line_id(raw_key)
        if not key:
            text = " ".join(first(cols.description).casefold().split())
            key = "sha256:" + hashlib.sha256("|".join([day.isoformat(), *_amount_keys(cells, opts), text])
                                             .encode()).hexdigest()[:16]
        n = occurrences.get((ref, key), 0) + 1
        occurrences[(ref, key)] = n
        nth = f"-{n}" if n > 1 else ""
        import_id = f"{self.source}:{ref}/{key}{nth}"
        extra: dict[str, str] = {}
        if raw_key != key and raw_key:
            extra[LEGACY] = f"{self.source}:{ref}/{raw_key}{nth}"
        category = clean_text(cell(cols.category), 80)
        if category:
            extra["category"] = category
            if category.casefold() in cats:
                extra.update(to=cats[category.casefold()], why=f"category:{category}")
        pending = bool(cols.pending) and cell(cols.pending).casefold() in {v.casefold() for v in opts.pending_values}
        return ImportedTxn(import_id=import_id, account_ref=ref, date=day, amount=amount, currency=currency,
                           narration=description, payee=payee, pending=pending, extra=extra), balance, own_currency


def header_line(lines: list[str], opts: Options) -> int | None:
    """The place of the first line that starts with header_starts_with, or None. A header with a wrong quote mark is
    still the header: when no line starts with that text, one does with its marks out. checked_rows names the mark."""
    want = _cells(opts.header_starts_with, opts.delimiter)
    at = next((i for i, line in enumerate(lines) if _cells(line, opts.delimiter).startswith(want)), None)
    if at is None:
        at = next((i for i, line in enumerate(lines) if '"' in line and opts.delimiter.join(
            _plain(line.replace('="', '"'), opts.delimiter)).casefold().startswith(want)), None)
    return at


def bare(cell: str) -> str:
    """A word that the step looks up (a header name, the cell of a filter) with no quote mark, no = that stands before
    one (="Date", as Excel writes a text) and no outer spaces."""
    return cell.replace('="', '"', 1).replace('"', "").strip()


def filtered(opts: Options, cell: Callable[[str], str]) -> bool:
    """True when skip_when or only_when leaves a row out. cell: gives the cell of a column. The filter is decided with
    the cells as they are, and with their quote marks out. Raise ValueError when the answers differ: nobody can tell
    whether `Pend"ing` is Pending."""
    def out(read: Callable[[str], str]) -> bool:
        return any((read(cell(c)) and "*" in values) or read(cell(c)).casefold() in {v.casefold() for v in values}
                   for c, values in opts.skip_when.items()) or any(
            read(cell(c)).casefold() not in {v.casefold() for v in values} for c, values in opts.only_when.items())
    gone = out(str)
    if any('"' in cell(c) for c in (*opts.skip_when, *opts.only_when)) and gone != out(bare):
        raise ValueError("filter")
    return gone


def used_names(opts: Options) -> set[str]:
    """The header names that a step looks for, in lower case: each of its columns, also the optional ones, and those of
    its filters."""
    names = [n for v in opts.columns.model_dump().values() for n in (v if isinstance(v, list) else [v])]
    return {n.strip().casefold() for n in (*names, *opts.only_when, *opts.skip_when) if n.strip()}


# Quote marks. docs/connectors/csv.md says these rules in plain words.


class QuoteProblem(ValueError):
    """The rows of a CSV file cannot be told apart, or not with certainty. line: where, 1-based. why: a key of WHY."""

    def __init__(self, line: int, why: str = "mark") -> None:
        super().__init__(f"line {line}: {why}")
        self.line, self.why = line, why


# The true reason of each refusal, and an advice that is safe to follow: never to take a quote mark out, which can turn
# a refused amount into a wrong one.
WHY = {
    "mark": "a quote mark (\") in the text that starts on line {line} is out of place, so its cells cannot be told "
            "apart. Download the file again. If it comes back the same, write that line again in a copy, as the bank "
            "shows it",
    "name": "a quote mark (\") is in the name of a column on line {line}, so that column would be missing. "
            "Download the file again. If it comes back the same, write that name again in a copy, as the step has it",
    "row": "the text in quote marks that starts on line {line} has a line in it that looks like a row of its own. "
           "Compare it with the bank. If it is one text, put it on one line in a copy; if not, download the file again",
    "amount": "line {line} has fewer cells than the header, and its amount can be read in two ways. Compare it with "
              "the bank. If its quote marks are right, add the delimiters that are missing at its end in a copy, one "
              "for each missing cell",
    "cells": "the row that starts on line {line} has more cells than the other rows: a delimiter can stand in a text "
             "or in an amount with no quote marks. Write that line again in a copy, as the bank shows it, with as many "
             "cells as the others, and put each text or amount that has a delimiter in it in quote marks",
}


def quote_reason(problem: QuoteProblem) -> str:
    """Why a file is refused and what to do, with no text of the file (connectors.peek shows it too)."""
    return WHY[problem.why].format(line=problem.line)


class RowTest(Protocol):
    """What checked_rows asks about cells, with the header names."""

    def marked(self, names: list[str]) -> bool: ...  # A column that is used is there only with the marks out of a name.

    def day(self, cell: str) -> bool: ...  # The cell is a date, as the file writes one.

    def dated(self, names: list[str], cells: list[str]) -> bool: ...  # There is a date in its place.

    def booked(self, names: list[str], cells: list[str]) -> tuple | None: ...  # The date and the amounts, if valid.


class DatedRow:
    """The RowTest of the options of a step."""

    def __init__(self, opts: Options) -> None:
        self.opts = opts
        self.names: list[str] | None = None
        self.date: int | None = None  # The place of the date, and of each amount column, for these names.
        self.amounts: list[int] = []

    def marked(self, names: list[str]) -> bool:
        if '"' not in "".join(names):  # Most headers, and a header can have thousands of names.
            return False
        used = used_names(self.opts)
        return any(n.strip().casefold() not in used and bare(n).casefold() in used for n in names)

    def _find(self, names: list[str]) -> None:
        if names is not self.names:  # Once for a file: a header can have thousands of names.
            at = {n.strip().casefold(): i for i, n in enumerate(names) if n.strip()}  # "" is a column with no name.
            cols = self.opts.columns
            self.names, self.date = names, at.get(cols.date.casefold())
            self.amounts = [at[c.casefold()] for c in (cols.amount, cols.debit, cols.credit) if c.casefold() in at]

    def day(self, cell: str) -> bool:
        try:
            parse_date(cell, self.opts.date_format)
        except ValueError:
            return False
        return True

    def _day(self, cells: list[str]) -> dt.date | None:
        try:
            return parse_date(cells[self.date], self.opts.date_format) if self.date is not None else None
        except (ValueError, IndexError):
            return None

    def dated(self, names: list[str], cells: list[str]) -> bool:
        self._find(names)
        return self._day(cells) is not None

    def booked(self, names: list[str], cells: list[str]) -> tuple | None:
        self._find(names)
        day = self._day(cells)
        try:
            numbers = [parse_amount(c, self.opts.decimal_comma)
                       for c in (cells[i] if i < len(cells) else "" for i in self.amounts)]
        except ValueError:
            return None
        return (day, *numbers) if day is not None and any(n is not None for n in numbers) else None


def same_names(cells: list[str], names: list[str]) -> bool:
    return [c.strip().casefold() for c in cells] == [n.strip().casefold() for n in names]


def width_of(names: list[str]) -> int:
    """The cells of a header without the empty names at its end (H in the rules of checked_rows): what a row needs."""
    return next((n for n in range(len(names), 0, -1) if names[n - 1].strip()), 0)


class _Widths:
    """How many cells the data rows of a file have. Banks differ: each row can end with a delimiter, or have a cell that
    no column names. So the width of a file (W) is the number of cells of more than half of its rows, when that is the
    width of the header or more, and else the number of cells of the header record."""

    def __init__(self) -> None:
        self.first: dict[int, int] = {}  # Cells -> the line of the first row with so many.
        self.rows: dict[int, int] = {}  # Cells -> the rows with so many.

    def add(self, cells: int, line: int) -> None:
        self.first.setdefault(cells, line)
        self.rows[cells] = self.rows.get(cells, 0) + 1

    def wider(self, names: list[str]) -> int | None:
        """The line of the first row with more cells than the file is wide, or None."""
        half = sum(self.rows.values()) / 2
        most = next((n for n, rows in self.rows.items() if rows > half and n >= width_of(names)), len(names))
        return min((line for n, line in self.first.items() if n > most), default=None)


class _Tape:
    """The lines that a csv reader takes, kept until the row that they make is done."""

    def __init__(self, lines: Iterable[str]) -> None:
        self.source = iter(lines)
        self.taken: list[str] = []

    def __iter__(self) -> _Tape:
        return self

    def __next__(self) -> str:
        line = next(self.source)
        self.taken.append(line)
        return line


def checked_rows(lines: Iterable[str], delimiter: str, header: list[str] | None, test: RowTest, before: int = 0,
                 sample: bool = False) -> Iterator[tuple[int, list[str]]]:
    """(number of its first line, cells) for each row of CSV lines, as csv.reader gives them, the header row too. Blank
    rows are left out, but not before the header. Raise QuoteProblem when
      mark    a quote mark is out of place (_cell), a cell is open at the end, or the csv module cannot read the row;
      name    a name in the header is a column of the step only with its quote marks out (Descr"iption). A mark in a
              text does no harm, but with one in a name the cells of that column would be gone;
      row     a line that starts inside a quoted cell reads as a row, with its marks taken out: it has the cells of the
              header (width_of) or more, and a date in its place, inside that quoted cell (the last line of a memo
              before the date is no row). Or the header goes over several lines and a later one has a date;
      amount  a row with fewer cells than the header is, with its quote marks taken out, a full row with another date or
              amount. Not when the cell with the delimiter is one number ("1,418.77");
      cells   a row has more cells than the file is wide (_Widths), filled or empty.
    The work is linear in the text: no row is read more than twice.
    header: the names of a file with no header row. before: the lines before the first one. sample: check nothing."""
    tape = _Tape(lines)
    reader = csv.reader(tape, delimiter=delimiter)
    cell, right = _cell(delimiter), _right_row(delimiter)
    names = header
    done = before
    widths = _Widths()
    while True:
        tape.taken = []
        try:
            cells = next(reader, None)
        except csv.Error:
            if sample:
                return
            raise QuoteProblem(done + 1 + _line_at("".join(tape.taken), cell, None)) from None
        if cells is None:
            line = widths.wider(names or [])
            if line is not None and not sample:
                raise QuoteProblem(line, "cells")
            return
        first, done = done + 1, done + len(tape.taken)
        if not sample and any('"' in line for line in tape.taken):
            text = "".join(tape.taken).removesuffix("\n").removesuffix("\r")
            if right.fullmatch(text) is None and not all(m for _, m in _walk(text, cell)):
                raise QuoteProblem(first + _line_at(text, cell, None))
            start, need = 0, width_of(names or [])
            for above, part in itertools.pairwise(tape.taken):
                start += len(above)
                plain, quoted = _plain(part, delimiter), _plain((INSIDE.match(part) or [""])[0], delimiter)
                if any(map(test.day, plain)) if names is None else len(plain) >= need and test.dated(names, quoted):
                    raise QuoteProblem(first + _line_at(text, cell, start), "row")
            if names is not None and len(cells) < need and _two_amounts(text, delimiter, names, cells, test):
                raise QuoteProblem(first, "amount")
        if names is None:
            names = cells
            if not sample and test.marked(names):
                raise QuoteProblem(first, "name")
        elif not cells:
            continue
        elif widths.rows or header is None or not same_names(cells, header):  # A file can have its header after all.
            widths.add(len(cells), first)
        yield first, cells


def _cell(delimiter: str) -> re.Pattern:
    """One cell whose quote marks are in place, up to its delimiter or the end of the row:
      - a text in quote marks, where each mark in the text is doubled;
      - a quoted part with no delimiter and no line end in it, and then a text ("Joe" Smith);
      - a text that does not start with a mark;
      - a text in one pair of marks, with no other mark and no delimiter in it, after a space: some banks write a
        space after each comma;
      - the same pair after a = (="0012"): a bank writes it so that Excel keeps the zeros of a number.
    A mark in the second and the third kind can stay (5" PIPE) but not at the end: next to a delimiter it may have
    opened or closed a cell, and then delimiters moved."""
    d = re.escape(delimiter)
    quoted = r'"(?:[^"]|"")*+"'
    part = rf'"(?:[^"{d}\r\n]|"")*+"'
    text = rf'[^"{d}\r\n](?:[^{d}\r\n]*[^"{d}\r\n])?'
    space = rf"(?:(?!{d})[^\S\r\n])"
    spaced = rf'{space}++"[^"{d}\r\n]*+"'
    excel = rf'{space}*+="[^"{d}\r\n]*+"{space}*+'
    return re.compile(rf"(?:{quoted}|(?:{part})?{text}|{spaced}|{excel}|)(?P<end>{d}|\Z)")


def _right_row(delimiter: str) -> re.Pattern:
    """A row in which each cell is in quote marks as a whole, or has none: most rows, so _walk is for the others."""
    d = re.escape(delimiter)
    cell = rf'(?:"(?:[^"]|"")*+"|[^"{d}\r\n]*+)'
    return re.compile(rf"(?:{cell}{d})*+{cell}")


INSIDE = re.compile(r'(?:[^"]|"")*')  # The part of a line that starts in a quoted cell, up to the closing quote mark.


def _walk(text: str, cell: re.Pattern) -> Iterator[tuple[int, re.Match | None]]:
    """(where it starts, the match) for each cell of the text of a row. The last one is None when a mark of that cell is
    out of place."""
    at = 0
    while True:
        m = cell.match(text, at)
        yield at, m
        if m is None or not m["end"]:
            return
        at = m.end()


def _line_at(text: str, cell: re.Pattern, stop: int | None) -> int:
    """The line (from 0) on which the cell starts that holds the place `stop` (None: the one with a mark out of
    place)."""
    start = next(at for at, m in _walk(text, cell) if m is None or not m["end"] or stop is not None and m.end() > stop)
    return len(re.findall(r"\r\n|\r|\n", text[:start]))


def _plain(text: str, delimiter: str) -> list[str]:
    """The cells of a text with its quote marks taken out, its lines joined."""
    return [c.strip() for c in " ".join(text.replace('"', "").splitlines()).split(delimiter)]


def _two_amounts(text: str, delimiter: str, names: list[str], cells: list[str], test: RowTest) -> bool:
    """`12/01/2026,"SHOP,1.00",99.00` in a file with a Balance column books 99.00, and 1.00 with no quote marks: nobody
    can tell which one is right. `12/02/2026,HOTEL,"1,418.77"` is clear: its comma is part of a number."""
    plain = _plain(text, delimiter)
    if len(plain) < width_of(names) or all(GROUPED.fullmatch(c.strip()) for c in cells if delimiter in c):
        return False
    booked, other = test.booked(names, cells), test.booked(names, plain)
    return booked is not None and other is not None and booked != other


GROUPED = re.compile(r"[-+(]?\s*[$€£¥]?\s*-?[0-9]{1,3}(?:([,.])[0-9]{3})+(?:(?!\1)[,.][0-9]+)?\)?-?")


class Row(dict):
    """Header name, in lower case -> cell. whole: the row has each cell of the header."""

    whole = True


def _cells(line: str, delimiter: str) -> str:
    """A line as CSV cells, for a match with header_starts_with: the quotes gone, the empty cells at the start (a
    leading delimiter) gone, each cell stripped, joined with the delimiter, in lower case. "" for a line that is not
    CSV."""
    try:
        cells = next(csv.reader([line.lstrip("\ufeff").rstrip("\r\n")], delimiter=delimiter))
    except (csv.Error, StopIteration):
        return ""
    while cells and not cells[0].strip():
        cells.pop(0)
    return delimiter.join(c.strip() for c in cells).casefold()


def _amount_keys(cells: list[str], opts: Options) -> list[str]:
    """The amount cells as numbers ("1,234.50" and "1234.5" are the same): the hash does not change with the format."""
    out = []
    for c in cells:
        try:
            n = parse_amount(c, opts.decimal_comma)
        except ValueError:
            n = None
        out.append(canon(n) if n is not None else c.casefold())
    return out
