"""bookbot.pipeline.proc: sh and stop_group. The refresh runs every step through them."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from bookbot import platform
from bookbot.pipeline import proc

# Helpers that tell whether a process runs.
# A zombie is dead: it stays in the process table until its parent reads its exit code, so os.kill(pid, 0) finds it.
# These helpers read the process state from /proc (Linux) or ps (macOS) instead. A check with os.kill(pid, 0)
# makes a stop wait for a dead process until its time limit.


def alive(pid: int) -> bool:
    """True while the process runs. A zombie is dead."""
    stat = Path(f"/proc/{pid}/stat")
    if Path("/proc/self/stat").exists():  # Linux.
        try:
            return stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return False  # The process is gone.
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout
    except OSError:
        out = ""
    if out.strip():
        return not out.strip().startswith("Z")
    try:  # ps printed nothing: the process is gone, or ps is not there.
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def live_in_group(pgid: int) -> list[str] | None:
    """The states of the processes of a group that still run. A zombie (state Z) does not count.
    None when the states cannot be read."""
    proc_dir = Path("/proc")
    if (proc_dir / "self" / "stat").exists():  # Linux.
        live = []
        for stat in proc_dir.glob("[0-9]*/stat"):
            try:
                state, _ppid, pgrp = stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[:3]
            except (OSError, ValueError, IndexError):
                continue  # The process ended while we read.
            if int(pgrp) == pgid and state != "Z":
                live.append(state)
        return live
    try:
        out = subprocess.run(["ps", "-A", "-o", "pgid=,stat="], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [st for g, st in (line.split()[:2] for line in out.splitlines() if len(line.split()) >= 2)
            if g == str(pgid) and not st.startswith("Z")]

def wait_dead(pid, seconds=20):
    end = time.monotonic() + seconds
    while alive(pid) and time.monotonic() < end:
        time.sleep(0.05)
    return not alive(pid)


def test_sh_returns_the_output_and_the_exit_code(tmp_path):
    assert proc.sh(["sh", "-c", "echo hello"], tmp_path) == (0, "hello")


def test_sh_adds_stderr_only_when_the_command_fails(tmp_path):
    assert proc.sh(["sh", "-c", "echo out; echo err >&2"], tmp_path) == (0, "out")
    code, out = proc.sh(["sh", "-c", "echo out; echo err >&2; exit 3"], tmp_path)
    assert code == 3 and out == "out\n\nerr"  # A blank line joins stdout and stderr.


def test_sh_runs_in_the_folder_it_is_given(tmp_path):
    assert proc.sh(["pwd", "-P"], tmp_path)[1] == str(tmp_path.resolve())


def test_sh_strips_the_output_unless_asked_not_to(tmp_path):
    cmd = ["sh", "-c", "printf ' x\\n\\n'"]
    assert proc.sh(cmd, tmp_path) == (0, "x")
    assert proc.sh(cmd, tmp_path, strip=False) == (0, " x")  # Keeps the leading space, drops the trailing newlines.


def test_sh_stops_a_command_at_the_timeout(tmp_path):
    start = time.monotonic()
    code, out = proc.sh(["sleep", "30"], tmp_path, timeout=1)
    assert code == proc.TIMED_OUT and out == "Timed out after 1 s"
    assert time.monotonic() - start < 25  # Not the full sleep.


def test_a_group_timeout_stops_the_child_of_the_command_too(tmp_path):
    """The shell starts a sleep and waits for it. The timeout must stop the sleep as well as the shell."""
    pid_file = tmp_path / "child.pid"
    code, out = proc.sh(["sh", "-c", f"sleep 60 & echo $! > {pid_file}; wait"], tmp_path, timeout=1, group=True,
                        kill_wait=1)
    assert code == proc.TIMED_OUT and "Timed out after 1 s" in out
    child = int(pid_file.read_text(encoding="utf-8"))
    assert wait_dead(child), "the child of the command still runs"


def test_a_group_that_ignores_sigterm_is_killed(tmp_path):
    pid_file = tmp_path / "child.pid"
    script = tmp_path / "stubborn.sh"
    script.write_text(f"trap '' TERM\necho $$ > {pid_file}\nwhile true; do sleep 1; done\n", encoding="utf-8", newline="\n")
    code, _ = proc.sh(["sh", str(script)], tmp_path, timeout=1, group=True, kill_wait=1)
    assert code == proc.TIMED_OUT
    assert wait_dead(int(pid_file.read_text(encoding="utf-8"))), "a process that ignores SIGTERM was not killed"


def test_stop_group_of_a_process_that_is_already_gone():
    p = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    p.wait()
    proc.stop_group(p, wait=1)  # Must not raise.
    assert p.returncode == 0


def test_stop_group_stops_a_running_group(tmp_path):
    p = subprocess.Popen(["sleep", "60"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True)
    proc.stop_group(p, wait=2)
    assert p.returncode is not None
    assert live_in_group(p.pid) in ([], None)


def test_the_pipes_of_a_stopped_process_are_dropped_with_no_wait_for_the_read_of_a_thread():
    """communicate() of Windows reads in a thread, and a close() waits for that read: a git hook that hangs made
    bookbot hang too, long after its timeout. The same wait can be made on every system with a thread."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    reader = threading.Thread(target=child.stdout.read, daemon=True)
    reader.start()
    time.sleep(0.3)  # The thread is in its read now.
    try:
        started = time.monotonic()
        platform.drop_pipes(child, "win32")
        assert time.monotonic() - started < 5 and reader.is_alive()
    finally:
        child.kill()
        child.wait()
        reader.join(timeout=10)
    platform.drop_pipes(child, "linux")
    assert child.stdout.closed


def test_a_command_with_no_group_is_killed_with_its_children_on_windows():
    calls = []
    child = SimpleNamespace(pid=4321)
    platform.kill_windows_tree(child, system="linux", run=lambda cmd, **kw: calls.append(cmd))
    assert calls == []
    platform.kill_windows_tree(child, system="win32", run=lambda cmd, **kw: calls.append(cmd))
    assert calls == [platform.taskkill_command(4321)] and calls[0][1:] == ["/T", "/F", "/PID", "4321"]


def test_git_goes_through_the_one_lookup_and_no_window_opens(tmp_path, monkeypatch):
    started = []

    class Stop(Exception):
        pass

    def popen(cmd, **kw):
        started.append((cmd, kw))
        raise Stop

    monkeypatch.setattr(proc.subprocess, "Popen", popen)
    monkeypatch.setattr(proc.platform, "git_command", lambda *avoid: f"/found/git, not in {avoid[0].name}")
    monkeypatch.setattr(proc.platform, "headless_kwargs", lambda **kw: {"creationflags": f"headless {kw}"})
    for cmd, group in ((["git", "status"], False), (["other", "git"], True)):
        with pytest.raises(Stop):
            proc.sh(cmd, tmp_path, group=group)
    assert [c for c, _ in started] == [[f"/found/git, not in {tmp_path.name}", "status"], ["other", "git"]]
    assert [kw["creationflags"] for _, kw in started] == ["headless {'group': False}", "headless {'group': True}"]
