// Connect a bank with SimpleFIN, in one dialog: the token, the accounts, their names and starting balances, and a last
// look. The token goes to bookbot and from there to the keyring of the computer. When a later step fails, the person
// goes on from there: the token is not needed again. Each name of the bank is text here, never markup.
import React from "react";
import { check, claimToken, runJob, saved, useStore } from "./store";
import { openView, say, useUnsaved, viewDone } from "./dialog";
import { dateName } from "./dates";
import { money, plural } from "./format";
import { centsText, parseCents } from "./money";
import { Amount } from "./category-picker";
import { BankText } from "./panel";
import { LookOver, Problem, useSaving } from "./tx-modal";

const KINDS = [["checking", "Checking account"], ["savings", "Savings account"], ["card", "Credit card"],
               ["loan", "Loan"], ["other", "Something else"]];
const owes = (kind) => kind === "card" || kind === "loan";

// step: a connection that is there already, to add its new accounts. renew: it needs a new token first. again: start
// with the accounts.
export const openConnect = ({ step = "", again = false, renew = false } = {}) =>
  openView(renew ? "Connect your bank again" : step ? "New accounts at your bank" : "Connect a bank", Connect,
           { step, start: !renew && (step || again) ? "ask" : "" });

// The name of a bank account as a name to start with: only what a name may hold.
export const firstName = (text) => {
  const plain = String(text).replace(/[^\p{L}\p{N} .,'&()+/-]/gu, " ");
  return plain.replace(/\s+/g, " ").trim().slice(0, 60);
};

// The answer of bookbot (an offer) as a row of the form. The amount of a card is what is owed, so it has no minus.
// given: the amount comes from what the bank says today, less its lines since the first day.
export function rowOf(offer) {
  const cents = offer.balance === "" ? null : parseCents(offer.balance.replace("-", ""));
  const less = offer.balance.startsWith("-");
  const own = owes(offer.kind);
  return { ref: offer.ref, bank: offer.bank, title: offer.name, on: offer.wanted && !offer.problem,
           problem: offer.problem, kind: offer.kind, account: offer.account, name: firstName(offer.name),
           given: cents !== null,
           amount: cents === null ? "" : `${less !== own && cents ? "-" : ""}${centsText(cents)}` };
}

// The number of the field in whole cents, also with a minus in front. null: it is no amount.
function centsOf(text) {
  const plain = text.trim();
  const cents = parseCents(plain.replace(/^[-−]\s*/, ""));
  return cents === null ? null : /^[-−]/.test(plain) ? -cents : cents;
}

// What to ask of bookbot for the rows that are on. used: the accounts of the books that have lines already.
export function connectInput(step, rows, used) {
  const accounts = rows.filter((r) => r.on).map((r) => {
    const cents = r.amount.trim() && !used.has(r.account) ? centsOf(r.amount) : null;
    return { ref: r.ref, kind: r.kind, name: r.name.trim(), account: r.account,
             balance: cents === null ? "" : centsText(owes(r.kind) ? -cents : cents) };
  });
  return { ...(step ? { step } : {}), accounts };
}

function Connect({ ledger, step, start }) {
  const [stage, setStage] = React.useState(start || "token");
  const [offer, setOffer] = React.useState(null);
  const [error, setError] = React.useState("");
  const ask = async (again = false) => {
    setError("");
    setStage("asking");
    try {
      const job = await runJob("simplefin/accounts", { ...(step ? { step } : {}), ...(again ? { again: "yes" } : {}) });
      if (job.state !== "done") throw new Error(job.sentences[0]);
      setOffer(job.connect);
      setStage("accounts");
      if (step) saved(); // The bank answered: what the page says of a check that had no access is of before.
    } catch (e) {
      setError(e.message);
      setStage("stopped");
    }
  };
  React.useEffect(() => {
    if (start === "ask") ask();
  }, []);
  if (stage === "token") return <Token step={step} done={() => ask()} />;
  if (stage === "accounts") {
    return <Accounts ledger={ledger} step={offer.step} offer={offer} again={() => ask(true)} />;
  }
  if (stage !== "stopped") return <p role="status">Asking your bank for its accounts…</p>;
  return (
    <div className="bb-box">
      <Problem text={error} />
      <p>If you gave your token already, it is not needed again. You go on from here.</p>
      <div className="bb-row bb-actions">
        <button type="button" className="bb-button bb-main" onClick={() => ask()}>Try again</button>
        <button type="button" className="bb-button" onClick={() => setStage("token")}>I have a new token</button>
      </div>
    </div>
  );
}

function Token({ step, done }) {
  const [token, setToken] = React.useState("");
  const [error, setError] = React.useState("");
  const [working, setWorking] = React.useState(false);
  const busy = React.useRef(false); // A token works one time: a double click is one request.
  const send = async () => {
    if (busy.current || !token.trim()) return;
    busy.current = true;
    setWorking(true);
    setError("");
    const once = token.trim();
    setToken(""); // It stays nowhere on the page, also when it does not work.
    try {
      await claimToken(once, step);
      done();
    } catch (e) {
      setError(e.message);
      setWorking(false);
    }
    busy.current = false;
  };
  return (
    <div className="bb-box">
      <p>
        SimpleFIN is a paid service that reads your bank and gives bookbot the new lines. bookbot never sees the
        password of your bank.
      </p>
      <ol>
        <li>Open SimpleFIN and connect your bank there.</li>
        <li>Make a new setup token there, and copy it.</li>
        <li>Paste it here. Never paste it in a chat or an email.</li>
      </ol>
      <div className="bb-row">
        <a className="bb-button" href="https://beta-bridge.simplefin.org/" target="_blank" rel="noopener noreferrer">
          Open SimpleFIN
        </a>
      </div>
      <label className="bb-label">
        <span>Setup token</span>
        <input className="bb-field" type="password" autoComplete="off" spellCheck={false} value={token}
               onChange={(e) => setToken(e.target.value)} />
      </label>
      <Problem text={error} />
      <div className="bb-row bb-actions">
        <button type="button" className="bb-button bb-main" disabled={!token.trim()} aria-disabled={working}
                onClick={send}>
          {working ? "One moment…" : "Connect"}
        </button>
        <button type="button" className="bb-button" disabled={working} onClick={done}>I gave my token already</button>
      </div>
    </div>
  );
}

// True while the form goes on below the row of its buttons (a ref), where nobody sees it.
function useMoreBelow(row) {
  const [more, setMore] = React.useState(false);
  React.useEffect(() => { // After each change of the form: it can be longer or shorter now.
    const box = row.current && row.current.closest ? row.current.closest(".bb-dialog-scroll") : null;
    if (!box || typeof window === "undefined") return undefined;
    const look = () => setMore(box.scrollHeight - box.scrollTop - box.clientHeight > 8);
    look();
    box.addEventListener("scroll", look);
    window.addEventListener("resize", look);
    return () => {
      box.removeEventListener("scroll", look);
      window.removeEventListener("resize", look);
    };
  });
  return more;
}

function Accounts({ ledger, step, offer, again }) {
  const found = useStore().settings;
  const [rows, setRows] = React.useState(() => offer.accounts.map(rowOf));
  const [touched, setTouched] = React.useState(false);
  const foot = React.useRef(null);
  const more = useMoreBelow(foot);
  const saving = useSaving({ done: (saved) => {
    say("Your bank is connected. bookbot looks at its first lines now.", saved.commit && step ? saved.commit : "");
    viewDone();
    check(saved.step || step);
  } });
  useUnsaved(touched);
  if (!rows.length) {
    const nothingNew = "It shows no account that is new. If you added one at SimpleFIN just now, ask again.";
    return (
      <div className="bb-box">
        <p>
          {step ? `Your bank is connected. ${nothingNew}` : nothingNew}
        </p>
        <div className="bb-row bb-actions">
          <button type="button" className="bb-button" onClick={again}>Ask again</button>
        </div>
      </div>
    );
  }
  if (saving.stage) {
    return <LookOver saving={saving} title="This is what bookbot saves" names={rows.map((r) => r.name.trim())} />;
  }
  const m = money(ledger.ccy);
  const used = new Set(offer.choices.filter((c) => !c.empty).map((c) => c.account));
  const change = (ref, values) => {
    setTouched(true);
    setRows(rows.map((r) => (r.ref === ref ? { ...r, ...values } : r)));
  };
  const on = rows.filter((r) => r.on);
  const wrong = on.find((r) => r.amount.trim() && centsOf(r.amount) === null);
  const twice = on.find((r) => r.account && on.some((x) => x !== r && x.account === r.account));
  const problem = () => {
    if (!on.length) return "Choose at least one account.";
    if (wrong) return `The amount of ${wrong.title} is no amount.`;
    return twice ? "Two accounts go to the same place. Choose another one for one of them." : "";
  };
  const why = problem();
  const look = () => saving.look({ action: "simplefin.connect", input: connectInput(step, rows, used) });
  return (
    <div className="bb-stack">
      <p>{`Your bank shows ${plural(rows.length, "account")}. Choose the ones for your books.`}</p>
      {rows.map((r) => (
        <Account key={r.ref} row={r} m={m} day={offer.day} choices={offer.choices} used={used} found={found}
                 change={(values) => change(r.ref, values)} />
      ))}
      {why ? <p className="bb-muted" role="status">{why}</p> : null}
      <Problem text={saving.error} />
      <div className={more ? "bb-row bb-actions bb-more" : "bb-row bb-actions"} ref={foot}>
        <button type="button" className="bb-button bb-main" disabled={!!why} aria-disabled={saving.working}
                onClick={look}>
          Look it over
        </button>
        <span className="bb-cue" aria-hidden="true">Scroll down for more ↓</span>
      </div>
    </div>
  );
}

function Account({ row, m, day, choices, used, change }) {
  const owed = owes(row.kind);
  const cents = centsOf(row.amount);
  const box = (
    <label className="bb-check">
      <input type="checkbox" checked={row.on} disabled={!!row.problem}
             onChange={(e) => change({ on: e.target.checked })} />
      <span><BankText>{`${row.title}${row.bank ? `, ${row.bank}` : ""}`}</BankText></span>
    </label>
  );
  if (row.problem) {
    return (
      <div className="bb-box">
        {box}
        <p className="bb-muted">It is in another currency than your books, so it stays out.</p>
      </div>
    );
  }
  if (!row.on) return <div className="bb-box">{box}</div>;
  const date = used.has(row.account) ? "" : dateName(day);
  const ask = `What ${owed ? "did you owe on it" : "was in it"} on ${date}?`;
  const start = `Starting balance on ${date}`;
  const given = `Starting balance from your bank (${date}): change it if needed, or leave as is`;
  return (
    <div className="bb-box">
      {box}
      <label className="bb-label">
        <span>What do you call it?</span>
        <input className="bb-field" autoComplete="off" maxLength={60} value={row.name}
               onChange={(e) => change({ name: e.target.value })} />
      </label>
      <label className="bb-label">
        <span>What is it?</span>
        <select className="bb-field" value={row.kind} onChange={(e) => change({ kind: e.target.value, account: "" })}>
          {KINDS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      <label className="bb-label">
        <span>Where do its lines go?</span>
        <select className="bb-field" value={row.account} onChange={(e) => change({ account: e.target.value })}>
          <option value="">A new account in your books</option>
          {choices.map((c) => <option key={c.account} value={c.account}>{c.name}</option>)}
        </select>
      </label>
      {used.has(row.account) ? (
        <p className="bb-muted">
          This account has lines in your books already, so it needs no starting balance.
        </p>
      ) : (
        <React.Fragment>
          <p>
            {cents === null ? ask : `On ${date} you ${owed ? "owed" : "had"} ${m.cents(cents)}. Right?`}
          </p>
          <label className="bb-label">
            <span>
              {row.given ? given : start}
            </span>
            <Amount sign={m.sign} value={row.amount} wrong={!!row.amount.trim() && cents === null}
                    set={(amount) => change({ amount })} />
          </label>
        </React.Fragment>
      )}
    </div>
  );
}
