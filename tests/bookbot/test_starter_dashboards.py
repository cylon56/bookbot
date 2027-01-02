"""The starter dashboards: `bookbot init` writes them and turns them on, and the shipped bundle is the build of its
sources (bookbot/starter/dashboards/src). The users of bookbot need no Node: only the maintainers rebuild."""

import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import NoReturn

import pytest
from beancount import loader
from beancount.core import data
from beancount.core.compare import hash_entry

from bookbot.dashboards import build, custom
from bookbot.starter import DASHBOARDS, build_dashboards, init, plan

IMPORT_RE = re.compile(r"""^\s*import\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]""", re.MULTILINE)
NAMES = [name for _, name, _ in custom.TABS]
SRC = build_dashboards.SOURCES
_spec = importlib.util.spec_from_file_location("page_driver", Path(__file__).with_name("test_money_flow.py"))
assert _spec is not None and _spec.loader is not None
driver = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(driver)


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    return driver.Pages(tmp_path_factory.mktemp("pages"))


def _no_node(why: str = "npx or esbuild is not available here") -> NoReturn:
    """Skip, or fail with BOOKBOT_REQUIRE_NODE=1 (the CI jobs that have Node): no such test is skipped unseen."""
    if os.environ.get("BOOKBOT_REQUIRE_NODE") == "1":
        pytest.fail(f"BOOKBOT_REQUIRE_NODE=1, but {why}")
    pytest.skip(why)


def _esbuild_or_skip():
    """Skip when no esbuild can run: no npx (and no local esbuild of BOOKBOT_ESBUILD), or BOOKBOT_NO_NODE is set."""
    if os.environ.get("BOOKBOT_NO_NODE"):
        _no_node()
    npx = build.find_npx()
    try:
        probe = subprocess.run([*build.esbuild_command(npx), "--version"], capture_output=True, text=True, timeout=60,
                               env=build.node_env(npx), check=False)
    except (OSError, FileNotFoundError):
        _no_node()
    if probe.returncode != 0:
        _no_node()


def test_the_bundle_is_one_file_for_fava_dashboards():
    text = DASHBOARDS.read_text()
    assert text.startswith("// The starter dashboards of bookbot")
    assert set(IMPORT_RE.findall(text)) == {"fava-dashboards", "react"}  # The only imports that Fava resolves.
    assert "@kit" not in text  # The kit is inlined.
    assert build.read_stamp(text) is not None  # The version and the hash: test_dashboard_upgrade.py.
    # Preserved JSX compiles to React.createElement in the browser: React must stay imported under that name.
    assert re.search(r'^import React from "react";$', text, re.MULTILINE)
    for name in NAMES:
        assert f'name: "{name}"' in text, name


@pytest.mark.node
def test_the_shipped_bundle_is_a_fresh_build_of_its_sources():
    """A change of the sources needs `python -m bookbot.starter.build_dashboards` (and its bundle in the commit)."""
    _esbuild_or_skip()
    assert not build.differs(build_dashboards.SOURCES / "pages", DASHBOARDS, **build_dashboards.options()), (
        "bookbot/starter/dashboards/dashboards.tsx is out of date: run python -m bookbot.starter.build_dashboards")


def _fava_line(main):
    entries, errors, _ = loader.load_file(str(main))
    assert not errors, errors
    return [e for e in entries if isinstance(e, data.Custom) and e.type == "fava-extension"]


@pytest.mark.parametrize("demo", [False, True])
def test_init_writes_the_dashboards_and_turns_them_on(tmp_path, demo):
    root = tmp_path / "books"
    out = init(root, demo=demo, year=None if demo else 2026)
    assert out["ok"], out
    book = root / "books/personal"
    assert "books/personal/dashboards.tsx" in out["files"]
    assert (book / "dashboards.tsx").read_text() == DASHBOARDS.read_text()  # A copy: the user may edit it.
    [line] = _fava_line(book / "main.beancount")
    assert [v.value for v in line.values] == ["fava_dashboards", "{'config': 'dashboards.tsx'}"]
    # Fava reads the config with ast.literal_eval, and fava-dashboards joins the path to the folder of the main file.
    assert ast.literal_eval(line.values[1].value) == {"config": "dashboards.tsx"}


def test_the_plan_lists_the_dashboards_with_no_placeholder():
    files = plan("home", year=2026, title="The home book")
    assert files["books/home/dashboards.tsx"] == DASHBOARDS.read_text()
    assert "{{" not in files["books/home/main.beancount"]
    assert '2026-01-01 custom "fava-extension" "fava_dashboards"' in files["books/home/main.beancount"]


def test_fava_dashboards_finds_the_file_of_a_new_book(tmp_path):
    """The extension loads in Fava, and its config path is the dashboards.tsx next to the main file."""
    pytest.importorskip("fava_dashboards")
    from fava.core import FavaLedger

    root = tmp_path / "books"
    assert init(root, year=2026)["ok"]
    ledger = FavaLedger(str(root / "books/personal/main.beancount"))
    ext = ledger.extensions.get_extension("FavaDashboards")
    assert ext is not None and not ledger.errors, ledger.errors
    assert ext.read_ext_config().dashboards_path == root / "books/personal/dashboards.tsx"


@pytest.mark.node
def test_every_panel_renders_on_the_demo_book(tmp_path):
    """The render check (bookbot.dashboards.render) of the demo: every panel runs against a real Fava, no fault."""
    _esbuild_or_skip()
    pytest.importorskip("fava_dashboards")
    from bookbot.dashboards import render

    root = tmp_path / "demo"
    assert init(root, demo=True)["ok"]
    book = root / "books/personal"
    try:
        lines, counts = render.check_books({"personal": (book / "main.beancount", book / "dashboards.tsx")}, tmp_path)
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    assert counts == {"personal": (len(NAMES), counts["personal"][1])} and counts["personal"][1] >= 20
    assert lines == []


# Each panel as the browser draws it: its text, and the cells of its rows.
PANELS = """
const ledger = await ledgerNow(input.time);
const out = {};
for (const d of config.dashboards) {
  for (const p of d.panels) {
    const got = await mount(p.spec, { panel: p, ledger, variables: {} });
    const rows = got.nodes().filter((n) => n.type === "tr" && n.props.onClick);
    const cells = rows.map((r) => r.children.map((c) => textOf(c)));
    const links = [];
    for (let i = 0; i < (input.open || []).includes(p.title) * rows.length; i++) {
      got.nodes().filter((n) => n.type === "tr" && n.props.onClick)[i].props.onClick();
      await got.settle();
      links.push(...got.nodes().filter((n) => n.type === "a").map((n) => n.props.href));
      await got.press("Close");
    }
    const hrefs = got.nodes().filter((n) => n.type === "a").map((n) => n.props.href);
    out[`${d.name} / ${p.title}`] = { text: got.text(), cells, links, hrefs };
    got.leave();
  }
}
answer({ ledger, out, simple: page.classes.has("simple-books") });
"""


def _panels(tmp_path, root, **given) -> dict:
    """Each panel of the book's own dashboards.tsx, against a real Fava that is read-only and has no bookbot."""
    _esbuild_or_skip()
    pytest.importorskip("fava_dashboards")
    from bookbot.dashboards import render

    book = root / "books/personal"
    folder = tmp_path / "driver"
    folder.mkdir()
    try:
        fava = render.FavaProcess([book / "main.beancount"], tmp_path / "panels.log")
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    try:
        slug = fava.slugs({"personal": book / "main.beancount"})["personal"]
        return driver.Pages(folder, book / "dashboards.tsx").run(PANELS, f"{fava.base}/{slug}", **given)
    finally:
        fava.stop()


SPLIT = """
2026-03-02 * "Corner Market" "A split receipt"
  Assets:Bank:Checking  -60.00 USD
  Expenses:Groceries     41.00 USD
  Expenses:Groceries     19.00 USD

2026-03-05 ! "Mystery Shop" ""
  Assets:Bank:Checking         -12.50 USD
  Expenses:Uncategorized         7.50 USD
  Expenses:Uncategorized         5.00 USD
"""
TOP = {"id": "food", "name": "Food page", "panels": [
    {"kind": "top_expenses", "title": "Top", "accounts": ["Expenses"], "window": "all_time"}]}


@pytest.mark.node
def test_two_postings_of_one_transaction_are_two_rows_and_open_the_right_entry(tmp_path):
    from bookbot.dashboards.custom import SaveIn, dashboards_save

    root = tmp_path / "books"
    assert init(root, year=2026, household=True)["ok"]
    with open(root / "books/personal/years/2026.beancount", "a", encoding="utf-8", newline="\n") as f:
        f.write(SPLIT)
    assert dashboards_save(SaveIn(page=TOP, dry_run=False, root=str(root)))["written"]
    entries, errors, _ = loader.load_file(str(root / "books/personal/main.beancount"))
    assert not errors
    ids = {e.payee: hash_entry(e) for e in entries if isinstance(e, data.Transaction)}
    market, shop = ids["Corner Market"], ids["Mystery Shop"]
    names = ("Overview / Largest expenses this month", "More charts / The largest expenses of the month",
             "Food page / Top", "To sort / The lines that wait for you", "Transactions / All transactions")
    out = _panels(tmp_path, root, open=[n.split(" / ")[1] for n in names])["out"]

    def seen(name, *entries):
        found = out[name]
        assert [link.rpartition("/journal/#context-")[2] for link in found["links"]] == list(entries), name
        return found["cells"]

    lines = [["Mar 2, 2026", "Corner Market", "Groceries", "$41.00"], ["Mar 2, 2026", "Corner Market", "Groceries",
             "$19.00"], ["Mar 5, 2026", "Mystery Shop", "Not sorted yet", "$7.50"],
             ["Mar 5, 2026", "Mystery Shop", "Not sorted yet", "$5.00"]]
    for name in names[:2]:
        assert seen(name, market, market, shop, shop) == lines
    assert seen(names[2], market, market, shop, shop) == [
        ["2026-03-02", "Corner Market", "Expenses:Groceries", "$41.00"],
        ["2026-03-02", "Corner Market", "Expenses:Groceries", "$19.00"],
        ["2026-03-05", "Mystery Shop", "Expenses:Uncategorized", "$7.50"],
        ["2026-03-05", "Mystery Shop", "Expenses:Uncategorized", "$5.00"]]
    waits = ["Mar 5, 2026", "Mystery Shop", "Not sorted yet", "-$12.50"]
    assert seen(names[3], shop) == [waits]
    assert seen(names[4], shop, market) == [waits, ["Mar 2, 2026", "Corner Market", "Groceries", "-$60.00"]]


@pytest.mark.node
@pytest.mark.parametrize("household", [False, True])
def test_every_page_of_a_book_with_no_transaction_is_calm(tmp_path, household):
    """fava-dashboards answers "no transactions found" for such a book. The pages still run, and each says in a plain
    sentence that there is nothing yet."""
    from bookbot.dashboards import render

    root = tmp_path / "books"
    assert init(root, year=2026, household=household)["ok"]
    got = _panels(tmp_path, root)
    assert got["ledger"]["ccy"] == "USD" and got["ledger"]["dateFirst"] == got["ledger"]["dateLast"]
    out = got["out"]
    month = r"[A-Z][a-z]{2} \d{4}"
    first = "No transactions yet. Import your first statement to see your numbers here."
    said = {name: panel["text"] for name, panel in out.items()}
    for name, sentence in {
        "Overview / At a glance": first,
        "Overview / Came in and went out, last 12 months": "Nothing came in or went out yet.",
        "Overview / Spending this month by category": f"No spending in {month}.",
        "Overview / Largest expenses this month": f"No spending in {month}.",
        "Money flow / Where the money came from, and where it went": first, "Transactions / All transactions": first,
        "More charts / What you own, what you owe and net worth by month": "No balances yet.",
        "More charts / Accounts now and 12 months ago": "No accounts with a balance yet.",
        "More charts / Spending at a glance": first,
        "More charts / Spending by category, last 12 months": "No spending yet.",
        "More charts / Month by month": "No income or expenses yet.",
        "Accounts / Bank accounts and cash": "No USD account with a balance yet.",
        "Accounts / Cards and loans": "Nothing owed.", "Accounts / Net worth": "No balances yet.",
        "To sort / The lines that wait for you": "Nothing waits. A line shows up here when bookbot does not know its "
                                                 "category.",
    }.items():
        assert re.search(sentence, said[name]), (name, said[name])
    assert {name.split(" / ")[0] for name in out} == set(NAMES)
    book = root / "books/personal"
    lines, counts = render.check_books({"personal": (book / "main.beancount", book / "dashboards.tsx")}, tmp_path)
    assert lines == [] and counts["personal"][0] == len(NAMES)


OTHER_ERRORS = r"""
const [bundle, stub] = process.argv.slice(2);
const href = "http://127.0.0.1:1/x/extension/FavaDashboards/";
globalThis.window = { matchMedia: () => ({ matches: false }), location: { pathname: "/x/", href } };
globalThis.document = { getElementById: () => null };
const reply = (status, body) => new Response(JSON.stringify(body), { status });
let error = "";
globalThis.fetch = async (url) => (String(url).includes("ledger_data") ? reply(500, {})
  : String(url).includes("fine") ? reply(200, { success: true, data: 1 }) : reply(500, { success: false, error }));
await import(stub);
await import(bundle);
const once = globalThis.fetch;
await import(`${bundle}?again`);
const out = { once: once === globalThis.fetch };
for (const [name, url, text] of [
  ["another error", "v2_ledger", "no operating currency specified in the ledger"],
  ["another address", "query?bql=x", "no transactions found"],
  ["no answer of Fava", "v2_ledger?time=2026", "no transactions found"],
  ["no error", "v2_ledger?fine", ""],
]) {
  error = text;
  const r = await fetch(url);
  out[name] = [r.status, await r.json()];
}
console.log(JSON.stringify(out));
"""


@pytest.mark.node
def test_only_the_error_of_an_empty_book_gets_another_answer(tmp_path):
    _esbuild_or_skip()
    from bookbot.dashboards import render

    npx = build.find_npx()
    env = render.render_env(npx)
    bundled = render.bundle(npx, env, tmp_path, "errors", DASHBOARDS)
    script = tmp_path / "errors_run.mjs"
    script.write_text(OTHER_ERRORS, encoding="utf-8", newline="\n")
    done = subprocess.run([render.find_node(npx), str(script), bundled.as_uri(),
                           (render.NODE_DIR / "render_react_stub.mjs").as_uri()], capture_output=True, text=True,
                          timeout=120, env=env, check=False, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr[-2000:]
    empty = [500, {"success": False, "error": "no transactions found"}]
    assert json.loads(done.stdout) == {
        "once": True, "another address": empty, "no answer of Fava": empty,
        "another error": [500, {"success": False, "error": "no operating currency specified in the ledger"}],
        "no error": [200, {"success": True, "data": 1}]}


def test_a_refresh_of_the_pages_keeps_the_custom_pages(tmp_path):
    """docs/dashboards.md: copy the new pages over the file of the book, then save one custom page again."""
    from bookbot.dashboards.custom import SaveIn, dashboards_save

    root = tmp_path / "books"
    assert init(root, year=2026, household=True)["ok"]
    for page in (TOP, {**TOP, "id": "other", "name": "Other page"}):
        dashboards_save(SaveIn(page=page, dry_run=False, root=str(root)))
    file = root / "books/personal/dashboards.tsx"
    with_pages = file.read_bytes()
    assert b"Food page" in with_pages and b"Other page" in with_pages
    shutil.copyfile(DASHBOARDS, file)
    dashboards_save(SaveIn(page=TOP, dry_run=False, root=str(root)))
    assert file.read_bytes() == with_pages


# How the pages look and what they never do


def luminance(color: str) -> float:
    """The relative luminance of WCAG 2.2."""
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.node
def test_each_color_has_enough_contrast_in_light_and_dark(pages):
    """WCAG 2.2 AA: 4.5 for text, 3 for the colors of charts, groups and the borders of fields."""
    themes = pages.run("answer(kit.THEMES);")
    assert contrast("#000000", "#ffffff") == pytest.approx(21) and set(themes) == {"light", "dark"}
    assert (themes["light"]["GOOD"], themes["light"]["ATTENTION"]) == ("#1a7a33", "#8f5600")
    for name, t in themes.items():
        for ground in (t["SURFACE"], t["SOFT"]):
            for text in ("GOOD", "BAD", "ATTENTION", "NEUTRAL", "MUTED", "INK"):
                assert contrast(t[text], ground) >= 4.5, (name, text, ground)
            for part, color in {**t["GROUPS"], "FIELD": t["FIELD"], "FLOW": t["FLOW"]}.items():
                assert contrast(color, ground) >= 3, (name, part, ground)
        assert contrast(t["ON_NEUTRAL"], t["NEUTRAL"]) >= 4.5 and contrast(t["INK"], t["FLOW"]) >= 4.5
        assert len(set(t["GROUPS"].values())) == len(t["GROUPS"]) == 10
    assert luminance(themes["dark"]["ON_NEUTRAL"]) < 0.02  # A pill in dark mode has dark text.


def sources() -> dict[str, str]:
    """The page code with no comments: path from src -> text."""
    return {p.relative_to(SRC).as_posix(): re.sub(r"^\s*//.*|(?<=[;{},)\s])// .*", "", p.read_text(encoding="utf-8"),
                                                  flags=re.M) for p in sorted(SRC.rglob("*.tsx"))}


def test_text_is_at_least_15px_and_what_is_pressed_at_least_44px():
    code = sources()
    sizes = [(name, float(n)) for name, text in code.items() for n in re.findall(r"font-?[sS]ize: (\d+)", text)]
    assert len(sizes) > 20 and [x for x in sizes if x[1] < 15] == []
    style = code["kit/theme.tsx"]
    for rule in ("bb-card", "bb-button", "bb-open", "bb-field", "bb-check", "bb-option", "headerline h3 a"):
        [body] = re.findall(rf"^\.{rule} \{{(.*?)\}}\n", style, re.S | re.M)
        assert "min-height: 44px" in body, rule
    for name, text in code.items():  # A thing to press has one of these classes.
        for tag in re.findall(r"<(?:button|a|select)\b[^>]*", text):
            assert re.search(r'className="bb-(card|button|open|field)', tag), (name, tag)


def test_no_name_is_ever_markup_or_a_style():
    """Each text of the books and of the preferences is text of React. A style takes a color of the theme only."""
    code = sources()
    for name, text in code.items():
        for word in ("dangerouslySetInnerHTML", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                     "eval(", "Function(", 'kind: "html"'):
            assert word not in text, (name, word)
    styles = [(name, s) for name, text in code.items() for s in re.findall(r"style=\{([^}]*)\}", text)]
    assert {s for _, s in styles} == {"inColor(color)", "inColor(age > 14 ? ATTENTION : MUTED)", "onColor(s.color)",
                                      "wide(c)", "size"}
    theme = code["kit/theme.tsx"]
    assert "Object.hasOwn(THEME.GROUPS, name) ? THEME.GROUPS[name] : THEME.GROUPS.gray" in theme
    assert "color: groupColor(g.color)" in code["kit/category-picker.tsx"] and "color: groupColor(g.color)" in code[
        "pages/money-flow.tsx"]


def test_only_the_store_talks_to_bookbot():
    code = sources()
    assert [name for name, text in code.items() if "_bookbot" in text] == ["kit/store.tsx"]
    assert [name for name, text in code.items() if re.search(r"\bfetch\(", text)] == ["kit/store.tsx"]
    assert "commit: true" not in code["kit/tx-modal.tsx"] and "was: {" in code["kit/tx-modal.tsx"]
    assert not any("commit: true" in text for text in code.values()) and "was: {" in code["pages/to-sort.tsx"]


BOOKS = {
    "deficit": """
2026-02-01 * "Pay" ""
  Income:Salary  -100.00 USD
  Assets:Bank:Checking

2026-02-02 * "Rent" ""
  Expenses:Housing  900.00 USD
  Assets:Bank:Checking
""",
    "abroad": """
2026-01-01 open Expenses:Abroad
2026-01-01 open Assets:Travel-Money
2026-01-01 price EUR 1.10 USD

2026-02-01 * "Hotel" ""
  Expenses:Abroad  80.00 EUR
  Assets:Travel-Money

2026-02-03 * "Kiosk" ""
  Expenses:Abroad  5.00 GBP
  Assets:Travel-Money

2026-02-04 * "Market" ""
  Expenses:Groceries  12.00 USD
  Assets:Bank:Checking
""",
    "odd-names": """
2026-02-01 * "<script>alert('x')</script> & \\"Söhne\\" 🐈" "<img src=x onerror=1>"
  Expenses:Groceries  12.00 USD
  Expenses:Dining      3.00 USD
  Assets:Bank:Checking

2026-02-02 * "{b|bold}" "null and undefined are words"
  Income:Salary  -50.00 USD
  Assets:Bank:Checking
""",
}
ODD = """<script>alert("1")</script> 'q' "Q" 🐈 {a|b}"""


@pytest.mark.node
@pytest.mark.parametrize("asked", [False, True])
def test_every_panel_renders_on_an_unusual_book(tmp_path, asked):
    """An empty book, one with a deficit, one with a second currency, and one with odd names, with nobody at /_bookbot/
    and with the answers of bookbot. (The demo has a test of its own.)"""
    _esbuild_or_skip()
    pytest.importorskip("fava_dashboards")
    from bookbot.dashboards import render

    books, answers = {}, {}
    for name, text in {"empty": "", **BOOKS}.items():
        root = tmp_path / name
        assert init(root, name=name, year=2026, household=True, title=f"The {name} book")["ok"]
        book = root / "books" / name
        with open(book / "years/2026.beancount", "a", encoding="utf-8", newline="\n") as f:
            f.write(text.replace("null and undefined are words", "words"))
        books[name] = (book / "main.beancount", book / "dashboards.tsx")
        if asked:
            got = driver.answers_of(root, spending_includes_taxes=name != "deficit")
            if name == "odd-names":  # The preferences refuse such names. The pages do not rest on that.
                got["categories"]["names"] = dict.fromkeys(got["categories"]["names"], ODD)
                got["prefs"]["prefs"]["groups"] = [{**g, "name": ODD, "color": "url(javascript:1)"}
                                                   for g in got["prefs"]["prefs"]["groups"]]
                got["prefs"]["warning"] = ODD
            answers[name] = tmp_path / f"{name}.json"
            answers[name].write_text(json.dumps(got), encoding="utf-8", newline="\n")
    try:
        lines, counts = render.check_books(books, tmp_path, answers=answers)
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    assert lines == [] and set(counts) == set(books)
    assert all(n == (len(NAMES), counts["empty"][1]) for n in counts.values()) and counts["empty"][1] > 20


@pytest.mark.node
@pytest.mark.parametrize("simple", [True, False])
def test_the_simple_view_links_to_no_accounting_page(pages, tmp_path, simple):
    """In the simple view, no element of a page or a dialog leads to the journal, an account, a query or the editor."""
    pytest.importorskip("fava_dashboards")
    from bookbot.dashboards import render

    root = tmp_path / "home"
    assert init(root, demo=True, household=True)["ok"]
    main = root / "books/personal/main.beancount"
    try:
        fava = render.FavaProcess([main], tmp_path / "fava.log")
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    try:
        base = f"{fava.base}/{fava.slugs({'personal': main})['personal']}"
        got = pages.run(PANELS, base, answers=driver.answers_of(root, simple=simple), open=[
            "Largest expenses this month", "Bank accounts and cash", "The lines that wait for you",
            "Accounts now and 12 months ago"])
    finally:
        fava.stop()
    links = [link for panel in got["out"].values() for link in [*panel["links"], *panel["hrefs"]]]
    experts = [link for link in links if re.search(r"/(journal|account|query|editor)/", link)]
    assert got["simple"] is simple and bool(experts) is not simple
    assert any("/journal/#context-" in x for x in experts) is any("/account/" in x for x in experts) is not simple


ROWS = """
const columns = [{ field: "date", headerName: "Date" }, { field: "name", headerName: "Name" },
                 { field: "amount", headerName: "Amount", align: "right" }];
const rows = [["2026-07-10", "CORNER SHOP", "tx-1"], ["2026-07-09", "MIXED MART", "tx-2"]]
  .map(([date, name, entry]) => ({ date, name, entry, amount: "-$42.00" }));
const h = (type, props, ...children) => ({ type, props: props || {}, children });
const spec = kit.table(columns, rows, { open: (r) => () => kit.openView(r.name, () => h("p", null, "Facts"), {}) });
const ui = await mount(() => h("div", null, h(kit.DialogHost, {}), h(kit.Table, spec)), {});
// The elements of the page: a button can have the focus. A press on a cell leaves it at the body of the page.
const dom = (tag, opener) => ({ tag, isConnected: true, dataset: opener ? { opener } : {},
  closest(q) { return q === "[data-opener]" && opener ? this : null; },
  focus() { document.activeElement = this; } });
const body = dom("BODY");
const openers = ui.nodes().filter((n) => n.type === "button" && n.props["data-opener"]);
const buttons = openers.map((n) => dom("BUTTON", n.props["data-opener"]));
document.querySelectorAll = () => buttons;
const lines = () => ui.nodes().filter((n) => n.type === "tr" && n.props.onClick);
const out = [];
for (const i of [1, 0]) {
  for (const leave of ["Close", "Escape"]) {
    document.activeElement = body;
    // The event of a press on the name or the amount: it comes to the row from the cell.
    lines()[i].props.onClick({ target: dom("TD"), currentTarget: { querySelector: (q) => (
      q === "[data-opener]" ? buttons[i] : null) }, preventDefault() {}, stopPropagation() {} });
    await ui.settle();
    const title = ui.title();
    if (leave === "Close") await ui.press("Close");
    else ui.nodes().find((n) => n.type === "dialog").props.onCancel({ preventDefault() {} });
    await ui.settle();
    out.push([title, ui.dialog(), document.activeElement === buttons[i]]);
  }
}
answer(out);
"""


@pytest.mark.node
def test_the_focus_comes_back_to_the_row_when_another_cell_than_the_first_was_pressed(pages):
    assert pages.run(ROWS) == [["MIXED MART", "", True]] * 2 + [["CORNER SHOP", "", True]] * 2


def test_the_style_of_the_simple_view_hides_and_removes_nothing():
    code = sources()["kit/simple-view.tsx"]
    [style] = re.findall(r"const STYLE = `(.*?)`;", code, re.S)
    assert set(re.findall(r"([a-z-]+): ([^;]+);", style)) == {("display", "none"), ("--aside-width", "0px")}
    assert all(line.strip().startswith(("${PAGE}", "}")) for line in style.strip().splitlines())
    assert ":has(#favaDashboardsApp)" in code and "remove(" not in code and "removeChild" not in code
    for part in ("body > aside", "body > header input", "body > header form"):  # What Fava 1.31 has.
        assert part in style


FILTERS = """
const row = (name, date, amount, more = {}) => ({ entry: name + date, name, payee: name, narration: "", bankText: "",
  date, amount, kind: amount < 0 ? "out" : "in", waiting: false, split: false, categories: ["Expenses:Groceries"],
  postings: [{ account: "Assets:Bank", cents: amount }], ...more });
const rows = [row("Café Söhne", "2026-03-05", -1250), row("Corner Market", "2026-03-04", -9900, { split: true,
  categories: ["Expenses:Groceries", "Expenses:Home-Supplies"],
  postings: [{ account: "Liabilities:Card", cents: -9900 },
  { account: "Expenses:Home-Supplies", cents: 1500 }] }), row("Mystery", "2026-02-01", -700, { waiting: true, bankText:
  "MYSTERY 0042" }), row("Pay", "2026-01-31", 100000, { categories: ["Income:Salary"] })];
answer(input.filters.map((f) => list.filtered(rows, f, kit.plainName).map((r) => r.name)));
"""


@pytest.mark.node
def test_the_filters_of_the_transactions(pages):
    every = ["Café Söhne", "Corner Market", "Mystery", "Pay"]
    cases = [({}, every), ({"q": "cafe sohne"}, every[:1]), ({"q": "0042"}, every[2:3]), ({"q": "home supplies"},
             every[1:2]), ({"q": "$12.50"}, every[:1]), ({"q": "15"}, every[1:2]), ({"q": "nothing"}, []),
             ({"category": "Expenses:Home-Supplies"}, every[1:2]), ({"paid": "Liabilities:Card"}, every[1:2]),
             ({"store": "corner market"}, every[1:2]), ({"store": "corner"}, []), ({"from": "2026-02-01"}, every[:3]),
             ({"from": "2026-02-01", "to": "2026-03-04"}, every[1:3]), ({"from": "x"}, every),
             ({"side": "in"}, every[3:]), ({"side": "out"}, every[:3]),
             ({"show": "waiting"}, every[2:3]), ({"show": "split"}, every[1:2]),
             ({"order": "largest"}, ["Pay", "Corner Market", "Café Söhne", "Mystery"]),
             ({"q": "mystery", "show": "split"}, [])]
    assert pages.run(FILTERS, filters=[f for f, _ in cases]) == [want for _, want in cases]


ADDRESS = """
const ledger = await ledgerNow();
const p = await mount(panelOf("Transactions", "All transactions"), { ledger, variables: {} });
const count = () => p.nodes().filter((n) => n.type === "tr" && n.props.onClick).length;
const out = { bookmark: count(), all: 0, address: [] };
await p.press("Show all");
out.all = count();
out.address.push(window.location.search);
await p.type("Show", "waiting");
out.waiting = count();
out.address.push(window.location.search);
await p.type("Search", "1.50");
await new Promise((r) => setTimeout(r, 400));
await p.settle();
out.address.push(window.location.search);
out.steps = page.steps.length;
page.goBack(); // One step: what is typed is no step of its own.
await p.settle();
out.back = [count() === out.all, window.location.search];
answer(out);
"""


@pytest.mark.node
def test_the_filters_are_in_the_address(pages, tmp_path):
    pytest.importorskip("fava_dashboards")
    from bookbot.dashboards import render

    root = tmp_path / "home"
    assert init(root, demo=True, household=True)["ok"]
    main = root / "books/personal/main.beancount"
    try:
        fava = render.FavaProcess([main], tmp_path / "fava.log")
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    try:
        base = f"{fava.base}/{fava.slugs({'personal': main})['personal']}"
        page = f"{base}/extension/FavaDashboards/?dashboard=transactions"
        got = pages.run(ADDRESS, base, href=f"{page}&show=split&category=Expenses%3AGroceries")
    finally:
        fava.stop()
    assert got["bookmark"] == 1 and got["all"] == 100 and got["waiting"] == 5  # 100: the first part of a long list.
    assert got["address"][:2] == ["?dashboard=transactions", "?dashboard=transactions&show=waiting"]
    # The router of fava-dashboards reads a value as JSON: with no quotes, 1.50 would come back as 1.5.
    assert got["address"][2] == "?dashboard=transactions&show=waiting&q=%221.50%22"
    assert got["steps"] == 3 and got["back"] == [True, "?dashboard=transactions"]


@pytest.mark.node
def test_waiting_count_formatters_chart_animation_and_css_vars(pages):
    script = """
const calls = [];
const ledger = {
  query: async (bql) => {
    calls.push(bql);
    return [{ id: "tx-1" }, { id: "tx-2" }, { id: "tx-3" }];
  },
};
const count = await data.waitingCount(ledger);
const emptyCount = await data.waitingCount({ query: async () => [] });
const chart = kit.monthChart({ months: ["2026-01"], series: [], axis: (v) => v, tooltip: (v) => v });
answer({
  count,
  emptyCount,
  calls,
  animation: chart.animation,
  compact: [
    kit.compactMoney("USD", 245900000),
    kit.compactMoney("USD", -0.001),
    kit.compactMoney("POINTS", 1500),
  ],
  units: [
    kit.units("ETH", 0.00000123),
    kit.units("BTC", "0.000000000123456789"),
    kit.units("TOK", "1234.56000000"),
    kit.units("ETH", 0.0000123456, 4),
    kit.units("ETH", 0),
    kit.units("ETH", null),
  ],
});
"""
    got = pages.run(script)
    assert got["count"] == 3 and got["emptyCount"] == 0
    assert len(got["calls"]) == 1 and "SELECT DISTINCT id WHERE" in got["calls"][0]
    assert got["animation"] is False
    assert got["compact"][0] == "$245.9M" and got["compact"][1] == "$0" and "POINTS" in got["compact"][2]
    assert got["units"][0] == "0.00000123 ETH"
    assert got["units"][1] == "0.000000000123456789 BTC"
    assert got["units"][2] == "1,234.56 TOK"
    assert got["units"][3] == "0 ETH"
    assert got["units"][4] == "0 ETH"
    assert got["units"][5] == ""
    theme = sources()["kit/theme.tsx"]
    assert "prefers-color-scheme: dark" in theme
    assert '[data-theme="dark"]' in theme
    assert 'color-scheme: dark' in theme
    assert "--bb-ink:" in theme and "var(--bb-ink)" in theme


@pytest.mark.node
def test_data_color_scheme_semantic_css_vars_and_locale_units(pages):
    # 1. data-color-scheme handling in dark() + CSS rules in theme.tsx.
    scheme_script = """
const h = (type, props, ...children) => ({ type, props: props || {}, children });
const root = document.documentElement;
let sysDark = false;
window.matchMedia = () => ({ matches: sysDark });
const check = (scheme, sys) => {
  sysDark = sys;
  root.dataset = scheme == null ? {} : { colorScheme: scheme };
  return kit.dark();
};
const ui = await mount(() => h(kit.Card, { label: "Cash", value: "$10" }), {});
const cardVal = ui.nodes().find((n) => n.props && n.props.className === "bb-card-value");
const hex = kit.groupColor("orange");
answer({
  schemes: [
    check("dark", false),
    check("light", true),
    check("light dark", false),
    check("light dark", true),
    check(null, true),
  ],
  cardColor: cardVal.props.style.color,
  inColors: [kit.INK, kit.GOOD, kit.BAD, kit.ATTENTION, kit.NEUTRAL, kit.MUTED].map((c) => kit.inColor(c).color),
  onColors: [kit.GOOD, kit.BAD, hex].map((c) => kit.onColor(c).background),
  hex,
});
"""
    got = pages.run(scheme_script)
    assert got["schemes"] == [True, False, False, True, True]
    assert got["cardColor"] == "var(--bb-ink)"
    assert got["inColors"] == ["var(--bb-ink)", "var(--bb-good)", "var(--bb-bad)",
                               "var(--bb-attention)", "var(--bb-neutral)", "var(--bb-muted)"]
    assert got["onColors"] == ["var(--bb-good)", "var(--bb-bad)", got["hex"]]
    assert got["hex"].startswith("#")
    theme = sources()["kit/theme.tsx"]
    assert ':root[data-color-scheme="dark"]' in theme
    assert ':root[data-color-scheme="light"]' in theme
    assert ':root:not([data-theme="light"]):not([data-color-scheme="light"])' in theme
    assert ':not([style*="color-scheme: light dark"])' in theme

    # 2. de-DE locale decimal & grouping separators in units() and groupInt fallback.
    de_script = """
const OrigNF = Intl.NumberFormat;
Intl.NumberFormat = function(locale, opts) { return new OrigNF(locale === undefined ? "de-DE" : locale, opts); };
Intl.NumberFormat.prototype = OrigNF.prototype;
const bundle = await import(process.argv[1]);
const normal = [
  bundle.kit.units("TOK", "1234.56000000"),
  bundle.kit.units("ETH", 0.00000123),
  bundle.kit.units("TOK", "1234567.89"),
];
globalThis.BigInt = () => { throw new Error("no BigInt"); };
const fallback = bundle.kit.units("TOK", "1234567.89");
console.log(JSON.stringify({ normal, fallback }));
"""
    done = subprocess.run([pages.node, "--input-type=module", "-e", de_script, pages.bundle.as_uri()],
                          cwd=pages.tmp, capture_output=True, text=True, timeout=60, env=pages.env, check=False,
                          encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr[-2000:]
    de = json.loads(done.stdout)
    assert de["normal"] == ["1.234,56 TOK", "0,00000123 ETH", "1.234.567,89 TOK"]
    assert de["fallback"] == "1.234.567,89 TOK"
