"""The OFX connector: OFX 1 (SGML) and OFX 2 (XML) files, FITID ids, balances and the shared posting. No network.
Every file is written by the test, and all names, numbers and amounts are invented."""

import datetime as dt
from pathlib import Path

import pytest
import yaml

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.connectors import ConnectorError, Snapshot, check_options
from bookbot.connectors.ofx import Node, Ofx, ofx_amount, ofx_date, parse
from bookbot.connectors.run import load_step, run_step
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
OUT = "home/sync/ofx/2026.beancount"
OPENS = ["Liabilities:Card:Example USD", "Expenses:Uncategorized USD", "Income:Uncategorized USD"]

SGML = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS><DTSERVER>20261207120000<LANGUAGE>ENG</SONRS>
</SIGNONMSGSRSV1>
<CREDITCARDMSGSRSV1><CCSTMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<CCSTMTRS><CURDEF>USD<CCACCTFROM><ACCTID>4000000000009876</CCACCTFROM>
<BANKTRANLIST><DTSTART>20261201<DTEND>20261206
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261202120000.000[-5:EST]<DTUSER>20261201<TRNAMT>-42.10<FITID>F-1001
<NAME>CORNER MARKET #12<MEMO>CORNER MARKET #12</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261203<TRNAMT>-2.75<FITID>F-1002<NAME>TRANSIT FARE</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261203<TRNAMT>-2.75<FITID>F-1003<NAME>TRANSIT FARE</STMTTRN>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261205<TRNAMT>50.00<FITID>F-1004<NAME>PAYMENT &amp; THANKS<MEMO>ONLINE</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261205<TRNAMT>-3.00<FITID>F-1005<NAME>SNACK BAR</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL><BALAMT>-0.60<DTASOF>20261205180000</LEDGERBAL>
</CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1>
</OFX>
"""

XML = """<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<?OFX OFXHEADER="200" VERSION="220" SECURITY="NONE" OLDFILEUID="NONE" NEWFILEUID="NONE"?>
<OFX>
  <BANKMSGSRSV1>
    <STMTTRNRS>
      <TRNUID>1</TRNUID>
      <STATUS><CODE>0</CODE><SEVERITY>INFO</SEVERITY></STATUS>
      <STMTRS>
        <CURDEF>USD</CURDEF>
        <BANKACCTFROM><BANKID>000000000</BANKID><ACCTID>11112222</ACCTID><ACCTTYPE>CHECKING</ACCTTYPE></BANKACCTFROM>
        <BANKTRANLIST>
          <DTSTART>20261201</DTSTART><DTEND>20261206</DTEND>
          <STMTTRN>
            <TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20261204</DTPOSTED><TRNAMT>-60.00</TRNAMT><FITID>K-77</FITID>
            <PAYEE><NAME>CITY POWER</NAME></PAYEE><MEMO>BILL</MEMO>
          </STMTTRN>
          <STMTTRN>
            <TRNTYPE>CHECK</TRNTYPE><DTPOSTED>20261205</DTPOSTED><TRNAMT>-120.00</TRNAMT><FITID>K-78</FITID>
            <CHECKNUM>1042</CHECKNUM><NAME>CHECK 1042</NAME><MEMO></MEMO>
          </STMTTRN>
        </BANKTRANLIST>
        <LEDGERBAL><BALAMT>8175.35</BALAMT><DTASOF>20261206</DTASOF></LEDGERBAL>
      </STMTRS>
    </STMTTRNRS>
  </BANKMSGSRSV1>
</OFX>
"""


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def write_sources(root: Path, **options) -> None:
    base = {"files": ["data/inbox/ofx/*.ofx", "data/inbox/ofx/*.qfx"], "out": "home/sync/ofx/{year}.beancount",
            "accounts": {"card-9876": {"account": "Liabilities:Card:Example"},
                         "checking-2222": {"account": "Assets:Bank:Checking"}}}
    step = {"id": "ofx", "name": "OFX downloads", "connector": "ofx", "feeds": ["ofx-home"],
            "writes": ["home/sync/ofx/*.beancount"], "options": {**base, **options}}
    write(root / "sources.yaml", yaml.safe_dump({
        "pipeline": {"log": "log.beancount", "retry_wait": 0}, "steps": [step],
        "sources": [{"id": "ofx-home", "name": "OFX", "book": "home", "files": ["home/sync/ofx/*.beancount"]}]}))


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURES / "bookbot_repo", tmp_path / "repo")
    main = root / "home" / "main.beancount"
    write(main, read(main) + 'include "ledger/ofx-accounts.beancount"\ninclude "sync/ofx/*.beancount"\n')
    write(root / "home" / "ledger" / "ofx-accounts.beancount", "".join(f"2026-01-01 open {a}\n" for a in OPENS))
    write(root / ".gitignore", ".ingest/\n*.picklecache\n")
    write_sources(root)
    return root


def drop(root: Path, name: str, text: str) -> None:
    path = root / "data" / "inbox" / "ofx" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("cp1252"))


def run(root: Path, **kw):
    pipeline, step = load_step(root, "ofx")
    return run_step(root, pipeline, step, 14, now=NOW, **kw)


def posting(account: str, amount: str) -> str:
    return f"  {account:<40} {amount:>12} USD"


EXPECTED_CARD = f'''2026-12-02 ! "CORNER MARKET #12"
  import-id: "ofx:card-9876/F-1001"
  transacted: 2026-12-01
{posting("Liabilities:Card:Example", "-42.10")}
{posting("Expenses:Uncategorized", "42.10")}

2026-12-03 ! "TRANSIT FARE"
  import-id: "ofx:card-9876/F-1002"
{posting("Liabilities:Card:Example", "-2.75")}
{posting("Expenses:Uncategorized", "2.75")}

2026-12-03 ! "TRANSIT FARE"
  import-id: "ofx:card-9876/F-1003"
{posting("Liabilities:Card:Example", "-2.75")}
{posting("Expenses:Uncategorized", "2.75")}

2026-12-05 ! "PAYMENT & THANKS ONLINE"
  import-id: "ofx:card-9876/F-1004"
{posting("Liabilities:Card:Example", "50.00")}
{posting("Income:Uncategorized", "-50.00")}

2026-12-05 ! "SNACK BAR"
  import-id: "ofx:card-9876/F-1005"
{posting("Liabilities:Card:Example", "-3.00")}
{posting("Expenses:Uncategorized", "3.00")}

2026-12-05 balance Liabilities:Card:Example                       -47.60 USD
  import-id: "ofx-balance:card-9876/2026-12-05"
'''


def test_an_ofx_1_card_statement_gives_exactly_this_text(repo):
    drop(repo, "card.qfx", SGML)
    r = run(repo)
    text = read(repo / OUT)
    assert text.split("\n\n", 1)[1] == EXPECTED_CARD
    assert r.report["new"] == 5 and r.report["balances_ok"] == 1
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_an_ofx_2_bank_statement_and_a_second_download_give_no_duplicate(repo):
    drop(repo, "bank.ofx", XML)
    first = run(repo)
    text = read(repo / OUT)
    assert '"CITY POWER BILL"' in text and '"ofx:checking-2222/K-77"' in text and '"CHECK 1042"' in text
    # The book has 8355.35 at the start of the month: 8355.35 - 60.00 - 120.00 = 8175.35.
    assert "balance Assets:Bank:Checking" in text and first.report["balances_ok"] == 1
    drop(repo, "bank-again.ofx", XML.replace("<DTEND>20261206", "<DTEND>20261207"))
    again = run(repo)
    assert again.report.get("new", 0) == 0 and again.report["dupes"] == 2


def test_the_full_account_number_is_not_in_the_ledger(repo):
    drop(repo, "card.qfx", SGML)
    run(repo)
    assert "4000000000009876" not in read(repo / OUT)


def test_an_unknown_account_and_an_error_status_are_alerts(repo):
    write_sources(repo, accounts={})
    drop(repo, "card.qfx", SGML.replace("<CODE>0<SEVERITY>INFO</STATUS><DTSERVER>",
                                        "<CODE>2000<SEVERITY>ERROR<MESSAGE>General error</STATUS><DTSERVER>"))
    r = run(repo, dry_run=True)
    assert r.report.get("new", 0) == 0
    assert "NOT MAPPED: OFX account card-9876. Map it in the step options (accounts), or list it in ignore_accounts." \
        in r.report["alerts"]
    assert any(a.startswith("OFX: data/inbox/ofx/card.qfx: the bank says ERROR 2000 General error")
               for a in r.report["alerts"])


def test_an_investment_statement_and_a_file_that_is_not_ofx_are_alerts(repo):
    drop(repo, "invest.ofx", "<OFX><INVSTMTMSGSRSV1><INVSTMTTRNRS><INVSTMTRS><CURDEF>USD</INVSTMTRS>"
                             "</INVSTMTTRNRS></INVSTMTMSGSRSV1></OFX>")
    drop(repo, "notes.ofx", "just text")
    alerts = run(repo, dry_run=True).report["alerts"]
    assert any("investment statement" in a for a in alerts) and any("is not an OFX file" in a for a in alerts)


def test_a_repeated_fitid_is_one_line_and_a_reused_fitid_is_an_alert():
    opts = check_options("ofx", {"files": ["x"], "out": "x/{year}.beancount",
                                 "accounts": {"card-9876": {"account": "Liabilities:Card:Example"}}})
    body = SGML.replace("<FITID>F-1003", "<FITID>F-1002").replace(
        "</BANKTRANLIST>", "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261203<TRNAMT>-2.75<FITID>F-1002<NAME>TRANSIT FARE"
                           "</STMTTRN></BANKTRANLIST>")
    snap = Snapshot("ofx", "ofx", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": "a.qfx"}, "status": 200, "body": body}])
    batch = Ofx().normalize(snap, opts)
    ids = [t.import_id for t in batch.txns]
    assert ids.count("ofx:card-9876/F-1002") == 1 and "ofx:card-9876/F-1003" not in ids
    hashed = Ofx().normalize(snap, check_options("ofx", {**opts.model_dump(), "id": "hash"}))
    assert len(hashed.txns) == 6  # With `id: hash`, three equal fares stay three.


def test_the_parser_reads_both_forms_and_the_options_are_checked():
    sgml, xml = parse(SGML), parse(XML)
    assert [t.text("FITID") for t in sgml.all("STMTTRN")] == ["F-1001", "F-1002", "F-1003", "F-1004", "F-1005"]
    assert xml.get("OFX", "BANKMSGSRSV1", "STMTTRNRS", "STMTRS", "LEDGERBAL").text("BALAMT") == "8175.35"
    assert ofx_date("20261204120000.000[-5:EST]") == dt.date(2026, 12, 4)
    assert check_options("ofx", {"files": ["x"], "out": "x/{year}.beancount"}).account_digits == 4
    with pytest.raises(ConnectorError):
        check_options("ofx", {"files": ["x"], "out": "x/{year}.beancount", "id": "name"})


@pytest.mark.parametrize("text", ["NaN", "Infinity", "-inf", "sNaN", "1E+40", "abc"])
def test_an_amount_that_is_not_a_finite_number_is_refused(text):
    with pytest.raises(ValueError):
        ofx_amount(text)
    assert ofx_amount("1,50") == ofx_amount("1.50")


def ofx_batch(body: str):
    opts = check_options("ofx", {"files": ["x"], "out": "x/{year}.beancount",
                                 "accounts": {"checking-6789": {"account": "Assets:Bank:Checking"}}})
    snap = Snapshot("ofx", "ofx", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": "a.ofx"}, "status": 200, "body": body}])
    return Ofx().normalize(snap, opts)


def test_an_empty_leaf_does_not_hide_the_fields_after_it():
    """Review 0.5, L4: an empty <DTUSER> opened an aggregate, so TRNAMT and FITID after it were not read and the line
    was dropped."""
    head = ("OFXHEADER:100\nDATA:OFXSGML\n\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD<BANKACCTFROM>"
            "<ACCTID>123456789<ACCTTYPE>CHECKING</BANKACCTFROM><BANKTRANLIST>")
    tail = "</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"
    line = "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261203<DTUSER><TRNAMT>-5.00<FITID>F1<MEMO><NAME>SHOP</STMTTRN>"
    batch = ofx_batch(head + line + line.replace("F1", "F2") + tail)
    assert [(t.import_id, str(t.amount), t.narration) for t in batch.txns] == [
        ("ofx:checking-6789/F1", "-5.00", "SHOP"), ("ofx:checking-6789/F2", "-5.00", "SHOP")]
    assert not batch.alerts
    # OFX 2 writes an empty leaf with its end tag.
    xml = parse("<OFX><STMTTRN><MEMO></MEMO><TRNAMT>-1.00</TRNAMT><FITID>X</FITID></STMTTRN></OFX>")
    assert xml.all("STMTTRN")[0].text("FITID") == "X"


def test_deep_nesting_is_refused_with_a_clear_alert():
    """Review 0.5, L4: about 1000 nested empty tags raised RecursionError, which the step did not catch."""
    with pytest.raises(ValueError, match="nested more than"):
        parse("<OFX>" + "<A>" * 5000)
    batch = ofx_batch("<OFX>" + "<A>" * 5000)
    assert batch.alerts == ["OFX: a.ofx is not an OFX file (nested more than 64 deep). It was not read."]
    # A tree deeper than the stack of Python is walked with no recursion.
    root = node = Node("ROOT")
    for _ in range(5000):
        node.children.append(Node("A"))
        node = node.children[0]
    node.children.append(Node("STMTTRN"))
    assert len(root.all("STMTTRN")) == 1
