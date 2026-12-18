// Spending: by category and month, this year against last year, and the largest expenses of the month.
// Spending is all of Expenses except NOT_SPENDING (taxes), see data.tsx.
import {
  MUTED, NEUTRAL, PALETTE, addMonths, card, cardRow, empty, emptyChart, emptyTable, entryCell, money, monthChart,
  monthName, monthShort, monthsFrom, signColor, table,
} from "@kit";
import {
  NOTHING_YET, TOP_CATEGORIES, flowRows, largestExpenses, monthTotals, newestEntry, spendingByCategory, thisMonth,
} from "./data";

const firstMonth = (rows, now) => (rows.length ? rows.map((r) => r.month).sort()[0] : now);

const cards = {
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
    const t = monthTotals(rows, [...new Set([...before, ...ytd, ...lastYtd, now])]);
    const sum = (months) => months.reduce((s, x) => s + t[x].spending, 0);
    const avg = before.length ? sum(before) / before.length : null;
    const diff = lastYtd.length ? sum(ytd) - sum(lastYtd) : null;
    return cardRow(
      card({ label: `Spent in ${monthShort(now)}`, value: m.short(t[now].spending), color: NEUTRAL, note: monthName(now) }),
      card({ label: "Monthly average", value: avg == null ? "–" : m.short(avg), color: NEUTRAL, note: avg == null ? "No earlier month yet" : `The ${before.length} months before ${monthShort(now)}` }),
      card({ label: `${year} so far`, value: m.short(sum(ytd)), color: NEUTRAL, note: `Jan to ${monthShort(now)}` }),
      card({ label: "Against last year", value: diff == null ? "–" : m.signed(diff), color: signColor(diff, { goodWhen: "down" }),
             note: diff == null ? "No data for last year" : `Same months of ${Number(year) - 1}: ${m.short(sum(lastYtd))}` }),
    );
  },
};

const byMonth = {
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
      name, type: "bar", stack: "spending", emphasis: { focus: "series" },
      itemStyle: { color: name === "Other" ? MUTED : PALETTE[i % PALETTE.length] },
      data: months.map((month) => {
        const c = spendingByCategory(rows, [month]);
        return c.filter((x) => (name === "Other" ? !top.includes(x.category) : x.category === name)).reduce((s, x) => s + x.value, 0);
      }),
    }));
    return monthChart({ months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short, series });
  },
};

const yearVsYear = {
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
    const span = now.endsWith("-12") ? "" : ` (Jan to ${monthShort(now).slice(0, 3)})`;
    return {
      grid: { left: 8, right: 24, top: 28, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: MUTED } },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short },
      xAxis: { type: "value", axisLabel: { color: MUTED, formatter: m.axis, hideOverlap: true },
               splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } } },
      yAxis: { type: "category", data: shown.map((c) => c.category), axisLabel: { color: MUTED } },
      series: [
        { name: `${year}${span}`, type: "bar", data: shown.map((c) => c.value), itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] } },
        { name: `${year - 1}${span}`, type: "bar", data: shown.map((c) => last.get(c.category) || 0), itemStyle: { color: MUTED, opacity: 0.45, borderRadius: [0, 3, 3, 0] } },
      ],
    };
  },
};

const largest = {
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
      { field: "amount", headerName: "Amount", width: 110, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(v) },
    ], rows);
  },
};

export default {
  name: "Spending",
  panels: [cards, byMonth, yearVsYear, largest],
};
