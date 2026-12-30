// The strip at the top of each tab: + Add cash, when the banks were checked, the way to the help page, and the last
// change with Undo or "Put it back". In read-only mode it says when the banks were checked, and has no button.
import React from "react";
import { HELP, bankChecks, canSave, lastChanges, saveNow, session, useStore } from "./store";
import { openView, say, viewDone } from "./dialog";
import { dateName, dayDiff, daysSince } from "./dates";
import { dashboardUrl } from "./link";
import { Empty, panel } from "./panel";
import { openCash } from "./cash-modal";
import { LookOver, Problem, useSaving } from "./tx-modal";

// "today", "yesterday" or "12 days ago".
export function ageWords(day) {
  const days = daysSince(day);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}

// The age of the last good check in words. banks: the answer of bookbot, each with the day of its last good check. A
// bank that was not checked with the others is named, so that a good check of one does not hide a problem of another.
export function bankWords(banks) {
  if (!banks.length) return "No bank is set up yet.";
  const failed = banks.filter((b) => b.failed);
  if (failed.length) {
    const good = failed[0].last_refresh ? ` Its last good check: ${ageWords(failed[0].last_refresh)}.` : "";
    return `The last check of ${failed[0].name} did not work.${good}`;
  }
  const days = banks.map((b) => b.last_refresh).filter(Boolean).sort();
  if (!days.length) return "Banks not checked yet.";
  const newest = days[days.length - 1];
  const never = banks.find((b) => !b.last_refresh);
  const oldest = never || banks.find((b) => b.last_refresh === days[0]);
  const late = never || dayDiff(days[0], newest) > 1;
  const other = late ? ` ${oldest.name}: ${never ? "not checked yet" : ageWords(days[0])}.` : "";
  return `Banks checked ${ageWords(newest)}.${other}`;
}

const takenBack = (last) => last.what.startsWith("Took back: ");
const undoWord = (last) => (takenBack(last) ? "Put it back" : "Undo");
const nameOf = (last) => `${last.what}${last.detail ? ` (${last.detail})` : ""}`;

function said(last, done) {
  if (takenBack(last)) say("Your change is in the books again.", done.commit, "Undo");
  else say("Taken back. Your books are as they were before.", done.commit, "Put it back");
}

// The last change, when it can be taken back: { what, detail, date, commit, here }. One that these pages made goes back
// with one press. For any other one (an import, a command) a dialog says first what goes back.
function LastChange({ last }) {
  const [busy, setBusy] = React.useState(false);
  const pressed = React.useRef(false); // A double click is one Undo.
  const press = async () => {
    if (!last.here) {
      openView(takenBack(last) ? "Put this back?" : "Take this back?", UndoOther, { last });
      return;
    }
    if (pressed.current) return;
    pressed.current = true;
    setBusy(true);
    try {
      said(last, await saveNow("changes.undo", { expect: last.commit }));
    } catch (e) {
      say(e.message);
    }
    pressed.current = false;
    setBusy(false);
  };
  const from = last.here || /outside these pages/.test(last.what) ? "" : ", not made on these pages";
  return (
    <React.Fragment>
      <span>{`Last change${from}: ${nameOf(last)}, ${ageWords(last.date)}.`}</span>
      <button type="button" className="bb-button" aria-disabled={busy} onClick={press}>{undoWord(last)}</button>
    </React.Fragment>
  );
}

function UndoOther({ last }) {
  const saving = useSaving({ done: (done) => {
    said(last, done);
    viewDone();
  } });
  React.useEffect(() => {
    saving.look({ action: "changes.undo", input: { expect: last.commit } });
  }, []);
  return (
    <React.Fragment>
      <p>{`This change was not made on these pages: ${nameOf(last)}, on ${dateName(last.date)}.`}</p>
      {saving.stage ? (
        <LookOver saving={saving} title="This is what changes" save={undoWord(last)} back="Leave it"
                  onBack={viewDone} />
      ) : saving.error ? <Problem text={saving.error} /> : <Empty>One moment…</Empty>}
    </React.Fragment>
  );
}

function Strip({ ledger, mode, banks, last }) {
  const can = canSave(useStore());
  if (mode === "none") {
    return <p className="bb-muted">These pages are open for reading. To change something, run: bookbot open</p>;
  }
  return (
    <div className="bb-row">
      {can ? <button type="button" className="bb-button bb-main" onClick={openCash}>+ Add cash</button> : null}
      <span className="bb-grow">{banks}</span>
      {can ? <a className="bb-button" href={dashboardUrl(ledger, "Data & Connections")}>Your banks</a> : null}
      {can ? <a className="bb-button" href={HELP}>Help</a> : null}
      {can && last ? <LastChange key={last.commit} last={last} /> : null}
    </div>
  );
}

export const topStrip = panel({
  title: "Your books",
  load: async ({ ledger }) => {
    const mode = await session();
    if (mode === "none") return <Strip mode={mode} />;
    const [banks, changes] = await Promise.all([
      bankChecks().then(bankWords, (e) => e.message),
      mode === "household" ? lastChanges().catch(() => null) : null,
    ]);
    const last = changes && changes.can_undo ? changes.changes[0] : null;
    return <Strip ledger={ledger} mode={mode} banks={banks} last={last} />;
  },
});
