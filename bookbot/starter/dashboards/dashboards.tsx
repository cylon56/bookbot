// The starter dashboards of bookbot, for fava-dashboards 2.x (one file: fava-dashboards reads no other).
// bookbot init wrote this file. It is yours: edit it, or edit the sources and build again (see
// docs/dashboards.md of bookbot). Built from src/pages/index.tsx of bookbot and the files it imports.
// While nobody edits it, `bookbot fava --household` replaces it with the pages of a newer bookbot. The
// next line tells that: the version, and a hash of all that follows it.
// bookbot-dashboards 0.6.1 sha256:fbca9a3ae3a167522068b77115ffe3a3057d798e0c35c7d7b3060e5ac1f0f827
// src/pages/index.tsx
import { defineConfig } from "fava-dashboards";

// src/kit/theme.tsx
var THEMES = {
  light: {
    GOOD: "#1a7a33",
    BAD: "#b92f26",
    ATTENTION: "#8f5600",
    NEUTRAL: "#2f6fb0",
    ON_NEUTRAL: "#ffffff",
    MUTED: "#5f6066",
    INK: "#1d1e22",
    SURFACE: "#ffffff",
    SOFT: "#f7f8fa",
    BORDER: "#e2e3e7",
    FIELD: "#7d7f87",
    FLOW: "#878b94",
    GROUPS: {
      blue: "#2f6fb0",
      orange: "#c25e00",
      green: "#2e7d3a",
      red: "#c8372d",
      teal: "#00796b",
      yellow: "#8f6d00",
      purple: "#7b4fa6",
      pink: "#c2407f",
      brown: "#7a5540",
      gray: "#6b6c72"
    }
  },
  dark: {
    GOOD: "#4cbb6c",
    BAD: "#f0776b",
    ATTENTION: "#e0a43a",
    NEUTRAL: "#5ea8e6",
    ON_NEUTRAL: "#10151b",
    MUTED: "#a6a7af",
    INK: "#e8e8ea",
    SURFACE: "#121212",
    SOFT: "#1c1d20",
    BORDER: "#45464d",
    FIELD: "#7f828a",
    FLOW: "#65686e",
    GROUPS: {
      blue: "#5ea8e6",
      orange: "#f0953f",
      green: "#4cbb6c",
      red: "#ef6b5e",
      teal: "#4fc1b4",
      yellow: "#d9b93b",
      purple: "#b48be0",
      pink: "#ee86b7",
      brown: "#c09a7d",
      gray: "#9a9ba3"
    }
  }
};
function dark() {
  if (typeof window === "undefined") return false;
  const root = typeof document !== "undefined" && document.documentElement;
  const named = root && root.style && root.style.colorScheme || "";
  if (named === "light" || named === "dark") return named === "dark";
  return !!window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
}
var DARK = dark();
var THEME = DARK ? THEMES.dark : THEMES.light;
var { GOOD, BAD, ATTENTION, NEUTRAL, ON_NEUTRAL, MUTED, INK, SURFACE, SOFT, BORDER, FIELD, FLOW } = THEME;
var groupColor = (name) => Object.hasOwn(THEME.GROUPS, name) ? THEME.GROUPS[name] : THEME.GROUPS.gray;
var PALETTE = Object.values(THEME.GROUPS);
function signColor(value, { goodWhen = "up" } = {}) {
  if (value == null || !isFinite(value) || Math.abs(value) < 5e-3) return MUTED;
  return value > 0 === (goodWhen === "up") ? GOOD : BAD;
}
var inColor = (color) => color ? { color } : void 0;
var onColor = (background) => ({ background });
var AXIS = { color: MUTED, fontSize: 15 };
var SPLIT_LINE = { lineStyle: { color: BORDER } };
var STYLE_ID = "bookbot-style";
var STYLE = `
.bb { color: ${INK}; font-size: 15px; line-height: 1.5; }
.bb h2, .bb h3, .bb p, .bb ul, .bb dl, .bb dd { margin: 0; }
.bb-full { height: 100%; }
.bb-stack { display: flex; flex-direction: column; gap: 16px; }
.bb-muted { color: ${MUTED}; }
.bb-note { color: ${MUTED}; font-size: 15px; margin-top: 8px; }
.bb-cards { display: flex; flex-wrap: wrap; gap: 12px; }
.bb-card { flex: 1; min-width: 190px; min-height: 44px; padding: 12px 16px; border: 1px solid ${BORDER};
  border-radius: 8px; background: ${SOFT}; color: ${INK}; font: inherit; text-align: left;
  display: flex; flex-direction: column; justify-content: flex-start; box-sizing: border-box; }
button.bb-card { cursor: pointer; border-color: ${FIELD}; }
.bb-card-label { display: block; font-size: 15px; color: ${MUTED}; }
.bb-card-value { display: block; font-size: 26px; font-weight: 600; margin-top: 4px; line-height: 1.2; }
.bb-card-note { display: block; font-size: 15px; color: ${MUTED}; margin-top: 4px; line-height: 1.35; }
.bb-button { font: inherit; font-size: 15px; min-height: 44px; min-width: 44px; padding: 8px 16px; cursor: pointer;
  border: 1px solid ${FIELD}; border-radius: 8px; background: ${SURFACE}; color: ${INK}; box-sizing: border-box;
  display: inline-flex; align-items: center; justify-content: center; text-decoration: none; }
.bb-button[aria-pressed="true"], .bb-button.bb-main { background: ${NEUTRAL}; border-color: ${NEUTRAL};
  color: ${ON_NEUTRAL}; }
.bb-button[aria-pressed="true"] { text-decoration: underline; }
.bb-button:disabled, .bb-button[aria-disabled="true"] { background: ${SOFT}; border-color: ${BORDER};
  color: ${MUTED}; cursor: default; }
.bb-open { font: inherit; font-size: 15px; min-height: 44px; min-width: 44px; padding: 4px 0; border: 0;
  background: none; color: ${NEUTRAL}; text-decoration: underline; text-align: left; cursor: pointer; }
.bb :focus-visible, .bb:focus-visible { outline: 3px solid ${NEUTRAL}; outline-offset: 2px; }
.bb-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.bb-row > .bb-grow { flex: 1; min-width: 160px; }
.bb-pill { display: inline-block; font-size: 15px; padding: 2px 10px; border-radius: 12px; background: ${NEUTRAL};
  color: ${ON_NEUTRAL}; }
.bb-field { font: inherit; font-size: 16px; min-height: 44px; padding: 8px 10px; border: 1px solid ${FIELD};
  border-radius: 8px; background: ${SURFACE}; color: ${INK}; box-sizing: border-box; max-width: 100%; margin: 0; }
.bb-label { display: flex; flex-direction: column; gap: 4px; font-size: 15px; color: ${MUTED}; }
.bb-check { display: flex; align-items: center; gap: 10px; min-height: 44px; font-size: 15px; cursor: pointer; }
.bb-check input { width: 22px; height: 22px; margin: 0; flex: none; }
.bb-scroll { overflow-x: auto; }
.bb-table { width: 100%; border-collapse: collapse; font-size: 15px; }
.bb-table th, .bb-table td { padding: 6px 10px; text-align: left; border: 0; border-bottom: 1px solid ${BORDER};
  background: none; color: ${INK}; font-size: 15px; }
.bb-table tbody tr { background: none; }
.bb-table tbody tr:nth-child(even) { background: ${SOFT}; }
.bb-table thead th { color: ${MUTED}; font-weight: 600; }
.bb-table tbody th { font-weight: 400; }
.bb-table tbody th.bb-inner { padding-left: 34px; }
.bb-table .bb-num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.bb-table tr.bb-total th, .bb-table tr.bb-total td { font-weight: 600; }
.bb-table tr.bb-press { cursor: pointer; }
.bb-table tr.bb-press:hover { background: ${SOFT}; }
.bb-dialog { width: min(720px, calc(100vw - 24px)); max-height: calc(100vh - 24px); padding: 0; overflow: auto;
  border: 1px solid ${FIELD}; border-radius: 12px; background: ${SURFACE}; color: ${INK}; box-sizing: border-box; }
.bb-dialog::backdrop { background: rgba(0, 0, 0, 0.5); }
.bb-dialog-head { display: flex; align-items: center; gap: 8px; padding: 12px 16px; position: sticky; top: 0;
  background: ${SURFACE}; border-bottom: 1px solid ${BORDER}; z-index: 1; }
.bb-dialog-head h2 { flex: 1; font-size: 20px; line-height: 1.3; overflow-wrap: anywhere; color: ${INK}; }
.bb-dialog-body { padding: 16px; display: flex; flex-direction: column; gap: 16px; overflow-wrap: anywhere; }
.bb-amount { font-size: 28px; font-weight: 600; }
.bb-facts { display: grid; grid-template-columns: max-content 1fr; gap: 6px 16px; }
.bb-facts dt { color: ${MUTED}; }
.bb-list { list-style: none; padding: 0; }
.bb-list li { margin: 0; }
.bb-pick { display: flex; flex-direction: column; align-items: stretch; gap: 8px; }
.bb-options { max-height: 300px; overflow-y: auto; border: 1px solid ${FIELD}; border-radius: 8px; }
.bb-options-title { padding: 8px 12px 2px; color: ${MUTED}; font-weight: 600; font-size: 15px; }
.bb-option { min-height: 44px; padding: 10px 12px; box-sizing: border-box; cursor: pointer; }
.bb-option[aria-selected="true"] { background: ${NEUTRAL}; color: ${ON_NEUTRAL}; }
.bb-swatch { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 8px; }
.bb-box { border: 1px solid ${FIELD}; border-radius: 8px; padding: 12px; display: flex; flex-direction: column;
  gap: 12px; }
.bb-warn { border-left: 4px solid ${ATTENTION}; padding: 4px 12px; }
.bb-toast { position: fixed; left: 50%; bottom: 16px; transform: translateX(-50%); z-index: 5; display: flex;
  align-items: center; gap: 12px; padding: 8px 16px; max-width: calc(100vw - 24px); box-sizing: border-box;
  border: 2px solid ${NEUTRAL}; border-radius: 10px; background: ${SURFACE}; color: ${INK}; }
.bb-dialog .bb-toast { position: static; transform: none; margin: 0 16px 16px; }
.headerline h3 a { display: inline-flex; align-items: center; min-height: 44px; min-width: 44px; }
`;
function installStyle(id = STYLE_ID, text2 = STYLE) {
  if (typeof document === "undefined" || !document.head || document.getElementById(id)) return;
  const el = document.createElement("style");
  el.id = id;
  el.textContent = text2;
  document.head.appendChild(el);
}

// src/kit/format.tsx
var cache = /* @__PURE__ */ new Map();
function numberFormat(ccy, digits, compact) {
  const key = `${ccy}|${digits}|${compact}`;
  if (!cache.has(key)) {
    const options = { maximumFractionDigits: digits, minimumFractionDigits: compact ? 0 : digits, ...compact ? { notation: "compact" } : {} };
    let format;
    try {
      const f = new Intl.NumberFormat(void 0, { style: "currency", currency: ccy, ...options });
      format = (v) => f.format(v);
    } catch (e) {
      const f = new Intl.NumberFormat(void 0, options);
      format = (v) => `${f.format(v)} ${ccy}`;
    }
    cache.set(key, format);
  }
  return cache.get(key);
}
var clean = (v) => v == null || !isFinite(v) || Math.abs(v) < 5e-3 ? 0 : v;
function money(ccy) {
  const full = numberFormat(ccy, 2, false);
  const short = numberFormat(ccy, 0, false);
  const axis = numberFormat(ccy, 1, true);
  return {
    ccy,
    full: (v) => full(clean(v)),
    short: (v) => short(clean(v)),
    axis: (v) => axis(clean(v)),
    cents: (c) => full(clean(c == null ? c : c / 100)),
    size: (c) => full(clean(c == null ? c : Math.abs(c) / 100)),
    signed: (v) => Math.abs(clean(v)) < 0.5 ? short(0) : `${v > 0 ? "+" : "\u2212"}${short(Math.abs(v))}`
  };
}
var pct = (v) => v == null || !isFinite(v) ? "" : `${Math.round(v * 100)}%`;
var leaf = (account) => String(account).split(":").pop();
function plainName(account) {
  const [first, ...rest] = leaf(account).split("-");
  const word = (w) => /^[A-Za-z]+$/.test(w) && w !== w.toUpperCase() ? w.toLowerCase() : w;
  return [first, ...rest.filter(Boolean).map(word)].join(" ");
}
var plural = (n, word, many = `${word}s`) => `${n} ${n === 1 ? word : many}`;

// src/kit/money.tsx
var MOST_CENTS = 99999999999999;
function toCents(value) {
  if (value == null || value === "") return null;
  if (typeof value === "string") {
    const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value.trim());
    if (!m) return null;
    const digits = (m[3] || "").padEnd(3, "0");
    const cents2 = Number(m[2]) * 100 + Number(digits.slice(0, 2)) + (digits[2] >= "5" ? 1 : 0);
    return Number.isSafeInteger(cents2) ? m[1] && cents2 ? -cents2 : cents2 : null;
  }
  const cents = Math.round(Math.abs(value) * 100 + 1e-7);
  return Number.isSafeInteger(cents) ? value < 0 && cents ? -cents : cents : null;
}
function parseCents(text2) {
  let s = String(text2 ?? "").normalize("NFKC").replace(/[\s']/g, "").replace(/^\p{Sc}|\p{Sc}$/gu, "");
  if (!/^[\d.,]+$/.test(s) || !/\d/.test(s)) return null;
  const mark = Math.max(s.lastIndexOf("."), s.lastIndexOf(","));
  let cents = "";
  if (mark >= 0) {
    const sign = s[mark];
    const both = s.includes(".") && s.includes(",");
    const tail = s.slice(mark + 1);
    const alone = !both && s.indexOf(sign) === mark;
    if (alone ? !(sign === "," && tail.length === 3 && mark > 0 && mark <= 3) : both) {
      if (s.indexOf(sign) !== mark || tail.length > 2) return null;
      cents = tail;
      s = s.slice(0, mark);
    }
    if (/[.,]/.test(s)) {
      if (!/^[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*$/.test(s)) return null;
      s = s.replace(/[.,]/g, "");
    }
  }
  const out = Number(s || "0") * 100 + Number(cents.padEnd(2, "0"));
  return Number.isSafeInteger(out) && out <= MOST_CENTS ? out : null;
}
function centsText(cents) {
  const n = Math.abs(cents);
  return `${cents < 0 ? "-" : ""}${Math.floor(n / 100)}.${String(n % 100).padStart(2, "0")}`;
}
var sumCents = (list3) => list3.reduce((s, n) => s + n, 0);
function rowCents(rows, total) {
  const cents = rows.map((r) => r.touched ? r.text.trim() === "" ? 0 : parseCents(r.text) : 0);
  const free = rows.map((r) => !r.touched).lastIndexOf(true);
  if (free >= 0) cents[free] = Math.max(0, total - sumCents(cents.map((c) => c ?? 0)));
  return cents;
}
var leftOf = (rows, total) => total - sumCents(rowCents(rows, total).map((c) => c ?? 0));
function fillRow(rows, index, total) {
  const cents = rowCents(rows, total);
  const free = rows.map((r) => !r.touched).lastIndexOf(true);
  if (free >= 0 && free !== index) cents[free] = 0;
  const others = sumCents(cents.map((c, i) => i === index ? 0 : c ?? 0));
  const rest = total - others;
  if (rest <= 0) return rows;
  return rows.map((r, i) => i === index ? { ...r, text: centsText(rest), touched: true } : r);
}
function splitParts(rows, total) {
  const parts = /* @__PURE__ */ new Map();
  rowCents(rows, total).forEach((cents, i) => {
    if (cents) parts.set(rows[i].category, (parts.get(rows[i].category) || 0) + cents);
  });
  return [...parts].map(([category2, cents]) => ({ category: category2, cents }));
}
function splitProblem(rows, total) {
  const cents = rowCents(rows, total);
  if (cents.some((c) => c === null)) return "One amount is not a number like 12.50.";
  if (leftOf(rows, total) !== 0) return "The parts do not add up to the total yet.";
  if (rows.some((r, i) => cents[i] && !r.category)) return "Choose a category for each part.";
  return "";
}

// src/kit/dates.tsx
var pad2 = (n) => String(n).padStart(2, "0");
var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
var monthOf = (iso) => String(iso).slice(0, 7);
var ym = (year, month) => `${year}-${pad2(month)}`;
function addMonths(month, k) {
  const [y, m] = month.split("-").map(Number);
  const i = y * 12 + m - 1 + k;
  return ym(Math.floor(i / 12), i % 12 + 1);
}
function monthsFrom(a, b) {
  const out = [];
  for (let m = a; m <= b && out.length < 1200; m = addMonths(m, 1)) out.push(m);
  return out;
}
function monthEnd(month) {
  const [y, m] = month.split("-").map(Number);
  return `${month}-${pad2(new Date(Date.UTC(y, m, 0)).getUTCDate())}`;
}
var monthName = (month) => `${MONTHS[Number(month.slice(5, 7)) - 1]} ${month.slice(0, 4)}`;
var monthShort = (month) => `${MONTHS[Number(month.slice(5, 7)) - 1]} ${month.slice(2, 4)}`;
var dateName = (iso) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${Number(iso.slice(8, 10))}, ${iso.slice(0, 4)}`;
function today() {
  const d = /* @__PURE__ */ new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
var daysSince = (iso) => Math.round((Date.parse(today()) - Date.parse(iso)) / 864e5);
var dayDiff = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);

// src/kit/query.tsx
var cache2 = /* @__PURE__ */ new WeakMap();
function cachedQuery(ledger, bql) {
  let byText = cache2.get(ledger);
  if (!byText) cache2.set(ledger, byText = /* @__PURE__ */ new Map());
  if (!byText.has(bql)) {
    const promise = Promise.resolve().then(() => ledger.query(bql));
    byText.set(bql, promise);
    promise.catch(() => byText.delete(bql));
  }
  return byText.get(bql);
}
function once(fn) {
  const results = /* @__PURE__ */ new WeakMap();
  return (ledger, ...args) => {
    let byArgs = results.get(ledger);
    if (!byArgs) results.set(ledger, byArgs = /* @__PURE__ */ new Map());
    const key = JSON.stringify(args);
    if (!byArgs.has(key)) {
      const promise = Promise.resolve().then(() => fn(ledger, ...args));
      byArgs.set(key, promise);
      promise.catch(() => byArgs.delete(key));
    }
    return byArgs.get(key);
  };
}
function str(text2) {
  const s = String(text2);
  return s.includes("'") ? `"${s.replace(/"/g, "")}"` : `'${s}'`;
}
function amountIn(inventory, ccy) {
  if (typeof inventory === "number") return inventory;
  if (!inventory || typeof inventory !== "object") return 0;
  const v = inventory[ccy];
  return typeof v === "number" && isFinite(v) ? v : 0;
}

// src/kit/link.tsx
import React from "react";
function base() {
  try {
    const el = typeof document !== "undefined" && document.getElementById("ledger-data");
    const url = el && JSON.parse(el.textContent || "{}").base_url;
    if (url) return String(url).replace(/\/$/, "");
  } catch (e) {
  }
  return "/" + window.location.pathname.split("/")[1];
}
var keep = (ledger, url) => ledger && typeof ledger.urlFor === "function" ? ledger.urlFor(url) : url;
var slug = (name) => name.replace(/[^a-zA-Z0-9]/g, "-").replace(/-{2,}/g, "_").toLowerCase();
function dashboardUrl(ledger, name, values = {}) {
  const query2 = new URLSearchParams({ dashboard: slug(name) });
  for (const [k, v] of Object.entries(values)) if (v) query2.set(k, written(v));
  return keep(ledger, `${base()}/extension/FavaDashboards/?${query2}`);
}
var accountUrl = (ledger, account) => keep(ledger, `${base()}/account/${account}/`);
var entryUrl = (id) => `${base()}/journal/#context-${id}`;
function written(value) {
  const text2 = String(value);
  try {
    return String(JSON.parse(text2)) === text2 ? text2 : JSON.stringify(text2);
  } catch (e) {
    return text2;
  }
}
function read(text2) {
  if (!/^".*"$/s.test(text2)) return text2;
  try {
    return String(JSON.parse(text2));
  } catch (e) {
    return text2;
  }
}
var listeners = /* @__PURE__ */ new Set();
var query = () => typeof window === "undefined" ? "" : window.location.search || "";
function subscribe(listener) {
  listeners.add(listener);
  window.addEventListener("popstate", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("popstate", listener);
  };
}
function useAddress() {
  const text2 = React.useSyncExternalStore(subscribe, query);
  return React.useMemo(() => Object.fromEntries([...new URLSearchParams(text2)].map(([k, v]) => [k, read(v)])), [text2]);
}
function setAddress(values, { replace = false } = {}) {
  const url = new URL(window.location.href);
  for (const [k, v] of Object.entries(values)) {
    if (v) url.searchParams.set(k, written(v));
    else url.searchParams.delete(k);
  }
  if (url.href === window.location.href) return;
  window.history[replace ? "replaceState" : "pushState"](window.history.state, "", url.href);
  for (const listener of [...listeners]) listener();
}
var MOVED = { "net-worth": "net-worth", spending: "spending", "income-and-expenses": "income-and-expenses" };
function movedAddress(href) {
  const url = new URL(href, window.location.href);
  const part = url.searchParams.get("dashboard");
  if (url.origin !== new URL(window.location.href).origin || !/\/extension\/FavaDashboards\/?$/.test(url.pathname) || !Object.hasOwn(MOVED, part || "")) return href;
  url.searchParams.set("dashboard", "more-charts");
  url.searchParams.set("chart", MOVED[part]);
  return url.href;
}
function followMovedPages() {
  if (typeof window === "undefined" || !window.history || window.history.bookbotMoved) return;
  const now = movedAddress(window.location.href);
  if (now !== window.location.href) window.history.replaceState(window.history.state, "", now);
  for (const name of ["pushState", "replaceState"]) {
    const go = window.history[name];
    if (typeof go !== "function") continue;
    window.history[name] = function(state2, title, url) {
      return go.call(this, state2, title, url == null ? url : movedAddress(String(url)));
    };
  }
  window.history.bookbotMoved = true;
}

// src/kit/store.tsx
import React2 from "react";
var ROOT = "/_bookbot/";
var CSRF_HEADER = "X-Bookbot-CSRF";
var state = { mode: "none", epoch: 0, settings: null };
var listeners2 = /* @__PURE__ */ new Set();
var subscribe2 = (listener) => {
  listeners2.add(listener);
  return () => listeners2.delete(listener);
};
function change(values) {
  state = { ...state, ...values };
  for (const listener of [...listeners2]) listener();
}
var useStore = () => React2.useSyncExternalStore(subscribe2, () => state);
var canSave = (store) => store.mode === "household";
var Refused = class extends Error {
  constructor(data, status = 0) {
    super(data.error || "bookbot could not do that.");
    this.code = data.code || "not-allowed";
    this.status = status;
    this.preview = data.preview || null;
  }
};
var GONE = "bookbot does not answer any more. Open your books again, and look at what was saved.";
async function ask(route, init = {}) {
  let answer;
  let data;
  try {
    answer = await fetch(ROOT + route, { credentials: "same-origin", cache: "no-store", ...init });
  } catch (e) {
    change({ mode: "none" });
    session.asked = null;
    throw new Refused({ code: "gone", error: GONE });
  }
  try {
    data = await answer.json();
  } catch (e) {
    data = {};
  }
  if (!answer.ok || !data || data.ok === false) throw new Refused(data || {}, answer.status);
  return data;
}
var csrf = "";
function session({ again = false } = {}) {
  if (again) session.asked = null;
  if (!session.asked) {
    const asked = ask("session").catch(() => ({})).then((got) => {
      csrf = got.mode === "household" && got.csrf ? got.csrf : "";
      const mode = csrf ? "household" : got.mode === "read-only" ? "read-only" : "none";
      if (mode !== state.mode) change({ mode, epoch: state.epoch + (state.settings && mode !== "none" ? 1 : 0) });
      return mode;
    });
    session.asked = asked;
  }
  return session.asked;
}
session.asked = null;
var get = (route, args = {}) => {
  const query2 = new URLSearchParams(args).toString();
  return ask(query2 ? `${route}?${query2}` : route);
};
async function post(route, body) {
  await session();
  const send = () => ask(route, {
    method: "POST",
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", [CSRF_HEADER]: csrf }
  });
  const used = csrf;
  try {
    return await send();
  } catch (e) {
    if (e.status !== 403) throw e;
    await session({ again: true });
    if (!csrf || csrf === used) throw e;
    try {
      return await send();
    } catch (second) {
      second.renewed = true;
      throw second;
    }
  }
}
var entry = (place) => get("entry", place).then((got) => got.entry);
var storeHistory = (place) => get("store-history", place);
var OTHER = { id: "everything-else", name: "Everything else", color: "gray" };
function settingsOf(got, lists) {
  const prefs = got ? got.prefs : null;
  const names = new Map(Object.entries(lists && lists.names || {}));
  const byAccount = new Map((prefs && prefs.categories || []).map((c) => [c.account, c.group]));
  const groups = prefs ? prefs.groups : [OTHER];
  const known = new Map(groups.map((g) => [g.id, g]));
  return {
    asked: !!prefs,
    simple: prefs ? prefs.view.simple !== false : false,
    taxes: prefs ? prefs.view.spending_includes_taxes !== false : true,
    name: (account) => /(^|:)Uncategorized$/.test(account) ? "Not sorted yet" : names.get(account) || plainName(account),
    groups,
    group: (account) => known.get(byAccount.get(account)) || known.get(OTHER.id) || OTHER,
    categories: lists && lists.categories || [],
    transfers: lists && lists.transfers || [],
    prefs,
    warning: got ? got.warning || "" : ""
  };
}
var DEFAULTS = settingsOf(null, null);
var loading = { epoch: -1, promise: null };
function settings() {
  if (loading.epoch !== state.epoch) {
    const { epoch } = state;
    const promise = session().then(async (mode) => {
      if (mode === "none") return state.settings || DEFAULTS;
      try {
        return settingsOf(...await Promise.all([get("prefs"), get("categories")]));
      } catch (e) {
        return state.settings || DEFAULTS;
      }
    }).then((found) => {
      if (epoch === state.epoch && state.settings !== found) change({ settings: found });
      return found;
    });
    loading = { epoch, promise };
  }
  return loading.promise;
}
var preview = (action, input) => post("preview", { action, input });
async function commit(previewId) {
  try {
    return await post("commit", { preview_id: previewId });
  } finally {
    saved();
  }
}
function saved() {
  change({ epoch: state.epoch + 1 });
}
async function saveNow(action, input) {
  const seen = await preview(action, input);
  return commit(seen.preview_id);
}
var renewed = /* @__PURE__ */ new WeakMap();
function freshLedger(ledger) {
  const { epoch } = state;
  if (!epoch) return Promise.resolve(ledger);
  const known = renewed.get(ledger);
  if (known && known.epoch === epoch) return known.promise;
  const promise = datesOf().then((data) => ({ ...ledger, ...data }));
  renewed.set(ledger, { epoch, promise });
  return promise;
}
async function datesOf() {
  try {
    const filters = new URLSearchParams();
    const here = new URLSearchParams(window.location.search);
    for (const name of ["time", "account", "filter"]) if (here.get(name)) filters.set(name, here.get(name));
    const answer = await fetch(new URL(
      `${base()}/extension/FavaDashboards/v2_ledger?${filters}`,
      window.location.href
    ).href);
    const { success, data } = await answer.json();
    return success ? data.ledgerData : {};
  } catch (e) {
    return {};
  }
}
function useLoaded(ledger, load, deps = []) {
  const { epoch } = useStore();
  const [got, setGot] = React2.useState({});
  React2.useEffect(() => {
    let wanted = true;
    Promise.all([freshLedger(ledger), settings()]).then(([fresh, found]) => load(fresh, found)).then(
      (value) => wanted && setGot({ value, done: true }),
      (error) => wanted && setGot({ error, done: true })
    );
    return () => {
      wanted = false;
    };
  }, [ledger, epoch, ...deps]);
  return got;
}

// src/kit/simple-view.tsx
import React4 from "react";

// src/kit/dialog.tsx
import React3 from "react";
var shown = { views: [], toast: null, asking: null, host: "" };
var unsaved = false;
var opener = null;
var count = 0;
var hosts = /* @__PURE__ */ new Set();
var listeners3 = /* @__PURE__ */ new Set();
var subscribe3 = (listener) => {
  listeners3.add(listener);
  return () => listeners3.delete(listener);
};
function change2(values) {
  shown = { ...shown, ...values };
  for (const listener of [...listeners3]) listener();
}
var useShown = () => React3.useSyncExternalStore(subscribe3, () => shown);
var active = () => typeof document === "undefined" ? null : document.activeElement;
function focusOn(target) {
  if (!target) return;
  const { element, key } = target;
  const found = element && element.isConnected ? element : key ? [...document.querySelectorAll("[data-opener]")].find((el) => el.dataset.opener === key) : null;
  if (found && typeof found.focus === "function") found.focus();
}
var targetNow = () => {
  const element = active();
  const from = element && element.closest ? element.closest("[data-opener]") : null;
  return { element: from || element, key: from ? from.dataset.opener : "" };
};
function openView(title, Comp, props = {}) {
  guarded(() => {
    count += 1;
    const from = targetNow();
    if (!shown.views.length) opener = from;
    change2({ views: [...shown.views, { id: count, title, Comp, props, from }] });
  });
}
function turnView(title, Comp, props = {}) {
  guarded(() => {
    count += 1;
    const last = shown.views[shown.views.length - 1];
    change2({ views: [...shown.views.slice(0, -1), { id: count, title, Comp, props, from: last && last.from }] });
  });
}
function renameView(Comp, title) {
  const last = shown.views[shown.views.length - 1];
  if (!last || last.Comp !== Comp || last.title === title) return;
  change2({ views: [...shown.views.slice(0, -1), { ...last, title }] });
}
function guarded(act) {
  if (!unsaved) act();
  else change2({ asking: { act, from: targetNow() } });
}
var closeAll = () => guarded(end);
function end() {
  unsaved = false;
  change2({ views: [], asking: null });
}
var goBack = () => guarded(back);
function back() {
  if (shown.views.length < 2) {
    end();
    return;
  }
  const { from } = shown.views[shown.views.length - 1];
  unsaved = false;
  change2({ views: shown.views.slice(0, -1), asking: null });
  setTimeout(() => focusOn(from), 0);
}
function viewDone() {
  unsaved = false;
  back();
}
function useUnsaved(is) {
  React3.useEffect(() => {
    unsaved = is;
    if (!is || typeof window === "undefined") return void 0;
    const stop = (e) => e.preventDefault();
    window.addEventListener("beforeunload", stop);
    return () => {
      unsaved = false;
      window.removeEventListener("beforeunload", stop);
    };
  }, [is]);
}
var say = (text2, commit2 = "", undo = "Undo") => change2({ toast: { text: text2, commit: commit2, undo, busy: false } });
function Toast({ toast }) {
  const store = useStore();
  const press = async () => {
    if (shown.toast !== toast || toast.busy) return;
    const now = { ...toast, busy: true };
    change2({ toast: now });
    try {
      const done = await saveNow("changes.undo", { expect: toast.commit });
      if (toast.undo === "Undo") say("Taken back. Your books are as they were before.", done.commit, "Put it back");
      else say("Your change is in the books again.", done.commit, "Undo");
    } catch (e) {
      say(e.message);
    }
  };
  return <div className="bb bb-toast">
      <span>{toast.text}</span>
      {toast.commit && canSave(store) ? <button type="button" className="bb-button bb-main" aria-disabled={toast.busy} onClick={press}>
          {toast.undo}
        </button> : null}
      <button type="button" className="bb-button" onClick={() => change2({ toast: null })}>OK</button>
    </div>;
}
function Expert({ href, children }) {
  return useSimple() || !href ? null : <a className="bb-button" href={href}>{children}</a>;
}
function Dialog({ views, toast, asking, ledger }) {
  const box = React3.useRef(null);
  const title = React3.useRef(null);
  const view = views[views.length - 1];
  React3.useEffect(() => {
    const el = box.current;
    if (el && el.showModal && !el.open) el.showModal();
    return () => {
      if (el && el.open) el.close();
      focusOn(opener);
    };
  }, []);
  React3.useEffect(() => {
    if (title.current) title.current.focus();
    if (box.current) box.current.scrollTop = 0;
  }, [view.id]);
  const { Comp } = view;
  const cancel = (e) => {
    e.preventDefault();
    closeAll();
  };
  const closed = () => {
    if (!shown.views.length) return;
    closeAll();
    if (shown.asking && box.current && !box.current.open) box.current.showModal();
  };
  return <dialog ref={box} className="bb bb-dialog" aria-labelledby="bb-dialog-title" onCancel={cancel} onClose={closed}>
      <div className="bb-dialog-head">
        {views.length > 1 ? <button type="button" className="bb-button" onClick={goBack}>Back</button> : null}
        <h2 id="bb-dialog-title" tabIndex={-1} ref={title}>{view.title}</h2>
        <button type="button" className="bb-button" aria-label="Close" onClick={closeAll}>✕</button>
      </div>
      {asking ? <Asking act={asking.act} from={asking.from} /> : null}
      <div className="bb-dialog-body" key={view.id}><Comp ledger={ledger} {...view.props} /></div>
      <div role="status">{toast ? <Toast toast={toast} /> : null}</div>
    </dialog>;
}
function Asking({ act, from }) {
  const keep2 = React3.useRef(null);
  React3.useEffect(() => {
    if (keep2.current) keep2.current.focus();
  }, []);
  const stay = () => {
    change2({ asking: null });
    focusOn(from);
  };
  const drop = () => {
    unsaved = false;
    change2({ asking: null });
    act();
  };
  return <div className="bb-dialog-body" role="alert">
      <div className="bb-box">
        <p>Your change is not saved yet.</p>
        <div className="bb-row">
          <button type="button" className="bb-button bb-main" ref={keep2} onClick={stay}>
            Keep editing
          </button>
          <button type="button" className="bb-button" onClick={drop}>Drop the change</button>
        </div>
      </div>
    </div>;
}
function DialogHost({ ledger }) {
  const id = React3.useId();
  React3.useEffect(() => {
    hosts.add(id);
    change2({ host: [...hosts][0] });
    return () => {
      hosts.delete(id);
      const [first = ""] = hosts;
      if (!first) end();
      change2({ host: first });
    };
  }, []);
  const { host, views, toast, asking } = useShown();
  if (host !== id) return null;
  return <React3.Fragment>
      {views.length ? <Dialog views={views} toast={toast} asking={asking} ledger={ledger} /> : null}
      <div role="status">{toast && !views.length ? <Toast toast={toast} /> : null}</div>
    </React3.Fragment>;
}

// src/kit/simple-view.tsx
var SIMPLE = "simple-books";
var PAGE = `html.${SIMPLE}:has(#favaDashboardsApp)`;
var STYLE2 = `
${PAGE} body > aside, ${PAGE} body > .aside-buttons, ${PAGE} body > div > aside, ${PAGE} .aside-buttons,
${PAGE} body > header form, ${PAGE} body > header input, ${PAGE} body > header .reload-page,
${PAGE} .notifications .warning { display: none; }
${PAGE} { --aside-width: 0px; }
`;
function applySimpleView(simple) {
  installStyle("bookbot-simple", STYLE2);
  if (typeof document === "undefined" || !document.documentElement || !document.documentElement.classList) return;
  document.documentElement.classList.toggle(SIMPLE, !!simple);
}
function useSimple() {
  const found = useStore().settings;
  React4.useEffect(() => {
    settings();
  }, []);
  return found ? found.simple : true;
}
function ViewChoices() {
  const store = useStore();
  const [busy, setBusy] = React4.useState(false);
  const found = store.settings;
  if (!found) return <p className="bb-muted">One moment…</p>;
  if (!canSave(store)) {
    return <p className="bb-muted">
        {`Spending ${found.taxes ? "includes" : "leaves out"} taxes. The accounting menu is ${found.simple ? "hidden" : "there"}.`}
      </p>;
  }
  const save = async (view, text2) => {
    if (busy) return;
    setBusy(true);
    try {
      const done = await saveNow("prefs.save", { view });
      say(text2, done.commit);
    } catch (e) {
      say(e.message);
    }
    setBusy(false);
  };
  return <div>
      <label className="bb-check">
        <input
    type="checkbox"
    checked={!found.simple}
    disabled={busy}
    onChange={(e) => save(
      { simple: !e.target.checked },
      e.target.checked ? "The accounting menu is there now." : "The accounting menu is hidden."
    )}
  />
        <span>Show accounting menu (experts)</span>
      </label>
      <label className="bb-check">
        <input
    type="checkbox"
    checked={found.taxes}
    disabled={busy}
    onChange={(e) => save(
      { spending_includes_taxes: e.target.checked },
      e.target.checked ? "Spending includes taxes now." : "Spending leaves out taxes now."
    )}
  />
        <span>Count taxes as spending</span>
      </label>
    </div>;
}

// src/kit/panel.tsx
import React5 from "react";
import { EChartsPanel } from "fava-dashboards";
function panel({ title, kind = "view", width = "100%", height = "auto", load, ...rest }) {
  function Panel(props) {
    const simple = useSimple();
    const { value, error, done } = useLoaded(
      props.ledger,
      (ledger, settings2) => load({ ...props, ledger, settings: settings2 }),
      [props.variables]
    );
    React5.useEffect(() => {
      installStyle();
      applySimpleView(simple);
    }, [simple]);
    return <div className="bb bb-full">
        {error ? <p role="alert">{`Something went wrong here: ${error.message || error}`}</p> : !done ? <p className="bb-muted">One moment…</p> : <Content kind={kind} value={value} title={title} />}
        <DialogHost ledger={props.ledger} />
      </div>;
  }
  Panel.load = (args) => load({ settings: DEFAULTS, ...args });
  Panel.shows = kind;
  return { title, kind: "react", width, height, spec: Panel, ...rest };
}
function Content({ kind, value, title }) {
  if (kind === "chart") {
    return <div className="bb-full" role="img" aria-label={title}><EChartsPanel spec={value} /></div>;
  }
  return kind === "table" ? <Table {...value} /> : value;
}
function Card({ label, value, note = null, color = INK, onOpen = null }) {
  const inside = <React5.Fragment>
      <span className="bb-card-label">{label}{onOpen ? " \u203A" : ""}</span>
      <span className="bb-card-value" style={inColor(color)}>{value}</span>
      <span className="bb-card-note">{note}</span>
    </React5.Fragment>;
  if (!onOpen) return <div className="bb-card">{inside}</div>;
  return <button type="button" className="bb-card" data-opener={`card ${label}`} onClick={onOpen}>{inside}</button>;
}
var Cards = ({ children }) => <div className="bb-cards">{children}</div>;
var Empty = ({ children = "No entries yet." }) => <p className="bb-muted">{children}</p>;
function emptyChart(message = "No entries yet.") {
  return { title: {
    text: message,
    left: "center",
    top: "middle",
    textStyle: { color: MUTED, fontSize: 15, fontWeight: "normal" }
  } };
}
var Note = ({ children }) => <p className="bb-note">{children}</p>;
var table = (columns, rows, { message = "No entries yet.", open = null } = {}) => ({ columns, rows: rows.map((r, i) => ({ ...r, id: i })), message, open });
var emptyTable = (message = "No entries yet.") => table([], [], { message });
function Table({ columns, rows, message, open, caption = "" }) {
  if (!rows.length) return <Empty>{message}</Empty>;
  const cls = (c) => c.align === "right" ? "bb-num" : void 0;
  const wide = ({ minWidth }) => ({ minWidth });
  const pressRow = (act) => (e) => {
    e?.currentTarget?.querySelector?.("[data-opener]")?.focus();
    act();
  };
  const cell = (c, row, i) => {
    const value = c.valueGetter ? c.valueGetter(row[c.field], row) : row[c.field];
    const text2 = c.valueFormatter ? c.valueFormatter(value, row) : value;
    const act = i === 0 && open ? open(row) : null;
    const color = c.color ? c.color(row, value) : "";
    if (act) {
      return <button
        type="button"
        className="bb-open"
        data-opener={`row ${row.id} ${row.entry || row.account || ""}`}
        onClick={(e) => {
          e.stopPropagation();
          act();
        }}
      >
          {text2}
        </button>;
    }
    return color ? <span style={inColor(color)}>{text2}</span> : text2;
  };
  return <div className="bb-scroll">
      <table className="bb-table">
        {caption ? <caption className="bb-muted">{caption}</caption> : null}
        <thead>
          <tr>{columns.map((c) => <th
    key={c.field}
    scope="col"
    className={cls(c)}
    style={wide(c)}
  >{c.headerName}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row) => {
    const act = open ? open(row) : null;
    return <tr key={row.id} className={act ? "bb-press" : void 0} onClick={act ? pressRow(act) : void 0}>
                {columns.map((c, i) => <td key={c.field} className={cls(c)}>{cell(c, row, i)}</td>)}
              </tr>;
  })}
        </tbody>
      </table>
    </div>;
}
function monthChart({ months, labels, series, axis, tooltip, legend = true, extra = {} }) {
  return {
    grid: { left: 8, right: 16, top: legend ? 40 : 12, bottom: 8, containLabel: true },
    legend: legend ? { type: "scroll", top: 0, textStyle: AXIS } : void 0,
    tooltip: { trigger: "axis", valueFormatter: tooltip, textStyle: { fontSize: 15 } },
    xAxis: { type: "category", data: labels || months, axisLabel: AXIS, axisLine: { lineStyle: { color: BORDER } } },
    yAxis: { type: "value", axisLabel: { ...AXIS, formatter: axis }, splitLine: SPLIT_LINE },
    series,
    ...extra
  };
}

// src/kit/tx-modal.tsx
import React6 from "react";
var PAGE2 = 100;
var openList = (title, load, more = {}) => openView(title, ListView, { load, more });
var openTx = (rows, index) => openView(rows[index].name, TxView, { rows, index });
var amountOf = (t) => t.part ?? t.amount;
function ListView({ ledger, load, more }) {
  const { value: rows, error } = useLoaded(ledger, load);
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  if (!rows) return <Empty>One moment…</Empty>;
  const m = money(ledger.ccy);
  const total = rows.reduce((s, t) => s + amountOf(t), 0);
  return <React6.Fragment>
      {more.note ? <p>{more.note}</p> : null}
      <p>{rows.length ? `${plural(rows.length, "transaction")}, together ${m.cents(total)}.` : "No transactions here."}</p>
      {rows.length ? <TxTable ledger={ledger} rows={rows} /> : null}
      <div className="bb-row">
        {more.address ? <a className="bb-button" href={dashboardUrl(ledger, "Transactions", more.address)} onClick={closeAll}>
            See them on the page Transactions
          </a> : null}
        <Expert href={more.account ? accountUrl(ledger, more.account) : ""}>Open the account (accounting view)</Expert>
      </div>
    </React6.Fragment>;
}
var placeWords = (t, name) => t.waiting ? "Not sorted yet" : t.categories.map(name).join(", ");
function TxTable({ ledger, rows }) {
  const [most, setMost] = React6.useState(PAGE2);
  const found = useStore().settings || DEFAULTS;
  const m = money(ledger.ccy);
  const spec = table([
    { field: "date", headerName: "Date", minWidth: 110, valueFormatter: dateName },
    { field: "name", headerName: "Name", minWidth: 140 },
    { field: "categories", headerName: "Category", minWidth: 140, valueGetter: (v, t) => placeWords(t, found.name) },
    {
      field: "amount",
      headerName: "Amount",
      align: "right",
      valueGetter: (v, t) => amountOf(t),
      valueFormatter: (v, t) => t.kind === "moved" && t.part == null ? `${m.size(v)} moved` : m.cents(v)
    }
  ], rows.slice(0, most), { open: (t) => () => openTx(rows, t.id) });
  return <div>
      <Table {...spec} />
      {rows.length > most ? <div className="bb-row">
          <button type="button" className="bb-button" onClick={() => setMost(most + PAGE2)}>Show more</button>
          <span className="bb-muted">{`${most} of ${rows.length}`}</span>
        </div> : null}
    </div>;
}
function detailOf(t, name) {
  const side = t.postings.find((p) => t.paid.includes(p.account)) || t.postings[0] || {};
  const text2 = (p) => p.cents != null ? centsText(p.cents) : `${p.number ?? ""}`;
  return {
    date: t.date,
    payee: t.payee,
    narration: t.narration,
    waiting: t.waiting,
    bank_text: t.bankText,
    account: side.account || "",
    amount: text2(side),
    currency: side.currency || "",
    problem: "",
    postings: t.postings.map((p) => ({
      account: p.account,
      name: name(p.account),
      amount: text2(p),
      currency: p.currency
    }))
  };
}
async function ask2(t, again = false) {
  const place = { file: t.file, line: t.line, date: t.date };
  let found;
  try {
    found = await entry(t.importId ? { import_id: t.importId } : place);
  } catch (e) {
    if (!t.importId || e.status !== 409) throw e;
    found = { ...await entry(place), import_id: "" };
  }
  if (again && found.import_id && found.import_id === t.importId) return found;
  if (found.date !== t.date || found.payee !== t.payee || found.narration !== t.narration) {
    throw new Error("The books changed after this page was loaded.");
  }
  return found;
}
function TxView({ ledger, rows, index }) {
  const store = useStore();
  const [got, setGot] = React6.useState({ detail: null, found: store.settings || DEFAULTS, error: "", form: 0 });
  const typed = React6.useRef(false);
  React6.useEffect(() => {
    let wanted = true;
    const { asked: before } = got;
    (async () => {
      const found2 = await settings();
      const old = { found: found2, detail: before ? got.detail : detailOf(rows[index], found2.name), asked: before, error: "" };
      if (await session() === "none") return old;
      try {
        return { found: found2, detail: await ask2(rows[index], before), asked: true, error: "" };
      } catch (e) {
        return { ...old, error: before && e.code === "gone" ? "" : e.message };
      }
    })().then((next) => {
      if (!wanted) return;
      const changed = got.detail && saysOf(next.detail) !== saysOf(got.detail);
      setGot({ ...next, form: got.form + (changed && !typed.current ? 1 : 0) });
      if (next.asked) renameView(TxView, nameIn(next.detail));
    });
    return () => {
      wanted = false;
    };
  }, [store.epoch]);
  const { detail, found, error, asked, form } = got;
  if (!detail) return <Empty>One moment…</Empty>;
  const t = asked ? {
    ...rows[index],
    payee: detail.payee,
    narration: detail.narration,
    name: nameIn(detail),
    waiting: detail.waiting
  } : rows[index];
  const now = rows.map((r, i) => i === index ? t : r);
  const turn = (i) => () => turnView(now[i].name, TxView, { rows: now, index: i });
  const again = () => {
    viewDone();
    saved();
  };
  return <React6.Fragment>
      <Facts ledger={ledger} t={t} detail={detail} />
      {error ? <div className="bb-warn" role="alert">
          <p>{error}</p>
          <button type="button" className="bb-button" onClick={again}>Load the page again</button>
        </div> : null}
      {detail.problem ? <div className="bb-warn">
          <p><strong>This one can&rsquo;t be changed here</strong></p>
          <p>{detail.problem}</p>
        </div> : null}
      {asked && !detail.problem ? <Editor key={form} ledger={ledger} detail={detail} found={found} typed={typed} /> : null}
      <div className="bb-row">
        {rows.length > 1 ? <React6.Fragment>
            <button
    type="button"
    className="bb-button"
    disabled={index === 0}
    onClick={turn(index - 1)}
  >Previous</button>
            <button type="button" className="bb-button" disabled={index === rows.length - 1} onClick={turn(index + 1)}>
              Next
            </button>
            <span className="bb-muted">{`${index + 1} of ${rows.length}`}</span>
          </React6.Fragment> : null}
        <Expert href={t.entry ? entryUrl(t.entry) : ""}>Open in the journal (accounting view)</Expert>
      </div>
    </React6.Fragment>;
}
var saysOf = ({ tx_id, file, line, ...detail }) => JSON.stringify(detail);
var nameIn = (detail) => detail.payee || detail.narration || "No name";
var otherParts = (detail) => {
  const own = detail.postings.findIndex((p) => p.account === detail.account);
  return detail.postings.filter((p, i) => i !== own);
};
var isUnsorted = (account) => /(^|:)Uncategorized(:|$)/.test(account);
var money2 = (detail, ledger) => {
  const m = money(detail.currency || ledger.ccy);
  return {
    size: (text2) => toCents(text2) == null ? `${text2} ${detail.currency}` : m.size(toCents(text2)),
    signed: (text2) => toCents(text2) == null ? `${text2} ${detail.currency}` : m.cents(toCents(text2))
  };
};
function Facts({ ledger, t, detail }) {
  const m = money2(detail, ledger);
  const parts = otherParts(detail);
  const cents = toCents(detail.amount) || 0;
  const income = cents > 0 && !parts.some((p) => p.account.startsWith("Expenses:"));
  const side = detail.postings.find((p) => p.account === detail.account);
  const show = (p) => isUnsorted(p.account) ? "Not sorted yet" : p.name;
  return <div>
      <p className="bb-amount">{m.signed(detail.amount)}</p>
      <dl className="bb-facts">
        <dt>Date</dt><dd>{dateName(detail.date)}</dd>
        <dt>Name</dt><dd>{nameIn(detail)}</dd>
        {detail.payee && detail.narration ? <React6.Fragment><dt>Note</dt><dd>{detail.narration}</dd></React6.Fragment> : null}
        <dt>{income ? "Paid into" : "Paid with"}</dt><dd>{side ? side.name : "Not known"}</dd>
        <dt>What the bank wrote</dt><dd>{detail.bank_text || "Nothing: this one did not come from a bank"}</dd>
        <dt>{parts.length > 1 ? "Parts" : "Category"}</dt>
        <dd>
          {parts.length === 1 ? show(parts[0]) : <ul className="bb-list">
              {parts.map((p, i) => <li key={i}>{`${show(p)}: ${money2({ ...p }, ledger).size(p.amount)}`}</li>)}
            </ul>}
        </dd>
      </dl>
      {t.waiting ? <Note><span className="bb-pill">Waits for you</span> Say what this one is.</Note> : null}
    </div>;
}
var MEMORY = "bookbot-split-categories";
var STORES_KEPT = 100;
var storeOf = (text2) => String(text2).toLowerCase().split(/\s+/).filter((w) => w && !/\d/.test(w)).join(" ");
function lastSplit(store) {
  try {
    const kept = JSON.parse(window.localStorage.getItem(MEMORY) || "{}")[storeOf(store)];
    return Array.isArray(kept) ? kept.filter((a) => typeof a === "string").slice(0, 20) : [];
  } catch (e) {
    return [];
  }
}
function keepSplit(store, categories) {
  const key = storeOf(store);
  if (!key) return;
  try {
    const { [key]: old, ...rest } = JSON.parse(window.localStorage.getItem(MEMORY) || "{}");
    const all = [...Object.entries(rest), [key, categories]].slice(-STORES_KEPT);
    window.localStorage.setItem(MEMORY, JSON.stringify(Object.fromEntries(all)));
  } catch (e) {
  }
}
var sameParts = (a, b) => {
  const text2 = (list3) => JSON.stringify(list3.map((p) => `${p.category} ${p.cents}`).sort());
  return text2(a) === text2(b);
};
function planOf(detail, {
  name = "",
  category: category2 = "",
  parts = null,
  always = false,
  onlyHere = false,
  made = []
}) {
  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  const others = otherParts(detail);
  const now = others.map((p) => ({ category: p.account, cents: Math.abs(toCents(p.amount) || 0) }));
  const total = Math.abs(toCents(detail.amount) || 0);
  const wanted = parts || (category2 ? [{ category: category2, cents: total }] : []);
  const change3 = {};
  if (wanted.length && (detail.waiting || !sameParts(now, wanted))) {
    if (wanted.length === 1 && others.length < 2) change3.category = wanted[0].category;
    else change3.splits = wanted.map((p) => ({ category: p.category, amount: centsText(p.cents) }));
  }
  if (name.trim() && name.trim() !== detail.payee) change3.payee = name.trim();
  const input = {};
  const fresh = made.filter((c) => wanted.some((p) => p.category === c.account));
  if (fresh.length) input.categories = fresh.map((c) => ({ account: c.account }));
  if (Object.keys(change3).length) {
    input.edits = [{ ...id, was: { date: detail.date, amount: detail.amount }, ...change3 }];
  }
  if (always && !parts && category2) {
    input.rules = [{ ...id, category: category2, ...onlyHere ? { accounts: [detail.account] } : {} }];
  }
  return Object.keys(input).length ? input : null;
}
function groupsOf(found, made) {
  const told = made.filter((c) => c.group !== "everything-else" || c.name !== found.name(c.account));
  if (!told.length || !found.prefs) return null;
  const accounts2 = new Set(told.map((c) => c.account));
  return { categories: [
    ...found.prefs.categories.filter((c) => !accounts2.has(c.account)),
    ...told.map(({ account, name, group }) => ({ account, name, group }))
  ] };
}
var same = (a, b) => JSON.stringify([a.sentences, a.warnings]) === JSON.stringify([b.sentences, b.warnings]);
function Editor({ ledger, detail, found, typed }) {
  const store = useStore();
  const others = otherParts(detail);
  const total = Math.abs(toCents(detail.amount) || 0);
  const first = React6.useMemo(() => ({
    name: detail.payee,
    category: others.length === 1 && !isUnsorted(others[0].account) ? others[0].account : "",
    rows: others.length < 2 ? null : others.map((p) => ({
      category: isUnsorted(p.account) ? "" : p.account,
      text: centsText(Math.abs(toCents(p.amount) || 0)),
      touched: true
    }))
  }), []);
  const [name, setName] = React6.useState(first.name);
  const [category2, setCategory] = React6.useState(first.category);
  const [rows, setRows] = React6.useState(first.rows);
  const [always, setAlways] = React6.useState(false);
  const [onlyHere, setOnlyHere] = React6.useState(false);
  const [made, setMade] = React6.useState([]);
  const [history, setHistory] = React6.useState(null);
  const [stage, setStage] = React6.useState(null);
  const [error, setError] = React6.useState("");
  const [working, setWorking] = React6.useState(false);
  const busy = React6.useRef(false);
  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  React6.useEffect(() => {
    storeHistory(id).then(setHistory, () => setHistory(null));
  }, []);
  const parts = rows ? splitParts(rows, total) : null;
  const input = planOf(detail, { name, category: category2, parts, always, onlyHere, made });
  const touched = name !== first.name || category2 !== first.category || always || JSON.stringify(rows) !== JSON.stringify(first.rows);
  typed.current = touched || !!stage;
  useUnsaved(touched);
  if (!canSave(store) && !touched) return null;
  const names = new Map(made.map((c) => [c.account, c.name]));
  const nameOf = (account) => names.get(account) || found.name(account);
  const m = money(detail.currency || ledger.ccy);
  const chosen = (rows ? rows.map((r) => r.category) : [category2]).filter(Boolean);
  const refund = toCents(detail.amount) > 0 && (chosen.length ? chosen : others.map((p) => p.account)).some((a) => a.startsWith("Expenses:"));
  const why = rows ? splitProblem(rows, total) : "";
  const top = history && !history.mixed && history.history[0];
  const times = history ? history.history.reduce((s, h) => s + h.count, 0) : 0;
  const hint = top && !rows && top.account !== category2 ? { account: top.account, name: nameOf(top.account), reason: `${top.count} of ${plural(times, "time")}` } : null;
  const canRule = !rows && !!category2 && !!detail.bank_text && !category2.startsWith("Assets:Cash");
  const once2 = async (work) => {
    if (busy.current) return;
    busy.current = true;
    setWorking(true);
    setError("");
    try {
      await work();
    } catch (e) {
      if (e.preview) setStage((old) => ({ ...old, seen: e.preview }));
      setError(e.message);
    }
    busy.current = false;
    setWorking(false);
  };
  const look = () => once2(async () => {
    const wanted = made.filter((c) => (parts || [{ category: category2 }]).some((p) => p.category === c.account));
    const groups = groupsOf(found, wanted);
    if (groups) await preview("prefs.save", groups);
    const seen = await preview("plan.apply", input);
    const said = wanted.filter(() => groups).map((c) => `\u201C${c.name}\u201D will be in the group \u201C${(found.groups.find((g) => g.id === c.group) || {}).name || "Everything else"}\u201D.`);
    setStage({ input, seen, groups, said });
  });
  const save = () => once2(async () => {
    let { seen, groups } = stage;
    const again = async () => {
      const next = await preview("plan.apply", stage.input);
      const equal = same(next, seen);
      seen = next;
      if (!equal) {
        setStage({ ...stage, groups, seen });
        setError("The books changed after the preview. Look at the new one.");
      }
      return equal;
    };
    if (groups) {
      await saveNow("prefs.save", groups);
      groups = null;
      setStage({ ...stage, groups });
      if (!await again()) return;
    }
    let done;
    try {
      done = await commit(seen.preview_id);
    } catch (e) {
      if (!e.renewed) throw e;
      if (!await again()) return;
      done = await commit(seen.preview_id);
    }
    if (parts && parts.length > 1) keepSplit(detail.bank_text || detail.payee, parts.map((p) => p.category));
    say("Saved.", done.commit);
    viewDone();
  });
  if (stage) {
    return <div className="bb-box">
        <h3>This will change</h3>
        <ul>{[...stage.seen.sentences, ...stage.said].map((s, i) => <li key={i}>{s}</li>)}</ul>
        {stage.seen.warnings.map((w, i) => <p key={i} className="bb-warn">{`Look at this: ${w}`}</p>)}
        <Problem text={error} />
        <div className="bb-row">
          {canSave(store) ? <button type="button" className="bb-button bb-main" aria-disabled={working} onClick={save}>Save</button> : null}
          <button type="button" className="bb-button" onClick={() => {
      setStage(null);
      setError("");
    }}>Go back</button>
        </div>
      </div>;
  }
  const split = () => {
    const last = lastSplit(detail.bank_text || detail.payee).filter((a) => [...found.categories, ...found.transfers].some((c) => c.account === a));
    const start = last.length > 1 ? last : [category2, ""];
    setRows(start.map((c) => ({ category: c, text: "", touched: false })));
    setAlways(false);
  };
  const pick = {
    found,
    made,
    nameOf,
    income: toCents(detail.amount) > 0,
    refund,
    onMade: (c) => setMade([...made, c])
  };
  return <div className="bb-box">
      <label className="bb-label">
        <span>Name</span>
        <input className="bb-field" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </label>
      {rows ? <SplitEditor
    rows={rows}
    setRows={setRows}
    total={total}
    m={m}
    pick={pick}
    title={refund ? `Refund of ${m.cents(total)}` : `Split ${m.cents(total)}`}
    stop={() => {
      setRows(null);
    }}
  /> : <React6.Fragment>
          <Picker label="Category" value={category2} onChange={setCategory} hint={hint} {...pick} />
          <div className="bb-row">
            <button type="button" className="bb-button" onClick={split}>Split bill</button>
          </div>
        </React6.Fragment>}
      {canRule ? <div>
          <label className="bb-check">
            <input type="checkbox" checked={always} onChange={(e) => setAlways(e.target.checked)} />
            <span>Always sort this store</span>
          </label>
          {always ? <div role="group" aria-label="Which card">
              <p className="bb-muted">{`New lines that say \u201C${detail.bank_text}\u201D will go to ${nameOf(category2)}.`}</p>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={!onlyHere} onChange={() => setOnlyHere(false)} />
                <span>On any card</span>
              </label>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={onlyHere} onChange={() => setOnlyHere(true)} />
                <span>{`Only on this card (${nameOf(detail.account)})`}</span>
              </label>
              {history && history.mixed ? <p className="bb-warn">This store sells many kinds of things, so one category will often be wrong.</p> : null}
            </div> : null}
        </div> : null}
      <Problem text={error} />
      <div className="bb-row">
        {canSave(store) ? <button
    type="button"
    className="bb-button bb-main"
    disabled={!input || !!why}
    aria-disabled={working}
    onClick={look}
  >
            Look it over
          </button> : <button type="button" className="bb-button" onClick={() => session({ again: true })}>Try again</button>}
        {rows && why ? <span className="bb-muted">{why}</span> : null}
      </div>
    </div>;
}
var Problem = ({ text: text2 }) => <div role="alert">{text2 ? <p className="bb-warn">{text2}</p> : null}</div>;
function SplitEditor({ rows, setRows, total, m, title, stop, pick }) {
  const [current, setCurrent] = React6.useState(0);
  const cents = rowCents(rows, total);
  const left = leftOf(rows, total);
  const set = (i, values) => setRows(rows.map((r, k) => k === i ? { ...r, ...values } : r));
  const add2 = () => setRows([...rows, { category: "", text: "", touched: false }]);
  const drop = (i) => setRows(rows.filter((r, k) => k !== i));
  return <fieldset className="bb-box">
      <legend>{title}</legend>
      {rows.map((r, i) => <div key={i} className="bb-box" onFocus={() => setCurrent(i)}>
          <Picker label={`Part ${i + 1}`} value={r.category} onChange={(category2) => set(i, { category: category2 })} {...pick} />
          <div className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`Amount of part ${i + 1}`}</span>
              <input
    className="bb-field"
    inputMode="decimal"
    autoComplete="off"
    value={r.touched ? r.text : cents[i] ? centsText(cents[i]) : ""}
    aria-invalid={cents[i] === null}
    onChange={(e) => set(i, { text: e.target.value, touched: true })}
  />
            </label>
            {rows.length > 2 ? <button
    type="button"
    className="bb-button"
    aria-label={`Take part ${i + 1} away`}
    onClick={() => drop(i)}
  >
                Take away
              </button> : null}
          </div>
        </div>)}
      <p aria-live="polite">
        <strong>{left < 0 ? `${m.size(left)} too much` : `What's left: ${m.cents(left)}`}</strong>
      </p>
      <div className="bb-row">
        <button type="button" className="bb-button" disabled={rows.length >= 20} onClick={add2}>+ Add a part</button>
        <button
    type="button"
    className="bb-button"
    onClick={() => setRows(fillRow(rows, Math.min(current, rows.length - 1), total))}
  >
          Fill remaining
        </button>
        <button type="button" className="bb-button" onClick={stop}>One category</button>
      </div>
    </fieldset>;
}
var plain = (text2) => String(text2).normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
function distance(a, b, most) {
  if (Math.abs(a.length - b.length) > most) return most + 1;
  let row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++) {
      next.push(Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)));
    }
    row = next;
  }
  return row[b.length];
}
function nearName(name, categories) {
  const word = (t) => plain(t).replace(/[^\p{L}\p{N}]/gu, "").replace(/ies$/, "y").replace(/s$/, "");
  const wanted = word(name);
  if (!wanted) return null;
  const most = wanted.length > 7 ? 2 : wanted.length > 3 ? 1 : 0;
  return categories.find((c) => distance(wanted, word(c.name), most) <= most) || null;
}
function newAccount(name, income) {
  const words = String(name).normalize("NFKD").replace(/\p{M}/gu, "").replace(
    /['’]/g,
    ""
  ).split(/[^A-Za-z0-9]+/).filter(Boolean);
  const last = words.map((w) => w[0].toUpperCase() + w.slice(1)).join("-");
  return last ? `${income ? "Income" : "Expenses"}:${last}` : "";
}
function Picker({ label, value, onChange, hint = null, found, made, nameOf, income, refund, onMade }) {
  const [open, setOpen] = React6.useState(false);
  const [text2, setText] = React6.useState("");
  const [at, setAt] = React6.useState(0);
  const [adding, setAdding] = React6.useState(false);
  const button = React6.useRef(null);
  const id = React6.useId();
  const wanted = plain(text2).split(/\s+/).filter(Boolean);
  const fits = (c) => wanted.every((w) => plain(`${c.name} ${leaf(c.account)}`).includes(w));
  const all = [...found.categories, ...made];
  const sections = [
    ...found.groups.map((g) => ({
      title: g.name,
      color: groupColor(g.color),
      options: all.filter((c) => c.group === g.id)
    })),
    { title: "Not spending: cash and transfers", color: "", options: found.transfers }
  ].map((s) => ({ ...s, options: s.options.filter(fits) })).filter((s) => s.options.length);
  const options = sections.flatMap((s) => s.options);
  const place = Math.min(at, options.length - 1);
  React6.useEffect(() => {
    const option = open && typeof document !== "undefined" ? document.getElementById(`${id}-${place}`) : null;
    if (option && option.scrollIntoView) option.scrollIntoView({ block: "nearest" });
  }, [open, place]);
  const close = () => {
    setOpen(false);
    setAdding(false);
    setText("");
    setAt(0);
    if (button.current) button.current.focus();
  };
  const choose = (account) => {
    onChange(account);
    close();
  };
  const keys = (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (options.length) setAt((place + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (options[place]) choose(options[place].account);
    }
  };
  const escape = (e) => {
    if (e.key !== "Escape" || !open) return;
    e.preventDefault();
    e.stopPropagation();
    close();
  };
  let number = -1;
  return <div className="bb-pick" onKeyDown={escape}>
      <div className="bb-label">
        <span id={`${id}-label`}>{label}</span>
        <button
    type="button"
    className="bb-button"
    ref={button}
    aria-expanded={open}
    onClick={() => open ? close() : setOpen(true)}
    aria-labelledby={`${id}-label ${id}-value`}
  >
          <span id={`${id}-value`}>{value ? nameOf(value) : "Choose a category"}</span>
        </button>
      </div>
      {hint && !open ? <div className="bb-row">
          <button
    type="button"
    className="bb-button"
    onClick={() => onChange(hint.account)}
  >{`Use ${hint.name}`}</button>
          <span className="bb-muted">{hint.reason}</span>
        </div> : null}
      {open && !adding ? <div className="bb-pick">
          <input
    className="bb-field"
    autoFocus
    role="combobox"
    aria-expanded="true"
    aria-autocomplete="list"
    aria-controls={`${id}-list`}
    aria-activedescendant={options[place] ? `${id}-${place}` : void 0}
    aria-label="Search the categories"
    placeholder="Search"
    value={text2}
    onKeyDown={keys}
    onChange={(e) => {
      setText(e.target.value);
      setAt(0);
    }}
  />
          <div className="bb-options" role="listbox" id={`${id}-list`} aria-label="Categories">
            {sections.map((s) => <div role="group" aria-label={s.title} key={s.title}>
                <div className="bb-options-title">
                  {s.color ? <span className="bb-swatch" style={onColor(s.color)} /> : null}{s.title}
                </div>
                {s.options.map((c) => {
    number += 1;
    const mine = number;
    return <div
      key={c.account}
      id={`${id}-${mine}`}
      role="option"
      aria-selected={mine === place}
      className="bb-option"
      onClick={() => choose(c.account)}
    >
                      {c.name}
                    </div>;
  })}
              </div>)}
            {options.length ? null : <Empty>No category has this name.</Empty>}
          </div>
          <div className="bb-row">
            <button type="button" className="bb-button" onClick={() => setAdding(true)}>+ New category</button>
          </div>
        </div> : null}
      {open && adding ? <NewCategory
    start={text2}
    all={all}
    found={found}
    income={income}
    refund={refund}
    choose={choose}
    add={(c) => {
      onMade(c);
      choose(c.account);
    }}
    stop={close}
  /> : null}
    </div>;
}
function NewCategory({ start, all, found, income, refund, choose, add: add2, stop }) {
  const [name, setName] = React6.useState(start);
  const [group, setGroup] = React6.useState("everything-else");
  const [comesIn, setComesIn] = React6.useState(income && !refund);
  const account = newAccount(name, comesIn);
  const taken = all.find((c) => c.account === account);
  const near = taken || nearName(name, all);
  return <div className="bb-box">
      <label className="bb-label">
        <span>Name of the new category</span>
        <input className="bb-field" autoFocus value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="bb-label">
        <span>Group</span>
        <select className="bb-field" value={group} onChange={(e) => setGroup(e.target.value)}>
          {found.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
      </label>
      {income ? <label className="bb-check">
          <input type="checkbox" checked={comesIn} onChange={(e) => setComesIn(e.target.checked)} />
          <span>This is money that comes in</span>
        </label> : null}
      {near ? <div className="bb-warn" role="status">
          <p>{`You have \u201C${near.name}\u201D already.`}</p>
          <button type="button" className="bb-button" onClick={() => choose(near.account)}>{`Use ${near.name}`}</button>
        </div> : null}
      {name.trim() && !account ? <p className="bb-warn">Use some letters from A to Z or digits in the name.</p> : null}
      <div className="bb-row">
        <button
    type="button"
    className="bb-button bb-main"
    disabled={!account || !!taken}
    onClick={() => add2({ account, name: name.trim(), group })}
  >
          Use this name
        </button>
        <button type="button" className="bb-button" onClick={stop}>Cancel</button>
      </div>
    </div>;
}

// src/pages/data.tsx
var ASSETS = "Assets";
var LIABILITIES = "Liabilities";
var INCOME = "Income";
var EXPENSES = "Expenses";
var TAXES = "^Expenses:Taxes(:|$)";
var WAITING_FLAG = "!";
var UNCATEGORIZED = "^((Expenses|Income):Uncategorized(:.*)?|.*:Uncategorized)$";
var TOP_CATEGORIES = 8;
var taxes = new RegExp(TAXES);
var uncategorized = new RegExp(UNCATEGORIZED);
var isTax = (account) => taxes.test(account);
var isUncategorized = (account) => uncategorized.test(account);
var isFlow = (account) => account.startsWith(`${INCOME}:`) || account.startsWith(`${EXPENSES}:`);
var isSpending = (account, withTaxes) => account.startsWith(`${EXPENSES}:`) && (withTaxes || !isTax(account));
var taxWords = (withTaxes) => withTaxes ? "Taxes included" : "Taxes not counted";
var category = (account) => String(account).split(":")[1] || String(account);
var thisMonth = (ledger) => monthOf(ledger.dateLast);
var NOTHING_YET = "No transactions yet. Import your first statement to see your numbers here.";
var NO_TRANSACTIONS = "no transactions found";
async function emptyLedger(send, url) {
  const answer = await send(new URL("../../api/ledger_data", url));
  const currencies = (await answer.json()).data.options.operating_currency;
  const now = /* @__PURE__ */ new Date();
  const today2 = `${ym(now.getFullYear(), now.getMonth() + 1)}-${String(now.getDate()).padStart(2, "0")}`;
  return {
    dateFirst: today2,
    dateLast: today2,
    filterFirst: null,
    filterLast: null,
    operatingCurrencies: currencies,
    ccy: currencies[0],
    accounts: {},
    commodities: {}
  };
}
function answerForAnEmptyBook() {
  const send = globalThis.fetch;
  if (typeof send !== "function" || send.answersForAnEmptyBook) return;
  const fetchOrEmpty = async (input, init) => {
    const response = await send(input, init);
    if (response.ok) return response;
    try {
      const url = new URL(typeof input === "string" ? input : input.url || input, window.location.href);
      if (!url.pathname.endsWith("/extension/FavaDashboards/v2_ledger")) return response;
      if ((await response.clone().json()).error !== NO_TRANSACTIONS) return response;
      return Response.json({ success: true, data: { ledgerData: await emptyLedger(send, url) } });
    } catch (e) {
      return response;
    }
  };
  fetchOrEmpty.answersForAnEmptyBook = true;
  globalThis.fetch = fetchOrEmpty;
}
answerForAnEmptyBook();
var BALANCE_ACCOUNTS = `account ~ '^(${ASSETS}|${LIABILITIES}):'`;
var priceTable = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(
    ledger,
    "SELECT currency, year(date) AS y, month(date) AS m, last(amount) AS p FROM #prices GROUP BY currency, y, m"
  );
  const direct = /* @__PURE__ */ new Map();
  const inverse = /* @__PURE__ */ new Map();
  for (const r of rows) {
    const p = r.p;
    if (!p || typeof p.number !== "number" || !p.number) continue;
    const month = ym(r.y, r.m);
    if (p.currency === ccy && r.currency !== ccy) direct.set(`${r.currency}|${month}`, [r.currency, month, p.number]);
    else if (r.currency === ccy && p.currency !== ccy) inverse.set(`${p.currency}|${month}`, [p.currency, month, 1 / p.number]);
  }
  const table2 = /* @__PURE__ */ new Map();
  for (const [key, item] of [...inverse, ...direct]) table2.set(key, item);
  const out = /* @__PURE__ */ new Map();
  for (const [currency, month, price] of table2.values()) {
    if (!out.has(currency)) out.set(currency, []);
    out.get(currency).push([month, price]);
  }
  for (const list3 of out.values()) list3.sort((a, b) => a[0] < b[0] ? -1 : 1);
  return out;
});
function priceAt(prices, currency, month) {
  const list3 = prices.get(currency);
  if (!list3) return null;
  let found = null;
  for (const [m, p] of list3) {
    if (m > month) break;
    found = p;
  }
  return found;
}
function valueAt(units, month, prices, ccy, missing = /* @__PURE__ */ new Set()) {
  let total = 0;
  for (const [currency, n] of Object.entries(units)) {
    if (Math.abs(n) < 1e-9) continue;
    if (currency === ccy) total += n;
    else {
      const price = priceAt(prices, currency, month);
      if (price == null) missing.add(currency);
      else total += n * price;
    }
  }
  return total;
}
var balanceMonths = once(async (ledger) => {
  const ccy = ledger.ccy;
  const [rows, prices] = await Promise.all([
    cachedQuery(ledger, `SELECT year, month, root(account, 1) AS root, currency, sum(number) AS n
      WHERE ${BALANCE_ACCOUNTS} GROUP BY year, month, root, currency`),
    priceTable(ledger)
  ]);
  const changes = /* @__PURE__ */ new Map();
  for (const r of rows) {
    const month = ym(r.year, r.month);
    if (!changes.has(month)) changes.set(month, []);
    changes.get(month).push(r);
  }
  const known = [...changes.keys()].sort();
  const out = { months: [], assets: [], liabilities: [], net: [], missing: [] };
  if (!known.length) return out;
  const units = { [ASSETS]: {}, [LIABILITIES]: {} };
  let missing = /* @__PURE__ */ new Set();
  for (const month of monthsFrom(known[0], thisMonth(ledger))) {
    for (const r of changes.get(month) || []) {
      const side = units[r.root];
      if (side) side[r.currency] = (side[r.currency] || 0) + r.n;
    }
    missing = /* @__PURE__ */ new Set();
    const assets = valueAt(units[ASSETS], month, prices, ccy, missing);
    const liabilities = valueAt(units[LIABILITIES], month, prices, ccy, missing);
    out.months.push(month);
    out.assets.push(assets);
    out.liabilities.push(liabilities);
    out.net.push(assets + liabilities);
  }
  out.missing = [...missing].sort();
  return out;
});
var accountBalances = once(async (ledger, month = null) => {
  const ccy = ledger.ccy;
  const upto = month || thisMonth(ledger);
  const [rows, prices] = await Promise.all([
    cachedQuery(ledger, `SELECT account, currency, sum(number) AS n, max(date) AS last
      WHERE ${BALANCE_ACCOUNTS} AND date <= ${monthEnd(upto)} GROUP BY account, currency`),
    priceTable(ledger)
  ]);
  const byAccount = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!byAccount.has(r.account)) byAccount.set(r.account, { account: r.account, units: {}, last: r.last });
    const a = byAccount.get(r.account);
    a.units[r.currency] = (a.units[r.currency] || 0) + r.n;
    if (r.last > a.last) a.last = r.last;
  }
  return [...byAccount.values()].map((a) => {
    const missing = /* @__PURE__ */ new Set();
    return { ...a, value: valueAt(a.units, upto, prices, ccy, missing), missing: [...missing].sort() };
  }).sort((a, b) => a.account < b.account ? -1 : 1);
});
var cashLike = (a, ccy) => Object.entries(a.units).every(([c, n]) => c === ccy || Math.abs(n) < 1e-9);
var flowRows = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(convert(position, ${str(ccy)}, date)) AS v
    WHERE account ~ '^(${INCOME}|${EXPENSES}):' GROUP BY year, month, account`);
  return rows.map((r) => ({ month: ym(r.year, r.month), account: r.account, value: amountIn(r.v, ccy) })).filter((r) => Math.abs(r.value) >= 5e-3);
});
function monthTotals(rows, months, withTaxes) {
  const out = Object.fromEntries(months.map((m) => [m, { income: 0, expenses: 0, spending: 0 }]));
  for (const r of rows) {
    const t = out[r.month];
    if (!t) continue;
    if (r.account.startsWith(`${INCOME}:`)) t.income -= r.value;
    else {
      t.expenses += r.value;
      if (isSpending(r.account, withTaxes)) t.spending += r.value;
    }
  }
  return out;
}
function spendingByCategory(rows, months, withTaxes) {
  const keep2 = new Set(months);
  const sums = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!keep2.has(r.month) || !isSpending(r.account, withTaxes)) continue;
    const c = category(r.account);
    sums.set(c, (sums.get(c) || 0) + r.value);
  }
  return [...sums].map(([category2, value]) => ({ category: category2, value })).sort((a, b) => b.value - a.value);
}
var transactions = once(async (ledger, from = "", to = "") => {
  const ccy = str(ledger.ccy);
  const days = [from && `date >= ${from}`, to && `date <= ${to}`].filter(Boolean).join(" AND ");
  const rows = await cachedQuery(ledger, `SELECT id, date, flag, payee, narration, account, number, currency,
      number(convert(position, ${ccy}, date)) AS n, currency(convert(position, ${ccy}, date)) AS c,
      entry_meta('filename') AS file, entry_meta('lineno') AS line, entry_meta('import-id') AS import_id,
      entry_meta('bank-payee') AS bank_payee, entry_meta('raw-description') AS raw ${days && `WHERE ${days}`}`);
  const byId = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!byId.has(r.id)) byId.set(r.id, { ...r, postings: [] });
    byId.get(r.id).postings.push({
      account: String(r.account),
      cents: r.c === ledger.ccy ? toCents(r.n) : null,
      number: r.number,
      currency: r.currency || ""
    });
  }
  const order2 = (a, b) => a < b ? -1 : a > b ? 1 : 0;
  return [...byId.values()].map(oneTransaction).sort((a, b) => order2(b.date, a.date) || order2(b.file, a.file) || b.line - a.line);
});
var sumOf = (postings) => postings.reduce((s, p) => s + (p.cents || 0), 0);
function oneTransaction(e) {
  const flows = e.postings.filter((p) => isFlow(p.account));
  const sides = e.postings.filter((p) => !isFlow(p.account));
  const names = (list3) => [...new Set(list3.map((p) => p.account))];
  const amount = flows.length ? -sumOf(flows) : sumOf(sides.filter((p) => p.cents < 0));
  const text2 = (v) => String(v ?? "");
  const from = flows.length ? sides : sides.filter((p) => p.cents < 0);
  const into = flows.length ? flows : sides.filter((p) => !(p.cents < 0));
  return {
    entry: e.id,
    date: text2(e.date),
    flag: text2(e.flag),
    payee: text2(e.payee),
    narration: text2(e.narration),
    name: text2(e.payee) || text2(e.narration) || "No name",
    file: text2(e.file),
    line: Number(e.line) || 0,
    importId: text2(e.import_id),
    bankText: e.import_id ? text2(e.bank_payee) || text2(e.payee) || text2(e.raw || e.narration) : "",
    waiting: e.flag === WAITING_FLAG || e.postings.some((p) => isUncategorized(p.account)),
    split: names(into).length > 1,
    kind: !flows.length ? "moved" : amount < 0 ? "out" : "in",
    amount,
    postings: e.postings,
    paid: names(from),
    categories: names(into)
  };
}
function withPart(rows, wanted) {
  return rows.map((t) => {
    const found = t.postings.filter((p) => wanted(p, t));
    return found.length ? { ...t, part: found.every((p) => isFlow(p.account)) ? -sumOf(found) : sumOf(found) } : null;
  }).filter(Boolean);
}
var openPostings = (title, { from = "", to = "" }, wanted, more = {}) => openList(title, async (ledger) => withPart(await transactions(ledger, from, to), wanted), more);
var openAccount = (account, name) => openPostings(name, {}, (p) => p.account === account, { account });
function periodOf(id) {
  const month = /^\d{4}-(0[1-9]|1[0-2])$/.test(id);
  return {
    id,
    from: month ? `${id}-01` : `${id}-01-01`,
    to: month ? monthEnd(id) : `${id}-12-31`,
    name: month ? monthName(id) : id
  };
}
var filterWords = (ledger) => ledger.filterFirst && ledger.filterLast ? `Only ${dateName(String(ledger.filterFirst))} to ${dateName(String(ledger.filterLast))}, as the address of this page says.` : "";
var largestExpenses = once(async (ledger, month, limit, withTaxes) => {
  const { from, to } = periodOf(month);
  const rows = (await transactions(ledger, from, to)).slice().reverse().flatMap((tx) => tx.postings.filter((p) => p.cents !== null && isSpending(p.account, withTaxes)).map((p) => ({
    entry: tx.entry,
    date: tx.date,
    payee: tx.payee,
    narration: tx.narration,
    account: p.account,
    cents: p.cents,
    amount: p.cents / 100,
    tx
  })));
  return rows.sort((a, b) => b.cents - a.cents).slice(0, limit);
});
var waitingLines = once(async (ledger) => (await transactions(ledger)).filter((t) => t.waiting));
var uncategorizedTotals = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT account, sum(convert(position, ${str(ccy)}, date)) AS v
    WHERE account ~ ${str(UNCATEGORIZED)} GROUP BY account`);
  return rows.map((r) => ({ account: r.account, value: amountIn(r.v, ccy) }));
});
var newestEntry = once(async (ledger) => {
  const rows = await cachedQuery(ledger, "SELECT max(date) AS d");
  return rows[0] && rows[0].d || "";
});

// src/pages/overview.tsx
function lastYear(ledger, first) {
  const now = thisMonth(ledger);
  return monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((m) => m >= first);
}
var isIncome = (p) => p.account.startsWith(`${INCOME}:`);
var cards = panel({
  title: "At a glance",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const [rows, waiting, newest] = await Promise.all([flowRows(ledger), waitingLines(ledger), newestEntry(ledger)]);
    const warning = settings2.warning ? <p className="bb-warn" role="status">{settings2.warning}</p> : null;
    if (!newest) return <div>{warning}<Empty>{NOTHING_YET}</Empty></div>;
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const totals = monthTotals(rows, [...before, now], settings2.taxes);
    const average = (key) => before.length ? before.reduce((s, x) => s + totals[x][key], 0) / before.length : null;
    const { income, expenses, spending } = totals[now];
    const left = income - expenses;
    const [usualIn, usualOut] = [average("income"), average("spending")];
    const period = periodOf(now);
    const paidTaxes = expenses - spending;
    const age = daysSince(newest);
    return <div>
        {warning}
        <Cards>
          <Card
      label={`Came in, ${monthShort(now)}`}
      value={m.short(income)}
      color={income > 0 ? GOOD : INK}
      note={usualIn == null ? "No earlier month yet" : `${m.short(usualIn)} in a usual month`}
      onOpen={() => openPostings(
        `Came in, ${period.name}`,
        period,
        isIncome,
        { address: { from: period.from, to: period.to, side: "in" } }
      )}
    />
          <Card
      label={`Went out, ${monthShort(now)}`}
      value={m.short(spending)}
      color={NEUTRAL}
      note={`${taxWords(settings2.taxes)}. ${usualOut == null ? "No earlier month yet" : `${m.short(usualOut)} in a usual month`}`}
      onOpen={() => openPostings(
        `Went out, ${period.name}`,
        period,
        (p) => isSpending(p.account, settings2.taxes),
        {
          address: { from: period.from, to: period.to, side: "out" },
          note: `${taxWords(settings2.taxes)}.`
        }
      )}
    />
          <Card
      label={left < 0 ? "Spent more than came in" : "Left over"}
      value={m.short(Math.abs(left))}
      color={signColor(left)}
      note={settings2.taxes || Math.abs(paidTaxes) < 5e-3 ? "Came in less went out" : `After ${m.short(paidTaxes)} of taxes too`}
      onOpen={() => openPostings(
        `All that came in and went out, ${period.name}`,
        period,
        (p) => isFlow(p.account),
        { address: { from: period.from, to: period.to } }
      )}
    />
          <Card
      label="Waits for you"
      value={String(waiting.length)}
      color={waiting.length ? ATTENTION : GOOD}
      note={waiting.length ? `${plural(waiting.length, "line")} to sort` : "Nothing waits"}
      onOpen={() => openList("Waits for you", waitingLines, { address: { show: "waiting" } })}
    />
        </Cards>
        <p className="bb-note">
          {`The newest entry is of ${dateName(newest)}`}
          <span style={inColor(age > 14 ? ATTENTION : MUTED)}>
            {age <= 0 ? " (today)." : ` (${plural(age, "day")} ago${age > 14 ? ": time for a new import" : ""}).`}
          </span>
        </p>
      </div>;
  }
});
var inOut = panel({
  title: "Came in and went out, last 12 months",
  kind: "chart",
  width: "50%",
  height: "320px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("Nothing came in or went out yet.");
    const now = thisMonth(ledger);
    const first = rows.map((r) => r.month).sort()[0];
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= first);
    const t = monthTotals(rows, months, settings2.taxes);
    const out = `Went out (${taxWords(settings2.taxes).toLowerCase()})`;
    return monthChart({
      months,
      labels: months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        {
          name: "Came in",
          type: "bar",
          data: months.map((x) => t[x].income),
          itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] }
        },
        {
          name: out,
          type: "bar",
          data: months.map((x) => t[x].spending),
          itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] }
        }
      ],
      extra: {
        onClick: (e) => {
          const period = periodOf(months[e.dataIndex]);
          const came = e.seriesIndex === 0;
          openPostings(
            `${came ? "Came in" : "Went out"}, ${period.name}`,
            period,
            came ? isIncome : (p) => isSpending(p.account, settings2.taxes),
            { address: { from: period.from, to: period.to, side: came ? "in" : "out" } }
          );
        }
      }
    });
  }
});
var byCategory = panel({
  title: "Spending this month by category",
  kind: "chart",
  width: "50%",
  height: "360px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const by = (months) => new Map(spendingByCategory(rows, months, settings2.taxes).map((c) => [c.category, c.value]));
    const current = by([now]);
    const usual = new Map([...by(before)].map(([c, v]) => [c, v / before.length]));
    const size = (c) => Math.max(current.get(c) || 0, usual.get(c) || 0);
    const shown2 = [.../* @__PURE__ */ new Set([...current.keys(), ...usual.keys()])].filter((c) => size(c) > 0.5).sort((a, b) => size(b) - size(a)).slice(0, 8).reverse();
    if (!shown2.length) return emptyChart(`No spending in ${monthName(now)}.`);
    const name = (c) => settings2.name(`${EXPENSES}:${c}`);
    return {
      grid: { left: 8, right: 24, top: 36, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: AXIS },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        valueFormatter: m.short,
        textStyle: { fontSize: 15 }
      },
      xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis, hideOverlap: true }, splitLine: SPLIT_LINE },
      yAxis: { type: "category", data: shown2.map(name), axisLabel: AXIS },
      series: [
        {
          name: monthName(now),
          type: "bar",
          data: shown2.map((c) => current.get(c) || 0),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] },
          barGap: "10%"
        },
        {
          name: "A usual month",
          type: "bar",
          data: shown2.map((c) => usual.get(c) || 0),
          itemStyle: { color: MUTED, borderRadius: [0, 3, 3, 0] }
        }
      ],
      onClick: (e) => {
        const c = shown2[e.dataIndex];
        const period = periodOf(now);
        openPostings(
          `${name(c)}, ${period.name}`,
          period,
          (p) => isSpending(p.account, settings2.taxes) && category(p.account) === c
        );
      }
    };
  }
});
var largest = panel({
  title: "Largest expenses this month",
  kind: "table",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 8, settings2.taxes);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return expenseTable(rows, m, settings2);
  }
});
function expenseTable(rows, m, settings2) {
  const list3 = rows.map((r) => r.tx);
  return table([
    { field: "date", headerName: "Date", minWidth: 110, valueFormatter: dateName },
    { field: "payee", headerName: "Name", minWidth: 120, valueGetter: (v, r) => r.payee || r.narration },
    {
      field: "account",
      headerName: "Category",
      minWidth: 120,
      valueFormatter: (v) => settings2.name(v),
      color: (r, v) => isTax(v) ? MUTED : ""
    },
    { field: "amount", headerName: "Amount", align: "right", valueFormatter: (v) => m.full(v) }
  ], rows, { open: (r) => () => openTx(list3, r.id) });
}
var choices = panel({
  title: "How these pages look",
  load: async () => <ViewChoices />
});
var overview_default = {
  name: "Overview",
  panels: [cards, inOut, byCategory, largest, choices]
};

// src/pages/money-flow.tsx
import React7 from "react";
import { EChartsPanel as EChartsPanel2 } from "fava-dashboards";
async function flowOf(ledger, period) {
  const ccy = str(ledger.ccy);
  const found = await cachedQuery(ledger, `SELECT account, flag, currency(convert(position, ${ccy}, date)) AS c,
      sum(number(convert(position, ${ccy}, date))) AS v, count(position) AS n
    WHERE account ~ '^(${INCOME}|${EXPENSES}):' AND date >= ${period.from} AND date <= ${period.to}
    GROUP BY account, flag, c`);
  const rows = /* @__PURE__ */ new Map();
  let [unpriced, unpricedWaits] = [0, 0];
  for (const r of found) {
    const waiting = r.flag === WAITING_FLAG || isUncategorized(r.account);
    if (r.c !== ledger.ccy) {
      unpriced += r.n;
      if (waiting) unpricedWaits += r.n;
      continue;
    }
    const key = `${waiting} ${r.account}`;
    const row = rows.get(key) || { account: r.account, waiting, cents: 0, count: 0 };
    rows.set(key, { ...row, cents: row.cents + (toCents(r.v) || 0), count: row.count + r.n });
  }
  return { rows: [...rows.values()], unpriced, unpricedWaits };
}
var HUB = "all";
var add = (list3) => list3.reduce((s, x) => s + x.cents, 0);
var bySize = (a, b) => b.cents - a.cents || (a.id < b.id ? -1 : 1);
function picture(rows, settings2) {
  const name = settings2.name;
  const income = [];
  const spent = [];
  const refunds = [];
  const back2 = [];
  const taxes2 = [];
  let [waitingIn, waitingOut] = [0, 0];
  for (const r of rows) {
    const isIn = r.account.startsWith(`${INCOME}:`);
    if (r.waiting) {
      if (isIn) waitingIn -= r.cents;
      else waitingOut += r.cents;
      continue;
    }
    const item = { id: `account ${r.account}`, account: r.account, name: name(r.account), cents: isIn ? -r.cents : r.cents };
    if (!item.cents) continue;
    if (item.cents < 0) (isIn ? back2 : refunds).push({ ...item, cents: -item.cents });
    else if (isIn) income.push(item);
    else if (!settings2.taxes && isTax(r.account)) taxes2.push(item);
    else spent.push(item);
  }
  if (waitingOut < 0) refunds.push({ id: "waiting out", waiting: true, name: "Not sorted yet", cents: -waitingOut });
  if (waitingIn < 0) back2.push({ id: "waiting in", waiting: true, name: "Not sorted yet", cents: -waitingIn });
  const groups = settings2.groups.map((g) => {
    const members = spent.filter((c) => settings2.group(c.account).id === g.id).sort(bySize);
    return { id: `group ${g.id}`, name: g.name, color: groupColor(g.color), members, cents: add(members) };
  }).filter((g) => g.members.length).sort(bySize);
  const more = (id, title, members, color) => members.length ? [{ id, name: title, color, members: members.sort(bySize), cents: add(members) }] : [];
  const sources2 = [
    ...income.sort(bySize).map((c) => ({ ...c, color: GOOD })),
    ...waitingIn > 0 ? [{
      id: "waiting in",
      waiting: true,
      name: "Not sorted yet: money in",
      cents: waitingIn,
      color: ATTENTION
    }] : [],
    ...more("refunds", "Refunds", refunds, NEUTRAL)
  ];
  const targets = [
    ...groups.map((g) => g.members.length === 1 ? { ...g.members[0], color: g.color } : g),
    ...more("taxes", "Taxes (not counted as spending)", taxes2, MUTED),
    ...waitingOut > 0 ? [{
      id: "waiting out",
      waiting: true,
      name: "Not sorted yet",
      cents: waitingOut,
      color: ATTENTION
    }] : [],
    ...more("back", "Income that went back", back2, NEUTRAL)
  ];
  const rest = add(sources2) - add(targets);
  if (rest < 0) sources2.push({ id: "beyond", name: "Beyond money in", cents: -rest, color: BAD });
  if (rest > 0) targets.push({ id: "left", name: "Left over", cents: rest, color: GOOD });
  const cameIn = add(income) + waitingIn - add(back2.filter((b) => !b.waiting));
  const paidTaxes = settings2.taxes ? 0 : add(rows.filter((r) => isTax(r.account)));
  const all = add(spent) + add(taxes2) + waitingOut - add(refunds.filter((r) => !r.waiting));
  const cards7 = {
    cameIn,
    wentOut: all - paidTaxes,
    left: cameIn - all,
    taxes: paidTaxes,
    waiting: { in: waitingIn, out: waitingOut }
  };
  const waits = rows.reduce((n, r) => n + (r.waiting ? r.count : 0), 0);
  return { cards: cards7, sources: sources2, targets, refunds, back: back2, total: add(sources2), waits };
}
function sankeyOf(shown2) {
  const nodes = [{ id: HUB, name: "All the money", cents: shown2.total, color: NEUTRAL }];
  const links = [];
  const node = (n) => nodes.push(n);
  const link = (source, target, cents) => links.push({ source, target, value: cents });
  for (const s of shown2.sources) {
    node(s);
    link(s.id, HUB, s.cents);
  }
  for (const t of shown2.targets) {
    node(t);
    link(HUB, t.id, t.cents);
    if (!t.members || t.members.length < 2) continue;
    for (const c of t.members) {
      node({ ...c, color: t.color });
      link(t.id, c.id, c.cents);
    }
  }
  return { nodes, links };
}
function sankeyChart(shown2, m, open) {
  const { nodes, links } = sankeyOf(shown2);
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const words = (id) => `${byId.get(id).name}  ${m.cents(byId.get(id).cents)}`;
  const tip = (text2) => {
    const el = document.createElement("span");
    el.textContent = text2;
    return el;
  };
  return {
    animation: false,
    tooltip: {
      textStyle: { fontSize: 15 },
      formatter: ({ dataType, data }) => tip(dataType === "edge" ? `${byId.get(data.source).name} \u2192 ${byId.get(data.target).name}  ${m.cents(data.value)}` : words(data.name))
    },
    series: [{
      type: "sankey",
      animation: false,
      layoutIterations: 0,
      nodeAlign: "left",
      draggable: false,
      left: 8,
      right: 230,
      top: 8,
      bottom: 8,
      nodeGap: 14,
      nodeWidth: 16,
      data: nodes.map((n) => ({
        name: n.id,
        itemStyle: { color: n.color, borderColor: SURFACE },
        label: { width: shown2.targets.includes(n) && !(n.members || []).length ? 215 : 230 }
      })),
      links,
      lineStyle: { color: FLOW, opacity: 1, curveness: 0.5 },
      emphasis: { focus: "none", lineStyle: { color: FLOW, opacity: 1 } },
      // The names on it stay readable.
      label: {
        ...AXIS,
        color: INK,
        overflow: "truncate",
        width: 215,
        formatter: ({ name }) => words(name).replace(/[{}|]/g, " ")
      }
    }],
    onClick: ({ dataType, data }) => {
      const id = dataType === "edge" ? data.target === HUB ? data.source : data.target : data.name;
      open(byId.get(id));
    }
  };
}
function openNode(node, period, settings2) {
  const title = `${node.name}, ${period.name}`;
  const waits = (p, t) => t.flag === WAITING_FLAG || isUncategorized(p.account);
  const side = (p, isIn) => p.account.startsWith(`${isIn ? INCOME : EXPENSES}:`);
  if (node.id === HUB || node.id === "left" || node.id === "beyond") {
    openPostings(
      title,
      period,
      (p) => side(p, true) || side(p, false),
      { note: node.id === HUB ? "" : "What came in less what went out: all the transactions of these days." }
    );
    return;
  }
  const wanted = (node.members || [node]).map((x) => x.waiting ? x.id : x.account);
  openPostings(title, period, (p, t) => waits(p, t) ? wanted.includes(side(p, true) ? "waiting in" : "waiting out") && (side(p, true) || side(p, false)) : wanted.includes(p.account));
}
function listOf(shown2) {
  const line = (n, level = 0) => ({ node: n, name: n.name, cents: n.cents, level });
  const side = (list3) => list3.flatMap((n) => [line(n), ...(n.members || []).map((c) => line(c, 1))]);
  return { sources: side(shown2.sources), targets: side(shown2.targets), total: shown2.total };
}
function Half({ title, rows, total, m, open }) {
  return <tbody>
      <tr><th scope="colgroup" colSpan={2}><strong>{title}</strong></th></tr>
      {rows.map(({ node, name, cents, level }, i) => <tr key={`${node.id} ${i}`}>
          <th scope="row" className={level ? "bb-inner" : void 0}>
            <button
    type="button"
    className="bb-open"
    data-opener={`flow ${node.id}`}
    onClick={() => open(node)}
  >{name}</button>
          </th>
          <td className="bb-num">{m.cents(cents)}</td>
        </tr>)}
      <tr className="bb-total"><th scope="row">Together</th><td className="bb-num">{m.cents(total)}</td></tr>
    </tbody>;
}
function FlowList({ shown: shown2, m, open }) {
  const { sources: sources2, targets, total } = listOf(shown2);
  return <div className="bb-scroll">
      <table className="bb-table">
        <thead><tr><th scope="col">What</th><th scope="col" className="bb-num">Amount</th></tr></thead>
        <Half title="Where it came from" rows={sources2} total={total} m={m} open={open} />
        <Half title="Where it went" rows={targets} total={total} m={m} open={open} />
      </table>
    </div>;
}
function Periods({ ledger, period }) {
  const months = monthsFrom(monthOf(ledger.dateFirst), monthOf(ledger.dateLast));
  const years = [...new Set(months.map((x) => x.slice(0, 4)))];
  const year = period.id.slice(0, 4);
  const button = (id, name, say2) => <button
    key={id}
    type="button"
    className="bb-button"
    aria-pressed={id === period.id}
    aria-label={say2}
    onClick={() => setAddress({ period: id })}
  >
      {name}
    </button>;
  return <div className="bb-stack">
      <div className="bb-row" role="group" aria-label="Year">
        {years.map((y) => button(y, y, `All of ${y}`))}
      </div>
      <div className="bb-row" role="group" aria-label="Month">
        {months.filter((x) => x.startsWith(year)).map((x) => button(x, monthName(x).slice(0, 3), monthName(x)))}
      </div>
    </div>;
}
function periodIn(ledger, address) {
  const [first, now] = [monthOf(ledger.dateFirst), thisMonth(ledger)];
  const id = String(address.period || "");
  const good = /^\d{4}(-(0[1-9]|1[0-2]))?$/.test(id) && id >= first.slice(0, id.length) && id <= now.slice(0, id.length);
  return periodOf(good ? id : now);
}
function Flow({ ledger, settings: settings2 }) {
  const address = useAddress();
  const [asList, setAsList] = React7.useState(false);
  const wanted = periodIn(ledger, address);
  const { value: flow2, error } = useLoaded(
    ledger,
    async (fresh) => ({ ...await flowOf(fresh, wanted), period: wanted }),
    [wanted.id]
  );
  const period = flow2 ? flow2.period : wanted;
  const m = money(ledger.ccy);
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  const shown2 = flow2 ? picture(flow2.rows, settings2) : null;
  const open = (node) => openNode(node, period, settings2);
  const filter = filterWords(ledger);
  return <div className="bb-stack">
      <Periods ledger={ledger} period={wanted} />
      {filter ? <Note>{filter}</Note> : null}
      {!shown2 ? <Empty>One moment…</Empty> : !flow2.rows.length && !flow2.unpriced ? <Empty>{`Nothing came in and nothing went out in ${period.name}.`}</Empty> : <Shown
    shown={shown2}
    flow={flow2}
    period={period}
    settings={settings2}
    m={m}
    open={open}
    asList={asList}
    setAsList={setAsList}
    ledger={ledger}
  />}
    </div>;
}
function Shown({ shown: shown2, flow: flow2, period, settings: settings2, m, open, asList, setAsList, ledger }) {
  const { cards: cards7, refunds, back: back2 } = shown2;
  const { nodes } = sankeyOf(shown2);
  const right = nodes.length - shown2.sources.length;
  const size = { height: Math.max(360, 40 * Math.max(right, shown2.sources.length)), minWidth: 760 };
  const chart3 = React7.useMemo(() => sankeyChart(shown2, m, open), [flow2, settings2]);
  const waits = shown2.waits + flow2.unpricedWaits;
  const openWaiting = () => openList(`Not sorted yet, ${period.name}`, async (fresh) => (await transactions(fresh, period.from, period.to)).filter((t) => t.waiting));
  return <React7.Fragment>
      <Cards>
        <Card
    label="Came in"
    value={m.cents(cards7.cameIn)}
    color={GOOD}
    note={period.name}
    onOpen={() => openPostings(
      `Came in, ${period.name}`,
      period,
      (p) => p.account.startsWith(`${INCOME}:`)
    )}
  />
        <Card
    label="Went out"
    value={m.cents(cards7.wentOut)}
    color={NEUTRAL}
    note={settings2.taxes || !cards7.taxes ? taxWords(settings2.taxes) : `Taxes not counted: ${m.cents(cards7.taxes)} more`}
    onOpen={() => openPostings(
      `Went out, ${period.name}`,
      period,
      (p) => p.account.startsWith(`${EXPENSES}:`) && (settings2.taxes || !isTax(p.account))
    )}
  />
        <Card
    label={cards7.left < 0 ? "Beyond money in" : "Left over"}
    value={m.size(cards7.left)}
    color={signColor(cards7.left)}
    note={cards7.left < 0 ? "More went out than came in" : settings2.taxes || !cards7.taxes ? "Came in less went out" : "After the taxes too"}
    onOpen={() => open({ id: cards7.left < 0 ? "beyond" : "left", name: cards7.left < 0 ? "Beyond money in" : "Left over" })}
  />
        <Card
    label="Not sorted yet"
    value={m.cents(Math.abs(cards7.waiting.in) + Math.abs(cards7.waiting.out))}
    color={waits ? ATTENTION : GOOD}
    note={waits ? `${plural(waits, "line waits", "lines wait")}. Say what ${waits === 1 ? "it is" : "these are"}, and the picture is right` : "All of it is sorted"}
    onOpen={openWaiting}
  />
      </Cards>
      {shown2.total ? <div className="bb-row">
          <button
    type="button"
    className="bb-button"
    aria-pressed={asList}
    onClick={() => setAsList(!asList)}
  >Show as a list</button>
        </div> : null}
      {!shown2.total ? null : asList ? <FlowList shown={shown2} m={m} open={open} /> : <div className="bb-scroll">
          <div
    role="img"
    style={size}
    aria-label={`Where the money came from and where it went, ${period.name}. "Show as a list" has the same numbers.`}
  >
            <EChartsPanel2 spec={chart3} />
          </div>
        </div>}
      <div>
        {refunds.filter((r) => !r.waiting).map((r) => <Note key={r.id}>{`${r.name}: ${m.cents(r.cents)} more came back than went out.`}</Note>)}
        {back2.filter((r) => !r.waiting).map((r) => <Note key={r.id}>{`${r.name}: ${m.cents(r.cents)} more went back than came in.`}</Note>)}
        {shown2.waits && !cards7.waiting.in && !cards7.waiting.out ? <Note>
            {`Not sorted yet: ${plural(shown2.waits, "line")}, together ${m.cents(0)}, so the picture does not show ${shown2.waits === 1 ? "it" : "them"}.`}
          </Note> : null}
        {flow2.unpriced ? <Note>
            {`${plural(flow2.unpriced, "posting is", "postings are")} not in the picture: there is no price in ${ledger.ccy} for ${flow2.unpriced === 1 ? "it" : "them"}.`}
          </Note> : null}
      </div>
    </React7.Fragment>;
}
var flow = panel({
  title: "Where the money came from, and where it went",
  load: async ({ ledger, settings: settings2 }) => await newestEntry(ledger) ? <Flow ledger={ledger} settings={settings2} /> : <Empty>{NOTHING_YET}</Empty>
});
var money_flow_default = { name: "Money flow", panels: [flow] };

// src/pages/transactions.tsx
import React8 from "react";
var plain2 = (text2) => String(text2 ?? "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
var DAY = /^\d{4}-\d{2}-\d{2}$/;
function filtered(rows, f, name = (a) => a) {
  const words = plain2(f.q).split(/\s+/).filter(Boolean);
  const cents = f.q ? parseCents(f.q) : null;
  const found = rows.filter((t) => {
    if (words.length) {
      const text2 = plain2([t.payee, t.narration, t.bankText, ...t.categories.map(name)].join(" "));
      const amount = cents !== null && (Math.abs(t.amount) === cents || t.postings.some((p) => Math.abs(p.cents || 0) === cents));
      if (!amount && !words.every((w) => text2.includes(w))) return false;
    }
    if (f.category && !t.categories.includes(f.category)) return false;
    if (f.paid && !t.postings.some((p) => p.account === f.paid)) return false;
    if (f.store && plain2(t.name) !== plain2(f.store)) return false;
    if (DAY.test(f.from || "") && t.date < f.from) return false;
    if (DAY.test(f.to || "") && t.date > f.to) return false;
    if (["in", "out"].includes(f.side) && t.kind !== f.side) return false;
    if (f.show === "waiting" && !t.waiting) return false;
    if (f.show === "split" && !t.split) return false;
    return true;
  });
  return f.order === "largest" ? found.map((t, i) => [t, i]).sort((a, b) => Math.abs(b[0].amount) - Math.abs(a[0].amount) || a[1] - b[1]).map(([t]) => t) : found;
}
var FILTERS = ["q", "category", "paid", "store", "from", "to", "side", "show", "order"];
function Typed({ label, value, set, ...rest }) {
  const [text2, setText] = React8.useState(value);
  const sent = React8.useRef(value);
  React8.useEffect(() => {
    if (value !== sent.current) setText(value);
    sent.current = value;
  }, [value]);
  React8.useEffect(() => {
    if (text2 === sent.current) return void 0;
    const timer = setTimeout(() => {
      sent.current = text2;
      set(text2);
    }, 300);
    return () => clearTimeout(timer);
  }, [text2]);
  return <label className="bb-label bb-grow">
      <span>{label}</span>
      <input className="bb-field" value={text2} onChange={(e) => setText(e.target.value)} {...rest} />
    </label>;
}
function Choice({ label, name, value, options }) {
  const all = value && !options.some(([v]) => v === value) ? [...options, [value, value]] : options;
  return <label className="bb-label bb-grow">
      <span>{label}</span>
      <select className="bb-field" value={value} onChange={(e) => setAddress({ [name]: e.target.value })}>
        {all.map(([v, text2]) => <option key={v} value={v}>{text2}</option>)}
      </select>
    </label>;
}
function List({ ledger, settings: settings2 }) {
  const address = useAddress();
  const { value: rows, error } = useLoaded(ledger, (fresh) => transactions(fresh));
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  if (!rows) return <Empty>One moment…</Empty>;
  if (!rows.length) return <Empty>{NOTHING_YET}</Empty>;
  const f = Object.fromEntries(FILTERS.map((k) => [k, address[k] || ""]));
  const shown2 = filtered(rows, f, settings2.name);
  const m = money(ledger.ccy);
  const accounts2 = (key) => [...new Set(rows.flatMap((t) => t[key]))].map((a) => [a, settings2.name(a)]).sort((a, b) => a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : a[0] < b[0] ? -1 : 1);
  const total = (kind) => shown2.filter((t) => t.kind === kind).reduce((s, t) => s + t.amount, 0);
  const stores = [...new Set(rows.map((t) => t.name))].sort();
  const on = FILTERS.some((k) => k !== "order" && f[k]);
  const filter = filterWords(ledger);
  return <div className="bb-stack">
      <div className="bb-row" role="search">
        <Typed
    label="Search"
    value={f.q}
    type="search"
    placeholder="A name, a note or an amount"
    set={(q) => setAddress({ q }, { replace: true })}
  />
        <Typed
    label="Store"
    value={f.store}
    list="bb-stores"
    set={(store) => setAddress({ store }, { replace: true })}
  />
        <datalist id="bb-stores">{stores.map((s) => <option key={s} value={s} />)}</datalist>
        <Choice
    label="Category"
    name="category"
    value={f.category}
    options={[["", "All categories"], ...accounts2("categories")]}
  />
        <Choice label="Account" name="paid" value={f.paid} options={[["", "All accounts"], ...accounts2("paid")]} />
        <Typed label="From" value={f.from} type="date" set={(from) => setAddress({ from })} />
        <Typed label="To" value={f.to} type="date" set={(to) => setAddress({ to })} />
        <Choice
    label="In or out"
    name="side"
    value={f.side}
    options={[["", "In and out"], ["in", "Money in"], ["out", "Money out"]]}
  />
        <Choice
    label="Show"
    name="show"
    value={f.show}
    options={[["", "All of them"], ["waiting", "Waits for you"], ["split", "Split bills"]]}
  />
        <Choice
    label="Order"
    name="order"
    value={f.order}
    options={[["", "Newest first"], ["largest", "Largest first"]]}
  />
      </div>
      {filter ? <Note>{filter}</Note> : null}
      <div className="bb-row">
        <p role="status">
          {`${plural(shown2.length, "transaction")}. Money in: ${m.cents(total("in"))}. Money out: ${m.size(total("out"))}.`}
        </p>
        {on ? <button
    type="button"
    className="bb-button"
    onClick={() => setAddress(Object.fromEntries(FILTERS.map((k) => [k, ""])))}
  >
            Show all
          </button> : null}
      </div>
      {shown2.length ? <TxTable key={JSON.stringify(f)} ledger={ledger} rows={shown2} /> : <Empty>No transaction fits these filters.</Empty>}
    </div>;
}
var list = panel({
  title: "All transactions",
  load: async ({ ledger, settings: settings2 }) => <List ledger={ledger} settings={settings2} />
});
var transactions_default = { name: "Transactions", panels: [list] };

// src/pages/review.tsx
var cards2 = panel({
  title: "Waiting for a decision",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const [lines, totals] = await Promise.all([waitingLines(ledger), uncategorizedTotals(ledger)]);
    const oldest = lines.length ? lines[lines.length - 1].date : "";
    return <Cards>
        <Card
      label="Lines to decide"
      value={String(lines.length)}
      color={lines.length ? ATTENTION : GOOD}
      note={lines.length ? `${plural(lines.length, "line")} to sort` : "Nothing waits. All lines have a category."}
      onOpen={lines.length ? () => openList("Waits for you", waitingLines) : null}
    />
        <Card
      label="Oldest waiting line"
      value={oldest ? dateName(oldest) : "\u2013"}
      color={oldest ? ATTENTION : MUTED}
      note={oldest ? "The line that has waited longest" : "None"}
    />
        {totals.filter((t) => Math.abs(t.value) >= 5e-3).map((t) => {
      const label = t.value > 0 ? "Not sorted: money out" : "Not sorted: money in";
      return <Card
        key={t.account}
        label={label}
        value={m.short(Math.abs(t.value))}
        color={ATTENTION}
        note={`${t.value > 0 ? "Spent" : "Received"}, not yet put in a category`}
        onOpen={() => openPostings(label, {}, (p) => p.account === t.account && isUncategorized(p.account))}
      />;
    })}
      </Cards>;
  }
});
var list2 = panel({
  title: "The waiting lines",
  load: async ({ ledger }) => {
    const lines = await waitingLines(ledger);
    return lines.length ? <TxTable ledger={ledger} rows={lines} /> : <Empty>Nothing waits. A line shows up here when bookbot does not know its category.</Empty>;
  }
});
function How() {
  return <Note>
      {canSave(useStore()) ? "Press a line, choose its category, look over what will change, and save. Undo takes it back." : "These pages are open for reading. To sort a line here, open your books with the command bookbot open. Or ask Claude to go through the waiting lines with you: it asks before it changes anything."}
    </Note>;
}
var help = panel({ title: "How to decide a line", load: async () => <How /> });
var review_default = {
  name: "Review",
  panels: [cards2, list2, help]
};

// src/pages/cash-and-cards.tsx
async function cashAndCards(ledger) {
  const all = (await accountBalances(ledger)).filter((a) => cashLike(a, ledger.ccy) && Math.abs(a.value) >= 5e-3);
  return {
    cash: all.filter((a) => a.account.startsWith(`${ASSETS}:`)).sort((a, b) => b.value - a.value),
    cards: all.filter((a) => a.account.startsWith(`${LIABILITIES}:`)).sort((a, b) => a.value - b.value)
  };
}
var sum = (list3) => list3.reduce((s, a) => s + a.value, 0);
var cards3 = panel({
  title: "Cash and cards today",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const { cash, cards: owed } = await cashAndCards(ledger);
    const left = sum(cash) + sum(owed);
    return <Cards>
        <Card
      label="Cash"
      value={m.short(sum(cash))}
      color={GOOD}
      note={`${plural(cash.length, "account")} in ${ledger.ccy}`}
    />
        <Card
      label="Owed on cards and loans"
      value={m.short(-sum(owed))}
      color={owed.length ? BAD : MUTED}
      note={plural(owed.length, "account")}
    />
        <Card
      label="Cash less what you owe"
      value={m.short(left)}
      color={signColor(left)}
      note="What is left if you paid all of it today"
    />
      </Cards>;
  }
});
function accountTable(ledger, settings2, list3, sign, header, none) {
  const m = money(ledger.ccy);
  if (!list3.length) return emptyTable(none);
  const old = (day) => !!day && dayDiff(day, ledger.dateLast) > 45;
  return table(
    [
      { field: "account", headerName: "Account", minWidth: 160, valueFormatter: (v) => settings2.name(v) },
      { field: "value", headerName: header, align: "right", valueFormatter: (v) => m.full(sign * v) },
      {
        field: "last",
        headerName: "Last entry",
        minWidth: 120,
        valueFormatter: (v) => v ? `${dateName(v)}${old(v) ? " (old)" : ""}` : "",
        color: (r) => old(r.last) ? ATTENTION : ""
      }
    ],
    list3.map((a) => ({ account: a.account, value: a.value, last: a.last })),
    { open: (r) => () => openAccount(r.account, settings2.name(r.account)) }
  );
}
var cashTable = panel({
  title: "Cash accounts",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => accountTable(
    ledger,
    settings2,
    (await cashAndCards(ledger)).cash,
    1,
    "Balance",
    `No ${ledger.ccy} account with a balance yet.`
  )
});
var cardTable = panel({
  title: "Cards and loans",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => accountTable(
    ledger,
    settings2,
    (await cashAndCards(ledger)).cards,
    -1,
    "Owed",
    "Nothing owed."
  )
});
var trend = panel({
  title: "Cash and what you owe, last 12 months",
  kind: "chart",
  height: "340px",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const { cash, cards: owed } = await cashAndCards(ledger);
    if (!cash.length && !owed.length) return emptyChart("No cash or card balances yet.");
    const cashSet = new Set(cash.map((a) => a.account));
    const cardSet = new Set(owed.map((a) => a.account));
    const months = monthsFrom(addMonths(now, -11), now);
    const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(number) AS n
      WHERE account ~ '^(${ASSETS}|${LIABILITIES}):' AND currency = ${str(ledger.ccy)} GROUP BY year, month, account`);
    const changes = /* @__PURE__ */ new Map();
    for (const r of rows) {
      const side = cashSet.has(r.account) ? "cash" : cardSet.has(r.account) ? "owed" : null;
      if (!side) continue;
      const key = ym(r.year, r.month) < months[0] ? "start" : ym(r.year, r.month);
      if (!changes.has(key)) changes.set(key, { cash: 0, owed: 0 });
      changes.get(key)[side] += r.n;
    }
    const running = { ...changes.get("start") || { cash: 0, owed: 0 } };
    const series = { cash: [], owed: [] };
    for (const month of months) {
      const c = changes.get(month);
      if (c) {
        running.cash += c.cash;
        running.owed += c.owed;
      }
      series.cash.push(running.cash);
      series.owed.push(-running.owed);
    }
    return monthChart({
      months,
      labels: months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        {
          name: "Cash",
          type: "line",
          smooth: true,
          symbol: "none",
          data: series.cash,
          lineStyle: { width: 3, color: GOOD },
          itemStyle: { color: GOOD },
          areaStyle: { color: GOOD, opacity: 0.08 }
        },
        {
          name: "Owed",
          type: "line",
          smooth: true,
          symbol: "none",
          data: series.owed,
          lineStyle: { width: 3, color: BAD },
          itemStyle: { color: BAD }
        }
      ],
      extra: { color: [GOOD, BAD, NEUTRAL] }
    });
  }
});
var cash_and_cards_default = {
  name: "Cash and cards",
  panels: [cards3, cashTable, cardTable, trend]
};

// src/pages/more-charts.tsx
import React9 from "react";

// src/pages/income-and-expenses.tsx
function recentMonths(ledger, rows, count2) {
  const now = thisMonth(ledger);
  const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
  return monthsFrom(addMonths(now, -(count2 - 1)), now).filter((x) => x >= first);
}
var cards4 = panel({
  title: "The last 12 months",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12);
    const t = monthTotals(rows, months, settings2.taxes);
    const sum3 = (key) => months.reduce((s, x) => s + t[x][key], 0);
    const income = sum3("income");
    const saved2 = income - sum3("expenses");
    const span2 = months.length ? `${monthShort(months[0])} to ${monthShort(months[months.length - 1])}` : "No months yet";
    return <Cards>
        <Card label="Income" value={m.short(income)} color={GOOD} note={span2} />
        <Card label="Expenses" value={m.short(sum3("spending"))} color={BAD} note={taxWords(settings2.taxes)} />
        <Card
      label="Saved"
      value={m.short(saved2)}
      color={signColor(saved2)}
      note={`${plural(months.length, "month")}, after taxes`}
    />
        <Card
      label="Savings rate"
      value={income > 0 ? pct(saved2 / income) : "\u2013"}
      color={income > 0 ? signColor(saved2) : MUTED}
      note="Saved as a share of income, after taxes"
    />
      </Cards>;
  }
});
var chart = panel({
  title: "Income, expenses and savings rate by month",
  kind: "chart",
  height: "400px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("No income or expenses yet.");
    const months = recentMonths(ledger, rows, 24);
    const t = monthTotals(rows, months, settings2.taxes);
    const rate = months.map((x) => t[x].income > 0 ? Math.round(1e3 * (t[x].income - t[x].expenses) / t[x].income) / 10 : null);
    return {
      grid: { left: 8, right: 8, top: 40, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: AXIS },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, textStyle: { fontSize: 15 } },
      xAxis: { type: "category", data: months.map(monthShort), axisLabel: AXIS },
      yAxis: [
        { type: "value", axisLabel: { ...AXIS, formatter: m.axis }, splitLine: SPLIT_LINE },
        { type: "value", axisLabel: { ...AXIS, formatter: "{value}%" }, splitLine: { show: false } }
      ],
      series: [
        { name: "Income", type: "bar", data: months.map((x) => t[x].income), itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] }, tooltip: { valueFormatter: m.short } },
        {
          name: `Expenses (${taxWords(settings2.taxes).toLowerCase()})`,
          type: "bar",
          data: months.map((x) => t[x].spending),
          itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] },
          tooltip: { valueFormatter: m.short }
        },
        {
          name: "Savings rate",
          type: "line",
          yAxisIndex: 1,
          data: rate,
          smooth: 0.2,
          symbol: "circle",
          symbolSize: 5,
          connectNulls: true,
          lineStyle: { width: 2, color: NEUTRAL },
          itemStyle: { color: NEUTRAL },
          tooltip: { valueFormatter: (v) => v == null ? "\u2013" : `${v}%` }
        }
      ]
    };
  }
});
var sources = panel({
  title: "Income by source, last 12 months",
  kind: "chart",
  width: "50%",
  height: "590px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = new Set(recentMonths(ledger, rows, 12));
    const sums = /* @__PURE__ */ new Map();
    for (const r of rows) {
      if (months.has(r.month) && r.account.startsWith(`${INCOME}:`)) sums.set(r.account, (sums.get(r.account) || 0) - r.value);
    }
    const list3 = [...sums].map(([account, value]) => ({ account, value })).filter((x) => x.value > 0.5).sort((a, b) => b.value - a.value);
    if (!list3.length) return emptyChart("No income in the last 12 months.");
    const top = list3.slice(0, 7);
    const rest = list3.slice(7).reduce((s, x) => s + x.value, 0);
    const data = [
      ...top.map((x, i) => ({
        name: settings2.name(x.account),
        value: x.value,
        itemStyle: { color: PALETTE[i % PALETTE.length] }
      })),
      ...rest > 0 ? [{ name: "Other", value: rest, itemStyle: { color: MUTED } }] : []
    ];
    return {
      tooltip: { trigger: "item", valueFormatter: m.short, textStyle: { fontSize: 15 } },
      legend: { type: "scroll", orient: "vertical", right: 0, top: "middle", textStyle: AXIS, width: "45%" },
      series: [{ type: "pie", radius: ["45%", "75%"], center: ["28%", "50%"], label: { show: false }, data }]
    };
  }
});
var byMonth = panel({
  title: "Month by month",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12).reverse();
    if (!rows.length || !months.length) return emptyTable("No income or expenses yet.");
    const t = monthTotals(rows, months, settings2.taxes);
    const color = (r, v) => signColor(v);
    return table([
      { field: "month", headerName: "Month", valueFormatter: (v) => monthName(v) },
      { field: "income", headerName: "Income", align: "right", valueFormatter: (v) => m.short(v) },
      {
        field: "spending",
        headerName: `Expenses (${taxWords(settings2.taxes).toLowerCase()})`,
        align: "right",
        valueFormatter: (v) => m.short(v)
      },
      { field: "saved", headerName: "Saved after taxes", align: "right", valueFormatter: (v) => m.short(v), color },
      { field: "rate", headerName: "Rate", align: "right", valueFormatter: (v) => v == null ? "\u2013" : pct(v), color }
    ], months.map((x) => {
      const { income, expenses, spending } = t[x];
      return { month: x, income, spending, saved: income - expenses, rate: income > 0 ? (income - expenses) / income : null };
    }));
  }
});
var income_and_expenses_default = [cards4, chart, sources, byMonth];

// src/pages/net-worth.tsx
var cards5 = panel({
  title: "Net worth today",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    const n = nw.months.length;
    const last = (list3) => n ? list3[n - 1] : 0;
    const back2 = n > 12 ? n - 13 : 0;
    const change3 = last(nw.net) - (nw.net[back2] ?? 0);
    const since = n > 12 ? "in 12 months" : n > 1 ? `since ${monthName(nw.months[0])}` : n ? `First month: ${monthName(nw.months[0])}` : "No balances yet";
    return <div>
        <Cards>
          <Card
      label="Net worth"
      value={m.short(last(nw.net))}
      color={INK}
      note={`What you own less what you owe, ${n ? monthName(nw.months[n - 1]) : "today"}`}
    />
          <Card
      label="What you own"
      value={m.short(last(nw.assets))}
      color={GOOD}
      note="Cash, investments, things you own"
    />
          <Card label="What you owe" value={m.short(-last(nw.liabilities))} color={BAD} note="Cards and loans" />
          <Card label="Change" value={m.signed(change3)} color={signColor(change3)} note={since} />
        </Cards>
        {nw.missing.length ? <Note>
            {`Not counted: ${nw.missing.join(", ")}. These have no price in ${ledger.ccy} (add a price entry to count them).`}
          </Note> : null}
      </div>;
  }
});
var chart2 = panel({
  title: "Assets, liabilities and net worth by month",
  kind: "chart",
  height: "400px",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    if (!nw.months.length) return emptyChart("No balances yet.");
    return monthChart({
      months: nw.months,
      labels: nw.months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        { name: "Assets", type: "bar", stack: "balance", data: nw.assets, itemStyle: { color: GOOD } },
        { name: "Liabilities", type: "bar", stack: "balance", data: nw.liabilities, itemStyle: { color: BAD } },
        { name: "Net worth", type: "line", data: nw.net, smooth: true, symbol: "circle", symbolSize: 5, lineStyle: { width: 3, color: NEUTRAL }, itemStyle: { color: NEUTRAL } }
      ]
    });
  }
});
var accounts = panel({
  title: "Accounts now and 12 months ago",
  kind: "table",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const then = addMonths(now, -12);
    const [a, b] = await Promise.all([accountBalances(ledger), accountBalances(ledger, then)]);
    const before = new Map(b.map((x) => [x.account, x.value]));
    const rows = a.map((x) => ({ account: x.account, now: x.value, then: before.get(x.account) || 0, missing: x.missing.join(", ") })).filter((r) => Math.abs(r.now) >= 5e-3 || Math.abs(r.then) >= 5e-3 || r.missing);
    for (const x of b) {
      if (!a.some((y) => y.account === x.account) && Math.abs(x.value) >= 5e-3) rows.push({ account: x.account, now: 0, then: x.value, missing: "" });
    }
    if (!rows.length) return emptyTable("No accounts with a balance yet.");
    rows.sort((x, y) => Math.abs(y.now) - Math.abs(x.now));
    const signed = (v) => Math.abs(v) < 5e-3 ? "\u2013" : m.full(v);
    return table([
      { field: "account", headerName: "Account", minWidth: 200, valueFormatter: (v) => settings2.name(v) },
      { field: "now", headerName: monthName(now), align: "right", valueFormatter: signed },
      { field: "then", headerName: monthName(then), align: "right", valueFormatter: signed },
      {
        field: "change",
        headerName: "Change",
        align: "right",
        valueGetter: (v, r) => r.now - r.then,
        valueFormatter: (v) => Math.abs(v) < 5e-3 ? "\u2013" : m.signed(v),
        color: (r, v) => signColor(v)
      },
      { field: "missing", headerName: "Not counted", valueFormatter: (v) => v || "", color: () => MUTED }
    ], rows, { open: (r) => () => openAccount(r.account, settings2.name(r.account)) });
  }
});
var net_worth_default = [cards5, chart2, accounts];

// src/pages/spending.tsx
var firstMonth = (rows, now) => rows.length ? rows.map((r) => r.month).sort()[0] : now;
var cards6 = panel({
  title: "Spending at a glance",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const [rows, newest] = await Promise.all([flowRows(ledger), newestEntry(ledger)]);
    if (!newest) return <Empty>{NOTHING_YET}</Empty>;
    const now = thisMonth(ledger);
    const first = firstMonth(rows, now);
    const before = monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((x) => x >= first);
    const year = now.slice(0, 4);
    const ytd = monthsFrom(`${year}-01`, now).filter((x) => x >= first);
    const lastYtd = monthsFrom(`${Number(year) - 1}-01`, addMonths(now, -12)).filter((x) => x >= first);
    const t = monthTotals(rows, [.../* @__PURE__ */ new Set([...before, ...ytd, ...lastYtd, now])], settings2.taxes);
    const sum3 = (months) => months.reduce((s, x) => s + t[x].spending, 0);
    const avg = before.length ? sum3(before) / before.length : null;
    const diff = lastYtd.length ? sum3(ytd) - sum3(lastYtd) : null;
    const words = taxWords(settings2.taxes);
    return <Cards>
        <Card label={`Spent in ${monthShort(now)}`} value={m.short(t[now].spending)} color={NEUTRAL} note={words} />
        <Card
      label="Monthly average"
      value={avg == null ? "\u2013" : m.short(avg)}
      color={NEUTRAL}
      note={avg == null ? "No earlier month yet" : `The ${before.length} months before ${monthShort(now)}. ${words}`}
    />
        <Card
      label={`${year} so far`}
      value={m.short(sum3(ytd))}
      color={NEUTRAL}
      note={`Jan to ${monthShort(now)}. ${words}`}
    />
        <Card
      label="Against last year"
      value={diff == null ? "\u2013" : m.signed(diff)}
      color={signColor(diff, { goodWhen: "down" })}
      note={diff == null ? "No data for last year" : `Same months of ${Number(year) - 1}: ${m.short(sum3(lastYtd))}. ${words}`}
    />
      </Cards>;
  }
});
var byMonth2 = panel({
  title: "Spending by category, last 12 months",
  kind: "chart",
  height: "420px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= firstMonth(rows, now));
    const cats = spendingByCategory(rows, months, settings2.taxes).filter((c) => c.value > 0);
    if (!cats.length) return emptyChart("No spending yet.");
    const top = cats.slice(0, TOP_CATEGORIES).map((c) => c.category);
    const names = cats.length > top.length ? [...top, "Other"] : top;
    const series = names.map((name, i) => ({
      name: name === "Other" ? name : settings2.name(`${EXPENSES}:${name}`),
      type: "bar",
      stack: "spending",
      emphasis: { focus: "series" },
      itemStyle: { color: name === "Other" ? MUTED : PALETTE[i % PALETTE.length] },
      data: months.map((month) => {
        const c = spendingByCategory(rows, [month], settings2.taxes);
        return c.filter((x) => name === "Other" ? !top.includes(x.category) : x.category === name).reduce((s, x) => s + x.value, 0);
      })
    }));
    return monthChart({ months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short, series });
  }
});
var yearVsYear = panel({
  title: "Top categories: this year against last year",
  kind: "chart",
  width: "50%",
  height: "560px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const year = Number(now.slice(0, 4));
    const ytd = monthsFrom(`${year}-01`, now);
    const lastYtd = monthsFrom(`${year - 1}-01`, addMonths(now, -12));
    const thisYear = spendingByCategory(rows, ytd, settings2.taxes).filter((c) => c.value > 0);
    if (!thisYear.length) return emptyChart(`No spending in ${year} yet.`);
    const last = new Map(spendingByCategory(rows, lastYtd, settings2.taxes).map((c) => [c.category, c.value]));
    const shown2 = thisYear.slice(0, TOP_CATEGORIES).reverse();
    const span2 = now.endsWith("-12") ? "" : ` (Jan to ${monthShort(now).slice(0, 3)})`;
    return {
      grid: { left: 8, right: 24, top: 36, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: AXIS },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        valueFormatter: m.short,
        textStyle: { fontSize: 15 }
      },
      xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis, hideOverlap: true }, splitLine: SPLIT_LINE },
      yAxis: { type: "category", data: shown2.map((c) => settings2.name(`${EXPENSES}:${c.category}`)), axisLabel: AXIS },
      series: [
        { name: `${year}${span2}`, type: "bar", data: shown2.map((c) => c.value), itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] } },
        {
          name: `${year - 1}${span2}`,
          type: "bar",
          data: shown2.map((c) => last.get(c.category) || 0),
          itemStyle: { color: MUTED, borderRadius: [0, 3, 3, 0] }
        }
      ]
    };
  }
});
var largest2 = panel({
  title: "The largest expenses of the month",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 12, settings2.taxes);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return expenseTable(rows, m, settings2);
  }
});
var spending_default = [cards6, byMonth2, yearVsYear, largest2];

// src/pages/more-charts.tsx
var PARTS = [
  { id: MOVED["net-worth"], name: "Net worth", panels: net_worth_default },
  { id: MOVED.spending, name: "Spending", panels: spending_default },
  { id: MOVED["income-and-expenses"], name: "Income and expenses", panels: income_and_expenses_default }
];
var startOf = (part) => [...document.querySelectorAll("h3.title")].find((h) => h.textContent === part.panels[0].title);
function Chooser() {
  const { chart: chart3 = "" } = useAddress();
  const part = PARTS.find((p) => p.id === chart3);
  React9.useEffect(() => {
    if (!part) return void 0;
    const go = () => {
      const start = startOf(part);
      if (start) start.scrollIntoView({ block: "start" });
    };
    const timers = [0, 300, 900, 1800].map((ms) => setTimeout(go, ms));
    const stop = () => timers.forEach(clearTimeout);
    const signs = ["wheel", "touchstart", "keydown", "mousedown"];
    signs.forEach((name) => window.addEventListener(name, stop, { once: true }));
    return () => {
      stop();
      signs.forEach((name) => window.removeEventListener(name, stop));
    };
  }, [chart3]);
  return <div className="bb-row" role="group" aria-label="Go to the charts of">
      {PARTS.map((p) => <button
    key={p.id}
    type="button"
    className="bb-button"
    aria-pressed={p.id === chart3}
    onClick={() => setAddress({ chart: p.id })}
  >
          {p.name}
        </button>)}
    </div>;
}
var chooser = panel({ title: "Which charts", load: async () => <Chooser /> });
var more_charts_default = { name: "More charts", panels: [chooser, ...PARTS.flatMap((p) => p.panels)] };

// src/pages/custom.tsx
// BOOKBOT-CUSTOM-DASHBOARDS-START
var CUSTOM_DASHBOARDS_JSON = "[]";
// BOOKBOT-CUSTOM-DASHBOARDS-END
var ROOTS = ["Assets", "Liabilities", "Equity", "Income", "Expenses"];
var CREDIT_ROOTS = ["Income", "Liabilities", "Equity"];
var DEBIT_ROOTS = ["Assets", "Expenses"];
var KINDS = ["kpi_total", "monthly_trend", "category_breakdown", "yoy_comparison", "top_expenses"];
var WINDOWS = ["this_month", "last_month", "ytd", "last_12_months", "all_time"];
var WIDTHS = { full: "100%", half: "50%", third: "33.33%" };
var ACCOUNT = /^(Assets|Liabilities|Equity|Income|Expenses)(:[A-Z0-9][A-Za-z0-9-]*)+$/;
var SLUG = /^[a-z0-9][a-z0-9-]{0,40}$/;
var TAG = /^[A-Za-z0-9_-]{1,40}$/;
var SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
var text = (v, most) => typeof v === "string" ? v.slice(0, most) : "";
var accountOk = (a) => typeof a === "string" && (ROOTS.includes(a) || ACCOUNT.test(a));
var rootOf = (a) => a.split(":")[0];
function checkPanel(p) {
  if (!p || typeof p !== "object" || !KINDS.includes(p.kind)) return null;
  const accounts2 = Array.isArray(p.accounts) ? p.accounts.filter(accountOk).slice(0, 20) : [];
  if (!accounts2.length || !text(p.title, 80)) return null;
  const roots = accounts2.map(rootOf);
  if (roots.some((r) => CREDIT_ROOTS.includes(r)) && roots.some((r) => DEBIT_ROOTS.includes(r))) return null;
  return {
    kind: p.kind,
    title: text(p.title, 80),
    accounts: accounts2,
    window: WINDOWS.includes(p.window) ? p.window : "ytd",
    months: [6, 12, 24].includes(p.months) ? p.months : 12,
    chart: p.chart === "line" ? "line" : "bar",
    payee: text(p.payee, 80).toLowerCase(),
    tag: typeof p.tag === "string" && TAG.test(p.tag) ? p.tag : "",
    limit: Number.isInteger(p.limit) && p.limit >= 1 && p.limit <= 50 ? p.limit : 15,
    width: typeof p.width === "string" && Object.hasOwn(WIDTHS, p.width) ? WIDTHS[p.width] : WIDTHS.half
  };
}
function customSpecs() {
  let pages;
  try {
    pages = JSON.parse(CUSTOM_DASHBOARDS_JSON);
  } catch (e) {
    return [];
  }
  if (!Array.isArray(pages)) return [];
  return pages.slice(0, 20).map((page) => {
    if (!page || typeof page !== "object" || typeof page.id !== "string" || !SLUG.test(page.id)) return null;
    const panels = (Array.isArray(page.panels) ? page.panels : []).slice(0, 12).map(checkPanel).filter(Boolean);
    const name = text(page.name, 60);
    return name && panels.length ? { id: page.id, name, panels } : null;
  }).filter(Boolean);
}
var rootRows = once(async (ledger, root) => {
  if (!ROOTS.includes(root)) return [];
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT id, date, payee, narration, tags, account,
      number(convert(position, ${str(ccy)}, date)) AS n, currency(convert(position, ${str(ccy)}, date)) AS c
    WHERE account ~ '^${root}:'`);
  const sign = CREDIT_ROOTS.includes(root) ? -1 : 1;
  return rows.filter((r) => typeof r.n === "number" && isFinite(r.n)).map((r) => ({
    entry: r.id,
    date: String(r.date),
    month: String(r.date).slice(0, 7),
    payee: r.payee || "",
    narration: r.narration || "",
    tags: Array.isArray(r.tags) ? r.tags.map(String) : r.tags && typeof r.tags === "object" ? Object.keys(r.tags) : [],
    account: String(r.account),
    priced: r.c === ccy,
    currency: String(r.c),
    value: r.c === ccy ? sign * r.n : 0
  }));
});
function prefixOf(account, accounts2) {
  let best = null;
  for (const a of accounts2) {
    if ((account === a || account.startsWith(`${a}:`)) && (best === null || a.length > best.length)) best = a;
  }
  return best;
}
function categoryOf(account, prefix) {
  const rest = account === prefix ? "" : account.slice(prefix.length + 1);
  return rest ? rest.split(":")[0] : prefix.split(":").pop();
}
function span(window2, now) {
  if (window2 === "this_month") return [now, now];
  if (window2 === "last_month") return [addMonths(now, -1), addMonths(now, -1)];
  if (window2 === "ytd") return [`${now.slice(0, 4)}-01`, now];
  if (window2 === "last_12_months") return [addMonths(now, -11), now];
  return null;
}
function windowLabel(window2, now) {
  const s = span(window2, now);
  if (!s) return "all time";
  if (s[0] === s[1]) return monthName(s[0]);
  if (window2 === "ytd") return `Jan to ${SHORT[Number(now.slice(5, 7)) - 1]} ${now.slice(0, 4)}`;
  return `${monthName(s[0])} to ${monthName(s[1])}`;
}
var inSpan = (r, s) => !s || r.month >= s[0] && r.month <= s[1];
function scope(panel2, now) {
  if (panel2.kind === "monthly_trend") {
    const first = addMonths(now, -(panel2.months - 1));
    return (r) => r.month >= first && r.month <= now;
  }
  if (panel2.kind === "yoy_comparison") {
    const year = Number(now.slice(0, 4));
    const upto = now.slice(5, 7);
    return (r) => r.month.slice(5, 7) <= upto && [year, year - 1].includes(Number(r.month.slice(0, 4)));
  }
  const s = span(panel2.window, now);
  return (r) => inSpan(r, s);
}
function unpricedNote(left, ccy) {
  if (!left.length) return "";
  const currencies = [...new Set(left.map((r) => r.currency))].sort();
  return `${plural(left.length, "posting", "postings")} in ${currencies.join(", ")} left out (no price in ${ccy})`;
}
async function selected(ledger, panel2) {
  const roots = [...new Set(panel2.accounts.map(rootOf))];
  const [newest, ...lists] = await Promise.all([newestEntry(ledger), ...roots.map((r) => rootRows(ledger, r))]);
  const now = newest ? String(newest).slice(0, 7) : "";
  if (!now) return { rows: [], note: "", now };
  const inside = scope(panel2, now);
  const rows = [];
  const left = [];
  for (const r of lists.flat()) {
    const prefix = prefixOf(r.account, panel2.accounts);
    if (prefix === null || !inside(r)) continue;
    if (panel2.payee && !(r.payee || r.narration).toLowerCase().includes(panel2.payee)) continue;
    if (panel2.tag && !r.tags.includes(panel2.tag)) continue;
    if (r.priced) rows.push({ ...r, prefix });
    else left.push(r);
  }
  return { rows, note: unpricedNote(left, ledger.ccy), now };
}
var order = (a, b) => a < b ? -1 : a > b ? 1 : 0;
var sum2 = (list3) => list3.reduce((s, r) => s + r.value, 0);
var NO_DATA = "No entries for this panel.";
function withNote(option, note) {
  if (!note) return option;
  const style = { color: MUTED, fontSize: 15, fontWeight: "normal" };
  const title = { text: note, left: "center", bottom: 0, textStyle: style };
  return { ...option, grid: { ...option.grid, bottom: 36 }, title };
}
function kpiTotal(panel2) {
  return panel({
    title: panel2.title,
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return <Cards><Card label={panel2.title} value="–" color={MUTED} note={NO_DATA} /></Cards>;
      const words = `${windowLabel(panel2.window, now)} \xB7 ${plural(rows.length, "entry", "entries")}`;
      return <Cards>
          <Card
        label={panel2.title}
        value={m.full(sum2(rows))}
        color={NEUTRAL}
        note={note ? `${words} \xB7 ${note}` : words}
      />
        </Cards>;
    }
  });
}
function monthlyTrend(panel2) {
  return panel({
    title: panel2.title,
    kind: "chart",
    height: "360px",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyChart(NO_DATA);
      const months = monthsFrom(addMonths(now, -(panel2.months - 1)), now);
      const sums = Object.fromEntries(months.map((x) => [x, 0]));
      for (const r of rows) sums[r.month] += r.value;
      const series = [{
        name: "Amount",
        type: panel2.chart,
        smooth: false,
        itemStyle: { color: PALETTE[0] },
        data: months.map((x) => sums[x])
      }];
      return withNote(monthChart({
        months,
        labels: months.map(monthShort),
        axis: m.axis,
        tooltip: m.short,
        series,
        legend: false
      }), note);
    }
  });
}
function categoryBreakdown(panel2) {
  return panel({
    title: panel2.title,
    kind: "chart",
    height: "400px",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyChart(NO_DATA);
      const sums = /* @__PURE__ */ new Map();
      for (const r of rows) {
        const c = categoryOf(r.account, r.prefix);
        sums.set(c, (sums.get(c) || 0) + r.value);
      }
      const items = [...sums].filter(([, v]) => Math.abs(v) >= 5e-3).sort((a, b) => b[1] - a[1] || order(a[0], b[0]));
      if (!items.length) {
        return emptyChart(`No entries in ${windowLabel(panel2.window, now)}.` + (note ? ` ${note}.` : ""));
      }
      const shown2 = items.slice().reverse();
      return withNote({
        grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "shadow" },
          valueFormatter: m.short,
          textStyle: { fontSize: 15 }
        },
        xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis }, splitLine: SPLIT_LINE },
        yAxis: { type: "category", data: shown2.map(([c]) => c), axisLabel: AXIS },
        series: [{
          name: "Amount",
          type: "bar",
          data: shown2.map(([, v]) => v),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] }
        }]
      }, note);
    }
  });
}
function yoyComparison(panel2) {
  return panel({
    title: panel2.title,
    kind: "chart",
    height: "360px",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyChart(NO_DATA);
      const year = Number(now.slice(0, 4));
      const upto = Number(now.slice(5, 7));
      const numbers = Array.from({ length: upto }, (_, i) => i + 1);
      const thisYear = numbers.map(() => 0);
      const lastYear2 = numbers.map(() => 0);
      for (const r of rows) {
        const k = Number(r.month.slice(5, 7));
        if (Number(r.month.slice(0, 4)) === year) thisYear[k - 1] += r.value;
        else lastYear2[k - 1] += r.value;
      }
      const series = [
        { name: String(year), type: "bar", data: thisYear, itemStyle: { color: PALETTE[0] } },
        { name: String(year - 1), type: "bar", data: lastYear2, itemStyle: { color: MUTED } }
      ];
      return withNote(monthChart({
        months: numbers.map((k) => SHORT[k - 1]),
        axis: m.axis,
        tooltip: m.short,
        series
      }), note);
    }
  });
}
function topExpenses(panel2) {
  return panel({
    title: panel2.title,
    kind: "table",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyTable(NO_DATA);
      const top = rows.slice().sort((a, b) => b.value - a.value || -order(a.date, b.date) || order(a.account, b.account) || order(a.payee || a.narration, b.payee || b.narration)).slice(0, panel2.limit);
      if (!top.length) {
        return emptyTable(`No entries in ${windowLabel(panel2.window, now)}.` + (note ? ` ${note}.` : ""));
      }
      const last = { entry: "", date: "", payee: note, narration: "", account: "", value: null };
      const shown2 = note ? [...top, last] : top;
      const byEntry = new Map((await transactions(ledger)).map((t) => [t.entry, t]));
      const list3 = top.map((r) => byEntry.get(r.entry));
      return table([
        { field: "date", headerName: "Date", minWidth: 110 },
        { field: "payee", headerName: "Name", minWidth: 120, valueGetter: (v, r) => r.payee || r.narration },
        { field: "account", headerName: "Account", minWidth: 140 },
        {
          field: "value",
          headerName: "Amount",
          align: "right",
          valueFormatter: (v) => typeof v === "number" ? m.full(v) : ""
        }
      ], shown2, { open: (r) => r.entry ? () => openTx(list3, r.id) : null });
    }
  });
}
var MAKERS = {
  kpi_total: kpiTotal,
  monthly_trend: monthlyTrend,
  category_breakdown: categoryBreakdown,
  yoy_comparison: yoyComparison,
  top_expenses: topExpenses
};
function customPages(taken = []) {
  const used = new Set([...taken, ...Object.keys(MOVED)].map(slug));
  return customSpecs().map((page) => {
    let { name } = page;
    for (let n = 1; used.has(slug(name)); n++) name = `${page.name} (custom${n > 1 ? ` ${n}` : ""})`;
    used.add(slug(name));
    return { name, panels: page.panels.map((p) => MAKERS[p.kind](p)) };
  });
}

// src/pages/index.tsx
var starter = [overview_default, money_flow_default, transactions_default, review_default, cash_and_cards_default, more_charts_default];
followMovedPages();
var index_default = defineConfig({
  theme: { dashboard: { panel: { style: { borderRadius: "10px" } } } },
  dashboards: [...starter, ...customPages(starter.map((page) => page.name))]
});
export {
  index_default as default
};
