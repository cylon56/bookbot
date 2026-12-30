"""bookbot.pipeline.gitfiles: tracked, stageable, changed and undo, on a small git repo."""

import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

from bookbot.ops import OpError
from bookbot.pipeline import gitfiles


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                   capture_output=True, text=True, check=True, encoding="utf-8", errors="replace")


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "core.autocrlf", "false")  # Git for Windows turns it on for each repo.
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8", newline="\n")
    (tmp_path / "a.txt").write_text("a1\n", encoding="utf-8", newline="\n")
    (tmp_path / "b.txt").write_text("b1\n", encoding="utf-8", newline="\n")
    (tmp_path / "log.txt").write_text("log1\n", encoding="utf-8", newline="\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "start")
    return tmp_path


def test_tracked_lists_only_the_paths_that_git_knows(repo):
    assert gitfiles.tracked(["a.txt", "nope.txt"], repo) == {"a.txt"}
    assert gitfiles.tracked([], repo) == set()


def test_tracked_includes_a_file_that_was_removed_from_the_tree(repo):
    (repo / "a.txt").unlink()
    assert gitfiles.tracked(["a.txt"], repo) == {"a.txt"}


def test_stageable_keeps_existing_files_and_removed_tracked_files_and_drops_the_rest(repo):
    (repo / "a.txt").unlink()  # Tracked and removed.
    (repo / "new.txt").write_text("n\n", encoding="utf-8", newline="\n")  # Exists, not tracked.
    assert gitfiles.stageable(["new.txt", "a.txt", "b.txt", "never.txt"], repo) == ["a.txt", "b.txt", "new.txt"]


def test_changed_shows_new_and_changed_files_and_not_ignored_ones(repo):
    assert gitfiles.changed(repo) == set()
    (repo / "a.txt").write_text("a2\n", encoding="utf-8", newline="\n")
    (repo / "new.txt").write_text("n\n", encoding="utf-8", newline="\n")
    (repo / "ignored.txt").write_text("i\n", encoding="utf-8", newline="\n")
    (repo / "sub").mkdir()
    (repo / "sub" / "deep.txt").write_text("d\n", encoding="utf-8", newline="\n")  # --untracked-files=all lists the file, not the folder.
    assert gitfiles.changed(repo) == {"a.txt", "new.txt", "sub/deep.txt"}


def test_undo_puts_back_files_and_deletes_only_allowed_new_files(repo):
    (repo / "a.txt").write_text("a2\n", encoding="utf-8", newline="\n")  # Changed, tracked.
    (repo / "b.txt").unlink()  # Removed, tracked.
    (repo / "log.txt").write_text("log2\n", encoding="utf-8", newline="\n")  # Kept: the run log.
    (repo / "allowed.txt").write_text("x\n", encoding="utf-8", newline="\n")  # New and allowed.
    (repo / "stray.txt").write_text("y\n", encoding="utf-8", newline="\n")  # New and not allowed.
    touched = ["a.txt", "b.txt", "log.txt", "allowed.txt", "stray.txt"]
    left = gitfiles.undo(repo, touched, allowed=lambda p: p == "allowed.txt", keep=lambda p: p == "log.txt")
    assert left == ["stray.txt"]
    assert (repo / "a.txt").read_text(encoding="utf-8") == "a1\n"
    assert (repo / "b.txt").read_text(encoding="utf-8") == "b1\n"
    assert (repo / "log.txt").read_text(encoding="utf-8") == "log2\n"  # Not touched.
    assert not (repo / "allowed.txt").exists()
    assert (repo / "stray.txt").read_text(encoding="utf-8") == "y\n"  # Not deleted: the run does not know it.


def test_undo_restores_the_tracked_files_even_when_a_new_file_is_in_the_list(repo):
    """One untracked path in a git checkout would make it restore nothing. undo must pass only tracked paths."""
    (repo / "a.txt").write_text("a2\n", encoding="utf-8", newline="\n")
    (repo / "new.txt").write_text("n\n", encoding="utf-8", newline="\n")
    left = gitfiles.undo(repo, ["new.txt", "a.txt"], allowed=lambda p: True, keep=lambda p: False)
    assert left == [] and (repo / "a.txt").read_text(encoding="utf-8") == "a1\n" and not (repo / "new.txt").exists()


def test_undo_with_a_missing_new_file_does_not_raise(repo):
    assert gitfiles.undo(repo, ["gone.txt"], allowed=lambda p: True, keep=lambda p: False) == []


# The -z porcelain: a path is the path as it is, on every system.


def test_changed_gives_a_non_ascii_path_as_it_is_not_quoted(repo):
    (repo / "Café €.beancount").write_text("; x\n", encoding="utf-8")
    (repo / "über").mkdir()
    (repo / "über" / "naïve.txt").write_text("n\n", encoding="utf-8")
    assert gitfiles.changed(repo) == {"Café €.beancount", "über/naïve.txt"}


def test_changed_keeps_spaces_quotes_and_an_arrow_in_a_path(repo):
    names = ["with space.txt", " lead space.txt", "it's.txt"]
    if sys.platform != "win32":  # Windows does not allow " or > in a file name.
        names += ['quote "q".txt', "a -> b.txt"]
    for name in names:
        (repo / name).write_text("x\n", encoding="utf-8")
    assert gitfiles.changed(repo) == set(names)


def test_changed_gives_both_paths_of_a_rename(repo):
    git(repo, "mv", "a.txt", "Ä renamed.txt")
    assert gitfiles.changed(repo) == {"Ä renamed.txt", "a.txt"}


def test_changed_paths_feed_undo_and_stageable(repo):
    """A rename that a run made is put back: the old path comes back from git, the new one is deleted if allowed."""
    (repo / "a.txt").rename(repo / "é new.txt")
    touched = sorted(gitfiles.changed(repo))
    assert touched == ["a.txt", "é new.txt"]
    assert gitfiles.stageable(touched, repo) == ["a.txt", "é new.txt"]
    left = gitfiles.undo(repo, touched, allowed=lambda p: True, keep=lambda p: False)
    assert left == [] and (repo / "a.txt").read_text(encoding="utf-8") == "a1\n" and not (repo / "é new.txt").exists()
    assert gitfiles.changed(repo) == set()


def test_parse_porcelain_z_reads_renames_copies_and_plain_records():
    out = "R  new name.txt\0old name.txt\0 M Café.txt\0?? über/x.txt\0C  copy.txt\0orig.txt\0D  gone.txt\0"
    assert gitfiles.parse_porcelain_z(out) == {"new name.txt", "old name.txt", "Café.txt", "über/x.txt", "copy.txt",
                                               "orig.txt", "gone.txt"}
    assert gitfiles.parse_porcelain_z("") == set()


def test_why_git_cannot_work_here(repo, tmp_path_factory, monkeypatch):
    other = tmp_path_factory.mktemp("no-repo")
    assert gitfiles.problem(repo) == "" and gitfiles.problem(other) == gitfiles.NOT_A_REPO
    monkeypatch.setenv("PATH", str(other))
    for name in ("ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(other))
    assert gitfiles.problem(repo).startswith("Git is not installed, or bookbot cannot find it. ")
    with pytest.raises(OSError):
        gitfiles.changed(repo)


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux has file names that are not UTF-8")
def test_two_names_that_are_not_utf_8_stay_two_files(repo):
    """The paths are read as bytes: a replaced character would give both files one name, and none of them opens."""
    names = [os.fsdecode(b"x-\xff.txt"), os.fsdecode(b"x-\xfe.txt"), "two\r\nlines.txt"]
    for name in names:
        (repo / name).write_bytes(b"1")
    assert gitfiles.changed(repo) == set(names)
    git(repo, "add", "-A")
    assert gitfiles.tracked(names, repo) == set(names) and all((repo / n).exists() for n in gitfiles.changed(repo))


def test_a_text_for_git_arrives_as_it_is_and_may_be_long(repo):
    text = "subject\n\n" + "\n".join(f"{n} 演注 " + "x" * 100 for n in range(3000)) + "\n"
    (repo / "a.txt").write_bytes(b"a2\n")
    done = gitfiles.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-a",
                         "-F", "-"], 60, repo, text)
    assert done.returncode == 0, done.stderr
    out = gitfiles.run(["git", "-C", str(repo), "log", "-1", "--format=%B"], 60, repo).stdout
    assert out.rstrip("\n") + "\n" == text


def git_out(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True,
                          encoding="utf-8", errors="replace").stdout


def committer(repo):
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")


def commit(own, message="two"):
    with own.committing():
        return gitfiles.run(["git", "-C", str(own.root), "commit", "-q", "-m", message], 60, own.root).returncode


def make(own, ours, message="two"):
    """The commit of these bytes, as bookbot.edit.core makes it."""
    assert own.prepare_bytes(ours) == "" and commit(own, message) == 0
    return own.made()


def test_an_own_commit_has_exactly_these_files_and_bytes(repo):
    committer(repo)
    gone = sorted(gitfiles.tracked([p.name for p in repo.iterdir() if p.is_file()], repo))[0]
    (repo / "a1.txt").write_bytes(b"x\n")
    (repo / "a[1].txt").write_bytes(b"a newer text\n")  # Not what is given.
    (repo / gone).unlink()
    ours = {"a[1].txt": b"one\r\n", gone: None}
    with gitfiles.OwnCommit(repo, ours) as own:
        sha, folder = make(own, ours), own.folder
        assert sha == gitfiles.head(repo) and own.extra == [] and own.notes() == [] and own.made() == sha
    assert not folder.exists()
    assert gitfiles._git(repo, "show", "HEAD:a[1].txt").stdout == b"one\r\n"
    status = gitfiles._git(repo, "status", "--porcelain", "-uall").stdout.decode().splitlines()
    assert sorted(status) == [" M a[1].txt", "?? a1.txt"]
    entries = gitfiles.tree_entries(repo, "HEAD", ["a[1].txt", gone])
    assert entries == {**gitfiles.index_entries(repo, ["a[1].txt"]), gone: []}
    assert gitfiles.tree_entries(repo, "", [gone]) == {gone: []}


def test_an_own_commit_never_counts_on_top_of_another_one(repo):
    committer(repo)
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        assert own.made() == ""
        assert own.prepare_bytes({"a.txt": b"mine\n"}) == ""
        git(repo, "commit", "-q", "--allow-empty", "-m", "theirs")
        theirs = gitfiles.head(repo)
        assert commit(own, "mine") == 0 and own.made() == "" and own.why == gitfiles.OTHER_COMMIT
        assert gitfiles.head(repo) == theirs and own.made() == ""
        assert own.prepare_bytes({"a.txt": b"mine\n"}) == gitfiles.OTHER_COMMIT
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        git(repo, "checkout", "-q", "-b", "elsewhere")
        assert own.prepare_bytes({"a.txt": b"mine\n"}) == gitfiles.OTHER_BRANCH


def test_an_own_commit_works_as_the_first_one_and_with_no_branch(repo, tmp_path):
    new = tmp_path / "new"
    new.mkdir()
    git(new, "init", "-q")
    committer(new)
    with gitfiles.OwnCommit(new, ["a"]) as own:
        assert make(own, {"a": b"1\n"}) == gitfiles.head(new)
    committer(repo)
    git(repo, "checkout", "-q", "--detach")
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        assert own.start.ref == "HEAD" and make(own, {"a.txt": b"1\n"}) == gitfiles.head(repo)


def test_an_own_commit_is_known_when_the_repo_keeps_no_reflog(repo):
    committer(repo)
    git(repo, "config", "core.logAllRefUpdates", "false")
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        assert make(own, {"a.txt": b"1\n"}) == gitfiles.head(repo)


def test_an_own_commit_keeps_the_line_ends_that_git_add_keeps(repo):
    """With core.autocrlf, git leaves a file alone that has CRLF in the repo. All its lines would change else."""
    committer(repo)
    git(repo, "config", "core.autocrlf", "false")
    (repo / "crlf.txt").write_bytes(b"1\r\n")
    git(repo, "add", "crlf.txt")
    git(repo, "commit", "-q", "-m", "crlf")
    git(repo, "config", "core.autocrlf", "true")
    with gitfiles.OwnCommit(repo, ["crlf.txt", "new.txt"]) as own:
        sha = make(own, {"crlf.txt": b"1\r\n2\r\n", "new.txt": b"3\r\n"})
    assert gitfiles._git(repo, "cat-file", "blob", f"{sha}:crlf.txt").stdout == b"1\r\n2\r\n"
    assert gitfiles._git(repo, "cat-file", "blob", f"{sha}:new.txt").stdout == b"3\n"


@pytest.mark.parametrize("setting, kept, shown", [("false", b"one\r\n", b"two\n"), ("true", b"one\n", b"two\r\n")])
def test_an_own_commit_and_its_check_folder_follow_the_line_ends_of_git(repo, setting, kept, shown):
    """Both settings of core.autocrlf: what the commit has, and what the check of a trial commit reads."""
    committer(repo)
    git(repo, "config", "core.autocrlf", setting)
    with gitfiles.OwnCommit(repo, ["new.txt"]) as own:
        sha = make(own, {"new.txt": b"one\r\n"})
    assert gitfiles._git(repo, "cat-file", "blob", f"{sha}:new.txt").stdout == kept
    with gitfiles.OwnCommit(repo, ["a.txt"], gitfiles.tip(repo), trial=True) as own:
        _, why = own.stage({"a.txt": b"two\n"})
        tree, bad = own.checkout("check")
        assert why == bad == "" and (tree / "a.txt").read_bytes() == shown


def test_a_file_is_replaced_only_while_it_has_the_known_bytes(tmp_path):
    path = tmp_path / "sub/a.txt"
    assert gitfiles.install(path, b"1", None) and path.read_bytes() == b"1"
    assert not gitfiles.install(path, b"2", None) and not gitfiles.install(path, b"2", b"0")
    assert not gitfiles.install(path, None, b"0") and path.read_bytes() == b"1"
    if os.name != "nt":
        path.chmod(0o640)
    assert gitfiles.install(path, b"2", b"1") and path.read_bytes() == b"2"
    assert os.name == "nt" or path.stat().st_mode & 0o777 == 0o640
    assert gitfiles.install(path, None, b"2") and not path.exists() and gitfiles.install(path, None, None)
    assert list(path.parent.iterdir()) == []  # No temporary file stays.


def test_what_git_does_not_show_is_still_not_what_the_commit_has(repo):
    committer(repo)
    (repo / ".git/info").mkdir(exist_ok=True)
    (repo / ".git/info/exclude").write_text("private.txt\n", encoding="utf-8", newline="\n")
    (repo / "private.txt").write_bytes(b"x\n")
    names = ["a.txt", "b.txt", "private.txt", "never.txt"]
    git(repo, "update-index", "--assume-unchanged", "a.txt")
    (repo / "a.txt").write_bytes((repo / "a.txt").read_bytes() + b"mine\n")
    assert gitfiles.changed(repo) & set(names) == set()
    assert gitfiles.unlike(repo, "HEAD", names) == ["a.txt", "private.txt"]
    assert gitfiles.unlike(repo, "", ["a.txt"]) == ["a.txt"] and gitfiles.unlike(repo, "HEAD", []) == []


def test_an_own_commit_leaves_no_trace_when_it_is_not_published(repo, monkeypatch):
    committer(repo)
    trees, refs = git_out(repo, "worktree", "list"), git_out(repo, "for-each-ref")
    first, log = gitfiles.head(repo), git_out(repo, "reflog")
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        assert own.prepare_bytes({"a.txt": b"mine\n"}) == ""
        (repo / ".git/index.lock").write_bytes(b"")
        monkeypatch.setattr(gitfiles, "LOCK_WAIT", 0)
        assert commit(own) == 0 and own.made() == "" and own.why == gitfiles.GIT_BUSY
        assert (repo / ".git/index.lock").read_bytes() == b""  # The lock of the other program.
        (repo / ".git/index.lock").unlink()
    assert (gitfiles.head(repo), git_out(repo, "reflog"), git_out(repo, "for-each-ref")) == (first, log, refs)
    assert git_out(repo, "worktree", "list") == trees and git_out(repo, "status", "--porcelain") == ""


def test_a_trial_commit_gives_the_repo_no_object(repo):
    committer(repo)
    before = git_out(repo, "count-objects")
    with gitfiles.OwnCommit(repo, ["a.txt"], gitfiles.tip(repo), trial=True) as own:
        records, why = own.stage({"a.txt": b"a new text\n"})
        tree, bad = own.checkout("check")
        assert why == bad == "" and records["a.txt"] and (tree / "a.txt").read_bytes() == b"a new text\n"
    assert git_out(repo, "count-objects") == before


def test_a_git_that_is_too_old_says_so(repo, monkeypatch):
    committer(repo)
    popen = subprocess.Popen

    def old(cmd, *args, **kw):
        if "update-ref" in cmd and "--stdin" in cmd:
            cmd = [cmd[0], "-c", "alias.old=!echo 'fatal: unknown command: start' >&2; exit 128", "old"]
        return popen(cmd, *args, **kw)

    monkeypatch.setattr(gitfiles.subprocess, "Popen", old)
    first = gitfiles.head(repo)
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        assert own.prepare_bytes({"a.txt": b"mine\n"}) == "" and commit(own) == 0
        assert own.made() == "" and "bookbot needs git 2.27 or later" in own.why
    assert gitfiles.head(repo) == first and git_out(repo, "status", "--porcelain") == ""


def test_a_hook_of_the_repo_can_refuse_the_move_of_the_branch(repo):
    committer(repo)
    hook = repo / ".git/hooks/reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text('#!/bin/sh\n[ "$1" != prepared ]\n', encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    first = gitfiles.head(repo)
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        assert own.prepare_bytes({"a.txt": b"mine\n"}) == "" and commit(own) == 0
        assert own.made() == "" and own.why.startswith("git says: ")
    assert gitfiles.head(repo) == first and git_out(repo, "status", "--porcelain") == ""


# A read that fails, and a file of somebody else


def failing(monkeypatch, command: str, times: int = 99) -> None:
    real, left = gitfiles._git, [1] * times

    def broken(root, *args, **kw):
        if command in args and left:
            left.pop()
            return subprocess.CompletedProcess(args, 128, b"", b"fatal: unable to read it\n")
        return real(root, *args, **kw)

    monkeypatch.setattr(gitfiles, "_git", broken)


@pytest.mark.parametrize("command, read", [
    ("ls-tree", lambda r: gitfiles.tree_entries(r, "HEAD", ["a.txt"])),
    ("ls-files", lambda r: gitfiles.index_entries(r, ["a.txt"])),
    ("ls-files", lambda r: gitfiles.tracked(["a.txt"], r)),
    ("status", lambda r: gitfiles.changed(r)),
    ("diff-files", lambda r: gitfiles.unlike(r, "HEAD", ["a.txt"])),
    ("--verify", lambda r: gitfiles.head(r)),
    ("symbolic-ref", lambda r: gitfiles.tip(r))])
def test_a_read_that_fails_is_not_an_empty_answer(repo, monkeypatch, command, read):
    assert read(repo) is not None
    failing(monkeypatch, command)
    with pytest.raises(OpError, match="unable to read it"):
        read(repo)


def test_a_folder_with_no_git_and_a_repo_with_no_commit_have_nothing(tmp_path):
    assert gitfiles.head(tmp_path) == "" and gitfiles.changed(tmp_path) == set()
    assert gitfiles.index_entries(tmp_path, ["a"]) == {"a": []} and gitfiles.tip(tmp_path).sha == ""
    git(tmp_path, "init", "-q")
    assert gitfiles.head(tmp_path) == "" and gitfiles.tip(tmp_path).ref.startswith("refs/heads/")


def test_undo_never_deletes_a_file_that_git_cannot_read(repo, monkeypatch):
    """git checkout fails (another program holds the index), and then git cannot say what the last commit has."""
    (repo / "a.txt").write_bytes(b"a2\n")
    (repo / ".git/index.lock").write_bytes(b"")
    failing(monkeypatch, "ls-tree")
    assert gitfiles.undo(repo, ["a.txt"], allowed=lambda p: True, keep=lambda p: False) == ["a.txt"]
    assert (repo / "a.txt").read_bytes() == b"a2\n"


def test_a_rollback_takes_no_file_away_when_git_cannot_read(repo, monkeypatch):
    start = gitfiles.tip(repo)
    with gitfiles.Saved(repo, ["a.txt"]) as saved:
        (repo / "a.txt").write_bytes(b"ours\n")
        failing(monkeypatch, "--verify")
        assert gitfiles.put_back(repo, start, saved, {"a.txt": b"ours\n"}) == ([], [])
    assert (repo / "a.txt").read_bytes() == b"a1\n"


@pytest.mark.parametrize("known", [None, b"1"])
def test_a_new_file_of_somebody_else_stays_on_a_disk_with_no_hard_links(tmp_path, monkeypatch, known):
    path = tmp_path / "a.txt"
    real = gitfiles.platform.replace

    def no_links(*args, **kw):
        raise OSError(errno.ENOTSUP, "no hard links")

    def busy(tmp, target, **kw):
        if Path(target) == path and not path.exists():
            path.write_bytes(b"theirs")
        real(tmp, target, **kw)

    monkeypatch.setattr(gitfiles.os, "link", no_links)
    if known is None:
        with monkeypatch.context() as patch:
            patch.setattr(gitfiles.platform, "replace", busy)
            assert not gitfiles.install(path, b"ours", None) and path.read_bytes() == b"theirs"
        path.unlink()
        monkeypatch.setattr(gitfiles.platform, "_rename", lambda *a: False, raising=False)
        with monkeypatch.context() as patch:
            patch.setattr(gitfiles.platform, "replace", busy)
            assert not gitfiles.install(path, b"ours", None) and path.read_bytes() == b"theirs"
        path.unlink()
        assert gitfiles.install(path, b"ours", None, 0o640)
    else:
        path.write_bytes(known)
        monkeypatch.setattr(gitfiles.platform, "_rename", lambda *a: False, raising=False)
        assert gitfiles.install(path, b"ours", known, 0o640)
    assert path.read_bytes() == b"ours" and [p.name for p in tmp_path.iterdir()] == ["a.txt"]
    assert os.name == "nt" or path.stat().st_mode & 0o777 == 0o640


@pytest.mark.parametrize("native", [True, False])
def test_the_newest_of_two_quick_saves_stays(tmp_path, monkeypatch, native):
    """An editor saves right before the replace, and again right before its text goes back."""
    path, other = tmp_path / "a.txt", tmp_path / "other"
    path.write_bytes(b"1")
    if not native:
        monkeypatch.setattr(gitfiles.platform, "_rename", lambda *a: False, raising=False)

    def save(text):
        other.write_bytes(text)
        os.replace(other, path)

    replace, swap = gitfiles.platform.replace, gitfiles.platform.swap
    monkeypatch.setattr(gitfiles.platform, "replace", lambda *a, **k: [save(b"first"), replace(*a, **k)][1])
    left = [1]
    monkeypatch.setattr(gitfiles.platform, "swap", lambda *a: [left and save(b"second %d" % left.pop()), swap(*a)][1])
    assert not gitfiles.install(path, b"ours", b"1")
    assert path.read_bytes() == b"second 1" and [p.name for p in tmp_path.iterdir()] == ["a.txt"]


def on_windows(monkeypatch, busy) -> None:
    """busy(source, target): another program has the file open, so this rename of install fails."""
    rename = os.rename

    def held(src, dst):
        if busy(Path(src), Path(dst)):
            raise PermissionError(errno.EACCES, "being used by another process", str(src))
        rename(src, dst)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "rename", held)


@pytest.mark.parametrize("when", ["the new file", "the old file", "both ways"])
def test_a_file_that_is_open_for_a_moment_on_windows_is_replaced(tmp_path, monkeypatch, when):
    path, left = tmp_path / "a.txt", [1, 1]
    path.write_bytes(b"1")

    def busy(src, dst):
        mine = {"the new file": src.name.endswith(".tmp"), "the old file": ".tmp." in src.name,
                "both ways": src != path}[when]
        return mine and left and left.pop()

    with monkeypatch.context() as patch:
        on_windows(patch, busy)
        assert gitfiles.install(path, b"ours", b"1")
    assert not left and path.read_bytes() == b"ours" and [p.name for p in tmp_path.iterdir()] == ["a.txt"]


@pytest.mark.parametrize("theirs", [False, True])
def test_a_text_that_cannot_go_back_is_never_deleted(tmp_path, monkeypatch, theirs):
    """The files change places, and then another program holds them. A text that is in no other file stays."""
    path, swap = tmp_path / "a.txt", gitfiles.platform._swap
    path.write_bytes(b"1")

    def save_and_swap(one, two, **kw):
        if theirs:
            path.write_bytes(b"theirs")
        swap(one, two, **kw)

    def held(*args, **kw):
        raise PermissionError(errno.EACCES, "in use")

    monkeypatch.setattr(gitfiles.platform, "_swap", save_and_swap)
    monkeypatch.setattr(gitfiles.platform, "swap", held)
    if theirs:
        with pytest.raises(OSError, match=r"could not go back. It is in .*\.a\.txt\.[0-9a-f]{12}\.tmp"):
            gitfiles.install(path, b"ours", b"1")
    else:
        monkeypatch.setattr(gitfiles, "_give_back", held)
        with pytest.raises(PermissionError):
            gitfiles.install(path, b"ours", b"1")
    rest = [p.read_bytes() for p in tmp_path.iterdir() if p != path]
    assert path.read_bytes() == b"ours" and rest == ([b"theirs"] if theirs else [])


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("theirs", [False, True])
def test_a_stop_while_a_text_goes_back_never_deletes_it(tmp_path, monkeypatch, stop, theirs):
    """An editor saves at the same time, and the person stops bookbot while that text goes back to its place."""
    path, replace = tmp_path / "a.txt", gitfiles.platform.replace
    path.write_bytes(b"1")

    def save_first(*args, **kw):
        if theirs:
            path.write_bytes(b"theirs")
        replace(*args, **kw)

    def stopped(*args, **kw):
        raise stop()

    monkeypatch.setattr(gitfiles.platform, "replace", save_first)
    monkeypatch.setattr(gitfiles.platform, "swap", stopped)
    if not theirs:
        monkeypatch.setattr(gitfiles, "_give_back", stopped)
    with pytest.raises(stop):
        gitfiles.install(path, b"ours", b"1")
    rest = [p.read_bytes() for p in tmp_path.iterdir() if p != path]
    assert path.read_bytes() == b"ours" and rest == ([b"theirs"] if theirs else [])


@pytest.mark.parametrize("data", [None, b"ours"])
def test_a_text_does_not_go_back_over_a_newer_one(tmp_path, monkeypatch, data):
    """The file is gone when an older text goes back, and then somebody makes it again."""
    path, replace, create = tmp_path / "a.txt", gitfiles.platform.replace, gitfiles.platform.create
    path.write_bytes(b"1")

    def save_first(tmp, target, **kw):
        if path in (Path(tmp), Path(target)) and path.exists():
            path.write_bytes(b"theirs")
        replace(tmp, target, **kw)
        if data is not None and path.exists():
            path.unlink()

    def newer(one, two, **kw):
        path.write_bytes(b"newer")
        create(one, two, **kw)

    monkeypatch.setattr(gitfiles.platform, "replace", save_first)
    monkeypatch.setattr(gitfiles.platform, "create", newer)
    assert not gitfiles.install(path, data, b"1")
    assert path.read_bytes() == b"newer" and [p.name for p in tmp_path.iterdir()] == ["a.txt"]


@pytest.mark.parametrize("data, mode", [(b"1", 0o600), (b"ours", None)])
def test_a_file_that_goes_away_before_its_mode_is_read(tmp_path, monkeypatch, data, mode):
    path, real = tmp_path / "a.txt", gitfiles.content
    path.write_bytes(b"1")

    def then_gone(p):
        out = real(p)
        path.unlink(missing_ok=True)
        return out

    monkeypatch.setattr(gitfiles, "content", then_gone)
    assert gitfiles.install(path, data, b"1", mode) is False and list(tmp_path.iterdir()) == []


def test_a_lock_of_another_program_is_never_taken_away(repo):
    committer(repo)
    git(repo, "branch", "-M", "main")
    folder, mine, other = repo / ".git", "a" * 40, "b" * 40
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        for branch, last, stays in ((other, "", ["HEAD.lock", "main.lock"]), (mine, "", []),
                                    (mine, other, ["HEAD.lock"]), ("", "", ["HEAD.lock", "main.lock"])):
            (folder / "refs/heads/main.lock").write_bytes(f"{branch}\n".encode() if branch else b"")
            (folder / "HEAD.lock").write_bytes(f"{last}\n".encode() if last else b"")
            own._free_refs(mine, 0)
            assert sorted(p.name for p in folder.rglob("*.lock")) == stays
            for path in list(folder.rglob("*.lock")):
                path.unlink()


def test_an_index_goes_back_with_its_time_when_the_branch_does_not_move(repo, monkeypatch):
    committer(repo)
    hook = repo / ".git/hooks/reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    index, seen = repo / ".git/index", []
    before = index.read_bytes(), index.stat().st_mtime_ns
    real = gitfiles.platform.replace

    def broken(tmp, target, **kw):
        real(tmp, target, **kw)
        if not seen and target == index.resolve():  # git holds the branch, and now it cannot write it.
            seen.append(index.read_bytes())
            (repo / ".git/refs/heads").joinpath(gitfiles.tip(repo).ref.rpartition("/")[2] + ".lock").unlink()

    monkeypatch.setattr(gitfiles.platform, "replace", broken)
    with gitfiles.OwnCommit(repo, ["a.txt"]) as own:
        assert own.prepare_bytes({"a.txt": b"mine\n"}) == "" and commit(own) == 0
        assert seen and seen[0] != before[0] and own.made() == "" and own.why
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before
    assert git_out(repo, "status", "--porcelain") == ""
    assert not [p.name for p in (repo / ".git").iterdir() if p.name.startswith("index.")]
