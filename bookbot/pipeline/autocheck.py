"""When the morning check runs, and what is kept of it. The check itself is bookbot.fava.household_jobs.morning.

The household server has one thread for it (Ticker). It looks at the clock each LOOK_SECONDS. The check is off until the
person turns it on (`automation.morning_check` of dashboard-prefs.yaml). Then:

- It runs one time on a day, at the set time. When the computer was off or asleep then, it runs at the next look: a
  clock that jumped is a clock that is past the time.
- The day is written down before the check starts. So a check that fails, and one whose server is stopped in the
  middle, is not tried again on that day. Nothing here tries anything two times.
- When another refresh runs at that moment, the day is not used up: the check waits for the next look.
- One refresh of the books on a day: with a run of the pipeline on that day, by a scheduler or by a person at a
  terminal, there is no morning check. The other way round, a run of the scheduler (`pipeline.execute --scheduled`)
  does nothing on a day that has had its morning check (`ran_on`).

`autocheck.json` in the state folder has the last RUNS checks: when, what came in, what waits and what went wrong. It
has no payee, no amount and no text of a bank, and it is not in git.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from bookbot.generated import ignored_folder, replace_file

NAME = "autocheck.json"
HEAD = {"app": "bookbot", "list": "autocheck", "version": 1}
RUNS = 14  # The checks that stay in the file.
LOOK_SECONDS = 30.0
STOPPED = "The check did not come to its end: the books were closed, or the computer stopped."


class Settings(Protocol):
    """What this module reads of the preferences (bookbot.dashboards.prefs.Automation)."""

    morning_check: bool
    time: str


def load(folder: Path) -> list[dict[str, Any]]:
    """The last checks, the oldest first. A file that is not one of these is as no file."""
    try:
        data = json.loads((folder / NAME).read_text(encoding="utf-8"))
        runs = data.pop("runs")
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
        return []
    good = data == HEAD and isinstance(runs, list) and all(isinstance(r, dict) and _day(r) for r in runs)
    return runs[-RUNS:] if good else []


def _day(run: dict) -> dt.date | None:
    day = run.get("day")
    try:
        return dt.date.fromisoformat(day) if isinstance(day, str) else None
    except ValueError:
        return None


def save(folder: Path, runs: list[dict[str, Any]]) -> None:
    replace_file(ignored_folder(folder) / NAME, json.dumps({**HEAD, "runs": runs[-RUNS:]}, ensure_ascii=True) + "\n")


def ran_on(folder: Path, day: dt.date) -> bool:
    """True when there was a morning check on this day, also one that failed."""
    return any(_day(r) == day for r in load(folder))


def is_time(now: dt.datetime, settings: Settings) -> bool:
    """True when the check is on, and its time of this day has come."""
    if not settings.morning_check:
        return False
    hour, _, minute = settings.time.partition(":")
    return (now.hour, now.minute) >= (int(hour), int(minute))


def other_run(root: Path, state_dir: Path, log: Path | None, day: dt.date) -> bool:
    """True when the pipeline ran on this day, by anybody but the pages: a check of the pages is of one bank, and the
    person looked at it. From the status file of this computer, and from the run log, which other computers share."""
    from bookbot.pipeline import status

    ours = ("button", "morning")
    try:
        state = json.loads((state_dir / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        state = {}
    started = state.get("started") if isinstance(state, dict) else None
    if isinstance(started, str) and started[:10] == day.isoformat() and state.get("trigger") not in ours:
        return True
    return log is not None and any(e.date == day and e.meta.get("kind") == "ingest-run" and e.meta.get("trigger")
                                   not in ours and e.meta.get("partial") != "record"
                                   for e in status.log_entries(log))


class Ticker:
    """The thread of the server that looks at the clock.

    folder: the state folder. settings: the preferences of now. check: runs the check for a day, or gives None when
    another refresh runs. other: True when another run was there on that day. also: work for each look (it may not
    fail)."""

    def __init__(self, folder: Path, settings: Callable[[], Settings],
                 check: Callable[[dt.date], dict[str, Any] | None],
                 other: Callable[[dt.date], bool] = lambda day: False, also: Callable[[], None] = lambda: None,
                 now: Callable[[], dt.datetime] = lambda: dt.datetime.now().astimezone()) -> None:
        self.folder, self.settings, self.check, self.other = folder, settings, check, other
        self.also, self.now = also, now
        self._tried: set[dt.date] = set()  # Besides the file: it may not be possible to write it.
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def look(self) -> bool:
        """One look at the clock. True when a check ran."""
        now = self.now()
        day = now.date()
        if day in self._tried or not is_time(now, self.settings()):
            return False
        if ran_on(self.folder, day) or self.other(day):
            self._tried.add(day)
            return False
        started = {"day": day.isoformat(), "at": now.isoformat(timespec="minutes"), "ok": False, "new": 0, "waits": 0,
                   "parts": [], "said": [STOPPED]}
        runs = load(self.folder)
        self._tried.add(day)
        save(self.folder, [*runs, started])  # First: when this fails, nothing runs.
        got = self.check(day)
        if got is None:  # Another refresh runs now. This was no check.
            self._tried.discard(day)
            save(self.folder, runs)
            return False
        save(self.folder, [*runs, {**started, **got}])
        return True

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="bookbot-morning", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            for work in (self.look, self.also):
                with contextlib.suppress(Exception):  # The next look comes. A day that was tried is not tried again.
                    work()
            self._stop.wait(LOOK_SECONDS)

    def stop(self) -> None:
        """No new look. A check that runs comes to its end."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
