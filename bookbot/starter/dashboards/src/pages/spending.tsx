// The charts of spending, a part of the page More charts: by category and month, this year against last year, and the
// largest expenses of the month. The setting about taxes decides if they count (data.tsx).
import React from "react";
import {
  AXIS, Card, Cards, Empty, MUTED, NEUTRAL, PALETTE, SPLIT_LINE, addMonths, emptyChart, emptyTable, money, monthChart,
  monthName, monthShort, monthsFrom, panel, signColor,
} from "@kit";
import {
  EXPENSES, NOTHING_YET, TOP_CATEGORIES, flowRows, largestExpenses, monthTotals, newestEntry, spendingByCategory,
  taxWords, thisMonth,
} from "./data";
import { expenseTable } from "./overview";

const firstMonth = (rows, now) => (rows.length ? rows.map((r) => r.month).sort()[0] : now);

const cards = panel({
  title: "Spending at a glance",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const [rows, newest] = await Promise.all([flowRows(ledger), newestEntry(ledger)]);
    if (!newest) return <Empty>{NOTHING_YET}</Empty>;
    const now = thisMonth(ledger);
    const first = firstMonth(rows, now);
    const before = monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((x) => x >= first);
    const year = now.slice(0, 4);
    const ytd = monthsFrom(`${year}-01`, now).filter((x) => x >= first);
    const lastYtd = monthsFrom(`${Number(year) - 1}-01`, addMonths(now, -12)).filter((x) => x >= first);
    const t = monthTotals(rows, [...new Set([...before, ...ytd, ...lastYtd, now])], settings.taxes);
    const sum = (months) => months.reduce((s, x) => s + t[x].spending, 0);
    const avg = before.length ? sum(before) / before.length : null;
    const diff = lastYtd.length ? sum(ytd) - sum(lastYtd) : null;
    const words = taxWords(settings.taxes);
    const same = `Same months of ${Number(year) - 1}: ${m.short(sum(lastYtd))}. ${words}`;
    return (
      <Cards>
        <Card label={`Spent in ${monthShort(now)}`} value={m.short(t[now].spending)} color={NEUTRAL} note={words} />
        <Card label="Monthly average" value={avg == null ? "–" : m.short(avg)} color={NEUTRAL}
              note={avg == null ? "No earlier month yet"
                  : `The ${before.length} months before ${monthShort(now)}. ${words}`} />
        <Card label={`${year} so far`} value={m.short(sum(ytd))} color={NEUTRAL}
            note={`Jan to ${monthShort(now)}. ${words}`} />
        <Card label="Against last year" value={diff == null ? "–" : m.signed(diff)}
            color={signColor(diff, { goodWhen: "down" })}
              note={diff == null ? "No data for last year" : same} />
      </Cards>
    );
  },
});

const byMonth = panel({
  title: "Spending by category, last 12 months",
  kind: "chart",
  height: "420px",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= firstMonth(rows, now));
    const cats = spendingByCategory(rows, months, settings.taxes).filter((c) => c.value > 0);
    if (!cats.length) return emptyChart("No spending yet.");
    const top = cats.slice(0, TOP_CATEGORIES).map((c) => c.category);
    const names = cats.length > top.length ? [...top, "Other"] : top;
    const series = names.map((name, i) => ({
      name: name === "Other" ? name : settings.name(`${EXPENSES}:${name}`), type: "bar", stack: "spending",
          emphasis: { focus: "series" },
      itemStyle: { color: name === "Other" ? MUTED : PALETTE[i % PALETTE.length] },
      data: months.map((month) => {
        const c = spendingByCategory(rows, [month], settings.taxes);
        const mine = c.filter((x) => (name === "Other" ? !top.includes(x.category) : x.category === name));
        return mine.reduce((s, x) => s + x.value, 0);
      }),
    }));
    return monthChart({ months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short, series });
  },
});

const yearVsYear = panel({
  title: "Top categories: this year against last year",
  kind: "chart",
  width: "50%",
  height: "560px",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const year = Number(now.slice(0, 4));
    const ytd = monthsFrom(`${year}-01`, now);
    const lastYtd = monthsFrom(`${year - 1}-01`, addMonths(now, -12));
    const thisYear = spendingByCategory(rows, ytd, settings.taxes).filter((c) => c.value > 0);
    if (!thisYear.length) return emptyChart(`No spending in ${year} yet.`);
    const last = new Map(spendingByCategory(rows, lastYtd, settings.taxes).map((c) => [c.category, c.value]));
    const shown = thisYear.slice(0, TOP_CATEGORIES).reverse();
    const names = shown.map((c) => settings.name(`${EXPENSES}:${c.category}`));
    const span = now.endsWith("-12") ? "" : ` (Jan to ${monthShort(now).slice(0, 3)})`;
    return {
      grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
      names: true,
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short,
          textStyle: { fontSize: 15 } },
      xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis, hideOverlap: true }, splitLine: SPLIT_LINE },
      yAxis: { type: "category", data: names, axisLabel: AXIS },
      series: [
        { name: `${year}${span}`, type: "bar", data: shown.map((c) => c.value),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] } },
        { name: `${year - 1}${span}`, type: "bar", data: shown.map((c) => last.get(c.category) || 0),
            itemStyle: { color: MUTED, borderRadius: [0, 3, 3, 0] } },
      ],
    };
  },
});

const largest = panel({
  title: "The largest expenses of the month",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 12, settings.taxes);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return expenseTable(rows, m, settings);
  },
});

export default [cards, byMonth, yearVsYear, largest];
