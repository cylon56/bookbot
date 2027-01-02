// The choices and the shared queries of the starter pages. The pages use no account name of their own: they work by
// the four roots below and the operating currency of the ledger (option "operating_currency", the first one).
//
// Other commodities (shares, funds, crypto, points):
//   balances (net worth, cash, cards): each commodity is valued in the operating currency at the last price on or
//     before the end of each month (a "price" entry, either way round). A commodity with no such price is left out,
//     and the Net worth page names it.
//   income and expenses: each posting is converted at the price of its own date (BQL convert). A posting in a
//     commodity with no price is left out (for example vacation hours).
import {
  amountIn, cachedQuery, dateName, monthEnd, monthName, monthOf, monthsFrom, once, openList, str, toCents, wholeBook,
  ym,
} from "@kit";

// ---- Choices: change them here ----

export const ASSETS = "Assets";
export const LIABILITIES = "Liabilities";
export const INCOME = "Income";
export const EXPENSES = "Expenses";

// The accounts of taxes. One setting (view.spending_includes_taxes of dashboard-prefs.yaml) says for every page if
// they count as spending. Each total says which way it counts (taxWords).
export const TAXES = "^Expenses:Taxes(:|$)";

// A line waits for a decision when its transaction has the flag "!" or it posts to one of these accounts (a
// connector posts there when no rule decides the category). The same rule as bookbot.bean.is_waiting.
export const WAITING_FLAG = "!";
export const UNCATEGORIZED = "^((Expenses|Income):Uncategorized(:.*)?|.*:Uncategorized)$";

// How many category series a chart shows. The rest is "Other".
export const TOP_CATEGORIES = 8;

// ---- Helpers ----

const taxes = new RegExp(TAXES);
const uncategorized = new RegExp(UNCATEGORIZED);
export const isTax = (account) => taxes.test(account);
export const isUncategorized = (account) => uncategorized.test(account);
export const isFlow = (account) => account.startsWith(`${INCOME}:`) || account.startsWith(`${EXPENSES}:`);

// True for an account of spending. withTaxes: settings.taxes.
export const isSpending = (account, withTaxes) => account.startsWith(`${EXPENSES}:`) && (withTaxes || !isTax(account));

// What a total of spending says about taxes.
export const taxWords = (withTaxes) => (withTaxes ? "Taxes included" : "Taxes not counted");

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
    const response = await send(input, init); // Of the household server this one is no error for the browser (200).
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
    const [of, into] = [r.currency, p.currency];
    if (into === ccy && of !== ccy) direct.set(`${of}|${month}`, [of, month, p.number]);
    else if (of === ccy && into !== ccy) inverse.set(`${into}|${month}`, [into, month, 1 / p.number]);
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

// A transfer account: money on its way from one account of the household to another. It is no account of a bank.
export const isTransfer = (account) => account.startsWith(`${ASSETS}:Transfers:`);

// What a net worth needs: what was in each account on its first day. Without it, a balance says only what came and went
// since. An account has a starting balance when an entry books it against an account for opening balances, or against
// any Equity account on its first day. A wallet that was counted has one too. The answer is of the whole book, whatever
// days the address of the page names: Fava puts a balance of its own at the start of a filter.
//   missing: [{ account, first, cents }], the bank, cash and card accounts with no starting balance: the first day with
//            an entry, and the sum of all entries
//   other:   accounts with none that hold something else than the operating currency (shares, for example)
//   used:    each account that has an entry
// An account with no entry, and a closed one with nothing left in it, change no net worth.
export const startingBalances = once(async (ledger) => {
  const [rows, first, named] = await Promise.all([
    wholeBook(`SELECT account, close_date(account) AS closed, currency, sum(number) AS n, min(date) AS day
      WHERE ${BALANCE_ACCOUNTS} GROUP BY account, closed, currency`),
    wholeBook(`SELECT account, min(date) AS day WHERE ${BALANCE_ACCOUNTS} AND has_account('^Equity:')
      GROUP BY account`),
    wholeBook(`SELECT account, payee, count(*) AS n WHERE ${BALANCE_ACCOUNTS}
      AND (has_account('^Equity:(.*:)?Opening') OR payee = 'Cash count') GROUP BY account, payee`),
  ]);
  const starts = (r) => r.payee !== "Cash count" || r.account.startsWith(`${ASSETS}:Cash`);
  const known = new Set(named.filter(starts).map((r) => r.account));
  const equity = new Map(first.map((r) => [r.account, String(r.day)]));
  const accounts = new Map();
  for (const r of rows) {
    const a = accounts.get(r.account) || { account: r.account, first: String(r.day), units: {}, closed: !!r.closed };
    a.units[r.currency] = (a.units[r.currency] || 0) + r.n;
    if (String(r.day) < a.first) a.first = String(r.day);
    accounts.set(r.account, a);
  }
  const out = { missing: [], other: [], used: new Set(accounts.keys()) };
  for (const a of [...accounts.values()].sort((x, y) => (x.account < y.account ? -1 : 1))) {
    const empty = Object.values(a.units).every((n) => Math.abs(n) < 0.005);
    const started = known.has(a.account) || (equity.get(a.account) || "9999") <= a.first;
    if (isTransfer(a.account) || started || (a.closed && empty)) continue;
    if (cashLike(a, ledger.ccy)) {
      out.missing.push({ account: a.account, first: a.first, cents: toCents(a.units[ledger.ccy] || 0) });
    } else out.other.push(a.account);
  }
  return out;
});

// ---- Income and expenses ----

// Income and expense postings by month and account, in the operating currency (converted at the date of each posting).
// [{ month, account, value }]: income is negative, as in the ledger.
export const flowRows = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(convert(position, ${str(ccy)}, date)) AS v
    WHERE account ~ '^(${INCOME}|${EXPENSES}):' GROUP BY year, month, account`);
  const flows = rows.map((r) => ({ month: ym(r.year, r.month), account: r.account, value: amountIn(r.v, ccy) }));
  return flows.filter((r) => Math.abs(r.value) >= 0.005);
});

// The totals of each month of a list: { month: { income, expenses, spending } }, all positive when normal. expenses is
// all that went out, so income less expenses is what is left. spending is without taxes when withTaxes is false.
export function monthTotals(rows, months, withTaxes) {
  const out = Object.fromEntries(months.map((m) => [m, { income: 0, expenses: 0, spending: 0 }]));
  for (const r of rows) {
    const t = out[r.month];
    if (!t) continue;
    if (r.account.startsWith(`${INCOME}:`)) t.income -= r.value;
    else {
      t.expenses += r.value;
      if (isSpending(r.account, withTaxes)) t.spending += r.value;
    }
  }
  return out;
}

// The spending of each category in some months: [{ category, value }], the largest first.
export function spendingByCategory(rows, months, withTaxes) {
  const keep = new Set(months);
  const sums = new Map();
  for (const r of rows) {
    if (!keep.has(r.month) || !isSpending(r.account, withTaxes)) continue;
    const c = category(r.account);
    sums.set(c, (sums.get(c) || 0) + r.value);
  }
  return [...sums].map(([category, value]) => ({ category, value })).sort((a, b) => b.value - a.value);
}

// ---- Transactions ----

// Each transaction from one day to another (no days: all of them), the newest first:
//   { entry, date, flag, payee, narration, name, file, line, importId, bankText, waiting, split, amount, kind,
//     postings: [{ account, cents, number, currency }], paid: [accounts], categories: [accounts] }
// entry is the id that Fava gives it. amount: whole cents in the operating currency, less than 0 for money out. kind:
// "in", "out", or "moved" for a transfer between two accounts of the household (its amount has no side then).
// cents is null for a posting with no price in the operating currency.
export const transactions = once(async (ledger, from = "", to = "") => {
  const ccy = str(ledger.ccy);
  const days = [from && `date >= ${from}`, to && `date <= ${to}`].filter(Boolean).join(" AND ");
  const rows = await cachedQuery(ledger, `SELECT id, date, flag, payee, narration, account, number, currency,
      number(convert(position, ${ccy}, date)) AS n, currency(convert(position, ${ccy}, date)) AS c,
      entry_meta('filename') AS file, entry_meta('lineno') AS line, entry_meta('import-id') AS import_id,
      entry_meta('bank-payee') AS bank_payee, entry_meta('raw-description') AS raw ${days && `WHERE ${days}`}`);
  const byId = new Map();
  for (const r of rows) {
    if (!byId.has(r.id)) byId.set(r.id, { ...r, postings: [] });
    byId.get(r.id).postings.push({ account: String(r.account), cents: r.c === ledger.ccy ? toCents(r.n) : null,
                                   number: r.number, currency: r.currency || "" });
  }
  const order = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  const newestFirst = (a, b) => order(b.date, a.date) || order(b.file, a.file) || b.line - a.line;
  return [...byId.values()].map(oneTransaction).sort(newestFirst);
});

const sumOf = (postings) => postings.reduce((s, p) => s + (p.cents || 0), 0);

function oneTransaction(e) {
  const flows = e.postings.filter((p) => isFlow(p.account));
  const sides = e.postings.filter((p) => !isFlow(p.account));
  const names = (list) => [...new Set(list.map((p) => p.account))];
  const amount = flows.length ? -sumOf(flows) : sumOf(sides.filter((p) => p.cents < 0));
  const text = (v) => String(v ?? "");
  const from = flows.length ? sides : sides.filter((p) => p.cents < 0);
  const into = flows.length ? flows : sides.filter((p) => !(p.cents < 0));
  return {
    entry: e.id, date: text(e.date), flag: text(e.flag), payee: text(e.payee), narration: text(e.narration),
    name: text(e.payee) || text(e.narration) || "No name", file: text(e.file), line: Number(e.line) || 0,
    importId: text(e.import_id), bankText: e.import_id ? text(e.bank_payee) || text(e.payee)
        || text(e.raw || e.narration) : "",
    waiting: e.flag === WAITING_FLAG || e.postings.some((p) => isUncategorized(p.account)),
    split: names(into).length > 1, kind: !flows.length ? "moved" : amount < 0 ? "out" : "in", amount,
    postings: e.postings, paid: names(from), categories: names(into),
  };
}

// The transactions with a posting that `wanted` takes, each with `part`: the cents of those postings, less than 0 for
// money out. A split bill counts here with its part of that category only.
export function withPart(rows, wanted) {
  return rows.map((t) => {
    const found = t.postings.filter((p) => wanted(p, t));
    if (!found.length) return null;
    return { ...t, part: found.every((p) => isFlow(p.account)) ? -sumOf(found) : sumOf(found) };
  }).filter(Boolean);
}

// Open the dialog with the transactions of some days that have such a posting.
export const openPostings = (title, { from = "", to = "" }, wanted, more = {}) => {
  const load = async (ledger) => withPart(await transactions(ledger, from, to), wanted);
  return openList(title, load, more);
};

// Open the dialog with the transactions of one account.
export const openAccount = (account, name) =>
  openPostings(name, {}, (p) => p.account === account, { account });

// "2026-11" and "2026" as a period: { id, from, to, name }.
export function periodOf(id) {
  const month = /^\d{4}-(0[1-9]|1[0-2])$/.test(id);
  return { id, from: month ? `${id}-01` : `${id}-01-01`, to: month ? monthEnd(id) : `${id}-12-31`,
           name: month ? monthName(id) : id };
}

// The words for the time filter of Fava, when the address has one: the numbers are of those days only.
export const filterWords = (ledger) => {
  if (!ledger.filterFirst || !ledger.filterLast) return "";
  const [first, last] = [ledger.filterFirst, ledger.filterLast].map((day) => dateName(String(day)));
  return `Only ${first} to ${last}, as the address of this page says.`;
};

// The single expense postings of one month, the largest first (spending only). [{ entry, date, payee, narration,
// account, amount, tx }]: tx is the whole transaction. Two postings of one transaction are two rows.
export const largestExpenses = once(async (ledger, month, limit, withTaxes) => {
  const { from, to } = periodOf(month);
  const spent = (tx) => tx.postings.filter((p) => p.cents !== null && isSpending(p.account, withTaxes));
  const oldestFirst = (await transactions(ledger, from, to)).slice().reverse();
  const rows = oldestFirst.flatMap((tx) => spent(tx)
    .map((p) => ({ entry: tx.entry, date: tx.date, payee: tx.payee, narration: tx.narration, account: p.account,
                   cents: p.cents, amount: p.cents / 100, tx })));
  return rows.sort((a, b) => b.cents - a.cents).slice(0, limit);
});

// ---- Lines that wait for a decision ----

// The transactions that wait, the newest first.
export const waitingLines = once(async (ledger) => (await transactions(ledger)).filter((t) => t.waiting));

// Count of transactions that wait, without scanning every historical posting.
export const waitingCount = once(async (ledger) => {
  const cond = `flag = ${str(WAITING_FLAG)} OR account ~ ${str(UNCATEGORIZED)}`;
  const rows = await cachedQuery(ledger, `SELECT DISTINCT id WHERE ${cond}`);
  return rows.length;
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
