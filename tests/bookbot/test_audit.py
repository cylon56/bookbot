"""Tests for audit.commits: the commits of the cloud runs against the commit allowlist. Temporary repos only."""

import subprocess

import pytest

from bookbot.pipeline.audit import MAX_PATHS, MAX_VIOLATIONS, audit_commits


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


def commit(root, name, files, author="cloud <cloud@example.org>", subject="x"):
    for f in files:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text(name + f)
    git(root, "add", "--", *files)
    git(root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", subject, "--author", author)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.name", "owner")
    git(tmp_path, "config", "user.email", "owner@example.org")
    return tmp_path


def allowed(path):
    return path.startswith("books/biz/staging/")


def test_unsigned_commits_are_audited_and_paths_outside_are_reported(repo):
    commit(repo, "a", ["books/biz/staging/a.csv"], subject="good")
    commit(repo, "b", ["books/biz/staging/b.csv", "books/biz/2026.beancount"], subject="bad")
    out = audit_commits(repo, allowed)
    assert out.commits == 2 and not out.ok
    assert [(v.subject, v.paths) for v in out.violations] == [("bad", ["books/biz/2026.beancount"])]


def test_authors_filter_replaces_the_signature_test(repo):
    commit(repo, "a", ["x.txt"], author="alice <alice@example.org>")
    commit(repo, "b", ["y.txt"], author="bob <bob@example.org>")
    out = audit_commits(repo, allowed, authors=["ALICE"])
    assert out.commits == 1 and out.violations[0].paths == ["x.txt"]
    assert audit_commits(repo, allowed, authors=["nobody"]).commits == 0


def test_clean_audit_and_short_lists(repo):
    commit(repo, "a", ["books/biz/staging/a.csv"])
    assert audit_commits(repo, allowed).ok
    for i in range(MAX_VIOLATIONS + 2):
        commit(repo, str(i), [f"p{i}/{j}.txt" for j in range(MAX_PATHS + 3)])
    out = audit_commits(repo, allowed)
    assert len(out.violations) == MAX_VIOLATIONS and out.more_violations == 2
    assert all(len(v.paths) == MAX_PATHS for v in out.violations)
