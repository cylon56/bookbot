// Overview: the state of the book on one page.
import {
  ATTENTION, BAD, GOOD, INK, MUTED, NEUTRAL, PALETTE, addMonths, card, cardRow, dashboardUrl, dateName, daysSince,
  empty, emptyChart, emptyTable, entryCell, esc, money, monthChart, monthName, monthShort, monthsFrom, pct, plural,
  signColor, table,
} from "@kit";
import {
  NOTHING_YET, balanceMonths, flowRows, largestExpenses, monthTotals, newestEntry, spendingByCategory, thisMonth,
  waitingLines,
} from "./data";

// The 12 months before this month (only those in the book).
function lastYear(ledger, first) {
  const now = thisMonth(ledger);
  return monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((m) => m >= first);
}

const cards = {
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
    const sum = (months, key) => months.reduce((s, x) => s + totals[x][key], 0);

    // Net worth now and 12 months ago (or at the first month of the book).
    const net = nw.net.length ? nw.net[nw.net.length - 1] : 0;
    const back = nw.net.length > 12 ? nw.net.length - 13 : 0;
    const change = net - (nw.net[back] ?? 0);
    const since = nw.months.length > 12 ? "in 12 months" : `since ${monthName(nw.months[0] || now)}`;
    const unpriced = nw.missing.length ? `<br><span style="color:${MUTED}">Not counted: ${esc(nw.missing.join(", "))}</span>` : "";
    const netCard = card({
      label: "Net worth", value: m.short(net), color: INK, href: dashboardUrl(ledger, "Net worth"),
      note: (nw.months.length < 2 ? (nw.months.length ? `First month: ${monthName(nw.months[0])}` : "No balances yet")
        : `<span style="color:${signColor(change)}">${m.signed(change)}</span> ${since}`) + unpriced,
    });

    // Spending this month against the average of the 12 months before.
    const spent = totals[now].spending;
    const avg = before.length ? sum(before, "spending") / before.length : null;
    const diff = avg == null ? null : spent - avg;
    const spendCard = card({
      label: `Spent in ${monthShort(now)}`, value: m.short(spent), color: NEUTRAL, href: dashboardUrl(ledger, "Spending"),
      note: avg == null ? "No earlier month yet"
        : `<span style="color:${signColor(diff, { goodWhen: "down" })}">${diff >= 0 ? "▲" : "▼"} ${m.short(Math.abs(diff))}</span> vs ${m.short(avg)} avg.`,
    });

    // Income this month, and the average of the 12 months before.
    const income = totals[now].income;
    const incomeAvg = before.length ? sum(before, "income") / before.length : null;
    const incomeCard = card({
      label: `Income in ${monthShort(now)}`, value: m.short(income), color: income > 0 ? GOOD : INK,
      href: dashboardUrl(ledger, "Income and expenses"),
      note: incomeAvg == null ? "No earlier month yet" : `${m.short(incomeAvg)} average`,
    });

    // Savings rate of the last 12 months (this month included): income less all expenses, taxes too.
    const in12 = sum(window12, "income");
    const out12 = sum(window12, "expenses");
    const rate = in12 > 0 ? (in12 - out12) / in12 : null;
    const rateCard = card({
      label: "Savings rate", value: rate == null ? "–" : pct(rate), color: rate == null ? MUTED : signColor(rate),
      href: dashboardUrl(ledger, "Income and expenses"),
      note: rate == null ? "No income yet" : `${m.short(in12 - out12)} in ${plural(window12.filter((x) => x >= first).length, "month")}`,
    });

    const waitCard = card({
      label: "To decide", value: String(waiting.length), color: waiting.length ? ATTENTION : GOOD,
      href: dashboardUrl(ledger, "Review"),
      note: waiting.length ? `${plural(waiting.length, "line")} wait for a category` : "Nothing waits",
    });

    const age = daysSince(newest);
    const newestCard = card({
      label: "Newest entry", value: dateName(newest), color: INK,
      note: `<span style="color:${age > 14 ? ATTENTION : MUTED}">${age <= 0 ? "today" : `${plural(age, "day")} ago`}`
        + "</span>",
    });
    return cardRow(netCard, spendCard, incomeCard, rateCard, waitCard, newestCard);
  },
};

const netWorth = {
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
      months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short, legend: false,
      extra: { yAxis: { type: "value", scale: true, axisLabel: { color: MUTED, formatter: m.axis }, splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } } } },
      series: [{
        name: "Net worth", type: "line", data: nw.net.slice(from), smooth: true, symbol: months.length < 3 ? "circle" : "none", symbolSize: 8,
        lineStyle: { width: 3, color: NEUTRAL }, itemStyle: { color: NEUTRAL },
        areaStyle: { color: NEUTRAL, opacity: 0.12 },
      }],
    });
  },
};

const inOut = {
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
      months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short,
      series: [
        { name: "Income", type: "bar", data: months.map((x) => t[x].income), itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] } },
        { name: "Expenses", type: "bar", data: months.map((x) => t[x].expenses), itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] } },
      ],
    });
  },
};

const byCategory = {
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
    // The categories of this month and the usual ones, by the larger of the two amounts.
    const cats = [...new Set([...current.keys(), ...avg.keys()])]
      .map((category) => ({ category, value: current.get(category) || 0, size: Math.max(current.get(category) || 0, avg.get(category) || 0) }))
      .filter((c) => c.size > 0.5).sort((a, b) => b.size - a.size);
    if (!cats.length) return emptyChart(`No spending in ${monthName(now)}.`);
    const shown = cats.slice(0, 8).reverse();
    return {
      grid: { left: 8, right: 24, top: 28, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: MUTED } },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short },
      xAxis: { type: "value", axisLabel: { color: MUTED, formatter: m.axis, hideOverlap: true },
               splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } } },
      yAxis: { type: "category", data: shown.map((c) => c.category), axisLabel: { color: MUTED } },
      series: [
        { name: monthName(now), type: "bar", data: shown.map((c) => c.value), itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] }, barGap: "10%" },
        { name: "12-month average", type: "bar", data: shown.map((c) => avg.get(c.category) || 0), itemStyle: { color: MUTED, opacity: 0.45, borderRadius: [0, 3, 3, 0] } },
      ],
    };
  },
};

const largest = {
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
      { field: "amount", headerName: "Amount", width: 110, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(v) },
    ], rows);
  },
};

export default {
  name: "Overview",
  panels: [cards, netWorth, inOut, byCategory, largest],
};
