"""The privacy pre-push hook (scripts/hooks/pre-push), through a real `git push` to a bare repo."""

import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "scripts" / "hooks" / "pre-push"
WORD = "Zyxwordq"  # A made-up word that no file of the repo has.


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A clone of an empty bare repo, with the hook installed and a word list that has WORD."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                       "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(key, value)
    words = tmp_path / "words.txt"
    words.write_text(f"# a comment\n\n{WORD.lower()}\n")
    monkeypatch.setenv("BOOKBOT_PRIVATE_WORDS", str(words))
    remote = tmp_path / "remote.git"
    run(tmp_path, "git", "init", "-q", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    run(tmp_path, "git", "clone", "-q", str(remote), str(work))
    run(work, "git", "checkout", "-q", "-b", "main")
    (work / ".git" / "hooks" / "pre-push").symlink_to(HOOK)
    return work


def run(cwd, *args, check=True):
    return subprocess.run(args, cwd=cwd, check=check, capture_output=True, text=True)


def commit(repo, name, text, message="change"):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    run(repo, "git", "add", "-A")
    run(repo, "git", "commit", "-q", "-m", message)


def push(repo, *args):
    return run(repo, "git", "push", "-q", "origin", "main", *args, check=False)


def test_clean_push_passes(repo):
    commit(repo, "a.txt", "one\ntwo\n")
    assert push(repo).returncode == 0


def test_added_line_stops_the_push_and_hides_the_word(repo):
    commit(repo, "a.txt", "one\ntwo\n")
    commit(repo, "docs/b.md", f"one\ntwo\nthe {WORD.upper()}s here\n")
    result = push(repo)
    assert result.returncode == 1
    assert "docs/b.md:3 (commit " in result.stderr
    assert WORD.lower() not in result.stderr.lower()
    assert run(repo, "git", "ls-remote", "origin").stdout == ""  # Nothing was pushed.


def test_line_number_after_an_edit(repo):
    commit(repo, "a.txt", "1\n2\n3\n4\n5\n")
    assert push(repo).returncode == 0
    commit(repo, "a.txt", f"1\n2\n3\n{WORD}\n5\n")
    result = push(repo)
    assert result.returncode == 1
    assert "a.txt:4 (commit " in result.stderr


def test_commit_message_and_path(repo):
    commit(repo, "a.txt", "one\n", message=f"fix\n\nfor {WORD}")
    commit(repo, f"{WORD}.txt", "one\n")
    result = push(repo)
    assert result.returncode == 1
    assert "message, line 3" in result.stderr
    assert "1 more in a path or a ref name: not shown here" in result.stderr  # The path has the word: never printed.
    assert WORD.lower() not in result.stderr.lower()


def test_a_ref_name_and_a_path_with_a_word_are_counted_never_printed(repo):
    """The review: the hook printed `refs/heads/feature-<word>` and `clients/<word>/notes.md`. An agent that runs
    git push reads that output."""
    run(repo, "git", "checkout", "-q", "-b", f"feature-{WORD}")
    commit(repo, f"clients/{WORD}/notes.md", f"owes {WORD} 5000\n")
    result = run(repo, "git", "push", "-q", "origin", f"feature-{WORD}", check=False)
    assert result.returncode == 1
    hook = [line for line in result.stderr.splitlines() if line.startswith(("pre-push", "  "))]
    assert hook and WORD.lower() not in "\n".join(hook).lower()
    assert "3 more in a path or a ref name" in result.stderr and "grep -i -F -f" in result.stderr


@pytest.mark.parametrize("attributes", ["*.txt -diff\n", "*.txt binary\n", ""])
def test_a_binary_or_minus_diff_file_is_scanned(repo, attributes):
    """The review: a file marked -diff (or one with a NUL byte) showed as "Binary files differ" and was not read."""
    if attributes:
        commit(repo, ".gitattributes", attributes)
    (repo / "blob.dat").write_bytes(b"\x00\x01 header\n" + WORD.encode() + b" owes 5000\n")
    commit(repo, "ledger.txt", f"{WORD} owes 5000\n")
    result = push(repo)
    assert result.returncode == 1
    assert "ledger.txt:1 (commit " in result.stderr and "blob.dat:2 (commit " in result.stderr


def test_a_line_break_that_is_not_newline_does_not_hide_a_word(repo):
    (repo / "x.bin").write_bytes(b"junk\x1c" + WORD.encode() + b"\x0cmore\n")
    commit(repo, "y.txt", "clean\n")
    result = push(repo)
    assert result.returncode == 1 and "x.bin:1 (commit " in result.stderr


def test_a_word_in_another_unicode_form_matches(repo):
    commit(repo, "a.txt", "".join(chr(0xFF21 + ord(c) - ord("A")) if c.isupper() else c for c in WORD) + "\n")
    assert push(repo).returncode == 1  # Full-width letters: NFKC makes them plain.


def test_the_author_is_scanned(repo, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", f"Pat {WORD}")
    commit(repo, "a.txt", "one\n")
    result = push(repo)
    assert result.returncode == 1 and "author or committer" in result.stderr


def test_a_scan_error_stops_the_push(repo, tmp_path, monkeypatch):
    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"\xff\xfe not utf-8\n")
    monkeypatch.setenv("BOOKBOT_PRIVATE_WORDS", str(bad))
    commit(repo, "a.txt", "one\n")
    result = push(repo)
    assert result.returncode == 1 and "the privacy scan failed (UnicodeDecodeError)" in result.stderr


def test_only_outgoing_commits_are_read(repo):
    commit(repo, "a.txt", f"{WORD}\n")
    assert push(repo, "--no-verify").returncode == 0
    commit(repo, "b.txt", "clean\n")
    assert push(repo).returncode == 0


def test_a_removed_line_does_not_count(repo):
    commit(repo, "a.txt", f"{WORD}\nok\n")
    assert push(repo, "--no-verify").returncode == 0
    commit(repo, "a.txt", "ok\n")
    assert push(repo).returncode == 0


def test_annotated_tag_message(repo):
    commit(repo, "a.txt", "one\n")
    assert push(repo).returncode == 0
    run(repo, "git", "tag", "-a", "v1", "-m", f"release for {WORD}")
    result = run(repo, "git", "push", "-q", "origin", "v1", check=False)
    assert result.returncode == 1
    assert "tag " in result.stderr and "message, line 1" in result.stderr


def test_no_list_warns_and_passes(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKBOT_PRIVATE_WORDS", str(tmp_path / "missing.txt"))
    commit(repo, "a.txt", f"{WORD}\n")
    result = push(repo)
    assert result.returncode == 0
    assert "warning: no private word list" in result.stderr
