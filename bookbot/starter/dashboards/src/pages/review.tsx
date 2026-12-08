// Review: the lines that wait for a decision of the owner (the flag "!", or an Uncategorized account), with a link to
// each one in Fava's journal. A line leaves this list when its category is set and its flag is "*".
import {
  ATTENTION, GOOD, MUTED, accountUrl, card, cardRow, colorCell, dateName, emptyTable, entryUrl, esc, journalUrl,
  linkCell, money, plural, table,
} from "@kit";
import { WAITING_FLAG, uncategorizedTotals, waitingLines } from "./data";

const LIMIT = 200; // The table shows the newest lines up to this count.

const cards = {
  title: "Waiting for a decision",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const [lines, totals] = await Promise.all([waitingLines(ledger), uncategorizedTotals(ledger)]);
    const flagged = lines.filter((l) => l.flag === WAITING_FLAG).length;
    const oldest = lines.length ? lines[lines.length - 1].date : "";
    const totalCards = totals.filter((t) => Math.abs(t.value) >= 0.005).map((t) => card({
      label: t.account, value: m.short(Math.abs(t.value)), color: ATTENTION, href: accountUrl(ledger, t.account),
      note: `${t.value > 0 ? "Spent" : "Received"}, not yet put in a category`,
    }));
    return cardRow(
      card({ label: "Lines to decide", value: String(lines.length), color: lines.length ? ATTENTION : GOOD,
             note: lines.length ? `${plural(flagged, "line")} flagged ${esc(WAITING_FLAG)}` : "Nothing waits. All lines have a category.",
             href: lines.length ? journalUrl(ledger, `flag:"${WAITING_FLAG}"`) : "" }),
      card({ label: "Oldest waiting line", value: oldest ? dateName(oldest) : "–", color: oldest ? ATTENTION : MUTED,
             note: oldest ? "The line that has waited longest" : "None" }),
      ...totalCards,
    );
  },
};

const list = {
  title: "The waiting lines",
  kind: "table",
  height: "auto",
  width: "100%",
  spec: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const lines = await waitingLines(ledger);
    if (!lines.length) {
      return emptyTable(`No line waits. A line waits when its transaction has the flag ${WAITING_FLAG} or it posts to an Uncategorized account.`);
    }
    const color = colorCell((r, v) => (v < 0 ? "" : GOOD));
    return table([
      { field: "date", headerName: "Date", width: 110, renderCell: linkCell((r) => entryUrl(r.id)) },
      { field: "flag", headerName: "Flag", width: 60 },
      { field: "payee", headerName: "Payee", flex: 1, minWidth: 140, valueGetter: (v, r) => r.payee || r.narration },
      { field: "narration", headerName: "Narration", flex: 1, minWidth: 140, valueGetter: (v, r) => (r.payee ? r.narration : "") },
      { field: "accounts", headerName: "Account", flex: 1, minWidth: 160 },
      { field: "categories", headerName: "Category now", flex: 1, minWidth: 160, valueFormatter: (v) => v || "–",
        renderCell: colorCell((r, v) => (/Uncategorized/.test(v) || !v ? ATTENTION : "")) },
      { field: "amount", headerName: "Amount", width: 120, align: "right", headerAlign: "right", valueFormatter: (v) => m.full(v), renderCell: color },
    ], lines.slice(0, LIMIT), { getRowHeight: () => "auto" });
  },
};

const help = {
  title: "How to decide a line",
  kind: "html",
  height: "auto",
  width: "100%",
  spec: async () => `<div style="font-size:14px;line-height:1.6;color:${MUTED}">
    Click the date of a line to open it in Fava's journal. Set its category (an Expenses or Income account) and
    change its flag from <code>!</code> to <code>*</code>. A rule in <code>rules/categorize.yaml</code> can decide
    the next lines of the same kind.
  </div>`,
};

export default {
  name: "Review",
  panels: [cards, list, help],
};
