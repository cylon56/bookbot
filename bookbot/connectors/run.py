"""Run one connector step: fetch, save the snapshot, normalize, post, write. The runner calls it as a command:

  python -m bookbot.connectors.run --root ROOT --step bank --days 14
  python -m bookbot.connectors.run --root ROOT --step bank --replay .ingest/raw/bank/20261207-063700.json --dry-run

The step comes from ROOT/sources.yaml. The secret is read here, in this process: it is never in argv or in the
environment of the runner. The output is a few plain lines and, last, the JSON step report (see
bookbot.pipeline.runner.step_report): counts, `skipped`, `alerts` and `needs_decision`. Exit 0 when the step did its
work or was skipped, 1 on an error.

It writes only files that match the `writes` of the step. It takes the ledger lock (a run of the runner holds it
already). It does not run check.all: the runner does, and it undoes the files if a check fails.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from bookbot.config import Book, load_books
from bookbot.connectors import ConnectorError, FetchContext, Snapshot, check_options, load_connector, write_private
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.post import post
from bookbot.generated import write_generated
from bookbot.pipeline.sources import SOURCES_NAME, Pipeline, Step, load_pipeline
from bookbot.security import redact
from bookbot.write.lock import ledger_lock

USERINFO = re.compile(r"://[^/\s\"]*@")


@dataclass
class StepRun:
    report: dict
    files: list[str] = field(default_factory=list)  # Paths from the root that changed (or would change).
    added: dict[str, str] = field(default_factory=dict)  # Path -> the added text.
    snapshot: str = ""  # The saved snapshot, from the root.
    lines: list[str] = field(default_factory=list)  # Plain output lines.


def load_step(root: Path, step_id: str) -> tuple[Pipeline, Step]:
    path = root / SOURCES_NAME
    if not path.is_file():
        raise ConnectorError(f"no {SOURCES_NAME} in {root}")
    pipeline = load_pipeline(path)
    try:
        step = pipeline.step(step_id)
    except KeyError:
        raise ConnectorError(f"no step {step_id!r}. Steps: {', '.join(s.id for s in pipeline.steps)}") from None
    if not step.connector:
        raise ConnectorError(f"step {step_id} has no connector")
    return pipeline, step


def book_of(root: Path, pipeline: Pipeline, step: Step, opts) -> Book:
    """The book of the step: `book` of the options, or the one book of the sources that the step feeds."""
    books = load_books(root)
    wanted = opts.book or ""
    if not wanted:
        found = sorted({pipeline.source(f).book for f in step.feeds})
        if len(found) != 1:
            raise ConnectorError(f"step {step.id}: give `book` in the options (the sources that it feeds have "
                                 f"{len(found)} books)")
        wanted = found[0]
    try:
        return books[wanted]
    except KeyError as e:
        raise ConnectorError(str(e).strip("'\"")) from None


def raw_dir(root: Path, pipeline: Pipeline, step_id: str) -> Path:
    return root / pipeline.pipeline.state_dir / "raw" / step_id


def save_snapshot(folder: Path, snap: Snapshot, now: dt.datetime, keep_days: int = 180, prefix: str = "") -> Path:
    """Save a snapshot (mode 0600, not in git) and delete the ones older than keep_days. A snapshot with a
    credential in a URL is not saved."""
    text = snap.to_json()
    if USERINFO.search(text):
        raise ConnectorError("the response has credentials in a URL. It was not saved")
    top = folder.parent
    if not (top / ".gitignore").exists():
        write_generated(top / ".gitignore", "*\n")  # Raw data stays out of git in every copy of the repo.
    path, n = folder / f"{prefix}{now:%Y%m%d-%H%M%S}.json", 1
    while path.exists():
        n += 1
        path = folder / f"{prefix}{now:%Y%m%d-%H%M%S}-{n}.json"
    write_private(path, text + "\n")
    cutoff = now.date() - dt.timedelta(days=keep_days)
    for old in folder.glob("*.json"):
        try:
            day = dt.datetime.strptime(old.name.removeprefix("accounts-")[:8], "%Y%m%d").date()
        except ValueError:
            continue
        if day < cutoff:
            old.unlink()
    return path


def newest_snapshot(folder: Path) -> Path | None:
    files = sorted(p for p in folder.glob("*.json") if not p.name.startswith("accounts-"))
    return files[-1] if files else None


def run_step(root: Path, pipeline: Pipeline, step: Step, days: int, *, connector=None, raw: Path | None = None,
             dry_run: bool = False, now: dt.datetime | None = None,
             resolve: Callable[[str], str] = secret_refs.resolve) -> StepRun:
    """Run the step. connector: an instance (a test gives one with its own HTTP function). raw: replay this
    snapshot, with no network. dry_run: write nothing (a fetch still saves its snapshot: the requests counted)."""
    root = Path(root)
    now = now or dt.datetime.now().astimezone()
    cls = load_connector(step.connector)
    opts = check_options(step.connector, step.options)
    conn = connector or cls()
    book = book_of(root, pipeline, step, opts)
    folder = raw_dir(root, pipeline, step.id)
    out = StepRun(report={})
    if raw is not None:
        snap = Snapshot.from_json(Path(raw).read_text())
        if snap.connector != getattr(cls, "name", snap.connector):
            raise ConnectorError(f"the snapshot is of the connector {snap.connector}, not {cls.name}")
        out.snapshot = _rel(Path(raw), root)
    else:
        if not step.secret:
            raise ConnectorError(f"step {step.id}: give `secret` (keychain:NAME or env:NAME)")
        ctx = FetchContext(step=step.id, root=root, days=days, today=now.date(),
                           state_dir=root / pipeline.pipeline.state_dir, secret=lambda: resolve(step.secret),
                           options=opts, now=now)
        snap = conn.fetch(ctx)
        if snap.responses:
            out.snapshot = _rel(save_snapshot(folder, snap, now, getattr(opts, "raw_keep_days", 180)), root)
    batch = conn.normalize(snap, opts)
    with ledger_lock(root, wait=30, purpose=f"connector step {step.id}"):
        res = post(batch, book, root, opts, source=cls.source, profile=step.profile, writes=step.writes,
                   today=now.date())
        for path, text in sorted(res.files.items()):
            changed = write_generated(path, text, dry_run=dry_run)
            if changed:
                out.files.append(_rel(path, root))
    out.added = {_rel(p, root): t for p, t in res.added.items()}
    counts = {k: v for k, v in sorted(res.counts.items()) if v}
    counts["requests"] = sum(1 for r in snap.responses)
    skipped = batch.skipped and not res.files
    out.report = {**counts, "skipped": skipped, "alerts": [redact(a) for a in res.alerts],
                  "needs_decision": res.needs_decision}
    verb = "Would write" if dry_run else "Wrote"
    out.lines = [f"{cls.name}: {counts.get('new', 0)} new, {counts.get('dupes', 0)} known, "
                 f"{counts.get('suspect', 0)} possible duplicates, {counts.get('pending', 0)} pending.",
                 *(f"{verb} {f}." for f in out.files), *out.report["alerts"]]
    return out


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bookbot.connectors.run", description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="the repo root")
    ap.add_argument("--step", required=True, help="the id of the step in sources.yaml")
    ap.add_argument("--days", type=int, default=0, help="days to fetch (default: the window of the step)")
    ap.add_argument("--replay", default=None, metavar="SNAPSHOT", help="use this saved snapshot: no network")
    ap.add_argument("--dry-run", action="store_true", help="write nothing")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        pipeline, step = load_step(root, args.step)
        days = min(args.days or step.window.days, step.window.catch_up_max)
        result = run_step(root, pipeline, step, days, raw=Path(args.replay) if args.replay else None,
                          dry_run=args.dry_run)
    except (ConnectorError, secret_refs.SecretError, OSError, ValueError) as e:
        print(redact(f"error: {e}"))
        print(json.dumps({"alerts": [redact(f"{args.step}: {e}")]}))
        return 1
    for line in result.lines:
        print(redact(line))
    print(json.dumps(result.report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
