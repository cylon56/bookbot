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
