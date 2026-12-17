# QIF files (`qif`)

The `qif` connector imports QIF files (Quicken Interchange Format): the export of Quicken, Microsoft Money, GnuCash,
many older bank sites and some budgeting apps. It reads files only: no network, no secret, no extra package. It is on
by default.

Use it for:

- a move from Quicken or Microsoft Money, with the history and its categories;
- a bank that offers QIF but no OFX or CSV download.

## Set up a step

```yaml
steps:
  - id: quicken
    name: Quicken history
    connector: qif
    schedule: manual
    feeds: [qif-home]
    writes: ["home/history/*.beancount"]
    options:
      files: ["inbox/qif/*.qif", "inbox/qif/*.QIF"]
      out: "home/history/{year}.beancount"
      until: 2026-10-15                          # the day before a bank feed starts
      accounts:
        Checking: {account: "Assets:Bank:Checking"}
        "Rewards Card": {account: "Liabilities:Card:Rewards"}
      categories:                                # the category of Quicken -> a book account
        "Food:Groceries": Expenses:Food:Groceries
        "Housing:Rent": Expenses:Housing:Rent
        "[Checking]": Equity:Opening-Balances    # the opening balance of Checking (see Transfers)
      transfer_account: "Assets:Transfers:Internal"  # both sides of a transfer between your accounts meet here
```

The book must load the output files and open the accounts. Keep the exports out of git; `bookbot init` marks
`*.qif -text` in `.gitattributes`, so a committed file keeps its bytes.

## What it reads

- The lists `!Type:Bank`, `!Type:CCard`, `!Type:Cash`, `!Type:Oth A` and `!Type:Oth L`.
- `!Account` blocks: a file of many accounts names each account before its lines. The account key (for `accounts`) is
  that name. The account list between `!Option:AutoSwitch` and `!Clear:AutoSwitch` names no current account. A file
  with no `!Account` block is of `account_ref` (default `default`).
- A record (or an `!Account` block) with no `^` before the next `!` header still counts.
- An investment list (`!Type:Invst`) gives an alert: use another importer for it. Lists of categories, classes,
  memorized lines, securities and prices are left out.

The fields of a line:

| Field | What |
|---|---|
| `D` | The date, month first: `12/1'26` or `1/ 5' 6` (an apostrophe: 2000 and after), `12/01/2026`, `12/1/26` (under 70: 2000 and after), `2026-12-01`, spaces allowed. A file of the day first gives `date_format` (`"%d/%m/%Y"`). |
| `T` (or `U`) | The amount, signed: `-1,234.56`, `$12.00`; with `decimal_comma: true`, `-1.234,56`. |
| `P` | The payee. |
| `M` | The memo. With a payee, the memo is the narration. |
| `L` | The category. `Food:Groceries/Trip` is the category `Food:Groceries` (the class is left out). `[Savings]` is a transfer, kept as written. |
| `N` | A check or reference number. It is part of the import-id (not written as metadata). |
| `C` | Cleared: `*` or `c` (cleared), `X` or `R` (reconciled). Read, not written to the ledger. |
| `S`, `E`, `$` | A split: its category, memo and amount. |
| `^` | The end of the line. |

## Categories and transfers

- A category in `categories` (the case does not count) posts the line to that account with `rule: "category:<name>"`.
- A transfer between two accounts of the step (`[Savings]` in Checking, and `[Checking]` in Savings) is a line in each
  account. Each side posts to `transfer_account` (a clearing account such as `Assets:Transfers:Internal`), and the two
  cancel there: Checking goes down by 250 and Savings up by 250, never 500.
- A `categories` entry that sends a transfer straight to an account of the step (`"[Savings]": Assets:Bank:Savings`
  while Savings is in `accounts`) would count it twice: the options refuse it. A line that meets one anyway (an entry
  of a mappings file) waits with the flag `!` and a `QIF TRANSFER` alert.
- A transfer to an account that the step does not import (`[Brokerage]`, with no Brokerage in `accounts`) takes its
  `categories` entry, else `transfer_account`. Then the clearing account keeps that side until the other side is
  booked.
- A transfer to the line's own account (`[Checking]` in Checking) is Quicken's opening balance. It never goes to
  `transfer_account`, where it would never cancel. Map it in `categories` to an equity account
  (`"[Checking]": Equity:Opening-Balances`); else it waits with the flag `!` and a `QIF OPENING` alert. That entry
  applies to the opening balance only: `[Checking]` in Savings is still a transfer.
- A rule of the step wins over all of these. A line with no rule and no account goes to `Expenses:Uncategorized` or
  `Income:Uncategorized` with the flag `!`, and keeps its Quicken category as metadata for the person who decides.

## Splits

A line with splits whose amounts add up to its amount posts one entry for each split, with the category and memo of
that split; the import-id ends with `/s1`, `/s2`, .... One split is the line itself (with the split's category).
Splits that do not add up give a `QIF SPLIT` alert, and the line posts as one entry of its whole amount, to decide: no
money is dropped.

## Ids and duplicates

- The import-id is `qif:<account>/sha256:<16 hex digits>` of the date, the amount, the check number and the payee
  (or the memo when there is no payee).
- The n-th equal line of one file gets `-n`. The files of one run are merged by id, so two overlapping exports give
  each line once, and a second run of the same file adds nothing.
- The id and the account name are made as bookbot 0.6.0 made them, also when the text that you see is cleaned in another
  way.

## Dates of the day first

With no `date_format`, the dates are read month first. A file in which any date starts with a number over 12
(`25/12/2026`) writes the day first, so the whole file is refused with a `QIF DATE` alert that names
`date_format: "%d/%m/%Y"`: no line of it is read with its month and day swapped. A day-first file whose days are all 12
or less cannot be told apart: give `date_format` for every file of such an export.

## Amounts

`-1,234.56`, `$12.00`, `(12.00)`. A grouping must be in threes, so `-12,50` or `1.234,56` is a bad line, never an
amount 100 times too big; give `decimal_comma: true` for a file that writes `-1.234,56`. An exponent (`1e5`) or
letters (`12.00 CR`) are a bad line too.

Other options: `currency` (default `USD`), `invert_sign` (a file that writes money out as positive), `since` and
`until`, `encoding` (default `utf-8-sig`; a file that is not UTF-8 is read as cp1252), `max_file_mb` (default 20),
`raw_keep_days` (default 90), and the shared options (`rules`, `mappings`, `ignore_accounts`, ...).

## Alerts

- `BAD ROWS`: lines with no valid date or amount, with their line numbers. The other lines are imported.
- `QIF SPLIT`: splits that do not add up, or a split with no valid amount.
- `QIF DATE`: a file of the day first, with no `date_format`. It was not read.
- `QIF TRANSFER`: a transfer that a mappings entry sends straight to an account of the step. Its lines wait.
- `QIF OPENING`: an opening balance (a transfer to its own account) with no `categories` entry. It waits.
- `QIF`: a file with no list of lines, or with an investment list.
- `NOT MAPPED`, `FILE TOO BIG`, `FUTURE DATE`, `NOT READ`: as for `csv`.
