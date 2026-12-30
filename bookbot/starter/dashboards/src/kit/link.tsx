// Addresses: the pages of Fava, the pages of this file, and the part of an address that a page keeps for itself.
import React from "react";

// The address of the ledger in Fava, for example "/personal". Fava writes it in the page (ledger-data). The first
// part of the address of this page is the fallback.
export function base() {
  try {
    const el = typeof document !== "undefined" && document.getElementById("ledger-data");
    const url = el && JSON.parse(el.textContent || "{}").base_url;
    if (url) return String(url).replace(/\/$/, "");
  } catch (e) {
    // The fallback below.
  }
  return "/" + window.location.pathname.split("/")[1];
}

// ledger.urlFor keeps Fava's filters of this page (time, account, filter) in the address.
const keep = (ledger, url) => (ledger && typeof ledger.urlFor === "function" ? ledger.urlFor(url) : url);
// The name of a page as fava-dashboards writes it in an address.
export const slug = (name) => name.replace(/[^a-zA-Z0-9]/g, "-").replace(/-{2,}/g, "_").toLowerCase();

// A page of this file by its name, with values that the page reads itself (useAddress).
export function dashboardUrl(ledger, name, values = {}) {
  const query = new URLSearchParams({ dashboard: slug(name) });
  for (const [k, v] of Object.entries(values)) if (v) query.set(k, written(v));
  return keep(ledger, `${base()}/extension/FavaDashboards/?${query}`);
}

// The pages of Fava for a person who knows accounting. Only a dialog links to them, and never in the simple view
// (Expert in dialog.tsx). ledger.urlFor is not used for an entry: it would escape the "#".
export const accountUrl = (ledger, account) => keep(ledger, `${base()}/account/${account}/`);
export const entryUrl = (id) => `${base()}/journal/#context-${id}`;

// ---- The values of a page in its address ----

// So the Back button and a bookmark work. The router of fava-dashboards reads each value of an address as JSON and
// writes it again, and "1.50" would come back as 1.5: such a text gets quotes, which that router keeps.
function written(value) {
  const text = String(value);
  try {
    return String(JSON.parse(text)) === text ? text : JSON.stringify(text);
  } catch (e) {
    return text;
  }
}
function read(text) {
  if (!/^".*"$/s.test(text)) return text;
  try {
    return String(JSON.parse(text));
  } catch (e) {
    return text;
  }
}

const listeners = new Set();
const query = () => (typeof window === "undefined" ? "" : window.location.search || "");
function subscribe(listener) {
  listeners.add(listener);
  window.addEventListener("popstate", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("popstate", listener);
  };
}

// The values of the address: { q: "milk", from: "2026-11-01" }. The page is drawn again when they change.
export function useAddress() {
  const text = React.useSyncExternalStore(subscribe, query);
  return React.useMemo(() => {
    const pairs = [...new URLSearchParams(text)];
    return Object.fromEntries(pairs.map(([k, v]) => [k, read(v)]));
  }, [text]);
}

// Change some values of the address. An empty one goes away. replace: no new step for the Back button (while a person
// types).
export function setAddress(values, { replace = false } = {}) {
  const url = new URL(window.location.href);
  for (const [k, v] of Object.entries(values)) {
    if (v) url.searchParams.set(k, written(v));
    else url.searchParams.delete(k);
  }
  if (url.href === window.location.href) return;
  window.history[replace ? "replaceState" : "pushState"](window.history.state, "", url.href);
  for (const listener of [...listeners]) listener();
}

// ---- Links from before a page moved ----

// These pages are parts of "More charts" now. An old link (a bookmark, a line of the main file) leads to its charts.
export const MOVED = { "net-worth": "net-worth", spending: "spending", "income-and-expenses": "income-and-expenses" };

export function movedAddress(href) {
  const url = new URL(href, window.location.href);
  const part = url.searchParams.get("dashboard");
  const same = url.origin === new URL(window.location.href).origin;
  const ours = same && /\/extension\/FavaDashboards\/?$/.test(url.pathname);
  if (!ours || !Object.hasOwn(MOVED, part || "")) return href;
  url.searchParams.set("dashboard", "more-charts");
  url.searchParams.set("chart", MOVED[part]);
  return url.href;
}

// fava-dashboards looks for a page by the address, and says "not found" for one that moved. So the address changes
// before it looks: the one of this page now, and each one that a click goes to later.
export function followMovedPages() {
  if (typeof window === "undefined" || !window.history || window.history.bookbotMoved) return;
  const now = movedAddress(window.location.href);
  if (now !== window.location.href) window.history.replaceState(window.history.state, "", now);
  for (const name of ["pushState", "replaceState"]) {
    const go = window.history[name];
    if (typeof go !== "function") continue;
    window.history[name] = function (state, title, url) {
      return go.call(this, state, title, url == null ? url : movedAddress(String(url)));
    };
  }
  window.history.bookbotMoved = true;
}
