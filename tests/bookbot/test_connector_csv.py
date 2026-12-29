"""The CSV connector: column maps, presets, ids, balances and the shared posting. No network. Every file is written by
the test, and all names, accounts and amounts are invented."""

import datetime as dt
import json
import stat
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from beancount import loader

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.connectors import ConnectorError, Snapshot, check_options, names
from bookbot.connectors.csvfile import CsvFile, parse_amount
from bookbot.connectors.run import load_step, run_step
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
OUT = "home/sync/csv/2026.beancount"
OPENS = ["Liabilities:Card:Example USD", "Liabilities:Card:Other USD", "Expenses:Uncategorized USD",
         "Income:Uncategorized USD", "Expenses:Coffee USD", "Expenses:Dining USD", "Income:Refunds USD"]
RULES = """rules:
  - {id: groceries, payee: "corner market", to: Expenses:Groceries}
  - {id: coffee, payee: "bean cart", to: Expenses:Coffee}
"""
CARD = """Date,Description,Amount,Balance
12/01/2026,CORNER MARKET #12,-42.10,-42.10
12/02/2026,BEAN CART,-5.00,-47.10
12/03/2026,TRANSIT FARE,-2.75,-49.85
12/03/2026,TRANSIT FARE,-2.75,-52.60
12/03/2026,TRANSIT FARE,-2.75,-55.35
12/04/2026,PAYMENT THANK YOU,"1,000.00",944.65
"""


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def write_sources(root: Path, **options) -> None:
    base = {"files": ["data/inbox/card/*.csv"], "out": "home/sync/csv/{year}.beancount",
            "rules": "home/rules/csv.yaml", "accounts": {"default": {"account": "Liabilities:Card:Example"}}}
    if "preset" not in options:
        base |= {"date_format": "%m/%d/%Y",
                 "columns": {"date": "Date", "amount": "Amount", "description": "Description", "balance": "Balance"}}
    step = {"id": "card", "name": "Card CSV", "connector": "csv", "feeds": ["card-home"],
            "writes": ["home/sync/csv/*.beancount"], "options": {**base, **options}}
    write(root / "sources.yaml", yaml.safe_dump({
        "pipeline": {"log": "log.beancount", "retry_wait": 0}, "steps": [step],
        "sources": [{"id": "card-home", "name": "Card", "book": "home", "files": ["home/sync/csv/*.beancount"]}]}))


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURES / "bookbot_repo", tmp_path / "repo")
    main = root / "home" / "main.beancount"
    write(main, read(main) + 'include "ledger/csv-accounts.beancount"\ninclude "sync/csv/*.beancount"\n')
    write(root / "home" / "ledger" / "csv-accounts.beancount", "".join(f"2026-01-01 open {a}\n" for a in OPENS))
    (root / "home" / "rules").mkdir()
    write(root / "home" / "rules" / "csv.yaml", RULES)
    write(root / ".gitignore", ".ingest/\n*.picklecache\n")
    write_sources(root)
    return root


def drop(root: Path, name: str, text: str, folder: str = "data/inbox/card") -> Path:
    path = root / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, text)
    return path


def run(root: Path, **kw):
    pipeline, step = load_step(root, "card")
    return run_step(root, pipeline, step, 14, now=NOW, **kw)


EXPECTED = '''; Imported by bookbot (csv). Generated: new entries are added at the end.
; A person may change an entry: its import-id keeps it from coming back. To keep a deleted line out, add
; custom "import-ignore" "<import-id>" to the book.

2026-12-01 * "CORNER MARKET #12"
  import-id: "csv:default/sha256:{c1}"
  rule: "groceries"
  Liabilities:Card:Example                       -42.10 USD
  Expenses:Groceries                              42.10 USD

2026-12-02 * "BEAN CART"
  import-id: "csv:default/sha256:{c2}"
  rule: "coffee"
  Liabilities:Card:Example                        -5.00 USD
  Expenses:Coffee                                  5.00 USD

2026-12-03 ! "TRANSIT FARE"
  import-id: "csv:default/sha256:{c3}"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Uncategorized                           2.75 USD

2026-12-03 ! "TRANSIT FARE"
  import-id: "csv:default/sha256:{c3}-2"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Uncategorized                           2.75 USD

2026-12-03 ! "TRANSIT FARE"
  import-id: "csv:default/sha256:{c3}-3"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Uncategorized                           2.75 USD

2026-12-04 ! "PAYMENT THANK YOU"
  import-id: "csv:default/sha256:{c4}"
  Liabilities:Card:Example                      1000.00 USD
  Income:Uncategorized                         -1000.00 USD

2026-12-04 balance Liabilities:Card:Example                       -55.35 USD
  import-id: "csv-balance:default/2026-12-04"
'''


def posting(account: str, amount: str) -> str:
    return f"  {account:<40} {amount:>12} USD"


def ids_of(text: str) -> list[str]:
    return [line.split('"')[1] for line in text.splitlines() if line.strip().startswith("import-id:")]


def test_a_bank_csv_gives_exactly_this_text(repo):
    drop(repo, "card-2026-12.csv", CARD)
    r = run(repo)
    text = read(repo / OUT)
    ids = [i.split("sha256:")[1][:16] for i in ids_of(text) if "sha256:" in i]
    assert text == EXPECTED.format(c1=ids[0], c2=ids[1], c3=ids[2], c4=ids[5])
    assert r.report["new"] == 6 and r.report["unmatched"] == 4 and r.report["balances_ok"] == 1
    assert {d["kind"] for d in r.report["needs_decision"]} == {"categorize"}


def test_the_same_file_twice_and_an_overlapping_export_give_no_duplicate(repo):
    drop(repo, "card-a.csv", CARD)
    run(repo)
    before = read(repo / OUT)
    again = run(repo)
    assert again.report.get("new", 0) == 0 and again.report["dupes"] == 6 and read(repo / OUT) == before
    # A second export repeats two days (the three equal fares too) and adds one line. The amount is formatted another
    # way.
    drop(repo, "card-b.csv", "Date,Description,Amount,Balance\n"
         "12/06/2026,SNACK BAR,-3.00,941.65\n12/04/2026,PAYMENT THANK YOU,1000.0,944.65\n"
         "12/03/2026,TRANSIT FARE,-2.75,\n12/03/2026,TRANSIT FARE,-2.75,\n12/03/2026,TRANSIT FARE,-2.75,\n")
    r = run(repo)
    assert r.report["new"] == 1 and r.report.get("suspect", 0) == 0
    assert read(repo / OUT).count('"TRANSIT FARE"') == 3


def test_two_overlapping_exports_in_one_run_give_each_line_once(repo):
    """Review 0.5, H1: the two files came in one run, and the shared line was posted twice with one import-id."""
    drop(repo, "nov-dec.csv", "Date,Description,Amount\n12/01/2026,CORNER MARKET,-42.10\n12/02/2026,BEAN CART,-5.00\n")
    drop(repo, "dec.csv", "Date,Description,Amount\n12/02/2026,BEAN CART,-5.00\n12/03/2026,TRANSIT,-2.75\n")
    r = run(repo)
    ids = ids_of(read(repo / OUT))
    assert r.report["new"] == 3 and len(ids) == len(set(ids)) == 3
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_two_exports_with_the_same_two_equal_charges_give_two_lines_not_four(repo):
    two = "Date,Description,Amount\n12/03/2026,TRANSIT FARE,-2.75\n12/03/2026,TRANSIT FARE,-2.75\n"
    drop(repo, "a.csv", two)
    drop(repo, "b.csv", two + "12/04/2026,SNACK BAR,-3.00\n")
    r = run(repo)
    text = read(repo / OUT)
    assert r.report["new"] == 3 and text.count('"TRANSIT FARE"') == 2
    assert sorted(i.rsplit("-", 1)[-1] for i in ids_of(text) if "-" in i.rsplit("/", 1)[1]) == ["2"]


def test_a_batch_with_one_id_twice_posts_it_once(repo, monkeypatch):
    """The shared posting takes an id once per batch, whatever the connector (a plugin connector too)."""
    real = CsvFile.normalize

    def twice(self, snap, opts):
        batch = real(self, snap, opts)
        batch.txns = batch.txns + batch.txns
        return batch
    monkeypatch.setattr(CsvFile, "normalize", twice)
    drop(repo, "card.csv", CARD)
    r = run(repo)
    assert r.report["new"] == 6 and r.report["dupes"] == 6
    assert len(set(ids_of(read(repo / OUT)))) == len(ids_of(read(repo / OUT)))
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def opens(repo: Path, **dates: str) -> None:
    """The accounts of the test, each opened on 2026-01-01 unless `dates` gives another line for it."""
    lines = [dates.get(a.split()[0].replace(":", "_"), f"2026-01-01 open {a}") for a in OPENS]
    write(repo / "home/ledger/csv-accounts.beancount", "\n".join(lines) + "\n")


def test_a_line_dated_before_the_open_of_its_account_waits_and_the_rest_is_posted(repo):
    """Review 0.5, M1: the line was posted, the book did not load, and the run was undone with all its lines."""
    opens(repo, Liabilities_Card_Example="2026-12-02 open Liabilities:Card:Example USD")
    drop(repo, "card.csv", "Date,Description,Amount\n12/01/2026,OLD LINE,-1.00\n12/03/2026,NEW A,-2.00\n"
                           "12/04/2026,NEW B,-3.00\n")
    dry = run(repo, dry_run=True)
    assert dry.would_fail is False
    r = run(repo)
    alerts = [a for a in r.report["alerts"] if a.startswith("NOT OPEN")]
    assert len(alerts) == 1 and "Liabilities:Card:Example opens on 2026-12-02" in alerts[0] and "2026-12-01" in alerts[0]
    assert r.report["new"] == 2 and r.report["not_open"] == 1
    assert "OLD LINE" not in read(repo / OUT)
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]
    # It waits: the next run says it again, and posts it once the open date is earlier.
    assert run(repo).report["not_open"] == 1
    opens(repo)
    assert run(repo).report["new"] == 1 and ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_a_line_whose_other_account_opens_later_or_is_closed_waits(repo):
    opens(repo, Expenses_Coffee="2026-12-05 open Expenses:Coffee USD",
          Liabilities_Card_Other="2026-01-01 open Liabilities:Card:Other USD\n2026-12-02 close Liabilities:Card:Other")
    write(repo / "home/rules/csv.yaml", RULES + '  - {id: other, payee: "to other", to: Liabilities:Card:Other}\n')
    drop(repo, "card.csv", "Date,Description,Amount\n12/02/2026,BEAN CART,-5.00\n12/02/2026,TO OTHER,-1.00\n"
                           "12/03/2026,TO OTHER,-2.00\n12/06/2026,BEAN CART,-6.00\n")
    r = run(repo)
    alerts = [a for a in r.report["alerts"] if a.startswith("NOT OPEN")]
    assert r.report["new"] == 2 and r.report["not_open"] == 2
    assert any("Expenses:Coffee opens on 2026-12-05" in a for a in alerts)
    assert any("Liabilities:Card:Other was closed on 2026-12-02" in a for a in alerts)
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_a_balance_that_does_not_hold_is_an_observation(repo):
    drop(repo, "card.csv", CARD.replace("944.65", "900.00"))
    r = run(repo)
    text = read(repo / OUT)
    assert "balance Liabilities:Card:Example" not in text
    assert 'custom "observed-balance" Liabilities:Card:Example -100.00 USD' in text
    assert any(a.startswith("BALANCE DRIFT") for a in r.report["alerts"])


def checking(repo: Path, children: bool) -> Decimal:
    """The USD of Assets:Bank:Checking in the book (with its sub-accounts or not)."""
    entries = loader.load_file(str(repo / "home/main.beancount"))[0]
    return sum((p.units.number for e in entries if hasattr(e, "postings") for p in e.postings
                if p.units.currency == "USD" and (p.account == "Assets:Bank:Checking"
                                                  or (children and p.account.startswith("Assets:Bank:Checking:")))),
               Decimal(0))


def test_a_balance_counts_the_sub_accounts_as_beancount_does(repo):
    """Review 0.5, M2: the step summed the account alone, wrote a balance entry that Beancount does not hold (it counts
    the sub-accounts), and the run was undone."""
    with (repo / "home/ledger/csv-accounts.beancount").open("a", encoding="utf-8", newline="\n") as f:
        f.write("2026-01-01 open Assets:Bank:Checking:Sub USD\n2026-01-01 open Equity:Opening USD\n"
                '2026-11-01 * "to sub"\n  Assets:Bank:Checking:Sub  100.00 USD\n  Equity:Opening  -100.00 USD\n')
    write_sources(repo, accounts={"default": {"account": "Assets:Bank:Checking"}})
    alone = checking(repo, children=False) - Decimal("5.00")  # The bank counts the account alone.
    drop(repo, "chk.csv", f"Date,Description,Amount,Balance\n12/02/2026,FEE,-5.00,{alone}\n12/03/2026,X,0,{alone}\n")
    r = run(repo)
    text = read(repo / OUT)
    assert "balance Assets:Bank:Checking" not in text and 'custom "observed-balance" Assets:Bank:Checking' in text
    assert any(a.startswith("BALANCE DRIFT") for a in r.report["alerts"])
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_a_balance_with_its_sub_accounts_is_written_and_holds(repo):
    with (repo / "home/ledger/csv-accounts.beancount").open("a", encoding="utf-8", newline="\n") as f:
        f.write("2026-01-01 open Assets:Bank:Checking:Sub USD\n2026-01-01 open Equity:Opening USD\n"
                '2026-11-01 * "to sub"\n  Assets:Bank:Checking:Sub  100.00 USD\n  Equity:Opening  -100.00 USD\n')
    write_sources(repo, accounts={"default": {"account": "Assets:Bank:Checking"}})
    whole = checking(repo, children=True) - Decimal("5.00")
    drop(repo, "chk.csv", f"Date,Description,Amount,Balance\n12/02/2026,FEE,-5.00,{whole}\n12/03/2026,X,0,{whole}\n")
    r = run(repo)
    assert r.report["balances_ok"] == 1 and "balance Assets:Bank:Checking" in read(repo / OUT)
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_the_other_leg_of_a_new_line_counts_in_the_balance_of_that_account(repo):
    """Review 0.5, M2: a checking line that a rule books to the card was left out of the card's sum."""
    write(repo / "home/rules/csv.yaml", RULES + '  - {id: pay, payee: "card payment", to: Liabilities:Card:Example}\n')
    write_sources(repo, accounts={"chk": {"account": "Assets:Bank:Checking"},
                                  "card": {"account": "Liabilities:Card:Example"}},
                  columns={"date": "Date", "amount": "Amount", "description": "Description", "balance": "Balance",
                           "account": "Acct"})
    # The card company has not posted the payment yet: its balance on 12/03 is the 12/01 purchase only.
    drop(repo, "all.csv", "Date,Acct,Description,Amount,Balance\n12/01/2026,card,SHOP,-40.00,-40.00\n"
                          "12/03/2026,card,NOTHING,0,-40.00\n12/02/2026,chk,CARD PAYMENT,-40.00,\n")
    r = run(repo)
    text = read(repo / OUT)
    assert "balance Liabilities:Card:Example" not in text
    assert 'custom "observed-balance" Liabilities:Card:Example -40.00 USD' in text
    assert any(a.startswith("BALANCE DRIFT: Liabilities:Card:Example") for a in r.report["alerts"])
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_a_later_line_of_the_newest_day_does_not_make_the_balance_wrong(repo):
    drop(repo, "card-a.csv", CARD)
    run(repo)
    drop(repo, "card-b.csv", "Date,Description,Amount,Balance\n12/04/2026,LATE LINE,-4.00,940.65\n")
    r = run(repo)
    assert r.report["new"] == 1
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_a_descending_file_takes_the_balance_of_its_newest_line(repo):
    lines = CARD.strip().splitlines()
    drop(repo, "card.csv", "\n".join([lines[0], *reversed(lines[1:])]) + "\n")
    r = run(repo)
    assert r.report["balances_ok"] == 1


def test_rocket_money_preset_maps_accounts_signs_and_categories(repo):
    write_sources(repo, files=["data/inbox/rm/*.csv"], preset="rocket-money",
                  categories={"Coffee Shops": "Expenses:Dining", "Refunds": "Income:Refunds"},
                  accounts={"Example Bank - Rewards Card": {"account": "Liabilities:Card:Example"}},
                  since="2026-11-01")
    drop(repo, "export.csv", "Date,Original Date,Account Type,Account Name,Account Number,Institution Name,Name,"
         "Custom Name,Amount,Description,Category,Note,Ignored From,Tax Deductible\n"
         "2026-12-02,2026-12-02,Credit Card,Rewards Card,0000,Example Bank,Daily Grind,,5.00,DAILY GRIND 0042,"
         "Coffee Shops,,,\n"
         "2026-12-03,2026-12-03,Credit Card,Rewards Card,0000,Example Bank,Corner Market,My Market,42.10,"
         "CORNER MARKET #12,Coffee Shops,,,\n"
         "2026-12-04,2026-12-04,Credit Card,Rewards Card,0000,Example Bank,Shop,,-12.00,SHOP RETURN,Refunds,,,\n"
         "2026-12-05,2026-12-05,Checking,Spending,0000,Other Bank,Grocer,,9.99,GROCER,Groceries,,,\n"
         "2026-10-05,2026-10-05,Credit Card,Rewards Card,0000,Example Bank,Old,,1.00,OLD LINE,Groceries,,,\n",
         folder="data/inbox/rm")
    r = run(repo, dry_run=True)
    text = r.added[OUT]
    # Money out is positive in the export: a charge is negative on the card. The category picks the other account.
    head = '2026-12-02 * "Daily Grind" "DAILY GRIND 0042"\n'
    assert head + '  import-id: "csv:Example Bank - Rewards Card/sha256:' in text
    assert 'rule: "category:Coffee Shops"' in text and posting("Expenses:Dining", "5.00") in text
    # A rule wins over the category. The custom name is the payee.
    assert '* "My Market" "CORNER MARKET #12"' in text and 'rule: "groceries"' in text
    assert posting("Liabilities:Card:Example", "12.00") + "\n" + posting("Income:Refunds", "-12.00") in text
    assert any("NOT MAPPED: CSV account 'Other Bank - Spending'" in a for a in r.report["alerts"])
    assert r.report["outside"] == 1 and "OLD LINE" not in text
    assert r.report.get("unmatched", 0) == 0 and not r.report["needs_decision"]


def test_a_category_that_the_map_does_not_have_stays_on_the_line_that_waits(repo):
    """A `!` line keeps the app's category as metadata (and as the basis of its decision), so that the person can
    decide without the bank file. A line that a rule or the map placed gets none. The import id does not change."""
    write_sources(repo, files=["data/inbox/rm/*.csv"], preset="rocket-money",
                  categories={"Coffee Shops": "Expenses:Dining"},
                  accounts={"Example Bank - Rewards Card": {"account": "Liabilities:Card:Example"}})
    export = ("Date,Original Date,Account Type,Account Name,Account Number,Institution Name,Name,Custom Name,Amount,"
              "Description,Category,Note,Ignored From,Tax Deductible\n"
              "2026-12-02,2026-12-02,Credit Card,Rewards Card,0000,Example Bank,Daily Grind,,5.00,DAILY GRIND 0042,"
              "Coffee Shops,,,\n"
              "2026-12-03,2026-12-03,Credit Card,Rewards Card,0000,Example Bank,Dr. Lee,,80.00,DR LEE DENTAL,"
              "Medical,,,\n")
    drop(repo, "export.csv", export, folder="data/inbox/rm")
    r = run(repo)
    text = read(repo / OUT)
    waits = text[text.index('2026-12-03 ! "Dr. Lee"'):]
    assert waits.splitlines()[2] == '  category: "Medical"' and "Expenses:Uncategorized" in waits
    assert text.count("category:") == 2 and 'rule: "category:Coffee Shops"' in text  # Only the line that waits.
    assert [d["basis"] for d in r.report["needs_decision"]] == [["app category: Medical"]]
    assert len(ids_of(text)) == 2 and all("sha256:" in i for i in ids_of(text))
    # The same export again: the import ids find both lines, and nothing new comes.
    again = run(repo)
    assert again.report.get("new", 0) == 0 and read(repo / OUT) == text
    loaded, errors, _ = loader.load_file(str(repo / "home" / "main.beancount"))
    assert not errors and any(getattr(e, "meta", {}).get("category") == "Medical" for e in loaded)


def test_mint_preset_reads_the_direction_column(repo):
    write_sources(repo, files=["data/inbox/mint/*.csv"], preset="mint",
                  accounts={"Rewards Card": {"account": "Liabilities:Card:Example"}})
    drop(repo, "transactions.csv", 'Date,Description,Original Description,Amount,Transaction Type,Category,'
         'Account Name,Labels,Notes\n'
         '12/02/2026,Bean Cart,BEAN CART 0042,5.00,debit,Coffee Shops,Rewards Card,,\n'
         '12/04/2026,Payment,PAYMENT THANK YOU,50.00,credit,Credit Card Payment,Rewards Card,,\n',
         folder="data/inbox/mint")
    text = run(repo, dry_run=True).added[OUT]
    assert '"Bean Cart" "BEAN CART 0042"' in text and posting("Liabilities:Card:Example", "-5.00") in text
    assert posting("Liabilities:Card:Example", "50.00") in text


def test_debit_and_credit_columns_a_preamble_and_a_semicolon_file(repo):
    write_sources(repo, files=["data/inbox/card/*.csv"], skip_lines=2, delimiter=";", decimal_comma=True,
                  date_format="%d.%m.%Y",
                  columns={"date": "Buchungstag", "debit": "Soll", "credit": "Haben", "description": "Text",
                           "id": "Referenz"})
    drop(repo, "konto.csv", "Konto;Beispiel\n\nBuchungstag;Text;Soll;Haben;Referenz\n"
         "01.12.2026;CORNER MARKET;1.042,10;;R-1\n02.12.2026;REFUND;;3,50;R-2\n")
    r = run(repo, dry_run=True)
    text = r.added[OUT]
    assert '"csv:default/R-1"' in text and posting("Liabilities:Card:Example", "-1042.10") in text
    assert posting("Liabilities:Card:Example", "3.50") in text


def test_bad_rows_are_an_alert_and_the_other_rows_import(repo):
    drop(repo, "card.csv", "Date,Description,Amount\n12/01/2026,GOOD,-1.00\n13/45/2026,BAD DATE,-1.00\n"
         "12/02/2026,BAD AMOUNT,abc\n")
    write_sources(repo, columns={"date": "Date", "amount": "Amount", "description": "Description"})
    r = run(repo, dry_run=True)
    assert r.report["new"] == 1
    assert any(a.startswith("BAD ROWS: data/inbox/card/card.csv: 2 row(s)") and "lines 3, 4" in a
               for a in r.report["alerts"])


def test_a_file_with_other_columns_is_an_alert_and_writes_nothing(repo):
    drop(repo, "card.csv", "When,What,How much\n12/01/2026,X,-1.00\n")
    r = run(repo, dry_run=True)
    assert r.report.get("new", 0) == 0
    assert any(a.startswith("CSV COLUMNS: data/inbox/card/card.csv has no column 'Date', 'Amount'")
               for a in r.report["alerts"])


def test_a_file_over_the_size_limit_is_not_read_into_memory(repo, monkeypatch):
    """Review 0.5, L3: the file was read whole before the max_file_mb test."""
    big = repo / "data/inbox/card/big.csv"
    big.parent.mkdir(parents=True, exist_ok=True)
    with big.open("wb") as f:
        f.truncate(21 * 1024 * 1024)  # A sparse file: no disk is used.
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail(f"{self} was read whole"))
    real_open = Path.open

    def no_read(self, *args, **kw):
        assert self.name != "big.csv", "the big file was opened"
        return real_open(self, *args, **kw)
    monkeypatch.setattr(Path, "open", no_read)
    r = run(repo, dry_run=True)
    assert any(a.startswith("FILE TOO BIG: data/inbox/card/big.csv") for a in r.report["alerts"])


def test_an_empty_inbox_is_skipped(repo):
    r = run(repo, dry_run=True)
    assert r.report.get("new", 0) == 0 and r.snapshot == "" and not r.report["alerts"]


def test_the_snapshot_holds_the_file_and_a_replay_needs_no_file(repo):
    path = drop(repo, "card.csv", CARD)
    first = run(repo, dry_run=True)
    snap = repo / first.snapshot
    if sys.platform != "win32":  # Windows has no POSIX mode bits.
        assert stat.S_IMODE(snap.stat().st_mode) == 0o600
    assert json.loads(read(snap))["responses"][0]["params"]["name"] == "data/inbox/card/card.csv"
    path.unlink()
    again = run(repo, raw=snap, dry_run=True)
    assert again.added == first.added


def test_the_options_are_checked_at_load():
    good = {"files": ["x/*.csv"], "out": "x/{year}.beancount", "columns": {"date": "D", "amount": "A",
                                                                         "description": "T"}}
    assert check_options("csv", good).columns.description == ["T"]
    for bad in ({**good, "colums": {}}, {**good, "columns": {"date": "D", "description": "T"}},
                {**good, "preset": "quicken"}, {**good, "categories": {"Food": "food"}},
                {**good, "columns": {"date": "D", "amount": "A", "debit": "X", "description": "T"}}):
        with pytest.raises(ConnectorError):
            check_options("csv", bad)
    rm = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "preset": "rocket-money"})
    assert rm.money_out == "positive" and rm.columns.payee == ["Custom Name", "Name"]


@pytest.mark.parametrize("text,value", [("1,234.56", "1234.56"), ("$-5.00", "-5.00"), ("(12.00)", "-12.00"),
                                        ("12.00-", "-12.00"), ("−7.5", "-7.5"), (" ", None)])
def test_amounts_in_the_usual_forms(text, value):
    assert parse_amount(text) == (Decimal(value) if value else None)
    assert parse_amount("1.234,56", decimal_comma=True) == Decimal("1234.56")


def test_the_id_does_not_change_with_the_sign_settings_or_the_number_format():
    def ids(text, **opts):
        o = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "date_format": "%m/%d/%Y",
                                  "columns": {"date": "Date", "amount": "Amount", "description": "Description"},
                                  "accounts": {"default": {"account": "Assets:Cash"}}, **opts})
        snap = Snapshot("csv", "card", NOW.isoformat(), "2026-11-23", 14,
                        [{"what": "file", "params": {"name": "a.csv"}, "status": 200, "body": text}])
        return [t.import_id for t in CsvFile().normalize(snap, o).txns]
    a = ids("Date,Description,Amount\n12/01/2026,X Y,-1234.5\n")
    assert a == ids("Date,Description,Amount\n12/01/2026,x  y,\"-1,234.50\"\n", money_out="positive")


def test_the_file_connectors_are_plugins_of_bookbot_and_run_as_a_command_with_no_secret(repo):
    assert {"csv", "ofx", "simplefin"} <= set(names(repo)) and "evm" not in names(repo)  # evm: off until listed.
    drop(repo, "card.csv", CARD)
    out = subprocess.run([sys.executable, "-m", "bookbot.connectors.run", "--root", str(repo), "--step", "card",
                          "--dry-run"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                         check=False)
    assert out.returncode == 0, out.stdout + out.stderr
    report = json.loads(out.stdout.strip().splitlines()[-1])
    assert report["new"] == 6 and "Would write home/sync/csv/2026.beancount." in out.stdout


def test_a_file_in_another_case_is_named_not_silent(repo):
    drop(repo, "Statement.CSV", CARD)
    drop(repo, "notes.txt", "my notes")
    drop(repo, ".DS_Store", "x")
    out = run(repo, dry_run=True)
    if sys.platform == "win32":  # There *.csv reads Statement.CSV: an alert that it was not read would be false.
        assert out.report["new"] == 6 and not [a for a in out.report["alerts"] if a.startswith("NOT READ")]
        return
    assert out.report.get("new", 0) == 0 and out.snapshot == ""
    (alert,) = [a for a in out.report["alerts"] if a.startswith("NOT READ")]
    assert "data/inbox/card/ has 2 file(s) that `files` does not match (data/inbox/card/*.csv)" in alert
    assert 'Statement.CSV (the case of its name differs from *.csv: add "data/inbox/card/*.CSV" to files)' in alert
    assert "notes.txt" in alert and ".DS_Store" not in alert
    # With both globs the file is read, and the other file of the folder stays quiet (another step may own it).
    write_sources(repo, files=["data/inbox/card/*.csv", "data/inbox/card/*.CSV"])
    out = run(repo, dry_run=True)
    assert out.report["new"] == 6 and not [a for a in out.report["alerts"] if a.startswith("NOT READ")]


def test_a_found_file_and_a_file_in_another_case(repo):
    drop(repo, "a.csv", CARD)
    drop(repo, "B.CSV", CARD.replace("CORNER", "OTHER"))
    drop(repo, "notes.txt", "my notes")
    alerts = [a for a in run(repo, dry_run=True).report["alerts"] if a.startswith("NOT READ")]
    if sys.platform == "win32":
        assert alerts == []  # Both files are read.
        return
    assert len(alerts) == 1 and "B.CSV" in alerts[0] and "notes.txt" not in alerts[0]


def test_a_dry_run_of_the_pipeline_shows_the_new_lines_in_plain_words(repo):
    drop(repo, "card.csv", CARD)
    def books():  # The state folder gets the ledger lock: not a file of the books.
        return sorted(p for p in repo.rglob("*") if p.is_file() and ".ingest" not in p.parts)

    before = books()
    out = ops.run("pipeline.execute", {"root": str(repo), "only": ["card"], "commit": True})
    assert books() == before and not (repo / ".ingest" / "raw").exists()  # No file, no snapshot.
    (p,) = out["previews"]
    assert out["ok"] and p["step"] == "card" and p["connector"] == "csv" and p["new"] == 6
    assert p["files"] == [OUT] and "CORNER MARKET" in p["new_lines"] and p["would_fail"] is False
    assert p["waits"] == 4  # TRANSIT FARE three times and the payment: no rule.
    assert p["summary"] == (f"card (csv): would add 6 new lines to {OUT}; 4 lines wait for your decision (flag !); "
                            "the checks pass on a copy with them.")
    assert out["summary"].startswith("Dry run: nothing changed. A real run would run card, then the checks, then "
                                     "commit if they pass. card (csv): would add 6 new lines")
    # The step report of a dry run has them too.
    pipeline, step = load_step(repo, "card")
    report = run_step(repo, pipeline, step, 14, dry_run=True, now=NOW).report
    assert report["summary"] == p["summary"] and report["new_lines"] == p["new_lines"]


def test_a_dry_run_that_would_fail_is_not_ok(repo):
    """A balance of the book on 2026-12-02 holds now. The CSV has a late line of 2026-12-01, so the checks fail on a
    copy with the new lines: the dry run says so and is not ok. (A line dated before the open of its account is
    held with an alert, so it does not make a dry run fail.)"""
    accounts = repo / "home" / "ledger" / "csv-accounts.beancount"
    write(accounts, read(accounts) + "2026-12-02 balance Liabilities:Card:Example  0.00 USD\n")
    drop(repo, "card.csv", CARD)
    out = ops.run("pipeline.execute", {"root": str(repo), "only": ["card"]})
    (p,) = out["previews"]
    assert not out["ok"] and p["would_fail"] is True and "would FAIL" in p["summary"]
    assert "with no commit" in out["summary"] and out["summary"].endswith("fix the step first.")


def test_a_dry_run_of_a_step_that_fetches_does_not_run_it(repo):
    text = yaml.safe_load(read(repo / "sources.yaml"))
    text["steps"].append({"id": "cmd", "run": [sys.executable, "-c", "open('RAN', 'w')"], "schedule": "manual",
                          "writes": ["RAN"]})
    write(repo / "sources.yaml", yaml.safe_dump(text))
    out = ops.run("pipeline.execute", {"root": str(repo), "only": ["cmd"]})
    assert out["previews"] == [] and "cmd: not previewed (a command, not run in a dry run)." in out["summary"]
    assert not (repo / "RAN").exists()


def test_the_summary_cuts_a_long_alert_at_the_end_of_a_word():
    from bookbot.connectors.run import StepRun, summary

    alert = ("NOT READ: inbox/rocket-money has 1 file(s) that files does not match (the case of its name differs "
             'from *.csv: add "inbox/rocket-money/*.CSV" to files). ' + "More words here. " * 10)
    text = summary("rm", "csv", StepRun(report={"new": 0, "alerts": [alert]}), dry_run=True)
    assert text.startswith("rm (csv): nothing new. 1 alert: NOT READ: ") and text.endswith("…")
    cut = text.split("1 alert: ")[1][:-1]
    assert alert.startswith(cut) and alert[len(cut)] == " " and len(cut) < 200
    assert summary("rm", "csv", StepRun(report={"new": 0, "alerts": ["SHORT."]}), True) == "rm (csv): nothing new. 1 alert: SHORT."


def test_the_summary_says_how_many_lines_were_outside_the_dates_of_the_step():
    from bookbot.connectors.run import StepRun, summary

    text = summary("rm", "csv", StepRun(report={"new": 2, "outside": 3}), dry_run=True)
    assert "3 lines outside the dates of the step (since, until) left out" in text


# The presets of banks, cards, payment apps and budgeting apps. Each sample is invented, in the column layout of the
# export of that service.

PRESET_SAMPLES = {
    "apple-card": (
        "Transaction Date,Clearing Date,Description,Merchant,Category,Type,Amount (USD),Purchased By\n"
        '12/02/2026,12/03/2026,"BEAN CART 0042 SAN FRANCISCO CA",Bean Cart,Restaurants,Purchase,5.25,Test Owner\n'
        "12/04/2026,12/04/2026,ACH DEPOSIT INTERNET TRANSFER,Payment,Payment,Payment,-100.00,Test Owner\n",
        [("2026-12-02", "-5.25", "Bean Cart", "Restaurants"), ("2026-12-04", "100.00", "Payment", "Payment")]),
    "chase-card": (
        "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
        "12/02/2026,12/03/2026,CORNER MARKET #12,Groceries,Sale,-42.10,\n"
        "12/05/2026,12/05/2026,Payment Thank You-Mobile,,Payment,500.00,\n",
        [("2026-12-02", "-42.10", None, "Groceries"), ("2026-12-05", "500.00", None, None)]),
    "chase-bank": (  # Newest first, and a trailing comma on each row (as Chase writes it).
        "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\n"
        'DEBIT,12/02/2026,"CITY POWER BILL",-60.00,ACH_DEBIT,940.00,,\n'
        'CREDIT,12/01/2026,"PAYROLL EXAMPLE CO",1000.00,ACH_CREDIT,1000.00,,\n',
        [("2026-12-01", "1000.00", None, None), ("2026-12-02", "-60.00", None, None)]),
    "bofa": (
        "Description,,Summary Amt.\n"
        'Beginning balance as of 12/01/2026,,"1,000.00"\n'
        'Total credits,,"250.00"\n'
        'Total debits,,"-42.10"\n'
        'Ending balance as of 12/05/2026,,"1,207.90"\n'
        "\n"
        "Date,Description,Amount,Running Bal.\n"
        '12/01/2026,Beginning balance as of 12/01/2026,,"1,000.00"\n'
        '12/02/2026,"CORNER MARKET #12","-42.10","957.90"\n'
        '12/04/2026,"PAYROLL EXAMPLE CO","250.00","1,207.90"\n',
        [("2026-12-02", "-42.10", None, None), ("2026-12-04", "250.00", None, None)]),
    "capital-one": (
        "Transaction Date,Posted Date,Card No.,Description,Category,Debit,Credit\n"
        "2026-12-02,2026-12-03,1234,BEAN CART,Dining,5.00,\n"
        "2026-12-04,2026-12-04,1234,CAPITAL ONE MOBILE PYMT,Payment/Credit,,50.00\n",
        [("2026-12-02", "-5.00", None, "Dining"), ("2026-12-04", "50.00", None, "Payment/Credit")]),
    "amex": (
        "Date,Description,Amount,Category\n"
        "12/02/2026,BEAN CART,5.00,Restaurant-Restaurant\n"
        "12/04/2026,AUTOPAY PAYMENT - THANK YOU,-100.00,\n",
        [("2026-12-02", "-5.00", None, "Restaurant-Restaurant"), ("2026-12-04", "100.00", None, None)]),
    "citi": (
        "Status,Date,Description,Debit,Credit\n"
        "Cleared,12/02/2026,CORNER MARKET #12,42.10,\n"
        "Cleared,12/04/2026,PAYMENT THANK YOU,,-100.00\n"
        "Pending,12/06/2026,BEAN CART,5.00,\n",
        [("2026-12-02", "-42.10", None, None), ("2026-12-04", "100.00", None, None),
         ("2026-12-06", "-5.00", None, None, True)]),
    "wells-fargo": (  # No header row.
        '"12/02/2026","-42.10","*","","CORNER MARKET #12"\n'
        '"12/04/2026","1000.00","*","","PAYROLL EXAMPLE CO"\n',
        [("2026-12-02", "-42.10", None, None), ("2026-12-04", "1000.00", None, None)]),
    "discover": (
        "Trans. Date,Post Date,Description,Amount,Category\n"
        "12/02/2026,12/03/2026,BEAN CART,5.00,Restaurants\n"
        "12/04/2026,12/04/2026,INTERNET PAYMENT - THANK YOU,-100.00,Payments and Credits\n",
        [("2026-12-02", "-5.00", None, "Restaurants"), ("2026-12-04", "100.00", None, "Payments and Credits")]),
    "venmo": (
        "Account Statement - (@Test-Owner) ,,,,,,,,,,,,,,,,,,,,,\n"
        "Account Activity,,,,,,,,,,,,,,,,,,,,,\n"
        ",ID,Datetime,Type,Status,Note,From,To,Amount (total),Amount (tip),Amount (tax),Amount (fee),Tax Rate,"
        "Tax Exempt,Funding Source,Destination,Beginning Balance,Ending Balance,Statement Period Venmo Fees,"
        "Terminal Location,Year to Date Venmo Fees,Disclaimer\n"
        ",,,,,,,,,,,,,,,,$10.00,,,,,\n"
        ",4100000000000000001,2026-12-02T18:04:11,Payment,Complete,Pizza,Test Owner,Sam Example,- $12.50,,0,,0,,"
        "Venmo balance,,,,,Venmo,,\n"
        ",4100000000000000002,2026-12-03T09:15:00,Payment,Complete,Rent share,Alex Example,Test Owner,+ $25.00,,0,,"
        "0,,,Venmo balance,,,,Venmo,,\n"
        ",4100000000000000003,2026-12-04T10:00:00,Payment,Pending,Coffee,Test Owner,Sam Example,- $4.00,,0,,0,,"
        "Venmo balance,,,,,Venmo,,\n"
        ",4100000000000000004,2026-12-05T08:00:00,Standard Transfer,Issued,,,,- $10.00,,0,,0,,Venmo balance,"
        "EXAMPLE BANK *1234,,,,Venmo,,\n"
        ',,,,,,,,,,,,,,,,,$22.50,$0.00,,$0.00,"In case of errors or questions..."\n',
        [("2026-12-02", "-12.50", None, None), ("2026-12-03", "25.00", None, None),
         ("2026-12-05", "-10.00", None, None)]),
    "paypal": (
        '"Date","Time","TimeZone","Name","Type","Status","Currency","Gross","Fee","Net","From Email Address",'
        '"To Email Address","Transaction ID","Balance","Balance Impact"\n'
        '"12/02/2026","10:00:00","PST","Example Shop","Express Checkout Payment","Completed","USD","-20.00","0.00",'
        '"-20.00","owner@example.com","shop@example.com","1AB23456CD789012E","80.00","Debit"\n'
        '"12/03/2026","11:00:00","PST","Sam Example","General Payment","Completed","USD","50.00","-1.75","48.25",'
        '"sam@example.com","owner@example.com","2CD23456CD789012F","128.25","Credit"\n'
        '"12/04/2026","12:00:00","PST","Example Store","General Authorization","Pending","USD","-5.00","0.00",'
        '"-5.00","owner@example.com","store@example.com","3EF23456CD789012G","128.25","Memo"\n'
        '"12/05/2026","09:00:00","PST","Example Store","General Authorization","Completed","USD","-7.00","0.00",'
        '"-7.00","owner@example.com","store@example.com","4GH23456CD789012H","128.25","Memo"\n',
        [("2026-12-02", "-20.00", "Example Shop", None), ("2026-12-03", "48.25", "Sam Example", None)]),
    "monarch": (
        "Date,Merchant,Category,Account,Original Statement,Notes,Amount,Tags\n"
        "2026-12-02,Bean Cart,Coffee Shops,Rewards Card (...1234),BEAN CART 0042,,-5.00,\n"
        "2026-12-04,Example Co,Paychecks,Checking (...9876),PAYROLL EXAMPLE CO,,1000.00,\n",
        [("2026-12-02", "-5.00", "Bean Cart", "Coffee Shops"), ("2026-12-04", "1000.00", "Example Co", "Paychecks")]),
    "ynab": (
        '"Account","Flag","Date","Payee","Category Group/Category","Category Group","Category","Memo","Outflow",'
        '"Inflow","Cleared"\n'
        '"Checking","","12/02/2026","Corner Market","Everyday Expenses: Groceries","Everyday Expenses","Groceries",'
        '"",$42.10,$0.00,"Cleared"\n'
        '"Checking","","12/04/2026","Example Co","Inflow: Ready to Assign","Inflow","Ready to Assign","Paycheck",'
        '$0.00,"$1,000.00","Cleared"\n',
        [("2026-12-02", "-42.10", "Corner Market", "Everyday Expenses: Groceries"),
         ("2026-12-04", "1000.00", "Example Co", "Inflow: Ready to Assign")]),
    "copilot": (
        "date,name,amount,status,category,parent category,excluded,tags,type,account,account mask,note,recurring\n"
        "2026-12-02,Bean Cart,5.00,posted,Coffee,Food,false,,regular,Rewards Card,1234,,\n"
        "2026-12-04,Example Co,-1000.00,posted,Paycheck,Income,false,,income,Checking,9876,,\n"
        "2026-12-06,Corner Market,42.10,pending,Groceries,Food,false,,regular,Rewards Card,1234,,\n",
        [("2026-12-02", "-5.00", "Bean Cart", "Coffee"), ("2026-12-04", "1000.00", "Example Co", "Paycheck"),
         ("2026-12-06", "-42.10", "Corner Market", "Groceries", True)]),
}
PRESET_ACCOUNTS = {"monarch": ["Rewards Card (...1234)", "Checking (...9876)"], "ynab": ["Checking"],
                   "copilot": ["Rewards Card", "Checking"]}


def preset_batch(preset: str, *texts: str, **opts):
    accounts = {ref: {"account": "Assets:Cash"} for ref in PRESET_ACCOUNTS.get(preset, ["default"])}
    o = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "preset": preset, "accounts": accounts,
                              **opts})
    snap = Snapshot("csv", "card", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": f"{preset}-{n}.csv"}, "status": 200, "body": t}
                     for n, t in enumerate(texts)])
    return CsvFile().normalize(snap, o)


@pytest.mark.parametrize("preset", sorted(PRESET_SAMPLES))
def test_each_preset_reads_its_export_with_the_right_sign_date_and_category(preset):
    text, expected = PRESET_SAMPLES[preset]
    batch = preset_batch(preset, text)
    assert not batch.alerts, batch.alerts  # No BAD ROWS: a summary, a heading or a header row is left out.
    got = sorted(((str(t.date), format(t.amount, "f"), t.payee, t.extra.get("category"), t.pending)
                  for t in batch.txns), key=lambda x: (x[0], x[1]))
    want = sorted(((d, Decimal(a).quantize(Decimal("0.01")), p, c, rest[0] if rest else False)
                   for d, a, p, c, *rest in expected), key=lambda x: (x[0], format(x[1], "f")))
    assert [(d, Decimal(a), p, c, pend) for d, a, p, c, pend in got] == want
    # Overlapping exports (the same file twice in one run) give each line once, and the ids are stable.
    again = preset_batch(preset, text, text)
    assert [t.import_id for t in again.txns] == [t.import_id for t in batch.txns]
    assert len({t.import_id for t in batch.txns}) == len(batch.txns)


def test_presets_that_give_an_id_column_use_it_and_others_hash_the_line():
    venmo = preset_batch("venmo", PRESET_SAMPLES["venmo"][0])
    assert [t.import_id for t in venmo.txns] == ["csv:default/4100000000000000001", "csv:default/4100000000000000002",
                                                 "csv:default/4100000000000000004"]
    assert [t.narration for t in venmo.txns] == ["Pizza", "Rent share", "Standard Transfer"]
    assert venmo.counts["left_out"] == 3  # The beginning and ending balance rows (no ID), and the pending row.
    paypal = preset_batch("paypal", PRESET_SAMPLES["paypal"][0])
    assert [t.import_id for t in paypal.txns] == ["csv:default/1AB23456CD789012E", "csv:default/2CD23456CD789012F"]
    assert all(t.currency == "USD" for t in paypal.txns)
    monarch = preset_batch("monarch", PRESET_SAMPLES["monarch"][0])
    assert {t.account_ref for t in monarch.txns} == {"Rewards Card (...1234)", "Checking (...9876)"}
    assert all("/sha256:" in t.import_id for t in monarch.txns)


def test_balance_columns_of_bank_presets_give_the_balance_at_the_start_of_the_newest_day():
    chase = preset_batch("chase-bank", PRESET_SAMPLES["chase-bank"][0])
    (b,) = chase.balances
    assert (str(b.on), b.amount) == ("2026-12-02", Decimal("1000.00"))  # 940.00 after the line of -60.00.
    bofa = preset_batch("bofa", PRESET_SAMPLES["bofa"][0])
    (b,) = bofa.balances
    assert (str(b.on), b.amount) == ("2026-12-04", Decimal("957.90"))


def test_a_wells_fargo_file_with_a_header_row_reads_the_same():
    text = PRESET_SAMPLES["wells-fargo"][0]
    plain = preset_batch("wells-fargo", text)
    headed = preset_batch("wells-fargo", "Date,Amount,Star,Check Number,Description\n" + text)
    assert not headed.alerts and [t.import_id for t in headed.txns] == [t.import_id for t in plain.txns]


def test_a_file_without_the_named_header_is_an_alert_not_a_wrong_line():
    batch = preset_batch("bofa", "Date,Memo,Value\n12/02/2026,X,-1.00\n")
    assert not batch.txns
    assert batch.alerts == ["CSV COLUMNS: bofa-0.csv has no header line that starts with 'Date,Description,Amount'. "
                            "Check `header_starts_with` (or `preset`) of the step."]


def test_a_category_of_a_preset_picks_the_other_account_through_the_map():
    batch = preset_batch("apple-card", PRESET_SAMPLES["apple-card"][0], categories={"restaurants": "Expenses:Dining"})
    (dining,) = [t for t in batch.txns if t.extra.get("category") == "Restaurants"]
    assert dining.extra["to"] == "Expenses:Dining" and dining.extra["why"] == "category:Restaurants"


def test_an_unknown_preset_names_every_preset():
    with pytest.raises(ConnectorError) as e:
        check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "preset": "quicken"})
    message = str(e.value)
    assert "no preset 'quicken'. Presets: amex, apple-card, bofa, capital-one, chase-bank, chase-card" in message
    assert all(name in message for name in PRESET_SAMPLES)


def test_only_when_and_an_empty_value_in_skip_when():
    text = "Date,Description,Amount,Status\n12/01/2026,A,-1.00,Done\n12/02/2026,B,-2.00,Held\n12/03/2026,C,,Done\n"
    o = {"date_format": "%m/%d/%Y", "columns": {"date": "Date", "amount": "Amount", "description": "Description"},
         "accounts": {"default": {"account": "Assets:Cash"}}, "files": ["x"], "out": "x/{year}.beancount"}
    snap = Snapshot("csv", "card", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": "a.csv"}, "status": 200, "body": text}])
    batch = CsvFile().normalize(snap, check_options("csv", {**o, "only_when": {"status": ["done"]},
                                                            "skip_when": {"Amount": [""]}}))
    assert [t.narration for t in batch.txns] == ["A"] and not batch.alerts
    plain = CsvFile().normalize(snap, check_options("csv", o))
    assert len(plain.txns) == 2 and plain.alerts[0].startswith("BAD ROWS")  # The empty amount, without skip_when.


def test_a_bofa_export_posts_and_the_book_checks(repo):
    write_sources(repo, files=["data/inbox/bofa/*.csv"], preset="bofa",
                  accounts={"default": {"account": "Liabilities:Card:Example"}})
    drop(repo, "stmt.csv", PRESET_SAMPLES["bofa"][0], folder="data/inbox/bofa")
    r = run(repo)
    assert r.report["new"] == 2 and not [a for a in r.report["alerts"] if a.startswith(("BAD", "CSV"))]
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]
    assert run(repo).report.get("new", 0) == 0


# Review 6: amounts, filters, currencies and headers.


@pytest.mark.parametrize("text", ["-12,50", "1.234,56", "1e5", "1E5", "12.00 CR", "DR 5.00", "1,23.00", "--5",
                                  "5.00.00", "12,3456.00"])
def test_an_amount_in_another_form_is_refused_not_misread(text):
    with pytest.raises(ValueError):
        parse_amount(text)


@pytest.mark.parametrize("text,value", [("1.234,56", "1234.56"), ("-12,50", "-12.50"), ("12,5", "12.5"),
                                        ("(1.000,00)", "-1000.00"), ("€ 3,10", "3.10")])
def test_decimal_comma_amounts(text, value):
    assert parse_amount(text, decimal_comma=True) == Decimal(value)


@pytest.mark.parametrize("text", ["1,234.56", "1.23.4,5", "1e5"])
def test_decimal_comma_refuses_a_point_decimal(text):
    with pytest.raises(ValueError):
        parse_amount(text, decimal_comma=True)


@pytest.mark.parametrize("text,value", [("- $12.50", "-12.50"), ("+ $25.00", "25.00"), ("-$5.00", "-5.00"),
                                        ("$1,000.00", "1000.00"), ("1 000.50", "1000.50"), (".5", "0.5")])
def test_signs_and_currency_signs(text, value):
    assert parse_amount(text) == Decimal(value)


def test_a_comma_decimal_file_read_with_a_point_is_bad_rows_not_amounts_100_times_too_big(repo):
    drop(repo, "card.csv", "Date,Description,Amount\n12/01/2026,A,\"-12,50\"\n12/02/2026,B,-1.00\n")
    write_sources(repo, columns={"date": "Date", "amount": "Amount", "description": "Description"})
    r = run(repo, dry_run=True)
    assert r.report["new"] == 1 and "1250" not in r.added[OUT]
    assert any(a.startswith("BAD ROWS: data/inbox/card/card.csv: 1 row(s)") for a in r.report["alerts"])


def test_no_preset_lists_both_day_orders():
    from bookbot.connectors.csvfile import PRESETS

    for name, preset in PRESETS.items():
        formats = preset.get("date_format", [])
        assert not ({"%m/%d/%Y", "%d/%m/%Y"} <= set(formats)), name


def test_a_filter_column_that_is_gone_is_an_alert_not_zero_lines():
    text = PRESET_SAMPLES["paypal"][0].replace('"Status"', '"State"')
    batch = preset_batch("paypal", text)
    assert not batch.txns and batch.alerts == ["CSV COLUMNS: paypal-0.csv has no column 'Status'. Check `columns` "
                                               "and `skip_lines` of the step."]
    venmo = PRESET_SAMPLES["venmo"][0].replace(",ID,Datetime", ",Ref,Datetime").replace("ID,Datetime", "Ref,Datetime")
    batch = preset_batch("venmo", venmo, header_starts_with="Ref,Datetime")
    assert not batch.txns and batch.alerts == ["CSV COLUMNS: venmo-0.csv has no column 'ID'. Check `columns` and "
                                               "`skip_lines` of the step."]


def test_the_currency_column_of_the_file_wins_over_the_account_map():
    text = PRESET_SAMPLES["paypal"][0].replace('"USD","50.00","-1.75","48.25"', '"EUR","50.00","-1.75","48.25"')
    o = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "preset": "paypal",
                              "accounts": {"default": {"account": "Assets:Cash", "currency": "USD"}}})
    snap = Snapshot("csv", "card", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": "p.csv"}, "status": 200, "body": text}])
    assert [t.currency for t in CsvFile().normalize(snap, o).txns] == ["USD", "EUR"]
    # A file with no currency column: the currency of the account map.
    o = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "preset": "amex",
                              "accounts": {"default": {"account": "Assets:Cash", "currency": "CAD"}}})
    snap = Snapshot("csv", "card", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": "a.csv"}, "status": 200, "body": PRESET_SAMPLES["amex"][0]}])
    assert {t.currency for t in CsvFile().normalize(snap, o).txns} == {"CAD"}


def test_a_quoted_header_matches_header_starts_with():
    text = PRESET_SAMPLES["venmo"][0].replace(",ID,Datetime,Type,Status,", '"","ID","Datetime","Type","Status",')
    assert '"ID","Datetime"' in text
    batch = preset_batch("venmo", text)
    assert not batch.alerts and len(batch.txns) == 3


def test_pipeline_execute_says_the_true_number_of_waiting_lines(repo):
    """73 lines that no rule knows: the dry run, the run and its summary each say 73, and the lists stop at 50."""
    rows = "".join(f"12/{1 + n % 6:02d}/2026,UNKNOWN SHOP {n},-1.00,\n" for n in range(73))
    drop(repo, "card.csv", "Date,Description,Amount,Balance\n" + rows)
    dry = ops.run("pipeline.execute", {"root": str(repo), "only": ["card"]})
    assert dry["previews"][0]["waits"] == 73 and "73 lines wait for your decision" in dry["summary"]
    out = ops.run("pipeline.execute", {"root": str(repo), "only": ["card"], "dry_run": False})
    assert out["ok"], out
    assert out["waiting_total"] == 73 and len(out["needs_decision"]) == 50
    assert "73 waiting for a decision (review.list)" in out["summary"]
    assert ops.run("review.list", {"root": str(repo), "book": "home", "limit": 5})["total"] == 73
