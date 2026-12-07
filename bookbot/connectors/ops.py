"""The SimpleFIN operations. Importing this module registers them.

  simplefin.claim     Command line only. Read a setup token from the terminal, claim it, store the access URL.
  simplefin.accounts  The accounts at the server, with their ids and whether the step maps them. One request.
  simplefin.replay    Post a saved snapshot again, with no network. A dry run by default.
  simplefin.status    The requests of today, the last errors, the balance dates, the accounts that are not mapped.

A real fetch and post is a step of the pipeline (pipeline.run): it has the checks, the undo and the commit.
"""

from __future__ import annotations

import datetime as dt
import getpass
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from bookbot.config import find_root
from bookbot.connectors import ConnectorError, FetchContext, Snapshot, check_options
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.run import book_of, load_step, newest_snapshot, raw_dir, run_step, save_snapshot
from bookbot.connectors.simplefin import Budget, SimpleFIN, SimpleFINError, check_url, claim, decode_setup_token
from bookbot.ops import OpError, op
from bookbot.write.guard import WriteRejected, guarded_write
from bookbot.write.lock import LedgerBusy, ledger_lock

CONFIRM = "REFRESH"
ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"
_http = None  # A test sets its own HTTP function here. None: urllib.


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
    return folder, pipeline, step, check_options(step.connector, step.options)


def _connector() -> SimpleFIN:
    return SimpleFIN(_http) if _http else SimpleFIN()


class ClaimIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    dry_run: bool = Field(True, description="true: check the token and claim nothing")
    root: str | None = Field(None, description=ROOT_HELP)


class ClaimOut(BaseModel):
    ok: bool
    claimed: bool = False
    host: str = ""
    secret: str = Field("", description="the reference where the access URL is stored (never the value)")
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
        access = claim(token, opts.allowed_hosts, _http) if _http else claim(token, opts.allowed_hosts)
        secret_refs.store(step.secret, access)
        if secret_refs.resolve(step.secret) != access:
            raise secret_refs.SecretError("the keychain does not give back the stored value")
    except (SimpleFINError, secret_refs.SecretError) as e:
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
    root: str | None = Field(None, description=ROOT_HELP)


class AccountRow(BaseModel):
    id: str
    name: str
    connection: str
    currency: str
    balance: str
    balance_date: str
    mapped: str = Field("", description="the book account in the step options, or empty")
    ignored: bool = False


class AccountsOut(BaseModel):
    ok: bool
    accounts: list[AccountRow] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    requests_today: int = 0
    max_requests: int = 0


@op("simplefin.accounts", AccountsIn, AccountsOut)
def simplefin_accounts(inp: AccountsIn) -> AccountsOut:
    """List the accounts at the SimpleFIN server, with their ids, balances and mapping. One request (no lines).

    Use the ids for `accounts` in the step options. The request counts toward the daily budget of the step."""
    folder, pipeline, step, opts = _step(inp.root, inp.step)
    if not step.secret:
        raise OpError(f"step {step.id}: give `secret` (keychain:NAME or env:NAME)")
    now = dt.datetime.now().astimezone()
    state = folder / pipeline.pipeline.state_dir
    ctx = FetchContext(step=step.id, root=folder, days=1, today=now.date(), state_dir=state,
                       secret=lambda: secret_refs.resolve(step.secret), options=opts, now=now)
    conn = _connector()
    try:
        snap = conn.fetch(ctx, balances_only=True)
    except (SimpleFINError, secret_refs.SecretError) as e:
        return AccountsOut(ok=False, alerts=[str(e)])
    if snap.responses:
        snap.step = step.id
        save_snapshot(raw_dir(folder, pipeline, step.id), snap, now, opts.raw_keep_days, prefix="accounts-")
    batch = conn.normalize(snap, opts.model_copy(update={"accounts": {}, "ignore_accounts": []}))
    budget = Budget(state, step.id, opts.max_requests_per_day, now.date())
    rows = [AccountRow(id=a.id, name=a.name, connection=a.connection, currency=a.currency, balance=a.balance,
                       balance_date=a.balance_date, mapped=opts.accounts[a.id].account if a.id in opts.accounts else "",
                       ignored=a.id in opts.ignore_accounts) for a in batch.accounts]
    alerts = [a for a in batch.alerts if not a.startswith("NOT MAPPED")]
    return AccountsOut(ok=not batch.skipped, accounts=rows, alerts=alerts, requests_today=budget.used,
                       max_requests=opts.max_requests_per_day)


class ReplayIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    raw: str = Field("", description="the snapshot file (default: the newest one of the step). It must be in the "
                                     "raw folder of the step")
    dry_run: bool = True
    root: str | None = Field(None, description=ROOT_HELP)


class ReplayOut(BaseModel):
    ok: bool
    raw: str = ""
    counts: dict[str, int] = Field(default_factory=dict)
    files: list[str] = Field(default_factory=list, description="the files that change (or would change)")
    preview: str = Field("", description="the start of the text that is added")
    alerts: list[str] = Field(default_factory=list)
    needs_decision: list[dict] = Field(default_factory=list)
    message: str = ""


@op("simplefin.replay", ReplayIn, ReplayOut, writes=True, confirm=CONFIRM)
def simplefin_replay(inp: ReplayIn) -> ReplayOut:
    """Post a saved SimpleFIN snapshot again, with no network: for a rule change, a test or a fix. A dry run shows
    the new entries. A real run writes them, runs check.all, and puts every file back if a check fails."""
    from bookbot import ops

    folder, pipeline, step, opts = _step(inp.root, inp.step)
    where = raw_dir(folder, pipeline, step.id)
    path = (folder / inp.raw) if inp.raw else newest_snapshot(where)
    if path is None or not path.is_file():
        raise OpError(f"no snapshot. A run of step {step.id} saves one in {where.relative_to(folder)}")
    if where.resolve() not in path.resolve().parents:
        raise OpError(f"the snapshot must be in {where.relative_to(folder)}")
    book = book_of(folder, pipeline, step, opts)
    try:
        with ledger_lock(folder, wait=0, purpose="simplefin.replay"):
            preview = run_step(folder, pipeline, step, 0, raw=path, dry_run=True)
            if inp.dry_run or not preview.files:
                result = preview
            else:
                paths = [folder / f for f in preview.files]

                def check() -> str:
                    out = ops.run("check.all", {"root": str(folder), "books": [book.id], "commands": True})
                    bad = [f"{r['book']} {r['check']}: {r['detail']}" for r in out["results"] if not r["ok"]]
                    return "; ".join(bad)

                result = guarded_write(paths, lambda: run_step(folder, pipeline, step, 0, raw=path), check)
    except LedgerBusy as e:
        return ReplayOut(ok=False, message=str(e))
    except WriteRejected as e:
        return ReplayOut(ok=False, raw=preview.snapshot, message=f"checks failed, every file was put back: {e}")
    except ConnectorError as e:
        return ReplayOut(ok=False, message=str(e))
    text = "\n".join(result.added.values())
    return ReplayOut(ok=True, raw=result.snapshot, counts={k: v for k, v in result.report.items() if isinstance(v, int)
                                                           and not isinstance(v, bool)},
                     files=result.files, preview=text[:2000], alerts=result.report["alerts"],
                     needs_decision=result.report["needs_decision"][:50],
                     message=("dry run: nothing written" if inp.dry_run else "written. Commit it, or run "
                              "pipeline.run next time") if result.files else "nothing new")


class StatusIn(BaseModel):
    step: str = Field(description="the id of the SimpleFIN step in sources.yaml")
    root: str | None = Field(None, description=ROOT_HELP)


class AccountState(BaseModel):
    id: str
    name: str
    mapped: str
    balance_date: str
    last_line: str = Field("", description="the date of the newest imported line in the book")
    dormant: bool = Field(False, description="no imported line for 45 days or more (a replaced card?)")


class StatusOut(BaseModel):
    ok: bool
    requests_today: int = 0
    max_requests: int = 0
    last_snapshot: str = ""
    last_fetch: str = ""
    errors: list[str] = Field(default_factory=list, description="the errlist of the last fetch")
    accounts: list[AccountState] = Field(default_factory=list)
    not_mapped: list[str] = Field(default_factory=list)


DORMANT_DAYS = 45


@op("simplefin.status", StatusIn, StatusOut)
def simplefin_status(inp: StatusIn) -> StatusOut:
    """Show the SimpleFIN state of a step: the requests of today, the errors and balance dates of the last fetch,
    the accounts that are not mapped and the mapped accounts with no line for 45 days. It reads files only."""
    from bookbot.connectors.post import index_book

    folder, pipeline, step, opts = _step(inp.root, inp.step)
    today = dt.date.today()
    budget = Budget(folder / pipeline.pipeline.state_dir, step.id, opts.max_requests_per_day, today)
    out = StatusOut(ok=True, requests_today=budget.used, max_requests=opts.max_requests_per_day)
    path = newest_snapshot(raw_dir(folder, pipeline, step.id))
    if path is None:
        return out
    snap = Snapshot.from_json(path.read_text())
    out.last_snapshot, out.last_fetch = path.name, snap.fetched_at
    batch = SimpleFIN().normalize(snap, opts)
    out.errors = [a for a in batch.alerts if a.startswith("SIMPLEFIN")]
    out.not_mapped = [f"{a.id} ({a.connection} {a.name})".strip() for a in batch.accounts
                      if not a.mapped and a.id not in opts.ignore_accounts]
    try:
        idx = index_book(book_of(folder, pipeline, step, opts), [])
    except ConnectorError:
        idx = None
    for a in batch.accounts:
        if not a.mapped:
            continue
        last = max((k.date for k in (idx.known.get(a.mapped, []) if idx else [])
                    if k.import_id.startswith(f"{SimpleFIN.source}:") and f"/{a.id}/" in k.import_id), default=None)
        out.accounts.append(AccountState(id=a.id, name=a.name, mapped=a.mapped, balance_date=a.balance_date,
                                         last_line=str(last or ""),
                                         dormant=bool(last and (today - last).days >= DORMANT_DAYS)))
    out.ok = not out.errors
    return out

