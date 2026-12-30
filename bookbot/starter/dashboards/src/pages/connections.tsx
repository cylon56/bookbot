// Data & Connections: each bank and each file that feeds the books, how it is, and all that a household does with it:
// check, confirm, connect, add a file, and the automatic checks. Each problem says the one thing to do. A color is
// never the only sign, and a bank whose last check failed is never shown as up to date.
import React from "react";
import {
  ATTENTION, Empty, GOOD, JobBox, Note, Table, ageWords, answered, canSave, check, connections, dashboardUrl,
  dateName, inColor, openConnect, openFile, panel, plural, saveNow, say, table, useStore,
} from "@kit";

const NOBODY = "To see your banks here, open your books with “My Books”, or run: bookbot open";

// "Checked today" and the like. A check that failed comes first: the numbers of before do not hide it.
export function stateWords(bank) {
  const good = bank.last_good ? `Last good check: ${ageWords(bank.last_good)}.` : "No good check yet.";
  return bank.failed ? `The last check did not work. ${good}` : good;
}

function Todo({ bank, problem, all }) {
  const store = useStore();
  if (!canSave(store) || !problem.act) return null;
  const acts = {
    check: ["Check now", () => check(bank.id)],
    accounts: ["Choose the accounts", () => openConnect({ step: bank.id })],
    connect: ["Connect it again", () => openConnect({ step: bank.id, renew: true })],
    drop: ["Add a file", () => openFile({ banks: all.banks, accounts: all.accounts, step: bank.id })],
  };
  const [words, act] = acts[problem.act] || [];
  return act ? (
    <button type="button" className="bb-button" data-opener={`todo ${bank.id} ${problem.act}`} onClick={act}
            aria-label={`${words}: ${bank.name}`}>
      {words}
    </button>
  ) : null;
}

function Bank({ bank, all }) {
  const store = useStore();
  const busy = !!store.job && store.job.state === "running";
  const { budget } = bank;
  const none = budget && budget.used >= budget.limit;
  const calm = !bank.problems.length;
  const color = calm ? GOOD : ATTENTION;
  return (
    <li className="bb-box bb-group">
      <h3>{bank.name}</h3>
      <p className="bb-muted">{bank.kind === "connection" ? "Connected with SimpleFIN" : "From files that you add"}</p>
      <p style={inColor(color)}>{`${calm ? "✓" : "!"} ${stateWords(bank)}`}</p>
      <p>{bank.newest_line ? `Its newest line is of ${dateName(bank.newest_line)}.` : "It has no lines yet."}</p>
      {budget ? <p>{`${budget.used} of ${budget.limit} checks used today.`}</p> : null}
      {bank.problems.map((p, i) => (
        <div key={i} className="bb-warn">
          <p>{p.text}</p>
          {p.todo ? <p>{p.todo}</p> : null}
          {p.act === "check" ? null : <Todo bank={bank} problem={p} all={all} />}
        </div>
      ))}
      {canSave(store) ? (
        <div className="bb-row">
          <button type="button" className="bb-button bb-main" disabled={!!none} aria-disabled={busy}
                  aria-label={`Check now: ${bank.name}`} onClick={() => !busy && check(bank.id)}>
            Check now
          </button>
          {none ? <span>All checks of today are used. You can check again tomorrow.</span> : null}
          {bank.kind === "file" ? (
            <button type="button" className="bb-button" data-opener={`file ${bank.id}`}
                    aria-label={`Add a file: ${bank.name}`}
                    onClick={() => openFile({ banks: all.banks, accounts: all.accounts, step: bank.id })}>
              Add a file
            </button>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

function Banks({ all, ledger }) {
  const store = useStore();
  const busy = !!store.job && store.job.state === "running";
  const can = canSave(store);
  const wait = `${plural(all.waits, "line waits", "lines wait")} for you`;
  const one = all.wrong_place === 1;
  const files = `${plural(all.wrong_place, "file")} in the folder for bank files (inbox)`;
  const noBank = `${files} ${one ? "belongs" : "belong"} to no bank yet.`;
  return (
    <div className="bb-stack">
      <JobBox />
      {all.waits ? (
        <div className="bb-row">
          <span>{`${wait} to say what ${all.waits === 1 ? "it is" : "they are"}.`}</span>
          <a className="bb-button" href={dashboardUrl(ledger, "To sort")}>Open the lines that wait</a>
        </div>
      ) : null}
      {can && all.banks.length > 1 ? (
        <div className="bb-row">
          <button type="button" className="bb-button bb-main" aria-disabled={busy} onClick={() => !busy && check("*")}>
            Check all now
          </button>
        </div>
      ) : null}
      {all.banks.length ? (
        <ul className="bb-list bb-stack">
          {all.banks.map((b) => <Bank key={b.id} bank={b} all={all} />)}
        </ul>
      ) : <Empty>No bank is set up yet. Connect one, or add a file of your bank.</Empty>}
      {all.wrong_place ? (
        <p className="bb-warn">
          {`${noBank} Add ${one ? "it" : "them"} here with “Add a bank file”.`}
        </p>
      ) : null}
    </div>
  );
}

const banks = panel({
  title: "Your banks and files",
  load: ({ ledger }) => answered(connections, (all) => <Banks all={all} ledger={ledger} />, NOBODY),
});

// ---- A new bank ----

function Add({ all }) {
  if (!canSave(useStore())) return <Empty>These books are open for reading only.</Empty>;
  return (
    <div className="bb-stack">
      {all.can_connect ? (
        <div>
          <p>With SimpleFIN, bookbot gets the new lines of your bank on its own.</p>
          <div className="bb-row">
            <button type="button" className="bb-button bb-main" data-opener="connect" onClick={() => openConnect()}>
              Connect a bank (SimpleFIN)
            </button>
          </div>
        </div>
      ) : null}
      <div>
        <p>Or download a file from the site of your bank (CSV, OFX, QFX or QIF), and add it here.</p>
        <div className="bb-row">
          <button type="button" className="bb-button" data-opener="file"
                  onClick={() => openFile({ banks: all.banks, accounts: all.accounts })}>
            Add a bank file
          </button>
        </div>
      </div>
    </div>
  );
}

const add = panel({
  title: "Add a bank or a card",
  width: "50%",
  load: () => answered(connections, (all) => <Add all={all} />, NOBODY),
});

// ---- Automatic checks ----

// A check in plain English: "2 new lines, 1 waits for you", or what went wrong.
export function runWords(run) {
  const failed = run.parts.filter((p) => !p.ok).map((p) => `${p.name}: ${p.said}`);
  const waits = run.waits ? `, ${run.waits} ${run.waits === 1 ? "waits" : "wait"} for you` : "";
  const came = run.new ? `${plural(run.new, "new line")}${waits}` : run.parts.some((p) => p.ok) ? "Nothing new" : "";
  return [came, ...failed, ...run.said].filter(Boolean).join(". ").replace(/\.\./g, ".");
}

function Automatic({ automatic }) {
  const can = canSave(useStore());
  const [time, setTime] = React.useState(automatic.time);
  const [busy, setBusy] = React.useState(false);
  const save = async (on, when, words) => {
    if (busy) return;
    setBusy(true);
    try {
      const done = await saveNow("prefs.save", { automation: { morning_check: on, time: when } });
      say(words, done.commit);
    } catch (e) {
      say(e.message);
    }
    setBusy(false);
  };
  const good = /^([01]\d|2[0-3]):[0-5]\d$/.test(time);
  const [on, off] = [`The morning check is on, at ${automatic.time}.`, "The morning check is off."];
  return (
    <div className="bb-stack">
      {can ? (
        <React.Fragment>
          <label className="bb-check">
            <input type="checkbox" checked={automatic.on} disabled={busy}
                   onChange={(e) => save(e.target.checked, automatic.time, e.target.checked ? on : off)} />
            <span>Check my banks each morning</span>
          </label>
          <div className="bb-row">
            <label className="bb-label">
              <span>At this time</span>
              <input className="bb-field" type="time" value={time} onChange={(e) => setTime(e.target.value)} />
            </label>
            <button type="button" className="bb-button" disabled={!good || time === automatic.time || busy}
                    onClick={() => save(automatic.on, time, `The time is ${time} now.`)}>
              Save the time
            </button>
          </div>
        </React.Fragment>
      ) : <p>{automatic.on ? on : off}</p>}
      <p className="bb-muted">
        It runs once a day while your books are open in the background: at this time, or as soon as the computer is
        awake after it. It adds new lines and sorts them with your rules. It never changes a line that is in your books.
      </p>
      <Table {...table([
        { field: "day", headerName: "When", minWidth: 150, valueFormatter: (v, r) => `${dateName(v)}, ${r.at}` },
        { field: "ok", headerName: "How it went", valueFormatter: (v) => (v ? "✓ Good" : "! Not all of it worked"),
          color: (r) => (r.ok ? GOOD : ATTENTION) },
        { field: "words", headerName: "What came in", minWidth: 220 },
      ], automatic.runs.map((r) => ({ ...r, words: runWords(r) })), { message: "No automatic check yet." })} />
    </div>
  );
}

const automatic = panel({
  title: "Automatic checks",
  width: "50%",
  load: () => answered(connections, ({ automatic: a }) => (
    <Automatic key={`${a.on} ${a.time}`} automatic={a} />
  ), NOBODY),
});

const how = panel({
  title: "How this works",
  load: async () => (
    <Note>
      Each check first shows what would come in. Nothing is in your books before you confirm. The access to your bank is
      saved securely on this computer, never in your books.
    </Note>
  ),
});

export default {
  name: "Data & Connections",
  panels: [banks, add, automatic, how],
};
