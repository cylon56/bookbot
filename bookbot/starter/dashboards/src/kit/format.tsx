// Number and text formats. Pure functions.

// Formats of money in one currency (the operating currency of the ledger). The browser's language sets the look.
// A currency that Intl does not know (not a three-letter code) is written after the number: "12.50 POINTS".
const cache = new Map();
function numberFormat(ccy, digits, compact) {
  const key = `${ccy}|${digits}|${compact}`;
  if (!cache.has(key)) {
    const options = {
      maximumFractionDigits: digits,
      minimumFractionDigits: compact ? 0 : digits,
      ...(compact ? { notation: "compact" } : {}),
    };
    let format;
    try {
      const f = new Intl.NumberFormat(undefined, { style: "currency", currency: ccy, ...options });
      format = (v) => f.format(v);
    } catch (e) {
      const f = new Intl.NumberFormat(undefined, options);
      format = (v) => `${f.format(v)} ${ccy}`;
    }
    cache.set(key, format);
  }
  return cache.get(key);
}

const clean = (v) => (v == null || !isFinite(v) || Math.abs(v) < 0.005 ? 0 : v); // No "-$0.00", no NaN.

// What a person sees beside a field for an amount: "$", or the code of a currency that has no sign.
function signOf(ccy) {
  try {
    const style = new Intl.NumberFormat(undefined, { style: "currency", currency: ccy });
    return style.formatToParts(0).find((p) => p.type === "currency").value;
  } catch (e) {
    return ccy;
  }
}

// money(ccy) gives the formats of one currency:
//   full(1234.5) "$1,234.50", short(1234.5) "$1,235", axis(123456) "$123K", signed(-12) "−$12" or "+$12",
//   sign "$", cents(-1850) "-$18.50" (whole cents), and size(-1850) "$18.50" (with no minus: the words beside it say
//   which way).
export function money(ccy) {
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
    signed: (v) => (Math.abs(clean(v)) < 0.5 ? short(0) : `${v > 0 ? "+" : "−"}${short(Math.abs(v))}`),
  };
}

// compactMoney(ccy, value): compact display for large figures, e.g. compactMoney("USD", 245900000) -> "$245.9M".
export function compactMoney(ccy, value) {
  return numberFormat(ccy, 1, true)(clean(value));
}

// Adaptive decimal unit formatting (up to 8-18 decimals without 0.00 truncation).
// Accepts a number or a plain decimal string so high-precision values are not rounded by float parsing.
const PLAIN_DEC = /^(-?)(\d+)(?:\.(\d+))?$/;
const intCache = new Map();
function separators() {
  if (!intCache.has("sep")) {
    let decimal = ".";
    let group;
    try {
      const decPart = new Intl.NumberFormat(undefined).formatToParts(1.1).find((p) => p.type === "decimal");
      if (decPart) decimal = decPart.value;
      const grpFmt = new Intl.NumberFormat(undefined, { useGrouping: true });
      const grpPart = grpFmt.formatToParts(10000).find((p) => p.type === "group");
      if (grpPart) group = grpPart.value;
    } catch (e) {
      // Keep fallback separators below.
    }
    intCache.set("sep", { decimal, group: group != null ? group : decimal === "," ? "." : "," });
  }
  return intCache.get("sep");
}
function groupInt(digits) {
  if (!intCache.has("int")) intCache.set("int", new Intl.NumberFormat(undefined, { useGrouping: true }));
  const text = digits.replace(/^0+(?=\d)/, "") || "0";
  try {
    return intCache.get("int").format(BigInt(text));
  } catch (e) {
    return text.replace(/\B(?=(\d{3})+(?!\d))/g, separators().group);
  }
}

export function units(commodity, value, maxDecimals = null) {
  if (value == null || value === "") return "";
  const raw = typeof value === "string" ? value.trim() : null;
  let neg = false;
  let intPart = "0";
  let fracPart = "";
  let num;
  if (raw !== null) {
    if (!PLAIN_DEC.test(raw)) {
      num = Number(raw);
      if (!isFinite(num)) return "";
    } else {
      const m = PLAIN_DEC.exec(raw);
      neg = m[1] === "-";
      intPart = m[2];
      fracPart = m[3] || "";
      num = Number(raw);
    }
  } else {
    num = Number(value);
    if (!isFinite(num)) return "";
  }
  const hasExplicit = maxDecimals != null && isFinite(Number(maxDecimals));
  const absNum = Math.abs(num);
  let limit;
  if (hasExplicit) {
    limit = Math.min(18, Math.max(0, Math.trunc(Number(maxDecimals))));
  } else if (raw !== null && PLAIN_DEC.test(raw)) {
    const sigFrac = fracPart.replace(/0+$/, "").length;
    const adaptive = absNum === 0 || absNum >= 1e-8 ? 8 : Math.ceil(-Math.log10(absNum)) + 3;
    limit = Math.min(18, Math.max(8, adaptive, sigFrac));
  } else if (absNum === 0 || absNum >= 1e-8) {
    limit = 8;
  } else {
    limit = Math.min(18, Math.max(8, Math.ceil(-Math.log10(absNum)) + 3));
  }
  if (raw !== null && PLAIN_DEC.test(raw)) {
    if (fracPart.length > limit) {
      const cut = fracPart.slice(0, limit);
      const roundUp = Number(fracPart[limit]) >= 5;
      if (!roundUp) {
        fracPart = cut;
      } else {
        const digits = (intPart + cut).split("").map(Number);
        let carry = 1;
        for (let i = digits.length - 1; i >= 0 && carry; i--) {
          const sum = digits[i] + carry;
          digits[i] = sum % 10;
          carry = sum >= 10 ? 1 : 0;
        }
        const joined = (carry ? "1" : "") + digits.join("");
        const splitAt = joined.length - limit;
        intPart = limit > 0 ? joined.slice(0, splitAt) : joined;
        fracPart = limit > 0 ? joined.slice(splitAt) : "";
      }
    }
  } else {
    const fixed = absNum.toFixed(limit);
    neg = num < 0;
    const parts = fixed.split(".");
    intPart = parts[0];
    fracPart = parts[1] || "";
  }
  const trimmedFrac = fracPart.replace(/0+$/, "");
  const cleanInt = intPart.replace(/^0+(?=\d)/, "") || "0";
  const isZero = cleanInt === "0" && !trimmedFrac;
  const dec = separators().decimal;
  const body = (neg && !isZero ? "-" : "") + groupInt(cleanInt) + (trimmedFrac ? `${dec}${trimmedFrac}` : "");
  const code = commodity ? String(commodity).trim() : "";
  return code ? `${body} ${code}` : body;
}

// A share as a whole percent: pct(0.237) "24%". An empty text for a missing or infinite value.
export const pct = (v) => (v == null || !isFinite(v) ? "" : `${Math.round(v * 100)}%`);

// The last part of an account name: "Assets:Bank:Checking" gives "Checking".
export const leaf = (account) => String(account).split(":").pop();

// An account name without its root: "Expenses:Food:Groceries" gives "Food:Groceries".
export const noRoot = (account) => String(account).split(":").slice(1).join(":") || String(account);

// The last part of an account in plain words: "Expenses:Home-Supplies" is "Home supplies", and "Liabilities:CreditCard"
// is "Credit card" (two words that people write as one in the name of an account). The same words as
// bookbot.dashboards.prefs.plain_name, for a page that cannot ask bookbot for the names.
const JOINED = /(?<=[a-z])(?=(?:Card|Loan|Account|Savings|Checking|Fund|Insurance|Payment)s?$)/;
export function plainName(account) {
  const [first, ...rest] = leaf(account).split("-").flatMap((part) => part.split(JOINED));
  const word = (w) => (/^[A-Za-z]+$/.test(w) && w !== w.toUpperCase() ? w.toLowerCase() : w);
  return [first, ...rest.filter(Boolean).map(word)].join(" ");
}

// The plural of a word for a count: plural(1, "line") "1 line", plural(3, "line") "3 lines".
export const plural = (n, word, many = `${word}s`) => `${n} ${n === 1 ? word : many}`;
