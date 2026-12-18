---
name: books-undo
description: See the recent changes to the household books and undo the last one, with a preview first. Use it when the owner says "undo that", "I made a mistake", "what changed", or types /books-undo.
---

# Undo the last change

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits.

1. `history_list`: show the last few changes in words (when, what, how many transactions).
2. Say plainly: only the newest change can be undone. `changes_undo` takes back one change, the most recent one.
   Running it a second time does not go further back: it undoes the undo (the change comes back).
3. `changes_undo` with `dry_run: true`: say what would go back, from the lines `undo: ...` (an entry that goes away),
   `bring back: ...` and `change back: ...` of the preview.
4. When the owner says yes, the same call with `dry_run: false`. The owner types the word in the confirmation box.
5. A change in a closed month cannot be undone: say so plainly.
6. A new bank (`sources_add`) is not undone here: `changes_undo` refuses that change, because it is a change of the
   setup (`sources.yaml`). A bank step with no file in its folder does nothing, so it does no harm; removing it is a
   setup task for the skill `books-setup`.
7. A dashboard page is not undone here: when the last change was a page, use `dashboards_remove` with that page.
8. Settings that Claude or the owner changed (`.mcp.json`, `.claude/settings.json`) do not stop an undo, and the undo
   does not touch them. Another file with a change that is not saved does: say which one, and change nothing.
