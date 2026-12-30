// Amounts that a person types, in whole cents. Pure functions with no import: tests/bookbot/test_split_math.py runs
// this file in Node. No amount that is saved or compared is ever a number with a fraction.

export const MOST_CENTS = 99999999999999; // Far below the largest whole number that JavaScript keeps exactly.

// The cents of an amount from a query (a number, or a text such as "-38.99"). null for no amount. This is the one
// place where a number with a fraction becomes whole cents.
export function toCents(value) {
  if (value == null || value === "") return null;
  if (typeof value === "string") {
    const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value.trim());
    if (!m) return null;
    const digits = (m[3] || "").padEnd(3, "0");
    const cents = Number(m[2]) * 100 + Number(digits.slice(0, 2)) + (digits[2] >= "5" ? 1 : 0);
    return Number.isSafeInteger(cents) ? (m[1] && cents ? -cents : cents) : null;
  }
  const cents = Math.round(Math.abs(value) * 100 + 1e-7);
  return Number.isSafeInteger(cents) ? (value < 0 && cents ? -cents : cents) : null;
}

// "$1,234.50" as cents: what a person types or pastes. Spaces, a currency sign and separators of thousands are fine.
// null for what is no amount in whole cents: a minus sign, letters, three digits after the point.
export function parseCents(text) {
  let s = String(text ?? "").normalize("NFKC").replace(/[\s']/g, "").replace(/^\p{Sc}|\p{Sc}$/gu, "");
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

// Cents as the server takes them: 6500 is "65.00", -5 is "-0.05".
export function centsText(cents) {
  const n = Math.abs(cents);
  return `${cents < 0 ? "-" : ""}${Math.floor(n / 100)}.${String(n % 100).padStart(2, "0")}`;
}

export const sumCents = (list) => list.reduce((s, n) => s + n, 0);

// ---- The parts of a split bill ----

// A row is { category, text, touched }: text is what the person typed. The cents of each row: the last row that was
// not touched takes what is left, so that a split into two needs one amount. null for a text that is no amount.
export function rowCents(rows, total) {
  const cents = rows.map((r) => (r.touched ? (r.text.trim() === "" ? 0 : parseCents(r.text)) : 0));
  const free = rows.map((r) => !r.touched).lastIndexOf(true);
  if (free >= 0) cents[free] = Math.max(0, total - sumCents(cents.map((c) => c ?? 0)));
  return cents;
}

// What is still to be put on a part: 0 when the parts add up, less than 0 when they are too much.
export const leftOf = (rows, total) => total - sumCents(rowCents(rows, total).map((c) => c ?? 0));

// The rows after "Fill remaining": the row takes what is left too. Nothing changes when nothing is left.
export function fillRow(rows, index, total) {
  const cents = rowCents(rows, total);
  // The row that fills itself holds all that is left: it gives it to this one.
  const free = rows.map((r) => !r.touched).lastIndexOf(true);
  if (free >= 0 && free !== index) cents[free] = 0;
  const others = sumCents(cents.map((c, i) => (i === index ? 0 : c ?? 0)));
  const rest = total - others;
  if (rest <= 0) return rows;
  return rows.map((r, i) => (i === index ? { ...r, text: centsText(rest), touched: true } : r));
}

// The parts to save: two rows of one category are one part, and a row of zero is none.
export function splitParts(rows, total) {
  const parts = new Map();
  rowCents(rows, total).forEach((cents, i) => {
    if (cents) parts.set(rows[i].category, (parts.get(rows[i].category) || 0) + cents);
  });
  return [...parts].map(([category, cents]) => ({ category, cents }));
}

// Why the split cannot be saved yet, or "" when it can.
export function splitProblem(rows, total) {
  const cents = rowCents(rows, total);
  if (cents.some((c) => c === null)) return "One amount is not a number like 12.50.";
  if (leftOf(rows, total) !== 0) return "The parts do not add up to the total yet.";
  if (rows.some((r, i) => cents[i] && !r.category)) return "Choose a category for each part.";
  return "";
}
