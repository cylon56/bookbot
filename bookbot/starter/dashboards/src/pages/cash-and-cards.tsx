// Cash and cards: the accounts that hold the operating currency only. Cash is an Assets account of that kind, a card
// or a loan is a Liabilities account of that kind. Accounts with shares, funds or points are on the Net worth page.
import {
  ATTENTION, BAD, GOOD, MUTED, NEUTRAL, accountUrl, addMonths, cachedQuery, card, cardRow, colorCell, dateName,
  dayDiff, emptyChart, emptyTable, linkCell, money, monthChart, monthShort, monthsFrom, signColor, str, table, ym,
} from "@kit";
import { ASSETS, LIABILITIES, accountBalances, cashLike, thisMonth } from "./data";

// The cash and the card accounts now: { cash: [...], cards: [...] }. An account with no balance is left out.
async function cashAndCards(ledger) {
  const all = (await accountBalances(ledger)).filter((a) => cashLike(a, ledger.ccy) && Math.abs(a.value) >= 0.005);
  return {
    cash: all.filter((a) => a.account.startsWith(`${ASSETS}:`)).sort((a, b) => b.value - a.value),
    cards: all.filter((a) => a.account.startsWith(`${LIABILITIES}:`)).sort((a, b) => a.value - b.value),
  };
}

const sum = (list) => list.reduce((s, a) => s + a.value, 0);

const cards = {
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
      card({ label: "Cash less what you owe", value: m.short(left), color: signColor(left), note: "What is left if you paid all of it today" }),
    );
  },
};

// A table of accounts. sign: 1 for cash, -1 for cards (a debt shows as a positive amount owed).
function accountTable(ledger, list, sign, header, none) {
  const m = money(ledger.ccy);
  if (!list.length) return emptyTable(none);
  return table([
    { field: "account", headerName: "Account", flex: 2, minWidth: 200, renderCell: linkCell((r) => accountUrl(ledger, r.account)) },
    { field: "value", headerName: header, flex: 1, minWidth: 110, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(sign * v) },
    { field: "last", headerName: "Last entry", flex: 1, minWidth: 120, valueFormatter: (v) => (v ? dateName(v) : ""),
      renderCell: colorCell((r) => (r.last && dayDiff(r.last, ledger.dateLast) > 45 ? ATTENTION : "")) },
  ], list.map((a) => ({ account: a.account, value: a.value, last: a.last })));
}

const cashTable = {
  title: "Cash accounts",
  kind: "table",
  height: "auto",
  width: "50%",
  spec: async ({ ledger }) => accountTable(ledger, (await cashAndCards(ledger)).cash, 1, "Balance", `No ${ledger.ccy} account with a balance yet.`),
};

const cardTable = {
  title: "Cards and loans",
  kind: "table",
  height: "auto",
  width: "50%",
  spec: async ({ ledger }) => accountTable(ledger, (await cashAndCards(ledger)).cards, -1, "Owed", "Nothing owed."),
};

const trend = {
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
    // The change of each account in each month, in the operating currency, added up to a balance at each month end.
    const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(number) AS n
      WHERE account ~ '^(${ASSETS}|${LIABILITIES}):' AND currency = ${str(ledger.ccy)} GROUP BY year, month, account`);
    const changes = new Map();
    for (const r of rows) {
      const side = cashSet.has(r.account) ? "cash" : cardSet.has(r.account) ? "owed" : null;
      if (!side) continue;
      const key = ym(r.year, r.month) < months[0] ? "start" : ym(r.year, r.month);
      if (!changes.has(key)) changes.set(key, { cash: 0, owed: 0 });
      changes.get(key)[side] += r.n;
    }
    const running = { ...(changes.get("start") || { cash: 0, owed: 0 }) };
    const series = { cash: [], owed: [] };
    for (const month of months) {
      const c = changes.get(month);
      if (c) { running.cash += c.cash; running.owed += c.owed; }
      series.cash.push(running.cash);
      series.owed.push(-running.owed);
    }
    return monthChart({
      months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short,
      series: [
        { name: "Cash", type: "line", smooth: true, symbol: "none", data: series.cash,
          lineStyle: { width: 3, color: GOOD }, itemStyle: { color: GOOD }, areaStyle: { color: GOOD, opacity: 0.08 } },
        { name: "Owed", type: "line", smooth: true, symbol: "none", data: series.owed,
          lineStyle: { width: 3, color: BAD }, itemStyle: { color: BAD } },
      ],
      extra: { color: [GOOD, BAD, NEUTRAL] },
    });
  },
};

export default {
  name: "Cash and cards",
  panels: [cards, cashTable, cardTable, trend],
};
