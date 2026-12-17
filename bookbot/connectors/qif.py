"""QIF files: the Quicken Interchange Format that Quicken, Microsoft Money, GnuCash and many banks still export. No
network, no extra package.

  options:
    files: ["data/inbox/qif/*.qif", "data/inbox/qif/*.QIF"]
    accounts: {Checking: {account: Assets:Bank:Checking}, Savings: {account: Assets:Bank:Savings}}
    categories: {"Food:Groceries": Expenses:Groceries, "[Checking]": Equity:Opening-Balances}
    transfer_account: Assets:Transfers:Internal

The parser reads the transaction lists of a bank, a card, cash and other asset and liability accounts (`!Type:Bank`,
`!Type:CCard`, `!Type:Cash`, `!Type:Oth A`, `!Type:Oth L`). A file of many accounts names each one in an `!Account`
block before its lines: the account key is that name. The account list between `!Option:AutoSwitch` and
`!Clear:AutoSwitch` names no current account. A file with no `!Account` block is of `account_ref` (default
"default"). An investment list (`!Type:Invst`) gives an alert: use another importer for it. The other lists
(categories, classes, memorized lines, securities, prices) are left out.

The fields of a line: D date, T (or U) amount, P payee, M memo, L category, N check or reference number (part of the
id), C cleared (read, not written), and ^ at the end. P becomes the payee of the entry and M its narration (with no P,
the memo is the narration; with neither, "QIF entry"). A record with no ^ before the next header still counts.

Transfers. A category in brackets ("[Savings]") is a transfer to another account, and it stays as written. Between two
accounts of the step it is a line in each account, so each side must post to one clearing account, where the two
cancel: `transfer_account` takes every transfer whose other side is an account of the step, and every other
transfer that `categories` does not name. A `categories` entry that sends a
transfer straight to an account of the step would count it twice (each side would post to the other account): the
options refuse it, and a line that meets one anyway (a mappings file) waits with a QIF TRANSFER alert. A transfer to
the line's own account ("[Checking]" in Checking) is Quicken's opening balance: it never goes to `transfer_account`
(it would never cancel); map it in `categories` (to Equity:Opening-Balances), else it waits with a QIF OPENING alert.

A line with splits (S category, E memo, $ amount) whose split amounts add up to the amount T posts one entry for each
split, with the category of that split; the import-id ends with "/s<n>". Splits that do not add up to T are an alert,
and the line posts as one entry of the whole amount, to decide: no money is dropped.

The date: M/D/YYYY, M/D'YY or M/D'Y (an apostrophe: 2000 and after), M/D/YY (YY under 70: 2000 and after) or
YYYY-MM-DD, with spaces allowed ("12/ 1'26", "1/ 5' 6"). A file in another order (D/M/YYYY) gives `date_format`, a
format of strptime. With no `date_format`, a file in which any date starts with a number over 12 is a file of the day
first: it is not read at all (a QIF DATE alert), so that no line is read with its month and day swapped.

Amounts: "-1,234.56" or "$12.00"; `decimal_comma: true` for "-1.234,56". An amount in another form is a bad line, never
a number 100 times too big.

The import-id is `qif:<account>/sha256:<16 hex digits>` of the date, the amount, the check number and the payee (or the
memo). The n-th equal line of one file gets "-n", as in the csv connector, and the files of one run are merged by
id: two exports that overlap give each line once.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TypeAlias

from pydantic import Field, field_validator, model_validator

from bookbot.connectors import (
    ACCOUNT,
    CURRENCY,
    Batch,
    FetchContext,
    ImportedTxn,
    PostingOptions,
    Snapshot,
    amount_of,
    clean_text,
)
from bookbot.connectors.csvfile import canon, parse_amount, read_files
from bookbot.connectors.identity import for_account, identity_text, is_ignored

# The lists of lines that this connector reads. The key is the text after "!Type:", in lower case with no space.
LINE_TYPES = {"bank": "bank", "ccard": "card", "cash": "cash", "otha": "asset", "othl": "liability"}
INVESTMENT_TYPES = frozenset({"invst", "port"})
CLEARED = {"*": "cleared", "c": "cleared", "x": "reconciled", "r": "reconciled"}
# Month first. After an apostrophe the year is of 2000 and after ('6, '26) or whole ('2026).
DATE = re.compile(r"([0-9]{1,2})[/-]([0-9]{1,2})(?:'([0-9]{1,2}|[0-9]{4})|[/-]([0-9]{2}|[0-9]{4}))")
ISO = re.compile(r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})")
MAX_SPLITS = 250  # Splits of one line. More is not a real line.


class Options(PostingOptions):
    files: list[str]  # Globs, from the repo root (or absolute, or with ~).
    date_format: str = ""  # A format of strptime ("%d/%m/%Y"). Empty: the usual Quicken forms (see the top).
    decimal_comma: bool = False  # True: "1.234,56".
    currency: str = "USD"
    invert_sign: bool = False  # True: change the sign of each amount (a file that writes money out as positive).
    account_ref: str = "default"  # The account of the lines of a file with no !Account block.
    categories: dict[str, str] = Field(default_factory=dict)  # Category (or "[Transfer]") -> book account.
    # The clearing account of a transfer between two accounts ("[Savings]"), where both sides meet and cancel.
    transfer_account: str = ""
    since: dt.date | None = None  # Leave out the lines before this day (for example, before another feed starts).
    until: dt.date | None = None  # Leave out the lines after this day.
    encoding: str = "utf-8-sig"
    max_file_mb: int = Field(20, ge=1, le=200)
    raw_keep_days: int = Field(90, ge=1)

    @field_validator("categories")
    @classmethod
    def _categories(cls, v: dict[str, str]) -> dict[str, str]:
        for name, account in v.items():
            if not ACCOUNT.fullmatch(account):
                raise ValueError(f"category {name!r}: {account!r} is not a Beancount account name")
        return v

    @field_validator("transfer_account")
    @classmethod
    def _transfer(cls, v: str) -> str:
        if v and not ACCOUNT.fullmatch(v):
            raise ValueError(f"{v!r} is not a Beancount account name")
        return v

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        if not CURRENCY.fullmatch(v):
            raise ValueError(f"{v!r} is not a Beancount currency")
        return v

    @field_validator("date_format")
    @classmethod
    def _date_format(cls, v: str) -> str:
        if v and "%" not in v:
            raise ValueError(f"{v!r} is not a format of strptime (for example %d/%m/%Y)")
        return v

    @model_validator(mode="after")
    def _transfers(self):
        for name in sorted(self.categories):
            why = double_transfer(name, self.categories[name], self)
            if why:
                raise ValueError(why)
        return self


def double_transfer(category: str, target: str, opts: Options) -> str:
    """Why a categories entry for a transfer would count it twice, or "". A transfer ("[Savings]") that goes straight
    to the book account of an account of the step posts on both sides."""
    if not (category.startswith("[") and category.endswith("]")):
        return ""
    if target not in {m.account for m in opts.accounts.values()}:
        return ""
    return (f"categories: the transfer {category} goes to {target}, an account of this step. Each side of the transfer "
            f"would post, so it would count twice. Give transfer_account (for example Assets:Transfers:Internal), "
            f"where the two sides meet and cancel, and remove {category} from categories")


# The parser.


@dataclass
class Split:
    category: str = ""
    memo: str = ""
    amount: str = ""


@dataclass
class Record:
    """One line of a QIF list, as text. `line` is the number of its first line in the file."""

    line: int
    fields: dict[str, str] = field(default_factory=dict)
    splits: list[Split] = field(default_factory=list)


@dataclass
class Section:
    """The lines of one account: its name ("" when the file has no !Account block), its type and its records."""

    account: str
    kind: str
    records: list[Record] = field(default_factory=list)


@dataclass
class Parsed:
    sections: list[Section] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # The lists that were left out ("invst", "cat", ...).


class _Parser:
    """The state of a parse: the mode (an !Account block, a list of lines, or a list that is left out), the current
    account, and the record or account block that is not closed yet."""

    def __init__(self) -> None:
        self.out = Parsed()
        self.mode = ""  # "account", a key of LINE_TYPES, or "skip".
        self.account = ""
        self.autoswitch = False  # Between !Option:AutoSwitch and !Clear:AutoSwitch: a list of accounts.
        self.section: Section | None = None
        self.rec: Record | None = None
        self.acct: dict[str, str] = {}

    def close_record(self) -> None:
        if self.rec is not None and self.section is not None and self.mode in LINE_TYPES:
            self.section.records.append(self.rec)
        self.rec = None

    def close_account(self) -> None:
        if self.mode == "account" and not self.autoswitch and "N" in self.acct:
            self.account = identity_text(self.acct["N"], 80)  # The account ref: in each id and in the map.
        self.acct = {}

    def header(self, line: str) -> None:
        self.close_record()  # A record or an account block with no "^" before a header still counts.
        self.close_account()
        kind = line[1:].strip().split(":", 1)
        name = kind[0].strip().casefold()
        what = "".join(kind[1].split()).casefold() if len(kind) == 2 else ""
        if name == "option" and what == "autoswitch":
            self.autoswitch = True
        elif name == "clear" and what == "autoswitch":
            self.autoswitch = False
        elif name in ("option", "clear"):
            pass  # Another mark for Quicken, no data.
        elif name == "account":
            self.mode = "account"
        elif name == "type" and what in LINE_TYPES:
            self.mode = what
            self.section = Section(self.account, LINE_TYPES[what])
            self.out.sections.append(self.section)
        else:
            self.mode = "skip"
            self.out.skipped.append(what if name == "type" and what else name)

    def field(self, n: int, code: str, value: str) -> None:
        if self.mode == "account":
            if code == "^":
                self.close_account()
            elif code in "NTD" and code not in self.acct:
                self.acct[code] = value
            return
        if self.mode not in LINE_TYPES or self.section is None:
            return
        if code == "^":
            self.close_record()
            return
        if self.rec is None:
            self.rec = Record(n)
        rec = self.rec
        if code == "S":
            rec.splits.append(Split(category=value))
        elif code == "E" and rec.splits:
            rec.splits[-1].memo = value
        elif code == "$" and rec.splits:
            rec.splits[-1].amount = value
        elif code in "DTUPMLNC" and code not in rec.fields:
            rec.fields[code] = value
        if len(rec.splits) > MAX_SPLITS:
            raise ValueError(f"line {rec.line} has more than {MAX_SPLITS} splits")


def parse(text: str) -> Parsed:
    """The lists of a QIF file. Pure. A header line starts with "!", each field line with its one-letter code, and "^"
    ends a record. A record of a list that this connector does not read is left out (its type is in `skipped`)."""
    p = _Parser()
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), start=1):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("!"):
            p.header(line)
        else:
            p.field(n, line[0], line[1:].strip())
    p.close_record()  # A last record with no "^".
    p.close_account()
    return p.out


def _plain(text: str) -> str:
    return "".join((text or "").split())


def qif_date(text: str, date_format: str = "") -> dt.date:
    """The day of a QIF date. Raise ValueError."""
    s = _plain(text)
    if date_format:
        return dt.datetime.strptime(s, date_format).date()
    m = ISO.fullmatch(s)
    if m:
        return dt.date(int(m[1]), int(m[2]), int(m[3]))
    m = DATE.fullmatch(s)
    if not m:
        raise ValueError(f"no date form matches {clean_text(s, 20)!r}")
    month, day = int(m[1]), int(m[2])
    if m[3] is not None:  # After an apostrophe: 2000 and after.
        y = int(m[3]) + (2000 if len(m[3]) <= 2 else 0)
    else:
        y = int(m[4])
        if len(m[4]) == 2:
            y += 2000 if y < 70 else 1900
    return dt.date(y, month, day)


def day_first(parsed: Parsed) -> tuple[int, str] | None:
    """The first record (line, date) whose date starts with a number over 12: the file writes the day first. None
    when every date can be month first."""
    for section in parsed.sections:
        for rec in section.records:
            m = DATE.fullmatch(_plain(rec.fields.get("D", "")))
            if m and int(m[1]) > 12:
                return rec.line, clean_text(rec.fields["D"], 20)
    return None


def qif_amount(text: str, decimal_comma: bool = False) -> Decimal:
    """A QIF amount ("-1,234.56", "$12.00"; "-1.234,56" with decimal_comma). Raise ValueError for an empty or bad
    value, an exponent, NaN, Infinity or too big."""
    n = parse_amount(text, decimal_comma)
    if n is None:
        raise ValueError("no amount")
    return amount_of(n)


def category_of(value: str) -> str:
    """The category of an L or S field, with no class ("Food:Groceries/Trip" gives "Food:Groceries"). A transfer keeps
    its brackets ("[Savings]"). Identity: it is compared with the account refs and with the keys of `categories`."""
    v = identity_text(value, 120)
    if v.startswith("["):
        end = v.find("]")
        return v[:end + 1] if end > 0 else v
    return v.split("/", 1)[0].strip()


# The connector.


class Qif:
    name = "qif"
    source = "qif"
    needs_secret = False
    offline = True  # It reads local files only: a dry run of pipeline.execute previews it.
    Options: TypeAlias = Options

    def fetch(self, ctx: FetchContext) -> Snapshot:
        opts = ctx.options
        return read_files(ctx, self.name, opts.files, opts.max_file_mb, opts.encoding)

    def normalize(self, snap: Snapshot, opts: Options) -> Batch:
        """The records of a snapshot. Pure."""
        batch = Batch(alerts=list(snap.alerts), skipped=snap.skipped)
        cats = {k.casefold(): v for k, v in opts.categories.items()}
        unmapped: set[str] = set()
        first_day: dt.date | None = None
        taken: set[str] = set()  # The ids of the files before: a line in two files (two exports that overlap).
        # The QIF TRANSFER and QIF OPENING alerts given (one for each category and account).
        warned: set[tuple[str, str]] = set()
        for r in snap.responses:
            if r.get("what") != "file" or not isinstance(r.get("body"), str):
                continue
            name = str((r.get("params") or {}).get("name") or "?")
            try:
                parsed = parse(r["body"])
            except ValueError as e:
                batch.alerts.append(f"QIF: {name} cannot be read ({e}). It was not read.")
                continue
            if any(t in INVESTMENT_TYPES for t in parsed.skipped):
                batch.alerts.append(f"QIF: {name} has an investment list (!Type:Invst). This connector reads bank, "
                                    "card, cash and other asset and liability lists only. Use another importer for it.")
            if not parsed.sections and not any(t in INVESTMENT_TYPES for t in parsed.skipped):
                batch.alerts.append(f"QIF: {name} has no list of lines (!Type:Bank, !Type:CCard, ...). It was not "
                                    "read.")
                continue
            swapped = None if opts.date_format else day_first(parsed)
            if swapped:
                batch.alerts.append(f"QIF DATE: {name} writes the day first (line {swapped[0]}: {swapped[1]!r}). It "
                                    'was not read. Give date_format: "%d/%m/%Y" (or "%d/%m\'%y") in the step '
                                    "options.")
                continue
            occurrences: dict[tuple[str, str], int] = {}
            bad: list[int] = []
            for section in parsed.sections:
                ref = section.account or opts.account_ref
                for rec in section.records:
                    try:
                        txns = self._lines(rec, ref, name, opts, cats, occurrences, batch, warned)
                    except ValueError:
                        bad.append(rec.line)
                        continue
                    for t in txns:
                        if (opts.since and t.date < opts.since) or (opts.until and t.date > opts.until):
                            batch.counts["outside"] = batch.counts.get("outside", 0) + 1
                            continue
                        batch.seen.add(t.import_id)
                        first_day = min(first_day or t.date, t.date)
                        if is_ignored(opts.ignore_accounts, ref):
                            continue
                        m = for_account(opts.accounts, ref)
                        if m is None:
                            unmapped.add(ref)
                            continue
                        if t.import_id in taken:
                            continue  # The same line in two files (two exports that overlap).
                        taken.add(t.import_id)
                        sign = Decimal(-1) if m.invert else Decimal(1)
                        batch.txns.append(ImportedTxn(
                            import_id=t.import_id, account_ref=ref, date=t.date, amount=t.amount * sign,
                            currency=m.currency or t.currency, narration=t.narration, payee=t.payee, extra=t.extra))
            if bad:
                shown = ", ".join(map(str, bad[:5])) + (" ..." if len(bad) > 5 else "")
                batch.alerts.append(f"BAD ROWS: {name}: {len(bad)} line(s) with no valid date or amount (lines "
                                    f"{shown}). They were not imported.")
        for ref in sorted(unmapped):
            batch.counts["unmapped"] = batch.counts.get("unmapped", 0) + 1
            batch.alerts.append(f"NOT MAPPED: QIF account {clean_text(ref, 80)!r}. Map it in the step options "
                                "(accounts), or list it in ignore_accounts.")
        batch.window_start = first_day
        return batch

    def _hint(self, category: str, ref: str, opts: Options, cats: dict, batch: Batch,
              warned: set[tuple[str, str]]) -> dict[str, str]:
        """extra of a line with this category: the category, and the other account when the map or
        transfer_account gives one (see Transfers at the top)."""
        if not category:
            return {}
        extra = {"category": clean_text(category, 80)}
        target = cats.get(category.casefold(), "")
        transfer = category.startswith("[") and category.endswith("]")
        if transfer and category[1:-1].strip().casefold() == ref.casefold():
            if target and not double_transfer(category, target, opts):
                extra.update(to=target, why=f"category:{clean_text(category, 60)}")
            elif ("open", ref) not in warned:
                warned.add(("open", ref))
                batch.alerts.append(f"QIF OPENING: {clean_text(ref, 80)}: a line transfers to its own account "
                                    f"({clean_text(category, 60)}: the opening balance of Quicken). It waits (flag !). "
                                    f"Map \"{clean_text(category, 60)}\" in categories to an equity account (for "
                                    "example Equity:Opening-Balances) to post it.")
            return extra
        if transfer and opts.transfer_account and for_account({k.casefold(): k for k in opts.accounts},
                                                              category[1:-1].strip().casefold()):
            # The other side is an account of this step too: both sides go to the clearing account, whatever the
            # map says ("[Checking]" there is for the opening balance in Checking).
            extra.update(to=opts.transfer_account, why="qif-transfer")
            return extra
        if target and double_transfer(category, target, opts):
            if ("double", category.casefold()) not in warned:
                warned.add(("double", category.casefold()))
                batch.alerts.append(f"QIF TRANSFER: {double_transfer(category, target, opts)}. Its lines wait "
                                    "(flag !).")
            return extra
        if target:
            extra.update(to=target, why=f"category:{clean_text(category, 60)}")
        elif transfer and opts.transfer_account:
            extra.update(to=opts.transfer_account, why="qif-transfer")
        return extra

    def _lines(self, rec: Record, ref: str, name: str, opts: Options, cats: dict, occurrences: dict,
               batch: Batch, warned: set[tuple[str, str]]) -> list[ImportedTxn]:
        """The lines of one record: one, or one for each split that adds up. Raise ValueError for a bad record."""
        f = rec.fields
        day = qif_date(f.get("D", ""), opts.date_format)
        amount = qif_amount(f.get("T") or f.get("U") or "", opts.decimal_comma)
        sign = Decimal(-1) if opts.invert_sign else Decimal(1)
        payee = clean_text(f.get("P", ""))
        memo = clean_text(f.get("M", ""))
        check = clean_text(f.get("N", ""), 40)
        # The hash input is identity, apart from the text that a person reads (bookbot.connectors.identity).
        text = " ".join((identity_text(f.get("P", "")) or identity_text(f.get("M", ""))).casefold().split())
        number = identity_text(f.get("N", ""), 40)
        key = "sha256:" + hashlib.sha256("|".join([day.isoformat(), canon(amount), number, text])
                                         .encode()).hexdigest()[:16]
        n = occurrences.get((ref, key), 0) + 1
        occurrences[(ref, key)] = n
        base = f"{self.source}:{ref}/{key}" + (f"-{n}" if n > 1 else "")
        extra: dict[str, str] = {}
        if check:
            extra["check"] = check
        cleared = CLEARED.get(f.get("C", "").strip().casefold(), "")
        if cleared:
            extra["cleared"] = cleared
        # P is the payee of the entry and M its narration, as Quicken shows them: a rule for the payee (rules.add)
        # matches it, and review.list shows it. With no P, the memo is the narration ("QIF entry" when both are empty).
        narration = memo if payee else (memo or "QIF entry")
        head = payee or None
        legs = self._splits(rec, amount, name, opts, batch)
        if len(legs) <= 1:  # No split, splits that do not add up (an alert), or one split: the line itself.
            category = category_of(legs[0][0].category if legs else "") or category_of(f.get("L", ""))
            return [ImportedTxn(import_id=base, account_ref=ref, date=day, amount=amount * sign,
                                currency=opts.currency, narration=narration, payee=head,
                                extra={**extra, **self._hint(category, ref, opts, cats, batch, warned)})]
        out = []
        for i, (split, value) in enumerate(legs, start=1):
            words = clean_text(split.memo)
            hint = self._hint(category_of(split.category), ref, opts, cats, batch, warned)
            out.append(ImportedTxn(
                import_id=f"{base}/s{i}", account_ref=ref, date=day, amount=value * sign, currency=opts.currency,
                narration=words or narration, payee=head,
                extra={**extra, "split": f"{i}/{len(legs)}", **hint}))
        return out

    def _splits(self, rec: Record, amount: Decimal, name: str, opts: Options,
                batch: Batch) -> list[tuple[Split, Decimal]]:
        """The splits of a record with their amounts, when they add up to the amount of the record. Else [] (and an
        alert when there are splits): the record posts as one line."""
        if not rec.splits:
            return []
        try:
            values = [qif_amount(s.amount, opts.decimal_comma) for s in rec.splits]
        except ValueError:
            batch.alerts.append(f"QIF SPLIT: {name}: line {rec.line} has a split with no valid amount. It was "
                                "imported as one line of its whole amount, to decide.")
            return []
        total = sum(values, Decimal(0))
        if total != amount:
            batch.alerts.append(f"QIF SPLIT: {name}: the splits of line {rec.line} add up to {format(total, 'f')}, not "
                                f"{format(amount, 'f')}. It was imported as one line of its whole amount, to decide.")
            return []
        return list(zip(rec.splits, values, strict=True))
