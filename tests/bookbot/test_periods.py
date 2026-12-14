"""bookbot.periods: the year lock, the closed years and the month close."""

import datetime as dt

from beancount import loader
from beancount.parser import parser

from bookbot.config import Book
from bookbot.periods import PeriodPolicy, month_close
from bookbot.periods.closed import closed_years, last_closed_year
from bookbot.periods.year_lock import YearLockPolicy, digest_of, fingerprints, parse_options, year_lock

BASE = """
2024-01-01 open Assets:Bank USD
2024-01-01 open Expenses:Food USD
2024-01-01 open Expenses:Rent USD
2024-03-05 * "Cafe" "Lunch"
  note: "first"
  Expenses:Food  12.00 USD
  Assets:Bank
2024-04-01 * "Landlord" "Rent"
  Expenses:Rent  500.00 USD
  Assets:Bank
2025-02-01 * "Cafe" "Later"
  Expenses:Food  9.00 USD
  Assets:Bank
2024-06-01 custom "tax-return" "2024"
"""


def locked_ledger(tmp_path, options=None):
    """Write the ledger, lock 2024 for real and return the path of the ledger file."""
    main = tmp_path / "main.beancount"
    main.write_text(BASE, encoding="utf-8", newline="\n")
    entries, _, _ = loader.load_file(str(main))
    scope, customs = parse_options(options)
    prints = sorted(fp for fp, _ in fingerprints(entries, 2024, scope, customs))
    (tmp_path / "locks").mkdir()
    (tmp_path / "locks" / "2024.txt").write_text("\n".join(prints) + "\n", encoding="utf-8", newline="\n")
    main.write_text(BASE + f'\n2024-12-31 custom "year-lock" "2024" "{digest_of(prints)}"\n  version: "2"\n', encoding="utf-8", newline="\n")
    return main


def errors_of(main, options=None):
    entries, _, _ = loader.load_file(str(main))
    return year_lock(entries, {}, options)[1]


def test_unchanged_lock_holds(tmp_path):
    assert errors_of(locked_ledger(tmp_path)) == []


def test_changed_locked_entry_fails_and_names_it(tmp_path):
    main = locked_ledger(tmp_path)
    main.write_text(main.read_text(encoding="utf-8").replace("500.00", "501.00"), encoding="utf-8", newline="\n")
    errors = errors_of(main)
    assert len(errors) == 1
    assert "Year 2024 is locked" in errors[0].message
    assert "Landlord" in errors[0].message and "main.beancount:" in errors[0].message
    assert "after owner approval write a new lock for the year. 1 new or changed" in errors[0].message  # No books.yaml.


def test_the_message_shows_the_relock_command_of_the_repo(tmp_path):
    main = locked_ledger(tmp_path)
    main.write_text(main.read_text(encoding="utf-8").replace("500.00", "501.00"), encoding="utf-8", newline="\n")
    (tmp_path / "books.yaml").write_text(
        "names:\n  year_relock_command: tools/lock {year} --again\n"
        "books:\n  one:\n    main: main.beancount\n    ledger_dir: .\n", encoding="utf-8", newline="\n")
    message = errors_of(main)[0].message
    assert message.startswith("Year 2024 is locked, but its entries changed. Do not change 2024 without owner approval. "
                              "Undo the change, or after owner approval run: tools/lock 2024 --again. 1 new or changed")


def test_a_config_that_does_not_load_gives_the_general_message(tmp_path):
    main = locked_ledger(tmp_path)
    main.write_text(main.read_text(encoding="utf-8").replace("500.00", "501.00"), encoding="utf-8", newline="\n")
    (tmp_path / "books.yaml").write_text("books: [not a mapping\n", encoding="utf-8", newline="\n")
    assert "after owner approval write a new lock for the year." in errors_of(main)[0].message


def test_metadata_only_change_passes(tmp_path):
    main = locked_ledger(tmp_path)
    main.write_text(main.read_text(encoding="utf-8").replace('note: "first"', 'note: "fixed"'), encoding="utf-8", newline="\n")
    assert errors_of(main) == []


def test_change_in_a_later_year_passes(tmp_path):
    main = locked_ledger(tmp_path)
    main.write_text(main.read_text(encoding="utf-8").replace("9.00 USD", "10.00 USD"), encoding="utf-8", newline="\n")
    assert errors_of(main) == []


def test_scope_locks_only_matching_accounts(tmp_path):
    options = "scope=^Expenses:Rent"
    main = locked_ledger(tmp_path, options)
    main.write_text(main.read_text(encoding="utf-8").replace("12.00", "13.00"), encoding="utf-8", newline="\n")
    assert errors_of(main, options) == []  # Food is out of scope.
    main.write_text(main.read_text(encoding="utf-8").replace("500.00", "501.00"), encoding="utf-8", newline="\n")
    assert len(errors_of(main, options)) == 1


def test_custom_option_locks_custom_entries(tmp_path):
    options = "custom=tax-return"
    main = locked_ledger(tmp_path, options)
    assert errors_of(main, options) == []
    main.write_text(main.read_text(encoding="utf-8").replace('"tax-return" "2024"', '"tax-return" "2024" "extra"'), encoding="utf-8", newline="\n")
    assert len(errors_of(main, options)) == 1


def test_parse_options():
    scope, customs = parse_options("scope=^A;custom=x, y")
    assert scope.search("Abc") and customs == {"x", "y"}
    assert parse_options(None) == (None, frozenset())


def make_book(tmp_path, locks_text=None) -> Book:
    if locks_text is not None:
        (tmp_path / "locks.beancount").write_text(locks_text, encoding="utf-8", newline="\n")
    return Book(id="t", main="main.beancount", ledger_dir=".", locks="locks.beancount", root=tmp_path)


def test_closed_years(tmp_path):
    book = make_book(tmp_path, '2025-12-31 custom "year-lock" "2025" "x"\n2023-12-31 custom "year-lock" "2023" "y"\n')
    assert closed_years(book) == [2023, 2025]
    assert last_closed_year(book) == 2025


def test_closed_years_missing_or_empty(tmp_path):
    book = make_book(tmp_path)
    assert closed_years(book) == []
    assert last_closed_year(book) is None
    assert last_closed_year(book, default=2020) == 2020
    book = make_book(tmp_path, "; no locks\n")
    assert last_closed_year(book, default=2020) == 2020


def test_month_close():
    entries, _, _ = parser.parse_string('2026-02-05 custom "period-close" "2026-01"\n'
                                        '2026-03-05 custom "period-close" "2026-02"\n')
    assert month_close.closed_months(entries) == {"2026-01", "2026-02"}
    assert month_close.is_closed(entries, dt.date(2026, 1, 31))
    assert not month_close.is_closed(entries, dt.date(2026, 3, 1))
    assert month_close.is_closed({"2026-03"}, dt.date(2026, 3, 9))
    assert not month_close.is_closed([], dt.date(2026, 3, 9))


def test_policies_satisfy_the_protocol():
    entries, _, _ = parser.parse_string('2026-02-05 custom "period-close" "2026-01"\n'
                                        '2025-12-31 custom "year-lock" "2025" "x"\n')
    months: PeriodPolicy = month_close.MonthClosePolicy(entries)
    years: PeriodPolicy = YearLockPolicy(entries)
    assert months.is_closed(dt.date(2026, 1, 15)) and not months.is_closed(dt.date(2025, 6, 1))
    assert years.is_closed(dt.date(2025, 6, 1)) and not years.is_closed(dt.date(2026, 1, 15))
