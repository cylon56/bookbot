"""Typed, dry-run-first edits of the books, so that an agent never edits a .beancount file by hand.

  bookbot.edit.ops      review.list, review.decide, tx.find, tx.edit, tx.add, accounts.add, rules.add, cash.add,
                        and plan.apply: many of these changes in one write and one commit
  bookbot.edit.history  history.list, changes.undo
  bookbot.edit.core     the parts they share: the tx_id and the import_id, the locked periods, the text edits,
                        the checked write

Each write is a dry run by default. A real write takes the ledger lock, finds its entries again (a stale tx_id fails
closed), writes, runs check.all and puts every file back when a check fails. With `commit` it commits only the files
that it wrote. On MCP and on the api surface a real write needs the word of the operation (DECIDE, EDIT, ADD, ACCOUNT,
RULE, CASH, APPLY, UNDO). None of them changes a locked year or month.
"""
