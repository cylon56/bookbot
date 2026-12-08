# CSV files (`csv`)

The `csv` connector imports a CSV export of a bank, a card or a budgeting app. You describe the columns in
`sources.yaml`. You write no Python. It reads files only: no network and no secret.

Use it for:

- a bank or card that SimpleFIN does not reach, or a fallback when the feed is down;
- a one-time move from an app such as Rocket Money or Mint (presets);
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

A glob is exact about case: `*.csv` does not read `Statement.CSV`. A file in the folder of a glob that no glob reads
gets a `NOT READ` alert that names it, so a step never says "0 new" in silence.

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
`encoding` (default `utf-8-sig`), `skip_when` (column: values that leave a line out; `"*"` is any value),
`currency` (default `USD`), `account_ref` (the account key when there is no account column; default `default`),
`since` and `until` (leave out lines outside these days), `max_file_mb` (default 20), `raw_keep_days` (default 90).

Amounts can look like `1,234.56`, `$-5.00`, `(12.00)` or `12.00-`.

## Presets

`preset: rocket-money` or `preset: mint` fills `columns`, `date_format` and the sign. A key that you give wins over the
preset.

| Preset | Account key | Payee | Sign |
|---|---|---|---|
| `rocket-money` | `Institution Name - Account Name` | `Custom Name`, else `Name` | positive is money out |
| `mint` | `Account Name` | `Description` (the bank text is `Original Description`) | `Transaction Type`: debit is money out |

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

## Alerts

- `CSV COLUMNS`: a file has no column of `columns`. Check the header and `skip_lines`.
- `BAD ROWS`: rows with no valid date or amount, with their line numbers. The other rows are imported.
- `NOT MAPPED`: an account key that is not in `accounts` or `ignore_accounts`.
- `FILE TOO BIG`: a file over `max_file_mb`.
- `NOT READ`: a file in the folder of a glob that no glob reads. A name in another case (`Statement.CSV` for `*.csv`)
  is always named, with the glob to add. Any other file is named only when the step read no file.

The text of each file is saved in the snapshot (`.ingest/raw/<step>/`, mode 0600, not in git). A replay needs no file.
