# Keep your personal finances with bookbot

> **This is the terminal guide, for power users.** You type each command and edit the files yourself. New to the
> terminal, or setting up books for someone else? Use the guided setup instead: an agent follows
> [setup-with-claude.md](setup-with-claude.md) with you, on macOS, Linux or Windows.

This guide takes you from an empty folder to personal books in Beancount that import your bank files, ask you about
the lines that no rule can decide, close each month, and let an agent help without letting it write alone.

It targets bookbot 0.8. Each command here was originally run on invented data (the names, amounts and accounts are
made up). Your dates will differ: the original walkthrough ran on 2026-12-08, so it closes October 2026 and 2025.

New to the terminal? Start with "Set up with Claude" in the README, or give an agent `docs/setup-with-claude.md`: it
does these steps with you.

Time: about one hour for the setup, plus the time to import your history.

## Contents

1. [What bookbot 0.8 does](#1-what-bookbot-08-does)
2. [Install](#2-install)
3. [Create your books repo](#3-create-your-books-repo)
4. [The account tree](#4-the-account-tree)
5. [books.yaml](#5-booksyaml)
6. [Opening balances](#6-opening-balances)
7. [Import your history](#7-import-your-history)
8. [Categorization rules](#8-categorization-rules)
9. [Lines that wait for you](#9-lines-that-wait-for-you)
10. [Balance assertions](#10-balance-assertions)
11. [Monthly close](#11-monthly-close)
12. [Year close](#12-year-close)
13. [Fava and the Bookbot page](#13-fava-and-the-bookbot-page)
14. [Agents over MCP](#14-agents-over-mcp)
15. [Scheduling](#15-scheduling)
16. [Backups and signed commits](#16-backups-and-signed-commits)
17. [Security notes](#17-security-notes)
18. [When something fails](#18-when-something-fails)

---

## 1. What bookbot 0.8 does

Your books are [Beancount](https://beancount.github.io/) text files in a private git repo. Beancount keeps the
record. bookbot adds the guardrails: checks, locks for closed periods, a refresh pipeline that undoes a bad import,
and one set of operations that the command line, Fava and an agent all call. `concepts.md` explains the parts.

| Part | Status |
|---|---|
| A new repo in one command (`bookbot init`) | 0.4 |
| Checks: load, locks, snapshot, your own commands (`check.all`) | 0.4 |
| Month and year locks (`periods.lock`, `periods.list`, `snapshot.write`) | 0.4 |
| The refresh pipeline: steps, checks, undo, commit, run log | 0.4 |
| The Bookbot page of Fava, and the MCP server for agents | 0.4 |
| Import of CSV files (16 bank and app presets), OFX/QFX and QIF files, ECB FX rates, and SimpleFIN bank sync: connectors, with no code of your own | 0.5–0.6 (see `connectors.md`) |
| The MCP token in the keychain, `bookbot mcp setup`, `bookbot doctor` | 0.5 |
| A review queue: decide a waiting line, and add a rule, from any surface | 0.6 |
| Pages that save, in the browser (`bookbot open`): sort, edit, split, cash, banks (see `dashboards.md`) | 0.7 |
| Pipeline log directories and `pipeline.record`, native Windows support (provisional), optional cloud hosting kit (`bookbot serve`, `bookbot mcp serve --http`; see `host-kit.md`) | 0.8 |

You write no importer. A step of the pipeline names a connector (`csv`, `ofx`, `simplefin`) and its options in
`sources.yaml` (section 7).

## 2. Install

You need Python 3.11.5 or later, macOS, Linux, or Windows (native Windows provisional in v0.8.0, or WSL),
[uv](https://docs.astral.sh/uv/) and git.

bookbot is not on PyPI yet. The name `bookbot` on PyPI is another project: do not run `pip install bookbot`. The
package is `bookbot-ledger`. The command and the import name are `bookbot`.

The simple way: install bookbot as a tool. It puts `bookbot`, `bookbot-mcp`, `fava`, `bean-check` and `bean-query`
on your PATH:

```
uv tool install --python 3.13 --with-executables-from beancount,beanquery,fava \
  "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.8.0"
```

`--python 3.13` makes uv use a Python with Beancount wheels, so it builds nothing. Without it, uv may pick a newer
Python, and building Beancount then fails on most computers. Then run each command of this guide with no `uv run` in
front.

This guide uses the other way: the repo is a uv project. Then `uv.lock` pins the version of bookbot in the repo, and
your own operations (books.yaml `operations`) can import bookbot:

```
mkdir ~/books && cd ~/books
git init
uv init --bare --name books --python 3.11.5
uv python pin 3.13
uv add "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.8.0"
```

The extras: `fava` for the Bookbot page, `mcp` for the MCP server. In a uv project, run each command with `uv run`.

Move the pin on purpose. Before you change the tag, read the part "Changes that a repo must act on" of the bookbot
`CHANGELOG.md`. `uv run bookbot doctor` says when a newer version is out.

## 3. Create your books repo

```
uv run bookbot init .
```

It writes the files and runs the checks. It prints one JSON line:

```
{"book": "personal", "checks": ["personal load: 0 errors", "personal locks: no locks", "personal snapshot: closed years match"], "files": [".claude/settings.json", ".gitignore", ".mcp.json", ...], "ok": true, ...}
```

The book id is `personal`. Give `--name home` for another id. `init` never overwrites a file. `init.md` lists each
file that it writes.

The layout after this guide:

| Path | What it holds |
|---|---|
| `books.yaml` | What bookbot reads: the book, its files, the owner, the MCP settings. |
| `sources.yaml` | The refresh pipeline: the import steps (section 7). |
| `books/personal/main.beancount` | Options, plugins and includes. Never an entry. |
| `books/personal/accounts.beancount` | `open` entries and commodities. |
| `books/personal/years/<year>.beancount` | Entries by hand and balance assertions, one file for each year. |
| `books/personal/imports/<year>.beancount` | Lines that the import steps write, one file for each year. `init` makes the first one, empty, and the include. |
| `books/personal/prices.beancount` | Prices. |
| `books/personal/locks.beancount`, `locks/` | The locks of closed periods and their fingerprints. |
| `books/personal/rules/categorize.yaml` | Categorization rules. |
| `books/personal/runs.beancount` | The run log of the refresh (section 7). Written by bookbot. |
| `books/snapshot.json` | Digests of the closed periods. |
| `inbox/` | Bank files that wait for the import, one folder for each source. Not in git. |
| `docs/decisions.md` | Your decisions, one dated row each. |
| `AGENTS.md`, `CLAUDE.md` | The rules for an agent. |

`.gitignore` keeps the bank files out of git: `inbox/`, `data/`, `exports/`, `downloads/`, OFX and QFX files, and
`setup/` (the proposals of an agent during setup). Check `git status` before each commit all the same.

In a uv project (a `pyproject.toml` or a `uv.lock` in the folder) `init` writes `.mcp.json` and
`.pre-commit-config.yaml` with `uv run ...`. Give `--no-uv` if you installed bookbot as a tool.

Then commit, and turn on the hook:

```
git add -A
git commit -m "Start the books"
uvx pre-commit install
uvx pre-commit run --all-files
```

The hook runs `bookbot check.all` and a secret scan (gitleaks) before each commit.

Push the repo to a **private** remote. Your books are personal data.

## 4. The account tree

An account name has parts that `:` separates. The first part is one of `Assets`, `Liabilities`, `Income`,
`Expenses`, `Equity`.

- Open each account on or before the day of its first entry. Give it its currency: then a line in another currency
  fails the check.
- Do not put an account number in a name. If you need it, put the last 4 digits in metadata.
- If you have two accounts of one kind, name the bank: `Assets:Bank-A:Checking` and `Assets:Bank-B:Checking`.
- Add an expense category only if you will look at it. Few categories are easier to keep right. You can split a
  category later.
- Use a clearing account for money that moves between your own accounts (a card payment, for example). Each side
  posts to it, and it goes back to 0. A balance assertion of 0 finds a missing side.
- Keep two accounts for the lines that wait for you: `Expenses:Uncategorized` and `Income:Uncategorized`. An import
  step posts there a line that no rule and no category decides.

The example tree, in `books/personal/accounts.beancount`:

```beancount
2025-10-01 open Assets:Bank:Checking              USD
2025-10-01 open Assets:Bank:Savings               USD
2025-10-01 open Liabilities:Card:Rewards          USD
2025-10-01 open Assets:Transfers:Card-Payments    USD
2025-10-01 open Income:Salary                     USD
2025-10-01 open Income:Interest                   USD
2025-10-01 open Income:Uncategorized              USD
2025-10-01 open Expenses:Housing:Rent             USD
2025-10-01 open Expenses:Utilities:Power          USD
2025-10-01 open Expenses:Food:Groceries           USD
2025-10-01 open Expenses:Food:Restaurants         USD
2025-10-01 open Expenses:Transport:Transit        USD
2025-10-01 open Expenses:Health:Doctor            USD
2025-10-01 open Expenses:Fees                     USD
2025-10-01 open Expenses:Uncategorized            USD
2025-10-01 open Equity:Opening-Balances           USD
```

A card balance is negative: you owe it.

## 5. books.yaml

`books.yaml` is the one file that bookbot needs. It is code: it names commands and modules that bookbot runs.
`config-reference.md` has each key. After `init`, change two things:

```yaml
books:
  personal:
    entity: "The personal book"
    main: books/personal/main.beancount
    ledger_dir: books/personal
    locks: books/personal/locks.beancount
    rules:
      - books/personal/rules/categorize.yaml
    provenance:
      decision_keys: [decided]  # you write decided: "<date>" on a line that you decided

owner:
  name: Sam Example           # your name
  email: sam@example.com      # your email
```

- `owner`: your name and email. The MCP server writes them in its audit log.
- `provenance.decision_keys`: the metadata key that marks a line that you decided (section 9).
  `report.determinism` counts these lines.

An unknown key, at the top level or inside a section, stops the load with an error that names the key. After each change, run `uv run bookbot check.all` and read the result.

## 6. Opening balances

Choose a start date: the first day of a month or a year, after which you have every statement.

1. Open each account on the start date (section 4).
2. Write one opening entry with the balance of each account on that date, in the year file of the start date (here
   `books/personal/years/2025.beancount`; make the file if it is not there: the include of `years/*.beancount`
   takes it):

   ```beancount
   2025-10-01 * "Opening balances" "Balances on the first day of the book"
     Assets:Bank:Checking                 3200.00 USD
     Assets:Bank:Savings                  8000.00 USD
     Liabilities:Card:Rewards             -412.30 USD
     Equity:Opening-Balances
   ```

   For an investment, use the cost of each lot if you know it. If you do not, use the market value on the start date
   and say so in a comment: then the gains of those lots are not right.
3. `uv run bookbot check.all`.

## 7. Import your history

### A CSV step

A step of the pipeline names a connector. The `csv` connector reads the CSV download of a bank or a card, or the
export of an app, with the columns that you name in `sources.yaml`. You write no Python. It reads files only: no
network, no secret. `connectors/csv.md` has each option.

Two sources in this example: the checking account, from a CSV download of the bank, and the rewards card, from a
Rocket Money export. **One source for one account on a given day.** Two sources for the same account give each line
twice, because their ids differ. Here the Rocket Money export also has the checking account, so the step leaves it
out (`ignore_accounts`).

1. Make a folder in `inbox/` for each source, and put the files there. `inbox/` is not in git.

   ```
   mkdir -p inbox/checking inbox/rocket-money
   ```

   The bank download (`inbox/checking/Checking-Activity.CSV`) starts like this:

   ```
   Date,Description,Amount
   10/01/2026,EXAMPLE CORP PAYROLL,2450.00
   10/02/2026,MAPLE STREET APTS RENT,-1400.00
   ```

   Rocket Money: Settings, Transactions, Export. Mint: Transactions, Export. Their columns are known to bookbot (the
   presets `rocket-money` and `mint`).

2. Add the steps and the sources to `sources.yaml`:

   ```yaml
   pipeline:
     run_at: "06:37"  # not on the hour: bank services ask clients to spread their requests
     log: books/personal/runs.beancount  # the run log. With no log, each step is due at each run.
     writes: ["books/personal/runs.beancount"]  # a run may commit the run log too

   steps:
     - id: checking-csv
       name: Checking (CSV download of the bank)
       connector: csv
       schedule: manual
       feeds: [checking]
       writes: ["books/personal/imports/*.beancount"]  # the only files that this step may change
       options:
         files: ["inbox/checking/*.csv", "inbox/checking/*.CSV"]  # banks use both cases
         out: "books/personal/imports/{year}.beancount"
         rules: "books/personal/rules/categorize.yaml"
         date_format: "%m/%d/%Y"            # 10/01/2026
         money_out: negative                # a purchase has a minus sign
         columns: {date: Date, amount: Amount, description: Description}
         accounts:
           default: {account: "Assets:Bank:Checking"}

     - id: rocket-money
       name: Rocket Money export (the card)
       connector: csv
       schedule: manual
       feeds: [card]
       writes: ["books/personal/imports/*.beancount"]
       options:
         preset: rocket-money               # or mint
         files: ["inbox/rocket-money/*.csv", "inbox/rocket-money/*.CSV"]
         out: "books/personal/imports/{year}.beancount"
         rules: "books/personal/rules/categorize.yaml"
         since: 2025-10-01                  # the start date of the book: older lines stay out
         categories:                        # the category of the app -> a book account
           Groceries: Expenses:Food:Groceries
           Dining & Drinks: Expenses:Food:Restaurants
           Credit Card Payment: Assets:Transfers:Card-Payments
         accounts:                          # "<Institution Name> - <Account Name>" of the export -> a book account
           "Example Bank - Rewards Card": {account: "Liabilities:Card:Rewards"}
         ignore_accounts: ["Example Bank - Everyday Checking"]  # the checking step feeds that account

   sources:
     - id: checking
       name: Checking CSV downloads
       book: personal
       files: ["books/personal/imports/*.beancount"]  # the age of the source: the newest date in these files
       schedule: manual
       stale_days: 35
       how: "Download the CSV of the checking account to inbox/checking/, then run the step"
     - id: card
       name: Rocket Money export
       book: personal
       files: ["books/personal/imports/*.beancount"]
       schedule: manual
       stale_days: 35
       how: "Export from Rocket Money to inbox/rocket-money/, then run the step"
   ```

   - A bank CSV with no preset needs `columns` (`date`; `amount`, or `debit` and `credit`; `description`; an
     optional `balance`), `date_format` (read it from the first row: `10/01/2026` is `"%m/%d/%Y"`) and `money_out`
     (`negative` when a purchase has a minus sign).
   - The category names of an app must be typed as the app writes them. A category that is not in `categories`
     goes to `Expenses:Uncategorized` and waits for you.
   - `since` leaves out the lines before the start date. A line dated before the `open` of its account makes the
     book fail to load.

3. Commit (a refresh must start from a clean work tree), then run the dry run. It writes nothing. It runs each step
   on a temporary copy of the repo, runs the checks there, and shows the new lines:

   ```
   uv run bookbot pipeline.plan                                  # both steps are manual: none is due
   uv run bookbot pipeline.execute --only checking-csv rocket-money
   ```

   The parts to read:

   ```
   "ok": true
   "summary": "Dry run: nothing changed. A real run would run checking-csv, rocket-money, then the checks, with no commit. checking-csv (csv): would add 8 new lines to books/personal/imports/2026.beancount; 1 line waits for your decision (flag !); the checks pass on a copy with them. rocket-money (csv): would add 6 new lines to books/personal/imports/2026.beancount; 2 lines wait for your decision (flag !); the checks pass on a copy with them."
   "previews": [{"step": "checking-csv", "new": 8, "waits": 1, "would_fail": false, "alerts": [],
                 "new_lines": "2026-10-01 * \"EXAMPLE CORP PAYROLL\"\n  import-id: \"csv:default/sha256:eb767b9e4d09ab05\"\n  rule: \"payroll\"\n ..."}, ...]
   ```

   The new lines of the card look like this:

   ```beancount
   2026-10-03 * "Corner Market" "CORNER MARKET #12"
     import-id: "csv:Example Bank - Rewards Card/sha256:9b4728fe1a83024c"
     rule: "category:Groceries"
     Liabilities:Card:Rewards                       -42.10 USD
     Expenses:Food:Groceries                         42.10 USD

   2026-10-18 ! "Metro Transit" "METRO TRANSIT FARE"
     import-id: "csv:Example Bank - Rewards Card/sha256:e1e32201c2fa9066"
     Liabilities:Card:Rewards                       -47.70 USD
     Expenses:Uncategorized                          47.70 USD
   ```

   Give `--only` the steps in one list: `--only a b`, not `--only a --only b`.

4. When the dry run is right, run it:

   ```
   uv run bookbot pipeline.execute --only checking-csv rocket-money --no-dry-run --commit
   ```

   ```
   "steps": {"checking-csv": "ok", "rocket-money": "ok"}
   "checks": [{"message": "", "name": "check.all", "ok": true}]
   "needs_decision": [{"kind": "categorize", "step": "rocket-money", "id": "csv:Example Bank - Rewards Card/sha256:e1e32201c2fa9066", "draft": "2026-10-18 ! \"Metro Transit\" ...", ...}, ...]
   "result_line": "REFRESH RESULT: OK. Commit d1de7fd."
   ```

A second run imports nothing: each line has its `import-id` in the book already, and the dry run says
`nothing new; 8 lines already in the book`. So you can leave old files in the folder, and two exports can overlap.
Two equal lines on one day in one file (two coffees) stay two lines.

Other commands:

```
uv run bookbot pipeline.status       # the last run
uv run bookbot pipeline.morning      # a short summary: runs, alerts, failed steps, old sources
```

The alerts of a step, and what to do:

| Alert | What to do |
|---|---|
| `NOT READ: inbox/checking/ has 1 file(s) that files does not match ...: Checking-Activity.CSV (the case of its name differs from *.csv: add "inbox/checking/*.CSV" to files)` | Add the glob that it names. A glob is exact about case. |
| `NOT MAPPED: CSV account '...'` | Map the account of the file in `accounts`, or list it in `ignore_accounts`. |
| `NOT OPEN: Assets:... opens on 2026-09-01. Line ... is dated outside it and is not imported.` | A line is older than the `open` of its account. It waits, and the other lines are posted. Set `since` to the start date, or open the account earlier. |
| `BALANCE DRIFT` | The balance of the file and the book differ: a missing opening balance, or two sources for one account. |
| `LATE LINE` | A new line is dated before a `balance` entry of the book, so that balance breaks. See "A late line" in `connectors.md`. |
| `CSV COLUMNS`, `BAD ROWS` | The header or the date format does not fit. Check `columns`, `date_format` and `skip_lines`. |

The order for a long history:

1. Set the start date and the opening balances (section 6).
2. Import one year at a time. After each year, add the balance assertions of the year-end statements (section 10)
   and run `check.all`. A failed assertion finds a missing or a double line.
3. Decide the waiting lines (section 9).
4. Lock the year only after that (section 12).

Start each refresh from a clean work tree. The runner puts back only the files that had no changes before the run.

### OFX and QFX files

Most banks also give an OFX, QFX or QBO download ("Quicken", "Money" or "Web Connect"). The `ofx` connector reads
it. The bank gives each line an id that does not change, so overlapping downloads give no duplicate.

```yaml
  - id: bank-ofx
    name: Bank downloads (OFX)
    connector: ofx
    schedule: manual
    feeds: [checking]
    writes: ["books/personal/imports/*.beancount"]
    options:
      files: ["inbox/ofx/*.ofx", "inbox/ofx/*.qfx", "inbox/ofx/*.OFX", "inbox/ofx/*.QFX"]
      out: "books/personal/imports/{year}.beancount"
      rules: "books/personal/rules/categorize.yaml"
      accounts:
        checking-1234: {account: "Assets:Bank:Checking"}   # the type and the last 4 digits of the number
```

Run the dry run once with no `accounts`: each statement gives a `NOT MAPPED` alert with its account key. See
`connectors/ofx.md`. Use OFX or CSV for an account, not both on the same days.

### Exports of Mint, Rocket Money and similar apps

These apps export one CSV with many accounts and a category column. The presets `rocket-money` and `mint` know their
columns and signs. Map each account of the export (`accounts`), each category that you want (`categories`), and leave
out an account that another source feeds (`ignore_accounts`). A move from an app is often a one-time step: keep it
`schedule: manual`, and set `until` to the day before a bank feed of the same account starts. Other apps (Quicken,
YNAB): give `columns`, as for a bank CSV.

### Bank sync with SimpleFIN

SimpleFIN Bridge is a paid service (about $15 a year) that connects to your banks and lets bookbot fetch the new
lines each day. You sign up on its site and connect the banks there. bookbot never sees your bank password.

The step names its secret by a reference: `secret: keychain:bookbot-simplefin`. You claim the setup token **in a
terminal, not in a chat with an agent**: the claim reads it at a prompt that does not show it, and stores the access
URL in the keychain. Never put a setup token, an access URL or a password in a file of the repo, a command line, or a
message to an agent. `connectors.md`, "Set up SimpleFIN", has the steps. Set `until` on a CSV step of the same
account to the day before the feed starts.

## 8. Categorization rules

Each import step reads `books/personal/rules/categorize.yaml` (the `rules:` option of the step). The first rule that
matches decides the line. A rule wins over the category of an app. If no rule and no category matches, the line
waits for you. Nothing guesses.

```yaml
rules:
  - id: payroll
    payee: "EXAMPLE CORP PAYROLL"
    accounts: [Assets:Bank:Checking]    # only lines of this account
    to: Income:Salary
  - id: rent
    payee: "MAPLE STREET APTS"
    to: Expenses:Housing:Rent
  - id: groceries
    payee: "CORNER MARKET|GREEN GROCER"  # a regex, searched in the bank text, not case sensitive
    to: Expenses:Food:Groceries
  - id: coffee
    payee: "BEAN THERE"
    amount: {max: 20}                    # money out up to 20.00
    to: Expenses:Food:Restaurants
  - id: card-payment-out
    payee: "REWARDS CARD PAYMENT"
    accounts: [Assets:Bank:Checking]
    to: Assets:Transfers:Card-Payments
  - id: card-payment-in
    payee: "PAYMENT THANK YOU"
    accounts: [Liabilities:Card:Rewards]
    to: Assets:Transfers:Card-Payments
```

The keys: `id`, `payee` and `to` (required), `accounts`, `amount: {min, max}` (money out is positive), `since`,
`until` and `narration`. `payee` is searched in the payee and the bank text. The step checks each rule when the file
loads. An unknown key, a bad regex or a duplicate id stops the import with the file and the rule id. A line that a
rule decides gets `rule: "<id>"`; a line that a category decides gets `rule: "category:<name>"`.

Good practice:

- Put specific rules above general ones.
- Add a rule the second time that you make the same decision, not the first.
- Do not write a rule for a payee that sells many kinds of things. Decide those lines one by one.
- Write the decision behind a rule as a row in `docs/decisions.md`.

`report.determinism` shows, for each month, how many lines a rule posted and how many you decided:

```
uv run bookbot report.determinism --year 2026
```

```
{"months": [{"book": "personal", "decided": 0, "month": "2026-10", "rule": 8, "share": 0.889, "waiting": 1, ...}, ...], "totals": [...]}
```

The share should rise over time.

## 9. Lines that wait for you

A line that no rule decides has the flag `!` and the account `Expenses:Uncategorized` (or `Income:Uncategorized`).
The book still balances, so nothing blocks the import. But a month with a `!` line cannot be locked.

Find them:

```
uv run bean-query books/personal/main.beancount "SELECT date, payee, position, entry_meta('import-id') AS id WHERE flag = '!' AND account = 'Expenses:Uncategorized'"
```

```
   date         payee       position                              id
----------  -------------  ----------  -------------------------------------------------------
2026-10-18  Metro Transit   47.70 USD  csv:Example Bank - Rewards Card/sha256:e1e32201c2fa9066
2026-11-06  Dr. Lee         80.00 USD  csv:Example Bank - Rewards Card/sha256:26e1a57db7330400
2026-11-09                   3.00 USD  csv:default/sha256:559439e7689a05ee
```

The import-id is `csv:<account of the file>/<id>` (`default` when the file has no account column). See
`connectors/csv.md`.

Decide each one in `books/personal/imports/<year>.beancount`: change `!` to `*`, change `Expenses:Uncategorized` to
the right account, and add `decided: "<today>"`. Keep the `import-id`: it keeps the line from coming back.

```beancount
2026-10-18 * "Metro Transit" "METRO TRANSIT FARE"
  import-id: "csv:Example Bank - Rewards Card/sha256:e1e32201c2fa9066"
  decided: "2026-12-08"
  Liabilities:Card:Rewards                       -47.70 USD
  Expenses:Transport:Transit                      47.70 USD
```

Then `uv run bookbot check.all`, a row in `docs/decisions.md`, and a commit.

With an agent (section 14), the normal flow is: the agent calls `review.list` to show you the waiting lines with a
proposal for each, you approve in the confirmation form (`DECIDE`, `RULE`), and bookbot updates and commits only the
lines you approved. `AGENTS.md` tells the agent to work this way.

## 10. Balance assertions

A balance assertion says: at the start of this day, the account holds this amount. The check fails if the ledger
does not agree. It is the most useful check of personal books: it finds a missing line, a double import or a wrong
sign.

```beancount
; Balance assertions from the October statements (the closing balance, dated the day after the statement).
2026-11-01 balance Assets:Bank:Checking           5190.55 USD
2026-11-01 balance Liabilities:Card:Rewards        -58.85 USD
2026-11-01 balance Assets:Transfers:Card-Payments    0.00 USD
```

- Take the amount from the statement (the closing balance). Date the assertion **the day after** the statement
  date: Beancount checks a balance at the start of its day.
- A card balance is negative.
- Assert each clearing account at 0 after each month.
- Keep them in the year file. A month lock covers the assertions dated in that month.

When an assertion fails, `check.all` names it:

```
"detail": "1 error. Balance failed for 'Assets:Bank:Checking': expected 5190.50 USD != accumulated 5190.55 USD (0.05 too much)"
```

Find the cause with a query that starts with the balance on a date:

```
uv run bean-query books/personal/main.beancount "SELECT date, payee, position, balance FROM OPEN ON 2026-10-01 WHERE account = 'Assets:Bank:Checking'"
```

## 11. Monthly close

Close each month in the first days of the next month.

1. Run the refresh, and import any file that it does not cover.
2. Decide the waiting lines (section 9).
3. Add the balance assertions of the statements of the month, and 0 for each clearing account (section 10).
4. `uv run bookbot check.all`, then commit.
5. Lock the month and write the snapshot:

   ```
   uv run bookbot periods.lock --period 2026-10                 # a dry run: it shows the entries
   uv run bookbot periods.lock --period 2026-10 --no-dry-run
   uv run bookbot snapshot.write --no-dry-run
   uv run bookbot check.all
   git add -A && git commit -m "Close October 2026"
   ```

The dry run shows the two entries that the lock adds to `books/personal/locks.beancount`:

```
2026-12-08 custom "period-close" "2026-10"
2026-10-31 custom "month-lock" "2026-10" "f79e72ab45e0c9de166fb1f00164eaa72ff571b8af37c04ef09e1744c043ecf9"
  version: "1"
  locked_on: "2026-12-08"
  entries: "9"
```

`periods.lock` refuses a month that has not ended, a month with a `!` line, and a month that is locked already:

```
{"ok": false, "error": "1 lines of 2026-10 wait for a decision (flag \"!\"). Decide them first"}
{"ok": false, "error": "2026-12 has not ended: the lock date is 2026-12-08. Lock a period after its last day"}
```

From now on, the check fails if an entry of October changes. A refresh that adds a line to October is undone. For
example, a late card line dated 2026-10-30:

```
uv run bookbot pipeline.execute --no-dry-run --commit --only rocket-money
```

```
"result_line": "REFRESH RESULT: FAILED. checks failed: personal load, personal locks, personal snapshot. Not committed."
```

The imports file is as it was before the run. Only the run log changed. Book a late line in the open month. If it
must be in the closed month, you approve the change, then relock (section 12, "Change a locked period").

`uv run bookbot periods.list` shows each lock, its date and reason, and whether it holds. `locks.md` has the detail.

## 12. Year close

Lock a year when its books are final, usually after you file the tax return.

```
uv run bookbot periods.lock --period 2025 --reason "Return filed"               # a dry run
uv run bookbot periods.lock --period 2025 --reason "Return filed" --no-dry-run
uv run bookbot snapshot.write --no-dry-run
uv run bookbot check.all
git add -A && git commit -m "Close 2025"
git tag -a books-2025-closed -m "2025 closed"
```

Use `git tag -s` in place of `-a` when you sign (section 16).

The year lock is the plugin `bookbot.periods.year_lock` and a `custom "year-lock"` entry with a sha256 of the
entries of the year. When an entry of 2025 changes, the check names it:

```
Year 2025 is locked, but its entries changed. Do not change 2025 without owner approval. Undo the change, or after
owner approval run: bookbot periods.lock --book personal --period 2025 --relock --reason '...' --no-dry-run.
```

For personal books you can lock only what the tax return used. Then a change of an ordinary category in a filed year
does not break the lock. In `main.beancount`:

```beancount
plugin "bookbot.periods.year_lock" "scope=^(Income|Expenses:Taxes)"
```

Set the scope before you lock the first year. A change of the scope breaks each year lock, so it is a relock.

### Change a locked period

Only you decide this, not an agent. Make the change, then:

```
uv run bookbot periods.lock --period 2025 --relock --reason "Owner approved: clearer narration" --no-dry-run
uv run bookbot snapshot.write --allow-closed-change --no-dry-run
uv run bookbot check.all
```

The snapshot refuses a change of a closed year unless you give `--allow-closed-change`. The relock keeps a comment
line with the date, the old digest and the reason. Add a row to `docs/decisions.md`. Never relock only to make a
check pass.

## 13. Fava and the Bookbot page

The Bookbot page loads code, so `init` does not turn it on. Add this entry to `books/personal/accounts.beancount`:

```beancount
; The Bookbot page in Fava. It loads code of bookbot.
2025-10-01 custom "fava-extension" "bookbot.fava.ops_ext"
```

Then:

```
uv run fava --host 127.0.0.1 -p 5077 books/personal/main.beancount
```

Fava's default port is 5000. On a Mac, AirPlay Receiver often holds it, so this uses 5077. Stop Fava with Ctrl-C.

Open <http://127.0.0.1:5077> and choose "Bookbot" in the sidebar. It has one button for each operation with a label:
Books, Run all checks, Locks, Refresh plan, Refresh, Refresh status, Automation share, Check closed years, Tasks, Run
task, Audit commits. There is no button to lock a period or to write the snapshot: those are for the command line
only.

Writes are off by default (`fava: {writes: false}`): a button that writes runs a dry run only. Fava has no login, so
each process on your machine that reaches the port can use it. Turn writes on only on a machine where that is safe.
The page refuses a request with another `Host` header and a request that came through a proxy. Never bind Fava to
another address, and never put it behind a proxy or a tunnel. See `SECURITY.md`.

Restart Fava after you change `books.yaml`.

## 14. Agents over MCP

bookbot has an MCP server: `bookbot mcp serve` (or `bookbot-mcp`). An MCP client (Claude Code, Claude Desktop, or
another) starts it on stdio. `mcp.md` has the full setup. The short form for Claude Code:

1. `books.yaml` already has `owner:` and `mcp:` from `init`. Put your own name in `owner` (section 5). Its `mcp:`
   section has `token: keychain:bookbot-mcp`: the server reads its token there.
2. Make a token and store it in the keychain. Run this yourself, in a terminal in the books folder, not through an
   agent. It prints no secret:

   ```
   uv run bookbot mcp token mint --name laptop --keychain
   uv run bookbot mcp token list
   ```

   `config/mcp-tokens.yaml` gets the sha256 of the token only: commit it. The token is good for 90 days.
3. Write the config of the client. A dry run first: it shows the diff and changes nothing. Then write it:

   ```
   uv run bookbot mcp setup --client claude-code
   uv run bookbot mcp setup --client claude-code --no-dry-run
   ```

   It sets the server `books` of `.mcp.json` to the full path of `bookbot-mcp` with `--root .` (no token in the
   file), and approves it in `.claude/settings.local.json`. `--client claude-desktop` writes the config of Claude
   Desktop.
4. Quit Claude Code and start it again in the repo. `/mcp` shows `books` as connected. Ask the agent to call
   `whoami`: it shows the token name, its expiry and the days left.

From 14 days before the end, `whoami`, `check.all` and `bookbot mcp token list` warn. To renew, run step 2 again
(the new token replaces the old one in the keychain), then revoke the old one: `uv run bookbot mcp token revoke
<old id>`.

If the server cannot start (no token, an ended token, a bad `books.yaml`), it serves one tool only, `setup_problem`,
that says why and how to fix it. Ask the agent to call it. `uv run bookbot doctor` checks the whole setup and says
what to fix.

What the agent gets:

- Each operation as a tool, except the ones for the terminal only (`periods.lock`, `snapshot.write`,
  `simplefin.claim`, `simplefin.fetch`, `simplefin.fetch_accounts`). Tools that read: `audit_commits`, `books_list`, `check_all`,
  `periods_list`, `pipeline_morning`, `pipeline_plan`, `pipeline_status`, `plugins_list`, `report_determinism`,
  `schedule_render`, `simplefin_accounts`, `simplefin_status`, `snapshot_check`, `task_list`, `whoami`. Tools that
  write: `task_run` (RUN), `pipeline_run` (REFRESH), `pipeline_execute` (REFRESH), `simplefin_remap` (REMAP),
  `simplefin_replay` (REFRESH), and new in 0.7 `plan_apply` (`plan.apply`, APPLY), `cash_add` (`cash.add`, CASH) and
  `simplefin_connect` (`simplefin.connect`, CONNECT) and `pipeline_record` (`pipeline.record`, RECORD). [`mcp.md`](mcp.md) has the full list, and
  [`config-reference.md`](config-reference.md) the words that the command line needs.
- A tool that writes is a dry run by default. The dry run of `pipeline_execute` has the summary and the new lines
  (section 7). With `dry_run: false` the server runs the dry run, shows it to **you** through the client, and asks
  you to type the word. The agent cannot type it. If you type another word or decline, nothing is written.
- A client that cannot ask you (no MCP form elicitation) gets a refusal, and nothing is written. Test your client
  before you rely on it: `mcp.md`, "Writes need a client that can ask".
- The agent cannot point a tool at another folder, or name another trigger.
- `--read-only` serves the read tools only.
- Each call goes into the audit log (`.ingest/mcp.db`, insert-only).

With a test task that writes a harmless file, the server answers like this:

```
no elicitation:     This write needs the person to type RUN in their MCP client, and this client cannot ask (it has no form elicitation). Nothing was written.
the person typed run:  The person did not type RUN. Nothing was written.
the person typed RUN:  {"ok": true, "ran": true, "dry_run": false, ...}
```

For Claude Desktop, see `mcp.md`: `bookbot mcp setup --client claude-desktop`, then quit it fully and open it again.
Whether it shows the form of the typed word is not tested: use it to read and ask until the check of `mcp.md` passes.

### What to ask

- "Run the checks and tell me what failed."
- "Find the lines with the flag ! and propose an account for each, in a table, with your reason. Do not change a
  file."
- "Change the lines that I approved, add a row to docs/decisions.md, run check.all." (in Claude Code, which can edit
  files; you approve each edit)
- "What is due in the refresh plan? Which sources are old?"
- "Show my spending by category for October." (with `bean-query` in Claude Code)

The agent cannot lock a period, relock it or write the snapshot. `AGENTS.md` also tells it not to try.

### Privacy

The agent sees each tool result and each file that it reads. The client sends them to the provider of the model. So
balances, payees, amounts and account names leave your machine. Use an agent only with a provider whose terms you
accept for your books.

## 15. Scheduling

The refresh is one command. `schedule.render` gives the files for a scheduler from `sources.yaml`:

```
uv run bookbot schedule.render --workdir "$PWD"
```

It gives a crontab line, a launchd plist, a GitHub Actions workflow and a prompt for a cloud routine. Before you use
them:

- cron and launchd do not have the PATH of your shell. So the crontab line and the plist call `uv` by its full path,
  as `schedule.render` found it on its own PATH (`notes` says which). Run `schedule.render` on the machine that runs
  the job, or give the full path there.
- The plist writes its log to `~/Library/Logs/<label>.log` (`--log FILE` for another file). launchd does not make
  a folder, so the folder of the log must exist.
- The workflow names its actions by tag (`actions/checkout@v4`). Replace each tag with a commit SHA that you checked
  (`SECURITY.md`). The workflow has no write permission and no git identity: add them if it must commit.

On macOS, the plist goes in `~/Library/LaunchAgents/`. Load it with `launchctl`. If the Mac sleeps at the time of
the run, launchd runs the job when it wakes. A LaunchAgent runs in your login session, so it can read the Keychain.

On Linux, the crontab line with the full path of `uv`:

```
37 6 * * * cd /home/you/books && /home/you/.local/bin/uv run bookbot pipeline.execute --no-dry-run --commit --trigger cli
```

cron does not run a job that was missed while the machine was off. Use a systemd timer with `Persistent=true` if
that matters.

For any scheduler: start from a clean work tree, and read the result with `uv run bookbot pipeline.morning`.

## 16. Backups and signed commits

Backups:

- The ledger is the git repo. Push it to a private remote. That remote is your copy off the machine.
- Files outside git: `inbox/` (bank exports) and `.ingest/` (run state, the MCP audit log). Delete the bank exports
  after the import, or keep them in an encrypted archive outside the repo.
- Test a restore: clone the remote to a new folder, then `uv sync` and `uv run bookbot check.all`.

Signed commits, with an SSH key:

```
git config gpg.format ssh
git config user.signingkey ~/.ssh/id_ed25519.pub
git config commit.gpgsign true
git config gpg.ssh.allowedSignersFile ~/.config/git/allowed_signers
```

The file `allowed_signers` has one line: your email, then your public key. Then `git log --format='%h %G? %s'` shows
`G` for a good signature.

```
uv run bookbot audit.commits --since-days 30
```

It lists the commits of the last 30 days that changed a file outside the allowlist of `sources.yaml` and have no
good signature. It exits with 1 if it finds one. A refresh commit changes only allowed files, so it passes even when
a scheduler cannot sign. A change of the ledger by hand with no signature is in the list: that is the point.

## 17. Security notes

Read `SECURITY.md`. The short form:

- **One person, one machine.** bookbot does not protect the books from you, or from a program that runs as you.
- **Fava on 127.0.0.1 only.** No proxy, no tunnel, no port forward. Fava has no login.
- **`books.yaml` and `sources.yaml` are code.** Review each change.
- **An agent is not the owner.** Over MCP, the agent cannot type the word. On the command line, the
  `.claude/settings.json` of `bookbot init` denies `--no-dry-run` to Claude Code. An agent with a shell can still get
  around it: in Claude Code, do not allow `--no-dry-run` commands or
  edits of ledger files with no prompt.
- **Bank text is data.** A payee or a memo can hold text that looks like an instruction. Rules decide with regexes.
  `AGENTS.md` tells the agent to treat such text as data. Read what an agent proposes.
- **Secrets** (MCP tokens, bank access) live in the Keychain or in environment variables. `sources.yaml` holds only
  a reference. The redaction of output is best effort: a step must not print a secret. Add a secret scan before the
  commit of a refresh (`pipeline.pre_commit`) if a step writes text from outside.
- **Locks are evidence, not access control.** A person who can edit the files can relock. Signed commits and
  `audit.commits` show who did what.

## 18. When something fails

| You see | What to do |
|---|---|
| `{"ok": false, "error": ".../books.yaml: books.personal.mian: Extra inputs are not permitted"}` | A key of `books.yaml` is wrong. The error names it. |
| `{"ok": false, "error": ".../sources.yaml: steps.0.bogus: Extra inputs are not permitted"}` | A key of `sources.yaml` is wrong. The error names it. |
| `no books.yaml in ... or above it` | Run the command in the repo, or give `--root`. |
| `Year 2025 is locked, but its entries changed` | Look at the change (`git diff -- FILE`), then undo it in that one file (`git checkout -- FILE` throws away every change of it that is not committed). If you approve the change, relock (section 12). |
| `Balance failed for 'Assets:...': expected X != accumulated Y` | A line is missing, double, or has the wrong sign. Query the account (section 10). |
| `REFRESH RESULT: FAILED. checks failed: ... Not committed.` | The run put its files back. Run `uv run bookbot check.all` to see the cause. |
| `... lines of 2026-10 wait for a decision (flag "!"). Decide them first` | Decide the waiting lines (section 9), then lock. |
| `2026-10 is locked already.` | The month is closed. To change it, see section 12. |
| A write over MCP: `this client cannot ask (it has no form elicitation)` | The client has no form for the typed word. Run the write on the command line (`--no-dry-run`) or on the Fava page. |
| The client shows the server as failed, or it has one tool only, `setup_problem` | The server could not start. Call `setup_problem`, or run `uv run bookbot doctor`: each says what to fix. |
| `NOT READ: inbox/... has 1 file(s) that files does not match` | A file of the inbox was not read. Add the glob that the alert names (often the `.CSV` case). |
| `NOT OPEN: ... opens on <date>` | A line is older than the `open` of its account, so it waits. Set `since` on the step, or open the account earlier. |
| `Writes are off on the Fava surface.` | Expected. Set `fava: {writes: true}` only if that is safe on your machine. |
