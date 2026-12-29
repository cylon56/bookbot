// Queries. fava-dashboards runs each panel on its own, so two panels that need the same rows would each send the same
// query. cachedQuery keeps the answer for each ledger object and each BQL text: the second panel gets the same
// promise. A failed query is not kept. Do not change the rows of a cached answer: copy them first.
//
// The key is the ledger object, and a save gives a new one (freshLedger in store.tsx). So an answer from before a save,
// also one that is still on its way, is never the answer to a question from after it.

const cache = new WeakMap();

export function cachedQuery(ledger, bql) {
  let byText = cache.get(ledger);
  if (!byText) cache.set(ledger, (byText = new Map()));
  if (!byText.has(bql)) {
    const promise = Promise.resolve().then(() => ledger.query(bql));
    byText.set(bql, promise);
    promise.catch(() => byText.delete(bql));
  }
  return byText.get(bql);
}

// The same for any async function of the ledger: once(fn) gives a function that runs fn once for each ledger object
// and each set of other arguments.
export function once(fn) {
  const results = new WeakMap();
  return (ledger, ...args) => {
    let byArgs = results.get(ledger);
    if (!byArgs) results.set(ledger, (byArgs = new Map()));
    const key = JSON.stringify(args);
    if (!byArgs.has(key)) {
      const promise = Promise.resolve().then(() => fn(ledger, ...args));
      byArgs.set(key, promise);
      promise.catch(() => byArgs.delete(key));
    }
    return byArgs.get(key);
  };
}

// A text in BQL quotes. BQL has no escape in a string, so a text with a ' gets double quotes (and loses any ").
export function str(text) {
  const s = String(text);
  return s.includes("'") ? `"${s.replace(/"/g, "")}"` : `'${s}'`;
}

// The amount of one currency in an inventory of a query row ({ "USD": 12.5, "VACHR": 3 }, or a number).
export function amountIn(inventory, ccy) {
  if (typeof inventory === "number") return inventory;
  if (!inventory || typeof inventory !== "object") return 0;
  const v = inventory[ccy];
  return typeof v === "number" && isFinite(v) ? v : 0;
}
