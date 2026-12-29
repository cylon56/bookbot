"""`bookbot init DIR --household --demo`: an invented household that reads as a real one, the same bytes for the same
last day, and the first minutes of a household book (its title, the accounts that open the year before)."""

import datetime as dt
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from beancount import loader
from beancount.core import data

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.starter import InitError, household_demo, init

END = dt.date(2026, 12, 17)


def files_of(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def demo(tmp_path, end=END, name="home") -> Path:
    root = tmp_path / name
    out = init(root, demo=True, household=True, demo_end=end)
    assert out["ok"], out
    assert out["demo_days"] == [household_demo.first_day(end).isoformat(), end.isoformat()]
    load_operations(root)
    return root


def ledger(root):
    entries, errors, options = loader.load_file(str(root / "books/personal/main.beancount"))
    assert errors == []
    return entries, options


def transactions(root):
    return [e for e in ledger(root)[0] if isinstance(e, data.Transaction)]


@pytest.mark.parametrize("end", [END, dt.date(2027, 1, 1), dt.date(2028, 2, 29), dt.date(2026, 3, 31)])
def test_the_demo_passes_the_checks_and_has_no_entry_after_its_last_day(tmp_path, end):
    root = demo(tmp_path, end)
    assert ops.run("check.all", {"root": str(root)})["ok"]
    entries, _ = ledger(root)
    dated = [e for e in entries if not isinstance(e, data.Open)]
    first = household_demo.first_day(end)
    assert first == dt.date(end.year - (end.month <= 6), (end.month - 7) % 12 + 1, 1)  # Six months before.
    assert end - dt.timedelta(days=2) <= max(e.date for e in dated) <= end  # The newest waiting line: 2 days before.
    txns = transactions(root)
    assert min(t.date for t in txns) == first and max(t.date for t in txns) <= end
    opens = {e.date for e in entries if isinstance(e, data.Open)}
    assert opens == {dt.date(first.year - 1, 1, 1)}  # The year before the book's year.
    assert sorted(p.name for p in (root / "books/personal/years").iterdir()) == [
        f"{y}.beancount" for y in range(first.year, end.year + 1)]


def test_the_demo_has_the_settings_of_the_dashboards_with_no_place_for_a_real_name(tmp_path):
    from bookbot.dashboards import prefs

    root = demo(tmp_path)
    got = prefs.load(root / "books/personal" / prefs.FILE_NAME, root)
    assert got.state == "ok" and got.prefs.mixed_stores == [] and got.prefs.accounts == []
    spent = {p.account for t in transactions(root) for p in t.postings if p.account.startswith("Expenses:")}
    rows = {r["account"]: r["group"] for r in prefs.categories_of(sorted(spent), got.prefs)}
    assert rows["Expenses:Groceries"] == "food" and rows["Expenses:Gifts"] == "everything-else"


def test_each_account_of_the_demo_has_a_starting_balance(tmp_path):
    """So the pages of the demo show a net worth, and not the request to add the starting balances."""
    used, started = set(), set()
    for t in transactions(demo(tmp_path)):
        own = {p.account for p in t.postings if p.account.startswith(("Assets:", "Liabilities:"))}
        used |= own
        started |= own if any(p.account == "Equity:Opening-Balances" for p in t.postings) else set()
    assert used == started and len(used) == 4


def test_the_same_last_day_gives_the_same_bytes_in_another_process(tmp_path):
    here = files_of(demo(tmp_path, name="a"))
    env = {**os.environ, "TZ": "Pacific/Kiritimati", "LC_ALL": "C", "LANG": "C"}
    done = subprocess.run([sys.executable, "-m", "bookbot", "init", str(tmp_path / "b"), "--household", "--demo",
                           "--demo-end", END.isoformat(), "--json"], capture_output=True, text=True, timeout=300,
                          env=env, check=False, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    assert files_of(tmp_path / "b") == here
    assert all(b"\r\n" not in content for content in here.values())


def test_the_data_reads_as_one_household(tmp_path):
    root = demo(tmp_path)
    txns = transactions(root)
    text = (root / "books/personal/years/2026.beancount").read_text(encoding="utf-8")
    assert "VACHR" not in text and "IRAUSD" not in text
    # Opening balances, on the first day.
    [opening] = [t for t in txns if any(p.account == "Equity:Opening-Balances" for p in t.postings)]
    assert opening.date == dt.date(2026, 6, 1) and {p.account for p in opening.postings} == {
        "Assets:Bank:Checking", "Assets:Bank:Savings", "Assets:Cash", "Liabilities:CreditCard",
        "Equity:Opening-Balances"}
    # Five waiting lines, in the last two weeks, and one receipt split over three categories.
    waiting = [t for t in txns if t.flag == "!"]
    assert len(waiting) == 5 and all(END - t.date <= dt.timedelta(days=14) for t in waiting)
    assert all(any("Uncategorized" in p.account for p in t.postings) for t in waiting)
    [split] = [t for t in txns if sum(p.account.startswith("Expenses:") for p in t.postings) > 1]
    assert [(p.account, p.units.number) for p in split.postings] == [
        ("Expenses:Groceries", Decimal("61.35")), ("Expenses:Home-Supplies", Decimal("24.90")),
        ("Expenses:Personal", Decimal("18.49")), ("Liabilities:CreditCard", Decimal("-104.74"))]
    # No run of identical rents: each rent differs, and it names its month.
    rents = [t for t in txns if t.payee == "Juniper Lane Apartments"]
    assert len(rents) == 7 and len({t.postings[0].units.number for t in rents}) == 7
    assert [t.narration for t in rents][-1] == "Rent and water, December"
    # The amounts of a household: what comes in and goes out in each whole month.
    months: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for t in txns:
        if t is opening:
            continue
        for p in t.postings:
            root_name = p.account.split(":")[0]
            months[t.date.strftime("%Y-%m")][root_name] += p.units.number
    for month in ("2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"):
        income, spent = -months[month]["Income"], months[month]["Expenses"]
        assert Decimal(4300) < income < Decimal(4700), (month, income)
        assert Decimal(2500) < spent < Decimal(3600), (month, spent)
        assert Decimal("0.15") < (income - spent) / income < Decimal("0.45")
    # The card is paid in full each month: it owes at most about a month and a half of spending, never a credit.
    card = Decimal(0)
    for t in txns:
        card -= sum((p.units.number for p in t.postings if p.account == "Liabilities:CreditCard"), Decimal(0))
        assert Decimal(0) <= card < Decimal(2500), (t.date, card)


def test_no_name_or_number_is_of_a_real_account(tmp_path):
    """Invented names only, and no account number, real or realistic: no run of four digits in any text that is not a
    date or an amount."""
    root = demo(tmp_path)
    texts = [s for t in transactions(root) for s in (t.payee or "", t.narration)]
    texts += [line.split(",", 1)[1].rsplit(",", 1)[0] for line in
              (root / household_demo.INBOX).read_text(encoding="utf-8").splitlines()[1:]]
    assert texts and not [s for s in texts if re.search(r"\d{4}", s)]
    for path, content in files_of(root).items():
        if path.startswith(("books/personal/years/", "inbox/", "sources.yaml", "books/personal/rules/")):
            words = re.sub(r"\d{4}-\d{2}-\d{2}|-?\d+\.\d{2}|\{year\}|sha256|entries of \d{4}", "", content.decode())
            assert not re.search(r"\d{4}", words), path


def git_repo(root: Path) -> None:
    """The books in git, as the owner does it once: `git init`, a name and an email (in this repo: a test must not
    depend on the settings of the computer that runs it), then the first commit."""
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for args in (["config", "user.name", "Demo"], ["config", "user.email", "demo@example.com"],
                 ["config", "commit.gpgsign", "false"], ["add", "-A"], ["commit", "-q", "-m", "demo"]):
        subprocess.run(["git", "-C", str(root), *args], check=True)


def test_the_import_step_is_ready_and_the_sample_file_adds_new_lines(tmp_path):
    root = demo(tmp_path)
    git_repo(root)
    assert ops.run("review.list", {"root": str(root)})["count"] == 5
    dry = ops.run("pipeline.execute", {"root": str(root), "only": ["everyday-card"]})
    [step] = dry["previews"]
    assert "would add 5 new lines" in step["summary"] and step["waits"] == 2
    real = ops.run("pipeline.execute", {"root": str(root), "only": ["everyday-card"], "dry_run": False,
                                        "commit": True})
    assert real["ok"], real
    added = (root / "books/personal/imports/2026.beancount").read_text(encoding="utf-8")
    assert added.count("import-id: ") == 5 and 'rule: "groceries"' in added and "WILDMERE BOOKS" in added
    assert ops.run("review.list", {"root": str(root)})["count"] == 7
    again = ops.run("pipeline.execute", {"root": str(root), "only": ["everyday-card"], "dry_run": False,
                                         "commit": True})
    assert again["ok"]
    assert (root / "books/personal/imports/2026.beancount").read_text(encoding="utf-8") == added
    assert ops.run("check.all", {"root": str(root)})["ok"]


def test_an_import_on_a_computer_where_git_knows_no_name_says_so_and_keeps_nothing(tmp_path, monkeypatch):
    """A first-time household: git has no name and email yet (the case of a new computer, and of CI). The import
    writes nothing, says in plain words what to do, and the next run reads the same lines."""
    root = demo(tmp_path)
    git_repo(root)
    for key in ("user.name", "user.email"):
        subprocess.run(["git", "-C", str(root), "config", "--unset", key], check=True)
    empty = tmp_path / "empty-profile"
    empty.mkdir()
    for name, value in (("HOME", str(empty)), ("USERPROFILE", str(empty)), ("XDG_CONFIG_HOME", str(empty)),
                        ("GIT_CONFIG_GLOBAL", str(empty / "gitconfig")), ("GIT_CONFIG_NOSYSTEM", "1")):
        monkeypatch.setenv(name, value)
    for name in ("EMAIL", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    subprocess.run(["git", "-C", str(root), "config", "user.useConfigOnly", "true"], check=True)
    before = {p: p.read_bytes() for p in (root / "books").rglob("*.beancount")}
    real = ops.run("pipeline.execute", {"root": str(root), "only": ["everyday-card"], "dry_run": False,
                                        "commit": True})
    assert not real["ok"] and real["status"] == "failed"
    assert real["summary"].startswith("Nothing was saved: git does not know who you are; run these two commands once")
    assert {p: p.read_bytes() for p in (root / "books").rglob("*.beancount")} == before
    status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True,
                            encoding="utf-8", check=True).stdout
    assert status == ""
    dry = ops.run("pipeline.execute", {"root": str(root), "only": ["everyday-card"]})
    assert "would add 5 new lines" in dry["previews"][0]["summary"]


@pytest.mark.parametrize("title", ['Our "money"', "Back\\slash\\", "{{year}} and {{name}}", "Café & Söhne",
                                   "ends with \\"])
def test_a_title_with_a_quote_or_a_backslash_breaks_no_file(tmp_path, title):
    root = tmp_path / "books"
    assert init(root, year=2026, household=True, title=title)["ok"]
    _, options = ledger(root)
    assert options["title"] == title
    assert yaml.safe_load((root / "books.yaml").read_text(encoding="utf-8"))["books"]["personal"]["entity"] == title
    load_operations(root)
    assert ops.run("check.all", {"root": str(root)})["ok"]


@pytest.mark.parametrize("title", ["a\nb", "a\rb", "tab\there", "line\u2028sep", "zero\u200bwidth", "", "   ",
                                   "x" * 81])
def test_a_title_with_a_line_break_or_an_invisible_character_is_refused(tmp_path, title):
    with pytest.raises(InitError, match="title"):
        init(tmp_path / "books", year=2026, title=title)
    assert not (tmp_path / "books").exists()


def test_the_title_on_the_command_line(tmp_path):
    done = subprocess.run([sys.executable, "-m", "bookbot", "init", str(tmp_path / "b"), "--title", 'The "Lee" home',
                           "--year", "2026", "--json"], capture_output=True, text=True, timeout=120, check=False,
                          encoding="utf-8")
    assert done.returncode == 0 and json.loads(done.stdout)["ok"]
    assert 'option "title" "The \\"Lee\\" home"' in (tmp_path / "b/books/personal/main.beancount").read_text(
        encoding="utf-8")


def test_a_statement_from_last_december_imports_into_a_household_book(tmp_path):
    """The household accounts open on 1 January of the year before the book's year: a December line of last year is
    a new line, not a NOT OPEN alert."""
    root = tmp_path / "books"
    assert init(root, year=2026, household=True)["ok"]
    (root / "inbox/card").mkdir(parents=True)
    (root / "inbox/card/dec.csv").write_text("Date,Description,Amount\n2025-12-20,CORNER SHOP,-12.50\n",
                                             encoding="utf-8", newline="\n")
    (root / "sources.yaml").write_text("""steps:
  - id: card
    connector: csv
    schedule: manual
    feeds: [history]
    writes: ["books/personal/imports/*.beancount"]
    options:
      files: ["inbox/card/*.csv"]
      out: "books/personal/imports/{year}.beancount"
      columns: {date: Date, amount: Amount, description: Description}
      accounts: {default: {account: Liabilities:CreditCard}}
sources:
  - {id: history, book: personal}
""", encoding="utf-8", newline="\n")
    load_operations(root)
    out = json.dumps(ops.run("pipeline.execute", {"root": str(root), "only": ["card"]}))
    assert "would add 1 new line" in out and "NOT OPEN" not in out


@pytest.mark.parametrize("args, words", [
    (["--demo-end", "2026-12-17"], "--demo-end is for the household demo"),
    (["--household", "--demo", "--demo-end", "20261217"], "a day as YYYY-MM-DD"),
    (["--household", "--demo", "--demo-end", "2026-02-30"], "a day as YYYY-MM-DD"),
    (["--household", "--demo", "--demo-end", "9999-12-31"], "--demo-end is a day from 1971 to 9998"),
])
def test_a_bad_demo_end_writes_nothing(tmp_path, args, words):
    done = subprocess.run([sys.executable, "-m", "bookbot", "init", str(tmp_path / "b"), *args], capture_output=True,
                          text=True, timeout=120, check=False, encoding="utf-8")
    assert done.returncode == 2 and words in done.stdout + done.stderr and not (tmp_path / "b").exists()
