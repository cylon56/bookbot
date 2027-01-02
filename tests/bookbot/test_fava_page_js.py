"""The script of the Bookbot page, run in Node with a small stand-in for the browser and for Fava.

- It calls the endpoints through the API that Fava gives it (ctx.api). Fava can run under a URL prefix (`fava --prefix
  /books`); ctx.api knows the base URL of the book, so the page must not build URLs itself.
- It groups the buttons into "Check & view" and "Make changes", with plain-English labels, a visible <label> for each
  required box and a visible hint for each button.
- It shows a result in plain words first (summary, changes, warnings, problems), the JSON in <details>.
- A real write asks for the word in a form on the page (Cancel first, Escape cancels, Confirm only with the exact
  word), never with window.prompt. Writes off: a preview only.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import NoReturn

import pytest

from bookbot.dashboards import build

SCRIPT = Path(__file__).resolve().parents[2] / "bookbot" / "fava" / "BookbotOps.js"
TEMPLATE = SCRIPT.parent / "templates" / "BookbotOps.html"

# The stand-in for the browser: elements with children, attributes, listeners and focus. window.prompt throws: the
# page must never call it. find(root, test) walks the tree.
DOM = r"""
const calls = [];
const fetched = [];
globalThis.focused = null;
function element(tag) {
  return {
    tag, children: [], listeners: {}, attrs: {}, value: "", disabled: false, _text: "",
    get textContent() { return this.children.length ? this.children.map((c) => c.textContent).join(" ") : this._text; },
    set textContent(v) { this._text = String(v); this.children = []; },
    replaceChildren(...kids) { this.children = kids; },
    append(...kids) { this.children.push(...kids); },
    addEventListener(kind, fn) { this.listeners[kind] = fn; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    focus() { globalThis.focused = this; },
    style: {},
  };
}
const nodes = {};
for (const id of ["bookbot-read", "bookbot-write", "bookbot-confirm", "bookbot-result", "bookbot-write-hint"]) {
  nodes[id] = element("div");
}
globalThis.window = { location: { pathname: "/books/example/extension/BookbotOps/" },
                      prompt: () => { throw new Error("window.prompt was called"); } };
globalThis.document = { getElementById: (id) => nodes[id], createElement: (tag) => element(tag) };
globalThis.fetch = async (url) => { fetched.push(String(url)); return { status: 404, json: async () => ({}) }; };
function all(node, test, found = []) {
  if (test(node)) found.push(node);
  for (const child of node.children || []) all(child, test, found);
  return found;
}
const find = (node, test) => all(node, test)[0];
const button = (node, text) => find(node, (n) => n.tag === "button" && n.textContent === text);
function api(listing, answer) {
  return { api: {
    async request(endpoint, method, params, body, output) {
      calls.push({ endpoint, method, body: body ?? null, output: output ?? "json" });
      const data = endpoint === "operations" ? listing : answer(body);
      return output === "raw" ? { status: 200, json: async () => data } : data;
    },
    async get(endpoint, params) { return this.request(endpoint, "GET", params); },
  } };
}
const mod = (await import(process.argv[1])).default;
const out = nodes["bookbot-result"];
"""


def _no_node(why: str) -> NoReturn:
    """Skip, or fail with BOOKBOT_REQUIRE_NODE=1 (the CI jobs that have Node): no such test is skipped unseen."""
    if os.environ.get("BOOKBOT_REQUIRE_NODE") == "1":
        pytest.fail(f"BOOKBOT_REQUIRE_NODE=1, but {why}")
    pytest.skip(why)


def node_or_skip() -> str:
    if os.environ.get("BOOKBOT_NO_NODE") == "1":
        _no_node("BOOKBOT_NO_NODE is set")
    npx = build.find_npx()
    node = shutil.which("node") or (str(Path(npx).with_name("node")) if npx else None)
    if not node or not Path(node).exists():
        _no_node("node is not available here")
    return node


def page(body: str, dom: str = DOM) -> dict:
    node = node_or_skip()
    done = subprocess.run([node, "--input-type=module", "-e", dom + body, SCRIPT.as_uri()], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_template_has_the_groups_and_a_polite_live_region():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert 'id="bookbot-result" role="status" aria-live="polite"' in html
    assert "Check &amp; view" in html and "Make changes" in html
    for box in ("bookbot-read", "bookbot-write", "bookbot-confirm", "bookbot-write-hint"):
        assert f'id="{box}"' in html


@pytest.mark.node
def test_the_page_calls_the_endpoints_through_ctx_api_under_a_prefix_and_answers_in_plain_words():
    seen = page(r"""
const listing = { ok: true, writes: false, operations: [
  { name: "check.all", ui: "Run all checks", help: "Run the checks.", writes: false, confirm: "" }] };
const ctx = api(listing, (body) => ({ ok: true, results: [{ book: "personal", check: "load", ok: true, detail: "0" },
                                                           { book: "personal", check: "locks", ok: true, detail: "" }],
                                      warnings: ["a hook can answer the question"] }));
await mod.onExtensionPageLoad(ctx);
const read = nodes["bookbot-read"];
await button(read, "Check my books").listeners.click();
const details = find(out, (n) => n.tag === "details");
console.log(JSON.stringify({ calls, fetched, result: out.textContent, busy: out.attrs["aria-busy"],
  summary: find(details, (n) => n.tag === "summary").textContent,
  json: find(details, (n) => n.tag === "pre").textContent,
  hint: nodes["bookbot-write-hint"].textContent }));
""")
    assert seen["fetched"] == []  # No URL that the page built itself (it would be /books/extension/..., wrong).
    assert [(c["endpoint"], c["method"]) for c in seen["calls"]] == [("operations", "GET"), ("run", "POST")]
    assert seen["calls"][1]["body"] == {"name": "check.all", "input": {}, "confirm": "", "surface": "ui"}
    assert seen["result"].startswith("Check my books: done All 2 checks passed.")
    assert "Warnings a hook can answer the question" in seen["result"]
    assert seen.get("busy") is None  # No aria-busy: a screen reader reads "Working on it" and the result.
    assert seen["summary"] == "Technical details (JSON)" and json.loads(seen["json"])["ok"] is True
    assert seen["hint"] == "Nothing on this page changes your books."


@pytest.mark.node
def test_groups_visible_labels_and_hints_and_a_preview_only_write_when_writes_are_off():
    """task.run needs `name`: a visible <label> and a box. Before, its button sent {dry_run: true} and always failed
    with "name: Field required". A list field cannot be typed: no button."""
    seen = page(r"""
const listing = { ok: true, writes: false, operations: [
  { name: "check.all", ui: "Run all checks", help: "Run the checks.\nMore.", writes: false, confirm: "",
    required: [], input: { properties: {} } },
  { name: "task.run", ui: "Run task", help: "Run one task.", writes: true, confirm: "",
    required: ["name"], input: { required: ["name"], properties: { name: { type: "string", title: "Name",
                                                                           description: "the id of the task" } } } },
  { name: "x.list", ui: "Needs a list", help: "A list field.", writes: false, confirm: "",
    input: { required: ["ids"], properties: { ids: { type: "array", title: "Ids" } } } }] };
const ctx = api(listing, (body) => ({ ok: true, previews: ["2026-01-02 Shop 5.00 USD -> Expenses:Food",
                                                           { step: "card", new: 2 }] }));
await mod.onExtensionPageLoad(ctx);
const read = nodes["bookbot-read"], write = nodes["bookbot-write"];
const shape = (box) => box.children.map((r) => r.children.map((k) => [k.tag, k.textContent || k.placeholder || ""]));
const label = find(write, (n) => n.tag === "label");
const box = find(write, (n) => n.tag === "input");
const runTask = button(write, "Run task (preview only)");
const hint = find(write, (n) => n.tag === "p");
await runTask.listeners.click();  // The box is empty: no request, and the focus goes to the box.
const empty = out.textContent;
const emptyFocus = globalThis.focused === box;
const before = calls.length;
box.value = "  build  ";
await runTask.listeners.click();
console.log(JSON.stringify({ read: shape(read), write: shape(write), empty, emptyFocus, before, calls,
  labelFor: label.htmlFor, boxId: box.id, described: runTask.attrs["aria-describedby"], hintId: hint.id,
  boxDescribed: box.attrs["aria-describedby"], result: out.textContent,
  writeHint: nodes["bookbot-write-hint"].textContent }));
""")
    assert seen["read"] == [[["button", "Check my books"], ["p", "Run the checks."]]]
    assert seen["write"] == [[["label", "Name "], ["input", "name"], ["button", "Run task (preview only)"],
                              ["p", "Run one task. the id of the task"]]]
    assert seen["labelFor"] == seen["boxId"] and seen["described"] == seen["hintId"] == seen["boxDescribed"]
    assert seen["empty"] == "Run task: type the name first" and seen["emptyFocus"] and seen["before"] == 1
    assert seen["calls"][-1]["body"] == {"name": "task.run", "input": {"name": "build", "dry_run": True},
                                         "confirm": "", "surface": "ui"}
    assert seen["result"].startswith("Run task: a preview only — nothing changed (writes are off on this page)")
    assert "What it would change 2026-01-02 Shop 5.00 USD -> Expenses:Food card: 2 new lines" in seen["result"]
    assert seen["writeHint"].startswith("Writes are off on this page: these buttons show a preview only")


@pytest.mark.node
def test_a_dry_run_call_that_ran_is_the_result_and_asks_no_word():
    """A task that does not write runs at once, also on the dry-run call: the answer has `ran: true`. Before, the page
    showed it as a dry run and asked for the word, and the second call ran the task again."""
    seen = page(r"""
const listing = { ok: true, writes: true, operations: [
  { name: "task.run", ui: "Run task", help: "Run one task.", writes: true, confirm: "RUN",
    required: ["name"], input: { required: ["name"], properties: { name: { type: "string", title: "Name" } } } },
  { name: "x.pick", ui: "Pick", help: "Pick a count.", writes: false, confirm: "",
    required: ["count"], input: { required: ["count"], properties: { count: { type: "integer", title: "Count" } } } }] };
const ctx = api(listing, (body) => body.name === "task.run"
  ? { ok: true, ran: true, dry_run: true, command: "make report", exit_code: 0 } : { ok: true, count: body.input.count });
await mod.onExtensionPageLoad(ctx);
const taskBox = find(nodes["bookbot-write"], (n) => n.tag === "input");
const countBox = find(nodes["bookbot-read"], (n) => n.tag === "input");
taskBox.value = "report";
await button(nodes["bookbot-write"], "Run task").listeners.click();
const ran = { result: out.textContent, runs: calls.filter((c) => c.endpoint === "run").length,
              form: nodes["bookbot-confirm"].children.length };
countBox.value = "1.5";
await button(nodes["bookbot-read"], "Pick").listeners.click();
const half = out.textContent;
const before = calls.length;
countBox.value = "3";
await button(nodes["bookbot-read"], "Pick").listeners.click();
console.log(JSON.stringify({ ran, half, before, last: calls[calls.length - 1], result: out.textContent,
  writeHint: nodes["bookbot-write-hint"].textContent }));
""")
    assert seen["ran"]["runs"] == 1 and seen["ran"]["form"] == 0  # One call, no word asked: it ran once.
    assert seen["ran"]["result"].startswith("Run task: done") and "preview" not in seen["ran"]["result"]
    # An integer field: 1.5 is refused before any request, 3 is sent as a number.
    assert seen["half"] == "Pick: count is a whole number"
    assert seen["before"] == 2  # The listing and the task: 1.5 sent nothing.
    assert seen["last"]["body"]["input"] == {"count": 3}
    assert seen["result"].startswith("Pick: done")
    assert seen["writeHint"].startswith("Each change shows a preview first. Nothing changes until you type its word")


@pytest.mark.node
def test_a_real_write_asks_for_the_word_in_an_accessible_form_that_cancels_by_default():
    seen = page(r"""
const listing = { ok: true, writes: true, operations: [
  { name: "pipeline.run", ui: "Refresh", help: "Run the refresh.", writes: true, confirm: "REFRESH",
    required: [], input: { properties: {} } }] };
const ctx = api(listing, (body) => body.input.dry_run
  ? { ok: true, dry_run: true, summary: "Dry run: nothing changed. A real run would run card." }
  : { ok: true, dry_run: false, summary: "Ran card. 2 new lines." });
await mod.onExtensionPageLoad(ctx);
const write = nodes["bookbot-write"], box = nodes["bookbot-confirm"];
const refresh = button(write, "Refresh now");
const runs = () => calls.filter((c) => c.endpoint === "run");
const settle = () => new Promise((r) => setTimeout(r, 10));
const hintOf = (form, input) => find(form, (n) => n.id === input.attrs["aria-describedby"]).textContent;

// 1. A click: the preview, then a form. The focus is in the box; Confirm is off.
let pending = refresh.listeners.click();
await settle();
let form = box.children[0];
const input = find(form, (n) => n.tag === "input");
const label = find(form, (n) => n.tag === "label");
const title = find(form, (n) => n.tag === "h3");
const first = { preview: out.textContent, title: title.textContent, labelled: form.attrs["aria-labelledby"] === title.id,
  label: label.textContent, labelFor: label.htmlFor === input.id, focused: globalThis.focused === input,
  disabled: button(form, "Confirm").attrs["aria-disabled"], pageOff: refresh.disabled, hint: hintOf(form, input),
  buttons: all(form, (n) => n.tag === "button").map((b) => [b.textContent, b.type]) };
// 2. A wrong word: Confirm stays off, a submit sends nothing.
input.value = "refresh";
input.listeners.input();
const stillOff = button(form, "Confirm").attrs["aria-disabled"];
form.listeners.submit({ preventDefault() {} });  // Enter with a wrong word: it submits, and says why not.
const wrong = { runs: runs().length, hint: hintOf(form, input),
                alert: find(form, (n) => n.id === input.attrs["aria-describedby"]).attrs.role };
// 3. Escape cancels: nothing more is sent, the form goes, the focus goes back to the button.
form.listeners.keydown({ key: "Escape", preventDefault() {} });
await pending;
const escaped = { runs: runs().length, result: out.textContent, form: box.children.length,
                  back: globalThis.focused === refresh, pageOn: refresh.disabled === false };
// 4. Again, with Cancel.
pending = refresh.listeners.click();
await settle();
button(box.children[0], "Cancel").listeners.click();
await pending;
const cancelled = { runs: runs().length, result: out.textContent };
// 5. Again, with the word.
pending = refresh.listeners.click();
await settle();
form = box.children[0];
const typed = find(form, (n) => n.tag === "input");
typed.value = " REFRESH ";
typed.listeners.input();
const on = button(form, "Confirm").attrs["aria-disabled"] === "false";
form.listeners.submit({ preventDefault() {} });
await pending;
console.log(JSON.stringify({ first, stillOff, wrong, escaped, cancelled, on, last: runs()[runs().length - 1].body,
  count: runs().length, result: out.textContent, form: box.children.length }));
""")
    first = seen["first"]
    assert first["preview"].startswith("Refresh now: a preview — nothing has changed yet")
    assert first["title"] == "Confirm: Refresh now" and first["labelled"] and first["labelFor"] and first["focused"]
    assert first["label"] == "To make this change, type REFRESH" and first["disabled"] == "true"
    assert first["pageOff"] is True  # The buttons of the page are off while the form asks.
    assert first["buttons"] == [["Cancel", "button"], ["Confirm", "submit"]]  # Cancel first: the safe choice.
    assert first["hint"] == "Press Escape or Cancel to change nothing — nothing changes unless you type REFRESH."
    assert seen["stillOff"] == "true" and seen["wrong"]["runs"] == 1 and "That is not REFRESH" in seen["wrong"]["hint"]
    assert seen["wrong"]["alert"] == "alert"
    assert seen["escaped"] == {"runs": 1, "result": "Refresh now: cancelled. Nothing changed.", "form": 0,
                               "back": True, "pageOn": True}
    assert seen["cancelled"] == {"runs": 2, "result": "Refresh now: cancelled. Nothing changed."}
    assert seen["on"] is True and seen["count"] == 4 and seen["form"] == 0
    assert seen["last"] == {"name": "pipeline.run", "input": {"dry_run": False}, "confirm": "REFRESH",
                            "surface": "ui"}
    assert seen["result"].startswith("Refresh now: done Ran card. 2 new lines.")


@pytest.mark.node
def test_a_second_click_while_the_form_asks_does_nothing():
    seen = page(r"""
const listing = { ok: true, writes: true, operations: [
  { name: "pipeline.run", ui: "Refresh", help: "Run the refresh.", writes: true, confirm: "REFRESH",
    required: [], input: { properties: {} } }] };
const ctx = api(listing, (body) => ({ ok: true, dry_run: true, summary: "Dry run: nothing changed." }));
await mod.onExtensionPageLoad(ctx);
const refresh = button(nodes["bookbot-write"], "Refresh now");
const one = refresh.listeners.click();
await new Promise((r) => setTimeout(r, 10));
await refresh.listeners.click();  // Off: the form is open. Nothing is sent.
const forms = nodes["bookbot-confirm"].children.length;
const runs = calls.filter((c) => c.endpoint === "run").length;
nodes["bookbot-confirm"].children[0].listeners.keydown({ key: "Escape" });
await one;
console.log(JSON.stringify({ forms, runs, result: out.textContent, on: refresh.disabled }));
""")
    assert seen == {"forms": 1, "runs": 1, "result": "Refresh now: cancelled. Nothing changed.", "on": False}


@pytest.mark.node
def test_buttons_are_off_while_a_run_is_in_flight_and_a_stale_answer_is_not_shown():
    seen = page(r"""
const listing = { ok: true, writes: false, operations: [
  { name: "check.all", ui: "Run all checks", help: "Run the checks.", writes: false, confirm: "" },
  { name: "books.list", ui: "Books", help: "The books.", writes: false, confirm: "" }] };
let release;
const slow = new Promise((r) => { release = r; });
const ctx = api(listing, (body) => body.name === "check.all" ? slow.then(() => ({ ok: true, summary: "OLD" }))
                                                         : { ok: true, books: [] });
await mod.onExtensionPageLoad(ctx);
const check = button(nodes["bookbot-read"], "Check my books");
const books = button(nodes["bookbot-read"], "My books");
const first = check.listeners.click();
await new Promise((r) => setTimeout(r, 10));
const during = { check: check.disabled, books: books.disabled, aria: books.attrs["aria-disabled"],
                 text: out.textContent };
await books.listeners.click();  // Off: nothing is sent.
const sent = calls.filter((c) => c.endpoint === "run").length;
// The page loads again (Fava moved to another page and back): the old answer must not show.
await mod.onExtensionPageLoad(ctx);
out.replaceChildren();
release();
await first;
await new Promise((r) => setTimeout(r, 10));
console.log(JSON.stringify({ during, sent, after: out.textContent }));
""")
    assert seen["during"] == {"check": True, "books": True, "aria": "true", "text": "Working on it: Check my books…"}
    assert seen["sent"] == 1 and "OLD" not in seen["after"]


def shape(result: str) -> dict:
    """The plain words and the state of the details for one answer of a read button."""
    return page(r"""
const listing = { ok: true, writes: false, operations: [
  { name: "x.read", ui: "Read it", help: "Read.", writes: false, confirm: "" }] };
const ctx = api(listing, () => (RESULT));
await mod.onExtensionPageLoad(ctx);
await button(nodes["bookbot-read"], "Read it").listeners.click();
const details = find(out, (n) => n.tag === "details");
console.log(JSON.stringify({ result: out.textContent, open: details.open === true }));
""".replace("RESULT", result))


@pytest.mark.node
@pytest.mark.parametrize("result, words", [
    ('{ ok: true, books: [{ id: "personal", entity: "The personal book", closed_upto: 2024, load_errors: 0 }] }',
     ["1 book:", "The personal book (personal), closed up to 2024"]),
    ('{ ok: false, running: false, steps: {}, note: "no run recorded: no status file on this machine" }',
     ["Read it: could not finish no run recorded: no status file on this machine"]),
    ('{ ok: true, locks: [{ book: "personal", kind: "year", period: "2024", locked_on: "2025-04-15", holds: true }] }',
     ["1 closed period:", "2024 (year, personal), closed on 2025-04-15"]),
    ('{ ok: true, due: [{ step: "card", reason: "never ran" }], not_due: 2, gaps: [], stale: [] }',
     ["1 step is due:", "card: never ran", "2 steps are not due yet."]),
    ('{ ok: true, tasks: [] }', ["No task is set up"]),
    ('{ ok: true, plugins: [{ name: "csv", status: "ok", summary: "CSV exports" }], problems: [] }',
     ["1 plugin:", "csv (ok): CSV exports"]),
    ('{ ok: true, differences: [] }', ["The closed years match the snapshot."]),
    ('{ ok: false, differences: ["personal 2024: the digest changed"] }', ["Problems personal 2024: the digest"]),
    ('{ ok: true, year: 2026, totals: [{ book: "personal", month: "all", rule: 3, learned: 0, decided: 1, '
     'waiting: 0, other: 0, share: 0.75 }], months: [] }', ["personal in 2026: 75% sorted by a rule (4 lines"]),
    ('{ ok: true, count: 1, summary: "1 line waits.", items: [{ date: "2026-01-02", payee: "Shop", amount: "-5.00", '
     'currency: "USD" }] }', ["1 line waits.", "2026-01-02 Shop: -5.00 USD"]),
    ('{ ok: true, changes: [{ date: "2026-12-13", subject: "Decide 2 lines" }], can_undo: true }',
     ["1 recent change.", "The latest: 2026-12-13 Decide 2 lines"]),
    ('{ ok: false, commits: 3, violations: [{ commit: "abc", subject: "init", paths: ["a", "b"] }] }',
     ["3 commits checked.", "abc init: it changed 2 files"]),
    ('{ ok: true, summary: "6 starter pages and 1 custom page.", pages: [{ id: "overview", name: "Overview", '
     'kind: "starter", panels: 0 }, { id: "travel", name: "Travel", kind: "custom", panels: 2, '
     'description: "2 panels: a total, a monthly trend" }] }',
     ["2 dashboard pages, 1 of your own:", "Travel (travel): 2 panels: a total, a monthly trend"]),
    ('{ ok: true, mappings: [{ step: "card", connector: "csv", mappings_file: "books/p/rules/mappings.yaml", '
     'accounts: { A: "Assets:Bank" }, categories: {}, ignore_accounts: [], file_accounts: { B: "Assets:Cash" }, '
     'file_categories: { Food: "Expenses:Food" }, file_ignore_accounts: ["Old"] }] }',
     ["1 import step:", "card (csv): 2 accounts mapped, 1 category, 1 skipped; editable mappings in "
                        "books/p/rules/mappings.yaml"]),
    ('{ ok: true, mappings: [] }', ["No import step is set up yet."]),
    ('{ ok: true, summary: "2 export file(s) in inbox (1 CSV, 1 OFX), 5 line(s) in all.", warnings: [], files: ['
     '{ path: "inbox/card/dec.csv", kind: "csv", rows: 3, date_min: "2026-11-28", date_max: "2026-12-15", '
     'suggested_presets: ["chase-card"], account_keys: [] }, { path: "inbox/bank/stmt.qfx", kind: "ofx", rows: 2, '
     'date_min: "2026-11-28", date_max: "2026-12-15", suggested_presets: [], account_keys: ["card-4321"] }] }',
     ["2 export file(s) in inbox", "2 export files:",
      "inbox/card/dec.csv (csv): 3 lines from 2026-11-28 to 2026-12-15; presets that read it: chase-card",
      "inbox/bank/stmt.qfx (ofx): 2 lines from 2026-11-28 to 2026-12-15; accounts: card-4321"]),
    ('{ ok: true, currency: "USD", period_label: "2025", period_status: "Locked (verified)", waiting_count: 2, '
     'income_statement: { income: [], expenses: [], income_total: "100.00", expenses_total: "40.00", '
     'net_income: "60.00" }, monthly_spending: { grand_total: "30.00", taxes_total: "10.00" }, '
     'balance_sheet: { as_of: "2025-12-31", assets_total: "500.00", liabilities_total: "20.00", net_worth: "480.00", '
     'unpriced_holdings: [{ account: "Assets:Invest", commodity: "HOOL", units: "5" }] }, '
     'tagged_items: [{ date: "2025-03-12", payee: "Clinic", amount: "120.00", currency: "USD", tags: ["medical"] }] }',
     ["2025: Locked (verified).", "Income 100.00 USD, expenses 40.00 USD, net income 60.00 USD.",
      "Spending 30.00 USD (taxes apart); taxes 10.00 USD.", "net worth 480.00 USD",
      "Not counted (no price): 5 HOOL in Assets:Invest.", "2 lines wait for a decision",
      "2025-03-12 Clinic: 120.00 USD (#medical)", "bookbot export --out FOLDER"]),
])
def test_each_read_button_gets_plain_words(result, words):
    seen = shape(result)
    for w in words:
        assert w in seen["result"], (w, seen["result"])
    assert seen["open"] is False


@pytest.mark.node
def test_an_answer_with_no_plain_words_opens_its_details():
    seen = shape('{ ok: true, something: { new: [1, 2] } }')
    assert seen["open"] is True and seen["result"].startswith("Read it: done Technical details (JSON)")


@pytest.mark.node
def test_a_failed_check_is_a_problem_in_plain_words_and_an_old_template_still_works():
    """The page of an older template has one box, bookbot-buttons, and no groups: the buttons go there."""
    dom = DOM.replace('"bookbot-read", "bookbot-write", "bookbot-confirm", ', '"bookbot-buttons", ')
    seen = page(r"""
const listing = { ok: true, writes: false, operations: [
  { name: "check.all", ui: "Run all checks", help: "Run the checks.", writes: false, confirm: "" }] };
const ctx = api(listing, () => ({ ok: false, results: [{ book: "personal", check: "load", ok: false,
                                                          detail: "2 errors" }] }));
await mod.onExtensionPageLoad(ctx);
await button(nodes["bookbot-buttons"], "Check my books").listeners.click();
console.log(JSON.stringify({ result: out.textContent }));
""", dom)
    assert seen["result"].startswith("Check my books: could not finish Problems personal load: 2 errors")


SIDEPANE_DOM = r"""
const styles = [];
const docListeners = {};
const queries = new Map();
globalThis.focused = null;
function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (c) => set.add(c),
    remove: (c) => set.delete(c),
    contains: (c) => set.has(c),
    list: () => [...set],
  };
}
function element(tag, classes = []) {
  const node = {
    tag, children: [], listeners: {}, attrs: {}, value: "", disabled: false, _text: "", id: "",
    classList: makeClassList(classes), removed: false,
    get textContent() { return this.children.length ? this.children.map((c) => c.textContent).join(" ") : this._text; },
    set textContent(v) { this._text = String(v); this.children = []; },
    replaceChildren(...kids) { this.children = kids; },
    append(...kids) { this.children.push(...kids); },
    appendChild(child) {
      this.children.push(child);
      if (child.tag === "style") styles.push(child);
      return child;
    },
    remove() {
      this.removed = true;
      const idx = styles.indexOf(this);
      if (idx >= 0) styles.splice(idx, 1);
    },
    addEventListener(kind, fn) { this.listeners[kind] = fn; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    focus() { globalThis.focused = this; globalThis.document.activeElement = this; },
    contains(other) { return other === this || this.children.some((c) => c && c.contains && c.contains(other)); },
    style: {},
  };
  return node;
}
const nodes = {};
for (const id of ["bookbot-read", "bookbot-write", "bookbot-confirm", "bookbot-result", "bookbot-write-hint"]) {
  nodes[id] = element("div");
}
const head = element("head");
globalThis.window = { location: { pathname: "/books/example/extension/BookbotOps/" },
                      prompt: () => { throw new Error("window.prompt was called"); } };
globalThis.document = {
  head,
  activeElement: null,
  getElementById: (id) => styles.find((s) => s.id === id) || nodes[id] || null,
  createElement: (tag) => element(tag),
  querySelector: (sel) => queries.get(sel) || null,
  addEventListener: (kind, fn) => { docListeners[kind] = fn; },
};
function uiCtx(answer) {
  return { api: { async get(endpoint) {
    if (endpoint === "ui_config") return typeof answer === "function" ? answer() : answer;
    return { ok: true, writes: false, operations: [] };
  } } };
}
const mod = (await import(process.argv[1])).default;
"""


@pytest.mark.node
def test_sidepane_init_injects_style_once_and_respects_opt_out():
    seen = page(r"""
await mod.init(uiCtx({ ok: true, compact_sidebar: true }));
await mod.init(uiCtx({ ok: true, compact_sidebar: true }));
const enabledCount = styles.length;
const css = styles[0]?.textContent || "";
await mod.init(uiCtx({ ok: true, compact_sidebar: false }));
const disabledCount = styles.length;
await mod.init(uiCtx(() => { throw new Error("offline"); }));
const fallbackCount = styles.length;
console.log(JSON.stringify({ enabledCount, disabledCount, fallbackCount, css, styleId: styles[0]?.id }));
""", SIDEPANE_DOM)
    assert seen["enabledCount"] == 1
    assert seen["disabledCount"] == 0
    assert seen["fallbackCount"] == 1
    assert seen["styleId"] == "bookbot-sidepane-style"
    css = seen["css"]
    for needle in ("--aside-width: 0px", "--bb-drawer-width: 200px", "--bb-drawer-z: 10", "min-width: 340px",
                   ".MuiStack-root:last-of-type", "@media screen and (width <= 1100px)",
                   "@media screen and (width >= 700px) and (width <= 1100px)",
                   "position: absolute", "position: fixed",
                   "@media print", ":root body > .overlay { display: none; }",
                   "visibility: hidden", "visibility: visible", "transition-property: margin-left",
                   "@media (width >= 986px)", "@media (width <= 767px)"):
        assert needle in css, needle


@pytest.mark.node
def test_sidepane_drawer_closes_on_page_load_and_escape_with_guards():
    seen = page(r"""
await mod.init(uiCtx({ ok: true, compact_sidebar: true }));
const aside = element("aside", ["active"]);
const link = element("a");
aside.append(link);
const buttons = element("div", ["aside-buttons", "active"]);
const toggle = element("button");
buttons.append(toggle);
let overlayClicks = 0;
const overlay = element("div", ["overlay"]);
overlay.click = () => {
  overlayClicks += 1;
  aside.classList.remove("active");
  buttons.classList.remove("active");
  queries.delete("body > aside.active");
  queries.delete("body > .aside-buttons.active");
  queries.delete("body > .overlay");
};
const setOpen = () => {
  aside.classList.add("active");
  buttons.classList.add("active");
  queries.set("body > aside.active", aside);
  queries.set("body > .aside-buttons.active", buttons);
  queries.set("body > .overlay", overlay);
  queries.set("body > .aside-buttons > button", toggle);
};
// 1. No-op when closed.
mod.onPageLoad();
const noopClicks = overlayClicks;
// 2. Closes via overlay click on navigation and restores focus when focus was inside aside.
setOpen();
document.activeElement = link;
globalThis.focused = null;
mod.onPageLoad();
const afterNav = {
  overlayClicks,
  asideActive: aside.classList.contains("active"),
  focusOnToggle: globalThis.focused === toggle,
};
// 3. Fallback class removal when overlay has no click handler.
const plainAside = element("aside", ["active"]);
const plainButtons = element("div", ["aside-buttons", "active"]);
const plainOverlay = element("div", ["overlay"]);
queries.set("body > aside.active", plainAside);
queries.set("body > .aside-buttons.active", plainButtons);
queries.set("body > .overlay", plainOverlay);
queries.delete("body > .aside-buttons > button");
mod.onPageLoad();
const afterFallback = {
  asideActive: plainAside.classList.contains("active"),
  buttonsActive: plainButtons.classList.contains("active"),
  overlayRemoved: plainOverlay.removed,
};
// 4. Escape closes drawer and restores focus when focus was inside aside.
setOpen();
document.activeElement = link;
let prevented = false;
docListeners.keydown({ key: "Escape", defaultPrevented: false, preventDefault() { prevented = true; } });
const afterEscape = { overlayClicks, prevented, focusOnToggle: globalThis.focused === toggle };
// 5. Escape ignored when a dialog is open.
setOpen();
queries.set("dialog[open]", element("dialog"));
docListeners.keydown({ key: "Escape", defaultPrevented: false, preventDefault() {} });
const dialogBlocked = overlayClicks === afterEscape.overlayClicks;
queries.delete("dialog[open]");
// 6. Escape ignored when confirmation form is open.
const listing = { ok: true, writes: true, operations: [
  { name: "pipeline.run", ui: "Refresh", help: "Run.", writes: true, confirm: "REFRESH", required: [],
    input: { properties: {} } }] };
const extCtx = { api: {
  async request(endpoint, method, params, body, output) {
    const data = endpoint === "operations" ? listing : { ok: true, dry_run: true, summary: "Preview" };
    return output === "raw" ? { status: 200, json: async () => data } : data;
  },
  async get(endpoint) { return endpoint === "ui_config" ? { ok: true, compact_sidebar: true } : listing; },
} };
await mod.onExtensionPageLoad(extCtx);
const refresh = nodes["bookbot-write"].children[0].children.find((c) => c.tag === "button");
const pending = refresh.listeners.click();
await new Promise((r) => setTimeout(r, 10));
docListeners.keydown({ key: "Escape", defaultPrevented: false, preventDefault() {} });
const formBlocked = overlayClicks === afterEscape.overlayClicks;
nodes["bookbot-confirm"].children[0].listeners.keydown({ key: "Escape", preventDefault() {} });
await pending;
// 7. Navigating away from a pending confirmation clears stale openForm so Escape closes the drawer.
const stalePending = refresh.listeners.click();
await new Promise((r) => setTimeout(r, 10));
const staleForm = nodes["bookbot-confirm"].children[0];
staleForm.isConnected = false;
setOpen();
mod.onPageLoad();
await stalePending;
const afterStaleNav = overlayClicks;
setOpen();
docListeners.keydown({ key: "Escape", defaultPrevented: false, preventDefault() {} });
const staleCleared = overlayClicks === afterStaleNav + 1;
// 8. Opt-out leaves drawer untouched on navigation and Escape.
setOpen();
const beforeOptOut = overlayClicks;
await mod.init(uiCtx({ ok: true, compact_sidebar: false }));
mod.onPageLoad();
docListeners.keydown({ key: "Escape", defaultPrevented: false, preventDefault() {} });
const optOutLeftOpen = overlayClicks === beforeOptOut && aside.classList.contains("active");
console.log(JSON.stringify({ noopClicks, afterNav, afterFallback, afterEscape, dialogBlocked, formBlocked,
  staleCleared, optOutLeftOpen }));
""", SIDEPANE_DOM)
    assert seen == {
        "noopClicks": 0,
        "afterNav": {"overlayClicks": 1, "asideActive": False, "focusOnToggle": True},
        "afterFallback": {"asideActive": False, "buttonsActive": False, "overlayRemoved": True},
        "afterEscape": {"overlayClicks": 2, "prevented": True, "focusOnToggle": True},
        "dialogBlocked": True,
        "formBlocked": True,
        "staleCleared": True,
        "optOutLeftOpen": True,
    }
