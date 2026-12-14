"""The script of the Bookbot page calls the endpoints through the API that Fava gives it (ctx.api).

Fava can run under a URL prefix (`fava --prefix /books`). Then the first part of the page path is the prefix, not
the book. ctx.api knows the base URL of the book, so the page must not build URLs itself.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from bookbot.dashboards import build

SCRIPT = Path(__file__).resolve().parents[2] / "bookbot" / "fava" / "BookbotOps.js"

# A small stand-in for the browser and for Fava: a page under the prefix /books, a fetch that records each URL, and
# a ctx.api that records each call. The page loads, then the person clicks the first button.
HARNESS = r"""
const calls = [];
const fetched = [];
const nodes = {};
function element(id) {
  return {
    id, children: [], textContent: "", listeners: {},
    replaceChildren() { this.children = []; },
    append(child) { this.children.push(child); },
    addEventListener(kind, fn) { this.listeners[kind] = fn; },
    style: {},
  };
}
nodes["bookbot-buttons"] = element("bookbot-buttons");
nodes["bookbot-result"] = element("bookbot-result");
globalThis.window = { location: { pathname: "/books/example/extension/BookbotOps/" }, prompt: () => null };
globalThis.document = { getElementById: (id) => nodes[id], createElement: () => element("") };
globalThis.fetch = async (url) => { fetched.push(String(url)); return { status: 404, json: async () => ({}) }; };
const listing = { ok: true, writes: false, operations: [
  { name: "check.all", ui: "Run all checks", help: "Run the checks.", writes: false, confirm: "" }] };
const ctx = { api: {
  async request(endpoint, method, params, body, output) {
    calls.push({ endpoint, method, body: body ?? null, output: output ?? "json" });
    const data = endpoint === "operations" ? listing : { ok: true, name: body && body.name };
    return output === "raw" ? { status: 200, json: async () => data } : data;
  },
  async get(endpoint, params) { return this.request(endpoint, "GET", params); },
  async post(endpoint, body) { return this.request(endpoint, "POST", undefined, body); },
} };
const mod = (await import(process.argv[1])).default;
await mod.onExtensionPageLoad(ctx);
const button = nodes["bookbot-buttons"].children[0];
if (button) {
  await button.listeners.click();
  await new Promise((r) => setTimeout(r, 20));
}
console.log(JSON.stringify({ calls, fetched, result: nodes["bookbot-result"].textContent }));
"""


def node_or_skip() -> str:
    if os.environ.get("BOOKBOT_NO_NODE") == "1":
        pytest.skip("BOOKBOT_NO_NODE is set")
    npx = build.find_npx()
    node = shutil.which("node") or (str(Path(npx).with_name("node")) if npx else None)
    if not node or not Path(node).exists():
        pytest.skip("node is not available here")
    return node


@pytest.mark.node
def test_the_page_calls_the_endpoints_through_ctx_api_under_a_prefix():
    node = node_or_skip()
    out = subprocess.run([node, "--input-type=module", "-e", HARNESS, SCRIPT.as_uri()], capture_output=True,
                         text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout.strip().splitlines()[-1])
    assert seen["fetched"] == []  # No URL that the page built itself (it would be /books/extension/..., wrong).
    assert [(c["endpoint"], c["method"]) for c in seen["calls"]] == [("operations", "GET"), ("run", "POST")]
    assert seen["calls"][1]["body"] == {"name": "check.all", "input": {}, "confirm": "", "surface": "ui"}
    assert "check.all: OK" in seen["result"]


# task.run needs `name`. Before, its button sent {dry_run: true} and always failed with "name: Field required".
REQUIRED_HARNESS = r"""
const calls = [];
function element(tag) {
  return {
    tag, children: [], textContent: "", listeners: {}, attrs: {}, value: "",
    replaceChildren() { this.children = []; },
    append(child) { this.children.push(child); },
    addEventListener(kind, fn) { this.listeners[kind] = fn; },
    setAttribute(k, v) { this.attrs[k] = v; },
    style: {},
  };
}
const nodes = { "bookbot-buttons": element("div"), "bookbot-result": element("pre") };
globalThis.window = { location: { pathname: "/example/extension/BookbotOps/" }, prompt: () => null };
globalThis.document = { getElementById: (id) => nodes[id], createElement: (tag) => element(tag) };
const listing = { ok: true, writes: false, operations: [
  { name: "check.all", ui: "Run all checks", help: "Run the checks.", writes: false, confirm: "", required: [],
    input: { properties: {} } },
  { name: "task.run", ui: "Run task", help: "Run one task.", writes: true, confirm: "",
    required: ["name"], input: { required: ["name"], properties: { name: { type: "string", title: "Name" } } } },
  { name: "x.list", ui: "Needs a list", help: "A list field.", writes: false, confirm: "",
    input: { required: ["ids"], properties: { ids: { type: "array", title: "Ids" } } } }] };
const ctx = { api: {
  async request(endpoint, method, params, body, output) {
    calls.push({ endpoint, method, body: body ?? null });
    const data = endpoint === "operations" ? listing : { ok: true, name: body && body.name };
    return output === "raw" ? { status: 200, json: async () => data } : data;
  },
  async get(endpoint, params) { return this.request(endpoint, "GET", params); },
} };
const mod = (await import(process.argv[1])).default;
await mod.onExtensionPageLoad(ctx);
const kids = nodes["bookbot-buttons"].children;
const layout = kids.map((k) => [k.tag, k.textContent || k.placeholder || ""]);
const box = kids.find((k) => k.tag === "input");
const runTask = kids.find((k) => k.textContent === "Run task");
await runTask.listeners.click();  // The box is empty: no request.
const empty = nodes["bookbot-result"].textContent;
const before = calls.length;
box.value = "  build  ";
await runTask.listeners.click();
console.log(JSON.stringify({ layout, empty, before, calls, result: nodes["bookbot-result"].textContent }));
"""


@pytest.mark.node
def test_an_operation_with_a_required_field_gets_a_text_box_not_a_broken_button():
    node = node_or_skip()
    out = subprocess.run([node, "--input-type=module", "-e", REQUIRED_HARNESS, SCRIPT.as_uri()], capture_output=True,
                         text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout.strip().splitlines()[-1])
    # check.all: a button. task.run: a box for the name, then its button. A list field cannot be typed: no button.
    assert seen["layout"] == [["button", "Run all checks"], ["input", "name"], ["button", "Run task"]]
    assert seen["empty"] == "task.run: type the name first" and seen["before"] == 1  # Only the listing call.
    assert seen["calls"][-1]["body"] == {"name": "task.run", "input": {"name": "build", "dry_run": True},
                                         "confirm": "", "surface": "ui"}
    assert "task.run (dry run only: writes are off in Fava)" in seen["result"]


# A task that does not write runs at once, also on the dry-run call: the answer has `ran: true`. Before, the page
# showed it as a dry run and asked for the word, and the second call ran the task again.
RAN_HARNESS = r"""
const calls = [];
const prompts = [];
function element(tag) {
  return {
    tag, children: [], textContent: "", listeners: {}, value: "",
    replaceChildren() { this.children = []; },
    append(child) { this.children.push(child); },
    addEventListener(kind, fn) { this.listeners[kind] = fn; },
    setAttribute() {},
    style: {},
  };
}
const nodes = { "bookbot-buttons": element("div"), "bookbot-result": element("pre") };
globalThis.window = { prompt: (text) => { prompts.push(text); return "RUN"; } };
globalThis.document = { getElementById: (id) => nodes[id], createElement: (tag) => element(tag) };
const listing = { ok: true, writes: true, operations: [
  { name: "task.run", ui: "Run task", help: "Run one task.", writes: true, confirm: "RUN",
    required: ["name"], input: { required: ["name"], properties: { name: { type: "string", title: "Name" } } } },
  { name: "x.pick", ui: "Pick", help: "Pick a count.", writes: false, confirm: "",
    required: ["count"], input: { required: ["count"], properties: { count: { type: "integer", title: "Count" } } } }] };
const ctx = { api: {
  async request(endpoint, method, params, body, output) {
    calls.push({ endpoint, body: body ?? null });
    const data = endpoint === "operations" ? listing
      : body.name === "task.run" ? { ok: true, ran: true, dry_run: true, command: "make report", exit_code: 0 }
      : { ok: true, count: body.input.count };
    return output === "raw" ? { status: 200, json: async () => data } : data;
  },
  async get(endpoint, params) { return this.request(endpoint, "GET", params); },
} };
const mod = (await import(process.argv[1])).default;
await mod.onExtensionPageLoad(ctx);
const kids = nodes["bookbot-buttons"].children;
const [taskBox, taskButton, countBox, pickButton] = kids;
taskBox.value = "report";
await taskButton.listeners.click();
const ran = { result: nodes["bookbot-result"].textContent, runs: calls.filter((c) => c.endpoint === "run").length };
countBox.value = "1.5";
await pickButton.listeners.click();
const half = nodes["bookbot-result"].textContent;
const before = calls.length;
countBox.value = "3";
await pickButton.listeners.click();
console.log(JSON.stringify({ ran, prompts, half, before, last: calls[calls.length - 1],
                             result: nodes["bookbot-result"].textContent }));
"""


@pytest.mark.node
def test_a_dry_run_call_that_ran_is_the_result_and_asks_no_word():
    node = node_or_skip()
    out = subprocess.run([node, "--input-type=module", "-e", RAN_HARNESS, SCRIPT.as_uri()], capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout.strip().splitlines()[-1])
    assert seen["ran"]["runs"] == 1 and seen["prompts"] == []  # One call, no word asked: it ran once.
    assert seen["ran"]["result"].startswith("task.run: OK") and "dry run" not in seen["ran"]["result"].split("\n")[0]
    assert "writes are off" not in seen["ran"]["result"]
    # An integer field: 1.5 is refused before any request, 3 is sent as a number.
    assert seen["half"] == "x.pick: count is a whole number"
    assert seen["before"] == 2  # The listing and the task: 1.5 sent nothing.
    assert seen["last"]["body"]["input"] == {"count": 3}
    assert seen["result"].startswith("x.pick: OK")
