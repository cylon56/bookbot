// A check of a bank, as the person sees it: what it does now, then what would come in, then Confirm. The job runs in
// the server (store.tsx), so it is still here after the page was loaded again.
import React from "react";
import { canSave, check, findJob, forgetJob, session, useStore } from "./store";
import { plural } from "./format";
import { Empty } from "./panel";
import { Problem } from "./tx-modal";

// What a check of one bank says: "3 new lines, into Checking and Card. 2 will wait for you."
export function partWords(part) {
  if (part.state === "failed") return part.sentences[0] || "This check did not work.";
  if (part.state !== "done") return "Not checked yet.";
  if (!part.new) return "Nothing new.";
  const into = part.accounts.length ? `, on ${part.accounts.join(" and ")}` : "";
  const sorted = part.new - part.waits;
  const rules = sorted > 0 ? `Your rules sort ${sorted}. ` : "";
  const them = part.waits === 1 ? "it is" : "they are";
  const waits = part.waits ? `${part.waits} will wait for you to say what ${them}.` : "";
  return `${plural(part.new, "new line")}${into}. ${rules}${waits}`;
}

function Parts({ parts }) {
  if (!parts.length) return null;
  return (
    <ul>
      {parts.map((p) => (
        <li key={p.id}>
          <strong>{p.name}</strong>
          {`: ${p.state === "failed" ? "not checked. " : ""}${partWords(p)}`}
        </li>
      ))}
    </ul>
  );
}

// What a panel shows of an answer of bookbot: show(answer), or why there is none. With nobody to ask: nobody.
export async function answered(asked, show, nobody) {
  if ((await session()) === "none") return <Empty>{nobody}</Empty>;
  try {
    return show(await asked());
  } catch (e) {
    return <Problem text={e.message} />;
  }
}

// The box of the job that runs, or that waits for an answer. Nothing when there is none.
export function JobBox() {
  const store = useStore();
  const pressed = React.useRef(""); // A double click is one Confirm.
  React.useEffect(() => {
    findJob();
  }, []);
  const { job } = store;
  if (!job || !canSave(store)) return null;
  const confirm = () => {
    if (pressed.current === job.preview_id) return;
    pressed.current = job.preview_id;
    check(job.step, { previewId: job.preview_id });
  };
  const running = job.state === "running";
  const lines = (job.parts || []).reduce((n, p) => n + (p.new || 0), 0);
  const asks = !running && !!job.preview_id;
  return (
    <div className="bb-box">
      <div role="status" aria-live="polite">
        {running ? <p>{job.progress || "One moment…"}</p> : null}
        {!running && job.state === "done" ? (
          <React.Fragment>
            <h3>{asks ? lines ? "This would come in" : "There is nothing new" : "Done"}</h3>
            {asks ? null : job.sentences.map((s, i) => <p key={i}>{s}</p>)}
          </React.Fragment>
        ) : null}
      </div>
      {!running && job.state === "failed" ? <Problem text={job.sentences.join(" ")} /> : null}
      {job.parts.length > 1 || asks ? <Parts parts={job.parts} /> : null}
      {running ? <p className="bb-muted">You can go to another page. The check goes on.</p> : (
        <div className="bb-row">
          {asks && lines ? (
            <button type="button" className="bb-button bb-main" onClick={confirm}>
              {`Confirm: add ${plural(lines, "line")}`}
            </button>
          ) : null}
          <button type="button" className="bb-button" onClick={forgetJob}>{asks && lines ? "Not now" : "OK"}</button>
        </div>
      )}
    </div>
  );
}
