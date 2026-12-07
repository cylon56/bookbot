# Keep your personal finances with bookbot

This guide takes you from an empty folder to personal books in Beancount that import your bank files, ask you about
the lines that no rule can decide, close each month, and let an agent help without letting it write alone.

It uses bookbot 0.4. Each command here was run on invented data (the names, amounts and accounts are made up). Your
dates will differ: the guide was run on 2026-12-07, so it closes October 2026 and the year 2025.

Time: about one hour for the setup, plus the time to import your history.

## Contents

1. [What bookbot 0.4 does, and what comes later](#1-what-bookbot-04-does-and-what-comes-later)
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

## 1. What bookbot 0.4 does, and what comes later

Your books are [Beancount](https://beancount.github.io/) text files in a private git repo. Beancount keeps the
record. bookbot adds the guardrails: checks, locks for closed periods, a refresh pipeline that undoes a bad import,
and one set of operations that the command line, Fava and an agent all call. `concepts.md` explains the parts.

| Part | Status |
|---|---|
| A new repo in one command (`bookbot init`) | 0.4 |
| Checks: load, locks, snapshot, your own commands (`check.all`) | 0.4 |
| Month and year locks (`periods.lock`, `periods.list`, `snapshot.write`) | 0.4 |
| The refresh pipeline: your importer as a step, checks, undo, commit, run log | 0.4 |
| The rule engine (`bookbot.rules`), for your importer | 0.4 |
| The Bookbot page of Fava, and the MCP server for agents | 0.4 |
| Built-in import of CSV and OFX files, and SimpleFIN bank sync | 0.5 (see `connectors.md`) |
| A review queue: decide a waiting line, and add a rule, from any surface | later |

In 0.4 you write a small importer of your own. Section 7 has one (65 lines). When 0.5 comes, you can replace it with
a connector.

## 2. Install

You need macOS or Linux (on Windows, use WSL), [uv](https://docs.astral.sh/uv/) and git.

bookbot is not on PyPI yet. The name `bookbot` on PyPI is another project: do not run `pip install bookbot`. The
package is `bookbot-ledger`. The command and the import name are `bookbot`.

Make the repo a uv project. Then `uv.lock` pins the version of bookbot, and your importer can import bookbot:

```
mkdir ~/books && cd ~/books
git init
uv init --bare --name books
uv add "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.4.0"
```

The extras: `fava` for the Bookbot page, `mcp` for the MCP server. In a uv project, run each command with `uv run`.

Move the pin on purpose. Before you change the tag, read the part "Changes that a repo must act on" of the bookbot
`CHANGELOG.md`.

## 3. Create your books repo

```
uv run bookbot init .
```

It writes the files and runs the checks. It prints one JSON line:

```
{"book": "personal", "checks": ["personal load: 0 errors", "personal locks: no locks", "personal snapshot: closed years match"], "files": [".gitignore", ".mcp.json", ...], "ok": true, ...}
```

The book id is `personal`. Give `--name home` for another id. `init` never overwrites a file. `init.md` lists each
file that it writes.

The layout after this guide:

| Path | What it holds |
|---|---|
| `books.yaml` | What bookbot reads: the book, its files, the owner, the MCP settings. |
| `sources.yaml` | The refresh pipeline. |
| `books/personal/main.beancount` | Options, plugins and includes. Never an entry. |
| `books/personal/accounts.beancount` | `open` entries and commodities. |
| `books/personal/years/<year>.beancount` | Entries by hand and balance assertions, one file for each year. |
| `books/personal/imports/<year>.beancount` | Lines from your importer, one file for each year (section 7). |
| `books/personal/prices.beancount` | Prices. |
| `books/personal/locks.beancount`, `locks/` | The locks of closed periods and their fingerprints. |
| `books/personal/rules/categorize.yaml` | Categorization rules. |
| `books/personal/runs.beancount` | The run log of the refresh (section 7). Written by bookbot. |
| `books/snapshot.json` | Digests of the closed periods. |
| `tools/import_csv.py` | Your importer (section 7). |
| `inbox/` | Bank files that wait for the import. Not in git. |
| `docs/decisions.md` | Your decisions, one dated row each. |
| `AGENTS.md`, `CLAUDE.md` | The rules for an agent. |

`init` writes `.mcp.json` and `.pre-commit-config.yaml` for a `bookbot` on the PATH. In a uv project, change them:

- In `.mcp.json`: `"command": "uv"` and `"args": ["run", "bookbot-mcp", "--root", "."]`.
- In `.pre-commit-config.yaml`: `entry: uv run bookbot check.all --no-commands`.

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
- Keep one account for the lines that wait for you: `Expenses:Uncategorized`.

The example tree, in `books/personal/accounts.beancount`:

```beancount
2025-10-01 open Assets:Bank:Checking              USD
2025-10-01 open Assets:Bank:Savings               USD
2025-10-01 open Liabilities:Card:Rewards          USD
2025-10-01 open Assets:Transfers:Card-Payments    USD
2025-10-01 open Income:Salary                     USD
2025-10-01 open Income:Interest                   USD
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

An unknown key inside a section stops the load with an error that names the key. An unknown key at the top level is
ignored. After each change, run `uv run bookbot check.all` and read the result.

## 6. Opening balances

Choose a start date: the first day of a month or a year, after which you have every statement.

1. Open each account on the start date (section 4).
2. Write one opening entry with the balance of each account on that date, in the year file of the start date (here
   `books/personal/years/2025.beancount`; make the file if it is not there):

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

### Your importer, as a pipeline step

In 0.4 a pipeline step is a command of your own. It reads the bank files, writes entries to the files of its
`writes`, and prints a JSON report as its last line. bookbot runs it, runs the checks, puts back each file if a
check fails, and commits the files that changed.

Most banks give a CSV download. This example reads the CSV files of `inbox/checking/` and `inbox/card/`, with the
columns `Date,Description,Amount` (negative is money out). Save it as `tools/import_csv.py`, and change `FILES` and
the column names to fit your files:

```python
"""Import the CSV files of inbox/<name>/ into books/personal/imports/<year>.beancount. An example: change it to fit
your bank files.

- The first rule of rules/categorize.yaml that matches the text of a line decides its account. The entry gets the
  flag "*" and `rule: "<id>"`. With no rule, the entry gets the flag "!" and Expenses:Uncategorized: it waits for you.
- Each line gets an `import-id` from its file, date, amount, text and its number among equal lines. A line with an
  id that is in the imports files already is skipped, so a second run, or an export that overlaps, adds nothing.
- The last line of output is the JSON report that bookbot's pipeline reads.
"""

import csv
import datetime as dt
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

from bookbot.config import load_books
from bookbot.rules import Candidate, Format, Profile, load_yaml

# The CSV files: the folder in inbox/, the account, and the columns. Amounts: negative is money out.
FILES = {"checking": "Assets:Bank:Checking", "card": "Liabilities:Card:Rewards"}
DATE, TEXT, AMOUNT, DATE_FORMAT = "Date", "Description", "Amount", "%m/%d/%Y"
REVIEW = "Expenses:Uncategorized"
FORMAT = Format(name="categorize", match=("payee", "accounts", "amount"), required=("id", "payee", "to"))
PROFILE = Profile(id="personal", money_out="positive")  # In a rule, `amount: {max: 20}` is money out up to 20.

book = next(iter(load_books()))
rules = load_yaml(book.rules_paths[0], FORMAT, PROFILE)
imports = book.ledger_path / "imports"
known = {m for f in imports.glob("*.beancount") for m in re.findall(r'import-id: "([^"]+)"', f.read_text())}

new, posted, review, waiting = {}, 0, 0, []
for folder, account in FILES.items():
    for path in sorted(Path("inbox", folder).glob("*.csv")):
        seen: dict[str, int] = {}
        for row in csv.DictReader(path.open(newline="")):
            date = dt.datetime.strptime(row[DATE], DATE_FORMAT).date()
            amount, text = Decimal(row[AMOUNT]), " ".join(row[TEXT].split())
            key = f"{folder}|{date}|{amount}|{text}"
            seen[key] = seen.get(key, 0) + 1
            import_id = f"csv:{folder}:" + hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()[:16]
            if import_id in known:
                continue
            known.add(import_id)
            line = Candidate(text={"payee": text}, account=account, amount=-amount, date=date)
            rule = rules.first_match(line)
            flag, other = ("*", rule.to) if rule else ("!", REVIEW)
            meta = f'  import-id: "{import_id}"\n' + (f'  rule: "{rule.id}"\n' if rule else "")
            if rule:
                posted += 1
            else:
                review += 1
                waiting.append({"kind": "category", "text": f"{date} {text} {amount} USD"})
            text = text.replace('"', "'")
            entry = f'{date} {flag} "{text}" ""\n{meta}  {account:<40} {amount:>10} USD\n  {other}\n'
            new.setdefault(date.year, []).append(entry)

for year, entries in sorted(new.items()):
    path = imports / f"{year}.beancount"
    old = path.read_text() if path.exists() else f"; Imported lines of {year}. Written by tools/import_csv.py.\n"
    path.write_text(old + "".join("\n" + e for e in entries))

print(json.dumps({"new": posted + review, "posted": posted, "review": review, "needs_decision": waiting}))
```

The importer does not check the locks. It does not need to: if it writes a line into a locked period, the checks
of the run fail, and the run puts the files back (section 11 shows it).

Then:

1. Make one imports file for each year of your history, and include them in `books/personal/main.beancount`. A glob
   that matches no file is an error in Beancount, so each file must be there before the first import:

   ```
   mkdir -p books/personal/imports inbox/checking inbox/card
   printf '; Imported lines of 2025. Written by tools/import_csv.py.\n' > books/personal/imports/2025.beancount
   printf '; Imported lines of 2026. Written by tools/import_csv.py.\n' > books/personal/imports/2026.beancount
   ```

   ```beancount
   ; Lines from the importer, one file for each year.
   include "imports/*.beancount"
   ```

2. Put the CSV exports in `inbox/checking/` and `inbox/card/`. `inbox/` is not in git (`.gitignore`).

3. Add the step and a source to `sources.yaml`:

   ```yaml
   pipeline:
     run_at: "06:37"  # not on the hour: bank services ask clients to spread their requests
     log: books/personal/runs.beancount  # the run log. With no log, each step is due at each run.
     writes: ["books/personal/runs.beancount"]  # a run may commit the run log too

   steps:
     - id: bank-csv
       name: Bank CSV files in the inbox
       run: [uv, run, python, tools/import_csv.py]
       schedule: daily
       timeout: 120
       feeds: [bank]
       writes: ["books/personal/imports/*.beancount"]  # the only files that this step may change

   sources:
     - id: bank
       name: Bank and card exports
       book: personal
       files: ["books/personal/imports/*.beancount"]  # the age of the source: the newest date in these files
       schedule: manual
       stale_days: 35
       how: "Put the CSV exports in inbox/checking and inbox/card, then run bookbot pipeline.execute --no-dry-run"
   ```

4. Commit (a refresh must start from a clean work tree), then run the refresh:

   ```
   uv run bookbot pipeline.plan                        # what is due: bank-csv, "never run"
   uv run bookbot pipeline.execute                     # a dry run: the plan only
   uv run bookbot pipeline.execute --no-dry-run --commit
   ```

   The last command prints one JSON line. The parts to read:

   ```
   "steps": {"bank-csv": "ok"}
   "checks": [{"name": "check.all", "ok": true, ...}]
   "needs_decision": [{"kind": "category", "step": "bank-csv", "text": "2026-10-18 METRO TRANSIT FARE -47.70 USD"}, ...]
   "result_line": "REFRESH RESULT: OK. Commit 75df494."
   ```

A second run imports nothing: each line has its `import-id` in the book already. Two equal lines on one day in one
file (two coffees) stay two lines. Run a step that is not due with `--only`:

```
uv run bookbot pipeline.execute --no-dry-run --only bank-csv
```

Other commands:

```
uv run bookbot pipeline.status       # the last run
uv run bookbot pipeline.morning      # a short summary: runs, alerts, failed steps, old sources
```

The order for a long history:

1. Set the start date and the opening balances (section 6).
2. Import one year at a time. After each year, add the balance assertions of the year-end statements (section 10)
   and run `check.all`. A failed assertion finds a missing or a double line.
3. Decide the waiting lines (section 9).
4. Lock the year only after that (section 12).

Start each refresh from a clean work tree. The runner puts back only the files that had no changes before the run.

### OFX and QFX files

The example does not read OFX. Two ways in 0.4:

- Convert the file to CSV with a tool that you trust, then use the CSV importer.
- Run an OFX importer of your own (for example one built on [beangulp](https://github.com/beancount/beangulp)) as
  another step. Give it its own `writes`, and make it print the JSON report line.

0.5 adds a file import connector for CSV and OFX. See `connectors.md`.

### Exports of Mint, Rocket Money, Quicken and similar apps

These apps export one CSV with many accounts and a category column. Change the importer: map the account column to
your accounts, and give the old category to the rules (`Candidate(category=...)`, and `categories` in `FORMAT`).
The column names and the signs are different in each app. Open the file and check them on a known line.

### Bank sync with SimpleFIN

**0.5. See `connectors.md`.** bookbot 0.4 has no bank connector. Until then, a step can run a sync script of your
own. Give it its secret as a reference (`secret: keychain:NAME` or `secret: env:NAME`). bookbot refuses a value
there, and the script reads the secret. Never put a bank access URL or a password in a file of the repo, a command
line, or a message to an agent.

## 8. Categorization rules

The example importer decides each line with `books/personal/rules/categorize.yaml`. The first rule that matches
decides the line. If no rule matches, the line waits for you. Nothing guesses.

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

The keys of this format: `id`, `payee` and `to` (required), `accounts`, `amount: {min, max}`. The rule loader of
bookbot checks each rule when the file loads. An unknown key, a bad regex or a duplicate id stops the import with
the file and the rule id.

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
{"months": [{"month": "2026-10", "rule": 8, "decided": 0, "waiting": 1, "share": 0.889, ...}, ...], "totals": [...]}
```

The share should rise over time.

## 9. Lines that wait for you

A line that no rule decides has the flag `!` and the account `Expenses:Uncategorized`. The book still balances, so
nothing blocks the import. But a month with a `!` line cannot be locked.

Find them:

```
uv run bean-query books/personal/main.beancount "SELECT date, payee, position, entry_meta('import-id') AS id WHERE flag = '!' AND account = 'Expenses:Uncategorized'"
```

```
   date             payee           position               id
----------  ---------------------  ----------  -------------------------
2026-10-18  METRO TRANSIT FARE      47.70 USD  csv:card:68a13d977613ecb3
2026-11-06  DR. LEE FAMILY CLINIC   80.00 USD  csv:card:5f96e1e27a7abf0a
```

Decide each one in `books/personal/imports/<year>.beancount`: change `!` to `*`, change `Expenses:Uncategorized` to
the right account, and add `decided: "<today>"`:

```beancount
2026-10-18 * "METRO TRANSIT FARE" ""
  import-id: "csv:card:68a13d977613ecb3"
  decided: "2026-12-07"
  Liabilities:Card:Rewards                     -47.70 USD
  Expenses:Transport:Transit
```

Then `uv run bookbot check.all`, a row in `docs/decisions.md`, and a commit.

With an agent (section 14), the normal flow is: the agent finds the lines and shows you a table with a proposal for
each, you approve, and the agent changes only the lines that you approved. `AGENTS.md` tells the agent to work this
way. A review queue with operations for this (decide a line, add a rule) is planned for a later version.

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
"detail": "1 errors. Balance failed for 'Assets:Bank:Checking': expected 5190.50 USD != accumulated 5190.55 USD (0.05 too much)"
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
2026-12-07 custom "period-close" "2026-10"
2026-10-31 custom "month-lock" "2026-10" "f79e72ab45e0c9de166fb1f00164eaa72ff571b8af37c04ef09e1744c043ecf9"
  version: "1"
  locked_on: "2026-12-07"
  entries: "9"
```

`periods.lock` refuses a month that has not ended, a month with a `!` line, and a month that is locked already:

```
{"ok": false, "error": "1 lines of 2026-10 wait for a decision (flag \"!\"). Decide them first"}
{"ok": false, "error": "2026-12 has not ended: the lock date is 2026-12-07. Lock a period after its last day"}
```

From now on, the check fails if an entry of October changes. A refresh that adds a line to October is undone. For
example, a late card line dated 2026-10-30:

```
uv run bookbot pipeline.execute --no-dry-run --commit --only bank-csv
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
uv run fava --host 127.0.0.1 books/personal/main.beancount
```

Open <http://127.0.0.1:5000> and choose "Bookbot" in the sidebar. It has one button for each operation with a label:
Books, Run all checks, Locks, Refresh plan, Refresh, Refresh status, Automation share, Check closed years, Tasks, Run
task, Audit commits. There is no button to lock a period or to write the snapshot: those are for the command line
only.

Writes are off by default (`fava: {writes: false}`): a button that writes runs a dry run only. Fava has no login, so
each process on your machine that reaches the port can use it. Turn writes on only on a machine where that is safe.
The page refuses a request with another `Host` header and a request that came through a proxy. Never bind Fava to
another address, and never put it behind a proxy or a tunnel. See `SECURITY.md`.

Restart Fava after you change `books.yaml`.

## 14. Agents over MCP

bookbot 0.4 has an MCP server: `bookbot mcp serve` (or `bookbot-mcp`). An MCP client (Claude Code, Claude Desktop,
or another) starts it on stdio. `mcp.md` has the full setup. The short form for Claude Code:

1. `books.yaml` already has `owner:` and `mcp:` from `init`. Put your own name in `owner` (section 5).
2. Make a token, and keep it in the environment of the client:

   ```
   export BOOKBOT_MCP_TOKEN="$(uv run bookbot mcp token mint --name laptop)"
   uv run bookbot mcp token list
   ```

   The token goes to stdout one time. `config/mcp-tokens.yaml` gets its sha256 only: commit it. On macOS you can keep
   the token in the Keychain (`mcp.md`).
3. Start Claude Code in the repo. It reads `.mcp.json` (the server `books`, with `uv run bookbot-mcp --root .`) and
   `CLAUDE.md` (the rules for the agent). Approve the server. `claude mcp get books` shows it.

What the agent gets:

- Each operation as a tool, except `periods.lock` and `snapshot.write`: `check_all`, `books_list`, `periods_list`,
  `pipeline_plan`, `pipeline_status`, `pipeline_morning`, `report_determinism`, `snapshot_check`, `task_list`,
  `schedule_render`, `audit_commits`, `whoami`, and three that write: `task_run` (RUN), `pipeline_run` (REFRESH),
  `pipeline_execute` (REFRESH).
- A tool that writes is a dry run by default. With `dry_run: false` the server runs the dry run, shows it to **you**
  through the client, and asks you to type the word. The agent cannot type it. If you type another word or decline,
  nothing is written.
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

For Claude Desktop, see `mcp.md`: it needs full paths, and a token in its config file or a launcher script.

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
- **An agent is not the owner.** Over MCP, the agent cannot type the word. On the command line, a real write asks
  for the word at your terminal, and the `.claude/settings.json` of `bookbot init` denies `--no-dry-run` to Claude
  Code. An agent with a shell can still get around both: in Claude Code, do not allow `--no-dry-run` commands or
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
| A Python traceback with `ValidationError for Pipeline` | A key of `sources.yaml` is wrong. The last lines name it. |
| `no books.yaml in ... or above it` | Run the command in the repo, or give `--root`. |
| `Year 2025 is locked, but its entries changed` | Undo the change (`git checkout -- FILE`). If you approve the change, relock (section 12). |
| `Balance failed for 'Assets:...': expected X != accumulated Y` | A line is missing, double, or has the wrong sign. Query the account (section 10). |
| `REFRESH RESULT: FAILED. checks failed: ... Not committed.` | The run put its files back. Run `uv run bookbot check.all` to see the cause. |
| `... lines of 2026-10 wait for a decision (flag "!"). Decide them first` | Decide the waiting lines (section 9), then lock. |
| `2026-10 is locked already.` | The month is closed. To change it, see section 12. |
| A write over MCP: `this client cannot ask (it has no form elicitation)` | Use the command line or the Fava page for that write. |
| `Writes are off on the Fava surface.` | Expected. Set `fava: {writes: true}` only if that is safe on your machine. |
| ``step s has a `connector`, and this version of bookbot cannot run a connector`` | In 0.4 a step needs `run:`. Connectors come in 0.5. |
