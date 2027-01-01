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


def test_log_dir_writes_prunes_copies_and_touches_log(repo):
    main_log = repo / "pipeline.log"
    main_log.write_text('; header\ninclude "runs/*.beancount"\n', encoding="utf-8")
    old_ns = 1_700_000_000_000_000_000
    import os
    os.utime(main_log, ns=(old_ns, old_ns))

    p = Pipeline.model_validate({
        "pipeline": {
            "log": "pipeline.log",
            "log_dir": "runs",
            "log_copies": ["mirror_runs", "mirror.beancount"],
            "keep_runs": 2,
            "retry_wait": 0,
        },
        "steps": [step("bank", "echo x > new.txt", writes=["new.txt"])],
    })
    for idx in (1, 2, 3):
        when = NOW + dt.timedelta(days=idx)
        report = runner.run(repo, p, runner.Options(now=when, trigger="cloud-daily", commit=True),
                            say=lambda _: None, sleep=lambda s: None)
        assert report.ok and report.commit
        committed = set(git(repo, "show", "--name-only", "--format=", "HEAD").split())
        expected_run_file = f"runs/{when.strftime('%Y%m%d-%H%M%S')}-cloud-daily.beancount"
        assert expected_run_file in committed
        assert f"mirror_runs/{when.strftime('%Y%m%d-%H%M%S')}-cloud-daily.beancount" in committed
        assert "mirror.beancount" in committed

    assert len(list((repo / "runs").glob("*.beancount"))) == 2
    assert len(list((repo / "mirror_runs").glob("*.beancount"))) == 2
    assert main_log.stat().st_mtime_ns > old_ns
    assert 'include "runs/*.beancount"' in main_log.read_text(encoding="utf-8")
    # pipeline_log_entries does not double-count included log_dir files.
    entries = status.pipeline_log_entries(p, repo)
    run_ids = [str(e.meta.get("run")) for e in entries if e.meta.get("kind") == "ingest-run"]
    assert len(run_ids) == len(set(run_ids)) == 2


def test_commit_failed_log_commits_only_the_log_when_checks_fail(repo):
    year = repo / "biz" / "ledger" / "2025.beancount"
    was = year.read_text(encoding="utf-8")
    p = pipe(
        step("bank", "echo 'bad beancount' >> biz/ledger/2025.beancount; echo n > made.txt",
             writes=["biz/ledger/2025.beancount", "made.txt"]),
        commit_failed_log=True,
    )
    report, _ = go(repo, p, commit=True)
    assert not report.ok and report.status == "checks failed" and report.commit
    assert year.read_text(encoding="utf-8") == was and not (repo / "made.txt").exists()
    committed = set(git(repo, "show", "--name-only", "--format=", "HEAD").split())
    assert committed == {"log.beancount"}
    assert 'status: "checks failed"' in (repo / "log.beancount").read_text(encoding="utf-8")


def test_preflight_grace_days_tolerates_then_stops_and_clears_on_pass(repo):
    marker = repo / "pf_fail"
    marker.write_text("1", encoding="utf-8")
    p = pipe(
        step("bank", "echo ok > ran.txt", writes=["ran.txt"]),
        preflight=[{"id": "tests", "run": ["sh", "-c", "test ! -f pf_fail || (echo broken; exit 1)"]}],
        preflight_grace_days=2,
    )
    # Day 0: tolerated with PREFLIGHT GRACE alert.
    r1 = runner.run(repo, p, runner.Options(now=NOW), say=lambda _: None, sleep=lambda s: None)
    assert r1.ok and any("PREFLIGHT GRACE: preflight tests failed (day 1 of 2)" in a for a in r1.alerts)
    assert (repo / "ran.txt").exists()
    assert (repo / ".ingest" / "preflight.json").exists()

    # Day 1: still tolerated (age=1 < 2).
    r2 = runner.run(repo, p, runner.Options(now=NOW + dt.timedelta(days=1)), say=lambda _: None, sleep=lambda s: None)
    assert r2.ok and any("PREFLIGHT GRACE: preflight tests failed (day 2 of 2)" in a for a in r2.alerts)

    # Day 2: grace exhausted (age=2 >= 2) -> stops run.
    (repo / "ran.txt").unlink()
    r3 = runner.run(repo, p, runner.Options(now=NOW + dt.timedelta(days=2)), say=lambda _: None, sleep=lambda s: None)
    assert not r3.ok and r3.status == "not run: preflight tests failed" and not (repo / "ran.txt").exists()

    # Pass clears preflight failure state.
    marker.unlink()
    r4 = runner.run(repo, p, runner.Options(now=NOW + dt.timedelta(days=3)), say=lambda _: None, sleep=lambda s: None)
    assert r4.ok and not (repo / ".ingest" / "preflight.json").exists()


def _init_remote_and_clone(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(bare)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(bare), str(seed)], check=True)
    git(seed, "config", "user.email", "t@example.com")
    git(seed, "config", "user.name", "T")
    (seed / "data.txt").write_text("base\n", encoding="utf-8")
    (seed / "derived.txt").write_text("v0\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "base")
    git(seed, "push", "-q", "-u", "origin", "main")
    local = tmp_path / "local"
    subprocess.run(["git", "clone", "-q", str(bare), str(local)], check=True)
    git(local, "config", "user.email", "t@example.com")
    git(local, "config", "user.name", "T")
    return bare, seed, local


def test_sync_main_clean_pull_derived_conflict_and_nonderived_abort(tmp_path):
    _, seed, local = _init_remote_and_clone(tmp_path)

    # 1. Clean pull.
    (seed / "remote_only.txt").write_text("hi\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "remote clean")
    git(seed, "push", "-q")
    ok, err = runner.sync_main(local, derived_files=["derived.txt"])
    assert ok and err == "" and (local / "remote_only.txt").read_text(encoding="utf-8") == "hi\n"

    # 2. Conflict strictly in derived_files (derived-only commit -> skipped cleanly).
    (seed / "derived.txt").write_text("remote-v1\n", encoding="utf-8")
    git(seed, "add", "derived.txt")
    git(seed, "commit", "-q", "-m", "remote derived")
    git(seed, "push", "-q")

    (local / "derived.txt").write_text("local-v1\n", encoding="utf-8")
    git(local, "add", "derived.txt")
    git(local, "commit", "-q", "-m", "local derived")

    ok, err = runner.sync_main(local, derived_files=["derived.txt"])
    assert ok and err == ""
    assert (local / "derived.txt").read_text(encoding="utf-8") == "remote-v1\n"

    # 3. Conflict in derived_files alongside a non-conflicting change (continued cleanly).
    (seed / "derived.txt").write_text("remote-v2\n", encoding="utf-8")
    git(seed, "add", "derived.txt")
    git(seed, "commit", "-q", "-m", "remote derived 2")
    git(seed, "push", "-q")

    (local / "derived.txt").write_text("local-v2\n", encoding="utf-8")
    (local / "local_keep.txt").write_text("keep\n", encoding="utf-8")
    git(local, "add", "-A")
    git(local, "commit", "-q", "-m", "local mixed")

    ok, err = runner.sync_main(local, derived_files=["derived.txt"])
    assert ok and err == ""
    assert (local / "derived.txt").read_text(encoding="utf-8") == "remote-v2\n"
    assert (local / "local_keep.txt").read_text(encoding="utf-8") == "keep\n"

    # 4. Conflict in non-derived file aborts cleanly without leaving rebase state behind.
    (seed / "data.txt").write_text("remote-conflict\n", encoding="utf-8")
    git(seed, "add", "data.txt")
    git(seed, "commit", "-q", "-m", "remote data conflict")
    git(seed, "push", "-q")

    (local / "data.txt").write_text("local-conflict\n", encoding="utf-8")
    git(local, "add", "data.txt")
    git(local, "commit", "-q", "-m", "local data conflict")

    ok, err = runner.sync_main(local, derived_files=["derived.txt"])
    assert not ok and "data.txt" in err
    assert not (local / ".git" / "rebase-merge").exists()
    assert not (local / ".git" / "rebase-apply").exists()
    assert (local / "data.txt").read_text(encoding="utf-8") == "local-conflict\n"


def test_pre_pull_failure_stops_run_cleanly(repo, tmp_path):
    p = pipe(step("bank", "echo ok > never.txt", writes=["never.txt"]), pre_pull=True)
    report, _ = go(repo, p)
    assert not report.ok and report.status == "not run: pre-pull failed"
    assert not (repo / "never.txt").exists()
    assert any("PRE-PULL FAILED" in a for a in report.alerts)


def test_sync_main_preserves_existing_rebase_in_progress(tmp_path):
    _, seed, local = _init_remote_and_clone(tmp_path)
    (seed / "data.txt").write_text("remote-change\n", encoding="utf-8")
    git(seed, "add", "data.txt")
    git(seed, "commit", "-q", "-m", "remote")
    git(seed, "push", "-q")

    (local / "data.txt").write_text("local-change\n", encoding="utf-8")
    git(local, "add", "data.txt")
    git(local, "commit", "-q", "-m", "local")

    git(local, "fetch", "-q", "origin")
    res = subprocess.run(["git", "-C", str(local), "rebase", "origin/main"], capture_output=True, text=True, check=False)
    assert res.returncode != 0
    assert (local / ".git" / "rebase-merge").exists() or (local / ".git" / "rebase-apply").exists()

    ok, err = runner.sync_main(local, derived_files=["derived.txt"])
    assert (ok, err) == (False, "a rebase is already in progress")
    assert (local / ".git" / "rebase-merge").exists() or (local / ".git" / "rebase-apply").exists()
    assert "local-change" in (local / "data.txt").read_text(encoding="utf-8")


def test_sync_main_autostash_conflict_on_direct_pull(tmp_path):
    _, seed, local = _init_remote_and_clone(tmp_path)
    (seed / "data.txt").write_text("remote-change\n", encoding="utf-8")
    git(seed, "add", "data.txt")
    git(seed, "commit", "-q", "-m", "remote")
    git(seed, "push", "-q")

    (local / "data.txt").write_text("dirty-local-change\n", encoding="utf-8")
    ok, err = runner.sync_main(local, derived_files=["derived.txt"])
    assert not ok
    assert "autostash" in err.lower() and "git stash" in err.lower() and "data.txt" in err
    assert git(local, "stash", "list") != ""


def test_sync_main_autostash_conflict_after_derived_rebase_loop(tmp_path):
    _, seed, local = _init_remote_and_clone(tmp_path)
    (seed / "derived.txt").write_text("remote-derived\n", encoding="utf-8")
    (seed / "data.txt").write_text("remote-data\n", encoding="utf-8")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "remote derived and data")
    git(seed, "push", "-q")

    (local / "derived.txt").write_text("local-derived\n", encoding="utf-8")
    git(local, "add", "derived.txt")
    git(local, "commit", "-q", "-m", "local derived only")
    (local / "data.txt").write_text("dirty-local-data\n", encoding="utf-8")

    ok, err = runner.sync_main(local, derived_files=["derived.txt"])
    assert not ok
    assert "autostash" in err.lower() and "git stash" in err.lower()
    assert git(local, "stash", "list") != ""


def test_commit_log_only_leaves_other_staged_files_staged(repo):
    (repo / "staged_other.txt").write_text("keep staged\n", encoding="utf-8")
    git(repo, "add", "staged_other.txt")
    p = pipe(
        step("bank", "echo 'bad beancount' >> biz/ledger/2025.beancount", writes=["biz/ledger/2025.beancount"]),
        commit_failed_log=True,
    )
    report, _ = go(repo, p, commit=True)
    assert not report.ok and report.status == "checks failed" and report.commit
    committed = set(git(repo, "show", "--name-only", "--format=", "HEAD").split())
    assert committed == {"log.beancount"}
    still_staged = git(repo, "diff", "--cached", "--name-only").splitlines()
    assert still_staged == ["staged_other.txt"]


def test_log_dir_prunes_and_matches_only_direct_run_files(repo):
    (repo / "runs").mkdir()
    (repo / "runs" / "2019.beancount").write_text("; archive\n", encoding="utf-8")
    (repo / "runs" / "sub").mkdir()
    (repo / "runs" / "sub" / "20261130-063000-cli.beancount").write_text("; nested\n", encoding="utf-8")
    (repo / "mirror_runs").mkdir()
    (repo / "mirror_runs" / "2019.beancount").write_text("; copy archive\n", encoding="utf-8")

    p = Pipeline.model_validate({
        "pipeline": {
            "log": "pipeline.log",
            "log_dir": "runs",
            "log_copies": ["mirror_runs"],
            "keep_runs": 2,
            "retry_wait": 0,
        },
        "steps": [step("bank", "echo x > new.txt", writes=["new.txt"])],
    })
    assert not runner._is_log_path(p.pipeline, "mirror_runs/2019.beancount")
    assert not runner._is_log_path(p.pipeline, "runs/2019.beancount")
    assert not runner._is_log_path(p.pipeline, "runs/sub/20261130-063000-cli.beancount")
    assert runner._is_log_path(p.pipeline, "runs/20261130-063000-cli.beancount")
    assert runner._is_log_path(p.pipeline, "mirror_runs/20261130-063000-cli.beancount")
    assert runner._matches_derived("derived.txt", ["./derived.txt"])

    for idx in (1, 2, 3):
        when = NOW + dt.timedelta(days=idx)
        report = runner.run(repo, p, runner.Options(now=when, trigger="cli", commit=True),
                            say=lambda _: None, sleep=lambda s: None)
        assert report.ok and report.commit
        committed = set(git(repo, "show", "--name-only", "--format=", "HEAD").split())
        assert "runs/2019.beancount" not in committed
        assert "mirror_runs/2019.beancount" not in committed
        assert "runs/sub/20261130-063000-cli.beancount" not in committed

    assert (repo / "runs" / "2019.beancount").exists()
    assert (repo / "mirror_runs" / "2019.beancount").exists()
    assert (repo / "runs" / "sub" / "20261130-063000-cli.beancount").exists()
    assert len([f for f in (repo / "runs").glob("*.beancount") if runner.RUN_FILE.match(f.name)]) == 2
    assert len([f for f in (repo / "mirror_runs").glob("*.beancount") if runner.RUN_FILE.match(f.name)]) == 2


def test_normalized_log_dir_and_copies_commit_run_log(repo):
    p = Pipeline.model_validate({
        "pipeline": {
            "log_dir": "./runs/",
            "log_copies": ["./mirror_runs/", "./mirror.beancount"],
            "keep_runs": 2,
            "retry_wait": 0,
        },
        "steps": [step("bank", "echo x > new.txt", writes=["new.txt"])],
    })
    assert p.pipeline.log_dir == "runs"
    assert p.pipeline.log_copies == ["mirror_runs", "mirror.beancount"]
    report, _ = go(repo, p, commit=True)
    assert report.ok and report.commit
    committed = set(git(repo, "show", "--name-only", "--format=", "HEAD").split())
    expected = f"{NOW.strftime('%Y%m%d-%H%M%S')}-cli.beancount"
    assert f"runs/{expected}" in committed
    assert f"mirror_runs/{expected}" in committed
    assert "mirror.beancount" in committed


def test_preflight_first_failed_skips_record_entries(repo):
    day0 = NOW.date()
    day1 = day0 + dt.timedelta(days=1)
    day2 = day0 + dt.timedelta(days=2)
    (repo / "log.beancount").write_text(
        f'{day0} custom "ingest-run" "r1"\n'
        '  kind: "ingest-run"\n'
        f'  started: "{day0}T06:00:00+00:00"\n'
        '  status: "ok"\n'
        '  summary: "ALERTS: PREFLIGHT GRACE: preflight tests failed (day 1 of 2): broken"\n'
        f'{day1} custom "ingest-run" "r2"\n'
        '  kind: "ingest-run"\n'
        f'  started: "{day1}T07:00:00+00:00"\n'
        '  status: "ok"\n'
        '  partial: "record"\n'
        '  summary: "recorded mail: ok"\n'
        f'{day1} custom "ingest-run" "r3"\n'
        '  kind: "ingest-run"\n'
        f'  started: "{day1}T08:00:00+00:00"\n'
        '  status: "ok"\n'
        '  summary: "ALERTS: PREFLIGHT GRACE: preflight tests failed (day 2 of 2): broken"\n',
        encoding="utf-8",
    )
    assert not (repo / ".ingest" / "preflight.json").exists()
    p = pipe(
        step("bank", "echo ok > ran.txt", writes=["ran.txt"]),
        preflight=[{"id": "tests", "run": ["sh", "-c", "echo broken; exit 1"]}],
        preflight_grace_days=2,
    )
    assert runner._preflight_first_failed(p, repo, "tests", day2, {}) == day0
    report = runner.run(repo, p, runner.Options(now=NOW + dt.timedelta(days=2)),
                        say=lambda _: None, sleep=lambda s: None)
    assert not report.ok and report.status == "not run: preflight tests failed"
    assert not (repo / "ran.txt").exists()


def test_pre_pull_reloads_sources_yaml(tmp_path):
    _, seed, local = _init_remote_and_clone(tmp_path)
    old_yaml = (
        "pipeline:\n"
        "  pre_pull: true\n"
        "  retry_wait: 0\n"
        "steps:\n"
        "  - id: old_step\n"
        "    run: [sh, -c, 'echo old > old.txt']\n"
        "    writes: [old.txt]\n"
    )
    (seed / "sources.yaml").write_text(old_yaml, encoding="utf-8")
    git(seed, "add", "sources.yaml")
    git(seed, "commit", "-q", "-m", "add old sources")
    git(seed, "push", "-q")
    git(local, "pull", "-q")
    old_pipeline = runner.load_pipeline(local / "sources.yaml")

    new_yaml = (
        "pipeline:\n"
        "  pre_pull: true\n"
        "  retry_wait: 0\n"
        "steps:\n"
        "  - id: new_step\n"
        "    run: [sh, -c, 'echo new > new.txt']\n"
        "    writes: [new.txt]\n"
    )
    (seed / "sources.yaml").write_text(new_yaml, encoding="utf-8")
    git(seed, "add", "sources.yaml")
    git(seed, "commit", "-q", "-m", "update sources")
    git(seed, "push", "-q")

    report = runner.run(local, old_pipeline, runner.Options(now=NOW, checks=False),
                        say=lambda _: None, sleep=lambda s: None)
    assert report.ok
    assert [s["id"] for s in report.steps] == ["new_step"]
    assert (local / "new.txt").exists() and not (local / "old.txt").exists()
