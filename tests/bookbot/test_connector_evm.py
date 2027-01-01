"""The EVM connector: an injected explorer (no network), spam and poisoning filters, fees, balances and the shared
posting. All addresses, hashes and amounts are invented."""

import datetime as dt
import json
import time
import urllib.parse
from pathlib import Path

import pytest
import yaml

from bookbot import config, ops, plugins
from bookbot.catalog import load_operations
from bookbot.connectors import ConnectorError, Snapshot, check_options, names
from bookbot.connectors import run as run_module
from bookbot.connectors.evm import Evm
from bookbot.connectors.evm import Options as EvmOptions
from bookbot.connectors.run import load_step, run_step
from bookbot.connectors.simplefin import HttpResponse, using_http
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
OUT = "home/sync/evm/2026.beancount"
W = "0x" + "1" * 40  # The wallet.
W2 = "0x" + "2" * 40  # A second wallet of the step.
X = "0x" + "a" * 40  # Someone else.
C = "0x" + "c" * 40  # The USDC contract of the test.
S = "0x" + "d" * 40  # A spam token that calls itself USDC.
KEY = "TESTKEY-not-a-real-key-123456"
OPENS = ["Assets:Crypto:Main", "Assets:Crypto:Second", "Assets:Crypto:Transfers", "Expenses:Crypto:Fees",
         "Expenses:Uncategorized", "Income:Uncategorized", "Equity:Crypto-Opening"]
OPENING = """2026-11-01 * "Opening"
  Assets:Crypto:Main      1.0 ETH
  Assets:Crypto:Main      50 USDC
  Equity:Crypto-Opening  -1.0 ETH
  Equity:Crypto-Opening  -50 USDC
"""
WEI = 10**18


def ts(day: int, hour: int = 12) -> str:
    return str(int(dt.datetime(2026, 12, day, hour, tzinfo=dt.UTC).timestamp()))


def tx(h, day, frm, to, value, block, gas=21000, price=10**10, error="0", fn="", hour=12):
    return {"hash": h, "timeStamp": ts(day, hour), "from": frm, "to": to, "value": str(value),
            "blockNumber": str(block), "gasUsed": str(gas), "gasPrice": str(price), "isError": error,
            "txreceipt_status": "0" if error == "1" else "1", "functionName": fn}


def ttx(h, day, frm, to, value, block, log, contract=C, decimals="6"):
    return {"hash": h, "timeStamp": ts(day), "from": frm, "to": to, "value": str(value), "blockNumber": str(block),
            "contractAddress": contract, "tokenDecimal": decimals, "logIndex": str(log), "tokenSymbol": "USDC"}


def chain_data():
    """The history of W (and one line of W2)."""
    return {
        ("txlist", W): [
            tx("0xt1", 1, X, W, WEI // 2, 101),
            tx("0xt2", 2, W, X, WEI // 5, 102),
            tx("0xt3", 3, W, C, 0, 103, gas=50000, price=2 * 10**10, fn="transfer(address _to, uint256 _value)"),
            tx("0xt7", 5, W, X, WEI // 10, 107, gas=30000, error="1"),
            tx("0xt8", 7, X, W, WEI // 100, 108, hour=5),
            tx("0xt9", 6, W, W2, WEI // 20, 109),
        ],
        ("txlistinternal", W): [{"hash": "0xi1", "timeStamp": ts(6), "from": X, "to": W, "value": str(WEI // 20),
                                 "blockNumber": "106", "isError": "0", "traceId": "0_1"}],
        ("tokentx", W): [
            ttx("0xt3", 3, W, X, 25_000000, 103, 7),
            ttx("0xt4", 4, X, W, 100_000000, 104, 3),
            ttx("0xt5", 4, S, W, 1000_000000, 105, 2, contract=S),
            ttx("0xt6", 5, W, "0x" + "a" * 38 + "bb", 0, 106, 9),
        ],
        ("txlist", W2): [tx("0xt9", 6, W, W2, WEI // 20, 109)],
    }


def shaped(action: str, rows: list[dict], etherscan: bool) -> list[dict]:
    """The rows in the shape that the docs of each explorer give. Etherscan `tokentx` has no logIndex
    (docs.etherscan.io/api-reference/endpoint/tokentx). Blockscout `txlistinternal` has `transactionHash` and `index`,
    no `hash` and no `traceId` (docs.blockscout.com/devs/apis/rpc/account)."""
    if etherscan and action == "tokentx":
        return [{k: v for k, v in r.items() if k != "logIndex"} for r in rows]
    if not etherscan and action == "txlistinternal":
        return [{**{k: v for k, v in r.items() if k not in ("hash", "traceId")}, "transactionHash": r["hash"],
                 "index": "0"} for r in rows]
    return rows


class Explorer:
    """An explorer of the Etherscan form. It honours startblock and offset, gives the rows in the documented shape of
    the api (see shaped), and records each query."""

    def __init__(self, data, balances, fail: str = ""):
        self.data, self.balances, self.fail, self.queries = data, balances, fail, []

    def __call__(self, req):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(req.url).query))
        self.queries.append(q)
        if self.fail:
            return HttpResponse(200, json.dumps({"status": "0", "message": "NOTOK", "result": self.fail}).encode())
        action = q["action"]
        if action == "getblocknobytime":
            body = {"status": "1", "message": "OK", "result": "100"}
        elif action in ("txlist", "txlistinternal", "tokentx"):
            rows = sorted((r for r in self.data.get((action, q["address"]), [])
                           if int(r["blockNumber"]) >= int(q["startblock"])), key=lambda r: int(r["blockNumber"]))
            rows = shaped(action, rows[:int(q["offset"])], etherscan="chainid" in q)
            found = {"status": "1", "message": "OK"} if rows else {"status": "0", "message": "No transactions found"}
            body = {**found, "result": rows}
        else:
            key = (q["address"], q.get("contractaddress", "native"))
            body = {"status": "1", "message": "OK", "result": str(self.balances.get(key, 0))}
        return HttpResponse(200, json.dumps(body).encode())


# ETH now: 1.0 + 0.5 - 0.2 - 0.00021 - 0.001 - 0.0003 - 0.05 - 0.00021 + 0.05 + 0.01. USDC now: 50 - 25 + 100.
BALANCES = {(W, "native"): 1_308280000000000000, (W, C): 125_000000, (W2, "native"): WEI // 20, (W2, C): 0}


def write_sources(root: Path, **options) -> None:
    base = {"api": "etherscan", "chain": "ethereum", "chain_id": 1, "timezone": "UTC",
            "out": "home/sync/evm/{year}.beancount", "rules": "home/rules/evm.yaml",
            "wallets": {W: {"account": "Assets:Crypto:Main"}},
            "tokens": {"USDC": {"contract": C.upper().replace("0X", "0x"), "decimals": 6}}, "min_interval": 0}
    step = {"id": "chain", "name": "Wallets", "connector": "evm", "secret": "env:TEST_ETHERSCAN_KEY",
            "windowed": True, "window": {"days": 14}, "feeds": ["chain-home"], "writes": ["home/sync/evm/*.beancount"],
            "options": {**base, **options}}
    (root / "sources.yaml").write_text(yaml.safe_dump({
        "pipeline": {"log": "log.beancount", "retry_wait": 0}, "steps": [step],
        "sources": [{"id": "chain-home", "name": "Wallets", "book": "home", "files": ["home/sync/evm/*.beancount"]}]}))


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURES / "bookbot_repo", tmp_path / "repo")
    main = root / "home" / "main.beancount"
    main.write_text(main.read_text() + 'include "ledger/evm-accounts.beancount"\ninclude "sync/evm/*.beancount"\n')
    (root / "home" / "ledger" / "evm-accounts.beancount").write_text(
        "".join(f"2026-01-01 open {a}\n" for a in OPENS) + "\n" + OPENING)
    (root / "home" / "rules").mkdir()
    (root / "home" / "rules" / "evm.yaml").write_text(
        'rules:\n  - {id: fees, payee: "network fee", to: Expenses:Crypto:Fees}\n')
    (root / ".gitignore").write_text(".ingest/\n*.picklecache\n")
    with (root / "books.yaml").open("a") as f:  # evm is a plugin of bookbot that is off until books.yaml lists it.
        f.write("plugins:\n  evm: {}\n")
    write_sources(root)
    return root


def run(root: Path, explorer: Explorer | None = None, **kw):
    """Run the step as the runner does: the connector makes its own HTTP calls, through using_http()."""
    pipeline, step = load_step(root, "chain")
    explorer = explorer or Explorer(chain_data(), BALANCES)
    with using_http(explorer):
        result = run_step(root, pipeline, step, 14, now=NOW, resolve=lambda ref: KEY, **kw)
    return result, explorer


def posting(account: str, amount: str, cur: str) -> str:
    return f"  {account:<40} {amount:>12} {cur}"


def entry(day, flag, text, iid, account, amount, other, cur, rule=""):
    meta = f'\n  rule: "{rule}"' if rule else ""
    neg = amount[1:] if amount.startswith("-") else "-" + amount
    return (f'2026-12-{day:02d} {flag} "{text}"\n  import-id: "evm:ethereum:{W}/{iid}"{meta}\n'
            f"{posting(account, amount, cur)}\n{posting(other, neg, cur)}\n")


U, F, M = "Expenses:Uncategorized", "Expenses:Crypto:Fees", "Assets:Crypto:Main"
EXPECTED = "\n".join([
    entry(1, "!", "Received ETH from 0xaaaa...aaaa", "0xt1/v", M, "0.50", "Income:Uncategorized", "ETH"),
    entry(2, "*", "Network fee", "0xt2/fee", M, "-0.00021", F, "ETH", "fees"),
    entry(2, "!", "Sent ETH to 0xaaaa...aaaa", "0xt2/v", M, "-0.20", U, "ETH"),
    entry(3, "*", "Network fee (transfer)", "0xt3/fee", M, "-0.001", F, "ETH", "fees"),
    entry(3, "!", "Sent USDC to 0xaaaa...aaaa", "0xt3/t0", M, "-25.00", U, "USDC"),
    entry(4, "!", "Received USDC from 0xaaaa...aaaa", "0xt4/t0", M, "100.00", "Income:Uncategorized", "USDC"),
    entry(5, "*", "Network fee of a failed transaction", "0xt7/fee", M, "-0.0003", F, "ETH", "fees"),
    entry(6, "!", "Received ETH from 0xaaaa...aaaa (internal)", "0xi1/i0_1", M, "0.05", "Income:Uncategorized", "ETH"),
    entry(6, "*", "Network fee", "0xt9/fee", M, "-0.00021", F, "ETH", "fees"),
    entry(6, "!", "Sent ETH to 0x2222...2222", "0xt9/v", M, "-0.05", U, "ETH"),
    entry(7, "!", "Received ETH from 0xaaaa...aaaa", "0xt8/v", M, "0.01", "Income:Uncategorized", "ETH"),
    f'2026-12-07 balance {M:<40} {"1.29828":>12} ETH\n  import-id: "evm-balance:ethereum:{W}/ETH/2026-12-07"\n',
    f'2026-12-07 balance {M:<40} {"125.00":>12} USDC\n  import-id: "evm-balance:ethereum:{W}/USDC/2026-12-07"\n',
])


def test_a_wallet_gives_exactly_this_text_and_the_checks_pass(repo):
    r, explorer = run(repo)
    text = (repo / OUT).read_text()
    assert text.split("\n\n", 1)[1] == EXPECTED
    assert r.report["balances_ok"] == 2 and r.report["unlisted"] == 1 and r.report["zero"] == 1
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]
    # Etherscan V2: the chain id and the key go to the explorer. The key is never in the snapshot or the report.
    assert all(q["chainid"] == "1" and q["apikey"] == KEY for q in explorer.queries)
    assert KEY not in (repo / r.snapshot).read_text() and KEY not in json.dumps(r.report)


def test_a_second_run_gives_nothing_new(repo):
    run(repo)
    before = (repo / OUT).read_text()
    r, _ = run(repo)
    assert r.report.get("new", 0) == 0 and r.report["dupes"] == 11 and (repo / OUT).read_text() == before


def test_pages_start_at_the_last_block_and_drop_their_repeats(repo):
    write_sources(repo, page_size=10)
    data = chain_data()
    data[("txlist", W)] += [tx(f"0xp{n:02d}", 6, X, W, 10**12, 110 + n) for n in range(12)]
    r, explorer = run(repo, Explorer(data, BALANCES), dry_run=True)
    assert [q["startblock"] for q in explorer.queries if q["action"] == "txlist"] == ["100", "113"]
    assert r.report["new"] == 11 + 12 and r.added[OUT].count("/0xp03/v") == 1


def test_a_block_with_more_records_than_a_page_is_an_alert(repo):
    write_sources(repo, page_size=10)
    data = chain_data()
    data[("txlist", W)] += [tx(f"0xq{n:02d}", 1, X, W, 0, 101) for n in range(12)]
    r, explorer = run(repo, Explorer(data, BALANCES), dry_run=True)
    assert [q["startblock"] for q in explorer.queries if q["action"] == "txlist"] == ["100", "101"]
    assert any("more than 10 txlist records in block 101" in a for a in r.report["alerts"])
    assert r.report.get("balances_ok", 0) == 0  # The data is not complete: no balance entry.


def test_a_transfer_between_two_wallets_of_the_step_uses_the_transfer_account(repo):
    write_sources(repo, transfer_account="Assets:Crypto:Transfers",
                  wallets={W: {"account": "Assets:Crypto:Main"}, W2: {"account": "Assets:Crypto:Second"}})
    r, _ = run(repo, dry_run=True)
    text = r.added[OUT]
    own = '\n  rule: "own-wallet"'
    out_leg = f'2026-12-06 * "Sent ETH to 0x2222...2222"\n  import-id: "evm:ethereum:{W}/0xt9/v"{own}'
    in_leg = f'2026-12-06 * "Received ETH from 0x1111...1111"\n  import-id: "evm:ethereum:{W2}/0xt9/v"{own}'
    assert out_leg in text and in_leg in text
    assert posting("Assets:Crypto:Transfers", "0.05", "ETH") in text
    assert posting("Assets:Crypto:Transfers", "-0.05", "ETH") in text


def normalize_rows(action: str, rows: list[dict], api: str = "etherscan", pages: list[list[dict]] | None = None):
    """The batch of rows of one action, as one answer (or as several pages)."""
    opts = EvmOptions.model_validate({"out": "x/{year}.beancount", "timezone": "UTC", "api": api,
                                      "base_url": "https://explorer.example.org/api",
                                      "wallets": {W: {"account": "Assets:Crypto:Main"}},
                                      "tokens": {"USDC": {"contract": C, "decimals": 6},
                                                 "USDT": {"contract": "0x" + "e" * 40, "decimals": 6}}})
    snap = Snapshot("evm", "chain", "2026-12-07T06:37:00+00:00", "2026-11-23", 14,
                    [{"what": action, "params": {"address": W}, "status": 200,
                      "body": {"status": "1", "message": "OK", "result": page}} for page in (pages or [rows])])
    return Evm().normalize(snap, opts)


def test_each_token_leg_of_a_transaction_is_a_line_with_no_log_index():
    """Review 0.5, H2: the documented Etherscan tokentx row has no logIndex, and every leg of a transaction was t0: a
    swap kept one leg."""
    usdt = "0x" + "e" * 40
    swap = [ttx("0xswap", 3, W, X, 25_000000, 5, 0), ttx("0xswap", 3, X, W, 24_900000, 5, 0, contract=usdt),
            ttx("0xmulti", 4, X, W, 10_000000, 6, 0), ttx("0xmulti", 4, X, W, 10_000000, 6, 0)]
    rows = shaped("tokentx", swap, etherscan=True)
    batch = normalize_rows("tokentx", rows)
    got = sorted((t.import_id.split("/", 1)[1], f"{t.amount:f}", t.currency) for t in batch.txns)
    assert got == [("0xmulti/t0", "10", "USDC"), ("0xmulti/t1", "10", "USDC"), ("0xswap/t0", "-25", "USDC"),
                   ("0xswap/t1", "24.9", "USDT")]
    assert not batch.alerts
    # The order of the rows in the answer does not change the ids.
    again = normalize_rows("tokentx", list(reversed(rows)))
    assert sorted(t.import_id for t in again.txns) == sorted(t.import_id for t in batch.txns)


def test_a_transaction_split_over_two_pages_keeps_its_ids():
    rows = shaped("tokentx", [ttx("0xm", 4, X, W, n * 1_000000, 6, 0) for n in (3, 1, 2)], etherscan=True)
    whole = normalize_rows("tokentx", rows)
    split = normalize_rows("tokentx", [], pages=[rows[:1], rows])  # The next page starts at the last block again.
    assert [t.import_id for t in split.txns] == [t.import_id for t in whole.txns] and len(whole.txns) == 3
    assert {t.import_id.rsplit("/", 1)[1]: f"{t.amount:f}" for t in whole.txns} == {"t0": "1", "t1": "2", "t2": "3"}


def test_blockscout_internal_rows_use_the_transaction_hash():
    """Review 0.5, H2: the documented Blockscout txlistinternal row has transactionHash and no hash: three transfers
    were one line."""
    rows = [{"hash": f"0xtx{n}", "timeStamp": ts(3), "from": X, "to": W, "value": str(10**17), "isError": "0",
             "blockNumber": str(n)} for n in range(3)]
    batch = normalize_rows("txlistinternal", shaped("txlistinternal", rows, etherscan=False), api="blockscout")
    assert [t.import_id.split("/", 1)[1] for t in batch.txns] == ["0xtx0/i0", "0xtx1/i0", "0xtx2/i0"]
    nohash = normalize_rows("txlistinternal", [{k: v for k, v in rows[0].items() if k != "hash"}], api="blockscout")
    assert not nohash.txns and nohash.counts["no_hash"] == 1
    assert any("have no transaction hash" in a for a in nohash.alerts)


def test_a_blockscout_wallet_gives_its_internal_line(repo):
    write_sources(repo, api="blockscout", base_url="https://explorer.example.org/api")
    pipeline, step = load_step(repo, "chain")
    with using_http(Explorer(chain_data(), BALANCES)):
        r = run_step(repo, pipeline, step, 14, now=NOW, resolve=lambda ref: "", dry_run=True)
    assert f"evm:ethereum:{W}/0xi1/i0" in r.added[OUT] and r.report["new"] == 11


def test_an_explorer_error_is_an_alert_and_writes_no_balance(repo):
    r, explorer = run(repo, Explorer(chain_data(), BALANCES, fail="Invalid API Key"))
    assert len(explorer.queries) == 1 and r.report.get("new", 0) == 0
    assert any(a.startswith("EVM: block: NOTOK Invalid API Key") for a in r.report["alerts"])
    assert KEY not in json.dumps(r.report)


def test_the_request_budget_stops_the_fetch_and_holds_the_balances(repo):
    write_sources(repo, max_requests=3)
    r, explorer = run(repo, dry_run=True)
    assert len(explorer.queries) == 3 and r.report.get("balances_ok", 0) == 0
    assert any(a.startswith("EVM BUDGET") for a in r.report["alerts"])


def test_blockscout_needs_no_key_and_sends_none(repo):
    write_sources(repo, api="blockscout", base_url="https://explorer.example.org/api")
    pipeline, step = load_step(repo, "chain")
    explorer = Explorer(chain_data(), BALANCES)
    with using_http(explorer):
        run_step(repo, pipeline, step, 14, now=NOW, resolve=lambda ref: pytest.fail("no secret is read"), dry_run=True)
    assert explorer.queries and all("apikey" not in q and "chainid" not in q for q in explorer.queries)


def test_etherscan_with_no_secret_is_a_clear_error(repo):
    pipeline, step = load_step(repo, "chain")

    def missing(ref):
        raise ConnectorError("the env variable TEST_ETHERSCAN_KEY is not set")
    explorer = Explorer({}, {})
    with using_http(explorer), pytest.raises(ConnectorError, match="the etherscan api needs a key"):
        run_step(repo, pipeline, step, 14, now=NOW, resolve=missing)
    assert not explorer.queries


def test_a_token_whose_decimals_differ_is_an_alert(repo):
    data = chain_data()
    data[("tokentx", W)][1]["tokenDecimal"] = "18"
    r, _ = run(repo, Explorer(data, BALANCES), dry_run=True)
    assert any(a.startswith("EVM TOKEN: USDC: the explorer says 18 decimals") for a in r.report["alerts"])


def test_evm_is_off_until_books_yaml_lists_it(repo):
    """evm is experimental: bookbot ships it, but a repo turns it on by name (books.yaml plugins: {evm: {}})."""
    books = repo / "books.yaml"
    books.write_text(books.read_text().replace("plugins:\n  evm: {}\n", ""))
    config._load.cache_clear()  # books.yaml is read one time for each root.
    plugins.current(repo, reload=True)
    with pytest.raises(ConnectorError, match="plugin 'evm' is not turned on in books.yaml"):
        check_options("evm", {"out": "x/{year}.beancount", "wallets": {W: {"account": "Assets:Crypto:Main"}}}, repo)
    assert "evm" not in names(repo) and {"csv", "ofx", "simplefin"} <= set(names(repo))
    with pytest.raises(ValueError, match="plugin 'evm' is not turned on"):
        load_step(repo, "chain")
    books.write_text(books.read_text() + "plugins:\n  evm: {}\n")
    config._load.cache_clear()
    plugins.current(repo, reload=True)
    assert "evm" in names(repo) and load_step(repo, "chain")[1].connector == "evm"


def test_the_options_are_checked_at_load(repo):
    good = {"out": "x/{year}.beancount", "wallets": {W: {"account": "Assets:Crypto:Main"}},
            "tokens": {"USDC": {"contract": C, "decimals": 6}}}
    plugins.current(repo, reload=True)
    opts = check_options("evm", good, repo)
    assert sorted(opts.accounts) == [f"ethereum:{W}/ETH", f"ethereum:{W}/USDC"]
    for bad in ({**good, "wallets": {"0x123": {"account": "Assets:Crypto:Main"}}},
                {**good, "tokens": {"USDC": {"contract": "0xabc", "decimals": 6}}},
                {**good, "tokens": {"usdc": {"contract": C, "decimals": 6}}},
                {**good, "api": "blockscout"},
                {**good, "api": "blockscout", "base_url": "http://explorer.example.org/api"},
                {**good, "base_url": "https://user:pw@explorer.example.org/api"},
                {**good, "chain": "Ethereum Mainnet"}):
        with pytest.raises(ConnectorError):
            check_options("evm", bad, repo)


def test_the_command_reads_the_key_and_a_retry_posts_the_saved_answer_with_no_request(repo, monkeypatch, capsys):
    """run.main, as the runner starts it: the explorer of using_http(), the key from the secret of the step. A retry
    (--reuse-since) replays the snapshot of the first try and asks the explorer nothing."""
    monkeypatch.setenv("TEST_ETHERSCAN_KEY", KEY)
    explorer = Explorer(chain_data(), BALANCES)
    since = time.time() - 1
    with using_http(explorer):
        assert run_module.main(["--root", str(repo), "--step", "chain", "--dry-run"]) == 0
        asked = len(explorer.queries)
        assert run_module.main(["--root", str(repo), "--step", "chain", "--reuse-since", str(since)]) == 0
    assert asked and len(explorer.queries) == asked
    assert all(q["apikey"] == KEY for q in explorer.queries)
    out = capsys.readouterr().out
    report = json.loads(out.strip().splitlines()[-1])
    assert report["requests"] == 0 and report["new"] == 11 and "with no request" in out and KEY not in out


def test_fetch_scrubs_api_key_and_query_url_from_exceptions(repo):
    from bookbot.connectors import FetchContext
    from bookbot.connectors.evm import Evm

    pipeline, step = load_step(repo, "chain")
    opts = check_options("evm", step.options, repo, step.id)
    ctx = FetchContext(step="chain", root=repo, days=14, today=NOW.date(), state_dir=repo / ".ingest",
                       secret=lambda: KEY, options=opts, now=NOW)

    def boom(req):
        raise RuntimeError(f"boom calling {req.url} with key {KEY}")

    with pytest.raises(ConnectorError) as exc_info:
        Evm(http=boom).fetch(ctx)
    msg = str(exc_info.value)
    assert KEY not in msg and "apikey=" not in msg and "timestamp=" not in msg and "?" not in msg
    assert exc_info.value.__cause__ is None and exc_info.value.__context__ is None


def test_min_filters_apply_symmetrically_to_outbound_and_inbound_dust():
    from bookbot.connectors.evm import Options as EvmOpts

    opts = EvmOpts.model_validate({
        "out": "x/{year}.beancount", "timezone": "UTC", "api": "etherscan",
        "native_min": "0.01",
        "wallets": {W: {"account": "Assets:Crypto:Main"}},
        "tokens": {"USDC": {"contract": C, "decimals": 6, "min": "1"}},
    })
    snap = Snapshot("evm", "chain", "2026-12-07T06:37:00+00:00", "2026-11-23", 14, [
        {"what": "txlist", "params": {"address": W}, "status": 200, "body": {"status": "1", "result": [
            tx("0xd1", 1, X, W, 10**15, 101),  # 0.001 ETH inbound dust
            tx("0xd2", 2, W, X, 10**15, 102, gas=0),  # 0.001 ETH outbound dust
            tx("0xd3", 3, W, X, 10**17, 103, gas=0),  # 0.1 ETH outbound real
        ]}},
        {"what": "txlistinternal", "params": {"address": W}, "status": 200, "body": {"status": "1", "result": [
            {"hash": "0xi_in", "timeStamp": ts(4), "from": X, "to": W, "value": str(10**15), "isError": "0",
             "traceId": "0"},
            {"hash": "0xi_out", "timeStamp": ts(4), "from": W, "to": X, "value": str(10**15), "isError": "0",
             "traceId": "1"},
        ]}},
        {"what": "tokentx", "params": {"address": W}, "status": 200, "body": {"status": "1", "result": [
            ttx("0xu1", 5, X, W, 500_000, 105, 0),  # 0.5 USDC inbound dust
            ttx("0xu2", 5, W, X, 500_000, 105, 1),  # 0.5 USDC outbound dust
            ttx("0xu3", 6, W, X, 5_000_000, 106, 0),  # 5 USDC outbound real
        ]}},
    ])
    batch = Evm().normalize(snap, opts)
    ids = sorted(t.import_id.split("/", 1)[1] for t in batch.txns)
    assert ids == ["0xd3/v", "0xu3/t0"]
    assert batch.counts["dust"] == 6


def test_address_poisoning_lookalike_detection_and_book_addresses(repo):
    from bookbot.connectors.evm import Options as EvmOpts
    from bookbot.connectors.evm import book_addresses, is_lookalike

    trusted = "0x1234" + "5" * 32 + "abcd"
    trusted2 = "0x1234" + "7" * 32 + "abcd"  # Also known, shares 4+4 prefix/suffix with trusted.
    lookalike = "0x1234" + "9" * 32 + "abcd"  # Same 4+4 hex prefix and suffix.
    unrelated = "0x9999" + "5" * 32 + "abcd"

    assert is_lookalike(lookalike, [trusted]) == trusted
    assert is_lookalike(trusted, [trusted]) is None
    assert is_lookalike(trusted, [trusted, trusted2]) is None
    assert is_lookalike(trusted2, [trusted, trusted2]) is None
    assert is_lookalike(unrelated, [trusted]) is None

    # Default off: no alert.
    base_opts = {
        "out": "x/{year}.beancount", "timezone": "UTC", "api": "etherscan",
        "native_min": "0.01",
        "wallets": {W: {"account": "Assets:Crypto:Main"}},
        "tokens": {"USDC": {"contract": C, "decimals": 6, "min": "1"}},
    }
    snap = Snapshot("evm", "chain", "2026-12-07T06:37:00+00:00", "2026-11-23", 14, [
        {"what": "tokentx", "params": {"address": W}, "status": 200, "body": {"status": "1", "result": [
            ttx("0xp0", 1, W, lookalike, 0, 101, 0),  # zero poisoning
            ttx("0xp1", 2, lookalike, W, 100_000, 102, 0),  # dust poisoning (0.1 USDC < 1)
            ttx("0xp2", 3, lookalike, W, 5_000_000, 103, 0),  # non-dust: keep with alert
        ]}},
    ])
    off_batch = Evm().normalize(snap, EvmOpts.model_validate(base_opts))
    assert not any("ADDRESS POISONING" in a for a in off_batch.alerts)

    # Enabled with known_addresses: flags alert, excludes zero & dust, keeps non-dust.
    on_opts = EvmOpts.model_validate({**base_opts, "detect_poisoning": True, "known_addresses": [trusted]})
    on_batch = Evm().normalize(snap, on_opts)
    poison_alerts = [a for a in on_batch.alerts if a.startswith("ADDRESS POISONING:")]
    assert len(poison_alerts) == 1 and lookalike in poison_alerts[0] and trusted in poison_alerts[0]
    assert [t.import_id.split("/", 1)[1] for t in on_batch.txns] == ["0xp2/t0"]
    assert on_batch.counts["poisoning"] == 2

    # Book Open metadata addresses are discovered automatically via Evm.with_book() in run_step().
    acct_file = repo / "home" / "ledger" / "evm-accounts.beancount"
    acct_file.write_text(
        acct_file.read_text(encoding="utf-8") + f'\n2026-01-01 open Assets:Crypto:Peer\n  address: "{trusted}"\n',
        encoding="utf-8",
    )
    write_sources(repo, detect_poisoning=True, tokens={"USDC": {"contract": C, "decimals": 6, "min": "1"}})
    data = chain_data()
    data[("tokentx", W)].append(ttx("0xpp", 5, lookalike, W, 50_000, 108, 1))
    r, _ = run(repo, Explorer(data, BALANCES), dry_run=True)
    assert any(a.startswith("ADDRESS POISONING:") and lookalike in a for a in r.report["alerts"])
    assert "0xpp" not in r.added.get(OUT, "")

    from beancount.parser import parser
    entries, _, _ = parser.parse_file(str(acct_file))
    assert trusted in book_addresses(entries)
