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
- A new book with no transaction yet: the Dashboards page shows an error of fava-dashboards ("no transactions
  found"), and the render check (`python -m bookbot.dashboards.render`) cannot run. That is expected: it goes away
  with the first import. After that, a panel with no data shows "No entries yet" (or the like). The error comes from
  fava-dashboards itself (2.1.0: its `v2_ledger` endpoint, `get_ledger_duration`, in Python), before
  `dashboards.tsx` runs, so the starter pages cannot catch it. `bookbot fava` sees an empty book: it opens the main
  page of Fava instead and says "No transactions yet — import your first statement to see your dashboards."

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

To turn the dashboards off, remove the `fava-extension` line from the main file.

## For the maintainers of bookbot

The bundle that `init` copies is `bookbot/starter/dashboards/dashboards.tsx`. After a change of its sources, build
it again and commit both:

```
python -m bookbot.starter.build_dashboards          # needs Node and npx
python -m bookbot.starter.build_dashboards --check  # exit 1 when the bundle is out of date
```

A test checks that the bundle is a fresh build of the sources (it skips without Node), and one runs the render
check on the demo book.
