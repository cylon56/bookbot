// Income and expenses: by month, the savings rate, and where the income comes from.
// Expenses here are all of Expenses, taxes too. Saved = income less expenses.
import {
  BAD, GOOD, MUTED, NEUTRAL, PALETTE, addMonths, card, cardRow, colorCell, emptyChart, emptyTable, money, monthName,
  monthShort, monthsFrom, noRoot, pct, plural, signColor, table,
} from "@kit";
import { INCOME, flowRows, monthTotals, thisMonth } from "./data";

// The months of the book up to this month, the last `count` of them.
function recentMonths(ledger, rows, count) {
  const now = thisMonth(ledger);
  const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
  return monthsFrom(addMonths(now, -(count - 1)), now).filter((x) => x >= first);
}

const cards = {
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
    const span = months.length ? `${monthShort(months[0])} to ${monthShort(months[months.length - 1])}` : "No months yet";
    return cardRow(
      card({ label: "Income", value: m.short(income), color: GOOD, note: span }),
      card({ label: "Expenses", value: m.short(expenses), color: BAD, note: "Taxes included" }),
      card({ label: "Saved", value: m.short(saved), color: signColor(saved), note: `${plural(months.length, "month")}` }),
      card({ label: "Savings rate", value: income > 0 ? pct(saved / income) : "–", color: income > 0 ? signColor(saved) : MUTED, note: "Saved as a share of income" }),
    );
  },
};

const chart = {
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
    const rate = months.map((x) => (t[x].income > 0 ? Math.round((1000 * (t[x].income - t[x].expenses)) / t[x].income) / 10 : null));
    return {
      grid: { left: 8, right: 8, top: 36, bottom: 8, containLabel: true },
      legend: { top: 0, textStyle: { color: MUTED } },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      xAxis: { type: "category", data: months.map(monthShort), axisLabel: { color: MUTED } },
      yAxis: [
        { type: "value", axisLabel: { color: MUTED, formatter: m.axis }, splitLine: { lineStyle: { color: MUTED, opacity: 0.15 } } },
        { type: "value", axisLabel: { color: MUTED, formatter: "{value}%" }, splitLine: { show: false } },
      ],
      series: [
        { name: "Income", type: "bar", data: months.map((x) => t[x].income), itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] }, tooltip: { valueFormatter: m.short } },
        { name: "Expenses", type: "bar", data: months.map((x) => t[x].expenses), itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] }, tooltip: { valueFormatter: m.short } },
        { name: "Savings rate", type: "line", yAxisIndex: 1, data: rate, smooth: 0.2, symbol: "circle", symbolSize: 5, connectNulls: true,
          lineStyle: { width: 2, color: NEUTRAL }, itemStyle: { color: NEUTRAL }, tooltip: { valueFormatter: (v) => (v == null ? "–" : `${v}%`) } },
      ],
    };
  },
};

const sources = {
  title: "Income by source, last 12 months",
  kind: "echarts",
  width: "50%",
  height: "590px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = new Set(recentMonths(ledger, rows, 12));
    const sums = new Map();
    for (const r of rows) {
      if (months.has(r.month) && r.account.startsWith(`${INCOME}:`)) sums.set(r.account, (sums.get(r.account) || 0) - r.value);
    }
    const list = [...sums].map(([account, value]) => ({ account, value })).filter((x) => x.value > 0.5).sort((a, b) => b.value - a.value);
    if (!list.length) return emptyChart("No income in the last 12 months.");
    const top = list.slice(0, 7);
    const rest = list.slice(7).reduce((s, x) => s + x.value, 0);
    const data = [...top.map((x, i) => ({ name: noRoot(x.account), value: x.value, itemStyle: { color: PALETTE[i % PALETTE.length] } })),
      ...(rest > 0 ? [{ name: "Other", value: rest, itemStyle: { color: MUTED } }] : [])];
    return {
      tooltip: { trigger: "item", valueFormatter: m.short },
      legend: { type: "scroll", orient: "vertical", right: 0, top: "middle", textStyle: { color: MUTED }, width: "45%" },
      series: [{ type: "pie", radius: ["45%", "75%"], center: ["28%", "50%"], label: { show: false }, data }],
    };
  },
};

const byMonth = {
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
      { field: "rate", headerName: "Rate", width: 70, align: "right", headerAlign: "right", valueFormatter: (v) => (v == null ? "–" : pct(v)), renderCell: color },
    ], months.map((x) => {
      const { income, expenses } = t[x];
      return { month: x, income, expenses, saved: income - expenses, rate: income > 0 ? (income - expenses) / income : null };
    }));
  },
};

export default {
  name: "Income and expenses",
  panels: [cards, chart, sources, byMonth],
};
