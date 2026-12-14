---
name: books-import
description: Import a new bank or card statement (a CSV or OFX file the owner put in the inbox folder) into the household books, with a preview first. Use it when the owner says "import my statement", "I downloaded my bank file", or types /books-import.
---

# Import a statement

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits.

1. Ask which bank or card it is, never an account number. The file goes in the folder `inbox/<source>/` of the books
   (the owner can open it in Finder or Explorer). Do not read the file itself.
2. `pipeline_plan`: is there a step for that bank? If none, say that the bank is not set up yet, and that the skill
   `books-setup` does that once. If the books are locked down (`bookbot mcp lock-household`), that setup needs the
   lock taken away first: the owner runs `bookbot mcp lock-household --unlock --no-dry-run` in a terminal, starts
   Claude again, does the setup, then locks again (`bookbot mcp lock-household --no-dry-run`). You cannot run these.
3. `pipeline_execute` with `only: ["<step>"]` and `dry_run: true`. Say the result in words: how many new
   transactions, how many wait to be sorted, and any warning (for example a file that was not read).
4. When the owner says yes: `pipeline_execute` with `only: ["<step>"]`, `commit: true`, `dry_run: false`. The owner
   types REFRESH in the confirmation box.
5. Then offer to sort the waiting ones: `/books-review`.
