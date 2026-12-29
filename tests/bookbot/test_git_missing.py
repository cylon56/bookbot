"""A computer with no Git: each command says that Git is not there, with the one step to fix it, never "not a git repo".
And the one lookup of git, with the two folders of its Windows installer."""

import ast
import datetime as dt
import errno
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from bookbot import doctor, ops, platform
from bookbot.catalog import load_operations
from bookbot.edit import core
from bookbot.mcp import setup
from bookbot.ops import OpError
from bookbot.pipeline import audit, gitfiles, proc, runner, status
from bookbot.pipeline.sources import Pipeline
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
PACKAGE = Path(__file__).resolve().parents[2] / "bookbot"


@pytest.fixture
def repo(tmp_path):
    root = copy_repo(FIXTURE, tmp_path / "repo")
    load_operations(root)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


@pytest.fixture
def no_git(repo, monkeypatch, tmp_path):
    """The repo on a computer where git cannot be started."""
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    for name, _ in platform.WINDOWS_GIT:
        monkeypatch.setenv(name, str(empty))
    monkeypatch.chdir(repo)
    return repo


def says_it(text: str) -> bool:
    return ("Git is not installed, or bookbot cannot find it" in text and "not a git repo" not in text
            and bool(re.search("winget|xcode-select|package `git`", text)))


CASES = {
    "history.list": {},
    "changes.undo": {},
    "audit.commits": {},
    "accounts.add": {"book": "biz", "account": "Expenses:Pets", "commit": True},
    "plan.apply": {"book": "biz", "categories": [{"account": "Expenses:Pets"}]},
}


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("dry_run", [True, False])
def test_an_operation_that_needs_git_says_that_it_is_missing(no_git, name, dry_run):
    spec = ops._REGISTRY[name]
    more = {"dry_run": dry_run} if "dry_run" in spec.input.model_fields else {}
    with pytest.raises(OpError) as e:
        ops.run(name, {"root": str(no_git), **CASES[name], **more})
    assert says_it(str(e.value)), str(e.value)


def test_an_edit_with_no_commit_and_a_read_need_no_git(no_git):
    out = ops.run("accounts.add", {"root": str(no_git), "book": "biz", "account": "Expenses:Pets", "dry_run": False})
    assert out["written"] and ops.run("check.all", {"root": str(no_git)})["ok"]


@pytest.mark.parametrize("commit", [True, False])
def test_a_run_of_the_pipeline_says_it_and_runs_nothing(no_git, commit):
    p = Pipeline.model_validate({"steps": [{"id": "s", "run": [sys.executable, "-c", "open('RAN', 'w')"]}],
                                 "sources": []})
    report = runner.run(no_git, p, runner.Options(commit=commit, now=dt.datetime(2026, 11, 30, tzinfo=dt.UTC)),
                        say=lambda _: None)
    assert not report.ok and says_it(report.not_saved) and not (no_git / "RAN").exists()
    assert report.result_line == "REFRESH RESULT: FAILED. not run: Git is not installed or not found. Not committed."


def test_a_folder_that_is_no_repo_still_says_that(tmp_path):
    assert gitfiles.problem(tmp_path) == gitfiles.NOT_A_REPO == "the books folder is not a git repo"
    assert core.git_top_problem(tmp_path) == gitfiles.NOT_A_REPO and core.is_git_repo(tmp_path) is False


def test_the_helpers_with_no_git(no_git):
    assert says_it(gitfiles.problem(no_git)) and says_it(core.git_top_problem(no_git))
    assert core.is_git_repo(no_git) is False  # For code that goes on without git, such as an export.
    assert status.log_commit(no_git / "log.beancount", "r1") == "" and setup.in_git(no_git / ".mcp.json") is False
    with pytest.raises(platform.GitNotFound):
        proc.sh(["git", "status"], no_git)
    with pytest.raises(OpError) as e:
        core.git(no_git, "status")
    assert isinstance(e.value, OSError) and says_it(str(e.value))
    with pytest.raises(OpError, match="Git is not installed"):
        audit.audit_commits(no_git, lambda path: True)


def test_doctor_tells_the_two_apart(no_git, tmp_path):
    assert doctor.git_row().status == "fail" and "not installed" in doctor.git_row().detail
    for row in (doctor.repo_row(no_git), doctor.identity_row(no_git), doctor.signing_row(no_git)):
        assert row.status == "warn" and "Git is not installed or not found" in row.detail and says_it(row.fix)
        assert "is not a git repo" not in row.detail and "does not know who you are" not in row.detail
    checks = {c["check"]: c for c in doctor.run(no_git)["checks"]}
    assert checks["git"]["status"] == "fail" and "git repo" not in checks


def test_doctor_with_git_and_no_repo(tmp_path):
    row = doctor.repo_row(tmp_path)
    assert "is not a git repo" in row.detail and "git init" in row.fix


@pytest.mark.skipif(sys.platform == "win32", reason="the starter program of macOS, made with a POSIX shell script")
def test_the_git_of_a_mac_with_no_developer_tools_is_no_git(repo, monkeypatch, tmp_path):
    fake = tmp_path / "bin/git"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho 'xcode-select: note: No developer tools were found, requesting install.' >&2\n"
                    "exit 1\n", encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake.parent))
    assert says_it(gitfiles.problem(repo))


# The lookup on Windows. The folders are made up, so the tests run on each system.


def made(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "git.exe").write_bytes(b"")
    return folder


def find(*avoid, **environ) -> str | None:
    return platform.find_git(*avoid, system="win32", environ={k: str(v) for k, v in environ.items()})


def test_windows_looks_in_the_path_and_then_in_the_two_folders_of_the_installer(tmp_path):
    path, everyone, me = tmp_path / "path", tmp_path / "Program Files", tmp_path / "Local"
    env = {"Path": f"{tmp_path / 'none'};;{path}", "ProgramFiles": everyone, "LOCALAPPDATA": me}
    assert find(**env) is None
    mine = made(me / "Programs/Git/cmd")
    assert find(**env) == str(mine / "git.exe")
    shared = made(everyone / "Git/cmd")
    assert find(**env) == str(shared / "git.exe")
    assert find(**{**env, "Path": f'"{made(path)}"'}) == str(path / "git.exe")
    assert platform.git_command(system="win32", environ={k: str(v) for k, v in env.items()}) == str(path / "git.exe")


def test_windows_never_looks_in_the_current_folder_or_in_the_books(tmp_path, monkeypatch):
    here, books = made(tmp_path / "here"), made(tmp_path / "books")
    made(books / "tools")
    monkeypatch.chdir(here)
    for entry in ("", ".", "..\\here", here, f"{here}{os.sep}"):
        assert find(Path=entry) is None, entry
    assert find(books, Path=f"{books};{books / 'tools'}") is None
    assert find(books, Path=made(tmp_path / "books-tools")) is not None  # Another folder with a name that starts so.
    with pytest.raises(platform.GitNotFound, match="winget install --id Git.Git"):
        platform.git_command(books, system="win32", environ={"PATH": str(books)})


def test_the_message_has_the_one_step_of_each_system():
    assert "PowerShell" in platform.git_missing("win32") and "xcode" not in platform.git_missing("win32")
    assert "xcode-select --install" in platform.git_missing("darwin")
    assert "package `git`" in platform.git_missing("linux")
    assert shutil.which("git") and platform.find_git() and platform.git_command()


FILES = ("pipeline/gitfiles.py", "pipeline/audit.py", "pipeline/status.py", "pipeline/add_source.py",
         "pipeline/proc.py", "edit/core.py", "edit/history.py", "doctor.py", "mcp/setup.py", "plugins.py")


@pytest.mark.parametrize("name", FILES)
def test_no_git_call_goes_around_the_lookup_or_opens_a_window(name):
    """Each start of a program in these files is headless, and none starts a bare "git"."""
    text = (PACKAGE / name).read_text(encoding="utf-8")
    assert not re.search(r"subprocess\.(?:run|Popen)\(\s*\[\"git\"", text)
    for m in re.finditer(r"= subprocess\.(?:run|Popen)\(", text):
        depth, end = 1, m.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            end += 1
        call = text[m.start():end]
        assert "headless_kwargs()" in call or "headless_kwargs(group" in call or "**quiet" in call \
            or "detached_kwargs()" in call, call


def rogue(folder: Path) -> Path:
    """A folder with a git of its own, for each system. It is never to be run."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "git.exe").write_bytes(b"MZ")
    (folder / "git").write_text("#!/bin/sh\necho ROGUE >&2\nexit 99\n", encoding="utf-8", newline="\n")
    (folder / "git").chmod(0o755)
    return folder


@pytest.mark.parametrize("system", ["win32", "linux", "darwin"])
def test_no_system_looks_in_the_current_folder_or_anywhere_in_the_books(repo, tmp_path, monkeypatch, system):
    # The folders are of the computer that runs the test: on Windows each has a ":" of its own (C:).
    here, sep = rogue(tmp_path / "here"), ";" if system == "win32" else os.pathsep
    monkeypatch.chdir(here)
    rogue(repo)
    entries = ("", ".", sep, f"{tmp_path / 'none'}{sep}", os.path.join("..", "here"), str(here), str(repo),
               str(rogue(repo / "tools")))
    for avoid in ((), (repo,), (repo / "biz/ledger",), (repo / ".claude",)):  # Also a folder in the books.
        for entry in entries:
            env = {"PATH": entry, "ProgramFiles": "", "LOCALAPPDATA": ""}
            assert platform.find_git(*avoid, system=system, environ=env) is None, (avoid, entry)
    good, name = rogue(tmp_path / "programs"), "git.exe" if system == "win32" else "git"
    env = {"PATH": sep.join([*entries, str(good)])}
    assert platform.git_command(repo, system=system, environ=env) == str(good / name)  # The full path, no bare name.


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right of its own on Windows")
@pytest.mark.parametrize("system", ["win32", "linux"])
def test_a_link_to_a_git_in_the_books_is_not_followed(repo, tmp_path, system):
    rogue(repo / "tools")
    (tmp_path / "bin").mkdir()
    for name in ("git", "git.exe"):
        (tmp_path / "bin" / name).symlink_to(repo / "tools" / name)
    (tmp_path / "linked").symlink_to(repo / "tools")
    for folder in ("bin", "linked"):
        assert platform.find_git(system=system, environ={"PATH": str(tmp_path / folder)}) is None


@pytest.mark.parametrize("system", ["win32", sys.platform])
def test_doctor_never_runs_a_git_of_the_books(repo, tmp_path, monkeypatch, system):
    """From another folder, with the books and a folder in them on the PATH."""
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)
    rogue(repo)
    monkeypatch.setenv("PATH", os.pathsep.join([str(repo), str(rogue(repo / "tools"))]))
    for name, _ in platform.WINDOWS_GIT:
        monkeypatch.setenv(name, "")
    ran, real = [], subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **kw: ran.append(str(cmd[0])) or real(cmd, *a, **kw))
    row = doctor.git_row(platform=system)
    assert row.status == "fail" and "not installed" in row.detail
    assert doctor.newest_tag(avoid=[repo]) == ""
    checks = {c["check"]: c for c in doctor.run(repo, online=True)["checks"]}
    assert checks["git"]["status"] == "fail" and "not installed" in checks["git"]["detail"]
    assert not any(str(repo) in cmd for cmd in ran)


def test_doctor_names_the_books_folder_to_the_first_lookup(repo, monkeypatch):
    seen = []
    monkeypatch.setattr(platform, "find_git", lambda *avoid, **_: seen.append(avoid))
    doctor.run(repo / "biz")
    assert seen[0] == (repo.resolve(),)


def test_a_git_that_the_system_cannot_start_is_not_a_missing_git(repo, monkeypatch):
    def too_long(*a, **k):
        raise OSError(errno.E2BIG, "Argument list too long")

    monkeypatch.setattr(subprocess, "Popen", too_long)
    monkeypatch.setattr(subprocess, "run", too_long)
    with pytest.raises(core.GitNotStarted, match="could not start it .Argument list too long"):
        core.git(repo, "status")
    with pytest.raises(OpError, match="Argument list too long"):
        audit.audit_commits(repo, lambda path: True)
    assert "Argument list too long" in gitfiles.problem(repo) and "not installed" not in gitfiles.problem(repo)
    windows = FileNotFoundError(errno.ENOENT, "The filename or extension is too long")
    windows.winerror = 206  # What Windows says of a command that is too long.
    assert "Git is installed" in platform.git_not_started(windows)
    assert platform.git_not_started(platform.GitNotFound("x")) == platform.git_missing()


# How the code of v0.7 reads and writes text


NEW_TESTS = ("test_plan_apply.py", "test_cash_add.py", "test_import_id_addressing.py", "test_cli_json_file.py",
             "test_git_missing.py")


def calls_of(path: Path):
    """(the name of the function, its keyword arguments as source) of each call in a file, also in a code text."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            yield name, {k.arg: ast.unparse(k.value) for k in node.keywords if k.arg}, f"{path.name}:{node.lineno}"


@pytest.mark.parametrize("path", [*(PACKAGE / f for f in FILES), *(Path(__file__).with_name(f) for f in NEW_TESTS)],
                         ids=lambda p: p.name)
def test_text_is_utf_8_with_plain_line_ends_and_a_program_never_breaks_a_read(path):
    for name, given, where in calls_of(path):
        if name in ("run", "Popen") and given.get("text") == "True":
            assert (given.get("encoding"), given.get("errors")) == ("'utf-8'", "'replace'"), where
        if name == "write_text":
            assert (given.get("encoding"), given.get("newline")) == ("'utf-8'", "'\\n'"), where


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right of its own on Windows")
@pytest.mark.parametrize("system", ["win32", "linux"])
def test_a_link_to_a_git_in_the_current_folder_is_not_followed(tmp_path, monkeypatch, system):
    """The current folder is no books folder here. The next safe folder of the PATH counts."""
    here, books, name = rogue(tmp_path / "here"), tmp_path / "books", "git.exe" if system == "win32" else "git"
    books.mkdir()
    good, sep = rogue(tmp_path / "programs"), ";" if system == "win32" else ":"
    for folder, target in (("bin", here / name), ("bin2", Path("../bin") / name), ("bin3", tmp_path / "via" / name)):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / name).symlink_to(target)
    (tmp_path / "via").symlink_to(here)
    (tmp_path / "bin4").mkdir()
    (here / "sub").mkdir()
    (tmp_path / "bin4" / name).symlink_to(rogue(here / "sub") / name)
    monkeypatch.chdir(here)
    for folder in ("bin", "bin2", "bin3"):
        env = {"PATH": str(tmp_path / folder), "ProgramFiles": "", "LOCALAPPDATA": ""}
        assert platform.find_git(books, system=system, environ=env) is None, folder
        env["PATH"] += f"{sep}{good}"
        assert platform.find_git(books, system=system, environ=env) == str(good / name), folder
    env["PATH"] = str(tmp_path / "bin4")  # Below it, as in the home folder of a person, is another folder.
    assert platform.find_git(books, system=system, environ=env) == str(tmp_path / "bin4" / name)
