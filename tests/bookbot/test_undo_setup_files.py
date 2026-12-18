"""changes.undo in the folder of a household: a setup file of an agent program has a change that is not committed. The
undo works, and after every ending that file has the same bytes. The preview says in words what goes and comes back."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from beancount.parser import parser

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.config import load_books
from bookbot.edit import history
from bookbot.ops import OpError
from bookbot.pipeline import gitfiles
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
YEAR = "biz/ledger/2025.beancount"
SETUP = (".mcp.json", ".claude/settings.json", ".claude/settings.local.json", "opencode.json")
MINE = b'{"mine": true}\r\n'  # A CRLF: the bytes stay, not only the text.
COFFEE = '\n2025-12-12 * "Coffee" "Beans"\n  Expenses:Office  4.00 USD\n  Assets:Bank:Checking  -4.00 USD\n'


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def commit_all(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def add(repo: Path, text: str, message: str = "a change") -> None:
    write(repo / YEAR, (repo / YEAR).read_bytes() + text.encode("utf-8"))
    commit_all(repo, message)


@pytest.fixture
def repo(tmp_path):
    root = copy_repo(FIXTURE, tmp_path / "repo")
    load_operations(root)
    write(root / ".gitignore", b".ingest/\n*.picklecache\n")
    for name in SETUP:
        write(root / name, b"{}\n")
    git(root, "init", "-q")
    empty_excludes = tmp_path / "empty-excludes"
    empty_excludes.write_bytes(b"")
    git(root, "config", "user.name", "t")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "core.autocrlf", "false")
    git(root, "config", "core.excludesfile", str(empty_excludes))
    commit_all(root, "start")
    return root


def undo(repo: Path, **data) -> dict:
    return ops.run("changes.undo", {"root": str(repo), **data})


def refused(repo: Path) -> str:
    return history.undo_check(repo, load_books(repo)).refused


def dirty(repo: Path) -> None:
    for name in SETUP:
        write(repo / name, MINE)


def snapshot(repo: Path) -> tuple:
    files = {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*")
             if p.is_file() and not {".git", ".ingest"} & set(p.relative_to(repo).parts)}
    return files, git(repo, "status", "--porcelain=v1"), git(repo, "ls-files", "-s"), git(repo, "rev-parse", "HEAD")


# The four endings


def test_after_a_success_each_setup_file_has_its_bytes_and_the_commit_has_only_the_files_of_the_undone_one(repo):
    add(repo, COFFEE)
    dirty(repo)
    out = undo(repo, dry_run=False)
    assert out["ok"] and out["written"], out
    assert all((repo / name).read_bytes() == MINE for name in SETUP)
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == [YEAR]
    assert "Coffee" not in (repo / YEAR).read_text(encoding="utf-8")
    assert sorted(git(repo, "status", "--porcelain=v1").split()[1::2]) == sorted(SETUP)
    assert not history._reverting(repo)


def boom(*args, **kw):
    raise RuntimeError("the checks crashed")


def refuse(*args, **kw):
    raise OpError("the checks cannot run")


@pytest.mark.parametrize("ending", ["check", "commit", "timeout of the commit", "timeout of the revert", "crash",
                                    "an error of the checks", "index.lock"])
def test_after_a_failure_every_file_has_its_bytes(repo, monkeypatch, ending):
    """put_back ran `git reset --hard`, which throws away the change of a setup file."""
    add(repo, COFFEE)
    dirty(repo)
    before = snapshot(repo)
    real = history.git

    def slow(root, *args, timeout=120):
        if ("commit" if ending == "timeout of the commit" else "revert") in args and "--quit" not in args:
            if args[0] == "revert":  # The time is over after git changed the files.
                real(root, *args)
            raise subprocess.TimeoutExpired(["git", *args], timeout)
        return real(root, *args, timeout=timeout)

    def locked(books):
        (repo / ".git/index.lock").write_text("", encoding="utf-8")  # Taken by another program for a moment.
        return ["biz load: boom"]
    if ending == "check":
        monkeypatch.setattr(history, "check_all_now", lambda books: ["biz load: boom"])
    elif ending == "crash":
        monkeypatch.setattr(history, "check_all_now", boom)
    elif ending == "an error of the checks":
        monkeypatch.setattr(history, "check_all_now", refuse)
    elif ending == "commit":
        git(repo, "config", "user.name", "")
    elif ending == "index.lock":
        monkeypatch.setattr(history, "check_all_now", locked)
        wait = gitfiles.time.sleep

        def release(seconds):
            (repo / ".git/index.lock").unlink(missing_ok=True)
            wait(0)
        monkeypatch.setattr(gitfiles.time, "sleep", release)
    else:
        monkeypatch.setattr(history, "git", slow)
    try:
        out = undo(repo, dry_run=False)
    except (OpError, RuntimeError) as e:
        assert ending not in ("check", "commit", "index.lock"), e
        why = {"crash": "the checks crashed", "an error of the checks": "the checks cannot run"}
        assert why.get(ending, "did not end in time") in str(e)
    else:
        assert not out["ok"] and not out["written"] and out["summary"].startswith("Nothing changed")
        assert ending != "commit" or "git does not know who you are" in out["summary"]
    assert snapshot(repo) == before and not history._reverting(repo)


def test_a_commit_that_timed_out_after_it_was_made_is_a_success(repo, monkeypatch):
    add(repo, COFFEE)
    dirty(repo)
    real = history.git

    def slow(root, *args, timeout=120):
        r = real(root, *args, timeout=timeout)
        if "commit" in args:
            raise subprocess.TimeoutExpired(["git", *args], timeout)
        return r
    monkeypatch.setattr(history, "git", slow)
    assert undo(repo, dry_run=False)["written"] and all((repo / n).read_bytes() == MINE for n in SETUP)


def test_put_back_says_so_when_it_cannot(repo, monkeypatch):
    add(repo, COFFEE)

    def locked(books):
        (repo / ".git/index.lock").write_text("", encoding="utf-8")
        return ["biz load: boom"]
    monkeypatch.setattr(history, "check_all_now", locked)
    monkeypatch.setattr(gitfiles, "LOCK_WAIT", 0)
    with pytest.raises(OpError, match="could not put back the list of files for the next commit"):
        undo(repo, dry_run=False)
    assert "Coffee" in (repo / YEAR).read_text(encoding="utf-8")  # The file itself is back.


# What still stops an undo


@pytest.mark.parametrize("name", SETUP)
def test_a_staged_setup_file_and_a_removed_one(repo, name):
    add(repo, COFFEE)
    (repo / name).unlink()
    assert refused(repo) == "" and undo(repo)["ok"]
    write(repo / name, MINE)
    git(repo, "add", name)
    assert "not committed" in refused(repo) and name in refused(repo)
    write(repo / name, b"again")  # Staged, and changed after that.
    assert "not committed" in refused(repo)


@pytest.mark.parametrize("name", SETUP)
def test_a_commit_that_touched_a_setup_file_is_refused(repo, name):
    write(repo / name, MINE)
    add(repo, COFFEE)
    write(repo / name, b"{}")
    assert "not data of the books" in refused(repo) and name in refused(repo)


@pytest.mark.parametrize("name", ["books.yaml", "biz/ledger/2024.beancount", ".claude/settings.json.bak",
                                  "x/.mcp.json"])
def test_any_other_dirty_file_still_stops_an_undo(repo, name):
    write(repo / name, b"; x\n" if not (repo / name).exists() else (repo / name).read_bytes())
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "track it")
    add(repo, COFFEE)
    dirty(repo)
    write(repo / name, (repo / name).read_bytes() + b"\n")
    assert "not committed" in refused(repo) and f"({name})" in refused(repo)  # This one, and no setup file.
    with pytest.raises(OpError, match="Nothing was changed"):
        undo(repo, dry_run=False)


def test_a_commit_of_a_dashboard_page_points_to_dashboards_remove(repo):
    write(repo / "biz/custom-dashboards.yaml", b"version: 1\npages: []\n")
    write(repo / "biz/dashboards.tsx", b"// x\n")
    commit_all(repo, "bookbot dashboards.save: a page")
    assert "dashboards_remove" in refused(repo) and "not data of the books: a dashboard page (" in refused(repo)
    text = (Path(history.__file__).parents[1] / "starter/files/household/books-undo.md").read_text(encoding="utf-8")
    assert "dashboards_remove" in text


# The words


def words(out: dict) -> list[str]:
    return [p for p in out["previews"] if not p.startswith(("Undo ", "File: "))]


def test_the_preview_and_the_result_say_what_goes_back(repo):
    add(repo, COFFEE)
    assert words(undo(repo)) == ["undo: Coffee, $4.00, Dec 12"]
    assert words(undo(repo, dry_run=False)) == ["undo: Coffee, $4.00, Dec 12"]
    assert words(undo(repo)) == ["bring back: Coffee, $4.00, Dec 12"]  # Now the undo is the last change.


BANK, CARD, SAVE = "Assets:Bank:Checking", "Liabilities:Card", "Assets:Bank:Savings"


@pytest.mark.parametrize("postings, amount", [
    ("Expenses:Office 4.00 USD|Expenses:Office 1234.50 USD|" + BANK, "$1,238.50"),  # The bank side is left out.
    ("Expenses:Office 10.00 USD|Income:Design -5000.00 USD|" + BANK, "$4,990.00"),
    (BANK + "|Expenses:Office 4.00 USD", "$4.00"),
    (BANK + " -10.00 USD|Expenses:Office 1.00 USD|Expenses:Software", "$10.00"),  # The bank side is there.
    (BANK + " -500.00 USD|" + SAVE + " 500.00 USD", "$500.00"),
    (SAVE + " 100.00 USD|Expenses:Office 2.00 USD|" + BANK, "$102.00"),
    (BANK + " -3.00 USD|" + CARD + " -4.00 USD|Expenses:Office 7.00 USD", "$7.00"),
    ("Expenses:Office 5.00 USD|Equity:Owner:Draws", "$5.00"),
    ("Expenses:Office 5.00 USD|Equity:Owner:Draws -5.00 USD", "$5.00"),
    (BANK + " -502.00 USD|" + SAVE + " 500.00 USD|Expenses:Office 2.00 USD", ""),  # Two amounts: not clear.
    ("Expenses:Office 5.00 EUR|Expenses:Office 5.00 USD|" + BANK, ""),
    ("Expenses:Office 5.00 EUR @ 1.10 USD|" + BANK, ""),
    ("Assets:Broker 2 HOOL {100.00 USD}|" + BANK, ""),
    ("Expenses:Office 5.00 USD|Expenses:Software -5.00 USD|" + BANK, ""),
])
def test_the_amount_of_an_entry_is_what_the_bank_side_moved_or_nothing(postings, amount):
    text = '2025-12-12 * "Shop" ""\n' + "".join(f"  {p.replace(' ', '  ', 1)}\n" for p in postings.split("|"))
    (entry,), errors, _ = parser.parse_string(text)
    assert errors == [] and history.entry_words(entry) == ", ".join(x for x in ("Shop", amount, "Dec 12") if x)


@pytest.mark.parametrize("mask", [0o002, 0o077], ids=["umask 0002", "umask 0077"])
@pytest.mark.parametrize("ending", ["success", "check"])
def test_an_undo_keeps_the_mode_of_a_private_ledger(repo, monkeypatch, mask, ending):
    first = (repo / YEAR).read_bytes()
    add(repo, COFFEE)
    (repo / YEAR).chmod(0o640)
    last = (repo / YEAR).read_bytes()
    if ending == "check":
        monkeypatch.setattr(history, "check_all_now", lambda books: ["biz load: boom"])
    before = os.umask(mask)
    try:
        assert undo(repo, dry_run=False)["written"] is (ending == "success")
    finally:
        os.umask(before)
    assert (repo / YEAR).read_bytes() == (first if ending == "success" else last)
    assert os.name == "nt" or (repo / YEAR).stat().st_mode & 0o777 == 0o640  # Windows has no such modes.


def test_a_hook_with_a_pattern_still_finds_the_files_of_an_undo(repo, tmp_path):
    add(repo, COFFEE)
    write(repo / ".git/hooks/pre-commit", ("#!/bin/sh\necho \"${GIT_LITERAL_PATHSPECS-none} "
          f"$(git diff --cached --name-only -- '*.beancount')\" > '{(tmp_path / 'seen').as_posix()}'\n").encode())
    (repo / ".git/hooks/pre-commit").chmod(0o755)
    assert undo(repo, dry_run=False)["written"]
    assert (tmp_path / "seen").read_text(encoding="utf-8").strip() == f"none {YEAR}"


def test_more_than_three_entries_are_counted(repo):
    entry = '\n2025-12-{0:02} * "Shop {0}" ""\n  Expenses:Office  {0}.50 USD\n  Assets:Bank:Checking  -{0}.50 USD\n'
    log = '2025-12-01 custom "ingest-run" "r1"\n  kind: "ingest-run"\n  run: "r1"\n'
    write(repo / "biz/ledger/runs.beancount", log.encode())
    add(repo, "".join(entry.format(n) for n in (5, 3, 4, 2, 1)))
    assert words(undo(repo)) == ["undo: Shop 1, $1.50, Dec 1", "undo: Shop 2, $2.50, Dec 2",
                                 "undo: Shop 3, $3.50, Dec 3", "and 2 more entries"]
    add(repo, "".join(entry.format(n) for n in (6, 7, 8, 9)))
    assert words(undo(repo))[-1] == "and 1 more entry"


def test_a_changed_entry_and_other_kinds_of_entries(repo):
    add(repo, COFFEE.replace("*", "!"))
    text = (repo / YEAR).read_bytes().replace(b'! "Coffee" "Beans"\n  Expenses:Office', b'* "Coffee" "Beans"\n  '
                                                                                        b'Equity:Owner:Draws')
    write(repo / YEAR, text)
    commit_all(repo, "decided")
    assert words(undo(repo)) == ["change back: Coffee, $4.00, Dec 12 (from Equity:Owner:Draws to Expenses:Office)"]
    add(repo, '\n2025-12-13 open Expenses:Hobbies USD\n\n2025-12-14 * "" "No payee here"\n  Expenses:Hobbies  1 EUR\n'
              "  Equity:Owner:Draws\n")
    assert words(undo(repo)) == ["undo: the new account Expenses:Hobbies, Dec 13",
                                 "undo: No payee here, €1.00, Dec 14"]


def test_a_locked_period_is_refused_first(repo):
    path = repo / "biz/ledger/2024.beancount"
    write(path, path.read_bytes() + COFFEE.replace("2025", "2024").encode())
    commit_all(repo, "an old one")
    dirty(repo)
    with pytest.raises(OpError, match="would change a locked period"):
        undo(repo)


def test_a_file_with_the_signs_of_a_git_pattern_is_one_file(repo):
    names = ["biz/ledger/a[1].beancount", "biz/ledger/a1.beancount"]
    if os.name != "nt":
        names.append("biz/ledger/a*.beancount")
    for name in names:
        write(repo / name, b"; x\n")
    commit_all(repo, "files")
    write(repo / names[0], b"; y\n")
    commit_all(repo, "one")
    out = undo(repo, dry_run=False)
    assert out["written"] and out["files"] == [names[0]], json.dumps(out)
    assert git(repo, "show", "--name-only", "--format=", "-z", "HEAD").strip("\0\n") == names[0]
