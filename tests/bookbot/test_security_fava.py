"""The Fava surface: local requests only, no proxy, writes off by default, and no trigger from the request."""

import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fava.application import create_app

from bookbot import builtin, checks, ops  # noqa: F401
from bookbot.fava.guard import PROXY_HEADERS, check, household
from bookbot.fava.ops_ext import WRITES_ENV
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
LOCAL = {"Host": "127.0.0.1:5000"}
POST = LOCAL  # `json=` sets Content-Type: application/json, as the page script does.
SOURCES = "pipeline:\n  command: [sh, -c, 'echo {trigger} > ran.txt']\nsteps:\n  - {id: a, run: [x]}\n"


def req(host, **headers):
    return SimpleNamespace(host=host, headers=headers)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:5000", "localhost", "LOCALHOST:5000", "[::1]", "[::1]:8080"])
def test_a_local_host_passes(host):
    assert check(req(host), False) is None


@pytest.mark.parametrize("host", [
    "[::1].evil.com", "[::1]evil.com", "[::1]:5000.evil.com", "localhost:5000@evil.com", "localhost.evil.com",
    "127.0.0.1.evil.com", "evil.com", "127.0.0.1:", "127.0.0.1:5000:1", "localhost:abc", "127.0.0.1\n", " localhost",
    "127.0.0.2", "", None])
def test_a_host_that_only_starts_like_a_local_one_is_refused(host):
    assert check(req(host), False) == "bad host"


@pytest.mark.parametrize("header", ["Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP"])
def test_a_request_through_a_proxy_is_refused(header):
    assert check(req("127.0.0.1:5000", **{header: "203.0.113.9"}), False) == "request through a proxy"
    post = req("127.0.0.1:5000", **{header: "", "X-A": "1"})  # An empty value is still the header of a proxy.
    assert check(post, True, "X-A", "1") == "request through a proxy"


def make_client(tmp_path, books_extra=""):
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    with (repo / "books.yaml").open("a") as f:
        f.write(books_extra)
    (repo / "sources.yaml").write_text(SOURCES)
    main = repo / "biz" / "main.beancount"
    main.write_text(main.read_text() + '\n2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"\n')
    app = create_app([str(main)])
    app.testing = True
    slug = next(iter(app.config["LEDGERS"].ledgers_by_slug)) if hasattr(app.config.get("LEDGERS"), "ledgers_by_slug") else "biz"
    c = app.test_client()
    c.base, c.repo = f"/{slug}/extension/BookbotOps", repo
    return c


def wait_for(path):
    for _ in range(200):
        if path.exists():
            return path.read_text().strip()
        time.sleep(0.1)
    return None


REAL = {"name": "pipeline.run", "input": {"dry_run": False}, "confirm": "REFRESH"}


def test_the_endpoints_refuse_a_proxy_and_a_host_trick(tmp_path):
    c = make_client(tmp_path)
    assert c.get(f"{c.base}/operations", headers=LOCAL).status_code == 200
    assert c.get(f"{c.base}/operations", headers={**LOCAL, "X-Forwarded-For": "203.0.113.9"}).status_code == 403
    assert c.get(f"{c.base}/operations", headers={"Host": "127.0.0.1.evil.example"}).status_code == 403
    assert c.get(f"{c.base}/ui_config", headers=LOCAL).status_code == 200
    assert c.get(f"{c.base}/ui_config", headers={**LOCAL, "X-Forwarded-For": "203.0.113.9"}).status_code == 403
    assert c.get(f"{c.base}/ui_config", headers={"Host": "127.0.0.1.evil.example"}).status_code == 403
    body = {"name": "check.all", "input": {"commands": False}}
    assert c.post(f"{c.base}/run", headers={**POST, "X-Real-IP": "203.0.113.9"}, json=body).status_code == 403
    assert c.post(f"{c.base}/run", headers=POST, json=body).status_code == 200


def test_writes_are_off_by_default(tmp_path):
    c = make_client(tmp_path)
    listing = c.get(f"{c.base}/operations", headers=LOCAL).get_json()
    assert listing["writes"] is False
    assert {o["confirm"] for o in listing["operations"]} == {""}  # No word to read.
    dry = c.post(f"{c.base}/run", headers=POST, json={"name": "pipeline.run"})
    assert dry.status_code == 200 and dry.get_json()["started"] is False  # A dry run still works.
    r = c.post(f"{c.base}/run", headers=POST, json=REAL)
    assert r.status_code == 403 and "fava: {writes: true}" in r.get_json()["error"]
    time.sleep(0.5)
    assert not (c.repo / "ran.txt").exists()


def test_books_yaml_turns_the_writes_on_and_the_env_variable_turns_them_off(tmp_path, monkeypatch):
    c = make_client(tmp_path, "\nfava:\n  writes: true\n")
    listing = c.get(f"{c.base}/operations", headers=LOCAL).get_json()
    assert listing["writes"] is True
    assert {o["name"]: o["confirm"] for o in listing["operations"]}["pipeline.run"] == "REFRESH"
    monkeypatch.setenv(WRITES_ENV, "0")
    assert c.get(f"{c.base}/operations", headers=LOCAL).get_json()["writes"] is False
    assert c.post(f"{c.base}/run", headers=POST, json=REAL).status_code == 403
    assert not (c.repo / "ran.txt").exists()
    monkeypatch.setenv(WRITES_ENV, "1")  # Only 0 is a switch. Any other value leaves books.yaml in charge.
    assert c.post(f"{c.base}/run", headers=POST, json=REAL).get_json()["started"] is True
    assert wait_for(c.repo / "ran.txt") == "api"


def test_the_env_variable_cannot_turn_the_writes_on(tmp_path, monkeypatch):
    c = make_client(tmp_path)
    monkeypatch.setenv(WRITES_ENV, "1")
    assert c.post(f"{c.base}/run", headers=POST, json=REAL).status_code == 403


@pytest.mark.parametrize(("surface", "trigger"), [("ui", "button"), ("api", "api")])
def test_the_request_cannot_set_the_trigger(tmp_path, surface, trigger):
    """A step can be kept for some triggers (`triggers:`). A request that says trigger="cli" must not get them."""
    c = make_client(tmp_path, "\nfava:\n  writes: true\n")
    body = {**REAL, "input": {"dry_run": False, "trigger": "cli"}, "surface": surface}
    assert c.post(f"{c.base}/run", headers=POST, json=body).get_json()["started"] is True
    assert wait_for(c.repo / "ran.txt") == trigger


# The stricter rules of the household server (test_household_security.py has the whole server)


GOOD = {"Host": "127.0.0.1:5077", "Origin": "http://127.0.0.1:5077", "Sec-Fetch-Site": "same-origin"}


def test_the_rules_of_the_household_server():
    assert household(GOOD, 5077, post=True) is None and household(GOOD, 5078, post=True) == "bad host"
    for missing, why in (("Host", "bad host"), ("Origin", "bad origin"), ("Sec-Fetch-Site", "cross-site request")):
        assert household({k: v for k, v in GOOD.items() if k != missing}, 5077, post=True) == why
    assert household({**GOOD, "Origin": "http://localhost:5077"}, 5077, post=True) == "bad origin"
    assert household({**GOOD, "Sec-Fetch-Site": "same-site"}, 5077, post=True) == "cross-site request"
    assert household({"Host": "127.0.0.1:5077"}, 5077, post=False) is None  # curl, and an address that is typed.
    assert household({**GOOD, "Sec-Fetch-Site": "Cross-Site"}, 5077, post=False) == "cross-site request"


# What proxies, tunnels and gateways send, from their own docs, and not from the list of the guard.
SENT_BY_PROXIES = (
    *PROXY_HEADERS, "Via", "X-Forwarded-Proto", "X-Forwarded-Port", "X-Forwarded-Server", "X-Forwarded-Prefix",
    "X-Forwarded-Ssl", "X-Forwarded-Scheme", "X-Forwarded-Uri", "X-Forwarded-User", "X-Forwarded-By", "X-Forwarded",
    "X-Original-Host", "X-Original-URL", "X-Original-URI", "X-Original-Forwarded-For", "X-Rewrite-URL", "X-Real-Port",
    "X-Client-IP", "X-Cluster-Client-IP", "True-Client-IP", "CF-Connecting-IP", "CF-Ray", "Fly-Client-IP",
    "Fastly-Client-IP", "Tailscale-User-Login", "X-Envoy-External-Address", "X-Amzn-Trace-Id", "X-Azure-ClientIP",
    "CloudFront-Viewer-Address", "CDN-Loop")


@pytest.mark.parametrize("header", SENT_BY_PROXIES)
def test_each_header_of_a_proxy_is_refused_in_any_case(header):
    for name in (header, header.lower(), header.upper()):
        for post in (True, False):
            for value in ("", "203.0.113.9"):
                assert household({**GOOD, name: value}, 5077, post=post) == "request through a proxy", name


def test_a_header_of_a_browser_is_no_proxy():
    sent = ("Accept", "Accept-Encoding", "Accept-Language", "Cache-Control", "Connection", "Content-Type", "Cookie",
            "DNT", "If-None-Match", "Pragma", "Priority", "Referer", "Sec-CH-UA", "Sec-Fetch-Dest", "Sec-Fetch-Mode",
            "Sec-GPC", "Upgrade-Insecure-Requests", "User-Agent", "X-Bookbot-CSRF", "X-Requested-With")
    assert household({**GOOD, **dict.fromkeys(sent, "x")}, 5077, post=True) is None
