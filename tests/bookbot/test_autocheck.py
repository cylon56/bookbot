"""The morning check: off until a person turns it on, at most one time on a day, and never a change of what is in the
books. The clock is one of the test. The bank is made up (test_simplefin_connect.Bank)."""

import datetime as dt
import importlib.util
import json
import threading
from pathlib import Path

import pytest

from bookbot.fava import household_actions, household_jobs
from bookbot.periods.ops import LockIn, periods_lock
from bookbot.pipeline import autocheck, runlock, runner, status
from bookbot.pipeline.autocheck import Ticker, is_time
from bookbot.pipeline.ops import ExecuteIn, pipeline_execute


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


jobs = _load("test_household_jobs")
bank_of, git, files = jobs.bank_of, jobs.git, jobs.files
TODAY = dt.date.today()
IMPORTS = jobs.IMPORTS


class On:
    morning_check, time = True, "07:00"


class Off:
    morning_check, time = False, "07:00"


def at(hour: int, minute: int = 0, day: dt.date = TODAY) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute)).astimezone()


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    return jobs.keep_homes(tmp_path_factory.mktemp("kept"))["checked"]


@pytest.fixture
def home(kept, tmp_path, monkeypatch):
    """A home whose bank was connected and checked, with a server that just started."""
    it = kept.again(tmp_path / "home", monkeypatch)
    it.bank.asked.clear()
    # The checks of the person were on the day before: a bank is due one time on a day.
    path = it.root / ".ingest" / household_jobs.CHECKS
    path.write_text(path.read_text(encoding="utf-8").replace(
        f'"good": "{TODAY}"', f'"good": "{TODAY - dt.timedelta(days=1)}"'), encoding="utf-8", newline="\n")
    return it


def ticker(home, now: dt.datetime, settings=On) -> Ticker:
    """The clock of the server, as Household.start_clock makes it, with no thread."""
    house, made = home.web.app.house, []
    real = autocheck.Ticker.start
    autocheck.Ticker.start = lambda self: made.append(self)
    try:
        house.start_clock()
    finally:
        autocheck.Ticker.start = real
    house.ticker = None
    made[0].now = lambda: now
    if settings is not None:
        made[0].settings = lambda: settings
    return made[0]


def runs(home) -> list[dict]:
    return autocheck.load(home.root / ".ingest")


# When


def test_it_is_off_until_a_person_turns_it_on(home):
    look = ticker(home, at(23, 59), settings=None)  # The preferences of the books.
    assert not look.look() and home.bank.fetches == 0 and runs(home) == []
    home.web.do("prefs.save", automation={"morning_check": True, "time": "06:30"})
    assert home.get("connections")["automatic"] == {"on": True, "time": "06:30", "runs": []}
    assert look.look() and home.bank.fetches == 1
    home.web.do("prefs.save", automation={"morning_check": False, "time": "06:30"})
    look.now = lambda: at(8, day=TODAY + dt.timedelta(days=1))
    assert not look.look() and home.bank.fetches == 1


@pytest.mark.parametrize("now, settings, want", [
    (at(6, 59), On, False), (at(7), On, True), (at(7, 1), On, True), (at(23, 59), On, True), (at(0), On, False),
    (at(23, 59), Off, False)])
def test_the_time_of_day(now, settings, want):
    assert is_time(now, settings) is want


def test_one_time_on_a_day_also_after_a_restart_and_a_long_sleep(tmp_path):
    ran = []
    look = Ticker(tmp_path, lambda: On, lambda day: ran.append(day) or {"ok": True, "said": []})
    for now in (at(6), at(7), at(7, 1), at(12), at(23)):
        look.now = lambda now=now: now
        look.look()
    assert ran == [TODAY]
    look = Ticker(tmp_path, lambda: On, look.check)  # Another server on the same day.
    look.now = lambda: at(20)
    assert not look.look() and len(ran) == 1
    look.now = lambda: at(15, day=TODAY + dt.timedelta(days=4))  # The computer slept: the next look is the check.
    assert look.look() and not look.look() and len(ran) == 2
    look.now = lambda: at(16)  # The clock went back: that day had its check.
    assert not look.look() and len(ran) == 2


@pytest.mark.parametrize("fault", ["an error", "a stop"])
def test_a_check_that_fails_is_not_tried_again_on_that_day(tmp_path, fault):
    ran = []

    def check(day):
        ran.append(day)
        raise (RuntimeError if fault == "an error" else SystemExit)("SECRET")

    for _ in range(3):  # Each time a new server.
        look = Ticker(tmp_path, lambda: On, check, now=lambda: at(9))
        for _ in range(3):
            try:
                look.look()
            except (RuntimeError, SystemExit):
                pass
    assert len(ran) == 1
    [row] = autocheck.load(tmp_path)
    assert (row["ok"], row["said"]) == (False, [autocheck.STOPPED]) and "SECRET" not in json.dumps(row)


def test_with_no_place_for_the_day_nothing_runs_and_nothing_is_tried_again(tmp_path, monkeypatch):
    ran, tries = [], []

    def save(folder, rows):
        tries.append(1)
        raise OSError

    monkeypatch.setattr(autocheck, "save", save)
    look = Ticker(tmp_path, lambda: On, ran.append, now=lambda: at(9))
    for _ in range(3):
        try:
            look.look()
        except OSError:
            pass
    assert ran == [] and len(tries) == 1


def test_the_thread_looks_until_it_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(autocheck, "LOOK_SECONDS", 0.01)
    ran, also = threading.Event(), []

    def fails():
        also.append(1)
        raise RuntimeError

    look = Ticker(tmp_path, lambda: On, lambda day: ran.set() or {"ok": True}, also=fails, now=lambda: at(9))
    look.start()
    assert ran.wait(10)
    while len(also) < 3:
        pass
    look.stop()
    seen = len(also)
    assert not look._thread.is_alive() and len(also) == seen


# What it does


SORTED = """
2026-01-01 open Expenses:Pets

{day} * "Vet" "Sorted by hand ; with a comment"
  import-id: "simplefin:ACT-1/OLD-1"
  Expenses:Pets          30.00 USD
  Assets:Bank:Checking  -30.00 USD
; a note of the owner

{day} ! "Mystery" "It waits"
  import-id: "simplefin:ACT-1/OLD-2"
  Expenses:Uncategorized  5.00 USD
  Assets:Bank:Checking   -5.00 USD
"""


def test_each_earlier_entry_stays_byte_for_byte_and_new_lines_are_sorted_by_the_rules(home):
    """The probe of the plan: a sorted entry, one that waits and one of a closed month, and the clock past the time."""
    from bookbot.edit.ops import RuleIn, rules_add

    path = home.root / IMPORTS
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + SORTED.format(day=TODAY),
                    encoding="utf-8", newline="\n")
    past = (TODAY - dt.timedelta(days=100)).replace(day=5)
    year = home.root / f"books/personal/years/{past.year}.beancount"
    closed = f'\n{past} * "Closed" ""\n  Expenses:Gifts  9.00 USD\n  Assets:Cash\n'
    year.write_text((year.read_text(encoding="utf-8") if year.exists() else "") + closed, encoding="utf-8",
                    newline="\n")
    git(home.root, "add", "-A")
    git(home.root, "commit", "-qm", "by hand")
    assert periods_lock(LockIn(period=f"{past:%Y-%m}", root=str(home.root), dry_run=False)).written
    git(home.root, "add", "-A")
    git(home.root, "commit", "-qm", "a closed month")
    assert rules_add(RuleIn(payee="NEWS STAND", account="Expenses:Personal", accounts=["Assets:Bank:Checking"],
                            root=str(home.root), dry_run=False, commit=True))["written"]
    before = files(home.root, ".git", ".ingest")
    home.bank.add("T-20", TODAY, "-2.50", "NEWS STAND")
    home.bank.add("T-21", TODAY, "-7.75", "NEW SHOP")
    home.bank.lines.append((bank_of.CHECKING, "OLD-1", TODAY, "-30.00", "VET CLINIC"))  # The bank sends it again.
    home.bank.lines.append((bank_of.CHECKING, "OLD-2", TODAY, "-5.00", "MYSTERY"))
    head = git(home.root, "rev-parse", "HEAD")
    assert ticker(home, at(7, 5)).look() and home.bank.fetches == 1
    after = files(home.root, ".git", ".ingest")
    assert {k for k in after if after[k] != before.get(k)} == {IMPORTS} and set(after) == set(before)
    assert after[IMPORTS].startswith(before[IMPORTS].rstrip(b"\n"))
    added = after[IMPORTS][len(before[IMPORTS]):].decode()
    assert "Expenses:Personal" in added and " ! " in added and "VET" not in added and "MYSTERY" not in added
    assert git(home.root, "rev-parse", "HEAD^") == head and "Trigger: morning" in git(home.root, "log", "-1")
    [row] = runs(home)
    assert (row["ok"], row["new"], row["waits"], row["day"]) == (True, 2, 1, TODAY.isoformat())
    assert not any(w in json.dumps(row) for w in ("NEWS", "NEW SHOP", "2.50"))
    assert not home.get("history")["changes"][0]["here"]  # Nobody looked at it: Undo first shows what goes back.
    [shown] = home.get("connections")["automatic"]["runs"]
    assert shown["parts"] == [{"name": "My banks", "ok": True, "said": ""}] and home.leaks() == []


def test_a_connector_that_changes_an_earlier_line_adds_nothing(home, monkeypatch):
    """The check of the bytes is a wall of its own: it does not rest on how the posting code writes."""
    real = household_actions._Refresh._run
    [path] = [home.root / p for p in jobs.bank_imports(home)
              if "CORNER SHOP" in (home.root / p).read_text(encoding="utf-8")]

    def run(self, cmd, *args):
        got = real(self, cmd, *args)
        if "bookbot.connectors.run" in cmd:
            before_text = path.read_text(encoding="utf-8")
            text = before_text.replace("CORNER SHOP", "corner shop")
            assert text != before_text
            path.write_text(text, encoding="utf-8", newline="\n")
            made = json.loads(self.made_file.read_text(encoding="utf-8"))
            from bookbot.dashboards import custom

            self.made_file.write_text(json.dumps({**made, str(path): custom.digest(text.encode())}),
                                      encoding="utf-8", newline="\n")
        return got

    monkeypatch.setattr(household_actions._Refresh, "_run", run)
    home.bank.add("T-30", TODAY, "-1.00", "KIOSK")
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    assert ticker(home, at(8)).look()
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    [row] = runs(home)
    assert not row["ok"] and row["parts"][0]["said"] == household_actions.EARLIER_LINES


def test_a_failed_check_puts_all_back_and_shows_on_the_page(home, monkeypatch):
    from bookbot import ops

    real, calls = ops.run, []

    def run(name, *args, **more):
        out = real(name, *args, **more)
        if name == "check.all":
            calls.append(1)
            out = {**out, "ok": False, "results": [{**r, "ok": False} for r in out["results"][:1]]}
        return out

    monkeypatch.setattr(ops, "run", run)
    home.bank.add("T-40", TODAY, "-1.00", "KIOSK")
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    look = ticker(home, at(8))
    assert look.look() and not look.look() and calls == [1] and home.bank.fetches == 1
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    assert git(home.root, "status", "--porcelain") == ""
    shown = home.get("connections")
    assert not shown["automatic"]["runs"][0]["ok"] and "added nothing" in shown["automatic"]["runs"][0]["parts"][0][
        "said"]
    assert home.row()["failed"] and "did not work" in home.row()["problems"][0]["text"]


@pytest.mark.parametrize("fails", ["blocked", "refused", "timeout", "crash", "echo"])
def test_a_bank_that_fails_is_asked_once_and_says_no_secret(home, fails):
    home.bank.fails = fails
    look = ticker(home, at(8))
    assert look.look() and not look.look() and home.bank.fetches == 1 and home.leaks() == []
    assert household_jobs.NO_ANSWER["blocked"] == runs(home)[0]["parts"][0]["said"] or fails != "blocked"


def test_it_respects_the_limit_of_the_day(home):
    path = home.root / ".ingest/simplefin/bank-usage.json"
    path.write_text(json.dumps({"day": str(TODAY), "count": 6}), encoding="utf-8", newline="\n")
    assert ticker(home, at(8)).look() and home.bank.fetches == 0
    assert "tomorrow" in runs(home)[0]["parts"][0]["said"]


@pytest.mark.parametrize("change, asked", [("triggers: [cli]", 0), ("triggers: [morning]", 1), ("fed_by: me", 0)])
def test_it_respects_who_may_run_a_step(home, change, asked):
    path = home.root / "sources.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("    schedule: daily\n    windowed", f"    {change}\n"
                    "    schedule: daily\n    windowed", 1).replace("  schedule: daily\n  windowed",
                                                                    f"  {change}\n  schedule: daily\n  windowed", 1),
                    encoding="utf-8", newline="\n")
    assert change in path.read_text(encoding="utf-8")
    git(home.root, "commit", "-qam", "who")
    assert ticker(home, at(8)).look() and home.bank.fetches == asked


def test_a_bank_that_was_checked_today_is_not_asked_again(home):
    home.bank.add("T-50", TODAY, "-1.00", "KIOSK")
    home.check()
    home.bank.asked.clear()
    assert ticker(home, at(8)).look() and home.bank.fetches == 0
    assert runs(home)[0]["said"] == ["No bank was due for a check."]


def test_while_another_refresh_runs_the_day_is_not_used_up(home):
    look = ticker(home, at(8))
    with open(home.root / ".ingest/run.lock", "a+", encoding="utf-8", newline="\n") as lock:
        assert runlock.take(lock) and not look.look()
    assert runs(home) == [] and home.bank.fetches == 0
    house = home.web.app.house
    assert house.gate.acquire(blocking=False) and not look.look()
    house.gate.release()
    assert look.look() and home.bank.fetches == 1


# One refresh on a day


def execute(home, **more) -> dict:
    return pipeline_execute(ExecuteIn(root=str(home.root), dry_run=False, **more)).model_dump()


def test_a_scheduled_refresh_does_nothing_after_the_morning_check(home):
    home.bank.fails = "timeout"  # Also when the check failed: it was the one of this day.
    assert ticker(home, at(8)).look()
    home.bank.asked.clear()
    before = files(home.root, ".git", ".ingest")
    got = execute(home, scheduled=True)
    assert got["ok"] and got["steps"] == {} and "the morning check of the household pages was today" in got["status"]
    assert got["result_line"].startswith("REFRESH RESULT: OK.") and home.bank.fetches == 0
    assert files(home.root, ".git", ".ingest") == before


def test_a_refresh_in_a_terminal_does_not_run_beside_a_job(home, monkeypatch):
    with open(home.root / ".ingest/run.lock", "a+", encoding="utf-8", newline="\n") as lock:
        assert runlock.take(lock)
        got = execute(home)
        assert not got["ok"] and got["result_line"] == (
            "REFRESH RESULT: FAILED. not run: ledger busy. Another refresh is in progress. Not committed.")
        assert home.bank.fetches == 0
        # A background run (pipeline.run) holds the lock for this very command, so that one runs.
        monkeypatch.setenv(runlock.BACKGROUND_ENV, "1")
        monkeypatch.setattr(runner, "run", lambda *a, **more: runner.Report(ok=True, run="x", status="it ran"))
        assert execute(home)["status"] == "it ran"


def test_after_a_scheduled_refresh_there_is_no_morning_check(home):
    state = {"run": "x", "trigger": "cli", "started": at(6, 30).isoformat(), "running": False, "status": "ok"}
    (home.root / ".ingest/status.json").write_text(json.dumps(state), encoding="utf-8", newline="\n")
    assert not ticker(home, at(8)).look() and home.bank.fetches == 0 and runs(home) == []
    state["trigger"] = "button"  # The person checked one bank on the page: that is no refresh of the day.
    (home.root / ".ingest/status.json").write_text(json.dumps(state), encoding="utf-8", newline="\n")
    assert ticker(home, at(8)).look()


def test_the_run_log_tells_other_computers(tmp_path):
    log = tmp_path / "runs.beancount"
    entry = '{day} custom "ingest-run" "r"\n  kind: "ingest-run"\n  run: "r"\n  trigger: "{who}"\n  status: "failed"\n'
    log.write_text(entry.format(day=TODAY, who="schedule"), encoding="utf-8", newline="\n")
    assert autocheck.other_run(tmp_path, tmp_path, log, TODAY)
    assert not autocheck.other_run(tmp_path, tmp_path, log, TODAY + dt.timedelta(days=1))
    log.write_text(entry.format(day=TODAY, who="morning"), encoding="utf-8", newline="\n")
    assert not autocheck.other_run(tmp_path, tmp_path, log, TODAY) and status.log_entries(log)


def test_recorded_step_does_not_suppress_morning_check(tmp_path):
    log = tmp_path / "runs.beancount"
    rec = (
        f'{TODAY} custom "ingest-run" "r1"\n'
        '  kind: "ingest-run"\n'
        '  run: "r1"\n'
        '  trigger: "external"\n'
        '  status: "ok"\n'
        '  partial: "record"\n'
    )
    log.write_text(rec, encoding="utf-8", newline="\n")
    assert not autocheck.other_run(tmp_path, tmp_path, log, TODAY)

    ext = (
        f'{TODAY} custom "ingest-run" "r2"\n'
        '  kind: "ingest-run"\n'
        '  run: "r2"\n'
        '  trigger: "external"\n'
        '  status: "ok"\n'
    )
    log.write_text(ext, encoding="utf-8", newline="\n")
    assert autocheck.other_run(tmp_path, tmp_path, log, TODAY)

    sched = (
        f'{TODAY} custom "ingest-run" "r3"\n'
        '  kind: "ingest-run"\n'
        '  run: "r3"\n'
        '  trigger: "schedule"\n'
        '  status: "ok"\n'
    )
    log.write_text(rec + "\n" + sched, encoding="utf-8", newline="\n")
    assert autocheck.other_run(tmp_path, tmp_path, log, TODAY)


def test_the_close_of_the_server_waits_for_the_check(home, monkeypatch):
    house = home.web.app.house
    went, go = threading.Event(), threading.Event()
    monkeypatch.setattr(household_jobs, "morning", lambda house, day: went.set() or go.wait(30) and {"ok": True})
    monkeypatch.setattr(autocheck, "is_time", lambda now, settings: True)
    house.start_clock()
    assert went.wait(30)
    closing = threading.Thread(target=house.close)
    closing.start()
    closing.join(0.3)
    assert closing.is_alive()
    go.set()
    closing.join(30)
    assert not closing.is_alive() and runs(home)[0]["ok"]
