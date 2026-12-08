// Colors. Each color has one meaning, so that a page reads the same way everywhere.
//   GOOD: a result that is good (money in, more saved, less owed).
//   BAD: a result that is bad (money out of the plan, a loss).
//   ATTENTION: a thing to look at (a line that waits for a decision, an old entry).
//   NEUTRAL: an amount with no good or bad side.
//   MUTED: secondary text and the empty part of a bar.
// Fava follows the dark mode of the system, so the colors do too. They are fixed when the page loads.

export const DARK = typeof window !== "undefined" && !!window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;

export const GOOD = DARK ? "#4cbb6c" : "#1f8a3b";
export const BAD = DARK ? "#ef6b5e" : "#c8372d";
export const ATTENTION = DARK ? "#e0a43a" : "#b86e00";
export const NEUTRAL = DARK ? "#5ea8e6" : "#2f6fb0";
export const MUTED = DARK ? "#9a9ba3" : "#6b6c72";
export const INK = DARK ? "#e8e8ea" : "#1d1e22";
export const BORDER = DARK ? "#45464d" : "#e2e3e7";
export const SOFT = DARK ? "rgba(255,255,255,0.04)" : "#f7f8fa";

// Colors for categories (a series with no meaning of its own). Tableau 10: easy to tell apart, light and dark.
export const PALETTE = ["#4e79a7", "#f28e2b", "#59a14f", "#e15759", "#76b7b2", "#edc948", "#b07aa1", "#ff9da7",
  "#9c755f", "#bab0ac"];

// The color of a change. goodWhen says which way is good: "up" (income, net worth) or "down" (spending, debt).
export function signColor(value, { goodWhen = "up" } = {}) {
  if (value == null || !isFinite(value) || Math.abs(value) < 0.005) return MUTED;
  return (value > 0) === (goodWhen === "up") ? GOOD : BAD;
}

// The text color of an ECharts axis and legend.
export const AXIS = { color: MUTED };
export const SPLIT_LINE = { lineStyle: { color: BORDER } };
