# Lock a period: `bookbot periods.lock`

A lock makes a closed year or month final. After a lock, bean-check fails when an entry of that period changes.
The error names the entry (file and line). So a change to a closed period cannot slip into the books.

Only the owner locks and relocks. `periods.lock` is a command for the command line only: it is not an MCP tool and
not a button in Fava.

## Lock a year

```
bookbot periods.lock --period 2025 --reason "Return filed"                 # a dry run: shows the lock
bookbot periods.lock --period 2025 --reason "Return filed" --no-dry-run    # writes it
bookbot snapshot.write --no-dry-run                                         # records the closed year
bookbot check.all
```

Give `--book ID` when the repo has more than one book. Give `--on YYYY-MM-DD` for a lock date other than today.

The lock is an entry in the locks file of the book (books.yaml `locks`):

```
2025-12-31 custom "year-lock" "2025" "<sha256>"
  version: "2"
  locked_on: "2026-02-01"
  reason: "Return filed"
  entries: "412"
```

Next to the locks file, `locks/2025.txt` holds one short hash for each locked entry. It has no amounts and no
names. bean-check uses it to name the entries that changed.

The digest covers the transactions, balances, pads, opens and closes dated in the year: the date, flag, payee,
narration, tags, links and postings. Metadata is not in it. A fix to metadata does not break the lock. The plugin
option `scope=<regex>` locks only the entries of some accounts (for example those of a tax return).

## Lock a month

```
bookbot periods.lock --period 2026-01 --no-dry-run
```

A month lock adds two entries: `custom "period-close" "2026-01"` (dated on the lock date) and
`custom "month-lock" "2026-01" "<sha256>"` (dated on the last day of the month). The main file must load the plugin
`bookbot.periods.month_lock`. `bookbot init` adds it. Set the plugin option `lock_opens=false` to exclude `Open` and
`Close` directives from the month-lock digest (the default is `true`, keeping existing digests unchanged).

## When it refuses

`periods.lock` writes nothing when:

- the book has a load error,
- the period has not ended (the lock date must be after its last day),
- a line of the period waits for a decision (flag `!`); when `year_lock` configures `scope=<regex>`, this refusal is
  scoped to transactions with an account matching that regex,
- the period is locked already (a relock needs `--relock`),
- a relock has no `--reason`, or would change nothing.

It writes under the ledger lock. Then it loads the book again. If that load has an error, every file goes back. One
error does not count in a relock: the broken lock of a period that covers the same days (see "A month and its year").

## Relock after an owner-approved change

A locked period changes only with the owner's approval. Then:

```
bookbot periods.lock --period 2025 --relock --reason "Owner approved: a refund was booked twice" --no-dry-run
bookbot snapshot.write --allow-closed-change --no-dry-run
bookbot check.all
```

The relock replaces the lock entry and its fingerprint file. It keeps a comment line with the date, the old digest
and the reason. Record the decision in `docs/decisions.md` too.

The snapshot refuses a change of a closed year unless you give `--allow-closed-change`. That is the second gate:
the lock and the snapshot must both agree to a change.

With no snapshot file, there is nothing to compare with. So when the books have a closed year or month and the
file is missing, `snapshot.write` refuses. If the file was deleted, restore it from git. If this is the first
snapshot of books that are locked already, give `--first`.

## Seal the prices of an older snapshot

A lock does not cover `price` entries: the snapshot seals them. A snapshot that bookbot 0.5.0 wrote has no price
seal, and `bookbot snapshot.write --no-dry-run` leaves it as it is until an entry changes, so an upgrade alone changes
no file. To seal the prices of the closed periods now:

```
bookbot snapshot.write --seal-prices                 # a dry run
bookbot snapshot.write --seal-prices --no-dry-run
```

Check the prices of the closed periods first: the seal takes them as they are today. It adds the seals and the versions
of bookbot and Beancount to the file. When no entry changed, each digest in the file stays the same. It refuses a
changed closed period as before, and a second run changes nothing. `unsealed` in the result lists the books that have
closed periods and no price seal in the file. `bookbot doctor` warns about prices in a closed period that no snapshot
seals.

### A month and its year

One approved change can break two locks: a change in March 2025 breaks the lock of 2025-03 and the lock of 2025. Relock
each one, in any order. The first relock works although the other lock is still broken, and its `next` gives the exact
command for the other one:

```
bookbot periods.lock --period 2025-03 --relock --reason "Owner approved: a refund was booked twice" --no-dry-run
bookbot periods.lock --period 2025 --relock --reason "Owner approved: a refund was booked twice" --no-dry-run
```

Until both are done, `check.all` fails, and the result says so. A year lock of version 1 (an old one) covers every entry
up to its date, so it overlaps the months and the years before it too. Any other load error still stops a relock: the
broken lock of other days, a failed balance, a line that cannot be read.

A repo can name its relock command in books.yaml (`names.year_relock_command`, with `{year}`). The error of a
broken year lock then shows it. `bookbot init` sets it to `bookbot periods.lock ... --relock`.

## List the locks

```
bookbot periods.list
```

It shows each lock: the book, the period, the date, the reason, the number of entries, and whether it holds.
`bookbot check.all` checks the locks too, also in a book that does not load the plugins.

## The load cache

Beancount keeps a load cache for a ledger that loads slowly. The cache does not see a change of a fingerprint file
alone. A lock or relock always changes the locks file too, so the next load runs the plugins again. After an upgrade
of bookbot or Beancount, run the first check with `BEANCOUNT_DISABLE_LOAD_CACHE=1` (see the README).
