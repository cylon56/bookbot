// The starter dashboards of bookbot, for fava-dashboards 2.x (one file: fava-dashboards reads no other).
// bookbot init wrote this file. It is yours: edit it, or edit the sources and build again (see
// docs/dashboards.md of bookbot). Built from src/pages/index.tsx of bookbot and the files it imports.
// While nobody edits it, `bookbot fava --household` replaces it with the pages of a newer bookbot. The
// next line tells that: the version, and a hash of all that follows it.
// bookbot-dashboards 0.6.1 sha256:43d87962152f8cc7bd0946d8b199886063c0c20d6bc3c4eaf2654b49d2d4b3d7
// src/pages/index.tsx
import { defineConfig } from "fava-dashboards";

// src/kit/theme.tsx
var DARK = typeof window !== "undefined" && !!window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
var GOOD = DARK ? "#4cbb6c" : "#1f8a3b";
var BAD = DARK ? "#ef6b5e" : "#c8372d";
var ATTENTION = DARK ? "#e0a43a" : "#b86e00";
var NEUTRAL = DARK ? "#5ea8e6" : "#2f6fb0";
var MUTED = DARK ? "#9a9ba3" : "#6b6c72";
var INK = DARK ? "#e8e8ea" : "#1d1e22";
var BORDER = DARK ? "#45464d" : "#e2e3e7";
var SOFT = DARK ? "rgba(255,255,255,0.04)" : "#f7f8fa";
var PALETTE = [
  "#4e79a7",
  "#f28e2b",
  "#59a14f",
  "#e15759",
  "#76b7b2",
  "#edc948",
  "#b07aa1",
  "#ff9da7",
  "#9c755f",
  "#bab0ac"
];
function signColor(value, { goodWhen = "up" } = {}) {
  if (value == null || !isFinite(value) || Math.abs(value) < 5e-3) return MUTED;
  return value > 0 === (goodWhen === "up") ? GOOD : BAD;
}
var AXIS = { color: MUTED };
var SPLIT_LINE = { lineStyle: { color: BORDER } };

// src/kit/format.tsx
var esc = (t) => String(t ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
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
    signed: (v) => Math.abs(clean(v)) < 0.5 ? short(0) : `${v > 0 ? "+" : "\u2212"}${short(Math.abs(v))}`
  };
}
var pct = (v) => v == null || !isFinite(v) ? "" : `${Math.round(v * 100)}%`;
var noRoot = (account) => String(account).split(":").slice(1).join(":") || String(account);
var plural = (n, word, many = `${word}s`) => `${n} ${n === 1 ? word : many}`;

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

// src/kit/panel.tsx
import React from "react";
function card({ label, value, note: note2 = "", color = INK, href = "" }) {
  const box = `<div style="flex:1;min-width:150px;padding:12px 16px;border:1px solid ${BORDER};border-radius:8px;background:${SOFT}">
    <div style="font-size:12px;color:${MUTED};text-transform:uppercase;letter-spacing:.05em;white-space:nowrap">${esc(label)}${href ? " \u203A" : ""}</div>
    <div style="font-size:26px;font-weight:600;color:${color};margin-top:4px;line-height:1.2">${esc(value)}</div>
    <div style="font-size:12px;color:${MUTED};margin-top:2px;line-height:1.35">${note2}</div>
  </div>`;
  return href ? `<a href="${esc(href)}" style="flex:1;min-width:150px;display:flex;text-decoration:none;color:inherit">${box}</a>` : box;
}
var cardRow = (...cards7) => `<div style="display:flex;gap:12px;flex-wrap:wrap">${cards7.join("")}</div>`;
function empty(message = "No entries yet.") {
  return `<div style="padding:16px 4px;color:${MUTED};font-size:14px">${esc(message)}</div>`;
}
function emptyChart(message = "No entries yet.") {
  return { title: { text: message, left: "center", top: "middle", textStyle: { color: MUTED, fontSize: 14, fontWeight: "normal" } } };
}
var note = (html) => `<div style="font-size:12px;color:${MUTED};margin-top:8px">${html}</div>`;
var table = (columns, rows, extra = {}) => ({
  columns,
  rows: rows.map((r, i) => ({ ...r, id: i })),
  density: "compact",
  hideFooter: true,
  autoHeight: true,
  disableColumnMenu: true,
  ...extra
});
var emptyTable = (message = "No entries yet.") => table(
  [{ field: "text", headerName: "", flex: 1, sortable: false, renderCell: wrapped }],
  [{ text: message }],
  { columnHeaderHeight: 0, getRowHeight: () => "auto" }
);
var wrapped = (p) => React.createElement("div", { style: { whiteSpace: "normal", padding: "8px 0", color: MUTED } }, p.value);
function monthChart({ months, labels, series, axis, tooltip, legend = true, extra = {} }) {
  return {
    grid: { left: 8, right: 16, top: legend ? 36 : 12, bottom: 8, containLabel: true },
    legend: legend ? { type: "scroll", top: 0, textStyle: AXIS } : void 0,
    tooltip: { trigger: "axis", valueFormatter: tooltip },
    xAxis: { type: "category", data: labels || months, axisLabel: AXIS, axisLine: { lineStyle: { color: BORDER } } },
    yAxis: { type: "value", axisLabel: { ...AXIS, formatter: axis }, splitLine: SPLIT_LINE },
    series,
    ...extra
  };
}

// src/kit/link.tsx
import React2 from "react";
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
var accountUrl = (ledger, account) => keep(ledger, `${base()}/account/${account}/`);
var journalUrl = (ledger, filter) => keep(ledger, `${base()}/journal/?filter=${encodeURIComponent(filter)}`);
var dashboardUrl = (ledger, name) => keep(ledger, `${base()}/extension/FavaDashboards/?dashboard=${name.replace(/[^a-zA-Z0-9]/g, "-").replace(/-{2,}/g, "_").toLowerCase()}`);
var entryUrl = (id) => `${base()}/journal/#context-${id}`;
function linkCell(href) {
  return (p) => {
    const h = href(p.row);
    const text2 = p.formattedValue ?? p.value;
    return h ? React2.createElement("a", { href: h }, text2) : text2;
  };
}
var entryCell = () => linkCell((r) => r.entry ? entryUrl(r.entry) : "");
function colorCell(color) {
  return (p) => React2.createElement("span", { style: { color: color(p.row, p.value) || "inherit" } }, p.formattedValue ?? p.value);
}

// src/pages/data.tsx
var ASSETS = "Assets";
var LIABILITIES = "Liabilities";
var INCOME = "Income";
var EXPENSES = "Expenses";
var NOT_SPENDING = "^Expenses:Taxes(:|$)";
var WAITING_FLAG = "!";
var UNCATEGORIZED = "^(Expenses|Income):Uncategorized(:|$)";
var TOP_CATEGORIES = 8;
var notSpending = new RegExp(NOT_SPENDING);
var isSpending = (account) => account.startsWith(`${EXPENSES}:`) && !notSpending.test(account);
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
  for (const list2 of out.values()) list2.sort((a, b) => a[0] < b[0] ? -1 : 1);
  return out;
});
function priceAt(prices, currency, month) {
  const list2 = prices.get(currency);
  if (!list2) return null;
  let found = null;
  for (const [m, p] of list2) {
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
function monthTotals(rows, months) {
  const out = Object.fromEntries(months.map((m) => [m, { income: 0, expenses: 0, spending: 0 }]));
  for (const r of rows) {
    const t = out[r.month];
    if (!t) continue;
    if (r.account.startsWith(`${INCOME}:`)) t.income -= r.value;
    else {
      t.expenses += r.value;
      if (isSpending(r.account)) t.spending += r.value;
    }
  }
  return out;
}
function spendingByCategory(rows, months) {
  const keep2 = new Set(months);
  const sums = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!keep2.has(r.month) || !isSpending(r.account)) continue;
    const c = category(r.account);
    sums.set(c, (sums.get(c) || 0) + r.value);
  }
  return [...sums].map(([category2, value]) => ({ category: category2, value })).sort((a, b) => b.value - a.value);
}
var largestExpenses = once(async (ledger, month, limit) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT id, date, payee, narration, account,
      number(convert(position, ${str(ccy)}, date)) AS amount
    WHERE account ~ '^${EXPENSES}:' AND NOT account ~ ${str(NOT_SPENDING)}
      AND currency(convert(position, ${str(ccy)}, date)) = ${str(ccy)}
      AND date >= ${month}-01 AND date <= ${monthEnd(month)}
    ORDER BY amount DESC LIMIT ${Number(limit)}`);
  return rows.map(({ id, ...r }) => ({ ...r, entry: id, payee: r.payee || "", narration: r.narration || "" }));
});
var waitingLines = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT id, date, flag, payee, narration, account,
      number(convert(position, ${str(ccy)}, date)) AS n, currency(convert(position, ${str(ccy)}, date)) AS c
    WHERE flag = ${str(WAITING_FLAG)} OR id IN (SELECT id WHERE account ~ ${str(UNCATEGORIZED)})
    ORDER BY date DESC`);
  const byId = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!byId.has(r.id)) {
      byId.set(r.id, {
        entry: r.id,
        date: r.date,
        flag: r.flag,
        payee: r.payee || "",
        narration: r.narration || "",
        postings: []
      });
    }
    byId.get(r.id).postings.push(r);
  }
  const isFlow = (a) => a.startsWith(`${INCOME}:`) || a.startsWith(`${EXPENSES}:`);
  return [...byId.values()].map((e) => {
    const flows = e.postings.filter((p) => isFlow(p.account));
    const sides = e.postings.filter((p) => !isFlow(p.account));
    const inCcy = (list2) => list2.filter((p) => p.c === ccy).reduce((s, p) => s + p.n, 0);
    return {
      entry: e.entry,
      date: e.date,
      flag: e.flag,
      payee: e.payee,
      narration: e.narration,
      accounts: [...new Set(sides.map((p) => p.account))].join(", "),
      categories: [...new Set(flows.map((p) => p.account))].join(", "),
      amount: flows.length ? -inCcy(flows) : inCcy(sides)
    };
  });
});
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
var cards = {
  title: "At a glance",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const [nw, rows, waiting, newest] = await Promise.all([balanceMonths(ledger), flowRows(ledger), waitingLines(ledger), newestEntry(ledger)]);
    if (!newest) return empty(NOTHING_YET);
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const window12 = [...before.slice(-11), now];
    const totals = monthTotals(rows, [...before, now]);
    const sum3 = (months, key) => months.reduce((s, x) => s + totals[x][key], 0);
    const net = nw.net.length ? nw.net[nw.net.length - 1] : 0;
    const back = nw.net.length > 12 ? nw.net.length - 13 : 0;
    const change = net - (nw.net[back] ?? 0);
    const since = nw.months.length > 12 ? "in 12 months" : `since ${monthName(nw.months[0] || now)}`;
    const unpriced = nw.missing.length ? `<br><span style="color:${MUTED}">Not counted: ${esc(nw.missing.join(", "))}</span>` : "";
    const netCard = card({
      label: "Net worth",
      value: m.short(net),
      color: INK,
      href: dashboardUrl(ledger, "Net worth"),
      note: (nw.months.length < 2 ? nw.months.length ? `First month: ${monthName(nw.months[0])}` : "No balances yet" : `<span style="color:${signColor(change)}">${m.signed(change)}</span> ${since}`) + unpriced
    });
    const spent = totals[now].spending;
    const avg = before.length ? sum3(before, "spending") / before.length : null;
    const diff = avg == null ? null : spent - avg;
    const spendCard = card({
      label: `Spent in ${monthShort(now)}`,
      value: m.short(spent),
      color: NEUTRAL,
      href: dashboardUrl(ledger, "Spending"),
      note: avg == null ? "No earlier month yet" : `<span style="color:${signColor(diff, { goodWhen: "down" })}">${diff >= 0 ? "\u25B2" : "\u25BC"} ${m.short(Math.abs(diff))}</span> vs ${m.short(avg)} avg.`
    });
    const income = totals[now].income;
    const incomeAvg = before.length ? sum3(before, "income") / before.length : null;
    const incomeCard = card({
      label: `Income in ${monthShort(now)}`,
      value: m.short(income),
      color: income > 0 ? GOOD : INK,
      href: dashboardUrl(ledger, "Income and expenses"),
      note: incomeAvg == null ? "No earlier month yet" : `${m.short(incomeAvg)} average`
    });
    const in12 = sum3(window12, "income");
    const out12 = sum3(window12, "expenses");
    const rate = in12 > 0 ? (in12 - out12) / in12 : null;
    const rateCard = card({
      label: "Savings rate",
      value: rate == null ? "\u2013" : pct(rate),
      color: rate == null ? MUTED : signColor(rate),
      href: dashboardUrl(ledger, "Income and expenses"),
      note: rate == null ? "No income yet" : `${m.short(in12 - out12)} in ${plural(window12.filter((x) => x >= first).length, "month")}`
    });
    const waitCard = card({
      label: "To decide",
      value: String(waiting.length),
      color: waiting.length ? ATTENTION : GOOD,
      href: dashboardUrl(ledger, "Review"),
      note: waiting.length ? `${plural(waiting.length, "line")} wait for a category` : "Nothing waits"
    });
    const age = daysSince(newest);
    const newestCard = card({
      label: "Newest entry",
      value: dateName(newest),
      color: INK,
      note: `<span style="color:${age > 14 ? ATTENTION : MUTED}">${age <= 0 ? "today" : `${plural(age, "day")} ago`}</span>`
    });
    return cardRow(netCard, spendCard, incomeCard, rateCard, waitCard, newestCard);
  }
};
var netWorth = {
  title: "Net worth by month",
  kind: "echarts",
  width: "50%",
  height: "300px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    if (!nw.months.length) return emptyChart("No balances yet.");
    const from = Math.max(0, nw.months.length - 24);
    const months = nw.months.slice(from);
    return monthChart({
      months,
      labels: months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      legend: false,
      extra: { yAxis: { type: "value", scale: true, axisLabel: { color: MUTED, formatter: m.axis }, splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } } } },
      series: [{
        name: "Net worth",
        type: "line",
        data: nw.net.slice(from),
        smooth: true,
        symbol: months.length < 3 ? "circle" : "none",
        symbolSize: 8,
        lineStyle: { width: 3, color: NEUTRAL },
        itemStyle: { color: NEUTRAL },
        areaStyle: { color: NEUTRAL, opacity: 0.12 }
      }]
    });
  }
};
var inOut = {
  title: "Income and expenses, last 12 months",
  kind: "echarts",
  width: "50%",
  height: "300px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("No income or expenses yet.");
    const now = thisMonth(ledger);
    const first = rows.map((r) => r.month).sort()[0];
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= first);
    const t = monthTotals(rows, months);
    return monthChart({
      months,
      labels: months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        { name: "Income", type: "bar", data: months.map((x) => t[x].income), itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] } },
        { name: "Expenses", type: "bar", data: months.map((x) => t[x].expenses), itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] } }
      ]
    });
  }
};
var byCategory = {
  title: "Spending this month by category",
  kind: "echarts",
  width: "50%",
  height: "340px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const current = new Map(spendingByCategory(rows, [now]).map((c) => [c.category, c.value]));
    const avg = new Map(spendingByCategory(rows, before).map((c) => [c.category, before.length ? c.value / before.length : 0]));
    const cats = [.../* @__PURE__ */ new Set([...current.keys(), ...avg.keys()])].map((category2) => ({ category: category2, value: current.get(category2) || 0, size: Math.max(current.get(category2) || 0, avg.get(category2) || 0) })).filter((c) => c.size > 0.5).sort((a, b) => b.size - a.size);
    if (!cats.length) return emptyChart(`No spending in ${monthName(now)}.`);
    const shown = cats.slice(0, 8).reverse();
    return {
      grid: { left: 8, right: 24, top: 28, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: MUTED } },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short },
      xAxis: {
        type: "value",
        axisLabel: { color: MUTED, formatter: m.axis, hideOverlap: true },
        splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } }
      },
      yAxis: { type: "category", data: shown.map((c) => c.category), axisLabel: { color: MUTED } },
      series: [
        { name: monthName(now), type: "bar", data: shown.map((c) => c.value), itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] }, barGap: "10%" },
        { name: "12-month average", type: "bar", data: shown.map((c) => avg.get(c.category) || 0), itemStyle: { color: MUTED, opacity: 0.45, borderRadius: [0, 3, 3, 0] } }
      ]
    };
  }
};
var largest = {
  title: "Largest expenses this month",
  kind: "table",
  height: "auto",
  width: "50%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 8);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return table([
      { field: "date", headerName: "Date", width: 100, renderCell: entryCell() },
      { field: "payee", headerName: "Payee", flex: 1, minWidth: 120, valueGetter: (v, r) => r.payee || r.narration },
      { field: "account", headerName: "Category", flex: 1, minWidth: 140, valueFormatter: (v) => String(v).split(":").slice(1).join(":") },
      { field: "amount", headerName: "Amount", width: 110, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(v) }
    ], rows);
  }
};
var overview_default = {
  name: "Overview",
  panels: [cards, netWorth, inOut, byCategory, largest]
};

// src/pages/net-worth.tsx
var cards2 = {
  title: "Net worth today",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    const n = nw.months.length;
    const last = (list2) => n ? list2[n - 1] : 0;
    const back = n > 12 ? n - 13 : 0;
    const change = last(nw.net) - (nw.net[back] ?? 0);
    const since = n > 12 ? "in 12 months" : n > 1 ? `since ${monthName(nw.months[0])}` : n ? `First month: ${monthName(nw.months[0])}` : "No balances yet";
    const missing = nw.missing.length ? note(`Not counted: ${nw.missing.map(esc).join(", ")}. These have no price in ${esc(ledger.ccy)} (add a price entry to count them).`) : "";
    return cardRow(
      card({ label: "Net worth", value: m.short(last(nw.net)), color: INK, note: `Assets less liabilities, ${n ? monthName(nw.months[n - 1]) : "today"}` }),
      card({ label: "Assets", value: m.short(last(nw.assets)), color: GOOD, note: "Cash, investments, things you own" }),
      card({ label: "Liabilities", value: m.short(-last(nw.liabilities)), color: BAD, note: "Cards and loans: what you owe" }),
      card({ label: "Change", value: m.signed(change), color: signColor(change), note: since })
    ) + missing;
  }
};
var chart = {
  title: "Assets, liabilities and net worth by month",
  kind: "echarts",
  width: "100%",
  height: "380px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    if (!nw.months.length) return emptyChart("No balances yet.");
    return monthChart({
      months: nw.months,
      labels: nw.months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        { name: "Assets", type: "bar", stack: "balance", data: nw.assets, itemStyle: { color: GOOD, opacity: 0.75 } },
        { name: "Liabilities", type: "bar", stack: "balance", data: nw.liabilities, itemStyle: { color: BAD, opacity: 0.75 } },
        { name: "Net worth", type: "line", data: nw.net, smooth: true, symbol: "circle", symbolSize: 5, lineStyle: { width: 3, color: NEUTRAL }, itemStyle: { color: NEUTRAL } }
      ]
    });
  }
};
var accounts = {
  title: "Accounts now and 12 months ago",
  kind: "table",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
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
      { field: "account", headerName: "Account", flex: 2, minWidth: 220, renderCell: linkCell((r) => accountUrl(ledger, r.account)) },
      { field: "now", headerName: monthName(now), flex: 1, minWidth: 120, align: "right", headerAlign: "right", valueFormatter: signed },
      { field: "then", headerName: monthName(then), flex: 1, minWidth: 120, align: "right", headerAlign: "right", valueFormatter: signed },
      {
        field: "change",
        headerName: "Change",
        flex: 1,
        minWidth: 110,
        align: "right",
        headerAlign: "right",
        valueGetter: (v, r) => r.now - r.then,
        valueFormatter: (v) => Math.abs(v) < 5e-3 ? "\u2013" : m.signed(v),
        renderCell: colorCell((r, v) => signColor(v))
      },
      {
        field: "missing",
        headerName: "Not counted",
        flex: 1,
        minWidth: 110,
        valueFormatter: (v) => v || "",
        renderCell: colorCell(() => MUTED)
      }
    ], rows);
  }
};
var net_worth_default = {
  name: "Net worth",
  panels: [cards2, chart, accounts]
};

// src/pages/spending.tsx
var firstMonth = (rows, now) => rows.length ? rows.map((r) => r.month).sort()[0] : now;
var cards3 = {
  title: "Spending at a glance",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const [rows, newest] = await Promise.all([flowRows(ledger), newestEntry(ledger)]);
    if (!newest) return empty(NOTHING_YET);
    const now = thisMonth(ledger);
    const first = firstMonth(rows, now);
    const before = monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((x) => x >= first);
    const year = now.slice(0, 4);
    const ytd = monthsFrom(`${year}-01`, now).filter((x) => x >= first);
    const lastYtd = monthsFrom(`${Number(year) - 1}-01`, addMonths(now, -12)).filter((x) => x >= first);
    const t = monthTotals(rows, [.../* @__PURE__ */ new Set([...before, ...ytd, ...lastYtd, now])]);
    const sum3 = (months) => months.reduce((s, x) => s + t[x].spending, 0);
    const avg = before.length ? sum3(before) / before.length : null;
    const diff = lastYtd.length ? sum3(ytd) - sum3(lastYtd) : null;
    return cardRow(
      card({ label: `Spent in ${monthShort(now)}`, value: m.short(t[now].spending), color: NEUTRAL, note: monthName(now) }),
      card({ label: "Monthly average", value: avg == null ? "\u2013" : m.short(avg), color: NEUTRAL, note: avg == null ? "No earlier month yet" : `The ${before.length} months before ${monthShort(now)}` }),
      card({ label: `${year} so far`, value: m.short(sum3(ytd)), color: NEUTRAL, note: `Jan to ${monthShort(now)}` }),
      card({
        label: "Against last year",
        value: diff == null ? "\u2013" : m.signed(diff),
        color: signColor(diff, { goodWhen: "down" }),
        note: diff == null ? "No data for last year" : `Same months of ${Number(year) - 1}: ${m.short(sum3(lastYtd))}`
      })
    );
  }
};
var byMonth = {
  title: "Spending by category, last 12 months",
  kind: "echarts",
  width: "100%",
  height: "400px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= firstMonth(rows, now));
    const cats = spendingByCategory(rows, months).filter((c) => c.value > 0);
    if (!cats.length) return emptyChart("No spending yet.");
    const top = cats.slice(0, TOP_CATEGORIES).map((c) => c.category);
    const names = cats.length > top.length ? [...top, "Other"] : top;
    const series = names.map((name, i) => ({
      name,
      type: "bar",
      stack: "spending",
      emphasis: { focus: "series" },
      itemStyle: { color: name === "Other" ? MUTED : PALETTE[i % PALETTE.length] },
      data: months.map((month) => {
        const c = spendingByCategory(rows, [month]);
        return c.filter((x) => name === "Other" ? !top.includes(x.category) : x.category === name).reduce((s, x) => s + x.value, 0);
      })
    }));
    return monthChart({ months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short, series });
  }
};
var yearVsYear = {
  title: "Top categories: this year against last year",
  kind: "echarts",
  width: "50%",
  height: "560px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const year = Number(now.slice(0, 4));
    const ytd = monthsFrom(`${year}-01`, now);
    const lastYtd = monthsFrom(`${year - 1}-01`, addMonths(now, -12));
    const thisYear = spendingByCategory(rows, ytd).filter((c) => c.value > 0);
    if (!thisYear.length) return emptyChart(`No spending in ${year} yet.`);
    const last = new Map(spendingByCategory(rows, lastYtd).map((c) => [c.category, c.value]));
    const shown = thisYear.slice(0, TOP_CATEGORIES).reverse();
    const span2 = now.endsWith("-12") ? "" : ` (Jan to ${monthShort(now).slice(0, 3)})`;
    return {
      grid: { left: 8, right: 24, top: 28, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: MUTED } },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short },
      xAxis: {
        type: "value",
        axisLabel: { color: MUTED, formatter: m.axis, hideOverlap: true },
        splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } }
      },
      yAxis: { type: "category", data: shown.map((c) => c.category), axisLabel: { color: MUTED } },
      series: [
        { name: `${year}${span2}`, type: "bar", data: shown.map((c) => c.value), itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] } },
        { name: `${year - 1}${span2}`, type: "bar", data: shown.map((c) => last.get(c.category) || 0), itemStyle: { color: MUTED, opacity: 0.45, borderRadius: [0, 3, 3, 0] } }
      ]
    };
  }
};
var largest2 = {
  title: "The largest expenses of the month",
  kind: "table",
  height: "auto",
  width: "50%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 12);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return table([
      { field: "date", headerName: "Date", width: 100, renderCell: entryCell() },
      { field: "payee", headerName: "Payee", flex: 1, minWidth: 120, valueGetter: (v, r) => r.payee || r.narration },
      { field: "account", headerName: "Category", flex: 1, minWidth: 140, valueFormatter: (v) => String(v).split(":").slice(1).join(":") },
      { field: "amount", headerName: "Amount", width: 110, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(v) }
    ], rows);
  }
};
var spending_default = {
  name: "Spending",
  panels: [cards3, byMonth, yearVsYear, largest2]
};

// src/pages/income-and-expenses.tsx
function recentMonths(ledger, rows, count) {
  const now = thisMonth(ledger);
  const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
  return monthsFrom(addMonths(now, -(count - 1)), now).filter((x) => x >= first);
}
var cards4 = {
  title: "The last 12 months",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12);
    const t = monthTotals(rows, months);
    const income = months.reduce((s, x) => s + t[x].income, 0);
    const expenses = months.reduce((s, x) => s + t[x].expenses, 0);
    const saved = income - expenses;
    const span2 = months.length ? `${monthShort(months[0])} to ${monthShort(months[months.length - 1])}` : "No months yet";
    return cardRow(
      card({ label: "Income", value: m.short(income), color: GOOD, note: span2 }),
      card({ label: "Expenses", value: m.short(expenses), color: BAD, note: "Taxes included" }),
      card({ label: "Saved", value: m.short(saved), color: signColor(saved), note: `${plural(months.length, "month")}` }),
      card({ label: "Savings rate", value: income > 0 ? pct(saved / income) : "\u2013", color: income > 0 ? signColor(saved) : MUTED, note: "Saved as a share of income" })
    );
  }
};
var chart2 = {
  title: "Income, expenses and savings rate by month",
  kind: "echarts",
  width: "100%",
  height: "380px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("No income or expenses yet.");
    const months = recentMonths(ledger, rows, 24);
    const t = monthTotals(rows, months);
    const rate = months.map((x) => t[x].income > 0 ? Math.round(1e3 * (t[x].income - t[x].expenses) / t[x].income) / 10 : null);
    return {
      grid: { left: 8, right: 8, top: 36, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: MUTED } },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      xAxis: { type: "category", data: months.map(monthShort), axisLabel: { color: MUTED } },
      yAxis: [
        { type: "value", axisLabel: { color: MUTED, formatter: m.axis }, splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } } },
        { type: "value", axisLabel: { color: MUTED, formatter: "{value}%" }, splitLine: { show: false } }
      ],
      series: [
        { name: "Income", type: "bar", data: months.map((x) => t[x].income), itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] }, tooltip: { valueFormatter: m.short } },
        { name: "Expenses", type: "bar", data: months.map((x) => t[x].expenses), itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] }, tooltip: { valueFormatter: m.short } },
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
};
var sources = {
  title: "Income by source, last 12 months",
  kind: "echarts",
  width: "50%",
  height: "590px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = new Set(recentMonths(ledger, rows, 12));
    const sums = /* @__PURE__ */ new Map();
    for (const r of rows) {
      if (months.has(r.month) && r.account.startsWith(`${INCOME}:`)) sums.set(r.account, (sums.get(r.account) || 0) - r.value);
    }
    const list2 = [...sums].map(([account, value]) => ({ account, value })).filter((x) => x.value > 0.5).sort((a, b) => b.value - a.value);
    if (!list2.length) return emptyChart("No income in the last 12 months.");
    const top = list2.slice(0, 7);
    const rest = list2.slice(7).reduce((s, x) => s + x.value, 0);
    const data = [
      ...top.map((x, i) => ({ name: noRoot(x.account), value: x.value, itemStyle: { color: PALETTE[i % PALETTE.length] } })),
      ...rest > 0 ? [{ name: "Other", value: rest, itemStyle: { color: MUTED } }] : []
    ];
    return {
      tooltip: { trigger: "item", valueFormatter: m.short },
      legend: { type: "scroll", orient: "vertical", right: 0, top: "middle", textStyle: { color: MUTED }, width: "45%" },
      series: [{ type: "pie", radius: ["45%", "75%"], center: ["28%", "50%"], label: { show: false }, data }]
    };
  }
};
var byMonth2 = {
  title: "Month by month",
  kind: "table",
  height: "auto",
  width: "50%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12).reverse();
    if (!rows.length || !months.length) return emptyTable("No income or expenses yet.");
    const t = monthTotals(rows, months);
    const color = colorCell((r, v) => signColor(v));
    return table([
      { field: "month", headerName: "Month", flex: 1, minWidth: 90, valueFormatter: (v) => monthName(v) },
      { field: "income", headerName: "Income", flex: 1, minWidth: 90, align: "right", headerAlign: "right", valueFormatter: (v) => m.short(v) },
      { field: "expenses", headerName: "Expenses", flex: 1, minWidth: 90, align: "right", headerAlign: "right", valueFormatter: (v) => m.short(v) },
      { field: "saved", headerName: "Saved", flex: 1, minWidth: 90, align: "right", headerAlign: "right", valueFormatter: (v) => m.short(v), renderCell: color },
      { field: "rate", headerName: "Rate", width: 70, align: "right", headerAlign: "right", valueFormatter: (v) => v == null ? "\u2013" : pct(v), renderCell: color }
    ], months.map((x) => {
      const { income, expenses } = t[x];
      return { month: x, income, expenses, saved: income - expenses, rate: income > 0 ? (income - expenses) / income : null };
    }));
  }
};
var income_and_expenses_default = {
  name: "Income and expenses",
  panels: [cards4, chart2, sources, byMonth2]
};

// src/pages/cash-and-cards.tsx
async function cashAndCards(ledger) {
  const all = (await accountBalances(ledger)).filter((a) => cashLike(a, ledger.ccy) && Math.abs(a.value) >= 5e-3);
  return {
    cash: all.filter((a) => a.account.startsWith(`${ASSETS}:`)).sort((a, b) => b.value - a.value),
    cards: all.filter((a) => a.account.startsWith(`${LIABILITIES}:`)).sort((a, b) => a.value - b.value)
  };
}
var sum = (list2) => list2.reduce((s, a) => s + a.value, 0);
var cards5 = {
  title: "Cash and cards today",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const { cash, cards: owed } = await cashAndCards(ledger);
    const left = sum(cash) + sum(owed);
    return cardRow(
      card({ label: "Cash", value: m.short(sum(cash)), color: GOOD, note: `${cash.length} account${cash.length === 1 ? "" : "s"} in ${ledger.ccy}` }),
      card({ label: "Owed on cards and loans", value: m.short(-sum(owed)), color: owed.length ? BAD : MUTED, note: `${owed.length} account${owed.length === 1 ? "" : "s"}` }),
      card({ label: "Cash less what you owe", value: m.short(left), color: signColor(left), note: "What is left if you paid all of it today" })
    );
  }
};
function accountTable(ledger, list2, sign, header, none) {
  const m = money(ledger.ccy);
  if (!list2.length) return emptyTable(none);
  return table([
    { field: "account", headerName: "Account", flex: 2, minWidth: 200, renderCell: linkCell((r) => accountUrl(ledger, r.account)) },
    { field: "value", headerName: header, flex: 1, minWidth: 110, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(sign * v) },
    {
      field: "last",
      headerName: "Last entry",
      flex: 1,
      minWidth: 120,
      valueFormatter: (v) => v ? dateName(v) : "",
      renderCell: colorCell((r) => r.last && dayDiff(r.last, ledger.dateLast) > 45 ? ATTENTION : "")
    }
  ], list2.map((a) => ({ account: a.account, value: a.value, last: a.last })));
}
var cashTable = {
  title: "Cash accounts",
  kind: "table",
  height: "auto",
  width: "50%",
  spec: async ({ ledger }) => accountTable(ledger, (await cashAndCards(ledger)).cash, 1, "Balance", `No ${ledger.ccy} account with a balance yet.`)
};
var cardTable = {
  title: "Cards and loans",
  kind: "table",
  height: "auto",
  width: "50%",
  spec: async ({ ledger }) => accountTable(ledger, (await cashAndCards(ledger)).cards, -1, "Owed", "Nothing owed.")
};
var trend = {
  title: "Cash and what you owe, last 12 months",
  kind: "echarts",
  width: "100%",
  height: "320px",
  spec: async ({ ledger }) => {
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
};
var cash_and_cards_default = {
  name: "Cash and cards",
  panels: [cards5, cashTable, cardTable, trend]
};

// src/pages/review.tsx
var LIMIT = 200;
var cards6 = {
  title: "Waiting for a decision",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const [lines, totals] = await Promise.all([waitingLines(ledger), uncategorizedTotals(ledger)]);
    const flagged = lines.filter((l) => l.flag === WAITING_FLAG).length;
    const oldest = lines.length ? lines[lines.length - 1].date : "";
    const totalCards = totals.filter((t) => Math.abs(t.value) >= 5e-3).map((t) => card({
      label: t.value > 0 ? "Not sorted: money out" : "Not sorted: money in",
      value: m.short(Math.abs(t.value)),
      color: ATTENTION,
      href: accountUrl(ledger, t.account),
      note: `${t.value > 0 ? "Spent" : "Received"}, not yet put in a category`
    }));
    return cardRow(
      card({
        label: "Lines to decide",
        value: String(lines.length),
        color: lines.length ? ATTENTION : GOOD,
        note: lines.length ? `${plural(flagged, "line")} marked ${esc(WAITING_FLAG)} (waiting)` : "Nothing waits. All lines have a category.",
        href: lines.length ? journalUrl(ledger, `flag:"${WAITING_FLAG}"`) : ""
      }),
      card({
        label: "Oldest waiting line",
        value: oldest ? dateName(oldest) : "\u2013",
        color: oldest ? ATTENTION : MUTED,
        note: oldest ? "The line that has waited longest" : "None"
      }),
      ...totalCards
    );
  }
};
var list = {
  title: "The waiting lines",
  kind: "table",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const lines = await waitingLines(ledger);
    if (!lines.length) {
      return emptyTable("Nothing waits. A line shows up here when bookbot does not know its category.");
    }
    const color = colorCell((r, v) => v < 0 ? "" : GOOD);
    return table([
      { field: "date", headerName: "Date", width: 110, renderCell: entryCell() },
      { field: "flag", headerName: "Flag", width: 60 },
      { field: "payee", headerName: "Payee", flex: 1, minWidth: 140, valueGetter: (v, r) => r.payee || r.narration },
      { field: "narration", headerName: "Narration", flex: 1, minWidth: 140, valueGetter: (v, r) => r.payee ? r.narration : "" },
      { field: "accounts", headerName: "Account", flex: 1, minWidth: 160 },
      {
        field: "categories",
        headerName: "Category now",
        flex: 1,
        minWidth: 160,
        valueFormatter: (v) => v || "\u2013",
        renderCell: colorCell((r, v) => /Uncategorized/.test(v) || !v ? ATTENTION : "")
      },
      { field: "amount", headerName: "Amount", width: 120, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(v), renderCell: color }
    ], lines.slice(0, LIMIT), { getRowHeight: () => "auto" });
  }
};
var help = {
  title: "How to decide a line",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async () => `<div style="font-size:14px;line-height:1.6;color:${MUTED}">
    The easy way: ask Claude to go through the waiting lines with you. It asks before it changes anything.
    By hand: click the date of a line to open it in Fava. Set its category, and change the mark <code>!</code>
    (waiting) to <code>*</code> (decided). A rule in <code>rules/categorize.yaml</code> can decide the next lines of
    the same kind.
  </div>`
};
var review_default = {
  name: "Review",
  panels: [cards6, list, help]
};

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
function unpricedNote(left, ccy) {
  if (!left.length) return "";
  const currencies = [...new Set(left.map((r) => r.currency))].sort();
  return `${plural(left.length, "posting", "postings")} in ${currencies.join(", ")} left out (no price in ${ccy})`;
}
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
var order = (a, b) => a < b ? -1 : a > b ? 1 : 0;
var sum2 = (list2) => list2.reduce((s, r) => s + r.value, 0);
var NO_DATA = "No entries for this panel.";
function withNote(option, note2) {
  if (!note2) return option;
  const style = { color: MUTED, fontSize: 12, fontWeight: "normal" };
  const title = { text: note2, left: "center", bottom: 0, textStyle: style };
  return { ...option, grid: { ...option.grid, bottom: 32 }, title };
}
function kpiTotal(panel) {
  return {
    title: panel.title,
    kind: "html",
    height: "auto",
    width: panel.width,
    spec: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note: note2, now } = await selected(ledger, panel);
      if (!now) return cardRow(card({ label: panel.title, value: "\u2013", color: MUTED, note: esc(NO_DATA) }));
      const words = `${windowLabel(panel.window, now)} \xB7 ${plural(rows.length, "entry", "entries")}`;
      return cardRow(card({
        label: panel.title,
        value: m.full(sum2(rows)),
        color: NEUTRAL,
        note: esc(note2 ? `${words} \xB7 ${note2}` : words)
      }));
    }
  };
}
function monthlyTrend(panel) {
  return {
    title: panel.title,
    kind: "echarts",
    height: "360px",
    width: panel.width,
    spec: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note: note2, now } = await selected(ledger, panel);
      if (!now) return emptyChart(NO_DATA);
      const months = monthsFrom(addMonths(now, -(panel.months - 1)), now);
      const sums = Object.fromEntries(months.map((x) => [x, 0]));
      for (const r of rows) sums[r.month] += r.value;
      const series = [{
        name: "Amount",
        type: panel.chart,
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
      }), note2);
    }
  };
}
function categoryBreakdown(panel) {
  return {
    title: panel.title,
    kind: "echarts",
    height: "400px",
    width: panel.width,
    spec: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note: note2, now } = await selected(ledger, panel);
      if (!now) return emptyChart(NO_DATA);
      const sums = /* @__PURE__ */ new Map();
      for (const r of rows) {
        const c = categoryOf(r.account, r.prefix);
        sums.set(c, (sums.get(c) || 0) + r.value);
      }
      const items = [...sums].filter(([, v]) => Math.abs(v) >= 5e-3).sort((a, b) => b[1] - a[1] || order(a[0], b[0]));
      if (!items.length) {
        return emptyChart(`No entries in ${windowLabel(panel.window, now)}.` + (note2 ? ` ${note2}.` : ""));
      }
      const shown = items.slice().reverse();
      return withNote({
        grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
        tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short },
        xAxis: {
          type: "value",
          axisLabel: { color: MUTED, formatter: m.axis },
          splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } }
        },
        yAxis: { type: "category", data: shown.map(([c]) => c), axisLabel: { color: MUTED } },
        series: [{
          name: "Amount",
          type: "bar",
          data: shown.map(([, v]) => v),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] }
        }]
      }, note2);
    }
  };
}
function yoyComparison(panel) {
  return {
    title: panel.title,
    kind: "echarts",
    height: "360px",
    width: panel.width,
    spec: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note: note2, now } = await selected(ledger, panel);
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
        { name: String(year - 1), type: "bar", data: lastYear2, itemStyle: { color: MUTED, opacity: 0.45 } }
      ];
      return withNote(monthChart({
        months: numbers.map((k) => SHORT[k - 1]),
        axis: m.axis,
        tooltip: m.short,
        series
      }), note2);
    }
  };
}
function topExpenses(panel) {
  return {
    title: panel.title,
    kind: "table",
    height: "auto",
    width: panel.width,
    spec: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note: note2, now } = await selected(ledger, panel);
      if (!now) return emptyTable(NO_DATA);
      const top = rows.slice().sort((a, b) => b.value - a.value || -order(a.date, b.date) || order(a.account, b.account) || order(a.payee || a.narration, b.payee || b.narration)).slice(0, panel.limit);
      if (!top.length) {
        return emptyTable(`No entries in ${windowLabel(panel.window, now)}.` + (note2 ? ` ${note2}.` : ""));
      }
      const last = { entry: "", date: "", payee: note2, narration: "", account: "", value: null };
      const shown = note2 ? [...top, last] : top;
      return table([
        { field: "date", headerName: "Date", width: 100, renderCell: entryCell() },
        { field: "payee", headerName: "Payee", flex: 1, minWidth: 120, valueGetter: (v, r) => r.payee || r.narration },
        { field: "account", headerName: "Account", flex: 1, minWidth: 140 },
        {
          field: "value",
          headerName: "Amount",
          width: 110,
          align: "right",
          headerAlign: "right",
          valueFormatter: (v) => typeof v === "number" ? m.full(v) : ""
        }
      ], shown);
    }
  };
}
var MAKERS = {
  kpi_total: kpiTotal,
  monthly_trend: monthlyTrend,
  category_breakdown: categoryBreakdown,
  yoy_comparison: yoyComparison,
  top_expenses: topExpenses
};
function customPages() {
  return customSpecs().map((page) => ({ name: page.name, panels: page.panels.map((p) => MAKERS[p.kind](p)) }));
}

// src/pages/index.tsx
var index_default = defineConfig({
  theme: { dashboard: { panel: { style: { borderRadius: "10px" } } } },
  dashboards: [overview_default, net_worth_default, spending_default, income_and_expenses_default, cash_and_cards_default, review_default, ...customPages()]
});
export {
  index_default as default
};
