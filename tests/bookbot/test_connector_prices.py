"""The prices connector: the ECB reference rates (Frankfurter v2, providers=ECB) as price entries. No network: every
answer comes from a fake HTTP function of the test, and any real request fails the test. All rates are invented."""

import datetime as dt
import http.server
import threading
import urllib.parse
import urllib.request
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

import bookbot
from bookbot import config, ops, plugins
from bookbot.catalog import load_operations
from bookbot.connectors import ConnectorError, Snapshot, load_connector
from bookbot.connectors import prices as prices_module
from bookbot.connectors.prices import (
    MAX_BODY,
    Options,
    Prices,
    PricesError,
    _AllowlistRedirect,
    _refuse_book_file,
    check_url,
    price_of,
    prices_http,
)
from bookbot.connectors.run import load_step, run_step
from bookbot.connectors.simplefin import HttpRequest, HttpResponse, using_http
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
OUT = "home/sync/prices/prices.beancount"
FX = {"EUR": {"2026-12-01": "1.0523", "2026-12-02": "1.0511", "2026-12-03": "0", "2026-12-04": "-1.5",
              "2026-12-05": '"NaN"', "2026-11-01": "1.0800"},
      "GBP": {"2026-12-01": "1.2710"}}


BUILD_OPENER = urllib.request.build_opener  # The real one, for a server on this computer.


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """A real request is a failure: the fake of each test answers every request."""
    def refuse(*a, **kw):
        raise AssertionError("a test made a real request")
    monkeypatch.setattr(urllib.request, "build_opener", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


class Fake:
    """Frankfurter v2 /rates, from a dict. It keeps each URL that it was asked for."""

    def __init__(self, fx=None, status=200, body: bytes | None = None):
        self.fx, self.status, self.body = FX if fx is None else fx, status, body
        self.urls: list[str] = []

    def __call__(self, req: HttpRequest) -> HttpResponse:
        check_url(req.url)
        self.urls.append(req.url)
        if self.body is not None:
            return HttpResponse(self.status, self.body)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(req.url).query))
        assert q["providers"] == "ECB"
        # The numbers as written ("1.2710"), as JSON numbers: the connector keeps their digits.
        rows = ", ".join(f'{{"date": "{d}", "base": "{q["base"]}", "quote": "{q["quotes"]}", "rate": {v}}}'
                         for d, v in self.fx.get(q["base"], {}).items())
        return HttpResponse(self.status, f"[{rows}]".encode())


def write_sources(root: Path, **options) -> None:
    base = {"out": OUT, "base": "USD", "fx": ["EUR", "GBP"]}
    step = {"id": "prices", "name": "Prices", "connector": "prices", "feeds": ["prices-home"],
            "writes": ["home/sync/prices/*.beancount"], "options": {**base, **options}}
    (root / "sources.yaml").write_text(yaml.safe_dump({
        "pipeline": {"log": "log.beancount", "retry_wait": 0}, "steps": [step],
        "sources": [{"id": "prices-home", "name": "Prices", "book": "home",
                     "files": ["home/sync/prices/*.beancount"]}]}))


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = copy_repo(FIXTURES / "bookbot_repo", tmp_path / "repo")
    main = root / "home" / "main.beancount"
    main.write_text(main.read_text() + 'include "sync/prices/*.beancount"\n')
    (root / ".gitignore").write_text(".ingest/\n*.picklecache\n")
    with (root / "books.yaml").open("a") as f:  # prices is a plugin of bookbot that is off until books.yaml lists it.
        f.write("plugins:\n  prices: {}\n")
    write_sources(root)
    return root


def run(root: Path, fake: Fake | None = None, now: dt.datetime = NOW, **kw):
    pipeline, step = load_step(root, "prices")
    fake = fake or Fake()
    with using_http(fake):
        return run_step(root, pipeline, step, 14, now=now, **kw), fake


EXPECTED = """2026-12-01 price EUR                  1.0523 USD
2026-12-01 price GBP                  1.2710 USD
2026-12-02 price EUR                  1.0511 USD
"""


def test_ecb_rates_become_sorted_price_lines_that_load_and_check(repo):
    r, fake = run(repo)
    text = (repo / OUT).read_text(encoding="utf-8")
    assert text.endswith("\n" + EXPECTED) and text.startswith("; Exchange rates fetched by bookbot")
    assert r.report["new"] == 3 and r.report["bad_prices"] == 3 and r.report["requests"] == 2
    # One request for each currency (its rate in the base: no division), the ECB rates of v2, over the window.
    assert sorted(fake.urls) == [
        "https://api.frankfurter.dev/v2/rates?base=EUR&quotes=USD&from=2026-11-23&to=2026-12-07&providers=ECB",
        "https://api.frankfurter.dev/v2/rates?base=GBP&quotes=USD&from=2026-11-23&to=2026-12-07&providers=ECB"]
    # 2026-11-01 is outside the window, and 0, a negative rate and "NaN" are left out with an alert.
    assert "2026-11-01" not in text
    assert "BAD PRICE: EUR: 3 value(s) that are not a number above 0 were left out." in r.report["alerts"]
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_a_second_run_adds_nothing_and_never_changes_a_line(repo):
    run(repo)
    path = repo / OUT
    path.write_text(path.read_text(encoding="utf-8") + "2026-12-03 price EUR 1.0499 USD  ; a person's own line\n",
                    encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    fx = {"EUR": {"2026-12-01": "1.0523", "2026-12-02": "1.0511", "2026-12-03": "1.0600", "2026-12-04": "1.0610"},
          "GBP": FX["GBP"]}
    r, _ = run(repo, Fake(fx=fx))
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before) and after[len(before):] == "\n2026-12-04 price EUR                  1.0610 USD\n"
    assert r.report["new"] == 1 and r.report["dupes"] == 4  # The 3 of the first run, and the person's own line.


def test_a_price_that_the_book_has_is_not_written_again(repo):
    with (repo / "home" / "ledger" / "2025.beancount").open("a") as f:
        f.write("\n2026-12-01 price GBP 1.2700 USD\n")
    r, _ = run(repo)
    text = (repo / OUT).read_text(encoding="utf-8")
    assert "price GBP" not in text and r.report["dupes"] == 1 and r.report["new"] == 2


def test_a_dry_run_writes_nothing_and_checks_the_new_text(repo):
    r, _ = run(repo, dry_run=True)
    assert not (repo / OUT).exists() and r.would_fail is False
    assert r.added[OUT] == EXPECTED and r.report["summary"].startswith("prices (prices): would add 3 new lines")


def test_a_replay_gives_the_same_text_with_no_request(repo):
    first, _ = run(repo, dry_run=True)
    fake = Fake(body=b"", status=500)
    again, _ = run(repo, fake, raw=repo / first.snapshot, dry_run=True)
    assert again.added == first.added and fake.urls == []


def test_since_into_a_closed_year_writes_none_of_it_and_says_so(repo):
    """The home book locks 2024: a price of 2024 would change a locked year (its snapshot and its lock)."""
    write_sources(repo, since="2024-12-27", fx=["EUR"])
    fx = {"EUR": {"2024-12-30": "1.0400", "2025-01-02": "1.0350"}}
    r, _ = run(repo, Fake(fx=fx), now=dt.datetime(2025, 1, 3, 6, 0, tzinfo=dt.UTC))
    text = (repo / OUT).read_text(encoding="utf-8")
    assert "2024-12-30" not in text and "2025-01-02 price EUR" in text
    assert r.report["closed"] == 1
    assert any(a.startswith("CLOSED PERIOD: 1 price(s) from `since` (2024-12-27)") for a in r.report["alerts"])
    assert ops.run("check.all", {"root": str(repo), "books": ["home"]})["ok"]


def test_the_daily_window_into_a_month_just_closed_is_counted_quietly(repo):
    with (repo / "home" / "ledger" / "2025.beancount").open("a") as f:
        f.write('\n2026-11-30 custom "period-close" "2026-11"\n')
    fx = {"EUR": {"2026-11-27": "1.0500", "2026-12-01": "1.0523"}}
    r, _ = run(repo, Fake(fx=fx))
    assert r.report["closed"] == 1 and r.report["new"] == 1
    assert not [a for a in r.report["alerts"] if a.startswith("CLOSED PERIOD")]
    assert "2026-11-27" not in (repo / OUT).read_text(encoding="utf-8")


def test_a_closed_month_of_another_book_that_loads_out_counts_too(repo):
    """biz includes the same prices file: a price in a month that biz closed would change biz."""
    biz = repo / "biz" / "main.beancount"
    biz.write_text(biz.read_text() + 'include "../home/sync/prices/*.beancount"\n')
    with (repo / "biz" / "ledger" / "2025.beancount").open("a") as f:
        f.write('\n2026-11-30 custom "period-close" "2026-11"\n')
    fx = {"EUR": {"2026-11-27": "1.0500", "2026-12-01": "1.0523"}}
    r, _ = run(repo, Fake(fx=fx))
    assert r.report["closed"] == 1 and r.report["new"] == 1
    assert "2026-11-27" not in (repo / OUT).read_text(encoding="utf-8")
    assert ops.run("check.all", {"root": str(repo), "books": ["home", "biz"]})["ok"]


def test_a_failed_or_strange_answer_is_an_alert_and_writes_no_price(repo):
    r, _ = run(repo, Fake(status=503, body=b""))
    assert r.report.get("new", 0) == 0 and " price " not in (repo / OUT).read_text(encoding="utf-8")
    assert "PRICES: EUR: HTTP 503. No price of EUR this run." in r.report["alerts"]
    for body, start in ((b'[{"date": "2026-12-01", "base": "USD", "quote": "EUR", "rate": 0.95}]',
                         "PRICES: EUR: the answer has a rate of 'USD' in 'EUR', not of EUR in USD"),
                        (b"<html>busy</html>", "PRICES: EUR: the answer is not JSON"),
                        (b"[" * 100_000, "PRICES: EUR: the answer is not JSON"),  # RecursionError, not a crash.
                        (b'{"rates": {}}', "PRICES: EUR: the answer is not a list of rates"),
                        (b"[]", "PRICES: EUR: the ECB published no rate in USD from 2026-11-23 to 2026-12-07")):
        r, _ = run(repo, Fake(body=body))
        assert any(a.startswith(start) for a in r.report["alerts"]), (start, r.report["alerts"])
        assert r.report.get("new", 0) == 0


def test_an_answer_over_the_size_cap_is_refused(repo):
    r, _ = run(repo, Fake(body=b"x" * (MAX_BODY + 1)))
    assert r.report.get("new", 0) == 0
    assert sum(a.startswith("PRICES: ") and "over 2 MiB" in a for a in r.report["alerts"]) == 2


@pytest.mark.parametrize("value", ["N/D", "0", "-1.5", "NaN", "Infinity", "", True, "1" * 20])
def test_a_price_is_a_finite_number_above_zero(value):
    with pytest.raises(ValueError):
        price_of(value)
    assert price_of(Decimal("0.0001")) == Decimal("0.0001")


# Hosts, redirects, paths and options.


@pytest.mark.parametrize("url", ["http://api.frankfurter.dev/v2/rates", "https://evil.example/",
                                 "https://api.frankfurter.dev.evil.example/", "https://user@api.frankfurter.dev/",
                                 "https://:secret@api.frankfurter.dev/", "https://api.frankfurter.dev:8443/",
                                 "https://stooq.com/q/d/l/", "ftp://api.frankfurter.dev/"])
def test_only_https_on_the_one_host(url):
    with pytest.raises(PricesError):
        check_url(url)
    with pytest.raises(PricesError):  # Before any request: the autouse fixture would fail a real one.
        prices_http(HttpRequest("GET", url))


def test_a_redirect_to_another_host_or_to_http_is_refused():
    handler = _AllowlistRedirect()
    req = urllib.request.Request("https://api.frankfurter.dev/v2/rates?base=EUR")
    for bad in ("https://evil.example/q", "http://api.frankfurter.dev/v2/rates", "//evil.example/x"):
        with pytest.raises(PricesError):
            handler.redirect_request(req, None, 302, "Found", {}, bad)
    good = handler.redirect_request(req, None, 302, "Found", {}, "/v2/rates?base=EUR&quotes=USD")
    assert good.full_url == "https://api.frankfurter.dev/v2/rates?base=EUR&quotes=USD"
    assert handler.max_redirections == 3


GOOD = {"out": "books/personal/prices.beancount", "fx": ["EUR"]}


@pytest.mark.parametrize("bad", [
    {"fx": ["usd"]}, {"fx": ["EUR&x=1"]}, {"fx": ["EUR\n"]}, {"fx": ["EUR", "EUR"]}, {"fx": ["USD"]},
    {"fx": [f"A{chr(65 + i // 26)}{chr(65 + i % 26)}" for i in range(31)]}, {"fx": []}, {"base": "US"},
    {"base": "USD\n"}, {"base": "USD/"}, {"symbols": {"VTI": "vti.us"}}, {"out": "../prices.beancount"},
    {"out": "/tmp/p.beancount"}, {"out": "books/personal/prices.txt"}, {"out": ".ingest/prices.beancount"},
    {"out": "home/main.beancount"}, {"out": "home/ledger/locks.beancount"}, {"out": "C:\\p.beancount"},
    {"out": "x/prices.beancount\n"}, {"since": "12/01/2026"}, {"since": "2026-1-1"}, {"accounts": {}}])
def test_options_that_could_change_a_url_or_a_path_are_refused(bad):
    Options.model_validate(GOOD)
    with pytest.raises(ValidationError):
        Options.model_validate({**GOOD, **bad})


def test_good_options():
    o = Options.model_validate({**GOOD, "fx": ["EUR", "GBP", "JPY"], "since": "2026-01-02"})
    assert o.base == "USD" and o.fx == ["EUR", "GBP", "JPY"]


def test_out_is_never_the_main_file_or_the_locks_file_of_a_book(repo):
    """The option check refuses the usual names; the step refuses the files that books.yaml names, by path."""
    home = config.load_books(repo)["home"]
    for rel in ("home/main.beancount", "biz/main.beancount", "home/ledger/locks.beancount"):
        with pytest.raises(ConnectorError, match="is the main file or the locks file of book"):
            _refuse_book_file(repo, repo / rel, home)
    assert _refuse_book_file(repo, repo / OUT, home) == []


def test_an_out_that_is_a_link_out_of_the_repo_is_refused_before_any_read(repo, tmp_path):
    outside = tmp_path / "outside.beancount"
    outside.write_text("2026-12-01 price EUR 9.99 USD\n", encoding="utf-8")
    link = repo / OUT
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)
    with pytest.raises(ConnectorError) as e:
        run(repo, dry_run=True)
    assert "leads outside the repo" in str(e.value) and str(tmp_path) not in str(e.value)
    assert outside.read_text(encoding="utf-8") == "2026-12-01 price EUR 9.99 USD\n"


def test_prices_is_off_until_books_yaml_lists_it(repo):
    books = repo / "books.yaml"
    books.write_text(books.read_text().replace("plugins:\n  prices: {}\n", ""))
    config._load.cache_clear()
    plugins.current(repo, reload=True)
    with pytest.raises(ConnectorError, match="plugin 'prices' is not turned on in books.yaml"):
        load_connector("prices", repo)
    books.write_text(books.read_text() + "plugins:\n  prices: {}\n")
    config._load.cache_clear()
    plugins.current(repo, reload=True)
    assert load_connector("prices", repo) is Prices


def test_a_dry_run_of_the_pipeline_does_not_fetch_prices(repo):
    out = ops.run("pipeline.execute", {"root": str(repo), "only": ["prices"]})
    assert out["previews"] == [] and "it fetches from the network, not in a dry run" in out["summary"]


def test_normalize_is_pure_and_keeps_one_price_per_day_and_currency():
    opts = Options.model_validate(GOOD)
    body = '[{"date": "2026-12-01", "base": "EUR", "quote": "USD", "rate": 1.05}, ' \
           '{"date": "bad", "base": "EUR", "quote": "USD", "rate": 1}]'
    params = {"start": "2026-11-30", "end": "2026-12-07"}
    snap = Snapshot("prices", "p", NOW.isoformat(), "2026-11-30", 7, [
        {"what": "fx", "params": {"currency": "EUR", **params}, "status": 200, "body": body},
        {"what": "fx", "params": {"currency": "EUR", **params}, "status": 200, "body": body},
        {"what": "fx", "params": {"currency": "JPY", **params}, "status": 200, "body": body}])
    batch = Prices().normalize(snap, opts)
    assert [(str(p.date), p.commodity, str(p.amount), p.currency) for p in batch.prices] == [
        ("2026-12-01", "EUR", "1.05", "USD")]
    assert batch.txns == [] and batch.balances == [] and not batch.alerts


def test_each_request_names_the_program_also_after_a_redirect(monkeypatch):
    """The headers that really came to a server on this computer. The check of the host is taken away for it."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(dict(self.headers.items()))
            self.send_response(302 if self.path == "/start" else 200)
            self.send_header("Location", "/end")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    monkeypatch.setattr(urllib.request, "build_opener", BUILD_OPENER)
    monkeypatch.setattr(prices_module, "check_url", lambda url: None)
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        assert prices_http(HttpRequest("GET", f"{base}/start", {"user-agent": "someone"}, None, 5)).status == 200
        with pytest.raises(PricesError) as e:  # The text of http.client.InvalidURL holds the path.
            prices_http(HttpRequest("GET", f"{base}/a secret", {}, None, 5))
    finally:
        server.shutdown()
        server.server_close()
    assert [h["User-Agent"] for h in seen] == [f"bookbot/{bookbot.__version__}"] * 2
    assert "secret" not in str(e.value)
