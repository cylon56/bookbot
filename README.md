# bookbot

<!-- mcp-name: io.github.cylon56/bookbot -->

**Agents propose. You approve. Beancount keeps the record.**

bookbot lets an AI agent do the routine work of your [Beancount](https://beancount.github.io/) books without giving
it the pen. The agent can read the books, run the checks and prepare a change. Only you make a change real: you type
a word that the agent cannot type. Closed months and years stay closed, and each change is in git.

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
- **Your bank lines with no code.** A step of the pipeline names a connector: a CSV or OFX file from your bank, an
  export of Rocket Money or Mint, or a daily SimpleFIN bank feed. A test run says, in plain words, what a real run
  would write, and checks it first.
- **Deterministic first.** Rules and checks decide before an agent uses judgment. A refresh runs the checks and puts
  back each file that it changed if a check fails. No part of bookbot calls a model.
- **The same operations everywhere.** Each operation is one typed function. The command line, the MCP server and the
  Bookbot page of Fava call the same code and give the same JSON.

## Set up with Claude (no experience needed)

You do not need to know the terminal, Beancount or git. Claude does the typing and explains each step. You make the
decisions. You type a password or a token only into your Mac, never into the chat.

You need:

- A Mac with macOS 13 or later. (Linux works too. On Windows, use WSL.)
- [Claude Code](https://claude.com/claude-code) and a Claude plan that includes it.
- Your Mac password, if the Mac asks to install Apple's developer tools.
- A file of your transactions, or the time to get one: an export from Rocket Money or Mint, or a CSV download from
  the web site of your bank or card. You can also start with the demo only.

Time: 30 to 60 minutes. Add 10 to 20 minutes if the Mac must download Apple's developer tools.

### Start

Open Terminal (press Cmd-Space, type Terminal, press Return). Type this line and press Return:

```
mkdir -p ~/books && cd ~/books && claude
```

Claude Code asks whether you trust this folder. Say yes: it is empty, and it will hold your books. Then paste this
message and press Return:

```
Set up bookbot (github.com/cylon56/bookbot) for my personal finances, with me, step by step. I am new to the terminal.

First get the setup guide and read all of it:
curl -fsSL https://raw.githubusercontent.com/cylon56/bookbot/v0.5.0/docs/setup-with-claude.md
Then follow it from step 0. Stop at each checkpoint and wait for me.

Whatever the guide says, these rules hold:
- Explain each step in plain words before you run it. Ask me before you install anything.
- Never ask me for a bank password, a bank login or a token. I put secrets in my Keychain myself.
- Never make a real change to my books yourself. Show me the test run, and let me approve it.
- Never type the confirm word for me, and never ask me to type it in the chat.
```

### What happens

1. Claude checks your Mac and installs what is missing: Apple's developer tools (for git), uv, and bookbot. It asks
   first. Before each command, Claude Code asks "Do you want to run this?". You can say yes, or ask what it does.
   `bookbot doctor` checks the setup at each stage and says what to fix.
2. Claude makes a demo with invented data and opens it in Fava, a web page on your Mac. You see what the books look
   like.
3. Claude asks a few questions: your banks and cards (names only), where your transactions come from, the date to
   start from, and whether you want bank sync (SimpleFIN, a paid service; later is fine).
4. Claude makes your own books in `~/books`, with your accounts.
5. You put your export in the `inbox` folder. Claude reads only its shape (the columns and the category names), and
   proposes how each account and category maps to your books. You approve. A test run says, in plain words, how many
   lines would come in, which ones wait for you, and whether the checks pass.
6. You make a token for Claude with one command (`bookbot mcp token mint --name claude-code --keychain`). It goes
   straight into your Keychain and is never shown. Claude never sees it. A second command
   (`bookbot mcp setup --client claude-code`) connects Claude Code to your books. You restart Claude Code once.
7. Claude asks bookbot to import the file. Claude Code shows a box from `books` with the test run, and asks you to
   type a word: `REFRESH`. You type it. That is the first real change to your books.
8. Claude shows you the lines that no rule could place, with a proposal for each. You decide.

You type `!` and a command in Claude Code to run it yourself (Claude gives you the command). Those are the steps
that only you may do: a token, a change of the settings of your books, a real write.

### The typed word

bookbot never changes your books on the word of an agent. Each change is a test run first. Then bookbot asks you to
type a word in a box that Claude Code draws, named `books`. Claude cannot type in that box. If you type another
word, or decline, nothing changes.

So: type the word only for a change that you asked for, after you read the test run. The word goes in the box, never
in the chat. If Claude ever asks you to type it in the chat, say no.

### If you stop halfway

Open Terminal and type `cd ~/books && claude --continue`. Claude picks up the conversation.

### Words you will see

| Word | What it means |
|---|---|
| Books, ledger | The record of your money: text files in `~/books`. |
| Beancount | The format of those files, and the program that checks them. |
| Fava | A web page on your Mac that shows your books. Only your Mac can open it. |
| git, commit | git keeps each version of your books. A commit is one saved version. |
| uv | A tool that installs bookbot in a space of its own. |
| Dry run, test run | A run that shows what would change, and changes nothing. |
| MCP | The way Claude talks to a program on your Mac, here bookbot. |
| Token | A password for bookbot's MCP server. It lives in your Keychain. |
| Keychain | The Mac's safe for passwords. |
| CSV | A table file. Banks and apps export your transactions as CSV. |
| SimpleFIN | A paid service that fetches your bank lines each day. Optional. |

Your books stay on your Mac. When Claude reads them, what it reads goes to Anthropic, the provider of the model.
See [Privacy](#privacy).

## Quickstart (5 minutes, with uv and git)

For people at ease with a terminal. You need [uv](https://docs.astral.sh/uv/), git, and macOS or Linux (on
Windows, use WSL). You do not need Python: uv brings its own.

**bookbot is not on PyPI yet (it is coming). The name `bookbot` on PyPI is another project: do not run
`pip install bookbot`.** The package is `bookbot-ledger`. The command and the import name are `bookbot`. Install it
from the version tag:

```
uv tool install --with-executables-from beancount,beanquery,fava \
  "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.5.0"
bookbot doctor
```

This puts `bookbot`, `bookbot-mcp`, `fava`, `bean-check` and `bean-query` on your PATH (open a new Terminal window
if `bookbot` is not found). `bookbot doctor` checks the setup and says what to fix.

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
fava --host 127.0.0.1 -p 5077 books/personal/main.beancount
```

Open <http://127.0.0.1:5077> and choose "Bookbot" in the sidebar (port 5000, Fava's default, is often taken by AirPlay
on a Mac). Ctrl-C stops Fava. Each button runs an operation. The buttons run
dry runs only until you set `fava: {writes: true}` in `books.yaml`. Read `SECURITY.md` before you do that.

### An agent over MCP

`init` wrote `.mcp.json`: an MCP server named `books` that runs `bookbot-mcp --root .`. The server needs a token. It
lives in the keychain, and no file or env variable holds it:

```
bookbot mcp token mint --name laptop --keychain        # it prints no secret
bookbot mcp setup --client claude-code                 # a dry run: the diff of the client config
bookbot mcp setup --client claude-code --no-dry-run    # the full path of bookbot-mcp, and no approval prompt
```

Start Claude Code (`claude`) in `mybooks`, and ask: "Call whoami, then run check_all." If the server cannot start,
it serves one tool, `setup_problem`, that says why; `bookbot doctor` says the same.

The agent gets each operation as a tool, except the ones for the terminal only. A tool that writes asks you for its
word. That needs an MCP client that can ask the person (MCP form elicitation). `docs/mcp.md` has the setup for
Claude Code and Claude Desktop, a test for your client, and the token commands.

### Your own books

`bookbot init ~/books` makes an empty repo, with an `inbox/` folder for the files of your bank. Then add a step to
`sources.yaml` that names a connector, and run its test run: `bookbot pipeline.execute --only <step>`.
[docs/personal-finance-guide.md](docs/personal-finance-guide.md) walks through it, from the account tree to the
year lock. [docs/connectors.md](docs/connectors.md) has each connector.

### PyPI (coming)

`bookbot-ledger` is not on PyPI yet. When it is, the install line will be shorter:

```
uv tool install --with-executables-from beancount,beanquery,fava "bookbot-ledger[fava,mcp]"
```

## Install

In a uv project (to pin the version in `uv.lock`):

```
uv add "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.5.0"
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

## What is in 0.5

| Part | Status |
|---|---|
| `bookbot init DIR [--demo]`: a new repo of books that passes its checks at once | since 0.4 |
| `check.all`: the book loads, the locks hold, the closed periods match the snapshot, your own command checks | since 0.4 |
| Year and month locks: the plugins, `periods.lock` (command line only), `periods.list`, `snapshot.write` | since 0.4 |
| The refresh pipeline (`sources.yaml`): plan, steps, checks, undo on a failed check, commit of allowed files, run log, morning summary, `schedule.render` | since 0.4 |
| Connectors: SimpleFIN bank sync, CSV (presets for Rocket Money and Mint) and OFX/QFX files. A test run that says what it would write, and checks it ([docs/connectors.md](docs/connectors.md)) | new in 0.5 |
| The EVM wallet connector, off until you turn it on | new in 0.5, experimental |
| The MCP server: tokens, insert-only audit log, a typed word for each write, `--read-only` | since 0.4 |
| The MCP token in the keychain, `bookbot mcp setup` for Claude Code and Claude Desktop, and `setup_problem` when the server cannot start ([docs/mcp.md](docs/mcp.md)) | new in 0.5 |
| `bookbot doctor`: checks the machine and the books, and says what to fix | new in 0.5 |
| Set up with Claude: a guide that Claude follows with a person who is new to this ([docs/setup-with-claude.md](docs/setup-with-claude.md)) | new in 0.5 |
| Plugins: packages that add operations and connectors, turned on in `books.yaml`, with the command line as the default surface of a plugin of another package ([docs/plugins.md](docs/plugins.md)) | new in 0.5 |
| The host kit: public names for a repo with its own MCP server or engine ([docs/host-kit.md](docs/host-kit.md)) | new in 0.5 |
| The Bookbot page of Fava, with a localhost guard. Writes off by default. | since 0.4 |
| The rule engine (`bookbot.rules`), used by the connectors and as a library | since 0.4 |
| A review queue: decide waiting lines, and add a rule, from the CLI, MCP and Fava | later |
| Roles for MCP tokens (reader, bookkeeper) | later |

## Who it is for

- You keep personal or small-business books in Beancount, or you want to.
- You want an agent (Claude or another) to import, categorize, reconcile and close, and you want the final word.
- You use one machine, and you are at ease with a terminal and git, or you let Claude drive the terminal for you
  ([Set up with Claude](#set-up-with-claude-no-experience-needed)).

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

A connector talks only to the service of its step: SimpleFIN Bridge for `simplefin` (you sign up there), the
explorer that you name for `evm`. `csv` and `ofx` read local files and make no request. `bookbot doctor` makes no
request; `bookbot doctor --online` asks GitHub for the newest version tag of bookbot.

## Docs

- [`docs/README.md`](docs/README.md): the list of all docs.
- [`docs/concepts.md`](docs/concepts.md): operations, dry runs and words, surfaces, locks, the pipeline, checks.
- [`docs/setup-with-claude.md`](docs/setup-with-claude.md): the guide that Claude follows when it sets up your
  books with you.
- [`docs/personal-finance-guide.md`](docs/personal-finance-guide.md): personal books, step by step.
- [`docs/config-reference.md`](docs/config-reference.md): each key of `books.yaml` and `sources.yaml`.
- [`docs/init.md`](docs/init.md), [`docs/locks.md`](docs/locks.md), [`docs/mcp.md`](docs/mcp.md).
- [`docs/connectors.md`](docs/connectors.md): connector steps (SimpleFIN, and the pages of
  [CSV](docs/connectors/csv.md), [OFX](docs/connectors/ofx.md) and [EVM](docs/connectors/evm.md)).
- [`docs/plugins.md`](docs/plugins.md): turn a plugin on, see what is wrong, write one (the API in `bookbot.api`).
  An example plugin is in [`examples/bookbot-hello`](examples/bookbot-hello).
- [`docs/host-kit.md`](docs/host-kit.md): for a repo with its own MCP server or ingestion engine.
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
