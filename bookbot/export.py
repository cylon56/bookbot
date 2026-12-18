"""A summary of a period for a CPA or a tax return, and a folder of files to hand over.

  bookbot export.summary [--book ID] [--year 2025 | --since 2025-01-01 --until 2025-06-30] [--tags medical charity]
      Read only (an MCP tool, a button of the Bookbot page): the income statement, spending by category and month,
      the balance sheet at the end of the period, the tagged lines, and whether the period is locked.
  bookbot export --out DIR [--book ID] [--year 2025 | --since DATE --until DATE] [--tag medical ...] [--json]
      The command line only: writes income-statement.csv, monthly-spending.csv, balance-sheet.csv, tagged-items.csv,
      summary.html (print it to PDF) and manifest.json (the period, its status, the commit, the lock and price
      digests, and the sha256 of each file) into DIR, and excluded-lines.csv and waiting-lines.csv when they have a
      line. It refuses (exit 1) when the lock check failed or the book has load errors, unless --allow-unverified
      (then summary.html and manifest.json say NOT VERIFIED; the CSV files stay plain data, with no banner row). An
      unlocked period is a DRAFT in summary.html and manifest.json. It is not an MCP tool: an agent can read the
      summary, but it can never make bookbot write a file where it chooses.

The numbers follow the starter dashboards (docs/dashboards.md):
- An income or expense line is converted to the operating currency at the price of its own date (as BQL
  `convert(position, ccy, date)`). Natural sign: money earned and money spent are both positive. A line with no
  price is left out and counted (unpriced_postings_count, unpriced_currencies).
- Spending by category: the second part of the account (`Expenses:Food:Groceries` is "Food"). Taxes
  (`Expenses:Taxes` and below) are not spending: they are a row of their own (taxes_total), so a CPA sees both.
- The balance sheet is at the last day of the period: each Assets and Liabilities account, valued at the last price
  on or before that day. What you owe is positive. A holding with no price is never dropped: it is listed in
  unpriced_holdings, and it is not in the totals.
- Every amount of money has two places, rounded half to even: plain digits with a point and no thousands separator
  ("1234.50"), so a spreadsheet reads it as a number. When the rounded lines of a total do not add up to it, a
  "Rounding / FX translation" line takes the cent, so the CSV files, the page and the summary agree to the penny.
- A holding with no market price but a cost in the operating currency is valued at cost ("at cost (no market
  price)", with a cost_basis column); one with neither is "n/p", never 0.00. A net worth rollforward (opening net
  worth + net income + revaluation, FX and other = closing net worth) ties the balance sheet to the income statement.
- A period that is locked but has lines that wait is a draft ("Locked (draft: N waiting)"), never verified. When a
  snapshot seals the prices (its "prices" key), a changed price of a sealed year fails the check.

The files are written with each text cell of a CSV made safe for a spreadsheet: a cell that starts with = + - @, a
tab or a carriage return gets a leading ' (so a payee such as `=HYPERLINK(...)` from a bank file stays text). The
HTML has no script, loads nothing from the network, and escapes every value.
"""

from __future__ import annotations

import argparse
import calendar
import csv
import datetime as dt
import html
import io
import json
import os
import re
import sys
import tempfile
import unicodedata
from collections.abc import Sequence, Set
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from beancount.core import convert, data, inventory, prices
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from bookbot import checks, platform
from bookbot.dashboards import custom
from bookbot.edit import core
from bookbot.edit.core import BOOK_HELP, ROOT_HELP, Ledger
from bookbot.ops import OpError, op

FILES = ("income-statement.csv", "monthly-spending.csv", "balance-sheet.csv", "tagged-items.csv", "summary.html",
         "manifest.json")
OPTIONAL_FILES = ("excluded-lines.csv", "waiting-lines.csv")  # Written when they have a line.
CENT = Decimal("0.01")
ROUNDING = "Rounding / FX translation"  # The line that makes rounded lines add up to the rounded total.
AT_COST = "at cost (no market price)"
NOT_PRICED = "n/p"  # No market price and no cost in the operating currency: never shown as 0.00.
TAXES = "Expenses:Taxes"
MAX_TAGS = 20
UNSAFE_START = ("=", "+", "-", "@", "\t", "\r")  # A spreadsheet reads a cell that starts so as a formula.
# The same signs in their full-width forms: a spreadsheet may read them after spaces or invisible characters too.
FORMULA_SIGNS = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")
CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none';"
PLAIN_NUMBER = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")  # An exact amount of export.summary (amt, number).
FIRST_DAY = dt.date(1900, 1, 1)  # The first day that since and until take, as `year` does.
MAX_MONTHS = 120  # The longest period of export.summary (10 years): a read tool never answers with a huge table.
LOCKED = "Locked (verified)"
OPEN = "Open (draft — not locked)"
PARTLY = "Partly locked (draft — some months are open)"
CLOSED = "Closed (not fingerprinted — run bookbot periods.lock to seal)"
PARTLY_VERIFIED = "Partly verified (some months are only period-close markers)"
FAILED = "Lock check failed (not verified — run bookbot check.all)"
PRICES_UNSEALED = "Locked (prices not sealed — run bookbot snapshot.write --seal-prices)"
BASIS = ("Balances are market value at the last price on or before {as_of} (an unrealized gain shows in net worth, "
         "not in net income). Income and expenses in another currency are converted at the price of their own date.")


# The numbers (pure Python, shared with bookbot.view)


def amt(value: Decimal) -> str:
    """An exact amount as plain digits with at least two places: "1234.50", "352.00", "0.00", "1.23456" (no digit is
    ever rounded away; only trailing zeros past the second place go)."""
    cent = value.quantize(Decimal("0.01"))
    out = cent if cent == value else value.normalize()
    text = format(out, "f")
    return "0.00" if out == 0 else text


def cents(value: Decimal) -> str:
    """A reported amount of money: two places, rounded half to even ("1234.50", "0.00"; never "-0.00")."""
    q = Decimal(value).quantize(CENT, rounding=ROUND_HALF_EVEN)
    return "0.00" if q == 0 else format(q, "f")


def footed(lines: list[tuple[str, Decimal]], exact_total: Decimal, key: str) -> list[dict]:
    """Rows {"account", key: cents} that add up to cents(exact_total) to the penny: when the rounded lines do not, a
    ROUNDING line takes the difference (so a CSV, the page and the summary agree)."""
    rows = [{"account": a, key: cents(v)} for a, v in lines]
    gap = Decimal(cents(exact_total)) - total(Decimal(r[key]) for r in rows)
    if gap:
        rows.append({"account": ROUNDING, key: cents(gap)})
    return rows


def is_taxes(account: str) -> bool:
    return account == TAXES or account.startswith(TAXES + ":")


def root_of(account: str) -> str:
    return account.split(":", 1)[0]


def category(account: str) -> str:
    """The category of an expense on the starter pages: the second part of its name."""
    parts = account.split(":")
    return parts[1] if len(parts) > 1 else parts[0]


def months_between(first: dt.date, last: dt.date) -> list[tuple[int, int]]:
    out, m = [], (first.year, first.month)
    while m <= (last.year, last.month):
        out.append(m)
        m = custom.add_months(m, 1)
    return out


def month_end(month: tuple[int, int]) -> dt.date:
    """The last day of a month. Not "the first of the next month less a day": December 9999 has no next month."""
    year, mon = month
    return dt.date(year, mon, calendar.monthrange(year, mon)[1])


def in_period(rows: list[custom.Row], since: dt.date, until: dt.date) -> list[custom.Row]:
    return [r for r in rows if since <= r.date <= until]


def total(values) -> Decimal:
    return sum(values, Decimal(0))


def holdings(entries: list, as_of: dt.date) -> dict[str, inventory.Inventory]:
    """The Assets and Liabilities accounts with their positions at the end of a day."""
    held: dict[str, inventory.Inventory] = {}
    for e in entries:
        if not isinstance(e, data.Transaction) or e.date > as_of:
            continue
        for p in e.postings:
            if root_of(p.account) in ("Assets", "Liabilities") and isinstance(getattr(p.units, "number", None),
                                                                                Decimal):
                held.setdefault(p.account, inventory.Inventory()).add_position(p)
    return held


def value_of(inv: inventory.Inventory, currency: str, price_map, as_of: dt.date) -> dict:
    """The value of the positions of one account in the currency: at the last market price on or before the day; a
    lot with no price but a cost in the currency at that cost (AT_COST); any other position is not priced (listed,
    never counted as 0). Exact numbers: value, cost basis (None: no lot has a cost in the currency), unpriced units by
    commodity, the kinds of value ("market", "cash", "cost", "np"), and whether a price converted something."""
    value, converted = Decimal(0), False
    basis: Decimal | None = None
    unpriced: dict[str, Decimal] = {}
    kinds: set[str] = set()
    for pos in inv:
        units, cost = pos.units, pos.cost
        has_cost = cost is not None and cost.currency == currency and isinstance(cost.number, Decimal)
        if has_cost:
            basis = (basis or Decimal(0)) + units.number * cost.number
        amount = convert.convert_position(pos, currency, price_map, as_of)
        if amount.currency == currency and isinstance(amount.number, Decimal):
            value += amount.number
            kinds.add("cash" if units.currency == currency else "market")
            converted = converted or units.currency != currency
        elif has_cost:
            value += units.number * cost.number
            kinds.add("cost")
        else:
            unpriced[units.currency] = unpriced.get(units.currency, Decimal(0)) + units.number
            kinds.add("np")
    return {"value": value, "basis": basis, "unpriced": unpriced, "kinds": kinds, "converted": converted}


def _valuation(kinds: set[str]) -> str:
    if kinds == {"np"}:
        return NOT_PRICED
    if "np" in kinds:
        return "partly n/p (the unpriced part is not counted)"
    if "cost" in kinds:
        return AT_COST
    return "market price" if "market" in kinds else ""


def balance_series(entries: list, currency: str, days: list[dt.date], price_map=None) -> dict[dt.date, dict]:
    """balances() on each of the days, in one pass over the entries (bookbot view: the net worth of 12 month ends).
    The same result as calling balances() for each day."""
    price_map = prices.build_price_map(entries) if price_map is None else price_map
    held: dict[str, inventory.Inventory] = {}
    out: dict[dt.date, dict] = {}
    todo = sorted(set(days))
    txns = sorted((e for e in entries if isinstance(e, data.Transaction)), key=lambda e: e.date)
    i = 0
    for day in todo:
        while i < len(txns) and txns[i].date <= day:
            for p in txns[i].postings:
                if root_of(p.account) in ("Assets", "Liabilities") and isinstance(getattr(p.units, "number", None),
                                                                                    Decimal):
                    held.setdefault(p.account, inventory.Inventory()).add_position(p)
            i += 1
        out[day] = sheet_of(held, currency, day, price_map)
    return out


def balances(entries: list, currency: str, as_of: dt.date, price_map=None) -> dict:
    """The Assets and Liabilities accounts on a day (the end of it): each account with its value in the currency at
    the last price on or before the day (natural sign: what you owe is positive), the totals, the net worth, and each
    holding with no such price (never dropped: listed, and left out of the totals).

    A lot with no market price but a cost in the currency counts at its cost (valuation AT_COST, with cost_basis). An
    account that holds only positions with neither shows "n/p", never 0.00. Amounts have two places (cents); a
    ROUNDING line keeps each side adding up to its total."""
    price_map = prices.build_price_map(entries) if price_map is None else price_map
    return sheet_of(holdings(entries, as_of), currency, as_of, price_map)


def sheet_of(held: dict[str, inventory.Inventory], currency: str, as_of: dt.date, price_map) -> dict:
    """The balance sheet (balances) of the positions of each account on a day."""
    lines: dict[str, list[tuple[str, Decimal]]] = {"Assets": [], "Liabilities": []}
    shown: dict[str, list[dict]] = {"Assets": [], "Liabilities": []}
    sums = {"Assets": Decimal(0), "Liabilities": Decimal(0)}
    unpriced: dict[tuple[str, str], Decimal] = {}
    converted = False
    for account in sorted(held):
        inv = held[account]
        if inv.is_empty():
            continue
        v = value_of(inv, currency, price_map, as_of)
        converted = converted or v["converted"]
        for commodity, n in v["unpriced"].items():
            unpriced[(account, commodity)] = unpriced.get((account, commodity), Decimal(0)) + n
        side = root_of(account)
        sign = Decimal(-1) if side == "Liabilities" else Decimal(1)
        row = {"account": account, "balance": NOT_PRICED if v["kinds"] == {"np"} else cents(v["value"] * sign),
               "cost_basis": cents(v["basis"] * sign) if v["basis"] is not None else "",
               "valuation": _valuation(v["kinds"])}
        shown[side].append(row)
        if v["kinds"] != {"np"}:
            lines[side].append((account, v["value"] * sign))
            sums[side] += v["value"] * sign
    for side in shown:  # A rounding line, when the cents of the lines do not add up to the cents of the total.
        extra = [r for r in footed(lines[side], sums[side], "balance") if r["account"] == ROUNDING]
        shown[side] += [{**r, "cost_basis": "", "valuation": ""} for r in extra]
    assets, owed = Decimal(cents(sums["Assets"])), Decimal(cents(sums["Liabilities"]))
    return {"as_of": as_of.isoformat(), "assets": shown["Assets"], "liabilities": shown["Liabilities"],
            "assets_total": cents(assets), "liabilities_total": cents(owed),
            "net_worth": cents(assets - owed), "basis": BASIS.format(as_of=as_of.isoformat()),
            "unpriced_holdings": [{"account": a, "commodity": c, "units": custom.number(n)}
                                  for (a, c), n in sorted(unpriced.items()) if n],
            "price_converted": converted}


def income_statement(rows: list[custom.Row]) -> dict:
    """Income and Expenses accounts of the rows (already in the period), natural sign, exact."""
    sums: dict[str, Decimal] = {}
    for r in rows:
        if root_of(r.account) in ("Income", "Expenses"):
            sums[r.account] = sums.get(r.account, Decimal(0)) + r.value
    t_in = total(v for a, v in sums.items() if root_of(a) == "Income")
    t_out = total(v for a, v in sums.items() if root_of(a) == "Expenses")
    income = footed([(a, v) for a, v in sorted(sums.items()) if root_of(a) == "Income"], t_in, "total")
    expenses = footed([(a, v) for a, v in sorted(sums.items()) if root_of(a) == "Expenses"], t_out, "total")
    t_in, t_out = Decimal(cents(t_in)), Decimal(cents(t_out))  # The totals as shown: net income agrees to the cent.
    return {"income": income, "expenses": expenses, "income_total": cents(t_in),
            "expenses_total": cents(t_out), "net_income": cents(t_in - t_out)}


def monthly_spending(rows: list[custom.Row], months: list[tuple[int, int]]) -> dict:
    """Spending (Expenses, taxes apart) by category and month. Taxes are a row of their own."""
    keys = [custom.month_text(m) for m in months]
    by: dict[str, dict[str, Decimal]] = {}
    taxes = {k: Decimal(0) for k in keys}
    for r in rows:
        if root_of(r.account) != "Expenses":
            continue
        key = custom.month_text(r.month)
        if key not in taxes:
            continue
        if is_taxes(r.account):
            taxes[key] += r.value
            continue
        cat = by.setdefault(category(r.account), {k: Decimal(0) for k in keys})
        cat[key] += r.value
    cats = sorted(by.items(), key=lambda kv: (-total(kv[1].values()), kv[0]))
    # Each cell in cents; the totals add the cells as shown, so every row and column of the table foots.
    cells = {c: {k: Decimal(cents(v[k])) for k in keys} for c, v in cats}
    month_totals = {k: total(cells[c][k] for c in cells) for k in keys}
    tax_cells = {k: Decimal(cents(v)) for k, v in taxes.items()}
    return {"months": keys,
            "categories": [{"category": c, "months": {k: cents(cells[c][k]) for k in keys},
                            "total": cents(total(cells[c].values()))} for c, _ in cats],
            "month_totals": {k: cents(v) for k, v in month_totals.items()},
            "grand_total": cents(total(month_totals.values())),
            "taxes_months": {k: cents(v) for k, v in tax_cells.items()},
            "taxes_total": cents(total(tax_cells.values()))}


# export.summary


def _tags(v):
    if v is None:
        return []
    if not isinstance(v, list):
        raise ValueError("tags is a list of tag names")
    if len(v) > MAX_TAGS:
        raise ValueError(f"at most {MAX_TAGS} tags")
    for t in v:
        if not isinstance(t, str) or not custom.TAG.fullmatch(t):
            raise ValueError(f"a tag is 1 to 40 letters, digits, '_' or '-', with no '#': not {str(t)[:60]!r}")
    return list(dict.fromkeys(v))


class SummaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    year: int | None = Field(None, ge=1900, le=2999, description="a calendar year (default: the year of the newest "
                                                                  "transaction). Not with since or until")
    since: str = Field("", description="the first day, YYYY-MM-DD (default: the first transaction)")
    until: str = Field("", description="the last day, YYYY-MM-DD (default: the newest transaction)")
    tags: list[str] = Field(default_factory=list, description="tag names with no # (for example medical charity): "
                                                              "the lines with one of them. Empty: every tagged line")
    root: str | None = Field(None, description=ROOT_HELP)

    @field_validator("tags", mode="before")
    @classmethod
    def _check_tags(cls, v):
        return _tags(v)


class Line(BaseModel):
    account: str
    total: str


class Balance(BaseModel):
    account: str
    balance: str  # Two places; "n/p" when no position has a market price or a cost in the currency.
    cost_basis: str = ""  # The cost of the lots that have a cost in the currency ("": none has).
    valuation: str = ""  # "market price", "at cost (no market price)", "n/p", ... ("": money in the currency).


class Holding(BaseModel):
    account: str
    commodity: str
    units: str


class Statement(BaseModel):
    income: list[Line]
    expenses: list[Line]
    income_total: str
    expenses_total: str
    net_income: str


class CategoryRow(BaseModel):
    category: str
    months: dict[str, str]
    total: str


class Spending(BaseModel):
    months: list[str]
    categories: list[CategoryRow]
    month_totals: dict[str, str]
    grand_total: str  # Spending: all Expenses except taxes.
    taxes_months: dict[str, str]
    taxes_total: str
    rounding: str = "0.00"  # Total expenses of the income statement less spending and taxes (cents of rounding).


class BalanceSheet(BaseModel):
    as_of: str
    assets: list[Balance]
    liabilities: list[Balance]
    assets_total: str
    liabilities_total: str
    net_worth: str
    unpriced_holdings: list[Holding]
    basis: str = ""  # How the balances are valued, in words.
    price_converted: bool = False  # A balance was converted with a price entry.


class TaggedItem(BaseModel):
    date: str
    payee: str
    narration: str
    account: str
    amount: str  # Natural sign (an expense and money earned are positive).
    currency: str
    tags: list[str]
    file: str
    line: int
    converted_amount: str = ""  # In the operating currency at the price of the date ("": no price).
    price_used: str = ""  # The price that converted it ("1.10 USD per EUR on 2026-03-01"), "" in the currency.


class TagTotal(BaseModel):
    tag: str
    total: str  # The converted amounts of the lines with the tag, in the operating currency.
    currency: str
    lines: int
    unpriced_lines: int = 0  # Lines with no price: not in the total.
    rounding: str = "0.00"  # The total less the sum of the lines as shown (in cents): a Rounding / FX translation.


class Rollforward(BaseModel):
    opening_net_worth: str  # The day before the period.
    net_income: str
    equity: str = "0.00"  # Exact: the Equity postings of the period (opening balances, contributions, draws).
    other: str  # Computed: revaluation, FX, unpriced holdings (closing - opening - net income - equity).
    closing_net_worth: str
    opening_date: str
    closing_date: str


class ListedLine(BaseModel):
    date: str
    payee: str
    narration: str
    account: str
    amount: str
    currency: str
    why: str
    file: str
    line: int


class SummaryOut(BaseModel):
    ok: bool
    book: str
    currency: str
    period_label: str
    since: str
    until: str
    period_locked: bool
    period_status: str
    waiting_count: int
    income_statement: Statement
    monthly_spending: Spending
    balance_sheet: BalanceSheet
    tagged_items: list[TaggedItem]
    available_tags: list[str]
    unpriced_postings_count: int
    unpriced_currencies: list[str]
    summary: str
    warnings: list[str] = Field(default_factory=list)
    entity: str = ""
    generated_at: str = ""  # UTC, when the summary was made.
    bookbot_version: str = ""
    git_head: str = ""  # The commit of the books ("" with no git repo).
    lock_digests: dict[str, str] = Field(default_factory=dict)  # Lock of the period (year or month) -> its digest.
    prices_digest: str = ""  # The digest of the price entries on or before `until` ("" with none).
    prices_sealed: bool = False  # A snapshot seals the prices of the period, and they match it.
    prices_used: bool = False  # A price entry converted an amount of the summary.
    rollforward: Rollforward | None = None
    tag_totals: list[TagTotal] = Field(default_factory=list)
    excluded_lines: list[ListedLine] = Field(default_factory=list)  # Left out of the numbers (no price).
    waiting_lines: list[ListedLine] = Field(default_factory=list)  # Wait for a decision.


def period_of(ledger: Ledger, inp: SummaryIn) -> tuple[dt.date, dt.date, str]:
    """(first day, last day, label) of the period that the input names."""
    if inp.year is not None and (inp.since or inp.until):
        raise OpError("give a year, or since and until, not both")
    txns = ledger.transactions()
    if inp.year is not None or not (inp.since or inp.until):
        year = inp.year if inp.year is not None else (max(e.date for e in txns).year if txns else core.today().year)
        return dt.date(year, 1, 1), dt.date(year, 12, 31), str(year)
    for what, text in (("since", inp.since), ("until", inp.until)):
        if text and core.date_of(text, what) < FIRST_DAY:
            raise OpError(f"{what} ({text.strip()}) is before {FIRST_DAY}: give a later day")
    until = core.date_of(inp.until, "until") if inp.until else (max(e.date for e in txns) if txns else core.today())
    since = core.date_of(inp.since, "since") if inp.since else (min(e.date for e in txns) if txns else until)
    if since > until:
        raise OpError(f"since ({since}) is after until ({until})")
    months = len(months_between(since, until))
    if months > MAX_MONTHS:
        raise OpError(f"the period from {since} to {until} has {months} months; the most is {MAX_MONTHS} (10 years). "
                      "Give a shorter period, or one year at a time")
    return since, until, f"{since.isoformat()} to {until.isoformat()}"


def lock_status(ledger: Ledger, since: dt.date, until: dt.date) -> tuple[bool, str, list[str]]:
    """(every month of the period is sealed by a lock that holds, its status in words, warnings).

    The digests of the locks are checked here (checks.lock_results, the check of check.all), not taken from the load
    errors: a book whose main file does not load the lock plugins still has its locks checked. A month is:
      verified  its year has a year lock, or the month has a month lock, and that lock holds;
      marker    it counts as closed (a period-close entry, or a year up to the last year lock) with no lock of its own:
                no fingerprint seals its entries;
      open      neither.
    A lock of the period that does not hold, or a load error while a month counts as closed: FAILED, not locked."""
    states = checks.lock_results(ledger.entries, ledger.options)
    years = {p for k, p, ok in states if k == "year"}
    good_years = {p for k, p, ok in states if k == "year" and ok}
    good_months = {p for k, p, ok in states if k == "month" and ok}
    broken = [p for k, p, ok in states if not ok]
    kinds = []
    covering_broken = []
    for y, m in months_between(since, until):
        month = f"{y:04d}-{m:02d}"
        if str(y) in broken or month in broken:
            covering_broken.append(str(y) if str(y) in broken else month)
        if str(y) in good_years or month in good_months:
            kinds.append("verified")
        elif ledger.locked(dt.date(y, m, 1)) or str(y) in years:
            kinds.append("marker")
        else:
            kinds.append("open")
    closed = [k for k in kinds if k != "open"]
    if covering_broken or (ledger.errors and closed):
        n = len(ledger.errors)
        why = ([f"the lock of {', '.join(sorted(set(covering_broken)))} does not hold: an entry of a locked period "
                "changed"] if covering_broken else []) + (
            [f"the book has {custom.plural(n, 'load error', 'load errors')}"] if ledger.errors else [])
        return False, FAILED, [f"lock check failed: {'; '.join(why)}. These numbers are not verified: run bookbot "
                               "check.all"]
    if all(k == "verified" for k in kinds):
        return True, LOCKED, []
    if "open" in kinds:
        return False, (PARTLY if closed else OPEN), [
            "the period is not locked, so its numbers can still change. The owner locks a closed period with "
            "bookbot periods.lock"]
    status = PARTLY_VERIFIED if "verified" in kinds else CLOSED
    return False, status, ["some months of the period are closed with a period-close entry only: no fingerprint "
                           "seals their entries, so a change would not be caught. The owner seals them with bookbot "
                           "periods.lock"]


def converted(number: Decimal, currency: str, ccy: str, day: dt.date, price_map) -> tuple[str, str, Decimal | None]:
    """(the amount in ccy at the price of the day in cents, the price used, the exact amount): ("", "n/p", None) with
    no price, (amount, "", amount) in ccy."""
    if currency == ccy:
        return cents(number), "", number
    found_day, rate = prices.get_price(price_map, (currency, ccy), day)
    if rate is None:
        return "", NOT_PRICED, None
    return cents(number * rate), f"{custom.number(rate)} {ccy} per {currency} on {found_day}", number * rate


def tagged(ledger: Ledger, since: dt.date, until: dt.date, wanted: list[str],
           price_map=None) -> tuple[list[dict], list[str], list[Decimal | None]]:
    """The lines of the tagged transactions of the period (with one of the wanted tags; no wanted tag: any tag), and
    every tag of the period. A line is each Income or Expenses posting (the category side); a transaction with none
    gives each of its postings. Each line has its amount in the operating currency at the price of its date
    (converted_amount, in cents) and the price used. The third list: the exact converted amount of each line (None:
    no price), for the subtotals (tag_totals)."""
    ccy = ledger.currency()
    price_map = prices.build_price_map(ledger.entries) if price_map is None else price_map
    items, seen, exact = [], set(), []
    for e in sorted(ledger.transactions(), key=lambda x: (x.date, x.meta.get("lineno", 0))):
        if not since <= e.date <= until or not e.tags:
            continue
        seen |= set(e.tags)
        if wanted and not set(wanted) & set(e.tags):
            continue
        legs = [p for p in e.postings if root_of(p.account) in ("Income", "Expenses")] or list(e.postings)
        meta = e.meta or {}
        for p in legs:
            number = getattr(p.units, "number", None)
            if not isinstance(number, Decimal):
                continue
            sign = Decimal(-1) if root_of(p.account) in custom.CREDIT_ROOTS else Decimal(1)
            value, price, value_exact = converted(number * sign, str(p.units.currency), ccy, e.date, price_map)
            exact.append(value_exact)
            items.append({"date": e.date.isoformat(), "payee": e.payee or "", "narration": e.narration or "",
                          "account": p.account, "amount": amt(number * sign),
                          "currency": str(p.units.currency), "tags": sorted(e.tags),
                          "file": core.rel_path(ledger.root, meta.get("filename")),
                          "line": int(meta.get("lineno") or 0), "converted_amount": value, "price_used": price})
    return items, sorted(seen), exact


def tag_totals(items: list[dict], ccy: str, exact: list[Decimal | None] | None = None) -> list[dict]:
    """The converted total of the lines of each tag (a line with two tags counts in both): the exact sum in cents,
    and `rounding`, the cents between it and the sum of the rounded lines as shown (a Rounding / FX translation row)."""
    exact = exact if exact is not None else [Decimal(i["converted_amount"]) if i["converted_amount"] else None
                                             for i in items]
    out: dict[str, dict] = {}
    for i, value in zip(items, exact, strict=True):
        for t in i["tags"]:
            row = out.setdefault(t, {"tag": t, "total": Decimal(0), "shown": Decimal(0), "currency": ccy, "lines": 0,
                                     "unpriced_lines": 0})
            row["lines"] += 1
            if value is not None:
                row["total"] += value
                row["shown"] += Decimal(i["converted_amount"])
            else:
                row["unpriced_lines"] += 1
    return [{"tag": r["tag"], "total": cents(r["total"]), "currency": ccy, "lines": r["lines"],
             "unpriced_lines": r["unpriced_lines"], "rounding": cents(Decimal(cents(r["total"])) - r["shown"])}
            for _, r in sorted(out.items())]


def lock_digests(ledger: Ledger, since: dt.date, until: dt.date) -> dict[str, str]:
    """The digest of each year lock and month lock that covers a part of the period."""
    from bookbot.periods import month_lock

    out = {}
    for e in ledger.entries:
        if isinstance(e, data.Custom) and e.type == "year-lock" and len(e.values) >= 2:
            year = str(e.values[0].value)
            if year.isdigit() and since.year <= int(year) <= until.year:
                out[year] = str(e.values[1].value)
    for lock in month_lock.locks_of(ledger.entries):
        month = str(lock.values[0].value)
        if f"{since:%Y-%m}" <= month <= f"{until:%Y-%m}" and len(lock.values) >= 2:
            out[month] = str(lock.values[1].value)
    return dict(sorted(out.items()))


def price_check(ledger: Ledger, until: dt.date) -> tuple[bool, list[str]]:
    """(a snapshot seals the prices up to `until` and they match it, the sealed years and months whose prices
    changed). The rule of snapshot.check (snapshot.price_differences): the closed years and the closed months only,
    never an open month of the same year. A snapshot with no "prices" key (bookbot 0.5.0 and older) or no snapshot
    seals nothing: (False, [])."""
    from bookbot import snapshot

    path = ledger.books.root / ledger.books.names.snapshot_file
    try:
        old = snapshot.books_of(json.loads(path.read_text(encoding="utf-8"))).get(ledger.book.id) \
            if path.is_file() else None
    except (OSError, ValueError):
        return False, []
    if not old or "prices" not in old:
        return False, []
    now = snapshot.of_book(ledger.entries, [], ledger.options, core_only=True, upto=0, prices=True, seal_all=True)
    changed = [period for period, _ in snapshot.price_differences(old, now, until=until)]
    return (not changed and snapshot.prices_sealed(old, until)), changed


def _listed(ledger: Ledger, e, p, why: str) -> dict:
    meta = e.meta or {}
    number, currency = core._units(p) if p is not None else ("", "")
    return {"date": e.date.isoformat(), "payee": e.payee or "", "narration": e.narration or "",
            "account": p.account if p is not None else "", "amount": number, "currency": currency, "why": why,
            "file": core.rel_path(ledger.root, meta.get("filename")), "line": int(meta.get("lineno") or 0)}


def listed_lines(ledger: Ledger, since: dt.date, until: dt.date, ccy: str, price_map) -> tuple[list, list, bool]:
    """(the income and expense postings left out of the numbers: no price in ccy; the lines that wait for a decision;
    whether a price converted an income or expense posting of the period)."""
    excluded, waiting, foreign = [], [], False
    for e in sorted(ledger.transactions(), key=lambda x: (x.date, x.meta.get("lineno", 0))):
        if not since <= e.date <= until:
            continue
        if core.waiting(e):
            c = core.counter(e) or next(iter(core.funding(e)), None) or (e.postings[0] if e.postings else None)
            waiting.append(_listed(ledger, e, c, "flag !" if e.flag == "!" else "Uncategorized"))
        for p in e.postings:
            currency = getattr(p.units, "currency", None)
            if root_of(p.account) not in ("Income", "Expenses") or not isinstance(currency, str) or currency == ccy:
                continue
            if prices.get_price(price_map, (currency, ccy), e.date)[1] is None:
                excluded.append(_listed(ledger, e, p, f"no price in {ccy} on {e.date}"))
            else:
                foreign = True
    return excluded, waiting, foreign


def git_head(root: Path) -> str:
    """The commit of the books folder, or "" when it is not a git repo (or has no commit)."""
    try:
        if not core.is_git_repo(root):
            return ""
        r = core.git(root, "rev-parse", "-q", "--verify", "HEAD")
    except OSError:
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def summary_of(ledger: Ledger, inp: SummaryIn) -> dict:
    from bookbot import __version__, snapshot

    ccy = ledger.currency()
    if not ccy:
        raise OpError(custom.NO_CURRENCY)
    since, until, label = period_of(ledger, inp)
    price_map = prices.build_price_map(ledger.entries)
    facts = custom.facts_of(ledger.entries, ccy)
    rows = in_period(facts.rows, since, until)
    left_out = [r for r in in_period(facts.unpriced, since, until) if root_of(r.account) in ("Income", "Expenses")]
    locked, status, lock_warnings = lock_status(ledger, since, until)
    excluded, waiting_lines, foreign = listed_lines(ledger, since, until, ccy, price_map)
    waiting = len(waiting_lines)
    sealed, price_changes = price_check(ledger, until)
    statement = income_statement(rows)
    spending = monthly_spending(rows, months_between(since, until))
    # Each cell of the spending table is in cents: the cents between its totals and the total expenses of the income
    # statement are a row of their own, so spending + taxes + rounding = total expenses, to the penny.
    spending["rounding"] = cents(Decimal(statement["expenses_total"]) - Decimal(spending["grand_total"])
                                 - Decimal(spending["taxes_total"]))
    sheet = balances(ledger.entries, ccy, until, price_map)
    # The day before the period. No day is before the first day of year 1: an entry of that day counts as opening.
    opening = balances(ledger.entries, ccy, since - dt.timedelta(days=1 if since > dt.date.min else 0), price_map)
    items, available, exact = tagged(ledger, since, until, inp.tags, price_map)
    warnings = []
    if price_changes:  # A price of a sealed year changed: the converted numbers are not verified.
        locked, status = False, FAILED
        lock_warnings = [f"lock check failed: the price entries of {', '.join(price_changes)} changed since the "
                         "snapshot sealed them. These numbers are not verified: run bookbot check.all", *lock_warnings]
    if waiting and locked:  # A lock (an old one) over lines that still wait: never "verified".
        locked, status = False, f"Locked (draft: {waiting} waiting)"
        lock_warnings = [f"the period is locked, but {custom.plural(waiting, 'line', 'lines')} of it still "
                         f"{'waits' if waiting == 1 else 'wait'} for a decision: the numbers are a draft, not "
                         "verified. The owner decides them, then relocks the period", *lock_warnings]
    if waiting:
        warnings.append(f"{custom.plural(waiting, 'line', 'lines')} of this period "
                        f"{'waits' if waiting == 1 else 'wait'} for a decision (flag ! or Uncategorized): the numbers "
                        "are a draft until they are decided (review.list)")
    warnings += lock_warnings
    used_prices = bool(foreign or sheet["price_converted"])
    if used_prices and locked and not sealed:  # Locked, but a price that converted a number is sealed by nothing.
        locked, status = False, PRICES_UNSEALED
        warnings.append(f"the period is locked, but its amounts were converted to {ccy} with price entries that no "
                        "snapshot seals yet: seal them in a terminal (bookbot snapshot.write --seal-prices "
                        "--no-dry-run)")
    elif used_prices and not sealed and not price_changes:
        warnings.append(f"some amounts were converted to {ccy} with price entries that no snapshot seals: a later "
                        "change of a price would change these numbers and not be caught (lock the period, then "
                        "bookbot snapshot.write --no-dry-run)")
    if left_out:
        warnings.append("income or expense lines left out (no price in " + ccy + "): "
                        + custom.unpriced_note(len(left_out), sorted({r.currency for r in left_out}), ccy))
    if sheet["unpriced_holdings"]:
        names = ", ".join(f"{h['units']} {h['commodity']} in {h['account']}" for h in sheet["unpriced_holdings"])
        warnings.append(f"holdings with no price in {ccy} on {until}, not in the totals (shown as n/p): {names}")
    at_cost = [r["account"] for r in [*sheet["assets"], *sheet["liabilities"]] if r["valuation"] == AT_COST]
    if at_cost:
        warnings.append(f"no market price on {until} for {', '.join(at_cost)}: valued at cost (no market price)")
    missing = [t for t in inp.tags if t not in available]
    if missing:
        warnings.append(f"no line of this period has the tag {', '.join(missing)}")
    if ledger.errors:
        warnings.append(f"the book has {custom.plural(len(ledger.errors), 'load error', 'load errors')} "
                        "(bookbot check.all)")
    summary = (f"{label} for the book {ledger.book.id} ({status}): income "
               f"{custom.money(Decimal(statement['income_total']), ccy)}, expenses "
               f"{custom.money(Decimal(statement['expenses_total']), ccy)}, net income "
               f"{custom.money(Decimal(statement['net_income']), ccy)}; net worth "
               f"{custom.money(Decimal(sheet['net_worth']), ccy)} on {until}. "
               f"{custom.plural(len(items), 'tagged line', 'tagged lines')}"
               + (f" ({', '.join('#' + t for t in inp.tags)})" if inp.tags else "") + ".")
    closing, start = Decimal(sheet["net_worth"]), Decimal(opening["net_worth"])
    # Equity postings of the period (opening balances, owner contributions and draws) are exact; the rest of the
    # change of net worth is computed: revaluation, FX, and holdings with no price.
    equity = Decimal(cents(total(r.value for r in rows if root_of(r.account) == "Equity")))
    rollforward = {"opening_net_worth": cents(start), "net_income": statement["net_income"], "equity": cents(equity),
                   "other": cents(closing - start - Decimal(statement["net_income"]) - equity),
                   "closing_net_worth": cents(closing), "opening_date": opening["as_of"],
                   "closing_date": until.isoformat()}
    return {"ok": True, "book": ledger.book.id, "currency": ccy, "period_label": label, "since": since.isoformat(),
            "until": until.isoformat(), "period_locked": locked, "period_status": status, "waiting_count": waiting,
            "income_statement": statement, "monthly_spending": spending, "balance_sheet": sheet,
            "tagged_items": items, "available_tags": available, "unpriced_postings_count": len(left_out),
            "unpriced_currencies": sorted({r.currency for r in left_out}), "summary": summary, "warnings": warnings,
            "entity": ledger.book.entity, "generated_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bookbot_version": __version__, "git_head": git_head(ledger.root),
            "lock_digests": lock_digests(ledger, since, until),
            "prices_digest": snapshot.prices_digest(ledger.entries, until), "prices_sealed": sealed,
            "prices_used": used_prices,
            "rollforward": rollforward, "tag_totals": tag_totals(items, ccy, exact), "excluded_lines": excluded,
            "waiting_lines": waiting_lines}


@op("export.summary", SummaryIn, SummaryOut, ui="Tax & CPA summary", surfaces=("cli", "mcp", "api", "ui"))
def export_summary(inp: SummaryIn) -> dict:
    """A summary of a year or a period for a CPA: income statement, spending by month, balance sheet, tagged lines.

    It reads only. It says whether the period is locked, how many lines still wait for a decision, and each amount
    or holding that has no price. `bookbot export --out DIR` writes the same as CSV files and a printable page."""
    books = core.load_books(inp.root)
    return summary_of(core.load_ledger(books, inp.book), inp)


# The files (bookbot export, the command line only)


def _visible_start(text: str) -> str:
    """The first character that is not a space, a separator or a control or format character (Unicode Z* and C*:
    a no-break space, a BOM, a zero-width space, a new line), or ""."""
    for c in text:
        if unicodedata.category(c)[0] not in "ZC":
            return c
    return ""


def safe_cell(value) -> str:
    """A text cell that a spreadsheet keeps as text: a leading ' when it starts with = + - @, a tab or a CR, or when
    its first visible character (after spaces and invisible characters) is one of = + - @ or their full-width forms."""
    text = "" if value is None else str(value)
    if text.startswith(UNSAFE_START) or _visible_start(text) in FORMULA_SIGNS:
        return "'" + text
    return text


def csv_text(header: list[str], rows: list[list], numeric: Set[int] = frozenset()) -> str:
    """CSV with LF line ends. Each text cell is made safe (safe_cell) and quoted, so a `;` or a `,` in it stays in
    the cell in a spreadsheet of any locale; the numeric columns are exact digits, not quoted (a number that is not
    one, such as an empty cell, is quoted text)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n", quoting=csv.QUOTE_NONNUMERIC)
    w.writerow(header)
    for row in rows:
        w.writerow([_number_cell(c) if i in numeric else safe_cell(c) for i, c in enumerate(row)])
    return buf.getvalue()


def _number_cell(value):
    """An exact number (a Decimal or an int: written as digits, not quoted), or a safe text cell."""
    if isinstance(value, int | Decimal) and not isinstance(value, bool):
        return value
    try:
        return Decimal(str(value)) if PLAIN_NUMBER.fullmatch(str(value)) else safe_cell(value)
    except ArithmeticError:
        return safe_cell(value)


def files_of(s: dict) -> dict[str, str]:
    """The text of each file of an export, from the result of export.summary."""
    st, sp, bs = s["income_statement"], s["monthly_spending"], s["balance_sheet"]
    income = csv_text(["section", "account", "total", "currency"],
                      [["Income", r["account"], r["total"], s["currency"]] for r in st["income"]]
                      + [["Income", "Total income", st["income_total"], s["currency"]]]
                      + [["Expenses", r["account"], r["total"], s["currency"]] for r in st["expenses"]]
                      + [["Expenses", "Total expenses", st["expenses_total"], s["currency"]],
                         ["Net income", "Income less expenses", st["net_income"], s["currency"]]], {2})
    months = sp["months"]
    n = len(months)
    spending = csv_text(["category", *months, "total"],
                        [[c["category"], *(c["months"][m] for m in months), c["total"]] for c in sp["categories"]]
                        + [["Total spending (taxes apart)", *(sp["month_totals"][m] for m in months),
                            sp["grand_total"]],
                           ["Taxes", *(sp["taxes_months"][m] for m in months), sp["taxes_total"]]]
                        + ([[ROUNDING, *("" for _ in months), sp["rounding"]]] if _nonzero(sp.get("rounding")) else [])
                        + [["Total expenses (income-statement.csv)", *("" for _ in months),
                            st["expenses_total"]]],
                        set(range(1, n + 2)))
    ccy = s["currency"]

    def acct(section: str, r: dict) -> list:
        return [section, r["account"], r["balance"], ccy, r.get("cost_basis", ""), r.get("valuation", "")]

    rf = s.get("rollforward")
    roll = ([["Net worth rollforward", f"Opening net worth ({rf['opening_date']})", rf["opening_net_worth"], ccy, "",
              ""],
             ["Net worth rollforward", "Net income", rf["net_income"], ccy, "", ""],
             ["Net worth rollforward", "Equity postings (opening balances, contributions, draws)",
              rf.get("equity", "0.00"), ccy, "", ""],
             ["Net worth rollforward", "Revaluation / FX / unpriced residual (computed)", rf["other"], ccy, "", ""],
             ["Net worth rollforward", f"Closing net worth ({rf['closing_date']})", rf["closing_net_worth"], ccy, "",
              ""]] if rf else [])
    sheet = csv_text(["section", "account", "balance", "currency", "cost_basis", "valuation"],
                     [acct("Assets", r) for r in bs["assets"]]
                     + [["Assets", "Total assets", bs["assets_total"], ccy, "", ""]]
                     + [acct("Liabilities", r) for r in bs["liabilities"]]
                     + [["Liabilities", "Total liabilities", bs["liabilities_total"], ccy, "", ""],
                        ["Net worth", "Assets less liabilities", bs["net_worth"], ccy, "", ""]]
                     + roll
                     + [["Not priced", h["account"], h["units"], h["commodity"], "", NOT_PRICED]
                        for h in bs["unpriced_holdings"]]
                     + [["Note", bs["basis"], "", "", "", ""]],
                     {2, 4})
    items = csv_text(["date", "payee", "narration", "account", "amount", "currency", "converted_amount",
                      "price_used", "tags", "file", "line"],
                     [[i["date"], i["payee"], i["narration"], i["account"], i["amount"], i["currency"],
                       i.get("converted_amount", ""), i.get("price_used", ""),
                       " ".join("#" + t for t in i["tags"]), i["file"], i["line"]] for i in s["tagged_items"]]
                     + [["Subtotal", f"#{t['tag']}", custom.plural(t["lines"], "line", "lines")
                         + (f" ({t['unpriced_lines']} with no price, not in the total)" if t["unpriced_lines"] else ""),
                         "", "", ccy, t["total"], "", f"#{t['tag']}", "", ""] for t in s.get("tag_totals", [])]
                     + [[ROUNDING, f"#{t['tag']}", "the subtotal less the lines as shown (cents)", "", "", ccy,
                         t["rounding"], "", f"#{t['tag']}", "", ""] for t in s.get("tag_totals", [])
                        if _nonzero(t.get("rounding"))],
                     {4, 6, 10})
    out = {"income-statement.csv": income, "monthly-spending.csv": spending, "balance-sheet.csv": sheet,
           "tagged-items.csv": items}
    head = ["date", "payee", "narration", "account", "amount", "currency", "why", "file", "line"]
    for name, key in (("excluded-lines.csv", "excluded_lines"), ("waiting-lines.csv", "waiting_lines")):
        if s.get(key):
            out[name] = csv_text(head, [[x[h] for h in head] for x in s[key]], {4, 8})
    out["summary.html"] = summary_html(s)
    return out


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _money(value: str, ccy: str) -> str:
    return esc(custom.money(Decimal(value), ccy))


def _nonzero(value) -> bool:
    return bool(value) and Decimal(value) != 0


def _money_or(value: str, ccy: str) -> str:
    """An amount, or the text as it is ("n/p", ""): an unpriced holding is never shown as 0.00."""
    return _money(value, ccy) if PLAIN_NUMBER.fullmatch(str(value)) else esc(value)


def _table(caption: str, head: list[str], rows: list[list[str]], foot: Sequence[list[str]] = (),
           numeric: Set[int] = frozenset()) -> str:
    """A table: every cell given here is HTML already escaped."""
    num = ' class="num"'

    def cells(row, tag):
        return "".join(f"<{tag}{num if i in numeric else ''}>{c}</{tag}>" for i, c in enumerate(row))
    out = [f"<table><caption>{esc(caption)}</caption><thead><tr>"
           + "".join(f'<th scope="col"{num if i in numeric else ""}>{esc(h)}</th>'
                     for i, h in enumerate(head)) + "</tr></thead><tbody>"]
    out += [f"<tr>{cells(r, 'td')}</tr>" for r in rows] or [f'<tr><td colspan="{len(head)}">None.</td></tr>']
    out.append("</tbody>")
    if foot:
        out.append("<tfoot>" + "".join(f"<tr>{cells(r, 'td')}</tr>" for r in foot) + "</tfoot>")
    out.append("</table>")
    return "".join(out)


REPORT_CSS = """
:root { color-scheme: light dark; --fg: #1a1a1a; --bg: #ffffff; --muted: #4a4a4a; --line: #c8c8c8; --warn: #7a4a00;
  --warnbg: #fff4e0; }
@media (prefers-color-scheme: dark) { :root { --fg: #f0f0f0; --bg: #161616; --muted: #c4c4c4; --line: #555;
  --warn: #ffd08a; --warnbg: #3a2a10; } }
body { font: 15px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--fg);
  background: var(--bg); margin: 0 auto; max-width: 960px; padding: 1.5rem; }
h1 { font-size: 1.6rem; margin: 0 0 .25rem; } h2 { font-size: 1.25rem; margin-top: 2rem; }
.muted { color: var(--muted); } .status { font-weight: 600; }
table { border-collapse: collapse; width: 100%; margin: .75rem 0; font-variant-numeric: tabular-nums; }
caption { text-align: left; font-weight: 600; padding: .25rem 0; }
th, td { border-bottom: 1px solid var(--line); padding: .3rem .5rem; text-align: left; vertical-align: top; }
.num { text-align: right; white-space: nowrap; } tfoot td { font-weight: 600; }
.warn { background: var(--warnbg); color: var(--warn); border-radius: 6px; padding: .75rem 1rem; }
.basis { font-style: italic; }
.banner { border: 3px solid var(--warn); color: var(--warn); background: var(--warnbg); font-weight: 700;
  font-size: 1.2rem; text-align: center; padding: .6rem; border-radius: 6px; letter-spacing: .05em; }
.prov { font-size: .85rem; } .prov code { word-break: break-all; }
@media print { :root { color-scheme: light; --fg: #111111; --bg: #ffffff; --muted: #444444; --line: #888888;
  --warn: #111111; --warnbg: #ffffff; }
  body { max-width: none; padding: 0; font-size: 11pt; color: var(--fg); background: var(--bg); }
  h2 { break-after: avoid; } table, tr { break-inside: avoid; } .warn { border: 1px solid #111; } }
"""


def summary_html(s: dict) -> str:
    """The printable page of an export: no script, nothing from the network, every value escaped."""
    ccy = s["currency"]
    st, sp, bs = s["income_statement"], s["monthly_spending"], s["balance_sheet"]
    parts = []
    if s.get("not_verified"):
        parts.append('<p class="banner" role="alert">NOT VERIFIED: the lock check failed or the book has load errors. '
                     "Written with --allow-unverified. Do not file from these numbers.</p>")
    elif not s["period_locked"]:
        parts.append('<p class="banner" role="note">DRAFT: the period is not locked and verified, so these numbers '
                     "can still change.</p>")
    parts += [f"<h1>Tax &amp; CPA summary: {esc(s['period_label'])}</h1>",
              f'<p class="muted">{esc(s.get("entity") or "")}{" — " if s.get("entity") else ""}Book '
              f'{esc(s["book"])}, {esc(s["since"])} to {esc(s["until"])}, in {esc(ccy)}. '
              f'Status: <span class="status">{esc(s["period_status"])}</span>.</p>',
              f'<p class="muted prov">Generated {esc(s.get("generated_at", ""))} by bookbot '
              f'{esc(s.get("bookbot_version", ""))}. Git commit <code>{esc(s.get("git_head") or "none")}</code>. '
              f'Prices digest <code>{esc(s.get("prices_digest") or "none")}</code>'
              f'{" (sealed by the snapshot)" if s.get("prices_sealed") else ""}.</p>',
              f"<p>{esc(s['summary'])}</p>"]
    if s["warnings"]:
        parts.append('<div class="warn" role="note"><h2>Before you rely on these numbers</h2><ul>'
                     + "".join(f"<li>{esc(w)}</li>" for w in s["warnings"]) + "</ul></div>")
    parts.append("<h2>Income statement</h2><p class=\"muted\">Income and expenses in another currency are converted "
                 f"to {esc(ccy)} at the price of their own date. A line with no price is left out (see above).</p>")
    parts.append(_table("Income", ["Account", "Amount"],
                        [[esc(r["account"]), _money(r["total"], ccy)] for r in st["income"]],
                        [["Total income", _money(st["income_total"], ccy)]], {1}))
    parts.append(_table("Expenses", ["Account", "Amount"],
                        [[esc(r["account"]), _money(r["total"], ccy)] for r in st["expenses"]],
                        [["Total expenses", _money(st["expenses_total"], ccy)],
                         ["Net income (income less expenses)", _money(st["net_income"], ccy)]], {1}))
    parts.append("<h2>Spending by category and month</h2><p class=\"muted\">Spending is every expense except taxes; "
                 "taxes are on their own row.</p>")
    months = sp["months"]
    parts.append(_table("Spending", ["Category", *months, "Total"],
                        [[esc(c["category"]), *(_money(c["months"][m], ccy) for m in months),
                          _money(c["total"], ccy)] for c in sp["categories"]],
                        [["Total spending", *(_money(sp["month_totals"][m], ccy) for m in months),
                          _money(sp["grand_total"], ccy)],
                         ["Taxes", *(_money(sp["taxes_months"][m], ccy) for m in months),
                          _money(sp["taxes_total"], ccy)]]
                        + ([[esc(ROUNDING), *("" for _ in months), _money(sp["rounding"], ccy)]]
                           if _nonzero(sp.get("rounding")) else [])
                        + [["Total expenses (as in the income statement)", *("" for _ in months),
                            _money(st["expenses_total"], ccy)]], set(range(1, len(months) + 2))))
    parts.append(f"<h2>Balance sheet on {esc(bs['as_of'])}</h2><p class=\"basis\">{esc(bs['basis'])}</p>")

    def acct(r: dict) -> list[str]:
        return [esc(r["account"]), _money_or(r["balance"], ccy), _money_or(r.get("cost_basis", ""), ccy),
                esc(r.get("valuation", ""))]

    head = ["Account", "Balance", "Cost basis", "Valuation"]
    parts.append(_table("Assets", head, [acct(r) for r in bs["assets"]],
                        [["Total assets", _money(bs["assets_total"], ccy), "", ""]], {1, 2}))
    parts.append(_table("Liabilities (what you owe)", head, [acct(r) for r in bs["liabilities"]],
                        [["Total liabilities", _money(bs["liabilities_total"], ccy), "", ""],
                         ["Net worth (assets less liabilities)", _money(bs["net_worth"], ccy), "", ""]], {1, 2}))
    rf = s.get("rollforward")
    if rf:
        parts.append(_table("Net worth rollforward", ["", "Amount"],
                            [[f"Opening net worth ({esc(rf['opening_date'])})", _money(rf["opening_net_worth"], ccy)],
                             ["Net income", _money(rf["net_income"], ccy)],
                             ["Equity postings (opening balances, contributions, draws)",
                              _money(rf.get("equity", "0.00"), ccy)],
                             ["Revaluation / FX / unpriced residual (computed)", _money(rf["other"], ccy)]],
                            [[f"Closing net worth ({esc(rf['closing_date'])})", _money(rf["closing_net_worth"], ccy)]],
                            {1}))
    if bs["unpriced_holdings"]:
        parts.append(_table("Holdings with no price (not in the totals)", ["Account", "Commodity", "Units"],
                            [[esc(h["account"]), esc(h["commodity"]), esc(h["units"])]
                             for h in bs["unpriced_holdings"]], numeric={2}))
    parts.append("<h2>Tagged lines</h2>")
    if s["available_tags"]:
        parts.append(f'<p class="muted">Tags in this period: '
                     f'{esc(", ".join("#" + t for t in s["available_tags"]))}.</p>')
    parts.append(_table("Tagged lines", ["Date", "Payee", "Narration", "Account", "Amount", f"In {ccy}", "Price used",
                                         "Tags"],
                        [[esc(i["date"]), esc(i["payee"]), esc(i["narration"]), esc(i["account"]),
                          esc(f"{i['amount']} {i['currency']}"), _money_or(i.get("converted_amount", ""), ccy),
                          esc(i.get("price_used", "")), esc(" ".join("#" + t for t in i["tags"]))]
                         for i in s["tagged_items"]], numeric={4, 5}))
    if s.get("tag_totals"):
        parts.append(_table("Subtotal of each tag", ["Tag", "Lines", f"Total in {ccy}", ROUNDING],
                            [[esc("#" + t["tag"]), esc(t["lines"]) + (f" ({esc(t['unpriced_lines'])} with no price)"
                                                                       if t["unpriced_lines"] else ""),
                              _money(t["total"], ccy), _money(t.get("rounding", "0.00"), ccy)]
                             for t in s["tag_totals"]], numeric={1, 2, 3}))
    for key, title in (("excluded_lines", "Lines left out of the numbers (no price)"),
                       ("waiting_lines", "Lines that wait for a decision")):
        if s.get(key):
            parts.append(f"<h2>{esc(title)}</h2>")
            parts.append(_table(title, ["Date", "Payee", "Account", "Amount", "Why"],
                                [[esc(x["date"]), esc(x["payee"] or x["narration"]), esc(x["account"]),
                                  esc(f"{x['amount']} {x['currency']}"), esc(x["why"])] for x in s[key]],
                                numeric={3}))
    parts.append('<p class="muted">Made by bookbot export from the plain-text books. Not tax advice: your CPA '
                 "decides what counts.</p>")
    return page(f"Tax & CPA summary {s['period_label']}", REPORT_CSS, "<main>" + "".join(parts) + "</main>")


def page(title: str, css: str, body: str) -> str:
    """A whole HTML page: a strict Content-Security-Policy (no script, no request), no referrer."""
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            f"<meta http-equiv=\"Content-Security-Policy\" content=\"{CSP}\">\n"
            "<meta name=\"referrer\" content=\"no-referrer\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>{esc(title)}</title>\n<style>{css}</style>\n</head>\n<body>\n{body}\n</body>\n</html>\n")


def write_private(path: Path, text: str) -> None:
    """Write a text file in one step (a temp file in the same folder, then a replace), mode 0600 on POSIX: these
    files hold the money of the household. A link at the path is replaced, never followed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        platform.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def placement_problem(folder: Path, books, *, allow_root: bool = False, allow_hidden: tuple[str, ...] = ()) -> str:
    """Why bookbot may not put a file of an export or a view in this folder, or "" when it may (bookbot export and
    bookbot view share it). Refused: a .git folder (anywhere), the books folder itself (unless allow_root), a hidden
    folder of the repo (settings of tools and agents; allow_hidden names the first parts that are allowed, such as the
    state folder .ingest), and the ledger folder of a book or the folder of its main file."""
    folder = folder.resolve()
    root = books.root.resolve()
    if ".git" in folder.parts:
        return f"{folder} is inside a .git folder"
    if folder == root and not allow_root:
        return f"{folder} is the books folder itself: give a folder of its own (for example cpa-2025)"
    if folder.is_relative_to(root) and folder != root:
        rel = folder.relative_to(root)
        if any(part.startswith(".") for part in rel.parts) and rel.parts[0] not in allow_hidden:
            return f"{rel.as_posix()} is a hidden folder of the repo (settings of tools and agents)"
        for book in books:
            if folder.is_relative_to(book.ledger_path.resolve()) or folder == book.main_path.resolve().parent:
                return f"{rel.as_posix()} is a folder of the ledger of the book {book.id}"
    return ""


def out_problem(out: Path, books) -> str:
    """Why bookbot export may not write into this folder, or "" when it may: placement_problem, a path that is a
    file, and a file of the export that is a folder or a link."""
    why = placement_problem(out, books)
    if why:
        return why
    out = out.resolve()
    if out.exists() and not out.is_dir():
        return f"{out} is a file, not a folder"
    for name in (*FILES, *OPTIONAL_FILES):
        target = out / name
        if target.is_symlink():
            return f"{target} is a link: refused (move it away first)"
        if target.exists() and not target.is_file():
            return f"{target} is not a file"
    return ""


def not_ignored_in_repo(path: Path, root: Path) -> bool:
    """True when the path is inside the books folder, the books folder is a git repo, and git does not ignore the
    path: an exported copy there could be committed by mistake."""
    path, root = path.resolve(), Path(root).resolve()
    if not path.is_relative_to(root) or not core.is_git_repo(root):
        return False
    try:
        r = core.git(root, "check-ignore", "-q", "--", path.relative_to(root).as_posix())
    except OSError:
        return False
    return r.returncode == 1


IN_REPO = ("this export folder is inside your git repo and not gitignored — don't commit exported copies unless you "
           "intend to (add it to .gitignore, or export outside the books folder)")


MANIFEST_KEYS = ("entity", "book", "since", "until", "period_status", "period_locked", "generated_at",
                 "bookbot_version", "git_head", "lock_digests", "prices_digest")


def manifest(s: dict, texts: dict[str, str]) -> str:
    """manifest.json of a workpaper folder: what was exported, from which commit, and the sha256 of each file."""
    import hashlib

    doc = {k: s.get(k) for k in MANIFEST_KEYS}
    doc["checks_passed"] = not s.get("not_verified", False)  # The lock check, and no load error.
    # Verified: the checks pass, the period is locked, and every price that converted a number is sealed. A draft is
    # never verified.
    doc["verified"] = bool(doc["checks_passed"] and s.get("period_locked")
                           and (not s.get("prices_used") or s.get("prices_sealed")))
    if s.get("not_verified"):
        doc["stamp"] = "NOT VERIFIED"
    elif not s.get("period_locked"):
        doc["stamp"] = "DRAFT"
    doc["files"] = {name: hashlib.sha256(text.encode("utf-8")).hexdigest() for name, text in sorted(texts.items())}
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def write_export(s: dict, out: Path, books) -> list[str]:
    why = out_problem(out, books)
    if why:
        raise OpError(f"bookbot export cannot write there: {why}. Nothing was written")
    out = out.resolve()
    if not out.exists():
        out.mkdir(parents=True, mode=0o700)
    texts = files_of(s)
    texts["manifest.json"] = manifest(s, texts)
    written = []
    for name, text in texts.items():
        write_private(out / name, text)
        written.append(str(out / name))
    for name in OPTIONAL_FILES:  # A list of an older export that has no line now: gone, so it cannot mislead.
        old = out / name
        if name not in texts and old.is_file() and not old.is_symlink():
            old.unlink()
    return written


def unverified(s: dict, ledger: Ledger) -> str:
    """Why the numbers of an export are not verified (the lock check failed, or the book has load errors), or ""."""
    if ledger.errors:
        return f"the book has {custom.plural(len(ledger.errors), 'load error', 'load errors')}"
    if s["period_status"] == FAILED:
        return "the lock check failed (an entry or a price of a locked period changed)"
    return ""


def main(argv: list[str] | None = None) -> int:
    """`bookbot export`: the files of export.summary in a folder."""
    ap = argparse.ArgumentParser(prog="bookbot export", allow_abbrev=False,
                                 description="Write a summary of a year or a period for a CPA (four CSV files and a "
                                             "printable summary.html) into a folder. It changes no book.")
    ap.add_argument("--book", default="", help=BOOK_HELP)
    ap.add_argument("--year", type=int, default=None, help="a calendar year (default: the year of the newest entry)")
    ap.add_argument("--since", default="", help="the first day, YYYY-MM-DD")
    ap.add_argument("--until", default="", help="the last day, YYYY-MM-DD")
    ap.add_argument("--tag", action="append", default=[], help="a tag (no #) for tagged-items.csv; give it again for "
                    "more. None: every tagged line")
    ap.add_argument("--out", required=True, help="the folder to write (made if it is not there)")
    ap.add_argument("--root", default=None, help=ROOT_HELP)
    ap.add_argument("--allow-unverified", action="store_true", help="write the files even when the lock check failed "
                    "or the book has load errors (summary.html and manifest.json say NOT VERIFIED). Default: refuse "
                    "and exit 1")
    ap.add_argument("--json", action="store_true", help="one JSON line")
    args = ap.parse_args(argv)
    from bookbot.config import ConfigError

    try:
        inp = SummaryIn(book=args.book, year=args.year, since=args.since, until=args.until, tags=args.tag,
                        root=args.root)
        books = core.load_books(inp.root)
        ledger = core.load_ledger(books, inp.book)
        s = summary_of(ledger, inp)
        SummaryOut.model_validate(s)
        why = unverified(s, ledger)
        if why and not args.allow_unverified:
            print(json.dumps({"ok": False, "verified": False, "error": f"not verified: {why}. Nothing was written. Run "
                              "bookbot check.all and fix it, or give --allow-unverified for a copy whose "
                              "summary.html and manifest.json say NOT VERIFIED"}) if args.json else
                  f"bookbot export: not verified: {why}. Nothing was written. Run bookbot check.all and fix it, or "
                  "give --allow-unverified for a copy whose summary.html and manifest.json say NOT VERIFIED.",
                  file=sys.stdout if args.json else sys.stderr)
            return 1
        s = {**s, "not_verified": bool(why)}
        written = write_export(s, Path(args.out).expanduser(), books)
        placement = [IN_REPO] if not_ignored_in_repo(Path(args.out).expanduser() / "summary.html", books.root) else []
    except ValidationError as e:
        return _fail(args.json, "bad input: " + custom.errors_of(e))
    except (OpError, ConfigError, FileNotFoundError, OSError) as e:
        return _fail(args.json, str(e))
    out = {"ok": True, "book": s["book"], "period_label": s["period_label"], "period_status": s["period_status"],
           "out": str(Path(args.out).expanduser().resolve()), "files": written, "summary": s["summary"],
           "checks_passed": not s["not_verified"],
           "verified": bool(not s["not_verified"] and s["period_locked"]
                            and (not s["prices_used"] or s["prices_sealed"])),
           "warnings": [*placement, *s["warnings"]]}
    if args.json:
        print(json.dumps(out, sort_keys=True))
        return 0
    lines = [*(["NOT VERIFIED: " + unverified(s, ledger) + ". summary.html and manifest.json say NOT VERIFIED (the "
                "CSV files have no stamp: check manifest.json before you use them).", ""]
               if s["not_verified"] else []),
             f"bookbot export: {s['summary']}", "", f"Wrote {len(written)} files to {out['out']}:"]
    lines += [f"  {Path(p).name}" for p in written]
    lines += ["", "Open summary.html in a browser and print it to PDF for your CPA. The CSV files open in any "
              "spreadsheet."]
    lines += [f"\nWarning: {w}." for w in placement]
    if s["warnings"]:
        lines += ["", "Before you rely on these numbers:"] + [f"  - {w}" for w in s["warnings"]]
    print("\n".join(lines))
    return 0


def _fail(as_json: bool, error: str) -> int:
    print(json.dumps({"ok": False, "error": error}) if as_json else f"bookbot export: {error}",
          file=sys.stdout if as_json else sys.stderr)
    return 2
