"""The SimpleFIN operations. Importing this module registers them.

  simplefin.claim           Command line only. Read a setup token from the terminal, claim it, store the access URL.
  simplefin.accounts        The accounts of the last saved answer, with their ids and mapping. No network.
  simplefin.fetch           Command line only. Fetch & save raw snapshot + dry-run summary without booking.
  simplefin.fetch_accounts  Command line only. Ask the server for the accounts now (one request), then the same list.
  simplefin.remap           After a reconnect: record that an old account id is now a new one. A dry run by default.
  simplefin.replay          Post a saved snapshot again, with no network. A dry run by default.
  simplefin.connect         (bookbot.connectors.connect) Write the step, the accounts and their starting balances.
  simplefin.status          The requests of today, the last errors, the balance dates, the accounts that are not mapped.

A real fetch and post is a step of the pipeline (pipeline.run): it has the checks, the undo and the commit. Only the
command-line operations (claim, fetch_accounts) and the step make a request: no MCP tool or Fava button does.

A test gives its own HTTP function with `bookbot.connectors.simplefin.using_http(fake)` around the call.
"""

from __future__ import annotations

import datetime as dt
import getpass
import re
import sys
from pathlib import Path
from typing import cast

from pydantic import BaseModel, Field

from bookbot.config import find_root
from bookbot.connectors import ConnectorError, FetchContext, Snapshot, check_options
from bookbot.connectors import connect as connecting
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.post import (
    HEADER,
    REMAP_SUFFIX,
    Remaps,
    apply_remaps,
    check_path,
    generated_files,
    index_book,
    late_line_causes,
)
from bookbot.connectors.run import (
    NOT_BOOKED,
    StepRun,
    book_of,
    dry_check,
    held_back,
    load_step,
    newest_snapshot,
    posting_options,
    raw_dir,
    run_step,
    save_snapshot,
    would_fail_alert,
)
from bookbot.connectors.simplefin import (
    Budget,
    SimpleFIN,
    SimpleFINError,
    check_url,
    claim,
    decode_setup_token,
    with_refs,
)
from bookbot.generated import write_generated
from bookbot.net import TLSError
from bookbot.ops import OpError, op
from bookbot.write.guard import WriteRejected, guarded_write, parse_proposed
from bookbot.write.lock import LedgerBusy, ledger_lock

CONFIRM = "REFRESH"
REMAP_CONFIRM = "REMAP"
CONNECT_CONFIRM = "CONNECT"
REMAP_TYPE = SimpleFIN.source + REMAP_SUFFIX
ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"
REF = re.compile(r'^[^\s"\\/]{1,200}$')  # An account id of the server: no space, quote, backslash or slash.


def read_setup_token() -> str:
    """The setup token, from the terminal (not shown) or from stdin. Never from argv: argv is in the shell history
    and in the process list."""
    if sys.stdin.isatty():
        return getpass.getpass("SimpleFIN setup token (not shown): ")
    return sys.stdin.readline()


def _step(root: str | None, step_id: str):
    folder = find_root(Path(root) if root else None)
    try:
        pipeline, step = load_step(folder, step_id)
    except ConnectorError as e:
        raise OpError(str(e)) from None
    if step.connector != "simplefin":
        raise OpError(f"step {step_id} does not use the simplefin connector")
    return folder, pipeline, step, check_options(step.connector, step.options, folder, step.id)


def _check_all(folder: Path, book_id: str, failed: list[dict] | None = None):
    """check.all of the book, for guarded_write. failed: a list that gets the balance entries that fail."""
    from bookbot import ops

    def check() -> str:
        out = ops.run("check.all", {"root": str(folder), "books": [book_id], "commands": True})
        if failed is not None:
            failed.extend(b for r in out["results"] if not r["ok"] for b in (r.get("data") or {}).get("balance_failed", []))
        return "; ".join(f"{r['book']} {r['check']}: {r['detail']}" for r in out["results"] if not r["ok"])

    return check


def _book_view(folder: Path, pipeline, step, opts, snap: Snapshot):
    """(the options for the accounts of the snapshot, with the remaps of the book, the remaps, the index). A book that
    does not load: no remaps."""
    try:
        idx = index_book(book_of(folder, pipeline, step, opts), generated_files(folder, opts))
    except ConnectorError:
        return SimpleFIN().named(opts, snap), Remaps(SimpleFIN.source), None
    remaps = Remaps.of(idx, SimpleFIN.source)
    return posting_options(SimpleFIN(), opts, snap, remaps), remaps, idx


class ClaimIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    dry_run: bool = Field(default=True, description="true: check the token and claim nothing")
    root: str | None = Field(default=None, description=ROOT_HELP)


class ClaimOut(BaseModel):
    ok: bool
    claimed: bool = False
    host: str = ""
    secret: str = Field(default="", description="the reference where the access URL is stored (never the value)")
    message: str = ""


@op("simplefin.claim", ClaimIn, ClaimOut, writes=True, confirm="CLAIM", cli_only=True)
def simplefin_claim(inp: ClaimIn) -> ClaimOut:
    """Claim a SimpleFIN setup token and store the access URL at the secret of the step. Command line only.

    It reads the token from the terminal or stdin, never from an argument. A dry run checks the token (https, a host
    in allowed_hosts) and sends nothing. A token works one time only."""
    _, _, step, opts = _step(inp.root, inp.step)
    if not step.secret.startswith("keychain:"):
        raise OpError(f"step {step.id}: claim stores the access URL in the keychain, so `secret` must be keychain:NAME "
                      f"(it is {step.secret or 'empty'})")
    token = read_setup_token().strip()
    if not token:
        raise OpError("no setup token. Paste it at the prompt, or send it on stdin")
    try:
        host = check_url(decode_setup_token(token), opts.allowed_hosts, "claim URL").hostname or ""
    except SimpleFINError as e:
        return ClaimOut(ok=False, message=str(e))
    if inp.dry_run:
        return ClaimOut(ok=True, host=host, secret=step.secret,
                        message="the token is good. Run again with --no-dry-run to claim it: it works one time only.")
    try:
        access = claim(token, opts.allowed_hosts)
        secret_refs.store(step.secret, access)
        if secret_refs.resolve(step.secret) != access:
            raise secret_refs.SecretError("the keychain does not give back the stored value")
    except (SimpleFINError, secret_refs.SecretError, TLSError) as e:
        return ClaimOut(ok=False, host=host, secret=step.secret, message=str(e))
    note = ""
    try:
        check_url(access, opts.allowed_hosts, "access URL")
    except SimpleFINError as e:
        note = f" Note: {e}. A fetch refuses it until then."
    return ClaimOut(ok=True, claimed=True, host=host, secret=step.secret,
                    message=f"claimed. The access URL is stored at {step.secret}.{note}")


class AccountsIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    root: str | None = Field(default=None, description=ROOT_HELP)


class AccountRow(BaseModel):
    id: str
    name: str
    connection: str
    currency: str
    balance: str
    balance_date: str
    mapped: str = Field(default="", description="the book account in the step options (or by a remap), or empty")
    ignored: bool = False
    remapped_from: list[str] = Field(default_factory=list, description="old ids that a remap gives to this id")


class AccountsOut(BaseModel):
    ok: bool
    accounts: list[AccountRow] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    snapshot: str = Field(default="", description="the saved answer that the list comes from")
    as_of: str = Field(default="", description="when the server gave that answer (ISO time)")
    age_hours: float | None = Field(default=None, description="how old that answer is, in hours")
    requests_today: int = 0
    max_requests: int = 0
    message: str = ""


def _age(as_of: str, now: dt.datetime) -> float | None:
    try:
        then = dt.datetime.fromisoformat(as_of)
    except ValueError:
        return None
    then = then if then.tzinfo else then.astimezone()
    return round((now - then).total_seconds() / 3600, 1)


def _accounts_from(folder: Path, pipeline, step, opts, path: Path, now: dt.datetime) -> AccountsOut:
    snap = Snapshot.from_json(path.read_text(encoding="utf-8"))
    eff, remaps, _ = _book_view(folder, pipeline, step, opts, snap)
    batch = SimpleFIN().normalize(snap, eff.model_copy(update={"accounts": {}, "ignore_accounts": []}))
    budget = Budget(folder / pipeline.pipeline.state_dir, step.id, opts.max_requests_per_day, now.date())
    rows = [AccountRow(id=a.id, name=a.name, connection=a.connection, currency=a.currency, balance=a.balance,
                       balance_date=a.balance_date, mapped=eff.accounts[a.id].account if a.id in eff.accounts else "",
                       ignored=a.id in eff.ignore_accounts,
                       remapped_from=sorted(o for o in remaps.pairs if remaps.ref(o) == a.id)) for a in batch.accounts]
    age = _age(snap.fetched_at, now)
    alerts = [a for a in batch.alerts if not a.startswith("NOT MAPPED")]
    return AccountsOut(ok=not batch.skipped, accounts=rows, alerts=alerts,
                       snapshot=path.name, as_of=snap.fetched_at, age_hours=age, requests_today=budget.used,
                       max_requests=opts.max_requests_per_day,
                       message=f"from the answer saved at {snap.fetched_at}"
                               + (f" ({age:g} hours old)" if age is not None else "")
                               + ". No request was made. For a list from the server now, run `bookbot "
                               f"simplefin.fetch_accounts --step {step.id}` in a terminal (one request).")


@op("simplefin.accounts", AccountsIn, AccountsOut)
def simplefin_accounts(inp: AccountsIn) -> AccountsOut:
    """List the accounts of the last saved SimpleFIN answer, with their ids, balances and mapping. No network.

    The list comes from the newest snapshot of the step (a run of the step, or simplefin.fetch_accounts) and says
    how old it is. Use the ids for `accounts` in the step options."""
    folder, pipeline, step, opts = _step(inp.root, inp.step)
    now = dt.datetime.now().astimezone()
    path = newest_snapshot(raw_dir(folder, pipeline, step.id), accounts=True)
    if path is None:
        return AccountsOut(ok=False, max_requests=opts.max_requests_per_day,
                           message=f"no saved answer yet. Run `bookbot simplefin.fetch_accounts --step {step.id}` in "
                                   "a terminal (one request), or run the step.")
    return _accounts_from(folder, pipeline, step, opts, path, now)


class FetchIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    days: int | None = Field(default=None, ge=1, description="days to fetch (default: window.days of the step)")
    root: str | None = Field(default=None, description=ROOT_HELP)


class FetchOut(BaseModel):
    ok: bool
    raw: str = Field(default="", description="the saved snapshot file, from the repo root (mode 0600)")
    requests: int = 0
    requests_today: int = 0
    max_requests: int = 0
    counts: dict[str, int] = Field(default_factory=dict)
    files: list[str] = Field(default_factory=list, description="the files that a real run would change")
    preview: str = Field(default="", description="the start of the text that a real run would add")
    alerts: list[str] = Field(default_factory=list)
    needs_decision: list[dict] = Field(default_factory=list, description="lines that wait for a decision (at most 50)")
    waiting_total: int = 0
    would_fail: bool = False
    check_errors: list[str] = Field(default_factory=list)
    summary: str = ""
    message: str = ""


@op("simplefin.fetch", FetchIn, FetchOut, cli_only=True)
def simplefin_fetch(inp: FetchIn) -> FetchOut:
    """Fetch SimpleFIN transactions, save the raw snapshot (mode 0600), and return a dry-run summary without booking.

    Command line only: requests count toward the daily budget of the step. No ledger file is modified."""
    folder, pipeline, step, opts = _step(inp.root, inp.step)
    if not step.secret:
        raise OpError(f"step {step.id}: give `secret` (keychain:NAME, env:NAME or file:PATH)")
    now = dt.datetime.now().astimezone()
    state = folder / pipeline.pipeline.state_dir
    days = min(inp.days if inp.days is not None else step.window.days, step.window.catch_up_max)
    try:
        result = run_step(folder, pipeline, step, days, dry_run=True, save=True, check=True, now=now)
    except (LedgerBusy, ConnectorError, secret_refs.SecretError, TLSError) as e:
        budget = Budget(state, step.id, opts.max_requests_per_day, now.date())
        return FetchOut(ok=False, requests_today=budget.used, max_requests=opts.max_requests_per_day,
                        alerts=[str(e)], message=str(e))
    budget = Budget(state, step.id, opts.max_requests_per_day, now.date())
    requests = int(result.report.get("requests", 0))
    skipped = bool(result.report.get("skipped")) or (not result.snapshot and requests == 0)
    waits = int(result.report.get("waiting_total", 0))
    ok = not result.would_fail and not skipped
    text = "\n".join(result.added.values())
    counts = {k: v for k, v in result.report.items()
              if isinstance(v, int) and not isinstance(v, bool) and k != "waiting_total"}
    message = (result.report.get("alerts") or ["no request was made"])[0] if skipped and not result.snapshot else (
        result.report.get("summary", ""))
    return FetchOut(
        ok=ok, raw=result.snapshot, requests=requests,
        requests_today=budget.used, max_requests=opts.max_requests_per_day,
        counts=counts, files=[] if (skipped and not result.snapshot) else result.files, preview=text[:2000],
        alerts=list(result.report.get("alerts", [])),
        needs_decision=list(result.report.get("needs_decision", [])),
        waiting_total=waits, would_fail=bool(result.would_fail),
        check_errors=list(result.check_errors), summary=result.report.get("summary", ""),
        message=message,
    )


@op("simplefin.fetch_accounts", AccountsIn, AccountsOut, cli_only=True)
def simplefin_fetch_accounts(inp: AccountsIn) -> AccountsOut:
    """Ask the SimpleFIN server for its accounts now (one request, no lines), save the answer and list them.

    Command line only: the request counts toward the daily budget of the step, and the server can turn off an
    access that asks too often. simplefin.accounts then lists the same answer with no request."""
    folder, pipeline, step, opts = _step(inp.root, inp.step)
    if not step.secret:
        raise OpError(f"step {step.id}: give `secret` (keychain:NAME, env:NAME or file:PATH)")
    now = dt.datetime.now().astimezone()
    state = folder / pipeline.pipeline.state_dir
    ctx = FetchContext(step=step.id, root=folder, days=1, today=now.date(), state_dir=state,
                       secret=lambda: secret_refs.resolve(step.secret), options=opts, now=now)
    try:
        snap = SimpleFIN().fetch(ctx, balances_only=True)
    except (SimpleFINError, secret_refs.SecretError, TLSError) as e:
        return AccountsOut(ok=False, alerts=[str(e)], max_requests=opts.max_requests_per_day, message=str(e))
    if not snap.responses:
        budget = Budget(state, step.id, opts.max_requests_per_day, now.date())
        return AccountsOut(ok=False, alerts=snap.alerts, requests_today=budget.used,
                           max_requests=opts.max_requests_per_day, message="no request was made")
    snap.step = step.id
    path = save_snapshot(raw_dir(folder, pipeline, step.id), snap, now, opts.raw_keep_days, prefix="accounts-")
    out = _accounts_from(folder, pipeline, step, opts, path, now)
    out.message = "from the server now (one request)."
    return out


class RemapIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    old: str = Field(description="the account id at the server before the reconnect (the one in the book)")
    new: str = Field(description="the account id at the server now (see simplefin.accounts)")
    dry_run: bool = True
    root: str | None = Field(default=None, description=ROOT_HELP)


class RemapOut(BaseModel):
    ok: bool
    entry: str = Field(default="", description="the entry that is added (or would be)")
    file: str = ""
    book_account: str = Field(default="", description="the book account of the old id, which the new id gets")
    lines_under_old: int = Field(default=0, description="imported entries in the book with the old id")
    new_in_last_answer: bool = Field(default=False, description="the new id is in the newest saved answer")
    would_fail: bool = Field(default=False, description="a dry run: the checks fail on a temporary copy with the entry")
    check_errors: list[str] = Field(default_factory=list, description="the checks that would fail")
    message: str = ""


@op("simplefin.remap", RemapIn, RemapOut, writes=True, confirm=REMAP_CONFIRM)
def simplefin_remap(inp: RemapIn) -> RemapOut:
    """After a reconnect at the server: record that a SimpleFIN account id is now a new id. A dry run by default.

    It adds `custom "simplefin-remap" "<old>" "<new>"` to the generated file of this year. The book is the state: a
    line booked under the old id is then known under the new id (no duplicate), the new id gets the mapping of the
    old one, and the check for changed line ids still holds a new line that looks like an old one. A real run
    (--no-dry-run, or the word REMAP on the api and ui surfaces) runs check.all and puts the file back if it fails."""
    folder, pipeline, step, opts = _step(inp.root, inp.step)
    old, new = inp.old.strip(), inp.new.strip()
    for what, ref in (("old", old), ("new", new)):
        if not REF.match(ref):
            raise OpError(f"the {what} id {ref!r} is not an account id of SimpleFIN (no space, quote or slash)")
    if old == new:
        raise OpError("the old id and the new id are the same")
    book = book_of(folder, pipeline, step, opts)
    today = dt.date.today()
    path = folder / opts.out.replace("{year}", str(today.year))
    rel = path.relative_to(folder).as_posix()
    entry = f'{today} custom "{REMAP_TYPE}" "{old}" "{new}"\n'
    try:
        parse_proposed(entry, allowed_custom=(REMAP_TYPE,))
    except WriteRejected as e:
        raise OpError(f"the entry was refused by the write guard: {e}") from None

    def plan():
        idx = index_book(book, generated_files(folder, opts))
        remaps = Remaps.of(idx, SimpleFIN.source)
        if remaps.ref(old) == remaps.ref(new):
            return None, idx, remaps
        if old in remaps.pairs:
            raise OpError(f"{old} is remapped to {remaps.ref(old)} already. Remap {remaps.ref(old)} to {new}")
        if new in remaps.pairs:
            raise OpError(f"{new} was replaced by {remaps.ref(new)} in an earlier remap. Give the newest id")
        known = with_refs(opts, [old, new, *(ref for pair in remaps.pairs.items() for ref in pair)])
        eff = apply_remaps(known, remaps)
        prefix = f"{SimpleFIN.source}:{old}/"
        lines = sum(1 for i in idx.ids if i.startswith(prefix))
        if old not in eff.accounts and old not in eff.ignore_accounts and not lines:
            raise OpError(f"{old} is not mapped in step {step.id} and no line of the book has it. Check the id "
                          "(simplefin.status lists the mapped accounts)")
        if old in eff.accounts and new in known.accounts and known.accounts[new].account != eff.accounts[old].account:
            raise OpError(f"{new} is mapped to {known.accounts[new].account} in step {step.id}, and {old} to "
                          f"{eff.accounts[old].account}. Fix the mapping first")
        check_path(path, folder, step.writes, book, idx)
        return lines, idx, eff

    last = newest_snapshot(raw_dir(folder, pipeline, step.id), accounts=True)
    seen_new = False
    if last is not None:
        try:
            batch = SimpleFIN().normalize(Snapshot.from_json(last.read_text(encoding="utf-8")), opts)
            seen_new = any(a.id == new for a in batch.accounts)
        except (ConnectorError, ValueError):
            seen_new = False
    try:
        with ledger_lock(folder, wait=0, purpose="simplefin.remap"):
            lines, idx, eff = plan()
            if lines is None:
                return RemapOut(ok=True, message=f"{old} and {new} are one account already: nothing to do")
            account = eff.accounts[old].account if old in eff.accounts else ""
            out = RemapOut(ok=True, entry=entry.rstrip("\n"), file=rel, book_account=account, lines_under_old=lines,
                           new_in_last_answer=seen_new)
            note = "" if seen_new else f" Note: {new} is not in the newest saved answer of the step."
            if inp.dry_run:
                old_text = path.read_text(encoding="utf-8") if path.exists() else HEADER.format(source=SimpleFIN.source)
                failed = dry_check(folder, pipeline, book, {path: old_text.rstrip("\n") + "\n\n" + entry})
                if failed:
                    out.ok, out.would_fail = False, True
                    out.check_errors = [f"{r.book} {r.check}: {r.detail}" for r in failed]
                    out.message = f"dry run: nothing written. {would_fail_alert(failed)}"
                    return out
                out.message = f"dry run: nothing written. Run again with --no-dry-run to add it to {rel}.{note}"
                return out

            def write() -> None:
                text = path.read_text(encoding="utf-8") if path.exists() else HEADER.format(source=SimpleFIN.source)
                write_generated(path, text.rstrip("\n") + "\n\n" + entry)

            guarded_write([path], write, _check_all(folder, book.id))
            out.message = (f"written to {rel}. Commit it. The next run of the step treats {old} and {new} as one "
                           f"account.{note}")
            return out
    except LedgerBusy as e:
        return RemapOut(ok=False, message=str(e))
    except WriteRejected as e:
        return RemapOut(ok=False, message=f"checks failed, the file was put back: {e}")
    except ConnectorError as e:
        return RemapOut(ok=False, message=str(e))


@op("simplefin.connect", connecting.ConnectIn, connecting.ConnectOut, writes=True, confirm=CONNECT_CONFIRM,
    surfaces=("cli", "mcp", "api"))
def simplefin_connect(inp: connecting.ConnectIn) -> dict:
    """Put the accounts of a SimpleFIN connection in the books: the step of sources.yaml from a fixed template, which
    account of the books each one is, and its starting balance. One save, then check.all.

    It works from the last saved answer of the server and makes no request. The accounts that are not in the list stay
    out. It always commits, and changes.undo does not take back a new connection."""
    return connecting.connect(inp)


class ReplayIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    raw: str = Field(default="", description="the snapshot file (default: the newest one of the step). It must be "
                                             "in the raw folder of the step")
    dry_run: bool = True
    root: str | None = Field(default=None, description=ROOT_HELP)


class ReplayOut(BaseModel):
    ok: bool
    raw: str = ""
    counts: dict[str, int] = Field(default_factory=dict)
    files: list[str] = Field(default_factory=list, description="the files that change (or would change)")
    preview: str = Field(default="", description="the start of the text that is added")
    alerts: list[str] = Field(default_factory=list)
    needs_decision: list[dict] = Field(default_factory=list, description="lines that wait for a decision (at most 50)")
    waiting_total: int = Field(default=0, description="all the lines that wait for a decision, also those that the "
                                                      "list has no room for")
    would_fail: bool = Field(default=False,
                             description="a dry run: the checks fail on a temporary copy with the new text")
    check_errors: list[str] = Field(default_factory=list, description="the checks that would fail")
    message: str = ""


@op("simplefin.replay", ReplayIn, ReplayOut, writes=True, confirm=CONFIRM)
def simplefin_replay(inp: ReplayIn) -> ReplayOut:
    """Post a saved SimpleFIN snapshot again, with no network: for a rule change, a test or a fix. A dry run shows
    the new entries and runs the built-in checks on a temporary copy with them (`would_fail`). A real run writes
    them, runs check.all, and puts every file back if a check fails."""
    folder, pipeline, step, opts = _step(inp.root, inp.step)
    where = raw_dir(folder, pipeline, step.id)
    path = (folder / inp.raw) if inp.raw else newest_snapshot(where)
    if path is None or not path.is_file():
        raise OpError(f"no snapshot. A run of step {step.id} saves one in {where.relative_to(folder)}")
    if where.resolve() not in path.resolve().parents:
        raise OpError(f"the snapshot must be in {where.relative_to(folder)}")
    book = book_of(folder, pipeline, step, opts)
    failed: list[dict] = []  # The balance entries that fail in the check of a real run.
    try:
        with ledger_lock(folder, wait=0, purpose="simplefin.replay"):
            preview = run_step(folder, pipeline, step, 0, raw=path, dry_run=True, check=inp.dry_run)
            if inp.dry_run or not preview.files:
                result = preview
            else:
                paths = [folder / f for f in preview.files]
                result = cast(StepRun, guarded_write(paths, lambda: run_step(folder, pipeline, step, 0, raw=path),
                                                     _check_all(folder, book.id, failed)))
    except LedgerBusy as e:
        return ReplayOut(ok=False, message=str(e))
    except WriteRejected as e:
        causes = late_line_causes(preview.report.get("late_lines", []), failed, step.id)
        return ReplayOut(ok=False, raw=preview.snapshot, alerts=[*preview.report["alerts"], *causes],
                         message=" ".join([f"checks failed, every file was put back: {e}", *causes]))
    except ConnectorError as e:
        return ReplayOut(ok=False, message=str(e))
    text = "\n".join(result.added.values())
    message = (("dry run: nothing written" if inp.dry_run else "written. Commit it, or run pipeline.run next time")
               if result.files else "nothing new")
    if result.would_fail:
        message = "dry run: nothing written. The checks would fail on the new entries, so a real run would be undone"
    waits = int(result.report.get("waiting_total", 0))
    held = held_back(result.report, waits)
    if waits > held:
        message += f". {waits - held} new line{'s wait' if waits - held > 1 else ' waits'} for a decision"
    if held:
        message += f". {held} possible duplicate{'s wait' if held > 1 else ' waits'} for a decision ({NOT_BOOKED})"
    return ReplayOut(ok=not result.would_fail, raw=result.snapshot,
                     counts={k: v for k, v in result.report.items()
                             if isinstance(v, int) and not isinstance(v, bool) and k != "waiting_total"},
                     files=result.files, preview=text[:2000], alerts=result.report["alerts"],
                     needs_decision=result.report["needs_decision"], waiting_total=waits,
                     would_fail=bool(result.would_fail), check_errors=result.check_errors, message=message)


class StatusIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    root: str | None = Field(default=None, description=ROOT_HELP)


class AccountState(BaseModel):
    id: str
    name: str
    mapped: str
    balance_date: str
    last_line: str = Field(default="", description="the date of the newest imported line in the book")
    dormant: bool = Field(default=False, description="no imported line for 45 days or more (a replaced card?)")


class StatusOut(BaseModel):
    ok: bool
    requests_today: int = 0
    max_requests: int = 0
    last_snapshot: str = ""
    last_fetch: str = ""
    errors: list[str] = Field(default_factory=list, description="the errlist of the last fetch")
    accounts: list[AccountState] = Field(default_factory=list)
    not_mapped: list[str] = Field(default_factory=list)
    remaps: list[str] = Field(default_factory=list, description="the account remaps of the book: old -> new")


DORMANT_DAYS = 45


@op("simplefin.status", StatusIn, StatusOut)
def simplefin_status(inp: StatusIn) -> StatusOut:
    """Show the SimpleFIN state of a step: the requests of today, the errors and balance dates of the last fetch,
    the accounts that are not mapped and the mapped accounts with no line for 45 days. It reads files only."""
    folder, pipeline, step, opts = _step(inp.root, inp.step)
    today = dt.date.today()
    budget = Budget(folder / pipeline.pipeline.state_dir, step.id, opts.max_requests_per_day, today)
    out = StatusOut(ok=True, requests_today=budget.used, max_requests=opts.max_requests_per_day)
    path = newest_snapshot(raw_dir(folder, pipeline, step.id))
    if path is None:
        return out
    snap = Snapshot.from_json(path.read_text(encoding="utf-8"))
    out.last_snapshot, out.last_fetch = path.name, snap.fetched_at
    eff, remaps, idx = _book_view(folder, pipeline, step, opts, snap)
    out.remaps = [f"{old} -> {new}" for old, new in sorted(remaps.pairs.items())]
    batch = SimpleFIN().normalize(snap, eff)
    out.errors = [a for a in batch.alerts if a.startswith("SIMPLEFIN")]
    out.not_mapped = [f"{a.id} ({a.connection} {a.name})".strip() for a in batch.accounts
                      if not a.mapped and a.id not in eff.ignore_accounts]
    for a in batch.accounts:
        if not a.mapped:
            continue
        prefix = f"{SimpleFIN.source}:{a.id}/"
        last = max((k.date for k in (idx.known.get(a.mapped, []) if idx else [])
                    if remaps.id(k.import_id).startswith(prefix)), default=None)
        out.accounts.append(AccountState(id=a.id, name=a.name, mapped=a.mapped, balance_date=a.balance_date,
                                         last_line=str(last or ""),
                                         dormant=bool(last and (today - last).days >= DORMANT_DAYS)))
    out.ok = not out.errors
    return out

