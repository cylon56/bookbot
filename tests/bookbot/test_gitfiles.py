"""bookbot.pipeline.gitfiles: tracked, stageable, changed and undo, on a small git repo."""

import subprocess

import pytest

from bookbot.pipeline import gitfiles


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                   capture_output=True, text=True, check=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    (tmp_path / "a.txt").write_text("a1\n")
    (tmp_path / "b.txt").write_text("b1\n")
    (tmp_path / "log.txt").write_text("log1\n")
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
    (repo / "new.txt").write_text("n\n")  # Exists, not tracked.
    assert gitfiles.stageable(["new.txt", "a.txt", "b.txt", "never.txt"], repo) == ["a.txt", "b.txt", "new.txt"]


def test_changed_shows_new_and_changed_files_and_not_ignored_ones(repo):
    assert gitfiles.changed(repo) == set()
    (repo / "a.txt").write_text("a2\n")
    (repo / "new.txt").write_text("n\n")
    (repo / "ignored.txt").write_text("i\n")
    (repo / "sub").mkdir()
    (repo / "sub" / "deep.txt").write_text("d\n")  # --untracked-files=all lists the file, not the folder.
    assert gitfiles.changed(repo) == {"a.txt", "new.txt", "sub/deep.txt"}


def test_undo_puts_back_files_and_deletes_only_allowed_new_files(repo):
    (repo / "a.txt").write_text("a2\n")  # Changed, tracked.
    (repo / "b.txt").unlink()  # Removed, tracked.
    (repo / "log.txt").write_text("log2\n")  # Kept: the run log.
    (repo / "allowed.txt").write_text("x\n")  # New and allowed.
    (repo / "stray.txt").write_text("y\n")  # New and not allowed.
    touched = ["a.txt", "b.txt", "log.txt", "allowed.txt", "stray.txt"]
    left = gitfiles.undo(repo, touched, allowed=lambda p: p == "allowed.txt", keep=lambda p: p == "log.txt")
    assert left == ["stray.txt"]
    assert (repo / "a.txt").read_text() == "a1\n"
    assert (repo / "b.txt").read_text() == "b1\n"
    assert (repo / "log.txt").read_text() == "log2\n"  # Not touched.
    assert not (repo / "allowed.txt").exists()
    assert (repo / "stray.txt").read_text() == "y\n"  # Not deleted: the run does not know it.


def test_undo_restores_the_tracked_files_even_when_a_new_file_is_in_the_list(repo):
    """One untracked path in a git checkout would make it restore nothing. undo must pass only tracked paths."""
    (repo / "a.txt").write_text("a2\n")
    (repo / "new.txt").write_text("n\n")
    left = gitfiles.undo(repo, ["new.txt", "a.txt"], allowed=lambda p: True, keep=lambda p: False)
    assert left == [] and (repo / "a.txt").read_text() == "a1\n" and not (repo / "new.txt").exists()


def test_undo_with_a_missing_new_file_does_not_raise(repo):
    assert gitfiles.undo(repo, ["gone.txt"], allowed=lambda p: True, keep=lambda p: False) == []
