---
name: books-month
description: A plain-words summary of a month of the household books - money in, money out by category, the biggest items, and what still waits to be sorted. Use it when the owner asks "how did we do this month", "where did the money go", or types /books-month.
---

# A month in plain words

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits.

1. `check_all`. If a check fails, say in one sentence that something does not add up, and offer to look first.
2. Ask which month, or take the last full month.
3. `tx_find` with `since` and `until` for that month (and `limit` 200; if 200 come back, ask for fewer days at a
   time): add up money in and money out by category. Show a short table, largest first, then the
   total in, the total out, and the difference ("you saved" or "you spent more than came in").
4. Name the three biggest single items.
5. `review_list`: say how many transactions still wait to be sorted, and offer `/books-review`.
6. For charts, the owner can open the dashboards: a double-click on "My Books (Dashboards)", or `bookbot fava` in a
   terminal.

Facts only. Never advice on what to buy, sell or invest.
