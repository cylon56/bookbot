"""The SimpleFIN protocol part: claim, URLs, the budget, the requests and normalize. No network: an HTTP function of
the test answers. All ids, names, hosts, amounts and secrets here are invented."""

import base64
import datetime as dt
import http.server
import itertools
import json
import platform as computer
import sys
import threading
import time
import urllib.parse
from decimal import Decimal
from pathlib import Path

import pytest

import bookbot
from bookbot.connectors import ConnectorError, FetchContext, Snapshot, check_options, load_connector
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.simplefin import (
    MAX_RANGE_DAYS,
    OPEN_MARGIN,
    Budget,
    HttpRequest,
    HttpResponse,
    Options,
    SimpleFIN,
    SimpleFINError,
    blocked,
    check_url,
    claim,
    decode_setup_token,
    split_access_url,
    urllib_http,
    windows,
)
from bookbot.pipeline.sources import Pipeline
from bookbot.security import redact

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "simplefin"
HOSTS = ["bridge.example.org"]
ACCESS = "https://user-9f2c:pw-71ab0c3d5e@bridge.example.org/simplefin"
TODAY = dt.date(2026, 12, 7)
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)


def token_for(url: str) -> str:
    return base64.b64encode(url.encode()).decode()


def body(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class FakeHttp:
    """Answers each request with the next response. Records the requests."""

    def __init__(self, *responses: HttpResponse) -> None:
        self.responses, self.requests = list(responses), []

    def __call__(self, req: HttpRequest) -> HttpResponse:
        self.requests.append(req)
        return self.responses.pop(0) if self.responses else HttpResponse(500, b"")


def ok(data: dict) -> HttpResponse:
    return HttpResponse(200, json.dumps(data).encode())


def opts(**more) -> Options:
    return Options(**{"out": "home/sync/simplefin/{year}.beancount", "allowed_hosts": HOSTS, "timezone": "UTC", **more})


def ctx(tmp_path, days=14, **more) -> FetchContext:
    return FetchContext(step="bank", root=tmp_path, days=days, today=TODAY, state_dir=tmp_path / ".ingest",
                        secret=lambda: ACCESS, options=opts(**more), now=NOW)


# Claim and URLs.


def test_a_setup_token_is_base64_of_the_claim_url():
    url = "https://bridge.example.org/simplefin/claim/DEMO-0001"
    assert decode_setup_token(token_for(url)) == url
    assert decode_setup_token("  " + token_for(url)[:20] + "\n" + token_for(url)[20:]) == url  # Line breaks of a paste.
    for bad in ("not base64 at all!", token_for("just text")):
        with pytest.raises(SimpleFINError, match="not base64 of a URL"):
            decode_setup_token(bad)


@pytest.mark.parametrize(("url", "message"), [
    ("http://bridge.example.org/simplefin/claim/X", "must use https"),
    ("https://evil.example.net/simplefin/claim/X", "not in allowed_hosts"),
    ("https://bridge.example.org.evil.example.net/claim/X", "not in allowed_hosts"),
    ("https://bridge.example.org:8443/claim/X", "port 443"),
    ("file:///etc/passwd", "must use https"),
])
def test_a_claim_url_must_be_https_on_an_allowed_host(url, message):
    http = FakeHttp(HttpResponse(200, ACCESS.encode()))
    with pytest.raises(SimpleFINError, match=message):
        claim(token_for(url), HOSTS, http)
    assert http.requests == []  # Refused before any request.


def test_claim_posts_once_with_no_body_and_returns_the_access_url():
    http = FakeHttp(HttpResponse(200, (ACCESS + "\n").encode()))
    assert claim(token_for("https://bridge.example.org/simplefin/claim/DEMO-0001"), HOSTS, http) == ACCESS
    (req,) = http.requests
    assert req.method == "POST" and req.body == b"" and req.url.endswith("/claim/DEMO-0001")


def test_a_refused_claim_says_that_the_token_may_be_compromised():
    http = FakeHttp(HttpResponse(403, b"Forbidden"))
    with pytest.raises(SimpleFINError, match="someone else may have: revoke it"):
        claim(token_for("https://bridge.example.org/simplefin/claim/USED"), HOSTS, http)
    http = FakeHttp(HttpResponse(302, b""))
    with pytest.raises(SimpleFINError, match=r"HTTP 302"):
        claim(token_for("https://bridge.example.org/simplefin/claim/MOVED"), HOSTS, http)
    http = FakeHttp(HttpResponse(200, b"<html>not an access url</html>"))
    with pytest.raises(SimpleFINError, match="not an access URL"):
        claim(token_for("https://bridge.example.org/simplefin/claim/ODD"), HOSTS, http)


def test_the_access_url_gives_a_clean_url_and_a_basic_auth_header():
    base, headers = split_access_url(ACCESS, HOSTS)
    assert base == "https://bridge.example.org/simplefin" and "@" not in base
    assert base64.b64decode(headers["Authorization"].split()[1]).decode() == "user-9f2c:pw-71ab0c3d5e"
    for bad, message in [(ACCESS.replace("https", "http"), "https"), ("https://bridge.example.org/simplefin", "no user"),
                         (ACCESS.replace("bridge.example.org", "other.example.net"), "allowed_hosts")]:
        with pytest.raises(SimpleFINError, match=message) as e:
            split_access_url(bad, HOSTS)
        assert "pw-71ab0c3d5e" not in str(e.value)


def test_check_url_allows_only_the_listed_hosts():
    assert check_url("https://BRIDGE.example.org/x", HOSTS).hostname == "bridge.example.org"


class _Redirect(http.server.BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):  # noqa: N802
        _Redirect.hits.append(self.path)
        if self.path == "/start":
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"followed")

    def log_message(self, *args):
        pass


def test_urllib_http_does_not_follow_a_redirect():
    """Credentials go to the one host that was checked: a 3xx comes back as it is (a local server, no internet)."""
    server = http.server.HTTPServer(("127.0.0.1", 0), _Redirect)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _Redirect.hits = []
        resp = urllib_http(HttpRequest("GET", f"http://127.0.0.1:{server.server_port}/start",
                                       {"Authorization": "Basic eDp5"}, None, 5))
    finally:
        server.shutdown()
    assert resp.status == 302 and _Redirect.hits == ["/start"]


# The fetch: windows, parameters, the budget.


DAY = 86400
T0 = 1_788_825_600  # 2026-09-08 00:00 UTC.


def test_windows_are_at_most_45_days_and_the_last_reaches_to_now():
    assert MAX_RANGE_DAYS == 45
    size = 45 * DAY
    # A closed range of exactly 45 days is one window. One more second is two.
    assert windows(T0, T0 + size - OPEN_MARGIN, 45) == [(T0, None)]
    assert windows(T0, T0 + size - OPEN_MARGIN + 1, 45) == [(T0, T0 + size), (T0 + size, None)]
    # 46 days: one window of exactly 45 days, then the last day with no end-date.
    assert windows(T0, T0 + 46 * DAY, 45) == [(T0, T0 + size), (T0 + size, None)]
    # A start exactly 45 days ago: the open window would be a bit over 45 days at the server, so it is split.
    assert windows(T0, T0 + size, 45) == [(T0, T0 + size), (T0 + size, None)]
    assert windows(T0, T0 + 91 * DAY, 45) == [(T0, T0 + size), (T0 + size, T0 + 2 * size), (T0 + 2 * size, None)]
    assert windows(T0, T0 + 14 * DAY, 45) == [(T0, None)]


def test_no_window_is_longer_than_its_size_and_the_windows_touch():
    for days in (1, 7, 44, 45):
        for span in range(0, 200 * DAY, 3 * 3600 + 17):
            parts = windows(T0, T0 + span, days)
            for (a, b), (c, _) in itertools.pairwise(parts):
                assert b - a == days * DAY and b == c  # No gap and no overlap.
            first, end = parts[-1]
            assert end is None and (T0 + span) + OPEN_MARGIN - first <= days * DAY


def test_fetch_asks_for_45_days_at_most_also_across_a_dst_change(tmp_path):
    for zone in ("UTC", "America/New_York"):  # 2026-11-01: New York's day is 25 hours long.
        http = FakeHttp(*[ok(body("v2_day1"))] * 4)
        snap = SimpleFIN(http).fetch(ctx(tmp_path / zone.replace("/", "-"), days=46, timezone=zone))
        assert len(http.requests) == 2
        first, last = (r["params"] for r in snap.responses)
        assert int(first["end-date"]) - int(first["start-date"]) == MAX_RANGE_DAYS * DAY
        assert last["start-date"] == first["end-date"] and "end-date" not in last
        assert NOW.timestamp() + OPEN_MARGIN - int(last["start-date"]) <= MAX_RANGE_DAYS * DAY


def test_fetch_sends_version_dates_and_basic_auth_and_saves_no_credential(tmp_path):
    http = FakeHttp(ok(body("v2_day1")), ok(body("v2_day1")), ok(body("v2_day1")))
    snap = SimpleFIN(http).fetch(ctx(tmp_path, days=90, pending="file", pending_out="home/sync/simplefin/pending.beancount"))
    assert [r["status"] for r in snap.responses] == [200, 200, 200] and snap.start == "2026-09-08"
    first, middle, last = (r.url for r in http.requests)
    assert first.startswith("https://bridge.example.org/simplefin/accounts?") and "@" not in first
    assert "version=2" in first and "pending=1" in first and f"start-date={T0}" in first
    assert f"end-date={T0 + 45 * DAY}" in first and f"end-date={T0 + 90 * DAY}" in middle
    assert "end-date" not in last  # The last window has no end.
    assert all(r.headers["Authorization"].startswith("Basic ") for r in http.requests)
    assert "pw-71ab0c3d5e" not in snap.to_json() and "user-9f2c" not in snap.to_json()
    assert Budget(tmp_path / ".ingest", "bank", 6, TODAY).used == 3


def test_the_budget_stops_a_fetch_before_any_request(tmp_path):
    http = FakeHttp(ok(body("v2_day1")))
    SimpleFIN(http).fetch(ctx(tmp_path, max_requests_per_day=2))
    snap = SimpleFIN(http).fetch(ctx(tmp_path, days=90, max_requests_per_day=2))  # 3 windows, 1 request left.
    assert snap.skipped and snap.responses == [] and len(http.requests) == 1
    assert "SIMPLEFIN BUDGET" in snap.alerts[0] and "1 of 2" in snap.alerts[0]
    assert SimpleFIN().normalize(snap, opts()).skipped
    # A new day has a new budget.
    assert Budget(tmp_path / ".ingest", "bank", 2, TODAY + dt.timedelta(days=1)).used == 0


def test_the_budget_cannot_be_set_above_the_limit_of_the_server():
    with pytest.raises(ValueError):
        opts(max_requests_per_day=25)
    for days in (46, 60, 90):
        with pytest.raises(ValueError, match="refuses a request over 45 days. Set chunk_days to 45 or less"):
            opts(chunk_days=days)
    assert opts(chunk_days=45).chunk_days == 45 and opts().chunk_days == 45


def test_a_refused_request_stops_the_windows_and_becomes_an_alert(tmp_path):
    for status, text in [(402, "subscription at the server has lapsed"), (403, "simplefin.claim --step bank")]:
        http = FakeHttp(HttpResponse(status, b""), ok(body("v2_day1")))
        snap = SimpleFIN(http).fetch(ctx(tmp_path / str(status), days=90))
        assert len(http.requests) == 1
        batch = SimpleFIN().normalize(snap, opts())
        assert batch.skipped and batch.txns == [] and any(text in a for a in batch.alerts)


def test_an_answer_that_is_not_json_is_an_error_with_no_body(tmp_path):
    http = FakeHttp(HttpResponse(200, b"<html>secret page</html>"))
    with pytest.raises(SimpleFINError, match="not JSON") as e:
        SimpleFIN(http).fetch(ctx(tmp_path))
    assert "secret page" not in str(e.value)


# Normalize.


def snap_of(*bodies, fetched="2026-12-07T06:37:00+00:00", start="2026-11-23") -> Snapshot:
    return Snapshot("simplefin", "bank", fetched, start, 14,
                    [{"what": "accounts", "params": {}, "status": 200, "body": b} for b in bodies])


MAP = {"ACT-CHK-0001": {"account": "Assets:Bank:Checking"}, "ACT-CRD-0002": {"account": "Liabilities:Card:Example"}}


def test_normalize_makes_records_with_ids_dates_and_errlist_alerts():
    batch = SimpleFIN().normalize(snap_of(body("v2_day1")), opts(accounts=MAP))
    ids = [t.import_id for t in batch.txns]
    assert "simplefin:ACT-CRD-0002/TRN-C1" in ids and len(ids) == 8
    c1 = next(t for t in batch.txns if t.import_id.endswith("TRN-C1"))
    assert (c1.date, c1.amount, c1.payee, c1.narration, c1.transacted) == (
        dt.date(2026, 12, 1), Decimal("-42.10"), "Corner Market", "CORNER MARKET #12", dt.date(2026, 11, 30))
    assert any(a.startswith("SIMPLEFIN con.auth") and "Reconnect Other Bank" in a for a in batch.alerts)
    assert any(a.startswith("NOT MAPPED: SimpleFIN account ACT-SAV-0003") for a in batch.alerts)
    # The balance of the card: reported at 18:00 on 2026-12-06. No line of that day is in it (SNACK BAR posts at
    # 20:00), so it is the balance at the start of that day.
    card = next(b for b in batch.balances if b.account_ref == "ACT-CRD-0002")
    assert (card.on, card.amount) == (dt.date(2026, 12, 6), Decimal("-5.35"))
    assert {a.id for a in batch.accounts} == {"ACT-CHK-0001", "ACT-CRD-0002", "ACT-SAV-0003", "ACT-PTS-0004"}
    assert "simplefin:ACT-SAV-0003/TRN-S1" in batch.seen  # Seen, though not mapped.


def test_a_range_alert_of_the_server_says_to_lower_chunk_days():
    text = "Requested date range exceeds recommended range of 45 days. In the future, this may be capped."
    batch = SimpleFIN().normalize(snap_of({"errlist": [{"code": "gen.range", "msg": text}], "accounts": []}),
                                  opts(chunk_days=30))
    assert any(a.startswith("SIMPLEFIN gen.range: Requested date range exceeds") and
               a.endswith("Lower chunk_days in the step options (it is 30).") for a in batch.alerts)
    batch = SimpleFIN().normalize(snap_of({"errlist": [{"msg": text}], "accounts": []}), opts())
    assert any(a.startswith("SIMPLEFIN: Requested date range") for a in batch.alerts)


def test_normalize_finds_pending_lines_and_dates_them_by_the_purchase():
    batch = SimpleFIN().normalize(snap_of(body("v2_day2")), opts(accounts=MAP))
    (k2,) = [t for t in batch.txns if t.pending]
    assert k2.import_id.endswith("TRN-K2") and k2.date == dt.date(2026, 12, 7)
    assert k2.import_id not in batch.seen  # Only posted lines count for the rotation check.


def test_normalize_reads_version_1_and_a_custom_currency_is_an_alert():
    batch = SimpleFIN().normalize(snap_of(body("v1_org")), opts(accounts=MAP))
    assert batch.txns[0].import_id.startswith("simplefin:ACT-CHK-0001/")
    assert "SIMPLEFIN: Example Bank: connection needs attention" in batch.alerts
    pts = opts(accounts={"ACT-PTS-0004": {"account": "Assets:Points"}})
    batch = SimpleFIN().normalize(snap_of(body("v2_day1")), pts)
    assert batch.txns == [] and any(a.startswith("CURRENCY: SimpleFIN account ACT-PTS-0004") for a in batch.alerts)
    pts = opts(accounts={"ACT-PTS-0004": {"account": "Assets:Points", "currency": "PTS"}})
    assert [t.currency for t in SimpleFIN().normalize(snap_of(body("v2_day1")), pts).txns] == ["PTS"]


def test_invert_changes_the_sign_of_lines_and_balances():
    inverted = opts(accounts={"ACT-CRD-0002": {"account": "Liabilities:Card:Example", "invert": True}})
    batch = SimpleFIN().normalize(snap_of(body("v2_day1")), inverted)
    assert next(t for t in batch.txns if t.import_id.endswith("TRN-C1")).amount == Decimal("42.10")
    assert batch.balances[0].amount == Decimal("5.35")


def test_the_balance_is_at_the_start_of_its_day_less_the_lines_of_that_day_that_it_holds():
    """Reported at 18:00 on 2026-12-07: STREAMING CO (12:00 that day) is in it, a line at 20:00 is not. The record
    is at the start of 2026-12-07, less the 12:00 line only."""
    b = body("v2_day2")
    card = next(a for a in b["accounts"] if a["id"] == "ACT-CRD-0002")
    late = int(dt.datetime(2026, 12, 7, 20, tzinfo=dt.UTC).timestamp())
    card["transactions"].append({"id": "TRN-C10", "posted": late, "amount": "-4.00", "description": "LATE"})
    batch = SimpleFIN().normalize(snap_of(b, fetched="2026-12-08T06:37:00+00:00"), opts(accounts=MAP))
    (bal,) = [x for x in batch.balances if x.account_ref == "ACT-CRD-0002"]
    assert (bal.on, bal.amount) == (dt.date(2026, 12, 7), Decimal("-18.34") - Decimal("-9.99"))


def test_text_of_the_server_is_cleaned():
    b = body("v2_day1")
    b["accounts"][1]["transactions"][0]["description"] = 'EVIL"\n2026-01-01 open Assets:X\x00  name'
    batch = SimpleFIN().normalize(snap_of(b), opts(accounts=MAP))
    t = next(t for t in batch.txns if t.import_id.endswith("TRN-C1"))
    assert "\n" not in t.narration and "\x00" not in t.narration


def test_an_old_balance_date_is_an_alert():
    batch = SimpleFIN().normalize(snap_of(body("v2_day1"), fetched="2026-12-20T06:00:00+00:00"), opts(accounts=MAP))
    assert any(a.startswith("BALANCE OLD: Liabilities:Card:Example") for a in batch.alerts)


# Config.


def test_the_options_of_a_connector_step_are_checked_at_load():
    step = {"id": "bank", "connector": "simplefin", "secret": "env:X", "options": {"out": "a/{year}.beancount"}}
    assert Pipeline.model_validate({"steps": [step]}).steps[0].options["out"] == "a/{year}.beancount"
    for change, message in [({"options": {"out": "a.beancount", "surprise": 1}}, "surprise"),
                            ({"options": {}}, "out"),
                            ({"options": {"out": "../x.beancount"}}, "inside the repo"),
                            ({"options": {"out": "a.beancount", "chunk_days": 60}}, "chunk_days: .*60 is too many"),
                            ({"options": {"out": "a.beancount", "accounts": {"A": {"account": "Bank"}}}}, "not a Beancount account"),
                            ({"connector": "nope"}, "no connector 'nope'"),
                            ({"connector": "", "run": ["x"]}, "for a connector step only")]:
        with pytest.raises(ValueError, match=message):
            Pipeline.model_validate({"steps": [{**step, **change}]})


def test_a_connector_is_found_by_entry_point_or_by_path():
    assert load_connector("simplefin") is SimpleFIN
    assert load_connector("bookbot.connectors.simplefin:SimpleFIN") is SimpleFIN
    with pytest.raises(ConnectorError, match="cannot load"):
        load_connector("bookbot.connectors.simplefin:Nothing")
    assert check_options("simplefin", {"out": "x.beancount"}).max_requests_per_day == 6


# Secrets and redaction.


class FakeRun:
    def __init__(self, code=0, out=""):
        self.calls, self.code, self.out = [], code, out

    def __call__(self, cmd, **kw):
        import subprocess
        self.calls.append((cmd, kw.get("input")))
        return subprocess.CompletedProcess(cmd, self.code, self.out, "")


def test_a_secret_reference_is_read_from_the_env_or_the_keychain():
    assert secret_refs.resolve("env:SF_URL", env={"SF_URL": ACCESS + "\n"}) == ACCESS
    with pytest.raises(secret_refs.SecretError, match="not set"):
        secret_refs.resolve("env:SF_URL", env={})
    run = FakeRun(out=ACCESS)
    assert secret_refs.resolve("keychain:sf-home", run=run, platform="darwin") == ACCESS
    assert run.calls[0][0][:2] == ["security", "find-generic-password"]
    assert secret_refs.resolve("keychain:sf-home", run=FakeRun(out=ACCESS), platform="linux") == ACCESS
    with pytest.raises(secret_refs.SecretError, match="no secret 'sf-home'"):
        secret_refs.resolve("keychain:sf-home", run=FakeRun(code=44), platform="darwin")


def test_store_sends_the_value_on_stdin_not_in_argv():
    for platform in ("darwin", "linux"):
        run = FakeRun()
        secret_refs.store("keychain:sf-home", ACCESS, run=run, platform=platform)
        (cmd, stdin), = run.calls
        assert ACCESS not in " ".join(cmd) and ACCESS in stdin
    with pytest.raises(secret_refs.SecretError, match="cannot store env:X"):
        secret_refs.store("env:X", ACCESS)
    with pytest.raises(secret_refs.SecretError, match="quote"):
        secret_refs.store("keychain:x", 'https://a:b"@c', run=FakeRun())


def test_a_keychain_reference_can_name_the_service_and_the_account():
    """keychain:SERVICE/ACCOUNT reads an item that another tool stored, as it is. keychain:NAME stays account
    bookbot."""
    run = FakeRun(out=ACCESS)
    assert secret_refs.resolve("keychain:my-books-simplefin/access-url", run=run, platform="darwin") == ACCESS
    assert run.calls[-1][0] == ["security", "find-generic-password", "-s", "my-books-simplefin", "-a", "access-url",
                                "-w"]
    secret_refs.resolve("keychain:sf-home", run=run, platform="darwin")
    assert run.calls[-1][0] == ["security", "find-generic-password", "-s", "sf-home", "-a", "bookbot", "-w"]
    secret_refs.resolve("keychain:my-books-simplefin/access-url", run=run, platform="linux")
    assert run.calls[-1][0] == ["secret-tool", "lookup", "service", "my-books-simplefin", "account", "access-url"]
    store = FakeRun()
    secret_refs.store("keychain:svc/acct", ACCESS, run=store, platform="darwin")
    assert store.calls[0][1].startswith('add-generic-password -U -s "svc" -a "acct" -w ')
    for bad in ("keychain:/acct", "keychain:svc/", 'keychain:s"vc/a', "keychain:svc\nadd/x"):
        with pytest.raises(secret_refs.SecretError):
            secret_refs.resolve(bad, run=FakeRun(out=ACCESS), platform="darwin")
        with pytest.raises(secret_refs.SecretError):
            secret_refs.store(bad, ACCESS, run=FakeRun(), platform="darwin")
    with pytest.raises(secret_refs.SecretError, match="no secret 'svc/acct'"):
        secret_refs.resolve("keychain:svc/acct", run=FakeRun(code=44), platform="darwin")
    from pydantic import TypeAdapter

    from bookbot.api import SecretRef

    assert TypeAdapter(SecretRef).validate_python("keychain:svc/acct") == "keychain:svc/acct"


def test_a_setup_token_and_an_access_url_are_masked():
    token = token_for("https://bridge.example.org/simplefin/claim/DEMO-0001-ABCDEF")
    for text in (f"token {token} was refused", f'{{"alerts": ["{token}"]}}', f"GET {ACCESS}/accounts: 500",
                 "access url user-9f2c:pw-71ab0c3d5e@bridge.example.org/simplefin"):
        out = redact(text)
        assert token not in out and "pw-71ab0c3d5e" not in out and "***" in out
    assert redact("aHR0cHM6") == "aHR0cHM6"  # Too short to be a URL.


# A web firewall in front of the server, and what a request says about the person.


class _Echo(http.server.BaseHTTPRequestHandler):
    """Answers with `answer`, and keeps the headers that really came."""

    answer = (200, b"{}")
    seen: list[dict[str, str]] = []

    def _reply(self):
        _Echo.seen.append(dict(self.headers.items()))
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        status, body = _Echo.answer
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _reply  # noqa: N815

    def log_message(self, *args):
        pass


@pytest.fixture
def local(monkeypatch):
    """A local server. `claim` and `fetch` reach it by the real urllib_http, although they ask for https."""
    server = http.server.HTTPServer(("127.0.0.1", 0), _Echo)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Echo.seen, _Echo.answer = [], (200, b"{}")
    base = f"http://127.0.0.1:{server.server_port}"

    def http_function(req: HttpRequest) -> HttpResponse:
        parts = urllib.parse.urlsplit(req.url)
        return urllib_http(HttpRequest(req.method, f"{base}{parts.path}", req.headers, req.body, 5))

    yield http_function
    server.shutdown()
    server.server_close()


def test_each_request_names_the_program_and_nothing_about_the_person(local):
    for req in (HttpRequest("GET", "https://x/a"), HttpRequest("POST", "https://x/a", {}, b""),
                HttpRequest("GET", "https://x/a", {"User-agent": "someone", "Accept": "application/json"})):
        local(req)
    assert [h["User-Agent"] for h in _Echo.seen] == [f"bookbot/{bookbot.__version__}"] * 3
    assert not any(k.lower() in ("from", "referer", "x-forwarded-for", "cookie") for h in _Echo.seen for k in h)
    host = computer.node().lower()
    assert not any(v and v in " ".join(h.values()).lower() for h in _Echo.seen for v in (
        host if len(host) > 3 else "", f"python-urllib/{sys.version_info[0]}"))


SECRET = "TOKEN-5d1c7a"
CLAIM = token_for(f"https://bridge.example.org/simplefin/claim/{SECRET}")


@pytest.mark.parametrize("body", [b"error code: 1010", b"Error code: 1020\n", b"<!DOCTYPE html><html><body>Blocked",
                                  b"\n<html lang='en'><head><title>Attention Required!</title>",
                                  b"<!-- x --><HTML>denied</HTML>"])
def test_a_claim_that_a_web_firewall_blocks_says_to_keep_the_token(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "blocked this program" in text and "probably still good" in text and "do not make another" in text
    assert "claimed before" not in text and SECRET not in text and CLAIM not in text and "Blocked" not in text


@pytest.mark.parametrize("body", [b"Forbidden", b"", b'{"error": "claimed"}', b"error code: 10", b"error code: 10101",
                                  b"error code: 2010"])
def test_another_403_keeps_the_warning_about_the_token(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError, match="claimed before.*someone else may have"):
        claim(CLAIM, HOSTS, http=local)


def test_a_fetch_that_a_web_firewall_blocks_does_not_ask_for_a_new_token(tmp_path):
    for body, says in ((b"error code: 1010", "do not make a new setup token"), (b"Forbidden", "simplefin.claim")):
        http = FakeHttp(HttpResponse(403, body))
        snap = SimpleFIN(http=http).fetch(ctx(tmp_path / says[:4]))
        (alert,) = SimpleFIN().normalize(snap, opts()).alerts
        assert says in alert and "1010" not in alert and "1010" not in snap.to_json()


@pytest.mark.parametrize("status", [400, 404, 429, 500, 503])
def test_no_message_of_a_failed_claim_has_the_token_or_the_body(local, status):
    _Echo.answer = (status, f"no {SECRET}\nline two\n".encode() * 50)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    assert str(e.value) == f"the claim failed (HTTP {status})"


@pytest.mark.parametrize("path", [f"/claim/{SECRET} x", f"/claim/{SECRET}\x01", f"/claim/{SECRET}\u00e9"])
def test_a_url_that_python_refuses_gives_no_part_of_it(path):
    """The text of http.client.InvalidURL holds the whole path."""
    with pytest.raises(SimpleFINError) as e:
        urllib_http(HttpRequest("GET", f"http://127.0.0.1:9{path}", {}, None, 1))
    assert SECRET not in str(e.value) and e.value.__cause__ is None and "127.0.0.1 failed" in str(e.value)


@pytest.mark.parametrize("body", [
    b"<head><title>Denied</title></head><body>Blocked</body>", b"\xef\xbb\xbf\r\n<BODY class='x'>Blocked</BODY>",
    b"<!-- a --><!-- b -->\n<title>403 Forbidden</title><center>nginx", b"<?xml version='1.0'?><head/><h1>Blocked</h1>",
    b"<h1>Access denied</h1>"])
def test_a_page_with_no_html_element_is_a_page_of_a_firewall_too(local, body):
    """HTML lets a page leave out <html>, <head> and <body>."""
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "do not make another" in text and "claimed before" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "Blocked", "Denied", "nginx"))


@pytest.mark.parametrize("body", [
    b'{"error": "no <body> given"}', b"the token is in the <head> of the letter", b"<error>claimed</error>",
    b"<header>x</header>", b"<!-- " * 5000, b"<!-- x -->" * 5000 + b"claimed"])
def test_an_answer_with_a_tag_in_it_is_not_a_page(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError, match="claimed before"):
        claim(CLAIM, HOSTS, http=local)


@pytest.mark.parametrize("body", [
    b"<main><h1>403 Forbidden</h1><p>Blocked</p></main>", b"<section><p>Blocked</section>", b"<p>Blocked",
    b"<header><h1>Blocked</h1></header>", b"<!-- x --><noscript>Blocked</noscript>",
    b"Denied by the proxy\n<html>Blocked</html>", b"Denied <html lang='en'><head><title>x</title></head>",
    b'{"error": "error code: 1010"}'])
def test_a_page_that_starts_with_any_part_of_html_is_a_page(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "do not make another" in text and "claimed before" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "Blocked", "Denied"))


@pytest.mark.parametrize("body", [
    b'{"error": "expected <html>"}', b'\xef\xbb\xbf \n{"error":\n"<html><head></head><body><h1>x</h1></body></html>"}',
    b'["<!DOCTYPE html>"]', b'"<html><body>"', b"expected <html>", b"<errors><error>claimed</error></errors>"])
def test_json_or_text_that_names_a_tag_is_an_answer_of_the_server(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError, match="claimed before") as e:
        claim(CLAIM, HOSTS, http=local)
    assert SECRET not in str(e.value) and "<" not in str(e.value)


@pytest.mark.parametrize("body", [b"<html" * 200000 + b"x", b"[" + b"<html " * 200000, b"x " + b"<header " * 200000])
def test_a_long_answer_of_half_tags_is_no_page_and_takes_no_time(body):
    assert blocked(body) is False


@pytest.mark.parametrize("body", [
    b"[proxy] Access denied\n<!DOCTYPE html><html><head><title>403</title></head><body>Blocked</body></html>",
    b"[proxy] Access denied <html><head><title>403</title></head><body>Blocked</body></html>",
    b"{proxy} Access denied\n<!DOCTYPE html>\n<html><body>Blocked</body></html>",
    b"<header><p>Access denied</p></header><main><p>Please try again</p></main>",
    b"<header>Access denied<main>Please try again", b"<address>Blocked</address><p>Denied",
    b"<blockquote>Blocked</blockquote>"])
def test_a_page_behind_a_line_of_a_proxy_or_with_a_header_is_a_page(local, body):
    """A bracket does not make a text JSON."""
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "do not make another" in text and "claimed before" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "Blocked", "Denied", "denied", "proxy"))


@pytest.mark.parametrize("body", [
    b'[{"error": "claimed"}, "<html><body><p>x</p></body></html>"]', b"[proxy] the token was claimed", b"[" * 60000,
    b'{"error": "<!DOCTYPE html><html><body>' + b"x" * 70000 + b'"}', b'{"error": "a <html><body> page",}', b"null",
    b"<error><message>claimed</message></error>"])
def test_json_and_text_with_a_bracket_are_an_answer_of_the_server(body):
    assert blocked(body) is False


XML = b'<?xml version="1.0" encoding="UTF-8"?>\n'


@pytest.mark.parametrize("body", [
    XML + b"<error><p>Token already claimed</p></error>", b"<error><p>Token already claimed</p></error>",
    XML + b"<error><section>Token already claimed</section></error>",
    b"<error>\n<section><p>Token already claimed</p></section>\n</error>", XML + b"<p>Token already claimed</p>",
    XML + b"<!-- x --><errors><error><div><p>Token already claimed</p></div></error></errors>",
    b"<!DOCTYPE error>\n<error>\n<main><h1>Token already claimed</h1></main></error>",
    b"[proxy] refused\n<error>\n<div><p>Token already claimed</p></div>\n</error>",
    b"<e:error xmlns:e='x'><body><p>Token already claimed</p></body></e:error>"])
def test_xml_is_an_answer_of_the_server_whatever_its_elements_are_called(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "claimed before" in text and "revoke it" in text and "probably still good" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "already claimed", "<"))


PAGE = b"<main><h1>403 Forbidden</h1><p>Blocked</p></main>"


@pytest.mark.parametrize("body", [
    b"[proxy] Access denied\n" + PAGE, b"[proxy] Access denied " + PAGE, b"{proxy} Access denied\r\n  " + PAGE,
    b"403 Forbidden\n<head><title>403</title></head>\n<body>Blocked</body>", b"Denied\n<center><b>Blocked</b></center>",
    b"403 Forbidden\n<title>Blocked</title>", b"Denied\n<h1>Blocked</h1>\n<p>Blocked",
    b"Denied\n<div class='x'><p>Blocked</p></div>", b"Denied\n<header><p>x</p></header><main>Blocked</main>",
    b"Denied\n<body>" + b"x" * 70000, XML + b"<!DOCTYPE html><html><body>Blocked</body></html>",
    XML + b'<html xmlns="http://www.w3.org/1999/xhtml"><body>Blocked</body></html>',
    b"<proxy01> says no\n<!DOCTYPE html><html><body>Blocked</body></html>", b"error code: 1010\n<error>x</error>"])
def test_a_page_with_no_html_element_behind_a_line_of_a_proxy_is_a_page(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "do not make another" in text and "claimed before" not in text and "revoke" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "Blocked", "Denied", "denied", "proxy"))


@pytest.mark.parametrize("body", [
    b"the token was claimed; write it in the <main> part of the form", b"Forbidden\nsee the <head> and the <body>",
    b"Token already claimed\n<b>Make a new one</b>", b'{"error": "a <main><h1>x</h1></main> page",}',
    b'{"error": "[proxy] denied\\n<main><h1>x</h1></main>"}', b"Token already claimed </main>",
    b"x\n" + b"<div " * 200000, b"x\n" + b"<div>" * 200000 + b"y", b"x" + b"</p>" * 200000])
def test_a_refusal_that_names_a_tag_is_no_page_and_takes_no_time(body):
    assert blocked(body) is False


EXAMPLE = b"<main><p>Success</p></main>"


@pytest.mark.parametrize("body", [
    b"Token already claimed: expected '" + EXAMPLE + b"' in your application.",
    b"Token already claimed: expected '<div><p>Success</p></div>' in your application.",
    b'Token already claimed: expected "' + EXAMPLE + b'".', b"Token already claimed: expected " + EXAMPLE + b" here",
    b"Token already claimed. The answer was\n" + EXAMPLE + b"\nin your application",
    b"403 Forbidden\nToken already claimed: expected '" + EXAMPLE + b"'",
    b"403 Forbidden: expected '" + EXAMPLE + b"' in your application",
    b"Refused: expected '<html><body>Success</body></html>' in your application",
    b"Refused: expected `<h2>Success</h2><p>x</p>` in your application",
    "Refused: expected “<main><p>x</p></main>” in it".encode(), b"Put <div><p>the token</p></div> in your application",
    b"Token already claimed: expected '" + EXAMPLE + b"' " + b"x" * 70000])
def test_an_example_of_html_in_a_refusal_is_no_page(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "claimed before" in text and "revoke it" in text and "probably still good" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "Success", "<"))


@pytest.mark.parametrize("size", [100, 65535, 65536, 70000])
@pytest.mark.parametrize("start", [
    b"<proxy01> says no\n<!DOCTYPE html><html><body>Blocked", b"<proxy01> says no\n<html><body>Blocked",
    b"<proxy01> says no</proxy01>\n<!DOCTYPE html><html><body>Blocked", b"403 Forbidden\n<div class='x'>Blocked"])
def test_the_length_of_a_page_does_not_change_what_it_is(start, size):
    end = b"</div>" if b"<div" in start else b"</body></html>"
    body = start + b"x" * (size - len(start) - len(end)) + end
    assert len(body) == size and blocked(body) is True


@pytest.mark.parametrize("size", [100, 65535, 65536, 70000])
@pytest.mark.parametrize("start, end", [
    (b"<error>claimed ", b"</error>"), (b"<error><![CDATA[\n<!DOCTYPE html><html>", b"</html>]]></error>"),
    (b"<error>\n<html><body>", b"</body></html></error>"), (b'{"error": "\\n<!DOCTYPE html><html>', b'"}'),
    (XML + b"<error><p>", b"</p></error>")])
def test_the_length_of_an_answer_does_not_make_it_a_page(start, end, size):
    body = start + b"x" * (size - len(start) - len(end)) + end
    assert len(body) == size and blocked(body) is False


SIBLINGS = b"<h2>Forbidden</h2><p>Access denied</p>"


@pytest.mark.parametrize("body", [
    SIBLINGS, b"403 Forbidden\n" + SIBLINGS, b"403 Forbidden\n<div class=\"blocked\">Access denied</div>",
    b"HTTP/1.1 403 Forbidden\r\nServer: x\r\n\r\n" + SIBLINGS, b"403 Forbidden " + SIBLINGS,
    b"Forbidden\r\n<p>Denied</p>",
    b"Error 403: Forbidden\n\n<h3>Blocked</h3>\n<ul><li>x</li></ul>", b"403 Forbidden\n<p>Blocked",
    b"403 Forbidden\nYour request was blocked.\n" + SIBLINGS, b"[proxy] Access denied " + SIBLINGS,
    b"403 Forbidden\n<span>Blocked</span>", b"403 Forbidden\n" + XML + b"<!DOCTYPE html><html><body>x</body></html>",
    b"[proxy] Access denied " + PAGE + b"\nRequest 123"])
def test_the_parts_of_a_page_after_a_status_line_are_a_page(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "do not make another" in text and "claimed before" not in text and "revoke" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "Blocked", "Denied", "denied", "proxy"))


@pytest.mark.parametrize("body", [
    b"403 Forbidden", b"403 Forbidden\nToken already claimed", b"403 Forbidden\n<main> is the part for the token",
    b"403 Forbidden\nsee the <h2> and the <p>", b"403 Forbidden\n<error><p>claimed</p></error>",
    b"403 Forbidden\n" + XML + b"<error><p>x</p></error>", b"403 Forbidden\n" + XML + b"<p>claimed</p>",
    b'403 Forbidden\n{"error": "' + SIBLINGS + b'"}', b"403 Forbidden\n<header>x</header>",
    b"Denied\n" + XML + b"<p>claimed</p>"])
def test_a_status_line_does_not_make_an_answer_of_the_server_a_page(body):
    assert blocked(body) is False


DOCUMENT = (b"<!DOCTYPE html>\n<html><head><title>403 Forbidden</title></head><body><h1>Access Denied</h1></body>"
            b"</html>")


@pytest.mark.parametrize("body", [
    b"[firewall] Blocked: compromised IP reputation\n" + DOCUMENT, b"403 Forbidden (compromised host)\n" + DOCUMENT,
    b"403 Forbidden (compromised host) " + DOCUMENT, b"403 Forbidden\nReason: compromised host\n\n" + DOCUMENT,
    b"HTTP/1.1 403 Forbidden\r\nX-Reason: compromised host\r\n\r\n" + DOCUMENT,
    b"[proxy] Denied: this address was already used by a bot\n" + DOCUMENT + b"\n<!-- a comment -->\n",
    b"403 Forbidden (compromised host)\n<!DOCTYPE html><html><body>Blocked",
    b"403 Forbidden (compromised host)\n<html><body>" + b"x" * 70000 + b"</body></html>"])
def test_a_document_after_a_line_of_a_firewall_is_a_page_whatever_the_line_says(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "do not make another" in text and "claimed before" not in text and "revoke" not in text
    assert not any(x in text for x in (SECRET, CLAIM, "compromised", "Denied"))


@pytest.mark.parametrize("body", [
    b"Token already claimed. The answer was\n" + DOCUMENT + b"\nin your application",
    b"403 Forbidden\nToken compromised\n" + DOCUMENT, b"403 Forbidden\nAlready claimed. Example:\n" + DOCUMENT,
    b"403 Forbidden (compromised): expected '" + DOCUMENT + b"' in your application",
    b"403 Forbidden\nIt was compromised. Send\n" + DOCUMENT + b"\nin your application",
    b"Forbidden: already claimed\n" + DOCUMENT, b"It was redeemed\n" + DOCUMENT,
    b'{"error": "blocked: compromised host ' + DOCUMENT + b'",}'])
def test_a_document_in_a_text_about_the_token_is_no_page(local, body):
    _Echo.answer = (403, body)
    with pytest.raises(SimpleFINError) as e:
        claim(CLAIM, HOSTS, http=local)
    text = str(e.value)
    assert "claimed before" in text and "revoke it" in text and "probably still good" not in text


@pytest.mark.parametrize("start", [b"403", b"HTTP", b"error", b"status code", b"403 forbidden", b"access", b"request",
                                   b"403\n" * 4 + b"403", b"HTTP/1.1 403\n", b"403 (compromised host)\n"])
@pytest.mark.parametrize("part", [b" ", b"\t", b"-", b":", b"()", b"403\n", b"\n", b"error  ", b"a:"])
def test_a_status_line_of_any_length_takes_no_time(start, part):
    """The time goes up with the length of the answer, not with its square (that is 40 seconds for one of these)."""
    body = start + (part * 65530)[:65530 - len(start)] + b"x"
    began = time.perf_counter()
    blocked(body)
    assert time.perf_counter() - began < 1


@pytest.mark.parametrize("part", [b"<?xml ", b"<?", b"'<div>", b"the <div>", b"403 ", b"\n", b"claimed ", b"<!doctype ",
                                  b"<proxy> ", b"access denied ", b"</x ", b"a:\n", b"error "])
def test_a_long_answer_of_any_one_part_takes_no_time(part):
    for start in (b"", b"403 Forbidden\n", b"HTTP/1.1 403\n", b"x "):
        began = time.perf_counter()
        blocked(start + part * 100000)
        assert time.perf_counter() - began < 5
