# Connectors

A connector fetches lines for a step of the pipeline: from a bank feed, from files that a person drops in a folder, or
from a public API. bookbot has six connectors. Each one is in a plugin that bookbot ships (see `docs/plugins.md`):

| Connector | What it reads | Secret | On by default | Page |
|---|---|---|---|---|
| `simplefin` | Banks and cards, through a SimpleFIN server (SimpleFIN Bridge). | the access URL | yes | this page |
| `csv` | CSV exports of a bank, a card or an app. Presets for Chase, Bank of America, Capital One, Amex, Citi, Wells Fargo, Discover, Apple Card, Venmo, PayPal, Rocket Money, Mint, Monarch, YNAB and Copilot. | none | yes | [csv](connectors/csv.md) |
| `ofx` | OFX and QFX statement files of a bank or a card. | none | yes | [ofx](connectors/ofx.md) |
| `qif` | QIF files of Quicken, Microsoft Money, GnuCash and many banks, with splits. | none | yes | [qif](connectors/qif.md) |
| `evm` | Public wallets on Ethereum and other EVM chains. Experimental. | Etherscan key | no | [evm](connectors/evm.md) |
| `prices` | Daily exchange rates of the European Central Bank (through Frankfurter), as `price` entries. No stock prices. | none | no | [prices](connectors/prices.md) |

A plugin that is on by default needs no line in `books.yaml`; `plugins: {csv: {enabled: false}}` turns one off. These
plugins have all the surfaces of their manifests, so the operations of `simplefin` are MCP tools and Fava endpoints
too; `plugins: {simplefin: {surfaces: [cli]}}` narrows them. (A plugin of another package gets only `[cli]` by
default: see `plugins.md`.) `evm` is experimental, and `prices` sends the names of your currencies to a public
service, so each is off until `books.yaml` lists it:

```yaml
plugins:
  evm: {}
  prices: {}
```

A step that names a connector whose plugin is off fails when `sources.yaml` loads, with a message that says what to
add. All six use only the Python standard library. This page tells how a connector step runs, how to set up
`simplefin`, and what ships where.

## How a connector step runs

A step names a connector in place of a command:

```yaml
steps:
  - id: bank
    name: Banks and cards (SimpleFIN)
    connector: simplefin
    secret: keychain:bookbot-simplefin       # The access URL. Never the value.
    windowed: true
    window: {days: 14, margin: 7, catch_up_max: 90}   # days: 14 is the default of a simplefin step
    timeout: 180
    feeds: [bank-home]
    profile: auto-post                       # or staged: every line gets the flag "!"
    writes: ["home/sync/simplefin/*.beancount"]
    options:
      out: "home/sync/simplefin/{year}.beancount"
      rules: "home/rules/simplefin.yaml"
      accounts:
        "ACT-0001": {account: "Assets:Bank:Checking"}
        "ACT-0002": {account: "Liabilities:Card:Example"}
      ignore_accounts: ["ACT-0003"]
sources:
  - id: bank-home
    name: Banks and cards
    book: home
    files: ["home/sync/simplefin/*.beancount"]
    schedule: daily
    stale_days: 4
```

The runner runs the step as a command: `python -m bookbot.connectors.run --root ROOT --step bank --days N`. So a
connector step has the same contract as any other step: one retry, the timeout, the checks, the undo and the commit.
The connector process reads the secret itself. The secret is never in argv, in the output or in a file of the repo.

The days: a daily run asks for the last `window.days` days. A `simplefin` step that does not set `window.days` asks
for **14 days**. Each line is then in about 14 answers, so a line that the bank posts late, with an older date, still
comes in, and the ledger keeps each one once (by its `import-id`). After an outage the runner asks for the days since
the last good run plus `margin`, at most `catch_up_max` (90). The connector splits a long window into requests of at
most `chunk_days` (45) days. The SimpleFIN Bridge refuses a request over 45 days (since December 2026; it was 90), so
45 is also the most that `chunk_days` can be. The last request has no end date and reaches to now, so it counts too:
it starts less than 45 days ago. A 90-day catch-up is three requests.

The retry: when the connector command fails, the runner runs it once more with `--reuse-since`. If the first try
fetched and saved a good answer before it failed (for example on a `writes` glob or a book that does not load), the
retry posts that saved answer again and asks the server nothing. So a retry never spends the request budget twice.

A file connector (`csv`, `ofx`, `qif`) needs no `secret`. It reads the files that match its `files` globs. It makes no
request.

Each run:

1. Fetch. The raw answers (or the text of the files) are saved in `.ingest/raw/<step>/` (mode 0600, not in git). They
   hold no credential. Saved answers older than `raw_keep_days` (90) are deleted.
2. Normalize. Each line becomes a neutral record with an `import-id`: `<connector>:<account>/<line id>`, for example
   `simplefin:<account id>/<line id>`.
3. Post. A line whose `import-id` is in the book is skipped. A new line gets the account of the first rule that
   matches it. A line that no rule matches goes to `unmatched_out` or `unmatched_in` with the flag `!`, and the step
   report lists it in `needs_decision`. A step with the profile `staged` lists each of its lines there, because each one
   has the flag `!`. The list has at most 50 items. `waiting_total` beside it is the true number of lines that wait, and
   each summary uses it. The saved answer of step 1 has every line, also those that the list has no room for. A line or
   a balance dated more than 60 days after today is not posted.
4. Write. New entries go to the end of the file of their year. The step writes only files that match its `writes`,
   and only files that the book loads.

The ledger is the state. There is no side database. A run on another machine gives no duplicate.

A rule with `payee_exact` compares the whole payee of a line. When the bank gives no payee, it compares the narration:
the text that you see as the payee. A narration never stands in for a payee that is there. The texts that a connector
writes when the bank gives nothing (`(no description)`, `QIF entry`) never match, because lines with nothing in common
have them. `rules.add` writes such a rule and counts the entries in the same way. Its target is an open category, or an
open `Assets:Transfers:...` account for a card payment.

With `accounts`, a rule of `rules.add` takes only the lines of those bank or card accounts. One payee can then have a
rule for each card:

```
bookbot rules.add --payee "Corner Market" --account Expenses:Groceries --accounts Assets:Bank:Checking
bookbot rules.add --payee "Corner Market" --account Expenses:Hobbies --accounts Liabilities:Card:Example
```

Two rules for one payee must not share an account. bookbot refuses the second one and names the first.

When a run ends with a failed check or a failed commit, every file that it changed goes back and the next run reads the
same lines. A file that had changes of yours before the run has the same bytes after it.

## Add a bank with sources.add

`sources.add` adds a bank or card without a hand edit of `sources.yaml`, also in a locked household
(`bookbot mcp lock-household`). The owner puts a file of the bank in a folder of `inbox/`, and the agent proposes:

```
bookbot sources.add --json '{"step": "chase-card", "name": "Chase card", "connector": "csv", "preset": "chase-card",
                             "folder": "chase card", "account": "Liabilities:CreditCard"}'           # a dry run
```

Inputs, and nothing else: `book`, `step` (2 to 40 lowercase letters, digits and single dashes), `name` (letters,
digits, spaces and `& ' . , ( ) + - /`), `connector` (`csv`, `ofx` or `qif`), `preset` (csv only, a name of the
presets), `folder` (one folder directly in `inbox/`: ASCII letters, digits, single spaces, `_` or `-`), `account` (an
open Assets or Liabilities account, not a transfer or cash account), `since` (csv and qif: the first day; default: the
day the account opens, after the locked periods) and `account_key` (ofx only: a key that `connectors.peek` shows for a
file in the folder). No step id, folder or name may hold 5 digits in a row: never an account number.

bookbot writes the rest: the files of the folder (`*.csv` and `*.CSV`; `*.qif`; or the OFX, QFX and QBO endings),
`out` and `writes` in `<ledger_dir>/imports/<step>-{year}.beancount`, the rules and the mappings file of the book,
`account_ref` (the step id, so that the import-ids of two banks never meet), the currency of the account, and the
matching source with `schedule: manual`. A preset of an app export that names its own accounts (`rocket-money`,
`mint`, `monarch`, `ynab`, `copilot`) needs a file in the folder that names exactly one account: that name is the key
of the account map. Several accounts in one export are a setup task.

The dry run says which bank goes to which account, what `connectors.peek` found in the folder, and how many lines a
first import adds, with the money out and the money in, so a preset that reads the sign the wrong way shows. It
refuses an id that exists (case does not count), a folder that another step reads (also by a wider glob such as
`inbox/**`, or a command that names the folder), a second step of the same connector and preset for the same account,
an account key that another step uses, and a `sources.yaml` with changes that are not committed or in a form that it
cannot edit safely (anchors, tags, flow lists with items, keys twice, more than one document, mixed line ends). It
warns when another kind of step feeds the same account: two sources of the same days give each line twice.

A real run (`--no-dry-run`; over MCP the owner types SOURCE) takes the ledger lock, makes the folder when it is
missing, writes `sources.yaml`, runs `check.all` and commits `sources.yaml` only. A failure puts the file back and
takes away the folder that it made. Then import as usual: `pipeline.execute --only <step>`. Changing or removing a
step, `changes.undo` of the commit, and a CSV that no preset reads stay setup tasks.

In the browser, **Add a bank file** on the page Data & Connections does the same with a file that you drop there
(`docs/dashboards.md`). You give the name and the account, and the server makes the step id and the folder.

## Data mappings: a file the owner can change

The `accounts`, `categories` (csv and qif) and `ignore_accounts` of a step can also come from a data-only mappings file, so
that the owner (or an agent, with the owner's word) can say "this bank account is my checking account" or "this
category is groceries" without a change of `sources.yaml`, which is code. The step names the file with the option
`mappings` (a `.yaml` path inside the repo, from its root):

```yaml
    options:
      files: ["inbox/card/*.csv"]
      out: "books/personal/imports/{year}.beancount"
      mappings: books/personal/rules/mappings.yaml
```

```yaml
# books/personal/rules/mappings.yaml
steps:
  card:                                     # the id of the step
    accounts:
      "Example Checking": Assets:Bank:Checking     # or {account: Assets:Bank:Checking}
    categories:
      Groceries: Expenses:Food:Groceries
    ignore_accounts: ["Old Savings"]
```

The file holds these three keys under each step id and nothing else: every other key (`run`, `command`, `connector`,
`files`, `out`, `secret`, `url`, `host`, `format`, `rules`, `since`, `until`, ...) is refused, and so is a label with a
line break, a control or an invisible character, an account that is not an `Assets` or `Liabilities` account
(`accounts`), and one that is not an `Expenses` or `Income` account or is an Uncategorized one (`categories`). At run
time the entry of the step is merged into its options: the inline options win (an account label that `sources.yaml`
maps, with the same text, or a category that it maps, in any case, keeps its inline target: only categories ignore
case), and the ignore lists are joined. No file yet, or no entry for the step: the inline options alone. A file that is
not valid, or a path that leads out of the repo (a link), stops the step with an error that names it. `categories` apply
to a `csv` or a `qif` step only (in another step, they stop the step with an error).

```
bookbot mapping.list                                       # inline and file mappings of each connector step
bookbot mapping.set --json '{"step": "card", "categories": {"Groceries": "Expenses:Food:Groceries"}}'   # a dry run
bookbot mapping.set --json '{"step": "card", "accounts": {"Example Checking": "Assets:Bank:Checking"},
                             "ignore_accounts": ["Old Savings"]}' --no-dry-run --commit
```

`mapping.set` writes only the mappings file of the step, and only in `<ledger_dir>/rules/` of the book that the
step posts into (its `book` option, or the book of the sources it feeds; with no `book` given it takes that one, and a
`book` of another book is refused) (with no
`mappings` option, `<ledger_dir>/rules/mappings.yaml`, and a warning that the step does not read it until its
options name it). Each target must be an open account of the book. An empty value removes a mapping;
`unignore_accounts` takes labels off the skip list. A label that `sources.yaml` maps inline is refused (change it
there, by review). Its dry run lists each change in plain words, each label in JSON quotes
(`Category "Groceries" -> Expenses:Food:Groceries`, `Ignore account: "Old Savings"`); a label with `<<<` or `>>>` is
refused; the first line of the MCP question is bookbot's own ("update data mappings in
<file>"). A real write holds the ledger lock, reads the file back, runs `check.all`, and puts the file back when a
check fails; with `commit` it commits that file only. On MCP and on the api surface it needs the word MAPPING. The
file is rewritten in a fixed form (sorted, no comments). It is a data file of the book, so `changes.undo` can undo
it.

## Look at a file before a step reads it

`connectors.peek` (MCP tool `connectors_peek`, the "Inspect export file" button of the Bookbot page) reads a bank
export file, or a folder of them, and says what it is. It writes nothing and needs no step:

```sh
bookbot connectors.peek --path inbox/card/december.csv
bookbot connectors.peek --path inbox                 # each export file under inbox/, at most 20
```

For each file: `kind` (`csv`, `ofx`, `qif`, `pdf` or `unknown`), `encoding`, `rows` (the lines), `date_min` and
`date_max` (the first and the last day of the lines), and `notes` (what to do: download again, or set `encoding`,
`date_format` or `delimiter` in the step). A PDF and an Excel file (`.xlsx`, `.xls`, of the kind `unknown`) are named
and never opened, with the advice to download a CSV. Two notes say what an import would refuse: `CSV QUOTE` (a quote
mark that is wrong or a row that can be read in two ways, with the line) and `FUTURE DATE` (days more than 60 days
after today).

- **CSV:** `columns` (the header names), `has_header` and `suggested_presets`: the presets with which the csv connector
  itself reads the first 300 lines, never a guess by the names; one pass with the best preset then counts the whole
  file. A header row that no preset knows is shown only when each name is a short label (no number, date, amount,
  `@`, `:` or `<`) and a later row of the same width has a date or an amount; else `has_header` is false and no cell
  of the first row comes out. Names are cleaned (no control, hidden or `<` `>` character), a name with five digits
  in a row or with the words of an instruction is shown as `(name hidden)`, and so is a name that the preset does not
  know and that is not such a short label. The names are cut (80 characters each, 64 names, 2000 characters in all).
  `wells-fargo` (no header row) is suggested only for a first row of its exact five-column shape.
- **OFX, QFX, QBO:** `account_keys` are the keys of the ofx connector (`checking-9876`, `card-4321`), only of a known
  account type (`checking`, `savings`, `moneymrkt`, `creditline`, `cd`, `card`, `bank`); another type is left out
  with a note, and the dry run names it in a `NOT MAPPED` alert.
- **QIF:** `account_keys` are the list types (`Bank`, `CCard`, `Cash`, `Oth A`, `Oth L`), never the account names. A
  file that writes the day first (`15/01/2026`) is read that way, with a note to set `date_format: "%d/%m/%Y"`.

It never gives a cell of a line: no payee, memo, amount, total, balance, account number, user name or bank message.
It reads files of the repo only, and bank exports only: the path is relative to the repo root, with `/` (on Windows a
`\` is a separator too, and the result shows `/`); an absolute path, `~`, `..`, a drive, a `:` and a null byte are
refused; a hidden file or folder (`.env`, `.git`, `.ingest`) is refused; a link or a Windows junction must lead to an
export file of the repo; a file must end in `.csv`, `.ofx`, `.qfx`, `.qbo` or `.qif`, be a regular file and
be at most 20 MB (`MAX_FILE_BYTES`). A folder scan skips hidden names and links, and reads at most 40 MB in all
(`MAX_SCAN_BYTES`). So a locked household session may call it with no question (`bookbot mcp lock-household`
pre-approves it).

## A dry run checks what it would write

A dry run (`python -m bookbot.connectors.run ... --dry-run`, `simplefin.replay`, `simplefin.remap`) writes nothing.
It still checks the new text: it makes a temporary copy of the repo with the new entries and runs the built-in checks
of the book there (load and `bean-check` errors, the locks, the snapshot). The command checks of `books.yaml` do not
run.

- The step report has `would_fail`: `false` when the checks pass, `true` when they fail. Then it also has
  `check_errors` and a `WOULD FAIL` alert: a real run would fail `check.all` and be undone.
- `python -m bookbot.connectors.run --dry-run` exits 1 when the checks would fail. `simplefin.replay` and
  `simplefin.remap` give `ok: false`, `would_fail: true` and `check_errors`.
- The copy is a folder in the temporary folder of the system. It has a link to each file of the repo, and a real
  file for each file that the step would change. `.git`, the state folder (`.ingest`) and Beancount's pickle caches
  stay out. The folder is removed at the end, also after an error. A real file is never opened for writing.
- A real run is not checked twice: the runner (or the operation) runs `check.all` after the write and undoes the
  files if a check fails, as before.

A dry run of the pipeline shows the lines. `bookbot pipeline.execute --only <step>` (a dry run by default; the MCP tool
`pipeline_execute` with `dry_run: true`) runs this dry run for each due step whose connector reads local files (`csv`,
`ofx`, `qif`). It keeps no snapshot. The result has:

- `summary`: what a real run would do, in plain words. For example: "Dry run: nothing changed. A real run would run
  rocket-money, then the checks, then commit if they pass. rocket-money (csv): would add 19 new lines to
  books/personal/imports/2026.beancount; 2 lines wait for your decision (flag !); the checks pass on a copy with
  them."
- `previews`: for each of those steps, `new`, `files`, `new_lines` (the start of the text, at most 6000 characters),
  `waits` (all the lines that would wait), `alerts`, `would_fail` and `check_errors`. `ok` is
  false when a step would fail.
- A step that fetches from the network (SimpleFIN, evm, prices) or runs a command is not run in a dry run: the summary says
  so.

The step report of a connector has `summary` too, and a dry run has `new_lines`.

## Balances

Each connector gives the balance that the service or the file reports. The step asserts it at the **start of the
balance day**: the balance less the lines of that day that it holds. Beancount checks a `balance` entry at the start of
its day, so a line of that day that comes in a later run (a bank that posts late, a CSV exported at noon) does not make
the entry wrong.

- A `balance` entry is written only when the book already agrees, to the last digit of the reported amount.
- Otherwise the step writes an `observed-balance` entry and a `BALANCE DRIFT` alert. The checks still pass.
- The book balance is per account and currency. An account with two currencies gets two checks. As in Beancount,
  it counts the sub-accounts of the account, and both legs of each new line (a rule can book a line to another
  account of the step).
- An account with a pending line gets no balance entry that run.
- At most one entry for an account in `balance_every_days` (7).

### A late line

A feed can bring a line late, dated before a `balance` entry that the book has already, for example a balance from a
statement or a crypto snapshot. Posting the line changes that balance, and `check.all` fails on it.

- Before it writes, the step checks each new line and its other account. A line dated before a `balance` entry of the
  book on one of its two accounts (or a parent account), in the same currency, gives a `LATE LINE` alert: the account,
  the date, the text and the amount of the line, and the date of the balance entry. The step report lists it in
  `late_lines`. A `pad` between the balance entry before and that one takes the change: no alert.
- If `check.all` then fails on that balance (the runner, `simplefin.replay`, or the check of a dry run), a `LIKELY
  CAUSE` alert of the step names the line and says what to do: a rule that books the line to another account (when
  the balance is on its other account); a decision on the line (post it by hand, or add `custom "import-ignore"
  "<import-id>"`); or a check of the source of the balance. The run is undone as before.
- bookbot does not change the book to make the balance hold. A person decides.

## The book

The main file of the book must include the generated files and open the accounts:

```beancount
include "sync/simplefin/*.beancount"

2026-01-01 open Liabilities:Card:Example USD
2026-01-01 open Expenses:Uncategorized USD
2026-01-01 open Income:Uncategorized USD
```

A mapped account that is not open is an alert, and its lines wait. A line dated before the `open` of one of its
two accounts (or after its `close`) waits too, with a `NOT OPEN` alert that names the date. The other lines are
posted.

## Set up SimpleFIN

1. Connect the banks at the SimpleFIN server (for example SimpleFIN Bridge). Make a setup token for bookbot.
2. Claim the token. Paste it at the prompt. Do not put it in an argument: argv is in the shell history.

   ```sh
   bookbot simplefin.claim --step bank            # A dry run: it checks the token and sends nothing.
   bookbot simplefin.claim --step bank --no-dry-run
   ```

   The access URL goes to the keychain at the `secret` of the step. A token works one time only. If the server
   refuses the token (HTTP 403), someone may have claimed it first: revoke it at the server. If the message says that
   the site blocked this program, the server never saw the token: keep the token, do not make another one, and try
   again later or from another network. An access URL that
   another tool stored already can stay where it is: `secret: keychain:SERVICE/ACCOUNT` (on macOS the service and
   the account of the item). Skip the claim then.
3. List the accounts and copy their ids to `options.accounts`:

   ```sh
   bookbot simplefin.fetch_accounts --step bank   # One request (no lines). Command line only.
   bookbot simplefin.fetch --step bank            # Fetch, save raw snapshot (0600) and preview dry run. No booking.
   bookbot simplefin.accounts --step bank         # The last saved answer. No request.
   ```

   `simplefin.accounts` never asks the server: it lists the newest saved answer (of a run of the step, or of
   `fetch_accounts`) and says how old it is (`as_of`, `age_hours`). It is the one an agent can call through MCP.
   `simplefin.fetch_accounts` and `simplefin.fetch` make requests (counting toward the daily budget), so they are for
   the command line only, like `simplefin.claim`. `simplefin.fetch` saves the raw snapshot (mode `0600`) and returns
   a dry-run summary without modifying any ledger file.

4. Run the step: `bookbot pipeline.run` (or `pipeline.execute --only bank --no-dry-run`).

`simplefin.claim` and `simplefin.fetch_accounts` are for the command line only. They are never MCP tools and never
run on the Fava page. A real run of the pipeline does send a request: `pipeline.run` and `pipeline.execute` (the MCP
tools `pipeline_run` and `pipeline_execute`, and the Fava Refresh button when `fava: {writes: true}`) run the
simplefin step after the person types the word `REFRESH`. That request counts toward the daily budget. Their dry run
shows the plan only and sends nothing.

### In the browser

A household does the same on the page **Data & Connections** of `bookbot open`: the token, the accounts, their names and
their starting balances (`docs/dashboards.md`). The page uses the operation `simplefin.connect`. It works from the last
saved answer of the server and makes no request. In one commit it writes the step and its source into `sources.yaml`
from a fixed form, the accounts into `rules/mappings.yaml`, accounts that are new in the books, and one entry for each
starting balance. No text of the bank becomes a key, a path or an option: the mappings name an account by a digest of
its id (`acct-...`), and the connector finds the id again in each answer. The step asks for 43 days, which is one
request. On MCP a real run needs the word CONNECT, and on the command line `--no-dry-run --confirm CONNECT`. In a repo
with more than one book, a connection gets accounts of its own book only: give that book with `--book`.

## Options of the simplefin connector

| Option | Default | What it does |
|---|---|---|
| `out` | (required) | The generated file. `{year}` becomes the year of the entry. |
| `book` | the book of the sources that the step feeds | The book to read and write. |
| `accounts` | `{}` | Account id at the server -> `{account, invert, currency, balances}`. |
| `ignore_accounts` | `[]` | Account ids to leave out with no alert. |
| `rules` | `""` | A rule file: `rules:` with `id`, `payee` (a regex), `to`, and optional `accounts`, `amount`, `since`, `until`, `narration`. |
| `unmatched_out`, `unmatched_in` | `Expenses:Uncategorized`, `Income:Uncategorized` | The other account of a line that no rule matches. |
| `pending` | `skip` | `file`: write pending lines as notes to `pending_out`. Each run writes that file again. A note changes no balance. |
| `balances` | `verify` | `verify`: a `balance` entry only when it holds. Else an `observed-balance` entry and a BALANCE DRIFT alert. `observe`: only observations. `off`: none. |
| `balance_every_days` | `7` | At most one balance entry for an account in this many days. |
| `rotation_days` | `3` | See "Ids that change". |
| `known_ids` | `[]` | Ids that an older importer wrote. See "Lines that an older importer booked". |
| `allowed_hosts` | the two SimpleFIN Bridge hosts | The hosts that the claim URL and the access URL may use. Add another server only if you trust it. |
| `max_requests_per_day` | `6` | The local request budget (at most 24, the limit of the server). |
| `chunk_days` | `45` | Days in one request. At most 45, the limit of the SimpleFIN Bridge: a bigger value is refused when `sources.yaml` loads. If a run shows the alert "range exceeds", the server's limit is lower now: lower this. |
| `timezone` | this machine | The time zone of the dates (IANA name). |
| `raw_keep_days` | `90` | Saved answers older than this are deleted each time a fetch saves one. |

Unknown options are refused when `sources.yaml` loads. The days of a daily fetch are `window.days` of the step (default
14 for `simplefin`), not an option.

## What it writes

```beancount
2026-12-01 * "Corner Market" "CORNER MARKET #12"
  import-id: "simplefin:ACT-0002/TRN-C1"
  rule: "groceries"
  transacted: 2026-11-30
  Liabilities:Card:Example                       -42.10 USD
  Expenses:Groceries                              42.10 USD

2026-12-06 balance Liabilities:Card:Example                        -5.35 USD
  import-id: "simplefin-balance:ACT-0002/2026-12-06"
```

The balance entry is at the start of the day of the SimpleFIN `balance-date`. Its amount is the balance less the lines
of that day posted at or before that time.

A person may change an entry. Its `import-id` keeps it from coming back. To keep a deleted line out, add
`custom "import-ignore" "<import-id>"` to the book.

When you give a line another name (a new payee), bookbot keeps the text of the bank in the metadata `bank-payee`. A
second rename does not change it. It is empty when the bank wrote no name and no description: then no rule can be made
from the line. No `import-id` is made from it. A rule that you make from the renamed line uses the text of the bank, so
it sorts the next import.

## Ids that change

Some servers give old lines new ids, for example after a reconnect. A new line with the same account, amount and text
as a booked line, within `rotation_days`, whose old id is gone from the answer, is not posted. The step report has a
`possible-duplicate` item for it. Three equal charges with three ids stay three entries.

## Lines that an older importer booked

A book that an older tool filled has the lines of the bank already, with that tool's ids in metadata, not an
`import-id`. Without help the first run posts each of them again. Tell the step where the old ids are:

```yaml
options:
  known_ids:
    - {meta: simplefin_id, form: "sfin:{line}"}       # simplefin_id: "sfin:TRN-1" is the line TRN-1 of any account
    - {meta: bank_ref, form: "{account}/{line}"}      # bank_ref: "ACT-2/TRN-1" is the line TRN-1 of account ACT-2
```

- An entry of the book with that metadata, whose value has the form, counts as a booked line: a new line
  `simplefin:<account>/<line>` with the same line id (and the same account, when the form has `{account}`) is a
  duplicate, not a new entry. Account ids go through the remaps.
- `form` has `{line}` one time and `{account}` at most one time. The rest must be the same text.
- Nothing in the book is changed. New entries get an `import-id` as always.
- Use it for a move from another tool. Test it first with a dry run (`simplefin.replay`) on a saved answer: `dupes`
  should count the lines that the old tool booked.

## A reconnect: remap the account

After a reconnect at the server an account can have a new id. The step then says `NOT MAPPED: SimpleFIN account
<new id>` and posts nothing for it. Tell bookbot that the new id is the old account:

```sh
bookbot simplefin.status --step bank                       # The old id stops getting lines; the new one is not mapped.
bookbot simplefin.remap --step bank --old ACT-0002 --new ACT-0009              # A dry run: shows the entry.
bookbot simplefin.remap --step bank --old ACT-0002 --new ACT-0009 --no-dry-run
```

It adds one entry to the generated file of this year, then runs `check.all` (and puts the file back if it fails):

```beancount
2026-12-08 custom "simplefin-remap" "ACT-0002" "ACT-0009"
```

From then on the two ids are one account:

- A line booked as `simplefin:ACT-0002/TRN-C1` is known as `simplefin:ACT-0009/TRN-C1`: no duplicate.
- The new id gets the mapping of the old one (`options.accounts`). Nothing changes in `sources.yaml`.
- New lines are written with the new id. Old entries keep theirs: nothing is rewritten.
- If the server gave the lines new ids too, the check of "Ids that change" holds them as `possible-duplicate`.
- A chain works (`A` to `B`, then `B` to `C`). A remap that would make a loop is refused.

On the api and ui surfaces a real remap needs the word `REMAP`.

Why an entry in the book and not a setting in `sources.yaml`: the book is the dedup state. The `import-id` entries and
`import-ignore` are in the book, so the remap is too. A copy of the book, a run on another machine, or a replay of an
old answer gives the same result, the remap has a date, and it is in the same commit history as the entries it
affects. The mapping of the old id is still the one place that says which book account the lines go to.

## Errors and alerts

- `errlist` of the server becomes alerts (`SIMPLEFIN con.auth: ...`). The server asks each app to show them.
- HTTP 402: the subscription has lapsed. HTTP 403: the access is refused. Run `simplefin.claim` with a new token.
  Both end the step as skipped.
- HTTP 403 from a web firewall (its body is a web page, or has `error code: 10xx`): the site blocked this program
  before the server saw the request. The access is probably still good. Do not make a new token: try again later or from
  another network.
- Each request says `User-Agent: bookbot/<version>`. It says nothing about you or your computer. Outgoing HTTPS
  requests go through `bookbot.net`, honoring `BOOKBOT_CA_BUNDLE` and `SSL_CERT_FILE` (failing closed if a configured
  path is missing, unreadable, empty, or invalid PEM).
- `NOT MAPPED`, `NOT OPEN`, `CURRENCY`, `BALANCE OLD`, `BALANCE DRIFT`, `CLOSED PERIOD` and `SIMPLEFIN BUDGET` alerts
  say what to fix. `LATE LINE` and `LIKELY CAUSE`: see "A late line". `WOULD FAIL`: see "A dry run checks what it
  would write". `BAD AMOUNT`: an amount that is not a plain number (NaN, Infinity, more than 15 digits before the
  point); that line is skipped, the others are posted.
- `FUTURE DATE` (every connector): lines or balances dated more than 60 days after today were not posted. One alert for
  each account gives the count and the first date. The usual cause is a day and a month that are swapped, or a wrong
  year. A line exactly 60 days ahead is posted.
- `NOT READ` (`csv`, `ofx`, `qif`): a file that no step reads. A file in the folder that no glob of `files` matches, for
  example `Statement.CSV` for `*.csv`. A `.pdf`, `.xlsx` or `.xls` file in a folder of the repo that a step reads, also
  when the step found its own files: download a CSV from the bank. And a bank file directly in `inbox/`: move it into
  the folder of its bank. A file that a glob of any step matches is not one of them, and a run with many steps names
  each file once.
- `bookbot simplefin.status --step bank` shows the requests of today, the last errors, the accounts that are not
  mapped, the remaps, and mapped accounts with no line for 45 days (a replaced card, or a reconnect). It reads files
  only.

## A scheduled refresh and the morning check

A scheduler (`schedule.render`) and the morning check of the household pages both refresh the books with nobody there.
On one day only one of them does it:

- The commands of `schedule.render` say `--scheduled`. Such a run does nothing when the morning check was today, also
  when that check failed. (Render the files again when they are from an older bookbot.)
- The morning check does not start on a day with another run of the pipeline: from the status file of this computer, or
  from the run log (`pipeline.log`), which a run in the cloud shares through git.

A run that you start yourself always runs.

## Replay

`bookbot simplefin.replay --step bank` posts the newest saved answer again, with no network: after a rule change, for
a test, or to fix a run. It is a dry run by default, checked on a temporary copy (see "A dry run checks what it would
write"). A real run (`--no-dry-run`, or the word `REFRESH` on the api and
ui surfaces) writes, runs `check.all`, and puts every file back if a check fails.

## What ships where

Connectors come in four tiers.

- **Core** (in `bookbot`, standard library only, each in a plugin of bookbot): `simplefin`, `csv` (with presets for
  US banks, cards, payment apps and budgeting apps), `ofx`, `qif`, `prices` (off until `books.yaml` lists it), and
  `evm` (experimental, off until `books.yaml` lists it). If `evm` leaves the
  core, it moves to `bookbot-crypto`: it uses only the public connector protocol, but its steps then name
  `crypto.evm` (a connector of a plugin is `<plugin>.<name>`).
- **Extras** (planned; optional dependencies of `bookbot-ledger`): `[import]`, a bridge that runs your beangulp
  importers; `[xlsx]`, so `csv` can read `.xlsx`. (ECB exchange rates are in the core now: the `prices` connector.)
- **Examples** (planned; in the docs, no code in the package): stock and fund prices with `bean-price` and an API of
  your choice as a `run:` step, a QuickBooks
  migration with `csv`, statement PDFs that an agent turns into the fixed CSV format, a card CSV beside SimpleFIN
  (`since` and `until`), and exchange and wallet-app CSV maps.
- **Separate packages** (planned; own releases, a plugin manifest in `bookbot.plugins`): `bookbot-facts` (email
  facts and receipts), `bookbot-crypto` (BTC, Solana, Safe, tax-tool CSV), `bookbot-ibkr` (IBKR Flex),
  `bookbot-statements` (statement reconcile), and EU banks and brokerages. Plaid, Teller, exchanges with keys and
  per-bank APIs are for third parties.

Do not run two feeds on the same days for one account. A CSV line and a SimpleFIN line for the same charge have
different ids, so both would post. Use `since` and `until` of the `csv` step.

## Write a connector

A connector is a class with `name`, `source` (the first part of each `import-id`), an `Options` model (a subclass of
`bookbot.connectors.PostingOptions`), `fetch(ctx) -> Snapshot` and `normalize(snapshot, options) -> Batch`, and
optionally `window_days` (the days of a daily fetch). Only `fetch` may use the network.

- Make each part of an `import-id`, each text in the hash of one and the account ref with
  `bookbot.connectors.identity.identity_text`, never with `clean_text`. `clean_text` is for text that a person reads and
  may change in a later version; an id that changes imports the line a second time.
- An `import-id` is `<source>:<account ref>/<line id>`. Then `custom "<source>-remap" "<old ref>" "<new ref>"` works
  for it too.
- A connector that needs no secret (a file connector) sets `needs_secret = False`.
- `PostingOptions.extra_meta: list[str]` (0.8) lets a step declare keys from `ImportedTxn.extra` to sanitize and
  render onto Beancount entries. `bookbot.connectors.post.post(...)` and `_guard(...)` also accept optional
  `validators` forwarded to `parse_proposed(..., validators=...)`.
- A line may suggest its other account in `extra["to"]`, and say why in `extra["why"]` (the `rule` metadata). A rule of
  the step wins over it. `csv` uses it for its `categories` map, `evm` for `transfer_account`.
- Give a balance at the start of its day, less the lines of that day (see "Balances").
- A connector whose records are not lines of an account (`prices`) gives `post_batch(batch, book, root, options, *,
  writes, today, idx) -> Result`: the step then calls it in place of the shared posting, with the same `writes` globs,
  book index, write guard and dry-run checks. Its `Options` need only `out` and `book`.
- A network connector takes its HTTP function from `bookbot.connectors.simplefin.current_http()`. A test then wraps
  the step in `with using_http(fake):` and makes no request.

Put it in a plugin (`docs/plugins.md`): `connectors={"stripe": "bookbot_invoicing.stripe:Stripe"}` in the manifest,
and `connector: invoicing.stripe` in `sources.yaml`, while `books.yaml` turns `invoicing` on. A connector of the repo
itself is a path, `connector: package.module:Class` (`sources.yaml` must then belong to you). The older entry point
group `bookbot.connectors` still works for a bare name; `plugins.doctor` says to publish a manifest in its place. See
`bookbot/connectors/__init__.py`.
