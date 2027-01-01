"""The ledger edits of bookbot.edit: review, edit, add, accounts, rules, history and undo.

Each write is a dry run first, refuses a locked period and a stale tx_id, never changes the date or the bank or card
posting, runs check.all after the write (every file goes back when it fails) and commits only its own files."""

import datetime as dt
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from bookbot import catalog, ops
from bookbot.edit import core
from bookbot.ops import OpError
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
TODAY = "2025-12-17"  # The clock of the `repo` fixture: its lines are of 2025 (a date a year back gets a note).

OPENS = """2025-01-01 open Expenses:Uncategorized USD
2025-01-01 open Income:Uncategorized USD
2025-01-01 open Expenses:Hobbies USD
2025-01-01 open Expenses:Groceries USD
2025-01-01 open Expenses:Household USD
2025-01-01 open Expenses:Old USD
2025-06-30 close Expenses:Old
2025-01-01 open Assets:Cash USD
2025-01-01 open Assets:Cash:EUR EUR
"""

WAITING = '''
2025-03-20 ! "MARCH STORE" "Cash purchase"
  Expenses:Uncategorized            12.00 USD
  Assets:Cash                      -12.00 USD

2025-10-12 ! "NEW HOBBY SHOP" "Card purchase"
  import-id: "x1"
  category: "Hobbies"
  Expenses:Uncategorized            38.99 USD
  Assets:Bank:Checking             -38.99 USD

2025-10-13 ! "Corner Market" "Groceries?"
  Expenses:Uncategorized            21.40 USD
  Assets:Bank:Checking             -21.40 USD

2025-10-14 * "Target" "Stuff" #home
  Expenses:Groceries               100.00 USD
  Assets:Bank:Checking

2025-10-15 * "Corner Market" "Snacks"
  Expenses:Hobbies                   5.00 USD
  Assets:Bank:Checking              -5.00 USD
'''

RULES = """# Rules of the biz book. A comment that must stay.
rules:
  # The coffee rule.
  - id: coffee
    payee: "bean|coffee"
    to: Expenses:Groceries
"""


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=True)
    return r.stdout


def commit_all(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", message)


def append(path: Path, text: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    root = copy_repo(FIXTURE, tmp_path_factory.mktemp("template") / "repo")
    ledger = root / "biz" / "ledger"
    append(ledger / "accounts.beancount", OPENS)
    append(ledger / "2025.beancount", WAITING)
    append(ledger / "locks.beancount", '\n2025-04-05 custom "period-close" "2025-03"\n')
    (ledger / "rules").mkdir()
    (ledger / "rules" / "categorize.yaml").write_text(RULES, encoding="utf-8", newline="\n")
    git(root, "init", "-q")
    git(root, "config", "user.name", "t")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "commit.gpgsign", "false")
    commit_all(root, "init")
    return root


@pytest.fixture
def repo(template, tmp_path, monkeypatch):
    """The fixture repo (2024 locked) with categories, waiting lines in 2025, March 2025 closed and a rules file, in
    git."""
    root = tmp_path / "repo"
    shutil.copytree(template, root, symlinks=True)
    assert git(root, "status", "--porcelain") == ""  # And the index knows the files of the copy.
    monkeypatch.chdir(root)
    monkeypatch.setattr(core, "today", lambda: dt.date.fromisoformat(TODAY))
    catalog.load_operations(root)
    return root


def run(name: str, root: Path, **data) -> dict:
    return ops.run(name, {"root": str(root), **data})


def waiting_id(root: Path, payee: str) -> str:
    items = run("review.list", root, book="biz")["items"]
    return next(i["tx_id"] for i in items if i["payee"] == payee)


def find_id(root: Path, query: str) -> str:
    return run("tx.find", root, book="biz", query=query)["items"][0]["tx_id"]


def ledger_text(root: Path, year: int = 2025) -> str:
    return (root / "biz" / "ledger" / f"{year}.beancount").read_text(encoding="utf-8")


def check_all(root: Path) -> dict:
    return run("check.all", root)


def clean(root: Path) -> bool:
    return git(root, "status", "--porcelain") == ""


# review.list


def test_review_list_gives_each_waiting_line_its_id_and_the_open_categories(repo):
    out = run("review.list", repo, book="biz")
    assert out["ok"] and out["count"] == 3
    assert [i["payee"] for i in out["items"]] == ["MARCH STORE", "NEW HOBBY SHOP", "Corner Market"]
    hobby = out["items"][1]
    assert hobby["account"] == "Assets:Bank:Checking" and hobby["amount"] == "-38.99" and hobby["currency"] == "USD"
    assert hobby["counter_account"] == "Expenses:Uncategorized" and hobby["category_hint"] == "Hobbies"
    assert hobby["file"] == "biz/ledger/2025.beancount" and hobby["locked"] is False and len(hobby["tx_id"]) == 16
    assert out["items"][0]["locked"] is True  # March 2025 is closed.
    assert "Expenses:Hobbies" in out["open_categories"] and "Expenses:Uncategorized" not in out["open_categories"]
    assert "Expenses:Old" not in out["open_categories"]  # Closed.
    assert "3 lines of the book biz wait" in out["summary"] and "1 of them in a locked period" in out["summary"]


def test_review_list_needs_a_book_when_the_repo_has_two(repo):
    with pytest.raises(OpError, match="2 books"):
        run("review.list", repo)


# review.decide


def test_a_dry_run_writes_nothing_and_previews_in_plain_words(repo):
    before = ledger_text(repo)
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    out = run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert out["ok"] and out["dry_run"] and not out["written"] and ledger_text(repo) == before
    assert out["previews"] == ["2025-10-12  NEW HOBBY SHOP  38.99 USD  -> Expenses:Hobbies"]
    assert out["summary"].startswith("Dry run: nothing changed. A real run would decide 1 waiting line in "
                                     "biz/ledger/2025.beancount. The checks pass")


def test_a_real_decision_flips_the_flag_sets_the_category_and_commits_only_that_file(repo):
    (repo / "notes.txt").write_text("not mine\n", encoding="utf-8", newline="\n")
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    out = run("review.decide", repo, book="biz", commit=True, dry_run=False,
              decisions=[{"tx_id": tid, "account": "Expenses:Hobbies", "narration": 'Paint "and" brushes'}])
    assert out["ok"] and out["written"] and out["committed"] and out["decided"] == 1
    text = ledger_text(repo)
    assert ('2025-10-12 * "NEW HOBBY SHOP" "Paint \\"and\\" brushes"\n  import-id: "x1"\n  category: "Hobbies"\n'
            f'  decided: "{TODAY}"\n  Expenses:Hobbies                  38.99 USD\n'
            "  Assets:Bank:Checking             -38.99 USD\n") in text
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["biz/ledger/2025.beancount"]
    assert git(repo, "status", "--porcelain").strip() == "?? notes.txt"  # Not committed: not this write's file.
    assert check_all(repo)["ok"]
    assert run("review.list", repo, book="biz")["count"] == 2


def test_a_batch_decides_two_lines_of_one_file(repo):
    a, b = waiting_id(repo, "NEW HOBBY SHOP"), waiting_id(repo, "Corner Market")
    out = run("review.decide", repo, book="biz", dry_run=False,
              decisions=[{"tx_id": a, "account": "Expenses:Hobbies"}, {"tx_id": b, "account": "Expenses:Groceries"}])
    assert out["ok"] and out["decided"] == 2 and len(out["previews"]) == 2
    text = ledger_text(repo)
    assert '2025-10-12 * "NEW HOBBY SHOP"' in text and '2025-10-13 * "Corner Market" "Groceries?"' in text
    corner = text.split('2025-10-13 * "Corner Market"')[1].split("\n\n")[0]
    assert "  Expenses:Groceries                21.40 USD" in corner and f'decided: "{TODAY}"' in corner
    assert not clean(repo) and check_all(repo)["ok"]


def test_a_stale_or_unknown_tx_id_is_refused(repo):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    other = waiting_id(repo, "Corner Market")
    run("review.decide", repo, book="biz", dry_run=False, decisions=[{"tx_id": other, "account": "Expenses:Groceries"}])
    assert waiting_id(repo, "NEW HOBBY SHOP") == tid  # An edit below an entry keeps its id.
    path = repo / "biz" / "ledger" / "2025.beancount"
    path.write_text("; a new first line\n" + path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    before = ledger_text(repo)
    with pytest.raises(OpError, match="changed since it was listed"):
        run("review.decide", repo, book="biz", dry_run=False, decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    with pytest.raises(OpError, match="16 hex"):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": "nope", "account": "Expenses:Hobbies"}])
    assert ledger_text(repo) == before


def test_a_line_that_does_not_wait_is_refused(repo):
    tid = find_id(repo, "Snacks")
    with pytest.raises(OpError, match="does not wait"):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Expenses:Groceries"}])


@pytest.mark.parametrize("account, why", [
    ("Assets:Bank:Checking", "Expenses or Income"),
    ("Equity:Owner:Draws", "Expenses or Income"),
    ("Expenses:Nope", "not an account of the book"),
    ("Expenses:Old", "was closed on 2025-06-30"),
    ("Expenses:Uncategorized", "choose a category"),
])
def test_a_target_must_be_an_open_category(repo, account, why):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    with pytest.raises(OpError, match=why):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": account}])


def test_a_line_of_a_locked_month_is_refused(repo):
    tid = waiting_id(repo, "MARCH STORE")
    with pytest.raises(OpError, match="2025-03 is a locked month"):
        run("review.decide", repo, book="biz", dry_run=False, decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])


@pytest.mark.parametrize("text", ['x"\n2025-01-01 open Assets:Evil', "two\nlines", "tab\there", "bidi\u202eevil",
                                  "nul\x00"])
def test_a_narration_with_a_line_break_or_a_control_character_is_refused(repo, text):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    with pytest.raises(OpError, match="line break or a control character"):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Expenses:Hobbies",
                                                           "narration": text}])


def test_a_decision_twice_in_one_batch_is_refused(repo):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    with pytest.raises(OpError, match="two times"):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}] * 2)


def test_commit_refuses_a_file_with_changes_that_are_not_committed(repo):
    append(repo / "biz" / "ledger" / "2025.beancount", "\n; my own edit\n")
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    before = ledger_text(repo)
    with pytest.raises(OpError, match="not committed"):
        run("review.decide", repo, book="biz", commit=True, dry_run=False,
            decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert ledger_text(repo) == before


def test_a_write_that_fails_check_all_puts_the_file_back(repo, monkeypatch):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    before = ledger_text(repo)
    monkeypatch.setattr(core, "check_all_now", lambda books: ["biz load: boom"])
    out = run("review.decide", repo, book="biz", commit=True, dry_run=False,
              decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert not out["ok"] and not out["written"] and "boom" in out["summary"] and not out["committed"]
    assert ledger_text(repo) == before and clean(repo)


def test_a_dry_run_that_fails_the_checks_is_not_ok(repo, monkeypatch):
    from bookbot import checks

    tid = waiting_id(repo, "NEW HOBBY SHOP")
    monkeypatch.setattr(checks, "check_changes", lambda *a, **k: [checks.CheckResult(book="biz", check="load",
                                                                                     ok=False, detail="bad")])
    out = run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert not out["ok"] and out["problems"] == ["biz load: bad"] and "would write nothing" in out["summary"]


# tx.find and tx.edit


def test_tx_find_searches_text_dates_and_accounts_newest_first(repo):
    out = run("tx.find", repo, book="biz", query="corner")
    assert out["count"] == 2 and [i["date"] for i in out["items"]] == ["2025-10-15", "2025-10-13"]
    assert out["items"][1]["waiting"] and not out["items"][0]["waiting"]
    old = run("tx.find", repo, book="biz", account="Expenses:Software", until="2024-12-31")
    assert old["count"] == 3 and all(i["locked"] for i in old["items"])
    assert run("tx.find", repo, book="biz", since="2025-10-14", until="2025-10-14")["items"][0]["payee"] == "Target"


def test_a_split_must_add_up_and_keeps_the_bank_posting_and_the_date(repo):
    tid = find_id(repo, "Target")
    out = run("tx.edit", repo, book="biz", tx_id=tid, dry_run=False, commit=True,
              splits=[{"account": "Expenses:Groceries", "amount": "65"},
                      {"account": "Expenses:Household", "amount": "35.00"}])
    assert out["ok"] and out["written"] and out["committed"]
    assert ('2025-10-14 * "Target" "Stuff" #home\n'
            "  Expenses:Groceries                65.00 USD\n"
            "  Expenses:Household                35.00 USD\n"
            "  Assets:Bank:Checking\n") in ledger_text(repo)
    assert out["previews"][0].startswith("Before: 2025-10-14  Target / Stuff")
    assert check_all(repo)["ok"]


@pytest.mark.parametrize("splits, why", [
    ([{"account": "Expenses:Groceries", "amount": "65"}, {"account": "Expenses:Household", "amount": "30"}],
     "add up to 95.00 USD; they must add up to 100.00 USD"),
    ([{"account": "Expenses:Groceries", "amount": "100"}], "two legs or more"),
    ([{"account": "Expenses:Groceries", "amount": "65"}, {"account": "Expenses:Household", "amount": "35",
                                                          "currency": "EUR"}], "one currency"),
    ([{"account": "Expenses:Groceries", "amount": "65"}, {"account": "Expenses:Nope", "amount": "35"}],
     "not an account"),
    ([{"account": "Expenses:Groceries", "amount": "1e2"}, {"account": "Expenses:Household", "amount": "0"}],
     "plain number"),
    ([{"account": "Assets:Bank:Checking", "amount": "65"}, {"account": "Expenses:Household", "amount": "35"}],
     "bank or card side"),
])
def test_a_bad_split_is_refused(repo, splits, why):
    tid = find_id(repo, "Target")
    before = ledger_text(repo)
    with pytest.raises(OpError, match=why):
        run("tx.edit", repo, book="biz", tx_id=tid, splits=splits, dry_run=False)
    assert ledger_text(repo) == before


def test_tx_edit_changes_the_other_account_and_never_the_bank_side(repo):
    tid = find_id(repo, "Snacks")
    run("tx.edit", repo, book="biz", tx_id=tid, account="Expenses:Groceries", flag="!", dry_run=False)
    assert ('2025-10-15 ! "Corner Market" "Snacks"\n  Expenses:Groceries                 5.00 USD\n'
            "  Assets:Bank:Checking              -5.00 USD\n") in ledger_text(repo)
    tid = find_id(repo, "Snacks")
    with pytest.raises(OpError, match="bank or card side"):
        run("tx.edit", repo, book="biz", tx_id=tid, account="Assets:Bank:Checking")
    with pytest.raises(OpError, match="not both"):
        run("tx.edit", repo, book="biz", tx_id=tid, account="Expenses:Hobbies",
            splits=[{"account": "Expenses:Hobbies", "amount": "5"}])
    with pytest.raises(OpError, match="nothing would change"):
        run("tx.edit", repo, book="biz", tx_id=tid)


def test_tx_edit_refuses_an_entry_of_a_locked_year(repo):
    tid = run("tx.find", repo, book="biz", query="paper place", until="2024-12-31")["items"][0]["tx_id"]
    with pytest.raises(OpError, match="2024 is a locked year"):
        run("tx.edit", repo, book="biz", tx_id=tid, narration="new", dry_run=False)


def test_a_payee_is_escaped_and_reads_back_exactly(repo):
    tid = find_id(repo, "Snacks")
    payee = 'A "quoted" \\ name 2025-01-01 open Assets:Evil ; include "x"'
    run("tx.edit", repo, book="biz", tx_id=tid, payee=payee, dry_run=False)
    found = run("tx.find", repo, book="biz", query="quoted")["items"]
    assert len(found) == 1 and found[0]["payee"] == payee
    assert check_all(repo)["ok"]
    with pytest.raises(OpError, match="line break"):
        run("tx.edit", repo, book="biz", tx_id=found[0]["tx_id"], payee='x"\n2025-01-01 open Assets:Evil USD')


# tx.add


def test_tx_add_balances_the_open_posting_and_goes_into_the_year_file(repo):
    out = run("tx.add", repo, book="biz", date="2025-11-01", payee="Farmers market", narration="Veg",
              postings=[{"account": "Expenses:Groceries", "amount": "12.5"}, {"account": "Assets:Cash"}],
              dry_run=False, commit=True)
    assert out["ok"] and out["committed"] and out["file"] == "biz/ledger/2025.beancount"
    assert ledger_text(repo).endswith('2025-11-01 * "Farmers market" "Veg"\n'
                                      "  Expenses:Groceries                              12.50 USD\n"
                                      "  Assets:Cash                                    -12.50 USD\n")
    assert check_all(repo)["ok"]


@pytest.mark.parametrize("postings, why", [
    ([{"account": "Expenses:Groceries", "amount": "12.50"}, {"account": "Assets:Cash", "amount": "-12.49"}],
     "do not balance: 0.01 USD"),
    ([{"account": "Expenses:Groceries"}, {"account": "Assets:Cash"}], "at most one posting"),
    ([{"account": "Expenses:Old", "amount": "1"}, {"account": "Assets:Cash"}], "was closed"),
    ([{"account": "Expenses:Groceries", "amount": "1"}, {"account": "Assets:Cash:EUR", "amount": "-1",
                                                         "currency": "EUR"}], "do not balance"),
    ([{"account": "Expenses:Groceries", "amount": "1", "currency": "usd"}, {"account": "Assets:Cash"}],
     "not a currency"),
])
def test_tx_add_refuses_postings_that_do_not_work(repo, postings, why):
    with pytest.raises(OpError, match=why):
        run("tx.add", repo, book="biz", date="2025-11-01", payee="X", postings=postings)


def test_tx_add_refuses_a_locked_period_a_bad_payee_and_a_year_with_no_file(repo):
    legs = [{"account": "Expenses:Groceries", "amount": "1"}, {"account": "Assets:Bank:Checking"}]
    with pytest.raises(OpError, match="2024 is a locked year"):
        run("tx.add", repo, book="biz", date="2024-06-01", payee="X", postings=legs)
    with pytest.raises(OpError, match="2025-03 is a locked month"):
        run("tx.add", repo, book="biz", date="2025-03-02", payee="X", postings=legs)
    with pytest.raises(OpError, match="line break"):
        run("tx.add", repo, book="biz", date="2025-11-01", payee='X"\ninclude "evil.beancount"', postings=legs)
    with pytest.raises(OpError, match="empty"):
        run("tx.add", repo, book="biz", date="2025-11-01", payee="  ", postings=legs)
    with pytest.raises(OpError, match="no ledger file for 2026"):
        run("tx.add", repo, book="biz", date="2026-01-05", payee="X", postings=legs)
    assert clean(repo)


def test_tx_add_makes_a_new_year_file_only_when_an_include_glob_loads_it(tmp_path):
    root = tmp_path / "glob"
    (root / "b" / "years").mkdir(parents=True)
    (root / "books.yaml").write_text("books:\n  b: {main: b/main.beancount, ledger_dir: b}\n", encoding="utf-8",
                                     newline="\n")
    (root / "b" / "main.beancount").write_text('option "operating_currency" "USD"\ninclude "accounts.beancount"\n'
                                               'include "years/*.beancount"\n', encoding="utf-8", newline="\n")
    (root / "b" / "accounts.beancount").write_text("2026-01-01 open Assets:Cash USD\n2026-01-01 open Expenses:Food "
                                                   "USD\n", encoding="utf-8", newline="\n")
    (root / "b" / "years" / "2026.beancount").write_text("", encoding="utf-8", newline="\n")
    out = run("tx.add", root, date="2027-01-02", payee="Shop", dry_run=False,
              postings=[{"account": "Expenses:Food", "amount": "3"}, {"account": "Assets:Cash"}])
    assert out["ok"] and out["file"] == "b/years/2027.beancount" and "new file" in out["warnings"][0]
    assert (root / "b" / "years" / "2027.beancount").read_text(encoding="utf-8").startswith("; The entries of 2027")


# accounts.add


def test_accounts_add_opens_an_account_in_the_accounts_file(repo):
    out = run("accounts.add", repo, book="biz", account="Expenses:Pets", open_date="2025-01-01", note='Dog "food"',
              dry_run=False, commit=True)
    assert out["ok"] and out["committed"] and out["file"] == "biz/ledger/accounts.beancount"
    text = (repo / "biz" / "ledger" / "accounts.beancount").read_text(encoding="utf-8")
    assert text.endswith('2025-01-01 open Expenses:Pets USD\n  note: "Dog \\"food\\""\n')
    assert "Expenses:Pets" in run("review.list", repo, book="biz")["open_categories"]


@pytest.mark.parametrize("data, why", [
    ({"account": "Expenses:pets"}, "not an account name"),
    ({"account": "Stuff:Pets"}, "not an account name"),
    ({"account": "Expenses:Pets\n2025-01-01 open Assets:Evil"}, "not an account name"),
    ({"account": "Expenses:Hobbies"}, "already"),
    ({"account": "Expenses:Pets", "open_date": "2024-05-01"}, "2024 is a locked year"),
    ({"account": "Expenses:Pets", "currency": "usd"}, "not a currency"),
    ({"account": "Expenses:Pets", "note": "a\nb"}, "line break"),
    ({"account": "Expenses:Pets", "open_date": "2025-13-01"}, "YYYY-MM-DD"),
])
def test_accounts_add_refuses(repo, data, why):
    with pytest.raises(OpError, match=why):
        run("accounts.add", repo, book="biz", **{"open_date": "2025-01-01", **data})


# rules.add


def test_rules_add_dry_run_shows_the_blast_radius_and_conflicts(repo):
    out = run("rules.add", repo, book="biz", payee="corner  MARKET", account="Expenses:Groceries")
    assert out["ok"] and not out["written"] and out["rules_file"] == "biz/ledger/rules/categorize.yaml"
    assert out["matched_count"] == 2 and out["waiting_count"] == 1 and out["conflict_count"] == 1
    assert out["conflicts"] == ["2025-10-15  Corner Market  -5.00 USD  -> Expenses:Hobbies"]
    assert out["rule_id"] == "payee-corner-market"
    assert any("Other category: 2025-10-15" in p for p in out["previews"])
    assert (repo / "biz/ledger/rules/categorize.yaml").read_text(encoding="utf-8") == RULES


def test_rules_add_writes_a_readable_exact_rule_first_and_keeps_the_comments(repo):
    payee = "AT&T (Wireless).*"
    out = run("rules.add", repo, book="biz", payee=payee, account="Expenses:Household", note="Phone bill",
              dry_run=False, commit=True)
    assert out["ok"] and out["committed"] and out["also_matching"] == []
    text = (repo / "biz/ledger/rules/categorize.yaml").read_text(encoding="utf-8")
    assert text == ("# Rules of the biz book. A comment that must stay.\nrules:\n"
                    f"  # {TODAY}: Phone bill\n  - id: payee-at-t-wireless\n"
                    '    payee_exact: "AT&T (Wireless).*"\n    to: Expenses:Household\n' + RULES.split("rules:\n")[1])
    assert yaml.safe_load(text)["rules"][0] == {"id": "payee-at-t-wireless", "payee_exact": payee,
                                                "to": "Expenses:Household"}
    with pytest.raises(OpError, match="already"):
        run("rules.add", repo, book="biz", payee="at&t (wireless).*", account="Expenses:Hobbies")


def test_rules_add_into_an_empty_list_and_with_a_rule_that_also_matches(repo):
    path = repo / "biz/ledger/rules/categorize.yaml"
    path.write_text("# none yet\nrules: []\n", encoding="utf-8", newline="\n")
    commit_all(repo, "empty rules")
    run("rules.add", repo, book="biz", payee="Bean Cart", account="Expenses:Groceries", dry_run=False)
    assert path.read_text(encoding="utf-8").endswith("rules:\n  # " + TODAY + ": added with bookbot rules.add\n"
                                                     '  - id: payee-bean-cart\n    payee_exact: "Bean Cart"\n'
                                                     "    to: Expenses:Groceries\n")
    path.write_text(RULES, encoding="utf-8", newline="\n")
    out = run("rules.add", repo, book="biz", payee="Bean Cart", account="Expenses:Groceries")
    assert out["also_matching"] == ["coffee (to Expenses:Groceries)"]


@pytest.mark.parametrize("data, why", [
    ({"payee": "", "account": "Expenses:Groceries"}, "empty"),
    ({"payee": "a\nb", "account": "Expenses:Groceries"}, "line break"),
    ({"payee": "X", "account": "Assets:Cash"}, "Expenses or Income"),
    ({"payee": "X", "account": "Expenses:Old"}, "was closed"),
    ({"payee": "X", "account": "Expenses:Nope"}, "not an account"),
])
def test_rules_add_refuses(repo, data, why):
    with pytest.raises(OpError, match=why):
        run("rules.add", repo, book="biz", **data)


def test_an_exact_rule_matches_the_whole_payee_and_regex_characters_literally():
    from bookbot.connectors.post import RULE_FORMAT, RULE_PROFILE
    from bookbot.rules import Candidate, RuleError, parse_rules

    rules = parse_rules([{"id": "store", "payee_exact": "Store", "to": "Expenses:A"},
                         {"id": "att", "payee_exact": "AT&T (Wireless).*", "to": "Expenses:B"}],
                        RULE_FORMAT, RULE_PROFILE)

    def first(payee: str, narration: str = ""):
        rule = rules.first_match(Candidate(text={"payee": payee, "narration": narration}, amount=1,
                                           date=dt.date(2026, 1, 1)))
        return rule.id if rule else None

    assert first("Store") == "store" and first("  STORE ") == "store"
    assert first("Store 2") is None and first("My Store") is None
    # A line with no payee: its narration is what the person sees as the payee. Never in place of a payee that is there.
    assert first("", "Store") == "store" and first("  ", " STORE") == "store" and first("Other", "Store") is None
    assert first("AT&T (Wireless).*") == "att" and first("AT&T (Wireless) Inc") is None and first("ATxT (Wireless)x") \
        is None
    assert "is not exactly 'Store'" in rules.why_not(rules.get("store"), Candidate(
        text={"payee": "Store 2"}, amount=1, date=dt.date(2026, 1, 1)))
    with pytest.raises(RuleError, match="not both"):
        parse_rules([{"id": "x", "payee": "a", "payee_exact": "a", "to": "Expenses:A"}], RULE_FORMAT, RULE_PROFILE)
    with pytest.raises(RuleError, match="payee_exact"):
        parse_rules([{"id": "x", "payee_exact": "  ", "to": "Expenses:A"}], RULE_FORMAT, RULE_PROFILE)
    with pytest.raises(RuleError, match="'payee' is missing"):
        parse_rules([{"id": "x", "to": "Expenses:A"}], RULE_FORMAT, RULE_PROFILE)


# history.list and changes.undo


def test_history_lists_the_last_changes_and_whether_the_last_can_be_undone(repo):
    first = run("history.list", repo)
    assert first["changes"][0]["subject"] == "init" and not first["can_undo"]
    assert "first commit" in first["undo_refused"]
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    run("review.decide", repo, book="biz", commit=True, dry_run=False,
        decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    out = run("history.list", repo, limit=5)
    assert out["can_undo"] and out["changes"][0]["files"] == ["biz/ledger/2025.beancount"]
    assert out["changes"][0]["subject"] == "bookbot review.decide: 1 waiting line decided"
    assert "changes.undo can undo it" in out["summary"]


def test_undo_reverts_the_last_data_commit_with_a_new_commit(repo):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    before = ledger_text(repo)
    run("review.decide", repo, book="biz", commit=True, dry_run=False,
        decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    dry = run("changes.undo", repo)
    assert dry["ok"] and not dry["written"] and dry["files"] == ["biz/ledger/2025.beancount"]
    assert dry["summary"].startswith("Dry run: nothing changed. A real run would undo the commit")
    out = run("changes.undo", repo, dry_run=False)
    assert out["ok"] and out["written"] and out["committed"]
    assert ledger_text(repo) == before and clean(repo)
    assert git(repo, "log", "-1", "--format=%s").strip() == 'Revert "bookbot review.decide: 1 waiting line decided"'
    assert len(git(repo, "log", "--format=%H").split()) == 3  # Nothing rewritten.


def test_undo_refuses_a_dirty_tree_and_the_first_commit(repo):
    with pytest.raises(OpError, match="first commit"):
        run("changes.undo", repo)
    append(repo / "biz/ledger/2025.beancount", "\n; one\n")
    commit_all(repo, "data")
    append(repo / "biz/ledger/2025.beancount", "\n; two\n")
    with pytest.raises(OpError, match="not committed"):
        run("changes.undo", repo)


@pytest.mark.parametrize("rel", ["books.yaml", "sources.yaml", ".claude/settings.json", ".mcp.json",
                                 "biz/main.beancount", "biz/ledger/locks.beancount", "tests/snapshots/books.json",
                                 "scripts/x.py", "config/mcp-tokens.yaml", ".pre-commit-config.yaml"])
def test_undo_refuses_a_commit_of_code_config_or_security_files(repo, rel):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((path.read_text(encoding="utf-8") if path.exists() else "") + "\n# x\n" if rel.endswith(
        (".yaml", ".py")) else (path.read_text(encoding="utf-8") if path.exists() else "{}") + "\n",
        encoding="utf-8", newline="\n")
    commit_all(repo, f"change {rel}")
    with pytest.raises(OpError, match="not data of the books"):
        run("changes.undo", repo)
    assert not run("history.list", repo)["can_undo"]


def test_undo_refuses_a_commit_that_would_change_a_locked_period(repo):
    path = repo / "biz/ledger/2024.beancount"
    path.write_text(path.read_text(encoding="utf-8").replace('"Printer paper"', '"Printer paper, A4"'),
                    encoding="utf-8", newline="\n")
    commit_all(repo, "fix a 2024 narration")
    with pytest.raises(OpError, match="2024 is a locked year"):
        run("changes.undo", repo)
    with pytest.raises(OpError, match="2024 is a locked year"):
        run("changes.undo", repo, dry_run=False)


def test_undo_puts_everything_back_when_check_all_fails(repo, monkeypatch):
    from bookbot.edit import history

    append(repo / "biz/ledger/2025.beancount", "\n; one\n")
    commit_all(repo, "data")
    head = git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(history, "check_all_now", lambda books: ["biz load: boom"])
    out = run("changes.undo", repo, dry_run=False)
    assert not out["ok"] and not out["written"] and "boom" in out["summary"]
    assert git(repo, "rev-parse", "HEAD") == head and clean(repo)


def test_undo_needs_a_git_repo(tmp_path, monkeypatch):
    root = copy_repo(FIXTURE, tmp_path / "plain")
    monkeypatch.chdir(tmp_path)
    catalog.load_operations(root)
    with pytest.raises(OpError, match="not a git repo"):
        run("changes.undo", root)
    with pytest.raises(OpError, match="not a git repo"):
        run("history.list", root)


# The surfaces


def test_the_writes_need_their_word_on_the_api_surface(repo):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    data = {"root": str(repo), "book": "biz", "decisions": [{"tx_id": tid, "account": "Expenses:Hobbies"}],
            "dry_run": False}
    with pytest.raises(OpError, match="DECIDE"):
        ops.call("review.decide", data)
    assert ops.call("review.decide", data, confirm="DECIDE")["written"]
    words = {n: ops._REGISTRY[n].confirm for n in ("review.decide", "tx.edit", "tx.add", "accounts.add", "rules.add",
                                                    "changes.undo")}
    assert words == {"review.decide": "DECIDE", "tx.edit": "EDIT", "tx.add": "ADD", "accounts.add": "ACCOUNT",
                     "rules.add": "RULE", "changes.undo": "UNDO"}
    assert all(not ops._REGISTRY[n].writes for n in ("review.list", "tx.find", "history.list"))


# MCP: the tools, their kinds, and the question that the person reads


@pytest.fixture
def served(repo):
    """The repo with an `mcp:` section, and an MCP server of it (bookbot mcp serve, in memory)."""
    import asyncio

    from bookbot import config
    from bookbot.mcp import auth
    from bookbot.mcp.server import build_server, check_kinds, login, settings_for

    append(repo / "books.yaml", "mcp:\n  token_prefix: bbt\n  tokens_file: config/mcp-tokens.yaml\n"
                                "  audit_db: .bookbot/mcp.db\n")
    (repo / ".gitignore").write_text(".bookbot/\n.ingest/\n", encoding="utf-8", newline="\n")
    commit_all(repo, "mcp")
    config._load.cache_clear()
    _, settings = settings_for(repo)
    _, token = auth.mint(settings, "laptop", days=5)
    server = build_server(repo, login(settings, token))
    kinds = asyncio.run(check_kinds(server))
    return repo, server, kinds


NEW_TOOLS = {"review_list": "read", "tx_find": "read", "history_list": "read", "review_decide": "confirm",
             "tx_edit": "confirm", "tx_add": "confirm", "accounts_add": "confirm", "rules_add": "confirm",
             "changes_undo": "confirm"}


def test_the_new_operations_are_mcp_tools_of_the_right_kind(served):
    _, _, kinds = served
    assert {n: kinds.get(n) for n in NEW_TOOLS} == NEW_TOOLS


@pytest.mark.parametrize("mode", ["legacy", "2026-07-28"])
def test_a_decision_over_mcp_asks_the_person_in_plain_words(served, mode):
    import asyncio

    from mcp import Client
    from mcp.types import ElicitResult

    repo, server, _ = served
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    asked = []

    async def answer(ctx, params):
        asked.append(params.message)
        return ElicitResult(action="accept", content={"confirm": "DECIDE"})

    async def go():
        async with Client(server, mode=mode, elicitation_callback=answer) as c:
            return await c.call_tool("review_decide", {"book": "biz", "dry_run": False, "commit": True,
                                                       "decisions": [{"tx_id": tid, "account": "Expenses:Hobbies"}]})

    result = asyncio.run(go())
    assert not result.is_error, result.content[0].text
    (question,) = asked
    assert question.splitlines()[0] == ("If you type DECIDE, bookbot will decide 1 waiting line in "
                                        "biz/ledger/2025.beancount and commit it.")
    body = question.split("<<<\n")[1].split("\n>>>")[0]
    assert body == ("The checks pass on a copy of the books with the change.\n\n"
                    "2025-10-12 NEW HOBBY SHOP 38.99 USD -> Expenses:Hobbies")
    assert '2025-10-12 * "NEW HOBBY SHOP"' in ledger_text(repo)
    assert git(repo, "log", "-1", "--format=%s").strip() == "bookbot review.decide: 1 waiting line decided"


def test_a_wrong_word_over_mcp_writes_nothing(served):
    import asyncio

    from mcp import Client
    from mcp.types import ElicitResult

    repo, server, _ = served
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    before = ledger_text(repo)

    async def answer(ctx, params):
        return ElicitResult(action="accept", content={"confirm": "decide"})

    async def go():
        async with Client(server, mode="legacy", elicitation_callback=answer) as c:
            return await c.call_tool("review_decide", {"book": "biz", "dry_run": False,
                                                       "decisions": [{"tx_id": tid, "account": "Expenses:Hobbies"}]})

    result = asyncio.run(go())
    assert result.is_error and "did not type DECIDE" in result.content[0].text
    assert ledger_text(repo) == before


def _question(name: str, data: dict) -> str:
    from bookbot.mcp.tools import Preview, dry_run_preview, question

    spec = ops._REGISTRY[name]
    preview = dry_run_preview(spec, data)
    assert isinstance(preview, Preview), preview
    return question(spec.name, spec.help, "{}", preview, "0" * 16, "1a2b3c4d")


def test_each_ledger_write_shows_a_plain_question(repo):
    root = {"root": str(repo), "book": "biz"}
    tid = find_id(repo, "Target")
    cases = {
        "tx.edit": ({**root, "tx_id": tid, "splits": [{"account": "Expenses:Groceries", "amount": "65"},
                                                      {"account": "Expenses:Household", "amount": "35"}]},
                    "If you type EDIT, bookbot will change the entry of 2025-10-14 in biz/ledger/2025.beancount.",
                    "Before: 2025-10-14 Target / Stuff"),
        "tx.add": ({**root, "date": "2025-11-01", "payee": "Farmers market",
                    "postings": [{"account": "Expenses:Groceries", "amount": "12.5"}, {"account": "Assets:Cash"}]},
                   "If you type ADD, bookbot will add 1 entry of 2025-11-01 to biz/ledger/2025.beancount.",
                   "2025-11-01 Farmers market Expenses:Groceries 12.50 USD; Assets:Cash -12.50 USD"),
        "accounts.add": ({**root, "account": "Expenses:Pets", "open_date": "2025-01-01"},
                         "If you type ACCOUNT, bookbot will open 1 new account in biz/ledger/accounts.beancount.",
                         "2025-01-01 open Expenses:Pets (USD)"),
        "rules.add": ({**root, "payee": "Corner Market", "account": "Expenses:Groceries"},
                      "If you type RULE, bookbot will add 1 exact-payee rule to biz/ledger/rules/categorize.yaml.",
                      "Other category: 2025-10-15 Corner Market -5.00 USD -> Expenses:Hobbies"),
    }
    for name, (data, first, line) in cases.items():
        text = _question(name, data)
        assert text.splitlines()[0] == first, name
        assert line in text.split("<<<\n")[1], name
    append(repo / "biz/ledger/2025.beancount", "\n; one\n")
    commit_all(repo, "a data change")
    text = _question("changes.undo", {"root": str(repo)})
    assert text.splitlines()[0].startswith("If you type UNDO, bookbot will undo the commit ")
    assert "Undo " in text and ": a data change" in text and "File: biz/ledger/2025.beancount" in text


def test_a_dry_run_that_fails_asks_nobody(repo, monkeypatch):
    from bookbot import checks
    from bookbot.mcp.tools import DRY_RUN_FAILED, dry_run_preview

    tid = waiting_id(repo, "NEW HOBBY SHOP")
    monkeypatch.setattr(checks, "check_changes", lambda *a, **k: [checks.CheckResult(book="biz", check="locks",
                                                                                     ok=False, detail="changed")])
    out = dry_run_preview(ops._REGISTRY["review.decide"], {"root": str(repo), "book": "biz", "decisions": [
        {"tx_id": tid, "account": "Expenses:Hobbies"}]})
    assert isinstance(out, dict) and out["message_to_agent"] == DRY_RUN_FAILED


# Review gate 2: changes.undo never reopens a closed period, and undoes data only


def test_undo_never_reopens_a_closed_month(repo):
    append(repo / "biz/ledger/2025.beancount", '\n2025-07-02 custom "period-close" "2025-06"\n')
    commit_all(repo, "close June")
    assert "2025-06" in core.load_ledger(core.load_books(repo), "biz").locked_months
    with pytest.raises(OpError, match="custom entries"):
        run("changes.undo", repo)
    with pytest.raises(OpError, match="custom entries"):
        run("changes.undo", repo, dry_run=False)
    assert not run("history.list", repo)["can_undo"]
    assert "2025-06" in core.load_ledger(core.load_books(repo), "biz").locked_months


def test_the_lock_state_check_sees_a_period_that_would_reopen(repo):
    from bookbot.config import load_books
    from bookbot.edit.history import unlocks

    books = load_books(repo)
    locks = repo / "biz/ledger/locks.beancount"
    text = locks.read_text(encoding="utf-8")
    assert unlocks(books, {locks: text}) == []
    found = unlocks(books, {locks: text.replace('custom "period-close" "2025-03"', 'custom "x" "2025-03"')})
    assert found == ["biz: 2025-03 would no longer be closed", "biz: a lock or period-close entry would change"]


def test_undo_counts_two_equal_entries_as_two(repo):
    """A dict of printed entries would see one; HEAD added a second, equal entry to the locked year."""
    path = repo / "biz/ledger/2024.beancount"
    entry = '2024-03-05 * "CloudHost" "Hosting"\n  Expenses:Software                   45.00 USD\n' \
            "  Assets:Bank:Checking               -45.00 USD\n"
    assert entry in path.read_text(encoding="utf-8")
    append(path, "\n" + entry)
    commit_all(repo, "a second, equal entry")
    with pytest.raises(OpError, match="2024 is a locked year"):
        run("changes.undo", repo)


@pytest.mark.parametrize("line", ['include "../../home/main.beancount"', 'plugin "beancount.plugins.auto_accounts"',
                                  '2025-01-01 custom "fava-extension" "evil"', 'option "operating_currency" "EUR"'])
def test_undo_refuses_a_commit_that_removed_a_load_or_extension_line(repo, line):
    append(repo / "biz/ledger/2025.beancount", f"\n{line}\n")
    commit_all(repo, "add it")
    path = repo / "biz/ledger/2025.beancount"
    path.write_text(path.read_text(encoding="utf-8").replace(f"\n{line}\n", ""), encoding="utf-8", newline="\n")
    commit_all(repo, "remove it")
    with pytest.raises(OpError, match="decide what the books load or lock"):
        run("changes.undo", repo)


@pytest.mark.skipif(sys.platform == "win32", reason="a symlink needs a privilege on Windows")
def test_undo_refuses_a_beancount_file_outside_the_books_and_a_link(repo):
    (repo / "scripts").mkdir()
    (repo / "scripts/gen.beancount").write_text("; x\n", encoding="utf-8", newline="\n")
    commit_all(repo, "a script's ledger")
    with pytest.raises(OpError, match="outside the folders of the books"):
        run("changes.undo", repo)
    os.symlink("../../books.yaml", repo / "biz/ledger/link.beancount")
    commit_all(repo, "a link")
    with pytest.raises(OpError, match="a link or a submodule"):
        run("changes.undo", repo)


@pytest.fixture
def nested(tmp_path, monkeypatch):
    """The books in a subfolder of a larger git repo: top/.git, top/fin/books.yaml."""
    top = tmp_path / "top"
    root = copy_repo(FIXTURE, top / "fin")
    append(root / "biz/ledger/accounts.beancount", OPENS)
    append(root / "biz/ledger/2025.beancount", WAITING)
    git(top, "init", "-q")
    commit_all(top, "init")
    append(root / "biz/ledger/2025.beancount", "\n; data\n")
    commit_all(top, "data")
    monkeypatch.chdir(root)
    catalog.load_operations(root)
    return top, root


def test_a_books_folder_below_the_git_top_level_never_commits_or_undoes(nested):
    top, root = nested
    with pytest.raises(OpError, match="not its top level"):
        run("changes.undo", root)
    assert "not its top level" in run("history.list", root)["undo_refused"]
    main = root / "biz/main.beancount"
    append(main, "; a hand edit of the main file\n")
    commit_all(top, "main by hand")
    with pytest.raises(OpError, match="not its top level"):
        run("changes.undo", root, dry_run=False)
    append(root / "biz/ledger/2025.beancount", "\n; a hand edit, not committed\n")
    before = ledger_text(root)
    tid = waiting_id(root, "NEW HOBBY SHOP")
    with pytest.raises(OpError, match="not its top level"):
        run("review.decide", root, book="biz", commit=True, dry_run=False,
            decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert ledger_text(root) == before
    assert git(top, "log", "-1", "--format=%s").strip() == "main by hand"


def test_an_undo_that_raises_puts_everything_back(repo, monkeypatch):
    from bookbot.edit import history

    append(repo / "biz/ledger/2025.beancount", "\n; one\n")
    commit_all(repo, "data")
    head = git(repo, "rev-parse", "HEAD")

    def boom(books):
        assert not clean(repo)  # The undo is in the files, not committed. git itself is not in a revert:
        assert not history._reverting(repo) and git(repo, "diff", "--cached") == ""  # it ran in an index of its own.
        raise RuntimeError("check crashed")

    monkeypatch.setattr(history, "check_all_now", boom)
    with pytest.raises(RuntimeError, match="check crashed"):
        run("changes.undo", repo, dry_run=False)
    assert git(repo, "rev-parse", "HEAD") == head and clean(repo) and not history._reverting(repo)
    assert not (repo / ".git/REVERT_HEAD").exists()


# Review gate 2: the question shows every decision


def test_a_batch_of_fifteen_shows_every_decision_and_sixteen_is_refused(repo):
    extra = "".join(f'\n2025-11-{d:02d} ! "SHOP NUMBER {d}" "x"\n  Expenses:Uncategorized  {d}.00 USD\n'
                    f"  Assets:Cash  -{d}.00 USD\n" for d in range(1, 17))
    append(repo / "biz/ledger/2025.beancount", extra)
    commit_all(repo, "sixteen more")
    items = [i for i in run("review.list", repo, book="biz")["items"] if i["payee"].startswith("SHOP NUMBER")]
    decisions = [{"tx_id": i["tx_id"], "account": "Expenses:Hobbies", "narration": f"note {n} " + "y" * 120}
                 for n, i in enumerate(items)]
    text = _question("review.decide", {"root": str(repo), "book": "biz", "decisions": decisions[:15]})
    body = text.split("<<<\n")[1].split("\n>>>")[0]
    for n, i in enumerate(items[:15]):
        assert f"{i['date']} {i['payee']} {n + 1}.00 USD -> Expenses:Hobbies (narration \"note {n} {'y' * 120}\")" \
            in body
    assert "more" not in body
    with pytest.raises(OpError, match="decisions"):
        run("review.decide", repo, book="biz", decisions=decisions)


# Review gate 2: byte-exact rollback, report.determinism, honest rules, CLI door, strict text


def to_crlf(path: Path) -> bytes:
    raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    path.write_bytes(raw)
    return raw


def test_a_crlf_file_is_put_back_byte_for_byte_and_an_edit_keeps_its_line_ends(repo, monkeypatch):
    path = repo / "biz/ledger/2025.beancount"
    raw = to_crlf(path)
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    real = core.check_all_now
    monkeypatch.setattr(core, "check_all_now", lambda books: ["biz load: boom"])
    out = run("review.decide", repo, book="biz", dry_run=False,
              decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert not out["ok"] and path.read_bytes() == raw
    monkeypatch.setattr(core, "check_all_now", real)
    out = run("review.decide", repo, book="biz", dry_run=False,
              decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    after = path.read_bytes()
    assert out["ok"] and after != raw and b"\n" not in after.replace(b"\r\n", b"")
    assert b'decided: "' + TODAY.encode() + b'"\r\n' in after


def test_file_backup_keeps_bytes(tmp_path):
    from bookbot.write.guard import FileBackup

    path = tmp_path / "a.beancount"
    path.write_bytes(b"one\r\ntwo\r\n")
    backup = FileBackup([path])
    path.write_text("changed\n", encoding="utf-8", newline="\n")
    backup.restore()
    assert path.read_bytes() == b"one\r\ntwo\r\n" and backup.texts[path] == "one\r\ntwo\r\n"


def test_a_decision_moves_a_line_from_waiting_to_decided_in_the_report(repo):
    def row():
        return next(r for r in run("report.determinism", repo, books=["biz"], year=2025)["totals"])

    before = row()
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    run("review.decide", repo, book="biz", dry_run=False, decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    after = row()
    assert (after["waiting"], after["decided"]) == (before["waiting"] - 1, before["decided"] + 1)


def test_a_book_with_decision_keys_gets_its_own_key(repo):
    from bookbot import config

    data = yaml.safe_load((repo / "books.yaml").read_text(encoding="utf-8"))
    data["books"]["biz"]["provenance"] = {"decision_keys": ["decision"]}
    (repo / "books.yaml").write_text(yaml.safe_dump(data), encoding="utf-8", newline="\n")
    config._load.cache_clear()
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    run("review.decide", repo, book="biz", dry_run=False, decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert f'  decision: "{TODAY}"\n' in ledger_text(repo) and "decided:" not in ledger_text(repo)
    assert run("report.determinism", repo, books=["biz"], year=2025)["totals"][0]["decided"] == 1


def test_rules_add_says_what_the_rule_takes_and_whether_a_step_reads_the_file(repo):
    out = run("rules.add", repo, book="biz", payee="Corner Market", account="Expenses:Groceries")
    assert any("either sign (a refund too)" in p and "flag *" in p for p in out["previews"])
    assert "no sources.yaml" in out["warnings"][0]
    (repo / "sources.yaml").write_text(yaml.safe_dump({"steps": [{
        "id": "card", "connector": "csv", "writes": ["biz/ledger/*.beancount"],
        "options": {"preset": "rocket-money", "files": ["inbox/*.csv"], "out": "biz/ledger/imports-{year}.beancount",
                    "rules": "biz/ledger/rules/categorize.yaml"}}]}), encoding="utf-8", newline="\n")
    assert run("rules.add", repo, book="biz", payee="Corner Market", account="Expenses:Groceries")["warnings"] == []
    (repo / "sources.yaml").write_text(yaml.safe_dump({"steps": [{"id": "card", "run": ["true"]}]}),
                                       encoding="utf-8", newline="\n")
    out = run("rules.add", repo, book="biz", payee="Corner Market", account="Expenses:Groceries")
    assert "no step in sources.yaml reads" in out["warnings"][0]


def test_the_cli_needs_the_flag_for_a_real_write(repo, capsys):
    import json

    tid = waiting_id(repo, "NEW HOBBY SHOP")
    before = ledger_text(repo)
    data = {"root": str(repo), "book": "biz", "decisions": [{"tx_id": tid, "account": "Expenses:Hobbies"}],
            "dry_run": False}
    assert ops.cli(["review.decide", "--json", json.dumps(data)]) == 2
    assert "needs --no-dry-run" in capsys.readouterr().out and ledger_text(repo) == before
    assert ops.cli(["review.decide", "--json", json.dumps(data), "--dry-run"]) == 0
    assert ledger_text(repo) == before
    assert ops.cli(["review.decide", "--json", json.dumps(data), "--no-dry-run"]) == 0
    assert ledger_text(repo) != before


@pytest.mark.parametrize("text", ["zero\u200bwidth", "\ufeffbom", "soft\u00adhyphen", "lone\ud800",
                                  "private\ue000", "unassigned\U000e0080"])
def test_invisible_and_unassigned_characters_are_refused(text):
    with pytest.raises(OpError, match="invisible or unassigned"):
        core.clean_text(text, "payee")


def test_numbers_and_days_are_ascii_and_strict():
    from bookbot.rules import exact_key

    assert exact_key("Cafe\u0301  ") == exact_key("CAF\u00c9")
    for bad in ("\uff11\uff12", "\u0663.00", "12,00", "1e3"):
        with pytest.raises(OpError, match="plain number"):
            core.number_of(bad, "amount")
    for bad in ("20251101", "\uff12\uff10\uff12\uff15-11-01", "2025-11-1"):
        with pytest.raises(OpError, match="YYYY-MM-DD"):
            core.date_of(bad)
    assert core.date_of(" 2025-11-01 ") == dt.date(2025, 11, 1)


def test_number_of_accepts_up_to_18_integer_and_28_fractional_digits():
    from decimal import Decimal

    assert core.number_of("123456789012345678", "amount") == Decimal("123456789012345678")
    tiny = "0." + "0" * 27 + "1"
    assert core.number_of(tiny, "amount") == Decimal(tiny)
    assert core.number_of("-" + tiny, "amount") == -Decimal(tiny)
    for bad in ("1" * 19, "0." + "0" * 28 + "1"):
        with pytest.raises(OpError, match="plain number"):
            core.number_of(bad, "amount")


def test_high_precision_decimals_are_not_rounded_away(repo):
    from decimal import Decimal

    from bookbot.config import load_books
    from bookbot.edit import ops as edit_ops

    # Over 28 significant digits: 12.000...001 must not normalize to 12.
    over_cents = "12." + "0" * 27 + "1"
    assert edit_ops._digits(Decimal(over_cents)) == 28
    with pytest.raises(OpError, match="more than 2 digits"):
        edit_ops._cents(Decimal(over_cents), "USD", "amount")
    with pytest.raises(OpError, match="more than 2 digits"):
        run("cash.add", repo, book="biz", amount=over_cents, payee="Tiny", category="Expenses:Groceries",
            date="2025-10-15")

    # tx.edit split with 1e-28 leftover on a 100.00 entry must be refused as unbalanced.
    tid = find_id(repo, "Stuff")
    with pytest.raises(OpError, match="must add up to"):
        run("tx.edit", repo, book="biz", tx_id=tid, splits=[
            {"account": "Expenses:Groceries", "amount": "50.00"},
            {"account": "Expenses:Hobbies", "amount": "50." + "0" * 27 + "1"},
        ])

    # tx.add postings with 1e-28 leftover must be refused as unbalanced.
    with pytest.raises(OpError, match="do not balance"):
        run("tx.add", repo, book="biz", date="2025-10-16", payee="Precise", postings=[
            {"account": "Expenses:Groceries", "amount": "100"},
            {"account": "Assets:Bank:Checking", "amount": "-100." + "0" * 27 + "1"},
        ])

    # tx.add auto-balanced leg must keep full precision without rounding to -12.
    ledger = core.load_ledger(load_books(repo), "biz")
    legs = edit_ops._postings(
        ledger,
        [edit_ops.PostingSpec(account="Expenses:Groceries", amount=over_cents),
         edit_ops.PostingSpec(account="Assets:Bank:Checking")],
        dt.date(2025, 10, 16),
    )
    assert legs == [
        ("Expenses:Groceries", Decimal(over_cents), "USD"),
        ("Assets:Bank:Checking", Decimal("-" + over_cents), "USD"),
    ]
    assert legs[1][1] != Decimal("-12")
    # tx.add refuses to write when Beancount cannot round-trip the negated >28-digit Decimal.
    with pytest.raises(OpError, match="does not read back"):
        run("tx.add", repo, book="biz", date="2025-10-16", payee="Exact", postings=[
            {"account": "Expenses:Groceries", "amount": over_cents},
            {"account": "Assets:Bank:Checking"},
        ])


def test_tx_edit_to_a_balance_sheet_account_says_so(repo):
    tid = find_id(repo, "Snacks")
    out = run("tx.edit", repo, book="biz", tx_id=tid, account="Assets:Cash")
    assert "Assets:Cash is a balance-sheet account" in out["warnings"][0]
    assert any(p.startswith("Note: Assets:Cash is a balance-sheet account") for p in out["previews"])


def test_a_commit_that_fails_puts_the_write_back(repo, monkeypatch):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    before = ledger_text(repo)
    monkeypatch.setattr(core, "commit_files", lambda *a, **k: ("", "git commit failed: hook said no"))
    out = run("review.decide", repo, book="biz", commit=True, dry_run=False,
              decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])
    assert not out["ok"] and not out["written"] and "hook said no" in out["summary"]
    assert ledger_text(repo) == before and clean(repo)


def test_a_commit_that_times_out_unstages_and_says_so(repo, monkeypatch):
    real = core.git

    def slow(root, *args, timeout=120, data=None):
        if args[:1] == ("commit",):
            raise subprocess.TimeoutExpired(["git", "commit"], timeout)
        return real(root, *args, timeout=timeout, data=data)

    monkeypatch.setattr(core, "git", slow)
    path = repo / "biz/ledger/2025.beancount"
    append(path, "\n; x\n")
    assert core.commit_files(repo, ["biz/ledger/2025.beancount"], "m", timeout=1) == (
        "", "git commit did not end in 1 s (a hook, or the signing asked for a passphrase)")
    assert git(repo, "diff", "--cached", "--name-only") == ""


def test_a_flagged_transfer_points_to_tx_edit(repo):
    append(repo / "biz/ledger/2025.beancount", '\n2025-11-03 ! "Transfer" "to cash"\n  Assets:Cash  50.00 USD\n'
                                               "  Assets:Bank:Checking  -50.00 USD\n")
    tid = waiting_id(repo, "Transfer")
    with pytest.raises(OpError, match='tx.edit with flag "\\*"'):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Expenses:Hobbies"}])


# Sorting without surprises: the warnings before the word. They never refuse, and the question shows them.


def entry(root: Path, text: str) -> None:
    append(root / "biz/ledger/2025.beancount", "\n" + text + "\n")


def add(root: Path, day: str, payee: str, *legs: tuple[str, str], **more) -> dict:
    return run("tx.add", root, book="biz", date=day, payee=payee,
               postings=[{"account": a, "amount": n} for a, n in legs], **more)


def alike(day: str, who: str, amount: str) -> str:
    return (f"this looks like an entry that the books have already: {day} {who}, {amount} USD (the same amount, at "
            "most 3 days apart)")


def test_review_list_gives_the_open_transfer_and_cash_accounts(repo):
    append(repo / "biz/ledger/accounts.beancount", "2025-01-01 open Assets:Transfers:Card-Payments USD\n"
           "2025-01-01 open Assets:Transfers:Old USD\n2025-06-30 close Assets:Transfers:Old\n"
           "2025-01-01 open Assets:Cashback USD\n2099-01-01 open Assets:Cash:Later USD\n")
    out = run("review.list", repo, book="biz")
    assert out["open_transfers"] == ["Assets:Cash", "Assets:Cash:EUR", "Assets:Transfers:Card-Payments"]
    assert not any(a.startswith("Assets:") for a in out["open_categories"])
    for account in out["open_transfers"][::2]:  # Each one is a target that a decision takes.
        assert run("review.decide", repo, book="biz", decisions=[
            {"tx_id": waiting_id(repo, "NEW HOBBY SHOP"), "account": account}])["ok"]


CASH_BUY = '2025-11-10 * "Farmers market" ""\n  Expenses:Groceries  12.50 USD\n  Assets:Cash  -12.50 USD'
CARD_BUY = '2025-11-10 ! "FARMERS MKT 0042" ""\n  Expenses:Uncategorized  12.50 USD\n  Assets:Bank:Checking  -12.50 USD'


@pytest.mark.parametrize("have, who", [(CASH_BUY, "Farmers market"), (CARD_BUY, "FARMERS MKT 0042")])
@pytest.mark.parametrize("day, amount, warns", [
    ("2025-11-07", "12.50", True), ("2025-11-10", "12.50", True), ("2025-11-13", "12.50", True),
    ("2025-11-06", "12.50", False), ("2025-11-14", "12.50", False),  # Four days.
    ("2025-11-10", "12.51", False), ("2025-11-10", "125.00", False)])
def test_a_cash_entry_like_one_that_exists_gets_a_warning(repo, have, who, day, amount, warns):
    entry(repo, have)
    out = add(repo, day, "Market", ("Expenses:Groceries", amount), ("Assets:Cash", ""))
    assert out["ok"] and out["warnings"] == ([alike("2025-11-10", who, "12.50")] if warns else [])


def test_only_a_cash_entry_is_compared_and_the_way_of_the_money_counts(repo):
    entry(repo, CASH_BUY)
    entry(repo, '2025-11-20 * "ATM" ""\n  Assets:Cash  40.00 USD\n  Assets:Bank:Checking  -40.00 USD')
    out = add(repo, "2025-11-10", "Market", ("Expenses:Groceries", "12.50"), ("Assets:Bank:Checking", ""))
    assert out["warnings"] == []  # No cash in the new entry.
    spend = add(repo, "2025-11-20", "Dinner", ("Expenses:Groceries", "40"), ("Assets:Cash", ""))
    assert spend["warnings"] == []  # The cash of the ATM, spent on the same day.
    again = add(repo, "2025-11-21", "Cash machine", ("Assets:Cash", "40"), ("Assets:Bank:Checking", ""))
    assert again["warnings"] == [alike("2025-11-20", "ATM", "40.00")]


def test_a_decision_to_cash_is_compared_but_two_lines_of_a_bank_are_two_lines(repo):
    for n, meta in ((1, '  import-id: "ofx:a/1"\n'), (2, '  import-id: "ofx:a/2"\n')):
        entry(repo, f'2025-11-20 ! "ATM {n}" ""\n{meta}  Expenses:Uncategorized  40.00 USD\n'
                    "  Assets:Bank:Checking  -40.00 USD")
    decision = {"tx_id": waiting_id(repo, "ATM 1"), "account": "Assets:Cash"}
    assert run("review.decide", repo, book="biz", decisions=[decision])["warnings"] == []
    entry(repo, '2025-11-21 * "By hand" ""\n  Assets:Cash  40.00 USD\n  Assets:Bank:Checking  -40.00 USD')
    out = run("review.decide", repo, book="biz", decisions=[decision])
    assert out["ok"] and out["previews"] == ["2025-11-20  ATM 1  40.00 USD  -> Assets:Cash",
                                             f"Note: {alike('2025-11-21', 'By hand', '40.00')}."]


@pytest.mark.parametrize("now, day, what", [
    ("2025-12-17", "2024-12-17", ""), ("2025-12-17", "2024-12-16", "more than a year back"),
    ("2028-02-29", "2027-02-28", ""), ("2028-02-29", "2027-02-27", "more than a year back"),
    ("2025-12-17", "2026-02-15", ""), ("2025-12-17", "2026-02-16", "more than 60 days ahead")])
def test_a_date_far_from_today_gets_a_warning(now, day, what):
    from bookbot.edit.ops import _far

    assert _far([dt.date.fromisoformat(day)], dt.date.fromisoformat(now)) == (
        [f"the date {day} is {what}"] if what else [])


def test_old_lines_get_one_note_for_the_batch_and_the_write_goes_through(repo, monkeypatch):
    monkeypatch.setattr(core, "today", lambda: dt.date(2026, 10, 13))
    ids = [waiting_id(repo, p) for p in ("NEW HOBBY SHOP", "Corner Market")]
    decisions = [{"tx_id": t, "account": "Expenses:Groceries"} for t in ids]
    out = run("review.decide", repo, book="biz", decisions=decisions)
    assert out["warnings"] == ["1 line is dated more than a year back (the oldest: 2025-10-12)"]
    assert out["previews"][-1] == "Note: 1 line is dated more than a year back (the oldest: 2025-10-12)."
    assert run("tx.edit", repo, book="biz", tx_id=ids[0], narration="x")["warnings"] == [
        "the date 2025-10-12 is more than a year back"]
    out = run("review.decide", repo, book="biz", decisions=decisions, dry_run=False, commit=True)
    assert out["written"] and "Note" not in git(repo, "log", "-1", "--format=%B")


IN, OUT = "Income:Uncategorized", "Expenses:Uncategorized"


@pytest.mark.parametrize("payee, side, amount, to, warning", [
    ("ACME PAYROLL", IN, "-900.00", "Expenses:Groceries",
     "900.00 USD came in, and it goes to the expense account Expenses:Groceries (right for a refund only)"),
    ("ACME PAYROLL", IN, "-900.00", "Income:Fees", ""),
    ("CITY POWER", OUT, "80.00", "Income:Fees", "80.00 USD went out, and it goes to the income account Income:Fees"),
    ("CITY POWER", OUT, "80.00", "Expenses:Household", ""),
    ("SHOE SHOP REFUND", IN, "-30.00", "Expenses:Household", ""),  # Its text says so.
    ("TARGET 0042", IN, "-30.00", "Expenses:Household", ""),  # Bought there before, for 100.00.
    ("TARGET 0042", IN, "-100.01", "Expenses:Household",
     "100.01 USD came in, and it goes to the expense account Expenses:Household (right for a refund only)"),
])
def test_money_the_wrong_way_gets_a_warning_and_a_refund_does_not(repo, payee, side, amount, to, warning):
    append(repo / "biz/ledger/accounts.beancount", "2025-01-01 open Income:Fees USD\n")
    entry(repo, f'2025-11-20 ! "{payee}" ""\n  {side}  {amount} USD\n  Assets:Bank:Checking')
    tid = waiting_id(repo, payee)
    decided = run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": to}])
    assert decided["ok"] and [w.split(": ", 1)[1] for w in decided["warnings"]] == ([warning] if warning else [])
    edited = run("tx.edit", repo, book="biz", tx_id=tid, account=to)
    added = add(repo, "2025-11-20", payee, (to, amount), ("Assets:Bank:Checking", ""))
    for out in (edited, added):
        assert out["ok"] and out["warnings"] == ([warning] if warning else [])
        assert [p for p in out["previews"] if p.startswith("Note:")] == ([f"Note: {warning}."] if warning else [])


def test_the_taxes_of_a_paycheck_and_the_coupon_of_a_receipt_are_no_mistake(repo):
    append(repo / "biz/ledger/accounts.beancount", "2025-01-01 open Income:Fees USD\n")
    pay = add(repo, "2025-11-20", "ACME", ("Income:Fees", "-900"), ("Expenses:Household", "200"),
              ("Assets:Bank:Checking", ""))
    coupon = run("tx.edit", repo, book="biz", tx_id=find_id(repo, "Target"), splits=[
        {"account": "Expenses:Groceries", "amount": "105"}, {"account": "Expenses:Household", "amount": "-5"}])
    assert pay["ok"] and coupon["ok"] and pay["warnings"] == coupon["warnings"] == []


def test_the_person_reads_the_warning_in_the_question(repo):
    entry(repo, CASH_BUY)
    entry(repo, '2025-11-20 ! "ACME PAYROLL" ""\n  Income:Uncategorized  -900.00 USD\n  Assets:Bank:Checking')
    root = {"root": str(repo), "book": "biz"}
    text = _question("tx.add", {**root, "date": "2025-11-11", "payee": "Market", "postings": [
        {"account": "Expenses:Groceries", "amount": "12.50"}, {"account": "Assets:Cash"}]})
    assert f"Note: {alike('2025-11-10', 'Farmers market', '12.50')}." in text.split("<<<\n")[1].split("\n>>>")[0]
    for name, data in (("review.decide", {"decisions": [{"tx_id": waiting_id(repo, "ACME PAYROLL"),
                                                         "account": "Expenses:Hobbies"}]}),
                       ("tx.edit", {"tx_id": waiting_id(repo, "ACME PAYROLL"), "account": "Expenses:Hobbies"})):
        body = _question(name, {**root, **data}).split("<<<\n")[1].split("\n>>>")[0]
        assert "Note: 900.00 USD came in, and it goes to the expense account Expenses:Hobbies" in body, name


def test_the_skill_and_the_prompt_list_again_after_each_batch():
    from bookbot.mcp import guide

    skill = Path(catalog.__file__).parent / "starter/files/household/books-review.md"
    assert "call `review_list` again before the next batch" in " ".join(skill.read_text(encoding="utf-8").split())
    assert "call review_list again before the next batch" in " ".join(guide.review_waiting().split())


# v0.7: names that stay, and the state of an interrupted write


def test_a_rule_can_be_made_from_an_entry(repo):
    with pytest.raises(OpError, match="not two of them"):
        run("rules.add", repo, book="biz", payee="X", import_id="x1", account="Expenses:Hobbies")
    out = run("rules.add", repo, book="biz", tx_id=waiting_id(repo, "NEW HOBBY SHOP"), account="Expenses:Hobbies")
    assert out["ok"] and out["previews"][0].startswith('New rule payee-new-hobby-shop: payee exactly "NEW HOBBY SHOP"')


def test_an_edit_that_is_stopped_before_its_commit_leaves_nothing_staged(repo, monkeypatch):
    before, real = ledger_text(repo), core.git

    def stopped(root, *args, **kw):
        if args[0] == "commit":
            raise KeyboardInterrupt
        return real(root, *args, **kw)

    monkeypatch.setattr(core, "git", stopped)
    with pytest.raises(KeyboardInterrupt):
        run("tx.edit", repo, book="biz", import_id="x1", account="Expenses:Hobbies", commit=True, dry_run=False)
    assert ledger_text(repo) == before and clean(repo)


@pytest.mark.parametrize("key", ["import-id", "bank-payee", "cash-key", "edited-from", "rule", "raw-description"])
def test_a_decision_never_takes_the_place_of_what_a_line_is(repo, key):
    """books.yaml may name any key for a decision. One that tells where a line came from is refused."""
    from bookbot import config

    data = yaml.safe_load((repo / "books.yaml").read_text(encoding="utf-8"))
    data["books"]["biz"]["provenance"] = {"decision_keys": [key]}
    (repo / "books.yaml").write_text(yaml.safe_dump(data), encoding="utf-8", newline="\n")
    config._load.cache_clear()
    before = ledger_text(repo)
    for name, more in (("review.decide", {"decisions": [{"import_id": "x1", "account": "Expenses:Hobbies"}]}),
                       ("tx.edit", {"import_id": "x1", "account": "Expenses:Hobbies"})):
        with pytest.raises(OpError, match="decision_keys.*Put another key first"):
            run(name, repo, book="biz", dry_run=False, **more)
    assert ledger_text(repo) == before


def test_a_decision_key_that_holds_something_else_is_not_overwritten(repo):
    """A key that bookbot does not know (the id of an older importer), found on the parsed entry. A day may change."""
    from bookbot import config

    data = yaml.safe_load((repo / "books.yaml").read_text(encoding="utf-8"))
    data["books"]["biz"]["provenance"] = {"decision_keys": ["bank_ref"]}
    (repo / "books.yaml").write_text(yaml.safe_dump(data), encoding="utf-8", newline="\n")
    config._load.cache_clear()
    path = repo / "biz/ledger/2025.beancount"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('import-id: "x1"\n', 'import-id: "x1"\n  bank_ref: "REF-1"\n'), encoding="utf-8",
                    newline="\n")
    decide = {"decisions": [{"import_id": "x1", "account": "Expenses:Hobbies"}]}
    with pytest.raises(OpError, match="would replace its metadata `bank_ref`"):
        run("review.decide", repo, book="biz", dry_run=False, **decide)
    assert 'bank_ref: "REF-1"' in ledger_text(repo)
    last = "REF-1"
    for other in ("2025-10-12 shopping ticket 44", "2025-10-12T09:30", "2025-02-31", "2025-1-2", " 2025-01-02"):
        path.write_text(ledger_text(repo).replace(f'"{last}"', f'"{other}"'), encoding="utf-8", newline="\n")
        last = other
        for name, more in (("review.decide", decide), ("tx.edit", {"import_id": "x1", "account": "Expenses:Hobbies"})):
            with pytest.raises(OpError, match="would replace its metadata `bank_ref`"):
                run(name, repo, book="biz", dry_run=False, **more)
        assert f'bank_ref: "{other}"' in ledger_text(repo)
    path.write_text(ledger_text(repo).replace(f'"{last}"', '"2025-01-02"'), encoding="utf-8", newline="\n")
    assert run("review.decide", repo, book="biz", dry_run=False, **decide)["written"]
    assert f'bank_ref: "{TODAY}"' in ledger_text(repo)


def test_a_tx_id_of_two_entries_is_refused_by_each_edit(repo, monkeypatch):
    monkeypatch.setattr(core.Ledger, "tx_id", lambda self, e: "0123456789abcdef")
    before, one = ledger_text(repo), {"tx_id": "0123456789abcdef"}
    for name, more in (("tx.edit", {**one, "narration": "X"}),
                       ("review.decide", {"decisions": [{**one, "account": "Expenses:Hobbies"}]})):
        with pytest.raises(OpError, match="entries of the book biz have the tx_id 0123456789abcdef"):
            run(name, repo, book="biz", dry_run=False, **more)
    assert ledger_text(repo) == before
