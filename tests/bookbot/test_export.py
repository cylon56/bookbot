"""export.summary (read only, on every surface) and `bookbot export --out DIR` (the command line only).

- A text cell of a CSV that a spreadsheet would read as a formula (= + - @, a tab, a CR at its start) gets a leading
  ', so a payee from a bank file can never run in Excel. Amounts stay plain numbers.
- summary.html has no script, loads nothing, and escapes every value.
- The files are 0600 on POSIX, written in one step, and never into .git, the books folder itself, a hidden folder or
  the ledger folder of a book.
- The period says whether it is locked; a waiting line and an unpriced amount are warnings, never hidden.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
from pathlib import Path

import pytest

from bookbot import export, ops
from bookbot.catalog import load_operations
from bookbot.edit import core
from bookbot.mcp import household
from bookbot.testing import copy_repo, make_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"

LEDGER = r"""2026-01-01 open Assets:Cash USD
2026-01-01 open Income:Job USD
2026-01-01 open Expenses:Medical USD
2026-01-01 open Expenses:Taxes:State USD
2026-01-01 open Expenses:Uncategorized

2026-01-10 * "Job" "Pay"
  Assets:Cash        100.00 USD
  Income:Job        -100.00 USD

2026-02-03 * "=HYPERLINK(\"http://evil.example\",\"x\")" "+cmd|' /C calc'!A0" #medical
  Expenses:Medical    12.50 USD
  Assets:Cash        -12.50 USD

2026-02-04 * "<script>alert(1)</script>" "<img src=x onerror=alert(2)>" #medical
  Expenses:Medical     3.00 USD
  Assets:Cash         -3.00 USD

2026-02-05 * "@SUM(A1)" "-2+3" #medical
  Expenses:Medical     1.25 USD
  Assets:Cash         -1.25 USD

2026-02-06 * "State" "Tax"
  Expenses:Taxes:State 10.00 USD
  Assets:Cash        -10.00 USD

2026-02-07 ! "Mystery" "?"
  Expenses:Uncategorized 4.00 USD
  Assets:Cash         -4.00 USD
"""


@pytest.fixture
def repo(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER})
    load_operations(root)
    return root


def export_cli(capsys, *argv) -> tuple[int, dict]:
    code = export.main([*map(str, argv), "--json"])
    out = capsys.readouterr().out
    return code, json.loads(out)


def read_csv(path: Path) -> list[list[str]]:
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))


# Formula injection


@pytest.mark.parametrize("text, safe", [
    ("=1+1", "'=1+1"), ("+cmd", "'+cmd"), ("-2+3", "'-2+3"), ("@SUM(A1)", "'@SUM(A1)"), ("\tTab", "'\tTab"),
    ("\rCR", "'\rCR"), ("Corner Market", "Corner Market"), ("", ""), (None, ""), ("a=b", "a=b"),
    (" =1+1", "' =1+1"), ("\n=1+1", "'\n=1+1"), ("\uff1d1+1", "'\uff1d1+1"), ("\u00a0\u200b@x", "'\u00a0\u200b@x"),
    ("\ufeff-2", "'\ufeff-2"), ("\uff0bcmd", "'\uff0bcmd"), ("x;=HYPERLINK(1)", "x;=HYPERLINK(1)"),
    ("  Plain", "  Plain"),
])
def test_safe_cell_neutralizes_a_formula_start(text, safe):
    assert export.safe_cell(text) == safe


def test_amount_columns_stay_plain_numbers_and_text_is_quoted():
    text = export.csv_text(["name", "amount", "line"], [["-cash", "-12.50", 7], ["x;=HYPERLINK(1)", "", 8]], {1, 2})
    assert text.splitlines() == ['"name","amount","line"', '"\'-cash",-12.50,7', '"x;=HYPERLINK(1)","",8']
    # A spreadsheet that splits on ";" (a European locale) keeps the quoted cell whole.
    import csv as _csv
    assert next(_csv.reader(io.StringIO(text.splitlines()[2]), delimiter=";"))[0] == "x;=HYPERLINK(1),\"\",8"


def test_export_writes_five_files_and_no_cell_can_run_as_a_formula(repo, tmp_path, capsys):
    out = tmp_path / "cpa"
    code, res = export_cli(capsys, "--root", repo, "--year", "2026", "--out", out)
    assert code == 0 and res["ok"]
    assert sorted(Path(p).name for p in res["files"]) == sorted([*export.FILES, "waiting-lines.csv"])
    items = read_csv(out / "tagged-items.csv")
    assert items[0] == ["date", "payee", "narration", "account", "amount", "currency", "converted_amount",
                        "price_used", "tags", "file", "line"]
    assert items[-1][:2] == ["Subtotal", "#medical"] and items[-1][6] == "16.75"  # The subtotal of the tag.
    items = items[:-1]
    by_payee = {row[1]: row for row in items[1:]}
    assert "'=HYPERLINK(\"http://evil.example\",\"x\")" in by_payee
    assert by_payee["'=HYPERLINK(\"http://evil.example\",\"x\")"][2] == "'+cmd|' /C calc'!A0"
    assert by_payee["'@SUM(A1)"][2] == "'-2+3" and by_payee["'@SUM(A1)"][4] == "1.25"
    for path in out.glob("*.csv"):
        for row in read_csv(path)[1:]:
            for cell in row:
                if cell[:1] in export.UNSAFE_START:
                    assert cell.lstrip("-").replace(".", "", 1).isdigit(), (path.name, cell)  # A number only.
    statement = read_csv(out / "income-statement.csv")
    assert ["Net income", "Income less expenses", "69.25", "USD"] in statement
    spending = read_csv(out / "monthly-spending.csv")
    taxes = next(row for row in spending if row[0] == "Taxes")
    assert taxes[-1] == "10.00" and spending[-1][0] == "Total expenses (income-statement.csv)"
    assert (out / "income-statement.csv").read_bytes().count(b"\r") == 0  # LF only.


def test_summary_html_is_static_and_escapes_every_value(repo, tmp_path, capsys):
    out = tmp_path / "cpa"
    export_cli(capsys, "--root", repo, "--year", "2026", "--out", out)
    page = (out / "summary.html").read_text(encoding="utf-8")
    assert "<script" not in page and "<img" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page and "&lt;img src=x onerror=alert(2)&gt;" in page
    assert f'<meta http-equiv="Content-Security-Policy" content="{export.CSP}">' in page
    assert "base-uri 'none'" in page and "form-action 'none'" in page
    assert "@media print" in page and "http://" not in page.replace("http://evil.example", "")
    assert "Open (draft — not locked)" in page


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_files_are_private(repo, tmp_path, capsys):
    out = tmp_path / "cpa"
    export_cli(capsys, "--root", repo, "--year", "2026", "--out", out)
    assert {oct(p.stat().st_mode & 0o777) for p in out.iterdir()} == {"0o600"}
    assert oct(out.stat().st_mode & 0o777) == "0o700"
    assert not [p for p in out.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("where", [".git/cpa", "", "home", ".claude/cpa"])
def test_export_refuses_a_protected_folder(repo, capsys, where):
    target = repo / where if where else repo
    before = sorted(p.relative_to(repo) for p in repo.rglob("*"))
    code, res = export_cli(capsys, "--root", repo, "--year", "2026", "--out", target)
    assert code == 2 and not res["ok"] and "Nothing was written" in res["error"]
    assert sorted(p.relative_to(repo) for p in repo.rglob("*")) == before


def test_export_refuses_a_file_and_a_link(repo, tmp_path, capsys):
    a_file = tmp_path / "a-file"
    a_file.write_text("x", encoding="utf-8")
    code, res = export_cli(capsys, "--root", repo, "--out", a_file)
    assert code == 2 and "is a file" in res["error"]
    out = tmp_path / "cpa"
    out.mkdir()
    secret = repo / "books.yaml"
    try:
        (out / "summary.html").symlink_to(secret)
    except OSError:
        pytest.skip("no symlinks here")
    code, res = export_cli(capsys, "--root", repo, "--out", out)
    assert code == 2 and "is a link" in res["error"]
    assert "books:" in secret.read_text(encoding="utf-8")


def test_a_second_export_replaces_the_files(repo, tmp_path, capsys):
    out = tmp_path / "cpa"
    assert export_cli(capsys, "--root", repo, "--year", "2026", "--out", out)[0] == 0
    assert export_cli(capsys, "--root", repo, "--year", "2026", "--tag", "medical", "--out", out)[0] == 0
    assert len(read_csv(out / "tagged-items.csv")) == 5  # The header, 3 lines, the subtotal of #medical.


@pytest.mark.parametrize("data, error", [
    ({"year": 2026, "since": "2026-01-01"}, "not both"),
    ({"tags": ["#medical"]}, "no '#'"),
    ({"since": "2026-03-01", "until": "2026-02-01"}, "is after until"),
    ({"since": "2026-13-01"}, "must be a date"),
    ({"year": 1500}, "greater than or equal"),
    ({"out": "/tmp/x"}, "Extra inputs are not permitted"),  # The MCP tool cannot name a path.
])
def test_bad_input_is_an_error(repo, data, error):
    with pytest.raises(ops.OpError, match=error):
        ops.run("export.summary", {"root": str(repo), **data})


def test_the_cli_says_a_bad_input_in_plain_words(repo, tmp_path, capsys):
    code, res = export_cli(capsys, "--root", repo, "--tag", "#medical", "--out", tmp_path / "cpa")
    assert code == 2 and "no '#'" in res["error"] and not (tmp_path / "cpa").exists()
    assert export.main(["--root", str(repo), "--year", "2026", "--since", "2026-01-01", "--out",
                        str(tmp_path / "cpa")]) == 2
    assert "not both" in capsys.readouterr().err


# The numbers and the status


def test_summary_of_an_open_year_with_a_waiting_line(repo):
    s = ops.run("export.summary", {"root": str(repo), "tags": ["medical"]})
    assert s["period_label"] == "2026" and (s["since"], s["until"]) == ("2026-01-01", "2026-12-31")
    assert (s["period_locked"], s["period_status"], s["waiting_count"]) == (False, "Open (draft — not locked)", 1)
    st = s["income_statement"]
    assert (st["income_total"], st["expenses_total"], st["net_income"]) == ("100.00", "30.75", "69.25")
    assert s["monthly_spending"]["grand_total"] == "20.75" and s["monthly_spending"]["taxes_total"] == "10.00"
    assert s["balance_sheet"]["net_worth"] == "69.25"
    assert len(s["tagged_items"]) == 3 and s["available_tags"] == ["medical"]
    assert any("wait for a decision" in w or "waits for a decision" in w for w in s["warnings"])
    assert any("not locked" in w for w in s["warnings"])


def test_a_locked_year_is_verified_and_an_open_one_is_a_draft(tmp_path):
    root = copy_repo(FIXTURE, tmp_path / "repo")
    (root / ".git").mkdir()
    load_operations(root)
    locked = ops.run("export.summary", {"root": str(root), "book": "home", "year": 2024})
    assert (locked["period_locked"], locked["period_status"]) == (True, "Locked (verified)")
    assert not any("not locked" in w for w in locked["warnings"])
    draft = ops.run("export.summary", {"root": str(root), "book": "home", "year": 2025})
    assert (draft["period_locked"], draft["period_status"]) == (False, "Open (draft — not locked)")
    # A change of the locked year breaks the lock: the period is still locked, but not verified.
    path = root / "home/ledger/2024.beancount"
    path.write_text(path.read_text(encoding="utf-8").replace("86.40", "86.41"), encoding="utf-8", newline="\n")
    broken = ops.run("export.summary", {"root": str(root), "book": "home", "year": 2024})
    assert (broken["period_locked"], broken["period_status"]) == (False, export.FAILED)
    assert any("does not hold" in w for w in broken["warnings"])


def test_an_empty_book_gives_zeros_for_this_year(tmp_path, monkeypatch):
    import datetime as dt

    root = make_repo(tmp_path / "books")
    monkeypatch.setattr(core, "today", lambda: dt.date(2027, 3, 4))
    s = ops.run("export.summary", {"root": str(root)})
    assert s["period_label"] == "2027" and s["income_statement"]["net_income"] == "0.00"
    assert s["balance_sheet"]["assets"] == [] and s["tagged_items"] == []


def test_a_book_with_no_operating_currency_is_an_error(tmp_path):
    root = make_repo(tmp_path / "books")
    main = root / "main/main.beancount"
    main.write_text(main.read_text(encoding="utf-8").replace('option "operating_currency" "USD"\n', ""),
                    encoding="utf-8", newline="\n")
    with pytest.raises(ops.OpError, match="operating currency"):
        ops.run("export.summary", {"root": str(root)})


def test_amounts_are_exact_with_two_places_at_least():
    from decimal import Decimal

    assert [export.amt(Decimal(x)) for x in ("352.0000", "1.23456", "0", "-0.00", "5", "-12.5")] == [
        "352.00", "1.23456", "0.00", "0.00", "5.00", "-12.50"]


# The surfaces


def test_export_summary_reads_only_and_the_writer_is_not_an_operation(repo):
    spec = ops._REGISTRY["export.summary"]
    assert not spec.writes and spec.ui == "Tax & CPA summary" and spec.on("mcp") and spec.on("ui")
    assert set(spec.input.model_fields) == {"book", "year", "since", "until", "tags", "root"}
    assert "export_summary" in household.READ_TOOLS
    assert not [name for name in ops._REGISTRY if name == "export" or name.startswith("export.") and
                name != "export.summary"]
    source = Path(export.__file__).read_text(encoding="utf-8")
    assert "webbrowser" not in source and "subprocess" not in source


def test_bookbot_export_runs_from_the_main_command(repo, tmp_path, monkeypatch, capsys):
    from bookbot.__main__ import main

    monkeypatch.setattr(sys, "argv", ["bookbot", "export", "--root", str(repo), "--out", str(tmp_path / "cpa")])
    assert main() == 0
    out = capsys.readouterr().out
    assert "Wrote 7 files" in out and "print it to PDF" in out  # 6 files and waiting-lines.csv.
    assert (tmp_path / "cpa/summary.html").is_file() and os.listdir(tmp_path / "cpa")


def test_a_period_is_at_most_ten_years(repo):
    with pytest.raises(ops.OpError, match="the most is 120"):
        ops.run("export.summary", {"root": str(repo), "since": "2010-01-01", "until": "2026-12-31"})
    ok = ops.run("export.summary", {"root": str(repo), "since": "2017-01-01", "until": "2026-12-31"})
    assert len(ok["monthly_spending"]["months"]) == export.MAX_MONTHS


def test_the_valuation_basis_is_stated(repo, tmp_path, capsys):
    out = tmp_path / "cpa"
    export_cli(capsys, "--root", repo, "--year", "2026", "--out", out)
    sheet = read_csv(out / "balance-sheet.csv")
    note = sheet[-1]
    assert note[0] == "Note" and "market value at the last price on or before 2026-12-31" in note[1]
    assert "unrealized gain shows in net worth, not in net income" in note[1]
    page = (out / "summary.html").read_text(encoding="utf-8")
    assert "market value at the last price on or before 2026-12-31" in page
    assert "converted to USD at the price of their own date" in page


def test_print_style_resets_the_colors_to_dark_on_white():
    printing = export.REPORT_CSS.split("@media print")[1]
    assert "--bg: #ffffff" in printing and "--fg: #111111" in printing


def test_an_export_inside_the_repo_that_git_does_not_ignore_warns(repo, capsys):
    code, res = export_cli(capsys, "--root", repo, "--year", "2026", "--out", repo / "cpa-2026")
    assert code == 0 and res["warnings"][0].startswith("this export folder is inside your git repo")
    assert export.main(["--root", str(repo), "--year", "2026", "--out", str(repo / "cpa-2026")]) == 0
    assert "Warning: this export folder is inside your git repo and not gitignored" in capsys.readouterr().out
    (repo / ".gitignore").write_text("cpa-*/\n", encoding="utf-8", newline="\n")
    code, res = export_cli(capsys, "--root", repo, "--year", "2026", "--out", repo / "cpa-2027")
    assert code == 0 and not any("git repo" in w for w in res["warnings"])


def test_an_export_outside_the_repo_does_not_warn(repo, tmp_path, capsys):
    code, res = export_cli(capsys, "--root", repo, "--year", "2026", "--out", tmp_path / "cpa")
    assert code == 0 and not any("git repo" in w for w in res["warnings"])


def test_one_load_error_is_singular(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER + "2026-03-01 balance Assets:Cash 1.00 USD\n"})
    s = ops.run("export.summary", {"root": str(root)})
    assert any("1 load error " in w for w in s["warnings"]) and not any("1 load errors" in w for w in s["warnings"])


@pytest.mark.parametrize("flag", ["--allow", "--js", "--yea"])
def test_a_shortened_flag_is_refused_and_writes_nothing(repo, tmp_path, capsys, flag):
    """--allow for --allow-unverified: a short form must never turn off a check."""
    out = tmp_path / "cpa"
    with pytest.raises(SystemExit) as e:
        export.main(["--root", str(repo), "--out", str(out), flag, *(["2026"] if flag == "--yea" else [])])
    assert e.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err and not out.exists()
