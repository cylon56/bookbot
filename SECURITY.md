# Security

## Report a problem

Do not open a public issue for a security problem. Use "Report a vulnerability" on the Security tab of the
repo on GitHub (a private report). Say which version you use and how to see the problem.

These notes are the threat model of bookbot and the settings that follow from it. Read them before you put bookbot on
a machine that other people use.

## Threat model

In local mode (the default: `hosting.mode: local`, `bookbot fava`, `bookbot open`, and stdio `bookbot mcp serve`),
bookbot is a tool for one person and one machine. For multi-user deployments behind Cloudflare Access, see
[Hosted mode (0.8)](#hosted-mode-08) below.

- **One user (local mode).** The person who runs bookbot owns the repo, the ledger and the machine account. bookbot
  does not protect the books from that person, or from a program that already runs as that person.
- **Localhost only.** In local mode, the Fava surface (`bookbot fava`, `bookbot open`) and local `bookbot serve` /
  `bookbot mcp serve --http` must listen on loopback (`127.0.0.1`, `localhost` or `::1`). Do not bind them to another
  address.
- **Never behind a proxy.** Do not put plain Fava or the household server behind a reverse proxy, a tunnel or a port
  forward. Behind a proxy each request comes from `127.0.0.1`, so bookbot cannot tell the local person from a remote
  one. Proxied multi-user access requires `hosting.mode: cloudflare-access` with `bookbot serve` or
  `bookbot mcp serve --http` (see "Hosted mode (0.8)").
- **Fava has no login.** On plain Fava and the household server, each process that can reach the port can read the
  books. Plain Fava itself can also edit the ledger files (its editor, its "add entry" form and its file upload).
  bookbot does not change that. If the port is not safe, the books are not safe, with or without bookbot.
- **A `books.yaml` is code.** It names commands (`checks`, `tasks`) and modules (`operations`) that bookbot runs
  and imports. A `sources.yaml` names the commands of the pipeline. Treat a change of these files as a change of
  code. Use only the files of a repo that you trust.
- **`sources.add` writes code by a template, and only that.** It is the one operation that changes `sources.yaml`,
  and the person types SOURCE before a real run. It adds one step and one source, both written by bookbot: the
  connector `csv`, `ofx` or `qif`, `schedule: manual`, the files of one folder directly in `inbox/`, an `out` and
  `writes` in `<ledger_dir>/imports/` of the book, the rules and mappings files of the book, and one account map to
  an open bank or card account. The caller gives only an id, a name, the connector, a preset, the folder, the
  account, a first day and (ofx) an account key, each checked against a fixed pattern. It can never write `run`,
  `secret`, `triggers`, `pre_commit`, `checks`, `command`, a `package.module:Class` connector, or a path outside the
  books, and it never changes or removes a step. It refuses an id that exists, a folder that another step reads, a
  form of `sources.yaml` that it cannot edit safely, and a file with changes that are not committed. The new text
  must read back as the old data with one step and one source more. It commits `sources.yaml` only, and
  `changes.undo` does not take that commit back. The deny rule `Edit(sources.yaml)` of `bookbot init` stays: Claude
  still cannot edit the file itself.
- **An agent is not the owner.** An agent that calls the MCP tools can ask for a write. The server asks the person
  to type a word before each real write. The agent cannot type it. This needs an MCP client that sends the question
  to the person (form elicitation), not to the agent.

## The MCP server

`bookbot mcp serve` (or `bookbot-mcp`) is the MCP server of bookbot. See `docs/mcp.md` for the setup.

- By default (`bookbot mcp serve` / `bookbot-mcp`), the server runs on stdio: the client starts it as you. Passing
  `--http` starts the Streamable HTTP MCP server (`bookbot mcp serve --http`); see [Hosted mode (0.8)](#hosted-mode-08).
- The root is fixed at start (`--root`, or the repo of the current folder). No tool takes `root` or `trigger`.
- On stdio, the server needs `owner:` and `mcp:` in `books.yaml`, and a valid token: in `BOOKBOT_MCP_TOKEN` when the
  client sets it, else at the reference `mcp.token` of `books.yaml` (the keychain, `env:` or `file:`). It does not
  serve the books with a bad, expired or revoked token, or with no token. It checks the token again at a call when
  the token file changed or when `mcp_revocations` in SQLite records a revocation, so a revoke works with no restart.
- A server that cannot start serves one read tool in place of the others, `setup_problem`: the reason and the fix,
  after `redact`. No other tool, no book, no prompt, no resource. `--no-fallback` exits at once instead.
- On stdio, each token must be an owner token. A token with another role (`reader`, `bookkeeper`) is refused on stdio.
  Over HTTP (`bookbot mcp serve --http`), bearer tokens with `reader` (mapped to `viewer`), `bookkeeper` and `owner`
  roles are accepted and enforced per tool kind; in `cloudflare-access` mode, a bearer token's allowed kinds are
  intersected with the authenticated Access user's roles.
- `mcp: {require_token: false}` (which `bookbot init --household` writes for local stdio) lets the server start with
  no token. On stdio a token does not stop another user (the file permissions do that), so this is a choice for one
  person on one machine. Only `books.yaml` can make it. **Warning:** with `mcp.require_token: false` and
  `bookbot mcp serve --http` in `local` mode, any unauthenticated process that can reach the loopback port receives an
  `owner` caller (`entities: ["*"]`) with full MCP rights. Keep `require_token: true` (or use `cloudflare-access`
  mode) whenever running `bookbot mcp serve --http`.
- Each operation that writes is a confirming tool: a real write needs the person to type its word, through MCP form
  elicitation. A client that cannot ask gets a refusal. `--read-only` serves no write tool.
- The question works on each MCP protocol version: in the middle of the call up to 2025-11-25, and in an
  `InputRequiredResult` from 2026-07-28 (the client calls again with the answer). The question says first, in one
  sentence, what happens if the person types the word, then shows the dry run (after `redact`: the counts and the
  new entries, one line each), the arguments of the call (each one that is not its default, after `redact`, never
  cut), and a digest of the arguments and the whole dry run. A dry run need not echo its inputs, so the arguments
  are always shown. An operation that writes should still make its dry run show what each input does. The server runs the dry run again before the write; if it
  changed, nothing is written.
- The dry run stands between two marks, `<<<` and `>>>`, and no text in it can hold either mark: bank text cannot end
  its own quotation and write below it. A hidden character in it (zero-width, bidirectional, private use, a control
  character) shows as an escape such as `\u202e`. The word to type comes right after the dry run; the tool, the
  arguments and the digest follow, for checking.
- On 2026-07-28 the client sends back a `requestState`. The MCP SDK seals it (AES-GCM), for 10 minutes, and for one
  tool and one set of arguments. On stdio the server makes a new ephemeral key at each start. Over HTTP (`--http`), the
  32-byte key is loaded from `BOOKBOT_MCP_STATE_KEY` or persisted in `<state_dir>/mcp_state.key` (mode `0600`), and
  `requestState` is also bound to the authenticated principal. So a client cannot make up a state that says the person
  answered. Each question also has a request id on the server that takes one answer, so an answer that is sent again
  does not write again.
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

The command line is the surface of the person. A real write needs `--no-dry-run`, and most ask for no word. Three
also need `--confirm` with their word: `plan.apply` (APPLY), `cash.add` (CASH) and `simplefin.connect` (CONNECT). The
word is in the command, so an agent with a shell can write. Two things slow it down, and neither is a wall:

- **`bookbot init` writes `.claude/settings.json`** with deny rules for Claude Code (both `Bash(...)` and
  `PowerShell(...)`): `--no-dry-run`, `periods.lock`, `snapshot.write`, `--relock`, `--allow-closed-change`,
  `mcp token`, `bookbot.snapshot` and `bookbot.connectors.run` (both modules write with no `--no-dry-run` when they
  run with `python -m`), and edits of the locks, `books/snapshot.json`, `books.yaml`, `sources.yaml`, the token file,
  `.mcp.json`, `.pre-commit-config.yaml`, `.claude/bookbot-household-lock.json` and the settings file itself. A
  shell deny rule matches the text of a command, so `sh -c`, a subshell or a script gets around it. It is a speed
  bump. No command of bookbot takes a shortened flag: `--no-dry` is an error, so a short form
  does not get past a rule that names the whole flag. Keep Claude Code's permission prompt on for shell commands; do
  not allow `Bash(bookbot:*)` or `PowerShell(bookbot:*)`.
- **`bookbot mcp lock-household`** (CLI-only) adds wholesale tool denies (`Bash`, `PowerShell`, `Write`, `Edit`,
  `NotebookEdit`, `WebFetch`, `WebSearch`, `EnterWorktree`, `Artifact`, `SendUserFile`, `RemoteTrigger`,
  `SendMessage` and `PushNotification`: the last five can carry the books off the computer) and pre-approves
  bookbot's read tools. Deny rules are
  enforced at the tool level, while allow rules are pre-approvals only and not a boundary. This is still not an OS
  sandbox: Claude's read tools and any other MCP servers or connectors you enable remain available. It warns when the
  settings have an `Elicitation` or `ElicitationResult` hook, and leaves the hook there.
- **`AGENTS.md`** tells the agent to never run a real write itself: it runs the dry run and gives you the command.

An agent with a shell runs as you. It can import bookbot in Python and call the operation, or edit the ledger files.
That is the threat model: bookbot does not protect the books from a program that runs as you. Use the MCP server for
an agent: there a write needs the word that only you can type.

## The MCP tools

A repo can also write a server of its own. It adds the operations with `bookbot.ops.attach`:

```python
ops.attach(server, wrap=guard, confirm=AskPerson(), context_type=Context)  # Each write asks for its word.
ops.attach(server, wrap=guard, read_only=True)                             # No write tools.
```

- Build the list of operations with `bookbot.api.host.mcp_operations(root)`: only the operations on the mcp
  surface. A filter on `not spec.cli_only` lets through an operation that is not for MCP (`plugins.doctor`).
- With `confirm=`, each operation that writes is a confirming tool (`bookbot.mcp.tools.confirming_tool`). A dry run
  runs at once. A real write runs the dry run first, then asks the person.
- `confirm=AskPerson(...)` (`bookbot.mcp.confirm`) asks through the resolvers of the MCP SDK, so it works on each
  protocol version, with the checks above. `server` must be an `MCPServer`: it seals `requestState`. If you give it
  `request_state_security`, use the same ttl as `AskPerson(ttl=...)`.
- `confirm=` can also be a function `confirm(ctx, word, message)`. The tool calls it in the middle of the call, so
  it works up to MCP 2025-11-25 only. It must ask the person, and raise unless the person typed the word.
- With no `confirm=` and no `read_only=True`, `attach` refuses a registry that has a write (ValueError). It never adds
  a write tool with no confirmation by default.
- A write tool of the repo that is not an operation can ask the same way: `bookbot.api.host.asking_tool(write,
  prepare=..., asker=AskPerson(...), context_type=Context)`. `prepare` gives the preview and the word for each call;
  the question, the request id, the check that the preview did not change, and the refusals are the code of the
  confirming tools of operations (one implementation). See `docs/host-kit.md`.
- `unconfirmed_writes=True` adds each write as a plain tool: an agent can then write with nobody asked. Do not use it
  for a server that an agent calls.

Not in the local-mode model: more than one user on one server, a network between the person and Fava, and a machine
account that an attacker controls. For multi-user deployments over a network behind Cloudflare Access, see
[Hosted mode (0.8)](#hosted-mode-08) below.

## Hosted mode (0.8)

bookbot 0.8 adds two hosted surfaces: the multi-book read-only web gateway (`bookbot serve`) and the Streamable HTTP
MCP server (`bookbot mcp serve --http`). Both are configured under `hosting:` in `books.yaml` (see `docs/host-kit.md`
and `docs/config-reference.md`).

- **Loopback-only binding in local mode.** When `hosting.mode` is `local` (the default), both `bookbot serve` and
  `bookbot mcp serve --http` refuse to bind to any address other than `127.0.0.1`, `localhost` or `::1`.
  `bookbot serve` in local mode also rejects proxy headers (`Forwarded`, `X-Forwarded-For`, `X-Forwarded-Host`,
  `X-Real-IP`) and non-loopback `Host` headers.
- **Cloudflare Access JWT verification on every request.** When `hosting.mode` is `cloudflare-access`, every request
  to `bookbot serve` and `bookbot mcp serve --http` must carry a valid `Cf-Access-Jwt-Assertion` JWT (RS256/ES256),
  verified against `https://<team_domain>/cdn-cgi/access/certs` via `bookbot.net`. Requests with a missing or invalid
  assertion get HTTP 401; authenticated identities missing from `users.yaml` or lacking permission get HTTP 403.
- **Separate UI and MCP audiences.** `hosting.access.ui_aud` (for `bookbot serve`) and `hosting.access.mcp_aud` (for
  `bookbot mcp serve --http`) must be distinct. Startup is refused if they match, preventing a JWT minted for one
  surface from being replayed against the other.
- **`users.yaml` roles and entity scoping.** Authenticated identities (`email` or `common_name`) are matched against
  `hosting.users_file`, which assigns `roles` (`viewer`, `bookkeeper`, `cfo`, `owner`, `automation`) and `entities`
  (book ids or `"*"`).
  - `bookbot serve` mounts all books with Fava `read_only=True` behind the same `clean_path`, template escaping,
    attachment sandboxing and CSP wall as the household server. It scopes visible books and slugs per request, blocks
    interactive query routes (`/<book>/query/`, `/<book>/api/query`, `/<book>/download-query/`) for `viewer`-only
    users (book-scoped dashboard queries under `/<book>/extension/FavaDashboards/query` remain available), binds
    `__Host-bookbot_session` (`Secure; HttpOnly; SameSite=Lax; Path=/`) to the authenticated identity, and restricts
    `POST /_bookbot/inbox/upload` to `bookkeeper` and `owner` with CSRF, `Origin`/`Sec-Fetch-Site` checks,
    magic-byte validation (PDF, ZIP, CSV, OFX, QIF, PNG, JPEG; 25 MB max), and mode `0600` storage under
    `<state_dir>/inbox/<yyyy-mm>/`.
  - `bookbot mcp serve --http` enforces role (tool kind) and entity (book) scoping on every tool call (filtering
    `books_list` and `check_all` warnings), enables DNS-rebinding protection via `TransportSecuritySettings`, and
    accepts `reader` (mapped to `viewer`), `bookkeeper` and `owner` bearer tokens. In `cloudflare-access` mode, a
    bearer token's allowed kinds are intersected with the Access user's roles.
  - Set `hosting.public_ui_origin` and `hosting.public_mcp_origin` behind Cloudflare so the public `Host` header and
    origin are in the trusted lists (`TRUSTED_HOSTS` for `bookbot serve`, `TransportSecuritySettings` for `--http`).
- **Persisted `mcp_state.key` and SQLite revocations.** Over HTTP, the 32-byte AES-GCM `RequestStateSecurity` key is
  loaded from `BOOKBOT_MCP_STATE_KEY` (64 hex chars or base64) or created and persisted at `<state_dir>/mcp_state.key`
  (mode `0600`; symlinks are refused), and `requestState` is bound to the caller principal. Immediate token revocations
  are stored in the SQLite `mcp_revocations` table in `mcp.audit_db` (`bookbot mcp token revoke <id>` writes there
  when `audit_db` exists, or pass `--db`). Both stdio and HTTP check `mcp_revocations`, so revocations take effect
  immediately without restarting.
- **Warning: `mcp.require_token: false` with local `--http`.** `bookbot init --household` writes
  `mcp.require_token: false` for local stdio convenience. If you run `bookbot mcp serve --http` in `local` mode with
  `require_token: false`, **any unauthenticated process that can reach the loopback port gets an `owner` caller with
  access to every book (`entities: ["*"]`)** (`bookbot/mcp/http_server.py`). Do not enable `require_token: false`
  with `--http` unless every local process that can reach the port is trusted as owner; set `mcp.require_token: true`
  or run in `cloudflare-access` mode.
- **Container runtime (`BOOKBOT_HOSTED=1`).** Allows non-matching file UIDs on an explicit `--root` only (implicit
  auto-discovery still enforces owner checks), enables deterministic environment-variable fallback for `keychain:`
  secrets, and disables `bookbot update` and household update routes.

## The repo root

An operation reads `books.yaml` from the repo root.

- A root that the caller gives (`--root`, `load_books(root)`) is used as it is.
- With no root, bookbot searches from the current folder upward. The search stops after the first of: the git top
  level (a folder with a `.git` entry), the home folder, the filesystem root. So a `books.yaml` in `/tmp` or in `/`
  is not found from a repo below it.
- On POSIX (macOS and Linux), a `books.yaml` that the search finds must belong to the current user, and its folder
  too. On Windows (where POSIX UIDs do not exist), an auto-discovered `books.yaml` must resolve inside the current
  user's profile folder (`%USERPROFILE%`; a drive root or a path outside the profile is refused). If not, bookbot
  stops with an error. If you trust the folder (for example a container that runs as another user id, or a dedicated
  Windows drive outside `%USERPROFILE%`), set `BOOKBOT_TRUST_ROOT=1`, or give the root explicitly.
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

## The household server

`bookbot fava --household` lets the pages of bookbot save. `bookbot fava --read-only` lets nothing save. Both serve one
app from one process, on `127.0.0.1` only: Fava behind a wall, and the routes of bookbot at `/_bookbot/`. Plain
`bookbot fava`, with neither flag, starts Fava as before and has no `/_bookbot/`.

A save on these pages is a click, after a preview in plain words. There is no word to type, so all of these hold
together:

- **Fava is read-only in both modes.** The app of Fava is made with `read_only=True`. In front of it, bookbot refuses
  each request that is not a GET with HTTP 403, and also a GET of the editor, the import page, the text of the source
  files and the importers, for each book. The path is decoded and normalized first, and Fava gets the path that was
  checked.
- **Who may ask.** `Host` must be exactly `127.0.0.1:<port>`, and there may be no header of a proxy. A POST also needs
  an `Origin` that is exactly `http://127.0.0.1:<port>`, `Sec-Fetch-Site: same-origin`, the session cookie
  `bookbot_<port>` (`HttpOnly`, `SameSite=Strict`), and the CSRF value of that session in a header. A session is in the
  memory of the server: it ends with it, or after 12 hours with no request.
- **No frame and no CORS.** Each answer has `X-Frame-Options: DENY` and `frame-ancestors 'none'`, so no other page can
  put a Save button under a click. A policy that Fava sets itself stays. No answer has a CORS header.
- **A text of the books is text, on the pages of Fava too.** The journal and the account pages of Fava 1.31 write names
  and notes as they are, so a store whose name is HTML would be a part of the page, and its script could press Save. On
  this server each template of Fava escapes its texts. And a page of Fava has a policy: no script that is written in the
  page or in an attribute runs, only the script files of this server. (`eval` is allowed: fava-dashboards compiles the
  pages in the browser.) Plain `bookbot fava` starts Fava as it is, without these two. It cannot save through bookbot.
- **A document is no page.** A document of the books that can hold a script (HTML, SVG, XML) is a download, with a
  policy that takes its rights away (`sandbox`). Only PDF, plain text, CSV and pictures (PNG, JPEG, GIF, WebP) open in
  the browser.
- **A short list of actions.** Sort, change, split and add transactions, add an account or a rule, undo, the settings
  and the pages of the dashboards, and add a bank: from a file (`sources.add`) or with SimpleFIN (`simplefin.connect`).
  Never a lock, a snapshot, a task, a plugin or `books.yaml`. The server sets the repo, the book, the commit and the
  word of the operation. A request that names one of them is refused.
- **The two actions that write `sources.yaml` add one step from a fixed form, and only that.** They write no command, no
  connector of code and no path of the request. The person gives a name; the id of the step, its folder in `inbox/` and
  the name of the file there are made by the server. A page adds no bank file while `sources.yaml` names a connector
  that is not of bookbot, or while a rules file that it would use has a short form of YAML (`&`, `*`). A new connection
  is not made in the browser when another book of the repo keeps its access under the same name.
- **One book, in one currency.** The server changes the book that it serves, and no other book of the repo. Undo takes
  back the last change only when it is of that book alone. An entry with another currency, a cost or a price does not
  change here, and no new one is made. That holds for an undo too: it looks at each entry that it takes away or brings
  back. A book that names no currency, or more than one (`operating_currency`), gets no such change from the pages.
- **Only the banks of bookbot.** A refresh takes a step with the connector `simplefin`, `csv`, `ofx` or `qif`, for the
  served book. A command, and a connector of a plugin or of the repo, is not in the list and is never loaded for it. The
  pages add no rule while `sources.yaml` names such a connector: the preview of a rule would load it.
- **A refresh runs no command of `sources.yaml` and pushes nothing.** A click leaves out `preflight`, `checks`,
  `pre_commit` and `push` of the pipeline; `bookbot pipeline.execute` in a terminal uses them. `check.all` runs, with
  the command checks that `books.yaml` names, as before each save. The hooks of your git repo run too.
- **The commit of a refresh has what its connector wrote, and the run log.** It has the exact versions that were
  checked, and no other file, also when somebody saves or stages one in the meantime. A refresh does not start when
  something is staged, or when its files have changes that are not committed. The log must be a log of the served book
  alone, and the state folder must be apart from the books; else there is no refresh.
- **A save is what the preview showed.** The id of a preview works one time, for 10 minutes, for one session. It is
  bound to the action, the exact input, the last commit and a digest of the whole dry run. Before the write, the dry run
  runs again under the ledger lock. When something changed, nothing is written. The preview names each account, amount
  and day. What is too long to show in full is refused, never cut.
- **Checks, one commit, undo.** A write runs `check.all`. When it fails, or git refuses the commit, each file goes back.
  A write that works is one git commit. The pages can undo the last one when it changed data only: an edit, a sorted
  line, cash, a preference or an import. A new bank connection or bank file source changes `sources.yaml`, which no undo
  touches, and its preview says so before the save. A file that somebody else saves in the meantime is not lost: it
  stays, or its copy is in `kept/` of the state folder.
- **A stop in the middle leaves no half.** A server that is told to stop ends the save first. For a server that is
  killed (a power cut), there is a note in the state folder of each file that it was about to write. The next start of
  the household server takes those files back to the last commit. A file that has another text by then, and any file
  after another commit, stays as it is.
- **Errors and logs say little.** An error is a code and a fixed sentence: no path, no bank text, no traceback. The log
  has the time, the route and the status. It has no address of a page, no query, no amount and no name.
- **Files and secrets.** An uploaded bank file goes to `.ingest/uploads/` (not in git, mode 600) under a name that the
  server makes; the name in the request is never a path. bookbot removes only files there that it made itself. It keeps
  their names in `staged.json`, and it does not write over another file with that name. A file that nobody uses goes
  within a day, also while the server runs. A SimpleFIN setup token is claimed once, and the access URL goes to the
  credential store of the system. Neither is in an answer, an error, a log or a file of the books. The server does not
  end between the claim and the store.
- **What an upload is.** CSV, OFX, QFX, QBO and QIF only, at most 20 MB. bookbot looks what is in it with the code of
  `connectors.peek`: the page gets the kind, the number of lines, the first and the last day, the presets that read it,
  and for OFX the kind and the last 4 characters of an account. No payee, no amount and no name of the file. A PDF and
  an Excel file are refused, also under another name: the copy goes away at once. For the preview, the file is in its
  folder of `inbox/` for that moment; it stays there only after a save.
- **The claim in the browser.** The token goes from a masked box to the server in the body of one POST, and the page
  forgets it at once, also when the claim fails. After that the access is in the credential store, so a later step that
  fails never needs the token again. Text of the bank (the names of the accounts) comes out in one place, the list to
  choose from, and there it is text, never markup. None of it becomes a key, a path or an option of a file: the mappings
  name an account by a digest of its id, and a new account of the books has a name of a fixed list.
- **A new bank file with a new account** is previewed on a copy of the books in a private temporary folder, which goes
  away at once. The books get the account, its name on the pages and the bank after Save, in one commit or not at all,
  and only when nothing changed since the preview. The page can open an account of three kinds this way (checking,
  savings, credit card), with a name of a fixed list.
- **A check asks the bank one time.** The preview of a check sends the one request, saves the raw answer, and shows
  counts. Confirm posts that same answer in a process that gets no secret and sends no request. A check has the run lock
  of the pipeline, so it never runs beside a refresh in a terminal. A server that was stopped in the middle takes back,
  at the next start, the files that its refresh wrote and nobody has changed since.
- **The morning check is off by default.** When the person turns it on (`automation.morning_check`), the server checks
  the banks that are due one time a day with nobody there. So this is the one write that no person looks at first. It
  only adds new lines at the end of the files of the step, sorts them with the rules that are there, and runs
  `check.all`. bookbot compares the bytes: when a file does not start with all that it had, or a check fails, everything
  goes back. The day is used up before the check starts, so a failure is never tried again in a loop. The limit of
  requests of a day, the `triggers` of a step and the list of connectors count here too. A payee is text from outside:
  it can match a rule that you made, and nothing else.
- **Settings and Data & Connections say little.** A problem is a fixed sentence with what to do. `bookbot doctor` on the
  page Settings shows no path, no name and no output of a command.
- **Read-only is strict.** With `--read-only`, `/_bookbot/` answers GET only, gives no session and starts no job. No
  request changes a file, and the server writes no log file, also when it has no terminal.

**How it is checked.** `scripts/browser_check.py` tries these attacks against the real server with a real Chromium, in
CI on Linux and macOS (not on Windows: see below): each request to Fava that is not a GET, a wrong `Host`, `Origin` or
CSRF value, a used preview, a page of another origin that reads, writes or frames the books, and a store whose name is
code on each page and in the dialogs. It also stops a save in the middle. The tools of the check are never a part of
bookbot. The Windows job of CI runs no browser: its 30 minutes go to the tests of the server, the wall, the launcher,
the scheduler and the update on Windows itself, and to a real household there from the setup to an update and back. So
each check of the server above also runs on Windows, over HTTP, but what a browser does with the pages is tested on
Linux and macOS only.

**What the wall does not do.**

- Another program that runs on this computer can reach the port. It can send each header that a browser sends, so it can
  ask for a session, make a preview and save it. The wall stops web pages of other sites, not programs that run as you
  (or, on a computer with more than one user, programs of another user). To stop them, do not run the household server
  there: use `--read-only`, or no server.
- A browser agent on the household port could click Save. It acts in your browser, so for bookbot it is you. A payee
  or a description is text from outside, and it can hold an instruction for such an agent. Give an agent a server of
  its own, on a second port, that cannot save:

  ```
  bookbot fava --read-only --port 5078 --strict-port
  ```

  Let the agent open that port only, never the household port. `--strict-port` makes sure that the server is on the
  port that you gave.
- An extension of your browser can read and change each page that you let it. bookbot cannot see that.
- Each person and each program that reaches either port can read the books. There is no login.

## Updates

`bookbot update` installs a newer bookbot. It is code that runs as you, so what it takes is narrow:

- **Only a release of the public repository.** The one input is the number of a version. bookbot asks
  `https://github.com/cylon56/bookbot` for its tags, takes a tag `vX.Y.Z`, and installs the commit of that tag. An
  address, a branch or a commit is refused. The trust is the one of the first install: GitHub, and the owner of the
  repository. bookbot does not check a signature of the tag.
- **A dry run by default, side by side.** A real run needs `--no-dry-run`. The version goes into its own folder in
  `~/.bookbot/versions/`, and the one that runs is not changed. The new version first reads the books and checks them,
  with no command of `books.yaml`. After the switch it must answer within 60 seconds, else bookbot goes back.
- **The page cannot install one.** The browser shows that a version is ready, and the steps. The route that would
  install it (`jobs/update`) is refused, and starts no process, while one constant (`UPDATE_GATE_OPEN`) is false. It
  stays false until the update was checked on a real Windows PC.
- **The question says nothing about you.** It is `git ls-remote` with none of your Git settings, no credential and the
  agent name `bookbot`. bookbot asks when you run the command or press the button, or once a day after you turned that
  on (`automation.update_check`, off by default).
- **`~/.bookbot/current.json` names a number, never a path.** `bookbot open` starts that version when it is installed
  there and newer. Who can write your home folder can change what runs as you, there as anywhere.
- **A server closes for an update with a file** in the state folder that names the id of that server. Only who can write
  the books folder can do that.

`bookbot shortcut --sign-in` adds a task (Windows) or a LaunchAgent (macOS) that opens the books when you sign in. It is
a dry run by default. It runs as you, not as an administrator, and keeps no password. `--remove` takes it away.
`scripts/windows/setup-bookbot.cmd` needs no administrator. It installs Git and uv with `winget`, and the pinned release
of bookbot. Take it only from the repository of bookbot.

## The static view and browser agents

- **`bookbot view`** is a CLI-only read command (never an MCP tool and never a server). It writes one self-contained
  HTML file (mode 600 inside `.ingest/` by default) with no `<script>` tags, no external requests, and a
  `Content-Security-Policy` of `default-src 'none'`.
- **Browser agents (such as Claude in Chrome).** Payee and description text in a ledger is untrusted bank text and
  can carry prompt injections across browser tabs. Never open a browser agent on a signed-in bank or SimpleFIN tab,
  and never point it at writable Fava (`bookbot fava` without `--read-only`). If you let a browser agent read your
  books, use a separate browser profile with no bank, email or password-manager sign-in, grant access to that single
  page only, and serve read-only (`bookbot fava --read-only`).
  The household server (`bookbot fava --household`, `bookbot open`) can save with one click: never point a browser
  agent at it. See "The household server" for the command with a second port.

## Finding records: hostile documents and connectors

`docs/finding-records.md` and the household skill `/books-find-records` help a person find bank files and receipts in
Downloads, Google Drive, email and a bank's help pages. Each of these is text that anybody can write.

- **`inbox.status`** (tool `inbox_status`) only reads, and a locked household runs it with no question. It takes no
  path: it scans `inbox/` with the code of `connectors.peek` (no hidden file, no link out of the repo, at most 20 files
  and 40 MB), and loads each book once. It shows no payee, amount, balance, account number, account name or header name.
  A file or folder name that it finds comes out only when its form allows it (an allow rule, not a list of bad words,
  `bookbot.connectors.peek.shown_name`): ASCII, at most 60 characters of letters, digits, spaces and `. _ - ( )`; each
  word, split also at capitals and between letters and digits, a word of a fixed list of export words (`statement`,
  `activity`, `card`, `sample`, the months, the file kinds, ...) or a single letter (two at most); and at most four
  digits in all, besides one date and one copy number (digits split by spaces, dashes or words still count together).
  Else it shows as "(name hidden N)", a bank's name too. A folder that a step of `sources.yaml` names shows as it is.
  The file list of the `sources.add` preview uses the same rule.
- **`connectors.peek` shows file names as they are** on the disk, in a folder scan too, so a file name that holds an
  account number comes out whole (rename such a file, or use `inbox.status`, which hides it). A name is data: a question
  shows it only between the marks or in the escaped arguments.
- **The chain from a document to a write.** Text of a receipt, a Drive document, a web page, a payee, an OFX memo, a
  file name or a CSV header reaches bookbot only as the arguments of a tool or as bank data. A write tool runs its dry
  run and asks the person; in the question that text shows only between the marks `<<<` and `>>>` or in the escaped
  arguments, never in the first line, the word line or the way out, which bookbot writes. No tool takes an answer as an
  argument. A client that cannot ask, a decline, a cancel or a wrong word writes nothing.
  `tests/bookbot/test_prompt_injection_chain.py` checks each of these through the MCP server, in both protocol families.
- **Connectors are outside `lock-household`.** The lock denies the Claude Code tools `Bash`, `PowerShell`, `Write`,
  `Edit`, `NotebookEdit`, `WebFetch`, `WebSearch`, `EnterWorktree`, `Artifact`, `SendUserFile`, `RemoteTrigger`,
  `SendMessage` and `PushNotification`, and no other. A connector of the Claude app (Google Drive, Gmail, Claude in
  Chrome) is not one of them: it follows its own settings. Turn one on for a search and off after, and approve nothing
  that sends, shares, forwards or uploads.
- **What Claude reads goes to Anthropic** to be processed: a receipt, a file name, a help page, like the chat. Start
  with `inbox_status` and `connectors_peek`, which show no bank lines.

## The MCP token store

- The store holds a sha256 of each secret, not the secret. A token is shown one time, at mint.
- `mint` writes a `role` on each new record. A record with no `role` key (from an older version) is an owner.
- A record with a key that bookbot does not know (for example `Role` or `roles`) makes the store unreadable, and
  each token is refused until the record is corrected. A wrong spelling must not make an owner.
- `mint`, `revoke` and `migrate_from_db` hold a lock on the folder of the store, so two writers do not lose a record.
- `mint --keychain` stores the new token in the OS credential store (macOS `security` through stdin, Linux
  `secret-tool` through stdin, Windows Credential Manager via `advapi32`) and prints no secret. If the credential
  store refuses it, the token is revoked at once. No client config needs the token then: `bookbot mcp setup` writes
  none.
- A token ends after its days (90 by default). From 14 days before, `whoami`, `check.all` and `mcp token list`
  warn.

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
`github_pat_...`, `sk-...`). A secret in another form passes with no change. It never masks the date, the amount, the
currency or an account of a ledger line, also when the payee next to it is a word such as `PASSWORD:`. The limit
of that: a decimal number followed by a currency-like word in capitals (`12.50 USD`) is taken as an amount and stays
visible, also when it is a secret.

- The runner puts the text of a step (its alerts, its error line, the names of its counts) in the run log and in
  the commit message after this filter only. A step must not print a secret. A repo that commits its run log needs
  a secret scan before the commit (`pipeline.pre_commit` in `sources.yaml`).
- The log of a background run (`<state_dir>/last-run.log`) is the output of the run command with no filter. It is
  not in git, and only its owner can read it (mode 600).
- The status file (`<state_dir>/status.json`) holds the `needs_decision` items of a step with no filter. It is not
  in git.

## Connectors and SimpleFIN

A connector step (`docs/connectors.md`) reads a bank feed. The SimpleFIN access URL is a password: anyone who has it
can read the balances and lines of each connected account until it is revoked at the server.

- **The secret flow.** `bookbot simplefin.claim --step bank` reads the setup token from the terminal (not shown) or
  from stdin, never from an argument (argv is in the shell history and the process list). It sends one POST to the
  claim URL and stores the answer, the access URL, at the `keychain:` reference of the step (macOS `security`
  through stdin, Linux `secret-tool` through stdin, Windows Credential Manager via `advapi32`), then reads it back
  to check it. `sources.yaml` holds only the reference (`keychain:NAME`, `keychain:SERVICE/ACCOUNT`, `env:NAME` or
  `file:PATH`), never the value. A keychain name (NAME, or SERVICE
  and ACCOUNT) is letters, digits, `.`, `_`, `@`, `+` and `-` only, so it cannot change the command that stores the
  secret. The connector process (`python -m bookbot.connectors.run`) reads the secret itself: it is not in the
  environment or the argv of the runner, and a replay never reads it.
- **A setup token works one time.** If the claim gets HTTP 403, someone may have claimed the token first. Revoke it at
  the server and make a new one. A setup token in output is masked by `redact` (a URL in base64), and an access URL
  by the user-and-password filter.
- **The host allowlist.** The claim URL and the access URL must be `https`, on port 443, on a host in the
  `allowed_hosts` of the step (default: the two SimpleFIN Bridge hosts). The match is exact (no suffix match). A
  redirect is never followed, so the credentials go only to the host that was checked. The host is checked before a
  request counts toward the budget. Add another host only if you trust that server with your bank data.
- **The request budget.** The server allows about 24 requests a day and can turn off an access that asks for more.
  bookbot keeps its own count (`max_requests_per_day`, default 6, at most 24) in `<state_dir>/simplefin/`. A retry
  of the runner posts the answer that the failed try saved and asks the server nothing.
- **Which surfaces make a request.** The page Data & Connections of the household server, when the person presses a
  button there or turned the morning check on ("The household server"). The step (through the runner) and the
  command-line operations `simplefin.claim` and `simplefin.fetch_accounts`. Those two are `cli_only`: never an MCP tool,
  never on the Fava page, refused by `ops.call`. The MCP tool `simplefin_accounts` answers from the last saved answer
  and says how old it is. The step itself also runs from `pipeline.run` and `pipeline.execute`: the MCP tools
  `pipeline_run` and `pipeline_execute`, and the Fava Refresh button when `fava: {writes: true}`. Each sends a request
  only after the person types `REFRESH`, and the request counts toward the budget. Their dry run sends none.
  `simplefin.replay`, `simplefin.remap` and `simplefin.connect` write to the books and make no request, so through MCP
  they are confirming tools (words `REFRESH`, `REMAP` and `CONNECT`).
- **Raw snapshots.** Each fetch saves the raw answers in `<state_dir>/raw/<step>/` (by default `.ingest/raw/`): mode
  0600 in a folder of mode 0700, with a `.gitignore` of `*` so that no copy of the repo commits them. They hold
  account names, balances and lines, but no credential: a snapshot with a user and password in a URL is not saved.
  They are deleted after `raw_keep_days` (default 90) each time a fetch saves one. Delete the folder to remove them
  all; a replay then has nothing to read.
- **Text of the server is data.** Names, payees and descriptions are cleaned (no control characters, a length cap, and
  no invisible, bidirectional or private-use characters)
  and quoted on one line. They go to the rules as text and never become an instruction or a directive. Each
  generated text passes the write guard (`parse_proposed`), which allows only the custom types that bookbot writes.

### The csv, ofx, qif, evm and prices connectors

- **File connectors** (`csv`, `ofx`, `qif`) read only the files that match the `files` globs of the step. They make
  no request and read no secret. The text of each file goes into the raw snapshot, with the same rules as above
  (0600, not in git, `raw_keep_days`). A file over `max_file_mb` is not read.
- **OFX account numbers.** The account key is the type and the last 4 characters of the number (`account_digits`).
  The full number is not written to `sources.yaml`, the ledger or the step report. The raw snapshot holds the file
  as it is.
- **`evm`** (experimental) needs public addresses only, never a private key or a seed. An Etherscan key at the
  `secret` of the step goes only in the query of each request to `base_url`: `https`, no user, no query of its own,
  no redirect followed. The key is not in the snapshot (the saved query has no `apikey`), the output or the step
  report. `api: blockscout` sends no key and reads no secret. `base_url` is not an allowlist: name only an explorer
  that you trust with your addresses. The request budget is `max_requests` per run (default 60), and a retry of the
  runner asks the explorer nothing.
- Only the tokens in `tokens` are read. A token that is not in the list and a transfer of zero (address poisoning)
  are counted, not posted. Text from the chain is data, like text of the bank.
- **`prices`** (opt-in) fetches public European Central Bank foreign-exchange rates from `api.frankfurter.dev`
  (`/v2/rates`, `providers=ECB`). It requires `https` on port 443, refuses credentials in the URL and never follows
  redirects. Requests contain only the configured ISO currency codes and date range — no account names, payees,
  amounts or secrets.

## Plugins

A plugin (`docs/plugins.md`) is code of another package that runs in the bookbot process, with your rights. bookbot
cannot sandbox it. What bookbot controls is exposure:

- **Off until listed.** An installed plugin is never imported until `books.yaml plugins:` lists it. Installing a
  package, also as a dependency of another one, changes nothing.
- **Surfaces are granted.** The default grant of a plugin of another package is `[cli]` (the plugins of bookbot have
  the surfaces of their manifests: see below). A plugin's operations become MCP tools only with `mcp` in
  its `surfaces`, and Fava buttons only with `api` and `ui`. The manifest can allow fewer surfaces; never more. On
  the command line a write of a plugin is like each write: `--no-dry-run` writes (see "The command line").
- **Writes are declared.** An operation that writes needs `capabilities.writes` in the manifest, and it goes through
  the same guards as bookbot's own: a dry run by default, the word in the request on api and ui, and on MCP a
  confirming tool that shows the arguments in its question and has `anthropic/requiresUserInteraction`. A `cli_only`
  operation of a plugin is never a tool, whatever the grant.
- **Names are kept.** A plugin cannot take a namespace of bookbot, the name of an operation that exists, or its MCP
  tool name (`a.b_c` and `a_b.c` are both `a_b_c`); such an operation is refused, alone, with a message that names
  both owners.
- **The plugins of bookbot.** `simplefin`, `csv`, `ofx` and `qif` ship with bookbot and are on in each repo, with
  the surfaces of their manifests; `enabled: false` turns one off, and `surfaces:` narrows it. `evm` (experimental;
  sends wallet addresses to an explorer) and `prices` (sends currency codes and date ranges to `api.frankfurter.dev`)
  are off until `books.yaml` lists them (`plugins: {evm: {}}` or `plugins: {prices: {}}`).
- **Code from a file.** `connector: package.module:Class` in `sources.yaml` is imported only when `sources.yaml`
  belongs to the current user (as `books.yaml`).
- **What it does not cover.** Malicious code in a package you install. Pin the versions (`version:` in `books.yaml`,
  hash-pinned installs), read the `capabilities` that `plugins.list` shows, and run `bookbot plugins.doctor --deep`,
  which imports each module in a new process and reports files written, network and programs at import.

## Files that bookbot writes

The MCP audit database is made with mode 600, in a new folder with mode 700: it holds the arguments of each call.
The token store is written with mode 600 (it holds hashes only). The HTTP MCP state key
(`<state_dir>/mcp_state.key`) and inbox uploads (`<state_dir>/inbox/<yyyy-mm>/`) are written with mode 600. The files of `bookbot init` hold no secret and
follow your umask. The log of a background run is mode 600. The saved answers of a connector are mode 600 in a
folder of mode 700. `bookbot mcp setup` keeps a copy of each client config that it changes, with mode 600
(`*.bookbot-backup-*`, in the starter `.gitignore`). `bookbot doctor` writes nothing and never shows a secret. On
Windows, POSIX mode bits do not restrict NTFS permissions; keep the books folder inside your own Windows user
profile (`%USERPROFILE%`) rather than a shared or cloud-synced directory.

A whole-file write goes to a temp file with a random name in the same folder, then replaces the file in one step.
A reader never sees half a file, and a symlink at the path is replaced, not followed. Files that are appended to or
held open (the lock file, the log of a background run) are written in place.

## The generated workflow

`schedule.render` gives a GitHub Actions workflow that names its actions by tag (`actions/checkout@v4`,
`astral-sh/setup-uv@v5`). A tag can move. Before you use the workflow, replace each tag with the commit SHA of a
release that you checked.
