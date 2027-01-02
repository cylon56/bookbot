"""What the pipeline knows: the last good run of each step, the age of each source, and the run in progress.

All of it is read from files (the run log, the ledger files of the sources, the status file). Nothing here fetches.
"""

import contextlib
import datetime as dt
import glob
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml
from beancount.parser import parser

from bookbot import platform
from bookbot.pipeline import runlock
from bookbot.pipeline.sources import Pipeline


def _log_entries_seen(log: Path, seen: set[Path]) -> list:
    log = Path(log)
    if not log.exists():
        return []
    resolved = log.resolve()
    if resolved in seen:
        return []
    seen.add(resolved)
    if log.is_dir():
        out: list = []
        for child in sorted(log.glob("*.beancount")):
            out += _log_entries_seen(child, seen)
        return out
    if not log.is_file():
        return []
    entries, _errors, options = parser.parse_file(str(log))
    out = list(entries)
    for pattern in options.get("include", []):
        for name in sorted(glob.glob(str(log.parent / pattern))):
            out += _log_entries_seen(Path(name), seen)
    return out


def log_entries(log: Path) -> list:
    """The entries of a run log: the entries of the file (and those of the files that it includes), or all
    ``*.beancount`` files when given a folder. A log can hold all runs in one file, or include one file for each run
    (`include "runs/*.beancount"`, a glob from the folder of the log). The parser does not follow an include, so this
    function does. No file: no entry."""
    return _log_entries_seen(Path(log), set())


def pipeline_log_entries(pipeline: Pipeline, root: Path) -> list:
    """All run-log entries for a pipeline, reading ``log`` (with includes) and ``log_dir`` without double-counting."""
    root = Path(root)
    seen: set[Path] = set()
    out: list = []
    if pipeline.pipeline.log:
        out += _log_entries_seen(root / pipeline.pipeline.log, seen)
    if pipeline.pipeline.log_dir:
        out += _log_entries_seen(root / pipeline.pipeline.log_dir, seen)
    return out


def _last_good_from_entries(entries: list, kept_only: bool = True) -> dict[str, dt.date]:
    lost = {e.meta.get("run") for e in entries if e.meta.get("kind") == "ingest-run" and e.meta.get("status") == "checks failed"}
    good: dict[str, dt.date] = {}
    for e in entries:
        if e.meta.get("kind") == "ingest-step" and e.meta.get("status") == "ok" and not (kept_only and e.meta.get("run") in lost):
            step = str(e.meta.get("step"))
            good[step] = max(good.get(step, e.date), e.date)
    return good


def last_good_runs(log: Path, kept_only: bool = True) -> dict[str, dt.date]:
    """Step id -> the date of its last run with status "ok" (a skipped step did not read its source).
    kept_only: leave out the runs that failed their checks (their files were put back)."""
    return _last_good_from_entries(log_entries(log), kept_only=kept_only)


def pipeline_last_good_runs(pipeline: Pipeline, root: Path, kept_only: bool = True) -> dict[str, dt.date]:
    """Step id -> the date of its last good run across ``log`` and ``log_dir``."""
    return _last_good_from_entries(pipeline_log_entries(pipeline, root), kept_only=kept_only)


def input_date(spec: dict, today: dt.date, root: Path) -> str | None:
    """The date of a hand-kept input file (a source with `input:`), or None if it cannot be known (then the source
    raises no alert). spec: {file, key}. With `key` (a dotted path in a YAML file), the date is the value there: it
    is in the file's own content, so it holds in a cloud checkout. Without `key`, it is the date of the last commit
    that changed the content of the file; a shallow clone has no such history, so the date is not known there. A
    commit that only moved the file (a rename with the same content) does not count: the history is followed to the
    old name."""
    name = str(spec["file"]).format(year=today.year)
    path = root / name
    if not path.exists():
        return None
    if spec.get("key"):
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for part in spec["key"].split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return str(value)[:10] if isinstance(value, (dt.date, str)) and value else None
    try:
        git, quiet = platform.git_command(root), platform.headless_kwargs()
        r = subprocess.run([git, "-C", str(root), "rev-parse", "--is-shallow-repository"], capture_output=True,
                           text=True, timeout=30, check=False, encoding="utf-8", errors="replace", **quiet)
        if r.returncode or r.stdout.strip() != "false":
            return None
        r = subprocess.run([git, "-C", str(root), "log", "--follow", "-M100%", "-n", "20", "--format=%x01%cs",
                            "--name-status", "--", name], capture_output=True, text=True, timeout=30, check=False,
                           encoding="utf-8", errors="replace", **quiet)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    date = None
    for block in r.stdout.split("\x01")[1:]:  # One block for each commit, the newest first: the date, then the status lines.
        date, _, changes = block.strip().partition("\n")
        if any(line.strip() and not line.startswith("R100") for line in changes.splitlines()):
            return date.strip()
    return date.strip() if date else None  # Only moves in the 20 newest commits of the file: the oldest of them.


THIS_COMMIT = "this commit"  # The run log is written before its commit, so an entry names that commit so.


def log_commit(path: Path | str, run: str) -> str:
    """The short sha of the commit that added the entry of `run` to the run log file `path`, or "" when git does not
    know it: no commit holds it, it is not a git repo, or a shallow clone does not have that commit (its oldest
    commit has no parent, and it seems to add each line)."""
    path = Path(path)
    try:
        r = subprocess.run([platform.git_command(path.parent), "-C", str(path.parent), "log", "-n", "1",
                            "--format=%h %p", "-S", f'custom "ingest-run" "{run}"', "--", path.name],
                           capture_output=True, text=True, timeout=30, check=False, encoding="utf-8",
                           errors="replace", **platform.headless_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return ""
    sha, _, parents = r.stdout.strip().partition(" ")
    return sha if r.returncode == 0 and sha and parents.strip() else ""


@dataclass(frozen=True)
class SourceStatus:
    id: str
    name: str
    book: str
    schedule: str
    last: str  # The newest data date (ISO), or "".
    age: int | None  # Days.
    state: str  # current, old, missing, unknown or closed.
    stale_days: int | None
    how: str
    file_count: int

    def as_dict(self) -> dict:
        return asdict(self)


def source_status(pipeline: Pipeline, root: Path, today: dt.date) -> list[SourceStatus]:
    """The newest entry date in the files of each source. A source with `input` gives the date of a hand-kept file."""
    out = []
    for s in pipeline.sources:
        files = sorted({f for pattern in s.files for f in glob.glob(str(root / pattern))})
        last = None
        if s.input:
            try:
                last = input_date(s.input, today, root)
                dt.date.fromisoformat(last or "2000-01-01")
            except ValueError:
                last = None
            files = []
        for f in files:
            # The parser reads each file alone, so the files of a source need no include.
            entries, _errors, _options = parser.parse_file(f)
            dates = [str(e.date) for e in entries if e.date <= today]
            if dates:
                last = max(last or "", *dates)
        age = (today - dt.date.fromisoformat(last)).days if last else None
        state = ("closed" if s.schedule == "closed" else "unknown" if last is None and s.input
                 else "missing" if last is None
                 else "old" if s.stale_days and age is not None and age > s.stale_days else "current")
        out.append(SourceStatus(s.id, s.name, s.book, s.schedule, last or "", age, state, s.stale_days, s.how, len(files)))
    return out


# The run in progress


def state_dir(pipeline: Pipeline, root: Path) -> Path:
    return root / pipeline.pipeline.state_dir


def read_state(pipeline: Pipeline, root: Path) -> dict:
    path = state_dir(pipeline, root) / "status.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError, RecursionError):  # Not to be read, damaged, or lists in lists without an end.
        return {}
    return state if isinstance(state, dict) else {}


def run_lock_held(folder: Path) -> bool | None:
    """Whether another process holds the run lock (`run.lock` in the state folder): True or False, or None when it
    cannot be known (no lock file, no file locks). The probe (bookbot.platform.probe_lock) takes the lock without
    waiting and lets it go at once; it does not create the file. The child of a start that takes the lock in the same
    instant tries a few times (runlock.LOCK_TRIES), and the probe holds it for a few microseconds only."""
    return platform.probe_lock(Path(folder) / "run.lock")


def _pid_alive(pid: int) -> bool:
    """Whether a process with this id exists. POSIX only: signal 0 checks the process and sends nothing. On Windows
    os.kill(pid, 0) calls TerminateProcess and ends the process, so this function never calls it there."""
    if sys.platform == "win32" or not hasattr(os, "getuid"):
        return False
    try:
        os.kill(pid, 0)
    except (OSError, OverflowError):  # Also EPERM: a process of another user is not a run of this state folder.
        return False
    return True


def running(state: dict, folder: Path | None = None) -> bool:
    """True while the run of the status file is in progress. folder: the state folder; with it, a run lock held by
    another process (a background run of `start`) says True at once. Else the process of the status file must be
    alive (a run started in the foreground holds the ledger lock but not the run lock).

    On Windows the process id cannot be checked without harm (os.kill ends the process), so there only the run lock
    tells: a status file that says "running" with no lock held (a copy, a run in WSL with its own process ids, a run
    in the foreground) gives False. This function never ends or signals a process."""
    if not state.get("running"):
        return False
    raw = state.get("pid")
    if isinstance(raw, bool):  # JSON true is not a process id (int(True) would be 1).
        return False
    try:
        pid = int(raw or 0)
    except (TypeError, ValueError, OverflowError):  # OverflowError: int(float("inf")).
        return False
    if pid <= 0:
        return False
    if folder is not None and run_lock_held(folder):
        return True
    return _pid_alive(pid)


LOCK_TRIES = runlock.LOCK_TRIES  # The child of start(): the tries to take the run lock, LOCK_RETRY_SECONDS apart.
LOCK_RETRY_SECONDS = runlock.LOCK_RETRY_SECONDS
HANDSHAKE_SECONDS = 15.0  # start() waits this long for the child to say that it holds the run lock.
SRC = str(Path(__file__).resolve().parents[2])  # The folder that holds the bookbot package, for the child.
# The child runs with -P: no folder of the books (its working folder) is on sys.path, so a file there such as
# argparse.py or a folder `bookbot` cannot stand in for a module. SRC goes last, after the standard library.
BOOT = "import sys; sys.path.append(sys.argv.pop(1)); from bookbot.pipeline.runlock import main; sys.exit(main())"
START_LOG = "start.log"  # The stderr of the child, in the state folder: not on the handshake pipe.


class RunBusy(Exception):
    """A run is in progress."""


class RunNotStarted(RuntimeError):
    """The child of a background run did not start, or could not start the run command."""


def _handshake(proc: subprocess.Popen, seconds: float) -> str:
    """The handshake line of the child: "held", "busy" or "failed:<reason>". Other lines on stdout are skipped. ""
    at the end of the output, or when no such line comes within `seconds`."""
    lines: queue.Queue = queue.Queue()

    def read() -> None:
        assert proc.stdout is not None  # start opens it with stdout=PIPE.
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            lines.put(line)
            # Stop right after the handshake line so proc.stdout.close() never blocks on a held BufferedReader lock
            # when a wrapper (such as Windows' venv python.exe redirector) keeps the pipe write end open.
            if line in (runlock.HELD, runlock.BUSY) or line.startswith(runlock.FAILED):
                return
        lines.put(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    end = time.monotonic() + seconds
    while True:
        try:
            line = lines.get(timeout=max(0.0, end - time.monotonic()))
        except queue.Empty:
            return ""
        if line is None:
            return ""
        if line in (runlock.HELD, runlock.BUSY) or line.startswith(runlock.FAILED):
            reader.join(timeout=1.0)
            return line


def _stop_child(proc: subprocess.Popen) -> None:
    """End the child and every process of its group (its own session on Linux and macOS, its tree on Windows)."""
    if sys.platform == "win32":
        platform.stop_windows_tree(proc, 1)
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)  # The group id is the pid of the child (start_new_session).
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=10)


def _tail(path: Path, size: int = 500) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()[-size:]
    except OSError:
        return ""


def start(pipeline: Pipeline, root: Path, trigger: str) -> int:
    """Start the run command in the background and return the process id of its holder. One run at a time: the
    child (bookbot.pipeline.runlock) takes the run lock itself and holds it until the run ends; the system lets it go
    when the child ends, also after a crash. No file descriptor is passed down, so it is the same on Linux, macOS and
    Windows. start waits until the child says that it holds the lock and started the command (or that another run
    holds the lock, or why the command did not start). The stderr of the child goes to START_LOG, never to that
    handshake. The run takes the ledger lock itself. Raise RunBusy when a run is in progress, RunNotStarted when the
    child or the command does not start; then the child's whole group is ended."""
    folder = state_dir(pipeline, root)
    folder.mkdir(exist_ok=True)
    platform.require_locks("a background run")
    if running(read_state(pipeline, root), folder) or run_lock_held(folder):
        raise RunBusy("a refresh is running")
    argv = [sys.executable, "-P", "-c", BOOT, SRC, "--folder", str(folder), "--root", str(root), "--",
            *pipeline.pipeline.argv(trigger)]
    with open(folder / START_LOG, "w", encoding="utf-8", newline="\n") as errors:
        proc = subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors,
                                env={**os.environ, runlock.BACKGROUND_ENV: "1"}, **platform.detached_kwargs())
    said = _handshake(proc, HANDSHAKE_SECONDS)
    assert proc.stdout is not None  # stdout=PIPE.
    if said == runlock.HELD:
        proc.stdout.close()
        return proc.pid
    if said == runlock.BUSY:
        proc.stdout.close()
        proc.wait()
        raise RunBusy("a refresh is running")
    if said.startswith(runlock.FAILED):
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=10)
        proc.stdout.close()
        raise RunNotStarted(f"the run command did not start: {said[len(runlock.FAILED):].strip()}")
    _stop_child(proc)  # No handshake in time, or the child ended without one.
    proc.stdout.close()
    raise RunNotStarted(f"the background run did not start (exit {proc.poll()}): {_tail(folder / START_LOG)}")
