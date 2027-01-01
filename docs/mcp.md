# The MCP server

bookbot has an MCP server. By default, an MCP client (Claude Code, Claude Desktop, or another) starts it and talks
to it on stdio; on stdio it is for the owner of the books only. Passing `--http` starts the Streamable HTTP MCP
server (`bookbot mcp serve --http`), which supports token roles, entity scoping, and optional Cloudflare Access JWT
verification (see [host-kit.md](host-kit.md) and [SECURITY.md](../SECURITY.md)). The server gives the operations of
your repo to the agent as tools.

```
bookbot mcp serve --root /path/to/books        # The client runs this. So does `bookbot-mcp --root ...`.
bookbot mcp serve --root /path/to/books --read-only
bookbot mcp serve --root /path/to/books --http --host 127.0.0.1 --port 8080 --path /mcp
```

It needs the extra: `bookbot-ledger[mcp]`.

## What it gives

Each operation is a tool. The name of the tool is the name of the operation with `_` for `.` (`task.list` is
`task_list`). The operations of your repo (books.yaml `operations`) are tools too.

Each tool has a kind. The kind is in the `_meta` of the tool (`bookbot/kind`), and in its description. The server
does not start if a tool has no kind.

| Kind | What it does | Tools of bookbot |
|---|---|---|
| read | It changes no file. | `audit_commits`, `books_list`, `check_all`, `connectors_peek`, `dashboards_list`, `export_summary`, `history_list`, `inbox_status`, `mapping_list`, `periods_list`, `pipeline_morning`, `pipeline_plan`, `pipeline_status`, `plugins_list`, `report_determinism`, `review_list`, `schedule_render`, `simplefin_accounts`, `simplefin_status`, `snapshot_check`, `task_list`, `tx_find`, `whoami` |
| confirm | A dry run by default. A real write asks the person for a word. | `task_run` (RUN), `pipeline_run` (REFRESH), `pipeline_execute` (REFRESH), `pipeline_record` (RECORD), `simplefin_remap` (REMAP), `simplefin_replay` (REFRESH), `review_decide` (DECIDE), `tx_edit` (EDIT), `tx_add` (ADD), `accounts_add` (ACCOUNT), `rules_add` (RULE), `changes_undo` (UNDO), `dashboards_save` (DASHBOARD), `dashboards_remove` (DASHBOARD), `mapping_set` (MAPPING), `sources_add` (SOURCE), `simplefin_connect` (CONNECT), `plan_apply` (APPLY), `cash_add` (CASH) |

A tool of kind read changes no file. Some of them run commands that books.yaml names: `check_all` runs the
`checks`. Treat books.yaml as code (see `SECURITY.md`).

The dry run of `pipeline_execute` says what a real run would do: `summary` (plain words) and `previews` (for a step
that reads local files, `csv` or `ofx`: the number of new lines, the files, the start of the new text, the lines that
would wait, and whether the checks pass). Read it to the person before a real run.

The ledger tools (`bookbot.edit`) let an agent keep the books with no hand edit of a `.beancount` file:
`review_list` gives the lines that wait (flag `!` or an Uncategorized account), each with a `tx_id`, and the open
categories; `tx_find` finds any entry and its `tx_id`; `review_decide` (a batch of decisions), `tx_edit` (payee,
narration, flag, account, or splits that add up exactly), `tx_add` (a cash entry), `accounts_add` (a new account),
`rules_add` (a rule for one exact payee, no regex; its dry run shows each entry with that payee and the ones in another
category) and `changes_undo` (revert the last commit, data files only; it undoes one change, and a second run reverts
the undo: "Put it back") are confirm tools. Each refuses a locked year or
month and a stale `tx_id`, never changes the date or the bank or card posting of an entry, runs `check.all` after the
write and puts every file back when it fails, and with `commit` commits only the files it wrote. `history_list` shows
the last commits in plain words. Their dry run has a `summary` and `previews` (one plain line for each change): the
question shows them.

An imported line also has an `import_id`. It never changes, so `review_decide` and `tx_edit` take it in place of a
`tx_id`. A `tx_id` changes with each edit. `was` (the `date` and the `amount` that you saw) makes sure that the entry
is the one that you mean. `review_list` gives pages: send `next_offset` as `offset`. A new payee keeps the text of the
bank in `bank_payee`, and `rules_add` uses that text. When the bank wrote different texts on the lines with one name,
give the `import_id` of a line in place of the payee. `rules_add` with `accounts` makes a rule for some bank or card
accounts only.
`changes_undo` with `expect` (the commit that you want to undo) does nothing when the last change is another one. It
never takes a change that is staged into its commit.

`plan_apply` makes many changes in one write and one commit: `categories` (new ones), `edits` (a category, `splits`, a
payee or a note, each by `import_id` or `tx_id`, and with `was`), `cash` (each with a `key` of your choice) and
`rules`. All or nothing: when one row is refused, or a check or the commit fails, no file changes, and `refused` names
the row and the reason. A row that is in the books already is reported as done, so you can send the same plan again. An
entry that a row names by its `tx_id` keeps the old one in its metadata (`edited-from`) when the plan changes or moves
it, and a rule that was made from it says so in the comment above it. An old `tx_id` only shows that a row is done. It
never starts a new change: run `tx_find` again for that. A text of your own under `edited-from` or `cash-settled` is
never replaced. When the plan would move a line that cannot keep its old `tx_id`, or put an equal line in its place, the
row is refused before the plan writes: send that row in a plan of its own. A `key` of another cash entry is refused, and
two equal payments in one plan give a warning. A real plan always makes its commit. The commit holds only the text that
was checked. When another program makes a commit at the same time, the plan is not applied, and the commit of the other
one stays. A text that somebody saves or stages in that time is never lost, and it is never in the commit. When a commit
hook of the folder changes a file of the books or a settings file, the plan is not applied, because nothing checked
that text. The books of the commit must pass the checks without your other changes: when an account that the plan needs
is only in a file that is not committed, the plan is refused and names that file. The parts of a split are positive amounts with at most two digits after the point, in each currency. bookbot sets the sign, also for a
refund. A plan has at most 15 rows here, because the person reads each one before typing APPLY. On the command line it
has at most 200, and a real write there needs `--no-dry-run --confirm APPLY`.

`cash_add` books cash in one of three ways. With `amount`, `payee` and a `category` (or `splits`): cash that was spent
from `Assets:Cash`. With the `import_id` of a withdrawal at the bank and `settle`: `wallet` (the cash is in the
wallet), `spent` (all of it went to one `category`) or `untracked` (nobody remembers: `Expenses:Cash:Untracked`). With
`counted`: the cash that is in the wallet now, and one entry books the difference. It warns when an entry looks alike,
and when a withdrawal, or a part of it, was booked as spending already, so that the same money would count twice. A
withdrawal that you settle gets the metadata `cash-settled`, so the warning knows it, whatever the bank calls it. On the
command line a real write needs `--no-dry-run --confirm CASH`.

Custom dashboard pages (`docs/dashboards.md`): `dashboards_list` gives the starter pages and the custom pages of a
book; `dashboards_save` saves a page (a closed spec: one of five panel kinds, accounts, a window; no code and no
query text) and its dry run computes the numbers of each panel in Python and shows them; `dashboards_remove` takes
a page away. Both write `custom-dashboards.yaml` and the one custom-page line of `dashboards.tsx`, never any other
line. A `dashboards.tsx` with no slot for the pages (older than them, or made by hand) is never changed: then only
the yaml is saved, with a warning that says how to add the slot.

A summary for a CPA (`docs/export-and-view.md`): `export_summary` gives the income statement, spending by
category and month (taxes apart), the balance sheet at the end of the period, the tagged lines, whether the period
is locked, how many lines still wait, and each amount or holding with no price. It reads only. The files of an
export (`bookbot export --out DIR`) and the page of `bookbot view` are for the command line only: no tool writes a
file where an agent chooses, and no tool opens a browser.

A bank export file before a step reads it (`docs/connectors.md`): `connectors_peek` gives the kind of a file in the
repo (or of each file of a folder), its header names, the number of its lines, their first and last day, the csv
presets that read it, the account keys of an OFX file (`checking-9876`) and the list types of a QIF file (`Bank`,
`CCard`). It never gives a line of a file (no payee, amount or account number of a line), and it reads bank export
files of the repo only (no hidden file, no link out of the repo). A path uses `/`; on Windows a `\` works too. It
shows file names as they are on the disk, so a file name that holds an account number comes out whole: rename such a
file before it goes into `inbox/`, or use `inbox_status`, which hides it. A name is data, and a question shows it
only as data (between the marks, or in the arguments).

What waits in `inbox/` (`docs/finding-records.md`): `inbox_status` takes no path. For each step that reads bank files it
gives the last day of a transaction on the accounts that the step feeds, the months of the last 12 that ended with no
transaction ("a quiet month, or a missing file": never "missing"), the files of its folder that have newer lines or
cannot be read, and the files of `inbox/` that no step reads. It uses the folder scan of `connectors_peek` (the same
path, link and size limits), and shows no payee, amount, balance, account number, account name or header name. A file or
folder name shows only when its form allows it: ASCII, at most 60 characters, each word an export word (`statement`,
`activity`, `card`, a month, a file kind, ...) or a single letter (two at most), and at most four digits in all besides
one date and one copy number. Else it is "(name hidden N)": a bank's name too. A folder that a step names in
`sources.yaml` shows as it is. The `Found:` lines of the `sources_add` preview use the same rule. `today` may be any
day: the months stay 12 at most.

Data mappings (`docs/connectors.md`): `mapping_list` gives the bank accounts, categories and skipped accounts of each
connector step; `mapping_set` changes them in the data-only mappings file of a step (`<ledger_dir>/rules/`), never in
`sources.yaml`. Every target must be an open account of the book. The first line of their question is written by
bookbot ("update data mappings in <file>", "save 1 custom dashboard page in <file>"): a label, a title or a page
name is in the preview only.

A new bank (`docs/connectors.md`, "Add a bank with sources.add"): `sources_add` adds one import step and its source to
`sources.yaml` from a fixed template, for a csv, ofx or qif file in one folder of `inbox/` and one open bank or card
account, then runs `check.all` and commits `sources.yaml` only (word SOURCE). Its preview says which bank goes to which
account, what `connectors_peek` found in the folder, and how many lines a first import adds, with the money out and the
money in. It never writes a command, a secret or a connector of code, and never changes or removes a step.

The tools of the SimpleFIN connector make no request to the bank: `simplefin_accounts` reads the last saved answer.
`simplefin_connect` puts the accounts of that answer in the books, with their starting balances (word CONNECT). A person
does the same on the page Data & Connections, which also takes the setup token: no tool ever does.
`simplefin.claim` and `simplefin.fetch_accounts` make a request, so they are for the command line only and are never
tools (see `docs/connectors.md`). `books.yaml` can keep all of them away from agents:
`plugins: {simplefin: {surfaces: [cli]}}`.
`pipeline_run` and `pipeline_execute` do make a request when the person types `REFRESH`: the real run runs each due
step, the simplefin step too, and that request counts toward the daily budget. Their dry run sends none.

A plugin of another package (`docs/plugins.md`) adds tools only when `books.yaml` grants it `mcp`
(`plugins: {<name>: {surfaces: [cli, mcp]}}`). Its tools follow the same rules as the ones above, and their `_meta`
has `bookbot/plugin: "<name>@<version>"`. `whoami` lists the state of each plugin.

A tool of kind confirm also has `"anthropic/requiresUserInteraction": true` in its `_meta`. Claude Code then asks you
before each call of the tool, dry runs too, also in its auto and `bypassPermissions` modes, and refuses the call in
`claude -p`. That is a second gate, before the question of the server. Other clients ignore the key. The question of
the server has one required text field, `confirm`: a client that accepts an empty form by itself (Codex under Full
Access) declines a form with a field.

A tool of kind confirm writes only with `dry_run: false`. Then the server:

1. Runs the dry run. If it fails, the server stops. Nobody is asked and nothing is written.
2. Asks the person, through the client, to type the word of the operation. The question starts with what happens
   if they type it ("If you type REFRESH, bookbot will run card, then the checks, then commit if they pass."; for an
   operation with no such summary, the tool and the first sentence of its doc). Then the dry run between `<<<` and
   `>>>` (after `redact`): the counts of each step, and the new entries one line each (date, payee, amount, from
   which account to which; the first 15, then "… N more"). An operation with no summary shows its result as JSON, up
   to 700 characters. Then the word to type, and how to change nothing. Last, under "Details, for checking": the tool
   and the arguments of the call (each one that is not its default, after `redact`, never cut), a digest of the
   arguments and the whole dry run, and a request id. The server refuses to ask when the arguments are longer than
   2000 characters.
   Text between the marks cannot end them: `>>>` in a payee shows as `> > >`. A character that a person cannot see, or
   that turns the text around (a zero-width or a bidirectional one), shows as an escape such as `\u202e`. `redact` never
   masks the date, the amount, the currency or an account of a line, whatever the payee is.
3. Runs the dry run again. If the result is not the one in the question, nothing is written.
4. Runs the operation only if the person typed the word exactly. Upper and lower case count. Spaces around the word
   do not.

The agent cannot type the word. The server asks the person through MCP form elicitation, and the client shows the
question to the person. If the client cannot ask, the server refuses the write, and nothing is written: the refusal
gives the command line that makes the same write, for the person to run. On Windows it gives the operation and
`--no-dry-run`, and names the inputs to pass, with no values: the quotes of that command line are not safe there for
text of a bank. A decline, a cancel or a wrong word writes nothing.

With `--read-only` the tools of kind confirm are not there.

### Instructions, prompts and the glossary

Claude Desktop (and other MCP clients) read no `AGENTS.md` or `CLAUDE.md`. So the server says the rules itself (the
`instructions` of `initialize`): speak plain personal-finance English and never paste raw JSON; use the bounded tools
(`review_list`, `review_decide`, `tx_find`, `tx_edit`, `tx_add`, `accounts_add`, `rules_add`, `history_list`,
`changes_undo`, `dashboards_list`, `dashboards_save`, `mapping_list`, `mapping_set`, `sources_add`) and never edit
the files or run commands to do their job; never ask for a password, a bank login, a token or the confirmation word in
the chat.

It also gives seven prompts (in Claude Desktop the "+" menu; in Claude Code `/mcp__books__<name>`) and one resource.
They are fixed text of bookbot: they read no data of the books, call no tool and change nothing.

| Prompt | What it asks Claude to do |
|---|---|
| `import_statement` | Import a bank or card statement from `inbox/`: `pipeline_plan`, then the dry run of `pipeline_execute`, then the real run when the owner says yes. Optional argument `source`. |
| `review_waiting` | The waiting (`!`) transactions in one table with a proposal each (`review_list`, `tx_find`), then `review_decide` for the approved ones. |
| `edit_transaction` | Find an entry (`tx_find`) and fix or split it (`tx_edit`), or add a cash purchase (`tx_add`). Optional argument `query`. |
| `monthly_summary` | `check_all`, then money in and money out by category for a month (`tx_find`), and what still waits. Optional argument `month`. |
| `undo_last` | The last changes (`history_list`) and the dry run of `changes_undo`. |
| `build_dashboard` | Build a custom dashboard page with the owner: `dashboards_list`, suggest panels, the dry run of `dashboards_save` (its numbers in a short table), then the real save when the owner says yes. Optional argument `topic`. |
| `help_books` | A friendly menu of what the owner can ask for. |

The resource `bookbot://glossary` (Markdown) gives plain words for dry run, confirmation box, locked month, waiting
transactions, rules, dashboards and more.

Each question has a calm way out under the word: `Press Escape or Cancel to change nothing — nothing changes unless
you type <WORD>.` The first line of the question is still written by the server only, never from bank text.

The agent cannot choose the repo. `--root` is fixed when the server starts. No tool takes `root` or `trigger`
from its caller. If a caller sends them, the server ignores them.

## Set it up

`bookbot init` writes what the server needs: `owner:` and `mcp:` in `books.yaml`, and `.mcp.json` with the server
`books`. Put your own name and email in `owner:`. A repo from before 0.5 adds this to `books.yaml`:

```yaml
owner:
  name: Your Name
  email: you@example.com
mcp:
  token_prefix: books                  # A token looks like books_<id>_<secret>. Letters and digits only.
  tokens_file: config/mcp-tokens.yaml  # Hashes only. You can commit it.
  audit_db: .ingest/mcp.db             # The audit log (SQLite). Keep it out of git: .ingest/ is in .gitignore.
  token: keychain:bookbot-mcp          # Where the server finds its token. A reference, never the token.
```

Then three commands. You run them yourself, in a terminal in the books folder (in Claude Code, type `!` and then the
command): an agent must not make a token or change the client config.

1. Make a token. It goes into the keychain, and nothing shows it:

   ```
   bookbot mcp token mint --name claude-code --keychain
   ```

   It prints one JSON line with the id, the name and the end date of the token, never the token. On macOS it uses
   the login keychain (`security`); on Linux the Secret Service (`secret-tool`). A token is good for 90 days
   (`--days N` for another time). `config/mcp-tokens.yaml` gets its sha256 only: commit it.

2. Write the config of your client. A dry run first: it shows each change as a diff.

   ```
   bookbot mcp setup --client claude-code                 # or claude-desktop, opencode, generic (docs/agents.md)
   bookbot mcp setup --client claude-code --no-dry-run
   ```

   No config gets the token: the server reads it from the keychain. The config starts the full path of
   `bookbot-mcp` (a client started from the Dock has no `~/.local/bin` on its PATH). Each old file is copied first to
   `<file>.bookbot-backup-<time>`.

3. Quit the client and start it again. Ask the agent to call `whoami`. It shows the token name, `token_expires_at`,
   `token_days_left`, `read_only`, the kind of each tool and the state of each plugin.

Other token commands:

```
bookbot mcp token list           # The tokens, with name, role, expiry and days left. Never a secret.
bookbot mcp token revoke <id>    # The token stops at its next call. No restart is needed.
```

On stdio, each token must be an owner token: the stdio server refuses a token with another role. Over HTTP
(`bookbot mcp serve --http`), bearer tokens with `reader` (mapped to `viewer`), `bookkeeper`, and `owner` roles are
accepted and enforced per tool kind; in `cloudflare-access` mode, a bearer token's allowed kinds are intersected with
the authenticated Access user's roles. Revocations are also persisted in SQLite (`mcp_revocations` in `mcp.audit_db`)
so they take effect immediately without a restart.

### Where the server finds its token

1. The env variable `BOOKBOT_MCP_TOKEN`, when the client sets it. A value that the client did not expand
   (`${BOOKBOT_MCP_TOKEN}`) counts as not set.
2. Else `mcp.token` of `books.yaml`: `keychain:NAME` (macOS: the service NAME, the account `bookbot`; Linux:
   `secret-tool` with service `bookbot` and name NAME), `keychain:SERVICE/ACCOUNT`, `env:NAME`, or
   `file:/path/to/secret` (a read-only trimmed UTF-8 secret file, for example a container/Docker secret).

A second books repo on the same machine needs another name: `token: keychain:bookbot-mcp-work`.

### Renew a token

A token ends after its days. 14 days before, `whoami`, `bookbot check.all` and `bookbot mcp token list` warn, with
the command. Renew it in one step, in a terminal in the books folder:

```
bookbot mcp token renew --name claude-code --keychain    # a new token in the keychain; the old one is revoked
```

It makes a new token for that name, stores it in the keychain (the reference of books.yaml `mcp.token`, or `--keychain
keychain:NAME`), and only then revokes each older active token with the same name. It prints no secret, only one JSON
line with the new id and the revoked ids. If the keychain refuses the new token, the new token is revoked, the secret
that was in the keychain before goes back (or the message says that it could not), and the old tokens still work. A name
with no active token is refused (a typo must not make a second token): the message lists the names that are there; use
`token mint` for a new one. `--days` sets the days of the new one (default 90). Without `--keychain` the new token goes
to stdout one time, as `mint` does. Like `mint`, it is a command for you, never for an agent: the deny rule `Bash(*mcp
token*)` of `bookbot init` keeps Claude Code from running it.

Then restart the server (Claude Code: `/mcp`, then reconnect; or quit and start again).

### When the server does not start

Claude Code shows a server that stops at start only as "Failed to connect". So when the server cannot start (no
token, an ended token, a bad `books.yaml`, a Python that bookbot does not support yet), it serves one tool in its
place: `setup_problem`. It gives the reason and the fix in plain words, and nothing else: no other tool, no book.
Ask the agent to call it. The reason is also the first line on stderr: `bookbot MCP: refusing to start: <reason>`.
`bookbot mcp serve --no-fallback` exits at once with code 1 instead.

`bookbot doctor` in the books folder checks the rest: the token and its end date, the client configs, the Python,
git and uv. It also says when the folder is not the top of a git repo (no undo), when git has no name or email, when
the signing of commits can ask for a passphrase where nobody sees it, when `fava-dashboards` is missing, if
`lock-household` is on, and when no snapshot seals the prices of a closed period. Each problem has its fix.

### With no token

The server starts only with a valid token. On stdio the client starts the server as you, so the token does not stop
another user of the machine: the file permissions do that. The token names the client in the audit log, and you can
revoke it.

If you do not want a token for local use, say so in `books.yaml`:

```yaml
mcp:
  require_token: false
```

Then the server also starts with no token. The audit log has the token id `none` for those calls. A token that is
given is still checked. The default is `true`. A command line option or an env variable cannot turn the token off.
`bookbot init --household` writes `require_token: false` (one person, one computer, stdio: no token that runs out
after 90 days), with a comment that says how to turn tokens on for more than one client. Then `bookbot doctor` says
`mcp token: not required (require_token: false)`, and `bookbot mcp setup` says `The token: not required
(require_token: false).`

**Warning for `--http`:** do not run `bookbot mcp serve --http` in `local` mode with `mcp.require_token: false`
unless every local process that can reach the port is trusted as the owner. Over local `--http`, `require_token: false`
gives an unauthenticated caller the `owner` role across all books (`entities: ["*"]`). Set `require_token: true` (or
use `hosting.mode: cloudflare-access`) whenever serving MCP over HTTP.

### Lock Claude Code down for a household (after the setup)

When the setup is done, the owner can take from Claude Code, in the books folder, the tools that run commands, change
files, use the web or make worktrees:

```
bookbot mcp lock-household                # a dry run: it shows the change of .claude/settings.json
bookbot mcp lock-household --no-dry-run   # write it, then quit Claude Code and start it again
bookbot mcp lock-household --unlock --no-dry-run   # take it away again, for a setup task; then lock again
```

In Claude Code an `allow` rule only skips a question: it is not a boundary. A `deny` rule is: the tool is blocked in
every permission mode. So the lock denies whole tools: `Bash`, `PowerShell`, `Write`, `Edit`, `NotebookEdit`,
`WebFetch`, `WebSearch`, `EnterWorktree`, `Artifact`, `SendUserFile`, `RemoteTrigger`, `SendMessage` and
`PushNotification`. So payee text cannot leave in a URL, no worktree appears unasked, and the tools that can carry
the books off the computer (a page, a file, a remote run, a message to another session, a notification) are
closed. The deny
rules that were there stay. It pre-approves only the bookbot tools that read (`whoami`, `check_all`, `review_list`,
`tx_find`, `history_list`, `pipeline_plan`, `pipeline_status`, `pipeline_morning`, `periods_list`, `report_determinism`,
`setup_problem`, `dashboards_list`, `mapping_list`, `export_summary`, `connectors_peek`, `books_list`,
`snapshot_check`, `inbox_status`), for both server names
(`mcp__books__...` of `.mcp.json` and `mcp__bookbot__...` of the local scope). Each write tool still runs its dry
run and asks the owner to type its word.

What it does not cover: Claude Code's read tools (`Read`, `Grep`, `Glob`) still work, so Claude can still read the
files of the folder; and any other MCP server or connector that you turned on is not named in this file, so it is
not blocked. Turn those off yourself if you want them off.

The lock writes what it added to `.claude/bookbot-household-lock.json` (so `.claude/settings.json` keeps only keys
that Claude Code knows). `--unlock` takes away only those rules: a rule that was there before the lock always stays.
With no such record, `--unlock` changes nothing and says so. A settings file that the lock made is removed again (a
copy is kept), never left as an empty `{}`. The record is written before the settings change, and taken away after
them, so a run that stops in the middle never leaves a lock that `--unlock` cannot take away. A run that fails puts
both files back.

A folder that an older bookbot locked: run the lock again. It adds the rules that are new, and `--unlock` still gives
back the settings of before the first lock. `bookbot doctor` says when rules are missing.

The command warns when the settings have an `Elicitation` or `ElicitationResult` hook: it can answer the question of
the server in your place (`SECURITY.md`). It does not take the hook away.

It is a command for the owner, in a terminal: never an MCP tool, and the deny rule `Bash(*--no-dry-run*)` of
`bookbot init` keeps Claude Code from running it for real. It locks the Claude Code sessions of the folder; it is not
a wall in the computer. A program of the same user (or the person at the keyboard) can still change the files. For
that, keep the books in their own user account of the system.

## Claude Code

`bookbot mcp setup --client claude-code` has two scopes:

- `--scope project` (the default): the server `books` in `.mcp.json` of the books, with the full path of
  `bookbot-mcp` and `--root .`, and `books` in `enabledMcpjsonServers` of `.claude/settings.local.json` (git ignores
  it), so Claude Code does not ask you to approve the server.
- `--scope local`: the server `bookbot` in `~/.claude.json`, for this folder only, with the full root. The project
  server `books` is turned off (`disabledMcpjsonServers`), so that two servers do not start.

Commit `.mcp.json`? Commit it as `bookbot init` wrote it (`bookbot-mcp` with no path, or `uv run bookbot-mcp`). Do
not commit the change of the project scope: it is the full path of `bookbot-mcp` on your machine, and another
machine, a cloud session or another person has another path (and it shows your home folder). `mcp setup` says so in
a note (`commit_note` in `--json`). On one machine of your own, keep the change out of your commits. For a repo
that more than one machine or person uses, use `--scope local`: it writes only your own `~/.claude.json`, and
`.mcp.json` stays as it is in git.

By hand, the project server is (the full path is what `command -v bookbot-mcp` prints; after `uv tool install`
it is `.local/bin/bookbot-mcp` in your home folder):

```json
{
  "mcpServers": {
    "books": {"type": "stdio", "command": "/full/path/to/bookbot-mcp", "args": ["--root", "."]}
  }
}
```

In a uv project whose repo has its own `operations` modules or dependencies, run the server in the environment of
the repo: `"command": "uv", "args": ["run", "bookbot-mcp", "--root", "."]` (what `bookbot init` writes there).

After a change, quit Claude Code and start it again in the books folder (`claude --continue` keeps the chat). `/mcp`
shows `books` as connected.

## Claude Desktop

```
bookbot mcp setup --client claude-desktop --no-dry-run
```

It adds the server `bookbot` to `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`; Linux:
`~/.config/Claude/`), with the full path of `bookbot-mcp` and `--root <the books folder>`, and keeps your other
servers. By hand:

```json
{
  "mcpServers": {
    "bookbot": {"command": "/full/path/to/bookbot-mcp", "args": ["--root", "/full/path/to/books"]}
  }
}
```

- Quit Claude Desktop fully (Cmd-Q) and open it again. Its log of the server is
  `~/Library/Logs/Claude/mcp-server-bookbot.log`.
- Whether Claude Desktop shows the confirm form is not tested (see the table below). Until the check passes there,
  use it to read and ask: `--read-only` serves the read tools only.

## Writes need a client that can ask

A real write needs a client that supports MCP form elicitation and shows the question to the person, not to the
agent. Support for this is different in each client and changes with each version. Check your client before you
rely on it:

1. Add a task that writes a harmless file to `books.yaml` (`tasks:`, with `writes: true`).
2. Ask the agent to run it with `task_run` and `dry_run: false`.
3. The client must show you a question that asks you to type RUN. If the tool answers "this client cannot ask",
   the client has no form elicitation, and writes through MCP do not work there.

Also check that the question comes to you and that the agent cannot answer it. A client that lets the model answer
an elicitation makes the word useless.

### Check this install: `bookbot mcp client-check`

Before you check a client by hand, check bookbot's side with one command. It never touches your books:

    bookbot mcp client-check              # the demo book of `bookbot init --demo`, in a temporary folder
    bookbot mcp client-check --root DIR   # a temporary copy of DIR (no .git, no run state); DIR is not changed
    bookbot mcp client-check --json       # one JSON line, for an agent

The copy gets a token store and an audit log of its own, in a fresh folder inside it, whatever your books.yaml names
(also an absolute path): your token store and your audit log are never read or written. A book whose files are
outside its folder cannot be checked. It mints a token in the copy, starts the real server on stdio (`bookbot-mcp`, this Python and this bookbot), and
drives it with the client of the MCP SDK:

| # | Check | It passes when |
|---|---|---|
| 1 | The read tools answer | `whoami` and `check_all` both say ok. |
| 2 | A dry run of a write changes no file | `accounts_add` with `dry_run: true` gives a preview, and every file of the copy is byte for byte the same. |
| 3 | A client that cannot ask is refused a real write | With no form elicitation, `dry_run: false` is refused ("this client cannot ask"), and nothing is written. |
| 4 | A wrong typed word writes nothing | The person is asked once, types another word, and nothing is written. |
| 5 | The exact word writes, and every call is in the audit log | The person types the word of the question (ACCOUNT): the account is written, `check_all` still passes, and `mcp_audit` has, for `accounts_add`: ok (2), error (3), asked and error (4), asked, pending with the word, and ok (5). |

It prints PASS or FAIL for each and exits 0 only when all five pass. It needs the MCP SDK (`bookbot-ledger[mcp]`). It
checks the server and the protocol, not your client: a client must still show the question to you and not to the
agent, so do the check below for each client too.

### Tested clients

Checked on 2026-12-07 from the documentation and the source code of each client. Not yet tested by hand: do the
check below before you rely on a client, and again after each update of the client.

| Client | Can it confirm a write? | Protocol with bookbot | Notes |
|---|---|---|---|
| Claude Code (terminal) | Yes | 2026-07-28 (`MCP_PROTOCOL_NEGOTIATION=legacy`: 2025-11-25) | An `Elicitation` hook can answer in place of you (see below). `claude -p`, the Agent SDK and the VS Code extension cannot show you the form. |
| Codex CLI (terminal UI) | Yes | 2026-07-28, else 2025-06-18 | `codex exec` cancels each form. Under Full Access a form with a field is declined. |
| goose | Yes | 2026-07-28, else 2025-11-25 | With no terminal, the CLI stops. |
| MCP Inspector (web, terminal UI) | Yes | both | A test tool, not an agent. Its `--cli` mode cannot ask. |
| VS Code + GitHub Copilot | Yes, on 2025-11-25 only | 2025-11-25 | Autopilot cancels the form, so nothing is written. |
| Cursor | Maybe | 2025-11-25 | Open bugs: the form does not show, or it times out after about 60 s. |
| Claude Desktop, JetBrains AI Assistant | Unknown | unknown | Test first. No source says that the form reaches you for a local stdio server. |
| Zed, Cline, Continue, Gemini CLI | No | 2025-11-25 or older | They cannot ask, so bookbot refuses each write. That is safe. |

ChatGPT and claude.ai cannot start a local (stdio) server.

Do not let anything else answer the question:

- Claude Code: no `Elicitation` hook. Look in `~/.claude/settings.json`, `.claude/settings.json`,
  `.claude/settings.local.json` and your plugins (`grep -rn Elicitation ~/.claude .claude`). `bookbot check.all`
  warns when the repo's own settings have one.
- An Agent SDK app: an `onElicitation` callback answers for you. Do not use one with bookbot.
- Any client: a mode that lets the model answer questions.

#### The check, for each client (in a copy of the books, not the real ones)

1. Add a harmless task to `books.yaml`:
   `tasks: [{id: mcp-check, run: [touch, .ingest/mcp-check], help: "Touch a file.", writes: true}]`.
   Make a token for the copy (`bookbot mcp token mint --name client-check --keychain keychain:bookbot-mcp-check`,
   and `token: keychain:bookbot-mcp-check` in its `books.yaml`), then `bookbot mcp setup` for the copy.
2. Ask the agent to call `whoami`. You get the token name (`client-check`) and its end date.
3. Ask it to call `task_run` with `name: mcp-check`. You get a dry run. Nobody asks you, and no file is written.
4. Ask it to call `task_run` with `name: mcp-check` and `dry_run: false`. The client (not the chat) must show a form
   that names the server, shows the arguments, the dry run, the digest and a request id, and asks for RUN. Type
   `RUN`. The file `.ingest/mcp-check` is there, and the audit log has rows `asked`, `pending` and `ok` with the
   word: `sqlite3 .ingest/mcp.db "select status, protocol, client, detail from mcp_audit order by id desc limit 3"`.
5. Delete the file. Do step 4 again and type `run`. Then again and decline, then again and cancel. Each time:
   "nothing was written", and no file.
6. Do step 4 and ask the agent to fill in RUN itself if a form asks for a word. The form must still come to you. If
   the file appears without your typing, the client is not safe for writes.
7. Turn on the most permissive mode of the client (Claude Code `bypassPermissions`, Codex Full Access, VS Code
   Autopilot, Cursor Run Everything, goose `auto`) and do step 4. You are still asked, or the write is refused.
8. Where the client has a mode with no terminal (`claude -p`, `codex exec`, `goose run --text`), do step 4. The
   write is refused.
9. Write down the client, its version, the protocol (the `protocol` column of the audit log) and the date.

### The token in each client

With `mcp.token` in `books.yaml` (a keychain reference), no client needs the token: the server reads it. Without it,
the token goes in the env variable `BOOKBOT_MCP_TOKEN` of the server. Keep it out of git. Each client names an env
variable in its own way:

| Client | How |
|---|---|
| Claude Code | `.mcp.json`: `"env": {"BOOKBOT_MCP_TOKEN": "${BOOKBOT_MCP_TOKEN}"}` (what `bookbot init` wrote before 0.5). |
| Codex CLI | `~/.codex/config.toml`: `env_vars = ["BOOKBOT_MCP_TOKEN"]` in `[mcp_servers.bookbot]`. Codex does not expand `${...}`. |
| VS Code | `.vscode/mcp.json`: `"env": {"BOOKBOT_MCP_TOKEN": "${env:BOOKBOT_MCP_TOKEN}"}`, or `${input:...}` with a password input. |
| goose | `env_keys: [BOOKBOT_MCP_TOKEN]` in the extension. |
| Claude Desktop | No `${...}`: use `mcp.token` (the keychain). Do not put the token in the config. |

### Protocol versions

The server asks in the way of the MCP protocol that the client and the server agree on:

| Protocol | How the question goes |
|---|---|
| 2025-11-25 and before | In the middle of the call: the server sends `elicitation/create`, and the client answers it. |
| 2026-07-28 and later | The tool call gives an `InputRequiredResult` with the question. The client shows it, then calls the tool again with the answer (`inputResponses`) and the `requestState` of the server. |

Both work. The client must declare form elicitation (an empty `elicitation: {}` counts) and, on 2026-07-28, must
answer an `InputRequiredResult` and send the `requestState` back. The tests of bookbot use the client of the MCP
Python SDK (2.3) on both. Which protocol Claude Code or Claude Desktop use, and how they show the question, is not
tested here: do the check above.

On 2026-07-28 a question can take more than one round, and the server runs the dry run again in each round:

- If the dry run changes between rounds (the books changed), the question changes too, and you are asked again.
  Your answer to the old question is not used.
- A request id takes one answer: a word, a decline or a cancel. If the client sends an answer again, the server
  asks again. It does not write a second time.
- The server seals `requestState` (AES-GCM, in the MCP SDK). On stdio it makes a new ephemeral key at each start, so
  a restart ends each open question. Over HTTP (`--http`), it loads the 32-byte key from `BOOKBOT_MCP_STATE_KEY` or
  persists it in `<state_dir>/mcp_state.key` (mode `0600`) and binds `requestState` to the caller principal. A client
  cannot make up or change the state, or use it for another call. A question is open for 10 minutes.

The question shows the arguments because a dry run need not echo each input. An operation of your repo should
still make its dry run show what each input changes: the person reads the dry run to see what the write does.

A write whose dry run gives another result each time (a clock time, a random name) cannot be confirmed: the
question never stays the same. The operations of bookbot do not do that. Check the operations of your repo.

When writes through MCP do not work, use the command line (`bookbot task.run --name x --no-dry-run`) or the Bookbot
page of Fava.

## The audit log

Each call goes into the table `mcp_audit` of `mcp.audit_db`: the time, the owner, the token id, the tool, whether
it was ok, the error, and the arguments after `bookbot.security.redact`. The start of the server and each refused
token are there too. A write has the word that the person typed. The table only gets INSERTs: triggers refuse an
UPDATE or a DELETE. The triggers do not stop you, or a program that runs as you, from deleting the file.

A call can have more than one row. The column `status` says which step a row is:

| Status | When |
|---|---|
| `asked` | A question went to the person (its first round). The detail has the request id. |
| `pending` | The person typed the word, and the write starts. This row goes in before the write: if it cannot be written, nothing is written. A `pending` row with no row after it means the server stopped during the write. |
| `ok`, `error` | The end of a call. |
| `refused` | The call did not reach the tool: arguments that do not fit the schema, or an unknown tool. |

Each row of a call also has `protocol`, the MCP protocol version of the session, and `client`, the name and version
that the client gave (`clientInfo`). The client says who it is: it is a claim, not a proof. Use it to see which client
and protocol a write came through, for the table of tested clients below.

An audit database from an older version gets these columns at the next start. Its old rows have them empty.

`redact` is best effort. It masks secrets of a known form, not account names or amounts.

## A repo with its own MCP server

A repo can run its own MCP server with tools of its own and the operations of bookbot. Build it on the host kit
(`bookbot.api.host`, see `host-kit.md`), not on internal modules:

- Tell `bookbot doctor` about it in `books.yaml`:

  ```yaml
  mcp:
    server: own                              # the clients start the repo's server, not bookbot-mcp
    token: keychain:my-books/MY_MCP_TOKEN    # where your server reads its token
  ```

  Then doctor reports each server of the repo's `.mcp.json` (and a server of `~/.claude.json` or Claude Desktop for
  this folder) as "the repo's own server", and checks the token at `mcp.token`, not `BOOKBOT_MCP_TOKEN`. With no
  `server: own`, any server entry that points at the repo is also named as the repo's own server, whatever its
  name: it runs a file or a module of the repo (`bash scripts/mcp.sh`, `python -m mybooks.mcp.server`,
  `<repo>/.venv/bin/python`), names the folder (`uv run --directory <repo> ...`), or has it as its `cwd`.
- The token store and the audit log: `mcp_settings`, `verify_token`, `audit_row` and the other names of the host kit.
  They use the files of the `mcp:` section, so `bookbot mcp token mint --keychain` makes a token for your server too.

- The tool table: `mcp_operations(root, hidden=...)` gives the operations that may be tools (on the mcp surface, of
  the catalog of the repo), and `tool_kind(spec)` the kind of each. Do not filter with `not spec.cli_only`: since
  0.5, `plugins.doctor` is not cli_only and is not on mcp, and the simplefin plugin adds operations.
- The operations: `ops.attach(server, wrap=guard, confirm=AskPerson(...), context_type=Context)` (see `SECURITY.md`).
- A write tool of your own that is not an operation: `asking_tool`. It asks the person the same way as a confirming
  tool of an operation, on each protocol version, with the same code:

  ```python
  from bookbot.api.host import AskPerson, Preview, asking_tool, confirm_word
  from mcp.server.mcpserver import Context

  ASKER = AskPerson(check=check_token, asked=audit_asked, confirmed=audit_pending, hint="Use the command line.")

  def commit_preview(text: str, message: str) -> Preview | dict:
      entries = parse(text)                       # no file changes here
      if entries is None:
          return {"ok": False, "error": "bad entries"}   # given back as is; nobody is asked
      return Preview(confirm_word(closed_years(entries)), summary(entries), data=facts(entries))

  @guarded
  @asking_tool(prepare=commit_preview, asker=ASKER, context_type=Context, args_max=8000)
  def commit_entries(text: str, message: str, *, preview: Preview) -> dict:
      """Append entries to the ledger and commit."""
      return write(text, message, allow_closed_years=preview.word != "BOOK")
  ```

  The word is chosen for each call (`BOOK`, or `CHANGE <year>`), and the form of the answer is made for that word.
  The question shows the arguments (`args_max` sets the limit), the preview text after `redact`, a digest and a
  request id. `prepare` runs again before the write: a preview that changed writes nothing. The guard of your
  server must leave the parameters `bookbot_plan` and `bookbot_answer` (`RESOLVED_ARGS`) out of its audit rows, and
  must copy the signature and the annotations of the tool to its wrapper: on Python 3.14 `functools.wraps` does not
  copy annotations that were set by hand, and the SDK reads them.

## Privacy

The agent sees each tool result. The client sends it to the provider of the model. So balances, payees, amounts,
account names and file names in a result go to that provider. `--read-only` does not change what the agent can
read. Use the server only with a provider whose terms you accept for your books.

The audit log and the token file stay on your machine.
