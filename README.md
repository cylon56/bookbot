# bookbot

<!-- mcp-name: io.github.cylon56/bookbot -->

**Agents propose. You approve. Beancount keeps the record.**

bookbot lets an AI agent do the routine work of your [Beancount](https://beancount.github.io/) books without giving
it the pen. The agent can read the books, run the checks and prepare a change. Only you make a change real: you type
a word that the agent cannot type. Closed months and years stay closed, and each change is in git.

<!-- TODO: docs/img/hero.png. Make it from the demo data (`bookbot init --demo`): an MCP client that asks
"Type RUN to confirm" next to the Bookbot page of Fava. Do not use real books. Then add:
![bookbot: the agent asks, you type the word, Fava shows the result](docs/img/hero.png) -->

## Why bookbot

- **Typed-word approval.** Each operation that writes is a dry run by default. Over MCP, a real write shows you the
  dry run and asks you to type a word (`RUN`, `REFRESH`). The agent cannot type it. A client that cannot ask you
  gets a refusal, and nothing is written.
- **Locked periods.** `bookbot periods.lock` locks a closed month or year with a digest of its entries. Then
  `bean-check` fails when an entry of that period changes, and the error names the file and the line. Only you lock
  and relock: `periods.lock` is a command for the terminal, not an MCP tool and not a Fava button.
- **An audit trail.** The books live in git. A refresh commits only the files on its allowlist.
  `audit.commits` lists the commits that changed other files and have no good signature. The MCP server writes each
  call to an insert-only audit log.
- **Deterministic first.** Rules and checks decide before an agent uses judgment. A refresh runs the checks and puts
  back each file that it changed if a check fails. No part of bookbot calls a model.
- **The same operations everywhere.** Each operation is one typed function. The command line, the MCP server and the
  Bookbot page of Fava call the same code and give the same JSON.

## Quickstart (5 minutes)

You need [uv](https://docs.astral.sh/uv/), git, and macOS or Linux (on Windows, use WSL).

**bookbot is not on PyPI yet. The name `bookbot` on PyPI is another project: do not run `pip install bookbot`.** The
package is `bookbot-ledger`. The command and the import name are `bookbot`. Install it from the version tag:

```
uv tool install --with-executables-from beancount,beanquery,fava \
  "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.4.0"
```

This puts `bookbot`, `bookbot-mcp`, `fava`, `bean-check` and `bean-query` on your PATH.

Make a repo with two years of invented data, and check it:

```
bookbot init mybooks --demo
cd mybooks
git init && git add -A && git commit -m "bookbot init --demo"
bookbot check.all
bookbot periods.list
```

`check.all` prints one JSON line with `"ok": true`: the book loads, the year lock of 2024 holds, and the closed
years match the snapshot. `periods.list` shows the lock.

Try the lock. Open `books/personal/years/2024.beancount` and change the payee or the narration (a text in quotes) of
one entry. Then:

```
bookbot check.all                 # "ok": false. The error names the entry and the relock command.
git checkout -- books             # undo the change
bookbot check.all                 # "ok": true again
bookbot periods.lock --period 2025 --reason "Return filed"    # a dry run: it shows the lock, and writes nothing
```

### Fava and the Bookbot page

The Bookbot page loads code, so `init` does not turn it on. Add one entry, then start Fava on localhost:

```
echo '2024-01-01 custom "fava-extension" "bookbot.fava.ops_ext"' >> books/personal/accounts.beancount
fava --host 127.0.0.1 books/personal/main.beancount
```

Open <http://127.0.0.1:5000> and choose "Bookbot" in the sidebar. Each button runs an operation. The buttons run
dry runs only until you set `fava: {writes: true}` in `books.yaml`. Read `SECURITY.md` before you do that.

### An agent over MCP

`init` wrote `.mcp.json`: an MCP server named `books` that runs `bookbot-mcp --root .`. The server needs a token:

```
export BOOKBOT_MCP_TOKEN="$(bookbot mcp token mint --name laptop)"
claude mcp get books              # Claude Code finds the server of .mcp.json
```

Start Claude Code (`claude`) in `mybooks`, approve the server `books`, and ask: "Call whoami, then run check_all."

The agent gets each operation as a tool, except the ones for the terminal only. A tool that writes asks you for its
word. That needs an MCP client that can ask the person (MCP form elicitation). `docs/mcp.md` has the setup for
Claude Code and Claude Desktop, a test for your client, and the token commands.

### After the first PyPI release

These commands work only after bookbot is on PyPI:

```
uv tool install --with-executables-from beancount,beanquery,fava "bookbot-ledger[fava,mcp]"
uvx --from 'bookbot-ledger[mcp]' bookbot-mcp --root /path/to/books
```

## Install

In a uv project (to pin the version in `uv.lock`):

```
uv add "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.4.0"
uv run bookbot init .
```

In a uv project, run each command with `uv run`. `bookbot init` sees the project (a `uv.lock` or a
`pyproject.toml`) and writes `.mcp.json` and `.pre-commit-config.yaml` with `uv run ...` (`--uv`, `--no-uv`; see
`docs/init.md`).

- Python 3.11 or later, and Linux or macOS (bookbot uses POSIX file locks and process groups). Windows is not
  supported: there the read commands work, and each lock (ledger, run, token store) stops with an error. Use WSL.
- Core dependencies: `beancount`, `pydantic`, `pyyaml`. Extras: `bookbot-ledger[mcp]` for the MCP server,
  `bookbot-ledger[fava]` for the Bookbot page of Fava and the dashboard render check.
- bookbot sets no upper pin: the repo that uses it pins what it needs. It excludes Beancount 3.2.1 and 3.2.2 (their
  interpolation changes lock digests) and needs Fava 1.31 or later (the first Fava with a Host check).
- With Fava 1.31 a repo that uses fava-dashboards needs fava-dashboards 2.0.3 or later. Fava 1.31 writes a
  namedtuple as a JSON array, and fava-dashboards 2.0.2 gives query rows as namedtuples: each row reaches the page
  as an array, and each panel that reads a field by name shows "undefined". The render check
  (`python -m bookbot.dashboards.render`) says so ("query rows are arrays"). It was run with fava-dashboards 2.0.3
  and 2.1.0.

A repo gives its facts in a `books.yaml` at its root. `bookbot help` lists the operations, and
`bookbot help --json` gives them as data (with the `writes` flag of each).

## What is in 0.4

| Part | Status |
|---|---|
| `bookbot init DIR [--demo]`: a new repo of books that passes its checks at once | 0.4 |
| `check.all`: the book loads, the locks hold, the closed periods match the snapshot, your own command checks | 0.4 |
| Year and month locks: the plugins, `periods.lock` (command line only), `periods.list`, `snapshot.write` | 0.4 |
| The refresh pipeline (`sources.yaml`): plan, steps that are your own commands, checks, undo on a failed check, commit of allowed files, run log, morning summary, `schedule.render` | 0.4 |
| The MCP server: `bookbot mcp serve`, tokens, insert-only audit log, a typed word for each write, `--read-only` | 0.4 |
| The Bookbot page of Fava, with a localhost guard. Writes off by default. | 0.4 |
| The rule engine (`bookbot.rules`), as a library for your importer | 0.4 |
| Connectors: SimpleFIN bank sync, CSV and OFX/QFX file import, EVM wallets (experimental) | 0.5 ([docs/connectors.md](docs/connectors.md)) |
| Plugins: packages that add operations and connectors, turned on in `books.yaml` (`plugins:`), with the command line as the default surface | 0.5 ([docs/plugins.md](docs/plugins.md)) |
| A review queue: decide waiting lines, and add a rule, from the CLI, MCP and Fava | later |
| Roles for MCP tokens (reader, bookkeeper) | later |

In 0.4 a pipeline step is a command of your own: for example a script that reads the CSV exports of your bank.
`docs/personal-finance-guide.md` has one. From 0.5 a step can name a connector in place of a command (see
[docs/connectors.md](docs/connectors.md)).

## Who it is for

- You keep personal or small-business books in Beancount, or you want to.
- You want an agent (Claude or another) to import, categorize, reconcile and close, and you want the final word.
- You use one machine, and you are at ease with a terminal and git.

It is not for you if:

- You want a hosted app, a mobile app, or books for more than one person. bookbot is for one person on one machine.
- You want a budgeting app. bookbot keeps the record. Fava shows it.
- You want an agent that books with no approval. bookbot is built to stop that.
- You only want to ask questions in plain language about a ledger. A read-only query MCP server is lighter.

## Privacy

Your books stay on your machine and in your git remote. When you use an agent, the agent sees each tool result, and
the MCP client sends it to the provider of the model. So balances, payees, amounts and account names leave your
machine. Use an agent only with a provider whose terms you accept for your books. `--read-only` does not change what
the agent can read. The audit log and the token file stay on your machine.

## Docs

- [`docs/README.md`](docs/README.md): the list of all docs.
- [`docs/concepts.md`](docs/concepts.md): operations, dry runs and words, surfaces, locks, the pipeline, checks.
- [`docs/personal-finance-guide.md`](docs/personal-finance-guide.md): personal books, step by step.
- [`docs/config-reference.md`](docs/config-reference.md): each key of `books.yaml` and `sources.yaml`.
- [`docs/init.md`](docs/init.md), [`docs/locks.md`](docs/locks.md), [`docs/mcp.md`](docs/mcp.md).
- [`docs/connectors.md`](docs/connectors.md): connector steps (SimpleFIN, CSV, OFX, EVM). From 0.5.
- [`docs/plugins.md`](docs/plugins.md): turn a plugin on, see what is wrong, write one (the API in `bookbot.api`).
  An example plugin is in [`examples/bookbot-hello`](examples/bookbot-hello). From 0.5.
- [`SECURITY.md`](SECURITY.md): the threat model. Read it before you use the Fava page or the MCP server.
- [`CHANGELOG.md`](CHANGELOG.md): what changed in each version, and what a repo must do.
- [`CONTRIBUTING.md`](CONTRIBUTING.md): how to set up, test and send a change.

## Versions

The version is `__version__` in `bookbot/__init__.py`. It changes only when bookbot changes, and each version has a
part in `CHANGELOG.md`. A repo that uses bookbot pins a version (or a commit) and moves the pin on purpose.

Contracts that a version must not break without a migration: the year lock digest (`tests/bookbot/test_lock_vector.py`),
the month lock digest and the month digests of the snapshot (`tests/bookbot/test_month_lock.py`), and the text of the
run log entries (`tests/bookbot/test_format_vectors.py`).

The lock digests hash the booked numbers. A book that turns on `option "use_precise_interpolation" "TRUE"` (Beancount
3.2.3 and later) can book an elided posting to another number. Treat that change as a relock of each closed period.

Beancount keeps a load cache (a `.picklecache` file next to the main file) for a ledger that takes more than one
second to load. The cache key covers the ledger files only: not the code of a plugin, and not a file that a plugin
reads (Beancount issue #449). So after an upgrade of bookbot or Beancount, a cached load can still show the result
of the old lock plugins. Run the first check after an upgrade with `BEANCOUNT_DISABLE_LOAD_CACHE=1` (or
`bean-check -C`), or delete the `.picklecache` files. The lock digests are in the ledger files, so a change of a
ledger file always runs the lock plugins again.

## License

bookbot is MIT (`LICENSE`). It imports Beancount, which is GPL-2.0, as a dependency. bookbot does not include code
of Beancount.
