# Configuration reference

This page gives each key of `books.yaml` and `sources.yaml`, as bookbot 0.8 reads them. Keys added in 0.5 or later
are noted. The source of truth is the pydantic models in `bookbot/config.py` and `bookbot/pipeline/sources.py`. If
this page and the code do not agree, the code is right: please report the difference.

Both files are code. They name commands that bookbot runs and modules that it imports. Review a change of them as a
change of code. See `SECURITY.md`.

How to read the tables:

- **Type**: the YAML type. `list[str]` is a YAML list of strings. `map` is a YAML mapping.
- **Default**: the value when the key is not there. "required" means that the file does not load without it.
- **Used by**: the part of bookbot that reads the key. "accessor only" means that bookbot itself reads nothing: it
  gives the value to the code of your repo through a method (for example `book.account("review")`).
- Each path is relative to the repo root (the folder with `books.yaml`).

## How a file is checked

- `books.yaml`: every section is strict, including the top level (0.8). An unknown key at the top level or inside
  `books.<id>`, `owner`, `mcp`, `checks`, `tasks`, `names`, `fava`, `hosting` or `provenance` stops the load with a
  `ConfigError`.
- A bad `books.yaml` (bad YAML, an unknown key, a value of the wrong type) is a `ConfigError`. The command line
  prints one JSON line and exits with 2:

  ```
  {"ok": false, "error": "/path/to/books.yaml: books.personal.mian: Extra inputs are not permitted"}
  ```

  The Bookbot page of Fava shows the same error, and the other pages of Fava still work.
- `id` or `root` in a book stops the load with a Python traceback (`TypeError`). bookbot sets them: do not give them.
- `sources.yaml`: each level is strict, the top level too. An error is a `ConfigError` too: one JSON line that
  names the file and each key, and exit 2. The options of a connector step are checked when the file loads.
- bookbot reads `books.yaml` one time for each process. Restart Fava and the MCP server after you change it.

---

## books.yaml

`bookbot init` writes a `books.yaml` with one book, `owner`, `mcp`, `names` and `fava`, and with `checks` and
`tasks` in comments.

### Top level

| Key | Type | Default | Used by | Meaning |
|---|---|---|---|---|
| `books` | map: book id -> [book](#booksid) | required (an empty map loads) | each operation | The books of the repo. The id is the key (for example `personal`). |
| `owner` | [owner](#owner) | none | the MCP server | The person who owns the books. The MCP server needs it. |
| `mcp` | [mcp](#mcp) | none | the MCP server | The token store and the audit log of the MCP server. |
| `checks` | list of [check](#checks) | `[]` | `check.all` | Commands that `check.all` runs after the built-in checks. |
| `operations` | `list[str]` | `[]` | each surface | Python modules of the repo that register operations (`@op`). bookbot imports them from the repo root. |
| `plugins` | map: plugin name -> [plugin](#pluginsname) | `{}` | each surface | 0.5. The installed plugins that this repo turns on (`docs/plugins.md`). A plugin that is not listed is never imported, except the plugins of bookbot that are on by default (`simplefin`, `csv`, `ofx`, `qif`); `evm` and `prices` are opt-in. |
| `tasks` | list of [task](#tasks) | `[]` | `task.list`, `task.run` | Named commands of the repo. |
| `names` | [names](#names) | the defaults below | the ledger lock, the runner, the snapshot, the year lock | Names and paths that a repo may change. |
| `fava` | [fava](#fava) | `{writes: false, compact_sidebar: true}` | the Bookbot page and Fava UI | The settings of the Bookbot Fava extension. |
| `hosting` | [hosting](#hosting) | `{mode: local}` | `bookbot serve`, `bookbot mcp serve --http`, `bookbot.auth` | 0.8. Optional cloud hosting settings (`cloudflare-access` mode, origins, Access JWT, `users.yaml`). |
| `facts` | map: `str` -> `str` | `{}` | accessor only (`BookSet.fact(name)`) | Public facts that the code of the repo needs (a key id, a first invoice number). Not secrets. |

### plugins.NAME

0.5. One entry of `plugins:`. See `docs/plugins.md`.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | `bool` | `true` | `false`: listed, but never imported. It also turns off a plugin of bookbot. |
| `version` | `str` | `""` (any) | A range of the package version, for example `">=0.3,<0.4"`. |
| `surfaces` | `list` of `cli`, `mcp`, `api`, `ui` | `[cli]`; a plugin of bookbot: the surfaces of its manifest | The surfaces that this repo grants. An operation runs on a surface when it, the manifest and this grant all allow it. |
| `config` | map | `{}` | The settings of the plugin, checked by its own model. A secret is a reference (`keychain:`/`env:`). |

Quote a name that YAML reads as a boolean (`'off': {}`). `repo` is the name of the `operations:` modules: it takes
no entry.

### books.ID

One book is one main Beancount file: one person or one legal entity.

| Key | Type | Default | Required | Used by | Meaning |
|---|---|---|---|---|---|
| `main` | path | - | yes | each check, the snapshot, `periods.lock`, `report.determinism` | The main file of the book. |
| `ledger_dir` | path | - | yes | accessor only (`book.ledger_path`) | The folder of the ledger files. |
| `entity` | `str` | the book id | no | `books.list` | A display name. |
| `locks` | path | `""` (no locks) | no | `periods.lock`, `periods.list`, `books.list` | The locks file. The fingerprints are in `locks/<period>.txt` next to it. `periods.lock` refuses a book with no `locks`. |
| `accounts` | map: role -> account | `{}` | no | accessor only (`book.account(role)`, `book.require_accounts(...)`) | Accounts that the code of the repo asks for by role (for example `uncategorized`). A missing role is an error when code asks for it. |
| `rules` | `list[path]` | `[]` | no | accessor only (`book.rules_paths`) | The rule files of the book. bookbot does not read them: the code of the repo loads them with `bookbot.rules.load_yaml`. |
| `dirs` | map: name -> path | `{}` | no | accessor only (`book.dir(name)`) | Named folders of the book. |
| `files` | map: name -> path | `{}` | no | accessor only (`book.file(name)`) | Named config files of the book. |
| `provenance` | [provenance](#provenance) | the defaults below | no | `report.determinism` | How an entry says who decided it. |

### provenance

`report.determinism` sorts each transaction of a year into one kind. A transaction with the flag `!` is `waiting`.
Else it is `decided` if it has one of `decision_keys`, or its `rule_key` value is in `decided_rules`. Else it is
`other` if it has no `rule_key`. Else it is `learned` if its rule value is in `learned_rules`, or `rule`.
share = (rule + learned) / (rule + learned + decided + waiting).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `rule_key` | `str` | `rule` | The metadata key that names the rule that posted the entry. |
| `decided_rules` | `list[str]` | `[]` | Rule values that mean "a person decided this line". |
| `learned_rules` | `list[str]` | `[]` | Rule values that mean "posted from earlier decisions". |
| `decision_keys` | `list[str]` | `[]` | Metadata keys that record a decision of a person (for example `decided`). `review.decide` and the other edits write the first one. It cannot be a key that says where a line came from (`import-id`, `bank-payee`, `cash-key`, `rule`, ...): such an edit is refused. |

### owner

The MCP server needs `owner` and `mcp`. The audit log records `name <email>` as the caller.

| Key | Type | Default | Required |
|---|---|---|---|
| `name` | `str` | - | yes |
| `email` | `str` | - | yes |

### mcp

| Key | Type | Default | Required | Meaning |
|---|---|---|---|---|
| `token_prefix` | `str` | - | yes | A token looks like `<token_prefix>_<id>_<secret>`. A letter, then up to 31 letters or digits: no `_`, `-` or space. |
| `tokens_file` | path | - | yes | The token store (YAML). It holds a sha256 of each secret, never a secret. You can commit it. |
| `audit_db` | path | - | yes | The audit log (SQLite, insert-only). Keep it out of git. `bookbot init` puts it in `.ingest/`. |
| `require_token` | `bool` | `true` | no | `false`: `bookbot mcp serve` also starts with no token (the audit log then has the token id `none`). A token that is given is still checked. Only `books.yaml` can turn the token off. **Warning:** with `bookbot mcp serve --http` in `local` mode, `require_token: false` grants `owner` access to every book to any process that can reach the port. See `mcp.md`. |
| `token` | `str` | - | no | 0.5. Where the server finds its token when the env variable `BOOKBOT_MCP_TOKEN` is not set: a reference, never the token. `keychain:NAME` (macOS: service NAME, account `bookbot`; Linux: `secret-tool`, service `bookbot`, name NAME), `keychain:SERVICE/ACCOUNT`, `env:NAME`, or `file:/path/to/secret` (0.8). When `BOOKBOT_HOSTED=1` or Linux `secret-tool` is absent, `keychain:` falls back deterministically to `BOOKBOT_SECRET_<UPPER_SLUG>`, `BOOKBOT_SECRET_<ACCOUNT>`, or `<ACCOUNT>`. `bookbot init` writes `keychain:bookbot-mcp`. `bookbot mcp token mint --name X --keychain` stores a new token there and prints no secret. |
| `server` | `bookbot` or `own` | `bookbot` | no | 0.5. `own`: the clients start a server of the repo (built on `bookbot.api.host`), not `bookbot-mcp`. Only `bookbot doctor` reads it: a client that starts another command is then fine, and the token row checks the reference in `token` (not `BOOKBOT_MCP_TOKEN`). See "A repo with its own MCP server" in `mcp.md`. |
| `config_file` | path | none | no | Server settings of the repo. bookbot does not read it. |

### checks

`check.all` runs each command from the repo root, after the built-in checks (load, locks, snapshot). Exit code 0
passes. The last output line is the detail. If that line is a JSON object, the result also has it as `data`. Each
command has 300 seconds. `bookbot check.all --no-commands` skips them.

| Key | Type | Default | Required | Meaning |
|---|---|---|---|---|
| `id` | `str` | - | yes | The name in the result. |
| `run` | `list[str]` | - | yes | The command, as a list (no shell). |
| `books` | `list[str]` | `[]` (all books) | no | Run it only when one of these books is checked. bookbot does not check that the ids exist. |

### tasks

| Key | Type | Default | Required | Meaning |
|---|---|---|---|---|
| `id` | `str` | - | yes | The name (`bookbot task.run --name ID`). |
| `run` | `list[str]` | - | yes | The command, run from the repo root. |
| `help` | `str` | - | yes | One line for `task.list` and the Fava page. |
| `writes` | `bool` | `false` | no | `true`: the task changes files, so it runs only with `--no-dry-run` (and the word `RUN` on MCP, the API and the page). |
| `timeout` | `int` (seconds) | `900` | no | |

Do not make a task for a command that fetches data, sends a message or moves money. `task.run` is an operation that
writes, on each surface.

### names

Each default is the value of a repo in use. Change one only if your repo uses another name.

| Key | Type | Default | Used by | Meaning |
|---|---|---|---|---|
| `lock_dir` | path | `.ingest` | the ledger lock | The folder of the lock file. Keep it out of git. |
| `lock_file` | `str` | `ledger.lock` | the ledger lock | |
| `result_prefix` | `str` | `REFRESH RESULT:` | the runner, `schedule.render` | The start of the last line of a refresh. A scheduler or a routine reads it. |
| `snapshot_file` | path | `tests/snapshots/books.json` | `check.all`, `snapshot.check`, `snapshot.write` | The digests of the closed years and months. `bookbot init` sets `books/snapshot.json`. |
| `year_relock_command` | `str` | `""` | the year-lock plugin | The command that the error of a broken year lock shows, with `{year}`. Empty: a general text. `bookbot init` sets a `bookbot periods.lock ... --relock` command. |
| `held_env_legacy` | `list[str]` | `[]` | the ledger lock | Older names of `BOOKBOT_LEDGER_LOCK_HELD`, for a repo that used another name. |

### fava

| Key | Type | Default | Meaning |
|---|---|---|---|
| `writes` | `bool` | `false` | `true`: a button or an API call may run a real write, with the word of the operation. `false`: dry runs only. `BOOKBOT_FAVA_WRITES=0` turns writes off for one Fava process, whatever this says. |
| `compact_sidebar` | `bool` | `true` | 0.8.1. `true`: collapse Fava's sidebar into its `☰` drawer at `<=1100px` with a single-row header down to `700px` and auto-close on navigation. `false`: keep Fava's default breakpoint (`<=767px`). |

### hosting

0.8. Optional cloud hosting settings (`books.yaml` `hosting:`). Defaults keep local mode unchanged. See `host-kit.md`.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `mode` | `local` or `cloudflare-access` | `local` | `local`: loopback-only behavior. `cloudflare-access`: verify Access JWTs and enforce `users.yaml` RBAC. |
| `public_ui_origin` | `str` | `""` | Public HTTPS origin of the web gateway (for example `https://books.example.com`). Must be set behind Cloudflare Access so the public `Host` header is in the trusted host list. |
| `public_mcp_origin` | `str` | `""` | Public HTTPS origin of the HTTP MCP server (for example `https://mcp.example.com`). Must be set behind Cloudflare Access so the public `Host` header is in the trusted host list. |
| `bind_host` | `str` | `127.0.0.1` | Bind host for `bookbot serve` and `bookbot mcp serve --http`. |
| `access` | [hosting.access](#hostingaccess) | none | Required when `mode` is `cloudflare-access`. |
| `users_file` | path | `""` | Path to `users.yaml` mapping `email` or `common_name` to `roles` and `entities`. |

### hosting.access

0.8. Cloudflare Access JWT verification settings (`books.yaml` `hosting.access:`).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `team_domain` | `str` | `""` | Bare hostname of the Cloudflare Access team (for example `acme.cloudflareaccess.com`). |
| `ui_aud` | `str` | `""` | Application Audience (AUD) tag for the web UI. Must differ from `mcp_aud`. |
| `mcp_aud` | `str` | `""` | Application Audience (AUD) tag for the HTTP MCP endpoint. Startup is refused if equal to `ui_aud`. |
| `certs_url` | `str` | `""` | Optional override for `https://<team_domain>/cdn-cgi/access/certs`. |
| `certs_ttl_seconds` | `int` | `3600` | JWKS cache TTL in seconds (`30` to `86400`). |
| `leeway_seconds` | `int` | `60` | Clock skew leeway in seconds (`0` to `300`). |

---

## sources.yaml

The refresh pipeline. `bookbot init` writes one with no step and no source, and an example of each in comments. Only
`pipeline.*`, `schedule.render` and `audit.commits` read it. With no file they return
`{"ok": false, "error": "no sources.yaml in ..."}` and exit with 2.

### Top level

| Key | Type | Default | Meaning |
|---|---|---|---|
| `pipeline` | [pipeline](#pipeline) | the defaults below | The settings of a run. |
| `steps` | list of [step](#steps) | `[]` | What a run does, in order. |
| `sources` | list of [source](#sources) | `[]` | The data that the books depend on, with its age. |

Checks at load: the step ids are unique, the source ids are unique, each `needs` names a step, each `feeds` names a
source, and the steps do not need each other in a circle.

### pipeline

| Key | Type | Default | Meaning |
|---|---|---|---|
| `run_at` | `str` `HH:MM` | `06:30` | The local time of the scheduled run (`schedule.render`). Checked: hours 0-23, minutes 0-59. |
| `weekly_on` | `mon` to `sun` | `mon` | The day of the weekly steps. |
| `command` | `list[str]` | `[uv, run, bookbot, pipeline.execute, --no-dry-run, --commit, --trigger, "{trigger}"]` | The command of a scheduled run and of `pipeline.run`. `{trigger}` becomes who started it. `schedule.render` adds `--scheduled` to a `pipeline.execute`: such a run does nothing on a day that had its morning check in the household pages. Outside a uv project, `uv run` runs the `bookbot` of your PATH. |
| `engine` | `bookbot` or `external` | `bookbot` | `bookbot`: `pipeline.execute` runs the steps. `external`: `command` is the repo's own runner, and `pipeline.execute` refuses a real run. |
| `preflight` | list of [command](#command) | `[]` | Code tests before the steps. A failure stops the run. |
| `checks` | list of [command](#command) | `[]` | Data checks after `check.all`. A failure undoes the run. |
| `pre_commit` | `list[str]` | `[]` | A command on the staged files before the commit (a secret scan, for example `gitleaks protect --staged`). Not 0: no commit, and every file of the run goes back, as after a failed commit. |
| `push` | `bool` | `false` | Push after the commit. |
| `keep_runs` | `int` | `60` | Runs that stay in the run log. |
| `retry_wait` | `int` (seconds) | `15` | The wait before the one retry of a failed step. No retry after a timeout. |
| `writes` | `list[str]` (globs) | `[]` | Files that a run may commit besides the `writes` of the steps. Put the run log here. |
| `log` | path | `""` | The run log (a Beancount file of `custom "ingest-run"` and `"ingest-step"` entries). The main file does not need to include it. Empty: no log, so no step has a last good run and each step is due at each run. |
| `log_dir` | path | `""` | 0.8. Optional folder writing one `YYYYMMDD-HHMMSS-<trigger>.beancount` file per run (pruned to `keep_runs`, touching `log` mtime so Fava reloads includes). |
| `log_copies` | `list[path]` | `[]` | 0.8. Extra `.beancount` files or folders (folder entries require `log_dir`) to mirror each run into. |
| `commit_failed_log` | `bool` | `false` | 0.8. Commit only the run log when checks or preflight fail. |
| `preflight_grace_days` | `int` | `0` | 0.8. Days to tolerate consecutive preflight failures before failing the run. |
| `pre_pull` | `bool` | `false` | 0.8. Run conflict-free `git pull --rebase --autostash` before planning steps (`sync_main`). |
| `derived_files` | `list[str]` | `[]` | 0.8. Globs/paths auto-resolved during `sync_main()`. |
| `state_dir` | path | `.ingest` | `status.json`, the run lock and `last-run.log`. Keep it out of git. |
| `audit_trust` | list of `E`, `U` | `[]` | Git signature states that `audit.commits` trusts besides `G`. See `SECURITY.md`. |

`schedule.render` also emits `windows_task` (0.8), a standalone headless daily Windows Task Scheduler XML running
`bookbot pipeline.execute --no-dry-run --commit --scheduled`. `pipeline.record` (0.8, confirm word `RECORD`) records
completion entries for external or `fed_by` steps in the run log.

### command

An item of `preflight` or `checks`.

| Key | Type | Default | Required |
|---|---|---|---|
| `id` | `str` | - | yes |
| `run` | `list[str]` | - | yes |
| `timeout` | `int` (seconds) | `600` | no |

### steps

| Key | Type | Default | Required | Meaning |
|---|---|---|---|---|
| `id` | `str` | - | yes | Unique. |
| `name` | `str` | `""` | no | For the log and the summary. |
| `run` | `list[str]` | `[]` | one of `run`, `connector` | The command, run from the repo root. Its last output line can be the [step report](#the-step-report). |
| `connector` | `str` | `""` | one of `run`, `connector` | 0.5. A connector: `simplefin`, `csv`, `ofx`, `qif`, `evm`, `prices` (plugins of bookbot), `<plugin>.<name>` (a connector of a plugin), or `package.module:Class` (a connector of the repo; `sources.yaml` must belong to you). Its plugin must be on. See `connectors.md`. |
| `options` | map | `{}` | no | 0.5. The settings of the connector, checked by its `Options` model when `sources.yaml` loads. Refused on a step with `run`. The options of each connector: `simplefin` in `connectors.md` (with `known_ids`, the ids of an older importer, and `chunk_days`, at most 45), and the pages of `csv`, `ofx`, `qif`, `evm`, and `prices`. |
| `schedule` | `daily`, `weekly`, `monthly`, `manual` | `daily` | no | When the step is due. `manual`: only with `--only ID`. |
| `timeout` | `int` (seconds) | `300` | no | |
| `needs` | `list[str]` | `[]` | no | Steps that run first. A due step pulls them in. |
| `feeds` | `list[str]` | `[]` | no | The sources that the step refreshes. |
| `writes` | `list[str]` (globs) | `[]` | no | The only files that the step may change. A run commits only these (and `pipeline.writes`). |
| `windowed` | `bool` | `false` | no | `true`: the runner replaces the value after `--days` in `run` with the fetch window. |
| `window` | [window](#window) | the defaults below | no | |
| `secret` | `str` | `""` | no | A reference: `keychain:NAME`, `keychain:SERVICE/ACCOUNT` (an item that another tool stored: macOS service and account), `env:NAME`, or `file:/path/to/secret` (0.8). A keychain name is letters, digits and `. _ @ + -`. A value is refused at load. A `run:` step reads the secret itself. A connector step reads it in the connector process: never in argv or in the output. |
| `profile` | `auto-post`, `staged`, `""` | `""` | no | A connector step: `staged` gives each new line the flag `!`, also a line that a rule matched. Else a matched line gets `*`. |
| `triggers` | `list[str]` | `[]` (all) | no | The triggers that may run the step (`cli`, `button`, `api`, `mcp`, and `morning`: the morning check of the household pages). A check that a person starts on the page runs it whatever the list says. |
| `fed_by` | `str` | `""` | no | 0.5. Who gathers the data of the step outside the pipeline: an agent, a person (for example `"the mail agent"`). Set: the step is never due, also not with `everything` or as a `needs` of a due step. `pipeline.plan` lists it in `not_due_steps` with the reason `fed by <who>`, and `pipeline.morning` lists it under "Fed elsewhere", not as skipped or not due. It runs only when asked by name (`--only ID`). The sources that it feeds still go old after their `stale_days`. |

A step that only records data that someone else gathers (an agent reads a mailbox, a person types a statement) skipped
at each run and was always due. Give it `fed_by`. Why a name and not `schedule: manual` or `due: never`: the plan and
the morning summary can say who feeds the step, and a reader of `sources.yaml` sees where the data comes from.
`manual` stays for a step that the pipeline runs when a person asks.

### window

| Key | Type | Default | Meaning |
|---|---|---|---|
| `days` | `int` | `30` | The normal fetch window. A connector step that does not set it asks for the days of its connector (14 for `simplefin`). |
| `margin` | `int` | `7` | Days added after an outage. |
| `catch_up_max` | `int` | `90` | The most days to ask for. Beyond it the plan shows a `FETCH GAP` (fill it with an export). A `simplefin` step splits a long window into requests of at most `chunk_days` (45, the most the SimpleFIN Bridge takes). |

### sources

| Key | Type | Default | Required | Meaning |
|---|---|---|---|---|
| `id` | `str` | - | yes | Unique. |
| `name` | `str` | `""` | no | |
| `book` | `str` | - | yes | A book id. bookbot does not check that it exists. |
| `entity` | `str` | `""` | no | Not used by bookbot. |
| `files` | `list[str]` (globs) | `[]` | no | The ledger files of the source. The age is the newest entry date in them. |
| `input` | map `{file, key}` | none | no | A hand-kept input file. `file` (required in the map) can have `{year}`. With `key` (a dotted path in a YAML file) the date is that value. With no `key` it is the date of the last commit that changed the file. |
| `schedule` | `daily`, `weekly`, `monthly`, `manual`, `closed` | `manual` | no | `closed`: a source that is no longer used. |
| `stale_days` | `int` | none (never old) | no | Days after which the data is old: `pipeline.plan` lists it. |
| `how` | `str` | `""` | no | How to refresh it (shown with an old source). |

### The step report

The runner reads the last output line of a step, if it is a JSON object:

```json
{"new": 21, "posted": 19, "review": 2,
 "needs_decision": [{"kind": "category", "text": "2026-11-06 DR. LEE FAMILY CLINIC -80.00 USD"}]}
```

- Each number is a count (but `waiting_total`, below). It goes to the run log and the commit message.
- `skipped: true`: the step did not do its work (for example, it has no credentials). The run goes on.
- `alerts`: texts for a person. They go through `bookbot.security.redact`. A step must not print a secret.
- `needs_decision`: objects for a person or an agent, for example `{kind, text}`. The run adds the step id.
- `waiting_total` (0.7): the true number of things that wait for a person, when the step cuts its list. A
  connector step lists at most 50 and gives the total here. With no `waiting_total`, the whole list counts, and the
  result of the run keeps its first 50 items. The number does not go to the run log.
- `late_lines` (a connector step, 0.5): the new lines dated before a `balance` entry of the book, as objects
  (`import_id`, `date`, `text`, `account`, `side`, `amount`, `currency`, `balance_account`, `balance_date`, `later`).
  When `check.all` fails on such a balance, the runner adds a `LIKELY CAUSE` alert to the step. See "A late line" in
  `connectors.md`.
- `would_fail` (a dry run of a connector step, 0.5): `true` when the checks fail on a temporary copy with the new text.
- An exit code that is not 0: the step failed. It runs one more time after `retry_wait`.

**A commit that fails.** When the `pre_commit` command or `git commit` fails (the signing was cancelled, git has no name
and email, a hook refused, another git program is busy), the run unstages its files and puts every file back, with the
bytes that it had before, also a file with your own changes. Only the run log stays: the run is `failed`, each step in
it is `failed` with the message `not saved: ...`, and no commit is in it. So the steps are due again, and the next run
reads the same lines. The summary starts with `Nothing was saved:` and the reason in one sentence. A commit that
git made just before its time was over (10 minutes) counts as made.

**The commit of one write.** `plan.apply`, `cash.add`, `changes.undo`, `sources.add` and each other write with `commit`
make their commit aside, in a temporary folder, and put it on your branch in one step (this needs git 2.27 or later).
When that step cannot be done (another program holds the index of git, or a hook does not end), nothing is saved and
nothing stays locked. The hooks `pre-commit`, `prepare-commit-msg` and `commit-msg` run in that folder: it has all files
of the commit, and `.venv`, `venv` and `node_modules` of your folder. They do not see other files that are not in git,
and a file that they write does not come into your folder, unless they add it to the commit. A hook may add a text file.
The write is refused when a hook changes a file that the books load (whatever its name is), a settings file or a program
in the commit. `post-commit` runs in your own folder, when the commit is on the branch.

**The checks of one write.** The built-in checks (the book loads, the locks, the snapshot) also run on the files of the
commit alone. So a write is refused when it needs a file that is not committed, such as an account that you opened in a
file that git ignores, or when a filter of git (`.gitattributes`) changes what bookbot wrote. A filter that gives the
same text back, and other line ends, are fine. Each command of `checks:` runs one time for a write with a commit: on the
files of the commit, in a temporary folder with a git repo of its own. So it does not see a file that git ignores, and
what it stages or writes there does not come into your folder. When it fails there, it runs again in a temporary copy of
your folder, to find out why. When it passes in that copy, and it failed for the last commit too, the write is saved
with a warning. A write with no commit runs the commands in your folder. A dry run starts no command and no hook, and
it changes nothing in `.git`.

A file that no step may write and that you (or another program) saved while a failed run worked goes back too, but its
newer version is not lost: it is in `<state_dir>/kept/<run>/`, outside git, and an alert names it. Delete that copy when
you do not need it. A save made during the run in a file that the run may write is not kept after a failure: that file
goes back to what it was before the run. When a check or a hook changed or staged another file, the summary names that
file and does not say that everything is back.

---

## Environment variables

| Variable | Meaning |
|---|---|
| `BOOKBOT_MCP_TOKEN` | The token of the MCP server, when the client sets it. It wins over `mcp.token` of `books.yaml` (the keychain). Never put it in git. |
| `BOOKBOT_CA_BUNDLE` | 0.8. Path to a PEM CA bundle for `bookbot.net` outgoing HTTPS requests (takes precedence over `SSL_CERT_FILE`). Fails closed if missing, unreadable, empty, or invalid PEM. |
| `SSL_CERT_FILE` | 0.8. Standard CA bundle path honored by `bookbot.net` when `BOOKBOT_CA_BUNDLE` is unset (fails closed if invalid). |
| `BOOKBOT_HOSTED` | 0.8. Set to `1` in hosted container runtimes: allows non-matching UIDs on explicit `--root`, enables env fallback for `keychain:` secrets, and disables `bookbot.update` endpoints. |
| `BOOKBOT_SECRET_<UPPER_SLUG>` | 0.8. Deterministic fallback env variable for `keychain:` secrets when `BOOKBOT_HOSTED=1` or Linux `secret-tool` is absent (also tries `BOOKBOT_SECRET_<ACCOUNT>` and `<ACCOUNT>`). |
| `BOOKBOT_MCP_STATE_KEY` | 0.8. 32-byte key (64 hex chars or base64) for `RequestStateSecurity` in `bookbot mcp serve --http`. Defaults to `<state_dir>/mcp_state.key` (mode `0600`). |
| `BOOKBOT_LEASE_KEY` | 0.8. HMAC-SHA256 signing key for `bookbot lease status\|take\|release` when `--key-ref` is omitted. |
| `BOOKBOT_BUNDLE_KEY` | 0.8. HMAC-SHA256 signing key for `bookbot bundle publish\|fetch` when `--key-ref` is omitted. |
| `BOOKBOT_KEYCHAIN_FILE=<file>` | 0.5. macOS: a keychain file to use in place of the default one, for a test or a sandbox. Not for daily use. |
| `BOOKBOT_TRUST_ROOT=1` | Use a `books.yaml` that another user owns (for example in a container). |
| `BOOKBOT_PLUGINS_STRICT=1` | 0.5. A plugin (or an `operations:` module) that fails to load is an error: the command line exits 2, and the MCP server does not start. Set it in CI and in the pre-commit hook. |
| `BOOKBOT_FAVA_WRITES=0` | No real write on the Fava surface for this process. It cannot turn writes on. |
| `BOOKBOT_LEDGER_LOCK_HELD=1` | Set by a parent that holds the ledger lock, for its children. Do not set it by hand: a process that has it writes without the lock. |
| `BOOKBOT_ESBUILD=<path>` | A local esbuild for the dashboard build, in place of `npx`. |
| `BOOKBOT_NO_NODE=1` | Tests of bookbot: skip the tests that need Node. |
| `BOOKBOT_REQUIRE_NODE=1` | Tests of bookbot: a test that would skip because Node, `npx` or esbuild is missing fails. CI sets it on Linux and macOS. |
| `BOOKBOT_PRIVATE_WORDS=<file>` | The maintainer's pre-push hook (`scripts/hooks/pre-push`): the list of private words. Default: `~/.config/bookbot/private-words.txt`. |
| `BEANCOUNT_DISABLE_LOAD_CACHE=1` | Beancount's own variable: no load cache. Use it for the first check after an upgrade (see the README). |

## Git

bookbot keeps the history of the books with Git. When Git is not installed, each command that needs it says so, with the
one step to fix it, and `bookbot doctor` says it too. On Windows, a new Git is not on the `PATH` of a window that was
open before. So bookbot also looks in `%ProgramFiles%\Git\cmd` and `%LOCALAPPDATA%\Programs\Git\cmd`. On each
system it never runs a Git that is in the current folder or in a books folder, also when that folder is on the `PATH`.

## Command line conventions

- `bookbot <operation> [--field value ...] [--json '{...}' | --json - | --json-file PATH] [--out FILE]`. A field
  `since_days` is the flag `--since-days`. A `bool` field is `--x` or `--no-x`. A list field takes several values. A
  field of another type is given with JSON only. `--out FILE` also writes the result line to a file.
- Give the JSON input in one of three ways (0.7): `--json '{...}'`, `--json -` (from standard input) or `--json-file
  PATH`. Two of them together are refused. A file and standard input are UTF-8, with or without a BOM.
- On Windows, use a file. PowerShell 5.1 takes the quotes out of an argument, so `--json '{...}'` does not arrive as you
  wrote it:

  ```powershell
  '{"payee": "Corner Market", "account": "Expenses:Groceries"}' | Set-Content -Encoding utf8 rule.json
  bookbot rules.add --json-file rule.json
  ```

- The output is one JSON line. On a terminal, with no `--json`, no `--json-file` and no `--out`, it is a short text in
  plain English instead (0.7). A program that reads the output through a pipe always gets the JSON line.
- Exit 0: ok. Exit 1: `"ok": false`. Exit 2: a refused input or a bad `books.yaml`.
- An operation that writes is a dry run unless you give `--no-dry-run`. `"dry_run": false` in the JSON input is not
  enough.
- `plan.apply`, `cash.add` and `simplefin.connect` (0.7) also need their word for a real write, beside
  `--no-dry-run`: `--confirm APPLY`, `--confirm CASH` and `--confirm CONNECT`. The word is not a part of the JSON input.
  A dry run needs no word, and the other operations take none on the command line.
- `bookbot help` lists the operations. `bookbot help --json` gives them as data, with the JSON Schema of each input
  and output.
- A list field takes its values after one flag: `--only a b`. A second `--only` replaces the first.
- `bookbot init`, `bookbot doctor`, `bookbot mcp`, `bookbot serve`, `bookbot lease`, `bookbot bundle`, `bookbot fava`,
  `bookbot open`, `bookbot update`, `bookbot shortcut`, `bookbot export`, `bookbot view` and `bookbot --version` are
  commands, not operations. `init` and `doctor` need no `books.yaml`; `mcp` reads it itself.
