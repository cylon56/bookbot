// The one part of the pages that talks to bookbot (/_bookbot/). Every other file asks this one.
//
// Who answers there decides what a page can do (mode):
//   household   `bookbot open`: the pages can save. Each save is a preview, then the commit of exactly that preview.
//   read-only   `bookbot fava --read-only`: the pages show all, and save nothing.
//   none        plain `bookbot fava`, where nobody answers, or a server that is gone. The numbers come from Fava
//               itself, so they still show. There is nothing to save with, so no page has a button to change a thing.
//
// After a save the number `epoch` goes up. Each panel that is open loads its data again (useLoaded), with a new
// ledger object (freshLedger), so that no answer from before the save is used again (query.tsx).
import React from "react";
import { base } from "./link";
import { plainName } from "./format";

const ROOT = "/_bookbot/";
const CSRF_HEADER = "X-Bookbot-CSRF"; // bookbot.fava.household_wsgi

let state = { mode: "none", epoch: 0, settings: null };
const listeners = new Set();
const subscribe = (listener) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};
function change(values) {
  state = { ...state, ...values };
  for (const listener of [...listeners]) listener();
}

export const useStore = () => React.useSyncExternalStore(subscribe, () => state);
export const canSave = (store) => store.mode === "household";

// ---- Requests ----

// What bookbot refused, in its own plain words. code: one of household_actions.CODES, or "gone" when nobody answers.
export class Refused extends Error {
  constructor(data, status = 0) {
    super(data.error || "bookbot could not do that.");
    this.code = data.code || "not-allowed";
    this.status = status;
    this.preview = data.preview || null;
  }
}
const GONE = "bookbot does not answer any more. Open your books again, and look at what was saved.";

async function ask(route, init = {}) {
  let answer;
  let data;
  try {
    answer = await fetch(ROOT + route, { credentials: "same-origin", cache: "no-store", ...init });
  } catch (e) {
    change({ mode: "none" });
    session.asked = null; // The next question looks if somebody answers again.
    throw new Refused({ code: "gone", error: GONE });
  }
  try {
    data = await answer.json();
  } catch (e) {
    data = {};
  }
  if (!answer.ok || !data || data.ok === false) throw new Refused(data || {}, answer.status);
  return data;
}

let csrf = "";

// Who answers at /_bookbot/. In household mode the server gives the cookie and the value that each POST sends back.
export function session({ again = false } = {}) {
  if (again) session.asked = null;
  if (!session.asked) {
    const asked = ask("session").catch(() => ({})).then((got) => {
      csrf = got.mode === "household" && got.csrf ? got.csrf : "";
      const mode = csrf ? "household" : got.mode === "read-only" ? "read-only" : "none";
      // Somebody answers again: the settings of before were the defaults or older ones, so the panels load again.
      if (mode !== state.mode) change({ mode, epoch: state.epoch + (state.settings && mode !== "none" ? 1 : 0) });
      return mode;
    });
    session.asked = asked;
  }
  return session.asked;
}
session.asked = null;

const get = (route, args = {}) => {
  const query = new URLSearchParams(args).toString();
  return ask(query ? `${route}?${query}` : route);
};

// A POST. A session that ended (the server started again, or a long night) is renewed one time, and the request is
// sent again: the person sees nothing of it, and what they typed is still there.
async function post(route, body) {
  await session();
  const send = () => ask(route, { method: "POST", body: JSON.stringify(body),
                                  headers: { "Content-Type": "application/json", [CSRF_HEADER]: csrf } });
  const used = csrf;
  try {
    return await send();
  } catch (e) {
    if (e.status !== 403) throw e;
    await session({ again: true });
    if (!csrf || csrf === used) throw e;
    try {
      return await send();
    } catch (second) {
      second.renewed = true;
      throw second;
    }
  }
}

// ---- What the pages read ----

export const entry = (place) => get("entry", place).then((got) => got.entry);
export const storeHistory = (place) => get("store-history", place);

// The names, the groups and the choices of dashboard-prefs.yaml, for all pages. When nobody answers any more: the last
// ones that were loaded, so the simple view stays as it is. With nobody to ask from the start: the defaults, and names
// made of the accounts. { asked, simple, taxes, name(account), groups, group(account), categories, transfers,
// mine, prefs, home, warning }. asked: false when these are only the defaults.
const OTHER = { id: "everything-else", name: "Everything else", color: "gray" }; // bookbot.dashboards.prefs.OTHER_ID

function settingsOf(got, lists) {
  const prefs = got ? got.prefs : null;
  const names = new Map(Object.entries((lists && lists.names) || {}));
  const byAccount = new Map(((prefs && prefs.categories) || []).map((c) => [c.account, c.group]));
  const groups = prefs ? prefs.groups : [OTHER];
  const known = new Map(groups.map((g) => [g.id, g]));
  return {
    asked: !!prefs,
    simple: prefs ? prefs.view.simple !== false : false,
    taxes: prefs ? prefs.view.spending_includes_taxes !== false : true,
    name: (account) => (/(^|:)Uncategorized$/.test(account) ? "Not sorted yet" : names.get(account)
        || plainName(account)),
    groups,
    group: (account) => known.get(byAccount.get(account)) || known.get(OTHER.id) || OTHER,
    categories: (lists && lists.categories) || [],
    transfers: (lists && lists.transfers) || [],
    prefs,
    warning: got ? got.warning || "" : "",
  };
}
export const DEFAULTS = settingsOf(null, null);

let loading = { epoch: -1, promise: null };
export function settings() {
  if (loading.epoch !== state.epoch) {
    const { epoch } = state;
    const promise = session().then(async (mode) => {
      if (mode === "none") return state.settings || DEFAULTS;
      try {
        return settingsOf(...(await Promise.all([get("prefs"), get("categories")])));
      } catch (e) {
        return state.settings || DEFAULTS;
      }
    }).then((found) => {
      if (epoch === state.epoch && state.settings !== found) change({ settings: found });
      return found;
    });
    loading = { epoch, promise };
  }
  return loading.promise;
}

// ---- What the pages save ----

export const preview = (action, input) => post("preview", { action, input });

// Save exactly what a preview showed: { sentences, commit }. commit: the change in the history, for Undo.
export async function commit(previewId) {
  try {
    return await post("commit", { preview_id: previewId });
  } finally {
    saved(); // Also after an error: the books may be other ones than this page shows.
  }
}

// Each open panel loads its data again.
export function saved() {
  change({ epoch: state.epoch + 1 });
}

// A preview and its commit in one step, for a change that a person sees whole on its button (Undo, one setting).
export async function saveNow(action, input) {
  const seen = await preview(action, input);
  return commit(seen.preview_id);
}

// ---- The data of a panel ----

// The ledger object for the data of now. Before the first save it is the one of fava-dashboards. After a save it is a
// new one, with the dates of the books asked again: a new entry can be the newest one.
const renewed = new WeakMap();
export function freshLedger(ledger) {
  const { epoch } = state;
  if (!epoch) return Promise.resolve(ledger);
  const known = renewed.get(ledger);
  if (known && known.epoch === epoch) return known.promise;
  const promise = datesOf().then((data) => ({ ...ledger, ...data }));
  renewed.set(ledger, { epoch, promise });
  return promise;
}

async function datesOf() {
  try {
    const filters = new URLSearchParams();
    const here = new URLSearchParams(window.location.search);
    for (const name of ["time", "account", "filter"]) if (here.get(name)) filters.set(name, here.get(name));
    const answer = await fetch(new URL(`${base()}/extension/FavaDashboards/v2_ledger?${filters}`,
                                       window.location.href).href);
    const { success, data } = await answer.json();
    return success ? data.ledgerData : {};
  } catch (e) {
    return {}; // The dates of before. The queries of the panel say what is wrong.
  }
}

// { value, error } of an async function of the ledger: load(ledger, settings). It runs again after a save and when one
// of deps changes. Until the new value is there, the old one stays: a panel does not blink.
export function useLoaded(ledger, load, deps = []) {
  const { epoch } = useStore();
  const [got, setGot] = React.useState({});
  React.useEffect(() => {
    let wanted = true;
    Promise.all([freshLedger(ledger), settings()])
      .then(([fresh, found]) => load(fresh, found))
      .then((value) => wanted && setGot({ value, done: true }),
            (error) => wanted && setGot({ error, done: true }));
    return () => {
      wanted = false;
    };
  }, [ledger, epoch, ...deps]);
  return got;
}
