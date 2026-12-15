"""Tests for the bookbot write path: the guard and the ledger lock. They use temporary files only."""

import datetime as dt
import os
import subprocess
import sys

import pytest

from bookbot.write.guard import (
    FileBackup,
    WriteRejected,
    check_closed_years,
    check_text,
    closed_months_of,
    guarded_write,
    parse_proposed,
)
from bookbot.write.lock import GENERIC_HELD_ENV, HELD_ENV, ledger_lock

GOOD = """2026-01-05 * "Test"
  Assets:Cash  10.00 USD
  Income:Consulting  -10.00 USD
"""


def test_good_text_passes():
    assert check_text(GOOD) == []
    assert len(parse_proposed(GOOD)) == 1


@pytest.mark.parametrize("line", [
    'include "other.beancount"', 'option "title" "x"', 'plugin "x"', "pushtag #a", "poptag #a",
    "pushmeta k: 1", "popmeta k:",
])
def test_forbidden_lines_are_refused(line):
    problems = check_text(line + "\n" + GOOD)
    assert problems and "not allowed" in problems[0]


def test_year_lock_entry_is_refused():
    text = '2026-01-05 custom "year-lock" 2026 "abc"\n'
    assert "year-lock" in check_text(text)[0]


@pytest.mark.parametrize("kind", ["fava-extension", "fava-option", "ingest-run", "ingest-step", "period-close", "invoice"])
def test_custom_entry_is_refused_by_default_and_names_its_type(kind):
    text = f'2026-01-05 custom "{kind}" "x"\n'
    assert f'"{kind}"' in check_text(text)[0]
    assert len(parse_proposed(text, allowed_custom=[kind])) == 1
    assert "fava-extension" in check_text('2026-01-05 custom "fava-extension" "os"\n', ["invoice"])[0]


def test_other_directive_and_empty_text_are_refused():
    assert "not allowed" in check_text("2026-01-01 open Assets:Cash\n")[0]
    assert "No entries" in check_text("; nothing\n")[0]


def test_closed_year_needs_approval():
    entries = parse_proposed(GOOD)
    assert entries[0].date == dt.date(2026, 1, 5)
    with pytest.raises(WriteRejected):
        check_closed_years(entries, 2026, False)
    check_closed_years(entries, 2026, True)
    check_closed_years(entries, 2025, False)


def test_closed_month_needs_approval_and_the_message_names_the_month():
    entries = parse_proposed(GOOD)  # Dated 2026-01-05.
    with pytest.raises(WriteRejected, match=r"closed month\(s\) \['2026-01'\]"):
        check_closed_years(entries, 2025, False, closed_months=["2026-01"])
    check_closed_years(entries, 2025, True, closed_months=["2026-01"])  # Approved.
    check_closed_years(entries, 2025, False, closed_months=["2025-12", "2026-02"])  # Another month.


def test_no_closed_months_is_todays_behavior():
    entries = parse_proposed(GOOD)
    check_closed_years(entries, 2025, False)
    check_closed_years(entries, 2025, False, closed_months=())
    with pytest.raises(WriteRejected, match="closed year"):  # The year check comes first and names the year.
        check_closed_years(entries, 2026, False, closed_months=["2026-01"])


def test_closed_months_of_reads_the_period_close_entries():
    from bookbot.periods.month_close import closed_months

    book = parse_proposed('2026-02-05 custom "period-close" "2026-01"\n', allowed_custom=["period-close"])
    assert closed_months_of([dt.date(2026, 1, 31), dt.date(2026, 2, 1)], closed_months(book)) == ["2026-01"]


def test_guarded_write_restores_all_files_when_the_check_fails(tmp_path):
    a, b, c = tmp_path / "a.txt", tmp_path / "b.txt", tmp_path / "new.txt"
    a.write_text("A")
    b.write_text("B")

    def write():
        a.write_text("A2")
        b.write_text("B2")
        c.write_text("C")

    with pytest.raises(WriteRejected, match="bad"):
        guarded_write([a, b, c], write, lambda: "bad")
    assert (a.read_text(), b.read_text(), c.exists()) == ("A", "B", False)


def test_guarded_write_restores_on_any_error(tmp_path):
    a = tmp_path / "a.txt"
    a.write_text("A")

    def write():
        a.write_text("A2")
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        guarded_write([a], write, lambda: "")
    assert a.read_text() == "A"


def test_guarded_write_keeps_files_when_the_check_passes(tmp_path):
    a = tmp_path / "a.txt"
    a.write_text("A")

    def write():
        a.write_text("A2")
        return "done"

    assert guarded_write([a], write, lambda: "") == "done"
    assert a.read_text() == "A2"


def test_file_backup_restore(tmp_path):
    a = tmp_path / "a.txt"
    a.write_text("A")
    backup = FileBackup([a])
    a.write_text("changed")
    backup.restore()
    assert a.read_text() == "A"


def test_lock_excludes_a_second_holder(tmp_path):
    code = ("import sys\nfrom pathlib import Path\nfrom bookbot.write.lock import ledger_lock, LedgerBusy\n"
            "try:\n    with ledger_lock(Path(sys.argv[1])):\n        print('got')\n"
            "except LedgerBusy as e:\n    print('busy', e)\n")
    env = {k: v for k, v in os.environ.items() if k not in (HELD_ENV, GENERIC_HELD_ENV)}
    with ledger_lock(tmp_path, purpose="first"):
        out = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True,
                             env=env, check=False).stdout
        assert out.startswith("busy") and "first" in out
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True,
                         env=env, check=False).stdout
    assert out.startswith("got")


# A validator of the repo


def other_entity(entry):
    return None if (entry.meta or {}).get("entity", "a") == "a" else f"entry of {entry.date}: entity is not a"


def test_a_validator_sees_every_entry_and_its_refusal_stops_the_write():
    seen = []
    assert len(parse_proposed(GOOD + GOOD, validators=[lambda e: seen.append(e.date)])) == 2 and len(seen) == 2
    bad = GOOD + GOOD.replace('"Test"', '"Test"\n  entity: "b"')
    with pytest.raises(WriteRejected, match="entity is not a"):
        parse_proposed(bad, validators=[other_entity])
    assert check_text(bad, validators=[other_entity]) == ["entry of 2026-01-05: entity is not a"]
    assert check_text(bad) == [] and check_text(GOOD, validators=[other_entity]) == []  # No validator: as before.


def test_a_validator_that_fails_or_raises_stops_the_write():
    def raises(entry):
        raise WriteRejected("no")

    def broken(entry):
        return entry.no_such_field

    with pytest.raises(WriteRejected, match=r"^no$"):
        parse_proposed(GOOD, validators=[raises])
    with pytest.raises(WriteRejected, match=r"The check broken failed on an entry of 2026-01-05"):
        parse_proposed(GOOD, validators=[broken])


def test_the_guard_checks_come_before_a_validator():
    seen = []
    with pytest.raises(WriteRejected, match="include directive"):
        parse_proposed('include "x.beancount"\n' + GOOD, validators=[seen.append])
    assert seen == []


# The overlay: a temporary copy of a repo with some files changed, for the check of a dry run.


@pytest.mark.skipif(sys.platform == "win32", reason="a symlink needs a privilege on Windows")
def test_an_overlay_changes_files_in_a_temporary_copy_only_and_is_removed(tmp_path):
    from bookbot.write.overlay import overlay

    root = tmp_path / "repo"
    (root / "book" / "ledger").mkdir(parents=True)
    (root / "book" / "main.beancount").write_text('include "ledger/*.beancount"\n')
    (root / "book" / "ledger" / "2026.beancount").write_text("; old\n")
    (root / "book" / ".main.beancount.picklecache").write_text("cache")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref")
    (root / ".ingest").mkdir()
    (root / ".ingest" / "raw.json").write_text("{}")
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "a.beancount").write_text("; shared\n")
    (root / "linked").symlink_to(tmp_path / "shared", target_is_directory=True)
    changes = {root / "book" / "ledger" / "2026.beancount": "; new\n", root / "book" / "ledger" / "2027.beancount": "; next\n",
               root / "linked" / "a.beancount": "; changed\n"}
    with overlay(root, changes, skip=[".ingest"]) as tmp:
        assert (tmp / "book" / "ledger" / "2026.beancount").read_text() == "; new\n"
        assert not (tmp / "book" / "ledger" / "2026.beancount").is_symlink()
        assert (tmp / "book" / "ledger" / "2027.beancount").read_text() == "; next\n"
        assert (tmp / "book" / "main.beancount").is_symlink()
        assert (tmp / "linked" / "a.beancount").read_text() == "; changed\n" and not (tmp / "linked").is_symlink()
        assert not (tmp / ".git").exists() and not (tmp / ".ingest").exists()
        assert not (tmp / "book" / ".main.beancount.picklecache").exists()
        kept = tmp
    assert not kept.exists()
    assert (root / "book" / "ledger" / "2026.beancount").read_text() == "; old\n"
    assert not (root / "book" / "ledger" / "2027.beancount").exists()
    assert (tmp_path / "shared" / "a.beancount").read_text() == "; shared\n"
    with pytest.raises(ValueError), overlay(root, {tmp_path / "outside.beancount": "x"}) as tmp:
        pass
    assert not list(tmp_path.glob("bookbot-check-*"))
