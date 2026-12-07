# Security

## Report a problem

Do not open a public issue for a security problem. Use "Report a vulnerability" on the Security tab of the
repo on GitHub (a private report). Say which version you use and how to see the problem.

These notes are the threat model of bookbot and the settings that follow from it. Read them before you put bookbot on
a machine that other people use.

## Threat model

bookbot is a tool for one person and one machine.

- **One user.** The person who runs bookbot owns the repo, the ledger and the machine account. bookbot does not
  protect the books from that person, or from a program that already runs as that person.
- **Localhost only.** The Fava surface must listen on `127.0.0.1` (`fava --host 127.0.0.1`). Do not bind it to
  another address.
- **Never behind a proxy.** Do not put Fava behind a reverse proxy, a tunnel or a port forward. Behind a proxy each
  request comes from `127.0.0.1`, so bookbot cannot tell the local person from a remote one.
- **Fava has no login.** Each process that can reach the port can read the books. Fava itself can also edit the
  ledger files (its editor, its "add entry" form and its file upload). bookbot does not change that. If the port is
  not safe, the books are not safe, with or without bookbot.
- **A `books.yaml` is code.** It names commands (`checks`, `tasks`) and modules (`operations`) that bookbot runs
  and imports. A `sources.yaml` names the commands of the pipeline. Treat a change of these files as a change of
  code. Use only the files of a repo that you trust.
- **An agent is not the owner.** An agent that calls the MCP tools can ask for a write. The server asks the person
  to type a word before each real write. The agent cannot type it. This needs an MCP client that sends the question
  to the person (form elicitation), not to the agent.

## The MCP server

`bookbot mcp serve` (or `bookbot-mcp`) is the MCP server of bookbot. See `docs/mcp.md` for the setup.

- stdio only. The client starts the server as you. There is no HTTP surface.
- The root is fixed at start (`--root`, or the repo of the current folder). No tool takes `root` or `trigger`.
- The server needs `owner:` and `mcp:` in `books.yaml`, and a valid token in `BOOKBOT_MCP_TOKEN`. It refuses to
  start with a bad, expired or revoked token, and with no token. It checks the token again at a call when the token
  file changed, so a revoke works with no restart.
- Each token must be an owner token. A token with another role (`reader`, `bookkeeper`) is refused: roles are not
  enforced yet, so such a token must not get the rights of the owner.
- `mcp: {require_token: false}` lets the server start with no token. On stdio a token does not stop another user
  (the file permissions do that), so this is a choice for one person on one machine. Only `books.yaml` can make it.
- Each operation that writes is a confirming tool: a real write needs the person to type its word, through MCP form
  elicitation. A client that cannot ask gets a refusal. `--read-only` serves no write tool.
- The question works on each MCP protocol version: in the middle of the call up to 2025-11-25, and in an
  `InputRequiredResult` from 2026-07-28 (the client calls again with the answer). The question shows the arguments
  of the call (each one that is not its default, after `redact`, never cut), the dry run, and a digest of both. A
  dry run need not echo its inputs, so the arguments are always shown. An operation that writes should still make
  its dry run show what each input does. The server runs the dry run again before the write; if it changed, nothing is written.
- On 2026-07-28 the client sends back a `requestState`. The MCP SDK seals it (AES-GCM) with a key that the server
  makes at each start, for 10 minutes, and for one tool and one set of arguments. So a client cannot make up a
  state that says the person answered. Each question also has a request id on the server that takes one answer, so
  an answer that is sent again does not write again.
- The word proves what the client sent, not who typed it. A client that lets the model answer an elicitation makes
  the word useless. Check your client (`docs/mcp.md`, "Tested clients").
- Something other than the person can answer the question, with no change to bookbot: a Claude Code `Elicitation`
  (or `ElicitationResult`) hook, and the `onElicitation` callback of an Agent SDK app. A hook can come with the
  repo: a committed `.claude/settings.json` is code. Review a change of it like a change of `books.yaml`, and look at
  your own settings and plugins too. `bookbot check.all` warns when the repo's `.claude/settings.json` or
  `.claude/settings.local.json` has such a hook. The `.claude/settings.json` of `bookbot init` has no hook.
- Each tool has a kind (`read`, `dry-run`, `confirm`) in its `_meta`. The server does not start if a tool has none.
- Each call, refusals and the start too, goes into the insert-only audit log, with the arguments after `redact`:
  calls with bad arguments, the first round of a question (`asked`), and a row before each confirmed write
  (`pending`; if it cannot be written, nothing is written). The triggers stop an UPDATE or a DELETE through SQLite,
  not a program that runs as you and deletes the file.
- An error goes to the client as its message, after `redact`.
- The agent sees each tool result, and the client sends it to the provider of the model. Ledger data in a result
  leaves the machine.

## The command line

A real write on the command line (`--no-dry-run`) runs the dry run first, shows it with the arguments on the
terminal (`/dev/tty`), and asks the person to type the word of the operation there. A relock needs
`RELOCK <period>`, `snapshot.write --allow-closed-change` needs `CHANGE CLOSED`, and `snapshot.write --first` needs
`SNAPSHOT FIRST`. A process with no terminal is
refused: cron, a pipe, and the shell tool of an agent that runs commands with no terminal. If the dry run changes
before the answer, nothing is written.

- **The scheduled run needs no word.** `pipeline.execute --no-dry-run` with no `--only` and no `--everything` runs
  the steps that are due, then the checks, then the commit if `--commit`. cron, launchd, a routine, GitHub Actions
  and `pipeline.run` run this command with no terminal, so it cannot ask. An agent can run it too, but it does no
  more than the next scheduled run would do. `--only` and `--everything` ask.
- **It is a speed bump, not a wall.** An agent with a shell runs as you. It can make a terminal of its own (`script`,
  a pty), import bookbot in Python and call the operation, or edit the ledger files. The word stops an agent that
  follows its rules and a command run by mistake. It does not stop a program that wants to get around it. That is
  the threat model: bookbot does not protect the books from a program that runs as you.
- **`bookbot init` writes `.claude/settings.json`** with deny rules for Claude Code: `--no-dry-run`,
  `periods.lock`, `snapshot.write`, `--relock`, `--allow-closed-change`, `mcp token`, and edits of the locks,
  `books/snapshot.json`, `books.yaml`, `sources.yaml`, the token file, `.mcp.json`, `.pre-commit-config.yaml` and
  the settings file itself. A Bash deny rule matches the text of a command, so `sh -c` or a script gets around it.
  It is a second speed bump. Keep Claude Code's permission prompt on for shell commands; do not allow
  `Bash(bookbot:*)`.
- **`AGENTS.md`** tells the agent to never run a real write itself: it runs the dry run and gives you the command.

## The MCP tools

A repo can also write a server of its own. It adds the operations with `bookbot.ops.attach`:

```python
ops.attach(server, wrap=guard, confirm=AskPerson(), context_type=Context)  # Each write asks for its word.
ops.attach(server, wrap=guard, read_only=True)                             # No write tools.
```

- With `confirm=`, each operation that writes is a confirming tool (`bookbot.mcp.tools.confirming_tool`). A dry run
  runs at once. A real write runs the dry run first, then asks the person.
- `confirm=AskPerson(...)` (`bookbot.mcp.confirm`) asks through the resolvers of the MCP SDK, so it works on each
  protocol version, with the checks above. `server` must be an `MCPServer`: it seals `requestState`. If you give it
  `request_state_security`, use the same ttl as `AskPerson(ttl=...)`.
- `confirm=` can also be a function `confirm(ctx, word, message)`. The tool calls it in the middle of the call, so
  it works up to MCP 2025-11-25 only. It must ask the person, and raise unless the person typed the word.
- With no `confirm=` and no `read_only=True`, `attach` refuses a registry that has a write (ValueError). It never adds
  a write tool with no confirmation by default.
- `unconfirmed_writes=True` adds each write as a plain tool: an agent can then write with nobody asked. Do not use it
  for a server that an agent calls.

Not in the model: more than one user on one server, a network between the person and Fava, and a machine account
that an attacker controls.

## The repo root

An operation reads `books.yaml` from the repo root.

- A root that the caller gives (`--root`, `load_books(root)`) is used as it is.
- With no root, bookbot searches from the current folder upward. The search stops after the first of: the git top
  level (a folder with a `.git` entry), the home folder, the filesystem root. So a `books.yaml` in `/tmp` or in `/`
  is not found from a repo below it.
- A `books.yaml` that the search finds must belong to the current user, and its folder too. If not, bookbot stops
  with an error. If you trust the folder (for example a container that runs as another user id), set
  `BOOKBOT_TRUST_ROOT=1`, or give the root explicitly.
- An MCP tool never takes a `root` from its caller. `attach` and `confirming_tool` fix it: to the value that the
  server gives in `fixed`, or to the repo of the server process. They fix `trigger` the same way.

## The Fava surface

The extension `bookbot.fava.ops_ext` gives the operations as HTTP endpoints and as buttons.

- Each request must have a `Host` header that is exactly `127.0.0.1`, `localhost` or `[::1]`, with or without a
  port. This stops DNS rebinding. Fava 1.31 and later (the version that bookbot needs) also checks the Host when it
  starts from its command line. bookbot checks it again: for an app that `create_app` makes, and for
  `--trusted-host '*'`, which turns the check of Fava off.
- A request with a `Forwarded`, `X-Forwarded-For`, `X-Forwarded-Host` or `X-Real-IP` header is refused: it came
  through a proxy.
- A POST must have a JSON body (`Content-Type: application/json`), and must be same-origin. A page of another site
  cannot send it: the browser must ask first (a preflight request), and Fava does not allow it. Fava itself has no
  such check for the endpoints of an extension. The page script sends its requests through Fava's `ctx.api`.
- A request cannot set `root` or `trigger`.
- **Writes are off by default.** The confirmation word of an operation is not a secret on this surface: the page
  must show it, so each process that reaches the port can read it and send it. To let the buttons write, set this
  in `books.yaml`:

  ```yaml
  fava:
    writes: true
  ```

  Set it only on a machine where each process that can reach the port may write the books. The env variable
  `BOOKBOT_FAVA_WRITES=0` turns the writes off for one Fava process, whatever `books.yaml` says. It cannot turn them
  on. With writes off, a dry run still works, and the operations list shows no confirmation word.

## The MCP token store

- The store holds a sha256 of each secret, not the secret. A token is shown one time, at mint.
- `mint` writes a `role` on each new record. A record with no `role` key (from an older version) is an owner.
- A record with a key that bookbot does not know (for example `Role` or `roles`) makes the store unreadable, and
  each token is refused until the record is corrected. A wrong spelling must not make an owner.
- `mint`, `revoke` and `migrate_from_db` hold a lock on the folder of the store, so two writers do not lose a record.

## The commit audit

`audit.commits` lists the commits that changed a path outside the commit allowlist. With no author filter it audits
each commit that does not have a good signature of a key on the machine (git status `G`).

- No signature (`N`), a bad signature (`B`), and a good signature of an expired or revoked key (`X`, `Y`, `R`) are
  always audited.
- `E` (the key is not on the machine) and `U` (a good signature of a key with no trust) are audited by default. A
  signature header alone proves nothing: anybody can sign a commit with a key of their own, and on a machine
  without that key the status is `E`.
- A repo can trust them: `pipeline: {audit_trust: [E]}` or `[U]` or `[E, U]` in `sources.yaml`. Trust `E` only
  when the machine of the audit cannot have the public keys of the people who commit. The gap that stays: on that
  machine a commit with any well-formed signature is not audited. The better fix is to import the public keys on
  that machine and to trust `U` only.

## The ledger lock

- One writer at a time: a file lock between processes and a thread lock between the threads of one process.
- A parent that holds the lock sets `BOOKBOT_LEDGER_LOCK_HELD=1` for its children. A child that sees it does not
  lock again. Do not set this variable by hand: a process that has it writes without the lock.
- A repo that used another name before lists it in `books.yaml`: `names: {held_env_legacy: [OLD_NAME]}`.

## Secrets in output

`bookbot.security.redact` is best effort. It masks a credential in a URL, a secret query value or header, a value
after a word such as `token` or `password`, and tokens of a known shape (a bookbot MCP token, `ghp_...`,
`github_pat_...`, `sk-...`). A secret in another form passes with no change.

- The runner puts the text of a step (its alerts, its error line, the names of its counts) in the run log and in
  the commit message after this filter only. A step must not print a secret. A repo that commits its run log needs
  a secret scan before the commit (`pipeline.pre_commit` in `sources.yaml`).
- The log of a background run (`<state_dir>/last-run.log`) is the output of the run command with no filter. It is
  not in git, and only its owner can read it (mode 600).
- The status file (`<state_dir>/status.json`) holds the `needs_decision` items of a step with no filter. It is not
  in git.

## Files that bookbot writes

The MCP audit database is made with mode 600, in a new folder with mode 700: it holds the arguments of each call.
The token store is written with mode 600 (it holds hashes only). The files of `bookbot init` hold no secret and
follow your umask. The log of a background run is mode 600.

A whole-file write goes to a temp file with a random name in the same folder, then replaces the file in one step.
A reader never sees half a file, and a symlink at the path is replaced, not followed. Files that are appended to or
held open (the lock file, the log of a background run) are written in place.

## The generated workflow

`schedule.render` gives a GitHub Actions workflow that names its actions by tag (`actions/checkout@v4`,
`astral-sh/setup-uv@v5`). A tag can move. Before you use the workflow, replace each tag with the commit SHA of a
release that you checked.
