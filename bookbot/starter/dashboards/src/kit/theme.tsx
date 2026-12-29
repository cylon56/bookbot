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
// The pages follow the color mode of Fava, which follows the system when Fava names none. It is fixed when the page
// loads.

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
function dark() {
  if (typeof window === "undefined") return false;
  const root = typeof document !== "undefined" && document.documentElement;
  const named = (root && root.style && root.style.colorScheme) || "";
  if (named === "light" || named === "dark") return named === "dark";
  return !!window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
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
export const inColor = (color) => (color ? { color } : undefined);
export const onColor = (background) => ({ background });

// The text of an ECharts axis and legend.
export const AXIS = { color: MUTED, fontSize: 15 };
export const SPLIT_LINE = { lineStyle: { color: BORDER } };

// The style of the pages, one time in the page. Text has at least 15px, and what a finger can press at least 44px.
// The names of the classes start with "bb-", so they meet no style of Fava. No text of the books is ever in here.
const STYLE_ID = "bookbot-style";
const STYLE = `
.bb { color: ${INK}; font-size: 15px; line-height: 1.5; }
.bb h2, .bb h3, .bb p, .bb ul, .bb dl, .bb dd { margin: 0; }
.bb-full { height: 100%; }
.bb-column { display: flex; flex-direction: column; height: 100%; }
.bb-column > .bb-full { flex: 1; min-height: 0; }
.bb-stack { display: flex; flex-direction: column; gap: 16px; }
.bb-muted { color: ${MUTED}; }
.bb-note { color: ${MUTED}; font-size: 15px; margin-top: 8px; }
.bb-cards { display: flex; flex-wrap: wrap; gap: 12px; }
.bb-card { flex: 1; min-width: 190px; min-height: 44px; padding: 12px 16px; border: 1px solid ${BORDER};
  border-radius: 8px; background: ${SOFT}; color: ${INK}; font: inherit; text-align: left;
  display: flex; flex-direction: column; justify-content: flex-start; box-sizing: border-box; }
button.bb-card { cursor: pointer; border-color: ${FIELD}; }
.bb-card-label { display: block; font-size: 15px; color: ${MUTED}; }
.bb-card-value { display: block; font-size: 26px; font-weight: 600; margin-top: 4px; line-height: 1.2; }
.bb-card-note { display: block; font-size: 15px; color: ${MUTED}; margin-top: 4px; line-height: 1.35; }
.bb-button { font: inherit; font-size: 15px; min-height: 44px; min-width: 44px; padding: 8px 16px; cursor: pointer;
  border: 1px solid ${FIELD}; border-radius: 8px; background: ${SURFACE}; color: ${INK}; box-sizing: border-box;
  display: inline-flex; align-items: center; justify-content: center; text-decoration: none; }
.bb-button[aria-pressed="true"], .bb-button.bb-main { background: ${NEUTRAL}; border-color: ${NEUTRAL};
  color: ${ON_NEUTRAL}; }
.bb-button[aria-pressed="true"] { text-decoration: underline; }
.bb-button:disabled, .bb-button[aria-disabled="true"] { background: ${SOFT}; border-color: ${BORDER};
  color: ${MUTED}; cursor: default; }
.bb-open { font: inherit; font-size: 15px; min-height: 44px; min-width: 44px; padding: 4px 0; border: 0;
  background: none; color: ${NEUTRAL}; text-decoration: underline; text-align: left; cursor: pointer; }
.bb :focus-visible, .bb:focus-visible { outline: 3px solid ${NEUTRAL}; outline-offset: 2px; }
.bb-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.bb-row > .bb-grow { flex: 1; min-width: 160px; }
.bb-pill { display: inline-block; font-size: 15px; padding: 2px 10px; border-radius: 12px; background: ${NEUTRAL};
  color: ${ON_NEUTRAL}; }
.bb-field { font: inherit; font-size: 16px; min-height: 44px; padding: 8px 10px; border: 1px solid ${FIELD};
  border-radius: 8px; background: ${SURFACE}; color: ${INK}; box-sizing: border-box; max-width: 100%; margin: 0; }
.bb-label { display: flex; flex-direction: column; gap: 4px; font-size: 15px; color: ${MUTED}; }
.bb-check { display: flex; align-items: center; gap: 10px; min-height: 44px; font-size: 15px; cursor: pointer; }
.bb-check input { width: 22px; height: 22px; margin: 0; flex: none; }
.bb-scroll { overflow-x: auto; }
.bb-table { width: 100%; border-collapse: collapse; font-size: 15px; }
.bb-table th, .bb-table td { padding: 6px 10px; text-align: left; border: 0; border-bottom: 1px solid ${BORDER};
  background: none; color: ${INK}; font-size: 15px; }
.bb-table tbody tr { background: none; }
.bb-table tbody tr:nth-child(even) { background: ${SOFT}; }
.bb-table thead th { color: ${MUTED}; font-weight: 600; }
.bb-table tbody th { font-weight: 400; }
.bb-table tbody th.bb-inner { padding-left: 34px; }
.bb-table .bb-num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.bb-table tr.bb-total th, .bb-table tr.bb-total td { font-weight: 600; }
.bb-table tr.bb-press { cursor: pointer; }
.bb-table tr.bb-press:hover { background: ${SOFT}; }
.bb-dialog { width: min(720px, calc(100vw - 24px)); max-height: calc(100vh - 24px); padding: 0; overflow: auto;
  border: 1px solid ${FIELD}; border-radius: 12px; background: ${SURFACE}; color: ${INK}; box-sizing: border-box; }
.bb-dialog::backdrop { background: rgba(0, 0, 0, 0.5); }
.bb-dialog-head { display: flex; align-items: center; gap: 8px; padding: 12px 16px; position: sticky; top: 0;
  background: ${SURFACE}; border-bottom: 1px solid ${BORDER}; z-index: 1; }
.bb-dialog-head h2 { flex: 1; font-size: 20px; line-height: 1.3; overflow-wrap: anywhere; color: ${INK}; }
.bb-dialog-body { padding: 16px; display: flex; flex-direction: column; gap: 16px; overflow-wrap: anywhere; }
.bb-amount { font-size: 28px; font-weight: 600; }
.bb-facts { display: grid; grid-template-columns: max-content 1fr; gap: 6px 16px; }
.bb-facts dt { color: ${MUTED}; }
.bb-list { list-style: none; padding: 0; }
.bb-list li { margin: 0; }
.bb-pick { display: flex; flex-direction: column; align-items: stretch; gap: 8px; }
.bb-options { max-height: 300px; overflow-y: auto; border: 1px solid ${FIELD}; border-radius: 8px; }
.bb-options-title { padding: 8px 12px 2px; color: ${MUTED}; font-weight: 600; font-size: 15px; }
.bb-option { min-height: 44px; padding: 10px 12px; box-sizing: border-box; cursor: pointer; }
.bb-option[aria-selected="true"] { background: ${NEUTRAL}; color: ${ON_NEUTRAL}; }
.bb-swatch { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 8px; }
.bb-box { border: 1px solid ${FIELD}; border-radius: 8px; padding: 12px; display: flex; flex-direction: column;
  gap: 12px; }
.bb-warn { border-left: 4px solid ${ATTENTION}; padding: 4px 12px; }
.bb-toast { position: fixed; left: 50%; bottom: 16px; transform: translateX(-50%); z-index: 5; display: flex;
  align-items: center; gap: 12px; padding: 8px 16px; max-width: calc(100vw - 24px); box-sizing: border-box;
  border: 2px solid ${NEUTRAL}; border-radius: 10px; background: ${SURFACE}; color: ${INK}; }
.bb-dialog .bb-toast { position: static; transform: none; margin: 0 16px 16px; }
.bb-footer { position: fixed; left: var(--aside-width, 0); right: 0; bottom: 0; z-index: 2; display: flex;
  flex-wrap: wrap; gap: 8px 16px; align-items: center; padding: 12px 24px; background: ${SURFACE};
  border-top: 2px solid ${NEUTRAL}; }
.bb-stack:has(> .bb-footer) { padding-bottom: 80px; }
html:has(.bb-footer) .bb-toast { bottom: 96px; }
html:has(.bb-footer), html:has(.bb-footer) article { scroll-padding-bottom: 96px; }
.bb-line { border-top: 1px solid ${BORDER}; padding-top: 12px; display: flex; flex-direction: column; gap: 12px; }
.bb-group { background: ${SOFT}; }
.bb-group h3 { font-size: 17px; line-height: 1.4; overflow-wrap: anywhere; }
.headerline h3 a { display: inline-flex; align-items: center; min-height: 44px; min-width: 44px; }
`;

export function installStyle(id = STYLE_ID, text = STYLE) {
  if (typeof document === "undefined" || !document.head || document.getElementById(id)) return;
  const el = document.createElement("style");
  el.id = id;
  el.textContent = text;
  document.head.appendChild(el);
}
