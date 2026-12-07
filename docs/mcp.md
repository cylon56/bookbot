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
| read | It changes no file. | `audit_commits`, `books_list`, `check_all`, `periods_list`, `pipeline_morning`, `pipeline_plan`, `pipeline_status`, `report_determinism`, `schedule_render`, `snapshot_check`, `task_list`, `whoami` |
| confirm | A dry run by default. A real write asks the person for a word. | `task_run` (RUN), `pipeline_run` (REFRESH), `pipeline_execute` (REFRESH) |

A tool of kind read changes no file. Some of them run commands that books.yaml names: `check_all` runs the
`checks`. Treat books.yaml as code (see `SECURITY.md`).

A tool of kind confirm also has `"anthropic/requiresUserInteraction": true` in its `_meta`. Claude Code then asks you
before each call of the tool, dry runs too, also in its auto and `bypassPermissions` modes, and refuses the call in
`claude -p`. That is a second gate, before the question of the server. Other clients ignore the key. The question of
the server has one required text field, `confirm`: a client that accepts an empty form by itself (Codex under Full
Access) declines a form with a field.

A tool of kind confirm writes only with `dry_run: false`. Then the server:

1. Runs the dry run. If it fails, the server stops. Nobody is asked and nothing is written.
2. Asks the person, through the client, to type the word of the operation. The question shows the arguments of the
   call (each one that is not its default, after `redact`, never cut), the dry run (its first 700 characters,
   between `<<<` and `>>>`), a digest of the arguments and the whole dry run, and a request id. The server refuses
   to ask when the arguments are longer than 2000 characters.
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

## Privacy

The agent sees each tool result. The client sends it to the provider of the model. So balances, payees, amounts,
account names and file names in a result go to that provider. `--read-only` does not change what the agent can
read. Use the server only with a provider whose terms you accept for your books.

The audit log and the token file stay on your machine.
