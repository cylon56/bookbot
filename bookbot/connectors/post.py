"""Shared posting: a Batch, the book and the rules give ledger text. No network.

The ledger is the state. Each imported entry has `import-id` metadata, and an id that the book has is never posted
again. So a run on another machine or a run on an old copy gives no duplicate. There is no side database.

  1. Index the book: every import-id, the ids of `custom "import-ignore"` entries, the open accounts, and the last
     balance entry of each account. The generated files are read too, so a file that the book does not load yet still
     counts.
  2. For each posted line with a new id:
     - in a closed year or a closed month: not posted, an alert;
     - the same account, amount and text as an entry whose id is gone from the response, within `rotation_days`:
       a possible duplicate (a service can change the ids of lines that it sent before). Not posted. A person decides;
     - else the rules give the other account. No rule: the unmatched account, flag "!", and a needs_decision item.
       A step with `profile: staged` posts every line with flag "!".
  3. Balances: a `balance` entry only when it holds on the book plus the new lines. Else an `observed-balance`
     custom entry and a BALANCE DRIFT alert. A wrong balance entry would fail check.all and undo the whole run.
  4. Pending lines (`pending: file`): notes in one file that each run writes again. A note changes no balance.

New entries go at the end of the generated file of their year, in a fixed order (date, account, import-id). An entry
that a person changed is never written again: its id is in the book. The same input gives the same text.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from beancount import loader
from beancount.core import data
from beancount.parser import parser

from bookbot.bean import quote
from bookbot.config import Book
from bookbot.connectors import Batch, ConnectorError, ImportedTxn, PostingOptions, clean_text
from bookbot.periods.closed import last_closed_year
from bookbot.periods.month_close import closed_months
from bookbot.rules import Candidate, Format, Profile, RuleSet, load_yaml
from bookbot.write.guard import WriteRejected, parse_proposed

IMPORT_ID = "import-id"
IGNORE_TYPE = "import-ignore"
OBSERVED_TYPE = "observed-balance"
HEADER = ("; Imported by bookbot ({source}). Generated: new entries are added at the end.\n"
          "; A person may change an entry: its import-id keeps it from coming back. To keep a deleted line out, add\n"
          '; custom "import-ignore" "<import-id>" to the book.\n')
PENDING_HEADER = ("; Pending lines from {source}, as notes. Each run writes this file again. A note changes no balance.\n")
# The rule file of a connector step: a payee pattern, optional filters, a target account, an optional narration.
RULE_FORMAT = Format(name="connector", match=("payee", "accounts", "amount", "since", "until"),
                     required=("id", "payee", "to"), extra=("narration",), default_action="post")
RULE_PROFILE = Profile(id="connector", text={"payee": ("payee", "narration")}, money_out="positive")
INCLUDE = re.compile(r'^include\s+"([^"]+)"', re.M)
NO_MATCH = re.compile(r'^File glob ".*" does not match any files$')


@dataclass
class Known:
    import_id: str
    date: dt.date
    amount: Decimal
    text: str


@dataclass
class Index:
    ids: set[str] = field(default_factory=set)
    ignored: set[str] = field(default_factory=set)
    opened: set[str] = field(default_factory=set)
    last_balance: dict[str, dt.date] = field(default_factory=dict)
    known: dict[str, list[Known]] = field(default_factory=lambda: defaultdict(list))  # book account -> imported lines
    entries: list = field(default_factory=list)
    loaded: set[str] = field(default_factory=set)  # The files that the book loads (absolute paths).
    closed_year: int | None = None
    closed_months: set[str] = field(default_factory=set)


@dataclass
class Result:
    files: dict[Path, str] = field(default_factory=dict)  # path -> the new whole text
    added: dict[Path, str] = field(default_factory=dict)  # path -> the text that was added (for a preview)
    counts: dict[str, int] = field(default_factory=dict)
    alerts: list[str] = field(default_factory=list)
    needs_decision: list[dict] = field(default_factory=list)


def _key(text: str) -> str:
    return " ".join(text.casefold().split())


def _id_of(entry) -> str:
    value = (entry.meta or {}).get(IMPORT_ID)
    return str(value) if value else ""


def _index_entries(idx: Index, entries) -> None:
    for e in entries:
        iid = _id_of(e)
        if iid:
            idx.ids.add(iid)
        if isinstance(e, data.Custom) and e.type == IGNORE_TYPE and e.values:
            idx.ignored.add(str(e.values[0].value))
        elif isinstance(e, data.Open):
            idx.opened.add(e.account)
        elif isinstance(e, data.Balance) or (isinstance(e, data.Custom) and e.type == OBSERVED_TYPE and e.values):
            account = e.account if isinstance(e, data.Balance) else str(e.values[0].value)
            if e.date > idx.last_balance.get(account, dt.date.min):
                idx.last_balance[account] = e.date  # A balance entry or an observation: the last check of the account.
        elif isinstance(e, data.Transaction) and iid:
            text = _key(" ".join(x for x in (e.payee, e.narration) if x))
            for p in e.postings:
                if p.units is not None and isinstance(p.units.number, Decimal):
                    idx.known[p.account].append(Known(iid, e.date, p.units.number, text))


def index_book(book: Book, generated: list[Path]) -> Index:
    """The index of the book, plus the entries of the generated files (a file that the book does not load yet)."""
    entries, errors, options = loader.load_file(str(book.main_path))
    errors = [e for e in errors if not NO_MATCH.match(str(e.message))]  # The first run makes the first file.
    if errors:
        raise ConnectorError(f"book {book.id} does not load ({len(errors)} errors): fix it first. "
                             + "; ".join(str(e.message) for e in errors[:3]))
    idx = Index(entries=entries, loaded={str(Path(p).resolve()) for p in options.get("include", [])})
    _index_entries(idx, entries)
    for path in generated:
        if path.exists() and str(path.resolve()) not in idx.loaded:
            extra, _, _ = parser.parse_file(str(path))
            idx.ids |= {i for i in (_id_of(e) for e in extra) if i}
    idx.closed_year = last_closed_year(book)
    idx.closed_months = closed_months(entries)
    return idx


def book_loads(book: Book, path: Path, idx: Index) -> bool:
    """True when the book loads the file: it does now, or an include of the main file matches its path."""
    if str(path.resolve()) in idx.loaded:
        return True
    main = book.main_path
    text = main.read_text() if main.exists() else ""
    return any(fnmatch.fnmatchcase(str(path.resolve()), str((main.parent / pattern).resolve()))
               for pattern in INCLUDE.findall(text))


def ledger_balance(entries, account: str, currency: str, on: dt.date, extra: list[tuple[dt.date, Decimal]]) -> Decimal:
    """The balance of one account (no sub-accounts) at the start of `on`, with the extra (date, amount) lines."""
    total = Decimal(0)
    for e in entries:
        if isinstance(e, data.Transaction) and e.date < on:
            for p in e.postings:
                if p.account == account and p.units is not None and p.units.currency == currency:
                    total += p.units.number
    return total + sum((a for d, a in extra if d < on), Decimal(0))


def _amount(n: Decimal) -> str:
    return str(n.quantize(Decimal("0.01")) if n.as_tuple().exponent > -2 else n)


def _closed(idx: Index, day: dt.date) -> bool:
    return (idx.closed_year is not None and day.year <= idx.closed_year) or day.strftime("%Y-%m") in idx.closed_months


def render_txn(t: ImportedTxn, account: str, other: str, flag: str, rule: str = "", narration: str = "") -> str:
    """The ledger text of one imported line. The text of the service is quoted on one line."""
    head = f"{t.date} {flag}"
    if t.payee:
        head += f" {quote(clean_text(t.payee), oneline=True)}"
    head += f" {quote(clean_text(narration or t.narration), oneline=True)}"
    lines = [head, f"  {IMPORT_ID}: {quote(t.import_id, oneline=True)}"]
    if rule:
        lines.append(f"  rule: {quote(rule, oneline=True)}")
    if narration and narration != t.narration:
        lines.append(f"  raw-description: {quote(clean_text(t.narration), oneline=True)}")
    if t.transacted and t.transacted != t.date:
        lines.append(f"  transacted: {t.transacted}")
    amount = _amount(t.amount)
    neg = _amount(-t.amount)
    lines += [f"  {account:<40} {amount:>12} {t.currency}", f"  {other:<40} {neg:>12} {t.currency}"]
    return "\n".join(lines) + "\n"


def load_rules(root: Path, opts: PostingOptions) -> RuleSet | None:
    return load_yaml(root / opts.rules, RULE_FORMAT, RULE_PROFILE) if opts.rules else None


def _rotations(new: list[tuple[ImportedTxn, str]], idx: Index, seen: set[str], window_start: dt.date | None,
               days: int) -> dict[str, str]:
    """New lines that may be old lines under a new id: new import-id -> old import-id. An old line counts only when
    its id is not in the response and its date is inside the window (else it is simply too old to be in the
    response). Lines pair one to one, nearest date first, so three equal charges stay three."""
    if days <= 0:
        return {}
    used: set[str] = set()
    out: dict[str, str] = {}
    start = (window_start or dt.date.min) + dt.timedelta(days=1)
    for t, account in sorted(new, key=lambda x: (x[0].date, x[0].import_id)):
        text = _key(" ".join(x for x in (t.payee, t.narration) if x))
        options = [k for k in idx.known.get(account, [])
                   if k.import_id not in seen and k.import_id not in used and k.date >= start
                   and k.amount == t.amount and k.text == text and abs((k.date - t.date).days) <= days]
        if options:
            best = min(options, key=lambda k: (abs((k.date - t.date).days), k.import_id))
            used.add(best.import_id)
            out[t.import_id] = best.import_id
    return out


def post(batch: Batch, book: Book, root: Path, opts: PostingOptions, *, source: str, profile: str = "",
         writes: list[str] | None = None, today: dt.date | None = None) -> Result:
    """The ledger text for a Batch. Pure apart from reading the book and the rule file: nothing is written here."""
    today = today or dt.date.today()
    res = Result(alerts=list(batch.alerts))
    counts = defaultdict(int, batch.counts)
    year_paths = sorted({root / opts.out.replace("{year}", str(t.date.year)) for t in batch.txns if not t.pending})
    year_paths += [root / opts.out.replace("{year}", str(b.on.year)) for b in batch.balances]
    idx = index_book(book, year_paths)
    rules = load_rules(root, opts)

    def mapped(ref: str):
        m = opts.accounts.get(ref)
        if m is None:
            return None
        missing = [a for a in (m.account,) if a not in idx.opened]
        if missing:
            res.alerts.append(f"NOT OPEN: {m.account} (mapped from {source} account {ref}) is not open in book "
                              f"{book.id}. Its lines are not imported.")
            return None
        return m

    # 1. Lines.
    fresh: list[tuple[ImportedTxn, str]] = []
    alerted: set[str] = set()
    for t in batch.txns:
        if t.pending:
            continue
        m = mapped(t.account_ref) if t.account_ref not in alerted else None
        if m is None:
            alerted.add(t.account_ref)
            continue
        if t.import_id in idx.ignored:
            counts["ignored"] += 1
        elif t.import_id in idx.ids:
            counts["dupes"] += 1
        elif _closed(idx, t.date):
            counts["closed"] += 1
        else:
            fresh.append((t, m.account))
    if counts["closed"]:
        res.alerts.append(f"CLOSED PERIOD: {counts['closed']} new line(s) in a closed year or month were not imported. "
                          "A person must add them.")
    rotated = _rotations(fresh, idx, batch.seen, batch.window_start, opts.rotation_days)
    entries: list[tuple[tuple, str, ImportedTxn]] = []
    new_lines: dict[str, list[tuple[dt.date, Decimal]]] = defaultdict(list)
    for t, account in fresh:
        if t.import_id in rotated:
            counts["suspect"] += 1
            res.needs_decision.append({
                "id": t.import_id, "kind": "possible-duplicate", "basis": [rotated[t.import_id]],
                "draft": f"{t.date} {account} {_amount(t.amount)} {t.currency} {clean_text(t.narration, 80)!r}: the "
                         f"same line as {rotated[t.import_id]}, whose id is gone. If it is a new line, post it by hand. "
                         f'If it is the same line, add custom "import-ignore" "{t.import_id}".'})
            continue
        cand = Candidate(text={"payee": clean_text(t.payee or ""), "narration": t.narration}, account=account,
                         amount=-t.amount, date=t.date)
        rule = rules.first_match(cand) if rules else None
        other = (rules.target(rule, cand) if rule else None) or (opts.unmatched_out if t.amount < 0 else opts.unmatched_in)
        if other not in idx.opened:
            res.alerts.append(f"NOT OPEN: {other} is not open in book {book.id}. Line {t.import_id} is not imported.")
            continue
        flag = "*" if rule and profile != "staged" else "!"
        text = render_txn(t, account, other, flag, rule.id if rule else "",
                          str(rule.extra.get("narration") or "") if rule else "")
        entries.append(((t.date, account, t.import_id), text, t))
        new_lines[account].append((t.date, t.amount))
        counts["new"] += 1
        if rule is None:
            counts["unmatched"] += 1
            if len(res.needs_decision) < 50:
                res.needs_decision.append({"id": t.import_id, "kind": "categorize", "basis": [],
                                           "draft": text.rstrip("\n")})
    # 2. Balances.
    pending_refs = {t.account_ref for t in batch.txns if t.pending}
    for b in sorted(batch.balances, key=lambda b: (b.on, b.account_ref)):
        m = opts.accounts.get(b.account_ref)
        if m is None or not m.balances or opts.balances == "off" or m.account not in idx.opened:
            continue
        if b.account_ref in pending_refs:
            counts["balances_held"] += 1  # A pending line may be in the balance of the service.
            continue
        bid = f"{source}-balance:{b.account_ref}/{b.on}"
        oid = f"{source}-observed:{b.account_ref}/{b.on}"
        if bid in idx.ids or oid in idx.ids or _closed(idx, b.on):
            continue
        book_amount = ledger_balance(idx.entries, m.account, b.currency, b.on, new_lines[m.account])
        holds = book_amount.quantize(Decimal("0.01")) == b.amount.quantize(Decimal("0.01"))
        if not holds:  # Each run says it. An entry is written at most once in balance_every_days.
            counts["balances_drift"] += 1
            res.alerts.append(f"BALANCE DRIFT: {m.account}: {source} {_amount(b.amount)} {b.currency}, "
                              f"book {_amount(book_amount)} {b.currency} at the start of {b.on}")
        last = idx.last_balance.get(m.account)
        if last and (b.on - last).days < opts.balance_every_days:
            continue
        if holds and opts.balances == "verify":
            text = f"{b.on} balance {m.account:<40} {_amount(b.amount):>12} {b.currency}\n  {IMPORT_ID}: {quote(bid)}\n"
            counts["balances_ok"] += 1
        else:
            text = (f'{b.on} custom "{OBSERVED_TYPE}" {m.account} {_amount(b.amount)} {b.currency}\n'
                    f"  {IMPORT_ID}: {quote(oid)}\n  ledger: {quote(_amount(book_amount) + ' ' + b.currency)}\n")
        entries.append(((b.on, m.account, "~" + bid), text, None))
    # 3. Write the text, per file.
    by_path: dict[Path, list[str]] = defaultdict(list)
    for key, text, _ in sorted(entries, key=lambda x: x[0]):
        by_path[root / opts.out.replace("{year}", str(key[0].year))].append(text)
    for path, texts in by_path.items():
        _check_path(path, root, writes, book, idx)
        block = "\n".join(texts)
        _guard(block)
        old = path.read_text() if path.exists() else HEADER.format(source=source)
        res.files[path] = old.rstrip("\n") + "\n\n" + block
        res.added[path] = block
    if not res.files and not _any_file(root, opts.out):
        # A first run with no new entry still makes the file of this year, so that the include of the book matches.
        path = root / opts.out.replace("{year}", str(today.year))
        _check_path(path, root, writes, book, idx)
        res.files[path] = HEADER.format(source=source)
    # 4. Pending notes.
    if opts.pending == "file" and opts.pending_out:
        path = root / opts.pending_out
        notes = []
        for t in sorted((t for t in batch.txns if t.pending), key=lambda t: (t.date, t.import_id)):
            m = opts.accounts.get(t.account_ref)
            if m is None or m.account not in idx.opened:
                continue
            what = clean_text(" ".join(x for x in (t.payee, t.narration) if x), 120)
            notes.append(f"{t.date} note {m.account} {quote(f'Pending: {what} {_amount(t.amount)} {t.currency}', oneline=True)}\n"
                         f"  {IMPORT_ID}: {quote(t.import_id.replace(source + ':', source + '-pending:', 1))}\n")
            counts["pending"] += 1
        text = PENDING_HEADER.format(source=source) + ("\n" + "\n".join(notes) if notes else "")
        if (path.read_text() if path.exists() else None) != text:
            _check_path(path, root, writes, book, idx)
            if notes:
                _guard("\n".join(notes))
            res.files[path] = text
            res.added[path] = "\n".join(notes)
    else:
        counts["pending"] += sum(1 for t in batch.txns if t.pending)
    res.counts = dict(counts)
    return res


def _any_file(root: Path, out: str) -> bool:
    return any(root.glob(out.replace("{year}", "[0-9][0-9][0-9][0-9]")))


def _check_path(path: Path, root: Path, writes: list[str] | None, book: Book, idx: Index) -> None:
    rel = path.resolve().relative_to(root.resolve()).as_posix()
    if writes is not None and not any(fnmatch.fnmatchcase(rel, g) for g in writes):
        raise ConnectorError(f"{rel} is not in the `writes` of the step. Add a glob for it to sources.yaml")
    if not book_loads(book, path, idx):
        try:
            folder = Path(rel).parent.relative_to(Path(book.main).parent).as_posix()
        except ValueError:
            folder = Path(rel).parent.as_posix()
        raise ConnectorError(f"book {book.id} does not load {rel}. Add an include for it to {book.main}, for "
                             f'example: include "{folder}/*.beancount"')


def _guard(text: str) -> None:
    try:
        parse_proposed(text, allowed_custom=(OBSERVED_TYPE,))
    except WriteRejected as e:
        raise ConnectorError(f"the generated text was refused by the write guard: {e}") from None
