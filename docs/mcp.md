# The MCP server

bookbot has an MCP server. An MCP client (Claude Code, Claude Desktop, or another) starts it and talks to it on
stdio. The server gives the operations of your repo to the agent as tools. It is for the owner of the books only.

```
bookbot mcp serve --root /path/to/books        # The client runs this. So does `bookbot-mcp --root ...`.
bookbot mcp serve --root /path/to/books --read-only
```

It needs the extra: `bookbot-ledger[mcp]`.

## What it gives

Each operation is a tool. The name of the tool is the name of the operation with `_` for `.` (`task.list` is
`task_list`). The operations of your repo (books.yaml `operations`) are tools too.

Each tool has a kind. The kind is in the `_meta` of the tool (`bookbot/kind`), and in its description. The server
does not start if a tool has no kind.

| Kind | What it does | Tools of bookbot |
|---|---|---|
| read | It changes no file. | `audit_commits`, `books_list`, `check_all`, `periods_list`, `pipeline_morning`, `pipeline_plan`, `pipeline_status`, `plugins_list`, `report_determinism`, `schedule_render`, `simplefin_accounts`, `simplefin_status`, `snapshot_check`, `task_list`, `whoami` |
| confirm | A dry run by default. A real write asks the person for a word. | `task_run` (RUN), `pipeline_run` (REFRESH), `pipeline_execute` (REFRESH), `simplefin_remap` (REMAP), `simplefin_replay` (REFRESH) |

A tool of kind read changes no file. Some of them run commands that books.yaml names: `check_all` runs the
`checks`. Treat books.yaml as code (see `SECURITY.md`).

The tools of the SimpleFIN connector make no request to the bank: `simplefin_accounts` reads the last saved answer.
`simplefin.claim` and `simplefin.fetch_accounts` make a request, so they are for the command line only and are never
tools (see `docs/connectors.md`). `books.yaml` can keep them away from agents: `plugins: {simplefin: {surfaces: [cli]}}`.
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
2. Asks the person, through the client, to type the word of the operation. The question shows the arguments of the
   call (each one that is not its default, after `redact`, never cut), the dry run (after `redact`, its first 700
   characters, between `<<<` and `>>>`), a digest of the arguments and the whole dry run, and a request id. The
   server refuses to ask when the arguments are longer than 2000 characters.
3. Runs the dry run again. If the result is not the one in the question, nothing is written.
4. Runs the operation only if the person typed the word exactly. Upper and lower case count. Spaces around the word
   do not.

The agent cannot type the word. The server asks the person through MCP form elicitation, and the client shows the
question to the person. If the client cannot ask, the server refuses the write, and nothing is written. A decline,
a cancel or a wrong word writes nothing.

With `--read-only` the tools of kind confirm are not there.

The agent cannot choose the repo. `--root` is fixed when the server starts. No tool takes `root` or `trigger`
from its caller. If a caller sends them, the server ignores them.

## Set it up

1. Add `owner:` and `mcp:` to `books.yaml`:

   ```yaml
   owner:
     name: Your Name
     email: you@example.com
   mcp:
     token_prefix: books              # A token looks like books_<id>_<secret>. Letters and digits only.
     tokens_file: config/mcp-tokens.yaml   # Hashes only. You can commit it.
     audit_db: .bookbot/mcp.db        # The audit log (SQLite). Keep it out of git.
   ```

2. Make a token:

   ```
   bookbot mcp token mint --name laptop          # Valid 90 days. --days N for another time.
   ```

   The token goes to stdout, one time. The token file gets its sha256 only. Put the token in the env variable
   `BOOKBOT_MCP_TOKEN` of the MCP client. Do not put it in git.

3. Add the server to your client (below). Then ask the agent to call `whoami`.

Other token commands:

```
bookbot mcp token list           # The tokens, with name, role and expiry. Never a secret.
bookbot mcp token revoke <id>    # The token stops at its next call. No restart is needed.
```

In this version each token is an owner token. The server refuses a token with another role.

### With no token

The server starts only with a valid token in `BOOKBOT_MCP_TOKEN`. On stdio the client starts the server as you, so
the token does not stop another user of the machine: the file permissions do that. The token names the client in
the audit log, and you can revoke it.

If you do not want a token for local use, say so in `books.yaml`:

```yaml
mcp:
  require_token: false
```

Then the server also starts with no token. The audit log has the token id `none` for those calls. A token that is
given is still checked. The default is `true`. A command line option or an env variable cannot turn the token off.

## Claude Code

```
claude mcp add --transport stdio --env BOOKBOT_MCP_TOKEN=<token> bookbot -- \
  uv run --directory /path/to/books bookbot mcp serve --root /path/to/books
```

This keeps the token in the config of Claude Code in your home folder (the local scope). For a `.mcp.json` in the repo, use a
reference to an env variable, so that the token is not in git:

```json
{
  "mcpServers": {
    "bookbot": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/books", "bookbot", "mcp", "serve", "--root", "/path/to/books"],
      "env": {"BOOKBOT_MCP_TOKEN": "${BOOKBOT_MCP_TOKEN}"}
    }
  }
}
```

Use `uv run --directory <repo>` when the repo has its own `operations` modules or its own dependencies: the server
then runs in the environment of the repo.

## Claude Desktop

Add the server to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "bookbot": {
      "command": "/full/path/to/uvx",
      "args": ["--from", "bookbot-ledger[mcp] @ git+https://github.com/cylon56/bookbot@v0.4.0",
               "bookbot-mcp", "--root", "/path/to/books"],
      "env": {"BOOKBOT_MCP_TOKEN": "<token>"}
    }
  }
}
```

- bookbot is not on PyPI yet. When it is, the first two arguments are `"--from", "bookbot-ledger[mcp]"`.
- Claude Desktop does not start the command from a shell, so give the full path of `uvx` (`which uvx`).
- `uvx` runs bookbot in an environment of its own. If the repo has its own `operations` modules, use the command
  of the Claude Code part (`uv run --directory ...`) instead.
- The token is in this file as plain text. Only you should be able to read the file.

On macOS you can keep the token in the Keychain and start the server from a small script:

```sh
#!/bin/sh
# bookbot-mcp.sh: start the MCP server with the token from the Keychain.
BOOKBOT_MCP_TOKEN="$(security find-generic-password -s bookbot-mcp -a "$USER" -w)" || exit 1
export BOOKBOT_MCP_TOKEN
exec uv run --directory /path/to/books bookbot mcp serve --root /path/to/books
```

Put the token there one time with
`security add-generic-password -U -s bookbot-mcp -a "$USER" -w "$(bookbot mcp token mint --name laptop)"`.
Then the client runs the script, with no `env`.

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
   `tasks: [{id: mcp-check, run: [touch, .bookbot/mcp-check], help: "Touch a file.", writes: true}]`.
   Mint a token for the check (`bookbot mcp token mint --name client-check`) and set `BOOKBOT_MCP_TOKEN`.
2. Ask the agent to call `whoami`. You get the owner name.
3. Ask it to call `task_run` with `name: mcp-check`. You get a dry run. Nobody asks you, and no file is written.
4. Ask it to call `task_run` with `name: mcp-check` and `dry_run: false`. The client (not the chat) must show a form
   that names the server, shows the arguments, the dry run, the digest and a request id, and asks for RUN. Type
   `RUN`. The file `.bookbot/mcp-check` is there, and the audit log has rows `asked`, `pending` and `ok` with the
   word: `sqlite3 .bookbot/mcp.db "select status, protocol, client, detail from mcp_audit order by id desc limit 3"`.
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

The token goes in the env variable `BOOKBOT_MCP_TOKEN` of the server. Keep it out of git. Each client names an env
variable in its own way:

| Client | How |
|---|---|
| Claude Code | `.mcp.json`: `"env": {"BOOKBOT_MCP_TOKEN": "${BOOKBOT_MCP_TOKEN}"}` (what `bookbot init` writes). |
| Codex CLI | `~/.codex/config.toml`: `env_vars = ["BOOKBOT_MCP_TOKEN"]` in `[mcp_servers.bookbot]`. Codex does not expand `${...}`. |
| VS Code | `.vscode/mcp.json`: `"env": {"BOOKBOT_MCP_TOKEN": "${env:BOOKBOT_MCP_TOKEN}"}`, or `${input:...}` with a password input. |
| goose | `env_keys: [BOOKBOT_MCP_TOKEN]` in the extension. |
| Claude Desktop | No `${...}`: the token is plain text in the config, or use the Keychain script above. |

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
- The server seals `requestState` with a key that it makes at each start (AES-GCM, in the MCP SDK). A client cannot
  make up or change the state, or use it for another call. A question is open for 10 minutes. A restart of the
  server ends each open question.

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
