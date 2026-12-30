"""cash.add: cash that was spent, what became of a withdrawal at the bank, and the counted wallet. Every name and amount
is invented."""

import datetime as dt
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from beancount import loader
from beancount.core import data

from bookbot import catalog, ops
from bookbot.edit import core
from bookbot.edit import ops as edit_ops
from bookbot.ops import OpError
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
BANK, CASH, FOOD, LOST = "Assets:Bank:Checking", "Assets:Cash", "Expenses:Groceries", "Expenses:Cash:Untracked"
OPENS = """2025-01-01 open Expenses:Uncategorized USD
2025-01-01 open Expenses:Groceries USD
2025-01-01 open Expenses:Household USD
2025-01-01 open Income:Uncategorized USD
"""
LINES = f'''
2025-12-10 ! "ATM 0042 MAIN ST" "Cash withdrawal"
  import-id: "atm"
  {BANK}  -100.00 USD
  Expenses:Uncategorized  100.00 USD

2025-12-11 ! "Payroll" ""
  import-id: "pay"
  {BANK}  900.00 USD
  Income:Uncategorized  -900.00 USD
'''


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def append(path: Path, text: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    root = copy_repo(FIXTURE, tmp_path_factory.mktemp("template") / "repo")
    ledger = root / "biz/ledger"
    append(ledger / "accounts.beancount", OPENS)
    append(ledger / "2025.beancount", LINES)
    append(ledger / "locks.beancount", '\n2025-04-05 custom "period-close" "2025-03"\n')
    (root / ".gitignore").write_text(".ingest/\n*.picklecache\n", encoding="utf-8", newline="\n")
    git(root, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                       ("core.autocrlf", "false")):
        git(root, "config", key, value)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def repo(template, tmp_path, monkeypatch):
    """A book with no cash account and no untracked category yet. Today is 2025-12-17."""
    root = tmp_path / "repo"
    shutil.copytree(template, root, symlinks=True)
    assert git(root, "status", "--porcelain") == ""  # And the index knows the files of the copy.
    monkeypatch.chdir(root)
    monkeypatch.setattr(core, "today", lambda: dt.date(2025, 12, 17))
    catalog.load_operations(root)
    return root


def cash(root: Path, dry_run: bool = False, **inp) -> dict:
    return ops.call("cash.add", {"root": str(root), "book": "biz", "commit": True, "dry_run": dry_run, **inp},
                    confirm="CASH")


def book(root: Path) -> list:
    entries, errors, _ = loader.load_file(str(root / "biz/main.beancount"))
    assert errors == [], errors
    return entries


def balance(root: Path, account: str) -> Decimal:
    return sum((p.units.number for e in book(root) if isinstance(e, data.Transaction) for p in e.postings
                if p.account == account), Decimal(0))


def spend(root: Path, amount: str = "60.00", **more) -> dict:
    return cash(root, **{"amount": amount, "payee": "Farmers market", "category": FOOD, **more})


def test_withdraw_spend_and_count(repo):
    """Withdraw 100, spend 60 in cash, count 25: 15 is untracked, and 75 was spent in all."""
    out = cash(repo, import_id="atm", settle="wallet")
    assert out["ok"] and out["committed"], out["summary"]
    assert out["sentences"] == [
        "ATM 0042 MAIN ST, $100.00, Dec 10: goes into your wallet (Cash). This makes the new account Cash."]
    assert sorted(out["files"]) == ["biz/ledger/2025.beancount", "biz/ledger/accounts.beancount"]
    assert balance(repo, CASH) == 100 and balance(repo, "Expenses:Uncategorized") == 0
    out = spend(repo)
    assert out["sentences"] == ["Add $60.00 in cash to Farmers market on Dec 17, for Groceries."]
    assert out["warnings"] == []
    out = cash(repo, counted="25")
    assert out["sentences"] == ["The books say $40.00 in cash, and you counted $25.00. The $15.00 that is missing goes "
                                "to Untracked."]
    assert (balance(repo, CASH), balance(repo, LOST), balance(repo, FOOD)) == (25, 15, 60)
    counted = next(e for e in book(repo) if isinstance(e, data.Transaction) and e.payee == "Cash count")
    assert counted.date == dt.date(2025, 12, 17) and counted.flag == "*" and len(counted.postings) == 2


def test_the_operation_has_its_word_and_surfaces(repo):
    spec = ops._REGISTRY["cash.add"]
    assert spec.confirm == "CASH" and spec.surfaces == {"cli", "mcp", "api"} and spec.writes
    with pytest.raises(OpError, match="'CASH'"):
        ops.call("cash.add", {"root": str(repo), "counted": "1", "dry_run": False}, confirm="ADD")


# Spending


def test_a_dry_run_writes_nothing_and_a_split_is_booked_on_its_parts(repo):
    parts = [{"category": FOOD, "amount": "10"}, {"category": "Expenses:Household", "amount": "2.50"}]
    before = git(repo, "status", "--porcelain")
    dry = cash(repo, dry_run=True, amount="12.50", payee="Market", splits=parts, note="Eggs", date="2025-12-15")
    assert dry["ok"] and git(repo, "status", "--porcelain") == before
    assert dry["sentences"] == ["Add $12.50 in cash to Market on Dec 15, for Groceries ($10.00) and Household ($2.50). "
                                "This makes the new account Cash."]
    assert "2025-12-15  Market / Eggs  Expenses:Groceries 10.00 USD; Expenses:Household 2.50 USD; Assets:Cash -12.50 " \
           "USD" in dry["previews"]
    assert cash(repo, amount="12.50", payee="Market", splits=parts, note="Eggs", date="2025-12-15")["written"]
    e = next(e for e in book(repo) if isinstance(e, data.Transaction) and e.payee == "Market")
    assert [(p.account, p.units.number) for p in e.postings] == [
        (FOOD, Decimal("10.00")), ("Expenses:Household", Decimal("2.50")), (CASH, Decimal("-12.50"))]
    assert e.narration == "Eggs" and e.date == dt.date(2025, 12, 15)


@pytest.mark.parametrize("inp, why", [
    ({}, "give amount"),
    ({"amount": "0"}, "more than 0"),
    ({"amount": "-5"}, "more than 0"),
    ({"amount": "5.001"}, "more than 2 digits"),
    ({"amount": "5", "category": ""}, "say what the cash was for"),
    ({"amount": "5", "splits": [{"category": FOOD, "amount": "5"}]}, "one of the two"),
    ({"amount": "5", "category": "", "splits": [{"category": FOOD, "amount": "4"}]}, "1.00 is left"),
    ({"amount": "5", "category": "Expenses:Nope"}, "not an account"),
    ({"amount": "5", "category": "Income:Consulting"}, "not a category of spending"),
    ({"amount": "5", "category": BANK}, "not a category of spending"),
    ({"amount": "5", "category": "Expenses:Uncategorized"}, "choose a category"),
    ({"amount": "5", "payee": ""}, "payee is empty"),
    ({"amount": "5", "date": "2025-03-10"}, "2025-03 is a locked month"),
    ({"amount": "5", "date": "2024-03-10"}, "2024 is a locked year"),
    ({"amount": "5", "cash_account": BANK}, "not a cash account"),
    ({"amount": "5", "settle": "wallet"}, "settle does not go with amount"),
    ({"amount": "5", "counted": "5"}, "amount.* not go with counted"),
])
def test_a_bad_cash_payment_is_refused(repo, inp, why):
    data_in = {"payee": "Market", "category": FOOD, **inp} if inp else {}
    with pytest.raises(OpError, match=why):
        cash(repo, **data_in)
    assert git(repo, "status", "--porcelain") == ""


def test_another_cash_account_and_its_currency(repo):
    append(repo / "biz/ledger/accounts.beancount",
           "2025-01-01 open Assets:Cash:Euro EUR\n2025-01-01 open Expenses:Trip\n")
    out = cash(repo, amount="9", payee="Cafe", category="Expenses:Trip", cash_account="Assets:Cash:Euro", commit=False)
    assert out["written"] and "€9.00" in out["sentences"][0]
    assert balance(repo, "Assets:Cash:Euro") == -9


def test_the_same_key_adds_nothing_the_second_time(repo, monkeypatch):
    assert spend(repo, key="web-1")["committed"]
    head = git(repo, "rev-parse", "HEAD")
    out = spend(repo, key="web-1")
    assert out["ok"] and not out["written"] and git(repo, "rev-parse", "HEAD") == head
    assert "in the books already" in out["sentences"][0]
    monkeypatch.setattr(core, "today", lambda: dt.date(2025, 12, 18))
    assert not spend(repo, key="web-1")["written"]  # Sent again after midnight, with no date.
    with pytest.raises(OpError, match="belongs to another cash entry"):
        spend(repo, key="web-1", date="2025-12-18")
    assert spend(repo)["committed"] and balance(repo, CASH) == -120  # With no key it is a second payment.


# A withdrawal at the bank


def test_a_withdrawal_spent_on_one_thing(repo):
    out = cash(repo, import_id="atm", settle="spent", category=FOOD, payee="Farmers market")
    assert out["committed"] and out["files"] == ["biz/ledger/2025.beancount"]
    e = next(e for e in book(repo) if (e.meta or {}).get("import-id") == "atm")
    assert [(p.account, p.units.number) for p in e.postings] == [(BANK, Decimal("-100.00")), (FOOD, Decimal("100.00"))]
    assert e.flag == "*" and e.meta["bank-payee"] == "ATM 0042 MAIN ST" and e.date == dt.date(2025, 12, 10)
    again = cash(repo, import_id="atm", settle="spent", category=FOOD, payee="Farmers market")
    assert again["ok"] and not again["written"]


@pytest.mark.parametrize("untracked", [LOST, "Expenses:Fun-Money"])
def test_a_withdrawal_that_nobody_remembers_opens_its_category(repo, untracked):
    more = {} if untracked == LOST else {"untracked": untracked}
    out = cash(repo, import_id="atm", settle="untracked", **more)
    assert out["committed"] and "This makes the new account" in out["sentences"][0]
    opened = next(e for e in book(repo) if isinstance(e, data.Open) and e.account == untracked)
    assert opened.date <= dt.date(2025, 12, 10) and balance(repo, untracked) == 100
    assert git(repo, "rev-list", "--count", "HEAD").strip() == "2"  # The account and the line in one commit.


def test_a_check_that_fails_opens_no_account(repo, monkeypatch):
    monkeypatch.setattr(core, "check_all_now", lambda books: ["biz load: boom"])
    out = cash(repo, import_id="atm", settle="wallet")
    assert not out["ok"] and git(repo, "status", "--porcelain") == ""
    assert "Assets:Cash" not in (repo / "biz/ledger/accounts.beancount").read_text(encoding="utf-8")


@pytest.mark.parametrize("inp, why", [
    ({"import_id": "nope", "settle": "wallet"}, "no withdrawal with the import_id"),
    ({"import_id": "pay", "settle": "wallet"}, "not a withdrawal"),
    ({"import_id": "atm"}, "say with settle"),
    ({"import_id": "atm", "settle": "spent"}, "give the category"),
    ({"import_id": "atm", "settle": "wallet", "category": FOOD}, "give the category"),
    ({"import_id": "atm", "settle": "spent", "category": BANK}, "must be an Expenses account"),
    ({"import_id": "atm", "settle": "untracked", "untracked": "Income:Consulting"}, "must be an Expenses account"),
    ({"import_id": "atm", "settle": "wallet", "amount": "5"}, "amount does not go with"),
    ({"import_id": "atm", "settle": "wallet", "was": {"date": "2025-12-10", "amount": "-90"}}, "not as you saw it"),
])
def test_a_bad_settlement_is_refused(repo, inp, why):
    with pytest.raises(OpError, match=why):
        cash(repo, **inp)
    assert git(repo, "status", "--porcelain") == ""


# The counted wallet


def test_more_cash_than_the_books_say_and_a_count_that_agrees(repo):
    out = cash(repo, counted="30", note="Under the sofa")
    assert out["committed"] and "that is more comes off Untracked" in out["sentences"][0]
    assert (balance(repo, CASH), balance(repo, LOST)) == (30, -30)
    out = cash(repo, counted="30.00")
    assert out["ok"] and not out["written"] and "nothing changes" in out["sentences"][0]


def test_a_count_of_zero_in_a_book_with_no_wallet_opens_nothing(repo):
    out = cash(repo, counted="0")
    assert out["ok"] and not out["written"] and git(repo, "status", "--porcelain") == ""


def test_a_count_changes_no_older_entry(repo):
    spend(repo)
    path = repo / "biz/ledger/2025.beancount"
    before = path.read_text(encoding="utf-8")
    assert cash(repo, counted="10")["committed"]
    assert path.read_text(encoding="utf-8").startswith(before)


def test_a_count_of_a_past_day_leaves_later_payments_out(repo):
    spend(repo, date="2025-12-16")
    assert cash(repo, counted="20", date="2025-12-12")["committed"]
    assert balance(repo, CASH) == -40
    with pytest.raises(OpError, match="less than 0"):
        cash(repo, counted="-1")


# The two warnings


def test_a_withdrawal_that_was_booked_as_spending_warns_and_does_not_refuse(repo):
    cash(repo, import_id="atm", settle="spent", category=FOOD)
    out = spend(repo, dry_run=True)
    assert out["ok"] and len(out["warnings"]) == 1 and "would count twice" in out["warnings"][0]
    assert "Dec 10 ($100.00)" in out["warnings"][0] and not re.search(r"Expenses:", out["warnings"][0])
    assert spend(repo)["committed"]
    late = spend(repo, dry_run=True, date="2025-12-01")  # Before the withdrawal: not its money.
    assert not any("count twice" in w for w in late["warnings"])


def test_a_withdrawal_in_the_wallet_or_not_sorted_yet_gives_no_warning(repo):
    assert spend(repo, dry_run=True)["warnings"] == []
    cash(repo, import_id="atm", settle="wallet")
    assert spend(repo, dry_run=True)["warnings"] == []


@pytest.mark.parametrize("text, is_one", [
    ("ATM WITHDRAWAL 0042", True), ("Cash Withdrawal", True), ("WITHDRAWAL 12 MAIN ST", True), ("CASHPOINT", True),
    ("BRANCH WITHDRAWAL", True), ("ATMOSPHERE CAFE", False), ("ACH WITHDRAWAL INSURANCE", False),
    ("Cash and Carry", False),
])
def test_the_words_of_a_withdrawal(text, is_one):
    assert bool(edit_ops.WITHDRAWAL.search(text)) is is_one


@pytest.mark.parametrize("day, warns", [("2025-12-14", True), ("2025-12-13", False)])
def test_an_entry_that_looks_alike_warns_within_a_few_days(repo, day, warns):
    spend(repo)
    out = spend(repo, date=day)
    assert out["committed"] and any("looks like an entry" in w for w in out["warnings"]) is warns
    assert edit_ops.LIKE_DAYS == 3


def withdrawal_with_no_words(root: Path) -> None:
    path = root / "biz/ledger/2025.beancount"
    text = path.read_text(encoding="utf-8").replace('"ATM 0042 MAIN ST" "Cash withdrawal"', '"BANK 123" "W/D"')
    path.write_text(text, encoding="utf-8", newline="\n")
    git(root, "commit", "-q", "-a", "-m", "another bank")


def twice(out: dict) -> bool:
    return any("would count twice" in w for w in out["warnings"])


def test_a_withdrawal_that_a_person_settled_warns_with_no_word_for_it(repo):
    withdrawal_with_no_words(repo)
    assert cash(repo, import_id="atm", settle="spent", category=FOOD)["committed"]
    out = spend(repo, dry_run=True)
    assert out["ok"] and twice(out)
    e = next(e for e in book(repo) if (e.meta or {}).get("import-id") == "atm")
    assert e.meta["cash-settled"] == "spent"
    ops.run("tx.edit", {"root": str(repo), "book": "biz", "import_id": "atm", "payee": "Shopping", "narration": "Food",
                        "commit": True, "dry_run": False})
    assert twice(spend(repo, dry_run=True))  # A new name does not hide it.
    assert cash(repo, import_id="atm", settle="wallet")["committed"]
    assert not twice(spend(repo, dry_run=True))  # Now it is in the wallet.


def test_a_withdrawal_that_was_sorted_before_is_marked_when_it_is_settled(repo):
    withdrawal_with_no_words(repo)
    ops.run("review.decide", {"root": str(repo), "book": "biz", "commit": True, "dry_run": False,
                              "decisions": [{"import_id": "atm", "account": FOOD}]})
    assert not twice(spend(repo, dry_run=True))  # Nobody said that it is cash.
    out = cash(repo, import_id="atm", settle="spent", category=FOOD)
    assert out["committed"] and out["sentences"] == ["BANK 123, $100.00, Dec 10: is marked as a cash withdrawal."]
    assert twice(spend(repo, dry_run=True))
    assert not cash(repo, import_id="atm", settle="spent", category=FOOD)["written"]


@pytest.mark.parametrize("change, warns", [({"payee": "Shopping", "note": "Food"}, True), ({"category": CASH}, False)])
def test_a_plan_that_changes_the_withdrawal_is_judged_by_what_it_leaves(repo, change, warns):
    assert cash(repo, import_id="atm", settle="spent", category=FOOD)["committed"]
    append(repo / "biz/ledger/accounts.beancount", "2025-01-01 open Assets:Cash USD\n")
    git(repo, "commit", "-q", "-a", "-m", "a wallet")
    out = ops.run("plan.apply", {"root": str(repo), "book": "biz", "edits": [
        {"import_id": "atm", "was": {"date": "2025-12-10", "amount": "-100.00"}, **change}],
        "cash": [{"key": "k", "amount": "60", "payee": "Farmers market", "category": FOOD}]})
    assert out["ok"], out["summary"]
    assert twice(out) is warns


@pytest.mark.parametrize("order", [1, -1])
def test_the_warning_of_an_entry_that_looks_alike_says_the_total_of_a_split(repo, order):
    assert spend(repo, amount="20")["committed"]
    parts = [{"category": FOOD, "amount": "5"}, {"category": "Expenses:Household", "amount": "15"}][::order]
    out = spend(repo, dry_run=True, amount="20", category="", splits=parts)
    (text,) = [w for w in out["warnings"] if "looks like an entry" in w]
    assert "Farmers market, 20.00 USD" in text


@pytest.mark.parametrize("change", [{"payee": "Other"}, {"category": "Expenses:Household"}, {"note": "Eggs"},
                                    {"category": "Expenses:DoesNotExist"}, {"amount": "61"},
                                    {"category": "", "splits": [{"category": FOOD, "amount": "50"},
                                                                {"category": "Expenses:Household", "amount": "10"}]}])
def test_a_key_that_is_used_for_another_payment_is_refused(repo, change):
    assert spend(repo, key="web-1")["committed"]
    before = git(repo, "rev-parse", "HEAD")
    with pytest.raises(OpError, match="belongs to another cash entry"):
        spend(repo, key="web-1", **change)
    assert git(repo, "rev-parse", "HEAD") == before and git(repo, "status", "--porcelain") == ""


def test_a_split_payment_sent_again_adds_nothing_and_a_copied_key_is_refused(repo):
    parts = [{"category": FOOD, "amount": "5"}, {"category": "Expenses:Household", "amount": "10"},
             {"category": FOOD, "amount": "5"}]
    more = {"key": "k", "amount": "20", "category": "", "note": "Eggs"}
    assert spend(repo, splits=parts, **more)["committed"]
    assert not spend(repo, splits=parts[::-1], **more)["written"]
    path = repo / "biz/ledger/2025.beancount"
    text = path.read_text(encoding="utf-8")
    append(path, "\n" + text[text.index('2025-12-17 * "Farmers market"'):])
    with pytest.raises(OpError, match="2 entries of the book have the key 'k'"):
        spend(repo, splits=parts, **more)


# A withdrawal that is spent in part


HOME = "Expenses:Household"
WAS = {"date": "2025-12-10", "amount": "-100.00"}


def split_plan(root: Path, parts: dict[str, str], *, dry_run: bool, cash_too: bool = False, **more) -> dict:
    row = {"key": "k", "amount": "60", "payee": "Farmers market", "category": FOOD}
    return ops.call("plan.apply", {"root": str(root), "book": "biz", "dry_run": dry_run, "edits": [{
        "import_id": "atm", "was": WAS, "splits": [{"category": a, "amount": n} for a, n in parts.items()], **more}],
        "cash": [row] if cash_too else []}, confirm="APPLY")


@pytest.fixture
def wallet(repo):
    append(repo / "biz/ledger/accounts.beancount", "2025-01-01 open Assets:Cash USD\n")
    git(repo, "commit", "-q", "-a", "-m", "a wallet")
    return repo


@pytest.mark.parametrize("settled", [True, False])
def test_the_spent_part_of_a_withdrawal_warns(wallet, settled):
    if settled:
        withdrawal_with_no_words(wallet)  # Only the mark of the settlement says that it is cash.
        assert cash(wallet, import_id="atm", settle="spent", category=FOOD)["committed"]
    parts = {FOOD: "60", CASH: "40"}
    (warning,) = [w for w in split_plan(wallet, parts, dry_run=True, cash_too=True)["warnings"] if "count twice" in w]
    assert split_plan(wallet, parts, dry_run=False)["committed"]
    (again,) = [w for w in spend(wallet, dry_run=True)["warnings"] if "count twice" in w]
    assert again == warning and "$60.00 of the cash withdrawal of Dec 10 ($100.00)" in warning
    assert "(Groceries)" in warning and spend(wallet)["committed"]


def test_the_parts_of_a_withdrawal_that_are_spent_are_added_up(wallet):
    assert split_plan(wallet, {FOOD: "30", HOME: "20.50", CASH: "49.50"}, dry_run=False)["committed"]
    (warning,) = [w for w in spend(wallet, dry_run=True)["warnings"] if "count twice" in w]
    assert "$50.50 of the cash withdrawal" in warning and "(Groceries and Household)" in warning


def test_a_withdrawal_that_is_all_in_the_wallet_does_not_warn(wallet):
    assert not twice(split_plan(wallet, {CASH: "100"}, dry_run=True, cash_too=True))
    assert split_plan(wallet, {CASH: "100"}, dry_run=False)["committed"]
    assert not twice(spend(wallet, dry_run=True))


# The mark of a settlement


def noted(root: Path, value: str) -> None:
    path = root / "biz/ledger/2025.beancount"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('import-id: "atm"\n', f'import-id: "atm"\n  cash-settled: {value}\n'),
                    encoding="utf-8", newline="\n")
    git(root, "commit", "-q", "-a", "-m", "a note")


def test_a_text_of_a_person_under_the_name_of_the_mark_stays(repo):
    noted(repo, '"talked to Sam about it" ; ask again')
    path = repo / "biz/ledger/2025.beancount"
    before = path.read_bytes()
    with pytest.raises(OpError, match="metadata `cash-settled` with a text that bookbot did not write"):
        cash(repo, import_id="atm", settle="spent", category=FOOD)
    assert path.read_bytes() == before and git(repo, "status", "--porcelain") == ""


def test_a_note_after_the_mark_stays_when_it_changes(repo):
    noted(repo, '"spent" ; the receipt')
    assert cash(repo, import_id="atm", settle="wallet")["committed"]
    text = (repo / "biz/ledger/2025.beancount").read_text(encoding="utf-8")
    assert '  cash-settled: "wallet" ; the receipt\n' in text
    assert not cash(repo, import_id="atm", settle="wallet")["written"]


# A starting balance


def start(root: Path, *postings: tuple[str, str]) -> dict:
    return ops.call("tx.add", {"root": str(root), "book": "biz", "date": "2025-12-01", "payee": "Starting balance",
                               "postings": [{"account": a, "amount": n} for a, n in postings], "commit": True,
                               "dry_run": False}, confirm="ADD")


def test_an_account_can_start_with_nothing(repo):
    """The one entry with an amount of 0: it says that an account was empty on its first day."""
    accounts = repo / "biz/ledger/accounts.beancount"
    if "open Equity:Opening-Balances" not in accounts.read_text(encoding="utf-8"):
        append(accounts, "2025-01-01 open Equity:Opening-Balances USD\n")
        git(repo, "commit", "-q", "-a", "-m", "an account")
    assert start(repo, (BANK, "0.00"), ("Equity:Opening-Balances", "0.00"))["committed"]
    [e] = [e for e in book(repo) if isinstance(e, data.Transaction) and e.payee == "Starting balance"]
    assert [p.units.number for p in e.postings] == [0, 0]
    for postings in (((BANK, "0"), (FOOD, "0")), (("Equity:Opening-Balances", "0"), (FOOD, "0")),
                     ((BANK, "0"), ("Equity:Opening-Balances", "0"), (FOOD, "0"))):
        with pytest.raises(OpError, match="the amount is 0"):
            start(repo, *postings)
