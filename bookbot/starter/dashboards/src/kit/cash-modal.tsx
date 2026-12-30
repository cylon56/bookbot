// The dialogs about cash: money that was paid from the wallet (+ Add cash), and the wallet as it was counted (Fix).
// Both save as every dialog does: a preview in plain sentences, one change of the history, and Undo.
import React from "react";
import { canSave, session, storeHistory, useStore } from "./store";
import { openView, say, useUnsaved, viewDone } from "./dialog";
import { dateName, today } from "./dates";
import { money } from "./format";
import { centsText, parseCents, splitParts, splitProblem } from "./money";
import { Amount, Picker, SplitEditor } from "./category-picker";
import { groupStep, keepSplit, lastSplit, LookOver, Problem, useSaving } from "./tx-modal";

export const openCash = () => openView("Add cash you spent", AddCash);
export const openWallet = () => openView("Cash in your wallet", CountWallet);

// A name of this one payment: the same request, sent again after a bad connection, adds nothing the second time.
const newKey = () => `page-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;

// What to ask of bookbot for a cash payment: { action, input }. cash.add takes one payment. With a category that is
// new, plan.apply makes both in one change. parts: the parts of a split, or null.
export function cashPlan({ cents, where, category, parts, when, key, made, wallet }) {
  const used = parts ? parts.map((p) => p.category) : [category];
  const splits = () => parts.map((p) => ({ category: p.category, amount: centsText(p.cents) }));
  const what = used.length === 1 ? { category: used[0] } : { splits: splits() };
  const row = { key, amount: centsText(cents), payee: where.trim(), date: when, cash_account: wallet, ...what };
  const fresh = made.filter((c) => used.includes(c.account));
  if (!fresh.length) return { action: "cash.add", input: row };
  return { action: "plan.apply", input: { categories: fresh.map((c) => ({ account: c.account })), cash: [row] } };
}

// A form that cannot save now: the server is gone. What was typed stays.
function Submit({ saving, ready, look }) {
  const store = useStore();
  return (
    <React.Fragment>
      <Problem text={saving.error} />
      <div className="bb-row bb-actions">
        {canSave(store) ? (
          <button type="button" className="bb-button bb-main" disabled={!ready} aria-disabled={saving.working}
                  onClick={look}>
            Look it over
          </button>
        ) : (
          <button type="button" className="bb-button" onClick={() => session({ again: true })}>
            Try again
          </button>
        )}
      </div>
    </React.Fragment>
  );
}

function AddCash({ ledger }) {
  const found = useStore().settings;
  const [amount, setAmount] = React.useState("");
  const [where, setWhere] = React.useState("");
  const [category, setCategory] = React.useState("");
  const [when, setWhen] = React.useState(today());
  const [rows, setRows] = React.useState(null);
  const [made, setMade] = React.useState([]);
  const [history, setHistory] = React.useState(null);
  const key = React.useRef(newKey());
  const cents = parseCents(amount);
  const total = cents || 0;
  const parts = rows ? splitParts(rows, total) : null;
  const saving = useSaving({ done: (saved) => {
    if (parts && parts.length > 1) keepSplit(where, parts.map((p) => p.category));
    say("Saved.", saved.commit);
    viewDone();
  } });
  useUnsaved(!!(amount || where || category || rows));
  if (!found) return null;
  if (saving.stage) return <LookOver saving={saving} />;

  const m = money(ledger.ccy);
  const names = new Map(made.map((c) => [c.account, c.name]));
  const nameOf = (account) => names.get(account) || found.name(account);
  const pick = { found, made, nameOf, income: false, refund: false, spending: true,
                 onMade: (c) => setMade([...made, c]) };
  const problem = rows && total ? splitProblem(rows, total) : "";
  const why = amount && !cents ? "The amount is not a number like 12.50." : problem;
  const ready = total > 0 && where.trim() && /^\d{4}-\d{2}-\d{2}$/.test(when) && (rows ? !why : category);
  // How this store was sorted before, when the person has typed its name.
  const ask = () => {
    if (where.trim()) storeHistory({ payee: where.trim() }).then(setHistory, () => setHistory(null));
  };
  const top = history && !history.mixed && history.history.find((h) => h.account.startsWith("Expenses:"));
  const hint = top && !rows && top.account !== category ? {
    account: top.account, name: nameOf(top.account), reason: "As the last time",
  } : null;
  const split = () => {
    const last = lastSplit(where).filter((a) => found.categories.some((c) => c.account === a));
    const start = last.length > 1 ? last : [category, ""];
    setRows(start.map((c) => ({ category: c, text: "", touched: false })));
  };
  const look = () => {
    const used = made.filter((c) => (parts || [{ category }]).some((p) => p.category === c.account));
    return saving.look({ ...cashPlan({ cents, where, category, parts, when, key: key.current, made,
                                       wallet: found.cash.account }), ...groupStep(found, used) });
  };
  return (
    <div className="bb-box">
      <p>Record cash you spent from your wallet or pocket.</p>
      <label className="bb-label">
        <span>How much</span>
        <Amount sign={m.sign} example="12.50" value={amount} wrong={!!amount && !cents} set={setAmount} />
      </label>
      <label className="bb-label">
        <span>Where</span>
        <input className="bb-field" autoComplete="off" maxLength={200} value={where} onBlur={ask}
               onChange={(e) => setWhere(e.target.value)} />
      </label>
      {rows ? (
        <SplitEditor rows={rows} setRows={setRows} total={total} m={m} pick={pick} title={`Split ${m.cents(total)}`}
                     stop={() => setRows(null)} />
      ) : (
        <React.Fragment>
          <Picker label="What for" value={category} onChange={setCategory} hint={hint} {...pick} />
          <div className="bb-row">
            <button type="button" className="bb-button" disabled={!total} onClick={split}>Split</button>
          </div>
        </React.Fragment>
      )}
      <label className="bb-label">
        <span>When</span>
        <input className="bb-field" type="date" value={when} onChange={(e) => setWhen(e.target.value)} />
      </label>
      {why ? <p className="bb-muted" role="status">{why}</p> : null}
      <Submit saving={saving} ready={!!ready} look={look} />
    </div>
  );
}

// The wallet as it was counted: bookbot books the difference as cash that nobody remembers. No older entry changes.
function CountWallet({ ledger }) {
  const found = useStore().settings;
  const [amount, setAmount] = React.useState("");
  const saving = useSaving({ done: (saved) => {
    say(saved.commit ? "Saved." : "Your books said the same already.", saved.commit);
    viewDone();
  } });
  useUnsaved(!!amount);
  if (!found) return null;
  if (saving.stage) return <LookOver saving={saving} />;
  const cents = parseCents(amount);
  const { account, untracked } = found.cash;
  const look = () => saving.look({ action: "cash.add", input: {
    counted: centsText(cents), date: today(), cash_account: account, untracked } });
  const goes = `The difference to your books goes to “${found.name(untracked)}”.`;
  return (
    <div className="bb-box">
      <label className="bb-label">
        <span>How much do you have now?</span>
        <Amount sign={money(ledger.ccy).sign} example="25.00" value={amount} wrong={!!amount && cents === null}
                set={setAmount} />
      </label>
      <p className="bb-muted">
        {`Count the cash in your wallet, today, ${dateName(today())}. ${goes}`}
      </p>
      <Submit saving={saving} ready={cents !== null} look={look} />
    </div>
  );
}
