"""Iteration 10, the CPA trial: one rule of a waiting line, no lock of an unfinished period or with a future date,
price sealing in the snapshot (backward compatible), and the workpaper folder of `bookbot export --out DIR`: its
verification gate, manifest.json, the DRAFT and NOT VERIFIED banners, valuation at cost and n/p, cents with a
rounding line, the net worth rollforward, the itemized lists and the converted tagged lines."""

import datetime as dt
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from bookbot import bean, export, ops, snapshot
from bookbot.catalog import load_operations
from bookbot.config import load_books
from bookbot.doctor import month_lock_rows
from bookbot.ops import OpError
from bookbot.starter import init
from bookbot.testing import make_repo

OPENS = """
2025-01-01 open Assets:Bank:Checking USD
2025-01-01 open Assets:Broker
2025-01-01 open Assets:Cash:GBP GBP
2025-01-01 open Income:Job USD
2025-01-01 open Income:Interest:A USD
2025-01-01 open Income:Interest:B USD
2025-01-01 open Expenses:Travel
2025-01-01 open Expenses:Food:Uncategorized USD
2025-01-01 open Equity:Opening-Balances
"""
YEAR = """
2025-01-05 * "Acme" "Pay"
  Assets:Bank:Checking   1000.00 USD
  Income:Job            -1000.00 USD

2025-02-01 * "Bank" "Two tiny interests"
  Assets:Bank:Checking   0.01 USD
  Income:Interest:A     -0.005 USD
  Income:Interest:B     -0.005 USD

2025-03-01 * "Broker" "A stock with no price"
  Assets:Broker          5 HOOL {100.00 USD}
  Assets:Bank:Checking  -500.00 USD

2025-04-01 * "Opening" "Pounds"
  Assets:Cash:GBP        50.00 GBP
  Equity:Opening-Balances

2025-06-01 price EUR 1.10 USD

2025-06-01 * "Hotel" "Lisbon" #trip
  Expenses:Travel        100.00 EUR @ 1.10 USD
  Assets:Bank:Checking  -110.00 USD
"""


def run(name: str, root: Path, **data) -> dict:
    return ops.run(name, {"root": str(root), **data})


@pytest.fixture
def books(tmp_path):
    """A starter repo (locks file, year and month lock plugins) with one year, 2025, of mixed holdings."""
    root = tmp_path / "books"
    assert init(root, year=2025)["ok"]
    book = root / "books/personal"
    for name, text in (("accounts.beancount", OPENS), ("years/2025.beancount", YEAR)):
        path = book / name
        path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")
    load_operations(root)
    return root


def lock(root: Path, period: str, **kw) -> dict:
    return run("periods.lock", root, period=period, reason="Return filed", **kw)


def export_cli(capsys, *argv) -> tuple[int, dict]:
    code = export.main([*map(str, argv), "--json"])
    return code, json.loads(capsys.readouterr().out)


# One rule of a waiting line (bookbot.bean.is_waiting)


@pytest.mark.parametrize("text, waits", [
    ('2025-01-01 ! "x"\n  Expenses:Food  1 USD\n  Assets:Bank\n', True),
    ('2025-01-01 * "x"\n  Expenses:Uncategorized  1 USD\n  Assets:Bank\n', True),
    ('2025-01-01 * "x"\n  Income:Uncategorized  -1 USD\n  Assets:Bank\n', True),
    ('2025-01-01 * "x"\n  Expenses:Food:Uncategorized  1 USD\n  Assets:Bank\n', True),
    ('2025-01-01 * "x"\n  Expenses:Food  1 USD\n  Assets:Bank\n', False),
])
def test_one_rule_of_a_waiting_line(text, waits):
    from beancount.parser import parser

    (entry,), _, _ = parser.parse_string(text)
    assert bean.is_waiting(entry) is waits


def test_a_period_with_an_uncategorized_line_is_not_locked(books):
    path = books / "books/personal/years/2025.beancount"
    path.write_text(path.read_text(encoding="utf-8") + '\n2025-07-01 * "Shop" ""\n  Expenses:Food:Uncategorized  '
                    "1.00 USD\n  Assets:Bank:Checking  -1.00 USD\n", encoding="utf-8", newline="\n")
    with pytest.raises(OpError, match="has 1 line that still waits for a decision"):
        lock(books, "2025")


# periods.lock: no future date, no unfinished period; locked_at; the first snapshot


def test_a_lock_date_in_the_future_is_refused(books):
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    with pytest.raises(OpError, match="is in the future"):
        lock(books, "2025", on=tomorrow)
    with pytest.raises(OpError, match="must be a date YYYY-MM-DD"):
        lock(books, "2025", on="20250101")


def test_a_period_that_has_not_ended_by_the_clock_is_refused(books):
    this_year = str(dt.date.today().year)
    with pytest.raises(OpError, match="has not ended"):
        lock(books, this_year)


def test_a_lock_records_when_it_was_made_and_asks_for_the_first_snapshot(books):
    (books / load_books(books).names.snapshot_file).unlink()  # bookbot init wrote one: take it away.
    out = lock(books, "2025")
    assert re.search(r'\n  locked_at: "\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"\n', out["text"])
    assert "snapshot.write --first --no-dry-run" in out["next"]
    lock(books, "2025", dry_run=False)
    assert run("snapshot.write", books, first=True, dry_run=False)["written"]
    assert lock(books, "2025-01", dry_run=True)["next"] == "Write the snapshot (bookbot snapshot.write " \
        "--no-dry-run), run bookbot check.all, then commit."  # The snapshot file is there now.


# The snapshot seals the prices (backward compatible)


def _entries(text: str):
    from beancount import loader

    entries, errors, options = loader.load_string(text)
    assert not errors, errors
    return entries, options


PRICED = ('2024-01-01 open Assets:Cash USD\n2024-01-01 commodity EUR\n2024-05-01 price EUR 1.08 USD\n'
          '2024-12-31 custom "year-lock" "2024" "x"\n2025-05-01 price EUR 1.12 USD\n')


def test_a_snapshot_seals_the_prices_of_the_closed_years_and_old_snapshots_still_compare():
    entries, options = _entries(PRICED)
    snap = snapshot.of_book(entries, [], options, prices=True)
    assert set(snap["prices"]) == {"2024"} and "prices" not in snapshot.of_book(entries, [], options)
    plain, popts = _entries("2024-01-01 open Assets:Cash USD\n")
    assert "prices" not in snapshot.of_book(plain, [], popts, prices=True)  # take(): the keys of 0.5.0.
    assert snapshot.of_book(plain, [], popts, prices=True, seal_all=True)["prices"] == {}  # A written snapshot.
    old = {"b": {k: v for k, v in snap.items() if k != "prices"}}  # A snapshot of bookbot 0.5.0.
    changed, _ = _entries(PRICED.replace("1.08", "1.09"))
    assert snapshot.compare(old, {"b": snapshot.of_book(changed, [], options, prices=True)}) == []
    sealed = {"b": snap}
    assert snapshot.compare(sealed, {"b": snapshot.of_book(changed, [], options, prices=True)}) == [
        "b 2024: prices changed (digest)"]
    later, _ = _entries(PRICED.replace("1.12", "1.13"))  # 2025 is open: never sealed.
    assert snapshot.compare(sealed, {"b": snapshot.of_book(later, [], options, prices=True)}) == []
    assert snapshot.compare(sealed, {"b": snapshot.of_book(later, [], options, prices=True)}, everything=True) == []
    backdated, _ = _entries(PRICED + "2024-07-01 price EUR 1.20 USD\n")  # A new price in a closed year.
    assert snapshot.compare(sealed, {"b": snapshot.of_book(backdated, [], options, prices=True)}) == [
        "b 2024: prices changed (digest)"]
    assert snapshot.closed_changes(sealed, {"b": snapshot.of_book(changed, [], options, prices=True)})


def test_the_fast_check_gives_the_same_differences_as_a_full_snapshot(books):
    lock(books, "2025", dry_run=False)
    run("snapshot.write", books, first=True, dry_run=False)
    path = books / "books/personal/years/2025.beancount"
    path.write_text(path.read_text(encoding="utf-8").replace("1000.00", "1001.00"), encoding="utf-8", newline="\n")
    bs = load_books(books)
    old = json.loads((books / bs.names.snapshot_file).read_text(encoding="utf-8"))
    full = snapshot.compare(old, snapshot.take(bs))
    fast = snapshot.compare(old, snapshot.take(bs, old))
    assert full == fast and any("2025: changed" in d for d in full)


# export.summary and the workpaper folder


def test_holdings_with_no_price_are_at_cost_or_np_never_zero(books):
    s = run("export.summary", books, year=2025)
    rows = {r["account"]: r for r in s["balance_sheet"]["assets"]}
    assert rows["Assets:Broker"]["balance"] == "500.00" and rows["Assets:Broker"]["valuation"] == export.AT_COST
    assert rows["Assets:Broker"]["cost_basis"] == "500.00"
    assert rows["Assets:Cash:GBP"]["balance"] == "n/p" and rows["Assets:Cash:GBP"]["valuation"] == "n/p"
    assert s["balance_sheet"]["unpriced_holdings"] == [{"account": "Assets:Cash:GBP", "commodity": "GBP",
                                                         "units": "50.00"}]
    assert any("valued at cost (no market price)" in w for w in s["warnings"])


def test_cents_with_a_rounding_line_that_makes_the_lines_add_up(books):
    st = run("export.summary", books, year=2025)["income_statement"]
    lines = {r["account"]: r["total"] for r in st["income"]}
    assert lines["Income:Interest:A"] == lines["Income:Interest:B"] == "0.00"  # 0.005: half to even.
    assert lines[export.ROUNDING] == "0.01"
    assert sum(Decimal(v) for v in lines.values()) == Decimal(st["income_total"]) == Decimal("1000.01")


def test_the_net_worth_rollforward_ties_out(books):
    s = run("export.summary", books, year=2025)
    rf = s["rollforward"]
    assert rf["opening_date"] == "2024-12-31" and rf["closing_date"] == "2025-12-31"
    assert (Decimal(rf["opening_net_worth"]) + Decimal(rf["net_income"]) + Decimal(rf["other"])
            == Decimal(rf["closing_net_worth"]) == Decimal(s["balance_sheet"]["net_worth"]))


def test_tagged_lines_have_their_converted_amount_and_a_subtotal(books):
    s = run("export.summary", books, year=2025, tags=["trip"])
    (item,) = s["tagged_items"]
    assert (item["amount"], item["currency"], item["converted_amount"]) == ("100.00", "EUR", "110.00")
    assert item["price_used"] == "1.10 USD per EUR on 2025-06-01"
    assert s["tag_totals"] == [{"tag": "trip", "total": "110.00", "currency": "USD", "lines": 1,
                                "unpriced_lines": 0, "rounding": "0.00"}]
    assert any("no snapshot seals" in w for w in s["warnings"])  # A price converted it, and nothing seals it.


def test_a_draft_export_writes_a_manifest_and_a_draft_banner(books, tmp_path, capsys):
    out = tmp_path / "cpa"
    code, res = export_cli(capsys, "--root", books, "--year", "2025", "--out", out)
    assert code == 0 and res["checks_passed"] and res["verified"] is False  # A draft is never verified.
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert set(export.MANIFEST_KEYS) <= set(manifest) and manifest["stamp"] == "DRAFT"
    assert manifest["checks_passed"] is True and manifest["verified"] is False
    assert manifest["period_locked"] is False and manifest["prices_digest"]
    for name, digest in manifest["files"].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    assert "manifest.json" not in manifest["files"]
    page = (out / "summary.html").read_text(encoding="utf-8")
    assert '<p class="banner" role="note">DRAFT:' in page and "Prices digest <code>" in page
    sheet = (out / "balance-sheet.csv").read_text(encoding="utf-8")
    assert '"section","account","balance","currency","cost_basis","valuation"' in sheet
    assert '"Assets","Assets:Cash:GBP","n/p","USD","","n/p"' in sheet
    assert '"Net worth rollforward","Equity postings (opening balances, contributions, draws)",0.00' in sheet
    assert '"Net worth rollforward","Revaluation / FX / unpriced residual (computed)"' in sheet


def test_a_locked_period_exports_verified_with_its_digests(books, tmp_path, capsys):
    lock(books, "2025", dry_run=False)
    run("snapshot.write", books, first=True, dry_run=False)
    s = run("export.summary", books, year=2025)
    assert (s["period_locked"], s["period_status"], s["prices_sealed"]) == (True, export.LOCKED, True)
    assert list(s["lock_digests"]) == ["2025"] and not any("no snapshot seals" in w for w in s["warnings"])
    code, _ = export_cli(capsys, "--root", books, "--year", "2025", "--out", tmp_path / "cpa")
    manifest = json.loads((tmp_path / "cpa/manifest.json").read_text(encoding="utf-8"))
    assert code == 0 and manifest["verified"] and "stamp" not in manifest
    assert 'class="banner"' not in (tmp_path / "cpa/summary.html").read_text(encoding="utf-8")


def test_a_changed_price_of_a_sealed_year_fails_and_the_export_refuses(books, tmp_path, capsys):
    lock(books, "2025", dry_run=False)
    run("snapshot.write", books, first=True, dry_run=False)
    prices = books / "books/personal/prices.beancount"  # A price is not locked: only the snapshot seals it.
    path = books / "books/personal/years/2025.beancount"
    path.write_text(path.read_text(encoding="utf-8").replace("2025-06-01 price EUR 1.10 USD\n", ""),
                    encoding="utf-8", newline="\n")
    prices.write_text(prices.read_text(encoding="utf-8") + "2025-06-01 price EUR 1.30 USD\n", encoding="utf-8",
                      newline="\n")
    s = run("export.summary", books, year=2025)
    assert (s["period_locked"], s["period_status"]) == (False, export.FAILED)
    assert any("price entries of 2025 changed" in w for w in s["warnings"])
    out = tmp_path / "cpa"
    code, res = export_cli(capsys, "--root", books, "--year", "2025", "--out", out)
    assert code == 1 and res["ok"] is False and "not verified" in res["error"] and not out.exists()
    code, res = export_cli(capsys, "--root", books, "--year", "2025", "--out", out, "--allow-unverified")
    assert code == 0 and res["verified"] is False
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["stamp"] == "NOT VERIFIED"
    assert "NOT VERIFIED" in (out / "summary.html").read_text(encoding="utf-8")


def test_a_legacy_lock_over_a_waiting_line_is_a_draft(books, monkeypatch):
    path = books / "books/personal/years/2025.beancount"
    path.write_text(path.read_text(encoding="utf-8") + '\n2025-07-01 ! "Shop" ""\n  Expenses:Travel  1.00 USD\n'
                    "  Assets:Bank:Checking  -1.00 USD\n", encoding="utf-8", newline="\n")
    from bookbot.periods import ops as periods

    monkeypatch.setattr(periods, "is_waiting", lambda e: False)  # A lock of an older bookbot: it let it through.
    lock(books, "2025", dry_run=False)
    monkeypatch.undo()
    s = run("export.summary", books, year=2025)
    assert (s["period_locked"], s["period_status"]) == (False, "Locked (draft: 1 waiting)")
    assert any("still waits for a decision" in w for w in s["warnings"])


def test_excluded_and_waiting_lines_are_listed_in_their_own_files(tmp_path, capsys):
    ledger = ('2026-01-01 open Assets:Cash USD\n2026-01-01 open Assets:Yen JPY\n2026-01-01 open Expenses:Food\n'
              '2026-01-01 open Expenses:Uncategorized USD\n'
              '2026-02-01 * "Ramen" ""\n  Expenses:Food  1200 JPY\n  Assets:Yen  -1200 JPY\n'
              '2026-02-02 ! "Mystery" ""\n  Expenses:Uncategorized  4.00 USD\n  Assets:Cash  -4.00 USD\n')
    root = make_repo(tmp_path / "books", books={"home": ledger})
    load_operations(root)
    s = run("export.summary", root, year=2026)
    assert [(x["account"], x["amount"], x["currency"]) for x in s["excluded_lines"]] == [
        ("Expenses:Food", "1200", "JPY")]
    assert [(x["payee"], x["why"]) for x in s["waiting_lines"]] == [("Mystery", "flag !")]
    out = tmp_path / "cpa"
    assert export_cli(capsys, "--root", root, "--year", "2026", "--out", out)[0] == 0
    assert "Ramen" in (out / "excluded-lines.csv").read_text(encoding="utf-8")
    assert "Mystery" in (out / "waiting-lines.csv").read_text(encoding="utf-8")


# audit.commits and doctor


def test_audit_commits_counts_the_commits_of_a_repo_with_no_sources_yaml(tmp_path):
    root = make_repo(tmp_path / "books")
    load_operations(root)
    out = run("audit.commits", root)
    assert out["ok"] is True and out["violations"] == [] and "no sources.yaml" in out["note"]


def test_doctor_warns_about_month_locks_that_bean_check_does_not_check(books):
    lock(books, "2025-02", dry_run=False)
    main = books / "books/personal/main.beancount"
    assert month_lock_rows(load_books(books)) == []
    main.write_text(main.read_text(encoding="utf-8").replace('plugin "bookbot.periods.month_lock"\n', ""),
                    encoding="utf-8", newline="\n")
    (row,) = month_lock_rows(load_books(books))
    assert row.status == "warn" and 'plugin "bookbot.periods.month_lock"' in row.fix


# Review gate 10: the price seal of a book that closes by month, the cents between the files, the rollforward, and
# what "verified" means.

VTI = """
2024-01-01 open Assets:Bank:Checking USD
2024-01-01 open Assets:Broker
2024-01-01 open Equity:Opening-Balances
2024-01-01 commodity VTI
"""


def _write(path: Path, text: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + text if path.exists() else text, encoding="utf-8",
                    newline="\n")


@pytest.fixture
def monthly(tmp_path):
    """Year locks 2024 and 2025, month locks 2026-01 and 2026-02, prices in each, and a snapshot."""
    root = tmp_path / "books"
    assert init(root, year=2024)["ok"]
    book = root / "books/personal"
    _write(book / "accounts.beancount", VTI)
    _write(book / "years/2024.beancount", '\n2024-01-02 * "Open"\n  Assets:Bank:Checking  5000.00 USD\n'
                                          "  Equity:Opening-Balances\n"
                                          '2024-02-01 * "Buy"\n  Assets:Broker  10 VTI {200.00 USD}\n'
                                          "  Assets:Bank:Checking  -2000.00 USD\n")
    _write(book / "years/2025.beancount", '2025-03-01 * "Buy"\n  Assets:Broker  2 VTI {250.00 USD}\n'
                                          "  Assets:Bank:Checking  -500.00 USD\n")
    _write(book / "years/2026.beancount", '2026-01-10 * "Interest"\n  Assets:Bank:Checking  1.00 USD\n'
                                          "  Equity:Opening-Balances\n"
                                          '2026-02-10 * "Interest"\n  Assets:Bank:Checking  1.00 USD\n'
                                          "  Equity:Opening-Balances\n")
    _write(book / "prices.beancount", "2024-06-01 price VTI 220.00 USD\n2025-06-01 price VTI 280.00 USD\n"
                                      "2026-01-15 price VTI 300.00 USD\n2026-02-15 price VTI 310.00 USD\n")
    load_operations(root)
    for period in ("2024", "2025", "2026-01", "2026-02"):
        lock(root, period, dry_run=False)
    assert run("snapshot.write", root, first=True, dry_run=False)["ok"]
    snap = json.loads((root / load_books(root).names.snapshot_file).read_text(encoding="utf-8"))["personal"]
    assert set(snap["prices"]) == {"2024", "2025"} and set(snap["price_months"]) == {"2026-01", "2026-02"}
    return root


def _checks_pass(root: Path, prices_text: str | None = None) -> bool:
    from bookbot import checks

    bs = load_books(root)
    book = bs["personal"]
    prices = book.ledger_path / "prices.beancount"
    after = checks.check_changes(book, root, {prices: prices_text}, bs.names.snapshot_file) if prices_text else []
    return all(r.ok for r in after) and run("check.all", root)["ok"] and run("snapshot.check", root)["ok"]


def test_a_new_price_in_an_open_month_of_a_month_closing_year_is_no_change(monthly):
    prices = monthly / "books/personal/prices.beancount"
    new_text = prices.read_text(encoding="utf-8") + "2026-12-13 price VTI 360.00 USD\n"
    assert _checks_pass(monthly, new_text)  # The dry run of a write (the prices connector) passes too.
    prices.write_text(new_text, encoding="utf-8", newline="\n")
    assert _checks_pass(monthly)
    feb = run("export.summary", monthly, since="2026-02-01", until="2026-02-28")
    assert (feb["period_locked"], feb["period_status"], feb["prices_sealed"]) == (True, export.LOCKED, True)


@pytest.mark.parametrize("old, new, period", [("2025-06-01 price VTI 280.00", "2025-06-01 price VTI 281.00", "2025"),
                                              ("2026-02-15 price VTI 310.00", "2026-02-15 price VTI 311.00",
                                               "2026-02")])
def test_a_changed_price_of_a_closed_year_or_month_fails(monthly, old, new, period):
    prices = monthly / "books/personal/prices.beancount"
    prices.write_text(prices.read_text(encoding="utf-8").replace(old, new), encoding="utf-8", newline="\n")
    diffs = run("snapshot.check", monthly)["differences"]
    assert f"personal {period}: prices changed (digest)" in diffs
    assert not run("check.all", monthly)["ok"]
    since, until = (f"{period}-01-01", f"{period}-12-31") if len(period) == 4 else (f"{period}-01", f"{period}-28")
    s = run("export.summary", monthly, since=since, until=until)
    assert s["period_status"] == export.FAILED and any(period in w and "price entries" in w for w in s["warnings"])


def test_a_backdated_price_in_a_closed_month_fails(monthly):
    prices = monthly / "books/personal/prices.beancount"
    prices.write_text(prices.read_text(encoding="utf-8") + "2026-01-20 price VTI 305.00 USD\n", encoding="utf-8",
                      newline="\n")
    assert "personal 2026-01: prices changed (digest)" in run("snapshot.check", monthly)["differences"]


def test_a_locked_period_with_unsealed_prices_is_not_verified(books):
    lock(books, "2025", dry_run=False)  # Locked, but no snapshot seals the EUR price of the trip yet.
    (books / load_books(books).names.snapshot_file).unlink()
    s = run("export.summary", books, year=2025)
    assert (s["period_locked"], s["period_status"], s["prices_used"]) == (False, export.PRICES_UNSEALED, True)
    run("snapshot.write", books, first=True, dry_run=False)
    assert run("export.summary", books, year=2025)["period_status"] == export.LOCKED


def test_seal_prices_verifies_a_period_whose_snapshot_is_of_0_5_0(monthly):
    path = monthly / load_books(monthly).names.snapshot_file
    sealed = json.loads(path.read_text(encoding="utf-8"))["personal"]
    old = {k: v for k, v in sealed.items() if k not in snapshot.PRICE_KEYS}
    path.write_text(json.dumps({"personal": old}, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    s = run("export.summary", monthly, year=2025)
    assert s["period_status"] == "Locked (prices not sealed — run bookbot snapshot.write --seal-prices)"
    assert any("bookbot snapshot.write --seal-prices --no-dry-run" in w for w in s["warnings"])
    assert run("snapshot.write", monthly, dry_run=False)["unsealed"] == ["personal"]
    assert run("export.summary", monthly, year=2025)["period_status"] == export.PRICES_UNSEALED
    assert run("snapshot.write", monthly, dry_run=False, seal_prices=True)["unsealed"] == []
    assert json.loads(path.read_text(encoding="utf-8"))["personal"] == sealed  # Closed years and closed months.
    s = run("export.summary", monthly, year=2025)
    assert (s["period_status"], s["prices_sealed"]) == (export.LOCKED, True)


def test_doctor_names_seal_prices_for_prices_that_no_snapshot_seals(monthly):
    from bookbot.doctor import unsealed_rows

    path = monthly / load_books(monthly).names.snapshot_file
    sealed = json.loads(path.read_text(encoding="utf-8"))["personal"]
    old = {k: v for k, v in sealed.items() if k not in snapshot.PRICE_KEYS}
    path.write_text(json.dumps({"personal": old}, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    (row,) = unsealed_rows(load_books(monthly))
    assert "bookbot snapshot.write --seal-prices --no-dry-run" in row.fix
    assert run("snapshot.write", monthly, dry_run=False, seal_prices=True)["ok"]
    assert unsealed_rows(load_books(monthly)) == []


def test_the_rollforward_shows_equity_apart_from_the_computed_residual(monthly):
    rf = run("export.summary", monthly, year=2024)["rollforward"]
    assert rf["opening_net_worth"] == "0.00" and rf["equity"] == "5000.00" and rf["net_income"] == "0.00"
    assert rf["other"] == "200.00" and rf["closing_net_worth"] == "5200.00"  # 10 VTI from 200.00 to 220.00.


SUBCENT = """
2026-01-01 open Assets:Bank:Checking USD
2026-01-01 open Assets:Euro EUR
2026-01-01 open Expenses:Food EUR
2026-01-01 open Expenses:Travel EUR
2026-01-01 open Equity:Opening-Balances
2026-01-01 price EUR 1.1234 USD
2026-01-02 * "Open"
  Assets:Euro  100.00 EUR
  Equity:Opening-Balances
2026-01-03 * "Cafe" #trip
  Expenses:Food  0.05 EUR
  Assets:Euro
2026-01-04 * "Bus" #trip
  Expenses:Travel  0.05 EUR
  Assets:Euro
2026-01-05 * "Cafe" #trip
  Expenses:Food  0.05 EUR
  Assets:Euro
"""


def test_the_files_agree_to_the_cent_with_sub_cent_conversions(tmp_path, capsys):
    root = make_repo(tmp_path / "books", books={"home": SUBCENT})
    load_operations(root)
    s = run("export.summary", root, year=2026, tags=["trip"])
    st, sp = s["income_statement"], s["monthly_spending"]
    assert Decimal(sp["grand_total"]) + Decimal(sp["taxes_total"]) + Decimal(sp["rounding"]) == Decimal(
        st["expenses_total"])
    assert sum(Decimal(r["total"]) for r in st["expenses"]) == Decimal(st["expenses_total"])
    (tag,) = s["tag_totals"]
    lines = sum(Decimal(i["converted_amount"]) for i in s["tagged_items"])
    assert lines + Decimal(tag["rounding"]) == Decimal(tag["total"]) == Decimal(st["expenses_total"])
    assert tag["rounding"] != "0.00"  # Three lines of 0.05617 USD: 0.06 each as shown, 0.17 in all.
    out = tmp_path / "cpa"
    assert export_cli(capsys, "--root", root, "--year", "2026", "--tag", "trip", "--out", out)[0] == 0
    spending = (out / "monthly-spending.csv").read_text(encoding="utf-8")
    assert '"Total expenses (income-statement.csv)",' in spending
    assert '"Rounding / FX translation","#trip"' in (out / "tagged-items.csv").read_text(encoding="utf-8")


def test_the_account_rule_is_anchored_for_match():
    assert bean.ACCOUNT.match('Assets:Cash\nplugin "x"') is None
    assert bean.ACCOUNT.match("Assets:Cash") is not None
