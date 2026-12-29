// A bank file from the computer of the person: dropped here, or chosen. bookbot looks what is in it, the person says
// which bank and account it is of, and bookbot shows what it saves. The name of the file stays on this page: bookbot
// gets only its kind. A PDF or an Excel file is refused here, with what to download instead.
import React from "react";
import { check, saveNow, uploadFile } from "./store";
import { openView, say, useUnsaved, viewDone } from "./dialog";
import { dateName } from "./dates";
import { plural } from "./format";
import { LookOver, Problem, useSaving } from "./tx-modal";

export const TYPES = ["csv", "ofx", "qfx", "qbo", "qif"]; // bookbot.fava.household_actions.UPLOAD_TYPES
const MOST = 20 * 1024 * 1024; // UPLOAD_MAX, the same limit.
const INSTEAD = "Go back to your bank and download the same days as CSV, OFX, QFX or QIF, then drop that file here.";

// Why a file cannot be taken, by its name and size, or "".
export function whyNot(name, size) {
  const type = /\.([^.]+)$/.exec(name)?.[1].toLowerCase() || "";
  if (type === "pdf") return `This is a PDF: a picture of a statement, with no lines that bookbot can read. ${INSTEAD}`;
  if (["xls", "xlsx", "xlsm", "numbers", "ods"].includes(type)) {
    return `This is an Excel file, and bookbot does not read those. ${INSTEAD}`;
  }
  if (!TYPES.includes(type)) return `This is not a file of a bank that bookbot can read. ${INSTEAD}`;
  if (!size) return "This file is empty. Download it again.";
  return size > MOST ? "This file has more than 20 MB. Download fewer days in one file." : "";
}
const typeOf = (name) => name.split(".").pop().toLowerCase();

// Open the dialog for a file. step: the bank that it is of, when the person pressed "Add a file" there.
export const openFile = ({ banks, accounts, step = "" }) =>
  openView("Add a bank file", AddFile, { banks, accounts, step });

function Drop({ take, working }) {
  const [over, setOver] = React.useState(false);
  const chosen = (list) => {
    if (list && list.length && !working) take(list[0]);
  };
  const stop = (e, is) => {
    e.preventDefault();
    setOver(is);
  };
  return (
    <div className="bb-box" onDragOver={(e) => stop(e, true)} onDragLeave={(e) => stop(e, false)}
         onDrop={(e) => {
           stop(e, false);
           chosen(e.dataTransfer && e.dataTransfer.files);
         }}>
      <p>{over ? "Let go to add this file." : "Drop the file here, or choose it from your computer."}</p>
      <label className="bb-label">
        <span>A CSV, OFX, QFX or QIF file of your bank</span>
        <input className="bb-field" type="file" accept={TYPES.map((t) => `.${t}`).join(",")} disabled={working}
               onChange={(e) => chosen(e.target.files)} />
      </label>
      {working ? <p role="status">bookbot looks at the file…</p> : null}
    </div>
  );
}

function AddFile({ banks, accounts, step }) {
  const [got, setGot] = React.useState(null);
  const [error, setError] = React.useState("");
  const [working, setWorking] = React.useState(false);
  const take = async (file) => {
    setError("");
    const why = whyNot(file.name, file.size);
    if (why) {
      setError(why);
      return;
    }
    setWorking(true);
    try {
      const answer = await uploadFile(file, typeOf(file.name));
      if (answer.file.problem) setError(answer.file.problem);
      else setGot(answer);
    } catch (e) {
      setError(e.message);
    }
    setWorking(false);
  };
  if (got) return <OfWhom got={got} banks={banks} accounts={accounts} step={step} />;
  return (
    <div className="bb-stack">
      <Drop take={take} working={working} />
      <Problem text={error} />
    </div>
  );
}

const NEW = "";
const ofKind = (bank, kind) => bank.kind === "file" && (bank.connector || kind) === kind;

function OfWhom({ got, banks, accounts, step }) {
  const { file, upload_id: uploadId } = got;
  const known = banks.filter((b) => ofKind(b, file.kind));
  const [bank, setBank] = React.useState(known.some((b) => b.id === step) ? step : NEW);
  const [name, setName] = React.useState("");
  const [account, setAccount] = React.useState("");
  const [more, setMore] = React.useState([]); // The accounts that the person opened here.
  const [preset, setPreset] = React.useState(file.presets[0] || "");
  const [key, setKey] = React.useState(file.keys[0] || "");
  const saving = useSaving({ done: (saved) => {
    say("This bank is in your books now. bookbot looks at its lines.");
    viewDone();
    check(saved.step);
  } });
  useUnsaved(!!name.trim());
  if (saving.stage) return <LookOver saving={saving} title="This is what bookbot saves" />;
  const add = () => {
    viewDone();
    check(bank, { uploadId });
  };
  const look = () => saving.look({ action: "sources.add", input: {
    upload_id: uploadId, name: name.trim(), account, ...(preset ? { preset } : {}),
    ...(key ? { account_key: key } : {}) } });
  const days = file.first_day ? `, ${dateName(file.first_day)} to ${dateName(file.last_day)}` : "";
  const list = [...accounts, ...more];
  return (
    <div className="bb-box">
      <p>{`This file has ${plural(file.lines, "line")}${days}.`}</p>
      {known.length ? (
        <label className="bb-label">
          <span>Which bank or card is it of?</span>
          <select className="bb-field" value={bank} onChange={(e) => setBank(e.target.value)}>
            {known.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            <option value={NEW}>A new one</option>
          </select>
        </label>
      ) : null}
      {bank !== NEW ? (
        <div className="bb-row">
          <button type="button" className="bb-button bb-main" onClick={add}>Look at its lines</button>
        </div>
      ) : (
        <React.Fragment>
          <label className="bb-label">
            <span>The name of the bank or card</span>
            <input className="bb-field" autoComplete="off" maxLength={60} value={name}
                   onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="bb-label">
            <span>The account in your books</span>
            <select className="bb-field" value={account} onChange={(e) => setAccount(e.target.value)}>
              <option value="">Choose one</option>
              {list.map((a) => <option key={a.account} value={a.account}>{a.name}</option>)}
            </select>
          </label>
          <NewAccount taken={list} made={(a) => {
            setMore([...more, a]);
            setAccount(a.account);
          }} />
          {file.presets.length > 1 ? (
            <label className="bb-label">
              <span>More than one kind of file looks like this. Which one is it?</span>
              <select className="bb-field" value={preset} onChange={(e) => setPreset(e.target.value)}>
                {file.presets.map((p) => <option key={p} value={p}>{p.replace(/-/g, " ")}</option>)}
              </select>
            </label>
          ) : null}
          {file.keys.length > 1 ? (
            <label className="bb-label">
              <span>The file has more than one account. Which one?</span>
              <select className="bb-field" value={key} onChange={(e) => setKey(e.target.value)}>
                {file.keys.map((k) => <option key={k} value={k}>{k.replace("-", ", ends with ")}</option>)}
              </select>
            </label>
          ) : null}
          <Problem text={saving.error} />
          <div className="bb-row">
            <button type="button" className="bb-button bb-main" disabled={!name.trim() || !account}
                    aria-disabled={saving.working} onClick={look}>
              Look it over
            </button>
          </div>
        </React.Fragment>
      )}
    </div>
  );
}

// An account that is not in the books yet. The button says all that it does.
const KINDS = [["Assets:Bank:Checking", "Checking account"], ["Assets:Bank:Savings", "Savings account"],
               ["Liabilities:CreditCard", "Credit card"]];

function NewAccount({ taken, made }) {
  const [kind, setKind] = React.useState("");
  const [error, setError] = React.useState("");
  const busy = React.useRef(false);
  const names = new Set(taken.map((a) => a.account));
  const found = KINDS.find(([account]) => account === kind);
  let n = 1;
  while (kind && names.has(n === 1 ? kind : `${kind}-${n}`)) n += 1;
  const account = n === 1 ? kind : `${kind}-${n}`;
  const title = found ? `${found[1]}${n > 1 ? ` ${n}` : ""}` : "";
  const open = async () => {
    if (busy.current) return;
    busy.current = true;
    setError("");
    try {
      await saveNow("accounts.add", { account });
      made({ account, name: title });
      setKind("");
    } catch (e) {
      setError(e.message);
    }
    busy.current = false;
  };
  return (
    <React.Fragment>
      <label className="bb-label">
        <span>Not in the list? Open a new one</span>
        <select className="bb-field" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">No, it is in the list</option>
          {KINDS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      {kind ? (
        <div className="bb-row">
          <button type="button" className="bb-button" onClick={open}>{`Open “${title}” in your books`}</button>
        </div>
      ) : null}
      <Problem text={error} />
    </React.Fragment>
  );
}
