# The golden-oracle corpus

A small, invented household book (2025 and 2026) for `tests/bookbot/test_golden_corpus.py`. Every name and amount is
made up. It has, on purpose:

- monthly salary, rent, groceries, utilities, a card paid in full each month, and a monthly transfer to savings;
- split transactions (`Target`: groceries and home supplies on one card line), a refund (a negative expense) and
  balance assertions;
- lines that wait for a decision (a `!` line and an `Expenses:Uncategorized` line in November and December 2026);
- euros (`EUR`, with `price` entries) and pounds (`GBP`, with no price: unpriced on purpose);
- an index fund (`10 VTI {250.00 USD}`, with later prices) and a stock with no price (`5 HOOL {100.00 USD}`);
- a closed month (`period-close` for 2026-01, with no fingerprint); the test seals 2025 and 2026-02 in its copy
  with `periods.lock`, and changes a locked entry in other copies to see the lock check fail;
- tags for a CPA (`#medical`, `#charity`, `#tax-deductible`, `#tax`);
- `custom-dashboards.yaml` with each of the five panel kinds.

The test runs `check.all`, then asks beanquery (an independent query engine) the same questions as the custom
dashboards, `export.summary` and `bookbot view`, and wants the same numbers to the cent.

The ledger files were written once by a small script and are plain fixtures now. A change by hand keeps the test
meaningful: the test takes its expected numbers from beanquery, not from constants (except a few named checks, such
as 10 VTI at 290.00).
