// The dialog of the transactions: a list of some, and the one that shows and changes a transaction.
//
// Everybody sees the facts of a transaction: the day, the name, the amount, what paid it, what the bank wrote, and the
// category or the parts. In household mode the same view has the fields to change it: the name, the category, a rule
// for the store, and the parts of a split bill. "Look it over" asks bookbot what the change would do (a preview) and
// shows its sentences. "Save" saves exactly that, in one change of the history, and the message after it has Undo.
//
// All of it goes as one plan.apply: a new category, the edit, and the rule. The group of a new category is a setting
// of the pages, not of the books, so it is saved one step before: Undo then takes back the change of the books.
import React from "react";
import {
  canSave, commit, DEFAULTS, entry, preview, saved, saveNow, session, settings, storeHistory, useLoaded, useStore,
} from "./store";
import { Expert, openView, renameView, say, turnView, useUnsaved, viewDone, closeAll } from "./dialog";
import { accountUrl, dashboardUrl, entryUrl } from "./link";
import { money, plural } from "./format";
import { dateName } from "./dates";
import { centsText, splitParts, splitProblem, toCents } from "./money";
import { BankText, Empty, Note, Table, table } from "./panel";
import { CashQuestion, Picker, SplitEditor } from "./category-picker";

// ---- A list of transactions ----

const PAGE = 100; // The rows of a list at first, and with each "Show more".

// load(ledger) gives the rows: transactions of data.tsx, with `part` when only a part of them counts here.
// more: { account, address, sort, note }: the account for the accounting view, the values of the same list on the page
// Transactions, if these are lines to sort (then the way leads to that page), and a sentence above it.
export const openList = (title, load, more = {}) => openView(title, ListView, { load, more });

// Open one transaction of a list. Previous and Next go through the list.
export const openTx = (rows, index) => openView(rows[index].name, TxView, { rows, index });

const amountOf = (t) => (t.part ?? t.amount);

function ListView({ ledger, load, more }) {
  const { value: rows, error } = useLoaded(ledger, load);
  const can = canSave(useStore());
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  if (!rows) return <Empty>One moment…</Empty>;
  const m = money(ledger.ccy);
  const total = rows.reduce((s, t) => s + amountOf(t), 0);
  return (
    <React.Fragment>
      {more.note ? <p>{more.note}</p> : null}
      <p>
        {rows.length ? `${plural(rows.length, "transaction")}, together ${m.cents(total)}.` : "No transactions here."}
      </p>
      {rows.length ? <TxTable ledger={ledger} rows={rows} /> : null}
      <Expert href={more.account ? accountUrl(ledger, more.account) : ""}>Open the account (accounting view)</Expert>
      {more.sort && rows.length ? (
        <div className="bb-row bb-actions">
          <a className="bb-button bb-main" href={dashboardUrl(ledger, "To sort")} onClick={closeAll}>
            {can ? "Sort them on To sort" : "See them on To sort"}
          </a>
        </div>
      ) : more.address ? (
        <div className="bb-row bb-actions">
          <a className="bb-button" href={dashboardUrl(ledger, "Transactions", more.address)} onClick={closeAll}>
            See them on the page Transactions
          </a>
        </div>
      ) : null}
    </React.Fragment>
  );
}

// The words for where a transaction went.
const placeWords = (t, name) => (t.waiting ? "Not sorted yet" : t.categories.map(name).join(", "));

// The table of some transactions. A press on a row opens it.
export function TxTable({ ledger, rows }) {
  const [most, setMost] = React.useState(PAGE);
  const found = useStore().settings || DEFAULTS;
  const m = money(ledger.ccy);
  const spec = table([
    { field: "date", headerName: "Date", minWidth: 110, valueFormatter: dateName, phone: "plain" },
    { field: "name", headerName: "Name", minWidth: 140, phone: "name", bank: true },
    { field: "categories", headerName: "Category", minWidth: 140, valueGetter: (v, t) => placeWords(t, found.name),
      phone: "plain" },
    { field: "amount", headerName: "Amount", align: "right", valueGetter: (v, t) => amountOf(t),
      valueFormatter: (v, t) => (t.kind === "moved" && t.part == null ? `${m.size(v)} moved` : m.cents(v)) },
  ], rows.slice(0, most), { open: (t) => () => openTx(rows, t.id) });
  return (
    <div>
      <Table {...spec} />
      {rows.length > most ? (
        <div className="bb-row">
          <button type="button" className="bb-button" onClick={() => setMost(most + PAGE)}>Show more</button>
          <span className="bb-muted">{`${most} of ${rows.length}`}</span>
        </div>
      ) : null}
    </div>
  );
}

// ---- One transaction ----

// What bookbot says about an entry, in the same shape for a page that has nobody to ask (household_actions._row).
function detailOf(t, name) {
  const side = t.postings.find((p) => t.paid.includes(p.account)) || t.postings[0] || {};
  const text = (p) => (p.cents != null ? centsText(p.cents) : `${p.number ?? ""}`);
  return {
    date: t.date, payee: t.payee, narration: t.narration, waiting: t.waiting, bank_text: t.bankText,
    account: side.account || "", amount: text(side), currency: side.currency || "", problem: "",
    postings: t.postings.map((p) => ({ account: p.account, name: name(p.account), amount: text(p),
        currency: p.currency })),
  };
}

// Ask bookbot for the entry of a row: by the id of the import, else by its place in the files. The place can hold
// another entry when the files changed after the page was loaded: then nothing is shown to change. again: the view asks
// after a change of the books. The id of an import then still names the same entry, with another name or note.
async function ask(t, again = false) {
  const place = { file: t.file, line: t.line, date: t.date };
  let found;
  try {
    found = await entry(t.importId ? { import_id: t.importId } : place);
  } catch (e) {
    if (!t.importId || e.status !== 409) throw e; // 409: two entries have this id.
    found = { ...(await entry(place)), import_id: "" };
  }
  if (again && found.import_id && found.import_id === t.importId) return found;
  if (found.date !== t.date || found.payee !== t.payee || found.narration !== t.narration) {
    throw new Error("The books changed after this page was loaded.");
  }
  return found;
}

function TxView({ ledger, rows, index }) {
  const store = useStore();
  const [got, setGot] = React.useState({ detail: null, found: store.settings || DEFAULTS, error: "", form: 0 });
  const typed = React.useRef(false); // The form has a change or a preview.
  // It asks again after each change of the books, for example Undo in the message below. What bookbot said before stays
  // when it does not answer now. When it answers that this entry is not there any more, the form goes: it would be
  // about another state of the books. The form starts again only when the entry is another one and nothing is typed.
  React.useEffect(() => {
    let wanted = true;
    const { asked: before } = got;
    (async () => {
      const found = await settings();
      const now = before ? got.detail : detailOf(rows[index], found.name);
      const old = { found, detail: now, asked: before, error: "" };
      if ((await session()) === "none") return old;
      try {
        return { found, detail: await ask(rows[index], before), asked: true, error: "" };
      } catch (e) {
        const quiet = before && e.code === "gone";
        return { ...old, asked: quiet, error: quiet ? "" : e.message };
      }
    })().then((next) => {
      if (!wanted) return;
      const changed = got.detail && saysOf(next.detail) !== saysOf(got.detail);
      setGot({ ...next, form: got.form + (changed && !typed.current ? 1 : 0) });
      if (next.asked) renameView(TxView, nameIn(next.detail));
    });
    return () => {
      wanted = false;
    };
  }, [store.epoch]);
  const { detail, found, error, asked, form } = got;
  if (!detail) return <Empty>One moment…</Empty>;
  const t = asked ? { ...rows[index], payee: detail.payee, narration: detail.narration, name: nameIn(detail),
                      waiting: detail.waiting } : rows[index];
  // The rows with this one as it is now, for the way back to it with Previous and Next.
  const now = rows.map((r, i) => (i === index ? t : r));
  const turn = (i) => () => turnView(now[i].name, TxView, { rows: now, index: i });
  const again = () => {
    viewDone();
    saved();
  };
  const ways = (
    <React.Fragment>
      {rows.length > 1 ? (
        <React.Fragment>
          <button type="button" className="bb-button" disabled={index === 0}
              onClick={turn(index - 1)}>Previous</button>
          <button type="button" className="bb-button" disabled={index === rows.length - 1} onClick={turn(index + 1)}>
            Next
          </button>
          <span className="bb-muted">{`${index + 1} of ${rows.length}`}</span>
        </React.Fragment>
      ) : null}
      <Expert href={t.entry ? entryUrl(t.entry) : ""}>Open in the journal (accounting view)</Expert>
    </React.Fragment>
  );
  return (
    <React.Fragment>
      <Facts ledger={ledger} t={t} detail={detail} />
      {error ? (
        <div className="bb-warn" role="alert">
          <p>{error}</p>
          <button type="button" className="bb-button" onClick={again}>Load the page again</button>
        </div>
      ) : null}
      {detail.problem ? (
        <div className="bb-warn">
          <p><strong>This one can&rsquo;t be changed here</strong></p>
          <p>{detail.problem}</p>
        </div>
      ) : null}
      {asked && !detail.problem ? (
        <Editor key={form} ledger={ledger} detail={detail} found={found}
                typed={typed} ways={ways} />
      ) : <div className="bb-row">{ways}</div>}
    </React.Fragment>
  );
}
TxView.bankTitle = true;

// What an entry says, without its place in the files: another entry above it can move that.
const saysOf = ({ tx_id, file, line, ...detail }) => JSON.stringify(detail);
const nameIn = (detail) => detail.payee || detail.narration || "No name";
const otherParts = (detail) => {
  const own = detail.postings.findIndex((p) => p.account === detail.account);
  return detail.postings.filter((p, i) => i !== own);
};
const isUnsorted = (account) => /(^|:)Uncategorized(:|$)/.test(account);
const money2 = (detail, ledger) => {
  const m = money(detail.currency || ledger.ccy);
  return { size: (text) => (toCents(text) == null ? `${text} ${detail.currency}` : m.size(toCents(text))),
           signed: (text) => (toCents(text) == null ? `${text} ${detail.currency}` : m.cents(toCents(text))) };
};

function Facts({ ledger, t, detail }) {
  const m = money2(detail, ledger);
  const parts = otherParts(detail);
  const cents = toCents(detail.amount) || 0;
  const income = cents > 0 && !parts.some((p) => p.account.startsWith("Expenses:"));
  const side = detail.postings.find((p) => p.account === detail.account);
  const show = (p) => (isUnsorted(p.account) ? "Not sorted yet" : p.name);
  return (
    <div>
      <p className="bb-amount">{m.signed(detail.amount)}</p>
      <dl className="bb-facts">
        <dt>Date</dt><dd>{dateName(detail.date)}</dd>
        <dt>Name</dt><dd><BankText>{nameIn(detail)}</BankText></dd>
        {detail.payee && detail.narration ? (
          <React.Fragment>
            <dt>Note</dt><dd><BankText>{detail.narration}</BankText></dd>
          </React.Fragment>
        ) : null}
        <dt>{income ? "Paid into" : "Paid with"}</dt><dd>{side ? side.name : "Not known"}</dd>
        <dt>What the bank wrote</dt>
        <dd>
          {detail.bank_text ? <BankText>{detail.bank_text}</BankText> : "Not from a bank"}
        </dd>
        <dt>{parts.length > 1 ? "Parts" : "Category"}</dt>
        <dd>
          {parts.length === 1 ? show(parts[0]) : (
            <ul className="bb-list">
              {parts.map((p, i) => <li key={i}>{`${show(p)}: ${money2({ ...p }, ledger).size(p.amount)}`}</li>)}
            </ul>
          )}
        </dd>
      </dl>
      {t.waiting ? <Note><span className="bb-pill">Waits for you</span> Say what this one is.</Note> : null}
    </div>
  );
}

// ---- The change ----

// The parts of a split that a store had the last time: the categories, never an amount. A browser can refuse to keep
// anything (a private window): then there is nothing to remember, and the page works all the same.
const MEMORY = "bookbot-split-categories";
const STORES_KEPT = 100;
const storeOf = (text) => String(text).toLowerCase().split(/\s+/).filter((w) => w && !/\d/.test(w)).join(" ");

export function lastSplit(store) {
  try {
    const kept = JSON.parse(window.localStorage.getItem(MEMORY) || "{}")[storeOf(store)];
    return Array.isArray(kept) ? kept.filter((a) => typeof a === "string").slice(0, 20) : [];
  } catch (e) {
    return [];
  }
}
export function keepSplit(store, categories) {
  const key = storeOf(store);
  if (!key) return;
  try {
    const { [key]: old, ...rest } = JSON.parse(window.localStorage.getItem(MEMORY) || "{}");
    const all = [...Object.entries(rest), [key, categories]].slice(-STORES_KEPT);
    window.localStorage.setItem(MEMORY, JSON.stringify(Object.fromEntries(all)));
  } catch (e) {
    // Nothing is kept.
  }
}

const sameParts = (a, b) => {
  const text = (list) => JSON.stringify(list.map((p) => `${p.category} ${p.cents}`).sort());
  return text(a) === text(b);
};

// The input of plan.apply for what the person chose. detail: the entry as it was shown; each edit says so (`was`), and
// bookbot refuses it when the entry is another one now. parts: the parts of a split, or null. settle: what became of
// the cash of a withdrawal, or "": bookbot opens the wallet, or the category of cash that nobody remembers.
export function planOf(detail, { name = "", category = "", parts = null, always = false, onlyHere = false,
    settle = "", made = [] }) {
  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  const others = otherParts(detail);
  const now = others.map((p) => ({ category: p.account, cents: Math.abs(toCents(p.amount) || 0) }));
  const total = Math.abs(toCents(detail.amount) || 0);
  const wanted = parts || (category ? [{ category, cents: total }] : []);
  const change = {};
  if (wanted.length && (detail.waiting || !sameParts(now, wanted))) {
    if (wanted.length === 1 && others.length < 2) change.category = wanted[0].category;
    else change.splits = wanted.map((p) => ({ category: p.category, amount: centsText(p.cents) }));
    if (settle && change.category) {
      if (settle !== "spent" || category.startsWith("Expenses:")) change.settle = settle;
    }
  }
  if (name.trim() && name.trim() !== detail.payee) change.payee = name.trim();
  const input = {};
  const fresh = made.filter((c) => wanted.some((p) => p.category === c.account));
  if (fresh.length) input.categories = fresh.map((c) => ({ account: c.account }));
  if (Object.keys(change).length) {
    input.edits = [{ ...id, was: { date: detail.date, amount: detail.amount }, ...change }];
  }
  if (always && !parts && category) {
    input.rules = [{ ...id, category, ...(onlyHere ? { accounts: [detail.account] } : {}) }];
  }
  return Object.keys(input).length ? input : null;
}

// The settings of new categories: their group, and their name when the account does not say it. null: nothing to save.
export function groupsOf(found, made) {
  const saved = new Map(((found.prefs && found.prefs.categories) || []).map((c) => [c.account, c]));
  const says = (c) => c.group !== "everything-else" || c.name !== found.name(c.account);
  const same = (c) => saved.get(c.account)?.group === c.group && saved.get(c.account).name === c.name;
  const told = made.filter((c) => says(c) && !same(c));
  if (!told.length || !found.prefs) return null;
  const accounts = new Set(told.map((c) => c.account));
  return { categories: [...found.prefs.categories.filter((c) => !accounts.has(c.account)),
                        ...told.map(({ account, name, group }) => ({ account, name, group }))] };
}

// The step before a save that puts new categories in their groups, and what it does in plain words, for useSaving.
export function groupStep(found, made) {
  const groups = groupsOf(found, made);
  if (!groups) return {};
  const nameOf = (id) => (found.groups.find((g) => g.id === id) || {}).name || "Everything else";
  return { first: { action: "prefs.save", input: groups },
           said: made.map((c) => `“${c.name}” will be in the group “${nameOf(c.group)}”.`) };
}

const same = (a, b) => JSON.stringify([a.sentences, a.warnings]) === JSON.stringify([b.sentences, b.warnings]);

// A save in its two steps, for every dialog that saves: look() asks bookbot what a change would do (stage), and save()
// saves exactly what the person saw. When bookbot sees another change now, it shows that one, and the person decides
// again. One request at a time. What goes wrong is said (error), and the fields of the dialog stay as they are.
//   look({ action, input, first, said }): first is a step of its own that comes before ({ action, input }).
//   said: more sentences to show. done(answer): after the save. refused(error): after a refusal.
export function useSaving({ done, refused = null }) {
  const [stage, setStage] = React.useState(null);
  const [error, setError] = React.useState("");
  const [working, setWorking] = React.useState(false);
  const busy = React.useRef(false); // Set at once, before the page is drawn again: a double click is one request.
  const spent = React.useRef(false); // The preview was used by a save that failed: the next one needs another preview.
  const once = async (work) => {
    if (busy.current) return;
    busy.current = true;
    setWorking(true);
    setError("");
    try {
      await work();
    } catch (e) {
      if (e.preview) setStage((old) => ({ ...old, seen: e.preview }));
      setError(e.message);
      if (refused) refused(e);
    }
    busy.current = false;
    setWorking(false);
  };
  const look = ({ action, input, first = null, said = [] }) => once(async () => {
    if (first) await preview(first.action, first.input); // It says now, and not after half of the work, when it fails.
    const seen = await preview(action, input);
    spent.current = false;
    setStage({ action, input, first, said, seen });
  });
  const save = () => once(async () => {
    let { seen, first } = stage;
    const again = async () => {
      const next = await preview(stage.action, stage.input);
      spent.current = false;
      const equal = same(next, seen);
      seen = next;
      if (!equal) {
        setStage({ ...stage, first, seen });
        setError("The books changed after the preview. Look at the new one.");
      }
      return equal;
    };
    if (first) {
      await saveNow(first.action, first.input);
      first = null; // It is done, and not done again when the next step fails.
      setStage({ ...stage, first });
      if (!(await again())) return;
    } else if (spent.current && !(await again())) return;
    const send = async () => {
      try {
        return await commit(seen.preview_id);
      } catch (e) {
        spent.current = !e.preview && e.code !== "busy";
        throw e;
      }
    };
    let answer;
    try {
      answer = await send();
    } catch (e) {
      if (!e.renewed) throw e; // Else the session is a new one, and it does not know the preview.
      if (!(await again())) return;
      answer = await send();
    }
    await done(answer);
  });
  const back = () => {
    setStage(null);
    setError("");
  };
  return { stage, error, working, look, save, back };
}

// The warning about an entry that looks the same (bookbot.edit.ops, _alike): the day, the name and the amount of it.
const ALIKE = /^this looks like an entry that the books have already: (\d{4}-\d{2}-\d{2}) (.*), ([\d.]+) (\S+) \(/;

function Warning({ text }) {
  const [, day, name, amount, currency] = ALIKE.exec(text) || [];
  if (!day) return <p className="bb-warn">{`Look at this: ${text}`}</p>;
  const size = money(currency).size(toCents(amount));
  return (
    <div className="bb-warn">
      <p><strong>You may already have this one</strong></p>
      <p>
        {`${dateName(day)}: `}<BankText>{name}</BankText>{`, ${size}. Save only when yours is another one.`}
      </p>
    </div>
  );
}

// An entry in a sentence about an undo, as bookbot writes it: "Goes away: 2026-12-26 Corner Shop [Gifts 8.00 USD; Cash
// -8.00 USD]". Here it is what a person would say: "Goes away: Corner Shop, Dec 26, 2026: $8.00 from Cash to Gifts."
const HEADS = ["Goes away", "Comes back", "This will change back", "To this", "The details of this will change back"];
const ENTRY = new RegExp(`^(${HEADS.join("|")}): (\\d{4}-\\d{2}-\\d{2}) (! )?(.*) \\[([^[\\]]*)\\]$`, "s");
const LEG = /^(.+) (-?\d+(?:\.\d{1,2})?) (\S+)$/;

// The three parts of that sentence: { before, name, after }. null for any other sentence, and for an entry with an
// amount that this cannot say (another currency on one side, a part of a cent): it shows as it is.
export function entryWords(text) {
  const [, what, day, waits, name, legs] = ENTRY.exec(text) || [];
  if (!what) return null;
  const rows = legs.split("; ").map((leg) => LEG.exec(leg)).map((x) => x && { cents: toCents(x[2]), ccy: x[3],
      name: isUnsorted(x[1].split(" ")[0]) ? "Not sorted yet" : x[1] });
  if (rows.some((r) => !r || !r.cents || r.ccy !== rows[0].ccy)) return null;
  const m = money(rows[0].ccy);
  const [from, to] = [rows.filter((r) => r.cents < 0), rows.filter((r) => r.cents > 0)];
  const all = (side) => side.map((r) => `${r.name} ${m.size(r.cents)}`).join(", ");
  const total = (side) => m.size(side.reduce((s, r) => s + r.cents, 0));
  const words = () => {
    if (!from.length || !to.length) return "";
    if (from.length === 1) return `${total(from)} from ${from[0].name} to ${to.length === 1 ? to[0].name : all(to)}`;
    return to.length === 1 ? `${total(to)} to ${to[0].name} from ${all(from)}` : `from ${all(from)} to ${all(to)}`;
  };
  const moved = words();
  if (!moved) return null;
  return { before: `${what}: `, name, after: `, ${dateName(day)}: ${moved}.${waits ? " It waits for you." : ""}` };
}

// A sentence of bookbot, with each text of the bank in it marked as one. names: the texts that can be in it.
function Sentence({ text, names }) {
  const words = entryWords(text);
  if (words) return <React.Fragment>{words.before}<BankText>{words.name}</BankText>{words.after}</React.Fragment>;
  const name = names.filter((n) => n && text.includes(n)).sort((a, b) => b.length - a.length)[0];
  if (!name) return text;
  const at = text.indexOf(name);
  return (
    <React.Fragment>
      {text.slice(0, at)}<BankText>{name}</BankText><Sentence text={text.slice(at + name.length)} names={names} />
    </React.Fragment>
  );
}

// What a save will do, in the sentences of bookbot, with Save and Go back. names: the texts of the bank in them.
export function LookOver({ saving, title = "This will change", save = "Save", back = "Go back",
    onBack = saving.back, names = [] }) {
  const store = useStore();
  const { stage, error, working } = saving;
  const top = React.useRef(null);
  React.useEffect(() => { // The form that was here can be a long one: what it became is in view.
    if (top.current && top.current.scrollIntoView) top.current.scrollIntoView({ block: "nearest" });
  }, []);
  return (
    <div className="bb-box">
      <h3 ref={top}>{title}</h3>
      <ul>
        {[...stage.seen.sentences, ...stage.said].map((s, i) => <li key={i}><Sentence text={s} names={names} /></li>)}
      </ul>
      {stage.seen.warnings.map((w, i) => <Warning key={i} text={w} />)}
      <Problem text={error} />
      <div className="bb-row bb-actions">
        {canSave(store) ? (
          <button type="button" className="bb-button bb-main" aria-disabled={working}
                  onClick={saving.save}>
            {save}
          </button>
        ) : null}
        <button type="button" className="bb-button" onClick={onBack}>{back}</button>
      </div>
    </div>
  );
}

// typed: a ref that says if the form has a change or a preview that is not saved. The entry can change under the form
// (detail): then what is typed stays, and the plan is what the form says against the entry as it is now. ways: the
// buttons to the other entries of the list, while nothing is changed here.
function Editor({ ledger, detail, found, typed, ways }) {
  const store = useStore();
  const others = otherParts(detail);
  const total = Math.abs(toCents(detail.amount) || 0);
  const first = React.useMemo(() => ({
    name: detail.payee,
    category: others.length === 1 && !isUnsorted(others[0].account) ? others[0].account : "",
    rows: others.length < 2 ? null : others.map((p) => ({ category: isUnsorted(p.account) ? "" : p.account,
                                                          text: centsText(Math.abs(toCents(p.amount) || 0)),
                                                              touched: true })),
  }), []);
  const [name, setName] = React.useState(first.name);
  const [category, setCategory] = React.useState(first.category);
  const [rows, setRows] = React.useState(first.rows);
  const [always, setAlways] = React.useState(false);
  const [onlyHere, setOnlyHere] = React.useState(false);
  const [made, setMade] = React.useState([]);
  const [history, setHistory] = React.useState(null);
  const saving = useSaving({ done: (saved) => {
    if (parts && parts.length > 1) keepSplit(detail.bank_text || detail.payee, parts.map((p) => p.category));
    say("Saved.", saved.commit);
    viewDone();
  } });
  const [asking, setAsking] = React.useState(false); // "Spent on one thing", with no category yet.
  const [notCash, setNotCash] = React.useState(!detail.withdrawal);

  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  React.useEffect(() => {
    storeHistory(id).then(setHistory, () => setHistory(null));
  }, []);

  const parts = rows ? splitParts(rows, total) : null;
  // What the category says about the cash of a withdrawal. A line that nobody sorted yet says nothing.
  const settleOf = () => {
    if (category === found.cash.account) return "wallet";
    if (category === found.cash.untracked) return "untracked";
    return category || asking ? "spent" : "";
  };
  const cash = notCash || rows ? "" : settleOf();
  const input = planOf(detail, { name, category, parts, always, onlyHere, settle: cash, made });
  const newRows = JSON.stringify(rows) !== JSON.stringify(first.rows);
  const touched = name !== first.name || category !== first.category || always || newRows;
  typed.current = touched || !!saving.stage;
  useUnsaved(touched);
  if (!canSave(store) && !touched) return <div className="bb-row">{ways}</div>;

  const names = new Map(made.map((c) => [c.account, c.name]));
  const nameOf = (account) => names.get(account) || found.name(account);
  const m = money(detail.currency || ledger.ccy);
  const chosen = (rows ? rows.map((r) => r.category) : [category]).filter(Boolean);
  const goesTo = chosen.length ? chosen : others.map((p) => p.account);
  const refund = toCents(detail.amount) > 0 && goesTo.some((a) => a.startsWith("Expenses:"));
  const why = rows ? splitProblem(rows, total) : "";
  const top = history && !history.mixed && history.history[0];
  const times = history ? history.history.reduce((s, h) => s + h.count, 0) : 0;
  const hint = top && !rows && top.account !== category ? {
    account: top.account, name: nameOf(top.account), reason: `${top.count} of ${plural(times, "time")}`,
  } : null;
  const canRule = !rows && !!category && !!detail.bank_text && !category.startsWith("Assets:Cash");
  const look = () => {
    const wanted = made.filter((c) => (parts || [{ category }]).some((p) => p.category === c.account));
    return saving.look({ action: "plan.apply", input, ...groupStep(found, wanted) });
  };
  if (saving.stage) return <LookOver saving={saving} names={[detail.payee, detail.narration, detail.bank_text]} />;

  const split = () => {
    const known = new Set([...found.categories, ...found.transfers].map((c) => c.account));
    const last = lastSplit(detail.bank_text || detail.payee).filter((a) => known.has(a));
    const start = last.length > 1 ? last : [category, ""];
    setRows(start.map((c) => ({ category: c, text: "", touched: false })));
    setAlways(false);
  };
  const answer = (how) => {
    setAsking(how === "spent");
    const kept = cash === "spent" ? category : "";
    setCategory(how === "wallet" ? found.cash.account : how === "untracked" ? found.cash.untracked : kept);
  };
  const pick = { found, made, nameOf, income: toCents(detail.amount) > 0, refund,
      onMade: (c) => setMade([...made, c]) };
  return (
    <div className="bb-box">
      <label className="bb-label">
        <span>Name</span>
        <input className="bb-field" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </label>
      {rows ? (
        <SplitEditor rows={rows} setRows={setRows} total={total} m={m} pick={pick}
                     title={refund ? `Refund of ${m.cents(total)}` : `Split ${m.cents(total)}`}
                     stop={() => { setRows(null); }} />
      ) : (
        <React.Fragment>
          {notCash ? (
            <Picker label="Category" value={category} onChange={setCategory}
                    hint={hint} {...pick} />
          ) : (
            <CashQuestion value={cash} onChange={answer} notCash={() => setNotCash(true)}>
              <Picker label="What was it for?" value={category} onChange={setCategory}
                      hint={hint} {...pick} spending />
            </CashQuestion>
          )}
          <div className="bb-row">
            <button type="button" className="bb-button" onClick={split}>Split bill</button>
            {touched ? null : ways}
          </div>
        </React.Fragment>
      )}
      {canRule ? (
        <div>
          <label className="bb-check">
            <input type="checkbox" checked={always} onChange={(e) => setAlways(e.target.checked)} />
            <span>Always sort this store</span>
          </label>
          {always ? (
            <div role="group" aria-label="Which card">
              <p className="bb-muted">
                New lines that say “<BankText>{detail.bank_text}</BankText>{`” will go to ${nameOf(category)}.`}
              </p>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={!onlyHere} onChange={() => setOnlyHere(false)} />
                <span>On any card</span>
              </label>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={onlyHere} onChange={() => setOnlyHere(true)} />
                <span>{`Only on this card (${nameOf(detail.account)})`}</span>
              </label>
              {history && history.mixed ? (
                <p className="bb-warn">
                  This store sells many kinds of things, so one category will often be wrong.
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      <Problem text={saving.error} />
      {rows && !touched ? <div className="bb-row">{ways}</div> : null}
      <div className="bb-row bb-actions">
        {canSave(store) ? (
          <button type="button" className="bb-button bb-main" disabled={!input || !!why} aria-disabled={saving.working}
                  onClick={look}>
            Look it over
          </button>
        ) : (
          <button type="button" className="bb-button" onClick={() => session({ again: true })}>
            Try again
          </button>
        )}
        {rows && why ? <span className="bb-muted">{why}</span> : null}
      </div>
    </div>
  );
}

export const Problem = ({ text }) => <div role="alert">{text ? <p className="bb-warn">{text}</p> : null}</div>;
