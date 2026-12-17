"""The holder of the run lock of a background run (bookbot.pipeline.status.start starts it).

  python -P -c BOOT SRC --folder STATE_DIR --root ROOT -- COMMAND...

This process is the child of `start`. It takes the run lock (STATE_DIR/run.lock) itself, starts COMMAND in ROOT with
its output in STATE_DIR/last-run.log, says how that went in one line on stdout (the handshake: "held"; "busy" when
another run holds the lock; "failed:<reason>" when COMMAND cannot start), and holds the lock until COMMAND ends. The
system lets the lock go when this process ends, also after a crash or a kill, so no lock stays behind and no file
descriptor is passed down (the same on Linux, macOS and Windows). Its stderr is STATE_DIR/start.log, not the pipe.

COMMAND gets BOOKBOT_BACKGROUND_LOCK=1: the run lock is held for it. Its exit code is the exit code of this process.
It imports bookbot.platform only (no Beancount, no YAML), so it starts fast.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from bookbot import platform

BACKGROUND_ENV = "BOOKBOT_BACKGROUND_LOCK"  # 1: a parent process holds the run lock for this run.
LOCK_TRIES = 5  # Tries to take the run lock, LOCK_RETRY_SECONDS apart: a probe holds it for a few microseconds.
LOCK_RETRY_SECONDS = 0.02
BUSY_EXIT = 75  # EX_TEMPFAIL: another run holds the lock. Nothing ran.
HELD, BUSY, FAILED = "held", "busy", "failed:"  # The handshake line on stdout. FAILED is followed by the reason.
LOG_NAME = "last-run.log"


def take(lock, tries: int = LOCK_TRIES, retry: float = LOCK_RETRY_SECONDS) -> bool:
    """Take the run lock on the open file `lock`, with a few tries. False when another holds it."""
    for attempt in range(tries):
        try:
            platform.acquire_lock(lock, "the run lock")
            return True
        except platform.LockHeld:
            if attempt < tries - 1:
                time.sleep(retry)
    return False


def _say(word: str) -> None:
    sys.stdout.write(word + "\n")
    sys.stdout.flush()


def _one_line(text: str) -> str:
    return " ".join(str(text).split())[:400]


def _quiet() -> None:
    """After the handshake: stdout and stderr go nowhere, so the pipe of the parent can close."""
    with contextlib.suppress(OSError, ValueError):
        sys.stdout.flush()
        sys.stderr.flush()
    devnull = os.open(os.devnull, os.O_WRONLY)
    for fd in (1, 2):
        with contextlib.suppress(OSError):
            os.dup2(devnull, fd)
    os.close(devnull)


def open_log(folder: Path):
    """The log of the run, made new. Only its owner can read it (0600 where the system has modes)."""
    path = folder / LOG_NAME
    log = open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8", newline="\n")
    if hasattr(os, "fchmod"):  # Not on Windows: there the file is private by the ACL of the user's folder.
        os.fchmod(log.fileno(), 0o600)
    return log


def hold_and_run(folder: Path, root: Path, command: list[str]) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    lock = open(folder / "run.lock", "a+", encoding="utf-8", newline="\n")
    try:
        if not take(lock):
            _say(BUSY)
            return BUSY_EXIT
        try:
            lock.seek(0)
            lock.truncate()
            lock.write(f"pid {os.getpid()}, a background run, started {datetime.now().astimezone():%Y-%m-%d %H:%M:%S}")
            lock.flush()
            # The output of the run command, as it is: no filter is between the command and this file. The file is
            # not in git (the state folder), and only its owner can read it.
            try:
                log = open_log(folder)
            except OSError as e:
                _say(FAILED + _one_line(f"cannot write {LOG_NAME}: {e}"))
                return 127
            with log:
                try:
                    child = subprocess.Popen(command, cwd=root, stdout=log, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, env={**os.environ, BACKGROUND_ENV: "1"})
                except OSError as e:
                    log.write(f"bookbot: cannot start the run command {command[:1]}: {e}\n")
                    _say(FAILED + _one_line(f"{command[0]}: {e}"))
                    return 127
                _say(HELD)
                _quiet()
                return child.wait()
        finally:
            platform.release_lock(lock)
    finally:
        lock.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bookbot.pipeline.runlock", allow_abbrev=False,
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--folder", required=True, help="the state folder (run.lock and last-run.log)")
    ap.add_argument("--root", required=True, help="the repo root: the run command runs there")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="-- and the run command")
    args = ap.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        ap.error("no run command after --")
    return hold_and_run(Path(args.folder), Path(args.root), command)


if __name__ == "__main__":
    sys.exit(main())
