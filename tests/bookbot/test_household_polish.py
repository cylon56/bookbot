"""Iteration 10, the household trial: undo after an import, the lock record, transfers and cash in review.decide,
a split that settles a waiting line, refunds in the preview, accounts.add with no date, the run summary, and the
NOT MAPPED summary that points to mapping.set."""

import datetime as dt
import json
import re
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from bookbot import catalog, ops
from bookbot.connectors.run import StepRun, summary
from bookbot.edit import core
from bookbot.edit.history import LOCK_RECORD, undo_check
from bookbot.mcp import household
from bookbot.ops import OpError
from bookbot.pipeline.ops import run_summary
from bookbot.pipeline.runner import Report
from bookbot.starter import init
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
TODAY = "2025-12-17"  # The clock of the `repo` fixture: its lines are of 2025 (a date a year back gets a note).
LEDGER = "biz/ledger"
OPENS = """2025-01-01 open Expenses:Uncategorized USD
2025-01-01 open Expenses:Hobbies USD
2025-01-01 open Expenses:Groceries USD
2025-01-01 open Expenses:Household USD
2025-01-01 open Assets:Cash USD
"""
WAITING = '''
2025-10-12 ! "NEW HOBBY SHOP" "Card purchase"
  import-id: "x1"
  category: "Hobbies"
  Expenses:Uncategorized            38.99 USD
  Assets:Bank:Checking             -38.99 USD
'''


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def commit_all(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", message)


def append(path: Path, text: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """The fixture repo (2024 locked) with a waiting line in 2025, in git."""
    root = copy_repo(FIXTURE, tmp_path / "repo")
    append(root / LEDGER / "accounts.beancount", OPENS)
    append(root / LEDGER / "2025.beancount", WAITING)
    git(root, "init", "-q")
    git(root, "config", "user.name", "t")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "commit.gpgsign", "false")
    commit_all(root, "init")
    monkeypatch.chdir(root)
    monkeypatch.setattr(core, "today", lambda: dt.date.fromisoformat(TODAY))
    catalog.load_operations(root)
    return root


def run(name: str, root: Path, **data) -> dict:
    return ops.run(name, {"root": str(root), **data})


def waiting_id(root: Path, payee: str) -> str:
    items = run("review.list", root, book="biz")["items"]
    return next(i["tx_id"] for i in items if i["payee"] == payee)


def books(root):
    from bookbot.config import load_books

    return load_books(root)


# changes.undo after an import


def test_undo_takes_back_an_import_and_its_run_log(repo):
    append(repo / LEDGER / "2025.beancount", '\n2025-11-02 * "SHOP" "Imported"\n  Expenses:Groceries  3.00 USD\n'
                                             "  Assets:Bank:Checking  -3.00 USD\n")
    (repo / LEDGER / "runs.beancount").write_text(
        '2025-11-02 custom "ingest-run" "r1"\n  kind: "ingest-run"\n  run: "r1"\n'
        '2025-11-02 custom "ingest-step" "r1 bank"\n  kind: "ingest-step"\n  run: "r1"\n', encoding="utf-8",
        newline="\n")
    commit_all(repo, "Add the imports of the refresh")
    assert undo_check(repo, books(repo)).refused == ""
    out = run("changes.undo", repo)
    assert out["ok"] and out["dry_run"] and f"{LEDGER}/runs.beancount" in out["files"]


def test_undo_still_refuses_any_other_custom_entry(repo):
    append(repo / LEDGER / "2025.beancount", '\n2025-11-02 custom "fava-extension" "x"\n')
    commit_all(repo, "an extension")
    assert "custom entries" in undo_check(repo, books(repo)).refused


def _a_change(repo) -> None:
    append(repo / LEDGER / "2025.beancount", '\n2025-11-03 * "SHOP" "x"\n  Expenses:Groceries  1.00 USD\n'
                                             "  Assets:Bank:Checking  -1.00 USD\n")
    commit_all(repo, "a change")


def test_an_untracked_lock_record_lets_a_real_undo_run(repo):
    _a_change(repo)
    record = repo / LOCK_RECORD
    record.parent.mkdir(exist_ok=True)
    record.write_text('{"deny": []}\n', encoding="utf-8", newline="\n")  # lock-household wrote it (not in git).
    out = run("changes.undo", repo, dry_run=False)
    assert out["ok"] and out["written"], out
    assert record.read_text(encoding="utf-8") == '{"deny": []}\n'  # Untouched.
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == [f"{LEDGER}/2025.beancount"]


@pytest.mark.parametrize("staged", [False, True])
def test_a_tracked_and_changed_lock_record_is_refused_never_lost_or_reverted(repo, staged):
    record = repo / LOCK_RECORD
    record.parent.mkdir(exist_ok=True)
    record.write_text("{}\n", encoding="utf-8", newline="\n")
    commit_all(repo, "track the record (an older repo)")
    _a_change(repo)
    record.write_text('{"deny": ["Bash"]}\n', encoding="utf-8", newline="\n")
    if staged:
        git(repo, "add", LOCK_RECORD)
    why = undo_check(repo, books(repo)).refused
    assert "not committed" in why and f"git rm --cached {LOCK_RECORD}" in why
    with pytest.raises(OpError, match="cannot undo"):
        run("changes.undo", repo, dry_run=False)
    assert record.read_text(encoding="utf-8") == '{"deny": ["Bash"]}\n'  # No data lost.
    assert git(repo, "log", "-1", "--format=%s").strip() == "a change"  # No revert commit.


def test_the_starter_ignores_the_lock_record_and_qif_files(tmp_path):
    root = tmp_path / "home"
    assert init(root, year=2026, household=True)["ok"]
    ignore = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".claude/bookbot-household-lock.json" in ignore and "*.qif" in ignore and "*.QIF" in ignore
    accounts = (root / "books/personal/accounts.beancount").read_text(encoding="utf-8")
    assert re.search(r"open Assets:Cash +USD +; cash in your wallet", accounts)
    sources = (root / "sources.yaml").read_text(encoding="utf-8")
    assert "Expenses:Food:Groceries" not in sources and "categories: {Groceries: Expenses:Groceries}" in sources


def test_unlock_says_unlock_words_and_both_remind_to_commit_the_settings(tmp_path):
    root = tmp_path / "home"
    assert init(root, year=2026, household=True)["ok"]
    locked = household.run(root, dry_run=False)
    assert locked["note"] == household.NOTE and "commit .claude/settings.json" in locked["next"]
    unlocked = household.run(root, unlock=True, dry_run=False)
    assert unlocked["note"] == household.UNLOCK_NOTE and "may again run commands" in unlocked["note"]
    assert "commit .claude/settings.json" in unlocked["next"] and "lock-household --unlock" in unlocked["next"]
    assert "Run it later" not in unlocked["note"] and household.NOTE != household.UNLOCK_NOTE


# Transfers and cash in review.decide


def _waiting(repo, payee: str, amount: str, bank: str = "Assets:Bank:Checking") -> str:
    append(repo / LEDGER / "2025.beancount", f'\n2025-10-20 ! "{payee}" ""\n  Expenses:Uncategorized  {amount} USD\n'
                                             f"  {bank}  {-Decimal(amount)} USD\n")
    commit_all(repo, payee)
    return waiting_id(repo, payee)


def test_a_card_payment_and_an_atm_withdrawal_can_be_decided(repo):
    append(repo / LEDGER / "accounts.beancount", "2025-01-01 open Assets:Transfers:Card-Payments USD\n")
    commit_all(repo, "transfers")
    pay = _waiting(repo, "CARD PAYMENT", "500.00")
    atm = _waiting(repo, "ATM 0042", "60.00")
    out = run("review.decide", repo, book="biz", dry_run=False, decisions=[
        {"tx_id": pay, "account": "Assets:Transfers:Card-Payments"}, {"tx_id": atm, "account": "Assets:Cash"}])
    assert out["ok"] and out["written"], out
    assert any("-> Assets:Transfers:Card-Payments" in p for p in out["previews"])
    text = (repo / LEDGER / "2025.beancount").read_text(encoding="utf-8")
    assert re.search(r'2025-10-20 \* "ATM 0042" ""\n  decided: "[0-9-]+"\n  Assets:Cash +60.00 USD', text)


@pytest.mark.parametrize("account, why", [
    ("Assets:Bank:Checking", "use tx.edit"),
    ("Equity:Opening-Balances", "Expenses or Income"),
    ("Assets:Transfers:Nope", "not an account of the book"),
])
def test_other_balance_sheet_accounts_are_still_refused(repo, account, why):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    with pytest.raises(OpError, match=why):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": account}])


def test_a_line_cannot_go_to_its_own_bank_side(repo):
    tid = _waiting(repo, "CASH SHOP", "7.00", bank="Assets:Cash")
    with pytest.raises(OpError, match="its own account"):
        run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Assets:Cash"}])


def test_a_refund_reads_as_a_refund_in_the_preview(repo):
    tid = _waiting(repo, "RETURNED SHOES", "-12.99")
    out = run("review.decide", repo, book="biz", decisions=[{"tx_id": tid, "account": "Expenses:Household"}])
    assert out["previews"] == ["2025-10-20  RETURNED SHOES  refund 12.99 USD  -> Expenses:Household"]


# tx.edit: a split that takes every Uncategorized posting decides the line


def test_a_split_of_a_waiting_line_decides_it(repo):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    out = run("tx.edit", repo, book="biz", tx_id=tid, dry_run=False,
              splits=[{"account": "Expenses:Hobbies", "amount": "20.00"},
                      {"account": "Expenses:Groceries", "amount": "18.99"}])
    assert out["written"] and any("no longer waits" in p for p in out["previews"])
    assert "NEW HOBBY SHOP" not in [i["payee"] for i in run("review.list", repo, book="biz")["items"]]
    text = (repo / LEDGER / "2025.beancount").read_text(encoding="utf-8")
    assert f'2025-10-12 * "NEW HOBBY SHOP" "Card purchase"\n  import-id: "x1"\n  category: "Hobbies"\n  decided: ' \
           f'"{TODAY}"' in text


def test_a_split_that_asks_for_the_flag_keeps_the_line_waiting(repo):
    tid = waiting_id(repo, "NEW HOBBY SHOP")
    out = run("tx.edit", repo, book="biz", tx_id=tid, dry_run=False, flag="!",
              splits=[{"account": "Expenses:Hobbies", "amount": "20.00"},
                      {"account": "Expenses:Groceries", "amount": "18.99"}])
    assert out["written"] and "NEW HOBBY SHOP" in [i["payee"] for i in run("review.list", repo, book="biz")["items"]]


def test_tx_find_refuses_an_unknown_field(repo):
    with pytest.raises(OpError, match="Extra inputs are not permitted"):
        run("tx.find", repo, book="biz", qurey="hobby")


# accounts.add


def test_accounts_add_with_no_date_opens_after_the_locked_years(repo):
    out = run("accounts.add", repo, book="biz", account="Assets:US:401k")
    assert out["ok"], out
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}  open Assets:US:401k \(USD\)", out["previews"][0])
    ledger = core.load_ledger(books(repo), "biz")
    day = out["previews"][0][:10]
    assert not ledger.locked(core.date_of(day)) and day >= "2025-01-01"


@pytest.mark.parametrize("account", ["Assets:Bank:1234", "Expenses:Taxes:2026", "Assets:US:401k"])
def test_a_part_that_starts_with_a_digit_is_an_account(repo, account):
    assert run("accounts.add", repo, book="biz", account=account, open_date="2025-01-01")["ok"]


# The run summary and the NOT MAPPED summary


def test_a_real_run_has_a_summary_in_words():
    r = Report(ok=True, run="r1", status="ok", steps=[{"id": "bank", "status": "ok", "counts": {"new": 12}},
                                                    {"id": "card", "status": "ok", "counts": {"new": 3}}],
               needs_decision=[{}, {}], commit="abc1234")
    text = run_summary(r)
    assert text == ("Ran 2 steps (ok): 15 new lines added, 2 waiting for a decision (review.list). Commit abc1234.")
    assert run_summary(Report(ok=True, run="", status="nothing due")) == "No step was due, so none ran (nothing due)."


def test_not_mapped_rows_point_to_mapping_set_with_the_step_and_the_key():
    alert = ("NOT MAPPED: CSV account 'Joint Checking': 3 rows not read. Map it with mapping.set (accounts: the "
             "account key -> an Assets or Liabilities account), or list it in ignore_accounts.")
    text = summary("bank", "csv", StepRun(report={"new": 0, "unmapped_rows": 3, "alerts": [alert]}), True)
    assert "nothing new" not in text and "nothing read: 3 rows of 1 account not mapped yet ('Joint Checking')" in text
    example = json.dumps({"step": "bank", "accounts": {"Joint Checking": "Assets:Bank:Checking"}})
    assert f"bookbot mapping.set --json '{example}'" in text and "sources.yaml" not in text


def test_the_history_says_what_the_undo_button_does(repo):
    path = repo / LEDGER / "2025.beancount"
    path.write_text(path.read_text(encoding="utf-8") + "\n; a note\n", encoding="utf-8", newline="\n")
    commit_all(repo, "a note")
    assert ops.run("history.list", {"root": str(repo)})["undo_label"] == "Undo"
    assert ops.run("changes.undo", {"root": str(repo), "dry_run": False})["label"] == "Undo"
    assert ops.run("history.list", {"root": str(repo)})["undo_label"] == "Put it back"
