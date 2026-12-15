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
"""

from __future__ import annotations

import csv
import datetime as dt
import fnmatch
import glob
import hashlib
import io
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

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
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            text = raw.decode("cp1252", "replace")
        snap.responses.append({"what": "file", "params": {"name": rel, "sha256": hashlib.sha256(raw).hexdigest()},
                               "status": 200, "body": text})
    if not snap.responses:
        snap.skipped = True  # Nothing to read: an empty inbox is normal.
    snap.alerts += unread_files(ctx.root, patterns, read_nothing=not snap.responses)
    return snap


MAGIC = re.compile(r"[*?[]")
SHOWN = 10  # Names in one NOT READ alert.


def unread_files(root: Path, patterns: list[str], read_nothing: bool = False) -> list[str]:
    """A NOT READ alert for each folder of a glob that has a file that no glob matches. A file whose name matches a
    glob in another case (STATEMENT.CSV for *.csv) is always named: that is a mistake, not another file. Any other
    file is named only when the step read nothing (read_nothing), so that "0 new" is never silent; a folder that
    other steps share stays quiet when this step found its files. Dot files are left out. Only globs whose last part
    is the only part with a wildcard are looked at (not `**`)."""
    folders: dict[Path, list[str]] = {}
    for pattern in patterns:
        base = Path(pattern).expanduser()
        full = base if base.is_absolute() else Path(root) / base
        if MAGIC.search(str(full.parent)) or not MAGIC.search(full.name):
            continue
        folders.setdefault(full.parent, []).append(full.name)
    alerts = []
    for folder, names in sorted(folders.items()):
        if not folder.is_dir():
            continue
        found = []
        for path in sorted(folder.iterdir()):
            if path.name.startswith(".") or not path.is_file():
                continue
            if any(fnmatch.fnmatchcase(path.name, n) for n in names):
                continue
            case = next((n for n in names if fnmatch.fnmatchcase(path.name.casefold(), n.casefold())), None)
            if case is not None:
                stem, dot, ext = case.rpartition(".")
                same_ext = dot and path.suffix[1:].casefold() == ext.casefold() and not MAGIC.search(ext)
                glob_ = _rel(folder, root) + "/" + (f"{stem}.{path.suffix[1:]}" if same_ext else path.name)
                found.append(f"{path.name} (the case of its name differs from {case}: add \"{glob_}\" to files)")
            elif read_nothing:
                found.append(path.name)
        if found:
            rel = _rel(folder, root)
            shown = ", ".join(found[:SHOWN]) + (f", and {len(found) - SHOWN} more" if len(found) > SHOWN else "")
            alerts.append(f"NOT READ: {rel}/ has {len(found)} file(s) that `files` does not match "
                          f"({', '.join(rel + '/' + n for n in names)}), so they were not read: {shown}.")
    return alerts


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
                if txn is None:  # skip_when or only_when.
                    batch.counts["left_out"] = batch.counts.get("left_out", 0) + 1
                    continue
                if (opts.since and day < opts.since) or (opts.until and day > opts.until):
                    batch.counts["outside"] = batch.counts.get("outside", 0) + 1
                    continue
                ref = txn.account_ref
                if not txn.pending:
                    batch.seen.add(txn.import_id)
                    first_day = min(first_day or day, day)
                if ref in opts.ignore_accounts:
                    continue
                m = opts.accounts.get(ref)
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
                batch.alerts.append(f"BAD ROWS: {name}: {len(bad)} row(s) with no valid date or amount "
                                    f"(lines {shown}). They were not imported.")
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
        """(line number, date, row) for each row with a date, in file order. None: the file cannot be read."""
        lines = text.splitlines(keepends=True)[opts.skip_lines:]
        before = opts.skip_lines  # Lines before the first line that the reader gets.
        if opts.header_starts_with:
            want = _cells(opts.header_starts_with, opts.delimiter)
            at = next((i for i, line in enumerate(lines) if _cells(line, opts.delimiter).startswith(want)), None)
            if at is None:
                batch.alerts.append(f"CSV COLUMNS: {name} has no header line that starts with "
                                    f"{clean_text(opts.header_starts_with, 60)!r}. Check `header_starts_with` (or "
                                    "`preset`) of the step.")
                return None
            lines, before = lines[at:], before + at
        reader = csv.DictReader(io.StringIO("".join(lines)), delimiter=opts.delimiter, fieldnames=opts.header or None)
        header = {(h or "").strip().casefold(): h for h in reader.fieldnames or []}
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
        out = []
        for n, raw in enumerate(reader, start=before + (1 if opts.header else 2)):
            row = {k: (raw.get(h) or "").strip() for k, h in header.items()}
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

        for column, values in opts.skip_when.items():  # Before the date: a summary row has none.
            value = cell(column).casefold()
            if (value and "*" in values) or value in {v.casefold() for v in values}:
                return None, None, False
        for column, values in opts.only_when.items():
            if cell(column).casefold() not in {v.casefold() for v in values}:
                return None, None, False
        if day == dt.date.min:
            raise ValueError("date")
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
        ref = clean_text(" - ".join(cell(c) for c in cols.account if cell(c)), 80) if cols.account else opts.account_ref
        ref = ref or opts.account_ref
        own_currency = bool(cell(cols.currency))
        currency = cell(cols.currency).upper() or opts.currency
        if not CURRENCY.fullmatch(currency):
            raise ValueError("currency")
        key = cell(cols.id)
        if not key:
            text = " ".join(first(cols.description).casefold().split())
            key = "sha256:" + hashlib.sha256("|".join([day.isoformat(), *_amount_keys(cells, opts), text])
                                             .encode()).hexdigest()[:16]
        n = occurrences.get((ref, key), 0) + 1
        occurrences[(ref, key)] = n
        import_id = f"{self.source}:{ref}/{key}" + (f"-{n}" if n > 1 else "")
        extra: dict[str, str] = {}
        category = clean_text(cell(cols.category), 80)
        if category:
            extra["category"] = category
            if category.casefold() in cats:
                extra.update(to=cats[category.casefold()], why=f"category:{category}")
        pending = bool(cols.pending) and cell(cols.pending).casefold() in {v.casefold() for v in opts.pending_values}
        return ImportedTxn(import_id=import_id, account_ref=ref, date=day, amount=amount, currency=currency,
                           narration=description, payee=payee, pending=pending, extra=extra), balance, own_currency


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
