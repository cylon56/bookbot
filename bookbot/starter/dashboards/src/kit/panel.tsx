// The pieces of a page: a panel that loads its data, number cards, empty states, tables and the common parts of a
// chart. Each text of the books is text of React here: nothing makes markup or a style of it.
import React from "react";
import { EChartsPanel } from "fava-dashboards";
import { AXIS, BORDER, INK, MUTED, SPLIT_LINE, inColor, installStyle, onColor } from "./theme";
import { DEFAULTS, useLoaded } from "./store";
import { DialogHost } from "./dialog";
import { applySimpleView, useSimple } from "./simple-view";

// ---- Panels ----

const wentWrong = (error) => <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
const oneMoment = () => <p className="bb-muted">One moment…</p>;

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
        {error ? wentWrong(error) : !done ? oneMoment() : <Content kind={kind} value={value} title={title} />}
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
    const { value, error, done } = useLoaded(
      props.ledger,
      (ledger, settings) => guard({ ...props, ledger, settings }),
    );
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
        {error ? wentWrong(error) : done ? value.over : oneMoment()}
        <DialogHost ledger={props.ledger} />
      </div>
    );
  }
  Panel.load = Inside.load;
  Panel.shows = Inside.shows;
  return { ...inside, spec: Panel };
}

function Content({ kind, value, title }) {
  if (kind === "chart") return <Chart value={value} title={title} />;
  return kind === "table" ? <Table {...value} /> : value;
}

// The names and the colors of a chart that asks for them (`names: true`, no option of ECharts). They are text of the
// page and not of the canvas: so they go on as many lines as the width needs, they meet neither an axis nor a ring, and
// no name is cut.
export function legendOf({ names, series }) {
  const list = names ? series.flatMap((s) => (s.type === "pie" ? s.data : [s])) : [];
  return list.map((x) => ({ name: x.name, color: x.itemStyle.color }));
}

function Chart({ value, title }) {
  const spec = React.useMemo(() => Object.fromEntries(Object.entries(value).filter(([k]) => k !== "names")), [value]);
  const names = legendOf(value);
  return (
    <div className="bb-chart">
      {names.length ? (
        <ul className="bb-legend" aria-label="What each color is">
          {names.map((s) => (
            <li key={s.name}>
              <span className="bb-swatch" aria-hidden="true" style={onColor(s.color)} />
              {s.name}
            </li>
          ))}
        </ul>
      ) : null}
      <div role="img" aria-label={title}><EChartsPanel spec={spec} /></div>
    </div>
  );
}

// True while the window is at most this wide: a phone, or a large zoom.
export const PHONE = 640;
export function useNarrow(width = PHONE) {
  const media = React.useMemo(() => {
    if (typeof window === "undefined" || !window.matchMedia) return null;
    return window.matchMedia(`(max-width: ${width}px)`);
  }, [width]);
  const subscribe = React.useCallback((listener) => {
    if (!media || !media.addEventListener) return () => {};
    media.addEventListener("change", listener);
    return () => media.removeEventListener("change", listener);
  }, [media]);
  return React.useSyncExternalStore(subscribe, () => !!media && media.matches);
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

// A text that the bank wrote: a store, a note. The mark is for the browser suite: it looks for accounting words in what
// bookbot says, and not in the names of stores. It is on the text alone: never on a button, a group or a field.
export const BankText = ({ children }) => <span data-bank-text="1">{children}</span>;

// The content of a table panel: { columns, rows, message }. A column is { field, headerName, align, minWidth,
// valueGetter(value, row), valueFormatter(value, row), color(row, value), bank, phone }. bank: its text is one that the
// bank wrote. open gives the function that a press on the row runs: its first column is a button then, for the
// keyboard. Each row gets its place in the list as its id: two postings of one transaction (a split receipt) are two
// rows.
//
// On a phone a row has two cells: the name on the left with the other values below it, and the amount on the right.
// phone: "name" (else the first column), "amount" (else the last one on the right), or "plain" for a value that needs
// no name of its column (a day, a category).
export const table = (columns, rows, { message = "No entries yet.", open = null } = {}) => {
  const numbered = rows.map((r, i) => ({ ...r, id: i }));
  return { columns, rows: numbered, message, open };
};

export const emptyTable = (message = "No entries yet.") => table([], [], { message });

export function Table({ columns, rows, message, open, caption = "" }) {
  const narrow = useNarrow();
  if (!rows.length) return <Empty>{message}</Empty>;
  const cls = (c) => (c.align === "right" ? "bb-num" : undefined);
  const wide = ({ minWidth }) => (narrow ? {} : { minWidth });
  // A press beside the button of a row: the button gets the focus first, so the dialog gives it back to this row.
  const pressRow = (act) => (e) => {
    e?.currentTarget?.querySelector?.("[data-opener]")?.focus();
    act();
  };
  const valueOf = (c, row) => (c.valueGetter ? c.valueGetter(row[c.field], row) : row[c.field]);
  const textOf = (c, row) => (c.valueFormatter ? c.valueFormatter(valueOf(c, row), row) : valueOf(c, row));
  const cell = (c, row, button) => {
    const value = valueOf(c, row);
    const text = c.bank ? <BankText>{textOf(c, row)}</BankText> : textOf(c, row);
    const act = button && open ? open(row) : null;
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
  const name = columns.find((c) => c.phone === "name") || columns[0];
  const amount = columns.find((c) => c.phone === "amount") || columns.filter((c) => c.align === "right").pop();
  const under = columns.filter((c) => c !== name && c !== amount);
  const shown = !narrow ? columns : amount ? [name, amount] : [name];
  const below = (row) => under.filter((c) => textOf(c, row)).map((c, i) => (
    <React.Fragment key={c.field}>
      {i ? " · " : ""}{c.phone === "plain" ? "" : `${c.headerName}: `}{cell(c, row, false)}
    </React.Fragment>
  ));
  return (
    // A table can be wider than its place. With no button in it, the box takes the focus, and the arrow keys move it.
    <div className="bb-scroll" {...(open ? {} : { tabIndex: 0, role: "group", "aria-label": caption || "Table" })}>
      <table className={narrow ? "bb-table bb-phone" : "bb-table"}>
        {caption ? <caption className="bb-muted">{caption}</caption> : null}
        <thead>
          <tr>{shown.map((c) => <th key={c.field} scope="col" className={cls(c)}
              style={wide(c)}>{c.headerName}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const act = open ? open(row) : null;
            return (
              <tr key={row.id} className={act ? "bb-press" : undefined} onClick={act ? pressRow(act) : undefined}>
                {shown.map((c, i) => (
                  <td key={c.field} className={cls(c)}>
                    {cell(c, row, i === 0)}
                    {narrow && i === 0 && under.length ? <span className="bb-under">{below(row)}</span> : null}
                  </td>
                ))}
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
    animation: false,
    grid: { left: 8, right: 16, top: 12, bottom: 8, containLabel: true },
    names: legend,
    tooltip: { trigger: "axis", valueFormatter: tooltip, textStyle: { fontSize: 15 } },
    xAxis: { type: "category", data: labels || months, axisLabel: AXIS, axisLine: { lineStyle: { color: BORDER } } },
    yAxis: { type: "value", axisLabel: { ...AXIS, formatter: axis }, splitLine: SPLIT_LINE },
    series,
    ...extra,
  };
}
