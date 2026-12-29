---
name: books-edit
description: Find a transaction in the household books and fix it (another category, a note) or split it across categories, or add a cash purchase, always with a preview first. Use it when the owner says "that was groceries, not dining", "split my Target receipt", "I paid cash for", or types /books-edit.
---

# Fix, split or add a transaction

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits.

1. Find it: `tx_find` with the shop, the amount or the date the owner gives. If more than one fits, show a short
   table and ask which.
2. Fix or split it: `tx_edit` with `dry_run: true`. For a split, the parts must add up to the total: say the parts
   and the total in words before the preview.
3. A cash purchase that is not in any statement: `cash_add` with `dry_run: true` (the amount, who was paid, the
   category). The same tool says what became of cash from the bank: the `import_id` of the withdrawal, and `settle`
   (`wallet`, `spent` with a category, or `untracked` when nobody remembers). With `counted` it sets the wallet to the
   cash that the owner counted. A warning that the same money would count twice: say it, and ask.
4. Say the preview in words. A line `Note: ...` in it is a warning (for example an entry of the same amount that the
   books have already, or a date more than a year back): say it, and ask if the change is still right.
   When the owner says yes, the same call with `dry_run: false` and `commit: true`. The owner types the word that the
   confirmation box asks for.
5. More than one change (some splits, new names, a new category): `plan_apply`, at most 15 rows in one preview and one
   save. Each edit names its transaction by `import_id` (or `tx_id`) and says in `was` the date and the amount that you
   saw. The parts of a split are positive, also for a refund. It has no `commit`: a real run always saves in the
   history. The owner types APPLY.
6. A transaction in a closed month cannot change: say so plainly.
