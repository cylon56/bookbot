// Dates. A date is "YYYY-MM-DD" text and a month is "YYYY-MM" text. Pure functions, all in UTC.

const pad2 = (n) => String(n).padStart(2, "0");
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// The month of a date, and the month of a year and month number.
export const monthOf = (iso) => String(iso).slice(0, 7);
export const ym = (year, month) => `${year}-${pad2(month)}`;

// A month plus k months (k may be negative).
export function addMonths(month, k) {
  const [y, m] = month.split("-").map(Number);
  const i = y * 12 + m - 1 + k;
  return ym(Math.floor(i / 12), (i % 12) + 1);
}

// The months from a to b, both included. Empty when a is after b.
export function monthsFrom(a, b) {
  const out = [];
  for (let m = a; m <= b && out.length < 1200; m = addMonths(m, 1)) out.push(m);
  return out;
}

// The last day of a month.
export function monthEnd(month) {
  const [y, m] = month.split("-").map(Number);
  return `${month}-${pad2(new Date(Date.UTC(y, m, 0)).getUTCDate())}`;
}

// "2025-12" as "Dec 2025", and as "Dec 25" for a chart axis.
export const monthName = (month) => `${MONTHS[Number(month.slice(5, 7)) - 1]} ${month.slice(0, 4)}`;
export const monthShort = (month) => `${MONTHS[Number(month.slice(5, 7)) - 1]} ${month.slice(2, 4)}`;

// "2025-12-28" as "Dec 28, 2025".
export const dateName = (iso) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${Number(iso.slice(8, 10))}, ${iso.slice(0, 4)}`;

// Today in the browser's time zone, and the days from a date to today.
export function today() {
  const d = new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}
export const daysSince = (iso) => Math.round((Date.parse(today()) - Date.parse(iso)) / 864e5);

// The days from date a to date b (b minus a).
export const dayDiff = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);
