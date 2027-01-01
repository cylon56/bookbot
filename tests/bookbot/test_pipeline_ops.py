"""The pipeline operations on a small repo: the plan, the status and the start of a run."""

import datetime as dt
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.pipeline import status
from bookbot.pipeline.sources import load_pipeline
from bookbot.testing import copy_repo, no_gpg_env

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"  # The shared fixtures of the tests.
FIXTURE = FIXTURES / "bookbot_repo"
SOURCES = """
pipeline:
  command: [sh, -c, "echo {trigger} > ran.txt"]
  log: log.beancount
steps:
  - {id: bank, run: [x], feeds: [bank-biz], windowed: true, writes: ["biz/ledger/2025.beancount"]}
  - {id: prices, run: [x], schedule: weekly}
sources:
  - {id: bank-biz, name: Bank, book: biz, files: ["biz/ledger/2025.beancount"], schedule: daily, stale_days: 10, how: run it}
  - {id: closed, book: biz, files: ["biz/ledger/2024.beancount"], schedule: closed, stale_days: 1}
  - {id: note, book: biz, input: {file: note.yaml, key: as_of}, stale_days: 5, how: edit note.yaml}
"""
LOG = """
2026-11-20 custom "ingest-run" "r1"
  kind: "ingest-run"
  run: "r1"
  status: "ok"
2026-11-20 custom "ingest-step" "r1 bank"
  kind: "ingest-step"
  run: "r1"
  step: "bank"
  status: "ok"
2026-11-25 custom "ingest-run" "r2"
  kind: "ingest-run"
  run: "r2"
  status: "checks failed"
2026-11-25 custom "ingest-step" "r2 bank"
  kind: "ingest-step"
  run: "r2"
  step: "bank"
  status: "ok"
2026-11-26 custom "ingest-step" "r3 prices"
  kind: "ingest-step"
  run: "r3"
  step: "prices"
  status: "skipped"
"""


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURE, tmp_path / "repo")
    (root / "sources.yaml").write_text(SOURCES)
    (root / "log.beancount").write_text(LOG)
    (root / "note.yaml").write_text("as_of: 2026-11-01\n")
    return root


def test_last_good_runs_leave_out_failed_checks_and_skipped_steps(repo):
    assert status.last_good_runs(repo / "log.beancount") == {"bank": dt.date(2026, 11, 20)}
    assert status.last_good_runs(repo / "log.beancount", kept_only=False) == {"bank": dt.date(2026, 11, 25)}
    assert status.last_good_runs(repo / "nope.beancount") == {}


def test_source_status_gives_the_age_and_the_state(repo):
    rows = {r.id: r for r in status.source_status(load_pipeline(repo / "sources.yaml"), repo, dt.date(2026, 11, 30))}
    assert rows["bank-biz"].state == "old" and rows["bank-biz"].last.startswith("2025") and rows["bank-biz"].file_count == 1
    assert rows["closed"].state == "closed"
    assert (rows["note"].last, rows["note"].age, rows["note"].state) == ("2026-11-01", 29, "old")


def test_plan_names_the_due_steps_the_window_and_the_old_sources(repo):
    out = ops.run("pipeline.plan", {"root": str(repo), "today": "2026-11-30"})
    assert out["ok"] and not out["running"]
    assert out["due"] == [{"step": "bank", "reason": "last good run 10 days ago", "fetch_days": 30},
                          {"step": "prices", "reason": "never run", "fetch_days": 0}]
    assert [s["source"] for s in out["stale"]] == ["bank-biz", "note"]
    late = ops.run("pipeline.plan", {"root": str(repo), "today": "2027-06-01"})
    assert late["due"][0]["fetch_days"] == 90 and "may be missing" in late["gaps"][0]


def test_status_reads_the_status_file(repo):
    (repo / ".ingest").mkdir()
    (repo / ".ingest" / "status.json").write_text(json.dumps({
        "run": "r9", "running": False, "status": "checks failed", "phase": "done",
        "steps": [{"id": "bank", "status": "ok"}, {"id": "prices", "status": "failed"}], "alerts": ["A"]}))
    out = ops.run("pipeline.status", {"root": str(repo)})
    assert (out["ok"], out["steps"], out["failed"], out["alerts"]) == (False, {"ok": 1, "failed": 1}, ["prices"], ["A"])
    assert out["source"] == "state" and out["note"] == ""


def test_with_no_status_file_the_status_is_the_newest_run_of_the_run_log(repo):
    """A new clone or a cloud session has no status file. The status said ok: true with every field empty."""
    out = ops.run("pipeline.status", {"root": str(repo)})
    assert (out["ok"], out["source"], out["run"], out["status"], out["started"]) == (
        False, "run log", "r2", "checks failed", "2026-11-25")
    assert out["steps"] == {"ok": 1} and out["note"] == ("no status file on this machine; the last run in the run log "
                                                          "(log.beancount): r2 at 2026-11-25, checks failed")
    (repo / "log.beancount").write_text(LOG + """
2026-11-27 custom "ingest-run" "r4"
  kind: "ingest-run"
  run: "r4"
  started: "2026-11-27T06:00:00+00:00"
  trigger: "cloud-daily"
  status: "ok"
  committed: "abc123"
  summary: "1 step. ALERTS: BALANCE OLD: Assets:Bank. bank: new 2"
2026-11-27 custom "ingest-step" "r4 bank"
  kind: "ingest-step"
  run: "r4"
  step: "bank"
  status: "failed"
""")
    out = ops.run("pipeline.status", {"root": str(repo)})
    assert (out["ok"], out["run"], out["trigger"], out["commit"], out["failed"]) == (
        True, "r4", "cloud-daily", "abc123", ["bank"])
    assert out["alerts"] == ["BALANCE OLD: Assets:Bank"] and "r4 at 2026-11-27T06:00:00+00:00, ok" in out["note"]
    (repo / "log.beancount").unlink()
    out = ops.run("pipeline.status", {"root": str(repo)})
    assert (out["ok"], out["source"], out["run"]) == (False, "", "")
    assert out["note"] == "no run recorded: no status file on this machine, and no run in the run log (log.beancount)"


R5 = """
2026-11-28 custom "ingest-run" "r5"
  kind: "ingest-run"
  run: "r5"
  status: "ok"
  committed: "this commit"
"""


def test_this_commit_in_the_run_log_becomes_the_commit_that_added_the_run(repo):
    """The runner writes the log before its commit, so the entry says "this commit". The status names that commit."""
    env = {**os.environ, **no_gpg_env(), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"}

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True,
                              text=True).stdout.strip()

    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    (repo / "log.beancount").write_text(LOG + R5)
    out = ops.run("pipeline.status", {"root": str(repo)})  # Not committed yet: git does not know it.
    assert out["run"] == "r5" and out["commit"] == "" and out["note"].endswith(
        "r5 at 2026-11-28, ok; its commit is not known here (a shallow clone, or not committed)")
    git("commit", "-q", "-am", "the run")
    sha = git("rev-parse", "--short", "HEAD")
    (repo / "log.beancount").write_text(LOG + R5 + "; a later change of the log\n")
    git("commit", "-q", "-am", "later")
    out = ops.run("pipeline.status", {"root": str(repo)})
    assert out["commit"] == sha and out["note"].endswith("r5 at 2026-11-28, ok")
    shallow = repo.parent / "shallow"  # A cloud checkout: one commit, which seems to add the whole log.
    git("clone", "-q", "--depth", "1", f"file://{repo}", str(shallow))
    out = ops.run("pipeline.status", {"root": str(shallow)})
    assert out["run"] == "r5" and out["commit"] == "" and "its commit is not known here" in out["note"]


def test_run_is_a_dry_run_by_default_and_a_real_run_starts_the_command(repo):
    out = ops.run("pipeline.run", {"root": str(repo)})
    assert out["started"] is False and out["plan"]["due"] and not (repo / "ran.txt").exists()
    with pytest.raises(ops.OpError, match="send the word 'REFRESH'"):
        ops.call("pipeline.run", {"root": str(repo), "dry_run": False})
    out = ops.call("pipeline.run", {"root": str(repo), "dry_run": False, "trigger": "api"}, confirm="REFRESH")
    assert out["ok"] and out["started"] and out["pid"] > 0
    for _ in range(200):
        if (repo / "ran.txt").exists():
            break
        time.sleep(0.1)
    assert (repo / "ran.txt").read_text().strip() == "api"
    with pytest.raises(ops.OpError, match="trigger is one of"):
        ops.run("pipeline.run", {"root": str(repo), "trigger": "fax"})


def test_a_second_run_is_refused_while_one_is_in_progress(repo):
    p = load_pipeline(repo / "sources.yaml")
    slow = p.model_copy(update={"pipeline": p.pipeline.model_copy(update={"command": ["sleep", "3"]})})
    status.start(slow, repo, "cli")
    with pytest.raises(status.RunBusy):
        status.start(slow, repo, "cli")


def test_the_dry_run_of_execute_shows_the_plan_of_its_own_inputs(repo):
    """The dry run of pipeline.execute is what a person confirms: it gives `only`, `everything` and `trigger` to the
    plan, and says whether the run commits. Before, it showed the plain plan whatever the inputs were."""
    plain = ops.run("pipeline.execute", {"root": str(repo)})
    assert {d["step"] for d in plain["plan"]["due"]} == {"bank", "prices"} and plain["would_commit"] is False
    only = ops.run("pipeline.execute", {"root": str(repo), "only": ["prices"], "commit": True})
    assert only["plan"]["due"] == [{"step": "prices", "reason": "asked", "fetch_days": 0}]
    assert only["would_commit"] is True and only["status"] == "dry run: nothing ran"
    (repo / "sources.yaml").write_text(SOURCES.replace("schedule: weekly}", "schedule: weekly, triggers: [button]}"))
    mcp = ops.run("pipeline.execute", {"root": str(repo), "trigger": "mcp"})
    assert [d["step"] for d in mcp["plan"]["due"]] == ["bank"]  # prices runs on the button only.


def test_schedule_render_gives_the_full_path_of_the_program_and_a_log_folder_that_exists(repo, tmp_path, monkeypatch):
    """cron and launchd have no PATH of a shell, and launchd does not make the folder of its log."""
    import plistlib

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sh = bin_dir / "sh"
    sh.write_text("#!/bin/sh\n")
    sh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    out = ops.run("schedule.render", {"root": str(repo), "label": "books.test"})
    assert f"&& {sh} -c " in out["crontab"]
    plist = plistlib.loads(out["launchd"].encode())
    assert plist["ProgramArguments"][0] == str(sh)
    assert plist["StandardOutPath"] == str(Path.home() / "Library/Logs/books.test.log")
    assert "run: sh -c " in out["github_actions"] and str(sh) not in out["github_actions"]  # PATH of the runner.
    assert any(str(sh) in n for n in out["notes"])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    out = ops.run("schedule.render", {"root": str(repo), "log": "/var/log/books.log"})
    assert "&& sh -c " in out["crontab"] and "not on the PATH here" in out["notes"][0]
    assert plistlib.loads(out["launchd"].encode())["StandardOutPath"] == "/var/log/books.log"


def test_the_plan_lists_a_step_fed_elsewhere_as_not_due_and_its_source_still_goes_old(repo):
    sources = repo / "sources.yaml"
    sources.write_text(SOURCES.replace("  - {id: prices, run: [x], schedule: weekly}\n",
                                       "  - {id: prices, run: [x], schedule: weekly}\n"
                                       "  - {id: mail, run: [x], fed_by: an agent that reads the mailbox, feeds: [note]}\n"))
    out = ops.run("pipeline.plan", {"root": str(repo), "today": "2026-11-30"})
    assert [d["step"] for d in out["due"]] == ["bank", "prices"] and out["not_due"] == 1
    assert out["not_due_steps"] == [{"step": "mail", "reason": "fed by an agent that reads the mailbox", "fetch_days": 0}]
    assert "note" in [s["source"] for s in out["stale"]]
    dry = ops.run("pipeline.execute", {"root": str(repo)})
    assert "mail" not in [d["step"] for d in dry["plan"]["due"]]


def test_a_report_with_no_total_counts_its_list():
    from bookbot.pipeline.ops import run_summary, waiting_total
    from bookbot.pipeline.runner import Report

    report = Report(ok=True, run="r", status="ok", steps=[{"id": "s", "status": "ok"}], needs_decision=[{}, {}])
    assert waiting_total(report) == 2 and "2 waiting for a decision" in run_summary(report)
    report.waiting_total = 73
    assert waiting_total(report) == 73 and "73 waiting for a decision" in run_summary(report)


def test_the_summary_of_a_run_tells_held_duplicates_from_the_lines_of_review_list():
    from bookbot.pipeline.ops import run_summary
    from bookbot.pipeline.runner import Report

    report = Report(ok=True, run="r", status="ok", steps=[{"id": "s", "status": "ok", "counts": {"suspect": 73}}],
                    waiting_total=73)
    held = "73 possible duplicates waiting for a decision (not in the books yet)"
    assert f"0 new lines added, {held}" in run_summary(report)
    assert "review.list" not in run_summary(report)
    report.waiting_total = 75
    assert "2 waiting for a decision (review.list), 73 possible duplicates waiting" in run_summary(report)


def test_pipeline_record_dry_run_and_write_with_log_dir(repo):
    from bookbot.pipeline import morning

    sources = repo / "sources.yaml"
    sources.write_text(
        """
pipeline:
  log: pipeline.log
  log_dir: runs
  log_copies: [runs_copy]
  keep_runs: 5
steps:
  - {id: mail, name: Mail agent, run: [x], fed_by: the mail agent}
  - {id: bank, name: Bank, run: [x]}
sources: []
""",
        encoding="utf-8",
    )
    (repo / "pipeline.log").write_text('include "runs/*.beancount"\n', encoding="utf-8")

    # Dry run previews without writing.
    dry = ops.run("pipeline.record", {"root": str(repo), "step": "mail", "status": "ok", "counts": {"new": 3}})
    assert dry["ok"] and dry["dry_run"] is True and dry["files"] == []
    assert 'partial: "record"' in dry["entry"] and 'step: "mail"' in dry["entry"]
    assert not (repo / "runs").exists()

    # Unknown step is refused.
    with pytest.raises(ops.OpError, match="no step 'nope'"):
        ops.run("pipeline.record", {"root": str(repo), "step": "nope"})

    # Requires RECORD confirmation word.
    with pytest.raises(ops.OpError, match="send the word 'RECORD'"):
        ops.call("pipeline.record", {"root": str(repo), "step": "mail", "dry_run": False})

    # Real write creates run file, copy, and updates last_good_runs while marking partial: "record".
    done = ops.call(
        "pipeline.record",
        {"root": str(repo), "step": "mail", "status": "ok", "trigger": "mail-agent", "counts": {"new": 3},
         "dry_run": False},
        confirm="RECORD",
    )
    assert done["ok"] and not done["dry_run"]
    assert any(f.startswith("runs/") and f.endswith("-mail-agent.beancount") for f in done["files"])
    assert any(f.startswith("runs_copy/") and f.endswith("-mail-agent.beancount") for f in done["files"])
    assert "pipeline.log" in done["files"]

    pipeline = load_pipeline(sources)
    assert status.pipeline_last_good_runs(pipeline, repo) == {"mail": dt.date.today()}
    entries = status.pipeline_log_entries(pipeline, repo)
    s = morning.summarize(entries, dt.date.today())
    assert s.newest is not None and s.newest.run == done["run"]
    # Verify status reads log_dir cleanly when no state file exists.
    st = ops.run("pipeline.status", {"root": str(repo)})
    assert st["ok"] and st["source"] == "run log" and st["run"] == done["run"]


def test_pipeline_record_handles_ledger_busy(repo, monkeypatch):
    import contextlib

    from bookbot.write import lock as lock_mod

    sources = repo / "sources.yaml"
    sources.write_text(
        """
pipeline:
  log: pipeline.log
  log_dir: runs
steps:
  - {id: mail, name: Mail agent, run: [x], fed_by: the mail agent}
sources: []
""",
        encoding="utf-8",
    )

    @contextlib.contextmanager
    def busy_lock(*args, **kwargs):
        raise lock_mod.LedgerBusy("The ledger is busy. Held by test.")
        yield

    monkeypatch.setattr(lock_mod, "ledger_lock", busy_lock)
    with pytest.raises(ops.OpError, match="ledger is busy"):
        ops.call("pipeline.record", {"root": str(repo), "step": "mail", "dry_run": False}, confirm="RECORD")


def test_pipeline_record_cli_outputs_json_error_on_ledger_busy(repo, monkeypatch, capsys):
    import contextlib

    from bookbot.write import lock as lock_mod

    sources = repo / "sources.yaml"
    sources.write_text(
        """
pipeline:
  log: pipeline.log
  log_dir: runs
steps:
  - {id: mail, name: Mail agent, run: [x], fed_by: the mail agent}
sources: []
""",
        encoding="utf-8",
    )

    @contextlib.contextmanager
    def busy_lock(*args, **kwargs):
        raise lock_mod.LedgerBusy("The ledger is busy. Held by test.")
        yield

    monkeypatch.setattr(lock_mod, "ledger_lock", busy_lock)
    code = ops.cli(["pipeline.record", "--root", str(repo), "--step", "mail", "--no-dry-run", "--json", "{}"])
    out = capsys.readouterr().out.strip()
    assert code == 2
    payload = json.loads(out)
    assert payload["ok"] is False and "ledger is busy" in payload["error"].lower()


def test_pipeline_record_chooses_filename_under_lock_without_overwrite(repo, monkeypatch):
    import contextlib

    from bookbot.pipeline import ops as pipe_ops
    from bookbot.write import lock as lock_mod

    sources = repo / "sources.yaml"
    sources.write_text(
        """
pipeline:
  log: pipeline.log
  log_dir: runs
  log_copies: [runs_copy]
steps:
  - {id: mail, name: Mail agent, run: [x], fed_by: the mail agent}
sources: []
""",
        encoding="utf-8",
    )
    fixed = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=dt.UTC)

    class FixedDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is None else fixed.astimezone(tz)

    monkeypatch.setattr(pipe_ops.dt, "datetime", FixedDateTime)
    base = fixed.astimezone().strftime("%Y%m%d-%H%M%S")

    first = ops.call("pipeline.record", {"root": str(repo), "step": "mail", "dry_run": False}, confirm="RECORD")
    second = ops.call("pipeline.record", {"root": str(repo), "step": "mail", "dry_run": False}, confirm="RECORD")
    assert first["run"] == base
    assert second["run"] == f"{base}-2"
    assert (repo / "runs" / f"{base}-external.beancount").is_file()
    assert (repo / "runs" / f"{base}-2-external.beancount").is_file()
    assert (repo / "runs_copy" / f"{base}-external.beancount").is_file()
    assert (repo / "runs_copy" / f"{base}-2-external.beancount").is_file()

    # Verify filename selection happens after acquiring ledger_lock.
    raced_file = repo / "runs" / f"{base}-3-external.beancount"
    real_lock = lock_mod.ledger_lock

    @contextlib.contextmanager
    def racing_lock(*args, **kwargs):
        with real_lock(*args, **kwargs):
            raced_file.write_text("; written by earlier holder\n", encoding="utf-8")
            yield

    monkeypatch.setattr(lock_mod, "ledger_lock", racing_lock)
    third = ops.call("pipeline.record", {"root": str(repo), "step": "mail", "dry_run": False}, confirm="RECORD")
    assert third["run"] == f"{base}-4"
    assert raced_file.read_text(encoding="utf-8") == "; written by earlier holder\n"
    assert (repo / "runs" / f"{base}-4-external.beancount").is_file()
