"""One lock for the ledger. Every writer of the repo takes it: a pipeline run, a server, a command that books lines.

The lock is an exclusive file lock on ROOT/<lock_dir>/<lock_file>, where ROOT is the repo root that the caller passes:
a flock on Linux and macOS, a lock of one byte far after the text on Windows (bookbot.platform). The names are in
books.yaml `names`. The default is .ingest/ledger.lock. The holder writes its pid, its purpose and its start time into
the file, so a writer that finds the lock busy can say who holds it.

- The lock is re-entrant in one thread: a nested ledger_lock() on the same path does not wait. A second thread of
  the same process waits as another process does (a file lock does not keep two threads of one process apart, so a
  thread lock stands in front of it).
- A parent that holds the lock and starts a child sets HELD_ENV=1 in the environment of the child. The child does
  not lock again (it would wait for its own parent). A repo that used another name for this variable lists it in
  books.yaml `names.held_env_legacy`: a reader honors each listed name, and a holder sets each one for its
  children (held_names), so a process that runs older code still works.
"""

import contextlib
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from bookbot import platform
from bookbot.config import names_of
from bookbot.generated import ignored_folder

HELD_ENV = "BOOKBOT_LEDGER_LOCK_HELD"  # 1: a parent process holds the lock for this process.
GENERIC_HELD_ENV = HELD_ENV  # The same name. Kept for code that imports it.
_depth: dict[str, int] = {}  # Locks held by this process: path -> depth. Changed only by the thread that holds the gate.
_gates: dict[str, threading.RLock] = {}  # path -> the thread lock in front of the flock.
_gates_guard = threading.Lock()


def held_names(root: Path | str | None = None) -> list[str]:
    """The env names that say "a parent holds the lock": HELD_ENV, then the older names of the repo at root."""
    legacy = names_of(root).held_env_legacy if root is not None else []
    return [HELD_ENV, *(n for n in legacy if n != HELD_ENV)]


def held(root: Path | str | None = None) -> bool:
    """True when a parent process holds the lock for this process (one of held_names(root) is 1)."""
    return any(os.environ.get(name) == "1" for name in held_names(root))


class LedgerBusy(RuntimeError):
    """Another writer holds the ledger lock."""


def holder(path: Path) -> str:
    """Who holds the lock, from the text in the lock file."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    return text or "another process"


def _gate(key: str) -> threading.RLock:
    with _gates_guard:
        return _gates.setdefault(key, threading.RLock())


@contextlib.contextmanager
def ledger_lock(root: Path, wait: float = 0, purpose: str = ""):
    """Hold the ledger lock of the repo at root. Wait up to wait seconds, then raise LedgerBusy."""
    if held(root):
        yield
        return
    names = names_of(root)
    path = Path(root) / names.lock_dir / names.lock_file
    key = str(path)
    deadline = time.monotonic() + wait
    gate = _gate(key)
    if not (gate.acquire(timeout=wait) if wait > 0 else gate.acquire(blocking=False)):
        raise LedgerBusy(f"The ledger is busy. Held by {holder(path)}.")
    try:
        if _depth.get(key):  # This thread holds the lock already.
            _depth[key] += 1
            try:
                yield
            finally:
                _depth[key] -= 1
            return
        platform.require_locks("the ledger lock")  # NoFileLocks (a NoPosixLocks) on a system with no file locks.
        ignored_folder(path.parent)  # The folder holds run state only. Keep it out of git in every copy of the repo.
        f = open(path, "a+", encoding="utf-8", newline="\n")
        while True:
            try:
                platform.acquire_lock(f, "the ledger lock")
                break
            except OSError:
                if time.monotonic() >= deadline:
                    who = holder(path)
                    f.close()
                    raise LedgerBusy(f"The ledger is busy. Held by {who}.") from None
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        f.seek(0)
        f.truncate()
        f.write(f"pid {os.getpid()}, {purpose or 'a write'}, started {datetime.now().astimezone():%Y-%m-%d %H:%M:%S}")
        f.flush()
        _depth[key] = 1
        try:
            yield
        finally:
            _depth.pop(key, None)
            platform.release_lock(f)  # Before the close: Windows may take a while to free the lock of a closed file.
            f.close()
    finally:
        gate.release()
