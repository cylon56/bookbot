// The starter dashboards of a bookbot book, for fava-dashboards 2.x. The order of this list is the order of the tabs.
// The custom pages of the book (custom-dashboards.yaml, written in by `bookbot dashboards.save`) come last.
// Docs: docs/dashboards.md of bookbot. fava-dashboards: https://github.com/andreasgerstmayr/fava-dashboards
import { defineConfig } from "fava-dashboards";
import overview from "./overview";
import netWorth from "./net-worth";
import spending from "./spending";
import incomeAndExpenses from "./income-and-expenses";
import cashAndCards from "./cash-and-cards";
import review from "./review";
import { customPages } from "./custom";

export default defineConfig({
  theme: { dashboard: { panel: { style: { borderRadius: "10px" } } } },
  dashboards: [overview, netWorth, spending, incomeAndExpenses, cashAndCards, review, ...customPages()],
});
