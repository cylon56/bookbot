"""Iteration 10, the engineer trial: the fast paths give the same answers (the tx_id index, one git log for
history.list, one pass for the net worth trend, the snapshot check), the one account rule, the one date parser, the
JSON error contract and the help of the command line, and the polish of `bookbot view`."""

import datetime as dt
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import pytest

from bookbot import bean, export, ops, view
from bookbot.catalog import load_operations
from bookbot.config import load_books
from bookbot.connectors import mappings
from bookbot.dates import date_of
from bookbot.edit import core
from bookbot.edit.history import log_with_files
from bookbot.ops import OpError
from bookbot.testing import make_repo

LEDGER = r"""2025-11-01 open Assets:Bank:Checking USD
2025-11-01 open Liabilities:CreditCard USD
2025-11-01 open Income:Job USD
2025-11-01 open Expenses:Home-Supplies USD
2025-11-01 open Expenses:Uncategorized USD

2025-11-05 * "Job" "Pay"
  Assets:Bank:Checking  6500.00 USD
  Income:Job           -6500.00 USD

2025-11-07 * "Hardware" "Nails"
  Expenses:Home-Supplies   42.00 USD
  Liabilities:CreditCard  -42.00 USD

2025-12-03 ! "MYSTERY 123" ""
  Expenses:Uncategorized   9.99 USD
  Liabilities:CreditCard  -9.99 USD
"""


@pytest.fixture
def repo(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER})
    load_operations(root)
    return root


# The fast paths give the same answers


def test_the_tx_id_index_gives_the_ids_of_tx_id(repo):
    ledger = core.load_ledger(load_books(repo), "home")
    want = {core.tx_id(ledger.root, e): e for e in ledger.transactions()}
    assert ledger.by_id() == want and all(ledger.tx_id(e) == core.tx_id(ledger.root, e) for e in want.values())
    first = next(iter(want))
    assert core.find(ledger, first.upper()) is want[first]


def test_one_git_log_lists_the_files_of_diff_tree(repo):
    (repo / "home/extra.beancount").write_text("; x\n", encoding="utf-8", newline="\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q",
                    "-m", "second"], check=True)
    got = log_with_files(repo, 10)
    for sha, _, _, files in got:
        r = subprocess.run(["git", "-C", str(repo), "diff-tree", "--no-commit-id", "--name-only", "-r", "-z",
                            "--root", sha], capture_output=True, text=True, check=True)
        assert files == [f for f in r.stdout.split("\0") if f]
    assert [s for _, _, s, _ in got] == ["second", "repo"] and got[1][3]  # The root commit has its files.


def test_one_pass_of_balances_gives_the_balances_of_each_day(repo):
    ledger = core.load_ledger(load_books(repo), "home")
    days = [dt.date(2025, 10, 31), dt.date(2025, 11, 30), dt.date(2025, 12, 3)]
    series = export.balance_series(ledger.entries, "USD", days)
    assert all(series[d] == export.balances(ledger.entries, "USD", d) for d in days)


def test_books_list_needs_no_snapshot(repo):
    out = ops.run("books.list", {"root": str(repo)})
    assert out["books"][0]["closed_upto"] == 0 and out["books"][0]["load_errors"] == 0


def test_version_imports_no_beancount():
    code = ("import sys; sys.argv = ['bookbot', '--version']; from bookbot.__main__ import main; main(); "
            "print('beancount' in sys.modules, 'bookbot.ops' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.splitlines() == [f"bookbot {__import__('bookbot').__version__}", "False False"]


# One account rule, one date parser


@pytest.mark.parametrize("name, ok", [("Assets:US:401k", True), ("Assets:Bank:1234", True),
                                      ("Expenses:Taxes:2026", True), ("Expenses:food", False), ("Assets", False),
                                      ("Assets:Bank Checking", False), ("Assets:Bank:Checking; rm", False)])
def test_one_account_rule(name, ok):
    assert bool(bean.ACCOUNT.fullmatch(name)) is ok and bool(core.ACCOUNT.fullmatch(name)) is ok
    from bookbot.connectors import ACCOUNT

    assert ACCOUNT is bean.ACCOUNT


def test_mappings_take_a_part_that_starts_with_a_digit_and_a_transfer():
    assert mappings.funding_account("Assets:US:401k") == "Assets:US:401k"
    assert mappings.category_account("Assets:Transfers:Card-Payments") == "Assets:Transfers:Card-Payments"
    assert mappings.category_account("Expenses:Taxes:2026") == "Expenses:Taxes:2026"
    for refused in ("Equity:Opening-Balances", "Assets:Bank:Checking", "Liabilities:CreditCard"):
        with pytest.raises(ValueError, match="not a category"):
            mappings.category_account(refused)
    assert mappings.category_account("Assets:Cash") == "Assets:Cash"


@pytest.mark.parametrize("text", ["20250101", "2025-1-1", "2025-02-30", "tomorrow", ""])
def test_one_date_parser_says_what_is_wrong_in_one_line(text):
    with pytest.raises(OpError, match="must be a date YYYY-MM-DD"):
        date_of(text, "today")


def test_a_bad_today_of_the_pipeline_is_an_op_error(repo):
    (repo / "sources.yaml").write_text("pipeline: {}\nsteps: []\nsources: []\n", encoding="utf-8", newline="\n")
    for name in ("pipeline.plan", "pipeline.morning"):
        with pytest.raises(OpError, match="the today must be a date"):
            ops.run(name, {"root": str(repo), "today": "2025/01/01"})


# The command line


def bookbot(folder, *args):
    done = subprocess.run([sys.executable, "-m", "bookbot", *args], cwd=folder, capture_output=True, text=True,
                          timeout=120, check=False)
    return done.returncode, done.stdout, done.stderr


def test_help_lists_the_commands_that_are_not_operations(repo):
    code, out, _ = bookbot(repo, "help")
    assert code == 0
    for name in ("init", "doctor", "mcp", "view", "export", "fava", "shortcut"):
        assert re.search(rf"^{name} +\S", out, re.M), name
    assert "--household" in out
    code, out, _ = bookbot(repo, "help", "--json")
    assert {c["name"] for c in json.loads(out)["commands"]} >= {"view", "export", "fava", "shortcut"}


def test_bad_json_input_is_one_json_line(repo):
    code, out, err = bookbot(repo, "tx.find", "--json", "{not json")
    assert code == 2 and "Traceback" not in err and json.loads(out)["ok"] is False


def test_an_unexpected_error_is_one_json_line_not_a_traceback(monkeypatch, capsys):
    from bookbot import __main__ as entry

    def boom(*args, **kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(ops, "cli", boom)
    monkeypatch.setattr(sys, "argv", ["bookbot", "books.list"])
    assert entry.main() == 1
    line = json.loads(capsys.readouterr().out)
    assert line["ok"] is False and "RuntimeError" in line["error"] and "disk on fire" in line["error"]


# bookbot view


def page(repo) -> str:
    return view.render_html(view.view_data(repo, "home"))


def test_the_header_has_code_not_backticks_and_a_periods_strip(repo):
    html = page(repo)
    assert "`" not in html and "<code>bookbot fava --read-only</code>" in html
    assert '<li class="period open"><strong>2025</strong> open</li>' in html
    assert '<p class="draft"><strong>Draft:</strong>' in html


def test_plain_words_for_accounts_waiting_lines_and_history(repo):
    html = page(repo)
    assert "Credit card (what you owe)" in html and "Checking" in html and "Home Supplies" in html
    assert "$9.99 spent" in html and "Uncategorized" not in html.split('id="needs-you"')[1].split("</section>")[0]
    history = html.split('id="history"')[1]
    assert not re.search(r"\b[0-9a-f]{7}\b", history.split("</section>")[0])


def test_charts_start_at_the_first_month_and_tables_show_money(repo):
    d = view.view_data(repo, "home")
    assert d["spending"]["months"] == ["2025-11", "2025-12"] and [t["month"] for t in d["worth"]["trend"]] == [
        "2025-11", "2025-12"]
    html = view.render_html(d)
    assert "<td class=\"num\">$6,500.00</td>" in html and "Nov 2025" in html


def test_no_taxes_card_and_so_far_for_a_month_that_is_not_over(repo):
    d = view.view_data(repo, "home")
    assert d["overview"]["partial"] is True  # The newest entry is on 3 December: the month goes on.
    html = view.render_html(d)
    assert "savings rate" in html and "so far" in html and "<dt>Taxes</dt>" not in html and "taxes $0.00" not in html


def test_the_line_chart_keeps_room_for_its_last_month_and_round_ticks():
    svg = ET.fromstring(view.line("x", ["Nov", "Dec"], [Decimal("6458.00"), Decimal("6448.01")]))
    width = float(svg.get("viewBox").split()[2])
    last = max(float(c.get("cx")) for c in svg.iter("{http://www.w3.org/2000/svg}circle"))
    assert width - last >= 30
    ticks = [t.text for t in svg.iter("{http://www.w3.org/2000/svg}text") if t.get("text-anchor") == "end"]
    assert all(re.fullmatch(r"-?[0-9,]+(\.[0-9]+)?", t) for t in ticks) and len(ticks) >= 3


def test_an_empty_book_asks_for_an_import_with_the_right_command(tmp_path):
    root = make_repo(tmp_path / "books")
    html = view.render_html(view.view_data(root, "main"))
    assert "bookbot pipeline.execute" in html and "pipeline.run" not in html and "Well done" not in html


@pytest.mark.parametrize("account, words", [("Assets:Bank:Checking", "Checking"),
                                            ("Liabilities:CreditCard", "Credit card (what you owe)"),
                                            ("Expenses:Home-Supplies", "Home Supplies"),
                                            ("Liabilities:PayPal", "PayPal (what you owe)"),
                                            ("Assets:Wells-Fargo:Checking", "Checking"),
                                            ("Expenses:Food:Uncategorized", "Not sorted yet"),
                                            ("Assets:US:401k", "401k")])
def test_plain_account_words(account, words):
    assert view.plain_account(account) == words


def test_two_accounts_with_the_same_last_part_are_told_apart():
    assert view.plain_accounts(["Assets:Chase:Checking", "Assets:Ally:Checking", "Assets:Cash"]) == {
        "Assets:Chase:Checking": "Chase Checking", "Assets:Ally:Checking": "Ally Checking", "Assets:Cash": "Cash"}


def test_the_view_still_reads_its_own_module():
    assert not hasattr(view, "_num")  # Dead code went.
    assert Path(view.__file__).is_file()


def test_public_and_internal_type_hints_resolve_at_runtime():
    """Annotations on bookbot.ops.attach and bookbot.doctor.books_rows resolve cleanly under get_type_hints()."""
    import inspect
    import typing

    from bookbot import doctor, ops

    assert "confirm" in typing.get_type_hints(ops.attach)
    assert "confirm" in inspect.signature(ops.attach, eval_str=True).parameters
    assert "return" in typing.get_type_hints(doctor.books_rows)
    assert inspect.signature(doctor.books_rows, eval_str=True).return_annotation is not inspect.Signature.empty


# BALANCE DRIFT of an account with no starting balance (4E)


def _drift(tmp_path, start: str, balance: str = "1012.50") -> list[str]:
    """The BALANCE DRIFT alerts of one CSV import into a household book. start: ledger text added first."""
    from bookbot.starter import init

    root = tmp_path / "books"
    assert init(root, year=2026, household=True)["ok"]
    with open(root / "books/personal/years/2026.beancount", "a", encoding="utf-8", newline="\n") as f:
        f.write(start)
    (root / "inbox/bank").mkdir(parents=True)
    (root / "inbox/bank/dec.csv").write_text(f"Date,Description,Amount,Balance\n2026-12-02,FEE,-12.50,{balance}\n"
                                             f"2026-12-03,NOTHING,0,{balance}\n", encoding="utf-8", newline="\n")
    (root / "sources.yaml").write_text("""steps:
  - id: bank
    connector: csv
    schedule: manual
    feeds: [history]
    writes: ["books/personal/imports/*.beancount"]
    options:
      files: ["inbox/bank/*.csv"]
      out: "books/personal/imports/{year}.beancount"
      columns: {date: Date, amount: Amount, description: Description, balance: Balance}
      accounts: {default: {account: Assets:Bank:Checking}}
sources:
  - {id: history, book: personal}
""", encoding="utf-8", newline="\n")
    from bookbot.catalog import load_operations

    load_operations(root)
    out = ops.run("pipeline.execute", {"root": str(root), "only": ["bank"]})
    return [a for a in out["alerts"] if a.startswith("BALANCE DRIFT")]


def test_a_drift_from_a_missing_starting_balance_says_so_and_asks_for_it(tmp_path):
    [alert] = _drift(tmp_path / "a", "")
    assert alert == (
        "BALANCE DRIFT: Assets:Bank:Checking: csv 1012.50 USD, book -12.50 USD at the start of 2026-12-03. The book "
        "has no starting balance for Assets:Bank:Checking, so it counts from zero: the difference, 1025.00 USD, is "
        "most likely what was in it before its first line. Please give the balance on the day before the first line "
        "(ask Claude to add the starting balance), and this alert goes away")
    [other] = _drift(tmp_path / "b", "", balance="2000.00")  # Other amounts: the same alert key.
    from bookbot.pipeline.alerts import alert_key

    assert alert_key(other) == alert_key(alert) and other != alert


def test_a_drift_with_a_starting_balance_keeps_its_old_words(tmp_path):
    start = ('2026-11-30 * "Starting balance"\n  Assets:Bank:Checking  900.00 USD\n'
             '  Equity:Opening-Balances  -900.00 USD\n')
    [alert] = _drift(tmp_path, start)
    assert alert == "BALANCE DRIFT: Assets:Bank:Checking: csv 1012.50 USD, book 887.50 USD at the start of 2026-12-03"
    padded = "2026-11-29 pad Assets:Bank:Checking Equity:Opening-Balances\n"
    from bookbot.connectors.post import has_start

    entries, _, _ = __import__("beancount.loader", fromlist=["x"]).load_string(
        "2026-01-01 open Assets:Bank:Checking USD\n2026-01-01 open Equity:Opening-Balances USD\n" + padded)
    assert has_start(entries, "Assets:Bank:Checking") and not has_start(entries, "Assets:Bank:Savings")
