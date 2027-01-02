// Colors. Each color has one meaning, so that a page reads the same way everywhere.
//   GOOD: a result that is good (money in, more saved, less owed).
//   BAD: a result that is bad (money out of the plan, a loss).
//   ATTENTION: a thing to look at (a line that waits for a decision, an old entry).
//   NEUTRAL: an amount with no good or bad side. ON_NEUTRAL: text on a NEUTRAL background (a pill, a button).
//   MUTED: secondary text and the quiet part of a chart.
// A color is never the only sign: a word, a sign or an arrow says the same.
//
// Each text color has at least 4.5:1 against SURFACE and SOFT, and each color of a chart, a group or a border of a
// field at least 3:1 (WCAG 2.2 AA). tests/bookbot/test_starter_dashboards.py computes each ratio.
// The pages follow the color mode of Fava (which follows the system when Fava names none). DOM styles update live via
// CSS custom properties; ECharts colors are fixed when the page loads.

export const THEMES = {
  light: {
    GOOD: "#1a7a33", BAD: "#b92f26", ATTENTION: "#8f5600", NEUTRAL: "#2f6fb0", ON_NEUTRAL: "#ffffff",
    MUTED: "#5f6066", INK: "#1d1e22", SURFACE: "#ffffff", SOFT: "#f7f8fa", BORDER: "#e2e3e7", FIELD: "#7d7f87",
    FLOW: "#878b94",
    GROUPS: { blue: "#2f6fb0", orange: "#c25e00", green: "#2e7d3a", red: "#c8372d", teal: "#00796b",
              yellow: "#8f6d00", purple: "#7b4fa6", pink: "#c2407f", brown: "#7a5540", gray: "#6b6c72" },
  },
  dark: {
    GOOD: "#4cbb6c", BAD: "#f0776b", ATTENTION: "#e0a43a", NEUTRAL: "#5ea8e6", ON_NEUTRAL: "#10151b",
    MUTED: "#a6a7af", INK: "#e8e8ea", SURFACE: "#121212", SOFT: "#1c1d20", BORDER: "#45464d", FIELD: "#7f828a",
    FLOW: "#65686e",
    GROUPS: { blue: "#5ea8e6", orange: "#f0953f", green: "#4cbb6c", red: "#ef6b5e", teal: "#4fc1b4",
              yellow: "#d9b93b", purple: "#b48be0", pink: "#ee86b7", brown: "#c09a7d", gray: "#9a9ba3" },
  },
};

// The color mode: the one that Fava's page names, else the one of the system.
export function dark() {
  if (typeof window === "undefined") return false;
  const sys = () => !!window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  const root = typeof document !== "undefined" && document.documentElement;
  const attr = (root && root.getAttribute && root.getAttribute("data-color-scheme")) || "";
  const scheme = (root && root.dataset && root.dataset.colorScheme) || attr;
  if (scheme === "light" || scheme === "dark") return scheme === "dark";
  if (scheme === "light dark") return sys();
  const themed = (root && root.getAttribute && root.getAttribute("data-theme")) || "";
  if (themed === "light" || themed === "dark") return themed === "dark";
  const named = (root && root.style && root.style.colorScheme) || "";
  if (named === "light" || named === "dark") return named === "dark";
  return sys();
}
export const DARK = dark();
const THEME = DARK ? THEMES.dark : THEMES.light;

export const { GOOD, BAD, ATTENTION, NEUTRAL, ON_NEUTRAL, MUTED, INK, SURFACE, SOFT, BORDER, FIELD, FLOW } = THEME;

// The colors of the groups, by the names that dashboard-prefs.yaml may use. A name that is not one of them is gray:
// no text of the preferences is ever a color.
export const groupColor = (name) => (Object.hasOwn(THEME.GROUPS, name) ? THEME.GROUPS[name] : THEME.GROUPS.gray);

// Colors for a series with no meaning of its own.
export const PALETTE = Object.values(THEME.GROUPS);

// The color of a change. goodWhen says which way is good: "up" (income, net worth) or "down" (spending, debt).
export function signColor(value, { goodWhen = "up" } = {}) {
  if (value == null || !isFinite(value) || Math.abs(value) < 0.005) return MUTED;
  return (value > 0) === (goodWhen === "up") ? GOOD : BAD;
}

// The style of an element in one of the colors above. A color never comes from the books or the preferences.
const CSS_VAR = {
  [INK]: "var(--bb-ink)",
  [GOOD]: "var(--bb-good)",
  [BAD]: "var(--bb-bad)",
  [ATTENTION]: "var(--bb-attention)",
  [NEUTRAL]: "var(--bb-neutral)",
  [MUTED]: "var(--bb-muted)",
};
const cssColor = (color) => (Object.hasOwn(CSS_VAR, color) ? CSS_VAR[color] : color);
export const inColor = (color) => (color ? { color: cssColor(color) } : undefined);
export const onColor = (background) => ({ background: cssColor(background) });

// The bands of the picture of Money flow have the color of the group that they lead to, this much of it over SURFACE:
// at least 3:1 against the page in both color modes (tests/bookbot/test_starter_dashboards.py computes it).
export const BAND = 0.8;

// The text of an ECharts axis.
export const AXIS = { color: MUTED, fontSize: 15 };
export const SPLIT_LINE = { lineStyle: { color: BORDER } };

const cssVars = (t) => [
  `--bb-good: ${t.GOOD}; --bb-bad: ${t.BAD}; --bb-attention: ${t.ATTENTION};`,
  `--bb-neutral: ${t.NEUTRAL}; --bb-on-neutral: ${t.ON_NEUTRAL}; --bb-muted: ${t.MUTED};`,
  `--bb-ink: ${t.INK}; --bb-surface: ${t.SURFACE}; --bb-surface-0: ${t.SURFACE}00;`,
  `--bb-soft: ${t.SOFT}; --bb-border: ${t.BORDER}; --bb-field: ${t.FIELD}; --bb-flow: ${t.FLOW};`,
].join("\n  ");

// The style of the pages, one time in the page. Text has at least 15px, and what a finger can press at least 44px.
// The names of the classes start with "bb-", so they meet no style of Fava. No text of the books is ever in here.
// Colors use CSS custom properties so switching light/dark mode updates live without a page reload.
const STYLE_ID = "bookbot-style";
const STYLE = `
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

export function installStyle(id = STYLE_ID, text = STYLE) {
  if (typeof document === "undefined" || !document.head || document.getElementById(id)) return;
  // Fava does not say in which language its page is, and a screen reader then guesses. These pages are in English.
  const root = document.documentElement;
  if (root && !root.lang) root.lang = "en";
  const el = document.createElement("style");
  el.id = id;
  el.textContent = text;
  document.head.appendChild(el);
}
