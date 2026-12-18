"""A commit that fails leaves nothing behind: git status, the index and the bytes of every file are as before, only the
run log has a new entry, and the reason is one plain sentence. Each test uses a real git repo, not a mock."""

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.edit import core
from bookbot.pipeline import gitfiles, proc, runner, status
from bookbot.pipeline.sources import Command, Pipeline, load_pipeline
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
YEAR = "biz/ledger/2025.beancount"
LOG = "log.beancount"
NOW = dt.datetime(2026, 11, 30, 6, 30, tzinfo=dt.UTC)
LINE = '\n2025-12-01 * "Shop" "Paper"\n  Expenses:Office  5.00 USD\n  Assets:Bank:Checking  -5.00 USD\n'
NEW = '"Shop" "Paper"'  # In the new line only: the fixture has a "Paper Place".


def git(root, *args, check=True) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=check).stdout


def state(root: Path) -> tuple:
    """git status, the index and the bytes of every file, but for the run log and the state folder."""
    lines = [x for x in git(root, "status", "--porcelain=v1", "--untracked-files=all").splitlines() if LOG not in x]
    index = [x for x in git(root, "ls-files", "-s").splitlines() if not x.endswith(LOG)]
    files = {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mode) for p in sorted(root.rglob("*"))
             if p.is_file() and not {".git", ".ingest"} & set(p.relative_to(root).parts) and p.name != LOG}
    return lines, index, files


def script(path: Path, text: str) -> Path:
    """A hook or a gpg.program. Git for Windows runs it too: it brings an sh, and reads the first line itself."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + text + "\n", encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def repo(tmp_path, monkeypatch):
    load_operations(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)  # No name, email, hook or signing of this machine.
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    for key in ("GIT_CONFIG_COUNT", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
                "EMAIL"):
        monkeypatch.delenv(key, raising=False)
    root = copy_repo(FIXTURE, tmp_path / "repo")
    (root / ".gitignore").write_text(".ingest/\n*.picklecache\n", encoding="utf-8", newline="\n")
    (root / "notes.txt").write_text("one\n", encoding="utf-8", newline="\n")
    (root / "old.txt").write_text("old\n", encoding="utf-8", newline="\n")
    add = script(tmp_path / "add.py", "").with_suffix(".py")
    add.write_text("import pathlib, sys\n"
                   f"p = pathlib.Path({YEAR!r}); p.write_bytes(p.read_bytes() + {LINE!r}.encode())\n"
                   "pathlib.Path('made.txt').write_text('made')\n"
                   "n = pathlib.Path('notes.txt'); n.write_text(n.read_text() + 'run')\n"
                   "print('{\"new\": 1}')\n", encoding="utf-8", newline="\n")
    (root / "sources.yaml").write_text(json.dumps({
        "pipeline": {"log": LOG, "retry_wait": 0},
        "steps": [{"id": "bank", "run": [sys.executable, str(add)],
                   "writes": [YEAR, "made.txt", "notes.txt", "old.txt"]}]
    }), encoding="utf-8", newline="\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "t")
    git(root, "config", "user.email", "t@example.com")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")
    return root


def no_identity(root, monkeypatch):
    git(root, "config", "--unset", "user.name")
    git(root, "config", "--unset", "user.email")
    git(root, "config", "user.useConfigOnly", "true")  # Else git may make an email from the name of the host.


def bad_signing(root, monkeypatch):
    git(root, "config", "commit.gpgsign", "true")
    git(root, "config", "gpg.program", script(root.parent / "gpg", (
        'echo "[GNUPG:] KEY_CONSIDERED 0123 0" >&2\necho "gpg: signing failed: Operation cancelled" >&2\n'
        'echo "[GNUPG:] FAILURE sign 83886179" >&2\nexit 2')).as_posix())


def hook(root, monkeypatch):
    script(root / ".git/hooks/pre-commit", "echo 'checking files' >&2\necho 'the file made.txt is not allowed' >&2\n"
                                           "exit 1")


def index_lock(root, monkeypatch):
    """Another git program takes the index for the whole commit, as an editor or a file browser can do."""
    (root / ".git/index.lock").write_text("", encoding="utf-8")


CASES = {"no identity": (no_identity, "git does not know who you are"),
         "signing": (bad_signing, "the signing was cancelled or could not run; nothing is wrong with the books"),
         "hook": (hook, "a check of this folder refused the save: the file made.txt is not allowed"),
         "index.lock": (index_lock, "another git program is busy")}


def execute(root, **data) -> dict:
    return ops.run("pipeline.execute", {"root": str(root), "dry_run": False, "commit": True, **data})


@pytest.mark.parametrize("dirty", [False, True])
@pytest.mark.parametrize("case", CASES)
def test_a_failed_commit_of_a_run_puts_everything_back(repo, monkeypatch, case, dirty):
    break_it, why = CASES[case]
    if dirty:  # Changes of a person, one of them staged and then changed again; a removed file; a new file.
        (repo / "notes.txt").write_text("staged\n", encoding="utf-8", newline="\n")
        git(repo, "add", "notes.txt")
        (repo / "notes.txt").write_bytes(b"mine, not committed\r\n")
        (repo / "old.txt").unlink()
        (repo / "mine.txt").write_text("new\n", encoding="utf-8", newline="\n")
    break_it(repo, monkeypatch)
    before, head = state(repo), git(repo, "rev-parse", "HEAD")
    out = execute(repo)
    assert out["ok"] is False and out["status"] == "failed" and out["commit"] == ""
    assert out["summary"].startswith(f"Nothing was saved: {why}"), out["summary"]
    assert "[GNUPG:]" not in json.dumps(out) and out["result_line"] == \
        "REFRESH RESULT: FAILED. git commit failed. Not committed."
    (repo / ".git/index.lock").unlink(missing_ok=True)
    assert state(repo) == before and git(repo, "rev-parse", "HEAD") == head
    log = (repo / LOG).read_text(encoding="utf-8")
    assert "this commit" not in log and 'committed: ""' in log and 'status: "failed"' in log
    # The next run imports the same lines: the step is due again on the same day, and its run was not a good one.
    assert status.last_good_runs(repo / LOG) == {}
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@example.com")
    (repo / ".git/hooks/pre-commit").unlink(missing_ok=True)
    out = execute(repo)
    assert out["ok"] and out["commit"] and out["steps"] == {"bank": "ok"}
    assert NEW in git(repo, "show", f"HEAD:{YEAR}") and git(repo, "show", "HEAD:made.txt") == "made"


@pytest.mark.parametrize("dirty", [False, True])
def test_a_failed_pre_commit_command_takes_the_same_path(repo, dirty):
    if dirty:
        (repo / "notes.txt").write_bytes(b"mine")
    text = json.loads((repo / "sources.yaml").read_text(encoding="utf-8"))
    text["pipeline"]["pre_commit"] = [sys.executable, "-c", "print('a token in made.txt'); raise SystemExit(1)"]
    (repo / "sources.yaml").write_text(json.dumps(text), encoding="utf-8", newline="\n")
    git(repo, "commit", "-q", "-m", "scan", "--", "sources.yaml")
    before = state(repo)
    out = execute(repo)
    assert out["status"] == "failed" and not out["ok"]
    assert out["summary"].startswith("Nothing was saved: the check before the save did not pass: a token in made.txt")
    assert out["result_line"] == "REFRESH RESULT: FAILED. pre-commit check failed. Not committed."
    assert state(repo) == before and 'status: "failed"' in (repo / LOG).read_text(encoding="utf-8")


def test_a_failed_check_keeps_the_bytes_of_a_file_that_was_dirty_before(repo):
    (repo / YEAR).write_bytes((repo / YEAR).read_bytes() + b"\n; mine\n")
    (repo / "notes.txt").write_bytes(b"mine\r\n")
    before = state(repo)
    p = load_pipeline(repo / "sources.yaml")
    p.pipeline.checks = [Command(id="x", run=[sys.executable, "-c", "raise SystemExit(1)"])]
    report = runner.run(repo, p, runner.Options(now=NOW, commit=True), say=lambda s: None)
    assert report.status == "checks failed" and state(repo) == before


def test_only_the_log_is_in_the_way_and_a_log_with_older_changes_keeps_them(repo):
    (repo / LOG).write_text('; mine\n2026-01-01 custom "ingest-run" "old"\n  kind: "ingest-run"\n  run: "old"\n',
                            encoding="utf-8", newline="\n")
    index_lock(repo, None)
    execute(repo)
    text = (repo / LOG).read_text(encoding="utf-8")
    assert text.startswith("; mine\n") and 'custom "ingest-run" "old"' in text and text.count('"ingest-run" "') == 2


def timed_out(root: Path, moves: bool):
    """A shell for the runner whose `git commit` ends at its timeout: before or after git made the commit."""
    def sh(cmd, cwd, timeout=120, **kw):
        if cmd[:2] == ["git", "commit"]:
            if moves:
                proc.sh(cmd, cwd, timeout, **kw)
            return proc.TIMED_OUT, f"Timed out after {timeout} s"
        return proc.sh(cmd, cwd, timeout, **kw)
    return sh


@pytest.mark.parametrize("moves", [False, True])
def test_a_commit_that_timed_out_counts_as_made_when_head_moved(repo, moves):
    (repo / "notes.txt").write_bytes(b"mine")
    before = state(repo)
    report = runner.run(repo, load_pipeline(repo / "sources.yaml"), runner.Options(now=NOW, commit=True),
                        sh=timed_out(repo, moves), say=lambda s: None)
    if moves:
        assert report.ok and report.commit == git(repo, "rev-parse", "--short", "HEAD").strip()
        assert NEW in (repo / YEAR).read_text(encoding="utf-8") and (repo / "made.txt").exists()
        assert "this commit" in (repo / LOG).read_text(encoding="utf-8")
    else:
        assert not report.ok and report.not_saved.startswith("git did not end in time") and state(repo) == before


@pytest.mark.parametrize("what", ["hook", "signing"])
def test_a_real_commit_that_is_stopped_at_its_timeout_leaves_nothing(repo, monkeypatch, what):
    """With real git: no lock file stays, and no commit comes later, when the hook ends (it would pass)."""
    if what == "hook":
        script(repo / ".git/hooks/pre-commit", "sleep 5")
    else:
        git(repo, "config", "commit.gpgsign", "true")
        git(repo, "config", "gpg.program", script(repo.parent / "gpg", "sleep 5").as_posix())
    monkeypatch.setattr(runner, "COMMIT_TIMEOUT", 1)
    before, head = state(repo), git(repo, "rev-parse", "HEAD")
    out = execute(repo)
    assert out["summary"].startswith("Nothing was saved: git did not end in time") and not out["commit"]
    assert not list((repo / ".git").glob("*.lock")) and state(repo) == before
    time.sleep(6)  # The script of the hook has ended, if it was still there.
    assert git(repo, "rev-parse", "HEAD") == head and state(repo) == before
    assert not list((repo / ".git").glob("*.lock"))


def test_a_commit_asked_for_outside_a_git_repo_runs_nothing(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURE, tmp_path / "plain")
    p = Pipeline.model_validate({"steps": [{"id": "a", "run": [sys.executable, "-c", "open('RAN', 'w')"],
                                            "writes": ["RAN"]}]})
    report = runner.run(root, p, runner.Options(now=NOW, commit=True), say=lambda s: None)
    assert not report.ok and "not a git repo" in report.not_saved and not (root / "RAN").exists()


# What a run must not lose, loosen or hide


def set_step(root: Path, code: str, **settings) -> None:
    """Give the one step of the repo more Python to run at its end, as if another program worked at the same time."""
    data = json.loads((root / "sources.yaml").read_text(encoding="utf-8"))
    script_file = Path(data["steps"][0]["run"][1])
    script_file.write_text(script_file.read_text(encoding="utf-8") + code + "\n", encoding="utf-8", newline="\n")
    data["pipeline"] |= settings
    (root / "sources.yaml").write_text(json.dumps(data), encoding="utf-8", newline="\n")
    git(root, "add", "sources.yaml")
    git(root, "commit", "-q", "--allow-empty", "-m", "settings", "--", "sources.yaml")


FAILS = [sys.executable, "-c", "raise SystemExit(1)"]


@pytest.mark.parametrize("how", ["the commit", "the checks"])
def test_a_newer_save_of_a_person_during_a_failed_run_is_kept_and_named(repo, monkeypatch, how):
    """draft.txt was new and old.txt was dirty before the run, tracked.txt was clean. No step may write them. Each is
    saved again during the run: the old bytes come back, and the newer ones are in the state folder."""
    for name in ("tracked.txt", "diary.txt"):
        (repo / name).write_bytes(b"committed\n")
    git(repo, "add", "tracked.txt", "diary.txt")
    git(repo, "commit", "-q", "-m", "more files", "--", "tracked.txt", "diary.txt")
    (repo / "sub").mkdir()
    (repo / "sub/draft.txt").write_bytes(b"first\r\n")
    (repo / "diary.txt").write_bytes(b"mine\n")
    (repo / "same.txt").write_bytes(b"same\n")
    set_step(repo, "for name in ('sub/draft.txt', 'diary.txt', 'tracked.txt'):\n"
                   "    pathlib.Path(name).write_bytes(b'newer\\r\\n' + name.encode())\n"
                   "pathlib.Path('same.txt').write_bytes(b'same\\n')", checks=[{"id": "x", "run": FAILS}]
             if how == "the checks" else [])
    if how == "the commit":
        no_identity(repo, monkeypatch)
    before = state(repo)
    out = execute(repo)
    assert not out["ok"] and state(repo) == before
    kept = [a for a in out["alerts"] if "Its newer version is kept in " in a]
    assert len(kept) == 3, out["alerts"]
    for name in ("sub/draft.txt", "diary.txt", "tracked.txt"):
        (alert,) = [a for a in kept if a.startswith(f"{name} changed during the run and was put back.")]
        copy = repo / alert.split(" is kept in ")[1]
        assert copy.read_bytes() == b"newer\r\n" + name.encode() and copy.relative_to(repo).parts[0] == ".ingest"
        assert sys.platform == "win32" or copy.stat().st_mode & 0o77 == 0
    assert ".ingest" not in git(repo, "status", "--porcelain=v1", "--untracked-files=all")


def test_a_state_folder_outside_the_repo_is_named_with_its_whole_path(repo, monkeypatch, tmp_path):
    """The alert raised an error: the log kept "this commit", the next run had nothing to do, and the line was lost."""
    (repo / "draft.txt").write_bytes(b"first")
    set_step(repo, "pathlib.Path('draft.txt').write_bytes(b'newer')", state_dir=str(tmp_path / "state"))
    no_identity(repo, monkeypatch)
    out = execute(repo)
    (alert,) = [a for a in out["alerts"] if a.startswith("draft.txt changed during the run")]
    copy = Path(alert.split(" is kept in ")[1])
    assert copy.is_absolute() and copy.read_bytes() == b"newer" and out["summary"].startswith("Nothing was saved: ")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@example.com")
    assert execute(repo)["steps"] == {"bank": "ok"} and NEW in git(repo, "show", f"HEAD:{YEAR}")


def test_an_error_while_the_files_go_back_never_leaves_a_commit_in_the_log(repo, monkeypatch):
    no_identity(repo, monkeypatch)
    real = gitfiles.undo

    def broken(*args, **kw):
        real(*args, **kw)
        raise RuntimeError("an error that nobody planned")
    monkeypatch.setattr(gitfiles, "undo", broken)
    with pytest.raises(RuntimeError):
        execute(repo)
    assert "this commit" not in ((repo / LOG).read_text(encoding="utf-8") if (repo / LOG).exists() else "")
    monkeypatch.setattr(gitfiles, "undo", real)
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@example.com")
    assert execute(repo)["steps"] == {"bank": "ok"}  # Due again on the same day.


def test_a_file_stays_when_its_newer_bytes_cannot_be_kept(repo, monkeypatch):
    (repo / "draft.txt").write_bytes(b"first")
    set_step(repo, "pathlib.Path('draft.txt').write_bytes(b'newer')")
    no_identity(repo, monkeypatch)

    def full(self, name):
        raise OSError("no space left")
    monkeypatch.setattr(gitfiles.Saved, "keep_newer", full)
    out = execute(repo)
    assert (repo / "draft.txt").read_bytes() == b"newer" and "not put back: draft.txt" in out["alerts"]
    assert "look at draft.txt" in out["summary"] and "Every file is back" not in out["summary"]


@pytest.fixture(params=[0o002, 0o022, 0o077], ids=["umask 0002", "umask 0022", "umask 0077"])
def umask(request):
    before = os.umask(request.param)
    yield request.param
    os.umask(before)


@pytest.mark.parametrize("case", ["no identity", "index.lock", "the checks"])
def test_a_failed_run_gives_each_file_its_mode_back(repo, monkeypatch, umask, case):
    """git checkout makes a file again with the umask: a private ledger became open to the group."""
    if case == "the checks":
        set_step(repo, "", checks=[{"id": "x", "run": FAILS}])
    else:
        CASES[case][0](repo, monkeypatch)
    wanted = {YEAR: 0o600, "notes.txt": 0o640, "old.txt": 0o664}
    for name, mode in wanted.items():
        (repo / name).chmod(mode)
    before = state(repo)
    assert not execute(repo)["ok"]
    (repo / ".git/index.lock").unlink(missing_ok=True)
    assert state(repo) == before  # The index, the bytes and the modes.
    if sys.platform != "win32":  # Windows has no such modes: a chmod sets the read-only flag at most.
        assert {name: (repo / name).stat().st_mode & 0o777 for name in wanted} == wanted


@pytest.mark.parametrize("by", ["hook", "pre_commit"])
def test_a_file_that_a_check_staged_or_made_is_named_and_the_summary_does_not_say_that_all_is_back(repo, by):
    (repo / "other.txt").write_text("one\n", encoding="utf-8", newline="\n")
    git(repo, "add", "other.txt")
    git(repo, "commit", "-q", "-m", "another file", "--", "other.txt")
    if by == "hook":
        script(repo / ".git/hooks/pre-commit", "echo two > other.txt; git add other.txt; echo x > report.log; exit 1")
    else:  # With no sh: Windows has none on its PATH.
        set_step(repo, "", pre_commit=[sys.executable, "-c", (
            "import pathlib, subprocess, sys; pathlib.Path('other.txt').write_bytes(b'two'); "
            "subprocess.run(['git', 'add', 'other.txt'], check=True); pathlib.Path('report.log').write_bytes(b'x'); "
            "sys.exit(1)")])
    out = execute(repo)
    assert out["summary"].startswith("Nothing was saved: ") and "Every file is back" not in out["summary"]
    assert "look at other.txt, report.log. The other files are back" in out["summary"]
    for name in ("other.txt", "report.log"):
        (alert,) = [a for a in out["alerts"] if name in a and not a.startswith("not committed")]  # One, not two.
        assert alert.startswith(("not as it was before the run", "not removed")) and "was put back" not in alert
    assert NEW not in (repo / YEAR).read_text(encoding="utf-8") and not (repo / "made.txt").exists()


def test_the_hooks_of_git_do_not_inherit_a_setting_for_patterns(repo, tmp_path, monkeypatch):
    """With GIT_LITERAL_PATHSPECS in its environment, a hook that asks for "*.beancount" finds no file and passes."""
    seen = tmp_path / "seen.txt"
    to = f'>> "{seen.as_posix()}"'
    script(repo / ".git/hooks/post-checkout", f'echo "checkout ${{GIT_LITERAL_PATHSPECS-none}}" {to}')
    script(repo / ".git/hooks/pre-commit", "echo commit ${GIT_LITERAL_PATHSPECS-none} "
                                           f"$(git diff --cached --name-only -- '*.beancount') {to}\nexit 1")
    execute(repo)
    lines = [" ".join(x.split()) for x in seen.read_text(encoding="utf-8").splitlines()]
    assert f"commit none {YEAR} {LOG}" in lines and "checkout none" in lines, lines
    assert all(x.split()[1] == "none" for x in lines), lines


# The other writes


@pytest.mark.parametrize("case", CASES)
def test_a_failed_commit_of_an_edit_says_why_and_puts_everything_back(repo, monkeypatch, case):
    break_it, why = CASES[case]
    break_it(repo, monkeypatch)
    before = state(repo)
    out = ops.run("accounts.add", {"root": str(repo), "book": "biz", "account": "Expenses:Hobbies", "dry_run": False,
                                   "commit": True})
    (repo / ".git/index.lock").unlink(missing_ok=True)
    assert not out["ok"] and not out["written"] and f"the commit failed: {why}" in out["summary"]
    assert "[GNUPG:]" not in json.dumps(out) and state(repo) == before


def test_git_that_is_stopped_at_its_timeout_leaves_no_index_lock(repo):
    """subprocess kills git, and a killed git leaves .git/index.lock: every later git command then fails.
    On Windows bookbot also waited for the hook, as long as it ran."""
    script(repo / ".git/hooks/pre-commit", "sleep 40")
    (repo / "notes.txt").write_text("x", encoding="utf-8")
    before = state(repo)
    started = time.monotonic()
    committed, why = core.commit_files(repo, ["notes.txt"], "m", timeout=1)
    assert time.monotonic() - started < 25
    assert committed == "" and "did not end in 1 s" in why
    assert not list((repo / ".git").glob("*.lock")) and state(repo) == before


# gitfiles


def test_undo_restores_with_the_index_locked(repo):
    (repo / "notes.txt").write_text("run", encoding="utf-8")
    (repo / "old.txt").unlink()
    (repo / "made.txt").write_text("x", encoding="utf-8")
    links = [] if sys.platform == "win32" else ["link"]  # A link needs a special right there.
    for name in links:
        (repo / name).symlink_to("old.txt")
        git(repo, "add", name)
        git(repo, "commit", "-q", "-m", "a link", "--", name)
        (repo / name).unlink()
    index_lock(repo, None)
    left = gitfiles.undo(repo, ["notes.txt", "old.txt", "made.txt", *links], lambda p: True, lambda p: False)
    assert left == [] and all(os.readlink(repo / name) == "old.txt" for name in links)
    assert (repo / "notes.txt").read_bytes() == b"one\n" and (repo / "old.txt").read_bytes() == b"old\n"
    assert not (repo / "made.txt").exists()


def test_saved_files_come_back_with_their_bytes_mode_and_link(tmp_path):
    posix = sys.platform != "win32"  # Windows has no such modes, and a link needs a special right there.
    (tmp_path / "a").write_bytes(b"a\r\n\x00")
    (tmp_path / "a").chmod(0o640)
    if posix:
        (tmp_path / "link").symlink_to("a")
    with gitfiles.Saved(tmp_path, ["a", *(["link"] if posix else []), "none", "folder/"]) as saved:
        folder = saved.folder
        (tmp_path / "a").unlink()
        if posix:
            (tmp_path / "link").unlink()
            (tmp_path / "link").write_text("x", encoding="utf-8")
        (tmp_path / "none").write_text("x", encoding="utf-8")
        assert saved.restore() == []
        assert folder is not None and (not posix or folder.stat().st_mode & 0o77 == 0)
    assert (tmp_path / "a").read_bytes() == b"a\r\n\x00" and not (tmp_path / "none").exists() and not folder.exists()
    if posix:
        assert (tmp_path / "a").stat().st_mode & 0o777 == 0o640 and os.readlink(tmp_path / "link") == "a"


@pytest.mark.parametrize("text, starts", [
    ("error: gpg failed to sign the data:\n[GNUPG:] BEGIN_SIGNING H8\ngpg: signing failed: No agent running\n\n"
     "fatal: failed to write commit object", gitfiles.NO_SIGNING),
    ("error: Load key \"/k\": incorrect passphrase supplied to decrypt private key?\n\nfatal: failed to write commit "
     "object", gitfiles.NO_SIGNING),
    ("error: some helper: the agent is locked\nfatal: failed to write commit object", gitfiles.NO_SIGNING),
    ("fatal: either user.signingkey or gpg.ssh.defaultKeyCommand needs to be configured", gitfiles.NO_SIGNING),
    ("fatal: cannot exec '/opt/gpg': No such file\nerror: gpg failed to sign the data:\n(no gpg output)\nfatal: failed "
     "to write commit object", gitfiles.NO_SIGNING),
    ("Author identity unknown\n\n*** Please tell me who you are.\n\nfatal: unable to auto-detect email address (got "
     "'ann@host.(none)')", gitfiles.NO_IDENTITY),
    ("fatal: empty ident name (for <a@example.com>) not allowed", gitfiles.NO_IDENTITY),
    ("fatal: Unable to create '/books/o'neil/.git/index.lock': File exists.\n\nAnother git process seems to be "
     "running in this repository, e.g.\nremove the file manually to continue.", gitfiles.GIT_BUSY),
    ("fatal: Unable to create '/b/.git/index.lock': Permission denied", "git says: Unable to create"),
    ("error: insufficient permission for adding an object to repository database .git/objects\n"
     "fatal: failed to write commit object", "git says: failed to write commit object"),
    ("\x1b[31mblack....Failed\x1b[0m\n- hook id: black\n- exit code: 1\n\nreformatted a.py\n\n-----\n",
     "a check of this folder refused the save: reformatted a.py"),
    ("error: secret found in a.txt", "a check of this folder refused the save: error: secret found in a.txt"),
    ("hint: x\nfatal: cannot lock ref 'HEAD': is at 1 but expected 2", "git says: cannot lock ref"),
    ("", gitfiles.NO_REASON), ("\n[GNUPG:] FAILURE sign 1\n", gitfiles.NO_REASON), ("-----\n", gitfiles.NO_REASON),
    (None, gitfiles.NO_REASON),
])
def test_commit_problem_is_one_plain_sentence(text, starts):
    got = gitfiles.commit_problem(text)
    assert got.startswith(starts) and "\n" not in got and "[GNUPG:]" not in got and "\x1b" not in got
    assert 0 < len(got) <= 300 and "ann@host" not in got


def test_commit_problem_hides_a_credential_and_is_never_long():
    got = gitfiles.commit_problem("fatal: unable to access 'https://ann:s3cretpassw0rd@example.com/x.git/'")
    assert "s3cret" not in got and "***" in got
    for text in ("fatal: " + "x " * 1000, "a hook says " + "y" * 5000):
        assert len(gitfiles.commit_problem(text)) == 300
