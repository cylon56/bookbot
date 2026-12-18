"""File locks, process groups and file replaces on Linux, macOS and Windows.

Each lock of bookbot (the ledger lock, the run lock, the token store) goes through acquire_lock and release_lock:

- Linux and macOS: fcntl.flock(fd, LOCK_EX | LOCK_NB), and LOCK_UN. A flock belongs to an open file, so two opens
  of the same file, also in one process, keep each other out.
- Windows: msvcrt.locking on one byte at LOCK_OFFSET (2**30), far after the text of the file. A Windows lock is
  mandatory (a read of a locked byte fails), so the lock byte is not one that the holder text at offset 0 uses:
  `holder()` still reads who holds the lock. A lock beyond the end of the file is allowed on Windows.
- Neither (a Python with no fcntl and no msvcrt): NoFileLocks, a NoPosixLocks, so code that catches that still works.

The modules are imported at the time of the lock, not when this module is imported: a test can take one away.

A process group: on Linux and macOS a new session (start_new_session) and os.killpg. On Windows a new process group
(CREATE_NEW_PROCESS_GROUP), CTRL_BREAK_EVENT to ask it to stop, then `taskkill /T /F` for the whole tree.
"""

from __future__ import annotations

import contextlib
import errno
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from bookbot import posix

LOCK_OFFSET = 2**30  # Windows: the byte that is locked. Far after any text that a lock file holds.
POLL_SECONDS = 0.05  # A blocking lock on Windows tries again after this many seconds.
# A replace on Windows fails with PermissionError while another program has the file open (Windows Defender, the
# search indexer, Fava, an editor). The waits before each new try, in seconds.
REPLACE_DELAYS = (0.025, 0.05, 0.1, 0.15, 0.2, 0.25)
CREATE_NEW_PROCESS_GROUP = 0x00000200  # subprocess.CREATE_NEW_PROCESS_GROUP, also where subprocess has none.
CREATE_NO_WINDOW = 0x08000000  # subprocess.CREATE_NO_WINDOW: a console of its own that is never shown.
CTRL_BREAK_EVENT = 1  # signal.CTRL_BREAK_EVENT.


class NoFileLocks(posix.NoPosixLocks):
    """This Python has no file locks: no fcntl (Linux, macOS) and no msvcrt (Windows)."""


class LockHeld(BlockingIOError):
    """Another process, or another open file, holds the lock."""


def _module(name: str):
    try:
        return __import__(name)
    except ImportError:
        return None


def backend() -> str | None:
    """The lock of this system: "fcntl", "msvcrt", or None."""
    if _module("fcntl") is not None:
        return "fcntl"
    if _module("msvcrt") is not None:
        return "msvcrt"
    return None


def require_locks(purpose: str = "a lock") -> str:
    """The backend. Raise NoFileLocks, with a plain message, when there is none."""
    found = backend()
    if found is None:
        raise NoFileLocks(f"{purpose} needs file locks: POSIX fcntl (Linux, macOS) or msvcrt (Windows), and this "
                          "Python has neither. Run bookbot with the Python of Linux, macOS, Windows or WSL.")
    return found


def _fd(f) -> int:
    return f if isinstance(f, int) else f.fileno()


def _windows_lock(msvcrt, fd: int, mode: int) -> None:
    """msvcrt.locking on the byte at LOCK_OFFSET. The position of the file is put back after."""
    here = os.lseek(fd, 0, os.SEEK_CUR)
    os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
    try:
        msvcrt.locking(fd, mode, 1)
    finally:
        os.lseek(fd, here, os.SEEK_SET)


def _busy(e: OSError) -> bool:
    """A Windows lock error that means "held by another": EACCES (LK_NBLCK) or EDEADLOCK (LK_LOCK)."""
    return e.errno in (errno.EACCES, getattr(errno, "EDEADLOCK", errno.EDEADLK), errno.EDEADLK)


def acquire_lock(f, purpose: str = "a lock", *, blocking: bool = False) -> None:
    """Take an exclusive lock on the open file f (a file object or a file descriptor). Not blocking: raise LockHeld
    when another holds it. Blocking: wait until it is free. NoFileLocks when this system has no file locks."""
    fd = _fd(f)
    fcntl = _module("fcntl")
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            raise LockHeld(f"{purpose} is held by another process") from None
        return
    msvcrt = _module("msvcrt")
    if msvcrt is None:
        require_locks(purpose)
    while True:
        try:
            _windows_lock(msvcrt, fd, msvcrt.LK_NBLCK)
            return
        except OSError as e:
            if not _busy(e):
                raise
            if not blocking:
                raise LockHeld(f"{purpose} is held by another process") from None
        time.sleep(POLL_SECONDS)


def release_lock(f) -> None:
    """Let the lock of acquire_lock go. A lock that is not held is no error. Closing the file lets it go too; on
    Windows the system may take a while for that, so call this first."""
    fd = _fd(f)
    fcntl = _module("fcntl")
    if fcntl is not None:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        return
    msvcrt = _module("msvcrt")
    if msvcrt is not None:
        with contextlib.suppress(OSError):
            _windows_lock(msvcrt, fd, msvcrt.LK_UNLCK)


def probe_lock(path: Path | str) -> bool | None:
    """Whether another holds the lock on the file at path: True or False, or None when it cannot be known (no file,
    no file locks). The probe takes the lock without waiting and lets it go at once; it does not create the file.
    A lock of this process on another open of the file counts as held."""
    if backend() is None:
        return None
    flags = os.O_RDWR if sys.platform == "win32" else os.O_RDONLY
    try:
        fd = os.open(path, flags)
    except PermissionError:
        if flags == os.O_RDONLY:
            return None
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return None
    except OSError:
        return None
    try:
        try:
            acquire_lock(fd, "the probe")
        except LockHeld:
            return True
        except OSError:
            return None
        release_lock(fd)
        return False
    finally:
        os.close(fd)


# Replace a file


def replace(tmp: Path | str, target: Path | str, *, system: str | None = None,
            delays: tuple[float, ...] = REPLACE_DELAYS, sleep: Callable[[float], None] = time.sleep) -> None:
    """os.replace(tmp, target). On Windows a PermissionError (another program has the target open for a moment) is
    tried again after each wait of `delays`; after the last one it raises a PermissionError that names the file.
    On Linux and macOS a PermissionError is a real one, and it is raised at once."""
    windows = (system or sys.platform) == "win32"
    for wait in (*delays, None) if windows else (None,):
        try:
            os.replace(tmp, target)
            return
        except PermissionError as e:
            if wait is None:
                if not windows:
                    raise
                raise PermissionError(e.errno, f"cannot replace {target}: another program has it open (Fava, an "
                                      "editor, a virus scanner or the search indexer). Close it and try again",
                                      str(target)) from e
            sleep(wait)


# Process groups


def group_kwargs(system: str | None = None) -> dict:
    """The Popen arguments that start a process in a group of its own, so that stop_tree can end it and its
    children. A signal of the terminal (Ctrl-C) does not reach the group."""
    if (system or sys.platform) == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP)}
    return {"start_new_session": True}


def detached_kwargs(system: str | None = None) -> dict:
    """The Popen arguments of a background process that outlives its parent: a new session, or on Windows a new
    process group with a hidden console of its own (no black window flashes up; CTRL_BREAK_EVENT can reach it)."""
    if (system or sys.platform) == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP)
                | getattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW)}
    return {"start_new_session": True}


def taskkill_command(pid: int, environ=None) -> list[str]:
    """taskkill of the tree of pid, by its full path in the system folder (not a taskkill.exe of the PATH)."""
    environ = os.environ if environ is None else environ
    system_root = environ.get("SystemRoot") or environ.get("SYSTEMROOT") or r"C:\Windows"
    return [str(Path(system_root) / "System32" / "taskkill.exe"), "/T", "/F", "/PID", str(int(pid))]


def kill_windows_tree(proc, *, system: str | None = None, run: Callable[..., object] = subprocess.run) -> None:
    """Windows: kill proc and its children at once. The git.exe of the PATH can be a small starter of the real git: a
    kill of the starter alone leaves a git that still makes its commit. Elsewhere: nothing."""
    if (system or sys.platform) == "win32":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            run(taskkill_command(proc.pid), capture_output=True, check=False, timeout=30)


def drop_pipes(proc, system: str | None = None) -> None:
    """Let the output pipes of a stopped process go, and never wait for a child of it that still holds them (a git
    hook). On Windows communicate() reads each pipe in a thread, and close() would wait for that read, so until the
    child ends: there the thread closes its pipe itself, at the end of the read."""
    if (system or sys.platform) == "win32":
        return
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            pipe.close()


def stop_windows_tree(proc, wait: float, *, run: Callable[..., object] = subprocess.run,
                      environ=None) -> None:
    """Stop proc and its children on Windows: CTRL_BREAK_EVENT to its group (a process with a console of its own, a
    Python, stops on it), up to `wait` seconds, then `taskkill /T /F` for the tree that is left. A process that has
    ended already is no error."""
    if proc.poll() is not None:
        return
    with contextlib.suppress(OSError, ValueError):  # No console to send it to: go to taskkill.
        proc.send_signal(getattr(__import__("signal"), "CTRL_BREAK_EVENT", CTRL_BREAK_EVENT))
    end = time.monotonic() + wait
    while time.monotonic() < end and proc.poll() is None:
        time.sleep(0.05)
    if proc.poll() is None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            run(taskkill_command(proc.pid, environ), capture_output=True, check=False, timeout=30)
    if proc.poll() is None:
        with contextlib.suppress(OSError):
            proc.kill()
