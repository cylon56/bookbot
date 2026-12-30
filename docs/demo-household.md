# Rehearse the household demo

One page to show bookbot to a household, or to rehearse before you do: what to press in the browser, what to say to
Claude, what appears, and what to do when it does not. All the data is invented. It takes about 30 minutes. The browser
alone (parts 1 and 2) takes 15.

You need git, uv, bookbot with its `mcp` extra, and Claude Code, installed as in the README ("Start with Claude" for
Claude Code, the [five-minute demo](../README.md#terminal-demo) for git, uv and bookbot). `bookbot doctor` says what is
missing. On Windows, the commands are the same in PowerShell; use `;` where a line here has `&&`.

## 1. Make the demo book (in a terminal)

Start in your home folder (`cd ~`; on Windows, that is `C:\Users\<you>`, outside OneDrive):

```
cd ~
bookbot init mybooks --household --demo
cd mybooks
```

It says `Made a household book with invented sample data, ...`, then `Checks: all 3 pass.` The book holds about six
months of an invented household, up to today, five lines that wait for a decision, and a card statement in
`inbox/everyday-card/` that is ready to import. Add `--demo-end 2026-12-10` to get the same book on each run.

**A new computer: give git a name and an email first.** Each change that the household approves is saved as a git
commit, and git refuses a commit with `Author identity unknown` until it has them. Check, and set them once (any name
and email; they stay in the books' history on this computer):

```
git config --global user.email
git config --global user.name "Sam Example"
git config --global user.email "sam@example.com"
```

The first line prints the email if one is set; then skip the other two. To give them to this folder only, run the two
lines without `--global` after `git init` below. Now save the first version:

```
git init
git add -A
git commit -m "The demo books"
```

## 2. In the browser, with no Claude

```
bookbot open
```

It says `Your books are open at http://127.0.0.1:5077/`, and the browser shows **Overview**. The server goes on in the
background. Each save here is a preview in plain sentences, then one click. Nothing asks for a word.

1. **Overview.** Press the card "Went out": the transactions behind the number. Press one of them, then **Next**.
2. **Money flow.** Choose another month. Press a part of the picture. Then "Show as a list": the same numbers.
3. **To sort.** Five lines wait. Choose a category for one store, press "Look them over", then **Save**. At the top of
   the page, press **Undo**, then **Put it back**.
4. **+ Add cash.** 12.50 at "Farm stand", for Groceries. Look it over, and save.
5. **Data & Connections.** "Everyday card" says that one file waits. Press **Check now**. It shows 5 new lines, 2 that
   will wait. Nothing is in the books yet. Press **Confirm**. Then "Open the lines that wait".
6. **Add a bank file.** Press "Add a bank file" and choose any PDF: the page says why it cannot read it, and what to
   download instead.
7. **Connect a bank.** Press "Connect a bank (SimpleFIN)" to show the box for the token, and close it. With a token of
   the demo bank of SimpleFIN Bridge you can go on: choose the accounts, give them names, look at the starting balances,
   save, check, confirm.
8. **Automatic checks** are off. Turn them on and off again, and show the time.
9. **Settings.** Give an account another name, look it over, save, and see it on Accounts. "Recent changes" has all of
   the above, with Undo on the newest one. "Is everything OK?" says so in words.
10. Close the browser. Open the books again with `bookbot open`: they are as you left them.

To show that no mouse is needed: load Overview again and press Tab until "+ Add cash" has a line around it, then Enter.
Type the amount, Tab, the store, Tab, Space, a part of the category, Enter. Tab to "Look it over", Enter, and Tab to
**Save**. Escape leaves a dialog at any time, and it asks first when something is not saved.

The browser check of the bookbot repo does these steps by itself, on this same demo, and saves a picture of each page
and dialog: `uv run python scripts/browser_check.py --screenshots-dir pictures`. Use such pictures for a guide or a
report, never one of real books.

To go on with Claude below, take back nothing: the lines that you sorted here do not wait any more, so Claude shows
fewer. For the numbers as they are written below, make a new demo in another folder.

## 3. Lock Claude Code in the folder

```
bookbot mcp lock-household
bookbot mcp lock-household --no-dry-run
git add .claude/settings.json && git commit -m "lock-household"
```

The first line is a dry run: it shows the rules and ends with `Nothing changed yet (a dry run).` The second writes
them and ends with `Locked: Claude Code in this folder can no longer run commands, change files or use the web.` From
now on, every change goes through bookbot, and bookbot asks you to type a word before it writes.

## 4. The weekly loop, with Claude

Start Claude Code in the folder: `claude`. If it was open there before the lock, quit it (`/exit`) and start it
again, so that it reads the lock. When it asks whether you trust the folder, say yes. Then say these, one at a time.

Each change goes the same way. Claude shows a preview in plain words and asks whether to go ahead: say yes. Claude
Code asks whether it may use the tool: answer **Yes**. Then bookbot's box shows the change again and asks for a word.
Type the word only when the box shows what you asked for; else press Esc, and nothing changes.

1. Say **"Import the new card statement in the inbox."** The box says `If you type REFRESH, bookbot will run
   everyday-card ...` and lists 5 new entries; the 2 that wait for you are marked `!`. Type `REFRESH`.
2. Type **`/books-review`**. Claude shows the 7 lines that wait, with a proposal where it can tell, and "not sure"
   where it cannot. Answer for the ones you know ("Wildmere Books is Personal, the ATM withdrawal is cash"); the
   others can wait. The box lists each decision. Type `DECIDE`. If Claude offers something that you did not ask for
   (a rule, say), say no.
3. Say **"Always put Wildmere Books under Personal."** The box shows the rule and how many entries have that payee.
   A rule sorts new imports only; it changes no entry that is in the books. Type `RULE`.
4. Say **"Undo the last change."** The box names the newest change (the rule) and its file. Type `UNDO`.
5. Say **"Which statements are missing?"** (or type `/books-find-records`). Claude lists each import step, the last
   day that the books have, and the months with no line. It names no bank file and no amount. Nothing to type. In
   the demo nothing is missing: the card has every month. Claude may add that the checking account has no import
   step, so it cannot tell for that one; that is how the demo is made.

Then open the page of the books. In a terminal, in the folder: `bookbot view`. It opens a read-only page in the
browser: money in, money out, "Not sorted yet", net worth, and the lines that wait. `bookbot view --no-browser`
writes the page and prints its path instead.

To go on: [`finding-records.md`](finding-records.md) for real statements, [`init.md`](init.md) for the launcher
(`bookbot shortcut`, a dry run; `--no-dry-run` puts "My Books" on the Desktop).

## When it does not go as planned

- **`Author identity unknown`** at a commit, or a change that says that the commit failed: give git a name and an
  email (step 1), then ask Claude again.
- **Claude says that the books tools are not connected**, or uses no `books` tool: quit (`/exit`) and start
  `claude` again in `mybooks`, and accept the trust question. The `client` row of `bookbot doctor` checks it.
- **`the server needs the MCP SDK`**: install bookbot again with `[fava,mcp]`, as in the README.
- **No box appears**, or Claude says that the client cannot ask: use Claude Code in a terminal; it shows the box.
  Nothing was written.
- **You typed the word by mistake**: say "Undo the last change." It takes back the newest change only. If that does
  not work from Claude, in a terminal in the folder: `bookbot changes.undo` (it shows what it would undo), then
  `bookbot changes.undo --no-dry-run`.
- **Claude asks you to type the word in the chat, or asks for a password**: do not. The word goes only in bookbot's
  box, and bookbot never needs a password.
- **A page is empty or looks broken**: open `http://127.0.0.1:5077/_bookbot/help`. It opens always, undoes the last
  change, and puts the standard pages back.
- **`another program uses the port 5077`**: another demo or other books are open. Give `--port 5078`.
- **A file is refused with `CSV QUOTE`**: the bank file has a stray quote mark. Download it again; nothing of that
  file was imported.

## Windows checklist (hands-on)

Native Windows is provisional. Tick each box on a real PC, in PowerShell, and note what you saw where it differs.

- [ ] `winget install --id Git.Git -e`, then uv (`irm https://astral.sh/uv/install.ps1 | iex`), in a new window.
- [ ] bookbot installs with `--python 3.13` after `uv tool install` (README), and `bookbot doctor` shows no problem.
- [ ] `cd ~` then `bookbot init mybooks --household --demo`: the folder is in `C:\Users\<you>`, not in OneDrive.
- [ ] `git config --global user.email` prints an email (or set name and email as in step 1).
- [ ] `git init`, `git add -A`, `git commit -m "The demo books"` work, with no warning about line ends.
- [ ] `bookbot mcp lock-household`, then `--no-dry-run`, then the commit of `.claude/settings.json`.
- [ ] `claude` in `mybooks`: the `books` tools answer (for example "What is waiting?").
- [ ] The import: the box shows 5 new lines; after `REFRESH` the checks pass.
- [ ] `/books-review`, then `DECIDE`: the lines that you decided leave the waiting list.
- [ ] "Always put Wildmere Books under Personal.", then `RULE`.
- [ ] "Undo the last change.", then `UNDO`: the rule is gone.
- [ ] "Which statements are missing?" answers with the step and its last day.
- [ ] `bookbot view` opens the page in the browser; names, months and amounts read right.
- [ ] `scripts/windows/setup-bookbot.cmd` on a computer with no Git and no uv: the demo opens. Run it again: the same.
- [ ] `bookbot shortcut --claude`, then with `--no-dry-run`: two `.cmd` files on the Desktop.
- [ ] Double-click "My Books": the pages open in the browser, and no window stays open but the browser.
- [ ] Double-click "My Books (Claude)": Claude Code opens in the books folder and asks its usual questions.
- [ ] The browser part of this page (part 2), all ten steps, and then "+ Add cash" with the keyboard alone.
- [ ] The pages at 200% zoom (Ctrl and +): nothing scrolls sideways but a wide table or chart in its own box.
- [ ] `bookbot shortcut --sign-in --no-dry-run`, sign out and in: no window opens, and "My Books" opens at once.
- [ ] Turn on the automatic checks, let the computer sleep over the time, and wake it: the check runs one time.
- [ ] `bookbot update` says which version there is. With `--no-dry-run` it installs it, and the books open again.

## For the maintainer: Claude Desktop (on a Mac)

Not tested yet. Note the Claude Desktop version and what you saw.

- [ ] In the books folder, add `.claude/skills/probe-model/SKILL.md` with `model: haiku` in its frontmatter and a
  body that asks the model to name itself. Open the folder in Claude Desktop, type `/probe-model`, and note which
  model answers (and whether the skill shows at all). Then delete the skill.
