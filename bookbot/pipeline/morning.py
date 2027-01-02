"""The morning summary of the pipeline: what a person must know before the first coffee. It reads files only.

  the last run of each trigger (id, start, status), and the days since the last cloud run
  the alerts that are new, that stay, and that are cleared (bookbot.pipeline.alerts)
  the steps that failed, were skipped or were not due in the newest run
  the steps that are fed elsewhere (`fed_by`): they are never due, so they are not in the lists above
  the steps that are due now for the trigger of the newest run (cli when there is no run): the plan of
  `pipeline.plan --trigger <it>` (the same computation), so the summary and the plan agree. The line names the trigger.
  the sources with old data (a source of a step that is fed elsewhere too)

Some values come only from a run log that another runner wrote (`engine: external`): the steps that were not due
(`not_due`), a `cloud...` trigger, and `partial`. bookbot's own runner does not log them, so the summary says
"not in the run log" for the steps that were not due, and "none in the run log" for the cloud run.

No model writes it and no network is used: the same files give the same summary. Each list has at most MAX_ITEMS
items and a `more` number. `text` is the same summary as about 15 plain lines, for a terminal or an email.
Importing this module registers the operation `pipeline.morning`.
"""

import datetime as dt
from collections.abc import Iterable

from pydantic import BaseModel, Field

from bookbot.dates import date_of
from bookbot.ops import op
from bookbot.pipeline import alerts, status
from bookbot.pipeline.ops import _load, _plan
from bookbot.security import redact

MAX_ITEMS = 20
CLOUD_PREFIX = "cloud"  # A trigger that starts with this word is a scheduled run in the cloud.
TEXT_ITEMS = 4  # The lines of one list in `text`.


class RunRow(BaseModel):
    trigger: str
    run: str
    started: str
    status: str


class AlertRow(BaseModel):
    text: str
    first_seen: str = Field(description="the id of the first run that had it")
    last_seen: str = Field(description="the id of the last run that had it")
    runs: int = Field(description="the number of runs that had it")


class Alerts(BaseModel):
    count: int = 0
    items: list[AlertRow] = Field(default_factory=list)
    more: int = 0


class Names(BaseModel):
    count: int = 0
    items: list[str] = Field(default_factory=list)
    more: int = 0


class OldSource(BaseModel):
    source: str
    name: str
    last: str
    age: int
    stale_days: int


class OldSources(BaseModel):
    count: int = 0
    items: list[OldSource] = Field(default_factory=list)
    more: int = 0


class Summary(BaseModel):
    """The summary as data. The operation adds `ok` and the old sources."""

    today: str
    newest: RunRow | None = None
    last_runs: list[RunRow] = Field(default_factory=list, description="the last run of each trigger, the newest first")
    cloud_days: int | None = Field(default=None, description="days since the last cloud run. None: the log has no "
                                   "cloud run")
    alerts_run: str = Field(default="", description="the run whose alerts are compared: the newest run that ran all "
                            "its steps")
    new: Alerts = Field(default_factory=Alerts)
    still: Alerts = Field(default_factory=Alerts)
    cleared: Alerts = Field(default_factory=Alerts)
    failed: Names = Field(default_factory=Names)
    skipped: Names = Field(default_factory=Names)
    not_due: Names = Field(default_factory=Names)
    not_due_logged: bool = Field(default=True, description="false: the newest run did not log the steps that were "
                                 "not due (bookbot's own runner does not), so `not_due` is empty because it is not "
                                 "known")
    fed_elsewhere: Names = Field(default_factory=Names, description="the steps whose data is gathered outside the "
                                 "pipeline (`fed_by`), as \"<step> fed by <who>\" (no brackets: <who> can have "
                                 "its own). They are not in `skipped` or "
                                 "`not_due`: a run has nothing to do for them")


class DueNow(BaseModel):
    trigger: str = Field(default="", description="the trigger of the newest run (cli when there is no run, as the "
                         "default of pipeline.plan)")
    steps: Names = Field(default_factory=Names, description="the steps that pipeline.plan with this trigger gives as "
                         "due today")


def _names(items: Iterable[str]) -> Names:
    items = list(items)
    return Names(count=len(items), items=items[:MAX_ITEMS], more=max(0, len(items) - MAX_ITEMS))


def _row(entry) -> RunRow:
    return RunRow(trigger=str(entry.meta.get("trigger", "")), run=str(entry.meta.get("run", "")),
                  started=str(entry.meta.get("started", "")), status=str(entry.meta.get("status", "")))


def alert_changes(entries: Iterable, patterns: Iterable = ()) -> dict[str, Alerts]:
    """The alerts of a run log by state: {"new", "still", "cleared"}. Each list has at most MAX_ITEMS items."""
    states = alerts.log_alert_state(list(entries), patterns)
    out = {}
    for name in ("new", "still", "cleared"):
        rows = [AlertRow(text=alerts.shorten(redact(a.text), 300), first_seen=a.first_seen, last_seen=a.last_seen, runs=a.count)
                for a in states if a.state == name]
        out[name] = Alerts(count=len(rows), items=rows[:MAX_ITEMS], more=max(0, len(rows) - MAX_ITEMS))
    return out


def summarize(entries: Iterable, today: dt.date, patterns: Iterable = (), fed: dict[str, str] | None = None) -> Summary:
    """The summary of a run log (the entries of bookbot.pipeline.status.log_entries). Pure. fed: step id -> who
    feeds it (`fed_by`). Such a step is listed in `fed_elsewhere`, and not as skipped or not due."""
    entries = list(entries)
    fed = fed or {}
    runs = alerts.sorted_runs(entries)
    out = Summary(today=str(today), fed_elsewhere=_names(f"{sid} fed by {who}" for sid, who in fed.items()))
    if not runs:
        return out
    last: dict[str, RunRow] = {}
    for e in runs:  # The oldest first: the last one of each trigger stays, in the order of these last runs.
        last.pop(str(e.meta.get("trigger", "")), None)
        last[str(e.meta.get("trigger", ""))] = _row(e)
    out.last_runs = [row for row in reversed(list(last.values()))][:MAX_ITEMS]
    # A run that was logged for another program (`partial: record`) has no steps of this pipeline.
    own = [e for e in runs if e.meta.get("partial") != "record"] or runs
    newest = own[-1]
    out.newest = _row(newest)
    cloud = [e.date for e in runs if str(e.meta.get("trigger", "")).startswith(CLOUD_PREFIX)]
    out.cloud_days = (today - max(cloud)).days if cloud else None
    compared = [e for e in runs if alerts.run_alerts(e.meta) is not None]
    out.alerts_run = str(compared[-1].meta.get("run", "")) if compared else ""
    changes = alert_changes(entries, patterns)
    out.new, out.still, out.cleared = changes["new"], changes["still"], changes["cleared"]
    steps = [e for e in entries if e.meta.get("kind") == "ingest-step" and e.meta.get("run") == newest.meta.get("run")]
    out.failed = _names(str(e.meta.get("step")) for e in steps if e.meta.get("status") == "failed")
    out.skipped = _names(str(e.meta.get("step")) for e in steps
                         if e.meta.get("status") == "skipped" and str(e.meta.get("step")) not in fed)
    out.not_due = _names(x for x in str(newest.meta.get("not_due", "")).split(",") if x and x.strip() not in fed)
    out.not_due_logged = "not_due" in newest.meta
    return out


def _listed(title: str, group, line) -> list[str]:
    if not group.count:
        return []
    shown = group.items[:TEXT_ITEMS]
    rest = group.count - len(shown)
    return [f"{title} ({group.count}):", *[f"- {line(x)}" for x in shown], *([f"- and {rest} more"] if rest else [])]


def render(s: Summary, old: OldSources, due: DueNow | None = None) -> str:
    """The summary as plain lines (about 15)."""
    lines = [f"Morning summary {s.today}"]
    if s.newest is None:
        return "\n".join([*lines, "The run log has no run."])
    lines.append(f"Newest run: {s.newest.run} ({s.newest.trigger}), {s.newest.status}, started {s.newest.started}")
    lines.append("Last run of each trigger: " + "; ".join(f"{r.trigger} {r.run} {r.status}" for r in s.last_runs))
    lines.append("Last cloud run: " + ("none in the run log" if s.cloud_days is None else f"{s.cloud_days} days ago"))
    lines += _listed("New alerts", s.new, lambda a: a.text)
    lines += _listed("Cleared alerts", s.cleared, lambda a: a.text)
    if not s.new.count and not s.cleared.count:
        lines.append("No new alert and no cleared alert.")
    lines.append(f"Alerts that stay: {s.still.count}" + (
        f" (the oldest since run {min(a.first_seen for a in s.still.items)})" if s.still.items else ""))
    for title, group in (("Failed steps", s.failed), ("Skipped steps", s.skipped), ("Steps not due", s.not_due)):
        if group is s.not_due and not s.not_due_logged:
            lines.append(f"{title}: not in the run log")
            continue
        lines.append(f"{title}: " + (", ".join(group.items) + (f" and {group.more} more" if group.more else "") if group.count else "none"))
    if s.fed_elsewhere.count:
        lines.append("Fed elsewhere, never due: " + "; ".join(s.fed_elsewhere.items)
                     + (f" and {s.fed_elsewhere.more} more" if s.fed_elsewhere.more else ""))
    if due is not None:
        lines.append(f"Due now for {due.trigger or 'any trigger'} (as pipeline.plan --trigger "
                     f"{due.trigger or chr(34) * 2}): " + (
            ", ".join(due.steps.items) + (f" and {due.steps.more} more" if due.steps.more else "")
            if due.steps.count else "none"))
    lines += _listed("Old sources", old, lambda x: f"{x.name} (last {x.last}, {x.age} days, limit {x.stale_days})")
    if not old.count:
        lines.append("Old sources: none")
    return "\n".join(lines)


class MorningIn(BaseModel):
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")
    today: str | None = Field(None, description="the day of the summary, YYYY-MM-DD (default: today)")


class MorningOut(Summary):
    ok: bool
    old_sources: OldSources = Field(default_factory=OldSources)
    due_now: DueNow = Field(default_factory=DueNow, description="the steps due now for the trigger of the newest run: "
                            "the same computation as pipeline.plan with `trigger`")
    text: str = ""


@op("pipeline.morning", MorningIn, MorningOut)
def pipeline_morning(inp: MorningIn) -> MorningOut:
    """Give the morning summary of the refresh: the last runs, the alerts that changed, the steps that failed and the old sources. It reads files only."""
    folder, pipeline = _load(inp.root)
    today = date_of(inp.today, "today") if inp.today else dt.date.today()
    has_log = bool(pipeline.pipeline.log or pipeline.pipeline.log_dir)
    summary = summarize(status.pipeline_log_entries(pipeline, folder) if has_log else [], today,
                        fed={s.id: s.fed_by for s in pipeline.steps if s.fed_by})
    rows = [OldSource(source=s.id, name=s.name, last=s.last, age=s.age or 0, stale_days=s.stale_days or 0)
            for s in status.source_status(pipeline, folder, today) if s.state == "old"]
    old = OldSources(count=len(rows), items=rows[:MAX_ITEMS], more=max(0, len(rows) - MAX_ITEMS))
    trigger = (summary.newest.trigger if summary.newest else "") or "cli"  # No run: as pipeline.plan, cli.
    plan = _plan(folder, pipeline, today, trigger=trigger or None)
    due = DueNow(trigger=trigger, steps=_names(d.step for d in plan.due))
    return MorningOut(ok=True, old_sources=old, due_now=due, text=render(summary, old, due), **summary.model_dump())
