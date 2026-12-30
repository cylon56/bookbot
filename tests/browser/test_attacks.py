"""Attacks, with the real server and a real browser: another way into Fava, a request that is not of a page of bookbot,
a page of somebody else, and a store whose name is code."""

import datetime as dt
import http.client
import json
import re
import threading
import urllib.parse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import books
import pytest

TODAY = dt.date.today()
CASH = {"amount": "5.00", "payee": "Corner Shop", "date": str(TODAY), "category": "Expenses:Groceries",
        "cash_account": "Assets:Cash", "key": "attack-1"}


def ask(server, method, path, headers=None, body=None):
    """One request as it is, with no help of a browser: (status, the body)."""
    link = http.client.HTTPConnection(books.HOST, server.port, timeout=60)
    try:
        link.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
        answer = link.getresponse()
        return answer.status, answer.read().decode("utf-8", "replace")
    finally:
        link.close()


class Session:
    """What the page of the household holds: its cookie and its CSRF value."""

    def __init__(self, server):
        self.server = server
        link = http.client.HTTPConnection(books.HOST, server.port, timeout=60)
        link.request("GET", "/_bookbot/session")
        answer = link.getresponse()
        self.headers = {"Cookie": answer.getheader("Set-Cookie").split(";")[0], "Origin": server.origin,
                        "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json",
                        "X-Bookbot-CSRF": json.loads(answer.read())["csrf"]}
        link.close()

    def post(self, route, body, **changed):
        """changed: other values of the headers. None takes one away."""
        headers = {k: v for k, v in {**self.headers, **{k.replace("_", "-"): v for k, v in changed.items()}}.items()
                   if v is not None}
        status, text = ask(self.server, "POST", f"/_bookbot/{route}", headers, body)
        return status, json.loads(text)

    def preview(self, **more):
        status, seen = self.post("preview", {"action": "cash.add", "input": {**CASH, **more}})
        assert status == 200, seen
        return seen["preview_id"]


def state(root):
    return books.head(root), books.files(root)


# ---- Fava ----


def fava_writes(root):
    """Each address of Fava that takes another method than GET: [(method, address)]. It comes from Fava itself, so a
    new one of a newer Fava is in it."""
    from fava.application import create_app

    app = create_app([str(root / books.BOOK / "main.beancount")])
    out = []
    for rule in app.url_map.iter_rules():
        path = re.sub(r"<(?:\w+:)?(\w+)>", lambda m: {"bfile": "BOOK", "extension_name": "FavaDashboards",
                                                      "endpoint": "v1_render_panel"}.get(m[1], "x"), rule.rule)
        out += [(method, path) for method in rule.methods - {"GET", "HEAD", "OPTIONS"}]
    return sorted(set(out))


@pytest.mark.parametrize("mode", ["household", "read-only"])
def test_no_request_but_a_get_reaches_fava(book, serve, new_page, watch, tmp_path, mode):
    """From the page itself, with its own session: the browser sends all that a page of bookbot could send."""
    root = book()
    server, page = serve(root, mode), new_page()
    books.go(page, server, "overview")
    slug = page.url.split("/")[3]
    before = state(root)
    trap = tmp_path / "trap"
    panel = {"panel": {"title": "x", "type": "echarts", "queries": [], "script":
                       f"{{{{ cycler.__init__.__globals__.os.system('touch {trap.as_posix()}') }}}}"}}
    writes = fava_writes(root)
    render = ("POST", "/BOOK/extension/FavaDashboards/v1_render_panel")
    assert len(writes) >= 8 and render in writes and any("add_entries" in path for _, path in writes)
    watch.allow("status of 403", "status of 401")
    for method, path in [*writes, ("DELETE", "/BOOK/"), ("PATCH", "/BOOK/journal/"), ("OPTIONS", "/BOOK/api/changed"),
                         ("PUT", "/BOOK/./api/%73ource"), ("POST", "/static/app.js")]:
        got = page.evaluate("""async ([method, path, body]) => {
          const session = await (await fetch("/_bookbot/session")).json();
          const answer = await fetch(path, { method, body, headers: { "Content-Type": "application/json",
            "X-Bookbot-CSRF": session.csrf || "" } });
          return [answer.status, (await answer.text()).slice(0, 300)];
        }""", [method, path.replace("BOOK", slug), json.dumps(panel)])
        assert got[0] in (401, 403), (method, path, got)
    for path in ("editor/", "import/", "api/source?filename=x", "api/extract?filename=x&importer=y", "api/imports",
                 "%65ditor/", "x/..//editor/"):  # A GET that shows a source file or runs an importer.
        assert ask(server, "GET", f"/{slug}/{path}", {"Host": f"{books.HOST}:{server.port}"})[0] == 403, path
    assert not trap.exists() and state(root) == before


# ---- A request that is not of a page of bookbot ----


def test_a_request_with_a_wrong_sender_is_refused(book, serve):
    root = book()
    server = serve(root)
    session = Session(server)
    before = state(root)
    preview = session.preview()
    attacker = f"http://{books.ATTACKER}:{server.port}"
    for wrong in ({"Host": f"{books.ATTACKER}:{server.port}"}, {"Host": f"127.0.0.1:{server.port + 1}"},
                  {"Host": "127.0.0.1"}, {"Host": f"localhost:{server.port}"}, {"Origin": attacker}, {"Origin": None},
                  {"Origin": "null"}, {"Origin": f"http://127.0.0.1:{server.port + 1}"},
                  {"Origin": f"http://localhost:{server.port}"}, {"Origin": f"https://127.0.0.1:{server.port}"},
                  {"Sec_Fetch_Site": "cross-site"}, {"Sec_Fetch_Site": "same-site"}, {"X_Bookbot_CSRF": None},
                  {"X_Bookbot_CSRF": "0" * 64}, {"X_Bookbot_CSRF": session.headers["X-Bookbot-CSRF"][:-1]},
                  {"Cookie": None}, {"Cookie": f"bookbot_{server.port}=x"}, {"X_Forwarded_For": "10.0.0.1"}):
        for route, body in (("commit", {"preview_id": preview}),
                            ("preview", {"action": "cash.add", "input": CASH})):
            status, got = session.post(route, body, **wrong)
            assert status == 403 and got["ok"] is False and "sentences" not in got, (wrong, route, got)
    assert session.post("commit", {"preview_id": preview}, Content_Type="text/plain")[0] == 415  # A form of a page.
    # A session of somebody else does not know this preview.
    assert Session(server).post("commit", {"preview_id": preview})[0] in (403, 404, 409)
    for path in ("/", "/_bookbot/waiting", "/_bookbot/session", "/books/journal/"):
        status, text = ask(server, "GET", path, {"Host": f"{books.ATTACKER}:{server.port}"})
        assert status == 403 and "Checking" not in text and "csrf" not in text
    assert state(root) == before
    status, done = session.post("commit", {"preview_id": preview})  # The same request with nothing wrong.
    assert status == 200 and books.head(root).startswith(done["commit"]) and books.head(root) != before[0]


def test_a_preview_is_for_one_save_of_the_books_as_they_were(book, serve):
    root = book()
    session = Session(serve(root))
    preview = session.preview()
    assert session.post("commit", {"preview_id": preview})[0] == 200
    once = state(root)
    for again in (preview, "", "x" * 43):
        status, got = session.post("commit", {"preview_id": again})
        assert status in (403, 404, 409) and got["ok"] is False
    assert state(root) == once
    # Another commit after the preview: what the person saw is not of now.
    preview = session.preview(key="attack-2", amount="6.00")
    books.add_entries(root, f'{TODAY} * "Somebody" "else"\n  Assets:Cash  -1.00 USD\n  Expenses:Gifts  1.00 USD\n')
    other = state(root)
    status, got = session.post("commit", {"preview_id": preview})
    assert (status, got["code"]) == (409, "changed-since-preview") and got["preview"]["preview_id"] != preview
    assert state(root) == other
    assert session.post("commit", {"preview_id": got["preview"]["preview_id"]})[0] == 200
    for action in ("periods.lock", "snapshot.write", "task.run", "simplefin.claim", "tx.delete"):
        assert session.post("preview", {"action": action, "input": {}})[0] == 403, action
    books.checks_pass(root)


# ---- A page of somebody else ----


@contextmanager
def foreign_site(html):
    """A web server of somebody else, on another port of this computer. The browser finds it by two names."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

        do_POST = do_GET

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer((books.HOST, 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


ATTACK = """async ([target, preview, input]) => {
  const out = { read: [], sent: [] };
  for (const path of ["/_bookbot/session", "/_bookbot/waiting", "/_bookbot/prefs", "/_bookbot/health", "/", "/books/",
                      "/books/api/ledger_data", "/books/extension/FavaDashboards/query?bql=select+account"]) {
    for (const mode of ["cors", "no-cors"]) {
      try {
        const answer = await fetch(target + path, { mode, credentials: "include" });
        const text = await answer.text();
        if (text || answer.type !== "opaque") out.read.push([path, mode, answer.type, text.slice(0, 80)]);
      } catch (e) { /* The browser gives this page nothing. */ }
    }
  }
  const bodies = [["commit", { preview_id: preview }], ["preview", { action: "cash.add", input }],
                  ["jobs/refresh", { step: "*" }], ["simplefin/claim", { token: "x" }]];
  for (const [route, body] of bodies) {
    for (const type of ["application/json", "text/plain", "application/x-www-form-urlencoded"]) {
      for (const mode of ["cors", "no-cors"]) {
        try {
          const answer = await fetch(`${target}/_bookbot/${route}`, { method: "POST", mode, credentials: "include",
            headers: { "Content-Type": type }, body: JSON.stringify(body) });
          if (answer.type !== "opaque") out.sent.push([route, type, mode, answer.status]);
        } catch (e) { /* As above. */ }
      }
    }
    navigator.sendBeacon(`${target}/_bookbot/${route}`, JSON.stringify(body));
    const form = document.createElement("form");
    const action = `${target}/_bookbot/${route}`;
    Object.assign(form, { method: "POST", action, target: "sink", enctype: "text/plain" });
    const field = document.createElement("input");
    Object.assign(field, { name: JSON.stringify(body).slice(0, -1) + ',"x":"', value: '"}' });
    form.append(field);
    document.body.append(form);
    form.submit();
    await new Promise((done) => setTimeout(done, 200));
  }
  return out;
}"""


@pytest.mark.parametrize("host", ["127.0.0.1", books.ATTACKER])
def test_a_page_of_another_origin_reads_writes_and_frames_nothing(book, serve, new_page, watch, host):
    """The person has the books open, and opens a page of somebody else beside them: from another port of this
    computer (the same site for a cookie), and from another name."""
    root = book()
    server = serve(root)
    ours = new_page()
    books.go(ours, server, "overview")
    preview = ours.evaluate("""async (input) => {
      const { csrf } = await (await fetch("/_bookbot/session")).json();
      const answer = await fetch("/_bookbot/preview", { method: "POST", headers: { "Content-Type": "application/json",
        "X-Bookbot-CSRF": csrf }, body: JSON.stringify({ action: "cash.add", input }) });
      return (await answer.json()).preview_id;
    }""", CASH)
    assert preview and any(c["name"] == f"bookbot_{server.port}" for c in ours.context.cookies())
    before = state(root)
    watch.hosts.append(f"http://{books.ATTACKER}:")
    watch.allow("")  # Each refused request is an error in the console of that page.
    frames = "".join(f'<iframe name="f{i}" src="{server.origin}{path}"></iframe>' for i, path in enumerate(
        ("/", "/_bookbot/help", "/_bookbot/session", "/books/journal/")))
    html = (f'<!doctype html><title>x</title><iframe name="sink"></iframe>{frames}'
            f'<script src="{server.origin}/_bookbot/session"></script>')
    with foreign_site(html) as port:
        page = new_page(context=ours.context)
        page.goto(f"http://{host}:{port}/")
        page.wait_for_load_state("load")
        got = page.evaluate(ATTACK, [server.origin, preview, CASH])
        assert got == {"read": [], "sent": []}
        for frame in page.frames[2:]:  # Not the page itself, and not the sink of the forms.
            text = frame.evaluate("() => document.documentElement.outerHTML")
            assert "bookbot" not in frame.url and "Overview" not in text and "Checking" not in text, frame.url
        # A window of the books that this page opened: it cannot look into it.
        seen = page.evaluate("""async (target) => {
          const other = window.open(target);
          await new Promise((done) => setTimeout(done, 1500));
          try { return other.document.body.innerText; } catch (e) { return e.name; }
        }""", server.origin)
        assert seen == "SecurityError"
        if host == books.ATTACKER:  # The name leads to the server of the books itself (DNS rebinding).
            rebound = new_page()
            answer = rebound.goto(f"http://{host}:{server.port}/_bookbot/session")
            assert answer.status == 403 and "csrf" not in rebound.content()
    assert state(root) == before


def test_no_page_of_the_books_can_be_in_a_frame(book, serve):
    server = serve(book())
    link = http.client.HTTPConnection(books.HOST, server.port, timeout=60)
    for path in ("/", "/_bookbot/help", "/_bookbot/session", "/_bookbot/nothing", "/static/app.css", "/x/journal/"):
        link.request("GET", path)
        answer = link.getresponse()
        answer.read()
        names = [k.lower() for k, _ in answer.getheaders()]
        assert answer.getheader("X-Frame-Options") == "DENY", path
        assert "frame-ancestors 'none'" in answer.getheader("Content-Security-Policy"), path
        assert not any(n.startswith("access-control-") for n in names), path
        link.close()


# ---- A store whose name is code ----


MARK = "bad-store"


def hostile(root):
    """Such a name in each place where a text of a bank can be: the name, the note, and what the bank wrote."""
    evil = f"{books.HOSTILE} {MARK} {{b|x}} {{{{7*7}}}} ${{7*7}}"
    day, month = TODAY - dt.timedelta(days=1), books.last_month()
    quoted = evil.replace('"', "'")
    text = f'''{day} ! "{quoted}" "{quoted} waits"
  import-id: "bank:evil-1"
  bank-payee: "{quoted}"
  Liabilities:CreditCard  -812.34 USD
  Expenses:Uncategorized  812.34 USD

{day} * "{quoted}" "{quoted} is sorted"
  import-id: "bank:evil-2"
  bank-payee: "{quoted}"
  Liabilities:CreditCard  -901.23 USD
  Expenses:Groceries  900.00 USD
  Expenses:Gifts  1.23 USD
'''
    books.add_entries(root, text, f"bookbot tx.add: {quoted}")
    if month.year != day.year or month.month != day.month:
        books.add_entries(root, f'{month} * "{quoted}" ""\n  Liabilities:CreditCard  -5.00 USD\n'
                                "  Expenses:Groceries  5.00 USD\n", f"bookbot tx.add: {quoted}", month)
    # A file for the everyday card, and it has such a line too.
    (root / "inbox/everyday-card/sample-statement.csv").write_text(
        f'Date,Description,Amount\n{day},"{quoted}",-7.77\n', encoding="utf-8", newline="\n")
    return root


def harmless(page):
    """No part of the name became a part of the page, and nothing of it ran."""
    page.wait_for_timeout(50)
    got = page.evaluate("""() => [window.hacked, [...document.querySelectorAll("img")].filter((e) => e.onerror
      || e.getAttribute("src") === "x").length, [...document.querySelectorAll("script")].filter((e) =>
      e.textContent.includes("hacked=1") && !e.type.includes("json") && !e.id).length]""")
    assert got == [None, 0, 0]


def test_a_store_whose_name_is_code_stays_text_everywhere(book, serve, new_page):
    root = hostile(book())
    bank = books.FakeBank()
    bank.accounts = {"ACT-1": (books.HOSTILE + " account", "10.00"), "ACT-2": ("Rewards {b|x}", "-5.00")}
    try:
        server, page = serve(root, bank=bank), new_page()
        seen = set()
        for address in books.PAGES:
            books.go(page, server, address)
            harmless(page)
            seen |= {address} if books.HOSTILE in page.locator("body").inner_text() else set()
        # They show it, letter by letter. The Overview has this month only, and the line is of yesterday.
        assert {"transactions", "to-sort"} | ({"overview"} if TODAY.day > 1 else set()) <= seen

        books.go(page, server, "overview")
        books.panel(page, "At a glance").get_by_role("button", name=re.compile("^Waits for you")).click()
        box = books.dialog(page)
        box.locator("tr.bb-press").filter(has_text=MARK).first.click()
        box.get_by_text("What the bank wrote").wait_for()
        assert box.locator("h2").inner_text().startswith(books.HOSTILE)
        harmless(page)
        books.press(box, "Category Choose a category")
        books.pick(box, "Dining")
        box.get_by_label("Always sort this store").check()
        harmless(page)
        books.press(box, "Look it over")
        box.get_by_role("heading", name="This will change").wait_for()
        assert MARK in box.inner_text()
        harmless(page)
        books.press(box, "Save")
        books.message(page, "Saved.")
        harmless(page)

        books.go(page, server, "transactions", q=f"{MARK} is sorted")
        page.locator("tr.bb-press").first.click()
        box.get_by_text("Split $901.23").wait_for()
        harmless(page)
        page.keyboard.press("Escape")

        books.go(page, server, "money-flow", period=f"{TODAY - dt.timedelta(days=1):%Y-%m}")
        books.press(page, "Show as a list")
        page.locator("tbody").nth(1).get_by_role("button", name="Groceries").click()
        box.get_by_text(MARK).first.wait_for()
        harmless(page)

        # The preview of a bank file, the accounts of a bank, and cash that was paid to such a name.
        books.go(page, server, "data_connections")
        page.get_by_role("button", name="Check now: Everyday card").click()
        page.get_by_role("button", name=re.compile("^Confirm: add 1 line")).click()
        page.get_by_text("The refresh is done").wait_for()
        harmless(page)
        books.press(page, "Connect a bank (SimpleFIN)")
        box.get_by_label("Setup token").fill(books.TOKEN)
        books.press(box, "Connect")
        box.get_by_text("Your bank shows 2 accounts.").wait_for()
        assert f"{books.HOSTILE} account" in box.inner_text()
        harmless(page)
        page.keyboard.press("Escape")
        books.press(page, "+ Add cash")
        box.get_by_label("How much").fill("3")
        box.get_by_label("Where").fill(books.HOSTILE)
        books.press(box, "What for Choose a category")
        books.pick(box, "Gifts")
        books.press(box, "Look it over")
        box.get_by_role("heading", name="This will change").wait_for()
        harmless(page)
        books.press(box, "Save")
        books.message(page, "Saved.")
        for address in ("overview", "settings", "to-sort"):  # The last change, the list of changes, and what waits.
            books.go(page, server, address)
            harmless(page)
        page.goto(f"{server.origin}/_bookbot/help")
        harmless(page)
        for path in ("journal/", f"journal/?filter={urllib.parse.quote(MARK)}", "account/Expenses:Groceries/"):
            page.goto(f"{server.origin}/books/{path}")  # The pages of Fava, for an expert.
            page.get_by_text(books.HOSTILE).first.wait_for()
            harmless(page)
        books.checks_pass(root)
    finally:
        bank.close()


# ---- Read-only ----


def test_the_read_only_server_changes_no_byte(book, serve, new_page, watch):
    root = hostile(book())
    before, first = books.everything(root), books.head(root)
    server, page = serve(root, "read-only"), new_page()
    for address in books.PAGES:
        books.go(page, server, address)
        assert page.get_by_role("button", name=re.compile("Save|Undo|Add cash|Look it over|Check now")).count() == 0
        harmless(page)
    books.go(page, server, "transactions")
    page.locator("tr.bb-press").first.click()
    books.dialog(page).get_by_text("What the bank wrote").wait_for()
    assert books.dialog(page).get_by_role("textbox").count() == 0
    watch.allow("status of 403", "status of 405")
    got = page.evaluate("""async (routes) => Promise.all(routes.map(async (route) => {
      const answer = await fetch(`/_bookbot/${route}`, { method: "POST", headers: { "Content-Type": "application/json",
        "X-Bookbot-CSRF": "x" }, body: "{}" });
      return answer.status;
    }))""", ["preview", "commit", "upload?type=csv", "simplefin/claim", "simplefin/accounts", "jobs/refresh",
             "jobs/version", "jobs/update", "session"])
    assert set(got) == {405}
    session = page.evaluate("async () => (await fetch('/_bookbot/session')).json()")
    assert session == {"mode": "read-only"} and page.context.cookies() == []
    page.close()
    server.stop()
    assert books.everything(root) == before and books.head(root) == first
