"""No import loses a line in silence: wrong quote marks, files that no step reads, dates far ahead, odd line ends in the
ledger, and import-ids that never change. No network. Every name, account and amount is invented."""

import csv
import datetime as dt
import hashlib
import io
import itertools
import json
import random
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml
from beancount import loader

from bookbot import connectors, export, ops, view
from bookbot.catalog import load_operations
from bookbot.connectors import Snapshot, check_options, clean_text, csvfile, ofx, peek, qif
from bookbot.connectors.csvfile import CsvFile
from bookbot.connectors.identity import identity_text, line_id
from bookbot.connectors.ofx import Ofx
from bookbot.connectors.qif import Qif
from bookbot.connectors.run import load_step, run_step
from bookbot.edit import core
from bookbot.ops import OpError
from bookbot.periods.ops import file_lines

NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
CSV = {"connector": "csv", "options": {"columns": {"date": "Date", "amount": "Amount", "description": "Desc"},
                                       "date_format": "%m/%d/%Y"}}
ACCOUNTS = ["Assets:Bank:Checking", "Assets:Bank:Savings", "Expenses:Uncategorized", "Income:Uncategorized",
            "Expenses:Groceries"]


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


def step(sid: str, files: list[str], account: str = "Assets:Bank:Checking", key: str = "default", **more) -> dict:
    base = {**CSV, **{k: v for k, v in more.items() if k != "options"}}
    options = {} if "connector" in more else dict(base["options"])
    options |= {"files": files, "out": f"books/imports/{sid}-{{year}}.beancount",
                "accounts": {key: {"account": account}}, **more.get("options", {})}
    return {"id": sid, **base, "options": options, "schedule": "manual", "feeds": ["bank"],
            "writes": ["books/imports/*.beancount"]}


def sources(root: Path, *steps: dict) -> None:
    write(root / "sources.yaml", yaml.safe_dump({
        "pipeline": {"retry_wait": 0}, "steps": list(steps),
        "sources": [{"id": "bank", "name": "Bank", "book": "home", "files": ["books/imports/*.beancount"]}]}))


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = tmp_path / "repo"
    write(root / "books.yaml", "books:\n  home: {entity: Home, main: books/main.beancount, ledger_dir: books}\n")
    write(root / "books/main.beancount", 'option "operating_currency" "USD"\n' + "".join(
        f"2020-01-01 open {a} USD\n" for a in ACCOUNTS) + 'include "20*.beancount"\ninclude "imports/*.beancount"\n')
    write(root / "books/2026.beancount", '2026-01-02 * "Opening shop"\n  Expenses:Groceries  1.00 USD\n'
                                         "  Assets:Bank:Checking  -1.00 USD\n")
    write(root / "books/imports/empty.beancount", "; So that the include finds a file.\n")
    sources(root, step("bank", ["inbox/bank/*.csv"]))
    return root


def run(root: Path, sid: str = "bank", now: dt.datetime = NOW, **kw):
    pipeline, s = load_step(root, sid)
    return run_step(root, pipeline, s, 14, now=now, **kw)


def alerts(result, start: str) -> list[str]:
    return [a for a in result.report["alerts"] if a.startswith(start)]


def batch(cls, name: str, text: str, **options):
    opts = check_options(name, {"files": ["x"], "out": "x/{year}.beancount", **options})
    snap = Snapshot(name, "s", NOW.isoformat(), "2026-11-23", 14,
                    [{"what": "file", "params": {"name": "f"}, "status": 200, "body": text}])
    return cls().normalize(snap, opts)


# CSV QUOTE


HEAD = "Date,Desc,Amount,Memo\n"
CSV_OPTIONS = CSV["options"]
CASH = {"default": {"account": "Assets:Cash"}}
BROKEN = {  # (text, the line where the text with the wrong mark starts)
    "a stray quote takes the rows after it": (
        HEAD + '12/01/2026,SHOP,1.00,\n12/02/2026,"JOES,2.00,\n12/03/2026,SECRET SHOP,3.00,\n12/04/2026,X,4.00,\n', 3),
    "a later quote closes it": (
        HEAD + '12/01/2026,"JOES,1.00,\n12/02/2026,SECRET SHOP",2.00,\n12/03/2026,X,3.00,\n', 2),
    "a later quoted cell closes it": (
        HEAD + '12/01/2026,"JOES,1.00,\n12/02/2026,"SECRET SHOP",2.00,\n12/03/2026,X,3.00,\n', 2),
    "the last cell is never closed": (HEAD + '12/01/2026,A,1.00,\n12/02/2026,SECRET SHOP,2.00,"memo\n', 3),
    "two stray quotes make a pair": (
        HEAD + '12/01/2026,"SECRET SHOP,1.00,\n"12/02/2026,B,2.00,\n', 2),
    "the header has the quote": ('Date,Desc,Amount,"Memo\n12/01/2026,SECRET SHOP,1.00,x\n12/02/2026,B,2.00,"y"\n', 1),
    "the header is never closed": (
        'Date,Amount,"Desc,Memo\n12/01/2026,1.00,SECRET SHOP,\n12/02/2026,2.00,JOES,\n', 1),
    "the first cell of the header is never closed": (
        '"Date,Amount,Desc,Memo\n12/01/2026,1.00,SECRET SHOP,\n12/02/2026,2.00,JOES,\n', 1),
    "the header and the first row are one, with each mark in place": (
        '"Date","Amount","Desc","Memo""\n12/01/2026","1.00","SECRET SHOP","JOES"\n', 1),
    "two cells become one, and the amount is the next cell": (
        'Date,Desc,Amount,Balance\n12/01/2026,"SECRET SHOP,"1.00",99.00\n', 2),
    "the same with a delimiter at the end of the row": (
        'Date,Desc,Amount,Balance\n12/01/2026,JOES,4.00,500.00,\n12/02/2026,"SECRET SHOP,"53.00,447.00,\n', 3),
    "a lost mark before a comma": (HEAD + '12/01/2026,SECRET, Shop",1.00\n', 2),
    "a lost mark in a text of two lines": (HEAD + '12/01/2026,SECRET\nShop",1.00,JOES\n', 3),
    "a doubled mark that cuts a number": (
        'Date,Desc,Amount,Memo\n12/01/2026,SECRET SHOP,""1,234.50"\n', 2),
    "a pair joins two rows, and the second has the quote at its end": (
        'Desc,Amount,Date\n"Joe, Inc",25.02,"11/28/2026\nSECRET SHOP,91.03,12/01/2026"\nX,41.05,12/02/2026\n', 2),
    "a text with a comma in marks after a space": (HEAD + '12/01/2026, "SECRET, Inc", 1.00,\n', 2),
    "a short row with another amount when its quote marks are taken out": (
        'Date,Desc,Amount,Balance\n12/01/2026,X,5.00,94.00\n12/02/2026,"SECRET SHOP,1.00",99.00\n', 3),
    "the same in a row of several lines": (
        'Date,Desc,Amount,Memo,Balance\n12/01/2026,"X,1.00,SECRET\nSHOP",99.00\n12/02/2026,B,2.00,,97.00\n', 2),
    "a row of several lines with a cell that has no column": (
        'Date,Desc,Amount\n12/01/2026,"SECRET\nSHOP",1.00,x\n12/02/2026,JOES,2.00\n', 2),
    "a row with a cell that has no column, and a text after a quoted part": (
        'Date,Desc,Amount\n12/01/2026,JOES,2.00\n12/02/2026,""1,"234.50",5.00\n', 3),
    "a pair of quote marks cuts a number in two cells": (
        '"Date","Desc","Amount"\n"12/01/2026","JOES","2.00"\n"12/02/2026","SECRET 1","234.50","5.00"\n', 3),
    "a cell over the limit of the csv module": (HEAD + '12/01/2026,A,1.00,\n12/02/2026,"' + "SECRET SHOP " * 12000, 3),
}


@pytest.mark.parametrize("case", BROKEN)
def test_a_wrong_quote_mark_refuses_the_file_and_names_its_line(repo, case):
    text, line = BROKEN[case]
    write(repo / "inbox/bank/broken.csv", text)
    write(repo / "inbox/bank/good.csv", HEAD + "11/30/2026,GOOD SHOP,7.00,\n")
    r = run(repo)
    (alert,) = alerts(r, "CSV QUOTE:")
    assert alert.startswith("CSV QUOTE: inbox/bank/broken.csv: ") and f"line {line} " in alert and "SECRET" not in alert
    assert alert.endswith("No line of this file was imported.")
    assert r.report["new"] == 1  # The other file.
    ledger = (repo / "books/imports/bank-2026.beancount").read_text(encoding="utf-8")
    assert "GOOD SHOP" in ledger and "SECRET" not in ledger and "JOES" not in ledger
    # connectors.peek says the same, with no cell of the file.
    out = ops.run("connectors.peek", {"root": str(repo), "path": "inbox/bank/broken.csv"})
    (note,) = [n for n in out["files"][0]["notes"] if n.startswith("CSV QUOTE:")]
    assert f"line {line} " in note and "SECRET" not in json.dumps(out) and "JOES" not in json.dumps(out)


D3, D4 = "Date,Desc,Amount\n", "Date,Desc,Amount,Balance\n"
PAY = "Date,Name,Status,Net,Transaction ID,Type,Currency,Note"
PAYPAL_ROWS = {n: f"12/0{n}/2026,Joe,Completed,-{n}.00,T{n},Payment,USD," for n in range(1, 10)}
# The width table of docs/connectors/csv.md. (text, what it gives): a refusal is (reason, line); else the amounts that
# are imported, the rows in BAD ROWS, and the rows left out in silence.
WIDTH = {
    # T1: more cells than the rows of the file have, filled or empty.
    "T1 an amount with a comma and no marks": (
        D3 + "12/01/2026,SHOP,5.00\n12/02/2026,HOTEL,1,418.77\n12/03/2026,SHOP,6.00\n", ("cells", 3)),
    "T1 the same in the first row": (D3 + "12/02/2026,HOTEL,1,418.77\n" + "12/03/2026,A,1.00\n", ("cells", 2)),
    "T1 the same, and the cell too many is empty": (
        HEAD + "12/01/2026,SHOP,5.00,\n12/02/2026,HOTEL,1,418.77,\n12/03/2026,A,1.00,x\n", ("cells", 3)),
    "T1 a number cut in two right cells": (
        '"Date","Desc","Amount"\n"12/01/2026","SHOP","2.00"\n"12/02/2026","1","234.50","5.00"\n', ("cells", 3)),
    "T1 a mark moved by one place": (
        D3 + '12/01/2026,SHOP,"2.00"\n12/02/2026,HOTEL,1,"003.99"\n', ("cells", 3)),
    "T1 a text with a comma and a number": (
        D4 + "12/01/2026,SHOP,4.00,99.00\n12/02/2026,ELM ST, 12, 53.00,87.00\n12/03/2026,SHOP,4.00,83.00\n",
        ("cells", 3)),
    "T1 a space before and after the marks": (
        D4 + '12/01/2026, "SHOP" , 4.00 , 99.00\n12/02/2026, "Joe, 5, Inc" , 12.00 , 87.00\n', ("cells", 3)),
    "T1 one plain long row does not hide another": (
        D3 + '12/01/2026,SHOP,5.00,x\n12/02/2026,""1,"234.50",5.00\n12/03/2026,A,1.00\n12/04/2026,A,1.00\n',
        ("cells", 2)),
    "T1 a row of several lines": (
        D3 + '12/01/2026,"A\nB",1.00,x\n12/02/2026,C,2.00\n', ("cells", 2)),
    "T1 wider than rows that all end with a delimiter": (
        D4 + "12/01/2026,A,4.00,500.00,\n12/02/2026,HOTEL,1,418.77,9.00,\n12/03/2026,B,1.00,8.00,\n", ("cells", 3)),
    "T1 half of the rows are not most rows": (D3 + "12/01/2026,A,1.00,x\n12/02/2026,B,2.00\n", ("cells", 2)),
    "T1 a left-out row with one empty cell too many": (
        f"{PAY}\n{PAYPAL_ROWS[1]}\n12/02/2026,Shop, Inc,Completed,-22.00,T2,Payment,USD,\n{PAYPAL_ROWS[3]}\n",
        ("cells", 3)),
    "T1 the same with marks in place": (
        f'{PAY}\n{PAYPAL_ROWS[1]}\n12/02/2026,"Shop"," Inc",Completed,-22.00,T2,Payment,USD,\n{PAYPAL_ROWS[3]}\n',
        ("cells", 3)),
    # T2: up to the width of the file. The header can be narrower than its rows.
    "T2 a delimiter at the end of each row": (
        D3 + "12/01/2026,A,1.00,\n12/02/2026,B,2.00,\n", (["1.00", "2.00"], 0, 0)),
    "T2 a delimiter at the end of the only row": (D3 + "12/01/2026,A,1.00,\n", (["1.00"], 0, 0)),
    "T2 most rows have a cell that no column names": (
        D3 + "12/01/2026,A,1.00,x\n12/02/2026,B,2.00,y\n12/03/2026,C,3.00\n", (["1.00", "2.00", "3.00"], 0, 0)),
    "T2 the same with texts of two lines": (
        D3 + '12/01/2026,"A\nB",1.00,x\n12/02/2026,"C\nD",2.00,y\n12/03/2026,"E\nF",3.00,z\n',
        (["1.00", "2.00", "3.00"], 0, 0)),
    "T2 a header with a delimiter at its end, and rows without": (
        "Date,Desc,Amount,\n12/01/2026,A,1.00\n12/02/2026,B,2.00\n", (["1.00", "2.00"], 0, 0)),
    "T1 a header with a delimiter at its end, rows without, and one wider row": (
        "Date,Desc,Amount,\n12/01/2026,A,1.00\n12/02/2026,HOTEL,1,418.77\n12/03/2026,B,2.00\n", ("cells", 3)),
    "T1 the same, and the wider row is left out by a filter": (
        f"{PAY},\n{PAYPAL_ROWS[1]}\n12/02/2026,Shop, Inc,Completed,-22.00,T2,Payment,USD,a\n{PAYPAL_ROWS[3]}\n",
        ("cells", 3)),
    "T2 an amount with a comma in marks": (
        D3 + '12/01/2026,SHOP,5.00\n12/02/2026,HOTEL,"1,418.77"\n', (["5.00", "1418.77"], 0, 0)),
    "T2 most rows are too wide: the second limit of the docs": (
        D3 + "12/02/2026,HOTEL,1,418.77\n", (["1"], 0, 0)),
    "T2 a row that leaves out its last cell: the third limit of the docs": (
        "Date,Desc,Amount,Memo\n12/01/2026,SHOP,5.00\n12/02/2026,HOTEL,1,418.77\n", (["5.00", "1"], 0, 0)),
    "T2 marks in place by chance: the first limit of the docs": (
        'Date,Desc,Amount,Memo\n12/01/2026,SHOP,5.00,\n12/02/2026,HOTEL,"1",418.77\n', (["5.00", "1"], 0, 0)),
    "T2 blank lines are no rows": (
        D3 + "\n\n\n12/01/2026,A,1.00,\n\n\n", (["1.00"], 0, 0)),
    # T3: fewer cells than the header, without its empty names at the end.
    "T3 two amounts": (D4 + '12/01/2026,"SHOP,1.00",99.00\n', ("amount", 2)),
    "T3 two amounts, and the header ends with a delimiter": (
        "Date,Desc,Amount,Balance,\n" + '12/01/2026,"SHOP,1.00",99.00\n', ("amount", 2)),
    "T3 one amount": (D4 + '12/01/2026,"Joe\'s Garage, Inc",12.50\n12/02/2026,HOTEL,"1,418.77"\n',
                      (["12.50", "1418.77"], 0, 0)),
    # T4: a line inside a quoted text that reads as a row.
    "T4 two rows joined": (
        D4 + '12/01/2026,A,4.00,500.00\n12/02/2026,"SHOP,53.00,447.00\n12/03/2026,JOES",2.00,445.00\n', ("row", 3)),
    "T4 two rows joined, and all rows end with a delimiter": (
        D4 + '12/01/2026,A,4.00,500.00,\n12/02/2026,"SHOP,53.00,447.00,\n12/03/2026,JOES",2.00,445.00,\n', ("row", 3)),
    "T4 two rows joined, and the header ends with a delimiter": (
        'Date,Desc,Amount,Balance,\n12/01/2026,A,4.00,500.00\n12/02/2026,"SHOP,53.00,447.00\n'
        '12/03/2026,JOES",2.00,445.00\n', ("row", 3)),
    "T3 two amounts, and the header has an empty last name over a text": (
        'Date,Desc,Type,Amount,Memo,\n12/01/2026,"A, B, 1.00, x, y",T,9.00\n', ("amount", 2)),
    "T4 two short rows joined": (
        'Date,Desc,Amount,Balance,Memo\n12/01/2026,A,4.00,500.00\n12/02/2026,"SHOP,53.00,447.00\n'
        '12/03/2026,JOES",2.00,445.00\n', ("amount", 3)),
    "T4 a memo with a date and fewer cells": (
        D4 + '12/01/2026,A,4.00,"see\n12/03/2026, too"\n', (["4.00"], 0, 0)),
    "T4 a memo before the date": (
        "Desc,Date,Amount\n" + '"two\nlines",12/01/2026,1.00\n', (["1.00"], 0, 0)),
    # T5: left out by a filter (here: a Status that is not Completed).
    "T5 a pending row": (
        PAY + "\n" + PAYPAL_ROWS[1] + "\n12/02/2026,Joe,Pending,-22.00,T2,Payment,USD,\n", (["1.00"], 0, 1)),
    "T5 a pending row, and all rows end with a delimiter": (
        PAY + "\n" + PAYPAL_ROWS[1] + ",\n12/02/2026,Joe,Pending,-22.00,T2,Payment,USD,,\n", (["1.00"], 0, 1)),
    "T5 a pending row, and the header ends with a delimiter": (
        PAY + ",\n" + PAYPAL_ROWS[1] + "\n12/02/2026,Joe,Pending,-22.00,T2,Payment,USD,\n", (["1.00"], 0, 1)),
    "T5 cells missing": (PAY + "\n" + PAYPAL_ROWS[1] + "\n12/02/2026,Joe,Comp\n", (["1.00"], 1, 0)),
    "T5 a mark in the cell of the filter": (
        PAY + "\n" + PAYPAL_ROWS[1] + '\n12/02/2026,Joe,Comple"ted,-22.00,T2,Payment,USD,\n', (["1.00"], 1, 0)),
}


def _width_options(text: str) -> dict:
    return {"preset": "paypal", "skip_when": {}} if "Transaction ID" in text else CSV_OPTIONS


@pytest.mark.parametrize("case", WIDTH)
def test_the_width_table(case):
    """Each rule with the inputs that it is for, and next to them the nearest right file, which is imported."""
    text, want = WIDTH[case]
    got = batch(CsvFile, "csv", text, **_width_options(text), accounts=CASH)
    notes = [n for n in peek._csv(text).notes if n.startswith("CSV QUOTE")]
    if isinstance(want[0], str):
        words = csvfile.WHY[want[0]].format(line=want[1])
        (alert,) = got.alerts
        assert alert.startswith(f"CSV QUOTE: f: {words}") and got.txns == [], alert
        assert len(notes) == 1 and (words in notes[0] or want[0] == "amount"), notes  # peek may not know the amount.
        return
    amounts, bad, left_out = want
    assert [str(abs(t.amount)) for t in got.txns] == amounts and notes == [], (got.alerts, notes)
    assert len(got.alerts) == (bad > 0) and _named(got) == bad and got.counts.get("left_out", 0) == left_out, got.alerts


LEAKS = {  # A header record that goes over several lines: names may come out only from before the first line end.
    "a moved mark": (
        '"Date","Amount","Desc","Memo""\n12/01/2026","1.00","SECRET SHOP","JOES"\n"12/02/2026","2.00","B","C"\n'),
    "a header cell of two lines before it": (
        '"Date","Amount","Desc\nof it","Memo""\n12/01/2026","1.00","SECRET SHOP","JOES"\n'
        '"12/02/2026","2.00","B","C"\n'),
    "the same, never closed": (
        '"Date","Amount","Desc\nof it","Memo\n12/01/2026,1.00,SECRET SHOP,JOES\n12/02/2026,2.00,SECRET INN,JOES\n'),
    "the same, a mark out of place": (
        '"Date","Amount","Desc\nof it",Memo,"Note\n12/01/2026,1.00,SECRET SHOP,"JOES"\n'
        '12/02/2026,2.00,SECRET INN,JOES\n'),
    "a date that bookbot does not read": (
        '"Date","Description","Amount","Category\n""16 May 2026","SECRET CLINIC","5.00","JOES"\n'
        '"17 May 2026","x","6.00","Food"\n'),
    "no date in the joined row": (
        '"Date","Amount","Desc","Memo""\nx","1.00","SECRET SHOP","JOES"\n"12/02/2026","2.00","B","C"\n'),
    "ISO days, and another wrong mark below": (
        '"date","amount","name","account""\n2026-12-01","1.00","SECRET SHOP","JOES"\n"2026-12-02","2.00","x"y",C"\n'),
    "chase-card": (
        '"Transaction Date","Post Date","Description\n(x)","Category","Type","Amount","Memo""\n'
        '12/01/2026","12/02/2026","SECRET SHOP","Food","Sale","-1.00","JOES"\n'
        '"12/01/2026","12/02/2026","B","Food","Sale","-1.00",""\n'),
}


@pytest.mark.parametrize("case", LEAKS)
def test_peek_never_shows_a_cell_of_a_row_that_was_joined_to_the_header(case):
    facts = peek._csv(LEAKS[case]).file("inbox/a.csv")
    shown = facts.model_dump_json()
    assert "SECRET" not in shown and "JOES" not in shown and "CLINIC" not in shown
    assert set(facts.columns) <= {"Date", "Amount", "Description", "date", "amount", "name", "Transaction Date",
                                  "Post Date", "Desc"}


def test_peek_still_shows_a_header_of_one_line_and_the_start_of_one_of_two():
    assert peek._csv('"Date","Desc","Amount"\n"12/01/2026","A","1.00"\n').columns == ["Date", "Desc", "Amount"]
    two = peek._csv('Date,Desc,Amount,"Memo\n(yours)",Note\n12/01/2026,A,1.00,x,y\n')
    assert two.columns == ["Date", "Desc", "Amount"]


def test_peek_counts_damaged_rows_as_the_import_names_them():
    """T5: a left-out row that lacks cells or has a mark in the cell of the filter is a bad row in both."""
    good = [PAYPAL_ROWS[1], PAYPAL_ROWS[3], "12/05/2026,Joe,Pending,-9.00,T5,Payment,USD,"]
    text = "\n".join([PAY, *good, "12/02/2026,Joe,Comp", '12/04/2026,Joe,Comple"ted,-22.00,T2,Payment,USD,']) + "\n"
    facts = peek._csv(text)
    assert facts.presets == ["paypal"] and [n for n in facts.notes if n.startswith("2 row(s)")], facts.notes


ADVICE = {  # (text, words of the reason, the text after the advice was followed, the amounts of the bank)
    "a short row: add its missing delimiters": (
        'Date,Desc,Amount,Memo\n12/01/2026,"ELM ST 12, 5.00",86.01\n', "add the delimiters that are missing at its end",
        'Date,Desc,Amount,Memo\n12/01/2026,"ELM ST 12, 5.00",86.01,\n', ["86.01"]),
    "a list in a memo: put it on one line": (
        HEAD + '12/02/2026,"B, Inc",5.00,"Invoice list:\n12/01/2026,SHOP,40.00,paid"\n', "put it on one line",
        HEAD + '12/02/2026,"B, Inc",5.00,"Invoice list: 12/01/2026,SHOP,40.00,paid"\n', ["5.00"]),
    "a mark out of place: write the line again": (
        'Date,Desc,Amount,Balance\n12/01/2026,"SHOP, Inc,"53.00,447.00,\n', "write that line again",
        'Date,Desc,Amount,Balance\n12/01/2026,"SHOP, Inc",53.00,447.00\n', ["53.00"]),
    "a lost mark: write the line again": (
        'Date,Desc,Amount,Memo\n12/01/2026,SHOP,""1,234.50"\n', "write that line again",
        'Date,Desc,Amount,Memo\n12/01/2026,SHOP,"1,234.50",\n', ["1234.50"]),
    "an amount with a comma and no marks: put it in quote marks": (
        HEAD + "12/01/2026,SHOP,5.00,\n12/02/2026,HOTEL,1,418.77,\n",
        "put each text or amount that has a delimiter in it",
        HEAD + '12/01/2026,SHOP,5.00,\n12/02/2026,HOTEL,"1,418.77",\n', ["5.00", "1418.77"]),
    "a text with a comma and no marks: put it in quote marks": (
        HEAD + "12/01/2026,SHOP,5.00,\n12/02/2026,ELM ST, 12, 53.00,\n", "with as many cells as the others",
        HEAD + '12/01/2026,SHOP,5.00,\n12/02/2026,"ELM ST, 12",53.00,\n', ["5.00", "53.00"]),
}


@pytest.mark.parametrize("case", ADVICE)
def test_the_advice_of_a_refusal_is_true_and_gives_the_amount_of_the_bank(case):
    """The alert told the person to take the quote mark out: that imported 5.00 for 86.01, with no alert."""
    text, words, after, amounts = ADVICE[case]
    (alert,) = batch(CsvFile, "csv", text, **CSV_OPTIONS, accounts=CASH).alerts
    note = next(n for n in peek._csv(text).notes if n.startswith("CSV QUOTE"))
    for said in (alert, note):
        assert words in said and not re.search(r"take (the|a|its) (quote )?marks? |out of a copy", said), said
    got = batch(CsvFile, "csv", after, **CSV_OPTIONS, accounts=CASH)
    assert [str(t.amount) for t in got.txns] == amounts and got.alerts == []


MEMOS = [
    HEAD + '12/01/2026,A,1.00,"line one\nline two, with a comma\n\nline four"\n12/02/2026,B,2.00,\n',
    'Desc,Date,Amount\n"two\nlines",12/01/2026,1.00\nB,12/02/2026,2.00\n',
    HEAD + '12/01/2026,"He said ""go"", then\nleft",1.00,\r\n12/02/2026,"B, Inc",2.00,x\r\n',
    HEAD + '12/01/2026,5 " pipe,1.00,\n12/02/2026,Joe "The Man" Smith,2.00,\n',  # A quote inside a cell is text.
    HEAD + '12/01/2026,"Joe" Smith,1.00,x\n12/02/2026,""Big"" Lee,2.00,"y" z\n',  # No delimiter can have moved.
    HEAD + '12/01/2026,A,1.00\n12/02/2026,"B, Inc",2.00\n',  # Short rows: no memo cell at all.
    'Date, Desc, Amount, Memo\n12/01/2026, "A", 1.00, "x"\n12/02/2026, "B" , 2.00,\t"y"\n',  # A space after each comma.
]


@pytest.mark.parametrize("n", range(len(MEMOS)))
def test_a_real_memo_of_several_lines_and_a_quote_in_a_cell_still_import(repo, n):
    write(repo / "inbox/bank/memo.csv", MEMOS[n])
    r = run(repo)
    assert r.report["new"] == 2 and not r.report["alerts"], r.report
    assert run(repo).report.get("new", 0) == 0
    notes = ops.run("connectors.peek", {"root": str(repo), "path": "inbox/bank/memo.csv"})["files"][0]["notes"]
    assert not [x for x in notes if "QUOTE" in x]


def test_a_text_in_marks_after_a_space_keeps_its_text_and_its_id_of_0_6_0():
    (line,) = batch(CsvFile, "csv", 'Date, Desc, Amount\n12/01/2026, "SHOP", 5.00\n', **CSV_OPTIONS, accounts=CASH).txns
    assert (line.narration, line.import_id) == ('"SHOP"', "csv:default/sha256:83619720e47836a4")  # Made with 0.6.0.


ROCKET = ("Date,Original Date,Account Type,Account Name,Account Number,Institution Name,Name,Custom Name,Amount,"
          "Description,Category,Note,Ignored From,Tax Deductible\n")
WELL_FORMED = {  # (options, text, amounts): right by the rules of CSV, so each row is imported.
    "a comma and a memo of two lines": ({}, (
        'Date,Amount,Desc,Memo,Balance\n12/01/2026,-20.00,"ACME, Inc","Order 12\nThank you",100.00\n'
        "12/02/2026,-5.00,SHOP,,95.00\n"), ["-20.00", "-5.00"]),
    "the same with every cell in quotes": ({}, (
        '"Date","Amount","Desc","Memo","Balance"\n"12/01/2026","-20.00","ACME, Inc","Order 12\nThank you","100.00"\n'
        '"12/02/2026","-5.00","SHOP","","95.00"\n'), ["-20.00", "-5.00"]),
    "a comma in the first line of a memo": ({}, (
        'Date,Amount,Desc,Memo,Status\n12/01/2026,-12.50,Joe,"Oil change, filter\nand new tires",Cleared\n'),
        ["-12.50"]),
    "rocket-money": ({"preset": "rocket-money", "account": "My Bank - Checking"}, ROCKET + (
        '2026-12-01,2026-12-01,Cash,Checking,1234,My Bank,Corner Garage,,84.00,"CORNER GARAGE, SPRINGFIELD",Auto,'
        '"Oil change, filter\nand new tires",,\n'
        "2026-12-02,2026-12-02,Cash,Checking,1234,My Bank,Bean Cart,,4.00,BEAN CART,Dining,,,\n"), ["-84.00", "-4.00"]),
    "the empty last cell is left out": ({}, (
        'Date,Amount,Desc,Memo\n12/01/2026,-12.50,"Joe\'s Garage, Inc"\n12/01/2026,-13.50,"Bob ""Big"", Inc"\n'),
        ["-12.50", "-13.50"]),
    "a short row whose amount has a comma": ({"preset": "amex"}, (
        'Date,Description,Amount,Category\n12/01/2026,COFFEE,4.00,Food\n12/02/2026,HOTEL,"1,418.77"\n'
        '12/02/2026,"OAK ST, LLC","$1,418.77"\n'), ["-4.00", "-1418.77", "-1418.77"]),
    "a short row with a number in a text": ({}, 'Date,Desc,Amount,Memo\n12/01/2026,"ORDER, REF, 12",5.00\n', ["5.00"]),
    "a delimiter at the end of the only row": ({}, (
        '"Date","Desc","Amount","Balance"\n"12/01/2026","101","250.00","99.00",""\n'), ["250.00"]),
    "a memo before the date": ({}, 'Id,Desc,Date,Amount\n7,"a, b, c\nd, e",12/01/2026,5.00\n', ["5.00"]),
    "a date in a memo that is no row": ({}, (
        'Date,Desc,Amount,Memo\n12/01/2026,A,5.00,"see\n12/02/2026, too"\n'), ["5.00"]),
    "a header cell of two lines": ({}, 'Date,Desc,Amount,"Memo\n(yours)"\n12/01/2026,A,5.00,x\n', ["5.00"]),
}


@pytest.mark.parametrize("case", WELL_FORMED)
def test_a_file_that_is_right_by_the_rules_of_csv_is_imported(case):
    options, text, amounts = WELL_FORMED[case]
    key = options.get("account", "default")
    got = batch(CsvFile, "csv", text, **({"preset": options["preset"]} if "preset" in options else CSV_OPTIONS),
                accounts={key: {"account": "Assets:Cash"}})
    assert [str(t.amount) for t in got.txns] == amounts and got.alerts == []
    assert not [n for n in peek._csv(text).notes if "QUOTE" in n]


@pytest.mark.parametrize("preset, header", [
    ("citi", 'Status,Date,"Description,Debit,Credit'), ("citi", '"Status,Date,Description,Debit,Credit'),
    ("citi", 'Status,"Date,Description,Debit,Credit'), ("citi", 'Status,Date,Description,Debit,"Credit'),
    ("citi", 'Status,Date",Description,Debit,Credit'),
    ("bofa", 'A title\nDate",Description,Amount,Running Bal.'), ("bofa", 'A title\n"Date,"Description","Amount","x"')])
def test_a_wrong_quote_mark_in_the_header_is_a_quote_problem_and_not_a_missing_column(preset, header):
    got = batch(CsvFile, "csv", header + "\nCleared,12/01/2026,SHOP,5.00,\nCleared,12/02/2026,SHOP,6.00,\n",
                preset=preset, accounts=CASH)
    (alert,) = got.alerts
    assert alert.startswith("CSV QUOTE: f: ") and f"line {1 + header.count(chr(10))} " in alert and got.txns == []


OWN_COLUMNS = {  # Steps with columns of their own: together, each column and filter that a step can use.
    "one amount": {"columns": {
        "date": "Day", "amount": "Sum", "direction": "Way", "description": ["Text", "More"], "payee": ["Who"],
        "id": "Ref", "account": ["Bank", "Card"], "currency": "Money", "balance": "Left", "category": "Kind",
        "pending": "State"}, "only_when": {"Done": ["yes"]}, "skip_when": {"Void": ["x"]}},
    "two amounts": {"columns": {"date": "Day", "debit": "Out", "credit": "In", "payee": "Who"}},
    "a header after a title": {"columns": {"date": "Day", "amount": "Sum", "description": "Text", "balance": "Left"},
                               "header_starts_with": "Day,Text"},
}


def _header_case(kind: str) -> tuple[csvfile.Options, list[str], Callable[[list[str]], str]]:
    """(options, the names of the columns and filters of the step, what makes the file from the names that it shows). A
    column that the step does not use is at each end, where the file can have one."""
    if kind in csvfile.PRESETS:
        opts, names = _fuzz_options(kind)
    else:
        opts = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "date_format": "%m/%d/%Y",
                                     "accounts": {k: {"account": "Assets:Cash"} for k in ("default", "Acct - Acct")},
                                     **OWN_COLUMNS[kind]})
        cols = opts.columns
        names = [n for n in (cols.date, *cols.description, *cols.payee, cols.amount, cols.debit, cols.credit,
                             cols.direction, cols.id, *cols.account, cols.currency, cols.balance, cols.category,
                             cols.pending, *opts.only_when, *opts.skip_when) if n]
    cols, rows = opts.columns, ""
    title = "A title\n" * bool(opts.header_starts_with)
    left, right = ["Left end"] * (not opts.header and not title), ["Right end"] * (not opts.header)
    for i in (1, 2):
        day = dt.date(2026, 12, i).strftime(opts.date_format[0])
        cell = {n: f"SHOP {i}" for n in names} | dict.fromkeys(opts.skip_when, "no")
        cell |= dict.fromkeys(cols.account, "Acct") | {k: v[0] for k, v in opts.only_when.items()} | {
            cols.date: day, cols.amount: f"{i}.00", cols.debit: f"{i}.00", cols.credit: "", cols.id: f"T{i}",
            cols.direction: "debit", cols.currency: "EUR", cols.pending: "posted", cols.balance: "7.00"}
        rows += ",".join([*left, *(cell[n] for n in names), *right]) + "\n"
    return opts, names, lambda shown: title + ",".join([*left, *shown, *right]) + "\n" + rows


@pytest.mark.parametrize("kind", [*sorted(csvfile.PRESETS), *OWN_COLUMNS])
def test_a_quote_mark_in_the_name_of_a_column_never_costs_a_cell(kind):
    """`Descr"iption` is no column of the step: its lines came in with no text and with other ids, and nothing said so.
    The right file then booked them again."""
    opts, names, text = _header_case(kind)
    right, line = _read(opts, text(names)), 2 if opts.header_starts_with else 1
    assert len(right.txns) == 2 and not right.alerts
    for n, name in enumerate(names):
        for wrong in [*(name[:at] + '"' + name[at:] for at in range(len(name) + 1)), f' "{name}"', f'="{name}"',
                      f' ="{name}" ', f'"""{name}"""']:
            bad = text([*names[:n], wrong, *names[n + 1:]])
            got, notes = _read(opts, bad), [x for x in peek._csv(bad).notes if x.startswith("CSV QUOTE")]
            if opts.header and not _refused(got):  # wells-fargo has no header row: this one is a bad row.
                assert (_lines(got), _named(got)) == (_lines(right), 1), (bad, got.alerts)
                continue
            (alert,) = got.alerts
            assert alert.startswith("CSV QUOTE: f: ") and f"line {line}" in alert and got.txns == [], (bad, alert)
            assert kind in OWN_COLUMNS or len(notes) == 1 and f"line {line}" in notes[0], (bad, notes)


def test_the_advice_for_a_quote_mark_in_the_name_of_a_column_gives_the_whole_line():
    text = 'Date,Descr"iption,Amount,Category\n12/01/2026,SHOP,5.00,Food\n'
    (alert,) = batch(CsvFile, "csv", text, preset="amex", accounts=CASH).alerts
    note = peek._csv(text).notes[0]
    assert "line 1," in alert and all("write that name again in a copy, as the step has it" in x for x in (alert, note))
    (line,) = batch(CsvFile, "csv", text.replace('Descr"iption', "Description"), preset="amex", accounts=CASH).txns
    assert (line.narration, str(line.amount)) == ("SHOP", "-5.00")


@pytest.mark.parametrize("cell", ['deb"it', 'd"ebit', ' "debit"', '="debit"', 'Pend"ing', ' "Pending"', '="Pending"'])
def test_a_quote_mark_in_a_cell_that_decides_the_sign_or_pending_makes_a_bad_row(cell):
    """`deb"it` is not `debit`: 5.00 out was booked as 5.00 in, and a pending line with `Pend"ing` was posted."""
    sign = "eb" in cell
    columns = {"date": "Date", "amount": "Amount", "description": "Desc", "direction" if sign else "pending": "Kind"}
    right = "debit" if sign else "Pending"
    rows = f"Date,Desc,Amount,Kind\n12/01/2026,SHOP,5.00,{cell}\n12/02/2026,CAFE,6.00,{right}\n"
    got = batch(CsvFile, "csv", rows, columns=columns, date_format="%m/%d/%Y", accounts=CASH)
    (line,), (alert,) = got.txns, got.alerts
    assert (line.narration, str(line.amount), line.pending) == ("CAFE", "-6.00" if sign else "6.00", not sign)
    assert alert.startswith("BAD ROWS: f: 1 row(s)") and "(lines 2)" in alert
    citi = f"Status,Date,Description,Debit,Credit\n{cell},12/01/2026,A,5.00,\n" + "Cleared,12/02/2026,B,6.00,\n" * 3
    assert [n for n in peek._csv(citi).notes if n.startswith("1 row(s) have no valid date")]


EXCEL = {  # Column -> (its cell, the line or what else becomes of the row, the same for an empty ="").
    # (payee, text, account, category, import-id): made with 0.6.0.
    "Text": ("SHOP", ("Joe", '="SHOP"', "Acct", "Food", "csv:Acct/sha256:43bb4303835d82c8"),
             ("Joe", '=""', "Acct", "Food", "csv:Acct/sha256:52f9fe1a7416cc05")),
    "Who": ("Joe", ('="Joe"', "SHOP", "Acct", "Food", "csv:Acct/sha256:7a00d8e4cfdf80c8"),
            ('=""', "SHOP", "Acct", "Food", "csv:Acct/sha256:7a00d8e4cfdf80c8")),
    "Ref": ("0012", ("Joe", "SHOP", "Acct", "Food", 'csv:Acct/="0012"'),
            ("Joe", "SHOP", "Acct", "Food", 'csv:Acct/=""')),
    "Kind": ("Food", ("Joe", "SHOP", "Acct", '="Food"', "csv:Acct/sha256:7a00d8e4cfdf80c8"),
             ("Joe", "SHOP", "Acct", '=""', "csv:Acct/sha256:7a00d8e4cfdf80c8")),
    "Bank": ("Acct", ("Joe", "SHOP", '="Acct"', "Food", 'csv:="Acct"/sha256:7a00d8e4cfdf80c8'), "NOT MAPPED"),
    "Other": ("0012", ("Joe", "SHOP", "Acct", "Food", "csv:Acct/sha256:7a00d8e4cfdf80c8"),
              ("Joe", "SHOP", "Acct", "Food", "csv:Acct/sha256:7a00d8e4cfdf80c8")),
    **{column: (cell, "BAD ROWS", "BAD ROWS") for column, cell in (
        ("Day", "12/01/2026"), ("Sum", "5.00"), ("Money", "EUR"), ("Left", "7.00"))},
    # Not as 0.6.0, which books money out as money in, posts a pending line, and leaves out or posts a row in silence.
    "Way": ("debit", "BAD ROWS", "BAD ROWS"), "State": ("pending", "BAD ROWS", "BAD ROWS"),
    "Done": ("yes", "BAD ROWS", "left out"),
    "Void": ("x", "BAD ROWS", ("Joe", "SHOP", "Acct", "Food", "csv:Acct/sha256:7a00d8e4cfdf80c8")),
}
EXCEL_ROW = {"Day": "12/01/2026", "Text": "SHOP", "Who": "Joe", "Ref": "", "Sum": "5.00", "Bank": "Acct",
             "Money": "EUR", "Left": "7.00", "Kind": "Food", "Way": "debit", "State": "posted", "Done": "yes",
             "Void": "no", "Other": ""}


@pytest.mark.parametrize("column", EXCEL)
def test_a_cell_in_the_style_of_excel_is_read_as_0_6_0_reads_it_or_is_named(column):
    """`="0012"` keeps the zeros of a number in Excel. Its marks are in no other place by chance."""
    options = {"columns": {
        "date": "Day", "amount": "Sum", "description": "Text", "payee": "Who", "id": "Ref", "account": "Bank",
        "currency": "Money", "balance": "Left", "category": "Kind", "direction": "Way", "pending": "State"},
        "only_when": {"Done": ["yes"]}, "skip_when": {"Void": ["x"]}, "date_format": "%m/%d/%Y",
        "accounts": {k: {"account": "Assets:Cash"} for k in ("Acct", '="Acct"')}}
    text, full, empty = EXCEL[column]
    for cell, want in ((f'="{text}"', full), (f' ="{text}" ', full), ('=""', empty)):
        row = ",".join((EXCEL_ROW | {column: cell}).values())
        got = batch(CsvFile, "csv", f"{','.join(EXCEL_ROW)}\n{row}\n", **options)
        if isinstance(want, str):
            assert got.txns == [] and got.counts.get("left_out", 0) == (want == "left out"), (cell, got)
            assert [a.split(":")[0] for a in got.alerts] == [want] * (want != "left out"), (cell, got.alerts)
            continue
        (line,) = got.txns
        assert not got.alerts and (str(line.date), str(line.amount), line.currency) == ("2026-12-01", "-5.00", "EUR")
        assert (line.payee, line.narration, line.account_ref, line.extra.get("category"), line.import_id) == want
    for wrong in (f'="{text}, INC"', f'="{text}""', f'="{text}""x"', f'{text}"', f'"={text}""'):
        bad = ",".join((EXCEL_ROW | {column: wrong}).values())
        got = batch(CsvFile, "csv", f"{','.join(EXCEL_ROW)}\n{bad}\n", **options)
        assert got.txns == [] and got.alerts[0].startswith("CSV QUOTE: f: "), (wrong, got)


def test_peek_reads_a_cell_in_the_style_of_excel_as_the_import_does():
    text = "Status,Date,Description,Debit,Credit\n" + "".join(
        f'Cleared,12/0{n}/2026,="00{n}",{n}.00,\n' for n in range(1, 5))
    facts = peek._csv(text)
    assert facts.presets == ["citi"] and facts.rows == 4 and not facts.notes
    facts = peek._csv(text + '="Pending",12/05/2026,SHOP,5.00,\n')
    assert facts.rows == 4 and [n for n in facts.notes if n.startswith("1 row(s)")]
    no_header = '="0012",="SECRET",="12/01/2026"\n="0013",="JOES",="12/02/2026"\n'  # No name of a column.
    assert peek._csv(no_header).columns == []


FILTERS = {  # (preset, the column of a filter, its cell) -> lines, rows in BAD ROWS, rows left out in silence.
    ("venmo", "Status", "Pending"): (3, 0, 1), ("venmo", "Status", 'Pend"ing'): (3, 1, 0),
    ("venmo", "Status", '="Pending"'): (3, 1, 0), ("venmo", "Status", ' "Cancelled"'): (3, 1, 0),
    ("venmo", "Status", 'Iss"ued'): (4, 0, 0), ("venmo", "ID", '="123"'): (4, 0, 0),
    ("venmo", "ID", '"""123"""'): (4, 0, 0),
    ("venmo", "ID", '=""'): (3, 1, 0),
    ("paypal", "Balance Impact", "Memo"): (3, 0, 1), ("paypal", "Balance Impact", 'Me"mo'): (3, 1, 0),
    ("paypal", "Balance Impact", '="Memo"'): (3, 1, 0), ("paypal", "Balance Impact", '="Debit"'): (4, 0, 0),
    ("paypal", "Status", 'Comple"ted'): (3, 1, 0), ("paypal", "Status", '="Completed"'): (3, 1, 0),
    ("paypal", "Status", 'Pend"ing'): (3, 0, 1),  # It is not Completed, with its mark or without.
}


@pytest.mark.parametrize("preset, column, cell", FILTERS)
def test_a_filter_gives_one_answer_with_the_quote_marks_and_without_or_the_row_is_named(preset, column, cell):
    """`Pend"ing` is not `Pending`: the filter let the row in, and a payment that was not made was in the book."""
    rows = [{"ID": "T1", "Datetime": "2026-12-01T10:00:00", "Type": "Payment", "Status": "Complete", "Note": "SHOP",
             "Amount (total)": "- $5.00"}] if preset == "venmo" else [
            {"Date": "12/01/2026", "Name": "Joe", "Type": "Payment", "Status": "Completed", "Currency": "USD",
             "Net": "-5.00", "Transaction ID": "T1", "Balance Impact": "Debit"}]
    ids = "ID" if preset == "venmo" else "Transaction ID"
    rows = [rows[0] | {column: cell}, *(rows[0] | {ids: f"T{n}"} for n in (2, 3, 4))]
    title = "A title\n" if preset == "venmo" else ""
    text = title + "".join(",".join(r) + "\n" for r in (rows[0], *(r.values() for r in rows)))
    lines, bad, left_out = FILTERS[preset, column, cell]
    got = batch(CsvFile, "csv", text, preset=preset, accounts=CASH)
    assert (len(got.txns), _named(got), got.counts.get("left_out", 0)) == (lines, bad, left_out), got.alerts
    facts = peek._csv(text)
    assert facts.rows == len(got.txns) and len([n for n in facts.notes if n.startswith("1 row(s)")]) == bad, facts.notes


def test_a_left_out_row_with_marks_in_another_filter_cell_is_left_out_in_silence():
    text = ("A title\nID,Datetime,Type,Status,Note,Amount (total)\n"
            '"""T1""",2026-12-01T10:00:00,Payment,Pending,A,- $5.00\n'
            '="T2",2026-12-02T10:00:00,Payment,Complete,B,- $6.00\n')
    got = batch(CsvFile, "csv", text, preset="venmo", accounts=CASH)
    assert [t.import_id for t in got.txns] == ['csv:default/="T2"'] and not got.alerts and got.counts == {"left_out": 1}


def test_a_quote_mark_in_a_text_of_a_row_stays_there_and_its_line_has_another_id():
    right, wrong = (batch(CsvFile, "csv", f"Date,Desc,Amount\n12/01/2026,{text},5.00\n", **CSV_OPTIONS, accounts=CASH)
                    for text in ("SHOP", 'SH"OP'))
    assert not wrong.alerts and wrong.txns[0].narration == 'SH"OP' and wrong.txns[0].amount == right.txns[0].amount
    assert wrong.txns[0].import_id != right.txns[0].import_id  # So the docs say that the right file books it again.


def test_a_quote_mark_in_a_name_that_the_step_does_not_use_does_no_harm():
    right = 'Date,Desc,Size,Amount\n12/01/2026,SHOP,5,1.00\n'
    for name in ('Si"ze', '5" Size', ' "Size"', '"Size" x', '="Size"'):
        got = batch(CsvFile, "csv", right.replace("Size", name), **CSV_OPTIONS, accounts=CASH)
        assert _lines(got) == _lines(batch(CsvFile, "csv", right, **CSV_OPTIONS, accounts=CASH)) and not got.alerts
        assert not [n for n in peek._csv(right.replace("Size", name)).notes if "QUOTE" in n]
    columns = {"date": "Date", "amount": "Amount", "description": '5" Size'}  # The step names the mark.
    (line,) = batch(CsvFile, "csv", right.replace("Size", '5" Size'), columns=columns, date_format="%m/%d/%Y",
                    accounts=CASH).txns
    assert line.narration == "5"


@pytest.mark.parametrize("kind", ["bofa", "chase-bank", "one amount"])
def test_the_right_file_after_one_with_a_mark_in_a_name_books_each_line_once(repo, kind):
    opts, names, text = _header_case(kind)
    more = {"preset": kind} if kind in csvfile.PRESETS else OWN_COLUMNS[kind] | {"date_format": "%m/%d/%Y"}
    one = step("bank", ["inbox/bank/*.csv"], options=more | {"balances": "off"})
    one["options"] = {k: v for k, v in one["options"].items() if k in more or k not in CSV_OPTIONS}
    one["options"]["accounts"] = {k: {"account": "Assets:Bank:Checking"} for k in ("default", "Acct - Acct")}
    sources(repo, one)
    name = opts.columns.description[0]
    write(repo / "inbox/bank/a.csv", text([n.replace(name, f'{name[:2]}"{name[2:]}') for n in names]))
    wrong = run(repo)
    write(repo / "inbox/bank/a.csv", text(names))
    assert run(repo).report["new"] == 2 and len(alerts(wrong, "CSV QUOTE:")) == 1
    assert "".join(p.read_text(encoding="utf-8") for p in (repo / "books/imports").glob("*")).count("import-id: ") == 2


PAYPAL = "Date,Time,TimeZone,Name,Type,Status,Currency,Gross,Fee,Net,Transaction ID,Balance,Balance Impact\n"
LEFT_OUT = {  # A row that a filter of the preset leaves out, between two good ones -> it is named, or its file refused.
    "pending": ("12/02/2026,10:00:00,EST,Joe,Payment,Pending,USD,-22.00,0.00,-22.00,T2,,Debit", False),
    "pending, with a delimiter at the end": (
        "12/02/2026,10:00:00,EST,Joe,Payment,Pending,USD,-22.00,0.00,-22.00,T2,,Debit,", False),
    "cells missing": ("12/02/2026,10:00:00,EST,Joe,Payment", True),
    "cells moved": (
        "12/02/2026,10:00:00,EST,Joe,Corner Shop,Payment,Completed,USD,-22.00,0.00,-22.00,T2,,Debit", "cells"),
    "a mark in the cell of the filter": (
        '12/02/2026,10:00:00,EST,Joe,Payment,Comple"ted,USD,-22.00,0.00,-22.00,T2,,Debit', True),
}


@pytest.mark.parametrize("case", LEFT_OUT)
def test_a_row_that_a_filter_leaves_out_is_named_when_it_is_damaged(case):
    """A PayPal payment whose cells had moved has no "Completed" in its place: it was left out, and nothing said so."""
    row, named = LEFT_OUT[case]
    end = "," * row.endswith(",") + "\n"
    good = "12/{}/2026,10:00:00,EST,Joe,Payment,Completed,USD,-5.00,0.00,-5.00,T{},,Debit" + end
    got = batch(CsvFile, "csv", PAYPAL + good.format("01", 1) + row + "\n" + good.format("03", 3), preset="paypal",
                accounts=CASH)
    if named == "cells":
        assert got.alerts[0].startswith(f"CSV QUOTE: f: {csvfile.WHY[named].format(line=3)}") and not got.txns
        return
    assert len(got.txns) == 2 and got.counts.get("left_out", 0) == (not named)
    assert [a[:42] for a in got.alerts] == (["BAD ROWS: f: 1 row(s) with no valid date o"] if named else [])
    assert not named or "with cells missing or moved (lines 3)" in got.alerts[0]


def test_the_lines_of_bad_rows_are_the_lines_of_the_file(repo):
    write(repo / "inbox/bank/a.csv", HEAD + '12/01/2026,A,1.00,"two\nlines"\n\nnot a date,B,2.00,\n')
    (alert,) = alerts(run(repo), "BAD ROWS")
    assert "1 row(s)" in alert and "(lines 5)" in alert


def _work(call) -> int:
    """The calls of Python and C functions that a call makes: the work that it does, whatever the clock says."""
    count = 0

    def tick(frame, event, arg):
        nonlocal count
        count += event in ("call", "c_call")
    sys.setprofile(tick)
    try:
        call()
    finally:
        sys.setprofile(None)
    return count


WIDE = {
    "short rows": lambda columns, rows: "".join(
        "12/01/2026,A,5.00" + ',"a, 1.00"' * (columns - 4) + "\n" for _ in range(rows)),  # Without the last cell.
    "a memo of many lines": lambda columns, rows: "".join(
        '12/01/2026,A,5.00,"' + "1,12/02/2026\n" * (columns // 4) + '"\n' for _ in range(rows)),
    "harmless marks": lambda columns, rows: "".join(
        "12/01/2026,A,5.00" + ',"A" b' * (columns - 3) + "\n" for _ in range(rows)),
}


@pytest.mark.parametrize("kind", WIDE)
def test_the_work_for_a_wide_file_grows_with_its_size_and_not_faster(kind):
    """connectors.peek reads a file of a stranger with no question. 0.5 MB with 2,000 columns and 40 short rows took a
    minute: each row was read once for each of its commas."""
    opts = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", **CSV_OPTIONS, "accounts": CASH})

    def works(columns: int, rows: int) -> tuple[int, int]:
        text = "Date,Desc,Amount" + "".join(f",c{n}" for n in range(columns - 3)) + "\n" + WIDE[kind](columns, rows)
        return _work(lambda: _read(opts, text)), _work(lambda: peek._csv(text))
    works(20, 2)  # The options of each preset are made once.
    small = works(500, 10)
    assert max(small) < 60 * 500 * 10, small  # For each cell of the header and each row (about 5 and 30 today).
    wide, long = works(2000, 10), works(500, 40)
    for one, four_wide, four_long in zip(small, wide, long, strict=True):
        assert four_wide < 5 * one and four_long < 5 * one, (small, wide, long)


# The fuzz. Its oracle (Verdict) shares no code with the reader under test.


WORDS = ["SHOP", "Joe, Inc", "", "O'Neil", 'Bob "Big" Lee', 'Bob "Big", Inc', '"quoted"', 'a, "b", c', "1,234.50",
         "12 Elm", "x" * 400]
MEMOS_OF_LINES = ["two\nlines", "Oil change, filter\nand new tires", "one\n\nthree, with comma",
                  'He said "go", then\nleft, "now"', "a, b, c\nd, e", "a\nb, c, d\ne"]
LAYOUTS = ["Date,Amount,Desc,Memo", "Desc,Amount,Date", "Id,Desc,Date,Amount,Memo", "Date,Desc,Amount,Memo,Balance",
           "Desc,Date,Amount,Memo,Status"]
KINDS = [*sorted(csvfile.PRESETS), *LAYOUTS]


def _fuzz_options(kind: str) -> tuple[csvfile.Options, list[str]]:
    """The options and the header names for a preset or for a layout."""
    if kind in csvfile.PRESETS:
        data = {"preset": kind}
    else:
        data = {"columns": {"date": "Date", "amount": "Amount", "description": "Desc"}, "date_format": "%m/%d/%Y"}
    opts = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", **data, "accounts": {
        k: {"account": "Assets:Cash"} for k in ("default", "Acct", "Acct - Acct")}})
    cols = opts.columns
    names = kind.split(",") if kind not in csvfile.PRESETS else list(dict.fromkeys(n for n in [
        *opts.header_starts_with.split(","), *opts.header, cols.date, cols.amount, cols.debit, cols.credit,
        cols.direction, *cols.description, *cols.payee, cols.id, *cols.account, cols.currency, cols.balance,
        cols.category, cols.pending, *opts.only_when, *opts.skip_when] if n))
    return opts, names


class Line(NamedTuple):
    """All that the import gives of a row."""

    day: str
    amount: str
    currency: str
    account: str
    payee: str | None
    text: str
    pending: bool
    import_id: str


def _line_of(opts: csvfile.Options, cell, day: dt.date, *numbers: Decimal | None) -> Line:
    """The line of a row from its cells, as docs/connectors/csv.md describes it ("Columns", "Ids and duplicates").
    numbers: the amount, or debit and credit. clean_text, which makes a text safe to show, is not under test here."""
    cols = opts.columns
    payee = clean_text(next((cell(c) for c in cols.payee if cell(c)), "")) or None
    raw = next((cell(c) for c in cols.description if cell(c)), "")
    account = " - ".join(cell(c) for c in cols.account if cell(c)) or "default"
    if cols.amount:
        (amount,) = numbers
        hashed = [amount, cell(cols.direction).casefold()]
        if cols.direction:
            amount = -abs(amount) if hashed[1] in opts.out_values else abs(amount)
        elif opts.money_out == "positive":
            amount = -amount
    else:
        hashed, amount = list(numbers), abs(numbers[1] or Decimal(0)) - abs(numbers[0] or Decimal(0))
    plain = [n if isinstance(n, str) else "" if n is None else f"{n:f}".rstrip("0").rstrip(".") if n % 1 else f"{n:.0f}"
             for n in hashed]
    digest = hashlib.sha256("|".join([str(day), *plain, " ".join(raw.casefold().split())]).encode()).hexdigest()
    own = cell(cols.id)
    return Line(str(day), f"{amount:.2f}", cell(cols.currency).upper() or "USD", account, payee,
                clean_text(raw) or payee or "(no description)", cell(cols.pending).casefold() == "pending",
                f"csv:{account}/" + (line_id(own) if own else f"sha256:{digest[:16]}"))


def _lines(got) -> list[Line]:
    return sorted((Line(str(t.date), f"{t.amount:.2f}", t.currency, t.account_ref, t.payee, t.narration, t.pending,
                        t.import_id) for t in got.txns), key=repr)


def _plain_lines(lines: list[Line]) -> Counter:
    """Lines with no quote mark in a text: a wrong mark in the middle of a text stays there, and the id has it too. A
    text is cut at 200 characters, so one mark more cuts one character more."""
    return Counter((n.day, n.amount, n.pending, n.currency, n.account,
                    *(t.replace('"', "")[:180] for t in (n.payee or "", n.text))) for n in lines)


def _fuzz_file(rnd: random.Random, kind: str) -> tuple[csvfile.Options, list[Line], str]:
    """(options, the line of each row, text) of a file that is right. Any text cell can have commas, quote marks
    and lines, and an amount can have a comma; a row can lack its empty last cells; a file can have a space after each
    comma; and the header, the rows or both can end with a delimiter, or the rows with a cell that has no column."""
    opts, names = _fuzz_options(kind)
    cols = opts.columns
    if not opts.header and not opts.header_starts_with:
        rnd.shuffle(names)
    every, short, spaces, eol = (*(rnd.random() < 0.3 for _ in range(3)), rnd.choice(["\n", "\r\n", "\r"]))
    head_end, row_end = rnd.choice([("", ""), ("", ""), ("", ","), (",", ""), (",", ","), ("", ",x")])
    short = short and row_end != ",x"  # The x must not stand in a column.
    decides = {cols.date, cols.amount, cols.debit, cols.credit, cols.direction, cols.currency, cols.balance,
               cols.pending, *cols.account, *opts.only_when, *(c for c in opts.skip_when if c != cols.id)}
    excel = {n for n in names if n not in decides and rnd.random() < 0.15}  # Columns whose cells are ="text".

    def line(cells: list[str]) -> str:
        out = ""
        for n, text in enumerate(cells):
            marks = (every or bool(set(text) & set(',"\n\r'))) and not text.startswith('="')
            shown = '"' + text.replace('"', '""') + '"' if marks else text
            space = spaces and not set(text) & set(',"\n\r')  # Else the marks would not open the cell.
            out += ("," + " " * space if n else "") + shown
        return out
    lines = [] if opts.header else [(line(names) if not spaces else ",".join(names)) + head_end]
    rows = []
    for i in range(rnd.randint(1, 7)):
        day = dt.date(2026, rnd.randint(1, 12), rnd.randint(1, 28))
        value = rnd.choice([1, 1, 1, 9]) * rnd.randint(1, 900)
        amount = f"{value:,}.{i:02}"
        cell = {n: rnd.choice(MEMOS_OF_LINES if rnd.random() < 0.25 else WORDS) for n in names}
        cell |= dict.fromkeys(opts.skip_when, "Okay") | {k: v[0] for k, v in opts.only_when.items()}
        cell |= dict.fromkeys(cols.account, "Acct")
        cell |= {cols.date: day.strftime(opts.date_format[0]), cols.amount: amount, cols.debit: amount, cols.credit: "",
                 cols.direction: opts.out_values[0], cols.id: f"T{i}", cols.currency: "USD",
                 cols.pending: rnd.choice(["posted", "posted", "Pending"]), cols.balance: "7000.50"}
        cell |= {n: f'="{cell[n]}"' for n in excel if not set(cell[n]) & set(',"\n')}
        out = [*opts.skip_when.items(), *((c, ["Denied"]) for c in opts.only_when)] if rnd.random() < 0.1 else []
        if out:  # A row that a filter leaves out.
            column, values = rnd.choice(out)
            cell[column] = rnd.choice(values)
        cells = [cell[n] for n in names]
        while short and not out and cells[-1] == "":  # A left-out row that lacks cells is named (T5).
            cells.pop()
        if spaces and every:  # 0.6.0 cannot read an amount or a date in marks after a space: no marks for those.
            every = False
        if not out:
            number = Decimal(f"{value}.{i:02}")
            rows.append(_line_of(opts, lambda name, cell=cell: cell.get(name, "").strip() if name else "", day,
                                 *([number] if cols.amount else [number, None])))
        lines.append(line(cells) + row_end)
    title = f"A title of the bank{eol}" if opts.header_starts_with else ""
    return opts, rows, title + eol.join(x.replace("\n", eol) for x in lines) + rnd.choice(["", eol])


def _first(opts: csvfile.Options, text: str) -> int:
    """Where the header starts: after the title of a bank that writes one."""
    return text.index("\n" if "\n" in text else "\r") + 1 if opts.header_starts_with else 0


def _damaged(rnd: random.Random, text: str, how: str, first: int) -> str:
    """The text with one quote mark added, removed or moved to a neighbour place, after the first `first` characters."""
    marks = [m.start() for m in re.finditer('"', text) if m.start() >= first]
    if how == "added" or not marks:
        at = rnd.randrange(first, len(text) + 1)
        return text[:at] + '"' + text[at:]
    at = rnd.choice(marks)
    less = text[:at] + text[at + 1:]
    if how == "removed":
        return less
    to = max(first, at - 1) if rnd.random() < 0.5 else min(len(less), at + 1)
    return less[:to] + '"' + less[to:]


def _as_excel(rnd: random.Random, text: str, first: int) -> str:
    """The text with one cell that has no quote mark written as ="cell", the header too."""
    cells = re.finditer(r'(?:(?<=[,\n])|(?<=\r)(?!\n)|\A)([^",\r\n]*)(?=[,\r\n]|\Z)', text)
    cells = [m for m in cells if m.start() >= first]
    if not cells:
        return text
    m = rnd.choice(cells)
    return f'{text[:m.start()]}="{m[1]}"{text[m.end():]}'


def _without_marks(rnd: random.Random, text: str, first: int) -> tuple[str, int] | None:
    """(the text with the marks of one cell gone that has a comma in it, where that cell is). None: there is none."""
    cells = re.finditer(r'(?:(?<=[,\r\n])|\A)"([^"\r\n]*,[^"\r\n]*)"(?=[,\r\n]|\Z)', text)
    found = [m for m in cells if m.start() >= first]
    if not found:
        return None
    m = rnd.choice(found)
    return text[:m.start()] + m[1] + text[m.end():], m.start()


# The oracle: the rules Q0 to Q2 and T1 to T5 of docs/connectors/csv.md, written from their words and not from the code.


def _mark_out_of_place(text: str) -> bool:
    """Q0, told character by character. ="text" is a cell of its own kind: with no comma and no other mark in it."""
    i, size = 0, len(text)
    ends = ",\r\n"
    while i < size:  # One cell in each turn.
        j = i
        while j < size and text[j] in " \t":
            j += 1
        pair = re.compile(r'"[^",\r\n]*"(?=[,\r\n]|\Z)').match(text, j) if j > i else None
        pair = pair or re.compile(r'[ \t]*="[^",\r\n]*"[ \t]*(?=[,\r\n]|\Z)').match(text, i)
        if pair:
            i = pair.end() + 1
            continue
        if text[i] == '"':
            i, wide = i + 1, False
            while True:
                if i >= size:
                    return True  # Open at the end.
                if text[i] == '"' and text[i + 1:i + 2] != '"':
                    break
                wide = wide or text[i] in ends
                i += 2 if text[i] == '"' else 1
            i += 1
            if i < size and text[i] not in ends and wide:
                return True  # A text after a quoted part that has a comma or a line end.
            if i >= size or text[i] in ends:
                i += 1
                continue
        start = i
        while i < size and text[i] not in ends:
            i += 1
        if i > start and text[i - 1] == '"':
            return True  # A mark next to the end of a cell that it did not open.
        i += 1
    return False


def _bare(cell: str) -> str:
    """A looked-up word with no quote mark, no = in front of one, and no outer spaces."""
    at = cell.find('="')
    return (cell if at < 0 else cell[:at] + cell[at + 1:]).replace('"', "").strip()


def _number(cell: str) -> Decimal | None:
    """An amount. None for an empty cell. ValueError for anything else."""
    text = re.sub(r"[\s$]", "", cell)
    if not text:
        return None
    m = re.fullmatch(r"\(?[-+]?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)\)?-?", text)
    if m is None:
        raise ValueError(cell)
    return Decimal(m[1].replace(",", "")) * (-1 if set(text) & set("(-") else 1)


def _is_day(opts: csvfile.Options, cell: str) -> dt.date | None:
    for form in opts.date_format:
        try:
            return dt.datetime.strptime(cell.strip(), form).date()
        except ValueError:
            continue
    return None


class Verdict:
    """What the rules say of a file: refused (the rule), or the rows that are imported, the number of rows that an alert
    names, and the number of rows that a filter leaves out in silence."""

    def __init__(self, opts: csvfile.Options, text: str) -> None:
        self.opts, self.refused = opts, ""
        self.rows: list[Line] = []
        self.named = self.silent = 0
        body = text[_first(opts, text):]
        if _mark_out_of_place(body):
            self.refused = "Q0"
            return
        lines, records, done = list(io.StringIO(body, newline="")), [], 0
        reader = csv.reader(lines)
        for cells in reader:
            if cells:
                records.append((cells, lines[done:reader.line_num]))
            done = reader.line_num
        if opts.header:
            names = list(opts.header)
            if records and [c.strip().casefold() for c in records[0][0]] == [n.casefold() for n in names]:
                records = records[1:]
        else:
            names, head = records.pop(0)
            if any(_is_day(opts, c) for line in head[1:] for c in line.replace('"', "").split(",")):
                self.refused = "T4"
                return
            columns = itertools.chain.from_iterable([v] if isinstance(v, str) else v for _, v in opts.columns)
            used = {c.casefold() for c in (*columns, *opts.only_when, *opts.skip_when) if c}
            for n in (n.strip().casefold() for n in names):
                if n not in used and _bare(n) in used:
                    self.refused = "Q0, a name"  # It is the name of a column only with each quote mark out of it.
                    return
        self.at = {n.strip().casefold(): i for i, n in enumerate(names)}
        cols = opts.columns
        need = [cols.date, cols.amount, cols.debit, cols.credit, cols.direction, *opts.only_when,
                *(c for c, v in opts.skip_when.items() if "" in v)]
        if any(c.casefold() not in self.at for c in need if c):
            self.refused = "columns"
            return
        named = len(",".join(n.strip() for n in names).rstrip(",").split(","))  # H.
        self.named_cells, self.header_cells = named, len(names)
        self.sizes = [len(cells) for cells, _ in records]
        self.width = self.width_of(self.sizes)
        for cells, its_lines in records:
            rule = self._rule(cells, its_lines)
            if rule:
                self.refused = rule
                return
        for cells, _ in records:
            self._row(cells, len(names))
        seen: Counter = Counter()
        newest_first = len(records) > 1 and self._day(records[0][0]) > self._day(records[-1][0])
        for i in reversed(range(len(self.rows))) if newest_first else range(len(self.rows)):
            key = self.rows[i].import_id  # The n-th equal line gets -n, the oldest first.
            seen[key] += 1
            if seen[key] > 1:
                self.rows[i] = self.rows[i]._replace(import_id=f"{key}-{seen[key]}")

    def _day(self, cells: list[str]) -> dt.date:
        return _is_day(self.opts, self._cell(cells, self.opts.columns.date)) or dt.date.min

    def width_of(self, sizes: list[int]) -> int:
        """W, for rows with so many cells."""
        most = [n for n in set(sizes) if 2 * sizes.count(n) > len(sizes) and n >= self.named_cells]
        return most[0] if most else self.header_cells

    def _rule(self, cells: list[str], lines: list[str]) -> str:
        if len(cells) > self.width:
            return "T1"
        date = self.at[self.opts.columns.date.casefold()]
        for line in lines[1:]:
            inside = re.match(r'(?:[^"]|"")*', line)[0].replace('"', "").split(",")
            if len(line.split(",")) >= self.named_cells and date < len(inside) and _is_day(self.opts, inside[date]):
                return "T4"
        if len(cells) < self.named_cells:
            plain = " ".join("".join(lines).replace('"', "").splitlines()).split(",")
            texts = [c.strip() for c in cells if "," in c]
            one_number = all(re.fullmatch(r"[-+(]?\$?\d{1,3}(,\d{3})+(\.\d+)?\)?", c) for c in texts)
            here, there = self._booked(cells), self._booked(plain)
            if not one_number and len(plain) >= self.named_cells and here and there and here != there:
                return "T3"
        return ""

    def _cell(self, cells: list[str], name: str) -> str:
        i = self.at.get(name.casefold(), len(cells)) if name else len(cells)
        return cells[i].strip() if i < len(cells) else ""

    def _booked(self, cells: list[str]) -> tuple | None:
        cols = self.opts.columns
        day = _is_day(self.opts, self._cell(cells, cols.date))
        try:
            numbers = [_number(self._cell(cells, c)) for c in (cols.amount, cols.debit, cols.credit) if c]
        except ValueError:
            return None
        return (day, *numbers) if day and any(n is not None for n in numbers) else None

    def _row(self, cells: list[str], width: int) -> None:
        opts, cols = self.opts, self.opts.columns
        if not any(c.strip() for c in cells[:width]):
            return
        answers = set()
        for read in (str, _bare):  # The filter with the cells as they are, and with their marks out.
            def listed(column: str, values: list[str], read=read) -> bool:
                return read(self._cell(cells, column)).casefold() in [v.casefold() for v in values]
            answers.add(any(listed(*f) for f in opts.skip_when.items()) or not all(
                listed(*f) for f in opts.only_when.items()))
        if answers != {False}:
            whole = len(cells) >= self.named_cells and len(answers) == 1
            self.silent += whole
            self.named += not whole
            return
        booked = self._booked(cells)
        try:
            _number(self._cell(cells, cols.balance))
        except ValueError:
            booked = None
        if any('"' in self._cell(cells, c) for c in (cols.direction, cols.pending)):  # A mark in a cell that decides.
            booked = None
        currency = self._cell(cells, cols.currency).upper() or "USD"
        account = " - ".join(self._cell(cells, c) for c in cols.account if self._cell(cells, c)) or "default"
        if booked is None or not re.fullmatch(r"[A-Z][A-Z0-9'._-]*[A-Z0-9]", currency) or account not in opts.accounts:
            self.named += 1
            return
        if cols.debit and not cols.credit or cols.credit and not cols.debit:
            booked = (*booked, None) if cols.debit else (booked[0], None, booked[1])
        self.rows.append(_line_of(opts, lambda name: self._cell(cells, name), *booked))


def _read(opts: csvfile.Options, text: str):
    return CsvFile().normalize(Snapshot("csv", "s", NOW.isoformat(), "2026-11-23", 14, [
        {"what": "file", "params": {"name": "f"}, "status": 200, "body": text}]), opts)


def _named(got) -> int:
    """The rows that an alert names. Not the rows that a filter left out in silence."""
    return sum(int(m[1]) for a in got.alerts
               if (m := re.match(r"BAD ROWS: f: (\d+) row", a) or re.match(r"NOT MAPPED: .*: (\d+) row", a)))


def _refused(got) -> bool:
    return any(a.startswith(("CSV QUOTE: f: ", "CSV COLUMNS: f ")) for a in got.alerts)


def _as_the_rules_say(opts: csvfile.Options, text: str) -> Verdict:
    """Both ways: a file that a rule names is refused, and any other is imported as the csv module reads it, with each
    damaged row named. Whole lines are compared: date, amount, account, payee, text and import-id."""
    says, got = Verdict(opts, text), _read(opts, text)
    if says.refused:
        assert _refused(got) and got.txns == [] and len(got.alerts) == 1, (says.refused, got.alerts, text)
    else:
        assert not _refused(got), (got.alerts, text)
        read = _lines(got), _named(got), got.counts.get("left_out", 0)
        assert read == (sorted(says.rows, key=repr), says.named, says.silent), (got.alerts, text)
    return says


@pytest.mark.parametrize("kind", KINDS)
def test_a_file_that_is_right_is_imported_whole_or_refused_for_a_reason_that_holds(kind):
    whole = 0
    for seed in range(200):
        opts, rows, text = _fuzz_file(random.Random(f"{kind} {seed}"), kind)
        says = _as_the_rules_say(opts, text)
        assert says.refused in ("", "T1", "T3", "T4"), (seed, says.refused, text)
        assert says.refused or (Counter(says.rows) == Counter(rows) and not says.named), (seed, text)
        whole += not says.refused
    assert whole >= 190


@pytest.mark.parametrize("how", ["added", "removed", "moved"])
@pytest.mark.parametrize("kind", KINDS)
def test_one_wrong_mark_never_loses_a_row_and_never_books_another_amount(kind, how):
    """Each row is imported right, or named, or its file is refused. A moved mark can leave each mark in place: such a
    file is a right file with another content, so it is read as the csv module reads it."""
    for seed in range(150):
        rnd = random.Random(f"{kind} {how} {seed}")
        opts, rows, text = _fuzz_file(rnd, kind)
        bad = _damaged(rnd, text, how, _first(opts, text))
        says = _as_the_rules_say(opts, bad)
        if not says.refused and how != "moved":
            assert not _plain_lines(says.rows) - _plain_lines(rows), (seed, bad)
            assert len(says.rows) + says.named >= len(rows), (seed, bad)


@pytest.mark.parametrize("kind", KINDS)
def test_a_cell_in_the_style_of_excel_in_any_column_is_read_by_the_rules(kind):
    for seed in range(100):
        rnd = random.Random(f"{kind} excel {seed}")
        opts, rows, text = _fuzz_file(rnd, kind)
        bad = _as_excel(rnd, text, _first(opts, text))
        says = _as_the_rules_say(opts, bad)
        if not says.refused:
            assert len(says.rows) + says.named >= len(rows), (seed, bad)


@pytest.mark.parametrize("kind", KINDS)
def test_two_or_three_wrong_marks_are_refused_or_read_as_the_csv_module_reads_them(kind):
    for seed in range(200):
        rnd = random.Random(f"{kind} many {seed}")
        opts, _, text = _fuzz_file(rnd, kind)
        for _ in range(rnd.choice([2, 3])):
            text = _damaged(rnd, text, rnd.choice(["added", "removed", "moved"]), _first(opts, text))
        _as_the_rules_say(opts, text)


def _limit(says: Verdict, text: str, at: int) -> int:
    """Which limit of docs/connectors/csv.md hides a comma with no marks: 2, its row makes the width of the file (it is
    the only row, or the one that makes a half more than a half); 3, its row is no wider than the file is without it; 0,
    none. Only for a text with no mark in it or next to it: with one, the rules on marks (Q0, T3) must see it."""
    if '"' in re.compile(r'[,\r\n]?[^\r\n]*?,[^,\r\n]*').match(text, max(at - 1, 0))[0]:
        return 0
    body = text[_first(says.opts, text):]
    lines, done = list(io.StringIO(body, newline="")), 0
    reader = csv.reader(lines)
    for cells in reader:
        done = reader.line_num
        if sum(map(len, lines[:done])) > at - _first(says.opts, text):
            others = list(says.sizes)
            others.remove(len(cells))
            return 0 if len(cells) > says.width else 3 if len(cells) <= says.width_of(others) else 2
    return 0


@pytest.mark.parametrize("kind", KINDS)
def test_a_comma_with_no_marks_is_found_by_the_width_of_the_row_or_is_a_limit_of_the_docs(kind):
    """No quote mark is wrong here: one text or amount with a comma has lost both."""
    refused = 0
    for seed in range(200):
        rnd = random.Random(f"{kind} comma {seed}")
        opts, rows, text = _fuzz_file(rnd, kind)
        cut = _without_marks(rnd, text, _first(opts, text))  # No name of a column has a comma.
        if cut is None:
            continue
        says = _as_the_rules_say(opts, cut[0])
        refused += bool(says.refused)
        if not says.refused and (Counter(says.rows) - Counter(rows) or len(says.rows) + says.named < len(rows)):
            assert _limit(says, *cut) in (2, 3), (seed, cut[0])
    assert refused >= 60


# Files that no step reads


def test_documents_and_stray_bank_files_are_named_once_in_a_run_with_many_steps(repo):
    """The step found its own file, and still says that the PDF next to it was not read."""
    sources(repo, step("bank", ["inbox/bank/*.csv"]), step("same", ["inbox/bank/*.tsv", "inbox/bank/*.csv"]),
            step("card", ["inbox/card/*.csv"], "Assets:Bank:Savings"))
    write(repo / "inbox/bank/dec.csv", HEAD + "12/01/2026,A,1.00,\n")
    for name in ("inbox/bank/Dec.PDF", "inbox/bank/book.xlsx", "inbox/card/old.xls", "inbox/loose.csv",
                 "inbox/loose.pdf", "inbox/bank/.hidden.pdf", "inbox/bank/~$book.xlsx", "inbox/notes.txt"):
        write(repo / name, "x")
    said = [a for s in ("bank", "same", "card") for a in run(repo, s, dry_run=True).report["alerts"]]
    once = list(dict.fromkeys(said))  # As the runner and the dry run of the pipeline join the alerts of the steps.
    for name in ("inbox/bank/Dec.PDF", "inbox/bank/book.xlsx", "inbox/card/old.xls", "inbox/loose.csv",
                 "inbox/loose.pdf"):
        (alert,) = [a for a in once if name in a]
        assert alert.startswith("NOT READ: ")
        assert "Move it into the folder of its bank" in alert if name.endswith(".csv") else (
            "Download the same days from the bank as a CSV file" in alert), alert
    assert not [a for a in once if "hidden" in a or "~$" in a or "notes.txt" in a]
    out = ops.run("pipeline.execute", {"root": str(repo), "only": ["bank", "same", "card"]})
    assert sum("Dec.PDF" in a for a in out["alerts"]) == 1 and sum("loose.csv" in a for a in out["alerts"]) == 1


def test_a_file_of_another_step_is_not_stray_and_a_folder_out_of_the_repo_is_not_listed(repo, tmp_path):
    write(tmp_path / "downloads/private.pdf", "x")
    sources(repo, step("bank", ["inbox/*.csv", str(tmp_path / "downloads/*.csv")]),
            step("other", ["inbox/*.ofx"], connector="ofx", key="checking-1234"))
    write(repo / "inbox/a.csv", HEAD + "12/01/2026,A,1.00,\n")
    write(repo / "inbox/a.ofx", "<OFX></OFX>")
    write(repo / "inbox/a.qif", "!Type:Bank\n")
    for sid in ("bank", "other"):
        said = run(repo, sid, dry_run=True).report["alerts"]
        assert "private.pdf" not in " ".join(said)
        named = [a for a in said if a.startswith("NOT READ")]
        assert len(named) == 1 and "inbox/a.qif" in named[0] and "a.csv" not in named[0] and "a.ofx" not in named[0]


def test_a_step_with_nothing_to_read_does_not_name_the_file_of_another_step(repo):
    sources(repo, step("bank", ["inbox/bank/*.csv"]),
            step("ofx", ["inbox/bank/*.ofx"], connector="ofx", key="checking-1234"))
    write(repo / "inbox/bank/a.csv", HEAD + "12/01/2026,A,1.00,\n")
    assert run(repo, "ofx", dry_run=True).report["alerts"] == []


@pytest.mark.parametrize("data", [b"%PDF-1.7 x", b"PK\x03\x04 x", b"\xd0\xcf\x11\xe0 x"])
def test_a_document_with_the_name_of_a_csv_is_a_document(repo, data):
    write(repo / "inbox/bank/a.csv", "").write_bytes(data)
    (alert,) = run(repo, dry_run=True).report["alerts"]
    assert alert.startswith("NOT READ: inbox/bank/a.csv: ") and "as a CSV file" in alert


def test_a_hundred_documents_are_all_named_in_a_few_alerts(repo):
    for n in range(100):
        write(repo / f"inbox/bank/s{n:03}.pdf", "x")
    said = run(repo, dry_run=True).report["alerts"]
    assert len(said) == 10 and all(sum(f"s{n:03}.pdf" in a for a in said) == 1 for n in range(100))


def test_peek_lists_documents_with_the_same_advice_and_never_opens_them(repo, monkeypatch):
    for name in ("a.pdf", "b.xlsx", "c.XLS"):
        write(repo / "inbox/bank" / name, "SECRET")
    monkeypatch.setattr(peek, "_read", lambda *a: pytest.fail("a document was opened"))
    out = ops.run("connectors.peek", {"root": str(repo), "path": "inbox"})
    assert [(f["path"], f["kind"]) for f in out["files"]] == [
        ("inbox/bank/a.pdf", "pdf"), ("inbox/bank/b.xlsx", "unknown"), ("inbox/bank/c.XLS", "unknown")]
    assert all(csvfile.DOCUMENT_ADVICE in " ".join(f["notes"]) for f in out["files"])


# FUTURE DATE


def test_a_line_more_than_sixty_days_ahead_is_not_posted_and_the_account_is_named_once(repo):
    day = NOW.date()
    rows = [day + dt.timedelta(days=n) for n in (0, 60, 61, 400, 90)]
    write(repo / "inbox/bank/a.csv", HEAD + "".join(f"{d:%m/%d/%Y},SHOP {i},1.0{i},\n" for i, d in enumerate(rows)))
    r = run(repo)
    (alert,) = alerts(r, "FUTURE DATE")
    assert r.report["new"] == 2 and r.report["future"] == 3
    assert alert.startswith("FUTURE DATE: Assets:Bank:Checking: 3 lines dated more than 60 days after today were not "
                            f"imported (the first: {rows[2]}).")
    text = "".join(p.read_text(encoding="utf-8") for p in (repo / "books/imports").glob("*.beancount"))
    assert "SHOP 1" in text and "SHOP 2" not in text
    assert len(alerts(run(repo, now=NOW + dt.timedelta(days=1)), "FUTURE DATE")) == 1  # It is said again.
    # One day later, the line of day 61 is 60 days ahead.
    assert "SHOP 2" in "".join(p.read_text(encoding="utf-8") for p in (repo / "books/imports").glob("*.beancount"))


def test_a_balance_far_ahead_is_not_posted_for_any_connector(repo):
    sources(repo, step("bank", ["inbox/bank/*.ofx"], connector="ofx", key="checking-1234"))
    write(repo / "inbox/bank/a.ofx", "<OFX><STMTRS><CURDEF>USD<BANKACCTFROM><ACCTID>991234<ACCTTYPE>CHECKING"
          "</BANKACCTFROM><STMTTRN><DTPOSTED>20261201<TRNAMT>-5.00<FITID>1<NAME>SHOP</STMTTRN>"
          "<STMTTRN><DTPOSTED>20621201<TRNAMT>-6.00<FITID>2<NAME>SHOP</STMTTRN>"
          "<LEDGERBAL><BALAMT>10.00<DTASOF>20621207</LEDGERBAL></STMTRS></OFX>")
    r = run(repo)
    (alert,) = alerts(r, "FUTURE DATE")
    assert "1 line and 1 balance dated" in alert and "(the first: 2062-12-01)" in alert and r.report["new"] == 1
    assert "2062" not in (repo / "books/imports/bank-2026.beancount").read_text(encoding="utf-8")


def test_peek_has_a_note_for_days_far_ahead(repo):
    def notes(day: dt.date) -> str:
        write(repo / "inbox/bank/a.csv", HEAD + f"{day:%m/%d/%Y},SHOP,1.00,\n" * 2)
        (f,) = ops.run("connectors.peek", {"root": str(repo), "path": "inbox/bank/a.csv"})["files"]
        return " ".join(f["notes"])
    today = dt.date.today()
    assert "FUTURE DATE" in notes(today + dt.timedelta(days=62))
    assert "FUTURE" not in notes(today + dt.timedelta(days=59))


# Any date of year 1 to 9999


DAYS = ["0001-01-01", "0001-12-31", "0999-06-15", "1582-10-15", "1899-12-31", "1969-12-31", "2026-12-01", "9999-01-01",
        "9999-12-31"]


@pytest.mark.parametrize("kind", ["csv", "ofx", "qif"])
def test_no_date_of_a_bank_file_ends_an_import_with_an_error(repo, kind):
    if kind == "csv":
        sources(repo, step("bank", ["inbox/bank/*.csv"], options={"date_format": "%Y-%m-%d"}))
        texts = [f"Date,Desc,Amount\n{d},SHOP,1.00\n" for d in DAYS]
    elif kind == "ofx":
        sources(repo, step("bank", ["inbox/bank/*.ofx"], connector="ofx", key="checking-1234"))
        texts = ["<OFX><STMTRS><CURDEF>USD<BANKACCTFROM><ACCTID>991234<ACCTTYPE>CHECKING</BANKACCTFROM><STMTTRN>"
                 f"<DTPOSTED>{d.replace('-', '')}<TRNAMT>-5.00<FITID>{n}<NAME>SHOP</STMTTRN><LEDGERBAL><BALAMT>1.00"
                 "<DTASOF>"
                 f"{d.replace('-', '')}</LEDGERBAL></STMTRS></OFX>" for n, d in enumerate(DAYS)]
    else:
        sources(repo, step("bank", ["inbox/bank/*.qif"], connector="qif"))
        texts = [f"!Type:Bank\nD{d}\nT-5.00\nPSHOP\n^\n" for d in DAYS]
    for text in [*texts, *(["\n".join(texts)] if kind == "qif" else [])]:
        for old in (repo / "inbox/bank").glob("*") if (repo / "inbox/bank").exists() else ():
            old.unlink()
        write(repo / f"inbox/bank/a.{kind}", text)
        r = run(repo)
        lines = text.count("SHOP")
        named = " ".join(r.report["alerts"])
        assert r.report.get("new", 0) + r.report.get("dupes", 0) == lines or "NOT OPEN" in named \
            or "FUTURE DATE" in named or "BAD ROWS" in named, (text, r.report)


@pytest.mark.parametrize("day", DAYS)
def test_no_date_of_a_book_ends_the_view_or_the_export_with_an_error(repo, day):
    write(repo / "books/2026.beancount", f'{day} open Assets:Old USD\n{day} open Income:Old USD\n'
                                         f'{day} * "Shop"\n  Assets:Old  1.00 USD\n  Income:Old\n')
    d = view.view_data(repo, "home", today=dt.date(2026, 12, 7))
    assert view.render_html(d).startswith("<!") and d["ok"]
    out = ops.run("export.summary", {"root": str(repo)})
    assert out["ok"] and out["income_statement"]["income_total"] == "1.00"
    (repo / "books/2026.beancount").write_text("", encoding="utf-8")
    write(repo / "books/2026.beancount", f'{day} * "Shop"\n  Assets:Bank:Checking  1.00 USD\n  Income:Uncategorized\n')
    assert view.view_data(repo, "home", today=dt.date(2026, 12, 7))["ok"]


def test_the_export_refuses_a_day_before_1900_in_plain_words(repo):
    for data in ({"since": "0001-01-01"}, {"until": "1899-12-31"}, {"since": "1899-12-31", "until": "2026-01-01"}):
        with pytest.raises(OpError, match="is before 1900-01-01"):
            ops.run("export.summary", {"root": str(repo), **data})
    assert ops.run("export.summary", {"root": str(repo), "since": "9999-12-01", "until": "9999-12-31"})["ok"]
    assert export.month_end((9999, 12)) == dt.date(9999, 12, 31) and export.month_end((2024, 2)).day == 29
    assert export.month_end((1, 1)) == dt.date(1, 1, 31)


# The lines of a ledger file are the lines that Beancount counts


ODD = {"U+2028": "\u2028", "U+2029": "\u2029", "U+0085": "\x85", "form feed": "\f", "vertical tab": "\v"}


def test_file_lines_split_at_a_line_feed_only():
    text = "a\u2028b\r\nc\fd\n\ne"
    assert file_lines(text) == ["a\u2028b\r\n", "c\fd\n", "\n", "e"] and "".join(file_lines(text)) == text
    assert file_lines("") == [] and file_lines("a\n") == ["a\n"] and file_lines("\n") == ["\n"]


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
@pytest.mark.parametrize("char", ODD)
def test_an_entry_with_an_odd_character_and_the_ones_after_it_can_be_edited_and_split(repo, char, eol):
    c = ODD[char]
    year = repo / "books/2026.beancount"
    before = (f'2026-02-01 ! "Shop{c}One" "a{c}b"\n  Expenses:Uncategorized  5.00 USD\n'
              '  Assets:Bank:Checking  -5.00 USD\n\n'
              '2026-02-02 ! "Shop Two" "x"\n  Expenses:Uncategorized  6.00 USD\n  Assets:Bank:Checking  -6.00 USD\n'
              ).replace("\n", eol)
    write(year, before)

    def ids() -> dict:
        items = ops.run("review.list", {"root": str(repo)})["items"]
        return {i["date"]: i["tx_id"] for i in items}
    done = ops.run("review.decide", {"root": str(repo), "dry_run": False, "decisions": [
        {"tx_id": ids()["2026-02-01"], "account": "Expenses:Groceries"}]})
    assert done["written"], done
    done = ops.run("tx.edit", {"root": str(repo), "dry_run": False, "tx_id": ids()["2026-02-02"], "splits": [
        {"account": "Expenses:Groceries", "amount": "2.00"}, {"account": "Expenses:Groceries", "amount": "4.00"}]})
    assert done["written"], done
    after = year.read_bytes().decode("utf-8")
    assert f'"Shop{c}One" "a{c}b"' in after and "Uncategorized" not in after
    assert after.count("\r\n") == (after.count("\n") if eol == "\r\n" else 0)
    assert loader.load_file(str(repo / "books/main.beancount"))[1] == []


def test_the_scan_for_forbidden_lines_still_sees_every_line_end():
    for c in [*ODD.values(), "\r", "\n"]:
        with pytest.raises(OpError, match="refused|parse"):
            core.parse_block(f'2026-02-01 * "Shop" "a{c}include \\"x.beancount\\""\n  Assets:A  1 USD\n  Assets:B\n')


# Import-ids


def test_a_long_id_is_never_cut_and_two_long_ids_stay_two_lines(repo):
    sources(repo, step("bank", ["inbox/bank/*.csv"], options={"columns": {**CSV["options"]["columns"], "id": "Id"}}))
    long = "A" * 300
    write(repo / "inbox/bank/a.csv", f"Date,Desc,Amount,Id\n12/01/2026,A,1.00,{long}1\n12/01/2026,A,1.00,{long}2\n")
    assert run(repo).report["new"] == 2 and run(repo).report["dupes"] == 2


def test_an_id_cell_has_no_control_character_and_ordinary_ids_do_not_change():
    for same in ("T-1", "4111 2222", "a  b", "é-1/2", "ID_9" * 60, "x\u200by"):
        assert line_id(same) == same  # As in 0.6.0.
    raw = ["a\nb", "a\tb", "a\u2028b", "a\x85b", "a\x00b", "a b"]
    assert len({line_id(r) for r in raw}) == len(raw)
    assert not [c for r in raw for c in line_id(r) if unicodedata.category(c) in ("Cc", "Zl", "Zp")]


@pytest.mark.parametrize("cell", ["A\tB", "A\u2028B", "A\x85B", "A\nB"])
def test_a_line_that_0_6_0_booked_with_an_odd_id_is_known(repo, cell):
    """0.6.0 wrote the raw id cell into the ledger (a line feed as a space). The new id is clean, and the line is not
    imported a second time, under any of its ids."""
    sources(repo, step("bank", ["inbox/bank/*.csv"], options={"columns": {**CSV["options"]["columns"], "id": "Id"}}))
    write(repo / "inbox/bank/a.csv", f'Date,Desc,Amount,Id\n12/01/2026,A,1.00,"{cell}"\n')
    old = cell.replace("\n", " ")
    write(repo / "books/imports/bank-2026.beancount", f'2026-12-01 ! "A"\n  import-id: "csv:default/{old}"\n'
          "  Assets:Bank:Checking  1.00 USD\n  Income:Uncategorized  -1.00 USD\n")
    r = run(repo)
    assert r.report.get("new", 0) == 0 and r.report["dupes"] == 1
    (repo / "books/imports/bank-2026.beancount").unlink()
    assert run(repo).report["new"] == 1 and run(repo).report["dupes"] == 1


INVISIBLE = "\u200e\ufeff\u200b\u00ad\u202e"
SIGNS = 'Joint\u200e Check\ufeffing'
LONG = "B" * 79 + " tail"  # An 80-character cut that ends on a space.
ID_FILES = {
    "csv": (CsvFile, "Date,Desc,Amount,Acct\n"
            f"12/01/2026,CAFÉ\u200b SHOP,1.00,{SIGNS}\n12/02/2026,\u202eB,2.00,{LONG}\n",
            {**CSV["options"], "columns": {**CSV["options"]["columns"], "account": "Acct"}}),
    "ofx": (Ofx, "<OFX><STMTRS><CURDEF>USD<BANKACCTFROM><ACCTID>0012\u200e34<ACCTTYPE>CHECK\u200eING</BANKACCTFROM>"
            "<STMTTRN><DTPOSTED>20261201<TRNAMT>-5.00<FITID>F\u200b1<NAME>A</STMTTRN>"
            "<STMTTRN><DTPOSTED>20261202<TRNAMT>-6.00<NAME>SH\u00adOP<MEMO>m\ufeff</STMTTRN>"
            "<STMTTRN><DTPOSTED>20261203<TRNAMT>-7.00<FITID>F2<NAME>X</STMTTRN>"
            "<STMTTRN><DTPOSTED>20261203<TRNAMT>-7.00<FITID>F2<NAME>X\u200b</STMTTRN></STMTRS></OFX>", {}),
    "qif": (Qif, f"!Account\nN{SIGNS}\n^\n!Type:Bank\nD12/01/2026\nT-5.00\nPSH\u00adOP\nN1\u200b\n^\n"
                 "D12/02/2026\nT-6.00\nP\u200b\nMmemo\ufeff\nL[Sav\u200eings]\n^\n", {}),
}
# What 0.6.0 gave for these files (made with 0.6.0, not with this code).
PINNED = {
    "csv": [
        ["csv:Joint\u200e Check\ufeffing/sha256:18940486d3b192f5",
         "Joint\u200e Check\ufeffing"],
        ["csv:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB /sha256:ef0d23c70e1a5650",
         "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB "],
    ],
    "ofx": [
        ["ofx:check\u200eing-2\u200e34/F\u200b1",
         "check\u200eing-2\u200e34"],
        ["ofx:check\u200eing-2\u200e34/sha256:9ab2c504c98295f9",
         "check\u200eing-2\u200e34"],
        ["ofx:check\u200eing-2\u200e34/F2",
         "check\u200eing-2\u200e34"],
        ["ofx:check\u200eing-2\u200e34/F2-2",
         "check\u200eing-2\u200e34"],
    ],
    "qif": [
        ["qif:Joint\u200e Check\ufeffing/sha256:30e51bf553d1f010",
         "Joint\u200e Check\ufeffing"],
        ["qif:Joint\u200e Check\ufeffing/sha256:e794aaaf600aad88",
         "Joint\u200e Check\ufeffing"],
    ],
}


def ids_of(kind: str) -> list:
    cls, text, options = ID_FILES[kind]
    probe = batch(cls, kind, text, **options)
    refs = sorted({i.split(":", 1)[1].rsplit("/", 1)[0] for i in probe.seen})
    found = batch(cls, kind, text, **options, accounts={r: {"account": "Assets:Cash"} for r in refs})
    return [[t.import_id, t.account_ref] for t in found.txns]


@pytest.mark.parametrize("kind", ID_FILES)
def test_the_import_ids_are_those_of_0_6_0(kind):
    assert ids_of(kind) == PINNED[kind]


@pytest.mark.parametrize("kind", ID_FILES)
def test_the_ids_and_the_refs_do_not_follow_the_display_text(kind, monkeypatch):
    """clean_text is for a person to read and may change. Here it takes invisible characters out: no id, no hash and no
    account ref moves, and a mapping or ignore_accounts with the key as an alert shows it still finds the account."""
    before = ids_of(kind)
    real = connectors.clean_text

    def display(value, limit=200):
        text = "".join(c for c in str(value or "") if unicodedata.category(c) not in ("Cf", "Cs", "Co"))
        return real(text, limit)
    from bookbot.connectors import identity, post
    for module in (connectors, csvfile, ofx, qif, identity, post):
        monkeypatch.setattr(module, "clean_text", display)
    assert ids_of(kind) == before == PINNED[kind]
    cls, text, options = ID_FILES[kind]
    got = batch(cls, kind, text, **options, accounts={display(r): {"account": "Assets:Cash"} for _, r in before})
    assert [[t.import_id, t.account_ref] for t in got.txns] == before and not [a for a in got.alerts if "MAPPED" in a]
    shown = "".join((t.payee or "") + t.narration for t in got.txns)
    assert not set(shown) & set(INVISIBLE)
    left = batch(cls, kind, text, **options, ignore_accounts=[display(r) for _, r in before])
    assert left.txns == [] and left.seen == got.seen and not [a for a in left.alerts if "MAPPED" in a]


def test_peek_shows_the_account_key_that_the_ofx_connector_uses(repo):
    write(repo / "inbox/bank/a.ofx", "<OFX><STMTRS><CURDEF>USD<BANKACCTFROM><ACCTID>00 991234<ACCTTYPE> checking\t"
          "</BANKACCTFROM><STMTTRN><DTPOSTED>20261201<TRNAMT>-5.00<FITID>1<NAME>A</STMTTRN></STMTRS></OFX>")
    text = (repo / "inbox/bank/a.ofx").read_text(encoding="utf-8")
    (key,) = ops.run("connectors.peek", {"root": str(repo), "path": "inbox/bank/a.ofx"})["files"][0]["account_keys"]
    (line,) = batch(Ofx, "ofx", text, accounts={key: {"account": "Assets:Cash"}}).txns
    assert line.account_ref == key == "checking-1234"
    assert peek.ofx_format.account_kind is ofx.account_kind  # One function makes both.


def test_the_identity_text_is_the_clean_text_of_0_6_0():
    assert identity_text(" a\x00\tb \u2028 c ") == "a b c" and identity_text("x" * 79 + " yz", 80) == "x" * 79 + " "
    assert identity_text("a\u200eb\ufeff") == "a\u200eb\ufeff" and identity_text(None) == ""


# The header names that connectors.peek shows


def test_a_header_name_that_the_preset_does_not_know_must_look_like_a_name(repo):
    names = ["Transaction Date", "Description", "Category", "Type", "Amount", "Memo", "Card of Ann: 12 Elm St",
             "Note 2026"]
    write(repo / "inbox/bank/a.csv", ",".join(names) + "\n" + "12/01/2026,SHOP,Food,Sale,-1.00,,x,y\n" * 2)
    f = ops.run("connectors.peek", {"root": str(repo), "path": "inbox/bank/a.csv"})["files"][0]
    assert "chase-card" in f["suggested_presets"] and f["columns"] == [*names[:6], "(name hidden)", "(name hidden)"]
    assert "Ann" not in json.dumps(f)
