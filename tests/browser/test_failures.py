"""What goes wrong in the middle: a stop, a commit hook, a lock, two tabs, and an import at the same time.

After each: the books are as before or completely saved, never a half. `check.all` passes. And the page says to the
person what happened, in words of its own."""

import datetime as dt
import re
import subprocess
import sys
import threading
import time

import books
import pytest

TODAY = dt.date.today()


def hook(root, text, name="pre-commit"):
    """A commit hook of the books folder (a script of sh, that Git for Windows has too)."""
    path = root / ".git/hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8", newline="\n")
    path.chmod(0o755)


class Gate:
    """A commit hook that says that the save is in its middle, and waits there."""

    def __init__(self, root, folder):
        self.here, self.go = folder / "in-the-middle", folder / "go-on"
        hook(root, f'touch "{self.here.as_posix()}"\nn=0\nwhile [ ! -e "{self.go.as_posix()}" ] && [ $n -lt 300 ]; do\n'
                   "  sleep 0.1; n=$((n + 1))\ndone")

    def wait(self):
        end = time.monotonic() + 60
        while not self.here.exists():
            assert time.monotonic() < end, "no commit began"
            time.sleep(0.02)

    def open(self):
        self.go.write_text("", encoding="utf-8", newline="\n")


def ready_to_save(page, server, payee="BLUEFINCH", category="Dining"):
    """The dialog of a line that waits, right before Save."""
    books.open_row(page, server, payee)
    box = books.dialog(page)
    books.press(box, "Category Choose a category")
    books.pick(box, category)
    books.press(box, "Look it over")
    box.get_by_role("heading", name="This will change").wait_for()
    return box


def state(root):
    return books.head(root), books.files(root)


def whole(root, before, payee="BLUEFINCH ONLINE", account="Expenses:Dining"):
    """True: the change is completely saved. False: the books are as before. Anything between fails."""
    books.checks_pass(root)
    assert books.git(root, "status", "--porcelain") == ""
    if books.head(root) == before[0]:
        assert books.files(root) == before[1]
        return False
    assert books.git(root, "rev-parse", "HEAD^").strip() == before[0]
    assert account in [p.account for p in books.newest(root, payee).postings]
    return True


def test_a_server_that_is_told_to_stop_finishes_the_save(book, serve, new_page, watch, tmp_path):
    """The computer shuts down while a save runs. (Windows has no such signal: there it is a power cut.)"""
    root = book()
    gate, before = Gate(root, tmp_path), state(root)
    server, page = serve(root), new_page()
    box = ready_to_save(page, server)
    watch.allow("net::ERR", "Failed to fetch")  # The page asks a server that goes away.
    box.get_by_role("button", name="Save", exact=True).click()
    gate.wait()
    threading.Timer(1.0, gate.open).start()  # The commit goes on for a while after the signal.
    server.stop()
    if sys.platform != "win32":
        assert whole(root, before) is True
    server.start()
    page.reload()
    books.settled(page)
    row = page.locator("tr.bb-press").first.inner_text()
    assert ("Dining" if whole(root, before) else "Not sorted yet") in row


def test_a_power_cut_in_the_middle_of_a_save_leaves_no_half(book, serve, new_page, watch, tmp_path):
    root = book()
    gate, before = Gate(root, tmp_path), state(root)
    server, page = serve(root), new_page()
    box = ready_to_save(page, server)
    watch.allow("net::ERR", "Failed to fetch")
    box.get_by_role("button", name="Save", exact=True).click()
    gate.wait()
    server.kill()
    # The page says that nobody answers, and what to do. The change is still on the screen, with no Save.
    box.get_by_text("bookbot does not answer any more. Open your books again, and look at what was saved.").wait_for()
    assert box.get_by_role("button", name="Save", exact=True).count() == 0
    gate.open()
    time.sleep(1)  # The hook was a process of its own, and it ends.
    (root / ".git/hooks/pre-commit").unlink()
    server.start()
    page.reload()
    books.settled(page)
    saved = whole(root, before)
    assert ("Dining" if saved else "Not sorted yet") in page.locator("tr.bb-press").first.inner_text()
    if not saved:  # The same change can be made again.
        box = ready_to_save(page, server)
        books.press(box, "Save")
        books.message(page, "Saved.")
        assert whole(root, before) is True


def test_a_commit_hook_that_fails(book, serve, new_page, watch):
    root = book()
    before = state(root)
    hook(root, "echo no-commit-today >&2\nexit 1")
    server, page = serve(root), new_page()
    box = ready_to_save(page, server)
    watch.allow("status of 422", "status of 403", "status of 409")
    books.press(box, "Save")
    alert = box.get_by_role("alert").filter(has_text=re.compile(r"\w"))
    alert.wait_for()
    said = alert.inner_text()
    assert "refused the save, so nothing was changed" in said
    assert "no-commit-today" not in said and str(root) not in said
    assert whole(root, before) is False
    (root / ".git/hooks/pre-commit").unlink()
    books.press(box, "Save")  # The change is still there. The person presses again.
    books.message(page, "Saved.")
    assert whole(root, before) is True


def test_a_lock_that_somebody_holds(book, serve, new_page, watch):
    from bookbot.write.lock import ledger_lock

    root = book()
    before = state(root)
    server, page = serve(root), new_page()
    box = ready_to_save(page, server)
    watch.allow("status of 409")
    with ledger_lock(root, purpose="a test"):
        books.press(box, "Save")
        box.get_by_text("Another change of the books is in progress. Try again in a moment.").wait_for(timeout=60_000)
        assert state(root) == before
    books.press(box, "Save")
    books.message(page, "Saved.")
    assert whole(root, before) is True


def test_two_tabs_change_one_line(book, serve, new_page, watch):
    """Both looked at the change of the same line. The second one that saves is told, and it changes nothing."""
    root = book()
    before = state(root)
    server = serve(root)
    first = new_page()
    second = new_page(context=first.context)
    one, two = ready_to_save(first, server), ready_to_save(second, server, category="Gifts")
    books.press(one, "Save")
    books.message(first, "Saved.")
    after = state(root)
    watch.allow("status of 409")
    books.press(two, "Save")
    two.get_by_role("alert").filter(has_text="The books changed after").wait_for()
    assert state(root) == after and whole(root, before) is True
    # A change of another line in both tabs: the newer one is shown again, and then it is saved too.
    two.page.reload()
    one, two = (ready_to_save(first, server, "ODDFELLOW", "Personal"),
                ready_to_save(second, server, "CEDAR AND KITE", "Gifts"))
    books.press(one, "Save")
    books.message(first, "Saved.")
    books.press(two, "Save")
    two.get_by_role("alert").or_(second.locator(".bb-toast")).filter(has_text=re.compile(r"\w")).first.wait_for()
    if second.locator(".bb-toast").count() == 0:
        books.press(two, "Save")
    books.message(second, "Saved.")
    assert books.waiting_count(root) == 2 and books.git(root, "status", "--porcelain") == ""
    books.checks_pass(root)


def test_a_new_bank_file_is_saved_as_a_whole_or_not_at_all(book, serve, new_page, watch):
    """The commit hook refuses the save of the bank. Then there is no new account, no name, no bank and no file."""
    root = book()
    page, server = new_page(), serve(root)
    books._file_look(page, server)
    box, before = books.dialog(page), state(root)
    hook(root, 'if grep -q "bookbot sources.add" "$1"; then exit 1; fi', "commit-msg")
    watch.allow("status of 422", "status of 403", "status of 409")
    books.press(box, "Save")
    alert = box.get_by_role("alert").filter(has_text=re.compile(r"\w"))
    alert.wait_for()
    assert re.search("nothing was (saved|changed)", alert.inner_text())
    assert state(root) == before and books.git(root, "status", "--porcelain") == ""
    assert "CreditCard-2" not in (root / books.BOOK / "accounts.beancount").read_text(encoding="utf-8")
    assert "Travel card" not in (root / books.PREFS).read_text(encoding="utf-8")
    assert "travel-card" not in (root / "sources.yaml").read_text(encoding="utf-8")
    assert not (root / "inbox/travel-card").exists()
    books.checks_pass(root)
    (root / ".git/hooks/commit-msg").unlink()
    books.press(box, "Save")  # What the person typed is still there, and the same save works now, in one commit.
    page.get_by_text("Confirm: add 2 lines").wait_for()
    assert books.git(root, "rev-parse", "HEAD^").strip() == before[0]
    assert "Travel card" in (root / books.PREFS).read_text(encoding="utf-8")
    books.checks_pass(root)


def test_a_new_bank_file_drops_no_name_that_another_tab_saved(book, serve, new_page, watch):
    root = book()
    page, server = new_page(), serve(root)
    books._file_look(page, server)
    other = new_page(context=page.context)
    books.go(other, server, "settings")
    names = books.panel(other, "Names and groups")
    names.get_by_label("Name of Checking", exact=True).fill("Holiday funds")
    names.get_by_label("Hide Checking in lists", exact=True).check()
    books.press(names, "Look it over")
    names.get_by_role("heading", name="This will change").wait_for()
    books.press(names, "Save")
    books.message(other, "Saved. Your pages use it now.")
    box, after = books.dialog(page), state(root)
    watch.allow("status of 409")
    books.press(box, "Save")
    box.get_by_role("alert").filter(has_text="The books changed after the preview, so nothing was saved.").wait_for()
    assert state(root) == after
    books.press(box, "Save")  # The person looked at the new preview.
    page.get_by_text("Confirm: add 2 lines").wait_for()
    from bookbot.dashboards import prefs

    saved = {a.account: a for a in prefs.load(root / books.PREFS, root).prefs.accounts}
    assert (saved["Assets:Bank:Checking"].name, saved["Assets:Bank:Checking"].hidden) == ("Holiday funds", True)
    assert saved["Liabilities:CreditCard-2"].name == "Travel card"
    assert books.git(root, "rev-parse", "HEAD^").strip() == after[0]
    assert books.git(root, "status", "--porcelain") == ""
    books.checks_pass(root)


@pytest.mark.parametrize("who", ["the command", "another tab"])
def test_an_import_at_the_same_time(book, serve, new_page, watch, tmp_path, who):
    """The import is in the middle of its commit when the person presses Save in the browser."""
    root = book()
    lines = len(books.entries(root))
    server, page = serve(root), new_page()
    box = ready_to_save(page, server)
    gate = Gate(root, tmp_path)
    watch.allow("status of 409", "status of 422")
    command = None
    if who == "the command":
        command = subprocess.Popen(
            [sys.executable, "-P", "-m", "bookbot", "pipeline.execute", "--root", str(root), "--only", "everyday-card",
             "--no-dry-run", "--commit"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
            errors="replace")
    else:
        other = new_page(context=page.context)
        books.go(other, server, "data_connections")
        other.get_by_role("button", name="Check now: Everyday card").click()
        books.press(other, "Confirm: add 5 lines")
    gate.wait()
    box.get_by_role("button", name="Save", exact=True).click()
    box.get_by_role("alert").filter(has_text=re.compile(r"\w")).wait_for(timeout=60_000)
    said = box.get_by_role("alert").filter(has_text=re.compile(r"\w")).inner_text()
    assert "in progress" in said or "changed after" in said, said
    gate.open()
    if command is not None:
        out = command.communicate(timeout=120)[0]
        assert command.returncode == 0, out
    else:
        other.get_by_text("The refresh is done: 5 new lines.").wait_for()
    # Each of the two is whole: the import came in, and the change of the person is saved with the next press.
    assert len(books.entries(root)) == lines + 5
    for _ in range(3):
        if page.locator(".bb-toast").count():
            break
        books.press(box, "Save")
        page.locator(".bb-toast").or_(box.get_by_role("alert").filter(has_text=re.compile(r"\w"))).first.wait_for()
    books.message(page, "Saved.")
    assert "Expenses:Dining" in [p.account for p in books.newest(root, "BLUEFINCH ONLINE").postings]
    assert len(books.entries(root)) == lines + 5 and books.git(root, "status", "--porcelain") == ""
    books.checks_pass(root)
