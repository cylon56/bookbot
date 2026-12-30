"""changes.undo in the folder of a household: a setup file of an agent program has a change that is not committed. The
undo works, and after every ending that file has the same bytes. The preview says in words what goes and comes back."""

import json
import os
import shutil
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


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    root = copy_repo(FIXTURE, tmp_path_factory.mktemp("template") / "repo")
    write(root / ".gitignore", b".ingest/\n*.picklecache\n")
    for name in SETUP:
        write(root / name, b"{}\n")
    git(root, "init", "-q")
    git(root, "config", "user.name", "t")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "core.autocrlf", "false")
    empty_excludes = root.with_name("empty-excludes")
    empty_excludes.write_bytes(b"")
    git(root, "-c", f"core.excludesfile={empty_excludes}", "add", "-A")
    git(root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "start")
    return root


@pytest.fixture
def repo(template, tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(template, root, symlinks=True)
    load_operations(root)
    empty_excludes = tmp_path / "empty-excludes"
    empty_excludes.write_bytes(b"")
    git(root, "config", "core.excludesfile", str(empty_excludes))
    assert git(root, "status", "--porcelain") == ""  # And the index knows the files of the copy.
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


@pytest.mark.parametrize("bad", [["biz load: boom"], []])
def test_an_undo_needs_no_index_to_put_everything_back(repo, monkeypatch, bad):
    """Another program holds the index from the checks on. The undo never changed it."""
    add(repo, COFFEE)
    before = snapshot(repo)

    def locked(books):
        (repo / ".git/index.lock").write_text("", encoding="utf-8")
        return bad
    monkeypatch.setattr(history, "check_all_now", locked)
    monkeypatch.setattr(gitfiles, "LOCK_WAIT", 0)
    out = undo(repo, dry_run=False)
    (repo / ".git/index.lock").unlink()
    assert not out["ok"] and out["problems"] == (bad or [gitfiles.GIT_BUSY]) and snapshot(repo) == before


def test_put_back_says_so_when_it_cannot(repo, monkeypatch):
    add(repo, COFFEE)

    def held(tmp, path):
        raise PermissionError("another program has it open")

    def checks(books):
        monkeypatch.setattr(gitfiles.platform, "replace", held)
        return ["biz load: boom"]
    monkeypatch.setattr(history, "check_all_now", checks)
    with pytest.raises(OpError, match=f"could not put back {YEAR}: another program holds it"):
        undo(repo, dry_run=False)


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


# The commit that the caller means, the undo of an undo, and the preferences of the dashboards


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def test_expect_undoes_that_commit_or_nothing(repo):
    add(repo, COFFEE)
    mine = head(repo)
    add(repo, COFFEE.replace("Coffee", "Tea"), "another change")
    before = (head(repo), (repo / YEAR).read_bytes())
    for dry_run in (True, False):
        with pytest.raises(OpError, match="the books changed since then"):
            undo(repo, expect=mine, dry_run=dry_run)
    for bad in ("HEAD", "--all", "12", "x" * 40):
        with pytest.raises(OpError, match="is a commit hash"):
            undo(repo, expect=bad, dry_run=False)
    assert (head(repo), (repo / YEAR).read_bytes()) == before
    out = undo(repo, expect=git(repo, "rev-parse", "--short", "HEAD").strip().upper(), dry_run=False)
    assert out["ok"] and out["reverted"] == before[0]
    with pytest.raises(OpError, match="the books changed"):  # A double click: the second one does nothing.
        undo(repo, expect=before[0], dry_run=False)


def test_the_undo_of_an_undo_is_called_put_it_back(repo):
    add(repo, COFFEE, "bookbot tx.add: coffee")
    first = undo(repo, dry_run=False)
    assert first["label"] == "Undo" and first["summary"].startswith("Done: undid the commit")
    dry = undo(repo)
    assert dry["label"] == "Put it back" and "would put back what the commit" in dry["summary"]
    second = undo(repo, dry_run=False, expect=first["committed"])
    assert second["label"] == "Put it back" and "Coffee" in (repo / YEAR).read_text(encoding="utf-8")
    assert git(repo, "log", "-1", "--format=%s").strip() == "Put it back: bookbot tx.add: coffee"
    third = undo(repo, dry_run=False)  # And away again: a plain undo.
    assert third["label"] == "Undo" and "Coffee" not in (repo / YEAR).read_text(encoding="utf-8")


def test_the_preferences_next_to_a_book_can_be_undone_and_no_other_new_name(repo):
    books = load_books(repo)
    assert history.data_file(books, "biz/dashboard-prefs.yaml") == ""
    for other in ("dashboard-prefs.yaml", "biz/ledger/dashboard-prefs.yaml", "biz/Dashboard-Prefs.yaml",
                  "biz/dashboard-prefs.yml", "biz/.x/dashboard-prefs.yaml", "biz/prefs.yaml", "biz/dashboards.tsx",
                  "biz/custom-dashboards.yaml", "docs/dashboard-prefs.yaml"):
        assert history.data_file(books, other), other
    write(repo / "biz/dashboard-prefs.yaml", b"version: 1\n")
    commit_all(repo, "preferences")
    assert undo(repo, dry_run=False)["ok"] and not (repo / "biz/dashboard-prefs.yaml").exists()


# Another program commits while the undo works: `expect` holds to the end, and the commit of the other one stays


def concurrent(repo: Path, path: str = YEAR) -> tuple[str, bytes]:
    write(repo / path, (repo / path).read_bytes() + b"\n; concurrent\n" if (repo / path).exists() else b"; new\n")
    git(repo, "commit", "-q", "-m", "concurrent", "--", path)
    return head(repo), (repo / path).read_bytes()


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_commit_just_before_the_look_at_head_is_not_undone(repo, monkeypatch, dry_run):
    add(repo, COFFEE)
    mine, real, theirs = head(repo), history.undo_check, []

    def check(*a, **k):
        theirs.append(concurrent(repo))
        return real(*a, **k)

    monkeypatch.setattr(history, "undo_check", check)
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, expect=mine[:7], dry_run=dry_run)
    assert (head(repo), (repo / YEAR).read_bytes()) == theirs[0] and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("path", [YEAR, "biz/ledger/accounts.beancount"])
@pytest.mark.parametrize("when", ["unlocks", "check_all_now"])
def test_a_commit_during_the_undo_stops_it_and_stays(repo, monkeypatch, when, path):
    """After the look at HEAD, and between the revert and its commit."""
    add(repo, COFFEE)
    mine, real, theirs = head(repo), getattr(history, when), []

    def late(*a, **k):
        out = real(*a, **k)
        theirs.append(concurrent(repo, path))
        return out

    monkeypatch.setattr(history, when, late)
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, expect=mine, dry_run=False)
    assert (head(repo), (repo / path).read_bytes()) == theirs[0]
    assert git(repo, "log", "--format=%s", "-2").split("\n")[:2] == ["concurrent", "a change"]
    assert git(repo, "status", "--porcelain") == ""
    # Their commit of the year file during the checks took the text of the undo with it: nobody takes that back.
    assert ("Coffee" in (repo / YEAR).read_text(encoding="utf-8")) is (path != YEAR or when == "unlocks")


def test_a_hash_that_two_commits_start_with_is_refused(repo, monkeypatch):
    add(repo, COFFEE)
    mine, other, real = head(repo), git(repo, "rev-parse", "HEAD^").strip(), history.git

    def twins(root, *args, **kw):
        out = real(root, *args, **kw)
        if any(str(a).startswith("--disambiguate=") for a in args):
            out.stdout = f"{mine}\n{other}\n"
        return out

    monkeypatch.setattr(history, "git", twins)
    with pytest.raises(OpError, match="more than one commit starts with"):
        undo(repo, expect=mine[:4], dry_run=False)
    assert head(repo) == mine


ACCOUNTS = "biz/ledger/accounts.beancount"


def just_before(monkeypatch, word: str, act, times: int = 1) -> None:
    """Another program does something right before the undo starts `git <word>`."""
    real, left = history.git, [1] * times

    def late(root, *args, **kw):
        if args[0] == word and "--quit" not in args and left:
            left.pop()
            act()
        return real(root, *args, **kw)

    monkeypatch.setattr(history, "git", late)


def as_in_head(repo: Path, *paths: str) -> bool:
    return (git(repo, "status", "--porcelain") == "" and not history._reverting(repo)
            and all((repo / p).read_text(encoding="utf-8") == git(repo, "show", f"HEAD:{p}") for p in paths)
            and ops.run("check.all", {"root": str(repo)})["ok"])


def commit_text(repo: Path, change, path: str = YEAR) -> None:
    text = change((repo / path).read_text(encoding="utf-8"))
    write(repo / path, text.encode("utf-8"))
    git(repo, "commit", "-q", "-m", "concurrent", "--", path)


@pytest.mark.parametrize("change", [lambda t: "; a note\n" + t, lambda t: t.replace('"Coffee"', '"Coffee Shop"')],
                         ids=["a clean revert", "a conflict"])
def test_a_commit_right_before_the_revert_leaves_nothing_staged(repo, monkeypatch, change):
    """git then reverts on top of the new commit: with a deletion of its own, or with the marks of a conflict."""
    add(repo, COFFEE)
    mine = head(repo)
    just_before(monkeypatch, "revert", lambda: commit_text(repo, change))
    with pytest.raises(OpError, match="the books changed since then.*Nothing was changed"):
        undo(repo, expect=mine, dry_run=False)
    assert git(repo, "log", "-1", "--format=%s").strip() == "concurrent" and as_in_head(repo, YEAR)
    text = (repo / YEAR).read_text(encoding="utf-8")
    assert "Coffee" in text and "<<<<<<<" not in text


def test_a_file_that_another_commit_moved_is_not_reverted_at_its_new_place(repo, monkeypatch):
    add(repo, COFFEE)
    moved = "biz/ledger/moved.beancount"

    def move():
        git(repo, "mv", YEAR, moved)
        git(repo, "commit", "-q", "-m", "concurrent")

    just_before(monkeypatch, "revert", move)
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, dry_run=False)
    assert git(repo, "status", "--porcelain") == "" and not (repo / YEAR).exists()
    assert "Coffee" in (repo / moved).read_text(encoding="utf-8")


@pytest.mark.parametrize("path", [ACCOUNTS, "docs/note.md"])
def test_a_commit_right_before_the_commit_of_the_undo_stops_it(repo, monkeypatch, path):
    """The undo would go on top of a change that its checks never saw."""
    add(repo, COFFEE)
    mine, theirs = head(repo), []

    def other():
        old = (repo / path).read_bytes() if (repo / path).exists() else b""
        write(repo / path, old + b"; x\n")
        git(repo, "add", "--", path)
        git(repo, "commit", "-q", "-m", "concurrent", "--", path)
        theirs.append(head(repo))

    just_before(monkeypatch, "commit", other)
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, expect=mine, dry_run=False)
    assert head(repo) == theirs[0] and git(repo, "rev-parse", "HEAD^").strip() == mine
    assert "Coffee" in (repo / YEAR).read_text(encoding="utf-8") and as_in_head(repo, YEAR, path)


def test_a_commit_right_after_the_commit_of_the_undo_changes_nothing_of_it(repo, monkeypatch):
    add(repo, COFFEE)
    mine, real = head(repo), history.git

    def late(root, *args, **kw):
        out = real(root, *args, **kw)
        if args[0] == "commit":
            concurrent(repo, ACCOUNTS)
        return out

    monkeypatch.setattr(history, "git", late)
    out = undo(repo, expect=mine, dry_run=False)
    assert out["written"] and git(repo, "rev-parse", out["committed"], "HEAD^").split()[0] == \
        git(repo, "rev-parse", "HEAD^").strip()  # The commit of the undo, not the newest one.
    assert git(repo, "rev-parse", "HEAD~2").strip() == mine and as_in_head(repo, YEAR, ACCOUNTS)


@pytest.mark.parametrize("stop", [KeyboardInterrupt, subprocess.TimeoutExpired])
@pytest.mark.parametrize("path", [YEAR, ACCOUNTS])
def test_a_stop_of_the_commit_of_an_undo_after_another_commit(repo, monkeypatch, stop, path):
    add(repo, COFFEE)

    def end():
        concurrent(repo, path)
        raise stop() if stop is KeyboardInterrupt else stop(["git"], 1)

    just_before(monkeypatch, "commit", end)
    with pytest.raises((KeyboardInterrupt, OpError)):
        undo(repo, dry_run=False)
    assert git(repo, "log", "-1", "--format=%s").strip() == "concurrent" and as_in_head(repo, YEAR, ACCOUNTS)


def test_an_edit_that_is_not_saved_in_git_survives_a_revert_that_git_refuses(repo, monkeypatch):
    add(repo, COFFEE)
    text = (repo / YEAR).read_bytes()

    def other():
        commit_text(repo, lambda t: "; a note\n" + t)
        write(repo / YEAR, b"; typed by a person\n; a note\n" + text)

    just_before(monkeypatch, "revert", other)
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, dry_run=False)
    assert (repo / YEAR).read_bytes() == b"; typed by a person\n; a note\n" + text
    assert git(repo, "status", "--porcelain") == f" M {YEAR}\n"


def test_what_a_person_staged_during_an_undo_stays_staged(repo, monkeypatch):
    add(repo, COFFEE)

    def other():
        commit_text(repo, lambda t: "; a note\n" + t)
        write(repo / ACCOUNTS, (repo / ACCOUNTS).read_bytes() + b"; staged\n")
        git(repo, "add", "--", ACCOUNTS)

    real = history.check_all_now
    monkeypatch.setattr(history, "check_all_now", lambda books: [other(), real(books)][1])
    with pytest.raises(OpError, match=f"another program saved {YEAR} while the undo worked"):
        undo(repo, dry_run=False)
    assert git(repo, "status", "--porcelain") == f"M  {ACCOUNTS}\n"


def test_checks_that_cannot_run_after_another_commit_put_the_files_back(repo, monkeypatch):
    """The other commit ends the revert for git: that says nothing about the files."""
    add(repo, COFFEE)

    def checks(books):
        concurrent(repo, ACCOUNTS)
        raise OpError("the checks cannot run")

    monkeypatch.setattr(history, "check_all_now", checks)
    with pytest.raises(OpError, match="the checks cannot run"):
        undo(repo, dry_run=False)
    monkeypatch.undo()
    assert "Coffee" in (repo / YEAR).read_text(encoding="utf-8") and as_in_head(repo, YEAR, ACCOUNTS)


# What a person stages, saves or commits while the undo works is never lost, and never a part of the undo


OTHER = "docs/other.md"


def versions(repo: Path) -> tuple[str, str, bytes]:
    """docs/other.md in the last commit, in the index and on the disk."""
    return git(repo, "show", f"HEAD:{OTHER}"), git(repo, "show", f":{OTHER}"), (repo / OTHER).read_bytes()


def three_versions(repo: Path) -> None:
    write(repo / OTHER, b"one\n")
    git(repo, "add", OTHER)
    git(repo, "commit", "-q", "-m", "concurrent", "--", OTHER)
    write(repo / OTHER, b"two\n")
    git(repo, "add", OTHER)
    write(repo / OTHER, b"three\n")


@pytest.mark.parametrize("word", ["revert", "commit"])
def test_a_refused_undo_keeps_the_three_versions_of_another_file(repo, monkeypatch, word):
    add(repo, COFFEE)
    mine, before = head(repo), (repo / YEAR).read_bytes()
    just_before(monkeypatch, word, lambda: three_versions(repo))
    with pytest.raises(OpError, match="the books changed since then.*Nothing was changed"):
        undo(repo, expect=mine, dry_run=False)
    assert versions(repo) == ("one\n", "two\n", b"three\n") and git(repo, "status", "--porcelain") == f"MM {OTHER}\n"
    assert (repo / YEAR).read_bytes() == before and git(repo, "rev-parse", "HEAD^").strip() == mine


@pytest.mark.parametrize("text", ["normalized", "[books] Revert"])
def test_a_hook_that_rewrites_the_message_does_not_hide_another_commit_from_an_undo(repo, monkeypatch, text):
    add(repo, COFFEE)
    mine = head(repo)
    write(repo / ".git/hooks/commit-msg", f"#!/bin/sh\nprintf '{text}\\n' > \"$1\"\n".encode())
    (repo / ".git/hooks/commit-msg").chmod(0o755)
    just_before(monkeypatch, "commit", lambda: concurrent(repo, ACCOUNTS))
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, expect=mine, dry_run=False)
    assert git(repo, "rev-parse", "HEAD^").strip() == mine and as_in_head(repo, YEAR, ACCOUNTS)
    assert "Coffee" in (repo / YEAR).read_text(encoding="utf-8")
    monkeypatch.undo()
    concurrent(repo, ACCOUNTS)
    assert undo(repo, dry_run=False)["written"]  # With no other commit the hook is no problem.


@pytest.mark.parametrize("path", [YEAR, OTHER])
@pytest.mark.parametrize("word", ["revert", "commit"])
def test_what_a_person_stages_during_an_undo_is_never_in_its_commit(repo, monkeypatch, word, path):
    write(repo / OTHER, b"one\n")
    commit_all(repo, "a note")
    add(repo, COFFEE)
    mine = head(repo)

    def stage():
        write(repo / path, b"; mine\n" + (repo / path).read_bytes())
        git(repo, "add", "--", path)

    just_before(monkeypatch, word, stage)
    if path == YEAR:  # Whatever is staged now would take the undo back, or not: only its owner knows.
        with pytest.raises(OpError, match=f"another program saved {YEAR} while the undo worked"):
            undo(repo, expect=mine, dry_run=False)
        assert head(repo) == mine
    else:
        assert undo(repo, expect=mine, dry_run=False)["written"]
        assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == [YEAR]
        assert "Coffee" not in git(repo, "show", f"HEAD:{YEAR}")
    assert "; mine" not in git(repo, "show", f"HEAD:{path}")
    assert git(repo, "show", f":{path}").startswith("; mine\n") and git(repo, "status", "--porcelain") == f"M  {path}\n"
    assert (repo / path).read_bytes().startswith(b"; mine\n")


def test_a_version_that_is_only_staged_stops_an_undo(repo, monkeypatch):
    add(repo, COFFEE)
    text, mine = (repo / YEAR).read_bytes(), head(repo)

    def stage():
        write(repo / YEAR, b"; mine\n" + text)
        git(repo, "add", "--", YEAR)
        write(repo / YEAR, text)

    just_before(monkeypatch, "revert", stage)
    with pytest.raises(OpError, match=f"another program saved {YEAR}"):
        undo(repo, dry_run=False)
    assert head(repo) == mine and (repo / YEAR).read_bytes() == text
    assert git(repo, "show", f":{YEAR}").startswith("; mine\n")


@pytest.mark.parametrize("bad", [["biz load: boom"], []])
def test_a_text_that_an_editor_saves_during_the_checks_of_an_undo_stays(repo, monkeypatch, bad):
    add(repo, COFFEE)
    mine, draft = head(repo), (repo / YEAR).read_bytes() + b"; a draft\n"
    monkeypatch.setattr(history, "check_all_now", lambda books: [write(repo / YEAR, draft), bad][1])
    with pytest.raises(OpError, match=f"another program saved {YEAR} while the undo worked"):
        undo(repo, dry_run=False)
    assert head(repo) == mine and (repo / YEAR).read_bytes() == draft
    assert git(repo, "status", "--porcelain") == f" M {YEAR}\n"


def test_an_undo_during_a_change_of_the_branch_changes_neither(repo, monkeypatch):
    main = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    git(repo, "branch", "other")
    add(repo, COFFEE)
    git(repo, "branch", "-f", "other", "HEAD")
    mine = head(repo)
    just_before(monkeypatch, "commit", lambda: git(repo, "checkout", "-q", "other"))
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, dry_run=False)
    assert git(repo, "rev-parse", main, "other").split() == [mine, mine] and as_in_head(repo, YEAR)


def test_an_undo_takes_an_empty_folder_away_and_brings_it_back(repo):
    path = "biz/ledger/more/extra.beancount"
    write(repo / path, b"; x\n")
    commit_all(repo, "a file")
    assert undo(repo, dry_run=False)["written"] and not (repo / path).parent.exists()
    assert undo(repo, dry_run=False)["written"] and (repo / path).read_bytes() == b"; x\n"
    assert git(repo, "status", "--porcelain") == ""


def test_two_commits_around_the_one_of_an_undo_both_stay(repo, monkeypatch):
    """The second one comes before the undo can look at what happened."""
    add(repo, COFFEE)
    mine, real = head(repo), history.git

    def busy(root, *args, **kw):
        if args[0] != "commit":
            return real(root, *args, **kw)
        concurrent(repo, ACCOUNTS)
        out = real(root, *args, **kw)
        write(repo / OTHER, b"newer\n")
        git(repo, "add", OTHER)
        git(repo, "commit", "-q", "-m", "newer", "--", OTHER)
        return out

    monkeypatch.setattr(history, "git", busy)
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, expect=mine, dry_run=False)
    assert git(repo, "log", "--format=%s", "-3").splitlines() == ["newer", "concurrent", "a change"]
    assert sorted(git(repo, "diff", "--name-only", mine, "HEAD").split()) == [ACCOUNTS, OTHER]
    assert git(repo, "show", f"HEAD:{ACCOUNTS}").endswith("; concurrent\n") and as_in_head(repo, YEAR, ACCOUNTS, OTHER)


def test_the_next_commit_after_an_undo_has_only_its_own_file(repo, monkeypatch):
    add(repo, COFFEE)
    real = history.git

    def busy(root, *args, **kw):
        out = real(root, *args, **kw)
        if args[0] == "commit":
            write(repo / OTHER, b"a note\n")
            git(repo, "add", OTHER)
            git(repo, "commit", "-q", "-m", "note")
        return out

    monkeypatch.setattr(history, "git", busy)
    assert undo(repo, dry_run=False)["written"]
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == [OTHER] and as_in_head(repo, YEAR, OTHER)
    assert "Coffee" not in (repo / YEAR).read_text(encoding="utf-8")


# A text that an editor saves while the undo prepares and writes the files


@pytest.mark.parametrize("when", ["after git gave the old text", "before the copies", "at the replace"])
def test_a_text_that_is_saved_while_an_undo_prepares_the_files_stays(repo, monkeypatch, when):
    add(repo, COFFEE)
    mine, draft = head(repo), (repo / YEAR).read_bytes() + b"; a draft\n"
    left = [1]

    def save():
        if left:
            left.pop()
            with (repo / YEAR).open("ab") as f:  # As an editor that writes into the file itself.
                f.write(b"; a draft\n")

    if when == "after git gave the old text":
        real = gitfiles._git

        def late(root, *args, **kw):
            out = real(root, *args, **kw)
            if args[:2] == ("cat-file", "--filters") and args[2].endswith(f":{YEAR}"):
                save()
            return out
        monkeypatch.setattr(gitfiles, "_git", late)
    elif when == "before the copies":
        take = gitfiles.Saved.take
        monkeypatch.setattr(gitfiles.Saved, "take", lambda *args: [save(), take(*args)][1])
    else:
        replace = gitfiles.platform.replace
        monkeypatch.setattr(gitfiles.platform, "replace", lambda new, old, **kw: [
            save() if Path(old).name == Path(YEAR).name else None, replace(new, old, **kw)][1])
    with pytest.raises(OpError, match=f"another program saved {YEAR} while the undo worked"):
        undo(repo, expect=mine, dry_run=False)
    assert not left and (repo / YEAR).read_bytes() == draft and head(repo) == mine
    assert git(repo, "status", "--porcelain") == f" M {YEAR}\n" and "Coffee" in git(repo, "show", f":{YEAR}")


RULES = "biz/ledger/rules/old.yaml"


@pytest.mark.parametrize("where", [".git/info/exclude", ".gitignore", ""])
def test_an_undo_never_writes_over_a_local_file_that_git_ignores(repo, where):
    write(repo / RULES, b"rules: []\n")
    if where == ".gitignore":
        write(repo / where, (repo / where).read_bytes() + b"old.yaml\n")
    git(repo, "add", "-f", RULES)
    commit_all(repo, "rules")
    git(repo, "rm", "-q", RULES)
    git(repo, "commit", "-q", "-m", "no rules")
    mine = head(repo)
    if where == ".git/info/exclude":
        write(repo / where, f"{RULES}\n".encode())
    write(repo / RULES, b"# mine\nrules: []\n")
    before = snapshot(repo)
    assert RULES in refused(repo)
    for dry_run in (True, False):
        with pytest.raises(OpError, match=f"{RULES} in this folder is not what the last commit has"):
            undo(repo, expect=mine, dry_run=dry_run)
    assert snapshot(repo) == before
    (repo / RULES).unlink()
    assert undo(repo, expect=mine, dry_run=False)["written"] and (repo / RULES).read_bytes() == b"rules: []\n"


def test_a_local_file_that_comes_during_the_undo_stays(repo, monkeypatch):
    write(repo / RULES, b"rules: []\n")
    commit_all(repo, "rules")
    git(repo, "rm", "-q", RULES)
    git(repo, "commit", "-q", "-m", "no rules")
    write(repo / ".git/info/exclude", f"{RULES}\n".encode())
    mine = head(repo)
    just_before(monkeypatch, "revert", lambda: write(repo / RULES, b"# mine\n"))
    with pytest.raises(OpError, match=f"another program saved {RULES}"):
        undo(repo, dry_run=False)
    assert (repo / RULES).read_bytes() == b"# mine\n" and head(repo) == mine


def test_a_change_that_git_was_told_to_hide_stops_an_undo(repo):
    add(repo, COFFEE)
    git(repo, "update-index", "--assume-unchanged", YEAR)
    write(repo / YEAR, (repo / YEAR).read_bytes() + b"; mine\n")
    before = snapshot(repo)
    assert before[1] == ""
    with pytest.raises(OpError, match=f"{YEAR} in this folder is not what the last commit has"):
        undo(repo, dry_run=False)
    assert snapshot(repo) == before


# The label, the books of the commit, and the state of git


@pytest.mark.parametrize("text", ["normalized", "[books] Revert"])
def test_the_undo_of_an_undo_is_known_when_a_hook_writes_the_messages(repo, text):
    add(repo, COFFEE, "bookbot tx.add: coffee")
    hook = repo / ".git/hooks/commit-msg"
    write(hook, f"#!/bin/sh\nprintf '{text}\\n' > \"$1\"\n".encode())
    hook.chmod(0o755)
    first = undo(repo, expect=head(repo), dry_run=False)
    assert first["label"] == "Undo" and git(repo, "log", "-1", "--format=%B").strip() == text
    dry = undo(repo, expect=head(repo))
    assert dry["label"] == "Put it back" and "would put back what the commit" in dry["summary"]
    assert ops.run("history.list", {"root": str(repo)})["undo_label"] == "Put it back"
    second = undo(repo, expect=first["committed"], dry_run=False)
    assert second["label"] == "Put it back" and "Coffee" in (repo / YEAR).read_text(encoding="utf-8")
    assert undo(repo)["label"] == "Undo"  # Of the one that put it back.
    add(repo, "\n; more\n")
    assert undo(repo)["label"] == "Undo"  # Of a plain change.


def test_an_undo_that_does_not_happen_is_not_remembered(repo, monkeypatch):
    add(repo, COFFEE)
    hook = repo / ".git/hooks/commit-msg"
    write(hook, b"#!/bin/sh\necho normalized > \"$1\"\n")
    hook.chmod(0o755)
    just_before(monkeypatch, "commit", lambda: concurrent(repo, ACCOUNTS))
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, dry_run=False)
    assert git(repo, "for-each-ref", "refs/bookbot") == ""


def test_an_undo_whose_commit_needs_a_file_that_is_not_in_git_is_refused(repo):
    """The change took away the account; a new file, not committed, opens it again."""
    main = repo / "biz/main.beancount"
    write(main, main.read_bytes() + b'\ninclude "ledger/more*.beancount"\n')
    write(repo / "biz/ledger/more.beancount", b"2025-01-01 open Expenses:New USD\n")
    commit_all(repo, "an account")
    entry = COFFEE.replace("Expenses:Office", "Expenses:New").encode()
    write(repo / YEAR, (repo / YEAR).read_bytes() + entry)
    write(repo / "biz/ledger/more.beancount", b"")
    git(repo, "commit", "-q", "-a", "-m", "both")
    write(repo / YEAR, (repo / YEAR).read_bytes().replace(entry, b""))
    git(repo, "commit", "-q", "-a", "-m", "take the entry away")
    write(repo / "biz/ledger/more2.beancount", b"2025-01-01 open Expenses:New USD\n")
    before = snapshot(repo)
    for dry_run in (True, False):
        out = undo(repo, dry_run=dry_run)
        assert not out["ok"] and not out["written"] and "biz/ledger/more2.beancount" in out["summary"], out
        assert snapshot(repo) == before


def test_git_never_notes_the_revert_of_an_undo_in_the_repo(repo, monkeypatch):
    """Else a commit of another program at that moment would be the end of it, with its message."""
    add(repo, COFFEE)
    seen, real = [], history.git

    def look(root, *args, **kw):
        out = real(root, *args, **kw)
        if args[0] == "revert":
            seen.append(any((repo / ".git" / n).exists() for n in ("REVERT_HEAD", "MERGE_MSG", "sequencer")))
        return out

    monkeypatch.setattr(history, "git", look)
    assert undo(repo, dry_run=False)["written"] and seen and not any(seen)


# An editor that puts a new file in the place of the old one, and a branch that a person goes to


@pytest.mark.parametrize("native", [True, False], ids=["a swap of the system", "no swap"])
@pytest.mark.parametrize("when", ["the undo", "the rollback", "a removed file"])
def test_a_file_that_an_editor_puts_in_the_place_of_a_ledger_stays_after_an_undo(repo, monkeypatch, when, native):
    path = "biz/ledger/rules/new.yaml" if when == "a removed file" else YEAR
    if when == "a removed file":  # The undo takes it away.
        write(repo / path, b"rules: []\n")
        commit_all(repo, "rules")
    else:
        add(repo, COFFEE)
    if not native:
        monkeypatch.setattr(gitfiles.platform, "_rename", lambda *a: False, raising=False)
    mine, draft, left = head(repo), (repo / path).read_bytes() + b"# a draft\n", [1]
    real, checks = gitfiles.platform.replace, history.check_all_now

    def replace(new, old, **kw):
        if Path(path).name in (Path(old).name, Path(new).name) and left:
            left.pop()
            write(repo / "docs/editor.new", draft)
            os.replace(repo / "docs/editor.new", repo / path)
        return real(new, old, **kw)

    def bad(books):
        checks(books)
        monkeypatch.setattr(gitfiles.platform, "replace", replace)
        return ["biz load: boom"]

    if when == "the rollback":
        monkeypatch.setattr(history, "check_all_now", bad)
    else:
        monkeypatch.setattr(gitfiles.platform, "replace", replace)
    with pytest.raises(OpError, match=f"another program saved {path} while the undo worked"):
        undo(repo, expect=mine, dry_run=False)
    assert not left and (repo / path).read_bytes() == draft and head(repo) == mine
    assert git(repo, "status", "--porcelain") == f" M {path}\n"
    assert [p.name for p in (repo / path).parent.iterdir() if p.name.endswith((".tmp", ".old"))] == []


@pytest.mark.parametrize("name", ["check_expect", "undo_check"])
def test_an_undo_is_on_the_branch_where_it_began(repo, monkeypatch, name):
    """A person goes to another branch while the undo looks at the commit. Both are at that commit."""
    add(repo, COFFEE)
    git(repo, "branch", "other")
    git(repo, "checkout", "-q", "--detach")
    mine, before, real = head(repo), (repo / YEAR).read_bytes(), getattr(history, name)

    def busy(*args, **kw):
        out = real(*args, **kw)
        git(repo, "checkout", "-q", "other")
        return out

    monkeypatch.setattr(history, name, busy)
    with pytest.raises(OpError, match="the books changed since then"):
        undo(repo, expect=mine, dry_run=False)
    assert git(repo, "rev-parse", "other").strip() == mine and (repo / YEAR).read_bytes() == before
    assert git(repo, "status", "--porcelain") == "" and git(repo, "symbolic-ref", "HEAD").strip() == "refs/heads/other"


def test_a_commit_that_git_cannot_read_is_not_a_repo_with_no_commit(repo, tmp_path, monkeypatch):
    add(repo, COFFEE)
    real = history.git

    def broken(root, *args, **kw):
        if args[0] == "rev-list":
            return subprocess.CompletedProcess(args, 128, "", "fatal: unable to read tree\n")
        return real(root, *args, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(history, "git", broken)
        for read in (lambda: history.head_commit(repo), lambda: refused(repo), lambda: undo(repo, dry_run=False)):
            with pytest.raises(gitfiles.GitFailed, match="could not read the last commit: .*unable to read tree"):
                read()
    empty = tmp_path / "empty"
    empty.mkdir()
    assert history.head_commit(empty) == (None, 0)
    git(empty, "init", "-q")
    assert history.head_commit(empty) == (None, 0)
    (repo / ".git" / git(repo, "symbolic-ref", "HEAD").strip()).write_text("1" * 40 + "\n", encoding="utf-8",
                                                                          newline="\n")
    with pytest.raises(gitfiles.GitFailed):  # The branch names a commit that is not there.
        history.head_commit(repo)


@pytest.mark.parametrize("command", ["status", "diff-tree", "show"])
def test_an_undo_does_not_go_on_when_git_cannot_read(repo, monkeypatch, command):
    add(repo, COFFEE)
    before, real = snapshot(repo), history.git

    def broken(root, *args, **kw):
        if args[0] == command:
            return subprocess.CompletedProcess(args, 128, "", "fatal: unable to read tree\n")
        return real(root, *args, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(history, "git", broken)
        for dry_run in (True, False):
            with pytest.raises(OpError, match="unable to read tree"):
                undo(repo, dry_run=dry_run)
    assert snapshot(repo) == before
