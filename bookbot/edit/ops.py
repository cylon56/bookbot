"""Review, edit and add entries, accounts and rules, with no hand edit of a ledger file.

  bookbot review.list                                   the lines that wait for a decision (flag ! or Uncategorized)
  bookbot review.decide --json '{"decisions": [{"tx_id": "...", "account": "Expenses:Hobbies"}]}'   (a dry run)
  bookbot tx.find --query "hobby"                       find any entry, with its tx_id
  bookbot tx.edit --json '{"tx_id": "...", "splits": [...]}'        change or split an entry (a dry run)
  bookbot tx.add --json '{"date": "...", "payee": "...", "postings": [...]}'   a cash entry (a dry run)
  bookbot accounts.add --account Expenses:Hobbies --open-date 2026-01-01        (a dry run)
  bookbot rules.add --payee "Trader Joe's" --account Expenses:Groceries         (a dry run, with its blast radius)

Add --no-dry-run (and --commit) to write. On MCP and on the api surface a real write needs its word: DECIDE, EDIT,
ADD, ACCOUNT or RULE. Each write refuses a locked year or month, checks every account (it exists and is open on the
day), never changes the date of an entry or its bank or card posting, runs check.all after the write and puts every
file back when a check fails. See bookbot.edit.core.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field

from bookbot.edit import core
from bookbot.edit.core import (
    BOOK_HELP,
    CATEGORY,
    COMMIT_HELP,
    CURRENCY,
    DRY_HELP,
    FUNDING,
    KEEP,
    ROOT_HELP,
    UNCATEGORIZED,
    Ledger,
    Plan,
    WriteOut,
)
from bookbot.ops import OpError, op
from bookbot.rules import RuleError, exact_key, load_yaml
from bookbot.rules.engine import is_placeholder, shown_payee


def _loads(ledger: Ledger) -> None:
    """A write starts from a book that loads: a book with errors fails check.all after any write."""
    if ledger.errors:
        first = " ".join(str(ledger.errors[0].message).split())
        raise OpError(f"the book {ledger.book.id} has {len(ledger.errors)} load errors. Fix them first (bookbot "
                      f"check.all). The first: {first[:200]}")


def _category(ledger: Ledger, account: str, day: dt.date) -> str:
    """A target category: an open Expenses or Income account, not an Uncategorized one."""
    account = str(account).strip()
    if not account.startswith(CATEGORY):
        raise OpError(f"the account must be an Expenses or Income account (a category), not {account!r}. To move "
                      "money between bank, card or equity accounts, use tx.edit")
    if UNCATEGORIZED.match(account):
        raise OpError(f"{account} is the account of lines that wait: choose a category")
    why = ledger.inactive(account, day)
    if why:
        raise OpError(f"{why}. Open it first with accounts.add, or choose an open category "
                      f"(review.list gives them)")
    return account


CASH = core.CASH


def _decision_target(ledger: Ledger, account: str, e) -> str:
    """The target of a review decision: an open category (_category), or a transfer: an open Assets:Transfers:...
    account (a card payment) or Assets:Cash (an ATM withdrawal). Never the bank or card side of the line itself."""
    account = str(account).strip()
    if core.is_transfer_target(account):
        if any(p.account == account for p in core.funding(e)):
            raise OpError(f"{account} is the bank or card side of this line already: a line cannot go to its own "
                          "account. Choose a category, or another transfer account")
        why = ledger.inactive(account, e.date)
        if why:
            raise OpError(f"{why}. Open it first with accounts.add")
        return account
    if account.startswith(("Assets:", "Liabilities:", "Equity:")):
        raise OpError(f"the account must be an Expenses or Income account (a category), a transfer account "
                      f"(Assets:Transfers:..., for a card payment) or {CASH} (an ATM withdrawal), not {account!r}. To "
                      "move money between other bank, card or equity accounts, use tx.edit")
    return _category(ledger, account, e.date)


def _open(ledger: Ledger, account: str, day: dt.date) -> str:
    account = str(account).strip()
    why = ledger.inactive(account, day)
    if why:
        raise OpError(f"{why}. Open it first with accounts.add")
    return account


def _file_list(rels: list[str]) -> str:
    rels = sorted(set(rels))
    return rels[0] if len(rels) == 1 else f"{len(rels)} files"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


SKIP_META = ("filename", "lineno")


def _meta(meta) -> dict:
    return {k: v for k, v in (meta or {}).items() if k not in SKIP_META}


def _shape(p) -> tuple:
    """What a posting is: account, units, cost, price, flag and metadata."""
    return (p.account, repr(p.units), repr(p.cost), repr(p.price), p.flag, repr(sorted(_meta(p.meta).items())))


def _kept(old, new, meta: dict | None = None) -> bool:
    """The tags, the links and the entry metadata of the old entry are in the new one (meta: the keys that the edit
    sets on purpose)."""
    return (set(new.tags or ()) == set(old.tags or ()) and set(new.links or ()) == set(old.links or ())
            and _meta(new.meta) == {**_meta(old.meta), **(meta or {})})


def decision_key(ledger: Ledger) -> str:
    """The metadata key that records a decision of a person: the first of books.yaml provenance.decision_keys of the
    book, else `decided`. report.determinism counts a line with it as decided."""
    keys = ledger.book.provenance.decision_keys
    return keys[0] if keys else "decided"


def _checked_block(ledger: Ledger, e):
    """The block of the entry, its parse and the indexes of its posting lines, after the checks that it is the entry
    of the book and that its layout is one this module edits."""
    block = core.block_of(ledger, e)
    body = block.body
    old = core.parse_block(body)
    lines = core.posting_lines(body)
    if not core.same_entry(old, e) or len(lines) != len(old.postings):
        raise OpError(f"the entry of {e.date} at {core.rel_path(ledger.root, block.path)}:{block.start + 1} has a "
                      "layout that bookbot cannot edit safely (for example a comment line between its postings). "
                      "Nothing was written")
    return block, old, lines


def _join(blocks: dict[Path, list]) -> dict[Path, str]:
    """The new text of each file: each block (start, end, new lines) replaced, from the bottom up."""
    out = {}
    for path, items in blocks.items():
        lines = items[0][0].lines
        for block, new_body in sorted(items, key=lambda x: -x[0].start):
            if block.text != items[0][0].text:
                raise OpError(f"{path} changed while it was read. Try again. Nothing was written")
            lines = lines[:block.start] + new_body + lines[block.end:]
        out[path] = "".join(lines)
    return out


# What a person should look at before the word (tx.add, tx.edit, review.decide). A warning never refuses: the person
# decides. Each one is in `warnings` and, as a line "Note: ...", in the previews: the question shows the previews.

LIKE_DAYS = 3  # A cash entry of the same amount within this many days may be the same one.
AHEAD_DAYS = 60  # A date further ahead than this is probably a typing mistake.
Leg = tuple[str, Decimal, str]  # (account, amount, currency) of one posting.
REFUND = re.compile(r"\b(?:refund(?:ed|s)?|returns?|returned|reversal|reversed|chargeback|rebate|reimburse\w*)\b", re.I)
WORD = re.compile(r"[^\W\d_]{3,}")


def _legs(postings) -> list[Leg]:
    """The postings of a booked entry that have an amount."""
    return [(p.account, p.units.number, str(p.units.currency)) for p in postings
            if p.units is not None and isinstance(p.units.number, Decimal)]


def _spent(legs: list[Leg]) -> dict[str, Decimal]:
    """Currency -> the sum on the category accounts: positive for money spent, negative for money that came in."""
    out: dict[str, Decimal] = defaultdict(Decimal)
    for account, amount, currency in legs:
        if account.startswith(CATEGORY):
            out[currency] += amount
    return {c: n for c, n in out.items() if n}


def _alike(ledger: Ledger, day: dt.date, legs: list[Leg], own=None) -> list[str]:
    """A warning when a cash entry looks like one that the book has: the same amount on the same side (spent on
    categories, or on one bank, card or cash account), at most LIKE_DAYS apart. own: the entry itself, when it is in the
    book. Two lines that a bank gave (each has an import-id) are two lines."""
    if not any(a == CASH or a.startswith(CASH + ":") for a, _, _ in legs):
        return []
    spent = set(_spent(legs).items())
    sides = {leg for leg in legs if leg[0].startswith(FUNDING) and leg[1]}
    for e in ledger.transactions():
        if e is own or abs((e.date - day).days) > LIKE_DAYS:
            continue
        if own is not None and "import-id" in (own.meta or {}) and "import-id" in (e.meta or {}):
            continue
        theirs = _legs(e.postings)
        if spent & set(_spent(theirs).items()) or sides & set(theirs):
            amount, currency = next(((n, c) for _, n, c in legs if n), (Decimal(0), ""))
            return [f"this looks like an entry that the books have already: {e.date} "
                    f"{e.payee or e.narration or '(no payee)'}, {core.amount_text(abs(amount))} {currency} (the same "
                    f"amount, at most {LIKE_DAYS} days apart)"]
    return []


def _far(days: list[dt.date], today: dt.date) -> list[str]:
    """A warning for days more than a year before today, and one for days more than AHEAD_DAYS after it."""
    last = today.year - 1
    year_ago = dt.date(last, 2, 28) if (today.month, today.day) == (2, 29) else today.replace(year=last)
    out = []
    for far, what, edge in (([d for d in days if d < year_ago], "more than a year back", min),
                            ([d for d in days if (d - today).days > AHEAD_DAYS], f"more than {AHEAD_DAYS} days ahead",
                             max)):
        if far:
            out.append(f"the date {far[0]} is {what}" if len(days) == 1 else
                       f"{_plural(len(far), 'line')} {'is' if len(far) == 1 else 'are'} dated {what} "
                       f"({'the oldest' if edge is min else 'the latest'}: {edge(far)})")
    return out


def _shop(text: str) -> str:
    """The first word of a payee: "TARGET 0123 AUSTIN" and "Target" are one shop."""
    found = WORD.search(text)
    return found.group().casefold() if found else ""


def _refund(ledger: Ledger, day: dt.date, who: str, text: str, amount: Decimal, currency: str,
            own=None) -> bool:
    """Money that came in is a refund: its text says so, or the book has purchases at the same shop, on or before that
    day, of at least this amount in all."""
    if REFUND.search(text):
        return True
    shop = _shop(who)
    paid = sum((_spent(_legs(e.postings)).get(currency, Decimal(0)) for e in ledger.transactions()
                if shop and e is not own and e.date <= day and _shop(e.payee or e.narration or "") == shop), Decimal(0))
    return paid >= amount


def _wrong_way(ledger: Ledger, day: dt.date, payee: str, narration: str, legs: list[Leg], own=None) -> list[str]:
    """A warning for money that came in on an expense account (not for a refund), and for money that went out on an
    income account. The whole entry says which way the money went: the taxes of a paycheck and the coupon of a receipt
    are no mistake."""
    out = []
    for currency, total in _spent(legs).items():
        root, way, kind = (("Expenses:", "came in", "expense") if total < 0 else ("Income:", "went out", "income"))
        wrong = sorted({a for a, n, c in legs if c == currency and a.startswith(root) and n and (n < 0) == (total < 0)})
        if not wrong:
            continue
        if total < 0 and _refund(ledger, day, payee or narration, f"{payee} {narration}", -total, currency, own):
            continue
        out.append(f"{core.amount_text(abs(total))} {currency} {way}, and it goes to the {kind} account "
                   f"{', '.join(wrong)}" + (" (right for a refund only)" if total < 0 else ""))
    return out


def _notes(warnings: list[str]) -> list[str]:
    return [f"Note: {w}." for w in warnings]


# review.list


class ReviewListIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    limit: int = Field(50, ge=1, le=500, description="the most lines to list (the oldest first)")
    root: str | None = Field(None, description=ROOT_HELP)


class ReviewItem(BaseModel):
    tx_id: str  # Give it to review.decide or tx.edit. It changes when the entry changes.
    date: str
    flag: str
    payee: str
    narration: str
    account: str  # The bank or card side.
    amount: str  # The amount of the bank or card side, as booked (negative: money out of an asset account).
    currency: str
    counter_account: str  # The side that a decision changes (Uncategorized, or the category of a ! line).
    category_hint: str = ""  # The category of the app export, kept as metadata (`category`), if any.
    file: str
    line: int
    locked: bool  # In a locked year or month: no decision can change it.


class ReviewListOut(BaseModel):
    ok: bool
    book: str
    count: int  # All lines that wait (the list may stop at limit).
    items: list[ReviewItem]
    open_categories: list[str]  # The Expenses and Income accounts open today: the targets of a decision.
    # The transfer and cash accounts open today (a card payment, an ATM withdrawal): targets of a decision too.
    open_transfers: list[str]
    summary: str
    warnings: list[str] = Field(default_factory=list)


def _item(ledger: Ledger, e) -> ReviewItem:
    side = core.funding(e)
    c = core.counter(e)
    main = side[0] if side else next((p for p in e.postings if p is not c), e.postings[0] if e.postings else None)
    number, currency = core._units(main) if main is not None else ("", "")
    meta = e.meta or {}
    return ReviewItem(tx_id=ledger.tx_id(e), date=e.date.isoformat(), flag=e.flag or "",
                      payee=e.payee or "", narration=e.narration or "", account=main.account if main else "",
                      amount=number, currency=currency, counter_account=c.account if c is not None else "",
                      category_hint=str(meta.get("category", "") or ""),
                      file=ledger.rel(meta.get("filename")), line=int(meta.get("lineno") or 0),
                      locked=bool(ledger.locked(e.date)))


@op("review.list", ReviewListIn, ReviewListOut, ui="Review waiting", surfaces=("cli", "mcp", "api", "ui"))
def review_list(inp: ReviewListIn) -> ReviewListOut:
    """List the lines that wait for a decision (flag ! or an Uncategorized account), each with its tx_id, and the open
    categories, transfer accounts and cash accounts that a decision can choose."""
    books = core.load_books(inp.root)
    ledger = core.load_ledger(books, inp.book)
    lines = sorted((e for e in ledger.transactions() if core.waiting(e)),
                   key=lambda e: (e.date, e.meta.get("lineno", 0)))
    items = [_item(ledger, e) for e in lines[:inp.limit]]
    locked = sum(1 for e in lines if ledger.locked(e.date))
    summary = (f"No line of the book {ledger.book.id} waits for a decision." if not lines else
               f"{_plural(len(lines), 'line')} of the book {ledger.book.id} {'waits' if len(lines) == 1 else 'wait'} "
               "for a decision"
               + (f" ({locked} of them in a locked period, which no decision can change)" if locked else "")
               + (f"; the first {len(items)} are listed" if len(items) < len(lines) else "")
               + ". Decide them with review.decide: a tx_id and an open category (or "
               "transfer or cash account) each.")
    warnings = [f"the book has {len(ledger.errors)} load errors: a write is refused until they are fixed"] \
        if ledger.errors else []
    return ReviewListOut(ok=True, book=ledger.book.id, count=len(lines), items=items,
                         open_categories=ledger.open_categories(),
                         open_transfers=sorted(a for a in ledger.opens if core.is_transfer_target(a)
                                               and not ledger.inactive(a, core.today())),
                         summary=summary, warnings=warnings)


# review.decide


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tx_id: str = Field(description="the tx_id of a waiting line (review.list)")
    account: str = Field(description="the category: an open Expenses or Income account; or a transfer: an open "
                                     "Assets:Transfers:... account (a card payment) or Assets:Cash (an ATM withdrawal)")
    narration: str = Field("", description="a new narration (empty: keep it)")


DECIDE_MAX = 15  # Decisions in one batch: each one is shown in full in the question of the person.


class DecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    decisions: list[ReviewDecision] = Field(min_length=1, max_length=DECIDE_MAX,
                                            description=f"one decision for each line (at most {DECIDE_MAX}: the "
                                                        "person reads each one before typing the word)")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class DecideOut(WriteOut):
    decided: int = 0


def _shown(amount: str, target: str) -> str:
    """The amount of a decision in plain words: a negative amount on an expense is a refund ("refund 12.99 USD"),
    never a bare 12.99 that reads as spending; an income that comes in shows as a plain amount."""
    if not amount.startswith("-"):
        return f"-{amount}" if target.startswith("Income:") and amount else amount
    plain = amount[1:]
    return f"refund {plain}" if target.startswith("Expenses:") else plain


def _decide_one(ledger: Ledger, d: ReviewDecision, today: dt.date):
    e = core.find(ledger, d.tx_id, "waiting line")
    if not core.waiting(e):
        raise OpError(f"the line {d.tx_id} of {e.date} does not wait for a decision (it has the flag * and no "
                      "Uncategorized account). To change it, use tx.edit")
    why = ledger.locked(e.date)
    if why:
        raise OpError(f"the line {d.tx_id} is dated {e.date}: {why}. A change of a closed period is not a task: the "
                      "owner decides it, outside bookbot. Nothing was written")
    target = _decision_target(ledger, d.account, e)
    narration = core.clean_text(d.narration, "narration") if d.narration.strip() else KEEP
    block, old, lines = _checked_block(ledger, e)
    unc = [i for i, p in enumerate(old.postings) if UNCATEGORIZED.match(p.account)]
    others = [i for i, p in enumerate(old.postings) if not p.account.startswith(FUNDING)]
    pick = unc if unc else others
    if not pick:
        raise OpError(f"the line {d.tx_id} of {e.date} has no category posting (a transfer between bank, card or "
                      'other asset or liability accounts). To mark it done, use tx.edit with flag "*"')
    if len(pick) != 1:
        raise OpError(f"the line {d.tx_id} of {e.date} has {len(pick)} postings that a decision could change. "
                      "Split it with tx.edit (splits) instead")
    c = pick[0]
    body = block.body
    new_body = list(body)
    new_body[0] = core.rewrite_head(body[0], flag="*", narration=narration)
    new_body[lines[c]] = core.replace_account(body[lines[c]], target)
    key = decision_key(ledger)
    new_body = core.set_meta(new_body, key, core.quoted(today.isoformat()))
    new = core.parse_block(new_body)
    want = [(target, *_shape(p)[1:]) if i == c else _shape(p) for i, p in enumerate(old.postings)]
    if (new.date != e.date or new.flag != "*" or (new.payee or "") != (e.payee or "")
            or (new.narration or "") != ((e.narration or "") if narration is KEEP else narration)
            or [_shape(p) for p in new.postings] != want or not _kept(old, new, {key: today.isoformat()})):
        raise OpError(f"the edit of the line of {e.date} did not give the entry it should. Nothing was written")
    shown = _shown(core.amount_line(old.postings[c]) or core.amount_line(e.postings[c]), target)
    who = e.payee or e.narration or "(no payee)"
    preview = f"{e.date}  {who}  {shown}  -> {target}"
    if narration is not KEEP:
        preview += f'  (narration "{narration}")'
    legs = _legs(p._replace(account=target) if i == c else p for i, p in enumerate(e.postings))
    notes = [*_alike(ledger, e.date, legs, e),
             *_wrong_way(ledger, e.date, e.payee or "", new.narration or "", legs, e)]
    return block, new_body, preview, notes, e.date


@op("review.decide", DecideIn, DecideOut, writes=True, confirm="DECIDE", surfaces=("cli", "mcp", "api"))
def review_decide(inp: DecideIn) -> dict:
    """Decide waiting lines (at most 15 in one batch): each gets an open Expenses or Income account (or a transfer:
    Assets:Transfers:... for a card payment, Assets:Cash for an ATM withdrawal), the flag * and `decided: <today>`.

    It never changes the date, the payee or the bank or card posting, refuses a locked period and a stale tx_id, and
    runs check.all after the write (every file goes back when it fails)."""
    ids = [d.tx_id.strip().lower() for d in inp.decisions]
    if len(set(ids)) != len(ids):
        raise OpError("a tx_id is in the decisions two times. Give one decision for each line")

    def make(ledger: Ledger) -> Plan:
        _loads(ledger)
        today = core.today()
        blocks: dict[Path, list] = defaultdict(list)
        previews, shown, days = [], [], []
        warnings: list[str] = []
        for d in inp.decisions:
            block, new_body, preview, notes, day = _decide_one(ledger, d, today)
            blocks[block.path].append((block, new_body))
            previews.append(preview)
            shown += [preview, *_notes(notes)]  # The note is right below its line.
            warnings += [f"{preview}: {w}" for w in notes]
            days.append(day)
        far = _far(days, today)
        changes = _join(blocks)
        files = _file_list([core.rel_path(ledger.root, p) for p in changes])
        n = _plural(len(previews), "waiting line")
        return Plan(changes=changes, head=f"decide {n} in {files}", done=f"decided {n} in {files}",
                    previews=[*shown, *_notes(far)], warnings=[*warnings, *far],
                    message=f"bookbot review.decide: {n} decided\n\n" + "\n".join(previews),
                    extra={"decided": len(previews)})

    return core.run_plan(inp, "review.decide", make)


# tx.find


class FindIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    query: str = Field("", description="text in the payee, the narration or an account (not case sensitive)")
    since: str = Field("", description="the first day, YYYY-MM-DD")
    until: str = Field("", description="the last day, YYYY-MM-DD")
    account: str = Field("", description="only entries with a posting to this account or one below it")
    limit: int = Field(25, ge=1, le=200, description="the most entries to list (the newest first)")
    root: str | None = Field(None, description=ROOT_HELP)


class FoundTx(BaseModel):
    tx_id: str
    date: str
    flag: str
    payee: str
    narration: str
    postings: list[str]  # "Account amount currency", one for each posting.
    locked: bool
    waiting: bool
    file: str
    line: int


class FindOut(BaseModel):
    ok: bool
    book: str
    count: int  # All matches (the list may stop at limit).
    items: list[FoundTx]
    summary: str


@op("tx.find", FindIn, FindOut, surfaces=("cli", "mcp", "api"))
def tx_find(inp: FindIn) -> FindOut:
    """Find entries by text, date or account, newest first, each with its tx_id (for tx.edit). It reads only."""
    books = core.load_books(inp.root)
    ledger = core.load_ledger(books, inp.book)
    since = core.date_of(inp.since, "since") if inp.since.strip() else None
    until = core.date_of(inp.until, "until") if inp.until.strip() else None
    query = " ".join(inp.query.split()).casefold()
    account = inp.account.strip()
    found = []
    for e in ledger.transactions():
        if (since and e.date < since) or (until and e.date > until):
            continue
        if account and not any(p.account == account or p.account.startswith(account + ":") for p in e.postings):
            continue
        if query:
            text = " ".join([e.payee or "", e.narration or "", *(p.account for p in e.postings)])
            if query not in " ".join(text.split()).casefold():
                continue
        found.append(e)
    found.sort(key=lambda e: (e.date, e.meta.get("lineno", 0)), reverse=True)
    items = [FoundTx(tx_id=ledger.tx_id(e), date=e.date.isoformat(), flag=e.flag or "",
                     payee=e.payee or "", narration=e.narration or "",
                     postings=[f"{p.account} {core.amount_line(p)}".strip() for p in e.postings],
                     locked=bool(ledger.locked(e.date)), waiting=core.waiting(e),
                     file=ledger.rel(e.meta.get("filename")), line=int(e.meta.get("lineno") or 0))
             for e in found[:inp.limit]]
    summary = (f"{len(found)} {'entry' if len(found) == 1 else 'entries'} of the book {ledger.book.id} "
               f"{'matches' if len(found) == 1 else 'match'}"
               + (f"; the newest {len(items)} are listed" if len(items) < len(found) else "") + ".")
    return FindOut(ok=True, book=ledger.book.id, count=len(found), items=items, summary=summary)


# tx.edit


class SplitLeg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(description="an open account")
    amount: str = Field(description="the amount, as booked on this account (an expense is positive): 65.00")
    currency: str = Field("", description="the currency (default: the one of the bank or card posting)")


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    tx_id: str = Field(description="the tx_id of the entry (tx.find or review.list)")
    payee: str | None = Field(None, description="a new payee (empty text: no payee)")
    narration: str | None = Field(None, description="a new narration")
    account: str | None = Field(None, description="a new account for the one posting that is not the bank or card")
    splits: list[SplitLeg] | None = Field(None, description="split the other side into these legs (two or more); "
                                                            "they must add up to the bank or card amount")
    flag: Literal["*", "!"] | None = Field(None, description="the new flag: * (done) or ! (waits)")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class EditOut(WriteOut):
    tx_id: str = ""  # The id of the entry before the edit. After it, the entry has a new id (tx.find).


BALANCE_SHEET = ("Assets:", "Liabilities:", "Equity:")


def _primary(old, e) -> int:
    side = [i for i, p in enumerate(old.postings) if p.account.startswith(FUNDING)]
    if len(side) != 1:
        raise OpError(f"the entry of {e.date} has {len(side)} bank, card or other asset or liability postings. "
                      "`account` and `splits` need exactly one (the side that never changes)")
    return side[0]


def _edit_plan(ledger: Ledger, inp: EditIn) -> Plan:
    _loads(ledger)
    if all(x is None for x in (inp.payee, inp.narration, inp.account, inp.splits, inp.flag)):
        raise OpError("give at least one of payee, narration, account, splits, flag: nothing would change")
    if inp.account is not None and inp.splits is not None:
        raise OpError("give account or splits, not both")
    e = core.find(ledger, inp.tx_id)
    why = ledger.locked(e.date)
    if why:
        raise OpError(f"the entry {inp.tx_id} is dated {e.date}: {why}. A change of a closed period is not a task: "
                      "the owner decides it, outside bookbot. Nothing was written")
    payee = KEEP if inp.payee is None else core.clean_text(inp.payee, "payee")
    narration = KEEP if inp.narration is None else core.clean_text(inp.narration, "narration")
    block, old, lines = _checked_block(ledger, e)
    body = block.body
    new_body = list(body)
    new_body[0] = core.rewrite_head(body[0], flag=inp.flag, payee=payee, narration=narration)
    want = [_shape(p) for p in old.postings]
    if inp.account is not None or inp.splits is not None:
        primary = _primary(old, e)
        main = e.postings[primary]
        others = [i for i in range(len(old.postings)) if i != primary]
        if inp.account is not None:
            if len(others) != 1:
                raise OpError(f"the entry of {e.date} has {len(others)} postings besides the bank or card one: give "
                              "splits")
            target = _open(ledger, inp.account, e.date)
            if target == main.account:
                raise OpError(f"{target} is the bank or card side of the entry: choose another account")
            new_body[lines[others[0]]] = core.replace_account(body[lines[others[0]]], target)
            want[others[0]] = (target, *want[others[0]][1:])
        else:
            new_body, want = _split(ledger, inp.splits or [], e, old, body, new_body, lines, primary, others)
    flag = inp.flag or e.flag
    decided: dict = {}
    if _settles(e, old, want, inp):
        # The account or the splits take the place of every Uncategorized posting of a waiting (!) line: the line is
        # decided, as review.decide would do it (the flag * and `decided: <today>`), so it leaves review.list.
        flag, key = "*", decision_key(ledger)
        decided = {key: core.today().isoformat()}
        new_body[0] = core.rewrite_head(new_body[0], flag="*")
        new_body = core.set_meta(new_body, key, core.quoted(decided[key]))
    new = core.parse_block(new_body)
    if new_body == body:
        raise OpError("the entry would not change. Nothing was written")
    if (new.date != e.date or new.flag != flag
            or (new.payee or "") != ((e.payee or "") if payee is KEEP else payee)
            or (new.narration or "") != ((e.narration or "") if narration is KEEP else narration)
            or [_shape(p) for p in new.postings] != want or not _kept(old, new, decided)):
        raise OpError(f"the edit of the entry of {e.date} did not give the entry it should. Nothing was written")
    rel = core.rel_path(ledger.root, block.path)
    previews = [f"Before: {core.one_line(e)}", f"After:  {core.one_line(new)}"]
    if decided:
        previews.append("The line no longer waits: it gets the flag * and `decided` (it leaves review.list).")
    targets = [inp.account] if inp.account is not None else [leg.account for leg in inp.splits or []]
    sheet = sorted({a.strip() for a in targets if a.strip().startswith(BALANCE_SHEET)})
    warnings = [f"{a} is a balance-sheet account: this edit changes its balance (it is no longer an expense or an "
                "income)" for a in sheet]
    previews += _notes(warnings)
    message = f"bookbot tx.edit: the entry of {e.date} changed\n\n" + "\n".join(previews)
    look = _far([e.date], core.today())
    if targets:  # The other side changed: look at it as at a new entry.
        legs = _edited_legs(inp, e, old)
        look = [*_alike(ledger, e.date, legs, e),
                *_wrong_way(ledger, e.date, new.payee or "", new.narration or "", legs, e), *look]
    return Plan(changes=_join({block.path: [(block, new_body)]}), head=f"change the entry of {e.date} in {rel}",
                done=f"changed the entry of {e.date} in {rel}", previews=[*previews, *_notes(look)],
                warnings=[*warnings, *look], message=message, extra={"tx_id": inp.tx_id})


def _edited_legs(inp: EditIn, e, old) -> list[Leg]:
    """The legs of the entry after an edit that gives an account or splits: the bank or card side, then the new side."""
    main = e.postings[_primary(old, e)]
    if inp.account is not None:
        return _legs(p if p is main else p._replace(account=inp.account.strip()) for p in e.postings)
    currency = str(main.units.currency)
    return [*_legs([main]), *((leg.account.strip(), core.number_of(leg.amount, "amount"), currency)
                              for leg in inp.splits or [])]


def _settles(e, old, want: list[tuple], inp: EditIn) -> bool:
    """True when an edit of a waiting (!) line gives an account or splits that take the place of all of its
    Uncategorized postings, and the flag ! was not asked for: the edit decides the line."""
    if e.flag != "!" or inp.flag == "!" or (inp.account is None and inp.splits is None):
        return False
    return (any(UNCATEGORIZED.match(p.account) for p in old.postings)
            and not any(UNCATEGORIZED.match(shape[0]) for shape in want))


def _split(ledger: Ledger, legs: list[SplitLeg], e, old, body, new_body, lines, primary: int, others: list[int]):
    if len(legs) < 2:
        raise OpError("splits needs two legs or more (for one account, give account)")
    if any(p.cost is not None or p.price is not None for p in old.postings):
        raise OpError(f"the entry of {e.date} has a cost or a price: bookbot does not split it")
    first_posting = lines[0]
    extra_lines = [i for i in range(first_posting, len(body)) if i not in lines and not body[i].strip().startswith(";")]
    if extra_lines:
        raise OpError(f"the entry of {e.date} has posting metadata: bookbot does not split it")
    main = e.postings[primary]
    if main.units is None or not isinstance(main.units.number, Decimal):
        raise OpError(f"the bank or card posting of the entry of {e.date} has no amount")
    currency = str(main.units.currency)
    total = Decimal(0)
    parsed = []
    for n, leg in enumerate(legs, 1):
        account = _open(ledger, leg.account, e.date)
        if account == main.account:
            raise OpError(f"leg {n}: {account} is the bank or card side of the entry")
        amount = core.number_of(leg.amount, f"amount of leg {n}")
        if amount == 0:
            raise OpError(f"leg {n}: the amount is 0")
        cur = leg.currency.strip() or currency
        if cur != currency:
            raise OpError(f"leg {n}: the currency is {cur}, and the bank or card side is in {currency}. A split stays "
                          "in one currency")
        total += amount
        parsed.append((account, amount, cur))
    if total != -main.units.number:
        raise OpError(f"the splits add up to {core.amount_text(total)} {currency}; they must add up to "
                      f"{core.amount_text(-main.units.number)} {currency} (the bank or card side, with the other "
                      "sign). Nothing was written")
    indent = body[lines[others[0]]][:len(body[lines[others[0]]]) - len(body[lines[others[0]]].lstrip(" \t"))]
    eol = "\r\n" if body[0].endswith("\r\n") else "\n"
    end = core.amount_end(body[lines[others[0]]]) or core.amount_end(body[lines[primary]])
    new_lines = [core.posting_text(indent, a, amt, cur, eol, end) for a, amt, cur in parsed]
    drop = [lines[i] for i in others]
    out: list[str] = []
    for i, line in enumerate(new_body):
        if i == drop[0]:
            out += new_lines
        elif i not in drop:
            out.append(line)
    legs_shape = [_leg_shape(a, amt, cur) for a, amt, cur in parsed]
    shapes: list[tuple] = []
    for i in range(len(old.postings)):
        if i == primary:
            shapes.append(_shape(old.postings[i]))
        elif i == others[0]:
            shapes += legs_shape
    return out, shapes


def _leg_shape(account: str, amount: Decimal, currency: str) -> tuple:
    p = core.parse_block(f'2000-01-01 * "x"\n  {account}  {core.amount_text(amount)} {currency}\n'
                         f"  Equity:X\n").postings[0]
    return _shape(p)


@op("tx.edit", EditIn, EditOut, writes=True, confirm="EDIT", surfaces=("cli", "mcp", "api"))
def tx_edit(inp: EditIn) -> dict:
    """Change or split one entry of an open period: its payee, narration, flag, other account, or split its other side.

    It never changes the date or the bank or card posting. Splits must add up exactly. It refuses a locked period and
    a stale tx_id, and runs check.all after the write (every file goes back when it fails)."""
    return core.run_plan(inp, "tx.edit", lambda ledger: _edit_plan(ledger, inp))


# tx.add


class PostingSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(description="an open account")
    amount: str = Field("", description="the amount (empty on at most one posting: it gets the balance)")
    currency: str = Field("", description="the currency (default: the operating currency of the book)")


class AddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    date: str = Field(description="the day, YYYY-MM-DD")
    payee: str = Field(description="who was paid, or who paid")
    narration: str = Field("", description="what it was")
    postings: list[PostingSpec] = Field(min_length=2, max_length=20, description="two postings or more, that balance")
    flag: Literal["*", "!"] = Field("*", description="* (done) or ! (waits for a decision)")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class AddOut(WriteOut):
    file: str = ""


def year_file(ledger: Ledger, year: int) -> Path:
    """The ledger file of the year: <ledger_dir>/years/<year>.beancount or <ledger_dir>/<year>.beancount, one that
    the book loads, or a new one that an include glob of the main file matches. Never an orphan file."""
    loaded = ledger.loaded()
    folders = [ledger.book.ledger_path, ledger.book.main_path.parent]
    candidates = []
    for folder in folders:
        for path in (folder / "years" / f"{year}.beancount", folder / f"{year}.beancount"):
            if path not in candidates:
                candidates.append(path)
    for path in candidates:
        if path.resolve() in loaded:
            return path
    for path in candidates:
        if not path.exists() and core.includes_match(ledger, path):
            return path
    raise OpError(f"the book {ledger.book.id} has no ledger file for {year} that it loads "
                  f"({', '.join(core.rel_path(ledger.root, p) for p in candidates[:2])}). Make the file and include it "
                  f"in {ledger.book.main} first (a change of the main file is a change by review)")


def _postings(ledger: Ledger, specs: list[PostingSpec], day: dt.date) -> list[tuple[str, Decimal, str]]:
    default = ledger.currency()
    rows: list[tuple[str, Decimal | None, str]] = []
    missing: list[int] = []
    for n, spec in enumerate(specs, 1):
        account = _open(ledger, spec.account, day)
        currency = spec.currency.strip() or default
        if not currency:
            raise OpError(f"posting {n}: give its currency (the book has no operating_currency)")
        if not CURRENCY.fullmatch(currency):
            raise OpError(f"posting {n}: {currency!r} is not a currency")
        if not spec.amount.strip():
            missing.append(n - 1)
            rows.append((account, None, currency))
            continue
        amount = core.number_of(spec.amount, f"amount of posting {n}")
        if amount == 0:
            raise OpError(f"posting {n}: the amount is 0")
        rows.append((account, amount, currency))
    if len(missing) > 1:
        raise OpError("at most one posting may leave out its amount (it gets the balance)")
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for _account, value, currency in rows:
        if value is not None:
            sums[currency] += value
    if missing:
        row = rows[missing[0]]
        if set(sums) != {row[2]}:
            raise OpError("the posting with no amount gets the balance, so the other postings must be in its currency")
        if sums[row[2]] == 0:
            raise OpError("the other postings balance already: the posting with no amount would be 0")
        rows[missing[0]] = (row[0], -sums[row[2]], row[2])
    else:
        off = {c: s for c, s in sums.items() if s != 0}
        if off:
            raise OpError("the postings do not balance: " + ", ".join(f"{core.amount_text(s)} {c}" for c, s in
                                                                      sorted(off.items()))
                          + " left over. Nothing was written")
    return [(a, cast(Decimal, n), c) for a, n, c in rows]  # Every amount is set: the one missing got the balance.


def _add_plan(ledger: Ledger, inp: AddIn) -> Plan:
    _loads(ledger)
    day = core.date_of(inp.date)
    why = ledger.locked(day)
    if why:
        raise OpError(f"{day}: {why}. A new entry in a closed period is a change of it: refused")
    payee = core.clean_text(inp.payee, "payee", required=True)
    narration = core.clean_text(inp.narration, "narration")
    legs = _postings(ledger, inp.postings, day)
    text = (f"{day} {inp.flag} {core.quoted(payee)} {core.quoted(narration)}\n"
            + "".join(core.posting_text("  ", a, n, c) for a, n, c in legs))
    entry = core.parse_block(text)
    if (entry.payee or "") != payee or (entry.narration or "") != narration or entry.date != day:
        raise OpError("the new entry does not read back as given. Nothing was written")
    path = year_file(ledger, day.year)
    why = core.editable(ledger, path)
    if why:
        raise OpError(f"the entry cannot go into {core.rel_path(ledger.root, path)}: {why}")
    if path.exists():
        old = core.read_exact(path)
        eol = "\r\n" if "\r\n" in old else "\n"
        new_text = (old.rstrip("\r\n") + eol + eol if old.strip() else old) + text.replace("\n", eol)
    else:
        new_text = f"; The entries of {day.year} in the {ledger.book.id} book.\n\n" + text
    rel = core.rel_path(ledger.root, path)
    preview = f"{day}  {payee}" + (f" / {narration}" if narration else "") + "  " + "; ".join(
        f"{a} {core.amount_text(n)} {c}" for a, n, c in legs)
    look = [*_alike(ledger, day, legs), *_wrong_way(ledger, day, payee, narration, legs), *_far([day], core.today())]
    return Plan(changes={path: new_text}, head=f"add 1 entry of {day} to {rel}",
                done=f"added 1 entry of {day} to {rel}",
                previews=[preview, *_notes(look)], message=f"bookbot tx.add: an entry of {day}\n\n{preview}",
                extra={"file": rel},
                warnings=[*([] if path.exists() else [f"{rel} is a new file (an include of {ledger.book.main} loads "
                                                      "it)"]), *look])


@op("tx.add", AddIn, AddOut, writes=True, confirm="ADD", surfaces=("cli", "mcp", "api"))
def tx_add(inp: AddIn) -> dict:
    """Add one entry (for example a cash payment) to the ledger file of its year. The postings must balance exactly.

    Every account must be open on the day; a locked period is refused. It runs check.all after the write (the file
    goes back when it fails)."""
    return core.run_plan(inp, "tx.add", lambda ledger: _add_plan(ledger, inp))


# accounts.add


class AccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    account: str = Field(description="the new account, for example Expenses:Hobbies")
    open_date: str = Field("", description="the day it opens, YYYY-MM-DD (its first entry or earlier). Default: the "
                                           "first open day of the book (after its locked periods), else 1 January "
                                           "of this year")
    currency: str = Field("", description="its currency (default: the operating currency of the book)")
    note: str = Field("", description="what the account is for (kept as metadata)")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class AccountOut(WriteOut):
    file: str = ""


def _default_open(ledger: Ledger) -> dt.date:
    """The open day of a new account when none is given: the first open day of the book (so that an older line can
    post to it), moved past its locked years and months; with no account yet, 1 January of this year."""
    day = min(ledger.opens.values(), default=dt.date(core.today().year, 1, 1))
    for _ in range(1200):  # A hundred years of locked months at most.
        if not ledger.locked(day):
            return day
        if ledger.last_locked_year is not None and day.year <= ledger.last_locked_year:
            day = dt.date(ledger.last_locked_year + 1, 1, 1)
        else:
            day = dt.date(day.year + day.month // 12, day.month % 12 + 1, 1)
    return day


def _account_plan(ledger: Ledger, inp: AccountIn) -> Plan:
    _loads(ledger)
    account = inp.account.strip()
    if not core.ACCOUNT.fullmatch(account):
        raise OpError(f"{account!r} is not an account name: it starts with Assets, Liabilities, Equity, Income or "
                      "Expenses, then parts that start with a capital letter or a digit, with ':' between them "
                      "(for example Expenses:Hobbies or Assets:US:401k)")
    if account in ledger.opens:
        closed = f", and was closed on {ledger.closes[account]}" if account in ledger.closes else ""
        raise OpError(f"{account} is an account of the book already: it opened on {ledger.opens[account]}{closed}")
    day = core.date_of(inp.open_date, "open_date") if inp.open_date.strip() else _default_open(ledger)
    why = ledger.locked(day)
    if why:
        raise OpError(f"{day}: {why}. Open the account on a day after the locked periods")
    currency = inp.currency.strip() or ledger.currency()
    if currency and not CURRENCY.fullmatch(currency):
        raise OpError(f"{currency!r} is not a currency")
    note = core.clean_text(inp.note, "note")
    path = None
    for folder in (ledger.book.ledger_path, ledger.book.main_path.parent):
        if (folder / "accounts.beancount").resolve() in ledger.loaded():
            path = folder / "accounts.beancount"
            break
    if path is None:
        raise OpError(f"the book {ledger.book.id} loads no accounts.beancount (in {ledger.book.ledger_dir}). Add the "
                      "account by review")
    why = core.editable(ledger, path)
    if why:
        raise OpError(why)
    text = f"{day} open {account}" + (f" {currency}" if currency else "") + "\n"
    if note:
        text += f"  note: {core.quoted(note)}\n"
    from beancount.core import data
    from beancount.parser import parser

    entries, errors, _ = parser.parse_string(text)
    if (errors or len(entries) != 1 or not isinstance(entries[0], data.Open) or entries[0].account != account
            or entries[0].date != day or list(entries[0].currencies or []) != ([currency] if currency else [])
            or (note and entries[0].meta.get("note") != note)):
        raise OpError("the open entry does not read back as given. Nothing was written")
    old = core.read_exact(path)
    eol = "\r\n" if "\r\n" in old else "\n"
    rel = core.rel_path(ledger.root, path)
    preview = f"{day}  open {account}" + (f" ({currency})" if currency else "") + (f"  note: {note}" if note else "")
    return Plan(changes={path: old.rstrip("\r\n") + eol + text.replace("\n", eol) if old.strip() else text},
                head=f"open 1 new account in {rel}", done=f"opened {account} in {rel}", previews=[preview],
                message=f"bookbot accounts.add: open {account}\n\n{preview}", extra={"file": rel})


@op("accounts.add", AccountIn, AccountOut, writes=True, confirm="ACCOUNT", surfaces=("cli", "mcp", "api"))
def accounts_add(inp: AccountIn) -> dict:
    """Open a new account (a category such as Expenses:Hobbies, or a bank or card) in the accounts file of the book.

    The name and the currency are checked; an account that exists is refused, and so is a day in a locked period."""
    return core.run_plan(inp, "accounts.add", lambda ledger: _account_plan(ledger, inp))


# rules.add


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    payee: str = Field(description="the exact payee text, or the description of a line that has no payee (no regex; "
                                   "case and spaces between words do not count)")
    account: str = Field(description="the category for that payee: an open Expenses or Income account; or an open "
                                     "Assets:Transfers:... account (a card payment: a transfer, not spending)")
    note: str = Field("", description="why (a comment above the rule)")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class RuleOut(WriteOut):
    rule_id: str = ""
    rules_file: str = ""
    matched_count: int = 0  # The entries of the book with this payee (or, with no payee, this description).
    matched_examples: list[str] = Field(default_factory=list)  # The newest of them.
    conflicts: list[str] = Field(default_factory=list)  # Entries with this payee in another category.
    conflict_count: int = 0
    waiting_count: int = 0  # Entries with this payee that wait for a decision.
    also_matching: list[str] = Field(default_factory=list)  # Rules of the file whose pattern takes this payee too.


RULES_KEY = re.compile(r"^rules:[ \t]*(\[[ \t]*\])?[ \t]*(#.*)?$")


def rules_file(ledger: Ledger) -> Path:
    """The rules file of the book: the first of books.yaml `rules` that exists, else
    <ledger_dir>/rules/categorize.yaml."""
    candidates = [*ledger.book.rules_paths, ledger.book.ledger_path / "rules" / "categorize.yaml"]
    for path in candidates:
        if path.is_file():
            if not path.resolve().is_relative_to(ledger.root):
                raise OpError(f"the rules file {path} is outside the repo: refused")
            return path
    raise OpError(f"the book {ledger.book.id} has no rules file. Make {core.rel_path(ledger.root, candidates[-1])} "
                  "(with `rules: []`) and name it in books.yaml `rules` first")


def _rule_id(payee: str, taken: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", exact_key(payee)).strip("-")[:40].strip("-") or "payee"
    base = f"payee-{slug}"
    rule_id, n = base, 2
    while rule_id in taken:
        rule_id, n = f"{base}-{n}", n + 1
    return rule_id


def insert_rule(text: str, item: list[str]) -> str:
    """The rules file text with the item lines first in its top-level `rules:` list. Comments and the other keys stay.
    OpError when the file has no block `rules:` list that this can edit."""
    lines = text.splitlines(keepends=True)
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    at = next((i for i, line in enumerate(lines) if RULES_KEY.match(line.rstrip("\r\n"))), None)
    if at is None:
        if re.search(r"^rules\s*:", text, re.M):
            raise OpError("the rules file has its `rules:` list in a form that bookbot does not edit (a flow list on "
                          "one line). Add the rule by hand")
        indent = "  "
        return (text.rstrip("\r\n") + eol if text.strip() else "") + "rules:" + eol + "".join(
            indent + x + eol for x in item)
    m = RULES_KEY.match(lines[at].rstrip("\r\n"))
    assert m is not None  # `at` is the line RULES_KEY matched.
    indent = "  "
    if m.group(1):  # rules: []
        lines[at] = "rules:" + (f" {m.group(2)}" if m.group(2) else "") + eol
    else:
        nxt = next((line for line in lines[at + 1:] if line.strip() and not line.lstrip().startswith("#")), "")
        found = re.match(r"^([ \t]*)- ", nxt)
        if found:
            indent = found.group(1)
    return "".join(lines[:at + 1]) + "".join(indent + x + eol for x in item) + "".join(lines[at + 1:])


def _readers(ledger: Ledger, rel: str) -> list[str]:
    """A warning when no step of sources.yaml reads the rules file: then a new rule decides nothing yet."""
    from bookbot.pipeline.sources import SOURCES_NAME, load_pipeline

    path = ledger.root / SOURCES_NAME
    if not path.is_file():
        return [f"there is no {SOURCES_NAME}, so no step reads {rel} yet: the rule decides nothing until a step names "
                "it in its `rules` option"]
    try:
        steps = load_pipeline(path).steps
    except (ValueError, OSError) as e:
        return [f"cannot read {SOURCES_NAME} to see which step reads {rel}: {' '.join(str(e).split())[:200]}"]
    if any(str(s.options.get("rules", "")).replace("\\", "/").lstrip("./") == rel for s in steps):
        return []
    return [f"no step in {SOURCES_NAME} reads {rel} yet: the rule decides nothing until a step names it in its "
            "`rules` option"]


def _rule_target(ledger: Ledger, account: str) -> str:
    """The target of a rule: an open category (_category), or an open Assets:Transfers:... account, where a card
    payment meets its other side. Never cash: one payee text is not always an ATM. Never a bank or card account."""
    account = str(account).strip()
    if account.startswith(core.TRANSFERS) and not UNCATEGORIZED.match(account):
        return _open(ledger, account, core.today())
    if account.startswith(BALANCE_SHEET) and not UNCATEGORIZED.match(account):
        raise OpError(f"the account of a rule must be an Expenses or Income account (a category) or a transfer account "
                      f"(Assets:Transfers:..., for a card payment), not {account!r}")
    return _category(ledger, account, core.today())


def _imported_payee(tx) -> str:
    """The text of an entry that a payee_exact rule compared when it was imported: the payee, else the description of
    the bank (kept as raw-description when a rule gave the entry another narration)."""
    return shown_payee(tx.payee, str((tx.meta or {}).get("raw-description") or tx.narration or ""))


def _other_side(tx) -> tuple[str, list[str]]:
    """(the amount on the bank or card side, the accounts of the other side): a transfer account is the other side of
    a bank or card line, not its bank side."""
    side = core.funding(tx)
    bank = next((p for p in side if not core.is_transfer_target(p.account)), side[0] if side else None)
    others = [p.account for p in tx.postings
              if not p.account.startswith(FUNDING) or (p is not bank and core.is_transfer_target(p.account))]
    return core.amount_line(bank) if bank is not None else "", others


def _rule_plan(ledger: Ledger, inp: RuleIn) -> Plan:
    from bookbot.connectors.post import RULE_FORMAT, RULE_PROFILE
    from bookbot.rules import Candidate

    _loads(ledger)
    payee = core.clean_text(inp.payee, "payee", required=True)
    if is_placeholder(payee):
        raise OpError(f"{payee!r} is what bookbot writes when the bank gives no name for a line. Lines that have "
                      "nothing in common have it, so it cannot be a rule. Decide these lines one by one "
                      "(review.decide)")
    key = exact_key(payee)
    target = _rule_target(ledger, inp.account)
    transfer = target.startswith(core.TRANSFERS)
    note = core.clean_text(inp.note, "note")
    path = rules_file(ledger)
    rel = core.rel_path(ledger.root, path)
    text = core.read_exact(path)
    try:
        old_data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise OpError(f"{rel} is not valid YAML: {' '.join(str(e).split())[:200]}") from None
    if not isinstance(old_data, dict):
        raise OpError(f"{rel} must be a mapping with a `rules` list")
    try:
        old_rules = load_yaml(path, RULE_FORMAT, RULE_PROFILE, data=old_data)
    except RuleError as e:
        raise OpError(f"{rel} is not a rules file of the bookbot connectors, so rules.add does not edit it: "
                      f"{e}") from None
    for rule in old_rules.rules:
        if any(exact_key(x.value) == key for x in rule.match.exact):
            raise OpError(f"the rule {rule.id!r} of {rel} is for the payee {payee!r} already (to {rule.to}). Change "
                          "that rule by review if its category is wrong")
    # A line can have the text as its payee, or (with no payee) as its narration.
    probes = [Candidate(text=text, amount=Decimal(1), date=core.today())
              for text in ({"payee": payee, "narration": ""}, {"payee": "", "narration": payee})]
    also = [f"{r.id} (to {r.to})" for r in old_rules.rules if not r.match.exact and r.match.text
            and any(all(t.regex.search(" ".join(p.text.values())) for t in r.match.text) for p in probes)]
    rule_id = _rule_id(payee, {r.id for r in old_rules.rules})
    item = [f"# {core.today()}: {note or 'added with bookbot rules.add'}", f"- id: {rule_id}",
            f"  payee_exact: {json.dumps(payee, ensure_ascii=False)}", f"  to: {target}"]
    new_text = insert_rule(text, item)
    new_rule = {"id": rule_id, "payee_exact": payee, "to": target}

    def validate() -> list[str]:
        try:
            new_data = yaml.safe_load(new_text) or {}
        except yaml.YAMLError as e:
            return [f"the new {rel} is not valid YAML: {' '.join(str(e).split())[:200]}"]
        expected = {**old_data, "rules": [new_rule, *(old_data.get("rules") or [])]}
        if new_data != expected:
            return [f"the new {rel} does not read back as the old rules with one more: add the rule by hand"]
        try:
            rules = load_yaml(path, RULE_FORMAT, RULE_PROFILE, data=new_data)
        except RuleError as e:
            return [str(e)]
        found = [rules.first_match(p) for p in probes]
        if any(got is None or got.id != rule_id for got in found):
            return ["the new rule is not the first rule for its payee"]
        return []

    matched, conflicts, waiting_count = [], [], 0
    for tx in sorted(ledger.transactions(), key=lambda e: e.date, reverse=True):
        if exact_key(_imported_payee(tx)) != key:
            continue
        amount, cats = _other_side(tx)
        line = f"{tx.date}  {tx.payee or tx.narration}  {amount}  -> {', '.join(cats) or '(no category)'}"
        matched.append(line)
        if core.waiting(tx):
            waiting_count += 1
        elif set(cats) != {target}:
            conflicts.append(line)
    previews = [f'New rule {rule_id}: payee exactly "{payee}" -> {target} (first in {rel})',
                "It takes every new imported line whose payee is exactly this text (or, when the bank gives no payee, "
                "whose description is), on any account and with either sign"
                + (", and books it to that account with the flag *: a transfer, not spending." if transfer else
                   " (a refund too), and books it to that category with the flag *."),
                f"{len(matched)} {'entry' if len(matched) == 1 else 'entries'} of the book "
                f"{'has' if len(matched) == 1 else 'have'} this payee: "
                f"{len(conflicts)} in another {'account' if transfer else 'category'}, {waiting_count} waiting. A "
                "rule decides new imported lines only: it changes no entry that is in the books."]
    previews += [f"Other {'account' if transfer else 'category'}: {c}" for c in conflicts[:10]]
    if also:
        previews.append(f"Rules that take this payee too (the new rule comes first, so it wins): {', '.join(also[:5])}")
    return Plan(changes={path: new_text}, head=f"add 1 exact-payee rule to {rel}",
                done=f"added the rule {rule_id} to {rel}", warnings=_readers(ledger, rel),
                previews=previews, message=f'bookbot rules.add: "{payee}" -> {target}\n\n' + "\n".join(previews),
                validate=validate,
                extra={"rule_id": rule_id, "rules_file": rel, "matched_count": len(matched),
                       "matched_examples": matched[:10], "conflicts": conflicts[:20],
                       "conflict_count": len(conflicts), "waiting_count": waiting_count, "also_matching": also})


@op("rules.add", RuleIn, RuleOut, writes=True, confirm="RULE", surfaces=("cli", "mcp", "api"))
def rules_add(inp: RuleIn) -> dict:
    """Add a categorization rule for one exact payee (no regex) to the rules file of the book, first in the list.

    The dry run shows the blast radius: each entry with this payee (or, with no payee, this description), and the ones
    booked to another category. The target is an open Expenses or Income account, or an open Assets:Transfers:...
    account (a card payment). A rule for the same payee is refused."""
    return core.run_plan(inp, "rules.add", lambda ledger: _rule_plan(ledger, inp))
