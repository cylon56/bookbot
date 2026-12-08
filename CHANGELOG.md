# Changes of bookbot

One part for each version, the newest first. The version is `__version__` in `bookbot/__init__.py`. Change it only in
a commit that changes bookbot, and add a part here in the same commit.

## 0.5.0 (2026-12-08)

Plugins. A package can add operations and connectors through one manifest in the entry point group
`bookbot.plugins`. It does nothing until `books.yaml plugins:` turns it on, and then only on the command line unless
`books.yaml` grants more surfaces. See `docs/plugins.md`.

Changes that a repo must act on:

- A repo operation (`books.yaml operations:`) whose name bookbot has is refused alone, with a line on stderr and,
  now, a failed `plugins` row in `check.all`; bookbot's operation keeps the name. `plugins.doctor` warns when a repo
  operation is in a namespace that bookbot keeps (`review`, `rules`, `check`, `simplefin`, `csv`, ...): rename it
  before a version of bookbot takes the name. Plugin names are namespaces too, so `csv`, `ofx`, `evm` and
  `simplefin` are kept.
- A third-party connector should move from the entry point group `bookbot.connectors` to a plugin manifest
  (`connector: <plugin>.<name>`). The old group still works for a bare name. bookbot's own entry points in that group
  are gone: its connectors are in plugins of bookbot.
- `connector: evm` needs `plugins: {evm: {}}` in `books.yaml`: `evm` is experimental, so its plugin is off until a
  repo lists it. `simplefin`, `csv` and `ofx` are on by default (`enabled: false` turns one off).
- `connector: package.module:Class` needs a `sources.yaml` that belongs to the current user.
- Add `BOOKBOT_PLUGINS_STRICT=1` to CI and the pre-commit hook, so that a plugin that fails to load fails the run.
- A repo MCP server that builds its own tool table from `ops.operations()` must filter with `spec.on("mcp")`, or use
  `bookbot.api.host.mcp_operations(root)`, and give each new tool a kind. After `load_operations()` the registry now
  has `plugins.list`, `plugins.doctor` and the operations of the simplefin plugin (`simplefin.accounts`,
  `simplefin.status`, `simplefin.remap`, `simplefin.replay`). A filter on `not spec.cli_only` keeps `plugins.doctor`,
  which is not on mcp. A server with an exhaustive table of tools then does not start ("tools and TOOL_KINDS
  differ"). Hide what you do not want with `hidden=`, or narrow a plugin in `books.yaml`
  (`plugins: {simplefin: {surfaces: [cli]}}`).

New:

- `Op.surfaces` and `op(..., surfaces=...)`: some of `cli`, `mcp`, `api`, `ui`. Each surface asks `spec.on(surface)`.
  `cli_only=True` is short for `surfaces=("cli",)`, and `Op.cli_only` is a property. `describe()` and `help --json`
  have two more fields per operation: `surfaces` and `plugin`.
- `books.yaml plugins: {<name>: {enabled, version, surfaces, config}}`. The default grant is `[cli]`. The config is
  checked by the plugin's model; an error marks that plugin only. A YAML boolean key (`off:`) loads as `false`, and
  `plugins.doctor` says to quote it.
- Plugin operations are `<plugin>.<op>`. A plugin cannot take a namespace of bookbot. An operation that writes needs
  `capabilities.writes`. Two operations never share an MCP tool name.
- A plugin that fails to load (or an `operations:` module) never stops bookbot: one line on stderr, a `plugins` row in
  `check.all`, a note on the Fava page, a row of the MCP `whoami`. `BOOKBOT_PLUGINS_STRICT=1`: the CLI exits 2 and the
  MCP server does not start.
- `bookbot plugins.list` and `bookbot plugins.doctor [--deep]`.
- The MCP server and the Fava page use the catalog of their own repo; two ledgers in one Fava process no longer share
  operations. A tool of a plugin has `bookbot/plugin` in its `_meta`.
- `bookbot.api`: the public API for plugins, `API_VERSION = (1, 0)`, names loaded on first use; `bookbot.api.host`
  for code that runs bookbot. A test freezes both.
- `bookbot.testing`: `make_repo`, `fake_dist`, `install_source`, `OpHarness`, `assert_import_clean`.
- `config.SecretRef`: a config field that takes `keychain:`/`env:` references only.
- `examples/bookbot-hello`: a complete example plugin, loaded by the tests.
- The plugins of bookbot: `simplefin`, `csv`, `ofx` (on by default) and `evm` (off until listed). Each has the
  surfaces of its manifest unless `books.yaml` narrows them; their connectors keep their bare names.
- Dependency: `packaging>=22` (version ranges of plugins). It is in `uv.lock`.

The rules of 0.4.0 hold for each operation of a plugin: a `cli_only` operation is never an MCP tool or a Fava button;
on MCP a write is a confirming tool that shows its arguments in the question and has
`anthropic/requiresUserInteraction`; `confirming_tool()` and `ops.as_tool()` refuse an operation that is not on the
mcp surface; two operations never share an MCP tool name.

Connectors. A step can name a connector in place of a command. bookbot has four: `simplefin` (bank feeds), `csv` and
`ofx` (files), and `evm` (public wallets, experimental). See `docs/connectors.md`.

Changes that a repo must act on:

- None. A step with `connector:` stopped the run with an error in 0.4.0 (that stopgap is gone). It now runs
  `python -m bookbot.connectors.run`.

New:

- `Step.options`: the settings of a connector. The Options model of the connector checks them when `sources.yaml`
  loads. `options` on a step with `run` is refused.
- `bookbot.connectors`: the records (`ImportedTxn`, `BalanceObs`, `Batch`, `Snapshot`), the lookup of a connector
  (a plugin, the older entry point group `bookbot.connectors`, or a path), and the shared posting code. The ledger is the state: an `import-id` that the book has is
  never posted again.
- `simplefin` connector: claim, fetch in windows of at most `chunk_days` (default 60, at most 90), a daily request
  budget (`max_requests_per_day`, default 6, at most 24), `errlist` alerts, pending lines skipped (or notes in a
  file), balance entries only when they hold, a check for ids that change. A line that no rule matches is posted with
  the flag `!` to `Expenses:Uncategorized` or `Income:Uncategorized`. The import-id is
  `simplefin:<account id>/<line id>`.
- A connector step with no `window.days` asks for the days of its connector: 14 for SimpleFIN, so that a line that
  posts late still comes in.
- Saved answers (`.ingest/raw/<step>/`, mode 0600, not in git) are deleted after `raw_keep_days` (default 90).
- Operations: `simplefin.claim` and `simplefin.fetch_accounts` (command line only: they make a request),
  `simplefin.accounts` (the last saved answer and its age, no request), `simplefin.remap` (after a reconnect:
  `custom "simplefin-remap" "<old>" "<new>"` in the book, a dry run by default, word `REMAP`), `simplefin.replay` (a
  dry run by default, word `REFRESH`), `simplefin.status`.
- The runner retries a failed connector step with `--reuse-since`: the retry posts the answer that the first try
  saved, so it spends no second request.
- `csv` connector: a column map or a preset (`rocket-money`, `mint`), files that match the `files` globs of the step,
  `since` and `until`, a `categories` map, a balance at the start of the newest day. See `docs/connectors/csv.md`.
- `ofx` connector: OFX 1 (SGML) and 2 (XML) and QFX files; the account key is the type and the last digits of the
  number (`account_digits`). See `docs/connectors/ofx.md`.
- `evm` connector (experimental): the coin, internal and token transfers and the fees of public addresses on one EVM
  chain, through Etherscan V2 (a key) or a Blockscout explorer; a request budget per run. See
  `docs/connectors/evm.md`.
- A connector checks a balance per currency, at its own precision.

Security:

- `redact` masks a URL in base64 (a SimpleFIN setup token is one).
- The claim URL and the access URL must be https on a host in `allowed_hosts`. No redirect is followed.
- A secret reference is read in the connector process only. `keychain:` stores the value through stdin, not argv.
- No MCP tool and no Fava button sends a request to the SimpleFIN server, except a real run of `pipeline.run` or
  `pipeline.execute` after the word `REFRESH`, which runs the step. See "Connectors and SimpleFIN" in `SECURITY.md`.

A dry run of a connector checks what it would write. Before, a dry run skipped the checks: it passed, and the real run
failed `check.all` and was undone. Now `python -m bookbot.connectors.run --dry-run`, `simplefin.replay` and
`simplefin.remap` run the built-in checks (load and `bean-check` errors, locks, snapshot) on a temporary copy of the
repo with the new text. See "A dry run checks what it would write" in `docs/connectors.md`.

Changes that a repo must act on:

- `python -m bookbot.connectors.run --dry-run` exits 1 when the checks would fail (it exited 0). A dry run of
  `simplefin.replay` or `simplefin.remap` that would fail gives `ok: false`.

New:

- The step report of a dry run has `would_fail` (true or false). When it is true it also has `check_errors` and a
  `WOULD FAIL` alert. The outputs of `simplefin.replay` and `simplefin.remap` have `would_fail` and `check_errors`.
- `bookbot.checks.check_changes(book, root, changes, snapshot_file)`: the built-in checks of a book after a write, on
  a temporary copy of the repo (`bookbot.write.overlay`). The copy links each file of the repo and has a real file for
  each changed one. `.git`, the state folder and Beancount's pickle caches stay out, and the copy is removed at the
  end. A real file is never opened for writing. The book of the copy loads with no pickle cache.
- `checks.check_book(..., load=...)`: the function that loads the main file.

A step can be fed elsewhere. A step that only records data that an agent or a person gathers outside the pipeline
skipped at each run, and the plan listed it as due each day. Give it `fed_by: "<who>"` in `sources.yaml`.

New:

- `steps[].fed_by`: the step is never due (reason `fed by <who>`), also not with `everything` or as a `needs`. It runs
  when asked by name. Its sources still go old after their `stale_days`, and the plan and the morning summary list
  them.
- `pipeline.plan` has `not_due_steps`: each step that is not due, with the reason.
- `pipeline.morning` has `fed_elsewhere`, and its text a line "Fed elsewhere, never due". A step fed elsewhere is not
  in its `skipped` or `not_due` lists. `morning.summarize(..., fed=...)` takes the steps and who feeds them.

A late line is named. A bank line dated before a `balance` entry that the book has already (from a statement or a
snapshot) breaks that balance, and the run was undone with only "Balance failed". See "A late line" in
`docs/connectors.md`.

New:

- Before it writes, a connector step gives a `LATE LINE` alert for each new line dated before a `balance` entry of the
  book on one of its two accounts (or a parent), with the date of that entry, and lists the lines in `late_lines` of
  its report. A `pad` that takes the change gives no alert.
- When `check.all` fails on such a balance, the runner, `simplefin.replay` and a dry run add a `LIKELY CAUSE` alert:
  the line, and what to do (a rule that books it to another account, a decision on the line, or a check of the source
  of the balance). The run is undone as before. bookbot does not change the book to make the balance hold.
- The `load` row of `check.all` has `data: {"balance_failed": [{"account", "date"}, ...]}` when a balance entry fails.
- The run log gains no field and no existing text changes: the `LIKELY CAUSE` alert is in the `summary` of the run
  and the `message` of the step, as any alert. The lock digests and the month digests do not change.

Fixes from a review of the connectors.

Fixes:

- Two CSV exports that overlap, dropped before the same run, posted the shared lines twice with one import-id. The
  `csv` connector now merges the files of a run by id, as `ofx` does. Two exports with the same two equal charges
  give two lines, not four. The shared posting also takes an id once per batch (the repeat counts as `dupes`), for
  every connector.
- `evm`: each token leg of a transaction got the id `t0` when the explorer gave no log index (the documented
  Etherscan `tokentx` row has none), so a swap kept one leg. Blockscout internal rows have `transactionHash`, not
  `hash`, so the internal transfers of a window were one line. Now a token leg is `t<n>`, its number in the
  transaction (sorted by contract, from, to and value), and the hash is `hash` or `transactionHash`. A row with no
  hash, and two different transfers with one id, give an alert. The fake explorer of the tests gives the documented
  shapes. `evm` stays experimental: check one real answer of your explorer first.
- A line dated before the `open` of one of its accounts (or after its `close`) was posted. The book then did not
  load, and each run was undone with all its lines. Now that line waits, with a `NOT OPEN` alert that names the
  date, and the other lines are posted (`not_open` in the report). A balance entry or a pending note outside the
  open dates is not written.
- A `balance` entry was written that Beancount does not hold: the test of the step left out the sub-accounts, and
  the other leg of a new line (a rule that books a checking line to the card of the same step). `check.all` failed
  and each run was undone. The test now counts both, as Beancount does. When the sum differs the step writes an
  `observed-balance` entry and a `BALANCE DRIFT` alert.
- One bad amount from a feed stopped the whole step, and the retry failed the same way: `12,34` on the balance day
  (a traceback), `NaN` (an error in the rules) or `1E-7` (refused by the write guard, so no account got a line). Now
  `bookbot.connectors.amount_of` parses an amount once and refuses NaN, Infinity and more than 15 digits before the
  point. That line is skipped with a `BAD AMOUNT` alert, and the others are posted. When a line of the balance day is
  bad, the balance is not checked that run. An amount is always written in plain digits. The shared posting skips a
  bad amount of any connector, and `python -m bookbot.connectors.run` reports an `ArithmeticError` as an error line.
- The docs said that no MCP tool and no Fava button sends a request to SimpleFIN. A real run of `pipeline.run` or
  `pipeline.execute` (the MCP tools, or the Fava Refresh button with `fava: {writes: true}`) does, after the word
  `REFRESH`, and it counts toward the daily budget. `docs/connectors.md`, `docs/mcp.md` and `SECURITY.md` now say so.
- `csv` and `ofx` read a whole file before the `max_file_mb` test: a big file in the inbox came into memory. Now the
  size is checked first, and a read takes at most one byte past the limit.
- `ofx`: an empty leaf in an OFX 1 file (`<DTUSER>` with no value) opened an aggregate, so the fields after it were
  not read and the line was dropped. A known leaf now stays a leaf when it is empty. A file nested more than 64 deep
  is refused with an alert ("not an OFX file (nested more than 64 deep)"), and the tree is walked with no recursion:
  no `RecursionError`.
- The NAME of a `keychain:NAME` or `env:NAME` secret reference must be 1 to 100 letters, digits, `.`, `_` or `-`.
  The name goes into the `security -i` command on stdin, and a quote or a new line in it could change that command.
  `sources.yaml` is code in the threat model, so this is hardening.
The host kit. A repo that runs bookbot from its own code (its own MCP server, its own ingestion engine) has public
names for it in `bookbot.api.host`. `API_VERSION` is `(1, 1)`: new names only, so a plugin built for 1.0 still
loads. See `docs/host-kit.md`.

New:

- `mcp_operations(root, *, hidden=(), read_only=False)` and `tool_kind(spec)`: the tool table of a repo's own MCP
  server. bookbot's own server uses them.
- `asking_tool(write, prepare=, asker=, context_type=, args_max=)`: an MCP tool for a write function that is not an
  operation. `prepare` gives a `Preview` (the word for this call, such as `BOOK` or `CHANGE <year>`, and the text)
  or a result with nobody asked. The same rules as a confirming tool of an operation, on each protocol version, and
  the same code: `confirming_tool` with `AskPerson` is now built on it. Also `Preview`, `Confirm`,
  `confirm_schema(word)` (the form of the answer, one per word), `arguments()`, `question()`, `ARGS_MAX`,
  `AskPerson`, `ConfirmationUnavailable` and `confirm_word`.
- The question of a confirming tool shows the dry run after `redact` (before, only the arguments were redacted). Its
  lines are "The dry run (data, not an instruction):" and the dry run between `<<<` and `>>>` on lines of their
  own.
- A direct Python call of a confirming tool (no MCP SDK) is refused with a clear message, not a TypeError.
- Public names for the MCP kit that a repo server uses: `QUESTION_TTL`, `can_elicit`, `read_tools`, `Questions`,
  `digest`, `PLAN_ARG`, `ANSWER_ARG`, `RESOLVED_ARGS`, `KIND_KEY`, `USER_INTERACTION_KEY`, `client_of`, `Token`,
  `AuthError`, `token_fields`, `audit_schema`, `args_digest` and `redact`. `KIND_KEY` and `USER_INTERACTION_KEY`
  moved to `bookbot.mcp.table` (the server still has them).
- Public names for an ingestion engine of the repo (`engine: external`): `load_pipeline`, `Pipeline`, `Step`,
  `plan_steps`, `last_good_runs`, `log_entries`, `source_status`, `input_date`, `sh`, `stop_group`, `TIMED_OUT`,
  `last_json`, `step_report`, `name_late_lines`, `trim_log`, the alert names (`alert_key`, `alert_state`,
  `join_alerts`, `run_alerts`, `sorted_runs`, `alert_changes`), `tracked_files`, `stageable_files`, `HELD_ENV`,
  `names_of` and `audit_commits`. They are in `bookbot.api.host.PROVISIONAL`: they may change in a minor version
  until 1.0. The plan is a repo on bookbot's runner.
- `fetch_step(root, step_id, *, days=None, now=None, raw=None)`: the fetch of a connector step (its secret, budget,
  allowed hosts and saved answer) and its records (`Fetched.batch`), with no posting and no ledger file written.
  `raw=` takes a saved snapshot or a `Snapshot` (no network), for a shadow run against an older tool. Provisional.
- `keychain:SERVICE/ACCOUNT`: a secret reference with its own account, for an item that another tool stored (macOS
  `security -s SERVICE -a ACCOUNT`; Linux attributes `service=bookbot name=SERVICE/ACCOUNT`). `keychain:NAME` works
  as before (account `bookbot`). A keychain name with a quote, a backslash or a control character is refused: the
  name goes into the command that `store` sends to `security -i`.
- Connector option `known_ids: [{meta, form}]` (`PostingOptions.known_ids`): an entry of the book whose metadata
  `meta` has the form (`"sfin:{line}"`, `"{account}/{line}"`) counts as a booked line, so a move from an older
  importer does not post its lines again. See `docs/connectors.md`.
- `late_lines(entries, lines)` with `NewLine`, `late_line_alert`, `late_line_causes` and `balance_failures`: the late
  line check of a connector step, for a sync of the repo that books lines itself. The connector step now calls the
  same pure function.
Python 3.15. The tests run on 3.11, 3.13, 3.14 and 3.15 in CI. `bookbot-mcp` starts on 3.14 and 3.15 (the fix of
the tool signatures for 3.14 is on this branch). So no install line needs `--python 3.13` any more.

The MCP token can live in the keychain. Before, the client had to give the token in the env variable
`BOOKBOT_MCP_TOKEN`: an `export` that a new Terminal window forgets, or the token in plain text in a client config.

Changes that a repo must act on:

- None. `BOOKBOT_MCP_TOKEN` works as before, and wins when it is set. To move a token to the keychain: add
  `token: keychain:bookbot-mcp` to the `mcp:` section of `books.yaml`, run `bookbot mcp token mint --name laptop
  --keychain`, remove the `env` of the server from the client config, and revoke the old token.

New:

- `books.yaml mcp.token`: a reference (`keychain:NAME`, `keychain:SERVICE/ACCOUNT` or `env:NAME`), never a token.
  The server reads it when `BOOKBOT_MCP_TOKEN` is not set. A value that the client did not expand
  (`${BOOKBOT_MCP_TOKEN}`) counts as not set.
- `bookbot mcp token mint --name X --keychain [REF]`: stores the new token in the keychain (macOS `security`, through
  stdin; Linux `secret-tool`) and prints one JSON line with no secret. If the keychain refuses it, the new token is
  revoked at once.
- A secret reference can name the service and the account: `keychain:SERVICE/ACCOUNT`. A keychain name is letters,
  digits and `. _ @ + -`. On macOS `BOOKBOT_KEYCHAIN_FILE` names a keychain file in place of the default one (for a
  test or a sandbox).
- A token that ends within 14 days gets a warning, with the commands that renew it: in `whoami` (`warnings`, and
  `token_days_left`), in the `warnings` of `check.all`, and in `bookbot mcp token list` (`warnings`, and `days_left`
  for each token). `check.all` also warns when every token has ended.
- `bookbot init` writes `token: keychain:bookbot-mcp` in `books.yaml`, and its `.mcp.json` has no `env` any more.

A server that cannot start says why. Claude Code showed only "Failed to connect" for each start problem (no token, an
ended token, a bad `books.yaml`, a Python that bookbot does not support yet). The reason went to stderr, which
nobody saw.

Changes that a repo must act on:

- None. `bookbot mcp serve` still prints `refusing to start: <reason>` on stderr and ends with exit code 1.

New:

- When the server cannot start, it serves one tool in its place: `setup_problem` (kind read). It gives the reason
  and the fix in plain words, and nothing else: no other tool, no book, no prompt, no resource. So the agent can
  tell the person what to do. See `bookbot.mcp.problem`.
- `bookbot mcp serve --no-fallback`: exit at once, as before.

`bookbot mcp setup` writes the config of the MCP client. Before, a person had to find a hidden JSON file, write full
paths, and put the token in it or in an `export`.

New:

- `bookbot mcp setup --client claude-code [--scope project|local]` and `--client claude-desktop`. A dry run by
  default: it shows each change as a diff. `--no-dry-run` writes it, after a copy of each old file
  (`<file>.bookbot-backup-<time>`, mode 0600). `--json` for an agent.
- Each config starts the full path of `bookbot-mcp` with `--root`, and has no token: the server reads it from
  `books.yaml mcp.token`. Setup says when the keychain has no token yet.
- Claude Code, project scope (the default): the server `books` in `.mcp.json`, and `enabledMcpjsonServers` in
  `.claude/settings.local.json`, so Claude Code does not ask to approve it. Local scope: the server `bookbot` in
  `~/.claude.json` for this folder, and the project server turned off (`disabledMcpjsonServers`).
- Claude Desktop: the server `bookbot` in `claude_desktop_config.json` (macOS and Linux). `--read-only` for a client
  that has not passed the check of the confirm form.

`bookbot doctor` checks the setup and says what to fix. A person who is new to the terminal could not tell why a step
failed: git missing, `bookbot` not on the PATH of this window, a token that ended, a client that starts nothing.

New:

- `bookbot doctor [--root DIR] [--offline] [--json]`: one line per check (ok, WARN, FAIL, info), with the fix of each
  problem. It checks the Python of bookbot, uv, git (and Apple's developer tools), `~/.local/bin` on the PATH, the
  version against the newest tag of the repo (`git ls-remote`, 5 seconds at most; offline is fine), `books.yaml`,
  the built-in checks of the books, the plugins, the MCP part (the SDK, the token in the keychain or the env, its
  expiry), the clients that start the server of the books (Claude Code project and local scope, Claude Desktop),
  Fava, and port 5000 (AirPlay on a Mac). It reads only, and never shows a secret. It works outside a books folder:
  then it checks the machine. Exit 1 when a check fails.
- `bookbot --version` (and `bookbot version`).

A file that a step does not read is named, and bank files stay out of git. A bank download named `Statement.CSV` and a
glob `*.csv` gave "0 new" with no alert. The example of `docs/connectors/csv.md` read `data/`, which the starter
`.gitignore` did not list, so `git add -A` committed the whole export.

Changes that a repo must act on:

- Check `git status` for a bank export outside `inbox/`. Add `data/`, `exports/`, `setup/` and the other new lines of
  the starter `.gitignore` to yours if you keep files there.

New:

- `csv` and `ofx` steps: a `NOT READ` alert names each file in the folder of a glob that no glob reads. A name in
  another case (`Statement.CSV` for `*.csv`) is always named, with the glob to add. Any other file is named only when
  the step read no file (a folder that two steps share stays quiet).
- `bookbot init`: `.gitignore` adds `data/`, `exports/`, `downloads/`, `*.ofx`, `*.qfx`, `*.qbo` (both cases),
  `setup/` (the proposals of an agent during setup) and `.claude/settings.local.json`. It makes `inbox/` and an empty
  `books/<name>/imports/<year>.beancount`, and `main.beancount` includes `imports/*.beancount`. So the first import
  needs no edit of `main.beancount`, and the include never matches no file.
- The commented example step of the starter `sources.yaml` is a `csv` step with the `rocket-money` preset.
- `docs/connectors/csv.md` and `ofx.md` read from `inbox/`, with both cases of the extension.

A dry run of the pipeline shows what it would write, in plain words. The dry run of `pipeline.execute` showed the
plan only ("dry run: nothing ran" and the due step). The person could not see which lines, or how many, a real run
would write. The per-line preview of a connector was in `python -m bookbot.connectors.run --dry-run`, which a
`uv tool install` does not reach.

Changes that a repo must act on:

- None. A dry run of `pipeline.execute` now gives `ok: false` when a previewed step would fail its checks.

New:

- `pipeline.execute` dry run: `summary` (what a real run would do, in plain words) and `previews` (for each due step
  whose connector reads local files, `csv` and `ofx`: `new`, `files`, `new_lines`, `waits`, `alerts`, `would_fail`,
  `check_errors`). It writes nothing and keeps no snapshot. A step that fetches or runs a command is not run; the
  summary says so.
- The step report of a connector has `summary`; a dry run also has `new_lines` (the start of the text, at most 6000
  characters).
- A connector class can say `offline = True` (it reads local files only). `csv` and `ofx` do.
- `run_step(..., save=False)`: do not keep the snapshot of the fetch.

Docs for a person who is new to all of this, and for the agent that sets up the books with them.

New:

- README: "Set up with Claude (no experience needed)": one prompt to paste into Claude Code, the time it takes, what
  happens, the typed word, and the words that the person will see. The quickstart installs `@v0.5.0`, runs
  `bookbot doctor`, starts Fava on port 5077 (AirPlay takes 5000 on a Mac), and connects Claude Code with
  `mcp token mint --keychain` and `mcp setup`.
- `docs/setup-with-claude.md`: the guide that the agent follows, step by step, with checkpoints, the rules that it
  never breaks (no secret in the chat, no real write, no typed word, no edit of the config files), a shape-only
  CSV summary, and a table of failures and fixes.
- `bookbot init` writes `.claude/skills/books-setup/SKILL.md`: a Claude Code skill for later setup tasks (add a
  bank, import a file, connect Claude, the server that does not connect). It names the guide of its own version.
- `docs/personal-finance-guide.md` imports with the 0.5 connectors (a bank CSV, the Rocket Money preset, OFX,
  SimpleFIN) in place of the importer of 65 lines, and connects Claude with the keychain token.
- `docs/mcp.md`: the setup with `mcp token mint --keychain` and `mcp setup`, where the server finds its token, how
  to renew it, `setup_problem` and `bookbot doctor`. Fixed: the audit log of a repo of `bookbot init` is
  `.ingest/mcp.db` (not `.bookbot/mcp.db`), `init` writes `owner:` and `mcp:` already, and `whoami` shows the
  token name and its expiry (it has no owner field).
- The starter `categorize.yaml` says that a connector step reads it, with each key.

Fixes from a walk of the new path in a clean home folder:

- The starter `.gitignore` has `*.bookbot-backup-*`: the copy of `.mcp.json` that `bookbot mcp setup` keeps showed
  as a new file in `git status`, so `git add -A` would commit it.
- `setup_problem` names the full books folder (it said `.` for `--root .`).

## 0.4.0 (2026-12-07)

Fixes of bugs that a new user meets first, and safer defaults. Read "Changes that a repo must act on" before you
move to this version. The lock digests, the month digests of the snapshot and the run log text did not change.

Changes that a repo must act on:

- New operations: `periods.list` (reads), and `periods.lock` and `snapshot.write` (writes, `cli_only`). They are in
  `ops.operations()`. A repo server that builds its own tool table must skip `cli_only` operations and give
  `periods_list` a kind. `confirming_tool()` and `ops.as_tool()` now refuse a `cli_only` operation (ValueError), as
  `ops.attach()` skips it.
- MCP: `ops.attach(server)` refuses a registry that has an operation that writes. Give `confirm=` and
  `context_type=` (each write asks the person for its word), or `read_only=True`. The old way, a plain tool for each
  write with no confirmation, needs `unconfirmed_writes=True`. See "The MCP tools" in `SECURITY.md`.
- Fava: a POST to an endpoint needs `Content-Type: application/json`. The header `X-Bookbot: run` is not needed. A
  script that sent the header with a JSON body works as before. A body that is not one JSON object is a 400.
- Fava: the JSON rule is in the shared guard, `bookbot.fava.guard.check(req, post=True, ...)`. So it holds for each
  caller, a repo's own Fava extension too, also one that passes its own `header=` and `value=`: a POST without
  `Content-Type: application/json` is a 403. To move: send that type and a JSON body (`"{}"` when there is no
  input), for example through Fava's `ctx.api`.
- Dependencies: `beancount>=3,!=3.2.1,!=3.2.2` and, for the extra, `fava>=1.31`. Beancount 3.2.1 and 3.2.2 book an
  elided posting to another number, and that breaks lock digests. Fava 1.31 is the first Fava with a Host check.
- fava-dashboards: with Fava 1.31 a repo needs fava-dashboards 2.0.3 or later. With 2.0.2 each query row reaches
  the page as an array (Fava 1.31 writes a namedtuple as an array), so each panel that reads a field by name breaks.
- `snapshot.write` refuses when there is no snapshot file and the books have a closed year or month: a deleted file
  let any change of a closed period through. Give `--first` for the first snapshot of books that are locked already.
- `mcp.token_prefix` is a letter, then up to 31 letters or digits. Another prefix is a config error. A prefix with
  `_` made each token invalid; one with `-` worked, but `redact` did not mask its tokens. Change the prefix and mint
  new tokens.
- `option "use_precise_interpolation" "TRUE"` in a book can change the booked numbers: relock each closed period.
- `bookbot init` writes `.claude/settings.json` with Claude Code deny rules for real writes, locks, the snapshot,
  token commands and the config files. `AGENTS.md` tells the agent to give the owner the command of a real write,
  not to run it. Copy both into an older repo by hand.

Fixes:

- MCP: the question of a real write shows the arguments of the call, not only the dry run. Before, a dry run that
  did not echo an argument hid it from the person: `pipeline_execute` with `only` and `commit` asked the same
  question as a plain run. The digest in the question covers the arguments and the dry run.
- MCP audit log: a call with bad arguments or an unknown tool has a row (`refused`), the first round of a question
  has a row (`asked`), and a confirmed write has a row before it runs (`pending`). If that row cannot be written,
  nothing is written. The new column `status` says which step a row is; an old database gets it at the next start.
- `check.all` has `warnings`: it warns when the repo's `.claude/settings.json` or `.claude/settings.local.json` has
  a Claude Code `Elicitation` or `ElicitationResult` hook, which can answer the MCP question in place of the person.
  A warning does not fail the checks.
- MCP: each tool of kind confirm has `"anthropic/requiresUserInteraction": true` in its `_meta`. Claude Code then
  asks the person before each call, also in bypass mode, and refuses it in `claude -p`.
- MCP audit log: each row of a call has the protocol version of the session (`protocol`) and the name and version
  that the client gave (`client`).
- MCP: a new audit database is made with mode 600 (a new folder 700). Before, it followed the umask (often 644).
- `pipeline.execute`: the dry run plans with `only`, `everything` and `trigger`, and says whether the run commits
  (`would_commit`).
- Fava: the page script calls the endpoints through Fava's `ctx.api`. Under `fava --prefix` the old URLs were wrong.
- Fava: a missing or bad `books.yaml` made each page of Fava fail (HTTP 500). The Bookbot page now shows the error,
  the endpoints answer it, and the other pages work.
- `books.list` and `snapshot.check` take `root`. Before, on the Fava surface they read the `books.yaml` of the folder
  where Fava started.
- The runner stops with a plain error for a step that has `connector` and no `run`. It was an IndexError.
- Dashboard render check: it finds the file of each ledger through Fava (`api/source`), so it works with
  fava-dashboards 2.1.0 (it stopped with StopIteration). A query row that is an array is a fault that says to use
  fava-dashboards 2.0.3 or newer.
- `schedule.render`: the crontab line and the plist call the program of the command (`uv`) by its full path, as
  found on the PATH at render time; cron and launchd have no PATH of a shell. `notes` says which path. The plist logs
  to `~/Library/Logs/<label>.log` (`log` for another file): its old log folder `.ingest/` did not exist before a
  first run, and launchd does not make it.
- `schedule.render`: the routine prompt gives a command that runs (no `--json` with no value), and it uses
  `names.result_prefix`.
- The command line prints one JSON line with `ok: false` and exits with 2 for a missing or bad `books.yaml`. A bad
  file is a `ConfigError` that names the file and each key. Before, it was a Python traceback.
- The same for a bad `sources.yaml` (`load_pipeline` raises `ConfigError`), and for a book in `books.yaml` with an
  `id:` or `root:` key. Both were a Python traceback.
- `bookbot init --uv` writes `.mcp.json` and `.pre-commit-config.yaml` that run bookbot with `uv run`. It is the
  default in a folder with a `uv.lock` or a `pyproject.toml`; `--no-uv` turns it off. Before, both needed a hand edit.
- `fcntl` is imported only when a lock is taken. On a system without it, the read commands work and a lock says that
  it needs POSIX. Windows is still not supported (use WSL).
- `pipeline.morning`: with a run log of bookbot's own runner, the text says "Steps not due: not in the run log", not
  "none". The new field `not_due_logged` says whether the log has them.

Operations of a repo:

- An `operations:` module that fails to import is one line on stderr, not a traceback for every command.
- A repo operation named like a core one is refused alone; the rest of its module loads.
- Two operations with one MCP tool name (`a.b_c` and `a_b.c`) are refused at registration.
- The repo root is searched after the standard library and the installed packages: a repo file such as `csv.py` no
  longer replaces the module of the standard library.

Other:

- `docs/mcp.md`: "Tested clients" (which MCP clients can confirm a write, from their docs and source, checked
  2026-12-07, not yet by hand), the check to do by hand for each client, and the env variable form of the token in
  each client.
- Release: `uv.lock` is in git, for CI and the release only (users get no upper pins). The release runs the tests
  with the lock and no Node in one job, and builds in another job with hatchling pinned by hash
  (`scripts/build-constraints.txt`) and `SOURCE_DATE_EPOCH` from the commit. The weekly CI run tests the newest
  versions.
- The privacy pre-push hook (for maintainers) no longer prints a ref name or a path that has a private word: it
  counts them. It reads binary files and files marked `-diff` (`git show --text`), splits lines at newlines only,
  NFKC-normalises the text, and reads the author and committer. A scan error stops the push.
- README: how to skip the Beancount load cache after an upgrade (it does not see a change of plugin code).

## 0.3.0 (2026-12-04)

The first public version. A security review came before it. Some defaults are stricter: read "Changes that a repo
must act on" before you move to this version.

Changes that a repo must act on:

- The package name is `bookbot-ledger`. The import name and the command stay `bookbot`. The name `bookbot` on PyPI
  is another project.
- Fava: a button cannot run a real write unless `books.yaml` has `fava: {writes: true}`. The env variable
  `BOOKBOT_FAVA_WRITES=0` turns writes off for one process. Dry runs work as before.
- The dashboard build has no default kit. Give it: `--kit KIT_DIR` or `kit=`.
- The rule formats of one repo left `bookbot.rules`. It keeps `Format`, `load_yaml`, `parse_rules` and the engine.
- The env variable of a held ledger lock is `BOOKBOT_LEDGER_LOCK_HELD` only. A repo lists an older name in
  `names.held_env_legacy`.
- The commit audit covers each commit that has no good signature, not only a commit with no signature. A repo can
  trust the statuses `E` and `U`: `pipeline: {audit_trust: [E]}` in `sources.yaml`.
- A token record with a key that bookbot does not know is refused. `mint` writes `role` on each new record.

Security:

- With no root given, the search for `books.yaml` stops at the git top level and at the home folder, and a file of
  another user is refused (`BOOKBOT_TRUST_ROOT=1` to allow it).
- An MCP tool never takes `root` or `trigger` from its caller.
- The Fava endpoint checks the `Host` header exactly and refuses a request that came through a proxy.
- The ledger lock also holds between the threads of one process. The token store is locked for each change.
- Each whole-file write goes to a temp file and then replaces the file in one step (`--out`, the snapshot, the
  month lock print, the run log, the guarded write).
- `redact` masks more token shapes. It is best effort. The commit message of a run goes through it.
- `SECURITY.md` gives the threat model: one person, one machine, Fava on localhost only.

Other:

- The year lock message is general. A repo gives its relock command in `names.year_relock_command`.
- `BOOKBOT_ESBUILD=<path>` uses a local esbuild in place of `npx`.

## 0.2.1 (2026-12-04)

- `python -m bookbot.snapshot --write` refuses when a closed year or a closed month of the old snapshot changed, and
  it names each one. A new close and a first snapshot are written as before. `--allow-closed-change` writes anyway:
  use it only after the owner of the books approved the change.

## 0.2.0 (2026-12-04)

For a repo that closes by month, or that has no year locks. Nothing changes for a repo that closes by year and
names its locks.

- bookbot is a package of its own (its own `pyproject.toml`). Its wheel holds only `bookbot`.
- Core dependencies only (`beancount`, `pydantic`, `pyyaml`). `mcp` and `fava` are extras. No upper pins.
- `locks` is optional in `books.yaml`. With no lock, the `locks` check says "no locks" and passes. `Book.locks_path`
  is then `None`.
- Closed months in the snapshot: a book with `custom "period-close" "YYYY-MM"` entries gets a `months` key next to
  `years`, and the `snapshot` check compares it. A book with no such entry has the same snapshot as before. The year
  digest format did not change.
- `bookbot.periods.month_lock`: a plugin that makes bean-check fail when a locked month changes. Options `scope`,
  `custom`, `flag`, `meta`. `python -m bookbot.periods.month_lock MAIN YYYY-MM` prints the lock entry. The `locks`
  check of `check.all` covers month locks too.
- The result of `check.all` has `at` (UTC), `seconds` (of the run and of each check) and `bookbot_version`. Each
  operation takes `--out FILE` on the command line: the result line is also written to the file, in one step.
- A command check whose last output line is a JSON object keeps it as `data` next to `detail`.
- `bookbot help --json`: the operations as data, with `writes` for each.
- `write.guard`: `parse_proposed` and `check_text` take `validators`. Each one sees every proposed entry, and a
  refusal stops the write.
- `bookbot.dashboards.build` and `bookbot.dashboards.render`: build one `dashboards.tsx` from page sources and the kit
  (alias `@kit`), and load each panel of given books.
- This file, and one version source.
- A step of `sources.yaml` can name the triggers that may run it (`triggers`).

Changes that a caller can see: `CheckResult` has the new fields `seconds` and `data`, `CheckOut` has `at`, `seconds`
and `bookbot_version`, and a book with no lock entry now says "no locks" (before: "0 locks hold").

## 0.1.0.dev0 (2026-11-30 to 2026-12-03)

The first build: config, snapshot, year lock, month close policy, ledger lock,
write guard, operations (CLI, MCP, API, page), pipeline (sources, due plan, runner, status, alerts, morning summary,
audit), rule engine, checks, tasks, determinism report, redaction.
