"""Prices: daily exchange rates of the European Central Bank, as Beancount `price` entries. Opt-in, no API key.

  options:
    out: books/personal/prices.beancount   # one file, inside the repo; the book must include it
    base: USD                              # the currency of every price
    fx: [EUR, GBP]                         # the currencies to price in `base`
    since: ""                              # YYYY-MM-DD for a first fill. Empty: the last 7 days (window.days)

Each run asks Frankfurter (https://frankfurter.dev, API v2, `/v2/rates` with `providers=ECB`) for the reference rate
of each currency of `fx` in `base`, one request each (`base=EUR&quotes=USD`), so the price is the published number
with no division. It asks from the first day of the window to today: a week always holds an ECB day, over a weekend
or a holiday too. Then it appends `YYYY-MM-DD price <CURRENCY> <rate> <base>` lines to `out`, sorted by date and
currency. (Frankfurter's v1 API is deprecated since 2026-05-18 and names /v2/rates as its successor; v2 with
providers=ECB gives the same ECB numbers.)

Stock and fund prices are not here: no free service answers a program without a key or an anti-bot check, and a close
has splits and a quote currency to get right. Use a price plugin or a `run:` step with the API that you choose.

Safety and accounting:
- Only https, and only the host api.frankfurter.dev. A redirect to another host, or to http, is refused. A request
  waits at most 20 seconds, and an answer over 2 MiB is refused. It says `User-Agent: bookbot/<version>`, and nothing
  about the person or the computer.
- The options are checked: each currency is 3 capital letters (all of it: "USD\\n" is refused), so nothing of the
  options can change the URL or a path.
- A rate must be a finite number above 0; anything else is left out, with an alert.
- A price that the book (or `out`) has for the same day, currency and base is not written again. Lines of `out` are
  never changed: new lines are appended.
- A price dated in a closed year or a closed month of any book that loads `out` is not written: a fetch never changes
  a closed period, its snapshot or its lock. The daily window often reaches into a month that was just closed; those
  prices are counted (`closed`) with no alert. A `since` that reaches into a closed period gives a CLOSED PERIOD alert.
- `out` is a .beancount path inside the repo (also after links are followed): never the main file or the locks file of
  a book, and checked against the `writes` of the step before it is read.

The plugin `prices` is off until books.yaml lists it (`plugins: {prices: {}}`): it sends the names of the currencies
to a public service. The requests go through `Prices(http=...)` in a test, or `using_http(fake)` of the SimpleFIN
module.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from http.client import HTTPException
from pathlib import Path
from typing import TypeAlias

from beancount import loader
from beancount.core import data
from beancount.parser import parser
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bookbot.config import Book, load_books
from bookbot.connectors import Batch, ConnectorError, FetchContext, Snapshot, amount_of, clean_text
from bookbot.connectors.post import Index, Result, _closed, _guard, book_loads, check_path, index_book
from bookbot.connectors.simplefin import (
    Http,
    HttpRequest,
    HttpResponse,
    current_http,
    urllib_http,
    with_user_agent,
)
from bookbot.periods.closed import last_closed_year
from bookbot.periods.month_close import closed_months

FRANKFURTER = "https://api.frankfurter.dev/v2/rates"
PROVIDER = "ECB"  # The European Central Bank: its reference rates, as v1 gave them.
ALLOWED_HOSTS = frozenset({"api.frankfurter.dev"})
TIMEOUT = 20  # Seconds for one request.
MAX_BODY = 2 * 1024 * 1024  # Bytes. A bigger answer is refused.
MAX_REDIRECTS = 3
ISO = re.compile(r"[A-Z]{3}")  # Always with fullmatch.
# `out`: a relative POSIX path inside the repo to a .beancount file, each part plain (no "..", no hidden part, no
# drive, no backslash). Always with fullmatch.
OUT_PATH = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.beancount")
HEADER = ("; Exchange rates fetched by bookbot (prices): the reference rates of the European Central Bank, through\n"
          "; Frankfurter. Generated: new lines are appended, and a line is never changed. A person may add or fix a "
          "price.\n")


class PricesError(ConnectorError):
    """A price request was refused or failed. The message has the host only."""


class Options(BaseModel):
    """The options of a prices step. Not PostingOptions: a price is not a line of an account."""

    model_config = ConfigDict(extra="forbid")
    out: str
    base: str = "USD"
    fx: list[str] = Field(min_length=1, max_length=30)
    since: str = ""  # YYYY-MM-DD. Empty: the window of the step (7 days by default).
    book: str = ""  # The book of the step. Empty: the book of the sources that the step feeds.
    raw_keep_days: int = Field(90, ge=1)

    @field_validator("out")
    @classmethod
    def _out(cls, v: str) -> str:
        if not OUT_PATH.fullmatch(v) or ".." in v.split("/"):
            raise ValueError("`out` is a .beancount path inside the repo, from its root (for example "
                             "books/personal/prices.beancount)")
        if v.rsplit("/", 1)[-1] in ("main.beancount", "locks.beancount"):
            raise ValueError("`out` is a file of its own, never the main file or the locks file of a book")
        return v

    @field_validator("base")
    @classmethod
    def _base(cls, v: str) -> str:
        if not ISO.fullmatch(v):
            raise ValueError(f"{clean_text(v, 20)!r} is not a currency code (3 capital letters, for example USD)")
        return v

    @field_validator("fx")
    @classmethod
    def _fx(cls, v: list[str]) -> list[str]:
        for cur in v:
            if not isinstance(cur, str) or not ISO.fullmatch(cur):
                raise ValueError(f"{clean_text(cur, 20)!r} is not a currency code (3 capital letters, for example EUR)")
        if len(set(v)) != len(v):
            raise ValueError("a currency is in `fx` twice")
        return v

    @field_validator("since")
    @classmethod
    def _since(cls, v: str) -> str:
        if v:
            try:
                if dt.date.fromisoformat(v).isoformat() != v:
                    raise ValueError
            except ValueError:
                raise ValueError(f"{clean_text(v, 20)!r} is not a date YYYY-MM-DD") from None
        return v

    @model_validator(mode="after")
    def _base_not_in_fx(self):
        if self.base in self.fx:
            raise ValueError(f"{self.base} is the base: it cannot be in `fx`")
        return self


# Records.


@dataclass(frozen=True)
class PriceObs:
    """One price: 1 `commodity` was worth `amount` `currency` on `date`."""

    date: dt.date
    commodity: str
    amount: Decimal
    currency: str


@dataclass
class PriceBatch(Batch):
    """The result of normalize: prices, and no lines."""

    prices: list[PriceObs] = field(default_factory=list)


# HTTP.


def check_url(url: str) -> None:
    """Refuse a URL that is not https on port 443 of an allowed host, or that has a user or a password."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise PricesError("a price URL is not valid") from None
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or host not in ALLOWED_HOSTS or port not in (None, 443) or parts.username
            or parts.password):
        raise PricesError(f"refused a request to {host or 'no host'} ({parts.scheme or 'no scheme'}): prices go to "
                          f"{' and '.join(sorted(ALLOWED_HOSTS))} over https only")


class _AllowlistRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to https on an allowed host, and at most MAX_REDIRECTS times."""

    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        url = urllib.parse.urljoin(req.full_url, newurl)
        check_url(url)
        return super().redirect_request(req, fp, code, msg, headers, url)


def prices_http(req: HttpRequest) -> HttpResponse:
    """Send one request with urllib: an allowed host, a redirect only to one, a timeout and a cap on the answer."""
    check_url(req.url)
    host = urllib.parse.urlsplit(req.url).hostname or "?"
    opener = urllib.request.build_opener(_AllowlistRedirect())
    try:
        r = urllib.request.Request(req.url, data=req.body, method=req.method, headers=with_user_agent(req.headers))
        with opener.open(r, timeout=min(req.timeout, TIMEOUT)) as resp:
            body = resp.read(MAX_BODY + 1)
            return HttpResponse(resp.status, body)
    except urllib.error.HTTPError as e:
        e.close()
        return HttpResponse(e.code, b"")
    except (urllib.error.URLError, HTTPException, OSError, ValueError) as e:
        raise PricesError(f"the request to {host} failed: {type(e).__name__}") from None


# Values.


def price_of(value: object) -> Decimal:
    """A price of a service. Raise ValueError unless it is a finite number above 0 (not "N/D", 0, NaN, Infinity)."""
    if isinstance(value, bool):
        raise ValueError("not a number")
    n = amount_of(value)
    if n <= 0:
        raise ValueError("not above 0")
    return n


# The connector.


class Prices:
    name = "prices"
    source = "prices"
    needs_secret = False
    window_days = 7  # The days of a daily fetch when the step does not set window.days: a week always has a rate.
    Options: TypeAlias = Options

    def __init__(self, http: Http | None = None) -> None:
        self.http = http  # None: using_http() of SimpleFIN when a test or a host app sets one, else prices_http.

    def _send(self) -> Http:
        if self.http is not None:
            return self.http
        h = current_http()
        return prices_http if h is urllib_http else h

    def fetch(self, ctx: FetchContext) -> Snapshot:
        opts: Options = ctx.options
        now = ctx.now or dt.datetime.now().astimezone()
        end = ctx.today
        start = dt.date.fromisoformat(opts.since) if opts.since else end - dt.timedelta(days=max(7, ctx.days))
        start = min(start, end)
        snap = Snapshot(connector=self.name, step=ctx.step, fetched_at=now.isoformat(timespec="seconds"),
                        start=str(start), days=(end - start).days)
        send = self._send()
        for cur in sorted(opts.fx):
            url = f"{FRANKFURTER}?" + urllib.parse.urlencode(
                {"base": cur, "quotes": opts.base, "from": str(start), "to": str(end), "providers": PROVIDER})
            check_url(url)
            params = {"currency": cur, "start": str(start), "end": str(end)}
            try:
                resp = send(HttpRequest("GET", url, {"Accept": "application/json"}, None, TIMEOUT))
            except ConnectorError as e:
                snap.alerts.append(f"PRICES: {cur}: {e}. No price of {cur} this run.")
                continue
            if len(resp.body) > MAX_BODY:
                snap.alerts.append(f"PRICES: {cur}: the answer is over {MAX_BODY // (1024 * 1024)} MiB. It was "
                                   "refused. Fetch fewer days (since).")
                snap.responses.append({"what": "fx", "params": params, "status": 413, "body": ""})
                continue
            snap.responses.append({"what": "fx", "params": params, "status": resp.status,
                                   "body": resp.body.decode("utf-8", "replace") if resp.status == 200 else ""})
            if resp.status != 200:
                snap.alerts.append(f"PRICES: {cur}: HTTP {resp.status}. No price of {cur} this run.")
        if not any(r["status"] == 200 for r in snap.responses):
            snap.skipped = True
        return snap

    def normalize(self, snap: Snapshot, opts: Options) -> PriceBatch:
        """The prices of a snapshot. Pure."""
        batch = PriceBatch(alerts=list(snap.alerts), skipped=snap.skipped)
        found: dict[tuple[dt.date, str], PriceObs] = {}
        bad: dict[str, int] = defaultdict(int)
        for r in snap.responses:
            if r.get("what") != "fx" or r.get("status") != 200 or not isinstance(r.get("body"), str):
                continue
            params = r.get("params") or {}
            cur = str(params.get("currency") or "")
            if cur not in opts.fx:
                continue
            try:
                start = dt.date.fromisoformat(str(params.get("start")))
                end = dt.date.fromisoformat(str(params.get("end")))
            except ValueError:
                continue
            rows, problem = _frankfurter(r["body"], cur, opts.base)
            if problem:
                batch.alerts.append(f"PRICES: {cur}: {problem}. No price of {cur} this run.")
                continue
            rows = [(day, value) for day, value in rows if start <= day <= end]
            if not rows:
                batch.alerts.append(f"PRICES: {cur}: the ECB published no rate in {opts.base} from {start} to {end}. "
                                    f"Check that the ECB publishes {cur}.")
            for day, value in rows:
                try:
                    amount = price_of(value)
                except ValueError:
                    bad[cur] += 1
                    continue
                found.setdefault((day, cur), PriceObs(day, cur, amount, opts.base))
        for cur, n in sorted(bad.items()):
            batch.alerts.append(f"BAD PRICE: {cur}: {n} value(s) that are not a number above 0 were left out.")
        batch.counts = {"bad_prices": sum(bad.values())} if bad else {}
        batch.prices = [found[k] for k in sorted(found)]
        batch.window_start = dt.date.fromisoformat(snap.start) if snap.start else None
        return batch

    def post_batch(self, batch: Batch, book: Book, root: Path, opts: Options, *, writes: list[str] | None = None,
                   today: dt.date | None = None, idx: Index | None = None) -> Result:
        """The new text of `out`: the prices that the book does not have, outside the closed periods of each book
        that loads `out`. Nothing is written here. run_step calls it in place of the shared posting (a connector
        with `post_batch`)."""
        root = Path(root)
        path = root / opts.out
        try:  # A link must not lead out of the repo: nothing outside it is read or named.
            path.resolve().relative_to(root.resolve())
        except ValueError:
            raise ConnectorError(f"`out` ({opts.out}) leads outside the repo (a link). Give a plain file of the "
                                 "repo") from None
        others = _refuse_book_file(root, path, book)
        idx = idx or index_book(book, [path])
        check_path(path, root, writes, book, idx)  # Before any read of `out`: the writes of the step, the include.
        res = Result(alerts=list(batch.alerts))
        counts: dict[str, int] = defaultdict(int, batch.counts)
        have = {(e.date, e.currency, e.amount.currency) for e in idx.entries if isinstance(e, data.Price)}
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old is not None and str(path.resolve()) not in idx.loaded:
            entries, _, _ = parser.parse_string(old)
            have |= {(e.date, e.currency, e.amount.currency) for e in entries if isinstance(e, data.Price)}
        lines = []
        for p in sorted(getattr(batch, "prices", []), key=lambda p: (p.date, p.commodity, p.currency)):
            key = (p.date, p.commodity, p.currency)
            if key in have:
                counts["dupes"] += 1
            elif _closed(idx, p.date) or any(closed(p.date) for closed in others):
                counts["closed"] += 1
            else:
                have.add(key)
                lines.append(f"{p.date} price {p.commodity:<10} {format(p.amount, 'f'):>16} {p.currency}")
                counts["new"] += 1
        if counts["closed"] and opts.since:  # The daily window reaching into a month just closed is no news.
            res.alerts.append(f"CLOSED PERIOD: {counts['closed']} price(s) from `since` ({opts.since}) are dated in a "
                              "closed year or month and were not written. A person adds them if they are needed.")
        if lines:
            block = "\n".join(lines) + "\n"
            _guard(block)
            head = old if old is not None else HEADER
            res.files[path] = head + ("" if head.endswith("\n") else "\n") + "\n" + block
            res.added[path] = block
        elif old is None:
            res.files[path] = HEADER  # A first run still makes the file that the book includes.
        res.counts = {k: v for k, v in counts.items() if v}
        return res


def _refuse_book_file(root: Path, path: Path, book: Book) -> list:
    """Refuse an `out` that is the main file or the locks file of a book of the repo. The closed-period tests of the
    other books that load `out` (a function of a date each)."""
    target = path.resolve()
    others = []
    for b in load_books(root):
        files = [b.main_path] + ([b.path(b.locks)] if b.locks else [])
        if any(target == f.resolve() for f in files):
            raise ConnectorError(f"`out` ({path.relative_to(root).as_posix()}) is the main file or the locks file "
                                 f"of book {b.id}. Give a file of its own, for example prices.beancount next to it")
        if b.id != book.id and book_loads(b, path, Index()):
            entries, _, _ = loader.load_file(str(b.main_path))
            year, months = last_closed_year(b), closed_months(entries)
            others.append(lambda day, year=year, months=months: (year is not None and day.year <= year)
                          or day.strftime("%Y-%m") in months)
    return others


def _frankfurter(body: str, currency: str, base: str) -> tuple[list[tuple[dt.date, object]], str]:
    """(day, rate) of a Frankfurter v2 answer for 1 `currency` in `base`: a list of {"date", "base", "quote",
    "rate"}. Or ([], what is wrong)."""
    try:
        doc = json.loads(body, parse_float=Decimal, parse_int=Decimal)
    except (ValueError, RecursionError):
        return [], "the answer is not JSON"
    if not isinstance(doc, list):
        return [], "the answer is not a list of rates"
    out = []
    for row in doc:
        if not isinstance(row, dict):
            continue
        if str(row.get("base", "")) != currency or str(row.get("quote", "")) != base:
            return [], (f"the answer has a rate of {clean_text(row.get('base'), 10)!r} in "
                        f"{clean_text(row.get('quote'), 10)!r}, not of {currency} in {base}")
        try:
            day = dt.date.fromisoformat(str(row.get("date")))
        except ValueError:
            continue
        out.append((day, row.get("rate")))
    return out, ""
