---
name: books-undo
description: See the recent changes to the household books and undo the last one, with a preview first. Use it when the owner says "undo that", "I made a mistake", "what changed", or types /books-undo.
---

# Undo the last change

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits.

1. `history_list`: show the last few changes in words (when, what, how many transactions).
2. Ask which one. Only the newest change can be undone; an older one needs the ones after it undone first.
3. `changes_undo` with `dry_run: true`: say what would go back.
4. When the owner says yes, the same call with `dry_run: false`. The owner types the word in the confirmation box.
5. A change in a closed month cannot be undone: say so plainly.
