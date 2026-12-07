# Connectors

A connector fetches lines from a bank or another service for a step of the pipeline. bookbot has one connector:
`simplefin`. This page tells how to set it up and what it writes.

## How a connector step runs

A step names a connector in place of a command:

```yaml
steps:
  - id: bank
    name: Banks and cards (SimpleFIN)
    connector: simplefin
    secret: keychain:bookbot-simplefin       # The access URL. Never the value.
    windowed: true
    window: {days: 14, margin: 7, catch_up_max: 90}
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

Each run:

1. Fetch. The raw answers are saved in `.ingest/raw/<step>/` (mode 0600, not in git). They hold no credential.
2. Normalize. Each line becomes a neutral record with an `import-id`: `simplefin:<connection>/<account>/<line>`.
3. Post. A line whose `import-id` is in the book is skipped. A new line gets the account of the first rule that
   matches it. A line that no rule matches goes to `unmatched_out` or `unmatched_in` with the flag `!`, and the step
   report lists it in `needs_decision`.
4. Write. New entries go to the end of the file of their year. The step writes only files that match its `writes`,
   and only files that the book loads.

The ledger is the state. There is no side database. A run on another machine gives no duplicate.

## The book

The main file of the book must include the generated files and open the accounts:

```beancount
include "sync/simplefin/*.beancount"

2026-01-01 open Liabilities:Card:Example USD
2026-01-01 open Expenses:Uncategorized USD
2026-01-01 open Income:Uncategorized USD
```

A mapped account that is not open is an alert, and its lines wait.

## Set up SimpleFIN

1. Connect the banks at the SimpleFIN server (for example SimpleFIN Bridge). Make a setup token for bookbot.
2. Claim the token. Paste it at the prompt. Do not put it in an argument: argv is in the shell history.

   ```sh
   bookbot simplefin.claim --step bank            # A dry run: it checks the token and sends nothing.
   bookbot simplefin.claim --step bank --no-dry-run
   ```

   The access URL goes to the keychain at the `secret` of the step. A token works one time only. If the server
   refuses the token (HTTP 403), someone may have claimed it first: revoke it at the server.
3. List the accounts and copy their ids to `options.accounts`:

   ```sh
   bookbot simplefin.accounts --step bank
   ```

4. Run the step: `bookbot pipeline.run` (or `pipeline.execute --only bank --no-dry-run`).

`simplefin.claim` is for the command line only. It is never an MCP tool and never runs on the Fava page.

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
| `allowed_hosts` | the two SimpleFIN Bridge hosts | The hosts that the claim URL and the access URL may use. Add another server only if you trust it. |
| `max_requests_per_day` | `6` | The local request budget (at most 24, the limit of the server). |
| `chunk_days` | `60` | Days in one request (at most 90, the limit of the server). |
| `timezone` | this machine | The time zone of the dates (IANA name). |
| `raw_keep_days` | `180` | Saved answers older than this are deleted. |

Unknown options are refused when `sources.yaml` loads.

## What it writes

```beancount
2026-12-01 * "Corner Market" "CORNER MARKET #12"
  import-id: "simplefin:CON-0002/ACT-0002/TRN-C1"
  rule: "groceries"
  transacted: 2026-11-30
  Liabilities:Card:Example                       -42.10 USD
  Expenses:Groceries                              42.10 USD

2026-12-07 balance Liabilities:Card:Example                        -8.35 USD
  import-id: "simplefin-balance:ACT-0002/2026-12-07"
```

A person may change an entry. Its `import-id` keeps it from coming back. To keep a deleted line out, add
`custom "import-ignore" "<import-id>"` to the book.

## Ids that change

Some servers give old lines new ids, for example after a reconnect. A new line with the same account, amount and text
as a booked line, within `rotation_days`, whose old id is gone from the answer, is not posted. The step report has a
`possible-duplicate` item for it. Three equal charges with three ids stay three entries.

## Errors and alerts

- `errlist` of the server becomes alerts (`SIMPLEFIN con.auth: ...`). The server asks each app to show them.
- HTTP 402: the subscription has lapsed. HTTP 403: the access is refused. Run `simplefin.claim` with a new token.
  Both end the step as skipped.
- `NOT MAPPED`, `NOT OPEN`, `CURRENCY`, `BALANCE OLD`, `BALANCE DRIFT`, `CLOSED PERIOD` and `SIMPLEFIN BUDGET` alerts
  say what to fix.
- `bookbot simplefin.status --step bank` shows the requests of today, the last errors, the accounts that are not
  mapped, and mapped accounts with no line for 45 days (a replaced card?). It reads files only.

## Replay

`bookbot simplefin.replay --step bank` posts the newest saved answer again, with no network: after a rule change, for
a test, or to fix a run. It is a dry run by default. A real run (`--no-dry-run`, or the word `REFRESH` on the api and
ui surfaces) writes, runs `check.all`, and puts every file back if a check fails.

## Write a connector

A connector is a class with `name`, `source` (the first part of each `import-id`), an `Options` model (a subclass of
`bookbot.connectors.PostingOptions`), `fetch(ctx) -> Snapshot` and `normalize(snapshot, options) -> Batch`. Only
`fetch` may use the network. Register it as an entry point of the group `bookbot.connectors`, or name it in
`sources.yaml` as `package.module:Class`. See `bookbot/connectors/__init__.py`.
