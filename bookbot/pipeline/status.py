"""What the pipeline knows: the last good run of each step, the age of each source, and the run in progress.

All of it is read from files (the run log, the ledger files of the sources, the status file). Nothing here fetches.
"""

import datetime as dt
import glob
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml
from beancount.parser import parser

from bookbot import posix
from bookbot.pipeline.sources import Pipeline


def log_entries(log: Path) -> list:
    """The entries of a run log: the entries of the file, and those of the files that it includes.
    A log can hold all runs in one file, or include one file for each run (`include "runs/*.beancount"`, a glob from
    the folder of the log). The parser does not follow an include, so this function does. No file: no entry."""
    log = Path(log)
    if not log.is_file():
        return []
    entries, _errors, options = parser.parse_file(str(log))
    out = list(entries)
    for pattern in options.get("include", []):
        for name in sorted(glob.glob(str(log.parent / pattern))):
            if Path(name).resolve() != log.resolve():
                out += log_entries(Path(name))
    return out


def last_good_runs(log: Path, kept_only: bool = True) -> dict[str, dt.date]:
    """Step id -> the date of its last run with status "ok" (a skipped step did not read its source).
    kept_only: leave out the runs that failed their checks (their files were put back)."""
    entries = log_entries(log)
    lost = {e.meta.get("run") for e in entries if e.meta.get("kind") == "ingest-run" and e.meta.get("status") == "checks failed"}
    good: dict[str, dt.date] = {}
    for e in entries:
        if e.meta.get("kind") == "ingest-step" and e.meta.get("status") == "ok" and not (kept_only and e.meta.get("run") in lost):
            step = str(e.meta.get("step"))
            good[step] = max(good.get(step, e.date), e.date)
    return good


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
        r = subprocess.run(["git", "-C", str(root), "rev-parse", "--is-shallow-repository"], capture_output=True,
                           text=True, timeout=30, check=False, encoding="utf-8", errors="replace")
        if r.returncode or r.stdout.strip() != "false":
            return None
        r = subprocess.run(["git", "-C", str(root), "log", "--follow", "-M100%", "-n", "20", "--format=%x01%cs",
                            "--name-status", "--", name], capture_output=True, text=True, timeout=30, check=False, encoding="utf-8", errors="replace")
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
        r = subprocess.run(["git", "-C", str(path.parent), "log", "-n", "1", "--format=%h %p", "-S",
                            f'custom "ingest-run" "{run}"', "--", path.name], capture_output=True, text=True,
                           timeout=30, check=False, encoding="utf-8", errors="replace")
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
                 else "old" if s.stale_days and age > s.stale_days else "current")
        out.append(SourceStatus(s.id, s.name, s.book, s.schedule, last or "", age, state, s.stale_days, s.how, len(files)))
    return out


# The run in progress


def state_dir(pipeline: Pipeline, root: Path) -> Path:
    return root / pipeline.pipeline.state_dir


def read_state(pipeline: Pipeline, root: Path) -> dict:
    path = state_dir(pipeline, root) / "status.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        return {}


def run_lock_held(folder: Path) -> bool | None:
    """Whether another process holds the run lock (`run.lock` in the state folder): True or False, or None when it
    cannot be known (no lock file, no POSIX locks). The probe takes the lock without waiting and lets it go at once;
    it does not create the file. A start in the same instant could find the lock taken by the probe: start tries
    a few times (LOCK_TRIES), and the probe holds the lock for a few microseconds only. Do not call it in a process
    that holds the lock itself: flock locks belong to an open file, so the probe would see its own lock."""
    path = Path(folder) / "run.lock"
    try:
        fcntl = posix.fcntl("the run lock probe")
    except posix.NoPosixLocks:
        return None
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            return None
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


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

    On Windows there are no POSIX locks, so no run can be in progress there (a run needs the ledger lock), and the
    process id cannot be checked without harm (os.kill ends the process). A status file that says "running" there
    (a copy, a run in WSL with its own process ids) gives False. This function never ends or signals a process."""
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


LOCK_TRIES = 3  # start(): the tries to take the run lock, LOCK_RETRY_SECONDS apart.
LOCK_RETRY_SECONDS = 0.02


class RunBusy(Exception):
    """A run is in progress."""


def start(pipeline: Pipeline, root: Path, trigger: str) -> int:
    """Start the run command in the background and return its process id. One run at a time: the child keeps the
    run lock until it ends. The run takes the ledger lock itself. Raise RunBusy when a run is in progress."""
    folder = state_dir(pipeline, root)
    folder.mkdir(exist_ok=True)
    fcntl = posix.fcntl("a background run")
    with (folder / "run.lock").open("w", encoding="utf-8", newline="\n") as lock:
        # A few tries: a read (pipeline.status, run_lock_held) holds the lock for a few microseconds to probe it, and
        # must not make a start fail. A run holds it for minutes: then each try fails.
        for attempt in range(LOCK_TRIES):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if attempt == LOCK_TRIES - 1:
                    raise RunBusy("a refresh is running") from None
                time.sleep(LOCK_RETRY_SECONDS)
        # No folder here: this process holds the run lock now, and a probe would see that lock (flock locks belong to
        # an open file, and the probe opens its own). Only the pid of the status file can tell of a foreground run.
        if running(read_state(pipeline, root)):
            raise RunBusy("a refresh is running")
        # The output of the run command, as it is: no filter is between the command and this file. The file is not
        # in git (the state folder), and only its owner can read it.
        log_path = folder / "last-run.log"
        with open(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8", newline="\n") as log:
            os.fchmod(log.fileno(), 0o600)
            proc = subprocess.Popen(pipeline.pipeline.argv(trigger), cwd=root, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True, pass_fds=(lock.fileno(),))
    return proc.pid
