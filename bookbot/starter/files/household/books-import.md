---
name: books-import
description: Import a new bank or card statement (a CSV or OFX file the owner put in the inbox folder) into the household books, with a preview first. Use it when the owner says "import my statement", "I downloaded my bank file", or types /books-import.
---

# Import a statement

Follow the skill `books-household`: plain words, bookbot tools only, no commands, no file edits.

1. Call `inbox_status` to see which files wait. Ask which bank or card it is, never an account number. The file goes
   in the folder `inbox/<source>/` of the books (the owner moves it there in Finder or Explorer; you cannot move a
   file). Do not read the file itself. When the owner cannot find the file: `/books-find-records`.
2. `pipeline_plan`: is there a step for that bank? If there is, go to step 3. If none, add the bank:
   - `connectors_peek` with the path `inbox/<folder>`: the kind of the file, its lines and dates, and the presets
     that read a CSV (or the account keys of an OFX file). Never read the file itself.
   - Propose in words: the name of the bank, a short step id (`chase-card`), the folder, the account of the books it
     goes to (an open bank or card account; `accounts_add` first if it is missing), and the preset or the key.
   - `sources_add` with `dry_run: true`. Say the preview in words: which bank goes to which account, the files, how
     many lines a first import adds, and the money out and the money in (if money out looks like money in, the preset
     is wrong: try another one that peek suggested). Say each `Note:`.
   - When the owner says yes, the same call with `dry_run: false`. The owner types SOURCE in the confirmation box.
   - A CSV that no preset reads, a file with several accounts, or a change of a step that exists is a setup task for
     the skill `books-setup`, not for you.
3. `pipeline_execute` with `only: ["<step>"]` and `dry_run: true`. Say the result in words: how many new
   transactions, how many wait to be sorted, and any warning (for example a file that was not read).
4. When the owner says yes: `pipeline_execute` with `only: ["<step>"]`, `commit: true`, `dry_run: false`. The owner
   types REFRESH in the confirmation box.
5. Then offer to sort the waiting ones: `/books-review`.
