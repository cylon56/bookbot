// Accounts: the bank accounts and the cash of the household, its cards and loans, and its net worth. The names and the
// order are the ones of the preferences. These lists have the accounts that hold the operating currency only: accounts
// with shares, funds or points are on the page More charts.
import React from "react";
import {
  ATTENTION, Amount, BAD, Card, Cards, Empty, GOOD, INK, LookOver, MUTED, NEUTRAL, Note, Problem, addMonths,
  cachedQuery,
  canSave, centsText, dateName, dayDiff, emptyChart, emptyTable, money, monthChart, monthShort, monthsFrom, openView,
  openWallet, panel, parseCents, plural, say, str, table, unless, useSaving, useStore, useUnsaved, viewDone, ym,
} from "@kit";
import {
  ASSETS, LIABILITIES, accountBalances, balanceMonths, cashLike, filterWords, isTransfer, openAccount, startingBalances,
  thisMonth,
} from "./data";

// The cash and the card accounts now, in the order of the preferences: { cash: [...], cards: [...], way }. way: the
// money on its way between two accounts of the household. An account with no balance is left out.
async function cashAndCards(ledger, settings) {
  const all = (await accountBalances(ledger)).filter((a) => cashLike(a, ledger.ccy) && Math.abs(a.value) >= 0.005);
  const order = (by) => (a, b) => settings.order(a.account) - settings.order(b.account) || by(a, b);
  const own = (a) => a.account.startsWith(`${ASSETS}:`) && !isTransfer(a.account);
  return {
    cash: all.filter(own).sort(order((a, b) => b.value - a.value)),
    cards: all.filter((a) => a.account.startsWith(`${LIABILITIES}:`)).sort(order((a, b) => a.value - b.value)),
    way: all.filter((a) => isTransfer(a.account)),
  };
}

const sum = (list) => list.reduce((s, a) => s + a.value, 0);

// ---- The wallet ----

function Wallet({ value, name, account }) {
  return (
    <div className="bb-stack">
      <Cards>
        <Card label="Cash in your wallet" value={value} color={INK} note="What your books say"
              onOpen={() => openAccount(account, name)} />
      </Cards>
      {canSave(useStore()) ? (
        <div className="bb-row">
          <button type="button" className="bb-button" onClick={openWallet}>Fix</button>
          <span className="bb-muted">Count your cash, and say how much you have now.</span>
        </div>
      ) : null}
    </div>
  );
}

const wallet = panel({
  title: "Your wallet",
  width: "50%",
  load: async ({ ledger, settings }) => {
    const { account } = settings.cash;
    const found = (await accountBalances(ledger)).find((a) => a.account === account);
    return <Wallet value={money(ledger.ccy).full(found ? found.units[ledger.ccy] || 0 : 0)} account={account}
                   name={settings.name(account)} />;
  },
});

// ---- Net worth, and the starting balances that it needs ----

// The starting balance of one account. The person says what the bank shows today, or what is in the wallet, and the
// start is that less all that the books have since.
function StartBalance({ ledger, row }) {
  const found = useStore().settings;
  const [amount, setAmount] = React.useState("");
  const saving = useSaving({ done: (saved) => {
    say("Saved.", saved.commit);
    viewDone();
  } });
  useUnsaved(!!amount);
  if (saving.stage) return <LookOver saving={saving} />;
  const card = row.account.startsWith(`${LIABILITIES}:`);
  const purse = !!found && row.account === found.cash.account;
  const name = found ? found.name(row.account) : "it";
  const cents = parseCents(amount);
  const opening = Object.keys(ledger.accounts || {}).find((a) => /^Equity:(.*:)?Opening/.test(a));
  const equity = opening || "Equity:Opening-Balances";
  const look = () => {
    const start = (card ? -cents : cents) - row.cents;
    return saving.look({ action: "tx.add", input: {
      date: row.first, payee: "Starting balance", narration: "What was there at the start",
      postings: [{ account: row.account, amount: centsText(start) },
                 { account: equity, amount: centsText(-start) }] } });
  };
  const bankAsk = card ? "How much do you owe on it now?" : "How much is in it now?";
  const count = "Count your cash today. If you spent cash that is not in your books yet, add that first.";
  const take = "Take the number that your bank shows today, with all of its lines in your books.";
  const had = `bookbot works out what ${name} had on ${dateName(row.first)}, the first day in your books.`;
  return (
    <div className="bb-box">
      <label className="bb-label">
        <span>
          {purse ? "How much cash is in your wallet now?" : bankAsk}
        </span>
        <Amount sign={money(ledger.ccy).sign} example="1,250.00" value={amount} wrong={!!amount && cents === null}
                set={setAmount} />
      </label>
      <p className="bb-muted">
        {`${purse ? count : take} ${had}`}
      </p>
      <Problem text={saving.error} />
      <div className="bb-row bb-actions">
        <button type="button" className="bb-button bb-main" disabled={cents === null} aria-disabled={saving.working}
                onClick={look}>
          Look it over
        </button>
      </div>
    </div>
  );
}

// In the place of a net worth, while an account has no starting balance.
export function AddStarts({ missing }) {
  const store = useStore();
  const name = store.settings ? store.settings.name : String;
  const open = (row) => () => openView(`Starting balance: ${name(row.account)}`, StartBalance, { row });
  const lack = `${plural(missing.length, "account has", "accounts have")} no starting balance yet.`;
  return (
    <div className="bb-stack">
      <p><strong>Add your starting balances</strong></p>
      <p>
        {`Your net worth shows here when your books know what was in each account at the start. ${lack}`}
      </p>
      <ul className="bb-list">
        {missing.map((row) => (
          <li key={row.account} className="bb-row">
            <span className="bb-grow">{name(row.account)}</span>
            {canSave(store) ? (
              <button type="button" className="bb-button" data-opener={`start ${row.account}`} onClick={open(row)}
                      aria-label={`Add the starting balance of ${name(row.account)}`}>
                Add
              </button>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

// For a panel with a net worth in it: no such number while a starting balance is missing, and a sentence about each
// account that the number says nothing about.
export async function netWorthGuard({ ledger, settings }) {
  const { missing, other, used } = await startingBalances(ledger);
  if (missing.length) return { over: <AddStarts missing={missing} />, under: null };
  const list = (accounts) => accounts.map(settings.name).join(", ");
  const quiet = settings.accounts.map((a) => a.account).filter((a) => !used.has(a));
  const said = [quiet.length ? `Nothing is booked yet on: ${list(quiet)}.` : "",
                other.length ? `These have no starting balance: ${list(other)}.` : ""].filter(Boolean);
  return { over: null, under: said.join(" ") || null };
}

const worth = unless(panel({
  title: "Net worth",
  width: "50%",
  load: async ({ ledger }) => {
    const { net, assets, liabilities } = await balanceMonths(ledger);
    if (!net.length) return <Empty>No balances yet.</Empty>;
    const m = money(ledger.ccy);
    const last = (rows) => rows[rows.length - 1];
    return (
      <Cards>
        <Card label="Net worth" value={m.short(last(net))} color={INK}
              note={`You own ${m.short(last(assets))} and owe ${m.short(-last(liabilities))}`} />
      </Cards>
    );
  },
}), netWorthGuard);

// ---- The accounts ----

const totals = panel({
  title: "Cash and cards today",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const { cash, cards, way } = await cashAndCards(ledger, settings);
    const filter = filterWords(ledger);
    return (
      <div>
        <Cards>
          <Card label="Bank accounts and cash" value={m.short(sum(cash))} color={GOOD}
                note={`${plural(cash.length, "account")} in ${ledger.ccy}`} />
          <Card label="Owed on cards and loans" value={m.short(-sum(cards))} color={cards.length ? BAD : MUTED}
                note={plural(cards.length, "account")} />
          {way.length ? (
            <Card label="On its way" value={m.short(Math.abs(sum(way)))} color={NEUTRAL}
                  note="Between two of your accounts: one side is not in your books yet" />
          ) : null}
        </Cards>
        {filter ? <Note>{filter}</Note> : null}
      </div>
    );
  },
});

// A table of accounts. sign: 1 for cash, -1 for cards (a debt shows as a positive amount owed).
function accountTable(ledger, settings, all, sign, header, none) {
  const m = money(ledger.ccy);
  const list = all.filter((a) => !settings.hidden(a.account));
  if (!list.length) return emptyTable(all.length ? "You chose to hide these accounts. The totals count them." : none);
  const old = (day) => !!day && dayDiff(day, ledger.dateLast) > 45;
  return table([
    { field: "account", headerName: "Account", minWidth: 160, valueFormatter: (v) => settings.name(v) },
    { field: "value", headerName: header, align: "right", valueFormatter: (v) => m.full(sign * v) },
    { field: "last", headerName: "Last entry", minWidth: 120,
      valueFormatter: (v) => (v ? `${dateName(v)}${old(v) ? " (old)" : ""}` : ""),
      color: (r) => (old(r.last) ? ATTENTION : "") },
  ], list.map((a) => ({ account: a.account, value: a.value, last: a.last })),
               { open: (r) => () => openAccount(r.account, settings.name(r.account)) });
}

// A balance with no starting balance behind it is only what came and went: say so under each list and chart of them.
async function startsNote({ ledger, settings }) {
  const { missing } = await startingBalances(ledger);
  if (!missing.length) return { over: null, under: null };
  const names = missing.map((r) => settings.name(r.account)).join(", ");
  const under = `No starting balance yet: ${names}. The numbers here say only what came and went there.`;
  return { over: null, under };
}

const cashTable = unless(panel({
  title: "Bank accounts and cash",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings }) => accountTable(ledger, settings, (await cashAndCards(ledger, settings)).cash, 1,
                                                     "Balance", `No ${ledger.ccy} account with a balance yet.`),
}), startsNote);

const cardTable = unless(panel({
  title: "Cards and loans",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings }) => accountTable(ledger, settings, (await cashAndCards(ledger, settings)).cards, -1,
                                                     "Owed", "Nothing owed."),
}), startsNote);

const trend = unless(panel({
  title: "Bank, cash and what you owe, last 12 months",
  kind: "chart",
  height: "340px",
  load: async ({ ledger, settings }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const { cash, cards: owed } = await cashAndCards(ledger, settings);
    if (!cash.length && !owed.length) return emptyChart("No cash or card balances yet.");
    const cashSet = new Set(cash.map((a) => a.account));
    const cardSet = new Set(owed.map((a) => a.account));
    // The change of each account in each month, in the operating currency, added up to a balance at each month end.
    const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(number) AS n
      WHERE account ~ '^(${ASSETS}|${LIABILITIES}):' AND currency = ${str(ledger.ccy)} GROUP BY year, month, account`);
    // From the first month of these books on: before it there is nothing to show, and not a balance of 0.
    const first = rows.map((r) => ym(r.year, r.month)).sort()[0] || now;
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= first);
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
        { name: "Bank & cash", type: "line", smooth: true, symbol: "none", data: series.cash,
          lineStyle: { width: 3, color: GOOD }, itemStyle: { color: GOOD }, areaStyle: { color: GOOD, opacity: 0.08 } },
        { name: "Owed", type: "line", smooth: true, symbol: "none", data: series.owed,
          lineStyle: { width: 3, color: BAD }, itemStyle: { color: BAD } },
      ],
      extra: { color: [GOOD, BAD, NEUTRAL] },
    });
  },
}), startsNote);

export default {
  name: "Accounts",
  panels: [totals, wallet, worth, cashTable, cardTable, trend],
};
