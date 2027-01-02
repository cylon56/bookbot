"""Shared posting: a Batch, the book and the rules give ledger text. No network.

The ledger is the state. Each imported entry has `import-id` metadata, and an id that the book has is never posted
again. So a run on another machine or a run on an old copy gives no duplicate. There is no side database.

  1. Index the book: every import-id, the ids of `custom "import-ignore"` entries, the open accounts, the last
     balance entry of each account, and the account remaps (`custom "<source>-remap" "<old>" "<new>"`). The generated
     files are read too, so a file that the book does not load yet still counts. A remap makes an old account ref and
     its new ref one account: each id is compared in its newest form (Remaps.id).
  2. For each posted line with a new id (a line whose id is twice in the batch is taken once):
     - in a closed year or a closed month: not posted, an alert;
     - dated more than FUTURE_DAYS after today: not posted, one FUTURE DATE alert for each account (a balance too);
     - dated before the `open` of one of its two accounts, or after its `close`: not posted, a NOT OPEN alert with
       the date. The other lines are posted. (The book would not load, and the run would be undone.)
     - the same account, amount and text as an entry whose id is gone from the response, within `rotation_days`:
       a possible duplicate (a service can change the ids of lines that it sent before). Not posted. A person decides;
     - else the rules give the other account. No rule: the unmatched account, flag "!", and a needs_decision item.
       A step with `profile: staged` posts every line with flag "!".
  3. Balances: a `balance` entry only when it holds on the book plus the new lines. Else an `observed-balance`
     custom entry and a BALANCE DRIFT alert. A wrong balance entry would fail check.all and undo the whole run. The
     sum is Beancount's: the account and its sub-accounts, and both legs of each new line. When the account has no
     starting balance in the book (has_start), the alert says so in plain words and asks for it.
  4. Pending lines (`pending: file`): notes in one file that each run writes again. A note changes no balance.
  5. Late lines: a new line dated before a `balance` entry of the book on one of its accounts (or a parent account)
     changes that balance. A LATE LINE alert names the line and the balance date, and the step report lists it in
     `late_lines`. If check.all then fails on that balance, late_line_causes() names the line as the likely cause.
     Nothing in the book is changed to make the balance hold: a person decides.

New entries go at the end of the generated file of their year, in a fixed order (date, account, import-id). An entry
that a person changed is never written again: its id is in the book. The same input gives the same text.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from beancount import loader
from beancount.core import data
from beancount.parser import parser

from bookbot.bean import is_uncategorized, quote
from bookbot.config import Book
from bookbot.connectors import (
    META_KEY,
    RESERVED_EXTRA_META,
    Batch,
    ConnectorError,
    ImportedTxn,
    PostingOptions,
    amount_of,
    clean_text,
)
from bookbot.connectors.identity import LEGACY, for_account, legacy_id
from bookbot.periods.closed import last_closed_year
from bookbot.periods.month_close import closed_months
from bookbot.rules import Candidate, Format, Profile, RuleSet, load_yaml
from bookbot.write.guard import Validator, WriteRejected, parse_proposed

IMPORT_ID = "import-id"
IGNORE_TYPE = "import-ignore"
REMAP_SUFFIX = "-remap"  # custom "<source>-remap" "<old account ref>" "<new account ref>"
OBSERVED_TYPE = "observed-balance"
FUTURE_DAYS = 60  # A line or a balance dated later than this after today is a wrong date, not a scheduled payment.
NEEDS_MAX = 50  # The most items of needs_decision, of all kinds together. waiting_total counts every line.
HEADER = ("; Imported by bookbot ({source}). Generated: new entries are added at the end.\n"
          "; A person may change an entry: its import-id keeps it from coming back. To keep a deleted line out, add\n"
          '; custom "import-ignore" "<import-id>" to the book.\n')
PENDING_HEADER = ("; Pending lines from {source}, as notes. Each run writes this file again. "
                  "A note changes no balance.\n")
# The rule file of a connector step: a payee pattern (or a whole payee text, payee_exact), optional filters, a target
# account, an optional narration.
RULE_FORMAT = Format(name="connector", match=("payee", "payee_exact", "accounts", "amount", "since", "until"),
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
    open_dates: dict[str, dt.date] = field(default_factory=dict)
    close_dates: dict[str, dt.date] = field(default_factory=dict)
    last_balance: dict[str, dt.date] = field(default_factory=dict)
    known: dict[str, list[Known]] = field(default_factory=lambda: defaultdict(list))  # book account -> imported lines
    entries: list = field(default_factory=list)
    loaded: set[str] = field(default_factory=set)  # The files that the book loads (absolute paths).
    closed_year: int | None = None
    closed_months: set[str] = field(default_factory=set)
    remaps: list[tuple[dt.date, str, str, str]] = field(default_factory=list)  # (date, custom type, old ref, new ref)


class Remaps:
    """The account refs that a service changed, from `custom "<source>-remap" "<old>" "<new>"` entries of the book.

    ref() gives the newest ref of an account (it follows a chain: A -> B -> C gives C for each). id() gives an
    import-id "<source>:<ref>/<line id>" (or "<source>-balance:...", "<source>-pending:...") with the newest ref, so
    that an id booked under the old ref and the same line under the new ref compare equal. Other ids do not change."""

    def __init__(self, source: str, pairs: dict[str, str] | None = None) -> None:
        self.source = source
        self.pairs = dict(pairs or {})

    @classmethod
    def of(cls, idx: Index, source: str) -> Remaps:
        pairs: dict[str, str] = {}
        for _, kind, old, new in sorted(idx.remaps):
            if kind == source + REMAP_SUFFIX and old != new:
                pairs[old] = new  # A later remap of the same old ref wins.
        return cls(source, pairs)

    def ref(self, ref: str) -> str:
        seen = [ref]
        while ref in self.pairs:
            ref = self.pairs[ref]
            if ref in seen:  # A loop (written by hand: simplefin.remap refuses one). One fixed answer for each member.
                return min(seen)
            seen.append(ref)
        return ref

    def id(self, import_id: str) -> str:
        head, sep, rest = import_id.partition(":")
        if not self.pairs or not sep or not (head == self.source or head.startswith(self.source + "-")):
            return import_id
        ref, slash, tail = rest.partition("/")
        return f"{head}:{self.ref(ref)}/{tail}" if slash else import_id

    def same(self, a: str, b: str) -> bool:
        return self.ref(a) == self.ref(b)


def apply_remaps(opts: PostingOptions, remaps: Remaps) -> PostingOptions:
    """The options with the mapping of each old ref given to its new ref too (unless the step maps the new ref
    itself). So after a remap a person changes nothing in sources.yaml."""
    if not remaps.pairs:
        return opts
    accounts, ignore = dict(opts.accounts), list(opts.ignore_accounts)
    for old in sorted(remaps.pairs):
        new = remaps.ref(old)
        if new in accounts or new in ignore:
            continue
        if old in accounts:
            accounts[new] = accounts[old]
        elif old in ignore:
            ignore.append(new)
    return opts.model_copy(update={"accounts": accounts, "ignore_accounts": ignore})


@dataclass
class Result:
    files: dict[Path, str] = field(default_factory=dict)  # path -> the new whole text
    added: dict[Path, str] = field(default_factory=dict)  # path -> the text that was added (for a preview)
    counts: dict[str, int] = field(default_factory=dict)
    alerts: list[str] = field(default_factory=list)
    needs_decision: list[dict] = field(default_factory=list)  # At most NEEDS_MAX of the lines that wait: a preview.
    late_lines: list[dict] = field(default_factory=list)  # See late_lines().
    # All the lines that wait, also those that needs_decision leaves out. None: count the list. The last field: a
    # connector outside bookbot may give the ones above by position.
    waiting_total: int | None = None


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
        elif isinstance(e, data.Custom) and e.type.endswith(REMAP_SUFFIX) and len(e.values) >= 2:
            idx.remaps.append((e.date, e.type, str(e.values[0].value), str(e.values[1].value)))
        elif isinstance(e, data.Open):
            idx.opened.add(e.account)
            idx.open_dates[e.account] = e.date
        elif isinstance(e, data.Close):
            idx.close_dates[e.account] = e.date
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
            more = Index()
            _index_entries(more, extra)
            idx.ids |= more.ids
            idx.ignored |= more.ignored
            idx.remaps += more.remaps
    idx.closed_year = last_closed_year(book)
    idx.closed_months = closed_months(entries)
    return idx


def generated_files(root: Path, opts: PostingOptions) -> list[Path]:
    """The generated files of the step that exist (each year of `out`)."""
    return sorted(root.glob(opts.out.replace("{year}", "[0-9][0-9][0-9][0-9]")))


def book_loads(book: Book, path: Path, idx: Index) -> bool:
    """True when the book loads the file: it does now, or an include of the main file matches its path."""
    if str(path.resolve()) in idx.loaded:
        return True
    main = book.main_path
    text = main.read_text(encoding="utf-8") if main.exists() else ""
    return any(fnmatch.fnmatchcase(str(path.resolve()), str((main.parent / pattern).resolve()))
               for pattern in INCLUDE.findall(text))


def _under(account: str, parent: str) -> bool:
    return account == parent or account.startswith(parent + ":")


def has_start(entries, account: str) -> bool:
    """True when the book gives the account (or one below it) a starting balance: a transaction that touches it and an
    Equity account (as Equity:Opening-Balances does), or a pad entry. A drift of an account without one is most
    likely its starting balance."""
    for e in entries:
        if isinstance(e, data.Pad) and _under(e.account, account):
            return True
        if isinstance(e, data.Transaction) and any(_under(p.account, account) for p in e.postings) and any(
                p.account.split(":")[0] == "Equity" for p in e.postings):
            return True
    return False


def drift_words(account: str, bank: Decimal, book: Decimal, currency: str) -> str:
    """The plain words after a BALANCE DRIFT of an account with no starting balance (has_start). The amounts in it
    are those that alert_key turns into a mark, so the key stays the same while they move."""
    return (f". The book has no starting balance for {account}, so it counts from zero: the difference, "
            f"{_amount(bank - book)} {currency}, is most likely what was in it before its first line. Please give the "
            "balance on the day before the first line (ask Claude to add the starting balance), and this alert goes "
            "away")


def ledger_balance(entries, account: str, currency: str, on: dt.date, extra: list[tuple[dt.date, Decimal]]) -> Decimal:
    """The balance of an account at the start of `on`, as a Beancount `balance` entry counts it: the account and its
    sub-accounts. extra: (date, amount) lines that are not in `entries` yet."""
    total = Decimal(0)
    for e in entries:
        if isinstance(e, data.Transaction) and e.date < on:
            for p in e.postings:
                if _under(p.account, account) and p.units is not None and p.units.currency == currency:
                    number = p.units.number
                    if number is None:  # A loaded book has every number; None raised TypeError on the sum before.
                        raise TypeError(f"a posting of {p.account} on {e.date} has no number")
                    total += number
    return total + sum((a for d, a in extra if d < on), Decimal(0))


def _exponent(n: Decimal) -> int:
    """The exponent of a finite amount. NaN or infinity: TypeError, as comparing its 'n'/'N'/'F' exponent did."""
    exponent = n.as_tuple().exponent
    if not isinstance(exponent, int):
        raise TypeError(f"not a finite amount: {n}")
    return exponent


def _amount(n: Decimal) -> str:
    """Plain digits, at least two after the point: never an exponent ("1E-7"), which Beancount cannot read."""
    return format(n.quantize(Decimal("0.01")) if _exponent(n) > -2 else n, "f")


def inactive(idx: Index, account: str, day: dt.date) -> str:
    """Why an entry of `day` cannot use the account, as Beancount sees it: "" when it can. An `open` comes before the
    entries of its day, and a `close` after them."""
    opens, closes = idx.open_dates.get(account), idx.close_dates.get(account)
    if opens is not None and day < opens:
        return f"{account} opens on {opens}"
    if closes is not None and day > closes:
        return f"{account} was closed on {closes}"
    return ""


def _good(n: Decimal) -> bool:
    """A finite amount that is not too big for the ledger (a connector of a plugin may skip amount_of)."""
    try:
        amount_of(n)
    except ValueError:
        return False
    return True


def _closed(idx: Index, day: dt.date) -> bool:
    return ((idx.closed_year is not None and day.year <= idx.closed_year)
            or f"{day.year:04d}-{day.month:02d}" in idx.closed_months)


def render_txn(t: ImportedTxn, account: str, other: str, flag: str, rule: str = "", narration: str = "",
               category: str = "", extra_meta: Iterable[str] = ()) -> str:
    """The ledger text of one imported line. The text of the service is quoted on one line. category: the category
    of the app (a csv preset) that the category map did not have, kept as metadata for the person who decides.
    extra_meta: declared metadata keys from t.extra to emit safely (sanitized)."""
    head = f"{t.date} {flag}"
    if t.payee:
        head += f" {quote(clean_text(t.payee), oneline=True)}"
    head += f" {quote(clean_text(narration or t.narration), oneline=True)}"
    lines = [head, f"  {IMPORT_ID}: {quote(t.import_id, oneline=True)}"]
    emitted = set(RESERVED_EXTRA_META)
    if rule:
        lines.append(f"  rule: {quote(rule, oneline=True)}")
    if narration and narration != t.narration:
        lines.append(f"  raw-description: {quote(clean_text(t.narration), oneline=True)}")
    if t.transacted and t.transacted != t.date:
        lines.append(f"  transacted: {t.transacted}")
    if category:
        lines.append(f"  category: {quote(clean_text(category, 80), oneline=True)}")
    for key in extra_meta:
        if not META_KEY.fullmatch(key) or key in emitted:
            continue
        raw = t.extra.get(key)
        if raw is None:
            continue
        val = clean_text(raw, 200)
        if not val:
            continue
        lines.append(f"  {key}: {quote(val, oneline=True)}")
        emitted.add(key)
    amount = _amount(t.amount)
    neg = _amount(-t.amount)
    lines += [f"  {account:<40} {amount:>12} {t.currency}", f"  {other:<40} {neg:>12} {t.currency}"]
    return "\n".join(lines) + "\n"


def _parents(account: str) -> list[str]:
    """The account and each parent account: a balance entry of a parent counts the lines of its children."""
    parts = account.split(":")
    return [":".join(parts[:n]) for n in range(len(parts), 0, -1)]


@dataclass(frozen=True)
class NewLine:
    """A line that code is about to book, for late_lines_of: its date, its account and the other account, its amount
    on its account (the other account gets the negative), its currency, its id and a short text (payee or narration)."""

    date: dt.date
    account: str
    other: str
    amount: Decimal
    currency: str
    id: str
    text: str = ""


def late_lines_of(entries, lines: Iterable[NewLine]) -> list[dict]:
    """The new lines dated before a balance entry of entries on one of their two accounts (or a parent), in the same
    currency. Pure. entries: the entries of a book that loads with no error, so each such balance entry holds now, and
    the line changes its amount. A pad between the balance entry before it and it takes the change, so that entry does
    not count. One item for each line and account: the first balance entry after the line, and the number of later
    ones. Items: import_id, date, text, account, side (account or other), amount, currency, balance_account,
    balance_date, later. late_line_alert(item) gives the LATE LINE text."""
    balances: dict[str, list[tuple[dt.date, str]]] = defaultdict(list)
    pads: dict[str, list[dt.date]] = defaultdict(list)
    for e in entries:
        if isinstance(e, data.Balance):
            balances[e.account].append((e.date, e.amount.currency))
        elif isinstance(e, data.Pad):
            pads[e.account].append(e.date)
    out = []
    for t in lines:
        amount = Decimal(str(t.amount))
        for leg, value, side in ((t.account, amount, "account"), (t.other, -amount, "other")):
            for owner in _parents(leg):
                dates = sorted(d for d, cur in balances.get(owner, []) if cur == t.currency)
                after = [d for d in dates if d > t.date]  # A balance entry is checked at the start of its day.
                if not after:
                    continue
                before = max((d for d in dates if d < after[0]), default=None)
                if any((before is None or p >= before) and p < after[0] for p in pads.get(owner, [])):
                    continue
                out.append({"import_id": t.id, "date": str(t.date), "text": clean_text(t.text, 60), "account": leg,
                            "side": side, "amount": _amount(value), "currency": t.currency, "balance_account": owner,
                            "balance_date": str(after[0]), "later": len(after) - 1})
                break
    return out


def late_lines(idx: Index, posted: list[tuple[ImportedTxn, str, str]]) -> list[dict]:
    """late_lines_of for the lines that post() books: (line, its account, the other account)."""
    return late_lines_of(idx.entries, [NewLine(t.date, account, other, t.amount, t.currency, t.import_id,
                                               t.payee or t.narration) for t, account, other in posted])


def late_line_alert(item: dict) -> str:
    """The LATE LINE alert of an item of late_lines_of."""
    x = item
    more = f" (and {x['later']} later one{'s' if x['later'] > 1 else ''})" if x["later"] else ""
    return (f"LATE LINE: {x['account']}: {x['date']} \"{x['text']}\" {x['amount']} {x['currency']} ({x['import_id']}) is "
            f"dated before the balance entry of {x['balance_date']} on {x['balance_account']}{more}. Posting it "
            "changes that balance.")


def late_line_causes(late: list[dict], failed: list[dict], step: str = "") -> list[str]:
    """For each balance entry that fails ({"account", "date"}, from the load row of check.all) and a late line before
    it on that account: a text that names the line as the likely cause and what the owner can do. Nothing is
    changed in the book."""
    out = []
    for f in failed:
        for x in late:
            if x["balance_account"] != f["account"] or x["date"] >= f["date"]:
                continue
            fix = ([f"a rule that books the line to another account than {x['account']}"] if x["side"] == "other"
                   else [])
            fix += [f'a decision on the line (post it by hand, or add custom "import-ignore" "{x["import_id"]}")',
                    f"a check of the source of the balance of {f['date']} (a statement or a snapshot that missed it)"]
            of = f" of step {step}" if step else ""
            text = (f"LIKELY CAUSE: the balance of {f['account']} on {f['date']} fails. The late line {x['date']} "
                    f"\"{x['text']}\" {x['amount']} {x['currency']} ({x['import_id']}){of} is dated before it. What to "
                    "do: " + "; or ".join(fix) + ".")
            if text not in out:
                out.append(text)
    return out


def load_rules(root: Path, opts: PostingOptions) -> RuleSet | None:
    return load_yaml(root / opts.rules, RULE_FORMAT, RULE_PROFILE) if opts.rules else None


def _rotations(new: list[tuple[ImportedTxn, str]], idx: Index, seen: set[str], window_start: dt.date | None,
               days: int, remaps: Remaps) -> dict[str, str]:
    """New lines that may be old lines under a new id: new import-id -> old import-id. An old line counts only when
    its id is not in the response and its date is inside the window (else it is simply too old to be in the
    response). Lines pair one to one, nearest date first, so three equal charges stay three."""
    if days <= 0:
        return {}
    used: set[str] = set()
    out: dict[str, str] = {}
    start = (window_start or dt.date.min)
    start += dt.timedelta(days=1 if start < dt.date.max else 0)
    for t, account in sorted(new, key=lambda x: (x[0].date, x[0].import_id)):
        text = _key(" ".join(x for x in (t.payee, t.narration) if x))
        options = [k for k in idx.known.get(account, [])
                   if remaps.id(k.import_id) not in seen and k.import_id not in used and k.date >= start
                   and k.amount == t.amount and k.text == text and abs((k.date - t.date).days) <= days]
        if options:
            best = min(options, key=lambda k: (abs((k.date - t.date).days), k.import_id))
            used.add(best.import_id)
            out[t.import_id] = best.import_id
    return out


class OlderIds:
    """The lines that an older importer booked (PostingOptions.known_ids): from the metadata of the entries of the
    book. has(import_id) is True for an import-id <source>:<account>/<line> whose line (and account, when the form
    has one) an older entry names. Account refs go through the remaps."""

    def __init__(self, entries, known: list, source: str, remaps: Remaps) -> None:
        self.source, self.remaps = source, remaps
        self.lines: set[str] = set()  # Lines of any account.
        self.pairs: set[tuple[str, str]] = set()  # (account ref, line).
        forms = [(k.meta, k.pattern()) for k in known]
        for e in entries if forms else ():
            meta = getattr(e, "meta", None) or {}
            for key, pattern in forms:
                value = meta.get(key)
                found = pattern.fullmatch(str(value)) if value is not None else None
                if not found:
                    continue
                if "account" in pattern.groupindex:
                    self.pairs.add((remaps.ref(found["account"]), found["line"]))
                else:
                    self.lines.add(found["line"])

    def has(self, import_id: str) -> bool:
        head, sep, rest = import_id.partition(":")
        ref, slash, line = rest.partition("/")
        if head != self.source or not sep or not slash:
            return False
        return line in self.lines or (self.remaps.ref(ref), line) in self.pairs


def post(batch: Batch, book: Book, root: Path, opts: PostingOptions, *, source: str, profile: str = "",
         writes: list[str] | None = None, today: dt.date | None = None, idx: Index | None = None,
         validators: Iterable[Validator] = ()) -> Result:
    """The ledger text for a Batch. Pure apart from reading the book and the rule file: nothing is written here.
    idx: the index of the book, when the caller has it (run_step reads the remaps before normalize).
    validators: optional entry validators forwarded to parse_proposed()."""
    today = today or dt.date.today()
    validators = tuple(validators)
    res = Result(alerts=list(batch.alerts))
    counts = defaultdict(int, batch.counts)
    idx = idx or index_book(book, generated_files(root, opts))
    remaps = Remaps.of(idx, source)
    opts = apply_remaps(opts, remaps)
    known_ids = {remaps.id(i) for i in idx.ids}
    older = OlderIds(idx.entries, opts.known_ids, source, remaps)
    ignored = {remaps.id(i) for i in idx.ignored}
    seen = {remaps.id(i) for i in batch.seen}
    rules = load_rules(root, opts)

    def mapped(ref: str):
        m = for_account(opts.accounts, ref)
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
    future: dict[str, list[list[dt.date]]] = defaultdict(lambda: [[], []])  # account -> days of lines, of balances

    def too_late(account: str, day: dt.date, kind: int = 0) -> bool:
        """True (and noted for the FUTURE DATE alert) for a day that no bank can know yet."""
        if (day - today).days <= FUTURE_DAYS:
            return False
        future[account][kind].append(day)
        counts["future"] += 1
        return True

    taken: set[str] = set()  # The ids of this batch so far: a line twice in one batch is posted once.
    for t in batch.txns:
        if t.pending:
            continue
        m = mapped(t.account_ref) if t.account_ref not in alerted else None
        if m is None:
            alerted.add(t.account_ref)
            continue
        iid = remaps.id(t.import_id)
        older_iid = remaps.id(legacy_id(str(t.extra.get(LEGACY) or t.import_id)))  # The id that 0.6.0 gave the line.
        if not _good(t.amount):
            res.alerts.append(f"BAD AMOUNT: {m.account}: line {t.import_id} was not imported.")
            continue
        if iid in taken:
            counts["dupes"] += 1
            continue
        taken.add(iid)
        if iid in ignored or older_iid in ignored:
            counts["ignored"] += 1
        elif iid in known_ids or older_iid in known_ids or older.has(t.import_id):
            counts["dupes"] += 1
        elif too_late(m.account, t.date):
            continue
        elif _closed(idx, t.date):
            counts["closed"] += 1
        elif off := inactive(idx, m.account, t.date):
            counts["not_open"] += 1
            res.alerts.append(f"NOT OPEN: {off}. Line {t.date} {t.import_id} is dated outside it and is not "
                              "imported. Change the open date, or post the line by hand.")
        else:
            fresh.append((t, m.account))
    if counts["closed"]:
        res.alerts.append(f"CLOSED PERIOD: {counts['closed']} new line(s) in a closed year or month were not imported. "
                          "A person must add them.")
    rotated = _rotations(fresh, idx, seen, batch.window_start, opts.rotation_days, remaps)
    entries: list[tuple[tuple, str, ImportedTxn | None]] = []  # None: a balance or observed entry.
    posted: list[tuple[ImportedTxn, str, str]] = []
    waits = 0  # The lines that a person must decide, also those that needs_decision has no room for.

    def wait(item: dict) -> None:
        nonlocal waits
        waits += 1
        if len(res.needs_decision) < NEEDS_MAX:  # Each other line is in the saved snapshot, and in the next run.
            res.needs_decision.append(item)

    # (account, currency) -> (date, amount): both legs of each new line.
    new_lines: dict[tuple[str, str], list[tuple[dt.date, Decimal]]] = defaultdict(list)
    for t, account in fresh:
        if t.import_id in rotated:
            counts["suspect"] += 1
            wait({
                "id": t.import_id, "kind": "possible-duplicate", "basis": [rotated[t.import_id]],
                "draft": f"{t.date} {account} {_amount(t.amount)} {t.currency} {clean_text(t.narration, 80)!r}: the "
                         f"same line as {rotated[t.import_id]}, whose id is gone. If it is a new line, post it by "
                         "hand. "
                         f'If it is the same line, add custom "import-ignore" "{t.import_id}".'})
            continue
        cand = Candidate(text={"payee": clean_text(t.payee or ""), "narration": t.narration}, account=account,
                         amount=-t.amount, date=t.date)
        rule = rules.first_match(cand) if rules else None
        # A connector may suggest the other account (extra "to", for example from a category map of the step). A rule
        # wins over it. extra "why" says where it came from, in the `rule` metadata.
        hint = "" if rule else str(t.extra.get("to") or "")
        why = "" if rule or not hint else str(t.extra.get("why") or "connector")
        unmatched = opts.unmatched_out if t.amount < 0 else opts.unmatched_in
        other = (rules.target(rule, cand) if rule and rules is not None else None) or hint or unmatched
        if other == account and (rule or hint):  # A rule or a category map that books a line to its own account.
            res.alerts.append(f"SELF POSTING: {'the rule ' + rule.id if rule else 'the category map'} sends the line "
                              f"{t.date} {t.import_id} to {account}, its own bank or card account. It waits for a "
                              "decision (flag !) instead. Fix the rule or the mapping")
            rule, hint, why, other = None, "", "", unmatched
        if other not in idx.opened:
            res.alerts.append(f"NOT OPEN: {other} is not open in book {book.id}. Line {t.import_id} is not imported.")
            continue
        if off := inactive(idx, other, t.date):
            counts["not_open"] += 1
            res.alerts.append(f"NOT OPEN: {off}. Line {t.date} {t.import_id} is dated outside it and is not "
                              "imported. Change the open date, or post the line by hand.")
            continue
        flag = "*" if (rule or hint) and profile != "staged" else "!"
        # A category of the app that neither a rule nor the category map placed: keep it on the line, so that the
        # person (or the agent) can decide without opening the bank file again.
        category = str(t.extra.get("category") or "") if rule is None and not hint else ""
        text = render_txn(t, account, other, flag, rule.id if rule else why,
                          str(rule.extra.get("narration") or "") if rule else "", category,
                          extra_meta=opts.extra_meta)
        entries.append(((t.date, account, t.import_id), text, t))
        posted.append((t, account, other))
        new_lines[(account, t.currency)].append((t.date, t.amount))
        new_lines[(other, t.currency)].append((t.date, -t.amount))
        counts["new"] += 1
        if rule is None and not hint:
            counts["unmatched"] += 1
        if flag == "!" or is_uncategorized(other):  # As bean.is_waiting: also a line that a staged step sorted.
            basis = ([f"app category: {category}"] if category else [f"rule: {rule.id}"] if rule else
                     [f"mapping: {why}"] if hint else [])
            wait({"id": t.import_id, "kind": "categorize", "basis": basis, "draft": text.rstrip("\n")})
    # Late lines: before the balance entries, which hold with the new lines.
    res.late_lines = late_lines(idx, posted)
    res.alerts += [late_line_alert(x) for x in res.late_lines]
    # 2. Balances.
    pending_refs = {t.account_ref for t in batch.txns if t.pending}
    for b in sorted(batch.balances, key=lambda b: (b.on, b.account_ref)):
        m = for_account(opts.accounts, b.account_ref)
        if m is None or not m.balances or opts.balances == "off" or m.account not in idx.opened:
            continue
        if not _good(b.amount):
            res.alerts.append(f"BAD AMOUNT: {m.account}: the balance of {b.on} was not read.")
            continue
        if b.account_ref in pending_refs:
            counts["balances_held"] += 1  # A pending line may be in the balance of the service.
            continue
        bid = f"{source}-balance:{b.account_ref}/{b.on}"
        oid = f"{source}-observed:{b.account_ref}/{b.on}"
        if remaps.id(bid) in known_ids or remaps.id(oid) in known_ids or _closed(idx, b.on):
            continue
        if too_late(m.account, b.on, 1):
            continue
        if inactive(idx, m.account, b.on):
            continue  # Beancount refuses a balance entry outside the open dates of its account.
        extra = [x for (a, cur), xs in new_lines.items() if cur == b.currency and _under(a, m.account) for x in xs]
        book_amount = ledger_balance(idx.entries, m.account, b.currency, b.on, extra)
        # Compare at the precision of the reported amount (cents at least): a balance entry is checked to its last
        # digit.
        places = Decimal(1).scaleb(min(-2, _exponent(b.amount)))
        holds = book_amount.quantize(places) == b.amount.quantize(places)
        if not holds:  # Each run says it. An entry is written at most once in balance_every_days.
            counts["balances_drift"] += 1
            res.alerts.append(f"BALANCE DRIFT: {m.account}: {source} {_amount(b.amount)} {b.currency}, "
                              f"book {_amount(book_amount)} {b.currency} at the start of {b.on}"
                              + ("" if has_start(idx.entries, m.account) else
                                 drift_words(m.account, b.amount, book_amount, b.currency)))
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
        check_path(path, root, writes, book, idx)
        block = "\n".join(texts)
        _guard(block, validators=validators)
        old = path.read_text(encoding="utf-8") if path.exists() else HEADER.format(source=source)
        res.files[path] = old.rstrip("\n") + "\n\n" + block
        res.added[path] = block
    if not res.files and not _any_file(root, opts.out):
        # A first run with no new entry still makes the file of this year, so that the include of the book matches.
        path = root / opts.out.replace("{year}", str(today.year))
        check_path(path, root, writes, book, idx)
        res.files[path] = HEADER.format(source=source)
    # 4. Pending notes.
    if opts.pending == "file" and opts.pending_out:
        path = root / opts.pending_out
        notes = []
        for t in sorted((t for t in batch.txns if t.pending), key=lambda t: (t.date, t.import_id)):
            m = for_account(opts.accounts, t.account_ref)
            if m is None or m.account not in idx.opened or t.date < idx.open_dates.get(m.account, t.date) \
                    or too_late(m.account, t.date):
                continue  # A note may follow a close, not come before the open.
            what = clean_text(" ".join(x for x in (t.payee, t.narration) if x), 120)
            note = quote(f"Pending: {what} {_amount(t.amount)} {t.currency}", oneline=True)
            notes.append(f"{t.date} note {m.account} {note}\n"
                         f"  {IMPORT_ID}: {quote(t.import_id.replace(source + ':', source + '-pending:', 1))}\n")
            counts["pending"] += 1
        text = PENDING_HEADER.format(source=source) + ("\n" + "\n".join(notes) if notes else "")
        if (path.read_text(encoding="utf-8") if path.exists() else None) != text:
            check_path(path, root, writes, book, idx)
            if notes:
                _guard("\n".join(notes), validators=validators)
            res.files[path] = text
            res.added[path] = "\n".join(notes)
    else:
        counts["pending"] += sum(1 for t in batch.txns if t.pending)
    for account, (lines, sums) in sorted(future.items()):
        what = " and ".join(f"{len(days)} {word}{'' if len(days) == 1 else 's'}"
                            for days, word in ((lines, "line"), (sums, "balance")) if days)
        one = len(lines) + len(sums) == 1
        res.alerts.append(f"FUTURE DATE: {account}: {what} dated more than {FUTURE_DAYS} days after today "
                          f"{'was' if one else 'were'} not imported (the first: {min(lines + sums)}). Check the dates "
                          "in the file, and `date_format` of the step (day first or month first).")
    res.waiting_total = waits
    res.counts = dict(counts)
    return res


def _any_file(root: Path, out: str) -> bool:
    return any(root.glob(out.replace("{year}", "[0-9][0-9][0-9][0-9]")))


def check_path(path: Path, root: Path, writes: list[str] | None, book: Book, idx: Index) -> None:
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


def _guard(text: str, validators: Iterable[Validator] = ()) -> None:
    try:
        parse_proposed(text, allowed_custom=(OBSERVED_TYPE,), validators=validators)
    except WriteRejected as e:
        raise ConnectorError(f"the generated text was refused by the write guard: {e}") from None
