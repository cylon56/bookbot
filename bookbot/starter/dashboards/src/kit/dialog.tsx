// The one dialog of the pages, and the message after a save.
//
// It is a native <dialog>, opened with showModal(): the browser keeps the focus in it, closes it with Escape and
// makes the page behind it quiet. It holds a stack of views (a list of transactions, then one of them), with Back.
// Closing gives the focus back to the row or the card that opened it. A view that has a change that is not saved
// says so (useUnsaved), and then the dialog asks before it drops it.
//
// Each panel is a React tree of its own part of the page, and there is no root of the page to put a dialog in. So
// each panel can be the host (DialogHost), and the first one that is there is it.
import React from "react";
import { canSave, saveNow, useStore } from "./store";
import { useSimple } from "./simple-view";

let shown = { views: [], toast: null, asking: null, host: "" };
let unsaved = false;
let opener = null;
let count = 0;
const hosts = new Set();
const listeners = new Set();
const subscribe = (listener) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};
function change(values) {
  shown = { ...shown, ...values };
  for (const listener of [...listeners]) listener();
}
const useShown = () => React.useSyncExternalStore(subscribe, () => shown);

const active = () => (typeof document === "undefined" ? null : document.activeElement);

// What to focus again: the element, or the one that took its place after the data was loaded again.
function focusOn(target) {
  if (!target) return;
  const { element, key } = target;
  const sameKey = () => [...document.querySelectorAll("[data-opener]")].find((el) => el.dataset.opener === key);
  const found = element && element.isConnected ? element : key ? sameKey() : null;
  if (found && typeof found.focus === "function") found.focus();
}
const targetNow = () => {
  const element = active();
  const from = element && element.closest ? element.closest("[data-opener]") : null;
  return { element: from || element, key: from ? from.dataset.opener : "" };
};

// Open a view: { title, Comp, props }. In an open dialog it comes on top of the one that shows. Comp.bankTitle: its
// title is a name that the bank wrote. The row of buttons of a view has the class bb-actions: it stays at the foot of
// the dialog, whatever scrolls above it.
export function openView(title, Comp, props = {}) {
  guarded(() => {
    count += 1;
    const from = targetNow();
    if (!shown.views.length) opener = from;
    change({ views: [...shown.views, { id: count, title, Comp, props, from }] });
  });
}

// Another view in the place of the one that shows (the next transaction of a list).
export function turnView(title, Comp, props = {}) {
  guarded(() => {
    count += 1;
    const last = shown.views[shown.views.length - 1];
    change({ views: [...shown.views.slice(0, -1), { id: count, title, Comp, props, from: last && last.from }] });
  });
}

// Another title for the view that shows, when it is one of Comp. The view stays as it is.
export function renameView(Comp, title) {
  const last = shown.views[shown.views.length - 1];
  if (!last || last.Comp !== Comp || last.title === title) return;
  change({ views: [...shown.views.slice(0, -1), { ...last, title }] });
}

// Do something that drops the view that shows: at once, or after the person said yes.
export function guarded(act) {
  if (!unsaved) act();
  else change({ asking: { act, from: targetNow() } });
}

export const closeAll = () => guarded(end);
function end() {
  unsaved = false;
  change({ views: [], asking: null });
}

export const goBack = () => guarded(back);
function back() {
  if (shown.views.length < 2) {
    end();
    return;
  }
  const { from } = shown.views[shown.views.length - 1];
  unsaved = false;
  change({ views: shown.views.slice(0, -1), asking: null });
  setTimeout(() => focusOn(from), 0); // When the list is drawn again.
}

// The view is done (its change is saved): back to the list, or close.
export function viewDone() {
  unsaved = false;
  back();
}

// Tell the dialog that the view has (or has no more) a change that is not saved.
export function useUnsaved(is) {
  React.useEffect(() => {
    unsaved = is;
    if (!is || typeof window === "undefined") return undefined;
    const stop = (e) => e.preventDefault(); // The browser asks before the page goes away.
    window.addEventListener("beforeunload", stop);
    return () => {
      unsaved = false;
      window.removeEventListener("beforeunload", stop);
    };
  }, [is]);
}

// ---- The message after a save ----

// text: what was done. commit: the change that Undo takes back, and only while it is the newest one.
export const say = (text, commit = "", undo = "Undo") => {
  change({ toast: { text, commit, undo, busy: false } });
};

function Toast({ toast }) {
  const store = useStore();
  const press = async () => {
    if (shown.toast !== toast || toast.busy) return; // A double click is one Undo.
    const now = { ...toast, busy: true };
    change({ toast: now });
    try {
      const done = await saveNow("changes.undo", { expect: toast.commit });
      if (toast.undo === "Undo") say("Taken back. Your books are as they were before.", done.commit, "Put it back");
      else say("Your change is in the books again.", done.commit, "Undo");
    } catch (e) {
      say(e.message);
    }
  };
  return (
    <div className="bb bb-toast">
      <span>{toast.text}</span>
      {toast.commit && canSave(store) ? (
        <button type="button" className="bb-button bb-main" aria-disabled={toast.busy}
                onClick={press}>
          {toast.undo}
        </button>
      ) : null}
      <button type="button" className="bb-button" onClick={() => change({ toast: null })}>OK</button>
    </div>
  );
}

// ---- The dialog ----

// A link to a page of Fava for a person who knows accounting. The simple view has none.
export function Expert({ href, children }) {
  return useSimple() || !href ? null : <a className="bb-button" href={href}>{children}</a>;
}

function Dialog({ views, toast, asking, ledger }) {
  const box = React.useRef(null);
  const title = React.useRef(null);
  const view = views[views.length - 1];
  React.useEffect(() => {
    const el = box.current;
    if (el && el.showModal && !el.open) el.showModal();
    return () => {
      if (el && el.open) el.close();
      focusOn(opener);
    };
  }, []);
  React.useEffect(() => {
    if (title.current) title.current.focus();
  }, [view.id]);
  const { Comp } = view;
  // Escape: the event is stopped, so that the dialog can ask first. Some browsers close it all the same after a second
  // Escape: then it opens again to ask.
  const cancel = (e) => {
    e.preventDefault();
    closeAll();
  };
  const closed = () => {
    if (!shown.views.length) return;
    closeAll();
    if (shown.asking && box.current && !box.current.open) box.current.showModal();
  };
  return (
    <dialog ref={box} className="bb bb-dialog" aria-labelledby="bb-dialog-title"
            onCancel={cancel} onClose={closed}>
      <div className="bb-dialog-head">
        {views.length > 1 ? <button type="button" className="bb-button" onClick={goBack}>Back</button> : null}
        <h2 id="bb-dialog-title" tabIndex={-1} ref={title}>
          {Comp.bankTitle ? <span data-bank-text="1">{view.title}</span> : view.title}
        </h2>
        <button type="button" className="bb-button" aria-label="Close" onClick={closeAll}>✕</button>
      </div>
      {asking ? <Asking act={asking.act} from={asking.from} /> : null}
      <div className="bb-dialog-body bb-dialog-scroll" key={view.id}><Comp ledger={ledger} {...view.props} /></div>
      <div role="status">{toast ? <Toast toast={toast} /> : null}</div>
    </dialog>
  );
}

function Asking({ act, from }) {
  const keep = React.useRef(null);
  React.useEffect(() => {
    if (keep.current) keep.current.focus();
  }, []);
  const stay = () => {
    change({ asking: null });
    focusOn(from);
  };
  const drop = () => {
    unsaved = false;
    change({ asking: null });
    act();
  };
  return (
    <div className="bb-dialog-body bb-ask" role="alert">
      <div className="bb-box">
        <p>Your change is not saved yet.</p>
        <div className="bb-row">
          <button type="button" className="bb-button bb-main" ref={keep} onClick={stay}>
            Keep editing
          </button>
          <button type="button" className="bb-button" onClick={drop}>Drop the change</button>
        </div>
      </div>
    </div>
  );
}

// The dialog and the message, in the first panel that is on the page.
export function DialogHost({ ledger }) {
  const id = React.useId();
  React.useEffect(() => {
    hosts.add(id);
    change({ host: [...hosts][0] });
    return () => {
      hosts.delete(id);
      const [first = ""] = hosts;
      if (!first) end(); // Another page of Fava: nothing of this dialog is left.
      change({ host: first });
    };
  }, []);
  const { host, views, toast, asking } = useShown();
  if (host !== id) return null;
  return (
    <React.Fragment>
      {views.length ? <Dialog views={views} toast={toast} asking={asking} ledger={ledger} /> : null}
      <div role="status">{toast && !views.length ? <Toast toast={toast} /> : null}</div>
    </React.Fragment>
  );
}
