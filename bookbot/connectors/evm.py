"""EVM wallets: transfers and balances of public addresses on Ethereum or another EVM chain. Read-only.

It asks an explorer API of the Etherscan form: Etherscan API V2 (one key for many chains) or a Blockscout explorer
(often no key). It needs only public addresses: never a private key or a seed.

  options:
    api: etherscan                    # etherscan | blockscout
    chain: ethereum                   # a name for the ids
    chain_id: 1                       # for Etherscan V2
    native: ETH
    wallets: {"0x…": {account: Assets:Crypto:Main}}
    tokens: {USDC: {contract: "0x…", decimals: 6}}

Each run, for each wallet: the block at the start of the window, then the normal transactions, the internal
transactions and the token transfers from that block, then the balance of the coin and of each token.

What becomes a line (in units of the coin or the token, with no price):
- money in or out of the wallet, in the coin (`v`), an internal transfer (`i<n>`) or a token of `tokens` (`t<n>`);
- the network fee of each transaction that the wallet sent (`fee`), also when it failed.
The import-id is `evm:<chain>:<address>/<tx hash>/<leg>`. A transfer between two wallets of the step gives two lines.
With `transfer_account`, both use that account, so the two lines cancel there.

The leg of a token transfer is its number among the token transfers of its transaction, sorted by contract, from, to
and value. The explorers do not all give a log index (the documented Etherscan `tokentx` row has none), so the id
does not use one. An internal transfer is `i` and its `traceId` (Etherscan), else its `index` (Blockscout), else its
number in the transaction. The hash of a row is `hash`, or `transactionHash` (Blockscout `txlistinternal`). A row
with no hash is counted and left out, with an alert.

This connector is experimental. The row shapes come from the docs of the explorers, not from a check against a real
answer: check one answer of your explorer before you rely on it.

Only tokens in `tokens` are read, at the decimals of the config. A token that is not in the list (spam, a fake copy of a
real token) and a transfer of zero (address poisoning) are left out and counted. `min` (and `native_min`) leaves out
small transfers (both inbound and outbound), though the balance check may then show the difference.

The balance is asserted at the start of the day of the fetch: the balance now, less the lines of today. Only when the
book agrees. A chain whose fee has a second part (the L1 data fee of OP Stack chains) is not exact: its coin balance
shows a drift.

The requests go through the HTTP function of SimpleFIN: `with bookbot.connectors.simplefin.using_http(fake):` around
the step gives the explorer of a test (or the proxy of a host app). `Evm(http=...)` still takes one directly.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.parse
from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Literal, TypeAlias

from beancount.core import data
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bookbot import net
from bookbot.connectors import (
    ACCOUNT,
    CURRENCY,
    AccountMap,
    BalanceObs,
    Batch,
    ConnectorError,
    FetchContext,
    ImportedTxn,
    PostingOptions,
    Snapshot,
    clean_text,
)
from bookbot.connectors.secrets import SecretError
from bookbot.connectors.simplefin import Http, HttpRequest, _zone, current_http, day_of, stamp_of

ADDRESS = re.compile(r"^0x[0-9a-f]{40}$")
_ADDRESS_ANY = re.compile(r"^0x[0-9a-fA-F]{40}$")
_QUERY_URL = re.compile(r"(https?://[^\s'\"<>?]+)\?[^\s'\"<>]+", re.I)
_APIKEY_PARAM = re.compile(r"((?:[?&]|^)apikey=)[^&\s'\"<>]+", re.I)
DEFAULT_URL = {"etherscan": "https://api.etherscan.io/v2/api"}
ACTIONS = ("txlist", "txlistinternal", "tokentx")


def _scrub(text: object, key: str = "") -> str:
    """Remove API keys and query-string URLs from error/alert text."""
    s = str(text or "")
    if key:
        for form in (key, urllib.parse.quote(key, safe=""), urllib.parse.quote_plus(key)):
            if form:
                s = s.replace(form, "***")
    s = _APIKEY_PARAM.sub(r"\1***", s)
    return _QUERY_URL.sub(r"\1", s)


def is_lookalike(candidate: str, known: Iterable[str]) -> str | None:
    """Return the first sorted known address matching candidate's 4+4 hex prefix/suffix, or None.

    An address that is itself in ``known`` is never a lookalike.
    """
    c = (candidate or "").strip().lower()
    if not ADDRESS.match(c):
        return None
    known_set = {k for x in known if ADDRESS.match(k := (x or "").strip().lower())}
    if c in known_set:
        return None
    for k in sorted(known_set):
        if k[:6] == c[:6] and k[-4:] == c[-4:]:
            return k
    return None


def book_addresses(entries: Iterable) -> set[str]:
    """Extract lowercase 0x...40 addresses from Open metadata and historical evm import-ids."""
    found: set[str] = set()
    for e in entries:
        meta = getattr(e, "meta", None) or {}
        if isinstance(e, data.Open):
            for k, v in meta.items():
                if k != "filename" and isinstance(v, str) and _ADDRESS_ANY.match(v.strip()):
                    found.add(v.strip().lower())
        iid = meta.get("import-id")
        if isinstance(iid, str) and iid.startswith(("evm:", "evm-balance:")):
            parts = iid.split(":", 2)
            if len(parts) == 3:
                addr = parts[2].split("/", 1)[0].strip().lower()
                if ADDRESS.match(addr):
                    found.add(addr)
    return found


class Wallet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str
    balances: bool = True

    @field_validator("account")
    @classmethod
    def _account(cls, v: str) -> str:
        if not ACCOUNT.fullmatch(v):
            raise ValueError(f"{v!r} is not a Beancount account name")
        return v


class Token(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract: str
    decimals: int = Field(ge=0, le=36)
    min: Decimal = Decimal(0)  # Transfers (in or out) below this amount are left out.

    @field_validator("contract")
    @classmethod
    def _contract(cls, v: str) -> str:
        v = v.strip().lower()
        if not ADDRESS.match(v):
            raise ValueError(f"{v!r} is not a contract address (0x and 40 hex digits)")
        return v


class Options(PostingOptions):
    accounts: dict[str, AccountMap] = Field(default_factory=dict)  # Made from wallets and tokens. Do not set it.
    api: Literal["etherscan", "blockscout"] = "etherscan"
    base_url: str = ""  # Empty: Etherscan V2. Required for blockscout, for example https://eth.blockscout.com/api.
    chain: str = Field("ethereum", pattern=r"^[a-z0-9-]{1,30}$")
    chain_id: int = Field(1, ge=1)
    native: str = "ETH"
    native_min: Decimal = Decimal(0)
    wallets: dict[str, Wallet]
    tokens: dict[str, Token] = Field(default_factory=dict)
    internal: bool = True
    fees: bool = True
    transfer_account: str = ""  # The account of a transfer between two wallets of the step. Empty: no hint.
    page_size: int = Field(1000, ge=10, le=10000)  # The free Etherscan tier gives at most 1000 records.
    max_requests: int = Field(60, ge=1, le=1000)
    min_interval: float = Field(0.25, ge=0, le=10)  # Seconds between requests. The free tier allows 3 to 5 a second.
    timeout: int = Field(30, ge=5, le=300)
    raw_keep_days: int = Field(90, ge=1)
    detect_poisoning: bool = False
    known_addresses: list[str] = Field(default_factory=list)

    @field_validator("known_addresses")
    @classmethod
    def _known_addresses(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for address in v:
            a = address.strip().lower()
            if not ADDRESS.match(a):
                raise ValueError(f"{address!r} is not an address (0x and 40 hex digits)")
            if a not in out:
                out.append(a)
        return out

    @field_validator("wallets")
    @classmethod
    def _wallets(cls, v: dict[str, Wallet]) -> dict[str, Wallet]:
        out = {}
        for address, wallet in v.items():
            a = address.strip().lower()
            if not ADDRESS.match(a):
                raise ValueError(f"{address!r} is not an address (0x and 40 hex digits)")
            out[a] = wallet
        return out

    @field_validator("tokens")
    @classmethod
    def _tokens(cls, v: dict[str, Token]) -> dict[str, Token]:
        for name in v:
            if not CURRENCY.match(name):
                raise ValueError(f"{name!r} is not a Beancount currency")
        return v

    @model_validator(mode="after")
    def _derive(self):
        if not CURRENCY.match(self.native):
            raise ValueError(f"{self.native!r} is not a Beancount currency")
        if self.transfer_account and not ACCOUNT.fullmatch(self.transfer_account):
            raise ValueError(f"{self.transfer_account!r} is not a Beancount account name")
        if self.api == "blockscout" and not self.base_url:
            raise ValueError("give `base_url` for a blockscout api, for example https://eth.blockscout.com/api")
        url = self.base_url or DEFAULT_URL[self.api]
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.query:
            raise ValueError("`base_url` must be an https URL with no user and no query")
        # One account key for each wallet and currency, so that each gets its own balance id.
        self.accounts = {ref(self.chain, a, cur): AccountMap(account=w.account, currency=cur, balances=w.balances)
                         for a, w in self.wallets.items() for cur in [self.native, *self.tokens]}
        return self

    def url(self) -> str:
        return self.base_url or DEFAULT_URL[self.api]


def ref(chain: str, address: str, currency: str) -> str:
    return f"{chain}:{address}/{currency}"


def short(address: str) -> str:
    return f"{address[:6]}...{address[-4:]}" if len(address) > 12 else address


class Evm:
    name = "evm"
    source = "evm"
    needs_secret = False  # Etherscan needs a key. A Blockscout explorer often does not.
    Options: TypeAlias = Options

    def __init__(self, http: Http | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.http, self.sleep = http, sleep  # http None: current_http() at each request (see using_http).

    def with_book(self, opts: Options, entries: Iterable) -> Options:
        """Merge known book addresses into opts.known_addresses when poisoning detection is active."""
        if not (opts.detect_poisoning or opts.known_addresses):
            return opts
        merged = sorted(set(opts.known_addresses) | book_addresses(entries))
        return opts.model_copy(update={"known_addresses": merged})

    # Fetch.

    def fetch(self, ctx: FetchContext) -> Snapshot:
        opts: Options = ctx.options
        tz = _zone(opts.timezone)
        now = ctx.now or dt.datetime.now().astimezone()
        days = max(1, ctx.days)
        start = ctx.today - dt.timedelta(days=days)
        snap = Snapshot(connector=self.name, step=ctx.step, fetched_at=now.isoformat(timespec="seconds"),
                        start=str(start), days=days)
        key = ""
        if opts.api == "etherscan":
            try:
                key = ctx.secret()
            except (SecretError, ConnectorError) as e:
                raise ConnectorError(f"the etherscan api needs a key: give `secret` ({_scrub(e)})") from None
        state = {"used": 0}

        def ask(what: str, params: dict) -> dict | None:
            """One request. The body, or None after an error (with an alert; the run stops)."""
            if state["used"] >= opts.max_requests:
                snap.alerts.append(f"EVM BUDGET: the step used its {opts.max_requests} requests. The data is not "
                                   "complete. Raise max_requests, or fetch fewer days.")
                return None
            if state["used"]:
                self.sleep(opts.min_interval)
            state["used"] += 1
            query = {**({"chainid": str(opts.chain_id)} if opts.api == "etherscan" else {}), **params}
            url = f"{opts.url()}?{urllib.parse.urlencode({**query, **({'apikey': key} if key else {})})}"
            req_err: Exception | None = None
            try:
                resp = (self.http or current_http())(HttpRequest("GET", url, {"Accept": "application/json"}, None,
                                                                 opts.timeout))
            except Exception as e:  # noqa: BLE001  Scrub API keys and query-string URLs before re-raising.
                if isinstance(e, net.TLSError):
                    req_err = net.TLSError(_scrub(e, key))
                else:
                    req_err = ConnectorError(f"EVM: {what} request failed: {_scrub(e, key)}")
            if req_err is not None:
                raise req_err
            try:
                body = json.loads(resp.body) if resp.status == 200 else None
            except ValueError:
                body = None
            snap.responses.append({"what": what, "params": query, "status": resp.status, "body": body})
            if not isinstance(body, dict):
                snap.alerts.append(f"EVM: {what} failed (HTTP {resp.status}). The data is not complete.")
                return None
            if str(body.get("status")) == "0" and not str(body.get("message", "")).startswith("No "):
                snap.alerts.append(f"EVM: {what}: {clean_text(_scrub(body.get('message'), key), 40)} "
                                   f"{clean_text(_scrub(body.get('result'), key), 120)}. The data is not complete.")
                return None
            return body

        body = ask("block", {"module": "block", "action": "getblocknobytime", "timestamp": str(stamp_of(start, tz)),
                             "closest": "after"})
        if body is None:
            snap.skipped = True
            return snap
        try:
            first_block = int(str(body.get("result") or "0"))
        except ValueError:
            snap.alerts.append("EVM: block: the answer is not a block number. The data is not complete.")
            snap.skipped = True
            return snap
        for address in sorted(opts.wallets):
            for action in ACTIONS:
                if action == "txlistinternal" and not opts.internal:
                    continue
                block = first_block
                while True:
                    body = ask(action, {"module": "account", "action": action, "address": address,
                                        "startblock": str(block), "endblock": "99999999", "page": "1",
                                        "offset": str(opts.page_size), "sort": "asc"})
                    if body is None:
                        return snap
                    result = body.get("result")
                    rows = result if isinstance(result, list) else []
                    if len(rows) < opts.page_size:
                        break
                    last = int(rows[-1].get("blockNumber") or block)
                    if last <= block:
                        snap.alerts.append(f"EVM: more than {opts.page_size} {action} records in block {block}. "
                                           "Raise page_size.")
                        break
                    block = last  # The next page starts at the last block again. Normalize drops the repeats.
            if ask("balance", {"module": "account", "action": "balance", "address": address, "tag": "latest"}) is None:
                return snap
            for token in opts.tokens.values():
                if ask("tokenbalance", {"module": "account", "action": "tokenbalance", "address": address,
                                        "contractaddress": token.contract, "tag": "latest"}) is None:
                    return snap
        return snap

    # Normalize.

    def normalize(self, snap: Snapshot, opts: Options) -> Batch:
        """The records of a snapshot. Pure."""
        tz = _zone(opts.timezone)
        batch = Batch(alerts=list(snap.alerts), skipped=snap.skipped,
                      window_start=dt.date.fromisoformat(snap.start) if snap.start else None)
        today = dt.datetime.fromisoformat(snap.fetched_at).astimezone(tz).date() if snap.fetched_at else dt.date.today()
        by_contract = {t.contract: (cur, t) for cur, t in opts.tokens.items()}
        wallets = set(opts.wallets)
        rows: dict[tuple[str, str], list[list[dict]]] = {}  # (address, action) -> the rows of each answer
        now_balance: dict[str, Decimal] = {}
        for r in snap.responses:
            body, params = r.get("body"), r.get("params") or {}
            if not isinstance(body, dict):
                continue
            address = str(params.get("address", "")).lower()
            if r.get("what") in ACTIONS and isinstance(body.get("result"), list):
                rows.setdefault((address, r["what"]), []).append([x for x in body["result"] if isinstance(x, dict)])
            elif r.get("what") == "balance" and str(body.get("status")) == "1":
                now_balance[ref(opts.chain, address, opts.native)] = _units(body.get("result"), 18)
            elif r.get("what") == "tokenbalance" and str(body.get("status")) == "1":
                found = by_contract.get(str(params.get("contractaddress", "")).lower())
                if found is not None:
                    cur, token = found
                    now_balance[ref(opts.chain, address, cur)] = _units(body.get("result"), token.decimals)
        lines: dict[str, ImportedTxn] = {}
        counts = {"unlisted": 0, "zero": 0, "dust": 0, "no_hash": 0, "poisoning": 0}
        warned: set[str] = set()
        check_poison = opts.detect_poisoning or bool(opts.known_addresses)
        known_addrs = sorted(wallets | set(opts.known_addresses)) if check_poison else []
        poison_seen: set[tuple[str, str, str]] = set()

        def check_lookalike(address: str, other: str, tx_hash: str) -> bool:
            if not check_poison:
                return False
            matched = is_lookalike(other, known_addrs)
            if not matched:
                return False
            sig = (address, other, matched)
            if sig not in poison_seen:
                poison_seen.add(sig)
                batch.alerts.append(
                    f"ADDRESS POISONING: {short(other)} ({other}) looks like known address "
                    f"{short(matched)} ({matched}) in tx {tx_hash}"
                )
            return True

        def legs(address: str, action: str, order) -> list[tuple[dict, str, int]]:
            """(row, tx hash, number in its transaction) for each row of an action. Pages overlap (the next one starts at
            the last block again), so each transaction is taken from the answer that has the most of its rows."""
            best: dict[str, list[dict]] = {}
            for answer in rows.get((address, action), []):
                groups: dict[str, list[dict]] = {}
                for t in answer:
                    h = str(t.get("hash") or t.get("transactionHash") or "").lower()
                    if not h:
                        counts["no_hash"] += 1
                        continue
                    groups.setdefault(h, []).append(t)
                for h, group in groups.items():
                    if len(group) > len(best.get(h, [])):
                        best[h] = group
            return [(t, h, n) for h, group in best.items() for n, t in enumerate(sorted(group, key=order))]

        def add(address: str, tx_hash: str, leg: str, cur: str, amount: Decimal, stamp, text: str,
                other: str = "") -> None:
            iid = f"{self.source}:{opts.chain}:{address}/{tx_hash}/{leg}"
            try:
                day = day_of(int(str(stamp)), tz)
            except (TypeError, ValueError, OverflowError, OSError):
                counts["bad"] = counts.get("bad", 0) + 1
                return
            batch.seen.add(iid)
            if iid in lines:
                if (lines[iid].date, lines[iid].amount, lines[iid].currency) != (day, amount, cur):
                    batch.alerts.append(f"EVM: two different transfers have the id {iid}. The second one was left "
                                        "out. Check the transaction at the explorer.")
                return
            extra = {"tx": tx_hash}
            if other and other in wallets and opts.transfer_account:
                extra.update(to=opts.transfer_account, why="own-wallet")
            lines[iid] = ImportedTxn(import_id=iid, account_ref=ref(opts.chain, address, cur),
                                     date=day, amount=amount, currency=cur, narration=text,
                                     extra=extra)

        for address in sorted(wallets):
            for t, tx_hash, _ in legs(address, "txlist", _plain):
                frm, to = str(t.get("from", "")).lower(), str(t.get("to", "")).lower()
                failed = str(t.get("isError", "0")) == "1" or str(t.get("txreceipt_status", "1")) == "0"
                value = _units(t.get("value"), 18)
                if not failed and value and frm != to:
                    other = frm if to == address else to if frm == address else ""
                    if other:
                        poison = check_lookalike(address, other, tx_hash)
                        if value < opts.native_min:
                            if poison:
                                counts["poisoning"] += 1
                            else:
                                counts["dust"] += 1
                        elif to == address:
                            add(address, tx_hash, "v", opts.native, value, t.get("timeStamp"),
                                f"Received {opts.native} from {short(frm)}", frm)
                        else:
                            add(address, tx_hash, "v", opts.native, -value, t.get("timeStamp"),
                                f"Sent {opts.native} to {short(to)}", to)
                if opts.fees and frm == address:
                    fee = _units(int(t.get("gasUsed") or 0) * int(t.get("gasPrice") or 0), 18)
                    if fee:
                        what = clean_text(str(t.get("functionName") or "").split("(")[0], 40)
                        add(address, tx_hash, "fee", opts.native, -fee, t.get("timeStamp"),
                            "Network fee" + (f" ({what})" if what else "") + (" of a failed transaction" if failed
                                                                              else ""))
            for t, tx_hash, n in legs(address, "txlistinternal", _plain):
                if str(t.get("isError", "0")) == "1":
                    continue
                frm, to = str(t.get("from", "")).lower(), str(t.get("to", "")).lower()
                value = _units(t.get("value"), 18)
                trace = t.get("traceId") if t.get("traceId") not in (None, "") else t.get("index")
                leg = "i" + clean_text(trace if trace not in (None, "") else n, 20)
                if not value or frm == to:
                    continue
                other = frm if to == address else to if frm == address else ""
                if not other:
                    continue
                poison = check_lookalike(address, other, tx_hash)
                if value < opts.native_min:
                    if poison:
                        counts["poisoning"] += 1
                    else:
                        counts["dust"] += 1
                elif to == address:
                    add(address, tx_hash, leg, opts.native, value, t.get("timeStamp"),
                        f"Received {opts.native} from {short(frm)} (internal)", frm)
                else:
                    add(address, tx_hash, leg, opts.native, -value, t.get("timeStamp"),
                        f"Sent {opts.native} to {short(to)} (internal)", to)
            for t, tx_hash, n in legs(address, "tokentx", _token_order):
                contract = str(t.get("contractAddress", "")).lower()
                if contract not in by_contract:
                    counts["unlisted"] += 1
                    continue
                cur, token = by_contract[contract]
                if str(t.get("tokenDecimal", token.decimals)) != str(token.decimals) and cur not in warned:
                    warned.add(cur)
                    batch.alerts.append(f"EVM TOKEN: {cur}: the explorer says {clean_text(t.get('tokenDecimal'), 4)} "
                                        f"decimals, the step says {token.decimals}. Check the contract and decimals.")
                frm, to = str(t.get("from", "")).lower(), str(t.get("to", "")).lower()
                value = _units(t.get("value"), token.decimals)
                leg = f"t{n}"
                if frm == to:
                    continue
                other = frm if to == address else to if frm == address else ""
                poison = check_lookalike(address, other, tx_hash) if other else False
                if not value:
                    if poison:
                        counts["poisoning"] += 1
                    else:
                        counts["zero"] += 1
                elif not other:
                    continue
                elif value < token.min:
                    if poison:
                        counts["poisoning"] += 1
                    else:
                        counts["dust"] += 1
                elif to == address:
                    add(address, tx_hash, leg, cur, value, t.get("timeStamp"), f"Received {cur} from {short(frm)}",
                        frm)
                else:
                    add(address, tx_hash, leg, cur, -value, t.get("timeStamp"), f"Sent {cur} to {short(to)}", to)
        if counts["no_hash"]:
            batch.alerts.append(f"EVM: {counts['no_hash']} record(s) of the explorer have no transaction hash. They "
                                "were left out. The data is not complete.")
        batch.txns = sorted(lines.values(), key=lambda t: (t.date, t.import_id))
        batch.counts = {k: v for k, v in counts.items() if v}
        # The balance at the start of today: the balance now, less the lines of today. Only after a full fetch.
        if not any(a.startswith(("EVM:", "EVM BUDGET")) for a in batch.alerts):
            for key, amount in sorted(now_balance.items()):
                todays = sum((t.amount for t in batch.txns if t.account_ref == key and t.date == today), Decimal(0))
                batch.balances.append(BalanceObs(account_ref=key, on=today, amount=(amount - todays).normalize(),
                                                 currency=key.rsplit("/", 1)[1]))
        return batch


def _int(value) -> int:
    try:
        return int(str(value or "0"))
    except ValueError:
        return 0


def _plain(t: dict) -> tuple:
    """The order of the internal transfers of one transaction (and of a normal one, which is alone)."""
    return (str(t.get("from", "")).lower(), str(t.get("to", "")).lower(), _int(t.get("value")))


def _token_order(t: dict) -> tuple:
    """The order of the token transfers of one transaction: by contract, from, to and value. Equal rows are equal, so
    their order does not change an id."""
    return (str(t.get("contractAddress", "")).lower(), *_plain(t))


def _units(value, decimals: int) -> Decimal:
    """An integer amount of the chain (wei, or the smallest unit of a token) in whole units."""
    try:
        n = int(str(value or "0"))
    except ValueError:
        return Decimal(0)
    return Decimal(n).scaleb(-decimals).normalize() if n else Decimal(0)
