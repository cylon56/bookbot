// More charts: net worth, spending, and income and expenses, one after another. These were pages of their own once:
// an old link to one of them leads here, to its part (MOVED in the kit, and `chart` in the address).
import React from "react";
import { MOVED, panel, setAddress, unless, useAddress } from "@kit";
import { netWorthGuard } from "./accounts";
import incomeAndExpenses from "./income-and-expenses";
import netWorth from "./net-worth";
import spending from "./spending";

// The panels with a net worth in them show "Add your starting balances" until each account has one. The table of the
// accounts has no net worth in it.
const [worth, byMonth, ...others] = netWorth;
const PARTS = [
  { id: MOVED["net-worth"], name: "Net worth",
    panels: [unless(worth, netWorthGuard), unless(byMonth, netWorthGuard), ...others] },
  { id: MOVED.spending, name: "Spending", panels: spending },
  { id: MOVED["income-and-expenses"], name: "Income and expenses", panels: incomeAndExpenses },
];

// The first panel of a part. The title of a panel is the one text on the page that says where a part begins.
const startOf = (part) => [...document.querySelectorAll("h3.title")]
  .find((h) => h.textContent === part.panels[0].title);

function Chooser() {
  const { chart = "" } = useAddress();
  const part = PARTS.find((p) => p.id === chart);
  React.useEffect(() => {
    if (!part) return undefined;
    // The panels above get their height when their data is there, so look again for a short time, but never against a
    // person who scrolls.
    const go = () => {
      const start = startOf(part);
      if (start) start.scrollIntoView({ block: "start" });
    };
    const timers = [0, 300, 900, 1800].map((ms) => setTimeout(go, ms));
    const stop = () => timers.forEach(clearTimeout);
    const signs = ["wheel", "touchstart", "keydown", "mousedown"];
    signs.forEach((name) => window.addEventListener(name, stop, { once: true }));
    return () => {
      stop();
      signs.forEach((name) => window.removeEventListener(name, stop));
    };
  }, [chart]);
  const go = (id) => {
    if (id === chart) startOf(part)?.scrollIntoView({ block: "start" }); // The address stays as it is.
    else setAddress({ chart: id });
  };
  return (
    <div className="bb-row" role="group" aria-label="Jump to the charts of">
      <span>All the charts are on this page, one below the other. Jump to:</span>
      {PARTS.map((p) => (
        <button key={p.id} type="button" className="bb-button bb-jump" onClick={() => go(p.id)}>
          {p.name}
        </button>
      ))}
    </div>
  );
}

const chooser = panel({ title: "Find a chart", load: async () => <Chooser /> });

export default { name: "More charts", panels: [chooser, ...PARTS.flatMap((p) => p.panels)] };
