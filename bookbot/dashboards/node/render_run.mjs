// Render check without a browser. Run every panel of one dashboards bundle against a real Fava and print the result as JSON.
// Usage: node render_run.mjs BUNDLE.mjs LEDGER_URL [default|oldest] [CONCURRENCY] [ANSWERS.json]
// LEDGER_URL is the address of one ledger in Fava, for example http://127.0.0.1:5000/biz. The harness does what
// fava-dashboards does in the browser: it reads the ledger data (v2_ledger), resolves the variables, calls the
// function of each panel with { panel, ledger, variables } and gets the rows of ledger.query from the query endpoint.
// A panel passes when its function returns, no query fails and no text of the result is a known error text.
// ANSWERS.json: what bookbot answers at /_bookbot/ (route -> JSON). With no such file nobody answers there, as with
// plain Fava.
import { readFileSync } from "node:fs";

const [bundle, base, pass = "default", conc = "4", answers = ""] = process.argv.slice(2);
const own = answers ? JSON.parse(readFileSync(answers, "utf-8")) : {};
const slug = new URL(base).pathname.replace(/^\/|\/$/g, "");
globalThis.window = {
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  location: { pathname: `/${slug}/extension/FavaDashboards/`, search: "", href: `${base}/extension/FavaDashboards/`, reload() {} },
  innerWidth: 1200,
  addEventListener() {},
  removeEventListener() {},
  scrollTo() {},
  dispatchEvent() {},
  history: { state: null, replaceState() {} },
};
const fakeEl = () => ({ style: {}, appendChild() {}, setAttribute() {}, classList: { add() {}, remove() {} }, addEventListener() {}, remove() {} });
globalThis.document = {
  getElementById: () => null,
  createElement: fakeEl,
  querySelector: () => null,
  querySelectorAll: () => [],
  head: fakeEl(),
  body: fakeEl(),
};
globalThis.MutationObserver = class { observe() {} disconnect() {} };
globalThis.requestAnimationFrame = () => 0;
// The check never writes. A panel may read with GET, and any other method is refused.
// inflight counts the answers that are not there yet, with their text: a panel is done when there is none.
const realFetch = globalThis.fetch;
let inflight = 0;
const answerOf = async (url, init) => {
  const { origin, pathname } = new URL(url, base);
  if (origin === new URL(base).origin && pathname.startsWith("/_bookbot/")) {
    const data = own[pathname.slice("/_bookbot/".length)];
    return new Response(JSON.stringify(data ?? { ok: false }), { status: data ? 200 : 404 });
  }
  const res = await realFetch(url, init);
  return new Response(await res.arrayBuffer(), { status: res.status, headers: res.headers });
};
globalThis.fetch = async (url, init = {}) => {
  if (init.method && init.method.toUpperCase() !== "GET") throw new Error(`the render check does not send ${init.method}`);
  inflight++;
  try {
    return await answerOf(url, init);
  } finally {
    inflight--;
  }
};
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };

await import("./render_react_stub.mjs"); // The hook runtime, for a bundle that does not load its own copy.
const config = (await import(bundle)).default;
const rt = globalThis.__reactRt;
const HOSTILE = ["<img src=x onerror=1>", `"><script>`];

// ---- The ledger object, as fava-dashboards builds it ----
// A network error ("fetch failed": Fava closed an idle connection) gets two more tries. A reply with an error does not.
const getResponse = async (url) => {
  for (let tries = 0; ; tries++) {
    try {
      return await fetch(url);
    } catch (e) {
      if (tries >= 2) throw e;
      await new Promise((r) => setTimeout(r, 200 * (tries + 1)));
    }
  }
};
const getJson = async (url) => {
  const res = await getResponse(url);
  const body = await res.json().catch(() => ({}));
  if (!res.ok || !body.success) throw new Error(`Fava: ${body.error || res.status}`);
  return body.data;
};
const ledgerData = (await getJson(`${base}/extension/FavaDashboards/v2_ledger`)).ledgerData;
const ledger = {
  ...ledgerData,
  urlFor: (u) => u,
  query: async (bql) =>
    (await getJson(`${base}/extension/FavaDashboards/query?${new URLSearchParams({ bql })}`)).result,
};
// A panel may catch a failed query and hide it. So each panel gets a wrapper that records the failures.
// Query rows must be objects. Fava 1.31 writes a namedtuple as an array, and fava-dashboards 2.0.2 and older return
// namedtuples: then each row is an array, and each panel that reads a field by name gets undefined.
const ARRAY_ROWS = "query rows are arrays, not objects: Fava 1.31 needs fava-dashboards 2.0.3 or newer";
const ledgerFor = (log, shape) => ({
  ...ledger,
  query: async (bql) => {
    let rows;
    try {
      rows = await ledger.query(bql);
    } catch (e) {
      log.push(String((e && e.message) || e).slice(0, 200));
      throw e;
    }
    if (Array.isArray(rows) && rows.length && Array.isArray(rows[0]) && !shape.length) shape.push(ARRAY_ROWS);
    return rows;
  },
});

// ---- Text checks ----
const TEXT_BAD = [
  ["NaN", /\bNaN\b/],
  ["Invalid Date", /Invalid Date/],
  ["undefined", /\bundefined\b/],
  ["[object Object]", /\[object Object\]/],
  ["null", /(^|[^A-Za-z0-9_])null([^A-Za-z0-9_]|$)/],
  // Error texts of Fava, fava-dashboards and the page code.
  ["error text", /Traceback|error processing panel|Unknown panel kind|Something went wrong|failed to execute|Fava: |Query (error|failed)|TypeError|ReferenceError|SyntaxError/],
];
const RAW_BAD = TEXT_BAD.slice(0, 4);
const decode = (s) => s.replace(/&nbsp;/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#0?39;/g, "'").replace(/&amp;/g, "&");
const visible = (html) => decode(html.replace(/<(script|style)\b[\s\S]*?<\/\1>/gi, " ").replace(/<[^>]*>/g, " ").replace(/\s+/g, " "));
const raw = (html) => html.replace(/<(script|style)\b[\s\S]*?<\/\1>/gi, " ");
const snippet = (s, m) => {
  const i = s.search(m);
  return s.slice(Math.max(0, i - 20), i + 30).replace(/\s+/g, " ");
};

// Collect the findings of one panel result. "where" tells what kind of data the text came from.
function check(result, kind, out) {
  const problems = out.problems;
  const text = (s, where) => {
    for (const [name, re] of TEXT_BAD) if (re.test(s)) problems.push({ cls: name, where, snippet: snippet(s, re) });
    for (const h of HOSTILE) if (s.includes(h)) { out.rawText.push(where); out.shown = true; }
  };
  const html = (s, where) => {
    const v = visible(s);
    for (const [name, re] of TEXT_BAD) if (re.test(v)) problems.push({ cls: name, where, snippet: snippet(v, re) });
    for (const [name, re] of RAW_BAD) if (re.test(raw(s))) problems.push({ cls: `${name} (in markup)`, where, snippet: snippet(raw(s), re) });
    for (const h of HOSTILE) if (s.includes(h)) out.rawHtml.push(where);
    if (/&lt;img src=x|&quot;&gt;&lt;script/.test(s)) out.shown = true;
  };
  const seen = new Set();
  const walk = (v, where) => {
    if (typeof v === "string") return text(v, where);
    if (typeof v === "number") {
      if (Number.isNaN(v)) problems.push({ cls: "NaN", where: `${where} (number)`, snippet: "" });
      return;
    }
    if (!v || typeof v !== "object" || seen.has(v)) return;
    seen.add(v);
    if (Array.isArray(v)) return v.forEach((x) => walk(x, where));
    if (v.dangerouslySetInnerHTML && typeof v.dangerouslySetInnerHTML.__html === "string") html(v.dangerouslySetInnerHTML.__html, `${where}.html`);
    for (const [k, x] of Object.entries(v)) if (k !== "dangerouslySetInnerHTML" && typeof x !== "function") walk(x, `${where}.${k}`);
  };
  if (kind === "html") {
    if (typeof result !== "string") problems.push({ cls: "not a string", where: kind, snippet: typeof result });
    else html(result, "html");
  } else {
    if (result === undefined || result === null) problems.push({ cls: "no result", where: kind, snippet: "" });
    walk(result, kind);
  }
}

// ---- React panels: render the component with its hooks, run its effects and let the queries finish ----
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// Until nothing is on its way two times in a row: a panel can ask the next thing when it has an answer.
const idle = async () => {
  for (let i = 0, quiet = 0; i < 6000 && quiet < 2; i++) {
    quiet = inflight > 0 ? 0 : quiet + 1;
    await sleep(5);
  }
};
const newInst = () => ({ state: {}, effectDeps: [], memo: {}, effects: [], dirty: false, i: 0, kids: new Map(), error: null });
async function renderInst(inst, Comp, props, depth = 0) {
  let tree;
  for (let round = 0; round < 12; round++) {
    inst.dirty = false;
    inst.effects = [];
    inst.i = 0;
    rt.cur = inst;
    try {
      tree = Comp(props);
    } finally {
      rt.cur = null;
    }
    for (const fn of inst.effects) {
      try {
        const r = fn();
        if (r && typeof r.then === "function") r.catch(() => {});
      } catch (e) {
        inst.error = e;
      }
    }
    await idle();
    if (!inst.dirty) break;
  }
  if (inst.error) throw inst.error;
  return expand(inst, tree, "r", depth);
}
// What the label and the tooltip of a sankey say for each of its nodes.
function namesOf(spec) {
  return (Array.isArray(spec.series) ? spec.series : []).filter((s) => s && s.type === "sankey").flatMap((s) => [
    ...s.data.map((data) => s.label.formatter({ name: data.name, data })),
    ...s.data.map((data) => spec.tooltip.formatter({ dataType: "node", name: data.name, data })),
    ...s.links.map((data) => spec.tooltip.formatter({ dataType: "edge", data })),
  ]);
}

// Replace each component element of a tree by what the component returns.
async function expand(inst, node, path, depth) {
  if (Array.isArray(node)) return Promise.all(node.map((n, i) => expand(inst, n, `${path}.${i}`, depth)));
  if (!node || typeof node !== "object" || !("type" in node)) return node;
  const children = await Promise.all((node.children || []).map((c, i) => expand(inst, c, `${path}.${i}`, depth)));
  const props = { ...node.props };
  // A chart of a react panel: its spec is what an echarts panel returns.
  if (node.type === "EChartsPanel" && (!props.spec || typeof props.spec !== "object")) {
    throw new Error("EChartsPanel has no spec");
  }
  // The names in a chart go through functions: run them as ECharts does, so that their text is checked too.
  if (node.type === "EChartsPanel") props.names = namesOf(props.spec);
  if (typeof node.type === "function" && depth < 12) {
    let kid = inst.kids.get(path);
    if (!kid) inst.kids.set(path, (kid = newInst()));
    return renderInst(kid, node.type, { ...props, children: children.length ? children : props.children }, depth + 1);
  }
  return { type: typeof node.type === "string" ? node.type : "component", props, children };
}

// A table panel is drawn by the data grid of fava-dashboards. Run the cell code of each column (valueFormatter,
// renderCell) for the first rows, as the grid does, and check what it gives.
const CELL_ROWS = 300;
async function checkCells(spec, out) {
  if (!spec || !Array.isArray(spec.columns) || !Array.isArray(spec.rows)) return;
  for (const row of spec.rows.slice(0, CELL_ROWS)) {
    for (const col of spec.columns) {
      try {
        let value = row[col.field];
        if (col.valueGetter) value = col.valueGetter(value, row, col);
        const formatted = col.valueFormatter ? col.valueFormatter(value, row, col) : value;
        const sub = { problems: out.problems, rawHtml: out.rawHtml, rawText: out.rawText, shown: false };
        if (col.valueFormatter) check({ formatted }, "cell", sub);
        if (col.renderCell) {
          const el = col.renderCell({ row, value, formattedValue: formatted, field: col.field, id: row.id, colDef: col });
          check(await expand(newInst(), el, "c", 5), "cell", sub);
        }
        if (sub.shown) out.shown = true;
      } catch (e) {
        out.problems.push({ cls: "exception", where: `cell ${col.field}`, snippet: String((e && e.message) || e).slice(0, 200) });
        return;
      }
    }
  }
}

// ---- Variables: the default of each one, or the last option for the "oldest" pass ----
async function resolveVariables(vars) {
  const values = {};
  for (const v of vars) {
    const options = await v.options({ ledger, variables: values });
    const pick = pass === "oldest" ? options[options.length - 1] : v.default ?? options[0];
    values[v.name] = v.multiple ? [pick] : pick;
  }
  return values;
}

async function runPanel(dashboard, panel, index) {
  const out = { index, title: typeof panel.title === "string" ? panel.title : "(no title)", kind: panel.kind, problems: [], rawHtml: [], rawText: [], shown: false };
  const log = [];
  const shape = [];
  let size = 0;
  const t0 = Date.now();
  try {
    const variables = await resolveVariables([...(dashboard.variables || []), ...(panel.variables || [])]);
    const args = { panel, ledger: ledgerFor(log, shape), variables };
    let result;
    if (panel.kind === "react") {
      result = await renderInst(newInst(), panel.spec, args);
    } else if (["html", "echarts", "table", "d3_sankey"].includes(panel.kind)) {
      result = await Promise.resolve(panel.spec(args));
      await idle();
    } else {
      throw new Error(`Unknown panel kind ${panel.kind}`);
    }
    size = JSON.stringify(result, (k, v) => (typeof v === "function" ? undefined : v))?.length ?? 0;
    check(result, panel.kind, out);
    if (panel.kind === "table") await checkCells(result, out);
  } catch (e) {
    out.problems.push({ cls: "exception", where: "spec", snippet: String((e && e.message) || e).slice(0, 200) });
  }
  for (const f of log) out.problems.push({ cls: "rejected query", where: "query", snippet: f });
  for (const f of shape) out.problems.unshift({ cls: "query rows are arrays", where: "query", snippet: f });
  out.ms = Date.now() - t0;
  out.size = size;
  return out;
}

const result = { pass, dashboards: [] };
const limit = Math.max(1, Number(conc));
for (const dashboard of config.dashboards) {
  const panels = dashboard.panels || [];
  const outs = new Array(panels.length);
  let next = 0;
  await Promise.all(
    Array.from({ length: Math.min(limit, panels.length) }, async () => {
      while (next < panels.length) {
        const i = next++;
        outs[i] = await runPanel(dashboard, panels[i], i);
      }
    }),
  );
  result.dashboards.push({ name: dashboard.name, panels: outs });
}
process.stdout.write(JSON.stringify(result), () => process.exit(0)); // The end waits until all of it is written.
