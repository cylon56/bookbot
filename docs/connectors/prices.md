# Exchange rates (`prices`)

The `prices` connector appends daily `price` entries to one file of the book: the reference exchange rates of the
European Central Bank (ECB), through [Frankfurter](https://frankfurter.dev). It needs no API key and no extra package.

It is off until `books.yaml` lists it, because it sends the names of your currencies to a public service:

```yaml
plugins:
  prices: {}
```

## Set up a step

```yaml
steps:
  - id: prices
    name: Exchange rates
    connector: prices
    schedule: daily
    feeds: [prices-home]
    writes: ["home/prices/prices.beancount"]
    options:
      out: "home/prices/prices.beancount"   # one file of its own, inside the repo
      base: USD                             # the currency of every price
      fx: [EUR, GBP, CAD]                   # 1 to 30 currencies
      since: ""                             # YYYY-MM-DD for a first fill; empty: the window (7 days)
```

The book must include `out` (`include "prices/*.beancount"`). A daily run asks for the last 7 days (or
`window.days`): a week always has an ECB day, over a weekend or a holiday too. Set `since` once to fill the history,
then clear it.

## What it writes

```
2026-12-01 price EUR                  1.0907 USD
2026-12-01 price GBP                  1.2710 USD
```

- One request for each currency of `fx`: `GET https://api.frankfurter.dev/v2/rates?base=EUR&quotes=USD&from=...&to=...
  &providers=ECB`. The rate is the one that the ECB publishes for 1 EUR in USD: no division, no rounding.
- The ECB publishes about 30 currencies, on its working days. A currency that it does not publish gives a `PRICES`
  alert ("the ECB published no rate").
- New lines are appended to `out`, sorted by date and currency. A line of `out` is never changed: a person may add or
  fix a price by hand.

Frankfurter's v1 API (`/v1/<from>..<to>`) is deprecated since 2026-05-18 (its `Deprecation` header) and names
`/v2/rates` as its successor. v2 can blend the rates of many central banks; `providers=ECB` pins it to the ECB, so the
numbers are the same as v1 gave.

## Why there are no stock or fund prices

bookbot does not fetch stock, ETF or fund closes. No free service answers a program without an API key or an anti-bot
check (Stooq, for example, now answers a script with a 404 or a JavaScript proof-of-work page), and a close has two
traps that a ledger must get right: a split or a dividend changes the "adjusted" history, and the quote currency
depends on the market. Use a price plugin, or a `run:` step with `bean-price` and the API (and key) that you choose.

## Safety

- Only https, and only `api.frankfurter.dev`. A URL with a user or a password, another port, a redirect to another
  host or to http are refused. A request waits at most 20 seconds; an answer over 2 MiB is refused.
- Each request says `User-Agent: bookbot/<version>`, and nothing about you or your computer.
- The options are checked whole: a currency is exactly 3 capital letters (`"USD\n"` is refused), `out` a plain
  `.beancount` path. Nothing in the options can change a URL or a path.
- A rate must be a finite number above 0. Anything else is left out, with a `BAD PRICE` alert.
- A price that the book (or `out`) already has for the same day, currency and base is not written again.
- A price dated in a closed year or a closed month of any book that loads `out` is not written: a fetch never changes
  a closed period, its snapshot or its lock. The daily window often reaches back into a month that was just closed:
  those prices are only counted (`closed` in the step report). A `since` that reaches into a closed period gives a
  `CLOSED PERIOD` alert.
- `out` is a `.beancount` path inside the repo, also after links are followed (a link that leads out of the repo is
  refused before anything is read), and never the main file or the locks file of a book. It must match the `writes`
  of the step and be included by the book, and both are checked before the file is read.
- `check.all` runs after the step as for any step. A dry run (`--dry-run`) fetches, checks the new text on a temporary
  copy, and writes nothing. `pipeline.execute`'s dry run does not run it (it uses the network).

The answers are saved in the snapshot of the step (`.ingest/raw/<step>/`, mode 0600, not in git), so a replay needs no
network.

## Alerts

- `PRICES`: a request failed (an HTTP status, a refused host, a timeout), the answer was too big or not a list of
  rates, or the ECB published no rate of a currency in the window. No price of that currency is written this run.
- `BAD PRICE`: values that are not a number above 0.
- `CLOSED PERIOD`: prices from `since` in a closed year or month that were not written.
