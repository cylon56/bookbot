// The choices and the shared queries of the starter pages. The pages use no account name of their own: they work by
// the four roots below and the operating currency of the ledger (option "operating_currency", the first one).
//
// Other commodities (shares, funds, crypto, points):
//   balances (net worth, cash, cards): each commodity is valued in the operating currency at the last price on or
//     before the end of each month (a "price" entry, either way round). A commodity with no such price is left out,
//     and the Net worth page names it.
//   income and expenses: each posting is converted at the price of its own date (BQL convert). A posting in a
//     commodity with no price is left out (for example vacation hours).
import { amountIn, cachedQuery, monthEnd, monthOf, monthsFrom, once, str, ym } from "@kit";

// ---- Choices: change them here ----

export const ASSETS = "Assets";
export const LIABILITIES = "Liabilities";
export const INCOME = "Income";
export const EXPENSES = "Expenses";

// Expenses that count as expenses but not as spending (the Spending page and the spending cards). Taxes are a large
// part of the expenses of a gross pay, and a person does not choose them month by month.
export const NOT_SPENDING = "^Expenses:Taxes(:|$)";

// A line waits for a decision when its transaction has the flag "!" or it posts to one of these accounts (a
// connector posts there when no rule decides the category).
export const WAITING_FLAG = "!";
export const UNCATEGORIZED = "^(Expenses|Income):Uncategorized(:|$)";

// How many category series a chart shows. The rest is "Other".
export const TOP_CATEGORIES = 8;

// ---- Helpers ----

const notSpending = new RegExp(NOT_SPENDING);
export const isSpending = (account) => account.startsWith(`${EXPENSES}:`) && !notSpending.test(account);

// The category of an expense or income account: its second part ("Expenses:Food:Groceries" gives "Food").
export const category = (account) => String(account).split(":")[1] || String(account);

// The month of the newest data (the last transaction or price that Fava's filter keeps): "this month" of the pages.
export const thisMonth = (ledger) => monthOf(ledger.dateLast);

// ---- A book with no transaction yet ----

// fava-dashboards asks Fava for the dates of the book (v2_ledger) before it runs a panel. For a book with no
// transaction the answer is an error, "no transactions found", and the whole page would be that one red line. It
// runs this file first, so the answer can be a book that begins and ends today: each panel then says in its own
// words that there is nothing yet. Every other request, and every other error, goes through as it is.
export const NOTHING_YET = "No transactions yet. Import your first statement to see your numbers here.";
const NO_TRANSACTIONS = "no transactions found";

async function emptyLedger(send, url) {
  const answer = await send(new URL("../../api/ledger_data", url));
  const currencies = (await answer.json()).data.options.operating_currency;
  const now = new Date();
  const today = `${ym(now.getFullYear(), now.getMonth() + 1)}-${String(now.getDate()).padStart(2, "0")}`;
  return { dateFirst: today, dateLast: today, filterFirst: null, filterLast: null, operatingCurrencies: currencies,
           ccy: currencies[0], accounts: {}, commodities: {} };
}

function answerForAnEmptyBook() {
  const send = globalThis.fetch;
  if (typeof send !== "function" || send.answersForAnEmptyBook) return; // Once for each page of the browser.
  const fetchOrEmpty = async (input, init) => {
    const response = await send(input, init);
    if (response.ok) return response;
    try {
      const url = new URL(typeof input === "string" ? input : input.url || input, window.location.href);
      if (!url.pathname.endsWith("/extension/FavaDashboards/v2_ledger")) return response;
      if ((await response.clone().json()).error !== NO_TRANSACTIONS) return response;
      return Response.json({ success: true, data: { ledgerData: await emptyLedger(send, url) } });
    } catch (e) {
      return response; // The error of Fava, as it was.
    }
  };
  fetchOrEmpty.answersForAnEmptyBook = true;
  globalThis.fetch = fetchOrEmpty;
}
answerForAnEmptyBook();

const BALANCE_ACCOUNTS = `account ~ '^(${ASSETS}|${LIABILITIES}):'`;

// ---- Prices ----

// The prices in the operating currency: currency -> [[month, price at the end of that month], ...], oldest first.
// A price of the operating currency in another currency ("1 USD = 0.9 EUR") counts the other way round.
export const priceTable = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger,
    "SELECT currency, year(date) AS y, month(date) AS m, last(amount) AS p FROM #prices GROUP BY currency, y, m");
  const direct = new Map();
  const inverse = new Map();
  for (const r of rows) {
    const p = r.p;
    if (!p || typeof p.number !== "number" || !p.number) continue;
    const month = ym(r.y, r.m);
    if (p.currency === ccy && r.currency !== ccy) direct.set(`${r.currency}|${month}`, [r.currency, month, p.number]);
    else if (r.currency === ccy && p.currency !== ccy) inverse.set(`${p.currency}|${month}`, [p.currency, month, 1 / p.number]);
  }
  const table = new Map();
  for (const [key, item] of [...inverse, ...direct]) table.set(key, item); // A direct price wins.
  const out = new Map();
  for (const [currency, month, price] of table.values()) {
    if (!out.has(currency)) out.set(currency, []);
    out.get(currency).push([month, price]);
  }
  for (const list of out.values()) list.sort((a, b) => (a[0] < b[0] ? -1 : 1));
  return out;
});

// The price of a currency at the end of a month (the last one on or before it), or null.
function priceAt(prices, currency, month) {
  const list = prices.get(currency);
  if (!list) return null;
  let found = null;
  for (const [m, p] of list) {
    if (m > month) break;
    found = p;
  }
  return found;
}

// The value of some units ({ currency: number }) at the end of a month. missing gets the currencies with no price.
export function valueAt(units, month, prices, ccy, missing = new Set()) {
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

// ---- Balances ----

// Assets, liabilities and net worth at the end of each month, from the first month with a balance to this month.
// { months, assets, liabilities, net, missing }: liabilities are negative (as in the ledger). missing: the
// currencies held at the end with no price.
export const balanceMonths = once(async (ledger) => {
  const ccy = ledger.ccy;
  const [rows, prices] = await Promise.all([
    cachedQuery(ledger, `SELECT year, month, root(account, 1) AS root, currency, sum(number) AS n
      WHERE ${BALANCE_ACCOUNTS} GROUP BY year, month, root, currency`),
    priceTable(ledger),
  ]);
  const changes = new Map();
  for (const r of rows) {
    const month = ym(r.year, r.month);
    if (!changes.has(month)) changes.set(month, []);
    changes.get(month).push(r);
  }
  const known = [...changes.keys()].sort();
  const out = { months: [], assets: [], liabilities: [], net: [], missing: [] };
  if (!known.length) return out;
  const units = { [ASSETS]: {}, [LIABILITIES]: {} };
  let missing = new Set();
  for (const month of monthsFrom(known[0], thisMonth(ledger))) {
    for (const r of changes.get(month) || []) {
      const side = units[r.root];
      if (side) side[r.currency] = (side[r.currency] || 0) + r.n;
    }
    missing = new Set();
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

// The balance of each Assets and Liabilities account at the end of a month (default: this month).
// [{ account, units, value, missing, last }]: value in the operating currency, missing the currencies with no price,
// last the date of the newest posting.
export const accountBalances = once(async (ledger, month = null) => {
  const ccy = ledger.ccy;
  const upto = month || thisMonth(ledger);
  const [rows, prices] = await Promise.all([
    cachedQuery(ledger, `SELECT account, currency, sum(number) AS n, max(date) AS last
      WHERE ${BALANCE_ACCOUNTS} AND date <= ${monthEnd(upto)} GROUP BY account, currency`),
    priceTable(ledger),
  ]);
  const byAccount = new Map();
  for (const r of rows) {
    if (!byAccount.has(r.account)) byAccount.set(r.account, { account: r.account, units: {}, last: r.last });
    const a = byAccount.get(r.account);
    a.units[r.currency] = (a.units[r.currency] || 0) + r.n;
    if (r.last > a.last) a.last = r.last;
  }
  return [...byAccount.values()].map((a) => {
    const missing = new Set();
    return { ...a, value: valueAt(a.units, upto, prices, ccy, missing), missing: [...missing].sort() };
  }).sort((a, b) => (a.account < b.account ? -1 : 1));
});

// True when an account holds the operating currency only (no shares, no points): a cash account or a card.
export const cashLike = (a, ccy) => Object.entries(a.units).every(([c, n]) => c === ccy || Math.abs(n) < 1e-9);

// ---- Income and expenses ----

// Income and expense postings by month and account, in the operating currency (converted at the date of each posting).
// [{ month, account, value }]: income is negative, as in the ledger.
export const flowRows = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(convert(position, ${str(ccy)}, date)) AS v
    WHERE account ~ '^(${INCOME}|${EXPENSES}):' GROUP BY year, month, account`);
  return rows.map((r) => ({ month: ym(r.year, r.month), account: r.account, value: amountIn(r.v, ccy) }))
    .filter((r) => Math.abs(r.value) >= 0.005);
});

// The totals of each month of a list: { month: { income, expenses, spending } }, all positive when normal.
export function monthTotals(rows, months) {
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

// The spending of each category in some months: [{ category, value }], the largest first.
export function spendingByCategory(rows, months) {
  const keep = new Set(months);
  const sums = new Map();
  for (const r of rows) {
    if (!keep.has(r.month) || !isSpending(r.account)) continue;
    const c = category(r.account);
    sums.set(c, (sums.get(c) || 0) + r.value);
  }
  return [...sums].map(([category, value]) => ({ category, value })).sort((a, b) => b.value - a.value);
}

// The single expense postings of one month, the largest first (spending only). [{ entry, date, payee, narration,
// account, amount }]: entry is the transaction id. Two postings of one transaction are two rows.
export const largestExpenses = once(async (ledger, month, limit) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT id, date, payee, narration, account,
      number(convert(position, ${str(ccy)}, date)) AS amount
    WHERE account ~ '^${EXPENSES}:' AND NOT account ~ ${str(NOT_SPENDING)}
      AND currency(convert(position, ${str(ccy)}, date)) = ${str(ccy)}
      AND date >= ${month}-01 AND date <= ${monthEnd(month)}
    ORDER BY amount DESC LIMIT ${Number(limit)}`);
  return rows.map(({ id, ...r }) => ({ ...r, entry: id, payee: r.payee || "", narration: r.narration || "" }));
});

// ---- Lines that wait for a decision ----

// One row for each transaction that waits: [{ entry, date, flag, payee, narration, accounts, categories, amount }].
// amount: the money in (+) or out (−) of the bank and card side, in the operating currency.
export const waitingLines = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT id, date, flag, payee, narration, account,
      number(convert(position, ${str(ccy)}, date)) AS n, currency(convert(position, ${str(ccy)}, date)) AS c
    WHERE flag = ${str(WAITING_FLAG)} OR id IN (SELECT id WHERE account ~ ${str(UNCATEGORIZED)})
    ORDER BY date DESC`);
  const byId = new Map();
  for (const r of rows) {
    if (!byId.has(r.id)) {
      byId.set(r.id, { entry: r.id, date: r.date, flag: r.flag, payee: r.payee || "", narration: r.narration || "",
                       postings: [] });
    }
    byId.get(r.id).postings.push(r);
  }
  const isFlow = (a) => a.startsWith(`${INCOME}:`) || a.startsWith(`${EXPENSES}:`);
  return [...byId.values()].map((e) => {
    const flows = e.postings.filter((p) => isFlow(p.account));
    const sides = e.postings.filter((p) => !isFlow(p.account));
    const inCcy = (list) => list.filter((p) => p.c === ccy).reduce((s, p) => s + p.n, 0);
    return {
      entry: e.entry, date: e.date, flag: e.flag, payee: e.payee, narration: e.narration,
      accounts: [...new Set(sides.map((p) => p.account))].join(", "),
      categories: [...new Set(flows.map((p) => p.account))].join(", "),
      amount: flows.length ? -inCcy(flows) : inCcy(sides),
    };
  });
});

// The totals of the Uncategorized accounts: [{ account, value }] (income negative, as in the ledger).
export const uncategorizedTotals = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT account, sum(convert(position, ${str(ccy)}, date)) AS v
    WHERE account ~ ${str(UNCATEGORIZED)} GROUP BY account`);
  return rows.map((r) => ({ account: r.account, value: amountIn(r.v, ccy) }));
});

// The date of the newest transaction, or "" when there is none.
export const newestEntry = once(async (ledger) => {
  const rows = await cachedQuery(ledger, "SELECT max(date) AS d");
  return (rows[0] && rows[0].d) || "";
});
