"""Connector steps: posting, idempotency, the ops and the runner. No network: snapshots of invented SimpleFIN answers
(tests/fixtures/simplefin), or an HTTP function of the test. All ids, names and amounts are invented."""

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.connectors import ConnectorError, Snapshot
from bookbot.connectors import ops as sf_ops
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.run import load_step, run_step
from bookbot.connectors.simplefin import HttpResponse, SimpleFIN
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


def snapshot(root: Path, name: str, day: int, days: int = 14) -> Path:
    """A saved snapshot of a fixture body, as a fetch on that day would save it."""
    body = json.loads((SF / f"{name}.json").read_text())
    start = (at(day).date() - dt.timedelta(days=days)).isoformat()
    snap = Snapshot("simplefin", "bank", at(day).isoformat(), start, days,
                    [{"what": "accounts", "params": {}, "status": 200, "body": body}])
    path = root / ".ingest" / "raw" / "bank" / f"{at(day):%Y%m%d-%H%M%S}-{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(snap.to_json())
    return path


def replay(root: Path, name: str, day: int, **kw):
    pipeline, step = load_step(root, "bank")
    return run_step(root, pipeline, step, 14, raw=snapshot(root, name, day), now=at(day), **kw)


def checks_pass(root: Path) -> bool:
    return ops.run("check.all", {"root": str(root), "books": ["home"]})["ok"]


EXPECTED_DAY1 = '''; Imported by bookbot (simplefin). Generated: new entries are added at the end.
; A person may change an entry: its import-id keeps it from coming back. To keep a deleted line out, add
; custom "import-ignore" "<import-id>" to the book.

2026-12-01 * "Corner Market" "CORNER MARKET #12"
  import-id: "simplefin:CON-0002/ACT-CRD-0002/TRN-C1"
  rule: "groceries"
  transacted: 2026-11-30
  Liabilities:Card:Example                       -42.10 USD
  Expenses:Groceries                              42.10 USD

2026-12-02 ! "COFFEE CART"
  import-id: "simplefin:CON-0002/ACT-CRD-0002/TRN-C2"
  Liabilities:Card:Example                        -5.00 USD
  Expenses:Uncategorized                           5.00 USD

2026-12-03 * "TRANSIT FARE"
  import-id: "simplefin:CON-0002/ACT-CRD-0002/TRN-C3"
  rule: "transit"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Transit                                 2.75 USD

2026-12-03 * "TRANSIT FARE"
  import-id: "simplefin:CON-0002/ACT-CRD-0002/TRN-C4"
  rule: "transit"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Transit                                 2.75 USD

2026-12-03 * "TRANSIT FARE"
  import-id: "simplefin:CON-0002/ACT-CRD-0002/TRN-C5"
  rule: "transit"
  Liabilities:Card:Example                        -2.75 USD
  Expenses:Transit                                 2.75 USD

2026-12-04 * "PAYMENT THANK YOU"
  import-id: "simplefin:CON-0002/ACT-CRD-0002/TRN-C6"
  rule: "card-payment"
  Liabilities:Card:Example                        50.00 USD
  Assets:Bank:Checking                           -50.00 USD

2026-12-05 * "Electricity"
  import-id: "simplefin:CON-0001/ACT-CHK-0001/TRN-K1"
  rule: "power"
  raw-description: "CITY POWER BILL"
  Assets:Bank:Checking                           -60.00 USD
  Expenses:Utilities                              60.00 USD

2026-12-06 ! "SNACK BAR"
  import-id: "simplefin:CON-0002/ACT-CRD-0002/TRN-C8"
  Liabilities:Card:Example                        -3.00 USD
  Expenses:Uncategorized                           3.00 USD

2026-12-07 custom "observed-balance" Assets:Bank:Checking 1234.56 USD
  import-id: "simplefin-observed:ACT-CHK-0001/2026-12-07"
  ledger: "8295.35 USD"

2026-12-07 balance Liabilities:Card:Example                        -8.35 USD
  import-id: "simplefin-balance:ACT-CRD-0002/2026-12-07"
'''


def test_a_fixed_snapshot_gives_exactly_this_text(repo):
    """The output is a contract: the same snapshot and book give the same bytes."""
    r = replay(repo, "v2_day1", 7)
    assert (repo / OUT).read_text() == EXPECTED_DAY1
    assert r.files == [OUT]
    assert r.report["new"] == 8 and r.report["unmatched"] == 2 and r.report["balances_ok"] == 1
    assert [d["kind"] for d in r.report["needs_decision"]] == ["categorize", "categorize"]
    assert checks_pass(repo)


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
    assert held["id"].endswith("TRN-C2X") and held["basis"] == ["simplefin:CON-0002/ACT-CRD-0002/TRN-C2"]
    assert r.report["pending"] == 1 and not (repo / PENDING).exists()  # Pending: skip.
    assert checks_pass(repo)


def test_a_pending_line_moves_from_the_pending_file_to_the_book_when_it_posts(repo):
    write_sources(repo, pending="file", pending_out=PENDING)
    replay(repo, "v2_day1", 7)
    r = replay(repo, "v2_day2", 8)
    assert r.report["pending"] == 1 and "Pending: BOOK SHOP -12.00 USD" in (repo / PENDING).read_text()
    assert "simplefin-pending:CON-0001/ACT-CHK-0001/TRN-K2" in (repo / PENDING).read_text()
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
        '2026-12-07 custom "import-ignore" "simplefin:CON-0002/ACT-CRD-0002/TRN-C2"\n')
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


def test_accounts_lists_the_server_accounts_with_one_request(repo, monkeypatch):
    calls = []

    def http(req):
        calls.append(req)
        return HttpResponse(200, (SF / "v2_day1.json").read_bytes())

    monkeypatch.setattr(sf_ops, "_http", http)
    monkeypatch.setenv("TEST_SIMPLEFIN_URL", ACCESS)
    out = ops.run("simplefin.accounts", {"root": str(repo), "step": "bank"})
    assert out["ok"] and len(calls) == 1 and "balances-only=1" in calls[0].url and out["requests_today"] == 1
    rows = {r["id"]: r for r in out["accounts"]}
    assert rows["ACT-CRD-0002"]["mapped"] == "Liabilities:Card:Example" and rows["ACT-SAV-0003"]["ignored"]
    assert list((repo / ".ingest" / "raw" / "bank").glob("accounts-*.json"))
    assert "pw-71ab0c3d5e" not in json.dumps(out)


def test_claim_is_for_the_command_line_only_and_never_shows_the_secret(repo, monkeypatch):
    sources = yaml.safe_load((repo / "sources.yaml").read_text())
    sources["steps"][0]["secret"] = "keychain:bookbot-test-simplefin"
    (repo / "sources.yaml").write_text(yaml.safe_dump(sources))
    import base64
    token = base64.b64encode(b"https://bridge.example.org/simplefin/claim/DEMO-0001").decode()
    store: dict[str, str] = {}
    requests = []
    monkeypatch.setattr(sf_ops, "read_setup_token", lambda: token + "\n")
    monkeypatch.setattr(sf_ops, "_http", lambda req: requests.append(req) or HttpResponse(200, ACCESS.encode()))
    monkeypatch.setattr(secret_refs, "store", lambda ref, value: store.__setitem__(ref, value))
    monkeypatch.setattr(secret_refs, "resolve", lambda ref: store[ref])
    spec = next(o for o in ops.operations() if o.name == "simplefin.claim")
    assert spec.cli_only
    with pytest.raises(ops.OpError, match="command line only"):
        ops.call("simplefin.claim", {"root": str(repo), "step": "bank"})

    class Server:
        tools: dict = {}

        def add_tool(self, fn, name=None, description=None):
            self.tools[name] = fn

    assert "simplefin_claim" not in ops.attach(Server(), fixed={"root": str(repo)})
    dry = ops.run("simplefin.claim", {"root": str(repo), "step": "bank"})
    assert dry["ok"] and not dry["claimed"] and requests == [] and store == {}
    out = ops.run("simplefin.claim", {"root": str(repo), "step": "bank", "dry_run": False})
    assert out["claimed"] and store == {"keychain:bookbot-test-simplefin": ACCESS} and len(requests) == 1
    assert "pw-71ab0c3d5e" not in json.dumps(out) and token not in json.dumps(out)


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

