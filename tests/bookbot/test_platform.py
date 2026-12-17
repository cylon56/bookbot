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
