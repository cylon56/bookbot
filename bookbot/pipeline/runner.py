"""The run of a pipeline, as one transaction. No part calls a model.

  1. Take the ledger lock.
  2. Preflight: the code tests. A failure stops the run: nothing was imported, so there is nothing to undo.
  3. Run each step that is due, in order. A failed step is logged and the next steps still run. One retry, but
     not after a timeout. A step that prints {"skipped": true} in its last JSON line did not do its work.
  4. Data checks: check.all (each book loads, the locks hold, the closed years match), then the check commands.
     If one fails, every file that the run made is put back, and only the log stays. When a balance entry fails and
     a step posted a late line before it (`late_lines` in its report), a LIKELY CAUSE alert of that step names it.
  5. Log the run (ingest-run and ingest-step entries).
  6. With commit: stage only the files on the allowlist, run the pre-commit command, commit, and push if set. When
     the pre-commit command or the commit fails, the run unstages its files and puts every file back, as after a
     failed check: only the log stays, it says that no commit was made, and the next run imports the same lines.
A file that had changes before the run has the same bytes after a failed run: copies are kept (gitfiles.Saved). When a
file that no step may write was saved again during the run, its newer bytes go into the state folder first (KEPT), and
an alert names the copy: a restore never throws away the work of a person.
  7. Return a report, and one fixed result line for a scheduler or a routine to copy.
"""

import contextlib
import datetime as dt
import json
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from bookbot import ops
from bookbot.bean import quote
from bookbot.config import names_of
from bookbot.generated import ignored_folder, replace_bytes, write_generated
from bookbot.pipeline import gitfiles, proc, status
from bookbot.pipeline.due import plan
from bookbot.pipeline.sources import Pipeline, Step
from bookbot.security import redact
from bookbot.write.lock import LedgerBusy, held_names, ledger_lock

RUN_START = re.compile(r'^\d{4}-\d{2}-\d{2} custom "ingest-run" ', re.M)
LOG_HEADER = "; Ingestion runs (bookbot.pipeline.runner). Generated: do not edit.\n"
KEPT = "kept"  # The folder in the state folder for the newer bytes of a file that a restore wrote over.
COMMIT_TIMEOUT = 600  # Seconds for git commit (its hooks and the signing run in it), as in bookbot.edit.core.
Sh = Callable[..., tuple[int, str]]


@dataclass
class Options:
    trigger: str = "cli"
    commit: bool = False
    only: list[str] | None = None  # These steps, due or not.
    everything: bool = False  # Each scheduled step, due or not.
    checks: bool = True
    today: dt.date | None = None
    now: dt.datetime | None = None


@dataclass
class Report:
    ok: bool
    run: str
    status: str
    steps: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    needs_decision: list[dict] = field(default_factory=list)
    waiting_total: int = 0  # The lines that wait after all the steps, also those that a step left out of its list.
    commit: str = ""
    result_line: str = ""
    not_saved: str = ""  # In plain words: why the commit that was asked for was not made (the files went back).
    not_back: list[str] = field(default_factory=list)  # The files that are not as before that, with the index.


def last_json(out: str) -> dict:
    """The last line of an output that is a JSON object: the report of a step."""
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                value = json.loads(line)
            except ValueError:
                return {}
            return value if isinstance(value, dict) else {}
    return {}


def summary_line(out: str) -> str:
    """The last line of an output that says something: not the JSON line, and not a "warning:" line."""
    lines = [x.strip() for x in out.splitlines() if x.strip() and not x.strip().startswith("{")]
    real = [x for x in lines if not x.startswith("warning:")]
    return redact((real or lines)[-1])[:300] if lines else ""


def step_report(step: Step, code: int, out: str, seconds: float) -> dict:
    """The result of one step. Pure. The step contract: the last JSON line of the output can have counts,
    `skipped` (true: the step did not do its work), `alerts` (a list of texts), `needs_decision` (a list of
    {kind, text} or {id, kind, draft, basis} items for a person or an agent), `waiting_total` (the true number of them,
    when the step cuts its list; no such number: the list counts) and `late_lines` (a connector step: the new lines
    dated before a balance entry of the book). The result keeps at most NEEDS_MAX items of needs_decision. waiting_total
    is not one of the counts: those go into the run log."""
    from bookbot.connectors.post import NEEDS_MAX

    data = last_json(out)
    state = "failed" if code != 0 else "skipped" if data.get("skipped") else "ok"
    alerts = sorted({redact(str(a)) for a in data.get("alerts") or []})
    needs = [d for d in data.get("needs_decision") or [] if isinstance(d, dict)]
    total = data.get("waiting_total")
    waiting = max(total, len(needs)) if isinstance(total, int) and not isinstance(total, bool) else len(needs)
    counts = {k: v for k, v in data.items()
              if isinstance(v, (int, float)) and not isinstance(v, bool) and k != "waiting_total"}
    error = summary_line(out) if code != 0 else ""
    message = " | ".join([error, *alerts] if error else alerts)[:400]
    late = [d for d in data.get("late_lines") or [] if isinstance(d, dict)]
    return {"id": step.id, "name": step.name, "status": state, "seconds": round(seconds), "counts": counts,
            "message": message, "alerts": alerts, "error": error, "needs_decision": needs[:NEEDS_MAX],
            "waiting_total": waiting,
            "late_lines": late}


def name_late_lines(steps: list[dict], results: list[dict]) -> list[str]:
    """After check.all failed: a LIKELY CAUSE alert for each failed balance entry and a late line of a step before
    it. The alert goes to the step too: its alerts, and the start of its message. results: the rows of check.all."""
    from bookbot.connectors.post import late_line_causes

    failed = [b for r in results if not r.get("ok") for b in (r.get("data") or {}).get("balance_failed", [])]
    out: list[str] = []
    for s in steps:
        causes = [redact(c) for c in late_line_causes(s.get("late_lines") or [], failed, s["id"])]
        if causes:  # First in the message: it is cut at 400 characters.
            s["message"] = " | ".join(x for x in (s["error"], *causes, *s["alerts"]) if x)[:400]
            s["alerts"] = [*s["alerts"], *causes]
            out += causes
    return out


def connector_command(root: Path, step: Step, days: int) -> list[str]:
    """The command of a connector step: the connector runs in its own process, as any other step. It reads its
    options from sources.yaml and its secret itself (see bookbot.connectors.run)."""
    return [sys.executable, "-m", "bookbot.connectors.run", "--root", str(root), "--step", step.id,
            "--days", str(days or step.window.days)]


def with_days(cmd: list[str], days: int) -> list[str]:
    """The command with the value after --days replaced. No --days: the command as it is."""
    out = list(cmd)
    if "--days" in out[:-1]:
        out[out.index("--days") + 1] = str(days)
    return out


def result_line(failed: dict[str, str], problem: str, commit: str, skipped: list[str],
                prefix: str = "REFRESH RESULT:") -> str:
    """The last line of a run, in one fixed form:
    REFRESH RESULT: OK. Commit abc1234.
    REFRESH RESULT: OK. 1 skipped: mail. Commit abc1234.
    REFRESH RESULT: FAILED. bank: <error>. Commit abc1234.
    REFRESH RESULT: FAILED. checks failed: locks. Not committed.
    The prefix is books.yaml `names.result_prefix`. Its default is the text above."""
    def one(text: str) -> str:
        return redact(" ".join(str(text).split())).rstrip(". ")
    parts = [f"{sid}: {one(err)}" if err else sid for sid, err in failed.items()] + ([one(problem)] if problem else [])
    skip = f"{len(skipped)} skipped: {', '.join(skipped)}. " if skipped else ""
    return (f"{prefix} {'FAILED. ' + '; '.join(parts) + '. ' if parts else 'OK. '}{skip}"
            + (f"Commit {commit}." if commit else "Not committed."))


def trim_log(text: str, keep: int) -> str:
    """Drop the oldest runs (each run entry with its step entries) so that `keep` runs stay."""
    starts = [m.start() for m in RUN_START.finditer(text)]
    if len(starts) <= keep:
        return text
    return text[:starts[0]].rstrip("\n") + "\n\n" + text[starts[len(starts) - keep]:].lstrip("\n")


def _q(value) -> str:
    return quote(redact(str(value)), apostrophe=True, oneline=True)


def log_entries(run: dict, steps: list[dict]) -> str:
    """The ledger text of one run: an ingest-run entry and an ingest-step entry for each step."""
    day = run["started"][:10]
    lines = [f'\n{day} custom "ingest-run" {_q(run["id"])}', '  kind: "ingest-run"', f'  run: {_q(run["id"])}',
             f'  started: {_q(run["started"])}', f'  trigger: {_q(run["trigger"])}', f'  status: {_q(run["status"])}',
             f'  seconds: {_q(run.get("seconds", ""))}', f'  committed: {_q(run.get("commit", ""))}',
             f'  summary: {_q(run.get("summary", ""))}']
    for s in steps:
        lines += [f'{day} custom "ingest-step" {_q(run["id"] + " " + s["id"])}', '  kind: "ingest-step"',
                  f'  run: {_q(run["id"])}', f'  step: {_q(s["id"])}', f'  name: {_q(s["name"])}',
                  f'  status: {_q(s["status"])}', f'  seconds: {_q(s.get("seconds", ""))}',
                  f'  counts: {_q(json.dumps(s.get("counts", {})))}']
        if s["status"] != "ok" or s.get("alerts"):  # The message is stored only for a step that needs a look.
            lines.append(f'  message: {_q(s.get("message", ""))}')
    return "\n".join(lines) + "\n"


def write_log(path: Path, run: dict, steps: list[dict], keep: int) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else LOG_HEADER
    write_generated(path, trim_log(text.rstrip("\n") + "\n" + log_entries(run, steps), keep))


def _new_folder(parent: Path, name: str) -> Path:
    """A folder name in parent that is not there yet. The folder is not made."""
    path, n = parent / name, 1
    while path.exists():
        n += 1
        path = parent / f"{name}-{n}"
    return path


class _State:
    """The live status file, for a button or pipeline.status."""

    def __init__(self, folder: Path, data: dict) -> None:
        self.path, self.data = folder / "status.json", data

    def write(self, **changes) -> None:
        self.data.update(changes)
        write_generated(self.path, json.dumps(self.data, indent=1))  # In one step: a reader never sees half a file.


def run(root: Path, pipeline: Pipeline, options: Options | None = None, *, sh: Sh = proc.sh,
        say: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep) -> Report:
    """Run the pipeline. See the module text. sh, say and sleep are parameters so that a test can replace them."""
    options = options or Options()
    try:
        with ledger_lock(root, wait=0, purpose=f"pipeline run ({options.trigger})"):
            before = {name: os.environ.get(name) for name in held_names(root)}
            for name in before:  # The step processes inherit them, so they do not lock again.
                os.environ[name] = "1"
            try:
                return _run_locked(Path(root), pipeline, options, sh, say, sleep)
            finally:
                for name, value in before.items():
                    if value is None:
                        os.environ.pop(name, None)
    except LedgerBusy as exc:
        line = result_line({}, f"not run: ledger busy. {exc}", "", [], names_of(root).result_prefix)
        say(line)
        return Report(ok=False, run="", status="not run: ledger busy", result_line=line)


def _run_locked(root: Path, p: Pipeline, o: Options, sh: Sh, say, sleep) -> Report:
    with contextlib.ExitStack() as stack:  # Removes the copies of the files at the end, also after an error.
        return _run_steps(root, p, o, sh, say, sleep, stack)


def _run_steps(root: Path, p: Pipeline, o: Options, sh: Sh, say, sleep, stack: contextlib.ExitStack) -> Report:
    cfg = p.pipeline
    started = o.now or dt.datetime.now().astimezone()
    today = o.today or started.date()
    rid = started.strftime("%Y%m%d-%H%M%S")
    log = root / cfg.log if cfg.log else None

    def keep(path):
        return bool(cfg.log) and path == cfg.log

    rows = plan(p, status.last_good_runs(log) if log else {}, today, only=o.only, everything=o.everything,
                trigger=o.trigger)
    todo = [(p.step(r.step), r) for r in rows if r.due]
    state = _State(status.state_dir(p, root), {
        "run": rid, "trigger": o.trigger, "started": started.isoformat(timespec="seconds"), "running": True,
        "pid": os.getpid(), "phase": "preflight", "checks": [], "alerts": [],
        "steps": [{"id": s.id, "name": s.name, "status": "waiting"} for s, _ in todo]})
    state.write()

    def finish(report: Report, run_rec: dict, problem: str = "") -> Report:
        failed = {s["id"]: s["error"] for s in report.steps if s["status"] == "failed"}
        skipped = [s["id"] for s in report.steps if s["status"] == "skipped"]
        report.result_line = result_line(failed, problem, report.commit, skipped, names_of(root).result_prefix)
        state.write(running=False, phase="done", status=report.status, commit=report.commit, alerts=report.alerts,
                    seconds=run_rec.get("seconds", 0))
        say(f"Run {rid}: {report.status}. {('Commit ' + report.commit) if report.commit else 'Not committed.'}")
        say(report.result_line)
        return report

    def put_back(report: Report, index_before: dict | None = None) -> None:
        """Undo the files of the run (not its log), and give each file with older changes its bytes back. Then say what
        is not as before, with one alert for a file. index_before: the index before the run staged anything."""
        touched, failed = gitfiles.changed(root) - before, []
        for path in sorted(gitfiles.tracked(touched, root)):
            if not p.allowed(path) and not keep(path):  # No step may write it: git checkout would lose newer bytes.
                try:
                    saved.keep_newer(path)
                except OSError:  # No copy, so the file stays as it is.
                    failed.append(path)
        left = gitfiles.undo(root, touched - set(failed), p.allowed, keep, modes_before)
        failed += saved.restore()
        others: set[str] = set()
        if index_before is not None:
            index = gitfiles.index_entries(root)
            staged_now = {path for path in {*index, *index_before} if index.get(path) != index_before.get(path)}
            others = {path for path in (gitfiles.changed(root) - before) | staged_now if not keep(path)}
        report.not_back = sorted(others | set(left) | set(failed))

        def newer(path: str) -> str:
            copy = saved.newer_copies.get(path)
            if copy is None:
                return ""
            shown = copy.relative_to(root).as_posix() if copy.is_relative_to(root) else copy
            return f". Its newer version is kept in {shown}"
        for path in report.not_back:
            what = ("not removed" if path in left else "not put back" if path in failed else
                    "not as it was before the run (a check of this folder may have changed or staged it)")
            report.alerts.append(f"{what}: {path}{newer(path)}")
        report.alerts += [f"{path} changed during the run and was put back{newer(path)}"
                          for path in sorted(set(saved.newer_copies) - set(report.not_back))]

    def record(report: Report, commit_note: str = "") -> dict:
        failed = [s["id"] for s in report.steps if s["status"] == "failed"]
        skipped = [s["id"] for s in report.steps if s["status"] == "skipped"]
        counts = "; ".join(f"{s['id']}: " + ", ".join(f"{k} {v}" for k, v in s["counts"].items())
                           for s in report.steps if s["counts"])
        summary = ((f"failed: {', '.join(failed)}. " if failed else "") + (f"skipped: {', '.join(skipped)}. " if skipped else "")
                   + (f"ALERTS: {'; '.join(report.alerts)}. " if report.alerts else "") + counts)
        rec = {"id": rid, "started": state.data["started"], "trigger": o.trigger, "status": report.status,
               "seconds": round((dt.datetime.now().astimezone() - started).total_seconds()), "summary": summary,
               "commit": commit_note}
        if log:
            # Lines that went back are not imported: no step of such a run is a good run (status.last_good_runs), so
            # the next run finds it due and asks for the same days.
            lost = {"status": "failed", "message": f"not saved: {report.not_saved}"} if report.not_saved else {}
            write_log(log, rec, [{**s, **lost} if s["status"] == "ok" else s for s in report.steps], cfg.keep_runs)
        return rec

    def not_saved(report: Report, problem: str, why: str) -> Report:
        """The commit was not made: write the log again, with no commit in it, unstage, and put the files back. The log
        comes first: it was written before the commit, with "this commit" in it, and whatever fails after this point, it
        must not say that a commit was made (else the next run does not ask for the same lines). git checkout restores
        from the index, so the files are unstaged before they are put back."""
        report.ok, report.status, report.not_saved = False, "failed", why
        if log and log_before is None:
            log.unlink(missing_ok=True)
        elif log and log_before is not None:
            replace_bytes(log, log_before)
        if not gitfiles.restore_index(root, staged_before):
            report.alerts.append("some files are still marked for the next commit: another git program is busy")
        put_back(report, index_before)
        report.alerts.append(f"{problem}: {why}")
        say(f"        {problem}: nothing was saved. {why}")
        return finish(report, record(report), problem)

    report = Report(ok=True, run=rid, status="ok")
    why = gitfiles.problem(root)
    if why and why != gitfiles.NOT_A_REPO:  # With no git, a failed run could not put its files back either.
        report.ok, report.status = False, "not run: Git is not installed or not found"
        report.not_saved = f"{why}. Nothing ran"
        return finish(report, {}, report.status)
    if o.commit and why:  # Nothing could be committed, and nothing could be put back.
        report.ok, report.status = False, "not run: not a git repo"
        report.not_saved = f"{why}, so there is no place to save a change. Nothing ran"
        return finish(report, {}, report.status)
    # 2. Preflight.
    for check in cfg.preflight if o.checks else []:
        code, out = sh(check.run, root, check.timeout, group=True)
        report.checks.append({"name": f"preflight {check.id}", "ok": code == 0, "message": summary_line(out)})
        state.write(checks=report.checks)
        say(f"{'ok' if code == 0 else 'FAILED':<7} preflight {check.id}  {summary_line(out)}")
        if code != 0:
            report.ok, report.status = False, f"not run: preflight {check.id} failed"
            rec = record(report)
            return finish(report, rec, report.status)
    # 3. The steps. before: the files with changes that are not of this run. Git has no copy of them, so keep one.
    before = gitfiles.changed(root)
    modes_before = gitfiles.modes(root)
    saved = stack.enter_context(gitfiles.Saved(root, before - {cfg.log}, p.allowed, _new_folder(
        ignored_folder(status.state_dir(p, root)) / KEPT, rid)))
    for i, (step, due) in enumerate(todo):
        state.data["steps"][i]["status"] = "running"
        state.write(phase=f"step {step.id}")
        if step.connector:
            cmd = connector_command(root, step, due.fetch_days if step.windowed else 0)
        else:
            cmd = with_days(step.run, due.fetch_days) if step.windowed and due.fetch_days else list(step.run)
        if due.gap:
            report.alerts.append(f"FETCH GAP: {step.id}: lines from {due.gap[0]} to {due.gap[1]} may be missing. "
                                 "Fill them by an export.")
        t0 = time.time()
        code, out = sh(cmd, root, step.timeout, group=True)
        if code not in (0, proc.TIMED_OUT):  # One retry. Not after a timeout: the step had its full time.
            sleep(cfg.retry_wait)
            # A connector step that fetched before it failed posts that answer again: a retry spends no request.
            again = [*cmd, "--reuse-since", str(int(t0))] if step.connector else cmd
            code, out = sh(again, root, step.timeout, group=True)
        res = step_report(step, code, out, time.time() - t0)
        report.steps.append(res)
        report.alerts += [a for a in res["alerts"] if a not in report.alerts]
        report.needs_decision += [{"step": step.id, **d} for d in res["needs_decision"]]
        report.waiting_total += res["waiting_total"]
        state.data["steps"][i].update(res)
        state.write()
        say(f"{res['status']:<7} {step.id:<16} {res['seconds']:>4}s  {res['counts'] or ''}  {res['message'][:120]}")
    # 4. Data checks.
    state.write(phase="checks")
    problem = ""
    if o.checks:
        got = ops.run("check.all", {"root": str(root), "commands": True})
        bad = [f"{r['book']} {r['check']}: {r['detail']}" for r in got["results"] if not r["ok"]]
        report.checks.append({"name": "check.all", "ok": got["ok"], "message": "; ".join(bad)[:400]})
        say(f"{'ok' if got['ok'] else 'FAILED':<7} check.all  {'; '.join(bad)[:300]}")
        if not got["ok"]:
            problem = "checks failed: " + ", ".join(sorted({f"{r['book']} {r['check']}" for r in got["results"]
                                                           if not r["ok"]}))
            report.alerts += [a for a in name_late_lines(report.steps, got["results"]) if a not in report.alerts]
        for check in [] if problem else cfg.checks:
            code, text = sh(check.run, root, check.timeout, group=True)
            report.checks.append({"name": check.id, "ok": code == 0, "message": summary_line(text)})
            say(f"{'ok' if code == 0 else 'FAILED':<7} {check.id}  {summary_line(text)}")
            if code != 0:
                problem = f"checks failed: {check.id}"
                break
        state.write(checks=report.checks)
    if problem:
        put_back(report)
        report.ok, report.status = False, "checks failed"
        rec = record(report)
        return finish(report, rec, problem)
    failed = [s["id"] for s in report.steps if s["status"] == "failed"]
    report.status = "ok, some steps failed" if failed else "ok"
    # 6. Commit.
    if not o.commit:
        rec = record(report)
        return finish(report, rec)
    now = gitfiles.changed(root)
    refused = sorted(path for path in now - before if not p.allowed(path) and not keep(path))
    report.alerts += [f"not committed: {path}" for path in refused]
    log_before = log.read_bytes() if log and log.exists() else None
    rec = record(report, "this commit")
    files = sorted({path for path in gitfiles.changed(root) if p.allowed(path) or keep(path)})
    staged = gitfiles.stageable(files, root)
    if not staged:
        return finish(report, rec)
    staged_before, index_before = gitfiles.index_entries(root, staged), gitfiles.index_entries(root)
    head = gitfiles.head(root)
    with gitfiles.english():
        code, out = sh(["git", "add", "--", *gitfiles.literal(staged)], root)
    if code != 0:
        return not_saved(report, "git commit failed", gitfiles.commit_problem(out))
    if cfg.pre_commit:
        code, out = sh(cfg.pre_commit, root, 600)
        if code != 0:
            last = summary_line(out)
            return not_saved(report, "pre-commit check failed", "the check before the save did not pass"
                             + (f": {last}" if last else ""))
    subject = f"Add the imports of the refresh {rid}" + (f" (failed: {', '.join(failed)})" if failed else "")
    # The summary has text of the step output (the names of the counts), so it goes through the same filter as the log.
    message = redact(f"{subject}\n\nTrigger: {o.trigger}. {rec['summary'][:500]}\n")
    with gitfiles.english():
        code, out = sh(["git", "commit", "-q", "-m", message], root, COMMIT_TIMEOUT)
    if code != 0 and gitfiles.head(root) == head:  # Else git was stopped at the timeout after it made the commit.
        return not_saved(report, "git commit failed", "git did not end in time (a check of this folder, or the signing "
                         "waited for an answer)" if code == proc.TIMED_OUT else gitfiles.commit_problem(out))
    _, report.commit = sh(["git", "rev-parse", "--short", "HEAD"], root)
    if cfg.push:
        code, _ = sh(["git", "push", "-q"], root, 120)
        if code != 0:
            report.commit += " (not pushed)"
            return finish(report, rec, "push failed")
    return finish(report, rec)
