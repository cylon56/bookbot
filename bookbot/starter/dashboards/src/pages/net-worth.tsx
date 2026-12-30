// The charts of net worth, a part of the page More charts: what the household owns and owes and its net worth by month,
// and each account now and 12 months ago.
import React from "react";
import {
  BAD, Card, Cards, GOOD, INK, MUTED, NEUTRAL, Note, addMonths, emptyChart, emptyTable, money, monthChart, monthName,
  monthShort, panel, signColor, table,
} from "@kit";
import { accountBalances, balanceMonths, openAccount, thisMonth } from "./data";

const cards = panel({
  title: "Net worth today",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    const n = nw.months.length;
    const last = (list) => (n ? list[n - 1] : 0);
    const back = n > 12 ? n - 13 : 0;
    const change = last(nw.net) - (nw.net[back] ?? 0);
    const first = n ? monthName(nw.months[0]) : "";
    const since = n > 12 ? "in 12 months" : n > 1 ? `since ${first}` : n ? `First month: ${first}` : "No balances yet";
    const missing = `Not counted: ${nw.missing.join(", ")}.`;
    return (
      <div>
        <Cards>
          <Card label="Net worth" value={m.short(last(nw.net))} color={INK}
                note={`What you own less what you owe, ${n ? monthName(nw.months[n - 1]) : "today"}`} />
          <Card label="What you own" value={m.short(last(nw.assets))} color={GOOD}
              note="Cash, investments, things you own" />
          <Card label="What you owe" value={m.short(-last(nw.liabilities))} color={BAD} note="Cards and loans" />
          <Card label="Change" value={m.signed(change)} color={signColor(change)} note={since} />
        </Cards>
        {nw.missing.length ? (
          <Note>
            {`${missing} These have no price in ${ledger.ccy} (add a price entry to count them).`}
          </Note>
        ) : null}
      </div>
    );
  },
});

const chart = panel({
  title: "What you own, what you owe and net worth by month",
  kind: "chart",
  height: "400px",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    if (!nw.months.length) return emptyChart("No balances yet.");
    return monthChart({
      months: nw.months, labels: nw.months.map(monthShort), axis: m.axis, tooltip: m.short,
      series: [
        { name: "What you own", type: "bar", stack: "balance", data: nw.assets, itemStyle: { color: GOOD } },
        { name: "What you owe", type: "bar", stack: "balance", data: nw.liabilities, itemStyle: { color: BAD } },
        { name: "Net worth", type: "line", data: nw.net, smooth: true, symbol: "circle", symbolSize: 5,
          lineStyle: { width: 3, color: NEUTRAL }, itemStyle: { color: NEUTRAL } },
      ],
    });
  },
});

const accounts = panel({
  title: "Accounts now and 12 months ago",
  kind: "table",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const then = addMonths(now, -12);
    const [a, b] = await Promise.all([accountBalances(ledger), accountBalances(ledger, then)]);
    const before = new Map(b.map((x) => [x.account, x.value]));
    const rows = a.map((x) => ({ account: x.account, now: x.value, then: before.get(x.account) ?? null,
      missing: x.missing.join(", ") }))
      .filter((r) => Math.abs(r.now) >= 0.005 || Math.abs(r.then || 0) >= 0.005 || r.missing);
    for (const x of b) {
      const gone = !a.some((y) => y.account === x.account) && Math.abs(x.value) >= 0.005;
      if (gone) rows.push({ account: x.account, now: 0, then: x.value, missing: "" });
    }
    if (!rows.length) return emptyTable("No accounts with a balance yet.");
    rows.sort((x, y) => Math.abs(y.now) - Math.abs(x.now));
    const signed = (v) => (Math.abs(v) < 0.005 ? "–" : m.full(v));
    // An account with no entry that long ago has no amount then, so there is no change to tell either.
    const known = rows.some((r) => r.then !== null);
    const some = rows.some((r) => r.missing);
    return table([
      { field: "account", headerName: "Account", minWidth: 200, valueFormatter: (v) => settings.name(v) },
      { field: "now", headerName: monthName(now), align: "right", valueFormatter: signed, phone: "amount" },
      { field: "then", headerName: monthName(then), align: "right",
        valueFormatter: (v) => (v === null ? "No entries yet" : signed(v)),
        color: (r, v) => (v === null ? MUTED : "") },
      ...(known ? [{ field: "change", headerName: "Change", align: "right",
        valueGetter: (v, r) => (r.then === null ? null : r.now - r.then),
        valueFormatter: (v) => (v === null ? "New since then" : Math.abs(v) < 0.005 ? "–" : m.signed(v)),
        color: (r, v) => signColor(v) }] : []),
      ...(some ? [{ field: "missing", headerName: "Not counted", valueFormatter: (v) => v || "",
        color: () => MUTED }] : []),
    ], rows, { open: (r) => () => openAccount(r.account, settings.name(r.account)) });
  },
});

export default [cards, chart, accounts];
