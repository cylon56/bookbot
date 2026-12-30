"""The upgrade of the starter pages: `dashboards.tsx` of an older bookbot becomes the one of this bookbot, in one commit
of its own, when nobody edited it. The hash in its header, or the known hash of a bundle from before the header, tells.
A file that its owner edited stays, until pages.reset."""

import base64
import lzma
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.config import load_books
from bookbot.dashboards import build, custom
from bookbot.edit import core
from bookbot.ops import OpError
from bookbot.starter import DASHBOARDS, init
from bookbot.write.lock import ledger_lock

BOOK = "books/personal"
PAGE = {"id": "travel", "name": "Travel page", "panels": [
    {"kind": "kpi_total", "title": "Trips", "accounts": ["Expenses:Travel"]}]}
VERSIONS = ("0.5.0", "0.6.0", "0.6.1")
# The dashboards.tsx of the three releases before the header, joined with a zero byte, as base64 of an xz file. The
# checkout of CI has no tag to read them from. To make it again:
# `git show TAG:bookbot/starter/dashboards/dashboards.tsx` for v0.5.0, and the same for v0.6.0 and v0.6.1.
# test_the_old_bundles_are_the_ones_of_the_releases checks them.
OLD = """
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
AARZWg==
"""


def bundles() -> dict[str, str]:
    texts = lzma.decompress(base64.b64decode(OLD)).decode("utf-8").split("\0")
    return dict(zip(VERSIONS, texts, strict=True))


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def commit_all(root: Path, message: str = "a change") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def tsx(root: Path) -> Path:
    return root / BOOK / "dashboards.tsx"


def shipped() -> str:
    return DASHBOARDS.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    """A book in git before its first commit: all of it is staged."""
    root = tmp_path_factory.mktemp("template") / "home"
    assert init(root, year=2026, household=True)["ok"]
    git(root, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("core.autocrlf", "false")):
        git(root, "config", key, value)
    git(root, "add", "-A")
    return root


@pytest.fixture
def make(template, tmp_path):
    def books(text: str) -> Path:
        """A book in git whose dashboards.tsx has this text."""
        root = tmp_path / "home"
        shutil.copytree(template, root, symlinks=True)
        write(tsx(root), text)
        commit_all(root, "start")
        assert git(root, "status", "--porcelain") == ""
        load_operations(root)
        return root

    return books


def run(name: str, root: Path, **data) -> dict:
    return ops.run(name, {"root": str(root), "dry_run": False, "commit": True, **data}, custom.PAGE_OPS)


def test_the_old_bundles_are_the_ones_of_the_releases():
    found = {build.body_hash(text): version for version, text in bundles().items()}
    assert found == custom.OLD_BUNDLES


def test_the_shipped_bundle_has_the_version_and_the_hash_of_its_body():
    from bookbot import __version__

    version, said, body = build.read_stamp(shipped())
    assert version == __version__ and said == build.body_hash(body)
    assert custom.bundle_state(shipped()) == ("current", __version__)


@pytest.mark.parametrize("version", VERSIONS)
def test_an_untouched_bundle_is_replaced_in_one_commit_with_the_custom_pages(make, version):
    root = make(bundles()[version])
    saved = ops.run("dashboards.save", {"root": str(root), "page": PAGE, "dry_run": False, "commit": True})
    assert saved["written"] and saved["slot"] is (version != "0.5.0")  # 0.5.0 has no slot: only the yaml changes.
    assert custom.bundle_state(tsx(root).read_text(encoding="utf-8")) == ("older", version)
    spec = (root / BOOK / custom.FILE_NAME).read_bytes()
    head = git(root, "rev-parse", "HEAD").strip()
    assert custom.upgrade_pages(root) == custom.Upgrade("done")
    text = tsx(root).read_text(encoding="utf-8")
    assert custom.bundle_state(text)[0] == "current" and "Travel page" in custom.embedded(text)
    assert custom.splice(text, "[]") == shipped() and (root / BOOK / custom.FILE_NAME).read_bytes() == spec
    assert git(root, "rev-list", "--count", f"{head}..HEAD").strip() == "1" and git(root, "status", "-s") == ""
    assert git(root, "show", "--name-only", "--format=", "HEAD").split() == [f"{BOOK}/dashboards.tsx"]
    assert custom.upgrade_pages(root) == custom.Upgrade("none")  # The next start has nothing to do.


@pytest.mark.parametrize("version", VERSIONS)
def test_line_ends_of_windows_are_no_edit(version):
    assert custom.bundle_state(bundles()[version].replace("\n", "\r\n")) == ("older", version)


def stamped(version: str, body: str) -> str:
    return f"// Pages.\n// bookbot-dashboards {version} sha256:{build.body_hash(body)}\n{body}"


def test_an_older_bundle_with_a_header_is_replaced_and_a_newer_one_stays(make):
    body = build.read_stamp(shipped())[2] + "// of another version\n"
    root = make(stamped("0.6.0", body))
    assert custom.upgrade_pages(root).state == "done" and tsx(root).read_text(encoding="utf-8") == shipped()
    write(tsx(root), stamped("99.0.0", body))
    commit_all(root)
    assert custom.bundle_state(stamped("99.0.0", body)) == ("newer", "99.0.0")
    assert custom.upgrade_pages(root).state == "none" and "99.0.0" in tsx(root).read_text(encoding="utf-8")


EDITS = [lambda t: t.replace("Net worth", "What we own", 1), lambda t: t + "\n// mine\n", lambda t: "",
         lambda t: t.replace("var CUSTOM_DASHBOARDS_JSON", "var OTHER"), lambda t: "export default {}",
         lambda t: t.replace("var CUSTOM_DASHBOARDS_JSON", "const CUSTOM_DASHBOARDS_JSON")]


@pytest.mark.parametrize("edit", range(len(EDITS)))
@pytest.mark.parametrize("which", ["0.6.1", "shipped"])
def test_a_bundle_that_the_owner_edited_stays(make, which, edit):
    mine = EDITS[edit](shipped() if which == "shipped" else bundles()[which])
    root = make(mine)
    head = git(root, "rev-parse", "HEAD")
    assert custom.bundle_state(mine) == ("edited", "") and custom.upgrade_pages(root).state == "edited"
    assert tsx(root).read_text(encoding="utf-8") == mine and git(root, "rev-parse", "HEAD") == head


def test_a_custom_page_is_no_edit(make):
    root = make(shipped())
    ops.run("dashboards.save", {"root": str(root), "page": PAGE, "dry_run": False, "commit": True})
    text = tsx(root).read_text(encoding="utf-8")
    assert "Travel page" in text and custom.bundle_state(text)[0] == "current"


def stays(root: Path, words: str) -> None:
    old, head = tsx(root).read_bytes(), git(root, "rev-parse", "HEAD")
    got = custom.upgrade_pages(root)
    assert got.state == "waiting" and words in got.why and str(root) not in got.why, got
    assert tsx(root).read_bytes() == old and git(root, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("how", ["new file", "changed file", "staged file"])
def test_other_changes_in_the_folder_keep_the_old_bundle(make, how):
    root = make(bundles()["0.6.1"])
    write(root / ("new.txt" if how == "new file" else "docs/decisions.md"), "x\n")
    if how == "staged file":
        git(root, "add", "-A")
    stays(root, "not saved in its history")


def test_a_ledger_lock_keeps_the_old_bundle(make):
    root = make(bundles()["0.6.1"])
    held, let_go = threading.Event(), threading.Event()

    def writer() -> None:
        with ledger_lock(root, purpose="another"):
            held.set()
            let_go.wait(30)

    thread = threading.Thread(target=writer)
    thread.start()
    held.wait(30)
    try:
        stays(root, "Another change of the books")
    finally:
        let_go.set()
        thread.join()


def test_a_check_that_fails_keeps_the_old_bundle(make):
    root = make(bundles()["0.6.1"])
    year = root / BOOK / "years/2026.beancount"
    write(year, year.read_text(encoding="utf-8") + '\n2026-01-05 * "x" ""\n  Expenses:Nope  1 USD\n  Assets:Cash\n')
    commit_all(root)
    stays(root, "did not pass")


def test_a_hook_that_refuses_and_a_folder_with_no_git_keep_the_old_bundle(make, tmp_path):
    root = make(bundles()["0.6.1"])
    hook = root / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    write(hook, "#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    stays(root, "did not pass")
    plain = tmp_path / "plain"
    assert init(plain, year=2026)["ok"]
    write(tsx(plain), bundles()["0.6.1"])
    assert custom.upgrade_pages(plain).state == "waiting"
    assert tsx(plain).read_text(encoding="utf-8") == bundles()["0.6.1"]


def test_custom_pages_that_cannot_be_read_keep_the_old_bundle(make):
    root = make(bundles()["0.6.1"])
    write(root / BOOK / custom.FILE_NAME, "pages: 3\n")
    commit_all(root)
    stays(root, "your own pages")


def test_books_that_cannot_be_read_stop_nothing(tmp_path):
    assert custom.upgrade_pages(tmp_path).state == "failed"


def test_the_help_page_says_why_the_old_pages_stay(make):
    from bookbot.fava import household_help
    from bookbot.fava.household_actions import Household

    root = make(bundles()["0.6.1"])
    write(root / "new.txt", "x\n")
    house = Household(root)
    house.upgrade = custom.upgrade_pages(root)
    text = household_help.page(household_help.gather(house, False), "n")
    assert "The pages are from an older version of bookbot." in text and "not saved in its history" in text


# pages.reset and its undo


@pytest.mark.parametrize("committed", [True, False])
def test_reset_replaces_an_edited_file_and_undo_brings_the_edits_back(make, committed):
    root = make(shipped())
    mine = shipped().replace("Net worth", "What we own")
    write(tsx(root), mine)
    if committed:
        commit_all(root)
    seen = run("pages.reset", root, dry_run=True)
    assert seen["ok"] and any("go away. Undo brings them back" in s for s in seen["sentences"])
    assert tsx(root).read_text(encoding="utf-8") == mine
    assert run("pages.reset", root)["written"] and tsx(root).read_text(encoding="utf-8") == shipped()
    assert run("pages.undo", root)["written"] and tsx(root).read_text(encoding="utf-8") == mine
    assert git(root, "status", "-s") == ""


BYTES = {"no text": b"// caf\xe9 \xff\xfe\n", "a text with U+FFFD": "// \ufffd: a sign, no damage\n".encode(),
         "line ends of Windows": b"// mine\r\nexport default {}\r\n", "a BOM": b"\xef\xbb\xbf// mine\n", "nothing": b""}


@pytest.mark.parametrize("committed", [True, False])
@pytest.mark.parametrize("what", BYTES)
def test_undo_of_a_reset_brings_back_each_byte(make, what, committed):
    root = make(shipped())
    tsx(root).write_bytes(BYTES[what])
    if committed:
        commit_all(root)
    head = git(root, "rev-parse", "HEAD").strip()
    assert custom.upgrade_pages(root).state == "edited"  # Not a problem of the books.
    seen = run("pages.reset", root, dry_run=True)
    assert seen["ok"] and any("Undo brings them back" in s for s in seen["sentences"])
    assert run("pages.reset", root)["written"] and tsx(root).read_text(encoding="utf-8") == shipped()
    assert git(root, "rev-list", "--count", f"{head}..HEAD").strip() == "1" and git(root, "status", "-s") == ""
    assert custom.pages_commit(root, core.load_ledger(load_books(root), ""))
    git(root, "gc", "-q", "--prune=now")  # What git may do on its own some weeks later.
    assert run("pages.undo", root)["written"] and tsx(root).read_bytes() == BYTES[what]
    assert git(root, "rev-list", "--count", f"{head}..HEAD").strip() == "2" and git(root, "status", "-s") == ""
    assert run("pages.undo", root)["written"] and tsx(root).read_text(encoding="utf-8") == shipped()  # Put it back.


def test_reset_brings_back_a_file_that_is_gone_and_undo_takes_it_away(make):
    root = make(shipped())
    tsx(root).unlink()
    assert run("pages.reset", root)["written"] and tsx(root).read_text(encoding="utf-8") == shipped()
    assert run("pages.undo", root)["written"] and not tsx(root).exists() and git(root, "status", "-s") == ""


def everything(root: Path) -> tuple:
    """HEAD, the index, the refs, what git says of the work tree, and the pages file."""
    return (git(root, "rev-parse", "HEAD"), git(root, "ls-files", "-s"), git(root, "for-each-ref"),
            git(root, "status", "--porcelain"), tsx(root).read_bytes())


@pytest.mark.parametrize("how", ["committed", "changed", "staged"])
@pytest.mark.parametrize("why", ["check", "hook"])
def test_a_reset_that_fails_leaves_all_as_it_was_and_the_help_page_says_so(make, monkeypatch, how, why):
    from bookbot.fava import household_help
    from bookbot.fava.household_actions import Household, Refusal, Session

    root = make(shipped())
    write(tsx(root), "mine")
    if how == "staged":
        git(root, "add", "-A")
    elif how == "committed":
        commit_all(root)
    if why == "check":
        monkeypatch.setattr(core, "check_all_now", lambda books: ["x"])
    else:
        hook = root / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        write(hook, "#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    before, house, session = everything(root), Household(root), Session("a", "b")
    seen = house.preview(session, "pages.reset", {})
    with pytest.raises(Refusal) as refusal:
        house.commit(session, seen["preview_id"])
    assert refusal.value.code == "check-failed" and everything(root) == before
    text = household_help.page(household_help.gather(house, False), "n")
    assert "could not take the place of the ones that you have" in text and refusal.value.sentence in text


@pytest.mark.parametrize("how", ["new file", "changed file", "staged file"])
@pytest.mark.parametrize("committed", [True, False])
def test_other_changes_in_the_folder_stop_a_reset(make, how, committed):
    from bookbot.fava import household_help
    from bookbot.fava.household_actions import NOT_SAVED_YET, Household, Refusal, Session

    root = make(shipped())
    write(tsx(root), "mine")
    if committed:
        commit_all(root)
    write(root / ("new.txt" if how == "new file" else "docs/decisions.md"), "x\n")
    if how == "staged file":
        git(root, "add", "docs/decisions.md")
    before = everything(root)
    for dry_run in (True, False):
        with pytest.raises(OpError, match="other changes that are not committed"):
            run("pages.reset", root, dry_run=dry_run)
    house = Household(root)
    with pytest.raises(Refusal) as refusal:
        house.preview(Session("a", "b"), "pages.reset", {})
    assert refusal.value.sentence == NOT_SAVED_YET and everything(root) == before
    assert NOT_SAVED_YET in household_help.page(household_help.gather(house, False), "n")


def test_a_reset_replaces_only_the_file_that_the_person_saw(make, monkeypatch):
    from bookbot.fava.household_actions import Household, Refusal, Session

    root = make("mine")
    house, session = Household(root), Session("a", "b")
    seen = house.preview(session, "pages.reset", {})
    write(tsx(root), "other edits, with the same words in the preview")  # HEAD is the same.
    head = git(root, "rev-parse", "HEAD")
    with pytest.raises(Refusal) as refusal:
        house.commit(session, seen["preview_id"])
    again = refusal.value.extra["preview"]
    assert refusal.value.code == "changed-since-preview" and again["sentences"] == seen["sentences"]
    assert tsx(root).read_text(encoding="utf-8").startswith("other") and git(root, "rev-parse", "HEAD") == head
    # And an editor that saves the file while the reset checks the books: the newest text stays.
    real = custom.load_spec

    def load_spec(path, folder):
        if custom.digest(tsx(root).read_bytes()) == wanted:
            write(tsx(root), "the newest")
        return real(path, folder)

    wanted = custom.digest(tsx(root).read_bytes())
    monkeypatch.setattr(custom, "load_spec", load_spec)
    with pytest.raises(OpError, match="the file changed"):
        run("pages.reset", root, before=wanted)
    assert tsx(root).read_text(encoding="utf-8") == "the newest" and git(root, "rev-parse", "HEAD") == head
    with pytest.raises(OpError, match="the file changed since the preview"):
        run("pages.reset", root, before=wanted)


def test_a_custom_page_that_changed_ends_the_preview_of_a_reset(make):
    from bookbot.fava.household_actions import Household, Refusal, Session

    root = make("mine")
    house, session = Household(root), Session("a", "b")
    first = run("pages.reset", root, dry_run=True)
    seen = house.preview(session, "pages.reset", {})
    write(root / BOOK / custom.FILE_NAME, custom.render_spec(custom.CustomDashboards(pages=[PAGE])))
    commit_all(root)
    assert run("pages.reset", root, dry_run=True)["after"] != first["after"]
    with pytest.raises(Refusal, match="changed-since-preview"):
        house.commit(session, seen["preview_id"])
    assert tsx(root).read_text(encoding="utf-8") == "mine"


def test_a_reset_with_no_way_back_is_refused(make, tmp_path):
    root = make("mine")
    with pytest.raises(OpError, match="needs commit"):
        run("pages.reset", root, commit=False)
    plain = tmp_path / "plain"
    assert init(plain, year=2026)["ok"]
    write(tsx(plain), "mine")
    with pytest.raises(OpError, match="commit is refused"):
        run("pages.reset", plain)
    assert tsx(root).read_text(encoding="utf-8") == tsx(plain).read_text(encoding="utf-8") == "mine"


def test_an_empty_file_is_repaired_and_undo_brings_it_back(make):
    root = make("")
    assert run("pages.reset", root)["written"] and tsx(root).read_text(encoding="utf-8") == shipped()
    assert run("pages.undo", root)["written"] and tsx(root).read_bytes() == b""


def test_reset_works_when_the_file_of_the_custom_pages_is_no_text(make):
    root = make(shipped() + "// mine\n")
    (root / BOOK / "custom-dashboards.yaml").write_bytes(b"version: 1\n# \xff\n")
    commit_all(root)
    out = run("pages.reset", root)
    assert out["written"] and any("could not be read" in w for w in out["warnings"])
    assert tsx(root).read_text(encoding="utf-8") == shipped()


def test_reset_keeps_the_custom_pages_and_refuses_when_nothing_would_change(make):
    root = make(shipped())
    ops.run("dashboards.save", {"root": str(root), "page": PAGE, "dry_run": False, "commit": True})
    with pytest.raises(OpError, match="has the standard pages already"):
        run("pages.reset", root)
    write(tsx(root), "broken")
    out = run("pages.reset", root)
    assert out["written"] and any("Travel page" in s for s in out["sentences"])
    assert custom.splice(tsx(root).read_text(encoding="utf-8"), "[]") == shipped()


def test_reset_puts_the_file_back_when_a_check_fails(make, monkeypatch):
    root = make("mine")
    monkeypatch.setattr(core, "check_all_now", lambda books: ["x"])
    out = run("pages.reset", root)
    assert not out["ok"] and tsx(root).read_text(encoding="utf-8") == "mine" and git(root, "status", "-s") == ""


def test_an_upgrade_that_the_owner_took_back_is_not_made_again(make):
    root = make(bundles()["0.6.1"])
    assert custom.upgrade_pages(root).state == "done"
    assert run("pages.undo", root)["written"]
    assert tsx(root).read_text(encoding="utf-8") == bundles()["0.6.1"]
    assert custom.upgrade_pages(root).state == "kept"
    assert run("pages.reset", root)["written"] and tsx(root).read_text(encoding="utf-8") == shipped()


def test_undo_of_the_pages_takes_back_nothing_else(make):
    root = make(shipped())
    for name in ("note.md", f"{BOOK}/dashboards.tsx"):  # Another file; then the pages, but not by bookbot.
        write(root / name, "x\n")
        commit_all(root, "bookbot pages.reset: a commit that only says so" if name == "note.md" else "mine")
        with pytest.raises(OpError, match="not a change of the standard pages"):
            run("pages.undo", root)


def test_a_file_that_appears_after_the_locked_recheck_is_not_replaced(make, monkeypatch):
    """The preview said that there is no file. "No file" is something to expect, not the lack of an expectation."""
    from bookbot.fava.household_actions import Household, Refusal, Session

    root = make(shipped())
    tsx(root).unlink()
    house, session = Household(root), Session("a", "b")
    head, index = git(root, "rev-parse", "HEAD"), git(root, "ls-files", "-s")
    seen = house.preview(session, "pages.reset", {})
    assert "no pages file now" in seen["sentences"][0]
    real = house._call

    def call(name, registry, data, *, dry_run):
        if not dry_run:  # The locked dry run is done.
            assert data["before"] == custom.NO_FILE
            write(tsx(root), "a new draft")
        return real(name, registry, data, dry_run=dry_run)

    monkeypatch.setattr(house, "_call", call)
    with pytest.raises(Refusal):
        house.commit(session, seen["preview_id"])
    assert tsx(root).read_text(encoding="utf-8") == "a new draft"
    assert git(root, "rev-parse", "HEAD") == head and git(root, "ls-files", "-s") == index
    assert git(root, "for-each-ref", "refs/bookbot") == ""


@pytest.mark.parametrize("there, when", [(True, "before the write"), (True, "in the checks"),
                                         (False, "before the write"), (False, "in the checks"),
                                         (False, "at the write")])
def test_what_somebody_saves_while_a_reset_runs_stays(make, monkeypatch, there, when):
    root = make("mine")
    if not there:
        tsx(root).unlink()
    before = run("pages.reset", root, dry_run=True)["before"]
    assert (before == custom.NO_FILE) is not there
    head = git(root, "rev-parse", "HEAD")
    guarded, checks, opened = custom.guarded_write, core.check_all_now, open

    def late(*args):
        write(tsx(root), "the newest")

    if when == "before the write":  # guarded_write has its copy of the old file already.
        monkeypatch.setattr(custom, "guarded_write", lambda paths, put, check: guarded(
            paths, lambda: (late(), put()), check))
    elif when == "in the checks":
        monkeypatch.setattr(core, "check_all_now", lambda books: (late(), checks(books))[1])
    else:
        monkeypatch.setattr(custom, "open", lambda path, mode: (late(), opened(path, mode))[1], raising=False)
    with pytest.raises(OpError, match="the file changed"):
        run("pages.reset", root, before=before)
    assert tsx(root).read_text(encoding="utf-8") == "the newest" and git(root, "rev-parse", "HEAD") == head
    assert git(root, "for-each-ref", "refs/bookbot") == ""


def test_an_expected_file_and_an_expected_lack_of_one_are_two_things(make):
    root = make("mine")
    with pytest.raises(OpError, match="the file changed since the preview"):
        run("pages.reset", root, before=custom.NO_FILE)
    for bad in ("", "None", "0" * 63):  # An empty text is no expectation, so it is no value either.
        with pytest.raises(OpError, match="bad input"):
            run("pages.reset", root, before=bad)
    there = run("pages.reset", root, dry_run=True)["before"]
    tsx(root).unlink()
    with pytest.raises(OpError, match="the file changed since the preview"):
        run("pages.reset", root, before=there)
    assert not tsx(root).exists() and run("pages.reset", root)["written"]  # With no expectation: as it is now.


@pytest.mark.parametrize("now", ["draft B", None])
def test_a_reset_that_would_lose_a_staged_version_is_refused(make, now):
    """Three versions: HEAD, the index and the folder. A commit of the file would drop the one of the index."""
    from bookbot.fava import household_help
    from bookbot.fava.household_actions import STAGED_DRAFT, Household, Refusal, Session

    root = make(shipped())
    write(tsx(root), "draft A")
    git(root, "add", "-A")
    if now is None:
        tsx(root).unlink()
    else:
        write(tsx(root), now)

    def state() -> tuple:
        return (git(root, "rev-parse", "HEAD"), git(root, "ls-files", "-s"), git(root, "for-each-ref"),
                git(root, "status", "--porcelain"), git(root, "show", f":{BOOK}/dashboards.tsx"))

    before, house = state(), Household(root)
    for dry_run in (True, False):
        with pytest.raises(OpError, match="staged version .* `git restore --staged"):
            run("pages.reset", root, dry_run=dry_run)
    with pytest.raises(Refusal) as refusal:
        house.preview(Session("a", "b"), "pages.reset", {})
    assert refusal.value.sentence == STAGED_DRAFT and "git restore --staged" in STAGED_DRAFT
    assert STAGED_DRAFT.split(" (")[0] in household_help.page(household_help.gather(house, False), "n")
    assert state() == before and before[-1] == "draft A"
    git(root, "restore", "--staged", f"{BOOK}/dashboards.tsx")  # What the sentence says to do.
    assert run("pages.reset", root)["written"] and run("pages.undo", root)["written"]
    assert (tsx(root).read_text(encoding="utf-8") if tsx(root).exists() else None) == now


def test_a_version_that_is_staged_after_the_check_stops_the_write(make, monkeypatch):
    root = make("mine")
    real = custom.guarded_write

    def guarded(paths, put, check):
        blob = gitblob(root, b"draft A")
        git(root, "update-index", "--cacheinfo", f"100644,{blob},{BOOK}/dashboards.tsx")
        return real(paths, put, check)

    monkeypatch.setattr(custom, "guarded_write", guarded)
    with pytest.raises(OpError, match="its staged version"):
        run("pages.reset", root)
    assert tsx(root).read_text(encoding="utf-8") == "mine"


def gitblob(root: Path, content: bytes) -> str:
    return subprocess.run(["git", "-C", str(root), "hash-object", "-w", "--stdin"], input=content, capture_output=True,
                          check=True).stdout.decode("ascii").strip()


def test_undo_believes_only_a_line_that_bookbot_wrote_for_these_pages(make):
    root = make(shipped())
    ledger = core.load_ledger(load_books(root), "")
    secret = gitblob(root, b"another file of the repo")
    kept = gitblob(root, b"the pages from before")
    git(root, "update-ref", custom.BEFORE_REF + kept, kept)
    mine, other = f'Bookbot-File: "{BOOK}/dashboards.tsx"', 'Bookbot-File: "books/shop/dashboards.tsx"'

    def says(*lines: str) -> bool:
        git(root, "commit", "-q", "--allow-empty", "-m", "bookbot pages.reset: x\n\n" + "\n".join(lines))
        return custom.pages_commit(root, ledger)

    assert says(f"Bookbot-Before: {kept}", mine, "Signed-off-by: a hook")
    assert says("Bookbot-Before: none", mine)
    for lines in ((f"Bookbot-Before: {secret}", mine),  # No ref of bookbot keeps that blob.
                  (f"Bookbot-Before: {kept}", other), ("Bookbot-Before: none", other), (f"Bookbot-Before: {kept}",),
                  ("Bookbot-Before: none",), (mine,), (f"Bookbot-Before: {kept}", 'Bookbot-File: "\\q"'), ("x",)):
        assert not says(*lines), lines
        with pytest.raises(OpError, match="not a change of the standard pages"):
            run("pages.undo", root)
    write(tsx(root), "mine")  # Also when the commit has the file in it.
    commit_all(root, f"bookbot pages.reset: x\n\nBookbot-Before: {kept}\n{other}")
    assert not custom.pages_commit(root, ledger)
    assert tsx(root).read_text(encoding="utf-8") == "mine"


def test_a_file_that_a_hook_wrote_before_it_refused_is_kept(make):
    root = make(shipped())
    write(tsx(root), "mine")
    hook = root / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    write(hook, f"#!/bin/sh\nprintf other > {BOOK}/dashboards.tsx\nexit 1\n")
    hook.chmod(0o755)
    assert not run("pages.reset", root)["ok"]
    assert tsx(root).read_text(encoding="utf-8") == "mine"
    assert [p.read_text(encoding="utf-8") for p in (root / ".ingest/kept").iterdir()] == ["other"]


def test_the_operations_of_the_pages_are_on_no_other_surface():
    assert not {"pages.reset", "pages.undo"} & set(ops._REGISTRY)
