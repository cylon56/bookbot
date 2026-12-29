"""Run a command with a timeout, in its own process group when asked, and stop the whole group at the timeout.

Linux and macOS: a new session and os.killpg (SIGTERM, then SIGKILL). Windows: a new process group, CTRL_BREAK_EVENT,
then `taskkill /T /F` for the tree (bookbot.platform)."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from bookbot import platform

TIMED_OUT = 124  # The exit code for a command that was stopped at its timeout.
KILL_WAIT = 5  # Seconds between SIGTERM and SIGKILL for a process group.


def stop_group(proc: subprocess.Popen, wait: float = KILL_WAIT) -> None:
    """Stop the process group of proc: SIGTERM, then SIGKILL after `wait` seconds for the processes that are left.
    "uv run python x.py" is two processes. A kill of uv alone leaves the Python child, which can still write files
    during the next step, the checks or the commit. On Windows: CTRL_BREAK_EVENT to the group, then taskkill /T /F
    of the tree after `wait` seconds (bookbot.platform.stop_windows_tree)."""
    if sys.platform == "win32":
        platform.stop_windows_tree(proc, wait)
        _reap(proc, wait)
        return

    def send(sig) -> bool:
        try:
            os.killpg(proc.pid, sig)  # The group id is the pid of its first process (start_new_session).
            return True
        except (ProcessLookupError, PermissionError):  # No process is left in the group.
            return False

    if send(signal.SIGTERM):
        end = time.monotonic() + wait
        while time.monotonic() < end:
            proc.poll()  # Reap the first process, so that it does not count as alive.
            if not send(0):
                break
            time.sleep(0.05)
        send(signal.SIGKILL)
    _reap(proc, wait)


def _reap(proc: subprocess.Popen, wait: float) -> None:
    try:
        proc.communicate(timeout=wait)
    except subprocess.TimeoutExpired:  # A process that left the group holds the pipes. Do not wait for it.
        platform.drop_pipes(proc)


def sh(cmd: list[str], cwd: Path | str, timeout: float = 120, strip: bool = True, group: bool = False,
       env: dict | None = None, kill_wait: float = KILL_WAIT) -> tuple[int, str]:
    """Run a command in cwd. Return (exit code, output). The output has stderr only when the command failed.
    strip=False keeps leading spaces (a line of git status --porcelain can start with a space).
    group=True runs it in its own process group and stops the whole group at the timeout or at an interrupt.
    A command "git" is found as every git call of bookbot (platform.git_command: GitNotFound when there is none), and on
    Windows no console window opens (platform.headless_kwargs)."""
    if cmd[0] == "git":
        cmd = [platform.git_command(cwd), *cmd[1:]]
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=env, encoding="utf-8", errors="replace", **platform.headless_kwargs(group=group))
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except BaseException as exc:  # The timeout, and also Ctrl-C: the signal of the terminal does not reach a new group.
        if group:
            stop_group(proc, kill_wait)
        else:
            platform.kill_windows_tree(proc)
            proc.kill()
            proc.wait()  # Not communicate: a child process that holds the pipes would make it wait.
            platform.drop_pipes(proc)
        if isinstance(exc, subprocess.TimeoutExpired):
            return TIMED_OUT, f"Timed out after {timeout} s"
        raise
    out = stdout + ("\n" + stderr if proc.returncode else "")
    return proc.returncode, out.strip() if strip else out.rstrip("\n")
