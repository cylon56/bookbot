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
from bookbot.connectors import ConnectorError, check_options, names
from bookbot.connectors import run as run_module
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


class Explorer:
    """An explorer of the Etherscan form. It honours startblock and offset, and records each query."""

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
            rows = rows[:int(q["offset"])]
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
    entry(3, "!", "Sent USDC to 0xaaaa...aaaa", "0xt3/t7", M, "-25.00", U, "USDC"),
    entry(4, "!", "Received USDC from 0xaaaa...aaaa", "0xt4/t3", M, "100.00", "Income:Uncategorized", "USDC"),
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
