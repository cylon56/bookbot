"""The household server (bookbot.fava.household_wsgi): its own routes at /_bookbot/, a write in two steps, the first
page, the recovery page and the log. test_household_security.py has the wall and the attacks; it uses `Browser` too."""

import ast
import base64
import contextlib
import datetime as dt
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from flask.testing import Client
from pydantic import BaseModel, ConfigDict, Field

from bookbot import __version__, config, ops
from bookbot.catalog import load_operations
from bookbot.dashboards import custom, prefs
from bookbot.edit import core
from bookbot.fava import household_actions, household_help, household_wsgi
from bookbot.fava.household_actions import ALLOWLIST, PREVIEW_SECONDS, explain
from bookbot.starter import DASHBOARDS, init
from bookbot.write.lock import HELD_ENV, ledger_lock

PORT = 5077
ORIGIN = f"http://127.0.0.1:{PORT}"
BOOK = "books/personal"
YEAR = f"{BOOK}/years/2026.beancount"
END = dt.date(2026, 12, 17)


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def commit_all(root: Path, message: str = "a change") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def new_books(folder: Path, demo: bool) -> None:
    assert init(folder, household=True, demo=demo, demo_end=END if demo else None, year=None if demo else 2026)["ok"]
    git(folder, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("core.autocrlf", "false")):
        git(folder, "config", key, value)
    commit_all(folder, "start")


def make_books(folder: Path, demo: bool = True) -> Path:
    """New books in tmp_path / "home". They are made one time in a run of pytest, next to the folders of the tests, and
    each test gets a copy of its own: on Windows, init and the start of git again and again take most of the time."""
    template = folder.parents[1] / f"template-household-{'demo' if demo else 'empty'}"
    done = template.with_name(f"{template.name}.done")
    if not done.exists():  # After a template that failed, init refuses its folder: no test gets a half of one.
        new_books(template, demo)
        done.touch()
    shutil.copytree(template, folder, symlinks=True)
    assert git(folder, "status", "--porcelain") == ""  # And the index knows the files of the copy.
    load_operations(folder)
    return folder


def files(root: Path, *skip: str) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not set(skip) & set(p.relative_to(root).parts)}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Browser:
    """The app with no socket, as a page of bookbot in a browser asks it."""

    def __init__(self, root: Path, mode: str = "household", port: int = PORT) -> None:
        self.root, self.port = root, port
        self.app = household_wsgi.make_app(root, "", port, mode)
        self.clock = self.app.house.clock = self.app.clock = Clock()
        self.tab()

    def tab(self) -> None:
        """A new browser: no cookie."""
        self.client, self.csrf = Client(self.app), ""

    @property
    def local(self) -> dict[str, str]:
        return {"Host": f"127.0.0.1:{self.port}"}

    def get(self, path: str, **headers):
        return self.client.get(path, base_url=f"http://127.0.0.1:{self.port}", headers={**self.local, **headers})

    def own(self, route: str) -> dict:
        answer = self.get(f"/_bookbot/{route}")
        assert answer.status_code == 200, answer.get_data(as_text=True)
        return answer.get_json()

    def headers(self) -> dict[str, str]:
        if not self.csrf:
            self.csrf = self.own("session")["csrf"]
        return {**self.local, "Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin",
                "X-Bookbot-CSRF": self.csrf}

    def post(self, route: str, body, **headers):
        return self.client.post(f"/_bookbot/{route}", base_url=f"http://127.0.0.1:{self.port}", json=body,
                                headers={**self.headers(), **headers})

    def preview(self, action: str, **data) -> dict:
        answer = self.post("preview", {"action": action, "input": data})
        assert answer.status_code == 200, answer.get_data(as_text=True)
        return answer.get_json()

    def commit(self, preview_id: str):
        return self.post("commit", {"preview_id": preview_id})

    def do(self, action: str, **data) -> dict:
        answer = self.commit(self.preview(action, **data)["preview_id"])
        assert answer.status_code == 200, answer.get_data(as_text=True)
        return answer.get_json()

    def job(self, job_id: str) -> dict:
        end = time.monotonic() + 120
        while time.monotonic() < end:
            got = self.own(f"jobs/{job_id}")
            if got["state"] != "running":
                return got
            time.sleep(0.05)
        raise AssertionError("the job did not end")


@pytest.fixture
def root(tmp_path):
    return make_books(tmp_path / "home")


@pytest.fixture
def web(root):
    return Browser(root)


def refused(answer, status: int, code: str) -> dict:
    data = answer.get_json()
    assert (answer.status_code, data["code"], data["ok"]) == (status, code, False), data
    assert data["error"].strip()
    return data


def first_line(web) -> dict:
    return web.own("waiting")["items"][0]


def decision(item: dict, account: str = "Expenses:Personal") -> dict:
    return {"decisions": [{"tx_id": item["tx_id"], "account": account}]}


# Reading


def test_health_says_who_answers_with_no_path_and_no_name(web, root):
    got = web.own("health")
    assert (got["app"], got["version"], got["mode"]) == ("bookbot", __version__, "household")
    assert got["folder"] == household_wsgi.folder_id(root) and re.fullmatch(r"[0-9a-f]{24}", got["folder"])
    assert set(got) == {"ok", "app", "version", "mode", "folder", "book"}
    assert not any(word in json.dumps(got) for word in (str(root), root.name, "personal", "Demo"))


def test_session_gives_a_strict_cookie_and_another_value(web):
    answer = web.get("/_bookbot/session")
    cookie = answer.headers["Set-Cookie"]
    assert cookie.startswith(f"bookbot_{PORT}=") and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert "Path=/_bookbot/" in cookie and answer.get_json()["mode"] == "household"
    value = cookie.split("=", 1)[1].split(";")[0]
    assert answer.get_json()["csrf"] not in ("", value)  # HttpOnly hides the cookie from scripts: it is not repeated.
    assert web.get("/_bookbot/session").get_json()["csrf"] == answer.get_json()["csrf"]  # A second tab: one session.


def test_read_only_mode_gives_no_session(root):
    web = Browser(root, "read-only")
    answer = web.get("/_bookbot/session")
    assert answer.get_json() == {"mode": "read-only"} and "Set-Cookie" not in answer.headers
    assert web.get("/_bookbot/jobs/x").status_code == 404


def test_entry_finds_one_transaction_in_three_ways(web, root):
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + '\n2026-12-16 * "Corner Shop" "Milk"\n  import-id: "csv:a/1"\n'
                    '  bank-payee: "CORNER SHOP 0042"\n  Expenses:Groceries  3.50 USD\n  Assets:Bank:Checking\n',
                    encoding="utf-8", newline="\n")
    refused(web.get("/_bookbot/entry"), 400, "not-allowed")  # No way at all.
    got = web.own("entry?import_id=csv:a/1")["entry"]
    assert (got["payee"], got["bank_payee"], got["amount"], got["account"]) == (
        "Corner Shop", "CORNER SHOP 0042", "-3.50", "Assets:Bank:Checking")
    assert [p["name"] for p in got["postings"]] == ["Groceries", "Checking"]
    assert web.own(f"entry?tx_id={got['tx_id']}")["entry"] == got
    place = f"line={got['line']}&date={got['date']}"
    assert web.own(f"entry?file={got['file']}&{place}")["entry"] == got
    assert web.own(f"entry?file={path.resolve()}&{place}")["entry"] == got  # The form that Fava gives.
    refused(web.get(f"/_bookbot/entry?file={YEAR}&line={got['line']}&date=2026-12-15"), 404, "not-allowed")
    refused(web.get(f"/_bookbot/entry?tx_id={got['tx_id']}&import_id=csv:a/1"), 400, "not-allowed")


def test_an_import_id_of_two_entries_names_none(web, root):
    text = ('\n2026-12-16 * "A" ""\n  import-id: "same"\n  Expenses:Groceries  1.00 USD\n  Assets:Cash\n')
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + text * 2, encoding="utf-8", newline="\n")
    refused(web.get("/_bookbot/entry?import_id=same"), 409, "not-allowed")


def test_the_file_of_a_request_is_never_opened(web, root, monkeypatch):
    secret = root / "secret.txt"
    secret.write_text("x", encoding="utf-8", newline="\n")
    web.own("health")
    asked = []
    real = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: (asked.append(str(self)), real(self, *a, **k))[1])
    for name in (str(secret), "../../etc/passwd", "/etc/passwd"):
        refused(web.client.get("/_bookbot/entry", query_string={"file": name, "line": "1", "date": "2026-01-01"},
                               headers=web.local), 404, "not-allowed")
    assert not any("secret" in a or "passwd" in a for a in asked)


def test_waiting_gives_pages_with_no_gap_and_the_true_total(web, root):
    lines = "".join(f'\n2026-12-{1 + n % 15:02d} ! "SHOP {n}" ""\n  Expenses:Uncategorized  {n + 1}.00 USD\n'
                    "  Assets:Bank:Checking\n" for n in range(118))
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + lines, encoding="utf-8", newline="\n")
    seen, offset = [], 0
    while offset is not None:
        got = web.own(f"waiting?offset={offset}")
        assert got["total"] == 123 and got["offset"] == offset and len(got["items"]) <= household_actions.PAGE
        seen += [i["tx_id"] for i in got["items"]]
        offset = got["next_offset"]
    assert len(seen) == len(set(seen)) == 123
    for bad in ("-1", "x", "1.5", "٣", "9" * 12):
        answer = web.client.get("/_bookbot/waiting", query_string={"offset": bad}, headers=web.local)
        refused(answer, 400, "not-allowed")
    assert web.own("waiting?offset=500")["items"] == []


def test_categories_have_a_name_to_show_and_a_group(web):
    got = web.own("categories")
    rows = {c["account"]: c for c in got["categories"]}
    account = "Expenses:Home-Supplies"
    assert rows[account] == {"account": account, "name": "Home supplies", "group": "home"}
    assert rows["Expenses:Gifts"]["group"] == "everything-else" and "Expenses:Uncategorized" not in rows
    assert [g["name"] for g in got["groups"]] == ["Home", "Food", "Getting around", "Health", "Fun", "Bills",
                                                  "Everything else"]
    assert {t["account"] for t in got["transfers"]} == {"Assets:Cash", "Assets:Transfers:Card-Payments"}


def test_store_history_counts_how_a_store_was_sorted(web, root):
    shop = "\n".join(f'2026-1{m}-03 * "MIXED MART {m}42 TOWN" ""\n  {account}  5.00 USD\n  Assets:Bank:Checking\n'
                     for m, account in ((0, "Expenses:Groceries"), (1, "Expenses:Groceries"), (2, "Expenses:Gifts")))
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + "\n" + shop, encoding="utf-8", newline="\n")
    got = web.own("store-history?payee=Mixed%20Mart%20999%20Town")
    assert [(h["name"], h["count"], h["last"]) for h in got["history"]] == [
        ("Groceries", 2, "2026-11-03"), ("Gifts", 1, "2026-12-03")] and got["mixed"] is False
    path = root / BOOK / prefs.FILE_NAME
    path.write_text(path.read_text(encoding="utf-8").replace("mixed_stores: []", "mixed_stores: [mixed mart town]"),
                    encoding="utf-8", newline="\n")
    assert web.own("store-history?payee=MIXED%20MART%201%20TOWN")["mixed"] is True
    waiting = first_line(web)
    assert web.own(f"store-history?tx_id={waiting['tx_id']}")["history"] == []


def test_store_history_leaves_out_where_the_money_came_from(web, root):
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + """
2026-12-10 * "Fernwood Cafe" ""
  Expenses:Dining  8.00 USD
  Assets:Cash  -8.00 USD

2026-12-11 * "Fernwood Machine" ""
  Assets:Cash  40.00 USD
  Assets:Bank:Checking  -40.00 USD

2026-12-12 * "Fernwood Market" ""
  Assets:Cash  -30.00 USD
  Expenses:Groceries  20.00 USD
  Expenses:Gifts  10.00 USD
""", encoding="utf-8", newline="\n")
    for store, want in (("Cafe", ["Expenses:Dining"]), ("Machine", ["Assets:Cash"]),
                        ("Market", ["Expenses:Gifts", "Expenses:Groceries"])):
        got = web.own(f"store-history?payee=Fernwood%20{store}")["history"]
        assert [(h["account"], h["count"]) for h in got] == [(a, 1) for a in want], store


def test_the_example_of_a_store_is_made_up():
    examples = re.findall(r'"([^"]+)"', household_actions.store_key.__doc__)
    words = {w for e in examples for w in e.casefold().split() if not w.isdigit()}
    assert len(examples) == 2 and words == {"mixed", "mart", "town"}
    assert len({household_actions.store_key(e) for e in examples}) == 1


def test_prefs_warn_when_the_file_is_broken(web, root):
    assert web.own("prefs")["warning"] == "" and web.own("prefs")["home"]["id"] == "overview"
    (root / BOOK / prefs.FILE_NAME).write_text("version: [", encoding="utf-8", newline="\n")
    got = web.own("prefs")
    assert got["state"] == "corrupt" and "standard settings" in got["warning"]
    assert got["prefs"]["view"]["simple"] is True


def test_history_and_banks_are_in_plain_words(web):
    web.do("review.decide", **decision(first_line(web)))
    got = web.own("history")
    assert got["changes"][0]["what"] == "Sorted 1 line" and got["can_undo"] is True
    assert got["changes"][1]["what"] == "Changed outside these pages: start"
    [bank] = web.own("banks")["banks"]
    assert (bank["id"], bank["kind"], bank["state"]) == ("everyday-card", "file", "missing")


def test_banks_name_no_secret(web, root):
    path = root / "sources.yaml"
    text = path.read_text(encoding="utf-8")
    step = ("steps:\n  - id: bank\n    name: My bank\n    connector: simplefin\n    secret: keychain:my-hidden-name\n"
            f"    writes: [{BOOK}/imports/*.beancount]\n    options: {{out: '{BOOK}/imports/{{year}}.beancount', "
            "book: personal}\n")
    path.write_text(text.replace("steps:\n", step, 1), encoding="utf-8", newline="\n")
    answer = web.get("/_bookbot/banks")
    assert answer.status_code == 200, answer.get_data(as_text=True)
    assert {b["id"]: b["kind"] for b in answer.get_json()["banks"]} == {"bank": "connection", "everyday-card": "file"}
    assert "hidden" not in answer.get_data(as_text=True) and "keychain" not in answer.get_data(as_text=True)


def test_own_routes_are_never_stored_and_an_unknown_one_is_a_404(web):
    for route in ("health", "session", "waiting", "prefs", "help", "nope", "jobs/none"):
        assert web.get(f"/_bookbot/{route}").headers["Cache-Control"] == "no-store", route
    refused(web.get("/_bookbot/nope"), 404, "not-allowed")
    refused(web.get("/_bookbot/"), 404, "not-allowed")
    refused(web.get("/_bookbot/preview"), 405, "not-allowed")
    refused(web.post("nope", {}), 404, "not-allowed")
    refused(web.post("health", {}), 405, "not-allowed")


# A write in two steps


def test_a_save_is_a_preview_then_one_commit_and_undo_takes_it_back(web, root):
    before, start = files(root, ".git", ".ingest"), git(root, "rev-parse", "HEAD")
    item = first_line(web)
    seen = web.preview("review.decide", **decision(item))
    assert files(root, ".git", ".ingest") == before and git(root, "rev-parse", "HEAD") == start  # A dry run.
    [sentence] = seen["sentences"]
    assert "goes to Personal" in sentence and "Expenses:" not in sentence and seen["warnings"] == []
    done = web.commit(seen["preview_id"]).get_json()
    assert done["ok"] and done["written"] and done["sentences"] == seen["sentences"]
    assert git(root, "rev-list", "--count", f"{start.strip()}..HEAD").strip() == "1" and not git(root, "status", "-s")
    page = web.get("/demo-household-invented-data/api/journal").get_json()["data"]  # Fava shows it at once.
    assert [e["flag"] for e in page if e.get("payee") == item["payee"]] == ["*"]
    undone = web.do("changes.undo")
    assert any("change back" in s for s in undone["sentences"]) and files(root, ".git", ".ingest") == before


def test_a_preview_works_one_time(web, root):
    seen = web.preview("accounts.add", account="Expenses:Pets")
    assert web.commit(seen["preview_id"]).status_code == 200
    head = git(root, "rev-parse", "HEAD")
    refused(web.commit(seen["preview_id"]), 403, "not-allowed")
    refused(web.commit("made-up"), 403, "not-allowed")
    assert git(root, "rev-parse", "HEAD") == head


def test_a_preview_belongs_to_its_session(web, root):
    seen = web.preview("accounts.add", account="Expenses:Pets")
    mine, csrf = web.client, web.csrf
    web.tab()
    refused(web.commit(seen["preview_id"]), 403, "not-allowed")
    web.client, web.csrf = mine, csrf  # The try of the other session did not use it up.
    assert web.commit(seen["preview_id"]).status_code == 200


def test_after_a_new_commit_nothing_is_written_and_a_new_preview_is_offered(web, root):
    seen = web.preview("accounts.add", account="Expenses:Pets")
    (root / "note.md").write_text("x\n", encoding="utf-8", newline="\n")
    commit_all(root)
    before, head = files(root, ".git", ".ingest"), git(root, "rev-parse", "HEAD")
    data = refused(web.commit(seen["preview_id"]), 409, "changed-since-preview")
    assert files(root, ".git", ".ingest") == before and git(root, "rev-parse", "HEAD") == head
    assert data["preview"]["sentences"] == seen["sentences"] and data["preview"]["preview_id"] != seen["preview_id"]
    assert web.commit(data["preview"]["preview_id"]).status_code == 200


def test_another_dry_run_writes_nothing_even_with_the_same_head(web, root):
    """The digest: a rule file that changed gives another preview, with no new commit."""
    seen = web.preview("rules.add", payee="Shop A", account="Expenses:Gifts")
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + '\n2026-12-16 * "Shop A" ""\n  Expenses:Travel  9.00 USD\n'
                    "  Assets:Cash\n", encoding="utf-8", newline="\n")
    rules = (root / BOOK / "rules/categorize.yaml").read_bytes()
    data = refused(web.commit(seen["preview_id"]), 409, "changed-since-preview")
    assert (root / BOOK / "rules/categorize.yaml").read_bytes() == rules
    assert "1 transactions" in data["preview"]["sentences"][1]


def test_a_preview_ends_after_ten_minutes(web, root):
    seen = web.preview("accounts.add", account="Expenses:Pets")
    web.clock.now += 600  # At ten minutes it is over, not one moment later.
    before, head = files(root, ".git", ".ingest"), git(root, "rev-parse", "HEAD")
    assert refused(web.commit(seen["preview_id"]), 409, "changed-since-preview")["preview"]["preview_id"]
    assert git(root, "rev-parse", "HEAD") == head and PREVIEW_SECONDS == 600
    assert files(root, ".git", ".ingest") == before
    seen = web.preview("accounts.add", account="Expenses:Pets")
    web.clock.now += 599.9
    assert web.commit(seen["preview_id"]).status_code == 200


def test_a_preview_of_a_refresh_ends_after_ten_minutes_too(web, root):
    head = git(root, "rev-parse", "HEAD")
    for age, state in ((600, "failed"), (599.9, "done")):
        seen = web.job(web.post("jobs/refresh", {"step": "everyday-card"}).get_json()["job"])
        web.clock.now += age
        job = web.post("jobs/refresh", {"step": "everyday-card", "preview_id": seen["preview_id"]}).get_json()["job"]
        got = web.job(job)
        assert got["state"] == state, got
        assert (git(root, "rev-parse", "HEAD") == head) is (state == "failed")


def test_a_session_ends(web):
    seen = web.preview("accounts.add", account="Expenses:Pets")
    web.clock.now += household_wsgi.SESSION_SECONDS + 1
    refused(web.commit(seen["preview_id"]), 403, "session-ended")


def test_a_failed_check_puts_every_file_back_and_says_nothing_of_it(web, root, monkeypatch):
    seen = web.preview("review.decide", **decision(first_line(web)))
    before, head = files(root, ".git", ".ingest"), git(root, "rev-parse", "HEAD")
    monkeypatch.setattr(core, "check_all_now", lambda books: [f"personal load: {root}/x.beancount SECRET SHOP"])
    data = refused(web.commit(seen["preview_id"]), 422, "check-failed")
    assert "SECRET" not in json.dumps(data) and str(root) not in json.dumps(data)
    assert files(root, ".git", ".ingest") == before and git(root, "rev-parse", "HEAD") == head


def test_a_hook_that_refuses_the_commit_puts_every_file_back(web, root):
    hook = root / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho SECRET SHOP\nexit 1\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    seen = web.preview("review.decide", **decision(first_line(web)))
    before = files(root, ".git", ".ingest")
    data = refused(web.commit(seen["preview_id"]), 422, "check-failed")
    assert "SECRET" not in json.dumps(data) and files(root, ".git", ".ingest") == before


def test_a_ledger_lock_of_another_writer_is_busy_and_keeps_the_preview(web, root):
    seen = web.preview("accounts.add", account="Expenses:Pets")
    held, let_go = threading.Event(), threading.Event()

    def writer() -> None:
        with ledger_lock(root, purpose="another"):
            held.set()
            let_go.wait(30)

    thread = threading.Thread(target=writer)
    thread.start()
    held.wait(30)
    try:
        refused(web.commit(seen["preview_id"]), 409, "busy")
    finally:
        let_go.set()
        thread.join()
    assert web.commit(seen["preview_id"]).status_code == 200


def test_one_write_at_a_time_when_a_refresh_says_that_the_lock_is_held(web, root, monkeypatch):
    """The runner sets HELD_ENV for the whole process, so ledger_lock lets every thread through. The gate does not."""
    seen = web.preview("accounts.add", account="Expenses:Pets")
    monkeypatch.setenv(HELD_ENV, "1")
    assert web.app.house.gate.acquire(blocking=False)
    head = git(root, "rev-parse", "HEAD")
    try:
        refused(web.commit(seen["preview_id"]), 409, "busy")
        refused(web.post("preview", {"action": "accounts.add", "input": {"account": "Expenses:Pets"}}), 409, "busy")
    finally:
        web.app.house.gate.release()
    assert git(root, "rev-parse", "HEAD") == head


def test_a_closed_period_has_its_own_code(tmp_path):
    root = tmp_path / "demo"
    assert init(root, demo=True)["ok"]  # The demo of bean-example: 2024 is locked.
    git(root, "init", "-q")
    git(root, "config", "user.name", "t")
    git(root, "config", "user.email", "t@example.com")
    commit_all(root, "start")
    web = Browser(root)
    data = {"date": "2024-05-05", "payee": "SECRET SHOP", "postings": [
        {"account": "Expenses:Food:Groceries", "amount": "5.00"}, {"account": "Assets:US:BofA:Checking"}]}
    got = refused(web.post("preview", {"action": "tx.add", "input": data}), 422, "closed-period")
    assert "SECRET" not in got["error"]


class FakeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = ""
    rows: list[str] = Field(default_factory=list)
    commit: bool = False
    dry_run: bool = True
    root: str | None = None


class FakeOut(BaseModel):
    ok: bool
    dry_run: bool
    written: bool = False
    sentences: list[str] = []
    warnings: list[str] = []


def test_an_operation_that_is_not_there_yet_and_one_that_is(web, root, monkeypatch):
    """plan.apply and cash.add come from another part of the release: they are found by name, when they are there."""
    from bookbot import plugins

    registry = dict(plugins.current(root).registry)
    for name in ("plan.apply", "cash.add"):
        registry.pop(name, None)
    monkeypatch.setattr(plugins.current(root), "registry", registry)
    for name in ("plan.apply", "cash.add"):
        refused(web.post("preview", {"action": name, "input": {}}), 409, "action-unavailable")
    calls = []

    def fake(inp: FakeIn) -> FakeOut:
        "A fake plan."
        calls.append(inp)
        return FakeOut(ok=True, dry_run=inp.dry_run, written=not inp.dry_run,
                       sentences=[f"{len(inp.rows)} rows change."])

    ops.op("plan.apply", FakeIn, FakeOut, writes=True, confirm="APPLY", surfaces=("cli", "mcp", "api"),
           registry=registry)(fake)
    seen = web.preview("plan.apply", rows=["a", "b"])
    assert seen["sentences"] == ["2 rows change."]
    assert web.commit(seen["preview_id"]).get_json()["written"] is True
    assert [(c.dry_run, c.commit, c.book, c.root, c.rows) for c in calls] == [
        (dry, True, "personal", str(root.resolve()), ["a", "b"]) for dry in (True, True, False)]
    monkeypatch.setitem(registry, "plan.apply", ops.Op(**{**vars(registry["plan.apply"]), "plugin": "other"}))
    refused(web.post("preview", {"action": "plan.apply", "input": {}}), 409, "action-unavailable")  # Not bookbot's own.


def test_the_settings_and_the_standard_pages_are_saved_through_the_same_two_steps(web, root):
    page = root / BOOK / "dashboards.tsx"
    assert web.do("prefs.save", view={"home": "spending"})["sentences"] == ["The first page will be Spending."]
    assert git(root, "show", "--name-only", "--format=", "HEAD").split() == [f"{BOOK}/{prefs.FILE_NAME}"]
    mine = page.read_text(encoding="utf-8").replace("Net worth", "What we own")
    page.write_text(mine, encoding="utf-8", newline="\n")
    seen = web.preview("pages.reset")
    assert any("go away" in s and "Undo brings them back" in s for s in seen["sentences"])
    assert page.read_text(encoding="utf-8") == mine
    assert web.commit(seen["preview_id"]).status_code == 200
    assert page.read_text(encoding="utf-8") == DASHBOARDS.read_text(encoding="utf-8")
    assert web.own("history")["can_undo"] is True  # changes.undo of the registry refuses a page: the server does not.
    web.do("changes.undo")
    assert page.read_text(encoding="utf-8") == mine and not git(root, "status", "-s")
    refused(web.post("preview", {"action": "pages.undo", "input": {}}), 403, "not-allowed")  # No action of its own.


@pytest.mark.parametrize("bad", ["resize: horizontal", "fill: red", "filter: blur(4px)", "width: min(5px, 6px)",
                                 "stroke: #123456", "content: 'x'", "size: A4", "behavior: x", "@import x",
                                 "\uff4dargin\uff1a 0"])
def test_no_css_goes_into_the_settings_through_the_page(web, root, bad):
    before = files(root, ".git", ".ingest")
    for data in ({"mixed_stores": [bad]}, {"groups": [{"id": "one", "name": bad}]},
                 {"accounts": [{"account": "Assets:Cash", "name": bad}]},
                 {"categories": [{"account": "Expenses:Gifts", "name": bad}]}):
        refused(web.post("preview", {"action": "prefs.save", "input": data}), 403, "not-allowed")
    assert files(root, ".git", ".ingest") == before
    labels = ["Kids: school", "Top: shirts", "Order: lunch", "Flat #204"]
    assert web.do("prefs.save", mixed_stores=labels)["written"]
    assert web.own("prefs")["prefs"]["mixed_stores"] == labels


@pytest.mark.parametrize("text", ["null\n", "~\n"])
def test_a_settings_file_that_says_null_is_not_written_over(web, root, text):
    path = root / BOOK / prefs.FILE_NAME
    path.write_text(text, encoding="utf-8", newline="\n")
    commit_all(root)
    head, got = git(root, "rev-parse", "HEAD"), web.own("prefs")
    assert got["state"] == "corrupt" and "standard settings" in got["warning"]
    refused(web.post("preview", {"action": "prefs.save", "input": {"view": {"home": "spending"}}}), 403, "not-allowed")
    assert path.read_text(encoding="utf-8") == text and git(root, "rev-parse", "HEAD") == head


def test_the_words_for_a_failure_are_fixed_texts():
    for message, code in (("The ledger is busy. Held by pid 1. Try again when it is done.", "busy"),
                          ("2024-05-05: 2024 is a locked year (the books ...)", "closed-period"),
                          ("no transaction with tx_id x: it changed since it was listed", "changed-since-preview"),
                          ("the book personal has 3 load errors", "check-failed"),
                          ("biz/x.beancount has changes that are not committed", "not-allowed"),
                          ("something /home/me/SECRET that nobody knows", "not-allowed")):
        got = explain(message)
        assert got.code == code and "SECRET" not in got.sentence and "/" not in got.sentence


def test_the_words_of_the_history():
    words = household_actions.change_words
    assert words("bookbot review.decide: 12 waiting lines decided") == "Sorted 12 lines"
    assert words('Revert "bookbot tx.edit: the entry of 2026-01-01 changed"') == "Took back: Changed a transaction"
    assert words("Add the imports of the refresh 20261217-070000") == "Added new lines from a bank or a file"


# Files


def test_an_upload_is_staged_under_a_name_of_the_server(web, root):
    data = b"Date,Description,Amount\n2026-12-01,SHOP,-1.00\n"

    def send(kind, body=data, **headers):
        return web.client.post(f"/_bookbot/upload?type={kind}", data=body, base_url=ORIGIN, headers={
            **web.headers(), "Content-Type": "application/octet-stream", **headers})

    got = send("csv", **{"Content-Disposition": 'attachment; filename="../../books.yaml"'}).get_json()
    assert re.fullmatch(r"[0-9a-f]{32}", got["upload_id"]) and set(got) == {
        "ok", "upload_id", "type", "size", "file"}
    assert "SHOP" not in json.dumps(got) and "books.yaml" not in json.dumps(got)  # What is in it stays in it.
    staged = root / ".ingest" / "uploads" / f"{got['upload_id']}.csv"
    assert staged.read_bytes() == data and git(root, "status", "-s") == ""
    if os.name != "nt":
        assert staged.stat().st_mode & 0o777 == 0o600 and staged.parent.stat().st_mode & 0o777 == 0o700
    refused(send("exe"), 415, "not-allowed")
    assert send("csv", b"").status_code == 400  # An empty body: the client sends no length.
    refused(send("csv", **{"Content-Type": "application/json"}), 415, "not-allowed")
    refused(web.client.post("/_bookbot/upload?type=csv&name=x", data=data, base_url=ORIGIN, headers={
        **web.headers(), "Content-Type": "application/octet-stream"}), 400, "not-allowed")


def upload(web, body: bytes = b"a,b\n1,2\n", kind: str = "csv"):
    return web.client.post(f"/_bookbot/upload?type={kind}", data=body, base_url=ORIGIN, headers={
        **web.headers(), "Content-Type": "application/octet-stream"})


def test_the_start_removes_only_old_files_that_a_server_staged(web, root):
    folder = root / ".ingest" / "uploads"
    young, old = (folder / f"{upload(web).get_json()['upload_id']}.csv" for _ in range(2))
    others = [folder / name for name in ("notes.txt", "old.csv", f"{'0' * 32}.csv")]
    for path in others:  # Not of a server of bookbot, also when the name looks like one of its own.
        path.write_bytes(b"mine")
    for path in (old, *others):
        os.utime(path, (1, 1))
    Browser(root).app.house.clean_uploads()  # A new server: it knows the files from its list only.
    assert young.is_file() and not old.exists() and [p.read_bytes() for p in others] == [b"mine"] * 3
    listed = folder / household_actions.UPLOADS_LIST
    assert json.loads(listed.read_text(encoding="utf-8")) == {
        "app": "bookbot", "list": "uploads", "version": 1, "files": [young.name]}
    os.utime(young, (1, 1))
    for text in ("[", "3", '["../../books.yaml", "notes.txt", 7]', f'["{young.name}"]', json.dumps({
            "app": "bookbot", "list": "uploads", "version": 1, "files": [young.name, "../../books.yaml"]})):
        # A list that somebody changed removes nothing.
        listed.write_text(text, encoding="utf-8", newline="\n")
        web.app.house.clean_uploads()
        assert young.is_file() and (root / "books.yaml").is_file() and others[0].is_file()


ODD_LISTS = [b'{"mine": ["a", "b"]}', b"{}", b"[]", b"3", b"null", b"", b"[", b"\xff\xfe",
             b'["' + b"0" * 32 + b'.csv"]',
             b'{"app": "bookbot", "list": "uploads", "version": 2, "files": []}',
             b'{"app": "bookbot", "list": "uploads", "version": true, "files": []}',
             b'{"app": "bookbot", "list": "uploads", "version": 1, "files": ["notes.txt"]}',
             b'{"app": "bookbot", "list": "uploads", "version": 1, "files": [], "more": 1}']


@pytest.mark.parametrize("content", ODD_LISTS, ids=range(len(ODD_LISTS)))
@pytest.mark.parametrize("first", [True, False])
def test_an_upload_never_writes_over_a_list_that_is_not_its_own(web, root, content, first):
    folder = root / ".ingest" / "uploads"
    listed = folder / household_actions.UPLOADS_LIST
    if first:
        folder.mkdir(parents=True)
    else:
        upload(web)
    listed.write_bytes(content)
    before = files(folder)
    session = next(iter(web.app._sessions.values()), None)
    kept = dict(session.uploads) if session is not None else {}
    got = refused(upload(web), 409, "not-allowed")
    assert "staged.json" in got["error"] and str(root) not in got["error"]
    web.app.house.clean_uploads()
    assert files(folder) == before and next(iter(web.app._sessions.values())).uploads == kept
    listed.unlink()
    assert upload(web).status_code == 200


def test_a_list_that_appears_during_an_upload_stays(web, root, monkeypatch):
    house, folder = web.app.house, root / ".ingest" / "uploads"
    real = house._receive

    def receive(path, body, length):
        (path.parent / household_actions.UPLOADS_LIST).write_bytes(b'{"mine": 1}')
        return real(path, body, length)

    monkeypatch.setattr(house, "_receive", receive)
    refused(upload(web), 409, "not-allowed")
    assert files(folder) == {household_actions.UPLOADS_LIST: b'{"mine": 1}'}


def test_a_link_at_the_place_of_the_list_is_not_followed(web, root, tmp_path):
    folder, other = root / ".ingest" / "uploads", tmp_path / "other.json"
    folder.mkdir(parents=True)
    try:
        (folder / household_actions.UPLOADS_LIST).symlink_to(other)
    except OSError:
        pytest.skip("this system does not let the test make a link")
    refused(upload(web), 409, "not-allowed")
    assert not other.exists() and [p.name for p in folder.iterdir()] == [household_actions.UPLOADS_LIST]


def test_one_upload_too_many_is_refused_and_no_file_goes_away(web, root):
    ids = [upload(web).get_json()["upload_id"] for _ in range(household_actions.UPLOADS_KEPT)]
    refused(upload(web), 409, "not-allowed")
    assert all((root / ".ingest/uploads" / f"{i}.csv").is_file() for i in ids)
    assert len(list((root / ".ingest/uploads").glob("*.csv"))) == len(ids) == 20
    web.tab()
    assert upload(web).status_code == 200  # Another session has its own places.


def test_an_upload_that_fails_takes_away_its_own_file_only(web, root, monkeypatch):
    upload(web)
    folder = root / ".ingest" / "uploads"
    there = folder / f"{'a' * 32}.csv"
    there.write_bytes(b"mine")
    monkeypatch.setattr(household_actions.secrets, "token_hex", lambda n: "a" * 32)
    refused(upload(web), 500, "not-allowed")
    assert there.read_bytes() == b"mine"  # The name was taken: the file of somebody else stays.
    monkeypatch.setattr(household_actions.secrets, "token_hex", lambda n: "b" * 32)
    before = {p.name for p in folder.glob("*.csv")}
    session = next(iter(web.app._sessions.values()))
    with pytest.raises(household_actions.Refusal, match="whole"):
        web.app.house.upload(session, "csv", io.BytesIO(b"abc"), 10)
    assert {p.name for p in folder.glob("*.csv")} == before and len(session.uploads) == 1


@pytest.mark.parametrize("part", [".ingest", ".ingest/uploads"])
def test_a_staging_folder_that_leads_somewhere_else_is_not_touched(root, tmp_path, part):
    web = Browser(root)
    other = tmp_path / "other"
    (other / "uploads").mkdir(parents=True)
    old = other / "uploads" / "x.csv"
    old.write_bytes(b"mine")
    os.utime(old, (1, 1))
    shutil.rmtree(root / ".ingest", ignore_errors=True)
    (root / part).parent.mkdir(exist_ok=True)
    try:
        (root / part).symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("this system does not let the test make a link")
    before = files(other)
    refused(upload(web), 403, "not-allowed")
    web.app.house.clean_uploads()
    assert files(other) == before and sorted(p.name for p in other.iterdir()) == ["uploads"]


def test_the_staging_folder_as_a_whole_is_in_the_books_folder(root, tmp_path, monkeypatch):
    """The last check, when no part of the path looks like a link (as a drive of Windows in one part does not)."""
    other = tmp_path / "other"
    (other / "uploads").mkdir(parents=True)
    shutil.rmtree(root / ".ingest", ignore_errors=True)
    try:
        (root / ".ingest").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("this system does not let the test make a link")
    house = household_actions.Household(root)
    monkeypatch.setattr(household_actions.os.path, "normcase", lambda path: "same")
    monkeypatch.setattr(Path, "is_symlink", lambda self: False)
    with pytest.raises(household_actions.Refusal, match="not in the books folder"):
        house._staging()
    monkeypatch.undo()
    assert [p.name for p in other.iterdir()] == ["uploads"] and not list((other / "uploads").iterdir())


# What a preview says


def add(root: Path, text: str, message: str = "") -> None:
    """More text in the file of the year, committed when there is a message."""
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")
    if message:
        commit_all(root, message)


def test_a_preview_of_a_long_entry_leaves_nothing_out(web, root):
    payee, narration = " ".join(["Payee"] * 33), " ".join(["thing"] * 33)
    accounts = ["Expenses:Groceries", "Expenses:Dining", "Expenses:Gifts", "Expenses:Travel"] * 5
    legs = [{"account": a, "amount": f"{n}.25"} for n, a in enumerate(accounts[:19], 1)]
    seen = web.preview("tx.add", date="2026-12-16", payee=payee, narration=narration, flag="!",
                       postings=[*legs, {"account": "Assets:Bank:Checking"}])
    said = seen["sentences"]
    assert "2026-12-16" in said[0] and payee in said[0] and narration in said[1]
    assert said[2:21] == [f"{a.split(':')[1]}: {n}.25 USD" for n, a in enumerate(accounts[:19], 1)]
    assert said[21:] == ["Checking: -194.75 USD", "It will wait for you to say what it is."]  # The balancing side too.


def test_a_long_line_goes_on_in_the_next_one():
    text = " ".join(f"word{n}" for n in range(400))
    lines = household_actions.plain_text(text, str)
    assert len(lines) > 1 and " ".join(lines) == text and max(map(len, lines)) <= household_actions.SENTENCE_MAX
    shown = household_actions.shown_names({})
    said = household_actions.plain_text('"A -> B" 3.00 USD -> Expenses:Home-Supplies', shown)
    assert said == ['"A -> B" 3.00 USD goes to Home supplies']


@pytest.mark.parametrize("subject, words", [
    ("bookbot init", "Initial setup"), ("bookbot init --demo", "Initial setup"), ("bookbot demo", "Initial setup"),
    ("The demo books", "Initial setup"), ("Start the books", "Initial setup"),
    ("Start the books again", "Changed outside these pages: Start the books again"),
    ("bookbot initials", "Changed outside these pages: bookbot initials")])
def test_the_first_commit_has_plain_words(subject, words):
    """The commits that README.md and the guides tell a person to make first. Any other text shows as it is."""
    assert household_actions.change_words(subject) == words


def test_two_accounts_with_one_name_are_told_apart(web, root):
    for account in ("Expenses:Car:Fuel", "Expenses:Boat:Fuel"):
        said = web.preview("accounts.add", account=account, open_date="2026-03-04", note="for the trips")["sentences"]
        assert said == [f"A new category: Expenses > {account.split(':')[1]} > Fuel.",
                        "It opens on 2026-03-04, in USD.", 'Its note: "for the trips".']
    names = {"Assets:Cash": "Cash", "Expenses:Cash": "Cash", "Expenses:Gifts": "Gifts"}
    shown = household_actions.shown_names(names)
    assert [shown(a) for a in names] == ["Cash (Assets > Cash)", "Cash (Expenses > Cash)", "Gifts"]
    assert shown("Assets:Other:Gifts") == "Gifts (Assets > Other > Gifts)"  # An account that is not there yet.


def test_an_undo_names_each_entry(web, root):
    lines = "".join(f'\n2026-12-1{n} * "Shop {n}" ""\n  Expenses:Gifts  {n}.00 USD\n  Assets:Cash\n' for n in range(6))
    add(root, lines, "bookbot tx.add: six")
    said = web.preview("changes.undo")["sentences"]
    assert len(said) == 6 and all(any(f"Shop {n} " in s and s.startswith("Goes away: ") and f"Gifts {n}.00 USD" in s
                                      for s in said) for n in range(6))


def test_a_text_of_a_person_stays_as_it_is_in_a_preview(web, root):
    """A payee, a narration or a note that looks like an account is no account."""
    legs = [{"account": "Expenses:Gifts", "amount": "3.00"}, {"account": "Assets:Cash"}]
    entry = {"date": "2026-12-16", "payee": "Expenses:Travel", "narration": "Assets:Cash -> Expenses:Dining"}
    seen = web.preview("tx.add", **entry, postings=legs)
    assert seen["sentences"] == ['A new transaction on 2026-12-16: "Expenses:Travel".',
                                 'What it was: "Assets:Cash -> Expenses:Dining".', "Gifts: 3.00 USD",
                                 "Cash: -3.00 USD"]
    assert web.commit(seen["preview_id"]).status_code == 200
    tx = next(e for e in web.app.house.ledger().transactions() if e.payee == "Expenses:Travel")
    assert tx.narration == entry["narration"]
    whole = "2026-12-16 Expenses:Travel / Assets:Cash -> Expenses:Dining [Gifts 3.00 USD; Cash -3.00 USD]"
    assert web.preview("changes.undo")["sentences"] == [f"Goes away: {whole}"]
    again = web.preview("tx.add", **entry, postings=legs)  # The words about a like entry have its payee in them.
    assert any("already: 2026-12-16 Expenses:Travel, 3.00 USD" in w for w in again["warnings"]), again
    tx_id = web.app.house.ledger().tx_id(tx)
    said = web.preview("tx.edit", tx_id=tx_id, narration="Income:Salary  [x]", account="Expenses:Travel")["sentences"]
    assert said[:2] == [f"Before: {whole}",
                        "After: 2026-12-16 Expenses:Travel / Income:Salary  [x] [Travel 3.00 USD; Cash -3.00 USD]"]
    said = web.preview("accounts.add", account="Expenses:Pets", note="not Expenses:Gifts")["sentences"]
    assert said[-1] == 'Its note: "not Expenses:Gifts".'
    said = web.preview("rules.add", payee="Expenses:Travel", account="Expenses:Gifts", note="as Assets:Cash")
    assert said["sentences"][0].startswith('New lines from "Expenses:Travel" on any account will go to Gifts')
    assert said["sentences"][-1] == 'Its note: "as Assets:Cash".'


def test_a_decision_shows_the_payee_and_the_new_text_as_they_are(web, root):
    add(root, '\n2026-12-16 ! "Income:Salary -> Shop" ""\n  Expenses:Uncategorized  4.00 USD\n  Assets:Bank:Checking\n',
        "one")
    line = next(i for i in web.own("waiting")["items"] if i["payee"].startswith("Income"))
    said = web.preview("review.decide", decisions=[{"tx_id": line["tx_id"], "account": "Expenses:Gifts",
                                                    "narration": "for Assets:Cash"}])["sentences"]
    assert said == ['2026-12-16 Income:Salary -> Shop 4.00 USD goes to Gifts. What it was: "for Assets:Cash"']


def test_an_undo_of_one_entry_shows_all_of_it(web, root):
    payee = " ".join(["Expenses:Travel"] * 8)
    accounts = ["Groceries", "Dining", "Gifts", "Travel"]
    legs = [{"account": f"Expenses:{a}", "amount": f"{n}.25"} for n, a in enumerate(accounts, 1)]
    web.do("tx.add", date="2026-12-16", payee=payee, narration="a long day",
           postings=[*legs, {"account": "Assets:Bank:Checking"}])
    parts = "; ".join([f"{a} {n}.25 USD" for n, a in enumerate(accounts, 1)] + ["Checking -11.00 USD"])
    assert web.preview("changes.undo")["sentences"] == [f"Goes away: 2026-12-16 {payee} / a long day [{parts}]"]
    # A posting with no amount in the file, two entries, and an account.
    add(root, "".join(f'\n2026-12-1{n} ! "Shop {n}" "" #trip\n  Expenses:Gifts  {n}.50 USD\n  Assets:Cash\n'
                      for n in (1, 2)))
    path = root / BOOK / "accounts.beancount"
    path.write_text(path.read_text(encoding="utf-8") + '2026-01-01 open Expenses:Pets USD\n  note: "a cat"\n',
                    encoding="utf-8", newline="\n")
    commit_all(root)
    assert web.preview("changes.undo")["sentences"] == [
        'Goes away: the category Pets, open from 2026-01-01, in USD (its note: "a cat")',
        *(f"Goes away: 2026-12-1{n} ! Shop {n} #trip [Gifts {n}.50 USD; Cash -{n}.50 USD]" for n in (1, 2))]


def test_an_undo_of_an_edit_shows_both_versions(web, root):
    item = first_line(web)
    web.do("tx.edit", tx_id=item["tx_id"], payee="Assets:Cash", account="Expenses:Gifts")
    said = web.preview("changes.undo")["sentences"]
    assert said[0].startswith("This will change back: ") and " Assets:Cash" in said[0] and "Gifts " in said[0]
    assert said[1].startswith("To this: ") and item["payee"] in said[1] and "Uncategorized" in said[1]
    path = root / YEAR  # A change of the metadata only: the two lines would be the same.
    text = path.read_text(encoding="utf-8")
    add(root, '\n2026-12-16 * "Corner Shop" ""\n  memo: "old"\n  Expenses:Gifts  1.00 USD\n  Assets:Cash\n', "one")
    path.write_text(path.read_text(encoding="utf-8").replace('memo: "old"', 'memo: "new"'), encoding="utf-8",
                    newline="\n")
    commit_all(root, "two")
    assert web.preview("changes.undo")["sentences"] == [
        "The details of this will change back: 2026-12-16 Corner Shop [Gifts 1.00 USD; Cash -1.00 USD]",
        'Its detail "memo" goes back to "old".']
    assert text in path.read_text(encoding="utf-8")


def test_an_undo_of_a_rule_names_it(web):
    web.do("rules.add", payee="Expenses:Travel", account="Expenses:Gifts")
    assert web.preview("changes.undo")["sentences"] == [
        'The rule for new lines from "Expenses:Travel" goes away. It sends them to Gifts.']
    web.do("changes.undo")
    assert web.preview("changes.undo")["sentences"] == [
        'The rule for new lines from "Expenses:Travel" comes back. It sends them to Gifts.']


def test_a_change_that_cannot_be_shown_in_full_gets_no_preview(web, root, monkeypatch):
    monkeypatch.setattr(household_actions, "SENTENCES_MAX", 3)
    legs = [{"account": a, "amount": "1.00"} for a in ("Expenses:Gifts", "Expenses:Travel", "Expenses:Dining")]
    data = {"date": "2026-12-16", "payee": "X", "postings": [*legs, {"account": "Assets:Cash"}]}
    got = refused(web.post("preview", {"action": "tx.add", "input": data}), 403, "not-allowed")
    assert "cannot show" in got["error"] and not web.app.house._previews
    with pytest.raises(household_actions.Refusal, match="cannot show"):
        household_actions.sentences_of("plan.apply", {"ok": True}, {}, {}, "USD", root)


# The money of the household


@pytest.fixture
def euro(root):
    """The demo with two accounts in another currency, one of an investment, and entries in them."""
    path = root / BOOK / "accounts.beancount"
    text = ("2025-01-01 open Assets:Bank:Euro EUR\n2025-01-01 open Expenses:Euro EUR\n"
            "2025-01-01 open Assets:Fund\n2025-01-01 open Assets:Fund:Units UNITS\n")
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")
    add(root, '\n2026-12-16 * "Abroad" "euro"\n  import-id: "csv:e/1"\n  Expenses:Euro  5.00 EUR\n'
              '  Assets:Bank:Euro  -5.00 EUR\n'
              '\n2026-12-16 ! "Abroad" "waits"\n  Expenses:Uncategorized  6.00 EUR @ 1.10 USD\n'
              '  Assets:Bank:Checking  -6.60 USD\n'
              '\n2026-12-16 * "Broker" "units"\n  Assets:Fund:Units  2 UNITS {10.00 USD}\n'
              '  Assets:Bank:Checking  -20.00 USD\n', "abroad")
    path = root / BOOK / "accounts.beancount"
    path.write_text(path.read_text(encoding="utf-8").replace("open Expenses:Uncategorized            USD",
                                                             "open Expenses:Uncategorized"),
                    encoding="utf-8", newline="\n")
    commit_all(root)
    assert not core.load_ledger(core.load_books(root), "").errors
    return root


def test_the_pages_change_only_entries_in_the_money_of_the_household(euro):
    web = Browser(euro)
    ledger = web.app.house.ledger()
    ids = {e.narration: ledger.tx_id(e) for e in ledger.transactions()}
    mine = next(e for e in ledger.transactions() if e.payee and "Expenses:Groceries" in [p.account for p in e.postings]
                and e.postings[0].units.currency == "USD" and len(e.postings) == 2)
    total = next(p.units.number for p in mine.postings if p.account == "Expenses:Groceries")
    head, before = git(euro, "rev-parse", "HEAD"), files(euro, ".git", ".ingest")
    split = [{"account": "Expenses:Gifts", "amount": "1.00", "currency": "EUR"},
             {"account": "Expenses:Travel", "amount": str(total - 1)}]
    for action, data in (
            ("tx.edit", {"tx_id": ids["euro"], "narration": "new"}),
            ("tx.edit", {"tx_id": f" {ids['units'].upper()} ", "narration": "new"}),
            ("tx.edit", {"tx_id": ledger.tx_id(mine), "splits": split}),
            ("tx.edit", {"tx_id": ledger.tx_id(mine), "account": "Expenses:Euro"}),
            ("review.decide", {"decisions": [{"tx_id": ids["waits"], "account": "Expenses:Travel"}]}),
            ("plan.apply", {"edits": [{"import_id": "csv:e/1", "narration": "new"}]}),
            ("rules.add", {"payee": "Abroad", "account": "Expenses:Euro"}),
            ("accounts.add", {"account": "Expenses:Pets", "currency": "EUR"}),
            ("tx.add", {"date": "2026-12-16", "payee": "X", "postings": [
                {"account": "Expenses:Euro", "amount": "5", "currency": "EUR"},
                {"account": "Assets:Bank:Euro", "currency": "EUR"}]})):
        with pytest.raises(household_actions.Refusal) as refusal:
            web.app.house._household_only(action, data)
        assert refusal.value.sentence == household_actions.OTHER_MONEY, action
        if action != "plan.apply":
            got = refused(web.post("preview", {"action": action, "input": data}), 403, "not-allowed")
            assert got["error"] == household_actions.OTHER_MONEY, action
    assert git(euro, "rev-parse", "HEAD") == head and files(euro, ".git", ".ingest") == before
    assert web.do("tx.edit", tx_id=ledger.tx_id(mine), narration="mine")["written"]


def test_the_money_is_checked_again_before_the_write(euro, monkeypatch):
    web = Browser(euro)
    seen = web.preview("accounts.add", account="Expenses:Pets")
    calls = []
    real = web.app.house._household_only
    monkeypatch.setattr(web.app.house, "_household_only", lambda *a: (calls.append(a[0]), real(*a))[1])
    assert web.commit(seen["preview_id"]).status_code == 200
    assert calls == ["accounts.add"] * 2  # The dry run under the lock, and the write.


EURO = '\n2026-12-16 * "Abroad" "more"\n  Expenses:Euro  5.00 EUR\n  Assets:Bank:Euro\n'
SHARE = '\n2026-12-16 * "Broker" "more"\n  Assets:Fund:Units  2 UNITS {10.00 USD}\n  Assets:Bank:Checking\n'
PRICED = ('\n2026-12-16 * "Abroad" "priced"\n  Expenses:Gifts  5.00 USD @ 0.90 EUR\n  Assets:Bank:Euro  -4.50 EUR\n')


@pytest.mark.parametrize("text", [
    EURO, SHARE, PRICED, "\n2026-12-16 price EUR 1.10 USD\n", "\n2026-12-17 balance Assets:Bank:Euro -5.00 EUR\n",
    "\n2026-01-01 open Expenses:Other EUR\n", '\n2026-12-16 note Assets:Bank:Euro "x"\n'])
@pytest.mark.parametrize("way", ["take away", "bring back"])
def test_an_undo_never_changes_other_money(euro, text, way):
    web = Browser(euro)
    add(euro, text, "bookbot tx.add: one")
    if way == "bring back":
        path = euro / YEAR
        path.write_text(path.read_text(encoding="utf-8").replace(text, ""), encoding="utf-8", newline="\n")
        commit_all(euro, "one less")
    before, head = files(euro, ".git", ".ingest"), git(euro, "rev-parse", "HEAD")
    assert web.own("history")["can_undo"] is False
    got = refused(web.post("preview", {"action": "changes.undo", "input": {}}), 403, "not-allowed")
    assert got["error"] == household_actions.OTHER_MONEY
    assert files(euro, ".git", ".ingest") == before and git(euro, "rev-parse", "HEAD") == head


def test_the_money_of_an_undo_is_checked_again_under_the_lock(root, monkeypatch):
    web = Browser(root)
    add(root, '\n2026-12-16 * "Corner Shop" ""\n  Expenses:Gifts  1.00 USD\n  Assets:Cash\n', "one")
    assert web.own("history")["can_undo"] is True
    seen, held, real = web.preview("changes.undo"), [], web.app.house._undo_household_only

    def check(*args):
        held.append(web.app.house.gate.locked())
        return real(*args)

    monkeypatch.setattr(web.app.house, "_undo_household_only", check)
    assert web.commit(seen["preview_id"]).status_code == 200 and held == [True, True]


def test_a_book_with_no_one_currency_changes_no_money_here(root):
    main = root / BOOK / "main.beancount"
    text = main.read_text(encoding="utf-8")
    assert 'option "operating_currency" "USD"\n' in text
    main.write_text(text.replace('option "operating_currency" "USD"\n', ""), encoding="utf-8", newline="\n")
    commit_all(root)
    add(root, '\n2026-12-16 * "Corner Shop" ""\n  Expenses:Gifts  1.00 USD\n  Assets:Cash\n', "one")
    web = Browser(root)
    head, before = git(root, "rev-parse", "HEAD"), files(root, ".git", ".ingest")
    legs = [{"account": "Expenses:Gifts", "amount": "5", "currency": "MXN"}, {"account": "Assets:Cash",
                                                                              "currency": "MXN"}]
    for action, data in (("accounts.add", {"account": "Expenses:Pets", "currency": "MXN"}),
                         ("accounts.add", {"account": "Expenses:Pets"}), ("changes.undo", {}),
                         ("review.decide", decision(first_line(web))),
                         ("tx.add", {"date": "2026-12-16", "payee": "X", "postings": legs})):
        got = refused(web.post("preview", {"action": action, "input": data}), 403, "not-allowed")
        assert got["error"] == household_actions.NO_CURRENCY, action
    assert web.own("history")["can_undo"] is False
    assert git(root, "rev-parse", "HEAD") == head and files(root, ".git", ".ingest") == before
    assert web.do("prefs.save", view={"home": "spending"})["written"]  # Nothing about money.


# A repo with two books


@pytest.fixture
def two(root):
    """The demo with a second book, "shop", that has its own folder, and a commit in it."""
    path = root / "books.yaml"
    shop = "\n  shop:\n    main: books/shop/main.beancount\n    ledger_dir: books/shop\n\n# The owner"
    path.write_text(path.read_text(encoding="utf-8").replace("\n# The owner", shop, 1), encoding="utf-8", newline="\n")
    (root / "books/shop/years").mkdir(parents=True)
    for name, text in (("main", 'option "title" "Shop"\noption "operating_currency" "USD"\n'
                        'include "accounts.beancount"\ninclude "years/*.beancount"\n'),
                       ("accounts", "2025-01-01 open Assets:Till USD\n2025-01-01 open Expenses:Rent USD\n"),
                       ("years/2026", "; The year.\n")):
        (root / f"books/shop/{name}.beancount").write_text(text, encoding="utf-8", newline="\n")
    commit_all(root, "two books")
    config._load.cache_clear()  # A process reads books.yaml one time.
    return root


MAKE_APP = household_wsgi.make_app


def two_browser(root: Path, monkeypatch, book: str = "personal"):
    monkeypatch.setattr(household_wsgi, "make_app", lambda root, _, port, mode: MAKE_APP(root, book, port, mode))
    return Browser(root)


RENT = '\n2026-12-16 * "Landlord" "rent"\n  Expenses:Rent  900.00 USD\n  Assets:Till\n'


def test_an_undo_never_reaches_another_book(two, monkeypatch):
    web = two_browser(two, monkeypatch)
    shop = two / "books/shop/years/2026.beancount"
    shop.write_text(shop.read_text(encoding="utf-8") + RENT, encoding="utf-8", newline="\n")
    commit_all(two, "bookbot tx.add: an entry")
    before, head = files(two, ".git", ".ingest"), git(two, "rev-parse", "HEAD")
    got = refused(web.post("preview", {"action": "changes.undo", "input": {}}), 403, "not-allowed")
    assert "Landlord" not in json.dumps(got) and "this book" in got["error"]
    history = web.own("history")
    assert history["can_undo"] is False and history["changes"][0]["what"] == "Changed another book"
    shop.write_text(shop.read_text(encoding="utf-8").replace("900", "901"), encoding="utf-8", newline="\n")
    add(two, '\n2026-12-16 * "Mixed" ""\n  Expenses:Gifts  1.00 USD\n  Assets:Cash\n', "one change of two books")
    refused(web.post("preview", {"action": "changes.undo", "input": {}}), 403, "not-allowed")
    git(two, "reset", "-q", "--hard", head.strip())
    assert files(two, ".git", ".ingest") == before
    web.do("review.decide", **decision(first_line(web)))
    assert web.own("history")["can_undo"] is True
    web.do("changes.undo")
    assert files(two, ".git", ".ingest") == before


@pytest.mark.parametrize("before", [b"// a draft of the other book\n", None])
@pytest.mark.parametrize("mine, theirs", [("shop", "personal"), ("personal", "shop")])
def test_an_undo_never_brings_the_pages_of_another_book(two, monkeypatch, mine, theirs, before):
    """A reset of pages with a change that was never committed gives a commit with no file. It names its book."""
    pages = {name: two / "books" / name / "dashboards.tsx" for name in ("personal", "shop")}
    pages["shop"].write_bytes(pages["personal"].read_bytes())
    commit_all(two, "pages of the shop")
    if before is None:
        pages[theirs].unlink()
    else:
        pages[theirs].write_bytes(before)
    other = two_browser(two, monkeypatch, theirs)
    other.do("pages.reset")
    assert git(two, "show", "--name-only", "--format=", "HEAD") == ""
    head, start = git(two, "rev-parse", "HEAD"), files(two, ".git", ".ingest")
    web = two_browser(two, monkeypatch, mine)
    history = web.own("history")
    assert history["can_undo"] is False and history["changes"][0]["what"] == "Changed another book"
    refused(web.post("preview", {"action": "changes.undo", "input": {}}), 403, "not-allowed")
    with pytest.raises(ops.OpError, match="not a change of the standard pages"):
        ops.run("pages.undo", {"root": str(two), "book": mine, "dry_run": False, "commit": True}, custom.PAGE_OPS)
    assert files(two, ".git", ".ingest") == start and git(two, "rev-parse", "HEAD") == head
    history = other.own("history")  # The book that it is of can take it back.
    assert history["can_undo"] is True and history["changes"][0]["what"] == "Put the standard pages back"
    other.do("changes.undo")
    assert (pages[theirs].read_bytes() if pages[theirs].exists() else None) == before
    assert files(two, ".git", ".ingest")[f"books/{mine}/dashboards.tsx"] == start[f"books/{mine}/dashboards.tsx"]


def test_an_empty_commit_that_names_no_pages_is_not_of_bookbot(two, monkeypatch):
    git(two, "commit", "-q", "--allow-empty", "-m", "bookbot pages.reset: x\n\nBookbot-Before: none")
    history = two_browser(two, monkeypatch).own("history")
    assert history["can_undo"] is False and history["changes"][0]["what"].startswith("Changed outside these pages")


def test_an_undo_of_a_file_that_two_books_load_is_refused(two, monkeypatch):
    main = two / "books/shop/main.beancount"
    main.write_text(main.read_text(encoding="utf-8") + 'include "../personal/years/2026.beancount"\n', encoding="utf-8",
                    newline="\n")
    add(two, '\n2026-12-16 * "Both" ""\n  Expenses:Gifts  1.00 USD\n  Assets:Cash\n', "both")
    web = two_browser(two, monkeypatch)
    refused(web.post("preview", {"action": "changes.undo", "input": {}}), 403, "not-allowed")


def test_the_banks_of_another_book_are_not_there(two, monkeypatch):
    from bookbot.connectors import simplefin

    path = two / "sources.yaml"
    bank = ("steps:\n  - id: shop-bank\n    connector: simplefin\n    writes: [books/shop/years/*.beancount]\n"
            "    options: {out: 'books/shop/years/{year}.beancount', book: shop}\n")
    path.write_text(path.read_text(encoding="utf-8").replace("steps:\n", bank, 1), encoding="utf-8", newline="\n")
    commit_all(two)
    before = files(two, ".git", ".ingest")
    web = two_browser(two, monkeypatch)
    assert [b["id"] for b in web.own("banks")["banks"]] == ["everyday-card"]
    refused(web.post("jobs/refresh", {"step": "shop-bank"}), 403, "not-allowed")
    token = base64.b64encode(b"https://bridge.simplefin.org/simplefin/claim/abc").decode()
    with simplefin.using_http(lambda request: pytest.fail("a request")):
        for body in ({"token": token, "step": "shop-bank"}, {"token": token}):  # The second: the same place to keep it.
            refused(web.post("simplefin/claim", body), 403, "not-allowed")
    shop = two_browser(two, monkeypatch, "shop")
    assert [b["id"] for b in shop.own("banks")["banks"]] == ["shop-bank"]
    refused(shop.post("jobs/refresh", {"step": "everyday-card"}), 403, "not-allowed")
    assert files(two, ".git", ".ingest") == before


# Jobs


def test_a_refresh_is_a_preview_job_then_a_job_that_saves(web, root):
    head = git(root, "rev-parse", "HEAD")
    started = web.post("jobs/refresh", {"step": "everyday-card"})
    assert started.status_code == 202
    seen = web.job(started.get_json()["job"])
    assert seen["state"] == "done" and seen["sentences"] == [
        "5 new lines come in.", "2 of them will wait for you to say what they are."]
    assert git(root, "rev-parse", "HEAD") == head and not git(root, "status", "-s")
    refused(web.commit(seen["preview_id"]), 403, "not-allowed")  # Only jobs/refresh takes the preview of a refresh.
    job = web.post("jobs/refresh", {"step": "everyday-card", "preview_id": seen["preview_id"]}).get_json()["job"]
    done = web.job(job)
    assert done["state"] == "done" and done["sentences"][0] == "The refresh is done: 5 new lines.", done
    assert git(root, "rev-list", "--count", f"{head.strip()}..HEAD").strip() == "1"
    assert not web.app.house.gate.locked() and HELD_ENV not in os.environ
    refused(web.post("jobs/refresh", {"step": "everyday-card", "preview_id": seen["preview_id"]}), 403, "not-allowed")
    web.tab()
    refused(web.get(f"/_bookbot/jobs/{job}"), 404, "not-allowed")  # The job of another session.


def test_a_refresh_after_a_new_commit_adds_nothing(web, root):
    seen = web.job(web.post("jobs/refresh", {"step": "everyday-card"}).get_json()["job"])
    (root / "note.md").write_text("x\n", encoding="utf-8", newline="\n")
    commit_all(root)
    head = git(root, "rev-parse", "HEAD")
    job = web.post("jobs/refresh", {"step": "everyday-card", "preview_id": seen["preview_id"]}).get_json()["job"]
    got = web.job(job)
    assert (got["ok"], got["state"], got["code"]) == (False, "failed", "changed-since-preview")
    assert git(root, "rev-parse", "HEAD") == head and not web.app.house.gate.locked()


def start_refresh(web, preview_id: str = "") -> dict:
    body = {"step": "everyday-card", **({"preview_id": preview_id} if preview_id else {})}
    return web.job(web.post("jobs/refresh", body).get_json()["job"])


@pytest.mark.parametrize("what", ["a commit", "the bank file", "the time"])
def test_a_refresh_that_changed_since_its_preview_offers_a_new_one(web, root, what):
    seen = start_refresh(web)
    if what == "a commit":
        (root / "note.md").write_text("x\n", encoding="utf-8", newline="\n")
        commit_all(root)
    elif what == "the bank file":
        [path] = (root / "inbox").rglob("*.csv")
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        path.write_text("".join(lines[:-1]), encoding="utf-8", newline="\n")
    else:
        web.clock.now += 600
    before, head = files(root, ".git", ".ingest"), git(root, "rev-parse", "HEAD")
    got = start_refresh(web, seen["preview_id"])
    assert (got["ok"], got["state"], got["code"]) == (False, "failed", "changed-since-preview")
    again = got["preview"]
    assert again["preview_id"] == got["preview_id"] != seen["preview_id"] and again["warnings"] == []
    assert got["sentences"][1:] == again["sentences"] and "new preview" in got["sentences"][0]
    assert again["sentences"][0] == ("4 new lines come in." if what == "the bank file" else "5 new lines come in.")
    assert files(root, ".git", ".ingest") == before and git(root, "rev-parse", "HEAD") == head
    refused(web.post("jobs/refresh", {"step": "everyday-card", "preview_id": seen["preview_id"]}), 403, "not-allowed")
    mine, csrf = web.client, web.csrf
    web.tab()  # The new id is of the session that asked.
    refused(web.post("jobs/refresh", {"step": "everyday-card", "preview_id": again["preview_id"]}), 403, "not-allowed")
    web.client, web.csrf = mine, csrf
    done = start_refresh(web, again["preview_id"])
    assert done["state"] == "done" and "preview" not in done
    assert git(root, "rev-list", "--count", f"{head.strip()}..HEAD").strip() == "1"


def test_a_refresh_that_is_not_possible_any_more_offers_nothing(web, root):
    seen = start_refresh(web)
    (root / BOOK / "imports/2026.beancount").write_bytes(b"; mine\n")
    commit_all(root)
    (root / BOOK / "imports/2026.beancount").write_bytes(b"; mine, and more\n")
    got = start_refresh(web, seen["preview_id"])
    assert got["code"] == "changed-since-preview" and "preview" not in got and "preview_id" not in got
    assert len(got["sentences"]) == 1 and "Load the page again" in got["sentences"][0]


def test_a_job_that_crashes_says_nothing_of_why(web, monkeypatch):
    def boom(*args, **kw):
        raise RuntimeError("/home/me/SECRET")

    monkeypatch.setattr(web.app.house, "_refresh_dry", boom)
    got = web.job(web.post("jobs/refresh", {"step": "everyday-card"}).get_json()["job"])
    assert got["code"] == "check-failed" and "SECRET" not in json.dumps(got)


def refresh(web, step: str = "everyday-card") -> dict:
    """The end of a refresh: its preview, then the refresh itself."""
    seen = web.job(web.post("jobs/refresh", {"step": step}).get_json()["job"])
    assert seen["state"] == "done", seen
    return web.job(web.post("jobs/refresh", {"step": step, "preview_id": seen["preview_id"]}).get_json()["job"])


@pytest.mark.parametrize("when", ["before the preview", "after it"])
@pytest.mark.parametrize("what", ["staged settings", "an edit of the imports"])
def test_a_refresh_never_commits_a_change_of_somebody_else(web, root, when, what):
    name = "books.yaml" if what == "staged settings" else f"{BOOK}/imports/2026.beancount"
    head = git(root, "rev-parse", "HEAD")
    seen = web.job(web.post("jobs/refresh", {"step": "everyday-card"}).get_json()["job"])
    path = root / name
    mine = path.read_text(encoding="utf-8") + ("# mine\n" if name == "books.yaml" else "; mine\n")
    path.write_text(mine, encoding="utf-8", newline="\n")
    if what == "staged settings":
        git(root, "add", name)
    status = git(root, "status", "--porcelain")
    body = {"step": "everyday-card", **({"preview_id": seen["preview_id"]} if when == "after it" else {})}
    got = web.job(web.post("jobs/refresh", body).get_json()["job"])
    assert got["state"] == "failed" and "not saved in its history" in got["sentences"][0], got
    assert git(root, "rev-parse", "HEAD") == head and git(root, "status", "--porcelain") == status
    assert path.read_text(encoding="utf-8") == mine


def settings(root: Path, *lines: str) -> None:
    """More settings of the pipeline in sources.yaml, committed."""
    path = root / "sources.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "pipeline:\n", "pipeline:\n" + "".join(f"  {line}\n" for line in lines), 1), encoding="utf-8", newline="\n")
    commit_all(root, "settings")


def hook(root: Path, name: str, text: str) -> Path:
    path = root / ".git/hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return path


def committed(root: Path) -> list[str]:
    return git(root, "show", "--name-only", "--format=", "HEAD").split()


IMPORTS, RUNS = f"{BOOK}/imports/2026.beancount", f"{BOOK}/imports/runs.beancount"


def test_the_log_of_a_refresh_that_failed_does_not_stop_the_next_one(web, root):
    settings(root, f"log: {RUNS}")
    stop = hook(root, "pre-commit", "exit 1")
    head = git(root, "rev-parse", "HEAD")
    for _ in range(2):
        assert refresh(web)["code"] == "check-failed" and git(root, "rev-parse", "HEAD") == head
        assert git(root, "status", "--porcelain") == f"?? {RUNS}\n"  # The log only.
    stop.unlink()
    assert refresh(web)["sentences"][0] == "The refresh is done: 5 new lines."
    assert committed(root) == [IMPORTS, RUNS] and not git(root, "status", "-s")
    log = (root / RUNS).read_text(encoding="utf-8")
    assert log.count('custom "ingest-run"') == 3 and web.own("banks")["banks"][0]["last_refresh"]
    stop = hook(root, "pre-commit", "exit 1")  # And with a log that is in the last commit.
    assert refresh(web)["code"] == "check-failed" and git(root, "status", "--porcelain") == f" M {RUNS}\n"
    stop.unlink()
    assert refresh(web)["state"] == "done" and committed(root) == [RUNS]


PLACES = ["books.yaml", "sources.yaml", f"{BOOK}/main.beancount", f"{BOOK}/locks.beancount", IMPORTS, YEAR,
          f"{BOOK}/accounts.beancount", f"{BOOK}/rules/categorize.yaml", f"{BOOK}/locks-of-mine.beancount",
          f"{BOOK}/.hidden.beancount", f".ingest/{BOOK}/runs.beancount", "runs.beancount", "docs/decisions.md",
          f"{BOOK}/imports/../main.beancount", f"./{BOOK}/imports/runs.beancount", f"{BOOK}/imports", f"{BOOK}/run.log",
          f"{BOOK}/imports/2031.beancount", "books/other/runs.beancount", f"{BOOK}/Main.beancount"]


@pytest.mark.parametrize("log", [*PLACES, "snapshot", "outside"])
def test_a_refresh_does_not_run_with_its_log_at_another_place(web, root, tmp_path, log):
    if log == "snapshot":
        log = web.app.house.books.names.snapshot_file
    elif log == "outside":
        log = (tmp_path / "runs.beancount").as_posix()
    good = start_refresh(web)
    settings(root, f"log: {json.dumps(log)}")
    before, head = files(root, ".git", ".ingest"), git(root, "rev-parse", "HEAD")
    web.own("banks")
    for body in ({}, {"preview_id": good["preview_id"]}):
        got = refused(web.post("jobs/refresh", {"step": "everyday-card", **body}), 403, "not-allowed")
        assert got["error"] == household_actions.ODD_PLACES
    assert files(root, ".git", ".ingest") == before and git(root, "rev-parse", "HEAD") == head
    assert not (tmp_path / "runs.beancount").exists()


@pytest.mark.parametrize("how", ["a link", "a hard link", "a linked folder"])
def test_a_log_that_is_another_file_by_another_name_is_refused(web, root, how):
    log = root / BOOK / "imports/runs.beancount"
    try:
        if how == "a link":
            log.symlink_to(root / BOOK / "main.beancount")
        elif how == "a hard link":
            os.link(root / BOOK / "accounts.beancount", log)
            os.link(root / BOOK / "main.beancount", root / BOOK / "imports/more.beancount")
        else:
            (root / BOOK / "more").symlink_to(root / BOOK / "imports", target_is_directory=True)
    except OSError:
        pytest.skip("this system does not let the test make a link")
    place = {"a link": RUNS, "a hard link": f"{BOOK}/imports/more.beancount",
             "a linked folder": f"{BOOK}/more/runs.beancount"}[how]
    if how == "a hard link":  # The books load each of them two times now: only the place counts here.
        pipeline = household_actions.bank_pipeline(root)
        assert web.app.house._log_problem(pipeline.model_copy(update={
            "pipeline": pipeline.pipeline.model_copy(update={"log": place})}))
        return
    settings(root, f"log: {place}")
    refused(web.post("jobs/refresh", {"step": "everyday-card"}), 403, "not-allowed")


def test_the_log_of_another_book_is_refused(two, monkeypatch):
    settings(two, "log: books/shop/years/runs.beancount")
    web = two_browser(two, monkeypatch)
    refused(web.post("jobs/refresh", {"step": "everyday-card"}), 403, "not-allowed")


@pytest.mark.parametrize("folder", ["books", BOOK, f"{BOOK}/state", ".git", ".git/x", ".", "", "..", "../x", "docs",
                                    "books.yaml", "/tmp/x", "a/../../b"])
def test_a_refresh_does_not_run_with_its_state_at_another_place(web, root, folder):
    settings(root, f"state_dir: {json.dumps(folder)}")
    before, head = files(root), git(root, "rev-parse", "HEAD")
    refused(web.post("jobs/refresh", {"step": "everyday-card"}), 403, "not-allowed")
    assert files(root) == before and git(root, "rev-parse", "HEAD") == head


def test_a_refresh_with_a_state_folder_of_its_own(web, root):
    settings(root, "state_dir: .state/run")
    assert refresh(web)["state"] == "done" and committed(root) == [IMPORTS]
    assert (root / ".state/run/status.json").is_file() and not git(root, "status", "-s")


@pytest.mark.parametrize("tracked", [True, False])
@pytest.mark.parametrize("how", ["a comment", "a changed entry", "an entry of the books", "gone"])
def test_a_log_with_a_change_of_its_owner_stops_a_refresh(web, root, tracked, how):
    settings(root, f"log: {RUNS}")
    path = root / RUNS
    if tracked:
        assert refresh(web)["state"] == "done"
    else:
        hook(root, "pre-commit", "exit 1")
        assert refresh(web)["state"] == "failed"
        (root / ".git/hooks/pre-commit").unlink()
    text = path.read_text(encoding="utf-8")
    if how == "gone":
        path.unlink()
    else:
        path.write_text({"a comment": text + "\n; mine\n", "a changed entry": text.replace("  trigger:", "  mine:"),
                         "an entry of the books": text + '\n2026-12-16 note Assets:Cash "mine"\n'}[how],
                        encoding="utf-8", newline="\n")
    before, head = files(root, ".git", ".ingest"), git(root, "rev-parse", "HEAD")
    if how == "gone" and not tracked:  # Nothing of it was ever saved: the next one starts a new log.
        assert refresh(web)["state"] == "done"
        return
    answer = web.post("jobs/refresh", {"step": "everyday-card"})
    if answer.status_code == 202:
        assert web.job(answer.get_json()["job"])["sentences"] == [household_actions.NOT_SAVED_YET]
    else:  # No log at all any more.
        refused(answer, 403, "not-allowed")
    assert files(root, ".git", ".ingest") == before and git(root, "rev-parse", "HEAD") == head


def test_what_the_runner_alone_can_have_done_to_a_log():
    from bookbot.pipeline import runner

    def log(*runs: int, start: str = runner.LOG_HEADER, keep: int = 3,
            extra: dict[int, dict[str, str]] | None = None) -> str:
        text = start
        for n in runs:
            run = {"id": f"r{n}", "started": "2026-12-16T07:00", "trigger": "button", "status": "ok",
                   "summary": 'a "b"', **(extra or {}).get(n, {})}
            steps = [{"id": "card", "name": "Card", "status": "failed", "counts": {"new": n}, "message": "x\\y"}]
            text = runner.trim_log(text.rstrip("\n") + "\n" + runner.log_entries(run, steps), keep)
        return text

    def grew(old: str | None, new: str | None) -> bool:
        return household_actions.log_grew(*(None if x is None else x.encode("utf-8") for x in (old, new)), 3)

    rec = {1: {"partial": "record"}}
    rec_meta = {2: {"partial": "record", "alerts": "one alert", "not_due": "mail"}}
    for old, new in ((log(1), log(1, 2)), (None, log(1)), (log(1, 2, 3), log(1, 2, 3, 4)), (log(1), log(1)),
                     (log(1, 2, 3), log(1, 2, 3, 4, 5, 6, 7)), (None, None),
                     (log(1), log(1, 2).replace("\n", "\r\n")),
                     (None, log(1, extra=rec)),
                     (log(1), log(1, 2, extra=rec_meta)),
                     (log(1, 2, 3, extra=rec), log(1, 2, 3, 4, extra=rec))):
        assert grew(old, new), (old, new)
        assert new is None or household_actions.is_log(new)
    for old, new in ((log(1), None), (log(1, 2), log(1)), (log(1, 2), log(2)), (log(1), log(1) + "; x\n"),
                     (None, "; x\n" + log(1)), (log(1), log(1, 2).replace('"r1"', '"r9"')), (log(1), log(1, start="")),
                     (log(1), log(1) + '  note: "x"\n'), (log(1), log(1) + '2026-12-16 custom "year-lock" "2026"\n')):
        assert not grew(old, new), (old, new)
    assert not household_actions.log_grew(None, b"\xff", 3)
    for more in ('2026-12-16 * "x" ""\n', 'plugin "x"\n', "nonsense\n"):
        assert not household_actions.is_log(log(1) + more), more
    assert household_actions.is_log('; mine\ninclude "runs/*.beancount"\n')


def test_a_refresh_works_after_an_uncommitted_pipeline_record(web, root):
    settings(root, f"log: {RUNS}", "keep_runs: 1")
    rec = ops.call(
        "pipeline.record",
        {"root": str(root), "step": "everyday-card", "status": "ok", "counts": {"new": 1}, "dry_run": False},
        confirm="RECORD",
    )
    assert rec["ok"] and not rec["dry_run"]
    assert git(root, "status", "--porcelain") == f"?? {RUNS}\n"

    done = refresh(web)
    assert done["state"] == "done", done
    assert done["sentences"][0] == "The refresh is done: 5 new lines."
    assert RUNS in committed(root) and not git(root, "status", "-s")

    # Commit a partial: "record" run so HEAD:RUNS holds it; next refresh trims it via keep_runs: 1.
    rec2 = ops.call(
        "pipeline.record",
        {"root": str(root), "step": "everyday-card", "status": "ok", "counts": {"new": 1}, "dry_run": False},
        confirm="RECORD",
    )
    assert rec2["ok"]
    commit_all(root, "recorded")
    done2 = refresh(web)
    assert done2["state"] == "done", done2
    assert not git(root, "status", "-s")


def test_a_refresh_runs_no_command_of_the_sources_and_pushes_nothing(web, root, tmp_path):
    from bookbot.pipeline.sources import load_pipeline

    ran, far = tmp_path / "ran", tmp_path / "far.git"
    subprocess.run(["git", "init", "-q", "--bare", str(far)], check=True)
    git(root, "remote", "add", "origin", str(far))
    git(root, "config", "push.default", "current")
    text = f"import pathlib, sys; pathlib.Path({str(ran)!r}).mkdir(exist_ok=True); " \
           f"(pathlib.Path({str(ran)!r}) / sys.argv[1]).touch()"
    command = [sys.executable, "-c", text]
    settings(root, *(f"{key}: {json.dumps(value)}" for key, value in (
        ("preflight", [{"id": "a", "run": [*command, "preflight"]}]), ("push", True),
        ("checks", [{"id": "b", "run": [*command, "checks"]}]), ("pre_commit", [*command, "pre_commit"]))))
    assert load_pipeline(root / "sources.yaml").pipeline.push is True
    done = refresh(web)
    assert done["state"] == "done" and done["sentences"][0] == "The refresh is done: 5 new lines."
    assert not ran.exists() and git(far, "for-each-ref") == ""


def test_the_checks_of_the_books_still_run_in_a_refresh(web, root):
    """The new lines break a balance: check.all says so, and all of it goes back."""
    seen = start_refresh(web)
    from bookbot import checks

    real, head = checks.run_checks, git(root, "rev-parse", "HEAD")
    calls = []

    def run_checks(*args, **more):
        calls.append(more)
        rows = real(*args, **more)
        return [rows[0].model_copy(update={"ok": False}) if hasattr(rows[0], "model_copy") else rows[0], *rows[1:]]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(checks, "run_checks", run_checks)
        got = start_refresh(web, seen["preview_id"])
    assert calls and got["code"] == "check-failed" and git(root, "rev-parse", "HEAD") == head
    assert not git(root, "status", "-s")


def while_it_runs(monkeypatch, when: str, act) -> None:
    """Do something just before a command of the runner starts: the step, `git add` or `git commit`; or after it."""
    from bookbot.pipeline import proc

    real, before = proc.sh, not when.startswith("after ")
    word, seen = {"step": "household_actions", "add": "add", "commit": "commit"}[when.split()[-1]], []

    def sh(cmd, cwd, *args, **more):
        now = not seen and (any(word in c for c in cmd) if word == "household_actions" else word in cmd[:2])
        if now:
            seen.append(cmd)
        if now and before:
            act()
        out = real(cmd, cwd, *args, **more)
        if now and not before:
            act()
        return out

    monkeypatch.setattr(proc, "sh", sh)


def append(path: Path, text: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")


@pytest.mark.parametrize("log", [True, False])
@pytest.mark.parametrize("when", ["after add", "commit"])
def test_a_refresh_commits_the_version_that_was_staged(web, root, monkeypatch, when, log):
    if log:
        settings(root, f"log: {RUNS}")
    while_it_runs(monkeypatch, when, lambda: append(root / IMPORTS, "; a late change\n"))
    assert refresh(web)["sentences"][0] == "The refresh is done: 5 new lines."
    assert committed(root) == [IMPORTS, *([RUNS] if log else [])]
    assert "a late change" not in git(root, "show", f"HEAD:{IMPORTS}")
    assert (root / IMPORTS).read_text(encoding="utf-8") == git(root, "show", f"HEAD:{IMPORTS}") + "; a late change\n"
    assert git(root, "status", "--porcelain") == f" M {IMPORTS}\n"  # It waits for its owner, not staged.


@pytest.mark.parametrize("log", [True, False])
@pytest.mark.parametrize("when", ["after step", "add"])
@pytest.mark.parametrize("new", [True, False])
def test_an_import_file_that_is_saved_before_it_is_staged_stops_the_refresh(web, root, monkeypatch, when, log, new):
    name = IMPORTS
    if log:
        settings(root, f"log: {RUNS}")
    if new:  # A file that the refresh makes.
        name = f"{BOOK}/imports/card-2026.beancount"
        path = root / "sources.yaml"
        path.write_text(path.read_text(encoding="utf-8").replace(f"{BOOK}/imports/{{year}}.beancount",
                                                                 f"{BOOK}/imports/card-{{year}}.beancount"),
                        encoding="utf-8", newline="\n")
        commit_all(root)
    head = git(root, "rev-parse", "HEAD")
    while_it_runs(monkeypatch, when, lambda: append(root / name, "; a late change\n"))
    got = refresh(web)
    assert (got["state"], got["sentences"]) == ("failed", [household_actions.CHANGED_WHILE])
    assert git(root, "rev-parse", "HEAD") == head and git(root, "diff", "--cached", "--name-only") == ""
    assert (root / name).read_text(encoding="utf-8").endswith("; a late change\n")
    assert not web.app.house.gate.locked()


@pytest.mark.parametrize("staged", [True, False])
@pytest.mark.parametrize("fails", [True, False])
def test_a_new_file_of_somebody_else_in_the_same_folder_is_left_alone(web, root, monkeypatch, staged, fails):
    mine = root / BOOK / "imports/manual.beancount"

    def act() -> None:
        mine.write_text("; my own notes\n", encoding="utf-8", newline="\n")
        if staged:
            git(root, "add", mine.relative_to(root).as_posix())

    if fails:
        hook(root, "pre-commit", "exit 1")
    head = git(root, "rev-parse", "HEAD")
    while_it_runs(monkeypatch, "step", act)
    got = refresh(web)
    assert got["state"] == ("failed" if fails else "done"), got
    assert mine.read_text(encoding="utf-8") == "; my own notes\n"
    assert git(root, "status", "--porcelain") == f"{'A ' if staged else '??'} {BOOK}/imports/manual.beancount\n"
    if fails:
        assert git(root, "rev-parse", "HEAD") == head
    else:
        assert committed(root) == [IMPORTS] and git(root, "rev-parse", "HEAD^") == head


@pytest.mark.parametrize("dirty", [True, False])
def test_a_refresh_that_fails_leaves_what_somebody_saved_meanwhile(web, root, monkeypatch, dirty):
    notes = root / "books.yaml"
    if dirty:
        append(notes, "# before\n")
    other = root / BOOK / "imports/older.beancount"
    other.write_text("; older\n", encoding="utf-8", newline="\n")
    git(root, "add", other.relative_to(root).as_posix())
    git(root, "commit", "-q", "-m", "older")
    hook(root, "pre-commit", "exit 1")

    def act() -> None:
        append(notes, "# in the meantime\n")
        append(other, "; in the meantime\n")

    while_it_runs(monkeypatch, "step", act)
    text = notes.read_text(encoding="utf-8")
    assert refresh(web)["sentences"] == [household_actions.CHANGED_WHILE]
    assert notes.read_text(encoding="utf-8") == text + "# in the meantime\n"
    assert other.read_text(encoding="utf-8") == "; older\n; in the meantime\n"
    assert git(root, "status", "--porcelain").split() == ["M", "books.yaml", "M", other.relative_to(root).as_posix()]


@pytest.mark.parametrize("when", ["step", "commit"])
def test_a_log_that_somebody_saves_while_the_refresh_runs_is_not_committed(web, root, monkeypatch, when):
    settings(root, f"log: {RUNS}")
    assert refresh(web)["state"] == "done"
    head = git(root, "rev-parse", "HEAD")
    if when == "commit":
        hook(root, "pre-commit", "exit 1")
    while_it_runs(monkeypatch, when, lambda: append(root / RUNS, "; mine\n"))
    assert refresh(web)["sentences"] == [household_actions.CHANGED_WHILE]
    assert git(root, "rev-parse", "HEAD") == head
    [copy] = (root / ".ingest/kept").rglob("runs.beancount")
    assert "; mine\n" in copy.read_text(encoding="utf-8")


def test_a_hook_that_adds_a_file_to_the_commit_of_a_refresh_stops_it(web, root):
    hook(root, "pre-commit", "echo x > extra.txt\ngit add extra.txt")
    head = git(root, "rev-parse", "HEAD")
    assert refresh(web)["state"] == "failed"
    assert git(root, "rev-parse", "HEAD") == head and git(root, "status", "--porcelain") == "?? extra.txt\n"


def test_a_hook_sees_the_files_of_the_refresh_only(web, root, tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    hook(root, "pre-commit", f"git diff --cached --name-only > '{seen}'")
    append(root / "books.yaml", "# mine\n")
    while_it_runs(monkeypatch, "commit", lambda: git(root, "add", "books.yaml"))
    assert refresh(web)["state"] == "done"
    assert seen.read_text(encoding="utf-8") == f"{IMPORTS}\n"
    assert git(root, "status", "--porcelain") == "M  books.yaml\n"


@pytest.mark.parametrize("log", [True, False])
@pytest.mark.parametrize("when", ["add", "commit"])
def test_a_commit_of_another_program_during_a_refresh_stays_as_it_is(web, root, monkeypatch, when, log):
    if log:
        settings(root, f"log: {RUNS}")

    def act() -> None:
        tree = git(root, "rev-parse", "HEAD^{tree}").strip()
        new = git(root, "commit-tree", tree, "-p", "HEAD", "-m", "of another program").strip()
        git(root, "update-ref", "HEAD", new)

    before = files(root, ".git", ".ingest")
    while_it_runs(monkeypatch, when, act)
    got = refresh(web)
    assert got["state"] == "failed", got
    assert git(root, "log", "-1", "--format=%s") == "of another program\n"
    after = files(root, ".git", ".ingest")
    after.pop(RUNS, None)
    assert after == before and git(root, "diff", "--cached", "--name-only") == ""


@pytest.mark.parametrize("when", ["add", "commit"])
def test_a_merge_that_is_not_done_is_not_ended_by_a_refresh(web, root, monkeypatch, when):
    head = git(root, "rev-parse", "HEAD").strip()
    other = git(root, "commit-tree", "HEAD^{tree}", "-m", "a side").strip()
    place = root / ".git" / "MERGE_HEAD"
    while_it_runs(monkeypatch, when, lambda: place.write_bytes(f"{other}\n".encode()))
    assert refresh(web)["state"] == "failed" and git(root, "rev-parse", "HEAD").strip() == head
    assert not git(root, "status", "-s") and (when == "commit" or place.read_bytes() == f"{other}\n".encode())


def test_a_book_that_cannot_be_read_is_not_one_with_no_currency(web, root):
    (root / BOOK / "main.beancount").write_text("not a ledger\n", encoding="utf-8", newline="\n")
    refused(web.post("preview", {"action": "accounts.add", "input": {"account": "Expenses:Pets"}}), 422, "check-failed")


def test_a_refresh_whose_git_cannot_run_puts_all_back(web, root, monkeypatch):
    def boom(*args, **more):
        raise OSError("SECRET")

    head, seen = git(root, "rev-parse", "HEAD"), start_refresh(web)
    monkeypatch.setattr(household_actions._Refresh, "_commit", boom)
    got = start_refresh(web, seen["preview_id"])
    assert got["code"] == "check-failed" and "SECRET" not in json.dumps(got)
    assert git(root, "rev-parse", "HEAD") == head and not git(root, "status", "-s")


def test_a_file_that_is_staged_while_the_refresh_runs_is_not_in_its_commit(web, root, monkeypatch):
    """`git commit` takes all that is staged. The one of a refresh names its files."""
    from bookbot.pipeline import proc

    real = proc.sh

    def sh(cmd, cwd, *args, **more):
        if "household_actions" in " ".join(cmd):  # The step runs: another program stages a file now.
            (root / "books.yaml").write_text((root / "books.yaml").read_text(encoding="utf-8") + "# mine\n",
                                             encoding="utf-8", newline="\n")
            git(root, "add", "books.yaml")
        return real(cmd, cwd, *args, **more)

    monkeypatch.setattr(proc, "sh", sh)
    assert refresh(web)["state"] == "done"
    assert git(root, "show", "--name-only", "--format=", "HEAD").split() == [f"{BOOK}/imports/2026.beancount"]
    assert git(root, "status", "--porcelain") == "M  books.yaml\n" and web.own("history")["can_undo"] is False


def test_a_refresh_saves_the_files_of_its_own_step_only(web, root):
    """`writes` of the pipeline is for the runner and for a person. A file there is no part of a refresh of the page."""
    path = root / "sources.yaml"
    text = path.read_text(encoding="utf-8")
    check = f"import pathlib; pathlib.Path('{BOOK}/years/2026.beancount').open('ab').write(b'; more\\n')"
    more = (f"pipeline:\n  writes: ['{BOOK}/years/*.beancount']\n  checks:\n"
            f"    - {{id: odd, run: [{json.dumps(sys.executable)}, -c, {json.dumps(check)}]}}\n")
    path.write_text(text.replace("pipeline:\n", more, 1), encoding="utf-8", newline="\n")
    commit_all(root)
    assert refresh(web)["state"] == "done"
    assert git(root, "show", "--name-only", "--format=", "HEAD").split() == [f"{BOOK}/imports/2026.beancount"]


@pytest.mark.parametrize("out", ["books.yaml", f"{BOOK}/main.beancount", f"{BOOK}/locks.beancount",
                                 ".ingest/x.beancount", "other/{year}.beancount"])
def test_a_bank_that_would_write_to_a_protected_file_is_not_there(web, root, out):
    path = root / "sources.yaml"
    text = path.read_text(encoding="utf-8").replace(f"{BOOK}/imports/{{year}}.beancount", out).replace(
        f'writes: ["{BOOK}/imports/*.beancount"]', 'writes: ["*"]')
    path.write_text(text, encoding="utf-8", newline="\n")
    commit_all(root)
    if out.endswith(".yaml"):  # Not even a pipeline: the whole list is refused.
        refused(web.get("/_bookbot/banks"), 422, "check-failed")
        return
    assert web.own("banks")["banks"] == []
    refused(web.post("jobs/refresh", {"step": "everyday-card"}), 403, "not-allowed")


def test_a_connector_that_is_not_of_bookbot_is_never_imported(web, root, monkeypatch):
    """A connector of the repo and one of a plugin, next to the card: the page knows the card only, and no code of the
    others runs: not for the list, the preview, the refresh (its own process) or a claim."""
    from bookbot import connectors

    (root / "my_bank.py").write_text(
        "import pathlib\npathlib.Path(__file__).with_name('ran.txt').write_bytes(b'x')\n", encoding="utf-8",
        newline="\n")
    path = root / "sources.yaml"
    foreign = "".join(f"  - {{id: {i}, connector: {c}, writes: ['*'], needs: [everyday-card]}}\n"
                      for i, c in (("mine", '"my_bank:Bank"'), ("vendor", "example.vendor"), ("alias", "other")))
    path.write_text(path.read_text(encoding="utf-8").replace("steps:\n", "steps:\n" + foreign, 1), encoding="utf-8",
                    newline="\n")
    commit_all(root)
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.syspath_prepend(str(root))
    asked, real = [], connectors.load_connector
    monkeypatch.setattr(connectors, "load_connector", lambda name, *a: (asked.append(name), real(name, *a))[1])
    assert [b["id"] for b in web.own("banks")["banks"]] == ["everyday-card"]
    for step in ("mine", "vendor", "alias"):
        refused(web.post("jobs/refresh", {"step": step}), 403, "not-allowed")
        refused(web.post("simplefin/claim", {"token": "x", "step": step}), 403, "not-allowed")
    assert refresh(web)["sentences"][0] == "The refresh is done: 5 new lines."
    assert set(asked) == {"csv"} and not (root / "ran.txt").exists()


def test_a_rule_is_not_added_while_a_connector_would_be_loaded_for_it(web, root, monkeypatch):
    """The dry run of rules.add looks which step uses the rule. For that it loads the connector of each step."""
    from bookbot import connectors

    asked, real = [], connectors.load_connector
    monkeypatch.setattr(connectors, "load_connector", lambda name, *a: (asked.append(name), real(name, *a))[1])
    rule = {"payee": "Shop A", "account": "Expenses:Gifts"}
    path = root / "sources.yaml"
    text = path.read_text(encoding="utf-8")
    seen = web.preview("rules.add", **rule)
    rules = (root / BOOK / "rules/categorize.yaml").read_bytes()
    for name in ("example.vendor", '"my_bank:Bank"', "other", "[csv]", "3"):
        asked.clear()
        path.write_text(text.replace("steps:\n", f"steps:\n  - {{id: vendor, connector: {name}}}\n", 1),
                        encoding="utf-8", newline="\n")
        got = refused(web.post("preview", {"action": "rules.add", "input": rule}), 403, "not-allowed")
        assert got["error"] == household_actions.OTHER_CONNECTORS and str(root) not in json.dumps(got)
        assert asked == [], name
    refused(web.commit(seen["preview_id"]), 403, "not-allowed")  # And under the lock.
    assert asked == [] and (root / BOOK / "rules/categorize.yaml").read_bytes() == rules
    path.write_text(text.replace("steps:\n", "steps:\n  - {id: mine, run: [sh, -c, 'true']}\n", 1), encoding="utf-8",
                    newline="\n")
    assert web.preview("rules.add", **rule)["warnings"] == [] and set(asked) == {"csv"}  # A command is not looked up.


def test_what_is_wrong_with_the_sources_does_not_come_out_with_a_rule(web, root):
    rule = {"payee": "Shop A", "account": "Expenses:Gifts"}
    path = root / "sources.yaml"
    text = path.read_text(encoding="utf-8")
    for bad in ("steps: [", text.replace("connector: csv", "connector: csv\n    SECRET: 1"),
                text.replace("money_out: negative", "money_out: SECRET"), None, "steps: []\n"):
        if bad is None:
            path.unlink()
        else:
            path.write_text(bad, encoding="utf-8", newline="\n")
        [warning] = web.preview("rules.add", **rule)["warnings"]
        assert "SECRET" not in warning and "/" not in warning and "yaml" not in warning.lower()


def test_a_step_that_changed_after_the_preview_does_not_run(web, root, capsys):
    seen = web.job(web.post("jobs/refresh", {"step": "everyday-card"}).get_json()["job"])
    path = root / "sources.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("money_out: negative", "money_out: positive"),
                    encoding="utf-8", newline="\n")  # Not committed: HEAD is the same.
    job = web.post("jobs/refresh", {"step": "everyday-card", "preview_id": seen["preview_id"]}).get_json()["job"]
    assert web.job(job)["code"] == "changed-since-preview"
    argv = ["0" * 64, "--root", str(root), "--step", "everyday-card"]  # And in the process of the step.
    assert household_actions.run_bank_step(argv) == 1 and "the step changed" in capsys.readouterr().out


def test_a_step_that_is_a_command_is_not_for_the_browser(web, root):
    path = root / "sources.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace(
        "steps:\n", "steps:\n  - {id: mine, run: [sh, -c, 'touch ran']}\n", 1), encoding="utf-8", newline="\n")
    refused(web.post("jobs/refresh", {"step": "mine"}), 403, "not-allowed")
    refused(web.post("jobs/refresh", {"step": "nope"}), 403, "not-allowed")
    assert not (root / "ran").exists()


def test_an_update_from_the_browser_is_gated(web):
    refused(web.post("jobs/update", {"version": "9.9.9"}), 403, "update-gated")


# The first page


def place(answer) -> str:
    assert answer.status_code == 302, answer.get_data(as_text=True)
    return answer.headers["Location"]


@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_the_root_and_the_book_lead_to_the_first_page_of_the_preferences(root, mode):
    web = Browser(root, mode)
    home = "/demo-household-invented-data/extension/FavaDashboards/?dashboard="
    assert place(web.get("/")) == place(web.get("/demo-household-invented-data/")) == home + "overview"
    path = root / BOOK / prefs.FILE_NAME
    text = path.read_text(encoding="utf-8")
    for given, page in (("to-sort", "to-sort"), ("cash-and-cards", "accounts"), ("review", "to-sort"),
                        ("no-such-page", "overview")):
        path.write_text(text.replace("home: overview", f"home: {given}"), encoding="utf-8", newline="\n")
        assert place(web.get("/")) == home + page
    assert web.get(place(web.get("/"))).status_code == 200


def test_a_change_of_the_title_breaks_no_bookmark(web, root):
    old = place(web.get("/")).split("?")[0]
    main = root / BOOK / "main.beancount"
    main.write_text(main.read_text(encoding="utf-8").replace("Demo household (invented data)", "Café & us"),
                    encoding="utf-8", newline="\n")
    assert place(web.get("/")) == "/caf%C3%A9-us/extension/FavaDashboards/?dashboard=overview"
    assert place(web.get("/demo-household-invented-data/")) == place(web.get("/"))
    assert place(web.get(old + "?dashboard=spending")) == "/caf%C3%A9-us/extension/FavaDashboards/?dashboard=spending"
    assert web.get("/caf%C3%A9-us/journal/").status_code == 200


@pytest.mark.parametrize("mode", household_wsgi.MODES)
@pytest.mark.parametrize("title, slug", [("Static", "book-static"), ("_bookbot", "book-_bookbot"),
                                         ("Jump", "book-jump"), ("toggle", "book-toggle"), ("!!!", "")])
def test_a_title_that_is_an_address_of_fava_still_opens(root, mode, title, slug):
    main = root / BOOK / "main.beancount"
    text = main.read_text(encoding="utf-8")
    main.write_text(text.replace("Demo household (invented data)", title), encoding="utf-8", newline="\n")
    web = Browser(root, mode)
    first = place(web.get("/"))
    slug = slug or first.split("/")[1]  # A title with no letter: Fava makes the address from the path of the file.
    assert first == f"/{slug}/extension/FavaDashboards/?dashboard=overview"
    page = web.get(first)
    assert page.status_code == 200 and web.get(f"/{slug}/api/changed").status_code == 200
    assert place(web.get(f"/{slug}/")) == first
    # An old bookmark, and a link of the sidebar with the older title, lead to the page of now.
    assert place(web.get("/demo-household-invented-data/journal/")) == f"/{slug}/journal/"
    refused(web.get(f"/{slug}/editor/"), 403, "not-allowed")  # The wall and the files of Fava are as before.
    assert web.get("/static/app.js").status_code == 200 and web.own("health")["app"] == "bookbot"
    main.write_text(text, encoding="utf-8", newline="\n")
    assert place(web.get(first)) == "/demo-household-invented-data/extension/FavaDashboards/?dashboard=overview"


@pytest.mark.parametrize("mode", ["household", "read-only"])
def test_a_book_with_no_transaction_is_no_error_for_the_browser(tmp_path, monkeypatch, mode):
    """fava-dashboards says 500 for the dates of such a book, and a browser writes each 500 in its console. The answer
    stays as it is with the status 200, and each other error stays an error."""
    root = tmp_path / "empty"
    assert init(root, household=True, year=2026)["ok"]
    web = Browser(root, mode)
    where = "/" + web.get("/").headers["Location"].split("/")[1] + "/extension/FavaDashboards/v2_ledger"
    answer = web.get(where)
    assert answer.status_code == 200
    assert answer.get_json() == {"success": False, "error": household_wsgi.NO_TRANSACTIONS}
    assert answer.headers["X-Frame-Options"] == "DENY" and "frame-ancestors 'none'" in answer.headers[
        "Content-Security-Policy"]
    assert web.client.post(where, base_url=f"http://127.0.0.1:{web.port}", headers=web.local).status_code == 403
    main = root / "books/personal/main.beancount"
    text = main.read_text(encoding="utf-8")
    assert 'option "operating_currency" "USD"' in text
    main.write_text(text.replace('option "operating_currency" "USD"', ""), encoding="utf-8", newline="\n")
    os.utime(main, (time.time() + 5,) * 2)  # Fava looks at the time of the file.
    broken = web.get(where)
    assert broken.status_code == 500 and "operating currency" in broken.get_json()["error"]


def test_a_book_with_no_dashboards_opens_fava(web, root):
    (root / BOOK / "dashboards.tsx").unlink()
    assert place(web.get("/")) == "/demo-household-invented-data/income_statement/"


# The recovery page


def help_text(web) -> str:
    answer = web.get("/_bookbot/help")
    assert answer.status_code == 200 and answer.content_type.startswith("text/html")
    text = answer.get_data(as_text=True)
    assert "How your books are" in text and "The last change" in text and "You use version" in text
    return text


def test_the_help_page_has_the_health_the_undo_and_the_standard_pages(web):
    text = help_text(web)
    assert "Your books are fine: all checks pass." in text and "5 lines wait for you" in text
    assert 'data-action="pages.reset"' in text and "cannot be undone here" in text  # The first commit.
    assert re.search(r"The last change: .* \([A-Z][a-z]{2} \d{1,2}, \d{4}\)\.", text)
    slug = web.get("/").headers["Location"].split("/")[1]
    assert f'<a href="/{slug}/extension/FavaDashboards/?dashboard=to-sort">Sort them on the page To sort</a>' in text
    web.do("review.decide", **decision(first_line(web)))
    text = help_text(web)
    assert 'data-action="changes.undo"' in text and "The last change: Sorted 1 line" in text


@pytest.mark.parametrize("name, broken", [
    ("dashboards.tsx", "export default ((("), ("dashboards.tsx", ""), (prefs.FILE_NAME, "version: [\n"),
    (prefs.FILE_NAME, "\x00\x01"), ("main.beancount", 'include "nope.beancount"\nnot a ledger "\n'),
    ("main.beancount", ""), ("main.beancount", None), ("custom-dashboards.yaml", "pages: 3\n")])
@pytest.mark.parametrize("mode", household_wsgi.MODES)
def test_the_help_page_opens_whatever_is_broken(tmp_path, mode, name, broken):
    root = make_books(tmp_path / "home", demo=False)
    web = Browser(root, mode)
    path = root / BOOK / name
    if broken is None:
        path.unlink()
    else:
        path.write_text(broken, encoding="utf-8", newline="\n")
    text = help_text(web)
    assert str(root) not in text and "Traceback" not in text
    assert ("could not be read, so the standard settings" in text) is (name == prefs.FILE_NAME)
    if name == "main.beancount" and broken:
        assert "a line that bookbot cannot read" in text
    if mode == "read-only":
        assert "<button" not in text and "<script" not in text and "open for reading only" in text
    else:
        assert 'data-action="pages.reset"' in text
    assert web.get("/").status_code == 302  # And the first page leads somewhere.


def test_broken_pages_come_back_from_the_help_page(web, root):
    """What the button does, with an edit that is not committed: Undo brings that edit back too."""
    path = root / BOOK / "dashboards.tsx"
    path.write_text("export default (((", encoding="utf-8", newline="\n")
    web.do("pages.reset")
    assert path.read_text(encoding="utf-8") == DASHBOARDS.read_text(encoding="utf-8")
    web.do("changes.undo")
    assert path.read_text(encoding="utf-8") == "export default ((("


def test_the_help_page_runs_only_its_own_script_and_escapes_the_books(web, root):
    (root / "note.md").write_text("x\n", encoding="utf-8", newline="\n")
    commit_all(root, "<img src=x onerror=alert(1)>")
    answer = web.get("/_bookbot/help")
    policy, text = answer.headers["Content-Security-Policy"], answer.get_data(as_text=True)
    nonce = re.search(r"script-src 'nonce-([\w-]+)'", policy).group(1)
    assert policy.startswith("default-src 'none';") and "unsafe" not in policy
    assert text.count("<script") == 1 and f'<script nonce="{nonce}">' in text
    assert "<img" not in text and "&lt;img src=x" in text and "innerHTML" not in text
    assert nonce not in web.get("/_bookbot/help").get_data(as_text=True)


def test_the_help_page_has_a_last_resort(web, monkeypatch):
    def boom(*args):
        raise RuntimeError("/home/me/SECRET")

    monkeypatch.setattr(household_help, "gather", boom)
    answer = web.get("/_bookbot/help")
    assert answer.status_code == 200 and "bookbot doctor" in answer.get_data(as_text=True)
    assert "SECRET" not in answer.get_data(as_text=True)


def test_the_help_page_names_a_release_that_bookbot_heard_of(web, root):
    from bookbot import update

    assert "is ready" not in web.get("/_bookbot/help").get_data(as_text=True)
    (root / ".ingest").mkdir(exist_ok=True)
    news = {**update.NEWS_HEAD, "day": "2026-12-20", "latest": "99.1.0", "good": True}
    (root / ".ingest" / update.NEWS).write_text(json.dumps(news), encoding="utf-8", newline="\n")
    assert "Version 99.1.0 is ready." in web.get("/_bookbot/help").get_data(as_text=True)
    (root / ".ingest" / update.NEWS).write_text(json.dumps({**news, "latest": "<b>9.9.9</b>"}),
                                                encoding="utf-8", newline="\n")
    text = web.get("/_bookbot/help").get_data(as_text=True)
    assert "is ready" not in text and "<b>9" not in text


def test_the_notice_of_a_new_version():
    words = household_help.version_words
    assert words("0.6.1", "0.7.0").startswith("Version 0.7.0 is ready.")
    for installed in ("0.7.0", "", "0.6.1", "nonsense"):
        assert words("0.7.0", installed) == "You use version 0.7.0 of bookbot."


# Text files


HERE = Path(__file__).resolve()
TEXT_FILES = [*(HERE.parents[2] / "bookbot" / name for name in (
    "fava/household_actions.py", "fava/household_help.py", "fava/household_wsgi.py", "dashboards/prefs.py",
    "fava/household_jobs.py", "fava/connections.py", "connectors/connect.py", "pipeline/autocheck.py", "update.py",
    "launch.py")),
    *(HERE.with_name(f"test_{name}.py") for name in (
        "household_wsgi", "household_security", "dashboard_prefs", "dashboard_upgrade", "open", "simplefin_connect",
        "household_jobs", "autocheck", "update", "schedule_windows", "setup_guide"))]


def text_problems(source: str) -> list[str]:
    """The calls of a Python text that write or read a text file, or a program, with no fixed encoding or line end. A
    program in a string of the text counts too."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "\nimport " in f"\n{node.value}":
            with contextlib.suppress(SyntaxError):  # Text about imports, and no program.
                found += text_problems(node.value)
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        given = {k.arg: getattr(k.value, "value", None) for k in node.keywords}
        words = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        writes = name == "write_text" or (name in ("open", "fdopen") and any(
            re.fullmatch(r"[wax]\+?", w) for w in words))
        if (writes and (given.get("encoding"), given.get("newline")) != ("utf-8", "\n")
                or name == "read_text" and given.get("encoding") != "utf-8"
                or given.get("text") is True and (given.get("encoding"), given.get("errors")) != ("utf-8", "replace")):
            found.append(f"line {node.lineno}: {name}")
    return found


@pytest.mark.parametrize("path", TEXT_FILES, ids=lambda p: p.name)
def test_each_text_file_has_a_fixed_encoding_and_line_end(path):
    assert text_problems(path.read_text(encoding="utf-8")) == []


def test_a_text_file_with_no_line_end_is_found():
    good = 'p.write_text("x", encoding="utf-8", newline="\\n")\nopen(p, "wb")\nrun(a, text=True, encoding="utf-8", '
    assert text_problems(good + 'errors="replace")\n') == []
    for bad in ('p.write_text("x", encoding="utf-8")', 'open(p, "w", encoding="utf-8")', "p.read_text()",
                'p.read_text(encoding="utf-8-sig")', "run(a, text=True)",
                'S = "import sys\\nopen(sys.argv[1], \'w\')"'):
        assert len(text_problems(bad)) == 1, bad


# The log


@pytest.fixture
def root_logger():
    """Put the loggers of the process back after set_up_log."""
    before, level, own = list(logging.root.handlers), logging.root.level, household_wsgi.log.level
    yield
    for handler in list(logging.root.handlers):
        if handler not in before:
            logging.root.removeHandler(handler)
            handler.close()
    for handler in before:
        if handler not in logging.root.handlers:
            logging.root.addHandler(handler)
    logging.root.setLevel(level)
    household_wsgi.log.setLevel(own)


def test_the_log_file_has_no_address_no_amount_and_no_traceback(web, root, root_logger, monkeypatch):
    household_wsgi.set_up_log(root / ".ingest")
    item = first_line(web)
    web.get(f"/_bookbot/entry?tx_id={item['tx_id']}")
    web.get("/_bookbot/store-history?payee=SECRETSHOP")
    web.get("/x/account/Expenses:SECRETSHOP/?time=2026")
    try:
        raise ValueError("38.99 USD SECRETSHOP /home/me")
    except ValueError:
        logging.getLogger("fava.application").exception("Extension endpoint error in %s", "SECRETSHOP")
    monkeypatch.setattr(web.app.house, "prefs", lambda: 1 / 0)
    refused(web.get("/_bookbot/prefs"), 500, "not-allowed")
    path = root / ".ingest" / household_wsgi.LOG_NAME
    text = path.read_text(encoding="utf-8")
    assert "GET store-history 200" in text and "GET fava 302" in text and "GET prefs failed: ZeroDivisionError" in text
    assert "ERROR fava.application: a message (ValueError)" in text
    for word in ("SECRET", "38.99", "/home", "Traceback", "?", "payee", item["tx_id"], str(root)):
        assert word not in text, word
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


def test_the_log_keeps_one_older_copy_and_stays_small(tmp_path, root_logger, monkeypatch):
    monkeypatch.setattr(household_wsgi, "LOG_BYTES", 2000)
    household_wsgi.set_up_log(tmp_path)
    for n in range(200):
        household_wsgi.log.info("line %s", n)
    names = sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("household"))
    assert names == ["household.log", "household.log.1"]
    assert all((tmp_path / n).stat().st_size <= 2000 for n in names)
    assert "line 199" in (tmp_path / "household.log").read_text(encoding="utf-8")


def test_the_real_limit_of_the_log():
    assert household_wsgi.LOG_BYTES <= 1024 * 1024


def test_the_allowlist_is_the_one_of_the_plan():
    assert ALLOWLIST == ("plan.apply", "cash.add", "review.decide", "tx.edit", "tx.add", "accounts.add", "rules.add",
                         "changes.undo", "prefs.save", "pages.reset", "sources.add", "simplefin.connect")
    assert {"prefs.save", "pages.reset"} <= set(custom.PAGE_OPS) and not set(custom.PAGE_OPS) & set(ops._REGISTRY)


# YAML with anchors and aliases: a few lines that stand for billions of values


def bomb(tail: str) -> str:
    """Twenty lists of ten times the list before."""
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 10)}]" for n in range(1, 20)]
    return "\n".join([*lines, tail]) + "\n"


def quick(work):
    """What the work gives, in a few seconds (not billions of expanded aliases)."""
    start = time.perf_counter()
    out = work()
    assert time.perf_counter() - start < 5
    return out


BOMBS = {"steps": bomb("steps: *a19"), "a step": bomb("steps:\n  - {id: x, connector: csv, options: {files: *a19}}"),
         "the settings": bomb("pipeline: {log: *a19}\nsteps: []"), "a merge": "a: &a {id: x}\nsteps:\n  - {<<: *a}\n",
         "only an anchor": "steps: &s []\n"}


@pytest.mark.parametrize("name", BOMBS)
def test_the_list_of_the_banks_with_an_alias_is_refused_at_once(web, root, name):
    path = root / "sources.yaml"
    path.write_text(BOMBS[name], encoding="utf-8", newline="\n")
    with pytest.raises(household_actions.Refusal) as banks:
        quick(lambda: household_actions.bank_pipeline(root))
    assert (banks.value.code, banks.value.sentence) == ("check-failed", "The list of your banks and files could not be "
                                                        "read.")
    with pytest.raises(household_actions.Refusal) as rule:  # load_pipeline can read this file: so it is not asked.
        quick(lambda: household_actions.foreign_connector(root))
    assert (rule.value.code, rule.value.sentence) == ("not-allowed", household_actions.SHORT_FORMS)
    refused(quick(lambda: web.get("/_bookbot/banks")), 422, "check-failed")
    refused(web.post("jobs/refresh", {"step": "everyday-card"}), 422, "check-failed")
    before = (root / BOOK / "rules/categorize.yaml").read_bytes()
    for action, given in (("rules.add", {"payee": "Shop A", "account": "Expenses:Gifts"}),
                          ("plan.apply", {"rules": [{"payee": "Shop A", "category": "Expenses:Gifts"}]})):
        got = refused(web.post("preview", {"action": action, "input": given}), 403, "not-allowed")
        assert got["error"] == household_actions.SHORT_FORMS
    assert (root / BOOK / "rules/categorize.yaml").read_bytes() == before


@pytest.mark.parametrize("when", ["before", "after", "both"])
@pytest.mark.parametrize("text", [bomb("rules: *a19"), bomb('rules:\n  - {id: r, payee_exact: "Shop", to: *a19}'),
                                  "rules: [", "rules: 2026-13-45\n"])
def test_an_undo_of_rules_with_an_alias_says_the_plain_sentence_at_once(root, when, text):
    rel = f"{BOOK}/rules/categorize.yaml"
    path = root / rel
    plain = 'rules:\n  - {id: shop, payee_exact: "Shop A", to: Expenses:Gifts}\n'
    for number, old in enumerate((when != "after", when != "before")):
        path.write_text((text if old else plain) + f"# {number}\n", encoding="utf-8", newline="\n")
        commit_all(root, f"rules {number}")
    said = quick(lambda: household_actions._undone_rules(root, rel, lambda a: a))
    assert said == ["The rules for new lines go back to how they were before the last change."]


def doubled(tail: str, levels: int = 25) -> str:
    """Lists of two times the list before: 2 ** 25 values in less than a thousand characters."""
    lines = [f"a{n}: &a{n} [*a{n - 1}, *a{n - 1}]" for n in range(1, levels)]
    return "\n".join(["a0: &a0 [x, x]", *lines, tail]) + "\n"


A_RULE = {"rules.add": {"payee": "Corner Shop", "account": "Expenses:Groceries"},
          "plan.apply": {"rules": [{"payee": "Corner Shop", "category": "Expenses:Groceries"}]}}
RULE_BOMBS = {"an id": doubled("rules:\n  - {id: *a24, payee_exact: SHOP, to: Expenses:Groceries}"),
              "a target": doubled("rules:\n  - {id: shop, payee_exact: SHOP, to: *a24}"),
              "all rules": doubled("rules: *a24"), "another key": doubled("rules: []")}


@pytest.mark.parametrize("action", A_RULE)
@pytest.mark.parametrize("name", RULE_BOMBS)
def test_rules_with_an_alias_are_refused_at_once(web, root, action, name):
    path = root / BOOK / "rules/categorize.yaml"
    path.write_text(RULE_BOMBS[name], encoding="utf-8", newline="\n")
    commit_all(root)
    web.own("prefs")  # The session, and the ledger of now.
    head, before, headers = git(root, "rev-parse", "HEAD"), files(root, ".git", ".ingest"), web.headers()
    got = refused(quick(lambda: web.post("preview", {"action": action, "input": A_RULE[action]}, **headers)), 403,
                  "not-allowed")
    assert got["error"] == household_actions.RULES_SHORT_FORMS
    assert git(root, "rev-parse", "HEAD") == head and files(root, ".git", ".ingest") == before


@pytest.mark.parametrize("action", A_RULE)
def test_each_file_with_rules_is_looked_at_before_a_rule_is_added(root, action):
    """books.yaml can name more than one file. A new rule goes to the first one, and the others count too."""
    path = root / "books.yaml"
    old = path.read_text(encoding="utf-8")
    first = f"      - {BOOK}/rules/categorize.yaml\n"
    text = old.replace(first, first + f"      - {BOOK}/rules/more.yaml\n")
    assert text != old
    path.write_text(text, encoding="utf-8", newline="\n")
    more = root / BOOK / "rules/more.yaml"
    more.write_text("rules: []\n", encoding="utf-8", newline="\n")
    commit_all(root)
    config._load.cache_clear()  # A process reads books.yaml one time.
    web = Browser(root)
    assert web.preview(action, **A_RULE[action])["sentences"]
    for broken, status, code, said in (
            (RULE_BOMBS["an id"], 403, "not-allowed", household_actions.RULES_SHORT_FORMS),
            ("rules: [", 422, "check-failed", household_actions.RULES_UNREAD),
            ("rules: " + "[" * 5000, 422, "check-failed", household_actions.RULES_UNREAD)):
        more.write_text(broken, encoding="utf-8", newline="\n")
        got = refused(web.post("preview", {"action": action, "input": A_RULE[action]}), status, code)
        assert got["error"] == said


@pytest.mark.parametrize("action", A_RULE)
def test_rules_that_get_an_alias_after_the_preview_are_not_read_by_the_save(web, root, action):
    seen = web.preview(action, **A_RULE[action])
    path = root / BOOK / "rules/categorize.yaml"
    path.write_text(RULE_BOMBS["an id"], encoding="utf-8", newline="\n")
    refused(quick(lambda: web.commit(seen["preview_id"])), 403, "not-allowed")
    assert path.read_text(encoding="utf-8") == RULE_BOMBS["an id"] and not web.app.house.gate.locked()


CARD_FILE = (b"Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
             b"12/10/2026,12/11/2026,TOY SHOP,Shopping,Sale,-9.99,\n")


def new_bank(web) -> dict:
    """The input for a new bank, of a file that was dropped."""
    up = upload(web, CARD_FILE).get_json()
    return {"upload_id": up["upload_id"], "name": "Corner Card", "account": "Assets:Bank:Savings",
            "preset": up["file"]["presets"][0]}


@pytest.mark.parametrize("when", ["preview", "commit"])
@pytest.mark.parametrize("name", RULE_BOMBS)
def test_a_new_bank_file_does_not_read_rules_with_an_alias(web, root, name, when):
    """Its first look sorts the lines with the rules of the book."""
    given = new_bank(web)
    seen = web.preview("sources.add", **given)
    (root / BOOK / "rules/categorize.yaml").write_text(RULE_BOMBS[name], encoding="utf-8", newline="\n")
    head, before, headers = git(root, "rev-parse", "HEAD"), files(root, ".git", ".ingest"), web.headers()
    body = {"action": "sources.add", "input": given} if when == "preview" else {"preview_id": seen["preview_id"]}
    got = refused(quick(lambda: web.post(when, body, **headers)), 403, "not-allowed")
    assert got["error"] == household_actions.RULES_SHORT_FORMS and not web.app.house.gate.locked()
    assert git(root, "rev-parse", "HEAD") == head and files(root, ".git", ".ingest") == before


@pytest.mark.parametrize("name", ["my rules.yaml", "odd!.yaml"])
def test_a_new_bank_file_does_not_read_the_standard_rules_with_an_alias(root, name):
    """books.yaml names a file that a new bank cannot use, so the bank gets the standard one: that one is looked at."""
    path, standard = root / "books.yaml", root / BOOK / "rules/categorize.yaml"
    old = path.read_text(encoding="utf-8")
    text = old.replace(f"- {BOOK}/rules/categorize.yaml\n", f'- "{BOOK}/rules/{name}"\n')
    assert text != old
    path.write_text(text, encoding="utf-8", newline="\n")
    (root / BOOK / "rules" / name).write_bytes(standard.read_bytes())
    commit_all(root)
    config._load.cache_clear()  # A process reads books.yaml one time.
    web = Browser(root)
    given = new_bank(web)
    assert web.preview("sources.add", **given)["sentences"]
    standard.write_text(RULE_BOMBS["an id"], encoding="utf-8", newline="\n")
    commit_all(root)
    got = refused(quick(lambda: web.post("preview", {"action": "sources.add", "input": given})), 403, "not-allowed")
    assert got["error"] == household_actions.RULES_SHORT_FORMS


def test_a_refresh_does_not_read_rules_with_an_alias(web, root):
    path = root / BOOK / "rules/categorize.yaml"
    path.write_text(RULE_BOMBS["an id"], encoding="utf-8", newline="\n")
    commit_all(root)
    got = quick(lambda: web.job(web.post("jobs/refresh", {"step": "everyday-card"}).get_json()["job"]))
    assert got["state"] == "failed" and household_actions.RULES_SHORT_FORMS in json.dumps(got)


MAPPING_BOMBS = {"an account": doubled("steps:\n  everyday-card:\n    accounts: {label: *a24}"),
                 "the categories": doubled("steps:\n  everyday-card:\n    categories: {Food: *a24}"),
                 "all steps": doubled("steps: *a24"), "ten times": bomb("steps: *a19")}


@pytest.mark.parametrize("name", MAPPING_BOMBS)
def test_mappings_with_an_alias_stop_no_page(web, root, name):
    """Each tab asks for the banks, and a check of a step reads its mappings file. Its aliases are never followed."""
    from bookbot.connectors import simplefin

    path = root / BOOK / "rules/mappings.yaml"
    path.write_text(MAPPING_BOMBS[name], encoding="utf-8", newline="\n")
    commit_all(root)
    headers = web.headers()
    before = files(root, ".git", ".ingest")
    said = household_actions.MAPPINGS_SHORT_FORMS
    assert refused(quick(lambda: web.get("/_bookbot/banks")), 422, "check-failed")["error"] == said
    got = refused(quick(lambda: web.post("jobs/refresh", {"step": "everyday-card"}, **headers)), 422, "check-failed")
    assert got["error"] == said
    token = base64.b64encode(b"https://bridge.simplefin.org/simplefin/claim/abc").decode()
    with simplefin.using_http(lambda request: pytest.fail("a request")):
        got = refused(quick(lambda: web.post("simplefin/claim", {"token": token}, **headers)), 422, "check-failed")
    assert got["error"] == said and files(root, ".git", ".ingest") == before


def test_a_step_of_a_refresh_reads_no_mappings_that_got_an_alias_after_the_preview(root, capsys):
    """The process of the step looks at the file again: it can change after the server looked."""
    pipeline = household_actions.bank_pipeline(root)
    argv = [household_actions.step_digest(pipeline, pipeline.steps[0]), "--root", str(root), "--step", "everyday-card"]
    (root / BOOK / "rules/mappings.yaml").write_text(MAPPING_BOMBS["an account"], encoding="utf-8", newline="\n")
    assert quick(lambda: household_actions.run_bank_step(argv)) == 1 and "short forms" in capsys.readouterr().out


def test_mappings_that_are_no_yaml_or_out_of_the_folder(web, root, tmp_path):
    path = root / BOOK / "rules/mappings.yaml"
    path.write_text("steps:\n  everyday-card:\n    accounts: {A & B: \"Liabilities:CreditCard\"}\n", encoding="utf-8",
                    newline="\n")  # An "&" in a text is no anchor.
    assert [b["id"] for b in web.own("banks")["banks"]] == ["everyday-card"]
    for broken in ("steps: [", "steps: " + "[" * 5000):
        path.write_text(broken, encoding="utf-8", newline="\n")
        assert refused(web.get("/_bookbot/banks"), 422, "check-failed")["error"] == household_actions.MAPPINGS_UNREAD
    path.unlink()
    assert [b["id"] for b in web.own("banks")["banks"]] == ["everyday-card"]  # No file: the options as they are.
    (tmp_path / "other.yaml").write_text(MAPPING_BOMBS["all steps"], encoding="utf-8", newline="\n")
    sources = root / "sources.yaml"
    text = sources.read_text(encoding="utf-8")
    sources.write_text(text.replace(f"{BOOK}/rules/mappings.yaml", "../other.yaml"), encoding="utf-8", newline="\n")
    assert "../other.yaml" in sources.read_text(encoding="utf-8")
    got = refused(quick(lambda: web.post("jobs/refresh", {"step": "everyday-card"})), 422, "check-failed")
    assert got["error"] == "The list of your banks and files could not be read."  # That file was not even opened.


PAGE_BOMBS = {"an id": doubled("pages:\n  - {id: *a24, name: Travel, panels: [{kind: kpi_total, title: Trips, "
                               "accounts: [Expenses]}]}"),
              "a tag": doubled("pages:\n  - {id: travel, name: Travel, panels: [{kind: kpi_total, title: Trips, "
                               "accounts: [Expenses], tag: *a24}]}"),
              "all pages": doubled("pages: *a24")}


@pytest.mark.parametrize("name", PAGE_BOMBS)
def test_custom_pages_with_an_alias_do_not_stop_the_server_and_the_help_page_recovers(web, root, name):
    path = root / BOOK / custom.FILE_NAME
    path.write_text(PAGE_BOMBS[name], encoding="utf-8", newline="\n")
    pages = root / BOOK / "dashboards.tsx"
    pages.write_text("export default (((", encoding="utf-8", newline="\n")
    commit_all(root)
    web.headers()
    web.own("categories")  # The ledger of now.
    assert quick(lambda: web.get("/")).status_code == 302
    assert quick(lambda: web.own("prefs"))["home"]["id"] == "overview"
    assert 'data-action="pages.reset"' in help_text(web)
    seen = quick(lambda: web.preview("pages.reset"))
    assert "The standard pages of bookbot will take the place" in seen["sentences"][0]
    assert any("your own pages could not be read" in w for w in seen["warnings"])
    assert web.commit(seen["preview_id"]).status_code == 200
    assert pages.read_text(encoding="utf-8") == DASHBOARDS.read_text(encoding="utf-8")
    assert path.read_text(encoding="utf-8") == PAGE_BOMBS[name]


def test_plain_rules_and_banks_are_read_as_before(web, root):
    rel = f"{BOOK}/rules/categorize.yaml"
    web.do("rules.add", payee="Shop A & B", account="Expenses:Gifts")  # An "&" in a text is no anchor.
    assert household_actions._undone_rules(root, rel, lambda a: a) == [
        'The rule for new lines from "Shop A & B" goes away. It sends them to Expenses:Gifts.']
    assert household_actions.foreign_connector(root) is False
    assert [b["id"] for b in web.own("banks")["banks"]] == ["everyday-card"]
    assert household_actions.plain_yaml('a: "*x"\nb: "&y"\n') == {"a": "*x", "b": "&y"}


# What the pages of the dashboards need of the server


def test_an_entry_says_what_the_bank_wrote_and_why_it_cannot_change(web, root):
    accounts = root / BOOK / "accounts.beancount"
    text = accounts.read_text(encoding="utf-8")
    accounts.write_text(text + "\n2025-01-01 open Assets:Broker\n2025-01-01 open Expenses:Abroad\n", encoding="utf-8",
                        newline="\n")
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + """
2026-12-10 * "Corner Shop" "Milk"
  import-id: "csv:a/1"
  bank-payee: "CORNER SHOP 0042"
  Expenses:Groceries  3.50 USD
  Assets:Bank:Checking

2026-12-10 * "Corner Shop" "By hand"
  import-id: "csv:a/2"
  Expenses:Groceries   5.00 USD
  Expenses:Dining     -1.00 USD
  Assets:Bank:Checking

2026-12-10 * "Broker" ""
  import-id: "csv:a/3"
  Assets:Broker  1 SHARE {10.00 USD}
  Liabilities:CreditCard  -10.00 USD

2026-12-10 * "Hotel" ""
  import-id: "csv:a/4"
  Expenses:Abroad  10.00 EUR
  Assets:Broker

2026-12-10 * "Move" ""
  import-id: "csv:a/5"
  Assets:Bank:Savings  10.00 USD
  Assets:Bank:Checking
""", encoding="utf-8", newline="\n")
    commit_all(root)
    want = {1: "", 2: "both ways", 3: "investment", 4: "another currency", 5: "two of your own accounts"}
    for number, words in want.items():
        got = web.own(f"entry?import_id=csv:a/{number}")["entry"]
        assert (words in got["problem"]) if words else got["problem"] == "", (number, got["problem"])
        data = {"edits": [{"import_id": f"csv:a/{number}", "was": {"date": got["date"], "amount": got["amount"]},
                           "category": "Expenses:Gifts"}]}
        status = web.post("preview", {"action": "plan.apply", "input": data}).status_code
        assert status == (200 if number == 1 else 403), number  # plan.apply says the same.
    got = web.own("entry?import_id=csv:a/1")["entry"]
    assert got["bank_text"] == "CORNER SHOP 0042" and got["payee"] == "Corner Shop"
    assert first_line(web)["bank_text"] == ""  # An entry with no import-id did not come from a bank.


def test_the_names_are_of_every_account(web, root):
    path = root / BOOK / prefs.FILE_NAME
    path.write_text(path.read_text(encoding="utf-8").replace("accounts: []", "accounts:\n- account: "
                                                             "Assets:Bank:Checking\n  name: Our bank"),
                    encoding="utf-8", newline="\n")
    accounts = root / BOOK / "accounts.beancount"
    text = accounts.read_text(encoding="utf-8")
    accounts.write_text(text + "\n2025-01-01 open Expenses:Old-Hobby USD\n2025-02-01 close Expenses:Old-Hobby\n",
                        encoding="utf-8", newline="\n")
    got = web.own("categories")
    assert got["names"]["Assets:Bank:Checking"] == "Our bank" and got["names"]["Expenses:Old-Hobby"] == "Old hobby"
    assert "Expenses:Old-Hobby" not in {c["account"] for c in got["categories"]}


def test_undo_of_the_pages_takes_the_commit_that_it_is_for(web, root):
    page = root / BOOK / "dashboards.tsx"
    page.write_text(page.read_text(encoding="utf-8") + "// mine\n", encoding="utf-8", newline="\n")
    commit_all(root)
    done = web.do("pages.reset")
    assert git(root, "rev-parse", "HEAD").startswith(done["commit"]) and done["commit"]
    old = git(root, "rev-parse", "HEAD^").strip()
    got = refused(web.post("preview", {"action": "changes.undo", "input": {"expect": old}}), 409,
                  "changed-since-preview")
    assert "nothing was taken back" in got["error"]
    refused(web.post("preview", {"action": "changes.undo", "input": {"expect": "no hash"}}), 403, "not-allowed")
    web.do("changes.undo", expect=done["commit"])
    assert page.read_text(encoding="utf-8").endswith("// mine\n")


def test_the_history_says_which_change_these_pages_made(web, root):
    add(root, '\n2026-12-16 * "By hand" ""\n  Expenses:Gifts  1.00 USD\n  Assets:Cash\n',
        "Add the imports of the refresh")
    done = web.do("cash.add", counted="25", date="2026-12-17")
    newest, before, *_ = web.own("history")["changes"]
    assert newest["here"] and newest["commit"].startswith(done["commit"]) and done["commit"]
    assert (newest["what"], newest["detail"]) == ("Recorded cash", "set the wallet to the counted amount")
    assert (before["here"], before["what"], before["detail"]) == (False, "Added new lines from a bank or a file", "")
    assert not Browser(root).own("history")["changes"][0]["here"]  # Another server did not make it.
    words = household_actions.change_detail
    said = "changed 2 entries and added 1 rule"
    assert words(f"bookbot plan.apply: {said}") == words(f'Revert "bookbot plan.apply: {said}"') == said
    assert words("bookbot tx.add: an entry of 2026-12-16") == words("plan.apply: x") == ""


def test_a_plan_that_is_refused_says_why_and_not_that_a_check_failed(web, root):
    item = first_line(web)
    was = {"date": item["date"], "amount": item["amount"]}
    edit = {"tx_id": item["tx_id"], "was": was}
    cent = {"category": "Expenses:Gifts", "amount": "0.01"}
    for row, code, words in (
            ({**edit, "splits": [cent, {**cent, "category": "Expenses:Dining"}]}, "not-allowed", "do not add up"),
            ({**edit, "category": "Expenses:Nothing"}, "not-allowed", "no such category"),
            ({**edit, "was": {**was, "amount": "1.00"}, "category": "Expenses:Gifts"}, "changed-since-preview",
             "Load the page again")):
        answer = web.post("preview", {"action": "plan.apply", "input": {"edits": [row]}})
        got = refused(answer, answer.status_code, code)
        assert words in got["error"], got
    got = web.post("preview", {"action": "plan.apply", "input": {"categories": [{"account": "Assets:Pets"}]}})
    assert "cannot be a category" in refused(got, 403, "not-allowed")["error"]


def test_the_words_of_an_undo_that_is_taken_back():
    words = household_actions.change_words
    assert words("Put it back: bookbot plan.apply: changed 1 entry") == "Put back: Saved your changes"
    assert words('Revert "Put it back: bookbot cash.add: added 1 cash entry"') == "Took back: Put back: Recorded cash"


def test_a_book_with_multiple_operating_currencies_uses_the_first(root):
    main = root / BOOK / "main.beancount"
    text = main.read_text(encoding="utf-8")
    assert 'option "operating_currency" "USD"\n' in text
    main.write_text(
        text.replace('option "operating_currency" "USD"\n',
                     'option "operating_currency" "USD"\noption "operating_currency" "EUR"\n'),
        encoding="utf-8", newline="\n",
    )
    commit_all(root)
    web = Browser(root)
    # Primary currency (USD) succeeds.
    assert web.do("accounts.add", account="Expenses:Pets")["written"]
    # Secondary currency (EUR) or unrelated (MXN) is still refused.
    for ccy in ("EUR", "MXN"):
        got = refused(web.post("preview", {"action": "accounts.add",
                                           "input": {"account": "Expenses:Travel", "currency": ccy}}),
                      403, "not-allowed")
        assert got["error"] == household_actions.OTHER_MONEY


def test_bootstrap_and_waiting_limit(root):
    web = Browser(root)
    boot = web.own("bootstrap")
    assert boot["ok"] and boot["session"]["mode"] == "household" and boot["session"]["csrf"]
    for key in ("prefs", "categories", "banks", "history"):
        assert boot[key]["ok"] is True
    refused(web.client.get("/_bookbot/bootstrap?extra=1", headers=web.local), 400, "not-allowed")
    refused(web.get("/_bookbot/bootstrap", **{"Sec-Fetch-Site": "same-site"}), 403, "not-allowed")
    ro = Browser(root, "read-only")
    ro_boot = ro.own("bootstrap")
    assert ro_boot["ok"] and ro_boot["session"] == {"mode": "read-only"} and not ro.app._sessions
    # waiting limit=1..500 allowed, 0 and 501 refused.
    one = web.own("waiting?limit=1")
    assert one["total"] >= 1 and len(one["items"]) == 1
    many = web.own("waiting?limit=500")
    assert len(many["items"]) == many["total"]
    for bad in ("0", "501", "-1", "abc"):
        refused(web.client.get("/_bookbot/waiting", query_string={"limit": bad}, headers=web.local), 400, "not-allowed")


def test_ledger_cache_avoids_post_save_reload_and_slug_caches_poll(root, monkeypatch):
    from bookbot.edit import core

    web = Browser(root)
    calls = []
    real_load = core.load_ledger
    monkeypatch.setattr(core, "load_ledger", lambda *a, **k: (calls.append(1), real_load(*a, **k))[1])
    web.own("categories")
    calls.clear()
    # Own commit sets self._own_write_ns and bumps self.writes; concurrent/sequential GETs share the single reload.
    web.do("accounts.add", account="Expenses:Pets")
    calls.clear()
    web.own("categories")
    web.own("prefs")
    web.own("banks")
    assert len(calls) == 1
    # slug() caches ledger.changed() within SLUG_POLL_SECONDS when writes haven't bumped.
    ledger_cls = type(web.app.fava.config["LEDGERS"].ledgers[0])
    polls = []
    real_changed = ledger_cls.changed
    monkeypatch.setattr(ledger_cls, "changed", lambda self: (polls.append(1), real_changed(self))[1])
    now = [100.0]
    monkeypatch.setattr(household_wsgi.time, "monotonic", lambda: now[0])
    web.app.slug()
    polls.clear()
    web.app.slug()
    now[0] += 0.2
    web.app.slug()
    assert polls == []
    now[0] += 0.4
    web.app.slug()
    assert len(polls) == 1
