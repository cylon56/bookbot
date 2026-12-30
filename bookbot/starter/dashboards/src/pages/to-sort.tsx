// To sort: every line that waits for a decision, by store, the largest group first. The person says what each store or
// each line was, looks all of it over one time, and saves it as one change of the history. One Undo takes it back.
//
// The lines and their number come from bookbot (/_bookbot/waiting), so no filter in the address takes a line away. With
// nobody to ask, the page shows the lines that Fava has, and has no button.
//
// What is chosen and not saved is in `kept`, on the window: it is still there after a change of the tab, and also when
// fava-dashboards runs this file again. The browser asks before it loads the page again (leaving).
import React from "react";
import {
  ATTENTION, BankText, Card, Cards, CashQuestion, Empty, GOOD, LookOver, MUTED, Note, Picker, SplitEditor, TxTable,
  allWaiting,
  canSave, centsText, dateName, groupStep, keepSplit, lastSplit, leaf, money, openTx, openView, panel, plural, saved,
  say, session, splitParts, splitProblem, sumCents, toCents, useLoaded, useSaving, useStore, viewDone,
} from "@kit";
import { ASSETS, LIABILITIES, filterWords, waitingLines } from "./data";

const MOST = 200; // The rows of one save (bookbot.edit.ops, PLAN_MAX).
const PAGE = 25; // The stores, and the lines of a store, at first and with each "Show more".
const WHOLE = 10000; // 100.00%: the parts of several lines with other amounts are percents.
const TRANSFERS = "Assets:Transfers:"; // Money on its way from one account of the household to another.

// ---- What is chosen ----

// A choice of a line, by its key. One of:
//   { category }              a category, or a transfer account
//   { settle, category }      what became of the cash of a withdrawal: "wallet", "spent" or "untracked"
//   { rows, percent }         the parts of a split, as the person types them
//   { move, other }           "card" or "own", and the other account of the household ("" while it is not chosen)
//   { notCash }               the words of the bank misled bookbot: no question about cash
//   { skip }                  not now: the line stays waiting
const page = typeof window === "undefined" ? {} : window;
const kept = (page.bookbotToSort ??= { choices: new Map(), made: [], gone: 0, saved: new Set(), version: 0,
                                       listeners: new Set(), leaving: null });
const subscribe = (listener) => {
  kept.listeners.add(listener);
  return () => kept.listeners.delete(listener);
};
const useKept = () => React.useSyncExternalStore(subscribe, () => kept.version);

// True when a choice says where a line goes, so that losing it loses work. notCash alone, or a skip, says nothing yet.
const chosen = (c) => !c.skip && Boolean(c.category || c.settle || c.rows || c.move);

function changed() {
  kept.version += 1;
  const open = [...kept.choices.values()].some(chosen);
  if (open && !kept.leaving && page.addEventListener) {
    kept.leaving = (e) => e.preventDefault(); // The browser asks before the page goes away.
    page.addEventListener("beforeunload", kept.leaving);
  } else if (!open && kept.leaving) {
    page.removeEventListener("beforeunload", kept.leaving);
    kept.leaving = null;
  }
  for (const listener of [...kept.listeners]) listener();
}

function choose(lines, choice) {
  for (const e of lines) {
    if (choice) kept.choices.set(e.key, choice);
    else kept.choices.delete(e.key);
  }
  changed();
}

// Each line with a key that stays the same while the line waits: the id of the import, else what the line says. (Its
// tx_id changes when a line above it changes.) Two lines that say the same are told apart by their order.
export function keyed(items) {
  const seen = new Map();
  return items.map((e) => {
    const own = JSON.stringify(e.import_id ? [e.import_id] : [e.date, e.payee, e.narration, e.account, e.amount]);
    const place = seen.get(own) || 0;
    seen.set(own, place + 1);
    return { ...e, own, place, key: `${own} ${place}` };
  });
}

// The lines of now. A choice for a line that does not wait any more goes away, and the page says so. The others stay.
function prune(lines) {
  const there = new Set(lines.map((e) => e.key));
  const lost = [...kept.choices].filter(([key]) => !there.has(key));
  if (!lost.length && !kept.saved.size) return;
  for (const [key] of lost) kept.choices.delete(key);
  kept.gone += lost.filter(([, c]) => chosen(c)).length;
  kept.saved.clear();
  changed();
}

// After a save. Of lines that say the same, the ones that are left move up in their order, and so do their choices.
function finish(lines) {
  const done = new Set(lines.map((e) => e.key));
  const left = new Map();
  for (const [key, choice] of kept.choices) {
    if (done.has(key)) continue;
    const cut = key.lastIndexOf(" ");
    const own = key.slice(0, cut);
    const place = Number(key.slice(cut + 1));
    left.set(`${own} ${place - lines.filter((e) => e.own === own && e.place < place).length}`, choice);
  }
  kept.choices = left;
  kept.gone = 0;
  kept.saved = done; // They do not show while the page loads the lines again.
  changed();
}

// The lines that wait: { lines, stores, total }. lines is null when there is nobody to ask, and when bookbot could not
// say it (why): then the page shows the lines of Fava.
async function loadLines() {
  if ((await session()) === "none") return { lines: null, why: "" };
  try {
    const got = await allWaiting();
    const lines = keyed(got.items);
    prune(lines);
    return { lines, stores: got.stores, total: got.total, why: "" };
  } catch (e) {
    return { lines: null, why: e.message };
  }
}

// ---- From a choice to a row of the plan ----

const sizeOf = (e) => Math.abs(toCents(e.amount) || 0);
const nameIn = (e) => e.payee || e.narration || "No name";

// The parts of an amount from percents (whole hundredths of a percent, 10000 in all): whole cents that add up to the
// amount. The cents that are left go to the parts that lost the most.
export function shareOf(cents, parts) {
  const exact = parts.map((p) => BigInt(cents) * BigInt(p.cents));
  const out = parts.map((p, i) => ({ category: p.category, cents: Number(exact[i] / BigInt(WHOLE)) }));
  const lost = exact.map((n, i) => [Number(n % BigInt(WHOLE)), i]).sort((a, b) => b[0] - a[0] || a[1] - b[1]);
  for (let left = cents - sumCents(out.map((p) => p.cents)), k = 0; left > 0; left -= 1, k += 1) {
    out[lost[k][1]].cents += 1;
  }
  return out.filter((p) => p.cents);
}

const totalOf = (e, choice) => (choice.percent ? WHOLE : sizeOf(e));
const partsOf = (e, choice) => {
  if (choice.percent) return shareOf(sizeOf(e), splitParts(choice.rows, WHOLE));
  return splitParts(choice.rows, sizeOf(e));
};

export function isReady(e, choice) {
  if (e.problem || !choice || choice.skip) return false;
  if (choice.rows) return !splitProblem(choice.rows, totalOf(e, choice));
  return choice.move ? !!choice.other : !!choice.category;
}

// The other side of a payment between two accounts of the household, when the books have it: { account, date, ... }.
const otherSide = (e, other) => e.other_sides.find((s) => s.account === other) || null;

// The transfer account that the money passes through. Both sides must meet in the same one: the one that the other side
// has already, else the one that the name fits, else a new one.
const WAYS = { card: [/card|payment/i, `${TRANSFERS}Card-Payments`],
               own: [/own|internal|between|bank|saving/i, `${TRANSFERS}Own-Accounts`] };
export function wayOf(e, { move, other }, transfers) {
  const side = otherSide(e, other);
  if (side && side.via) return side.via;
  const open = transfers.map((t) => t.account).filter((a) => a.startsWith(TRANSFERS));
  const [fits, fresh] = WAYS[move];
  return open.find((a) => fits.test(leaf(a))) || (move === "card" && open.length === 1 ? open[0] : fresh);
}

// One row of plan.apply. It says what the person saw (was, waiting): bookbot refuses it when somebody sorted the line
// in the meantime.
export function editOf(e, choice, transfers) {
  const edit = { ...(e.import_id ? { import_id: e.import_id } : { tx_id: e.tx_id }),
                 was: { date: e.date, amount: e.amount }, waiting: true };
  const category = choice.move ? wayOf(e, choice, transfers) : choice.category;
  const parts = choice.rows ? partsOf(e, choice) : [{ category, cents: sizeOf(e) }];
  if (parts.length > 1 || e.postings.length > 2) {
    return { ...edit, splits: parts.map((p) => ({ category: p.category, amount: centsText(p.cents) })) };
  }
  return { ...edit, category: parts[0].category, ...(choice.settle ? { settle: choice.settle } : {}) };
}

// The first lines that are ready, as one plan of at most `most` rows (a new category is a row too): { input, taken,
// fresh, rest }. taken: the lines, in the order of the edits. rest: how many ready lines stay for the next save.
export function batchOf(lines, choices, found, made, most = MOST) {
  const ready = lines.filter((e) => isReady(e, choices.get(e.key)));
  const known = new Set([...found.categories, ...found.transfers].map((c) => c.account));
  const fresh = new Set();
  const edits = [];
  for (const e of ready) {
    const edit = editOf(e, choices.get(e.key), found.transfers);
    // A withdrawal opens its own account. Any other account that the books do not have is a row of the plan.
    const wanted = edit.settle ? [] : edit.splits ? edit.splits.map((p) => p.category) : [edit.category];
    const opens = (a) => made.some((c) => c.account === a) || a.startsWith(TRANSFERS);
    const more = [...new Set(wanted)].filter((a) => !known.has(a) && !fresh.has(a) && opens(a));
    if (edits.length + 1 + fresh.size + more.length > most) break;
    more.forEach((a) => fresh.add(a));
    edits.push(edit);
  }
  const input = { ...(fresh.size ? { categories: [...fresh].map((account) => ({ account })) } : {}), edits };
  return { input: edits.length ? input : null, taken: ready.slice(0, edits.length), fresh: [...fresh],
           rest: ready.length - edits.length };
}

// ---- The groups ----

// The lines by store, the group with the most lines first. A line with no name is a group of its own.
export function byStore(lines, stores) {
  const groups = new Map();
  for (const e of lines) {
    const id = e.store || e.key;
    if (!groups.has(id)) groups.set(id, { id, lines: [], says: stores[e.store] || null });
    groups.get(id).lines.push(e);
  }
  const all = [...groups.values()].map((g) => ({ ...g, name: nameIn(g.lines[g.lines.length - 1]),
                                                 cents: sumCents(g.lines.map((e) => toCents(e.amount) || 0)) }));
  const bySize = (a, b) => b.lines.length - a.lines.length || Math.abs(b.cents) - Math.abs(a.cents);
  const byName = (a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
  return all.sort((a, b) => bySize(a, b) || byName(a, b));
}

// The choice for a line that goes to this account. For a withdrawal it also says what became of the cash.
function choiceFor(e, account, cash) {
  if (!e.withdrawal) return { category: account };
  const spent = account.startsWith("Expenses:") ? "spent" : "";
  const settle = account === cash.account ? "wallet" : account === cash.untracked ? "untracked" : spent;
  return settle ? { category: account, settle } : { category: account, notCash: true };
}

// The suggestions that can be accepted together: bookbot is sure (at least 3 earlier lines of the store, all in one
// category, and no store of mixed_stores), and the line has no choice yet.
export function sureOf(groups, choices) {
  const free = (g) => g.lines.filter((e) => !e.problem && !choices.has(e.key));
  return groups.map((g) => ({ ...g, lines: g.says && g.says.sure ? free(g) : [] })).filter((g) => g.lines.length);
}

const sameFor = (lines, choices) => {
  const all = lines.map((e) => choices.get(e.key));
  return all.every((c) => c && JSON.stringify(c) === JSON.stringify(all[0])) ? all[0] : null;
};

// "card" or "bank", by the name of the account, as bookbot says it too (categories). A line can be on an account that
// is closed today, and that list has open ones only. "" for cash and for money on its way: they are at no bank.
const kindOf = (account) => {
  if (account.startsWith(`${LIABILITIES}:`)) return "card";
  return account.startsWith(`${ASSETS}:`) && !/^Assets:(Transfers:|Cash(:|$))/.test(account) ? "bank" : "";
};

// The two ways that a payment stays in the household, for lines of one kind of account (bank or card): each with the
// accounts that can be the other one. Money that comes in at a bank pays no card.
function movesOf(lines, found) {
  const own = new Set(lines.map((e) => e.account));
  const kinds = new Set([...own].map(kindOf));
  const [kind] = kinds;
  if (kinds.size !== 1 || !kind) return [];
  const others = found.accounts.filter((a) => !own.has(a.account) && !found.hidden(a.account));
  const byOrder = (a, b) => found.order(a.account) - found.order(b.account);
  const options = (wanted) => others.filter((a) => a.kind === wanted).sort(byOrder);
  const pays = kind === "card" || lines.some((e) => !(toCents(e.amount) > 0));
  return [
    ...(pays ? [{ move: "card", text: "Payment to my card", options: options(kind === "card" ? "bank" : "card"),
      ask: kind === "card" ? "Which account paid it?" : "Which card did it pay?" }] : []),
    { move: "own", text: "Between my own accounts", options: options(kind), ask: "Which account is the other one?" },
  ];
}

function MoveBox({ lines, way, choice, m, found }) {
  const set = (other) => choose(lines, { move: way.move, other });
  const lonely = choice.other ? lines.filter((e) => !otherSide(e, choice.other)) : [];
  const side = choice.other && !lonely.length ? otherSide(lines[0], choice.other) : null;
  const name = choice.other ? found.name(choice.other) : "";
  const what = `The other side${lines.length > 1 ? ` of ${lonely.length} of these ${lines.length} lines` : ""}`;
  const amount = lonely.length === 1 ? m.size(sizeOf(lonely[0])) : "the same amount";
  if (!way.options.length) return <p className="bb-warn">Your books have no other account for this.</p>;
  const missing = `${what} is not there: ${name} has no line of ${amount} near that day.`;
  const sideWords = () => {
    if (lines.length > 1) return `The other sides are there, on ${name}.`;
    const too = side.waiting ? " It waits too: say the same for it." : "";
    return `The other side is there: ${name}, ${dateName(side.date)}.${too}`;
  };
  return (
    <div className="bb-pick">
      <label className="bb-label">
        <span>{way.ask}</span>
        <select className="bb-field" value={choice.other} onChange={(e) => set(e.target.value)}>
          <option value="">Choose an account</option>
          {way.options.map((a) => <option key={a.account} value={a.account}>{found.name(a.account)}</option>)}
        </select>
      </label>
      {lonely.length ? (
        <p className="bb-warn" role="status">
          {`${missing} The money counts as on its way until that line comes in.`}
        </p>
      ) : null}
      {side ? (
        <p className="bb-muted">
          {sideWords()}
        </p>
      ) : null}
    </div>
  );
}

// The fields for one line, or for all lines of a store at once.
function Controls({ lines, says, m, label }) {
  const found = useStore().settings;
  useKept();
  const choice = sameFor(lines, kept.choices);
  const some = !choice && lines.some((e) => kept.choices.has(e.key));
  const set = (value) => choose(lines, value);
  const names = new Map(kept.made.map((c) => [c.account, c.name]));
  const nameOf = (account) => names.get(account) || found.name(account);
  const comesIn = lines.every((e) => toCents(e.amount) > 0);
  const refund = comesIn && !!choice && (choice.category || "").startsWith("Expenses:");
  const pick = { found, made: kept.made, nameOf, income: comesIn, refund,
                 onMade: (c) => { kept.made = [...kept.made, c]; } };
  const hint = says && says.account && !(choice && choice.category === says.account) ? {
    account: says.account, name: nameOf(says.account), reason: `${says.count} of ${plural(says.times, "time")}`,
  } : null;
  const sizes = new Set(lines.map(sizeOf));
  const percent = sizes.size > 1;
  const [size] = sizes;
  const split = () => {
    const known = new Set([...found.categories, ...found.transfers].map((c) => c.account));
    const last = lastSplit(lines[0].bank_text || lines[0].payee).filter((a) => known.has(a));
    const start = last.length > 1 ? last : [(choice && choice.category) || "", ""];
    set({ rows: start.map((category) => ({ category, text: "", touched: false })), percent });
  };
  const ways = movesOf(lines, found);
  const way = choice && choice.move ? ways.find((x) => x.move === choice.move) : null;
  const cash = lines.every((e) => e.withdrawal) && !(choice && (choice.notCash || choice.rows || choice.move));
  const moves = cash ? [] : ways; // The question about the cash has its own answers. "This was not cash" shows all.
  const picker = (props) => <Picker label="Category" value={(choice && choice.category) || ""} hint={hint}
                                    empty={some ? "Several choices" : "Choose a category"} {...pick} {...props} />;
  const shares = { cents: (c) => `${c / 100}%`, size: (c) => `${Math.abs(c) / 100}%` };
  let fields;
  if (choice && choice.rows) {
    const one = `${comesIn ? "Refund of" : "Split"} ${m.cents(size)}${lines.length > 1 ? ", each line" : ""}`;
    fields = (
      <SplitEditor rows={choice.rows} setRows={(rows) => set({ ...choice, rows })} pick={pick}
                   total={choice.percent ? WHOLE : size} m={choice.percent ? shares : m}
                   what={choice.percent ? "Percent" : "Amount"} stop={() => set(null)}
                   title={choice.percent ? `Split each of the ${lines.length} lines the same way` : one} />
    );
  } else if (way) fields = <MoveBox lines={lines} way={way} choice={choice} m={m} found={found} />;
  else if (cash) {
    const { account, untracked } = found.cash;
    const goesTo = (settle) => (settle === "wallet" ? account : settle === "untracked" ? untracked : "");
    const answer = (settle) => set({ settle, category: goesTo(settle) });
    const spent = hint && hint.account.startsWith("Expenses:") ? hint : null;
    const onChange = (category) => set({ settle: "spent", category });
    fields = (
      <CashQuestion value={(choice && choice.settle) || ""} onChange={answer}
                    notCash={() => set({ notCash: true })}>
        {picker({ label: "What was it for?", spending: true, hint: spent, onChange })}
      </CashQuestion>
    );
  } else {
    const notCash = lines.some((e) => e.withdrawal) ? { notCash: true } : {};
    fields = picker({ onChange: (category) => set({ category, ...notCash }) });
  }
  return (
    <div className="bb-pick" role="group" aria-label={label}>
      {fields}
      <div className="bb-row">
        {cash || (choice && choice.rows) ? null : (
          <button type="button" className="bb-button" onClick={split}>
            Split
          </button>
        )}
        <button type="button" className="bb-button" onClick={() => set({ skip: true })}>Skip</button>
        {moves.map((x) => (
          <button key={x.move} type="button" className="bb-button" aria-pressed={way === x}
                  onClick={() => set(way === x ? null : { move: x.move,
                    other: x.options.length === 1 ? x.options[0].account : "" })}>
            {x.text}
          </button>
        ))}
        {choice || some ? <button type="button" className="bb-button" onClick={() => set(null)}>Clear</button> : null}
      </div>
    </div>
  );
}

// ---- The page ----

// A line in the shape that the dialog of a transaction takes (transactions of data.tsx).
const rowOf = (e) => ({
  entry: "", date: e.date, flag: e.flag, payee: e.payee, narration: e.narration, name: nameIn(e), file: e.file,
  line: e.line, importId: e.import_id, bankText: e.bank_text, waiting: true, split: false,
  amount: toCents(e.amount) || 0, kind: (toCents(e.amount) || 0) < 0 ? "out" : "in", paid: [e.account],
  categories: e.postings.filter((p) => p.account !== e.account).map((p) => p.account),
  postings: e.postings.map((p) => ({ account: p.account, cents: toCents(p.amount), number: p.amount,
                                     currency: p.currency })),
});

const amountIn = (e, m) => (toCents(e.amount) === null ? `${e.amount} ${e.currency}` : m.cents(toCents(e.amount)));

function Line({ lines, index, m, says, alone }) {
  const e = lines[index];
  const open = () => openTx(lines.map(rowOf), index);
  const can = canSave(useStore());
  return (
    <div className={alone ? "bb-stack" : "bb-line"}>
      <div className="bb-row">
        <button type="button" className="bb-open bb-grow" data-opener={`line ${e.key}`} onClick={open}>
          {dateName(e.date)}
          {alone ? null : <React.Fragment>, <BankText>{nameIn(e)}</BankText></React.Fragment>}
          {e.payee && e.narration ? <React.Fragment>, <BankText>{e.narration}</BankText></React.Fragment> : null}
        </button>
        <span>{amountIn(e, m)}</span>
        {isReady(e, kept.choices.get(e.key)) ? <span className="bb-pill">Ready</span> : null}
      </div>
      {e.problem ? (
        <p className="bb-warn">
          {`This one can’t be changed here. ${e.problem}`}
        </p>
      ) : can ? <Controls lines={[e]} says={says} m={m} label={`${nameIn(e)}, ${dateName(e.date)}`} /> : null}
    </div>
  );
}

function More({ most, all, set }) {
  if (all <= most) return null;
  return (
    <div className="bb-row">
      <button type="button" className="bb-button" onClick={() => set(most + PAGE)}>Show more</button>
      <span className="bb-muted">{`${most} of ${all}`}</span>
    </div>
  );
}

function Group({ group, m }) {
  const [open, setOpen] = React.useState(false);
  const [most, setMost] = React.useState(PAGE);
  const { lines, says, name } = group;
  const can = canSave(useStore());
  const free = lines.filter((e) => !e.problem);
  const suggest = () => {
    if (says && says.mixed) return "This store sells many kinds of things, so there is no suggestion.";
    if (!says || !says.account || can) return "";
    return `Before: ${says.name}, ${says.count} of ${plural(says.times, "time")}.`;
  };
  const suggestion = suggest();
  return (
    <section className="bb-box bb-group" aria-label={name}>
      <div className="bb-row">
        <h3 className="bb-grow"><BankText>{name}</BankText></h3>
        <span>{`${plural(lines.length, "line")}, ${m.cents(group.cents)}`}</span>
      </div>
      {suggestion ? <p className="bb-muted">{suggestion}</p> : null}
      {lines.length === 1 ? <Line lines={lines} index={0} m={m} says={says} alone /> : (
        <React.Fragment>
          {can && free.length ? (
            <Controls lines={free} says={says} m={m}
                      label={`All ${free.length} lines of ${name}`} />
          ) : null}
          <div className="bb-row">
            <button type="button" className="bb-button" aria-expanded={open} onClick={() => setOpen(!open)}>
              {open ? "Hide the lines" : `Show the ${lines.length} lines`}
            </button>
          </div>
          {open ? lines.slice(0, most).map((e, i) => (
            <Line key={e.key} lines={lines} index={i}
                  m={m} says={says} />
          )) : null}
          {open ? <More most={most} all={lines.length} set={setMost} /> : null}
        </React.Fragment>
      )}
    </section>
  );
}

function Sure({ groups, nameOf, cash }) {
  const sure = sureOf(groups, kept.choices);
  if (!sure.length) return null;
  const count = sumCents(sure.map((g) => g.lines.length));
  const accept = () => {
    for (const g of sure) for (const e of g.lines) kept.choices.set(e.key, choiceFor(e, g.says.account, cash));
    changed();
  };
  const whose = sure.length === 1 ? "its lines" : "their lines";
  return (
    <div className="bb-box">
      <p>
        {`bookbot knows ${plural(sure.length, "store")} here well: each time before, ${whose} went to one category.`}
      </p>
      <ul className="bb-list">
        {sure.slice(0, PAGE).map((g) => (
          <li key={g.id}>
            <BankText>{g.name}</BankText>{`: ${nameOf(g.says.account)} (${plural(g.lines.length, "line")})`}
          </li>
        ))}
        {sure.length > PAGE ? <li>{`And ${plural(sure.length - PAGE, "more store")}.`}</li> : null}
      </ul>
      <div className="bb-row">
        <button type="button" className="bb-button" onClick={accept}>Accept these suggestions</button>
        <span className="bb-muted">{`This fills in ${plural(count, "line")}, and saves nothing yet.`}</span>
      </div>
    </div>
  );
}

function Skipped({ lines, m }) {
  const [most, setMost] = React.useState(PAGE);
  if (!lines.length) return null;
  return (
    <section className="bb-box" aria-label="Skipped">
      <p>{`Skipped for now: ${plural(lines.length, "line")}. They stay waiting.`}</p>
      <ul className="bb-list">
        {lines.slice(0, most).map((e) => (
          <li key={e.key} className="bb-row">
            <span className="bb-grow">
              <BankText>{nameIn(e)}</BankText>{`, ${dateName(e.date)}, ${amountIn(e, m)}`}
            </span>
            <button type="button" className="bb-button" onClick={() => choose([e], null)}>Bring back</button>
          </li>
        ))}
      </ul>
      <More most={most} all={lines.length} set={setMost} />
      <div className="bb-row">
        <button type="button" className="bb-button" onClick={() => choose(lines, null)}>Bring all of them back</button>
      </div>
    </section>
  );
}

function Gone() {
  useKept();
  if (!kept.gone) return null;
  const ok = () => {
    kept.gone = 0;
    changed();
  };
  const lines = `${plural(kept.gone, "line does", "lines do")} not wait any more`;
  const sorted = `somebody sorted ${kept.gone === 1 ? "it" : "them"} in the meantime`;
  return (
    <div className="bb-warn" role="status">
      <p>
        {`${lines}: ${sorted}, so your choice there went away. Your other choices are still here.`}
      </p>
      <button type="button" className="bb-button" onClick={ok}>OK</button>
    </div>
  );
}

function Lines({ ledger, lines, stores }) {
  const store = useStore();
  useKept();
  const [most, setMost] = React.useState(PAGE);
  const m = money(ledger.ccy);
  const here = lines.filter((e) => !kept.saved.has(e.key));
  const skipped = here.filter((e) => (kept.choices.get(e.key) || {}).skip);
  const groups = byStore(here.filter((e) => !skipped.includes(e)), stores);
  const ready = here.filter((e) => isReady(e, kept.choices.get(e.key))).length;
  const can = canSave(store) && !!store.settings;
  return (
    <div className="bb-stack">
      <Gone />
      {can ? <Sure groups={groups} nameOf={store.settings.name} cash={store.settings.cash} /> : <How />}
      {groups.slice(0, most).map((g) => <Group key={g.id} group={g} m={m} />)}
      <More most={most} all={groups.length} set={setMost} />
      <Skipped lines={skipped} m={m} />
      {can ? (
        <div className="bb-footer" role="region" aria-label="What you chose">
          <button type="button" className="bb-button bb-main" disabled={!ready} data-opener="look over"
                  onClick={() => openView("Look them over", Batch)}>
            {`${ready} ready — Look them over`}
          </button>
          {ready > MOST ? <span className="bb-muted">{`One save takes ${MOST}. The rest stays ready.`}</span> : null}
        </div>
      ) : null}
    </div>
  );
}

const How = () => (
  <Note>
    These pages are open for reading only. To sort a line here, open your books with the command bookbot open. Or ask
    Claude to go through the waiting lines with you: it asks before it changes anything.
  </Note>
);

// ---- One preview, one save ----

function Batch({ ledger }) {
  const found = useStore().settings;
  const { value: got } = useLoaded(ledger, loadLines);
  useKept();
  const sent = React.useRef(null); // The batch of the preview that shows.
  const tries = React.useRef(0);
  const [note, setNote] = React.useState("");
  const [bad, setBad] = React.useState([]);
  const saving = useSaving({
    done: (answer) => {
      const { taken, rest } = sent.current;
      for (const e of taken) {
        const { rows } = kept.choices.get(e.key) || {};
        if (rows) keepSplit(e.bank_text || e.payee, rows.map((r) => r.category).filter(Boolean));
      }
      finish(taken);
      say(`Saved ${plural(taken.length, "line")}.${rest ? ` ${rest} more ${rest === 1 ? "is" : "are"} ready.` : ""}`,
          answer.commit);
      viewDone();
    },
    refused: (e) => {
      const lineOf = (r) => sent.current.taken[Number(r.row.replace("edit ", "")) - 1];
      setBad(e.rows.map((r) => ({ line: lineOf(r), why: r.error })).filter((r) => r.line));
      if (e.code !== "changed-since-preview") return;
      const changedNow = "Something changed in your books in the meantime, so nothing was saved yet.";
      setNote(`${changedNow} This is what is left to save.`);
      tries.current += 1;
      if (!e.preview && tries.current < 3) saved(); // The lines load again, and then a new preview comes.
    },
  });
  const look = () => {
    const batch = batchOf(got.lines, kept.choices, found, kept.made);
    sent.current = batch;
    setBad([]);
    saving.back();
    if (!batch.input) return;
    const made = kept.made.filter((c) => batch.fresh.includes(c.account));
    const alone = batch.taken.filter((e) => {
      const { move, other } = kept.choices.get(e.key);
      return move && !otherSide(e, other);
    }).length;
    const { first, said = [] } = groupStep(found, made);
    const lonely = `${plural(alone, "payment")} between your accounts ${alone === 1 ? "has" : "have"}`;
    const onWay = alone ? [`${lonely} no other side yet: the money counts as on its way.`] : [];
    saving.look({ action: "plan.apply", input: batch.input, first, said: [...said, ...onWay] });
  };
  React.useEffect(() => {
    if (got && got.lines) look();
  }, [got]);
  if (got && !got.lines) {
    return (
      <div className="bb-warn" role="alert">
        <p>{`${got.why || "Nobody answers here now."} Nothing was saved, and your choices are still here.`}</p>
        <button type="button" className="bb-button" onClick={() => session({ again: true }).then(saved)}>
          Try again
        </button>
      </div>
    );
  }
  if (!got || !sent.current) return <Empty>One moment…</Empty>;
  const { rest, taken, input } = sent.current;
  const leave = () => {
    choose(bad.map((r) => r.line), null);
    look();
  };
  return (
    <React.Fragment>
      {note ? <p className="bb-warn" role="status">{note}</p> : null}
      <Gone />
      {!input ? <Empty>Nothing is left to save.</Empty> : null}
      {rest ? (
        <p>
          {`One save takes ${MOST} at most. These are the first ${taken.length}, and the other ${rest} stay ready.`}
        </p>
      ) : null}
      {input && saving.stage ? (
        <LookOver saving={saving} onBack={viewDone}
                  names={taken.flatMap((e) => [e.payee, e.narration, e.bank_text])} />
      ) : null}
      {input && !saving.stage && !saving.error ? <Empty>One moment…</Empty> : null}
      {input && !saving.stage && saving.error ? (
        <div className="bb-warn" role="alert">
          <p>{bad.length ? "bookbot cannot save all of these, so it saved nothing:" : saving.error}</p>
          <ul>
            {bad.map((r) => (
              <li key={r.line.key}>
                <BankText>{nameIn(r.line)}</BankText>
                {`, ${dateName(r.line.date)}: ${r.why}`}
              </li>
            ))}
          </ul>
          <div className="bb-row bb-actions">
            {bad.length ? (
              <button type="button" className="bb-button bb-main" onClick={leave}>
                Leave these out
              </button>
            ) : (
              <button type="button" className="bb-button bb-main" onClick={look}>
                Try again
              </button>
            )}
            <button type="button" className="bb-button" onClick={viewDone}>Go back</button>
          </div>
        </div>
      ) : null}
    </React.Fragment>
  );
}

// ---- Panels ----

const cards = panel({
  title: "Waiting for you",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const got = await loadLines();
    const rows = got.lines ? got.lines.map(rowOf) : await waitingLines(ledger);
    const total = got.lines ? got.total : rows.length;
    const oldest = rows.map((t) => t.date).sort()[0];
    const side = (kind) => sumCents(rows.filter((t) => t.kind === kind).map((t) => Math.abs(t.amount)));
    const [out, into] = [side("out"), side("in")];
    return (
      <Cards>
        <Card label="Lines to sort" value={String(total)} color={total ? ATTENTION : GOOD}
              note={total ? `${plural(total, "line")} to sort` : "Nothing waits. All lines have a category."} />
        <Card label="Oldest waiting line" value={oldest ? dateName(oldest) : "–"} color={oldest ? ATTENTION : MUTED}
              note={oldest ? "The line that has waited longest" : "None"} />
        {out ? (
          <Card label="Not sorted: money out" value={m.size(out)} color={ATTENTION}
                note="On the waiting lines" />
        ) : null}
        {into ? (
          <Card label="Not sorted: money in" value={m.size(into)} color={ATTENTION}
                note="On the waiting lines" />
        ) : null}
      </Cards>
    );
  },
});

const NOTHING = "Nothing waits. A line shows up here when bookbot does not know its category.";

const list = panel({
  title: "The lines that wait for you",
  load: async ({ ledger }) => {
    const { lines, stores, why } = await loadLines();
    if (lines && lines.length) return <Lines ledger={ledger} lines={lines} stores={stores} />;
    if (lines) return <div><Gone /><Empty>{NOTHING}</Empty></div>;
    const rows = await waitingLines(ledger);
    const filter = filterWords(ledger);
    return (
      <div className="bb-stack">
        {filter ? <Note>{filter}</Note> : null}
        {why ? <p className="bb-warn" role="alert">{why}</p> : null}
        {rows.length ? <TxTable ledger={ledger} rows={rows} /> : <Empty>{NOTHING}</Empty>}
        {why ? null : <How />}
      </div>
    );
  },
});

export default { name: "To sort", panels: [cards, list] };
