"""What holds only when the parts of 0.7.0 are together: the pages save with the real plan.apply and cash.add over HTTP,
Undo takes a save back and puts it back, the names of the preferences file agree, and CI runs what is new."""

import ast
import datetime as dt
import http.client
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from beancount import loader
from beancount.core import data

from bookbot.config import load_books
from bookbot.dashboards import custom, prefs
from bookbot.edit import core, history

ROOT = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent


def load_module(name: str):
    spec = importlib.util.spec_from_file_location(f"v070_{Path(name).stem}", TESTS / name)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


household, flow = load_module("test_household_wsgi.py"), load_module("test_money_flow.py")
BOOK, YEAR, git, files = household.BOOK, household.YEAR, household.git, household.files

LINES = """
2026-12-14 * "CORNER SHOP" "Card purchase"
  import-id: "csv:v070/1"
  Expenses:Groceries  12.00 USD
  Liabilities:CreditCard

2026-12-15 ! "CORNER SHOP" "Card purchase"
  import-id: "csv:v070/2"
  Expenses:Uncategorized  100.00 USD
  Liabilities:CreditCard

2026-12-16 ! "MIXED MART 0042" ""
  import-id: "csv:v070/3"
  Liabilities:CreditCard  30.00 USD
  Expenses:Uncategorized

2026-12-16 * "Harbor Broker" "Two shares"
  Assets:Bank:Savings  2 SHARE {10.00 USD}
  Assets:Bank:Checking  -20.00 USD
"""


@pytest.fixture
def root(tmp_path):
    root = household.make_books(tmp_path / "home")
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + LINES, encoding="utf-8", newline="\n")
    accounts = root / BOOK / "accounts.beancount"
    text = accounts.read_text(encoding="utf-8")
    accounts.write_text(re.sub(r"(open Assets:Bank:Savings) +USD", r"\1", text), encoding="utf-8", newline="\n")
    household.commit_all(root, "lines")
    return root


@pytest.fixture
def served(root):
    server = flow.Served(root)
    yield server
    server.stop()


class Http:
    """A browser on a socket: the session, its cookie and its CSRF value."""

    def __init__(self, port: int) -> None:
        self.port, self.cookie, self.csrf = port, "", ""
        self.csrf = self.ask("GET", "session")[1]["csrf"]

    def ask(self, method: str, route: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {"Sec-Fetch-Site": "same-origin", **({"Cookie": self.cookie} if self.cookie else {})}
        if method == "POST":
            headers |= {"Origin": f"http://127.0.0.1:{self.port}", "X-Bookbot-CSRF": self.csrf,
                        "Content-Type": "application/json"}
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        try:
            link.request(method, f"/_bookbot/{route}", None if body is None else json.dumps(body), headers)
            answer = link.getresponse()
            given = answer.getheader("Set-Cookie")
            self.cookie = given.split(";")[0] if given else self.cookie
            return answer.status, json.loads(answer.read().decode("utf-8"))
        finally:
            link.close()

    def preview(self, action: str, data: dict) -> dict:
        status, got = self.ask("POST", "preview", {"action": action, "input": data})
        assert status == 200, got
        return got

    def save(self, action: str, data: dict) -> tuple[dict, dict]:
        seen = self.preview(action, data)
        status, got = self.ask("POST", "commit", {"preview_id": seen["preview_id"]})
        assert status == 200 and got["written"], got
        return seen, got


def books(root: Path) -> dict[str, bytes]:
    return {k: v for k, v in files(root / "books").items()}


def entry(root: Path, import_id: str):
    entries, errors, _ = loader.load_file(str(root / BOOK / "main.beancount"))
    assert not errors
    [found] = [e for e in entries if isinstance(e, data.Transaction) and e.meta.get("import-id") == import_id]
    return found


PLAN = {
    "categories": [{"account": "Expenses:Pets"}],
    "edits": [{"import_id": "csv:v070/2", "was": {"date": "2026-12-15", "amount": "-100.00"}, "payee": "Corner shop",
               "splits": [{"category": "Expenses:Pets", "amount": "35.01"},
                          {"category": "Expenses:Groceries", "amount": "64.99"}]},
              {"import_id": "csv:v070/3", "was": {"date": "2026-12-16", "amount": "30.00"},
               "category": "Expenses:Gifts"}],
    "rules": [{"import_id": "csv:v070/1", "category": "Expenses:Groceries", "accounts": ["Liabilities:CreditCard"]}],
}
CASH = {"amount": "12.50", "payee": "Farm stand", "category": "Expenses:Groceries", "date": "2026-12-15"}


@pytest.mark.parametrize("action, given, words, subject", [
    ("plan.apply", PLAN, ["Make a new category: Pets.", "is split: $35.01 to Pets and $64.99 to Groceries",
                          "is a refund, and goes to Gifts", "Always sort"], "bookbot plan.apply: "),
    ("cash.add", CASH, ["$12.50 in cash to Farm stand"], "bookbot cash.add: "),
])
def test_preview_commit_undo_and_put_back_over_http(root, served, action, given, words, subject):
    web = Http(served.app.port)
    before, head = books(root), git(root, "rev-parse", "HEAD").strip()
    seen = web.preview(action, given)
    assert all(any(w in s for s in seen["sentences"]) for w in words), seen["sentences"]
    assert "Expenses:" not in " ".join(seen["sentences"])
    assert books(root) == before and git(root, "rev-parse", "HEAD").strip() == head  # A preview changes nothing.

    status, done = web.ask("POST", "commit", {"preview_id": seen["preview_id"]})
    assert status == 200 and done["written"] and done["sentences"] == seen["sentences"]
    after = books(root)
    assert after != before and git(root, "log", "-1", "--format=%s").startswith(subject)
    assert git(root, "rev-parse", "HEAD").startswith(done["commit"]) and len(done["commit"]) >= 4
    assert git(root, "rev-list", "--count", f"{head}..HEAD").strip() == "1" and git(root, "status", "--porcelain") == ""
    assert web.ask("POST", "commit", {"preview_id": seen["preview_id"]})[0] == 403  # Each preview works one time.

    # Undo names the commit that it takes back. Then that commit is not the newest one any more.
    _, undone = web.save("changes.undo", {"expect": done["commit"]})
    assert books(root) == before
    status, got = web.ask("POST", "preview", {"action": "changes.undo", "input": {"expect": done["commit"]}})
    assert (status, got["code"]) == (409, "changed-since-preview") and "nothing was taken back" in got["error"]
    web.save("changes.undo", {"expect": undone["commit"]})
    assert books(root) == after and git(root, "rev-list", "--count", f"{head}..HEAD").strip() == "3"
    got = web.ask("GET", "history")[1]
    assert got["can_undo"] and got["changes"][0]["what"].startswith("Put back: ")


def test_the_real_operations_have_the_contract_that_the_pages_use(root, served):
    """plan.apply always commits, so nothing can ask it to; and each edit says what the person saw."""
    web = Http(served.app.port)
    for action, given in (("plan.apply", PLAN), ("cash.add", CASH)):
        status, got = web.ask("POST", "preview", {"action": action, "input": {**given, "commit": True}})
        assert (status, got["code"]) == (400, "not-allowed")
    edit = PLAN["edits"][1]
    before, head = books(root), git(root, "rev-parse", "HEAD")
    for row, want in (({k: v for k, v in edit.items() if k != "was"}, (403, "not-allowed")),
                      ({**edit, "was": {"date": "2026-12-16", "amount": "31.00"}}, (409, "changed-since-preview")),
                      ({**edit, "import_id": "csv:v070/none"}, (409, "changed-since-preview"))):
        status, got = web.ask("POST", "preview", {"action": "plan.apply", "input": {"edits": [row]}})
        assert (status, got["code"]) == want and "Expenses" not in got["error"], got
    assert books(root) == before and git(root, "rev-parse", "HEAD") == head


def test_the_names_of_the_preferences_file_agree(root):
    """prefs.py writes the file, history.py lets an undo change it, and init makes it."""
    assert prefs.FILE_NAME == history.PREFS == "dashboard-prefs.yaml"
    known = load_books(root)
    path = prefs.prefs_file(core.load_ledger(known, "personal"))
    rel = path.relative_to(root.resolve()).as_posix()
    assert path.is_file() and rel == f"{BOOK}/{prefs.FILE_NAME}" and history.data_file(known, rel) == ""
    assert history.data_file(known, f"{BOOK}/other.yaml") and history.data_file(known, prefs.FILE_NAME)


# The dialog of the pages against the real server

START = """
const ledger = { ...(await ledgerNow()) };
const open = async (query) => {
  kit.setAddress({ dashboard: "transactions", q: query });
  const list = await mount(panelOf("Transactions", "All transactions"), { ledger, variables: {} });
  return list;
};
const lines = (p) => p.nodes().filter((n) => n.type === "tr" && n.props.onClick);
const rows = (p) => lines(p).map((n) => n.children.map((c) => textOf(c)));
const press = async (p, i) => { lines(p)[i].props.onClick(); await p.settle(); };
const inDialog = (p) => p.nodes().filter((n) => n.type === "dialog").flatMap((d) => p.nodes([], d));
const sent = (route) => page.asked.filter((a) => a.route === route);
"""


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    return flow.Pages(tmp_path_factory.mktemp("pages"))


@pytest.mark.node
def test_a_split_a_new_category_and_undo_in_the_dialog(pages, root, served):
    got = pages.run(START + """
const p = await open("corner shop");
const out = { before: rows(p), mode: kit.canSave ? "ok" : "" };
await press(p, 0);
out.title = p.title();
out.facts = p.dialog();
await p.press("Split bill");
out.legend = p.nodes().filter((n) => n.type === "legend").map(textOf);
const left = () => textOf(p.nodes().find((n) => n.props["aria-live"] === "polite"));
await p.type("Amount of part 1", "35,01");
out.left = [left()];
await p.type("Amount of part 2", "70");
out.left.push(left());
out.blocked = p.one("Look it over").props.disabled;
await p.type("Amount of part 2", "64.99");
out.left.push(left());
const picker = (i) => p.nodes().filter((n) => n.type === "button" && "aria-expanded" in n.props)[i].props.onClick();
picker(0);
await p.settle();
await p.press("+ New category");
await p.type("Name of the new category", "Grocery");
out.near = p.dialog().includes("You have “Groceries” already.");
await p.type("Name of the new category", "Pet food");
await p.type("Group", "food");
await p.press("Use this name");
picker(1);
await p.settle();
await p.press("Groceries", { types: ["div"] });
await p.type("Name", "Corner shop");
out.unsaved = false;
await p.press("Close");
out.asks = p.dialog().includes("Your change is not saved yet.");
await p.press("Keep editing");
await p.press("Look it over");
out.preview = p.nodes().filter((n) => n.type === "li").map(textOf);
out.plan = sent("preview").pop().body;
await p.press("Save", { twice: true });
out.commits = sent("commit").length;
out.dialog = p.dialog();
out.after = rows(p);
out.kept = page.storage.getItem("bookbot-split-categories");
await p.press("Undo", { twice: true });
out.undone = rows(p);
out.undo = sent("preview").pop().body;
await p.press("Put it back");
out.again = rows(p);
// The next split of the store starts with the same categories, and with no amount.
await press(p, 1);
await p.press("Split bill");
out.next = p.nodes().filter((n) => n.type === "button" && "aria-expanded" in n.props).map(textOf);
out.amounts = p.nodes().filter((n) => n.type === "input" && n.props.inputMode === "decimal").map((n) => n.props.value);
answer(out);
""", served.base, server=True)
    assert [r[1:] for r in got["before"]] == [["CORNER SHOP", "Not sorted yet", "-$100.00"],
                                             ["CORNER SHOP", "Groceries", "-$12.00"]]
    assert got["title"] == "CORNER SHOP" and "What the bank wroteCORNER SHOP" in got["facts"]
    assert got["legend"] == ["Split $100.00"]
    assert got["left"] == ["What's left: $0.00", "$5.01 too much", "What's left: $0.00"] and got["blocked"]
    assert got["near"] and got["asks"]
    assert got["preview"][0] == "Make a new category: Pet Food." and got["preview"][-1] == (
        "“Pet food” will be in the group “Food”.")
    assert got["plan"] == {"action": "plan.apply", "input": {
        "categories": [{"account": "Expenses:Pet-Food"}], "edits": [{
            "import_id": "csv:v070/2", "was": {"date": "2026-12-15", "amount": "-100.00"}, "payee": "Corner shop",
            "splits": [{"category": "Expenses:Pet-Food", "amount": "35.01"},
                       {"category": "Expenses:Groceries", "amount": "64.99"}]}]}}
    # The group is a setting, saved one step before: one commit for it, one for the books, whatever is pressed twice.
    assert got["commits"] == 2 and got["dialog"] == ""
    assert got["after"][0][1:] == ["Corner shop", "Pet food, Groceries", "-$100.00"]
    assert got["undone"][0][1:] == got["before"][0][1:] and got["again"] == got["after"]
    assert set(got["undo"]["input"]) == {"expect"} and got["undo"]["input"]["expect"]
    assert json.loads(got["kept"]) == {"corner shop": ["Expenses:Pet-Food", "Expenses:Groceries"]}
    assert got["next"] == ["Pet food", "Groceries"] and got["amounts"] == ["", "12.00"]
    subjects = git(root, "log", "--format=%s", "-4").splitlines()
    assert [s.split(":")[0].removeprefix("bookbot ") for s in reversed(subjects)][:2] == ["prefs.save", "plan.apply"]
    found = entry(root, "csv:v070/2")
    assert [(p.account, str(p.units.number)) for p in found.postings] == [
        ("Expenses:Pet-Food", "35.01"), ("Expenses:Groceries", "64.99"), ("Liabilities:CreditCard", "-100.00")]
    assert found.payee == "Corner shop" and found.meta["bank-payee"] == "CORNER SHOP" and found.flag == "*"
    assert "group: food" in (root / BOOK / prefs.FILE_NAME).read_text(encoding="utf-8").split("Pet-Food")[1]


@pytest.mark.node
def test_a_refund_a_rule_and_a_suggestion_in_the_dialog(pages, root, served):
    got = pages.run(START + """
const p = await open("mixed mart");
await press(p, 0);
const out = { facts: p.dialog() };
await p.press("Split bill");
out.legend = p.nodes().filter((n) => n.type === "legend").map(textOf);
out.rule = p.has("Always sort this store");
p.leave();
kit.setAddress({ q: "" });
const q = await open("corner shop");
await press(q, 0);
out.hint = [q.has("Use Groceries"), q.has("1 of 1 time")];
await q.press("Use Groceries");
const box = q.nodes().find((n) => n.type === "label" && textOf(n).startsWith("Always sort this store"));
out.off = q.nodes([], box).find((n) => n.type === "input").props.checked;
await q.check("Always sort this store");
out.where = [q.has("On any card"), q.has("Only on this card (Credit card)")];
await q.check("Only on this card");
await q.press("Look it over");
out.preview = q.nodes().filter((n) => n.type === "li").map(textOf);
await q.press("Save");
out.sent = sent("preview").pop().body.input;
answer(out);
""", served.base, server=True)
    assert "$30.00" in got["facts"] and got["legend"] == ["Refund of $30.00"] and got["rule"] is False
    assert got["hint"] == [True, True] and got["off"] is False and got["where"] == [True, True]
    assert any("It would have matched 2 lines of the past, and it changes none of them." in s for s in got["preview"])
    assert got["sent"]["rules"] == [{"import_id": "csv:v070/2", "category": "Expenses:Groceries",
                                     "accounts": ["Liabilities:CreditCard"]}]
    rules = (root / BOOK / "rules/categorize.yaml").read_text(encoding="utf-8")
    assert 'payee_exact: "CORNER SHOP"' in rules and 'accounts: ["Liabilities:CreditCard"]' in rules
    assert entry(root, "csv:v070/1").payee == "CORNER SHOP"  # The rule changes no line that is there.


@pytest.mark.node
def test_what_cannot_change_has_a_reason_and_no_field(pages, root, served):
    """An investment, a transfer between two accounts, and a day in a closed month."""
    ledger = core.load_ledger(load_books(root), "personal")
    got = pages.run(START + """
const out = {};
for (const query of input.queries) {
  const p = await open(query);
  await press(p, 0);
  const fields = inDialog(p).filter((n) => ["input", "select"].includes(n.type)).length;
  out[query] = [p.dialog(), fields, p.find("Look it over").length];
  kit.closeAll();
  await p.settle();
  p.leave();
}
answer(out);
""", served.base, server=True, queries=["harbor broker", "transfer to savings"])
    for query, words in (("harbor broker", "It is an investment"), ("transfer to savings", "two of your own accounts")):
        said, fields, buttons = got[query]
        assert "This one can’t be changed here" in said and words in said and (fields, buttons) == (0, 0), said
    row = next(e for e in ledger.transactions() if e.payee == "CORNER SHOP")
    house = served.app.house
    assert house._why_not(ledger, row) == ""
    ledger.locked = lambda day: "a closed month"
    assert house._why_not(ledger, row) == "It is in a month or a year that is closed."


@pytest.mark.node
def test_a_session_that_ended_is_renewed_and_the_typed_text_stays(pages, root, served):
    got = pages.run(START + """
const p = await open("corner shop");
await press(p, 0);
await p.press("Use Groceries");
await p.type("Name", "My corner shop");
// The server forgets the session (it started again): the next request gets "session-ended".
await fetch("/_bookbot/health");
page.forget();
await p.press("Look it over");
const out = { first: p.nodes().filter((n) => n.type === "li").map(textOf), sessions: sent("session").length };
page.forget();
await p.press("Save");
out.after = rows(p)[0];
out.sessions2 = sent("session").length;
out.alerts = p.nodes().filter((n) => n.props.role === "alert").map(textOf).join("");
answer(out);
""", served.base, server=True)
    assert any('gets the name "My corner shop"' in s for s in got["first"])
    # Renewed one time for each, and nothing says so.
    assert got["sessions"] == 2 and got["sessions2"] == 3 and got["alerts"] == ""
    assert got["after"][1:] == ["My corner shop", "Groceries", "-$100.00"]
    assert git(root, "rev-list", "--count", "HEAD").strip() == "3"


@pytest.mark.node
def test_another_change_after_the_preview_shows_the_new_one_and_saves_nothing(pages, root, served):
    got = pages.run(START + """
const p = await open("corner shop");
await press(p, 0);
await p.press("Use Groceries");
await p.press("Look it over");
const other = await fetch("/_bookbot/session").then((r) => r.json());
const post = (route, body) => fetch(`/_bookbot/${route}`, { method: "POST", body: JSON.stringify(body),
  headers: { "Content-Type": "application/json", "X-Bookbot-CSRF": other.csrf } }).then((r) => r.json());
const seen = await post("preview", { action: "cash.add", input: input.cash });
await post("commit", { preview_id: seen.preview_id });
await p.press("Save");
const out = { said: p.dialog(), heads: sent("commit").length };
await p.press("Save");
out.after = rows(p)[0];
answer(out);
""", served.base, server=True, cash=CASH)
    assert "The books changed after the preview, so nothing was saved. Look at the new preview." in got["said"]
    assert "This will change" in got["said"] and got["after"][2] == "Groceries"


# Who answers at /_bookbot/, and what the pages do then


MODES = START + """
const p = await open("corner shop");
const out = { rows: rows(p).length, simple: page.classes.has("simple-books") };
await press(p, 0);
out.fields = inDialog(p).filter((n) => n.type === "input").length;
out.buttons = p.find(/./).map((n) => n.props["aria-label"] || textOf(n));
out.facts = p.dialog();
out.links = p.nodes().filter((n) => n.type === "a").map((n) => n.props.href);
const o = await mount(panelOf("Overview", "How these pages look"), { ledger, variables: {} });
out.look = o.text();
answer(out);
"""


@pytest.mark.node
@pytest.mark.parametrize("mode", ["read-only", "plain", "gone"])
def test_the_pages_show_the_numbers_and_no_button_when_nothing_can_be_saved(pages, root, served, mode):
    """The read-only server; plain Fava, where nobody answers; and a server that is gone when the page asks it."""
    if mode == "read-only":
        served.app.mode = "read-only"
        got = pages.run(MODES, served.base, server=True)
    elif mode == "plain":
        got = pages.run(MODES, served.base)
    else:
        got = pages.run("page.hooks.before = () => { throw new TypeError('fetch failed'); };\n" + MODES, served.base)
    assert got["rows"] == 2 and got["fields"] == 0
    assert set(got["buttons"]) & {"Look it over", "Split bill", "Save", "Undo"} == set()
    assert {"Close", "Previous", "Next"} <= set(got["buttons"])
    assert "Paid withCredit card" in got["facts"] and "What the bank wroteCORNER SHOP" in got["facts"]
    # The simple view is a setting that only bookbot tells. In it, no link leads to an accounting page.
    assert got["simple"] is (mode == "read-only") and bool(got["links"]) is (mode != "read-only")
    assert "Spending includes taxes." in got["look"] and "accounting menu is" in got["look"]


@pytest.mark.node
def test_a_server_that_goes_away_leaves_what_was_typed(pages, root, served):
    got = pages.run(START + """
const p = await open("corner shop");
await press(p, 0);
await p.type("Name", "My corner shop");
page.hooks.before = () => { throw new TypeError("fetch failed"); };
await p.press("Look it over");
const field = () => p.nodes().find((n) => n.type === "input" && n.props.maxLength === 200)?.props.value;
const out = { said: p.dialog(), name: field(), look: p.find("Look it over").length };
page.hooks.before = null;
await p.press("Try again");
out.back = [field(), p.find("Look it over").length];
await p.press("Look it over");
out.preview = p.nodes().filter((n) => n.type === "li").map(textOf);
answer(out);
""", served.base, server=True)
    assert "bookbot does not answer any more" in got["said"] and got["name"] == "My corner shop" and got["look"] == 0
    assert got["back"] == ["My corner shop", 1] and 'gets the name "My corner shop"' in got["preview"][0]


@pytest.mark.node
def test_the_settings_stay_when_the_server_goes_away_during_a_save(pages, root, served):
    """The simple view, the names and the choice about taxes: a server that does not answer takes none of them away."""
    path = root / BOOK / prefs.FILE_NAME
    data_ = yaml.safe_load(path.read_text(encoding="utf-8"))
    data_["view"]["spending_includes_taxes"] = False
    data_["accounts"] = [{"account": "Liabilities:CreditCard", "name": "The blue card"}]
    path.write_text(yaml.safe_dump(data_, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    household.commit_all(root, "settings")
    got = pages.run(START + """
const p = await open("corner shop");
await press(p, 0);
await p.type("Name", "My corner shop");
await p.press("Look it over");
const seen = async () => {
  const found = await kit.settings();
  return { simple: page.classes.has("simple-books"), journal: p.has("accounting view"), taxes: found.taxes,
           card: found.name("Liabilities:CreditCard"), groups: found.groups.length, rows: rows(p).length,
           facts: p.dialog().includes("Paid withThe blue card") };
};
const out = { before: await seen() };
page.hooks.before = () => { throw new TypeError("fetch failed"); };
await p.press("Save");
out.gone = await seen();
out.said = p.dialog();
await p.press("Go back");
const field = () => p.nodes().find((n) => n.type === "input" && n.props.maxLength === 200)?.props.value;
out.name = [field(), p.find("Try again").length, p.find("Look it over").length];
// A server that answers with an error in place of the settings takes nothing away either.
page.hooks.before = (route) => (/^(prefs|categories)/.test(route)
  ? new Response(JSON.stringify({ ok: false, error: "no" }), { status: 500 }) : null);
await p.press("Try again");
out.half = await seen();
page.hooks.before = null;
kit.saved();
await p.settle();
out.back = await seen();
out.name2 = [field(), p.find("Look it over").length];
answer(out);
""", served.base, server=True)
    assert got["before"] == {"simple": True, "journal": False, "taxes": False, "card": "The blue card",
                             "groups": got["before"]["groups"], "rows": 2, "facts": True}
    assert got["before"]["groups"] > 1 and "bookbot does not answer any more" in got["said"]
    assert got["gone"] == got["half"] == got["back"] == got["before"]
    assert got["name"] == ["My corner shop", 1, 0] and got["name2"] == ["My corner shop", 1]


@pytest.mark.node
def test_undo_while_the_dialog_is_open_shows_the_entry_as_it_is_now(pages, root, served):
    got = pages.run(START + """
const p = await open("corner shop");
const field = () => p.nodes().find((n) => n.type === "input" && n.props.maxLength === 200)?.props.value;
const pick = () => textOf(p.nodes().find((n) => n.type === "button" && "aria-expanded" in n.props));
const facts = () => { const d = p.nodes().filter((n) => n.type === "dd").map(textOf); return [d[1], d[d.length - 1]]; };
const seen = () => ({ title: p.title(), facts: facts(), name: field(), pick: pick(), warn: p.has("Load the page") });
const save = async () => {
  await press(p, 0);
  await p.press("Use Groceries");
  await p.type("Name", "My corner shop");
  await p.press("Look it over");
  await p.press("Save");
};
await save();
await press(p, 0);
const out = { saved: seen() };
await p.press("Undo");
out.undone = seen();
await p.press("Put it back");
out.again = seen();
// With something typed: what is typed stays, and the facts are the ones of now.
await p.type("Name", "Another name");
await p.press("Undo");
out.typed = seen();
await p.press("Look it over");
out.plan = sent("preview").pop().body.input;
out.preview = p.nodes().filter((n) => n.type === "li").map(textOf);
await p.press("Save");
out.after = rows(p)[0];
// Next and Previous know the entry as it is now.
await press(p, 0);
await p.press("Undo");
await p.press("Next");
await p.press("Previous");
out.turned = seen();
answer(out);
""", served.base, server=True)
    new = {"title": "My corner shop", "facts": ["My corner shop", "Groceries"], "name": "My corner shop",
           "pick": "Groceries", "warn": False}
    old = {"title": "CORNER SHOP", "facts": ["CORNER SHOP", "Not sorted yet"], "name": "CORNER SHOP",
           "pick": "Choose a category", "warn": False}
    assert got["saved"] == got["again"] == new and got["undone"] == got["turned"] == old
    assert got["typed"] == {**old, "name": "Another name", "pick": "Groceries"}
    [edit] = got["plan"]["edits"]
    assert edit == {"import_id": "csv:v070/2", "was": {"date": "2026-12-15", "amount": "-100.00"},
                    "payee": "Another name", "category": "Expenses:Groceries"}
    assert any('gets the name "Another name"' in s for s in got["preview"])
    assert got["after"][1:] == ["Another name", "Groceries", "-$100.00"]


@pytest.mark.node
def test_an_entry_that_is_not_there_any_more_has_no_field(pages, root, served):
    """An entry with no id of an import is found by its place and its words. After Undo they are other ones: the page
    says so, and the fields for the entry of before are gone. When nobody answers, what was typed stays."""
    got = pages.run(START + """
const p = await open("oddfellow mercantile");
await press(p, 0);
await p.type("Name", "The odd shop");
await p.press("Look it over");
await p.press("Save");
const q = await open("the odd shop");
const fields = () => inDialog(q).filter((n) => ["input", "select"].includes(n.type)).length;
p.leave();
await press(q, 0);
const out = { before: [fields(), q.has("Load the page again")] };
page.hooks.before = () => { throw new TypeError("fetch failed"); };
kit.saved();
await q.settle();
out.gone = [q.dialog().includes("The odd shop"), q.has("Load the page again")];
page.hooks.before = null;
await kit.session({ again: true });
kit.saved();
await q.settle();
out.back = [fields(), q.has("Load the page again")];
await q.press("Undo");
out.after = [fields(), q.find("Look it over").length, q.has("The books changed after this page was loaded.")];
await q.press("Load the page again");
out.closed = q.dialog();
answer(out);
""", served.base, server=True)
    assert got["before"][0] > 0 and got["before"][1] is False and got["gone"] == [True, False]
    assert got["back"] == got["before"] and got["after"] == [0, 0, True] and got["closed"] == ""


@pytest.mark.node
def test_the_dialog_asks_what_became_of_cash_from_the_bank(pages, root, served):
    got = pages.run(START + """
const p = await open("atm withdrawal");
await press(p, 0);
const out = { asks: p.dialog() };
await p.press("I don’t remember");
await p.press("Look it over");
out.preview = p.nodes().filter((n) => n.type === "li").map(textOf);
await p.press("Go back");
await p.press("In my wallet");
await p.press("Look it over");
out.edit = sent("preview").pop().body.input.edits[0];
await p.press("Save");
out.after = rows(p)[0];
await press(p, 0);
const pressed = () => p.nodes().filter((n) => n.type === "button" && n.props["aria-pressed"]).map(textOf);
out.now = [pressed(), p.one("Look it over").props.disabled];
await p.press("This was not cash");
out.plain = p.nodes().filter((n) => n.type === "button" && "aria-expanded" in n.props).map(textOf);
answer(out);
""", served.base, server=True)
    assert "What happened to this cash?In my walletSpent on one thingI don’t remember" in got["asks"]
    assert "goes to Cash, not tracked. This makes the new account" in got["preview"][0]
    assert (got["edit"]["category"], got["edit"]["settle"]) == ("Assets:Cash", "wallet")
    assert got["after"][2] == "Cash" and got["now"] == [["In my wallet"], True] and got["plain"] == ["Cash"]


@pytest.mark.node
def test_each_open_panel_shows_the_new_numbers_after_a_save(pages, root, served):
    """No reload of the page: three panels are open, and one save changes them all."""
    got = pages.run(START + """
const open3 = [];
for (const [d, t] of [["Overview", "At a glance"], ["Money flow", "Where the money came from, and where it went"],
                      ["To sort", "Waiting for you"]]) {
  open3.push(await mount(panelOf(d, t), { ledger, variables: {} }));
}
const seen = () => [...open3.slice(0, 2).map((p) => p.find(/›/).map(textOf)), [open3[2].text()]];
const before = seen();
await kit.saveNow("plan.apply", { edits: [input.edit] });
await kit.saveNow("cash.add", input.cash);
for (const p of open3) await p.settle();
answer({ before, after: seen() });
""", served.base, server=True, edit={**PLAN["edits"][0], "splits": [], "category": "Expenses:Groceries"},
                    cash={**CASH, "date": "2026-12-20"})
    (glance, flows, waits), (glance2, flows2, waits2) = got["before"], got["after"]
    assert "7 lines to sort" in glance[3] and "6 lines to sort" in glance2[3]
    assert glance[1] != glance2[1] and flows[1] != flows2[1] and flows[3] != flows2[3]
    assert "7 lines to sort" in waits[0] and "6 lines to sort" in waits2[0]


@pytest.mark.node
def test_a_late_answer_from_before_a_save_is_never_shown(pages, root, served):
    """A query that is on its way while a save runs: its answer comes last, and the panel still shows the new books. No
    step waits for a time: each one waits for the one before it."""
    got = pages.run(START + """
let before = true; // Until the save, each question of the panel gets its answer only when `release` is called.
let release;
let asked;
const held = new Promise((r) => { release = r; });
const reached = new Promise((r) => { asked = r; });
const late = [];
const query = ledger.query;
const real = { ...ledger, query: (bql) => {
  const rows = query(bql);
  if (!before) return rows;
  const answerLater = rows.then(async (found) => { asked(); await held; return found; });
  late.push(answerLater);
  return answerLater;
} };
kit.setAddress({ q: "corner shop" });
const p = await mount(panelOf("Transactions", "All transactions"), { ledger: real, variables: {} });
await reached; // The books of before the save gave an answer, and it did not come to the panel yet.
const out = { empty: rows(p).length };
const seen = await kit.preview("plan.apply", { edits: [input.edit] });
before = false;
await kit.commit(seen.preview_id);
while (!rows(p).length) await p.settle(); // The answer of after the save comes first.
out.first = rows(p)[0];
release();
out.old = (await Promise.all(late)).map((found) => JSON.stringify(found).includes("CORNER SHOP"));
await p.settle();
const cached = await kit.cachedQuery(real, "SELECT count(*) AS n");
answer({ ...out, rows: rows(p), same: cached === (await kit.cachedQuery(real, "SELECT count(*) AS n")) });
""", served.base, server=True, edit={**PLAN["edits"][0], "splits": [], "category": "Expenses:Groceries"})
    new = ["Corner shop", "Groceries", "-$100.00"]
    assert got["empty"] == 0 and True in got["old"]
    assert got["first"][1:] == new and got["rows"][0][1:] == new and got["same"]


@pytest.mark.node
def test_the_page_works_when_the_browser_keeps_nothing(pages, root, served):
    got = pages.run(START + """
const p = await open("corner shop");
await press(p, 0);
await p.press("Split bill");
const kept = kit.keepSplit("Corner shop", ["Expenses:Groceries"]) ?? null;
answer([kit.lastSplit("Corner shop"), kept, p.find("Fill remaining").length]);
""", served.base, server=True, noStorage=True)
    assert got == [[], None, 1]


# Data & Connections and Settings, with a bank that is made up (test_simplefin_connect.Bank)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """(a server of a new household, its bank, its folder)."""
    jobs = load_module("test_household_jobs.py")
    bank, _ = jobs.bank_of.plug_in(monkeypatch)
    folder = jobs.bank_of.make_home(tmp_path / "home")
    server = flow.Served(folder)
    yield SimpleNamespace(server=server, bank=bank, root=folder, jobs=jobs)
    server.stop()


BANKS = """
const ledger = await ledgerNow();
const panel = (title, tab = "Data & Connections") => mount(panelOf(tab, title), { ledger, variables: {} });
const until = async (p, what) => {
  for (let i = 0; i < 600; i++) {
    await p.settle();
    if (what()) return;
    await new Promise((r) => setTimeout(r, 25));
  }
  throw new Error(`it never came: ${p.text().slice(0, 1500)}`);
};
const sent = (route) => page.asked.filter((a) => a.route.split("?")[0] === route && a.method === "POST");
const values = (p) => p.nodes().filter((n) => n.type === "input" || n.type === "select").map((n) => n.props.value);
"""


@pytest.mark.node
def test_a_person_connects_a_bank_and_adds_its_lines_with_clicks_only(pages, home):
    home.bank.names[home.jobs.bank_of.CARD] = "<img src=x onerror=1> Visa {b}"
    got = pages.run(BANKS + """
const add = await panel("Add a bank or a card");
const banks = await panel("Your banks and files");
const out = { empty: banks.text() };
await add.press("Connect a bank (SimpleFIN)");
const box = add.nodes().find((n) => n.type === "input");
out.masked = [box.props.type, box.props.autoComplete];
await add.type("Setup token", input.token);
await add.press("Connect", { twice: true });
await until(add, () => add.has("Choose the ones for your books"));
out.kept = values(add).some((v) => String(v).includes(input.token));
out.accounts = add.dialog();
out.boxes = add.nodes().filter((n) => n.type === "input" && n.props.type === "checkbox").map((n) => n.props.checked);
out.names = values(add).filter((v) => /Visa/.test(v));
await add.press("Look it over");
out.look = add.dialog();
await add.press("Save", { twice: true });
await until(banks, () => banks.has("Confirm: add 3 lines"));
out.preview = banks.text();
await banks.press("Confirm: add 3 lines", { twice: true });
await until(banks, () => banks.has("The refresh is done"));
await until(banks, () => banks.has("1 of 6 checks used today."));
out.done = banks.text();
out.claims = sent("simplefin/claim").length;
out.refreshes = sent("jobs/refresh").map((a) => Object.keys(a.body).sort().join());
out.where = page.asked.filter((a) => JSON.stringify(a).includes(input.token)).map((a) => a.route);
answer(out);
""", home.server.base, server=True, token=home.jobs.bank_of.TOKEN)
    assert "No bank is set up yet" in got["empty"] and got["masked"] == ["password", "off"]
    assert got["claims"] == 1 and got["where"] == ["simplefin/claim"] and got["kept"] is False
    assert "Everyday Checking, First Example Bank" in got["accounts"] and got["boxes"] == [True, True, False]
    assert "On " in got["accounts"] and "you had $812.50. Right?" in got["accounts"] and "you owed $0.00" in got[
        "accounts"]
    assert got["names"] == ["img src x onerror 1 Visa b"]
    assert "Its lines" not in got["look"] and '"Everyday Checking": its lines go to the account Checking in your' in (
        got["look"])
    assert " > " not in got["look"] and "saved securely on this computer" in got["look"]  # No place in the accounts.
    assert "3 new lines, on " in got["preview"] and "3 will wait for you" in got["preview"]
    assert "Last good check: today." in got["done"] and got["refreshes"] == ["step", "preview_id,step"]
    assert home.bank.fetches == 1
    assert household.git(home.root, "log", "--format=%s").splitlines()[1] == (
        "bookbot simplefin.connect: 2 accounts (step bank)")


@pytest.mark.node
def test_a_check_goes_on_when_the_page_is_loaded_again_and_a_failure_is_said(pages, home):
    jobs = home.jobs
    web = jobs.Home(home.root, home.bank, None)
    web.connect()
    web.check()
    home.bank.add("T-60", jobs.TODAY, "-4.00", "KIOSK")
    got = pages.run(BANKS + """
// The check was started, and then the page was loaded again: the new page knows nothing of it. It finds the job by its
// session.
await kit.check("bank");
kit.forgetJob();
const banks = await panel("Your banks and files");
const out = {};
await until(banks, () => banks.has("Confirm: add 1 line"));
out.found = banks.text();
await banks.press("Not now");
await banks.settle();
out.gone = banks.has("Confirm");
answer(out);
""", home.server.base, server=True)
    assert "1 new line, on Checking" in got["found"] and got["gone"] is False
    home.bank.fails = "blocked"
    got = pages.run(BANKS + """
const banks = await panel("Your banks and files");
await banks.press("Check now: My banks");
await until(banks, () => banks.has("The last check did not work."));
const strip = await panel("Your books", "Overview");
answer({ text: banks.text(), strip: strip.text(), links: strip.nodes().filter((n) => n.type === "a")
  .map((n) => n.props.href) });
""", home.server.base, server=True)
    assert "blocked this program" in got["text"] and "Last good check: today." in got["text"]
    assert "The last check of My banks did not work." in got["strip"] and "Banks checked" not in got["strip"]
    assert got["links"] == [f"/{home.server.app.slug()}/extension/FavaDashboards/?dashboard=data_connections",
                            "/_bookbot/help"]


def add_second_bank(home) -> None:
    """A second SimpleFIN connection of the same book, with a place of its own in the keyring."""
    path = home.root / "sources.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    [step], [source] = data["steps"], data["sources"]
    text = json.dumps({"step": step, "source": source})
    more = json.loads(text.replace("bookbot-simplefin", "other-simplefin").replace("imports/bank-", "imports/other-")
                      .replace('"id": "bank"', '"id": "other"').replace('["bank"]', '["other"]')
                      .replace("My banks", "Other bank"))
    data["steps"].append(more["step"])
    data["sources"].append(more["source"])
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")
    household.git(home.root, "commit", "-qam", "a second connection")


@pytest.mark.node
@pytest.mark.parametrize("banks", [1, 2])
def test_connect_it_again_is_of_that_bank_and_the_old_problem_goes_away(pages, home, banks):
    """The bank shows no new account, so nothing is saved. It answered, so the page does not say that it refused."""
    jobs = home.jobs
    web = jobs.Home(home.root, home.bank, None)
    web.connect()
    web.check()
    if banks == 2:
        add_second_bank(home)
    home.bank.fails = "refused"
    assert web.look()["state"] == "failed" and web.row()["problems"][0]["act"] == "connect"
    home.bank.fails = ""
    got = pages.run(BANKS + """
const banks = await panel("Your banks and files");
const out = { before: banks.has("SimpleFIN refused the access") };
await banks.press("Connect it again: My banks");
await banks.type("Setup token", input.token);
await banks.press("Connect");
await until(banks, () => banks.has("It shows no account that is new") || banks.has("There is more than one"));
out.dialog = banks.dialog();
await until(banks, () => !banks.has("SimpleFIN refused the access"));
await banks.press("Close");
out.after = banks.text();
out.sent = ["simplefin/claim", "simplefin/accounts"].map((r) => sent(r).map((a) => a.body.step));
answer(out);
""", home.server.base, server=True, token=jobs.bank_of.TOKEN)
    assert got["before"] and "Your bank is connected." in got["dialog"]
    assert got["sent"] == [["bank"], ["bank"]]
    assert "The last check did not work" not in got["after"] and "Last good check: today." in got["after"]


@pytest.fixture
def zone(request):
    """This process in another time zone. "another day": one where it is not the day of UTC now. Each hour has one."""
    if not hasattr(time, "tzset"):
        pytest.skip("Windows: a process cannot change its own time zone")
    late = dt.datetime.now(dt.UTC).hour >= 11
    name = ("Pacific/Kiritimati" if late else "Etc/GMT+12") if request.param == "another day" else request.param
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", name)
        time.tzset()
        yield request.param
    time.tzset()


@pytest.mark.node
@pytest.mark.parametrize("zone", ["another day", "America/New_York", "UTC"], indirect=True)
@pytest.mark.parametrize("journey, more", [
    (test_a_person_connects_a_bank_and_adds_its_lines_with_clicks_only, {}),
    (test_a_check_goes_on_when_the_page_is_loaded_again_and_a_failure_is_said, {}),
    (test_connect_it_again_is_of_that_bank_and_the_old_problem_goes_away, {"banks": 1}),
    (test_connect_it_again_is_of_that_bank_and_the_old_problem_goes_away, {"banks": 2}),
], ids=["connect", "check", "again-1", "again-2"])
def test_a_check_of_today_is_today_in_each_time_zone(zone, pages, home, journey, more):
    """The server and the page are on one computer, so they have the same day, also in the hours when UTC has another
    one (after 19:00 in New York). The journeys say "Last good check: today."."""
    assert home.jobs.TODAY == dt.datetime.now().astimezone().date()
    if zone == "another day":
        assert home.jobs.TODAY != dt.datetime.now(dt.UTC).date()
    assert pages.run("answer(kit.today());", server=True) == home.jobs.TODAY.isoformat()
    journey(pages, home, **more)


@pytest.mark.node
def test_at_the_limit_the_button_is_off_and_says_when_it_works_again(pages, home):
    jobs = home.jobs
    jobs.Home(home.root, home.bank, None).connect()
    usage = home.root / ".ingest/simplefin/bank-usage.json"
    usage.write_text(json.dumps({"day": str(jobs.TODAY), "count": 6}), encoding="utf-8", newline="\n")
    got = pages.run(BANKS + """
const banks = await panel("Your banks and files");
answer({ text: banks.text(), off: banks.one("Check now: My banks").props.disabled });
""", home.server.base, server=True)
    assert got["off"] is True and "6 of 6 checks used today." in got["text"] and "again tomorrow" in got["text"]


@pytest.mark.node
def test_a_person_drops_a_file_and_adds_that_bank(pages, home):
    csv = home.jobs.card_csv(home.jobs.TODAY).decode()
    got = pages.run(BANKS + """
// A file of the browser. The driver reads the body of a request as JSON first.
const fileOf = (name, text) => ({ name, size: text.length, n: 0, toString() { return this.n++ ? text : "0"; } });
const add = await panel("Add a bank or a card");
const banks = await panel("Your banks and files");
const out = { refused: [] };
await add.press("Add a bank file");
const choose = async (file) => {
  add.nodes().find((n) => n.type === "input" && n.props.type === "file").props.onChange({ target: { files: [file] } });
  await add.settle();
};
for (const name of ["statement.PDF", "card.xlsx", "notes.txt", "noname", "empty.csv"]) {
  await choose(fileOf(name, name === "empty.csv" ? "" : "x"));
  out.refused.push(add.dialog());
}
out.before = sent("upload").length;
await choose(fileOf("Statement of 4111111111111111.csv", input.csv));
await until(add, () => add.has("This file has 1 line"));
await add.type("The name of the bank or card", "Corner Card");
const kind = () => add.nodes().filter((n) => n.type === "label" && textOf(n).startsWith("What kind of account"))
  .flatMap((n) => add.nodes([], n)).find((n) => n.type === "select").props.value;
out.kind = kind(); // The form of this file is the one of a card.
await add.type("What kind of account is it?", "have");
out.have = [add.has("Which account do you already have?"), add.one("Look it over").props.disabled];
await add.type("What kind of account is it?", "Liabilities:CreditCard");
await add.press("Look it over");
out.look = add.dialog();
out.saved = sent("commit").length;
await add.press("Save");
await until(banks, () => banks.has("Confirm: add 1 line"));
await banks.press("Confirm: add 1 line");
await until(banks, () => banks.has("The refresh is done"));
out.names = page.asked.filter((a) => JSON.stringify(a).includes("4111")).length;
answer(out);
""", home.server.base, server=True, csv=csv)
    assert ["PDF" in x for x in got["refused"]] == [True, False, False, False, False]
    assert all("CSV, OFX, QFX or QIF, then drop that file here" in x for x in got["refused"][:4]) and got["before"] == 0
    assert 'A new bank or card: "Corner Card"' in got["look"] and got["names"] == 0
    assert got["kind"] == "Liabilities:CreditCard" and got["have"] == [True, True]
    assert "bookbot opens a new account for it, a credit card" in got["look"] and got["saved"] == 0
    added = (home.root / f"books/personal/imports/corner-card-{home.jobs.TODAY.year}.beancount").read_text(
        encoding="utf-8")
    assert "TOY SHOP" in added and "Liabilities:CreditCard-2 " in added  # The card of before stays apart.
    subjects = household.git(home.root, "log", "--format=%s").splitlines()
    assert [s.split(":")[0].split(" ")[-1] for s in reversed(subjects)][1:2] == ["sources.add"]  # One save, one commit.
    assert not any("accounts.add" in s or "prefs.save" in s for s in subjects)
    names = yaml.safe_load((home.root / BOOK / prefs.FILE_NAME).read_text(encoding="utf-8"))["accounts"]
    assert {"account": "Liabilities:CreditCard-2", "name": "Corner Card"} in names


@pytest.mark.node
@pytest.mark.parametrize("case", ["fail", "stale"])
def test_a_new_bank_file_is_saved_as_a_whole_and_drops_nothing_of_another_tab(pages, home, case):
    """fail: a commit hook refuses the save. Then no account, no name, no bank and no file is left of it. stale: between
    the preview and Save, another tab gave Checking a name. That name stays, and the person looks again."""
    if case == "fail":
        home.jobs.refuse_commits(home.root, "bookbot sources.add")
    before, head = home.jobs.files(home.root, ".git", ".ingest"), household.git(home.root, "rev-parse", "HEAD")
    holiday = home.jobs.HOLIDAY
    got = pages.run(BANKS + """
const fileOf = (name, text) => ({ name, size: text.length, n: 0, toString() { return this.n++ ? text : "0"; } });
const add = await panel("Add a bank or a card");
const banks = await panel("Your banks and files");
await add.press("Add a bank file");
add.nodes().find((n) => n.type === "input" && n.props.type === "file").props.onChange({ target: {
  files: [fileOf("download.csv", input.csv)] } });
await until(add, () => add.has("This file has 1 line"));
await add.type("The name of the bank or card", "Corner Card");
await add.press("Look it over");
const out = { look: add.dialog() };
if (input.case === "stale") await kit.saveNow("prefs.save", { accounts: [input.holiday] });
await add.press("Save");
await until(add, () => /nothing was (saved|changed)/.test(add.dialog()));
out.said = add.dialog();
if (input.case === "stale") {
  await add.press("Save");
  await until(banks, () => banks.has("Confirm: add 1 line"));
}
out.sent = sent("preview").map((a) => a.body.action);
answer(out);
""", home.server.base, server=True, csv=home.jobs.card_csv(home.jobs.TODAY).decode(), case=case, holiday=holiday)
    assert "bookbot opens a new account for it, a credit card" in got["look"]
    names = yaml.safe_load((home.root / BOOK / prefs.FILE_NAME).read_text(encoding="utf-8")).get("accounts") or []
    accounts = (home.root / BOOK / "accounts.beancount").read_text(encoding="utf-8")
    if case == "fail":
        assert household.git(home.root, "rev-parse", "HEAD") == head and names == []
        assert "CreditCard-2" not in accounts and not (home.root / "inbox/corner-card").exists()
        assert "corner-card" not in (home.root / "sources.yaml").read_text(encoding="utf-8")
        assert home.jobs.files(home.root, ".git", ".ingest") == before
    else:
        assert "The books changed after the preview, so nothing was saved." in got["said"]
        assert names == [holiday, {"account": "Liabilities:CreditCard-2", "name": "Corner Card"}]
        assert "open Liabilities:CreditCard-2 USD" in accounts
        subjects = household.git(home.root, "log", "--format=%s", "-2").splitlines()
        assert [s.split(":")[0] for s in subjects] == ["bookbot sources.add", "bookbot prefs.save"]
    assert "accounts.add" not in got["sent"]
    assert household.git(home.root, "status", "--porcelain") == ""


@pytest.mark.node
def test_the_automatic_checks_are_off_and_a_person_turns_them_on(pages, home):
    from bookbot.pipeline import autocheck

    runs = [{"day": "2026-12-20", "at": "2026-12-20T07:00-05:00", "ok": True, "new": 3, "waits": 1, "said": [],
             "parts": [{"name": "My banks", "ok": True, "said": ""}]},
            {"day": "2026-12-21", "at": "2026-12-21T07:00-05:00", "ok": False, "new": 0, "waits": 0, "said": [],
             "parts": [{"name": "<b>bank</b>", "ok": False, "said": "SimpleFIN did not answer."}]}]
    autocheck.save(home.root / ".ingest", runs)
    got = pages.run(BANKS + """
const auto = await panel("Automatic checks");
const box = () => auto.nodes().find((n) => n.type === "input" && n.props.type === "checkbox").props.checked;
const out = { off: box(), text: auto.text() };
await auto.check("Check my banks each morning");
await until(auto, () => box());
await auto.type("At this time", "06:45");
await auto.press("Save the time");
await until(auto, () => auto.find("Save the time")[0].props.disabled);
answer({ ...out, on: box(), sent: sent("preview").map((a) => a.body.input) });
""", home.server.base, server=True)
    assert got["off"] is False and got["on"] is True
    assert "3 new lines, 1 waits for you" in got["text"] and "<b>bank</b>: SimpleFIN did not answer." in got["text"]
    assert got["sent"] == [{"automation": {"morning_check": True, "time": "07:00"}},
                           {"automation": {"morning_check": True, "time": "06:45"}}]
    text = (home.root / "books/personal/dashboard-prefs.yaml").read_text(encoding="utf-8")
    assert "morning_check: true" in text and "06:45" in text


@pytest.mark.node
def test_the_settings_page_renames_groups_and_takes_back(pages, home, monkeypatch):
    from bookbot import update

    monkeypatch.setattr(update, "releases", lambda run=None: {"99.1.0": "a" * 40})
    accounts = (home.root / "books/personal/accounts.beancount").read_bytes()
    got = pages.run(BANKS + """
const names = await panel("Names and groups", "Settings");
const changes = await panel("Recent changes", "Settings");
const health = await panel("Is everything OK?", "Settings");
const updates = await panel("Updates", "Settings");
const experts = await panel("For experts", "Settings");
const out = { off: names.one("Look it over").props.disabled };
await names.type("Name of Checking", "Our money");
await names.press("Move Savings up");
await names.type("Name of Groceries", "<b>");
await names.press("Look it over");
await names.settle();
out.bad = names.text();
await names.type("Name of Groceries", "Food at home");
await names.press("+ New group");
await names.type("Name of the group 1 (new)", "Pets & co");
await names.type("Group of Gifts", names.nodes().filter((n) => n.type === "option"
  && textOf(n) === "Pets & co")[0].props.value);
await names.press("Look it over");
await until(names, () => names.has("This will change"));
out.look = names.text();
await names.press("Save");
await until(names, () => names.has("Name of Our money"));
await kit.settings();
out.shown = kit.useStore ? names.text() : "";
await until(changes, () => changes.has("The newest change: Changed the settings of the pages."));
out.undos = changes.find("Undo").length;
await changes.press("Undo");
await until(changes, () => changes.has("This is what changes"));
await changes.press("Undo");
await until(changes, () => changes.has("Put it back"));
out.health = health.text();
await updates.press("Look for a new version");
await until(updates, () => updates.has("Version 99.1.0 is ready"));
out.updates = updates.text();
out.links = [names, changes, health, updates, experts].flatMap((p) => p.nodes().filter((n) => n.type === "a")
  .map((n) => n.props.href));
out.install = sent("jobs/update").length;
out.experts = experts.text();
answer(out);
""", home.server.base, server=True)
    assert got["off"] is True and "bookbot did not" not in got["bad"] and "This will change" not in got["bad"]
    assert "The names and the order of your accounts will change" in got["look"] and "Pets & co" in got["look"]
    assert got["undos"] == 1 and "✓" in got["health"] and got["install"] == 0
    assert "Look for a new version once a day" in got["updates"] and "sends nothing about you" in got["updates"]
    assert "Show accounting menu (experts)" in got["experts"]
    assert got["links"] == [f"/{home.server.app.slug()}/extension/FavaDashboards/?dashboard=data_connections"]
    assert (home.root / "books/personal/accounts.beancount").read_bytes() == accounts  # No account got another name.


@pytest.mark.node
def test_the_form_of_a_bank_account_makes_the_input_of_the_server(pages):
    offers = [{"ref": "a", "name": "Card", "bank": "B", "kind": "card", "wanted": True, "account": "", "balance": b,
               "problem": ""} for b in ("-80.25", "12.00", "0.00", "")]
    got = pages.run("""
const rows = input.offers.map(kit.rowOf);
const card = kit.connectInput("", rows, new Set());
const asBank = input.offers.map((o) => kit.rowOf({ ...o, kind: "checking" }));
const bank = kit.connectInput("bank", asBank, new Set());
const used = kit.connectInput("", [{ ...rows[0], account: "Assets:X" }], new Set(["Assets:X"]));
answer({ shown: rows.map((r) => r.amount), card, bank, used, names: ["<script>x</script>", "Söhne & Co. (joint)",
  "a".repeat(99)].map(kit.firstName), why: ["a.pdf", "a.CSV", "a.qfx", "a"].map((n) => kit.whyNot(n, 5) === "") });
""", offers=offers)
    assert got["shown"] == ["80.25", "-12.00", "0.00", ""]  # What is owed has no minus. Money on a card has one.
    assert [a["balance"] for a in got["card"]["accounts"]] == ["-80.25", "12.00", "0.00", ""]
    assert [a["balance"] for a in got["bank"]["accounts"]] == ["-80.25", "12.00", "0.00", ""]
    assert "step" not in got["card"] and got["bank"]["step"] == "bank"
    assert got["used"]["accounts"][0]["balance"] == ""
    assert got["names"] == ["script x /script", "Söhne & Co. (joint)", "a" * 60] and got["why"] == [
        False, True, True, False]


# The pages and their addresses


@pytest.mark.node
def test_the_tabs_and_the_moved_pages_agree_in_python_and_in_the_browser(pages, root):
    got = pages.run("""
const at = `${window.location.origin}/x/extension/FavaDashboards/`;
const moved = ["net-worth", "spending", "income-and-expenses", "overview", "review", "more-charts", ""]
  .map((d) => new URL(kit.movedAddress(`${at}?dashboard=${d}&time=2026`)).search);
window.history.pushState(null, "", "/x/extension/FavaDashboards/?dashboard=spending"); // A click on an old link.
answer({ tabs: config.dashboards.map((d) => d.name), moved, now: window.location.search, elsewhere:
  kit.movedAddress(`${window.location.origin}/x/journal/?dashboard=spending`), panels: config.dashboards
  .find((d) => d.name === "More charts").panels.map((p) => p.title), first: page.steps[0] });
""", href="http://127.0.0.1:1/x/extension/FavaDashboards/?dashboard=net-worth")
    assert got["tabs"] == [name for _, name, _ in custom.TABS] == [
        "Overview", "Money flow", "Transactions", "To sort", "Accounts", "More charts", "Data & Connections",
        "Settings"]
    chart = "?dashboard=more-charts&time=2026&chart="
    assert got["moved"][:3] == [chart + page_id for page_id, _, _ in custom.MOVED]
    assert got["moved"][3:] == [f"?dashboard={d}&time=2026" for d in ("overview", "review", "more-charts", "")]
    assert got["now"] == "?dashboard=more-charts&chart=spending" and got["elsewhere"].endswith("?dashboard=spending")
    assert {"Net worth today", "Spending at a glance", "Income, expenses and savings rate by month"} <= set(
        got["panels"])
    assert got["first"].endswith("?dashboard=more-charts&chart=net-worth")  # The address that the page was opened with.


def test_a_first_page_that_moved_still_leads_to_its_charts(root):
    """view.home may name a page of 0.6. Its address leads to its part of More charts, in the browser."""
    path = root / BOOK / prefs.FILE_NAME
    path.write_text(path.read_text(encoding="utf-8").replace("home: overview", "home: spending"), encoding="utf-8",
                    newline="\n")
    assert household.Browser(root).get("/").headers["Location"].endswith("?dashboard=spending")


def test_the_help_lists_open():
    done = subprocess.run([sys.executable, "-m", "bookbot", "--help"], capture_output=True, text=True, timeout=120,
                          check=False, encoding="utf-8", errors="replace")
    assert done.returncode == 0 and re.search(r"^ *open +Open your books in the browser", done.stdout, re.M)


@pytest.mark.parametrize("name, start", [
    ("README.md", "`bookbot init` adds eight pages to each new book:"),
    ("SECURITY.md", "- **Checks, one commit, undo.**"),
    ("docs/dashboards.md", "- **Last change** is the newest commit of your books,"),
], ids=["readme", "security", "dashboards"])
def test_each_promise_of_undo_says_what_it_does_not_take_back(name, start):
    """A new bank is in sources.yaml, which no undo changes. The paragraph (or the list item) that promises Undo says
    so itself: the same words in another part of the file do not count."""
    blocks = re.split(r"\n\s*\n|\n(?=- )", (ROOT / name).read_text(encoding="utf-8"))
    [promise] = [text for text in (" ".join(block.split()) for block in blocks) if text.startswith(start)]
    before, new_bank, exception = promise.partition("new bank connection or bank file")
    assert re.search(r"\bundo\b", before, re.I), promise
    assert new_bank, f"{name} promises Undo and does not name the exception: {promise}"
    assert "changes `sources.yaml`" in exception, promise
    assert re.search(r"\bno undo (takes back|touches)\b|\bhas no undo\b", exception, re.I), promise
    assert re.search(r"\bpreview says so before (you|the) save\b", exception), promise


# CI

NEW_ON_WINDOWS = """
    test_plan_apply test_cash_add test_import_id_addressing test_cli_json_file test_git_missing test_household_wsgi
    test_household_security test_dashboard_prefs test_dashboard_upgrade test_open test_integration_v070
    test_money_flow test_split_math test_to_sort test_simplefin_connect test_household_jobs test_autocheck test_update
    test_schedule_windows test_setup_guide
""".split()


def test_the_windows_job_runs_each_new_file():
    jobs = yaml.safe_load((ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8"))["jobs"]
    steps = [s["run"] for s in jobs["test-windows"]["steps"] if "pytest" in s.get("run", "")]
    listed = re.findall(r"tests/bookbot/(\w+)\.py", steps[0])
    assert len(steps) == 2 and set(NEW_ON_WINDOWS) <= set(listed) and len(listed) == len(set(listed))


def test_the_browser_suite_runs_by_its_script_only():
    """A plain run of the tests finds none of it, so it needs no browser and shows no skip. CI starts the script, with
    a failure when a tool is missing, and keeps the pictures. Each tool is a file with a known hash."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOOKBOT_BROWSER")}
    for what in ("tests/browser", "tests/browser/test_pages.py"):  # A file that is named says how to run it.
        got = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-rs", "-p", "no:cacheprovider",
                              what], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", check=False)
        assert got.returncode == (4 if what.endswith(".py") else 5), got.stdout
        assert "::test" not in got.stdout and "skipped" not in got.stdout.lower()
        assert ("scripts/browser_check.py" in got.stdout) is what.endswith(".py")
    jobs = yaml.safe_load((ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8"))["jobs"]
    for name in ("test", "test-macos"):
        steps = jobs[name]["steps"]
        [n] = [n for n, s in enumerate(steps) if "scripts/browser_check.py" in s.get("run", "")]
        assert "--screenshots-dir" in steps[n]["run"] and "pytest" not in steps[n]["run"]
        assert "continue-on-error" not in steps[n] and "--no-install" not in steps[n]["run"]
        assert steps[n + 1]["uses"].startswith("actions/upload-artifact@")
        assert steps[n + 1]["with"]["if-no-files-found"] == "error"
    needs = (ROOT / "scripts/browser-requirements.txt").read_text(encoding="utf-8")
    pins = re.findall(r"^([a-z][\w-]*)==(\S+) \\\n((?:    --hash=sha256:[0-9a-f]{64}(?: \\)?\n)+)", needs, re.M)
    assert {"playwright", "axe-playwright-python"} <= {name for name, _, _ in pins}
    assert len(pins) == len([line for line in needs.splitlines() if line and line[0] not in " #"])


def text_writes(tree: ast.AST):
    """(the call, its keywords) of each write_text, and of each open for writing text."""
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
        given = {k.arg: k.value for k in call.keywords}
        modes = [v.value for v in [*call.args, given.get("mode")] if isinstance(v, ast.Constant)]
        writes = [m for m in modes if isinstance(m, str) and re.fullmatch(r"(?=.*[wax+])[rwaxt+]{1,3}", m)]
        if name == "write_text" or (name in ("open", "fdopen") and writes):
            yield call, given


def test_each_new_text_file_of_the_tests_has_lf_line_ends():
    """Python writes CRLF on Windows when nobody says newline="\\n"."""
    paths = [*(TESTS / f"{name}.py" for name in (*NEW_ON_WINDOWS, "test_launch")),
             *sorted((ROOT / "tests/browser").glob("*.py")), ROOT / "scripts/browser_check.py"]
    found, wrong = 0, []
    for path in paths:
        for call, given in text_writes(ast.parse(path.read_text(encoding="utf-8"))):
            found += 1
            if ast.unparse(given.get("newline", ast.Constant(None))) != repr("\n"):
                wrong.append(f"{path.relative_to(ROOT).as_posix()}:{call.lineno}")
    assert wrong == [] and found > 100
    seen = [ast.unparse(call) for call, _ in text_writes(ast.parse(
        "p.write_text('x')\nopen(p, 'a')\nopen(p, mode='w')\np.open('x')\nopen(p)\nopen(p, 'rb')\nopen(p, 'wb')"))]
    assert seen == ["p.write_text('x')", "open(p, 'a')", "open(p, mode='w')", "p.open('x')"]


@pytest.mark.parametrize("name", ["test_money_flow.py", "test_split_math.py"])
def test_a_node_skip_of_a_new_file_is_a_failure_when_node_is_required(monkeypatch, name):
    module = load_module(name)
    monkeypatch.setenv("BOOKBOT_NO_NODE", "1")
    monkeypatch.delenv("BOOKBOT_REQUIRE_NODE", raising=False)
    with pytest.raises(pytest.skip.Exception):
        module._npx_or_skip()
    monkeypatch.setenv("BOOKBOT_REQUIRE_NODE", "1")
    with pytest.raises(pytest.fail.Exception, match="BOOKBOT_REQUIRE_NODE=1, but "):
        module._npx_or_skip()
