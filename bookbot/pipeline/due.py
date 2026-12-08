"""Which steps are due, and which sources are stale. Pure functions: today and the last good runs are arguments.

The runner reads the last good run of each step from the run log. So a missed run needs no special case: the next
run finds the step due, and asks for the days since the last good run (inside catch_up_max).
"""

import datetime as dt
from dataclasses import dataclass

from bookbot.pipeline.sources import WEEKDAYS, Pipeline, Step, Window


@dataclass(frozen=True)
class Due:
    step: str
    due: bool
    reason: str
    fetch_days: int = 0
    gap: tuple[dt.date, dt.date] | None = None  # Dates that the fetch window cannot reach. Fill them by an export.


def is_due(step: Step, last_good: dt.date | None, today: dt.date, weekly_on: str = "mon") -> tuple[bool, str]:
    if step.fed_by:  # Its data comes from outside the pipeline: a run has nothing to do for it.
        return False, f"fed by {step.fed_by}"
    if step.schedule == "manual":
        return False, "manual"
    if last_good is None:
        return True, "never run"
    days = (today - last_good).days
    if days <= 0:
        return False, "ran today"
    if step.schedule == "daily":
        return True, f"last good run {days} days ago" if days > 1 else "daily"
    if step.schedule == "weekly":
        # Due on its weekday, or when a week passed with no good run (a missed run).
        if days >= 7:
            return True, f"last good run {days} days ago"
        on_day = WEEKDAYS[today.weekday()] == weekly_on
        return (True, "weekly") if on_day else (False, f"weekly on {weekly_on}")
    if (today.year, today.month) != (last_good.year, last_good.month):
        return True, "monthly"
    return False, "ran this month"


def fetch_window(window: Window, days_since_good: int | None, today: dt.date) -> tuple[int, tuple[dt.date, dt.date] | None]:
    """(days to ask for, the gap that stays). days_since_good: None when no good run is known, or it was today or
    yesterday. After an outage: the days since the last good run plus the margin, at most catch_up_max."""
    if days_since_good is None or days_since_good <= 1:
        return window.days, None
    wanted = max(window.days, days_since_good + window.margin)
    if wanted <= window.catch_up_max:
        return wanted, None
    last_good = today - dt.timedelta(days=days_since_good)
    reach = today - dt.timedelta(days=window.catch_up_max)
    return window.catch_up_max, (last_good, reach - dt.timedelta(days=1))


def plan(pipeline: Pipeline, last_good: dict[str, dt.date], today: dt.date, only: list[str] | None = None,
         everything: bool = False, trigger: str | None = None) -> list[Due]:
    """The run plan, in run order. only: these steps (and nothing else). everything: each scheduled step, due or
    not. A step that is due pulls in the steps that it needs, when they did not run today. trigger: a step whose
    `triggers` list does not name it is not due (only: the step runs all the same). A step with `fed_by` is never
    due, not with everything and not as a need: only when asked."""
    rows: dict[str, Due] = {}

    def window_of(s: Step) -> tuple[int, tuple[dt.date, dt.date] | None]:
        if not s.windowed:
            return 0, None
        last = last_good.get(s.id)
        return fetch_window(s.window, None if last is None else (today - last).days, today)

    for s in pipeline.ordered():
        due, reason = is_due(s, last_good.get(s.id), today, pipeline.pipeline.weekly_on)
        if only is not None:
            due, reason = (s.id in only), ("asked" if s.id in only else "not asked")
        elif everything and s.schedule != "manual" and not s.fed_by:
            due, reason = True, "all"
        if only is None and not s.runs_on(trigger):
            due, reason = False, f"not on trigger {trigger}"
        days, gap = window_of(s) if due else (0, None)
        rows[s.id] = Due(s.id, due, reason, days, gap)
    if only is None:
        for s in reversed(pipeline.ordered()):
            if rows[s.id].due:
                for need in s.needs:
                    step = pipeline.step(need)
                    if not rows[need].due and last_good.get(need) != today and step.runs_on(trigger) and not step.fed_by:
                        days, gap = window_of(pipeline.step(need))
                        rows[need] = Due(need, True, f"needed by {s.id}", days, gap)
    return [rows[s.id] for s in pipeline.ordered()]


def stale(pipeline: Pipeline, last_data: dict[str, dt.date], today: dt.date) -> list[tuple[str, int]]:
    """(source, age in days) for each source whose newest data is older than its stale_days. Closed: never."""
    out = []
    for s in pipeline.sources:
        newest = last_data.get(s.id)
        if s.schedule == "closed" or s.stale_days is None or newest is None:
            continue
        age = (today - newest).days
        if age > s.stale_days:
            out.append((s.id, age))
    return out
