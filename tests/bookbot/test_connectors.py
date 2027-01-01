"""Connector steps: posting, idempotency, the ops and the runner. No network: snapshots of invented SimpleFIN answers
(tests/fixtures/simplefin), or an HTTP function of the test. All ids, names and amounts are invented."""

import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
import yaml

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.connectors import ConnectorError, Snapshot
from bookbot.connectors import ops as sf_ops
from bookbot.connectors import run as run_module
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.run import load_step, run_step
from bookbot.connectors.simplefin import HttpResponse, SimpleFIN, using_http
from bookbot.pipeline import proc, runner
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SF = FIXTURES / "simplefin"
ACCESS = "https://user-9f2c:pw-71ab0c3d5e@bridge.example.org/simplefin"
OUT = "home/sync/simplefin/2026.beancount"
PENDING = "home/sync/simplefin/pending.beancount"
OPENS = ["Liabilities:Card:Example USD", "Expenses:Uncategorized USD", "Income:Uncategorized USD",
         "Expenses:Transit USD", "Expenses:Coffee USD", "Assets:Points"]
ACCOUNTS = {"ACT-CHK-0001": {"account": "Assets:Bank:Checking"}, "ACT-CRD-0002": {"account": "Liabilities:Card:Example"}}


def at(day: int) -> dt.datetime:
    return dt.datetime(2026, 12, day, 6, 37, tzinfo=dt.UTC)


def git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


def write_sources(root: Path, **options) -> None:
    step = {"id": "bank", "name": "Banks", "connector": "simplefin", "secret": "env:TEST_SIMPLEFIN_URL",
            "windowed": True, "window": {"days": 14}, "feeds": ["bank-home"], "writes": ["home/sync/simplefin/*.beancount"],
            "options": {"out": "home/sync/simplefin/{year}.beancount", "timezone": "UTC",
                        "rules": "home/rules/simplefin.yaml", "allowed_hosts": ["bridge.example.org"],
                        "accounts": ACCOUNTS, "ignore_accounts": ["ACT-SAV-0003", "ACT-PTS-0004"], **options}}
    (root / "sources.yaml").write_text(yaml.safe_dump({
        "pipeline": {"log": "log.beancount", "retry_wait": 0}, "steps": [step],
        "sources": [{"id": "bank-home", "name": "Banks", "book": "home", "files": ["home/sync/simplefin/*.beancount"]}]}))


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURES / "bookbot_repo", tmp_path / "repo")
    main = root / "home" / "main.beancount"
    main.write_text(main.read_text() + 'include "ledger/sync-accounts.beancount"\ninclude "sync/simplefin/*.beancount"\n')
    (root / "home" / "ledger" / "sync-accounts.beancount").write_text("".join(f"2026-01-01 open {a}\n" for a in OPENS))
    (root / "home" / "rules").mkdir()
    (root / "home" / "rules" / "simplefin.yaml").write_text((SF / "rules.yaml").read_text())
    (root / ".gitignore").write_text(".ingest/\n*.picklecache\n")
    write_sources(root)
    return root


def snapshot(root: Path, name: str, day: int, days: int = 14, text: str | None = None) -> Path:
    """A saved snapshot of a fixture body (or of `text`), as a fetch on that day would save it."""
    body = json.loads(text if text is not None else (SF / f"{name}.json").read_text())
    start = (at(day).date() - dt.timedelta(days=days)).isoformat()
    snap = Snapshot("simplefin", "bank", at(day).isoformat(), start, days,
                    [{"what": "accounts", "params": {}, "status": 200, "body": body}])
    path = root / ".ingest" / "raw" / "bank" / f"{at(day):%Y%m%d-%H%M%S}-{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(snap.to_json())
    return path


def replay(root: Path, name: str, day: int, text: str | None = None, **kw):
    pipeline, step = load_step(root, "bank")
    return run_step(root, pipeline, step, 14, raw=snapshot(root, name, day, text=text), now=at(day), **kw)


def reconnected(name: str, line_ids: bool = False) -> str:
    """A fixture body after a reconnect at the server: the card has a new account id (and new line ids)."""
    text = (SF / f"{name}.json").read_text().replace("ACT-CRD-0002", "ACT-CRD-0009")
    return text.replace('"TRN-C', '"TRN-Z') if line_ids else text


def checks_pass(root: Path) -> bool:
    return ops.run("check.all", {"root": str(root), "books": ["home"]})["ok"]


EXPECTED_DAY1 = '''; Imported by bookbot (simplefin). Generated: new entries are added at the end.
; A person may change an entry: its import-id keeps it from coming back. To keep a deleted line out, add
; custom "import-ignore" "<import-id>" to the book.

2026-12-01 * "Corner Market" "CORNER MARKET #12"
  import-id: "simplefin:ACT-CRD-0002/TRN-C1"
  rule: "groceries"
  transacted: 2026-11-30
  Liabilities:Card:Example                       -42.10 USD
  Expenses:Groceries                              42.10 USD

2026-12-02 ! "COFFEE CART"
  import-id: "simplefin:ACT-CRD-0002/TRN-C2"
  Liabilities:Card:Example                        -5.00 USD
  Expenses:Uncategorized                           5.00 USD

2026-12-03 * "TRANSIT FARE"
  import-id: "simplefin:ACT-CRD-0002/TRN-C3"
  rule: "transit"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Transit                                 2.75 USD

2026-12-03 * "TRANSIT FARE"
  import-id: "simplefin:ACT-CRD-0002/TRN-C4"
  rule: "transit"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Transit                                 2.75 USD

2026-12-03 * "TRANSIT FARE"
  import-id: "simplefin:ACT-CRD-0002/TRN-C5"
  rule: "transit"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Transit                                 2.75 USD

2026-12-04 * "PAYMENT THANK YOU"
  import-id: "simplefin:ACT-CRD-0002/TRN-C6"
  rule: "card-payment"
  Liabilities:Card:Example                        50.00 USD
  Assets:Bank:Checking                           -50.00 USD

2026-12-05 * "Electricity"
  import-id: "simplefin:ACT-CHK-0001/TRN-K1"
  rule: "power"
  raw-description: "CITY POWER BILL"
  Assets:Bank:Checking                           -60.00 USD
  Expenses:Utilities                              60.00 USD

2026-12-06 custom "observed-balance" Assets:Bank:Checking 1234.56 USD
  import-id: "simplefin-observed:ACT-CHK-0001/2026-12-06"
  ledger: "8245.35 USD"

2026-12-06 ! "SNACK BAR"
  import-id: "simplefin:ACT-CRD-0002/TRN-C8"
  Liabilities:Card:Example                        -3.00 USD
  Expenses:Uncategorized                           3.00 USD

2026-12-06 balance Liabilities:Card:Example                        -5.35 USD
  import-id: "simplefin-balance:ACT-CRD-0002/2026-12-06"
'''


def test_a_fixed_snapshot_gives_exactly_this_text(repo):
    """The output is a contract: the same snapshot and book give the same bytes."""
    r = replay(repo, "v2_day1", 7)
    assert (repo / OUT).read_text() == EXPECTED_DAY1
    assert r.files == [OUT]
    assert r.report["new"] == 8 and r.report["unmatched"] == 2 and r.report["balances_ok"] == 1
    assert [d["kind"] for d in r.report["needs_decision"]] == ["categorize", "categorize"]
    assert checks_pass(repo)


def with_line(amount: str, on_balance_day: bool = False) -> str:
    """The day 1 body with one more card line of this amount."""
    body = json.loads((SF / "v2_day1.json").read_text())
    card = next(a for a in body["accounts"] if a["id"] == "ACT-CRD-0002")
    line = dict(card["transactions"][0], id="TRN-BAD", amount=amount)
    if on_balance_day:
        line["posted"] = int(card["balance-date"]) - 60  # Before the balance time: in the start-of-day sum.
    card["transactions"].append(line)
    return json.dumps(body)


@pytest.mark.parametrize("amount, on_balance_day", [("12,34", True), ("NaN", False), ("-Infinity", True),
                                                    ("1E+40", False)])
def test_a_bad_amount_skips_its_line_and_the_other_lines_are_posted(repo, amount, on_balance_day):
    """Review 0.5, L1: one bad amount stopped the whole step (a traceback, or the write guard), and the retry replayed
    it and failed again."""
    for _ in range(2):  # The retry replays the same answer: the same alert, no failure.
        r = replay(repo, "v2_day1", 7, text=with_line(amount, on_balance_day))
        assert "BAD AMOUNT: Liabilities:Card:Example: line TRN-BAD was not imported." in r.report["alerts"]
        assert ("balance is not checked" in " ".join(r.report["alerts"])) is on_balance_day
    text = (repo / OUT).read_text()
    assert "TRN-BAD" not in text and text.count("import-id: \"simplefin:") == 8
    assert checks_pass(repo)


def test_an_amount_with_an_exponent_is_written_in_plain_digits(repo):
    r = replay(repo, "v2_day1", 7, text=with_line("1E-7"))
    assert r.report["new"] == 9
    text = (repo / OUT).read_text()
    assert "1E-7" not in text and "0.0000001 USD" in text and checks_pass(repo)


def test_the_same_snapshot_twice_gives_no_new_entry_and_no_diff(repo):
    replay(repo, "v2_day1", 7)
    before = (repo / OUT).read_bytes()
    r = replay(repo, "v2_day1", 7)
    assert r.report.get("new", 0) == 0 and r.report["dupes"] == 8 and r.files == []
    assert (repo / OUT).read_bytes() == before
    assert (repo / OUT).read_text().count('"TRANSIT FARE"') == 3  # Three equal charges stay three.


def test_overlapping_windows_give_no_duplicate_and_a_new_id_for_an_old_line_is_held(repo):
    replay(repo, "v2_day1", 7)
    r = replay(repo, "v2_day2", 8)
    text = (repo / OUT).read_text()
    assert r.report["new"] == 1 and "TRN-C7" in text  # The one new line.
    assert text.count("TRN-C1") == 1 and text.count('"TRANSIT FARE"') == 3
    # TRN-C2 is gone from the answer and TRN-C2X has the same account, amount, text and date: not posted.
    assert r.report["suspect"] == 1 and "TRN-C2X" not in text
    (held,) = [d for d in r.report["needs_decision"] if d["kind"] == "possible-duplicate"]
    assert held["id"].endswith("TRN-C2X") and held["basis"] == ["simplefin:ACT-CRD-0002/TRN-C2"]
    assert r.report["pending"] == 1 and not (repo / PENDING).exists()  # Pending: skip.
    assert checks_pass(repo)


def test_a_pending_line_moves_from_the_pending_file_to_the_book_when_it_posts(repo):
    write_sources(repo, pending="file", pending_out=PENDING)
    replay(repo, "v2_day1", 7)
    r = replay(repo, "v2_day2", 8)
    assert r.report["pending"] == 1 and "Pending: BOOK SHOP -12.00 USD" in (repo / PENDING).read_text()
    assert "simplefin-pending:ACT-CHK-0001/TRN-K2" in (repo / PENDING).read_text()
    assert "BOOK SHOP" not in (repo / OUT).read_text()
    assert checks_pass(repo)
    r = replay(repo, "v2_day3", 9)
    assert "BOOK SHOP" not in (repo / PENDING).read_text()  # Written again: the posted line left it.
    assert (repo / OUT).read_text().count('"BOOK SHOP"') == 1 and "TRN-K2P" in (repo / OUT).read_text()
    r = replay(repo, "v2_day3", 9)
    assert r.report.get("new", 0) == 0 and r.files == []
    assert checks_pass(repo)


def test_a_line_that_a_person_deleted_and_ignored_does_not_come_back(repo):
    replay(repo, "v2_day1", 7)
    out = repo / OUT
    text = out.read_text()
    start = text.index('2026-12-02 ! "COFFEE CART"')
    hand = '2026-12-02 * "Coffee with a friend"\n  Liabilities:Card:Example  -5.00 USD\n  Expenses:Coffee  5.00 USD\n\n'
    out.write_text(text[:start] + hand + text[text.index("2026-12-03", start):])  # Booked by hand, with no import-id.
    (repo / "home" / "ledger" / "sync-accounts.beancount").open("a").write(
        '2026-12-07 custom "import-ignore" "simplefin:ACT-CRD-0002/TRN-C2"\n')
    r = replay(repo, "v2_day1", 7)
    assert r.report["ignored"] == 1 and "COFFEE CART" not in out.read_text() and r.files == []
    assert checks_pass(repo)


def test_an_entry_that_a_person_changed_is_never_written_again(repo):
    replay(repo, "v2_day1", 7)
    out = repo / OUT
    changed = out.read_text().replace('2026-12-02 ! "COFFEE CART"', '2026-12-02 * "Coffee Cart" "Morning coffee"').replace(
        "  Expenses:Uncategorized                           5.00 USD", "  Expenses:Coffee  5.00 USD")
    out.write_text(changed)
    r = replay(repo, "v2_day1", 7)
    assert r.files == [] and out.read_text() == changed and r.report["dupes"] == 8


def test_a_balance_that_does_not_hold_is_an_observation_and_the_checks_still_pass(repo):
    r = replay(repo, "v2_day1", 7)
    assert r.report["balances_drift"] == 1
    assert any(a.startswith("BALANCE DRIFT: Assets:Bank:Checking: simplefin 1234.56 USD") for a in r.report["alerts"])
    assert "balance Assets:Bank:Checking" not in (repo / OUT).read_text()
    assert checks_pass(repo)
    # The next day: the drift is an alert again, but no second observation within balance_every_days.
    r = replay(repo, "v2_day3", 9)
    assert r.report["balances_drift"] == 1 and (repo / OUT).read_text().count("observed-balance") == 1


def test_the_balance_is_asserted_at_the_start_of_its_day_so_a_late_line_of_that_day_keeps_the_checks_green(repo):
    """The balance of 2026-12-06 18:00 is -5.35. It holds no line of that day (SNACK BAR posts at 20:00), so the entry
    is -5.35 at the start of 2026-12-06. The next fetch brings a line of 2026-12-06 that the bank posted late: the
    entry stays right. The balance of 2026-12-07 holds STREAMING CO (12:00 that day): less it, -9.35 at its start."""
    write_sources(repo, balance_every_days=1)
    r = replay(repo, "v2_day1", 7)
    assert r.report["balances_ok"] == 1 and checks_pass(repo)
    body = json.loads((SF / "v2_day2.json").read_text())
    card = next(a for a in body["accounts"] if a["id"] == "ACT-CRD-0002")
    late = int(dt.datetime(2026, 12, 6, 21, tzinfo=dt.UTC).timestamp())
    card["transactions"].append({"id": "TRN-C9", "posted": late, "amount": "-1.00", "description": "LATE KIOSK"})
    card["balance"] = "-19.34"
    r = replay(repo, "v2_day2", 8, text=json.dumps(body))
    text = (repo / OUT).read_text()
    assert "TRN-C9" in text and r.report["balances_ok"] == 1 and not r.report.get("balances_drift")
    assert "2026-12-06 balance Liabilities:Card:Example                        -5.35 USD" in text
    assert "2026-12-07 balance Liabilities:Card:Example                        -9.35 USD" in text
    assert checks_pass(repo)


def test_a_balance_less_the_lines_of_its_day_is_an_observation_when_the_book_does_not_agree(repo):
    """Only a balance that the book already has is asserted. Here the book misses a line of the balance day that the
    bank holds: the start-of-day amount drifts, so it is an observation and an alert, and the checks pass."""
    body = json.loads((SF / "v2_day1.json").read_text())
    card = next(a for a in body["accounts"] if a["id"] == "ACT-CRD-0002")
    card["balance"] = "-6.35"  # One dollar more than the lines give.
    r = replay(repo, "v2_day1", 7, text=json.dumps(body))
    text = (repo / OUT).read_text()
    assert r.report.get("balances_ok", 0) == 0 and r.report["balances_drift"] == 2
    assert any(a.startswith("BALANCE DRIFT: Liabilities:Card:Example: simplefin -6.35 USD, book -5.35 USD at the "
                            "start of 2026-12-06") for a in r.report["alerts"])
    assert '2026-12-06 custom "observed-balance" Liabilities:Card:Example -6.35 USD' in text
    assert "balance Liabilities:Card:Example" not in text.replace("observed-balance", "")
    assert checks_pass(repo)


def test_a_line_in_a_closed_year_is_not_imported(repo):
    write_sources(repo, accounts={"ACT-CHK-0001": {"account": "Assets:Bank:Checking"}})
    r = replay(repo, "v1_org", 7)
    assert r.report["closed"] == 1 and any(a.startswith("CLOSED PERIOD") for a in r.report["alerts"])
    assert "OLD LINE" not in (repo / OUT).read_text() and checks_pass(repo)


def test_the_step_writes_only_its_files_and_only_files_that_the_book_loads(repo):
    write_sources(repo, out="home/elsewhere/{year}.beancount")
    with pytest.raises(ConnectorError, match="not in the `writes` of the step"):
        replay(repo, "v2_day1", 7)
    sources = yaml.safe_load((repo / "sources.yaml").read_text())
    sources["steps"][0]["writes"] = ["home/elsewhere/*.beancount"]
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    with pytest.raises(ConnectorError, match="does not load home/elsewhere/2026.beancount. Add an include"):
        replay(repo, "v2_day1", 7)
    assert not (repo / "home" / "elsewhere").exists()


def test_an_account_that_is_not_open_is_an_alert_and_its_lines_wait(repo):
    write_sources(repo, accounts={**ACCOUNTS, "ACT-SAV-0003": {"account": "Assets:Bank:Savings"}}, ignore_accounts=[])
    r = replay(repo, "v2_day1", 7)
    assert any(a.startswith("NOT OPEN: Assets:Bank:Savings") for a in r.report["alerts"])
    assert "TRN-S1" not in (repo / OUT).read_text() and checks_pass(repo)


def test_a_staged_step_posts_every_line_with_the_flag_of_a_review(repo):
    sources = yaml.safe_load((repo / "sources.yaml").read_text())
    sources["steps"][0]["profile"] = "staged"
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    replay(repo, "v2_day1", 7)
    assert " * " not in (repo / OUT).read_text() and checks_pass(repo)


def test_the_run_module_replays_a_snapshot_as_a_command(repo):
    path = snapshot(repo, "v2_day1", 7)
    cmd = [sys.executable, "-m", "bookbot.connectors.run", "--root", str(repo), "--step", "bank", "--replay", str(path)]
    out = subprocess.run([*cmd, "--dry-run"], capture_output=True, text=True, check=True).stdout
    report = json.loads(out.strip().splitlines()[-1])
    assert report["new"] == 8 and not (repo / OUT).exists() and "Would write" in out
    out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    assert json.loads(out.strip().splitlines()[-1])["new"] == 8 and (repo / OUT).exists()


# The operations.


def test_replay_is_a_dry_run_by_default_and_reads_only_the_raw_folder_of_the_step(repo):
    snapshot(repo, "v2_day1", 7)
    out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank"})
    assert out["ok"] and out["files"] == [OUT] and "CORNER MARKET" in out["preview"] and not (repo / OUT).exists()
    other = repo / "elsewhere.json"
    other.write_text(snapshot(repo, "v2_day1", 7).read_text())
    with pytest.raises(ops.OpError, match="must be in .ingest/raw/bank"):
        ops.run("simplefin.replay", {"root": str(repo), "step": "bank", "raw": "elsewhere.json"})
    with pytest.raises(ops.OpError, match="send the word 'REFRESH'"):
        ops.call("simplefin.replay", {"root": str(repo), "step": "bank", "dry_run": False})
    out = ops.call("simplefin.replay", {"root": str(repo), "step": "bank", "dry_run": False}, confirm="REFRESH")
    assert out["ok"] and out["counts"]["new"] == 8 and (repo / OUT).read_text() == EXPECTED_DAY1


def test_a_replay_whose_checks_fail_puts_every_file_back(repo):
    books = repo / "books.yaml"
    books.write_text(books.read_text() + "checks:\n  - {id: always-fails, run: [sh, -c, 'exit 1'], books: [home]}\n")
    snapshot(repo, "v2_day1", 7)
    out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank", "dry_run": False})
    assert not out["ok"] and "put back" in out["message"] and not (repo / OUT).exists()


def test_status_shows_errors_and_accounts_that_are_not_mapped(repo):
    write_sources(repo, ignore_accounts=[])
    replay(repo, "v2_day1", 7)
    out = ops.run("simplefin.status", {"root": str(repo), "step": "bank"})
    assert not out["ok"] and any("con.auth" in e for e in out["errors"])
    assert [n.split()[0] for n in out["not_mapped"]] == ["ACT-PTS-0004", "ACT-SAV-0003"]
    card = next(a for a in out["accounts"] if a["id"] == "ACT-CRD-0002")
    assert card["mapped"] == "Liabilities:Card:Example" and card["last_line"] == "2026-12-06" and not card["dormant"]


def test_accounts_answers_from_the_last_saved_answer_with_no_request(repo, monkeypatch):
    """simplefin.accounts is a read tool of MCP: it never asks the server. It lists the newest saved answer and says
    how old it is."""
    calls = []
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    with using_http(lambda req: calls.append(req) or HttpResponse(500, b"")):
        out = ops.call("simplefin.accounts", {"root": str(repo), "step": "bank"})
        assert not out["ok"] and "simplefin.fetch_accounts" in out["message"] and calls == []
        snapshot(repo, "v2_day1", 7)
        out = ops.call("simplefin.accounts", {"root": str(repo), "step": "bank"})
    assert out["ok"] and calls == [] and out["as_of"] == at(7).isoformat() and isinstance(out["age_hours"], float)
    assert "No request was made" in out["message"] and "hours old" in out["message"]
    rows = {r["id"]: r for r in out["accounts"]}
    assert rows["ACT-CRD-0002"]["mapped"] == "Liabilities:Card:Example" and rows["ACT-SAV-0003"]["ignored"]
    assert not (repo / ".ingest" / "simplefin").exists()  # No request was counted.
    spec = next(o for o in ops.operations() if o.name == "simplefin.accounts")
    assert not spec.writes and not spec.cli_only


def test_the_docs_say_that_a_real_pipeline_run_after_the_word_makes_the_request(repo, monkeypatch):
    """Review 0.5, L2: the docs said that no MCP tool or Fava button sends a request to SimpleFIN. pipeline.run and
    pipeline.execute (MCP tools, and the Fava Refresh button) run the step after the word REFRESH, and the step sends
    one. Their dry run sends none."""
    calls, runs = [], []
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    with using_http(lambda req: calls.append(req) or HttpResponse(500, b"")):
        for name in ("pipeline.execute", "pipeline.run"):
            out = ops.call(name, {"root": str(repo), "trigger": "button"}, surface="api")
            assert out["ok"] and "dry run" in (out.get("status") or out.get("message"))
    assert calls == [] and not (repo / ".ingest" / "simplefin").exists()

    def fake_run(root, pipeline, options, say=None):
        runs.append(options.only)
        return types.SimpleNamespace(ok=True, run="r1", status="ok", steps=[], checks=[], alerts=[],
                                     needs_decision=[], commit="", result_line="")
    monkeypatch.setattr(runner, "run", fake_run)
    ops.call("pipeline.execute", {"root": str(repo), "only": ["bank"], "dry_run": False, "trigger": "button"},
             surface="api", confirm="REFRESH")
    assert runs == [["bank"]]  # The word runs the simplefin step, which sends the request.
    docs = Path(__file__).resolve().parents[2]
    for name in ("docs/connectors.md", "docs/mcp.md", "SECURITY.md"):
        text = " ".join((docs / name).read_text().split())
        assert "No MCP tool or Fava button sends a request" not in text
        assert "pipeline_execute" in text and "REFRESH" in text and "budget" in text


def test_fetch_saves_snapshot_and_returns_dry_run_without_booking(repo, monkeypatch):
    calls = []

    def http(req):
        calls.append(req)
        return HttpResponse(200, (SF / "v2_day1.json").read_bytes())

    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    ledger_dir = repo / "home" / "ledger"
    before = {str(p): p.read_bytes() for p in ledger_dir.rglob("*") if p.is_file()}
    with using_http(http):
        with pytest.raises(ops.OpError, match="command line only"):
            ops.call("simplefin.fetch", {"root": str(repo), "step": "bank"})
        assert calls == []
        out = ops.run("simplefin.fetch", {"root": str(repo), "step": "bank"})
    assert out["ok"] and out["raw"] and out["requests"] == 1 and out["requests_today"] == 1
    assert out["summary"] and out["counts"].get("new", 0) > 0
    assert (repo / out["raw"]).is_file()
    assert {str(p): p.read_bytes() for p in ledger_dir.rglob("*") if p.is_file()} == before
    assert "pw-71ab0c3d5e" not in json.dumps(out)
    # Respects daily budget.
    sources = yaml.safe_load((repo / "sources.yaml").read_text())
    sources["steps"][0]["options"]["max_requests_per_day"] = 1
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    with using_http(http):
        over = ops.run("simplefin.fetch", {"root": str(repo), "step": "bank"})
    assert not over["ok"] and len(calls) == 1 and "budget" in " ".join(over["alerts"]).lower()


def test_fetch_accounts_is_for_the_command_line_only_and_makes_one_request(repo, monkeypatch):
    calls = []

    def http(req):
        calls.append(req)
        return HttpResponse(200, (SF / "v2_day1.json").read_bytes())

    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    with using_http(http):
        with pytest.raises(ops.OpError, match="command line only"):
            ops.call("simplefin.fetch_accounts", {"root": str(repo), "step": "bank"})
        assert calls == []
        out = ops.run("simplefin.fetch_accounts", {"root": str(repo), "step": "bank"})
    assert out["ok"] and len(calls) == 1 and "balances-only=1" in calls[0].url and out["requests_today"] == 1
    assert out["snapshot"].startswith("accounts-") and out["age_hours"] is not None
    assert list((repo / ".ingest" / "raw" / "bank").glob("accounts-*.json"))
    assert "pw-71ab0c3d5e" not in json.dumps(out)
    # The read op now lists the same answer, with no request.
    with using_http(lambda req: calls.append(req) or HttpResponse(500, b"")):
        listed = ops.call("simplefin.accounts", {"root": str(repo), "step": "bank"})
    assert listed["snapshot"] == out["snapshot"] and len(calls) == 1


def test_claim_is_for_the_command_line_only_and_never_shows_the_secret(repo, monkeypatch):
    sources = yaml.safe_load((repo / "sources.yaml").read_text())
    sources["steps"][0]["secret"] = "keychain:bookbot-test-simplefin"
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    import base64
    token = base64.b64encode(b"https://bridge.example.org/simplefin/claim/DEMO-0001").decode()
    store: dict[str, str] = {}
    requests = []
    monkeypatch.setattr(sf_ops, "read_setup_token", lambda: token + "\n")
    monkeypatch.setattr(secret_refs, "store", lambda ref, value: store.__setitem__(ref, value))
    monkeypatch.setattr(secret_refs, "resolve", lambda ref: store[ref])
    spec = next(o for o in ops.operations() if o.name == "simplefin.claim")
    assert spec.cli_only
    with pytest.raises(ops.OpError, match="command line only"):
        ops.call("simplefin.claim", {"root": str(repo), "step": "bank"})

    class Server:
        def __init__(self):
            self.tools: dict = {}

        def add_tool(self, fn, name=None, description=None):
            self.tools[name] = fn

    # Even when write tools are allowed, a command-line operation is never a tool.
    names = ops.attach(Server(), fixed={"root": str(repo)}, unconfirmed_writes=True)
    assert "simplefin_claim" not in names and "simplefin_fetch_accounts" not in names
    assert "simplefin_accounts" in names and "simplefin_remap" in names
    with using_http(lambda req: requests.append(req) or HttpResponse(200, ACCESS.encode())):
        dry = ops.run("simplefin.claim", {"root": str(repo), "step": "bank"})
        assert dry["ok"] and not dry["claimed"] and requests == [] and store == {}
        out = ops.run("simplefin.claim", {"root": str(repo), "step": "bank", "dry_run": False})
    assert out["claimed"] and store == {"keychain:bookbot-test-simplefin": ACCESS} and len(requests) == 1
    assert "pw-71ab0c3d5e" not in json.dumps(out) and token not in json.dumps(out)


def test_simplefin_ops_catch_tls_error_without_traceback(repo, tmp_path, monkeypatch):
    import base64

    sources = yaml.safe_load((repo / "sources.yaml").read_text())
    monkeypatch.setenv("BOOKBOT_CA_BUNDLE", str(tmp_path / "missing.pem"))

    # simplefin.fetch and simplefin.fetch_accounts use env:TEST_SIMPLEFIN_URL.
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    fetch_out = ops.run("simplefin.fetch", {"root": str(repo), "step": "bank"})
    assert not fetch_out["ok"] and "missing CA bundle" in fetch_out["message"]
    assert any("missing CA bundle" in a for a in fetch_out["alerts"])

    accts_out = ops.run("simplefin.fetch_accounts", {"root": str(repo), "step": "bank"})
    assert not accts_out["ok"] and "missing CA bundle" in accts_out["message"]
    assert any("missing CA bundle" in a for a in accts_out["alerts"])

    # simplefin.claim requires keychain:.
    sources["steps"][0]["secret"] = "keychain:bookbot-test-simplefin"
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    token = base64.b64encode(b"https://bridge.example.org/simplefin/claim/DEMO-0001").decode()
    monkeypatch.setattr(sf_ops, "read_setup_token", lambda: token + "\n")
    claim_out = ops.run("simplefin.claim", {"root": str(repo), "step": "bank", "dry_run": False})
    assert not claim_out["ok"] and "missing CA bundle" in claim_out["message"]


@pytest.mark.parametrize("name", ['bank" -a "x\ndelete-generic-password -s "other', "a b", "a'b", "a\\b", "", "x" * 101])
def test_a_keychain_name_outside_the_safe_set_is_refused_before_any_command(name):
    """Review 0.5, L5: the name of keychain:NAME went into the `security -i` command line on stdin unchecked. A quote
    or a new line could add arguments or a second command."""
    def run(cmd, **kw):
        pytest.fail(f"a command ran: {cmd}")
    with pytest.raises(secret_refs.SecretError):
        secret_refs.store(f"keychain:{name}", "https://u:p@h/x", run=run, platform="darwin")
    with pytest.raises(secret_refs.SecretError):
        secret_refs.resolve(f"keychain:{name}", run=run, platform="darwin")
    seen = {}
    secret_refs.store("keychain:bookbot-simplefin_2.x", "https://u:p@h/x", platform="darwin",
                      run=lambda cmd, input=None, **kw: seen.update(stdin=input) or subprocess.CompletedProcess(cmd, 0))
    assert seen["stdin"] == 'add-generic-password -U -s "bookbot-simplefin_2.x" -a "bookbot" -w "https://u:p@h/x"\n'


def test_claim_refuses_an_env_secret(repo):
    with pytest.raises(ops.OpError, match="must be keychain:NAME"):
        ops.run("simplefin.claim", {"root": str(repo), "step": "bank"})


# The runner.


def init_git(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "T")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")


def test_the_runner_runs_a_connector_step_with_an_injected_fetch_and_commits(repo):
    """The runner gives the connector step its command. The test runs that command in this process with an HTTP
    function of its own, so that no request leaves the machine."""
    init_git(repo)
    requests, commands = [], []

    def http(req):
        requests.append(req)
        return HttpResponse(200, (SF / "v2_day1.json").read_bytes())

    def sh(cmd, cwd, timeout=120, **kw):
        if "bookbot.connectors.run" in cmd:
            commands.append(cmd)
            pipeline, step = load_step(Path(cwd), cmd[cmd.index("--step") + 1])
            r = run_step(Path(cwd), pipeline, step, int(cmd[cmd.index("--days") + 1]), connector=SimpleFIN(http),
                         now=at(7), resolve=lambda ref: ACCESS)
            return 0, "\n".join([*r.lines, json.dumps(r.report)])
        return proc.sh(cmd, cwd, timeout, **kw)

    pipeline, _ = load_step(repo, "bank")
    said: list[str] = []
    report = runner.run(repo, pipeline, runner.Options(now=at(7), commit=True), sh=sh, say=said.append,
                        sleep=lambda s: None)
    assert report.ok and report.status == "ok" and report.commit, said
    assert commands[0][:3] == [sys.executable, "-m", "bookbot.connectors.run"] and commands[0][-2:] == ["--days", "14"]
    assert len(requests) == 1 and "@" not in requests[0].url
    assert set(git(repo, "show", "--name-only", "--format=", "HEAD").split()) == {OUT, "log.beancount"}
    (step,) = report.steps
    assert step["counts"]["new"] == 8 and step["counts"]["requests"] == 1
    assert any(d["kind"] == "categorize" for d in report.needs_decision)
    assert any(a.startswith("BALANCE DRIFT") for a in report.alerts)
    assert "pw-71ab0c3d5e" not in json.dumps(report.__dict__) + "\n".join(said) + git(repo, "log", "-1", "--format=%B")
    # A second run the same day, asked for again: the same answer gives nothing new and no change.
    report = runner.run(repo, pipeline, runner.Options(now=at(7), commit=True, only=["bank"]), sh=sh,
                        say=said.append, sleep=lambda s: None)
    assert report.ok and report.steps[0]["counts"].get("new", 0) == 0 and report.steps[0]["counts"]["dupes"] == 8
    assert git(repo, "status", "--porcelain", "--", OUT) == ""


def test_a_connector_step_in_a_real_process_fails_cleanly_before_any_request(repo, monkeypatch):
    """Before this version a connector step crashed the runner (IndexError). Now it runs the connector command. With
    no secret, or an access URL on a host that is not allowed, it fails before a request, and no secret is shown."""
    init_git(repo)
    pipeline, _ = load_step(repo, "bank")
    monkeypatch.delenv("TEST_SIMPLEFIN_URL", raising=False)
    report = runner.run(repo, pipeline, runner.Options(now=at(7)), say=lambda s: None, sleep=lambda s: None)
    (step,) = report.steps
    assert step["status"] == "failed" and "TEST_SIMPLEFIN_URL is not set" in step["error"]
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS.replace("bridge.example.org", "evil.example.net"))
    report = runner.run(repo, pipeline, runner.Options(now=at(7), only=["bank"]), say=lambda s: None,
                        sleep=lambda s: None)
    (step,) = report.steps
    assert step["status"] == "failed" and "not in allowed_hosts" in step["error"]
    assert "pw-71ab0c3d5e" not in json.dumps(report.__dict__)
    assert not (repo / ".ingest" / "simplefin").exists()  # No request was counted.


def test_the_command_of_a_connector_step_has_the_days_of_the_window(repo):
    _, step = load_step(repo, "bank")
    cmd = runner.connector_command(repo, step, 67)
    assert cmd[-4:] == ["--step", "bank", "--days", "67"] and str(repo) in cmd
    assert runner.connector_command(repo, step, 0)[-1] == "14"



# A reconnect: the server gives an account a new id.


def remap(root: Path, old: str, new: str, **kw) -> dict:
    return ops.run("simplefin.remap", {"root": str(root), "step": "bank", "old": old, "new": new, **kw})


def test_a_remap_after_a_reconnect_keeps_the_import_idempotent(repo):
    replay(repo, "v2_day1", 7)
    before = (repo / OUT).read_text()
    # Before the remap the new id is not mapped: nothing of the card is posted, and the alert names the remedy.
    r = replay(repo, "v2_day2", 8, text=reconnected("v2_day2"))
    assert r.report["unmapped"] == 1 and "TRN-C7" not in (repo / OUT).read_text()
    assert any(a.startswith("NOT MAPPED: SimpleFIN account ACT-CRD-0009") and "simplefin.remap" in a
               for a in r.report["alerts"])
    # A dry run by default; a real write needs the word on the api surface.
    dry = remap(repo, "ACT-CRD-0002", "ACT-CRD-0009")
    assert dry["ok"] and dry["entry"].endswith('custom "simplefin-remap" "ACT-CRD-0002" "ACT-CRD-0009"')
    assert dry["book_account"] == "Liabilities:Card:Example" and dry["lines_under_old"] == 7
    assert dry["file"] == f"home/sync/simplefin/{dt.date.today().year}.beancount" and dry["new_in_last_answer"]
    assert "simplefin-remap" not in "".join(p.read_text() for p in (repo / "home/sync/simplefin").glob("*.beancount"))
    with pytest.raises(ops.OpError, match="send the word 'REMAP'"):
        ops.call("simplefin.remap", {"root": str(repo), "step": "bank", "old": "ACT-CRD-0002", "new": "ACT-CRD-0009",
                                     "dry_run": False})
    out = ops.call("simplefin.remap", {"root": str(repo), "step": "bank", "old": "ACT-CRD-0002",
                                       "new": "ACT-CRD-0009", "dry_run": False}, confirm="REMAP")
    assert out["ok"] and checks_pass(repo)
    # The same answer again: the old lines are known under the new id. Only the new line is posted, under the new id.
    r = replay(repo, "v2_day2", 8, text=reconnected("v2_day2"))
    text = (repo / OUT).read_text()
    assert r.report["new"] == 1 and r.report["dupes"] == 7 and not r.report.get("unmapped")
    assert 'import-id: "simplefin:ACT-CRD-0009/TRN-C7"' in text and text.startswith(before.rstrip("\n"))
    # The check for changed line ids still holds: TRN-C2 is gone and TRN-C2X looks like it.
    (held,) = [d for d in r.report["needs_decision"] if d["kind"] == "possible-duplicate"]
    assert held["id"] == "simplefin:ACT-CRD-0009/TRN-C2X" and held["basis"] == ["simplefin:ACT-CRD-0002/TRN-C2"]
    again = replay(repo, "v2_day2", 8, text=reconnected("v2_day2"))
    assert again.report.get("new", 0) == 0 and again.files == [] and (repo / OUT).read_text() == text
    # The answer of before the reconnect (an old snapshot replayed) is still known too.
    assert replay(repo, "v2_day1", 7).report.get("new", 0) == 0
    assert checks_pass(repo)
    status = ops.run("simplefin.status", {"root": str(repo), "step": "bank"})
    assert status["remaps"] == ["ACT-CRD-0002 -> ACT-CRD-0009"]
    card = next(a for a in status["accounts"] if a["id"] == "ACT-CRD-0009")
    assert card["mapped"] == "Liabilities:Card:Example" and card["last_line"] == "2026-12-07"
    listed = ops.call("simplefin.accounts", {"root": str(repo), "step": "bank"})
    row = next(a for a in listed["accounts"] if a["id"] == "ACT-CRD-0009")
    assert row["mapped"] == "Liabilities:Card:Example" and row["remapped_from"] == ["ACT-CRD-0002"]
    # Done twice: nothing to do.
    assert "one account already" in remap(repo, "ACT-CRD-0002", "ACT-CRD-0009", dry_run=False)["message"]


def test_a_reconnect_that_also_changes_the_line_ids_holds_the_old_lines_for_a_person(repo):
    replay(repo, "v2_day1", 7)
    remap(repo, "ACT-CRD-0002", "ACT-CRD-0009", dry_run=False)
    r = replay(repo, "v2_day2", 8, text=reconnected("v2_day2", line_ids=True))
    held = {d["id"]: d["basis"] for d in r.report["needs_decision"] if d["kind"] == "possible-duplicate"}
    # Each card line of day 1 comes back under a new id: each is held, one to one, none is posted.
    assert held["simplefin:ACT-CRD-0009/TRN-Z1"] == ["simplefin:ACT-CRD-0002/TRN-C1"]
    assert sorted(b[0] for b in held.values()) == sorted(f"simplefin:ACT-CRD-0002/TRN-C{n}" for n in (1, 2, 3, 4, 5, 6, 8))
    text = (repo / OUT).read_text()
    assert "TRN-Z1" not in text and text.count('"TRANSIT FARE"') == 3
    assert r.report["new"] == 1 and "simplefin:ACT-CRD-0009/TRN-Z7" in text  # The one line that is new.
    assert checks_pass(repo)


def test_remap_refuses_a_bad_request(repo):
    replay(repo, "v2_day1", 7)
    with pytest.raises(ops.OpError, match="are the same"):
        remap(repo, "ACT-CRD-0002", "ACT-CRD-0002")
    with pytest.raises(ops.OpError, match="not an account id"):
        remap(repo, "ACT-CRD-0002", 'X" "Y')
    with pytest.raises(ops.OpError, match="not mapped in step bank and no line"):
        remap(repo, "ACT-NONE-0000", "ACT-CRD-0009")
    with pytest.raises(ops.OpError, match="mapped to Assets:Bank:Checking"):
        remap(repo, "ACT-CRD-0002", "ACT-CHK-0001")
    remap(repo, "ACT-CRD-0002", "ACT-CRD-0009", dry_run=False)
    with pytest.raises(ops.OpError, match="remapped to ACT-CRD-0009 already"):
        remap(repo, "ACT-CRD-0002", "ACT-CRD-0010")
    with pytest.raises(ops.OpError, match="replaced by ACT-CRD-0009"):
        remap(repo, "ACT-CRD-0010", "ACT-CRD-0002")
    # A chain works: 0002 -> 0009 -> 0010.
    assert remap(repo, "ACT-CRD-0009", "ACT-CRD-0010", dry_run=False)["ok"]
    text = (SF / "v2_day1.json").read_text().replace("ACT-CRD-0002", "ACT-CRD-0010")
    assert replay(repo, "v2_day1", 7, text=text).report.get("new", 0) == 0 and checks_pass(repo)


# The defaults that the owner chose.


def test_a_connector_step_with_no_window_days_asks_for_14_days(repo):
    sources = yaml.safe_load((repo / "sources.yaml").read_text())
    del sources["steps"][0]["window"]
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    _, step = load_step(repo, "bank")
    assert step.window.days == 14 and runner.connector_command(repo, step, 0)[-1] == "14"
    sources["steps"][0]["window"] = {"margin": 3}
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    _, step = load_step(repo, "bank")
    assert (step.window.days, step.window.margin, step.window.catch_up_max) == (14, 3, 90)
    sources["steps"][0]["window"] = {"days": 30}
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    assert load_step(repo, "bank")[1].window.days == 30  # A step that sets it keeps it.
    opts = SimpleFIN.Options(out="x/{year}.beancount")
    assert (opts.chunk_days, opts.max_requests_per_day, opts.raw_keep_days, opts.pending) == (45, 6, 90, "skip")


def test_saved_answers_are_deleted_after_90_days(repo):
    folder = repo / ".ingest" / "raw" / "bank"
    folder.mkdir(parents=True)
    for name in ("20260901-063700.json", "accounts-20260901-063700.json", "20260910-063700.json", "notes.json"):
        (folder / name).write_text("{}")
    snap = Snapshot("simplefin", "bank", at(7).isoformat(), "2026-11-23", 14, [{"status": 200, "body": {}}])
    path = run_module.save_snapshot(folder, snap, at(7))
    left = sorted(p.name for p in folder.glob("*.json"))
    assert left == sorted(["20260910-063700.json", "notes.json", path.name])  # 2026-09-01 is 97 days old.
    assert oct(path.stat().st_mode & 0o777) == "0o600" and (folder.parent / ".gitignore").read_text() == "*\n"


# A retry of the runner spends no request.


def test_a_retry_after_an_error_past_the_fetch_posts_the_saved_answer_with_no_request(repo, monkeypatch):
    """The first try fetches, saves the answer, then fails (here: `out` is not in `writes`). The retry of the runner
    adds --reuse-since, so it posts that saved answer again: one request in all."""
    init_git(repo)
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    requests, commands = [], []

    def http(req):
        requests.append(req)
        return HttpResponse(200, (SF / "v2_day1.json").read_bytes())

    good = (repo / "sources.yaml").read_text()
    write_sources(repo, out="home/elsewhere/{year}.beancount")  # The first try fails after its fetch.
    pipeline, _ = load_step(repo, "bank")
    (repo / "sources.yaml").write_text(good)

    def sh(cmd, cwd, timeout=120, **kw):
        if "bookbot.connectors.run" not in cmd:
            return proc.sh(cmd, cwd, timeout, **kw)
        commands.append(cmd)
        if len(commands) == 1:
            write_sources(repo, out="home/elsewhere/{year}.beancount")
        else:
            (repo / "sources.yaml").write_text(good)
        buf = io.StringIO()
        with using_http(http), contextlib.redirect_stdout(buf):
            code = run_module.main(cmd[3:])
        return code, buf.getvalue()

    report = runner.run(repo, pipeline, runner.Options(now=at(7), commit=False), sh=sh, say=lambda s: None,
                        sleep=lambda s: None)
    assert len(commands) == 2 and "--reuse-since" not in commands[0] and "--reuse-since" in commands[1]
    assert len(requests) == 1, "the retry asked the server again"
    (step,) = report.steps
    assert step["status"] == "ok" and step["counts"]["new"] == 8 and step["counts"].get("requests", 0) == 0
    assert (repo / OUT).exists() and len(list((repo / ".ingest" / "raw" / "bank").glob("*.json"))) == 1


def test_a_retry_with_no_good_saved_answer_fetches(repo, monkeypatch):
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    requests = []
    folder = repo / ".ingest" / "raw" / "bank"
    snapshot(repo, "v2_day1", 7)
    old = next(folder.glob("*.json"))
    os.utime(old, (time.time() - 3600, time.time() - 3600))  # Saved before this try: not reused.
    pipeline, step = load_step(repo, "bank")
    with using_http(lambda req: requests.append(req) or HttpResponse(200, (SF / "v2_day1.json").read_bytes())):
        r = run_step(repo, pipeline, step, 14, now=at(7), reuse_since=time.time() - 60)
    assert len(requests) == 1 and not r.reused and r.report["requests"] == 1


# A dry run checks what it would write.

STATEMENT = "home/ledger/statement.beancount"


def with_balance(root: Path, text: str = "2026-12-02 balance Liabilities:Card:Example  0.00 USD\n") -> None:
    """A balance entry of the book that holds now (no card line yet), dated after the first card line of the
    fixture (2026-12-01): the import brings that line late, so the balance breaks."""
    from bookbot.connectors.post import HEADER

    (root / OUT).parent.mkdir(parents=True, exist_ok=True)
    (root / OUT).write_text(HEADER.format(source="simplefin"))  # A book that imported before: its file exists.
    (root / STATEMENT).write_text(text)
    main = root / "home" / "main.beancount"
    main.write_text(main.read_text() + 'include "ledger/statement.beancount"\n')
    assert checks_pass(root)


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text() for p in sorted(root.rglob("*"))
            if p.is_file() and ".ingest" not in p.parts and not p.name.endswith(".picklecache")}


@pytest.fixture
def temp_dirs(monkeypatch):
    """The temporary folders of the checks of a dry run."""
    from bookbot.write import overlay

    made: list[Path] = []
    real = overlay.tempfile.mkdtemp

    def mkdtemp(*a, **kw):
        made.append(Path(real(*a, **kw)))
        return str(made[-1])

    monkeypatch.setattr(overlay.tempfile, "mkdtemp", mkdtemp)
    return made


def test_a_dry_run_with_a_late_line_that_breaks_a_balance_says_that_it_would_fail(repo, temp_dirs):
    with_balance(repo)
    before = tree(repo)
    r = replay(repo, "v2_day1", 7, dry_run=True)
    assert r.would_fail is True and r.report["would_fail"] is True
    assert any("Balance failed for 'Liabilities:Card:Example'" in e for e in r.report["check_errors"])
    (alert,) = [a for a in r.report["alerts"] if a.startswith("WOULD FAIL")]
    assert "home load:" in alert and "Liabilities:Card:Example" in alert and str(temp_dirs[0]) not in alert
    assert r.files == [OUT] and tree(repo) == before  # Nothing written.
    assert len(temp_dirs) == 1 and not temp_dirs[0].exists()
    # The same input in a real run: check.all fails and every file is put back.
    out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank", "dry_run": False})
    assert not out["ok"] and "put back" in out["message"] and tree(repo) == before


def test_a_clean_dry_run_is_checked_and_writes_nothing(repo, temp_dirs):
    before = tree(repo)
    r = replay(repo, "v2_day1", 7, dry_run=True)
    assert r.would_fail is False and r.report["would_fail"] is False and "check_errors" not in r.report
    assert "Checks on a temporary copy with the new entries: ok." in r.lines
    assert not any(a.startswith("WOULD FAIL") for a in r.report["alerts"])
    assert tree(repo) == before and len(temp_dirs) == 1 and not temp_dirs[0].exists()
    # A real run is not checked here: the runner (or the operation) runs check.all after it.
    r = replay(repo, "v2_day1", 7)
    assert r.would_fail is None and "would_fail" not in r.report and (repo / OUT).read_text() == EXPECTED_DAY1


def test_the_run_module_exits_1_on_a_dry_run_that_would_fail(repo):
    with_balance(repo)
    path = snapshot(repo, "v2_day1", 7)
    cmd = [sys.executable, "-m", "bookbot.connectors.run", "--root", str(repo), "--step", "bank", "--replay", str(path),
           "--dry-run"]
    done = subprocess.run(cmd, capture_output=True, text=True, check=False)
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert done.returncode == 1 and report["would_fail"] is True and "WOULD FAIL" in done.stdout
    assert "CORNER MARKET" not in (repo / OUT).read_text()


def test_the_replay_operation_reports_would_fail_on_a_dry_run(repo):
    with_balance(repo)
    snapshot(repo, "v2_day1", 7)
    out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank"})
    assert not out["ok"] and out["would_fail"] and "would be undone" in out["message"]
    assert any("Balance failed" in e for e in out["check_errors"]) and "CORNER MARKET" not in (repo / OUT).read_text()
    (repo / STATEMENT).write_text("")
    out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank"})
    assert out["ok"] and not out["would_fail"] and out["check_errors"] == []


def test_the_dry_run_of_a_remap_is_checked(repo, temp_dirs):
    replay(repo, "v2_day1", 7)
    out = remap(repo, "ACT-CRD-0002", "ACT-CRD-0009")
    assert out["ok"] and not out["would_fail"] and len(temp_dirs) == 1 and not temp_dirs[0].exists()


# A late line: a new line dated before a balance entry of the book. All data is invented.

EXCHANGE_LINE = "simplefin:ACT-CRD-0002/TRN-C0"


def with_exchange(root: Path, pad: bool = False) -> str:
    """A crypto account whose balance comes from a snapshot (a balance entry of 2026-12-02 on its parent account, or a
    pad and a balance entry on the account), and a rule that books the card line COIN EXCHANGE to it. Returns the
    body of a fetch that brings that line, dated 2026-11-30: late."""
    rules = root / "home" / "rules" / "simplefin.yaml"
    rules.write_text(rules.read_text() + '  - {id: exchange, payee: "coin exchange", to: Assets:Crypto:Exchange}\n')
    opens = "2026-11-01 open Assets:Crypto USD\n2026-11-01 open Assets:Crypto:Exchange USD\n"
    if pad:
        with_balance(root, opens + "2026-11-15 pad Assets:Crypto:Exchange Equity:Opening-Balances\n"
                           "2026-12-02 balance Assets:Crypto:Exchange  100.00 USD\n")
    else:
        with_balance(root, opens + '2026-11-15 * "Opening"\n  Assets:Crypto:Exchange  100.00 USD\n'
                           "  Equity:Opening-Balances\n2026-12-02 balance Assets:Crypto  100.00 USD\n")
    body = json.loads((SF / "v2_day1.json").read_text())
    card = next(a for a in body["accounts"] if a["id"] == "ACT-CRD-0002")
    posted = int(dt.datetime(2026, 11, 30, 12, tzinfo=dt.UTC).timestamp())
    card["transactions"].append({"id": "TRN-C0", "posted": posted, "amount": "-25.00", "description": "COIN EXCHANGE"})
    return json.dumps(body)


def test_a_late_line_before_a_balance_of_the_book_is_named_before_the_write(repo):
    body = with_exchange(repo)
    r = replay(repo, "v2_day1", 7, text=body, dry_run=True)
    assert r.report["late_lines"] == [{
        "import_id": EXCHANGE_LINE, "date": "2026-11-30", "text": "COIN EXCHANGE", "account": "Assets:Crypto:Exchange",
        "side": "other", "amount": "25.00", "currency": "USD", "balance_account": "Assets:Crypto",
        "balance_date": "2026-12-02", "later": 0}]
    assert ('LATE LINE: Assets:Crypto:Exchange: 2026-11-30 "COIN EXCHANGE" 25.00 USD (simplefin:ACT-CRD-0002/TRN-C0) is '
            "dated before the balance entry of 2026-12-02 on Assets:Crypto. Posting it changes that balance."
            ) in r.report["alerts"]
    # The dry run fails its checks on that balance, and names the late line as the likely cause.
    assert r.would_fail
    (cause,) = [a for a in r.report["alerts"] if a.startswith("LIKELY CAUSE")]
    assert cause.startswith('LIKELY CAUSE: the balance of Assets:Crypto on 2026-12-02 fails. The late line 2026-11-30 '
                            '"COIN EXCHANGE" 25.00 USD (simplefin:ACT-CRD-0002/TRN-C0) of step bank is dated before it.')
    assert "a rule that books the line to another account than Assets:Crypto:Exchange" in cause
    assert f'custom "import-ignore" "{EXCHANGE_LINE}"' in cause and "a check of the source of the balance" in cause


def test_a_real_run_that_a_late_line_breaks_is_undone_and_names_the_likely_cause(repo):
    body = with_exchange(repo)
    before = tree(repo)
    snapshot(repo, "v2_day1", 7, text=body)
    out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank", "dry_run": False})
    assert not out["ok"] and "put back" in out["message"] and "LIKELY CAUSE: the balance of Assets:Crypto" in out["message"]
    assert any(a.startswith("LATE LINE: Assets:Crypto:Exchange") for a in out["alerts"])
    assert tree(repo) == before  # The book is not changed to make the balance hold.


def test_the_runner_names_the_late_line_when_check_all_fails_on_its_balance(repo):
    body = with_exchange(repo)
    init_git(repo)

    def sh(cmd, cwd, timeout=120, **kw):
        if "bookbot.connectors.run" in cmd:
            pipeline, step = load_step(Path(cwd), "bank")
            r = run_step(Path(cwd), pipeline, step, 14, connector=SimpleFIN(lambda req: HttpResponse(200, body.encode())),
                         now=at(7), resolve=lambda ref: ACCESS)
            return 0, "\n".join([*r.lines, json.dumps(r.report)])
        return proc.sh(cmd, cwd, timeout, **kw)

    pipeline, _ = load_step(repo, "bank")
    report = runner.run(repo, pipeline, runner.Options(now=at(7), commit=True), sh=sh, say=lambda s: None,
                        sleep=lambda s: None)
    assert not report.ok and report.status == "checks failed" and not report.commit
    (step,) = report.steps
    assert step["status"] == "ok" and step["late_lines"][0]["import_id"] == EXCHANGE_LINE
    causes = [a for a in report.alerts if a.startswith("LIKELY CAUSE")]
    assert len(causes) == 1 and "of step bank" in causes[0] and causes[0] in step["alerts"]
    assert step["message"].startswith("LIKELY CAUSE: the balance of Assets:Crypto")
    assert "COIN EXCHANGE" not in (repo / OUT).read_text()  # Undone.
    assert git(repo, "status", "--porcelain", "--", "home") == ""
    assert "LIKELY CAUSE: the balance of Assets:Crypto on 2026-12-02 fails" in (repo / "log.beancount").read_text()


def test_a_line_before_a_pad_or_on_the_day_of_the_balance_is_not_late(repo):
    body = with_exchange(repo, pad=True)
    r = replay(repo, "v2_day1", 7, text=body, dry_run=True)
    assert "late_lines" not in r.report and not r.would_fail  # The pad takes the change.
    assert not any(a.startswith("LATE LINE") for a in r.report["alerts"])
    # The card balance of 2026-12-02: only the line of 2026-12-01 is before it, not the one of 2026-12-02.
    (repo / STATEMENT).write_text((repo / STATEMENT).read_text() + "2026-12-02 balance Liabilities:Card:Example  0.00 USD\n")
    r = replay(repo, "v2_day1", 7, text=body, dry_run=True)
    assert [(x["import_id"], x["side"]) for x in r.report["late_lines"]] == [("simplefin:ACT-CRD-0002/TRN-C0", "account"),
                                                                             ("simplefin:ACT-CRD-0002/TRN-C1", "account")]
    causes = [a for a in r.report["alerts"] if a.startswith("LIKELY CAUSE: the balance of Liabilities:Card:Example")]
    assert r.would_fail and len(causes) == 2  # A line on the account of the step: no rule can move it.
    assert all("a rule that books" not in a and "a decision on the line" in a for a in causes)


# The host kit: fetch a step with no posting (bookbot.api.host.fetch_step).


def test_fetch_step_fetches_saves_and_makes_records_but_posts_nothing(repo, monkeypatch):
    from bookbot.api import host

    git(repo, "init", "-q")
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    write_sources(repo, max_requests_per_day=1)
    requests = []
    with using_http(lambda req: requests.append(req) or HttpResponse(200, (SF / "v2_day1.json").read_bytes())):
        got = host.fetch_step(repo, "bank", now=at(7))
        assert isinstance(got, host.Fetched) and got.requests == len(requests) == 1 and got.step == "bank"
        spent = host.fetch_step(repo, "bank", now=at(7))  # The budget of the step: 1 a day.
        assert spent.snapshot.skipped and "SIMPLEFIN BUDGET" in spent.snapshot.alerts[0]
        assert spent.requests == 0 and spent.path is None and spent.batch.skipped
    assert got.snapshot.responses[0]["body"] == json.loads((SF / "v2_day1.json").read_text())
    assert got.path is not None and got.path.parent == repo / ".ingest" / "raw" / "bank"
    assert got.path.stat().st_mode & 0o777 == 0o600
    ids = {t.import_id for t in got.batch.txns}
    assert len(ids) >= 8 and all(i.startswith("simplefin:ACT-") for i in ids) and got.batch.balances
    assert not (repo / OUT).exists() and len(requests) == 1
    # The saved answer again, or a Snapshot that wraps an older archive: no request, the same records.
    again = host.fetch_step(repo, "bank", raw=got.path, now=at(8))
    body = json.loads((SF / "v2_day1.json").read_text())
    wrapped = host.fetch_step(repo, "bank", now=at(8), raw=Snapshot(
        "simplefin", "bank", at(7).isoformat(), "2026-11-23", 14,
        [{"what": "accounts", "params": {}, "status": 200, "body": body}]))
    for other in (again, wrapped):
        assert other.requests == 0 and other.path is None
        assert {t.import_id for t in other.batch.txns} == ids
    assert len(requests) == 1 and not (repo / OUT).exists()


def test_fetch_step_refuses_a_snapshot_of_another_connector(repo):
    from bookbot.api import host

    snap = Snapshot("csv", "bank", at(7).isoformat(), "2026-11-23", 14, [])
    with pytest.raises(ConnectorError, match="the snapshot is of the connector csv"):
        host.fetch_step(repo, "bank", raw=snap)


# Ids that an older importer wrote (options.known_ids).

OLDER = """
2026-11-20 * "CORNER MARKET #12"
  simplefin_id: "{value}"
  Liabilities:Card:Example                 -42.10 USD
  Expenses:Uncategorized                    42.10 USD
"""


@pytest.mark.parametrize(("form", "value", "known"), [
    ("sfin:{line}", "sfin:TRN-C1", True),
    ("{account}/{line}", "ACT-CRD-0002/TRN-C1", True),
    ("{account}/{line}", "ACT-CHK-0001/TRN-C1", False),  # Another account.
    ("sfin:{line}", "TRN-C1", False),  # Not of the form.
])
def test_a_line_that_an_older_importer_booked_is_not_posted_again(repo, form, value, known):
    sync = repo / "home" / "ledger" / "sync-accounts.beancount"
    sync.write_text(sync.read_text() + OLDER.format(value=value))
    write_sources(repo, known_ids=[{"meta": "simplefin_id", "form": form}])
    r = replay(repo, "v2_day1", 7, dry_run=True, check=False)
    text = "".join(r.added.values())
    assert ("TRN-C1" in text) is not known
    assert r.report["new"] == (7 if known else 8) and r.report.get("dupes", 0) == (1 if known else 0)


def test_known_ids_follow_a_remap_and_bad_forms_are_refused(repo):
    sync = repo / "home" / "ledger" / "sync-accounts.beancount"
    sync.write_text(sync.read_text() + OLDER.format(value="ACT-CRD-0002/TRN-C1")
                    + '\n2026-11-21 custom "simplefin-remap" "ACT-CRD-0002" "ACT-CRD-0009"\n')
    write_sources(repo, known_ids=[{"meta": "simplefin_id", "form": "{account}/{line}"}],
                  accounts={**ACCOUNTS, "ACT-CRD-0009": {"account": "Liabilities:Card:Example"}})
    r = replay(repo, "v2_day1", 7, text=reconnected("v2_day1"), dry_run=True, check=False)
    assert "TRN-C1" not in "".join(r.added.values()) and r.report["dupes"] == 1
    for bad in ({"meta": "Simplefin", "form": "{line}"}, {"meta": "simplefin_id", "form": "sfin"},
                {"meta": "simplefin_id", "form": "{line}/{line}"}, {"meta": "x", "form": "{id}{line}"}):
        with pytest.raises(Exception, match="known_ids"):
            write_sources(repo, known_ids=[bad])
            load_step(repo, "bank")


def test_seventy_three_lines_to_sort_are_all_counted(repo):
    """The list of the report stops at 50 lines. The number of waiting lines does not."""
    body = json.loads((SF / "v2_day1.json").read_text(encoding="utf-8"))
    card = next(a for a in body["accounts"] if a["id"] == "ACT-CRD-0002")
    line = dict(card["transactions"][0])
    card["transactions"] = [{**line, "id": f"NEW-{n}", "payee": "", "description": f"UNKNOWN SHOP {n}"}
                            for n in range(73)]
    body["accounts"] = [card]
    path = snapshot(repo, "many", 7, text=json.dumps(body))
    pipeline, step = load_step(repo, "bank")
    run = run_step(repo, pipeline, step, 14, raw=path, now=at(7), dry_run=True)
    assert (run.report["new"], run.report["waiting_total"], len(run.report["needs_decision"])) == (73, 73, 50)
    assert "73 lines wait for your decision" in run.report["summary"]
    for dry_run in (True, False):
        out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank", "dry_run": dry_run})
        assert out["ok"] and out["waiting_total"] == 73 and len(out["needs_decision"]) == 50
        assert "73 new lines wait for a decision" in out["message"] and "waiting_total" not in out["counts"]
    again = ops.run("simplefin.replay", {"root": str(repo), "step": "bank"})
    assert again["waiting_total"] == 0 and again["message"] == "nothing new"


def test_a_line_held_as_a_possible_duplicate_counts_too(repo):
    replay(repo, "v2_day1", 7)
    report = replay(repo, "v2_day1", 8, text=reconnected("v2_day1", line_ids=True).replace("ACT-CRD-0009",
                                                                                          "ACT-CRD-0002")).report
    assert report["suspect"] and report["waiting_total"] == len(report["needs_decision"])


# The import-ids of v0.6.1. They are written here as they were then: a change of one imports the line again.


def test_the_lines_of_the_last_version_come_in_with_no_new_line(repo):
    path = repo / OUT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(EXPECTED_DAY1, encoding="utf-8", newline="\n")
    before = path.read_bytes()
    report = replay(repo, "v2_day1", 7).report
    assert report.get("new", 0) == 0 and report["dupes"] == 8 and path.read_bytes() == before
    line = next(r for r in ops.run("review.list", {"root": str(repo), "book": "home"})["items"]
                if r["import_id"] == "simplefin:ACT-CRD-0002/TRN-C2")
    ops.run("tx.edit", {"root": str(repo), "book": "home", "import_id": line["import_id"], "payee": "My cart",
                        "account": "Expenses:Transit", "dry_run": False})
    report = replay(repo, "v2_day1", 7).report  # A rename and a new category change no identity.
    assert report.get("new", 0) == 0 and report["dupes"] == 8


def test_the_lines_of_a_staged_step_all_wait(repo):
    """A staged step gives each line the flag !, also one that a rule sorted: review.list has them all."""
    sources = yaml.safe_load((repo / "sources.yaml").read_text(encoding="utf-8"))
    sources["steps"][0]["profile"] = "staged"
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources), encoding="utf-8", newline="\n")
    report = replay(repo, "v2_day1", 7).report
    listed = ops.run("review.list", {"root": str(repo), "book": "home"})
    ours = {r["import_id"] for r in listed["items"] if r["import_id"].startswith("simplefin:")}
    assert report["new"] == report["waiting_total"] == listed["total"] == 8 and report["unmatched"] == 2
    assert {d["id"] for d in report["needs_decision"]} == ours and len(ours) == 8  # Each one time.
    assert "8 lines wait for your decision (flag !)" in report["summary"]
    assert ["rule: groceries"] in [d["basis"] for d in report["needs_decision"]]


def many_lines(prefix: str) -> str:
    body = json.loads((SF / "v2_day1.json").read_text(encoding="utf-8"))
    card = next(a for a in body["accounts"] if a["id"] == "ACT-CRD-0002")
    line = dict(card["transactions"][0])
    card["transactions"] = [{**line, "id": f"{prefix}-{n}", "payee": "", "description": f"UNKNOWN SHOP {n}"}
                            for n in range(73)]
    body["accounts"] = [card]
    return json.dumps(body)


def test_seventy_three_possible_duplicates_are_counted_and_the_list_stops_at_fifty(repo, monkeypatch):
    replay(repo, "v2_day1", 7, text=many_lines("NEW"))
    before = (repo / OUT).read_bytes()
    report = replay(repo, "v2_day1", 8, text=many_lines("OTHER")).report
    assert (report.get("new", 0), report["suspect"], report["waiting_total"]) == (0, 73, 73)
    assert len(report["needs_decision"]) == 50 and (repo / OUT).read_bytes() == before
    assert "73 possible duplicates wait for your decision (not in the books yet" in report["summary"]
    assert "lines wait" not in report["summary"]  # Those are the ones of review.list.
    raw = max((repo / ".ingest/raw/bank").glob("*.json")).read_text(encoding="utf-8")
    assert all(f"OTHER-{n}" in raw for n in range(73))  # Each id, for an import-ignore.
    out = ops.run("simplefin.replay", {"root": str(repo), "step": "bank"})
    assert out["waiting_total"] == 73 and len(out["needs_decision"]) == 50
    assert out["message"].startswith("nothing new. 73 possible duplicates wait for a decision")


def test_the_list_of_a_connector_that_posts_itself_is_cut_too(repo, monkeypatch):
    from bookbot.connectors.post import Result

    monkeypatch.setattr(SimpleFIN, "post_batch", lambda *a, **k: Result(needs_decision=[{"id": n} for n in range(73)]),
                        raising=False)
    report = replay(repo, "v2_day1", 7).report
    assert report["waiting_total"] == 73 and len(report["needs_decision"]) == 50
    assert "73 lines wait for your decision" in report["summary"]


@pytest.mark.parametrize("late", [[], [{"account": "Assets:Bank", "date": "2026-12-01", "count": 1}]])
def test_a_result_with_its_old_fields_by_position_still_counts(repo, monkeypatch, late):
    """A connector outside bookbot (post_batch) may give the six fields that a Result had before waiting_total."""
    from bookbot.connectors.post import Result

    old = Result({}, {}, {}, [], [{"id": n} for n in range(73)], late)
    assert old.late_lines == late and old.waiting_total is None
    monkeypatch.setattr(SimpleFIN, "post_batch", lambda *a, **k: old, raising=False)
    report = replay(repo, "v2_day1", 7).report
    assert report["waiting_total"] == 73 and len(report["needs_decision"]) == 50
    assert report.get("late_lines", []) == late


def test_post_guard_and_post_forward_validators(repo):
    from decimal import Decimal

    from bookbot.config import load_books
    from bookbot.connectors import Batch, ImportedTxn, PostingOptions
    from bookbot.connectors import post as post_mod

    with pytest.raises(ConnectorError, match="blocked by validator"):
        post_mod._guard(
            '2026-12-01 * "Shop" "Note"\n  Assets:Bank:Checking  -10.00 USD\n  Expenses:Office  10.00 USD\n',
            validators=[lambda e: "blocked by validator"],
        )

    book = load_books(repo)["home"]
    opts = PostingOptions(out="home/sync/simplefin/{year}.beancount",
                          accounts={"ACT-1": {"account": "Assets:Bank:Checking"}})
    batch = Batch(txns=[ImportedTxn(
        import_id="simplefin:ACT-1/T1", account_ref="ACT-1", date=dt.date(2026, 12, 1),
        amount=Decimal("-10.00"), currency="USD", narration="Coffee",
    )])
    with pytest.raises(ConnectorError, match="custom refusal"):
        post_mod.post(batch, book, repo, opts, source="simplefin", today=dt.date(2026, 12, 7),
                      validators=[lambda e: "custom refusal"])

    # A generator validator must not be exhausted on the first output file.
    (repo / "home" / "sync" / "simplefin").mkdir(parents=True, exist_ok=True)
    two_year_batch = Batch(txns=[
        ImportedTxn(import_id="simplefin:ACT-1/Y2025", account_ref="ACT-1", date=dt.date(2025, 12, 1),
                    amount=Decimal("-10.00"), currency="USD", narration="Coffee 2025"),
        ImportedTxn(import_id="simplefin:ACT-1/Y2026", account_ref="ACT-1", date=dt.date(2026, 12, 1),
                    amount=Decimal("-10.00"), currency="USD", narration="Coffee 2026"),
    ])

    def reject_2026(entry):
        return "2026 rejected" if entry.date.year == 2026 else None

    with pytest.raises(ConnectorError, match="2026 rejected"):
        post_mod.post(two_year_batch, book, repo, opts, source="simplefin", today=dt.date(2026, 12, 7),
                      validators=(fn for fn in [reject_2026]))


def test_posting_options_extra_meta_validates_and_sanitizes(repo):
    from decimal import Decimal

    from pydantic import ValidationError

    from bookbot.config import load_books
    from bookbot.connectors import Batch, ImportedTxn, PostingOptions
    from bookbot.connectors import post as post_mod

    reserved = ("import-id", "filename", "lineno", "rule", "raw-description", "transacted", "category")
    for bad in (*([k] for k in reserved), ["BadKey"], ["has space"], ["1abc"]):
        with pytest.raises(ValidationError):
            PostingOptions(out="home/sync/simplefin/{year}.beancount", extra_meta=bad)

    # render_txn skips reserved keys even when called directly.
    txn = ImportedTxn(
        import_id="simplefin:ACT-1/T-RES", account_ref="ACT-1", date=dt.date(2026, 12, 1),
        amount=Decimal("-5.00"), currency="USD", narration="Tea",
        extra={k: f"evil-{k}" for k in reserved} | {"tx-ref": "ok-val"},
    )
    rendered = post_mod.render_txn(txn, "Assets:Bank:Checking", "Expenses:Uncategorized", "!",
                                   extra_meta=[*reserved, "tx-ref"])
    for k in reserved:
        assert f"evil-{k}" not in rendered
    assert '  tx-ref: "ok-val"' in rendered

    opts = PostingOptions(
        out="home/sync/simplefin/{year}.beancount",
        accounts={"ACT-1": {"account": "Assets:Bank:Checking"}},
        extra_meta=["tx-ref", "memo-note", "tx-ref"],
    )
    assert opts.extra_meta == ["tx-ref", "memo-note"]
    book = load_books(repo)["home"]
    batch = Batch(txns=[ImportedTxn(
        import_id="simplefin:ACT-1/T2", account_ref="ACT-1", date=dt.date(2026, 12, 1),
        amount=Decimal("-5.00"), currency="USD", narration="Tea",
        extra={"tx-ref": "ref\nwith\x00\"ctrl\"", "memo-note": "clean note", "secret-extra": "should not appear"},
    )])
    res = post_mod.post(batch, book, repo, opts, source="simplefin", today=dt.date(2026, 12, 7))
    text = res.added[repo / OUT]
    assert '  tx-ref: "ref with \\"ctrl\\""' in text
    assert '  memo-note: "clean note"' in text
    assert "secret-extra" not in text and "should not appear" not in text
