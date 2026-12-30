// Money flow: where the money of a month or a year came from, and where it went, as one picture.
//
// Everything is made of one list, flowOf(): whole cents for each category, from one query of the period. The cards, the
// picture and "Show as a list" all come from picture(), so they agree to the cent, with each other and with a query of
// the same days. A flow cannot be less than 0. So a category that got more back than it cost is money that came in
// ("Refunds"), and a sentence names it.
import React from "react";
import { EChartsPanel } from "fava-dashboards";
import {
  ATTENTION, AXIS, BAD, BAND, Card, Cards, Empty, FLOW, GOOD, INK, MUTED, NEUTRAL, Note, SURFACE, cachedQuery,
  groupColor,
  money, monthName, monthOf, monthsFrom, openList, panel, plural, setAddress, signColor, str, toCents, useAddress,
  useLoaded, useNarrow,
} from "@kit";
import {
  EXPENSES, INCOME, NOTHING_YET, WAITING_FLAG, filterWords, isTax, isUncategorized, newestEntry, openPostings,
  periodOf, taxWords, thisMonth, transactions,
} from "./data";

// What came in and went out in a period: { rows: [{ account, waiting, cents, count }], unpriced, unpricedWaits }.
// cents: less than 0 for income, as in the ledger. waiting: the lines that nobody sorted yet. unpriced: how many
// postings have no price in the main currency, and unpricedWaits: how many of those wait. They are in no amount.
export async function flowOf(ledger, period) {
  const ccy = str(ledger.ccy);
  const found = await cachedQuery(ledger, `SELECT account, flag, currency(convert(position, ${ccy}, date)) AS c,
      sum(number(convert(position, ${ccy}, date))) AS v, count(position) AS n
    WHERE account ~ '^(${INCOME}|${EXPENSES}):' AND date >= ${period.from} AND date <= ${period.to}
    GROUP BY account, flag, c`);
  const rows = new Map();
  let [unpriced, unpricedWaits] = [0, 0];
  for (const r of found) {
    const waiting = r.flag === WAITING_FLAG || isUncategorized(r.account);
    if (r.c !== ledger.ccy) {
      unpriced += r.n;
      if (waiting) unpricedWaits += r.n;
      continue;
    }
    const key = `${waiting} ${r.account}`;
    const row = rows.get(key) || { account: r.account, waiting, cents: 0, count: 0 };
    rows.set(key, { ...row, cents: row.cents + (toCents(r.v) || 0), count: row.count + r.n });
  }
  return { rows: [...rows.values()], unpriced, unpricedWaits };
}

const HUB = "all";
const add = (list) => list.reduce((s, x) => s + x.cents, 0);
const bySize = (a, b) => b.cents - a.cents || (a.id < b.id ? -1 : 1);

// The picture of a period: { cards, sources, targets, refunds, back, total, waits }, in whole cents above 0.
//   sources   what came in: categories of income, "Not sorted yet", "Refunds", "Beyond money in"
//   targets   what went out, in groups: { id, name, color, cents, members }. A group with one member is that member.
//   waits     how many lines wait. Their amounts can add up to 0, and they wait all the same.
export function picture(rows, settings) {
  const name = settings.name;
  const income = [];
  const spent = [];
  const refunds = [];
  const back = [];
  const taxes = [];
  let [waitingIn, waitingOut] = [0, 0];
  for (const r of rows) {
    const isIn = r.account.startsWith(`${INCOME}:`);
    if (r.waiting) {
      if (isIn) waitingIn -= r.cents;
      else waitingOut += r.cents;
      continue;
    }
    const cents = isIn ? -r.cents : r.cents;
    const item = { id: `account ${r.account}`, account: r.account, name: name(r.account), cents };
    if (!item.cents) continue;
    if (item.cents < 0) (isIn ? back : refunds).push({ ...item, cents: -item.cents });
    else if (isIn) income.push(item);
    else if (!settings.taxes && isTax(r.account)) taxes.push(item);
    else spent.push(item);
  }
  // The lines that wait can have a side of their own too: more came back than went out.
  if (waitingOut < 0) refunds.push({ id: "waiting out", waiting: true, name: "Not sorted yet", cents: -waitingOut });
  if (waitingIn < 0) back.push({ id: "waiting in", waiting: true, name: "Not sorted yet", cents: -waitingIn });

  const groups = settings.groups.map((g) => {
    const members = spent.filter((c) => settings.group(c.account).id === g.id).sort(bySize);
    return { id: `group ${g.id}`, name: g.name, color: groupColor(g.color), members, cents: add(members) };
  }).filter((g) => g.members.length).sort(bySize);
  const more = (id, title, members, color) => {
    if (!members.length) return [];
    return [{ id, name: title, color, members: members.sort(bySize), cents: add(members) }];
  };

  const sources = [
    ...income.sort(bySize).map((c) => ({ ...c, color: GOOD })),
    ...(waitingIn > 0 ? [{ id: "waiting in", waiting: true, name: "Not sorted yet: money in",
        brief: "Unsorted money in", cents: waitingIn, color: ATTENTION }] : []),
    ...more("refunds", "Refunds", refunds, NEUTRAL),
  ];
  const targets = [
    ...groups.map((g) => (g.members.length === 1 ? { ...g.members[0], color: g.color } : g)),
    ...more("taxes", "Taxes (not counted as spending)", taxes, MUTED),
    ...(waitingOut > 0 ? [{ id: "waiting out", waiting: true, name: "Not sorted yet", cents: waitingOut,
        color: ATTENTION }] : []),
    ...more("back", "Income that went back", back, NEUTRAL),
  ];
  const rest = add(sources) - add(targets);
  if (rest < 0) sources.push({ id: "beyond", name: "Beyond money in", cents: -rest, color: BAD });
  if (rest > 0) targets.push({ id: "left", name: "Left over", cents: rest, color: GOOD });

  const cameIn = add(income) + waitingIn - add(back.filter((b) => !b.waiting));
  // Taxes that are not spending, the ones that wait too: "Went out" is without all of them, as on every page.
  const paidTaxes = settings.taxes ? 0 : add(rows.filter((r) => isTax(r.account)));
  const all = add(spent) + add(taxes) + waitingOut - add(refunds.filter((r) => !r.waiting));
  const cards = { cameIn, wentOut: all - paidTaxes, left: cameIn - all, taxes: paidTaxes,
                  waiting: { in: waitingIn, out: waitingOut } };
  const waits = rows.reduce((n, r) => n + (r.waiting ? r.count : 0), 0);
  return { cards, sources, targets, refunds, back, total: add(sources), waits };
}

// The picture as the nodes and links of a sankey: sources, all the money, the groups, and their categories. A node with
// members on the left (Refunds) shows them in the list and the sentences only.
export function sankeyOf(shown) {
  const nodes = [{ id: HUB, name: "All the money", cents: shown.total, color: NEUTRAL }];
  const links = [];
  const node = (n) => nodes.push(n);
  const link = (source, target, cents) => links.push({ source, target, value: cents });
  for (const s of shown.sources) {
    node(s);
    link(s.id, HUB, s.cents);
  }
  for (const t of shown.targets) {
    node(t);
    link(HUB, t.id, t.cents);
    if (!t.members || t.members.length < 2) continue;
    for (const c of t.members) {
      node({ ...c, color: t.color });
      link(t.id, c.id, c.cents);
    }
  }
  return { nodes, links };
}

// The options of the chart. The names are drawn on a canvas, and the tooltip is an element that holds them as text: no
// name is ever read as html. (ECharts reads the braces of a label as a style of its own, so they go away.)
//
// A band has the color of what it leads to. The names of what came in are on the left of their nodes, and the one of
// all the money is above it: none of them is on a band. The name of a group is on its own band, with an edge in the
// color of the page. half: only where the money went, in two columns, for a window that is too narrow for four.
export function sankeyChart(shown, m, open, half = false) {
  const whole = sankeyOf(shown);
  const targets = new Set(shown.targets.map((t) => t.id));
  const links = half ? whole.links.filter((x) => targets.has(x.target)) : whole.links;
  const nodes = half ? whole.nodes.filter((n) => n.id === HUB || targets.has(n.id)) : whole.nodes;
  const sources = new Set(shown.sources.map((s) => s.id));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const words = (id) => `${byId.get(id).name}  ${m.cents(byId.get(id).cents)}`;
  // A label has room for about 28 letters. A long name gets shorter, and never the amount. The tooltip has all of it.
  const short = (id) => {
    const amount = m.cents(byId.get(id).cents);
    const letters = [...(byId.get(id).brief || byId.get(id).name)];
    const room = Math.max(8, 26 - amount.length);
    const name = letters.length > room ? `${letters.slice(0, room - 1).join("").trim()}…` : letters.join("");
    return `${name}  ${amount}`;
  };
  // With a third column for the groups, what has no parts goes on to the last one: no band then crosses a name.
  const last = shown.targets.some((t) => t.members && t.members.length > 1) && !half ? { depth: 3 } : {};
  const ends = (n) => (targets.has(n.id) && !(n.members && n.members.length > 1) ? last : {});
  const place = (n) => {
    if (n.id === HUB) return half ? { show: false } : { position: "top" };
    return sources.has(n.id) ? { position: "left", width: 230 } : { width: half ? 190 : 230 };
  };
  const band = (x) => `${byId.get(x.source).name} → ${byId.get(x.target).name}  ${m.cents(x.value)}`;
  const tip = (text) => {
    const el = document.createElement("span");
    el.textContent = text;
    return el;
  };
  return {
    animation: false,
    tooltip: {
      textStyle: { fontSize: 15 },
      formatter: ({ dataType, data }) => tip(dataType === "edge" ? band(data) : words(data.name)),
    },
    series: [{
      type: "sankey", animation: false, layoutIterations: 0, nodeAlign: "left", draggable: false,
      left: half ? 4 : 238, right: half ? 200 : 238, top: half ? 8 : 36, bottom: 12, nodeGap: 20, nodeWidth: 16,
      data: nodes.map((n) => ({ name: n.id, itemStyle: { color: n.color, borderColor: SURFACE }, label: place(n),
                                ...ends(n) })),
      links: links.map((x) => ({ ...x, lineStyle: { color: byId.get(x.target === HUB ? x.source : x.target).color } })),
      lineStyle: { opacity: BAND, curveness: 0.5 },
      emphasis: { focus: "none", lineStyle: { color: FLOW, opacity: 1 } }, // The names on it stay readable.
      label: { ...AXIS, color: INK, overflow: "truncate", textBorderColor: SURFACE, textBorderWidth: 3,
          formatter: ({ name }) => short(name).replace(/[{}|]/g, " ") },
    }],
    onClick: ({ dataType, data }) => {
      // A link leads to the narrower of its two ends: the category, else the group or the source.
      const id = dataType === "edge" ? (data.target === HUB ? data.source : data.target) : data.name;
      open(byId.get(id));
    },
  };
}

// The transactions of a node: the dialog with exactly the postings that its number is made of.
export function openNode(node, period, settings) {
  const title = `${node.name}, ${period.name}`;
  const waits = (p, t) => t.flag === WAITING_FLAG || isUncategorized(p.account);
  const side = (p, isIn) => p.account.startsWith(`${isIn ? INCOME : EXPENSES}:`);
  if (node.id === HUB || node.id === "left" || node.id === "beyond") {
    openPostings(title, period, (p) => side(p, true) || side(p, false),
                 { note: node.id === HUB ? ""
                     : "What came in less what went out: all the transactions of these days." });
    return;
  }
  const wanted = (node.members || [node]).map((x) => (x.waiting ? x.id : x.account));
  openPostings(title, period, (p, t) => {
    if (!waits(p, t)) return wanted.includes(p.account);
    return wanted.includes(side(p, true) ? "waiting in" : "waiting out") && (side(p, true) || side(p, false));
  });
}

// The same numbers as a table: each source, each group with its categories, and what is left.
export function listOf(shown) {
  const line = (n, level = 0) => ({ node: n, name: n.name, cents: n.cents, level });
  const side = (list) => list.flatMap((n) => [line(n), ...(n.members || []).map((c) => line(c, 1))]);
  return { sources: side(shown.sources), targets: side(shown.targets), total: shown.total };
}

function Half({ title, rows, total, m, open }) {
  return (
    <tbody>
      <tr><th scope="colgroup" colSpan={2}><strong>{title}</strong></th></tr>
      {rows.map(({ node, name, cents, level }, i) => (
        <tr key={`${node.id} ${i}`}>
          <th scope="row" className={level ? "bb-inner" : undefined}>
            <button type="button" className="bb-open" data-opener={`flow ${node.id}`}
                onClick={() => open(node)}>{name}</button>
          </th>
          <td className="bb-num">{m.cents(cents)}</td>
        </tr>
      ))}
      <tr className="bb-total"><th scope="row">Together</th><td className="bb-num">{m.cents(total)}</td></tr>
    </tbody>
  );
}

function FlowList({ shown, m, open }) {
  const { sources, targets, total } = listOf(shown);
  return (
    <div className="bb-scroll">
      <table className="bb-table">
        <thead><tr><th scope="col">What</th><th scope="col" className="bb-num">Amount</th></tr></thead>
        <Half title="Where it came from" rows={sources} total={total} m={m} open={open} />
        <Half title="Where it went" rows={targets} total={total} m={m} open={open} />
      </table>
    </div>
  );
}

// The buttons for the years of the book, and for the months of the year that shows.
function Periods({ ledger, period }) {
  const months = monthsFrom(monthOf(ledger.dateFirst), monthOf(ledger.dateLast));
  const years = [...new Set(months.map((x) => x.slice(0, 4)))];
  const year = period.id.slice(0, 4);
  const button = (id, name, say) => (
    <button key={id} type="button" className="bb-button" aria-pressed={id === period.id} aria-label={say}
            onClick={() => setAddress({ period: id })}>
      {name}
    </button>
  );
  return (
    <div className="bb-stack">
      <div className="bb-row" role="group" aria-label="Year">
        {years.map((y) => button(y, y, `All of ${y}`))}
      </div>
      <div className="bb-row" role="group" aria-label="Month">
        {months.filter((x) => x.startsWith(year)).map((x) => button(x, monthName(x).slice(0, 3), monthName(x)))}
      </div>
    </div>
  );
}

// The period of the address, when the book has it, else this month.
export function periodIn(ledger, address) {
  const [first, now] = [monthOf(ledger.dateFirst), thisMonth(ledger)];
  const id = String(address.period || "");
  const whole = /^\d{4}(-(0[1-9]|1[0-2]))?$/.test(id);
  const good = whole && id >= first.slice(0, id.length) && id <= now.slice(0, id.length);
  return periodOf(good ? id : now);
}

function Flow({ ledger, settings }) {
  const address = useAddress();
  const [asList, setAsList] = React.useState(false);
  const wanted = periodIn(ledger, address);
  const { value: flow, error } = useLoaded(ledger,
      async (fresh) => ({ ...(await flowOf(fresh, wanted)), period: wanted }),
                                           [wanted.id]);
  const period = flow ? flow.period : wanted; // The numbers of before stay with their own name until the new ones come.
  const m = money(ledger.ccy);
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  const shown = flow ? picture(flow.rows, settings) : null;
  const open = (node) => openNode(node, period, settings);
  const filter = filterWords(ledger);
  return (
    <div className="bb-stack">
      <Periods ledger={ledger} period={wanted} />
      {filter ? <Note>{filter}</Note> : null}
      {!shown ? <Empty>One moment…</Empty>
        : !flow.rows.length && !flow.unpriced ? (
          <Empty>
            {`Nothing came in and nothing went out in ${period.name}.`}
          </Empty>
        ) : <Shown shown={shown} flow={flow} period={period} settings={settings} m={m} open={open} asList={asList}
                 setAsList={setAsList} ledger={ledger} />}
    </div>
  );
}

const FOUR = 1000; // The width of a window that has room for the four columns with their names.

// The picture in a narrow window: what came in as rows, and a picture of where it went that fits the width.
function HalfPicture({ shown, period, m, open, chart, size }) {
  return (
    <div className="bb-stack">
      <h3>Where it came from</h3>
      <table className="bb-table">
        <thead><tr><th scope="col">What</th><th scope="col" className="bb-num">Amount</th></tr></thead>
        <tbody>
          {shown.sources.map((s) => (
            <tr key={s.id}>
              <th scope="row">
                <button type="button" className="bb-open" data-opener={`flow ${s.id}`} onClick={() => open(s)}>
                  {s.name}
                </button>
              </th>
              <td className="bb-num">{m.cents(s.cents)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Where it went</h3>
      <div role="img" style={size}
           aria-label={`Where the money went, ${period.name}. "Show as a list" has the same numbers.`}>
        <EChartsPanel spec={chart} />
      </div>
      <Note>“Show as a list” has each category too.</Note>
    </div>
  );
}

function Shown({ shown, flow, period, settings, m, open, asList, setAsList, ledger }) {
  const { cards, refunds, back } = shown;
  const half = useNarrow(FOUR);
  const { nodes } = sankeyOf(shown);
  const right = half ? shown.targets.length : nodes.length - shown.sources.length - 1;
  const most = Math.max(right, shown.sources.length);
  const size = half ? { height: Math.max(320, 48 * right) } : { height: Math.max(400, 44 * most), minWidth: 900 };
  const chart = React.useMemo(() => sankeyChart(shown, m, open, half), [flow, settings, half]);
  const waits = shown.waits + flow.unpricedWaits;
  const load = async (fresh) => (await transactions(fresh, period.from, period.to)).filter((t) => t.waiting);
  const openWaiting = () => openList(`Not sorted yet, ${period.name}`, load, { sort: true });
  const noTaxes = settings.taxes || !cards.taxes;
  const outWords = noTaxes ? taxWords(settings.taxes) : `Taxes not counted: ${m.cents(cards.taxes)} more`;
  const beyond = cards.left < 0;
  const leftWords = noTaxes ? "Came in less went out" : "After the taxes too";
  const leftNode = beyond ? { id: "beyond", name: "Beyond money in" } : { id: "left", name: "Left over" };
  const lines = `${plural(waits, "line waits", "lines wait")}. Say what ${waits === 1 ? "it is" : "these are"}`;
  const notSorted = `Not sorted yet: ${plural(shown.waits, "line")}, together ${m.cents(0)}`;
  const unpriced = `${plural(flow.unpriced, "posting is", "postings are")} not in the picture`;
  return (
    <React.Fragment>
      <Cards>
        <Card label="Came in" value={m.cents(cards.cameIn)} color={GOOD} note={period.name}
              onOpen={() => openPostings(`Came in, ${period.name}`, period,
                  (p) => p.account.startsWith(`${INCOME}:`))} />
        <Card label="Went out" value={m.cents(cards.wentOut)} color={NEUTRAL}
              note={outWords}
              onOpen={() => openPostings(`Went out, ${period.name}`, period,
                                         (p) => p.account.startsWith(`${EXPENSES}:`)
                                             && (settings.taxes || !isTax(p.account)))} />
        <Card label={leftNode.name} value={m.size(cards.left)}
              color={signColor(cards.left)}
              note={beyond ? "More went out than came in" : leftWords}
              onOpen={() => open(leftNode)} />
        <Card label="Not sorted yet" value={m.cents(Math.abs(cards.waiting.in) + Math.abs(cards.waiting.out))}
              color={waits ? ATTENTION : GOOD}
              note={waits ? `${lines}, and the picture is right` : "All of it is sorted"}
              onOpen={openWaiting} />
      </Cards>
      {shown.total ? (
        <div className="bb-row">
          <button type="button" className="bb-button" aria-pressed={asList}
              onClick={() => setAsList(!asList)}>Show as a list</button>
        </div>
      ) : null}
      {!shown.total ? null : asList ? <FlowList shown={shown} m={m} open={open} /> : half ? (
        <HalfPicture shown={shown} period={period} m={m} open={open}
                     chart={chart} size={size} />
      ) : (
        <div className="bb-scroll" tabIndex={0} role="group" aria-label="The picture, in a box of its own">
          <div role="img" style={size}
               aria-label={`Where the money came from and where it went, ${period.name}. "Show as a list" has the same `
                 + "numbers."}>
            <EChartsPanel spec={chart} />
          </div>
        </div>
      )}
      <div>
        {refunds.filter((r) => !r.waiting).map((r) => (
          <Note key={r.id}>
            {`${r.name}: ${m.cents(r.cents)} more came back than went out.`}
          </Note>
        ))}
        {back.filter((r) => !r.waiting).map((r) => (
          <Note key={r.id}>
            {`${r.name}: ${m.cents(r.cents)} more went back than came in.`}
          </Note>
        ))}
        {shown.waits && !cards.waiting.in && !cards.waiting.out ? (
          <Note>
            {`${notSorted}, so the picture does not show ${shown.waits === 1 ? "it" : "them"}.`}
          </Note>
        ) : null}
        {flow.unpriced ? (
          <Note>
            {`${unpriced}: there is no price in ${ledger.ccy} for ${flow.unpriced === 1 ? "it" : "them"}.`}
          </Note>
        ) : null}
      </div>
    </React.Fragment>
  );
}

const flow = panel({
  title: "Where the money came from, and where it went",
  load: async ({ ledger, settings }) => {
    if (!(await newestEntry(ledger))) return <Empty>{NOTHING_YET}</Empty>;
    return <Flow ledger={ledger} settings={settings} />;
  },
});

export default { name: "Money flow", panels: [flow] };
