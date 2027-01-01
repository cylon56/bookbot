"""The jobs of the household server: connect a bank, check it, confirm, a file that was dropped, and what is left when a
job fails or the server stops. The bank is made up (test_simplefin_connect.Bank), and it counts its requests."""

import copy
import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

from bookbot.fava import connections, household_actions, household_jobs
from bookbot.pipeline import autocheck, runlock
from bookbot.testing import no_gpg_env
from bookbot.write.lock import HELD_ENV, ledger_lock


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bank_of = _load("test_simplefin_connect")
server = _load("test_household_wsgi")
Browser, refused, files, git = server.Browser, server.refused, server.files, server.git
TODAY = dt.date.today()
IMPORTS = f"books/personal/imports/bank-{TODAY.year}.beancount"


def bank_imports(home) -> list[str]:
    years = sorted({when.year for _, _, when, _, _ in home.bank.lines} | {TODAY.year})
    return [f"books/personal/imports/bank-{year}.beancount" for year in years]


class Home:
    """A household with its server, the bank and the keyring. It keeps each answer of the server."""

    def __init__(self, root: Path, bank, ring) -> None:
        self.root, self.bank, self.ring, self.answers = root, bank, ring, []
        self.web = Browser(root)

    def keep(self, answer):
        self.answers.append(answer.get_data())
        return answer

    def post(self, route: str, body: dict):
        return self.keep(self.web.post(route, body))

    def get(self, route: str) -> dict:
        answer = self.keep(self.web.get(f"/_bookbot/{route}"))
        assert answer.status_code == 200, answer.get_data(as_text=True)
        return answer.get_json()

    def job(self, answer) -> dict:
        assert answer.status_code == 202, answer.get_data(as_text=True)
        got = self.web.job(answer.get_json()["job"])
        self.answers.append(json.dumps(got).encode())
        return got

    def claim(self):
        return self.post("simplefin/claim", {"token": bank_of.TOKEN})

    def accounts(self, **body) -> dict:
        return self.job(self.post("simplefin/accounts", body))

    def connect(self) -> dict:
        assert self.claim().status_code == 200
        offer = self.accounts()["connect"]
        rows = [{k: a[k] for k in ("ref", "kind", "account", "balance")} for a in offer["accounts"] if a["wanted"]]
        seen = self.post("preview", {"action": "simplefin.connect", "input": {"accounts": rows}})
        assert seen.status_code == 200, seen.get_data(as_text=True)
        done = self.post("commit", {"preview_id": seen.get_json()["preview_id"]})
        assert done.status_code == 200, done.get_data(as_text=True)
        return done.get_json()

    def look(self, step: str = "bank", **more) -> dict:
        return self.job(self.post("jobs/refresh", {"step": step, **more}))

    def confirm(self, seen: dict, step: str = "bank") -> dict:
        return self.job(self.post("jobs/refresh", {"step": step, "preview_id": seen["preview_id"]}))

    def check(self, step: str = "bank") -> dict:
        seen = self.look(step)
        assert seen["state"] == "done", seen
        return self.confirm(seen, step)

    def row(self, step: str = "bank") -> dict:
        return next(b for b in self.get("connections")["banks"] if b["id"] == step)

    def upload(self, data: bytes, kind: str = "csv"):
        return self.keep(self.web.client.post(
            f"/_bookbot/upload?type={kind}", base_url=server.ORIGIN, data=data,
            headers={**self.web.headers(), "Content-Type": "application/octet-stream"}))

    def leaks(self) -> list[str]:
        """The secrets that are in a file of the books, in a git object, in the state folder or in an answer."""
        seen = [*self.answers, *(p.read_bytes() for p in self.root.rglob("*") if p.is_file())]
        names = git(self.root, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()
        out = subprocess.run(["git", "-C", str(self.root), "cat-file", "--batch"], input="\n".join(names).encode(),
                             capture_output=True, check=True).stdout
        return [s for s in bank_of.SECRETS if any(s.encode() in data for data in (*seen, out))]


@pytest.fixture
def home(tmp_path, monkeypatch):
    bank, ring = bank_of.plug_in(monkeypatch)
    return Home(bank_of.make_home(tmp_path / "home"), bank, ring)


class Kept:
    """A home as it is now: its files, its bank, its keyring and its answers. `again` makes it in the folder of a test,
    with a server that starts there. Nothing of one test is in another one."""

    def __init__(self, home: Home, folder: Path) -> None:
        self.folder = Path(shutil.copytree(home.root, folder, symlinks=True))
        self.bank, self.ring, self.answers = copy.deepcopy(vars(home.bank)), dict(home.ring), tuple(home.answers)

    def again(self, folder: Path, monkeypatch) -> Home:
        bank, ring = bank_of.plug_in(monkeypatch)
        vars(bank).update(copy.deepcopy(self.bank))
        ring.update(self.ring)
        shutil.copytree(self.folder, folder, symlinks=True)
        assert git(folder, "status", "--porcelain") == ""
        home = Home(folder, bank, ring)
        home.answers.extend(self.answers)
        return home


def keep_homes(folder: Path) -> dict[str, Kept]:
    """A home whose bank was connected on the page, and the same one after its first check."""
    with pytest.MonkeyPatch.context() as patch:
        for key, value in no_gpg_env().items():
            patch.setenv(key, value)
        patch.delenv(HELD_ENV, raising=False)
        bank, ring = bank_of.plug_in(patch)
        home = Home(bank_of.make_home(folder / "home"), bank, ring)
        home.connect()
        connected = Kept(home, folder / "connected")
        home.check()
        return {"connected": connected, "checked": Kept(home, folder / "checked")}


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    return keep_homes(tmp_path_factory.mktemp("kept"))


@pytest.fixture
def connected(kept, tmp_path, monkeypatch):
    """`home` after home.connect(), for a test of what comes later."""
    return kept["connected"].again(tmp_path / "home", monkeypatch)


@pytest.fixture
def checked(kept, tmp_path, monkeypatch):
    """`home` after home.connect() and home.check(), for a test of what comes later."""
    return kept["checked"].again(tmp_path / "home", monkeypatch)


# Connect, check, confirm


def test_the_whole_way_from_the_token_to_the_lines_with_one_request_for_each_look(home):
    done = home.connect()
    assert done["step"] == "bank" and home.bank.fetches == 1
    row = home.row()
    assert row["last_good"] == "" and row["budget"] == {"used": 1, "limit": 6}
    assert [p["act"] for p in row["problems"]] == ["check"] and "never checked" in row["problems"][0]["text"]
    seen = home.look()  # The answer that the person just looked at: no other request.
    assert home.bank.fetches == 1 and seen["sentences"][0] == "3 new lines come in."
    assert seen["parts"][0]["accounts"] == ["Checking", "Credit card"] and seen["parts"][0]["waits"] == 3
    head = git(home.root, "rev-parse", "HEAD")
    got = home.confirm(seen)
    assert got["state"] == "done" and got["sentences"] == ["The refresh is done: 3 new lines.", "3 lines wait for you."]
    assert home.bank.fetches == 1 and git(home.root, "rev-parse", "HEAD^") == head
    assert home.get("history")["changes"][0]["here"]  # The person confirmed it on the page.
    text = "\n".join((home.root / p).read_text(encoding="utf-8") for p in bank_imports(home))
    assert "CORNER SHOP" in text and "GARDEN CENTER" in text
    # The starting balance and the lines make the balance of the bank.
    assert re.search(r"balance Assets:Bank:Checking +1500.00 USD", text) and "observed-balance" not in text
    assert home.leaks() == []


def test_a_check_asks_the_bank_once_and_the_confirm_posts_that_same_answer(home):
    home.connect()
    home.check()
    home.bank.add("T-9", TODAY, "-5.25", "NEWS STAND")
    seen = home.look()
    assert home.bank.fetches == 2 and seen["parts"][0]["new"] == 1
    home.bank.add("T-10", TODAY, "-9.00", "TOO LATE")  # After the preview: it is not in what the person confirms.
    home.ring.clear()  # No access is needed any more.
    assert home.confirm(seen)["sentences"][0] == "The refresh is done: 1 new line."
    text = (home.root / IMPORTS).read_text(encoding="utf-8")
    assert home.bank.fetches == 2 and "NEWS STAND" in text and "TOO LATE" not in text


def test_who_does_not_confirm_has_used_one_check_and_at_the_limit_there_is_none(home):
    home.connect()
    home.check()
    for n in range(2, 7):
        assert home.look()["state"] == "done" and home.row()["budget"] == {"used": n, "limit": 6}
    got = home.look()
    assert (got["state"], got["code"]) == ("failed", "check-failed") and "tomorrow" in got["sentences"][0]
    assert home.bank.fetches == 6
    row = home.row()
    assert row["failed"] and "tomorrow" in row["problems"][0]["todo"]


@pytest.mark.parametrize("fails, said", [("blocked", "blocked this program"), ("refused", "refused the access"),
                                         ("lapsed", "subscription"), ("timeout", "did not answer"),
                                         ("crash", "did not answer"), ("broken", "did not answer"),
                                         ("echo", "not one that bookbot can keep")])
def test_each_way_to_fail_has_its_words_and_no_secret(checked, fails, said):
    home = checked
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    home.bank.fails = fails
    got = home.look()
    assert got["state"] == "failed" and said in got["sentences"][0] and "preview_id" not in got
    row = home.row()
    assert row["failed"] and said in row["problems"][0]["text"] and row["last_good"] == TODAY.isoformat()
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    home.bank.fails = ""
    assert home.look()["state"] == "done" and home.leaks() == []


@pytest.mark.parametrize("fails", ["blocked", "refused", "timeout", "crash"])
def test_a_claim_that_fails_says_what_to_do_and_no_secret(home, fails):
    home.bank.fails = fails
    got = refused(home.claim(), 502, "not-allowed")
    assert (("probably still good" in got["error"]) is (fails == "blocked")) and home.leaks() == []
    home.bank.fails, home.ring.broken = "", True
    assert "keyring" in refused(home.claim(), 500, "not-allowed")["error"] and home.leaks() == []


@pytest.mark.parametrize("where", ["the accounts", "the save", "a restart"])
def test_after_a_claim_the_token_is_not_needed_again(home, monkeypatch, where):
    """The access is in the keyring, so the person goes on from the step that failed."""
    assert home.claim().status_code == 200
    if where == "the accounts":
        home.bank.fails = "timeout"
        assert home.accounts()["state"] == "failed"
        home.bank.fails = ""
    elif where == "the save":
        offer = home.accounts()["connect"]["accounts"][0]
        bad = {"accounts": [{"ref": offer["ref"], "name": "<b>"}]}
        refused(home.post("preview", {"action": "simplefin.connect", "input": bad}), 403, "not-allowed")
    else:
        home.web = Browser(home.root)
    posts = sum(1 for r in home.bank.asked if r.method == "POST")
    monkeypatch.setattr(Home, "claim", lambda self: type("Kept", (), {"status_code": 200}))
    assert home.connect()["commit"] and sum(1 for r in home.bank.asked if r.method == "POST") == posts == 1
    assert home.leaks() == []


def test_the_accounts_of_today_are_asked_for_once(home):
    home.claim()
    assert home.accounts()["sentences"] == home.accounts()["sentences"] and home.bank.fetches == 1
    home.accounts(again="yes")
    assert home.bank.fetches == 2


def test_the_offer_names_no_id_of_the_bank_and_what_a_balance_is_of(home):
    home.claim()
    got = home.accounts()
    offer = got["connect"]
    assert offer["day"] == (TODAY - dt.timedelta(days=43)).isoformat() and offer["step"] == ""
    assert not any(ref in json.dumps(got) for ref in (bank_of.CHECKING, bank_of.CARD, bank_of.OLD_AGE))
    assert [(a["name"], a["wanted"]) for a in offer["accounts"]] == [
        ("Everyday Checking", True), ("Rewards Visa", True), ("Roth IRA", False)]


@pytest.mark.parametrize("fails, said", [("refused", "refused the access"), ("no access", "no access for this bank")])
def test_a_bank_that_is_connected_again_is_not_a_failed_one_any_more(home, fails, said):
    """Also when it shows no new account, and so nothing is saved."""
    home.connect()
    home.check()
    good, fetches = home.row()["last_good"], home.bank.fetches
    access = dict(home.ring)
    if fails == "refused":
        home.bank.fails = fails
    else:
        home.ring.clear()
    assert home.look()["state"] == "failed"
    [problem] = home.row()["problems"]
    assert said in problem["text"] and problem["act"] == "connect" and home.get("banks")["banks"][0]["failed"]
    # The saved answer of today proves nothing: the bank is asked, and while it refuses, the page says so.
    assert home.accounts(step="bank")["state"] == "failed" and home.row()["failed"]
    home.bank.fails = ""
    assert home.post("simplefin/claim", {"token": bank_of.TOKEN, "step": "bank"}).status_code == 200
    assert home.row()["failed"]  # A token that was taken is no answer of the bank yet.
    offer = home.accounts(step="bank")
    assert offer["state"] == "done" and offer["connect"]["accounts"] == [] and dict(home.ring) == access
    row = home.row()
    assert (row["failed"], row["problems"], row["last_good"]) == (False, [], good)
    assert not home.get("banks")["banks"][0]["failed"]  # The strip at the top says it too.
    asked = home.bank.fetches
    assert asked > fetches and home.accounts(step="bank")["state"] == "done" and home.bank.fetches == asked


def test_another_failure_stays_when_the_accounts_are_shown_from_the_answer_of_today(home):
    home.connect()
    home.check()
    home.bank.fails = "timeout"
    assert home.look()["state"] == "failed"
    fetches = home.bank.fetches
    assert home.accounts(step="bank")["state"] == "done" and home.bank.fetches == fetches and home.row()["failed"]


def test_a_server_of_one_book_changes_no_connection_of_another_book(home, monkeypatch):
    home.ring[bank_of.connect.SECRET] = bank_of.ACCESS
    bank_of.add_other_book(home.root)
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    data = {"action": "simplefin.connect", "input": {"step": "biz-bank", "accounts": bank_of.NEW_ONE}}
    home.web = server.two_browser(home.root, monkeypatch, "personal")
    refused(home.post("simplefin/accounts", {"step": "biz-bank"}), 403, "not-allowed")
    got = refused(home.post("preview", data), 403, "not-allowed")
    assert got["error"] == "There is no such bank or file."  # As for a check of it: its name is no news of this page.
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    # A step of this book whose mappings are of the other one.
    path = home.root / "sources.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("book: biz", "book: personal").replace(
        "books/biz/imports", "books/personal/imports"), encoding="utf-8", newline="\n")
    git(home.root, "commit", "-qam", "a step of two books")
    got = refused(home.post("preview", data), 403, "not-allowed")
    assert got["error"] == "Another book uses this bank connection, so it cannot change here."
    assert (home.root / "books/biz/rules/mappings.yaml").read_text(encoding="utf-8") == bank_of.MAPPED


def test_a_book_does_not_start_a_connection_with_the_access_of_another_book(home, monkeypatch):
    """The access of a connection with no step yet is under one name in the keyring, and another book uses that name."""
    home.ring[bank_of.connect.SECRET] = bank_of.ACCESS
    bank_of.add_other_book(home.root, secret=bank_of.connect.SECRET)
    asked = len(home.bank.asked)
    home.web = server.two_browser(home.root, monkeypatch, "personal")
    assert home.get("connections")["can_connect"] is False
    got = refused(home.post("simplefin/accounts", {}), 403, "not-allowed")
    assert got["error"] == "Another book uses this bank connection, so it cannot change here."
    assert len(home.bank.asked) == asked
    # A connection of the other book with an access of its own stands in nobody's way.
    path = home.root / "sources.yaml"
    text = path.read_text(encoding="utf-8")
    assert bank_of.connect.SECRET in text
    path.write_text(text.replace(bank_of.connect.SECRET, "keychain:biz-simplefin"), encoding="utf-8", newline="\n")
    git(home.root, "commit", "-qam", "an access of its own")
    assert home.get("connections")["can_connect"] is True
    assert home.accounts()["state"] == "done" and len(home.bank.asked) == asked + 1


def test_the_server_of_its_own_book_adds_the_account(home, monkeypatch):
    home.ring[bank_of.connect.SECRET] = bank_of.ACCESS
    bank_of.add_other_book(home.root)
    home.web = server.two_browser(home.root, monkeypatch, "biz")
    seen = home.post("preview", {"action": "simplefin.connect", "input": {"step": "biz-bank",
                                                                         "accounts": bank_of.NEW_ONE}})
    assert home.post("commit", {"preview_id": seen.get_json()["preview_id"]}).status_code == 200


def test_a_new_account_at_the_bank_is_named_with_the_one_thing_to_do(home):
    home.connect()
    home.check()
    home.bank.names["ACT-7"], home.bank.balances["ACT-7"] = "Holiday Savings", "20.00"
    home.confirm(home.look())
    [problem] = home.row()["problems"]
    assert home.row()["unmapped"] == 1 and problem["act"] == "accounts" and "1 account at your bank is not" in problem[
        "text"]
    offer = home.accounts(step="bank")["connect"]
    assert offer["step"] == "bank" and [a["name"] for a in offer["accounts"]] == ["Holiday Savings"]
    data = {"step": "bank", "accounts": [{"ref": offer["accounts"][0]["ref"], "kind": "savings"}]}
    seen = home.post("preview", {"action": "simplefin.connect", "input": data}).get_json()
    assert home.post("commit", {"preview_id": seen["preview_id"]}).status_code == 200 and home.row()["problems"] == []


# More than one bank


FILES = """
  - id: card-file
    name: My card
    connector: csv
    schedule: manual
    feeds: [card-file]
    writes: ["books/personal/imports/card-file-*.beancount"]
    options:
      preset: chase-card
      files: ["inbox/card-file/*.csv"]
      out: "books/personal/imports/card-file-{year}.beancount"
      accounts: {default: {account: "Liabilities:CreditCard"}}
"""
CARD_CSV = ("Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
            "{day},{day},TOY SHOP,Shopping,Sale,-9.99,\n")


def card_csv(day: dt.date) -> bytes:
    return CARD_CSV.format(day=day.strftime("%m/%d/%Y")).encode()


def add_card(home, content: bytes | None = None) -> None:
    path = home.root / "sources.yaml"
    text = path.read_text(encoding="utf-8")
    source = ("\n  - id: card-file\n    book: personal\n    files: [books/personal/imports/card-file-*.beancount]\n"
              "    schedule: manual\n")
    text = re.sub(r"\nsources:.*?\n", lambda m: FILES + "\nsources:" + source, text, count=1)
    path.write_text(text, encoding="utf-8", newline="\n")
    git(home.root, "commit", "-qam", "a card")
    place = home.root / "inbox/card-file"
    place.mkdir(parents=True)
    (place / "a.csv").write_bytes(card_csv(TODAY) if content is None else content)


def test_when_one_bank_fails_the_others_still_come_in_and_it_is_named(home):
    home.connect()
    home.check()
    before = (home.root / IMPORTS).read_bytes()
    add_card(home)
    home.bank.fails = "timeout"
    seen = home.look("*")
    parts = {p["id"]: p for p in seen["parts"]}
    assert seen["state"] == "done", seen
    assert (parts["bank"]["state"], parts["card-file"]["state"]) == ("failed", "done")
    assert "My banks could not be checked." in seen["sentences"]
    got = home.confirm(seen, "*")
    assert got["state"] == "done" and got["parts"][0]["new"] == 1
    assert "TOY SHOP" in (home.root / IMPORTS.replace("bank-", "card-file-")).read_text(encoding="utf-8")
    assert (home.root / IMPORTS).read_bytes() == before
    assert home.row()["failed"] and not home.row("card-file")["failed"]


def test_each_bank_has_a_commit_of_its_own_and_one_that_cannot_be_saved_adds_nothing(home, monkeypatch):
    home.connect()
    add_card(home)
    head = git(home.root, "rev-parse", "HEAD").strip()
    seen = home.look("*")
    assert [p["state"] for p in seen["parts"]] == ["done", "done"] and seen["sentences"][0] == "4 new lines come in."
    real = household_actions.Household._refresh_real

    def one_fails(self, step_id, *args, **more):
        if step_id == "bank":
            raise household_actions.Refusal("check-failed", "Not this one.")
        return real(self, step_id, *args, **more)

    monkeypatch.setattr(household_actions.Household, "_refresh_real", one_fails)
    got = home.confirm(seen, "*")
    assert got["state"] == "done" and got["sentences"][-1] == "My banks added nothing. Not this one."
    monkeypatch.undo()
    assert git(home.root, "rev-list", "--count", f"{head}..HEAD").strip() == "1"
    assert not (home.root / IMPORTS).exists() and git(home.root, "status", "--porcelain") == ""


# One at a time


def test_a_second_job_and_a_refresh_elsewhere_are_busy(home, monkeypatch):
    home.connect()
    go, real = threading.Event(), household_actions.Household._refresh_dry
    monkeypatch.setattr(household_actions.Household, "_refresh_dry",
                        lambda self, *a: (go.wait(30), real(self, *a))[1])
    first = home.post("jobs/refresh", {"step": "bank"})
    for route, body in (("jobs/refresh", {"step": "bank"}), ("simplefin/accounts", {})):
        refused(home.post(route, body), 409, "busy")
    while not home.get("jobs/current")["progress"]:
        time.sleep(0.01)
    with open(home.root / ".ingest/run.lock", "a+", encoding="utf-8", newline="\n") as lock:
        assert not runlock.take(lock)  # So `bookbot pipeline.run` in a terminal is refused too.
    assert home.get("jobs/current")["id"] == first.get_json()["job"]  # A page that was loaded again finds it.
    go.set()
    assert home.job(first)["state"] == "done"
    with open(home.root / ".ingest/run.lock", "a+", encoding="utf-8", newline="\n") as lock:
        assert runlock.take(lock)
        assert "in progress" in refused(home.post("jobs/refresh", {"step": "bank"}), 409, "busy")["error"]
    done, held = threading.Event(), threading.Event()

    def elsewhere() -> None:
        with ledger_lock(home.root, purpose="a refresh in a terminal"):
            held.set()
            done.wait(30)

    thread = threading.Thread(target=elsewhere)
    thread.start()
    try:
        assert held.wait(30)
        refused(home.post("jobs/refresh", {"step": "bank"}), 409, "busy")
    finally:
        done.set()
        thread.join()
    assert home.look()["state"] == "done"


def test_there_is_no_job_for_another_session(home):
    home.connect()
    home.look()
    assert home.get("jobs/current")["state"] == "done"
    home.web.tab()
    home.web.headers()
    assert home.get("jobs/current") == {"ok": True, "id": "", "state": "none"}
    home.web.tab()
    refused(home.web.get("/_bookbot/jobs/current"), 404, "not-allowed")


# A stop in the middle


STOPPED = """
import json, os, sys
from pathlib import Path
from bookbot.fava import household_actions
from bookbot.fava.household_actions import Household, _Refresh
from bookbot.edit import core
house = Household(sys.argv[1])
answer, digest, when = sys.argv[2:5]
real = _Refresh._run
def run(self, cmd, *args):
    if when == "commit" and "commit" in cmd:
        os._exit(9)
    got = real(self, cmd, *args)
    if when == "step" and "bookbot.connectors.run" in cmd or when == "add" and "add" in cmd and "--" in cmd:
        os._exit(9)
    return got
_Refresh._run = run
head = core.git(house.root, "rev-parse", "HEAD").stdout.strip()
house.gate.acquire()
house._refresh_real("bank", digest, head, answer)
"""


@pytest.mark.parametrize("when", ["step", "add", "commit"])
def test_a_server_that_is_killed_leaves_no_half_and_the_next_one_goes_on(home, when):
    home.connect()
    [answer] = (home.root / ".ingest/raw/bank").glob("*.json")
    digest = home.web.app.house._refresh_dry("bank", str(answer)).digest
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    got = subprocess.run([sys.executable, "-c", STOPPED, str(home.root), str(answer), digest, when], check=False,
                         capture_output=True, timeout=120)
    assert got.returncode == 9, got.stderr.decode()
    expected = bank_imports(home)
    assert all((home.root / p).is_file() for p in expected) and git(home.root, "status", "--porcelain")
    assert sorted(household_jobs.recover(home.web.app.house)) == expected
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "status", "--porcelain") == ""
    assert git(home.root, "rev-parse", "HEAD") == head and household_jobs.recover(home.web.app.house) == []
    assert home.check()["sentences"][0] == "The refresh is done: 3 new lines."


def test_what_somebody_saved_after_the_stop_is_not_taken_back(home):
    home.connect()
    folder = home.root / ".ingest" / household_actions.WORK
    folder.mkdir()
    path = home.root / IMPORTS
    path.write_text("; mine\n", encoding="utf-8", newline="\n")
    (folder / "start.json").write_text(json.dumps({"head": git(home.root, "rev-parse", "HEAD").strip()}),
                                       encoding="utf-8", newline="\n")
    (folder / "made.json").write_text(json.dumps({str(path): "0" * 64, str(home.root / "books.yaml"): "0" * 64}),
                                      encoding="utf-8", newline="\n")
    assert household_jobs.recover(home.web.app.house) == [] and path.read_text(encoding="utf-8") == "; mine\n"
    assert not folder.exists()


STOPPED_SAVE = """
import json, os, sys, time
from bookbot.fava.household_actions import Household, Session
from bookbot.pipeline import gitfiles
house, when, action, data = Household(sys.argv[1]), sys.argv[2], sys.argv[3], json.loads(sys.argv[4])
session = Session("s", "c", time.monotonic())
seen = house.preview(session, action, data)
real, count = gitfiles.install, []
def install(path, *args, **kw):
    if when == "before":  # The new text is in a temporary file beside the old one.
        note = gitfiles.WRITING.get()
        gitfiles.WRITING.set(lambda *a: [note(*a), setattr(gitfiles.platform, "replace", end),
                                         setattr(os, "link", end)])
    done = real(path, *args, **kw)
    count.append(path)
    if when == "file" and len(count) == 1:
        os._exit(9)
    return done
def end(*args, **kw):
    os._exit(9)
gitfiles.install = install
if when == "commit":
    gitfiles.OwnCommit.committing = end
house.commit(session, seen["preview_id"])
"""
A_PLAN = {"categories": [{"account": "Expenses:Pet-Food"}],
          "cash": [{"key": "k1", "amount": "5.00", "payee": "Corner Shop", "date": TODAY.isoformat(),
                    "category": "Expenses:Pet-Food"}],
          "rules": [{"payee": "Corner Shop", "category": "Expenses:Pet-Food"}]}


def stop_a_save(home, when, action="plan.apply", data=None) -> tuple[dict, str]:
    """A process that ends in the middle of a save, as in a power cut. (the files, the last commit) before it."""
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    got = subprocess.run([sys.executable, "-c", STOPPED_SAVE, str(home.root), when, action, json.dumps(
        A_PLAN if data is None else data)], check=False, capture_output=True, timeout=120)
    assert got.returncode == 9, got.stderr.decode()
    assert git(home.root, "rev-parse", "HEAD") == head and (home.root / ".ingest" / household_actions.SAVE).is_dir()
    return before, head


@pytest.mark.parametrize("when", ["before", "file", "commit"])
def test_a_save_that_is_killed_leaves_no_half_and_can_be_made_again(home, when):
    """A plan of three files: right before the first one is written, after one of them, and before the commit is there.
    With the files left as they were, every later save would be refused: they would not be the ones of the history."""
    before, head = stop_a_save(home, when)
    assert git(home.root, "status", "--porcelain")  # Also "before": the temporary file.
    back = household_jobs.recover(home.web.app.house)
    assert len(back) == {"before": 0, "file": 1, "commit": 3}[when]
    assert git(home.root, "status", "--porcelain") == "" and git(home.root, "rev-parse", "HEAD") == head
    assert files(home.root, ".git", ".ingest") == before and household_jobs.recover(home.web.app.house) == []
    assert not (home.root / ".ingest" / household_actions.SAVE).exists()
    assert home.web.do("plan.apply", **A_PLAN)["commit"]
    assert git(home.root, "rev-parse", "HEAD^") == head
    assert not (home.root / ".ingest" / household_actions.SAVE).exists()


def test_an_undo_that_is_killed_leaves_no_half(home):
    made = home.web.do("plan.apply", **A_PLAN)["commit"]
    before, _ = stop_a_save(home, "commit", "changes.undo", {"expect": made})
    assert git(home.root, "status", "--porcelain")
    assert len(household_jobs.recover(home.web.app.house)) == 3
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "status", "--porcelain") == ""


def test_after_a_killed_save_the_work_of_somebody_else_stays(home):
    """A person changed one of the files before the next start: that text stays. A commit made since then stays too."""
    before, _ = stop_a_save(home, "commit")
    [cash] = [n for n, data in files(home.root, ".git", ".ingest").items() if b"Corner Shop" in data and "years" in n]
    path = home.root / cash
    path.write_bytes(path.read_bytes() + b"; mine\n")
    mine = path.read_bytes()
    back = household_jobs.recover(home.web.app.house)
    assert len(back) == 2 and cash not in back and path.read_bytes() == mine
    (path.write_bytes(before[cash]) if cash in before else path.unlink())
    assert git(home.root, "status", "--porcelain") == ""
    stop_a_save(home, "commit")
    git(home.root, "add", "-A")
    git(home.root, "commit", "-q", "-m", "the person saved all of it")
    now = files(home.root, ".git", ".ingest")
    assert household_jobs.recover(home.web.app.house) == [] and files(home.root, ".git", ".ingest") == now


def test_a_note_of_a_save_names_no_file_outside_the_books(home, tmp_path):
    other, inside = tmp_path / "other.txt", home.root / ".git/description"
    other.write_text("x", encoding="utf-8", newline="\n")
    text = inside.read_bytes()
    folder = home.root / ".ingest" / household_actions.SAVE
    for made in ({str(other): [household_jobs.custom.digest(b"x")], str(inside): [household_jobs.custom.digest(text)]},
                 {"books.yaml": 5}, [], None):
        folder.mkdir(parents=True)
        (folder / "start.json").write_text(json.dumps({"head": git(home.root, "rev-parse", "HEAD").strip()}),
                                           encoding="utf-8", newline="\n")
        (folder / "made.json").write_text(json.dumps(made), encoding="utf-8", newline="\n")
        assert household_jobs.recover(home.web.app.house) == [] and not folder.exists()
    assert other.read_text(encoding="utf-8") == "x" and inside.read_bytes() == text
    assert git(home.root, "status", "--porcelain") == ""


def test_a_copy_of_a_dropped_file_that_a_stop_left_in_the_inbox_goes_away(home):
    up = home.upload(card_csv(TODAY)).get_json()
    [staged] = (home.root / ".ingest/uploads").glob("*.csv")
    folder = home.root / "inbox/card"
    folder.mkdir()
    copy, other = folder / connections._file_name(staged), home.root / "inbox/mine/a.csv"
    copy.write_bytes(staged.read_bytes())
    other.parent.mkdir()
    other.write_text("mine", encoding="utf-8", newline="\n")
    household_jobs.recover(home.web.app.house)
    assert not folder.exists() and other.exists() and staged.exists() and up["upload_id"] in staged.name


@pytest.mark.parametrize("new", [{}, {"new_account": "yes"}])
def test_a_new_bank_whose_save_is_killed_leaves_no_file_after_one_start(home, new):
    """The file of the new bank is in its folder, and sources.yaml names it, when the power goes. The first start takes
    back both: with the folder left there, the page would warn of a file of no bank, and the name would be taken. A new
    account and its name are in the same save, so they go back too."""
    up = home.upload(card_csv(TODAY)).get_json()
    [staged] = (home.root / ".ingest/uploads").glob("*.csv")
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    given = {"upload_id": up["upload_id"], "name": "Corner Card", "account": "Liabilities:CreditCard",
             "preset": "chase-card", **new}
    made = 'time.monotonic())\n'
    code = "from pathlib import Path\n" + STOPPED_SAVE.replace(
        made, made + 'session.uploads[data["upload_id"]] = Path(sys.argv[5])\n', 1)
    got = subprocess.run([sys.executable, "-c", code, str(home.root), "commit", "sources.add", json.dumps(given),
                          str(staged)], check=False, capture_output=True, timeout=120)
    assert got.returncode == 9, got.stderr.decode()
    assert "corner-card" in (home.root / "sources.yaml").read_text(encoding="utf-8")
    assert list((home.root / "inbox/corner-card").iterdir()) and git(home.root, "status", "--porcelain")
    house = home.web.app.house
    more = ["books/personal/accounts.beancount", PREFS] if new else []
    assert sorted(household_jobs.recover(house)) == [*more, "sources.yaml"]
    assert not (home.root / "inbox/corner-card").exists() and files(home.root, ".git", ".ingest") == before
    assert git(home.root, "status", "--porcelain") == "" and git(home.root, "rev-parse", "HEAD") == head
    assert connections.view(house)["wrong_place"] == 0
    assert connections._free_step(house, "Corner Card") == "corner-card" and staged.exists()


# A file that was dropped


def add_file(home, name: str = "Söhne Card", **more) -> tuple[dict, dict]:
    up = home.upload(card_csv(TODAY)).get_json()
    given = {"upload_id": up["upload_id"], "name": name, "account": "Liabilities:CreditCard",
             "preset": up["file"]["presets"][0], **more}
    return up, home.post("preview", {"action": "sources.add", "input": given}).get_json()


def test_a_dropped_file_makes_a_bank_and_its_lines_come_in_after_a_preview(home):
    before = files(home.root, ".git", ".ingest")
    up, seen = add_file(home)
    assert up["file"] == {"kind": "csv", "lines": 1, "first_day": TODAY.isoformat(), "last_day": TODAY.isoformat(),
                          "presets": ["chase-card"], "keys": [], "problem": ""}
    assert re.fullmatch('A new bank or card: "Söhne Card"[.] Its lines go to Credit card, from [A-Z][a-z]{2} 1, '
                        r"\d{4} on\.", seen["sentences"][0])
    assert "Money out: 1 line, $9.99. Money in: nothing. " in seen["sentences"][2]
    assert files(home.root, ".git", ".ingest") == before  # The dry run took the file out of inbox/ again.
    done = home.post("commit", {"preview_id": seen["preview_id"]}).get_json()
    assert done["ok"] and done["step"] == "sohne-card"
    [step] = yaml.safe_load((home.root / "sources.yaml").read_text(encoding="utf-8"))["steps"]
    assert (step["id"], step["name"], step["options"]["files"][0]) == ("sohne-card", "Söhne Card",
                                                                       "inbox/sohne-card/*.csv")
    [file] = (home.root / "inbox/sohne-card").iterdir()
    assert re.fullmatch(r"upload-[0-9a-f]{12}\.csv", file.name) and file.read_bytes() == card_csv(TODAY)
    assert not list((home.root / ".ingest/uploads").glob("*.csv"))
    assert [p["act"] for p in home.row("sohne-card")["problems"]] == ["check", "check"]
    assert home.check("sohne-card")["sentences"][0] == "The refresh is done: 1 new line."


CARD_2 = "Liabilities:CreditCard-2"
PREFS = "books/personal/dashboard-prefs.yaml"
HOLIDAY = {"account": "Assets:Bank:Checking", "name": "Holiday funds", "hidden": True}


def names_in(root) -> list[dict]:
    return yaml.safe_load((root / PREFS).read_text(encoding="utf-8")).get("accounts") or []


def refuse_commits(root, words: str) -> Path:
    """A commit hook of the books folder that refuses each commit with these words in its message."""
    hook = root / ".git/hooks/commit-msg"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f'#!/bin/sh\nif grep -q "{words}" "$1"; then exit 1; fi\n', encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    return hook


def test_a_new_bank_with_a_new_account_is_shown_first_and_saved_in_one_commit(home):
    """The preview is of the books with that account in them, and it changes nothing. Save makes one commit: it has the
    account, its name on the pages and the bank."""
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    _, seen = add_file(home, "Travel card", account=CARD_2, new_account="yes")
    assert seen["sentences"][0].startswith('A new bank or card: "Travel card". bookbot opens a new account for it, a '
                                           "credit card, and its lines go there, from ")
    assert "The file has 1 new line." in seen["sentences"][1] and "Money out: 1 line, $9.99." in seen["sentences"][2]
    assert seen["warnings"] == ["Undo does not take a new bank back."]
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    done = home.post("commit", {"preview_id": seen["preview_id"]}).get_json()
    assert done["ok"] and done["step"] == "travel-card" and done["sentences"] == seen["sentences"]
    assert git(home.root, "rev-parse", "HEAD^") == head and git(home.root, "status", "--porcelain") == ""
    assert git(home.root, "log", "-1", "--format=%s") == "bookbot sources.add: step travel-card\n"
    changed = git(home.root, "show", "--name-only", "--format=", "HEAD").split()
    assert sorted(changed) == ["books/personal/accounts.beancount", PREFS, "sources.yaml"]
    assert {"account": CARD_2, "name": "Travel card"} in names_in(home.root)
    assert home.get("history")["changes"][0]["what"] == "Added a bank or a card"
    assert home.get("history")["can_undo"] is False  # As the preview said.
    refused(home.post("preview", {"action": "changes.undo", "input": {}}), 403, "not-allowed")
    assert home.check("travel-card")["sentences"][0] == "The refresh is done: 1 new line."
    assert CARD_2 in (home.root / f"books/personal/imports/travel-card-{TODAY.year}.beancount").read_text(
        encoding="utf-8")


def test_a_new_bank_with_a_new_account_is_saved_as_a_whole_or_not_at_all(home):
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    up, seen = add_file(home, "Travel card", account=CARD_2, new_account="yes")
    hook = refuse_commits(home.root, "bookbot sources.add")
    got = refused(home.post("commit", {"preview_id": seen["preview_id"]}), 422, "check-failed")
    assert "nothing was" in got["error"]
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    assert git(home.root, "status", "--porcelain") == "" and not (home.root / "inbox/travel-card").exists()
    assert not (home.root / ".ingest" / household_actions.SAVE).exists()
    hook.unlink()  # The dropped file is still there for the next try.
    given = {"upload_id": up["upload_id"], "name": "Travel card", "account": CARD_2, "preset": "chase-card",
             "new_account": "yes"}
    again = home.post("preview", {"action": "sources.add", "input": given}).get_json()
    assert again["sentences"] == seen["sentences"]
    assert home.post("commit", {"preview_id": again["preview_id"]}).get_json()["ok"]
    assert git(home.root, "rev-parse", "HEAD^") == head


@pytest.mark.parametrize("file", ["sources.yaml", PREFS, "books/personal/accounts.beancount"])
def test_a_new_bank_with_a_new_account_takes_no_change_of_somebody_else_with_it(home, file):
    """One of its three files has a change that is not in the history. The preview says so already."""
    path = home.root / file
    path.write_bytes(path.read_bytes() + (b"; mine\n" if file.endswith(".beancount") else b"# mine\n"))
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    _, got = add_file(home, "Travel card", account=CARD_2, new_account="yes")
    assert got["ok"] is False and "not saved in its history yet" in got["error"]
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head


def test_a_name_that_another_tab_saved_stays_when_a_new_bank_is_saved(home):
    _, seen = add_file(home, "Travel card", account=CARD_2, new_account="yes")
    home.web.do("prefs.save", accounts=[HOLIDAY])
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    got = refused(home.post("commit", {"preview_id": seen["preview_id"]}), 409, "changed-since-preview")
    assert "The books changed after the preview, so nothing was saved." in got["error"]
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    assert got["preview"]["sentences"] == seen["sentences"]
    assert home.post("commit", {"preview_id": got["preview"]["preview_id"]}).get_json()["ok"]
    assert names_in(home.root) == [HOLIDAY, {"account": CARD_2, "name": "Travel card"}]


def test_two_new_banks_of_one_kind_never_share_an_account(home):
    """Another tab opened the account of the preview for something else: the new bank gets the next one."""
    _, seen = add_file(home, "Travel card", account="Liabilities:CreditCard", new_account="yes")
    home.web.do("accounts.add", account=CARD_2)
    got = refused(home.post("commit", {"preview_id": seen["preview_id"]}), 409, "changed-since-preview")
    assert home.post("commit", {"preview_id": got["preview"]["preview_id"]}).get_json()["ok"]
    assert names_in(home.root) == [{"account": "Liabilities:CreditCard-3", "name": "Travel card"}]
    [step] = yaml.safe_load((home.root / "sources.yaml").read_text(encoding="utf-8"))["steps"]
    assert step["options"]["accounts"] == {"travel-card": {"account": "Liabilities:CreditCard-3"}}


def test_a_new_bank_with_a_new_account_changes_nothing_of_another_book(home, monkeypatch):
    home.ring[bank_of.connect.SECRET] = bank_of.ACCESS
    bank_of.add_other_book(home.root)
    home.web = server.two_browser(home.root, monkeypatch, "personal")
    before = files(home.root / "books/biz")
    _, seen = add_file(home, "Travel card", account=CARD_2, new_account="yes")
    assert home.post("commit", {"preview_id": seen["preview_id"]}).get_json()["ok"]
    changed = git(home.root, "show", "--name-only", "--format=", "HEAD").split()
    assert sorted(changed) == ["books/personal/accounts.beancount", PREFS, "sources.yaml"]
    assert files(home.root / "books/biz") == before and "biz-bank" in (home.root / "sources.yaml").read_text(
        encoding="utf-8")


@pytest.mark.parametrize("file, said", [
    ("sources.yaml", "The list of your banks and files could not be read."),
    ("books/personal/rules/categorize.yaml", "uses the short forms & and * of YAML")])
def test_a_new_bank_with_a_new_account_reads_no_short_forms_of_yaml(home, file, said):
    path = home.root / file
    path.write_bytes(path.read_bytes() + b"x-odd: &a [1]\nx-more: *a\n")
    git(home.root, "commit", "-qam", "short forms")
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    _, got = add_file(home, "Travel card", account=CARD_2, new_account="yes")
    assert got["ok"] is False and said in got["error"]
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head


def test_a_new_bank_does_not_write_over_settings_that_cannot_be_read(home):
    path = home.root / PREFS
    path.write_text("version: 1\nview: [this is not\n", encoding="utf-8", newline="\n")
    git(home.root, "commit", "-qam", "damaged")
    damaged = path.read_bytes()
    _, seen = add_file(home, "Travel card", account=CARD_2, new_account="yes")
    assert "Your settings file could not be read, so the names of the accounts are not saved." in seen["warnings"]
    assert home.post("commit", {"preview_id": seen["preview_id"]}).get_json()["ok"]
    assert path.read_bytes() == damaged and home.row("travel-card")


@pytest.mark.parametrize("account", ["Expenses:Gifts", "Assets:Cash", "Liabilities:CreditCard:Other", "Assets:Bank:X",
                                     "Liabilities:CreditCard-2\n", "../x"])
def test_a_new_bank_file_opens_an_account_of_a_known_kind_only(home, account):
    before = files(home.root, ".git", ".ingest")
    _, got = add_file(home, account=account, new_account="yes")
    assert got["ok"] is False and got["code"] == "not-allowed" and files(home.root, ".git", ".ingest") == before


def test_the_next_file_of_a_bank_goes_to_its_folder(home):
    _, seen = add_file(home, "Card")
    home.post("commit", {"preview_id": seen["preview_id"]})
    home.check("card")
    up = home.upload(card_csv(TODAY).replace(b"TOY SHOP", b"BOOK SHOP")).get_json()
    got = home.look("card", upload_id=up["upload_id"])
    assert got["parts"][0]["new"] == 1 and len(list((home.root / "inbox/card").iterdir())) == 2
    assert home.confirm(got, "card")["state"] == "done"
    wrong = home.upload(b"OFXHEADER:100\n\n<OFX></OFX>\n", "ofx").get_json()
    refused(home.post("jobs/refresh", {"step": "card", "upload_id": wrong["upload_id"]}), 403, "not-allowed")
    refused(home.post("jobs/refresh", {"step": "card", "upload_id": up["upload_id"]}), 404, "not-allowed")


@pytest.mark.parametrize("change", [{"step": "x"}, {"folder": "../x"}, {"connector": "simplefin"}, {"root": "/"},
                                    {"name": ["x"]}, {"upload_id": "../../books.yaml"}, {"upload_id": "0" * 32}])
def test_the_page_names_no_folder_no_step_and_no_path(home, change):
    before = files(home.root, ".git", ".ingest")
    up = home.upload(card_csv(TODAY)).get_json()
    given = {"upload_id": up["upload_id"], "name": "Card", "account": "Liabilities:CreditCard", "preset": "chase-card",
             **change}
    answer = home.post("preview", {"action": "sources.add", "input": given})
    assert answer.status_code in (400, 404) and answer.get_json()["ok"] is False
    assert files(home.root, ".git", ".ingest") == before


@pytest.mark.parametrize("name, slug", [("../../etc", "etc"), ("run: [sh]", "run-sh"), ("Con", "bank-file"),
                                        ("銀行", "bank-file"), ("1st Bank", "bank-1st-bank"), ("-", "bank-file"),
                                        ("A" * 90, "a" * 30)])
def test_the_name_of_a_person_never_leads_out_of_the_inbox(name, slug):
    assert connections.slug_of(name) == slug and connections.add_source.check_step(slug) == slug


@pytest.mark.parametrize("kind", ["pdf", "xlsx", "xls", "numbers", "exe", ""])
def test_a_file_of_another_kind_is_refused_with_what_to_do(home, kind):
    got = refused(home.upload(b"%PDF-1.4", kind), 415 if kind else 415, "not-allowed")
    assert "CSV, OFX, QFX or QIF" in got["error"] and ("PDF" in got["error"]) is (kind == "pdf")
    assert not (home.root / ".ingest/uploads").exists()


@pytest.mark.parametrize("data, said", [(b"<html><body>Sign in</body></html>", "no line"), (b"a,b\n1,2\n", "")])
def test_a_file_with_another_name_than_it_is_says_so(home, data, said):
    got = home.upload(data).get_json()["file"]
    assert got["problem"] and said in got["problem"]


def workbook() -> bytes:
    """The start of an .xlsx file, as a program for sheets writes it."""
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook/>")
    return out.getvalue()


NO_BANK_FILES = {
    "a PDF": (b"%PDF-1.7 x", "This is a PDF"),
    "a PDF with text": (b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n" + b"x" * 200, "PDF"),
    "a PDF after a blank line": (b"\xef\xbb\xbf\r\n%PDF-1.4\n1 0 obj\n", "This is a PDF"),
    "an .xlsx file": (workbook(), "This is an Excel file"),
    "an .xls file": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "This is an Excel file"),
    "a ZIP file": (b"PK\x03\x04" + bytes(range(256)) * 4, "not a file"),
    "a ZIP file with no odd byte": (b"PK\x03\x04 plain text, 1.00\n", "not a file"),
    "a picture": (b"\x89PNG\r\n\x1a\n" + bytes(range(256)), "not a file")}


@pytest.mark.parametrize("name", NO_BANK_FILES)
def test_a_pdf_or_an_excel_file_under_the_name_of_a_bank_file_is_not_kept(home, name):
    data, said = NO_BANK_FILES[name]
    for kind in household_actions.UPLOAD_TYPES:
        got = refused(home.upload(data, kind), 415, "not-allowed")
        assert said in got["error"] and "CSV, OFX, QFX or QIF, then drop that file here" in got["error"], kind
    folder = home.root / ".ingest/uploads"
    assert [p.name for p in folder.iterdir()] == [household_actions.UPLOADS_LIST]
    assert json.loads((folder / household_actions.UPLOADS_LIST).read_text(encoding="utf-8"))["files"] == []
    [session] = home.web.app._sessions.values()
    assert session.uploads == {}  # It takes no place of the ones that a session has.


@pytest.mark.parametrize("name", ["a PDF with text", "an .xlsx file", "an .xls file"])
@pytest.mark.parametrize("way", ["a check", "a new bank"])
def test_no_pdf_and_no_excel_file_comes_into_the_inbox(home, name, way):
    """Also not one that takes the place of a good file after the server looked at it."""
    _, seen = add_file(home, "Card")
    home.post("commit", {"preview_id": seen["preview_id"]})
    home.check("card")
    before, head = files(home.root, ".git", ".ingest"), git(home.root, "rev-parse", "HEAD")
    up = home.upload(card_csv(TODAY).replace(b"TOY SHOP", b"BOOK SHOP"))
    (home.root / f".ingest/uploads/{up.get_json()['upload_id']}.csv").write_bytes(NO_BANK_FILES[name][0])
    if way == "a check":
        answer = home.post("jobs/refresh", {"step": "card", "upload_id": up.get_json()["upload_id"]})
    else:
        answer = home.post("preview", {"action": "sources.add", "input": {
            "upload_id": up.get_json()["upload_id"], "name": "Other card", "account": "Assets:Bank:Checking",
            "preset": "chase-card"}})
    refused(answer, 415, "not-allowed")
    assert files(home.root, ".git", ".ingest") == before and git(home.root, "rev-parse", "HEAD") == head
    assert not list((home.root / ".ingest/uploads").glob("*.csv")) and home.row("card")["problems"] == []


def test_a_file_that_nobody_used_leaves_within_a_day_while_the_server_runs(home):
    up = home.upload(card_csv(TODAY)).get_json()
    [path] = (home.root / ".ingest/uploads").glob("*.csv")
    house = home.web.app.house
    house.clean_uploads()
    assert path.exists()
    old = time.time() - household_actions.UPLOAD_SECONDS - 5
    os.utime(path, (old, old))
    house.clean_uploads()
    assert not path.exists()
    refused(home.post("jobs/refresh", {"step": "bank", "upload_id": up["upload_id"]}), 403, "not-allowed")
    given = {"upload_id": up["upload_id"], "name": "Card", "account": "Liabilities:CreditCard"}
    refused(home.post("preview", {"action": "sources.add", "input": given}), 404, "not-allowed")


# What the page reads


def test_what_a_refresh_of_a_scheduler_said_has_the_one_thing_to_do(home):
    home.connect()
    home.check()
    path = home.root / ".ingest/status.json"
    state = {"run": "x", "trigger": "cli", "started": (dt.datetime.now().astimezone() + dt.timedelta(
        minutes=1)).isoformat(), "running": False, "status": "ok", "steps": [
            {"id": "bank", "status": "ok", "alerts": ["BALANCE DRIFT: Assets:Bank SECRET SHOP", "SOMETHING: SECRET"]}]}
    path.write_text(json.dumps(state), encoding="utf-8", newline="\n")
    [problem] = home.row()["problems"]
    assert "another one than in your books" in problem["text"] and problem["todo"] and not home.row()["failed"]
    assert "SECRET" not in json.dumps(home.row())
    path.write_text(json.dumps({**state, "status": "checks failed", "steps": [{"id": "bank", "status": "ok"}]}),
                    encoding="utf-8", newline="\n")
    assert home.row()["failed"] and home.row()["problems"][0]["act"] == "check"
    assert home.get("banks")["banks"][0]["failed"]  # The strip at the top says it too.


def test_a_check_with_nothing_new_is_a_good_one_and_a_preview_with_lines_is_not_yet(home):
    home.connect()
    assert home.look()["parts"][0]["new"] == 3 and home.row()["last_good"] == "" and not home.row()["failed"]
    home.confirm(home.look())
    assert home.bank.fetches == 2  # The answer of the connection counts for the first look only.
    assert home.row()["last_good"] == TODAY.isoformat()
    path = home.root / ".ingest" / household_jobs.CHECKS
    path.write_text(path.read_text(encoding="utf-8").replace(str(TODAY), "2026-01-02"), encoding="utf-8", newline="\n")
    assert home.look()["sentences"] == ["There is nothing new."] and home.row()["last_good"] == TODAY.isoformat()


def test_a_quiet_month_and_a_file_that_waits_are_named(home):
    home.connect()
    add_card(home, card_csv(TODAY))
    row = home.row("card-file")
    assert row["kind"] == "file" and row["budget"] is None and row["last_good"] == ""
    assert any("1 file waits" in p["text"] for p in row["problems"]) and all(p["todo"] for p in row["problems"])
    (home.root / "inbox/card-file/b.pdf").write_bytes(b"%PDF-1.4")
    assert any("cannot read 1 file" in p["text"] and "PDF" in p["todo"] for p in home.row("card-file")["problems"])
    old = TODAY.replace(day=1) - dt.timedelta(days=130)
    text = (f'{old} * "Toys" ""\n  Liabilities:CreditCard  -1.00 USD\n  Expenses:Personal\n')
    path = home.root / f"books/personal/years/{old.year}.beancount"
    path.write_text((path.read_text(encoding="utf-8") if path.exists() else "") + "\n" + text,
                    encoding="utf-8", newline="\n")
    quiet = home.row("card-file")["quiet"]
    assert quiet and quiet[-1].split()[0] in connections.inbox.MONTH_NAMES
    assert any(quiet[0] in p["text"] and "a quiet month, or a missing file" in p["text"] for p in home.row(
        "card-file")["problems"])


def test_the_page_reads_no_connector_that_is_not_of_bookbot_and_no_alias(home, monkeypatch):
    path = home.root / "sources.yaml"
    path.write_text("steps:\n  - {id: evil, connector: 'evil_module:Bank'}\n", encoding="utf-8", newline="\n")
    before = set(sys.modules)
    assert home.get("connections")["banks"] == [] and "evil_module" not in sys.modules
    assert not any("evil" in m for m in set(sys.modules) - before)
    up = home.upload(card_csv(TODAY)).get_json()
    given = {"upload_id": up["upload_id"], "name": "Card", "account": "Liabilities:CreditCard", "preset": "chase-card"}
    refused(home.post("preview", {"action": "sources.add", "input": given}), 403, "not-allowed")
    path.write_text("a: &a [1]\nsteps: []\nb: *a\n", encoding="utf-8", newline="\n")
    refused(home.keep(home.web.get("/_bookbot/connections")), 422, "check-failed")
    refused(home.post("preview", {"action": "sources.add", "input": given}), 422, "check-failed")


@pytest.mark.parametrize("name", [household_jobs.CHECKS, "autocheck.json", "update.json"])
@pytest.mark.parametrize("text", ["", "[]", "null", "{", '{"app": "bookbot"}', "[" * 100_000, '{"runs": 1}'])
def test_a_state_file_that_is_damaged_stops_no_page(connected, name, text):
    home = connected
    (home.root / ".ingest" / name).write_text(text, encoding="utf-8", newline="\n")
    assert home.get("connections")["ok"] and home.get("banks")["ok"] and home.get("update")["ok"]


DEEP = "[" * 900 + "]" * 900  # It can be read, but a text of it cannot be made on each Python.
STEPS = '{"status": "ok", "started": "2026-12-29T01:00:00", "steps": %s}'


@pytest.mark.parametrize("text", [
    STEPS % '[{"id": "bank", "alerts": 5}]', STEPS % '[{"id": "bank", "alerts": {"a": 1}}]',
    STEPS % '[{"id": "bank", "alerts": [5, null, ["BALANCE DRIFT"]]}]', STEPS % '[{"id": ["bank"]}, 5, null]',
    STEPS % f'[{{"id": "bank", "alerts": {DEEP}}}]', STEPS % f'[{{"id": {DEEP}, "alerts": [{DEEP}]}}]',
    STEPS % '{"id": "bank"}', STEPS % "5", '{"status": 5, "started": 5, "steps": [{"id": "bank"}]}',
    f'{{"status": {DEEP}, "started": {DEEP}, "steps": [{{"id": "bank"}}]}}', "[" * 200_000,
    '{"steps": ' * 200_000, "[]", "5", '"x"', "null", "{", ""])
def test_a_damaged_status_file_stops_no_page(checked, text):
    home = checked
    (home.root / ".ingest/status.json").write_text(text, encoding="utf-8", newline="\n")
    assert [b["id"] for b in home.get("connections")["banks"]] == ["bank"]
    assert [b["id"] for b in home.get("banks")["banks"]] == ["bank"]


def test_a_status_file_that_cannot_be_read_stops_no_page(checked):
    home = checked
    path = home.root / ".ingest/status.json"
    path.unlink(missing_ok=True)
    path.mkdir()  # On each system, reading it is an error of the system and not of the text.
    assert [b["id"] for b in home.get("connections")["banks"]] == ["bank"]
    assert [b["id"] for b in home.get("banks")["banks"]] == ["bank"]


@pytest.mark.parametrize("odd", [DEEP, "5", "{}", "null", '"x"', "-7"], ids=lambda x: x[:4])
def test_a_state_file_with_an_odd_value_in_the_right_form_stops_no_page(checked, odd):
    home = checked
    state, day = home.root / ".ingest", TODAY.isoformat()

    def rows(name: str, head: dict, *forms: dict) -> list[tuple[str, dict]]:
        return [(name, {**head, **form}) for form in forms]

    def each(*keys: str) -> dict:
        return dict.fromkeys(keys, "ODD")

    snap = {"connector": "simplefin", "step": "bank", "fetched_at": "x", "start": day, "days": 1}
    turns = zip(
        rows(household_jobs.CHECKS, household_jobs.CHECKS_HEAD, {"steps": {"bank": "ODD"}},
             {"steps": {"bank": each("tried", "good", "code", "new", "waits")}}, {"steps": "ODD"}),
        rows("autocheck.json", autocheck.HEAD, {"runs": [{"day": "ODD"}]},
             {"runs": [{"day": day, **each("at", "ok", "new", "waits", "parts", "said")}]},
             {"runs": [{"day": day, "said": ["ODD"], "parts": [each("name", "ok", "said")]}]}),
        rows("simplefin/bank-usage.json", {"day": day}, {"count": "ODD"}, {"day": "ODD", "count": 1}, {"count": 6}),
        rows("raw/bank/99999999T000000Z.json", snap, {"responses": "ODD"},
             {"responses": [{"status": 200, "body": {"accounts": [], "errlist": "ODD"}}]},
             {"responses": [{"status": 200, "body": "ODD"}]}), strict=True)
    for turn in turns:
        for name, data in turn:
            (state / name).write_text(json.dumps(data).replace('"ODD"', odd), encoding="utf-8", newline="\n")
        for route in ("connections", "banks"):
            assert [b["id"] for b in home.get(route)["banks"]] == ["bank"]


def test_a_read_only_server_shows_the_page_and_starts_nothing(home):
    home.connect()
    web = Browser(home.root, "read-only")
    before = files(home.root)
    for route in ("connections", "doctor", "update"):
        assert web.own(route)["ok"]
    for route in ("jobs/refresh", "simplefin/accounts", "jobs/version"):
        assert web.client.post(f"/_bookbot/{route}", base_url=server.ORIGIN, json={}).status_code == 405
    assert files(home.root) == before


def test_is_everything_ok_says_the_problems_first_and_no_path(home, monkeypatch):
    rows = home.get("doctor")["rows"]
    assert rows[0]["text"].startswith("Your books are") and all(set(r) == {"status", "text", "fix"} for r in rows)
    from bookbot import doctor

    monkeypatch.setattr(doctor, "identity_row", lambda root: doctor.Row("git identity", "warn", f"at {root}"))
    rows = home.get("doctor")["rows"]
    assert rows[0]["status"] == "warn" and "name" in rows[0]["text"] and rows[0]["fix"]
    assert str(home.root) not in json.dumps(rows)


def test_each_problem_of_the_books_is_a_problem_with_what_to_do(home, monkeypatch):
    """A line that cannot be read in a year that is closed is two problems. Both come before the warnings."""
    from types import SimpleNamespace

    from bookbot import checks, doctor

    monkeypatch.setattr(doctor, "identity_row", lambda root: doctor.Row("git identity", "warn", "x"))
    home.connect()
    home.check()
    failed = [SimpleNamespace(check=c, ok=False) for c in ("load", "locks", "snapshot")]
    monkeypatch.setattr(checks, "check_book", lambda *a, **k: failed)
    rows = home.get("doctor")["rows"]
    states = [r["status"] for r in rows]
    assert states[:3] == ["fail", "fail", "warn"] and "fail" not in states[2:], rows
    assert "cannot read" in rows[0]["text"] and "closed month or year changed" in rows[1]["text"]
    assert all("Undo the last change" in r["fix"] and "bookbot check.all" in r["fix"] for r in rows[:2])
    [waits] = [r for r in rows if "wait for you" in r["text"]]
    assert (waits["status"], waits["fix"]) == ("ok", "")
    said = home.web.app.house.health()  # The help page has the same in one sentence each.
    assert said[0] == f"{rows[0]['text']} {rows[0]['fix']}" and said[1] == f"{rows[1]['text']} {rows[1]['fix']}"
    monkeypatch.setattr(checks, "check_book", lambda *a, **k: failed[1:])
    rows = home.get("doctor")["rows"]
    assert rows[0]["status"] == "fail" and "closed month or year" in rows[0]["text"] and rows[0]["fix"]

    def broken(*a, **k):
        raise OSError("x")

    monkeypatch.setattr(checks, "check_book", broken)
    first = home.get("doctor")["rows"][0]
    assert first["status"] == "fail" and "could not read the books" in first["text"] and "doctor" in first["fix"]


def test_refresh_ignores_pre_pull_and_log_dir_settings(connected, monkeypatch):
    from bookbot.pipeline import runner

    sources_path = connected.root / "sources.yaml"
    data = yaml.safe_load(sources_path.read_text(encoding="utf-8"))
    pipe_cfg = data.setdefault("pipeline", {})
    pipe_cfg.pop("log", None)
    pipe_cfg.update({
        "pre_pull": True,
        "log_dir": "runs",
        "log_copies": ["runs_copy"],
        "derived_files": ["derived.txt"],
        "commit_failed_log": True,
        "preflight_grace_days": 3,
    })
    sources_path.write_text(yaml.safe_dump(data), encoding="utf-8", newline="\n")
    git(connected.root, "commit", "-qam", "set pre_pull and log_dir")

    monkeypatch.setattr(runner, "sync_main", lambda *a, **k: pytest.fail("sync_main must not run in household refresh"))
    got = connected.check()
    assert got["state"] == "done", got
    assert "3 new lines" in got["sentences"][0]
    assert not (connected.root / "runs").exists()
    assert git(connected.root, "status", "--porcelain") == ""
