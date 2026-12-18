"""OFX and QFX files: bank and card statements that most banks still let you download. No network, no extra package.

The parser reads OFX 1 (SGML: a leaf tag has no end tag) and OFX 2 (XML). QFX and QBO are OFX with one more header.
It reads bank statements (STMTRS) and card statements (CCSTMTRS). An investment statement (INVSTMTRS) gives an alert:
use a beangulp importer for it.

  options:
    files: ["data/inbox/ofx/*.ofx", "data/inbox/ofx/*.qfx"]
    accounts: {checking-1234: {account: Assets:Bank:Checking}, card-9876: {account: Liabilities:Card}}

The account key is the account type and the last `account_digits` characters of the account number (for example
`checking-1234` or `card-9876`). So the full number is not in sources.yaml or in the ledger. Set `account_digits: 0`
to use the whole number.

The import-id is `ofx:<account>/<FITID>`. The bank gives FITID to each line, and it does not change between
downloads. A bank that changes it is rare: set `id: hash` to use the CSV scheme (a hash of the date, the amount and
the name) in its place.

The balance (LEDGERBAL) is asserted at the start of its day: the balance less the lines of that day in the file.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Literal, TypeAlias

from pydantic import Field

from bookbot.connectors import (
    CURRENCY,
    BalanceObs,
    Batch,
    FetchContext,
    ImportedTxn,
    PostingOptions,
    Snapshot,
    amount_of,
    clean_text,
)
from bookbot.connectors.csvfile import read_files
from bookbot.connectors.identity import for_account, identity_text, is_ignored

TAG = re.compile(r"<(/?)([A-Za-z0-9._]+)>([^<]*)")
# The leaf elements that this connector reads, and others of a statement. A leaf with no value (`<MEMO>` and then the
# next tag) stays a leaf: it does not open an aggregate that would hide the fields after it.
LEAVES = frozenset("""
    ACCTID ACCTKEY ACCTTYPE BALAMT BANKID BRANCHID CHECKNUM CODE CORRECTACTION CORRECTFITID CURDEF CURRATE CURSYM
    DTACCTUP DTASOF DTAVAIL DTEND DTPOSTED DTSERVER DTSTART DTUSER EXTDNAME FID FITID INTU.BID INTU.USERID LANGUAGE
    MEMO MESSAGE NAME ORG PAYEEID REFNUM SEVERITY SIC SRVRTID TRNAMT TRNTYPE TRNUID
""".split())
MAX_DEPTH = 64  # A real statement nests about 8 deep.


class Options(PostingOptions):
    files: list[str]  # Globs, from the repo root (or absolute, or with ~).
    account_digits: int = Field(4, ge=0, le=34)  # 0: the whole account number.
    id: Literal["fitid", "hash"] = "fitid"
    max_file_mb: int = Field(20, ge=1, le=200)
    raw_keep_days: int = Field(90, ge=1)


# The parser.


@dataclass
class Node:
    name: str
    value: str | None = None
    children: list[Node] = field(default_factory=list)

    def get(self, *path: str) -> Node | None:
        node: Node | None = self
        for name in path:
            node = next((c for c in node.children if c.name == name), None) if node else None
        return node

    def text(self, *path: str) -> str:
        node = self.get(*path)
        return (node.value or "") if node else ""

    def all(self, name: str) -> list[Node]:
        """Every node with this name under this one, in document order. No recursion."""
        out, todo = [], list(reversed(self.children))
        while todo:
            c = todo.pop()
            if c.name == name:
                out.append(c)
            todo += reversed(c.children)
        return out


def parse(text: str) -> Node:
    """The tree of an OFX file. A tag with text is a leaf, and so is a tag of LEAVES with no text. Another tag with no
    text opens an aggregate, which its end tag closes. An end tag with no open tag (a leaf in OFX 2) is skipped.
    Raise ValueError for a file with no <OFX> tag or nested deeper than MAX_DEPTH."""
    start = text.upper().find("<OFX>")
    if start < 0:
        raise ValueError("no <OFX> tag")
    root = Node("ROOT")
    stack = [root]
    for m in TAG.finditer(text, start):
        closing, name, value = m.group(1), m.group(2).upper(), m.group(3).strip()
        if closing:
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].name == name:
                    del stack[i:]
                    break
            continue
        node = Node(name, html.unescape(value) if value else None)
        stack[-1].children.append(node)
        if not value and name not in LEAVES:
            if len(stack) > MAX_DEPTH:
                raise ValueError(f"nested more than {MAX_DEPTH} deep")
            stack.append(node)
    return root


def ofx_date(text: str) -> dt.date:
    """The day of an OFX date-time: YYYYMMDD, then an optional time and zone ("20261204120000.000[-5:EST]")."""
    return dt.datetime.strptime(text.strip()[:8], "%Y%m%d").date()


def ofx_amount(text: str) -> Decimal:
    """An OFX amount. Raise ValueError for text that is not a finite number (NaN, Infinity)."""
    s = text.strip()
    if "," in s and "." not in s:
        s = s.replace(",", ".")  # OFX allows a comma as the decimal sign.
    return amount_of(s)


def account_kind(card: bool, acct_type: str) -> str:
    """The first part of an account key (`checking-1234`), also for connectors.peek. Identity: it is in each id."""
    return "card" if card else (identity_text(acct_type, 20).lower() or "bank")


def currency_of(curdef: str) -> str:
    """The currency of a statement, also for connectors.peek. A statement is read or not read by it, so it stays as it
    was in 0.6.0, like an id."""
    return identity_text(curdef, 10).upper() or "USD"


# The connector.


@dataclass
class _Statement:
    ref: str
    currency: str
    txns: list[ImportedTxn]
    balance: tuple[dt.date, Decimal] | None


class Ofx:
    name = "ofx"
    source = "ofx"
    needs_secret = False
    offline = True  # It reads local files only: a dry run of pipeline.execute previews it.
    Options: TypeAlias = Options

    def fetch(self, ctx: FetchContext) -> Snapshot:
        opts = ctx.options
        return read_files(ctx, self.name, opts.files, opts.max_file_mb, "utf-8")

    def normalize(self, snap: Snapshot, opts: Options) -> Batch:
        """The records of a snapshot. Pure."""
        batch = Batch(alerts=list(snap.alerts), skipped=snap.skipped)
        balances: dict[str, tuple[dt.date, int, Decimal, str]] = {}
        unmapped: set[str] = set()
        first_day: dt.date | None = None
        taken: set[str] = set()
        for number, r in enumerate(snap.responses):
            if r.get("what") != "file" or not isinstance(r.get("body"), str):
                continue
            name = str((r.get("params") or {}).get("name") or "?")
            try:
                tree = parse(r["body"])
            except (ValueError, RecursionError) as e:
                why = f" ({e})" if isinstance(e, ValueError) else ""
                batch.alerts.append(f"OFX: {name} is not an OFX file{why}. It was not read.")
                continue
            for status in tree.all("STATUS"):
                code = status.text("CODE")
                if code and code != "0":
                    batch.alerts.append(f"OFX: {name}: the bank says {clean_text(status.text('SEVERITY'), 20)} "
                                        f"{clean_text(code, 10)} {clean_text(status.text('MESSAGE'), 120)}".rstrip()
                                        + ".")
            if tree.all("INVSTMTRS"):
                batch.alerts.append(f"OFX: {name} has an investment statement. This connector reads bank and card "
                                    "statements only. Use a beangulp importer for it.")
            for st in self._statements(tree, name, opts, batch):
                for t in st.txns:
                    if t.import_id in taken:
                        continue  # The same line in two files (two downloads that overlap).
                    taken.add(t.import_id)
                    batch.seen.add(t.import_id)
                    first_day = min(first_day or t.date, t.date)
                    if is_ignored(opts.ignore_accounts, st.ref):
                        continue
                    m = for_account(opts.accounts, st.ref)
                    if m is None:
                        unmapped.add(st.ref)
                        continue
                    sign = Decimal(-1) if m.invert else Decimal(1)
                    batch.txns.append(ImportedTxn(
                        import_id=t.import_id, account_ref=st.ref, date=t.date, amount=t.amount * sign,
                        currency=m.currency or st.currency, narration=t.narration, transacted=t.transacted,
                        extra=t.extra))
                m = for_account(opts.accounts, st.ref)
                if st.balance and m is not None and not is_ignored(opts.ignore_accounts, st.ref):
                    day, amount = st.balance
                    sign = Decimal(-1) if m.invert else Decimal(1)
                    lines = sum((t.amount for t in st.txns if t.date == day), Decimal(0))
                    if st.ref not in balances or (day, number) > balances[st.ref][:2]:
                        balances[st.ref] = (day, number, (amount - lines) * sign, m.currency or st.currency)
        for ref in sorted(unmapped):
            batch.counts["unmapped"] = batch.counts.get("unmapped", 0) + 1
            batch.alerts.append(f"NOT MAPPED: OFX account {clean_text(ref)}. Map it in the step options (accounts), "
                                "or list it in ignore_accounts.")
        for ref, (day, _, amount, cur) in sorted(balances.items()):
            batch.balances.append(BalanceObs(account_ref=ref, on=day, amount=amount, currency=cur))
        batch.window_start = first_day
        return batch

    def _statements(self, tree: Node, name: str, opts: Options, batch: Batch) -> list[_Statement]:
        out = []
        for st in tree.all("STMTRS") + tree.all("CCSTMTRS"):
            card = st.name == "CCSTMTRS"
            acct = st.get("CCACCTFROM" if card else "BANKACCTFROM")
            number = re.sub(r"\s+", "", acct.text("ACCTID") if acct else "")
            if not number or acct is None:  # No ACCTFROM gives no number: the second test only narrows acct.
                batch.alerts.append(f"OFX: {name}: a statement has no account number. It was not read.")
                continue
            kind = account_kind(card, acct.text("ACCTTYPE"))
            ref = f"{kind}-{number[-opts.account_digits:] if opts.account_digits else number}"
            currency = currency_of(st.text("CURDEF"))
            if not CURRENCY.match(currency):
                batch.alerts.append(f"OFX: {name}: the currency {currency!r} is not valid. It was not read.")
                continue
            txns: list[ImportedTxn] = []
            seen: dict[str, tuple[dt.date, Decimal, str]] = {}
            counts: dict[str, int] = {}
            bad = 0
            for t in st.all("STMTTRN"):
                try:
                    day = ofx_date(t.text("DTPOSTED"))
                    amount = ofx_amount(t.text("TRNAMT"))
                except (ValueError, InvalidOperation):
                    bad += 1
                    continue
                payee = t.text("NAME") or t.text("PAYEE", "NAME")
                memo = t.text("MEMO")
                words = " ".join(x for x in (payee, memo if memo != payee else "") if x)
                text = clean_text(words) or "(no description)"
                same = identity_text(words) or "(no description)"  # The text for the hash and for an equal line.
                user = t.text("DTUSER")
                try:
                    transacted = ofx_date(user) if user else None
                except ValueError:
                    transacted = None
                fitid = identity_text(t.text("FITID"), 80)
                if opts.id == "hash" or not fitid:
                    key = "sha256:" + hashlib.sha256(f"{day}|{amount.normalize():f}|{' '.join(same.casefold().split())}"
                                                     .encode()).hexdigest()[:16]
                else:
                    key = fitid
                extra = {k: clean_text(t.text(tag), 40) for k, tag in (("type", "TRNTYPE"), ("check", "CHECKNUM"))
                         if t.text(tag)}
                txn = ImportedTxn(import_id="", account_ref=ref, date=day, amount=amount, currency=currency,
                                  narration=text, transacted=transacted, extra=extra)
                old = seen.get(key)
                by_fitid = opts.id == "fitid" and bool(fitid)
                if by_fitid and old == (day, amount, same):
                    continue  # The same line twice in one statement. With `id: hash`, equal lines stay apart.
                counts[key] = counts.get(key, 0) + 1
                if counts[key] > 1 and by_fitid:
                    batch.alerts.append(f"OFX: {name}: the FITID {clean_text(fitid, 80)} is on two different lines. "
                                        "The second one gets the id ...-2. Check it.")
                seen[key] = (day, amount, same)
                iid = f"{self.source}:{ref}/{key}" + (f"-{counts[key]}" if counts[key] > 1 else "")
                txns.append(replace(txn, import_id=iid))
            if bad:
                batch.alerts.append(f"OFX: {name}: {bad} line(s) of {ref} with no valid date or amount were not read.")
            balance = None
            ledger = st.get("LEDGERBAL")
            if ledger and ledger.text("BALAMT") and ledger.text("DTASOF"):
                try:
                    balance = (ofx_date(ledger.text("DTASOF")), ofx_amount(ledger.text("BALAMT")))
                except (ValueError, InvalidOperation):
                    batch.alerts.append(f"OFX: {name}: the balance of {ref} is not valid. It was not read.")
            out.append(_Statement(ref, currency, txns, balance))
        return out
