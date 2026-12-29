"""bookbot.platform: the file locks, the replace and the process groups on Linux, macOS and Windows.

The Windows branch runs here too, with a fake msvcrt (a module that keeps byte-range locks as Windows does: per open
file, a lock of another open fails) and fake processes. The real thing runs in the Windows job of CI.
"""

import errno
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from bookbot import platform, posix
from bookbot.write.lock import LedgerBusy, holder, ledger_lock


class FakeMsvcrt:
    """msvcrt.locking as Windows does it: a lock of bytes of a file, owned by the open file (fd) that took it. A
    lock that another fd holds fails with EACCES. It records the offset of each call."""

    LK_UNLCK, LK_LOCK, LK_NBLCK, LK_RLCK, LK_NBRLCK = 0, 1, 2, 3, 4

    def __init__(self):
        self.locks: dict[tuple, int] = {}
        self.calls: list[tuple[int, int]] = []

    def locking(self, fd, mode, nbytes):
        st = os.fstat(fd)
        offset = os.lseek(fd, 0, os.SEEK_CUR)
        self.calls.append((mode, offset))
        key = (st.st_dev, st.st_ino, offset, nbytes)
        if mode == self.LK_UNLCK:
            if self.locks.get(key) != fd:
                raise OSError(errno.EACCES, "Permission denied")
            del self.locks[key]
            return
        if key in self.locks and self.locks[key] != fd:
            raise OSError(errno.EACCES, "Permission denied")
        self.locks[key] = fd


def lock_modules(monkeypatch, **found):
    """bookbot.platform finds these lock modules (name -> module) and no other. sys.modules stays as it is: a None
    there for msvcrt breaks the import of subprocess on Windows."""
    monkeypatch.setattr(platform, "_module", lambda name: found.get(name))


@pytest.fixture
def windows_locks(monkeypatch):
    """bookbot as on Windows: no fcntl, and the fake msvcrt."""
    fake = FakeMsvcrt()
    lock_modules(monkeypatch, msvcrt=fake)
    return fake


# The lock: which backend


def test_the_backend_is_fcntl_on_posix_and_msvcrt_on_windows(windows_locks):
    assert platform.backend() == "msvcrt" and platform.require_locks() == "msvcrt"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: fcntl")
def test_the_backend_on_posix_is_fcntl():
    assert platform.backend() == "fcntl"


def test_no_file_locks_is_a_no_posix_locks_with_a_plain_message(monkeypatch, tmp_path):
    lock_modules(monkeypatch)
    assert platform.backend() is None
    with pytest.raises(posix.NoPosixLocks, match="fcntl.*msvcrt") as e:
        platform.require_locks("the ledger lock")
    assert isinstance(e.value, platform.NoFileLocks) and str(e.value).startswith("the ledger lock needs file locks")
    with open(tmp_path / "x.lock", "a+", encoding="utf-8", newline="\n") as f, pytest.raises(platform.NoFileLocks):
        platform.acquire_lock(f)
    (tmp_path / "x.lock").write_text("", encoding="utf-8")
    assert platform.probe_lock(tmp_path / "x.lock") is None


# The lock on Windows (fake msvcrt)


def test_windows_locks_one_byte_far_after_the_text_and_keeps_the_position(windows_locks, tmp_path):
    with open(tmp_path / "a.lock", "a+", encoding="utf-8", newline="\n") as f:
        f.write("pid 1")
        f.flush()
        before = os.lseek(f.fileno(), 0, os.SEEK_CUR)
        platform.acquire_lock(f)
        assert windows_locks.calls == [(FakeMsvcrt.LK_NBLCK, platform.LOCK_OFFSET)]
        assert os.lseek(f.fileno(), 0, os.SEEK_CUR) == before  # The holder text goes where it went before.
        platform.release_lock(f)
        assert windows_locks.calls[-1] == (FakeMsvcrt.LK_UNLCK, platform.LOCK_OFFSET) and not windows_locks.locks
        platform.release_lock(f)  # Not held: no error.


def test_windows_a_second_open_is_refused_and_the_probe_sees_it(windows_locks, tmp_path):
    path = tmp_path / "run.lock"
    with open(path, "a+", encoding="utf-8", newline="\n") as first, \
            open(path, "a+", encoding="utf-8", newline="\n") as second:
        platform.acquire_lock(first)
        with pytest.raises(platform.LockHeld):
            platform.acquire_lock(second, "the run lock")
        assert platform.probe_lock(path) is True
        platform.release_lock(first)
        assert platform.probe_lock(path) is False
        platform.acquire_lock(second)
        platform.release_lock(second)
    assert platform.probe_lock(tmp_path / "missing.lock") is None and not (tmp_path / "missing.lock").exists()


def test_windows_a_blocking_lock_waits_for_the_holder(windows_locks, tmp_path, monkeypatch):
    monkeypatch.setattr(platform, "POLL_SECONDS", 0.01)
    path = tmp_path / "t.lock"
    first = open(path, "a+", encoding="utf-8", newline="\n")
    second = open(path, "a+", encoding="utf-8", newline="\n")
    try:
        platform.acquire_lock(first)
        timer = threading.Timer(0.1, platform.release_lock, args=[first])
        timer.start()
        platform.acquire_lock(second, blocking=True)  # Returns once the first lets go.
        timer.join()
        assert len([c for c in windows_locks.calls if c[0] == FakeMsvcrt.LK_NBLCK]) > 2
    finally:
        first.close()
        second.close()


def test_windows_another_lock_error_is_raised_as_it_is(windows_locks, tmp_path, monkeypatch):
    def broken(fd, mode, n):
        raise OSError(errno.EBADF, "Bad file descriptor")

    monkeypatch.setattr(windows_locks, "locking", broken)
    with open(tmp_path / "b.lock", "a+", encoding="utf-8", newline="\n") as f, pytest.raises(OSError) as e:
        platform.acquire_lock(f)
    assert not isinstance(e.value, platform.LockHeld) and e.value.errno == errno.EBADF


def test_windows_the_ledger_lock_writes_a_holder_that_a_reader_can_read(windows_locks, tmp_path):
    """Windows locks are mandatory: a read of a locked byte fails. The lock byte is far after the holder text, so
    holder() still says who holds the lock, and a second writer is refused."""
    path = tmp_path / ".ingest" / "ledger.lock"
    with ledger_lock(tmp_path, purpose="nightly import"):
        assert "nightly import" in holder(path)
        assert (tmp_path / ".ingest" / ".gitignore").read_text(encoding="utf-8") == "*\n"
        with open(path, "a+", encoding="utf-8", newline="\n") as other, pytest.raises(platform.LockHeld):
            platform.acquire_lock(other)
        errors = []
        thread = threading.Thread(target=lambda: _try_ledger_lock(tmp_path, errors))
        thread.start()
        thread.join()
        assert errors == ["busy"]
    assert not windows_locks.locks  # Let go before the close.
    with ledger_lock(tmp_path):
        pass


def _try_ledger_lock(root, errors):
    try:
        with ledger_lock(root, wait=0):
            errors.append("got it")
    except LedgerBusy:
        errors.append("busy")


def _repo_with_mcp(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "books.yaml").write_text("owner: {name: O, email: o@example.com}\nmcp:\n  token_prefix: bbt\n"
                                     "  tokens_file: config/mcp-tokens.yaml\n  audit_db: .ingest/mcp.db\n"
                                     "books: {}\n", encoding="utf-8")
    return root


def test_windows_the_token_store_locks_a_file_in_the_run_state_folder(windows_locks, tmp_path):
    """A folder cannot be locked on Windows: the store locks .ingest/tokens.lock of its repo, which is not in git."""
    from bookbot import config
    from bookbot.mcp import auth

    root = _repo_with_mcp(tmp_path / "books")
    s = auth.settings_from_config(config.load_books(root))
    auth.mint(s, "laptop")
    assert (root / ".ingest" / "tokens.lock").exists()
    assert (root / ".ingest" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert sorted(p.name for p in (root / "config").iterdir()) == ["mcp-tokens.yaml"]  # Nothing new in git.
    assert not windows_locks.locks and any(c[1] == platform.LOCK_OFFSET for c in windows_locks.calls)


def test_the_lock_file_of_the_token_store(tmp_path):
    from bookbot import config
    from bookbot.mcp import auth

    root = _repo_with_mcp(tmp_path / "books")
    (root / ".git").mkdir()
    s = auth.settings_from_config(config.load_books(root))
    assert auth.lock_file(s) == root / ".ingest" / auth.TOKENS_LOCK
    other = _repo_with_mcp(tmp_path / "other")
    (other / "books.yaml").write_text((other / "books.yaml").read_text(encoding="utf-8")
                                      + "names: {lock_dir: .state}\n", encoding="utf-8")
    assert auth.lock_file(auth.settings_from_config(config.load_books(other))) == other / ".state" / auth.TOKENS_LOCK
    alone = auth.McpSettings(prefix="t", tokens_path=tmp_path / "x" / "t.yaml", audit_db=tmp_path / "a.db", owner="o")
    assert auth.lock_file(alone) == tmp_path / "x" / auth.SIDE_LOCK
    assert auth.lock_file(s, tmp_path / "y" / "t.yaml") == tmp_path / "y" / auth.SIDE_LOCK


# The replace


def test_replace_on_windows_tries_again_while_another_program_holds_the_file(tmp_path, monkeypatch):
    tries, waits = [], []
    real = os.replace

    def busy_twice(src, dst):
        tries.append(dst)
        if len(tries) <= 2:
            raise PermissionError(errno.EACCES, "The process cannot access the file")
        real(src, dst)

    monkeypatch.setattr(os, "replace", busy_twice)
    (tmp_path / "new").write_text("x", encoding="utf-8")
    platform.replace(tmp_path / "new", tmp_path / "target", system="win32", sleep=waits.append)
    assert (tmp_path / "target").read_text(encoding="utf-8") == "x" and waits == list(platform.REPLACE_DELAYS[:2])


def test_replace_on_windows_names_the_file_after_the_last_try(tmp_path, monkeypatch):
    def always(src, dst):
        raise PermissionError(errno.EACCES, "The process cannot access the file")

    monkeypatch.setattr(os, "replace", always)
    waits = []
    with pytest.raises(PermissionError, match="another program has it open") as e:
        platform.replace(tmp_path / "a", tmp_path / "books.json", system="win32", sleep=waits.append)
    assert "books.json" in str(e.value) and waits == list(platform.REPLACE_DELAYS)
    assert sum(platform.REPLACE_DELAYS) < 1  # Bounded: well under a second in all.


def test_replace_on_posix_raises_a_permission_error_at_once(tmp_path, monkeypatch):
    def denied(src, dst):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(os, "replace", denied)
    waits = []
    with pytest.raises(PermissionError, match="denied"):
        platform.replace(tmp_path / "a", tmp_path / "b", system="linux", sleep=waits.append)
    assert waits == []


@pytest.mark.parametrize("native", [True, False])
def test_a_replace_with_no_loss_keeps_what_was_there(tmp_path, monkeypatch, native):
    if not native:
        monkeypatch.setattr(platform, "_rename", lambda *a: False)
    new, target = tmp_path / "new", tmp_path / "target"
    new.write_bytes(b"new")
    target.write_bytes(b"old")
    platform.replace(platform.NoLoss(new), target)
    assert (new.read_bytes(), target.read_bytes()) == (b"old", b"new")
    with pytest.raises(FileExistsError):
        platform.replace(platform.NoLoss(new, fresh=True), target)
    assert (new.read_bytes(), target.read_bytes()) == (b"old", b"new")
    target.unlink()
    with pytest.raises(FileNotFoundError):
        platform.replace(platform.NoLoss(new), target)
    platform.replace(platform.NoLoss(new, fresh=True), target)
    assert target.read_bytes() == b"old" and [p.name for p in tmp_path.iterdir()] == ["target"]


def test_a_file_that_comes_while_two_files_change_places_stays(tmp_path, monkeypatch):
    """With no call of the system for it, the name is free for a moment."""
    new, target, create = tmp_path / "new", tmp_path / "target", platform.create
    new.write_bytes(b"new")
    target.write_bytes(b"old")
    monkeypatch.setattr(platform, "_rename", lambda *a: False)
    monkeypatch.setattr(platform, "create", lambda one, two: [target.write_bytes(b"theirs"), create(one, two)][1])
    with pytest.raises(FileExistsError):
        platform.replace(platform.NoLoss(new), target)
    assert (new.read_bytes(), target.read_bytes()) == (b"old", b"theirs") and len(list(tmp_path.iterdir())) == 2

    def full(one, two):
        if one == new:
            raise PermissionError(errno.EACCES, "in use")
        create(one, two)

    monkeypatch.setattr(platform, "create", full)
    with pytest.raises(PermissionError):
        platform.replace(platform.NoLoss(new), target)
    assert (new.read_bytes(), target.read_bytes()) == (b"old", b"theirs") and len(list(tmp_path.iterdir())) == 2


def windows_rename(monkeypatch, busy):
    """os.rename as on Windows: it never takes the place of a file. busy(number of the call, source): another program
    has the file open. The calls that were made, as (source, target)."""
    calls, real = [], os.rename

    def rename(src, dst):
        calls.append((Path(src).name, Path(dst).name))
        if busy(len(calls), Path(src)):
            raise PermissionError(errno.EACCES, "being used by another process", str(src))
        if os.path.lexists(dst):
            raise FileExistsError(errno.EEXIST, "exists", str(dst))
        real(src, dst)

    monkeypatch.setattr(os, "rename", rename)
    return calls


@pytest.fixture
def pair(tmp_path):
    new, target = tmp_path / ".a.tmp", tmp_path / "a"
    new.write_bytes(b"new")
    target.write_bytes(b"old")
    return new, target


def held(pair) -> tuple:
    """The bytes of the two files, and how many files there are."""
    return (*(p.read_bytes() if p.exists() else None for p in pair), len(list(pair[0].parent.iterdir())))


@pytest.mark.parametrize("tries", [1, 2, len(platform.REPLACE_DELAYS)])
@pytest.mark.parametrize("first", [1, 2, 3])
def test_a_swap_on_windows_tries_each_of_its_steps_again(pair, monkeypatch, first, tries):
    """first: the step that finds the file open. The steps before it are not done a second time."""
    calls, waits = windows_rename(monkeypatch, lambda n, _: first <= n < first + tries), []
    platform.replace(platform.NoLoss(pair[0]), pair[1], system="win32", sleep=waits.append)
    assert held(pair) == (b"old", b"new", 2) and waits == list(platform.REPLACE_DELAYS[:tries])
    assert len(calls) == 3 + tries and len(set(calls)) == 3


def test_a_swap_on_windows_that_cannot_be_done_leaves_all_as_it_was(pair, monkeypatch):
    """The new file is open for long, and the old one for a moment when it goes back."""
    left = [1, 1]
    calls = windows_rename(monkeypatch, lambda n, src: src == pair[0] or src != pair[1] and left and left.pop())
    with pytest.raises(PermissionError, match="another program has it open"):
        platform.replace(platform.NoLoss(pair[0]), pair[1], system="win32", sleep=lambda s: None)
    assert held(pair) == (b"new", b"old", 2) and not left and calls[-1][1] == "a"


@pytest.mark.parametrize("step", ["the last one", "the way back"])
def test_a_file_that_was_moved_aside_and_cannot_be_renamed_is_copied(pair, monkeypatch, step):
    windows_rename(monkeypatch, lambda n, src: src.name.startswith(".a.tmp.")
                   or step == "the way back" and src == pair[0])
    if step == "the last one":
        platform.replace(platform.NoLoss(pair[0]), pair[1], system="win32", sleep=lambda s: None)
        assert held(pair) == (b"old", b"new", 2)
    else:
        with pytest.raises(PermissionError):
            platform.replace(platform.NoLoss(pair[0]), pair[1], system="win32", sleep=lambda s: None)
        assert held(pair) == (b"new", b"old", 2)


def test_a_file_that_can_be_neither_renamed_nor_copied_is_named(pair, monkeypatch):
    windows_rename(monkeypatch, lambda n, src: src.name.startswith(".a.tmp."))

    def no_copy(old, new):
        raise PermissionError(errno.EACCES, "in use")

    monkeypatch.setattr(platform, "_copy", no_copy)
    with pytest.raises(OSError, match=r"holds .*\.a\.tmp\.[0-9a-f]{8}, and it has the text") as e:
        platform.replace(platform.NoLoss(pair[0]), pair[1], system="win32", sleep=lambda s: None)
    aside = next(p for p in pair[0].parent.iterdir() if p not in pair)
    assert str(aside) in str(e.value) and aside.read_bytes() == b"old" and pair[1].read_bytes() == b"new"


@pytest.mark.parametrize("first, want", [(1, (b"new", b"old", 2)), (2, (b"new", b"old", 2)), (3, (b"old", b"new", 2))])
def test_a_stop_in_a_swap_leaves_no_step_half_done(pair, monkeypatch, first, want):
    windows_rename(monkeypatch, lambda n, _: n == first)

    def stop(seconds):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        platform.replace(platform.NoLoss(pair[0]), pair[1], system="win32", sleep=stop)
    assert held(pair) == want


def test_a_file_that_comes_before_the_old_one_goes_back_stays(pair, monkeypatch):
    """The new file cannot be renamed, and in that time somebody saves the file."""
    def busy(n, src):
        if src == pair[0]:
            pair[1].write_bytes(b"theirs")
        return src == pair[0]

    windows_rename(monkeypatch, busy)
    with pytest.raises(FileExistsError):
        platform.replace(platform.NoLoss(pair[0]), pair[1], system="win32", delays=())
    assert held(pair) == (b"old", b"theirs", 2)


def test_each_part_of_a_replace_takes_the_system_that_it_is_given(pair, monkeypatch):
    calls = windows_rename(monkeypatch, lambda n, _: False)
    platform.swap(*pair, system="win32")
    assert held(pair) == (b"old", b"new", 2) and len(calls) == 3
    with pytest.raises(FileExistsError):
        platform.create(*pair, system="win32")
    pair[1].unlink()
    platform.replace(platform.NoLoss(pair[0], fresh=True), pair[1], system="win32")
    assert held(pair) == (None, b"old", 1) and len(calls) == 5
    assert platform._rename(pair[1], pair[0], 1, 4, "win32") is False


def test_the_writers_of_bookbot_replace_through_the_retry(tmp_path, monkeypatch):
    from bookbot.generated import replace_file

    calls = []
    real = platform.replace
    monkeypatch.setattr(platform, "replace", lambda tmp, path, **kw: (calls.append(Path(path).name), real(tmp, path)))
    replace_file(tmp_path / "out.json", "{}\n")
    assert calls == ["out.json"] and (tmp_path / "out.json").read_text(encoding="utf-8") == "{}\n"


# Process groups


def test_group_arguments_by_system():
    assert platform.group_kwargs("linux") == {"start_new_session": True}
    assert platform.group_kwargs("win32") == {"creationflags": 0x200}
    assert platform.detached_kwargs("darwin") == {"start_new_session": True}
    assert platform.detached_kwargs("win32") == {"creationflags": 0x200 | 0x08000000}  # No window flashes up.


def test_taskkill_is_called_by_its_full_path_for_the_tree():
    cmd = platform.taskkill_command(4321, {"SystemRoot": r"C:\Windows"})
    assert cmd[0].endswith("taskkill.exe") and "System32" in cmd[0] and cmd[1:] == ["/T", "/F", "/PID", "4321"]


class FakeProc:
    """A process that ends after `stops_after` polls once it got a signal, or never."""

    def __init__(self, pid=4321, stops_on_break=False, gone=False):
        self.pid, self.stops_on_break = pid, stops_on_break
        self.signals, self.killed, self.returncode = [], False, (0 if gone else None)

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.signals.append(sig)
        if self.stops_on_break:
            self.returncode = 1

    def kill(self):
        self.killed = True
        self.returncode = -9


def test_windows_tree_stop_sends_ctrl_break_and_kills_the_tree_that_is_left():
    runs = []
    proc = FakeProc()

    def taskkill(cmd, **kw):
        runs.append(cmd)
        proc.returncode = 1

    platform.stop_windows_tree(proc, 0.05, run=taskkill, environ={"SystemRoot": r"C:\Windows"})
    assert proc.signals == [platform.CTRL_BREAK_EVENT]  # 1: signal.CTRL_BREAK_EVENT on Windows.
    assert runs and runs[0][-1] == "4321" and not proc.killed


def test_windows_tree_stop_needs_no_taskkill_when_ctrl_break_works_or_the_process_is_gone():
    runs = []
    polite = FakeProc(stops_on_break=True)
    platform.stop_windows_tree(polite, 5, run=lambda cmd, **kw: runs.append(cmd))
    gone = FakeProc(gone=True)
    platform.stop_windows_tree(gone, 5, run=lambda cmd, **kw: runs.append(cmd))
    assert runs == [] and gone.signals == []


def test_windows_tree_stop_survives_a_missing_console_and_a_failing_taskkill():
    proc = FakeProc()

    def no_console(sig):
        raise OSError("no console")

    def no_taskkill(cmd, **kw):
        raise FileNotFoundError("taskkill.exe")

    proc.send_signal = no_console
    platform.stop_windows_tree(proc, 0.01, run=no_taskkill)
    assert proc.killed  # The last resort: TerminateProcess of the first process.


def test_stop_group_on_windows_goes_through_the_tree_stop(monkeypatch):
    from bookbot.pipeline import proc as procmod

    seen = []
    monkeypatch.setattr(procmod.sys, "platform", "win32")
    monkeypatch.setattr(procmod.platform, "stop_windows_tree", lambda p, wait: seen.append(wait))
    p = subprocess.Popen([sys.executable, "-c", "pass"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    procmod.stop_group(p, wait=3)
    assert seen == [3] and p.returncode == 0


# The copy when no link can be made (Windows with no Developer Mode)


@pytest.mark.skipif(sys.platform == "win32", reason="a symlink needs a privilege on Windows")
def test_the_overlay_copies_when_no_link_can_be_made_and_follows_no_nested_link(tmp_path, monkeypatch):
    from bookbot.write import overlay

    root = tmp_path / "repo"
    (root / "book").mkdir(parents=True)
    (root / "book" / "main.beancount").write_text("; main\n", encoding="utf-8")
    shared = tmp_path / "shared"
    (shared / "inner").mkdir(parents=True)
    (shared / "a.beancount").write_text("; a\n", encoding="utf-8")
    (shared / "inner" / "b.beancount").write_text("; b\n", encoding="utf-8")
    (shared / "inner" / "loop").symlink_to(shared, target_is_directory=True)  # A link inside: a loop, left out.
    (shared / "inner" / "c.beancount").symlink_to(shared / "a.beancount")  # A link to a file: its content.
    (shared / "gone").symlink_to(tmp_path / "missing")  # A broken link.
    (shared / "x.picklecache").write_text("cache", encoding="utf-8")
    (root / "linked").symlink_to(shared, target_is_directory=True)
    (root / "dangling.beancount").symlink_to(tmp_path / "nowhere")

    def no_links(*a, **kw):
        raise OSError("A required privilege is not held by the client")

    monkeypatch.setattr(overlay.os, "symlink", no_links)
    with overlay.overlay(root, {root / "book" / "main.beancount": "; changed\n"}) as tmp:
        assert (tmp / "book" / "main.beancount").read_text(encoding="utf-8") == "; changed\n"
        assert (tmp / "linked" / "a.beancount").read_text(encoding="utf-8") == "; a\n"
        assert (tmp / "linked" / "inner" / "c.beancount").read_text(encoding="utf-8") == "; a\n"
        assert (tmp / "linked" / "inner" / "loop" / "inner" / "b.beancount").exists() is False
        assert not any(p.is_symlink() for p in tmp.rglob("*"))
        assert not (tmp / "linked" / "gone").exists() and not (tmp / "linked" / "x.picklecache").exists()
        assert not (tmp / "dangling.beancount").exists()
    assert (root / "book" / "main.beancount").read_text(encoding="utf-8") == "; main\n"


# Node and esbuild on Windows


def test_find_npx_on_windows_looks_in_nvm_windows_and_the_node_installer(tmp_path, monkeypatch):
    from bookbot.dashboards import build

    monkeypatch.setattr(build.shutil, "which", lambda name: None)
    nvm = tmp_path / "AppData" / "Roaming" / "nvm"
    for version in ("v9.11.2", "v22.10.0", "v22.9.0"):
        (nvm / version).mkdir(parents=True)
        (nvm / version / "npx.cmd").write_text("", encoding="utf-8")
    env = {"APPDATA": str(tmp_path / "AppData" / "Roaming")}
    assert build.find_npx("win32", env) == str(nvm / "v22.10.0" / "npx.cmd")
    (tmp_path / "active").mkdir()
    (tmp_path / "active" / "npx.cmd").write_text("", encoding="utf-8")
    assert build.find_npx("win32", {**env, "NVM_SYMLINK": str(tmp_path / "active")}) == str(
        tmp_path / "active" / "npx.cmd")
    (tmp_path / "pf" / "nodejs").mkdir(parents=True)
    (tmp_path / "pf" / "nodejs" / "npx.cmd").write_text("", encoding="utf-8")
    assert build.find_npx("win32", {"ProgramFiles": str(tmp_path / "pf")}) == str(tmp_path / "pf" / "nodejs" / "npx.cmd")
    assert build.find_npx("win32", {}) is None
    assert build.node_names("win32") == ("node.exe", "npx.cmd") and build.node_names("linux") == ("node", "npx")


def test_bookbot_esbuild_finds_esbuild_exe_on_windows(tmp_path, monkeypatch):
    from bookbot.dashboards import build

    (tmp_path / "esbuild.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(build.sys, "platform", "win32")
    monkeypatch.setenv(build.ESBUILD_ENV, str(tmp_path / "esbuild"))
    assert build.esbuild_command() == [str(tmp_path / "esbuild.exe")]
    monkeypatch.setenv(build.ESBUILD_ENV, str(tmp_path))
    assert build.esbuild_command() == [str(tmp_path / "esbuild.exe")]
    monkeypatch.setattr(build.sys, "platform", "linux")
    monkeypatch.setenv(build.ESBUILD_ENV, str(tmp_path / "esbuild"))
    assert build.esbuild_command() == [str(tmp_path / "esbuild")]  # Elsewhere: as given.


# A program that nobody looks at opens no window


def test_a_headless_program_opens_no_window_on_windows():
    no_window, group = 0x08000000, 0x200
    assert platform.headless_kwargs("win32", console=False) == {"creationflags": no_window}
    assert platform.headless_kwargs("win32", console=False, group=True) == {"creationflags": no_window | group}
    # A process with a console shares it with the child: no window opens, and git can ask for a passphrase there.
    assert platform.headless_kwargs("win32", console=True) == {}
    assert platform.headless_kwargs("win32", console=True, group=True) == platform.group_kwargs("win32")
    assert platform.headless_kwargs("linux", console=False) == {} == platform.headless_kwargs("darwin", console=False)
    assert platform.headless_kwargs("linux", group=True) == {"start_new_session": True}


def test_a_group_on_windows_keeps_its_value():
    assert platform.group_kwargs("win32") == {"creationflags": 0x200}


CONSOLE = """
import pathlib, sys
sys.path.insert(0, sys.argv[1])
from bookbot import platform
pathlib.Path(sys.argv[2]).write_text(str(platform.has_console()), encoding="utf-8")
"""


def test_whether_there_is_a_console(tmp_path):
    """On Windows, in real processes. The python.exe of a virtual environment is a small starter: it starts the real
    Python, and when it has no console itself, Windows gives that one a new console. So a program with no console is
    the real python.exe, started detached, or a pythonw.exe (what `bookbot open` starts)."""
    assert platform.has_console("linux") and platform.has_console("darwin")
    if sys.platform != "win32":
        assert platform.has_console("win32") is False  # No kernel32 to ask: then no window either.
        return
    real, quiet = Path(sys._base_executable), Path(sys.executable).with_name("pythonw.exe")
    assert real.name.lower() == "python.exe" and quiet.is_file()
    package = str(Path(platform.__file__).resolve().parents[1])
    for n, (python, flags, wanted) in enumerate(((real, subprocess.DETACHED_PROCESS, "False"), (quiet, 0, "False"),
                                                 (real, subprocess.CREATE_NO_WINDOW, "True"))):
        out = tmp_path / f"{n}.txt"  # A file: a program with no console may have no standard output.
        subprocess.run([str(python), "-c", CONSOLE, package, str(out)], stdin=subprocess.DEVNULL, timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, creationflags=flags)
        assert out.read_text(encoding="utf-8") == wanted, (python.name, flags)
