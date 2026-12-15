# Use two devices safely (Linux and Windows)

You have two computers, for example a Linux laptop and a Windows PC, and you want your books on both. This page says
how to do that without losing a change or getting the same bank line twice. It works the same with a Mac.

The short form: **one computer makes changes, the other only looks, and the backup goes one way.**

## Rule 1: one primary device for imports and edits

Pick one computer, the **primary device**. Do every import, decision, edit, rule and lock there, and nowhere else.

Why: your books are a git repository. Each import adds lines to the end of `books/<book>/imports/<year>.beancount`,
and a lock changes `books/snapshot.json`. If two computers both add lines to the same file, git
cannot join the two versions by itself: you get a merge conflict in your money records, and you must sort it out by
hand. With one primary device, that never happens.

## Rule 2: a one-way backup, never a synced folder

Keep a backup that goes from the primary device to somewhere safe, and only in that direction. Two good ways:

- **A private git remote** (for example a private repository on GitHub, GitLab or your own server). On the primary
  device, after each change: `git push`. Make sure it is private: the books hold your balances and payees.
- **A git bundle on an external drive.** One file with the whole history:

  ```
  git bundle create /path/to/drive/books.bundle --all
  ```

  To get the books back from it: `git clone /path/to/drive/books.bundle books`. A bundle is not encrypted: anyone
  with the drive can read your books. Keep the drive somewhere safe, or use a drive that your system encrypts.

Both hold what git holds: the files of the books and their history. They do not hold `inbox/` (your bank exports)
or `.ingest/` (the saved answers of the bank services, and the MCP audit log): git ignores those folders on purpose.
Keep your own copy of the bank exports if you want them.

Never edit the books on two devices at once, and never pull changes back from the backup into the primary device
unless the primary device is lost.

**Never keep the books folder inside OneDrive, Dropbox, Google Drive or iCloud Drive.** A sync service copies files
while git and bookbot write them. It can save half of a change, make "conflicted copy" files next to your ledger,
break the `.git` folder, or hold a file open so that a write fails. bookbot's file locks keep two programs of one
computer apart; they do not reach across a sync service to another computer. `bookbot doctor` warns when the books
are in a cloud-synced folder, but it cannot see each kind of sync: on a Mac, "Desktop & Documents Folders" in
iCloud Drive syncs `~/Desktop` and `~/Documents` with no sign that doctor checks. Keep the books in a folder of
their own in your home folder (`~/books`). On Windows, the `Documents` folder is often synced by OneDrive: keep the
books in `%USERPROFILE%\books` (`C:\Users\<you>\books`).

## Rule 3: a synced folder is fine as a drop box for files, never for the books

A synced folder (OneDrive, Dropbox, Google Drive) may carry two kinds of file between your devices, and nothing
else: raw bank exports (this rule), and the read-only pages of Rule 4. Never the books folder, never the git
repository.

If you download a bank or card export on the second device, put it in the synced folder. On the primary device, copy the file from the drop box into `inbox/<source>/`
of the books, then import it there.

The export holds your transactions: delete it from the drop box when it is imported, if you do not want it kept in the
cloud.

## Rule 4: on the second device, look, do not change

To see your books on the second device, take a page that cannot change anything:

- **`bookbot view`** on the primary device writes one HTML file of the books: your month, what waits, spending,
  income, cash, cards, net worth, and your own dashboard pages. No server, no script. Copy the file to the second
  device (a USB stick, or the synced folder of Rule 3) and open it in a browser:

  ```
  bookbot view --no-browser --out ~/my-books.html
  ```

- **`bookbot export --year 2026 --out ~/books-2026`** on the primary device writes CSV files, a printable
  `summary.html` and a `manifest.json` for a year: the same numbers your CPA gets.

Both are snapshots: they do not update by themselves. Make a new one after the next import. And both hold your
money: treat the copy as you would a bank statement. See [export-and-view.md](export-and-view.md).

## Rule 5: moving the primary device

You can move the primary device later, for example from Linux to Windows or from Windows to Linux. bookbot makes
this clean:

- `bookbot init` writes `.gitattributes`, so every text file of the books has LF line ends on every system. A
  checkout on Windows does not change the bytes, so the fingerprints of your locked years still match.
- bookbot reads and writes each file as UTF-8 on every system, so a name like "Café" or "€" stays the same.
- `books/snapshot.json` records the bookbot and Beancount versions that wrote it.

The steps:

1. On the old device: commit, run `bookbot check.all`, and push (or make a bundle).
2. **Install the same bookbot version on both devices.** An older bookbot (0.5.0) cannot read a snapshot that a
   newer one wrote. Upgrade both together.
3. On the new device: clone the books into the user's home folder (on Windows, `%USERPROFILE%\books`), then run
   `bookbot doctor` and `bookbot check.all`.
4. Set up what belongs to one computer only, again:
   - Claude: `bookbot mcp setup --client claude-code --no-dry-run` (the path in `.mcp.json` is of one computer).
     With a token (not a household book), make a new one: `bookbot mcp token mint --name new-laptop --keychain`, and
     revoke the old one.
   - SimpleFIN: its key is in the old computer's safe for secrets, and it does not travel with git. Make a new setup
     token at SimpleFIN Bridge, claim it on the new device (`bookbot simplefin.claim --step <id>`, then with
     `--no-dry-run`), and revoke the old one there.
   - The launchers: `bookbot shortcut --no-dry-run`.
   - A step of `sources.yaml` that runs a command of your own (not a connector) must be a program of the new system:
     on Windows, no `sh -c`.
5. From now on, the new device is the primary device. Stop importing on the old one: remove its launchers, and do
   not drop bank files in its `inbox/` any more. If it still has a SimpleFIN step, its key was revoked in step 4, so
   it can fetch nothing. The old one only looks (Rule 4).

**Never mix WSL and native Windows on one books folder.** On Linux, macOS and WSL, bookbot locks a file with `flock`;
on native Windows, with a Windows byte lock. The two do not see each other, so a run in one and a write in the other
at the same time are not kept apart. Pick one for each books folder.
