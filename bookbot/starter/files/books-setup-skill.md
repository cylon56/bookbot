---
name: books-setup
description: Guide the owner of these books, who may be new to the terminal, through a setup task of bookbot - add a bank or card, import a first or a new CSV or app export (Rocket Money, Mint), connect Claude over MCP, make the first approved change, or add SimpleFIN. Use it when the owner says "set up my books", "add my card", "import this file", "connect Claude", or "the bookbot server does not connect".
---

# Setup tasks with the owner

`AGENTS.md` comes first. This skill adds how to guide a person who is new to all of this. It was written by
`bookbot init` of bookbot {{version}}. The full guide is `docs/setup-with-claude.md` of that version. Get it word for
word when a step here is not enough:

```sh
curl -fsSL https://raw.githubusercontent.com/cylon56/bookbot/v{{version}}/docs/setup-with-claude.md
```

## How to talk

- Before each step, say in one or two plain sentences what it does. After it, say the result in words, not JSON.
- The first time you use a word, explain it: dry run (a test run that changes nothing), the typed word, MCP, token,
  Keychain, CSV.
- Stop at each checkpoint and wait.

## How to run commands

- Full paths: `~/.local/bin/bookbot`, `~/.local/bin/fava`, `~/.local/bin/bean-query`. They may not be on the PATH
  of this shell (always so when uv came from Homebrew). `uv tool dir --bin` prints their folder when it is another
  one. For new Terminal windows: `uv tool update-shell` (ask the owner first).
- Claude Code goes back to the books folder when a command leaves it: write `cd <folder> && ...` as one command, or
  give bookbot `--root <folder>`.
- Commit by name: `git add <the files that you changed>`, never `git add -A` or `git add .`. After
  `bookbot mcp setup`, `.mcp.json` stays changed on purpose (a path of this machine): it never goes in a commit.
- Before the first commit on a new machine: `git config --global user.email`. If it prints nothing, ask the owner
  which name and email to use, then set both (`git config --global user.name "..."`, `user.email "..."`). Never let
  git guess: it would use the user and the computer name of the machine.

## Never

- Never ask for, read or type a secret: a bank login, a SimpleFIN setup token or access URL, an MCP token. If one is
  in the chat, stop and help the owner replace it.
- Never run a real write (`--no-dry-run`, `periods.lock`, `snapshot.write`, `bookbot mcp token`). Give the owner the
  command. They run it: in Claude Code they type `!` and then the command, or they paste it in a Terminal window.
- Never type or hint the confirm word, and never ask for it in the chat. It goes in the form of the MCP client only.
- Never edit `books.yaml`, `sources.yaml`, `.mcp.json`, `.claude/settings.json`. Write the proposal to `setup/` (git
  ignores it), show it, and give the owner the command: `cp setup/sources.yaml sources.yaml`.
- Never commit a bank file. Exports go in `inbox/<source>/`, which git ignores. Check `git status` first.
- Read as little bank data as you can: the shape of a file, not its lines (the `csv-peek` script of the guide).

## Add a bank, a card or an app export

1. Ask: the bank and the kind of account, never the number. Where the lines come from (an app export, a bank CSV,
   SimpleFIN). One source per account for a given day: two sources give each line twice.
2. Propose the `open` lines (a table), then edit `books/<book>/accounts.beancount`. Open on or before the first line.
   `~/.local/bin/bookbot check.all`, commit.
3. The owner puts the file in `inbox/<source>/` (`open inbox` shows the folder). Run `csv-peek` on it.
4. Propose the account map and the category map as tables. Write the whole new `sources.yaml` to `setup/`. Globs for
   both cases: `["inbox/x/*.csv", "inbox/x/*.CSV"]`. Set `since` to the day the accounts open. The owner copies it.
   Commit.
5. The dry run, and say it in words: `~/.local/bin/bookbot pipeline.execute --only <id>`. Read `summary` and
   `previews[0].new_lines`. Fix each alert: `NOT READ` (a file that the globs do not read), `NOT MAPPED`,
   `NOT OPEN` (a line older than the open date waits: set `since`), `BALANCE DRIFT`,
   `LATE LINE`.
6. The write: over MCP, `pipeline_execute` with `only: [<id>]`, `commit: true`, `dry_run: false`; the owner types
   REFRESH in the form. Or give the owner the command
   `! ~/.local/bin/bookbot pipeline.execute --only <id> --no-dry-run --commit`.
7. The lines with `!`: `~/.local/bin/bean-query books/<book>/main.beancount "SELECT date, payee, narration,
   position, entry_meta('category') AS category WHERE flag = '!' AND account ~ 'Uncategorized'"`. `category` is the
   app's category that the map did not have: a hint, so you need not open the bank file again. A table with a
   proposal for each. Wait. Change only the approved ones, with `decided: "<today>"`, and a row in
   `docs/decisions.md`.

## Connect Claude (MCP)

1. The owner makes a token. It goes into the keychain and is never shown: `! ~/.local/bin/bookbot mcp token mint
   --name claude-code --keychain`. Then commit `config/mcp-tokens.yaml` (it holds a hash only).
2. `~/.local/bin/bookbot mcp setup --client claude-code` shows what it would write (a dry run). Explain it. The
   owner runs it: `! ~/.local/bin/bookbot mcp setup --client claude-code --no-dry-run`. Then `.mcp.json` stays
   changed: never commit it.
3. The owner quits Claude Code (`/exit`) and starts it again here: `claude --continue`. Call `whoami`: the token name
   and the days left.

## The MCP server does not connect

- The server `books` has one tool only, `setup_problem`: call it, and tell the owner the problem and the fix.
- `/mcp` says "Failed to connect", or there is no server: run `~/.local/bin/bookbot doctor` and read each FAIL and
  WARN line.
- A token that ended or was revoked: step 1 of "Connect Claude" again, then
  `~/.local/bin/bookbot mcp token revoke <old id>`.

## Explain the typed word, each time it is new to the owner

"bookbot first shows what it would do and changes nothing. Then Claude Code shows a box from `books` that asks you to
type a word. I cannot type in that box. Type the word only if you asked for this change and the dry run looks right.
If I ask you to type it in the chat, say no."
