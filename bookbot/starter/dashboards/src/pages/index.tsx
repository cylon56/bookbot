// The starter dashboards of a bookbot book, for fava-dashboards 2.x. The order of this list is the order of the tabs.
// The custom pages of the book (custom-dashboards.yaml, written in by `bookbot dashboards.save`) come last.
// Docs: docs/dashboards.md of bookbot. fava-dashboards: https://github.com/andreasgerstmayr/fava-dashboards
import { defineConfig } from "fava-dashboards";
import { followMovedPages, topStrip } from "@kit";
import overview from "./overview";
import moneyFlow from "./money-flow";
import transactions from "./transactions";
import toSort from "./to-sort";
import accounts from "./accounts";
import moreCharts from "./more-charts";
import connections from "./connections";
import settings from "./settings";
import { customPages } from "./custom";

const starter = [
  overview, moneyFlow, transactions, toSort, accounts, moreCharts, connections, settings,
];

// Two pages have another name now (RENAMED of bookbot.dashboards.custom). An old link leads to the page of today.
const RENAMED = { review: "to-sort", "cash-and-cards": "accounts" };

function renamedAddress(href) {
  const url = new URL(href, window.location.href);
  const page = url.searchParams.get("dashboard") || "";
  const same = url.origin === new URL(window.location.href).origin;
  const ours = same && /\/extension\/FavaDashboards\/?$/.test(url.pathname);
  if (!ours || !Object.hasOwn(RENAMED, page)) return href;
  url.searchParams.set("dashboard", RENAMED[page]);
  return url.href;
}

// As followMovedPages of the kit: the address changes before fava-dashboards looks for its page.
function followRenamedPages() {
  if (typeof window === "undefined" || !window.history || window.history.bookbotRenamed) return;
  const now = renamedAddress(window.location.href);
  if (now !== window.location.href) window.history.replaceState(window.history.state, "", now);
  for (const name of ["pushState", "replaceState"]) {
    const go = window.history[name];
    if (typeof go !== "function") continue;
    window.history[name] = function (state, title, url) {
      return go.call(this, state, title, url == null ? url : renamedAddress(String(url)));
    };
  }
  window.history.bookbotRenamed = true;
}

followMovedPages(); // Both before fava-dashboards looks for the page of the address.
followRenamedPages();

const pages = [...starter, ...customPages([...starter.map((page) => page.name), ...Object.keys(RENAMED)])];

export default defineConfig({
  theme: { dashboard: { panel: { style: { borderRadius: "10px" } } } },
  dashboards: pages.map((page) => ({ ...page, panels: [topStrip, ...page.panels] })), // The same strip on every tab.
});
