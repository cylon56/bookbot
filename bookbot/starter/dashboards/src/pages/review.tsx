// Review: the lines that wait for a decision of the owner (the flag "!", or an Uncategorized account). A press on a
// line opens it, with the fields to sort it in household mode. A line leaves this list when its category is set.
import React from "react";
import {
  ATTENTION, Card, Cards, Empty, GOOD, MUTED, Note, TxTable, canSave, dateName, money, openList, panel, plural,
      useStore,
} from "@kit";
import { isUncategorized, openPostings, uncategorizedTotals, waitingLines } from "./data";

const cards = panel({
  title: "Waiting for a decision",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const [lines, totals] = await Promise.all([waitingLines(ledger), uncategorizedTotals(ledger)]);
    const oldest = lines.length ? lines[lines.length - 1].date : "";
    return (
      <Cards>
        <Card label="Lines to decide" value={String(lines.length)} color={lines.length ? ATTENTION : GOOD}
              note={lines.length ? `${plural(lines.length, "line")} to sort`
                  : "Nothing waits. All lines have a category."}
              onOpen={lines.length ? () => openList("Waits for you", waitingLines) : null} />
        <Card label="Oldest waiting line" value={oldest ? dateName(oldest) : "–"} color={oldest ? ATTENTION : MUTED}
              note={oldest ? "The line that has waited longest" : "None"} />
        {totals.filter((t) => Math.abs(t.value) >= 0.005).map((t) => {
          const label = t.value > 0 ? "Not sorted: money out" : "Not sorted: money in";
          return (
            <Card key={t.account} label={label} value={m.short(Math.abs(t.value))} color={ATTENTION}
                  note={`${t.value > 0 ? "Spent" : "Received"}, not yet put in a category`}
                  onOpen={() => openPostings(label, {}, (p) => p.account === t.account
                      && isUncategorized(p.account))} />
          );
        })}
      </Cards>
    );
  },
});

const list = panel({
  title: "The waiting lines",
  load: async ({ ledger }) => {
    const lines = await waitingLines(ledger);
    return lines.length ? <TxTable ledger={ledger} rows={lines} />
      : <Empty>Nothing waits. A line shows up here when bookbot does not know its category.</Empty>;
  },
});

function How() {
  return (
    <Note>
      {canSave(useStore())
        ? "Press a line, choose its category, look over what will change, and save. Undo takes it back."
        : "These pages are open for reading. To sort a line here, open your books with the command bookbot open. "
          + "Or ask Claude to go through the waiting lines with you: it asks before it changes anything."}
    </Note>
  );
}
const help = panel({ title: "How to decide a line", load: async () => <How /> });

export default {
  name: "Review",
  panels: [cards, list, help],
};
