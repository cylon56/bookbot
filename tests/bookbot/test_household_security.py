"""The security wall of the household server: what no request may do. Fava behind it answers GET only; a POST of
bookbot needs the exact origin, the session and its CSRF value; the read-only mode changes nothing at all; and no
answer holds a secret, a path or bank text. The helpers are those of test_household_wsgi.py."""

import base64
import html
import http.client
import importlib.util
import io
import json
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import pytest

from bookbot.connectors import secrets as secret_refs
from bookbot.connectors import simplefin
from bookbot.fava import household_wsgi
from bookbot.fava.household_actions import ALLOWLIST, SERVER_KEYS, SIMPLEFIN_SECRET, Refusal

_spec = importlib.util.spec_from_file_location("household_helpers", Path(__file__).with_name("test_household_wsgi.py"))
assert _spec is not None and _spec.loader is not None
helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(helpers)
Browser, files, git, make_books, refused = (helpers.Browser, helpers.files, helpers.git, helpers.make_books,
                                            helpers.refused)
ORIGIN, PORT, BOOK = helpers.ORIGIN, helpers.PORT, helpers.BOOK
SLUG = "demo-household-invented-data"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def root(tmp_path):
    return make_books(tmp_path / "home")


@pytest.fixture
def web(root):
    return Browser(root)


def state(root: Path) -> tuple:
    """Each file of the folder, with those of .git, and HEAD."""
    return files(root), git(root, "rev-parse", "HEAD")


class NoBody:
    """A request body that nothing may read."""

    def read(self, *args):
        raise AssertionError("the body was read")

    readline = readlines = __iter__ = read


def status_of(app, environ: dict) -> str:
    """The status of an answer to a WSGI environment made by hand."""
    said: list[str] = []
    list(app(environ, lambda status, headers, exc=None: said.append(status)))
    return said[0]


UNREAD = {"wsgi.input": NoBody(), "CONTENT_LENGTH": "20", "CONTENT_TYPE": "application/json"}


# The wall in front of Fava


def fava_routes(web) -> list[tuple[str, set[str]]]:
    """(an address, its methods) of each rule in the url_map of the Fava app."""
    values = {"bfile": SLUG, "name": "Assets:Cash", "report_name": "journal", "aggregation_key": "account",
              "extension_name": "FavaDashboards", "endpoint": "v1_render_panel", "result_format": "csv",
              "page_slug": "filters", "filename": "app.js"}
    adapter = web.app.fava.url_map.bind("127.0.0.1")
    out = []
    for rule in web.app.fava.url_map.iter_rules():
        given = {k: values[k] for k in rule.arguments}
        method = next(iter(sorted(rule.methods - {"HEAD", "OPTIONS"})), "GET")
        out.append((urllib.parse.unquote(adapter.build(rule.endpoint, given, method=method)), set(rule.methods)))
    return out


@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_no_route_of_fava_takes_anything_but_a_get(root, mode):
    web = Browser(root, mode)
    web.get(f"/{SLUG}/journal/")  # The first load.
    before = state(root)
    routes = fava_routes(web)
    assert len(routes) > 40 and sum(bool(m & {"PUT", "POST", "DELETE"}) for _, m in routes) >= 8
    for path, methods in routes:
        for method in sorted((methods | {"POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}) - {"GET"}):
            answer = web.client.open(path, method=method, base_url=ORIGIN, headers=web.headers()
                                     if mode == "household" else web.local, json={"panel": {}, "file_path": "x"})
            assert answer.status_code == 403, (method, path)
    assert state(root) == before


BLOCKED = ("editor", "import", "api/source", "api/source_slice", "api/extract", "api/imports")


@pytest.mark.parametrize("spelling", [
    "/{b}/{p}/", "/{b}/{p}", "//{b}//{p}//", "/{b}/./{p}/", "/{b}/x/../{p}/", "/x/../{b}/{p}/", "/{b}/{e}/",
    "/{b}%2f{p}/",
    "/{b}/%2e/{p}/", "/{b}/x/%2e%2e/{p}/", "/{b}/{ee}/", "/{b}\\{p}/", "/{b}/{u}/", "/other-book/{p}/", "/{b}/{p}/x",
    "/{b}/{p}?filename=x", "/{b}/{p}%2f"])
@pytest.mark.parametrize("page", BLOCKED)
def test_no_spelling_gets_past_the_blocked_pages(web, spelling, page):
    """The path as a client can send it, through the decoding of a WSGI server (one time, with %2F kept)."""
    first = "".join(f"%{ord(c):02x}" for c in page.split("/")[0])
    rest = page[len(page.split("/")[0]):]
    raw = spelling.format(b=SLUG, p=page, e=first + rest, ee=first.replace("%", "%25") + rest, u=page.upper())
    path, _, query = raw.partition("?")
    seen = []
    web.app.fava = lambda environ, start: seen.append(environ["PATH_INFO"]) or [b""]
    for decoded in {urllib.parse.unquote(path), "%2F".join(map(urllib.parse.unquote, path.split("%2f")))}:
        environ = {"REQUEST_METHOD": "GET", "SCRIPT_NAME": "", "PATH_INFO": decoded, "QUERY_STRING": query,
                   "HTTP_HOST": f"127.0.0.1:{PORT}", "SERVER_NAME": "x", "SERVER_PORT": "1", "wsgi.url_scheme": "http",
                   "SERVER_PROTOCOL": "HTTP/1.1", "wsgi.input": NoBody()}
        assert status_of(web.app, environ) == "403 FORBIDDEN" and seen == [], (raw, seen)


IMPORTER = """import datetime
from pathlib import Path

from beangulp import Importer


class Bank(Importer):
    def said(self, hook, value):
        with open(Path(__file__).with_name("called.txt"), "a", encoding="utf-8", newline="\\n") as out:
            out.write(hook + "\\n")
        return value

    def identify(self, filepath):
        return self.said("identify", True)

    def account(self, filepath):
        return self.said("account", "Assets:Bank:Checking")

    def date(self, filepath):
        return self.said("date", datetime.date(2026, 12, 1))

    def filename(self, filepath):
        return self.said("filename", "statement.csv")

    def extract(self, filepath, existing):
        return self.said("extract", [])


CONFIG = [Bank()]
"""


@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_the_list_of_the_files_to_import_runs_no_importer(root, mode):
    """Fava asks each importer of the books about each file of the import folders for `api/imports`. An importer is
    code, so no GET reaches it, in either mode."""
    book = root / BOOK
    (book / "importers.py").write_text(IMPORTER, encoding="utf-8", newline="\n")
    (book / "to-import").mkdir()
    (book / "to-import/statement.csv").write_text("a,b\n", encoding="utf-8", newline="\n")
    main = book / "main.beancount"
    main.write_text(main.read_text(encoding="utf-8") + '\n2026-01-01 custom "fava-option" "import-config" '
                    '"importers.py"\n2026-01-01 custom "fava-option" "import-dirs" "to-import"\n', encoding="utf-8",
                    newline="\n")
    web, called = Browser(root, mode), book / "called.txt"
    assert web.get(f"/{SLUG}/journal/").status_code == 200
    for page in ("api/imports", "api/imports/", "api/imports/x", "api/imports?filename=x", "api/%69mports",
                 "api/IMPORTS", "x/../api/imports", "api//imports"):
        answer = web.get(f"/{SLUG}/{page}")
        assert answer.status_code == 403 and answer.get_json()["code"] == "not-allowed", page
    assert not called.exists()
    behind = web.app.fava.test_client().get(f"/{SLUG}/api/imports", headers=web.local)  # So the test sees a call.
    assert behind.status_code == 200 and "statement.csv" in behind.get_data(as_text=True)
    assert {"identify", "account"} <= set(called.read_text(encoding="utf-8").split())


def test_the_pages_that_fava_may_show_still_open(web):
    for page in ("journal/", "income_statement/", "account/Assets:Cash/", "api/changed", "api/journal", "errors/",
                 "extension/FavaDashboards/", "extension/FavaDashboards/v2_ledger",
                 "extension/FavaDashboards/v2_config",
                 "extension_js_module/FavaDashboards.js", "help/filters"):
        assert web.get(f"/{SLUG}/{page}").status_code == 200, page
    assert web.get("/static/app.js").status_code == 200


def test_fava_gets_the_path_that_was_checked(web):
    seen = []
    web.app.fava = lambda environ, start: seen.append(environ["PATH_INFO"]) or [b""]
    for raw in (f"//{SLUG}/./x/../journal/", f"/{SLUG}//journal/"):
        environ = {"REQUEST_METHOD": "GET", "PATH_INFO": raw, "HTTP_HOST": f"127.0.0.1:{PORT}", "SERVER_NAME": "x",
                   "SERVER_PORT": "1", "wsgi.url_scheme": "http", "wsgi.input": NoBody(), "QUERY_STRING": ""}
        web.app(environ, lambda *a: None)
    assert seen == [f"/{SLUG}/journal/"] * 2


def test_the_second_wall_holds_with_no_first_one(web, tmp_path):
    """Fava itself is made read-only: the endpoint of fava-dashboards that renders a panel of the request (it runs a
    template) still runs nothing when the wall is not there. With a Fava that may write, the same request runs it."""
    from fava.application import create_app

    panel = {"panel": {"title": "{{ 7 * 191 }}", "type": "html", "script": "{{ 7 * 191 }}",
                       "queries": [{"bql": "SELECT '{{ 7 * 191 }}' AS x"}]}}
    url = f"/{SLUG}/extension/FavaDashboards/v1_render_panel"
    answer = web.app.fava.test_client().post(url, json=panel, headers=web.local)
    assert answer.status_code == 401 and "1337" not in answer.get_data(as_text=True)
    open_one = create_app([str(web.app.house.book.main_path)]).test_client().post(url, json=panel, headers=web.local)
    assert open_one.status_code == 200 and "1337" in open_one.get_data(as_text=True)  # So the test sees it.
    assert web.post(f"../{SLUG}/extension/FavaDashboards/v1_render_panel", panel).status_code in (403, 404)


@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_no_answer_may_be_framed_or_read_by_another_site(root, mode):
    web = Browser(root, mode)
    other = {"Origin": "http://evil.example"}
    answers = [web.get(p, **other) for p in ("/", f"/{SLUG}/journal/", f"/{SLUG}/editor/", "/static/app.js",
                                             f"/{SLUG}/api/changed", "/no.such", "/_bookbot/health", "/_bookbot/help",
                                             "/_bookbot/nope", "/_bookbot/session")]
    answers += [web.client.post(p, base_url=ORIGIN, headers={**web.local, **other}, json={})
                for p in ("/_bookbot/preview", f"/{SLUG}/api/add_entries")]
    for answer in answers:
        policy = answer.headers.getlist("Content-Security-Policy")
        assert answer.headers.getlist("X-Frame-Options") == ["DENY"], answer.request.path
        assert "frame-ancestors 'none'" in policy, answer.request.path
        assert not [k for k in answer.headers.keys() if k.lower().startswith("access-control-")]


def test_a_cors_header_of_an_extension_does_not_come_out(web):
    def fava(environ, start):
        start("200 OK", [("Access-Control-Allow-Origin", "*"), ("X-Frame-Options", "ALLOWALL"),
                         ("Content-Security-Policy", "default-src *")])
        return [b"x"]

    web.app.fava = fava
    answer = web.get(f"/{SLUG}/journal/")
    assert "Access-Control-Allow-Origin" not in answer.headers and answer.headers["X-Frame-Options"] == "DENY"
    assert answer.headers.getlist("Content-Security-Policy") == ["default-src *", "frame-ancestors 'none'"]


def test_a_policy_of_fava_stays_and_the_one_of_the_wall_comes_besides_it(web):
    theirs = ["default-src 'self'; script-src 'none'", "frame-ancestors 'self'; report-uri /x?frame-ancestors 'none'"]

    def fava(environ, start):
        start("200 OK", [("content-security-policy", v) for v in theirs])
        return [b"x"]

    web.app.fava = fava
    answer = web.get(f"/{SLUG}/journal/")
    assert answer.headers.getlist("Content-Security-Policy") == [*theirs, "frame-ancestors 'none'"]
    assert answer.headers.getlist("X-Frame-Options") == ["DENY"]


@pytest.fixture
def papers(root):
    """The demo with a folder of documents, as Fava knows one, and two statements that entries name."""
    main = root / BOOK / "main.beancount"
    main.write_text(main.read_text(encoding="utf-8") + 'option "documents" "documents"\n', encoding="utf-8",
                    newline="\n")
    folder = root / BOOK / "documents/Assets/Bank/Checking"
    folder.mkdir(parents=True)
    script = '<script>fetch("/_bookbot/session")</script>'
    for name, text in (("a.html", script), ("b.svg", f'<svg xmlns="http://www.w3.org/2000/svg">{script}</svg>'),
                       ("c.xml", "<a/>"), ("d.xhtml", script), ("e.made-up", script), ("f.txt", script),
                       ("g.pdf", "%PDF-1.4"), ("h.csv", "a,b"), ("i.png", "x")):
        (folder / f"2026-12-01.{name}").write_text(text, encoding="utf-8", newline="\n")
    year = root / helpers.YEAR
    year.write_text(year.read_text(encoding="utf-8") + '\n2026-12-16 * "Paper" ""\n'
                    '  statement: "../documents/Assets/Bank/Checking/2026-12-01.a.html"\n'
                    "  Expenses:Gifts  1.00 USD\n  Assets:Cash\n", encoding="utf-8", newline="\n")
    helpers.commit_all(root)
    return folder


@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_a_document_with_a_script_is_a_download_with_no_rights(root, papers, mode):
    web = Browser(root, mode)
    kinds = {p.name.split(".", 1)[1]: p for p in papers.iterdir()}
    for name, path in kinds.items():
        for page in ("document", "document/x/.."):
            answer = web.get(f"/{SLUG}/{page}/?" + urllib.parse.urlencode({"filename": str(path)}),
                             **{"If-Modified-Since": "Fri, 01 Jan 2100 00:00:00 GMT", "If-None-Match": "*"})
            policy = answer.headers.getlist("Content-Security-Policy")
            shown = answer.headers.getlist("Content-Disposition")
            assert answer.status_code == 200 and len(shown) == 1 and path.name in shown[0], (name, answer.status)
            passive = name.rsplit(".", 1)[1] in ("txt", "pdf", "csv", "png")
            assert ("sandbox" in policy) is not passive and shown[0].startswith("inline" if passive else "attachment;")
            assert "frame-ancestors 'none'" in policy and answer.headers["X-Content-Type-Options"] == "nosniff"
    ledger = web.app.fava.config["LEDGERS"].ledgers[0]
    from fava.beans.funcs import hash_entry

    entry = next(e for e in ledger.all_entries if getattr(e, "payee", "") == "Paper")
    answer = web.get(f"/{SLUG}/statement/?entry_hash={hash_entry(entry)}&key=statement")
    assert answer.status_code == 200 and "sandbox" in answer.headers.getlist("Content-Security-Policy")
    assert answer.headers["Content-Disposition"].startswith("attachment;")
    assert web.get(f"/{SLUG}/document/?filename=nope.html").status_code == 404
    assert "sandbox" not in web.get(f"/{SLUG}/journal/").headers.getlist("Content-Security-Policy")


EVIL = "<img src=x onerror=alert(1)><script>alert(2)</script>"


@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_a_name_that_is_html_is_text_on_each_page_of_fava(root, mode):
    """The journal of Fava turns the escape of its texts off, so the name of a store would run on the page that can
    save. The part with the journal is an answer of the API too: Fava puts it in the page that is open."""
    from fava.application import create_app

    year = root / helpers.YEAR
    old = year.read_text(encoding="utf-8")
    year.write_text(old + f'''
2026-12-15 * "{EVIL}" "{EVIL} & co" #tag ^link
  note-of-it: "{EVIL}"
  Expenses:Gifts  1.00 USD
    note-of-it: "{EVIL}"
  Assets:Cash
2026-12-15 note Assets:Cash "{EVIL}"
2026-12-15 custom "{EVIL}" "{EVIL}" 3.00 USD Assets:Cash
2026-12-15 query "{EVIL}" "SELECT 1"
''', encoding="utf-8", newline="\n")
    helpers.commit_all(root)
    web = Browser(root, mode)
    pages = ("journal/", "account/Assets:Cash/", "income_statement/", "statistics/", "query/", "events/", "options/",
             "errors/", "api/journal_page?page=1&order=desc", "api/account_report?a=Assets:Cash")
    found = 0
    for page in pages:
        answer = web.get(f"/{SLUG}/{page}")
        text = answer.get_data(as_text=True)
        assert answer.status_code == 200, page
        kind = answer.content_type.split(";")[0]
        policies = answer.headers.getlist("Content-Security-Policy")
        assert (household_wsgi.FAVA_POLICY in policies) is (kind == "text/html"), page
        if kind == "text/html":  # In a text of a script that is JSON, "<" is \\u003c.
            assert "<img src=x" not in text and "<script>alert" not in text, page
        else:
            assert "<img src=x" not in json.dumps(json.loads(text)["data"]).replace("&lt;", ""), page
        found += "&lt;img src=x onerror=alert(1)&gt;" in text
    assert found >= 2  # So the test sees the names.
    # The journal of ordinary entries is the one of Fava, but for "&" that is written as HTML wants it.
    year.write_text(old, encoding="utf-8", newline="\n")
    helpers.commit_all(root)
    web = Browser(root, mode)
    path = "api/journal_page?page=1&order=desc"
    theirs = create_app([str(web.app.house.book.main_path)]).test_client().get(f"/{SLUG}/{path}", headers=web.local)
    ours = json.loads(web.get(f"/{SLUG}/{path}").get_data())["data"]["journal"]
    assert "Rye Bakery" in ours and html.unescape(ours) == html.unescape(
        theirs.get_json()["data"]["journal"])


@pytest.mark.parametrize("kinds, passive", [
    (["text/plain"], True), (["text/plain; charset=utf-8", "TEXT/CSV"], True), (["text/plain", "text/html"], False),
    (["text/html", "text/plain"], False), (["text/plain, text/html"], False), ([], False), ([""], False)])
def test_each_type_of_a_file_must_be_a_passive_one(kinds, passive):
    given = [("Content-Disposition", "inline; filename=x")]
    for n, kind in enumerate(kinds):
        given.insert(0, ("content-type" if n else "Content-Type", kind))
    got = household_wsgi._file_headers(given)
    assert (got == given) is passive
    assert (("Content-Security-Policy", "sandbox") in got) is not passive
    assert [v[:6] for k, v in got if k == "Content-Disposition"] == ["inline" if passive else "attach"]


# Who may ask


PROXIED = [{name: "203.0.113.9"} for name in (
    "Forwarded", "Via", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Prefix", "x-forwarded-proto",
    "X-FORWARDED-SSL", "X-Real-IP", "X-Original-URL", "CF-Connecting-IP", "True-Client-IP", "Fly-Client-IP",
    "Tailscale-User-Login")]


@pytest.mark.parametrize("headers", [
    {"Host": "evil.example"}, {"Host": f"localhost:{PORT}"}, {"Host": "127.0.0.1"}, {"Host": "127.0.0.1:5078"},
    {"Host": f"127.0.0.1:{PORT}.evil.example"}, {"Host": f"[::1]:{PORT}"}, {"Host": ""},
    {"Origin": None}, {"Origin": "null"}, {"Origin": f"http://localhost:{PORT}"}, {"Origin": "http://127.0.0.1:5078"},
    {"Origin": f"https://127.0.0.1:{PORT}"}, {"Origin": "http://evil.example"}, {"Origin": ORIGIN + "/"},
    {"Sec-Fetch-Site": None}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
    {"Sec-Fetch-Site": "none"}, {"X-Bookbot-CSRF": None}, {"X-Bookbot-CSRF": ""}, {"X-Bookbot-CSRF": "0" * 64},
    {"X-Bookbot-CSRF": "é"}, {"Cookie": f"bookbot_{PORT}=made-up"}, *PROXIED], ids=str)
def test_a_post_of_an_attacker_is_refused_and_its_body_is_not_read(web, root, headers):
    good = web.headers()
    before = state(root)
    given = {k: v for k, v in {**good, **headers}.items() if v is not None}
    if "Cookie" in headers:
        web.client.delete_cookie(f"bookbot_{PORT}", domain="127.0.0.1", path="/_bookbot/")
    for route in household_wsgi.POST_ROUTES:
        answer = web.client.post(f"/_bookbot/{route}", base_url=ORIGIN, headers=given,
                                 environ_overrides=UNREAD)
        assert answer.status_code == 403, (route, given)
        assert answer.get_json()["code"] in ("not-allowed", "session-ended")
    assert state(root) == before


def test_no_session_at_all_ends_the_session(web):
    good = web.headers()
    web.client.delete_cookie(f"bookbot_{PORT}", domain="127.0.0.1", path="/_bookbot/")
    answer = web.client.post("/_bookbot/preview", base_url=ORIGIN, headers=good, json={"action": "pages.reset"})
    refused(answer, 403, "session-ended")


def test_the_csrf_value_of_another_session_is_refused(web):
    other = web.headers()["X-Bookbot-CSRF"]
    web.tab()
    mine = web.headers()
    assert mine["X-Bookbot-CSRF"] != other
    refused(web.post("preview", {"action": "pages.reset"}, **{"X-Bookbot-CSRF": other}), 403, "not-allowed")


def test_the_csrf_value_is_compared_in_constant_time(web, monkeypatch):
    asked = []
    real = household_wsgi.hmac.compare_digest
    monkeypatch.setattr(household_wsgi.hmac, "compare_digest", lambda a, b: (asked.append((a, b)), real(a, b))[1])
    web.post("preview", {"action": "accounts.add", "input": {"account": "Expenses:Pets"}})
    assert len(asked) == 1 and asked[0][0] == asked[0][1]


@pytest.mark.parametrize("route", [*household_wsgi.GET_ROUTES, "jobs/x"])
@pytest.mark.parametrize("headers", [{"Host": "evil.example"}, {"Host": f"localhost:{PORT}"},
                                     {"Sec-Fetch-Site": "cross-site"}, *PROXIED], ids=str)
def test_a_get_checks_the_host_the_proxy_and_the_site(web, route, headers):
    refused(web.get(f"/_bookbot/{route}", **headers), 403, "not-allowed")


def test_a_page_of_another_port_gets_no_session(web):
    answer = web.get("/_bookbot/session", **{"Sec-Fetch-Site": "same-site"})
    refused(answer, 403, "not-allowed")
    assert "Set-Cookie" not in answer.headers


def test_fava_answers_at_the_one_address_only(web):
    for host in ("evil.example", "127.0.0.1", "127.0.0.1:1", f"127.0.0.1:{PORT}.evil.example", ""):
        assert web.get(f"/{SLUG}/journal/", Host=host).status_code == 403, host
    for header in PROXIED:
        assert web.get(f"/{SLUG}/journal/", **header).status_code == 403, header
    moved = web.get(f"/{SLUG}/journal/?a=b", Host=f"localhost:{PORT}")
    assert moved.status_code == 302 and moved.headers["Location"] == f"{ORIGIN}/{SLUG}/journal/?a=b"


@pytest.mark.parametrize("path", ["//evil.example/", "/\\evil.example/x/", "/%2f%2fevil.example/x/",
                                  "/a%0d%0aSet-Cookie:x=1/journal/", "/http:%2f%2fevil.example/x/"])
def test_a_redirect_stays_on_this_server(web, path):
    for host in (web.local["Host"], f"localhost:{PORT}"):
        answer = web.get(path, Host=host)
        where = answer.headers.get("Location", "")
        assert answer.status_code in (302, 404) and "\r" not in where and "\n" not in where
        assert "Set-Cookie" not in answer.headers
        assert urllib.parse.urlsplit(where).netloc in ("", f"127.0.0.1:{PORT}") and not where.startswith("//")


# What a page may ask for


NEVER = ("periods.lock", "snapshot.write", "task.run", "plugins.doctor", "simplefin.claim", "simplefin.fetch_accounts",
         "mapping.set",
         "pipeline.run", "pipeline.execute", "check.all", "dashboards.save", "pages.undo", "refresh", "", "PREFS.SAVE",
         "simplefin.remap", "simplefin.replay", "schedule.render", "sources.remove")


def test_the_allowlist_has_no_lock_no_snapshot_no_task_and_no_plugin(web, root):
    from bookbot import plugins

    registry = plugins.current(root).registry
    names = set(registry) - set(ALLOWLIST)
    assert {"periods.lock", "snapshot.write", "task.run"} <= names
    before = state(root)
    for name in sorted(names | set(NEVER)):
        refused(web.post("preview", {"action": name, "input": {}}), 403, "not-allowed")
    assert state(root)[1] == before[1]
    for name in ALLOWLIST:
        assert name.split(".")[0] not in ("periods", "snapshot", "task", "plugins", "books", "fava", "mcp"), name
    for name in ("sources.add", "simplefin.connect"):  # The two that write sources.yaml, each from a fixed template.
        for data in ({}, {"run": ["sh"]}, {"steps": []}, {"secret": "env:X"}, {"connector": "evil:Bank"}):
            answer = web.post("preview", {"action": name, "input": data})
            assert answer.status_code in (400, 403) and answer.get_json()["code"] == "not-allowed", (name, data)
    assert state(root)[1] == before[1]


@pytest.mark.parametrize("key", sorted(SERVER_KEYS))
def test_a_request_that_sets_what_the_server_sets_is_refused(web, key):
    data = {"account": "Expenses:Pets", key: {"dry_run": True, "commit": True}.get(key, "x")}
    refused(web.post("preview", {"action": "accounts.add", "input": data}), 400, "not-allowed")
    refused(web.post("preview", {"action": "accounts.add", "input": {"account": "Expenses:Pets"}, key: True}), 400,
            "not-allowed")
    refused(web.post("commit", {"preview_id": "x", key: True}), 400, "not-allowed")


@pytest.mark.parametrize("body, kind, status", [
    (b"[]", "application/json", 400), (b"", "application/json", 400), (b"{", "application/json", 400),
    (b"\xff\xfe", "application/json", 400), (b"[" * 100_000, "application/json", 400),
    (b'{"action": 1}', "application/json", 400), (b'{"action": "tx.add", "input": []}', "application/json", 400),
    (b'{"action": "tx.add"}', "text/plain", 415), (b"action=tx.add", "application/x-www-form-urlencoded", 415),
    (b'{"action": "tx.add"}', "multipart/form-data", 415), (b" " * (1024 * 1024 + 1), "application/json", 413)],
    ids=lambda x: repr(x)[:30])
def test_a_body_that_is_not_as_it_should_be(web, body, kind, status):
    answer = web.client.post("/_bookbot/preview", base_url=ORIGIN, headers=web.headers(), data=body, content_type=kind)
    refused(answer, status, "not-allowed")


@pytest.mark.parametrize("route", ["entry", "waiting", "store-history", "categories"])
def test_too_many_words_in_an_address_are_a_bad_request(web, caplog, route):
    def ask(count: int):
        return web.get(f"/_bookbot/{route}?" + "&".join(f"SECRET{n}=x" for n in range(count)))

    with caplog.at_level(logging.DEBUG):
        for count in (household_wsgi.FIELDS_MAX, household_wsgi.FIELDS_MAX + 1, 500):
            data = refused(ask(count), 400, "not-allowed")
            assert "SECRET" not in json.dumps(data) and ("too many" in data["error"]) is (count > 20)
        answer = web.client.post("/_bookbot/upload?" + "&".join(f"a{n}" for n in range(21)), base_url=ORIGIN,
                                 headers=web.headers(), data=b"x", content_type="application/octet-stream")
        refused(answer, 400, "not-allowed")
    assert "failed" not in caplog.text


def test_a_body_with_no_length_is_not_read(web):
    answer = web.client.post("/_bookbot/preview", base_url=ORIGIN, headers={**web.headers(),
                             "Transfer-Encoding": "chunked"}, environ_overrides=UNREAD)
    refused(answer, 400, "not-allowed")


@pytest.mark.parametrize("route, kind", [("preview", "application/json"),
                                         ("upload?type=csv", "application/octet-stream")])
@pytest.mark.parametrize("length", ["9" * 4300, "9" * 4301, "1" + "0" * 60_000])
def test_a_length_of_thousands_of_digits_is_too_big(web, caplog, route, kind, length):
    with caplog.at_level(logging.DEBUG):
        answer = web.client.post(f"/_bookbot/{route}", base_url=ORIGIN, headers=web.headers(), environ_overrides={
            "wsgi.input": NoBody(), "CONTENT_LENGTH": length, "CONTENT_TYPE": kind})
    refused(answer, 413, "not-allowed")
    assert "failed" not in caplog.text


def test_a_length_with_zeros_in_front_is_the_number(web):
    body = json.dumps({"action": "accounts.add", "input": {"account": "Expenses:Pets"}}).encode()
    answer = web.client.post("/_bookbot/preview", base_url=ORIGIN, headers=web.headers(), environ_overrides={
        "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": f"{len(body):05000d}", "CONTENT_TYPE": "application/json"})
    assert answer.status_code == 200, answer.get_data(as_text=True)


def test_an_unknown_route_does_not_read_the_body(web):
    for route in ("nope", "preview/x", "jobs/nope/x", ""):
        answer = web.client.post(f"/_bookbot/{route}", base_url=ORIGIN, headers=web.headers(),
                                 environ_overrides=UNREAD)
        assert answer.status_code == 404, route
    answer = web.client.post("/_bookbot/health", base_url=ORIGIN, headers=web.headers(), environ_overrides=UNREAD)
    assert answer.status_code == 405


# Read-only mode


def test_a_crawl_of_the_read_only_mode_changes_no_byte(root):
    """Every address of Fava, every route of bookbot, and a POST to each: each file (with those of .git) and HEAD
    stay as they are."""
    web = Browser(root, "read-only")
    before = state(root)
    for path, _ in fava_routes(web):
        web.get(path)
    for route in (*household_wsgi.GET_ROUTES, "jobs/x", "nope"):
        web.get(f"/_bookbot/{route}?payee=x" if route == "store-history" else f"/_bookbot/{route}")
    for route in (*household_wsgi.POST_ROUTES, *household_wsgi.GET_ROUTES, "jobs/x", "nope"):
        for method in ("POST", "PUT", "DELETE", "HEAD", "OPTIONS"):
            answer = web.client.open(f"/_bookbot/{route}", method=method, base_url=ORIGIN, headers={
                **web.local, "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}, environ_overrides=UNREAD)
            assert answer.status_code == 405 and answer.headers["Allow"] == "GET", (method, route)
    assert state(root) == before
    assert not web.app._sessions and not web.app.house._jobs


@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_no_get_writes_the_index_of_git_whatever_the_environment_says(root, monkeypatch, mode):
    """Git may write its index when it only looks. With GIT_OPTIONAL_LOCKS=1 from outside, and a file whose time is not
    the one that git knows, each look would."""
    helpers.add(root, '\n2026-12-16 * "Corner Shop" ""\n  Expenses:Gifts  1.00 USD\n  Assets:Cash\n', "one more")
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "1")
    web = Browser(root, mode)
    for n, route in enumerate(("history", "help", "history", "banks", "prefs")):
        os.utime(root / helpers.YEAR, (1_000_000_000 + n, 1_000_000_000 + n))
        before = files(root)
        answer = web.get(f"/_bookbot/{route}")
        assert answer.status_code == 200 and files(root) == before, route
        assert route != "history" or answer.get_json()["can_undo"] is True


def test_a_session_of_the_household_mode_is_nothing_in_read_only_mode(root):
    web = Browser(root)
    good = web.headers()
    reader = Browser(root, "read-only")
    answer = reader.client.post("/_bookbot/preview", base_url=ORIGIN, headers=good, json={"action": "pages.reset"})
    refused(answer, 405, "not-allowed")


# Errors


def test_no_error_holds_a_path_or_bank_text(web, root):
    """Each action with an input that its operation refuses with a message full of them."""
    path = root / helpers.YEAR
    line = '\n2026-12-16 ! "SECRETSHOP" ""\n  Expenses:Uncategorized  1.00 USD\n  Assets:Cash\n'
    path.write_text(path.read_text(encoding="utf-8") + line, encoding="utf-8", newline="\n")  # Not committed.
    [item] = [i for i in web.own("waiting")["items"] if i["payee"] == "SECRETSHOP"]
    legs = [{"account": "Expenses:Gifts", "amount": "5"}, {"account": "Expenses:Travel", "amount": "6"}]
    for action, data in (
            ("review.decide", {"decisions": [{"tx_id": item["tx_id"], "account": "Expenses:Gifts"}]}),
            ("review.decide", {"decisions": [{"tx_id": item["tx_id"], "account": "Expenses:SECRETSHOP"}]}),
            ("review.decide", {"decisions": "SECRETSHOP"}), ("tx.edit", {"tx_id": item["tx_id"], "splits": legs}),
            ("tx.edit", {"tx_id": "SECRETSHOP", "payee": "x"}), ("tx.add", {"SECRETSHOP": 1}),
            ("tx.add", {"date": "2026-12-16", "payee": "SECRETSHOP", "postings": legs}),
            ("accounts.add", {"account": "SECRETSHOP"}), ("rules.add", {"payee": "SECRETSHOP", "account": "x"}),
            ("prefs.save", {"view": {"home": "<b>SECRETSHOP"}}), ("changes.undo", {}),
            ("pages.reset", {"x": "SECRETSHOP"})):
        answer = web.post("preview", {"action": action, "input": data})
        text = answer.get_data(as_text=True)
        assert answer.status_code >= 400 and set(answer.get_json()) == {"ok", "code", "error"}, (action, text)
        for word in ("SECRETSHOP", str(root), BOOK, ".beancount", ".yaml", "Traceback", item["tx_id"]):
            assert word not in text, (action, text)


def test_an_exception_gives_a_plain_sentence(web, root, monkeypatch, caplog):
    def boom(*args, **kw):
        raise RuntimeError(f"{root} SECRETSHOP")

    monkeypatch.setattr(web.app.house, "waiting", boom)
    with caplog.at_level(logging.DEBUG):
        answer = web.get("/_bookbot/waiting")
    refused(answer, 500, "not-allowed")
    for text in (answer.get_data(as_text=True), caplog.text):
        assert "SECRETSHOP" not in text and str(root) not in text and "Traceback" not in text


# SimpleFIN


TOKEN = base64.b64encode(b"https://bridge.simplefin.org/simplefin/claim/TOPSECRETCLAIM").decode()
ACCESS = "https://user1:PASSSECRET@bridge.simplefin.org/simplefin"
HIDDEN = (TOKEN, "TOPSECRETCLAIM", ACCESS, "PASSSECRET", "user1")


@pytest.fixture
def keyring(monkeypatch):
    kept = {}

    def store(ref, value, **kw):
        if kept.get("broken"):
            raise secret_refs.SecretError("the keychain refused the secret")
        kept[ref] = value

    monkeypatch.setattr(secret_refs, "store", store)
    monkeypatch.setattr(secret_refs, "resolve", lambda ref, **kw: kept[ref])
    return kept


def claim(web, answer, body=None):
    sent = []

    def fake(request):
        sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return simplefin.HttpResponse(*answer)

    with simplefin.using_http(fake):
        return web.post("simplefin/claim", body or {"token": TOKEN}), sent


def test_a_claim_keeps_the_access_in_the_keyring_and_says_no_secret(web, root, keyring, caplog):
    with caplog.at_level(logging.DEBUG):
        answer, sent = claim(web, (200, ACCESS.encode()))
    assert answer.status_code == 200 and keyring == {SIMPLEFIN_SECRET: ACCESS} and len(sent) == 1
    texts = [answer.get_data(as_text=True), caplog.text, str(answer.headers), repr(vars(web.app.house)),
             web.get("/_bookbot/banks").get_data(as_text=True), web.get("/_bookbot/help").get_data(as_text=True),
             *(b.decode("utf-8", "replace") for b in files(root).values())]
    for hidden in HIDDEN:
        assert not any(hidden in t for t in texts), hidden
    assert SIMPLEFIN_SECRET not in answer.get_data(as_text=True)


@pytest.mark.parametrize("given, broken, word", [
    ((403, b"claimed"), False, "refused the token"), ((500, b"PASSSECRET"), False, "did not answer"),
    ((200, b"<html>PASSSECRET"), False, "did not answer"), ((200, b"https://user1:PASSSECRET@evil.example/x"), False,
                                                           "did not answer"),
    (simplefin.SimpleFINError("the site blocked this program; TOPSECRETCLAIM is probably still good"), False,
     "probably still good"), (RuntimeError(ACCESS), False, "did not answer"),
    ((200, ACCESS.encode()), True, "keyring")])
def test_a_claim_that_fails_says_no_secret(web, keyring, caplog, given, broken, word):
    if broken:
        keyring["broken"] = True
    with caplog.at_level(logging.DEBUG):
        answer, _ = claim(web, given)
    assert answer.status_code >= 400 and word in answer.get_json()["error"]
    assert not any(h in answer.get_data(as_text=True) + caplog.text for h in HIDDEN)
    assert set(keyring) <= {"broken"} and not web.app.house.gate.locked()


def chain(error: BaseException | None) -> list[BaseException]:
    """An exception and each one that it holds."""
    out: list[BaseException] = []
    while error is not None and error not in out:
        out.append(error)
        error = error.__cause__ or error.__context__
    return out


@pytest.mark.parametrize("where", ["network", "server", "store", "resolve"])
def test_no_exception_of_a_claim_holds_a_secret(web, monkeypatch, caplog, where):
    """The claim itself, with no HTTP around it: its exception, all that the exception holds, the log and the state."""
    def boom(*args, **kw):
        raise RuntimeError(f"{ACCESS} {TOKEN}")

    monkeypatch.setattr(secret_refs, "store", boom if where == "store" else lambda *a, **kw: None)
    monkeypatch.setattr(secret_refs, "resolve", boom if where == "resolve" else lambda *a, **kw: ACCESS)
    answer = simplefin.HttpResponse(500 if where == "server" else 200, ACCESS.encode())
    http = boom if where == "network" else lambda request: answer
    with caplog.at_level(logging.DEBUG), simplefin.using_http(http), pytest.raises(Refusal) as failed:
        web.app.house.claim(TOKEN, "")
    found = chain(failed.value)
    assert len(found) == 1 and failed.value.__cause__ is None is failed.value.__context__
    texts = [str(failed.value), repr(failed.value.args), str(failed.value.extra), caplog.text,
             repr(vars(web.app.house)), repr([j.data() for j in web.app.house._jobs.values()])]
    assert not [h for h in HIDDEN for t in texts if h in t] and not web.app.house.gate.locked()


def test_a_claim_is_one_piece_until_the_access_is_kept(web, monkeypatch):
    """The token works one time. So another claim and the end of the server wait until its access is in the keyring."""
    import threading

    kept, storing, go_on = {}, threading.Event(), threading.Event()

    def store(ref, value, **kw):
        storing.set()
        assert go_on.wait(60)
        kept[ref] = value

    monkeypatch.setattr(secret_refs, "store", store)
    monkeypatch.setattr(secret_refs, "resolve", lambda ref, **kw: (web.app.house.gate.locked() or 1 / 0, kept[ref])[1])
    house, sent, done = web.app.house, [], []

    def http(request):
        sent.append(request)
        return simplefin.HttpResponse(200, ACCESS.encode())

    def first() -> None:
        with simplefin.using_http(http):
            done.append(house.claim(TOKEN, ""))

    claiming = threading.Thread(target=first, daemon=True)  # As a thread of the server.
    claiming.start()
    assert storing.wait(60) and house.gate.locked() and house.busy()
    answer, more = claim(web, (200, ACCESS.encode()))
    refused(answer, 409, "busy")
    ending = threading.Thread(target=house.close, daemon=True)
    ending.start()
    ending.join(0.3)
    assert ending.is_alive() and more == [] and kept == {}  # The end waits.
    go_on.set()
    ending.join(60)
    claiming.join(60)
    assert not ending.is_alive() and done[0]["ok"] and kept == {SIMPLEFIN_SECRET: ACCESS} and len(sent) == 1


def test_a_bad_token_is_not_sent_anywhere(web, keyring):
    for token in ("", "nonsense", base64.b64encode(b"https://evil.example/claim/x").decode(),
                  base64.b64encode(b"http://bridge.simplefin.org/claim/x").decode()):
        answer, sent = claim(web, (200, ACCESS.encode()), {"token": token})
        refused(answer, 400, "not-allowed")
        assert sent == [] and keyring == {}


def test_the_caller_never_names_the_secret(web, keyring):
    answer, sent = claim(web, (200, ACCESS.encode()), {"token": TOKEN, "secret": "keychain:other"})
    assert answer.status_code == 400 and sent == []
    answer, sent = claim(web, (200, ACCESS.encode()), {"token": TOKEN, "step": "everyday-card"})
    assert answer.status_code == 403 and sent == [] and keyring == {}  # A step, but no bank connection.


# The real server


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(root):
    """`bookbot fava --household` in a process of its own. Gives (port, root)."""
    port = free_port()
    process = subprocess.Popen([sys.executable, "-m", "bookbot", "fava", "--household", "--strict-port", "--no-browser",
                                "--port", str(port), "--root", str(root)], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env={**os.environ, "BOOKBOT_TRUST_ROOT": "1"})
    end = time.monotonic() + 60
    while time.monotonic() < end and process.poll() is None:
        try:
            if raw(port, b"GET /_bookbot/health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: close\r\n\r\n" % port):
                break
        except OSError:
            time.sleep(0.1)
    yield port, root
    process.terminate()
    out = process.communicate(timeout=60)[0].decode("utf-8", "replace")
    assert "Traceback" not in out, out


def raw(port: int, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=20) as s:
        s.sendall(request)
        got = b""
        while chunk := s.recv(65536):
            got += chunk
        return got


def test_the_server_over_a_socket(served):
    port, root = served
    host = b"Host: 127.0.0.1:%d\r\nConnection: close\r\n" % port

    def status(line: bytes, headers: bytes = host, body: bytes = b"") -> int:
        return int(raw(port, line + b" HTTP/1.1\r\n" + headers + b"\r\n" + body).split(b" ")[1])

    before = state(root)
    slug = SLUG.encode()
    for path in (b"/%s/editor/", b"/%s//editor", b"/%s/%%65ditor/", b"/%s/x/%%2e%%2e/editor/", b"/%s/x/../import/",
                 b"/%s/%%2565ditor/", b"/%s/api/source?filename=", b"/%s/api/extract?filename=x&importer=y",
                 b"/%s%%2feditor/"):
        assert status(b"GET " + path % slug) == 403, path
    assert status(b"GET /%s/journal/" % slug) == 200
    assert status(b"GET /_bookbot/health", b"Host: evil.example\r\nConnection: close\r\n") == 403
    assert status(b"GET http://evil.example/_bookbot/health") >= 400
    assert status(b"PUT /%s/api/source" % slug, host + b"Content-Length: 2\r\n", b"{}") == 403
    assert status(b"POST /_bookbot/preview", host + b"Content-Length: 2\r\n", b"{}") == 403
    for line, wanted in ((b"NONSENSE", 400), (b"GET /" + b"a" * 70_000, 414), (b"GET / x HTTP/9.9 y", 400),
                         (b"GET evil.example/", 400), (b"GET / HTTP/9.9\r\nX: evil\r\n\r\n", 505)):
        got = raw(port, line + b" HTTP/1.1\r\n" + host + b"\r\n")
        head = got.split(b"\r\n\r\n")[0]
        assert int(got.split(b" ")[1]) == wanted and b"X-Frame-Options: DENY" in head, line[:20]
        assert b"Cache-Control: no-store" in head and b"frame-ancestors 'none'" in head, line[:20]
        assert b"evil" not in got and b"NONSENSE" not in got  # Nothing of the request comes back.
    assert status(b"GET /%s/journal/" % slug, host + b"X_Forwarded_For: 1\r\n") == 200  # Dropped: it is no such header.
    assert state(root) == before

    page = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    page.request("GET", "/_bookbot/session")
    answer = page.getresponse()
    cookie, csrf = answer.headers["Set-Cookie"].split(";")[0], json.loads(answer.read())["csrf"]
    assert cookie.startswith(f"bookbot_{port}=")
    good = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin",
            "X-Bookbot-CSRF": csrf, "Cookie": cookie}

    def post(route: str, data: dict) -> tuple[int, dict]:
        page.request("POST", f"/_bookbot/{route}", json.dumps(data), good)
        got = page.getresponse()
        return got.status, json.loads(got.read())

    code, seen = post("preview", {"action": "accounts.add", "input": {"account": "Expenses:Pets"}})
    assert code == 200, seen
    assert post("commit", {"preview_id": seen["preview_id"]})[0] == 200
    assert post("commit", {"preview_id": seen["preview_id"]})[0] == 403
    lines = "".join(f"{k}: {v}\r\n" for k, v in good.items()).encode()
    for route, size, code in ((b"preview", 1024 * 1024 + 1, 413), (b"upload?type=csv", 20 * 1024 * 1024 + 1, 413)):
        own = lines.replace(b"application/json", b"application/octet-stream") if b"upload" in route else lines
        length = b"Content-Length: %d\r\n" % size  # The answer comes before the body.
        assert status(b"POST /_bookbot/" + route, host + own + length) == code
    assert status(b"POST /_bookbot/preview", host + lines + b"Transfer-Encoding: chunked\r\n") == 400
    # A client that sends a big body to a closed door still gets the answer.
    body = b"x" * 500_000
    assert status(b"POST /_bookbot/preview", host + b"Content-Length: 500000\r\n", body) == 403
    page.close()
    assert "accounts.add" in git(root, "log", "-1", "--format=%s")


def test_a_bad_or_http_0_9_first_line_gets_a_status_line_and_the_headers_of_the_wall(served):
    """The standard library writes no status line and no header while the version of a request is HTTP/0.9."""
    port, root = served
    host = b"Host: 127.0.0.1:%d\r\n" % port
    old = b"GET /_bookbot/health HTTP/0.9\r\n" + host
    bad = b"400 Bad Request"
    for request, wanted in ((b"NONSENSE HTTP/1.1\r\n" + host + b"\r\n", bad), (b"POST /\r\n\r\n", bad),
                            (b"GET /\r\n\r\n", bad), (b"GET /_bookbot/health\r\n\r\n", bad),
                            (b"GET evil.example\r\n\r\n", bad), (old + b"\r\n", bad),
                            (old + b"X: y\r\n" * 101 + b"\r\n", b"431 Request Header Fields Too Large")):
        head, _, body = raw(port, request).partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        assert lines[0] == b"HTTP/1.0 " + wanted, request[:40]
        for header in (b"X-Frame-Options: DENY", b"Cache-Control: no-store",
                       b"Content-Security-Policy: frame-ancestors 'none'"):
            assert header in lines, (request[:40], header)
        assert json.loads(body)["code"] == "not-allowed" and b"evil" not in body, request[:40]


def test_the_server_listens_on_127_0_0_1_only(root):
    app = household_wsgi.make_app(root, "", free_port(), "household")
    server = household_wsgi.make_server(app)
    try:
        assert server.socket.getsockname() == ("127.0.0.1", app.port)
        with pytest.raises(OSError):  # The port is taken: no second server on it.
            household_wsgi.make_server(app)
    finally:
        server.server_close()
    again = household_wsgi.make_server(app)  # And a new one can start at once.
    again.server_close()
    assert "HOST = \"127.0.0.1\"" in Path(household_wsgi.__file__).read_text(encoding="utf-8")


def test_a_silent_connection_ends_and_the_variables_of_the_process_are_no_headers(web, monkeypatch, caplog):
    import threading

    monkeypatch.setattr(household_wsgi._Request, "timeout", 0.3)
    monkeypatch.setenv("HTTP_VIA", "a proxy")  # As a header of the request it would mean a proxy.
    web.app.port = free_port()
    server = household_wsgi.make_server(web.app)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with caplog.at_level(logging.DEBUG, logger="bookbot.household"):
            assert raw(web.app.port, b"GET / HT") == b""  # No end of the line: the server hangs up.
            got = raw(web.app.port, b"GET /_bookbot/health?payee=SECRETSHOP HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n"
                      % web.app.port)
    finally:
        server.shutdown()
        server.server_close()
    assert got.split(b" ")[1] == b"200" and b"Server: bookbot" in got  # No proxy is seen. health reads no query.
    assert b"SECRETSHOP" not in got
    assert "SECRETSHOP" not in caplog.text and "Traceback" not in caplog.text
    assert "a connection ended: TimeoutError" in caplog.text


def test_an_answer_that_the_server_makes_for_a_crash_is_not_stored():
    headers = dict(household_wsgi._Answer.error_headers)
    assert headers["Cache-Control"] == "no-store" and headers["X-Frame-Options"] == "DENY"


def test_the_server_never_shares_its_port():
    server = household_wsgi.HouseholdServer
    assert server.allow_reuse_address is (sys.platform != "win32") and server.allow_reuse_port is False
    assert server.daemon_threads is True and household_wsgi._Request.timeout == 30


# What SECURITY.md says


def test_security_md_says_what_the_wall_does_not_do():
    text = " ".join((ROOT / "SECURITY.md").read_text(encoding="utf-8").split())
    for sentence in ("What the wall does not do", "Another program that runs on this computer can reach the port",
                     "A browser agent on the household port could click Save",
                     "bookbot fava --read-only --port 5078 --strict-port"):
        assert sentence in text, sentence
    for kept in ("Writes are off by default.", "Localhost only.", "Never behind a proxy.", "Fava has no login.",
                 "serve read-only (`bookbot fava --read-only`)"):  # The defaults of v0.6.1.
        assert kept in text, kept
