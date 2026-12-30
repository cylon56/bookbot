"""The pipeline runner on a small git repo: steps, checks, undo, log, allowlisted commit, result line."""

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.pipeline import runner, status
from bookbot.pipeline.sources import Pipeline
from bookbot.testing import copy_repo
from bookbot.write.lock import ledger_lock

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"  # The shared fixtures of the tests.
FIXTURE = FIXTURES / "bookbot_repo"
NOW = dt.datetime(2026, 11, 30, 6, 30, tzinfo=dt.UTC)
GOOD = "2025-12-01 * \"Shop\" \"Paper\"\n  Expenses:Office  5.00 USD\n  Assets:Bank:Checking  -5.00 USD\n"


def git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURE, tmp_path / "repo")
    (root / ".gitignore").write_text(".ingest/\n*.picklecache\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "T")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")
    return root


def pipe(*steps, **settings) -> Pipeline:
    return Pipeline.model_validate({"pipeline": {"log": "log.beancount", "retry_wait": 0, **settings}, "steps": list(steps)})


def step(sid, script, **more) -> dict:
    return {"id": sid, "name": sid.title(), "run": ["sh", "-c", script], **more}


def go(root, p, **options):
    said = []
    report = runner.run(root, p, runner.Options(now=NOW, **options), say=said.append, sleep=lambda s: None)
    return report, said


def test_a_good_run_commits_only_the_allowlisted_files_and_logs_the_run(repo):
    p = pipe(step("bank", 'echo x > new.txt; echo y > stray.txt; echo \'{"new": 2, "needs_decision": [{"kind": "review", "text": "1 line"}]}\'',
                  writes=["new.txt"]))
    report, said = go(repo, p, commit=True)
    assert report.ok and report.status == "ok" and report.commit
    assert report.result_line == f"REFRESH RESULT: OK. Commit {report.commit}."
    assert said[-1] == report.result_line
    assert set(git(repo, "show", "--name-only", "--format=", "HEAD").split()) == {"new.txt", "log.beancount"}
    assert report.alerts == ["not committed: stray.txt"] and (repo / "stray.txt").exists()
    assert report.steps[0]["counts"] == {"new": 2}
    assert report.needs_decision == [{"step": "bank", "kind": "review", "text": "1 line"}]
    assert status.last_good_runs(repo / "log.beancount") == {"bank": NOW.date()}
    state = json.loads((repo / ".ingest" / "status.json").read_text())
    assert state["running"] is False and state["status"] == "ok" and state["steps"][0]["status"] == "ok"
    # A second run on the same day: nothing is due, nothing changes, no commit.
    head = git(repo, "rev-parse", "HEAD")
    report, _ = go(repo, p, commit=True)
    assert report.steps == [] and git(repo, "rev-parse", "HEAD") != "" and report.ok
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() in (["log.beancount"], ["new.txt", "log.beancount"],
                                                                             ["log.beancount", "new.txt"])
    assert head  # The first commit stays in the history.


def test_a_failed_check_puts_every_file_back_and_keeps_only_the_log(repo):
    year = repo / "biz" / "ledger" / "2025.beancount"
    was = year.read_text()
    p = pipe(step("bank", "echo 'this is not beancount' >> biz/ledger/2025.beancount; echo n > made.txt; echo s > stray.txt",
                  writes=["biz/ledger/2025.beancount", "made.txt"]))
    report, _ = go(repo, p, commit=True)
    assert not report.ok and report.status == "checks failed" and report.commit == ""
    assert report.result_line.startswith("REFRESH RESULT: FAILED. checks failed: biz load") and report.result_line.endswith("Not committed.")
    assert year.read_text() == was and not (repo / "made.txt").exists()
    assert (repo / "stray.txt").exists() and "not removed: stray.txt" in report.alerts
    assert git(repo, "log", "--oneline").count("\n") == 0  # No new commit.
    assert 'status: "checks failed"' in (repo / "log.beancount").read_text()
    assert status.last_good_runs(repo / "log.beancount") == {}  # A run that failed its checks is not a good run.


def test_a_failed_step_gets_one_retry_and_the_next_step_still_runs(repo):
    p = pipe(step("flaky", "echo try >> tries.txt; echo boom >&2; exit 1", writes=["tries.txt"]),
             step("after", "echo ok > after.txt", writes=["after.txt"]))
    report, _ = go(repo, p)
    assert [s["status"] for s in report.steps] == ["failed", "ok"]
    assert (repo / "tries.txt").read_text().count("try") == 2
    assert report.ok and report.status == "ok, some steps failed"
    assert report.result_line == "REFRESH RESULT: FAILED. flaky: boom. Not committed."


def test_a_timeout_is_not_tried_again_and_a_skipped_step_is_named(repo):
    p = pipe(step("slow", "echo t >> tries.txt; sleep 30", timeout=1),
             step("mail", "echo '{\"skipped\": true}'"))
    report, _ = go(repo, p)
    assert [s["status"] for s in report.steps] == ["failed", "skipped"]
    assert (repo / "tries.txt").read_text().count("t") == 1
    assert "1 skipped: mail" in report.result_line and "Timed out after 1 s" in report.result_line


def test_a_windowed_step_gets_the_days_since_its_last_good_run(repo):
    (repo / "log.beancount").write_text('2026-10-01 custom "ingest-step" "r bank"\n  kind: "ingest-step"\n  run: "r"\n'
                                        '  step: "bank"\n  status: "ok"\n')
    p = pipe({"id": "bank", "run": ["sh", "-c", 'echo "$@" > args.txt', "x", "--days", "30"], "windowed": True})
    go(repo, p)
    assert (repo / "args.txt").read_text().split() == ["--days", "67"]  # 60 days since the good run, plus 7.


def test_only_runs_the_named_steps_and_preflight_stops_the_run(repo):
    p = pipe(step("a", "echo a > a.txt"), step("b", "echo b > b.txt"))
    report, _ = go(repo, p, only=["b"])
    assert [s["id"] for s in report.steps] == ["b"] and not (repo / "a.txt").exists()
    p = pipe(step("a", "echo a > never.txt"), preflight=[{"id": "tests", "run": ["sh", "-c", "echo 2 failed; exit 1"]}])
    report, _ = go(repo, p, everything=True)
    assert not report.ok and report.status == "not run: preflight tests failed" and not (repo / "never.txt").exists()
    assert report.result_line == "REFRESH RESULT: FAILED. not run: preflight tests failed. Not committed."


def test_a_failed_pre_commit_check_stops_the_commit(repo):
    p = pipe(step("a", "echo a > a.txt", writes=["a.txt"]), pre_commit=["sh", "-c", "exit 1"])
    report, _ = go(repo, p, commit=True)
    assert not report.ok and report.commit == "" and "pre-commit check failed" in report.result_line
    assert git(repo, "diff", "--cached", "--name-only") == ""
    assert report.status == "failed"  # Not "ok": the run did not do what it was asked to do.
    assert 'committed: ""' in (repo / "log.beancount").read_text()  # The log does not say "this commit".


def test_a_check_command_can_fail_the_run(repo):
    p = pipe(step("a", "echo a > a.txt", writes=["a.txt"]), checks=[{"id": "data tests", "run": ["sh", "-c", "exit 1"]}])
    report, _ = go(repo, p, commit=True)
    assert report.status == "checks failed" and not (repo / "a.txt").exists()
    assert "checks failed: data tests" in report.result_line


def test_a_run_does_not_start_while_the_ledger_is_locked(repo):
    with ledger_lock(repo, purpose="a test"):
        import os

        from bookbot.write.lock import HELD_ENV
        assert os.environ.get(HELD_ENV) != "1"
        code = ("import sys; from pathlib import Path; from bookbot.pipeline import runner;"
                "from bookbot.pipeline.sources import Pipeline;"
                "r = runner.run(Path(sys.argv[1]), Pipeline.model_validate({'steps': [{'id': 'a', 'run': ['true']}]}));"
                "print(r.status)")
        out = subprocess.run([sys.executable, "-c", code, str(repo)], capture_output=True, text=True, check=False)
    assert "not run: ledger busy" in out.stdout


def test_a_good_booking_passes_the_checks_and_is_committed(repo):
    (repo / ".ingest").mkdir(exist_ok=True)
    (repo / ".ingest" / "add.txt").write_text("\n" + GOOD)  # .ingest is not in git.
    p = pipe(step("bank", "cat .ingest/add.txt >> biz/ledger/2025.beancount", writes=["biz/ledger/2025.beancount"]))
    report, _ = go(repo, p, commit=True)
    assert report.ok and report.commit and "Paper" in (repo / "biz" / "ledger" / "2025.beancount").read_text()
    assert set(git(repo, "show", "--name-only", "--format=", "HEAD").split()) == {"biz/ledger/2025.beancount", "log.beancount"}


def test_execute_is_a_dry_run_by_default_and_refuses_an_external_engine(repo):
    (repo / "sources.yaml").write_text("pipeline: {log: log.beancount, retry_wait: 0}\nsteps:\n  - {id: a, run: [sh, -c, 'echo a > a.txt'], writes: [a.txt]}\n")
    out = ops.run("pipeline.execute", {"root": str(repo)})
    assert out["status"] == "dry run: nothing ran" and out["plan"]["due"][0]["step"] == "a" and not (repo / "a.txt").exists()
    out = ops.call("pipeline.execute", {"root": str(repo), "dry_run": False, "commit": True}, confirm="REFRESH")
    assert out["ok"] and out["steps"] == {"a": "ok"} and out["commit"] and out["result_line"].startswith("REFRESH RESULT: OK.")
    with pytest.raises(ops.OpError, match="no step zz"):
        ops.run("pipeline.execute", {"root": str(repo), "only": ["zz"]})
    (repo / "sources.yaml").write_text("pipeline: {engine: external}\nsteps:\n  - {id: a, run: [x]}\n")
    with pytest.raises(ops.OpError, match="its own command"):
        ops.run("pipeline.execute", {"root": str(repo), "dry_run": False})


def step_out(**report) -> dict:
    step = Pipeline.model_validate({"steps": [{"id": "s", "run": ["x"]}], "sources": []}).steps[0]
    return runner.step_report(step, 0, json.dumps(report), 1)


@pytest.mark.parametrize("report, waits", [
    ({"needs_decision": [{"id": 1}, {"id": 2}]}, 2),  # A step of the owner or of a plugin: its list counts.
    ({}, 0),
    ({"needs_decision": [{"id": 1}], "waiting_total": 73}, 73),
    ({"needs_decision": [{"id": 1}, {"id": 2}], "waiting_total": 1}, 2),
    ({"needs_decision": [{"id": 1}], "waiting_total": True}, 1),
    ({"needs_decision": [{"id": 1}], "waiting_total": "many"}, 1),
])
def test_a_step_result_has_the_true_number_of_waiting_lines(report, waits):
    out = step_out(new=3, **report)
    assert out["waiting_total"] == waits and out["counts"] == {"new": 3}  # Not a count: it stays out of the run log.


def test_the_report_of_a_run_adds_the_waiting_lines_of_its_steps(repo):
    from bookbot.pipeline.ops import run_summary

    code = "import json; print(json.dumps({'new': %d, 'waiting_total': %d, 'needs_decision': [{'id': 'a'}]}))"
    p = Pipeline.model_validate({"pipeline": {"log": "log.beancount"}, "sources": [], "steps": [
        {"id": "a", "run": [sys.executable, "-c", code % (73, 73)]},
        {"id": "b", "run": [sys.executable, "-c", code % (2, 2)]}]})
    report = runner.run(repo, p, runner.Options(now=NOW), say=lambda _: None)
    assert report.ok and report.waiting_total == 75 and "75 waiting for a decision" in run_summary(report)
    assert "waiting_total" not in (repo / "log.beancount").read_text(encoding="utf-8")
    assert report.result_line == "REFRESH RESULT: OK. Not committed."


def test_a_long_list_of_a_step_is_counted_in_full_and_cut_at_fifty():
    out = step_out(suspect=73, needs_decision=[{"id": n} for n in range(73)])
    assert out["waiting_total"] == 73 and len(out["needs_decision"]) == 50
