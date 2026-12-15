"""The golden oracle: bookbot's numbers against beanquery's, to the cent, on an invented household corpus.

tests/fixtures/corpus/ (see its README) has two years of a household: salary, rent, a card paid each month, split
transactions, lines that wait, euros with prices, pounds with no price, an index fund with prices and a stock with
none, a closed month, tags for a CPA, and custom dashboard pages with each of the five panel kinds. The fixture locks
2025 in a copy (periods.lock), as the owner would.

beanquery is an independent query engine (BQL). Each test asks it the question in SQL and wants the same answer from
bookbot.dashboards.custom.evaluate_page(), bookbot.export (export.summary) and bookbot.view.view_data().
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import beanquery.query as beanquery  # Installed with bookbot-ledger[fava] (the dev group): never a silent skip.
import pytest
from beancount import loader

from bookbot import checks, export, ops
from bookbot.catalog import load_operations
from bookbot.dashboards import custom
from bookbot.edit import core
from bookbot.testing import copy_repo

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "corpus"
USD = "USD"
CREDIT = ("Income", "Liabilities", "Equity")


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    root = copy_repo(CORPUS, tmp_path_factory.mktemp("golden") / "books")
    (root / ".git").mkdir()  # The search for books.yaml stops here (and it is no git repo: no history part).
    load_operations(root)
    lock(root, "2025", "2026-02-01")
    lock(root, "2026-02", "2026-03-05")  # A fingerprinted month lock; 2026-01 stays a period-close marker only.
    return root


def lock(root: Path, period: str, on: str) -> dict:
    out = ops.run("periods.lock", {"root": str(root), "book": "household", "period": period,
                                   "reason": "Return filed", "on": on, "dry_run": False})
    assert out["written"]
    # Then the snapshot, as the lock says: it seals the prices of the closed periods (a locked period whose amounts
    # a price converted is "verified" only then).
    assert ops.run("snapshot.write", {"root": str(root), "first": True, "dry_run": False})["ok"]
    return out


def is_taxes(account: str) -> bool:
    return account == "Expenses:Taxes" or account.startswith("Expenses:Taxes:")


@pytest.fixture(scope="module")
def ledger(corpus):
    entries, errors, options = loader.load_file(str(corpus / "books/household/main.beancount"))
    assert not errors
    return entries, options


def bql(ledger, query: str) -> list[tuple]:
    entries, options = ledger
    _, rows = beanquery.run_query(entries, options, query)
    return rows


def usd_of(value) -> Decimal:
    """The USD number of an Inventory or an Amount (0 when it has none)."""
    if value is None:
        return Decimal(0)
    if hasattr(value, "get_currency_units"):
        return value.get_currency_units(USD).number
    return value.number if value.currency == USD else Decimal(0)


def others_of(value) -> list:
    """The positions of an Inventory, or the Amount, that are not USD (unpriced)."""
    if value is None:
        return []
    if hasattr(value, "get_currency_units"):
        return [p.units for p in value if p.units.currency != USD]
    return [value] if value.currency != USD else []


def sign(account: str) -> Decimal:
    return Decimal(-1) if account.split(":", 1)[0] in CREDIT else Decimal(1)


def D(text: str) -> Decimal:
    return Decimal(text)


# A lot with no market price but a cost in USD counts at its cost (bookbot.export.value_of, Iteration 10): beanquery's
# convert() leaves it in its own commodity. The corpus has one: 5 HOOL {100.00 USD}, bought on 2026-02-10.
COST = {("Assets:Invest:Brokerage", "HOOL"): D("100.00")}


def at_cost(account: str, value) -> Decimal:
    return sum((o.number * COST[(account, o.currency)] for o in others_of(value) if (account, o.currency) in COST),
               Decimal(0))


def unpriced_of(account: str, value) -> list:
    return [o for o in others_of(value) if (account, o.currency) not in COST]


def posting_rows(ledger, where: str) -> list[tuple]:
    """(date, payee or narration, account, converted Amount, tags) for each posting the WHERE takes."""
    return bql(ledger, "SELECT date, payee, narration, account, convert(position, 'USD', date), tags "
                       f"WHERE {where}")


# check.all


def test_check_all_is_clean_on_the_corpus(corpus):
    out = ops.run("check.all", {"root": str(corpus), "commands": False})
    assert out["ok"], [r for r in out["results"] if not r["ok"]]
    rows = {r["check"]: r for r in out["results"]}
    assert rows["locks"]["ok"] and rows["locks"]["detail"] == "2 locks hold"  # The year 2025 and the month 2026-02.


def test_the_month_lock_is_fingerprinted_and_holds(corpus, ledger):
    entries, options = ledger
    assert ("month", "2026-02", True) in checks.lock_results(entries, options)
    assert ("year", "2025", True) in checks.lock_results(entries, options)
    assert (corpus / "books/household/ledger/locks/2026-02.txt").is_file()
    listed = ops.run("periods.list", {"root": str(corpus)})
    assert {(r["period"], r["holds"]) for r in listed["locks"]} >= {("2025", True), ("2026-02", True)}


def test_the_corpus_has_what_it_promises(ledger):
    """The scenarios are there, or the oracle tests prove less than they say."""
    entries, _ = ledger
    txns = [e for e in entries if hasattr(e, "postings")]
    assert {e.date.year for e in txns} == {2025, 2026}
    assert any(len([p for p in e.postings if p.account.startswith("Expenses")]) == 2 for e in txns)  # A split.
    assert any(e.flag == "!" for e in txns) and any(p.account == "Expenses:Uncategorized" for e in txns
                                                    for p in e.postings)
    assert any(p.account.startswith("Expenses:") and p.units.number < 0 for e in txns for p in e.postings)  # Refund.
    assert sum(1 for e in entries if type(e).__name__ == "Balance") >= 3  # Balance assertions (they hold: no error).
    currencies = {p.units.currency for e in txns for p in e.postings}
    assert {"EUR", "GBP", "VTI", "HOOL", "USD"} <= currencies
    assert {"medical", "charity", "tax-deductible"} <= {t for e in txns for t in e.tags}
    kinds = {p.kind for page in custom.load_spec(CORPUS / "books/household/custom-dashboards.yaml",
                                                 CORPUS).pages for p in page.panels}
    assert kinds == set(custom.KINDS)


# The custom dashboards


def _panels(corpus):
    books = core.load_books(str(corpus))
    led = core.load_ledger(books, "household")
    spec = custom.load_spec(custom.spec_file(led), led.root)
    return {p.title: (p, r) for page in spec.pages
            for p, r in zip(page.panels, custom.evaluate_page(page, led.entries, USD), strict=True)}


def test_kpi_totals_agree_with_beanquery(corpus, ledger):
    panels = _panels(corpus)
    # Spending this year (ytd, all Expenses): 2026-01 to 2026-12.
    rows = posting_rows(ledger, "account ~ '^Expenses:' AND date >= 2026-01-01 AND date <= 2026-12-31")
    want = sum((usd_of(r[4]) for r in rows), Decimal(0))
    priced = [r for r in rows if not others_of(r[4])]
    _, res = panels["Spending this year"]
    assert D(res.total) == want and res.count == len(priced)
    assert res.unpriced_count == len(rows) - len(priced) == 1 and res.unpriced_currencies == ["GBP"]
    # Medical, all time, with the tag.
    rows = posting_rows(ledger, "account ~ '^Expenses:Medical' AND 'medical' IN tags")
    assert D(panels["Medical, all time"][1].total) == sum((usd_of(r[4]) for r in rows), Decimal(0)) == D("731.00")
    # Target this year (a payee filter, any case).
    rows = posting_rows(ledger, "account ~ '^Expenses:' AND year = 2026 AND payee ~ '(?i)target'")
    assert D(panels["Target this year"][1].total) == sum((usd_of(r[4]) for r in rows), Decimal(0))
    assert panels["Target this year"][1].count == len(rows) == 10  # Five split lines, two legs each.
    # Income this year: natural sign.
    rows = posting_rows(ledger, "account ~ '^Income:' AND year = 2026")
    assert D(panels["Income this year"][1].total) == -sum((usd_of(r[4]) for r in rows), Decimal(0))


def test_monthly_trend_agrees_with_beanquery(corpus, ledger):
    _, res = _panels(corpus)["Groceries by month"]
    got = {pt.label: D(pt.value) for pt in res.points}
    rows = bql(ledger, "SELECT year, month, sum(convert(position, 'USD', date)) WHERE account ~ "
                       "'^Expenses:Food:Groceries' AND date >= 2026-01-01 AND date <= 2026-12-31 GROUP BY year, month")
    want = {f"{y:04d}-{m:02d}": usd_of(v) for y, m, v in rows}
    assert list(got) == [f"2026-{m:02d}" for m in range(1, 13)]
    assert got == {k: want.get(k, Decimal(0)) for k in got}
    assert D(res.total) == sum(want.values(), Decimal(0))


def test_category_breakdown_agrees_with_beanquery(corpus, ledger):
    _, res = _panels(corpus)["Food and home"]
    rows = bql(ledger, "SELECT account, sum(convert(position, 'USD', date)) WHERE account ~ '^Expenses:(Food|Home)' "
                       "AND date >= 2026-01-01 AND date <= 2026-12-31 GROUP BY account")
    want: dict[str, Decimal] = {}
    for account, inv in rows:
        cat = account.split(":")[2]  # The next part below Expenses:Food or Expenses:Home.
        want[cat] = want.get(cat, Decimal(0)) + usd_of(inv)
    assert {pt.label: D(pt.value) for pt in res.points} == want
    assert [pt.label for pt in res.points] == sorted(want, key=lambda k: (-want[k], k))
    assert res.unpriced_count == 1  # The tea in London, in pounds.


def test_yoy_comparison_agrees_with_beanquery(corpus, ledger):
    _, res = _panels(corpus)["Eating out, this year against last"]
    rows = bql(ledger, "SELECT year, month, sum(convert(position, 'USD', date)) WHERE account ~ "
                       "'^Expenses:Food:Restaurants' AND year >= 2025 GROUP BY year, month")
    want = {(y, m): usd_of(v) for y, m, v in rows}
    for pt in res.points:
        m = int(pt.label)
        assert D(pt.value) == want.get((2026, m), Decimal(0))
        assert D(pt.previous) == want.get((2025, m), Decimal(0))
    assert D(res.previous_total) == sum((v for (y, _), v in want.items() if y == 2025), Decimal(0))
    # The euro lunch of July 2025 is converted at the price of its date: 38.40 EUR at 1.10.
    lunch = posting_rows(ledger, "account ~ 'Restaurants' AND currency = 'EUR'")
    assert [usd_of(r[4]) for r in lunch] == [D("42.24")]


def test_top_expenses_agrees_with_beanquery(corpus, ledger):
    panel, res = _panels(corpus)["Largest expenses"]
    rows = posting_rows(ledger, "account ~ '^Expenses:' AND date >= 2026-01-01 AND date <= 2026-12-31")
    priced = [(r[0], r[1] or r[2], r[3], usd_of(r[4])) for r in rows if not others_of(r[4])]
    priced.sort(key=lambda x: (-x[3], -x[0].toordinal(), x[2], x[1]))
    want = priced[:panel.limit]
    assert [(r.date, r.payee, r.account, D(r.value)) for r in res.rows] == [
        (d.isoformat(), who, acct, v) for d, who, acct, v in want]
    assert D(res.total) == sum((x[3] for x in want), Decimal(0))


# export.summary


def summary(corpus, **data):
    return ops.run("export.summary", {"root": str(corpus), **data})


@pytest.mark.parametrize("year", [2025, 2026])
def test_export_income_statement_agrees_with_beanquery(corpus, ledger, year):
    s = summary(corpus, year=year)
    rows = bql(ledger, "SELECT account, sum(convert(position, 'USD', date)) WHERE account ~ '^(Income|Expenses):' "
                       f"AND date >= {year}-01-01 AND date <= {year}-12-31 GROUP BY account ORDER BY account")
    want = {a: usd_of(v) * sign(a) for a, v in rows if usd_of(v) or not others_of(v)}
    st = s["income_statement"]
    got = {r["account"]: D(r["total"]) for r in st["income"] + st["expenses"]}
    assert got == want
    income = sum((v for a, v in want.items() if a.startswith("Income:")), Decimal(0))
    spent = sum((v for a, v in want.items() if a.startswith("Expenses:")), Decimal(0))
    assert (D(st["income_total"]), D(st["expenses_total"]), D(st["net_income"])) == (income, spent, income - spent)
    # Unpriced income and expense lines: counted, never in the totals.
    lines = posting_rows(ledger, f"account ~ '^(Income|Expenses):' AND year = {year}")
    left_out = [r for r in lines if others_of(r[4])]
    assert s["unpriced_postings_count"] == len(left_out)
    assert s["unpriced_currencies"] == sorted({o.currency for r in left_out for o in others_of(r[4])})


@pytest.mark.parametrize("year", [2025, 2026])
def test_export_monthly_spending_agrees_with_beanquery(corpus, ledger, year):
    sp = summary(corpus, year=year)["monthly_spending"]
    rows = bql(ledger, "SELECT month, account, sum(convert(position, 'USD', date)) WHERE account ~ '^Expenses:' "
                       f"AND year = {year} GROUP BY month, account")
    cats: dict[tuple[str, str], Decimal] = {}
    taxes: dict[str, Decimal] = {}
    for month, account, inv in rows:
        key = f"{year}-{month:02d}"
        if is_taxes(account):
            taxes[key] = taxes.get(key, Decimal(0)) + usd_of(inv)
        else:
            k = (account.split(":")[1], key)
            cats[k] = cats.get(k, Decimal(0)) + usd_of(inv)
    for row in sp["categories"]:
        for m, v in row["months"].items():
            assert D(v) == cats.get((row["category"], m), Decimal(0)), (row["category"], m)
    assert {r["category"] for r in sp["categories"]} == {c for c, _ in cats}
    assert D(sp["grand_total"]) == sum(cats.values(), Decimal(0))
    assert D(sp["taxes_total"]) == sum(taxes.values(), Decimal(0)) == D("3600.00")
    for m, v in sp["month_totals"].items():
        assert D(v) == sum((x for (_, k), x in cats.items() if k == m), Decimal(0))


@pytest.mark.parametrize("year, day", [(2025, "2025-12-31"), (2026, "2026-12-31")])
def test_export_balance_sheet_agrees_with_beanquery(corpus, ledger, year, day):
    bs = summary(corpus, year=year)["balance_sheet"]
    rows = bql(ledger, f"SELECT account, sum(convert(position, 'USD', {day})) WHERE date <= {day} AND "
                       "account ~ '^(Assets|Liabilities):' GROUP BY account ORDER BY account")
    exact = {a: (usd_of(v) + at_cost(a, v)) * sign(a) for a, v in rows if not v.is_empty()}
    # An account that holds only positions with no price and no USD cost is "n/p", never 0.00.
    none = {a for a, v in rows if not v.is_empty() and usd_of(v) == 0 and not at_cost(a, v)
            and len(unpriced_of(a, v)) == len(list(v))}
    want = {a: ("n/p" if a in none else export.cents(x)) for a, x in exact.items()}
    got = {r["account"]: r["balance"] for r in bs["assets"] + bs["liabilities"] if r["account"] != export.ROUNDING}
    assert got == want
    assets = sum((v for a, v in exact.items() if a.startswith("Assets:")), Decimal(0))
    owed = sum((v for a, v in exact.items() if a.startswith("Liabilities:")), Decimal(0))
    assert (D(bs["assets_total"]), D(bs["liabilities_total"])) == (D(export.cents(assets)), D(export.cents(owed)))
    assert D(bs["net_worth"]) == D(bs["assets_total"]) - D(bs["liabilities_total"])
    unpriced = sorted((a, o.currency, o.number) for a, v in rows for o in unpriced_of(a, v))
    assert sorted((h["account"], h["commodity"], D(h["units"])) for h in bs["unpriced_holdings"]) == unpriced
    assert unpriced  # Never silently dropped: GBP every year.
    if year == 2026:
        brokerage = next(r for r in bs["assets"] if r["account"] == "Assets:Invest:Brokerage")
        # 10 VTI at the last price (290.00), and 5 HOOL at cost (no market price).
        assert D(brokerage["balance"]) == D("3400.00") and brokerage["valuation"] == export.AT_COST
        assert brokerage["cost_basis"] == "3000.00"  # 10 VTI {250.00} and 5 HOOL {100.00}.


def test_export_tagged_items_agree_with_beanquery(corpus, ledger):
    s = summary(corpus, year=2026, tags=["medical", "charity"])
    rows = bql(ledger, "SELECT date, payee, account, number, currency WHERE year = 2026 AND "
                       "('medical' IN tags OR 'charity' IN tags) AND account ~ '^(Income|Expenses):' "
                       "ORDER BY date, account")
    want = [(d.isoformat(), p, a, n * sign(a), c) for d, p, a, n, c in rows]
    got = [(i["date"], i["payee"], i["account"], D(i["amount"]), i["currency"]) for i in s["tagged_items"]]
    assert sorted(got) == sorted(want) and len(got) == 4
    tags = bql(ledger, "SELECT tags WHERE year = 2026")  # DISTINCT over a set column fails in beanquery 0.2.
    assert s["available_tags"] == sorted({t for (ts,) in tags for t in ts})


def test_export_waiting_and_lock_status(corpus, ledger):
    rows = bql(ledger, "SELECT DISTINCT id WHERE year = 2026 AND (flag = '!' OR account ~ ':Uncategorized$')")
    s26, s25 = summary(corpus, year=2026), summary(corpus, year=2025)
    assert s26["waiting_count"] == len(rows) == 2
    assert s25["waiting_count"] == 0
    assert (s25["period_locked"], s25["period_status"]) == (True, export.LOCKED)
    assert (s26["period_locked"], s26["period_status"]) == (False, export.PARTLY)
    feb = summary(corpus, since="2026-02-01", until="2026-02-28")  # A fingerprinted month lock.
    assert (feb["period_locked"], feb["period_status"]) == (True, export.LOCKED)
    jan = summary(corpus, since="2026-01-01", until="2026-01-31")  # A period-close entry only: no fingerprint.
    assert (jan["period_locked"], jan["period_status"]) == (False, export.CLOSED)
    assert any("no fingerprint" in w for w in jan["warnings"])
    both = summary(corpus, since="2026-01-01", until="2026-02-28")
    assert (both["period_locked"], both["period_status"]) == (False, export.PARTLY_VERIFIED)
    june = summary(corpus, since="2026-06-01", until="2026-06-30")
    assert (june["period_locked"], june["period_status"]) == (False, export.OPEN)


# A broken lock is never "verified", whether or not the main file loads the lock plugins


def _move_category(path: Path, head: str, old: str, new: str) -> None:
    """Move the posting of one entry (its first line starts with head) to another category: the amounts and the
    balances stay the same, only the category changes."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    i = next(n for n, x in enumerate(lines) if x.startswith(head))
    j = next(n for n in range(i + 1, i + 6) if old in lines[n])
    lines[j] = lines[j].replace(old, new)
    path.write_text("".join(lines), encoding="utf-8", newline="\n")


def test_a_changed_month_under_a_month_lock_is_not_verified_without_its_plugin(tmp_path):
    root = copy_repo(CORPUS, tmp_path / "books")
    (root / ".git").mkdir()
    load_operations(root)
    lock(root, "2026-02", "2026-03-05")
    main = (root / "books/household/main.beancount").read_text(encoding="utf-8")
    assert "month_lock" not in main  # The plugin is not loaded: no load error can tell.
    assert summary(root, since="2026-02-01", until="2026-02-28")["period_status"] == export.LOCKED
    _move_category(root / "books/household/ledger/2026.beancount", '2026-02-14 *', "Expenses:Food:Restaurants",
                   "Expenses:Food:Groceries")
    assert not loader.load_file(str(root / "books/household/main.beancount"))[1]  # It loads with no error...
    s = summary(root, since="2026-02-01", until="2026-02-28")
    assert (s["period_locked"], s["period_status"]) == (False, export.FAILED)  # ...and the lock check still sees it.
    assert any("2026-02" in w and "does not hold" in w for w in s["warnings"])
    assert summary(root, year=2026)["period_status"] == export.FAILED


def test_a_changed_year_under_a_year_lock_is_not_verified_without_its_plugin(tmp_path):
    root = copy_repo(CORPUS, tmp_path / "books")
    (root / ".git").mkdir()
    path = root / "books/household/main.beancount"
    path.write_text(path.read_text(encoding="utf-8").replace('plugin "bookbot.periods.year_lock"\n', ""),
                    encoding="utf-8", newline="\n")
    load_operations(root)
    lock(root, "2025", "2026-02-01")
    assert summary(root, year=2025)["period_status"] == export.LOCKED
    _move_category(root / "books/household/ledger/2025.beancount", '2025-03-14 *', "Expenses:Food:Restaurants",
                   "Expenses:Food:Groceries")
    assert not loader.load_file(str(path))[1]  # No plugin, no load error.
    s = summary(root, year=2025)
    assert (s["period_locked"], s["period_status"]) == (False, export.FAILED)
    assert any("2025" in w and "does not hold" in w for w in s["warnings"])


def test_a_load_error_in_a_locked_period_is_a_failed_check(tmp_path):
    root = copy_repo(CORPUS, tmp_path / "books")
    (root / ".git").mkdir()
    load_operations(root)
    lock(root, "2025", "2026-02-01")
    _move_category(root / "books/household/ledger/2025.beancount", '2025-03-14 *', "Expenses:Food:Restaurants",
                   "Expenses:Food:Groceries")  # The year_lock plugin is loaded here: a load error too.
    s = summary(root, year=2025)
    assert (s["period_locked"], s["period_status"]) == (False, export.FAILED)
    assert any("load error" in w for w in s["warnings"])


# bookbot view


def test_view_data_agrees_with_beanquery(corpus, ledger):
    from bookbot.view import view_data

    d = view_data(corpus, "household")
    o = d["overview"]
    assert o["month"] == "2026-12" and o["latest_entry"] == "2026-12-08"
    month = posting_rows(ledger, "year = 2026 AND month = 12 AND account ~ '^(Income|Expenses):'")
    income = -sum((usd_of(r[4]) for r in month if r[3].startswith("Income:")), Decimal(0))
    spent = sum((usd_of(r[4]) for r in month if r[3].startswith("Expenses:")), Decimal(0))
    assert (D(o["money_in"]), D(o["money_out"]), D(o["left"])) == (income, spent, income - spent)
    rows = bql(ledger, "SELECT account, sum(convert(position, 'USD', 2026-12-08)) WHERE date <= 2026-12-08 AND "
                       "account ~ '^(Assets|Liabilities):' GROUP BY account")
    worth = sum((usd_of(v) + at_cost(a, v) for a, v in rows), Decimal(0))  # Liabilities are negative here.
    assert D(o["net_worth"]) == D(export.cents(worth)) == D(d["worth"]["net_worth"])
    waiting = bql(ledger, "SELECT DISTINCT id WHERE flag = '!' OR account ~ ':Uncategorized$'")
    assert o["waiting_count"] == d["waiting"]["count"] == len(waiting)
    cats = bql(ledger, "SELECT account, sum(convert(position, 'USD', date)) WHERE account ~ '^Expenses:' AND "
                       "date >= 2026-01-01 AND date <= 2026-12-31 GROUP BY account")
    want: dict[str, Decimal] = {}
    for account, inv in cats:
        if is_taxes(account):
            continue
        want[account.split(":")[1]] = want.get(account.split(":")[1], Decimal(0)) + usd_of(inv)
    assert {c["category"]: D(c["total"]) for c in d["spending"]["categories"]} == {
        k: v for k, v in want.items() if v}
    trend = {t["month"]: D(t["net_worth"]) for t in d["worth"]["trend"]}
    june = bql(ledger, "SELECT account, sum(convert(position, 'USD', 2026-06-30)) WHERE date <= 2026-06-30 AND "
                       "account ~ '^(Assets|Liabilities):' GROUP BY account")
    assert trend["2026-06"] == D(export.cents(sum((usd_of(v) + at_cost(a, v) for a, v in june), Decimal(0))))


def test_view_custom_pages_are_the_numbers_of_evaluate_page(corpus):
    from bookbot.view import view_data

    d = view_data(corpus, "household")
    panels = _panels(corpus)
    shown = {p["title"]: p for page in d["custom_pages"] for p in page["panels"]}
    assert set(shown) == set(panels)
    for title, (_, res) in panels.items():
        assert {k: shown[title][k] for k in res.model_dump()} == res.model_dump()
    assert [p["id"] for p in d["custom_pages"]] == ["household-money", "tax-items"]


def test_view_html_of_the_corpus_is_static_and_accessible(corpus):
    import xml.etree.ElementTree as ET

    from bookbot.view import render_html, view_data

    page = render_html(view_data(corpus, "household"))
    assert "<script" not in page.lower() and not re.search(r"<[^>]*\son[a-z]+\s*=", page, re.I)
    assert f'content="{export.CSP}"' in page and "base-uri 'none'; form-action 'none';" in export.CSP
    svgs = [page[i:page.index("</svg>", i) + 6] for i in range(len(page))
            if page.startswith("<svg", i) and not page.startswith('<svg class="defs"', i)]
    assert len(svgs) >= 6  # Income and expenses, categories, net worth, and the custom panels.
    for svg in svgs:
        root = ET.fromstring(svg)
        assert root.get("role") == "img" and root.get("aria-label")
    for landmark in ('<nav aria-label="Sections">', '<main id="main"', 'href="#main"', "<h1>"):
        assert landmark in page
    assert page.count("<details>") >= len(svgs)  # Each chart has its numbers in a table.
    assert "GBP in Assets:Cash:GBP" in page  # Never silently hidden.
    assert "Valued at cost (no market price)" in page  # HOOL: counted at its cost, and the page says so.


def test_today_is_not_part_of_any_number(corpus, monkeypatch):
    """The numbers come from the books, not from the clock: a run on another day gives the same page."""
    from bookbot.view import render_html, view_data

    first = render_html(view_data(corpus, "household"))
    monkeypatch.setattr(core, "today", lambda: dt.date(2031, 1, 1))
    assert render_html(view_data(corpus, "household")) == first
