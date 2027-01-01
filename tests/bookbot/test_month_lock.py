"""The month lock (bookbot.periods.month_lock) and the month snapshot (bookbot.snapshot), on temporary files.

The digests below are a frozen test vector. Other repos store the lock digest in their ledgers and the snapshot
digests in their snapshot files. So these values are literals: computed once with the code of bookbot 0.2.1, never
with the code under test. Do not edit them to make a test pass. Change the lock digest only with a new lock version.
"""

import datetime as dt
import json
from pathlib import Path

import pytest
from beancount import loader

from bookbot import (
    checks,  # noqa: F401 (registers check.all)
    snapshot,
)
from bookbot.config import load_books
from bookbot.ops import run
from bookbot.periods import PeriodPolicy
from bookbot.periods import month_lock as ml
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"

LEDGER = '''
option "operating_currency" "USD"

2026-01-01 open Assets:Bank USD,TOK
2026-01-01 open Expenses:Projects
2026-01-01 open Expenses:Fees
2026-01-01 open Equity:Opening
2026-01-01 open Equity:Pending
2026-01-02 pad Assets:Bank Equity:Opening
2026-01-03 balance Assets:Bank 1000.00 USD
2026-01-10 * "Vendor Ö" "Project, part 1" #project ^ref-1
  decided_by: "ana"
  Expenses:Projects  250.00 USD
    note: "first"
  Assets:Bank  -250.00 USD
2026-01-15 * "Network" "Fee"
  decided_by: "ben"
  Expenses:Fees  1.50 USD
  Assets:Bank  -1.50 USD
2026-01-20 ! "Unknown" "review: waits for a decision"
  pending_id: "x:1"
  Equity:Pending  0.00 USD
2026-01-21 * "Imported" "Booked by a rule, no decision"
  Expenses:Fees  2.00 USD
  Assets:Bank  -2.00 USD
2026-01-25 custom "import-skip" "x:2" "spam"
2026-01-26 custom "other-kind" "y"
2026-01-27 price TOK 40.00 USD
2026-01-28 note Assets:Bank "A note"
2026-02-03 * "Vendor Ö" "Project, part 2"
  decided_by: "ana"
  Expenses:Projects  10 TOK {40.00 USD, 2026-02-03} @ 41.00 USD
  Assets:Bank  -400.00 USD
2026-02-05 custom "period-close" "2026-01"
2026-03-05 custom "period-close" "2026-02"
2026-03-06 custom "period-close" "2026-03"
'''

APPROVED = "flag=*;meta=decided_by"
PROJECTS = "scope=^Expenses:Projects;custom=import-skip"
ANA = "meta=decided_by:ana"

# The vectors below were computed once with the code of 2026-12-04.
# Lock digests: (options, month) -> (digest, count). The count of January with no options includes the transaction
# that the pad makes.
LOCKS = {
    (None, "2026-01"): ("bf4b8ed257790e8a8daf86472b682e5c355c06682bdf70c481c64e217374247c", 12),
    (APPROVED, "2026-01"): ("a9cc6bdca66698f178bcc3f76bc036d2fe3277e26dbab52b25f092598fa4b26e", 9),
    (PROJECTS, "2026-01"): ("5b8dc1ce3d2827efc648e34a12301addab45bad4db76f261d31bde715ff492bb", 3),
    (ANA, "2026-01"): ("3fb2739b40246163655c8ab254c66c01e91954cfedd551afa61448d63613322c", 8),
    (None, "2026-02"): ("8ff9318322fbc8e65354c9f1f75f47c1f2e4a1e13606812e6ab06e9f5afd56b6", 1),
    (APPROVED, "2026-02"): ("8ff9318322fbc8e65354c9f1f75f47c1f2e4a1e13606812e6ab06e9f5afd56b6", 1),
    (None, "2026-03"): ("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", 0),
}

# Snapshot digests of the closed months.
MONTHS_ALL = {
    "2026-01": {"core": "edc9eae463ec4926", "count": 12, "full": "ac379990bf694da0"},
    "2026-02": {"core": "53e60427fa8a55e9", "count": 1, "full": "a67594b727a47e12"},
    "2026-03": {"core": "e3b0c44298fc1c14", "count": 0, "full": "e3b0c44298fc1c14"},
}
MONTHS_APPROVED = {
    "2026-01": {"core": "c78377ed4e52b5f5", "count": 9, "full": "34320066890fbd8f"},
    "2026-02": {"core": "53e60427fa8a55e9", "count": 1, "full": "a67594b727a47e12"},
    "2026-03": {"core": "e3b0c44298fc1c14", "count": 0, "full": "e3b0c44298fc1c14"},
}


def _entries(text, strict=True):
    entries, errors, _ = loader.load_string(text)
    assert not (strict and errors), errors
    return entries


def _digest(text, month, options=None):
    # A changed amount can make a load error (a transaction that does not balance). It does not matter here.
    entry, prints = ml.lock_entry(_entries(text, strict=False), month, ml.parse_options(options))
    return entry.split('"')[5], len(prints)


# The lock digest


def test_lock_digests_are_frozen():
    for (options, month), want in LOCKS.items():
        assert _digest(LEDGER, month, options) == want, (options, month)


def test_lock_entry_text():
    entry, prints = ml.lock_entry(_entries(LEDGER), "2026-02")
    assert entry == f'2026-02-28 custom "month-lock" "2026-02" "{LOCKS[(None, "2026-02")][0]}"\n  version: "1"\n'
    assert len(prints) == 1 and len(prints[0]) == 16


def test_digest_ignores_metadata_order_and_other_months():
    want = LOCKS[(None, "2026-01")]
    assert _digest(LEDGER.replace('note: "first"', 'note: "changed"'), "2026-01") == want
    assert _digest(LEDGER.replace('decided_by: "ben"', 'decided_by: "cy"'), "2026-01") == want
    assert _digest(LEDGER.replace("40.00 USD\n2026-01-28", "44.00 USD\n2026-01-28"), "2026-01") == want  # price
    assert _digest(LEDGER.replace("Project, part 2", "Changed"), "2026-01") == want
    assert _digest(LEDGER.replace("Project, part 2", "Changed"), "2026-02") != LOCKS[(None, "2026-02")]
    lines = LEDGER.splitlines(keepends=True)
    first = next(i for i, x in enumerate(lines) if x.startswith("2026-01-15"))
    moved = "".join(lines[:first] + lines[first + 4:] + lines[first:first + 4])
    assert moved != LEDGER and _digest(moved, "2026-01") == want


def test_digest_sees_changes():
    for old, new in [("250.00 USD", "251.00 USD"), ("2026-01-15 *", "2026-01-16 *"), ("#project", "#other"),
                     ('"Network" "Fee"', '"Network" "Fees"'), ("balance Assets:Bank 1000.00", "balance "
                      "Assets:Bank 1001.00"), ("open Expenses:Fees", "open Expenses:Fees USD")]:
        assert old in LEDGER, old
        assert _digest(LEDGER.replace(old, new, 1), "2026-01") != LOCKS[(None, "2026-01")], old


def test_flag_and_meta_limit_the_lock_to_approved_entries():
    want = LOCKS[(APPROVED, "2026-01")]
    pending = LEDGER.replace("review: waits for a decision", "review: another reason")
    unapproved = LEDGER.replace("2.00 USD\n  Assets:Bank  -2.00", "3.00 USD\n  Assets:Bank  -3.00")
    assert pending != LEDGER and unapproved != LEDGER
    assert _digest(pending, "2026-01", APPROVED) == want  # The flag "!" is not locked.
    assert _digest(unapproved, "2026-01", APPROVED) == want  # No decided_by key: not locked.
    assert _digest(pending, "2026-01") != LOCKS[(None, "2026-01")]
    assert _digest(LEDGER.replace("1.50", "1.60"), "2026-01", APPROVED) != want
    assert _digest(LEDGER.replace("1.50", "1.60"), "2026-01", ANA) == LOCKS[(ANA, "2026-01")]  # ben, not ana.
    assert _digest(LEDGER.replace("250.00", "260.00"), "2026-01", ANA) != LOCKS[(ANA, "2026-01")]


def test_scope_and_custom_options():
    want = LOCKS[(PROJECTS, "2026-01")]
    assert _digest(LEDGER.replace("1.50", "1.60"), "2026-01", PROJECTS) == want
    assert _digest(LEDGER.replace("250.00", "260.00"), "2026-01", PROJECTS) != want
    assert _digest(LEDGER.replace('"x:2" "spam"', '"x:2" "other"'), "2026-01", PROJECTS) != want
    assert _digest(LEDGER.replace('"other-kind" "y"', '"other-kind" "z"'), "2026-01", PROJECTS) == want


def test_parse_options():
    opts = ml.parse_options("scope=^A; custom=x, y ;flag=*,!;meta=decided_by;meta=entity: org")
    assert opts.scope.search("Abc") and opts.customs == {"x", "y"} and opts.flags == {"*", "!"}
    assert opts.meta == (("decided_by", None), ("entity", "org")) and opts.lock_opens is True
    assert ml.parse_options("lock_opens=false").lock_opens is False
    assert ml.parse_options("lock_opens=true").lock_opens is True
    assert ml.parse_options(None) == ml.Options()
    with pytest.raises(ValueError, match="lock_opens"):
        ml.parse_options("lock_opens=maybe")


def test_lock_opens_false_excludes_open_and_close_directives():
    base = LEDGER + "2026-01-29 close Expenses:Fees\n"
    with_opens, count_with = _digest(base, "2026-01")
    without_opens, count_without = _digest(base, "2026-01", "lock_opens=false")
    assert with_opens != without_opens and count_without == count_with - 6
    added = base + "2026-01-30 open Expenses:NewAccount USD\n2026-01-30 close Expenses:NewAccount\n"
    assert _digest(added, "2026-01", "lock_opens=false") == (without_opens, count_without)
    assert _digest(added, "2026-01")[0] != with_opens


def test_last_day_and_bad_month():
    assert ml.last_day("2024-02") == dt.date(2024, 2, 29)
    for bad in ("2026", "2026-13", "2026-1", "x"):
        with pytest.raises(ValueError):
            ml.last_day(bad)


# The plugin, loaded by Beancount from a file (as bean-check does)


def locked_book(tmp_path, options=APPROVED, month="2026-01", as_custom=False):
    """Write a book that loads the plugin and locks one month for real. Give the path of the main file."""
    main = tmp_path / "main.beancount"
    head = (f'plugin "bookbot.periods.month_lock"\n2026-01-01 custom "month-lock-options" "{options}"\n'
            if as_custom else f'plugin "bookbot.periods.month_lock" "{options}"\n')
    main.write_text(head + LEDGER)
    assert ml.main([str(main), month, "--prints-dir", str(tmp_path / "locks")]) == 0
    entries, _, options_map = loader.load_file(str(main))
    entry, _ = ml.lock_entry(entries, month, ml.parse_options(ml.book_options(entries, options_map)))
    main.write_text(main.read_text() + entry)
    return main


def errors_of(main):
    return loader.load_file(str(main))[1]


def test_plugin_holds_and_the_digest_is_the_frozen_one(tmp_path):
    main = locked_book(tmp_path)
    assert errors_of(main) == []
    assert LOCKS[(APPROVED, "2026-01")][0] in main.read_text()
    assert (tmp_path / "locks" / "2026-01.txt").read_text().count("\n") == 9


def test_changed_locked_entry_fails_and_names_it(tmp_path):
    main = locked_book(tmp_path)
    main.write_text(main.read_text().replace("250.00", "260.00"))
    errors = errors_of(main)
    assert len(errors) == 1
    message = errors[0].message
    assert "Month 2026-01 is locked" in message
    assert "1 new or changed, 1 removed or changed" in message
    assert "Vendor Ö" in message and "main.beancount:" in message


def test_added_and_removed_entries_fail(tmp_path):
    main = locked_book(tmp_path)
    base = main.read_text()
    main.write_text(base + '2026-01-30 * "Late" "Added"\n  decided_by: "ana"\n  Expenses:Fees  1 USD\n'
                    "  Assets:Bank  -1 USD\n")
    assert "Late" in errors_of(main)[0].message
    main.write_text(base.replace('2026-01-15 * "Network" "Fee"\n  decided_by: "ben"\n  Expenses:Fees  1.50 USD\n'
                                 "  Assets:Bank  -1.50 USD\n", ""))
    assert "0 new or changed, 1 removed or changed" in errors_of(main)[0].message


def test_changes_outside_the_lock_pass(tmp_path):
    main = locked_book(tmp_path)
    text = main.read_text()
    for old, new in [("review: waits for a decision", "review: changed"),  # pending
                     ("2.00 USD\n  Assets:Bank  -2.00", "3.00 USD\n  Assets:Bank  -3.00"),  # not approved
                     ('note: "first"', 'note: "fixed"'),  # metadata
                     ("Project, part 2", "Another month")]:
        assert old in text, old
        main.write_text(text.replace(old, new))
        assert errors_of(main) == [], old


def test_approval_of_a_pending_entry_in_a_locked_month_fails(tmp_path):
    main = locked_book(tmp_path)
    main.write_text(main.read_text().replace('2026-01-20 ! "Unknown" "review: waits for a decision"\n  pending_id: '
                                             '"x:1"', '2026-01-20 * "Unknown" "Decided late"\n  decided_by: "ana"'))
    assert "1 new or changed, 0 removed or changed" in errors_of(main)[0].message
    assert "2026-01-20 Unknown" in errors_of(main)[0].message


def test_options_from_the_custom_entry(tmp_path):
    main = locked_book(tmp_path, as_custom=True)
    assert errors_of(main) == [] and LOCKS[(APPROVED, "2026-01")][0] in main.read_text()
    main.write_text(main.read_text().replace("review: waits for a decision", "review: changed"))
    assert errors_of(main) == []
    main.write_text(main.read_text().replace("1.50", "1.60"))
    assert len(errors_of(main)) == 1


def test_missing_fingerprint_file_and_unknown_version(tmp_path):
    main = locked_book(tmp_path)
    (tmp_path / "locks" / "2026-01.txt").unlink()
    main.write_text(main.read_text().replace("250.00", "260.00"))
    assert "The fingerprint file 2026-01.txt is missing" in errors_of(main)[0].message
    main.write_text(main.read_text().replace("260.00", "250.00").replace('version: "1"', 'version: "9"'))
    assert "knows version '1'" in errors_of(main)[0].message


def test_cli_prints_the_entry_and_writes_nothing(tmp_path, capsys):
    main = tmp_path / "main.beancount"
    main.write_text(LEDGER)
    assert ml.main([str(main), "2026-01", "--options", PROJECTS]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["count"] == 3 and len(out["prints"]) == 3 and LOCKS[(PROJECTS, "2026-01")][0] in out["entry"]
    assert [p.name for p in tmp_path.iterdir() if not p.name.endswith(".picklecache")] == ["main.beancount"]
    assert ml.main([str(main), "2026-1"]) == 2


def test_policy():
    entries = _entries(LEDGER + '2026-01-31 custom "month-lock" "2026-01" "x"\n')
    policy: PeriodPolicy = ml.MonthLockPolicy(entries)
    assert policy.is_closed(dt.date(2026, 1, 9)) and not policy.is_closed(dt.date(2026, 2, 9))


# The month snapshot


def test_month_digests_are_frozen():
    entries = _entries(LEDGER)
    assert snapshot.month_digests(entries) == MONTHS_ALL
    assert snapshot.month_digests(entries, APPROVED) == MONTHS_APPROVED


def test_no_period_close_gives_no_months_key():
    text = "\n".join(x for x in LEDGER.splitlines() if "period-close" not in x)
    entries = _entries(text)
    snap = snapshot.of_book(entries, [])
    assert set(snap) == {"errors", "closed_upto", "years"}
    assert snap["years"] == snapshot.digests(entries)


def test_of_book_reads_the_options_of_the_book():
    assert snapshot.of_book(_entries(LEDGER), [])["months"] == MONTHS_ALL
    with_custom = _entries(LEDGER + f'2026-01-01 custom "month-lock-options" "{APPROVED}"\n')
    assert snapshot.of_book(with_custom, [])["months"] == MONTHS_APPROVED
    assert snapshot.of_book(_entries(LEDGER), [], {"plugin": [("bookbot.periods.month_lock", APPROVED)]})["months"] \
        == MONTHS_APPROVED


def _snap(months):
    return {"b": {"errors": 0, "closed_upto": 0, "years": {"2026": {"count": 1, "core": "a", "full": "a"}},
                  "months": json.loads(json.dumps(months))}}


def test_compare_names_a_changed_closed_month():
    old, new = _snap(MONTHS_ALL), _snap(MONTHS_ALL)
    assert snapshot.compare(old, new) == [] and snapshot.compare(old, new, everything=True) == []
    new["b"]["years"]["2026"]["core"] = "z"  # An open year: not compared.
    new["b"]["months"]["2026-01"]["full"] = "z"  # Metadata only.
    assert snapshot.compare(old, new) == []
    assert snapshot.compare(old, new, everything=True) == ["b 2026: changed (core)",
                                                           "b 2026-01: closed month changed (full)"]
    new["b"]["months"]["2026-02"].update(count=2, core="y")
    assert snapshot.compare(old, new) == ["b 2026-02: closed month changed (count, core)"]
    del new["b"]["months"]["2026-02"]
    assert snapshot.compare(old, new) == ["b 2026-02: closed month changed (missing)"]


def test_compare_names_a_closed_month_that_is_not_in_the_snapshot():
    old, new = _snap({"2026-01": MONTHS_ALL["2026-01"]}), _snap(MONTHS_ALL)
    assert snapshot.compare(old, new) == ["b 2026-02: closed month is not in the snapshot",
                                          "b 2026-03: closed month is not in the snapshot"]


def test_compare_with_a_snapshot_that_has_no_months():
    old = _snap(MONTHS_ALL)
    del old["b"]["months"]
    plain = json.loads(json.dumps(old))
    assert snapshot.compare(old, plain) == [] and snapshot.compare(old, plain, everything=True) == []
    assert snapshot.compare(old, _snap(MONTHS_ALL)) == []  # The repo did not turn the month snapshot on.
    assert len(snapshot.compare(old, _snap(MONTHS_ALL), everything=True)) == 3
    assert snapshot.compare(_snap(MONTHS_ALL), plain) == [f"b {m}: closed month changed (missing)" for m in MONTHS_ALL]


# check.all on a copy of the fixture repo, with one closed month in the open year of the home book


@pytest.fixture
def repo(tmp_path):
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    before = (repo / "tests" / "snapshots" / "books.json").read_text()
    assert json.dumps(snapshot.take(load_books(repo)), indent=1, sort_keys=True) + "\n" == before  # No months key.
    path = repo / "home" / "ledger" / "2025.beancount"
    path.write_text(path.read_text() + '\n2025-03-02 custom "period-close" "2025-02"\n')
    snap = snapshot.take(load_books(repo))
    assert set(snap["home"]["months"]) == {"2025-02"} and "months" not in snap["biz"]
    assert {k: v for k, v in snap["home"].items() if k != "months"} == json.loads(before)["home"]
    (repo / "tests" / "snapshots" / "books.json").write_text(json.dumps(snap, indent=1, sort_keys=True) + "\n")
    return repo


def _snapshot_result(repo, book="home"):
    out = run("check.all", {"root": str(repo)})
    return out, next(r for r in out["results"] if (r["book"], r["check"]) == (book, "snapshot"))


def test_check_all_passes_with_a_closed_month(repo):
    out, result = _snapshot_result(repo)
    assert out["ok"], out
    assert result["detail"] == "closed years and months match"
    assert _snapshot_result(repo, "biz")[1]["detail"] == "closed years match"


def test_check_all_names_a_changed_closed_month(repo):
    path = repo / "home" / "ledger" / "2025.beancount"
    path.write_text(path.read_text().replace("92.10", "93.10").replace("8355.35", "8354.35"))
    out, result = _snapshot_result(repo)
    assert not out["ok"] and not result["ok"]
    assert "home 2025-02: closed month changed (core)" in result["detail"]
    assert [(r["book"], r["check"]) for r in out["results"] if not r["ok"]] == [("home", "snapshot")]


def test_check_all_allows_a_change_in_an_open_month(repo):
    path = repo / "home" / "ledger" / "2025.beancount"
    path.write_text(path.read_text().replace("81.00", "82.00").replace("8355.35", "8354.35"))
    assert run("check.all", {"root": str(repo)})["ok"]


def test_the_locks_check_of_check_all_covers_a_month_lock(tmp_path):
    """Also for a book that does not load the plugin: the options come from the custom entry."""
    main = locked_book(tmp_path, as_custom=True)
    main.write_text(main.read_text().replace('plugin "bookbot.periods.month_lock"\n', ""))
    (tmp_path / "books.yaml").write_text("books:\n  one:\n    main: main.beancount\n    ledger_dir: .\n")
    by = {r["check"]: r for r in run("check.all", {"root": str(tmp_path)})["results"]}
    assert by["locks"]["ok"] and by["locks"]["detail"] == "1 locks hold"
    main.write_text(main.read_text().replace("250.00", "260.00"))
    by = {r["check"]: r for r in run("check.all", {"root": str(tmp_path)})["results"]}
    assert not by["locks"]["ok"] and by["locks"]["detail"] == "1 of 1 locks changed: 2026-01"
    assert by["load"]["ok"]  # The plugin is not loaded, so only the locks check sees it.


# `snapshot --write` refuses a changed closed period


def _write(repo, monkeypatch, capsys, *flags):
    monkeypatch.chdir(repo)
    code = snapshot.main(["--write", *flags])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_write_refuses_a_changed_closed_month(repo, monkeypatch, capsys):
    file = repo / "tests" / "snapshots" / "books.json"
    before = file.read_text()
    path = repo / "home" / "ledger" / "2025.beancount"
    path.write_text(path.read_text().replace("92.10", "93.10").replace("8355.35", "8354.35"))
    code, out = _write(repo, monkeypatch, capsys)
    assert code == 1 and not out["ok"] and out["written"] is None
    assert out["refused"] == ["home 2025-02: closed month changed (core)"]
    assert file.read_text() == before
    code, out = _write(repo, monkeypatch, capsys, "--allow-closed-change")
    assert code == 0 and out["ok"] and file.read_text() != before


def test_write_takes_a_new_close_and_a_first_snapshot(repo, monkeypatch, capsys):
    file = repo / "tests" / "snapshots" / "books.json"
    path = repo / "home" / "ledger" / "2025.beancount"
    path.write_text(path.read_text() + '\n2025-04-02 custom "period-close" "2025-03"\n')
    code, out = _write(repo, monkeypatch, capsys)
    assert code == 0 and out["ok"]
    assert set(json.loads(file.read_text())["home"]["months"]) == {"2025-02", "2025-03"}
    file.unlink()
    # The review: with the file gone, any change of a closed period went through. Now a first snapshot of books with
    # closed periods needs --first.
    path.write_text(path.read_text().replace("92.10", "93.10").replace("8355.35", "8354.35"))
    code, out = _write(repo, monkeypatch, capsys)
    assert code == 1 and not out["ok"] and "no snapshot file" in out["refused"][0] and not file.exists()
    assert "home 2025-02" in out["refused"][0] and "--first" in out["refused"][0]
    code, out = _write(repo, monkeypatch, capsys, "--first")
    assert code == 0 and file.exists()
