# OFX and QFX files (`ofx`)

The `ofx` connector imports the OFX, QFX or QBO file that most banks and card issuers let you download ("Quicken",
"Money" or "Web Connect" format). It reads files only: no network, no secret and no extra package.

It reads bank statements and card statements, in OFX 1 (SGML) and OFX 2 (XML). An investment statement gives an
alert: use a beangulp importer for lots and trades.

This connector does not log in to the bank (OFX Direct Connect). Direct Connect stores your bank password, and banks
are turning it off.

## Set up a step

```yaml
steps:
  - id: ofx
    name: Bank downloads (OFX)
    connector: ofx
    schedule: daily
    feeds: [ofx-home]
    writes: ["home/sync/ofx/*.beancount"]
    options:
      files: ["inbox/ofx/*.ofx", "inbox/ofx/*.qfx", "inbox/ofx/*.OFX", "inbox/ofx/*.QFX"]
      out: "home/sync/ofx/{year}.beancount"
      rules: "home/rules/bank.yaml"
      accounts:
        checking-1234: {account: "Assets:Bank:Checking"}
        card-9876: {account: "Liabilities:Card:Example"}
```

Run the step once with no `accounts`. Each statement in the folder gives a `NOT MAPPED` alert with its account key.

## Account keys

The key is the account type and the last 4 characters of the account number: `checking-1234`, `savings-5678`,
`card-9876`. So the full number is not in `sources.yaml` or in the ledger. If two accounts have the same key, set
`account_digits` to a larger number (`0` uses the whole number).

## Ids and duplicates

- The import-id is `ofx:<account>/<FITID>`. The bank gives each line a FITID, and the FITID does not change between
  downloads. So overlapping downloads give no duplicate.
- The same FITID twice in one statement with the same date, amount and text is one line.
- The same FITID on two different lines gets `-2` and an alert.
- A bank that changes its FITIDs is rare. For it, set `id: hash`: the id is then `sha256:` and 16 hex digits of the
  date, the amount and the text, with `-n` for the n-th equal line.
- The key, the FITID and the text of the hash are made as bookbot 0.6.0 made them, also when the text that you see is
  cleaned in another way. So a file that you imported before adds nothing.

## What a line looks like

- Date: `DTPOSTED`. `DTUSER` (the day of the purchase) becomes `transacted:` when it differs.
- Amount: `TRNAMT`. OFX gives money out as negative, for cards too, so `invert` is not needed.
- Text: `NAME` (or `PAYEE/NAME`) and `MEMO`.
- The rules of the step choose the other account. A line that no rule matches gets the flag `!` and goes to
  `needs_decision`.

## Balances

`LEDGERBAL` is the balance at `DTASOF`. The step asserts it at the start of that day: the balance less the lines of
that day in the file. A line of that day that comes in a later download does not make the entry wrong. The entry is
written only when the book agrees. Otherwise the step writes an `observed-balance` entry and a `BALANCE DRIFT` alert.

## Alerts

- `NOT MAPPED`: a statement whose account key is not in `accounts` or `ignore_accounts`.
- `OFX: ... the bank says ...`: a `STATUS` with a code that is not 0.
- `FUTURE DATE`: lines or a balance dated more than 60 days after today. They were not imported.
- `NOT READ`: a PDF, an Excel file or a file in another case in the folder, as for `csv`.
- `OFX: ... is not an OFX file`, `... has an investment statement`, `... FITID ... is on two different lines`.

Other options: `max_file_mb` (default 20), `raw_keep_days` (default 90). The text of each file is saved in the
snapshot (`.ingest/raw/<step>/`, mode 0600, not in git), so a replay needs no file.
