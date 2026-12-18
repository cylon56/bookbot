# Dashboards in Fava

`bookbot init` writes starter dashboards into each new book: `books/<name>/dashboards.tsx`. The main file turns
them on with one line:

```beancount
2026-01-01 custom "fava-extension" "fava_dashboards" "{'config': 'dashboards.tsx'}"
```

They need the Python package [fava-dashboards](https://github.com/andreasgerstmayr/fava-dashboards) 2.0.3 or later.
It comes with the `fava` extra: `pip install "bookbot-ledger[fava]"`. Start Fava and choose "Dashboards" in the
sidebar:

```
fava --host 127.0.0.1 -p 5077 books/personal/main.beancount
```

Or, in the books folder, `bookbot fava`: it starts Fava on `127.0.0.1` only (port 5077, or the next free one; a
`--port` from 1024 to 65535), prints where, and opens the Dashboards page in your browser (`--no-browser` does not).
Ctrl+C stops it, and Fava with it (a SIGTERM too). `--book ID` picks the book when books.yaml has more than one.
`bookbot fava --read-only` starts Fava with its own `--read-only`: then nothing can change through Fava at all. That
turns off Fava's built-in editor (and its other ways to change a file) and the Bookbot page (its buttons run
nothing, not even a dry run). `bookbot shortcut --no-dry-run` puts a double-click launcher for it on the Desktop
(`docs/init.md`).

<p align="center"><img src="img/dashboard-overview.png" alt="The Overview dashboard of the demo book: number cards, net worth by month, income and expenses, spending by category, the largest expenses" width="880"></p>

## The pages

| Page | What it shows |
|---|---|
| Overview | Net worth now and its change in 12 months. Spending this month against the average of the 12 months before. Income this month. The savings rate of the last 12 months. The count of lines that wait for a decision. The date of the newest entry. Net worth by month, income and expenses by month, spending this month by category, and the largest expenses of the month. |
| Net worth | Assets, liabilities and net worth by month (a chart of all the months). Each Assets and Liabilities account now and 12 months ago. |
| Spending | Spending by category and month for 12 months, this year against the same months of last year, and the largest expenses of the month. |
| Income and expenses | Income, expenses and the savings rate by month. Income by source. A table of the last 12 months. |
| Cash and cards | The accounts that hold only the operating currency: cash (Assets) and cards and loans (Liabilities), with the date of the last entry of each. Cash and what you owe by month. |
| Review | The lines that wait for a decision: a transaction with the flag `!`, or a line on `Expenses:Uncategorized` or `Income:Uncategorized`. Each date opens the entry in Fava's journal. The totals of the Uncategorized accounts. |

Each figure follows Fava's filters (time, account, tag). "This month" is the month of the newest entry that the
filter keeps.

## How the numbers are made

- The pages use no account name of their own. They work by the roots `Assets`, `Liabilities`, `Income` and
  `Expenses`, and by the operating currency of the ledger (the first `option "operating_currency"`). A category is
  the second part of an account name: `Expenses:Food:Groceries` is in "Food".
- Spending is all of `Expenses` except taxes (`Expenses:Taxes` and below). The savings rate counts all expenses,
  taxes too: saved = income less expenses.
- Other commodities (shares, funds, crypto, points). A balance is valued in the operating currency at the last
  price on or before the end of each month (a `price` entry, either way round). A commodity with no such price is
  left out, and the Net worth page names it ("Not counted"). An income or expense line is converted at the price of
  its own date. A line in a commodity with no price is left out.
- A new book with no transaction yet: each page says so in a calm sentence ("No transactions yet. Import your first
  statement to see your numbers here."). fava-dashboards itself (2.1.0: its `v2_ledger` endpoint) answers such a book
  with an error, "no transactions found". It loads `dashboards.tsx` before it asks, so the starter pages put a book
  that begins and ends today in place of that one answer. Every other error still shows. `bookbot fava` sees an empty
  book too: it opens the main page of Fava and says "No transactions yet — import your first statement to see your
  dashboards."
- A table has one row for each posting. A receipt that is split over two categories is two rows, each with its own
  amount, and the date of both opens the same entry.

## Custom pages (no code)

A book can have pages of its own after the starter pages, with no code and no Node: a closed, data-only spec in
`custom-dashboards.yaml`, next to `dashboards.tsx`. An agent builds one with the owner (the MCP prompt
`build_dashboard`, the household skill `/books-dashboard`), or you run the operations yourself:

```
bookbot dashboards.list [--evaluate]                    # the starter pages and the custom pages
bookbot dashboards.save --json '{"page": {...}}'        # a dry run: the numbers of each panel
bookbot dashboards.save --json '{"page": {...}}' --no-dry-run --commit
bookbot dashboards.remove --id travel --no-dry-run --commit
```

On MCP and on the api surface a real write needs the word DASHBOARD. A page:

```yaml
pages:
- id: travel                     # 1 to 41 lowercase letters, digits and '-'; not a starter page id
  name: Travel & subscriptions   # one line of text, at most 60 characters; not a starter page name
  panels:                        # 1 to 12
  - kind: kpi_total
    title: Travel this year
    accounts: [Expenses:Travel]
    window: ytd
  - kind: monthly_trend
    title: Subscriptions by month
    accounts: [Expenses:Subscriptions]
    months: 12
    chart: line
    width: full
  - kind: top_expenses
    title: The largest travel costs
    accounts: [Expenses:Travel]
    window: last_12_months
    limit: 10
```

| Key | Values | Default | Used by |
|---|---|---|---|
| `kind` | `kpi_total` (a total), `monthly_trend` (one value per month), `category_breakdown` (by category), `yoy_comparison` (this year against the same months of last year), `top_expenses` (the largest single postings) | (required) | |
| `title` | one line of text, at most 80 characters | (required) | all |
| `accounts` | 1 to 20 roots (`Assets`, `Liabilities`, `Income`, `Expenses`, `Equity`) or account names | (required) | all |
| `window` | `this_month`, `last_month`, `ytd`, `last_12_months`, `all_time` | `ytd` | `kpi_total`, `category_breakdown`, `top_expenses` |
| `months` | 6, 12 or 24 | 12 | `monthly_trend` |
| `chart` | `bar`, `line` | `bar` | `monthly_trend` |
| `payee` | keep only the transactions whose payee (or, with no payee, narration) holds this text, in any case | none | all |
| `tag` | keep only the transactions with this tag (letters, digits, `_`, `-`; no `#`) | none | all |
| `limit` | 1 to 50 | 15 | `top_expenses` |
| `width` | `full`, `half`, `third` | `half` | all |

Any other key, an account that is not a name, a text with a line break, a control, an invisible or a bidirectional
character, a text with `<<<` or `>>>` (they mark the preview in the MCP question), or a tag with other characters is
refused. So is a panel that mixes Income, Liabilities or Equity with Assets or Expenses: they count with opposite signs
here, so their amounts would add up instead of netting (make two panels, or use the Overview or Net worth page). A page
name needs at least one ASCII letter or digit, and two names may not give the same Fava link: fava-dashboards links a
page by its name with each other character as `-`, a run of `-` as `_`, in lower case (`Trips 2026` and `Trips-2026` are
the same link, and `Net-worth` is the starter page). `window` is used by `kpi_total`, `category_breakdown` and
`top_expenses`, `months` and `chart` by `monthly_trend`, `limit` by `top_expenses`: `dashboards.save` warns when a panel
sets one that its kind does not use. Nothing of the spec becomes code or a query: the queries are fixed texts, and the
accounts, the payee and the tag filter the rows after the query.

The numbers. A panel counts the money that moved during its window (a flow: a change, not an ending balance). A
posting counts when its account is an account of the panel or below it, in the operating currency (converted at the
price of its date). A posting with no such price (a commodity or a currency with no `price` entry) is left out, and
the panel says so, in the dry run and in Fava, in the same words: "2 postings in GBP, HOOL left out (no price in
USD)". A book with no `option "operating_currency"` cannot have custom pages. Income, Liabilities and Equity count
with the sign changed, so money earned and an amount charged to a card are positive, like an expense. "This month"
is the month of the newest transaction. The category of a posting is the next part of its account below the account
of the panel (`Expenses:Food:Groceries` under `Expenses:Food` is "Groceries"; under `Expenses` it is "Food").
`bookbot.dashboards.custom.evaluate_page` computes the numbers in Python (the dry run shows them); the page in Fava
computes the same numbers in the browser. Fava's filters (time, account, tag) apply in Fava only.

How it gets into Fava. `dashboards.save` writes `custom-dashboards.yaml` and changes one line of `dashboards.tsx`:
the line between

```ts
// BOOKBOT-CUSTOM-DASHBOARDS-START
var CUSTOM_DASHBOARDS_JSON = "[]";
// BOOKBOT-CUSTOM-DASHBOARDS-END
```

which gets the pages as one JSON string (every character that could end the string or the script is escaped). The
custom-page code of the starter dashboards (`src/pages/custom.tsx`) reads it and checks it again. No other line of
the file changes, so your own edits stay. A `dashboards.tsx` from before this slot (bookbot 0.5) is never changed:
the yaml is saved and a warning says what to do. To add the slot, keep a copy of your file, then copy the starter
bundle of this bookbot (`bookbot/starter/dashboards/dashboards.tsx`) over it and save the page again; or bring
`src/pages/custom.tsx` and the `customPages()` line of `src/pages/index.tsx` into your own sources and build again.
`changes.undo` does not undo a change of `dashboards.tsx` (it undoes data only): remove a page with
`dashboards.remove`.

## Change them

The file in your book is yours: `bookbot init` writes it once and never again. Two ways to change it:

1. Edit `books/<name>/dashboards.tsx` itself. It is one file for fava-dashboards 2.x: a kit (colors, formats,
   queries) first, then one block for each page, then the list of pages at the end. Fava reads it again when you
   reload the page. The choices (the roots, the taxes rule, the flag, the Uncategorized accounts) are at the top of
   the block `// src/pages/data.tsx`. The bundle has no comments: they are in the sources.
2. Edit the sources and build again. The sources are in bookbot: `bookbot/starter/dashboards/src/` (`kit/` and
   `pages/`). Copy them into your repo, change them, and bundle them into one file. This needs Node and npx:

   ```
   python -m bookbot.dashboards.build --entry mydashboards/pages --kit mydashboards/kit \
     --out books/personal/dashboards.tsx
   ```

   fava-dashboards reads one file and resolves only the imports `fava-dashboards` and `react`, so the build puts
   the kit and the pages into that one file. A page imports the kit as `@kit`.

Check a change with the render check. It runs every panel against a read-only Fava, with no browser, and names each
panel that fails (an error, a rejected query, NaN, "undefined"):

```
python -m bookbot.dashboards.render --book books/personal/main.beancount
```

### Refresh the pages after an update of bookbot

A new version of bookbot does not change the `dashboards.tsx` of a book that is there already: the book keeps its own
copy. To get the newer pages:

1. Commit the books folder, so that you can go back. If you edited `dashboards.tsx` by hand, keep a copy: step 2
   replaces those edits, and you bring them back yourself.
2. Copy the pages of the installed bookbot over the copy in the book. In the books folder, with the Python that has
   bookbot:

   ```
   python -c "import shutil, bookbot.starter as s; shutil.copyfile(s.DASHBOARDS, 'books/personal/dashboards.tsx')"
   ```

3. If you have custom pages (`custom-dashboards.yaml`, next to it), save one of them again with `dashboards.save`. The
   yaml holds all of them and did not change, and a save writes every page of it into the new file.
4. Reload the page in the browser, and commit.

To turn the dashboards off, remove the `fava-extension` line from the main file.

With no Fava at all: `bookbot view` writes one read-only HTML page with the same kind of numbers and every custom
page, and `bookbot export` writes a summary for a CPA (`docs/export-and-view.md`).

## For the maintainers of bookbot

The bundle that `init` copies is `bookbot/starter/dashboards/dashboards.tsx`. After a change of its sources, build
it again and commit both:

```
python -m bookbot.starter.build_dashboards          # needs Node and npx
python -m bookbot.starter.build_dashboards --check  # exit 1 when the bundle is out of date
```

A test checks that the bundle is a fresh build of the sources (it skips without Node), and one runs the render
check on the demo book.
