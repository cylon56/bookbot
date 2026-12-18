// The pieces of a panel: number cards, empty states, a table spec and the common parts of a chart.
import React from "react";
import { AXIS, BORDER, INK, MUTED, SOFT, SPLIT_LINE } from "./theme";
import { esc } from "./format";

// A number card (html). value is text that is already formatted. note is html. With href, the whole card is a link.
export function card({ label, value, note = "", color = INK, href = "" }) {
  const box = `<div style="flex:1;min-width:150px;padding:12px 16px;border:1px solid ${BORDER};border-radius:8px;background:${SOFT}">
    <div style="font-size:12px;color:${MUTED};text-transform:uppercase;letter-spacing:.05em;white-space:nowrap">${esc(label)}${href ? " ›" : ""}</div>
    <div style="font-size:26px;font-weight:600;color:${color};margin-top:4px;line-height:1.2">${esc(value)}</div>
    <div style="font-size:12px;color:${MUTED};margin-top:2px;line-height:1.35">${note}</div>
  </div>`;
  return href
    ? `<a href="${esc(href)}" style="flex:1;min-width:150px;display:flex;text-decoration:none;color:inherit">${box}</a>`
    : box;
}

// A row of cards. They wrap on a narrow screen.
export const cardRow = (...cards) => `<div style="display:flex;gap:12px;flex-wrap:wrap">${cards.join("")}</div>`;

// The result of a panel with no data: a short text, not an empty chart or an error.
export function empty(message = "No entries yet.") {
  return `<div style="padding:16px 4px;color:${MUTED};font-size:14px">${esc(message)}</div>`;
}
export function emptyChart(message = "No entries yet.") {
  return { title: { text: message, left: "center", top: "middle", textStyle: { color: MUTED, fontSize: 14, fontWeight: "normal" } } };
}

// A short line of html text under a panel title.
export const note = (html) => `<div style="font-size:12px;color:${MUTED};margin-top:8px">${html}</div>`;

// The spec of a table panel (the data grid of fava-dashboards): the columns, the rows and one look. Each row gets its
// own id, its place in the list: the grid shows one row for each id, and two postings of one transaction (a split
// receipt) are two rows. So a row keeps its transaction in another field: entry (see entryCell).
export const table = (columns, rows, extra = {}) => ({
  columns,
  rows: rows.map((r, i) => ({ ...r, id: i })),
  density: "compact",
  hideFooter: true,
  autoHeight: true,
  disableColumnMenu: true,
  ...extra,
});

// A table panel with no rows: one text and no header. The text wraps on a narrow screen: the grid would cut it.
export const emptyTable = (message = "No entries yet.") =>
  table([{ field: "text", headerName: "", flex: 1, sortable: false, renderCell: wrapped }], [{ text: message }],
        { columnHeaderHeight: 0, getRowHeight: () => "auto" });
const wrapped = (p) =>
  React.createElement("div", { style: { whiteSpace: "normal", padding: "8px 0", color: MUTED } }, p.value);

// The common parts of a chart with a category axis of months (x) and amounts (y).
export function monthChart({ months, labels, series, axis, tooltip, legend = true, extra = {} }) {
  return {
    grid: { left: 8, right: 16, top: legend ? 36 : 12, bottom: 8, containLabel: true },
    legend: legend ? { type: "scroll", top: 0, textStyle: AXIS } : undefined,
    tooltip: { trigger: "axis", valueFormatter: tooltip },
    xAxis: { type: "category", data: labels || months, axisLabel: AXIS, axisLine: { lineStyle: { color: BORDER } } },
    yAxis: { type: "value", axisLabel: { ...AXIS, formatter: axis }, splitLine: SPLIT_LINE },
    series,
    ...extra,
  };
}
