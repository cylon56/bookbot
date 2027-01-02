"""Run one connector step: fetch, save the snapshot, normalize, post, write. The runner calls it as a command:

  python -m bookbot.connectors.run --root ROOT --step bank --days 14
  python -m bookbot.connectors.run --root ROOT --step bank --replay .ingest/raw/bank/20261207-063700.json --dry-run
  python -m bookbot.connectors.run --root ROOT --step bank --days 14 --reuse-since 1796625420

--reuse-since EPOCH: the runner adds it when it retries a failed connector step. A snapshot that this step saved at
or after that time, with each answer good, is posted again with no network: an error after the fetch (a `writes`
glob, a book that does not load) does not spend the request budget twice. With no such snapshot it fetches.

The step comes from ROOT/sources.yaml. The secret is read here, in this process: it is never in argv or in the
environment of the runner. The output is a few plain lines and, last, the JSON step report (see
bookbot.pipeline.runner.step_report): counts, `skipped`, `alerts`, `needs_decision` (at most 50 of the lines that wait
for a decision), `waiting_total` (the true number of them) and, when there are any, `late_lines` (new lines dated before
a balance entry of the book: bookbot.connectors.post.late_lines). Exit 0 when the step did its work or was skipped, 1 on
an error.

It writes only files that match the `writes` of the step. It takes the ledger lock (a run of the runner holds it
already). It does not run check.all: the runner does, and it undoes the files if a check fails.

Each report has `summary`: one sentence in plain words (how many new lines, where, how many wait for a decision,
whether the checks pass). A dry run also has `new_lines`: the start of the text that a real run would add.

--dry-run writes nothing, and checks what it would write: the built-in checks (load, locks, snapshot) run on a
temporary copy of the repo with the new text (bookbot.checks.check_changes). The report then has `would_fail` (and
`check_errors` and a WOULD FAIL alert when it is true). A dry run that would fail exits 1.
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
from typing import Any

from bookbot.checks import CheckResult, check_changes
from bookbot.config import Book, load_books, names_of
from bookbot.connectors import (
    Batch,
    ConnectorError,
    FetchContext,
    PostingOptions,
    Snapshot,
    check_options,
    load_connector,
    write_private,
)
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.post import (
    NEEDS_MAX,
    Remaps,
    apply_remaps,
    generated_files,
    index_book,
    late_line_causes,
    post,
)
from bookbot.generated import write_generated
from bookbot.pipeline.alerts import shorten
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
    reused: bool = False  # True: a retry posted the snapshot of the failed try again (no request).
    lines: list[str] = field(default_factory=list)  # Plain output lines.
    would_fail: bool | None = None  # A checked dry run: True when the checks fail on the new text. None: not checked.
    check_errors: list[str] = field(default_factory=list)  # The checks that would fail ("<book> <check>: <detail>").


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


def save_snapshot(folder: Path, snap: Snapshot, now: dt.datetime, keep_days: int = 90, prefix: str = "") -> Path:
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


def newest_snapshot(folder: Path, accounts: bool = False) -> Path | None:
    """The newest snapshot of a fetch in the folder. accounts: an accounts list (accounts-*.json) counts too."""
    def when(path: Path) -> tuple[str, int, str]:  # Two of one second: the second one has "-2" after its time.
        name = path.stem.removeprefix("accounts-")
        more = name[16:] if name[15:16] == "-" else ""
        return name[:15], int(more) if more.isascii() and more.isdigit() else 0, name

    files = sorted((p for p in folder.glob("*.json") if accounts or not p.name.startswith("accounts-")), key=when)
    return files[-1] if files else None


def reusable_snapshot(folder: Path, since: float) -> Path | None:
    """The newest fetch snapshot saved at or after `since` (epoch seconds) whose answers are all good, or None."""
    found = []
    for p in folder.glob("*.json"):
        if p.name.startswith("accounts-") or p.stat().st_mtime < since:
            continue
        try:
            snap = Snapshot.from_json(p.read_text(encoding="utf-8"))
        except (ConnectorError, ValueError, OSError):
            continue
        if snap.responses and not snap.skipped and all(r.get("status") == 200 for r in snap.responses):
            found.append(p)
    return max(found, key=lambda p: p.stat().st_mtime, default=None)


def dry_check(root: Path, pipeline: Pipeline, book: Book, changes: dict[Path, str]) -> list[CheckResult]:
    """The built-in checks of the book with the changes (path -> new text), on a temporary copy of the repo. The
    state folder and the lock folder stay out of the copy. Only the rows that fail."""
    names = names_of(root)
    results = check_changes(book, root, changes, names.snapshot_file, skip=(pipeline.pipeline.state_dir, names.lock_dir))
    return [r for r in results if not r.ok]


def would_fail_alert(failed: list[CheckResult]) -> str:
    return ("WOULD FAIL: with the new entries the checks fail, so a real run would be undone. "
            + "; ".join(f"{r.book} {r.check}: {r.detail}" for r in failed))


def _take(root: Path, pipeline: Pipeline, step: Step, cls: Any, conn, opts, days: int, now: dt.datetime,
          raw: Path | str | Snapshot | None, resolve: Callable[[str], str],
          save: bool = True) -> tuple[Snapshot, Path | None]:
    """The snapshot of a step: raw (a saved file or a Snapshot) with no network, or a fetch (its secret, its budget
    and its allowed hosts are in the connector) that is saved. Returns the snapshot and the file (None: not saved)."""
    if isinstance(raw, Snapshot):
        snap, saved = raw, None
    elif raw is not None:
        snap, saved = Snapshot.from_json(Path(raw).read_text(encoding="utf-8")), Path(raw)
    else:
        if getattr(cls, "needs_secret", True) and not step.secret:  # A file connector needs none.
            raise ConnectorError(f"step {step.id}: give `secret` (keychain:NAME, env:NAME or file:PATH)")
        ctx = FetchContext(step=step.id, root=root, days=days, today=now.date(),
                           state_dir=root / pipeline.pipeline.state_dir, secret=lambda: resolve(step.secret),
                           options=opts, now=now)
        snap = conn.fetch(ctx)
        saved = (save_snapshot(raw_dir(root, pipeline, step.id), snap, now, getattr(opts, "raw_keep_days", 90))
                 if snap.responses and save else None)
        return snap, saved
    if snap.connector != getattr(cls, "name", snap.connector):
        raise ConnectorError(f"the snapshot is of the connector {snap.connector}, not {cls.name}")
    return snap, saved


def posting_options(conn, opts: PostingOptions, snap: Snapshot, remaps: Remaps) -> PostingOptions:
    """The options for the lines of this snapshot. A connector may keep its accounts in the settings by a name of its
    own (`named`, see bookbot.connectors.simplefin.account_key); then the remaps of the book count."""
    named = getattr(conn, "named", None)
    if named is not None:
        opts = named(opts, snap, [ref for pair in remaps.pairs.items() for ref in pair])
    return apply_remaps(opts, remaps)


@dataclass
class Fetched:
    """What fetch_step gives: the answers of the service and the records made from them. Nothing was posted."""

    step: str
    snapshot: Snapshot  # The raw answers (responses), as saved.
    path: Path | None  # The saved snapshot (mode 0600, in the raw folder of the step). None: a replay, or no answer.
    batch: Batch  # The records: lines (txns), balances, accounts, alerts. As a real run would post them.
    requests: int  # The requests that this call made (0 for a replay).


def fetch_step(root: Path | str, step_id: str, *, days: int | None = None, now: dt.datetime | None = None,
               raw: Path | str | Snapshot | None = None, connector=None,
               resolve: Callable[[str], str] | None = None) -> Fetched:
    """Fetch a connector step of sources.yaml and make its records. Post nothing and write no ledger file.

    For a repo that keeps its own posting, or that compares bookbot's records with its own (a shadow run). The fetch
    is the one of a real run: the secret of the step (read in this process), its request budget, its allowed hosts
    and its timeouts. The answer is saved like a real run saves it (the raw folder of the step, mode 0600,
    raw_keep_days), so a later replay or a retry can use it. days: the window (default: window.days of the step).
    raw: a saved snapshot (a path) or a Snapshot (for example the archive of an older tool, wrapped): no network.
    The records are made with the mapping of the step and the remaps of the book (the book must load).
    connector and resolve: for a test (an instance with its own HTTP function; a function that reads a secret)."""
    root = Path(root)
    now = now or dt.datetime.now().astimezone()
    pipeline, step = load_step(root, step_id)
    cls: Any = load_connector(step.connector, root)  # Duck-typed: name, source, Options, fetch, normalize.
    opts = check_options(step.connector, step.options, root, step.id)
    conn = connector or cls()
    book = book_of(root, pipeline, step, opts)
    snap, saved = _take(root, pipeline, step, cls, conn, opts, step.window.days if days is None else days, now, raw,
                        resolve or secret_refs.resolve)
    own = getattr(conn, "post_batch", None)  # A connector that posts itself (prices): no ids, no accounts to remap.
    if own is None:
        if not isinstance(opts, PostingOptions):
            raise ConnectorError(f"connector {step.connector}: Options must subclass PostingOptions")
        idx = index_book(book, generated_files(root, opts))
        opts = posting_options(conn, opts, snap, Remaps.of(idx, cls.source))
        with_book = getattr(conn, "with_book", None)
        if with_book is not None:
            opts = with_book(opts, idx.entries)
    else:
        idx = index_book(book, [])
    batch = conn.normalize(snap, opts)
    return Fetched(step.id, snap, saved if raw is None else None, batch, 0 if raw is not None else len(snap.responses))


def run_step(root: Path, pipeline: Pipeline, step: Step, days: int, *, connector=None, raw: Path | None = None,
             dry_run: bool = False, now: dt.datetime | None = None,
             resolve: Callable[[str], str] = secret_refs.resolve, reuse_since: float | None = None,
             check: bool = True, save: bool = True) -> StepRun:
    """Run the step. connector: an instance (a test gives one with its own HTTP function). raw: replay this
    snapshot, with no network. dry_run: write nothing (a fetch still saves its snapshot: the requests counted).
    reuse_since: a retry. Replay the good snapshot saved since then, if there is one (see reusable_snapshot).
    check: on a dry run, run the built-in checks on a temporary copy with the new text (default: yes). False: a
    caller that checks itself (the preview of a real replay). See dry_check. save: keep the snapshot of a fetch
    (False: a preview of a file connector, which leaves no trace)."""
    root = Path(root)
    now = now or dt.datetime.now().astimezone()
    cls: Any = load_connector(step.connector, root)  # Duck-typed: name, source, Options, fetch, normalize.
    opts = check_options(step.connector, step.options, root, step.id)
    conn = connector or cls()
    book = book_of(root, pipeline, step, opts)
    folder = raw_dir(root, pipeline, step.id)
    out = StepRun(report={})
    if raw is None and reuse_since is not None:
        raw = reusable_snapshot(folder, reuse_since)
        out.reused = raw is not None
    snap, saved = _take(root, pipeline, step, cls, conn, opts, days, now, raw, resolve, save=save)
    if saved is not None:
        out.snapshot = _rel(saved, root)
    with ledger_lock(root, wait=30, purpose=f"connector step {step.id}"):
        # The book first: its remaps give the mapping of an account that the service gave a new id.
        # A connector whose records are not lines of an account (prices) posts them itself: `post_batch`, with the
        # same writes, book index and checks. It reads its own file after its own checks, so the index has none of
        # the generated files. Every other connector goes through the shared posting.
        own = getattr(conn, "post_batch", None)
        if own is None:
            if not isinstance(opts, PostingOptions):
                raise ConnectorError(f"connector {step.connector}: Options must subclass PostingOptions")
            idx = index_book(book, generated_files(root, opts))
            opts = posting_options(conn, opts, snap, Remaps.of(idx, cls.source))
            with_book = getattr(conn, "with_book", None)
            if with_book is not None:
                opts = with_book(opts, idx.entries)
            batch = conn.normalize(snap, opts)
            res = post(batch, book, root, opts, source=cls.source, profile=step.profile, writes=step.writes,
                       today=now.date(), idx=idx)
        else:
            idx = index_book(book, [])
            batch = conn.normalize(snap, opts)
            res = own(batch, book, root, opts, writes=step.writes, today=now.date(), idx=idx)
        changes: dict[Path, str] = {}
        for path, text in sorted(res.files.items()):
            changed = write_generated(path, text, dry_run=dry_run)
            if changed:
                out.files.append(_rel(path, root))
                changes[path] = text
        failed: list[CheckResult] = []
        if dry_run and check:
            failed = dry_check(root, pipeline, book, changes) if changes else []
            out.would_fail = bool(failed)
            out.check_errors = [f"{r.book} {r.check}: {r.detail}" for r in failed]
    out.added = {_rel(p, root): t for p, t in res.added.items()}
    counts = {k: v for k, v in sorted(res.counts.items()) if v}
    counts["requests"] = 0 if raw is not None else len(snap.responses)
    skipped = batch.skipped and not res.files
    alerts = [*res.alerts, *([would_fail_alert(failed)] if failed else [])]
    alerts += late_line_causes(res.late_lines, [b for r in failed for b in (r.data or {}).get("balance_failed", [])],
                               step.id)
    out.report = {**counts, "skipped": skipped, "alerts": [redact(a) for a in alerts],
                  "needs_decision": res.needs_decision[:NEEDS_MAX], "waiting_total": waiting_total(res)}
    if res.late_lines:
        out.report["late_lines"] = res.late_lines
    if out.would_fail is not None:
        out.report["would_fail"] = out.would_fail
        if out.check_errors:
            out.report["check_errors"] = [redact(e) for e in out.check_errors]
    out.report["summary"] = redact(summary(step.id, cls.name, out, dry_run))
    if dry_run:
        out.report["new_lines"] = redact(clip("\n".join(out.added.values())))
    verb = "Would write" if dry_run else "Wrote"
    checked = ([] if out.would_fail is None or out.would_fail or not changes
               else ["Checks on a temporary copy with the new entries: ok."])
    out.lines = [*([f"Retry: posted the snapshot of the failed try again ({out.snapshot}), with no request."]
                   if out.reused else []),
                 f"{cls.name}: {counts.get('new', 0)} new, {counts.get('dupes', 0)} known, "
                 f"{counts.get('suspect', 0)} possible duplicates, {counts.get('pending', 0)} pending.",
                 *(f"{verb} {f}." for f in out.files), *checked, *out.report["alerts"]]
    return out


def waiting_total(res) -> int:
    """The lines of a posting result that wait for a decision. A connector that posts itself (`post_batch`) may give a
    result of its own with no total: then its list counts."""
    total = getattr(res, "waiting_total", None)
    return len(res.needs_decision) if total is None else max(int(total), len(res.needs_decision))


NOT_BOOKED = "not in the books yet, so not in review.list"  # Where a possible duplicate is not.


def held_back(counts: dict, waits: int) -> int:
    """How many of the lines that wait are possible duplicates (`suspect`): the step holds them, and does not book
    them."""
    held = counts.get("suspect", 0)
    return min(held, waits) if isinstance(held, int) else 0


NEW_LINES = 6000  # Characters of new text in a dry run report.


def clip(text: str, limit: int = NEW_LINES) -> str:
    text = text.strip("\n")
    return text if len(text) <= limit else text[:limit].rstrip() + f"\n... ({len(text) - limit} more characters)"


def _n(count: int, one: str, many: str = "") -> str:
    return f"{count} {one if count == 1 else many or one + 's'}"


NOT_MAPPED = re.compile(r"^NOT MAPPED: CSV account '(.+?)': \d+ rows? not read")


def summary(step_id: str, connector: str, out: StepRun, dry_run: bool) -> str:
    """One sentence on a run of a step, in plain words. Pure."""
    counts = out.report
    new, waits = counts.get("new", 0), counts.get("waiting_total", 0)
    verb = "would add" if dry_run else "added"
    head = f"{step_id} ({connector}): "
    unread = counts.get("unmapped_rows", 0)
    keys = [m.group(1) for a in counts.get("alerts") or [] if (m := NOT_MAPPED.match(a))]
    if not new and unread and keys:
        example = json.dumps({"step": step_id, "accounts": {keys[0]: "Assets:Bank:Checking"}})
        text = (head + f"nothing read: {_n(unread, 'row')} of {_n(len(keys), 'account')} not mapped yet "
                f"({', '.join(repr(k) for k in keys[:3])}). Map each one with mapping.set, for example "
                f"bookbot mapping.set --json '{example}' (a dry run first)")
    elif not new:
        text = head + "nothing new"
    else:
        text = head + f"{verb} {_n(new, 'new line')}"
        if out.files:
            text += f" to {', '.join(out.files)}"
    held = held_back(counts, waits)
    if waits > held:
        text += f"; {_n(waits - held, 'line waits', 'lines wait')} for your decision (flag !)"
    if held:
        text += f"; {_n(held, 'possible duplicate waits', 'possible duplicates wait')} for your decision ({NOT_BOOKED})"
    known = counts.get("dupes", 0)
    if known:
        text += f"; {_n(known, 'line')} already in the book"
    outside = counts.get("outside", 0)
    if outside:
        text += f"; {_n(outside, 'line')} outside the dates of the step (since, until) left out"
    if out.would_fail:
        text += ("; the checks would FAIL with them, so a real run would be undone: "
                 + shorten("; ".join(out.check_errors), 300))
    elif out.would_fail is False and out.files:
        text += "; the checks pass on a copy with them"
    alerts = [a for a in counts.get("alerts") or [] if not a.startswith("WOULD FAIL")]
    if alerts:
        text += f". {_n(len(alerts), 'alert')}: {shorten(alerts[0], 200).rstrip('.')}"
    return text if text.endswith("…") else text + "."


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bookbot.connectors.run", allow_abbrev=False,
                                 description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="the repo root")
    ap.add_argument("--step", required=True, help="the id of the step in sources.yaml")
    ap.add_argument("--days", type=int, default=0, help="days to fetch (default: the window of the step)")
    ap.add_argument("--replay", default=None, metavar="SNAPSHOT", help="use this saved snapshot: no network")
    ap.add_argument("--dry-run", action="store_true", help="write nothing")
    ap.add_argument("--reuse-since", type=float, default=None, metavar="EPOCH",
                    help="a retry: post the good snapshot saved since then again, with no request (if there is one)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        pipeline, step = load_step(root, args.step)
        days = min(args.days or step.window.days, step.window.catch_up_max)
        result = run_step(root, pipeline, step, days, raw=Path(args.replay) if args.replay else None,
                          dry_run=args.dry_run, reuse_since=args.reuse_since)
    except (ConnectorError, secret_refs.SecretError, OSError, ValueError, ArithmeticError) as e:
        print(redact(f"error: {e}"))
        print(json.dumps({"alerts": [redact(f"{args.step}: {e}")]}))
        return 1
    for line in result.lines:
        print(redact(line))
    print(json.dumps(result.report, sort_keys=True))
    return 1 if result.would_fail else 0


if __name__ == "__main__":
    sys.exit(main())
