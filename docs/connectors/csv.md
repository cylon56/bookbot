# CSV files (`csv`)

The `csv` connector imports a CSV export of a bank, a card or a budgeting app. You describe the columns in
`sources.yaml`. You write no Python. It reads files only: no network and no secret.

Use it for:

- a bank or card that SimpleFIN does not reach, or a fallback when the feed is down;
- the CSV download of a US bank, card or payment app (presets: Chase, Bank of America, Venmo, PayPal...);
- a one-time move from an app such as Rocket Money, Mint, Monarch, YNAB or Copilot (presets);
- a CSV that an agent wrote from a web page, in a format that you fixed.

## Set up a step

```yaml
steps:
  - id: card-csv
    name: Card (CSV download)
    connector: csv
    schedule: daily
    feeds: [card-home]
    writes: ["home/sync/csv/*.beancount"]
    options:
      files: ["inbox/card/*.csv", "inbox/card/*.CSV"]   # from the repo root. Both cases: banks use both
      out: "home/sync/csv/{year}.beancount"
      rules: "home/rules/card.yaml"
      date_format: "%m/%d/%Y"                   # or a list, tried in order
      money_out: negative                       # the sign of money out in the amount column
      columns:
        date: Date
        amount: Amount
        description: Description
        balance: Balance                        # optional: the balance after the line
      accounts:
        default: {account: "Liabilities:Card:Example"}
```

The book must load the output files (`include "sync/csv/*.beancount"`) and open the accounts.

Each run reads every file that matches `files`. A line that the book has is skipped, so you can leave old files in the
folder, and two exports can overlap.

Keep the exports out of git: they hold account numbers and every line. `bookbot init` puts `inbox/` (and `data/`,
`exports/`, `downloads/`, `*.ofx`, `*.qfx`) in `.gitignore`. Check `git status` before a commit.

A glob is exact about case on macOS and Linux: `*.csv` does not read `Statement.CSV`. On Windows it does. Give both
cases, as above, and the step works on each system. A file in the folder of a glob that no glob reads
gets a `NOT READ` alert that names it, so a step never says "0 new" in silence. A PDF or an Excel file in the folder is
always named, also when the step found a CSV: bookbot does not read them, so download the same days as a CSV.

## Columns

| Key | What |
|---|---|
| `date` | The date of the line. Required. |
| `amount` | One signed amount. `money_out` says the sign of money out. |
| `debit`, `credit` | Two columns, money out and money in, in place of `amount`. |
| `direction` | A column that says in or out (for example `debit`/`credit`). The amount then has no sign. `out_values` lists the values for money out. |
| `description` | The bank text. A list: the first column with a value. |
| `payee` | A cleaner name, if the file has one. A list: the first column with a value. |
| `id` | A line id of the bank, if the file has one. |
| `account` | A column that names the account (an app export with many accounts). A list: the values are joined with ` - `. |
| `currency`, `balance`, `category`, `pending` | Optional. |

Other options: `delimiter` (one character), `decimal_comma` (`1.234,56`), `skip_lines` (lines before the header),
`header_starts_with` (the start of the header line: every line before the first line that starts with it is left
out, so a bank summary of any length is skipped; the case and delimiters or spaces at the start of the line do not
count), `header` (the column names of a file with no header row; a file that does start with those names is read
the same way), `encoding` (default `utf-8-sig`), `skip_when` (column: values that leave a line out; `"*"` is any
value, `""` an empty cell), `only_when` (column: values; a row whose cell is none of them is left out, for example
`{Status: [Completed]}`; `""` is an empty cell; a column of `only_when`, or of a `skip_when` for `""`, must be in
the file),
`currency` (default `USD`), `account_ref` (the account key when there is no account column; default `default`),
`since` and `until` (leave out lines outside these days), `max_file_mb` (default 20), `raw_keep_days` (default 90).

Amounts can look like `1,234.56`, `$-5.00`, `(12.00)`, `12.00-` or `- $12.50` (Venmo); with `decimal_comma: true`,
`1.234,56`. A grouping must be in threes, so `-12,50` in a step that reads a point decimal is a bad row, never an
amount 100 times too big. An exponent (`1e5`) or letters (`12.00 CR`) make a bad row too.

The `currency` column of a file wins. The `currency` of an `accounts` entry is for a line whose file gives none, and
`currency` (default `USD`) for the rest.

Rows that `skip_when` or `only_when` leave out are counted (`left_out` in the step report).

## Presets

A preset fills `columns`, `date_format`, the sign and, where the export needs them, `header_starts_with`, `header`,
`skip_when` and `only_when`. A key that you give wins over the preset (a `columns` key wins over that column of the
preset). An unknown preset is an error that lists every preset.

| Preset | Export | Account key | Payee | Sign and notes |
|---|---|---|---|---|
| `rocket-money` | Rocket Money transactions | `Institution Name - Account Name` | `Custom Name`, else `Name` | positive is money out |
| `mint` | Mint transactions | `Account Name` | `Description` (the bank text is `Original Description`) | `Transaction Type`: debit is money out |
| `apple-card` | Apple Card, Export Transactions | `default` | `Merchant` | positive is money out (a purchase); `Category` |
| `chase-card` | Chase credit card | `default` | none | negative is money out; date `Transaction Date`; `Category` |
| `chase-bank` | Chase checking or savings | `default` | none | negative is money out; date `Posting Date`; `Balance` |
| `bofa` | Bank of America checking or savings | `default` | none | negative is money out; the summary before the header and the "Beginning balance" row are left out; `Running Bal.` |
| `capital-one` | Capital One card | `default` | none | `Debit` (a purchase) and `Credit` (a payment) columns; `Category` |
| `amex` | American Express | `default` | none | positive is money out; `Category` |
| `citi` | Citi card | `default` | none | `Debit` and `Credit` columns; `Status` Pending is a pending line |
| `wells-fargo` | Wells Fargo, comma delimited | `default` | none | no header row (Date, Amount, *, Check Number, Description); negative is money out |
| `discover` | Discover card | `default` | none | positive is money out; date `Trans. Date`; `Category` |
| `venmo` | Venmo statement | `default` | none (`Note` is the text) | signed `+ $25.00` / `- $12.50`; id `ID`; title lines and the balance rows (no `ID`) skipped; `Status` Pending, Failed or Cancelled left out (a transfer to a bank, `Issued`, is a line) |
| `paypal` | PayPal activity | `default` | `Name` | `Net` (after the fee), signed; id `Transaction ID`; `Currency`; only `Status` Completed; `Balance Impact` Memo (an authorization) left out |
| `monarch` | Monarch Money transactions | `Account` | `Merchant` | negative is money out; text `Original Statement`; `Category` |
| `ynab` | YNAB register (Export plan) | `Account` | `Payee` | `Outflow` and `Inflow` columns (`$` allowed); `Category Group/Category`; dates month first or ISO (a day-first plan gives `date_format: "%d/%m/%Y"`) |
| `copilot` | Copilot Money transactions | `account` | `name` | positive is money out; `status` pending is a pending line; `category` |

The presets follow the column layout that each service exports today; the samples in the tests are invented. A
service can change its export: then the file gives a `CSV COLUMNS` alert, never a wrong line. Run a dry run on your
first export before a real run.

Notes on some exports:

- **Venmo**: a payment that a card or a bank paid does not change the Venmo balance, and it also comes on that card or
  bank. If the Venmo step maps the Venmo balance, keep such rows out, for example with
  `only_when: {"Funding Source": ["Venmo balance", ""]}` (check the values of your export).
- **Day order**: no preset lists both `%m/%d/%Y` and `%d/%m/%Y`: a date like 05/12 would then depend on the order.
  An export of the day first gives `date_format: "%d/%m/%Y"`.
- **YNAB, Monarch, Copilot**: a transfer between two of your accounts is a row in each account. Map only one side of
  it, or let a rule post both to one transfer account, so that it is not counted twice.
- **PayPal**: the rows of a currency conversion are lines in their own currency (the `Currency` column).
- **Wells Fargo**: some downloads use other columns; then give `columns` (and `header: []` when the file has a
  header row).

A move from an app is a one-time step. Set `schedule: manual`, and `until` to the day before your bank feed starts, so
that the two do not overlap.

```yaml
    options:
      preset: rocket-money
      files: ["inbox/rocket-money/*.csv", "inbox/rocket-money/*.CSV"]
      out: "home/history/{year}.beancount"
      until: 2026-10-15
      categories:                               # the category of the app -> a book account
        Groceries: Expenses:Food:Groceries
        Dining & Drinks: Expenses:Food:Dining
      accounts:
        "Example Bank - Rewards Card": {account: "Liabilities:Card:Example"}
      ignore_accounts: ["Example Bank - Old Card"]
```

A line whose category is in `categories` posts with the flag `*` and `rule: "category:<name>"`. A rule of the step
wins over the category. A line with no rule and no mapped category goes to `Expenses:Uncategorized` or
`Income:Uncategorized` with the flag `!`, and the step report lists it in `needs_decision`.

## Ids and duplicates

- The import-id is `csv:<account>/<id>`.
- `<id>` is the `id` column, or `sha256:` and 16 hex digits of the date, the amount cells and the description.
- An id of the `id` column is never shortened. A control character or a line separator in it becomes a space, and the
  id then ends with `~` and 8 hex digits, so that it cannot be equal to another id. A line that bookbot 0.6.0 booked
  with such an id is still known.
- The payee is not in the hash, so a payee that you rename in the app does not change the id. The sign options are
  not in it either.
- The n-th equal line in one file gets `-n`. Three equal charges on one day stay three, and the same three in a later
  export are the same three.
- The files of one run are merged by id. Two exports that overlap, dropped before the same run, give each line once.
- A bank that changes the text of a line gives a new id. If the old line is in the window and missing from the file,
  the step holds the new line as `possible-duplicate`.
- A CSV step does not find a line that another feed (for example SimpleFIN) already booked for the same account,
  because the ids differ. Do not run both feeds on the same days. Use `since` and `until`.

## Balances and pending lines

- With a `balance` column, the step takes the balance after the newest line of each account, less the lines of that
  day. It asserts this balance at the start of that day, only when the book agrees. Otherwise it writes an
  `observed-balance` entry and a `BALANCE DRIFT` alert. A line of the same day in a later export does not make the
  entry wrong.
- The order of the file (newest first or oldest first) is found from the dates.
- With a `pending` column, a line whose value is in `pending_values` (default `pending`) is not posted. It becomes a
  note when the step has `pending: file` and `pending_out`.

## Quote marks

In a CSV file, a text that holds a comma, a quote mark or a line end stands in quote marks, and a quote mark in it is
doubled: `"Bob ""Big"", Inc"`. One wrong mark can move the rest of a row, or of the file, into another cell. So bookbot
refuses the whole file (`CSV QUOTE`) when a wrong amount or a lost row is possible:

1. **A mark out of place.** A mark may open a cell at its start, be doubled in a quoted cell, or close that cell right
   before a comma or the end of the row. Any other mark is out of place, and so is a cell that is open at the end of
   the file. Four kinds do not refuse the file, because no comma can have moved:
   - a mark in the middle of a cell that does not start with one (`SIZE 5" PIPE`, but not `PIPE 5"`);
   - a text after a quoted part that has no comma in it (`"Joe" Smith`);
   - a text with no comma in one pair of marks after a space (`12/01/2026, "SHOP", 5.00`);
   - the same pair after an equals sign, as some banks write a text for Excel (`="0012"`).

   Such a cell keeps its marks and its equals sign: a text or an id is booked with them. They matter in a word that
   bookbot looks up:
   - **The name of a column.** When a name in the header is a column of the step only without its marks
     (`Descr"iption`, `="Description"`), the file is refused, because the cells of that column would be missing. This is
     so for each column and filter of the step, also an optional one.
   - **The cell of `direction` or `pending`.** A row with a mark there is in `BAD ROWS` and is not imported
     (`deb"it`, `="debit"`, also `"debit"` after a space).
   - **The cell of a filter** (`skip_when`, `only_when`). When the filter gives another answer without the marks
     (`Pend"ing`, `="Completed"`), the row is in `BAD ROWS` and is not imported.
   - **A date, an amount, a balance or a currency.** It is not valid with a mark, so the row is in `BAD ROWS`. With a
     mark in the cell of the account, the account is another one: map it, or see the `NOT MAPPED` alert.
2. **A row inside a text.** A line that starts inside a quoted cell has as many cells as the header or more, and a
   date in the right place that is in that quoted text. A header that goes over several lines, with a date in a later
   line, is the same. A memo of several lines is fine.
3. **Two amounts.** A row has fewer cells than the header, and it would be a full row with another date or amount if its
   quote marks were not there: `12/01/2026,"SHOP,1.00",99.00` in a file with a balance. A number such as `"1,418.77"` is
   clear, and so is `12/01/2026,-12.50,"Joe's Garage, Inc"`.
4. **More cells than the other rows.** A row has more cells than the file is wide, filled or empty. A comma may then
   stand in a text or in an amount with no quote marks: `12/02/2026,HOTEL,1,418.77` in a file with three columns.

How wide a file is, and what happens to each row:

| The row has | What bookbot does |
|---|---|
| more cells than the file is wide | It refuses the file (rule 4). |
| as many cells as the header, up to the width of the file | It imports the row. |
| fewer cells than the header | It imports the row with the last cells empty, but not when rule 3 applies. |

The width is the number of cells that more than half of the rows have, when that is as many as the header has or more.
Else it is the number of cells of the header line. Empty cells count, blank lines do not, and empty names at the end of
the header are no columns. So a file in which each row ends with a comma, or has a cell with no column, is imported.

Compare the line that the alert names with the bank, and do what the alert says. Do not only take a quote mark out:
that can turn a refused amount into a wrong one.

One wrong mark, added or lost, never moves a cell in silence: bookbot refuses the file, names the row in `BAD ROWS`, or
reads each cell in its right place. But the mark itself can stay in a cell:

- **In a text or an id.** `SH"OP` is booked with that text. The id of the line is not the one that it has in the right
  file, so when you import the right file later, it books that line again. Look for two lines with the same day and
  amount whose texts or ids differ only by a quote mark. Take the file with the mark out of the folder, and delete the
  line with the mark.
- **In a category.** `Fo"od` is another category than `Food`, so the line waits for your decision.

Three more things cannot be seen in the file, and bookbot imports what the file says:

- **Marks in place by chance.** When a mark moved to the other side of a comma, or two or more marks are wrong, each
  mark can be in place by chance. Then the file is a right CSV file that says something else. The bank wrote
  `"1,418.77"` in this file. The second mark moved, so it books 1.00 for the hotel:

  ```text
  Date,Description,Amount,Memo
  12/01/2026,SHOP,5.00,
  12/02/2026,HOTEL,"1",418.77
  ```

- **Most rows are too wide.** When more than half of the rows have the same cell too many, that is the width of the
  file. The only row of a file always sets its width, so `12/02/2026,HOTEL,1,418.77` alone under three columns books
  1.00.
- **A comma with no quote marks in a row that leaves out its last cells.** The row is then no wider than the others.
  This file books 1.00 for the hotel, not 1,418.77:

  ```text
  Date,Description,Amount,Memo
  12/01/2026,SHOP,5.00
  12/02/2026,HOTEL,1,418.77
  ```

So compare the new balance with the bank after an import.

## Alerts

- `CSV COLUMNS`: a file has no column of `columns`, or no header line that starts with `header_starts_with`.
  Check the header, `skip_lines` and the preset.
- `CSV QUOTE`: the quote marks (`"`) of the file are wrong, or its rows can be read in two ways. See "Quote marks". The
  alert names the file and the line. No line of that file is imported; the other files are.
- `BAD ROWS`: rows with no valid date or amount, or with cells missing or moved, with their line numbers. The other rows
  are imported. A row with a quote mark in its `direction` or `pending` cell is one too, and so is a row for which
  `skip_when` or `only_when` gives another answer without the quote marks. A row that a filter leaves out is named here
  too when it has fewer cells than the header.
- `FUTURE DATE`: lines dated more than 60 days after today. Check `date_format`.
- `NOT MAPPED`: an account key that is not in `accounts` or `ignore_accounts`.
- `FILE TOO BIG`: a file over `max_file_mb`.
- `NOT READ`: a file in the folder of a glob that no glob reads. A name in another case (`Statement.CSV` for `*.csv`)
  is always named, with the glob to add (not on Windows, where the glob reads it). A PDF,
  an Excel file and a bank file directly in `inbox/` are always named too.
  Any other file is named only when the step read no file.

The text of each file is saved in the snapshot (`.ingest/raw/<step>/`, mode 0600, not in git). A replay needs no file.
