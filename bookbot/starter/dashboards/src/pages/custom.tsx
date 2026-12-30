// Custom pages: the pages of custom-dashboards.yaml, which `bookbot dashboards.save` writes into the one line below
// (CUSTOM_DASHBOARDS_JSON, between the two marker lines of the built dashboards.tsx). The spec is data only: no
// code, no query text. This file checks it again here, queries fixed BQL texts only (one per account root), and
// filters the rows by account, payee and tag in the browser. Every text of the spec is shown as text of React or on
// a canvas, never as html. bookbot.dashboards.custom computes the same numbers in Python (the dry run of
// dashboards.save shows them).
//
// The rules of the numbers are those of docs/dashboards.md: postings in the operating currency (converted at the
// price of their date); Income, Liabilities and Equity with the sign changed; "this month" is the month of the
// newest transaction; a category is the next part of the account below the account of the panel. A posting with no
// price in the operating currency is left out, and the panel says so (the same words as the dry run).
import React from "react";
import {
  AXIS, Card, Cards, MOVED, MUTED, NEUTRAL, PALETTE, SPLIT_LINE, addMonths, cachedQuery, emptyChart, emptyTable, money,
  monthChart, monthName, monthShort, monthsFrom, once, openTx, panel as onePanel, plural, slug,
  str, table,
} from "@kit";
import { newestEntry, transactions } from "./data";

// BOOKBOT-CUSTOM-DASHBOARDS-START
const CUSTOM_DASHBOARDS_JSON = "[]";
// BOOKBOT-CUSTOM-DASHBOARDS-END

const ROOTS = ["Assets", "Liabilities", "Equity", "Income", "Expenses"];
const CREDIT_ROOTS = ["Income", "Liabilities", "Equity"];
const DEBIT_ROOTS = ["Assets", "Expenses"];
const KINDS = ["kpi_total", "monthly_trend", "category_breakdown", "yoy_comparison", "top_expenses"];
const WINDOWS = ["this_month", "last_month", "ytd", "last_12_months", "all_time"];
const WIDTHS = { full: "100%", half: "50%", third: "33.33%" };
const ACCOUNT = /^(Assets|Liabilities|Equity|Income|Expenses)(:[A-Z0-9][A-Za-z0-9-]*)+$/;  // bookbot.bean.ACCOUNT
const SLUG = /^[a-z0-9][a-z0-9-]{0,40}$/;
const TAG = /^[A-Za-z0-9_-]{1,40}$/;
const SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const text = (v, most) => (typeof v === "string" ? v.slice(0, most) : "");
const accountOk = (a) => typeof a === "string" && (ROOTS.includes(a) || ACCOUNT.test(a));
const rootOf = (a) => a.split(":")[0];

// One panel of the spec, checked again: null when it is not one that bookbot writes (a panel that mixes the roots
// of both signs is one bookbot refuses).
function checkPanel(p) {
  if (!p || typeof p !== "object" || !KINDS.includes(p.kind)) return null;
  const accounts = Array.isArray(p.accounts) ? p.accounts.filter(accountOk).slice(0, 20) : [];
  if (!accounts.length || !text(p.title, 80)) return null;
  const roots = accounts.map(rootOf);
  if (roots.some((r) => CREDIT_ROOTS.includes(r)) && roots.some((r) => DEBIT_ROOTS.includes(r))) return null;
  return {
    kind: p.kind,
    title: text(p.title, 80),
    accounts,
    window: WINDOWS.includes(p.window) ? p.window : "ytd",
    months: [6, 12, 24].includes(p.months) ? p.months : 12,
    chart: p.chart === "line" ? "line" : "bar",
    payee: text(p.payee, 80).toLowerCase(),
    tag: typeof p.tag === "string" && TAG.test(p.tag) ? p.tag : "",
    limit: Number.isInteger(p.limit) && p.limit >= 1 && p.limit <= 50 ? p.limit : 15,
    width: typeof p.width === "string" && Object.hasOwn(WIDTHS, p.width) ? WIDTHS[p.width] : WIDTHS.half,
  };
}

// The pages of the spec. A spec that does not parse gives no page.
export function customSpecs() {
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

// ---- The rows ----

// The postings of one root, converted to the operating currency, with the natural sign. A posting with no price in
// that currency keeps its own currency (c) and is marked unpriced: it counts in no number. The BQL text is fixed: the
// root is one of ROOTS and the currency is the operating currency of the ledger (as in data.tsx).
const rootRows = once(async (ledger, root) => {
  if (!ROOTS.includes(root)) return [];
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT id, date, payee, narration, tags, account,
      number(convert(position, ${str(ccy)}, date)) AS n, currency(convert(position, ${str(ccy)}, date)) AS c
    WHERE account ~ '^${root}:'`);
  const sign = CREDIT_ROOTS.includes(root) ? -1 : 1;
  return rows.filter((r) => typeof r.n === "number" && isFinite(r.n)).map((r) => ({
    entry: r.id, date: String(r.date), month: String(r.date).slice(0, 7), payee: r.payee || "",
    narration: r.narration || "",
    tags: Array.isArray(r.tags) ? r.tags.map(String) : r.tags && typeof r.tags === "object" ? Object.keys(r.tags) : [],
    account: String(r.account), priced: r.c === ccy, currency: String(r.c), value: r.c === ccy ? sign * r.n : 0,
  }));
});

// The longest account of the panel that takes this account, or null.
function prefixOf(account, accounts) {
  let best = null;
  for (const a of accounts) {
    if ((account === a || account.startsWith(`${a}:`)) && (best === null || a.length > best.length)) best = a;
  }
  return best;
}

// The next part of the account below the prefix (the last part of the prefix for the account itself).
function categoryOf(account, prefix) {
  const rest = account === prefix ? "" : account.slice(prefix.length + 1);
  return rest ? rest.split(":")[0] : prefix.split(":").pop();
}

// The first and last month of a window, or null for all time.
function span(window, now) {
  if (window === "this_month") return [now, now];
  if (window === "last_month") return [addMonths(now, -1), addMonths(now, -1)];
  if (window === "ytd") return [`${now.slice(0, 4)}-01`, now];
  if (window === "last_12_months") return [addMonths(now, -11), now];
  return null;
}

function windowLabel(window, now) {
  const s = span(window, now);
  if (!s) return "all time";
  if (s[0] === s[1]) return monthName(s[0]);
  if (window === "ytd") return `Jan to ${SHORT[Number(now.slice(5, 7)) - 1]} ${now.slice(0, 4)}`;
  return `${monthName(s[0])} to ${monthName(s[1])}`;
}

const inSpan = (r, s) => !s || (r.month >= s[0] && r.month <= s[1]);

// The months that a panel counts: its window, its months (monthly_trend), or the same months of this year and last
// year (yoy_comparison).
function scope(panel, now) {
  if (panel.kind === "monthly_trend") {
    const first = addMonths(now, -(panel.months - 1));
    return (r) => r.month >= first && r.month <= now;
  }
  if (panel.kind === "yoy_comparison") {
    const year = Number(now.slice(0, 4));
    const upto = now.slice(5, 7);
    return (r) => r.month.slice(5, 7) <= upto && [year, year - 1].includes(Number(r.month.slice(0, 4)));
  }
  const s = span(panel.window, now);
  return (r) => inSpan(r, s);
}

// The words for the postings with no price (bookbot.dashboards.custom.unpriced_note says the same).
function unpricedNote(left, ccy) {
  if (!left.length) return "";
  const currencies = [...new Set(left.map((r) => r.currency))].sort();
  return `${plural(left.length, "posting", "postings")} in ${currencies.join(", ")} left out (no price in ${ccy})`;
}

// The rows that a panel counts (each with its prefix), the note on the ones with no price, and "this month" (the
// month of the newest transaction).
async function selected(ledger, panel) {
  const roots = [...new Set(panel.accounts.map(rootOf))];
  const [newest, ...lists] = await Promise.all([newestEntry(ledger), ...roots.map((r) => rootRows(ledger, r))]);
  const now = newest ? String(newest).slice(0, 7) : "";
  if (!now) return { rows: [], note: "", now };
  const inside = scope(panel, now);
  const rows = [];
  const left = [];
  for (const r of lists.flat()) {
    const prefix = prefixOf(r.account, panel.accounts);
    if (prefix === null || !inside(r)) continue;
    if (panel.payee && !(r.payee || r.narration).toLowerCase().includes(panel.payee)) continue;
    if (panel.tag && !r.tags.includes(panel.tag)) continue;
    if (r.priced) rows.push({ ...r, prefix });
    else left.push(r);
  }
  return { rows, note: unpricedNote(left, ledger.ccy), now };
}

const order = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const sum = (list) => list.reduce((s, r) => s + r.value, 0);
const NO_DATA = "No entries for this panel.";

// A chart with the note on unpriced postings under it.
function withNote(option, note) {
  if (!note) return option;
  const style = { color: MUTED, fontSize: 15, fontWeight: "normal" };
  const title = { text: note, left: "center", bottom: 0, textStyle: style };
  return { ...option, grid: { ...option.grid, bottom: 36 }, title };
}

// ---- The panels ----

function kpiTotal(panel) {
  return onePanel({
    title: panel.title, width: panel.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel);
      if (!now) return <Cards><Card label={panel.title} value="–" color={MUTED} note={NO_DATA} /></Cards>;
      const words = `${windowLabel(panel.window, now)} · ${plural(rows.length, "entry", "entries")}`;
      return (
        <Cards>
          <Card label={panel.title} value={m.full(sum(rows))} color={NEUTRAL}
              note={note ? `${words} · ${note}` : words} />
        </Cards>
      );
    },
  });
}

function monthlyTrend(panel) {
  return onePanel({
    title: panel.title, kind: "chart", height: "360px", width: panel.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel);
      if (!now) return emptyChart(NO_DATA);
      const months = monthsFrom(addMonths(now, -(panel.months - 1)), now);
      const sums = Object.fromEntries(months.map((x) => [x, 0]));
      for (const r of rows) sums[r.month] += r.value;
      const series = [{ name: "Amount", type: panel.chart, smooth: false, itemStyle: { color: PALETTE[0] },
                        data: months.map((x) => sums[x]) }];
      return withNote(monthChart({ months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short, series,
                                   legend: false }), note);
    },
  });
}

function categoryBreakdown(panel) {
  return onePanel({
    title: panel.title, kind: "chart", height: "400px", width: panel.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel);
      if (!now) return emptyChart(NO_DATA);
      const sums = new Map();
      for (const r of rows) {
        const c = categoryOf(r.account, r.prefix);
        sums.set(c, (sums.get(c) || 0) + r.value);
      }
      const items = [...sums].filter(([, v]) => Math.abs(v) >= 0.005)
        .sort((a, b) => b[1] - a[1] || order(a[0], b[0]));
      if (!items.length) {
        return emptyChart(`No entries in ${windowLabel(panel.window, now)}.` + (note ? ` ${note}.` : ""));
      }
      const shown = items.slice().reverse();
      return withNote({
        grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
        tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short,
            textStyle: { fontSize: 15 } },
        xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis }, splitLine: SPLIT_LINE },
        yAxis: { type: "category", data: shown.map(([c]) => c), axisLabel: AXIS },
        series: [{ name: "Amount", type: "bar", data: shown.map(([, v]) => v),
                   itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] } }],
      }, note);
    },
  });
}

function yoyComparison(panel) {
  return onePanel({
    title: panel.title, kind: "chart", height: "360px", width: panel.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel);
      if (!now) return emptyChart(NO_DATA);
      const year = Number(now.slice(0, 4));
      const upto = Number(now.slice(5, 7));
      const numbers = Array.from({ length: upto }, (_, i) => i + 1);
      const thisYear = numbers.map(() => 0);
      const lastYear = numbers.map(() => 0);
      for (const r of rows) {
        const k = Number(r.month.slice(5, 7));
        if (Number(r.month.slice(0, 4)) === year) thisYear[k - 1] += r.value;
        else lastYear[k - 1] += r.value;
      }
      const series = [
        { name: String(year), type: "bar", data: thisYear, itemStyle: { color: PALETTE[0] } },
        { name: String(year - 1), type: "bar", data: lastYear, itemStyle: { color: MUTED } },
      ];
      return withNote(monthChart({ months: numbers.map((k) => SHORT[k - 1]), axis: m.axis, tooltip: m.short,
                                   series }), note);
    },
  });
}

function topExpenses(panel) {
  return onePanel({
    title: panel.title, kind: "table", width: panel.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel);
      if (!now) return emptyTable(NO_DATA);
      const bySize = (a, b) => b.value - a.value || -order(a.date, b.date);
      const byName = (a, b) => order(a.account, b.account) || order(a.payee || a.narration, b.payee || b.narration);
      const top = rows.slice().sort((a, b) => bySize(a, b) || byName(a, b)).slice(0, panel.limit);
      if (!top.length) {
        return emptyTable(`No entries in ${windowLabel(panel.window, now)}.` + (note ? ` ${note}.` : ""));
      }
      // The note on unpriced postings is a last row with no date, no account and no amount: it opens nothing.
      const last = { entry: "", date: "", payee: note, narration: "", account: "", value: null };
      const shown = note ? [...top, last] : top;
      const byEntry = new Map((await transactions(ledger)).map((t) => [t.entry, t]));
      const list = top.map((r) => byEntry.get(r.entry));
      return table([
        { field: "date", headerName: "Date", minWidth: 110, phone: "plain" },
        { field: "payee", headerName: "Name", minWidth: 120, valueGetter: (v, r) => r.payee || r.narration,
          phone: "name", bank: true },
        { field: "account", headerName: "Account", minWidth: 140 },
        { field: "value", headerName: "Amount", align: "right",
          valueFormatter: (v) => (typeof v === "number" ? m.full(v) : "") },
      ], shown, { open: (r) => (r.entry ? () => openTx(list, r.id) : null) });
    },
  });
}

const MAKERS = { kpi_total: kpiTotal, monthly_trend: monthlyTrend, category_breakdown: categoryBreakdown,
                 yoy_comparison: yoyComparison, top_expenses: topExpenses };

// The dashboards of the custom pages, after the starter pages (src/pages/index.tsx). taken: the names of those. A page
// from before a starter page got its name keeps working: it gets " (custom)" after its name (free_name of
// bookbot.dashboards.custom says the same).
export function customPages(taken = []) {
  const used = new Set([...taken, ...Object.keys(MOVED)].map(slug));
  return customSpecs().map((page) => {
    let { name } = page;
    for (let n = 1; used.has(slug(name)); n++) name = `${page.name} (custom${n > 1 ? ` ${n}` : ""})`;
    used.add(slug(name));
    return { name, panels: page.panels.map((p) => MAKERS[p.kind](p)) };
  });
}
