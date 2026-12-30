// Overview: this month on one page. What came in, what went out, what is left, and what waits. A press on a card, a
// bar or a row opens a dialog in the page with the transactions behind the number.
import React from "react";
import {
  ATTENTION, AXIS, BAD, Card, Cards, Empty, GOOD, INK, MUTED, NEUTRAL, PALETTE, SPLIT_LINE, ViewChoices, addMonths,
  dashboardUrl, dateName, daysSince, emptyChart, emptyTable, inColor, money, monthChart, monthName, monthShort,
  monthsFrom, openList, openTx, panel, plural, signColor, table,
} from "@kit";
import {
  EXPENSES, INCOME, NOTHING_YET, category, flowRows, isFlow, isSpending, isTax, largestExpenses, monthTotals,
  newestEntry, openPostings, periodOf, spendingByCategory, taxWords, thisMonth, waitingLines,
} from "./data";

// The 12 months before this month (only those in the book).
function lastYear(ledger, first) {
  const now = thisMonth(ledger);
  return monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((m) => m >= first);
}

const isIncome = (p) => p.account.startsWith(`${INCOME}:`);

const cards = panel({
  title: "At a glance",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const [rows, waiting, newest] = await Promise.all([flowRows(ledger), waitingLines(ledger), newestEntry(ledger)]);
    const warning = settings.warning ? <p className="bb-warn" role="status">{settings.warning}</p> : null;
    if (!newest) return <div>{warning}<Empty>{NOTHING_YET}</Empty></div>;
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const totals = monthTotals(rows, [...before, now], settings.taxes);
    const average = (key) => (before.length ? before.reduce((s, x) => s + totals[x][key], 0) / before.length : null);
    const { income, expenses, spending } = totals[now];
    const left = income - expenses;
    const [usualIn, usualOut] = [average("income"), average("spending")];
    const period = periodOf(now);
    const paidTaxes = expenses - spending;
    const age = daysSince(newest);
    const outWords = usualOut == null ? "No earlier month yet" : `${m.short(usualOut)} in a usual month`;
    const noTaxes = settings.taxes || Math.abs(paidTaxes) < 0.005;
    const leftWords = noTaxes ? "Came in less went out" : `After ${m.short(paidTaxes)} of taxes too`;
    return (
      <div>
        {warning}
        <Cards>
          <Card label={`Came in, ${monthShort(now)}`} value={m.short(income)} color={income > 0 ? GOOD : INK}
                note={usualIn == null ? "No earlier month yet" : `${m.short(usualIn)} in a usual month`}
                onOpen={() => openPostings(`Came in, ${period.name}`, period, isIncome,
                                           { address: { from: period.from, to: period.to, side: "in" } })} />
          <Card label={`Went out, ${monthShort(now)}`} value={m.short(spending)} color={NEUTRAL}
                note={`${taxWords(settings.taxes)}. ${outWords}`}
                onOpen={() => openPostings(`Went out, ${period.name}`, period,
                                           (p) => isSpending(p.account, settings.taxes),
                                           { address: { from: period.from, to: period.to, side: "out" },
                                             note: `${taxWords(settings.taxes)}.` })} />
          <Card label={left < 0 ? "Spent more than came in" : "Left over"} value={m.short(Math.abs(left))}
                color={signColor(left)}
                note={leftWords}
                onOpen={() => openPostings(`All that came in and went out, ${period.name}`, period,
                                           (p) => isFlow(p.account),
                                           { address: { from: period.from, to: period.to } })} />
          <Card label="Waits for you" value={String(waiting.length)} color={waiting.length ? ATTENTION : GOOD}
                note={waiting.length ? `${plural(waiting.length, "line")} to sort` : "Nothing waits"}
                onOpen={() => openList("Waits for you", waitingLines, { sort: true })} />
        </Cards>
        {waiting.length ? (
          <p className="bb-note">
            <a className="bb-button" href={dashboardUrl(ledger, "To sort")}>Sort the lines that wait</a>
          </p>
        ) : null}
        <p className="bb-note">
          {`The newest entry is of ${dateName(newest)}`}
          <span style={inColor(age > 14 ? ATTENTION : MUTED)}>
            {age <= 0 ? " (today)." : ` (${plural(age, "day")} ago${age > 14 ? ": time for a new import" : ""}).`}
          </span>
        </p>
      </div>
    );
  },
});

const inOut = panel({
  title: "Came in and went out, last 12 months",
  kind: "chart",
  width: "50%",
  height: "320px",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("Nothing came in or went out yet.");
    const now = thisMonth(ledger);
    const first = rows.map((r) => r.month).sort()[0];
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= first);
    const t = monthTotals(rows, months, settings.taxes);
    const out = `Went out (${taxWords(settings.taxes).toLowerCase()})`;
    return monthChart({
      months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short,
      series: [
        { name: "Came in", type: "bar", data: months.map((x) => t[x].income),
            itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] } },
        { name: out, type: "bar", data: months.map((x) => t[x].spending),
            itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] } },
      ],
      extra: {
        onClick: (e) => {
          const period = periodOf(months[e.dataIndex]);
          const came = e.seriesIndex === 0;
          openPostings(`${came ? "Came in" : "Went out"}, ${period.name}`, period,
                       came ? isIncome : (p) => isSpending(p.account, settings.taxes),
                       { address: { from: period.from, to: period.to, side: came ? "in" : "out" } });
        },
      },
    });
  },
});

const byCategory = panel({
  title: "Spending this month by category",
  kind: "chart",
  width: "50%",
  height: "360px",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const by = (months) => new Map(spendingByCategory(rows, months, settings.taxes).map((c) => [c.category, c.value]));
    const current = by([now]);
    const usual = new Map([...by(before)].map(([c, v]) => [c, v / before.length]));
    // The categories of this month and the usual ones, by the larger of the two amounts.
    const size = (c) => Math.max(current.get(c) || 0, usual.get(c) || 0);
    const names = [...new Set([...current.keys(), ...usual.keys()])].filter((c) => size(c) > 0.5);
    const shown = names.sort((a, b) => size(b) - size(a)).slice(0, 8).reverse();
    if (!shown.length) return emptyChart(`No spending in ${monthName(now)}.`);
    const name = (c) => settings.name(`${EXPENSES}:${c}`);
    return {
      grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
      names: true,
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: m.short,
          textStyle: { fontSize: 15 } },
      xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis, hideOverlap: true }, splitLine: SPLIT_LINE },
      yAxis: { type: "category", data: shown.map(name), axisLabel: AXIS },
      series: [
        { name: monthName(now), type: "bar", data: shown.map((c) => current.get(c) || 0),
            itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] }, barGap: "10%" },
        { name: "A usual month", type: "bar", data: shown.map((c) => usual.get(c) || 0),
            itemStyle: { color: MUTED, borderRadius: [0, 3, 3, 0] } },
      ],
      onClick: (e) => {
        const c = shown[e.dataIndex];
        const period = periodOf(now);
        openPostings(`${name(c)}, ${period.name}`, period,
                     (p) => isSpending(p.account, settings.taxes) && category(p.account) === c);
      },
    };
  },
});

const largest = panel({
  title: "Largest expenses this month",
  kind: "table",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 8, settings.taxes);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return expenseTable(rows, m, settings);
  },
});

// The columns of the largest expenses, here and on More charts.
export function expenseTable(rows, m, settings) {
  const list = rows.map((r) => r.tx);
  return table([
    { field: "date", headerName: "Date", minWidth: 110, valueFormatter: dateName, phone: "plain" },
    { field: "payee", headerName: "Name", minWidth: 120, valueGetter: (v, r) => r.payee || r.narration, phone: "name",
      bank: true },
    { field: "account", headerName: "Category", minWidth: 120, valueFormatter: (v) => settings.name(v), phone: "plain",
      color: (r, v) => (isTax(v) ? MUTED : "") },
    { field: "amount", headerName: "Amount", align: "right", valueFormatter: (v) => m.full(v) },
  ], rows, { open: (r) => () => openTx(list, r.id) });
}

const choices = panel({
  title: "How these pages look",
  load: async () => <ViewChoices />,
});

export default {
  name: "Overview",
  panels: [cards, inOut, byCategory, largest, choices],
};
