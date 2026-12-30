// The charts of income and expenses, a part of the page More charts: by month, the savings rate, and where the income
// comes from. The setting about taxes decides if expenses include them. Saved is always income less all expenses.
import React from "react";
import {
  AXIS, BAD, Card, Cards, GOOD, MUTED, NEUTRAL, PALETTE, SPLIT_LINE, addMonths, emptyChart, emptyTable, money,
      monthName,
  monthShort, monthsFrom, panel, pct, plural, signColor, table,
} from "@kit";
import { INCOME, flowRows, monthTotals, taxWords, thisMonth } from "./data";

// The months of the book up to this month, the last `count` of them.
function recentMonths(ledger, rows, count) {
  const now = thisMonth(ledger);
  const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
  return monthsFrom(addMonths(now, -(count - 1)), now).filter((x) => x >= first);
}

const cards = panel({
  title: "The last 12 months",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12);
    const t = monthTotals(rows, months, settings.taxes);
    const sum = (key) => months.reduce((s, x) => s + t[x][key], 0);
    const income = sum("income");
    const saved = income - sum("expenses");
    const [start, end] = [months[0], months[months.length - 1]];
    const span = months.length ? `${monthShort(start)} to ${monthShort(end)}` : "No months yet";
    return (
      <Cards>
        <Card label="Income" value={m.short(income)} color={GOOD} note={span} />
        <Card label="Expenses" value={m.short(sum("spending"))} color={BAD} note={taxWords(settings.taxes)} />
        <Card label="Saved" value={m.short(saved)} color={signColor(saved)}
            note={`${plural(months.length, "month")}, after taxes`} />
        <Card label="Savings rate" value={income > 0 ? pct(saved / income) : "–"}
            color={income > 0 ? signColor(saved) : MUTED}
              note="Saved as a share of income, after taxes" />
      </Cards>
    );
  },
});

const chart = panel({
  title: "Income, expenses and savings rate by month",
  kind: "chart",
  height: "400px",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("No income or expenses yet.");
    const months = recentMonths(ledger, rows, 24);
    const t = monthTotals(rows, months, settings.taxes);
    const rateOf = ({ income, expenses }) => Math.round((1000 * (income - expenses)) / income) / 10;
    const rate = months.map((x) => (t[x].income > 0 ? rateOf(t[x]) : null));
    return {
      grid: { left: 8, right: 8, top: 12, bottom: 8, containLabel: true },
      names: true,
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, textStyle: { fontSize: 15 } },
      xAxis: { type: "category", data: months.map(monthShort), axisLabel: AXIS },
      yAxis: [
        { type: "value", axisLabel: { ...AXIS, formatter: m.axis }, splitLine: SPLIT_LINE },
        { type: "value", axisLabel: { ...AXIS, formatter: "{value}%" }, splitLine: { show: false } },
      ],
      series: [
        { name: "Income", type: "bar", data: months.map((x) => t[x].income),
          itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] },
          tooltip: { valueFormatter: m.short } },
        { name: `Expenses (${taxWords(settings.taxes).toLowerCase()})`, type: "bar",
          data: months.map((x) => t[x].spending), itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] },
          tooltip: { valueFormatter: m.short } },
        { name: "Savings rate", type: "line", yAxisIndex: 1, data: rate, smooth: 0.2, symbol: "circle", symbolSize: 5,
          connectNulls: true, lineStyle: { width: 2, color: NEUTRAL }, itemStyle: { color: NEUTRAL },
          tooltip: { valueFormatter: (v) => (v == null ? "–" : `${v}%`) } },
      ],
    };
  },
});

const sources = panel({
  title: "Income by source, last 12 months",
  kind: "chart",
  width: "50%",
  height: "440px",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = new Set(recentMonths(ledger, rows, 12));
    const sums = new Map();
    for (const r of rows) {
      if (!months.has(r.month) || !r.account.startsWith(`${INCOME}:`)) continue;
      sums.set(r.account, (sums.get(r.account) || 0) - r.value);
    }
    const all = [...sums].map(([account, value]) => ({ account, value })).filter((x) => x.value > 0.5);
    const list = all.sort((a, b) => b.value - a.value);
    if (!list.length) return emptyChart("No income in the last 12 months.");
    const top = list.slice(0, 7);
    const rest = list.slice(7).reduce((s, x) => s + x.value, 0);
    const data = [...top.map((x, i) => ({ name: settings.name(x.account), value: x.value,
        itemStyle: { color: PALETTE[i % PALETTE.length] } })),
      ...(rest > 0 ? [{ name: "Other", value: rest, itemStyle: { color: MUTED } }] : [])];
    return {
      tooltip: { trigger: "item", valueFormatter: m.short, textStyle: { fontSize: 15 } },
      names: true,
      series: [{ type: "pie", radius: ["50%", "85%"], center: ["50%", "50%"], label: { show: false }, data }],
    };
  },
});

const byMonth = panel({
  title: "Month by month",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12).reverse();
    if (!rows.length || !months.length) return emptyTable("No income or expenses yet.");
    const t = monthTotals(rows, months, settings.taxes);
    const color = (r, v) => signColor(v);
    return table([
      { field: "month", headerName: "Month", valueFormatter: (v) => monthName(v) },
      { field: "income", headerName: "Income", align: "right", valueFormatter: (v) => m.short(v) },
      { field: "spending", headerName: `Expenses (${taxWords(settings.taxes).toLowerCase()})`, align: "right",
          valueFormatter: (v) => m.short(v) },
      { field: "saved", headerName: "Saved after taxes", align: "right", valueFormatter: (v) => m.short(v), color,
        phone: "amount" },
      { field: "rate", headerName: "Rate", align: "right", valueFormatter: (v) => (v == null ? "–" : pct(v)), color },
    ], months.map((x) => {
      const { income, expenses, spending } = t[x];
      const saved = income - expenses;
      return { month: x, income, spending, saved, rate: income > 0 ? saved / income : null };
    }));
  },
});

export default [cards, chart, sources, byMonth];
