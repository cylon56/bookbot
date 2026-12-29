"""What holds only when the parts of 0.7.0 are together: the pages save with the real plan.apply and cash.add over HTTP,
Undo takes a save back and puts it back, the names of the preferences file agree, and CI runs what is new."""

import http.client
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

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
out.where = [q.has("On any card"), q.has("Only on this card (CreditCard)")];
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
    assert "Paid withCreditCard" in got["facts"] and "What the bank wroteCORNER SHOP" in got["facts"]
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
    """A query that is on its way while a save runs: its answer comes last, and the panel still shows the new books."""
    got = pages.run(START + """
let slow = 0;
const query = ledger.query;
const real = { ...ledger, query: async (bql) => {
  const rows = await query(bql);
  if (slow) { slow--; await new Promise((r) => setTimeout(r, 1500)); }
  return rows;
} };
kit.setAddress({ q: "corner shop" });
slow = 2; // The first questions of the panel get their answer late: it is of the books before the save.
const first = mount(panelOf("Transactions", "All transactions"), { ledger: real, variables: {} });
await new Promise((r) => setTimeout(r, 400));
const seen = await kit.preview("plan.apply", { edits: [input.edit] });
await kit.commit(seen.preview_id);
const p = await first;
await new Promise((r) => setTimeout(r, 1500));
await p.settle();
const cached = await kit.cachedQuery(real, "SELECT count(*) AS n");
answer({ rows: rows(p), same: cached === (await kit.cachedQuery(real, "SELECT count(*) AS n")) });
""", served.base, server=True, edit={**PLAN["edits"][0], "splits": [], "category": "Expenses:Groceries"})
    assert got["rows"][0][1:] == ["Corner shop", "Groceries", "-$100.00"] and got["same"]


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


# The pages and their addresses


@pytest.mark.node
def test_the_tabs_and_the_moved_pages_agree_in_python_and_in_the_browser(pages, root):
    got = pages.run("""
const at = `${window.location.origin}/x/extension/FavaDashboards/`;
const moved = ["net-worth", "spending", "income-and-expenses", "overview", "review", "more-charts", ""]
  .map((d) => new URL(kit.movedAddress(`${at}?dashboard=${d}&time=2026`)).search);
window.history.pushState(null, "", "/x/extension/FavaDashboards/?dashboard=spending"); // A click on an old link.
answer({ tabs: config.dashboards.map((d) => d.name), moved, now: window.location.search, elsewhere:
  kit.movedAddress(`${window.location.origin}/x/journal/?dashboard=spending`), panels: config.dashboards.at(-1).panels
  .map((p) => p.title), first: page.steps[0] });
""", href="http://127.0.0.1:1/x/extension/FavaDashboards/?dashboard=net-worth")
    assert got["tabs"] == [name for _, name, _ in custom.TABS] and got["tabs"][:2] == ["Overview", "Money flow"]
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


# CI

NEW_ON_WINDOWS = """
    test_plan_apply test_cash_add test_import_id_addressing test_cli_json_file test_git_missing test_household_wsgi
    test_household_security test_dashboard_prefs test_dashboard_upgrade test_open test_integration_v070
    test_money_flow test_split_math
""".split()


def test_the_windows_job_runs_each_new_file():
    jobs = yaml.safe_load((ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8"))["jobs"]
    steps = [s["run"] for s in jobs["test-windows"]["steps"] if "pytest" in s.get("run", "")]
    listed = re.findall(r"tests/bookbot/(\w+)\.py", steps[0])
    assert len(steps) == 2 and set(NEW_ON_WINDOWS) <= set(listed) and len(listed) == len(set(listed))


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
