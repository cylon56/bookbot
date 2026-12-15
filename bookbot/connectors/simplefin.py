"""SimpleFIN: bank and card lines from a SimpleFIN server (SimpleFIN Bridge, or another server of the protocol).

Protocol: https://www.simplefin.org/protocol.html (version 2; version 1 still works).

  1. A person makes a setup token at the server. The token is a claim URL in base64. `bookbot simplefin.claim`
     reads it from the terminal, sends one POST to the claim URL, and stores the answer (the access URL) at the
     `secret` reference of the step. The claim command is for the command line only: never an MCP tool.
  2. Each run: GET <access URL>/accounts with start-date, end-date, pending and version. HTTP Basic auth with the
     user and password of the access URL. At most `chunk_days` days in one request (MAX_RANGE_DAYS, 45: the
     SimpleFIN Bridge refuses a longer range). A request with no end-date reaches to now, so it counts too.
     A daily run asks for the last 14 days (WINDOW_DAYS, unless the step sets `window.days`): each line is seen in
     many runs, so a line that posts late, with an older date, still comes in.

The import-id of a line is `simplefin:<account id>/<line id>`. A reconnect at the server can give an account a new
id: `bookbot simplefin.remap` records `custom "simplefin-remap" "<old>" "<new>"` in the book, and the posting code
then treats the two ids as one account (see bookbot.connectors.post).

Safety:
- Only https, and only a host in `allowed_hosts`, for the claim URL and the access URL. No redirect is followed: a
  request with credentials goes to the one host that was checked.
- The access URL is a secret. It is never printed, logged or saved. The raw responses are saved (mode 0600, not in
  git) and hold no credential.
- The server allows about 24 requests a day. A local budget (`max_requests_per_day`, default 6) stops a run before it
  asks for more. Over the limit, the server can turn the access off.
- `errlist` of the server is shown as alerts: the server asks each app to show it.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal, TypeAlias
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator

from bookbot.connectors import (
    CURRENCY,
    AccountInfo,
    BalanceObs,
    Batch,
    ConnectorError,
    FetchContext,
    ImportedTxn,
    PostingOptions,
    Snapshot,
    amount_of,
    clean_text,
)
from bookbot.generated import write_generated

DEFAULT_HOSTS = ["beta-bridge.simplefin.org", "bridge.simplefin.org"]
MAX_BODY = 50 * 1024 * 1024  # Bytes. A bigger answer is an error.
STALE_DAYS = 5  # A balance date older than this is an alert: the bank connection can need a new login.
WINDOW_DAYS = 14  # The days of a daily fetch when the step does not set window.days.
# The longest range of one request, end-date less start-date. The SimpleFIN Bridge set it: since 2026-12-06 it answers
# a longer range with the errlist text "Requested date range exceeds recommended range of 45 days", and it says it may
# refuse one later. It was 90. Change it only when the Bridge changes it.
MAX_RANGE_DAYS = 45
DAY = 86400  # Seconds.
OPEN_MARGIN = 3600  # Seconds. A request with no end-date reaches to the server's now, a little after ours.


class SimpleFINError(ConnectorError):
    """A SimpleFIN request failed. The message has the host and the status only, never a credential."""


class Options(PostingOptions):
    allowed_hosts: list[str] = Field(default_factory=lambda: list(DEFAULT_HOSTS))
    version: Literal[1, 2] = 2
    max_requests_per_day: int = Field(6, ge=1, le=24)  # The server allows about 24. Keep room for the accounts list.
    chunk_days: int = Field(MAX_RANGE_DAYS, ge=1)  # Days in one request. At most MAX_RANGE_DAYS.
    timeout: int = Field(60, ge=5, le=600)  # Seconds for one request.
    raw_keep_days: int = Field(90, ge=1)  # Saved responses older than this are deleted when a fetch saves one.

    @field_validator("chunk_days")
    @classmethod
    def _chunk_days(cls, v: int) -> int:
        # Refused, not lowered: a value that the server refuses must not look as if it works.
        if v > MAX_RANGE_DAYS:
            raise ValueError(f"{v} is too many: the SimpleFIN Bridge refuses a request over {MAX_RANGE_DAYS} days. "
                             f"Set chunk_days to {MAX_RANGE_DAYS} or less, or remove it (the default is "
                             f"{MAX_RANGE_DAYS})")
        return v


# HTTP. One small function, so that a test can give its own: SimpleFIN(http=...), claim(..., http=...), or
# `with using_http(fake):` around code that makes its own SimpleFIN (the operations, run.main).


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str  # No credentials in it.
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None
    timeout: float = 60


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes


Http = Callable[[HttpRequest], HttpResponse]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None  # urllib then raises HTTPError with the 3xx status.


def urllib_http(req: HttpRequest) -> HttpResponse:
    """Send one request with urllib. A redirect is not followed. A network error raises SimpleFINError."""
    host = urllib.parse.urlsplit(req.url).hostname or "?"
    opener = urllib.request.build_opener(_NoRedirect())
    r = urllib.request.Request(req.url, data=req.body, method=req.method, headers=req.headers)
    try:
        with opener.open(r, timeout=req.timeout) as resp:
            body = resp.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise SimpleFINError(f"the answer of {host} is too big")
            return HttpResponse(resp.status, body)
    except urllib.error.HTTPError as e:
        return HttpResponse(e.code, (e.read(64 * 1024) if e.fp else b"") or b"")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SimpleFINError(f"the request to {host} failed: {type(e).__name__}") from None


_HTTP: ContextVar[Http | None] = ContextVar("bookbot_simplefin_http", default=None)


def current_http() -> Http:
    """The HTTP function of this context: the one of using_http(), else urllib."""
    return _HTTP.get() or urllib_http


@contextmanager
def using_http(http: Http) -> Iterator[Http]:
    """Use this HTTP function for each SimpleFIN request in the block (a test, or a proxy of a host app)."""
    token = _HTTP.set(http)
    try:
        yield http
    finally:
        _HTTP.reset(token)


# URLs and tokens.


def check_url(url: str, allowed_hosts: list[str], what: str = "URL") -> urllib.parse.SplitResult:
    """Refuse a URL that is not https, or whose host is not in allowed_hosts."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise SimpleFINError(f"the {what} is not a valid URL") from None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        raise SimpleFINError(f"the {what} must use https (it uses {parts.scheme or 'no scheme'!r})")
    if not host or host not in {h.lower() for h in allowed_hosts}:
        raise SimpleFINError(f"the host of the {what} ({host or 'none'}) is not in allowed_hosts "
                             f"({', '.join(allowed_hosts)}). Add it to the step options only if you trust it")
    if port not in (None, 443):
        raise SimpleFINError(f"the {what} must use port 443")
    return parts


def decode_setup_token(token: str) -> str:
    """The claim URL in a setup token (base64). Raise SimpleFINError when the token is not base64 of a URL."""
    raw = "".join(token.split())
    try:
        text = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_" if ("-" in raw or "_" in raw) else None,
                                validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise SimpleFINError("the setup token is not base64 of a URL. Copy the whole token from the server") from None
    if "://" not in text:
        raise SimpleFINError("the setup token is not base64 of a URL. Copy the whole token from the server")
    return text.strip()


def split_access_url(access_url: str, allowed_hosts: list[str]) -> tuple[str, dict[str, str]]:
    """(the base URL with no credentials, the Authorization header). Checks https and the host."""
    parts = check_url(access_url, allowed_hosts, "access URL")
    if not parts.username:
        raise SimpleFINError("the access URL has no user and password. Claim a new setup token")
    user = urllib.parse.unquote(parts.username)
    password = urllib.parse.unquote(parts.password or "")
    auth = base64.b64encode(f"{user}:{password}".encode()).decode()
    clean = urllib.parse.urlunsplit(("https", parts.hostname, parts.path.rstrip("/"), "", ""))
    return clean, {"Authorization": f"Basic {auth}"}


def claim(setup_token: str, allowed_hosts: list[str], http: Http | None = None, timeout: float = 30) -> str:
    """Exchange a setup token for the access URL: one POST to the claim URL. A token works one time only."""
    url = decode_setup_token(setup_token)
    parts = check_url(url, allowed_hosts, "claim URL")
    if parts.username or parts.password:
        raise SimpleFINError("the claim URL has credentials in it. It is not a setup token of SimpleFIN")
    resp = (http or current_http())(HttpRequest("POST", url, {"Content-Length": "0"}, b"", timeout))
    if resp.status == 403:
        raise SimpleFINError("the server refused the token (HTTP 403): it was claimed before, or it does not exist. "
                             "If you did not claim it, someone else may have: revoke it at the server and make a "
                             "new one")
    if resp.status != 200:
        raise SimpleFINError(f"the claim failed (HTTP {resp.status})")
    access = resp.body.decode("utf-8", "replace").strip()
    try:
        parts = urllib.parse.urlsplit(access)
        ok = parts.scheme == "https" and bool(parts.username) and bool(parts.hostname)
    except ValueError:
        ok = False
    if not ok:
        raise SimpleFINError("the claim answer is not an access URL (https://user:password@host/path)")
    return access


# The request budget.


class Budget:
    """The requests of one step today, in STATE_DIR/simplefin/<step>-usage.json. Not in git."""

    def __init__(self, state_dir: Path, step: str, limit: int, today: dt.date) -> None:
        self.path = state_dir / "simplefin" / f"{step}-usage.json"
        self.limit, self.today = limit, today
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.used = int(data.get("count", 0)) if data.get("day") == str(today) else 0

    def left(self) -> int:
        return max(0, self.limit - self.used)

    def take(self, n: int = 1) -> None:
        if self.used + n > self.limit:
            raise SimpleFINError(f"the request budget of today is used: {self.used} of {self.limit}, {n} more needed. "
                                 "Try again tomorrow")
        self.used += n
        write_generated(self.path, json.dumps({"day": str(self.today), "count": self.used}) + "\n")


# Dates.


def _zone(name: str):
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConnectorError(f"unknown time zone {name!r}") from None


def day_of(stamp: int | float, tz) -> dt.date:
    return dt.datetime.fromtimestamp(int(stamp), tz or dt.datetime.now().astimezone().tzinfo).date()


def stamp_of(day: dt.date, tz) -> int:
    start = dt.datetime.combine(day, dt.time(0), tz or dt.datetime.now().astimezone().tzinfo)
    return int(start.timestamp())


def windows(start: int, now: int, days: int) -> list[tuple[int, int | None]]:
    """The requests of a fetch in Unix seconds: (start-date, end-date). The end-date is not in the window. Each window
    is at most `days` days long, end-date less start-date: a DST change or a late start cannot make one longer. The
    last window has no end-date (the server reads it as its now), so it starts within `days` days of now, less
    OPEN_MARGIN. Each window starts where the one before it ends."""
    size = days * DAY
    out: list[tuple[int, int | None]] = []
    cursor = start
    while now + OPEN_MARGIN - cursor > size:
        out.append((cursor, cursor + size))
        cursor += size
    out.append((cursor, None))
    return out


# The connector.


class SimpleFIN:
    name = "simplefin"
    source = "simplefin"
    Options: TypeAlias = Options
    window_days = WINDOW_DAYS

    def __init__(self, http: Http | None = None) -> None:
        self.http = http  # None: current_http() at each request.

    def get(self, base: str, headers: dict, params: dict, timeout: float) -> tuple[int, object]:
        url = f"{base}/accounts?{urllib.parse.urlencode(params)}"
        req = HttpRequest("GET", url, {**headers, "Accept": "application/json"}, None, timeout)
        resp = (self.http or current_http())(req)
        if resp.status != 200:
            return resp.status, None
        try:
            body = json.loads(resp.body)
        except ValueError:
            body = None
        if not isinstance(body, dict):  # For example an HTML page with status 200. Never show the body.
            raise SimpleFINError(f"the answer of {urllib.parse.urlsplit(base).hostname} is not JSON (HTTP 200)")
        return 200, body

    def fetch(self, ctx: FetchContext, balances_only: bool = False) -> Snapshot:
        """Ask the server for the lines of the last ctx.days days (in windows of chunk_days). balances_only: one
        request for the accounts and their balances, with no lines (for the accounts list)."""
        opts = ctx.options
        tz = _zone(opts.timezone)
        now = ctx.now or dt.datetime.now().astimezone()
        days = max(1, ctx.days)
        start = ctx.today - dt.timedelta(days=days)
        snap = Snapshot(connector=self.name, step=ctx.step, fetched_at=now.isoformat(timespec="seconds"),
                        start=str(start), days=days)
        parts = ([(stamp_of(start, tz), None)] if balances_only
                 else windows(stamp_of(start, tz), int(now.timestamp()), min(opts.chunk_days, MAX_RANGE_DAYS)))
        base, headers = split_access_url(ctx.secret(), opts.allowed_hosts)  # Check the host before a request counts.
        budget = Budget(ctx.state_dir, ctx.step, opts.max_requests_per_day, ctx.today)
        try:
            budget.take(len(parts))
        except SimpleFINError as e:
            snap.alerts.append(f"SIMPLEFIN BUDGET: {e}")
            snap.skipped = True
            return snap
        for first, end in parts:
            params: dict[str, str] = {}
            if opts.version == 2:
                params["version"] = "2"
            if balances_only:
                params["balances-only"] = "1"
            else:
                params["start-date"] = str(first)
                if end is not None:
                    params["end-date"] = str(end)
                if opts.pending == "file":
                    params["pending"] = "1"
            status, body = self.get(base, headers, params, opts.timeout)
            snap.responses.append({"what": "accounts", "params": params, "status": status, "body": body})
            if status != 200:
                break  # The next window gets the same answer, and each request counts.
        return snap

    def normalize(self, snap: Snapshot, opts: Options) -> Batch:
        """The records of a snapshot. Pure."""
        tz = _zone(opts.timezone)
        batch = Batch(alerts=list(snap.alerts), skipped=snap.skipped,
                      window_start=dt.date.fromisoformat(snap.start) if snap.start else None)
        accounts: dict[str, dict] = {}
        names: dict[str, str] = {}
        got = False
        for r in snap.responses:
            status, body = r.get("status"), r.get("body")
            if status == 402:
                batch.alerts.append("SIMPLEFIN: the subscription at the server has lapsed (HTTP 402). Renew it there.")
                continue
            if status == 403:
                batch.alerts.append(f"SIMPLEFIN: the server refused the access (HTTP 403). It may be revoked. Run "
                                    f"`bookbot simplefin.claim --step {snap.step}` with a new setup token.")
                continue
            if status != 200 or not isinstance(body, dict):
                batch.alerts.append(f"SIMPLEFIN: the request failed (HTTP {status}).")
                continue
            got = True
            for c in body.get("connections") or []:
                if isinstance(c, dict) and c.get("conn_id"):
                    names[str(c["conn_id"])] = clean_text(c.get("name"), 80)
            errlist = body.get("errlist")
            for e in errlist if isinstance(errlist, list) else []:
                if isinstance(e, dict):
                    code, msg = clean_text(e.get("code"), 40), clean_text(e.get("msg"), 200)
                    conn = names.get(str(e.get("conn_id") or ""), "") or clean_text(e.get("conn_id"), 40)
                    auth = code.startswith(("con.auth", "gen.auth"))
                    hint = f" Reconnect {conn or 'the bank'} at the server." if auth else ""
                    if "range exceeds" in msg.lower():
                        hint = (f" The server allows fewer days in one request. Lower chunk_days in the step options "
                                f"(it is {opts.chunk_days}).")
                    head = f"SIMPLEFIN {code}" if code else "SIMPLEFIN"
                    batch.alerts.append(f"{head}: {msg}{f' ({conn})' if conn else ''}.{hint}")
            if not errlist:
                for e in body.get("errors") or []:  # Version 1. Deprecated in version 2.
                    batch.alerts.append(f"SIMPLEFIN: {clean_text(e, 200)}")
            for a in body.get("accounts") or []:
                if not isinstance(a, dict) or not a.get("id"):
                    continue
                aid = str(a["id"])
                item = accounts.setdefault(aid, {"txns": {}})
                if int(a.get("balance-date") or 0) >= int(item.get("balance-date") or 0):
                    item.update({k: v for k, v in a.items() if k != "transactions"})
                for t in a.get("transactions") or []:
                    if isinstance(t, dict) and t.get("id"):
                        item["txns"][str(t["id"])] = t
        if snap.responses and not got:
            batch.skipped = True
        today = (dt.datetime.fromisoformat(snap.fetched_at).date() if snap.fetched_at else dt.date.today())
        for aid in sorted(accounts):
            self._account(aid, accounts[aid], names, opts, tz, today, batch)
        batch.alerts = list(dict.fromkeys(batch.alerts))
        return batch

    def _account(self, aid: str, a: dict, names: dict, opts: Options, tz, today: dt.date, batch: Batch) -> None:
        org = a.get("org") or {}
        conn = str(a.get("conn_id") or org.get("domain") or org.get("sfin-url") or "-")
        bank = names.get(conn) or clean_text(org.get("name"), 80)
        name = clean_text(a.get("name"), 80)
        m = opts.accounts.get(aid)
        currency = str(a.get("currency") or "")
        balance_date = day_of(a["balance-date"], tz) if a.get("balance-date") else None
        batch.accounts.append(AccountInfo(id=aid, name=name, connection=bank or conn, currency=currency,
                                          balance=str(a.get("balance", "")), balance_date=str(balance_date or ""),
                                          mapped=m.account if m else ""))
        prefix = f"{self.source}:{aid}/"  # No connection id: a reconnect is an account remap, not new ids for all.
        posted = {tid for tid, t in a["txns"].items() if not _is_pending(t)}
        batch.seen |= {prefix + tid for tid in posted}
        if aid in opts.ignore_accounts:
            return
        if m is None:
            batch.counts["unmapped"] = batch.counts.get("unmapped", 0) + 1
            batch.alerts.append(f"NOT MAPPED: SimpleFIN account {aid} ({' '.join(x for x in (bank, name) if x)}). "
                                "Map it in the step options (accounts), or list it in ignore_accounts. If the server "
                                "gave a mapped account this new id (a reconnect), run `bookbot simplefin.remap`.")
            return
        cur = m.currency or currency
        if not CURRENCY.match(cur):
            batch.alerts.append(f"CURRENCY: SimpleFIN account {aid} has the currency {clean_text(currency, 60)!r}. Set "
                                "`currency` in its mapping to import it.")
            return
        if balance_date and (today - balance_date).days > STALE_DAYS:
            batch.alerts.append(f"BALANCE OLD: {m.account}: the balance date is {balance_date}. The bank connection "
                                "may need a new login at the server.")
        sign = Decimal(-1) if m.invert else Decimal(1)
        amounts: dict[str, Decimal | None] = {}  # Each amount is parsed once. None: not a valid amount.
        for tid in sorted(a["txns"]):
            try:
                amounts[tid] = amount_of(a["txns"][tid].get("amount")) * sign
            except ValueError:
                amounts[tid] = None
        for tid in sorted(a["txns"]):
            t = a["txns"][tid]
            pending = _is_pending(t)
            when = (t.get("posted") if not pending
                    else (t.get("transacted_at") or t.get("posted") or a.get("balance-date")))
            if not when:
                batch.alerts.append(f"LINE WITH NO DATE: {m.account}: line {clean_text(tid, 60)} was not imported.")
                continue
            amount = amounts[tid]
            if amount is None:
                batch.alerts.append(f"BAD AMOUNT: {m.account}: line {clean_text(tid, 60)} was not imported.")
                continue
            batch.txns.append(ImportedTxn(
                import_id=prefix + tid, account_ref=aid, date=day_of(when, tz), amount=amount, currency=cur,
                narration=clean_text(t.get("description") or t.get("memo") or t.get("payee") or "(no description)"),
                payee=clean_text(t.get("payee")) or None, pending=pending,
                transacted=day_of(t["transacted_at"], tz) if t.get("transacted_at") else None))
        if a.get("balance") not in (None, "") and a.get("balance-date"):
            try:
                amount = amount_of(a["balance"]) * sign
            except ValueError:
                batch.alerts.append(f"BAD AMOUNT: {m.account}: the balance was not read.")
                return
            stamp = int(a["balance-date"])
            day = day_of(stamp, tz)
            # The balance at the start of the balance day: the balance less the lines of that day that it holds
            # (posted at or before the balance time). As csv, ofx and evm do. A line of that day that comes in a later
            # fetch (a bank that posts late) then does not make the balance entry wrong.
            held = [tid for tid, t in a["txns"].items() if not _is_pending(t) and int(t.get("posted") or 0) <= stamp
                    and day_of(t["posted"], tz) == day]
            held_amounts = [amounts[tid] for tid in held]
            if any(x is None for x in held_amounts):
                batch.alerts.append(f"BAD AMOUNT: {m.account}: a line of the balance day has no valid amount, so the "
                                    "balance is not checked this run.")
                return
            earlier = sum((x for x in held_amounts if x is not None), Decimal(0))
            batch.balances.append(BalanceObs(account_ref=aid, on=day, amount=amount - earlier,
                                             currency=cur, reported_at=dt.datetime.fromtimestamp(stamp, dt.UTC)))


def _is_pending(t: dict) -> bool:
    return t.get("pending") is True or not int(t.get("posted") or 0)

