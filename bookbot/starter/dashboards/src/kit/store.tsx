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
export const HELP = `${ROOT}help`; // The page that bookbot makes itself (household_help.py).
const CSRF_HEADER = "X-Bookbot-CSRF"; // bookbot.fava.household_wsgi

let state = { mode: "none", epoch: 0, settings: null, job: null };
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
    this.rows = data.rows || []; // The rows of a plan that stop it: { row: "edit 3", code, error }.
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

// A POST of JSON, or of a file as it is (type "application/octet-stream"). A session that ended (the server started
// again, or a long night) is renewed one time, and the request is sent again: the person sees nothing of it, and what
// they typed is still there.
async function post(route, body, type = "application/json") {
  await session();
  const send = () => ask(route, { method: "POST", body: type === "application/json" ? JSON.stringify(body) : body,
                                  headers: { "Content-Type": type, [CSRF_HEADER]: csrf } });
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
export const bankChecks = () => get("banks").then((got) => got.banks);
export const lastChanges = () => get("history");
export const connections = () => get("connections");
export const everythingOk = () => get("doctor").then((got) => got.rows);
export const versionNews = () => get("update");

// All lines that wait, the oldest first, and how the lines of each store were sorted before: { total, items, stores }.
// They come from bookbot and not from Fava, so a filter in the address takes none away. The books can change between
// two pages of the answer: then it starts again.
let waiting = { epoch: -1, promise: null };
export function allWaiting() {
  if (waiting.epoch !== state.epoch) {
    const promise = loadWaiting();
    waiting = { epoch: state.epoch, promise };
    promise.catch(() => {
      if (waiting.promise === promise) waiting = { epoch: -1, promise: null };
    });
  }
  return waiting.promise;
}
async function loadWaiting(tries = 3) {
  const items = [];
  const stores = {};
  let total = null;
  for (let offset = 0; offset !== null;) {
    const got = await get("waiting", { offset, limit: 500 });
    if (total !== null && got.total !== total && tries) return loadWaiting(tries - 1);
    total = got.total;
    items.push(...got.items);
    Object.assign(stores, got.stores);
    offset = got.next_offset;
  }
  return { total, items, stores };
}

// The names, the groups and the choices of dashboard-prefs.yaml, for all pages. When nobody answers any more: the last
// ones that were loaded, so the simple view stays as it is. With nobody to ask from the start: the defaults, and names
// made of the accounts. { asked, simple, taxes, name(account), groups, group(account), categories, transfers,
// accounts, order(account), hidden(account), cash, prefs, warning }. asked: false when these are only the defaults.
// order: the place of a bank, card or cash account in a list. cash: { account, untracked }, two accounts.
const OTHER = { id: "everything-else", name: "Everything else", color: "gray" }; // bookbot.dashboards.prefs.OTHER_ID
const CASH = { account: "Assets:Cash", untracked: "Expenses:Cash:Untracked" }; // bookbot.dashboards.prefs.CashPref
const LAST = 10000; // After each account that the preferences give a place.

function settingsOf(got, lists) {
  const prefs = got ? got.prefs : null;
  const names = new Map(Object.entries((lists && lists.names) || {}));
  const byAccount = new Map(((prefs && prefs.categories) || []).map((c) => [c.account, c.group]));
  const groups = prefs ? prefs.groups : [OTHER];
  const known = new Map(groups.map((g) => [g.id, g]));
  const own = new Map(((prefs && prefs.accounts) || []).map((a) => [a.account, a]));
  const cash = (prefs && prefs.cash) || CASH;
  return {
    asked: !!prefs,
    simple: prefs ? prefs.view.simple !== false : false,
    taxes: prefs ? prefs.view.spending_includes_taxes !== false : true,
    name: (account) => {
      if (/(^|:)Uncategorized$/.test(account)) return "Not sorted yet";
      return names.get(account) || (account === cash.untracked ? "Cash, not tracked" : plainName(account));
    },
    groups,
    group: (account) => known.get(byAccount.get(account)) || known.get(OTHER.id) || OTHER,
    categories: (lists && lists.categories) || [],
    transfers: (lists && lists.transfers) || [],
    accounts: (lists && lists.accounts) || [],
    order: (account) => own.get(account)?.order ?? LAST,
    hidden: (account) => !!own.get(account)?.hidden,
    cash,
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

// The setup token of SimpleFIN goes from the field to the server, one time. It is kept nowhere on the page.
export const claimToken = (token, step = "") => post("simplefin/claim", step ? { token, step } : { token });

// A bank file that a person dropped: { upload_id, file }. type: the end of its name. The name itself stays here.
export const uploadFile = (file, type) => post(`upload?type=${encodeURIComponent(type)}`, file,
                                               "application/octet-stream");

// ---- Jobs ----

// A job runs in the server, so it goes on when the page is loaded again. bookbot has one at a time. The check of a bank
// that this page shows (its preview, then the check itself) is `job` of the store.
const LOOK_MS = 400;
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

async function follow(id, show) {
  for (;;) {
    let job;
    try {
      job = await get(`jobs/${id}`);
    } catch (e) {
      job = { ok: false, id, kind: "", state: "failed", sentences: [e.message], parts: [], progress: "" };
    }
    show(job);
    if (job.state !== "running") return job;
    await pause(LOOK_MS);
  }
}

// Start a job and wait for its end: what it says at the end. show gets each step of it.
export async function runJob(route, body, show = () => {}) {
  const { job } = await post(route, body);
  return follow(job, show);
}

const showCheck = (step) => (job) => {
  change({ job: { ...job, step } });
  if (job.state !== "running") saved(); // New lines, or one more check of today is used: the panels load again.
};

// Check a bank ("*": all of them). With previewId: add what that preview showed. uploadId: a file for that bank.
export async function check(step, { previewId = "", uploadId = "" } = {}) {
  const words = previewId ? "Adding the new lines…" : "Checking…";
  change({ job: { state: "running", kind: previewId ? "refresh" : "preview", progress: words, sentences: [], parts: [],
                  step } });
  try {
    return await runJob("jobs/refresh", { step, ...(previewId ? { preview_id: previewId } : {}),
                                          ...(uploadId ? { upload_id: uploadId } : {}) }, showCheck(step));
  } catch (e) {
    const job = { ok: false, state: "failed", kind: "preview", sentences: [e.message], parts: [], step };
    change({ job });
    return job;
  }
}
export const forgetJob = () => change({ job: null });

// After the page was loaded again: the check that still runs, or whose preview waits for its answer.
let found = false;
export async function findJob() {
  if (found || state.job || (await session()) !== "household") return;
  found = true;
  let job;
  try {
    job = await get("jobs/current");
  } catch (e) {
    return; // There is none: the server started again.
  }
  if (!["preview", "refresh"].includes(job.kind) || state.job) return;
  const step = job.parts.length === 1 ? job.parts[0].id : "*";
  if (job.state === "running") await follow(job.id, showCheck(step));
  else if (job.kind === "preview" && job.preview_id) change({ job: { ...job, step } });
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

// The rows of a query over the whole book, whatever days or accounts the address of the page names.
export async function wholeBook(bql) {
  const query = new URLSearchParams({ bql });
  const answer = await fetch(new URL(`${base()}/extension/FavaDashboards/query?${query}`, window.location.href).href);
  const { success, data, error } = await answer.json();
  if (!success) throw new Error(error || "The books did not answer.");
  return data.result;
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
