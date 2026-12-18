# A summary for your CPA, and a page of your books

Two read-only ways to see the books without Fava. Neither changes a book.

| What | Where it runs | What you get |
|---|---|---|
| `export.summary` | every surface: `bookbot export.summary`, the MCP tool `export_summary`, the "Tax & CPA summary" button of the Bookbot page | the numbers of a year or a period, as data |
| `bookbot export --out DIR` | the command line only | CSV files, a printable `summary.html` and `manifest.json` |
| `bookbot view` | the command line only | one HTML page of the books, opened in your browser |

## export.summary

```
bookbot export.summary                                  # the year of the newest transaction
bookbot export.summary --year 2025 --tags medical charity tax-deductible
bookbot export.summary --since 2026-01-01 --until 2026-06-30
```

`--year` and `--since`/`--until` do not mix, a period is at most 120 months (10 years), and no day is before 1900.
A tag is its name with no `#`. With no `--tags`, `tagged_items` lists every tagged line of the period;
`available_tags` always lists the tags that the period has.

What it gives, for the book and the period:

- `period_status` and `period_locked`. bookbot checks the digest of each lock itself (the check of `check.all`),
  whether or not the main file loads the lock plugins:

  | Status | `period_locked` | When |
  |---|---|---|
  | `Locked (verified)` | true | every month is sealed by a year lock or a month lock (`periods.lock`) that holds |
  | `Lock check failed (not verified — run bookbot check.all)` | false | a lock of the period does not hold, or the book has a load error while a month counts as closed |
  | `Closed (not fingerprinted — run bookbot periods.lock to seal)` | false | every month is closed, but only by a `period-close` entry (or a year before the last year lock) with no fingerprint |
  | `Partly verified (some months are only period-close markers)` | false | some months are sealed, the others only closed |
  | `Partly locked (draft — some months are open)` | false | some months are open |
  | `Open (draft — not locked)` | false | no month is closed |
- `waiting_count`: the lines of the period that wait for a decision (flag `!` or an Uncategorized account). While it
  is not 0 the numbers are a draft (a warning says so), and a locked period is `Locked (draft: N waiting)`, never
  verified (`waiting_lines` lists them, `excluded_lines` the income and expense lines with no price).
- `rollforward`: opening net worth (the day before the period) + net income + Equity postings (exact: opening
  balances, contributions, draws) + the computed revaluation, FX and unpriced residual = closing net worth. A locked
  period whose amounts a price converted, with no snapshot that seals those prices, is
  `Locked (prices not sealed — run bookbot snapshot.write --seal-prices)`, not verified. `tag_totals`: the converted
  total of each tag. `generated_at`, `git_head`, `lock_digests` and `prices_digest` say what the numbers come
  from; `prices_sealed` is true when a snapshot seals the prices.
- `income_statement`: each Income and Expenses account, with the totals and `net_income` (income less expenses).
- `monthly_spending`: spending by category (the second part of the account: `Expenses:Food:Groceries` is "Food")
  and month, the month totals and `grand_total`. Taxes (`Expenses:Taxes` and below) are not spending: they are a row of
  their own (`taxes_months`, `taxes_total`), so a CPA sees both.
- `balance_sheet`: each Assets and Liabilities account at the last day of the period, `assets_total`,
  `liabilities_total` and `net_worth`. What you owe is positive. `basis` says how it is valued: market value at the
  last price on or before the day, so an unrealized gain shows in net worth, not in net income. `unpriced_holdings` lists each holding with no price
  in the operating currency (a stock, a foreign cash account): it is never dropped, and it is not in the totals.
- `tagged_items`: date, payee, narration, account, amount, currency, tags, file and line of each Income or Expenses
  line of a tagged transaction (each line of a transaction that has none).
- `unpriced_postings_count`, `unpriced_currencies`: income and expense lines with no price, left out of the totals.

The numbers follow the starter dashboards (`docs/dashboards.md`): a line is converted at the price of its own date, a
balance at the last price on or before the day; money earned and money spent are both positive. Every amount of money
has two places, rounded half to even (`1234.50`), and a spreadsheet reads it as a number; when the rounded lines of a
total do not add up to it, a `Rounding / FX translation` line takes the cent. A lot with no market price but a cost in
the operating currency is valued at cost (`valuation: at cost (no market price)`, with `cost_basis`); a holding with
neither is `n/p`, never `0.00`.

## bookbot export

```
bookbot export --year 2025 --tag medical --tag charity --out ~/Documents/cpa-2025
```

It writes `income-statement.csv`, `monthly-spending.csv`, `balance-sheet.csv` (with `cost_basis`, `valuation` and the
net worth rollforward), `tagged-items.csv` (with `converted_amount`, `price_used` and a subtotal per tag),
`summary.html` and `manifest.json` (entity, book, period, status, `generated_at`, version, `git_head`, lock and price
digests, and the sha256 of each file), and `excluded-lines.csv` and `waiting-lines.csv` when they have lines. Open
`summary.html` in a browser and print it to PDF. The rules:

- It refuses (exit 1, nothing written) when the lock check failed or the book has load errors. `--allow-unverified`
  writes anyway, with NOT VERIFIED on the page and in the manifest (the CSV files have no stamp). An unlocked period
  has a DRAFT banner. The manifest's `verified` is true only for a locked period with sealed prices whose checks
  pass (`checks_passed`).
- `monthly-spending.csv` ends with the total expenses of `income-statement.csv`, with a `Rounding / FX translation`
  row between them when the cents differ; a tag subtotal of `tagged-items.csv` names its rounding the same way.

- A text cell of a CSV that starts with `=`, `+`, `-`, `@`, a tab or a carriage return, or whose first visible
  character (after spaces, a no-break space, a BOM, a zero-width space, a new line) is one of `=`, `+`, `-`, `@` or
  their full-width forms (`＝`, `＋`, `－`, `＠`), gets a leading `'`, so a payee from a bank file such as
  `=HYPERLINK(...)` stays text in Excel, Numbers or Google Sheets. Every text cell is quoted, so a `;` stays in its
  cell where a spreadsheet splits on `;`. Amounts stay unquoted numbers.
- `balance-sheet.csv` ends with a `Note` row and `summary.html` says the valuation basis: market value at the last
  price on or before the last day; income and expenses in another currency at the price of their own date.
- `summary.html` has no script, loads nothing from the network (a `Content-Security-Policy` of `default-src 'none'`)
  and escapes every value.
- Each file is written in one step, mode 0600 on macOS and Linux (they hold your money), with LF line ends. A new
  folder is made with mode 0700.
- Refused: a folder inside `.git`, the books folder itself, a hidden folder of the repo (`.claude`, ...), the ledger
  folder of a book or the folder of its main file, a path that is a file, and a file of the export that is a link.
- A folder inside the books repo that git does not ignore gets a warning: don't commit exported copies unless you mean
  to (add the folder to `.gitignore`, or export outside the books folder).

It is not an MCP tool on purpose: an agent can read `export_summary`, but it can never make bookbot write a file where
it chooses. Run it yourself, or let an agent suggest the command.

## bookbot view

```
bookbot view                       # writes .ingest/bookbot-view-<book>.html and opens it
bookbot view --no-browser --out ~/Desktop/my-books.html
```

A calm page of the books in one HTML file, with no server: your month (money in, money out, what is left and the
savings rate, net worth, what waits, the newest entry), what needs you (the waiting lines; run `/books-review` in
Claude to decide them), spending and income (the last 12 months, by category, the 15 largest expenses), cash, cards
and net worth (each account, net worth by month, and the holdings with no price, by name), your custom dashboard pages
(`custom-dashboards.yaml`, all five panel kinds, with the numbers of `dashboards.list --evaluate`), and the recent
history (git; left out when the folder is not a git repo). A book with no transaction gets a first-steps card.

- It is a snapshot: nothing on it can change your books, and it does not update by itself. Run `bookbot view` again.
- The numbers stop at today. An entry with a later date (a wrong year in a bank file, a payment planned ahead) is left
  out until its day, and a note counts such entries. "Your month" is the month of the newest entry up to today, so a
  book with no later entry gives the same page on any later day.
- The flags are written in full: `--no-browser`, not `--no-b`. The same holds for `bookbot export`.
- No `<script>`, no event handler, nothing from the network (`default-src 'none'; style-src 'unsafe-inline'`), and
  every text of the books escaped.
- Accessible (WCAG 2.2 AA): a skip link, landmarks (`nav`, `main`, a `section` for each part), one `h1` then `h2` then
  `h3`, text contrast of 4.5:1 or more in the light and the dark theme, a print style, and each chart (inline SVG,
  `role="img"` with a label) has its numbers in a table under it.
- The default file is in `.ingest/`, which git ignores, mode 0600. `--out` takes an `.html` file, with the placement
  rules of `bookbot export` (no `.git`, no hidden folder but `.ingest`, not the ledger folder or the folder of a main
  file); a link is refused.
- Charts show the values of their axis, the second series of a pair is hatched (not told apart by color alone), and
  the net worth chart notes the months in which a holding had no price yet (a dip there is a missing price).
- The browser opens only from this command, which you run. The MCP server never opens a browser.

For accounting reports (the journal, balance sheets by any date, queries), Fava stays the tool:
`bookbot fava --read-only`.

## Tested against an independent oracle

`tests/bookbot/test_golden_corpus.py` runs both against an invented household (`tests/fixtures/corpus/`: two years,
splits, waiting lines, euros with prices, pounds and a stock with none, a locked year, a closed month, tags, and a
custom page of each panel kind, a refund and balance assertions; the test seals 2025 and 2026-02 with
`periods.lock` in its copy) and asks beanquery the same questions in BQL. The numbers must agree to the cent.
