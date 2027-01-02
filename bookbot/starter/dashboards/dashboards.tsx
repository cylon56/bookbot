// The starter dashboards of bookbot, for fava-dashboards 2.x (one file: fava-dashboards reads no other).
// bookbot init wrote this file. It is yours: edit it, or edit the sources and build again (see
// docs/dashboards.md of bookbot). Built from src/pages/index.tsx of bookbot and the files it imports.
// While nobody edits it, `bookbot fava --household` replaces it with the pages of a newer bookbot. The
// next line tells that: the version, and a hash of all that follows it.
// bookbot-dashboards 0.8.0 sha256:98250cff3849f5851908aaeaa2bf73708efda115e04e25fcfd0bab73240956ea
// src/pages/index.tsx
import { defineConfig } from "fava-dashboards";

// src/kit/theme.tsx
var THEMES = {
  light: {
    GOOD: "#1a7a33",
    BAD: "#b92f26",
    ATTENTION: "#8f5600",
    NEUTRAL: "#2f6fb0",
    ON_NEUTRAL: "#ffffff",
    MUTED: "#5f6066",
    INK: "#1d1e22",
    SURFACE: "#ffffff",
    SOFT: "#f7f8fa",
    BORDER: "#e2e3e7",
    FIELD: "#7d7f87",
    FLOW: "#878b94",
    GROUPS: {
      blue: "#2f6fb0",
      orange: "#c25e00",
      green: "#2e7d3a",
      red: "#c8372d",
      teal: "#00796b",
      yellow: "#8f6d00",
      purple: "#7b4fa6",
      pink: "#c2407f",
      brown: "#7a5540",
      gray: "#6b6c72"
    }
  },
  dark: {
    GOOD: "#4cbb6c",
    BAD: "#f0776b",
    ATTENTION: "#e0a43a",
    NEUTRAL: "#5ea8e6",
    ON_NEUTRAL: "#10151b",
    MUTED: "#a6a7af",
    INK: "#e8e8ea",
    SURFACE: "#121212",
    SOFT: "#1c1d20",
    BORDER: "#45464d",
    FIELD: "#7f828a",
    FLOW: "#65686e",
    GROUPS: {
      blue: "#5ea8e6",
      orange: "#f0953f",
      green: "#4cbb6c",
      red: "#ef6b5e",
      teal: "#4fc1b4",
      yellow: "#d9b93b",
      purple: "#b48be0",
      pink: "#ee86b7",
      brown: "#c09a7d",
      gray: "#9a9ba3"
    }
  }
};
function dark() {
  if (typeof window === "undefined") return false;
  const sys = () => !!window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const root = typeof document !== "undefined" && document.documentElement;
  const attr = root && root.getAttribute && root.getAttribute("data-color-scheme") || "";
  const scheme = root && root.dataset && root.dataset.colorScheme || attr;
  if (scheme === "light" || scheme === "dark") return scheme === "dark";
  if (scheme === "light dark") return sys();
  const themed = root && root.getAttribute && root.getAttribute("data-theme") || "";
  if (themed === "light" || themed === "dark") return themed === "dark";
  const named = root && root.style && root.style.colorScheme || "";
  if (named === "light" || named === "dark") return named === "dark";
  return sys();
}
var DARK = dark();
var THEME = DARK ? THEMES.dark : THEMES.light;
var { GOOD, BAD, ATTENTION, NEUTRAL, ON_NEUTRAL, MUTED, INK, SURFACE, SOFT, BORDER, FIELD, FLOW } = THEME;
var groupColor = (name) => Object.hasOwn(THEME.GROUPS, name) ? THEME.GROUPS[name] : THEME.GROUPS.gray;
var PALETTE = Object.values(THEME.GROUPS);
function signColor(value, { goodWhen = "up" } = {}) {
  if (value == null || !isFinite(value) || Math.abs(value) < 5e-3) return MUTED;
  return value > 0 === (goodWhen === "up") ? GOOD : BAD;
}
var CSS_VAR = {
  [INK]: "var(--bb-ink)",
  [GOOD]: "var(--bb-good)",
  [BAD]: "var(--bb-bad)",
  [ATTENTION]: "var(--bb-attention)",
  [NEUTRAL]: "var(--bb-neutral)",
  [MUTED]: "var(--bb-muted)"
};
var cssColor = (color) => Object.hasOwn(CSS_VAR, color) ? CSS_VAR[color] : color;
var inColor = (color) => color ? { color: cssColor(color) } : void 0;
var onColor = (background) => ({ background: cssColor(background) });
var BAND = 0.8;
var AXIS = { color: MUTED, fontSize: 15 };
var SPLIT_LINE = { lineStyle: { color: BORDER } };
var cssVars = (t) => [
  `--bb-good: ${t.GOOD}; --bb-bad: ${t.BAD}; --bb-attention: ${t.ATTENTION};`,
  `--bb-neutral: ${t.NEUTRAL}; --bb-on-neutral: ${t.ON_NEUTRAL}; --bb-muted: ${t.MUTED};`,
  `--bb-ink: ${t.INK}; --bb-surface: ${t.SURFACE}; --bb-surface-0: ${t.SURFACE}00;`,
  `--bb-soft: ${t.SOFT}; --bb-border: ${t.BORDER}; --bb-field: ${t.FIELD}; --bb-flow: ${t.FLOW};`
].join("\n  ");
var STYLE_ID = "bookbot-style";
var STYLE = `
:root {
  ${cssVars(THEMES.light)}
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]):not([data-color-scheme="light"]) {
    ${cssVars(THEMES.dark)}
  }
}
:root[data-color-scheme="dark"], [data-color-scheme="dark"],
:root[data-theme="dark"], [data-theme="dark"],
:root[style*="color-scheme: dark"], [style*="color-scheme: dark"] {
  ${cssVars(THEMES.dark)}
}
:root[data-color-scheme="light"], [data-color-scheme="light"],
:root[data-theme="light"], [data-theme="light"],
:root[style*="color-scheme: light"]:not([style*="color-scheme: light dark"]),
[style*="color-scheme: light"]:not([style*="color-scheme: light dark"]) {
  ${cssVars(THEMES.light)}
}
.bb { color: var(--bb-ink); font-size: 15px; line-height: 1.5; }
.bb h2, .bb h3, .bb p, .bb ul, .bb dl, .bb dd { margin: 0; }
.bb ol, .bb ul { padding-left: 24px; }
.bb ol { list-style: decimal; margin: 0; } /* Fava shows a list with no number and no dot: steps then have no order. */
.bb ul { list-style: disc; }
.bb ul.bb-list { list-style: none; padding: 0; }
.bb-full { height: 100%; }
.bb-column { display: flex; flex-direction: column; height: 100%; }
.bb-column > .bb-full { flex: 1; min-height: 0; }
.bb-stack { display: flex; flex-direction: column; gap: 16px; }
.bb-muted { color: var(--bb-muted); }
.bb .bb-note { color: var(--bb-muted); font-size: 15px; margin-top: 8px; }
.bb-cards { display: flex; flex-wrap: wrap; gap: 12px; }
.bb-card { flex: 1; min-width: 190px; min-height: 44px; padding: 12px 16px; border: 1px solid var(--bb-border);
  border-radius: 8px; background: var(--bb-soft); color: var(--bb-ink); font: inherit; text-align: left;
  display: flex; flex-direction: column; justify-content: flex-start; box-sizing: border-box; }
button.bb-card { cursor: pointer; border-color: var(--bb-field); }
.bb-card-label { display: block; font-size: 15px; color: var(--bb-muted); }
.bb-card-value { display: block; font-size: 26px; font-weight: 600; margin-top: 4px; line-height: 1.2; }
.bb-card-note { display: block; font-size: 15px; color: var(--bb-muted); margin-top: 4px; line-height: 1.35; }
.bb-button { font: inherit; font-size: 15px; min-height: 44px; min-width: 44px; padding: 8px 16px; cursor: pointer;
  border: 1px solid var(--bb-field); border-radius: 8px; background: var(--bb-surface); color: var(--bb-ink);
  box-sizing: border-box; display: inline-flex; align-items: center; justify-content: center; text-decoration: none; }
.bb-button[aria-pressed="true"], .bb-button.bb-main { background: var(--bb-neutral); border-color: var(--bb-neutral);
  color: var(--bb-on-neutral); }
.bb-button[aria-pressed="true"] { text-decoration: underline; }
.bb-button:disabled, .bb-button[aria-disabled="true"] { background: var(--bb-soft); border-color: var(--bb-border);
  color: var(--bb-muted); cursor: default; }
.bb-open { font: inherit; font-size: 15px; min-height: 44px; min-width: 44px; padding: 4px 0; border: 0;
  background: none; color: var(--bb-neutral); text-decoration: underline; text-align: left; cursor: pointer; }
/* Fava makes a button gray for as long as it has the focus: after a press it would look as if it were still pressed. */
.bb button:focus:not(:hover, :active) { box-shadow: none; filter: none; }
/* A field for a date has parts, and with the focus in one of them the field itself is not :focus-visible. */
.bb :focus-visible, .bb:focus-visible, .bb .bb-field:focus-within {
  outline: 3px solid var(--bb-neutral); outline-offset: 2px; }
.bb-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.bb-row > .bb-grow { flex: 1; min-width: 160px; }
.bb-row > .bb-grow.bb-wide { flex-grow: 2; min-width: min(300px, 100%); } /* Its example is a long one. */
/* Beside the field, and not beside its name. */
.bb-row > .bb-label ~ .bb-button, .bb-row > .bb-label ~ .bb-check { align-self: flex-end; }
.bb div:not([class]) > p + .bb-row { margin-top: 8px; }
/* What a line is, and nothing to press: with no filled background, so that it looks like no button. */
.bb-pill { display: inline-block; font-size: 15px; padding: 1px 10px; border-radius: 12px;
  border: 1px dashed var(--bb-attention); color: var(--bb-attention); }
.bb-field { font: inherit; font-size: 16px; min-height: 44px; padding: 8px 10px; border: 1px solid var(--bb-field);
  border-radius: 8px; background: var(--bb-surface); color: var(--bb-ink); box-sizing: border-box; max-width: 100%;
  margin: 0; }
.bb-money { display: flex; align-items: center; gap: 8px; color: var(--bb-ink); font-size: 16px; }
.bb-money .bb-field { flex: 1; min-width: 0; }
.bb-label { display: flex; flex-direction: column; gap: 4px; font-size: 15px; color: var(--bb-muted); }
.bb-check { display: flex; align-items: center; gap: 10px; min-height: 44px; font-size: 15px; cursor: pointer; }
.bb-check input { width: 22px; height: 22px; margin: 0; flex: none; }
.bb-scroll { overflow-x: auto; }
.bb-table { width: 100%; border-collapse: collapse; font-size: 15px; }
.bb-table th, .bb-table td { padding: 6px 10px; text-align: left; border: 0; border-bottom: 1px solid var(--bb-border);
  background: none; color: var(--bb-ink); font-size: 15px; }
.bb-table tbody tr { background: none; }
.bb-table tbody tr:nth-child(even) { background: var(--bb-soft); }
.bb-table thead th { color: var(--bb-muted); font-weight: 600; }
.bb-table tbody th { font-weight: 400; }
.bb-table tbody th.bb-inner { padding-left: 34px; }
.bb-table .bb-num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.bb-table tr.bb-total th, .bb-table tr.bb-total td { font-weight: 600; }
.bb-table .bb-under { display: block; color: var(--bb-muted); padding-bottom: 6px; }
.bb-table.bb-phone td:first-child { white-space: normal; overflow-wrap: anywhere; }
.bb-table.bb-phone thead .bb-num { white-space: normal; }
.bb-table tr.bb-press { cursor: pointer; }
.bb-table tr.bb-press:hover { background: var(--bb-soft); }
/* A chart: the names of its colors as text above it, on as many lines as they need, and the drawing in what is left. */
.bb-chart { display: flex; flex-direction: column; height: 100%; }
.bb-chart > [role="img"] { flex: 1; min-height: 0; }
.bb .bb-legend { display: flex; flex-wrap: wrap; justify-content: center; gap: 2px 20px; list-style: none; margin: 0;
  padding: 0 0 8px; color: var(--bb-muted); }
.bb-legend .bb-swatch { margin-right: 6px; }
/* A dialog has a head that stays, a part that scrolls, and the buttons of the form at its foot, always in view. */
.bb-dialog { width: min(720px, calc(100vw - 24px)); max-height: 90vh; max-height: 90dvh; padding: 0; overflow: hidden;
  border: 1px solid var(--bb-field); border-radius: 12px; background: var(--bb-surface); color: var(--bb-ink);
  box-sizing: border-box; }
.bb-dialog[open] { display: flex; flex-direction: column; }
.bb-dialog > * { flex-shrink: 0; }
.bb-dialog::backdrop { background: rgba(0, 0, 0, 0.5); }
.bb-dialog-head { display: flex; align-items: center; gap: 8px; padding: 12px 16px;
  background: var(--bb-surface); border-bottom: 1px solid var(--bb-border); }
.bb-dialog-head h2 { flex: 1; font-size: 20px; line-height: 1.3; overflow-wrap: anywhere; color: var(--bb-ink); }
.bb-dialog-body { padding: 16px; display: flex; flex-direction: column; gap: 16px; overflow-wrap: anywhere; }
.bb-dialog-body > * { flex-shrink: 0; }
.bb-dialog-body.bb-ask { padding-bottom: 0; }
.bb-dialog-scroll { flex: 1 1 auto; min-height: 0; overflow-y: auto; scroll-padding: 12px 0; }
.bb-dialog-scroll:has(.bb-actions) { padding-bottom: 0; scroll-padding-bottom: 84px; }
/* The box of a form is no box here: so its buttons can stay at the foot, whatever the part above them holds. */
.bb-dialog-scroll > :has(> .bb-actions) { display: contents; }
.bb-dialog .bb-actions { position: sticky; bottom: 0; z-index: 1; margin: 0 -16px; padding: 12px 16px;
  background: var(--bb-surface); border-top: 1px solid var(--bb-field); }
/* A form that goes on below its buttons: it fades out there, and the row of the buttons says so. */
.bb-dialog .bb-actions.bb-more::before { content: ""; position: absolute; left: 0; right: 0; bottom: 100%; height: 16px;
  background: linear-gradient(to top, var(--bb-surface), var(--bb-surface-0)); pointer-events: none; }
.bb-cue { margin-left: auto; color: var(--bb-muted); visibility: hidden; }
.bb-more .bb-cue { visibility: visible; }
.bb-amount { font-size: 28px; font-weight: 600; line-height: 1.2; }
.bb-facts { display: grid; grid-template-columns: fit-content(45%) minmax(0, 1fr); gap: 6px 16px; }
.bb fieldset { min-width: 0; }
.bb-facts dt { color: var(--bb-muted); }
.bb-list li { margin: 0; }
.bb-pick { display: flex; flex-direction: column; align-items: stretch; gap: 8px; }
.bb-options { max-height: 260px; overflow-y: auto; border: 1px solid var(--bb-field); border-radius: 8px; }
.bb-options-title { padding: 8px 12px 2px; color: var(--bb-muted); font-weight: 600; font-size: 15px; }
.bb-option { min-height: 44px; padding: 10px 12px; box-sizing: border-box; cursor: pointer; }
.bb-option[aria-selected="true"] { background: var(--bb-neutral); color: var(--bb-on-neutral); }
.bb-swatch { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 8px; }
.bb-box { border: 1px solid var(--bb-field); border-radius: 8px; padding: 12px; display: flex; flex-direction: column;
  gap: 12px; }
/* While the list is open it has the place of the buttons below it. */
.bb-dialog .bb-picker:has([aria-expanded="true"]) + .bb-row { display: none; }
.bb-part { flex-direction: row; flex-wrap: wrap; gap: 8px 12px; padding: 8px 12px; align-items: flex-start; }
.bb fieldset.bb-box { gap: 10px; }
.bb-part > * { flex: 1 1 220px; min-width: 0; }
.bb-part > .bb-pick:has([aria-expanded="true"]) { flex-basis: 100%; }
.bb-jump::after { content: "\\a0\\2193" / ""; }
.bb-warn { border-left: 4px solid var(--bb-attention); padding: 4px 12px; }
.bb-toast { position: fixed; left: 50%; bottom: 16px; transform: translateX(-50%); z-index: 5; display: flex;
  align-items: center; gap: 12px; padding: 8px 16px; max-width: calc(100vw - 24px); box-sizing: border-box;
  border: 2px solid var(--bb-neutral); border-radius: 10px; background: var(--bb-surface); color: var(--bb-ink); }
.bb-dialog .bb-toast { position: static; transform: none; margin: 0 16px 16px; }
.bb-footer { position: fixed; left: var(--aside-width, 0); right: 0; bottom: 0; z-index: 2; display: flex;
  flex-wrap: wrap; gap: 8px 16px; align-items: center; padding: 12px 24px; background: var(--bb-surface);
  border-top: 2px solid var(--bb-neutral); }
.bb-stack:has(> .bb-footer) { padding-bottom: 80px; }
html:has(.bb-footer) .bb-toast { bottom: 96px; }
html:has(.bb-footer), html:has(.bb-footer) article { scroll-padding-bottom: 96px; }
.bb-line { border-top: 1px solid var(--bb-border); padding-top: 12px; display: flex; flex-direction: column;
  gap: 12px; }
.bb-group { background: var(--bb-soft); }
.bb-group h3 { font-size: 17px; line-height: 1.4; overflow-wrap: anywhere; }
/* Keep 2-column dashboard rows side-by-side down to 986px, stacking to 1 column below 986px. */
@media (width >= 986px) {
  #favaDashboardsApp .MuiBox-root:has(> .MuiCard-root) { min-width: 340px; }
}
/* fava-dashboards makes the row of panels wider than its place when the window is narrow: the page scrolls sideways. */
@media (width <= 767px) {
  #favaDashboardsApp > div > .MuiStack-root:last-of-type { margin: 0 -16px -16px; }
}
/* A narrow phone, or a window at a large zoom. */
@media (max-width: 340px) {
  .bb-facts { grid-template-columns: minmax(0, 1fr); gap: 0; }
  .bb-facts dd { margin-bottom: 8px; }
  .bb-dialog-body { padding: 8px; }
  .bb-dialog .bb-actions { margin: 0 -8px; padding: 8px; }
  .bb-box { padding: 8px; }
  .bb-card { min-width: 0; }
  .bb-row > .bb-grow { flex-basis: 100%; min-width: 0; }
  .bb-cue { display: none; }
}
.headerline h3 a { display: inline-flex; align-items: center; min-height: 44px; min-width: 44px; }
`;
function installStyle(id = STYLE_ID, text2 = STYLE) {
  if (typeof document === "undefined" || !document.head || document.getElementById(id)) return;
  const root = document.documentElement;
  if (root && !root.lang) root.lang = "en";
  const el = document.createElement("style");
  el.id = id;
  el.textContent = text2;
  document.head.appendChild(el);
}

// src/kit/format.tsx
var cache = /* @__PURE__ */ new Map();
function numberFormat(ccy, digits, compact) {
  const key = `${ccy}|${digits}|${compact}`;
  if (!cache.has(key)) {
    const options = {
      maximumFractionDigits: digits,
      minimumFractionDigits: compact ? 0 : digits,
      ...compact ? { notation: "compact" } : {}
    };
    let format;
    try {
      const f = new Intl.NumberFormat(void 0, { style: "currency", currency: ccy, ...options });
      format = (v) => f.format(v);
    } catch (e) {
      const f = new Intl.NumberFormat(void 0, options);
      format = (v) => `${f.format(v)} ${ccy}`;
    }
    cache.set(key, format);
  }
  return cache.get(key);
}
var clean = (v) => v == null || !isFinite(v) || Math.abs(v) < 5e-3 ? 0 : v;
function signOf(ccy) {
  try {
    const style = new Intl.NumberFormat(void 0, { style: "currency", currency: ccy });
    return style.formatToParts(0).find((p) => p.type === "currency").value;
  } catch (e) {
    return ccy;
  }
}
function money(ccy) {
  const full = numberFormat(ccy, 2, false);
  const short = numberFormat(ccy, 0, false);
  const axis = numberFormat(ccy, 1, true);
  return {
    ccy,
    sign: signOf(ccy),
    full: (v) => full(clean(v)),
    short: (v) => short(clean(v)),
    axis: (v) => axis(clean(v)),
    cents: (c) => full(clean(c == null ? c : c / 100)),
    size: (c) => full(clean(c == null ? c : Math.abs(c) / 100)),
    signed: (v) => Math.abs(clean(v)) < 0.5 ? short(0) : `${v > 0 ? "+" : "\u2212"}${short(Math.abs(v))}`
  };
}
var pct = (v) => v == null || !isFinite(v) ? "" : `${Math.round(v * 100)}%`;
var leaf = (account) => String(account).split(":").pop();
var JOINED = /(?<=[a-z])(?=(?:Card|Loan|Account|Savings|Checking|Fund|Insurance|Payment)s?$)/;
function plainName(account) {
  const [first, ...rest] = leaf(account).split("-").flatMap((part) => part.split(JOINED));
  const word = (w) => /^[A-Za-z]+$/.test(w) && w !== w.toUpperCase() ? w.toLowerCase() : w;
  return [first, ...rest.filter(Boolean).map(word)].join(" ");
}
var plural = (n, word, many = `${word}s`) => `${n} ${n === 1 ? word : many}`;

// src/kit/money.tsx
var MOST_CENTS = 99999999999999;
function toCents(value) {
  if (value == null || value === "") return null;
  if (typeof value === "string") {
    const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value.trim());
    if (!m) return null;
    const digits = (m[3] || "").padEnd(3, "0");
    const cents2 = Number(m[2]) * 100 + Number(digits.slice(0, 2)) + (digits[2] >= "5" ? 1 : 0);
    return Number.isSafeInteger(cents2) ? m[1] && cents2 ? -cents2 : cents2 : null;
  }
  const cents = Math.round(Math.abs(value) * 100 + 1e-7);
  return Number.isSafeInteger(cents) ? value < 0 && cents ? -cents : cents : null;
}
function parseCents(text2) {
  let s = String(text2 ?? "").normalize("NFKC").replace(/[\s']/g, "").replace(/^\p{Sc}|\p{Sc}$/gu, "");
  if (!/^[\d.,]+$/.test(s) || !/\d/.test(s)) return null;
  const mark = Math.max(s.lastIndexOf("."), s.lastIndexOf(","));
  let cents = "";
  if (mark >= 0) {
    const sign = s[mark];
    const both = s.includes(".") && s.includes(",");
    const tail = s.slice(mark + 1);
    const alone = !both && s.indexOf(sign) === mark;
    if (alone ? !(sign === "," && tail.length === 3 && mark > 0 && mark <= 3) : both) {
      if (s.indexOf(sign) !== mark || tail.length > 2) return null;
      cents = tail;
      s = s.slice(0, mark);
    }
    if (/[.,]/.test(s)) {
      if (!/^[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*$/.test(s)) return null;
      s = s.replace(/[.,]/g, "");
    }
  }
  const out = Number(s || "0") * 100 + Number(cents.padEnd(2, "0"));
  return Number.isSafeInteger(out) && out <= MOST_CENTS ? out : null;
}
function centsText(cents) {
  const n = Math.abs(cents);
  return `${cents < 0 ? "-" : ""}${Math.floor(n / 100)}.${String(n % 100).padStart(2, "0")}`;
}
var sumCents = (list3) => list3.reduce((s, n) => s + n, 0);
function rowCents(rows, total) {
  const cents = rows.map((r) => r.touched ? r.text.trim() === "" ? 0 : parseCents(r.text) : 0);
  const free = rows.map((r) => !r.touched).lastIndexOf(true);
  if (free >= 0) cents[free] = Math.max(0, total - sumCents(cents.map((c) => c ?? 0)));
  return cents;
}
var leftOf = (rows, total) => total - sumCents(rowCents(rows, total).map((c) => c ?? 0));
function fillRow(rows, index, total) {
  const cents = rowCents(rows, total);
  const free = rows.map((r) => !r.touched).lastIndexOf(true);
  if (free >= 0 && free !== index) cents[free] = 0;
  const others2 = sumCents(cents.map((c, i) => i === index ? 0 : c ?? 0));
  const rest = total - others2;
  if (rest <= 0) return rows;
  return rows.map((r, i) => i === index ? { ...r, text: centsText(rest), touched: true } : r);
}
function splitParts(rows, total) {
  const parts = /* @__PURE__ */ new Map();
  rowCents(rows, total).forEach((cents, i) => {
    if (cents) parts.set(rows[i].category, (parts.get(rows[i].category) || 0) + cents);
  });
  return [...parts].map(([category2, cents]) => ({ category: category2, cents }));
}
function splitProblem(rows, total) {
  const cents = rowCents(rows, total);
  if (cents.some((c) => c === null)) return "One amount is not a number like 12.50.";
  if (leftOf(rows, total) !== 0) return "The parts do not add up to the total yet.";
  if (rows.some((r, i) => cents[i] && !r.category)) return "Choose a category for each part.";
  return "";
}

// src/kit/dates.tsx
var pad2 = (n) => String(n).padStart(2, "0");
var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
var monthOf = (iso) => String(iso).slice(0, 7);
var ym = (year, month) => `${year}-${pad2(month)}`;
function addMonths(month, k) {
  const [y, m] = month.split("-").map(Number);
  const i = y * 12 + m - 1 + k;
  return ym(Math.floor(i / 12), i % 12 + 1);
}
function monthsFrom(a, b) {
  const out = [];
  for (let m = a; m <= b && out.length < 1200; m = addMonths(m, 1)) out.push(m);
  return out;
}
function monthEnd(month) {
  const [y, m] = month.split("-").map(Number);
  return `${month}-${pad2(new Date(Date.UTC(y, m, 0)).getUTCDate())}`;
}
var monthName = (month) => `${MONTHS[Number(month.slice(5, 7)) - 1]} ${month.slice(0, 4)}`;
var monthShort = (month) => `${MONTHS[Number(month.slice(5, 7)) - 1]} ${month.slice(2, 4)}`;
var dateName = (iso) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${Number(iso.slice(8, 10))}, ${iso.slice(0, 4)}`;
function today() {
  const d = /* @__PURE__ */ new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
var daysSince = (iso) => Math.round((Date.parse(today()) - Date.parse(iso)) / 864e5);
var dayDiff = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);

// src/kit/query.tsx
var cache2 = /* @__PURE__ */ new WeakMap();
function cachedQuery(ledger, bql) {
  let byText = cache2.get(ledger);
  if (!byText) cache2.set(ledger, byText = /* @__PURE__ */ new Map());
  if (!byText.has(bql)) {
    const promise = Promise.resolve().then(() => ledger.query(bql));
    byText.set(bql, promise);
    promise.catch(() => byText.delete(bql));
  }
  return byText.get(bql);
}
function once(fn) {
  const results = /* @__PURE__ */ new WeakMap();
  return (ledger, ...args) => {
    let byArgs = results.get(ledger);
    if (!byArgs) results.set(ledger, byArgs = /* @__PURE__ */ new Map());
    const key = JSON.stringify(args);
    if (!byArgs.has(key)) {
      const promise = Promise.resolve().then(() => fn(ledger, ...args));
      byArgs.set(key, promise);
      promise.catch(() => byArgs.delete(key));
    }
    return byArgs.get(key);
  };
}
function str(text2) {
  const s = String(text2);
  return s.includes("'") ? `"${s.replace(/"/g, "")}"` : `'${s}'`;
}
function amountIn(inventory, ccy) {
  if (typeof inventory === "number") return inventory;
  if (!inventory || typeof inventory !== "object") return 0;
  const v = inventory[ccy];
  return typeof v === "number" && isFinite(v) ? v : 0;
}

// src/kit/link.tsx
import React from "react";
function base() {
  try {
    const el = typeof document !== "undefined" && document.getElementById("ledger-data");
    const url = el && JSON.parse(el.textContent || "{}").base_url;
    if (url) return String(url).replace(/\/$/, "");
  } catch (e) {
  }
  return "/" + window.location.pathname.split("/")[1];
}
var keep = (ledger, url) => ledger && typeof ledger.urlFor === "function" ? ledger.urlFor(url) : url;
var slug = (name) => name.replace(/[^a-zA-Z0-9]/g, "-").replace(/-{2,}/g, "_").toLowerCase();
function dashboardUrl(ledger, name, values = {}) {
  const query2 = new URLSearchParams({ dashboard: slug(name) });
  for (const [k, v] of Object.entries(values)) if (v) query2.set(k, written(v));
  return keep(ledger, `${base()}/extension/FavaDashboards/?${query2}`);
}
var accountUrl = (ledger, account) => keep(ledger, `${base()}/account/${account}/`);
var entryUrl = (id) => `${base()}/journal/#context-${id}`;
function written(value) {
  const text2 = String(value);
  try {
    return String(JSON.parse(text2)) === text2 ? text2 : JSON.stringify(text2);
  } catch (e) {
    return text2;
  }
}
function read(text2) {
  if (!/^".*"$/s.test(text2)) return text2;
  try {
    return String(JSON.parse(text2));
  } catch (e) {
    return text2;
  }
}
var listeners = /* @__PURE__ */ new Set();
var query = () => typeof window === "undefined" ? "" : window.location.search || "";
function subscribe(listener) {
  listeners.add(listener);
  window.addEventListener("popstate", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("popstate", listener);
  };
}
function useAddress() {
  const text2 = React.useSyncExternalStore(subscribe, query);
  return React.useMemo(() => {
    const pairs = [...new URLSearchParams(text2)];
    return Object.fromEntries(pairs.map(([k, v]) => [k, read(v)]));
  }, [text2]);
}
function setAddress(values, { replace = false } = {}) {
  const url = new URL(window.location.href);
  for (const [k, v] of Object.entries(values)) {
    if (v) url.searchParams.set(k, written(v));
    else url.searchParams.delete(k);
  }
  if (url.href === window.location.href) return;
  window.history[replace ? "replaceState" : "pushState"](window.history.state, "", url.href);
  for (const listener of [...listeners]) listener();
}
var MOVED = { "net-worth": "net-worth", spending: "spending", "income-and-expenses": "income-and-expenses" };
function movedAddress(href) {
  const url = new URL(href, window.location.href);
  const part = url.searchParams.get("dashboard");
  const same2 = url.origin === new URL(window.location.href).origin;
  const ours = same2 && /\/extension\/FavaDashboards\/?$/.test(url.pathname);
  if (!ours || !Object.hasOwn(MOVED, part || "")) return href;
  url.searchParams.set("dashboard", "more-charts");
  url.searchParams.set("chart", MOVED[part]);
  return url.href;
}
function followMovedPages() {
  if (typeof window === "undefined" || !window.history || window.history.bookbotMoved) return;
  const now = movedAddress(window.location.href);
  if (now !== window.location.href) window.history.replaceState(window.history.state, "", now);
  for (const name of ["pushState", "replaceState"]) {
    const go = window.history[name];
    if (typeof go !== "function") continue;
    window.history[name] = function(state2, title, url) {
      return go.call(this, state2, title, url == null ? url : movedAddress(String(url)));
    };
  }
  window.history.bookbotMoved = true;
}

// src/kit/store.tsx
import React2 from "react";
var ROOT = "/_bookbot/";
var HELP = `${ROOT}help`;
var CSRF_HEADER = "X-Bookbot-CSRF";
var state = { mode: "none", epoch: 0, settings: null, job: null };
var listeners2 = /* @__PURE__ */ new Set();
var subscribe2 = (listener) => {
  listeners2.add(listener);
  return () => listeners2.delete(listener);
};
function change(values) {
  state = { ...state, ...values };
  for (const listener of [...listeners2]) listener();
}
var useStore = () => React2.useSyncExternalStore(subscribe2, () => state);
var canSave = (store) => store.mode === "household";
var Refused = class extends Error {
  constructor(data, status = 0) {
    super(data.error || "bookbot could not do that.");
    this.code = data.code || "not-allowed";
    this.status = status;
    this.preview = data.preview || null;
    this.rows = data.rows || [];
  }
};
var GONE = "bookbot does not answer any more. Open your books again, and look at what was saved.";
async function ask(route, init = {}) {
  let answer;
  let data;
  try {
    answer = await fetch(ROOT + route, { credentials: "same-origin", cache: "no-store", ...init });
  } catch (e) {
    change({ mode: "none" });
    session.asked = null;
    throw new Refused({ code: "gone", error: GONE });
  }
  try {
    data = await answer.json();
  } catch (e) {
    data = {};
  }
  if (!answer.ok || !data || data.ok === false) throw new Refused(data || {}, answer.status);
  return data;
}
var csrf = "";
function session({ again = false } = {}) {
  if (again) session.asked = null;
  if (!session.asked) {
    const asked = ask("session").catch(() => ({})).then((got) => {
      csrf = got.mode === "household" && got.csrf ? got.csrf : "";
      const mode = csrf ? "household" : got.mode === "read-only" ? "read-only" : "none";
      if (mode !== state.mode) change({ mode, epoch: state.epoch + (state.settings && mode !== "none" ? 1 : 0) });
      return mode;
    });
    session.asked = asked;
  }
  return session.asked;
}
session.asked = null;
var get = (route, args = {}) => {
  const query2 = new URLSearchParams(args).toString();
  return ask(query2 ? `${route}?${query2}` : route);
};
async function post(route, body, type = "application/json") {
  await session();
  const send = () => ask(route, {
    method: "POST",
    body: type === "application/json" ? JSON.stringify(body) : body,
    headers: { "Content-Type": type, [CSRF_HEADER]: csrf }
  });
  const used = csrf;
  try {
    return await send();
  } catch (e) {
    if (e.status !== 403) throw e;
    await session({ again: true });
    if (!csrf || csrf === used) throw e;
    try {
      return await send();
    } catch (second) {
      second.renewed = true;
      throw second;
    }
  }
}
var entry = (place) => get("entry", place).then((got) => got.entry);
var storeHistory = (place) => get("store-history", place);
var bankChecks = () => get("banks").then((got) => got.banks);
var lastChanges = () => get("history");
var connections = () => get("connections");
var everythingOk = () => get("doctor").then((got) => got.rows);
var versionNews = () => get("update");
var waiting = { epoch: -1, promise: null };
function allWaiting() {
  if (waiting.epoch !== state.epoch) {
    const promise = loadWaiting();
    waiting = { epoch: state.epoch, promise };
    promise.catch(() => {
      if (waiting.promise === promise) waiting = { epoch: -1, promise: null };
    });
  }
  return waiting.promise;
}
async function loadWaiting(tries = 3) {
  const items = [];
  const stores = {};
  let total = null;
  for (let offset = 0; offset !== null; ) {
    const got = await get("waiting", { offset, limit: 500 });
    if (total !== null && got.total !== total && tries) return loadWaiting(tries - 1);
    total = got.total;
    items.push(...got.items);
    Object.assign(stores, got.stores);
    offset = got.next_offset;
  }
  return { total, items, stores };
}
var OTHER = { id: "everything-else", name: "Everything else", color: "gray" };
var CASH = { account: "Assets:Cash", untracked: "Expenses:Cash:Untracked" };
var LAST = 1e4;
function settingsOf(got, lists) {
  const prefs = got ? got.prefs : null;
  const names2 = new Map(Object.entries(lists && lists.names || {}));
  const byAccount = new Map((prefs && prefs.categories || []).map((c) => [c.account, c.group]));
  const groups = prefs ? prefs.groups : [OTHER];
  const known = new Map(groups.map((g) => [g.id, g]));
  const own = new Map((prefs && prefs.accounts || []).map((a) => [a.account, a]));
  const cash = prefs && prefs.cash || CASH;
  return {
    asked: !!prefs,
    simple: prefs ? prefs.view.simple !== false : false,
    taxes: prefs ? prefs.view.spending_includes_taxes !== false : true,
    name: (account) => {
      if (/(^|:)Uncategorized$/.test(account)) return "Not sorted yet";
      return names2.get(account) || (account === cash.untracked ? "Cash, not tracked" : plainName(account));
    },
    groups,
    group: (account) => known.get(byAccount.get(account)) || known.get(OTHER.id) || OTHER,
    categories: lists && lists.categories || [],
    transfers: lists && lists.transfers || [],
    accounts: lists && lists.accounts || [],
    order: (account) => own.get(account)?.order ?? LAST,
    hidden: (account) => !!own.get(account)?.hidden,
    cash,
    prefs,
    warning: got ? got.warning || "" : ""
  };
}
var DEFAULTS = settingsOf(null, null);
var loading = { epoch: -1, promise: null };
function settings() {
  if (loading.epoch !== state.epoch) {
    const { epoch } = state;
    const promise = session().then(async (mode) => {
      if (mode === "none") return state.settings || DEFAULTS;
      try {
        return settingsOf(...await Promise.all([get("prefs"), get("categories")]));
      } catch (e) {
        return state.settings || DEFAULTS;
      }
    }).then((found2) => {
      if (epoch === state.epoch && state.settings !== found2) change({ settings: found2 });
      return found2;
    });
    loading = { epoch, promise };
  }
  return loading.promise;
}
var preview = (action, input) => post("preview", { action, input });
async function commit(previewId) {
  try {
    return await post("commit", { preview_id: previewId });
  } finally {
    saved();
  }
}
function saved() {
  change({ epoch: state.epoch + 1 });
}
async function saveNow(action, input) {
  const seen = await preview(action, input);
  return commit(seen.preview_id);
}
var claimToken = (token, step = "") => post("simplefin/claim", step ? { token, step } : { token });
var uploadFile = (file, type) => post(
  `upload?type=${encodeURIComponent(type)}`,
  file,
  "application/octet-stream"
);
var LOOK_MS = 400;
var pause = (ms) => new Promise((done) => setTimeout(done, ms));
async function follow(id, show) {
  for (; ; ) {
    let job;
    try {
      job = await get(`jobs/${id}`);
    } catch (e) {
      job = { ok: false, id, kind: "", state: "failed", sentences: [e.message], parts: [], progress: "" };
    }
    show(job);
    if (job.state !== "running") return job;
    await pause(LOOK_MS);
  }
}
async function runJob(route, body, show = () => {
}) {
  const { job } = await post(route, body);
  return follow(job, show);
}
var showCheck = (step) => (job) => {
  change({ job: { ...job, step } });
  if (job.state !== "running") saved();
};
async function check(step, { previewId = "", uploadId = "" } = {}) {
  const words = previewId ? "Adding the new lines\u2026" : "Checking\u2026";
  change({ job: {
    state: "running",
    kind: previewId ? "refresh" : "preview",
    progress: words,
    sentences: [],
    parts: [],
    step
  } });
  try {
    return await runJob("jobs/refresh", {
      step,
      ...previewId ? { preview_id: previewId } : {},
      ...uploadId ? { upload_id: uploadId } : {}
    }, showCheck(step));
  } catch (e) {
    const job = { ok: false, state: "failed", kind: "preview", sentences: [e.message], parts: [], step };
    change({ job });
    return job;
  }
}
var forgetJob = () => change({ job: null });
var found = false;
async function findJob() {
  if (found || state.job || await session() !== "household") return;
  found = true;
  let job;
  try {
    job = await get("jobs/current");
  } catch (e) {
    return;
  }
  if (!["preview", "refresh"].includes(job.kind) || state.job) return;
  const step = job.parts.length === 1 ? job.parts[0].id : "*";
  if (job.state === "running") await follow(job.id, showCheck(step));
  else if (job.kind === "preview" && job.preview_id) change({ job: { ...job, step } });
}
var renewed = /* @__PURE__ */ new WeakMap();
function freshLedger(ledger) {
  const { epoch } = state;
  if (!epoch) return Promise.resolve(ledger);
  const known = renewed.get(ledger);
  if (known && known.epoch === epoch) return known.promise;
  const promise = datesOf().then((data) => ({ ...ledger, ...data }));
  renewed.set(ledger, { epoch, promise });
  return promise;
}
async function datesOf() {
  try {
    const filters = new URLSearchParams();
    const here = new URLSearchParams(window.location.search);
    for (const name of ["time", "account", "filter"]) if (here.get(name)) filters.set(name, here.get(name));
    const answer = await fetch(new URL(
      `${base()}/extension/FavaDashboards/v2_ledger?${filters}`,
      window.location.href
    ).href);
    const { success, data } = await answer.json();
    return success ? data.ledgerData : {};
  } catch (e) {
    return {};
  }
}
async function wholeBook(bql) {
  const query2 = new URLSearchParams({ bql });
  const answer = await fetch(new URL(`${base()}/extension/FavaDashboards/query?${query2}`, window.location.href).href);
  const { success, data, error } = await answer.json();
  if (!success) throw new Error(error || "The books did not answer.");
  return data.result;
}
function useLoaded(ledger, load, deps = []) {
  const { epoch } = useStore();
  const [got, setGot] = React2.useState({});
  React2.useEffect(() => {
    let wanted = true;
    Promise.all([freshLedger(ledger), settings()]).then(([fresh, found2]) => load(fresh, found2)).then(
      (value) => wanted && setGot({ value, done: true }),
      (error) => wanted && setGot({ error, done: true })
    );
    return () => {
      wanted = false;
    };
  }, [ledger, epoch, ...deps]);
  return got;
}

// src/kit/simple-view.tsx
import React4 from "react";

// src/kit/dialog.tsx
import React3 from "react";
var shown = { views: [], toast: null, asking: null, host: "" };
var unsaved = false;
var opener = null;
var count = 0;
var hosts = /* @__PURE__ */ new Set();
var listeners3 = /* @__PURE__ */ new Set();
var subscribe3 = (listener) => {
  listeners3.add(listener);
  return () => listeners3.delete(listener);
};
function change2(values) {
  shown = { ...shown, ...values };
  for (const listener of [...listeners3]) listener();
}
var useShown = () => React3.useSyncExternalStore(subscribe3, () => shown);
var active = () => typeof document === "undefined" ? null : document.activeElement;
function focusOn(target) {
  if (!target) return;
  const { element, key } = target;
  const sameKey = () => [...document.querySelectorAll("[data-opener]")].find((el) => el.dataset.opener === key);
  const found2 = element && element.isConnected ? element : key ? sameKey() : null;
  if (found2 && typeof found2.focus === "function") found2.focus();
}
var targetNow = () => {
  const element = active();
  const from = element && element.closest ? element.closest("[data-opener]") : null;
  return { element: from || element, key: from ? from.dataset.opener : "" };
};
function openView(title, Comp, props = {}) {
  guarded(() => {
    count += 1;
    const from = targetNow();
    if (!shown.views.length) opener = from;
    change2({ views: [...shown.views, { id: count, title, Comp, props, from }] });
  });
}
function turnView(title, Comp, props = {}) {
  guarded(() => {
    count += 1;
    const last = shown.views[shown.views.length - 1];
    change2({ views: [...shown.views.slice(0, -1), { id: count, title, Comp, props, from: last && last.from }] });
  });
}
function renameView(Comp, title) {
  const last = shown.views[shown.views.length - 1];
  if (!last || last.Comp !== Comp || last.title === title) return;
  change2({ views: [...shown.views.slice(0, -1), { ...last, title }] });
}
function guarded(act) {
  if (!unsaved) act();
  else change2({ asking: { act, from: targetNow() } });
}
var closeAll = () => guarded(end);
function end() {
  unsaved = false;
  change2({ views: [], asking: null });
}
var goBack = () => guarded(back);
function back() {
  if (shown.views.length < 2) {
    end();
    return;
  }
  const { from } = shown.views[shown.views.length - 1];
  unsaved = false;
  change2({ views: shown.views.slice(0, -1), asking: null });
  setTimeout(() => focusOn(from), 0);
}
function viewDone() {
  unsaved = false;
  back();
}
function useUnsaved(is) {
  React3.useEffect(() => {
    unsaved = is;
    if (!is || typeof window === "undefined") return void 0;
    const stop = (e) => e.preventDefault();
    window.addEventListener("beforeunload", stop);
    return () => {
      unsaved = false;
      window.removeEventListener("beforeunload", stop);
    };
  }, [is]);
}
var say = (text2, commit2 = "", undo = "Undo") => {
  change2({ toast: { text: text2, commit: commit2, undo, busy: false } });
};
function Toast({ toast }) {
  const store = useStore();
  const press = async () => {
    if (shown.toast !== toast || toast.busy) return;
    const now = { ...toast, busy: true };
    change2({ toast: now });
    try {
      const done = await saveNow("changes.undo", { expect: toast.commit });
      if (toast.undo === "Undo") say("Taken back. Your books are as they were before.", done.commit, "Put it back");
      else say("Your change is in the books again.", done.commit, "Undo");
    } catch (e) {
      say(e.message);
    }
  };
  return <div className="bb bb-toast">
      <span>{toast.text}</span>
      {toast.commit && canSave(store) ? <button
    type="button"
    className="bb-button bb-main"
    aria-disabled={toast.busy}
    onClick={press}
  >
          {toast.undo}
        </button> : null}
      <button type="button" className="bb-button" onClick={() => change2({ toast: null })}>OK</button>
    </div>;
}
function Expert({ href, children }) {
  return useSimple() || !href ? null : <a className="bb-button" href={href}>{children}</a>;
}
function Dialog({ views, toast, asking, ledger }) {
  const box = React3.useRef(null);
  const title = React3.useRef(null);
  const view = views[views.length - 1];
  React3.useEffect(() => {
    const el = box.current;
    if (el && el.showModal && !el.open) el.showModal();
    return () => {
      if (el && el.open) el.close();
      focusOn(opener);
    };
  }, []);
  React3.useEffect(() => {
    if (title.current) title.current.focus();
  }, [view.id]);
  const { Comp } = view;
  const cancel = (e) => {
    e.preventDefault();
    closeAll();
  };
  const closed = () => {
    if (!shown.views.length) return;
    closeAll();
    if (shown.asking && box.current && !box.current.open) box.current.showModal();
  };
  return <dialog
    ref={box}
    className="bb bb-dialog"
    aria-labelledby="bb-dialog-title"
    onCancel={cancel}
    onClose={closed}
  >
      <div className="bb-dialog-head">
        {views.length > 1 ? <button type="button" className="bb-button" onClick={goBack}>Back</button> : null}
        <h2 id="bb-dialog-title" tabIndex={-1} ref={title}>
          {Comp.bankTitle ? <span data-bank-text="1">{view.title}</span> : view.title}
        </h2>
        <button type="button" className="bb-button" aria-label="Close" onClick={closeAll}>✕</button>
      </div>
      {asking ? <Asking act={asking.act} from={asking.from} /> : null}
      <div className="bb-dialog-body bb-dialog-scroll" key={view.id}><Comp ledger={ledger} {...view.props} /></div>
      <div role="status">{toast ? <Toast toast={toast} /> : null}</div>
    </dialog>;
}
function Asking({ act, from }) {
  const keep2 = React3.useRef(null);
  React3.useEffect(() => {
    if (keep2.current) keep2.current.focus();
  }, []);
  const stay = () => {
    change2({ asking: null });
    focusOn(from);
  };
  const drop = () => {
    unsaved = false;
    change2({ asking: null });
    act();
  };
  return <div className="bb-dialog-body bb-ask" role="alert">
      <div className="bb-box">
        <p>Your change is not saved yet.</p>
        <div className="bb-row">
          <button type="button" className="bb-button bb-main" ref={keep2} onClick={stay}>
            Keep editing
          </button>
          <button type="button" className="bb-button" onClick={drop}>Drop the change</button>
        </div>
      </div>
    </div>;
}
function DialogHost({ ledger }) {
  const id = React3.useId();
  React3.useEffect(() => {
    hosts.add(id);
    change2({ host: [...hosts][0] });
    return () => {
      hosts.delete(id);
      const [first = ""] = hosts;
      if (!first) end();
      change2({ host: first });
    };
  }, []);
  const { host, views, toast, asking } = useShown();
  if (host !== id) return null;
  return <React3.Fragment>
      {views.length ? <Dialog views={views} toast={toast} asking={asking} ledger={ledger} /> : null}
      <div role="status">{toast && !views.length ? <Toast toast={toast} /> : null}</div>
    </React3.Fragment>;
}

// src/kit/simple-view.tsx
var SIMPLE = "simple-books";
var PAGE = `html.${SIMPLE}:has(#favaDashboardsApp)`;
var STYLE2 = `
${PAGE} body > aside, ${PAGE} body > .aside-buttons, ${PAGE} body > div > aside, ${PAGE} .aside-buttons,
${PAGE} body > header form, ${PAGE} body > header input, ${PAGE} body > header .reload-page,
${PAGE} .notifications .warning { display: none; }
${PAGE} { --aside-width: 0px; }
`;
function applySimpleView(simple) {
  installStyle("bookbot-simple", STYLE2);
  if (typeof document === "undefined" || !document.documentElement || !document.documentElement.classList) return;
  document.documentElement.classList.toggle(SIMPLE, !!simple);
}
function useSimple() {
  const found2 = useStore().settings;
  React4.useEffect(() => {
    settings();
  }, []);
  return found2 ? found2.simple : true;
}
function ViewChoices() {
  const store = useStore();
  const [busy, setBusy] = React4.useState(false);
  const found2 = store.settings;
  if (!found2) return <p className="bb-muted">One moment…</p>;
  if (!canSave(store)) {
    const taxes2 = found2.taxes ? "includes" : "leaves out";
    const menu = found2.simple ? "hidden" : "there";
    return <p className="bb-muted">
        {`Spending ${taxes2} taxes. The accounting menu is ${menu}.`}
      </p>;
  }
  const save = async (view, text2) => {
    if (busy) return;
    setBusy(true);
    try {
      const done = await saveNow("prefs.save", { view });
      say(text2, done.commit);
    } catch (e) {
      say(e.message);
    }
    setBusy(false);
  };
  return <div>
      <label className="bb-check">
        <input
    type="checkbox"
    checked={!found2.simple}
    disabled={busy}
    onChange={(e) => save(
      { simple: !e.target.checked },
      e.target.checked ? "The accounting menu is there now." : "The accounting menu is hidden."
    )}
  />
        <span>Show accounting menu (experts)</span>
      </label>
      <label className="bb-check">
        <input
    type="checkbox"
    checked={found2.taxes}
    disabled={busy}
    onChange={(e) => save(
      { spending_includes_taxes: e.target.checked },
      e.target.checked ? "Spending includes taxes now." : "Spending leaves out taxes now."
    )}
  />
        <span>Count taxes as spending</span>
      </label>
    </div>;
}

// src/kit/panel.tsx
import React5 from "react";
import { EChartsPanel } from "fava-dashboards";
var wentWrong = (error) => <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
var oneMoment = () => <p className="bb-muted">One moment…</p>;
function panel({ title, kind = "view", width = "100%", height = "auto", load, ...rest }) {
  function Panel(props) {
    const simple = useSimple();
    const { value, error, done } = useLoaded(
      props.ledger,
      (ledger, settings2) => load({ ...props, ledger, settings: settings2 }),
      [props.variables]
    );
    React5.useEffect(() => {
      installStyle();
      applySimpleView(simple);
    }, [simple]);
    return <div className="bb bb-full">
        {error ? wentWrong(error) : !done ? oneMoment() : <Content kind={kind} value={value} title={title} />}
        <DialogHost ledger={props.ledger} />
      </div>;
  }
  Panel.load = (args) => load({ settings: DEFAULTS, ...args });
  Panel.shows = kind;
  return { title, kind: "react", width, height, spec: Panel, ...rest };
}
function unless(inside, guard) {
  const { spec: Inside } = inside;
  function Panel(props) {
    const { value, error, done } = useLoaded(
      props.ledger,
      (ledger, settings2) => guard({ ...props, ledger, settings: settings2 })
    );
    if (done && !error && !value.over) {
      return <div className="bb bb-column">
          <Inside {...props} />
          {value.under ? <Note>{value.under}</Note> : null}
        </div>;
    }
    return <div className="bb bb-full">
        {error ? wentWrong(error) : done ? value.over : oneMoment()}
        <DialogHost ledger={props.ledger} />
      </div>;
  }
  Panel.load = Inside.load;
  Panel.shows = Inside.shows;
  return { ...inside, spec: Panel };
}
function Content({ kind, value, title }) {
  if (kind === "chart") return <Chart value={value} title={title} />;
  return kind === "table" ? <Table {...value} /> : value;
}
function legendOf({ names: names2, series }) {
  const list3 = names2 ? series.flatMap((s) => s.type === "pie" ? s.data : [s]) : [];
  return list3.map((x) => ({ name: x.name, color: x.itemStyle.color }));
}
function Chart({ value, title }) {
  const spec = React5.useMemo(() => Object.fromEntries(Object.entries(value).filter(([k]) => k !== "names")), [value]);
  const names2 = legendOf(value);
  return <div className="bb-chart">
      {names2.length ? <ul className="bb-legend" aria-label="What each color is">
          {names2.map((s) => <li key={s.name}>
              <span className="bb-swatch" aria-hidden="true" style={onColor(s.color)} />
              {s.name}
            </li>)}
        </ul> : null}
      <div role="img" aria-label={title}><EChartsPanel spec={spec} /></div>
    </div>;
}
var PHONE = 640;
function useNarrow(width = PHONE) {
  const media = React5.useMemo(() => {
    if (typeof window === "undefined" || !window.matchMedia) return null;
    return window.matchMedia(`(max-width: ${width}px)`);
  }, [width]);
  const subscribe5 = React5.useCallback((listener) => {
    if (!media || !media.addEventListener) return () => {
    };
    media.addEventListener("change", listener);
    return () => media.removeEventListener("change", listener);
  }, [media]);
  return React5.useSyncExternalStore(subscribe5, () => !!media && media.matches);
}
function Card({ label, value, note = null, color = INK, onOpen = null }) {
  const inside = <React5.Fragment>
      <span className="bb-card-label">{label}{onOpen ? " \u203A" : ""}</span>
      <span className="bb-card-value" style={inColor(color)}>{value}</span>
      <span className="bb-card-note">{note}</span>
    </React5.Fragment>;
  if (!onOpen) return <div className="bb-card">{inside}</div>;
  return <button type="button" className="bb-card" data-opener={`card ${label}`} onClick={onOpen}>{inside}</button>;
}
var Cards = ({ children }) => <div className="bb-cards">{children}</div>;
var Empty = ({ children = "No entries yet." }) => <p className="bb-muted">{children}</p>;
function emptyChart(message = "No entries yet.") {
  return { title: {
    text: message,
    left: "center",
    top: "middle",
    textStyle: { color: MUTED, fontSize: 15, fontWeight: "normal" }
  } };
}
var Note = ({ children }) => <p className="bb-note">{children}</p>;
var BankText = ({ children }) => <span data-bank-text="1">{children}</span>;
var table = (columns, rows, { message = "No entries yet.", open = null } = {}) => {
  const numbered = rows.map((r, i) => ({ ...r, id: i }));
  return { columns, rows: numbered, message, open };
};
var emptyTable = (message = "No entries yet.") => table([], [], { message });
function Table({ columns, rows, message, open, caption = "" }) {
  const narrow = useNarrow();
  if (!rows.length) return <Empty>{message}</Empty>;
  const cls = (c) => c.align === "right" ? "bb-num" : void 0;
  const wide = ({ minWidth }) => narrow ? {} : { minWidth };
  const pressRow = (act) => (e) => {
    e?.currentTarget?.querySelector?.("[data-opener]")?.focus();
    act();
  };
  const valueOf = (c, row) => c.valueGetter ? c.valueGetter(row[c.field], row) : row[c.field];
  const textOf = (c, row) => c.valueFormatter ? c.valueFormatter(valueOf(c, row), row) : valueOf(c, row);
  const cell = (c, row, button) => {
    const value = valueOf(c, row);
    const text2 = c.bank ? <BankText>{textOf(c, row)}</BankText> : textOf(c, row);
    const act = button && open ? open(row) : null;
    const color = c.color ? c.color(row, value) : "";
    if (act) {
      return <button
        type="button"
        className="bb-open"
        data-opener={`row ${row.id} ${row.entry || row.account || ""}`}
        onClick={(e) => {
          e.stopPropagation();
          act();
        }}
      >
          {text2}
        </button>;
    }
    return color ? <span style={inColor(color)}>{text2}</span> : text2;
  };
  const name = columns.find((c) => c.phone === "name") || columns[0];
  const amount = columns.find((c) => c.phone === "amount") || columns.filter((c) => c.align === "right").pop();
  const under = columns.filter((c) => c !== name && c !== amount);
  const shown2 = !narrow ? columns : amount ? [name, amount] : [name];
  const below = (row) => under.filter((c) => textOf(c, row)).map((c, i) => <React5.Fragment key={c.field}>
      {i ? " \xB7 " : ""}{c.phone === "plain" ? "" : `${c.headerName}: `}{cell(c, row, false)}
    </React5.Fragment>);
  return (
    // A table can be wider than its place. With no button in it, the box takes the focus, and the arrow keys move it.
    <div className="bb-scroll" {...open ? {} : { tabIndex: 0, role: "group", "aria-label": caption || "Table" }}>
      <table className={narrow ? "bb-table bb-phone" : "bb-table"}>
        {caption ? <caption className="bb-muted">{caption}</caption> : null}
        <thead>
          <tr>{shown2.map((c) => <th
      key={c.field}
      scope="col"
      className={cls(c)}
      style={wide(c)}
    >{c.headerName}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row) => {
      const act = open ? open(row) : null;
      return <tr key={row.id} className={act ? "bb-press" : void 0} onClick={act ? pressRow(act) : void 0}>
                {shown2.map((c, i) => <td key={c.field} className={cls(c)}>
                    {cell(c, row, i === 0)}
                    {narrow && i === 0 && under.length ? <span className="bb-under">{below(row)}</span> : null}
                  </td>)}
              </tr>;
    })}
        </tbody>
      </table>
    </div>
  );
}
function monthChart({ months, labels, series, axis, tooltip, legend = true, extra = {} }) {
  return {
    animation: false,
    grid: { left: 8, right: 16, top: 12, bottom: 8, containLabel: true },
    names: legend,
    tooltip: { trigger: "axis", valueFormatter: tooltip, textStyle: { fontSize: 15 } },
    xAxis: { type: "category", data: labels || months, axisLabel: AXIS, axisLine: { lineStyle: { color: BORDER } } },
    yAxis: { type: "value", axisLabel: { ...AXIS, formatter: axis }, splitLine: SPLIT_LINE },
    series,
    ...extra
  };
}

// src/kit/category-picker.tsx
import React6 from "react";
var plain = (text2) => String(text2).normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
function distance(a, b, most) {
  if (Math.abs(a.length - b.length) > most) return most + 1;
  let row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++) {
      next.push(Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)));
    }
    row = next;
  }
  return row[b.length];
}
function nearName(name, categories) {
  const word = (t) => plain(t).replace(/[^\p{L}\p{N}]/gu, "").replace(/ies$/, "y").replace(/s$/, "");
  const wanted = word(name);
  if (!wanted) return null;
  const most = wanted.length > 7 ? 2 : wanted.length > 3 ? 1 : 0;
  return categories.find((c) => distance(wanted, word(c.name), most) <= most) || null;
}
function newAccount(name, income) {
  const words = String(name).normalize("NFKD").replace(/\p{M}/gu, "").replace(
    /['’]/g,
    ""
  ).split(/[^A-Za-z0-9]+/).filter(Boolean);
  const last = words.map((w) => w[0].toUpperCase() + w.slice(1)).join("-");
  return last ? `${income ? "Income" : "Expenses"}:${last}` : "";
}
function Picker({
  label,
  value,
  onChange,
  hint = null,
  found: found2,
  made,
  nameOf: nameOf2,
  income,
  refund,
  onMade,
  spending = false,
  empty = "Choose a category"
}) {
  const [open, setOpen] = React6.useState(false);
  const [text2, setText] = React6.useState("");
  const [at, setAt] = React6.useState(0);
  const [adding, setAdding] = React6.useState(false);
  const button = React6.useRef(null);
  const list3 = React6.useRef(null);
  const before = React6.useRef(null);
  const id = React6.useId();
  const wanted = plain(text2).split(/\s+/).filter(Boolean);
  const fits = (c) => wanted.every((w) => plain(`${c.name} ${leaf(c.account)}`).includes(w));
  const fresh = made.filter((c) => !found2.categories.some((k) => k.account === c.account));
  const all = [...found2.categories, ...fresh].filter((c) => !spending || c.account.startsWith("Expenses:"));
  const sections = [
    ...found2.groups.map((g) => ({
      title: g.name,
      color: groupColor(g.color),
      options: all.filter((c) => c.group === g.id)
    })),
    { title: "Not spending: cash and transfers", color: "", options: spending ? [] : found2.transfers }
  ].map((s) => ({ ...s, options: s.options.filter(fits) })).filter((s) => s.options.length);
  const options = sections.flatMap((s) => s.options);
  const place = Math.min(at, options.length - 1);
  const shelf = React6.useRef(null);
  React6.useEffect(() => {
    const box = shelf.current;
    if (!box || !box.querySelectorAll) return;
    box.style.maxHeight = "";
    const endOf = (e) => e.offsetTop + e.offsetHeight - box.offsetTop;
    const ends = [...box.querySelectorAll(".bb-option")].map(endOf).filter((y) => y <= box.clientHeight);
    if (box.scrollHeight > box.clientHeight && ends.length) box.style.maxHeight = `${ends[ends.length - 1] + 1}px`;
  }, [open, adding, text2]);
  React6.useEffect(() => {
    const option = open && typeof document !== "undefined" ? document.getElementById(`${id}-${place}`) : null;
    if (option && option.scrollIntoView) option.scrollIntoView({ block: "nearest" });
  }, [open, place]);
  const scroller = () => button.current && button.current.closest ? button.current.closest(".bb-dialog-scroll") : null;
  React6.useEffect(() => {
    const box = scroller();
    if (open) {
      if (box && before.current === null) before.current = box.scrollTop;
      const el = list3.current;
      const low = box && el && el.getBoundingClientRect().bottom > box.getBoundingClientRect().bottom - 84;
      if (low) el.closest(".bb-picker").scrollIntoView({ block: "start" });
    } else if (before.current !== null) {
      if (box) box.scrollTop = before.current;
      before.current = null;
    }
  }, [open, adding]);
  const close = () => {
    setOpen(false);
    setAdding(false);
    setText("");
    setAt(0);
    if (button.current) button.current.focus();
  };
  const choose2 = (account) => {
    onChange(account);
    close();
  };
  const keys = (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (options.length) setAt((place + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (options[place]) choose2(options[place].account);
    }
  };
  const escape = (e) => {
    if (e.key !== "Escape" || !open) return;
    e.preventDefault();
    e.stopPropagation();
    close();
  };
  let number = -1;
  return <div className="bb-pick bb-picker" onKeyDown={escape}>
      <div className="bb-label">
        <span id={`${id}-label`}>{label}</span>
        <button
    type="button"
    className="bb-button"
    ref={button}
    aria-expanded={open}
    onClick={() => open ? close() : setOpen(true)}
    aria-labelledby={`${id}-label ${id}-value`}
  >
          <span id={`${id}-value`}>{value ? nameOf2(value) : empty}</span>
        </button>
      </div>
      {hint && !open ? <div className="bb-row">
          <button
    type="button"
    className="bb-button"
    onClick={() => onChange(hint.account)}
  >{`Use ${hint.name}`}</button>
          <span className="bb-muted">{hint.reason}</span>
        </div> : null}
      {open && !adding ? <div className="bb-pick" ref={list3}>
          <input
    className="bb-field"
    autoFocus
    role="combobox"
    aria-expanded="true"
    aria-autocomplete="list"
    aria-controls={`${id}-list`}
    aria-activedescendant={options[place] ? `${id}-${place}` : void 0}
    aria-label="Search the categories"
    placeholder="Search"
    value={text2}
    onKeyDown={keys}
    onChange={(e) => {
      setText(e.target.value);
      setAt(0);
    }}
  />
          <div
    className="bb-options"
    role="listbox"
    id={`${id}-list`}
    aria-label="Categories"
    ref={shelf}
  >
            {sections.map((s) => <div role="group" aria-label={s.title} key={s.title}>
                <div className="bb-options-title">
                  {s.color ? <span className="bb-swatch" style={onColor(s.color)} /> : null}{s.title}
                </div>
                {s.options.map((c) => {
    number += 1;
    const mine = number;
    return <div
      key={c.account}
      id={`${id}-${mine}`}
      role="option"
      aria-selected={mine === place}
      className="bb-option"
      onClick={() => choose2(c.account)}
    >
                      {c.name}
                    </div>;
  })}
              </div>)}
            {options.length ? null : <Empty>No category has this name.</Empty>}
          </div>
          <div className="bb-row">
            <button type="button" className="bb-button" onClick={() => setAdding(true)}>+ New category</button>
            {options.length > 4 ? <span className="bb-muted">
                {`${options.length} categories: scroll the list, or search.`}
              </span> : null}
          </div>
        </div> : null}
      {open && adding ? <div ref={list3}>
          <NewCategory
    start={text2}
    all={all}
    found={found2}
    income={income}
    refund={refund}
    choose={choose2}
    add={(c) => {
      onMade(c);
      choose2(c.account);
    }}
    stop={close}
  />
        </div> : null}
    </div>;
}
function NewCategory({ start, all, found: found2, income, refund, choose: choose2, add: add3, stop }) {
  const [name, setName] = React6.useState(start);
  const [group, setGroup] = React6.useState("everything-else");
  const [comesIn, setComesIn] = React6.useState(income && !refund);
  const account = newAccount(name, comesIn);
  const taken = all.find((c) => c.account === account);
  const near = taken || nearName(name, all);
  return <div className="bb-box">
      <label className="bb-label">
        <span>Name of the new category</span>
        <input className="bb-field" autoFocus value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="bb-label">
        <span>Group</span>
        <select className="bb-field" value={group} onChange={(e) => setGroup(e.target.value)}>
          {found2.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select>
      </label>
      {income ? <label className="bb-check">
          <input type="checkbox" checked={comesIn} onChange={(e) => setComesIn(e.target.checked)} />
          <span>This is money that comes in</span>
        </label> : null}
      {near ? <div className="bb-warn" role="status">
          <p>{`You have \u201C${near.name}\u201D already.`}</p>
          <button type="button" className="bb-button" onClick={() => choose2(near.account)}>
            {`Use ${near.name}`}
          </button>
        </div> : null}
      {name.trim() && !account ? <p className="bb-warn">Use some letters from A to Z or digits in the name.</p> : null}
      <div className="bb-row">
        <button
    type="button"
    className="bb-button bb-main"
    disabled={!account || !!taken}
    onClick={() => add3({ account, name: name.trim(), group })}
  >
          Use this name
        </button>
        <button type="button" className="bb-button" onClick={stop}>Cancel</button>
      </div>
    </div>;
}
var Amount = ({ sign = "", value, set, wrong, example = void 0 }) => <span className="bb-money">
    {sign ? <span aria-hidden="true">{sign}</span> : null}
    <input
  className="bb-field"
  inputMode="decimal"
  autoComplete="off"
  placeholder={example}
  value={value}
  aria-invalid={wrong}
  onChange={(e) => set(e.target.value)}
/>
  </span>;
function SplitEditor({ rows, setRows, total, m, title, stop, pick, what = "Amount" }) {
  const [current, setCurrent] = React6.useState(0);
  const top = React6.useRef(null);
  React6.useEffect(() => {
    const el = top.current;
    const fresh = rows.every((r) => !r.touched);
    if (fresh && el && el.closest && el.closest(".bb-dialog-scroll")) el.scrollIntoView({ block: "start" });
  }, []);
  const cents = rowCents(rows, total);
  const left = leftOf(rows, total);
  const set = (i, values) => setRows(rows.map((r, k) => k === i ? { ...r, ...values } : r));
  const add3 = () => setRows([...rows, { category: "", text: "", touched: false }]);
  const drop = (i) => setRows(rows.filter((r, k) => k !== i));
  return <fieldset className="bb-box" ref={top}>
      <legend>{title}</legend>
      {rows.map((r, i) => <div key={i} className="bb-box bb-part" onFocus={() => setCurrent(i)}>
          <Picker
    label={`Part ${i + 1}`}
    value={r.category}
    onChange={(category2) => set(i, { category: category2 })}
    {...pick}
  />
          <div className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`${what} of part ${i + 1}`}</span>
              <Amount
    sign={m.sign}
    value={r.touched ? r.text : cents[i] ? centsText(cents[i]) : ""}
    wrong={cents[i] === null}
    set={(text2) => set(i, { text: text2, touched: true })}
  />
            </label>
            {rows.length > 2 ? <button
    type="button"
    className="bb-button"
    aria-label={`Take part ${i + 1} away`}
    onClick={() => drop(i)}
  >
                Take away
              </button> : null}
          </div>
        </div>)}
      <p aria-live="polite">
        <strong>{left < 0 ? `${m.size(left)} too much` : `What's left: ${m.cents(left)}`}</strong>
      </p>
      <div className="bb-row">
        <button type="button" className="bb-button" disabled={rows.length >= 20} onClick={add3}>+ Add a part</button>
        <button
    type="button"
    className="bb-button"
    onClick={() => setRows(fillRow(rows, Math.min(current, rows.length - 1), total))}
  >
          Fill remaining
        </button>
        <button type="button" className="bb-button" onClick={stop}>One category</button>
      </div>
    </fieldset>;
}
var ANSWERS = [["wallet", "In my wallet"], ["spent", "Spent on one thing"], ["untracked", "I don\u2019t remember"]];
function CashQuestion({ value, onChange, notCash, children = null }) {
  return <fieldset className="bb-box">
      <legend>What happened to this cash?</legend>
      <div className="bb-row">
        {ANSWERS.map(([id, text2]) => <button
    key={id}
    type="button"
    className="bb-button"
    aria-pressed={value === id}
    onClick={() => onChange(id)}
  >
            {text2}
          </button>)}
        <button type="button" className="bb-button" onClick={notCash}>This was not cash</button>
      </div>
      {value === "spent" ? children : null}
    </fieldset>;
}

// src/kit/tx-modal.tsx
import React7 from "react";
var PAGE2 = 100;
var openList = (title, load, more = {}) => openView(title, ListView, { load, more });
var openTx = (rows, index) => openView(rows[index].name, TxView, { rows, index });
var amountOf = (t) => t.part ?? t.amount;
function ListView({ ledger, load, more }) {
  const { value: rows, error } = useLoaded(ledger, load);
  const can = canSave(useStore());
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  if (!rows) return <Empty>One moment…</Empty>;
  const m = money(ledger.ccy);
  const total = rows.reduce((s, t) => s + amountOf(t), 0);
  return <React7.Fragment>
      {more.note ? <p>{more.note}</p> : null}
      <p>
        {rows.length ? `${plural(rows.length, "transaction")}, together ${m.cents(total)}.` : "No transactions here."}
      </p>
      {rows.length ? <TxTable ledger={ledger} rows={rows} /> : null}
      <Expert href={more.account ? accountUrl(ledger, more.account) : ""}>Open the account (accounting view)</Expert>
      {more.sort && rows.length ? <div className="bb-row bb-actions">
          <a className="bb-button bb-main" href={dashboardUrl(ledger, "To sort")} onClick={closeAll}>
            {can ? "Sort them on To sort" : "See them on To sort"}
          </a>
        </div> : more.address ? <div className="bb-row bb-actions">
          <a className="bb-button" href={dashboardUrl(ledger, "Transactions", more.address)} onClick={closeAll}>
            See them on the page Transactions
          </a>
        </div> : null}
    </React7.Fragment>;
}
var placeWords = (t, name) => t.waiting ? "Not sorted yet" : t.categories.map(name).join(", ");
function TxTable({ ledger, rows }) {
  const [most, setMost] = React7.useState(PAGE2);
  const found2 = useStore().settings || DEFAULTS;
  const m = money(ledger.ccy);
  const spec = table([
    { field: "date", headerName: "Date", minWidth: 110, valueFormatter: dateName, phone: "plain" },
    { field: "name", headerName: "Name", minWidth: 140, phone: "name", bank: true },
    {
      field: "categories",
      headerName: "Category",
      minWidth: 140,
      valueGetter: (v, t) => placeWords(t, found2.name),
      phone: "plain"
    },
    {
      field: "amount",
      headerName: "Amount",
      align: "right",
      valueGetter: (v, t) => amountOf(t),
      valueFormatter: (v, t) => t.kind === "moved" && t.part == null ? `${m.size(v)} moved` : m.cents(v)
    }
  ], rows.slice(0, most), { open: (t) => () => openTx(rows, t.id) });
  return <div>
      <Table {...spec} />
      {rows.length > most ? <div className="bb-row">
          <button type="button" className="bb-button" onClick={() => setMost(most + PAGE2)}>Show more</button>
          <span className="bb-muted">{`${most} of ${rows.length}`}</span>
        </div> : null}
    </div>;
}
function detailOf(t, name) {
  const side = t.postings.find((p) => t.paid.includes(p.account)) || t.postings[0] || {};
  const text2 = (p) => p.cents != null ? centsText(p.cents) : `${p.number ?? ""}`;
  return {
    date: t.date,
    payee: t.payee,
    narration: t.narration,
    waiting: t.waiting,
    bank_text: t.bankText,
    account: side.account || "",
    amount: text2(side),
    currency: side.currency || "",
    problem: "",
    postings: t.postings.map((p) => ({
      account: p.account,
      name: name(p.account),
      amount: text2(p),
      currency: p.currency
    }))
  };
}
async function ask2(t, again = false) {
  const place = { file: t.file, line: t.line, date: t.date };
  let found2;
  try {
    found2 = await entry(t.importId ? { import_id: t.importId } : place);
  } catch (e) {
    if (!t.importId || e.status !== 409) throw e;
    found2 = { ...await entry(place), import_id: "" };
  }
  if (again && found2.import_id && found2.import_id === t.importId) return found2;
  if (found2.date !== t.date || found2.payee !== t.payee || found2.narration !== t.narration) {
    throw new Error("The books changed after this page was loaded.");
  }
  return found2;
}
function TxView({ ledger, rows, index }) {
  const store = useStore();
  const [got, setGot] = React7.useState({ detail: null, found: store.settings || DEFAULTS, error: "", form: 0 });
  const typed = React7.useRef(false);
  React7.useEffect(() => {
    let wanted = true;
    const { asked: before } = got;
    (async () => {
      const found3 = await settings();
      const now2 = before ? got.detail : detailOf(rows[index], found3.name);
      const old = { found: found3, detail: now2, asked: before, error: "" };
      if (await session() === "none") return old;
      try {
        return { found: found3, detail: await ask2(rows[index], before), asked: true, error: "" };
      } catch (e) {
        const quiet = before && e.code === "gone";
        return { ...old, asked: quiet, error: quiet ? "" : e.message };
      }
    })().then((next) => {
      if (!wanted) return;
      const changed2 = got.detail && saysOf(next.detail) !== saysOf(got.detail);
      setGot({ ...next, form: got.form + (changed2 && !typed.current ? 1 : 0) });
      if (next.asked) renameView(TxView, nameIn(next.detail));
    });
    return () => {
      wanted = false;
    };
  }, [store.epoch]);
  const { detail, found: found2, error, asked, form } = got;
  if (!detail) return <Empty>One moment…</Empty>;
  const t = asked ? {
    ...rows[index],
    payee: detail.payee,
    narration: detail.narration,
    name: nameIn(detail),
    waiting: detail.waiting
  } : rows[index];
  const now = rows.map((r, i) => i === index ? t : r);
  const turn = (i) => () => turnView(now[i].name, TxView, { rows: now, index: i });
  const again = () => {
    viewDone();
    saved();
  };
  const ways = <React7.Fragment>
      {rows.length > 1 ? <React7.Fragment>
          <button
    type="button"
    className="bb-button"
    disabled={index === 0}
    onClick={turn(index - 1)}
  >Previous</button>
          <button type="button" className="bb-button" disabled={index === rows.length - 1} onClick={turn(index + 1)}>
            Next
          </button>
          <span className="bb-muted">{`${index + 1} of ${rows.length}`}</span>
        </React7.Fragment> : null}
      <Expert href={t.entry ? entryUrl(t.entry) : ""}>Open in the journal (accounting view)</Expert>
    </React7.Fragment>;
  return <React7.Fragment>
      <Facts ledger={ledger} t={t} detail={detail} />
      {error ? <div className="bb-warn" role="alert">
          <p>{error}</p>
          <button type="button" className="bb-button" onClick={again}>Load the page again</button>
        </div> : null}
      {detail.problem ? <div className="bb-warn">
          <p><strong>This one can&rsquo;t be changed here</strong></p>
          <p>{detail.problem}</p>
        </div> : null}
      {asked && !detail.problem ? <Editor
    key={form}
    ledger={ledger}
    detail={detail}
    found={found2}
    typed={typed}
    ways={ways}
  /> : <div className="bb-row">{ways}</div>}
    </React7.Fragment>;
}
TxView.bankTitle = true;
var saysOf = ({ tx_id, file, line, ...detail }) => JSON.stringify(detail);
var nameIn = (detail) => detail.payee || detail.narration || "No name";
var otherParts = (detail) => {
  const own = detail.postings.findIndex((p) => p.account === detail.account);
  return detail.postings.filter((p, i) => i !== own);
};
var isUnsorted = (account) => /(^|:)Uncategorized(:|$)/.test(account);
var money2 = (detail, ledger) => {
  const m = money(detail.currency || ledger.ccy);
  return {
    size: (text2) => toCents(text2) == null ? `${text2} ${detail.currency}` : m.size(toCents(text2)),
    signed: (text2) => toCents(text2) == null ? `${text2} ${detail.currency}` : m.cents(toCents(text2))
  };
};
function Facts({ ledger, t, detail }) {
  const m = money2(detail, ledger);
  const parts = otherParts(detail);
  const cents = toCents(detail.amount) || 0;
  const income = cents > 0 && !parts.some((p) => p.account.startsWith("Expenses:"));
  const side = detail.postings.find((p) => p.account === detail.account);
  const show = (p) => isUnsorted(p.account) ? "Not sorted yet" : p.name;
  return <div>
      <p className="bb-amount">{m.signed(detail.amount)}</p>
      <dl className="bb-facts">
        <dt>Date</dt><dd>{dateName(detail.date)}</dd>
        <dt>Name</dt><dd><BankText>{nameIn(detail)}</BankText></dd>
        {detail.payee && detail.narration ? <React7.Fragment>
            <dt>Note</dt><dd><BankText>{detail.narration}</BankText></dd>
          </React7.Fragment> : null}
        <dt>{income ? "Paid into" : "Paid with"}</dt><dd>{side ? side.name : "Not known"}</dd>
        <dt>What the bank wrote</dt>
        <dd>
          {detail.bank_text ? <BankText>{detail.bank_text}</BankText> : "Not from a bank"}
        </dd>
        <dt>{parts.length > 1 ? "Parts" : "Category"}</dt>
        <dd>
          {parts.length === 1 ? show(parts[0]) : <ul className="bb-list">
              {parts.map((p, i) => <li key={i}>{`${show(p)}: ${money2({ ...p }, ledger).size(p.amount)}`}</li>)}
            </ul>}
        </dd>
      </dl>
      {t.waiting ? <Note><span className="bb-pill">Waits for you</span> Say what this one is.</Note> : null}
    </div>;
}
var MEMORY = "bookbot-split-categories";
var STORES_KEPT = 100;
var storeOf = (text2) => String(text2).toLowerCase().split(/\s+/).filter((w) => w && !/\d/.test(w)).join(" ");
function lastSplit(store) {
  try {
    const kept2 = JSON.parse(window.localStorage.getItem(MEMORY) || "{}")[storeOf(store)];
    return Array.isArray(kept2) ? kept2.filter((a) => typeof a === "string").slice(0, 20) : [];
  } catch (e) {
    return [];
  }
}
function keepSplit(store, categories) {
  const key = storeOf(store);
  if (!key) return;
  try {
    const { [key]: old, ...rest } = JSON.parse(window.localStorage.getItem(MEMORY) || "{}");
    const all = [...Object.entries(rest), [key, categories]].slice(-STORES_KEPT);
    window.localStorage.setItem(MEMORY, JSON.stringify(Object.fromEntries(all)));
  } catch (e) {
  }
}
var sameParts = (a, b) => {
  const text2 = (list3) => JSON.stringify(list3.map((p) => `${p.category} ${p.cents}`).sort());
  return text2(a) === text2(b);
};
function planOf(detail, {
  name = "",
  category: category2 = "",
  parts = null,
  always = false,
  onlyHere = false,
  settle = "",
  made = []
}) {
  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  const others2 = otherParts(detail);
  const now = others2.map((p) => ({ category: p.account, cents: Math.abs(toCents(p.amount) || 0) }));
  const total = Math.abs(toCents(detail.amount) || 0);
  const wanted = parts || (category2 ? [{ category: category2, cents: total }] : []);
  const change3 = {};
  if (wanted.length && (detail.waiting || !sameParts(now, wanted))) {
    if (wanted.length === 1 && others2.length < 2) change3.category = wanted[0].category;
    else change3.splits = wanted.map((p) => ({ category: p.category, amount: centsText(p.cents) }));
    if (settle && change3.category) {
      if (settle !== "spent" || category2.startsWith("Expenses:")) change3.settle = settle;
    }
  }
  if (name.trim() && name.trim() !== detail.payee) change3.payee = name.trim();
  const input = {};
  const fresh = made.filter((c) => wanted.some((p) => p.category === c.account));
  if (fresh.length) input.categories = fresh.map((c) => ({ account: c.account }));
  if (Object.keys(change3).length) {
    input.edits = [{ ...id, was: { date: detail.date, amount: detail.amount }, ...change3 }];
  }
  if (always && !parts && category2) {
    input.rules = [{ ...id, category: category2, ...onlyHere ? { accounts: [detail.account] } : {} }];
  }
  return Object.keys(input).length ? input : null;
}
function groupsOf(found2, made) {
  const saved2 = new Map((found2.prefs && found2.prefs.categories || []).map((c) => [c.account, c]));
  const says = (c) => c.group !== "everything-else" || c.name !== found2.name(c.account);
  const same2 = (c) => saved2.get(c.account)?.group === c.group && saved2.get(c.account).name === c.name;
  const told = made.filter((c) => says(c) && !same2(c));
  if (!told.length || !found2.prefs) return null;
  const accounts2 = new Set(told.map((c) => c.account));
  return { categories: [
    ...found2.prefs.categories.filter((c) => !accounts2.has(c.account)),
    ...told.map(({ account, name, group }) => ({ account, name, group }))
  ] };
}
function groupStep(found2, made) {
  const groups = groupsOf(found2, made);
  if (!groups) return {};
  const nameOf2 = (id) => (found2.groups.find((g) => g.id === id) || {}).name || "Everything else";
  return {
    first: { action: "prefs.save", input: groups },
    said: made.map((c) => `\u201C${c.name}\u201D will be in the group \u201C${nameOf2(c.group)}\u201D.`)
  };
}
var same = (a, b) => JSON.stringify([a.sentences, a.warnings]) === JSON.stringify([b.sentences, b.warnings]);
function useSaving({ done, refused = null }) {
  const [stage, setStage] = React7.useState(null);
  const [error, setError] = React7.useState("");
  const [working, setWorking] = React7.useState(false);
  const busy = React7.useRef(false);
  const spent = React7.useRef(false);
  const once2 = async (work) => {
    if (busy.current) return;
    busy.current = true;
    setWorking(true);
    setError("");
    try {
      await work();
    } catch (e) {
      if (e.preview) setStage((old) => ({ ...old, seen: e.preview }));
      setError(e.message);
      if (refused) refused(e);
    }
    busy.current = false;
    setWorking(false);
  };
  const look = ({ action, input, first = null, said: said2 = [] }) => once2(async () => {
    if (first) await preview(first.action, first.input);
    const seen = await preview(action, input);
    spent.current = false;
    setStage({ action, input, first, said: said2, seen });
  });
  const save = () => once2(async () => {
    let { seen, first } = stage;
    const again = async () => {
      const next = await preview(stage.action, stage.input);
      spent.current = false;
      const equal = same(next, seen);
      seen = next;
      if (!equal) {
        setStage({ ...stage, first, seen });
        setError("The books changed after the preview. Look at the new one.");
      }
      return equal;
    };
    if (first) {
      await saveNow(first.action, first.input);
      first = null;
      setStage({ ...stage, first });
      if (!await again()) return;
    } else if (spent.current && !await again()) return;
    const send = async () => {
      try {
        return await commit(seen.preview_id);
      } catch (e) {
        spent.current = !e.preview && e.code !== "busy";
        throw e;
      }
    };
    let answer;
    try {
      answer = await send();
    } catch (e) {
      if (!e.renewed) throw e;
      if (!await again()) return;
      answer = await send();
    }
    await done(answer);
  });
  const back2 = () => {
    setStage(null);
    setError("");
  };
  return { stage, error, working, look, save, back: back2 };
}
var ALIKE = /^this looks like an entry that the books have already: (\d{4}-\d{2}-\d{2}) (.*), ([\d.]+) (\S+) \(/;
function Warning({ text: text2 }) {
  const [, day, name, amount, currency] = ALIKE.exec(text2) || [];
  if (!day) return <p className="bb-warn">{`Look at this: ${text2}`}</p>;
  const size = money(currency).size(toCents(amount));
  return <div className="bb-warn">
      <p><strong>You may already have this one</strong></p>
      <p>
        {`${dateName(day)}: `}<BankText>{name}</BankText>{`, ${size}. Save only when yours is another one.`}
      </p>
    </div>;
}
var HEADS = ["Goes away", "Comes back", "This will change back", "To this", "The details of this will change back"];
var ENTRY = new RegExp(`^(${HEADS.join("|")}): (\\d{4}-\\d{2}-\\d{2}) (! )?(.*) \\[([^[\\]]*)\\]$`, "s");
var LEG = /^(.+) (-?\d+(?:\.\d{1,2})?) (\S+)$/;
function entryWords(text2) {
  const [, what, day, waits, name, legs] = ENTRY.exec(text2) || [];
  if (!what) return null;
  const rows = legs.split("; ").map((leg) => LEG.exec(leg)).map((x) => x && {
    cents: toCents(x[2]),
    ccy: x[3],
    name: isUnsorted(x[1].split(" ")[0]) ? "Not sorted yet" : x[1]
  });
  if (rows.some((r) => !r || !r.cents || r.ccy !== rows[0].ccy)) return null;
  const m = money(rows[0].ccy);
  const [from, to] = [rows.filter((r) => r.cents < 0), rows.filter((r) => r.cents > 0)];
  const all = (side) => side.map((r) => `${r.name} ${m.size(r.cents)}`).join(", ");
  const total = (side) => m.size(side.reduce((s, r) => s + r.cents, 0));
  const words = () => {
    if (!from.length || !to.length) return "";
    if (from.length === 1) return `${total(from)} from ${from[0].name} to ${to.length === 1 ? to[0].name : all(to)}`;
    return to.length === 1 ? `${total(to)} to ${to[0].name} from ${all(from)}` : `from ${all(from)} to ${all(to)}`;
  };
  const moved = words();
  if (!moved) return null;
  return { before: `${what}: `, name, after: `, ${dateName(day)}: ${moved}.${waits ? " It waits for you." : ""}` };
}
function Sentence({ text: text2, names: names2 }) {
  const words = entryWords(text2);
  if (words) return <React7.Fragment>{words.before}<BankText>{words.name}</BankText>{words.after}</React7.Fragment>;
  const name = names2.filter((n) => n && text2.includes(n)).sort((a, b) => b.length - a.length)[0];
  if (!name) return text2;
  const at = text2.indexOf(name);
  return <React7.Fragment>
      {text2.slice(0, at)}<BankText>{name}</BankText><Sentence text={text2.slice(at + name.length)} names={names2} />
    </React7.Fragment>;
}
function LookOver({
  saving,
  title = "This will change",
  save = "Save",
  back: back2 = "Go back",
  onBack = saving.back,
  names: names2 = []
}) {
  const store = useStore();
  const { stage, error, working } = saving;
  const top = React7.useRef(null);
  React7.useEffect(() => {
    if (top.current && top.current.scrollIntoView) top.current.scrollIntoView({ block: "nearest" });
  }, []);
  return <div className="bb-box">
      <h3 ref={top}>{title}</h3>
      <ul>
        {[...stage.seen.sentences, ...stage.said].map((s, i) => <li key={i}><Sentence text={s} names={names2} /></li>)}
      </ul>
      {stage.seen.warnings.map((w, i) => <Warning key={i} text={w} />)}
      <Problem text={error} />
      <div className="bb-row bb-actions">
        {canSave(store) ? <button
    type="button"
    className="bb-button bb-main"
    aria-disabled={working}
    onClick={saving.save}
  >
            {save}
          </button> : null}
        <button type="button" className="bb-button" onClick={onBack}>{back2}</button>
      </div>
    </div>;
}
function Editor({ ledger, detail, found: found2, typed, ways }) {
  const store = useStore();
  const others2 = otherParts(detail);
  const total = Math.abs(toCents(detail.amount) || 0);
  const first = React7.useMemo(() => ({
    name: detail.payee,
    category: others2.length === 1 && !isUnsorted(others2[0].account) ? others2[0].account : "",
    rows: others2.length < 2 ? null : others2.map((p) => ({
      category: isUnsorted(p.account) ? "" : p.account,
      text: centsText(Math.abs(toCents(p.amount) || 0)),
      touched: true
    }))
  }), []);
  const [name, setName] = React7.useState(first.name);
  const [category2, setCategory] = React7.useState(first.category);
  const [rows, setRows] = React7.useState(first.rows);
  const [always, setAlways] = React7.useState(false);
  const [onlyHere, setOnlyHere] = React7.useState(false);
  const [made, setMade] = React7.useState([]);
  const [history, setHistory] = React7.useState(null);
  const saving = useSaving({ done: (saved2) => {
    if (parts && parts.length > 1) keepSplit(detail.bank_text || detail.payee, parts.map((p) => p.category));
    say("Saved.", saved2.commit);
    viewDone();
  } });
  const [asking, setAsking] = React7.useState(false);
  const [notCash, setNotCash] = React7.useState(!detail.withdrawal);
  const id = detail.import_id ? { import_id: detail.import_id } : { tx_id: detail.tx_id };
  React7.useEffect(() => {
    storeHistory(id).then(setHistory, () => setHistory(null));
  }, []);
  const parts = rows ? splitParts(rows, total) : null;
  const settleOf = () => {
    if (category2 === found2.cash.account) return "wallet";
    if (category2 === found2.cash.untracked) return "untracked";
    return category2 || asking ? "spent" : "";
  };
  const cash = notCash || rows ? "" : settleOf();
  const input = planOf(detail, { name, category: category2, parts, always, onlyHere, settle: cash, made });
  const newRows = JSON.stringify(rows) !== JSON.stringify(first.rows);
  const touched = name !== first.name || category2 !== first.category || always || newRows;
  typed.current = touched || !!saving.stage;
  useUnsaved(touched);
  if (!canSave(store) && !touched) return <div className="bb-row">{ways}</div>;
  const names2 = new Map(made.map((c) => [c.account, c.name]));
  const nameOf2 = (account) => names2.get(account) || found2.name(account);
  const m = money(detail.currency || ledger.ccy);
  const chosen2 = (rows ? rows.map((r) => r.category) : [category2]).filter(Boolean);
  const goesTo = chosen2.length ? chosen2 : others2.map((p) => p.account);
  const refund = toCents(detail.amount) > 0 && goesTo.some((a) => a.startsWith("Expenses:"));
  const why = rows ? splitProblem(rows, total) : "";
  const top = history && !history.mixed && history.history[0];
  const times = history ? history.history.reduce((s, h) => s + h.count, 0) : 0;
  const hint = top && !rows && top.account !== category2 ? {
    account: top.account,
    name: nameOf2(top.account),
    reason: `${top.count} of ${plural(times, "time")}`
  } : null;
  const canRule = !rows && !!category2 && !!detail.bank_text && !category2.startsWith("Assets:Cash");
  const look = () => {
    const wanted = made.filter((c) => (parts || [{ category: category2 }]).some((p) => p.category === c.account));
    return saving.look({ action: "plan.apply", input, ...groupStep(found2, wanted) });
  };
  if (saving.stage) return <LookOver saving={saving} names={[detail.payee, detail.narration, detail.bank_text]} />;
  const split = () => {
    const known = new Set([...found2.categories, ...found2.transfers].map((c) => c.account));
    const last = lastSplit(detail.bank_text || detail.payee).filter((a) => known.has(a));
    const start = last.length > 1 ? last : [category2, ""];
    setRows(start.map((c) => ({ category: c, text: "", touched: false })));
    setAlways(false);
  };
  const answer = (how2) => {
    setAsking(how2 === "spent");
    const kept2 = cash === "spent" ? category2 : "";
    setCategory(how2 === "wallet" ? found2.cash.account : how2 === "untracked" ? found2.cash.untracked : kept2);
  };
  const pick = {
    found: found2,
    made,
    nameOf: nameOf2,
    income: toCents(detail.amount) > 0,
    refund,
    onMade: (c) => setMade([...made, c])
  };
  return <div className="bb-box">
      <label className="bb-label">
        <span>Name</span>
        <input className="bb-field" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </label>
      {rows ? <SplitEditor
    rows={rows}
    setRows={setRows}
    total={total}
    m={m}
    pick={pick}
    title={refund ? `Refund of ${m.cents(total)}` : `Split ${m.cents(total)}`}
    stop={() => {
      setRows(null);
    }}
  /> : <React7.Fragment>
          {notCash ? <Picker
    label="Category"
    value={category2}
    onChange={setCategory}
    hint={hint}
    {...pick}
  /> : <CashQuestion value={cash} onChange={answer} notCash={() => setNotCash(true)}>
              <Picker
    label="What was it for?"
    value={category2}
    onChange={setCategory}
    hint={hint}
    {...pick}
    spending
  />
            </CashQuestion>}
          <div className="bb-row">
            <button type="button" className="bb-button" onClick={split}>Split bill</button>
            {touched ? null : ways}
          </div>
        </React7.Fragment>}
      {canRule ? <div>
          <label className="bb-check">
            <input type="checkbox" checked={always} onChange={(e) => setAlways(e.target.checked)} />
            <span>Always sort this store</span>
          </label>
          {always ? <div role="group" aria-label="Which card">
              <p className="bb-muted">
                New lines that say “<BankText>{detail.bank_text}</BankText>{`\u201D will go to ${nameOf2(category2)}.`}
              </p>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={!onlyHere} onChange={() => setOnlyHere(false)} />
                <span>On any card</span>
              </label>
              <label className="bb-check">
                <input type="radio" name="bb-where" checked={onlyHere} onChange={() => setOnlyHere(true)} />
                <span>{`Only on this card (${nameOf2(detail.account)})`}</span>
              </label>
              {history && history.mixed ? <p className="bb-warn">
                  This store sells many kinds of things, so one category will often be wrong.
                </p> : null}
            </div> : null}
        </div> : null}
      <Problem text={saving.error} />
      {rows && !touched ? <div className="bb-row">{ways}</div> : null}
      <div className="bb-row bb-actions">
        {canSave(store) ? <button
    type="button"
    className="bb-button bb-main"
    disabled={!input || !!why}
    aria-disabled={saving.working}
    onClick={look}
  >
            Look it over
          </button> : <button type="button" className="bb-button" onClick={() => session({ again: true })}>
            Try again
          </button>}
        {rows && why ? <span className="bb-muted">{why}</span> : null}
      </div>
    </div>;
}
var Problem = ({ text: text2 }) => <div role="alert">{text2 ? <p className="bb-warn">{text2}</p> : null}</div>;

// src/kit/cash-modal.tsx
import React8 from "react";
var openCash = () => openView("Add cash you spent", AddCash);
var openWallet = () => openView("Cash in your wallet", CountWallet);
var newKey = () => `page-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
function cashPlan({ cents, where, category: category2, parts, when, key, made, wallet: wallet2 }) {
  const used = parts ? parts.map((p) => p.category) : [category2];
  const splits = () => parts.map((p) => ({ category: p.category, amount: centsText(p.cents) }));
  const what = used.length === 1 ? { category: used[0] } : { splits: splits() };
  const row = { key, amount: centsText(cents), payee: where.trim(), date: when, cash_account: wallet2, ...what };
  const fresh = made.filter((c) => used.includes(c.account));
  if (!fresh.length) return { action: "cash.add", input: row };
  return { action: "plan.apply", input: { categories: fresh.map((c) => ({ account: c.account })), cash: [row] } };
}
function Submit({ saving, ready, look }) {
  const store = useStore();
  return <React8.Fragment>
      <Problem text={saving.error} />
      <div className="bb-row bb-actions">
        {canSave(store) ? <button
    type="button"
    className="bb-button bb-main"
    disabled={!ready}
    aria-disabled={saving.working}
    onClick={look}
  >
            Look it over
          </button> : <button type="button" className="bb-button" onClick={() => session({ again: true })}>
            Try again
          </button>}
      </div>
    </React8.Fragment>;
}
function AddCash({ ledger }) {
  const found2 = useStore().settings;
  const [amount, setAmount] = React8.useState("");
  const [where, setWhere] = React8.useState("");
  const [category2, setCategory] = React8.useState("");
  const [when, setWhen] = React8.useState(today());
  const [rows, setRows] = React8.useState(null);
  const [made, setMade] = React8.useState([]);
  const [history, setHistory] = React8.useState(null);
  const key = React8.useRef(newKey());
  const cents = parseCents(amount);
  const total = cents || 0;
  const parts = rows ? splitParts(rows, total) : null;
  const saving = useSaving({ done: (saved2) => {
    if (parts && parts.length > 1) keepSplit(where, parts.map((p) => p.category));
    say("Saved.", saved2.commit);
    viewDone();
  } });
  useUnsaved(!!(amount || where || category2 || rows));
  if (!found2) return null;
  if (saving.stage) return <LookOver saving={saving} />;
  const m = money(ledger.ccy);
  const names2 = new Map(made.map((c) => [c.account, c.name]));
  const nameOf2 = (account) => names2.get(account) || found2.name(account);
  const pick = {
    found: found2,
    made,
    nameOf: nameOf2,
    income: false,
    refund: false,
    spending: true,
    onMade: (c) => setMade([...made, c])
  };
  const problem = rows && total ? splitProblem(rows, total) : "";
  const why = amount && !cents ? "The amount is not a number like 12.50." : problem;
  const ready = total > 0 && where.trim() && /^\d{4}-\d{2}-\d{2}$/.test(when) && (rows ? !why : category2);
  const ask3 = () => {
    if (where.trim()) storeHistory({ payee: where.trim() }).then(setHistory, () => setHistory(null));
  };
  const top = history && !history.mixed && history.history.find((h) => h.account.startsWith("Expenses:"));
  const hint = top && !rows && top.account !== category2 ? {
    account: top.account,
    name: nameOf2(top.account),
    reason: "As the last time"
  } : null;
  const split = () => {
    const last = lastSplit(where).filter((a) => found2.categories.some((c) => c.account === a));
    const start = last.length > 1 ? last : [category2, ""];
    setRows(start.map((c) => ({ category: c, text: "", touched: false })));
  };
  const look = () => {
    const used = made.filter((c) => (parts || [{ category: category2 }]).some((p) => p.category === c.account));
    return saving.look({ ...cashPlan({
      cents,
      where,
      category: category2,
      parts,
      when,
      key: key.current,
      made,
      wallet: found2.cash.account
    }), ...groupStep(found2, used) });
  };
  return <div className="bb-box">
      <p>Record cash you spent from your wallet or pocket.</p>
      <label className="bb-label">
        <span>How much</span>
        <Amount sign={m.sign} example="12.50" value={amount} wrong={!!amount && !cents} set={setAmount} />
      </label>
      <label className="bb-label">
        <span>Where</span>
        <input
    className="bb-field"
    autoComplete="off"
    maxLength={200}
    value={where}
    onBlur={ask3}
    onChange={(e) => setWhere(e.target.value)}
  />
      </label>
      {rows ? <SplitEditor
    rows={rows}
    setRows={setRows}
    total={total}
    m={m}
    pick={pick}
    title={`Split ${m.cents(total)}`}
    stop={() => setRows(null)}
  /> : <React8.Fragment>
          <Picker label="What for" value={category2} onChange={setCategory} hint={hint} {...pick} />
          <div className="bb-row">
            <button type="button" className="bb-button" disabled={!total} onClick={split}>Split</button>
          </div>
        </React8.Fragment>}
      <label className="bb-label">
        <span>When</span>
        <input className="bb-field" type="date" value={when} onChange={(e) => setWhen(e.target.value)} />
      </label>
      {why ? <p className="bb-muted" role="status">{why}</p> : null}
      <Submit saving={saving} ready={!!ready} look={look} />
    </div>;
}
function CountWallet({ ledger }) {
  const found2 = useStore().settings;
  const [amount, setAmount] = React8.useState("");
  const saving = useSaving({ done: (saved2) => {
    say(saved2.commit ? "Saved." : "Your books said the same already.", saved2.commit);
    viewDone();
  } });
  useUnsaved(!!amount);
  if (!found2) return null;
  if (saving.stage) return <LookOver saving={saving} />;
  const cents = parseCents(amount);
  const { account, untracked } = found2.cash;
  const look = () => saving.look({ action: "cash.add", input: {
    counted: centsText(cents),
    date: today(),
    cash_account: account,
    untracked
  } });
  const goes = `The difference to your books goes to \u201C${found2.name(untracked)}\u201D.`;
  return <div className="bb-box">
      <label className="bb-label">
        <span>How much do you have now?</span>
        <Amount
    sign={money(ledger.ccy).sign}
    example="25.00"
    value={amount}
    wrong={!!amount && cents === null}
    set={setAmount}
  />
      </label>
      <p className="bb-muted">
        {`Count the cash in your wallet, today, ${dateName(today())}. ${goes}`}
      </p>
      <Submit saving={saving} ready={cents !== null} look={look} />
    </div>;
}

// src/kit/job-progress.tsx
import React9 from "react";
function partWords(part) {
  if (part.state === "failed") return part.sentences[0] || "This check did not work.";
  if (part.state !== "done") return "Not checked yet.";
  if (!part.new) return "Nothing new.";
  const into = part.accounts.length ? `, on ${part.accounts.join(" and ")}` : "";
  const sorted = part.new - part.waits;
  const rules = sorted > 0 ? `Your rules sort ${sorted}. ` : "";
  const them = part.waits === 1 ? "it is" : "they are";
  const waits = part.waits ? `${part.waits} will wait for you to say what ${them}.` : "";
  return `${plural(part.new, "new line")}${into}. ${rules}${waits}`;
}
function Parts({ parts }) {
  if (!parts.length) return null;
  return <ul>
      {parts.map((p) => <li key={p.id}>
          <strong>{p.name}</strong>
          {`: ${p.state === "failed" ? "not checked. " : ""}${partWords(p)}`}
        </li>)}
    </ul>;
}
async function answered(asked, show, nobody) {
  if (await session() === "none") return <Empty>{nobody}</Empty>;
  try {
    return show(await asked());
  } catch (e) {
    return <Problem text={e.message} />;
  }
}
function JobBox() {
  const store = useStore();
  const pressed = React9.useRef("");
  React9.useEffect(() => {
    findJob();
  }, []);
  const { job } = store;
  if (!job || !canSave(store)) return null;
  const confirm = () => {
    if (pressed.current === job.preview_id) return;
    pressed.current = job.preview_id;
    check(job.step, { previewId: job.preview_id });
  };
  const running = job.state === "running";
  const lines = (job.parts || []).reduce((n, p) => n + (p.new || 0), 0);
  const asks = !running && !!job.preview_id;
  return <div className="bb-box">
      <div role="status" aria-live="polite">
        {running ? <p>{job.progress || "One moment\u2026"}</p> : null}
        {!running && job.state === "done" ? <React9.Fragment>
            <h3>{asks ? lines ? "This would come in" : "There is nothing new" : "Done"}</h3>
            {asks ? null : job.sentences.map((s, i) => <p key={i}>{s}</p>)}
          </React9.Fragment> : null}
      </div>
      {!running && job.state === "failed" ? <Problem text={job.sentences.join(" ")} /> : null}
      {job.parts.length > 1 || asks ? <Parts parts={job.parts} /> : null}
      {running ? <p className="bb-muted">You can go to another page. The check goes on.</p> : <div className="bb-row">
          {asks && lines ? <button type="button" className="bb-button bb-main" onClick={confirm}>
              {`Confirm: add ${plural(lines, "line")}`}
            </button> : null}
          <button type="button" className="bb-button" onClick={forgetJob}>{asks && lines ? "Not now" : "OK"}</button>
        </div>}
    </div>;
}

// src/kit/connect-modal.tsx
import React10 from "react";
var KINDS = [
  ["checking", "Checking account"],
  ["savings", "Savings account"],
  ["card", "Credit card"],
  ["loan", "Loan"],
  ["other", "Something else"]
];
var owes = (kind) => kind === "card" || kind === "loan";
var openConnect = ({ step = "", again = false, renew = false } = {}) => openView(
  renew ? "Connect your bank again" : step ? "New accounts at your bank" : "Connect a bank",
  Connect,
  { step, start: !renew && (step || again) ? "ask" : "" }
);
var firstName = (text2) => {
  const plain3 = String(text2).replace(/[^\p{L}\p{N} .,'&()+/-]/gu, " ");
  return plain3.replace(/\s+/g, " ").trim().slice(0, 60);
};
function rowOf(offer) {
  const cents = offer.balance === "" ? null : parseCents(offer.balance.replace("-", ""));
  const less = offer.balance.startsWith("-");
  const own = owes(offer.kind);
  return {
    ref: offer.ref,
    bank: offer.bank,
    title: offer.name,
    on: offer.wanted && !offer.problem,
    problem: offer.problem,
    kind: offer.kind,
    account: offer.account,
    name: firstName(offer.name),
    given: cents !== null,
    amount: cents === null ? "" : `${less !== own && cents ? "-" : ""}${centsText(cents)}`
  };
}
function centsOf(text2) {
  const plain3 = text2.trim();
  const cents = parseCents(plain3.replace(/^[-−]\s*/, ""));
  return cents === null ? null : /^[-−]/.test(plain3) ? -cents : cents;
}
function connectInput(step, rows, used) {
  const accounts2 = rows.filter((r) => r.on).map((r) => {
    const cents = r.amount.trim() && !used.has(r.account) ? centsOf(r.amount) : null;
    return {
      ref: r.ref,
      kind: r.kind,
      name: r.name.trim(),
      account: r.account,
      balance: cents === null ? "" : centsText(owes(r.kind) ? -cents : cents)
    };
  });
  return { ...step ? { step } : {}, accounts: accounts2 };
}
function Connect({ ledger, step, start }) {
  const [stage, setStage] = React10.useState(start || "token");
  const [offer, setOffer] = React10.useState(null);
  const [error, setError] = React10.useState("");
  const ask3 = async (again = false) => {
    setError("");
    setStage("asking");
    try {
      const job = await runJob("simplefin/accounts", { ...step ? { step } : {}, ...again ? { again: "yes" } : {} });
      if (job.state !== "done") throw new Error(job.sentences[0]);
      setOffer(job.connect);
      setStage("accounts");
      if (step) saved();
    } catch (e) {
      setError(e.message);
      setStage("stopped");
    }
  };
  React10.useEffect(() => {
    if (start === "ask") ask3();
  }, []);
  if (stage === "token") return <Token step={step} done={() => ask3()} />;
  if (stage === "accounts") {
    return <Accounts ledger={ledger} step={offer.step} offer={offer} again={() => ask3(true)} />;
  }
  if (stage !== "stopped") return <p role="status">Asking your bank for its accounts…</p>;
  return <div className="bb-box">
      <Problem text={error} />
      <p>If you gave your token already, it is not needed again. You go on from here.</p>
      <div className="bb-row bb-actions">
        <button type="button" className="bb-button bb-main" onClick={() => ask3()}>Try again</button>
        <button type="button" className="bb-button" onClick={() => setStage("token")}>I have a new token</button>
      </div>
    </div>;
}
function Token({ step, done }) {
  const [token, setToken] = React10.useState("");
  const [error, setError] = React10.useState("");
  const [working, setWorking] = React10.useState(false);
  const busy = React10.useRef(false);
  const send = async () => {
    if (busy.current || !token.trim()) return;
    busy.current = true;
    setWorking(true);
    setError("");
    const once2 = token.trim();
    setToken("");
    try {
      await claimToken(once2, step);
      done();
    } catch (e) {
      setError(e.message);
      setWorking(false);
    }
    busy.current = false;
  };
  return <div className="bb-box">
      <p>
        SimpleFIN is a paid service that reads your bank and gives bookbot the new lines. bookbot never sees the
        password of your bank.
      </p>
      <ol>
        <li>Open SimpleFIN and connect your bank there.</li>
        <li>Make a new setup token there, and copy it.</li>
        <li>Paste it here. Never paste it in a chat or an email.</li>
      </ol>
      <div className="bb-row">
        <a className="bb-button" href="https://beta-bridge.simplefin.org/" target="_blank" rel="noopener noreferrer">
          Open SimpleFIN
        </a>
      </div>
      <label className="bb-label">
        <span>Setup token</span>
        <input
    className="bb-field"
    type="password"
    autoComplete="off"
    spellCheck={false}
    value={token}
    onChange={(e) => setToken(e.target.value)}
  />
      </label>
      <Problem text={error} />
      <div className="bb-row bb-actions">
        <button
    type="button"
    className="bb-button bb-main"
    disabled={!token.trim()}
    aria-disabled={working}
    onClick={send}
  >
          {working ? "One moment\u2026" : "Connect"}
        </button>
        <button type="button" className="bb-button" disabled={working} onClick={done}>I gave my token already</button>
      </div>
    </div>;
}
function useMoreBelow(row) {
  const [more, setMore] = React10.useState(false);
  React10.useEffect(() => {
    const box = row.current && row.current.closest ? row.current.closest(".bb-dialog-scroll") : null;
    if (!box || typeof window === "undefined") return void 0;
    const look = () => setMore(box.scrollHeight - box.scrollTop - box.clientHeight > 8);
    look();
    box.addEventListener("scroll", look);
    window.addEventListener("resize", look);
    return () => {
      box.removeEventListener("scroll", look);
      window.removeEventListener("resize", look);
    };
  });
  return more;
}
function Accounts({ ledger, step, offer, again }) {
  const found2 = useStore().settings;
  const [rows, setRows] = React10.useState(() => offer.accounts.map(rowOf));
  const [touched, setTouched] = React10.useState(false);
  const foot = React10.useRef(null);
  const more = useMoreBelow(foot);
  const saving = useSaving({ done: (saved2) => {
    say("Your bank is connected. bookbot looks at its first lines now.", saved2.commit && step ? saved2.commit : "");
    viewDone();
    check(saved2.step || step);
  } });
  useUnsaved(touched);
  if (!rows.length) {
    const nothingNew = "It shows no account that is new. If you added one at SimpleFIN just now, ask again.";
    return <div className="bb-box">
        <p>
          {step ? `Your bank is connected. ${nothingNew}` : nothingNew}
        </p>
        <div className="bb-row bb-actions">
          <button type="button" className="bb-button" onClick={again}>Ask again</button>
        </div>
      </div>;
  }
  if (saving.stage) {
    return <LookOver saving={saving} title="This is what bookbot saves" names={rows.map((r) => r.name.trim())} />;
  }
  const m = money(ledger.ccy);
  const used = new Set(offer.choices.filter((c) => !c.empty).map((c) => c.account));
  const change3 = (ref, values) => {
    setTouched(true);
    setRows(rows.map((r) => r.ref === ref ? { ...r, ...values } : r));
  };
  const on = rows.filter((r) => r.on);
  const wrong = on.find((r) => r.amount.trim() && centsOf(r.amount) === null);
  const twice = on.find((r) => r.account && on.some((x) => x !== r && x.account === r.account));
  const problem = () => {
    if (!on.length) return "Choose at least one account.";
    if (wrong) return `The amount of ${wrong.title} is no amount.`;
    return twice ? "Two accounts go to the same place. Choose another one for one of them." : "";
  };
  const why = problem();
  const look = () => saving.look({ action: "simplefin.connect", input: connectInput(step, rows, used) });
  return <div className="bb-stack">
      <p>{`Your bank shows ${plural(rows.length, "account")}. Choose the ones for your books.`}</p>
      {rows.map((r) => <Account
    key={r.ref}
    row={r}
    m={m}
    day={offer.day}
    choices={offer.choices}
    used={used}
    found={found2}
    change={(values) => change3(r.ref, values)}
  />)}
      {why ? <p className="bb-muted" role="status">{why}</p> : null}
      <Problem text={saving.error} />
      <div className={more ? "bb-row bb-actions bb-more" : "bb-row bb-actions"} ref={foot}>
        <button
    type="button"
    className="bb-button bb-main"
    disabled={!!why}
    aria-disabled={saving.working}
    onClick={look}
  >
          Look it over
        </button>
        <span className="bb-cue" aria-hidden="true">Scroll down for more ↓</span>
      </div>
    </div>;
}
function Account({ row, m, day, choices: choices2, used, change: change3 }) {
  const owed = owes(row.kind);
  const cents = centsOf(row.amount);
  const box = <label className="bb-check">
      <input
    type="checkbox"
    checked={row.on}
    disabled={!!row.problem}
    onChange={(e) => change3({ on: e.target.checked })}
  />
      <span><BankText>{`${row.title}${row.bank ? `, ${row.bank}` : ""}`}</BankText></span>
    </label>;
  if (row.problem) {
    return <div className="bb-box">
        {box}
        <p className="bb-muted">It is in another currency than your books, so it stays out.</p>
      </div>;
  }
  if (!row.on) return <div className="bb-box">{box}</div>;
  const date = used.has(row.account) ? "" : dateName(day);
  const ask3 = `What ${owed ? "did you owe on it" : "was in it"} on ${date}?`;
  const start = `Starting balance on ${date}`;
  const given = `Starting balance from your bank (${date}): change it if needed, or leave as is`;
  return <div className="bb-box">
      {box}
      <label className="bb-label">
        <span>What do you call it?</span>
        <input
    className="bb-field"
    autoComplete="off"
    maxLength={60}
    value={row.name}
    onChange={(e) => change3({ name: e.target.value })}
  />
      </label>
      <label className="bb-label">
        <span>What is it?</span>
        <select className="bb-field" value={row.kind} onChange={(e) => change3({ kind: e.target.value, account: "" })}>
          {KINDS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      <label className="bb-label">
        <span>Where do its lines go?</span>
        <select className="bb-field" value={row.account} onChange={(e) => change3({ account: e.target.value })}>
          <option value="">A new account in your books</option>
          {choices2.map((c) => <option key={c.account} value={c.account}>{c.name}</option>)}
        </select>
      </label>
      {used.has(row.account) ? <p className="bb-muted">
          This account has lines in your books already, so it needs no starting balance.
        </p> : <React10.Fragment>
          <p>
            {cents === null ? ask3 : `On ${date} you ${owed ? "owed" : "had"} ${m.cents(cents)}. Right?`}
          </p>
          <label className="bb-label">
            <span>
              {row.given ? given : start}
            </span>
            <Amount
    sign={m.sign}
    value={row.amount}
    wrong={!!row.amount.trim() && cents === null}
    set={(amount) => change3({ amount })}
  />
          </label>
        </React10.Fragment>}
    </div>;
}

// src/kit/file-drop.tsx
import React11 from "react";
var TYPES = ["csv", "ofx", "qfx", "qbo", "qif"];
var MOST = 20 * 1024 * 1024;
var INSTEAD = "Go back to your bank and download the same days as CSV, OFX, QFX or QIF, then drop that file here.";
function whyNot(name, size) {
  const type = /\.([^.]+)$/.exec(name)?.[1].toLowerCase() || "";
  if (type === "pdf") return `This is a PDF: a picture of a statement, with no lines that bookbot can read. ${INSTEAD}`;
  if (["xls", "xlsx", "xlsm", "numbers", "ods"].includes(type)) {
    return `This is an Excel file, and bookbot does not read those. ${INSTEAD}`;
  }
  if (!TYPES.includes(type)) return `This is not a file of a bank that bookbot can read. ${INSTEAD}`;
  if (!size) return "This file is empty. Download it again.";
  return size > MOST ? "This file has more than 20 MB. Download fewer days in one file." : "";
}
var typeOf = (name) => name.split(".").pop().toLowerCase();
var openFile = ({ banks: banks2, accounts: accounts2, step = "" }) => {
  const values = { banks: banks2, accounts: accounts2, step };
  return openView("Add a bank file", AddFile, values);
};
function Drop({ take, working }) {
  const [over, setOver] = React11.useState(false);
  const chosen2 = (list3) => {
    if (list3 && list3.length && !working) take(list3[0]);
  };
  const stop = (e, is) => {
    e.preventDefault();
    setOver(is);
  };
  return <div
    className="bb-box"
    onDragOver={(e) => stop(e, true)}
    onDragLeave={(e) => stop(e, false)}
    onDrop={(e) => {
      stop(e, false);
      chosen2(e.dataTransfer && e.dataTransfer.files);
    }}
  >
      <p>{over ? "Let go to add this file." : "Drop the file here, or choose it from your computer."}</p>
      <label className="bb-label">
        <span>A CSV, OFX, QFX or QIF file of your bank</span>
        <input
    className="bb-field"
    type="file"
    accept={TYPES.map((t) => `.${t}`).join(",")}
    disabled={working}
    onChange={(e) => chosen2(e.target.files)}
  />
      </label>
      {working ? <p role="status">bookbot looks at the file…</p> : null}
    </div>;
}
function AddFile({ banks: banks2, accounts: accounts2, step }) {
  const [got, setGot] = React11.useState(null);
  const [error, setError] = React11.useState("");
  const [working, setWorking] = React11.useState(false);
  const take = async (file) => {
    setError("");
    const why = whyNot(file.name, file.size);
    if (why) {
      setError(why);
      return;
    }
    setWorking(true);
    try {
      const answer = await uploadFile(file, typeOf(file.name));
      if (answer.file.problem) setError(answer.file.problem);
      else setGot(answer);
    } catch (e) {
      setError(e.message);
    }
    setWorking(false);
  };
  if (got) return <OfWhom got={got} banks={banks2} accounts={accounts2} step={step} />;
  return <div className="bb-stack">
      <Drop take={take} working={working} />
      <Problem text={error} />
    </div>;
}
var NEW = "";
var ofKind = (bank, kind) => bank.kind === "file" && (bank.connector || kind) === kind;
var KINDS2 = [
  ["Assets:Bank:Checking", "Checking account"],
  ["Assets:Bank:Savings", "Savings account"],
  ["Liabilities:CreditCard", "Credit card"]
];
var HAVE = "have";
var kindOfFile = (presets) => {
  const card = presets.length && presets.every((p) => /(^|-)card(-|$)/.test(p));
  return card ? "Liabilities:CreditCard" : "";
};
function OfWhom({ got, banks: banks2, accounts: accounts2, step }) {
  const { file, upload_id: uploadId } = got;
  const known = banks2.filter((b) => ofKind(b, file.kind));
  const [bank, setBank] = React11.useState(known.some((b) => b.id === step) ? step : NEW);
  const [name, setName] = React11.useState("");
  const [kind, setKind] = React11.useState(kindOfFile(file.presets));
  const [account, setAccount] = React11.useState("");
  const [preset, setPreset] = React11.useState(file.presets[0] || "");
  const [key, setKey] = React11.useState(file.keys[0] || "");
  const saving = useSaving({ done: (saved2) => {
    say("This bank is in your books now. bookbot looks at its lines.");
    viewDone();
    check(saved2.step);
  } });
  useUnsaved(!!name.trim());
  if (saving.stage) {
    return <LookOver saving={saving} title="This is what bookbot saves" names={[name.trim()]} />;
  }
  const add3 = () => {
    viewDone();
    check(bank, { uploadId });
  };
  const look = () => {
    const input = {
      upload_id: uploadId,
      name: name.trim(),
      ...preset ? { preset } : {},
      ...key ? { account_key: key } : {}
    };
    const where = kind === HAVE ? { account } : { account: kind, new_account: "yes" };
    return saving.look({ action: "sources.add", input: { ...input, ...where } });
  };
  const days = file.first_day ? `, ${dateName(file.first_day)} to ${dateName(file.last_day)}` : "";
  const ready = name.trim() && kind && (kind !== HAVE || account);
  return <div className="bb-box">
      <p>{`This file has ${plural(file.lines, "line")}${days}.`}</p>
      {known.length ? <label className="bb-label">
          <span>Which bank or card is this file from?</span>
          <select className="bb-field" value={bank} onChange={(e) => setBank(e.target.value)}>
            {known.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            <option value={NEW}>A new one</option>
          </select>
        </label> : null}
      {bank !== NEW ? <div className="bb-row bb-actions">
          <button type="button" className="bb-button bb-main" onClick={add3}>Look at its lines</button>
        </div> : <React11.Fragment>
          <label className="bb-label">
            <span>The name of the bank or card</span>
            <input
    className="bb-field"
    autoComplete="off"
    maxLength={60}
    value={name}
    onChange={(e) => setName(e.target.value)}
  />
          </label>
          <label className="bb-label">
            <span>What kind of account is it?</span>
            <select className="bb-field" value={kind} onChange={(e) => setKind(e.target.value)}>
              {kind ? null : <option value="">Choose one</option>}
              {KINDS2.map(([id, words]) => <option key={id} value={id}>{words}</option>)}
              {accounts2.length ? <option value={HAVE}>An account that I already have in my books</option> : null}
            </select>
          </label>
          {kind === HAVE ? <label className="bb-label">
              <span>Which account do you already have?</span>
              <select className="bb-field" value={account} onChange={(e) => setAccount(e.target.value)}>
                <option value="">Choose one</option>
                {accounts2.map((a) => <option key={a.account} value={a.account}>{a.name}</option>)}
              </select>
            </label> : kind ? <p className="bb-muted">bookbot opens a new account for it in your books.</p> : null}
          {file.presets.length > 1 ? <label className="bb-label">
              <span>More than one kind of file looks like this. Which one is it?</span>
              <select className="bb-field" value={preset} onChange={(e) => setPreset(e.target.value)}>
                {file.presets.map((p) => <option key={p} value={p}>{p.replace(/-/g, " ")}</option>)}
              </select>
            </label> : null}
          {file.keys.length > 1 ? <label className="bb-label">
              <span>The file has more than one account. Which one?</span>
              <select className="bb-field" value={key} onChange={(e) => setKey(e.target.value)}>
                {file.keys.map((k) => <option key={k} value={k}>{k.replace("-", ", ends with ")}</option>)}
              </select>
            </label> : null}
          <Problem text={saving.error} />
        </React11.Fragment>}
      {bank !== NEW ? null : <div className="bb-row bb-actions">
          <button
    type="button"
    className="bb-button bb-main"
    disabled={!ready}
    aria-disabled={saving.working}
    onClick={look}
  >
            Look it over
          </button>
        </div>}
    </div>;
}

// src/kit/top-strip.tsx
import React12 from "react";
function ageWords(day) {
  const days = daysSince(day);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}
function bankWords(banks2) {
  if (!banks2.length) return "No bank is set up yet.";
  const failed = banks2.filter((b) => b.failed);
  if (failed.length) {
    const good = failed[0].last_refresh ? ` Its last good check: ${ageWords(failed[0].last_refresh)}.` : "";
    return `The last check of ${failed[0].name} did not work.${good}`;
  }
  const days = banks2.map((b) => b.last_refresh).filter(Boolean).sort();
  if (!days.length) return "Banks not checked yet.";
  const newest = days[days.length - 1];
  const never = banks2.find((b) => !b.last_refresh);
  const oldest = never || banks2.find((b) => b.last_refresh === days[0]);
  const late = never || dayDiff(days[0], newest) > 1;
  const other = late ? ` ${oldest.name}: ${never ? "not checked yet" : ageWords(days[0])}.` : "";
  return `Banks checked ${ageWords(newest)}.${other}`;
}
var takenBack = (last) => last.what.startsWith("Took back: ");
var undoWord = (last) => takenBack(last) ? "Put it back" : "Undo";
var nameOf = (last) => `${last.what}${last.detail ? ` (${last.detail})` : ""}`;
function said(last, done) {
  if (takenBack(last)) say("Your change is in the books again.", done.commit, "Undo");
  else say("Taken back. Your books are as they were before.", done.commit, "Put it back");
}
function LastChange({ last }) {
  const [busy, setBusy] = React12.useState(false);
  const pressed = React12.useRef(false);
  const press = async () => {
    if (!last.here) {
      openView(takenBack(last) ? "Put this back?" : "Take this back?", UndoOther, { last });
      return;
    }
    if (pressed.current) return;
    pressed.current = true;
    setBusy(true);
    try {
      said(last, await saveNow("changes.undo", { expect: last.commit }));
    } catch (e) {
      say(e.message);
    }
    pressed.current = false;
    setBusy(false);
  };
  const from = last.here || /outside these pages/.test(last.what) ? "" : ", not made on these pages";
  return <React12.Fragment>
      <span>{`Last change${from}: ${nameOf(last)}, ${ageWords(last.date)}.`}</span>
      <button type="button" className="bb-button" aria-disabled={busy} onClick={press}>{undoWord(last)}</button>
    </React12.Fragment>;
}
function UndoOther({ last }) {
  const saving = useSaving({ done: (done) => {
    said(last, done);
    viewDone();
  } });
  React12.useEffect(() => {
    saving.look({ action: "changes.undo", input: { expect: last.commit } });
  }, []);
  return <React12.Fragment>
      <p>{`This change was not made on these pages: ${nameOf(last)}, on ${dateName(last.date)}.`}</p>
      {saving.stage ? <LookOver
    saving={saving}
    title="This is what changes"
    save={undoWord(last)}
    back="Leave it"
    onBack={viewDone}
  /> : saving.error ? <Problem text={saving.error} /> : <Empty>One moment…</Empty>}
    </React12.Fragment>;
}
function Strip({ ledger, mode, banks: banks2, last }) {
  const can = canSave(useStore());
  if (mode === "none") {
    return <p className="bb-muted">These pages are open for reading. To change something, run: bookbot open</p>;
  }
  return <div className="bb-row">
      {can ? <button type="button" className="bb-button bb-main" onClick={openCash}>+ Add cash</button> : null}
      <span className="bb-grow">{banks2}</span>
      {can ? <a className="bb-button" href={dashboardUrl(ledger, "Data & Connections")}>Your banks</a> : null}
      {can ? <a className="bb-button" href={HELP}>Help</a> : null}
      {can && last ? <LastChange key={last.commit} last={last} /> : null}
    </div>;
}
var topStrip = panel({
  title: "Your books",
  load: async ({ ledger }) => {
    const mode = await session();
    if (mode === "none") return <Strip mode={mode} />;
    const [banks2, changes2] = await Promise.all([
      bankChecks().then(bankWords, (e) => e.message),
      mode === "household" ? lastChanges().catch(() => null) : null
    ]);
    const last = changes2 && changes2.can_undo ? changes2.changes[0] : null;
    return <Strip ledger={ledger} mode={mode} banks={banks2} last={last} />;
  }
});

// src/pages/data.tsx
var ASSETS = "Assets";
var LIABILITIES = "Liabilities";
var INCOME = "Income";
var EXPENSES = "Expenses";
var TAXES = "^Expenses:Taxes(:|$)";
var WAITING_FLAG = "!";
var UNCATEGORIZED = "^((Expenses|Income):Uncategorized(:.*)?|.*:Uncategorized)$";
var TOP_CATEGORIES = 8;
var taxes = new RegExp(TAXES);
var uncategorized = new RegExp(UNCATEGORIZED);
var isTax = (account) => taxes.test(account);
var isUncategorized = (account) => uncategorized.test(account);
var isFlow = (account) => account.startsWith(`${INCOME}:`) || account.startsWith(`${EXPENSES}:`);
var isSpending = (account, withTaxes) => account.startsWith(`${EXPENSES}:`) && (withTaxes || !isTax(account));
var taxWords = (withTaxes) => withTaxes ? "Taxes included" : "Taxes not counted";
var category = (account) => String(account).split(":")[1] || String(account);
var thisMonth = (ledger) => monthOf(ledger.dateLast);
var NOTHING_YET = "No transactions yet. Import your first statement to see your numbers here.";
var NO_TRANSACTIONS = "no transactions found";
async function emptyLedger(send, url) {
  const answer = await send(new URL("../../api/ledger_data", url));
  const currencies = (await answer.json()).data.options.operating_currency;
  const now = /* @__PURE__ */ new Date();
  const today2 = `${ym(now.getFullYear(), now.getMonth() + 1)}-${String(now.getDate()).padStart(2, "0")}`;
  return {
    dateFirst: today2,
    dateLast: today2,
    filterFirst: null,
    filterLast: null,
    operatingCurrencies: currencies,
    ccy: currencies[0],
    accounts: {},
    commodities: {}
  };
}
function answerForAnEmptyBook() {
  const send = globalThis.fetch;
  if (typeof send !== "function" || send.answersForAnEmptyBook) return;
  const fetchOrEmpty = async (input, init) => {
    const response = await send(input, init);
    try {
      const url = new URL(typeof input === "string" ? input : input.url || input, window.location.href);
      if (!url.pathname.endsWith("/extension/FavaDashboards/v2_ledger")) return response;
      if ((await response.clone().json()).error !== NO_TRANSACTIONS) return response;
      return Response.json({ success: true, data: { ledgerData: await emptyLedger(send, url) } });
    } catch (e) {
      return response;
    }
  };
  fetchOrEmpty.answersForAnEmptyBook = true;
  globalThis.fetch = fetchOrEmpty;
}
answerForAnEmptyBook();
var BALANCE_ACCOUNTS = `account ~ '^(${ASSETS}|${LIABILITIES}):'`;
var priceTable = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(
    ledger,
    "SELECT currency, year(date) AS y, month(date) AS m, last(amount) AS p FROM #prices GROUP BY currency, y, m"
  );
  const direct = /* @__PURE__ */ new Map();
  const inverse = /* @__PURE__ */ new Map();
  for (const r of rows) {
    const p = r.p;
    if (!p || typeof p.number !== "number" || !p.number) continue;
    const month = ym(r.y, r.m);
    const [of, into] = [r.currency, p.currency];
    if (into === ccy && of !== ccy) direct.set(`${of}|${month}`, [of, month, p.number]);
    else if (of === ccy && into !== ccy) inverse.set(`${into}|${month}`, [into, month, 1 / p.number]);
  }
  const table2 = /* @__PURE__ */ new Map();
  for (const [key, item] of [...inverse, ...direct]) table2.set(key, item);
  const out = /* @__PURE__ */ new Map();
  for (const [currency, month, price] of table2.values()) {
    if (!out.has(currency)) out.set(currency, []);
    out.get(currency).push([month, price]);
  }
  for (const list3 of out.values()) list3.sort((a, b) => a[0] < b[0] ? -1 : 1);
  return out;
});
function priceAt(prices, currency, month) {
  const list3 = prices.get(currency);
  if (!list3) return null;
  let found2 = null;
  for (const [m, p] of list3) {
    if (m > month) break;
    found2 = p;
  }
  return found2;
}
function valueAt(units, month, prices, ccy, missing = /* @__PURE__ */ new Set()) {
  let total = 0;
  for (const [currency, n] of Object.entries(units)) {
    if (Math.abs(n) < 1e-9) continue;
    if (currency === ccy) total += n;
    else {
      const price = priceAt(prices, currency, month);
      if (price == null) missing.add(currency);
      else total += n * price;
    }
  }
  return total;
}
var balanceMonths = once(async (ledger) => {
  const ccy = ledger.ccy;
  const [rows, prices] = await Promise.all([
    cachedQuery(ledger, `SELECT year, month, root(account, 1) AS root, currency, sum(number) AS n
      WHERE ${BALANCE_ACCOUNTS} GROUP BY year, month, root, currency`),
    priceTable(ledger)
  ]);
  const changes2 = /* @__PURE__ */ new Map();
  for (const r of rows) {
    const month = ym(r.year, r.month);
    if (!changes2.has(month)) changes2.set(month, []);
    changes2.get(month).push(r);
  }
  const known = [...changes2.keys()].sort();
  const out = { months: [], assets: [], liabilities: [], net: [], missing: [] };
  if (!known.length) return out;
  const units = { [ASSETS]: {}, [LIABILITIES]: {} };
  let missing = /* @__PURE__ */ new Set();
  for (const month of monthsFrom(known[0], thisMonth(ledger))) {
    for (const r of changes2.get(month) || []) {
      const side = units[r.root];
      if (side) side[r.currency] = (side[r.currency] || 0) + r.n;
    }
    missing = /* @__PURE__ */ new Set();
    const assets = valueAt(units[ASSETS], month, prices, ccy, missing);
    const liabilities = valueAt(units[LIABILITIES], month, prices, ccy, missing);
    out.months.push(month);
    out.assets.push(assets);
    out.liabilities.push(liabilities);
    out.net.push(assets + liabilities);
  }
  out.missing = [...missing].sort();
  return out;
});
var accountBalances = once(async (ledger, month = null) => {
  const ccy = ledger.ccy;
  const upto = month || thisMonth(ledger);
  const [rows, prices] = await Promise.all([
    cachedQuery(ledger, `SELECT account, currency, sum(number) AS n, max(date) AS last
      WHERE ${BALANCE_ACCOUNTS} AND date <= ${monthEnd(upto)} GROUP BY account, currency`),
    priceTable(ledger)
  ]);
  const byAccount = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!byAccount.has(r.account)) byAccount.set(r.account, { account: r.account, units: {}, last: r.last });
    const a = byAccount.get(r.account);
    a.units[r.currency] = (a.units[r.currency] || 0) + r.n;
    if (r.last > a.last) a.last = r.last;
  }
  return [...byAccount.values()].map((a) => {
    const missing = /* @__PURE__ */ new Set();
    return { ...a, value: valueAt(a.units, upto, prices, ccy, missing), missing: [...missing].sort() };
  }).sort((a, b) => a.account < b.account ? -1 : 1);
});
var cashLike = (a, ccy) => Object.entries(a.units).every(([c, n]) => c === ccy || Math.abs(n) < 1e-9);
var isTransfer = (account) => account.startsWith(`${ASSETS}:Transfers:`);
var startingBalances = once(async (ledger) => {
  const [rows, first, named] = await Promise.all([
    wholeBook(`SELECT account, close_date(account) AS closed, currency, sum(number) AS n, min(date) AS day
      WHERE ${BALANCE_ACCOUNTS} GROUP BY account, closed, currency`),
    wholeBook(`SELECT account, min(date) AS day WHERE ${BALANCE_ACCOUNTS} AND has_account('^Equity:')
      GROUP BY account`),
    wholeBook(`SELECT account, payee, count(*) AS n WHERE ${BALANCE_ACCOUNTS}
      AND (has_account('^Equity:(.*:)?Opening') OR payee = 'Cash count') GROUP BY account, payee`)
  ]);
  const starts = (r) => r.payee !== "Cash count" || r.account.startsWith(`${ASSETS}:Cash`);
  const known = new Set(named.filter(starts).map((r) => r.account));
  const equity = new Map(first.map((r) => [r.account, String(r.day)]));
  const accounts2 = /* @__PURE__ */ new Map();
  for (const r of rows) {
    const a = accounts2.get(r.account) || { account: r.account, first: String(r.day), units: {}, closed: !!r.closed };
    a.units[r.currency] = (a.units[r.currency] || 0) + r.n;
    if (String(r.day) < a.first) a.first = String(r.day);
    accounts2.set(r.account, a);
  }
  const out = { missing: [], other: [], used: new Set(accounts2.keys()) };
  for (const a of [...accounts2.values()].sort((x, y) => x.account < y.account ? -1 : 1)) {
    const empty = Object.values(a.units).every((n) => Math.abs(n) < 5e-3);
    const started = known.has(a.account) || (equity.get(a.account) || "9999") <= a.first;
    if (isTransfer(a.account) || started || a.closed && empty) continue;
    if (cashLike(a, ledger.ccy)) {
      out.missing.push({ account: a.account, first: a.first, cents: toCents(a.units[ledger.ccy] || 0) });
    } else out.other.push(a.account);
  }
  return out;
});
var flowRows = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(convert(position, ${str(ccy)}, date)) AS v
    WHERE account ~ '^(${INCOME}|${EXPENSES}):' GROUP BY year, month, account`);
  const flows = rows.map((r) => ({ month: ym(r.year, r.month), account: r.account, value: amountIn(r.v, ccy) }));
  return flows.filter((r) => Math.abs(r.value) >= 5e-3);
});
function monthTotals(rows, months, withTaxes) {
  const out = Object.fromEntries(months.map((m) => [m, { income: 0, expenses: 0, spending: 0 }]));
  for (const r of rows) {
    const t = out[r.month];
    if (!t) continue;
    if (r.account.startsWith(`${INCOME}:`)) t.income -= r.value;
    else {
      t.expenses += r.value;
      if (isSpending(r.account, withTaxes)) t.spending += r.value;
    }
  }
  return out;
}
function spendingByCategory(rows, months, withTaxes) {
  const keep2 = new Set(months);
  const sums = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!keep2.has(r.month) || !isSpending(r.account, withTaxes)) continue;
    const c = category(r.account);
    sums.set(c, (sums.get(c) || 0) + r.value);
  }
  return [...sums].map(([category2, value]) => ({ category: category2, value })).sort((a, b) => b.value - a.value);
}
var transactions = once(async (ledger, from = "", to = "") => {
  const ccy = str(ledger.ccy);
  const days = [from && `date >= ${from}`, to && `date <= ${to}`].filter(Boolean).join(" AND ");
  const rows = await cachedQuery(ledger, `SELECT id, date, flag, payee, narration, account, number, currency,
      number(convert(position, ${ccy}, date)) AS n, currency(convert(position, ${ccy}, date)) AS c,
      entry_meta('filename') AS file, entry_meta('lineno') AS line, entry_meta('import-id') AS import_id,
      entry_meta('bank-payee') AS bank_payee, entry_meta('raw-description') AS raw ${days && `WHERE ${days}`}`);
  const byId = /* @__PURE__ */ new Map();
  for (const r of rows) {
    if (!byId.has(r.id)) byId.set(r.id, { ...r, postings: [] });
    byId.get(r.id).postings.push({
      account: String(r.account),
      cents: r.c === ledger.ccy ? toCents(r.n) : null,
      number: r.number,
      currency: r.currency || ""
    });
  }
  const order2 = (a, b) => a < b ? -1 : a > b ? 1 : 0;
  const newestFirst = (a, b) => order2(b.date, a.date) || order2(b.file, a.file) || b.line - a.line;
  return [...byId.values()].map(oneTransaction).sort(newestFirst);
});
var sumOf = (postings) => postings.reduce((s, p) => s + (p.cents || 0), 0);
function oneTransaction(e) {
  const flows = e.postings.filter((p) => isFlow(p.account));
  const sides = e.postings.filter((p) => !isFlow(p.account));
  const names2 = (list3) => [...new Set(list3.map((p) => p.account))];
  const amount = flows.length ? -sumOf(flows) : sumOf(sides.filter((p) => p.cents < 0));
  const text2 = (v) => String(v ?? "");
  const from = flows.length ? sides : sides.filter((p) => p.cents < 0);
  const into = flows.length ? flows : sides.filter((p) => !(p.cents < 0));
  return {
    entry: e.id,
    date: text2(e.date),
    flag: text2(e.flag),
    payee: text2(e.payee),
    narration: text2(e.narration),
    name: text2(e.payee) || text2(e.narration) || "No name",
    file: text2(e.file),
    line: Number(e.line) || 0,
    importId: text2(e.import_id),
    bankText: e.import_id ? text2(e.bank_payee) || text2(e.payee) || text2(e.raw || e.narration) : "",
    waiting: e.flag === WAITING_FLAG || e.postings.some((p) => isUncategorized(p.account)),
    split: names2(into).length > 1,
    kind: !flows.length ? "moved" : amount < 0 ? "out" : "in",
    amount,
    postings: e.postings,
    paid: names2(from),
    categories: names2(into)
  };
}
function withPart(rows, wanted) {
  return rows.map((t) => {
    const found2 = t.postings.filter((p) => wanted(p, t));
    if (!found2.length) return null;
    return { ...t, part: found2.every((p) => isFlow(p.account)) ? -sumOf(found2) : sumOf(found2) };
  }).filter(Boolean);
}
var openPostings = (title, { from = "", to = "" }, wanted, more = {}) => {
  const load = async (ledger) => withPart(await transactions(ledger, from, to), wanted);
  return openList(title, load, more);
};
var openAccount = (account, name) => openPostings(name, {}, (p) => p.account === account, { account });
function periodOf(id) {
  const month = /^\d{4}-(0[1-9]|1[0-2])$/.test(id);
  return {
    id,
    from: month ? `${id}-01` : `${id}-01-01`,
    to: month ? monthEnd(id) : `${id}-12-31`,
    name: month ? monthName(id) : id
  };
}
var filterWords = (ledger) => {
  if (!ledger.filterFirst || !ledger.filterLast) return "";
  const [first, last] = [ledger.filterFirst, ledger.filterLast].map((day) => dateName(String(day)));
  return `Only ${first} to ${last}, as the address of this page says.`;
};
var largestExpenses = once(async (ledger, month, limit, withTaxes) => {
  const { from, to } = periodOf(month);
  const spent = (tx) => tx.postings.filter((p) => p.cents !== null && isSpending(p.account, withTaxes));
  const oldestFirst = (await transactions(ledger, from, to)).slice().reverse();
  const rows = oldestFirst.flatMap((tx) => spent(tx).map((p) => ({
    entry: tx.entry,
    date: tx.date,
    payee: tx.payee,
    narration: tx.narration,
    account: p.account,
    cents: p.cents,
    amount: p.cents / 100,
    tx
  })));
  return rows.sort((a, b) => b.cents - a.cents).slice(0, limit);
});
var waitingLines = once(async (ledger) => (await transactions(ledger)).filter((t) => t.waiting));
var waitingCount = once(async (ledger) => {
  const cond = `flag = ${str(WAITING_FLAG)} OR account ~ ${str(UNCATEGORIZED)}`;
  const rows = await cachedQuery(ledger, `SELECT DISTINCT id WHERE ${cond}`);
  return rows.length;
});
var uncategorizedTotals = once(async (ledger) => {
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT account, sum(convert(position, ${str(ccy)}, date)) AS v
    WHERE account ~ ${str(UNCATEGORIZED)} GROUP BY account`);
  return rows.map((r) => ({ account: r.account, value: amountIn(r.v, ccy) }));
});
var newestEntry = once(async (ledger) => {
  const rows = await cachedQuery(ledger, "SELECT max(date) AS d");
  return rows[0] && rows[0].d || "";
});

// src/pages/overview.tsx
function lastYear(ledger, first) {
  const now = thisMonth(ledger);
  return monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((m) => m >= first);
}
var isIncome = (p) => p.account.startsWith(`${INCOME}:`);
var cards = panel({
  title: "At a glance",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const [rows, waiting2, newest] = await Promise.all([flowRows(ledger), waitingCount(ledger), newestEntry(ledger)]);
    const warning = settings2.warning ? <p className="bb-warn" role="status">{settings2.warning}</p> : null;
    if (!newest) return <div>{warning}<Empty>{NOTHING_YET}</Empty></div>;
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const totals2 = monthTotals(rows, [...before, now], settings2.taxes);
    const average = (key) => before.length ? before.reduce((s, x) => s + totals2[x][key], 0) / before.length : null;
    const { income, expenses, spending } = totals2[now];
    const left = income - expenses;
    const [usualIn, usualOut] = [average("income"), average("spending")];
    const period = periodOf(now);
    const paidTaxes = expenses - spending;
    const age = daysSince(newest);
    const outWords = usualOut == null ? "No earlier month yet" : `${m.short(usualOut)} in a usual month`;
    const noTaxes = settings2.taxes || Math.abs(paidTaxes) < 5e-3;
    const leftWords = noTaxes ? "Came in less went out" : `After ${m.short(paidTaxes)} of taxes too`;
    return <div>
        {warning}
        <Cards>
          <Card
      label={`Came in, ${monthShort(now)}`}
      value={m.short(income)}
      color={income > 0 ? GOOD : INK}
      note={usualIn == null ? "No earlier month yet" : `${m.short(usualIn)} in a usual month`}
      onOpen={() => openPostings(
        `Came in, ${period.name}`,
        period,
        isIncome,
        { address: { from: period.from, to: period.to, side: "in" } }
      )}
    />
          <Card
      label={`Went out, ${monthShort(now)}`}
      value={m.short(spending)}
      color={NEUTRAL}
      note={`${taxWords(settings2.taxes)}. ${outWords}`}
      onOpen={() => openPostings(
        `Went out, ${period.name}`,
        period,
        (p) => isSpending(p.account, settings2.taxes),
        {
          address: { from: period.from, to: period.to, side: "out" },
          note: `${taxWords(settings2.taxes)}.`
        }
      )}
    />
          <Card
      label={left < 0 ? "Spent more than came in" : "Left over"}
      value={m.short(Math.abs(left))}
      color={signColor(left)}
      note={leftWords}
      onOpen={() => openPostings(
        `All that came in and went out, ${period.name}`,
        period,
        (p) => isFlow(p.account),
        { address: { from: period.from, to: period.to } }
      )}
    />
          <Card
      label="Waits for you"
      value={String(waiting2)}
      color={waiting2 ? ATTENTION : GOOD}
      note={waiting2 ? `${plural(waiting2, "line")} to sort` : "Nothing waits"}
      onOpen={() => openList("Waits for you", waitingLines, { sort: true })}
    />
        </Cards>
        {waiting2 ? <p className="bb-note">
            <a className="bb-button" href={dashboardUrl(ledger, "To sort")}>Sort the lines that wait</a>
          </p> : null}
        <p className="bb-note">
          {`The newest entry is of ${dateName(newest)}`}
          <span style={inColor(age > 14 ? ATTENTION : MUTED)}>
            {age <= 0 ? " (today)." : ` (${plural(age, "day")} ago${age > 14 ? ": time for a new import" : ""}).`}
          </span>
        </p>
      </div>;
  }
});
var inOut = panel({
  title: "Came in and went out, last 12 months",
  kind: "chart",
  width: "50%",
  height: "320px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("Nothing came in or went out yet.");
    const now = thisMonth(ledger);
    const first = rows.map((r) => r.month).sort()[0];
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= first);
    const t = monthTotals(rows, months, settings2.taxes);
    const out = `Went out (${taxWords(settings2.taxes).toLowerCase()})`;
    return monthChart({
      months,
      labels: months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        {
          name: "Came in",
          type: "bar",
          data: months.map((x) => t[x].income),
          itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] }
        },
        {
          name: out,
          type: "bar",
          data: months.map((x) => t[x].spending),
          itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] }
        }
      ],
      extra: {
        onClick: (e) => {
          const period = periodOf(months[e.dataIndex]);
          const came = e.seriesIndex === 0;
          openPostings(
            `${came ? "Came in" : "Went out"}, ${period.name}`,
            period,
            came ? isIncome : (p) => isSpending(p.account, settings2.taxes),
            { address: { from: period.from, to: period.to, side: came ? "in" : "out" } }
          );
        }
      }
    });
  }
});
var byCategory = panel({
  title: "Spending this month by category",
  kind: "chart",
  width: "50%",
  height: "360px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
    const before = lastYear(ledger, first);
    const by = (months) => new Map(spendingByCategory(rows, months, settings2.taxes).map((c) => [c.category, c.value]));
    const current = by([now]);
    const usual = new Map([...by(before)].map(([c, v]) => [c, v / before.length]));
    const size = (c) => Math.max(current.get(c) || 0, usual.get(c) || 0);
    const names2 = [.../* @__PURE__ */ new Set([...current.keys(), ...usual.keys()])].filter((c) => size(c) > 0.5);
    const shown2 = names2.sort((a, b) => size(b) - size(a)).slice(0, 8).reverse();
    if (!shown2.length) return emptyChart(`No spending in ${monthName(now)}.`);
    const name = (c) => settings2.name(`${EXPENSES}:${c}`);
    return {
      grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
      names: true,
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        valueFormatter: m.short,
        textStyle: { fontSize: 15 }
      },
      xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis, hideOverlap: true }, splitLine: SPLIT_LINE },
      yAxis: { type: "category", data: shown2.map(name), axisLabel: AXIS },
      series: [
        {
          name: monthName(now),
          type: "bar",
          data: shown2.map((c) => current.get(c) || 0),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] },
          barGap: "10%"
        },
        {
          name: "A usual month",
          type: "bar",
          data: shown2.map((c) => usual.get(c) || 0),
          itemStyle: { color: MUTED, borderRadius: [0, 3, 3, 0] }
        }
      ],
      onClick: (e) => {
        const c = shown2[e.dataIndex];
        const period = periodOf(now);
        openPostings(
          `${name(c)}, ${period.name}`,
          period,
          (p) => isSpending(p.account, settings2.taxes) && category(p.account) === c
        );
      }
    };
  }
});
var largest = panel({
  title: "Largest expenses this month",
  kind: "table",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 8, settings2.taxes);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return expenseTable(rows, m, settings2);
  }
});
function expenseTable(rows, m, settings2) {
  const list3 = rows.map((r) => r.tx);
  return table([
    { field: "date", headerName: "Date", minWidth: 110, valueFormatter: dateName, phone: "plain" },
    {
      field: "payee",
      headerName: "Name",
      minWidth: 120,
      valueGetter: (v, r) => r.payee || r.narration,
      phone: "name",
      bank: true
    },
    {
      field: "account",
      headerName: "Category",
      minWidth: 120,
      valueFormatter: (v) => settings2.name(v),
      phone: "plain",
      color: (r, v) => isTax(v) ? MUTED : ""
    },
    { field: "amount", headerName: "Amount", align: "right", valueFormatter: (v) => m.full(v) }
  ], rows, { open: (r) => () => openTx(list3, r.id) });
}
var choices = panel({
  title: "How these pages look",
  load: async () => <ViewChoices />
});
var overview_default = {
  name: "Overview",
  panels: [cards, inOut, byCategory, largest, choices]
};

// src/pages/money-flow.tsx
import React13 from "react";
import { EChartsPanel as EChartsPanel2 } from "fava-dashboards";
async function flowOf(ledger, period) {
  const ccy = str(ledger.ccy);
  const found2 = await cachedQuery(ledger, `SELECT account, flag, currency(convert(position, ${ccy}, date)) AS c,
      sum(number(convert(position, ${ccy}, date))) AS v, count(position) AS n
    WHERE account ~ '^(${INCOME}|${EXPENSES}):' AND date >= ${period.from} AND date <= ${period.to}
    GROUP BY account, flag, c`);
  const rows = /* @__PURE__ */ new Map();
  let [unpriced, unpricedWaits] = [0, 0];
  for (const r of found2) {
    const waiting2 = r.flag === WAITING_FLAG || isUncategorized(r.account);
    if (r.c !== ledger.ccy) {
      unpriced += r.n;
      if (waiting2) unpricedWaits += r.n;
      continue;
    }
    const key = `${waiting2} ${r.account}`;
    const row = rows.get(key) || { account: r.account, waiting: waiting2, cents: 0, count: 0 };
    rows.set(key, { ...row, cents: row.cents + (toCents(r.v) || 0), count: row.count + r.n });
  }
  return { rows: [...rows.values()], unpriced, unpricedWaits };
}
var HUB = "all";
var add = (list3) => list3.reduce((s, x) => s + x.cents, 0);
var bySize = (a, b) => b.cents - a.cents || (a.id < b.id ? -1 : 1);
function picture(rows, settings2) {
  const name = settings2.name;
  const income = [];
  const spent = [];
  const refunds = [];
  const back2 = [];
  const taxes2 = [];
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
    if (item.cents < 0) (isIn ? back2 : refunds).push({ ...item, cents: -item.cents });
    else if (isIn) income.push(item);
    else if (!settings2.taxes && isTax(r.account)) taxes2.push(item);
    else spent.push(item);
  }
  if (waitingOut < 0) refunds.push({ id: "waiting out", waiting: true, name: "Not sorted yet", cents: -waitingOut });
  if (waitingIn < 0) back2.push({ id: "waiting in", waiting: true, name: "Not sorted yet", cents: -waitingIn });
  const groups = settings2.groups.map((g) => {
    const members = spent.filter((c) => settings2.group(c.account).id === g.id).sort(bySize);
    return { id: `group ${g.id}`, name: g.name, color: groupColor(g.color), members, cents: add(members) };
  }).filter((g) => g.members.length).sort(bySize);
  const more = (id, title, members, color) => {
    if (!members.length) return [];
    return [{ id, name: title, color, members: members.sort(bySize), cents: add(members) }];
  };
  const sources2 = [
    ...income.sort(bySize).map((c) => ({ ...c, color: GOOD })),
    ...waitingIn > 0 ? [{
      id: "waiting in",
      waiting: true,
      name: "Not sorted yet: money in",
      brief: "Unsorted money in",
      cents: waitingIn,
      color: ATTENTION
    }] : [],
    ...more("refunds", "Refunds", refunds, NEUTRAL)
  ];
  const targets = [
    ...groups.map((g) => g.members.length === 1 ? { ...g.members[0], color: g.color } : g),
    ...more("taxes", "Taxes (not counted as spending)", taxes2, MUTED),
    ...waitingOut > 0 ? [{
      id: "waiting out",
      waiting: true,
      name: "Not sorted yet",
      cents: waitingOut,
      color: ATTENTION
    }] : [],
    ...more("back", "Income that went back", back2, NEUTRAL)
  ];
  const rest = add(sources2) - add(targets);
  if (rest < 0) sources2.push({ id: "beyond", name: "Beyond money in", cents: -rest, color: BAD });
  if (rest > 0) targets.push({ id: "left", name: "Left over", cents: rest, color: GOOD });
  const cameIn = add(income) + waitingIn - add(back2.filter((b) => !b.waiting));
  const paidTaxes = settings2.taxes ? 0 : add(rows.filter((r) => isTax(r.account)));
  const all = add(spent) + add(taxes2) + waitingOut - add(refunds.filter((r) => !r.waiting));
  const cards6 = {
    cameIn,
    wentOut: all - paidTaxes,
    left: cameIn - all,
    taxes: paidTaxes,
    waiting: { in: waitingIn, out: waitingOut }
  };
  const waits = rows.reduce((n, r) => n + (r.waiting ? r.count : 0), 0);
  return { cards: cards6, sources: sources2, targets, refunds, back: back2, total: add(sources2), waits };
}
function sankeyOf(shown2) {
  const nodes = [{ id: HUB, name: "All the money", cents: shown2.total, color: NEUTRAL }];
  const links = [];
  const node = (n) => nodes.push(n);
  const link = (source, target, cents) => links.push({ source, target, value: cents });
  for (const s of shown2.sources) {
    node(s);
    link(s.id, HUB, s.cents);
  }
  for (const t of shown2.targets) {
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
function sankeyChart(shown2, m, open, half = false) {
  const whole = sankeyOf(shown2);
  const targets = new Set(shown2.targets.map((t) => t.id));
  const links = half ? whole.links.filter((x) => targets.has(x.target)) : whole.links;
  const nodes = half ? whole.nodes.filter((n) => n.id === HUB || targets.has(n.id)) : whole.nodes;
  const sources2 = new Set(shown2.sources.map((s) => s.id));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const words = (id) => `${byId.get(id).name}  ${m.cents(byId.get(id).cents)}`;
  const short = (id) => {
    const amount = m.cents(byId.get(id).cents);
    const letters = [...byId.get(id).brief || byId.get(id).name];
    const room = Math.max(8, 26 - amount.length);
    const name = letters.length > room ? `${letters.slice(0, room - 1).join("").trim()}\u2026` : letters.join("");
    return `${name}  ${amount}`;
  };
  const last = shown2.targets.some((t) => t.members && t.members.length > 1) && !half ? { depth: 3 } : {};
  const ends = (n) => targets.has(n.id) && !(n.members && n.members.length > 1) ? last : {};
  const place = (n) => {
    if (n.id === HUB) return half ? { show: false } : { position: "top" };
    return sources2.has(n.id) ? { position: "left", width: 230 } : { width: half ? 190 : 230 };
  };
  const band = (x) => `${byId.get(x.source).name} \u2192 ${byId.get(x.target).name}  ${m.cents(x.value)}`;
  const tip = (text2) => {
    const el = document.createElement("span");
    el.textContent = text2;
    return el;
  };
  return {
    animation: false,
    tooltip: {
      textStyle: { fontSize: 15 },
      formatter: ({ dataType, data }) => tip(dataType === "edge" ? band(data) : words(data.name))
    },
    series: [{
      type: "sankey",
      animation: false,
      layoutIterations: 0,
      nodeAlign: "left",
      draggable: false,
      left: half ? 4 : 238,
      right: half ? 200 : 238,
      top: half ? 8 : 36,
      bottom: 12,
      nodeGap: 20,
      nodeWidth: 16,
      data: nodes.map((n) => ({
        name: n.id,
        itemStyle: { color: n.color, borderColor: SURFACE },
        label: place(n),
        ...ends(n)
      })),
      links: links.map((x) => ({ ...x, lineStyle: { color: byId.get(x.target === HUB ? x.source : x.target).color } })),
      lineStyle: { opacity: BAND, curveness: 0.5 },
      emphasis: { focus: "none", lineStyle: { color: FLOW, opacity: 1 } },
      // The names on it stay readable.
      label: {
        ...AXIS,
        color: INK,
        overflow: "truncate",
        textBorderColor: SURFACE,
        textBorderWidth: 3,
        formatter: ({ name }) => short(name).replace(/[{}|]/g, " ")
      }
    }],
    onClick: ({ dataType, data }) => {
      const id = dataType === "edge" ? data.target === HUB ? data.source : data.target : data.name;
      open(byId.get(id));
    }
  };
}
function openNode(node, period, settings2) {
  const title = `${node.name}, ${period.name}`;
  const waits = (p, t) => t.flag === WAITING_FLAG || isUncategorized(p.account);
  const side = (p, isIn) => p.account.startsWith(`${isIn ? INCOME : EXPENSES}:`);
  if (node.id === HUB || node.id === "left" || node.id === "beyond") {
    openPostings(
      title,
      period,
      (p) => side(p, true) || side(p, false),
      { note: node.id === HUB ? "" : "What came in less what went out: all the transactions of these days." }
    );
    return;
  }
  const wanted = (node.members || [node]).map((x) => x.waiting ? x.id : x.account);
  openPostings(title, period, (p, t) => {
    if (!waits(p, t)) return wanted.includes(p.account);
    return wanted.includes(side(p, true) ? "waiting in" : "waiting out") && (side(p, true) || side(p, false));
  });
}
function listOf(shown2) {
  const line = (n, level = 0) => ({ node: n, name: n.name, cents: n.cents, level });
  const side = (list3) => list3.flatMap((n) => [line(n), ...(n.members || []).map((c) => line(c, 1))]);
  return { sources: side(shown2.sources), targets: side(shown2.targets), total: shown2.total };
}
function Half({ title, rows, total, m, open }) {
  return <tbody>
      <tr><th scope="colgroup" colSpan={2}><strong>{title}</strong></th></tr>
      {rows.map(({ node, name, cents, level }, i) => <tr key={`${node.id} ${i}`}>
          <th scope="row" className={level ? "bb-inner" : void 0}>
            <button
    type="button"
    className="bb-open"
    data-opener={`flow ${node.id}`}
    onClick={() => open(node)}
  >{name}</button>
          </th>
          <td className="bb-num">{m.cents(cents)}</td>
        </tr>)}
      <tr className="bb-total"><th scope="row">Together</th><td className="bb-num">{m.cents(total)}</td></tr>
    </tbody>;
}
function FlowList({ shown: shown2, m, open }) {
  const { sources: sources2, targets, total } = listOf(shown2);
  return <div className="bb-scroll">
      <table className="bb-table">
        <thead><tr><th scope="col">What</th><th scope="col" className="bb-num">Amount</th></tr></thead>
        <Half title="Where it came from" rows={sources2} total={total} m={m} open={open} />
        <Half title="Where it went" rows={targets} total={total} m={m} open={open} />
      </table>
    </div>;
}
function Periods({ ledger, period }) {
  const months = monthsFrom(monthOf(ledger.dateFirst), monthOf(ledger.dateLast));
  const years = [...new Set(months.map((x) => x.slice(0, 4)))];
  const year = period.id.slice(0, 4);
  const button = (id, name, say2) => <button
    key={id}
    type="button"
    className="bb-button"
    aria-pressed={id === period.id}
    aria-label={say2}
    onClick={() => setAddress({ period: id })}
  >
      {name}
    </button>;
  return <div className="bb-stack">
      <div className="bb-row" role="group" aria-label="Year">
        {years.map((y) => button(y, y, `All of ${y}`))}
      </div>
      <div className="bb-row" role="group" aria-label="Month">
        {months.filter((x) => x.startsWith(year)).map((x) => button(x, monthName(x).slice(0, 3), monthName(x)))}
      </div>
    </div>;
}
function periodIn(ledger, address) {
  const [first, now] = [monthOf(ledger.dateFirst), thisMonth(ledger)];
  const id = String(address.period || "");
  const whole = /^\d{4}(-(0[1-9]|1[0-2]))?$/.test(id);
  const good = whole && id >= first.slice(0, id.length) && id <= now.slice(0, id.length);
  return periodOf(good ? id : now);
}
function Flow({ ledger, settings: settings2 }) {
  const address = useAddress();
  const [asList, setAsList] = React13.useState(false);
  const wanted = periodIn(ledger, address);
  const { value: flow2, error } = useLoaded(
    ledger,
    async (fresh) => ({ ...await flowOf(fresh, wanted), period: wanted }),
    [wanted.id]
  );
  const period = flow2 ? flow2.period : wanted;
  const m = money(ledger.ccy);
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  const shown2 = flow2 ? picture(flow2.rows, settings2) : null;
  const open = (node) => openNode(node, period, settings2);
  const filter = filterWords(ledger);
  return <div className="bb-stack">
      <Periods ledger={ledger} period={wanted} />
      {filter ? <Note>{filter}</Note> : null}
      {!shown2 ? <Empty>One moment…</Empty> : !flow2.rows.length && !flow2.unpriced ? <Empty>
            {`Nothing came in and nothing went out in ${period.name}.`}
          </Empty> : <Shown
    shown={shown2}
    flow={flow2}
    period={period}
    settings={settings2}
    m={m}
    open={open}
    asList={asList}
    setAsList={setAsList}
    ledger={ledger}
  />}
    </div>;
}
var FOUR = 1e3;
function HalfPicture({ shown: shown2, period, m, open, chart: chart3, size }) {
  return <div className="bb-stack">
      <h3>Where it came from</h3>
      <table className="bb-table">
        <thead><tr><th scope="col">What</th><th scope="col" className="bb-num">Amount</th></tr></thead>
        <tbody>
          {shown2.sources.map((s) => <tr key={s.id}>
              <th scope="row">
                <button type="button" className="bb-open" data-opener={`flow ${s.id}`} onClick={() => open(s)}>
                  {s.name}
                </button>
              </th>
              <td className="bb-num">{m.cents(s.cents)}</td>
            </tr>)}
        </tbody>
      </table>
      <h3>Where it went</h3>
      <div
    role="img"
    style={size}
    aria-label={`Where the money went, ${period.name}. "Show as a list" has the same numbers.`}
  >
        <EChartsPanel2 spec={chart3} />
      </div>
      <Note>“Show as a list” has each category too.</Note>
    </div>;
}
function Shown({ shown: shown2, flow: flow2, period, settings: settings2, m, open, asList, setAsList, ledger }) {
  const { cards: cards6, refunds, back: back2 } = shown2;
  const half = useNarrow(FOUR);
  const { nodes } = sankeyOf(shown2);
  const right = half ? shown2.targets.length : nodes.length - shown2.sources.length - 1;
  const most = Math.max(right, shown2.sources.length);
  const size = half ? { height: Math.max(320, 48 * right) } : { height: Math.max(400, 44 * most), minWidth: 900 };
  const chart3 = React13.useMemo(() => sankeyChart(shown2, m, open, half), [flow2, settings2, half]);
  const waits = shown2.waits + flow2.unpricedWaits;
  const load = async (fresh) => (await transactions(fresh, period.from, period.to)).filter((t) => t.waiting);
  const openWaiting = () => openList(`Not sorted yet, ${period.name}`, load, { sort: true });
  const noTaxes = settings2.taxes || !cards6.taxes;
  const outWords = noTaxes ? taxWords(settings2.taxes) : `Taxes not counted: ${m.cents(cards6.taxes)} more`;
  const beyond = cards6.left < 0;
  const leftWords = noTaxes ? "Came in less went out" : "After the taxes too";
  const leftNode = beyond ? { id: "beyond", name: "Beyond money in" } : { id: "left", name: "Left over" };
  const lines = `${plural(waits, "line waits", "lines wait")}. Say what ${waits === 1 ? "it is" : "these are"}`;
  const notSorted = `Not sorted yet: ${plural(shown2.waits, "line")}, together ${m.cents(0)}`;
  const unpriced = `${plural(flow2.unpriced, "posting is", "postings are")} not in the picture`;
  return <React13.Fragment>
      <Cards>
        <Card
    label="Came in"
    value={m.cents(cards6.cameIn)}
    color={GOOD}
    note={period.name}
    onOpen={() => openPostings(
      `Came in, ${period.name}`,
      period,
      (p) => p.account.startsWith(`${INCOME}:`)
    )}
  />
        <Card
    label="Went out"
    value={m.cents(cards6.wentOut)}
    color={NEUTRAL}
    note={outWords}
    onOpen={() => openPostings(
      `Went out, ${period.name}`,
      period,
      (p) => p.account.startsWith(`${EXPENSES}:`) && (settings2.taxes || !isTax(p.account))
    )}
  />
        <Card
    label={leftNode.name}
    value={m.size(cards6.left)}
    color={signColor(cards6.left)}
    note={beyond ? "More went out than came in" : leftWords}
    onOpen={() => open(leftNode)}
  />
        <Card
    label="Not sorted yet"
    value={m.cents(Math.abs(cards6.waiting.in) + Math.abs(cards6.waiting.out))}
    color={waits ? ATTENTION : GOOD}
    note={waits ? `${lines}, and the picture is right` : "All of it is sorted"}
    onOpen={openWaiting}
  />
      </Cards>
      {shown2.total ? <div className="bb-row">
          <button
    type="button"
    className="bb-button"
    aria-pressed={asList}
    onClick={() => setAsList(!asList)}
  >Show as a list</button>
        </div> : null}
      {!shown2.total ? null : asList ? <FlowList shown={shown2} m={m} open={open} /> : half ? <HalfPicture
    shown={shown2}
    period={period}
    m={m}
    open={open}
    chart={chart3}
    size={size}
  /> : <div className="bb-scroll" tabIndex={0} role="group" aria-label="The picture, in a box of its own">
          <div
    role="img"
    style={size}
    aria-label={`Where the money came from and where it went, ${period.name}. "Show as a list" has the same numbers.`}
  >
            <EChartsPanel2 spec={chart3} />
          </div>
        </div>}
      <div>
        {refunds.filter((r) => !r.waiting).map((r) => <Note key={r.id}>
            {`${r.name}: ${m.cents(r.cents)} more came back than went out.`}
          </Note>)}
        {back2.filter((r) => !r.waiting).map((r) => <Note key={r.id}>
            {`${r.name}: ${m.cents(r.cents)} more went back than came in.`}
          </Note>)}
        {shown2.waits && !cards6.waiting.in && !cards6.waiting.out ? <Note>
            {`${notSorted}, so the picture does not show ${shown2.waits === 1 ? "it" : "them"}.`}
          </Note> : null}
        {flow2.unpriced ? <Note>
            {`${unpriced}: there is no price in ${ledger.ccy} for ${flow2.unpriced === 1 ? "it" : "them"}.`}
          </Note> : null}
      </div>
    </React13.Fragment>;
}
var flow = panel({
  title: "Where the money came from, and where it went",
  load: async ({ ledger, settings: settings2 }) => {
    if (!await newestEntry(ledger)) return <Empty>{NOTHING_YET}</Empty>;
    return <Flow ledger={ledger} settings={settings2} />;
  }
});
var money_flow_default = { name: "Money flow", panels: [flow] };

// src/pages/transactions.tsx
import React14 from "react";
var plain2 = (text2) => String(text2 ?? "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
var DAY = /^\d{4}-\d{2}-\d{2}$/;
function filtered(rows, f, name = (a) => a) {
  const words = plain2(f.q).split(/\s+/).filter(Boolean);
  const cents = f.q ? parseCents(f.q) : null;
  const found2 = rows.filter((t) => {
    if (words.length) {
      const text2 = plain2([t.payee, t.narration, t.bankText, ...t.categories.map(name)].join(" "));
      const part = () => t.postings.some((p) => Math.abs(p.cents || 0) === cents);
      const amount = cents !== null && (Math.abs(t.amount) === cents || part());
      if (!amount && !words.every((w) => text2.includes(w))) return false;
    }
    if (f.category && !t.categories.includes(f.category)) return false;
    if (f.paid && !t.postings.some((p) => p.account === f.paid)) return false;
    if (f.store && plain2(t.name) !== plain2(f.store)) return false;
    if (DAY.test(f.from || "") && t.date < f.from) return false;
    if (DAY.test(f.to || "") && t.date > f.to) return false;
    if (["in", "out"].includes(f.side) && t.kind !== f.side) return false;
    if (f.show === "waiting" && !t.waiting) return false;
    if (f.show === "split" && !t.split) return false;
    return true;
  });
  if (f.order !== "largest") return found2;
  const larger = (a, b) => Math.abs(b[0].amount) - Math.abs(a[0].amount) || a[1] - b[1];
  return found2.map((t, i) => [t, i]).sort(larger).map(([t]) => t);
}
var FILTERS = ["q", "category", "paid", "store", "from", "to", "side", "show", "order"];
function Typed({ label, value, set, wide = false, ...rest }) {
  const [text2, setText] = React14.useState(value);
  const sent = React14.useRef(value);
  React14.useEffect(() => {
    if (value !== sent.current) setText(value);
    sent.current = value;
  }, [value]);
  React14.useEffect(() => {
    if (text2 === sent.current) return void 0;
    const timer = setTimeout(() => {
      sent.current = text2;
      set(text2);
    }, 300);
    return () => clearTimeout(timer);
  }, [text2]);
  return <label className={wide ? "bb-label bb-grow bb-wide" : "bb-label bb-grow"}>
      <span>{label}</span>
      <input className="bb-field" value={text2} onChange={(e) => setText(e.target.value)} {...rest} />
    </label>;
}
function Choice({ label, name, value, options }) {
  const all = value && !options.some(([v]) => v === value) ? [...options, [value, value]] : options;
  return <label className="bb-label bb-grow">
      <span>{label}</span>
      <select className="bb-field" value={value} onChange={(e) => setAddress({ [name]: e.target.value })}>
        {all.map(([v, text2]) => <option key={v} value={v}>{text2}</option>)}
      </select>
    </label>;
}
function List({ ledger, settings: settings2 }) {
  const address = useAddress();
  const { value: rows, error } = useLoaded(ledger, (fresh) => transactions(fresh));
  const stores = React14.useMemo(() => rows ? [...new Set(rows.map((t) => t.name))].sort() : [], [rows]);
  const storeList = React14.useMemo(
    () => <datalist id="bb-stores">{stores.map((s) => <option key={s} value={s} />)}</datalist>,
    [stores]
  );
  if (error) return <p role="alert">{`Something went wrong here: ${error.message || error}`}</p>;
  if (!rows) return <Empty>One moment…</Empty>;
  if (!rows.length) return <Empty>{NOTHING_YET}</Empty>;
  const f = Object.fromEntries(FILTERS.map((k) => [k, address[k] || ""]));
  const shown2 = filtered(rows, f, settings2.name);
  const m = money(ledger.ccy);
  const byName = (a, b) => a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : a[0] < b[0] ? -1 : 1;
  const accounts2 = (key) => {
    const used = [...new Set(rows.flatMap((t) => t[key]))];
    return used.map((a) => [a, settings2.name(a)]).sort(byName);
  };
  const total = (kind) => shown2.filter((t) => t.kind === kind).reduce((s, t) => s + t.amount, 0);
  const sums = `Money in: ${m.cents(total("in"))}. Money out: ${m.size(total("out"))}.`;
  const on = FILTERS.some((k) => k !== "order" && f[k]);
  const filter = filterWords(ledger);
  return <div className="bb-stack">
      <div className="bb-row" role="search">
        <Typed
    label="Search"
    value={f.q}
    type="search"
    placeholder="A name, a note or an amount"
    wide
    set={(q) => setAddress({ q }, { replace: true })}
  />
        <Typed
    label="Store"
    value={f.store}
    list="bb-stores"
    set={(store) => setAddress({ store }, { replace: true })}
  />
        {storeList}
        <Choice
    label="Category"
    name="category"
    value={f.category}
    options={[["", "All categories"], ...accounts2("categories")]}
  />
        <Choice label="Account" name="paid" value={f.paid} options={[["", "All accounts"], ...accounts2("paid")]} />
        <Typed label="From" value={f.from} type="date" set={(from) => setAddress({ from })} />
        <Typed label="To" value={f.to} type="date" set={(to) => setAddress({ to })} />
        <Choice
    label="In or out"
    name="side"
    value={f.side}
    options={[["", "In and out"], ["in", "Money in"], ["out", "Money out"]]}
  />
        <Choice
    label="Show"
    name="show"
    value={f.show}
    options={[["", "All of them"], ["waiting", "Waits for you"], ["split", "Split bills"]]}
  />
        <Choice
    label="Order"
    name="order"
    value={f.order}
    options={[["", "Newest first"], ["largest", "Largest first"]]}
  />
      </div>
      {filter ? <Note>{filter}</Note> : null}
      <div className="bb-row">
        <p role="status">
          {`${plural(shown2.length, "transaction")}. ${sums}`}
        </p>
        {on ? <button
    type="button"
    className="bb-button"
    onClick={() => setAddress(Object.fromEntries(FILTERS.map((k) => [k, ""])))}
  >
            Show all
          </button> : null}
      </div>
      {shown2.length ? <TxTable key={JSON.stringify(f)} ledger={ledger} rows={shown2} /> : <Empty>
          No transaction fits these filters.
        </Empty>}
    </div>;
}
var list = panel({
  title: "All transactions",
  load: async ({ ledger, settings: settings2 }) => <List ledger={ledger} settings={settings2} />
});
var transactions_default = { name: "Transactions", panels: [list] };

// src/pages/to-sort.tsx
import React15 from "react";
var MOST2 = 200;
var PAGE3 = 25;
var WHOLE = 1e4;
var TRANSFERS = "Assets:Transfers:";
var page = typeof window === "undefined" ? {} : window;
var kept = page.bookbotToSort ??= {
  choices: /* @__PURE__ */ new Map(),
  made: [],
  gone: 0,
  saved: /* @__PURE__ */ new Set(),
  version: 0,
  listeners: /* @__PURE__ */ new Set(),
  leaving: null
};
var subscribe4 = (listener) => {
  kept.listeners.add(listener);
  return () => kept.listeners.delete(listener);
};
var useKept = () => React15.useSyncExternalStore(subscribe4, () => kept.version);
var chosen = (c) => !c.skip && Boolean(c.category || c.settle || c.rows || c.move);
function changed() {
  kept.version += 1;
  const open = [...kept.choices.values()].some(chosen);
  if (open && !kept.leaving && page.addEventListener) {
    kept.leaving = (e) => e.preventDefault();
    page.addEventListener("beforeunload", kept.leaving);
  } else if (!open && kept.leaving) {
    page.removeEventListener("beforeunload", kept.leaving);
    kept.leaving = null;
  }
  for (const listener of [...kept.listeners]) listener();
}
function choose(lines, choice) {
  for (const e of lines) {
    if (choice) kept.choices.set(e.key, choice);
    else kept.choices.delete(e.key);
  }
  changed();
}
function keyed(items) {
  const seen = /* @__PURE__ */ new Map();
  return items.map((e) => {
    const own = JSON.stringify(e.import_id ? [e.import_id] : [e.date, e.payee, e.narration, e.account, e.amount]);
    const place = seen.get(own) || 0;
    seen.set(own, place + 1);
    return { ...e, own, place, key: `${own} ${place}` };
  });
}
function prune(lines) {
  const there = new Set(lines.map((e) => e.key));
  const lost = [...kept.choices].filter(([key]) => !there.has(key));
  if (!lost.length && !kept.saved.size) return;
  for (const [key] of lost) kept.choices.delete(key);
  kept.gone += lost.filter(([, c]) => chosen(c)).length;
  kept.saved.clear();
  changed();
}
function finish(lines) {
  const done = new Set(lines.map((e) => e.key));
  const left = /* @__PURE__ */ new Map();
  for (const [key, choice] of kept.choices) {
    if (done.has(key)) continue;
    const cut = key.lastIndexOf(" ");
    const own = key.slice(0, cut);
    const place = Number(key.slice(cut + 1));
    left.set(`${own} ${place - lines.filter((e) => e.own === own && e.place < place).length}`, choice);
  }
  kept.choices = left;
  kept.gone = 0;
  kept.saved = done;
  changed();
}
async function loadLines() {
  if (await session() === "none") return { lines: null, why: "" };
  try {
    const got = await allWaiting();
    const lines = keyed(got.items);
    prune(lines);
    return { lines, stores: got.stores, total: got.total, why: "" };
  } catch (e) {
    return { lines: null, why: e.message };
  }
}
var sizeOf = (e) => Math.abs(toCents(e.amount) || 0);
var nameIn2 = (e) => e.payee || e.narration || "No name";
function shareOf(cents, parts) {
  const exact = parts.map((p) => BigInt(cents) * BigInt(p.cents));
  const out = parts.map((p, i) => ({ category: p.category, cents: Number(exact[i] / BigInt(WHOLE)) }));
  const lost = exact.map((n, i) => [Number(n % BigInt(WHOLE)), i]).sort((a, b) => b[0] - a[0] || a[1] - b[1]);
  for (let left = cents - sumCents(out.map((p) => p.cents)), k = 0; left > 0; left -= 1, k += 1) {
    out[lost[k][1]].cents += 1;
  }
  return out.filter((p) => p.cents);
}
var totalOf = (e, choice) => choice.percent ? WHOLE : sizeOf(e);
var partsOf = (e, choice) => {
  if (choice.percent) return shareOf(sizeOf(e), splitParts(choice.rows, WHOLE));
  return splitParts(choice.rows, sizeOf(e));
};
function isReady(e, choice) {
  if (e.problem || !choice || choice.skip) return false;
  if (choice.rows) return !splitProblem(choice.rows, totalOf(e, choice));
  return choice.move ? !!choice.other : !!choice.category;
}
var otherSide = (e, other) => e.other_sides.find((s) => s.account === other) || null;
var WAYS = {
  card: [/card|payment/i, `${TRANSFERS}Card-Payments`],
  own: [/own|internal|between|bank|saving/i, `${TRANSFERS}Own-Accounts`]
};
function wayOf(e, { move, other }, transfers) {
  const side = otherSide(e, other);
  if (side && side.via) return side.via;
  const open = transfers.map((t) => t.account).filter((a) => a.startsWith(TRANSFERS));
  const [fits, fresh] = WAYS[move];
  return open.find((a) => fits.test(leaf(a))) || (move === "card" && open.length === 1 ? open[0] : fresh);
}
function editOf(e, choice, transfers) {
  const edit = {
    ...e.import_id ? { import_id: e.import_id } : { tx_id: e.tx_id },
    was: { date: e.date, amount: e.amount },
    waiting: true
  };
  const category2 = choice.move ? wayOf(e, choice, transfers) : choice.category;
  const parts = choice.rows ? partsOf(e, choice) : [{ category: category2, cents: sizeOf(e) }];
  if (parts.length > 1 || e.postings.length > 2) {
    return { ...edit, splits: parts.map((p) => ({ category: p.category, amount: centsText(p.cents) })) };
  }
  return { ...edit, category: parts[0].category, ...choice.settle ? { settle: choice.settle } : {} };
}
function batchOf(lines, choices2, found2, made, most = MOST2) {
  const ready = lines.filter((e) => isReady(e, choices2.get(e.key)));
  const known = new Set([...found2.categories, ...found2.transfers].map((c) => c.account));
  const fresh = /* @__PURE__ */ new Set();
  const edits = [];
  for (const e of ready) {
    const edit = editOf(e, choices2.get(e.key), found2.transfers);
    const wanted = edit.settle ? [] : edit.splits ? edit.splits.map((p) => p.category) : [edit.category];
    const opens = (a) => made.some((c) => c.account === a) || a.startsWith(TRANSFERS);
    const more = [...new Set(wanted)].filter((a) => !known.has(a) && !fresh.has(a) && opens(a));
    if (edits.length + 1 + fresh.size + more.length > most) break;
    more.forEach((a) => fresh.add(a));
    edits.push(edit);
  }
  const input = { ...fresh.size ? { categories: [...fresh].map((account) => ({ account })) } : {}, edits };
  return {
    input: edits.length ? input : null,
    taken: ready.slice(0, edits.length),
    fresh: [...fresh],
    rest: ready.length - edits.length
  };
}
function byStore(lines, stores) {
  const groups = /* @__PURE__ */ new Map();
  for (const e of lines) {
    const id = e.store || e.key;
    if (!groups.has(id)) groups.set(id, { id, lines: [], says: stores[e.store] || null });
    groups.get(id).lines.push(e);
  }
  const all = [...groups.values()].map((g) => ({
    ...g,
    name: nameIn2(g.lines[g.lines.length - 1]),
    cents: sumCents(g.lines.map((e) => toCents(e.amount) || 0))
  }));
  const bySize2 = (a, b) => b.lines.length - a.lines.length || Math.abs(b.cents) - Math.abs(a.cents);
  const byName = (a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0;
  return all.sort((a, b) => bySize2(a, b) || byName(a, b));
}
function choiceFor(e, account, cash) {
  if (!e.withdrawal) return { category: account };
  const spent = account.startsWith("Expenses:") ? "spent" : "";
  const settle = account === cash.account ? "wallet" : account === cash.untracked ? "untracked" : spent;
  return settle ? { category: account, settle } : { category: account, notCash: true };
}
function sureOf(groups, choices2) {
  const free = (g) => g.lines.filter((e) => !e.problem && !choices2.has(e.key));
  return groups.map((g) => ({ ...g, lines: g.says && g.says.sure ? free(g) : [] })).filter((g) => g.lines.length);
}
var sameFor = (lines, choices2) => {
  const all = lines.map((e) => choices2.get(e.key));
  return all.every((c) => c && JSON.stringify(c) === JSON.stringify(all[0])) ? all[0] : null;
};
var kindOf = (account) => {
  if (account.startsWith(`${LIABILITIES}:`)) return "card";
  return account.startsWith(`${ASSETS}:`) && !/^Assets:(Transfers:|Cash(:|$))/.test(account) ? "bank" : "";
};
function movesOf(lines, found2) {
  const own = new Set(lines.map((e) => e.account));
  const kinds = new Set([...own].map(kindOf));
  const [kind] = kinds;
  if (kinds.size !== 1 || !kind) return [];
  const others2 = found2.accounts.filter((a) => !own.has(a.account) && !found2.hidden(a.account));
  const byOrder = (a, b) => found2.order(a.account) - found2.order(b.account);
  const options = (wanted) => others2.filter((a) => a.kind === wanted).sort(byOrder);
  const pays = kind === "card" || lines.some((e) => !(toCents(e.amount) > 0));
  return [
    ...pays ? [{
      move: "card",
      text: "Payment to my card",
      options: options(kind === "card" ? "bank" : "card"),
      ask: kind === "card" ? "Which account paid it?" : "Which card did it pay?"
    }] : [],
    { move: "own", text: "Between my own accounts", options: options(kind), ask: "Which account is the other one?" }
  ];
}
function MoveBox({ lines, way, choice, m, found: found2 }) {
  const set = (other) => choose(lines, { move: way.move, other });
  const lonely = choice.other ? lines.filter((e) => !otherSide(e, choice.other)) : [];
  const side = choice.other && !lonely.length ? otherSide(lines[0], choice.other) : null;
  const name = choice.other ? found2.name(choice.other) : "";
  const what = `The other side${lines.length > 1 ? ` of ${lonely.length} of these ${lines.length} lines` : ""}`;
  const amount = lonely.length === 1 ? m.size(sizeOf(lonely[0])) : "the same amount";
  if (!way.options.length) return <p className="bb-warn">Your books have no other account for this.</p>;
  const missing = `${what} is not there: ${name} has no line of ${amount} near that day.`;
  const sideWords = () => {
    if (lines.length > 1) return `The other sides are there, on ${name}.`;
    const too = side.waiting ? " It waits too: say the same for it." : "";
    return `The other side is there: ${name}, ${dateName(side.date)}.${too}`;
  };
  return <div className="bb-pick">
      <label className="bb-label">
        <span>{way.ask}</span>
        <select className="bb-field" value={choice.other} onChange={(e) => set(e.target.value)}>
          <option value="">Choose an account</option>
          {way.options.map((a) => <option key={a.account} value={a.account}>{found2.name(a.account)}</option>)}
        </select>
      </label>
      {lonely.length ? <p className="bb-warn" role="status">
          {`${missing} The money counts as on its way until that line comes in.`}
        </p> : null}
      {side ? <p className="bb-muted">
          {sideWords()}
        </p> : null}
    </div>;
}
function Controls({ lines, says, m, label }) {
  const found2 = useStore().settings;
  useKept();
  const choice = sameFor(lines, kept.choices);
  const some = !choice && lines.some((e) => kept.choices.has(e.key));
  const set = (value) => choose(lines, value);
  const names2 = new Map(kept.made.map((c) => [c.account, c.name]));
  const nameOf2 = (account) => names2.get(account) || found2.name(account);
  const comesIn = lines.every((e) => toCents(e.amount) > 0);
  const refund = comesIn && !!choice && (choice.category || "").startsWith("Expenses:");
  const pick = {
    found: found2,
    made: kept.made,
    nameOf: nameOf2,
    income: comesIn,
    refund,
    onMade: (c) => {
      kept.made = [...kept.made, c];
    }
  };
  const hint = says && says.account && !(choice && choice.category === says.account) ? {
    account: says.account,
    name: nameOf2(says.account),
    reason: `${says.count} of ${plural(says.times, "time")}`
  } : null;
  const sizes = new Set(lines.map(sizeOf));
  const percent = sizes.size > 1;
  const [size] = sizes;
  const split = () => {
    const known = new Set([...found2.categories, ...found2.transfers].map((c) => c.account));
    const last = lastSplit(lines[0].bank_text || lines[0].payee).filter((a) => known.has(a));
    const start = last.length > 1 ? last : [choice && choice.category || "", ""];
    set({ rows: start.map((category2) => ({ category: category2, text: "", touched: false })), percent });
  };
  const ways = movesOf(lines, found2);
  const way = choice && choice.move ? ways.find((x) => x.move === choice.move) : null;
  const cash = lines.every((e) => e.withdrawal) && !(choice && (choice.notCash || choice.rows || choice.move));
  const moves = cash ? [] : ways;
  const picker = (props) => <Picker
    label="Category"
    value={choice && choice.category || ""}
    hint={hint}
    empty={some ? "Several choices" : "Choose a category"}
    {...pick}
    {...props}
  />;
  const shares = { cents: (c) => `${c / 100}%`, size: (c) => `${Math.abs(c) / 100}%` };
  let fields;
  if (choice && choice.rows) {
    const one = `${comesIn ? "Refund of" : "Split"} ${m.cents(size)}${lines.length > 1 ? ", each line" : ""}`;
    fields = <SplitEditor
      rows={choice.rows}
      setRows={(rows) => set({ ...choice, rows })}
      pick={pick}
      total={choice.percent ? WHOLE : size}
      m={choice.percent ? shares : m}
      what={choice.percent ? "Percent" : "Amount"}
      stop={() => set(null)}
      title={choice.percent ? `Split each of the ${lines.length} lines the same way` : one}
    />;
  } else if (way) fields = <MoveBox lines={lines} way={way} choice={choice} m={m} found={found2} />;
  else if (cash) {
    const { account, untracked } = found2.cash;
    const goesTo = (settle) => settle === "wallet" ? account : settle === "untracked" ? untracked : "";
    const answer = (settle) => set({ settle, category: goesTo(settle) });
    const spent = hint && hint.account.startsWith("Expenses:") ? hint : null;
    const onChange = (category2) => set({ settle: "spent", category: category2 });
    fields = <CashQuestion
      value={choice && choice.settle || ""}
      onChange={answer}
      notCash={() => set({ notCash: true })}
    >
        {picker({ label: "What was it for?", spending: true, hint: spent, onChange })}
      </CashQuestion>;
  } else {
    const notCash = lines.some((e) => e.withdrawal) ? { notCash: true } : {};
    fields = picker({ onChange: (category2) => set({ category: category2, ...notCash }) });
  }
  return <div className="bb-pick" role="group" aria-label={label}>
      {fields}
      <div className="bb-row">
        {cash || choice && choice.rows ? null : <button type="button" className="bb-button" onClick={split}>
            Split
          </button>}
        <button type="button" className="bb-button" onClick={() => set({ skip: true })}>Skip</button>
        {moves.map((x) => <button
    key={x.move}
    type="button"
    className="bb-button"
    aria-pressed={way === x}
    onClick={() => set(way === x ? null : {
      move: x.move,
      other: x.options.length === 1 ? x.options[0].account : ""
    })}
  >
            {x.text}
          </button>)}
        {choice || some ? <button type="button" className="bb-button" onClick={() => set(null)}>Clear</button> : null}
      </div>
    </div>;
}
var rowOf2 = (e) => ({
  entry: "",
  date: e.date,
  flag: e.flag,
  payee: e.payee,
  narration: e.narration,
  name: nameIn2(e),
  file: e.file,
  line: e.line,
  importId: e.import_id,
  bankText: e.bank_text,
  waiting: true,
  split: false,
  amount: toCents(e.amount) || 0,
  kind: (toCents(e.amount) || 0) < 0 ? "out" : "in",
  paid: [e.account],
  categories: e.postings.filter((p) => p.account !== e.account).map((p) => p.account),
  postings: e.postings.map((p) => ({
    account: p.account,
    cents: toCents(p.amount),
    number: p.amount,
    currency: p.currency
  }))
});
var amountIn2 = (e, m) => toCents(e.amount) === null ? `${e.amount} ${e.currency}` : m.cents(toCents(e.amount));
function Line({ lines, index, m, says, alone }) {
  const e = lines[index];
  const open = () => openTx(lines.map(rowOf2), index);
  const can = canSave(useStore());
  return <div className={alone ? "bb-stack" : "bb-line"}>
      <div className="bb-row">
        <button type="button" className="bb-open bb-grow" data-opener={`line ${e.key}`} onClick={open}>
          {dateName(e.date)}
          {alone ? null : <React15.Fragment>, <BankText>{nameIn2(e)}</BankText></React15.Fragment>}
          {e.payee && e.narration ? <React15.Fragment>, <BankText>{e.narration}</BankText></React15.Fragment> : null}
        </button>
        <span>{amountIn2(e, m)}</span>
        {isReady(e, kept.choices.get(e.key)) ? <span className="bb-pill">Ready</span> : null}
      </div>
      {e.problem ? <p className="bb-warn">
          {`This one can\u2019t be changed here. ${e.problem}`}
        </p> : can ? <Controls lines={[e]} says={says} m={m} label={`${nameIn2(e)}, ${dateName(e.date)}`} /> : null}
    </div>;
}
function More({ most, all, set }) {
  if (all <= most) return null;
  return <div className="bb-row">
      <button type="button" className="bb-button" onClick={() => set(most + PAGE3)}>Show more</button>
      <span className="bb-muted">{`${most} of ${all}`}</span>
    </div>;
}
function Group({ group, m }) {
  const [open, setOpen] = React15.useState(false);
  const [most, setMost] = React15.useState(PAGE3);
  const { lines, says, name } = group;
  const can = canSave(useStore());
  const free = lines.filter((e) => !e.problem);
  const suggest = () => {
    if (says && says.mixed) return "This store sells many kinds of things, so there is no suggestion.";
    if (!says || !says.account || can) return "";
    return `Before: ${says.name}, ${says.count} of ${plural(says.times, "time")}.`;
  };
  const suggestion = suggest();
  return <section className="bb-box bb-group" aria-label={name}>
      <div className="bb-row">
        <h3 className="bb-grow"><BankText>{name}</BankText></h3>
        <span>{`${plural(lines.length, "line")}, ${m.cents(group.cents)}`}</span>
      </div>
      {suggestion ? <p className="bb-muted">{suggestion}</p> : null}
      {lines.length === 1 ? <Line lines={lines} index={0} m={m} says={says} alone /> : <React15.Fragment>
          {can && free.length ? <Controls
    lines={free}
    says={says}
    m={m}
    label={`All ${free.length} lines of ${name}`}
  /> : null}
          <div className="bb-row">
            <button type="button" className="bb-button" aria-expanded={open} onClick={() => setOpen(!open)}>
              {open ? "Hide the lines" : `Show the ${lines.length} lines`}
            </button>
          </div>
          {open ? lines.slice(0, most).map((e, i) => <Line
    key={e.key}
    lines={lines}
    index={i}
    m={m}
    says={says}
  />) : null}
          {open ? <More most={most} all={lines.length} set={setMost} /> : null}
        </React15.Fragment>}
    </section>;
}
function Sure({ groups, nameOf: nameOf2, cash }) {
  const sure = sureOf(groups, kept.choices);
  if (!sure.length) return null;
  const count2 = sumCents(sure.map((g) => g.lines.length));
  const accept = () => {
    for (const g of sure) for (const e of g.lines) kept.choices.set(e.key, choiceFor(e, g.says.account, cash));
    changed();
  };
  const whose = sure.length === 1 ? "its lines" : "their lines";
  return <div className="bb-box">
      <p>
        {`bookbot knows ${plural(sure.length, "store")} here well: each time before, ${whose} went to one category.`}
      </p>
      <ul className="bb-list">
        {sure.slice(0, PAGE3).map((g) => <li key={g.id}>
            <BankText>{g.name}</BankText>{`: ${nameOf2(g.says.account)} (${plural(g.lines.length, "line")})`}
          </li>)}
        {sure.length > PAGE3 ? <li>{`And ${plural(sure.length - PAGE3, "more store")}.`}</li> : null}
      </ul>
      <div className="bb-row">
        <button type="button" className="bb-button" onClick={accept}>Accept these suggestions</button>
        <span className="bb-muted">{`This fills in ${plural(count2, "line")}, and saves nothing yet.`}</span>
      </div>
    </div>;
}
function Skipped({ lines, m }) {
  const [most, setMost] = React15.useState(PAGE3);
  if (!lines.length) return null;
  return <section className="bb-box" aria-label="Skipped">
      <p>{`Skipped for now: ${plural(lines.length, "line")}. They stay waiting.`}</p>
      <ul className="bb-list">
        {lines.slice(0, most).map((e) => <li key={e.key} className="bb-row">
            <span className="bb-grow">
              <BankText>{nameIn2(e)}</BankText>{`, ${dateName(e.date)}, ${amountIn2(e, m)}`}
            </span>
            <button type="button" className="bb-button" onClick={() => choose([e], null)}>Bring back</button>
          </li>)}
      </ul>
      <More most={most} all={lines.length} set={setMost} />
      <div className="bb-row">
        <button type="button" className="bb-button" onClick={() => choose(lines, null)}>Bring all of them back</button>
      </div>
    </section>;
}
function Gone() {
  useKept();
  if (!kept.gone) return null;
  const ok = () => {
    kept.gone = 0;
    changed();
  };
  const lines = `${plural(kept.gone, "line does", "lines do")} not wait any more`;
  const sorted = `somebody sorted ${kept.gone === 1 ? "it" : "them"} in the meantime`;
  return <div className="bb-warn" role="status">
      <p>
        {`${lines}: ${sorted}, so your choice there went away. Your other choices are still here.`}
      </p>
      <button type="button" className="bb-button" onClick={ok}>OK</button>
    </div>;
}
function Lines({ ledger, lines, stores }) {
  const store = useStore();
  useKept();
  const [most, setMost] = React15.useState(PAGE3);
  const m = money(ledger.ccy);
  const here = lines.filter((e) => !kept.saved.has(e.key));
  const skipped = here.filter((e) => (kept.choices.get(e.key) || {}).skip);
  const groups = byStore(here.filter((e) => !skipped.includes(e)), stores);
  const ready = here.filter((e) => isReady(e, kept.choices.get(e.key))).length;
  const can = canSave(store) && !!store.settings;
  return <div className="bb-stack">
      <Gone />
      {can ? <Sure groups={groups} nameOf={store.settings.name} cash={store.settings.cash} /> : <How />}
      {groups.slice(0, most).map((g) => <Group key={g.id} group={g} m={m} />)}
      <More most={most} all={groups.length} set={setMost} />
      <Skipped lines={skipped} m={m} />
      {can ? <div className="bb-footer" role="region" aria-label="What you chose">
          <button
    type="button"
    className="bb-button bb-main"
    disabled={!ready}
    data-opener="look over"
    onClick={() => openView("Look them over", Batch)}
  >
            {`${ready} ready \u2014 Look them over`}
          </button>
          {ready > MOST2 ? <span className="bb-muted">{`One save takes ${MOST2}. The rest stays ready.`}</span> : null}
        </div> : null}
    </div>;
}
var How = () => <Note>
    These pages are open for reading only. To sort a line here, open your books with the command bookbot open. Or ask
    Claude to go through the waiting lines with you: it asks before it changes anything.
  </Note>;
function Batch({ ledger }) {
  const found2 = useStore().settings;
  const { value: got } = useLoaded(ledger, loadLines);
  useKept();
  const sent = React15.useRef(null);
  const tries = React15.useRef(0);
  const [note, setNote] = React15.useState("");
  const [bad, setBad] = React15.useState([]);
  const saving = useSaving({
    done: (answer) => {
      const { taken: taken2, rest: rest2 } = sent.current;
      for (const e of taken2) {
        const { rows } = kept.choices.get(e.key) || {};
        if (rows) keepSplit(e.bank_text || e.payee, rows.map((r) => r.category).filter(Boolean));
      }
      finish(taken2);
      say(
        `Saved ${plural(taken2.length, "line")}.${rest2 ? ` ${rest2} more ${rest2 === 1 ? "is" : "are"} ready.` : ""}`,
        answer.commit
      );
      viewDone();
    },
    refused: (e) => {
      const lineOf = (r) => sent.current.taken[Number(r.row.replace("edit ", "")) - 1];
      setBad(e.rows.map((r) => ({ line: lineOf(r), why: r.error })).filter((r) => r.line));
      if (e.code !== "changed-since-preview") return;
      const changedNow = "Something changed in your books in the meantime, so nothing was saved yet.";
      setNote(`${changedNow} This is what is left to save.`);
      tries.current += 1;
      if (!e.preview && tries.current < 3) saved();
    }
  });
  const look = () => {
    const batch = batchOf(got.lines, kept.choices, found2, kept.made);
    sent.current = batch;
    setBad([]);
    saving.back();
    if (!batch.input) return;
    const made = kept.made.filter((c) => batch.fresh.includes(c.account));
    const alone = batch.taken.filter((e) => {
      const { move, other } = kept.choices.get(e.key);
      return move && !otherSide(e, other);
    }).length;
    const { first, said: said2 = [] } = groupStep(found2, made);
    const lonely = `${plural(alone, "payment")} between your accounts ${alone === 1 ? "has" : "have"}`;
    const onWay = alone ? [`${lonely} no other side yet: the money counts as on its way.`] : [];
    saving.look({ action: "plan.apply", input: batch.input, first, said: [...said2, ...onWay] });
  };
  React15.useEffect(() => {
    if (got && got.lines) look();
  }, [got]);
  if (got && !got.lines) {
    return <div className="bb-warn" role="alert">
        <p>{`${got.why || "Nobody answers here now."} Nothing was saved, and your choices are still here.`}</p>
        <button type="button" className="bb-button" onClick={() => session({ again: true }).then(saved)}>
          Try again
        </button>
      </div>;
  }
  if (!got || !sent.current) return <Empty>One moment…</Empty>;
  const { rest, taken, input } = sent.current;
  const leave = () => {
    choose(bad.map((r) => r.line), null);
    look();
  };
  return <React15.Fragment>
      {note ? <p className="bb-warn" role="status">{note}</p> : null}
      <Gone />
      {!input ? <Empty>Nothing is left to save.</Empty> : null}
      {rest ? <p>
          {`One save takes ${MOST2} at most. These are the first ${taken.length}, and the other ${rest} stay ready.`}
        </p> : null}
      {input && saving.stage ? <LookOver
    saving={saving}
    onBack={viewDone}
    names={taken.flatMap((e) => [e.payee, e.narration, e.bank_text])}
  /> : null}
      {input && !saving.stage && !saving.error ? <Empty>One moment…</Empty> : null}
      {input && !saving.stage && saving.error ? <div className="bb-warn" role="alert">
          <p>{bad.length ? "bookbot cannot save all of these, so it saved nothing:" : saving.error}</p>
          <ul>
            {bad.map((r) => <li key={r.line.key}>
                <BankText>{nameIn2(r.line)}</BankText>
                {`, ${dateName(r.line.date)}: ${r.why}`}
              </li>)}
          </ul>
          <div className="bb-row bb-actions">
            {bad.length ? <button type="button" className="bb-button bb-main" onClick={leave}>
                Leave these out
              </button> : <button type="button" className="bb-button bb-main" onClick={look}>
                Try again
              </button>}
            <button type="button" className="bb-button" onClick={viewDone}>Go back</button>
          </div>
        </div> : null}
    </React15.Fragment>;
}
var cards2 = panel({
  title: "Waiting for you",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const got = await loadLines();
    const rows = got.lines ? got.lines.map(rowOf2) : await waitingLines(ledger);
    const total = got.lines ? got.total : rows.length;
    const oldest = rows.map((t) => t.date).sort()[0];
    const side = (kind) => sumCents(rows.filter((t) => t.kind === kind).map((t) => Math.abs(t.amount)));
    const [out, into] = [side("out"), side("in")];
    return <Cards>
        <Card
      label="Lines to sort"
      value={String(total)}
      color={total ? ATTENTION : GOOD}
      note={total ? `${plural(total, "line")} to sort` : "Nothing waits. All lines have a category."}
    />
        <Card
      label="Oldest waiting line"
      value={oldest ? dateName(oldest) : "\u2013"}
      color={oldest ? ATTENTION : MUTED}
      note={oldest ? "The line that has waited longest" : "None"}
    />
        {out ? <Card
      label="Not sorted: money out"
      value={m.size(out)}
      color={ATTENTION}
      note="On the waiting lines"
    /> : null}
        {into ? <Card
      label="Not sorted: money in"
      value={m.size(into)}
      color={ATTENTION}
      note="On the waiting lines"
    /> : null}
      </Cards>;
  }
});
var NOTHING = "Nothing waits. A line shows up here when bookbot does not know its category.";
var list2 = panel({
  title: "The lines that wait for you",
  load: async ({ ledger }) => {
    const { lines, stores, why } = await loadLines();
    if (lines && lines.length) return <Lines ledger={ledger} lines={lines} stores={stores} />;
    if (lines) return <div><Gone /><Empty>{NOTHING}</Empty></div>;
    const rows = await waitingLines(ledger);
    const filter = filterWords(ledger);
    return <div className="bb-stack">
        {filter ? <Note>{filter}</Note> : null}
        {why ? <p className="bb-warn" role="alert">{why}</p> : null}
        {rows.length ? <TxTable ledger={ledger} rows={rows} /> : <Empty>{NOTHING}</Empty>}
        {why ? null : <How />}
      </div>;
  }
});
var to_sort_default = { name: "To sort", panels: [cards2, list2] };

// src/pages/accounts.tsx
import React16 from "react";
async function cashAndCards(ledger, settings2) {
  const all = (await accountBalances(ledger)).filter((a) => cashLike(a, ledger.ccy) && Math.abs(a.value) >= 5e-3);
  const order2 = (by) => (a, b) => settings2.order(a.account) - settings2.order(b.account) || by(a, b);
  const own = (a) => a.account.startsWith(`${ASSETS}:`) && !isTransfer(a.account);
  return {
    cash: all.filter(own).sort(order2((a, b) => b.value - a.value)),
    cards: all.filter((a) => a.account.startsWith(`${LIABILITIES}:`)).sort(order2((a, b) => a.value - b.value)),
    way: all.filter((a) => isTransfer(a.account))
  };
}
var sum = (list3) => list3.reduce((s, a) => s + a.value, 0);
function Wallet({ value, name, account }) {
  return <div className="bb-stack">
      <Cards>
        <Card
    label="Cash in your wallet"
    value={value}
    color={INK}
    note="What your books say"
    onOpen={() => openAccount(account, name)}
  />
      </Cards>
      {canSave(useStore()) ? <div className="bb-row">
          <button type="button" className="bb-button" onClick={openWallet}>Fix</button>
          <span className="bb-muted">Count your cash, and say how much you have now.</span>
        </div> : null}
    </div>;
}
var wallet = panel({
  title: "Your wallet",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => {
    const { account } = settings2.cash;
    const found2 = (await accountBalances(ledger)).find((a) => a.account === account);
    return <Wallet
      value={money(ledger.ccy).full(found2 ? found2.units[ledger.ccy] || 0 : 0)}
      account={account}
      name={settings2.name(account)}
    />;
  }
});
function StartBalance({ ledger, row }) {
  const found2 = useStore().settings;
  const [amount, setAmount] = React16.useState("");
  const saving = useSaving({ done: (saved2) => {
    say("Saved.", saved2.commit);
    viewDone();
  } });
  useUnsaved(!!amount);
  if (saving.stage) return <LookOver saving={saving} />;
  const card = row.account.startsWith(`${LIABILITIES}:`);
  const purse = !!found2 && row.account === found2.cash.account;
  const name = found2 ? found2.name(row.account) : "it";
  const cents = parseCents(amount);
  const opening = Object.keys(ledger.accounts || {}).find((a) => /^Equity:(.*:)?Opening/.test(a));
  const equity = opening || "Equity:Opening-Balances";
  const look = () => {
    const start = (card ? -cents : cents) - row.cents;
    return saving.look({ action: "tx.add", input: {
      date: row.first,
      payee: "Starting balance",
      narration: "What was there at the start",
      postings: [
        { account: row.account, amount: centsText(start) },
        { account: equity, amount: centsText(-start) }
      ]
    } });
  };
  const bankAsk = card ? "How much do you owe on it now?" : "How much is in it now?";
  const count2 = "Count your cash today. If you spent cash that is not in your books yet, add that first.";
  const take = "Take the number that your bank shows today, with all of its lines in your books.";
  const had = `bookbot works out what ${name} had on ${dateName(row.first)}, the first day in your books.`;
  return <div className="bb-box">
      <label className="bb-label">
        <span>
          {purse ? "How much cash is in your wallet now?" : bankAsk}
        </span>
        <Amount
    sign={money(ledger.ccy).sign}
    example="1,250.00"
    value={amount}
    wrong={!!amount && cents === null}
    set={setAmount}
  />
      </label>
      <p className="bb-muted">
        {`${purse ? count2 : take} ${had}`}
      </p>
      <Problem text={saving.error} />
      <div className="bb-row bb-actions">
        <button
    type="button"
    className="bb-button bb-main"
    disabled={cents === null}
    aria-disabled={saving.working}
    onClick={look}
  >
          Look it over
        </button>
      </div>
    </div>;
}
function AddStarts({ missing }) {
  const store = useStore();
  const name = store.settings ? store.settings.name : String;
  const open = (row) => () => openView(`Starting balance: ${name(row.account)}`, StartBalance, { row });
  const lack = `${plural(missing.length, "account has", "accounts have")} no starting balance yet.`;
  return <div className="bb-stack">
      <p><strong>Add your starting balances</strong></p>
      <p>
        {`Your net worth shows here when your books know what was in each account at the start. ${lack}`}
      </p>
      <ul className="bb-list">
        {missing.map((row) => <li key={row.account} className="bb-row">
            <span className="bb-grow">{name(row.account)}</span>
            {canSave(store) ? <button
    type="button"
    className="bb-button"
    data-opener={`start ${row.account}`}
    onClick={open(row)}
    aria-label={`Add the starting balance of ${name(row.account)}`}
  >
                Add
              </button> : null}
          </li>)}
      </ul>
    </div>;
}
async function netWorthGuard({ ledger, settings: settings2 }) {
  const { missing, other, used } = await startingBalances(ledger);
  if (missing.length) return { over: <AddStarts missing={missing} />, under: null };
  const list3 = (accounts2) => accounts2.map(settings2.name).join(", ");
  const quiet = settings2.accounts.map((a) => a.account).filter((a) => !used.has(a));
  const said2 = [
    quiet.length ? `Nothing is booked yet on: ${list3(quiet)}.` : "",
    other.length ? `These have no starting balance: ${list3(other)}.` : ""
  ].filter(Boolean);
  return { over: null, under: said2.join(" ") || null };
}
var worth = unless(panel({
  title: "Net worth",
  width: "50%",
  load: async ({ ledger }) => {
    const { net, assets, liabilities } = await balanceMonths(ledger);
    if (!net.length) return <Empty>No balances yet.</Empty>;
    const m = money(ledger.ccy);
    const last = (rows) => rows[rows.length - 1];
    return <Cards>
        <Card
      label="Net worth"
      value={m.short(last(net))}
      color={INK}
      note={`You own ${m.short(last(assets))} and owe ${m.short(-last(liabilities))}`}
    />
      </Cards>;
  }
}), netWorthGuard);
var totals = panel({
  title: "Cash and cards today",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const { cash, cards: cards6, way } = await cashAndCards(ledger, settings2);
    const filter = filterWords(ledger);
    return <div>
        <Cards>
          <Card
      label="Bank accounts and cash"
      value={m.short(sum(cash))}
      color={GOOD}
      note={`${plural(cash.length, "account")} in ${ledger.ccy}`}
    />
          <Card
      label="Owed on cards and loans"
      value={m.short(-sum(cards6))}
      color={cards6.length ? BAD : MUTED}
      note={plural(cards6.length, "account")}
    />
          {way.length ? <Card
      label="On its way"
      value={m.short(Math.abs(sum(way)))}
      color={NEUTRAL}
      note="Between two of your accounts: one side is not in your books yet"
    /> : null}
        </Cards>
        {filter ? <Note>{filter}</Note> : null}
      </div>;
  }
});
function accountTable(ledger, settings2, all, sign, header, none) {
  const m = money(ledger.ccy);
  const list3 = all.filter((a) => !settings2.hidden(a.account));
  if (!list3.length) return emptyTable(all.length ? "You chose to hide these accounts. The totals count them." : none);
  const old = (day) => !!day && dayDiff(day, ledger.dateLast) > 45;
  return table(
    [
      { field: "account", headerName: "Account", minWidth: 160, valueFormatter: (v) => settings2.name(v) },
      { field: "value", headerName: header, align: "right", valueFormatter: (v) => m.full(sign * v) },
      {
        field: "last",
        headerName: "Last entry",
        minWidth: 120,
        valueFormatter: (v) => v ? `${dateName(v)}${old(v) ? " (old)" : ""}` : "",
        color: (r) => old(r.last) ? ATTENTION : ""
      }
    ],
    list3.map((a) => ({ account: a.account, value: a.value, last: a.last })),
    { open: (r) => () => openAccount(r.account, settings2.name(r.account)) }
  );
}
async function startsNote({ ledger, settings: settings2 }) {
  const { missing } = await startingBalances(ledger);
  if (!missing.length) return { over: null, under: null };
  const names2 = missing.map((r) => settings2.name(r.account)).join(", ");
  const under = `No starting balance yet: ${names2}. The numbers here say only what came and went there.`;
  return { over: null, under };
}
var cashTable = unless(panel({
  title: "Bank accounts and cash",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => accountTable(
    ledger,
    settings2,
    (await cashAndCards(ledger, settings2)).cash,
    1,
    "Balance",
    `No ${ledger.ccy} account with a balance yet.`
  )
}), startsNote);
var cardTable = unless(panel({
  title: "Cards and loans",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => accountTable(
    ledger,
    settings2,
    (await cashAndCards(ledger, settings2)).cards,
    -1,
    "Owed",
    "Nothing owed."
  )
}), startsNote);
var trend = unless(panel({
  title: "Bank, cash and what you owe, last 12 months",
  kind: "chart",
  height: "340px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const { cash, cards: owed } = await cashAndCards(ledger, settings2);
    if (!cash.length && !owed.length) return emptyChart("No cash or card balances yet.");
    const cashSet = new Set(cash.map((a) => a.account));
    const cardSet = new Set(owed.map((a) => a.account));
    const rows = await cachedQuery(ledger, `SELECT year, month, account, sum(number) AS n
      WHERE account ~ '^(${ASSETS}|${LIABILITIES}):' AND currency = ${str(ledger.ccy)} GROUP BY year, month, account`);
    const first = rows.map((r) => ym(r.year, r.month)).sort()[0] || now;
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= first);
    const changes2 = /* @__PURE__ */ new Map();
    for (const r of rows) {
      const side = cashSet.has(r.account) ? "cash" : cardSet.has(r.account) ? "owed" : null;
      if (!side) continue;
      const key = ym(r.year, r.month) < months[0] ? "start" : ym(r.year, r.month);
      if (!changes2.has(key)) changes2.set(key, { cash: 0, owed: 0 });
      changes2.get(key)[side] += r.n;
    }
    const running = { ...changes2.get("start") || { cash: 0, owed: 0 } };
    const series = { cash: [], owed: [] };
    for (const month of months) {
      const c = changes2.get(month);
      if (c) {
        running.cash += c.cash;
        running.owed += c.owed;
      }
      series.cash.push(running.cash);
      series.owed.push(-running.owed);
    }
    return monthChart({
      months,
      labels: months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        {
          name: "Bank & cash",
          type: "line",
          smooth: true,
          symbol: "none",
          data: series.cash,
          lineStyle: { width: 3, color: GOOD },
          itemStyle: { color: GOOD },
          areaStyle: { color: GOOD, opacity: 0.08 }
        },
        {
          name: "Owed",
          type: "line",
          smooth: true,
          symbol: "none",
          data: series.owed,
          lineStyle: { width: 3, color: BAD },
          itemStyle: { color: BAD }
        }
      ],
      extra: { color: [GOOD, BAD, NEUTRAL] }
    });
  }
}), startsNote);
var accounts_default = {
  name: "Accounts",
  panels: [totals, wallet, worth, cashTable, cardTable, trend]
};

// src/pages/more-charts.tsx
import React17 from "react";

// src/pages/income-and-expenses.tsx
function recentMonths(ledger, rows, count2) {
  const now = thisMonth(ledger);
  const first = rows.length ? rows.map((r) => r.month).sort()[0] : now;
  return monthsFrom(addMonths(now, -(count2 - 1)), now).filter((x) => x >= first);
}
var cards3 = panel({
  title: "The last 12 months",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12);
    const t = monthTotals(rows, months, settings2.taxes);
    const sum3 = (key) => months.reduce((s, x) => s + t[x][key], 0);
    const income = sum3("income");
    const saved2 = income - sum3("expenses");
    const [start, end2] = [months[0], months[months.length - 1]];
    const span2 = months.length ? `${monthShort(start)} to ${monthShort(end2)}` : "No months yet";
    return <Cards>
        <Card label="Income" value={m.short(income)} color={GOOD} note={span2} />
        <Card label="Expenses" value={m.short(sum3("spending"))} color={BAD} note={taxWords(settings2.taxes)} />
        <Card
      label="Saved"
      value={m.short(saved2)}
      color={signColor(saved2)}
      note={`${plural(months.length, "month")}, after taxes`}
    />
        <Card
      label="Savings rate"
      value={income > 0 ? pct(saved2 / income) : "\u2013"}
      color={income > 0 ? signColor(saved2) : MUTED}
      note="Saved as a share of income, after taxes"
    />
      </Cards>;
  }
});
var chart = panel({
  title: "Income, expenses and savings rate by month",
  kind: "chart",
  height: "400px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    if (!rows.length) return emptyChart("No income or expenses yet.");
    const months = recentMonths(ledger, rows, 24);
    const t = monthTotals(rows, months, settings2.taxes);
    const rateOf = ({ income, expenses }) => Math.round(1e3 * (income - expenses) / income) / 10;
    const rate = months.map((x) => t[x].income > 0 ? rateOf(t[x]) : null);
    return {
      grid: { left: 8, right: 8, top: 12, bottom: 8, containLabel: true },
      names: true,
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, textStyle: { fontSize: 15 } },
      xAxis: { type: "category", data: months.map(monthShort), axisLabel: AXIS },
      yAxis: [
        { type: "value", axisLabel: { ...AXIS, formatter: m.axis }, splitLine: SPLIT_LINE },
        { type: "value", axisLabel: { ...AXIS, formatter: "{value}%" }, splitLine: { show: false } }
      ],
      series: [
        {
          name: "Income",
          type: "bar",
          data: months.map((x) => t[x].income),
          itemStyle: { color: GOOD, borderRadius: [3, 3, 0, 0] },
          tooltip: { valueFormatter: m.short }
        },
        {
          name: `Expenses (${taxWords(settings2.taxes).toLowerCase()})`,
          type: "bar",
          data: months.map((x) => t[x].spending),
          itemStyle: { color: BAD, borderRadius: [3, 3, 0, 0] },
          tooltip: { valueFormatter: m.short }
        },
        {
          name: "Savings rate",
          type: "line",
          yAxisIndex: 1,
          data: rate,
          smooth: 0.2,
          symbol: "circle",
          symbolSize: 5,
          connectNulls: true,
          lineStyle: { width: 2, color: NEUTRAL },
          itemStyle: { color: NEUTRAL },
          tooltip: { valueFormatter: (v) => v == null ? "\u2013" : `${v}%` }
        }
      ]
    };
  }
});
var sources = panel({
  title: "Income by source, last 12 months",
  kind: "chart",
  width: "50%",
  height: "440px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = new Set(recentMonths(ledger, rows, 12));
    const sums = /* @__PURE__ */ new Map();
    for (const r of rows) {
      if (!months.has(r.month) || !r.account.startsWith(`${INCOME}:`)) continue;
      sums.set(r.account, (sums.get(r.account) || 0) - r.value);
    }
    const all = [...sums].map(([account, value]) => ({ account, value })).filter((x) => x.value > 0.5);
    const list3 = all.sort((a, b) => b.value - a.value);
    if (!list3.length) return emptyChart("No income in the last 12 months.");
    const top = list3.slice(0, 7);
    const rest = list3.slice(7).reduce((s, x) => s + x.value, 0);
    const data = [
      ...top.map((x, i) => ({
        name: settings2.name(x.account),
        value: x.value,
        itemStyle: { color: PALETTE[i % PALETTE.length] }
      })),
      ...rest > 0 ? [{ name: "Other", value: rest, itemStyle: { color: MUTED } }] : []
    ];
    return {
      tooltip: { trigger: "item", valueFormatter: m.short, textStyle: { fontSize: 15 } },
      names: true,
      series: [{ type: "pie", radius: ["50%", "85%"], center: ["50%", "50%"], label: { show: false }, data }]
    };
  }
});
var byMonth = panel({
  title: "Month by month",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const months = recentMonths(ledger, rows, 12).reverse();
    if (!rows.length || !months.length) return emptyTable("No income or expenses yet.");
    const t = monthTotals(rows, months, settings2.taxes);
    const color = (r, v) => signColor(v);
    return table([
      { field: "month", headerName: "Month", valueFormatter: (v) => monthName(v) },
      { field: "income", headerName: "Income", align: "right", valueFormatter: (v) => m.short(v) },
      {
        field: "spending",
        headerName: `Expenses (${taxWords(settings2.taxes).toLowerCase()})`,
        align: "right",
        valueFormatter: (v) => m.short(v)
      },
      {
        field: "saved",
        headerName: "Saved after taxes",
        align: "right",
        valueFormatter: (v) => m.short(v),
        color,
        phone: "amount"
      },
      { field: "rate", headerName: "Rate", align: "right", valueFormatter: (v) => v == null ? "\u2013" : pct(v), color }
    ], months.map((x) => {
      const { income, expenses, spending } = t[x];
      const saved2 = income - expenses;
      return { month: x, income, spending, saved: saved2, rate: income > 0 ? saved2 / income : null };
    }));
  }
});
var income_and_expenses_default = [cards3, chart, sources, byMonth];

// src/pages/net-worth.tsx
var cards4 = panel({
  title: "Net worth today",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    const n = nw.months.length;
    const last = (list3) => n ? list3[n - 1] : 0;
    const back2 = n > 12 ? n - 13 : 0;
    const change3 = last(nw.net) - (nw.net[back2] ?? 0);
    const first = n ? monthName(nw.months[0]) : "";
    const since = n > 12 ? "in 12 months" : n > 1 ? `since ${first}` : n ? `First month: ${first}` : "No balances yet";
    const missing = `Not counted: ${nw.missing.join(", ")}.`;
    return <div>
        <Cards>
          <Card
      label="Net worth"
      value={m.short(last(nw.net))}
      color={INK}
      note={`What you own less what you owe, ${n ? monthName(nw.months[n - 1]) : "today"}`}
    />
          <Card
      label="What you own"
      value={m.short(last(nw.assets))}
      color={GOOD}
      note="Cash, investments, things you own"
    />
          <Card label="What you owe" value={m.short(-last(nw.liabilities))} color={BAD} note="Cards and loans" />
          <Card label="Change" value={m.signed(change3)} color={signColor(change3)} note={since} />
        </Cards>
        {nw.missing.length ? <Note>
            {`${missing} These have no price in ${ledger.ccy} (add a price entry to count them).`}
          </Note> : null}
      </div>;
  }
});
var chart2 = panel({
  title: "What you own, what you owe and net worth by month",
  kind: "chart",
  height: "400px",
  load: async ({ ledger }) => {
    const m = money(ledger.ccy);
    const nw = await balanceMonths(ledger);
    if (!nw.months.length) return emptyChart("No balances yet.");
    return monthChart({
      months: nw.months,
      labels: nw.months.map(monthShort),
      axis: m.axis,
      tooltip: m.short,
      series: [
        { name: "What you own", type: "bar", stack: "balance", data: nw.assets, itemStyle: { color: GOOD } },
        { name: "What you owe", type: "bar", stack: "balance", data: nw.liabilities, itemStyle: { color: BAD } },
        {
          name: "Net worth",
          type: "line",
          data: nw.net,
          smooth: true,
          symbol: "circle",
          symbolSize: 5,
          lineStyle: { width: 3, color: NEUTRAL },
          itemStyle: { color: NEUTRAL }
        }
      ]
    });
  }
});
var accounts = panel({
  title: "Accounts now and 12 months ago",
  kind: "table",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const then = addMonths(now, -12);
    const [a, b] = await Promise.all([accountBalances(ledger), accountBalances(ledger, then)]);
    const before = new Map(b.map((x) => [x.account, x.value]));
    const rows = a.map((x) => ({
      account: x.account,
      now: x.value,
      then: before.get(x.account) ?? null,
      missing: x.missing.join(", ")
    })).filter((r) => Math.abs(r.now) >= 5e-3 || Math.abs(r.then || 0) >= 5e-3 || r.missing);
    for (const x of b) {
      const gone = !a.some((y) => y.account === x.account) && Math.abs(x.value) >= 5e-3;
      if (gone) rows.push({ account: x.account, now: 0, then: x.value, missing: "" });
    }
    if (!rows.length) return emptyTable("No accounts with a balance yet.");
    rows.sort((x, y) => Math.abs(y.now) - Math.abs(x.now));
    const signed = (v) => Math.abs(v) < 5e-3 ? "\u2013" : m.full(v);
    const known = rows.some((r) => r.then !== null);
    const some = rows.some((r) => r.missing);
    return table([
      { field: "account", headerName: "Account", minWidth: 200, valueFormatter: (v) => settings2.name(v) },
      { field: "now", headerName: monthName(now), align: "right", valueFormatter: signed, phone: "amount" },
      {
        field: "then",
        headerName: monthName(then),
        align: "right",
        valueFormatter: (v) => v === null ? "No entries yet" : signed(v),
        color: (r, v) => v === null ? MUTED : ""
      },
      ...known ? [{
        field: "change",
        headerName: "Change",
        align: "right",
        valueGetter: (v, r) => r.then === null ? null : r.now - r.then,
        valueFormatter: (v) => v === null ? "New since then" : Math.abs(v) < 5e-3 ? "\u2013" : m.signed(v),
        color: (r, v) => signColor(v)
      }] : [],
      ...some ? [{
        field: "missing",
        headerName: "Not counted",
        valueFormatter: (v) => v || "",
        color: () => MUTED
      }] : []
    ], rows, { open: (r) => () => openAccount(r.account, settings2.name(r.account)) });
  }
});
var net_worth_default = [cards4, chart2, accounts];

// src/pages/spending.tsx
var firstMonth = (rows, now) => rows.length ? rows.map((r) => r.month).sort()[0] : now;
var cards5 = panel({
  title: "Spending at a glance",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const [rows, newest] = await Promise.all([flowRows(ledger), newestEntry(ledger)]);
    if (!newest) return <Empty>{NOTHING_YET}</Empty>;
    const now = thisMonth(ledger);
    const first = firstMonth(rows, now);
    const before = monthsFrom(addMonths(now, -12), addMonths(now, -1)).filter((x) => x >= first);
    const year = now.slice(0, 4);
    const ytd = monthsFrom(`${year}-01`, now).filter((x) => x >= first);
    const lastYtd = monthsFrom(`${Number(year) - 1}-01`, addMonths(now, -12)).filter((x) => x >= first);
    const t = monthTotals(rows, [.../* @__PURE__ */ new Set([...before, ...ytd, ...lastYtd, now])], settings2.taxes);
    const sum3 = (months) => months.reduce((s, x) => s + t[x].spending, 0);
    const avg = before.length ? sum3(before) / before.length : null;
    const diff = lastYtd.length ? sum3(ytd) - sum3(lastYtd) : null;
    const words = taxWords(settings2.taxes);
    const same2 = `Same months of ${Number(year) - 1}: ${m.short(sum3(lastYtd))}. ${words}`;
    return <Cards>
        <Card label={`Spent in ${monthShort(now)}`} value={m.short(t[now].spending)} color={NEUTRAL} note={words} />
        <Card
      label="Monthly average"
      value={avg == null ? "\u2013" : m.short(avg)}
      color={NEUTRAL}
      note={avg == null ? "No earlier month yet" : `The ${before.length} months before ${monthShort(now)}. ${words}`}
    />
        <Card
      label={`${year} so far`}
      value={m.short(sum3(ytd))}
      color={NEUTRAL}
      note={`Jan to ${monthShort(now)}. ${words}`}
    />
        <Card
      label="Against last year"
      value={diff == null ? "\u2013" : m.signed(diff)}
      color={signColor(diff, { goodWhen: "down" })}
      note={diff == null ? "No data for last year" : same2}
    />
      </Cards>;
  }
});
var byMonth2 = panel({
  title: "Spending by category, last 12 months",
  kind: "chart",
  height: "420px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const months = monthsFrom(addMonths(now, -11), now).filter((x) => x >= firstMonth(rows, now));
    const cats = spendingByCategory(rows, months, settings2.taxes).filter((c) => c.value > 0);
    if (!cats.length) return emptyChart("No spending yet.");
    const top = cats.slice(0, TOP_CATEGORIES).map((c) => c.category);
    const names2 = cats.length > top.length ? [...top, "Other"] : top;
    const series = names2.map((name, i) => ({
      name: name === "Other" ? name : settings2.name(`${EXPENSES}:${name}`),
      type: "bar",
      stack: "spending",
      emphasis: { focus: "series" },
      itemStyle: { color: name === "Other" ? MUTED : PALETTE[i % PALETTE.length] },
      data: months.map((month) => {
        const c = spendingByCategory(rows, [month], settings2.taxes);
        const mine = c.filter((x) => name === "Other" ? !top.includes(x.category) : x.category === name);
        return mine.reduce((s, x) => s + x.value, 0);
      })
    }));
    return monthChart({ months, labels: months.map(monthShort), axis: m.axis, tooltip: m.short, series });
  }
});
var yearVsYear = panel({
  title: "Top categories: this year against last year",
  kind: "chart",
  width: "50%",
  height: "560px",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const rows = await flowRows(ledger);
    const now = thisMonth(ledger);
    const year = Number(now.slice(0, 4));
    const ytd = monthsFrom(`${year}-01`, now);
    const lastYtd = monthsFrom(`${year - 1}-01`, addMonths(now, -12));
    const thisYear = spendingByCategory(rows, ytd, settings2.taxes).filter((c) => c.value > 0);
    if (!thisYear.length) return emptyChart(`No spending in ${year} yet.`);
    const last = new Map(spendingByCategory(rows, lastYtd, settings2.taxes).map((c) => [c.category, c.value]));
    const shown2 = thisYear.slice(0, TOP_CATEGORIES).reverse();
    const names2 = shown2.map((c) => settings2.name(`${EXPENSES}:${c.category}`));
    const span2 = now.endsWith("-12") ? "" : ` (Jan to ${monthShort(now).slice(0, 3)})`;
    return {
      grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
      names: true,
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        valueFormatter: m.short,
        textStyle: { fontSize: 15 }
      },
      xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis, hideOverlap: true }, splitLine: SPLIT_LINE },
      yAxis: { type: "category", data: names2, axisLabel: AXIS },
      series: [
        {
          name: `${year}${span2}`,
          type: "bar",
          data: shown2.map((c) => c.value),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] }
        },
        {
          name: `${year - 1}${span2}`,
          type: "bar",
          data: shown2.map((c) => last.get(c.category) || 0),
          itemStyle: { color: MUTED, borderRadius: [0, 3, 3, 0] }
        }
      ]
    };
  }
});
var largest2 = panel({
  title: "The largest expenses of the month",
  kind: "table",
  width: "50%",
  load: async ({ ledger, settings: settings2 }) => {
    const m = money(ledger.ccy);
    const now = thisMonth(ledger);
    const rows = await largestExpenses(ledger, now, 12, settings2.taxes);
    if (!rows.length) return emptyTable(`No spending in ${monthName(now)}.`);
    return expenseTable(rows, m, settings2);
  }
});
var spending_default = [cards5, byMonth2, yearVsYear, largest2];

// src/pages/more-charts.tsx
var [worth2, byMonth3, ...others] = net_worth_default;
var PARTS = [
  {
    id: MOVED["net-worth"],
    name: "Net worth",
    panels: [unless(worth2, netWorthGuard), unless(byMonth3, netWorthGuard), ...others]
  },
  { id: MOVED.spending, name: "Spending", panels: spending_default },
  { id: MOVED["income-and-expenses"], name: "Income and expenses", panels: income_and_expenses_default }
];
var startOf = (part) => [...document.querySelectorAll("h3.title")].find((h) => h.textContent === part.panels[0].title);
function Chooser() {
  const { chart: chart3 = "" } = useAddress();
  const part = PARTS.find((p) => p.id === chart3);
  React17.useEffect(() => {
    if (!part) return void 0;
    const go2 = () => {
      const start = startOf(part);
      if (start) start.scrollIntoView({ block: "start" });
    };
    const timers = [0, 300, 900, 1800].map((ms) => setTimeout(go2, ms));
    const stop = () => timers.forEach(clearTimeout);
    const signs = ["wheel", "touchstart", "keydown", "mousedown"];
    signs.forEach((name) => window.addEventListener(name, stop, { once: true }));
    return () => {
      stop();
      signs.forEach((name) => window.removeEventListener(name, stop));
    };
  }, [chart3]);
  const go = (id) => {
    if (id === chart3) startOf(part)?.scrollIntoView({ block: "start" });
    else setAddress({ chart: id });
  };
  return <div className="bb-row" role="group" aria-label="Jump to the charts of">
      <span>All the charts are on this page, one below the other. Jump to:</span>
      {PARTS.map((p) => <button key={p.id} type="button" className="bb-button bb-jump" onClick={() => go(p.id)}>
          {p.name}
        </button>)}
    </div>;
}
var chooser = panel({ title: "Find a chart", load: async () => <Chooser /> });
var more_charts_default = { name: "More charts", panels: [chooser, ...PARTS.flatMap((p) => p.panels)] };

// src/pages/connections.tsx
import React18 from "react";
var NOBODY = "To see your banks here, open your books with \u201CMy Books\u201D, or run: bookbot open";
function stateWords(bank) {
  const good = bank.last_good ? `Last good check: ${ageWords(bank.last_good)}.` : "No good check yet.";
  return bank.failed ? `The last check did not work. ${good}` : good;
}
function Todo({ bank, problem, all }) {
  const store = useStore();
  if (!canSave(store) || !problem.act) return null;
  const acts = {
    check: ["Check now", () => check(bank.id)],
    accounts: ["Choose the accounts", () => openConnect({ step: bank.id })],
    connect: ["Connect it again", () => openConnect({ step: bank.id, renew: true })],
    drop: ["Add a file", () => openFile({ banks: all.banks, accounts: all.accounts, step: bank.id })]
  };
  const [words, act] = acts[problem.act] || [];
  return act ? <button
    type="button"
    className="bb-button"
    data-opener={`todo ${bank.id} ${problem.act}`}
    onClick={act}
    aria-label={`${words}: ${bank.name}`}
  >
      {words}
    </button> : null;
}
function Bank({ bank, all }) {
  const store = useStore();
  const busy = !!store.job && store.job.state === "running";
  const { budget } = bank;
  const none = budget && budget.used >= budget.limit;
  const calm = !bank.problems.length;
  const color = calm ? GOOD : ATTENTION;
  return <li className="bb-box bb-group">
      <h3>{bank.name}</h3>
      <p className="bb-muted">{bank.kind === "connection" ? "Connected with SimpleFIN" : "From files that you add"}</p>
      <p style={inColor(color)}>{`${calm ? "\u2713" : "!"} ${stateWords(bank)}`}</p>
      <p>{bank.newest_line ? `Its newest line is of ${dateName(bank.newest_line)}.` : "It has no lines yet."}</p>
      {budget ? <p>{`${budget.used} of ${budget.limit} checks used today.`}</p> : null}
      {bank.problems.map((p, i) => <div key={i} className="bb-warn">
          <p>{p.text}</p>
          {p.todo ? <p>{p.todo}</p> : null}
          {p.act === "check" ? null : <Todo bank={bank} problem={p} all={all} />}
        </div>)}
      {canSave(store) ? <div className="bb-row">
          <button
    type="button"
    className="bb-button bb-main"
    disabled={!!none}
    aria-disabled={busy}
    aria-label={`Check now: ${bank.name}`}
    onClick={() => !busy && check(bank.id)}
  >
            Check now
          </button>
          {none ? <span>All checks of today are used. You can check again tomorrow.</span> : null}
          {bank.kind === "file" ? <button
    type="button"
    className="bb-button"
    data-opener={`file ${bank.id}`}
    aria-label={`Add a file: ${bank.name}`}
    onClick={() => openFile({ banks: all.banks, accounts: all.accounts, step: bank.id })}
  >
              Add a file
            </button> : null}
        </div> : null}
    </li>;
}
function Banks({ all, ledger }) {
  const store = useStore();
  const busy = !!store.job && store.job.state === "running";
  const can = canSave(store);
  const wait = `${plural(all.waits, "line waits", "lines wait")} for you`;
  const one = all.wrong_place === 1;
  const files = `${plural(all.wrong_place, "file")} in the folder for bank files (inbox)`;
  const noBank = `${files} ${one ? "belongs" : "belong"} to no bank yet.`;
  return <div className="bb-stack">
      <JobBox />
      {all.waits ? <div className="bb-row">
          <span>{`${wait} to say what ${all.waits === 1 ? "it is" : "they are"}.`}</span>
          <a className="bb-button" href={dashboardUrl(ledger, "To sort")}>Open the lines that wait</a>
        </div> : null}
      {can && all.banks.length > 1 ? <div className="bb-row">
          <button type="button" className="bb-button bb-main" aria-disabled={busy} onClick={() => !busy && check("*")}>
            Check all now
          </button>
        </div> : null}
      {all.banks.length ? <ul className="bb-list bb-stack">
          {all.banks.map((b) => <Bank key={b.id} bank={b} all={all} />)}
        </ul> : <Empty>No bank is set up yet. Connect one, or add a file of your bank.</Empty>}
      {all.wrong_place ? <p className="bb-warn">
          {`${noBank} Add ${one ? "it" : "them"} here with \u201CAdd a bank file\u201D.`}
        </p> : null}
    </div>;
}
var banks = panel({
  title: "Your banks and files",
  load: ({ ledger }) => answered(connections, (all) => <Banks all={all} ledger={ledger} />, NOBODY)
});
function Add({ all }) {
  if (!canSave(useStore())) return <Empty>These books are open for reading only.</Empty>;
  return <div className="bb-stack">
      {all.can_connect ? <div>
          <p>With SimpleFIN, bookbot gets the new lines of your bank on its own.</p>
          <div className="bb-row">
            <button type="button" className="bb-button bb-main" data-opener="connect" onClick={() => openConnect()}>
              Connect a bank (SimpleFIN)
            </button>
          </div>
        </div> : null}
      <div>
        <p>Or download a file from the site of your bank (CSV, OFX, QFX or QIF), and add it here.</p>
        <div className="bb-row">
          <button
    type="button"
    className="bb-button"
    data-opener="file"
    onClick={() => openFile({ banks: all.banks, accounts: all.accounts })}
  >
            Add a bank file
          </button>
        </div>
      </div>
    </div>;
}
var add2 = panel({
  title: "Add a bank or a card",
  width: "50%",
  load: () => answered(connections, (all) => <Add all={all} />, NOBODY)
});
function runWords(run) {
  const failed = run.parts.filter((p) => !p.ok).map((p) => `${p.name}: ${p.said}`);
  const waits = run.waits ? `, ${run.waits} ${run.waits === 1 ? "waits" : "wait"} for you` : "";
  const came = run.new ? `${plural(run.new, "new line")}${waits}` : run.parts.some((p) => p.ok) ? "Nothing new" : "";
  return [came, ...failed, ...run.said].filter(Boolean).join(". ").replace(/\.\./g, ".");
}
function Automatic({ automatic: automatic2 }) {
  const can = canSave(useStore());
  const [time, setTime] = React18.useState(automatic2.time);
  const [busy, setBusy] = React18.useState(false);
  const save = async (on2, when, words) => {
    if (busy) return;
    setBusy(true);
    try {
      const done = await saveNow("prefs.save", { automation: { morning_check: on2, time: when } });
      say(words, done.commit);
    } catch (e) {
      say(e.message);
    }
    setBusy(false);
  };
  const good = /^([01]\d|2[0-3]):[0-5]\d$/.test(time);
  const [on, off] = [`The morning check is on, at ${automatic2.time}.`, "The morning check is off."];
  return <div className="bb-stack">
      {can ? <React18.Fragment>
          <label className="bb-check">
            <input
    type="checkbox"
    checked={automatic2.on}
    disabled={busy}
    onChange={(e) => save(e.target.checked, automatic2.time, e.target.checked ? on : off)}
  />
            <span>Check my banks each morning</span>
          </label>
          <div className="bb-row">
            <label className="bb-label">
              <span>At this time</span>
              <input className="bb-field" type="time" value={time} onChange={(e) => setTime(e.target.value)} />
            </label>
            <button
    type="button"
    className="bb-button"
    disabled={!good || time === automatic2.time || busy}
    onClick={() => save(automatic2.on, time, `The time is ${time} now.`)}
  >
              Save the time
            </button>
          </div>
        </React18.Fragment> : <p>{automatic2.on ? on : off}</p>}
      <p className="bb-muted">
        It runs once a day while your books are open in the background: at this time, or as soon as the computer is
        awake after it. It adds new lines and sorts them with your rules. It never changes a line that is in your books.
      </p>
      <Table {...table([
    { field: "day", headerName: "When", minWidth: 150, valueFormatter: (v, r) => `${dateName(v)}, ${r.at}` },
    {
      field: "ok",
      headerName: "How it went",
      valueFormatter: (v) => v ? "\u2713 Good" : "! Not all of it worked",
      color: (r) => r.ok ? GOOD : ATTENTION
    },
    { field: "words", headerName: "What came in", minWidth: 220 }
  ], automatic2.runs.map((r) => ({ ...r, words: runWords(r) })), { message: "No automatic check yet." })} />
    </div>;
}
var automatic = panel({
  title: "Automatic checks",
  width: "50%",
  load: () => answered(connections, ({ automatic: a }) => <Automatic key={`${a.on} ${a.time}`} automatic={a} />, NOBODY)
});
var how = panel({
  title: "How this works",
  load: async () => <Note>
      Each check first shows what would come in. Nothing is in your books before you confirm. The access to your bank is
      saved securely on this computer, never in your books.
    </Note>
});
var connections_default = {
  name: "Data & Connections",
  panels: [banks, add2, automatic, how]
};

// src/pages/settings.tsx
import React19 from "react";
var NOBODY2 = "To change your settings, open your books with \u201CMy Books\u201D, or run: bookbot open";
var OTHER2 = "everything-else";
var COLORS = ["blue", "orange", "green", "red", "teal", "yellow", "purple", "pink", "brown", "gray"];
function formOf(found2) {
  const own = new Map(found2.prefs.accounts.map((a) => [a.account, a]));
  const cats = new Map(found2.prefs.categories.map((c) => [c.account, c]));
  const order2 = (a) => own.get(a.account)?.order ?? 1e4;
  return {
    accounts: [...found2.accounts].sort((a, b) => order2(a) - order2(b)).map((a) => ({
      account: a.account,
      shown: a.name,
      name: own.get(a.account)?.name || "",
      hidden: !!own.get(a.account)?.hidden
    })),
    categories: found2.categories.map((c) => ({
      account: c.account,
      shown: c.name,
      name: cats.get(c.account)?.name || "",
      group: c.group
    })),
    groups: found2.groups.map((g) => ({ ...g })),
    mixed: found2.prefs.mixed_stores.join("\n"),
    moved: false
  };
}
function changesOf(found2, first, now) {
  const out = {};
  const differs = (a, b) => JSON.stringify(a) !== JSON.stringify(b);
  if (differs(first.accounts, now.accounts) || now.moved) {
    const old = new Map(found2.prefs.accounts.map((a) => [a.account, a]));
    const known = new Set(now.accounts.map((a) => a.account));
    const rows = now.accounts.map((a, i) => {
      const place = now.moved ? i + 1 : old.get(a.account)?.order;
      return {
        account: a.account,
        ...a.name.trim() ? { name: a.name.trim() } : {},
        ...place == null ? {} : { order: place },
        ...a.hidden ? { hidden: true } : {}
      };
    });
    const others2 = found2.prefs.accounts.filter((a) => !known.has(a.account));
    out.accounts = [
      ...rows.filter((r) => Object.keys(r).length > 1),
      ...others2.map(({ order: order2, ...a }) => ({ ...a, ...order2 == null ? {} : { order: order2 } }))
    ];
  }
  if (differs(first.categories, now.categories)) {
    const known = new Set(now.categories.map((c) => c.account));
    const others2 = found2.prefs.categories.filter((c) => !known.has(c.account));
    const grouped = (c) => now.groups.some((g) => g.id === c.group);
    out.categories = [
      ...now.categories.filter((c) => c.name.trim() || c.group !== OTHER2).map((c) => ({
        account: c.account,
        ...c.name.trim() ? { name: c.name.trim() } : {},
        ...c.group !== OTHER2 ? { group: c.group } : {}
      })),
      ...others2.map((c) => grouped(c) ? c : { ...c, group: "" })
    ];
  }
  if (differs(first.groups, now.groups)) {
    out.groups = now.groups.map((g) => ({ id: g.id, name: g.name.trim(), color: g.color }));
  }
  if (first.mixed !== now.mixed) {
    out.mixed_stores = [...new Set(now.mixed.split("\n").map((s) => s.trim()).filter(Boolean))];
  }
  return out;
}
function Swatch({ group: g }) {
  const s = { color: groupColor(g.color) };
  return <span className="bb-swatch" aria-hidden="true" style={onColor(s.color)} />;
}
function Names({ found: found2 }) {
  const first = React19.useMemo(() => formOf(found2), [JSON.stringify(found2.prefs)]);
  const [form, setForm] = React19.useState(first);
  React19.useEffect(() => setForm(first), [first]);
  const saving = useSaving({ done: (saved2) => {
    say("Saved. Your pages use it now.", saved2.commit);
    saving.back();
  } });
  const row = (list3, i, values) => {
    const rows = form[list3].map((x, n) => n === i ? { ...x, ...values } : x);
    setForm({ ...form, [list3]: rows });
  };
  const move = (i, by) => {
    const accounts2 = [...form.accounts];
    const [one] = accounts2.splice(i, 1);
    accounts2.splice(i + by, 0, one);
    setForm({ ...form, accounts: accounts2, moved: true });
  };
  const addGroup = () => {
    let n = form.groups.length + 1;
    while (form.groups.some((g) => g.id === `group-${n}`)) n += 1;
    setForm({ ...form, groups: [{ id: `group-${n}`, name: "", color: COLORS[n % COLORS.length] }, ...form.groups] });
  };
  const dropGroup = (id) => setForm({
    ...form,
    groups: form.groups.filter((g) => g.id !== id),
    categories: form.categories.map((c) => c.group === id ? { ...c, group: OTHER2 } : c)
  });
  const input = changesOf(found2, first, form);
  const empty = form.groups.some((g) => !g.name.trim());
  if (saving.stage) return <LookOver saving={saving} />;
  return <div className="bb-stack">
      <h3>Accounts</h3>
      <ul className="bb-list bb-stack">
        {form.accounts.map((a, i) => <li key={a.account} className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`Name of ${a.shown}`}</span>
              <input
    className="bb-field"
    maxLength={60}
    placeholder={a.shown}
    value={a.name}
    onChange={(e) => row("accounts", i, { name: e.target.value })}
  />
            </label>
            <label className="bb-check">
              <input
    type="checkbox"
    checked={a.hidden}
    onChange={(e) => row("accounts", i, { hidden: e.target.checked })}
  />
              <span>{`Hide ${a.shown} in lists`}</span>
            </label>
            <button
    type="button"
    className="bb-button"
    disabled={!i}
    aria-label={`Move ${a.shown} up`}
    onClick={() => move(i, -1)}
  >↑</button>
            <button
    type="button"
    className="bb-button"
    disabled={i === form.accounts.length - 1}
    aria-label={`Move ${a.shown} down`}
    onClick={() => move(i, 1)}
  >↓</button>
          </li>)}
      </ul>
      <h3>Groups of categories</h3>
      <ul className="bb-list bb-stack">
        {form.groups.map((g, i) => <li key={g.id} className="bb-row">
            <Swatch group={g} />
            <label className="bb-label bb-grow">
              <span>{`Name of the group ${found2.groups.find((x) => x.id === g.id)?.name || `${i + 1} (new)`}`}</span>
              <input
    className="bb-field"
    maxLength={60}
    value={g.name}
    onChange={(e) => row("groups", i, { name: e.target.value })}
  />
            </label>
            <label className="bb-label">
              <span>Color</span>
              <select
    className="bb-field"
    value={g.color}
    onChange={(e) => row("groups", i, { color: e.target.value })}
  >
                {COLORS.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            {g.id === OTHER2 ? null : <button
    type="button"
    className="bb-button"
    aria-label={`Remove the group ${g.name}`}
    onClick={() => dropGroup(g.id)}
  >Remove</button>}
          </li>)}
      </ul>
      <div className="bb-row"><button type="button" className="bb-button" onClick={addGroup}>+ New group</button></div>
      <h3>Categories</h3>
      <ul className="bb-list bb-stack">
        {form.categories.map((c, i) => <li key={c.account} className="bb-row">
            <label className="bb-label bb-grow">
              <span>{`Name of ${c.shown}`}</span>
              <input
    className="bb-field"
    maxLength={60}
    placeholder={c.shown}
    value={c.name}
    onChange={(e) => row("categories", i, { name: e.target.value })}
  />
            </label>
            <label className="bb-label">
              <span>{`Group of ${c.shown}`}</span>
              <select
    className="bb-field"
    value={c.group}
    onChange={(e) => row("categories", i, { group: e.target.value })}
  >
                {form.groups.map((g) => <option key={g.id} value={g.id}>{g.name || "New group"}</option>)}
              </select>
            </label>
          </li>)}
      </ul>
      <h3>Stores that sell many kinds of things</h3>
      <label className="bb-label">
        <span>One store on each line. bookbot suggests no category for them.</span>
        <textarea
    className="bb-field"
    rows={4}
    value={form.mixed}
    onChange={(e) => setForm({ ...form, mixed: e.target.value })}
  />
      </label>
      {empty ? <p className="bb-muted" role="status">Give each group a name.</p> : null}
      <Problem text={saving.error} />
      <div className="bb-row">
        <button
    type="button"
    className="bb-button bb-main"
    disabled={!Object.keys(input).length || empty}
    aria-disabled={saving.working}
    onClick={() => saving.look({ action: "prefs.save", input })}
  >
          Look it over
        </button>
      </div>
      <p className="bb-muted">These names are for your pages. The accounts in your books keep their own.</p>
    </div>;
}
var names = panel({
  title: "Names and groups",
  load: async ({ settings: settings2 }) => {
    if (await session() !== "household" || !settings2.prefs) return <Empty>{NOBODY2}</Empty>;
    return <Names found={settings2} />;
  }
});
function UndoNewest({ change: change3 }) {
  const [busy, setBusy] = React19.useState(false);
  const back2 = change3.what.startsWith("Took back: ");
  const saving = useSaving({ done: (done) => {
    say(
      back2 ? "Your change is in the books again." : "Taken back. Your books are as they were before.",
      done.commit,
      back2 ? "Undo" : "Put it back"
    );
    saving.back();
  } });
  const undo = back2 ? "Put it back" : "Undo";
  if (saving.stage) return <LookOver saving={saving} title="This is what changes" save={undo} />;
  const press = async () => {
    if (busy) return;
    setBusy(true);
    await saving.look({ action: "changes.undo", input: { expect: change3.commit } });
    setBusy(false);
  };
  return <div>
      <Problem text={saving.error} />
      <div className="bb-row">
        <span className="bb-grow">
          {`The newest change: ${change3.what}${change3.detail ? ` (${change3.detail})` : ""}.`}
        </span>
        <button type="button" className="bb-button" aria-disabled={busy} onClick={press}>{undo}</button>
      </div>
    </div>;
}
function Changes({ got }) {
  const can = canSave(useStore());
  const [newest] = got.changes;
  return <div className="bb-stack">
      {can && got.can_undo && newest ? <UndoNewest
    key={newest.commit}
    change={newest}
  /> : can && newest ? <p className="bb-muted">
          The newest change cannot be taken back here.
        </p> : null}
      <Table {...table([
    { field: "date", headerName: "Day", minWidth: 110, valueFormatter: (v) => dateName(v), phone: "plain" },
    {
      field: "what",
      headerName: "What changed",
      phone: "name",
      valueFormatter: (v, r) => `${v}${r.detail ? ` (${r.detail})` : ""}`
    }
  ], got.changes, { message: "No change yet." })} />
    </div>;
}
var changes = panel({
  title: "Recent changes",
  width: "50%",
  load: () => answered(lastChanges, (got) => <Changes got={got} />, NOBODY2)
});
var MARKS = { ok: ["\u2713", GOOD], warn: ["! Look at this:", ATTENTION], fail: ["\u2717 Problem:", BAD] };
var health = panel({
  title: "Is everything OK?",
  width: "50%",
  load: () => answered(everythingOk, (rows) => <ul className="bb-list bb-stack">
      {rows.map((r, i) => {
    const [mark, color] = MARKS[r.status] || MARKS.warn;
    return <li key={i}>
            <p><strong style={inColor(color)}>{mark}</strong>{` ${r.text}`}</p>
            {r.fix ? <p>{`What to do: ${r.fix}`}</p> : null}
          </li>;
  })}
    </ul>, NOBODY2)
});
function Updates({ news, daily }) {
  const can = canSave(useStore());
  const [seen, setSeen] = React19.useState(news);
  const [said2, setSaid] = React19.useState("");
  const [busy, setBusy] = React19.useState(false);
  const once2 = async (work) => {
    if (busy) return;
    setBusy(true);
    setSaid("");
    try {
      await work();
    } catch (e) {
      setSaid(e.message);
    }
    setBusy(false);
  };
  const look = () => once2(async () => {
    const job = await runJob("jobs/version", {});
    if (job.state === "done") setSeen(await versionNews());
    setSaid(job.sentences.join(" "));
  });
  const turn = (on) => once2(async () => {
    const done = await saveNow("prefs.save", { automation: { update_check: on } });
    say(on ? "bookbot looks for a new version once a day." : "bookbot does not look on its own any more.", done.commit);
  });
  const looked = seen.day ? ` bookbot last looked on ${dateName(seen.day)}.` : "";
  return <div className="bb-stack">
      {seen.ready ? <div className="bb-box">
          <h3>{`Version ${seen.latest} is ready`}</h3>
          <p>{`You use version ${seen.running}. To get the new one:`}</p>
          <ol>{seen.steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
        </div> : <p>{`You use version ${seen.running}.${looked}`}</p>}
      {can ? <React19.Fragment>
          <div className="bb-row">
            <button type="button" className="bb-button" aria-disabled={busy} onClick={look}>
              Look for a new version
            </button>
          </div>
          <p role="status">{said2}</p>
          <label className="bb-check">
            <input type="checkbox" checked={daily} disabled={busy} onChange={(e) => turn(e.target.checked)} />
            <span>Look for a new version once a day</span>
          </label>
          <p className="bb-muted">
            bookbot looks for new versions on its official release page. It sends nothing about you.
          </p>
        </React19.Fragment> : null}
    </div>;
}
var updates = panel({
  title: "Updates",
  width: "50%",
  load: ({ settings: settings2 }) => {
    const daily = !!settings2.prefs?.automation?.update_check;
    return answered(versionNews, (news) => <Updates key={String(daily)} news={news} daily={daily} />, NOBODY2);
  }
});
var experts = panel({
  title: "For experts",
  width: "50%",
  load: async ({ ledger }) => <div className="bb-stack">
      <ViewChoices />
      <div className="bb-row">
        <span className="bb-grow">Your banks and files have a page of their own.</span>
        <a className="bb-button" href={dashboardUrl(ledger, "Data & Connections")}>Data & Connections</a>
      </div>
    </div>
});
var settings_default = {
  name: "Settings",
  panels: [names, changes, health, updates, experts]
};

// src/pages/custom.tsx
// BOOKBOT-CUSTOM-DASHBOARDS-START
var CUSTOM_DASHBOARDS_JSON = "[]";
// BOOKBOT-CUSTOM-DASHBOARDS-END
var ROOTS = ["Assets", "Liabilities", "Equity", "Income", "Expenses"];
var CREDIT_ROOTS = ["Income", "Liabilities", "Equity"];
var DEBIT_ROOTS = ["Assets", "Expenses"];
var KINDS3 = ["kpi_total", "monthly_trend", "category_breakdown", "yoy_comparison", "top_expenses"];
var WINDOWS = ["this_month", "last_month", "ytd", "last_12_months", "all_time"];
var WIDTHS = { full: "100%", half: "50%", third: "33.33%" };
var ACCOUNT = /^(Assets|Liabilities|Equity|Income|Expenses)(:[A-Z0-9][A-Za-z0-9-]*)+$/;
var SLUG = /^[a-z0-9][a-z0-9-]{0,40}$/;
var TAG = /^[A-Za-z0-9_-]{1,40}$/;
var SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
var text = (v, most) => typeof v === "string" ? v.slice(0, most) : "";
var accountOk = (a) => typeof a === "string" && (ROOTS.includes(a) || ACCOUNT.test(a));
var rootOf = (a) => a.split(":")[0];
function checkPanel(p) {
  if (!p || typeof p !== "object" || !KINDS3.includes(p.kind)) return null;
  const accounts2 = Array.isArray(p.accounts) ? p.accounts.filter(accountOk).slice(0, 20) : [];
  if (!accounts2.length || !text(p.title, 80)) return null;
  const roots = accounts2.map(rootOf);
  if (roots.some((r) => CREDIT_ROOTS.includes(r)) && roots.some((r) => DEBIT_ROOTS.includes(r))) return null;
  return {
    kind: p.kind,
    title: text(p.title, 80),
    accounts: accounts2,
    window: WINDOWS.includes(p.window) ? p.window : "ytd",
    months: [6, 12, 24].includes(p.months) ? p.months : 12,
    chart: p.chart === "line" ? "line" : "bar",
    payee: text(p.payee, 80).toLowerCase(),
    tag: typeof p.tag === "string" && TAG.test(p.tag) ? p.tag : "",
    limit: Number.isInteger(p.limit) && p.limit >= 1 && p.limit <= 50 ? p.limit : 15,
    width: typeof p.width === "string" && Object.hasOwn(WIDTHS, p.width) ? WIDTHS[p.width] : WIDTHS.half
  };
}
function customSpecs() {
  let pages2;
  try {
    pages2 = JSON.parse(CUSTOM_DASHBOARDS_JSON);
  } catch (e) {
    return [];
  }
  if (!Array.isArray(pages2)) return [];
  return pages2.slice(0, 20).map((page2) => {
    if (!page2 || typeof page2 !== "object" || typeof page2.id !== "string" || !SLUG.test(page2.id)) return null;
    const panels = (Array.isArray(page2.panels) ? page2.panels : []).slice(0, 12).map(checkPanel).filter(Boolean);
    const name = text(page2.name, 60);
    return name && panels.length ? { id: page2.id, name, panels } : null;
  }).filter(Boolean);
}
var rootRows = once(async (ledger, root) => {
  if (!ROOTS.includes(root)) return [];
  const ccy = ledger.ccy;
  const rows = await cachedQuery(ledger, `SELECT id, date, payee, narration, tags, account,
      number(convert(position, ${str(ccy)}, date)) AS n, currency(convert(position, ${str(ccy)}, date)) AS c
    WHERE account ~ '^${root}:'`);
  const sign = CREDIT_ROOTS.includes(root) ? -1 : 1;
  return rows.filter((r) => typeof r.n === "number" && isFinite(r.n)).map((r) => ({
    entry: r.id,
    date: String(r.date),
    month: String(r.date).slice(0, 7),
    payee: r.payee || "",
    narration: r.narration || "",
    tags: Array.isArray(r.tags) ? r.tags.map(String) : r.tags && typeof r.tags === "object" ? Object.keys(r.tags) : [],
    account: String(r.account),
    priced: r.c === ccy,
    currency: String(r.c),
    value: r.c === ccy ? sign * r.n : 0
  }));
});
function prefixOf(account, accounts2) {
  let best = null;
  for (const a of accounts2) {
    if ((account === a || account.startsWith(`${a}:`)) && (best === null || a.length > best.length)) best = a;
  }
  return best;
}
function categoryOf(account, prefix) {
  const rest = account === prefix ? "" : account.slice(prefix.length + 1);
  return rest ? rest.split(":")[0] : prefix.split(":").pop();
}
function span(window2, now) {
  if (window2 === "this_month") return [now, now];
  if (window2 === "last_month") return [addMonths(now, -1), addMonths(now, -1)];
  if (window2 === "ytd") return [`${now.slice(0, 4)}-01`, now];
  if (window2 === "last_12_months") return [addMonths(now, -11), now];
  return null;
}
function windowLabel(window2, now) {
  const s = span(window2, now);
  if (!s) return "all time";
  if (s[0] === s[1]) return monthName(s[0]);
  if (window2 === "ytd") return `Jan to ${SHORT[Number(now.slice(5, 7)) - 1]} ${now.slice(0, 4)}`;
  return `${monthName(s[0])} to ${monthName(s[1])}`;
}
var inSpan = (r, s) => !s || r.month >= s[0] && r.month <= s[1];
function scope(panel2, now) {
  if (panel2.kind === "monthly_trend") {
    const first = addMonths(now, -(panel2.months - 1));
    return (r) => r.month >= first && r.month <= now;
  }
  if (panel2.kind === "yoy_comparison") {
    const year = Number(now.slice(0, 4));
    const upto = now.slice(5, 7);
    return (r) => r.month.slice(5, 7) <= upto && [year, year - 1].includes(Number(r.month.slice(0, 4)));
  }
  const s = span(panel2.window, now);
  return (r) => inSpan(r, s);
}
function unpricedNote(left, ccy) {
  if (!left.length) return "";
  const currencies = [...new Set(left.map((r) => r.currency))].sort();
  return `${plural(left.length, "posting", "postings")} in ${currencies.join(", ")} left out (no price in ${ccy})`;
}
async function selected(ledger, panel2) {
  const roots = [...new Set(panel2.accounts.map(rootOf))];
  const [newest, ...lists] = await Promise.all([newestEntry(ledger), ...roots.map((r) => rootRows(ledger, r))]);
  const now = newest ? String(newest).slice(0, 7) : "";
  if (!now) return { rows: [], note: "", now };
  const inside = scope(panel2, now);
  const rows = [];
  const left = [];
  for (const r of lists.flat()) {
    const prefix = prefixOf(r.account, panel2.accounts);
    if (prefix === null || !inside(r)) continue;
    if (panel2.payee && !(r.payee || r.narration).toLowerCase().includes(panel2.payee)) continue;
    if (panel2.tag && !r.tags.includes(panel2.tag)) continue;
    if (r.priced) rows.push({ ...r, prefix });
    else left.push(r);
  }
  return { rows, note: unpricedNote(left, ledger.ccy), now };
}
var order = (a, b) => a < b ? -1 : a > b ? 1 : 0;
var sum2 = (list3) => list3.reduce((s, r) => s + r.value, 0);
var NO_DATA = "No entries for this panel.";
function withNote(option, note) {
  if (!note) return option;
  const style = { color: MUTED, fontSize: 15, fontWeight: "normal" };
  const title = { text: note, left: "center", bottom: 0, textStyle: style };
  return { ...option, grid: { ...option.grid, bottom: 36 }, title };
}
function kpiTotal(panel2) {
  return panel({
    title: panel2.title,
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return <Cards><Card label={panel2.title} value="–" color={MUTED} note={NO_DATA} /></Cards>;
      const words = `${windowLabel(panel2.window, now)} \xB7 ${plural(rows.length, "entry", "entries")}`;
      return <Cards>
          <Card
        label={panel2.title}
        value={m.full(sum2(rows))}
        color={NEUTRAL}
        note={note ? `${words} \xB7 ${note}` : words}
      />
        </Cards>;
    }
  });
}
function monthlyTrend(panel2) {
  return panel({
    title: panel2.title,
    kind: "chart",
    height: "360px",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyChart(NO_DATA);
      const months = monthsFrom(addMonths(now, -(panel2.months - 1)), now);
      const sums = Object.fromEntries(months.map((x) => [x, 0]));
      for (const r of rows) sums[r.month] += r.value;
      const series = [{
        name: "Amount",
        type: panel2.chart,
        smooth: false,
        itemStyle: { color: PALETTE[0] },
        data: months.map((x) => sums[x])
      }];
      return withNote(monthChart({
        months,
        labels: months.map(monthShort),
        axis: m.axis,
        tooltip: m.short,
        series,
        legend: false
      }), note);
    }
  });
}
function categoryBreakdown(panel2) {
  return panel({
    title: panel2.title,
    kind: "chart",
    height: "400px",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyChart(NO_DATA);
      const sums = /* @__PURE__ */ new Map();
      for (const r of rows) {
        const c = categoryOf(r.account, r.prefix);
        sums.set(c, (sums.get(c) || 0) + r.value);
      }
      const items = [...sums].filter(([, v]) => Math.abs(v) >= 5e-3).sort((a, b) => b[1] - a[1] || order(a[0], b[0]));
      if (!items.length) {
        return emptyChart(`No entries in ${windowLabel(panel2.window, now)}.` + (note ? ` ${note}.` : ""));
      }
      const shown2 = items.slice().reverse();
      return withNote({
        grid: { left: 8, right: 24, top: 12, bottom: 8, containLabel: true },
        tooltip: {
          trigger: "axis",
          axisPointer: { type: "shadow" },
          valueFormatter: m.short,
          textStyle: { fontSize: 15 }
        },
        xAxis: { type: "value", axisLabel: { ...AXIS, formatter: m.axis }, splitLine: SPLIT_LINE },
        yAxis: { type: "category", data: shown2.map(([c]) => c), axisLabel: AXIS },
        series: [{
          name: "Amount",
          type: "bar",
          data: shown2.map(([, v]) => v),
          itemStyle: { color: PALETTE[0], borderRadius: [0, 3, 3, 0] }
        }]
      }, note);
    }
  });
}
function yoyComparison(panel2) {
  return panel({
    title: panel2.title,
    kind: "chart",
    height: "360px",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyChart(NO_DATA);
      const year = Number(now.slice(0, 4));
      const upto = Number(now.slice(5, 7));
      const numbers = Array.from({ length: upto }, (_, i) => i + 1);
      const thisYear = numbers.map(() => 0);
      const lastYear2 = numbers.map(() => 0);
      for (const r of rows) {
        const k = Number(r.month.slice(5, 7));
        if (Number(r.month.slice(0, 4)) === year) thisYear[k - 1] += r.value;
        else lastYear2[k - 1] += r.value;
      }
      const series = [
        { name: String(year), type: "bar", data: thisYear, itemStyle: { color: PALETTE[0] } },
        { name: String(year - 1), type: "bar", data: lastYear2, itemStyle: { color: MUTED } }
      ];
      return withNote(monthChart({
        months: numbers.map((k) => SHORT[k - 1]),
        axis: m.axis,
        tooltip: m.short,
        series
      }), note);
    }
  });
}
function topExpenses(panel2) {
  return panel({
    title: panel2.title,
    kind: "table",
    width: panel2.width,
    load: async ({ ledger }) => {
      const m = money(ledger.ccy);
      const { rows, note, now } = await selected(ledger, panel2);
      if (!now) return emptyTable(NO_DATA);
      const bySize2 = (a, b) => b.value - a.value || -order(a.date, b.date);
      const byName = (a, b) => order(a.account, b.account) || order(a.payee || a.narration, b.payee || b.narration);
      const top = rows.slice().sort((a, b) => bySize2(a, b) || byName(a, b)).slice(0, panel2.limit);
      if (!top.length) {
        return emptyTable(`No entries in ${windowLabel(panel2.window, now)}.` + (note ? ` ${note}.` : ""));
      }
      const last = { entry: "", date: "", payee: note, narration: "", account: "", value: null };
      const shown2 = note ? [...top, last] : top;
      const byEntry = new Map((await transactions(ledger)).map((t) => [t.entry, t]));
      const list3 = top.map((r) => byEntry.get(r.entry));
      return table([
        { field: "date", headerName: "Date", minWidth: 110, phone: "plain" },
        {
          field: "payee",
          headerName: "Name",
          minWidth: 120,
          valueGetter: (v, r) => r.payee || r.narration,
          phone: "name",
          bank: true
        },
        { field: "account", headerName: "Account", minWidth: 140 },
        {
          field: "value",
          headerName: "Amount",
          align: "right",
          valueFormatter: (v) => typeof v === "number" ? m.full(v) : ""
        }
      ], shown2, { open: (r) => r.entry ? () => openTx(list3, r.id) : null });
    }
  });
}
var MAKERS = {
  kpi_total: kpiTotal,
  monthly_trend: monthlyTrend,
  category_breakdown: categoryBreakdown,
  yoy_comparison: yoyComparison,
  top_expenses: topExpenses
};
function customPages(taken = []) {
  const used = new Set([...taken, ...Object.keys(MOVED)].map(slug));
  return customSpecs().map((page2) => {
    let { name } = page2;
    for (let n = 1; used.has(slug(name)); n++) name = `${page2.name} (custom${n > 1 ? ` ${n}` : ""})`;
    used.add(slug(name));
    return { name, panels: page2.panels.map((p) => MAKERS[p.kind](p)) };
  });
}

// src/pages/index.tsx
var starter = [
  overview_default,
  money_flow_default,
  transactions_default,
  to_sort_default,
  accounts_default,
  more_charts_default,
  connections_default,
  settings_default
];
var RENAMED = { review: "to-sort", "cash-and-cards": "accounts" };
function renamedAddress(href) {
  const url = new URL(href, window.location.href);
  const page2 = url.searchParams.get("dashboard") || "";
  const same2 = url.origin === new URL(window.location.href).origin;
  const ours = same2 && /\/extension\/FavaDashboards\/?$/.test(url.pathname);
  if (!ours || !Object.hasOwn(RENAMED, page2)) return href;
  url.searchParams.set("dashboard", RENAMED[page2]);
  return url.href;
}
function followRenamedPages() {
  if (typeof window === "undefined" || !window.history || window.history.bookbotRenamed) return;
  const now = renamedAddress(window.location.href);
  if (now !== window.location.href) window.history.replaceState(window.history.state, "", now);
  for (const name of ["pushState", "replaceState"]) {
    const go = window.history[name];
    if (typeof go !== "function") continue;
    window.history[name] = function(state2, title, url) {
      return go.call(this, state2, title, url == null ? url : renamedAddress(String(url)));
    };
  }
  window.history.bookbotRenamed = true;
}
followMovedPages();
followRenamedPages();
var pages = [...starter, ...customPages([...starter.map((page2) => page2.name), ...Object.keys(RENAMED)])];
var index_default = defineConfig({
  theme: { dashboard: { panel: { style: { borderRadius: "10px" } } } },
  dashboards: pages.map((page2) => ({ ...page2, panels: [topStrip, ...page2.panels] }))
  // The same strip on every tab.
});
export {
  index_default as default
};
