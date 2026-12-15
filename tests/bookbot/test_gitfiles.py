"""bookbot.pipeline.gitfiles: tracked, stageable, changed and undo, on a small git repo."""

import subprocess
import sys

import pytest

from bookbot.pipeline import gitfiles


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                   capture_output=True, text=True, check=True, encoding="utf-8", errors="replace")


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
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
