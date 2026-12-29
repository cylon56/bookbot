"""An imported line is named by its import_id, which no edit changes; a rename keeps what the bank wrote; and
review.list gives a long list in pages. Every name and amount is invented."""

import datetime as dt
from pathlib import Path

import pytest
import yaml
from beancount import loader
from beancount.core import data

from bookbot import catalog, ops
from bookbot.connectors.run import load_step, run_step
from bookbot.edit import core
from bookbot.ops import OpError

BANK, CARD, FOOD = "Assets:Bank:Checking", "Liabilities:Card", "Expenses:Groceries"
OPENS = [BANK, CARD, FOOD, "Expenses:Hobbies", "Expenses:Uncategorized", "Income:Uncategorized", "Assets:Cash"]
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
LINES = f'''
2026-10-01 * "By hand" "No import"
  {BANK}  -4.00 USD
  {FOOD}  4.00 USD

2026-10-12 ! "SQ *CORNER 0042" "Card purchase"
  import-id: "csv:bank/a1"
  {BANK}  -38.99 USD
  Expenses:Uncategorized  38.99 USD

2026-10-13 ! "TWICE" "A copy"
  import-id: "csv:bank/twice"
  {BANK}  -1.00 USD
  Expenses:Uncategorized  1.00 USD

2026-10-13 ! "TWICE" "A copy"
  import-id: "csv:bank/twice"
  {BANK}  -2.00 USD
  Expenses:Uncategorized  2.00 USD

2026-10-14 ! "POS 77 BAKERY"
  import-id: "csv:bank/no-payee"
  {BANK}  -3.00 USD
  Expenses:Uncategorized  3.00 USD
'''


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "books/imports").mkdir(parents=True)
    (root / "books/rules").mkdir()

    def write(name: str, text: str) -> None:
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    write("books.yaml", "books:\n  home: {entity: Home, main: books/main.beancount, ledger_dir: books, "
                        "rules: [books/rules/categorize.yaml]}\n")
    write("books/main.beancount", 'option "operating_currency" "USD"\n' + "".join(
        f"2020-01-01 open {a} USD\n" for a in OPENS) + 'include "20*.beancount"\ninclude "imports/*.beancount"\n')
    write("books/2026.beancount", LINES)
    write("books/imports/empty.beancount", "; none\n")
    write("books/rules/categorize.yaml", "rules: []\n")
    monkeypatch.chdir(root)
    monkeypatch.setattr(core, "today", lambda: dt.date(2026, 12, 7))
    catalog.load_operations(root)
    return root


def run(name: str, root: Path, **inp) -> dict:
    return ops.run(name, {"root": str(root), **inp})


def edit(root: Path, **inp) -> dict:
    return run("tx.edit", root, dry_run=False, **inp)


def row(root: Path, import_id: str = "csv:bank/a1") -> dict:
    return next(r for r in run("tx.find", root, limit=200)["items"] if r["import_id"] == import_id)


def meta(root: Path, import_id: str = "csv:bank/a1") -> dict:
    entries, errors, _ = loader.load_file(str(root / "books/main.beancount"))
    assert errors == [], errors
    return next(e.meta for e in entries if isinstance(e, data.Transaction) and e.meta.get("import-id") == import_id)


def test_each_row_has_its_import_id_and_what_the_bank_wrote(repo):
    shown = {r["payee"]: r for r in run("review.list", repo)["items"]}
    assert shown["SQ *CORNER 0042"]["import_id"] == "csv:bank/a1" and shown["SQ *CORNER 0042"]["bank_payee"] == ""
    assert len(shown["SQ *CORNER 0042"]["tx_id"]) == 16
    hand = run("tx.find", repo, query="By hand")["items"][0]
    assert (hand["import_id"], hand["bank_payee"], hand["amount"], hand["currency"]) == ("", "", "-4.00", "USD")
    edit(repo, import_id="csv:bank/a1", payee="Corner Market")
    (item,) = [r for r in run("review.list", repo)["items"] if r["import_id"] == "csv:bank/a1"]
    assert (item["payee"], item["bank_payee"]) == ("Corner Market", "SQ *CORNER 0042")
    assert run("tx.find", repo, query="sq *corner")["items"][0]["bank_payee"] == "SQ *CORNER 0042"


def test_an_import_id_works_after_an_edit_above_and_of_the_entry(repo):
    old = row(repo)["tx_id"]
    path = repo / "books/2026.beancount"
    path.write_text("; a new line\n" + path.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    was = {"date": "2026-10-12", "amount": "-38.99"}
    assert edit(repo, import_id="csv:bank/a1", was=was, payee="Corner Market")["written"]
    with pytest.raises(OpError, match="changed since it was listed"):
        edit(repo, tx_id=old, narration="x")
    out = run("review.decide", repo, dry_run=False,
              decisions=[{"import_id": "csv:bank/a1", "was": was, "account": FOOD}])
    assert out["decided"] == 1 and row(repo)["waiting"] is False
    assert edit(repo, import_id=" csv:bank/a1 ", was=was, narration="Bread")["import_id"] == "csv:bank/a1"


@pytest.mark.parametrize("address, why", [
    ({}, "give the tx_id or the import_id"),
    ({"import_id": "csv:bank/a1", "tx_id": "0" * 16}, "not both"),
    ({"import_id": "csv:bank/nope"}, "no .* with the import_id"),
    ({"import_id": "csv:bank/twice"}, "2 entries .* have the import_id"),
    ({"import_id": "csv:bank/a1", "was": {"date": "2026-10-13", "amount": "-38.99"}}, "not as you saw it"),
    ({"import_id": "csv:bank/a1", "was": {"date": "2026-10-12", "amount": "38.99"}}, "not as you saw it"),
    ({"import_id": "csv:bank/a1", "was": {"date": "12.10.2026", "amount": "-38.99"}}, "YYYY-MM-DD"),
    ({"import_id": "csv:bank/a1", "was": {"date": "2026-10-12"}}, "amount: Field required"),
])
def test_a_name_that_is_not_one_entry_is_refused_and_nothing_is_written(repo, address, why):
    path = repo / "books/2026.beancount"
    before = path.read_bytes()
    with pytest.raises(OpError, match=why):
        edit(repo, payee="X", **address)
    with pytest.raises(OpError, match=why):
        run("review.decide", repo, dry_run=False, decisions=[{"account": FOOD, **address}])
    assert path.read_bytes() == before


def test_one_line_by_its_two_names_in_one_batch_is_refused(repo):
    with pytest.raises(OpError, match="two times"):
        run("review.decide", repo, decisions=[{"import_id": "csv:bank/a1", "account": FOOD},
                                              {"tx_id": row(repo)["tx_id"], "account": FOOD}])


# What the bank wrote


def test_a_second_rename_keeps_the_text_of_the_bank(repo):
    edit(repo, import_id="csv:bank/a1", payee="Corner Market")
    edit(repo, import_id="csv:bank/a1", payee='The "corner" \\ shop')
    assert meta(repo)["bank-payee"] == "SQ *CORNER 0042" and meta(repo)["import-id"] == "csv:bank/a1"
    edit(repo, import_id="csv:bank/a1", payee="")
    assert meta(repo)["bank-payee"] == "SQ *CORNER 0042"


def test_a_line_with_no_payee_keeps_its_description(repo):
    edit(repo, import_id="csv:bank/no-payee", payee="Bakery", narration="Bread")
    assert meta(repo, "csv:bank/no-payee")["bank-payee"] == "POS 77 BAKERY"
    run("review.decide", repo, dry_run=False,
        decisions=[{"import_id": "csv:bank/a1", "account": FOOD, "narration": "Bread"}])
    assert "bank-payee" not in meta(repo)  # The payee of the bank is still there.


def test_a_line_made_by_hand_has_no_text_of_a_bank(repo):
    edit(repo, tx_id=run("tx.find", repo, query="By hand")["items"][0]["tx_id"], payee="Someone")
    assert "bank-payee" not in (repo / "books/2026.beancount").read_text(encoding="utf-8")


def bank_file(root: Path, *rows: str) -> None:
    (root / "inbox").mkdir(exist_ok=True)
    (root / "inbox/bank.csv").write_text("Date,Description,Amount\n" + "".join(f"{r}\n" for r in rows),
                                         encoding="utf-8", newline="\n")


def do_import(root: Path) -> dict:
    pipeline, step = load_step(root, "bank")
    return run_step(root, pipeline, step, 14, now=NOW).report


@pytest.fixture
def step(repo):
    options = {"files": ["inbox/*.csv"], "out": "books/imports/{year}.beancount",
               "rules": "books/rules/categorize.yaml",
               "columns": {"date": "Date", "amount": "Amount", "description": "Description"},
               "date_format": "%Y-%m-%d", "accounts": {"default": {"account": CARD}}}
    (repo / "sources.yaml").write_text(yaml.safe_dump({
        "steps": [{"id": "bank", "connector": "csv", "options": options, "feeds": ["bank"], "schedule": "manual",
                   "writes": ["books/imports/*.beancount"]}],
        "sources": [{"id": "bank", "book": "home"}]}), encoding="utf-8", newline="\n")
    return repo


@pytest.mark.parametrize("by", ["import_id", "tx_id", "my name", "bank text"])
def test_import_rename_rule_and_the_next_import_is_sorted(step, by):
    first, second = "2026-12-01,SQ *GREENS 77,-12.00", "2026-12-05,SQ *GREENS 77,-9.00"
    bank_file(step, first)
    assert do_import(step)["waiting_total"] == 1
    line = next(r for r in run("review.list", step)["items"] if "GREENS" in r["payee"] + r["narration"])
    edit(step, import_id=line["import_id"], payee="Green grocer", narration="Vegetables")
    named = {"import_id": {"import_id": line["import_id"]}, "tx_id": {"tx_id": row(step, line["import_id"])["tx_id"]},
             "my name": {"payee": "green  grocer"}, "bank text": {"payee": "SQ *GREENS 77"}}[by]
    out = run("rules.add", step, account=FOOD, dry_run=False, **named)
    assert out["ok"] and out["matched_count"] == 1 and 'payee exactly "SQ *GREENS 77"' in out["previews"][0]
    bank_file(step, first, second)
    report = do_import(step)
    assert (report["new"], report["dupes"], report["waiting_total"]) == (1, 1, 0)  # The first line is still known.
    entries, errors, _ = loader.load_file(str(step / "books/main.beancount"))
    assert errors == []
    new = next(e for e in entries if isinstance(e, data.Transaction) and e.date == dt.date(2026, 12, 5))
    assert new.flag == "*" and {p.account for p in new.postings} == {CARD, FOOD}


def test_one_name_for_two_texts_of_the_bank_needs_one_rule_for_each(repo):
    edit(repo, import_id="csv:bank/a1", payee="My shop")
    edit(repo, import_id="csv:bank/no-payee", payee="My shop")
    with pytest.raises(OpError, match='2 different texts .*"POS 77 BAKERY", "SQ \\*CORNER 0042"'):
        run("rules.add", repo, payee="My shop", account=FOOD)


# Pages


def test_the_pages_of_seven_hundred_lines_have_no_gap_and_no_line_twice(repo):
    for part in range(2):  # Two files with the same dates and the same line numbers.
        (repo / f"books/imports/{part}.beancount").write_text("".join(
            f'2026-11-{1 + i % 28:02d} ! "Shop {i}" ""\n  import-id: "p{part}-{i}"\n  {BANK}  -1.00 USD\n'
            "  Expenses:Uncategorized  1.00 USD\n\n" for i in range(348)), encoding="utf-8", newline="\n")
    seen, offset, pages = [], 0, 0
    while offset is not None:
        out = run("review.list", repo, limit=99, offset=offset)
        assert out["total"] == out["count"] == 700
        seen += [r["tx_id"] for r in out["items"]]
        offset, pages = out["next_offset"], pages + 1
    assert pages == 8 and len(seen) == len(set(seen)) == 700
    assert "100 to 198 are listed" in run("review.list", repo, limit=99, offset=99)["summary"]
    past = run("review.list", repo, offset=700)
    assert past["items"] == [] and past["next_offset"] is None and past["total"] == 700
    with pytest.raises(OpError, match="offset"):
        run("review.list", repo, offset=-1)


# Rules for some accounts


def rule(root: Path, account: str, *accounts: str, **more) -> dict:
    return run("rules.add", root, **{"payee": "Corner Market", "account": account, "accounts": list(accounts),
                                     "dry_run": False, **more})


def test_a_payee_can_have_one_rule_for_each_set_of_accounts(repo):
    out = rule(repo, FOOD, BANK)
    assert out["ok"] and f"on {BANK} only" in out["previews"][1]
    assert rule(repo, "Expenses:Hobbies", CARD, "Assets:Cash")["rule_id"] == "payee-corner-market-2"
    doc = yaml.safe_load((repo / "books/rules/categorize.yaml").read_text(encoding="utf-8"))
    assert [(r["to"], r["accounts"]) for r in doc["rules"]] == [("Expenses:Hobbies", ["Assets:Cash", CARD]),
                                                                (FOOD, [BANK])]
    for accounts in ((), (BANK,), (CARD, BANK)):
        with pytest.raises(OpError, match=r"the rule 'payee-corner-market(-2)?' .* is for the payee 'Corner Market' "
                                          r"already: on .*, to Expenses:\w+"):
            rule(repo, FOOD, *accounts)


def test_a_rule_for_every_account_overlaps_with_each_other_one(repo):
    rule(repo, FOOD)
    with pytest.raises(OpError, match="already: on any account, to Expenses:Groceries"):
        rule(repo, "Expenses:Hobbies", BANK)


@pytest.mark.parametrize("account, why", [("Assets:Nope", "not an account"), (FOOD, "the bank or card accounts")])
def test_the_accounts_of_a_rule_are_open_funding_accounts(repo, account, why):
    with pytest.raises(OpError, match=why):
        rule(repo, FOOD, account)


def test_a_rule_for_one_card_sorts_the_lines_of_that_card_only(step):
    run("rules.add", step, payee="SQ *GREENS 77", account=FOOD, accounts=[BANK], dry_run=False)
    bank_file(step, "2026-12-01,SQ *GREENS 77,-12.00")  # The step imports the card.
    assert do_import(step)["waiting_total"] == 1
    out = run("rules.add", step, payee="SQ *GREENS 77", account=FOOD, accounts=[CARD], dry_run=False)
    assert out["matched_count"] == out["waiting_count"] == 1
    bank_file(step, "2026-12-05,SQ *GREENS 77,-9.00")
    assert do_import(step)["waiting_total"] == 0


def test_git_is_not_needed_to_list_and_edit(repo):
    """The fixture is no git repo: only a commit and an undo need one."""
    assert not (repo / ".git").exists() and edit(repo, import_id="csv:bank/a1", payee="X")["written"]
    with pytest.raises(OpError, match="not a git repo"):
        edit(repo, import_id="csv:bank/a1", payee="Y", commit=True)


def test_a_cash_payment_at_the_shop_does_not_hide_what_the_bank_writes(step):
    """An entry that a person made has the friendly name too. Only an imported line says what the bank writes."""
    ops.call("cash.add", {"root": str(step), "amount": "10.00", "payee": "Green grocer", "category": FOOD,
                          "date": "2026-11-20", "dry_run": False}, confirm="CASH")
    first, second = "2026-12-01,SQ *GREENS 77,-12.00", "2026-12-05,SQ *GREENS 77,-9.00"
    bank_file(step, first)
    do_import(step)
    line = next(r for r in run("review.list", step)["items"] if "GREENS" in r["payee"] + r["narration"])
    edit(step, import_id=line["import_id"], payee="Green grocer", account=FOOD)
    run("rules.add", step, payee="Green grocer", account=FOOD, dry_run=False)
    assert 'payee_exact: "SQ *GREENS 77"' in (step / "books/rules/categorize.yaml").read_text(encoding="utf-8")
    bank_file(step, first, second)
    assert do_import(step)["waiting_total"] == 0


def test_a_name_that_the_bank_writes_on_other_lines_too_needs_the_line(repo):
    edit(repo, import_id="csv:bank/a1", payee="pos 77 bakery")
    with pytest.raises(OpError, match="2 different texts .* give the import_id"):
        run("rules.add", repo, payee="POS 77 BAKERY", account=FOOD)
    for import_id, text in (("csv:bank/a1", "SQ *CORNER 0042"), ("csv:bank/no-payee", "POS 77 BAKERY")):
        assert f'payee exactly "{text}"' in run("rules.add", repo, import_id=import_id, account=FOOD)["previews"][0]
