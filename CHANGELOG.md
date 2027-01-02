# Changes of bookbot

One part for each version, the newest first. The version is `__version__` in `bookbot/__init__.py`. Change it only in
a commit that changes bookbot, and add a part here in the same commit.

## 0.8.1 (2027-01-02)

0.8.1 improves the Fava UI in narrow and near-square side panes (`<=1100px`, such as tiled terminal/agent workspaces)
while leaving wide desktop layouts unchanged. `API_VERSION = (1, 0)` and all ledger, lock, snapshot, and import-id
digests are unchanged.

- **Collapsible Fava sidebar drawer at `<=1100px` (on by default).** `BookbotOps.js` activates Fava 1.31's built-in
  `☰` drawer across every Fava page at `<=1100px`, keeps the header and all three filter inputs on a single row down
  to `700px`, aligns `.bb-footer` flush left (`--aside-width: 0px`), and auto-closes the drawer on sidebar navigation
  or `Escape` with focus restoration.
- **Opt-out in `books.yaml`.** `FavaConfig` (`fava.compact_sidebar`, default `true`) lets a repo disable the drawer
  override; `GET ui_config` exposes the setting behind `guard.check`.
- **Two-column dashboard panels from `986px` up.** `BookbotOps.js` and `starter/dashboards/src/kit/theme.tsx` lower
  the `fava-dashboards` card wrapper minimum width from `400px` to `340px` at `>=986px` so 60/40 and 50/50 rows stay
  side-by-side in `~1000px` panes and stack cleanly below `986px`.

## 0.8.0 (2027-01-01)

0.8.0 brings faster dashboards with a `@bookbot-kit` build split, live CSS-variable dark mode, high-precision unit
formatting, unified pipeline runner parity, a central fail-closed TLS transport, EVM connector hardening, and an
optional cloud hosting kit with Cloudflare Access JWT RBAC, a multi-book web gateway, Streamable HTTP MCP, and
single-writer lease and signed bundle replication. `API_VERSION = (1, 0)` did not change, zero new mandatory runtime
dependencies were added (`[cloud]` is an optional lazy-imported extra), and all existing year-lock, month-lock,
snapshot, and import-id digests are byte-for-byte identical.

### Changes that a repo must act on

- **`books.yaml` rejects unknown top-level keys with `ConfigError`.** Previously unknown top-level keys were ignored
  silently. Remove typos or unused top-level keys before upgrading.
- **New MCP write tool `pipeline_record` (operation `pipeline.record`, confirm word `RECORD`).** A host whose MCP
  server maintains a hand-written `TOOL_KINDS` table must add `pipeline_record: confirm` (or derive it from
  `mcp_operations()`).
- **`evm` connector `token.min` and `native_min` apply symmetrically to outbound and inbound transfers.** Spoofed
  outbound dust (`from == address`) is now filtered alongside inbound dust.

### UI performance, `@bookbot-kit`, dark mode & precision

- **Overview avoids a full-ledger scan.** `waitingCount(ledger)` reads `/_bookbot/waiting?limit=1` `total` (or runs a
  targeted BQL query) instead of scanning every historical posting.
- **Faster household reloads and fewer lock conflicts.** `Household._loaded` is keyed by `(file_stamps, self.writes)`
  so own commits inside `Household.commit()` do not self-invalidate across concurrent `/_bookbot/*` GETs within
  `FRESH_NS = 2s`. `HouseholdApp.slug()` caches `ledger.changed()` polling for 500ms while `seen[0] == house.writes`.
- **`GET /_bookbot/bootstrap`** returns `{session, prefs, categories, banks, history}` in one round trip (existing
  endpoints remain intact). `/_bookbot/waiting` raises its maximum `limit` from `50` to `500`. `<datalist id="bb-stores">`
  in Transactions is memoized.
- **`bookbot.dashboards.build` split and build options.** `--kit` defaults to the packaged starter kit directory when
  omitted, and `@bookbot-kit` always aliases it automatically. Optional `--minify` / `minify=True` and
  `--pretransform-jsx` / `pretransform_jsx=True` (`--jsx=transform --jsx-factory=React.createElement
  --jsx-fragment=React.Fragment`) preserve `CUSTOM_DASHBOARDS_JSON` and deterministic `{stamp}` `body_hash`.
- **Live CSS-variable dark mode and calm charts.** `.bb-*` theme colors use CSS custom properties (`--bb-*`) responding
  live to `@media (prefers-color-scheme: dark)` and Fava `[data-theme="dark"]` / `color-scheme: dark` without a page
  reload. `monthChart()` sets `animation: false`.
- **High-precision formatters and numbers.** `@bookbot-kit/format` adds `units(commodity, value, maxDecimals?)`
  (adaptive up to 8–18 decimals without `0.00` truncation) and `compactMoney(ccy, value)` (such as `$245.9M`).
  `bookbot/edit/core.py:NUMBER` widens its fractional limit from 10 to 28 digits. `Household._home()` uses
  `operating_currency[0]` when multiple operating currencies are declared.

### Period locks & v0.7.0 polish

- **`bookbot.periods.month_lock` adds `lock_opens=false`.** The default stays `true`, keeping all existing month-lock
  digests byte-for-byte identical. With `lock_opens=false`, `Open` and `Close` directives are excluded from hashing.
- **`periods.lock` scopes its waiting-line refusal.** When `year_lock` configures `scope=<regex>`, the `is_waiting`
  refusal applies only to transactions matching that regex.
- **`schedule.render` adds `windows_task`**, a standalone headless daily Windows Task Scheduler XML definition running
  `bookbot pipeline.execute --no-dry-run --commit --scheduled`.
- **`simplefin.fetch`** (CLI-only) fetches and saves a raw snapshot (mode `0600`) and returns a dry-run summary without
  booking, respecting the daily request budget.
- **`bookbot doctor`** warns when `bookbot` on `PATH` points to an older version than `~/.bookbot/current.json`.

### Pipeline runner parity, central TLS transport & EVM hardening

- **Pipeline runner parity (`sources.yaml` `pipeline:`).** Optional `log_dir` writes
  `YYYYMMDD-HHMMSS-<trigger>.beancount` per run (pruned to `keep_runs`, touching `pipeline.log` mtime so Fava reloads
  includes), alongside optional `log_copies`, `commit_failed_log` (default `false`), `preflight_grace_days` (default
  `0`), `pre_pull` (default `false`), and `derived_files`. Defaults preserve exact v0.7.0 behavior.
- **`sync_main(root, derived_files=...)`** runs conflict-free `git pull --rebase --autostash -c merge.renames=false
  -X find-renames=100%` with automatic resolution of configured `derived_files`.
- **`pipeline.record`** (MCP `pipeline_record`, confirm word `RECORD`) records completion of external / `fed_by` steps
  in the pipeline run log.
- **Central TLS and HTTP transport (`bookbot.net`).** Honors `BOOKBOT_CA_BUNDLE` and `SSL_CERT_FILE` (failing closed if
  the configured path is missing, unreadable, empty, or invalid PEM) and attaches `User-Agent: bookbot/<version>`. Wired
  through `simplefin`, `evm`, `prices`, `update`, and Cloudflare Access JWKS fetches.
- **Connector guard and metadata (`bookbot/connectors/post.py`).** Optional `validators` are forwarded to
  `parse_proposed(..., validators=...)` in `_guard()`, and `PostingOptions.extra_meta: list[str]` renders declared
  `ImportedTxn.extra` keys onto Beancount entries safely (sanitized).
- **EVM connector hardening.** Scrubs API keys and query-string URLs from raised errors and alerts; enforces `token.min`
  and `native_min` symmetrically on inbound and outbound transfers; adds optional `4+4` hex address-poisoning lookalike
  detection (`detect_poisoning: true`, `known_addresses`, `ADDRESS POISONING` alerts, and `poisoning` count).

### Cloud hosting kit, multi-book gateway, HTTP MCP & storage

- **`hosting:` configuration and container mode.** Optional `hosting:` section in `books.yaml` (`mode: local |
  cloudflare-access`, `public_ui_origin`, `public_mcp_origin`, `bind_host`, `access`, `users_file`). `mode: local`
  keeps existing behavior unchanged. When `BOOKBOT_HOSTED=1`, explicit `--root` allows non-matching container UIDs and
  `bookbot.update` endpoints are disabled.
- **Secret file references and Linux env fallback.** `bookbot/connectors/secrets.py` adds `file:/path/to/secret` and,
  when `BOOKBOT_HOSTED=1` or Linux `secret-tool` is absent, falls back deterministically for `keychain:` references to
  `BOOKBOT_SECRET_<UPPER_SLUG>`, `BOOKBOT_SECRET_<ACCOUNT>`, or `<ACCOUNT>`.
- **Cloudflare Access JWT verifier and multi-user RBAC.** Optional extra `bookbot-ledger[cloud]` (`pyjwt[crypto]>=2.9`,
  lazy-imported in `bookbot/auth/access.py`) verifies `Cf-Access-Jwt-Assertion` RS256/ES256 against Cloudflare Access
  JWKS (via `bookbot.net`), validates `iss`, `aud` (refusing startup if `ui_aud == mcp_aud`), `exp`, and `iat`, and maps
  `email` or service-token `common_name` against `users.yaml` (`roles`: `viewer`, `bookkeeper`, `cfo`, `owner`,
  `automation`; `entities`: list of book IDs).
- **Multi-book web gateway and mobile inbox drop (`bookbot serve`).** `BookbotWebApp` mounts all books from `books.yaml`
  via `create_app(..., read_only=True, poll_watcher=True)` with Fava 1.31 XSS escaping, attachment sandboxing, and
  `clean_path` normalization. In `cloudflare-access` mode it verifies the Access JWT on every request, enforces
  `user.allows_book()`, blocks interactive `/<book>/query/` routes for `viewer` roles, issues `__Host-bookbot_session`
  (`Secure; HttpOnly; SameSite=Lax`), and adds `POST /_bookbot/inbox/upload` (authenticated `bookkeeper`/`owner` upload
  of magic-byte-verified PDF, ZIP, CSV, OFX, QIF, PNG, and JPEG up to 25 MB into `<state_dir>/inbox/<yyyy-mm>/`, mode
  `0600`, with SHA-256 deduplication).
- **Hosted Streamable HTTP MCP (`bookbot mcp serve --http`).** Supports `--host`, `--port`, and `--path`, a persisted
  32-byte `RequestStateSecurity` key (`BOOKBOT_MCP_STATE_KEY` or `<state_dir>/mcp_state.key`, mode `0600`),
  SQLite-backed token revocations (`mcp_revocations` in `audit_db`, and `bookbot mcp token revoke ID --db`), role and
  entity scoping per tool, and Access JWT plus bearer-token authentication.
- **Single-writer lease and signed bundle replication.** `bookbot lease status|take|release` and
  `bookbot bundle publish|fetch` use a pluggable `file://` and lazy-`boto3` `s3://` object store with HMAC-SHA256 signed
  `lease.json` (`holder`, monotonic `generation`, CAS) and HMAC-SHA256 signed `tar.gz` bundles of `.beancount` (with
  `document` directives and `option "documents"` stripped) plus `dashboards.tsx`, verified by SHA-256 manifest and
  temp-dir `bean-check` before atomic `os.replace`.

## 0.7.0 (2026-12-29)

0.7.0 lets a household do its everyday bookkeeping in the browser: see where the money went, open any transaction,
sort, rename or split it, and take the change back, while Fava itself stays read-only and no dependency is new. The
lock digests, the month digests of the snapshot, the import-ids, the `REFRESH RESULT:` line and the run log text did
NOT change: a file that 0.6.1 imported adds no line.

### Changes that a repo must act on

- **The starter pages are other ones now.** Overview, Money flow, Transactions, To sort, Accounts, More charts, Data &
  Connections, Settings. To sort was Review, and Accounts was Cash and cards. Net worth, Spending and Income and
  expenses are parts of More charts. The old addresses lead to the new places. `bookbot fava --household` (or
  `bookbot open`) replaces a `dashboards.tsx` of 0.5.0, 0.6.0 or 0.6.1 that nobody edited, in one commit, with your
  custom pages. It leaves a file that you edited: docs/dashboards.md says how to refresh it.
- **A new custom page may not be called "Money flow", "Transactions", "To sort", "Accounts", "More charts", "Data &
  Connections" or "Settings".** One that you have already still works, with " (custom)" after its name.
- **A book of an older bookbot lacks the first page and the sidebar links of Fava.** `bookbot doctor` gives the lines
  to add to the main file of a household book.
- **`bookbot fava --read-only` serves another program in front of Fava.** It answers GET only, and not for the editor,
  the import page, the importers or the text of the source files.
- **`plan` and `cash` are namespaces of bookbot now.** A plugin of either name does not load.
- **New confirm words, `APPLY`, `CASH` and `CONNECT`, for the new write tools `plan_apply`, `cash_add` and
  `simplefin_connect`.** A host whose MCP server keeps a hand-written `TOOL_KINDS` table adds them as `confirm`. On the
  command line these three need `--confirm` and their word too, together with `--no-dry-run`.
- **`bookbot shortcut` writes one launcher, "My Books", which runs `bookbot open`.** `--claude` adds the one for Claude
  Code. `--replace` also removes the older launchers of bookbot, and no other file.
- **Render your schedule again** (`schedule.render`) when you use the morning check of the pages: its commands say
  `--scheduled` now, so a scheduled refresh does nothing on a day that had its morning check.

### The pages in the browser

- `bookbot open` opens your books in the browser, and starts them in the background when they do not run.
  `bookbot fava --household` is the same server in a terminal, and `--strict-port` makes a port that is taken an error.
- **Overview** says what came in, what went out, what is left and what waits. **Money flow** shows a month or a year
  as one picture, and as a list with the same numbers to the cent. **Transactions** has a search and filters that a
  bookmark keeps. A press on a card, a bar or a row opens the transactions behind it.
- The dialog of a transaction shows what the bank wrote, and changes the name, the category or the parts of a split
  bill. It suggests the category that you gave the store before, and says why. It can make a rule for the store, for
  any card or for one. A preview in plain sentences comes before each save, and Undo after it.
- **To sort** has every line that waits, by store, the largest group first. A whole store or one line gets a category, a
  split, "Payment to my card" or "Between my own accounts", or waits on. "Accept these suggestions" fills in the stores
  that bookbot knows well. You look all of it over and save up to 200 lines in one commit, and one Undo takes it back.
  A line that somebody sorted in the meantime is never written over, and your other choices stay.
- **+ Add cash**, on every page, books cash that you spent. It shows an entry that looks the same, and says when the
  money of a withdrawal would count twice. A withdrawal at the bank asks one question: in my wallet, spent on one thing,
  or I don't remember.
- **Accounts** has your bank accounts, cash and cards with your names and in your order. "Fix" sets the wallet to the
  cash that you counted. A net worth shows only when each account with an entry has a starting balance, here and on More
  charts. Until then the pages ask for the starting balances, and work them out from what your bank shows today and
  what is in your wallet.
- Each page begins with a strip: when your banks were checked, and your last change with Undo or "Put it back". For a
  change that was not made on the pages, such as an import, it first shows what goes back.
- **Data & Connections** has each bank and file that feeds your books: the last good check, the newest line, missing
  months, the checks of today that are used, and each problem with the one thing to do. "Check now" shows what would
  come in, and "Confirm" adds it. SimpleFIN is asked one time for both. When one bank fails, the others still come in.
- **Connect a bank with SimpleFIN in the browser**: the token, the accounts, their names and their starting balances, in
  one save. The token is needed once, also when a later step fails.
- **Add a bank file** (CSV, OFX, QFX, QBO, QIF) by dropping it on the page. For a new bank or card, say what kind of
  account it is: bookbot shows all of it first, and then saves the account, its name and the bank in one commit, or
  nothing. A PDF and an Excel file are refused, with what to download in their place.
- **Automatic checks**, off by default: once a day in the morning, or when the computer wakes. They only add new lines
  and sort them with your rules, never change a line that is there, and never try again after a failure.
- **Settings**: names, groups and order, recent changes with Undo, "Is everything OK?", and whether there is a new
  version of bookbot.
- `dashboard-prefs.yaml` holds the names, groups and colors of the pages, the first page, and whether taxes count as
  spending: one setting for every page, and each total says which way it counts. `init --household` writes one.
- The simple view hides the accounting menu of Fava. "Show accounting menu (experts)" on Overview brings it back.
- Text has at least 15px, what you press at least 44px, and the colors meet WCAG 2.2 AA in the light and the dark
  mode. All of it works with the keyboard alone, and on a phone and at 200% zoom nothing scrolls sideways but a wide
  table or chart in its own box. A real browser checks this for each page and each dialog (see "For contributors").
- On a phone each row of a table is a name with its details below it and the amount beside it, the names of a chart go
  on as many lines as they need, and Money flow shows where the money went in a picture that fits. The buttons of a
  dialog stay at its foot, however long the form is.
- When a save fails, **Save** can be pressed again: the dialog keeps what you chose.
- `http://127.0.0.1:5077/_bookbot/help` opens also when the pages, the settings or the books are broken. It undoes the
  last change and puts the standard pages back.

### Commands and tools

- `plan.apply` (MCP `plan_apply`, word APPLY) makes many changes in one write and one commit: new categories, edits,
  splits, cash and rules. All of them or none. It has no `commit`: a real run always commits. Each edit says in `was`
  the date and the amount that you saw. At most 200 rows, and 15 on MCP. An edit can say what became of the cash of a
  withdrawal (`settle`), and that the line still waited when you saw it (`waiting`): then a line that somebody sorted
  since is refused. `categories` can also open a transfer account (`Assets:Transfers:...`).
- `tx.add` takes a starting balance of 0: one bank, card or cash account against an Equity account.
- `cash.add` (MCP `cash_add`, word CASH) books cash that you spent, says what became of a withdrawal, and sets the
  wallet to the cash that you counted. It warns when the same money would count twice.
- `review.list` and `tx.find` give the `import_id` and what the bank wrote (`bank_payee`), and `review.list` has pages
  (`offset`). `review.decide` and `tx.edit` take an `import_id`, and `was`. A new name keeps the text of the bank, and
  a rule from a line that you renamed matches that text.
- `rules.add` takes `accounts`, so a store can have one rule for each card. `changes.undo` takes `expect`, the commit
  that you mean, and an undo of an undo is called "Put it back".
- `simplefin.connect` (MCP `simplefin_connect`, word CONNECT) puts the accounts of a SimpleFIN connection in the books,
  from the last saved answer. The mappings name an account of the bank by a digest of its id.
- `bookbot update` installs a newer release beside this one, checks your books with it, switches, and goes back when it
  does not open them. A dry run by default, and only a release of the public repository.
- `bookbot shortcut --sign-in` opens your books in the background when you sign in to Windows or macOS, with no window.
  `schedule.render --format windows` (or `macos`) prints the definition.
- `scripts/windows/setup-bookbot.cmd` prepares a new Windows computer: Git, uv, bookbot and the demo.
- `--json-file PATH` and `--json -` give the input of an operation, as UTF-8. On a terminal, an operation without
  `--json` prints plain sentences.

### Windows

- **Native Windows stays provisional.** CI on Windows runs the household commands, the server of the pages over HTTP,
  the task at sign-in, and an update and the way back. Nobody has signed any of it off on a physical Windows PC yet.
- `scripts/windows/setup-bookbot.cmd` does not run in CI.
- No page installs an update in this release, on any system: that waits for the check on a physical Windows PC. The
  page Settings says when a new version is ready and shows the steps, and `bookbot update` installs it.

### Fixed

- SimpleFIN: a request names bookbot (`User-Agent`), so fewer sites block it. When a site blocks it, the message says
  so, and that the token is probably still good. Before, every refusal read as a stolen token.
- The number of waiting lines was never more than 50. `mapping.set` refused a valid list of accounts to ignore when it
  was not sorted.
- Two saved answers of SimpleFIN of the same second were read in the wrong order.
- With no Git, bookbot says that Git is missing, and how to get it, not that the folder is no git repo. On Windows it
  also finds Git where its installer puts it, and a background run opens no console window.
- A household server that was killed in the middle of a save (a power cut) left a changed file with no commit, and then
  every later save was refused. The next start takes that file back, as it did for a refresh already.
- A stop at the moment when bookbot gives a file back to an editor that saved it too could lose the text of the editor.
- After a power cut in the middle of "Add a bank file", the copy of the file stayed in `inbox/` until the second start.
- A status file of the refresh that cannot be read made the page Data & Connections and the strip fail.

### Security

- The journal and the account pages of Fava write names and notes as they are. So a store whose name is HTML could run
  a script on the page, and on the household server that script could press Save. The household and the read-only server
  escape each text there now, and a page of Fava runs only the script files of the server. Plain `bookbot fava` shows
  Fava as it is: use `bookbot open`, or `bookbot fava --read-only`, for books with lines of a bank.
- The household pages: only 127.0.0.1, the exact address, a session of this server, a value that another site cannot
  read, a fixed list of actions, and a save of exactly what the preview showed. No page reaches a lock, a snapshot, a
  task, a plugin or `books.yaml`. SECURITY.md says what this protects, and what it does not.
- The setup token and the access of SimpleFIN are in no file of the books, no log, no commit and no answer of the pages.
  No text of a bank becomes a key, a path or an option. An update from the browser is closed: the page shows the steps.
- No name of a store, a category, an account or a bank is ever markup or a style in the pages. The server reads
  `sources.yaml`, the rules, the mappings and `custom-dashboards.yaml` with no YAML anchors and aliases: a small file
  cannot stand for a very large one. With a file that has them, the pages add no rule, refresh no bank that uses the
  file, and show no custom page. A new bank file also looks at the standard rules file when `books.yaml` names one that
  it cannot use.
- A book does not start a SimpleFIN connection with the access that another book of the repo uses.

### For contributors

- `uv run python scripts/browser_check.py` runs `tests/browser/` in a real Chromium, with axe: the jobs of a household
  from the bookmark to the restart, each page and dialog on six books in two sizes, light and dark, at 100% and 200%
  zoom, the amounts to the cent, attacks, and stops in the middle of a save. On a phone it looks that each amount of a
  table and each name of a chart is whole, and in each dialog that its main button is in view. It gets its tools by
  their hashes into an environment of its own (`scripts/browser-requirements.txt`): bookbot has no new dependency, and a
  plain `pytest` neither runs nor skips these tests. `--screenshots-dir DIR` saves a picture of each page and dialog of
  the demo. `--smoke` runs a few tests of each kind in a minute or two.
- CI runs all of it on Linux and macOS and keeps the pictures. **CI does not run the browser suite on Windows.** The
  job there has a limit of 30 minutes, and it uses them for the Windows parts: the pages over HTTP, the security, the
  launcher, the update and the scheduler, in four processes, and then a real household from the setup to an update and
  back. The pages themselves are the same files on each system. On a Windows computer, `scripts/browser_check.py` runs
  by hand.

## 0.6.1 (2026-12-17)

0.6.1 makes the household kit of 0.6.0 ready to show to a person who has never used a terminal. An import, a rule, an
undo and a relock do what they say or change nothing; the confirmation question is easier to read and harder to fake;
CI on Windows runs what a household uses. A demo household, plainer dashboards and `bookbot view`, a bank added
without the lock taken away (`sources.add`), a way to find bank files and receipts, and measured advice on which
Claude model to use. No new dependency. The lock digests, the month digests of the snapshot and the run log text did
not change, and neither did the import-id of any line: a file that 0.6.0 imported adds no line.

Changes that a repo must act on:

- **No command takes a shortened flag.** `--no-dry` was read as `--no-dry-run`, and so got past the deny rules of
  Claude Code. Each command, and each module that runs with `python -m`, now stops with exit 2 at a short form. Write
  the whole flag in your scripts (`--year`, not `--yea`).
- **The confirmation question has a new order.** The word to type comes right after the dry run. The tool, the
  arguments and the digest follow under "Details, for checking". Update a test of your repo that matches the text.
- **`payee_exact` also matches the description of a line that has no payee** (many banks give none). Before, such a
  rule never matched. Look at your `payee_exact` rules: one that did nothing can now book lines.
- **New deny rules for `.claude/settings.json`.** `bookbot init` writes them in a new repo. Add them to an existing
  one: `Bash(*bookbot.snapshot*)`, `Bash(*bookbot.connectors.run*)`, `PowerShell(*bookbot.snapshot*)` and
  `PowerShell(*bookbot.connectors.run*)`. Both modules write with no `--no-dry-run`.
- **Run `bookbot mcp lock-household --no-dry-run` again in a folder that is locked.** The lock now also blocks
  `Artifact`, `SendUserFile`, `RemoteTrigger`, `SendMessage` and `PushNotification`, which can carry the books off
  the computer or to another session, and it lets the new read tool `inbox_status` run with no question. It keeps the
  record of the first lock, so `--unlock` still gives back the settings of before. `bookbot doctor` says when a lock
  lacks a rule of this version.
- **A refresh whose commit fails puts its files back,** and so does one whose `pre_commit` command fails. Before, the
  imported lines stayed in the work tree. The steps of that run are `failed` in the run log, so the next run reads the
  same lines. `pipeline.execute --commit` in a folder that is not a git repo runs nothing and says why.
- **A CSV file that can be read in two ways is refused as a whole** (`CSV QUOTE`): a quote mark out of place, a quote
  mark in the name of a column that the step uses, or a row with more cells than the file is wide. Before, rows could
  be lost, or an amount cut at its comma, with no alert. The alert names the line and says what to do. Some files that
  0.6.0 took are refused now. Harmless marks, such as `="0012"`, import as before. docs/connectors/csv.md has the
  rules, and the cases that nobody can see in the file: compare the balance with the bank after an import.
- **Lines and balances dated more than 60 days after today are not imported** (`FUTURE DATE`). Check `date_format`.
- **Refresh `dashboards.tsx` of a book made by an older bookbot**: a book keeps its own copy. docs/dashboards.md
  ("Refresh the pages after an update of bookbot") says how, without losing a custom page.
- **`bookbot init` ends with a summary in plain words.** A script that reads its JSON must pass `--json`.
- **A new confirm word, `SOURCE`, for the new write tool `sources_add`, and a new read tool, `inbox_status`.** A host
  whose MCP server keeps a hand-written `TOOL_KINDS` table adds `sources_add: confirm` and `inbox_status: read` (or
  merges `bookbot.mcp.tools.tool_kinds`).
- **`sources` and `inbox` are namespaces of bookbot now.** A plugin of either name does not load, and an operation of a
  repo in them gets a warning: rename it (`<your package>.<name>`).
- **The question of `tx.add`, `tx.edit` and `review.decide` can end with `Note:` lines** (the warnings below). A test of
  your repo that matches that text exactly may need the new lines.

Security:

- Text of a bank cannot end its quotation in the confirmation question, and a hidden character in it shows as an
  escape such as `\u202e`. A long line in it keeps its date, its account and its amount.
- `lock-household` warns of an `Elicitation` hook, which can answer the question in place of the person.
- On Windows, a client that cannot ask gets a command with the names of the inputs, not their values.

A household:

- `bookbot init DIR --household --demo [--demo-end YYYY-MM-DD]`: about six months of an invented household, from a
  fixed table of bookbot, with an import step and a sample file in `inbox/`. The same day gives the same files.
  `init --title "..."` sets the title of the book. Household accounts open on 1 January of the year before, so a
  statement of last December imports.
- `sources.add` (MCP `sources_add`, word SOURCE) adds a bank or card to a locked household: one import step and its
  source, written by bookbot from a template, for a csv, ofx or qif file in one folder of `inbox/`; it commits
  `sources.yaml` only, and refuses anything else (docs/connectors.md, SECURITY.md). `/books-import` uses it.
- `tx.add`, `tx.edit` and `review.decide` warn, and do not refuse, for a cash entry like one in the books, a date more
  than a year back or more than 60 days ahead, and money in on an expense account (not a refund) or money out on an
  income account. `review.list` also gives the open transfer and cash accounts (`open_transfers`). `/books-review`
  lists the lines again after each batch: an edit changes the `tx_id` of the lines below it.
- `bookbot snapshot.write --seal-prices` seals the prices of the closed periods in a snapshot of bookbot 0.5.0, with
  no change of a digest; a plain `snapshot.write` still leaves such a file as it is. The result gains `unsealed`, and
  the status `Locked (prices not sealed ...)` and the `doctor` row name `--seal-prices`.
- `bookbot shortcut --replace` overwrites only a launcher that bookbot wrote; with any other file there, it writes
  nothing.
- Dashboards: each row of a table has its own id, so both postings of a split receipt show; a new book with no
  transaction shows a calm sentence, not a red error.
- `inbox.status` (MCP `inbox_status`, read only): for each bank file step, the last day that the books have, the
  recent months with no line ("a quiet month, or a missing file"), and the files in `inbox/` that wait, that cannot
  be read, or that no step reads. It shows no payee, amount or account number, and a file name only when its form is
  plain (export words, a date, at most four digits); any other name shows as "(name hidden N)". The file list of the
  `sources.add` preview does the same. `connectors.peek` shows names as they are: rename a file whose name holds an
  account number.
- The household skill `/books-find-records` and docs/finding-records.md: four ways to find statements and receipts
  (Downloads, Google Drive, email, Claude in Chrome), who does what, the hard limits, and the risks in plain words.
- The household skills: a yes approves only the preview that was shown, and a new bank goes through `sources_add`,
  never through an edit of `sources.yaml`. A book keeps its old skills until `bookbot init` writes them again.
- `bookbot view`: a card with a credit reads "In your favor"; names keep their form; dates do not wrap; money that is
  not sorted yet is shown apart; the largest expenses are grouped by payee; no "$0.00 of taxes"; on a phone only a
  table scrolls; in print each chart has its numbers. A `BALANCE DRIFT` from a missing starting balance asks for it.

Imports and rules:

- Imported text loses its invisible, bidirectional and private-use characters. The import-ids do not depend on that.
- A CSV row is named in `BAD ROWS`, and not imported, when a quote mark is in the cell that decides its sign or its
  pending state, or changes the answer of `skip_when` or `only_when`. A damaged row that a filter leaves out is named
  too.
- A PDF, an Excel file, and a bank file directly in `inbox/` are always named (`NOT READ`). A long id of a CSV is
  never shortened, so two lines cannot get one id.
- On Windows, `*.csv` also reads `Statement.CSV`, and bookbot no longer says that such a file was not read.
- `rules.add` takes an open `Assets:Transfers:...` account, and refuses the texts that stand for "no description".
- `connectors.peek` names Excel files, notes `CSV QUOTE` and `FUTURE DATE`, and hides a header name that does not look
  like one.

Undo, locks and commits:

- `changes.undo` works while `.mcp.json`, `.claude/settings.json`, `.claude/settings.local.json` or `opencode.json`
  has a change that is not committed, for example right after `lock-household`, and leaves that file as it is. It no
  longer runs `git reset --hard`. Its preview names the entries in words ("undo: Coffee, $4.00, Dec 12").
- `periods.lock --relock` works when one change broke the lock of a month and of its year.
- One plain sentence says why git refused a commit. An edit or an undo whose git is stopped at its timeout
  leaves no `index.lock`. On Windows, a git hook that hangs no longer keeps bookbot waiting after that timeout.
- After a failed refresh, a newer save of a file that no step may write is kept in `<state_dir>/kept/`, and an alert
  names it. A failed refresh and an undo keep the modes of the files.
- A `lock-household` that stops in the middle leaves no lock that `--unlock` cannot take away.
- An entry with an odd character (U+2028, U+0085, a form feed) can be edited, split, undone and relocked.

Checks, views and setup:

- `bookbot doctor` also checks the git repo, the git name and email, signed commits, `fava-dashboards`, the household
  lock and prices that no snapshot seals. Its fixes for uv, git and the PATH are right on Windows. It no longer
  suggests `git checkout -- books`, which deletes work.
- `check.all` names a ledger file that was saved as "UTF-8 with BOM", and says how to fix it. A BOM in a settings file
  does no harm, and no longer hides a hook from the warning.
- `bookbot view` stops at today. `export.summary` refuses `--since` and `--until` before 1900.
- `books_list` and `snapshot_check` need no question in a locked folder.
- `bookbot init --name` refuses the device names of Windows (`con`, `nul`, `com1`, ...).
- An amount, a date or an account next to a payee such as `PASSWORD:` is no longer shown as `***`.
- The Fava endpoint answers 400, not 500, when `input` is not a JSON object.

Docs:

- docs/demo-household.md: a one-page rehearsal of the household demo (the commands, what to say, what appears, what to
  do when it does not), with a hands-on checklist for Windows.
- docs/agents.md, "Which Claude model for a household": a measured comparison of Sonnet and Opus at several efforts
  (120 runs, a small sample). Sonnet at its usual effort is the default; either works.
- The install lines name `--python 3.13` on every system: with a newer Python, uv builds Beancount from source, which
  fails on most computers.

Tests and CI:

- The Windows job also runs `bookbot view`, `export`, `shortcut` and `lock-household`, the CSV, OFX and QIF imports,
  `sources.add`, the new tests of this version, and a household from `init --household` to a committed import. Fava
  itself, SimpleFIN and the Node build of the dashboards do not run there. Native Windows stays provisional until a
  person has used it on a real PC.
- `scripts/household_bench/`: the harness of the model comparison and of the cold start (not in the package).
- `BOOKBOT_REQUIRE_NODE=1` makes a test fail that would skip because Node, `npx` or esbuild is missing. The Linux and
  macOS jobs set it.

## 0.6.0 (2026-12-14)

Cross-platform support (macOS, Linux, and **provisional native Windows** — core suite and `connectors.peek` tested
automatically in CI on Windows, awaiting real-world hand-testing), non-technical household accessibility, guided
declarative custom dashboards, 14 new bank/app CSV presets, QIF and opt-in ECB FX connectors, CPA/tax export
workpapers, a zero-script static HTML view, privacy-preserving `connectors.peek`, and full `mypy` type checking —
with zero new dependencies. Read "Changes that a repo must act on" before you move. Existing v0.5.0 year/month lock
digests, snapshot digests, and run log text did not change.

Changes that a repo must act on:

- **Python 3.11.5 or later** is now required (`requires-python = ">=3.11.5"`), removing the legacy `soupsieve 2.10`
  resolution under Python 3.11.0–3.11.4. If your books repo is a `uv` project with `requires-python = ">=3.11"` in its
  `pyproject.toml`, raise it to `">=3.11.5"` before running `uv add` or `uv lock --upgrade`.
- **Custom MCP servers with an exhaustive `TOOL_KINDS` table:** 0.6.0 adds 16 new MCP operations (`review.list`,
  `review.decide`, `tx.find`, `tx.edit`, `tx.add`, `accounts.add`, `rules.add`, `history.list`, `changes.undo`,
  `dashboards.list`, `dashboards.save`, `dashboards.remove`, `mapping.list`, `mapping.set`, `export.summary`,
  `connectors.peek`). Use `bookbot.mcp.tools.tool_kinds(registry)` to build or merge built-in tool kinds cleanly
  instead of maintaining a hand-copied table.
- **Snapshots (`snapshot.write --no-dry-run`):** Upgrade every machine and CI job to 0.6.0 before a snapshot is
  rewritten. Existing v0.5.0 snapshot files continue to pass `check.all` untouched, and `snapshot.write --no-dry-run`
  leaves an unchanged v0.5.0 snapshot file untouched until a digest changes (for example at the next lock or edit);
  once rewritten, the snapshot records `bookbot_version`, `beancount_version`, `"prices"` (per closed year), and
  `"price_months"` (per closed month), which older v0.5.0 bookbot cannot compare.
- **CLI writes need `--no-dry-run` in argv:** Passing `--json '{"dry_run": false}'` without `--no-dry-run` is now
  refused on the CLI.
- **Period locks (`periods.lock`):** Now refuses periods with `Uncategorized` postings (not just `!` flags), refuses
  future `--on` dates and unfinished periods by wall-clock date, and records `locked_at` (UTC) in lock metadata.
- **Reserved names, built-in plugins, and strict inputs:** Core reserves `accounts`, `changes`, `dashboards`,
  `export`, `history`, `mapping`, `tx`, and `view`, plus built-in plugins `qif` (on by default) and `prices` (off
  until listed in `books.yaml`: `plugins: {prices: {}}`). Rename any conflicting repo plugin or operation. `tx.find`
  and the new edit input models forbid unknown keys (`extra="forbid"`).
- **CSV connector strictness:** Amounts require valid 3-digit thousands grouping (set `decimal_comma: true` for
  comma decimals; exponents and trailing letters like `CR` are now rejected as bad rows), and a file's currency
  column now wins over `accounts.<key>.currency`.
- **MCP confirmation text & Claude Code settings:** Confirming tools add one final line reminding the person to check
  the arguments; update any repo test matching the exact prompt string. Existing repos using Claude Code can add the
  new `PowerShell(...)` and `Edit(.claude/bookbot-household-lock.json)` deny rules to `.claude/settings.json`.
- **Windows line endings & trust boundary:** On Windows, an auto-discovered `books.yaml` must resolve inside
  `%USERPROFILE%` (or set `BOOKBOT_TRUST_ROOT=1` / pass `--root`). New repos ship `.gitattributes` pinning LF on
  `.beancount`, `.yaml`, `.json`, and `.md` (plus `* text=auto eol=lf`) and `-text` on raw exports (`.csv`, `.ofx`,
  `.qfx`, `.qbo`, `.qif`); for an existing repo shared with Windows, check for CRLF first, copy `.gitattributes`, run
  `git add --renormalize .`, and verify `bookbot check.all` before committing.

Provisional native Windows support: CI runs Python 3.13 on `windows-latest` across the core suite (file locks, writes
and rollback, edit tools, Windows Credential Manager, MCP token store, live stdio `bookbot mcp client-check`,
`connectors.peek`, mappings, custom dashboards, `init --demo`, and `check.all`), plus `mypy --platform win32`.
Native Windows is provisional in 0.6.0: `bookbot fava`, `view`, `export`, `shortcut`, `init --household`,
`lock-household`, and CSV/OFX/QIF/SimpleFIN imports have not yet run on Windows CI and are awaiting real-world
hand-testing on a physical Windows PC (ARM Windows PCs use WSL).

New in 0.6.0:

- `connectors.peek` (read only; CLI, MCP tool `connectors_peek`, api, and the "Inspect export file" button of the
  Bookbot page, which shows each file's header names and notes): a look at a bank export file, or a folder of them
  (at most 20), before a step reads it. For each file its kind (`csv`, `ofx`, `qif`, `pdf`, `unknown`), encoding,
  number of lines and first and last day; for a CSV the header names, whether it has a header row, and the presets
  with which the csv connector itself reads the first 300 lines (a header match alone is not enough; `wells-fargo`
  only for its exact five-column shape); for OFX, QFX and QBO the account keys of the ofx connector, of a known
  account type only (`checking-9876`); for QIF the list types (`Bank`, `CCard`), never account names, and day-first
  dates read as such with a note. It never gives a payee, memo, amount, total, balance, account number, user name,
  bank message or a cell of a bad row. A first row that no preset knows is shown as names only when each one is a
  short label and a later row of the same width has a date or an amount; names are cleaned, a name with a long
  number or the words of an instruction is masked, and all are cut. Notes say what to do (download again, or set
  `encoding: utf-16`, `date_format` or `delimiter`), and when suggested presets differ on the sign of spending. It
  reads bank exports of the repo only: no absolute or home path, `..`, drive, `:`, null byte or (but on Windows)
  backslash, no hidden file or folder, no link or junction out of the repo or to a file that is not an export, no
  named pipe, a file opened with O_NOFOLLOW (where available) and checked to be the file it stat'ed, nothing over
  `MAX_FILE_BYTES`
  (20 MB) and at most `MAX_SCAN_BYTES` (40 MB) for a folder scan. Its work is bounded: one pass over an OFX or QIF
  file with no tree (statements nested in statements count each line once), the presets tried on a sample, at most
  1,500,000 CSV lines read. One bad file never stops a scan. It writes nothing and starts no process.
  `connectors_peek` is in the pre-approved read tools of `bookbot mcp lock-household`, and its tests run on Windows
  in CI. docs/setup-with-claude.md step 7 uses it in place of the `csv-peek` script: peek, write the step, then the
  dry run names the accounts.
- `export.summary` (read only; CLI, MCP tool `export_summary`, api, and the "Tax & CPA summary" button of the Bookbot
  page): for a year (`--year`) or a period (`--since`, `--until`), the income statement, spending by category and
  month with taxes on a row of their own, the balance sheet at the last day (each holding with no price listed by
  name, never dropped), the tagged lines (`--tags medical charity`) and the tags of the period, whether the period is
  sealed and how many lines still wait. `Locked (verified)` only when every month is sealed by a year or month lock
  whose digest bookbot checks itself (`checks.lock_results`, the check of `check.all`, also with no lock plugin
  loaded); a lock that does not hold is `Lock check failed (...)`, and a month closed only by a `period-close` entry is
  `Closed (not fingerprinted — run bookbot periods.lock to seal)`. Exact amounts; at most 120 months. The balance
  sheet states its basis (market value at the last price on or before the day). `export_summary` is in the
  pre-approved read tools of `bookbot mcp lock-household`.
- `bookbot export --out DIR` (the command line only, never a tool): `income-statement.csv`, `monthly-spending.csv`,
  `balance-sheet.csv`, `tagged-items.csv` and a printable `summary.html`. A CSV text cell that starts with `=`, `+`,
  `-`, `@`, a tab or a CR, or whose first visible character is one of these signs or their full-width forms, gets a
  leading `'` (a payee from a bank file cannot run as a formula); text cells are quoted. The HTML has no script and a
  CSP of `default-src 'none'; ... base-uri 'none'; form-action 'none'`. Files are 0600, written in one step; `.git`,
  the books folder, a hidden folder and a ledger folder are refused, and a folder in the repo that git does not ignore
  gets a warning.
- `bookbot view [--book ID] [--out FILE] [--no-browser]`: one static, read-only HTML page of the books (default
  `.ingest/bookbot-view-<book>.html`, 0600) opened in the browser: your month, what waits, spending and income, cash,
  cards and net worth (unpriced holdings named), every custom dashboard page (all five panel kinds), and the recent
  history. No script, no event handler, no request; every text escaped; skip link, landmarks, headings in order,
  4.5:1 contrast in light and dark, a print style in dark on white, axis values, a hatched second series, and a data
  table under each inline SVG chart; the net worth chart notes months with an unpriced holding. `--out` follows the
  placement rules of `bookbot export`. An empty book gets a first-steps card. See `docs/export-and-view.md`.
- `export` and `view` are reserved plugin namespaces.
- Tests: a golden-oracle corpus (`tests/fixtures/corpus/`, an invented household over two years) and
  `tests/bookbot/test_golden_corpus.py`, which asks beanquery the same questions in BQL and wants the numbers of the
  custom dashboards, `export.summary` and `bookbot view` to agree to the cent.

Docs for a person who is new to all of this:

- `docs/setup-with-claude.md`, and the `books-setup` skill that `bookbot init` writes, cover macOS, Linux and native
  Windows from start to end: the commands that differ, the safe for secrets of each system, `%USERPROFILE%\books`
  outside OneDrive, and Windows tested in CI, not yet by hand (an ARM PC uses WSL). Two setups: Solo, and a helper
  for a household owner (`init --household`, `bookbot shortcut`, and `bookbot mcp lock-household` as the last step).
  Bank and app exports (the 16 CSV presets, OFX, QFX, QIF with `transfer_account`, `mappings` and `mapping.set`, no
  PDF statements), SimpleFIN with a clean cutover (`until` on the CSV step, before the first 14-day window), the
  monthly routine through the bounded tools (`review.decide`, `tx.edit`, `tx.add`, `accounts.add`, `rules.add`,
  `mapping.set`, `dashboards.save`, `export.summary`, `changes.undo`) in place of file edits, `bookbot view` and
  `bookbot fava --read-only`, and Claude with Chrome (only on pages that cannot write, in a Chrome profile with no
  bank, email or password-manager sign-in; never on a bank or SimpleFIN site). New `docs/two-devices.md`: one primary device, a one-way backup, never a synced folder, a read-only view
  on the second device, and how to move the primary device. The README, `docs/README.md`, `docs/agents.md` and
  `docs/personal-finance-guide.md` follow. Native Windows in these docs (provisional in 0.6.0): CI (Python 3.13) runs
  the locks, writes and their rollback, the edit tools, the Credential Manager, the MCP token store and
  `bookbot mcp client-check`, `connectors.peek`, mappings, custom dashboards, `init --demo` and `check.all`;
  `bookbot fava`, `view`, `export` and `shortcut`, `init --household`, `lock-household` and CSV/OFX/QIF/SimpleFIN
  imports have not yet run on Windows CI and await hand-testing.
- `.claude/settings.json` of a new repo denies each `Bash(...)` pattern for Claude Code's `PowerShell` tool too
  (`PowerShell(*--no-dry-run*)`, `PowerShell(*periods.lock*)`, `PowerShell(*snapshot.write*)`,
  `PowerShell(*mcp token*)`, ...). Add them to an existing repo whose owner uses Claude Code on Windows. Pattern
  rules are a speed bump; `bookbot mcp lock-household` denies both tools whole.

Connectors: more CSV presets, a QIF connector and an exchange-rate connector. Still no new dependency; every test is
offline.

- `csv` has presets for US banks and cards (`apple-card`, `chase-card`, `chase-bank`, `bofa`, `capital-one`, `amex`,
  `citi`, `wells-fargo`, `discover`), payment apps (`venmo`, `paypal`) and budgeting apps (`monarch`, `ynab`,
  `copilot`), beside `rocket-money` and `mint` (unchanged). An unknown preset is an error that lists every preset.
  New options for them, usable by any step: `header_starts_with` (skip a summary or title of any length before the
  header: Bank of America, Venmo), `header` (the column names of a file with no header row: Wells Fargo) and
  `only_when` (keep only rows whose cell is one of the values: "Completed"). In `skip_when` and `only_when`, `""` now
  stands for an empty cell. `skip_when` and `only_when` are checked before the date, so a summary row with no date is
  left out with no `BAD ROWS` alert; rows left out are counted (`left_out`). A column of `only_when` (or of a
  `skip_when` for an empty cell) must be in the file, else `CSV COLUMNS`: a renamed column never leaves out every row.
  `header_starts_with` is matched against the cells of a line, so a quoted header (`"ID","Datetime"`) matches. No
  preset lists both `%m/%d/%Y` and `%d/%m/%Y`; `ynab` reads month-first or ISO dates (a day-first plan gives
  `date_format`). `venmo` keeps a transfer to a bank (`Issued`) and leaves out the balance rows (no `ID`) and pending,
  failed or cancelled rows; `paypal` leaves out `Balance Impact: Memo` rows (an authorization that the payment counts
  again).
- `csv` (and `qif`) amounts are strict. A thousands grouping must be in threes, so `"-12,50"` or `"1.234,56"` in a step
  that reads a point decimal is a bad row, not an amount 100 times too big; `decimal_comma: true` reads them. An
  exponent (`1e5`, which was read as 15) and letters (`12.00 CR`) are refused. Before, letters were dropped.
- `csv`: the currency column of a file wins over `accounts.<key>.currency`, which is now only for a line with no
  currency in the file (as the docs said).
- `qif`, a new connector (on by default): QIF files of bank, card, cash and other asset and liability lists, with
  `!Account` blocks (the account key is the account name; the account list of `!Option:AutoSwitch` names none), the
  usual Quicken dates (`12/1'26`, `1/ 5' 6`, `12/01/2026`, `2026-12-01`, or `date_format`), `decimal_comma`, check
  numbers (in the id), categories (a transfer `[Savings]` kept as written), `categories`, `transfer_account`,
  `invert_sign`, `since` and `until`. A transfer between two accounts of the step posts each side to
  `transfer_account`, where the two cancel; a `categories` entry that sends a transfer straight to an account of the
  step (which would count it twice) is refused, and a line that meets one (a mappings file) waits with a
  `QIF TRANSFER` alert. A transfer to its own account (Quicken's opening balance) never goes to `transfer_account`:
  it takes its `categories` entry, or waits with a `QIF OPENING` alert. A file with no `date_format` whose dates start
  with a number over 12 is not read at all (`QIF DATE`), so no line is read with month and day swapped. Splits that
  add up post one entry each (`.../s<n>`); splits that do not add up are a `QIF SPLIT` alert and post as one entry of
  the whole amount. A record or an `!Account` block with no `^` before the next header still counts. An investment
  list is an alert. Ids: `qif:<account>/sha256:<16 hex>`, stable across overlapping exports. `bookbot init` marks
  `*.qif -text` in `.gitattributes`.
- `prices`, a new connector, off until `books.yaml` lists it (`plugins: {prices: {}}`): the daily reference
  exchange rates of the European Central Bank, from Frankfurter's `/v2/rates` with `providers=ECB` (v1 is deprecated;
  pinned to the ECB, v2 gives the same numbers), appended as `price` entries to one `out` file, with no API key. Only
  https to `api.frankfurter.dev` (a user, a password, another port, a redirect elsewhere or to http is refused), a 20
  second timeout, a 2 MiB cap on an answer, currencies checked whole (`"USD\n"` is refused), rates above 0 only, no
  price twice for a day and currency (the book's and the file's), lines of `out` never changed, and no price in a
  closed year or month of any book that loads `out` (counted quietly for the daily window; a `CLOSED PERIOD` alert
  for `since`). `out` is never a main or locks file, nor a link out of the repo, and its `writes` and include are
  checked before it is read. No stock or fund prices: no free service answers a script without a key or an anti-bot
  check, and closes need split and quote-currency care (docs/connectors/prices.md).
- A connector may post its own records with `post_batch` (`prices` does); `run_step` and `fetch_step` call it in place
  of the shared posting. The public api (`bookbot.api`) did not change.

Cross-platform hardening and safety fixes. The lock digests, the month digests of the snapshot and the run log text
did not change.

Native Windows, with no WSL (`bookbot.platform`; still no new dependency). It is tested in CI (`windows-latest`) and
not yet by hand on a Windows PC:

- Every lock works on Windows: the ledger lock, the run lock and the token store lock with `msvcrt.locking` on one
  byte at offset 2**30 (far after the holder text, which a Windows lock would make unreadable), and `fcntl.flock` on
  Linux and macOS as before. A Python with neither raises `bookbot.platform.NoFileLocks`, a `NoPosixLocks`, so an
  `except NoPosixLocks` still catches it.
- The token store locks a file of its own, `<lock_dir>/tokens.lock` of the repo (`.ingest/`, not in git), or
  `.mcp-tokens.lock` next to a store with no books repo around it. Before, it locked the folder of the store, which
  Windows cannot do. `McpSettings` is unchanged.
- A background run (`pipeline.run`) no longer passes the run lock down as an open file (`pass_fds`). Its child,
  `bookbot.pipeline.runlock`, takes `run.lock` itself, says so to `start` (or that another run holds it: `RunBusy`),
  runs the run command with `BOOKBOT_BACKGROUND_LOCK=1`, and holds the lock until the command ends; the system lets it
  go when the child ends, also after a crash. The child runs with `python -P` (no file of the books folder, such as an
  `argparse.py`, can stand in for a module); its stderr goes to `start.log` in the state folder, never into the
  handshake. On Windows the child starts in a new process group with a hidden console
  (`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`: no window flashes up). `status.RunNotStarted` when the child does
  not start (its whole process group is ended) or the run command cannot start (`failed:<reason>`, with the reason;
  before, a command that did not exist was reported as started); the `pipeline.run` operation reports it as
  `started: false`. The pid that `start` returns is the child's.
- A step that times out (`group=True`) and the Fava of the render check stop their whole tree on Windows too:
  `CTRL_BREAK_EVENT` to the group, then `taskkill /T /F` (by its full path in System32). POSIX keeps
  `start_new_session` and `os.killpg`.
- A replace of a generated file, the token store, an MCP client config or the household record is tried again on a
  Windows `PermissionError` (another program has the file open for a moment: Defender, the search indexer, Fava), six
  times over 0.8 s, then fails with a message that names the file. On Linux and macOS it fails at once, as before.
- A dry run's temporary copy of the repo copies a file or folder where Windows cannot make a link (no Developer Mode):
  a link inside is copied as what it points to, a broken link or a loop is left out.
- `keychain:` secrets on Windows go to the Credential Manager: a generic credential `ACCOUNT@SERVICE` (persisted for
  the user on this machine, DPAPI), through `advapi32` with ctypes and declared signatures, so the value is never in
  a command line, and every Python on the machine (a uv tool, a venv, the system Python) finds the same credential.
  bookbot does not use the package `keyring`. A secret over 2,560 bytes (as UTF-16) is refused before the call.
- `bookbot mcp setup` on Windows no longer says that tokens need WSL. The WSL refusal for Claude Desktop stays.
- The dashboard tools find `npx.cmd` of nvm-windows (`NVM_SYMLINK`, `NVM_HOME` or `%APPDATA%\nvm`) and of the Node
  installer, `node.exe` next to it, and `esbuild.exe` for `BOOKBOT_ESBUILD`; the render check finds `fava.exe`.
- CI runs the Windows tests of each of these (locks, writes and rollback, edit operations, dashboards, mappings, the
  token store) and `bookbot mcp client-check` on `windows-latest`, and a release smoke-tests the built wheel with
  `uv tool install`, `bookbot init --demo` and `bookbot check.all` on Linux, macOS and Windows before it publishes.
  The package lists `Operating System :: Microsoft :: Windows`.

New: `bookbot mcp client-check [--root DIR] [--json]` starts the real `bookbot-mcp` on a temporary copy (the demo
book, or a copy of DIR: never DIR itself) and proves five promises end to end over stdio: the read tools answer; a
dry run changes no file; a client with no form elicitation is refused a real write; a wrong word writes nothing; the
exact word writes, `check_all` still passes, and the audit log has a row for each step (ok, error, asked, pending
with the word, ok). Exit 0 only when all five pass. See docs/mcp.md.

The snapshot file records `bookbot_version` and `beancount_version` at its top level when a write changes a digest.
A file with no such keys (0.5.0 and older) reads and checks as before, and a write that changes no digest leaves the
file as it is. `snapshot.books_of(snap)` gives the books without those keys; the digests did not change.

Changes that a repo should act on:

- `books/snapshot.json` (`names.snapshot_file`) that this version writes has two top-level keys that are not books,
  `bookbot_version` and `beancount_version`. bookbot 0.5.0 reads each top-level key as a book, so its
  `snapshot.compare` (and `check.all`) fails on such a file: move every machine and CI of a books repo to this version
  before a snapshot is written with it. A book can no longer be named `bookbot_version` or `beancount_version`.
- Core now keeps the operation namespaces `accounts`, `changes`, `history` and `tx` (with `review` and `rules`, which
  it kept already). A plugin by one of those names is refused; a repo operation in one of them loads with a warning
  (`bookbot plugins.doctor`). An MCP server or test that keeps a fixed list of tools sees the new tools below
  (`bookbot.mcp.table` gives the current list).
- On the command line a real write needs `--no-dry-run`. `--json '{"dry_run": false}'` alone is refused (exit 2):
  the deny rule `Bash(*--no-dry-run*)` of an agent's settings and SECURITY.md count on the flag.
- `report.determinism` counts a line with the metadata `decided` as decided (as each of `provenance.decision_keys`),
  also when it has a `rule`. `review.decide` writes the first of `decision_keys`, else `decided`.
- The pre-commit hook of a new repo is `bookbot --strict-plugins check.all --no-commands` (no `env`, so it runs on
  Windows too). An existing repo can change its entry the same way; `BOOKBOT_PLUGINS_STRICT=1` still works.
- `bookbot init` writes `.gitattributes` (`* text=auto eol=lf`, `*.beancount text eol=lf`; bank exports such as
  `*.csv`, `*.ofx`, `*.qfx` are `-text`, so a committed one keeps its bytes). Add it to an existing books repo: a CRLF
  checkout (Git for Windows' default) puts `\r` into a multi-line narration and changes the digest of a closed year.
  Before you add it, run `git ls-files --eol` and look for `i/crlf` or `i/mixed`: such a file is stored with CRLF,
  and its digests were taken over that text. Then add the file, run `git add --renormalize .`, and run
  `bookbot check.all` before you commit. If a closed year's digest changes, stop: that is a change to a closed
  period, not a task.
- `.claude/settings.json` of a new repo also denies `Edit(.claude/settings.local.json)`. It narrows a gap: an agent
  could otherwise add a hook there with its edit tools (an Elicitation hook could answer the MCP server's
  confirmation in place of the person). A Bash command can still write the file unless Bash is denied too. Add the
  rule to an existing repo.
- A host repo whose MCP server or tests keep an exact table of tool kinds (`TOOL_KINDS`, as `ccl-books`): merge
  `bookbot.mcp.tools.tool_kinds(registry)` (tool name -> `read` or `confirm`, from the operations on the mcp
  surface) into it when you move from `v0.5.0`, so the new tools (`dashboards_list`, `dashboards_save`,
  `dashboards_remove`, `mapping_list`, `mapping_set`, and those above) do not break it.
- On Windows, a books folder outside the user's profile is refused (there is no owner id to check). Move the books
  into the profile, or set `BOOKBOT_TRUST_ROOT=1` if you trust the folder. Before, Windows trusted every folder.

New for a household, and for an owner who does not use a terminal:

- Custom dashboard pages with no code: `dashboards.list`, `dashboards.save` and `dashboards.remove` (word DASHBOARD)
  keep a closed, data-only spec in `custom-dashboards.yaml` next to `dashboards.tsx` (five panel kinds: a total, a
  monthly trend, a breakdown by category, this year against last year, the largest items; accounts, a window, a
  payee or tag filter). The dry run computes the numbers of each panel in pure Python
  (`bookbot.dashboards.custom.evaluate_page`). The starter dashboards get `src/pages/custom.tsx`, which renders the
  pages from one JSON line between `// BOOKBOT-CUSTOM-DASHBOARDS-START` and `// BOOKBOT-CUSTOM-DASHBOARDS-END`; that
  line is the only one bookbot changes. A `dashboards.tsx` from 0.5 has no slot: it is never changed, the yaml is
  saved and a warning says how to add the slot (`docs/dashboards.md`). A panel may not mix Income, Liabilities or
  Equity with Assets or Expenses; page names must give distinct Fava links; a posting with no price is left out and
  named (`unpriced_count`, `unpriced_currencies`), in the dry run and in Fava. MCP prompt `build_dashboard`,
  household skill `/books-dashboard`.
- Data mappings: the option `mappings` of a `csv`, `ofx` or `simplefin` step names a data-only file
  (`steps: {<id>: {accounts, categories, ignore_accounts}}`, nothing else) that is merged into the step options at
  run time (the inline options win). `mapping.list` and `mapping.set` (word MAPPING) show and change it, never
  `sources.yaml` (`docs/connectors.md`). `bookbot.api.PostingOptions` (provisional) has the new field `mappings`, and
  `check_options` an optional `step` (the step id, for the merge); API_VERSION stays (1, 0).
- Core keeps the namespaces `dashboards` and `mapping`. `dashboards_list` and `mapping_list` are pre-approved by
  `bookbot mcp lock-household`. The Bookbot page of Fava says both in plain words.

- `bookbot init --household`: plain starter accounts (Checking, Savings, a credit card, a card-payments transfer
  account, Salary, Other income, Housing, Groceries, Dining, Transport, Health, Home supplies, Subscriptions,
  Personal, Travel, Gifts, Uncategorized in and out, Opening balances) opened on 1 January; `mcp: {require_token:
  false}` (one person, one computer, stdio: no token that ends after 90 days; a comment says how to turn tokens on);
  and seven Claude Code skills (`books-household`, `/books-import`, `/books-review`, `/books-edit`,
  `/books-dashboard`, `/books-month`, `/books-undo`) that speak plain personal-finance English and use only the
  bounded MCP tools. Not with `--demo`.
  `bookbot mcp setup` no longer asks for a token when books.yaml has `require_token: false` and no `mcp.token`.
- `bookbot mcp lock-household [--unlock] [--no-dry-run]` (a dry run by default; terminal only, never an MCP tool):
  after the setup, `.claude/settings.json` denies the whole tools `Bash`, `PowerShell`, `Write`, `Edit`,
  `NotebookEdit`, `WebFetch`, `WebSearch` and `EnterWorktree` (a deny rule is a real block in Claude Code; an allow
  rule only skips a question), and pre-approves only the bookbot tools that read, for the servers `books` and
  `bookbot`. The write tools still ask for their word. It does not cover Claude Code's read tools, or other MCP
  servers and connectors that the owner turned on. What it added goes to `.claude/bookbot-household-lock.json`;
  `--unlock` takes away only those rules, never one of the owner's (no record: no change). It is not an OS
  boundary: the output says so. The starter settings deny `Edit(.claude/bookbot-household-lock.json)`.
- `bookbot mcp token renew --name NAME [--keychain [REF]] [--days 90]`: a new token for the name, then each older
  active token of that name is revoked, in one step (`auth.renew`, `auth.revoke_named`). A name with no active token
  is refused, with the names that are there. With `--keychain` it prints no secret; when the keychain refuses, the
  new token is revoked, the secret that was in the keychain goes back (`token mint --keychain` does the same now), and
  the old tokens still work. The expiry warning now names this command.
- With `mcp.require_token: false`, `bookbot doctor` says `mcp token: not required (require_token: false)` (ok), and
  `bookbot mcp setup` says the token is not required, with no note to make one.
- The MCP server tells a client that reads no `AGENTS.md` (Claude Desktop) how to behave: new `instructions` (plain
  personal-finance English, no raw JSON, the bounded tools instead of file edits, never a password, a token or the
  word in the chat), seven prompts (`import_statement`, `review_waiting`, `edit_transaction`, `build_dashboard`,
  `monthly_summary`, `undo_last`, `help_books`) and the resource `bookbot://glossary` (`bookbot.mcp.guide`). They
  read no data and
  change nothing.
- `bookbot fava [--book ID] [--port 5077] [--no-browser] [--read-only] [--root DIR]`: Fava on `127.0.0.1` only, on
  the port (1024 to 65535) or the next free one, with a plain message, and the Dashboards page in the browser
  (`bookbot.launch`). Ctrl+C, a SIGTERM or an error stops Fava too: it is never left running alone. `--read-only`
  passes Fava's own `--read-only` (no editor, and the Bookbot page runs nothing). A book with no
  transaction opens Fava's main page with "No transactions yet — import your first statement to see your
  dashboards": fava-dashboards 2.1.0 refuses an empty book in its own Python endpoint, before `dashboards.tsx` runs,
  so the starter pages cannot catch it. Only this command opens a browser; the MCP server never does.
- `bookbot shortcut [--book ID] [--dest DIR] [--platform auto|darwin|linux|win32] [--no-dry-run]` (a dry run by
  default; `--book` is needed when books.yaml has more than one book, and goes to the Dashboards and Summary
  launchers): three double-click launchers, "My Books (Claude)", "My Books (Dashboards)" and "My Books (Summary)"
  (macOS `.command`, Linux `.desktop`,
  Windows `.cmd` with CRLF, delayed expansion off and a pause on an error). They never pass a flag that skips Claude
  Code's questions. Each path is quoted for its platform; a path with a control character (and on Windows a `"`,
  `%` or `^`) is refused. An existing launcher is never overwritten.
- The Bookbot page in Fava: two groups, "Check & view" and "Make changes" (labelled "preview only" while writes are
  off, the default: SECURITY.md is unchanged), plain-English labels ("Check my books", "Review waiting", "Recent
  changes", "Refresh plan", ...), a visible `<label>` for each required box and a visible hint for each button, the
  result in plain words first (summary, what it found for each read button, changes, warnings, problems) with the
  JSON in "Technical details (JSON)" (open when there are no plain words), and a polite live region
  (`role="status"`, no `aria-busy`). The buttons are off while a run or a question is open, and an answer of an
  older click is never shown. With writes on, `window.prompt` is gone: an inline form under the result asks for the
  word, with Cancel first (Escape cancels too); Confirm is `aria-disabled` until the word is right, and a wrong word
  is said out loud (`role="alert"`).

Changes that a repo should act on, from these:

- The question of a confirming MCP tool has one more last line: `Press Escape or Cancel to change nothing — nothing
  changes unless you type <WORD>.` A test that checks the end of the question (as the host kit's do) needs it. The
  first line is as before: written by the server, never bank text.
- The Bookbot page of Fava uses the boxes `bookbot-read`, `bookbot-write`, `bookbot-confirm` and `bookbot-result`
  (a `div`, no longer a `pre`). A copy of the old template (one `bookbot-buttons` box) still works.

New: typed, dry-run-first edits of the books (`bookbot.edit`), so an agent never edits a `.beancount` file by hand.
Each write refuses a locked year or month, checks that every account exists and is open on the day, never changes
the date of an entry or its bank or card posting, runs `check.all` after the write (no pickle cache) and puts every
file back when a check fails. With `commit` it commits only the files that it wrote, and refuses when one of them
had changes that were not committed; when the commit fails, the files go back too. A repo whose git top level is
not the books folder (books in a subfolder of a larger repo) never commits or undoes. Each one is on the command line,
MCP and the api:

- `review.list` (read): the lines that wait (flag `!` or an Uncategorized account), each with a `tx_id` (16 hex
  characters over the file, the line and the entry: any change makes it stale, so a stale id fails closed), and the
  open categories. A button on the Fava page ("Review waiting").
- `review.decide` (word DECIDE): a batch of up to 15 decisions, each a `tx_id` and an open Expenses or Income account
  (and an optional narration). The flag becomes `*`, the Uncategorized posting gets the category, the entry gets
  `decided: "<today>"` (or the book's first `provenance.decision_keys`). Comments, tags, links, metadata, the line ends
  (CRLF too) and the column of the amount stay.
- `tx.find` (read): any entry by text, date or account, newest first, with its `tx_id`.
- `tx.edit` (word EDIT): the payee, narration, flag, the other account, or `splits` of the other side (two legs or
  more that add up exactly, in the currency of the bank or card posting).
- `tx.add` (word ADD): one entry (a cash payment) into the ledger file of its year; the postings balance exactly, one
  may leave its amount out. A new year file only when an include glob of the main file loads it.
- `accounts.add` (word ACCOUNT): an `open` entry in the accounts file of the book (the name and the currency checked).
- `rules.add` (word RULE): a rule for one exact payee (`payee_exact`, no regex), first in the rules file of the book.
  Its dry run shows the blast radius: each entry with that payee, the ones booked to another category, and the rules
  that take that payee too. Comments of the file stay; the new file must read back as the old rules plus one.
- `history.list` (read): the last commits in plain words, whether `changes.undo` can undo the last, and the last calls
  of the MCP audit log. A button on the Fava page ("History").
- `changes.undo` (word UNDO): reverts the last commit with a new commit (history is never rewritten). Data commits
  only: it refuses a commit that touched books.yaml, sources.yaml, a main file, a lock, the snapshot, a hidden path
  (`.claude/`, `.mcp.json`, ...), a `.beancount` file outside the folders of the books, a link or a submodule, or any
  other non-data file; a commit that changed an include, option or plugin line or a custom entry (a period close, a
  fava-extension); a merge, the first commit, a dirty work tree, and an undo that would change a locked period or
  reopen a closed one. When anything fails after `git revert --no-commit`, the tree, the index and `REVERT_HEAD` go
  back as they were.

Payee text, narrations and notes are one line of visible text: a line break, a control, format (zero-width,
bidirectional), surrogate, private-use or unassigned character is refused; amounts are ASCII digits and days
YYYY-MM-DD; quotes and backslashes are escaped, and each edited entry is parsed again and compared with what it should
be. The MCP question of these writes says what the word does in its first line (no bank text in it), then every one
of the dry run's plain lines (`previews`, never cut), for example `2025-10-12 NEW HOBBY SHOP 38.99 USD ->
Expenses:Hobbies`. `tx.edit` warns when it moves an amount to a balance-sheet account; `rules.add` warns when no step
of sources.yaml reads the rules file.

The rule engine has `payee_exact`: the whole payee text (Unicode NFC), case and spaces between words aside, no
regex (`Store` does not match `Store 2`; `AT&T (Wireless).*` matches only that text). A rule has `payee` or
`payee_exact`, not both. The connector steps read it (`RULE_FORMAT`).

Fixes:

- A write that fails its checks puts back the exact bytes of each file (`FileBackup` keeps bytes): a CRLF file is no
  longer written back with LF.

- `pipeline.plan` and `pipeline.status` no longer call `os.kill(pid, 0)` on Windows, where it ends the process
  (TerminateProcess). A run in progress is now found by its run lock (a background run), else by its process id on
  Linux and macOS only. A start tries the run lock a few times, so a status read at the same instant does not make
  it fail.
- Each text file that bookbot reads or writes is UTF-8, and each file it writes has LF line ends, on every system.
  The CLI and `bookbot-mcp` write UTF-8 to stdout and stderr (Windows used cp1252: a name like "Café" or "€" could
  stop a command), and bookbot reads the output of the commands it starts (git, tasks, checks) as UTF-8. ruff's
  PLW1514 (a preview rule, turned on alone) and a test that walks the code (`(root / "x").read_text()`, which ruff
  does not see; `text=True` subprocess calls) keep it so.
- The pipeline reads `git status` with `--porcelain=v1 -z`: a path with a space, a quote or a non-ASCII letter, and
  both paths of a rename, are now found as they are (before, such a path was quoted or read as "old -> new").
- The Fava page draws a text box for a field that an operation needs: "Run task" asks for the task name. Before, the
  button sent no name and always failed with "name: Field required". A task that does not write runs at once, and
  the page shows that result (no dry run, no word to type, no second run).
- `bookbot mcp setup --client claude-desktop` writes `%APPDATA%\Claude\claude_desktop_config.json` on Windows and finds
  `bookbot-mcp.exe`. Inside WSL it refuses with what to do (Claude Desktop runs on the Windows side and would never
  read a config written in WSL).
- `bookbot doctor` warns when the books are in a cloud-synced folder (OneDrive, Dropbox, Google Drive, iCloud Drive)
  or, in WSL, on a Windows drive (`/mnt/c`); on Linux it says to install `libsecret-tools` when the books use
  `keychain:` secrets and `secret-tool` is missing; without `lsof` the port check still works (a socket probe).
- On Windows, a user profile that is a drive root (`C:\`) and a path that cannot be resolved are refused too.
- CI also runs the full suite on macOS and a Windows subset (LF and UTF-8, git paths, trust, the read commands
  without fcntl) with `PYTHONUTF8=0` and `core.autocrlf=true`, the lock and format vectors in UTF-8 mode, and a check
  that no tracked file is checked out with CRLF.

Final polish from three persona trials (a household, a CPA, an engineer with 5,000 transactions):

- One rule of a waiting line (`bookbot.bean.is_waiting`: the flag `!` or an `...:Uncategorized` posting) for
  review.list, `periods.lock`, `report.determinism`, `export.summary` and `bookbot view`. `periods.lock` refuses a
  period with any such line, a lock date in the future, and a period that has not ended by the clock; a lock records
  `locked_at` (UTC), and with no snapshot file it says to run `snapshot.write --first`.
- Prices are sealed without changing a digest: a snapshot written now has `"prices"` (a digest for each closed year;
  `{}` with none) and, for a book that closes by month, `"price_months"` (one for each closed month). A changed or
  backdated price of a closed year or month is a difference; a new price in an open month is not. Snapshots of 0.5.0
  still compare as before, and stay as they are until a digest changes.
- `bookbot export --out DIR` exits 1 and writes nothing when the lock check failed or the book has load errors,
  unless `--allow-unverified` (then summary.html and manifest.json say NOT VERIFIED; the CSV files stay plain data).
  It writes `manifest.json` (period, status, commit, lock and price digests, the sha256 of each file,
  `checks_passed`, and `verified` only for a locked period whose prices are sealed), `excluded-lines.csv` and
  `waiting-lines.csv` when they have lines, and a DRAFT banner on an unlocked period. A period that is locked but has
  waiting lines is `Locked (draft: N waiting)`; one whose converted amounts use prices that no snapshot seals is
  `Locked (prices not sealed — run bookbot snapshot.write)`.
  Amounts have two places (half to even) with a `Rounding / FX translation` line when needed; a lot with no market
  price is valued at cost (with `cost_basis`), a holding with neither is `n/p`, never 0.00; a net worth rollforward;
  tagged lines with `converted_amount`, `price_used` and a subtotal per tag. Spending + taxes + rounding equals the
  total expenses of the income statement, and each tag subtotal names its rounding. The rollforward shows the Equity
  postings apart from the computed revaluation, FX and unpriced residual.
- Household: `changes.undo` takes back an import with its run log (`ingest-run`, `ingest-step`), and the
  `lock-household` record is git-ignored by `init` (a tracked, changed copy is refused, with the `git rm --cached`
  hint); `--unlock` has its own note, and both say
  to commit `.claude/settings.json`. It undoes one change: a second run reverts the revert (the docs say so).
  `review.decide` and `mapping.set` take transfers (`Assets:Transfers:...`, `Assets:Cash`; never another bank, card
  or equity account, and never the step's own account), and a rule or category that would book a line to its own
  account leaves it waiting (a SELF POSTING alert); a refund previews as "refund 12.99 USD"; `tx.edit` splits that
  take every Uncategorized posting of a `!` line decide it. `init --household` adds `Assets:Cash`; `.gitignore` takes
  `*.qif`. QIF `P` is the payee and `M` the narration. `accounts.add` needs no `open_date`. A real
  `pipeline.execute` has a summary; unmapped CSV rows name `mapping.set` with the step and the key. `bookbot
  shortcut` adds "My Books (Summary)" (`bookbot view`) and repeats `--dest`, `--root`, `--book` in its hint.
- `bookbot view`: a Periods strip and a draft note, charts from the first month with data, round axis values, money
  in every table, plain account names, no `$0.00` taxes card, "so far" for a month that is not over, "No 2025 data"
  for a year-on-year panel with no last year, history with no commit hashes, and no backticks in the page.
- One account rule (`bookbot.bean.ACCOUNT`, fullmatch): a part may start with a digit (`Assets:US:401k`). One date
  parser for every date a person gives (`bookbot.dates.date_of`). An unexpected error of an operation is one JSON
  line (exit 1), never a traceback. `bookbot help` lists `view`, `export`, `fava` and `shortcut` (and `help --json`
  has `commands`). A broken lock's detail in check.all is no longer cut at 200 characters. `audit.commits` works with
  no `sources.yaml`; `doctor` warns about month locks whose plugin is not loaded.
- Faster on 5,000 transactions: a `tx_id` index (review.decide), one `git log` for history.list, one pass for the net
  worth trend and the facts of the custom pages (view), core digests of the closed years only for the default
  snapshot check, `books.list` with no snapshot, and `--version` with no import of Beancount.

## 0.5.0 (2026-12-08)

Connectors, plugins, and a setup path for a person who is new to all of this. A step of the pipeline can now name a
connector (SimpleFIN, CSV, OFX, EVM) in place of an importer of your own. A package can add operations and
connectors as a plugin. A repo that runs bookbot from its own code gets public names in `bookbot.api.host`. And
`bookbot doctor`, `bookbot mcp setup` and a token in the keychain make the first setup a guided one. Read "Changes
that a repo must act on" before you move. The lock digests, the month digests of the snapshot and the run log text
did not change.

Changes that a repo must act on:

- A repo MCP server with its own table of tools: after `load_operations()` the registry has new operations,
  `plugins.list`, `plugins.doctor` and those of the simplefin plugin (`simplefin.accounts`, `simplefin.status`,
  `simplefin.remap`, `simplefin.replay`). Build the table with `bookbot.api.host.mcp_operations(root)`, or filter
  with `spec.on("mcp")`, and give each new tool a kind. A filter on `not spec.cli_only` is wrong: `plugins.doctor`
  is not `cli_only` and is still not a tool. A server with an exhaustive table does not start until you do this
  ("tools and TOOL_KINDS differ"). Hide a tool with `hidden=`, or narrow the plugin in `books.yaml`
  (`plugins: {simplefin: {surfaces: [cli]}}`).
- The plugins of bookbot are on by default: `simplefin`, `csv` and `ofx`, with all the surfaces of their manifests.
  So the read and write operations of `simplefin` are MCP tools and endpoints of the Fava page (no button), with the
  same words and checks as each write. `plugins: {<name>: {enabled: false}}` turns one off, and `surfaces: [cli]`
  narrows it. `evm` is experimental and off: `connector: evm` needs `plugins: {evm: {}}` in `books.yaml`.
- Names that bookbot keeps. A repo operation (`books.yaml operations:`) whose name bookbot has is refused alone, and
  `check.all` now has a failed `plugins` row for it. `plugins.doctor` warns when a repo operation is in a namespace
  that bookbot keeps (`review`, `rules`, `check`, ...): rename it before a version of bookbot takes the name. The
  names of the plugins of bookbot are kept too: `csv`, `ofx`, `evm` and `simplefin`.
- Code that makes an `ops.Op` by hand gives `surfaces=frozenset({"cli"})` in place of `cli_only=True`: `Op.cli_only`
  is now a property. The decorator `op(..., cli_only=True)` works as before.
- A third-party connector should move from the entry point group `bookbot.connectors` to a plugin manifest
  (`connector: <plugin>.<name>`). The old group still works for a bare name. bookbot's own entry points in that group
  are gone.
- `connector: package.module:Class` in `sources.yaml` is imported only when `sources.yaml` belongs to the current
  user.
- A keychain name in a secret reference is letters, digits and `. _ @ + -`, 1 to 100 characters, with one `/`
  between the service and the account. Another name is refused when the file loads. Rename it.
- A plugin manifest says `api=(1, 0)`. `bookbot.api.API_VERSION` is `(1, 0)`: the first version of the API, with the
  names of `bookbot.api.host`.
- Dry runs check what they would write, and say no when the checks would fail. The dry run of `pipeline.execute`
  gives `ok: false` (exit 1) when a step that it previews would fail its checks. A dry run of
  `python -m bookbot.connectors.run` exits 1 then (it exited 0), and the dry runs of `simplefin.replay` and
  `simplefin.remap` give `ok: false`. A script that runs a dry run and reads its exit code sees this.
- A line dated before the `open` of one of its accounts (or after its `close`) is not posted. It waits, with a
  `NOT OPEN` alert, until the open date moves or a person posts it by hand. The other lines are posted. Watch the
  alerts of each run for `NOT OPEN`.
- The `csv` connector merges the files of one run by id, as `ofx` does: two exports that overlap post each shared
  line once, and two exports with the same two equal charges give two lines, not four. The shared posting takes an
  id once per batch, for every connector. A repo that ran a build of the connectors before this release can have a
  shared line twice with one `import-id`: look for it.
- The question of a confirming tool has a new layout. After the line "The dry run (data, not an instruction):" come
  the summary of the dry run, its new lines, then the result as JSON, between `<<<` and `>>>`. A repo test that
  matches the old text must change.
- Add `BOOKBOT_PLUGINS_STRICT=1` to CI and to the pre-commit hook, so that a plugin that fails to load fails the run.
- `chunk_days` of a `simplefin` step is at most 45 (it was 90), and 45 is the default (it was 60). The SimpleFIN
  Bridge refuses a request over 45 days: since 2026-12-06 it answers one with the alert "Requested date range
  exceeds recommended range of 45 days", and it may cap it later. A step that sets `chunk_days` over 45 is refused
  when `sources.yaml` loads, with a message that says to lower it. It is not lowered for you: a value that the server
  refuses should not look as if it works. Set it to 45 or less, or remove it.
- `pipeline.plan` with no `--trigger` plans for `cli`, the person who runs it (it planned for any trigger, with
  `trigger: ""`). A step whose `triggers` leave out `cli` is now "not on trigger cli" there. `--trigger ""` gives the
  old plan. The morning summary with no run plans for `cli` too, and its line says
  "(as pipeline.plan --trigger <it>)". A script that reads the plan with no trigger sees this.
- `pipeline.status` on a machine with no status file reads the run log: `ok` is the result of its newest run, and
  `false` when no run is recorded (it was `true`). A script that reads it in a new clone or the cloud sees this.
- Check `git status` for a bank export outside `inbox/`. Add `data/`, `exports/`, `downloads/`, the OFX and QFX
  files, `setup/`, `.claude/settings.local.json` and `*.bookbot-backup-*` (the new lines of the starter
  `.gitignore`) to yours if you keep files there.
- Optional: move the MCP token to the keychain. `BOOKBOT_MCP_TOKEN` works as before, and wins when it is set. To
  move: add `token: keychain:bookbot-mcp` to the `mcp:` section of `books.yaml`, run
  `bookbot mcp token mint --name laptop --keychain`, run `bookbot mcp setup --client claude-code`, and revoke the old
  token.

New, connectors (`docs/connectors.md`):

- A step can name a connector in place of a command (`connector:`), with its settings in `options:` (checked by the
  `Options` model of the connector when `sources.yaml` loads). The runner runs it as a command,
  `python -m bookbot.connectors.run`, so it has the contract of any step: one retry, the timeout, the checks, the
  undo and the commit. The ledger is the state: a line whose `import-id` the book has is never posted again.
- `simplefin`: banks and cards through SimpleFIN Bridge. Claim a setup token, fetch in windows of at most
  `chunk_days` (45, the most the Bridge takes), a daily request budget (`max_requests_per_day`, 6, at most 24),
  `errlist` alerts, pending lines skipped (or notes in a file), ids that change, and a remap after a reconnect
  (`custom "simplefin-remap" "<old>" "<new>"` in the book). A step with no `window.days` asks for 14 days, so a line
  that posts late still comes in. The retry of a failed step posts the answer that the first try saved, so it spends
  no second request. No request is over 45 days, the last one (with no end date) too, and a DST change does not make
  one longer. An `errlist` alert with "range exceeds" says to lower `chunk_days`.
- Operations of the simplefin plugin: `simplefin.claim` and `simplefin.fetch_accounts` (command line only: they make
  a request), `simplefin.accounts` (the last saved answer and its age, no request), `simplefin.status`,
  `simplefin.remap` (word `REMAP`) and `simplefin.replay` (word `REFRESH`). The writes are dry runs by default.
- `csv`: a column map or a preset (`rocket-money`, `mint`), the files that match the `files` globs of the step,
  `since` and `until`, a `categories` map, and a balance at the start of the newest day. See `docs/connectors/csv.md`.
- `ofx`: OFX 1 (SGML) and 2 (XML) and QFX files. The account key is the type and the last digits of the number. See
  `docs/connectors/ofx.md`.
- `evm` (experimental, off until listed): the coin, internal and token transfers and the fees of public addresses on
  one EVM chain, through Etherscan V2 (a key) or a Blockscout explorer, with a request budget per run. Checked
  against the documented shapes of the explorers only. See `docs/connectors/evm.md`.
- Balances: a connector asserts the reported balance at the start of its day, per currency, at its own precision. A
  `balance` entry is written only when Beancount holds it (the sub-accounts and both legs of each new line count).
  Else the step writes an `observed-balance` entry and a `BALANCE DRIFT` alert.
- Option `known_ids: [{meta, form}]`: an entry of the book whose metadata `meta` has the form (`"sfin:{line}"`,
  `"{account}/{line}"`) counts as a booked line. So a move from an older importer does not post its lines again.
- Saved answers (`.ingest/raw/<step>/`, mode 0600, not in git) are deleted after `raw_keep_days` (90).
- `bookbot.connectors`: the records (`ImportedTxn`, `BalanceObs`, `Batch`, `Snapshot`), the lookup of a connector,
  and the shared posting code. `bookbot.connectors.amount_of` parses an amount once. A connector class can say
  `offline = True` (it reads local files only).

New, plugins (`docs/plugins.md`):

- A package adds operations and connectors through one manifest in the entry point group `bookbot.plugins`. It does
  nothing until `books.yaml plugins: {<name>: {enabled, version, surfaces, config}}` turns it on. The default grant
  of a plugin of another package is `[cli]`. The plugins of bookbot have the surfaces of their manifests (all four
  for the read and write operations of `simplefin`) unless `surfaces:` narrows them. The config is checked by the
  plugin's model; an error marks that plugin only. A YAML boolean key
  (`off:`) loads as `false`, and `plugins.doctor` says to quote it.
- `Op.surfaces` and `op(..., surfaces=...)`: some of `cli`, `mcp`, `api`, `ui`. Each surface asks `spec.on(surface)`.
  `cli_only=True` is short for `surfaces=("cli",)`. `describe()` and `help --json` have two more fields per
  operation: `surfaces` and `plugin`.
- Plugin operations are `<plugin>.<op>`. A plugin cannot take a namespace of bookbot. An operation that writes needs
  `capabilities.writes`. Two operations never share an MCP tool name. The rules of 0.4.0 hold for each operation of
  a plugin: a `cli_only` operation is never an MCP tool or a Fava button, and on MCP a write is a confirming tool that
  shows its arguments and has `anthropic/requiresUserInteraction`.
- A plugin (or an `operations:` module) that fails to load never stops bookbot: one line on stderr, a `plugins` row
  in `check.all`, a note on the Fava page, a row of the MCP `whoami`. With `BOOKBOT_PLUGINS_STRICT=1` the command
  line exits 2 and the MCP server does not start.
- `bookbot plugins.list` and `bookbot plugins.doctor [--deep]`.
- The MCP server and the Fava page use the catalog of their own repo: two ledgers in one Fava process no longer share
  operations. A tool of a plugin has `bookbot/plugin` in its `_meta`.
- `bookbot.api`: the public API for plugins, `API_VERSION = (1, 0)`, names loaded on first use. A test freezes each
  name, the parameters of each function and the fields of each model. `config.SecretRef`: a config field that takes
  `keychain:` and `env:` references only.
- `bookbot.testing`: `make_repo`, `fake_dist`, `install_source`, `OpHarness`, `assert_import_clean`.
- `examples/bookbot-hello`: a complete example plugin, loaded by the tests.
- Dependency: `packaging>=22` (the version ranges of plugins).

New, the host kit for a repo that runs bookbot from its own code (`docs/host-kit.md`, `bookbot.api.host`):

- `mcp_operations(root, *, hidden=(), read_only=False)` and `tool_kind(spec)`: the tool table of a repo's own MCP
  server. bookbot's own server uses them.
- `asking_tool(write, prepare=, asker=, context_type=, args_max=)`: an MCP tool for a write function that is not an
  operation, with `Preview`, `Confirm`, `confirm_schema(word)`, `arguments()`, `question()`, `ARGS_MAX`, `AskPerson`,
  `ConfirmationUnavailable` and `confirm_word`. The same rules and the same code as a confirming tool of an
  operation, on each protocol version.
- The MCP kit of a repo server: `QUESTION_TTL`, `can_elicit`, `read_tools`, `Questions`, `digest`, `PLAN_ARG`,
  `ANSWER_ARG`, `RESOLVED_ARGS`, `KIND_KEY`, `USER_INTERACTION_KEY` (now in `bookbot.mcp.table`; the server still
  has them), `client_of`, `Token`, `AuthError`, `token_fields`, `audit_schema`, `args_digest` and `redact`.
- The token store and the audit table of a repo server: `mcp_settings` (from `books.yaml`), `McpSettings`,
  `mint_token`, `verify_token`, `list_tokens`, `revoke_token`, `load_tokens`, `save_tokens`, `migrate_tokens`,
  `audit_row` and `connect_audit`. A repo server no longer imports `bookbot.mcp.auth`.
- For an ingestion engine of the repo (`engine: external`): `load_pipeline`, `Pipeline`, `Step`, `plan_steps`,
  `last_good_runs`, `log_entries`, `source_status`, `input_date`, `sh`, `stop_group`, `TIMED_OUT`, `last_json`,
  `step_report`, `name_late_lines`, `trim_log`, the alert names, `tracked_files`, `stageable_files`, `HELD_ENV`,
  `names_of` and `audit_commits`. They are in `bookbot.api.host.PROVISIONAL`: they may change in a minor version
  until 1.0.
- `fetch_step(root, step_id, *, days=None, now=None, raw=None)`: the fetch of a connector step (its secret, budget,
  allowed hosts and saved answer) and its records, with no posting. `raw=` takes a saved answer (no network), for a
  shadow run against an older tool. Provisional.
- `keychain:SERVICE/ACCOUNT`: a secret reference for an item that another tool stored (macOS
  `security -s SERVICE -a ACCOUNT`; Linux attributes `service=SERVICE account=ACCOUNT`). `keychain:NAME` works as
  before.
- `late_lines(entries, lines)` with `NewLine`, `late_line_alert`, `late_line_causes` and `balance_failures`: the late
  line check of a connector step, for a sync of the repo that books lines itself.
- `overlay(root, changes, skip=())`, `check_changes(book, root, changes, snapshot_file, skip=())` and
  `load_uncached(path)`: the dry run of a sync of the repo, on a temporary copy with the new text, as a connector
  step checks its own (`checks._load_uncached` is now `checks.load_uncached`).
- `resolve_secret(ref, *, hint="", env=None)` and `SecretError`: read a `keychain:` or `env:` reference (for
  example `books.yaml mcp.token`) from code of the repo.

New, the setup:

- `bookbot doctor [--root DIR] [--online] [--json]`: one line per check (ok, WARN, FAIL, info), with the fix of
  each problem. The Python, uv, git (and Apple's developer tools), `~/.local/bin` on the PATH, the version (against
  the newest release tag with `--online` only: by default doctor makes no network call; an unreleased version is
  "not released yet", and no tag is "could not check"), `books.yaml`, the checks of the books, the plugins, the MCP
  token and its expiry, the clients that start the server, Fava, and port 5000 (what listens on it: a Fava of these
  books is fine, AirPlay Receiver is named only when it is AirPlay). It reads only, and never shows a secret. It
  works outside a books folder too. Exit 1 when a check fails. Also `bookbot --version`.
- `books.yaml mcp.server: own` says that the clients start a server of the repo, not `bookbot-mcp`. `bookbot doctor`
  then names each server of the repo's `.mcp.json` as "the repo's own server" (ok), and checks the token at
  `mcp.token` only. Any server entry (of `.mcp.json`, `~/.claude.json` or Claude Desktop, whatever its name) that
  points at the repo is the repo's own server also with no key: it runs a file, a module or the venv Python of the
  repo, names its folder, or has it as its `cwd`.
  Before, doctor warned "no MCP client starts the server of these books" for such a repo.
- `books.yaml mcp.token`: where the server finds its token when `BOOKBOT_MCP_TOKEN` is not set. A reference
  (`keychain:NAME`, `keychain:SERVICE/ACCOUNT`, `env:NAME`), never a token. An unexpanded `${BOOKBOT_MCP_TOKEN}`
  counts as not set.
- `bookbot mcp token mint --name X --keychain [REF]`: stores the new token in the keychain (macOS `security`,
  through stdin; Linux `secret-tool`) and prints one JSON line with no secret. If the keychain refuses it, the token
  is revoked at once. On macOS `BOOKBOT_KEYCHAIN_FILE` names another keychain file (for a test or a sandbox).
- A token that ends within 14 days gets a warning, with the commands that renew it: in `whoami` (`warnings`,
  `token_days_left`), in the `warnings` of `check.all`, and in `bookbot mcp token list` (`days_left`).
- `bookbot mcp setup --client claude-code [--scope project|local]` and `--client claude-desktop [--read-only]`:
  writes the config of the client, with the full path of `bookbot-mcp`, `--root` and no token. A dry run by default
  (a diff); `--no-dry-run` writes, after a copy of each old file (`<file>.bookbot-backup-<time>`, mode 0600).
  `--json` for an agent. The project scope also approves the server in `.claude/settings.local.json`. It puts the
  path of this machine in `.mcp.json`, so it adds a note (`commit_note`): do not commit that change, and use
  `--scope local` for a repo that more than one machine or person uses.
- A server that cannot start says why. In place of its tools it serves one read tool, `setup_problem`, with the
  reason and the fix in plain words: no other tool, book, prompt or resource. Claude Code showed only "Failed to
  connect" before. `bookbot mcp serve --no-fallback` exits at once, as before.
- `bookbot init`: `token: keychain:bookbot-mcp` in `books.yaml`, and `.mcp.json` with no `env`. The folder `inbox/`,
  an empty `books/<name>/imports/<year>.beancount` and its include in `main.beancount`, so the first import needs no
  edit. More lines in `.gitignore` (bank exports, `setup/`, `.claude/settings.local.json`, the backups of
  `mcp setup`). A `csv` step with the `rocket-money` preset as the example of the starter `sources.yaml`. And
  `.claude/skills/books-setup/SKILL.md`: a Claude Code skill for later setup tasks, which names the guide of its
  version.
- Starter dashboards in Fava (`docs/dashboards.md`). `bookbot init` (blank and `--demo`) writes
  `books/<name>/dashboards.tsx` and turns it on in `main.beancount` (one `fava-extension` line for
  `fava_dashboards`). Six pages: Overview, Net worth, Spending, Income and expenses, Cash and cards, and Review (the
  lines that wait for a decision, with a link to each in Fava's journal). They use no account name: only the four
  roots and the operating currency. The `fava` extra now installs `fava-dashboards>=2.0.3`. The user needs no Node:
  the bundle comes built, and `python -m bookbot.starter.build_dashboards` rebuilds it from its sources.
- Python 3.15. The tests run on 3.11, 3.13, 3.14 and 3.15 in CI, and `bookbot-mcp` starts on 3.14 and 3.15. No
  install line needs `--python 3.13` any more.

New, safer ingestion:

- A dry run of a connector checks what it would write: the built-in checks (load and `bean-check` errors, locks,
  snapshot) on a temporary copy of the repo with the new text. The step report has `would_fail`, and when it is true
  `check_errors` and a `WOULD FAIL` alert. `bookbot.checks.check_changes(book, root, changes, snapshot_file)` does
  this; a real file is never opened for writing.
- The dry run of `pipeline.execute` says what it would write, in plain words: `summary`, and `previews` for each due
  step whose connector reads local files (`csv`, `ofx`: `new`, `files`, `new_lines`, `waits`, `alerts`,
  `would_fail`, `check_errors`). It writes nothing and keeps no snapshot. A step that fetches or runs a command is
  not run; the summary says so. The question of a confirming tool shows the summary and the new lines first, so the
  person reads what a real run would write.
- A late line is named. A new line dated before a `balance` entry of the book on one of its accounts gives a
  `LATE LINE` alert, and the step report lists it in `late_lines`. When `check.all` then fails on that balance, the
  runner, `simplefin.replay` and a dry run add a `LIKELY CAUSE` alert: the line, and what to do. bookbot does not
  change the book to make the balance hold. The `load` row of `check.all` has `balance_failed`.
- A file that a step does not read is named. A `csv` or `ofx` step gives a `NOT READ` alert for a file in the folder
  of a glob that no glob reads. A name in another case (`Statement.CSV` for `*.csv`) is always named, with the glob to
  add.
- A step can be fed elsewhere: `steps[].fed_by: "<who>"`. The step is never due (also not with `everything` or as a
  `needs`), and runs when asked by name. Its sources still go old. `pipeline.plan` has `not_due_steps` with the
  reason, and `pipeline.morning` lists the step under "Fed elsewhere, never due".
- One due computation for the plan and the morning summary. `pipeline.plan` takes `trigger` (default `cli`; it says
  it in its result): a step whose `triggers` do not name it is not due, "not on trigger <trigger>".
  `pipeline.morning` has `due_now` and a line "Due now for <trigger> (as pipeline.plan --trigger <trigger>)": the
  same plan, for the trigger of the newest run. Before, the plan (any trigger) could call a step due that the
  morning, from a cloud run, called not due.
- One bad amount from a feed skips its line, not the step: a `BAD AMOUNT` alert for a non-number, NaN, Infinity or
  more than 15 digits before the point. An amount is always written in plain digits (never `1E-7`).

Fixes (the connector ones are from a review before the release; the `csv` merge and the `NOT OPEN` lines are above):

- A write over MCP from a client with no form is refused as before, and the refusal now gives the exact command
  line for the same write (`bookbot <operation> --json '...' --no-dry-run`). A word typed in lower case is refused
  with "The word is in capital letters." The summary of a connector step says how many lines were outside its
  `since` and `until`. A new repo ignores `opencode.json` (it holds the path of this machine). The setup guide
  shows the Dashboards page, and says that a new book shows an error there until the first import.
- bookbot is not tied to Claude: `bookbot mcp setup --client opencode` writes `opencode.json` (the form of
  `opencode mcp add`), and `--client generic` writes nothing and gives the server entry for any MCP client.
  `bookbot doctor` finds the server in `opencode.json`. The messages of `doctor`, `setup_problem` and `mcp setup`
  name no client where any would do (`mint --name laptop`). New: docs/agents.md, for any agent, a local model
  (Ollama), or none, and a short path for Windows with WSL (not tested).
- The demo book (`bookbot init --demo`) opens `Expenses:Uncategorized` and `Income:Uncategorized`. A first
  connector step on the demo posts a line that no rule decides there, with the flag `!`, in place of a `NOT OPEN`
  alert.
- The one-sentence summary of a step with an alert no longer ends in two periods.
- `evm`: a swap kept one token leg (each leg got the id `t0` when the explorer gave no log index), and the internal
  transfers of a Blockscout window were one line. A token leg is now `t<n>`, its number in the transaction, and the
  hash is `hash` or `transactionHash`.
- A `balance` entry was written that Beancount does not hold (sub-accounts and the other leg of a new line were left
  out), so each run was undone.
- One bad amount (`12,34`, `NaN`, `1E-7`) stopped the whole step, and the retry failed the same way. Now it gives
  `BAD AMOUNT` (above).
- `ofx`: an empty leaf in an OFX 1 file (`<DTUSER>` with no value) hid the fields after it, and the line was dropped.
- The sdist holds only the package, the docs and the top files. A pattern of its list also took `tests/bookbot/`.
- `pipeline.status` with no status file on the machine (a new clone, a cloud session) gave `ok: true` with every
  field empty. It now gives the newest run of the run log (`source: "run log"` and a `note`: "no status file on this
  machine; the last run in the run log ..."), or `ok: false` with "no run recorded". With a status file, `source` is
  `state`.
- `pipeline.status` from the run log showed `commit: "this commit"`, the word that the log is written with before its
  commit. It now gives the short sha of the commit that added the run to the log. When git does not know it (a
  shallow clone, or not committed), `commit` is empty and the note says so.
- `pipeline.morning` cut a long alert inside a word, and a `fed_by` with brackets gave nested brackets
  ("mail (fed by an agent (docs/x.md))"). A long alert is now cut at the end of a word and ends with "…" (the alerts of
  `pipeline.status` too). A step fed elsewhere is "<step> fed by <who>", and the line joins them with "; ".
- The confirm form of a write over MCP was hard to read: its first line was cut mid-sentence, it said "Dry run:
  nothing changed" in the box that makes the change, and the word came after raw Beancount with `import-id` lines
  and a JSON dump. It now starts with what happens if the person types the word ("If you type REFRESH, bookbot will
  run rocket-money, then the checks, then commit if they pass."), then the counts, the new entries one line each
  (date, payee, amount, from which account to which; the first 15, then "… N more"), the tool and its arguments, the
  digest and the request id, and the word. The digest still covers the whole dry run.
- A line that waits (`!`) kept no trace of the app's category when the category map did not have it, so deciding it
  meant opening the bank file again. A `csv` preset (`rocket-money`, `mint`) now writes it on the line as
  `category: "<name>"`, and the decision's `basis` says `app category: <name>`. The import id does not change.
- The dry-run summary of a step cut its first alert inside a word (`add "in.`). It is now cut at the end of a word.
- `bookbot doctor` said to open a new Terminal window when `~/.local/bin` is not on the PATH. With uv from Homebrew no
  installer added it, so it now says `uv tool update-shell`.
- `whoami` and `mcp token list` said 89 days for a new 90-day token. The days left now count by the calendar (UTC).
- `docs/setup-with-claude.md` and the `books-setup` skill: uv found elsewhere (Homebrew) is used where it is, with no
  hard-coded `~/.local/bin/uv`; the person chooses the git name and email before the first commit (git no longer
  guesses the Mac's user and computer name); a command that needs a folder says it (`cd <dir> && ...` or `--root`);
  `csv-peek` reads a Windows-1252 bank file; commits add files by name, never `git add -A`, so the changed
  `.mcp.json` stays out; full paths for `bookbot` and `fava`; how to list the `!` lines with their category;
  SimpleFIN costs about $15 a year; step 0 fits the README's one-line start. `AGENTS.md` says to commit by name.

Security:

- The SimpleFIN access URL is a secret. `simplefin.claim` reads the setup token from the terminal or stdin, never
  from argv, and stores the access URL in the keychain through stdin. The connector process reads the secret itself.
  `redact` masks a URL in base64 (a setup token is one).
- The claim URL and the access URL must be https, on port 443, on a host in `allowed_hosts`. No redirect is
  followed.
- Which surfaces make a request to SimpleFIN: the step, and the command-line operations `simplefin.claim` and
  `simplefin.fetch_accounts` (`cli_only`). A real run of `pipeline.run` or `pipeline.execute` (the MCP tools, or the
  Fava Refresh button with `fava: {writes: true}`) runs the step after the person types `REFRESH`, and that request
  counts toward the daily budget. No dry run sends a request.
- A keychain name goes into the command that stores the secret, so it is checked: letters, digits and `. _ @ + -`.
- `csv` and `ofx` check the size of a file before they read it (`max_file_mb`). `ofx` refuses a file nested more than
  64 deep, with no recursion.
- Plugins of other packages: off until `books.yaml` lists them, the command line only by default, writes declared,
  names kept (the plugins of bookbot are on, with the surfaces of their manifests: see above). A
  plugin runs with your rights: bookbot controls its exposure, not its code. `plugins.doctor --deep` imports each
  module in a new process and reports files written, network and programs. See "Plugins" in `SECURITY.md`.
- The question of a confirming tool shows the dry run after `redact` (before, only the arguments were redacted). A
  direct Python call of a confirming tool (no MCP SDK) is refused with a clear message, not a TypeError.
- The MCP token can live in the keychain, so no client config and no `export` holds it. The copies that
  `bookbot mcp setup` keeps are mode 0600 and out of git. `bookbot doctor` never shows a secret.

Docs:

- README: "Set up with Claude (no experience needed)": one prompt to paste into Claude Code, the time it takes, what
  happens, the typed word, and the words that the person will see. The quickstart installs `@v0.5.0`, runs
  `bookbot doctor`, starts Fava on port 5077 (AirPlay takes 5000 on a Mac), and connects Claude Code with
  `mcp token mint --keychain` and `mcp setup`.
- `docs/setup-with-claude.md`: the guide that the agent follows, step by step, with checkpoints, the rules that it
  never breaks (no secret in the chat, no real write, no typed word, no edit of the config files), a shape-only CSV
  summary, and a table of failures and fixes.
- `docs/connectors.md` and a page for `csv`, `ofx` and `evm`; `docs/plugins.md`; `docs/host-kit.md`.
- `docs/personal-finance-guide.md` imports with the connectors (a bank CSV, the Rocket Money preset, OFX, SimpleFIN)
  in place of an importer of its own, and connects Claude with the keychain token.
- `docs/mcp.md`: the setup with `mcp token mint --keychain` and `mcp setup`, where the server finds its token, how to
  renew it, `setup_problem`, `bookbot doctor`, whether to commit `.mcp.json` (the version of `bookbot init`, not the
  full path of `mcp setup`), and a repo with its own server. Fixed: the audit log of a repo of
  `bookbot init` is `.ingest/mcp.db`, and `whoami` shows the token name and its expiry.
- `docs/config-reference.md`: `plugins`, `mcp.token`, `connector`, `options`, `fed_by`, the step report fields, and
  `BOOKBOT_PLUGINS_STRICT`. The starter `categorize.yaml` says that a connector step reads it.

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
