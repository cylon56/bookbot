// Links to Fava pages. A figure links to the lines behind it.
import React from "react";
import { esc } from "./format";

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

// The account page, the journal with a filter, and a dashboard of this file (by its name).
export const accountUrl = (ledger, account) => keep(ledger, `${base()}/account/${account}/`);
export const journalUrl = (ledger, filter) => keep(ledger, `${base()}/journal/?filter=${encodeURIComponent(filter)}`);
export const dashboardUrl = (ledger, name) =>
  keep(ledger, `${base()}/extension/FavaDashboards/?dashboard=${name.replace(/[^a-zA-Z0-9]/g, "-").replace(/-{2,}/g, "_").toLowerCase()}`);

// The entry in Fava's journal: Fava opens its context (the source and the balances). ledger.urlFor is not used
// here: it would escape the "#".
export const entryUrl = (id) => `${base()}/journal/#context-${id}`;

// A link in an html panel.
export const link = (href, text) => `<a href="${esc(href)}">${esc(text)}</a>`;

// A table cell that links. href(row) gives the address, or nothing for plain text.
// It calls React.createElement itself, not JSX: so the bundle keeps the import of React, and the JSX of the pages
// (which Fava compiles to React.createElement in the browser) finds React.
export function linkCell(href) {
  return (p) => {
    const h = href(p.row);
    const text = p.formattedValue ?? p.value;
    return h ? React.createElement("a", { href: h }, text) : text;
  };
}

// A table cell that opens the entry of its row in Fava's journal: row.entry is the transaction id. A row with none
// (a note) is plain text.
export const entryCell = () => linkCell((r) => (r.entry ? entryUrl(r.entry) : ""));

// A table cell in a color: color(row, value) gives the CSS color.
export function colorCell(color) {
  return (p) => React.createElement("span", { style: { color: color(p.row, p.value) || "inherit" } }, p.formattedValue ?? p.value);
}
