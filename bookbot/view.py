"""`bookbot view`: a calm, read-only page of the books in one HTML file. No server, no script, nothing from the
network.

  bookbot view [--book ID] [--out FILE] [--no-browser] [--root DIR] [--json]

It writes one HTML file (default: `<repo>/.ingest/bookbot-view-<book>.html`, in the state folder that git ignores,
mode 0600 on POSIX) and opens it in the browser (unless --no-browser). The page has six parts: your month, what waits
for you, spending and income, cash, cards and net worth, your custom dashboard pages (custom-dashboards.yaml), and the
recent history (git). Optional: Fava (`bookbot fava --read-only`) stays the place for expert accounting reports.

Why it is safe to open: the page has no <script> and no event handler, a Content-Security-Policy that allows nothing
but its own inline style (no request leaves the page), and each text of the books (a payee from a bank file) is
escaped. It is a snapshot: nothing on the page can change the books, and it does not update by itself (run
`bookbot view` again).

The numbers stop at today: an entry with a later date (a wrong year in a bank file, a payment planned ahead) does not
make "Your month" a month that has not come, and a note counts such entries. A book with none of them gives the same
page on any later day.

Accessible: a skip link, landmarks (nav, main, sections), one h1 then h2 then h3, light and dark themes, a print
style, text contrast of 4.5:1 or more, and each chart (inline SVG, role="img" with a label) has its numbers in a table
under it. The numbers are the ones of bookbot.export and bookbot.dashboards.custom (the same pure Python).

This module opens the browser only from `bookbot view`, a command that the person runs: the MCP server never does.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import sys
import webbrowser
from collections.abc import Callable, Set
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from beancount.core import prices

from bookbot import bean, export
from bookbot.dashboards import custom
from bookbot.edit import core
from bookbot.edit.core import BOOK_HELP, ROOT_HELP
from bookbot.export import amt, esc
from bookbot.ops import OpError

NOTE = ("Read-only snapshot — nothing on this page can change your books. For expert accounting reports, run "
        "`bookbot fava --read-only`.")
NOTE_HTML = ("Read-only snapshot — nothing on this page can change your books. For expert accounting reports, run "
             "<code>bookbot fava --read-only</code>.")
TOP = 15  # The payees in the table of the largest expenses.
WAITING_MAX = 100  # The waiting lines on the page (the count says how many there are).
HISTORY = 10


# The data (pure Python)


def _sum(rows, test) -> Decimal:
    return sum((r.value for r in rows if test(r)), Decimal(0))


def _unsorted(account: str) -> bool:
    """Income:Uncategorized or Expenses:Uncategorized (and below): money that waits to be sorted, "Not sorted yet"."""
    return bean.is_uncategorized(account) and export.root_of(account) in ("Income", "Expenses")


def no_start(entries) -> list[str]:
    """The Assets and Liabilities accounts with a transaction but no starting balance: no transaction of theirs
    touches an Equity account (as Equity:Opening-Balances does) and no pad entry fills them. Net worth leaves out
    what they held before their first line."""
    seen: set[str] = set()
    started: set[str] = set()
    for e in entries:
        if type(e).__name__ == "Pad":
            started.add(e.account)
        if type(e).__name__ != "Transaction":
            continue
        accounts = [p.account for p in e.postings]
        equity = any(export.root_of(a) == "Equity" for a in accounts)
        for a in accounts:
            if export.root_of(a) in ("Assets", "Liabilities"):
                seen.add(a)
                if equity:
                    started.add(a)
    return sorted(seen - started)


def _ratio(part: Decimal, whole: Decimal) -> str:
    """A percentage with one place ("23.5"), or "" when the whole is not positive."""
    return str((part / whole * 100).quantize(Decimal("0.1"))) if whole > 0 else ""


def up_to(facts: custom.Facts, day: dt.date, newest: dt.date | None) -> custom.Facts:
    """The facts of the book with nothing dated after the day. newest: the newest entry up to the day (None: every
    entry comes later, so the month is that of the day)."""
    last = newest or day
    return replace(facts, this_month=(last.year, last.month) if facts.this_month else None,
                   rows=[r for r in facts.rows if r.date <= day], unpriced=[r for r in facts.unpriced if r.date <= day])


def view_data(root: str | Path | None = None, book: str = "", today: dt.date | None = None) -> dict:
    """Everything the page shows, as plain data (exact amounts as strings). It reads only. today: for a test (default:
    the clock). It only bounds the page: see the module text."""
    today = today or core.today()
    books = core.load_books(root)
    ledger = core.load_ledger(books, book)
    ccy = ledger.currency()
    if not ccy:
        raise OpError(custom.NO_CURRENCY)
    every = ledger.transactions()
    txns = [e for e in every if e.date <= today]
    facts = up_to(custom.facts_of(ledger.entries, ccy), today, max((e.date for e in txns), default=None))
    price_map = prices.build_price_map(ledger.entries)
    warnings = ([f"the book has {custom.plural(len(ledger.errors), 'load error', 'load errors')} (bookbot check.all)"]
                if ledger.errors else [])
    if len(every) > len(txns):
        n = len(every) - len(txns)
        warnings.append(f"{custom.plural(n, 'entry is', 'entries are')} dated after today ({today}): the numbers of "
                        "this page leave them out until that day. Check their dates if you did not plan them")
    out: dict[str, Any] = {"ok": True, "book": ledger.book.id, "title": ledger.book.entity or ledger.book.id,
                           "currency": ccy, "empty": not every, "warnings": warnings}
    waiting = sorted((e for e in every if core.waiting(e)), key=lambda e: (e.date, e.meta.get("lineno", 0)))
    from bookbot.edit.ops import _item  # The rows of review.list: the same fields, the same rules.

    out["waiting"] = {"count": len(waiting), "items": [_item(ledger, e).model_dump() for e in waiting[:WAITING_MAX]]}
    out["periods"] = _periods(ledger, txns)
    out["draft"] = bool(waiting)  # Lines that wait can still change the numbers. An open year alone is normal.
    out["review_skill"] = (books.root / ".claude/skills/books-review/SKILL.md").is_file()
    out["custom_pages"], custom_warning = _custom_pages(ledger, facts)
    if custom_warning:
        warnings.append(custom_warning)
    out["history"] = _history(books.root)
    if not every:
        out["overview"] = {"waiting_count": len(waiting)}
        return out
    now = facts.this_month
    assert now is not None  # The book has transactions, so it has a newest month.
    as_of = max((e.date for e in txns), default=today)  # No entry up to today: every one has a later date.
    first = min(r.month for r in [*facts.rows, *facts.unpriced]) if facts.rows or facts.unpriced else now
    out["first_month"] = custom.month_text(first)
    this = [r for r in facts.rows if r.month == now]
    money_in = _sum(this, lambda r: export.root_of(r.account) == "Income")
    money_out = _sum(this, lambda r: export.root_of(r.account) == "Expenses")
    taxes = _sum(this, lambda r: export.is_taxes(r.account))
    unsorted_in = _sum(this, lambda r: export.root_of(r.account) == "Income" and _unsorted(r.account))
    unsorted_out = _sum(this, lambda r: export.root_of(r.account) == "Expenses" and _unsorted(r.account))
    months = [m for m in (custom.add_months(now, -k) for k in range(11, -1, -1)) if m >= first] or [now]
    days = [min(export.month_end(m), as_of) if m == now else export.month_end(m) for m in months]
    series = export.balance_series(ledger.entries, ccy, [*days, as_of], price_map)  # One pass, not 13.
    sheet = series[as_of]
    out["overview"] = {"month": custom.month_text(now), "month_label": custom.month_name(now),
                       "money_in": amt(money_in), "money_out": amt(money_out), "spending": amt(money_out - taxes),
                       "taxes": amt(taxes), "left": amt(money_in - money_out),
                       # The page shows money in and out apart from what is not sorted yet: the parts add up to the
                       # totals above (money_in, money_out), which keep their meaning.
                       "sorted_in": amt(money_in - unsorted_in), "sorted_out": amt(money_out - unsorted_out),
                       "unsorted_in": amt(unsorted_in), "unsorted_out": amt(unsorted_out),
                       "savings_rate": _ratio(money_in - money_out, money_in), "net_worth": sheet["net_worth"],
                       "as_of": as_of.isoformat(), "waiting_count": len(waiting), "latest_entry": as_of.isoformat(),
                       # The newest month has entries up to a day before its end: its numbers are "so far" (from
                       # the books, so a run on a later day gives the same page: the clock only bounds the month).
                       "partial": as_of < export.month_end(now)}
    year = [r for r in facts.rows if months[0] <= r.month <= now]
    spend = [r for r in year if export.root_of(r.account) == "Expenses" and not export.is_taxes(r.account)]
    cats: dict[str, Decimal] = {}
    for r in spend:
        cats[export.category(r.account)] = cats.get(export.category(r.account), Decimal(0)) + r.value
    top = sorted(spend, key=lambda r: (-r.value, -r.date.toordinal(), r.account, r.payee or r.narration))[:TOP]
    groups: dict[str, dict[str, Any]] = {}
    for r in spend:
        if _unsorted(r.account):
            continue
        name = r.payee or r.narration or "(no name)"
        g = groups.setdefault(name.casefold(), {"payee": name, "count": 0, "total": Decimal(0), "accounts": {},
                                                "last": r.date})
        g["count"] += 1
        g["total"] += r.value
        g["accounts"][r.account] = g["accounts"].get(r.account, Decimal(0)) + r.value
        g["last"] = max(g["last"], r.date)
    payees = sorted(groups.values(), key=lambda g: (-g["total"], g["payee"].casefold()))[:TOP]
    left_out = [r for r in facts.unpriced if months[0] <= r.month <= now
                and export.root_of(r.account) in ("Income", "Expenses")]
    out["spending"] = {
        "window": f"{custom.month_name(months[0])} to {custom.month_name(now)}",
        "months": [custom.month_text(m) for m in months],
        "income": {custom.month_text(m): amt(_sum(year, lambda r, m=m: r.month == m and
                                                  export.root_of(r.account) == "Income")) for m in months},
        "expenses": {custom.month_text(m): amt(_sum(year, lambda r, m=m: r.month == m and
                                                    export.root_of(r.account) == "Expenses")) for m in months},
        "unsorted_in": {custom.month_text(m): amt(_sum(year, lambda r, m=m: r.month == m and _unsorted(r.account)
                                                       and export.root_of(r.account) == "Income")) for m in months},
        "unsorted_out": {custom.month_text(m): amt(_sum(year, lambda r, m=m: r.month == m and _unsorted(r.account)
                                                        and export.root_of(r.account) == "Expenses")) for m in months},
        "categories": [{"category": k, "total": amt(v)} for k, v in sorted(cats.items(), key=lambda x: (-x[1], x[0]))],
        "spending_total": amt(sum(cats.values(), Decimal(0))),
        "taxes_total": amt(_sum(year, lambda r: export.is_taxes(r.account))),
        "top": [{"date": r.date.isoformat(), "payee": r.payee or r.narration, "account": r.account,
                 "value": amt(r.value)} for r in top],
        # The largest expenses by payee: a payee that comes back (the rent) is one row, with its count and total.
        "payees": [{"payee": g["payee"], "count": g["count"], "total": amt(g["total"]), "last": g["last"].isoformat(),
                    "accounts": [a for a, _ in sorted(g["accounts"].items(), key=lambda x: (-x[1], x[0]))]}
                   for g in payees],
        "unpriced_count": len(left_out), "unpriced_currencies": sorted({r.currency for r in left_out})}
    trend = []
    for m, day in zip(months, days, strict=True):
        point = series[day]
        trend.append({"month": custom.month_text(m), "net_worth": point["net_worth"],
                      "unpriced": sorted({h["commodity"] for h in point["unpriced_holdings"]})})
    unpriced = [t for t in trend if t["unpriced"]]
    out["worth"] = {**sheet, "trend": trend, "unpriced_months": len(unpriced),
                    "unpriced_trend_currencies": sorted({c for t in unpriced for c in t["unpriced"]}),
                    "no_start": no_start([e for e in ledger.entries if e.date <= as_of])}
    return out


def _periods(ledger, txns) -> list[dict]:
    """The status of each year of the book, from its first entry to this year: "locked" (a year lock that holds, or
    every month of it with a month lock that holds), "closed" (counted as closed, with no fingerprint of its own: a
    period-close entry, or a broken lock) or "open". A year with some locked months says how many."""
    from bookbot import checks

    if not txns:
        return []
    states = checks.lock_results(ledger.entries, ledger.options)
    good_years = {p for k, p, ok in states if k == "year" and ok}
    good_months = {p for k, p, ok in states if k == "month" and ok}
    first, last = min(e.date for e in txns).year, max(e.date for e in txns).year  # The books, not the clock.
    out = []
    for year in range(first, last + 1):
        months = [f"{year:04d}-{m:02d}" for m in range(1, 13)]
        locked_months = [m for m in months if m in good_months]
        if str(year) in good_years or len(locked_months) == 12:
            status, note = "locked", ""
        elif ledger.locked(dt.date(year, 12, 31)) and ledger.locked(dt.date(year, 1, 1)):
            status, note = "closed", "closed, not fingerprinted"
        else:
            status = "open"
            note = f"{custom.plural(len(locked_months), 'month', 'months')} locked" if locked_months else ""
        out.append({"period": str(year), "status": status, "note": note})
    return out


def _custom_pages(ledger, facts=None) -> tuple[list[dict], str]:
    """Each custom page of custom-dashboards.yaml with the numbers of each panel (custom.evaluate_page). facts: the
    facts of the book, computed once for every page."""
    try:
        spec = custom.load_spec(custom.spec_file(ledger), ledger.root)
    except OpError as e:
        return [], f"the custom dashboard pages cannot be shown: {e}"
    pages = []
    for page in spec.pages:
        results = custom.evaluate_page(page, ledger.entries, ledger.currency(), facts)
        panels = [{**r.model_dump(), "chart": p.chart, "width": p.width} for p, r in zip(page.panels, results,
                                                                                         strict=True)]
        pages.append({"id": page.id, "name": page.name, "panels": panels})
    return pages, ""


def _history(root: Path) -> list[dict] | None:
    """The last commits in plain words (history.list), or None when the books folder is not a git repo."""
    from bookbot.edit.history import HistoryIn, history_list

    try:
        found = history_list(HistoryIn(limit=HISTORY, root=str(root)))
    except (OpError, OSError):
        return None
    return [{"date": c.date, "short": c.short, "subject": c.subject, "files": len(c.files) + c.more_files}
            for c in found.changes]


# Words that an account name may join with no space ("CreditCard"): such a part reads as words ("Credit card"). Any
# other part keeps its form ("PayPal", "Wells-Fargo" is "Wells Fargo"): it can be the name of a bank or a shop.
PLAIN_WORDS = frozenset({"account", "accounts", "auto", "bank", "brokerage", "car", "card", "cards", "cash", "checking",
                         "credit", "current", "debit", "emergency", "fund", "gift", "home", "joint", "loan", "loans",
                         "mortgage", "other", "payments", "retirement", "savings", "store", "student", "transfers"})


def plain_words(part: str) -> str:
    """One part of an account name in plain words: "-" and "_" are spaces, the case stays ("Home-Supplies" is "Home
    Supplies", "PayPal" stays). A part made of PLAIN_WORDS only ("CreditCard") reads "Credit card"."""
    words = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", part)
    if len(words) > 1 and "".join(words) == part and all(w.lower() in PLAIN_WORDS for w in words):
        return " ".join([words[0].capitalize(), *(w.lower() for w in words[1:])])
    return re.sub(r"[-_]+", " ", part)


def plain_account(account: str, full: bool = False) -> str:
    """An account in plain words: its last part ("Assets:Bank:Checking" is "Checking", "Expenses:Home-Supplies" is
    "Home Supplies"), a card or loan says "(what you owe)", and an Uncategorized account is "Not sorted yet". full:
    the last two parts, to tell apart two accounts with the same last part."""
    if bean.is_uncategorized(account):
        return "Not sorted yet"
    root, *rest = account.split(":")
    parts = rest[-2:] if full and len(rest) > 1 else rest[-1:] or [root]
    text = " ".join(plain_words(p) for p in parts)
    return f"{text} (what you owe)" if root == "Liabilities" else text


def plain_accounts(accounts: list[str]) -> dict[str, str]:
    """account -> plain words, with the last two parts when two accounts would read the same."""
    first = {a: plain_account(a) for a in accounts}
    seen: dict[str, int] = {}
    for label in first.values():
        seen[label] = seen.get(label, 0) + 1
    return {a: plain_account(a, full=True) if seen[label] > 1 else label for a, label in first.items()}


# The page


def money(value: str, ccy: str) -> str:
    return esc(custom.money(Decimal(value), ccy))


def cash(value: str, ccy: str) -> str:
    """An amount for a table cell, as plain text (data_table escapes it): "$6,500.00". A text that is not a number
    ("n/p", "") stays as it is: an unpriced holding is never shown as 0.00."""
    return custom.money(Decimal(value), ccy) if export.PLAIN_NUMBER.fullmatch(str(value)) else str(value)


def month_label(text: str) -> str:
    """"2026-03" -> "Mar 2026"."""
    return f"{short_month(text)} {text[:4]}"


def _f(x: float) -> str:
    return f"{x:.1f}"


ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def data_table(caption: str, head: list[str], rows: list[list[str]], numeric: Set[int] = frozenset()) -> str:
    """A table of numbers (each cell escaped here), in a box of its own: on a narrow screen the box scrolls sideways,
    never the page. A day ("2026-12-05") does not wrap."""
    def attrs(i: int, cell: str) -> str:
        cls = " ".join(c for c, on in (("num", i in numeric), ("date", bool(ISO_DAY.fullmatch(cell)))) if on)
        return f' class="{cls}"' if cls else ""

    th = "".join(f'<th scope="col"{attrs(i, "")}>{esc(h)}</th>' for i, h in enumerate(head))
    body = "".join("<tr>" + "".join(
        (f'<th scope="row"{attrs(i, c)}>{esc(c)}</th>' if i == 0 else f"<td{attrs(i, c)}>{esc(c)}</td>")
        for i, c in enumerate(r)) + "</tr>" for r in rows)
    if not rows:
        body = f'<tr><td colspan="{len(head)}">No entries yet.</td></tr>'
    return (f'<div class="table-box"><table><caption>{nowrap_days(esc(caption))}</caption><thead><tr>{th}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def with_table(svg: str, caption: str, head: list[str], rows: list[list[str]], numeric: set[int]) -> str:
    """A chart and its numbers in a table under it (open it with the keyboard: a <details>). No chart: the table. In
    print a <details> stays shut, so the table comes once more in a part that only print shows."""
    if not svg:
        return data_table(caption, head, rows, numeric)
    table = data_table(caption, head, rows, numeric)
    return (f'<figure>{svg}<details><summary>The numbers of this chart</summary>{table}</details>'
            f'<div class="print-only">{table}</div></figure>')


def svg_open(label: str, width: int, height: int) -> str:
    return (f'<svg role="img" aria-label="{esc(label)}" viewBox="0 0 {width} {height}" width="100%" '
            f'preserveAspectRatio="xMidYMid meet" xmlns="http://www.w3.org/2000/svg"><title>{esc(label)}</title>')


PAD = 64  # The left gutter of a chart: the values of the axis.
# The patterns of the second series of a chart (WCAG 1.4.1: not by color alone): a hatch over its color. One hidden
# SVG at the top of the page holds them; the charts refer to them by id.
PATTERNS = ('<svg class="defs" width="0" height="0" aria-hidden="true" focusable="false" '
            'xmlns="http://www.w3.org/2000/svg"><defs>'
            + "".join(f'<pattern id="hatch-{c}" width="6" height="6" patternUnits="userSpaceOnUse" '
                      f'patternTransform="rotate(45)"><rect class="{c}" width="6" height="6"/>'
                      '<line class="hatch-line" x1="0" y1="0" x2="0" y2="6"/></pattern>'
                      for c in ("expense", "previous", "spend"))
            + "</defs></svg>")


def tick(value: float) -> str:
    """A value of the axis: whole units with thousands separators ("-1,250")."""
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}".rstrip("0")


def nice_step(span: float, count: int = 4) -> float:
    """A round step for about `count` intervals over the span: 1, 2, 2.5 or 5 times a power of ten."""
    raw = (span or 1.0) / count
    power = 10 ** math.floor(math.log10(raw))
    return next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw - 1e-9)


def nice_range(lo: float, hi: float) -> tuple[float, float, float]:
    """(low, high, step) of an axis: the values on round numbers (0, 2,000, 4,000 ...), the axis a little wider."""
    step = nice_step(hi - lo)
    return math.floor(lo / step + 1e-9) * step, math.ceil(hi / step - 1e-9) * step, step


def _ticks(parts: list[str], lo: float, hi: float, y_of, width: int) -> None:
    """Round values of the axis in the left gutter (nice_range), with a faint grid line."""
    step = nice_step(hi - lo)
    start = math.ceil(lo / step - 1e-9)
    values = [k * step for k in range(start, math.floor(hi / step + 1e-9) + 1)] or [lo]
    for v in values:
        y = y_of(v)
        parts.append(f'<line class="grid" x1="{PAD}" y1="{_f(y)}" x2="{width}" y2="{_f(y)}"/>'
                     f'<text class="tick" x="{PAD - 6}" y="{_f(y + 4)}" text-anchor="end">{esc(tick(v))}</text>')


def bars(label: str, labels: list[str], series: list[tuple[str, list[Decimal], str]]) -> str:
    """Vertical bars, one group per label, one bar per series (name, values, css class). A value below zero is drawn
    from the zero line down. The second series is hatched, in the chart and in its legend."""
    width, height, bottom = 720, 260, 28
    top = 22 if len(series) > 1 else 10  # Room for the legend above the tallest bar.
    values = [v for _, vs, _ in series for v in vs] or [Decimal(0)]
    hi, lo = float(max(max(values), Decimal(0))), float(min(min(values), Decimal(0)))
    if hi != lo:
        lo, hi, _ = nice_range(lo, hi)
    span = (hi - lo) or 1.0
    plot = height - bottom - top

    def y_of(v: float) -> float:
        return top + plot * (hi - v) / span if hi != lo else top + plot  # All zero: the axis at the bottom.

    zero = y_of(0.0)
    group = (width - PAD) / max(len(labels), 1)
    bar = group * 0.8 / max(len(series), 1)
    parts = [svg_open(label, width, height)]
    _ticks(parts, lo, hi, y_of, width)
    parts.append(f'<line class="axis" x1="{PAD}" y1="{_f(zero)}" x2="{width}" y2="{_f(zero)}"/>')

    def kind(j: int, cls: str) -> str:
        return f"{cls} hatched-{cls}" if j == 1 else cls

    for i, text in enumerate(labels):
        x0 = PAD + i * group + group * 0.1
        for j, (_, vs, cls) in enumerate(series):
            v = float(vs[i])
            h = abs(y_of(v) - zero)
            y = zero - h if v >= 0 else zero
            parts.append(f'<rect class="{kind(j, cls)}" x="{_f(x0 + j * bar)}" y="{_f(y)}" width="{_f(bar * 0.92)}" '
                         f'height="{_f(h)}"/>')
        parts.append(f'<text class="tick" x="{_f(PAD + i * group + group / 2)}" y="{height - 8}" '
                     f'text-anchor="middle">{esc(text)}</text>')
    if len(series) > 1:
        parts.append("".join(f'<rect class="{kind(k, cls)}" x="{PAD + k * 140}" y="2" width="12" height="12"/>'
                             f'<text class="tick" x="{PAD + k * 140 + 16}" y="12">{esc(name)}</text>'
                             for k, (name, _, cls) in enumerate(series)))
    parts.append("</svg>")
    return "".join(parts)


def line(label: str, labels: list[str], values: list[Decimal], cls: str = "worth") -> str:
    """A line with a dot for each value. The right side keeps room for the last month name (never cut)."""
    width, height, bottom, top, right = 720, 220, 28, 10, 36
    vals = values or [Decimal(0)]
    hi, lo = float(max(vals)), float(min(vals))
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    lo, hi, _ = nice_range(lo, hi)
    span = hi - lo
    plot = height - bottom - top

    def y_of(v: float) -> float:
        return top + plot * (hi - v) / span

    step = (width - PAD - 8 - right) / max(len(values) - 1, 1)
    pts = [(PAD + 8 + i * step, y_of(float(v))) for i, v in enumerate(values)]
    parts = [svg_open(label, width, height)]
    _ticks(parts, lo, hi, y_of, width)
    parts.append(f'<polyline class="{cls}-line" fill="none" '
                 f'points="{" ".join(f"{_f(x)},{_f(y)}" for x, y in pts)}"/>')
    parts += [f'<circle class="{cls}" cx="{_f(x)}" cy="{_f(y)}" r="3.5"/>' for x, y in pts]
    parts += [f'<text class="tick" x="{_f(x)}" y="{height - 8}" text-anchor="middle">{esc(t)}</text>'
              for (x, _), t in zip(pts, labels, strict=False)]
    parts.append("</svg>")
    return "".join(parts)


def hbars(label: str, items: list[tuple[str, Decimal]], ccy: str) -> str:
    """Horizontal bars, one row per item (a category), the amount at the end. No item: no chart ("")."""
    if not items:
        return ""
    row, width, name_w = 26, 720, 170
    height = len(items) * row + 8
    hi = max([v for _, v in items] + [Decimal(0)]) or Decimal(1)
    room = width - name_w - 120
    parts = [svg_open(label, width, height)]
    for i, (name, v) in enumerate(items):
        y = 4 + i * row
        w = room * max(float(v), 0.0) / float(hi)
        parts.append(f'<text class="tick" x="{name_w - 8}" y="{y + 15}" text-anchor="end">{esc(name[:28])}</text>'
                     f'<rect class="spend" x="{name_w}" y="{y + 3}" width="{_f(w)}" height="{row - 10}"/>'
                     f'<text class="tick" x="{_f(name_w + w + 6)}" y="{y + 15}">{money(amt(v), ccy)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def short_month(text: str) -> str:
    """"2026-03" -> "Mar"."""
    return custom.MONTH_NAMES[int(text[5:7]) - 1]


def section(sid: str, title: str, body: str) -> str:
    return f'<section id="{sid}" aria-labelledby="{sid}-h"><h2 id="{sid}-h">{esc(title)}</h2>{body}</section>'


DAY_IN_WORDS = re.compile(r"\b(?:" + "|".join(custom.MONTH_NAMES) + r") \d{1,2}, \d{4}\b|\b\d{4}-\d{2}-\d{2}\b")


def nowrap_days(html: str) -> str:
    """Escaped text with each day ("Dec 17, 2026", "2026-12-17") in a span that does not wrap: a date never breaks
    over two lines."""
    return DAY_IN_WORDS.sub(lambda m: f'<span class="date">{m.group()}</span>', html)


def card(term: str, value: str, note: str = "") -> str:
    """A number card: the term, the value (escaped already), a note. A day in the value or the note does not wrap."""
    return (f'<div class="card"><dt>{esc(term)}</dt><dd class="big">{nowrap_days(value)}</dd>'
            + (f'<dd class="muted">{nowrap_days(esc(note))}</dd>' if note else "") + "</div>")


PERIOD_WORDS = {"locked": "locked", "closed": "closed", "open": "open"}


def render_periods(d: dict) -> str:
    """The strip of the years of the book (locked, closed, open), and a draft note when a line waits: those numbers
    can still change. An open year alone is the normal state of the books: no note."""
    periods = d.get("periods") or []
    if not periods:
        return ""
    badges = "".join(f'<li class="period {esc(p["status"])}"><strong>{esc(p["period"])}</strong> '
                     f'{esc(PERIOD_WORDS[p["status"]])}{(" — " + esc(p["note"])) if p["note"] else ""}</li>'
                     for p in periods)
    draft = ""
    if d.get("draft"):
        why = []
        if d["waiting"]["count"]:
            why.append(custom.plural(d["waiting"]["count"], "line is", "lines are") + " not sorted yet")
        draft = (f'<p class="draft"><strong>Draft:</strong> these numbers can still change '
                 f"({esc(', '.join(why))}).</p>")
    return f'<div class="periods"><h3>Periods</h3><ul class="strip">{badges}</ul>{draft}</div>'


def render_overview(d: dict) -> str:
    o, ccy = d["overview"], d["currency"]
    if d["empty"]:
        return section("overview", "Your month", (
            '<div class="card onboard"><p><strong>No transactions yet.</strong> Your books are set up and ready.</p>'
            "<p>Import your first bank or card statement: ask Claude to “import my statement” (or run "
            "<code>bookbot pipeline.execute</code>). Then run <code>bookbot view</code> again to see your month, "
            "your spending and your net worth here.</p></div>"))
    rate = f"{o['savings_rate']}%" if o["savings_rate"] else "—"
    so_far = " so far" if o.get("partial") else ""
    waiting = o["waiting_count"]
    taxes = Decimal(o["taxes"])
    out_note = f"taxes {custom.money(taxes, ccy)} of it" if taxes else o["month_label"] + so_far
    unsorted = unsorted_words(o["unsorted_in"], o["unsorted_out"], ccy)
    cards = [card("Money in", money(o["sorted_in"], ccy), o["month_label"] + so_far),
             card("Money out", money(o["sorted_out"], ccy), out_note),
             *([card("Not sorted yet", esc(unsorted), "not in money in or out: see Needs you")] if unsorted else []),
             card("What's left", money(o["left"], ccy), f"savings rate {rate}{so_far}"
                  + (", with what is not sorted yet" if unsorted else "")),
             card("Net worth", money(o["net_worth"], ccy), f"on {day_words(o['as_of'])}"),
             card("Waiting for a decision", f'<span class="badge{" calm" if not waiting else ""}">{waiting}</span>',
                  "see Needs you" if waiting else "nothing waits"),
             card("Latest entry", esc(day_words(o["latest_entry"])))]
    if taxes:
        cards.insert(2, card("Taxes", money(o["taxes"], ccy), o["month_label"] + so_far))
    return section("overview", "Your month",
                   f'<p class="muted">{esc(o["month_label"])}: the month of the newest entry'
                   f'{" (not over yet)" if so_far else ""}.</p>'
                   f'<dl class="cards">{"".join(cards)}</dl>' + render_periods(d))


def day_words(iso: str) -> str:
    """"2026-12-05" -> "Dec 5, 2026"."""
    day = dt.date.fromisoformat(iso)
    return f"{custom.MONTH_NAMES[day.month - 1]} {day.day}, {day.year}"


def unsorted_words(money_in: str, money_out: str, ccy: str) -> str:
    """What is not sorted yet, in words: "$46.18 out", "$120.00 in", both, or "" for none."""
    parts = [f"{custom.money(Decimal(v), ccy)} {word}" for v, word in ((money_in, "in"), (money_out, "out"))
             if Decimal(v)]
    return ", ".join(parts)


def sort_them(d: dict) -> str:
    """How to sort the waiting lines: /books-review when that skill is in the books folder, else plain words."""
    if d.get("review_skill"):
        return "Open Claude and run <code>/books-review</code> to sort them safely: nothing changes until you say yes."
    return "Ask Claude to help you sort them (nothing changes until you say yes), or open them in Fava."


def waiting_amount(item: dict) -> str:
    """The amount of a waiting line in plain words, from the bank or card side: money out is "spent", money in
    "came in" ("$9.99 spent", "$25.00 came in")."""
    try:
        value = Decimal(item["amount"])
    except (ArithmeticError, ValueError):
        return f"{item['amount']} {item['currency']}".strip()
    words = custom.money(abs(value), item["currency"]) if item["currency"] else str(abs(value))
    return f"{words} spent" if value < 0 else f"{words} came in"


def render_waiting(d: dict) -> str:
    w = d["waiting"]
    if not w["count"]:
        done = "" if d["empty"] else " Well done."
        return section("needs-you", "Needs you", f'<p class="ok">Nothing waits for a decision.{done}</p>')
    labels = plain_accounts(sorted({i["account"] for i in w["items"]}))
    rows = [[i["date"], i["payee"] or i["narration"] or "(no name)", waiting_amount(i), labels.get(i["account"], ""),
             i["category_hint"] or "—"] for i in w["items"]]
    more = (f'<p class="muted">The first {len(w["items"])} of {w["count"]} are shown.</p>'
            if w["count"] > len(w["items"]) else "")
    return section("needs-you", "Needs you", (
        f"<p>{esc(custom.plural(w['count'], 'line is', 'lines are'))} not sorted into a category yet. "
        f"{sort_them(d)}</p>"
        + data_table("Lines to sort", ["Date", "Who", "Amount", "Paid with", "The bank's category"],
                     rows, {2}) + more))


def render_spending(d: dict) -> str:
    if d["empty"]:
        return section("spending", "Spending and income", '<p class="muted">No entries yet.</p>')
    s, ccy = d["spending"], d["currency"]
    months = s["months"]
    def apart(key: str, m: str) -> Decimal:  # Money in or out of the month, less what is not sorted yet.
        return Decimal(s["income" if key == "in" else "expenses"][m]) - Decimal(s[f"unsorted_{key}"][m])

    unsorted = {m: unsorted_words(s["unsorted_in"][m], s["unsorted_out"][m], ccy) for m in months}
    head, numeric = ["Month", "Income", "Expenses"], {1, 2}
    if any(unsorted.values()):
        head, numeric = [*head, "Not sorted yet"], {1, 2, 3}
    chart = with_table(
        bars(f"Bar chart: income and expenses by month, {s['window']}. The numbers are in the table below.",
             [short_month(m) for m in months], [("Income", [apart("in", m) for m in months], "income"),
                                                ("Expenses", [apart("out", m) for m in months], "expense")]),
        f"Income and expenses by month ({ccy})", head,
        [[month_label(m), cash(amt(apart("in", m)), ccy), cash(amt(apart("out", m)), ccy),
          *([unsorted[m] or "—"] if len(head) > 3 else [])] for m in months], numeric)
    shown = [c for c in s["categories"] if c["category"] != "Uncategorized"]
    waiting = sum((Decimal(c["total"]) for c in s["categories"] if c["category"] == "Uncategorized"), Decimal(0))
    cats = [(plain_words(c["category"]), Decimal(c["total"])) for c in shown]
    breakdown = with_table(
        hbars(f"Horizontal bar chart: spending by category, {s['window']}. The numbers are in the table below.",
              cats, ccy),
        f"Spending by category ({ccy})", ["Category", "Total"],
        [[name, cash(amt(v), ccy)] for name, v in cats]
        + [["All sorted spending", cash(amt(Decimal(s["spending_total"]) - waiting), ccy)]], {1})
    taxes = Decimal(s["taxes_total"])
    words = "Spending is every expense except taxes" + (
        f" ({money(s['taxes_total'], ccy)} of taxes in these months)" if taxes else "") + "."
    if waiting:
        words += f" Not sorted yet: {money(amt(waiting), ccy)}, not in these numbers until you sort it."
    payees = s["payees"]
    labels = plain_accounts(sorted({a for g in payees for a in g["accounts"]}))
    top = data_table(f"Where the most money went, {s['window']} (taxes apart)",
                     ["Payee", "Times", "Category", "Total"],
                     [[g["payee"], f"{g['count']}×" if g["count"] > 1 else "once",
                       ", ".join(labels[a] for a in g["accounts"][:2]) + (", ..." if len(g["accounts"]) > 2 else ""),
                       cash(g["total"], ccy)] for g in payees], {1, 3})
    note = ""
    if s["unpriced_count"]:
        note = f'<p class="note">{esc(custom.unpriced_note(s["unpriced_count"], s["unpriced_currencies"], ccy))}.</p>'
    return section("spending", "Spending and income", (
        f'<h3>Income and expenses, {esc(s["window"])}</h3>{chart}'
        f'<h3>Spending by category</h3><p class="muted">{words}</p>{breakdown}'
        f"<h3>Largest expenses</h3>{top}{note}"))


def render_worth(d: dict) -> str:
    if d["empty"]:
        return section("worth", "Cash, cards and net worth", '<p class="muted">No entries yet.</p>')
    w, ccy = d["worth"], d["currency"]
    labels = plain_accounts([a["account"] for a in [*w["assets"], *w["liabilities"]]
                             if a["account"] != export.ROUNDING] + list(w.get("no_start", [])))
    labels[export.ROUNDING] = "Rounding (cents)"

    def shown(a: dict) -> str:
        return "no price" if a["balance"] == export.NOT_PRICED else cash(a["balance"], ccy)

    def owed(a: dict) -> list[str]:  # A card with a credit is money in your favor, as a positive amount.
        if export.PLAIN_NUMBER.fullmatch(str(a["balance"])) and Decimal(a["balance"]) < 0:
            return ["In your favor", labels[a["account"]].replace(" (what you owe)", ""),
                    cash(amt(-Decimal(a["balance"])), ccy)]
        return ["You owe", labels[a["account"]], shown(a)]

    rows = [["You have", labels[a["account"]], shown(a)] for a in w["assets"]] + [owed(a) for a in w["liabilities"]]
    table = data_table(f"Balances on {day_words(w['as_of'])}", ["Kind", "Account", "Balance"], rows, {2})
    owe = Decimal(w["liabilities_total"])
    totals = (f'<dl class="cards">{card("Assets", money(w["assets_total"], ccy))}'
              + (card("Liabilities", money(w["liabilities_total"], ccy), "what you owe") if owe >= 0 else
                 card("In your favor", money(amt(-owe), ccy), "your cards and loans owe you this"))
              + f'{card("Net worth", money(w["net_worth"], ccy), "assets less liabilities")}</dl>')
    trend = w["trend"]
    chart = with_table(
        line(f"Line chart: net worth at the end of each month, {trend[0]['month']} to {trend[-1]['month']}. The "
             "numbers are in the table below.", [short_month(t["month"]) for t in trend],
             [Decimal(t["net_worth"]) for t in trend]),
        f"Net worth by month ({ccy})", ["Month", "Net worth"],
        [[month_label(t["month"]), cash(t["net_worth"], ccy)] for t in trend], {1})
    if w.get("unpriced_months"):
        chart += (f'<p class="note">{esc(custom.plural(w["unpriced_months"], "month", "months"))} of this chart had '
                  f"holdings with no price in {esc(ccy)} ({esc(', '.join(w['unpriced_trend_currencies']))}): they are "
                  "left out of net worth in those months, so a rise or a dip there can be a missing price, not money "
                  "gained or lost. Add a price entry to count them.</p>")
    unpriced = ""
    if w.get("no_start"):
        names = ", ".join(labels.get(a, plain_account(a)) for a in w["no_start"])
        unpriced += (f'<p class="note" role="note">No starting balance in the books for: {esc(names)}. Net worth '
                     "counts them from their first line, so it leaves out what they held before. Ask Claude to add "
                     "the starting balance (the balance on the day before the first line).</p>")
    at_cost = [labels[a["account"]] for a in [*w["assets"], *w["liabilities"]] if a.get("valuation") == export.AT_COST]
    if at_cost:
        unpriced += (f'<p class="note" role="note">Valued at cost (no market price): {esc(", ".join(at_cost))}. Add '
                     "a price entry to show their market value.</p>")
    if w["unpriced_holdings"]:
        items = "".join(f"<li>{esc(h['units'])} {esc(h['commodity'])} in {esc(h['account'])}</li>"
                        for h in w["unpriced_holdings"])
        unpriced += (f'<div class="note" role="note"><h3>Not counted: no price in {esc(ccy)}</h3><p>These holdings '
                    f"have no price, so they are not in the totals. Add a price entry to count them.</p>"
                    f"<ul>{items}</ul></div>")
    return section("worth", "Cash, cards and net worth",
                   totals + unpriced + f"<h3>Each account</h3>{table}<h3>Net worth by month</h3>{chart}")


def render_panel(p: dict, ccy: str, first_year: int | None = None) -> str:
    """One panel of a custom page. first_year: the year of the first entry of the book (a year on year panel with no
    entry last year says "No <year> data", never a comparison with 0)."""
    kind, title = p["kind"], p["title"]
    head = f'<h4>{esc(title)}</h4><p class="muted">{esc(p["window"])}</p>'
    if kind == "kpi_total":
        body = (f'<p class="big">{money(p["total"], ccy)}</p>'
                f'<p class="muted">{esc(custom.plural(p["count"], "entry", "entries"))}</p>')
    elif kind == "monthly_trend":
        labels = [pt["label"] for pt in p["points"]]
        values = [Decimal(pt["value"]) for pt in p["points"]]
        label = f"{'Line' if p['chart'] == 'line' else 'Bar'} chart: {title}, {p['window']}."
        svg = (line(label, [short_month(x) for x in labels], values, "spend") if p["chart"] == "line"
               else bars(label, [short_month(x) for x in labels], [(title, values, "spend")]))
        body = with_table(svg, f"{title} ({ccy})", ["Month", "Amount"],
                          [[month_label(pt["label"]), cash(pt["value"], ccy)] for pt in p["points"]], {1})
        body += f'<p class="muted">Total {money(p["total"], ccy)}</p>'
    elif kind == "category_breakdown":
        items = [(pt["label"], Decimal(pt["value"])) for pt in p["points"]]
        body = with_table(hbars(f"Horizontal bar chart: {title}, {p['window']}.", items, ccy), f"{title} ({ccy})",
                          ["Category", "Amount"], [[pt["label"], cash(pt["value"], ccy)] for pt in p["points"]],
                          {1})
    elif kind == "yoy_comparison":
        labels = [custom.MONTH_NAMES[int(pt["label"]) - 1] for pt in p["points"]]
        this = [Decimal(pt["value"]) for pt in p["points"]]
        last = [Decimal(pt["previous"] or "0") for pt in p["points"]]
        found = re.search(r"(\d{4}) against \d{4}", p["window"])
        year = int(found.group(1)) if found else None
        no_last = year is not None and (first_year is None or first_year >= year)
        none = f"No {year - 1} data" if year is not None else "No data"
        series = [("This year", this, "spend")] + ([] if no_last else [("Last year", last, "previous")])
        body = with_table(bars(f"{'Bar' if no_last else 'Grouped bar'} chart: {title}, {p['window']}.", labels,
                               series),
                          f"{title} ({ccy})", ["Month", "This year", "Last year"],
                          [[labels[i], cash(p["points"][i]["value"], ccy),
                            none if no_last else cash(p["points"][i]["previous"], ccy)]
                           for i in range(len(labels))], {1, 2})
        body += (f'<p class="muted">This year {money(p["total"], ccy)}; ' + (
            f"{esc(none)} to compare with.</p>" if no_last else
            f'the same months of last year {money(p["previous_total"] or "0", ccy)}</p>'))
    else:  # top_expenses
        names = plain_accounts(sorted({r["account"] for r in p["rows"]}))
        body = data_table(title, ["Date", "Payee", "Category", "Amount"],
                          [[r["date"], r["payee"], names[r["account"]], cash(r["value"], ccy)]
                           for r in p["rows"]], {3})
    if p["unpriced_count"]:
        body += f'<p class="note">{esc(custom.unpriced_note(p["unpriced_count"], p["unpriced_currencies"], ccy))}</p>'
    return f'<div class="panel {esc(p["width"])}">{head}{body}</div>'


def render_custom(d: dict) -> str:
    pages = d["custom_pages"]
    if not pages:
        return section("custom", "Your custom dashboards", (
            '<p class="muted">No custom page yet. Ask Claude to build one with you (“make me a dashboard page for '
            "travel”): it saves a closed, data-only page in custom-dashboards.yaml, and it shows here.</p>"))
    first_year = int(d["first_month"][:4]) if d.get("first_month") else None
    body = "".join(f'<h3 id="page-{esc(p["id"])}">{esc(p["name"])}</h3><div class="panels">'
                   + "".join(render_panel(x, d["currency"], first_year) for x in p["panels"]) + "</div>"
                   for p in pages)
    return section("custom", "Your custom dashboards", body)


HASH = re.compile(r"\b[0-9a-f]{7,40}\b")


def plain_subject(subject: str) -> str:
    """A commit subject in plain words: "bookbot review.decide: 3 waiting lines decided" is "3 waiting lines
    decided", and a commit hash in it ("Revert ... abc1234") goes."""
    text = re.sub(r"^bookbot [a-z]+\.[a-z_]+: ", "", subject)
    text = HASH.sub("", text).replace(" ()", "")
    text = " ".join(text.split())
    return (text[:1].upper() + text[1:]) if text else subject


def render_history(d: dict) -> str:
    h = d["history"]
    if h is None:
        return ""
    if not h:
        return section("history", "Recent history", '<p class="muted">No change is saved yet.</p>')
    items = "".join(f'<li><span class="muted date">{esc(c["date"])}</span> {esc(plain_subject(c["subject"]))} '
                    f'<span class="muted">({esc(custom.plural(c["files"], "file", "files"))} changed)</span></li>'
                    for c in h)
    return section("history", "Recent history", f"<ol class=\"history\">{items}</ol>")


CSS = """
:root { color-scheme: light dark; --fg: #1b1b1b; --bg: #ffffff; --panel: #f5f6f7; --muted: #4d4d4d; --line: #c9c9c9;
  --income: #1f6f43; --expense: #a8381c; --spend: #2a5d9f; --previous: #8a8a8a; --worth: #5b3a99;
  --note: #6b4400; --notebg: #fff4e0; --ok: #1f6f43; --badge: #a8381c; --link: #1a4f9c; }
@media (prefers-color-scheme: dark) { :root { --fg: #ececec; --bg: #121212; --panel: #1e1f21; --muted: #c2c2c2;
  --line: #4a4a4a; --income: #6fd49a; --expense: #ff9a7a; --spend: #8ab8ff; --previous: #9a9a9a; --worth: #c6a8ff;
  --note: #ffd08a; --notebg: #3a2a10; --ok: #6fd49a; --badge: #ff9a7a; --link: #9cc2ff; } }
* { box-sizing: border-box; }
body { font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--fg);
  background: var(--bg); margin: 0; }
a { color: var(--link); }
.skip { position: absolute; left: -9999px; top: 0; background: var(--bg); padding: .5rem 1rem; z-index: 2; }
.skip:focus { left: 1rem; outline: 3px solid var(--link); }
header, main, footer, nav { max-width: 1040px; margin: 0 auto; padding: 0 1.25rem; }
main, section, figure, .panel, .card { min-width: 0; } h1, h2, h3 { overflow-wrap: anywhere; }
header { padding-top: 1.5rem; } h1 { font-size: 1.7rem; margin: 0 0 .25rem; }
nav ul { display: flex; flex-wrap: wrap; gap: .25rem 1rem; list-style: none; padding: 0; margin: .75rem 0; }
section { border-top: 1px solid var(--line); padding: .5rem 0 1.5rem; }
h2 { font-size: 1.35rem; } h3 { font-size: 1.1rem; margin-top: 1.5rem; } h4 { font-size: 1rem; margin: 0; }
.muted { color: var(--muted); } .ok { color: var(--ok); font-weight: 600; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: .75rem; margin: 0; }
.card { background: var(--panel); border-radius: 10px; padding: .75rem 1rem; }
.card dt { font-weight: 600; } .card dd { margin: 0; } .big { font-size: 1.5rem; font-weight: 700; margin: .1rem 0; }
.badge { display: inline-block; min-width: 2rem; text-align: center; border-radius: 999px; padding: 0 .6rem;
  border: 2px solid var(--badge); color: var(--badge); } .badge.calm { border-color: var(--ok); color: var(--ok); }
.onboard { max-width: 42rem; }
.note { background: var(--notebg); color: var(--note); border-radius: 8px; padding: .5rem .9rem; }
.note h3 { margin-top: .25rem; }
table { border-collapse: collapse; width: 100%; margin: .5rem 0; font-variant-numeric: tabular-nums; }
caption { text-align: left; font-weight: 600; padding: .25rem 0; }
th, td { border-bottom: 1px solid var(--line); padding: .3rem .5rem; text-align: left; vertical-align: top; }
.num, .date { white-space: nowrap; } .num { text-align: right; }
.table-box { overflow-x: auto; max-width: 100%; } .print-only { display: none; }
figure { margin: .5rem 0 1rem; } details { margin-top: .25rem; } summary { cursor: pointer; color: var(--link); }
.panels { display: grid; grid-template-columns: repeat(6, 1fr); gap: .75rem; }
.panel { background: var(--panel); border-radius: 10px; padding: .75rem 1rem; grid-column: span 3; min-width: 0; }
.panel.full { grid-column: span 6; } .panel.third { grid-column: span 2; }
@media (max-width: 720px) { .panel, .panel.full, .panel.third { grid-column: span 6; } }
svg { display: block; max-width: 100%; height: auto; }
svg .axis { stroke: var(--line); } svg .tick { fill: var(--fg); font-size: 12px; }
svg .income { fill: var(--income); } svg .expense { fill: var(--expense); } svg .spend { fill: var(--spend); }
svg .previous { fill: var(--previous); } svg .worth { fill: var(--worth); }
svg .worth-line { stroke: var(--worth); stroke-width: 2.5; }
svg .spend-line { stroke: var(--spend); stroke-width: 2.5; }
svg .grid { stroke: var(--line); stroke-dasharray: 2 4; }
svg .hatch-line { stroke: var(--bg); stroke-width: 2.5; }
svg .hatched-expense { fill: url(#hatch-expense); stroke: var(--expense); stroke-width: 1.5; }
svg .hatched-previous { fill: url(#hatch-previous); stroke: var(--previous); stroke-width: 1.5; }
svg .hatched-spend { fill: url(#hatch-spend); stroke: var(--spend); stroke-width: 1.5; }
svg.defs { position: absolute; width: 0; height: 0; overflow: hidden; }
.history { padding-left: 1.25rem; }
.periods h3 { margin-bottom: .25rem; } .strip { display: flex; flex-wrap: wrap; gap: .4rem; list-style: none;
  padding: 0; margin: .25rem 0; } .period { border: 2px solid var(--line); border-radius: 999px; padding: 0 .7rem; }
.period.locked { border-color: var(--ok); color: var(--ok); } .period.open { border-color: var(--badge); }
.draft { background: var(--notebg); color: var(--note); border-radius: 8px; padding: .4rem .9rem; }
footer { padding: 1rem 1.25rem 2rem; }
@media print { :root { color-scheme: light; --fg: #111111; --bg: #ffffff; --panel: #ffffff; --muted: #444444;
  --line: #888888; --income: #1f6f43; --expense: #a8381c; --spend: #2a5d9f; --previous: #6e6e6e; --worth: #5b3a99;
  --note: #111111; --notebg: #ffffff; --ok: #1f6f43; --badge: #a8381c; --link: #111111; }
  nav, .skip, details { display: none; } .print-only { display: block; }
  body { font-size: 11pt; color: var(--fg); background: var(--bg); }
  .table-box { overflow: visible; } svg, tr, .card, .note, .draft { break-inside: avoid; }
  h2, h3, caption { break-after: avoid; } .card, .panel, .note { border: 1px solid #888888; } }
"""

SECTIONS = (("overview", "Your month"), ("needs-you", "Needs you"), ("spending", "Spending and income"),
            ("worth", "Cash, cards and net worth"), ("custom", "Your custom dashboards"), ("history", "Recent history"))


def render_html(d: dict) -> str:
    """The page, from view_data(): no script, nothing from the network, every text escaped."""
    parts = [render_overview(d), render_waiting(d), render_spending(d), render_worth(d), render_custom(d),
             render_history(d)]
    shown = [(sid, name) for sid, name in SECTIONS if sid != "history" or d["history"] is not None]
    nav = "".join(f'<li><a href="#{sid}">{esc(name)}</a></li>' for sid, name in shown)
    warn = ("".join(f'<p class="note" role="note">{esc(w)}</p>' for w in d["warnings"]) if d["warnings"] else "")
    when = d.get("overview", {}).get("as_of", "")
    patterns = PATTERNS if any("hatched-" in x for x in parts) else ""  # Only when a chart uses them.
    body = (patterns + '<a class="skip" href="#main">Skip to content</a>'
            f'<header><h1>{esc(d["title"])}</h1><p class="muted">Book {esc(d["book"])}, in {esc(d["currency"])}'
            + (f", up to {nowrap_days(esc(when))}" if when else "") + f". {NOTE_HTML}</p></header>"
            f'<nav aria-label="Sections"><ul>{nav}</ul></nav>'
            f'<main id="main" tabindex="-1">{warn}{"".join(parts)}</main>'
            '<footer class="muted"><p>Made by <code>bookbot view</code> from your plain-text books. This page does '
            "not update by itself: run <code>bookbot view</code> again for the newest numbers.</p></footer>")
    return export.page(f"{d['title']}: your books", CSS, body)


# bookbot view


def check_out(out: Path, books) -> Path:
    """The file to write, checked: an .html file, not a link, not a folder, and in a folder that bookbot export would
    take too (export.placement_problem: not .git, not a hidden folder of the repo but the state folder, not the folder
    of a ledger or of a main file). The books folder itself is fine for one page."""
    out = out.expanduser()
    if out.suffix.lower() not in (".html", ".htm"):
        raise OpError(f"--out is an .html file, not {out}")
    why = export.placement_problem(out.parent, books, allow_root=True, allow_hidden=(books.names.lock_dir,))
    if why:
        raise OpError(f"--out cannot be there: {why}")
    if out.is_symlink():
        raise OpError(f"{out} is a link: refused (move it away first)")
    if out.exists() and not out.is_file():
        raise OpError(f"{out} is not a file")
    return out


def default_out(books, book_id: str) -> Path:
    from bookbot.generated import ignored_folder

    return ignored_folder(books.root / books.names.lock_dir) / f"bookbot-view-{book_id}.html"


def main(argv: list[str] | None = None, *, opener: Callable[[str], object] = webbrowser.open) -> int:
    """`bookbot view`. opener: for a test."""
    ap = argparse.ArgumentParser(prog="bookbot view", allow_abbrev=False,
                                 description="Write a read-only page of the books (one HTML file, no server, no "
                                             "script) and open it in the browser.")
    ap.add_argument("--book", default="", help=BOOK_HELP)
    ap.add_argument("--out", default=None, help="the HTML file to write (default: .ingest/bookbot-view-<book>.html "
                                                "in the books folder, which git ignores)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--root", default=None, help=ROOT_HELP)
    ap.add_argument("--json", action="store_true", help="one JSON line")
    args = ap.parse_args(argv)
    from bookbot.config import ConfigError

    try:
        books = core.load_books(args.root)
        d = view_data(books.root, args.book)
        out = check_out(Path(args.out), books) if args.out else default_out(books, d["book"])
        export.write_private(out, render_html(d))
    except (OpError, ConfigError, FileNotFoundError, OSError) as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else f"bookbot view: {e}",
              file=sys.stdout if args.json else sys.stderr)
        return 2
    path = out.resolve()
    opened = False
    if not args.no_browser:
        try:
            opened = bool(opener(path.as_uri()))
        except webbrowser.Error:
            opened = False
    lines = [f"Wrote a page of your books ({d['book']}) to {path}"]
    lines.append("Opening it in your browser." if opened else "Open that file in your browser.")
    lines.append(NOTE)
    if d["waiting"]["count"]:
        lines.append(f"{custom.plural(d['waiting']['count'], 'line waits', 'lines wait')} for a decision: "
                     + ("run /books-review in Claude." if d.get("review_skill") else "ask Claude to help you sort "
                        "them."))
    message = "\n".join(lines)
    if args.json:
        print(json.dumps({"ok": True, "book": d["book"], "file": str(path), "opened": opened,
                          "waiting": d["waiting"]["count"], "message": message}, sort_keys=True))
    else:
        print(message)
    return 0

