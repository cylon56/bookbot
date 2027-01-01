"""The page To sort: every line that waits, by store, looked over one time and saved as one change. Also what the server
says about those lines (how a store was sorted before, the other side of a payment), and the strip, the wallet and the
starting balances of the other pages. Every name and amount is invented."""

import importlib.util
import json
import random
import time
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from beancount import loader
from beancount.core import data

from bookbot.dashboards import custom, prefs
from bookbot.edit import core

TESTS = Path(__file__).resolve().parent


def load_module(name: str):
    spec = importlib.util.spec_from_file_location(f"to_sort_{Path(name).stem}", TESTS / name)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


household, flow = load_module("test_household_wsgi.py"), load_module("test_money_flow.py")
BOOK, YEAR, git, files, refused = (household.BOOK, household.YEAR, household.git, household.files, household.refused)
BANK, SAVINGS, CARD, CASH = "Assets:Bank:Checking", "Assets:Bank:Savings", "Liabilities:CreditCard", "Assets:Cash"
FOOD, GIFTS, PAY = "Expenses:Groceries", "Expenses:Gifts", "Assets:Transfers:Card-Payments"
LOST, WAITS = "Expenses:Cash:Untracked", "Expenses:Uncategorized"


def entry(day: str, name: str, amount: str, account: str = WAITS, side: str = CARD, import_id: str = "",
          note: str = "") -> str:
    """An entry of one amount from side to account. One on an Uncategorized account waits."""
    flag = "!" if "Uncategorized" in account else "*"
    mark = f'  import-id: "{import_id}"\n' if import_id else ""
    return f'\n{day} {flag} "{name}" "{note}"\n{mark}  {account}  {amount} USD\n  {side}\n'


def write(root: Path, text: str, message: str = "lines") -> None:
    path = root / YEAR
    path.write_text(path.read_text(encoding="utf-8") + text, encoding="utf-8", newline="\n")
    household.commit_all(root, message)


def book(root: Path) -> list:
    entries, errors, _ = loader.load_file(str(root / BOOK / "main.beancount"))
    assert not errors, errors
    return [e for e in entries if isinstance(e, data.Transaction)]


def legs(root: Path, import_id: str) -> dict[str, str]:
    [found] = [e for e in book(root) if e.meta.get("import-id") == import_id]
    return {p.account: str(p.units.number) for p in found.postings}


def spent(root: Path) -> Decimal:
    return sum((p.units.number for e in book(root) for p in e.postings if p.account.startswith("Expenses:")),
               Decimal(0))


def balance(root: Path, account: str) -> Decimal:
    return sum((p.units.number for e in book(root) for p in e.postings if p.account == account), Decimal(0))


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "today", lambda: household.END)
    return household.make_books(tmp_path / "home")


@pytest.fixture
def empty(tmp_path, monkeypatch):
    """A household book with no entry yet."""
    monkeypatch.setattr(core, "today", lambda: household.END)
    return household.make_books(tmp_path / "home", demo=False)


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    return flow.Pages(tmp_path_factory.mktemp("pages"))


@pytest.fixture
def serve():
    servers = []

    def start(root: Path, mode: str = "household"):
        servers.append(flow.Served(root, mode))
        return servers[-1]

    yield start
    for server in servers:
        server.stop()


# What the server says about the lines


def waiting(web) -> tuple[list[dict], dict]:
    items: list[dict] = []
    stores: dict = {}
    offset = 0
    while offset is not None:
        got = web.own(f"waiting?offset={offset}")
        items += got["items"]
        stores |= got["stores"]
        offset = got["next_offset"]
    assert got["total"] == len(items)
    return items, stores


def test_only_a_store_with_three_lines_in_one_category_has_a_sure_suggestion(root):
    earlier = [("ALWAYS", FOOD, 3), ("TWICE", FOOD, 2), ("MIXED MART", FOOD, 5), ("BOTH", FOOD, 11), ("BOTH", GIFTS, 1),
               ("NOT ONLY", FOOD, 3), ("OLD PLACE", "Expenses:Old", 4)]
    text = "\n2025-01-01 open Expenses:Old USD\n2026-12-01 close Expenses:Old\n"
    text += "".join(entry(f"2026-11-{n + 1:02d}", f"{name} {n}42", "5.00", account)
                    for name, account, count in earlier for n in range(count))
    text += entry("2026-11-20", "NOT ONLY 7", "5.00", "Equity:Opening-Balances")  # Sorted, and in no category.
    text += ('\n2026-11-21 * "SPLIT" ""\n  Expenses:Groceries  5.00 USD\n  Expenses:Gifts  5.00 USD\n'
             "  Liabilities:CreditCard\n") * 3
    names = ("ALWAYS", "TWICE", "MIXED MART", "BOTH", "NOT ONLY", "OLD PLACE", "SPLIT", "NEW")
    text += "".join(entry("2026-12-10", f"{name} 99", "7.00") for name in names)
    write(root, text)
    path = root / BOOK / prefs.FILE_NAME
    path.write_text(path.read_text(encoding="utf-8").replace("mixed_stores: []", "mixed_stores: [Mixed Mart 0123]"),
                    encoding="utf-8", newline="\n")
    items, stores = waiting(household.Browser(root))
    says = {name: stores[next(i["store"] for i in items if i["payee"] == f"{name} 99")] for name in names}
    assert {name for name, s in says.items() if s["sure"]} == {"ALWAYS"}
    assert (says["ALWAYS"]["account"], says["ALWAYS"]["name"], says["ALWAYS"]["count"]) == (FOOD, "Groceries", 3)
    assert (says["BOTH"]["account"], says["BOTH"]["count"], says["BOTH"]["times"]) == (FOOD, 11, 12)
    assert says["TWICE"]["account"] == says["NOT ONLY"]["account"] == FOOD
    assert says["MIXED MART"] == {"account": "", "name": "", "count": 0, "times": 0, "sure": False, "mixed": True}
    assert says["NEW"]["account"] == says["OLD PLACE"]["account"] == "" and says["SPLIT"]["account"]


def test_the_other_side_of_a_payment_is_found_one_time(root):
    pay = "Assets:Transfers:Uncategorized"
    write(root, f"\n2025-01-01 open {pay} USD\n"
          + entry("2026-12-01", "CARD PAYMENT", "300.00", side=BANK, import_id="pay/1")
          + entry("2026-12-03", "THANK YOU", "-300.00", "Income:Uncategorized", import_id="pay/2")
          + entry("2026-12-01", "CARD PAYMENT", "200.00", side=BANK, import_id="far/1")
          + entry("2026-12-12", "THANK YOU", "-200.00", "Income:Uncategorized", import_id="far/2")
          # One payment is sorted on both sides already. The next one of the same amount has no other side.
          + entry("2026-12-01", "WEEKLY", "50.00", PAY, BANK, "met/1")
          + entry("2026-12-02", "THANK YOU", "-50.00", PAY, import_id="met/2")
          + entry("2026-12-08", "WEEKLY", "50.00", side=BANK, import_id="met/3")
          + entry("2026-12-09", "TO SAVINGS", "75.00", side=BANK, import_id="own/1")
          + entry("2026-12-09", "FROM CHECKING", "-75.00", PAY, SAVINGS, "own/2"))
    sides = {i["import_id"]: i["other_sides"] for i in waiting(household.Browser(root))[0]}
    [one] = sides["pay/1"]
    assert (one["account"], one["date"], one["waiting"], one["via"]) == (CARD, "2026-12-03", True, "")
    assert [s["account"] for s in sides["pay/2"]] == [BANK]
    assert sides["far/1"] == sides["far/2"] == sides["met/3"] == []
    [own] = sides["own/1"]
    assert (own["account"], own["waiting"], own["via"]) == (SAVINGS, False, PAY)


def test_the_accounts_of_the_household_are_the_ones_that_a_payment_can_go_to(root):
    path = root / BOOK / "accounts.beancount"
    path.write_text(path.read_text(encoding="utf-8") + "\n2025-01-01 open Assets:Broker SHARE\n"
                    "2025-01-01 open Liabilities:Old-Card USD\n2026-01-01 close Liabilities:Old-Card\n",
                    encoding="utf-8", newline="\n")
    got = household.Browser(root).own("categories")["accounts"]
    assert [(a["account"], a["kind"]) for a in got] == [(BANK, "bank"), (SAVINGS, "bank"), (CARD, "card")]


def edit(item: dict, account: str = GIFTS, **more) -> dict:
    name = {"import_id": item["import_id"]} if item["import_id"] else {"tx_id": item["tx_id"]}
    was = {"date": item["date"], "amount": item["amount"]}
    return {**name, "was": was, "waiting": True, "category": account, **more}


@pytest.mark.parametrize("imported", [True, False])
@pytest.mark.parametrize("when", ["before the preview", "after the preview"])
def test_two_tabs_that_sort_one_line(root, imported, when):
    """The second tab gets changed-since-preview, and nothing of its plan is written: not over the choice of the first
    tab, and not for its other lines."""
    write(root, entry("2026-12-10", "SHOP A", "10.00", import_id="a" if imported else "")
          + entry("2026-12-11", "SHOP B", "11.00", import_id="b" if imported else ""))
    first, second = household.Browser(root), household.Browser(root)
    a, b = (next(i for i in waiting(first)[0] if i["payee"] == name) for name in ("SHOP A", "SHOP B"))
    plan = {"edits": [edit(a, FOOD), edit(b, FOOD)]}
    seen = second.preview("plan.apply", **plan) if when == "after the preview" else None
    first.do("plan.apply", edits=[edit(a)])
    head, before = git(root, "rev-parse", "HEAD"), files(root, ".git", ".ingest")
    answer = second.commit(seen["preview_id"]) if seen else second.post("preview", {"action": "plan.apply",
                                                                                     "input": plan})
    got = refused(answer, 409, "changed-since-preview")
    if not seen:  # With no import_id, the second line has another tx_id too: the first tab moved it in its file.
        assert [(r["row"], r["code"]) for r in got["rows"]] == [(f"edit {n}", "changed-since-preview")
                                                                for n in ((1,) if imported else (1, 2))]
    assert git(root, "rev-parse", "HEAD") == head and files(root, ".git", ".ingest") == before
    left = [i for i in waiting(second)[0] if i["payee"].startswith("SHOP")]
    assert [i["payee"] for i in left] == ["SHOP B"]
    assert second.do("plan.apply", edits=[edit(left[0], FOOD)])["written"]
    assert {e.payee: e.postings[0].account for e in book(root) if (e.payee or "").startswith("SHOP")} == {
        "SHOP A": GIFTS, "SHOP B": FOOD}


# 700 lines


def many(count: int, stores: int = 60) -> str:
    """Waiting lines of some stores, "STORE A" to "STORE Z" and then "STORE AX", each with a number of its own."""
    names = [f"STORE {chr(65 + n % 26)}{'X' * (n // 26)}" for n in range(stores)]
    return "".join(entry(f"2026-{1 + n % 11:02d}-{1 + n % 28:02d}", f"{names[n % stores]} {n:04d}",
                         f"{5 + n % 90}.{n % 100:02d}", import_id=f"csv:many/{n}") for n in range(count))


def test_two_hundred_of_seven_hundred_lines_in_one_save(root, record_property, capsys):
    """Every line can be reached, 200 of them are one commit, one Undo takes it back, and both steps end in good
    time."""
    write(root, many(700))
    web = household.Browser(root)
    items, stores = waiting(web)
    mine = [i for i in items if i["import_id"]]
    assert len(mine) == len({i["import_id"] for i in mine}) == 700 and len(items) == 705
    assert {i["store"] for i in mine} <= set(stores)
    rows = [edit(i, (FOOD, GIFTS, "Expenses:Dining")[n % 3]) for n, i in enumerate(mine[:201])]
    before, head = files(root / "books"), git(root, "rev-parse", "HEAD").strip()
    got = refused(web.post("preview", {"action": "plan.apply", "input": {"edits": rows}}), 403, "not-allowed")
    assert "nothing was changed" in got["error"] and files(root / "books") == before
    start = time.perf_counter()
    seen = web.preview("plan.apply", edits=rows[:200])
    middle = time.perf_counter()
    answer = web.commit(seen["preview_id"])
    end = time.perf_counter()
    assert answer.status_code == 200 and len(seen["sentences"]) == 200
    record_property("preview_seconds", round(middle - start, 2))
    record_property("save_seconds", round(end - middle, 2))
    with capsys.disabled():
        print(f"\n700 waiting lines, 200 sorted: preview {middle - start:.2f} s, save {end - middle:.2f} s")
    assert middle - start < 60 and end - middle < 120
    assert git(root, "rev-list", "--count", f"{head}..HEAD").strip() == "1"
    assert len(waiting(web)[0]) == 505 and sum(core.waiting(e) for e in book(root)) == 505
    web.do("changes.undo", expect=answer.get_json()["commit"])
    assert files(root / "books") == before and len(waiting(web)[0]) == 705


# The page, against the real server

START = """
const ledger = { ...(await ledgerNow(input.time)) };
const at = (name, title) => mount(panelOf(name, title), { ledger, variables: {} });
const toSort = () => at("To sort", "The lines that wait for you");
const sent = (route) => page.asked.filter((a) => a.route === route);
const raw = async (route, body) => { // Another tab: it does not tell this page what it saves.
  const { csrf } = await fetch("/_bookbot/session").then((r) => r.json());
  return fetch(`/_bookbot/${route}`, { method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "X-Bookbot-CSRF": csrf } }).then((r) => r.json());
};
const elsewhere = async (action, given) => {
  const seen = await raw("preview", { action, input: given });
  return raw("commit", { preview_id: seen.preview_id });
};
// The part of the page about one store (a section), or about one line of it (a group of fields).
const part = (p, name, type = "section") => ({
  node: () => {
    const found = p.nodes().find((n) => n.type === type && n.props["aria-label"] === name);
    if (!found) throw new Error(`no ${name} on the page: ${p.text().slice(0, 1500)}`);
    return found;
  },
  text() { return textOf(this.node()); },
  has(words) { return this.text().includes(words); },
  async press(words, nth = 0) {
    const found = p.nodes([], this.node()).filter((n) => n.props?.onClick && textOf(n) === words)[nth];
    if (!found) throw new Error(`no ${words} in ${this.text()}`);
    found.props.onClick({ preventDefault() {}, stopPropagation() {} });
    await p.settle();
  },
  async pick(words, nth = 0) { // Open the picker, and take the category with this name.
    const found = p.nodes([], this.node()).filter((n) => n.type === "button" && "aria-expanded" in n.props
      && n.props["aria-labelledby"])[nth];
    found.props.onClick();
    await p.settle();
    await p.press(words, { types: ["div"] });
  },
  async type(label, value) {
    const box = p.nodes([], this.node()).filter((n) => n.type === "label" && textOf(n.children[0]) === label).pop();
    if (!box) throw new Error(`no field ${label} in ${this.text()}`);
    p.nodes([], box).find((n) => ["input", "select"].includes(n.type)).props.onChange({ target: { value } });
    await p.settle();
  },
});
const names = (p) => p.nodes().filter((n) => n.type === "h3").map(textOf);
const ready = (p) => textOf(p.one(/ready — Look them over$/));
const lines = (p) => p.nodes().filter((n) => n.type === "li").map(textOf);
"""

SHOPS = "".join(entry(f"2026-11-0{n}", f"CORNER SHOP 00{n}", "10.00", FOOD, import_id=f"old/{n}") for n in (1, 2, 3))
SHOPS += (entry("2026-12-14", "CORNER SHOP 0014", "10.00", import_id="shop/1")
          + entry("2026-12-15", "CORNER SHOP 0015", "20.01", import_id="shop/2")
          + entry("2026-12-15", "HARDWARE 7", "9.99", import_id="tools/1"))


@pytest.mark.node
def test_accept_look_over_save_and_undo(pages, serve, root):
    """The suggestions fill in the choices and save nothing. A skipped line stays. A choice survives another tab, and
    the browser asks before a reload. One save is one commit, whatever is pressed twice, and one Undo takes it back."""
    write(root, SHOPS)
    before, head = files(root / "books"), git(root, "rev-parse", "HEAD").strip()
    served = serve(root)
    got = pages.run(START + """
const heard = [];
const [add, off] = [window.addEventListener, window.removeEventListener];
window.addEventListener = (name, f) => {
  if (name === "beforeunload") heard.push(f);
  add(name, f);
};
window.removeEventListener = (name, f) => {
  if (name === "beforeunload") heard.splice(heard.indexOf(f), 1);
  off(name, f);
};
const p = await toSort();
const shop = part(p, "CORNER SHOP 0015");
const out = { names: names(p), shop: shop.text(), none: p.one(/ready —/).props.disabled, asks: [heard.length] };
await p.press("Accept these suggestions");
out.accepted = [ready(p), sent("preview").length, p.find("Accept these suggestions").length];
await part(p, "HARDWARE 7").press("Skip");
await part(p, "BLUEFINCH ONLINE").pick("Gifts");
out.skipped = [ready(p), names(p).includes("HARDWARE 7"), p.has("Skipped for now: 1 line. They stay waiting.")];
out.asks.push(heard.length);
let stopped = 0;
heard.forEach((f) => f({ preventDefault: () => { stopped++; } }));
out.stopped = stopped;
p.leave(); // Another tab of the pages, and back.
const other = await at("Overview", "At a glance");
other.leave();
const q = await toSort();
out.back = [ready(q), q.has("Skipped for now: 1 line.")];
await q.press(/ready —/);
out.title = q.title();
out.preview = lines(q);
await q.press("Save", { twice: true });
out.commits = sent("commit").length;
out.after = [names(q), ready(q), q.dialog(), q.has("Saved 3 lines."), q.has("in the meantime")];
out.asks.push(heard.length);
await q.press("Undo");
out.undone = names(q);
answer(out);
""", served.base, server=True)
    assert got["names"][0] == "CORNER SHOP 0015"  # The store with the most lines, then the largest amounts.
    assert "2 lines, -$30.01" in got["shop"] and "Use Groceries3 of 3 times" in got["shop"] and got["none"]
    assert got["accepted"] == ["2 ready — Look them over", 0, 0]
    assert got["skipped"] == ["3 ready — Look them over", False, True]
    assert got["asks"] == [0, 1, 0] and got["stopped"] == 1 and got["back"] == ["3 ready — Look them over", True]
    assert got["title"] == "Look them over" and len(got["preview"]) >= 3
    assert any("CORNER SHOP 0014, $10.00, Dec 14: goes to Groceries." in s for s in got["preview"])
    shown, footer, dialog, saved, meantime = got["after"]
    assert got["commits"] == 1 and dialog == "" and saved and not meantime and footer == "0 ready — Look them over"
    assert "CORNER SHOP 0015" not in shown and "BLUEFINCH ONLINE" not in shown
    assert set(got["undone"]) == set(got["names"]) - {"HARDWARE 7"}  # A skipped line is still skipped.
    assert files(root / "books") == before and git(root, "rev-list", "--count", f"{head}..HEAD").strip() == "2"


@pytest.mark.node
def test_a_store_of_mixed_things_is_never_filled_in(pages, serve, root):
    path = root / BOOK / prefs.FILE_NAME
    path.write_text(path.read_text(encoding="utf-8").replace("mixed_stores: []", "mixed_stores: [CORNER SHOP]"),
                    encoding="utf-8", newline="\n")
    write(root, SHOPS)
    got = pages.run(START + """
const p = await toSort();
answer([p.find("Accept these suggestions").length, p.has("Use Groceries"), part(p, "CORNER SHOP 0015").text()]);
""", serve(root).base, server=True)
    assert got[:2] == [0, False] and "sells many kinds of things" in got[2]


@pytest.mark.node
@pytest.mark.parametrize("when", ["before the preview", "after the preview"])
def test_a_line_that_another_tab_sorted_leaves_the_other_choices(pages, serve, root, when):
    write(root, SHOPS)
    first = {"edits": [{"import_id": "shop/1", "was": {"date": "2026-12-14", "amount": "-10.00"}, "waiting": True,
                        "category": GIFTS}]}
    got = pages.run(START + """
const p = await toSort();
await p.press("Accept these suggestions");
await part(p, "HARDWARE 7").pick("Home supplies");
const out = { ready: ready(p) };
if (input.after) await p.press(/ready —/);
await elsewhere("plan.apply", input.first);
if (input.after) await p.press("Save");
else await p.press(/ready —/);
await p.settle();
out.said = p.dialog();
out.preview = lines(p);
out.left = ready(p);
await p.press("Save");
out.after = [names(p), p.dialog(), p.has("Saved 2 lines.")];
out.alerts = p.has("Something went wrong");
answer(out);
""", serve(root).base, server=True, first=first, after=when == "after the preview")
    assert got["ready"] == "3 ready — Look them over" and got["left"] == "2 ready — Look them over"
    assert "Something changed in your books in the meantime, so nothing was saved yet." in got["said"]
    assert "1 line does not wait any more" in got["said"] and "Your other choices are still here." in got["said"]
    said = " ".join(got["preview"])
    assert "CORNER SHOP 0015" in said and "HARDWARE 7" in said and "CORNER SHOP 0014" not in said
    assert got["after"][1:] == ["", True] and not got["alerts"]
    assert legs(root, "shop/1") == {GIFTS: "10.00", CARD: "-10.00"}  # As the other tab sorted it.
    assert FOOD in legs(root, "shop/2") and "Expenses:Home-Supplies" in legs(root, "tools/1")


NOT_CASH = {
    "one line": entry("2026-12-10", "ATM WITHDRAWAL FEE", "3.50", side=BANK, import_id="fee/1"),
    # A store with a withdrawal and a line that is none: the picker is there at once.
    "a store": entry("2026-12-10", "ATM NORTH 1", "3.50", side=BANK, import_id="fee/1")
    + entry("2026-12-11", "ATM NORTH 2", "-9.00", "Income:Uncategorized", BANK, "fee/2")}


@pytest.mark.node
@pytest.mark.parametrize("what", NOT_CASH)
def test_a_choice_for_a_line_that_was_not_cash_is_not_lost_unseen(pages, serve, root, what):
    """The browser asks before a reload, and the page says so when another tab sorted the line."""
    write(root, NOT_CASH[what])
    first = {"edits": [{"import_id": "fee/1", "was": {"date": "2026-12-10", "amount": "-3.50"}, "waiting": True,
                        "category": GIFTS}]}
    got = pages.run(START + """
const heard = new Set();
const [add, off] = [window.addEventListener, window.removeEventListener];
window.addEventListener = (name, f) => { if (name === "beforeunload") heard.add(f); add(name, f); };
window.removeEventListener = (name, f) => { if (name === "beforeunload") heard.delete(f); off(name, f); };
const p = await toSort();
const fee = part(p, input.name);
const out = { asks: [] };
if (input.alone) await fee.press("This was not cash");
out.asks.push(heard.size); // Nothing is chosen yet.
await fee.pick("Housing");
out.ready = ready(p);
out.asks.push(heard.size);
out.early = p.has("not wait any more");
await elsewhere("plan.apply", input.first);
kit.saved();
await p.settle();
out.left = ready(p);
out.gone = p.has("1 line does not wait any more");
out.asks.push(heard.size);
answer(out);
""", serve(root).base, server=True, first=first, alone=what == "one line",
                    name="ATM WITHDRAWAL FEE" if what == "one line" else "ATM NORTH 2")
    left = 0 if what == "one line" else 1
    assert got["ready"] == f"{left + 1} ready — Look them over" and got["left"] == f"{left} ready — Look them over"
    assert got["asks"] == [0, 1, left] and not got["early"] and got["gone"]
    assert GIFTS in legs(root, "fee/1")  # As the other tab sorted it.


@pytest.mark.node
def test_every_skipped_line_can_be_reached(pages, serve, root):
    write(root, many(30, stores=1))
    got = pages.run(START + """
const p = await toSort();
await part(p, names(p)[0]).press("Skip");
const skipped = part(p, "Skipped");
const rows = () => p.nodes([], skipped.node()).filter((n) => n.type === "li").length;
const out = { said: skipped.has("Skipped for now: 30 lines."), rows: [rows()], of: skipped.has("25 of 30") };
if (skipped.has("Show more")) await skipped.press("Show more");
out.rows.push(rows());
out.more = skipped.has("Show more");
await skipped.press("Bring back", rows() - 1);
out.left = skipped.has("Skipped for now: 29 lines.");
answer(out);
""", serve(root).base, server=True)
    assert got == {"said": True, "rows": [25, 30], "of": True, "more": False, "left": True}


@pytest.mark.node
def test_more_than_two_hundred_lines_are_saved_in_parts(pages, serve, root):
    """?time= takes no line away. The first 200 are saved, the page says so, and the rest stays ready."""
    write(root, many(230, stores=1) + entry("2025-12-30", "LAST YEAR", "5.00", import_id="old"))
    got = pages.run(START + """
const cards = await at("To sort", "Waiting for you");
const p = await toSort();
const name = names(p)[0];
cards.leave();
const out = { cards: cards.text(), name, count: part(p, name).text().slice(0, 60) };
out.old = names(p).includes("LAST YEAR");
await part(p, name).pick("Groceries");
out.ready = [ready(p), p.has("One save takes 200. The rest stays ready.")];
await part(p, name).press("Show the 230 lines");
const shown = () => p.nodes().filter((n) => n.type === "button" && n.props["data-opener"]?.startsWith("line ")).length;
out.shown = [shown()];
while (p.find("Show more").length) await p.press("Show more");
out.shown.push(shown());
await p.press(/ready —/);
out.said = p.dialog();
out.rows = sent("preview").pop().body.input.edits.length;
await p.press("Save");
out.after = [ready(p), p.has("Saved 200 lines. 30 more are ready."), part(p, names(p)[0]).has("30 lines")];
await p.press(/ready —/);
await p.press("Save");
out.last = ready(p);
out.commits = sent("commit").length;
answer(out);
""", serve(root).base, server=True, time="2026-12")
    assert "Lines to sort236" in got["cards"] and got["old"] and "230 lines" in got["count"]
    assert got["ready"] == ["230 ready — Look them over", True] and got["shown"] == [31, 236]
    assert "These are the first 200, and the other 30 stay ready." in got["said"] and got["rows"] == 200
    assert got["after"] == ["30 ready — Look them over", True, True] and got["commits"] == 2
    assert got["last"] == "0 ready — Look them over"
    assert git(root, "log", "--format=%s", "-2").splitlines() == ["bookbot plan.apply: changed 30 entries",
                                                                  "bookbot plan.apply: changed 200 entries"]


@pytest.mark.node
def test_a_payment_to_my_card_and_between_my_own_accounts(pages, serve, root):
    write(root, entry("2026-12-10", "CARD PAYMENT", "300.00", side=BANK, import_id="pay/1")
          + entry("2026-12-12", "THANK YOU", "-300.00", "Income:Uncategorized", import_id="pay/2")
          + entry("2026-12-11", "TO SAVINGS", "50.00", side=BANK, import_id="own/1"))
    got = pages.run(START + """
const p = await toSort();
const [pay, thanks, own] = ["CARD PAYMENT", "THANK YOU", "TO SAVINGS"].map((n) => part(p, n));
const options = (x) => p.nodes([], x.node()).filter((n) => n.type === "option").map(textOf);
await pay.press("Payment to my card");
await thanks.press("Payment to my card");
await own.press("Between my own accounts");
const out = { pay: [pay.text(), options(pay)], thanks: [options(thanks), ready(p)], own: [own.text(), options(own)] };
await thanks.type("Which account paid it?", input.bank);
await p.press(/ready —/);
out.preview = lines(p);
await p.press("Save");
const cards = await at("Accounts", "Cash and cards today");
out.way = cards.text();
answer(out);
""", serve(root).base, server=True, bank=BANK)
    assert "The other side is there: Credit card, Dec 12, 2026. It waits too" in got["pay"][0]
    assert got["pay"][1] == ["Choose an account", "Credit card"]
    assert got["thanks"][0] == ["Choose an account", "Checking", "Savings"]
    assert got["thanks"][1] == "2 ready — Look them over"  # Two accounts could have paid it: the person says which.
    assert "The other side is not there: Savings has no line of $50.00 near that day." in got["own"][0]
    assert got["own"][1] == ["Choose an account", "Savings"]
    assert any("1 payment between your accounts has no other side yet" in s for s in got["preview"])
    assert legs(root, "pay/1") == {PAY: "300.00", BANK: "-300.00"} and balance(root, PAY) == 0
    assert legs(root, "own/1") == {"Assets:Transfers:Own-Accounts": "50.00", BANK: "-50.00"}
    assert "On its way$50" in got["way"]


@pytest.mark.node
def test_each_line_has_only_the_buttons_that_make_sense_for_it(pages, serve, root):
    """Money that came in at a bank pays no card. The question about cash stands alone, with Skip, until the person says
    that it was not cash. And the way from the list of the waiting lines leads to the page where they are sorted."""
    write(root, entry("2026-12-10", "DEPOSIT", "-120.00", "Income:Uncategorized", BANK, "in/1")
          + entry("2026-12-11", "CARD PAYMENT", "50.00", side=BANK, import_id="out/1")
          + entry("2026-12-12", "ATM NORTH", "40.00", side=BANK, import_id="atm/1"))
    got = pages.run(START + """
const p = await toSort();
const words = ["Split", "Skip", "Payment to my card", "Between my own accounts"];
const buttons = (name) => { const node = part(p, name).node();
  return p.nodes([], node).filter((n) => n.type === "button").map(textOf).filter((t) => words.includes(t)); };
const out = { into: buttons("DEPOSIT"), pays: buttons("CARD PAYMENT"), cash: buttons("ATM NORTH") };
await part(p, "ATM NORTH").press("This was not cash");
out.notCash = buttons("ATM NORTH");
await part(p, "ATM NORTH").press("Payment to my card");
out.moved = buttons("ATM NORTH");
const glance = await at("Overview", "At a glance");
await glance.press(/^Waits for you/);
await p.settle(); // The first panel of the page has the dialog.
out.ways = p.nodes().filter((n) => n.type === "a" && /bb-main/.test(n.props.className))
  .map((n) => [textOf(n), n.props.href.split("?")[1]]);
answer(out);
""", serve(root).base, server=True)
    every = ["Split", "Skip", "Payment to my card", "Between my own accounts"]
    assert got["into"] == ["Split", "Skip", "Between my own accounts"] and got["pays"] == every
    assert got["cash"] == ["Skip"] and got["notCash"] == every and got["moved"] == every
    assert got["ways"] == [["Sort them on To sort", "dashboard=to-sort"]]


@pytest.mark.node
def test_a_line_of_a_closed_card_can_be_a_payment_too(pages, serve, root):
    """The line is on an account that is closed today. The other account is always one that is open."""
    old = "Liabilities:Old-Card"
    write(root, f"\n2025-01-01 open {old} USD\n2026-11-30 close {old}\n"
          + entry("2026-10-01", "OLD SHOP", "25.00", side=old, import_id="old/1")
          + entry("2026-10-05", "THANK YOU", "-25.00", "Income:Uncategorized", old, "old/2")
          + entry("2026-10-04", "CARD PAYMENT", "25.00", side=BANK, import_id="pay")
          + entry("2026-10-06", "FROM THE WALLET", "2.00", side=CASH, import_id="cash"))
    got = pages.run(START + """
const p = await toSort();
const [shop, thanks, pay, coins] = ["OLD SHOP", "THANK YOU", "CARD PAYMENT", "FROM THE WALLET"].map((n) => part(p, n));
const ways = (x) => ["Payment to my card", "Between my own accounts"].filter((words) => x.has(words));
const out = { ways: [shop, thanks, pay, coins].map((x) => ways(x).length), options: [] };
if (out.ways[0]) {
  const options = (x) => p.nodes([], x.node()).filter((n) => n.type === "option").map(textOf).slice(1);
  await shop.press("Between my own accounts");
  await pay.press("Payment to my card");
  await thanks.press("Payment to my card");
  out.options = [shop, pay, thanks].map(options);
  await shop.press("Clear");
  await pay.press("Clear");
  await thanks.type("Which account paid it?", input.bank);
  out.side = thanks.has("The other side is there: Checking, Oct 4, 2026.");
  await p.press(/ready —/);
  await p.press("Save");
}
answer(out);
""", serve(root).base, server=True, bank=BANK)
    assert got["ways"] == [2, 2, 2, 0]  # Cash is at no bank, so it pays no card.
    assert got["options"] == [["Credit card"], ["Credit card"], ["Checking", "Savings"]] and got["side"]
    assert legs(root, "old/2") == {PAY: "-25.00", old: "25.00"}


@pytest.mark.node
def test_the_three_answers_about_cash_from_the_bank(pages, serve, root):
    """In my wallet, spent on one thing, and "I don't remember", which is shown as "Cash, not tracked"."""
    write(root, "".join(entry(f"2026-12-0{n}", f"ATM {name}", "40.00", side=BANK, import_id=f"atm/{n}")
                        for n, name in ((1, "NORTH"), (2, "SOUTH"), (3, "WEST"), (4, "WITHDRAWAL FEE"))))
    got = pages.run(START + """
const p = await toSort();
const out = { asks: part(p, "ATM NORTH").text(), ready: [] };
await part(p, "ATM NORTH").press("In my wallet");
await part(p, "ATM SOUTH").press("Spent on one thing");
out.ready.push(ready(p));
await part(p, "ATM SOUTH").pick("Gifts");
await part(p, "ATM WEST").press("I don’t remember");
await part(p, "ATM WITHDRAWAL FEE").press("This was not cash");
await part(p, "ATM WITHDRAWAL FEE").pick("Housing");
out.ready.push(ready(p));
await p.press(/ready —/);
out.preview = lines(p);
await p.press("Save");
const settings = await kit.settings();
out.name = settings.name("Expenses:Cash:Untracked");
answer(out);
""", serve(root).base, server=True)
    assert "What happened to this cash?In my walletSpent on one thingI don’t remember" in got["asks"]
    assert got["ready"] == ["1 ready — Look them over", "4 ready — Look them over"]
    assert "ATM NORTH, $40.00, Dec 1: goes into your wallet (Cash)." in got["preview"]
    assert any(s.startswith("ATM WEST, $40.00, Dec 3: goes to Cash, not tracked.") for s in got["preview"])
    assert got["name"] == "Cash, not tracked"
    assert [next(iter(set(legs(root, f"atm/{n}")) - {BANK})) for n in range(1, 5)] == [
        CASH, GIFTS, LOST, "Expenses:Housing"]
    marks = [next(e.meta.get(core.CASH_SETTLED) for e in book(root) if e.meta.get("import-id") == f"atm/{n}")
             for n in range(1, 5)]
    assert marks == ["wallet", "spent", "untracked", None]


@pytest.mark.node
def test_a_split_of_one_line_and_of_all_lines_of_a_store(pages, serve, root):
    write(root, "".join(entry(f"2026-12-0{n}", f"BIG STORE {n}", amount, import_id=f"big/{n}")
                        for n, amount in ((1, "10.00"), (2, "0.05"), (3, "33.33")))
          + entry("2026-12-09", "ONE STORE 1", "12.00", import_id="one"))
    got = pages.run(START + """
const p = await toSort();
const one = part(p, "ONE STORE 1");
await one.press("Split");
await one.pick("Groceries");
await one.pick("+ New category", 1).catch(() => {});
await p.press("+ New category");
await p.type("Name of the new category", "Pet food");
await p.press("Use this name");
await one.type("Amount of part 1", "7.50");
const big = part(p, "BIG STORE 3");
await big.press("Split");
await big.type("Percent of part 1", "33.33");
await big.pick("Groceries");
const out = { half: ready(p), left: big.text() };
await big.pick("Gifts", 1);
out.ready = ready(p);
await p.press(/ready —/);
out.preview = lines(p);
await p.press("Save");
out.commits = sent("commit").length;
out.kept = page.storage.getItem("bookbot-split-categories");
answer(out);
""", serve(root).base, server=True)
    assert got["half"] == "1 ready — Look them over" and got["ready"] == "4 ready — Look them over"
    assert "Split each of the 3 lines the same way" in got["left"] and "What's left: 0%" in got["left"]
    assert got["preview"][0] == "Make a new category: Pet Food." and got["commits"] == 1
    assert legs(root, "one") == {FOOD: "7.50", "Expenses:Pet-Food": "4.50", CARD: "-12.00"}
    assert legs(root, "big/1") == {FOOD: "3.33", GIFTS: "6.67", CARD: "-10.00"}
    assert legs(root, "big/2") == {FOOD: "0.02", GIFTS: "0.03", CARD: "-0.05"}
    assert legs(root, "big/3") == {FOOD: "11.11", GIFTS: "22.22", CARD: "-33.33"}
    assert json.loads(got["kept"])["big store"] == [FOOD, GIFTS]


@pytest.mark.node
def test_a_line_that_cannot_change_has_a_reason_and_a_bad_one_can_be_left_out(pages, serve, root):
    """An unusual line does not stop the others: it has no field, or the dialog names it and leaves it out."""
    twin = entry("2026-12-09", "TWIN", "5.00", import_id="same")
    write(root, twin + twin.replace("12-09", "12-10").replace(WAITS, FOOD).replace(" ! ", " * ") + SHOPS + """
2026-12-13 ! "BOTH WAYS" ""
  Expenses:Uncategorized   5.00 USD
  Income:Uncategorized    -1.00 USD
  Liabilities:CreditCard

2026-12-13 ! "TWO PARTS" ""
  import-id: "parts"
  Expenses:Uncategorized   5.00 USD
  Expenses:Uncategorized   1.00 USD
  Liabilities:CreditCard
""")
    got = pages.run(START + """
const p = await toSort();
const out = { both: part(p, "BOTH WAYS").text() };
await part(p, "TWIN").pick("Gifts");
await part(p, "TWO PARTS").pick("Gifts");
await p.press("Accept these suggestions");
await p.press(/ready —/);
out.said = p.dialog();
await p.press("Leave these out");
out.preview = lines(p);
await p.press("Save");
out.after = [names(p), ready(p), p.dialog()];
answer(out);
""", serve(root).base, server=True)
    assert "This one can’t be changed here. Its parts go both ways" in got["both"] and "Skip" not in got["both"]
    assert "bookbot cannot save all of these, so it saved nothing:TWIN, Dec 9, 2026: " in got["said"]
    assert len([s for s in got["preview"] if "goes to" in s]) == 3
    assert "TWIN" in got["after"][0] and "TWO PARTS" not in got["after"][0] and got["after"][2] == ""
    assert legs(root, "parts") == {GIFTS: "6.00", CARD: "-6.00"}


SHARES = """
const rows = (parts) => parts.map((n, i) => ({ category: `c${i}`, cents: n }));
answer(input.cases.map(([cents, parts]) => sorting.shareOf(cents, rows(parts)).map((p) => p.cents)));
"""


@pytest.mark.node
def test_the_shares_of_a_line_add_up_to_the_cent(tmp_path):
    numbers = random.Random(4)
    cases = [(1, [5000, 5000]), (100, [3333, 3333, 3334]), (999999999, [1, 9999]), (99999999999999, [3333, 6667])]
    for _ in range(300):
        cuts = sorted(numbers.sample(range(1, 10000), numbers.randint(1, 9)))
        cases.append((numbers.randint(1, 10 ** numbers.randint(1, 14)),
                      [b - a for a, b in zip([0, *cuts], [*cuts, 10000], strict=True)]))
    entry_text = flow.ENTRY
    flow.ENTRY = entry_text + 'export * as sorting from "SRC/pages/to-sort";\n'
    try:
        pages = flow.Pages(tmp_path)
    finally:
        flow.ENTRY = entry_text
    got = pages.run("const { sorting } = page.all;\n" + SHARES, cases=cases)
    for (cents, parts), out in zip(cases, got, strict=True):
        assert sum(out) == cents and all(n > 0 for n in out), (cents, parts, out)
        if len(out) == len(parts):
            assert all(abs(Decimal(n) - Decimal(cents) * p / 10000) < 1 for n, p in zip(out, parts, strict=True))


@pytest.mark.node
@pytest.mark.parametrize("mode", ["read-only", "plain"])
def test_the_lines_show_and_nothing_can_be_pressed_when_nothing_can_be_saved(pages, serve, root, mode):
    write(root, SHOPS)
    served = serve(root, "read-only" if mode == "read-only" else "household")
    got = pages.run(START + """
const p = await toSort();
const cards = await at("To sort", "Waiting for you");
const strip = await at("To sort", "Your books");
const wallet = await at("Accounts", "Your wallet");
answer({ text: p.text(), cards: cards.text(), strip: strip.text(), wallet: wallet.text(),
         buttons: [p, strip, wallet].flatMap((x) => x.find(/./).map(textOf)) });
""", served.base, server=mode == "read-only")
    assert "CORNER SHOP 0014" in got["text"] or "CORNER SHOP 0015" in got["text"]
    assert "open your books with the command bookbot open" in got["text"] and "Lines to sort8" in got["cards"]
    assert not {"Skip", "Split", "Accept these suggestions", "+ Add cash", "Undo", "Fix"} & set(got["buttons"])
    assert not any("ready" in b for b in got["buttons"]) and "Cash in your wallet" in got["wallet"]
    if mode == "read-only":
        assert got["strip"].endswith("Banks not checked yet.") and "Last change" not in got["strip"]


# The strip at the top of each tab


def test_every_tab_begins_with_the_same_strip():
    code = (Path(custom.__file__).parents[1] / "starter/dashboards/src/pages/index.tsx").read_text(encoding="utf-8")
    assert "pages.map((page) => ({ ...page, panels: [topStrip, ...page.panels] }))" in code


AGES = """
const day = (n) => { const d = new Date(); d.setDate(d.getDate() - n);
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((x) => String(x).padStart(2, "0")).join("-"); };
const bank = (name, n) => ({ name, last_refresh: n === null ? "" : day(n) });
answer([[], [bank("A", null)], [bank("A", 0)], [bank("A", 1), bank("B", 1)], [bank("A", 0), bank("B", 12)],
        [bank("A", 3), bank("B", null)]].map(kit.bankWords));
"""


@pytest.mark.node
def test_the_age_of_the_last_good_check_in_words(pages):
    assert pages.run(AGES) == [
        "No bank is set up yet.", "Banks not checked yet.", "Banks checked today.", "Banks checked yesterday.",
        "Banks checked today. B: 12 days ago.", "Banks checked 3 days ago. B: not checked yet."]


@pytest.mark.node
def test_undo_in_the_strip_names_the_newest_change(pages, serve, root):
    """One that these pages made goes back with one press. For another one a dialog says first what goes back."""
    write(root, entry("2026-12-16", "FROM A FILE", "8.00", GIFTS), "Add the imports of the refresh")
    before = files(root / "books")
    got = pages.run(START + """
const p = await at("Money flow", "Your books");
const out = { other: p.text() };
await p.press("Undo");
out.asks = p.dialog();
await p.press("Leave it");
out.left = [p.dialog(), sent("commit").length];
await kit.saveNow("cash.add", { counted: "25.00", date: "2026-12-17" });
await p.settle();
out.mine = p.text();
await p.press("Undo", { twice: true });
out.undone = [p.text(), sent("commit").length, p.dialog()];
await p.press("Put it back");
out.again = p.text();
await elsewhere("cash.add", { counted: "24.00", date: "2026-12-17" });
await p.press("Undo"); // The change that it names is not the newest one any more.
out.late = p.text();
answer(out);
""", serve(root).base, server=True)
    assert "Last change, not made on these pages: Added new lines from a bank or a file, " in got["other"]
    assert "This change was not made on these pages: Added new lines" in got["asks"]
    assert "Goes away: FROM A FILE, Dec 16, 2026: $8.00 from " in got["asks"] and " to Gifts." in got["asks"]
    assert got["left"] == ["", 0]
    assert "Last change: Recorded cash (set the wallet to the counted amount)" in got["mine"]
    assert "Took back: Recorded cash" in got["undone"][0] and got["undone"][1:] == [2, ""]
    assert "Put back: Recorded cash" in got["again"]
    assert "Something else changed in the books after that, so nothing was taken back." in got["late"]
    assert files(root / "books") != before and balance(root, CASH) == 24


# Cash and the wallet


@pytest.mark.node
def test_withdraw_a_hundred_spend_sixty_and_count_twenty_five(pages, serve, root):
    """The untracked amount is 15, and total spending is 75."""
    write(root, entry("2026-12-16", "Market", "160.00", GIFTS, CASH))  # The wallet of the demo is empty now.
    assert balance(root, CASH) == 0
    write(root, entry("2026-12-17", "ATM MAIN ST", "100.00", side=BANK, import_id="atm"))
    before = spent(root) - 100  # Less the withdrawal, which waits on an account of spending.
    got = pages.run(START + """
const p = await toSort();
await part(p, "ATM MAIN ST").press("In my wallet");
await p.press(/ready —/);
await p.press("Save");
p.leave();
const strip = await at("Accounts", "Your books");
const wallet = await at("Accounts", "Your wallet");
const out = { withdrawn: wallet.text() };
await strip.press("+ Add cash");
await strip.type("How much", "60");
await strip.type("Where", "Farm stand");
await strip.type("When", "2026-12-17");
strip.nodes().find((n) => n.type === "button" && n.props["aria-labelledby"]).props.onClick();
await strip.settle();
out.options = strip.nodes().filter((n) => n.props.role === "option").map(textOf);
await strip.press("Groceries", { types: ["div"] });
await strip.press("Look it over");
out.warns = strip.has("count twice");
await strip.press("Save", { twice: true });
await wallet.settle();
out.spent = wallet.text();
await wallet.press("Fix");
await strip.settle();
await strip.type("How much do you have now?", "25");
await strip.press("Look it over");
out.count = lines(strip);
await strip.press("Save");
await wallet.settle();
out.counted = wallet.text();
out.sent = sent("preview").map((a) => a.body.action);
answer(out);
""", serve(root).base, server=True)
    assert [f"${n}.00" in got[key] for n, key in ((100, "withdrawn"), (40, "spent"), (25, "counted"))] == [True] * 3
    assert "Cash" not in got["options"] and "Salary" not in got["options"] and not got["warns"]
    [said] = got["count"]
    assert said == ("The books say $40.00 in cash, and you counted $25.00. The $15.00 that is missing goes to Cash, "
                    "not tracked.")
    assert got["sent"] == ["plan.apply", "cash.add", "cash.add"]
    assert balance(root, LOST) == 15 and spent(root) - before == 75 and balance(root, CASH) == 25


@pytest.mark.node
def test_a_cash_entry_that_looks_alike_and_one_that_counts_twice(pages, serve, root):
    write(root, entry("2026-12-10", "ATM MAIN ST", "100.00", FOOD, BANK, "atm")
          + entry("2026-12-15", "Farm stand", "12.50", FOOD, CASH))
    got = pages.run(START + """
const p = await at("Overview", "Your books");
await p.press("+ Add cash");
const out = { empty: p.one("Look it over").props.disabled };
await p.type("How much", "12.50");
await p.type("Where", "Farm stand");
const where = p.nodes().find((n) => n.type === "input" && n.props.onBlur);
where.props.onBlur();
await p.settle();
await p.press("Use Groceries");
await p.type("When", "2026-12-16");
await p.press("Look it over");
out.said = p.dialog();
await p.press("Go back");
await p.press("Close");
out.asks = p.has("Your change is not saved yet.");
await p.press("Drop the change");
out.saved = sent("commit").length;
answer(out);
""", serve(root).base, server=True)
    assert got["empty"] and got["asks"] and got["saved"] == 0
    assert "You may already have this oneDec 15, 2026: Farm stand, $12.50." in got["said"]
    assert "the same money would count twice" in got["said"] and "Expenses:" not in got["said"]


# Accounts and starting balances


@pytest.mark.node
def test_the_accounts_have_their_names_and_their_order(pages, serve, root):
    path = root / BOOK / prefs.FILE_NAME
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    settings["accounts"] = [{"account": CASH, "name": "Purse", "order": 0}, {"account": SAVINGS, "name": "Rainy days",
                            "order": 1}, {"account": BANK, "hidden": True}]
    path.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8", newline="\n")
    household.commit_all(root)
    got = pages.run(START + """
const p = await at("Accounts", "Bank accounts and cash");
const rows = p.nodes().filter((n) => n.type === "tr" && n.props.onClick).map((r) => textOf(r.children[0]));
const worth = await at("Accounts", "Net worth");
answer({ rows, worth: worth.text() });
""", serve(root).base, server=True)
    assert got["rows"] == ["Purse", "Rainy days"] and "You own" in got["worth"]


@pytest.mark.node
def test_no_net_worth_shows_until_each_account_has_a_starting_balance(pages, serve, empty):
    """Two accounts with no start: no page shows a net worth, with or without a filter. Then the person adds both, one
    of them as 0, and the net worth is there. Savings has no entry yet, and a sentence says so."""
    write(empty, entry("2026-02-01", "SHOP", "40.00", FOOD)
          + entry("2026-02-02", "PAY", "-1000.00", "Income:Salary", BANK)
          + entry("2026-02-03", "RENT", "700.00", "Expenses:Housing", BANK))
    got = pages.run(START + """
const places = [["Accounts", "Net worth"], ["More charts", "Net worth today"],
                ["More charts", "What you own, what you owe and net worth by month"]];
const open = [];
for (const [d, t] of places) open.push(await at(d, t));
const filtered = await mount(panelOf(...places[0]), { ledger: await ledgerNow("2026-02-03"), variables: {} });
const out = { before: open.map((p) => p.text()), filtered: filtered.text() };
filtered.leave();
const [p] = open;
const start = async (name, label, amount) => {
  await p.press(`Add the starting balance of ${name}`);
  await p.type(label, amount);
  await p.press("Look it over");
  out[name] = lines(p).filter((s) => !/Add$/.test(s));
  await p.press("Save");
};
await start("Checking", "How much is in it now?", "1,300");
for (const x of open) await x.settle();
out.half = open.map((x) => x.text());
await start("Credit card", "How much do you owe on it now?", "40.00");
for (const x of open) await x.settle();
out.after = open.map((x) => x.text());
answer(out);
""", serve(empty).base, server=True)
    for text in (*got["before"], got["filtered"], *got["half"]):
        assert text.startswith("Add your starting balances") and "$" not in text, text
    assert "2 accounts have no starting balance yet" in got["before"][0]
    assert "Checking: 1000.00 USD" in got["Checking"] and "Credit card: 0.00 USD" in got["Credit card"]
    assert "Net worth$1,260" in got["after"][0] and "Nothing is booked yet on: Savings." in got["after"][0]
    assert "Net worth$1,260" in got["after"][1] and "[a chart]" in got["after"][2]
    assert balance(empty, BANK) == 1300 and balance(empty, CARD) == -40


@pytest.mark.node
@pytest.mark.parametrize("counted, start", [("40.00", "0.00"), ("70.00", "30.00")])
def test_the_wallet_gets_a_starting_balance_and_no_spending(pages, serve, empty, counted, start):
    """100 came from the bank into the wallet, and 60 is spent. The cash of now says what was there on the first day,
    also when that is nothing. It is no spending, and the net worth is there."""
    opening = "Equity:Opening-Balances"
    write(empty, entry("2026-02-01", "Starting balance", "-500.00", opening, BANK)
          + entry("2026-02-02", "ATM", "100.00", CASH, BANK) + entry("2026-02-03", "Farm stand", "60.00", FOOD, CASH))
    got = pages.run(START + """
const p = await at("Accounts", "Net worth");
const charts = await at("More charts", "Net worth today");
const out = { before: [p.text(), charts.text()] };
await p.press("Add the starting balance of Cash");
out.title = p.title();
out.asks = p.dialog();
p.nodes().filter((n) => n.type === "input").pop().props.onChange({ target: { value: input.counted } });
await p.settle();
await p.press("Look it over");
await p.press("Save");
await charts.settle();
out.after = [p.text(), charts.text()];
out.sent = sent("preview").map((a) => a.body.action);
answer(out);
""", serve(empty).base, server=True, counted=counted)
    assert all("1 account has no starting balance yet." in text for text in got["before"])
    assert spent(empty) == 60 and balance(empty, LOST) == 0 and balance(empty, CASH) == Decimal(counted)
    starts = [e for e in book(empty) if {p.account for p in e.postings} == {CASH, opening}]
    assert [(e.date.isoformat(), {p.account: p.units.number for p in e.postings}) for e in starts] == [
        ("2026-02-02", {CASH: Decimal(start), opening: -Decimal(start)})]
    worth = f"Net worth${400 + int(Decimal(counted))}"
    assert all(worth in text and "no starting balance" not in text for text in got["after"])
    assert got["title"] == "Starting balance: Cash" and got["sent"] == ["tx.add"]
    assert "How much cash is in your wallet now?" in got["asks"] and "your bank shows" not in got["asks"]


@pytest.mark.node
def test_the_old_addresses_lead_to_the_new_pages(pages):
    got = pages.run("""
const out = [window.location.search];
for (const [name, old] of [["pushState", "cash-and-cards"], ["replaceState", "review"], ["pushState", "spending"],
                           ["pushState", "accounts"]]) {
  window.history[name](null, "", `/x/extension/FavaDashboards/?dashboard=${old}&time=2026`);
  out.push(window.location.search);
}
window.history.pushState(null, "", "/x/journal/?dashboard=review"); // Another page of Fava.
out.push(window.location.search);
answer(out);
""", href="http://127.0.0.1:1/x/extension/FavaDashboards/?dashboard=review&time=2026-12")
    assert got == ["?dashboard=to-sort&time=2026-12", "?dashboard=accounts&time=2026", "?dashboard=to-sort&time=2026",
                   "?dashboard=more-charts&time=2026&chart=spending", "?dashboard=accounts&time=2026",
                   "?dashboard=review"]
    code = (Path(custom.__file__).parents[1] / "starter/dashboards/src/pages/index.tsx").read_text(encoding="utf-8")
    assert all(f'{old if old.isalpha() else json.dumps(old)}: "{new}"' in code for old, new in custom.RENAMED.items())
