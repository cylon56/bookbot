// The simple view: the pages without the accounting parts of Fava. dashboard-prefs.yaml turns it on (view.simple).
//
// It sets one class on the page, `simple-books`, and a style that hides the sidebar of Fava (with its links to the
// journal, the query page, the editor and the trial balance), the filter boxes of its header, and its request to load
// the page again when a file changed: these pages load their own data after a save. The style hides
// elements and removes none: when a newer Fava has another layout, a rule meets nothing, and the page still works. It
// counts only while the dashboards are on the page (:has), so every other page of Fava stays as it is.
import React from "react";
import { canSave, saveNow, settings, useStore } from "./store";
import { installStyle } from "./theme";
import { say } from "./dialog";

export const SIMPLE = "simple-books";
const PAGE = `html.${SIMPLE}:has(#favaDashboardsApp)`;
const STYLE = `
${PAGE} body > aside, ${PAGE} body > .aside-buttons, ${PAGE} body > div > aside, ${PAGE} .aside-buttons,
${PAGE} body > header form, ${PAGE} body > header input, ${PAGE} body > header .reload-page,
${PAGE} .notifications .warning { display: none; }
${PAGE} { --aside-width: 0px; }
`;

// Set the class of the page to what the settings say. Each panel calls it: the class is there with the first one.
export function applySimpleView(simple) {
  installStyle("bookbot-simple", STYLE);
  if (typeof document === "undefined" || !document.documentElement || !document.documentElement.classList) return;
  document.documentElement.classList.toggle(SIMPLE, !!simple);
}

// True in the simple view, and while nobody knows yet: a link to an accounting page never comes and goes away again.
export function useSimple() {
  const found = useStore().settings;
  React.useEffect(() => {
    settings();
  }, []);
  return found ? found.simple : true;
}

// The two choices about how the pages look, on the Overview.
export function ViewChoices() {
  const store = useStore();
  const [busy, setBusy] = React.useState(false);
  const found = store.settings;
  if (!found) return <p className="bb-muted">One moment…</p>;
  if (!canSave(store)) {
    const taxes = found.taxes ? "includes" : "leaves out";
    const menu = found.simple ? "hidden" : "there";
    return (
      <p className="bb-muted">
        {`Spending ${taxes} taxes. The accounting menu is ${menu}.`}
      </p>
    );
  }
  const save = async (view, text) => {
    if (busy) return;
    setBusy(true);
    try {
      const done = await saveNow("prefs.save", { view });
      say(text, done.commit);
    } catch (e) {
      say(e.message);
    }
    setBusy(false);
  };
  return (
    <div>
      <label className="bb-check">
        <input type="checkbox" checked={!found.simple} disabled={busy}
               onChange={(e) => save({ simple: !e.target.checked },
                                     e.target.checked ? "The accounting menu is there now."
                                         : "The accounting menu is hidden.")} />
        <span>Show accounting menu (experts)</span>
      </label>
      <label className="bb-check">
        <input type="checkbox" checked={found.taxes} disabled={busy}
               onChange={(e) => save({ spending_includes_taxes: e.target.checked },
                                     e.target.checked ? "Spending includes taxes now."
                                         : "Spending leaves out taxes now.")} />
        <span>Count taxes as spending</span>
      </label>
    </div>
  );
}
