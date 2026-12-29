// The pieces of a page: a panel that loads its data, number cards, empty states, tables and the common parts of a
// chart. Each text of the books is text of React here: nothing makes markup or a style of it.
import React from "react";
import { EChartsPanel } from "fava-dashboards";
import { AXIS, BORDER, INK, MUTED, SPLIT_LINE, inColor, installStyle } from "./theme";
import { DEFAULTS, useLoaded } from "./store";
import { DialogHost } from "./dialog";
import { applySimpleView, useSimple } from "./simple-view";

// ---- Panels ----

// A panel of a page. load({ ledger, settings, panel, variables }) gives its content, by the kind:
//   view    React elements
//   chart   the options of ECharts (onClick too)
//   table   what table() gives
// fava-dashboards runs the function of a panel one time. This one is a component, so it loads again after a save.
export function panel({ title, kind = "view", width = "100%", height = "auto", load, ...rest }) {
  function Panel(props) {
    const simple = useSimple();
    const { value, error, done } = useLoaded(props.ledger, (ledger, settings) => load({ ...props, ledger, settings }),
                                             [props.variables]);
    React.useEffect(() => {
      installStyle();
      applySimpleView(simple);
    }, [simple]);
    return (
      <div className="bb bb-full">
        {error ? <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>
          : !done ? <p className="bb-muted">One moment…</p>
          : <Content kind={kind} value={value} title={title} />}
        <DialogHost ledger={props.ledger} />
      </div>
    );
  }
  // For the tests: the data with no component around it, by default with the settings of a page that asks nobody.
  Panel.load = (args) => load({ settings: DEFAULTS, ...args });
  Panel.shows = kind;
  return { title, kind: "react", width, height, spec: Panel, ...rest };
}

// The same panel, but only when nothing stands against it. guard(props) says, for the same props as load, what to show
// in its place (over) and what to say under it (under), or null for each. Until guard knows, the panel does not show:
// a number that may be wrong is not there for a moment either.
export function unless(inside, guard) {
  const { spec: Inside } = inside;
  function Panel(props) {
    const { value, error, done } = useLoaded(props.ledger, (ledger, settings) => guard({ ...props, ledger, settings }));
    if (done && !error && !value.over) {
      return (
        <div className="bb bb-column">
          <Inside {...props} />
          {value.under ? <Note>{value.under}</Note> : null}
        </div>
      );
    }
    return (
      <div className="bb bb-full">
        {error ? <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>
          : done ? value.over : <p className="bb-muted">One moment…</p>}
        <DialogHost ledger={props.ledger} />
      </div>
    );
  }
  Panel.load = Inside.load;
  Panel.shows = Inside.shows;
  return { ...inside, spec: Panel };
}

function Content({ kind, value, title }) {
  if (kind === "chart") {
    return (
      <div className="bb-full" role="img" aria-label={title}><EChartsPanel spec={value} /></div>
    );
  }
  return kind === "table" ? <Table {...value} /> : value;
}

// ---- Cards ----

// A number card. value is text that is already formatted. With onOpen, the whole card is a button.
export function Card({ label, value, note = null, color = INK, onOpen = null }) {
  const inside = (
    <React.Fragment>
      <span className="bb-card-label">{label}{onOpen ? " ›" : ""}</span>
      <span className="bb-card-value" style={inColor(color)}>{value}</span>
      <span className="bb-card-note">{note}</span>
    </React.Fragment>
  );
  if (!onOpen) return <div className="bb-card">{inside}</div>;
  return <button type="button" className="bb-card" data-opener={`card ${label}`} onClick={onOpen}>{inside}</button>;
}

// A row of cards. They wrap on a narrow screen.
export const Cards = ({ children }) => <div className="bb-cards">{children}</div>;

// The content of a panel with no data: a short sentence, not an empty chart or an error.
export const Empty = ({ children = "No entries yet." }) => <p className="bb-muted">{children}</p>;
export function emptyChart(message = "No entries yet.") {
  return { title: { text: message, left: "center", top: "middle",
                    textStyle: { color: MUTED, fontSize: 15, fontWeight: "normal" } } };
}

// A short line of text under the content of a panel.
export const Note = ({ children }) => <p className="bb-note">{children}</p>;

// ---- Tables ----

// The content of a table panel: { columns, rows, message }. A column is { field, headerName, align, minWidth,
// valueGetter(value, row), valueFormatter(value, row), color(row, value), open(row) }. open gives the function that a
// press on the row runs: its first column is a button then, for the keyboard. Each row gets its place in the list as
// its id: two postings of one transaction (a split receipt) are two rows.
export const table = (columns, rows, { message = "No entries yet.", open = null } = {}) =>
  ({ columns, rows: rows.map((r, i) => ({ ...r, id: i })), message, open });

export const emptyTable = (message = "No entries yet.") => table([], [], { message });

export function Table({ columns, rows, message, open, caption = "" }) {
  if (!rows.length) return <Empty>{message}</Empty>;
  const cls = (c) => (c.align === "right" ? "bb-num" : undefined);
  const wide = ({ minWidth }) => ({ minWidth });
  // A press beside the button of a row: the button gets the focus first, so the dialog gives it back to this row.
  const pressRow = (act) => (e) => {
    e?.currentTarget?.querySelector?.("[data-opener]")?.focus();
    act();
  };
  const cell = (c, row, i) => {
    const value = c.valueGetter ? c.valueGetter(row[c.field], row) : row[c.field];
    const text = c.valueFormatter ? c.valueFormatter(value, row) : value;
    const act = i === 0 && open ? open(row) : null;
    const color = c.color ? c.color(row, value) : "";
    if (act) {
      return (
        <button type="button" className="bb-open" data-opener={`row ${row.id} ${row.entry || row.account || ""}`}
                onClick={(e) => { e.stopPropagation(); act(); }}>
          {text}
        </button>
      );
    }
    return color ? <span style={inColor(color)}>{text}</span> : text;
  };
  return (
    <div className="bb-scroll">
      <table className="bb-table">
        {caption ? <caption className="bb-muted">{caption}</caption> : null}
        <thead>
          <tr>{columns.map((c) => <th key={c.field} scope="col" className={cls(c)}
              style={wide(c)}>{c.headerName}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const act = open ? open(row) : null;
            return (
              <tr key={row.id} className={act ? "bb-press" : undefined} onClick={act ? pressRow(act) : undefined}>
                {columns.map((c, i) => <td key={c.field} className={cls(c)}>{cell(c, row, i)}</td>)}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ---- Charts ----

// The common parts of a chart with a category axis of months (x) and amounts (y).
export function monthChart({ months, labels, series, axis, tooltip, legend = true, extra = {} }) {
  return {
    grid: { left: 8, right: 16, top: legend ? 40 : 12, bottom: 8, containLabel: true },
    legend: legend ? { type: "scroll", top: 0, textStyle: AXIS } : undefined,
    tooltip: { trigger: "axis", valueFormatter: tooltip, textStyle: { fontSize: 15 } },
    xAxis: { type: "category", data: labels || months, axisLabel: AXIS, axisLine: { lineStyle: { color: BORDER } } },
    yAxis: { type: "value", axisLabel: { ...AXIS, formatter: axis }, splitLine: SPLIT_LINE },
    series,
    ...extra,
  };
}
