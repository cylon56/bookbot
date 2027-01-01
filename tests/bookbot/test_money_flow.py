"""The page Money flow: the cards, the picture and "Show as a list" have the same numbers as a query of the books, to
the cent, for each month and year of the demo, with and without the time filter of Fava.

The other tests of the page code use the driver of this file too (PAGES): it draws the components of the pages in Node
with the stand-ins of the render check, keeps their state, and presses their buttons, with no browser."""

import datetime as dt
import json
import os
import re
import subprocess
import threading
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import NoReturn

import pytest
from beancount import loader
from beancount.core import data

from bookbot import bean
from bookbot.dashboards import build, prefs, render
from bookbot.fava import household_wsgi
from bookbot.starter import init

SRC = Path(__file__).resolve().parents[2] / "bookbot/starter/dashboards/src"
END = dt.date(2026, 12, 17)


def _no_node(why: str = "npx or esbuild is not available here") -> NoReturn:
    """Skip, or fail with BOOKBOT_REQUIRE_NODE=1 (the CI jobs that have Node): no such test is skipped unseen."""
    if os.environ.get("BOOKBOT_REQUIRE_NODE") == "1":
        pytest.fail(f"BOOKBOT_REQUIRE_NODE=1, but {why}")
    pytest.skip(why)


def _npx_or_skip() -> str | None:
    if os.environ.get("BOOKBOT_NO_NODE"):
        _no_node()
    npx = build.find_npx()
    try:
        probe = subprocess.run([*build.esbuild_command(npx), "--version"], capture_output=True, text=True, timeout=60,
                               env=build.node_env(npx), check=False, encoding="utf-8", errors="replace")
    except OSError:
        _no_node()
    if probe.returncode != 0:
        _no_node()
    return npx


# The driver

ENTRY = """
export * as kit from "@kit";
export * as data from "SRC/pages/data";
export * as flow from "SRC/pages/money-flow";
export * as list from "SRC/pages/transactions";
export { default as config } from "SRC/pages/index";
"""

PAGES = r"""
// The page of a browser, as far as the pages of bookbot look at it.
const [bundle, base, given] = process.argv.slice(2);
export const input = JSON.parse(given || "{}");
const here = new URL(input.href || `${base}/extension/FavaDashboards/?dashboard=overview`);
const heard = { popstate: [] };
export const classes = new Set();
const place = { get href() { return here.href; }, get search() { return here.search; },
                get pathname() { return here.pathname; }, get origin() { return here.origin; } };
export const steps = [here.href];
const go = (replace) => (state, title, url) => {
  here.href = new URL(url, here).href;
  if (replace) steps.pop();
  steps.push(here.href);
};
globalThis.window = {
  matchMedia: () => ({ matches: false }), location: place,
  history: { state: null, pushState: go(false), replaceState: go(true) },
  addEventListener: (name, f) => (heard[name] ??= []).push(f),
  removeEventListener: (name, f) => { heard[name] = (heard[name] || []).filter((x) => x !== f); },
  get localStorage() {
    if (input.noStorage) throw new Error("no storage here");
    return storage;
  },
};
const kept = new Map();
export const storage = { getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, String(v)) };
export const goBack = () => {
  steps.pop();
  here.href = steps[steps.length - 1];
  heard.popstate.forEach((f) => f());
};
const element = () => ({ style: {}, open: false, isConnected: true, dataset: {}, appendChild() {},
                         showModal() { this.open = true; }, close() { this.open = false; },
                         focus() { globalThis.document.activeElement = this; }, scrollIntoView() {} });
globalThis.document = {
  getElementById: () => null, querySelectorAll: () => [], createElement: element, head: element(), activeElement: null,
  documentElement: { style: {}, classList: { toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)) } },
};

// Requests: the ones to bookbot go to `input.answers` (route -> data), to the real server (input.server), or nowhere.
const real = globalThis.fetch;
let waiting = 0;
let cookie = "";
export const asked = [];
export const hooks = { before: null };
globalThis.fetch = async (url, init = {}) => {
  const target = new URL(url, here);
  waiting++;
  try {
    const own = target.pathname.startsWith("/_bookbot/") ? target.pathname.slice("/_bookbot/".length) : "";
    if (own) {
      asked.push({ route: own + target.search, method: init.method || "GET",
                   body: init.body ? JSON.parse(init.body) : null });
      const instead = hooks.before && (await hooks.before(own, init));
      if (instead) return instead;
      if (!input.server) {
        const found = (input.answers || {})[own];
        return new Response(JSON.stringify(found ?? {}), { status: found ? 200 : 404 });
      }
    }
    const headers = { ...init.headers, ...(cookie ? { Cookie: cookie } : {}), "Sec-Fetch-Site": "same-origin",
                      ...(init.method === "POST" ? { Origin: target.origin } : {}) };
    const answer = await real(target, { ...init, headers });
    if (own && answer.headers.get("set-cookie")) cookie = answer.headers.get("set-cookie").split(";")[0];
    return new Response(await answer.arrayBuffer(), { status: answer.status });
  } finally {
    waiting--;
  }
};
export const forget = () => { cookie = ""; };

export const all = await import(bundle);
export const { kit, data, flow, list, config } = all;
const rt = globalThis.__reactRt;

export async function ledgerNow(time = "") {
  const filter = time ? `time=${encodeURIComponent(time)}&` : "";
  const get = async (path) => {
    const body = await (await fetch(`${base}/extension/FavaDashboards/${path}`)).json();
    if (!body.success) throw new Error(body.error);
    return body.data;
  };
  return { ...(await get(`v2_ledger?${filter}`)).ledgerData, urlFor: (u) => u,
           query: async (bql) => (await get(`query?${filter}${new URLSearchParams({ bql })}`)).result };
}

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
// The text of a tree. The one text of an empty chart is its title.
const textOf = (node) => (Array.isArray(node) ? node.map(textOf).join("")
  : node && node.type === "EChartsPanel" ? node.props.spec.title?.text || "[a chart]"
  : node && typeof node === "object" ? textOf(node.children || [])
  : node == null || typeof node === "boolean" ? "" : String(node));
export { textOf };

// A component that is on the page: it is drawn again when its state changes, until nothing is on its way.
export async function mount(Comp, props) {
  const fresh = () => ({ state: {}, effectDeps: [], memo: {}, effects: [], dirty: true, i: 0, kids: new Map() });
  const root = fresh();
  let tree;
  let effects = [];
  const leave = (inst) => {
    Object.values(inst.cleanups || {}).forEach((f) => typeof f === "function" && f());
    inst.kids.forEach(leave);
  };
  const draw = (inst, C, given) => {
    Object.assign(inst, { dirty: false, effects: [], i: 0 });
    rt.cur = inst;
    let out;
    try {
      out = C(given);
    } finally {
      rt.cur = null;
    }
    const used = new Set();
    const walk = (node, path) => {
      if (Array.isArray(node)) return node.map((n, i) => walk(n, `${path}.${n?.props?.key ?? i}`));
      if (!node || typeof node !== "object" || !("type" in node)) return node;
      const { type, props: own, children } = node;
      if (typeof type !== "function") {
        if (own.ref) own.ref.current ??= element();
        return { type, props: own, children: walk(children, `${path}>`) };
      }
      const key = `${path}/${type.name}`;
      used.add(key);
      if (!inst.kids.has(key)) inst.kids.set(key, fresh());
      return draw(inst.kids.get(key), type, { ...own, children: children.length ? children : own.children });
    };
    const result = walk(out, "r");
    for (const [key, kid] of inst.kids) if (!used.has(key)) { leave(kid); inst.kids.delete(key); }
    effects.push(...inst.effects);
    return result;
  };
  const dirty = (inst) => inst.dirty || [...inst.kids.values()].some(dirty);
  const settle = async () => {
    for (let i = 0, quiet = 0; quiet < 3; i++) {
      if (i > 8000) throw new Error("the page does not come to rest");
      if (dirty(root)) {
        tree = draw(root, Comp, props);
        const now = effects;
        effects = [];
        now.forEach((f) => f());
        quiet = 0;
      } else quiet = waiting ? 0 : quiet + 1;
      await sleep(waiting ? 5 : 1);
    }
  };
  const nodes = (found = [], node = tree) => {
    if (Array.isArray(node)) node.forEach((n) => nodes(found, n));
    else if (node && typeof node === "object") {
      found.push(node);
      nodes(found, node.children);
    }
    return found;
  };
  const event = (more = {}) => ({ preventDefault() {}, stopPropagation() {}, ...more });
  const find = (wanted, types = ["button"]) => nodes().filter((n) => types.includes(n.type)
    && [textOf(n), n.props["aria-label"]].some((t) => (wanted instanceof RegExp ? wanted.test(t) : t === wanted)));
  const page = {
    nodes, settle, find, text: () => textOf(tree), has: (t) => textOf(tree).includes(t),
    one: (wanted, types) => {
      const found = find(wanted, types);
      if (!found.length) throw new Error(`no ${wanted} on the page: ${textOf(tree).slice(0, 1500)}`);
      return found[0];
    },
    press: async (wanted, { twice = false, types } = {}) => {
      const node = page.one(wanted, types);
      if (node.props.disabled) throw new Error(`${wanted} cannot be pressed`);
      node.props.onClick(event());
      if (twice) node.props.onClick(event());
      await settle();
    },
    // The field inside the label with this text.
    type: async (label, value) => {
      const box = nodes().filter((n) => n.type === "label" && textOf(n.children[0]) === label).pop();
      if (!box) throw new Error(`no field ${label}: ${textOf(tree).slice(0, 1500)}`);
      nodes([], box).find((n) => ["input", "select"].includes(n.type)).props
        .onChange(event({ target: { value, checked: value } }));
      await settle();
    },
    check: async (label, checked = true) => {
      const box = nodes().filter((n) => n.type === "label" && textOf(n).startsWith(label)).pop();
      if (!box) throw new Error(`no box ${label}: ${textOf(tree).slice(0, 1500)}`);
      nodes([], box).find((n) => n.type === "input").props.onChange(event({ target: { checked } }));
      await settle();
    },
    dialog: () => {
      const box = nodes().find((n) => n.type === "dialog");
      return box ? textOf(box) : "";
    },
    title: () => {
      const box = nodes().find((n) => n.type === "h2");
      return box ? textOf(box) : "";
    },
    leave: () => leave(root),
  };
  await settle();
  return page;
}
export const panelOf = (name, title) =>
  config.dashboards.find((d) => d.name === name).panels.find((p) => p.title === title).spec;
export const answer = (value) => process.stdout.write(JSON.stringify(value), () => process.exit(0));
"""


class Pages:
    """The built page code, and a way to run a script with it. book: the dashboards.tsx of a book in place of the
    sources: then a script has `config` only."""

    def __init__(self, tmp: Path, book: Path | None = None) -> None:
        npx = _npx_or_skip()
        self.node, self.env, self.tmp = render.find_node(npx), {**render.render_env(npx), "LC_ALL": "en_US.UTF-8"}, tmp
        entry = tmp / "entry.tsx"
        entry.write_text(ENTRY.replace("SRC", SRC.as_posix()) if book is None else
                         f'export {{ default as config }} from "{book.as_posix()}";\n', encoding="utf-8", newline="\n")
        self.bundle = tmp / "pages.mjs"
        subprocess.run([*build.esbuild_command(npx), str(entry), "--bundle", "--format=esm", "--platform=node",
                        "--loader:.tsx=tsx", f"--alias:@kit={SRC / 'kit'}",
                        f"--alias:react={render.NODE_DIR / 'render_react_stub.mjs'}",
                        f"--alias:fava-dashboards={render.NODE_DIR / 'render_fava_stub.mjs'}", "--log-level=error",
                        f"--outfile={self.bundle}"], check=True, env=self.env, timeout=180)
        (tmp / "driver.mjs").write_text(PAGES, encoding="utf-8", newline="\n")
        self.count = 0

    def run(self, script: str, base: str = "http://127.0.0.1:1/x", **given):
        """The value that the script gives to answer(). It can use all that the driver exports. With server=True the
        script has the time zone of this process, where the server runs, as a browser on the same computer has. Else it
        is UTC (render_env), so that the pages do not depend on the machine."""
        env = {k: v for k, v in self.env.items() if k != "TZ"} if given.get("server") else self.env
        if given.get("server") and "TZ" in os.environ:
            env["TZ"] = os.environ["TZ"]
        self.count += 1
        path = self.tmp / f"script{self.count}.mjs"
        names = "kit, data, flow, list, config, mount, ledgerNow, panelOf, answer, input, textOf"
        path.write_text(f'import * as page from "./driver.mjs";\nconst {{ {names} }} = page;\n{script}',
                        encoding="utf-8", newline="\n")
        done = subprocess.run([self.node, str(path), self.bundle.as_uri(), base, json.dumps(given)], cwd=self.tmp,
                              capture_output=True, text=True, timeout=300, env=env, check=False, encoding="utf-8",
                              errors="replace")
        assert done.returncode == 0, done.stderr[-3000:]
        return json.loads(done.stdout)


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    return Pages(tmp_path_factory.mktemp("pages"))


class Served:
    """A real server of a books folder, in a thread: the household app or the read-only one."""

    def __init__(self, root: Path, mode: str = "household") -> None:
        self.app = household_wsgi.make_app(root, "", render.free_port(), mode)
        self.server = household_wsgi.make_server(self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.app.port}/{self.app.slug()}"

    def stop(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=30)
        self.server.server_close()


def answers_of(root: Path, **view) -> dict:
    """What bookbot answers at /_bookbot/ for a book in read-only mode, with some settings of the view."""
    house = household_wsgi.make_app(root, "", 5077, "read-only").house
    got = house.prefs()
    got["prefs"]["view"].update(view)
    return {"session": {"mode": "read-only"}, "prefs": got, "categories": house.categories()}


# The numbers of the demo

FLOWS = """
const ledger = await ledgerNow(input.time);
const settings = await kit.settings();
const months = kit.monthsFrom(kit.monthOf(ledger.dateFirst), kit.monthOf(ledger.dateLast));
const out = {};
for (const id of [...new Set(months.map((m) => m.slice(0, 4))), ...months]) {
  const period = data.periodOf(id);
  const { rows, unpriced } = await flow.flowOf(ledger, period);
  const shown = flow.picture(rows, settings);
  // The transactions behind each node: the dialog of a click has exactly the cents of the node.
  const behind = {};
  const { nodes, links } = flow.sankeyOf(shown);
  const page = await mount(kit.DialogHost, { ledger });
  for (const n of nodes) {
    flow.openNode(n, period, settings);
    await page.settle();
    behind[n.id] = /together (.*?)\\.(?=\\D)/.exec(page.dialog())?.[1] ?? page.dialog();
    kit.closeAll();
    await page.settle();
  }
  page.leave();
  out[id] = { shown, unpriced, list: flow.listOf(shown), nodes, links, behind };
}
answer(out);
"""


def cents(number: Decimal) -> int:
    assert number == number.quantize(Decimal("0.01"))
    return int(number * 100)


def from_the_books(main: Path, start: str, end: str, taxes: bool) -> dict:
    """The numbers of a period in plain Python, from the entries that Beancount loads."""
    entries, errors, _ = loader.load_file(str(main))
    assert not errors
    by_account: dict[tuple[bool, str], int] = defaultdict(int)
    for e in entries:
        if isinstance(e, data.Transaction) and start <= e.date.isoformat() <= end:
            for p in e.postings:
                if p.account.startswith(("Income:", "Expenses:")):
                    by_account[e.flag == "!" or bean.is_uncategorized(p.account), p.account] += cents(p.units.number)
    income = -sum(n for (_, a), n in by_account.items() if a.startswith("Income:"))
    out = sum(n for (_, a), n in by_account.items() if a.startswith("Expenses:"))
    tax = sum(n for (_, a), n in by_account.items() if re.match(r"Expenses:Taxes(:|$)", a))
    return {"in": income, "out": out - (0 if taxes else tax), "left": income - out, "accounts": by_account}


def bql(main: Path, start: str, end: str) -> dict[str, int]:
    """The same sums as BQL gives them: root account -> cents."""
    from beanquery.query import run_query

    entries, _, options = loader.load_file(str(main))
    _, rows = run_query(entries, options, "SELECT root(account, 1) AS r, sum(number) AS n WHERE account ~ "
                        f"'^(Income|Expenses):' AND date >= {start} AND date <= {end} GROUP BY r")
    return {row[0]: cents(row[1]) for row in rows}


def money(text: str) -> int:
    return cents(Decimal(re.sub(r"[^0-9.\\-]", "", text)))


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """The demo with taxes, a refund and two years, and a Fava that serves it."""
    pytest.importorskip("fava_dashboards")
    root = tmp_path_factory.mktemp("flow") / "home"
    assert init(root, household=True, demo=True, demo_end=END)["ok"]
    book = root / "books/personal"
    accounts = book / "accounts.beancount"
    accounts.write_text(accounts.read_text(encoding="utf-8") + "\n2025-01-01 open Expenses:Taxes:Federal USD\n",
                        encoding="utf-8", newline="\n")
    (book / "years/2025.beancount").write_text(MORE, encoding="utf-8", newline="\n")
    try:
        fava = render.FavaProcess([book / "main.beancount"], root.parent / "fava.log")
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    yield root, f"{fava.base}/{fava.slugs({'personal': book / 'main.beancount'})['personal']}"
    fava.stop()


MORE = """
2025-11-03 * "Payroll" ""
  Assets:Bank:Checking   1000.10 USD
  Expenses:Taxes:Federal  250.33 USD
  Income:Salary         -1250.43 USD

2025-11-05 * "Harbor Books" "Returned"
  Liabilities:CreditCard  40.07 USD
  Expenses:Gifts         -40.07 USD

2025-11-06 ! "Corner Market" ""
  Liabilities:CreditCard  -12.34 USD
  Expenses:Groceries       12.34 USD

2025-12-02 * "Rent" ""
  Assets:Bank:Checking  -900.00 USD
  Expenses:Housing       900.00 USD
"""


@pytest.mark.node
@pytest.mark.parametrize("taxes", [True, False])
@pytest.mark.parametrize("time", ["", "2026", "2026-11-05 - 2026-11-20"])
def test_the_cards_the_picture_the_list_and_bql_agree_to_the_cent(pages, demo, taxes, time):
    root, base = demo
    main = root / "books/personal/main.beancount"
    got = pages.run(FLOWS, base, time=time, answers=answers_of(root, spending_includes_taxes=taxes))
    want = {"": ["2025", "2026", *(f"2025-{m}" for m in (11, 12)), *(f"2026-{m:02d}" for m in range(1, 13))],
            "2026": ["2026", *(f"2026-{m:02d}" for m in range(1, 13))], "2026-11-05 - 2026-11-20": ["2026", "2026-11"]}
    assert sorted(got) == sorted(want[time])
    first, last = {"": ("0000", "9999"), "2026": ("2026-01-01", "2026-12-31"),
                   "2026-11-05 - 2026-11-20": ("2026-11-05", "2026-11-20")}[time]
    for period, seen in got.items():
        start, end = (f"{period}-01-01", f"{period}-12-31") if len(period) == 4 else (f"{period}-01", f"{period}-31")
        start, end = max(start, first), min(end, last)
        real, shown = from_the_books(main, start, end, taxes), seen["shown"]
        cards = shown["cards"]
        assert (cards["cameIn"], cards["wentOut"], cards["left"]) == (real["in"], real["out"], real["left"]), period
        roots = bql(main, start, min(end, last_day(period)))
        assert -roots.get("Income", 0) == cards["cameIn"], period
        assert roots.get("Expenses", 0) == cards["wentOut"] + (0 if taxes else cards["taxes"]), period
        check_picture(seen, real)


def last_day(period: str) -> str:
    year, number = map(int, period.split("-")) if len(period) == 7 else (int(period), 12)
    return (dt.date(year + number // 12, number % 12 + 1, 1) - dt.timedelta(days=1)).isoformat()


def check_picture(seen: dict, real: dict) -> None:
    """The picture balances, the list has its numbers, and a click on a node leads to exactly its cents."""
    shown, nodes = seen["shown"], {n["id"]: n for n in seen["nodes"]}
    assert len(nodes) == len(seen["nodes"]) and all(link["value"] > 0 for link in seen["links"])
    into: dict[str, int] = defaultdict(int)
    out: dict[str, int] = defaultdict(int)
    for link in seen["links"]:
        out[link["source"]] += link["value"]
        into[link["target"]] += link["value"]
    for name, node in nodes.items():
        assert isinstance(node["cents"], int) and node["cents"] > 0 or not shown["total"]
        assert {into.get(name, node["cents"]), out.get(name, node["cents"])} == {node["cents"]}, name
    listed = seen["list"]
    for side in ("sources", "targets"):
        assert sum(row["cents"] for row in listed[side] if row["level"] == 0) == listed["total"] == shown["total"]
        above = {}
        for row in listed[side]:  # Each row is a node with the same amount. The parts of Refunds are in words only.
            above = row if row["level"] == 0 else above
            if row["node"]["id"] in nodes:
                assert nodes[row["node"]["id"]]["cents"] == row["cents"]
            else:
                assert row["level"] == 1 and (side == "sources" or len(above["node"]["members"]) == 1)
    # Each account of the books is in the list, with its own cents, and nothing else is.
    accounts = {row["node"]["account"]: row["cents"] for side in ("sources", "targets") for row in listed[side]
                if row["node"].get("account")}
    assert accounts == {a: abs(n) for (waits, a), n in real["accounts"].items() if n and not waits}
    waits = {i: sum(n for (w, a), n in real["accounts"].items() if w and a.startswith(i)) for i in ("Inc", "Exp")}
    assert shown["cards"]["waiting"] == {"in": -waits["Inc"], "out": waits["Exp"]}
    assert nodes.get("waiting out", {"cents": 0})["cents"] == waits["Exp"]
    for name, text in seen["behind"].items() if shown["total"] else ():
        if name in ("all", "left", "beyond"):
            assert abs(money(text)) == abs(real["left"])
        elif name in nodes and nodes[name]["cents"]:
            assert abs(money(text)) == nodes[name]["cents"], (name, text)


# The rules of the picture

SHAPES = """
const names = { "Expenses:Quiet": "Quiet" };
const groups = [{ id: "home", name: "Home", color: "blue" }, { id: "food", name: "Food", color: "nope" },
                { id: "everything-else", name: "Everything else", color: "gray" }];
const group = (a) => groups[a.includes("Home") ? 0 : a.includes("Food") ? 1 : 2];
const settings = (taxes) => ({ taxes, groups, group, name: (a) => names[a] || kit.plainName(a) });
const row = ([account, cents, waiting = false]) => ({ account, cents, waiting, count: 1 });
answer(input.books.map(({ rows, taxes = true }) => {
  const shown = flow.picture(rows.map(row), settings(taxes));
  const chart = flow.sankeyChart(shown, kit.money("USD"), () => {});
  return { shown, chart, ...flow.sankeyOf(shown) };
}));
"""


@pytest.mark.node
def test_the_rules_of_the_picture(pages):
    deficit = {"rows": [["Income:Salary", -100], ["Expenses:Home:Rent", 90], ["Expenses:Home:Repair", 30],
                        ["Expenses:Food:Market", 50]]}
    surplus = {"rows": [["Income:Salary", -100], ["Expenses:Food:Market", 40]]}
    refund = {"rows": [["Income:Salary", -100], ["Expenses:Quiet", -30], ["Expenses:Food:Market", 40],
                       ["Income:Other", 5]]}
    waits = {"rows": [["Income:Uncategorized", -20, True], ["Expenses:Food:Market", 7, True],
                      ["Expenses:Uncategorized", 11, True], ["Expenses:Food:Market", 3]]}
    taxed = {"rows": [["Income:Salary", -100], ["Expenses:Taxes:Federal", 25], ["Expenses:Food:Market", 40]],
             "taxes": False}
    turned = {"rows": [["Expenses:Uncategorized", -9, True], ["Income:Uncategorized", 4, True]]}
    got = pages.run(SHAPES, books=[deficit, surplus, refund, waits, taxed, turned, {"rows": []}])

    def names(side: list) -> dict:
        return {n["name"]: n["cents"] for n in side}

    # More went out than came in: a source balances the picture. Less: what is left is a node.
    first = got[0]["shown"]
    assert names(first["sources"]) == {"Salary": 100, "Beyond money in": 70} and first["cards"]["left"] == -70
    # A group with one member has no node of its own in the middle.
    assert names(first["targets"]) == {"Home": 120, "Market": 50}
    ids = [n["id"] for n in got[0]["nodes"]]
    assert "group home" in ids and "group food" not in ids and "account Expenses:Food:Market" in ids
    assert names(got[1]["shown"]["targets"]) == {"Market": 40, "Left over": 60}
    # A net refund is no flow below zero: it is money that came in, and it has a name for its sentence.
    third = got[2]["shown"]
    assert names(third["sources"]) == {"Salary": 100, "Refunds": 30}
    assert names(third["refunds"]) == {"Quiet": 30} and names(third["back"]) == {"Other": 5}
    assert third["cards"] == {"cameIn": 95, "wentOut": 10, "left": 85, "taxes": 0, "waiting": {"in": 0, "out": 0}}
    # What waits is never hidden, whatever category it has for now.
    fourth = got[3]["shown"]
    assert names(fourth["sources"]) == {"Not sorted yet: money in": 20, "Beyond money in": 1}
    assert names(fourth["targets"]) == {"Market": 3, "Not sorted yet": 18}
    # Taxes that do not count as spending are still in the picture, with a name that says so.
    fifth = got[4]["shown"]
    assert fifth["cards"]["wentOut"] == 40 and fifth["cards"]["left"] == 35 and fifth["cards"]["taxes"] == 25
    assert names(fifth["targets"]) == {"Market": 40, "Taxes (not counted as spending)": 25, "Left over": 35}
    sixth = got[5]["shown"]
    assert names(sixth["sources"]) == {"Refunds": 9} and names(sixth["targets"]) == {"Income that went back": 4,
                                                                                    "Left over": 5}
    assert got[6]["shown"]["total"] == 0
    for one in got:
        [series] = one["chart"]["series"]
        assert (series["type"], series["animation"], series["layoutIterations"], series["nodeAlign"]) == (
            "sankey", False, 0, "left")
        assert all(link["value"] > 0 for link in one["links"])


LOOKS = """
const kinds = ["blue", "orange", "gray"];
const groups = kinds.map((color, i) => ({ id: `g${i}`, name: `Group ${i}`, color }));
const group = (a) => groups[a.startsWith("Expenses:A") ? 0 : a.startsWith("Expenses:B") ? 1 : 2];
const settings = { taxes: true, groups, group, name: (a) => (a === "Expenses:C" ? "x".repeat(60) : kit.plainName(a)) };
const rows = [["Income:Salary", -100000], ["Income:Uncategorized", -2000, true], ["Expenses:A1", 30000],
              ["Expenses:A2", 1000], ["Expenses:B", 5000], ["Expenses:C", 400], ["Expenses:Uncategorized", 90, true]]
  .map(([account, cents, waiting = false]) => ({ account, cents, waiting, count: 1 }));
const shown = flow.picture(rows, settings);
const m = kit.money("USD");
const look = (half) => {
  const { series: [s] } = flow.sankeyChart(shown, m, () => {}, half);
  const words = s.data.map((d) => s.label.formatter({ name: d.name }));
  return { ...s, label: { ...s.label, formatter: null }, words };
};
answer({ whole: look(false), half: look(true), themes: kit.THEMES, band: kit.BAND });
"""


@pytest.mark.node
def test_the_picture_has_room_for_names_and_bands_that_are_seen(pages):
    got = pages.run(LOOKS)
    whole, half = got["whole"], got["half"]
    place = {n["name"]: n for n in whole["data"]}
    # The names of what came in are beside their nodes, and away from the bands: there is room for them on the left.
    for name in ("account Income:Salary", "waiting in"):
        assert place[name]["label"]["position"] == "left" and place[name]["label"]["width"] <= whole["left"] - 8
    assert place["all"]["label"]["position"] == "top" and whole["top"] >= 30
    # A group with parts is in the third column. What has none is in the last one, so no band goes over its name.
    assert "depth" not in place["group g0"] and place["account Expenses:B"]["depth"] == place["left"]["depth"] == 3
    assert any(re.fullmatch(r"x+…  \$4\.00", w) for w in whole["words"])
    assert "Unsorted money in  $20.00" in whole["words"]
    # A band has the color of where it leads to (of its source, on the way to all the money).
    color = {n["name"]: n["itemStyle"]["color"] for n in whole["data"]}
    for link in whole["links"]:
        end = link["source"] if link["target"] == "all" else link["target"]
        assert link["lineStyle"]["color"] == color[end]
    # On a phone: where the money went, in two columns, with each amount.
    assert {n["name"] for n in half["data"]} == {"all", "group g0", "account Expenses:B", "account Expenses:C",
                                                 "waiting out", "left"}
    assert all(link["source"] == "all" for link in half["links"]) and half["left"] + half["right"] <= 210
    assert sum(link["value"] for link in half["links"]) == 102000

    def light(color: str) -> list[float]:
        return [int(color[i:i + 2], 16) for i in (1, 3, 5)]

    def luminance(rgb: list[float]) -> float:
        r, g, b = (v / 255 / 12.92 if v / 255 <= 0.04045 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    for name, theme in got["themes"].items():  # Each color of a band against the page, in both color modes.
        ground = light(theme["SURFACE"])
        for color in (*theme["GROUPS"].values(), theme["GOOD"], theme["BAD"], theme["ATTENTION"], theme["NEUTRAL"]):
            seen = [got["band"] * a + (1 - got["band"]) * b for a, b in zip(light(color), ground, strict=True)]
            high, low = sorted((luminance(seen), luminance(ground)), reverse=True)
            assert (high + 0.05) / (low + 0.05) >= 3, (name, color)


WORDS = """
const seen = ["Goes away: 2026-12-26 Transfer [a; b] / x [Vacation 50.00 USD; Checking -50.00 USD]",
  "Goes away: 2026-12-26 ! Shop [Uncategorized 8.00 USD; Credit card -8.00 USD]",
  "Comes back: 2026-12-01 Bill [Groceries 1.25 USD; Dining 2.25 USD; Checking -3.50 USD]",
  "Goes away: 2026-12-26 Odd [Fund 1.00 HOOL; Checking -3.50 USD]",
  "Goes away: the category Pets, open from 2026-01-01",
  "Goes away: 2026-12-26 Fine [Fund 1.005 USD; Checking -1.005 USD]", "Move $5.00 [x]"].map(kit.entryWords);
answer({ seen, names: input.accounts.map(kit.plainName) });
"""


@pytest.mark.node
def test_an_entry_in_an_undo_is_said_as_a_person_says_it(pages):
    accounts = ["Liabilities:CreditCard", "Liabilities:CreditCard-2", "Expenses:Home-Supplies", "Assets:PayPal",
                "Liabilities:CarLoans", "Assets:Bank:US-Checking", "Expenses:401k", "Expenses:Card",
                "Assets:SavingsAccount"]
    got = pages.run(WORDS, accounts=accounts)
    said = ["".join(x.values()) if x else None for x in got["seen"]]
    assert said == ["Goes away: Transfer [a; b] / x, Dec 26, 2026: $50.00 from Checking to Vacation.",
                    "Goes away: Shop, Dec 26, 2026: $8.00 from Credit card to Not sorted yet. It waits for you.",
                    "Comes back: Bill, Dec 1, 2026: $3.50 from Checking to Groceries $1.25, Dining $2.25.",
                    None, None, None, None]  # What cannot be said this way shows as it is.
    assert got["names"] == [prefs.plain_name(a) for a in accounts] == [
        "Credit card", "Credit card 2", "Home supplies", "PayPal", "Car loans", "US checking", "401k", "Card",
        "Savings account"]


PAGE = """
const ledger = await ledgerNow(input.time);
const where = panelOf("Money flow", "Where the money came from, and where it went");
const page_ = await mount(where, { ledger, variables: {} });
const out = { first: page_.text(), cards: page_.find(/›/).map((n) => textOf(n)) };
await page_.press(input.month);
out.address = window.location.search;
out.month = page_.text();
if (input.then) {
  const chart = page_.nodes().find((n) => n.type === "EChartsPanel").props.spec;
  out.labels = chart.series[0].data.map((d) => chart.series[0].label.formatter({ name: d.name }));
  chart.onClick({ dataType: "node", data: { name: "account Expenses:Health" } });
  await page_.settle();
  out.health = [page_.title(), page_.dialog()];
  kit.closeAll();
  await page_.settle();
  chart.onClick({ dataType: "edge", data: { source: "all", target: "group food" } });
  await page_.settle();
  out.food = [page_.title(), page_.dialog()];
  await page_.press(/^Dec \\d+, 2026$/);
  out.one = [page_.title(), page_.dialog()];
  await page_.press("Back");
  out.back = page_.title();
  await page_.press("Close");
  out.closed = page_.dialog();
  await page_.press("Show as a list");
  out.rows = page_.nodes().filter((n) => n.type === "tr").map((n) => n.children.map((c) => textOf(c)));
  await page_.press("Groceries", { types: ["button"] });
  out.fromList = page_.title();
  await page_.press("Close");
}
page.goBack();
await page_.settle();
out.again = page_.nodes().find((n) => n.props["aria-pressed"] === true).props["aria-label"];
answer(out);
"""


@pytest.mark.node
def test_the_page_opens_the_transactions_of_a_node_and_the_back_button_works(pages, demo):
    root, base = demo
    got = pages.run(PAGE, base, month="December 2026".replace("ember", ""), answers=answers_of(root), then=True)
    assert [c.split(" ›")[0] for c in got["cards"]] == ["Came in", "Went out", "Beyond money in", "Not sorted yet"]
    assert "Taxes included" in got["cards"][1] and "period=2026-12" in got["address"]
    assert any(label.startswith("Not sorted yet  $") for label in got["labels"])
    # The amount is always there, and no name of the demo is cut: the picture has a shorter one of its own for the lines
    # of money that came in. A name of a person that is too long gets shorter (test_the_picture_has_room_for_names).
    assert all(re.search(r"  \$[\d,]+\.\d\d$", label) and len(label) <= 28 for label in got["labels"])
    assert "Unsorted money in  $120.00" in got["labels"] and not any("…" in label for label in got["labels"])
    assert got["health"][0] == "Health, Dec 2026" and "1 transaction, together -$9.85." in got["health"][1]
    title, said = got["food"]
    assert title == "Food, Dec 2026" and re.search(r"\d+ transactions, together -\$[\d,]+\.\d\d\.", said)
    assert got["one"][0] != title and "Paid with" in got["one"][1] and "What the bank wrote" in got["one"][1]
    assert got["back"] == title and got["closed"] == ""
    rows = {r[0]: r[1] for r in got["rows"] if len(r) == 2}
    assert rows["Together"].startswith("$") and "Food" in rows and "Groceries" in rows
    assert got["fromList"] == "Groceries, Dec 2026"


@pytest.mark.node
def test_an_empty_month_is_calm_and_a_refund_is_told_in_words(pages, demo):
    root, base = demo
    got = pages.run(PAGE, base, month="Mar 2026", answers=answers_of(root))
    assert "Nothing came in and nothing went out in Mar 2026." in got["month"] and "canvas" not in got["month"]
    got = pages.run(PAGE.replace("await page_.press(input.month);", "kit.setAddress({ period: input.month });\n"
                                 "await page_.settle();"), base, month="2025-11", answers=answers_of(root))
    assert "Gifts: $40.07 more came back than went out." in got["month"]
    got = pages.run(PAGE, base, month="Nov 2026", time="2026-11-05 - 2026-11-20", answers=answers_of(root))
    assert "Only Nov 5, 2026 to Nov 20, 2026, as the address of this page says." in got["month"]


@pytest.mark.node
def test_money_with_no_price_is_left_out_and_counted(pages, tmp_path):
    pytest.importorskip("fava_dashboards")
    book = tmp_path / "abroad"
    book.mkdir()
    main = book / "main.beancount"
    main.write_text('option "title" "Abroad"\noption "operating_currency" "USD"\n'
                    'plugin "beancount.plugins.auto_accounts"\n'
                    '2026-01-01 custom "fava-extension" "fava_dashboards" "{}"\n2026-01-01 price EUR 1.10 USD\n'
                    '2026-03-01 * "Pay" ""\n  Income:Salary  -100.00 USD\n  Assets:Bank\n'
                    '2026-03-02 * "Hotel" ""\n  Expenses:Travel  10.00 EUR\n  Assets:Bank\n'
                    '2026-03-03 * "Market" ""\n  Expenses:Food  20.00 GBP\n  Assets:Bank\n'
                    '2026-03-04 * "Kiosk" ""\n  Expenses:Food  5.00 GBP\n  Assets:Bank\n', encoding="utf-8",
                    newline="\n")
    try:
        fava = render.FavaProcess([main], tmp_path / "fava.log")
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    try:
        got = pages.run(PAGE, f"{fava.base}/abroad", month="Mar 2026")
    finally:
        fava.stop()
    assert "2 postings are not in the picture: there is no price in USD for them." in got["month"]
    assert "$11.00" in got["cards"][1] and "$89.00" in got["cards"][2]


ODD_MONTHS = """
option "title" "Odd"
option "operating_currency" "USD"
plugin "beancount.plugins.auto_accounts"
2026-01-01 custom "fava-extension" "fava_dashboards" "{}"

2026-02-02 * "Hotel" ""
  Expenses:Travel  10.00 EUR
  Assets:Bank

2026-02-03 ! "Kiosk" ""
  Expenses:Travel  5.00 EUR
  Assets:Bank

2026-03-01 * "Pay" ""
  Income:Salary  -100.00 USD
  Assets:Bank

2026-03-02 * "Market" ""
  Expenses:Food  40.00 USD
  Assets:Bank

2026-03-03 ! "Tax office" ""
  Expenses:Taxes:Federal  25.00 USD
  Assets:Bank

2026-03-04 * "Tax office" ""
  Expenses:Taxes:Federal  7.31 USD
  Assets:Bank

2026-04-02 * "Shop" "Bought"
  Expenses:Uncategorized  25.00 USD
  Assets:Bank

2026-04-03 * "Shop" "Brought back"
  Expenses:Uncategorized  -25.00 USD
  Assets:Bank

2026-04-04 * "Market" ""
  Expenses:Food  10.00 USD
  Assets:Bank

2026-05-02 ! "Shop" "Bought"
  Expenses:Food  25.00 USD
  Assets:Bank

2026-05-03 ! "Shop" "Brought back"
  Expenses:Food  -25.00 USD
  Assets:Bank

2026-07-01 * "Pay" ""
  Income:Salary  -1.00 USD
  Assets:Bank
"""


@pytest.fixture(scope="module")
def odd(tmp_path_factory):
    """A book whose months have what is easy to lose: no price, a tax that waits, lines that wait and add up to 0."""
    pytest.importorskip("fava_dashboards")
    main = tmp_path_factory.mktemp("odd") / "main.beancount"
    main.write_text(ODD_MONTHS, encoding="utf-8", newline="\n")
    try:
        fava = render.FavaProcess([main], main.with_name("fava.log"))
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    yield main, f"{fava.base}/odd"
    fava.stop()


CARDS = """
const ledger = await ledgerNow();
const page_ = await mount(panelOf("Money flow", "Where the money came from, and where it went"),
                          { ledger, variables: {} });
const out = {};
for (const month of input.months) {
  await page_.press(month);
  const cards = page_.find(/›/).map((n) => [textOf(n),
    page_.nodes([], n).map((c) => c.props?.style?.color).find(Boolean)]);
  const one = out[month] = { text: page_.text(), cards, behind: [], list: page_.find("Show as a list").length };
  for (const [text] of cards) {
    await page_.press(text);
    one.behind.push(page_.dialog());
    kit.closeAll();
    await page_.settle();
  }
}
answer({ ...out, good: kit.inColor(kit.GOOD).color, attention: kit.inColor(kit.ATTENTION).color });
"""


def odd_answers(**view) -> dict:
    """What bookbot answers for a book with the standard preferences and these settings of the view."""
    got = prefs.Prefs().model_dump()
    got["view"].update(view)
    got["groups"] = prefs.groups_of(prefs.Prefs())
    return {"session": {"mode": "read-only"}, "prefs": {"ok": True, "prefs": got, "warning": ""},
            "categories": {"ok": True, "names": {}, "categories": [], "transfers": []}}


@pytest.mark.node
def test_a_month_with_only_postings_that_have_no_price_says_so(pages, odd):
    got = pages.run(CARDS, odd[1], months=["Feb 2026", "Jun 2026"], answers=odd_answers())
    seen = got["Feb 2026"]
    assert "2 postings are not in the picture: there is no price in USD for them." in seen["text"]
    assert "Nothing came in" not in seen["text"] and "a chart" not in seen["text"] and seen["list"] == 0
    # One of the two waits: it has no amount here, and it is not sorted all the same.
    assert "1 line waits" in seen["cards"][3][0] and seen["cards"][3][1] == got["attention"]
    assert "1 transaction" in seen["behind"][3] and "Kiosk" in seen["behind"][3]
    empty = got["Jun 2026"]
    assert "Nothing came in and nothing went out in Jun 2026." in empty["text"] and empty["cards"] == []


@pytest.mark.node
@pytest.mark.parametrize("taxes, value, note", [(True, 7231, "Taxes included"),
                                                (False, 4000, "Taxes not counted: $32.31 more")])
def test_went_out_and_its_transactions_agree_when_a_tax_waits(pages, odd, taxes, value, note):
    main, base = odd
    answers = odd_answers(spending_includes_taxes=taxes)
    seen = pages.run(CARDS, base, months=["Mar 2026"], answers=answers)["Mar 2026"]
    text, behind = seen["cards"][1][0], seen["behind"][1]
    assert text == f"Went out ›${value / 100:.2f}{note}"
    assert money(re.search(r"together (.*?)\.(?=\D)", behind)[1]) == -value
    assert ("Tax office" in behind) is taxes
    assert "$25.00" in seen["cards"][3][0] and "1 line waits" in seen["cards"][3][0]
    # The cards, the picture, the list and BQL still agree, and so does each node with its transactions.
    got = pages.run(FLOWS, base, answers=answers)
    for period, end in (("2026-03", "2026-03-31"), ("2026-04", "2026-04-30"), ("2026-05", "2026-05-31")):
        real, shown = from_the_books(main, f"{period}-01", end, taxes), got[period]["shown"]
        cards, roots = shown["cards"], bql(main, f"{period}-01", end)
        assert (cards["cameIn"], cards["wentOut"], cards["left"]) == (real["in"], real["out"], real["left"])
        assert roots["Expenses"] == cards["wentOut"] + cards["taxes"]
        check_picture(got[period], real)
    assert got["2026-03"]["shown"]["cards"]["wentOut"] == value


@pytest.mark.node
def test_lines_that_wait_and_add_up_to_zero_still_wait(pages, odd):
    got = pages.run(CARDS, odd[1], months=["Apr 2026", "May 2026", "Jul 2026"], answers=odd_answers())
    for month, chart in (("Apr 2026", True), ("May 2026", False)):  # May has nothing else.
        seen = got[month]
        text, color = seen["cards"][3]
        assert text.startswith("Not sorted yet ›$0.00") and "2 lines wait" in text
        assert "All of it is sorted" not in seen["text"] and color == got["attention"]
        assert "Not sorted yet: 2 lines, together $0.00, so the picture does not show them." in seen["text"]
        assert "2 transactions, together $0.00." in seen["behind"][3] and "Nothing came in" not in seen["text"]
        assert ("[a chart]" in seen["text"]) is chart and seen["list"] == int(chart)
    text, color = got["Jul 2026"]["cards"][3]
    assert "All of it is sorted" in text and color == got["good"]


def test_the_groups_of_the_page_are_the_ones_of_the_preferences():
    """The colors of the page code have the names that the preferences may use."""
    theme = (SRC / "kit/theme.tsx").read_text(encoding="utf-8")
    found = re.findall(r"GROUPS: \{(.*?)\}", theme, re.S)
    assert len(found) == 2 and all(set(re.findall(r"(\w+): \"#", g)) == set(prefs.COLORS) for g in found)
