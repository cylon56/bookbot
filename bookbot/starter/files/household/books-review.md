---
name: books-review
description: Sort the waiting transactions of the household books (the ones bookbot could not sort itself) - show them in a clear table with a suggested category for each, then save only what the owner approves. Use it when the owner says "sort my transactions", "what is waiting", or types /books-review.
---

# Sort the waiting transactions

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits.

1. `review_list`. If nothing waits, say so and stop.
2. For each one, look for evidence in the books only: earlier transactions of the same shop (`tx_find`), and the
   categories in the result (`open_categories`). A `category_hint` is a hint from the bank or the app, not a decision.
   Not every line is spending: `open_transfers` in the result has the transfer and cash accounts. A payment
   from the bank to the credit card is a transfer: suggest `Assets:Transfers:Card-Payments` (both sides of the
   payment meet there and cancel). Cash from an ATM is not spent yet: suggest `Assets:Cash`. A refund shows as
   "refund 12.99 USD" in the preview: it goes to the category of the purchase.
3. Show one table: date, who, amount, your suggestion, why. Write "not sure" when the evidence is thin. Wait.
4. Save only the ones the owner approved, at most 15 in one batch: `review_decide` with `dry_run: true`, say the
   preview in words, then `dry_run: false` with `commit: true`. The owner types DECIDE in the confirmation box.
   A line `Note: ...` in the preview is a warning (for example a paycheck that goes to a spending category): say it, and
   ask before you go on.
   When a line needs more than a category (a split, a better name, a new category or a rule), use `plan_apply` for the
   batch: at most 15 rows, each edit with `import_id` (or `tx_id`) and with `was`, the date and the amount that you saw.
   It has no `commit` (a real run always saves), and the owner types APPLY. Cash from an ATM: `cash_add` with the
   `import_id` and `settle` says what became of it (the owner types CASH).
5. After each batch, call `review_list` again before the next batch: a change gives the lines below it a new `tx_id`,
   so the old list no longer fits.
6. When the owner sorted the same shop the same way before, offer a rule so that bookbot sorts it next time:
   `rules_add` (a preview first, then `dry_run: false` with `commit: true`; the owner types RULE). Not for a shop
   that sells many kinds of things.
