"""The starter dashboards: `bookbot init` writes them and turns them on, and the shipped bundle is the build of its
sources (bookbot/starter/dashboards/src). The users of bookbot need no Node: only the maintainers rebuild."""

import ast
import json
import os
import re
import shutil
import subprocess
from typing import NoReturn

import pytest
from beancount import loader
from beancount.core import data
from beancount.core.compare import hash_entry

from bookbot.dashboards import build
from bookbot.starter import DASHBOARDS, build_dashboards, init, plan

IMPORT_RE = re.compile(r"""^\s*import\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]""", re.MULTILINE)
NAMES = ["Overview", "Net worth", "Spending", "Income and expenses", "Cash and cards", "Review"]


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


# The panels as the browser gets them: the data grid keeps one row for each id, and the date of a row is a link.
PANELS = r"""
const [bundle, base, stub] = process.argv.slice(2);
const href = `${base}/extension/FavaDashboards/`;
globalThis.window = { matchMedia: () => ({ matches: false }), location: { pathname: new URL(href).pathname, href } };
globalThis.document = { getElementById: () => null };
await import(stub);
const config = (await import(bundle)).default;
const getJson = async (url) => {
  const body = await (await fetch(url)).json();
  if (!body.success) throw new Error(body.error);
  return body.data;
};
const ledgerData = (await getJson(`${href}v2_ledger`)).ledgerData;
const query = async (bql) => (await getJson(`${href}query?${new URLSearchParams({ bql })}`)).result;
const ledger = { ...ledgerData, urlFor: (u) => u, query };
const cell = (column, row) => {
  if (!column.renderCell) return "";
  const value = row[column.field];
  return column.renderCell({ row, value, formattedValue: value })?.props?.href || "";
};
const out = {};
for (const d of config.dashboards) {
  for (const p of d.panels) {
    const r = await p.spec({ panel: p, ledger, variables: {} });
    const rows = p.kind === "table" ? r.rows.map((row) => ({ ...row, link: cell(r.columns[0], row) })) : null;
    out[`${d.name} / ${p.title}`] = rows || (p.kind === "html" ? r : r.title?.text || "a chart");
  }
}
console.log(JSON.stringify({ ledgerData, out }));
"""


def _panels(tmp_path, root) -> dict:
    """Each panel of the book's dashboards: the rows of a table (with the link of the first cell), or its text."""
    _esbuild_or_skip()
    pytest.importorskip("fava_dashboards")
    from bookbot.dashboards import render

    book = root / "books/personal"
    npx = build.find_npx()
    env = {**render.render_env(npx), "LC_ALL": "en_US.UTF-8", "LANG": "en_US.UTF-8"}
    try:
        fava = render.FavaProcess([book / "main.beancount"], tmp_path / "panels.log")
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    try:
        slug = fava.slugs({"personal": book / "main.beancount"})["personal"]
        bundled = render.bundle(npx, env, tmp_path, "panels", book / "dashboards.tsx")
        script = tmp_path / "panels_run.mjs"
        script.write_text(PANELS, encoding="utf-8", newline="\n")
        done = subprocess.run([render.find_node(npx), str(script), str(bundled), f"{fava.base}/{slug}",
                               str(render.NODE_DIR / "render_react_stub.mjs")], capture_output=True, text=True,
                              timeout=300, env=env, check=False, encoding="utf-8", errors="replace")
    finally:
        fava.stop()
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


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
    out = _panels(tmp_path, root)["out"]

    def seen(name, *fields):
        rows = out[name]
        assert [r["id"] for r in rows] == list(range(len(rows))), name  # One id for each row: the grid shows all.
        for r in rows:
            assert r["link"].endswith(f"/journal/#context-{r['entry']}"), r
        return [tuple(r[f] for f in fields) for r in rows]

    lines = [("2026-03-02", 41, "Expenses:Groceries", market), ("2026-03-02", 19, "Expenses:Groceries", market),
             ("2026-03-05", 7.5, "Expenses:Uncategorized", shop), ("2026-03-05", 5, "Expenses:Uncategorized", shop)]
    for name in ("Overview / Largest expenses this month", "Spending / The largest expenses of the month"):
        assert seen(name, "date", "amount", "account", "entry") == lines
    assert seen("Food page / Top", "date", "value", "account", "entry") == lines
    assert seen("Review / The waiting lines", "date", "amount", "categories", "entry") == [
        ("2026-03-05", -12.5, "Expenses:Uncategorized", shop)]


@pytest.mark.node
@pytest.mark.parametrize("household", [False, True])
def test_every_page_of_a_book_with_no_transaction_is_calm(tmp_path, household):
    """fava-dashboards answers "no transactions found" for such a book. The pages still run, and each says in a plain
    sentence that there is nothing yet."""
    from bookbot.dashboards import render

    root = tmp_path / "books"
    assert init(root, year=2026, household=household)["ok"]
    got = _panels(tmp_path, root)
    assert got["ledgerData"]["ccy"] == "USD" and got["ledgerData"]["dateFirst"] == got["ledgerData"]["dateLast"]
    out = got["out"]
    month = r"[A-Z][a-z]{2} \d{4}"
    first = "No transactions yet. Import your first statement to see your numbers here."
    said = {name: text if isinstance(text, str) else text[0]["text"] for name, text in out.items()}
    for name, sentence in {
        "Overview / At a glance": first, "Overview / Net worth by month": "No balances yet.",
        "Overview / Spending this month by category": f"No spending in {month}.",
        "Overview / Largest expenses this month": f"No spending in {month}.",
        "Net worth / Assets, liabilities and net worth by month": "No balances yet.",
        "Net worth / Accounts now and 12 months ago": "No accounts with a balance yet.",
        "Spending / Spending at a glance": first, "Spending / Spending by category, last 12 months": "No spending yet.",
        "Income and expenses / Month by month": "No income or expenses yet.",
        "Cash and cards / Cash accounts": "No USD account with a balance yet.",
        "Review / The waiting lines": "Nothing waits. A line shows up here when bookbot does not know its category.",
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
