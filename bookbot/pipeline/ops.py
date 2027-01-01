"""The pipeline operations: the plan, the status and the start of a refresh. Importing this module registers them."""

import datetime as dt
import os
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from bookbot.config import find_root, names_of
from bookbot.dates import date_of
from bookbot.ops import OpError, op
from bookbot.pipeline import runlock, status
from bookbot.pipeline.alerts import shorten
from bookbot.pipeline.due import plan
from bookbot.pipeline.sources import SOURCES_NAME, Pipeline, load_pipeline

TRIGGERS = ("cli", "button", "mcp", "api")


def _load(root: str | None) -> tuple[Path, Pipeline]:
    folder = find_root(Path(root) if root else None)
    path = folder / SOURCES_NAME
    if not path.is_file():
        raise OpError(f"no {SOURCES_NAME} in {folder}")
    return folder, load_pipeline(path)


class DueStep(BaseModel):
    step: str
    reason: str
    fetch_days: int = 0


class StaleSource(BaseModel):
    source: str
    name: str
    age: int
    stale_days: int
    how: str


class PlanIn(BaseModel):
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")
    today: str | None = Field(None, description="the day to plan for, YYYY-MM-DD (default: today)")
    trigger: str = Field("cli", description="plan for a run of this trigger (cli, button, mcp, api, or the trigger "
                         "of another runner such as cloud-daily): a step whose `triggers` do not name it is not due. "
                         "Default: cli, the person who runs the command (a tool plans for mcp, a button for button). "
                         "Empty: any trigger")


class PlanOut(BaseModel):
    ok: bool
    today: str
    trigger: str = Field("", description="the trigger of the plan; empty: any trigger")
    due: list[DueStep]
    not_due: int
    not_due_steps: list[DueStep] = Field(default_factory=list, description="the steps that are not due, with the "
                                         "reason (for example \"fed by the mail agent\")")
    gaps: list[str]
    stale: list[StaleSource]
    running: bool


def _plan(folder: Path, pipeline: Pipeline, today: dt.date, only: list[str] | None = None, everything: bool = False,
          trigger: str | None = None) -> PlanOut:
    """The plan. only, everything and trigger as in bookbot.pipeline.due.plan: a dry run of pipeline.execute gives
    them, so that it shows the steps that the real run would run."""
    has_log = bool(pipeline.pipeline.log or pipeline.pipeline.log_dir)
    rows = plan(pipeline, status.pipeline_last_good_runs(pipeline, folder) if has_log else {}, today, only=only,
                everything=everything, trigger=trigger)
    # An old source has an age and a stale_days (status.source_status): `or 0` only narrows the type.
    old = [StaleSource(source=s.id, name=s.name, age=s.age or 0, stale_days=s.stale_days or 0, how=s.how)
           for s in status.source_status(pipeline, folder, today) if s.state == "old"]
    gaps = [f"{r.step}: lines from {r.gap[0]} to {r.gap[1]} may be missing. Fill them by an export."
            for r in rows if r.gap]
    return PlanOut(ok=True, today=str(today), trigger=trigger or "", due=[DueStep(step=r.step, reason=r.reason, fetch_days=r.fetch_days)
                                                   for r in rows if r.due],
                   not_due=sum(1 for r in rows if not r.due),
                   not_due_steps=[DueStep(step=r.step, reason=r.reason) for r in rows if not r.due], gaps=gaps, stale=old,
                   running=status.running(status.read_state(pipeline, folder), status.state_dir(pipeline, folder)))


@op("pipeline.plan", PlanIn, PlanOut, ui="Refresh plan")
def pipeline_plan(inp: PlanIn) -> PlanOut:
    """Show the steps that are due and the sources with old data. It reads files only: no fetch, no write."""
    folder, pipeline = _load(inp.root)
    return _plan(folder, pipeline, date_of(inp.today, "today") if inp.today else dt.date.today(),
                 trigger=inp.trigger or None)  # "": any trigger.


class StatusIn(BaseModel):
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class StatusOut(BaseModel):
    ok: bool
    running: bool
    run: str = ""
    trigger: str = ""
    started: str = ""
    phase: str = ""
    status: str = ""
    commit: str = Field(default="", description="the short sha of the commit of the run. From the run log: the "
                        "commit that added its entry, or `` when git here does not know it (the note says so)")
    steps: dict[str, int] = Field(default_factory=dict, description="the number of steps for each status")
    failed: list[str] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    source: str = Field("", description="where the result comes from: `state` (the status file of this machine), "
                        "`run log` (no status file here: the newest run of the run log in git), or `` (no run)")
    note: str = Field(default="", description="a plain line when there is no status file on this machine")


def _from_log(folder: Path, pipeline: Pipeline) -> StatusOut:
    """No status file on this machine (a new clone, a cloud session): the newest run of the run log in git."""
    from bookbot.pipeline import alerts

    log = pipeline.pipeline.log or pipeline.pipeline.log_dir
    entries = status.pipeline_log_entries(pipeline, folder) if log else []
    runs = alerts.sorted_runs(entries)
    runs = [e for e in runs if e.meta.get("partial") != "record"] or runs
    if not runs:
        return StatusOut(ok=False, running=False, source="", note="no run recorded: no status file on this machine, "
                         f"and no run in the run log{f' ({log})' if log else ''}")
    meta = runs[-1].meta
    run, result = str(meta.get("run", "")), str(meta.get("status", ""))
    started = str(meta.get("started", "")) or str(runs[-1].date)
    steps = [e.meta for e in entries if e.meta.get("kind") == "ingest-step" and str(e.meta.get("run", "")) == run]
    counts: dict[str, int] = {}
    for s in steps:
        counts[str(s.get("status", ""))] = counts.get(str(s.get("status", "")), 0) + 1
    commit, unknown = str(meta.get("committed", "")), ""
    if commit == status.THIS_COMMIT:  # The log's word for the commit that holds the entry: ask git which one.
        commit = status.log_commit(meta.get("filename") or folder / log, run)
        unknown = "" if commit else "; its commit is not known here (a shallow clone, or not committed)"
    return StatusOut(ok=result.startswith("ok"), running=False, run=run, trigger=str(meta.get("trigger", "")),
                     started=started, phase="done", status=result, commit=commit,
                     steps=counts, failed=[str(s.get("step")) for s in steps if s.get("status") == "failed"],
                     alerts=[alerts.shorten(a, 200) for a in (alerts.run_alerts(meta) or [])][:10], source="run log",
                     note=f"no status file on this machine; the last run in the run log ({log}): {run} at {started}, "
                     f"{result or 'no status'}{unknown}")


@op("pipeline.status", StatusIn, StatusOut, ui="Refresh status")
def pipeline_status(inp: StatusIn) -> StatusOut:
    """Show the refresh in progress, or the result of the last one: from the status file of this machine, else from
    the newest run of the run log. With neither, ok is false and the note says that no run is recorded."""
    folder, pipeline = _load(inp.root)
    state = status.read_state(pipeline, folder)
    if not state:
        return _from_log(folder, pipeline)
    live = status.running(state, status.state_dir(pipeline, folder))
    counts: dict[str, int] = {}
    for s in state.get("steps", []):
        counts[s.get("status", "")] = counts.get(s.get("status", ""), 0) + 1
    result = str(state.get("status", ""))
    return StatusOut(ok=live or not result or result.startswith("ok"), running=live, run=str(state.get("run", "")),
                     trigger=str(state.get("trigger", "")), started=str(state.get("started", "")),
                     phase=str(state.get("phase", "")), status=result, commit=str(state.get("commit", "")),
                     steps=counts, failed=[s["id"] for s in state.get("steps", []) if s.get("status") == "failed"],
                     alerts=[shorten(str(a), 200) for a in state.get("alerts", [])][:10], source="state")


class RunIn(BaseModel):
    dry_run: bool = True
    trigger: str = Field("cli", description="who starts the run: cli, button, mcp or api")
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class RunOut(BaseModel):
    ok: bool
    started: bool
    pid: int = 0
    message: str = ""
    plan: PlanOut | None = None


@op("pipeline.run", RunIn, RunOut, writes=True, ui="Refresh", confirm="REFRESH")
def pipeline_run(inp: RunIn) -> RunOut:
    """Start a refresh of the books in the background: fetch, checks, commit. A dry run shows the plan only.

    The run command of sources.yaml does the work. It undoes its files if a check fails. Follow it with
    pipeline.status."""
    folder, pipeline = _load(inp.root)
    if inp.trigger not in TRIGGERS:
        raise OpError(f"trigger is one of {', '.join(TRIGGERS)}")
    if inp.dry_run:
        return RunOut(ok=True, started=False, message="dry run: nothing started", plan=_plan(folder, pipeline, dt.date.today()))
    try:
        pid = status.start(pipeline, folder, inp.trigger)
    except (status.RunBusy, status.RunNotStarted) as e:
        return RunOut(ok=False, started=False, message=str(e))
    return RunOut(ok=True, started=True, pid=pid, message="started. Follow it with pipeline.status.")


class ExecuteIn(BaseModel):
    dry_run: bool = True
    commit: bool = Field(False, description="commit the files on the allowlist after the checks pass")
    only: list[str] = Field(default_factory=list, description="run these steps only, due or not")
    everything: bool = Field(False, description="run each scheduled step, due or not")
    trigger: str = Field("cli", description="who starts the run: cli, button, mcp or api")
    scheduled: bool = Field(False, description="a scheduler starts it (schedule.render writes this): do nothing on a "
                                               "day that had its morning check in the household server")
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class StepPreview(BaseModel):
    """What a due step would do: the dry run of a connector that reads local files (csv, ofx)."""

    step: str
    connector: str
    summary: str = Field("", description="one sentence in plain words")
    new: int = 0
    files: list[str] = Field(default_factory=list, description="the files that would change")
    new_lines: str = Field("", description="the start of the text that the real run would add")
    waits: int = Field(0, description="all the lines that would wait for a decision")
    alerts: list[str] = Field(default_factory=list)
    would_fail: bool | None = Field(None, description="true: the checks fail on a copy with the new lines")
    check_errors: list[str] = Field(default_factory=list)


class ExecuteOut(BaseModel):
    ok: bool
    run: str = ""
    status: str = ""
    steps: dict[str, str] = Field(default_factory=dict, description="step id -> ok, failed or skipped")
    checks: list[dict] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    needs_decision: list[dict] = Field(default_factory=list, description="lines that wait for a decision (at most 50)")
    waiting_total: int = Field(default=0, description="all the new lines that wait for a decision")
    commit: str = ""
    result_line: str = ""
    plan: PlanOut | None = None
    would_commit: bool = Field(default=False, description="a dry run: the real run commits after the checks pass")
    summary: str = Field("", description="in plain words: a dry run, what the real run would do; a real run, the "
                                         "new lines, the lines that wait and the commit")
    previews: list[StepPreview] = Field(default_factory=list, description="a dry run: the new lines of each due "
                                        "step that reads local files (csv, ofx). The summary names the other steps")


@op("pipeline.execute", ExecuteIn, ExecuteOut, writes=True, confirm="REFRESH")
def pipeline_execute(inp: ExecuteIn) -> ExecuteOut:
    """Run the pipeline now and wait for it: the due steps, the checks, then the commit if asked. For a scheduler
    and the command line. A dry run shows the plan of this run (with `only`, `everything` and `trigger`) and
    whether it would commit. To start a run in the background, use pipeline.run."""
    from bookbot.pipeline import runner

    folder, pipeline = _load(inp.root)
    if inp.trigger not in TRIGGERS:
        raise OpError(f"trigger is one of {', '.join(TRIGGERS)}")
    unknown = [s for s in inp.only if s not in {x.id for x in pipeline.steps}]
    if unknown:
        raise OpError(f"no step {', '.join(unknown)}. Steps: {', '.join(x.id for x in pipeline.steps)}")
    if inp.dry_run:
        planned = _plan(folder, pipeline, dt.date.today(), only=inp.only or None, everything=inp.everything,
                        trigger=inp.trigger)
        found = [(d.step, _preview(folder, pipeline, d)) for d in planned.due]
        previews = [p for _, p in found if isinstance(p, StepPreview)]
        failing = any(p.would_fail for p in previews)
        return ExecuteOut(ok=not failing, status="dry run: nothing ran", would_commit=inp.commit, plan=planned,
                          previews=previews, summary=_summary(found, inp.commit),
                          alerts=list(dict.fromkeys(a for p in previews for a in p.alerts))[:20])
    if pipeline.pipeline.engine != "bookbot":
        raise OpError("this repo runs its pipeline with its own command (sources.yaml, pipeline.command). "
                      "Use pipeline.run to start it.")
    if inp.scheduled and _checked_today(folder, pipeline):
        why = "not run: the morning check of the household pages was today"
        return ExecuteOut(ok=True, status=why, summary=f"Nothing ran ({why}).", result_line=runner.result_line(
            {}, "", "", [s.id for s in pipeline.steps], names_of(folder).result_prefix))
    # A background run holds this lock for its own command, and says so in the environment.
    if os.environ.get(runlock.BACKGROUND_ENV) != "1" and status.run_lock_held(status.state_dir(pipeline, folder)):
        why = "not run: ledger busy"
        return ExecuteOut(ok=False, status=why, summary=f"Nothing ran ({why}): another refresh is in progress.",
                          result_line=runner.result_line({}, f"{why}. Another refresh is in progress", "", [],
                                                         names_of(folder).result_prefix))
    lines: list[str] = []
    r = runner.run(folder, pipeline, runner.Options(trigger=inp.trigger, commit=inp.commit, only=inp.only or None,
                                                    everything=inp.everything), say=lines.append)
    return ExecuteOut(ok=r.ok, run=r.run, status=r.status, steps={s["id"]: s["status"] for s in r.steps},
                      checks=r.checks, alerts=r.alerts[:20], needs_decision=r.needs_decision[:50],
                      waiting_total=waiting_total(r), commit=r.commit, result_line=r.result_line,
                      summary=run_summary(r))


def _checked_today(folder: Path, pipeline: Pipeline) -> bool:
    """True when the household server had its morning check today: from its state folder, or from the run log, which
    other computers have too."""
    from bookbot.pipeline import autocheck

    today, has_log = dt.date.today(), bool(pipeline.pipeline.log or pipeline.pipeline.log_dir)
    return autocheck.ran_on(folder / names_of(folder).lock_dir, today) or has_log and any(
        e.date == today and e.meta.get("kind") == "ingest-run" and e.meta.get("trigger") == "morning"
        for e in status.pipeline_log_entries(pipeline, folder))


def waiting_total(r) -> int:
    """The lines of a run that wait for a decision: the total of its steps, never less than its list."""
    return max(int(getattr(r, "waiting_total", 0) or 0), len(r.needs_decision))


def run_summary(r) -> str:
    """A real run in plain words: the steps, the new lines, the lines that wait, the checks and the commit. Pure."""
    not_saved = getattr(r, "not_saved", "")
    if not_saved:
        left = list(getattr(r, "not_back", []))
        names = ", ".join(left[:5]) + (f" and {len(left) - 5} more" if len(left) > 5 else "")
        back = (f"Not every file is as it was before: look at {names}. The other files are back" if left else
                "Every file is back as it was")
        return f"Nothing was saved: {not_saved.rstrip('.')}. {back}, and the next run reads the same lines again."
    if not r.steps:
        return f"No step was due, so none ran ({r.status})."
    new = sum(int(s.get("counts", {}).get("new", 0) or 0) for s in r.steps)
    failed = [s["id"] for s in r.steps if s.get("status") == "failed"]
    text = (f"Ran {len(r.steps)} step{'s' if len(r.steps) != 1 else ''} ({r.status}): "
            f"{new} new line{'s' if new != 1 else ''} added")
    waiting = waiting_total(r)
    held = min(waiting, sum(int(s.get("counts", {}).get("suspect", 0) or 0) for s in r.steps))
    if waiting > held:
        text += f", {waiting - held} waiting for a decision (review.list)"
    if held:
        text += f", {held} possible duplicate{'s' if held > 1 else ''} waiting for a decision (not in the books yet)"
    text += "" if waiting else ", none waiting for a decision"
    if failed:
        text += f". Failed: {', '.join(failed)}"
    bad = [c.get("check", c.get("name", "?")) for c in r.checks if not c.get("ok", True)]
    text += f". The checks fail ({', '.join(map(str, bad[:3]))}): nothing was kept" if bad else ""
    text += f". Commit {r.commit}." if r.commit else (". No commit." if r.ok else ".")
    return text


def _preview(folder: Path, pipeline: Pipeline, due: DueStep) -> StepPreview | str:
    """The dry run of one due step, when its connector reads local files only. It writes nothing and keeps no
    snapshot; the checks run on a temporary copy with the new lines. Another step is not run: then the reason."""
    from bookbot.connectors import ConnectorError, load_connector
    from bookbot.connectors.run import run_step
    from bookbot.write.lock import LedgerBusy

    step = pipeline.step(due.step)
    if not step.connector:
        return "a command, not run in a dry run"
    try:
        cls = load_connector(step.connector, folder)
    except ConnectorError as e:
        return str(e)[:300]
    if not getattr(cls, "offline", False):
        return "it fetches from the network, not in a dry run"
    try:
        out = run_step(folder, pipeline, step, due.fetch_days or step.window.days, dry_run=True, save=False)
    except (ConnectorError, LedgerBusy, OSError, ValueError) as e:
        return f"no preview: {e}"[:300]
    r = out.report
    return StepPreview(step=step.id, connector=step.connector, summary=r["summary"], new=r.get("new", 0),
                       files=out.files if r.get("new") else [], new_lines=r.get("new_lines", ""),
                       waits=r.get("waiting_total", 0), alerts=r.get("alerts", [])[:20],
                       would_fail=out.would_fail, check_errors=out.check_errors)


def _summary(found: list[tuple[str, StepPreview | str]], commit: bool) -> str:
    """What a real run would do, in plain words. Pure."""
    if not found:
        return "Dry run: nothing changed. No step is due: a real run would run none."
    text = (f"Dry run: nothing changed. A real run would run {', '.join(s for s, _ in found)}, then the checks"
            + (", then commit if they pass." if commit else ", with no commit."))
    for step, p in found:
        text += " " + (p.summary if isinstance(p, StepPreview) else f"{step}: not previewed ({p}).")
    if any(isinstance(p, StepPreview) and p.would_fail for _, p in found):
        text += " So the real run would be undone: fix the step first."
    return text


class RecordIn(BaseModel):
    step: str = Field(description="id of the step in sources.yaml to record completion for")
    status: Literal["ok", "failed", "skipped"] = "ok"
    trigger: str = Field("external", description="who ran the external step (e.g. external, agent, manual)")
    counts: dict[str, int | float] = Field(default_factory=dict)
    message: str = ""
    seconds: int = Field(0, ge=0)
    summary: str = ""
    dry_run: bool = True
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class RecordOut(BaseModel):
    ok: bool
    dry_run: bool
    run: str
    step: str
    status: str
    files: list[str] = Field(default_factory=list)
    entry: str = ""


@op("pipeline.record", RecordIn, RecordOut, writes=True, confirm="RECORD")
def pipeline_record(inp: RecordIn) -> RecordOut:
    """Record completion of an external or fed_by step in the pipeline run log (with partial: "record").

    A dry run previews the rendered ledger entry without writing. A real write takes the ledger lock and writes via
    ``log_dir`` / ``log_copies`` / ``log`` according to sources.yaml."""
    from bookbot.pipeline import runner
    from bookbot.write.lock import LedgerBusy, ledger_lock

    folder, pipeline = _load(inp.root)
    cfg = pipeline.pipeline
    if not (cfg.log or cfg.log_dir):
        raise OpError("no pipeline.log or pipeline.log_dir configured in sources.yaml")
    try:
        step = pipeline.step(inp.step)
    except KeyError:
        raise OpError(f"no step {inp.step!r}. Steps: {', '.join(s.id for s in pipeline.steps)}") from None
    safe_trigger = runner._safe_trigger(inp.trigger)
    summary = inp.summary or f"recorded {step.id}: {inp.status}"
    copy_dirs = [folder / c for c in cfg.log_copies if not c.endswith(".beancount")]

    def _build_record() -> tuple[str, str, dict, dict, str]:
        now = dt.datetime.now().astimezone()
        base_rid = now.strftime("%Y%m%d-%H%M%S")
        rid = base_rid
        filename = ""
        if cfg.log_dir:
            candidate = f"{base_rid}-{safe_trigger}.beancount"
            n = 1
            while (folder / cfg.log_dir / candidate).exists() or any((d / candidate).exists() for d in copy_dirs):
                n += 1
                candidate = f"{base_rid}-{n}-{safe_trigger}.beancount"
            rid = f"{base_rid}-{n}" if n > 1 else base_rid
            filename = candidate
        run_rec = {
            "id": rid,
            "started": now.isoformat(timespec="seconds"),
            "trigger": inp.trigger,
            "status": inp.status,
            "seconds": inp.seconds,
            "commit": "",
            "summary": summary,
            "partial": "record",
        }
        step_rec = {
            "id": step.id,
            "name": step.name,
            "status": inp.status,
            "seconds": inp.seconds,
            "counts": dict(inp.counts),
            "message": inp.message,
        }
        return rid, filename, run_rec, step_rec, runner.log_entries(run_rec, [step_rec])

    if inp.dry_run:
        rid, _, _, _, entry_text = _build_record()
        return RecordOut(ok=True, dry_run=True, run=rid, step=step.id, status=inp.status, files=[], entry=entry_text)
    try:
        with ledger_lock(folder, wait=30, purpose=f"pipeline.record ({step.id})"):
            rid, filename, run_rec, step_rec, entry_text = _build_record()
            files = runner.write_pipeline_log(folder, cfg, run_rec, [step_rec], filename=filename)
    except LedgerBusy as e:
        raise OpError(f"{e} Try again when it is done. Nothing was written") from None
    return RecordOut(ok=True, dry_run=False, run=rid, step=step.id, status=inp.status, files=files, entry=entry_text)


class ScheduleIn(BaseModel):
    format: Literal["", "windows", "macos"] = Field("", description="windows, macos: the definition that opens your "
                                                    "books at sign-in, and how to add and remove it. Empty: the files "
                                                    "of a daily refresh")
    book: str = Field("", description="windows, macos: the book id (default: the only book)")
    port: int = Field(5077, ge=1024, le=65535, description="windows, macos: the port of the books")
    user: str = Field("", description="windows: who signs in, COMPUTER\\name (default: the person of this session)")
    workdir: str = Field("", description="the folder of the repo on the machine that runs it (default: the repo root)")
    label: str = Field("books.refresh", description="the launchd label")
    log: str = Field("", description="the log file of the launchd job (default: ~/Library/Logs/<label>.log, a folder "
                                     "that macOS has for each user; launchd does not make a folder)")
    utc_offset: int = Field(0, description="hours from local time to UTC, for GitHub Actions (5 for UTC-5)")
    weekly_only: bool = Field(True, description="GitHub Actions: run on the weekly day only")
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class ScheduleOut(BaseModel):
    ok: bool
    crontab: str = ""
    launchd: str = ""
    github_actions: str = ""
    routine_prompt: str = ""
    windows: str = Field(default="", description="the task of the Windows Task Scheduler (save it as UTF-16)")
    windows_task: str = Field(default="", description="the headless daily Windows Task Scheduler XML for pipeline.execute")
    macos: str = Field(default="", description="the LaunchAgent of macOS")
    add: list[str] = Field(default_factory=list, description="how to add it: this operation adds nothing")
    remove: list[str] = Field(default_factory=list, description="how to remove it")
    notes: list[str] = Field(default_factory=list, description="what to check before you use the files")


def _full_path(argv: list[str]) -> tuple[list[str], str]:
    """The command with the full path of its program, from the PATH of this process (cron and launchd have no PATH
    of a shell). And a note: which path, or that none was found."""
    if not argv or "/" in argv[0]:
        return argv, ""
    found = shutil.which(argv[0])
    if found is None:
        return argv, (f"`{argv[0]}` is not on the PATH here: the crontab line and the plist call it with no path. "
                      "Write its full path on the machine that runs them.")
    path = str(Path(found).absolute())
    return [path, *argv[1:]], (f"The crontab line and the plist call {path} (found on the PATH here). On another "
                               "machine, check the path.")


@op("schedule.render", ScheduleIn, ScheduleOut)
def schedule_render(inp: ScheduleIn) -> ScheduleOut:
    """Give the scheduler files for the pipeline: a crontab line, a launchd plist, a GitHub Actions workflow and
    the prompt of a cloud routine. They come from sources.yaml. It writes no file: put each text where it belongs.

    The crontab line and the plist call the program of the command by its full path, found on the PATH of this
    process (`notes` says which). The workflow and the routine keep the command as it is. With format: the definition
    that opens the books when the person signs in to Windows or macOS."""
    from bookbot.pipeline import schedule

    if inp.format:
        return _sign_in(inp)
    folder, pipeline = _load(inp.root)
    workdir = inp.workdir or str(folder)
    plain = schedule.scheduled(pipeline.pipeline.argv())
    argv, note = _full_path(plain)
    log = inp.log or str(Path.home() / "Library" / "Logs" / f"{inp.label}.log")
    return ScheduleOut(ok=True, crontab=schedule.crontab(pipeline, workdir, argv),
                       launchd=schedule.launchd(pipeline, inp.label, workdir, log, argv),
                       windows_task=schedule.windows_task(pipeline, workdir, user=inp.user),
                       notes=[n for n in (note, f"The plist writes its log to {log}. Its folder must exist.") if n],
                       github_actions=schedule.github_actions(pipeline, weekly_only=inp.weekly_only, argv=plain,
                                                              utc_offset=inp.utc_offset),
                       routine_prompt=schedule.routine_prompt(pipeline, names_of(folder).result_prefix, plain))


def _sign_in(inp: ScheduleIn) -> ScheduleOut:
    from bookbot import launch
    from bookbot.pipeline import schedule

    system = "win32" if inp.format == "windows" else "darwin"
    root = find_root(Path(inp.root) if inp.root else None).resolve()
    try:
        book = launch.pick_book(root, inp.book).id
        text = launch.sign_in_text(root, book, inp.port, system, user=inp.user, workdir=inp.workdir)
    except launch.LaunchError as e:
        raise OpError(str(e)) from None
    more = f" --book {book}" if inp.book else ""
    ours = [f"bookbot shortcut --sign-in{more} --no-dry-run", f"bookbot shortcut --sign-in{more} --remove --no-dry-run"]
    if system == "win32":
        by_hand = f'schtasks /Create /TN "{schedule.TASK}" /XML FILE.xml'
        return ScheduleOut(ok=True, windows=text, add=[ours[0], by_hand],
                           remove=[ours[1], f'schtasks /Delete /TN "{schedule.TASK}" /F'],
                           notes=["Nothing was added. The task runs as you, not as an administrator, and opens no "
                                  "window."])
    path = f"~/Library/LaunchAgents/{schedule.AGENT}.plist"
    return ScheduleOut(ok=True, macos=text, add=[ours[0], f"launchctl bootstrap gui/$(id -u) {path}"],
                       remove=[ours[1], f"launchctl bootout gui/$(id -u)/{schedule.AGENT}"],
                       notes=[f"Nothing was added. The file goes to {path}."])
