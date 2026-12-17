"""periods.lock --relock when a month and its year are both locked, and one approved change broke both."""

import re
from pathlib import Path

import pytest
from beancount import loader

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.ops import OpError
from bookbot.periods import year_lock
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
MAIN = "home/main.beancount"
LOCKS = "home/ledger/locks.beancount"
YEAR = "home/ledger/2025.beancount"
EXTRA = ('\n2025-03-30 * "Corner Market" "Approved"\n  Expenses:Groceries  5.00 USD\n'
         '  Equity:Opening-Balances  -5.00 USD\n')
OLD = ('\n2024-06-02 * "Corner Market" "Old"\n  Expenses:Groceries  1.00 USD\n'
       '  Equity:Opening-Balances  -1.00 USD\n')


def lock(repo, period, **data):
    return ops.run("periods.lock", {"root": str(repo), "book": "home", "period": period, "on": "2026-02-01",
                                    "dry_run": False, **data})


def relock(repo, period, **data):
    return lock(repo, period, relock=True, reason="Owner approved", **data)


def append(path: Path, text: str) -> None:
    path.write_bytes(path.read_bytes() + text.encode("utf-8"))


def errors(repo) -> list[str]:
    return [str(e.message) for e in loader.load_file(str(repo / MAIN))[1]]


def version_1(repo, year: int) -> None:
    """Make the lock of the year one of version 1: it covers every entry up to its date."""
    entries, _, _ = loader.load_file(str(repo / MAIN))
    found = next(e for e in entries if getattr(e, "type", "") == "year-lock" and e.values[0].value == str(year))
    digest, _ = year_lock.digest(entries, found.date)
    text = (repo / LOCKS).read_text(encoding="utf-8")
    text = text.replace(f'"{found.values[1].value}"\n  version: "2"\n', f'"{digest}"\n')
    (repo / LOCKS).write_text(text, encoding="utf-8", newline="\n")
    assert errors(repo) == []


@pytest.fixture
def repo(tmp_path):
    """2024 locked (the fixture), then March 2025 and the year 2025."""
    root = copy_repo(FIXTURE, tmp_path / "repo")
    (root / ".git").mkdir()
    load_operations(root)
    main = root / MAIN
    main.write_text(main.read_text(encoding="utf-8").replace(
        'plugin "bookbot.periods.year_lock"\n',
        'plugin "bookbot.periods.year_lock"\nplugin "bookbot.periods.month_lock"\n'), encoding="utf-8", newline="\n")
    lock(root, "2025-03")
    lock(root, "2025")
    assert errors(root) == []
    return root


@pytest.mark.parametrize("order", [("2025-03", "2025"), ("2025", "2025-03")])
def test_a_month_and_its_year_are_each_relocked_after_one_change(repo, order):
    append(repo / YEAR, EXTRA)
    assert len(errors(repo)) == 2
    first, second = order
    dry = relock(repo, first, dry_run=True)
    out = relock(repo, first)
    command = f"bookbot periods.lock --book home --period {second} --relock --reason '...' --no-dry-run"
    for result in (dry, out):
        assert command in result["next"] and "snapshot.write" in result["next"]
        assert any(second in w and "check.all fails until" in w for w in result["warnings"])
    assert out["written"] and [e[:12] for e in errors(repo)] == [("Year 2025 is" if second == "2025" else
                                                                   "Month 2025-0")]
    out = relock(repo, second)
    assert out["written"] and errors(repo) == [] and "--relock" not in out["next"] and out["warnings"] == []
    assert ops.run("periods.list", {"root": str(repo), "book": "home"})["ok"]


@pytest.mark.parametrize("bad, why", [
    (EXTRA.replace("2025-03-30", "2025-04-30"), None),  # Breaks the year only: March holds.
    ("\n2025-06-01 balance Assets:Bank:Checking  1.00 USD\n", "Balance failed"),
    ('\n2025-06-01 * "x\n', "syntax error|Invalid token|unterminated"),
    (OLD, "Year 2024 is locked"),  # A lock that covers no day of the period.
])
def test_any_other_load_error_still_stops_a_relock(repo, bad, why):
    append(repo / YEAR, EXTRA + bad)
    before = (repo / LOCKS).read_bytes()
    if why is None:
        assert relock(repo, "2025-03")["written"]
        return
    for period in ("2025-03", "2025"):
        with pytest.raises(OpError, match=re.compile(why, re.I)):
            relock(repo, period)
    assert (repo / LOCKS).read_bytes() == before


def test_two_months_of_one_year_do_not_overlap(repo):
    lock(repo, "2025-04")
    append(repo / YEAR, EXTRA + EXTRA.replace("2025-03-30", "2025-04-29"))
    with pytest.raises(OpError, match="Month 2025-04 is locked"):
        relock(repo, "2025-03")
    out = relock(repo, "2025")  # The year covers both.
    assert "--period 2025-03 " in out["next"] and "--period 2025-04 " in out["next"]
    # Now only the two months are broken. Neither covers a day of the other, so each still stops the relock of the
    # other one: nothing is tolerated that is not of the same days.
    with pytest.raises(OpError, match="Month 2025-04 is locked"):
        relock(repo, "2025-03")


def test_a_first_lock_tolerates_nothing(repo):
    append(repo / YEAR, EXTRA)
    with pytest.raises(OpError, match="2 load errors"):
        lock(repo, "2025-05")


def test_a_version_1_year_lock_covers_the_months_of_earlier_years(repo):
    """2025 of version 1 covers every entry up to the end of 2025: a change of 2024 breaks it and the lock of 2024."""
    version_1(repo, 2025)
    append(repo / "home/ledger/2024.beancount", OLD)
    assert len(errors(repo)) == 2
    out = relock(repo, "2024")
    assert "--period 2025 " in out["next"] and [e[:9] for e in errors(repo)] == ["Year 2025"]
    out = relock(repo, "2025")  # It becomes version 2.
    assert errors(repo) == [] and out["warnings"] == []


def test_a_version_1_year_lock_and_a_month_of_an_earlier_year(repo):
    lock(repo, "2024-06")
    version_1(repo, 2025)
    append(repo / "home/ledger/2024.beancount", OLD)
    out = relock(repo, "2024-06")
    assert "--period 2024 " in out["next"] and "--period 2025 " in out["next"]  # Three locks of that day.
    assert relock(repo, "2025")["written"] and relock(repo, "2024")["written"] and errors(repo) == []


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_a_relock_after_an_odd_character_replaces_its_own_lines_and_keeps_the_line_ends(repo, eol):
    """A reason with U+2028 or a form feed above the lock: the lines are the ones that Beancount counts."""
    text = (repo / LOCKS).read_text(encoding="utf-8")
    odd = text.replace('reason: "Synthetic fixture"', 'reason: "Synthetic fix\fture\x85"')
    (repo / LOCKS).write_bytes(odd.replace("\n", eol).encode("utf-8"))
    append(repo / YEAR, EXTRA)
    relock(repo, "2025-03")
    relock(repo, "2025")
    after = (repo / LOCKS).read_bytes().decode("utf-8")
    assert errors(repo) == [] and 'reason: "Synthetic fix\fture\x85"' in after
    assert after.count('custom "year-lock" "2025"') == 1 and after.count('custom "month-lock" "2025-03"') == 1
    assert after.count("\r\n") == (after.count("\n") if eol == "\r\n" else 0)
