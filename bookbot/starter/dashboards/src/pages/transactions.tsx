// Transactions: all of them, with a search and filters. The filters are in the address, so the Back button and a
// bookmark work. A press on a row opens the transaction, with Previous and Next through the list.
import React from "react";
import {
  Empty, Note, TxTable, money, panel, parseCents, plural, setAddress, useAddress, useLoaded,
} from "@kit";
import { NOTHING_YET, filterWords, transactions } from "./data";

const plain = (text) => String(text ?? "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
const DAY = /^\d{4}-\d{2}-\d{2}$/;

// The rows that the values of the address keep, in their order. Pure: the test gives it rows.
//   q: words in the name, the note or what the bank wrote, or an amount; category, paid: an account; store: a name
//   from, to: days; side: in or out; show: waiting or split; order: largest (else the newest first)
export function filtered(rows, f, name = (a) => a) {
  const words = plain(f.q).split(/\s+/).filter(Boolean);
  const cents = f.q ? parseCents(f.q) : null;
  const found = rows.filter((t) => {
    if (words.length) {
      const text = plain([t.payee, t.narration, t.bankText, ...t.categories.map(name)].join(" "));
      const part = () => t.postings.some((p) => Math.abs(p.cents || 0) === cents);
      const amount = cents !== null && (Math.abs(t.amount) === cents || part());
      if (!amount && !words.every((w) => text.includes(w))) return false;
    }
    if (f.category && !t.categories.includes(f.category)) return false;
    if (f.paid && !t.postings.some((p) => p.account === f.paid)) return false;
    if (f.store && plain(t.name) !== plain(f.store)) return false;
    if (DAY.test(f.from || "") && t.date < f.from) return false;
    if (DAY.test(f.to || "") && t.date > f.to) return false;
    if (["in", "out"].includes(f.side) && t.kind !== f.side) return false;
    if (f.show === "waiting" && !t.waiting) return false;
    if (f.show === "split" && !t.split) return false;
    return true;
  });
  if (f.order !== "largest") return found;
  const larger = (a, b) => Math.abs(b[0].amount) - Math.abs(a[0].amount) || a[1] - b[1];
  return found.map((t, i) => [t, i]).sort(larger).map(([t]) => t);
}

const FILTERS = ["q", "category", "paid", "store", "from", "to", "side", "show", "order"];

// A field whose text goes to the address when the person stops typing for a moment.
function Typed({ label, value, set, wide = false, ...rest }) {
  const [text, setText] = React.useState(value);
  const sent = React.useRef(value);
  React.useEffect(() => {
    if (value !== sent.current) setText(value); // Back, or "Show all".
    sent.current = value;
  }, [value]);
  React.useEffect(() => {
    if (text === sent.current) return undefined;
    const timer = setTimeout(() => {
      sent.current = text;
      set(text);
    }, 300);
    return () => clearTimeout(timer);
  }, [text]);
  return (
    <label className={wide ? "bb-label bb-grow bb-wide" : "bb-label bb-grow"}>
      <span>{label}</span>
      <input className="bb-field" value={text} onChange={(e) => setText(e.target.value)} {...rest} />
    </label>
  );
}

function Choice({ label, name, value, options }) {
  // A value of the address that is no option (an old bookmark) is shown as it is: the list is filtered by it.
  const all = value && !options.some(([v]) => v === value) ? [...options, [value, value]] : options;
  return (
    <label className="bb-label bb-grow">
      <span>{label}</span>
      <select className="bb-field" value={value} onChange={(e) => setAddress({ [name]: e.target.value })}>
        {all.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  );
}

function List({ ledger, settings }) {
  const address = useAddress();
  const { value: rows, error } = useLoaded(ledger, (fresh) => transactions(fresh));
  const stores = React.useMemo(() => (rows ? [...new Set(rows.map((t) => t.name))].sort() : []), [rows]);
  const storeList = React.useMemo(
    () => <datalist id="bb-stores">{stores.map((s) => <option key={s} value={s} />)}</datalist>,
    [stores],
  );
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  if (!rows) return <Empty>One moment…</Empty>;
  if (!rows.length) return <Empty>{NOTHING_YET}</Empty>;
  const f = Object.fromEntries(FILTERS.map((k) => [k, address[k] || ""]));
  const shown = filtered(rows, f, settings.name);
  const m = money(ledger.ccy);
  const byName = (a, b) => (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : a[0] < b[0] ? -1 : 1);
  const accounts = (key) => {
    const used = [...new Set(rows.flatMap((t) => t[key]))];
    return used.map((a) => [a, settings.name(a)]).sort(byName);
  };
  const total = (kind) => shown.filter((t) => t.kind === kind).reduce((s, t) => s + t.amount, 0);
  const sums = `Money in: ${m.cents(total("in"))}. Money out: ${m.size(total("out"))}.`;
  const on = FILTERS.some((k) => k !== "order" && f[k]);
  const filter = filterWords(ledger);
  return (
    <div className="bb-stack">
      <div className="bb-row" role="search">
        <Typed label="Search" value={f.q} type="search" placeholder="A name, a note or an amount" wide
               set={(q) => setAddress({ q }, { replace: true })} />
        <Typed label="Store" value={f.store} list="bb-stores"
            set={(store) => setAddress({ store }, { replace: true })} />
        {storeList}
        <Choice label="Category" name="category" value={f.category}
            options={[["", "All categories"], ...accounts("categories")]} />
        <Choice label="Account" name="paid" value={f.paid} options={[["", "All accounts"], ...accounts("paid")]} />
        <Typed label="From" value={f.from} type="date" set={(from) => setAddress({ from })} />
        <Typed label="To" value={f.to} type="date" set={(to) => setAddress({ to })} />
        <Choice label="In or out" name="side" value={f.side}
            options={[["", "In and out"], ["in", "Money in"], ["out", "Money out"]]} />
        <Choice label="Show" name="show" value={f.show}
                options={[["", "All of them"], ["waiting", "Waits for you"], ["split", "Split bills"]]} />
        <Choice label="Order" name="order" value={f.order}
            options={[["", "Newest first"], ["largest", "Largest first"]]} />
      </div>
      {filter ? <Note>{filter}</Note> : null}
      <div className="bb-row">
        <p role="status">
          {`${plural(shown.length, "transaction")}. ${sums}`}
        </p>
        {on ? (
          <button type="button" className="bb-button"
                  onClick={() => setAddress(Object.fromEntries(FILTERS.map((k) => [k, ""])))}>
            Show all
          </button>
        ) : null}
      </div>
      {shown.length ? <TxTable key={JSON.stringify(f)} ledger={ledger} rows={shown} /> : (
        <Empty>
          No transaction fits these filters.
        </Empty>
      )}
    </div>
  );
}

const list = panel({
  title: "All transactions",
  load: async ({ ledger, settings }) => <List ledger={ledger} settings={settings} />,
});

export default { name: "Transactions", panels: [list] };
