"""plan.apply: many changes in one write and one commit. All or nothing, safe to send again, and said in plain words.
Every name and amount is invented."""

import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from beancount import loader
from beancount.core import data

from bookbot import catalog, checks, ops, platform
from bookbot.config import load_books
from bookbot.edit import core
from bookbot.edit import ops as edit_ops
from bookbot.ops import OpError
from bookbot.pipeline import gitfiles
from bookbot.rules import Candidate, load_yaml
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
TODAY = "2025-12-17"
BANK, FOOD, HOME = "Assets:Bank:Checking", "Expenses:Groceries", "Expenses:Household"
ACCOUNT_SYNTAX = re.compile(r"\b(Assets|Liabilities|Equity|Income|Expenses):")
OPENS = """2025-01-01 open Expenses:Uncategorized USD
2025-01-01 open Income:Uncategorized USD
2025-01-01 open Expenses:Hobbies USD
2025-01-01 open Expenses:Groceries USD
2025-01-01 open Expenses:Household USD
2025-01-01 open Assets:Cash USD
2025-01-01 open Assets:Euro EUR
2025-01-01 open Assets:Broker
2025-01-01 open Equity:Exchange
2025-01-01 open Assets:Transfers:Card-Payments USD
"""
LINES = '''
2025-03-20 ! "MARCH STORE" "Closed"
  import-id: "march"
  Assets:Cash                      -12.00 USD
  Expenses:Uncategorized            12.00 USD

2025-10-12 ! "NEW HOBBY SHOP" "Card purchase"
  import-id: "shop"
  Assets:Bank:Checking             -38.99 USD
  Expenses:Uncategorized            38.99 USD

2025-10-13 ! "Corner Market" "Groceries?"
  import-id: "market"
  Assets:Bank:Checking             -21.40 USD
  Expenses:Uncategorized            21.40 USD

2025-10-14 ! "Corner Market" "Returned a lamp"
  import-id: "refund"
  Assets:Bank:Checking              50.00 USD
  Income:Uncategorized             -50.00 USD

2025-10-15 * "Fund" "Bought"
  import-id: "invest"
  Assets:Bank:Checking            -100.00 USD
  Assets:Broker                      1 FUND {100.00 USD}

2025-10-16 * "Trip" "Hotel"
  import-id: "priced"
  Assets:Bank:Checking             -11.00 USD
  Expenses:Hobbies                  10.00 EUR @ 1.10 USD

2025-10-17 * "Kiosk" "Paper"
  Assets:Bank:Checking              -3.00 USD
  Expenses:Hobbies                   3.00 USD
'''


# Each imported line as review.list and tx.find show it: the start of an edit of a plan.
SEEN = {name: {"import_id": name, "was": {"date": day, "amount": amount}} for name, day, amount in (
    ("march", "2025-03-20", "-12.00"), ("shop", "2025-10-12", "-38.99"), ("market", "2025-10-13", "-21.40"),
    ("refund", "2025-10-14", "50.00"), ("invest", "2025-10-15", "-100.00"), ("priced", "2025-10-16", "-11.00"),
    ("two", "2025-10-18", "-11.00"), ("staged", "2025-10-20", "-9.00"))}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def append(path: Path, text: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")


def commit_all(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    root = copy_repo(FIXTURE, tmp_path_factory.mktemp("template") / "repo")
    ledger = root / "biz/ledger"
    append(ledger / "accounts.beancount", OPENS.replace("open Expenses:Hobbies USD", "open Expenses:Hobbies"))
    append(ledger / "2025.beancount", LINES)
    append(ledger / "locks.beancount", '\n2025-04-05 custom "period-close" "2025-03"\n')
    (ledger / "rules").mkdir()
    (ledger / "rules/categorize.yaml").write_text("# Mine.\nrules: []\n", encoding="utf-8", newline="\n")
    (root / ".gitignore").write_text(".ingest/\n*.picklecache\n", encoding="utf-8", newline="\n")
    git(root, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                       ("core.autocrlf", "false")):
        git(root, "config", key, value)
    commit_all(root, "init")
    return root


@pytest.fixture
def repo(template, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    shutil.copytree(template, root, symlinks=True)
    assert git(root, "status", "--porcelain") == ""  # And the index knows the files of the copy.
    monkeypatch.chdir(root)
    monkeypatch.setattr(core, "today", lambda: dt.date.fromisoformat(TODAY))
    catalog.load_operations(root)
    return root


def apply(root: Path, surface: str = "api", **plan) -> dict:
    return ops.call("plan.apply", {"root": str(root), "book": "biz", **plan}, surface=surface, confirm="APPLY")


def book(root: Path) -> list:
    entries, errors, _ = loader.load_file(str(root / "biz/main.beancount"))
    assert errors == [], errors
    return [e for e in entries if isinstance(e, data.Transaction)]


def by_import(root: Path, import_id: str):
    return next(e for e in book(root) if e.meta.get("import-id") == import_id)


def legs(e) -> dict[str, Decimal]:
    return {p.account: p.units.number for p in e.postings}


def state(root: Path) -> tuple:
    """The bytes of each file, HEAD, and what git says of the work tree and the index."""
    files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*")
             if p.is_file() and not {".git", ".ingest"} & set(p.relative_to(root).parts)
             and not p.name.endswith(".picklecache")}
    return files, git(root, "rev-parse", "HEAD"), git(root, "status", "--porcelain")


FULL = {
    "categories": [{"account": "Expenses:Pets", "note": "Food and the vet"}],
    "edits": [{**SEEN["shop"], "category": "Expenses:Pets", "payee": "Hobby shop"},
              {**SEEN["market"], "splits": [{"category": FOOD, "amount": "20"},
                                                 {"category": HOME, "amount": "1.4"}]},
              {**SEEN["refund"], "category": HOME, "note": "The lamp"}],
    "cash": [{"key": "k-1", "amount": "7.50", "payee": "Bakery", "category": FOOD, "date": "2025-12-16"}],
    "rules": [{"import_id": "shop", "category": "Expenses:Pets"}],
}


def test_a_plan_is_one_load_one_check_one_write_and_one_commit(repo, monkeypatch):
    before = git(repo, "rev-list", "--count", "HEAD")
    loads, all_checks = [], []
    load, check = core.load_ledger, core.check_all_now
    monkeypatch.setattr(core, "load_ledger", lambda *a: loads.append(1) or load(*a))
    monkeypatch.setattr(core, "check_all_now", lambda *a: all_checks.append(1) or check(*a))
    out = apply(repo, **FULL, dry_run=False)
    assert out["ok"] and out["written"] and out["committed"], out["summary"]
    assert (len(loads), len(all_checks)) == (1, 1)
    assert int(git(repo, "rev-list", "--count", "HEAD")) == int(before) + 1
    assert git(repo, "status", "--porcelain") == ""
    assert sorted(git(repo, "show", "--name-only", "--format=", "HEAD").split()) == sorted(out["files"]) == [
        "biz/ledger/2025.beancount", "biz/ledger/accounts.beancount", "biz/ledger/rules/categorize.yaml"]
    shop, market, refund = (by_import(repo, i) for i in ("shop", "market", "refund"))
    assert legs(shop)["Expenses:Pets"] == Decimal("38.99") and (shop.flag, shop.payee) == ("*", "Hobby shop")
    assert shop.meta["bank-payee"] == "NEW HOBBY SHOP" and shop.meta["decided"] == TODAY
    assert legs(market) == {BANK: Decimal("-21.40"), FOOD: Decimal("20.00"), HOME: Decimal("1.40")}
    assert legs(refund) == {BANK: Decimal("50.00"), HOME: Decimal("-50.00")} and refund.narration == "The lamp"
    bakery = next(e for e in book(repo) if e.payee == "Bakery")
    assert legs(bakery) == {FOOD: Decimal("7.50"), "Assets:Cash": Decimal("-7.50")}
    assert bakery.meta["cash-key"] == "k-1" and "import-id" not in bakery.meta
    rules = (repo / "biz/ledger/rules/categorize.yaml").read_text(encoding="utf-8")
    assert 'payee_exact: "NEW HOBBY SHOP"' in rules and rules.startswith("# Mine.\n")  # The text of the bank.
    assert ops.run("changes.undo", {"root": str(repo), "expect": out["committed"], "dry_run": False})["ok"]
    assert git(repo, "diff", "HEAD~2", "--stat") == ""  # One undo takes the whole plan back.


def test_the_dry_run_says_it_in_plain_english_and_writes_nothing(repo):
    before = state(repo)
    out = apply(repo, **FULL)
    assert out["ok"] and out["dry_run"] and state(repo) == before
    assert out["sentences"] == [
        "Make a new category: Pets.",
        'NEW HOBBY SHOP, $38.99, Oct 12: goes to Pets and gets the name "Hobby shop".',
        "Corner Market, $21.40, Oct 13: is split: $20.00 to Groceries and $1.40 to Household.",
        'Corner Market, $50.00, Oct 14: is a refund, and goes to Household and gets the note "The lamp".',
        "Add $7.50 in cash to Bakery on Dec 16, for Groceries.",
        'Always sort "NEW HOBBY SHOP" into Pets, on any card or account. It would have matched 1 line of the past, and '
        "it changes none of them."]
    assert not any(ACCOUNT_SYNTAX.search(s) for s in [*out["sentences"], *out["warnings"]])
    assert [r["status"] for r in out["rows"]] == ["change"] * 6 and out["refused"] == []
    assert "open 1 new category, change 3 entries, add 1 cash entry and add 1 rule in 3 files and commit it" in \
        out["summary"]


def test_the_same_plan_again_is_done_already_and_makes_no_commit(repo):
    assert apply(repo, **FULL, dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, **FULL, dry_run=False)
    assert out["ok"] and not out["written"] and not out["committed"] and state(repo) == before
    assert [r["status"] for r in out["rows"]] == ["done"] * 6 and out["summary"].startswith("Nothing is left to do")
    more = {**FULL, "cash": [*FULL["cash"], {**FULL["cash"][0], "key": "k-2", "amount": "1.00"}]}
    out = apply(repo, **more, dry_run=False)
    assert out["committed"] and [r["status"] for r in out["rows"]].count("done") == 6
    assert out["files"] == ["biz/ledger/2025.beancount"] and "6 rows are done already." in out["sentences"]


def test_a_key_of_another_cash_entry_is_refused(repo):
    row = FULL["cash"][0]
    apply(repo, cash=[row], dry_run=False)
    out = apply(repo, cash=[{**row, "amount": "8.00"}], dry_run=False)
    assert not out["ok"] and "belongs to another cash entry" in out["refused"][0]["text"]
    out = apply(repo, cash=[{**row, "key": "a"}, {**row, "key": "a"}])
    assert "two rows of the plan have the key 'a'" in out["refused"][0]["text"]
    assert "the key must be" in apply(repo, cash=[{**row, "key": "no spaces"}])["refused"][0]["text"]


# All or nothing


def many(root: Path, n: int) -> None:
    append(root / "biz/ledger/2025.beancount", "".join(
        f'\n2025-11-{1 + i % 28:02d} ! "Shop {i}" "Line"\n  import-id: "n{i}"\n  {BANK}  -{i + 1}.00 USD\n'
        f"  Expenses:Uncategorized  {i + 1}.00 USD\n" for i in range(n)))
    commit_all(root, "more lines")


def nth(i: int) -> dict:
    """The line i of many(), as SEEN."""
    return {"import_id": f"n{i}", "was": {"date": f"2025-11-{1 + i % 28:02d}", "amount": f"-{i + 1}.00"}}


def test_two_hundred_rows_with_the_last_one_bad_change_nothing(repo):
    many(repo, 200)
    before = state(repo)
    rows = [{**nth(i), "category": FOOD} for i in range(200)]
    out = apply(repo, edits=[*rows[:199], {**rows[199], "category": "Expenses:Nope"}], dry_run=False)
    assert not out["ok"] and state(repo) == before
    assert [r["row"] for r in out["refused"]] == ["edit 200"] and "Expenses:Nope" in out["refused"][0]["text"]
    assert "1 of 200 rows cannot be done. Edit 200:" in out["summary"] and out["files"] == []
    out = apply(repo, edits=rows, dry_run=False)
    assert out["committed"] and sum(core.waiting(e) for e in book(repo)) == 4  # The lines of the fixture.
    assert git(repo, "rev-list", "--count", "HEAD").strip() == "3"


def test_each_refused_row_is_named(repo):
    out = apply(repo, categories=[{"account": "Assets:Bank:Other"}],
                edits=[{**SEEN["shop"], "import_id": "nope", "category": FOOD}, {**SEEN["shop"], "category": FOOD},
                       {**SEEN["shop"], "payee": "X"}, {**SEEN["market"]}])
    assert [r["row"] for r in out["refused"]] == ["category 1", "edit 1", "edit 3", "edit 4"]
    assert "two rows of the plan name the entry" in out["refused"][2]["text"]
    assert "changes nothing" in out["refused"][3]["text"] and len(out["problems"]) == 4


def test_a_check_that_fails_puts_every_file_back(repo, monkeypatch):
    before = state(repo)
    monkeypatch.setattr(core, "check_all_now", lambda books: ["biz load: boom"])
    out = apply(repo, **FULL, dry_run=False)
    assert not out["ok"] and not out["written"] and "boom" in out["summary"] and state(repo) == before


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX shell hook")
def test_a_hook_that_refuses_the_commit_puts_every_file_back(repo):
    hook = repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'not today' >&2\nexit 1\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    before = state(repo)
    out = apply(repo, **FULL, dry_run=False)
    assert not out["ok"] and not out["committed"] and "not today" in out["summary"] and state(repo) == before


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit, RuntimeError])
def test_a_stop_between_the_write_and_the_commit_puts_every_file_back(repo, monkeypatch, stop):
    before, real = state(repo), core.git

    def stopped(root, *args, **kw):
        if args[0] == "commit":
            raise stop("now")
        return real(root, *args, **kw)

    monkeypatch.setattr(core, "git", stopped)
    with pytest.raises(stop):
        apply(repo, **FULL, dry_run=False)
    assert state(repo) == before  # The index too: nothing stays staged.


def test_a_stop_after_the_commit_keeps_it(repo, monkeypatch):
    real = core.git

    def stopped(root, *args, **kw):
        out = real(root, *args, **kw)
        if args[0] == "commit":
            raise KeyboardInterrupt
        return out

    monkeypatch.setattr(core, "git", stopped)
    with pytest.raises(KeyboardInterrupt):
        apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)
    assert git(repo, "status", "--porcelain") == "" and legs(by_import(repo, "shop"))[FOOD] == Decimal("38.99")


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM ends a Windows process at once, with no handler")
def test_a_terminated_process_puts_every_file_back(repo):
    """The real process: a hook sends SIGTERM to bookbot while git makes the commit."""
    hook = repo / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text('#!/bin/sh\n: > .git/reached\nkill -TERM "$(cat .git/pid)"\nsleep 5\n', encoding="utf-8",
                    newline="\n")
    hook.chmod(0o755)
    before = state(repo)
    code = ("import os, pathlib, sys; pathlib.Path('.git/pid').write_bytes(b'%d' % os.getpid());"
            "from bookbot.__main__ import main; sys.exit(main())")
    plan = json.dumps({"book": "biz", "edits": [{**SEEN["shop"], "category": FOOD}]})
    done = subprocess.run([sys.executable, "-c", code, "plan.apply", "--json", plan, "--no-dry-run", "--confirm",
                           "APPLY"], cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=120, check=False)
    assert (repo / ".git/reached").exists()
    assert done.returncode == 128 + signal.SIGTERM, done.stdout + done.stderr
    assert state(repo) == before


def test_a_plan_that_a_killed_process_left_uncommitted_says_so(repo):
    ops.call("review.decide", {"root": str(repo), "book": "biz", "dry_run": False, "decisions": [
        {"import_id": "shop", "account": FOOD}]}, confirm="DECIDE")  # The files that such a process leaves.
    assert git(repo, "status", "--porcelain").strip() == "M biz/ledger/2025.beancount"
    out = apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)
    assert out["ok"] and not out["committed"] and "not in a commit yet" in out["warnings"][0]


# The limit


@pytest.mark.parametrize("surface, most", [("api", 200), ("cli", 200), ("mcp", 15)])
def test_the_limit_of_rows_follows_the_surface(repo, surface, most):
    row = {"key": "k", "amount": "1", "payee": "P", "category": FOOD}
    with pytest.raises(OpError, match=f"has {most + 1} rows, and the most here is {most}"):
        apply(repo, surface, cash=[row] * most, categories=[{"account": "Expenses:Pets"}])


def test_an_unknown_surface_has_the_smallest_limit_and_the_input_cannot_name_one(repo):
    row = {"key": "k", "amount": "1", "payee": "P", "category": FOOD}
    plan = {"root": str(repo), "book": "biz", "cash": [row] * 16}
    with pytest.raises(OpError, match="the most here is 15"):
        ops.run("plan.apply", plan)
    with pytest.raises(OpError, match="surface: Extra inputs"):
        ops.run("plan.apply", {**plan, "surface": "cli"})
    assert ops.current_surface() == ""
    spec = ops._REGISTRY["plan.apply"]
    assert spec.confirm == "APPLY" and spec.surfaces == {"cli", "mcp", "api"}
    with pytest.raises(OpError, match="the most here is 15"):  # As the MCP server calls it.
        ops.as_tool(spec, fixed={"root": str(repo)})(book="biz", cash=plan["cash"])


def test_the_command_line_takes_a_big_plan_from_a_file(repo, capsys, tmp_path):
    many(repo, 40)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"book": "biz", "edits": [{**nth(i), "category": FOOD} for i in range(40)]}),
                    encoding="utf-8", newline="\n")
    assert ops.cli(["plan.apply", "--json-file", str(path)]) == 0
    assert len(json.loads(capsys.readouterr().out)["rows"]) == 40


def test_an_empty_plan_is_refused(repo):
    with pytest.raises(OpError, match="the plan is empty"):
        apply(repo)


# Splits


@pytest.mark.parametrize("parts, why", [
    ([(FOOD, "20"), (HOME, "1.39")], r"add up to 21.39 USD, and the total is 21.40 USD: 0.01 is left"),
    ([(FOOD, "20"), (HOME, "1.41")], r"0.01 too much"),
    ([(FOOD, "22.40"), (HOME, "-1.00")], "more than 0"),
    ([(FOOD, "21.40"), (HOME, "0")], "more than 0"),
    ([(FOOD, "21.395"), (HOME, "0.005")], "smaller than a cent"),
    ([(FOOD, "20"), ("Expenses:Nope", "1.40")], "not an account"),
    ([(FOOD, "20"), (BANK, "1.40")], "bank, card or equity"),
    ([(FOOD, "20"), ("Expenses:Uncategorized", "1.40")], "choose a category"),
    ([(FOOD, "1e1"), (HOME, "11.40")], "plain number"),
])
def test_bad_parts_are_refused(repo, parts, why):
    out = apply(repo, edits=[{**SEEN["market"], "splits": [{"category": a, "amount": n} for a, n in parts]}])
    assert not out["ok"] and re.search(why, out["refused"][0]["text"]), out["refused"]


def test_equal_categories_are_merged_and_a_refund_gets_its_sign(repo):
    parts = [{"category": HOME, "amount": "10.00"}, {"category": FOOD, "amount": "30"},
             {"category": HOME, "amount": "10"}]
    out = apply(repo, edits=[{**SEEN["refund"], "splits": parts}], dry_run=False)
    assert out["ok"], out["summary"]
    e = by_import(repo, "refund")
    assert legs(e) == {BANK: Decimal("50.00"), HOME: Decimal("-20.00"), FOOD: Decimal("-30.00")}
    assert len(e.postings) == 3
    one = [{"category": HOME, "amount": "20.00"}, {"category": HOME, "amount": "30.00"}]
    assert apply(repo, edits=[{**SEEN["refund"], "splits": one}], dry_run=False)["committed"]
    assert legs(by_import(repo, "refund")) == {BANK: Decimal("50.00"), HOME: Decimal("-50.00")}  # Not a split any more.


@pytest.mark.parametrize("import_id, why", [("invest", "an investment"), ("priced", "exchange rate or a price"),
                                            ("march", "2025-03 is a locked month")])
@pytest.mark.parametrize("change", [{"category": FOOD}, {"splits": [{"category": FOOD, "amount": "1"}]},
                                    {"payee": "X"}])
def test_an_entry_that_cannot_change_is_refused_with_a_plain_reason(repo, import_id, why, change):
    out = apply(repo, edits=[{**SEEN[import_id], **change}], dry_run=False)
    assert not out["ok"] and why in out["refused"][0]["text"]


def test_an_entry_with_two_currencies_is_refused(repo):
    append(repo / "biz/ledger/2025.beancount", '\n2025-10-18 * "Exchange" ""\n  import-id: "two"\n'
           f"  {BANK}  -11.00 USD\n  Equity:Exchange  11.00 USD\n  Assets:Euro  10.00 EUR\n"
           "  Equity:Exchange  -10.00 EUR\n")
    commit_all(repo, "an exchange")
    out = apply(repo, edits=[{**SEEN["two"], "category": FOOD}])
    assert "more than one currency" in out["refused"][0]["text"]


def test_a_split_entry_needs_its_parts_and_a_payment_can_be_a_transfer(repo):
    apply(repo, edits=[{**SEEN["market"], "splits": [{"category": FOOD, "amount": "20"},
                                                          {"category": HOME, "amount": "1.40"}]}], dry_run=False)
    out = apply(repo, edits=[{**SEEN["market"], "category": FOOD}])
    assert "is split in 2 parts" in out["refused"][0]["text"]
    out = apply(repo, edits=[{**SEEN["shop"], "category": "Assets:Transfers:Card-Payments"}], dry_run=False)
    assert out["ok"] and out["sentences"] == [
        "NEW HOBBY SHOP, $38.99, Oct 12: goes to Card Payments (a transfer, not spending)."]
    out = apply(repo, edits=[{**SEEN["shop"], "category": "Assets:Transfers:Card-Payments"}], dry_run=False)
    assert [r["status"] for r in out["rows"]] == ["done"]
    assert apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)["committed"]  # And back.
    assert legs(by_import(repo, "shop")) == {BANK: Decimal("-38.99"), FOOD: Decimal("38.99")}


# Rows that work together


def test_a_flagged_line_with_the_right_category_is_still_decided(repo):
    append(repo / "biz/ledger/2025.beancount", '\n2025-10-20 ! "Cafe" "Lunch"\n  import-id: "staged"\n'
                                               f"  {BANK}  -9.00 USD\n  {FOOD}  9.00 USD\n")
    commit_all(repo, "a staged line")
    assert apply(repo, edits=[{**SEEN["staged"], "category": FOOD}], dry_run=False)["committed"]
    e = by_import(repo, "staged")
    assert e.flag == "*" and e.meta["decided"] == TODAY


def test_a_rename_alone_leaves_a_line_waiting(repo):
    assert apply(repo, edits=[{**SEEN["shop"], "payee": "Hobby shop"}], dry_run=False)["committed"]
    e = by_import(repo, "shop")
    assert core.waiting(e) and e.payee == "Hobby shop" and e.meta["bank-payee"] == "NEW HOBBY SHOP"


def test_an_entry_that_was_not_imported_goes_by_tx_id_and_was(repo):
    row = ops.run("tx.find", {"root": str(repo), "book": "biz", "query": "Kiosk"})["items"][0]
    was = {"date": row["date"], "amount": row["amount"]}
    assert was == {"date": "2025-10-17", "amount": "-3.00"}
    out = apply(repo, edits=[{"tx_id": row["tx_id"], "was": {**was, "amount": "-4.00"}, "category": FOOD}])
    assert "not as you saw it" in out["refused"][0]["text"]
    assert apply(repo, edits=[{"tx_id": row["tx_id"], "was": was, "category": FOOD}], dry_run=False)["committed"]


def test_new_categories_are_checked(repo):
    out = apply(repo, categories=[{"account": "Expenses:hobbies"}, {"account": "Expenses:Uncategorized"},
                                  {"account": "Expenses:Hobbies", "open_date": "2024-12-31"},
                                  {"account": "Expenses:New", "open_date": "2025-03-05"}])
    text = [r["text"] for r in out["refused"]]
    assert len(text) == 4 and "not an account name" in text[0] and "not a new category" in text[1]
    assert "opens on 2025-01-01" in text[2] and "locked month" in text[3]
    out = apply(repo, categories=[{"account": "Expenses:HOBBIES"}])
    assert out["ok"] and "differ only in capital letters" in out["warnings"][0]


def test_rules_of_one_plan_may_not_overlap(repo):
    out = apply(repo, rules=[{"payee": "Corner Market", "category": FOOD, "accounts": [BANK]},
                             {"payee": "corner  market", "category": HOME}])
    assert [r["row"] for r in out["refused"]] == ["rule 2"] and "already" in out["refused"][0]["text"]
    two = [{"payee": "Corner Market", "category": FOOD, "accounts": [BANK]},
           {"payee": "Corner Market", "category": HOME, "accounts": ["Assets:Cash"]}]
    out = apply(repo, rules=two, dry_run=False)
    assert out["committed"], out["summary"]
    assert "only on Checking" in out["sentences"][0]
    assert [r["status"] for r in apply(repo, rules=two, dry_run=False)["rows"]] == ["done", "done"]


def test_a_crlf_ledger_keeps_its_line_ends(repo):
    path = repo / "biz/ledger/2025.beancount"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    commit_all(repo, "crlf")
    out = apply(repo, edits=FULL["edits"][1:], cash=FULL["cash"], dry_run=False)
    assert out["committed"], out["summary"]
    assert b"\n" not in path.read_bytes().replace(b"\r\n", b"")


def test_a_book_that_does_not_load_is_refused(repo):
    append(repo / "biz/ledger/2025.beancount", "\n2025-12-01 balance Assets:Nope 1 USD\n")
    with pytest.raises(OpError, match="load errors"):
        apply(repo, **FULL)


def test_the_question_shows_each_row_with_its_accounts(repo):
    from bookbot.mcp.tools import dry_run_preview, question

    spec = ops._REGISTRY["plan.apply"]
    preview = dry_run_preview(spec, {"root": str(repo), "book": "biz", **FULL})
    text = question(spec.name, spec.help, "{}", preview, "0" * 16)
    assert text.startswith("If you type APPLY, bookbot will open 1 new category, change 3 entries")
    for line in ("open Expenses:Pets (USD)", "2025-10-12 NEW HOBBY SHOP -38.99 USD -> Expenses:Pets",
                 "-> Expenses:Groceries 20.00; Expenses:Household 1.40", "Bakery Expenses:Groceries 7.50 USD",
                 'payee exactly "NEW HOBBY SHOP" -> Expenses:Pets'):
        assert line in text, line


def test_a_plan_runs_check_changes_one_time_in_a_dry_run(repo, monkeypatch):
    calls, real = [], checks.check_changes
    monkeypatch.setattr(checks, "check_changes", lambda *a, **k: calls.append(1) or real(*a, **k))
    apply(repo, **FULL)
    assert calls == [1] and edit_ops.PLAN_MAX_ELSE == 15


# Names, comments and amounts that an edit must keep


def seen_by_id(root: Path, query: str) -> dict:
    """An entry by its tx_id, as an edit of a plan names it."""
    row = ops.run("tx.find", {"root": str(root), "book": "biz", "query": query})["items"][0]
    return {"tx_id": row["tx_id"], "was": {"date": row["date"], "amount": row["amount"]}}


def rules_of(root: Path) -> list[dict]:
    return yaml.safe_load((root / "biz/ledger/rules/categorize.yaml").read_text(encoding="utf-8"))["rules"]


def ledger_text(root: Path) -> str:
    return (root / "biz/ledger/2025.beancount").read_text(encoding="utf-8")


def add_line(root: Path, text: str) -> None:
    append(root / "biz/ledger/2025.beancount", text)
    commit_all(root, "a line")


@pytest.mark.parametrize("key", ["import-id", "bank-payee", "cash-key"])
def test_a_plan_never_replaces_the_name_of_a_line(repo, key):
    from bookbot import config

    path = repo / "books.yaml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["books"]["biz"]["provenance"] = {"decision_keys": [key]}
    path.write_text(yaml.safe_dump(doc), encoding="utf-8", newline="\n")
    config._load.cache_clear()
    commit_all(repo, "keys")
    before = state(repo)
    out = apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)
    assert not out["ok"] and "decision_keys" in out["refused"][0]["text"]
    with pytest.raises(OpError, match="decision_keys"):
        ops.call("cash.add", {"root": str(repo), "book": "biz", "import_id": "shop", "settle": "wallet",
                              "dry_run": False}, confirm="CASH")
    assert state(repo) == before


def test_a_plan_has_no_way_to_leave_out_its_commit(repo, capsys):
    with pytest.raises(OpError, match="commit: Extra inputs"):
        apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False, commit=False)
    with pytest.raises(SystemExit):
        ops.cli(["plan.apply", "--no-commit"])
    assert "--no-commit" in capsys.readouterr().err and git(repo, "status", "--porcelain") == ""


def test_a_full_plan_with_long_texts_is_committed(repo):
    """The message of the commit has a line for each row: together more than one argument of a program may hold."""
    row = {"amount": "1", "payee": "演" * 160, "note": "注" * 160, "category": FOOD, "date": "2025-12-16"}
    out = apply(repo, cash=[{**row, "key": f"k{n}"} for n in range(200)], dry_run=False)
    assert out["ok"] and out["committed"], out["summary"][:300]
    message = git(repo, "log", "-1", "--format=%B")
    assert message.startswith("bookbot plan.apply: added 200 cash entries\n") and message.count("演" * 160) == 200


def test_an_edit_by_tx_id_sent_again_is_done(repo):
    plan = {"edits": [{**seen_by_id(repo, "Kiosk"), "category": FOOD, "payee": "News stand"}],
            "rules": [{"tx_id": seen_by_id(repo, "Kiosk")["tx_id"], "category": FOOD}]}
    assert apply(repo, **plan, dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, **plan, dry_run=False)
    assert out["ok"] and [r["status"] for r in out["rows"]] == ["done", "done"] and state(repo) == before
    add_line(repo, '\n2025-10-19 * "Kiosk" "Paper"\n  Assets:Bank:Checking  -3.00 USD\n  Expenses:Hobbies  3.00 USD\n')
    path = repo / "biz/ledger/2025.beancount"  # Lines above it move it: the entry is still the one.
    path.write_text("; moved\n" + path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    commit_all(repo, "moved")
    assert [r["status"] for r in apply(repo, **plan, dry_run=False)["rows"]] == ["done", "done"]
    (rule,) = rules_of(repo)
    assert rule["payee_exact"] == "Kiosk"  # The name before the edit, not the one that a person gave.
    edited = next(e for e in book(repo) if e.payee == "News stand")
    assert edited.meta["edited-from"] == plan["edits"][0]["tx_id"]


def test_an_old_tx_id_is_done_only_for_that_entry_in_that_state(repo):
    first = {**seen_by_id(repo, "Kiosk"), "category": FOOD}
    assert apply(repo, edits=[first], dry_run=False)["committed"]
    wrong = {**first, "was": {**first["was"], "amount": "-4.00"}}
    assert "not as you saw it" in apply(repo, edits=[wrong], dry_run=False)["refused"][0]["text"]
    second = {**seen_by_id(repo, "Kiosk"), "category": HOME}
    assert apply(repo, edits=[second], dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, edits=[first], dry_run=False)  # The entry changed since: never put back by an old request.
    assert not out["ok"] and "use the new id" in out["refused"][0]["text"]
    assert [r["status"] for r in apply(repo, edits=[second], dry_run=False)["rows"]] == ["done"]
    assert state(repo) == before
    text = ledger_text(repo)
    add_line(repo, "\n" + text[text.index('2025-10-17 * "Kiosk"'):])  # A copy: which one was it?
    assert "no transaction with tx_id" in apply(repo, edits=[second], dry_run=False)["refused"][0]["text"]


def test_a_category_that_opens_later_is_done_the_second_time(repo):
    row = {"account": "Expenses:Future", "open_date": "2025-12-31"}
    assert apply(repo, categories=[row], dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, categories=[row], dry_run=False)
    assert out["ok"] and [r["status"] for r in out["rows"]] == ["done"] and state(repo) == before
    out = apply(repo, categories=[row], edits=[{**SEEN["shop"], "category": "Expenses:Future"}])
    assert [r["row"] for r in out["refused"]] == ["edit 1"] and "opens on 2025-12-31" in out["refused"][0]["text"]
    assert "opens on 2025-12-31" in apply(repo, categories=[{"account": "Expenses:Future"}])["refused"][0]["text"]


def test_a_rename_and_a_rule_for_the_new_name_in_one_plan(repo):
    plan = {"edits": [{**SEEN["shop"], "payee": "New Name", "category": HOME}],
            "rules": [{"payee": "New Name", "category": HOME}]}
    out = apply(repo, **plan, dry_run=False)
    assert out["committed"] and "would have matched 1 line" in out["sentences"][1]
    before = state(repo)
    out = apply(repo, **plan, dry_run=False)
    assert [r["status"] for r in out["rows"]] == ["done", "done"] and state(repo) == before
    path = repo / "biz/ledger/rules/categorize.yaml"
    (rule,) = yaml.safe_load(path.read_text(encoding="utf-8"))["rules"]
    assert rule["payee_exact"] == "NEW HOBBY SHOP" and rule["to"] == HOME  # What the next import has.
    from bookbot.connectors.post import RULE_FORMAT, RULE_PROFILE

    line = Candidate(text={"payee": "NEW HOBBY SHOP", "narration": ""}, amount=Decimal(1), date=core.today(),
                     account=BANK)
    assert load_yaml(path, RULE_FORMAT, RULE_PROFILE).first_match(line).to == HOME


def test_a_split_keeps_the_comment_of_the_line_it_takes_away(repo):
    add_line(repo, f'''
2025-10-21 ! "Shop" "Two things"
  import-id: "noted"
  {BANK}  -1.00 USD ; the bank side
  ; above
  Expenses:Uncategorized  1.00 USD  ; keep my note; "all" of it
''')
    seen = {"import_id": "noted", "was": {"date": "2025-10-21", "amount": "-1.00"}}
    for parts in ((".75", ".25"), (".50", ".50")):  # Split, and split again.
        out = apply(repo, edits=[{**seen, "splits": [{"category": a, "amount": f"0{n}"} for a, n in
                                                     zip((FOOD, HOME), parts, strict=True)]}], dry_run=False)
        assert out["committed"], out["summary"]
        text = ledger_text(repo)
        assert all(text.count(x) == 1 for x in ('  ; keep my note; "all" of it\n', "; the bank side\n", "  ; above\n"))
    assert legs(by_import(repo, "noted")) == {BANK: Decimal("-1.00"), FOOD: Decimal("0.50"), HOME: Decimal("0.50")}


def test_a_split_of_a_posting_with_a_flag_is_refused(repo):
    add_line(repo, f'\n2025-10-21 ! "Shop" "Flagged"\n  import-id: "flagged"\n  {BANK}  -1.00 USD\n'
                   "  ! Expenses:Uncategorized  1.00 USD\n")
    before = state(repo)
    out = apply(repo, dry_run=False, edits=[{
        "import_id": "flagged", "was": {"date": "2025-10-21", "amount": "-1.00"},
        "splits": [{"category": FOOD, "amount": "0.75"}, {"category": HOME, "amount": "0.25"}]}])
    assert not out["ok"] and "a flag of its own" in out["refused"][0]["text"] and state(repo) == before


@pytest.mark.parametrize("parts", [("1.00", "0.005"), ("1.00", "0.01"), ("1.0025", "0.0025")])
def test_an_amount_with_a_part_of_a_cent_is_not_split(repo, parts):
    add_line(repo, f'\n2025-10-21 ! "Fuel" "Odd"\n  import-id: "odd"\n  {BANK}  -1.005 USD\n'
                   "  Expenses:Uncategorized  1.005 USD\n")
    before = state(repo)
    out = apply(repo, dry_run=False, edits=[{
        "import_id": "odd", "was": {"date": "2025-10-21", "amount": "-1.005"},
        "splits": [{"category": a, "amount": n} for a, n in zip((FOOD, HOME), parts, strict=True)]}])
    assert not out["ok"] and "not in whole cents" in out["refused"][0]["text"] and state(repo) == before


def test_no_sentence_has_the_syntax_of_an_account_whatever_a_person_or_a_bank_wrote(repo):
    add_line(repo, f'\n2025-10-21 ! "Income:Uncategorized 7" "Equity:X"\n  import-id: "odd"\n  {BANK}  -1.00 USD\n'
                   "  Expenses:Uncategorized  1.00 USD\n")
    plan = {"edits": [{**SEEN["shop"], "payee": "Expenses:Food", "note": "Assets:Cash"},
                      {"import_id": "odd", "was": {"date": "2025-10-21", "amount": "-1.00"}, "category": FOOD},
                      {**SEEN["market"], "payee": "Expenses:café: Liabilities:", "category": FOOD}],
            "cash": [{"key": "k", "amount": "1", "payee": "Expenses:food", "category": FOOD, "note": "Income: x"}],
            "rules": [{"import_id": "odd", "category": FOOD}]}
    out = apply(repo, **plan, dry_run=False)
    assert out["committed"], out["summary"]
    again = apply(repo, **plan, dry_run=False)
    for text in [*out["sentences"], *out["warnings"], *again["sentences"], *(r["text"] for r in out["rows"]),
                 *(r["text"] for r in again["rows"])]:
        assert not ACCOUNT_SYNTAX.search(text), text
    assert 'gets the name "Food" and gets the note "Cash"' in out["sentences"][0]
    assert '(payee "Expenses:Food")' in out["previews"][0]  # The exact text is in the previews and in the books.
    shop = by_import(repo, "shop")
    assert (shop.payee, shop.narration) == ("Expenses:Food", "Assets:Cash")


@pytest.mark.parametrize("was, why", [
    (None, "has no `was`"), ({"date": "2025-10-13", "amount": "-38.99"}, "not as you saw it"),
    ({"date": "2025-10-12", "amount": "-38.98"}, "not as you saw it")])
def test_each_edit_of_a_plan_says_what_the_caller_saw(repo, was, why):
    before = state(repo)
    tx_id = seen_by_id(repo, "NEW HOBBY")["tx_id"]
    for name in ({"import_id": "shop"}, {"tx_id": tx_id}):
        out = apply(repo, edits=[{**name, "payee": "X", **({"was": was} if was else {})}], dry_run=False)
        assert [r["row"] for r in out["refused"]] == ["edit 1"] and why in out["refused"][0]["text"]
    assert state(repo) == before


# The same plan again: ids that are old, rules, keys and marks


def statuses(out: dict) -> list[str]:
    return [r["status"] for r in out["rows"]]


def replace_text(root: Path, old: str, new: str) -> None:
    path = root / "biz/ledger/2025.beancount"
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    commit_all(root, "a change by hand")


# An old tx_id


def test_a_rule_from_an_old_tx_id_is_never_a_new_rule(repo):
    old = seen_by_id(repo, "Kiosk")
    assert apply(repo, edits=[{**old, "payee": "Replacement"}], dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, rules=[{"tx_id": old["tx_id"], "category": FOOD}], dry_run=False)
    assert not out["ok"] and "use the new id" in out["refused"][0]["text"] and state(repo) == before
    assert apply(repo, rules=[{"tx_id": seen_by_id(repo, "Replacement")["tx_id"], "category": FOOD}],
                 dry_run=False)["committed"]


@pytest.mark.parametrize("bad", ["xyz", "0123456789abcde", "0123456789abcdefg", "import-id"])
def test_a_text_that_is_no_tx_id_finds_nothing(repo, bad):
    """Also when an entry has this text as its metadata."""
    replace_text(repo, 'import-id: "shop"\n', f'import-id: "shop"\n  edited-from: "{bad}"\n')
    before = state(repo)
    out = apply(repo, rules=[{"tx_id": bad, "category": FOOD}],
                edits=[{"tx_id": bad, "was": SEEN["shop"]["was"], "category": FOOD}], dry_run=False)
    assert [("16 hex characters" in r["text"]) for r in out["refused"]] == [True, True] and state(repo) == before


def test_a_list_of_a_person_is_no_list_of_old_ids(repo):
    old = "0123456789abcdef"
    replace_text(repo, 'import-id: "shop"\n', f'import-id: "shop"\n  edited-from: "see {old}"\n')
    out = apply(repo, edits=[{"tx_id": old, "was": SEEN["shop"]["was"], "category": FOOD}])
    assert "no transaction with tx_id" in out["refused"][0]["text"]


def test_an_id_that_is_old_for_one_entry_and_new_for_another_is_refused(repo):
    replace_text(repo, 'import-id: "shop"\n', f'import-id: "shop"\n  edited-from: "{"0" * 16}"\n')
    now = seen_by_id(repo, "Kiosk")
    replace_text(repo, "0" * 16, now["tx_id"])
    before = state(repo)
    out = apply(repo, edits=[{**now, "category": FOOD}], rules=[{"tx_id": now["tx_id"], "category": FOOD}],
                dry_run=False)
    assert [("another entry had it before an edit" in r["text"]) for r in out["refused"]] == [True, True]
    assert state(repo) == before


def test_a_plan_with_a_rule_sent_again_after_a_later_rename_is_done(repo):
    kiosk = seen_by_id(repo, "Kiosk")
    plan = {"edits": [{**kiosk, "category": HOME}], "rules": [{"tx_id": kiosk["tx_id"], "category": HOME}]}
    assert apply(repo, **plan, dry_run=False)["committed"]
    for name in ("News stand", "Stationers"):
        later = seen_by_id(repo, "Kiosk" if name == "News stand" else "News stand")
        assert apply(repo, edits=[{**later, "payee": name}], dry_run=False)["committed"]
        before = state(repo)
        out = apply(repo, **plan, dry_run=False)
        assert out["ok"] and statuses(out) == ["done", "done"] and state(repo) == before
    for wrong in ({"category": FOOD}, {"category": HOME, "accounts": [BANK]}):  # Not the rule that was made.
        out = apply(repo, rules=[{"tx_id": kiosk["tx_id"], **wrong}], dry_run=False)
        assert not out["ok"] and state(repo) == before
    assert [r["payee_exact"] for r in rules_of(repo)] == ["Kiosk"]


def test_a_note_cannot_pass_for_the_mark_of_a_rule(repo):
    old = "0123456789abcdef"
    note = f"Made from the entry with the tx_id {old}"
    assert apply(repo, rules=[{"payee": "Somebody", "category": FOOD, "note": note}], dry_run=False)["committed"]
    assert "no transaction with tx_id" in apply(repo, rules=[{"tx_id": old, "category": FOOD}])["refused"][0]["text"]


def mixed(root: Path) -> dict:
    """One line that changes, above one that is as wanted already, and a rule from that one."""
    kiosk = seen_by_id(root, "Kiosk")
    return {"edits": [{**SEEN["shop"], "category": HOME}, {**kiosk, "category": "Expenses:Hobbies"}],
            "rules": [{"tx_id": kiosk["tx_id"], "category": FOOD}]}


def test_a_mixed_plan_sent_again_is_done(repo):
    """The first row moves the entry of the second one down: its tx_id changes, although nothing else of it does."""
    replace_text(repo, '2025-10-17 * "Kiosk" "Paper"\n', '2025-10-17  txn  "Kiosk"  "Paper"  #news ; my own spaces\n')
    plan = mixed(repo)
    dry = apply(repo, **plan)
    out = apply(repo, **plan, dry_run=False)
    assert out["committed"] and statuses(out) == ["change", "done", "change"]
    (line,) = [p for p in dry["previews"] if "edited-from" in p]
    assert line.startswith("2025-10-17  Kiosk  (moves down") and line in git(repo, "log", "-1", "--format=%B")
    before = state(repo)
    out = apply(repo, **plan, dry_run=False)
    assert out["ok"] and statuses(out) == ["done"] * 3 and not out["committed"] and state(repo) == before
    kiosk = next(e for e in book(repo) if e.payee == "Kiosk")
    assert kiosk.meta["edited-from"] == plan["edits"][1]["tx_id"] and legs(kiosk)["Expenses:Hobbies"] == 3
    assert "decided" not in kiosk.meta and "import-id" not in kiosk.meta
    assert '2025-10-17  txn  "Kiosk"  "Paper"  #news ; my own spaces\n' in ledger_text(repo)


def test_a_rule_that_is_there_already_keeps_its_line_too(repo):
    kiosk = seen_by_id(repo, "Kiosk")
    add_line(repo, '\n2025-10-19 * "Baker" "Bread"\n  Assets:Bank:Checking  -2.00 USD\n  Expenses:Hobbies  2.00 USD\n')
    baker = seen_by_id(repo, "Baker")
    assert apply(repo, rules=[{"payee": "Kiosk", "category": FOOD}, {"payee": "NEW HOBBY SHOP", "category": HOME}],
                 dry_run=False)["committed"]
    plan = {"edits": [{**SEEN["shop"], "category": HOME}, {**baker, "category": "Expenses:Hobbies"}],
            "rules": [{"tx_id": kiosk["tx_id"], "category": FOOD},
                      {"tx_id": seen_by_id(repo, "NEW HOBBY")["tx_id"], "category": HOME}]}
    out = apply(repo, **plan, dry_run=False)
    assert out["committed"] and statuses(out) == ["change", "done", "done", "done"]
    before = state(repo)
    assert statuses(apply(repo, **plan, dry_run=False)) == ["done"] * 4 and state(repo) == before
    assert by_import(repo, "shop").meta["edited-from"] == plan["rules"][1]["tx_id"]


def test_an_entry_that_does_not_move_gets_no_mark(repo):
    plan = mixed(repo)
    plan["edits"][0] = {**SEEN["shop"], "note": "A model boat"}  # The same number of lines.
    assert apply(repo, **plan, dry_run=False)["committed"] and "edited-from" not in ledger_text(repo)
    assert statuses(apply(repo, **plan, dry_run=False)) == ["done"] * 3


@pytest.mark.parametrize("note", ["my own list", "0123456789abcdef and more"])
def test_a_plan_that_could_not_be_sent_again_is_refused_before_it_writes(repo, note):
    """A line with a list of its own cannot keep its old tx_id, and the first row moves it."""
    replace_text(repo, '"Kiosk" "Paper"\n', f'"Kiosk" "Paper"\n  edited-from: "{note}" ; mine\n')
    plan, before = mixed(repo), state(repo)
    for dry_run in (True, False):
        out = apply(repo, **plan, dry_run=dry_run)
        assert not out["ok"] and [r["row"] for r in out["refused"]] == ["edit 2"] and state(repo) == before
        assert "would not find it: send this row in a plan of its own" in out["refused"][0]["text"]
    plan["edits"].pop()  # The rule keeps the tx_id in the comment above it, so it needs no mark in the line.
    assert statuses(apply(repo, **plan, dry_run=False)) == ["change", "change"]
    before = state(repo)
    assert statuses(apply(repo, **plan, dry_run=False)) == ["done", "done"] and state(repo) == before
    assert f'edited-from: "{note}" ; mine\n' in ledger_text(repo)


# Metadata and comments of a person


@pytest.mark.parametrize("value", ['"the old folio of the book"', "2025-01-02", "TRUE", '"two\n  lines"'])
def test_an_edit_never_replaces_a_text_under_the_name_of_a_mark(repo, value):
    replace_text(repo, '"Kiosk" "Paper"\n', f'"Kiosk" "Paper"\n  edited-from: {value} ; the receipt\n')
    before = state(repo)
    out = apply(repo, edits=[{**seen_by_id(repo, "Kiosk"), "category": FOOD}], dry_run=False)
    assert not out["ok"] and "a text that bookbot did not write" in out["refused"][0]["text"] and state(repo) == before


def test_a_comment_after_a_mark_or_a_decision_stays(repo):
    old = "0123456789abcdef"
    replace_text(repo, '"Kiosk" "Paper"\n', f'"Kiosk" "Paper"\n  edited-from:  "{old}"  ; a "quoted" receipt\n')
    now = seen_by_id(repo, "Kiosk")
    assert apply(repo, edits=[{**now, "category": FOOD}], dry_run=False)["committed"]
    assert f'  edited-from:  "{old} {now["tx_id"]}"  ; a "quoted" receipt\n' in ledger_text(repo)
    replace_text(repo, 'import-id: "shop"\n', 'import-id: "shop"\n  decided: 2025-01-02 ; by phone\n')
    assert apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)["committed"]
    assert f'  decided: "{TODAY}" ; by phone\n' in ledger_text(repo)


def test_the_old_ids_of_an_entry_are_kept_once_and_five_at_most(repo):
    ids = []
    for n in range(8):
        now = seen_by_id(repo, "Paper")
        ids.append(now["tx_id"])
        assert apply(repo, edits=[{**now, "payee": f"Kiosk {n % 7}"}], dry_run=False)["committed"]
    kept = next(e for e in book(repo) if e.narration == "Paper").meta["edited-from"].split()
    assert kept == ids[-5:] and len(set(kept)) == 5


# A cash entry that the same plan edits


def test_a_key_is_compared_with_what_the_plan_leaves(repo):
    row = FULL["cash"][0]
    append(repo / "biz/ledger/2025.beancount", f'''
2025-12-16 * "Bakery" ""
  cash-key: "k-1"
  {FOOD}  7.50 USD
  Assets:Cash
''')  # Beancount works out the amount of the wallet.
    commit_all(repo, "cash")
    entry = {**seen_by_id(repo, "Bakery"), "payee": "Market"}
    before = state(repo)
    out = apply(repo, edits=[entry], cash=[row], dry_run=False)  # The two rows want two names.
    assert [r["row"] for r in out["refused"]] == ["cash entry 1"] and state(repo) == before
    assert "after the edit in this plan" in out["refused"][0]["text"]
    plan = {"edits": [entry], "cash": [{**row, "payee": "Market"}]}
    out = apply(repo, **plan, dry_run=False)
    assert out["committed"] and statuses(out) == ["change", "done"]
    before = state(repo)
    out = apply(repo, **plan, dry_run=False)
    assert statuses(out) == ["done", "done"] and state(repo) == before
    split = {**seen_by_id(repo, "Market"), "category": HOME}
    out = apply(repo, edits=[split], cash=[{**row, "payee": "Market", "category": HOME}], dry_run=False)
    assert out["committed"] and statuses(out) == ["change", "done"]


# Another program commits at the same time


def accounts_commit(root: Path) -> None:
    append(root / "biz/ledger/accounts.beancount", "; concurrent\n")
    git(root, "commit", "-q", "-m", "concurrent", "--", "biz/ledger/accounts.beancount")


def at_commit(monkeypatch, act) -> None:
    """Something happens right before the commit of the plan starts."""
    real, left = core.git, [1]

    def late(root, *args, **kw):
        if args[0] == "commit" and left:
            left.pop()
            act()
        return real(root, *args, **kw)

    monkeypatch.setattr(core, "git", late)


def note(root: Path, name: str, text: str) -> None:
    """A file of somebody else, staged."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    git(root, "add", "--", name)


def subjects(root: Path) -> list[str]:
    return git(root, "log", "--format=%s").splitlines()


@pytest.mark.parametrize("end", ["timeout", KeyboardInterrupt, SystemExit, None])
def test_a_commit_of_another_program_is_not_the_one_of_the_plan(repo, monkeypatch, end):
    """None: git goes on, and makes the commit of the plan on top of the other one."""
    before = ledger_text(repo)

    def act():
        accounts_commit(repo)
        if end:
            raise subprocess.TimeoutExpired(["git"], 1) if end == "timeout" else end("now")

    at_commit(monkeypatch, act)
    edits = [{**SEEN["shop"], "category": FOOD}]
    if end in (KeyboardInterrupt, SystemExit):
        with pytest.raises(end):
            apply(repo, edits=edits, dry_run=False)
    else:
        out = apply(repo, edits=edits, dry_run=False)
        assert not out["ok"] and not out["written"] and not out["committed"]
        assert ("did not end in" if end else "another program made a commit") in out["summary"]
        assert "every file is back as it was" in out["summary"]
    assert subjects(repo) == ["concurrent", "init"] and git(repo, "status", "--porcelain") == ""
    assert ledger_text(repo) == before
    assert (repo / "biz/ledger/accounts.beancount").read_text(encoding="utf-8").endswith("; concurrent\n")
    monkeypatch.undo()
    monkeypatch.setattr(core, "today", lambda: dt.date.fromisoformat(TODAY))
    assert apply(repo, edits=edits, dry_run=False)["committed"]  # And it works the next time.


def test_a_timeout_after_the_commit_of_the_plan_and_one_more_gives_the_right_one(repo, monkeypatch):
    real = core.git

    def late(root, *args, **kw):
        out = real(root, *args, **kw)
        if args[0] == "commit":
            accounts_commit(repo)
            raise subprocess.TimeoutExpired(["git"], 1)
        return out

    monkeypatch.setattr(core, "git", late)
    out = apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)
    assert out["ok"] and git(repo, "rev-parse", "--short", "HEAD^").strip() == out["committed"]
    assert subjects(repo)[0] == "concurrent" and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("when", ["load_ledger", "check_all_now"])
def test_a_commit_while_the_plan_is_checked_stops_it(repo, monkeypatch, when):
    """Also one that changes the file of the plan before the plan writes it: that text is not lost."""
    real, year = getattr(core, when), repo / "biz/ledger/2025.beancount"

    def late(*args):
        out = real(*args)
        text = year.read_text(encoding="utf-8")
        if when == "check_all_now":  # The other program had the file open: it saves its own older text.
            text = git(repo, "show", "HEAD:biz/ledger/2025.beancount")
        year.write_text("; theirs\n" + text, encoding="utf-8", newline="\n")
        git(repo, "commit", "-q", "-m", "concurrent", "--", "biz/ledger/2025.beancount")
        return out

    monkeypatch.setattr(core, when, late)
    out = apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)
    assert not out["ok"] and not out["committed"] and subjects(repo) == ["concurrent", "init"]
    assert git(repo, "status", "--porcelain") == "" and ledger_text(repo).startswith("; theirs\n")
    assert core.waiting(by_import(repo, "shop"))


def test_a_commit_that_took_the_text_of_the_plan_is_named(repo, monkeypatch):
    def act():
        accounts = repo / "biz/ledger/accounts.beancount"
        append(accounts, "; concurrent\n")
        git(repo, "commit", "-q", "-a", "-m", "concurrent")

    at_commit(monkeypatch, act)
    edits = [{**SEEN["shop"], "category": FOOD}]
    out = apply(repo, edits=edits, dry_run=False)
    assert not out["ok"] and "biz/ledger/2025.beancount is as another program saved it" in out["summary"]
    assert git(repo, "status", "--porcelain") == "" and statuses(apply(repo, edits=edits, dry_run=False)) == ["done"]


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX shell hook")
def test_a_hook_that_adds_a_file_or_a_line_to_the_message_is_told(repo):
    hooks = repo / ".git/hooks"
    hooks.mkdir(exist_ok=True)
    for name, text in (("commit-msg", 'printf "\\nSeen-by: a hook\\n" >> "$1"\n'),
                       ("pre-commit", "echo x > extra.txt\ngit add extra.txt\n")):
        (hooks / name).write_text("#!/bin/sh\n" + text, encoding="utf-8", newline="\n")
        (hooks / name).chmod(0o755)
        out = apply(repo, edits=[{**SEEN["shop"], "note": name}], dry_run=False)
        assert out["committed"] == git(repo, "rev-parse", "--short", "HEAD").strip()
        assert any("holds other changes than bookbot wrote" in w for w in out["warnings"]) is (name == "pre-commit")
        assert git(repo, "status", "--porcelain") == ""
    assert (repo / "extra.txt").read_text(encoding="utf-8") == "x\n"  # The folder has what the commit has.


# A file with the signs of a git pattern in its name


@pytest.fixture
def patterns(repo):
    """The ledger of the year is z[1].beancount. Its neighbor z1.beancount, which the pattern takes too, has a change
    that is staged and one that is not."""
    ledger = repo / "biz/ledger"
    (ledger / "2025.beancount").rename(ledger / "z[1].beancount")
    (ledger / "z1.beancount").write_text("; a neighbor\n", encoding="utf-8", newline="\n")
    main = repo / "biz/main.beancount"
    text = main.read_text(encoding="utf-8")
    main.write_text(text.replace('"ledger/2025.beancount"', '"ledger/z*.beancount"'), encoding="utf-8", newline="\n")
    commit_all(repo, "names")
    append(ledger / "z1.beancount", "; staged\n")
    git(repo, "add", "biz/ledger/z1.beancount")
    append(ledger / "z1.beancount", "; not staged\n")
    return repo


@pytest.mark.parametrize("end", ["commit", "add", "hook", "stop", "timeout"])
def test_a_plan_leaves_a_neighbor_with_a_name_that_is_alike(patterns, monkeypatch, end):
    if end == "hook" and sys.platform == "win32":
        pytest.skip("a POSIX shell hook")
    before, cached = state(patterns), git(patterns, "diff", "--cached")
    assert before[2] == "MM biz/ledger/z1.beancount\n"
    if end == "hook":
        hook = patterns / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
    real = core.git

    def ends(root, *args, **kw):
        if args[0] == "commit" and end == "stop":
            raise KeyboardInterrupt
        if args[0] == "commit" and end == "timeout":
            raise subprocess.TimeoutExpired(["git"], 1)
        out = real(root, *args, **kw)
        if args[0] == "add" and end == "add":
            out.returncode = 1
        return out

    monkeypatch.setattr(core, "git", ends)
    edits = [{**SEEN["shop"], "category": FOOD}]
    if end == "stop":
        with pytest.raises(KeyboardInterrupt):
            apply(patterns, edits=edits, dry_run=False)
    else:
        assert apply(patterns, edits=edits, dry_run=False)["ok"] is (end == "commit")
    if end == "commit":
        assert git(patterns, "show", "--name-only", "--format=", "-z", "HEAD").strip("\0\n") == \
            "biz/ledger/z[1].beancount"
        assert git(patterns, "status", "--porcelain") == before[2]
    else:
        assert state(patterns) == before
    assert git(patterns, "diff", "--cached") == cached


# Amounts, and lines with no name


@pytest.mark.parametrize("currency", ["KWD", "JPY", "USD"])
def test_a_third_digit_is_not_split_in_any_currency(repo, currency):
    append(repo / "biz/ledger/accounts.beancount", f"2025-01-01 open Assets:Other {currency}\n"
           "2025-01-01 open Expenses:Any\n2025-01-01 open Expenses:More\n")
    add_line(repo, f'''
2025-10-21 ! "Fuel" "Odd"
  import-id: "odd"
  Assets:Other  -1.005 {currency}
  Expenses:Any  1.005 {currency}

2025-10-21 ! "Fuel" "Even"
  import-id: "even"
  Assets:Other  -1.010 {currency}
  Expenses:Any  1.010 {currency}
''')
    before = state(repo)

    def split(import_id: str, amount: str, *parts: str) -> dict:
        return apply(repo, dry_run=False, edits=[{
            "import_id": import_id, "was": {"date": "2025-10-21", "amount": amount},
            "splits": [{"category": a, "amount": n} for a, n in zip(("Expenses:Any", "Expenses:More"), parts,
                                                                    strict=True)]}])
    assert "not in whole cents" in split("odd", "-1.005", "1.00", "0.005")["refused"][0]["text"]
    assert "smaller than a cent" in split("even", "-1.010", "1.005", "0.005")["refused"][0]["text"]
    assert state(repo) == before
    assert split("even", "-1.010", "1.00", "0.010")["committed"]


def test_a_name_of_a_person_is_never_the_text_of_a_bank_that_wrote_none(repo):
    replace_text(repo, '"NEW HOBBY SHOP" "Card purchase"', '"" ""')
    for name in ("Shop", "Shop2"):
        assert apply(repo, edits=[{**SEEN["shop"], "payee": name}], dry_run=False)["committed"]
        shop = by_import(repo, "shop")
        assert (shop.payee, shop.meta["bank-payee"], shop.meta["import-id"]) == (name, "", "shop")
    assert ops.run("tx.find", {"root": str(repo), "book": "biz", "query": "Shop2"})["items"][0]["bank_payee"] == ""
    before = state(repo)
    for row in ({"import_id": "shop"}, {"payee": "shop2"}, {"tx_id": seen_by_id(repo, "Shop2")["tx_id"]}):
        out = apply(repo, rules=[{**row, "category": FOOD}], dry_run=False)
        assert "the bank wrote no name" in out["refused"][0]["text"] and state(repo) == before
    assert apply(repo, edits=[{**SEEN["market"], "payee": "Shop2"}], dry_run=False)["committed"]
    assert apply(repo, rules=[{"payee": "Shop2", "category": FOOD}], dry_run=False)["committed"]
    assert rules_of(repo)[0]["payee_exact"] == "Corner Market"  # The one line where the bank did write a name.


# The word on the command line


@pytest.mark.parametrize("name, data_in, word", [
    ("plan.apply", {"edits": [{**SEEN["shop"], "category": FOOD}]}, "APPLY"),
    ("cash.add", {"amount": "5", "payee": "Baker", "category": FOOD, "commit": True}, "CASH")])
def test_the_command_line_needs_the_word_for_a_real_write(repo, capsys, tmp_path, monkeypatch, name, data_in, word):
    raw = json.dumps({"book": "biz", "dry_run": False, **data_in})
    path = tmp_path / "in.json"
    path.write_text(raw, encoding="utf-8", newline="\n")
    before = state(repo)

    class Stdin:
        def __init__(self) -> None:
            self.buffer = io.BytesIO(raw.encode("utf-8"))

    for source in (["--json", raw], ["--json-file", str(path)], ["--json", "-"]):
        for more, why in (([], "needs --no-dry-run"), (["--confirm", word], "needs --no-dry-run"),
                          (["--no-dry-run"], f"--confirm {word}"),
                          (["--no-dry-run", "--confirm", word.lower()], "is another one"),
                          (["--no-dry-run", "--confirm", "EDIT"], "is another one"),
                          (["--no-dry-run", "--confirm", ""], "is another one")):
            monkeypatch.setattr(sys, "stdin", Stdin())
            assert ops.cli([name, *source, *more]) == 2
            out = json.loads(capsys.readouterr().out)
            assert out["ok"] is False and why in out["error"] and "Nothing was written" in out["error"], out
        monkeypatch.setattr(sys, "stdin", Stdin())
        assert ops.cli([name, *source, "--dry-run"]) == 0  # A dry run needs no word.
        assert json.loads(capsys.readouterr().out)["dry_run"] is True and state(repo) == before
        monkeypatch.setattr(sys, "stdin", Stdin())
        assert ops.cli([name, *source, "--no-dry-run", "--confirm", word]) == 0
        assert json.loads(capsys.readouterr().out)["committed"]
        git(repo, "reset", "-q", "--hard", before[1].strip())


def test_a_commit_of_another_branch_with_the_same_message_is_left_alone(repo, monkeypatch):
    """A person changes the branch at the moment of the commit, to one where the same plan was applied before."""
    edits = [{**SEEN["shop"], "category": FOOD}]
    main = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "other")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2025-12-16T12:00:00+0000")
    accounts_commit(repo)
    assert apply(repo, edits=edits, dry_run=False)["committed"]
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    other = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", main)

    def act():
        git(repo, "checkout", "-q", "-f", "other")
        raise KeyboardInterrupt

    at_commit(monkeypatch, act)
    with pytest.raises(KeyboardInterrupt):
        apply(repo, edits=edits, dry_run=False)
    assert git(repo, "rev-parse", "HEAD") == other and git(repo, "status", "--porcelain") == ""


# A rule from a line that was renamed since


KIOSK = '''
2025-10-18 * "Kiosk" "Magazine"
  Assets:Bank:Checking  -5.00 USD
  Expenses:Hobbies
'''  # Beancount works out the second amount.


def two_kiosks(root: Path) -> list[dict]:
    add_line(root, KIOSK)
    found = ops.run("tx.find", {"root": str(root), "book": "biz", "query": "Kiosk"})["items"]
    return [{"tx_id": x["tx_id"], "was": {"date": x["date"], "amount": x["amount"]}}
            for x in sorted(found, key=lambda x: x["date"])]


@pytest.mark.parametrize("renamed", [0, 1])
@pytest.mark.parametrize("rule", ["before the plan", "in the plan"])
def test_a_rename_with_a_rule_that_is_there_already_is_done_the_second_time(repo, rule, renamed):
    kiosks = two_kiosks(repo)
    one, other = kiosks[renamed], kiosks[1 - renamed]
    rules = [{"tx_id": one["tx_id"], "category": FOOD}]
    if rule == "in the plan":
        rules.insert(0, {"tx_id": other["tx_id"], "category": FOOD})
    else:
        assert apply(repo, rules=[{"payee": "Kiosk", "category": FOOD}], dry_run=False)["committed"]
    plan = {"edits": [{**one, "payee": "News stand", "category": FOOD}], "rules": rules}
    assert apply(repo, **plan, dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, **plan, dry_run=False)
    assert out["ok"] and set(statuses(out)) == {"done"} and state(repo) == before, out["refused"]
    assert [r["payee_exact"] for r in rules_of(repo)] == ["Kiosk"]
    later = seen_by_id(repo, "News stand")  # Also after one more rename.
    assert apply(repo, edits=[{**later, "payee": "Stationers"}], dry_run=False)["committed"]
    assert statuses(apply(repo, rules=rules, dry_run=False)) == ["done"] * len(rules)


@pytest.mark.parametrize("ruled", ["News stand", None])
def test_an_old_tx_id_is_no_name_for_the_rule_of_the_new_name(repo, ruled):
    if ruled:
        assert apply(repo, rules=[{"payee": ruled, "category": FOOD}], dry_run=False)["committed"]
    old = seen_by_id(repo, "Kiosk")
    assert apply(repo, edits=[{**old, "payee": "News stand"}], dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, rules=[{"tx_id": old["tx_id"], "category": FOOD}], dry_run=False)
    assert not out["ok"] and "use the new id" in out["refused"][0]["text"] and state(repo) == before


def test_an_old_tx_id_that_git_does_not_know_makes_no_rule(repo):
    assert apply(repo, rules=[{"payee": "Kiosk", "category": FOOD}], dry_run=False)["committed"]
    replace_text(repo, '"Kiosk" "Paper"\n', f'"Kiosk" "Paper"\n  edited-from: "{"0" * 16}"\n')
    out = apply(repo, rules=[{"tx_id": "0" * 16, "category": FOOD}])
    assert not out["ok"] and "use the new id" in out["refused"][0]["text"]


# Two equal lines, and a plan that moves the first one to the place of the second


def twins(root: Path) -> tuple[dict, dict, dict]:
    """(an edit that adds four lines above, the first Kiosk, an equal one that starts four lines below it)."""
    add_line(root, '''
2025-10-17 * "Kiosk" "Paper"
  Assets:Bank:Checking              -3.00 USD
  Expenses:Hobbies                   3.00 USD
''')
    ledger = core.load_ledger(load_books(root), "biz")
    found = [ledger.tx_id(e) for e in ledger.transactions() if e.payee == "Kiosk"]
    was = {"date": "2025-10-17", "amount": "-3.00"}
    parts = [{"category": HOME, "amount": "10"}, {"category": FOOD, "amount": "10"},
             {"category": "Expenses:Hobbies", "amount": "18.99"}]
    return {**SEEN["shop"], "payee": "Hobby shop", "splits": parts}, *({"tx_id": x, "was": was} for x in found)


@pytest.mark.parametrize("changed", [False, True])
def test_a_plan_that_puts_an_equal_line_in_the_place_of_another_is_refused_first(repo, changed):
    shop, one, two = twins(repo)
    before = state(repo)
    rows = [shop, {**one, "category": "Expenses:Hobbies"}, {**two, "category": FOOD if changed else "Expenses:Hobbies"}]
    out = apply(repo, edits=rows, dry_run=False)
    assert not out["ok"] and [r["row"] for r in out["refused"]] == ["edit 3"] and state(repo) == before
    assert "would name both: send this row in a plan of its own" in out["refused"][0]["text"]
    plans = [rows[2:], rows[:1]] if changed else [rows[:2]]
    for edits in plans:
        assert apply(repo, edits=edits, dry_run=False)["committed"], edits
        before = state(repo)
        out = apply(repo, edits=edits, dry_run=False)
        assert out["ok"] and set(statuses(out)) == {"done"} and state(repo) == before


# The commit has the checked bytes, on the branch and the commit where the plan began


def hook(root: Path, name: str, text: str) -> None:
    path = root / ".git/hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("#!/bin/sh\n" + text, encoding="utf-8", newline="\n")
    path.chmod(0o755)


@pytest.mark.parametrize("text", ['printf "normalized\\n" > "$1"\n',
                                  'printf "[books] %s\\n" "$(cat "$1")" > "$1.x" && mv "$1.x" "$1"\n'])
def test_a_hook_that_rewrites_the_message_hides_no_commit_of_another_program(repo, monkeypatch, text):
    hook(repo, "commit-msg", text)
    edits = [{**SEEN["shop"], "category": HOME}]
    before = ledger_text(repo)

    def close():
        append(repo / "biz/ledger/accounts.beancount", f"2025-02-01 close {HOME}\n")
        git(repo, "commit", "-q", "--no-verify", "-m", "concurrent", "--", "biz/ledger/accounts.beancount")

    at_commit(monkeypatch, close)
    out = apply(repo, edits=edits, dry_run=False)
    assert not out["ok"] and not out["committed"] and "another program made a commit" in out["summary"]
    assert subjects(repo) == ["concurrent", "init"] and git(repo, "status", "--porcelain") == ""
    assert ledger_text(repo) == before and ops.run("check.all", {"root": str(repo)})["ok"]
    out = apply(repo, edits=[{**SEEN["shop"], "category": FOOD}], dry_run=False)
    assert out["committed"] == git(repo, "rev-parse", "--short", "HEAD").strip()  # And with no other commit it works.


@pytest.mark.parametrize("end", [KeyboardInterrupt, "timeout", None])
@pytest.mark.parametrize("empty", [False, True])
def test_a_branch_that_has_the_same_plan_in_the_same_second_is_left_alone(repo, monkeypatch, end, empty):
    """empty: the other branch has the very tree that the plan makes, on top of another commit."""
    edits = [{**SEEN["shop"], "category": HOME}]
    main = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    git(repo, "checkout", "-q", "-b", "other")
    if empty:
        git(repo, "commit", "-q", "--allow-empty", "-m", "concurrent")
    else:
        accounts_commit(repo)
    assert apply(repo, edits=edits, dry_run=False)["committed"]
    other = git(repo, "rev-parse", "other")
    git(repo, "checkout", "-q", main)
    first = git(repo, "rev-parse", main)

    def act():
        git(repo, "checkout", "-q", "-f", "other")
        if end:
            raise subprocess.TimeoutExpired(["git"], 1) if end == "timeout" else end("now")

    at_commit(monkeypatch, act)
    if end is KeyboardInterrupt:
        with pytest.raises(end):
            apply(repo, edits=edits, dry_run=False)
    else:
        assert not apply(repo, edits=edits, dry_run=False)["ok"]
    assert (git(repo, "rev-parse", "other"), git(repo, "rev-parse", main)) == (other, first)
    assert git(repo, "status", "--porcelain") == "" and git(repo, "rev-parse", "HEAD") == other


@pytest.mark.parametrize("same", [0, 1])
@pytest.mark.parametrize("end", ["timeout", KeyboardInterrupt])
def test_a_commit_of_another_program_with_the_message_of_the_plan_stays(repo, monkeypatch, same, end):
    before, real = ledger_text(repo), core.git

    def act(root, *args, **kw):
        if args[0] != "commit":
            return real(root, *args, **kw)
        for n in range(same + 1):
            append(repo / "biz/ledger/accounts.beancount", "; concurrent\n")
            message = kw["data"] if n == same else "concurrent"  # The whole message, to the letter.
            git(repo, "commit", "-q", "-m", message, "--", "biz/ledger/accounts.beancount")
        raise subprocess.TimeoutExpired(["git"], 1) if end == "timeout" else end("now")

    monkeypatch.setattr(core, "git", act)
    edits = [{**SEEN["shop"], "category": HOME}]
    if end == "timeout":
        assert not apply(repo, edits=edits, dry_run=False)["ok"]
    else:
        with pytest.raises(end):
            apply(repo, edits=edits, dry_run=False)
    assert subjects(repo)[0] == "bookbot plan.apply: changed 1 entry" and len(subjects(repo)) == same + 2
    assert git(repo, "status", "--porcelain") == "" and ledger_text(repo) == before


def test_a_commit_with_an_old_date_is_known_after_a_timeout(repo, monkeypatch):
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2025-12-16T12:00:00+0000")
    real = core.git

    def late(root, *args, **kw):
        out = real(root, *args, **kw)
        if args[0] == "commit":
            raise subprocess.TimeoutExpired(["git"], 1)
        return out

    monkeypatch.setattr(core, "git", late)
    out = apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False)
    assert out["ok"] and out["committed"] == git(repo, "rev-parse", "--short", "HEAD").strip()
    assert git(repo, "status", "--porcelain") == ""


def test_two_commits_of_other_programs_around_the_one_of_the_plan_both_stay(repo, monkeypatch):
    """The second one comes before the plan can look at what happened. The plan is on no branch, so neither loses a
    line."""
    before, real = ledger_text(repo), core.git

    def busy(root, *args, **kw):
        if args[0] != "commit":
            return real(root, *args, **kw)
        accounts_commit(repo)
        out = real(root, *args, **kw)
        note(repo, "docs/notes.md", "newer\n")
        git(repo, "commit", "-q", "-m", "newer", "--", "docs/notes.md")
        return out

    monkeypatch.setattr(core, "git", busy)
    out = apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False)
    assert not out["ok"] and not out["committed"] and "another program made a commit" in out["summary"]
    assert subjects(repo) == ["newer", "concurrent", "init"] and git(repo, "status", "--porcelain") == ""
    assert git(repo, "show", "HEAD:biz/ledger/accounts.beancount").endswith("; concurrent\n")
    assert git(repo, "show", "HEAD:docs/notes.md") == "newer\n"
    assert git(repo, "show", "HEAD:biz/ledger/2025.beancount") == before == ledger_text(repo)
    assert git(repo, "diff", "--name-only", "HEAD~2", "HEAD").split() == ["biz/ledger/accounts.beancount",
                                                                          "docs/notes.md"]


DRAFT = f'''
2025-12-10 * "Draft" "Not ready"
  {BANK}  -2.00 USD
  Expenses:Hobbies  1.00 USD
'''


@pytest.mark.parametrize("end", [None, "timeout", KeyboardInterrupt])
@pytest.mark.parametrize("text", [DRAFT, "\n; a comment\n"])
def test_a_text_that_an_editor_saves_at_the_commit_is_not_in_it_and_not_lost(repo, monkeypatch, end, text):
    """The editor has the older text of the file, with no edit of the plan."""
    year = repo / "biz/ledger/2025.beancount"
    old, first = ledger_text(repo), git(repo, "rev-parse", "HEAD")

    def act():
        year.write_text(old + text, encoding="utf-8", newline="\n")
        if end:
            raise subprocess.TimeoutExpired(["git"], 1) if end == "timeout" else end("now")

    at_commit(monkeypatch, act)
    edits = [{**SEEN["shop"], "category": HOME}]
    if end is KeyboardInterrupt:
        with pytest.raises(end):
            apply(repo, edits=edits, dry_run=False)
    else:
        out = apply(repo, edits=edits, dry_run=False)
        assert out["ok"] is (end is None)
        said = out["summary"] if end else out["warnings"][-1]
        assert "biz/ledger/2025.beancount" in said and "ook at it" in said
    assert ledger_text(repo) == old + text and git(repo, "status", "--porcelain") == " M biz/ledger/2025.beancount\n"
    assert (git(repo, "rev-parse", "HEAD") == first) is (end is not None)
    git(repo, "checkout", "--", "biz/ledger/2025.beancount")  # What git has is what was checked.
    assert ops.run("check.all", {"root": str(repo)})["ok"] and "Draft" not in ledger_text(repo)
    assert (HOME in legs(by_import(repo, "shop"))) is (end is None)


@pytest.mark.parametrize("commit", [True, False])
def test_a_text_that_an_editor_saves_during_the_checks_is_not_lost(repo, monkeypatch, commit):
    old, real = ledger_text(repo), core.check_all_now

    def late(books):
        (repo / "biz/ledger/2025.beancount").write_text(old + DRAFT, encoding="utf-8", newline="\n")
        return real(books)

    monkeypatch.setattr(core, "check_all_now", late)
    out = ops.call("cash.add", {"root": str(repo), "book": "biz", "amount": "5", "payee": "Baker", "category": FOOD,
                                "commit": commit, "dry_run": False}, confirm="CASH")
    assert not out["ok"] and "was saved in another program at the same time, while the checks ran" in out["problems"][0]
    assert ledger_text(repo) == old + DRAFT and subjects(repo) == ["init"]


def test_a_text_that_an_editor_saves_right_before_the_write_is_not_lost(repo, monkeypatch):
    old, real = ledger_text(repo), core.commit_ready

    def ready(*args):
        real(*args)
        (repo / "biz/ledger/2025.beancount").write_text(old + DRAFT, encoding="utf-8", newline="\n")

    monkeypatch.setattr(core, "commit_ready", ready)
    out = apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False)
    assert not out["ok"] and ledger_text(repo) == old + DRAFT and subjects(repo) == ["init"]


def test_what_a_person_staged_is_never_in_the_commit_of_a_plan(repo, monkeypatch):
    note = repo / "docs/other.md"
    note.parent.mkdir(exist_ok=True)

    def act():
        note.write_text("two\n", encoding="utf-8", newline="\n")
        git(repo, "add", "docs/other.md")
        note.write_text("three\n", encoding="utf-8", newline="\n")

    at_commit(monkeypatch, act)
    out = apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False)
    assert out["committed"] and git(repo, "show", "--name-only", "--format=", "HEAD").split() == out["files"]
    assert git(repo, "status", "--porcelain") == "AM docs/other.md\n" and git(repo, "show", ":docs/other.md") == "two\n"


def test_a_version_of_the_ledger_that_a_person_stages_stops_the_plan_and_stays_staged(repo, monkeypatch):
    real, old = core.check_all_now, ledger_text(repo)

    def late(books):
        blob = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=(old + "; x\n").encode(),
                              capture_output=True, check=True).stdout.decode().strip()
        git(repo, "update-index", "--cacheinfo", f"100644,{blob},biz/ledger/2025.beancount")
        return real(books)

    monkeypatch.setattr(core, "check_all_now", late)
    out = apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False)
    assert not out["ok"] and "staged a version of biz/ledger/2025.beancount" in out["summary"]
    assert git(repo, "show", ":biz/ledger/2025.beancount") == old + "; x\n" and ledger_text(repo) == old


@pytest.mark.parametrize("text", ["echo '; hook' >> biz/ledger/2025.beancount\ngit add biz/ledger/2025.beancount\n",
                                  "echo '; new' > biz/ledger/extra.beancount\ngit add biz/ledger/extra.beancount\n"])
def test_a_hook_that_changes_the_books_in_the_commit_stops_the_plan(repo, text):
    """Nothing checked that text. Nothing of it stays in the folder either, whether the hook then refuses or not."""
    before = state(repo)
    for end, why in (("", "a commit hook of this folder changed"), ("echo no >&2\nexit 1\n", "refused the save")):
        hook(repo, "pre-commit", text + end)
        out = apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False)
        assert not out["ok"] and not out["committed"] and why in out["summary"]
        assert state(repo) == before and git(repo, "diff", "--cached") == ""


def test_an_unfinished_merge_stops_the_commit_of_a_plan(repo):
    head = git(repo, "rev-parse", "HEAD").strip()
    (repo / ".git/MERGE_HEAD").write_text(head + "\n", encoding="utf-8", newline="\n")
    before = state(repo)
    out = apply(repo, edits=[{**SEEN["shop"], "category": HOME}], dry_run=False)
    assert not out["ok"] and "is not finished" in out["summary"] and state(repo) == before
    assert (repo / ".git/MERGE_HEAD").exists()


# Two equal payments in one plan


def test_two_equal_new_cash_rows_warn_and_are_both_added(repo):
    row = FULL["cash"][0]
    rows = [row, {**row, "key": "k-2"}]
    dry = apply(repo, cash=rows)
    (warning,) = dry["warnings"]
    assert "another row of this plan pays Bakery the same amount on 2025-12-16, 7.50 USD" in warning
    assert any(p == f"Note: {warning}." for p in dry["previews"])
    out = apply(repo, cash=rows, dry_run=False)
    assert out["committed"] and out["warnings"] == [warning]
    assert sum(e.payee == "Bakery" for e in book(repo)) == 2
    assert apply(repo, cash=rows, dry_run=False)["warnings"] == []  # Both are in the books.
    other = [{**row, "key": name, "payee": name, "amount": "1"} for name in ("Market", "Kiosk")]
    assert apply(repo, cash=other)["warnings"] == []


# A new cash entry in the place of an edited one


SPLIT_LINE = f'''
2025-10-19 * "Market" "Many parts"
  import-id: "many"
  decided: "2025-12-17"
  {BANK}  -60.00 USD
  {FOOD}  10.00 USD
  {HOME}  10.00 USD
  Expenses:Hobbies  10.00 USD
  Expenses:Uncategorized  10.00 USD
  {FOOD}  10.00 USD
  {HOME}  10.00 USD
'''


def test_a_new_cash_entry_never_takes_the_tx_id_of_an_entry_that_the_plan_moves(repo):
    add_line(repo, SPLIT_LINE)
    pay = {"date": "2025-12-16", "payee": "Bakery", "amount": "7.50", "category": "Expenses:Hobbies"}
    assert ops.call("cash.add", {"root": str(repo), "book": "biz", **pay, "commit": True, "dry_run": False},
                    confirm="CASH")["committed"]
    fewer = {"import_id": "many", "was": {"date": "2025-10-19", "amount": "-60.00"},
             "splits": [{"category": FOOD, "amount": "60.00"}]}
    edits = [fewer, {**seen_by_id(repo, "Bakery"), "category": FOOD}]
    cash = [{**pay, "key": "k-1"}]
    before = state(repo)
    out = apply(repo, edits=edits, cash=cash, dry_run=False)
    assert not out["ok"] and [r["row"] for r in out["refused"]] == ["edit 2"] and state(repo) == before
    assert "would name both: send this row in a plan of its own" in out["refused"][0]["text"]
    for plan in ({"edits": edits}, {"cash": cash}):
        assert apply(repo, **plan, dry_run=False)["committed"]
        before = state(repo)
        out = apply(repo, **plan, dry_run=False)
        assert out["ok"] and set(statuses(out)) == {"done"} and state(repo) == before


def test_a_new_cash_entry_and_an_edit_that_was_done_before(repo):
    """The edit is done already, and the new entry would get the tx_id that its entry had."""
    add_line(repo, SPLIT_LINE)
    pay = {"date": "2025-12-16", "payee": "Bakery", "amount": "7.50", "category": "Expenses:Hobbies"}
    ops.call("cash.add", {"root": str(repo), "book": "biz", **pay, "commit": True, "dry_run": False}, confirm="CASH")
    edits = [{"import_id": "many", "was": {"date": "2025-10-19", "amount": "-60.00"},
              "splits": [{"category": FOOD, "amount": "60.00"}]}, {**seen_by_id(repo, "Bakery"), "category": FOOD}]
    assert apply(repo, edits=edits, dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, edits=edits, cash=[{**pay, "key": "k-1"}], dry_run=False)
    assert [r["row"] for r in out["refused"]] == ["edit 2"] and state(repo) == before


# Cash that went to a transfer account


@pytest.mark.parametrize("made", ["plan.apply", "cash.add"])
def test_a_cash_payment_that_becomes_a_transfer_is_done_the_second_time(repo, made):
    row = FULL["cash"][0]
    if made == "plan.apply":
        assert apply(repo, cash=[row], dry_run=False)["committed"]
    else:
        assert ops.call("cash.add", {"root": str(repo), "book": "biz", **row, "commit": True, "dry_run": False},
                        confirm="CASH")["committed"]
    seen = seen_by_id(repo, "Bakery")
    assert seen["was"]["amount"] == "-7.50"
    edits = [{**seen, "category": "Assets:Transfers:Card-Payments"}]
    assert apply(repo, edits=edits, dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, edits=edits, dry_run=False)
    assert out["ok"] and statuses(out) == ["done"] and state(repo) == before, out["refused"]
    assert seen_by_id(repo, "Bakery")["was"] == seen["was"]  # The wallet is still the side that paid.
    wrong = [{**edits[0], "was": {**seen["was"], "amount": "7.50"}}]
    assert "is not as you saw it" in apply(repo, edits=wrong, dry_run=False)["refused"][0]["text"]
    back = [{**seen_by_id(repo, "Bakery"), "category": HOME}]
    assert apply(repo, edits=back, dry_run=False)["committed"] and statuses(apply(repo, edits=back)) == ["done"]


def test_a_change_after_which_no_side_is_the_one_that_paid_is_refused_first(repo):
    append(repo / "biz/ledger/accounts.beancount", "2025-01-01 open Assets:Cash:Travel USD\n")
    commit_all(repo, "a second wallet")
    assert apply(repo, cash=[FULL["cash"][0]], dry_run=False)["committed"]
    before = state(repo)
    out = apply(repo, edits=[{**seen_by_id(repo, "Bakery"), "category": "Assets:Cash:Travel"}], dry_run=False)
    assert "would say which side" in out["refused"][0]["text"] and state(repo) == before


# The commit is made aside. It goes on its branch in one step, with the index, or not at all


EDIT = [{**SEEN["shop"], "category": HOME}]
YEAR, ACC = "biz/ledger/2025.beancount", "biz/ledger/accounts.beancount"
RESTAGE = "git add -u\n"  # A hook that formats files often ends like this.
posix = pytest.mark.skipif(sys.platform == "win32", reason="a POSIX shell hook")


def test_the_next_commit_of_another_program_has_only_its_own_file(repo, monkeypatch):
    """It is made of the whole index, right after git made the commit of the plan."""
    real = core.git

    def busy(root, *args, **kw):
        out = real(root, *args, **kw)
        if args[0] == "commit":
            note(repo, "docs/other.md", "a note\n")
            git(repo, "commit", "-q", "-m", "note")
        return out

    monkeypatch.setattr(core, "git", busy)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["ok"] and out["committed"] == git(repo, "rev-parse", "--short", "HEAD^").strip()
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["docs/other.md"]
    assert git(repo, "status", "--porcelain") == "" and HOME in legs(by_import(repo, "shop"))


def test_a_stop_at_any_step_leaves_the_commit_or_nothing(repo, monkeypatch):
    """The branch, the index and the files always agree: no later commit takes the plan back."""
    before, first = state(repo), git(repo, "rev-parse", "HEAD").strip()
    real, real_land, box = gitfiles._git, gitfiles.OwnCommit.land, {"on": False, "n": 0, "stop": 0}

    def land(own, timeout):
        box["on"] = True
        try:
            real_land(own, timeout)
        finally:
            box["on"] = False

    def counted(root, *args, **kw):
        if box["on"]:
            box["n"] += 1
            if box["n"] == box["stop"]:
                box["on"] = False
                raise KeyboardInterrupt
        return real(root, *args, **kw)

    monkeypatch.setattr(gitfiles.OwnCommit, "land", land)
    monkeypatch.setattr(gitfiles, "_git", counted)
    seen = set()
    while True:
        box |= {"n": 0, "stop": box["stop"] + 1}
        try:
            apply(repo, edits=EDIT, dry_run=False)
            stopped = False
        except KeyboardInterrupt:
            stopped = True
        assert not (repo / ".git/index.lock").exists()
        if git(repo, "rev-parse", "HEAD").strip() == first:
            assert state(repo) == before, box["stop"]
            seen.add("nothing")
        else:
            assert git(repo, "status", "--porcelain") == "" and HOME in legs(by_import(repo, "shop")), box["stop"]
            seen.add("the commit")
            git(repo, "reset", "-q", "--hard", first)
        if not stopped:
            break
    assert box["stop"] > 5 and seen == {"nothing", "the commit"}


@posix
def test_a_terminated_process_in_the_middle_of_the_publication_ends_after_it(repo):
    """The signal comes while git holds the branch for the commit of the plan."""
    path = repo / ".git/hooks/reference-transaction"
    path.parent.mkdir(exist_ok=True)
    path.write_text(f'#!/bin/sh\n[ "$1" = prepared ] && kill -TERM {os.getpid()}\nexit 0\n', encoding="utf-8",
                    newline="\n")
    path.chmod(0o755)
    with pytest.raises(SystemExit):
        apply(repo, edits=EDIT, dry_run=False)
    assert subjects(repo)[1:] == ["init"] and git(repo, "status", "--porcelain") == ""
    assert HOME in legs(by_import(repo, "shop"))


def at_publication(monkeypatch, act, name: str = "land") -> None:
    """Something happens after git made the commit aside, and before it is on the branch."""
    real = getattr(gitfiles.OwnCommit, name)
    monkeypatch.setattr(gitfiles.OwnCommit, name, lambda *args: [act(), real(*args)][1])


def test_a_version_that_is_staged_right_before_the_publication_stays_staged(repo, monkeypatch):
    before = ledger_text(repo)

    def stage():
        text = ledger_text(repo)
        append(repo / YEAR, "; mine\n")
        git(repo, "add", YEAR)
        (repo / YEAR).write_text(text, encoding="utf-8", newline="\n")

    at_publication(monkeypatch, stage)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and f"staged a version of {YEAR}" in out["summary"] and subjects(repo) == ["init"]
    assert git(repo, "show", f":{YEAR}").endswith("; mine\n") and ledger_text(repo) == before


def test_a_version_that_is_staged_at_the_first_update_of_the_index_is_never_written_over(repo, monkeypatch):
    real, done = gitfiles._git, []

    def busy(root, *args, **kw):
        if args[0] == "update-index" and not done and HOME in git(repo, "show", f"HEAD:{YEAR}").split("NEW HOBBY")[1][
                :200]:
            done.append(1)
            text = ledger_text(repo)
            append(repo / YEAR, "; mine\n")
            git(repo, "add", YEAR)
            (repo / YEAR).write_text(text, encoding="utf-8", newline="\n")
        return real(root, *args, **kw)

    monkeypatch.setattr(gitfiles, "_git", busy)
    apply(repo, edits=EDIT, dry_run=False)
    assert git(repo, "show", f":{YEAR}").endswith("; mine\n") is bool(done)
    assert git(repo, "status", "--porcelain") == ("MM " + YEAR + "\n" if done else "")


def test_no_other_program_can_stage_or_switch_while_the_commit_goes_on_its_branch(repo, monkeypatch):
    git(repo, "branch", "other")
    codes = []

    def other():
        note_path = repo / "docs/other.md"
        note_path.parent.mkdir(exist_ok=True)
        note_path.write_text("x\n", encoding="utf-8", newline="\n")
        codes.extend(subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False).returncode
                     for args in (["add", "docs/other.md"], ["commit", "-q", "--allow-empty", "-m", "x"],
                                  ["checkout", "-q", "other"]))

    at_publication(monkeypatch, other, "_advance")
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["ok"] and all(codes) and len(codes) == 3
    assert subjects(repo)[1:] == ["init"] and git(repo, "status", "--porcelain", "-uall") == "?? docs/other.md\n"


@pytest.mark.parametrize("detached", [False, True])
def test_a_branch_that_a_person_goes_to_at_the_last_moment_is_not_moved(repo, monkeypatch, detached):
    """Right before git takes hold of HEAD, by a command that needs no index. Both branches are at the same commit."""
    git(repo, "branch", "other")
    first = git(repo, "rev-parse", "HEAD")
    if detached:
        git(repo, "checkout", "-q", "--detach")
    before = ledger_text(repo)
    at_publication(monkeypatch, lambda: git(repo, "symbolic-ref", "HEAD", "refs/heads/other"), "_advance")
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and "went to another branch" in out["summary"] and ledger_text(repo) == before
    assert git(repo, "symbolic-ref", "HEAD").strip() == "refs/heads/other"
    assert set(git(repo, "for-each-ref", "--format=%(objectname)").split()) == {first.strip()}
    assert git(repo, "status", "--porcelain") == ""


def test_a_branch_that_takes_a_loose_head_with_it_is_not_moved(repo, monkeypatch):
    git(repo, "branch", "other")
    git(repo, "checkout", "-q", "--detach")
    first, before = git(repo, "rev-parse", "other"), ledger_text(repo)
    at_commit(monkeypatch, lambda: git(repo, "checkout", "-q", "other"))
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and not out["committed"] and "went to another branch" in out["summary"]
    assert git(repo, "rev-parse", "other") == first and ledger_text(repo) == before
    assert git(repo, "status", "--porcelain") == "" and git(repo, "symbolic-ref", "HEAD").strip() == "refs/heads/other"


@posix
@pytest.mark.parametrize("end", ["", "exit 1\n"])
def test_a_hook_that_stages_every_change_finds_no_text_of_an_editor(repo, monkeypatch, end):
    hook(repo, "pre-commit", RESTAGE + end)
    old = ledger_text(repo)
    at_commit(monkeypatch, lambda: (repo / YEAR).write_text(old + "; mine\n", encoding="utf-8", newline="\n"))
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["ok"] is (not end) and ledger_text(repo) == old + "; mine\n"
    assert git(repo, "status", "--porcelain") == f" M {YEAR}\n" and "; mine" not in git(repo, "show", f"HEAD:{YEAR}")
    assert len(subjects(repo)) == (1 if end else 2)


@posix
@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("name, draft", [("books.yaml", "books: [\n"),
                                         ("biz/ledger/rules/categorize.yaml", "rules: [\n")])
def test_a_draft_of_a_config_file_is_never_in_the_commit_of_a_plan(repo, monkeypatch, name, draft, staged):
    hook(repo, "pre-commit", RESTAGE)
    old = git(repo, "show", f"HEAD:{name}")

    def save():
        (repo / name).write_text(draft, encoding="utf-8", newline="\n")
        if staged:
            git(repo, "add", name)

    at_commit(monkeypatch, save)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["ok"] and git(repo, "show", "--name-only", "--format=", "HEAD").split() == [YEAR]
    assert git(repo, "show", f"HEAD:{name}") == old and (repo / name).read_text(encoding="utf-8") == draft
    assert git(repo, "status", "--porcelain") == f"{'M ' if staged else ' M'} {name}\n"


@posix
@pytest.mark.parametrize("name", ["books.yaml", "biz/ledger/rules/new.yaml", ".gitattributes", "plugins/x.py"])
def test_a_hook_that_adds_a_file_that_decides_what_loads_stops_the_plan(repo, name):
    before = state(repo)
    hook(repo, "pre-commit", f"mkdir -p plugins\necho '# x' >> {name}\ngit add {name}\n")
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and f"a commit hook of this folder changed {name}" in out["summary"] and state(repo) == before


@posix
@pytest.mark.parametrize("staged", [False, True])
def test_a_file_that_a_hook_adds_never_takes_the_place_of_the_one_of_a_person(repo, monkeypatch, staged):
    name = "docs/list.md"
    note(repo, name, "one\n")
    commit_all(repo, "a list")
    hook(repo, "pre-commit", f"echo two >> {name}\ngit add {name}\n")

    def save():
        (repo / name).write_text("mine\n", encoding="utf-8", newline="\n")
        if staged:
            git(repo, "add", name)

    at_commit(monkeypatch, save)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["ok"] and any(f"{name} in this folder is not as the commit" in w for w in out["warnings"])
    assert git(repo, "show", f"HEAD:{name}") == "one\ntwo\n" and (repo / name).read_text(encoding="utf-8") == "mine\n"
    assert git(repo, "show", f":{name}") == ("mine\n" if staged else "one\ntwo\n")
    assert git(repo, "status", "--porcelain") == f"{'M ' if staged else ' M'} {name}\n"


@posix
def test_a_hook_sees_the_repo_its_branch_and_the_files_of_the_commit(repo, tmp_path, monkeypatch):
    """Also programs in a folder that git ignores, a hooks folder with a path from the books, and post-commit."""
    git(repo, "config", "core.hooksPath", ".tools/hooks")
    append(repo / ".gitignore", ".tools/\n.venv/\n")
    (repo / ".venv/bin").mkdir(parents=True)
    tool = repo / ".venv/bin/tool"
    tool.write_text("#!/bin/sh\necho tool\n", encoding="utf-8", newline="\n")
    tool.chmod(0o755)
    commit_all(repo, "tools")
    first, seen, other = git(repo, "rev-parse", "HEAD").strip(), tmp_path / "seen", tmp_path / "another"
    other.mkdir()
    git(other, "init", "-q")
    hooks = repo / ".tools/hooks"
    hooks.mkdir(parents=True)
    for name, text in {
        "pre-commit": f"(git symbolic-ref --short HEAD; git rev-parse HEAD; git diff --cached --name-only; "
                      f"git status -s; .venv/bin/tool; grep -c '; mine' {YEAR}; git add -A; "
                      f"git -C {other} rev-parse --show-toplevel) > {seen}\n",
        "post-commit": f"(pwd -P; git rev-parse --short HEAD; git status -s) >> {seen}\n"}.items():
        (hooks / name).write_text("#!/bin/sh\n" + text, encoding="utf-8", newline="\n")
        (hooks / name).chmod(0o755)
    main = git(repo, "symbolic-ref", "--short", "HEAD").strip()
    at_commit(monkeypatch, lambda: append(repo / YEAR, "; mine\n"))
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["ok"] and git(repo, "show", "--name-only", "--format=", "HEAD").split() == [YEAR], out["summary"]
    assert seen.read_text(encoding="utf-8").splitlines() == [
        main, first, YEAR, f"M  {YEAR}", "tool", "0", str(other.resolve()), str(repo.resolve()), out["committed"],
        f" M {YEAR}"]


def test_a_commit_has_the_name_that_a_condition_in_the_git_settings_gives(repo, tmp_path, monkeypatch):
    """includeIf depends on the place of the git folder and on the branch: the commit is made in another folder."""
    other = tmp_path / "other.config"
    other.write_text('[user]\n\temail = "books@example.com"\n', encoding="utf-8", newline="\n")
    branch = tmp_path / "branch.config"
    branch.write_text('[user]\n\tname = "A \\"B\\" C"\n', encoding="utf-8", newline="\n")
    main = git(repo, "symbolic-ref", "--short", "HEAD").strip()
    settings = tmp_path / "global.config"
    settings.write_text(f'[includeIf "gitdir:{(repo / ".git").resolve().as_posix()}"]\n\tpath = {other.as_posix()}\n'
                        f'[includeIf "onbranch:{main}"]\n\tpath = {branch.as_posix()}\n', encoding="utf-8",
                        newline="\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    git(repo, "config", "--unset", "user.name")
    git(repo, "config", "--unset", "user.email")
    assert apply(repo, edits=EDIT, dry_run=False)["committed"]
    assert git(repo, "log", "-1", "--format=%an <%ae>").strip() == 'A "B" C <books@example.com>'


def test_an_index_in_two_parts_gets_the_commit_too(repo):
    git(repo, "config", "core.splitIndex", "true")
    git(repo, "update-index", "--split-index")
    note(repo, "docs/other.md", "x\n")
    assert apply(repo, edits=EDIT, dry_run=False)["committed"]
    assert git(repo, "status", "--porcelain") == "A  docs/other.md\n"


# The books of the commit pass the checks, not only the ones in the folder


def test_an_account_that_is_not_committed_never_hides_that_the_commit_does_not_load(repo):
    """Changed, staged, in a new file, or in a file that git does not show."""
    opening = "2025-01-01 open Expenses:NewCat USD\n"
    edits = [{**SEEN["shop"], "category": "Expenses:NewCat"}]
    main = repo / "biz/main.beancount"
    main.write_text(main.read_text(encoding="utf-8") + '\ninclude "ledger/more*.beancount"\n', encoding="utf-8",
                    newline="\n")
    note(repo, "biz/ledger/more.beancount", "; more\n")
    commit_all(repo, "a pattern")
    for where in ("changed", "staged", "new file", "ignored", "unchanged"):
        path = repo / (ACC if where in ("changed", "staged", "unchanged") else "biz/ledger/more2.beancount")
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        path.write_text(old + opening, encoding="utf-8", newline="\n")
        rel = path.relative_to(repo).as_posix()
        if where == "staged":
            git(repo, "add", rel)
        elif where == "ignored":
            (repo / ".git/info").mkdir(exist_ok=True)
            (repo / ".git/info/exclude").write_text(rel + "\n", encoding="utf-8", newline="\n")
        elif where == "unchanged":
            git(repo, "update-index", "--assume-unchanged", rel)
        before = state(repo)
        for dry_run in (True, False):
            out = apply(repo, edits=edits, dry_run=dry_run)
            assert not out["ok"] and not out["committed"] and state(repo) == before, where
            assert rel in out["summary"] and "Expenses:NewCat" in out["summary"], (where, out["summary"])
        assert path.read_text(encoding="utf-8") == old + opening
        if where == "ignored":
            path.unlink()
            (repo / ".git/info/exclude").write_text("", encoding="utf-8", newline="\n")
        elif where != "new file":
            git(repo, "update-index", "--no-assume-unchanged", rel)
            git(repo, "reset", "-q", "--hard")
        else:
            path.unlink()


def test_a_change_that_the_commit_does_not_need_stays_out_of_it(repo, monkeypatch):
    append(repo / ACC, "2025-01-01 open Expenses:NewCat USD\n")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs/new.md").write_text("x\n", encoding="utf-8", newline="\n")
    status = git(repo, "status", "--porcelain", "-uall")
    all_checks, check = [], core.check_all_now
    monkeypatch.setattr(core, "check_all_now", lambda *a: all_checks.append(1) or check(*a))
    assert apply(repo, edits=EDIT)["ok"]
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and out["warnings"] == [] and len(all_checks) == 1
    assert git(repo, "status", "--porcelain", "-uall") == status
    git(repo, "stash", "-q", "-u")  # A clean folder.
    assert ops.run("check.all", {"root": str(repo)})["ok"] and HOME in legs(by_import(repo, "shop"))


def test_books_that_git_never_had_complete_are_told_and_not_locked_out(repo):
    """The owner keeps a ledger file out of git: the last commit did not load on its own either."""
    append(repo / "biz/main.beancount", '\ninclude "ledger/private.beancount"\n')
    append(repo / ".gitignore", "private.beancount\n")
    (repo / "biz/ledger/private.beancount").write_text("; mine\n", encoding="utf-8", newline="\n")
    commit_all(repo, "private")
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and "biz/ledger/private.beancount is not in git" in out["warnings"][0]


# A text that an editor saves while the files are written


def at_replace(monkeypatch, name: str, act, after: bool = False) -> None:
    """Something happens at the moment when the file `name` is replaced, one time."""
    real, left = platform.replace, [1]

    def busy(tmp, target, **kw):
        mine = Path(target).name == Path(name).name and left
        if mine and not after:
            left.pop()
            act()
        real(tmp, target, **kw)
        if mine and after:
            left.pop()
            act()

    monkeypatch.setattr(platform, "replace", busy)


def test_a_text_that_is_saved_between_two_files_of_a_plan_is_not_lost(repo, monkeypatch):
    before = state(repo)
    at_replace(monkeypatch, YEAR, lambda: append(repo / ACC, "; mine\n"), after=True)
    out = apply(repo, **FULL, dry_run=False)
    assert not out["ok"] and f"{ACC} was saved in another program at the same time" in out["problems"][0]
    assert (repo / ACC).read_text(encoding="utf-8").endswith("; mine\n")
    assert git(repo, "status", "--porcelain") == f" M {ACC}\n" and subjects(repo) == ["init"]
    after = state(repo)
    assert {k for k in before[0] if before[0][k] != after[0].get(k)} == {ACC} and set(after[0]) == set(before[0])


@pytest.mark.parametrize("when", ["the write", "the rollback"])
def test_a_text_that_is_saved_at_the_very_replace_of_its_file_is_not_lost(repo, monkeypatch, when):
    """The editor writes into the file that the replace takes away."""
    old, real = ledger_text(repo), core.check_all_now
    if when == "the write":
        at_replace(monkeypatch, YEAR, lambda: append(repo / YEAR, "; mine\n"))
    else:
        def bad(books):
            real(books)
            at_replace(monkeypatch, YEAR, lambda: append(repo / YEAR, "; mine\n"))
            return ["biz load: boom"]

        monkeypatch.setattr(core, "check_all_now", bad)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and ledger_text(repo).endswith("; mine\n") and subjects(repo) == ["init"]
    assert when == "the rollback" or ledger_text(repo) == old + "; mine\n"
    assert [p.name for p in (repo / "biz/ledger").iterdir() if p.name.startswith(".2025")] == []


def test_a_text_that_is_saved_after_the_plan_was_made_is_not_lost(repo, monkeypatch):
    """With no commit, nothing else says that the file is another one now."""
    old, real = ledger_text(repo), core.apply_plan

    def late(*args, **kw):
        append(repo / YEAR, "; mine\n")
        return real(*args, **kw)

    monkeypatch.setattr(core, "apply_plan", late)
    out = ops.call("tx.edit", {"root": str(repo), "book": "biz", "import_id": "shop", "account": HOME,
                               "dry_run": False}, confirm="EDIT")
    assert not out["ok"] and ledger_text(repo) == old + "; mine\n"


def rename_over(path: Path, text: str) -> None:
    """As an editor that saves in one step: a new file takes the place of the old one."""
    other = path.with_name("editor-save.new")
    other.write_text(text, encoding="utf-8", newline="\n")
    os.replace(other, path)


@pytest.mark.parametrize("native", [True, False], ids=["a swap of the system", "no swap"])
@pytest.mark.parametrize("when", ["the write", "the rollback"])
def test_a_file_that_an_editor_puts_in_the_place_of_a_ledger_is_not_lost(repo, monkeypatch, when, native):
    old, real = ledger_text(repo), core.check_all_now
    if not native:
        monkeypatch.setattr(platform, "_rename", lambda *a: False, raising=False)

    def save():
        rename_over(repo / YEAR, ledger_text(repo) + "; mine\n")

    if when == "the write":
        at_replace(monkeypatch, YEAR, save)
    else:
        def bad(books):
            real(books)
            at_replace(monkeypatch, YEAR, save)
            return ["biz load: boom"]

        monkeypatch.setattr(core, "check_all_now", bad)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and ledger_text(repo).endswith("; mine\n") and subjects(repo) == ["init"]
    assert YEAR in out["summary"] and git(repo, "status", "--porcelain") == f" M {YEAR}\n"
    assert when == "the rollback" or ledger_text(repo) == old + "; mine\n"
    assert [p.name for p in (repo / "biz/ledger").iterdir() if p.name.startswith((".2025", "editor"))] == []


def busy_install(monkeypatch, root: Path, busy) -> None:
    """The files are written as on Windows. busy(source, target): another program has the file open at this rename."""
    install, rename = gitfiles.install, os.rename

    def held(src, dst):
        if busy(Path(src), Path(dst)):
            raise PermissionError(13, "being used by another process", str(src))
        rename(src, dst)

    def windows(*args, **kw):
        with monkeypatch.context() as patch:
            patch.setattr(sys, "platform", "win32")
            patch.setattr(os, "rename", held)
            return install(*args, **kw)

    monkeypatch.setattr(gitfiles, "install", windows)


def test_a_ledger_that_is_open_for_a_moment_on_windows_is_not_lost(repo, monkeypatch):
    """A virus scanner reads the new file, and then the old one, right after each was made."""
    left = [1, 1]
    names = sorted(p.name for p in (repo / "biz/ledger").iterdir())
    busy_install(monkeypatch, repo, lambda src, dst: src.name != "2025.beancount" and left and left.pop())
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and not left and HOME in legs(by_import(repo, "shop")), out["summary"]
    assert sorted(p.name for p in (repo / "biz/ledger").iterdir()) == names and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("editor", [False, True])
def test_a_save_of_an_editor_is_not_lost_when_a_file_is_open_for_a_moment(repo, monkeypatch, editor):
    old, swap, left, saves = ledger_text(repo), platform._swap, [1], [1] if editor else []
    names = sorted(p.name for p in (repo / "biz/ledger").iterdir())

    def save_and_swap(one, two, **kw):
        if saves:
            saves.pop()
            rename_over(repo / YEAR, old + "; mine\n")
        swap(one, two, **kw)

    monkeypatch.setattr(platform, "_swap", save_and_swap)
    busy_install(monkeypatch, repo, lambda src, dst: ".tmp." in src.name and left and left.pop())
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not left and not saves and bool(out["committed"]) is not editor, out["summary"]
    assert not editor or ledger_text(repo) == old + "; mine\n"
    assert sorted(p.name for p in (repo / "biz/ledger").iterdir()) == names


# A dry run changes nothing in the repo, and each command check runs one time


def commanded(root: Path, tmp_path: Path, *lines: str, ident: str = "mine") -> Path:
    """A command check in books.yaml, a script outside the repo. The file that says in which folder it ran."""
    from bookbot import config

    script, seen = tmp_path / f"{ident}.py", tmp_path / f"{ident}.txt"
    script.write_text("\n".join(("import os, subprocess, sys", "from pathlib import Path",
                                 f"with open({str(seen)!r}, 'a', encoding='utf-8') as f:",
                                 "    f.write(os.getcwd() + '\\n')", *lines, "")), encoding="utf-8", newline="\n")
    append(root / "books.yaml", f"checks:\n  - id: {ident}\n    run: {json.dumps([sys.executable, str(script)])}\n")
    commit_all(root, "a check")
    config._load.cache_clear()
    return seen


def inside(root: Path) -> dict[str, bytes]:
    """Each file of .git with its bytes: the index, the refs, the logs, the objects."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in (root / ".git").rglob("*") if p.is_file()}


GIT_ADD = f"subprocess.run(['git', 'add', {YEAR!r}], check=True)"
MARKER = "Path('.git/marker').write_text('x', encoding='utf-8')"


@pytest.mark.parametrize("dirty", [False, True])
def test_a_command_check_runs_one_time_and_never_in_a_dry_run(repo, tmp_path, dirty):
    seen = commanded(repo, tmp_path)
    if dirty:
        (repo / "notes.md").write_text("mine\n", encoding="utf-8", newline="\n")
    assert apply(repo, edits=EDIT)["ok"] and not seen.exists()
    assert apply(repo, edits=EDIT, dry_run=False)["committed"]
    places = seen.read_text(encoding="utf-8").splitlines()
    assert len(places) == 1 and Path(places[0]).resolve() != repo.resolve()


@pytest.mark.parametrize("undo", [False, True])
def test_a_command_check_with_git_in_it_never_changes_the_repo(repo, tmp_path, undo):
    """It stages and commits, writes in .git and sets a setting: all of that is in the copy that it checks."""
    seen = commanded(repo, tmp_path, GIT_ADD, MARKER, "assert Path('.git/index').is_file()",
                     "subprocess.run(['git', 'config', 'user.name', 'other'], check=True)",
                     "log = subprocess.run(['git', 'log', '--format=%s'], check=True, capture_output=True).stdout",
                     "assert log.endswith(b'init\\n')",
                     "subprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', 'of the check'], check=True)",
                     "subprocess.run(['git', 'branch', 'more'], check=True)")
    if undo:
        append(repo / YEAR, "; more\n")
        commit_all(repo, "more")
    (repo / "notes.md").write_text("mine\n", encoding="utf-8", newline="\n")
    status, before = git(repo, "status", "--porcelain"), inside(repo)

    def call(dry_run):
        return (ops.run("changes.undo", {"root": str(repo), "dry_run": dry_run}) if undo else
                apply(repo, edits=EDIT, dry_run=dry_run))

    assert call(True)["ok"] and inside(repo) == before and not seen.exists()
    out = call(False)
    assert out["committed"], out["summary"]
    assert git(repo, "status", "--porcelain") == status == "?? notes.md\n" and not (repo / ".git/marker").exists()
    assert "of the check" not in subjects(repo) and "refs/heads/more" not in git(repo, "for-each-ref")
    assert git(repo, "config", "user.name").strip() == "t" and len(seen.read_text(encoding="utf-8").splitlines()) == 1


def test_the_place_of_git_in_the_environment_does_not_lead_a_check_to_the_repo(repo, tmp_path, monkeypatch):
    commanded(repo, tmp_path, GIT_ADD, MARKER)
    (repo / "notes.md").write_text("mine\n", encoding="utf-8", newline="\n")
    monkeypatch.setenv("GIT_INDEX_FILE", str(repo / ".git/index"))
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and git(repo, "status", "--porcelain") == "?? notes.md\n", out["summary"]
    assert os.environ["GIT_DIR"] == str(repo / ".git") and not (repo / ".git/marker").exists()


@pytest.mark.parametrize("start", [True, False])
def test_a_command_check_that_needs_a_file_that_is_not_committed(repo, tmp_path, start):
    """It passes in the folder only. The last commit fails too (start): the owner is told. Else the write is refused."""
    code = "import sys; sys.exit(0 if Path('data.txt').read_text(encoding='utf-8') == 'yes' else 1)"
    if not start:
        code = (f"import sys; year = Path({YEAR!r}).read_text(encoding='utf-8'); "
                "sys.exit('Household' in year.split('SHOP')[1][:200] "
                "and Path('data.txt').read_text(encoding='utf-8') != 'yes')")
    (repo / "data.txt").write_text("no", encoding="utf-8", newline="\n")
    commanded(repo, tmp_path, code)
    (repo / "data.txt").write_text("yes", encoding="utf-8", newline="\n")
    before = state(repo)
    out = apply(repo, edits=EDIT, dry_run=False)
    said = out["warnings"][0] if start else out["summary"]
    assert bool(out["committed"]) is start and "data.txt" in said, out
    assert start or state(repo) == before


def git_folder(root: Path) -> dict[str, bytes]:
    """The files of .git, but for the objects: a commit that fails leaves some that nothing names."""
    return {k: v for k, v in inside(root).items() if not k.startswith(".git/objects/")}


@posix
@pytest.mark.parametrize("undo", [False, True])
def test_a_check_that_stages_leaves_nothing_after_a_commit_that_fails(repo, tmp_path, undo):
    """Nothing else is changed in the folder."""
    seen = commanded(repo, tmp_path, GIT_ADD, MARKER)
    if undo:
        append(repo / YEAR, "; more\n")
        commit_all(repo, "more")
    hook(repo, "pre-commit", "echo nope >&2\nexit 1\n")
    git(repo, "status")
    before, files = state(repo), git_folder(repo)
    out = (ops.run("changes.undo", {"root": str(repo), "dry_run": False}) if undo else
           apply(repo, edits=EDIT, dry_run=False))
    assert not out["ok"] and "nope" in out["summary"] and len(seen.read_text(encoding="utf-8").splitlines()) == 1
    assert git_folder(repo) == files and state(repo) == before and before[2] == ""


@pytest.mark.parametrize("dirty", [False, True])
def test_a_check_that_stages_and_fails_leaves_nothing(repo, tmp_path, dirty):
    """It runs again, in a copy of the folder, to find out why."""
    seen = commanded(repo, tmp_path, GIT_ADD, MARKER, "print('no pets')", "sys.exit(3)")
    if dirty:
        (repo / "notes.md").write_text("mine\n", encoding="utf-8", newline="\n")
    git(repo, "status")
    before, files = state(repo), git_folder(repo)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and "check.all fails after the write: all mine: no pets" in out["summary"]
    assert git_folder(repo) == files and state(repo) == before
    assert str(repo) not in seen.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("start", [True, False])
def test_a_command_check_that_needs_a_file_that_git_ignores(repo, tmp_path, start):
    """start: the last commit fails too, so the owner is told. Else the write is refused: a copy of the repo would not
    pass its checks."""
    append(repo / ".gitignore", "data.txt\n")
    wants = "True" if start else f"'Household' in Path({YEAR!r}).read_text(encoding='utf-8').split('SHOP')[1][:200]"
    seen = commanded(repo, tmp_path, f"sys.exit({wants} and not Path('data.txt').exists())")
    (repo / "data.txt").write_text("local\n", encoding="utf-8", newline="\n")
    before = state(repo)
    assert before[2] == ""
    out = apply(repo, edits=EDIT, dry_run=False)
    assert bool(out["committed"]) is start and str(repo) not in seen.read_text(encoding="utf-8").splitlines(), out
    if start:
        assert "do not pass the checks on their own" in out["warnings"][0]
    else:
        assert "needs a file that is not in git" in out["summary"] and state(repo) == before
        (repo / "data.txt").unlink()
        assert ops.run("check.all", {"root": str(repo)})["ok"]


@posix
def test_a_check_that_passes_in_the_folder_only_is_not_called_a_failed_one(repo, tmp_path):
    """The copy of the folder has all that is there: empty folders, links, what git ignores, a repo in the repo."""
    append(repo / ".gitignore", "cache/\n*.log\n")
    lines = ["for name in ('empty', 'cache/x', 'biz/a.log', 'other/x', 'mine.txt', 'biz/link/x', '.venv/x'):",
             "    assert Path(name).exists(), name",
             "assert not Path('README.md').exists() and Path('biz/link').is_symlink()",
             "Path('.git/marker').write_text('x', encoding='utf-8')", "Path('empty/made').mkdir()"]
    (repo / "README.md").write_text("x\n", encoding="utf-8", newline="\n")
    seen = commanded(repo, tmp_path, *lines)
    (repo / "README.md").unlink()
    for folder in ("empty", "cache", "other", ".venv"):
        (repo / folder).mkdir()
        if folder != "empty":
            (repo / folder / "x").write_text("x\n", encoding="utf-8", newline="\n")
    git(repo / "other", "init", "-q")
    (repo / "biz/a.log").write_text("x\n", encoding="utf-8", newline="\n")
    (repo / "mine.txt").write_text("x\n", encoding="utf-8", newline="\n")
    (repo / "biz/link").symlink_to("../cache", target_is_directory=True)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and "do not pass the checks on their own" in out["warnings"][0], out
    assert str(repo) not in seen.read_text(encoding="utf-8").splitlines()
    assert not (repo / ".git/marker").exists() and list((repo / "empty").iterdir()) == []


def test_a_command_check_that_the_change_fails_is_a_failed_check(repo, tmp_path):
    commanded(repo, tmp_path, "print('no pets')", "sys.exit(3)")
    for name in ("", "notes.md"):
        if name:
            (repo / name).write_text("mine\n", encoding="utf-8", newline="\n")
        before = state(repo)
        out = apply(repo, edits=EDIT, dry_run=False)
        assert not out["ok"] and "check.all fails after the write: all mine: no pets" in out["summary"]
        assert state(repo) == before


@posix
@pytest.mark.parametrize("kind", ["plan", "undo", "monitor"])
def test_no_hook_of_the_repo_runs_in_a_dry_run(repo, tmp_path, kind):
    """post-index-change runs for each index that git writes, also for a temporary one."""
    if kind == "undo":
        append(repo / YEAR, "; more\n")
        commit_all(repo, "more")
    seen = tmp_path / "seen"
    git(repo, "status")
    for name in ("post-index-change", "reference-transaction", "post-checkout", "pre-commit", "fsmonitor"):
        hook(repo, name, f"echo {name} >> {seen}\necho x >> staged-audit.txt\n")
    if kind == "monitor":
        git(repo, "config", "core.fsmonitor", ".git/hooks/fsmonitor")
    os.utime(repo / ACC)  # A git status that may write would note this time in the index.
    before, files = inside(repo), sorted(p.name for p in repo.iterdir())
    out = ops.run("changes.undo", {"root": str(repo)}) if kind == "undo" else apply(repo, edits=EDIT)
    assert out["ok"] and out["dry_run"] and not seen.exists()
    assert inside(repo) == before and sorted(p.name for p in repo.iterdir()) == files


@posix
def test_a_save_runs_only_the_hooks_of_its_commit(repo, tmp_path):
    seen = tmp_path / "seen"
    for name in ("post-index-change", "pre-commit"):
        hook(repo, name, f"echo {name} >> {seen}\n" + (
            "echo no >&2\nexit 1\n" if name == "pre-commit" else "echo x >> staged-audit.txt\n"))
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and "refused the save" in out["summary"] and not (repo / "staged-audit.txt").exists()
    assert seen.read_text(encoding="utf-8").split() == ["pre-commit"]


# The branch and the index move together, or not at all


def refuse_index(monkeypatch, root: Path) -> list:
    """Another program has the index open: it cannot be replaced (Windows)."""
    real, tried = platform.replace, []

    def held(tmp, target, **kw):
        if Path(target).name == "index" and Path(target).parent.name == ".git":
            tried.append(str(target))
            raise PermissionError(13, "in use", str(target))
        return real(tmp, target, **kw)

    monkeypatch.setattr(platform, "replace", held)
    return tried


def test_an_index_that_cannot_be_replaced_leaves_no_staged_reversal(repo, monkeypatch):
    before, names = state(repo), sorted(p.name for p in (repo / ".git").iterdir())
    with monkeypatch.context() as patch:
        tried = refuse_index(patch, repo)
        out = apply(repo, edits=EDIT, dry_run=False)
    assert tried and not out["ok"] and "holds the list of staged files" in out["summary"]
    assert state(repo) == before and {"index.lock", "HEAD.lock"}.isdisjoint(p.name for p in (repo / ".git").iterdir())
    assert {n for n in names if n.startswith("index")} == {
        p.name for p in (repo / ".git").iterdir() if p.name.startswith("index")}
    note(repo, "file.md", "x\n")
    git(repo, "commit", "-q", "-m", "a file")
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["file.md"]
    assert apply(repo, edits=EDIT, dry_run=False)["committed"] and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("command, nth", [("ls-tree", 1), ("ls-tree", 2), ("diff-tree", 1), ("rev-list", 1)])
def test_a_tree_that_git_cannot_read_is_not_an_empty_one(repo, monkeypatch, command, nth):
    """nth: which of the reads of the new commit fails. The second one makes the new index."""
    before, real, seen = state(repo), gitfiles._git, []

    def broken(root, *args, **kw):
        out = real(root, *args, **kw)
        new = args[-1] == "HEAD" if command == "rev-list" else any(
            re.fullmatch(r"[0-9a-f]{40}", a) and a != before[1].strip() for a in args)
        if command in args and new and (command != "ls-tree" or YEAR in args[-1]):
            seen.append(args)
            if len(seen) == nth:
                return subprocess.CompletedProcess(args, 128, b"", b"fatal: unable to read tree\n")
        return out

    with monkeypatch.context() as patch:
        patch.setattr(gitfiles, "_git", broken)
        out = apply(repo, edits=EDIT, dry_run=False)
    assert len(seen) >= nth and not out["ok"] and "unable to read tree" in out["summary"]
    assert state(repo) == before
    note(repo, "file.md", "x\n")
    git(repo, "commit", "-q", "-m", "a file")
    assert git(repo, "show", "--name-status", "--format=", "HEAD") == "A\tfile.md\n"


@pytest.mark.parametrize("command", ["status", "ls-files"])
def test_a_plan_does_not_start_when_git_cannot_read_the_folder(repo, monkeypatch, command):
    before, real = state(repo), gitfiles._git

    def broken(root, *args, **kw):
        if command in args:
            return subprocess.CompletedProcess(args, 128, b"", b"fatal: index file corrupt\n")
        return real(root, *args, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(gitfiles, "_git", broken)
        try:
            out = apply(repo, edits=EDIT, dry_run=False)
            assert not out["ok"] and "index file corrupt" in out["summary"]
        except OpError as e:
            assert "index file corrupt" in str(e)
    assert state(repo) == before


@posix
@pytest.mark.parametrize("killed", [False, True])
def test_a_hook_that_holds_the_branch_too_long_leaves_no_lock(repo, tmp_path, monkeypatch, killed):
    """killed: git gets no chance to take its locks away. The locks of another program stay."""
    hook(repo, "reference-transaction", f'[ "$1" = prepared ] && [ ! -e {tmp_path}/once ] && : > {tmp_path}/once && '
                                        "sleep 5\nexit 0\n")
    monkeypatch.setattr(gitfiles, "REF_WAIT", 1.0)
    if killed:
        monkeypatch.setattr(gitfiles, "_end", lambda proc: proc.kill(), raising=False)
    other = repo / ".git/refs/heads/other.lock"
    other.write_text("theirs\n", encoding="utf-8", newline="\n")
    before = state(repo)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert [p.name for p in (repo / ".git").rglob("*.lock")] == ["other.lock"]
    assert not out["ok"] and "did not end in 1 s" in out["summary"] and state(repo) == before
    assert apply(repo, edits=EDIT, dry_run=False)["committed"] and git(repo, "status", "--porcelain") == ""


# What the books load, whatever its name is


NEW = "2025-01-01 open Expenses:NewCat USD\n"
NEWCAT = [{**SEEN["shop"], "category": "Expenses:NewCat"}]


def include(root: Path, pattern: str) -> None:
    append(root / "biz/main.beancount", f'\ninclude "{pattern}"\n')


@pytest.mark.parametrize("where", ["a hidden file", "a hidden new file", "an ignored file with another end",
                                   "a text file"])
def test_an_account_in_a_file_with_any_name_never_hides_that_the_commit_does_not_load(repo, where):
    name, pattern = {"a hidden file": (".extra.beancount", ".extra.beancount"),
                     "a hidden new file": (".more.beancount", ".*.beancount"),
                     "an ignored file with another end": ("more.bean", "*.bean"),
                     "a text file": ("more.txt", "more.txt")}[where]
    include(repo, f"ledger/{pattern}")
    path = repo / "biz/ledger" / name
    first = path.with_name({".more.beancount": ".a.beancount", "more.bean": "existing.bean"}.get(name, name))
    first.write_text("; nothing\n", encoding="utf-8", newline="\n")
    if where == "an ignored file with another end":
        append(repo / ".gitignore", "more.bean\n")
    commit_all(repo, "a pattern")
    path.write_text(NEW, encoding="utf-8", newline="\n")
    before = state(repo)
    for dry_run in (True, False):
        out = apply(repo, edits=NEWCAT, dry_run=dry_run)
        assert not out["ok"] and not out["committed"] and state(repo) == before
        assert f"biz/ledger/{name}" in out["summary"] and "Expenses:NewCat" in out["summary"], out["summary"]


def test_an_account_that_is_taken_away_right_after_the_checks_stops_the_plan(repo, monkeypatch):
    old, real = (repo / ACC).read_text(encoding="utf-8"), core.check_all_now
    append(repo / ACC, NEW)
    seen = []

    def check(books):
        seen.append(real(books))
        (repo / ACC).write_text(old, encoding="utf-8", newline="\n")
        return seen[-1]

    monkeypatch.setattr(core, "check_all_now", check)
    out = apply(repo, edits=NEWCAT, dry_run=False)
    assert seen == [[]] and not out["ok"] and "Expenses:NewCat" in out["summary"], out
    assert subjects(repo) == ["init"] and git(repo, "status", "--porcelain") == ""
    assert ops.run("check.all", {"root": str(repo)})["ok"]


@posix
@pytest.mark.parametrize("name, act", [
    ("biz/ledger/more.txt", "echo invalid >> biz/ledger/more.txt\ngit add biz/ledger/more.txt\n"),
    ("biz/ledger/more.txt", "echo '; fine' >> biz/ledger/more.txt\ngit add biz/ledger/more.txt\n"),
    ("biz/ledger/more.txt", "git rm -q -f biz/ledger/more.txt\n"),
    ("docs/real.md", "echo invalid >> docs/real.md\ngit add docs/real.md\n")])
def test_a_hook_that_changes_a_file_that_the_books_load_stops_the_plan(repo, name, act):
    include(repo, "ledger/more.txt")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "biz/ledger/more.txt").write_text("; nothing\n", encoding="utf-8", newline="\n")
    if name.startswith("docs"):  # The books load a link to it.
        (repo / name).write_text("; nothing\n", encoding="utf-8", newline="\n")
        (repo / "biz/ledger/more.txt").unlink()
        (repo / "biz/ledger/more.txt").symlink_to("../../docs/real.md")
    commit_all(repo, "a text")
    hook(repo, "pre-commit", act)
    before = state(repo)
    out = apply(repo, edits=EDIT, dry_run=False)
    assert not out["ok"] and f"a commit hook of this folder changed {name}" in out["summary"] and state(repo) == before


@posix
def test_a_note_that_a_hook_makes_stays_in_the_commit(repo):
    hook(repo, "pre-commit", "mkdir -p docs\necho invalid > docs/list.txt\ngit add docs/list.txt\n")
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and "docs/list.txt" in out["warnings"][0] and git(repo, "status", "--porcelain") == ""
    assert ops.run("check.all", {"root": str(repo)})["ok"]


# A filter of git


def filtered(root: Path, clean: str, smudge: str = "cat") -> None:
    git(root, "config", "filter.mine.clean", clean)
    git(root, "config", "filter.mine.smudge", smudge)
    (root / ".gitattributes").write_text(f"{YEAR} filter=mine\n", encoding="utf-8", newline="\n")
    commit_all(root, "a filter")


@posix
@pytest.mark.parametrize("other", ["Expenses:Groceries", "Expenses:Missing"])
def test_a_filter_that_changes_what_a_plan_says_stops_it(repo, other):
    filtered(repo, f"sed s/Expenses:Household/{other}/")
    before = state(repo)
    for dry_run in (True, False):
        out = apply(repo, edits=EDIT, dry_run=dry_run)
        assert not out["ok"] and not out["committed"] and f"would not keep {YEAR}" in out["summary"]
        assert state(repo) == before


@posix
@pytest.mark.parametrize("clean, smudge", [("tr a-z b-za", "tr b-za a-z"), ("sed 's/[ ]*$//; /^; /d'", "cat")])
def test_a_filter_that_gives_the_same_books_back_is_fine(repo, clean, smudge):
    """One that hides the text in git, and one that takes comments and spaces away."""
    append(repo / YEAR, "; a comment  \n")
    filtered(repo, clean, smudge)
    assert apply(repo, edits=EDIT)["ok"]
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and HOME in legs(by_import(repo, "shop")), out["summary"]
    (repo / YEAR).unlink()
    git(repo, "checkout", "--", YEAR)
    assert HOME in legs(by_import(repo, "shop"))


def test_other_line_ends_in_git_are_fine(repo):
    git(repo, "config", "core.autocrlf", "true")
    data = (repo / YEAR).read_bytes().replace(b"\n", b"\r\n")
    (repo / YEAR).write_bytes(data)
    git(repo, "add", YEAR)  # The same text for git: nothing is staged.
    assert git(repo, "status", "--porcelain") == "" and apply(repo, edits=EDIT)["ok"]
    out = apply(repo, edits=EDIT, dry_run=False)
    assert out["committed"] and git(repo, "status", "--porcelain") == "", out["summary"]
    assert b"\r" not in subprocess.run(["git", "-C", str(repo), "show", f"HEAD:{YEAR}"], capture_output=True,
                                       check=True).stdout


# What the page To sort asks of a plan


def test_a_line_that_somebody_sorted_since_is_refused_when_the_row_says_that_it_waited(repo):
    row = {**SEEN["shop"], "category": FOOD, "waiting": True}
    assert apply(repo, edits=[{**row, "category": HOME}], dry_run=False)["committed"]
    head = git(repo, "rev-parse", "HEAD")
    out = apply(repo, edits=[row, {**SEEN["market"], "category": FOOD, "waiting": True}], dry_run=False)
    assert not out["ok"] and [r["row"] for r in out["refused"]] == ["edit 1"]
    assert "changed since it was listed" in out["refused"][0]["text"] and git(repo, "rev-parse", "HEAD") == head
    again = apply(repo, edits=[{**row, "category": HOME}], dry_run=False)  # The same choice: it is done already.
    assert again["ok"] and not again["written"] and again["rows"][0]["status"] == "done"
    assert apply(repo, edits=[{**row, "waiting": False}], dry_run=False)["committed"]  # A change of mind.
    assert FOOD in legs(by_import(repo, "shop"))


def test_a_plan_opens_a_transfer_account_and_no_other_bank_account(repo):
    way = "Assets:Transfers:Own-Accounts"
    out = apply(repo, categories=[{"account": way}], edits=[{**SEEN["shop"], "category": way}], dry_run=False)
    assert out["committed"] and out["sentences"][0] == (
        "Make a new account for transfers: Own Accounts (a transfer, not spending).")
    assert legs(by_import(repo, "shop"))[way] == Decimal("38.99")
    for account in ("Assets:Bank:Other", "Assets:Transfers:Uncategorized", "Liabilities:Card"):
        out = apply(repo, categories=[{"account": account}])
        assert "is not a new category" in out["refused"][0]["text"], account


def withdrawals(root: Path, count: int = 3) -> list[dict]:
    append(root / "biz/ledger/2025.beancount", "".join(f"""
2025-12-0{n} ! "ATM {n}" "Cash withdrawal"
  import-id: "atm/{n}"
  {BANK}  -40.00 USD
  Expenses:Uncategorized  40.00 USD
""" for n in range(1, count + 1)))
    commit_all(root, "withdrawals")
    return [{"import_id": f"atm/{n}", "was": {"date": f"2025-12-0{n}", "amount": "-40.00"}, "waiting": True}
            for n in range(1, count + 1)]


def test_a_plan_settles_many_withdrawals_in_one_commit(repo):
    wallet, spent, lost = withdrawals(repo)
    rows = [{**wallet, "settle": "wallet"}, {**spent, "settle": "spent", "category": FOOD},
            {**lost, "settle": "untracked"}]
    out = apply(repo, edits=rows, dry_run=False)
    assert out["committed"] and "This makes the new account Untracked." in out["sentences"][2]
    where = [next(iter(set(legs(by_import(repo, f"atm/{n}"))) - {BANK})) for n in (1, 2, 3)]
    assert where == ["Assets:Cash", FOOD, "Expenses:Cash:Untracked"]
    assert [by_import(repo, f"atm/{n}").meta[core.CASH_SETTLED] for n in (1, 2, 3)] == ["wallet", "spent", "untracked"]
    assert git(repo, "rev-list", "--count", "HEAD").strip() == "3"
    assert not apply(repo, edits=rows, dry_run=False)["written"]


@pytest.mark.parametrize("name, row, why", [
    ("atm/1", {"settle": "spent"}, "must be an Expenses account"),
    ("atm/1", {"settle": "wallet", "category": FOOD}, "is not a cash account"),
    ("atm/1", {"settle": "untracked", "category": "Expenses:Uncategorized"}, "must be an Expenses account"),
    ("atm/1", {"settle": "spent", "splits": [{"category": FOOD, "amount": "40"}]}, "splits or settle, not both"),
    ("refund", {"settle": "wallet"}, "is not a withdrawal"),
])
def test_a_plan_refuses_a_bad_settlement(repo, name, row, why):
    [atm] = withdrawals(repo, 1)
    out = apply(repo, edits=[{**(atm if name == "atm/1" else SEEN[name]), **row}], dry_run=False)
    assert not out["ok"] and why in out["refused"][0]["text"]
    assert git(repo, "status", "--porcelain") == ""


def test_the_sentences_have_the_names_that_the_pages_give(repo):
    token = edit_ops.GIVEN_NAMES.set({FOOD: "Food at home"})
    try:
        out = apply(repo, categories=[{"account": "Expenses:Pets"}], edits=[{**SEEN["shop"], "category": FOOD}])
    finally:
        edit_ops.GIVEN_NAMES.reset(token)
    assert out["sentences"][1].endswith("goes to Food at home.")
    assert apply(repo, edits=[{**SEEN["shop"], "category": FOOD}])["sentences"][0].endswith("goes to Groceries.")
