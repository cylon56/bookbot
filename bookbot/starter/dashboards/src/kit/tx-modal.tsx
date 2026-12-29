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
import { leaf, money, plural } from "./format";
import { dateName } from "./dates";
import { groupColor, onColor } from "./theme";
import { centsText, fillRow, leftOf, rowCents, splitParts, splitProblem, toCents } from "./money";
import { Empty, Note, Table, table } from "./panel";

// ---- A list of transactions ----

const PAGE = 100; // The rows of a list at first, and with each "Show more".

// load(ledger) gives the rows: transactions of data.tsx, with `part` when only a part of them counts here.
// more: { account, address, note }: the account for the accounting view, the values of the same list on the page
// Transactions, and a sentence above it.
export const openList = (title, load, more = {}) => openView(title, ListView, { load, more });

// Open one transaction of a list. Previous and Next go through the list.
export const openTx = (rows, index) => openView(rows[index].name, TxView, { rows, index });

const amountOf = (t) => (t.part ?? t.amount);

function ListView({ ledger, load, more }) {
  const { value: rows, error } = useLoaded(ledger, load);
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  if (!rows) return <Empty>One moment…</Empty>;
  const m = money(ledger.ccy);
  const total = rows.reduce((s, t) => s + amountOf(t), 0);
  return (
    <React.Fragment>
      {more.note ? <p>{more.note}</p> : null}
      <p>{rows.length ? `${plural(rows.length, "transaction")}, together ${m.cents(total)}.`
          : "No transactions here."}</p>
      {rows.length ? <TxTable ledger={ledger} rows={rows} /> : null}
      <div className="bb-row">
        {more.address ? (
          <a className="bb-button" href={dashboardUrl(ledger, "Transactions", more.address)} onClick={closeAll}>
            See them on the page Transactions
          </a>
        ) : null}
        <Expert href={more.account ? accountUrl(ledger, more.account) : ""}>Open the account (accounting view)</Expert>
      </div>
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
    { field: "date", headerName: "Date", minWidth: 110, valueFormatter: dateName },
    { field: "name", headerName: "Name", minWidth: 140 },
    { field: "categories", headerName: "Category", minWidth: 140, valueGetter: (v, t) => placeWords(t, found.name) },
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
  // when it does not answer now. The form starts again only when the entry is another one and nothing is typed in it.
  React.useEffect(() => {
    let wanted = true;
    const { asked: before } = got;
    (async () => {
      const found = await settings();
      const old = { found, detail: before ? got.detail : detailOf(rows[index], found.name), asked: before, error: "" };
      if ((await session()) === "none") return old;
      try {
        return { found, detail: await ask(rows[index], before), asked: true, error: "" };
      } catch (e) {
        return { ...old, error: before && e.code === "gone" ? "" : e.message };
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
      {asked && !detail.problem ? <Editor key={form} ledger={ledger} detail={detail} found={found} typed={typed} />
          : null}
      <div className="bb-row">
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
      </div>
    </React.Fragment>
  );
}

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
        <dt>Name</dt><dd>{nameIn(detail)}</dd>
        {detail.payee && detail.narration ? <React.Fragment><dt>Note</dt><dd>{detail.narration}</dd></React.Fragment>
            : null}
        <dt>{income ? "Paid into" : "Paid with"}</dt><dd>{side ? side.name : "Not known"}</dd>
        <dt>What the bank wrote</dt><dd>{detail.bank_text || "Nothing: this one did not come from a bank"}</dd>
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
// bookbot refuses it when the entry is another one now. parts: the parts of a split, or null.
export function planOf(detail, { name = "", category = "", parts = null, always = false, onlyHere = false,
    made = [] }) {
  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  const others = otherParts(detail);
  const now = others.map((p) => ({ category: p.account, cents: Math.abs(toCents(p.amount) || 0) }));
  const total = Math.abs(toCents(detail.amount) || 0);
  const wanted = parts || (category ? [{ category, cents: total }] : []);
  const change = {};
  if (wanted.length && (detail.waiting || !sameParts(now, wanted))) {
    if (wanted.length === 1 && others.length < 2) change.category = wanted[0].category;
    else change.splits = wanted.map((p) => ({ category: p.category, amount: centsText(p.cents) }));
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
  const told = made.filter((c) => c.group !== "everything-else" || c.name !== found.name(c.account));
  if (!told.length || !found.prefs) return null;
  const accounts = new Set(told.map((c) => c.account));
  return { categories: [...found.prefs.categories.filter((c) => !accounts.has(c.account)),
                        ...told.map(({ account, name, group }) => ({ account, name, group }))] };
}

const same = (a, b) => JSON.stringify([a.sentences, a.warnings]) === JSON.stringify([b.sentences, b.warnings]);

// typed: a ref that says if the form has a change or a preview that is not saved. The entry can change under the form
// (detail): then what is typed stays, and the plan is what the form says against the entry as it is now.
function Editor({ ledger, detail, found, typed }) {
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
  const [stage, setStage] = React.useState(null);
  const [error, setError] = React.useState("");
  const [working, setWorking] = React.useState(false);
  const busy = React.useRef(false); // Set at once, before the page is drawn again: a double click is one request.

  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  React.useEffect(() => {
    storeHistory(id).then(setHistory, () => setHistory(null));
  }, []);

  const parts = rows ? splitParts(rows, total) : null;
  const input = planOf(detail, { name, category, parts, always, onlyHere, made });
  const touched = name !== first.name || category !== first.category || always
    || JSON.stringify(rows) !== JSON.stringify(first.rows);
  typed.current = touched || !!stage;
  useUnsaved(touched);
  if (!canSave(store) && !touched) return null;

  const names = new Map(made.map((c) => [c.account, c.name]));
  const nameOf = (account) => names.get(account) || found.name(account);
  const m = money(detail.currency || ledger.ccy);
  const chosen = (rows ? rows.map((r) => r.category) : [category]).filter(Boolean);
  const refund = toCents(detail.amount) > 0
    && (chosen.length ? chosen : others.map((p) => p.account)).some((a) => a.startsWith("Expenses:"));
  const why = rows ? splitProblem(rows, total) : "";
  const top = history && !history.mixed && history.history[0];
  const times = history ? history.history.reduce((s, h) => s + h.count, 0) : 0;
  const hint = top && !rows && top.account !== category
    ? { account: top.account, name: nameOf(top.account), reason: `${top.count} of ${plural(times, "time")}` } : null;
  const canRule = !rows && !!category && !!detail.bank_text && !category.startsWith("Assets:Cash");

  // One request at a time. What goes wrong is said, and every field stays as it is.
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
    }
    busy.current = false;
    setWorking(false);
  };

  const look = () => once(async () => {
    const wanted = made.filter((c) => (parts || [{ category }]).some((p) => p.category === c.account));
    const groups = groupsOf(found, wanted);
    if (groups) await preview("prefs.save", groups); // It says now, and not after half of the work, when it cannot be.
    const seen = await preview("plan.apply", input);
    const said = wanted.filter(() => groups).map((c) => `“${c.name}” will be in the group “${
      (found.groups.find((g) => g.id === c.group) || {}).name || "Everything else"}”.`);
    setStage({ input, seen, groups, said });
  });

  // Save what the person saw. When bookbot sees another change now, it shows that one, and the person decides again.
  const save = () => once(async () => {
    let { seen, groups } = stage;
    const again = async () => {
      const next = await preview("plan.apply", stage.input);
      const equal = same(next, seen);
      seen = next;
      if (!equal) {
        setStage({ ...stage, groups, seen });
        setError("The books changed after the preview. Look at the new one.");
      }
      return equal;
    };
    if (groups) {
      await saveNow("prefs.save", groups);
      groups = null;
      setStage({ ...stage, groups });
      if (!(await again())) return;
    }
    let done;
    try {
      done = await commit(seen.preview_id);
    } catch (e) {
      if (!e.renewed) throw e; // Else the session is a new one, and it does not know the preview.
      if (!(await again())) return;
      done = await commit(seen.preview_id);
    }
    if (parts && parts.length > 1) keepSplit(detail.bank_text || detail.payee, parts.map((p) => p.category));
    say("Saved.", done.commit);
    viewDone();
  });

  if (stage) {
    return (
      <div className="bb-box">
        <h3>This will change</h3>
        <ul>{[...stage.seen.sentences, ...stage.said].map((s, i) => <li key={i}>{s}</li>)}</ul>
        {stage.seen.warnings.map((w, i) => <p key={i} className="bb-warn">{`Look at this: ${w}`}</p>)}
        <Problem text={error} />
        <div className="bb-row">
          {canSave(store) ? (
            <button type="button" className="bb-button bb-main" aria-disabled={working} onClick={save}>Save</button>
          ) : null}
          <button type="button" className="bb-button" onClick={() => { setStage(null); setError(""); }}>Go back</button>
        </div>
      </div>
    );
  }

  const split = () => {
    const last = lastSplit(detail.bank_text || detail.payee)
      .filter((a) => [...found.categories, ...found.transfers].some((c) => c.account === a));
    const start = last.length > 1 ? last : [category, ""];
    setRows(start.map((c) => ({ category: c, text: "", touched: false })));
    setAlways(false);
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
          <Picker label="Category" value={category} onChange={setCategory} hint={hint} {...pick} />
          <div className="bb-row">
            <button type="button" className="bb-button" onClick={split}>Split bill</button>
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
              <p className="bb-muted">{`New lines that say “${detail.bank_text}” will go to ${nameOf(category)}.`}</p>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={!onlyHere} onChange={() => setOnlyHere(false)} />
                <span>On any card</span>
              </label>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={onlyHere} onChange={() => setOnlyHere(true)} />
                <span>{`Only on this card (${nameOf(detail.account)})`}</span>
              </label>
              {history && history.mixed ? (
                <p className="bb-warn">This store sells many kinds of things, so one category will often be wrong.</p>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      <Problem text={error} />
      <div className="bb-row">
        {canSave(store) ? (
          <button type="button" className="bb-button bb-main" disabled={!input || !!why} aria-disabled={working}
                  onClick={look}>
            Look it over
          </button>
        ) : (
          <button type="button" className="bb-button" onClick={() => session({ again: true })}>Try again</button>
        )}
        {rows && why ? <span className="bb-muted">{why}</span> : null}
      </div>
    </div>
  );
}

const Problem = ({ text }) => <div role="alert">{text ? <p className="bb-warn">{text}</p> : null}</div>;

// ---- Split bill ----

function SplitEditor({ rows, setRows, total, m, title, stop, pick }) {
  const [current, setCurrent] = React.useState(0);
  const cents = rowCents(rows, total);
  const left = leftOf(rows, total);
  const set = (i, values) => setRows(rows.map((r, k) => (k === i ? { ...r, ...values } : r)));
  const add = () => setRows([...rows, { category: "", text: "", touched: false }]);
  const drop = (i) => setRows(rows.filter((r, k) => k !== i));
  return (
    <fieldset className="bb-box">
      <legend>{title}</legend>
      {rows.map((r, i) => (
        <div key={i} className="bb-box" onFocus={() => setCurrent(i)}>
          <Picker label={`Part ${i + 1}`} value={r.category} onChange={(category) => set(i, { category })} {...pick} />
          <div className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`Amount of part ${i + 1}`}</span>
              <input className="bb-field" inputMode="decimal" autoComplete="off"
                     value={r.touched ? r.text : cents[i] ? centsText(cents[i]) : ""}
                     aria-invalid={cents[i] === null}
                     onChange={(e) => set(i, { text: e.target.value, touched: true })} />
            </label>
            {rows.length > 2 ? (
              <button type="button" className="bb-button" aria-label={`Take part ${i + 1} away`}
                  onClick={() => drop(i)}>
                Take away
              </button>
            ) : null}
          </div>
        </div>
      ))}
      <p aria-live="polite">
        <strong>{left < 0 ? `${m.size(left)} too much` : `What's left: ${m.cents(left)}`}</strong>
      </p>
      <div className="bb-row">
        <button type="button" className="bb-button" disabled={rows.length >= 20} onClick={add}>+ Add a part</button>
        <button type="button" className="bb-button"
            onClick={() => setRows(fillRow(rows, Math.min(current, rows.length - 1), total))}>
          Fill remaining
        </button>
        <button type="button" className="bb-button" onClick={stop}>One category</button>
      </div>
    </fieldset>
  );
}

// ---- The picker of a category ----

const plain = (text) => String(text).normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();

// How many letters differ between two words, at most `most` + 1.
function distance(a, b, most) {
  if (Math.abs(a.length - b.length) > most) return most + 1;
  let row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++) {
      next.push(Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)));
    }
    row = next;
  }
  return row[b.length];
}

// The category that has nearly this name, or null: "Grocery" and "groceries", "Dinning" and "Dining".
export function nearName(name, categories) {
  const word = (t) => plain(t).replace(/[^\p{L}\p{N}]/gu, "").replace(/ies$/, "y").replace(/s$/, "");
  const wanted = word(name);
  if (!wanted) return null;
  const most = wanted.length > 7 ? 2 : wanted.length > 3 ? 1 : 0;
  return categories.find((c) => distance(wanted, word(c.name), most) <= most) || null;
}

// The account of a new category: "Pet food" is Expenses:Pet-Food. "" when the name has no letter or digit for it.
export function newAccount(name, income) {
  const words = String(name).normalize("NFKD").replace(/\p{M}/gu, "").replace(/['’]/g,
      "").split(/[^A-Za-z0-9]+/).filter(Boolean);
  const last = words.map((w) => w[0].toUpperCase() + w.slice(1)).join("-");
  return last ? `${income ? "Income" : "Expenses"}:${last}` : "";
}

function Picker({ label, value, onChange, hint = null, found, made, nameOf, income, refund, onMade }) {
  const [open, setOpen] = React.useState(false);
  const [text, setText] = React.useState("");
  const [at, setAt] = React.useState(0);
  const [adding, setAdding] = React.useState(false);
  const button = React.useRef(null);
  const id = React.useId();
  const wanted = plain(text).split(/\s+/).filter(Boolean);
  const fits = (c) => wanted.every((w) => plain(`${c.name} ${leaf(c.account)}`).includes(w));
  const all = [...found.categories, ...made];
  const sections = [
    ...found.groups.map((g) => ({ title: g.name, color: groupColor(g.color),
        options: all.filter((c) => c.group === g.id) })),
    { title: "Not spending: cash and transfers", color: "", options: found.transfers },
  ].map((s) => ({ ...s, options: s.options.filter(fits) })).filter((s) => s.options.length);
  const options = sections.flatMap((s) => s.options);
  const place = Math.min(at, options.length - 1);

  React.useEffect(() => { // The arrow keys can leave the part of the list that shows.
    const option = open && typeof document !== "undefined" ? document.getElementById(`${id}-${place}`) : null;
    if (option && option.scrollIntoView) option.scrollIntoView({ block: "nearest" });
  }, [open, place]);

  const close = () => {
    setOpen(false);
    setAdding(false);
    setText("");
    setAt(0);
    if (button.current) button.current.focus();
  };
  const choose = (account) => {
    onChange(account);
    close();
  };
  const keys = (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (options.length) setAt((place + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (options[place]) choose(options[place].account);
    }
  };
  const escape = (e) => {
    if (e.key !== "Escape" || !open) return;
    e.preventDefault(); // The list closes, and the dialog stays.
    e.stopPropagation();
    close();
  };
  let number = -1;
  return (
    <div className="bb-pick" onKeyDown={escape}>
      <div className="bb-label">
        <span id={`${id}-label`}>{label}</span>
        <button type="button" className="bb-button" ref={button} aria-expanded={open}
            onClick={() => (open ? close() : setOpen(true))}
                aria-labelledby={`${id}-label ${id}-value`}>
          <span id={`${id}-value`}>{value ? nameOf(value) : "Choose a category"}</span>
        </button>
      </div>
      {hint && !open ? (
        <div className="bb-row">
          <button type="button" className="bb-button"
              onClick={() => onChange(hint.account)}>{`Use ${hint.name}`}</button>
          <span className="bb-muted">{hint.reason}</span>
        </div>
      ) : null}
      {open && !adding ? (
        <div className="bb-pick">
          <input className="bb-field" autoFocus role="combobox" aria-expanded="true" aria-autocomplete="list"
                 aria-controls={`${id}-list`} aria-activedescendant={options[place] ? `${id}-${place}` : undefined}
                 aria-label="Search the categories" placeholder="Search" value={text} onKeyDown={keys}
                 onChange={(e) => { setText(e.target.value); setAt(0); }} />
          <div className="bb-options" role="listbox" id={`${id}-list`} aria-label="Categories">
            {sections.map((s) => (
              <div role="group" aria-label={s.title} key={s.title}>
                <div className="bb-options-title">
                  {s.color ? <span className="bb-swatch" style={onColor(s.color)} /> : null}{s.title}
                </div>
                {s.options.map((c) => {
                  number += 1;
                  const mine = number;
                  return (
                    <div key={c.account} id={`${id}-${mine}`} role="option" aria-selected={mine === place}
                         className="bb-option" onClick={() => choose(c.account)}>
                      {c.name}
                    </div>
                  );
                })}
              </div>
            ))}
            {options.length ? null : <Empty>No category has this name.</Empty>}
          </div>
          <div className="bb-row">
            <button type="button" className="bb-button" onClick={() => setAdding(true)}>+ New category</button>
          </div>
        </div>
      ) : null}
      {open && adding ? (
        <NewCategory start={text} all={all} found={found} income={income} refund={refund} choose={choose}
                     add={(c) => { onMade(c); choose(c.account); }} stop={close} />
      ) : null}
    </div>
  );
}

function NewCategory({ start, all, found, income, refund, choose, add, stop }) {
  const [name, setName] = React.useState(start);
  const [group, setGroup] = React.useState("everything-else");
  const [comesIn, setComesIn] = React.useState(income && !refund); // A refund goes to a category of spending.
  const account = newAccount(name, comesIn);
  const taken = all.find((c) => c.account === account);
  const near = taken || nearName(name, all);
  return (
    <div className="bb-box">
      <label className="bb-label">
        <span>Name of the new category</span>
        <input className="bb-field" autoFocus value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="bb-label">
        <span>Group</span>
        <select className="bb-field" value={group} onChange={(e) => setGroup(e.target.value)}>
          {found.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
      </label>
      {income ? (
        <label className="bb-check">
          <input type="checkbox" checked={comesIn} onChange={(e) => setComesIn(e.target.checked)} />
          <span>This is money that comes in</span>
        </label>
      ) : null}
      {near ? (
        <div className="bb-warn" role="status">
          <p>{`You have “${near.name}” already.`}</p>
          <button type="button" className="bb-button" onClick={() => choose(near.account)}>{`Use ${near.name}`}</button>
        </div>
      ) : null}
      {name.trim() && !account ? <p className="bb-warn">Use some letters from A to Z or digits in the name.</p> : null}
      <div className="bb-row">
        <button type="button" className="bb-button bb-main" disabled={!account || !!taken}
                onClick={() => add({ account, name: name.trim(), group })}>
          Use this name
        </button>
        <button type="button" className="bb-button" onClick={stop}>Cancel</button>
      </div>
    </div>
  );
}
