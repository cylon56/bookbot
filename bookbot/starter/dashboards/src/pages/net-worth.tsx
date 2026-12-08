// Net worth: assets, liabilities and net worth by month, and each account now and 12 months ago.
import {
  BAD, GOOD, INK, MUTED, NEUTRAL, accountUrl, addMonths, card, cardRow, colorCell, emptyChart, emptyTable, esc,
  linkCell, money, monthChart, monthName, monthShort, note, signColor, table,
} from "@kit";
import { accountBalances, balanceMonths, thisMonth } from "./data";

const cards = {
  title: "Net worth today",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    const n = nw.months.length;
    const last = (list) => (n ? list[n - 1] : 0);
    const back = n > 12 ? n - 13 : 0;
    const change = last(nw.net) - (nw.net[back] ?? 0);
    const since = n > 12 ? "in 12 months" : n > 1 ? `since ${monthName(nw.months[0])}` : n ? `First month: ${monthName(nw.months[0])}` : "No balances yet";
    const missing = nw.missing.length
      ? note(`Not counted: ${nw.missing.map(esc).join(", ")}. These have no price in ${esc(ledger.ccy)} (add a price entry to count them).`)
      : "";
    return cardRow(
      card({ label: "Net worth", value: m.short(last(nw.net)), color: INK, note: `Assets less liabilities, ${n ? monthName(nw.months[n - 1]) : "today"}` }),
      card({ label: "Assets", value: m.short(last(nw.assets)), color: GOOD, note: "Cash, investments, things you own" }),
      card({ label: "Liabilities", value: m.short(-last(nw.liabilities)), color: BAD, note: "Cards and loans: what you owe" }),
      card({ label: "Change", value: m.signed(change), color: signColor(change), note: since }),
    ) + missing;
  },
};

const chart = {
  title: "Assets, liabilities and net worth by month",
  kind: "echarts",
  width: "100%",
  height: "380px",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    if (!nw.months.length) return emptyChart("No balances yet.");
    return monthChart({
      months: nw.months, labels: nw.months.map(monthShort), axis: m.axis, tooltip: m.short,
      series: [
        { name: "Assets", type: "bar", stack: "balance", data: nw.assets, itemStyle: { color: GOOD, opacity: 0.75 } },
        { name: "Liabilities", type: "bar", stack: "balance", data: nw.liabilities, itemStyle: { color: BAD, opacity: 0.75 } },
        { name: "Net worth", type: "line", data: nw.net, smooth: true, symbol: "circle", symbolSize: 5, lineStyle: { width: 3, color: NEUTRAL }, itemStyle: { color: NEUTRAL } },
      ],
    });
  },
};

const accounts = {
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
    const rows = a.map((x) => ({ account: x.account, now: x.value, then: before.get(x.account) || 0, missing: x.missing.join(", ") }))
      .filter((r) => Math.abs(r.now) >= 0.005 || Math.abs(r.then) >= 0.005 || r.missing);
    for (const x of b) {
      if (!a.some((y) => y.account === x.account) && Math.abs(x.value) >= 0.005) rows.push({ account: x.account, now: 0, then: x.value, missing: "" });
    }
    if (!rows.length) return emptyTable("No accounts with a balance yet.");
    rows.sort((x, y) => Math.abs(y.now) - Math.abs(x.now));
    const signed = (v) => (Math.abs(v) < 0.005 ? "–" : m.full(v));
    return table([
      { field: "account", headerName: "Account", flex: 2, minWidth: 220, renderCell: linkCell((r) => accountUrl(ledger, r.account)) },
      { field: "now", headerName: monthName(now), flex: 1, minWidth: 120, align: "right", headerAlign: "right", valueFormatter: signed },
      { field: "then", headerName: monthName(then), flex: 1, minWidth: 120, align: "right", headerAlign: "right", valueFormatter: signed },
      { field: "change", headerName: "Change", flex: 1, minWidth: 110, align: "right", headerAlign: "right",
        valueGetter: (v, r) => r.now - r.then, valueFormatter: (v) => (Math.abs(v) < 0.005 ? "–" : m.signed(v)),
        renderCell: colorCell((r, v) => signColor(v)) },
      { field: "missing", headerName: "Not counted", flex: 1, minWidth: 110, valueFormatter: (v) => v || "",
        renderCell: colorCell(() => MUTED) },
    ], rows);
  },
};

export default {
  name: "Net worth",
  panels: [cards, chart, accounts],
};
