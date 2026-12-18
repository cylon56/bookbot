"""The QIF connector: the parser, dates, splits, transfers, ids and the shared posting. No network. Every file is
written by the test, and all names, accounts and amounts are invented."""

import datetime as dt
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from beancount import loader

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.connectors import ConnectorError, Snapshot, check_options, load_connector, names
from bookbot.connectors.qif import Qif, category_of, parse, qif_amount, qif_date
from bookbot.connectors.run import load_step, run_step
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
OUT = "home/sync/qif/2026.beancount"
# The fixture book opens Assets:Bank:Checking, Expenses:Groceries, Expenses:Rent and Expenses:Utilities.
OPENS = ["Assets:Bank:Savings USD", "Liabilities:Card:Example USD", "Expenses:Uncategorized USD",
         "Income:Uncategorized USD", "Equity:Transfers USD"]

BANK = """!Type:Bank
D12/1'26
T-42.10
PCORNER MARKET #12
LFood:Groceries
C*
^
D12/ 2'26
T-1,000.00
PEXAMPLE PROPERTIES
MDecember rent and power
N1042
SHousing:Rent
$-900.00
ERent
SUtilities
$-100.00
EPower
^
D12/3/2026
T2.75
PTRANSIT REFUND
^
D12/3/2026
T2.75
PTRANSIT REFUND
^
D12/4/2026
U-250.00
T-250.00
PTransfer to savings
L[Savings]
^
"""

MULTI = """!Option:AutoSwitch
!Account
NChecking
TBank
^
NRewards Card
TCCard
^
!Clear:AutoSwitch
!Account
NChecking
TBank
^
!Type:Bank
D12/04/2026
T-250.00
PTransfer to savings
L[Savings]
^
!Account
NSavings
TBank
^
!Type:Bank
D12/04/2026
T250.00
PTransfer from checking
L[Checking]
^
!Account
NRewards Card
TCCard
^
!Type:CCard
D2026-12-05
T-5.00
PBEAN CART
LDining/Weekend
^
!Type:Cat
NFood:Groceries
E
^
"""


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def write_sources(root: Path, **options) -> None:
    base = {"files": ["data/inbox/qif/*.qif"], "out": "home/sync/qif/{year}.beancount",
            "rules": "home/rules/qif.yaml", "accounts": {"default": {"account": "Assets:Bank:Checking"}},
            "categories": {"Food:Groceries": "Expenses:Groceries", "Housing:Rent": "Expenses:Rent",
                           "Utilities": "Expenses:Utilities", "[Savings]": "Assets:Bank:Savings"}}
    step = {"id": "qif", "name": "Quicken export", "connector": "qif", "feeds": ["qif-home"],
            "writes": ["home/sync/qif/*.beancount"], "options": {**base, **options}}
    write(root / "sources.yaml", yaml.safe_dump({
        "pipeline": {"log": "log.beancount", "retry_wait": 0}, "steps": [step],
        "sources": [{"id": "qif-home", "name": "QIF", "book": "home", "files": ["home/sync/qif/*.beancount"]}]}))


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURES / "bookbot_repo", tmp_path / "repo")
    main = root / "home" / "main.beancount"
    write(main, read(main) + 'include "ledger/qif-accounts.beancount"\ninclude "sync/qif/*.beancount"\n')
    write(root / "home" / "ledger" / "qif-accounts.beancount", "".join(f"2026-01-01 open {a}\n" for a in OPENS))
    (root / "home" / "rules").mkdir()
    write(root / "home" / "rules" / "qif.yaml", 'rules:\n  - {id: transit, payee: "transit", to: '
                                              'Expenses:Uncategorized}\n')
    write(root / ".gitignore", ".ingest/\n*.picklecache\n")
    write_sources(root)
    return root


def drop(root: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = root / "data" / "inbox" / "qif" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    return path


def run(root: Path, **kw):
    pipeline, step = load_step(root, "qif")
    return run_step(root, pipeline, step, 14, now=NOW, **kw)


def batch_of(*texts: str, **opts):
    base = {"files": ["x"], "out": "x/{year}.beancount", "accounts": {"default": {"account": "Assets:Bank:Checking"}}}
    o = check_options("qif", {**base, **opts})
    snap = Snapshot("qif", "qif", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": f"f{n}.qif"}, "status": 200, "body": t}
                     for n, t in enumerate(texts)])
    return Qif().normalize(snap, o)


def posting(account: str, amount: str) -> str:
    return f"  {account:<40} {amount:>12} USD"


# The parser and the values.


@pytest.mark.parametrize("text,day", [("12/1'26", "2026-12-01"), ("12/ 1'26", "2026-12-01"),
                                      ("12/01/2026", "2026-12-01"), ("1/5/26", "2026-01-05"),
                                      ("1/5/99", "1999-01-05"), ("2026-12-01", "2026-12-01"),
                                      ("12-01-2026", "2026-12-01"), ("1/ 5' 6", "2006-01-05"),
                                      ("1/5'2006", "2006-01-05")])
def test_the_usual_quicken_dates(text, day):
    assert qif_date(text) == dt.date.fromisoformat(day)


def test_a_date_format_reads_another_order_and_a_bad_date_is_refused():
    assert qif_date("01/12/2026", "%d/%m/%Y") == dt.date(2026, 12, 1)
    for bad in ("12/45/2026", "yesterday", "", "12.01.2026", "１２/01/2026"):
        with pytest.raises(ValueError):
            qif_date(bad)


@pytest.mark.parametrize("text,value", [("-1,234.56", "-1234.56"), ("$12.00", "12.00"), ("1000", "1000")])
def test_amounts(text, value):
    assert qif_amount(text) == Decimal(value)


@pytest.mark.parametrize("text", ["", "NaN", "Infinity", "1" * 20])
def test_an_amount_that_is_not_a_finite_number_is_refused(text):
    with pytest.raises(ValueError):
        qif_amount(text)


def test_categories_drop_the_class_and_keep_a_transfer_as_written():
    assert category_of("Food:Groceries/Trip") == "Food:Groceries"
    assert category_of("[Savings]") == "[Savings]" and category_of("[Savings]/Trip") == "[Savings]"


def test_the_parser_reads_account_blocks_and_leaves_other_lists_out():
    parsed = parse(MULTI)
    assert [(s.account, s.kind, len(s.records)) for s in parsed.sections] == [
        ("Checking", "bank", 1), ("Savings", "bank", 1), ("Rewards Card", "card", 1)]
    assert parsed.skipped == ["cat"]
    rec = parse(BANK).sections[0].records[1]
    assert rec.fields["N"] == "1042" and [(s.category, s.amount, s.memo) for s in rec.splits] == [
        ("Housing:Rent", "-900.00", "Rent"), ("Utilities", "-100.00", "Power")]


# Lines.


def test_a_bank_file_gives_lines_splits_ids_and_category_hints():
    batch = batch_of(BANK, categories={"Food:Groceries": "Expenses:Groceries", "Housing:Rent": "Expenses:Rent"})
    assert not batch.alerts
    rows = [(str(t.date), format(t.amount, "f"), t.narration, t.payee, t.extra.get("to")) for t in batch.txns]
    assert rows == [
        ("2026-12-01", "-42.10", "", "CORNER MARKET #12", "Expenses:Groceries"),
        ("2026-12-02", "-900.00", "Rent", "EXAMPLE PROPERTIES", "Expenses:Rent"),
        ("2026-12-02", "-100.00", "Power", "EXAMPLE PROPERTIES", None),
        ("2026-12-03", "2.75", "", "TRANSIT REFUND", None),
        ("2026-12-03", "2.75", "", "TRANSIT REFUND", None),
        ("2026-12-04", "-250.00", "", "Transfer to savings", None)]
    ids = [t.import_id for t in batch.txns]
    assert ids[1].endswith("/s1") and ids[2].endswith("/s2") and ids[1][:-3] == ids[2][:-3]
    assert ids[4] == ids[3] + "-2"  # Two equal lines of one file stay two.
    assert all(i.startswith("qif:default/sha256:") for i in ids) and len(set(ids)) == 6
    split = batch.txns[1].extra
    assert split["check"] == "1042" and split["split"] == "1/2" and split["category"] == "Housing:Rent"
    assert batch.txns[0].extra["cleared"] == "cleared"
    assert batch.txns[5].extra["category"] == "[Savings]"


def test_ids_are_stable_and_two_overlapping_exports_give_each_line_once():
    one = batch_of(BANK)
    both = batch_of(BANK, BANK)
    assert [t.import_id for t in both.txns] == [t.import_id for t in one.txns]
    later = batch_of(BANK.replace("!Type:Bank\n", "!Type:Bank\nD11/30/2026\nT-1.00\nPEARLIER\n^\n"))
    assert {t.import_id for t in one.txns} < {t.import_id for t in later.txns}


def test_splits_that_do_not_add_up_are_one_line_and_an_alert():
    text = BANK.replace("$-100.00", "$-90.00")
    batch = batch_of(text)
    (rent,) = [t for t in batch.txns if t.date == dt.date(2026, 12, 2)]
    assert rent.amount == Decimal("-1000.00") and not rent.import_id.endswith(("/s1", "/s2")) and "to" not in rent.extra
    assert any(a.startswith("QIF SPLIT: f0.qif: the splits of line 8 add up to -990.00, not -1000.00.")
               for a in batch.alerts)


def test_one_split_is_the_line_with_the_category_of_the_split():
    text = "!Type:Bank\nD12/02/2026\nT-5.00\nPBEAN CART\nSDining\n$-5.00\n^\n"
    (t,) = batch_of(text, categories={"Dining": "Expenses:Groceries"}).txns
    assert not t.import_id.endswith("/s1") and t.extra["to"] == "Expenses:Groceries"


def test_a_multi_account_file_maps_each_account_and_transfers_cancel_in_the_transfer_account():
    batch = batch_of(MULTI, accounts={"Checking": {"account": "Assets:Bank:Checking"},
                                      "Savings": {"account": "Assets:Bank:Savings"}},
                     transfer_account="Equity:Transfers")
    assert {t.account_ref for t in batch.txns} == {"Checking", "Savings"}
    assert [t.extra.get("to") for t in batch.txns] == ["Equity:Transfers", "Equity:Transfers"]
    assert sum(t.amount for t in batch.txns) == 0
    assert batch.alerts == ["NOT MAPPED: QIF account 'Rewards Card'. Map it in the step options (accounts), or list "
                            "it in ignore_accounts."]
    assert len(batch.seen) == 3  # The unmapped line still counts as seen.


def test_invert_sign_since_until_and_bad_lines():
    text = BANK + "D12/45/2026\nT-1.00\nPBAD DATE\n^\nD12/05/2026\nTabc\nPBAD AMOUNT\n^\n"
    batch = batch_of(text, invert_sign=True, since="2026-12-02", until="2026-12-03")
    assert [format(t.amount, "f") for t in batch.txns] == ["900.00", "100.00", "-2.75", "-2.75"]
    assert batch.counts["outside"] == 2
    assert any(a.startswith("BAD ROWS: f0.qif: 2 line(s) with no valid date or amount") for a in batch.alerts)


def test_an_investment_list_and_a_file_with_no_list_are_alerts():
    batch = batch_of("!Type:Invst\nD12/01/2026\nNBuy\nYEXAMPLE FUND\nI10.00\nQ1\nT10.00\n^\n", "not a qif file\n")
    assert not batch.txns
    assert any("f0.qif has an investment list" in a for a in batch.alerts)
    assert any(a.startswith("QIF: f1.qif has no list of lines") for a in batch.alerts)


def test_the_options_are_checked():
    good = {"files": ["x"], "out": "x/{year}.beancount"}
    assert check_options("qif", good).currency == "USD"
    for bad in ({**good, "currency": "usd"}, {**good, "categories": {"Food": "food"}},
                {**good, "transfer_account": "transfers"}, {**good, "date_format": "dd/mm/yyyy"},
                {**good, "colums": {}}):
        with pytest.raises(ConnectorError):
            check_options("qif", bad)


# The step.


def test_a_qif_step_posts_text_that_loads_and_checks_and_a_second_run_adds_nothing(repo):
    drop(repo, "bank.qif", BANK, encoding="cp1252")
    r = run(repo)
    assert r.report["new"] == 6, r.report
    text = read(repo / OUT)
    assert '2026-12-02 * "EXAMPLE PROPERTIES" "Rent"' in text and 'rule: "category:Housing:Rent"' in text
    assert posting("Assets:Bank:Checking", "-900.00") + "\n" + posting("Expenses:Rent", "900.00") in text
    assert posting("Assets:Bank:Savings", "250.00") in text and 'rule: "category:[Savings]"' in text
    assert text.count('rule: "transit"') == 2
    loaded, errors, _ = loader.load_file(str(repo / "home" / "main.beancount"))
    assert not errors
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]
    again = run(repo)
    assert again.report.get("new", 0) == 0 and again.report["dupes"] == 6 and read(repo / OUT) == text


def test_a_file_in_another_case_and_an_empty_inbox(repo):
    r = run(repo, dry_run=True)
    assert r.report.get("new", 0) == 0 and r.snapshot == "" and not r.report["alerts"]
    drop(repo, "EXPORT.QIF", BANK)
    r = run(repo, dry_run=True)
    alerts = [a for a in r.report["alerts"] if a.startswith("NOT READ")]
    if sys.platform == "win32":  # There *.qif reads EXPORT.QIF.
        assert r.report["new"] == 6 and alerts == []
        return
    (alert,) = alerts
    assert 'EXPORT.QIF (the case of its name differs from *.qif: add "data/inbox/qif/*.QIF" to files)' in alert


def test_a_dry_run_of_the_pipeline_previews_a_qif_step(repo):
    drop(repo, "bank.qif", BANK)
    out = ops.run("pipeline.execute", {"root": str(repo), "only": ["qif"]})
    (p,) = out["previews"]
    assert out["ok"] and p["connector"] == "qif" and p["new"] == 6 and p["would_fail"] is False
    assert not (repo / OUT).exists()


def test_qif_is_a_plugin_of_bookbot_on_by_default_and_runs_as_a_command(repo):
    assert "qif" in names(repo) and load_connector("qif", repo) is Qif
    drop(repo, "bank.qif", BANK)
    out = subprocess.run([sys.executable, "-m", "bookbot.connectors.run", "--root", str(repo), "--step", "qif",
                          "--dry-run"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                         check=False)
    assert out.returncode == 0, out.stdout + out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1])["new"] == 6


# Review 6: dates of the day first, amounts, transfers and the parser.


def test_a_file_that_writes_the_day_first_is_not_read_at_all():
    """A date like 25/12/2026 shows the order. With no date_format, the whole file is refused: its 05/12 dates
    must not be read as May 12."""
    text = "!Type:Bank\nD05/12/2026\nT-1.00\nPEARLY\n^\nD25/12/2026\nT-2.00\nPLATER\n^\n"
    batch = batch_of(text)
    assert not batch.txns and not batch.seen
    assert batch.alerts == ["QIF DATE: f0.qif writes the day first (line 6: '25/12/2026'). It was not read. Give "
                            'date_format: "%d/%m/%Y" (or "%d/%m\'%y") in the step options.']
    ok = batch_of(text, date_format="%d/%m/%Y")
    assert [str(t.date) for t in ok.txns] == ["2026-12-05", "2026-12-25"] and not ok.alerts


def test_decimal_comma_and_amounts_that_are_refused():
    text = "!Type:Bank\nD12/01/2026\nT-1.234,56\nPA\n^\nD12/02/2026\nT-12,50\nPB\n^\n"
    (t1, t2) = batch_of(text, decimal_comma=True).txns
    assert (t1.amount, t2.amount) == (Decimal("-1234.56"), Decimal("-12.50"))
    plain = batch_of(text)  # Read with a point: both are refused, never read as -1.23456 or -1250.
    assert not plain.txns and plain.alerts[0].startswith("BAD ROWS: f0.qif: 2 line(s)")
    for bad in ("1e5", "12.00 CR", "-12,50", "1.234,56"):
        with pytest.raises(ValueError):
            qif_amount(bad)


TRANSFER = """!Account
NChecking
TBank
^
!Type:Bank
D12/04/2026
T-250.00
PTransfer to savings
L[Savings]
^
D12/01/2026
T1000.00
POpening Balance
L[Checking]
^
!Account
NSavings
TBank
^
!Type:Bank
D12/04/2026
T250.00
PTransfer from checking
L[Checking]
^
"""
BOTH = {"Checking": {"account": "Assets:Bank:Checking"}, "Savings": {"account": "Assets:Bank:Savings"}}


def test_a_transfer_sent_straight_to_an_account_of_the_step_is_refused():
    with pytest.raises(ConnectorError, match=r"the transfer \[Savings\] goes to Assets:Bank:Savings, an account of "
                                             "this step"):
        check_options("qif", {"files": ["x"], "out": "x/{year}.beancount", "accounts": BOTH,
                              "categories": {"[Savings]": "Assets:Bank:Savings"}})
    # A mappings file merges after the check: the line then waits, with an alert, and never posts to Savings.
    opts = check_options("qif", {"files": ["x"], "out": "x/{year}.beancount", "accounts": BOTH})
    opts = opts.model_copy(update={"categories": {"[Savings]": "Assets:Bank:Savings"}})
    snap = Snapshot("qif", "qif", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": "f0.qif"}, "status": 200, "body": TRANSFER}])
    batch = Qif().normalize(snap, opts)
    assert all("to" not in t.extra for t in batch.txns)
    assert sum(a.startswith("QIF TRANSFER: categories: the transfer [Savings]") for a in batch.alerts) == 1


def test_the_opening_balance_is_never_sent_to_the_transfer_account():
    batch = batch_of(TRANSFER, accounts=BOTH, transfer_account="Equity:Transfers")
    (opening,) = [t for t in batch.txns if t.payee == "Opening Balance"]
    assert "to" not in opening.extra and opening.extra["category"] == "[Checking]"
    assert [a for a in batch.alerts if a.startswith("QIF OPENING: Checking: a line transfers to its own account")]
    mapped = batch_of(TRANSFER, accounts=BOTH, transfer_account="Equity:Transfers",
                      categories={"[Checking]": "Equity:Opening-Balances"})
    (opening,) = [t for t in mapped.txns if t.payee == "Opening Balance"]
    assert opening.extra["to"] == "Equity:Opening-Balances" and not mapped.alerts
    # In Savings, [Checking] is a transfer to an account of the step, not an opening balance: the map entry for the
    # opening balance does not take it, the clearing account does.
    (other,) = [t for t in mapped.txns if t.account_ref == "Savings"]
    assert other.extra["to"] == "Equity:Transfers"


def test_a_transfer_between_two_accounts_moves_250_not_500(repo):
    """End to end: each side posts once, to the clearing account, where the two cancel."""
    write_sources(repo, accounts=BOTH, categories={"[Checking]": "Equity:Opening-Balances"},
                  transfer_account="Equity:Transfers")
    drop(repo, "all.qif", TRANSFER)
    r = run(repo)
    assert r.report["new"] == 3
    entries, errors, _ = loader.load_file(str(repo / "home" / "main.beancount"))
    assert not errors
    net: dict[str, Decimal] = {}
    for e in entries:
        if str(getattr(e, "meta", {}).get("import-id", "")).startswith("qif:"):
            for p in e.postings:
                net[p.account] = net.get(p.account, Decimal(0)) + p.units.number
    assert net["Assets:Bank:Savings"] == Decimal("250.00")
    assert net["Assets:Bank:Checking"] == Decimal("750.00")  # The opening balance 1000, less the transfer 250.
    assert net["Equity:Transfers"] == 0 and net["Equity:Opening-Balances"] == Decimal("-1000.00")
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_the_account_list_of_autoswitch_names_no_account_and_open_records_are_kept():
    listed = "!Option:AutoSwitch\n!Account\nNChecking\n^\nNRewards Card\n^\n!Clear:AutoSwitch\n" \
             "!Type:Bank\nD12/01/2026\nT-1.00\nPA\n"  # No "^": the record still counts.
    (section,) = parse(listed).sections
    assert section.account == "" and len(section.records) == 1
    # An !Account block with no "^" before !Type, and a record with no "^" before the next !Account.
    text = "!Account\nNChecking\n!Type:Bank\nD12/01/2026\nT-1.00\nPA\n!Account\nNSavings\n^\n" \
           "!Type:Bank\nD12/02/2026\nT2.00\nPB\n^\n"
    assert [(s.account, len(s.records)) for s in parse(text).sections] == [("Checking", 1), ("Savings", 1)]


# Iteration 10: the QIF payee (P) is the payee of the entry, so a rule for the payee and review.list see it.


def test_the_qif_payee_is_the_payee_a_rule_matches_and_review_list_shows(repo):
    rules = repo / "home" / "rules" / "qif.yaml"
    rules.write_text('rules:\n  - {id: corner, payee_exact: "CORNER MARKET #12", to: Expenses:Groceries}\n'
                     '  - {id: transit, payee: "transit", to: Expenses:Uncategorized}\n', encoding="utf-8")
    drop(repo, "bank.qif", BANK)
    assert run(repo).report["new"] == 6
    text = (repo / OUT).read_text(encoding="utf-8")
    assert '2026-12-01 * "CORNER MARKET #12" ""' in text and 'rule: "corner"' in text
    listed = ops.run("review.list", {"root": str(repo), "book": "home"})
    transit = [i for i in listed["items"] if i["payee"] == "TRANSIT REFUND"]
    assert len(transit) == 2 and all(i["narration"] == "" for i in transit)
    (repo / "home" / "ledger" / "rules").mkdir(parents=True, exist_ok=True)
    (repo / "home" / "ledger" / "rules" / "categorize.yaml").write_text("rules: []\n", encoding="utf-8")
    out = ops.run("rules.add", {"root": str(repo), "book": "home", "payee": "TRANSIT REFUND",
                                "account": "Expenses:Groceries"})
    assert out["matched_count"] == 2 and out["waiting_count"] == 2


def test_a_qif_line_with_no_payee_and_no_memo_reads_qif_entry():
    batch = batch_of("!Type:Bank\nD12/1'26\nT-1.00\n^\n!Type:Bank\nD12/2'26\nT-2.00\nMjust a memo\n^\n")
    assert [(t.payee, t.narration) for t in batch.txns] == [(None, "QIF entry"), (None, "just a memo")]


def test_a_category_that_sends_a_line_to_its_own_account_leaves_it_waiting(repo):
    write_sources(repo, categories={"Food:Groceries": "Assets:Bank:Checking"})  # By hand in sources.yaml: a mistake.
    drop(repo, "bank.qif", BANK)
    r = run(repo)
    text = (repo / OUT).read_text(encoding="utf-8")
    assert '2026-12-01 ! "CORNER MARKET #12" ""' in text  # Never a silent * entry to its own account.
    assert posting("Assets:Bank:Checking", "-42.10") + "\n" + posting("Expenses:Uncategorized", "42.10") in text
    assert any(a.startswith("SELF POSTING: the category map") for a in r.report["alerts"])
