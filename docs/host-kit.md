# The host kit: a repo with its own server or engine (0.5)

Most repos use `bookbot mcp serve`, the Fava page and bookbot's runner. Some repos run bookbot from their own code:
an MCP server with more tools than the operations, or an ingestion engine of their own (`engine: external` in
`sources.yaml`). This page is for that code. It names the parts of bookbot that such code may import.

Import them from `bookbot.api.host` only. Every other module of bookbot is internal and can change in any version.
The names follow the rules of `bookbot.api` (one `API_VERSION`, see `plugins.md`). They are part of API 1.0, the
first version, in bookbot 0.5.

```python
from bookbot.api.host import mcp_operations, tool_kind
```

## The tool table of your MCP server

A repo server that keeps its own table of tools (a good safety check: each new tool is named by hand) must build it
from the operations that may be tools. A new version of bookbot can add operations: 0.5 adds `plugins.list`,
`plugins.doctor` and the operations of the simplefin plugin; 0.8 adds `pipeline.record` (`pipeline_record`, kind
`confirm`, word `RECORD`).

- `mcp_operations(root, *, hidden=(), read_only=False)`: the operations of the catalog of the repo at `root` that
  are on the mcp surface (`Op.on("mcp")`), less the names in `hidden`, less the writes when `read_only`, in name
  order. An operation for the command line only, and an operation of a plugin whose grant in `books.yaml` leaves
  `mcp` out, are never in the list. `registry=` uses that registry in place of the catalog.
- `tool_kind(spec)`: `"confirm"` for an operation that writes, `"read"` for one that does not. A write must be a
  confirming tool (`attach` or `confirming_tool` make one).

```python
TOOL_KINDS = {"whoami": "read", "commit_entries": "confirm", ...}  # your own tools, by hand

def check_table():
    ops = {s.tool_name: tool_kind(s) for s in mcp_operations(ROOT, hidden=MCP_HIDDEN)}
    missing = set(ops) - set(TOOL_KINDS)
    if missing or any(TOOL_KINDS[n] != k for n, k in ops.items() if n in TOOL_KINDS):
        raise RuntimeError(f"new or changed tools: {sorted(missing)}. Add them to TOOL_KINDS.")
```

Do not filter with `not spec.cli_only`. `cli_only` is true only for an operation on the command line alone; an
operation on `cli` and `api` (such as `plugins.doctor`) is not cli_only and is still not a tool.

## A confirming tool for a function of your own

`confirming_tool` and `attach` make a tool for an operation. A repo server can also have write tools that are not
operations (for example `commit_entries`). `asking_tool` makes one with the same code, so it asks the person in the
same way on each MCP protocol version:

```python
from bookbot.api.host import AskPerson, Preview, asking_tool, confirm_word

@asking_tool(prepare=commit_preview, asker=AskPerson(...), context_type=Context, args_max=8000)
def commit_entries(text: str, message: str, *, preview: Preview) -> dict:
    """Append Beancount entries to the ledger and commit."""
```

- `prepare(**arguments)` gives a `Preview`, or a dict: the result of the tool, with nobody asked (a bad entry, a
  line that does not exist). It must change no file. It runs in each round of the question, and once more just
  before the write. Sync or async.
- `Preview(word, text, data=None, note="", label="preview", headline="")`. `word` is the word for this call:
  `confirm_word(closed_years)` gives `BOOK`, or `CHANGE <year>` for a write in a closed year. `text` is what the
  person reads (after `redact`, between `<<<` and `>>>`; a mark or a hidden character in it shows as `> > >` or as
  `\u202e`). `data` is more data that the digest covers (each line that the write books, for example). `note` is a
  line after the preview, such as a CLOSED YEAR warning.
  `headline` is one plain sentence after "If you type <word>, " (for example "this adds 1 line to 2026."): your
  server writes it, never from bank text, since it is outside the marks. Empty: the tool name and the first
  sentence of its doc.
- `write(**arguments, preview=...)` writes. It gets the preview that the person saw. Its parameters (less
  `preview`) are the inputs of the tool, and the first line of its doc starts the question. Sync or async.
- The question: `If you type <word>, <headline>` (or `<name> runs: <first sentence of the doc>`), the preview, the
  note, `Type <word> to confirm.`, and a calm way out: `Press Escape or Cancel to change nothing — nothing changes
  unless you type <word>.` Last, under `Details, for checking:`, `Tool: <name>. Arguments: <JSON>` (each argument
  that is not its default, after `redact`, never cut; over `args_max` characters, default `ARGS_MAX` = 2000, nobody is
  asked) and `Digest of the arguments and the preview: <16 hex>. Request <8 hex>.` It is the same text in each round
  while nothing changed.
- The answer: a form with one field, `confirm`, made for the word of this call (`confirm_schema(word)`). A request
  id takes one answer: an answer that is sent again asks again. A decline, a cancel or another word writes nothing.
  A client that cannot ask is refused, and nobody is asked. A preview that changed before the write writes nothing.
- `AskPerson(check=, asked=, confirmed=, hint=, ttl=)` connects it to your server: `check` runs before each question
  (a revoked token stops it), `asked(tool, args, request)` when a new question goes out (an audit row), `confirmed
  (word)` just before the write (an audit row; if it raises, nothing is written).
- A direct Python call of the tool (no MCP SDK) is refused: it never writes with nobody asked.
- `arguments(params, args, *, args_max)` and `question(name, doc, shown, preview, key_digest, request)` give the
  same texts, for a tool that asks in its own way.

`confirming_tool(spec, AskPerson(...), Context)` is built on the same code: its prepare is the dry run of the
operation, and its word is the word of the operation.

## The MCP kit for the guard and the audit log of your server

A repo server has a guard around each tool (a token check, an audit row, errors that the client can read). Take the
parts it needs from `bookbot.api.host`, not from `bookbot.mcp.*`. The token store and the audit table are the same
files as those of `bookbot mcp serve`, so `bookbot mcp token mint` and `bookbot doctor` work on them too:

```python
from bookbot.api import load_books
from bookbot.api.host import AuthError, audit_row, mcp_settings, verify_token

S = mcp_settings(load_books(ROOT), os.environ.get("MY_MCP_TOKENS"), os.environ.get("MY_MCP_DB"))
token = verify_token(S, token_text)                 # AuthError: refuse, and write a refused row
audit_row(S, token_id=token.id, surface="mcp", tool=name, args=args, ok=True)
```

| Name | What it is |
|---|---|
| `AskPerson`, `ConfirmationUnavailable`, `QUESTION_TTL` | How a confirming tool asks; the refusal of a client that cannot ask; the seconds that a question stays open (use it for `RequestStateSecurity.ephemeral(ttl=...)` too) |
| `can_elicit(ctx)` | True when the client declared form elicitation |
| `confirm_word(years, book_word="BOOK", change_word="CHANGE {year}")` | The word for a write: `BOOK`, or `CHANGE <year>` for closed years |
| `Questions(ttl)`, `digest(data)` | The open questions of a tool (one answer per request id); a short sha256 of JSON data |
| `PLAN_ARG`, `ANSWER_ARG`, `RESOLVED_ARGS` | The parameters that the MCP SDK fills in a confirming tool. Leave them out of audit rows |
| `read_tools(tools, write_names)` | The tools that are not writes, for a read-only server |
| `KIND_KEY`, `USER_INTERACTION_KEY` | The `_meta` keys of a tool: its kind (`bookbot/kind`), and `anthropic/requiresUserInteraction` for a confirming tool |
| `client_of(context)` | (protocol version, "client name and version") of a call, after `redact` |
| `Token`, `AuthError`, `token_fields`, `audit_schema`, `args_digest` | The token record, the refusal, the fields of the token file, the SQL of the insert-only audit table, the sha256 of the arguments of a row |
| `redact(text)` | Mask secrets of a known form (also in `bookbot.api`) |
| `mcp_settings(books, env_tokens=None, env_db=None, header=...)`, `McpSettings` | The settings of the token code from the `owner:` and `mcp:` sections of `books.yaml`. `env_tokens` and `env_db`, when set, replace the paths of the token store and the audit log (for example from env variables of your server). `header`: the comment at the top of the token store |
| `mint_token(s, name, days=90, path=None, role=None)`, `verify_token(s, token, path=None, now=None)` | Make a token: `(id, token)`, only the sha256 is stored. Check a token: a `Token`, or `AuthError` (bad, ended, revoked) |
| `list_tokens(s)`, `revoke_token(s, token_id)`, `load_tokens(s)`, `save_tokens(s, rows)` | The records with no hash; revoke one (False when unknown or revoked); the raw records and an atomic write of them |
| `migrate_tokens(s, db)` | Copy the records of an old `mcp_tokens` table of an audit database into the token store. Returns the ids added |
| `audit_row(s, *, token_id, surface, tool, args, ok, error="", detail="", status="", protocol="", client="")`, `connect_audit(s)` | Add one row to the insert-only audit table (the arguments as a sha256 only); open the audit database (0600, made if missing) |

## An ingestion engine of your own

A repo with `engine: external` in `sources.yaml` runs the steps with its own code. It can use bookbot's parts for
the plan, the run log and the alerts, so that its log and its morning summary read like bookbot's:

| Name | What it is |
|---|---|
| `load_pipeline(path)`, `Pipeline`, `Step` | `sources.yaml`, checked |
| `plan_steps(pipeline, last_good, today, only=None, everything=False, trigger=None)` | The run plan: each step, due or not, with the reason. A `fed_by` step is never due; `only` runs it |
| `last_good_runs(log)`, `log_entries(log)` | The last good run of each step, and the entries of the run log |
| `source_status(pipeline, root, today)`, `input_date(spec, today, root)` | The age of each source; the date of a hand-kept input file |
| `sh(cmd, cwd, timeout=120, group=False, ...)`, `stop_group(proc)`, `TIMED_OUT` | Run a step command (its own process group stops at the timeout) |
| `last_json(out)`, `step_report(step, code, out, seconds)` | The step contract: the last JSON line of the output, as a step row (counts, alerts, `needs_decision`, `late_lines`) |
| `name_late_lines(steps, results)` | After a failed `check.all`: the `LIKELY CAUSE` alert for a late line before a balance that fails |
| `trim_log(text, keep)` | Keep the newest runs of a run log |
| `alert_key`, `alert_state`, `join_alerts`, `run_alerts`, `sorted_runs`, `alert_changes` | New, still and cleared alerts across runs |
| `tracked_files(paths, root)`, `stageable_files(paths, root)` | Which changed files git tracks, and which a commit may stage |
| `HELD_ENV` | The env variable that tells a child process that its parent holds the ledger lock |
| `names_of(root)`, `audit_commits(root, allowed, ...)` | The file names of the repo; the audit of the commits of the last days |

These names are in `PROVISIONAL` of `bookbot.api.host`: they may still change in a minor version until bookbot 1.0.
In 0.8, `sources.yaml` `pipeline:` adds `pre_pull`, `derived_files`, `log_dir`, `log_copies`, `commit_failed_log`, and
`preflight_grace_days`, and `pipeline.record` records external / `fed_by` step runs, so most repos can migrate onto
bookbot's runner (`engine: bookbot`).

## Fetch a connector step, post nothing

A repo that keeps its own posting can still use the transport of a connector (the secret, the request budget, the
allowed hosts, no redirects, the saved answer). And a repo that thinks of a move to a connector can compare
bookbot's records with its own on the same answer (a shadow run).

```python
from bookbot.api.host import fetch_step

got = fetch_step(ROOT, "bank")              # a step of sources.yaml with `connector:`
got.snapshot.responses[0]["body"]          # the raw answer of the service (the same JSON as before)
got.batch.txns, got.batch.balances         # the records that a real run would post
got.path                                   # the saved answer (.ingest/raw/<step>/, mode 0600)
got.requests                               # the requests that this call made
```

- `fetch_step(root, step_id, *, days=None, now=None, raw=None)`. It writes no ledger file and takes no ledger lock.
  It saves the answer as a real run does, so a later `simplefin.replay` or a retry can use it. `days` is the window
  (default: `window.days` of the step).
- The request budget is the one of the step. When it is used, the snapshot is `skipped` with a `SIMPLEFIN BUDGET`
  alert, and no request is made.
- `raw=` takes a saved snapshot (a path) or a `Snapshot`: no network. To compare with an older tool, wrap its saved
  answer: `Snapshot("simplefin", "<step>", fetched_at, start, days, [{"what": "accounts", "params": {}, "status":
  200, "body": <the saved JSON>}])`.
- The records use the account map of the step and the remaps of the book, so the book must load.
- `fetch_step` and `Fetched` are provisional, as the connector types are.

## A secret that another tool stored

`keychain:NAME` reads the item with service `NAME` and account `bookbot` (macOS). A repo that stored its secret
before bookbot (for example service `my-books-simplefin`, account `access-url`) can name both:

```yaml
secret: keychain:my-books-simplefin/access-url
```

- macOS: `security find-generic-password -s my-books-simplefin -a access-url -w`. The item is used as it is; nothing
  is stored again.
- Linux (`secret-tool`): attributes `service=my-books-simplefin account=access-url`, as `store` writes them.
- The first `/` splits the service and the account. Each is letters, digits and `. _ @ + -` (1 to 100
  characters); another name is refused when `sources.yaml` loads. `keychain:NAME` works as before.

## Lines that an older importer booked

A repo that moves a feed from its own importer to a connector step has entries with its own ids (for example
`simplefin_id: "sfin:<line>"`), not an `import-id`. The option `known_ids` of the step makes them count as booked,
so the first run does not post them again:

```yaml
options:
  known_ids:
    - {meta: simplefin_id, form: "sfin:{line}"}
```

See "Lines that an older importer booked" in `connectors.md`. Run a dry run on a saved answer first (`fetch_step`
above, then `simplefin.replay`), and check that `dupes` counts the old lines.

Not in 0.5: a `custom "import-ignore"` with a prefix (to skip many old ids at once).

## Late lines in a sync of your own

A connector step names a new line that is dated before a `balance` entry of the book (`LATE LINE`), and after a
failed `check.all` names it as the likely cause. A sync of the repo that books lines itself can give the same alerts:

```python
from beancount import loader
from bookbot.api.host import NewLine, balance_failures, late_line_alert, late_line_causes, late_lines

entries, errors, _ = loader.load_file(MAIN)          # the book before the write; it must load with no error
new = [NewLine(date, account, other, amount, currency, line_id, payee) for ... in lines_to_book]
late = late_lines(entries, new)
alerts = [late_line_alert(x) for x in late]            # LATE LINE: <account>: <date> "<text>" ... is dated before ...
# ... write, then load again:
_, errors, _ = loader.load_file(MAIN)
causes = late_line_causes(late, balance_failures(errors), "personal-sync")   # LIKELY CAUSE: ...
```

- `NewLine(date, account, other, amount, currency, id, text="")`: `amount` is the amount on `account`; `other` gets
  the negative.
- `late_lines(entries, lines)` is pure. It checks both accounts of each line, and each parent account, against the
  `balance` entries of the same currency dated after the line (a balance is checked at the start of its day). A
  `pad` between the balance before and that one takes the change: no item. One item per line: the first balance
  after it, and `later`, the count of later ones.
- Put the items in `late_lines` of the last JSON line of your step (the step contract), so that `step_report` and
  `name_late_lines` read them.
- A connector step uses the same function.

## A dry run of your sync on a temporary copy

A dry run of a connector step checks what it would write on a temporary copy of the repo (`WOULD FAIL`). A sync of
the repo can do the same before it writes, with the same code:

```python
from bookbot.api import load_books
from bookbot.api.host import balance_failures, check_changes, load_uncached, overlay

changes = {MAIN_DIR / "imports" / "2026.beancount": old_text + new_text}   # path -> the whole new text
with overlay(ROOT, changes, skip=[".ingest"]) as tmp:                       # a copy: links to the real files
    _, errors, _ = load_uncached(str(tmp / "books" / "personal" / "main.beancount"))
    failed = balance_failures(errors)                                       # then late_line_causes, as above
# or bookbot's built-in checks of one book (load, locks, snapshot) on such a copy:
book = load_books(ROOT)["personal"]
rows = check_changes(book, ROOT, changes, "tests/snapshots/books.json", skip=[".ingest"])
would_fail = [r for r in rows if not r.ok]
```

- `overlay(root, changes, skip=())` is a context manager. It yields a temporary folder with a link to each file of
  the repo, and a real file with the new text for each changed one. The real files are never opened for writing. The
  folder is removed at the end, also after an error. Left out: `.git`, the folders of tools, Beancount's pickle
  caches, and the folders in `skip` (paths from the root, such as the state folder `.ingest`). A path in `changes`
  must be in the repo.
- `load_uncached(path)` loads a book with no pickle cache: `(entries, errors, options)`. Use it on a copy. The cache
  of the real book (also one file set by `BEANCOUNT_LOAD_CACHE_FILENAME`) would give the old entries.
- `check_changes(book, root, changes, snapshot_file, skip=())` gives the rows of `check.all` for one book as it would
  be after the changes. A path of the copy in a detail is given as the path of the repo.
- A script on the copy (your own check, a balance helper) gets the folder from `overlay`: give it the paths in
  `tmp`, never the real ones.

## Read a secret reference

A repo server or a sync can read the same references as bookbot (`keychain:NAME`, `keychain:SERVICE/ACCOUNT`,
`env:NAME`, `file:/path/to/secret`), for example the `mcp.token` of `books.yaml`:

```python
from bookbot.api.host import SecretError, resolve_secret

try:
    token = resolve_secret(books.mcp.token, hint="scripts/mcp_token.py mint --keychain")
except SecretError as e:
    refuse(str(e))        # the message never holds the value
```

- `resolve_secret(ref, *, hint="", env=None)`: the value, with spaces cut. `hint` says how to store a missing
  keychain secret (it is put in the error). `env` is the environment for an `env:` reference (default `os.environ`).
- macOS reads the keychain with `security find-generic-password` (`BOOKBOT_KEYCHAIN_FILE` names another keychain
  file, for a test); Linux with `secret-tool lookup`. When `BOOKBOT_HOSTED=1` or Linux `secret-tool` is absent, a
  `keychain:SERVICE/ACCOUNT` (or `keychain:NAME`) reference falls back deterministically to
  `BOOKBOT_SECRET_<UPPER_SLUG>`, `BOOKBOT_SECRET_<ACCOUNT>`, or `<ACCOUNT>` in the environment. `file:/path/to/secret`
  reads a trimmed UTF-8 secret file (read-only; bookbot never writes it). A missing item, a bad reference or an empty
  env variable is `SecretError`.
- Never log the value, never put it in argv of another program, never write it to a file of the repo.

## Cloud hosting kit (0.8)

For multi-user or hosted deployments, bookbot 0.8 adds an optional cloud hosting kit. `bookbot-ledger` is not on PyPI
yet (the name `bookbot` on PyPI is another project: do not run `pip install bookbot` or `pip install bookbot-ledger`).
Install from the tagged git release with all extras needed by `bookbot serve` (`fava`), `bookbot mcp serve --http`
(`mcp`), and Cloudflare Access JWT verification (`cloud`, which adds `pyjwt[crypto]>=2.9`, lazy-imported by
`bookbot.auth.access`):

```sh
uv tool install --python 3.13 --with-executables-from beancount,beanquery,fava \
  "bookbot-ledger[fava,mcp,cloud] @ git+https://github.com/cylon56/bookbot@v0.8.0"
```

In a uv project, run:

```sh
uv add "bookbot-ledger[fava,mcp,cloud] @ git+https://github.com/cylon56/bookbot@v0.8.0"
```

### `hosting:` config and `users.yaml`

Configure `hosting:` in `books.yaml` (see `config-reference.md`). `mode: local` keeps default loopback behavior
unchanged. `mode: cloudflare-access` requires `hosting.access` (with **distinct** `ui_aud` and `mcp_aud` audience
tags; startup is refused if they match) and `hosting.users_file`.

When deploying behind Cloudflare Access, **you must set `hosting.public_ui_origin`** (for example
`https://books.example.com`) and **`hosting.public_mcp_origin`** (for example `https://mcp.example.com`). Without
them, the public `Host` header is not in the trusted host list (`TRUSTED_HOSTS` for `bookbot serve`,
`TransportSecuritySettings.allowed_hosts` for `bookbot mcp serve --http`), and proxied requests are rejected.

```yaml
users:
  - email: alice@example.com
    roles: [owner]
    entities: ["*"]
  - email: bob@example.com
    roles: [bookkeeper]
    entities: [acme, beta]
  - common_name: ci-sync.example.com
    roles: [automation]
    entities: [acme]
```

Supported roles are `viewer`, `bookkeeper`, `cfo`, `owner`, and `automation`. Set `BOOKBOT_HOSTED=1` in container
runtimes to allow a non-matching container UID on an explicit `--root` and disable `bookbot.update` endpoints.

### Multi-book web gateway (`bookbot serve`)

```sh
bookbot serve --root /books --host 127.0.0.1 --port 5077 --mode cloudflare-access
```

`BookbotWebApp` mounts all books from `books.yaml` via Fava's `create_app(..., read_only=True, poll_watcher=True)` with
Fava 1.31 XSS escaping, attachment sandboxing, and `clean_path` normalization. In `cloudflare-access` mode:

- Every request verifies `Cf-Access-Jwt-Assertion` (RS256/ES256) against `https://<team_domain>/cdn-cgi/access/certs`
  via `bookbot.net` and maps `email` or `common_name` against `users.yaml`.
- Enforces `user.allows_book(book_id)` on `/<book_slug>/*` and blocks Fava's interactive query routes
  (`/<book>/query/`, `/<book>/api/query`, `/<book>/download-query/`) for `viewer`-only users. Book-scoped dashboard
  queries (`/<book>/extension/FavaDashboards/query`) remain accessible so starter dashboards load.
- Issues `__Host-bookbot_session` (`Secure; HttpOnly; SameSite=Lax; Path=/`) bound to the authenticated identity.
- Exposes `POST /_bookbot/inbox/upload` for `bookkeeper` and `owner` roles: magic-byte-verified PDF, ZIP, CSV, OFX, QIF,
  PNG, and JPEG uploads up to 25 MB, stored mode `0600` under `<state_dir>/inbox/<yyyy-mm>/` with SHA-256
  deduplication.

### Streamable HTTP MCP (`bookbot mcp serve --http`)

```sh
bookbot mcp serve --root /books --http --host 127.0.0.1 --port 8080 --path /mcp
```

- Persists a 32-byte `RequestStateSecurity` key from `BOOKBOT_MCP_STATE_KEY` (64 hex chars or base64) or
  `<state_dir>/mcp_state.key` (mode `0600`), bound to the authenticated principal.
- Persists immediate token revocations in SQLite (`mcp_revocations` in `audit_db`; also `bookbot mcp token revoke ID
  --db`).
- Enforces role and entity scoping per tool, authenticating via Cloudflare Access JWT (in `cloudflare-access` mode) and
  bearer token (`reader` mapped to `viewer`, `bookkeeper`, and `owner`; intersected with Access user roles when both
  are present).
- Requires `hosting.public_mcp_origin` behind Cloudflare so the public `Host` and `Origin` are trusted.
- **Warning:** in `local` mode, `mcp.require_token: false` (written by `bookbot init --household` for stdio) gives
  `owner` access to every book to any process that can reach the loopback port. Keep `require_token: true` or use
  `cloudflare-access` mode with `--http`.

### Single-writer lease and signed bundle replication

```sh
bookbot lease status  --store file:///path/to/store
bookbot lease take    --store file:///path/to/store --holder worker-1 --ttl 300
bookbot lease release --store file:///path/to/store --holder worker-1

bookbot bundle publish --store file:///path/to/store --root /books
bookbot bundle fetch   --store file:///path/to/store --dest /srv/books
```

- Both `file://` and `s3://bucket[/prefix]` (lazy `boto3` import) are supported. Keys resolve via `--key-ref` or
  `BOOKBOT_LEASE_KEY` / `BOOKBOT_BUNDLE_KEY`.
- `lease.json` is HMAC-SHA256 signed with `holder` and monotonic `generation` protected by compare-and-swap.
- Bundles are deterministic HMAC-SHA256 signed `tar.gz` archives of `.beancount` files (with `document` directives and
  `option "documents"` stripped) plus `dashboards.tsx`. `fetch` verifies HMAC and SHA-256 manifest hashes, runs
  `bean-check` in a staging directory, and atomically replaces files via `os.replace`.

### Central TLS (`bookbot.net`)

Outgoing HTTPS requests (connectors, `bookbot update`, and Cloudflare Access JWKS fetches) go through `bookbot.net`,
honoring `BOOKBOT_CA_BUNDLE` and `SSL_CERT_FILE` (failing closed if a configured path is missing, unreadable, empty, or
invalid PEM) and sending `User-Agent: bookbot/<version>`.
