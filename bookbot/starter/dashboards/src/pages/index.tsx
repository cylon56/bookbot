// The starter dashboards of a bookbot book, for fava-dashboards 2.x. The order of this list is the order of the tabs.
// The custom pages of the book (custom-dashboards.yaml, written in by `bookbot dashboards.save`) come last.
// Docs: docs/dashboards.md of bookbot. fava-dashboards: https://github.com/andreasgerstmayr/fava-dashboards
import { defineConfig } from "fava-dashboards";
import { followMovedPages } from "@kit";
import overview from "./overview";
import moneyFlow from "./money-flow";
import transactions from "./transactions";
import review from "./review";
import cashAndCards from "./cash-and-cards";
import moreCharts from "./more-charts";
import { customPages } from "./custom";

const starter = [overview, moneyFlow, transactions, review, cashAndCards, moreCharts];

followMovedPages(); // Before fava-dashboards looks for the page of the address.

export default defineConfig({
  theme: { dashboard: { panel: { style: { borderRadius: "10px" } } } },
  dashboards: [...starter, ...customPages(starter.map((page) => page.name))],
});
