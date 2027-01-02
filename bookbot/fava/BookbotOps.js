// The Bookbot page: one button for each operation that has a `ui` label, in two groups: "Check & view" (operations
// that read) and "Make changes" (operations that write). An operation with a required field (task.run: the name of
// the task) gets a visible <label> and a text box before its button, and each button has a visible hint.
//
// A click runs the operation through the extension endpoint. The answer is shown in plain words first (its summary,
// what it found, the changes it would make, the warnings, the problems), with the JSON in "Technical details" (open
// when there are no plain words for it). The result region is a polite live region (role="status"), so a screen
// reader hears "Working on it" and the result. While a run or a question is open, the buttons are off.
//
// An operation that writes runs as a dry run (a preview) first. Writes are off in Fava by default (SECURITY.md of
// bookbot): then the preview is all, and nothing changes. When books.yaml turns writes on, the page shows a form
// under the preview: a labelled box for the confirmation word, Cancel (first, the safe choice; Escape too) and
// Confirm (aria-disabled until the box holds the exact word; a wrong word is said out loud). No window.prompt.
//
// Each request goes through ctx.api, the API that Fava gives to the script of an extension. It knows the base URL of
// the book, also when Fava runs under a URL prefix (`fava --prefix`). It sends a JSON body with
// `Content-Type: application/json`. The endpoint refuses a POST without that type (bookbot.fava.guard).

const READ_ONLY = "Fava refused the request (HTTP 401). Fava runs with --read-only, so no operation can run here.";

// Plain-English button labels. An operation that is not here keeps its own `ui` label.
const LABELS = {
  "check.all": "Check my books",
  "review.list": "Review waiting",
  "history.list": "Recent changes",
  "pipeline.plan": "Refresh plan",
  "pipeline.status": "Refresh status",
  "pipeline.run": "Refresh now",
  "periods.list": "Closed months and years",
  "snapshot.check": "Check closed years",
  "books.list": "My books",
  "dashboards.list": "My dashboard pages",
  "mapping.list": "Bank and category mappings",
  "export.summary": "Tax & CPA summary",
  "connectors.peek": "Inspect export file",
};

const WRITES_OFF = "Writes are off on this page: these buttons show a preview only and change nothing. To make a " +
  "change, ask Claude or use the bookbot command. (books.yaml `fava: {writes: true}` turns writes on here: read " +
  "SECURITY.md of bookbot first.)";
const WRITES_ON = "Each change shows a preview first. Nothing changes until you type its word in the box that " +
  "appears under the preview.";
const NO_WRITES = "Nothing on this page changes your books.";

function cancelNote(word) {
  return `Press Escape or Cancel to change nothing — nothing changes unless you type ${word}.`;
}

let lastId = 0;
function newId(prefix) {
  lastId += 1;
  return `${prefix}-${lastId}`;
}

// A new element. props: text (its text), attrs (attributes: aria-*, role, for), and other properties.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  const { text, attrs, ...rest } = props;
  if (text !== undefined) node.textContent = text;
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  Object.assign(node, rest);
  for (const child of children) if (child) node.append(child);
  return node;
}

function labelOf(op) {
  return LABELS[op.name] || op.ui;
}

async function run(api, op, input, confirm) {
  const response = await api.request("run", "POST", undefined,
    { name: op.name, input, confirm, surface: "ui" }, "raw");
  if (response.status === 401) return { ok: false, error: READ_ONLY };
  return response.json();
}

function failed(result) {
  // bookbot answers {ok: false, error}. Fava answers an uncaught error with application/problem+json.
  return result.ok === false || (result.title !== undefined && result.ok === undefined);
}

const SAMPLE = 5;  // The most rows of a list that the plain words show (the JSON has all of them).

function count(n, one, many) {
  return `${n} ${n === 1 ? one : many}`;
}

function rows(list) {
  return Array.isArray(list) ? list.filter((r) => r && typeof r === "object") : [];
}

// The facts of a read result, in plain words: one line each, for the shapes of the operations with a button
// (books.list, periods.list, pipeline.plan, pipeline.status, task.list, plugins.list, snapshot.check,
// report.determinism, review.list, history.list, audit.commits, dashboards.list, mapping.list, export.summary,
// connectors.peek). A shape that is not here gives no facts.
function facts(result) {
  const out = [];
  const some = (list, line) => list.slice(0, SAMPLE).map(line).concat(list.length > SAMPLE
    ? [`… ${list.length - SAMPLE} more`] : []);
  if (Array.isArray(result.books)) {
    const books = rows(result.books);
    out.push(count(books.length, "book", "books") + (books.length ? ":" : "."));
    out.push(...some(books, (b) => `${b.entity || b.id} (${b.id})` +
      (b.closed_upto ? `, closed up to ${b.closed_upto}` : "") +
      (b.load_errors ? `, ${count(b.load_errors, "error", "errors")} when it loads` : "")));
  }
  if (Array.isArray(result.locks)) {
    const locks = rows(result.locks);
    out.push(locks.length ? `${count(locks.length, "closed period", "closed periods")}:`
      : "No month or year is closed yet.");
    out.push(...some(locks, (l) => `${l.period} (${l.kind || "period"}${l.book ? `, ${l.book}` : ""})` +
      (l.locked_on ? `, closed on ${l.locked_on}` : "") + (l.holds === false ? ": it DOES NOT HOLD" : "")));
  }
  if (Array.isArray(result.due)) {
    const due = rows(result.due);
    out.push(due.length ? `${count(due.length, "step is", "steps are")} due:` : "Nothing is due now.");
    out.push(...some(due, (d) => `${d.step}${d.reason ? `: ${d.reason}` : ""}`));
    if (typeof result.not_due === "number" && result.not_due) {
      out.push(`${count(result.not_due, "step is", "steps are")} not due yet.`);
    }
  }
  if (result.steps && typeof result.steps === "object" && !Array.isArray(result.steps)) {
    const steps = Object.entries(result.steps);
    if (steps.length) out.push("Steps of the last run: " + steps.map(([k, v]) => `${v} ${k}`).join(", ") + ".");
    if (result.status) {
      out.push(`The last run: ${result.status}${result.started ? `, started ${result.started}` : ""}.`);
    }
  }
  if (Array.isArray(result.tasks)) {
    const tasks = rows(result.tasks);
    out.push(tasks.length ? `${count(tasks.length, "task", "tasks")}:` : "No task is set up (books.yaml `tasks`).");
    out.push(...some(tasks, (x) => `${x.id}${x.help ? `: ${x.help}` : ""}`));
  }
  if (Array.isArray(result.plugins)) {
    const plugins = rows(result.plugins);
    out.push(`${count(plugins.length, "plugin", "plugins")}:`);
    out.push(...some(plugins, (x) => `${x.name} (${x.status || "?"})${x.summary ? `: ${x.summary}` : ""}`));
  }
  if (Array.isArray(result.differences) && !result.differences.length && !failed(result)) {
    out.push("The closed years match the snapshot.");
  }
  if (Array.isArray(result.totals)) {
    for (const r of rows(result.totals)) {
      const total = (r.rule || 0) + (r.learned || 0) + (r.decided || 0) + (r.waiting || 0) + (r.other || 0);
      out.push(`${r.book}${result.year ? ` in ${result.year}` : ""}: ` + (typeof r.share === "number"
        ? `${Math.round(r.share * 100)}% sorted by a rule (${count(total, "line", "lines")}, ${r.waiting || 0} waiting)`
        : "no lines yet"));
    }
  }
  if (Array.isArray(result.items)) {
    const items = rows(result.items);
    if (!result.summary) out.push(`${count(items.length, "line waits", "lines wait")} for a decision.`);
    out.push(...some(items, (x) => `${x.date} ${x.payee || x.narration || "(no payee)"}: ${x.amount} ${x.currency}` +
      (x.category_hint ? ` (hint: ${x.category_hint})` : "")));
  }
  if (Array.isArray(result.changes)) {
    const changes = rows(result.changes);
    if (!result.summary) out.push(`${count(changes.length, "recent change", "recent changes")}.`);
    if (changes.length) out.push(`The latest: ${changes[0].date} ${changes[0].subject}`);
  }
  if (Array.isArray(result.pages)) {
    const pages = rows(result.pages);
    const custom = pages.filter((x) => x.kind === "custom");
    out.push(`${count(pages.length, "dashboard page", "dashboard pages")}, ${count(custom.length, "of your own",
      "of your own")}` + (custom.length ? ":" : "."));
    out.push(...some(custom, (x) => `${x.name} (${x.id}): ` +
      (x.description || count(x.panels || 0, "panel", "panels"))));
  }
  if (Array.isArray(result.mappings)) {
    const steps = rows(result.mappings);
    const size = (o) => (o && typeof o === "object" ? Object.keys(o).length : 0);
    const len = (a) => (Array.isArray(a) ? a.length : 0);
    out.push(steps.length ? `${count(steps.length, "import step", "import steps")}:` : "No import step is set up yet.");
    out.push(...some(steps, (x) => `${x.step} (${x.connector}): ` +
      `${count(size(x.accounts) + size(x.file_accounts), "account", "accounts")} mapped, ` +
      `${count(size(x.categories) + size(x.file_categories), "category", "categories")}, ` +
      `${len(x.ignore_accounts) + len(x.file_ignore_accounts)} skipped` +
      (x.mappings_file ? `; editable mappings in ${x.mappings_file}` : "; no mappings file yet")));
  }
  // connectors.peek: export files, with no cell of a line (the operation never gives one). For each file: one line of
  // facts, its header names, and each of its notes (what to do: download again, set an option of the step).
  const exports = rows(result.files).filter((x) => typeof x.kind === "string" && typeof x.path === "string");
  if (exports.length) {
    const texts = (list) => (Array.isArray(list) ? list.filter((x) => typeof x === "string" && x.trim()) : []);
    const COLUMNS = 12;
    out.push(`${count(exports.length, "export file", "export files")}:`);
    for (const x of exports.slice(0, SAMPLE)) {
      const presets = texts(x.suggested_presets);
      const keys = texts(x.account_keys);
      out.push(`${x.path} (${x.kind}): ${count(x.rows || 0, "line", "lines")}` +
        (x.date_min ? ` from ${x.date_min} to ${x.date_max}` : "") +
        (presets.length ? `; presets that read it: ${presets.join(", ")}` : "") +
        (keys.length ? `; ${x.kind === "qif" ? "list types" : "accounts"}: ${keys.join(", ")}` : ""));
      const columns = texts(x.columns);
      if (columns.length) {
        out.push(`${x.path} columns: ${columns.slice(0, COLUMNS).join(", ")}` +
          (columns.length > COLUMNS ? `, … ${columns.length - COLUMNS} more` : ""));
      } else if (x.kind === "csv") {
        out.push(`${x.path}: no header row is shown.`);
      }
      for (const note of texts(x.notes)) out.push(`${x.path}: ${note}`);
    }
    if (exports.length > SAMPLE) out.push(`… ${exports.length - SAMPLE} more files`);
  }
  const statement = result.income_statement;
  if (statement && typeof statement === "object" && !Array.isArray(statement)) {
    const ccy = typeof result.currency === "string" ? ` ${result.currency}` : "";
    out.push(`${result.period_label || "The period"}: ${result.period_status || ""}`.trim() + ".");
    out.push(`Income ${statement.income_total}${ccy}, expenses ${statement.expenses_total}${ccy}, net income ` +
      `${statement.net_income}${ccy}.`);
    const spending = result.monthly_spending;
    if (spending && typeof spending === "object") {
      out.push(`Spending ${spending.grand_total}${ccy} (taxes apart); taxes ${spending.taxes_total}${ccy}.`);
    }
    const sheet = result.balance_sheet;
    if (sheet && typeof sheet === "object") {
      out.push(`On ${sheet.as_of}: assets ${sheet.assets_total}${ccy}, liabilities ${sheet.liabilities_total}${ccy}, ` +
        `net worth ${sheet.net_worth}${ccy}.`);
      const unpriced = rows(sheet.unpriced_holdings);
      if (unpriced.length) {
        out.push("Not counted (no price): " + unpriced.map((h) => `${h.units} ${h.commodity} in ${h.account}`)
          .join(", ") + ".");
      }
    }
    if (typeof result.waiting_count === "number" && result.waiting_count) {
      out.push(`${count(result.waiting_count, "line waits", "lines wait")} for a decision in this period.`);
    }
    const tagged = rows(result.tagged_items);
    out.push(`${count(tagged.length, "tagged line", "tagged lines")}` + (tagged.length ? ":" : "."));
    out.push(...some(tagged, (x) => `${x.date} ${x.payee || x.narration || "(no payee)"}: ${x.amount} ` +
      `${x.currency} (${(x.tags || []).map((t) => `#${t}`).join(" ")})`));
    out.push("For CSV files and a printable page: bookbot export --out FOLDER (in a terminal).");
  }
  if (typeof result.commits === "number") {
    out.push(`${count(result.commits, "commit", "commits")} checked.`);
  }
  return out.filter((x) => typeof x === "string" && x.trim());
}

// The result in plain words: a summary, the facts, the changes of a preview, the warnings and the problems.
function plain(result) {
  const strings = (list) => (Array.isArray(list) ? list.filter((x) => typeof x === "string" && x.trim()) : []);
  const previews = (Array.isArray(result.previews) ? result.previews : []).map((p) => {
    if (typeof p === "string") return p;
    if (!p || typeof p !== "object") return "";
    const name = p.step || p.id || p.name || "";
    if (!name) return "";
    return typeof p.new === "number" ? `${name}: ${p.new} new ${p.new === 1 ? "line" : "lines"}` : name;
  }).filter((x) => x && x.trim());
  const checks = rows(result.results);
  const problems = [
    ...strings(result.problems),
    ...checks.filter((r) => r.ok === false).map((r) =>
      [r.book, r.check].filter(Boolean).join(" ") + (r.detail ? `: ${r.detail}` : "")),
    ...strings(result.differences),
    ...rows(result.violations).map((v) => `${v.commit} ${v.subject}: it changed ` +
      `${count((v.paths || []).length, "file", "files")} that a refresh may not change`),
  ];
  let summary = [result.summary, result.message, result.error, result.detail].find((x) => typeof x === "string" &&
    x.trim()) || "";
  if (typeof result.note === "string" && result.note.trim() && !summary.includes(result.note)) {
    summary = summary ? `${summary} ${result.note}` : result.note;
  }
  if (!summary && checks.length && !problems.length && !failed(result)) {
    summary = `All ${checks.length} checks passed.`;
  }
  return { summary, facts: facts(result), previews, warnings: strings(result.warnings), problems };
}

function list(title, items) {
  if (!items.length) return null;
  return el("div", {}, el("h4", { text: title }), el("ul", {}, ...items.map((item) => el("li", { text: item }))));
}

// Show a result in the live region: the headline, then the plain words, then the JSON in <details>. When the plain
// words have nothing to say, the details are open: an answer is never hidden.
function render(out, headline, result) {
  const words = plain(result || {});
  const parts = [el("p", {}, el("strong", { text: headline }))];
  if (words.summary) parts.push(el("p", { text: words.summary }));
  for (const part of [list("What it found", words.facts), list("What it would change", words.previews),
    list("Warnings", words.warnings), list("Problems", words.problems)]) if (part) parts.push(part);
  if (result !== undefined) {
    const empty = !words.summary && !words.facts.length && !words.previews.length && !words.warnings.length &&
      !words.problems.length;
    parts.push(el("details", { open: empty }, el("summary", { text: "Technical details (JSON)" }),
      el("pre", { text: JSON.stringify(result, null, 2), attrs: { style: "white-space: pre-wrap" } })));
  }
  out.replaceChildren(...parts);
}

function say(out, text) {
  out.replaceChildren(el("p", { text }));
}

// "Working on it" goes into the live region as plain text (no aria-busy, so a screen reader reads it out).
function busy(out, label) {
  out.replaceChildren(el("p", { text: `Working on it: ${label}…` }));
}

// The fields that a run must have (task.run: name). The extension lists them as `required`; an older one gives
// only the JSON schema. A field that is not text or a number cannot be typed in a box.
function requiredFields(op) {
  const names = op.required || (op.input && op.input.required) || [];
  const props = (op.input && op.input.properties) || {};
  return names.map((name) => {
    const prop = props[name] || {};
    const types = [prop.type, ...(prop.anyOf || []).map((p) => p.type)].filter(Boolean);
    const kind = types.find((t) => t === "string" || t === "integer" || t === "number");
    return { name, kind, title: prop.title || name, help: prop.description || "" };
  });
}

// The input of a click: the value of each box, or an error that names the empty box.
function readFields(fields) {
  const input = {};
  for (const field of fields) {
    const text = String(field.box.value ?? "").trim();
    if (text === "") return { error: `type the ${field.title.toLowerCase()} first`, field };
    if (field.kind === "string") {
      input[field.name] = text;
    } else {
      const number = Number(text);
      if (!Number.isFinite(number)) return { error: `${field.title.toLowerCase()} is a number`, field };
      if (field.kind === "integer" && !Number.isInteger(number)) {
        return { error: `${field.title.toLowerCase()} is a whole number`, field };
      }
      input[field.name] = number;
    }
  }
  return { input };
}

// The open confirmation form, if any: its close function and element.
let openForm = null;
let openFormEl = null;

function closeForm() {
  if (openForm) openForm(null);
}

function hasActiveForm() {
  if (!openForm) return false;
  if (openFormEl && openFormEl.isConnected === false) return false;
  if (typeof document !== "undefined" && typeof document.getElementById === "function" &&
      !document.getElementById("bookbot-confirm") && !document.getElementById("bookbot-result")) {
    return false;
  }
  return true;
}

// The action buttons of the page. While a request runs, or while the form asks for a word, they are off, so a
// second click cannot start a second run. runSeq numbers the clicks: an answer of an older click is not shown.
const actions = [];
let inFlight = false;
let runSeq = 0;

function setBusy(on) {
  inFlight = on;
  for (const b of actions) {
    b.disabled = on;
    b.setAttribute("aria-disabled", on ? "true" : "false");
  }
}

// Ask for the confirmation word in a form on the page. Resolves to the word, or null (Cancel, Escape). Confirm is
// marked aria-disabled until the box holds the word, but it still submits: a wrong word then says so, out loud.
function askWord(box, op, label, result) {
  closeForm();
  return new Promise((resolve) => {
    const titleId = newId("bookbot-confirm-title");
    const inputId = newId("bookbot-confirm-word");
    const hintId = newId("bookbot-confirm-hint");
    const summary = plain(result).summary;
    const input = el("input", { id: inputId, type: "text", autocomplete: "off", spellcheck: false,
      attrs: { "aria-describedby": hintId, autocapitalize: "characters" } });
    const hint = el("p", { id: hintId, text: cancelNote(op.confirm) });
    const cancel = el("button", { type: "button", text: "Cancel" });
    const confirm = el("button", { type: "submit", text: "Confirm", attrs: { "aria-disabled": "true" } });
    const form = el("form", { attrs: { "aria-labelledby": titleId } },
      el("h3", { id: titleId, text: `Confirm: ${label}` }),
      el("p", { text: "This was a preview: nothing has changed yet." }),
      summary ? el("p", { text: summary }) : null,
      el("label", { htmlFor: inputId, text: `To make this change, type ${op.confirm}` }),
      input, hint, cancel, confirm);
    const finish = (word) => {
      if (openForm !== finish) return;
      openForm = null;
      openFormEl = null;
      box.replaceChildren();
      resolve(word);
    };
    openForm = finish;
    openFormEl = form;
    input.addEventListener("input", () => {
      const ready = String(input.value ?? "").trim() === op.confirm;
      confirm.setAttribute("aria-disabled", ready ? "false" : "true");
    });
    form.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        if (event.preventDefault) event.preventDefault();
        finish(null);
      }
    });
    cancel.addEventListener("click", () => finish(null));
    form.addEventListener("submit", (event) => {
      if (event && event.preventDefault) event.preventDefault();
      const word = String(input.value ?? "").trim();
      if (word !== op.confirm) {
        hint.setAttribute("role", "alert");
        hint.textContent = `That is not ${op.confirm}. Nothing changed. ${cancelNote(op.confirm)}`;
        if (input.focus) input.focus();
        return;
      }
      finish(word);
    });
    box.replaceChildren(form);
    if (input.focus) input.focus();
  });
}

async function click(api, op, page, fields = [], button = null) {
  if (inFlight) return;  // A run or a question is open: this click does nothing.
  const label = labelOf(op);
  const given = readFields(fields);
  if (given.error) {
    say(page.out, `${label}: ${given.error}`);
    if (given.field.box.focus) given.field.box.focus();
    return;
  }
  const seq = ++runSeq;
  let asked = false;
  setBusy(true);
  busy(page.out, label);
  try {
    let result = await run(api, op, op.writes ? { ...given.input, dry_run: true } : given.input, "");
    if (seq !== runSeq) return;
    // `ran: true` on the dry-run call: the operation did run (task.run of a task that does not write runs at once).
    // That is the real result: show it, and do not ask for the word (a second call would run it again).
    if (op.writes && !failed(result) && result.ran !== true) {
      if (!op.confirm) {
        // Writes are off on this surface (books.yaml `fava: {writes: true}` turns them on): no word to type.
        render(page.out, `${label}: a preview only — nothing changed (writes are off on this page)`, result);
        return;
      }
      render(page.out, `${label}: a preview — nothing has changed yet`, result);
      asked = true;
      const word = await askWord(page.confirm, op, label, result);
      if (word === null) {
        say(page.out, `${label}: cancelled. Nothing changed.`);
        return;
      }
      busy(page.out, label);
      result = await run(api, op, { ...given.input, dry_run: false }, word);
      if (seq !== runSeq) return;
    }
    render(page.out, `${label}: ${failed(result) ? "could not finish" : "done"}`, result);
  } catch (error) {
    if (seq === runSeq) say(page.out, `${label}: ${error}`);
  } finally {
    if (seq === runSeq) {
      setBusy(false);
      if (asked && button && button.focus) button.focus();  // Back where the person was, after the form.
    }
  }
}

// One row: a visible label and a box for each required field, the button, and a visible hint.
function row(api, op, page, writesOn) {
  const fields = requiredFields(op);
  // A required field that cannot be typed in a box (a list, an object): no button, as the run would fail.
  if (fields.some((f) => !f.kind)) return null;
  const label = labelOf(op);
  const hintId = newId("bookbot-hint");
  const parts = [];
  for (const field of fields) {
    const id = newId("bookbot-field");
    field.box = el("input", { id, type: "text", placeholder: field.title.toLowerCase(),
      attrs: { "aria-describedby": hintId } });
    parts.push(el("label", { htmlFor: id, text: `${field.title} ` }), field.box);
  }
  const preview = op.writes && !writesOn;
  const button = el("button", { type: "button", text: preview ? `${label} (preview only)` : label,
    attrs: { "aria-describedby": hintId } });
  button.addEventListener("click", () => click(api, op, page, fields, button));
  actions.push(button);
  const help = [String(op.help || "").split("\n")[0], ...fields.map((f) => f.help).filter(Boolean)].join(" ").trim();
  const hint = el("p", { id: hintId, className: "bookbot-hint", text: help });
  return el("div", { className: "bookbot-op" }, ...parts, button, hint);
}

const SIDEPANE_STYLE_ID = "bookbot-sidepane-style";
const SIDEPANE_CSS = `
@media screen and (width <= 1100px) {
  :root { --aside-width: 0px; --bb-drawer-width: 200px; --bb-drawer-z: 10; }
  :root body { grid-template: "header" auto "main" 1fr / minmax(0,1fr); }
  :root body > aside { position: fixed; inset: 0 auto 0 0; z-index: var(--bb-drawer-z); width: var(--bb-drawer-width); margin-left: calc(-1 * var(--bb-drawer-width)); visibility: hidden; transition: var(--transitions); transition-property: margin-left; }
  :root body > aside.active { margin-left: 0; visibility: visible; }
  :root body > .overlay { position: fixed; inset: 0; z-index: var(--bb-drawer-z); background: var(--overlay-wrapper-background); cursor: pointer; }
  :root body > .aside-buttons { position: absolute; top: 5px; left: 4px; z-index: var(--z-index-floating-ui); display: flex; flex-direction: row; gap: 2px; }
  :root body > .aside-buttons.active { position: fixed; left: calc(var(--bb-drawer-width) + 4px); z-index: var(--bb-drawer-z); }
  :root body > .aside-buttons > * { width: 40px; height: 42px; display: grid; place-items: center; padding: 0; color: #fff; background: transparent; border: 0; }
  :root body > .aside-buttons.active > * { background: var(--sidebar-background); color: var(--mobile-button-text); }
  :root body > header { padding-left: 88px; }
  :root body > header h1 { white-space: nowrap; text-overflow: ellipsis; flex: 0 1 auto; min-width: 0; }
  :root body > header .flex-row { flex: 0 1 auto; min-width: 0; max-width: 100%; }
  :root body > header .flex-row > span { flex: 1 1 0; min-width: 3.5em; }
  :root body > header .flex-row input { width: 100%; min-width: 0; }
}
@media screen and (width >= 700px) and (width <= 1100px) {
  :root body > header { flex-wrap: nowrap; }
  :root body > header h1 { min-width: 9em; }
  :root body > header .flex-row { flex-wrap: nowrap; }
}
@media print {
  :root body > .overlay { display: none; }
}
@media (width >= 986px) { #favaDashboardsApp .MuiBox-root:has(> .MuiCard-root) { min-width: 340px; } }
@media (width <= 767px) { #favaDashboardsApp > div > .MuiStack-root:last-of-type { margin: 0 -16px -16px; } }
`;

let compactSidebarEnabled = false;
let escapeBound = false;

function installSidepaneStyle() {
  if (typeof document === "undefined" || !document.head) return;
  if (typeof document.getElementById === "function" && document.getElementById(SIDEPANE_STYLE_ID)) return;
  const style = document.createElement("style");
  style.id = SIDEPANE_STYLE_ID;
  style.textContent = SIDEPANE_CSS;
  document.head.appendChild(style);
}

function removeSidepaneStyle() {
  if (typeof document === "undefined" || typeof document.getElementById !== "function") return;
  const existing = document.getElementById(SIDEPANE_STYLE_ID);
  if (existing && typeof existing.remove === "function") existing.remove();
}

async function loadSidepaneConfig(ctx) {
  if (!ctx || !ctx.api || typeof ctx.api.get !== "function") return true;
  try {
    const cfg = await ctx.api.get("ui_config", {});
    if (cfg && typeof cfg.compact_sidebar === "boolean") return cfg.compact_sidebar;
  } catch {
    return true;
  }
  return true;
}

// Close Fava 1.31's sidebar drawer through its Svelte click handler so component state stays in sync.
function closeDrawer({ restoreFocus = false } = {}) {
  if (typeof document === "undefined" || typeof document.querySelector !== "function") return false;
  const aside = document.querySelector("body > aside.active");
  const buttons = document.querySelector("body > .aside-buttons.active");
  const overlay = document.querySelector("body > .overlay");
  if (!aside && !buttons && !overlay) return false;
  const toggle = document.querySelector("body > .aside-buttons > button");
  const focusWasInsideAside = Boolean(
    restoreFocus &&
    aside &&
    typeof aside.contains === "function" &&
    document.activeElement &&
    aside.contains(document.activeElement),
  );
  if (overlay && typeof overlay.click === "function") {
    overlay.click();
  } else if (toggle && typeof toggle.click === "function") {
    toggle.click();
  } else {
    aside?.classList?.remove("active");
    buttons?.classList?.remove("active");
    overlay?.remove?.();
  }
  if (focusWasInsideAside && toggle && typeof toggle.focus === "function") toggle.focus();
  return true;
}

function onKeyDown(event) {
  if (!compactSidebarEnabled || !event || event.key !== "Escape" || event.defaultPrevented) return;
  if (hasActiveForm()) return;
  if (typeof document !== "undefined" && typeof document.querySelector === "function" &&
      document.querySelector("dialog[open]")) {
    return;
  }
  if (closeDrawer({ restoreFocus: true }) && typeof event.preventDefault === "function") {
    event.preventDefault();
  }
}

export default {
  async init(ctx) {
    compactSidebarEnabled = await loadSidepaneConfig(ctx);
    if (!compactSidebarEnabled) {
      removeSidepaneStyle();
      return;
    }
    installSidepaneStyle();
    if (!escapeBound && typeof document !== "undefined" && typeof document.addEventListener === "function") {
      document.addEventListener("keydown", onKeyDown);
      escapeBound = true;
    }
  },
  onPageLoad() {
    if (openForm && !hasActiveForm()) closeForm();
    if (compactSidebarEnabled) closeDrawer({ restoreFocus: true });
  },
  async onExtensionPageLoad(ctx) {
    const out = document.getElementById("bookbot-result");
    const legacy = document.getElementById("bookbot-buttons");  // The page of an older template: one box.
    const readBox = document.getElementById("bookbot-read") || legacy;
    const writeBox = document.getElementById("bookbot-write") || readBox;
    if (!readBox || !out) return;
    const page = { out, confirm: document.getElementById("bookbot-confirm") || out };
    const listing = await ctx.api.get("operations", {});
    readBox.replaceChildren();
    actions.length = 0;  // A new page: its own buttons, and no run of the old one.
    runSeq += 1;
    inFlight = false;
    openForm = null;
    openFormEl = null;
    if (writeBox !== readBox) writeBox.replaceChildren();
    if (listing.ok === false) {
      say(out, `Bookbot: ${listing.error}`);
      return;
    }
    const ops = (listing.operations || []).filter((o) => o.ui);
    const writesOn = listing.writes === true;
    for (const op of ops) {
      const node = row(ctx.api, op, page, writesOn);
      if (node) (op.writes ? writeBox : readBox).append(node);
    }
    const hint = document.getElementById("bookbot-write-hint");
    if (hint) hint.textContent = !ops.some((o) => o.writes) ? NO_WRITES : writesOn ? WRITES_ON : WRITES_OFF;
  },
};
