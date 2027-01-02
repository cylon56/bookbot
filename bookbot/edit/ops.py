"""Review, edit and add entries, accounts and rules, with no hand edit of a ledger file.

  bookbot review.list                                   the lines that wait for a decision (flag ! or Uncategorized)
  bookbot review.decide --json '{"decisions": [{"tx_id": "...", "account": "Expenses:Hobbies"}]}'   (a dry run)
  bookbot tx.find --query "hobby"                       find any entry, with its tx_id
  bookbot tx.edit --json '{"tx_id": "...", "splits": [...]}'        change or split an entry (a dry run)
  bookbot tx.add --json '{"date": "...", "payee": "...", "postings": [...]}'   a cash entry (a dry run)
  bookbot accounts.add --account Expenses:Hobbies --open-date 2026-01-01        (a dry run)
  bookbot rules.add --payee "Trader Joe's" --account Expenses:Groceries         (a dry run, with its blast radius)
  bookbot cash.add --amount 12.50 --payee "Farmers market" --category Expenses:Groceries   (cash spent; a dry run)
  bookbot plan.apply --json-file plan.json              many of these changes in one write and one commit (a dry run)

An entry has two names: a tx_id, which changes with each edit, and (an imported line) its import_id, which never does.

Add --no-dry-run (and --commit) to write. plan.apply and cash.add also need their word on the command line: --confirm
APPLY and --confirm CASH. On MCP and on the api surface each real write needs its word: DECIDE, EDIT, ADD, ACCOUNT,
RULE, CASH or APPLY. Each write refuses a locked year or month, checks every account (it exists and is
open on the day), never changes the date of an entry or its bank or card posting, runs check.all after the write and
puts every file back when a check fails. See bookbot.edit.core.
"""

from __future__ import annotations

import copy
import datetime as dt
import decimal
import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from beancount.core import data
from beancount.core.amount import Amount
from beancount.parser import booking, parser
from pydantic import BaseModel, ConfigDict, Field

from bookbot.edit import core
from bookbot.edit.core import (
    BANK_PAYEE,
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
    Was,
    WriteOut,
)
from bookbot.ops import OpError, current_surface, op
from bookbot.pipeline import gitfiles
from bookbot.pipeline.alerts import shorten
from bookbot.rules import Candidate, Match, Rule, RuleError, exact_key, load_yaml, parse_rules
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


CASH, CASH_KEY = core.CASH, core.CASH_KEY
MARKS = (core.EDITED_FROM, core.CASH_SETTLED)  # The metadata of bookbot that a later edit may change.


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
    book, else `decided`. report.determinism counts a line with it as decided. OpError for a key that says what a line
    is or where it came from (core.SOURCE_META): the decision would take its place, and an import would then add the
    line again."""
    keys = ledger.book.provenance.decision_keys
    key = keys[0] if keys else "decided"
    if key in core.SOURCE_META or key == ledger.book.provenance.rule_key:
        raise OpError(f"books.yaml: the first of provenance.decision_keys of the book {ledger.book.id} is {key!r}, "
                      "which bookbot needs to know where a line came from. Put another key first (for example "
                      "`decided`). Nothing was written")
    return key


def _decision_value(value: object) -> bool:
    """A value that a decision key has after a decision: nothing, yes or no, or a day and nothing else."""
    if not isinstance(value, str) or not value:
        return value is None or isinstance(value, (str, bool, dt.date))
    try:
        return bool(core.DATE.fullmatch(value) and dt.date.fromisoformat(value))
    except ValueError:
        return False


def _facts_stay(old, new, day: dt.date) -> None:
    """The last check of the metadata of an edited entry, on what was parsed: each key that it had is there with the
    same value. Only a decision takes the place of an earlier one (a day), and a mark of bookbot (core.mark_is_ours)
    the place of one. OpError when anything else would be lost: the import-id above all."""
    before, after = _meta(old.meta), _meta(new.meta)
    for key, value in before.items():
        if key in after and after[key] == value:
            continue
        if key in MARKS and core.mark_is_ours(key, value) and core.mark_is_ours(key, after.get(key)):
            continue
        if key in core.SOURCE_META or not _decision_value(value) or after.get(key) != day.isoformat():
            raise OpError(f"the edit of the entry of {old.date} would replace its metadata `{key}`. Nothing was "
                          "written")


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
        both = [*((n, c) for c, n in sorted(spent & set(_spent(theirs).items()))),
                *((n, c) for _, n, c in sorted(sides & set(theirs)))]
        if both:
            amount, currency = both[0]  # What is the same in the two: the total, not one part of a split.
            return [f"this looks like an entry that the books have already: {e.date} "
                    f"{e.payee or e.narration or '(no payee)'}, {core.amount_text(amount.copy_abs())} {currency} (the same "
                    f"amount, at most {LIKE_DAYS} days apart)"]
    return []


def _booked_entries(text: str) -> list[data.Transaction]:
    """The transactions of the text of one ledger file, with the amounts that Beancount works out."""
    entries, _, options = parser.parse_string(text)
    return [e for e in booking.book(entries, options)[0] if isinstance(e, data.Transaction)]


def _entry_before(ledger: Ledger, wanted: str):
    """The entry that had this tx_id until a plan edited it, or None. The commit of that plan wrote the tx_id into the
    file (core.EDITED_FROM), so the file before that commit has the entry. The id is a hash of the entry and its
    place: an entry with the same id is that one."""
    r = core.git(ledger.root, "log", "-n", "20", "--no-show-signature", "--no-ext-diff", "--no-renames", "-z",
                 "--name-only", "--format=%x1e%P", "-S", wanted, "HEAD", "--", "*.beancount")
    for record in r.stdout.split("\x1e")[1:]:
        parents, _, names = record.partition("\0")
        for name in names.strip("\n\0").split("\0") if parents.strip() else ():
            old = core.git(ledger.root, "show", f"{parents.split()[0]}:{name}")
            for e in _booked_entries(old.stdout) if old.returncode == 0 else ():
                here = e._replace(meta={**e.meta, "filename": str(ledger.root / name)})
                if core.tx_id(ledger.root, here, ledger.rel) == wanted:
                    return e
    return None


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
        if total < 0 and _refund(ledger, day, payee or narration, f"{payee} {narration}", total.copy_negate(),
                                 currency, own):
            continue
        out.append(f"{core.amount_text(total.copy_abs())} {currency} {way}, and it goes to the {kind} account "
                   f"{', '.join(wrong)}" + (" (right for a refund only)" if total < 0 else ""))
    return out


def _notes(warnings: list[str]) -> list[str]:
    return [f"Note: {w}." for w in warnings]


IMPORT_HELP = "the import_id of an imported line, in place of the tx_id: it stays the same after an edit"
WAS_HELP = "the date and the amount that you saw: the edit is refused when the entry has others"


# review.list


class ReviewListIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    limit: int = Field(50, ge=1, le=500, description="the most lines to list (the oldest first)")
    offset: int = Field(0, ge=0, description="leave out this many lines first: next_offset of the page before")
    root: str | None = Field(None, description=ROOT_HELP)


class ReviewItem(BaseModel):
    tx_id: str  # Give it to review.decide or tx.edit. It changes when the entry changes.
    import_id: str = ""  # An imported line: a name that never changes. Give it in place of the tx_id.
    date: str
    flag: str
    payee: str
    bank_payee: str = ""  # What the bank wrote, when a person renamed the line.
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
    total: int = 0  # The same number.
    next_offset: int | None = None  # The offset of the next page. None: this is the last one.
    items: list[ReviewItem]
    open_categories: list[str]  # The Expenses and Income accounts open today: the targets of a decision.
    # The transfer and cash accounts open today (a card payment, an ATM withdrawal): targets of a decision too.
    open_transfers: list[str]
    summary: str
    warnings: list[str] = Field(default_factory=list)


def _item(ledger: Ledger, e) -> ReviewItem:
    c, main = core.counter(e), core.main_posting(e)
    number, currency = core._units(main) if main is not None else ("", "")
    meta = e.meta or {}
    return ReviewItem(tx_id=ledger.tx_id(e), import_id=core.import_id_of(e), date=e.date.isoformat(),
                      flag=e.flag or "", payee=e.payee or "", bank_payee=str(meta.get(BANK_PAYEE) or ""),
                      narration=e.narration or "", account=main.account if main else "",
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
                   key=lambda e: (e.date, e.meta.get("lineno", 0), ledger.rel(e.meta.get("filename"))))
    end = inp.offset + inp.limit
    items = [_item(ledger, e) for e in lines[inp.offset:end]]
    page = (f"; the first {len(items)} are listed" if not inp.offset else f"; this page has none (offset "
            f"{inp.offset})" if not items else f"; {inp.offset + 1} to {inp.offset + len(items)} are listed")
    locked = sum(1 for e in lines if ledger.locked(e.date))
    summary = (f"No line of the book {ledger.book.id} waits for a decision." if not lines else
               f"{_plural(len(lines), 'line')} of the book {ledger.book.id} {'waits' if len(lines) == 1 else 'wait'} "
               "for a decision"
               + (f" ({locked} of them in a locked period, which no decision can change)" if locked else "")
               + (page if len(items) < len(lines) else "")
               + ". Decide them with review.decide: a tx_id and an open category (or "
               "transfer or cash account) each.")
    warnings = [f"the book has {len(ledger.errors)} load errors: a write is refused until they are fixed"] \
        if ledger.errors else []
    return ReviewListOut(ok=True, book=ledger.book.id, count=len(lines), total=len(lines),
                         next_offset=end if end < len(lines) else None, items=items,
                         open_categories=ledger.open_categories(),
                         open_transfers=sorted(a for a in ledger.opens if core.is_transfer_target(a)
                                               and not ledger.inactive(a, core.today())),
                         summary=summary, warnings=warnings)


# review.decide


class ReviewDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tx_id: str = Field("", description="the tx_id of a waiting line (review.list)")
    import_id: str = Field("", description=IMPORT_HELP)
    was: Was | None = Field(None, description=WAS_HELP)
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


def _with_meta(body: list[str], values: dict[str, str]) -> list[str]:
    """The block with these texts in its entry metadata."""
    for key, value in values.items():
        body = core.set_meta(body, key, core.quoted(value))
    return body


def _kept_bank_text(e, payee, narration) -> dict[str, str]:
    """The metadata that keeps what the bank wrote ({BANK_PAYEE: text}) when an edit changes the name that a person
    sees on an imported line: a rule made from the line then still matches the next one. {} when nothing is lost: a line
    with no import-id, a text that is kept already, or an edit that leaves the name as it is. A line on which the bank
    wrote no name keeps the empty text: the first name that a person gives is never taken for the one of the bank."""
    if not core.import_id_of(e) or BANK_PAYEE in (e.meta or {}):
        return {}
    was = core.bank_text(e)
    after = core.bank_text(e._replace(payee=e.payee if payee is KEEP else payee,
                                      narration=e.narration if narration is KEEP else narration))
    return {BANK_PAYEE: was} if was != after else {}


def _decide_one(ledger: Ledger, d: ReviewDecision, today: dt.date, seen: set[int]):
    e = core.locate(ledger, tx_id=d.tx_id, import_id=d.import_id, was=d.was, what="waiting line")
    name = (d.tx_id or d.import_id).strip()
    if id(e) in seen:
        raise OpError(f"the line {name} is in the decisions two times. Give one decision for each line")
    seen.add(id(e))
    if not core.waiting(e):
        raise OpError(f"the line {name} of {e.date} does not wait for a decision (it has the flag * and no "
                      "Uncategorized account). To change it, use tx.edit")
    why = ledger.locked(e.date)
    if why:
        raise OpError(f"the line {name} is dated {e.date}: {why}. A change of a closed period is not a task: the "
                      "owner decides it, outside bookbot. Nothing was written")
    target = _decision_target(ledger, d.account, e)
    narration = core.clean_text(d.narration, "narration") if d.narration.strip() else KEEP
    block, old, lines = _checked_block(ledger, e)
    unc = [i for i, p in enumerate(old.postings) if UNCATEGORIZED.match(p.account)]
    others = [i for i, p in enumerate(old.postings) if not p.account.startswith(FUNDING)]
    pick = unc if unc else others
    if not pick:
        raise OpError(f"the line {name} of {e.date} has no category posting (a transfer between bank, card or "
                      'other asset or liability accounts). To mark it done, use tx.edit with flag "*"')
    if len(pick) != 1:
        raise OpError(f"the line {name} of {e.date} has {len(pick)} postings that a decision could change. "
                      "Split it with tx.edit (splits) instead")
    c = pick[0]
    body = block.body
    new_body = list(body)
    new_body[0] = core.rewrite_head(body[0], flag="*", narration=narration)
    new_body[lines[c]] = core.replace_account(body[lines[c]], target)
    key = decision_key(ledger)
    kept = _kept_bank_text(e, KEEP, narration)
    new_body = _with_meta(new_body, {**kept, key: today.isoformat()})
    new = core.parse_block(new_body)
    want = [(target, *_shape(p)[1:]) if i == c else _shape(p) for i, p in enumerate(old.postings)]
    if (new.date != e.date or new.flag != "*" or (new.payee or "") != (e.payee or "")
            or (new.narration or "") != ((e.narration or "") if narration is KEEP else narration)
            or [_shape(p) for p in new.postings] != want
            or not _kept(old, new, {**kept, key: today.isoformat()})):
        raise OpError(f"the edit of the line of {e.date} did not give the entry it should. Nothing was written")
    _facts_stay(old, new, today)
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

    A line is named by its tx_id or, when it was imported, by its import_id. It never changes the date, the payee or the
    bank or card posting, refuses a locked period and a stale tx_id, and runs check.all after the write (every file goes
    back when it fails)."""
    def make(ledger: Ledger) -> Plan:
        _loads(ledger)
        today = core.today()
        blocks: dict[Path, list] = defaultdict(list)
        previews, shown, days = [], [], []
        warnings: list[str] = []
        seen: set[int] = set()
        for d in inp.decisions:
            block, new_body, preview, notes, day = _decide_one(ledger, d, today, seen)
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
    import_id: str = ""  # An imported line: a name that never changes. Give it in place of the tx_id.
    date: str
    flag: str
    payee: str
    bank_payee: str = ""  # What the bank wrote, when a person renamed the line.
    narration: str
    amount: str = ""  # The amount of the bank or card side, as booked (for `was`).
    currency: str = ""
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
            text = " ".join([e.payee or "", e.narration or "", str((e.meta or {}).get(BANK_PAYEE) or ""),
                             *(p.account for p in e.postings)])
            if query not in " ".join(text.split()).casefold():
                continue
        found.append(e)
    found.sort(key=lambda e: (e.date, e.meta.get("lineno", 0)), reverse=True)
    items = []
    for e in found[:inp.limit]:
        main = core.main_posting(e)
        amount, currency = core._units(main) if main is not None else ("", "")
        items.append(FoundTx(tx_id=ledger.tx_id(e), import_id=core.import_id_of(e), date=e.date.isoformat(),
                             flag=e.flag or "", payee=e.payee or "", bank_payee=str(e.meta.get(BANK_PAYEE) or ""),
                             narration=e.narration or "", amount=amount, currency=currency,
                             postings=[f"{p.account} {core.amount_line(p)}".strip() for p in e.postings],
                             locked=bool(ledger.locked(e.date)), waiting=core.waiting(e),
                             file=ledger.rel(e.meta.get("filename")), line=int(e.meta.get("lineno") or 0)))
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
    tx_id: str = Field("", description="the tx_id of the entry (tx.find or review.list)")
    import_id: str = Field("", description=IMPORT_HELP)
    was: Was | None = Field(None, description=WAS_HELP)
    payee: str | None = Field(None, description="a new payee (empty text: no payee). An imported line keeps the "
                                                "text of the bank in its metadata")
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
    import_id: str = ""  # Its import_id, which stays.


BALANCE_SHEET = ("Assets:", "Liabilities:", "Equity:")


def _primary(old, e) -> int:
    side = core.own_sides(old.postings)
    if len(side) != 1:
        raise OpError(f"the entry of {e.date} has {len(side)} bank, card or other asset or liability postings. "
                      "`account` and `splits` need exactly one (the side that never changes)")
    return side[0]


@dataclass
class _Edited:
    """An entry with an edit, checked: its block, the new lines, and the entry before (as parsed) and after."""

    block: core.Block
    body: list[str]
    old: data.Transaction
    new: data.Transaction
    decided: bool  # The edit decided a waiting line.


def _edit_entry(ledger: Ledger, e, inp: EditIn, *, decide: bool = False, least: int = 2,
                marks: dict[str, str] | None = None) -> _Edited:
    """The entry with the edit of inp: the payee, the narration, the flag, the other account or the splits. It never
    changes the date or the bank or card posting. decide: an account or splits decide a waiting line, whatever its flag
    and its accounts. least: the fewest splits. marks: metadata of bookbot that the entry gets with it (EDITED_FROM,
    CASH_SETTLED)."""
    for key in marks or {}:
        if key in (e.meta or {}) and not core.mark_is_ours(key, e.meta[key]):
            raise OpError(f"the entry of {e.date} has the metadata `{key}` with a text that bookbot did not write. "
                          "bookbot keeps a mark of its own under this name, and it never takes the place of your text: "
                          "give your text another name first. Nothing was written")
    if not marks and all(x is None for x in (inp.payee, inp.narration, inp.account, inp.splits, inp.flag)):
        raise OpError("give at least one of payee, narration, account, splits, flag: nothing would change")
    if inp.account is not None and inp.splits is not None:
        raise OpError("give account or splits, not both")
    why = ledger.locked(e.date)
    if why:
        raise OpError(f"the entry {(inp.tx_id or inp.import_id).strip()} is dated {e.date}: {why}. A change of a "
                      "closed period is not a task: the owner decides it, outside bookbot. Nothing was written")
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
            new_body, want = _split(ledger, inp.splits or [], e, old, body, new_body, lines, primary, others, least)
    flag = inp.flag or e.flag
    meta = {**_kept_bank_text(e, payee, narration), **(marks or {})}
    settles = _settles(e, old, want, inp)
    if settles or (decide and core.waiting(e) and not (inp.account is None and inp.splits is None)):
        # The account or the splits take the place of every Uncategorized posting of a waiting (!) line: the line is
        # decided, as review.decide would do it (the flag * and `decided: <today>`), so it leaves review.list.
        flag, key = "*", decision_key(ledger)
        settles, meta = True, {**meta, key: core.today().isoformat()}
        new_body[0] = core.rewrite_head(new_body[0], flag="*")
    new_body = _with_meta(new_body, meta)
    new = core.parse_block(new_body)
    if new_body == body:
        raise OpError("the entry would not change. Nothing was written")
    if (new.date != e.date or new.flag != flag
            or (new.payee or "") != ((e.payee or "") if payee is KEEP else payee)
            or (new.narration or "") != ((e.narration or "") if narration is KEEP else narration)
            or [_shape(p) for p in new.postings] != want or not _kept(old, new, meta)):
        raise OpError(f"the edit of the entry of {e.date} did not give the entry it should. Nothing was written")
    _facts_stay(old, new, core.today())
    return _Edited(block, new_body, old, new, settles)


def _edit_plan(ledger: Ledger, inp: EditIn) -> Plan:
    _loads(ledger)
    e = core.locate(ledger, tx_id=inp.tx_id, import_id=inp.import_id, was=inp.was)
    done = _edit_entry(ledger, e, inp)
    block, old, new = done.block, done.old, done.new
    rel = core.rel_path(ledger.root, block.path)
    previews = [f"Before: {core.one_line(e)}", f"After:  {core.one_line(new)}"]
    if done.decided:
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
    return Plan(changes=_join({block.path: [(block, done.body)]}), head=f"change the entry of {e.date} in {rel}",
                done=f"changed the entry of {e.date} in {rel}", previews=[*previews, *_notes(look)],
                warnings=[*warnings, *look], message=message,
                extra={"tx_id": ledger.tx_id(e), "import_id": core.import_id_of(e)})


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


def _split(ledger: Ledger, legs: list[SplitLeg], e, old, body, new_body, lines, primary: int, others: list[int],
           least: int = 2):
    if len(legs) < least:
        raise OpError("splits needs two legs or more (for one account, give account)")
    if any(p.cost is not None or p.price is not None for p in old.postings):
        raise OpError(f"the entry of {e.date} has a cost or a price: bookbot does not split it")
    first_posting = lines[0]
    extra_lines = [i for i in range(first_posting, len(body)) if i not in lines and not body[i].strip().startswith(";")]
    if extra_lines:
        raise OpError(f"the entry of {e.date} has posting metadata: bookbot does not split it")
    if any(old.postings[i].flag for i in others):
        raise OpError(f"the entry of {e.date} has a posting with a flag of its own, and the parts would lose it: "
                      "bookbot does not split it. Nothing was written")
    main = e.postings[primary]
    if main.units is None or not isinstance(main.units.number, Decimal):
        raise OpError(f"the bank or card posting of the entry of {e.date} has no amount")
    currency = str(main.units.currency)
    with decimal.localcontext() as ctx:
        ctx.prec = max(ctx.prec, DECIMAL_PREC)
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
        if total != main.units.number.copy_negate():
            raise OpError(f"the splits add up to {core.amount_text(total)} {currency}; they must add up to "
                          f"{core.amount_text(main.units.number.copy_negate())} {currency} (the bank or card side, "
                          "with the other sign). Nothing was written")
    indent = body[lines[others[0]]][:len(body[lines[others[0]]]) - len(body[lines[others[0]]].lstrip(" \t"))]
    eol = "\r\n" if body[0].endswith("\r\n") else "\n"
    end = core.amount_end(body[lines[others[0]]]) or core.amount_end(body[lines[primary]])
    drop = [lines[i] for i in others]
    # A comment at the end of a line that goes away stays, on a line of its own above the parts.
    comments = [body[i].rstrip("\r\n").partition(";")[2] for i in drop if ";" in body[i]]
    new_lines = [*(f"{indent};{text}{eol}" for text in comments),
                 *(core.posting_text(indent, a, amt, cur, eol, end) for a, amt, cur in parsed)]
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

    The entry is named by its tx_id or, when it was imported, by its import_id. It never changes the date or the bank or
    card posting. Splits must add up exactly. It refuses a locked period and a stale tx_id, and runs check.all after
    the write (every file goes back when it fails)."""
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


def _starts_empty(specs: list[PostingSpec]) -> bool:
    """A starting balance of 0: one bank, card or cash account against an Equity account. It says that nothing was
    there on the first day, so the only entry with an amount of 0 is this one."""
    accounts = [s.account.strip() for s in specs]
    return (len(accounts) == 2 and any(a.startswith("Equity:") for a in accounts)
            and any(a.startswith(FUNDING) for a in accounts))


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
        if amount == 0 and not _starts_empty(specs):
            raise OpError(f"posting {n}: the amount is 0")
        rows.append((account, amount, currency))
    if len(missing) > 1:
        raise OpError("at most one posting may leave out its amount (it gets the balance)")
    with decimal.localcontext() as ctx:
        ctx.prec = max(ctx.prec, DECIMAL_PREC)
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
            rows[missing[0]] = (row[0], sums[row[2]].copy_negate(), row[2])
        else:
            off = {c: s for c, s in sums.items() if s != 0}
            if off:
                raise OpError("the postings do not balance: " + ", ".join(f"{core.amount_text(s)} {c}" for c, s in
                                                                          sorted(off.items()))
                              + " left over. Nothing was written")
    return [(a, cast(Decimal, n), c) for a, n, c in rows]  # Every amount is set: the one missing got the balance.


def _open_day(ledger: Ledger, day: dt.date) -> None:
    why = ledger.locked(day)
    if why:
        raise OpError(f"{day}: {why}. A new entry in a closed period is a change of it: refused")


def _new_entry(ledger: Ledger, day: dt.date, flag: str, payee: str, narration: str, legs: list[Leg],
               meta: dict[str, str] | None = None) -> tuple[Path, str]:
    """(the ledger file of its year, the text) of a new entry, read back and compared."""
    text = (f"{day} {flag} {core.quoted(payee)} {core.quoted(narration)}\n"
            + "".join(f"  {k}: {core.quoted(v)}\n" for k, v in (meta or {}).items())
            + "".join(core.posting_text("  ", a, n, c) for a, n, c in legs))
    entry = core.parse_block(text)
    if ((entry.payee or "") != payee or (entry.narration or "") != narration or entry.date != day
            or _legs(entry.postings) != legs or _meta(entry.meta) != (meta or {})):
        raise OpError("the new entry does not read back as given. Nothing was written")
    path = year_file(ledger, day.year)
    why = core.editable(ledger, path)
    if why:
        raise OpError(f"the entry cannot go into {core.rel_path(ledger.root, path)}: {why}")
    return path, text


def _with_entry(ledger: Ledger, old: str | None, day: dt.date, text: str) -> str:
    """The text of a ledger file with one more entry at its end. None: a new file of the year of the day."""
    if old is None:
        return f"; The entries of {day.year} in the {ledger.book.id} book.\n\n" + text
    eol = "\r\n" if "\r\n" in old else "\n"
    return (old.rstrip("\r\n") + eol + eol if old.strip() else old) + text.replace("\n", eol)


def _add_plan(ledger: Ledger, inp: AddIn) -> Plan:
    _loads(ledger)
    day = core.date_of(inp.date)
    _open_day(ledger, day)
    payee = core.clean_text(inp.payee, "payee", required=True)
    narration = core.clean_text(inp.narration, "narration")
    legs = _postings(ledger, inp.postings, day)
    path, text = _new_entry(ledger, day, inp.flag, payee, narration, legs)
    new_text = _with_entry(ledger, core.read_exact(path) if path.exists() else None, day, text)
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


def _new_account(ledger: Ledger, account: str, open_date: str, currency: str, note: str) -> tuple[Path, str, dt.date]:
    """(the accounts file of the book, the text, the day) of the open entry of a new account, read back and compared."""
    account = account.strip()
    if not core.ACCOUNT.fullmatch(account):
        raise OpError(f"{account!r} is not an account name: it starts with Assets, Liabilities, Equity, Income or "
                      "Expenses, then parts that start with a capital letter or a digit, with ':' between them "
                      "(for example Expenses:Hobbies or Assets:US:401k)")
    if account in ledger.opens:
        closed = f", and was closed on {ledger.closes[account]}" if account in ledger.closes else ""
        raise OpError(f"{account} is an account of the book already: it opened on {ledger.opens[account]}{closed}")
    day = core.date_of(open_date, "open_date") if open_date.strip() else _default_open(ledger)
    why = ledger.locked(day)
    if why:
        raise OpError(f"{day}: {why}. Open the account on a day after the locked periods")
    currency = currency.strip() or ledger.currency()
    if currency and not CURRENCY.fullmatch(currency):
        raise OpError(f"{currency!r} is not a currency")
    note = core.clean_text(note, "note")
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
    entries, errors, _ = parser.parse_string(text)
    if (errors or len(entries) != 1 or not isinstance(entries[0], data.Open) or entries[0].account != account
            or entries[0].date != day or list(entries[0].currencies or []) != ([currency] if currency else [])
            or (note and entries[0].meta.get("note") != note)):
        raise OpError("the open entry does not read back as given. Nothing was written")
    return path, text, day


def _with_account(old: str, text: str) -> str:
    """The text of an accounts file with one more open entry at its end."""
    eol = "\r\n" if "\r\n" in old else "\n"
    return old.rstrip("\r\n") + eol + text.replace("\n", eol) if old.strip() else text


def _account_line(text: str) -> str:
    """An open entry in a preview line."""
    entry = cast(data.Open, parser.parse_string(text)[0][0])
    currency, note = ", ".join(entry.currencies or []), entry.meta.get("note")
    return (f"{entry.date}  open {entry.account}" + (f" ({currency})" if currency else "")
            + (f"  note: {note}" if note else ""))


def _account_plan(ledger: Ledger, inp: AccountIn) -> Plan:
    _loads(ledger)
    path, text, _ = _new_account(ledger, inp.account, inp.open_date, inp.currency, inp.note)
    account, rel, preview = inp.account.strip(), core.rel_path(ledger.root, path), _account_line(text)
    return Plan(changes={path: _with_account(core.read_exact(path), text)},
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
    payee: str = Field("", description="the exact payee text, or the description of a line that has no payee (no "
                                       "regex; case and spaces between words do not count). For a line that you "
                                       "renamed, your name works too: the rule gets the text of the bank")
    import_id: str = Field("", description="make the rule from this imported line, in place of a payee")
    tx_id: str = Field("", description="make the rule from this entry, in place of a payee")
    account: str = Field(description="the category for that payee: an open Expenses or Income account; or an open "
                                     "Assets:Transfers:... account (a card payment: a transfer, not spending)")
    accounts: list[str] = Field(default_factory=list, max_length=50, description="only for lines on these bank or "
                                "card accounts (empty: on any account). A payee can have one rule for each set of "
                                "accounts that share none")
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


# The comment above a rule that a plan made from an entry, and the line of the rule below it. With fullmatch.
MADE_FROM = re.compile(r"[ \t]*# Made from the entry with the tx_id ([0-9a-f]{16})[ \t]*")
RULE_ID = re.compile(r"[ \t]*- id:[ \t]*([^\s#]+)[ \t]*(?:#.*)?")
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
    """The text of an entry that a payee_exact rule compares when it is imported: what the bank wrote (core.bank_text),
    also after a rename. "" for a placeholder of a connector."""
    return shown_payee(core.bank_text(tx), "")


def _bank_side(tx):
    """The posting on the bank or card side of an entry, or None: a transfer account is the other side of a bank or card
    line, not its bank side."""
    side = core.own_sides(tx.postings)
    return tx.postings[side[0]] if side else None


def _other_side(tx) -> tuple[str, list[str]]:
    """(the amount on the bank or card side, the accounts of the other side)."""
    bank = _bank_side(tx)
    others = [p.account for p in tx.postings
              if not p.account.startswith(FUNDING) or (p is not bank and core.is_transfer_target(p.account))]
    return core.amount_line(bank) if bank is not None else "", others


NO_BANK_TEXT = ("the bank wrote no name and no description on {}, so a rule cannot know the next one. Decide such "
                "lines one by one (review.decide)")


def _rule_payee(ledger: Ledger, payee: str, tx_id: str = "", import_id: str = "",
                after: Mapping[int, Any] | None = None) -> tuple[str, str]:
    """(the text that a rule must match, a note). From an entry: what the bank wrote. From a payee: that text; when only
    a rename of a person has it, the text of the bank that the rename keeps, because no new line will have the name.
    Only an imported line says what the bank writes, never a payment in cash at the same shop. after, for a payee:
    id(entry) -> the entry as an edit of the same plan leaves it, so a rule finds the same line when the plan is sent
    again. (From an entry, the text is the one before the edits of the plan: a new name is not what the bank wrote.)"""
    after = after or {}
    if sum(bool(x.strip()) for x in (payee, tx_id, import_id)) != 1:
        raise OpError("the payee is empty, and there is no tx_id or import_id: say whose lines the rule sorts"
                      if not (tx_id + import_id).strip() else "give one of payee, tx_id and import_id, not two of them")
    if not payee.strip():
        e = core.locate(ledger, tx_id=tx_id, import_id=import_id)
        if not exact_key(core.bank_text(e)):
            raise OpError(NO_BANK_TEXT.format(f"the line of {e.date}"))
        return core.clean_text(core.bank_text(e), "text of the bank", required=True), ""
    payee = core.clean_text(payee, "payee", required=True)
    key = exact_key(payee)
    texts: dict[str, str] = {}  # What the bank wrote on the lines with this name.
    blank = False  # It wrote nothing on one of them.
    for e in ledger.transactions():
        tx = after.get(id(e), e)
        if not core.import_id_of(tx):
            continue
        if exact_key(_imported_payee(tx)) == key or (
                BANK_PAYEE in (tx.meta or {}) and exact_key(tx.payee or tx.narration or "") == key):
            text = core.bank_text(tx)
            if exact_key(text):
                texts.setdefault(exact_key(text), text)
            else:
                blank = True
    if blank and not texts:
        raise OpError(NO_BANK_TEXT.format(f"the line that you call {payee!r}"))
    if len(texts) > 1:
        shown = ", ".join(json.dumps(x, ensure_ascii=False) for x in sorted(texts.values())[:5])
        raise OpError(f"{payee!r} is the name of lines on which the bank wrote {len(texts)} different texts "
                      f"({shown}). Add one rule for each: give the import_id of one of its lines in place of the payee")
    if texts and key not in texts:
        text = core.clean_text(next(iter(texts.values())), "text of the bank", required=True)
        return text, f'"{payee}" is your name for it. The bank writes "{text}", so the rule looks for that'
    return payee, ""


def _rule_accounts(ledger: Ledger, accounts: Iterable[str]) -> list[str]:
    """The funding accounts of a rule: open bank, card or cash accounts, each one time, sorted."""
    out = set()
    for account in accounts:
        account = _open(ledger, account, core.today())
        if not account.startswith(FUNDING):
            raise OpError(f"the accounts of a rule are the bank or card accounts of the lines, not {account!r}")
        out.add(account)
    return sorted(out)


def _on_accounts(accounts: Sequence[str]) -> str:
    return f"on {', '.join(accounts)}" if accounts else "on any account"


class _RuleBook:
    """The rules file of a book, with the exact-payee rules that a plan adds to it (first in the list)."""

    def __init__(self, ledger: Ledger) -> None:
        from bookbot.connectors.post import RULE_FORMAT, RULE_PROFILE

        self.format, self.profile = RULE_FORMAT, RULE_PROFILE
        self.path = rules_file(ledger)
        self.rel = core.rel_path(ledger.root, self.path)
        self.text = core.read_exact(self.path)
        try:
            self.old = yaml.safe_load(self.text) or {}
        except yaml.YAMLError as e:
            raise OpError(f"{self.rel} is not valid YAML: {' '.join(str(e).split())[:200]}") from None
        if not isinstance(self.old, dict):
            raise OpError(f"{self.rel} must be a mapping with a `rules` list")
        try:
            self.rules = list(load_yaml(self.path, self.format, self.profile, data=self.old).rules)
        except RuleError as e:
            raise OpError(f"{self.rel} is not a rules file of the bookbot connectors, so rules.add does not edit it: "
                          f"{e}") from None
        self.added: list[dict] = []  # The new rules as YAML data, the last one first.

    def overlaps(self, payee: str, accounts: Sequence[str]) -> list[Rule]:
        """The rules for exactly this payee that can take a line on one of these accounts (none: on any account)."""
        key = exact_key(payee)
        return [r for r in self.rules if any(exact_key(x.value) == key for x in r.match.exact)
                and (not accounts or not r.match.accounts or set(accounts) & set(r.match.accounts))]

    def has(self, payee: str, target: str, accounts: Sequence[str]) -> bool:
        """The file has this very rule already: the same payee, target and accounts, and no other condition."""
        return any(r.to == target and set(r.match.accounts) == set(accounts)
                   and r.match == Match(exact=r.match.exact, accounts=r.match.accounts)
                   for r in self.overlaps(payee, accounts))

    def made_from(self, tx_id: str, target: str, accounts: Sequence[str]) -> str:
        """The payee of the rule that a plan made for this target and these accounts from the entry that had this
        tx_id, or "". The comment above the rule says so (MADE_FROM), whatever became of the entry since."""
        lines = self.text.splitlines()
        for line, after in zip(lines, lines[1:], strict=False):
            made, rule_id = MADE_FROM.fullmatch(line), RULE_ID.fullmatch(after)
            if made and rule_id and made.group(1) == tx_id:
                payees = [x.value for r in self.rules if r.id == rule_id.group(1) for x in r.match.exact]
                if len(payees) == 1 and self.has(payees[0], target, accounts):
                    return payees[0]
        return ""

    def also(self, payee: str, accounts: Sequence[str]) -> list[str]:
        """The pattern rules of the file that take this payee too."""
        return [f"{r.id} (to {r.to})" for r in self.rules if not r.match.exact and r.match.text
                and (not accounts or not r.match.accounts or set(accounts) & set(r.match.accounts))
                and any(all(t.regex.search(" ".join(p.text.values())) for t in r.match.text)
                        for p in self._probes(payee, accounts))]

    @staticmethod
    def _probes(payee: str, accounts: Sequence[str]) -> list[Candidate]:
        """Lines that a rule for this payee must take: with the text as their payee, or (with no payee) as their
        narration, on each of its accounts."""
        return [Candidate(text=text, amount=Decimal(1), date=core.today(), account=account)
                for text in ({"payee": payee, "narration": ""}, {"payee": "", "narration": payee})
                for account in accounts or [""]]

    def add(self, payee: str, target: str, accounts: Sequence[str], note: str, tx_id: str = "") -> str:
        """Add a rule and return its id. OpError when a rule of the file has the payee on one of the accounts. tx_id: of
        the entry that a row of a plan named, for made_from."""
        taken = self.overlaps(payee, accounts)
        if taken:
            rule = taken[0]
            raise OpError(f"the rule {rule.id!r} of {self.rel} is for the payee {payee!r} already: "
                          f"{_on_accounts(rule.match.accounts)}, to {rule.to}. Change that rule by review if its "
                          "category is wrong" + (", or give only accounts that it does not have" if rule.match.accounts
                                                 else ""))
        rule_id = _rule_id(payee, {r.id for r in self.rules})
        item = [f"# {core.today()}: {note or 'added with bookbot rules.add'}",
                *([f"# Made from the entry with the tx_id {tx_id}"] if tx_id else []), f"- id: {rule_id}",
                f"  payee_exact: {json.dumps(payee, ensure_ascii=False)}",
                *([f"  accounts: {json.dumps(list(accounts))}"] if accounts else []), f"  to: {target}"]
        raw: dict[str, Any] = {"id": rule_id, "payee_exact": payee, "to": target}
        if accounts:
            raw["accounts"] = list(accounts)
        self.text = insert_rule(self.text, item)
        self.added.insert(0, raw)
        self.rules[:0] = parse_rules([raw], self.format, self.profile).rules
        return rule_id

    def validate(self) -> list[str]:
        """Why the new text is not the old rules with the new ones before them. Empty: it is."""
        try:
            new_data = yaml.safe_load(self.text) or {}
        except yaml.YAMLError as e:
            return [f"the new {self.rel} is not valid YAML: {' '.join(str(e).split())[:200]}"]
        if new_data != {**self.old, "rules": [*self.added, *(self.old.get("rules") or [])]}:
            return [f"the new {self.rel} does not read back as the old rules with the new ones: add the rule by hand"]
        try:
            rules = load_yaml(self.path, self.format, self.profile, data=new_data)
        except RuleError as e:
            return [str(e)]
        for raw in self.added:
            found = [rules.first_match(p) for p in self._probes(raw["payee_exact"], raw.get("accounts") or [])]
            if any(got is None or got.id != raw["id"] for got in found):
                return ["the new rule is not the first rule for its payee"]
        return []


@dataclass
class _Reach:
    """The entries of the book that have the payee of a rule."""

    matched: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)  # In another category.
    waiting: int = 0


def _reach(ledger: Ledger, payee: str, target: str, accounts: Sequence[str]) -> _Reach:
    key, out = exact_key(payee), _Reach()
    for tx in sorted(ledger.transactions(), key=lambda e: e.date, reverse=True):
        if exact_key(_imported_payee(tx)) != key:
            continue
        bank = _bank_side(tx)
        if accounts and (bank is None or bank.account not in accounts):
            continue
        amount, cats = _other_side(tx)
        line = f"{tx.date}  {tx.payee or tx.narration}  {amount}  -> {', '.join(cats) or '(no category)'}"
        out.matched.append(line)
        if core.waiting(tx):
            out.waiting += 1
        elif set(cats) != {target}:
            out.conflicts.append(line)
    return out


def _no_placeholder(payee: str) -> None:
    if is_placeholder(payee):
        raise OpError(f"{payee!r} is what bookbot writes when the bank gives no name for a line. Lines that have "
                      "nothing in common have it, so it cannot be a rule. Decide these lines one by one "
                      "(review.decide)")


def _rule_plan(ledger: Ledger, inp: RuleIn) -> Plan:
    _loads(ledger)
    payee, renamed = _rule_payee(ledger, inp.payee, inp.tx_id, inp.import_id)
    _no_placeholder(payee)
    target = _rule_target(ledger, inp.account)
    transfer = target.startswith(core.TRANSFERS)
    accounts = _rule_accounts(ledger, inp.accounts)
    note = core.clean_text(inp.note, "note")
    book = _RuleBook(ledger)
    rel, also = book.rel, book.also(payee, accounts)
    rule_id = book.add(payee, target, accounts, note)
    reach = _reach(ledger, payee, target, accounts)
    matched, conflicts, waiting_count = reach.matched, reach.conflicts, reach.waiting
    only = f"{_on_accounts(accounts)} only" if accounts else _on_accounts(accounts)
    previews = [f'New rule {rule_id}: payee exactly "{payee}" -> {target} (first in {rel})',
                *([f"{renamed}."] if renamed else []),
                "It takes every new imported line whose payee is exactly this text (or, when the bank gives no payee, "
                f"whose description is), {only} and with either sign"
                + (", and books it to that account with the flag *: a transfer, not spending." if transfer else
                   " (a refund too), and books it to that category with the flag *."),
                f"{len(matched)} {'entry' if len(matched) == 1 else 'entries'} of the book "
                f"{'has' if len(matched) == 1 else 'have'} this payee{' on them' if accounts else ''}: "
                f"{len(conflicts)} in another {'account' if transfer else 'category'}, {waiting_count} waiting. A "
                "rule decides new imported lines only: it changes no entry that is in the books."]
    previews += [f"Other {'account' if transfer else 'category'}: {c}" for c in conflicts[:10]]
    if also:
        previews.append(f"Rules that take this payee too (the new rule comes first, so it wins): {', '.join(also[:5])}")
    return Plan(changes={book.path: book.text}, head=f"add 1 exact-payee rule to {rel}",
                done=f"added the rule {rule_id} to {rel}", warnings=_readers(ledger, rel),
                previews=previews, message=f'bookbot rules.add: "{payee}" -> {target}\n\n' + "\n".join(previews),
                validate=book.validate,
                extra={"rule_id": rule_id, "rules_file": rel, "matched_count": len(matched),
                       "matched_examples": matched[:10], "conflicts": conflicts[:20],
                       "conflict_count": len(conflicts), "waiting_count": waiting_count, "also_matching": also})


@op("rules.add", RuleIn, RuleOut, writes=True, confirm="RULE", surfaces=("cli", "mcp", "api"))
def rules_add(inp: RuleIn) -> dict:
    """Add a categorization rule for one exact payee (no regex) to the rules file of the book, first in the list.

    The dry run shows the blast radius: each entry with this payee (or, with no payee, this description), and the ones
    booked to another category. The target is an open Expenses or Income account, or an open Assets:Transfers:...
    account (a card payment). `accounts` keeps the rule to some bank or card accounts. A rule that another rule for the
    same payee overlaps is refused."""
    return core.run_plan(inp, "rules.add", lambda ledger: _rule_plan(ledger, inp))


# The words for a person: plain English, with no account syntax (plan.apply and cash.add)

# Also in a text that a person or a bank wrote, so more than a real account: "Expenses:food". Then a root that is left.
ACCOUNT_IN_TEXT = re.compile(r"\b(?:Assets|Liabilities|Equity|Income|Expenses)(?::[^\W_][\w-]*)+")
ROOT_IN_TEXT = re.compile(r"\b(Assets|Liabilities|Equity|Income|Expenses):")
SPLIT_MAX = 20  # The most parts of one entry.
# Account -> the name that a person gave it. The household server sets it (dashboard-prefs.yaml), so that a sentence of
# a preview has the names of the pages.
GIVEN_NAMES: ContextVar[Mapping[str, str] | None] = ContextVar("bookbot_given_names", default=None)


class _Words:
    """Entries, amounts and accounts in plain words."""

    def __init__(self, ledger: Ledger) -> None:
        from bookbot.view import plain_account, plain_accounts

        self.plain, self.many, self.given = plain_account, plain_accounts, dict(GIVEN_NAMES.get() or {})
        self.names = plain_accounts(sorted(ledger.opens)) | self.given

    def learn(self, account: str) -> None:
        self.names = self.many(sorted({*self.names, account})) | self.given

    def account(self, account: str) -> str:
        """"Groceries", "Card Payments (a transfer, not spending)"."""
        name = self.names.get(account) or self.plain(account)
        return f"{name} (a transfer, not spending)" if account.startswith(core.TRANSFERS) else name

    def text(self, text: str) -> str:
        """A text with each account in it in plain words, also in a payee or a note that it quotes. The previews have
        the exact text."""
        return ROOT_IN_TEXT.sub(r"\1 -", ACCOUNT_IN_TEXT.sub(lambda m: self.account(m.group()), text))

    @staticmethod
    def money(amount: Decimal, currency: str) -> str:
        from bookbot.dashboards import custom

        amount = amount.copy_abs()
        exact = _digits(amount) <= 2
        return custom.money(amount, currency) if exact else f"{amount:f} {currency}"

    @staticmethod
    def day(day: dt.date) -> str:
        from bookbot.dashboards import custom

        return f"{custom.MONTH_NAMES[day.month - 1]} {day.day}" + ("" if day.year == core.today().year else
                                                                  f", {day.year}")

    def entry(self, e) -> str:
        """"Corner Market, $21.40, Oct 13"."""
        who = shorten(" ".join((e.payee or e.narration or "").split()), 60) or "(no name)"
        main = core.main_posting(e)
        number, currency = core._units(main) if main is not None else ("", "")
        return ", ".join(x for x in (who, self.money(Decimal(number), currency) if number else "", self.day(e.date))
                         if x)


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}" if parts else ""


# What one plan holds. Each row is checked on its own, on the books as they are loaded one time.


class PlanPart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(description="an open category (or a transfer or cash account)")
    amount: str = Field(description="the size of this part, a positive amount in whole cents (two digits after the "
                                    "point at most, in each currency): 65.00. bookbot sets the sign, also for a refund")


class PlanCategory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(description="the new category, for example Expenses:Pets (or a new transfer account, "
                                     "Assets:Transfers:...)")
    open_date: str = Field("", description="the day it opens (default: the first open day of the book)")
    note: str = Field("", description="what it is for (kept as metadata)")


class PlanEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    import_id: str = Field("", description="the import_id of the entry (review.list and tx.find)")
    tx_id: str = Field("", description="or its tx_id, for an entry that was not imported")
    was: Was | None = Field(None, description=f"{WAS_HELP}. Each edit of a plan needs it")
    category: str = Field("", description="its new category (or a transfer or cash account). It decides a waiting line")
    splits: list[PlanPart] = Field(default_factory=list, max_length=SPLIT_MAX, description="or its parts, that add up "
                                   "to its amount")
    payee: str = Field("", description="a new name (empty: keep it). The text of the bank stays in the metadata")
    note: str = Field("", description="a new description, the narration (empty: keep it)")
    settle: Literal["wallet", "spent", "untracked"] | None = Field(
        None, description="for a cash withdrawal at the bank, what became of the cash. wallet: it is in the cash "
                          "account (`category`, or Assets:Cash). spent: all of it went to `category`. untracked: "
                          "nobody remembers (`category`, or Expenses:Cash:Untracked). A missing account is opened")
    waiting: bool = Field(False, description="true: the entry waited for a decision when you saw it. The edit is "
                                             "refused when somebody sorted it since, in another way")


KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")  # With fullmatch.
KEY_HELP = "a name of your choice for this one entry: a request with the same key adds nothing the second time"


class PlanCash(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(description=KEY_HELP)
    amount: str = Field(description="the cash that was paid, a positive amount")
    payee: str = Field(description="who was paid")
    category: str = Field("", description="an open Expenses account")
    splits: list[PlanPart] = Field(default_factory=list, max_length=SPLIT_MAX, description="or the parts, that add up "
                                   "to the amount")
    date: str = Field("", description="the day, YYYY-MM-DD (default: today)")
    note: str = Field("", description="what it was")
    cash_account: str = Field(CASH, description="the cash account that paid")


class PlanRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payee: str = Field("", description="the exact text of the bank")
    import_id: str = Field("", description="or an imported line: the rule gets the text of the bank")
    tx_id: str = Field("", description="or the tx_id of an entry")
    category: str = Field(description="where new lines go: an open category or transfer account")
    accounts: list[str] = Field(default_factory=list, max_length=50, description="only for lines on these bank or card "
                                "accounts (empty: any)")
    note: str = Field("", description="why (a comment above the rule)")


@dataclass
class _Done:
    """One row of a plan that is not refused. sentence: what it does, in plain words. previews: the same with accounts
    and amounts as they are booked. change: False when the books are like that already."""

    sentence: str
    previews: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    change: bool = True


CASH_DAYS = 31  # A withdrawal that was booked as spending at most this many days before is warned about.
# The words of a cash withdrawal at a bank. "ACH withdrawal" (a bill) is not one.
WITHDRAWAL = re.compile(r"\b(?:atm|cashpoint|cash\s*(?:machine|withdrawals?|withdrawl|wdl?|advance|disbursement)|"
                        r"(?:branch|counter|teller)\s+withdrawal)\b|^\s*withdrawal\b", re.I)
OLD_IDS = 5  # The tx_ids of an entry before its last edits that it keeps (core.EDITED_FROM).
THREE_DECIMALS = frozenset({"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"})
UNTRACKED = "Expenses:Cash:Untracked"  # Cash that nobody remembers.


def withdrawal(e) -> bool:
    """Cash that a person took out of the bank: somebody said so (core.CASH_SETTLED), or the words of the line do."""
    meta = e.meta or {}
    text = [core.bank_text(e), e.payee, e.narration, meta.get("raw-description"), meta.get("category")]
    return (core.mark_is_ours(core.CASH_SETTLED, meta.get(core.CASH_SETTLED))
            or any(WITHDRAWAL.search(str(t)) for t in text if t))


class _Draft:
    """The changes of one plan, from one load of the book: edited entries, new entries, new accounts and rules, each
    file once. An account that the plan opens is open for its later rows."""

    def __init__(self, ledger: Ledger) -> None:
        _loads(ledger)
        self.before = ledger
        self.ledger = copy.copy(ledger)
        self.ledger.opens = dict(ledger.opens)
        self.words = _Words(ledger)
        self.blocks: dict[Path, list] = defaultdict(list)
        self.accounts: list[tuple[Path, str]] = []
        self.entries: list[tuple[Path, dt.date, str]] = []
        self.rules: _RuleBook | None = None
        self.touched: set[int] = set()  # The entries that a row names, by id().
        self.after: dict[int, data.Transaction] = {}  # id() of an edited entry -> the entry after its edit.
        self.named: dict[int, Any] = {}  # id() -> an entry that a row names by the tx_id that it has now.
        self.keys: set[str] = set()
        self.new_keys: set[str] = set()  # Those of the entries that the plan adds.
        self.sent: dict[str, Any] = {}  # tx_id -> the entry of each row that needs that tx_id when it is sent again.
        self.marks: dict[int, str] = {}  # id() -> the new value of EDITED_FROM of an entry.
        self.paid: set[tuple] = set()  # The new cash payments: (day, payee, currency, amount).

    # New accounts

    def open(self, account: str, *, open_date: str = "", currency: str = "", note: str = "") -> str:
        """Open a new account. Returns its preview line."""
        path, text, day = _new_account(self.ledger, account, open_date, currency, note)
        self.accounts.append((path, text))
        self.ledger.opens[account.strip()] = day
        self.words.learn(account.strip())
        return _account_line(text)

    def open_missing(self, account: str, day: dt.date, currency: str) -> list[str]:
        """The preview line of an account that is opened because the book does not have it, or []. An account that is
        there and not open on the day is refused."""
        account = account.strip()
        if account not in self.ledger.opens:
            return [self.open(account, open_date=str(min(day, _default_open(self.ledger))), currency=currency)]
        _open(self.ledger, account, day)
        return []

    def category(self, row: PlanCategory) -> _Done:
        account = row.account.strip()
        transfers = account.startswith(core.TRANSFERS)
        if not (transfers or account.startswith(CATEGORY)) or UNCATEGORIZED.match(account):
            raise OpError(f"{account!r} is not a new category: give an Expenses or Income account with a name of its "
                          "own. For a bank or card account, use accounts.add")
        opened = self.ledger.opens.get(account)
        if opened is not None:  # Is it as the row wants it? Each row that books to it checks the day of its entry.
            if row.open_date.strip():
                wanted = core.date_of(row.open_date, "open_date")
                if wanted < opened:
                    raise OpError(f"{account} is there already, and it opens on {opened}, after {wanted}")
            why = self.ledger.inactive(account, max(core.today(), opened) if row.open_date.strip() else core.today())
            if why:
                raise OpError(why)
            return _Done(f"The category {self.words.account(account)} is there already.", change=False)
        twin = next((a for a in self.ledger.opens if a.casefold() == account.casefold()), "")
        line = self.open(account, open_date=row.open_date, note=row.note)
        what = "account for transfers" if transfers else "category"
        return _Done(f"Make a new {what}: {self.words.account(account)}.", [line],
                     [f"{account} and {twin} differ only in capital letters"] if twin else [])

    # Edits

    def entry(self, tx_id: str, import_id: str = "", was: Was | None = None) -> tuple[Any, bool]:
        """(the entry, whether it has the tx_id no more because a plan edited it). An edit changes the tx_id, so the
        entry keeps the one it had (EDITED_FROM): the same plan, sent again, finds that entry and no other. Such an old
        id only shows that a row is done already: the caller never starts a new change from it."""
        if not tx_id.strip() or import_id.strip():
            return core.locate(self.before, tx_id=tx_id, import_id=import_id, was=was), False
        wanted = core.tx_id_of(tx_id)
        now, old = self.before.by_id_all(wanted), self.before.by_old_id(wanted)
        if len(now) == 1 and any(e is not now[0] for e in old):  # Two equal entries: one took the other's place.
            raise OpError(f"the entry of {now[0].date} has the tx_id {wanted}, and another entry had it before an "
                          "edit, so it does not say which one. Look at both with tx.find, and use tx.edit. Nothing "
                          "was written")
        if not now and len(old) == 1:
            return core.locate(self.before, tx_id=self.before.tx_id(old[0]), was=was), True
        return core.locate(self.before, tx_id=wanted, was=was), False

    def edit(self, row: PlanEdit) -> _Done:
        if row.was is None:
            raise OpError("the row has no `was`: give the date and the amount of the entry as you saw them "
                          "(review.list and tx.find have both)")
        e, again = self.entry(row.tx_id, row.import_id, row.was)
        if id(e) in self.touched:
            raise OpError(f"two rows of the plan name the entry of {e.date}. Give one row for each entry")
        self.touched.add(id(e))
        if not (row.category.strip() or row.splits or row.payee.strip() or row.note.strip() or row.settle):
            raise OpError("the row changes nothing: give category, splits, payee, note or settle")
        if row.settle and row.splits:
            raise OpError("give splits or settle, not both")
        if row.tx_id.strip():
            self.sent[core.tx_id_of(row.tx_id)] = e
            if not again:
                self.named[id(e)] = e
        if row.settle:
            target = row.category.strip() or {"wallet": CASH, "untracked": UNTRACKED}.get(row.settle, "")
            done = self.settle(e, row.settle, target, row, again=again)
        else:
            done = self.edit_entry(e, row, again=again)
        if row.waiting and done.change and not core.waiting(e):
            raise OpError(f"the entry of {e.date} does not wait any more: somebody sorted it, so it changed since it "
                          "was listed. Look at it again")
        return done

    def settle(self, e, how: str, target: str, row: PlanEdit, *, again: bool = False) -> _Done:
        """What became of the cash of a withdrawal at the bank: its other side goes to target, and the bank side stays.
        An account that is missing is opened."""
        number, currency = _simple(e)
        own = e.postings[core.own_sides(e.postings)[0]].account
        if number > 0 or core.is_transfer_target(own):
            raise OpError(f"the entry of {e.date} is not a withdrawal: no money went out of a bank or card account")
        if len(e.postings) != 2:
            raise OpError(f"the entry of {e.date} is split already: change its parts with plan.apply")
        why = self.ledger.locked(e.date)
        if why:
            raise OpError(f"the entry is dated {e.date}: {why}, and a closed period does not change")
        if how == "wallet":
            target, _, opened = self.wallet(target, e.date, currency)
        else:
            target = _spending(target, "untracked category" if how == "untracked" else "category")
            opened = self.open_missing(target, e.date, currency)
        done = self.edit_entry(e, row.model_copy(update={"category": target}), again=again, settled=how)
        done.sentence += _opened_words(self.words, opened, target)
        done.previews[:0] = opened
        return done

    def keep_ids(self) -> list[str]:
        """The plan can move an entry that a row names by its tx_id, or change it for another row: then the entry gets
        a new tx_id too, and it keeps the old one (EDITED_FROM), so that the same plan finds it when it is sent again.
        Returns a preview line for each entry that gets only this mark. Call it one time, after the last row. An entry
        that cannot have the mark (a closed period, a text of a person under that name) goes without: see lost_ids."""
        lines = []
        for e in sorted(self.named.values(), key=lambda e: (str(e.meta.get("filename")), e.meta.get("lineno") or 0)):
            start, tx_id = (e.meta.get("lineno") or 0) - 1, self.before.tx_id(e)
            blocks = self.blocks.get(Path(e.meta.get("filename") or "").resolve(), [])
            own = next((n for n, (block, _) in enumerate(blocks) if block.start == start), None)
            moved = sum(len(body) - len(block.body) for block, body in blocks if block.start < start)
            if self.before.locked(e.date) or own is None and not moved or (
                    own is not None and tx_id in core.old_ids(self.after[id(e)])):
                continue
            if core.EDITED_FROM in e.meta and not core.old_ids(e):
                continue
            mark = {core.EDITED_FROM: self.old_ids(e)}
            try:
                block, body = blocks[own] if own is not None else (_checked_block(self.ledger, e)[0], [])
                body = body or block.body
                old, marked = core.parse_block(body), _with_meta(body, mark)
                new = core.parse_block(marked)
            except OpError:  # Not in a file or a layout that bookbot edits.
                continue
            if not core.same_entry(new, old) or not _kept(old, new, mark):
                continue
            self.marks[id(e)] = mark[core.EDITED_FROM]
            if own is not None:
                blocks[own] = (block, marked)
                continue
            blocks.append((block, marked))
            lines.append(f"{e.date}  {e.payee or e.narration or '(no payee)'}  (moves down in its file: it keeps its "
                         f"old tx_id in the metadata `{core.EDITED_FROM}`, and nothing else of it changes)")
        return lines

    def lost_ids(self) -> dict[str, str]:
        """tx_id -> why the plan, sent again, would not find the entry of that row, or could take another one for it.
        Such a plan is refused before it writes: a row that was applied must always read as done. Call it after
        keep_ids."""
        now: dict[str, list] = defaultdict(list)  # Each tx_id after the plan, in the files that it changes.
        added = {path.resolve() for path, _, _ in self.entries}
        for e in self.before.transactions():
            path = Path(e.meta.get("filename") or "").resolve()
            if path in self.blocks or path in added:
                blocks = self.blocks.get(path, [])
                line = e.meta.get("lineno") or 0
                line += sum(len(body) - len(block.body) for block, body in blocks if block.start < line - 1)
                after = self.after.get(id(e), e)
                now[self.before.tx_id(after._replace(meta={**after.meta, "filename": e.meta["filename"],
                                                           "lineno": line}))].append(e)
        for path, text in self.changes().items() if added else ():  # A new cash entry can get the place of an old one.
            for e in _booked_entries(text) if path in added else ():
                if str((e.meta or {}).get(CASH_KEY) or "") in self.new_keys:
                    now[self.before.tx_id(e._replace(meta={**e.meta, "filename": str(path)}))].append(e)
        out = {}
        for wanted, e in self.sent.items():
            path = Path(e.meta.get("filename") or "").resolve()
            if path not in self.blocks and path not in added:
                continue
            twin = next((x for x in now[wanted] if x is not e), None)
            marked = wanted in self.marks.get(id(e), " ".join(core.old_ids(e))).split(" ")
            use = ("give its import_id in place of the tx_id" if core.import_id_of(e) else
                   "send this row in a plan of its own, or leave it out when the entry is as you want it (for a rule, "
                   "give the payee)")
            if twin is not None:
                out[wanted] = (f"the plan would put another entry that is the same ({core.one_line(twin)}) in the "
                               f"place of the entry of {e.date}, and then the tx_id {wanted} would name both: {use}")
            elif not marked and all(x is not e for x in now[wanted]):
                out[wanted] = (f"the plan would move the entry of {e.date} in its file, so it gets a new tx_id, and "
                               f"bookbot cannot note the old one in it (a closed period, or a text of your own under "
                               f"`{core.EDITED_FROM}`). The same plan sent again would not find it: {use}")
        return out

    def old_ids(self, e) -> str:
        """The value of EDITED_FROM of an entry that gets a new tx_id."""
        now = self.before.tx_id(e)
        return " ".join([*(x for x in core.old_ids(e) if x != now), now][-OLD_IDS:])

    def edit_entry(self, e, row: PlanEdit, *, again: bool = False, settled: str = "") -> _Done:
        """An edit of an entry: only what is not as wanted already changes. again: the row was applied before, so there
        may be nothing to change. settled: what became of the cash of a withdrawal, kept as metadata."""
        why = self.ledger.locked(e.date)
        if why:
            raise OpError(f"the entry is dated {e.date}: {why}, and a closed period does not change")
        number, currency = _simple(e)
        parts = self.parts(e, row, number)
        payee = core.clean_text(row.payee, "payee")
        note = core.clean_text(row.note, "note")
        wanted = EditIn.model_validate({"payee": payee if payee and payee != (e.payee or "") else None,
                                        "narration": note if note and note != (e.narration or "") else None})
        clauses, shown = [], ""
        primary = core.own_sides(e.postings)[0] if len(core.own_sides(e.postings)) == 1 else None
        others = [p for i, p in enumerate(e.postings) if i != primary]
        own = core.main_posting(e)
        if parts:
            now: dict[str, Decimal] = defaultdict(Decimal)
            for p in others:
                now[p.account] += p.units.number
            sign = -1 if number > 0 else 1
            after = {a: n * sign for a, n in parts.items()}
            if primary is None or dict(now) != after or len(others) != len(after) or core.waiting(e):
                if len(after) == 1 and len(others) == 1:
                    wanted.account = next(iter(after))
                else:
                    wanted.splits = [SplitLeg(account=a, amount=core.amount_text(n), currency=currency)
                                     for a, n in after.items()]
                clauses.append(self.goes(parts, number, currency))
                shown = "  -> " + "; ".join(f"{a} {core.amount_text(n)}" if len(after) > 1 else a
                                            for a, n in after.items())
        if wanted.payee is not None:
            clauses.append(f'gets the name "{payee}"')
            shown += f'  (payee "{payee}")'
        if wanted.narration is not None:
            clauses.append(f'gets the note "{note}"')
            shown += f'  (narration "{note}")'
        marks: dict[str, str] = {}
        if settled and (e.meta or {}).get(core.CASH_SETTLED) != settled:
            marks[core.CASH_SETTLED] = settled
            if not clauses:
                clauses.append("is marked as a cash withdrawal")
                shown = f"  (cash withdrawal: {settled})"
        who = self.words.entry(e)
        if not clauses:
            return _Done(f"{who}: it is like this already.", change=False)
        if again:
            raise OpError(f"an earlier plan edited the entry of {e.date} that had the tx_id {row.tx_id.strip()}, and "
                          "the entry is not as this row says any more. Run tx.find again and use the new id")
        if row.tx_id.strip():
            marks[core.EDITED_FROM] = self.marks[id(e)] = self.old_ids(e)
        done = _edit_entry(self.ledger, e, wanted, decide=True, least=1, marks=marks)
        after = self.after[id(e)] = _booked(done.new, currency)
        side = [after.postings[i] for i in core.own_sides(after.postings)]
        if [(p.account, p.units.number) for p in side] != [(own.account, number)]:
            raise OpError(f"after this change nothing would say which side of the entry of {e.date} paid, "
                          f"{own.account} or the new account, and the same plan sent again would not know it. Use "
                          "tx.edit for this one, or choose a category")
        self.blocks[done.block.path].append((done.block, done.body))
        look = _far([e.date], core.today())
        if wanted.account is not None or wanted.splits is not None:
            legs = _edited_legs(wanted, e, done.old)
            look = [*_alike(self.before, e.date, legs, e),
                    *_wrong_way(self.before, e.date, done.new.payee or "", done.new.narration or "", legs, e), *look]
        amount = f"{core.amount_text(number)} {currency}"
        name = e.payee or e.narration or "(no payee)"
        return _Done(f"{who}: {_and(clauses)}.", [f"{e.date}  {name}  {amount}{shown}"], look)

    def parts(self, e, row: PlanEdit, number: Decimal) -> dict[str, Decimal]:
        """Category -> its size (positive) for an edit: the splits, equal categories merged, or the one category."""
        if row.category.strip() and row.splits:
            raise OpError("give category or splits, not both")
        if row.splits:
            out = _merged(row.splits, abs(number), core._units(core.main_posting(e))[1])
        elif row.category.strip():
            others = len(e.postings) - 1
            if others > 1:
                raise OpError(f"the entry of {e.date} is split in {others} parts: give its parts (splits), also for "
                              "one category")
            out = {row.category.strip(): abs(number)}
        else:
            return {}
        here = {p.account for i, p in enumerate(e.postings) if i not in core.own_sides(e.postings)}
        for account in out:
            if account not in here or UNCATEGORIZED.match(account):
                _decision_target(self.ledger, account, e)
        return out

    def goes(self, parts: dict[str, Decimal], number: Decimal, currency: str) -> str:
        """"goes to Groceries", or "is split: $65.00 to Groceries and $35.00 to Household"."""
        refund = "is a refund, and " if number > 0 and all(a.startswith("Expenses:") for a in parts) else ""
        if len(parts) == 1:
            account = next(iter(parts))
            if _is_cash(account):
                return f"goes into your wallet ({self.words.account(account)})"
            return f"{refund}goes to {self.words.account(account)}"
        return f"{refund}is split: " + _and([f"{self.words.money(n, currency)} to {self.words.account(a)}"
                                             for a, n in parts.items()])

    # Cash

    def wallet(self, account: str, day: dt.date, currency: str) -> tuple[str, str, list[str]]:
        """(the cash account, its currency, the preview lines of its opening): the account, opened when it is not
        there."""
        account = account.strip()
        if not _is_cash(account):
            raise OpError(f"{account!r} is not a cash account: cash is {CASH}, or an account below it (for example "
                          f"{CASH}:Travel)")
        currency = currency.strip() or _account_currency(self.before, account)
        if not currency:
            raise OpError("give the currency (the book has no operating_currency)")
        if not CURRENCY.fullmatch(currency):
            raise OpError(f"{currency!r} is not a currency")
        return account, currency, self.open_missing(account, day, currency)

    def spend(self, row: PlanCash, currency: str = "", own_key: bool = True) -> _Done:
        """A cash payment. own_key: a key is needed."""
        day = core.date_of(row.date) if row.date.strip() else core.today()
        key = row.key.strip()
        if (key or own_key) and not KEY.fullmatch(key):
            raise OpError("the key must be 1 to 100 letters, digits, '.', '_', ':' or '-'")
        amount = _positive(row.amount, "amount")
        payee = core.clean_text(row.payee, "payee", required=True)
        note = core.clean_text(row.note, "note")
        money = currency.strip() or _account_currency(self.before, row.cash_account.strip())
        if bool(row.category.strip()) == bool(row.splits):
            raise OpError("say what the cash was for: give category or splits, one of the two")
        parts = _merged(row.splits, amount, money) if row.splits else {row.category.strip(): amount}
        _cents(amount, money, "amount")
        said = f"{self.words.money(amount, money)} in cash to {payee} on {self.words.day(day)}"
        if key:
            if key in self.keys:
                raise OpError(f"two rows of the plan have the key {key!r}. Give each entry a key of its own")
            self.keys.add(key)
            found = [e for e in self.before.transactions() if str((e.meta or {}).get(CASH_KEY) or "") == key]
            if found:  # The same request again, in each part of it. With no date: also after midnight.
                # As the plan leaves it: a row that asks for something else than an edit of the same plan is refused.
                e, legs = self.after.get(id(found[0]), found[0]), [(a, n, money) for a, n in parts.items()]
                legs.append((row.cash_account.strip(), amount.copy_negate(), money))
                if len(found) > 1:
                    raise OpError(f"{len(found)} entries of the book have the key {key!r}. Give this one a key of its "
                                  "own")
                if (row.date.strip() and e.date != day or (e.payee or "", e.narration or "") != (payee, note)
                        or sorted(_legs(e.postings)) != sorted(legs)):
                    edited = ", after the edit in this plan" if id(found[0]) in self.after else ""
                    raise OpError(f"the key {key!r} belongs to another cash entry ({core.one_line(e)}{edited}). Give "
                                  "this one a key of its own")
                return _Done(f"{self.words.entry(e)}: it is in the books already.", change=False)
        _open_day(self.ledger, day)
        for account in parts:
            if not account.startswith("Expenses:"):
                raise OpError(f"{account!r} is not a category of spending (an Expenses account). For cash that came "
                              "in, or that went to a bank account, use tx.add")
            _category(self.ledger, account, day)
        wallet, money, opened = self.wallet(row.cash_account, day, money)
        legs = [*((a, n, money) for a, n in parts.items()), (wallet, amount.copy_negate(), money)]
        self.add(day, payee, note, legs, {CASH_KEY: key} if key else {})
        self.new_keys |= {key} if key else set()
        where = "for " + (self.words.account(next(iter(parts))) if len(parts) == 1 else
                          _and([f"{self.words.account(a)} ({self.words.money(n, money)})" for a, n in parts.items()]))
        paid = (day, payee.casefold(), money, amount)
        twice = [f"another row of this plan pays {payee} the same amount on {day}, {core.amount_text(amount)} {money}: "
                 "is it the same payment? Both are added"] if paid in self.paid else []
        self.paid.add(paid)
        look = [*_alike(self.before, day, legs), *twice,
                *_counts_twice(self.before, day, money, self.after, self.words),
                *_far([day], core.today())]
        return _Done(f"Add {said}, {where}." + _opened_words(self.words, opened, wallet),
                     [*opened, _entry_line(day, payee, note, legs)], look)

    def add(self, day: dt.date, payee: str, note: str, legs: list[Leg], meta: dict[str, str]) -> None:
        path, text = _new_entry(self.ledger, day, "*", payee, note, legs, meta)
        self.entries.append((path, day, text))

    # Rules

    def rule(self, row: PlanRule) -> _Done:
        wanted = core.tx_id_of(row.tx_id) if row.tx_id.strip() and not (row.payee + row.import_id).strip() else ""
        target = _rule_target(self.ledger, row.category)
        accounts = _rule_accounts(self.ledger, row.accounts)
        note = core.clean_text(row.note, "note")
        if self.rules is None:
            self.rules = _RuleBook(self.before)
        e, again, payee = None, False, self.rules.made_from(wanted, target, accounts) if wanted else ""
        stale = OpError(f"an earlier plan edited the entry that had the tx_id {wanted}, and there is no such rule from "
                        "it. A new rule needs the tx_id that the entry has now. Run tx.find again and use the new id")
        if wanted and not payee:
            e, again = self.entry(wanted)
            if again and not core.import_id_of(e):  # The entry does not say what its payee was: git does.
                before = _entry_before(self.before, wanted)
                if before is None or not exact_key(core.bank_text(before)):
                    raise stale
                payee = core.clean_text(core.bank_text(before), "text of the bank", required=True)
        if not payee:
            payee, _ = _rule_payee(self.before, row.payee, self.before.tx_id(e) if e is not None else row.tx_id,
                                   row.import_id, self.after)
        _no_placeholder(payee)
        where = f"only on {_and([self.words.account(a) for a in accounts])}" if accounts else "on any card or account"
        said = f'Always sort "{payee}" into {self.words.account(target)}, {where}'
        if self.rules.has(payee, target, accounts):
            if e is not None:
                self.sent[wanted] = e
                if not again:
                    self.named[id(e)] = e
            return _Done(f"{said}: this rule is there already.", change=False)
        if again:
            raise stale
        reach = _reach(self.before, payee, target, accounts)
        rule_id = self.rules.add(payee, target, accounts, note or "added with bookbot plan.apply", wanted)
        n = len(reach.matched)
        line = (f'New rule {rule_id}: payee exactly "{payee}" -> {target}, {_on_accounts(accounts)} (first in '
                f"{self.rules.rel}). {_count(n, 'entry has', 'entries have')} this payee, {len(reach.conflicts)} in "
                "another category. It changes no entry that is in the books")
        return _Done(f"{said}. It would have matched {_count(n, 'line', 'lines')} of the past, and it changes none of "
                     "them.", [line], _readers(self.before, self.rules.rel))

    # The files

    def changes(self) -> dict[Path, str]:
        """The new text of each file."""
        out: dict[Path, str] = {p.resolve(): t for p, t in _join(self.blocks).items()}

        def now(path: Path) -> str | None:
            return out[path] if path in out else core.read_exact(path) if path.exists() else None

        for path, text in self.accounts:
            path = path.resolve()
            out[path] = _with_account(now(path) or "", text)
        for path, day, text in self.entries:
            path = path.resolve()
            out[path] = _with_entry(self.ledger, now(path), day, text)
        if self.rules is not None and self.rules.added:
            out[self.rules.path.resolve()] = self.rules.text
        return out

    def validate(self) -> list[str]:
        return self.rules.validate() if self.rules is not None and self.rules.added else []


def _is_cash(account: str) -> bool:
    return account == CASH or account.startswith(CASH + ":") and bool(core.ACCOUNT.fullmatch(account))


def _account_currency(ledger: Ledger, account: str) -> str:
    """The currency of an account: the one that its open entry names, else the operating currency of the book."""
    for e in ledger.entries:
        if isinstance(e, data.Open) and e.account == account and e.currencies and len(e.currencies) == 1:
            return str(e.currencies[0])
    return ledger.currency()


def _positive(text: str, what: str) -> Decimal:
    number = core.number_of(text, what)
    if number <= 0:
        raise OpError(f"the {what} must be more than 0: bookbot sets the sign itself")
    return number


DECIMAL_PREC = 64


def _digits(number: Decimal) -> int:
    """The digits after the point, with no zeros at the end."""
    t = number.as_tuple()
    exp = cast(int, t.exponent)
    if exp >= 0:
        return 0
    digits = t.digits
    i = len(digits) - 1
    while i >= 0 and digits[i] == 0:
        i -= 1
    if i < 0:
        return 0
    return max(0, -exp - (len(digits) - 1 - i))


def _cents(number: Decimal, currency: str, what: str) -> None:
    most = 3 if currency in THREE_DECIMALS else 2
    if _digits(number) > most:
        raise OpError(f"the {what} {core.amount_text(number)} has more than {most} digits after the point")


def _merged(parts: Sequence[PlanPart], total: Decimal, currency: str) -> dict[str, Decimal]:
    """Category -> amount of the parts of a split: each one positive and in whole cents, equal categories added
    together, and the sum the total to the cent. In each currency: a total with a third digit is not split."""
    if _digits(total) > 2:
        raise OpError(f"the total, {core.amount_text(total)} {currency}, is not in whole cents, so it cannot be split")
    with decimal.localcontext() as ctx:
        ctx.prec = max(ctx.prec, DECIMAL_PREC)
        out: dict[str, Decimal] = {}
        for n, part in enumerate(parts, 1):
            account = part.category.strip()
            amount = _positive(part.amount, f"amount of part {n}")
            if _digits(amount) > 2:
                raise OpError(f"the amount of part {n}, {core.amount_text(amount)}, is smaller than a cent")
            out[account] = out.get(account, Decimal(0)) + amount
        off = total - sum(out.values(), Decimal(0))
        if off:
            raise OpError(f"the parts add up to {core.amount_text(total - off)} {currency}, and the total is "
                          f"{core.amount_text(total)} {currency}: {core.amount_text(off.copy_abs())} "
                          f"{'is left' if off > 0 else 'too much'}")
        return out


def _simple(e) -> tuple[Decimal, str]:
    """(the amount on the bank or card side, the currency) of an entry that a plan can change. OpError, in plain words,
    for an investment, a price, two currencies, or an entry with no one bank or card side."""
    if any(p.cost is not None for p in e.postings):
        raise OpError(f"the entry of {e.date} is an investment (it has a cost), so it cannot be changed here")
    if any(p.price is not None for p in e.postings):
        raise OpError(f"the entry of {e.date} has an exchange rate or a price, so it cannot be changed here")
    if len({core._units(p)[1] for p in e.postings}) > 1:
        raise OpError(f"the entry of {e.date} has more than one currency, so it cannot be changed here")
    side = core.own_sides(e.postings)
    number, currency = core._units(e.postings[side[0]]) if len(side) == 1 else ("", "")
    if not number or not Decimal(number):
        raise OpError(f"the entry of {e.date} does not have one bank or card side with an amount, so it cannot be "
                      "changed here")
    return Decimal(number), currency


def _booked(entry, currency: str):
    """A parsed entry of one currency with the amount that Beancount works out for a posting that has none."""
    numbers = [core._units(p)[0] for p in entry.postings]
    with decimal.localcontext() as ctx:
        ctx.prec = max(ctx.prec, DECIMAL_PREC)
        rest = sum((Decimal(n) for n in numbers if n), Decimal(0)).copy_negate()
    return entry._replace(postings=[p._replace(units=Amount(Decimal(n) if n else rest, currency))
                                    for p, n in zip(entry.postings, numbers, strict=True)])


def _entry_line(day: dt.date, payee: str, note: str, legs: list[Leg]) -> str:
    return f"{day}  {payee}" + (f" / {note}" if note else "") + "  " + "; ".join(
        f"{a} {core.amount_text(n)} {c}" for a, n, c in legs)


def _opened_words(words: _Words, opened: list[str], account: str) -> str:
    return f" This makes the new account {words.account(account)}." if opened else ""


def _counts_twice(ledger: Ledger, day: dt.date, currency: str, after: Mapping[int, Any], words: _Words) -> list[str]:
    """A warning when a cash withdrawal of the last CASH_DAYS days, or a part of it, was booked as spending: the cash
    entry then counts the same money again. A line is a withdrawal when a person said so (core.CASH_SETTLED), else by
    its words. after: id(entry) -> the entry as an edit of the same plan leaves it."""
    for e in sorted(ledger.transactions(), key=lambda e: e.date, reverse=True):
        side, now = core.own_sides(e.postings), after.get(id(e), e)
        if not 0 <= (day - e.date).days <= CASH_DAYS or len(side) != 1 or core.waiting(now):
            continue
        bank = e.postings[side[0]]
        number, cur = core._units(bank)
        spent = [(a, n) for a, n, c in _legs(now.postings) if a.startswith("Expenses:") and c == cur]
        booked = sum((n for _, n in spent), Decimal(0))  # The rest went into the wallet, or to another account.
        if (core.is_transfer_target(bank.account) or cur != currency or not number or Decimal(number) >= 0
                or booked <= 0):
            continue
        if withdrawal(e) or any(a.startswith("Expenses:Cash:") for a, _ in spent):
            part = f"{words.money(booked, cur)} of " if booked < abs(Decimal(number)) else ""
            return [f"{part}the cash withdrawal of {words.day(e.date)} ({words.money(Decimal(number), cur)}) is booked "
                    f"as spending already ({_and(sorted({words.account(a) for a, n in spent if n > 0}))}), so the same "
                    "money would count twice. If that cash went into your wallet, say so for the withdrawal first"]
    return []


# plan.apply

PLAN_MAX = {"cli": 200, "api": 200}  # The rows of one plan on each surface.
PLAN_MAX_ELSE = DECIDE_MAX  # On MCP, and where the surface is not known: a person reads each row before the word.
ROWS = (("categories", "category"), ("edits", "edit"), ("cash", "cash entry"), ("rules", "rule"))


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    categories: list[PlanCategory] = Field(default_factory=list, description="new categories. The other rows can use "
                                                                             "them")
    edits: list[PlanEdit] = Field(default_factory=list, description="a new category, splits, name or note for an entry")
    cash: list[PlanCash] = Field(default_factory=list, description="cash payments from the wallet")
    rules: list[PlanRule] = Field(default_factory=list, description="rules that sort the next lines of a payee")
    dry_run: bool = Field(True, description=f"{DRY_HELP}. A real run always commits: changes.undo can take it back")
    root: str | None = Field(None, description=ROOT_HELP)


class PlanRow(BaseModel):
    row: str  # "edit 3": the kind and the place in its list, from 1.
    status: Literal["change", "done", "refused"]  # done: the books are like that already.
    text: str  # What it does in plain words, or why it is refused.


class PlanOut(WriteOut):
    sentences: list[str] = Field(default_factory=list)  # What a real run does, in plain English.
    rows: list[PlanRow] = Field(default_factory=list)
    refused: list[PlanRow] = Field(default_factory=list)  # The rows that stop the plan, and why.


def _plan_limit() -> int:
    return PLAN_MAX.get(current_surface(), PLAN_MAX_ELSE)


def _apply_rows(draft: _Draft, inp: PlanIn) -> tuple[list[PlanRow], list[tuple[str, _Done]]]:
    """Each row on the draft: its status, and (kind, result) of the ones that are not refused."""
    rows: list[PlanRow] = []
    done: list[tuple[str, _Done]] = []
    steps: dict[str, Callable[[Any], _Done]] = {"categories": draft.category, "edits": draft.edit,
                                                "cash": draft.spend, "rules": draft.rule}
    for name, kind in ROWS:
        for n, item in enumerate(getattr(inp, name), 1):
            try:
                out = steps[name](item)
            except OpError as e:
                rows.append(PlanRow(row=f"{kind} {n}", status="refused", text=str(e)))
                continue
            rows.append(PlanRow(row=f"{kind} {n}", status="change" if out.change else "done",
                                text=draft.words.text(out.sentence)))
            done.append((name, out))
    return rows, done


def _plan_words(done: list[tuple[str, _Done]]) -> tuple[str, str]:
    """("change 2 entries and add 1 rule", "changed 2 entries and added 1 rule")."""
    n = {name: sum(1 for kind, d in done if kind == name and d.change) for name, _ in ROWS}
    out = []
    for past in (False, True):
        parts = [f"{was if past else verb} {_count(n[name], one, many)}" for name, verb, was, one, many in (
            ("categories", "open", "opened", "new category", "new categories"),
            ("edits", "change", "changed", "entry", "entries"),
            ("cash", "add", "added", "cash entry", "cash entries"),
            ("rules", "add", "added", "rule", "rules")) if n[name]]
        out.append(_and(parts))
    return out[0], out[1]


def _unsaved(ledger: Ledger, rels: set[str]) -> list[str]:
    """A warning when nothing is left to do and the files have changes that no commit holds: a write before this one was
    stopped before its commit."""
    if core.git_top_problem(ledger.root):
        return []
    dirty = sorted(gitfiles.changed(ledger.root) & rels)
    return [f"{', '.join(dirty)} has changes that are not in a commit yet, so changes.undo cannot take them back: "
            "commit them"] if dirty else []


def _whole_plan(draft: _Draft, name: str, done: list[tuple[str, _Done]], words: tuple[str, str], kept: list[str], *,
                commit: bool, nothing: str) -> Plan:
    """The Plan of a draft whose rows are all good. kept: the preview lines of keep_ids."""
    ledger = draft.before
    changes = draft.changes()
    changed = [d for _, d in done if d.change]
    files = _file_list([core.rel_path(ledger.root, p) for p in changes]) if changes else ""
    warnings = list(dict.fromkeys(draft.words.text(w) for d in changed for w in d.warnings))
    if not changes and commit:
        warnings += _unsaved(ledger, {ledger.rel(p) for p in ledger.options.get("include", [])})
    lines = [*(line for d in changed for line in d.previews), *kept]
    old = sum(1 for _, d in done if not d.change)
    sentences, nothing = [draft.words.text(d.sentence) for d in changed], draft.words.text(nothing)
    if old and changed:
        sentences.append(f"{_count(old, 'row is', 'rows are')} done already.")
    previews = [*(x for d in changed for x in (*d.previews, *_notes(d.warnings))), *kept]
    return Plan(changes=changes, head=f"{words[0]} in {files}", done=f"{words[1]} in {files}" if changes else nothing,
                previews=previews, warnings=warnings, message=f"bookbot {name}: {words[1]}\n\n" + "\n".join(lines),
                validate=draft.validate, extra={"sentences": sentences or [f"{nothing[:1].upper()}{nothing[1:]}."]})


def _refuse_lost(rows: list[PlanRow], inp: PlanIn, lost: dict[str, str]) -> list[PlanRow]:
    """The rows, with each one refused whose tx_id would be lost (_Draft.lost_ids). A new rule does not need it: the
    comment above the rule keeps the tx_id."""
    why = {f"{kind} {n}": lost.get(getattr(item, "tx_id", "").strip().lower(), "") for name, kind in ROWS
           for n, item in enumerate(getattr(inp, name), 1)}
    return [PlanRow(row=r.row, status="refused", text=why[r.row])
            if why[r.row] and not (r.row.startswith("rule ") and r.status == "change") else r for r in rows]


def _apply_plan(ledger: Ledger, inp: PlanIn) -> Plan:
    draft = _Draft(ledger)
    rows, done = _apply_rows(draft, inp)
    kept: list[str] = []
    if all(r.status != "refused" for r in rows):
        kept = draft.keep_ids()
        rows = _refuse_lost(rows, inp, draft.lost_ids())
    refused = [r for r in rows if r.status == "refused"]
    extra = {"rows": [r.model_dump() for r in rows], "refused": [r.model_dump() for r in refused]}
    if refused:
        head = f"{len(refused)} of {_count(len(rows), 'row', 'rows')} cannot be done"
        return Plan(changes={}, head="", done="", previews=[], message="", extra=extra,
                    refused=[f"{head}. {refused[0].row.capitalize()}: {refused[0].text}",
                             *(f"{r.row.capitalize()}: {r.text}" for r in refused[1:])])
    plan = _whole_plan(draft, "plan.apply", done, _plan_words(done), kept, commit=True,
                       nothing="each row of the plan is in the books already")
    plan.extra |= extra
    return plan


@op("plan.apply", PlanIn, PlanOut, writes=True, confirm="APPLY", surfaces=("cli", "mcp", "api"))
def plan_apply(inp: PlanIn) -> dict:
    """Apply many changes in one write and one commit: new categories, edits of entries, cash payments and rules.

    All or nothing: when one row is refused, or a check or the commit fails, every file stays as it was, and `refused`
    names each such row and why. A row that is in the books already is reported as done, so the same plan can be sent
    again. An edit names its entry by import_id (or tx_id), says in `was` the date and the amount that you saw, and
    gives a category, splits, a name or a note; splits are positive and add up to the total. A plan has at most 15 rows
    on MCP, and 200 on the command line and the api. A real run always commits."""
    count, most = sum(len(getattr(inp, name)) for name, _ in ROWS), _plan_limit()
    if not count:
        raise OpError("the plan is empty: give categories, edits, cash or rules")
    if count > most:
        raise OpError(f"the plan has {count} rows, and the most here is {most}. Send it in parts. Nothing was written")
    return core.run_plan(inp, "plan.apply", lambda ledger: _apply_plan(ledger, inp), commit=True)


# cash.add


class CashIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    amount: str = Field("", description="cash that you spent, a positive amount (with payee, and category or splits)")
    payee: str = Field("", description="who was paid")
    category: str = Field("", description="what it was for: an Expenses account")
    splits: list[PlanPart] = Field(default_factory=list, max_length=SPLIT_MAX, description="or its parts, that add up "
                                   "to the amount")
    date: str = Field("", description="the day of the payment or of the count, YYYY-MM-DD (default: today)")
    note: str = Field("", description="what it was")
    key: str = Field("", description=KEY_HELP)
    import_id: str = Field("", description="a cash withdrawal that the bank imported: say with `settle` what became of "
                                           "that cash")
    was: Was | None = Field(None, description=WAS_HELP)
    settle: Literal["wallet", "spent", "untracked"] | None = Field(
        None, description="wallet: the cash is in the wallet. spent: all of it went to `category`. untracked: nobody "
                          "remembers")
    counted: str = Field("", description="the cash that is in the wallet now, counted: one entry books the difference "
                                         "to the books")
    cash_account: str = Field(CASH, description="the cash account")
    currency: str = Field("", description="the currency (default: the one of the cash account, else of the book)")
    untracked: str = Field(UNTRACKED, description="the category of cash that nobody remembers")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class CashOut(WriteOut):
    sentences: list[str] = Field(default_factory=list)  # What a real run does, in plain English.


def _not_with(inp: CashIn, form: str, names: Iterable[str]) -> None:
    given = [n for n in names if getattr(inp, n)]
    if given:
        raise OpError(f"{', '.join(given)} {'does' if len(given) == 1 else 'do'} not go with {form}")


def _spending(account: str, what: str) -> str:
    account = account.strip()
    if not core.ACCOUNT.fullmatch(account) or not account.startswith("Expenses:") or UNCATEGORIZED.match(account):
        raise OpError(f"the {what} must be an Expenses account (not an Uncategorized one), not {account!r}")
    return account


def _settle(draft: _Draft, inp: CashIn) -> _Done:
    """What became of the cash of a withdrawal at the bank (_Draft.settle)."""
    _not_with(inp, "a withdrawal (import_id)", ("amount", "splits", "date", "key", "counted"))
    if inp.settle is None:
        raise OpError("say with settle what became of the cash: wallet, spent or untracked")
    if (inp.settle == "spent") != bool(inp.category.strip()):
        raise OpError("give the category of the spending with settle spent, and only then")
    e = core.locate(draft.ledger, import_id=inp.import_id, was=inp.was, what="withdrawal")
    target = {"wallet": inp.cash_account, "spent": inp.category, "untracked": inp.untracked}[inp.settle]
    return draft.settle(e, inp.settle, target, PlanEdit.model_validate({"payee": inp.payee, "note": inp.note}))


def _set_wallet(draft: _Draft, inp: CashIn) -> _Done:
    """The wallet as it was counted: one new entry for the difference. No older entry changes."""
    _not_with(inp, "counted", ("amount", "category", "splits", "payee", "settle", "was", "key"))
    counted = core.number_of(inp.counted, "counted amount")
    if counted < 0:
        raise OpError("the counted amount cannot be less than 0")
    day = core.date_of(inp.date) if inp.date.strip() else core.today()
    _open_day(draft.ledger, day)
    account, currency, opened = draft.wallet(inp.cash_account, day, inp.currency)
    _cents(counted, currency, "counted amount")
    with decimal.localcontext() as ctx:
        ctx.prec = max(ctx.prec, DECIMAL_PREC)
        booked = sum((p.units.number for e in draft.before.transactions() if e.date <= day for p in e.postings
                      if p.account == account and core._units(p)[1] == currency and core._units(p)[0]), Decimal(0))
        words, off = draft.words, counted - booked
        neg_off = off.copy_negate()
    if not off:
        draft.accounts.clear()  # No entry needs the account.
        return _Done(f"The books say {words.money(counted, currency)} in cash too: nothing changes.", change=False)
    target = _spending(inp.untracked, "untracked category")
    opened += draft.open_missing(target, day, currency)
    note = core.clean_text(inp.note, "note") or f"The wallet has {core.amount_text(counted)} {currency}"
    legs = [(target, neg_off, currency), (account, off, currency)]
    draft.add(day, "Cash count", note, legs, {})
    have = f"{'-' if booked < 0 else ''}{words.money(booked, currency)}"
    said = (f"The books say {have} in cash, and you counted {words.money(counted, currency)}. ")
    said += (f"The {words.money(off, currency)} that is missing goes to {words.account(target)}." if off < 0 else
             f"The {words.money(off, currency)} that is more comes off {words.account(target)}.")
    return _Done(said, [*opened, _entry_line(day, "Cash count", note, legs)], _far([day], core.today()))


def _cash_plan(ledger: Ledger, inp: CashIn) -> Plan:
    forms = [x for x in (inp.amount.strip(), inp.import_id.strip(), inp.counted.strip()) if x]
    if not forms:
        raise OpError("give amount (cash that you spent), import_id (a withdrawal at the bank) or counted (the cash in "
                      "the wallet)")
    draft = _Draft(ledger)
    if inp.import_id.strip():
        done, words = _settle(draft, inp), ("settle 1 cash withdrawal", "settled 1 cash withdrawal")
    elif inp.counted.strip():
        done, words = _set_wallet(draft, inp), ("set the wallet to the counted amount",
                                                "set the wallet to the counted amount")
    else:
        _not_with(inp, "amount", ("settle", "was"))
        row = PlanCash(key=inp.key, amount=inp.amount, payee=inp.payee, category=inp.category, splits=inp.splits,
                       date=inp.date, note=inp.note, cash_account=inp.cash_account)
        done, words = draft.spend(row, inp.currency, own_key=False), ("add 1 cash entry", "added 1 cash entry")
    return _whole_plan(draft, "cash.add", [("cash", done)], words, draft.keep_ids(), commit=inp.commit,
                       nothing=done.sentence.rstrip("."))


@op("cash.add", CashIn, CashOut, writes=True, confirm="CASH", surfaces=("cli", "mcp", "api"))
def cash_add(inp: CashIn) -> dict:
    """Book cash: a payment from the wallet, what became of a cash withdrawal, or the counted wallet.

    One of three: `amount` (cash that was spent, with payee and category or splits); `import_id` of a withdrawal with
    `settle` (wallet, spent, untracked); or `counted` (the cash in the wallet: the difference becomes one entry of the
    untracked category). It opens a cash account or an untracked category that is missing in the same write. It warns
    about an entry that looks alike, and about a withdrawal that was booked as spending already (the money would count
    twice)."""
    return core.run_plan(inp, "cash.add", lambda ledger: _cash_plan(ledger, inp))
