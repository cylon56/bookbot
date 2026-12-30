// The fields that say what a line was for: the picker of a category (with "+ New category"), the parts of a split bill,
// and the one question about cash from the bank. The dialog of a transaction, the page To sort and the cash dialog use
// the same ones.
import React from "react";
import { leaf } from "./format";
import { groupColor, onColor } from "./theme";
import { centsText, fillRow, leftOf, rowCents } from "./money";
import { Empty } from "./panel";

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

// value: the account that is chosen, or "". made: the new categories of the person, { account, name, group }, that
// are not in the books yet. spending: only categories of spending (cash pays for nothing else). empty: what the button
// says when nothing is chosen.
export function Picker({ label, value, onChange, hint = null, found, made, nameOf, income, refund, onMade,
    spending = false, empty = "Choose a category" }) {
  const [open, setOpen] = React.useState(false);
  const [text, setText] = React.useState("");
  const [at, setAt] = React.useState(0);
  const [adding, setAdding] = React.useState(false);
  const button = React.useRef(null);
  const list = React.useRef(null);
  const before = React.useRef(null); // Where the dialog was scrolled to when the list opened.
  const id = React.useId();
  const wanted = plain(text).split(/\s+/).filter(Boolean);
  const fits = (c) => wanted.every((w) => plain(`${c.name} ${leaf(c.account)}`).includes(w));
  const fresh = made.filter((c) => !found.categories.some((k) => k.account === c.account));
  const all = [...found.categories, ...fresh].filter((c) => !spending || c.account.startsWith("Expenses:"));
  const sections = [
    ...found.groups.map((g) => ({ title: g.name, color: groupColor(g.color),
        options: all.filter((c) => c.group === g.id) })),
    { title: "Not spending: cash and transfers", color: "", options: spending ? [] : found.transfers },
  ].map((s) => ({ ...s, options: s.options.filter(fits) })).filter((s) => s.options.length);
  const options = sections.flatMap((s) => s.options);
  const place = Math.min(at, options.length - 1);

  const shelf = React.useRef(null);
  React.useEffect(() => { // The part of the list that shows ends with a whole name, and not in the middle of one.
    const box = shelf.current;
    if (!box || !box.querySelectorAll) return;
    box.style.maxHeight = "";
    const endOf = (e) => e.offsetTop + e.offsetHeight - box.offsetTop;
    const ends = [...box.querySelectorAll(".bb-option")].map(endOf).filter((y) => y <= box.clientHeight);
    if (box.scrollHeight > box.clientHeight && ends.length) box.style.maxHeight = `${ends[ends.length - 1] + 1}px`;
  }, [open, adding, text]);

  React.useEffect(() => { // The arrow keys can leave the part of the list that shows.
    const option = open && typeof document !== "undefined" ? document.getElementById(`${id}-${place}`) : null;
    if (option && option.scrollIntoView) option.scrollIntoView({ block: "nearest" });
  }, [open, place]);

  // The open list can be taller than what is left of the dialog: then the picker goes to the top of it, and all of the
  // list is in view. After it closes, what the person saw before is there again.
  const scroller = () => (button.current && button.current.closest
    ? button.current.closest(".bb-dialog-scroll") : null);
  React.useEffect(() => {
    const box = scroller();
    if (open) {
      if (box && before.current === null) before.current = box.scrollTop;
      const el = list.current;
      const low = box && el && el.getBoundingClientRect().bottom > box.getBoundingClientRect().bottom - 84; // The foot.
      if (low) el.closest(".bb-picker").scrollIntoView({ block: "start" });
    } else if (before.current !== null) {
      if (box) box.scrollTop = before.current;
      before.current = null;
    }
  }, [open, adding]);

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
    <div className="bb-pick bb-picker" onKeyDown={escape}>
      <div className="bb-label">
        <span id={`${id}-label`}>{label}</span>
        <button type="button" className="bb-button" ref={button} aria-expanded={open}
            onClick={() => (open ? close() : setOpen(true))}
                aria-labelledby={`${id}-label ${id}-value`}>
          <span id={`${id}-value`}>{value ? nameOf(value) : empty}</span>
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
        <div className="bb-pick" ref={list}>
          <input className="bb-field" autoFocus role="combobox" aria-expanded="true" aria-autocomplete="list"
                 aria-controls={`${id}-list`} aria-activedescendant={options[place] ? `${id}-${place}` : undefined}
                 aria-label="Search the categories" placeholder="Search" value={text} onKeyDown={keys}
                 onChange={(e) => { setText(e.target.value); setAt(0); }} />
          <div className="bb-options" role="listbox" id={`${id}-list`} aria-label="Categories"
               ref={shelf}>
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
            {options.length > 4 ? (
              <span className="bb-muted">
                {`${options.length} categories: scroll the list, or search.`}
              </span>
            ) : null}
          </div>
        </div>
      ) : null}
      {open && adding ? (
        <div ref={list}>
          <NewCategory start={text} all={all} found={found} income={income} refund={refund} choose={choose}
                       add={(c) => { onMade(c); choose(c.account); }} stop={close} />
        </div>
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
          <button type="button" className="bb-button" onClick={() => choose(near.account)}>
            {`Use ${near.name}`}
          </button>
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

// ---- Split bill ----

// A field for an amount, inside its label, with the sign of the currency before it.
export const Amount = ({ sign = "", value, set, wrong, example = undefined }) => (
  <span className="bb-money">
    {sign ? <span aria-hidden="true">{sign}</span> : null}
    <input className="bb-field" inputMode="decimal" autoComplete="off" placeholder={example} value={value}
           aria-invalid={wrong} onChange={(e) => set(e.target.value)} />
  </span>
);

// what: the word for the size of a part. The parts of many lines at once are percents (to-sort.tsx).
export function SplitEditor({ rows, setRows, total, m, title, stop, pick, what = "Amount" }) {
  const [current, setCurrent] = React.useState(0);
  const top = React.useRef(null);
  React.useEffect(() => { // The parts are what the person works on now: in a dialog they come into view as a whole.
    const el = top.current;
    const fresh = rows.every((r) => !r.touched); // Not a split of before, that shows with the rest of the entry.
    if (fresh && el && el.closest && el.closest(".bb-dialog-scroll")) el.scrollIntoView({ block: "start" });
  }, []);
  const cents = rowCents(rows, total);
  const left = leftOf(rows, total);
  const set = (i, values) => setRows(rows.map((r, k) => (k === i ? { ...r, ...values } : r)));
  const add = () => setRows([...rows, { category: "", text: "", touched: false }]);
  const drop = (i) => setRows(rows.filter((r, k) => k !== i));
  return (
    <fieldset className="bb-box" ref={top}>
      <legend>{title}</legend>
      {rows.map((r, i) => (
        <div key={i} className="bb-box bb-part" onFocus={() => setCurrent(i)}>
          <Picker label={`Part ${i + 1}`} value={r.category}
                  onChange={(category) => set(i, { category })} {...pick} />
          <div className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`${what} of part ${i + 1}`}</span>
              <Amount sign={m.sign} value={r.touched ? r.text : cents[i] ? centsText(cents[i]) : ""}
                      wrong={cents[i] === null} set={(text) => set(i, { text, touched: true })} />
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

// ---- Cash from the bank ----

const ANSWERS = [["wallet", "In my wallet"], ["spent", "Spent on one thing"], ["untracked", "I don’t remember"]];

// The one question about a withdrawal at the bank. value: "wallet", "spent", "untracked", or "" with no answer yet.
// children: the picker, for "Spent on one thing". notCash: what to do when the words of the bank misled bookbot.
export function CashQuestion({ value, onChange, notCash, children = null }) {
  return (
    <fieldset className="bb-box">
      <legend>What happened to this cash?</legend>
      <div className="bb-row">
        {ANSWERS.map(([id, text]) => (
          <button key={id} type="button" className="bb-button" aria-pressed={value === id}
                  onClick={() => onChange(id)}>
            {text}
          </button>
        ))}
        <button type="button" className="bb-button" onClick={notCash}>This was not cash</button>
      </div>
      {value === "spent" ? children : null}
    </fieldset>
  );
}
