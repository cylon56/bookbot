# bookbot

<!-- mcp-name: io.github.cylon56/bookbot -->

**Your money, in plain text, on your own computer. An AI does the bookkeeping. You keep the pen.**

bookbot keeps your books (the record of your money) as simple text files on your computer, in
[Beancount](https://beancount.github.io/), an open format that any program can read, for as long as you keep them.
An AI agent such as Claude can import your transactions, sort them into categories, find what is off and prepare
the month's work.

**Nothing changes until you approve it.** When Claude asks bookbot for a change, bookbot first shows a test run.
Then it asks *you* to type a word (like `REFRESH`) in a box that Claude cannot type in. Claude Code also asks you
before it runs any command on your computer. Closed months and years are sealed: an edit makes the checks fail.
Every change is saved with its history (in git), so any change can be undone.

- **Local control.** Your books are files on your computer (Mac or Linux). No bookbot account, no bookbot cloud, no
  bookbot subscription. You approve each change, you seal each closed month, and every version is kept. When you
  work with an AI, what it reads goes to its maker (for Claude, Anthropic): see [Privacy](#privacy).
- **Flexibility.** Any account structure: personal, a side business, two currencies, a crypto wallet. Transactions
  come from CSV or OFX downloads, a Rocket Money or Mint export, or a daily bank feed. Rules, dashboards, plugins and
  your own checks are text files that you can read and change.
- **No AI lock-in.** bookbot calls no AI model. Use Claude, another AI app that speaks MCP (the open standard that
  lets AI apps use tools), or no AI at all, or a model that runs on your computer, so nothing leaves it
  ([docs/agents.md](docs/agents.md)). Change your AI provider tomorrow: your books, rules and history stay the same,
  and they outlive any app.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/how-it-works-dark.svg">
  <img src="docs/img/how-it-works-light.svg" width="880" alt="Outside your computer, the AI agent and the source of your transactions can be swapped. On your computer, bookbot tests every change, and only you let a change into your books, by typing a word that the agent cannot type. Your books are plain text files in git, and closed years are locked.">
</picture>

**Used Mint?** Bring its export: your history comes with you. This time it lives in files that you own, and no
company can close them. Claude's Personal Finance shows your accounts and answers questions, but it keeps no books.
bookbot keeps the record, for years, on your computer. You can use both.

## Set up with Claude (no experience needed)

You do not need to know the terminal, Beancount or git. Claude types the commands and explains each step. You make
the decisions, and you approve each change.

**You need:** a Mac with macOS 13 or later, a paid [Claude](https://claude.com/pricing) plan (Pro or higher), and 30
to 60 minutes. A file of your transactions helps (a CSV download from your bank, or a Rocket Money or Mint export),
but you can start with the demo and add it later. On Linux, the same steps work in your terminal. On Windows, use
WSL (a short path, not tested yet, is in [docs/agents.md](docs/agents.md#windows)). Another agent than Claude, or a
local model? See [docs/agents.md](docs/agents.md): the same one-line start works.

**1. Open Terminal.** Press <kbd>⌘</kbd> <kbd>Space</kbd>, type `Terminal`, press <kbd>Return</kbd>. A window with a
line of text and a blinking cursor opens. That is where you paste the two lines below.

**2. Install Claude Code.** Claude Code is Claude for the Terminal. It is a different program from the Claude app,
but it uses the same plan and the same sign-in. (If you have never installed it, you do not have it.) This line is
Anthropic's official installer, from [claude.com/claude-code](https://claude.com/claude-code). Click the copy button
at the right of the grey box, click in the Terminal window, press <kbd>⌘</kbd> <kbd>V</kbd> to paste, then
<kbd>Return</kbd>:

```
curl -fsSL https://claude.ai/install.sh | bash
```

When it is done, close the Terminal window (<kbd>⌘</kbd> <kbd>W</kbd>) and open a new one. If the new window says
`command not found: claude` at step 3, paste this line, press Return, and try step 3 again:

```
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zprofile && exec zsh -l
```

**3. Start the setup.** Copy this whole line, paste it in Terminal, press Return:

```
mkdir -p ~/books && cd ~/books && claude "Set up bookbot for me, step by step. I am new to the terminal. First read the whole guide with: curl -fsSL https://raw.githubusercontent.com/cylon56/bookbot/v0.5.0/docs/setup-with-claude.md and then follow it from step 0, stopping at each checkpoint. Never ask me for a password, a bank login or a token, and never make a real change to my books without my approval."
```

That is all you type. Claude does the rest with you.

**What you will see the first time:** Claude Code asks you to pick colors (any choice is fine), then how to sign in
(choose your Claude account with a subscription). Your browser opens: click Authorize, then come back to Terminal.
Then it asks whether you trust the folder `books`: say yes (it is empty, and it will hold your books).

From here Claude leads. Its first question is whether it may read the setup guide from GitHub: say yes. Before each
command, Claude Code shows the command and asks **"Do you want to proceed?"** Press Return for **1. Yes**, or press
Esc and ask what it does. Do not choose "Yes, and don't ask again": those questions are how you stay in control.

If you stop halfway, open Terminal and type `cd ~/books && claude --continue`. Claude picks up where you were. If
Claude says that you have reached your usage limit, nothing is broken: wait until the time it shows, then continue.

### What happens next

| | Claude does | You do |
|---|---|---|
| 1 | Checks your computer, and installs what is missing (Apple's developer tools, uv, bookbot). It asks first. | Say yes. Your Mac password, if macOS asks for it. |
| 2 | Makes a demo with invented data, and opens it in Fava, a web page on your computer. | Look around. |
| 3 | Asks a few questions: your banks and cards (names only), where your transactions come from, the start date. | Answer. |
| 4 | Makes your books in `~/books`, with your accounts. | Check the account list. |
| 5 | Reads only the shape of your bank file (columns and categories, no amounts) and proposes how it maps to your books. Shows a test run: how many transactions would come in, which ones wait for you, whether the checks pass. | Put the file in the `inbox` folder. Approve the mapping. |
| 6 | Gives you two commands that connect Claude to your books. | Run them: type `!`, paste the command, press Return. One makes a password for bookbot (a token) and puts it straight into your Mac's Keychain: Claude never sees it. |
| 7 | Asks bookbot to import the file. | Read the test run in the box that Claude Code shows, and type `REFRESH`. That is the first real change to your books. |
| 8 | Shows the transactions that no rule could place, with a proposal for each. | Decide. A decision that repeats becomes a rule. |

After that, the monthly routine is short: download the new file, put it in `inbox`, and ask Claude to import it.
With SimpleFIN (optional, a paid bank feed, about $15 a year), bookbot can fetch new transactions each day.

### The word you type

Through its connection to Claude (MCP), bookbot never makes a change on an agent's say-so. Each change is a test run
first. Then bookbot asks you to type a word (like `REFRESH`) in a box that Claude Code draws, named `books`. Claude
cannot type in that box. If you type another word, or decline, nothing changes. The word goes in that box, never in
the chat: if Claude ever asks you to type it in the chat, say no.

Claude Code can also run commands in your books folder, and it asks you before each one. Say no to a command that
you did not expect. [SECURITY.md](SECURITY.md) explains what each guard covers, and what it does not.

The guide that Claude follows is [docs/setup-with-claude.md](docs/setup-with-claude.md). You can read it first: it
lists what Claude must never do (ask for a secret, make a real change, edit the settings of your books).

## See it work

Your books in Fava, a web page that only your computer can open. `bookbot init` adds six starter dashboards:
overview, net worth, spending, income and expenses, cash and cards, and the transactions that wait for you
([docs/dashboards.md](docs/dashboards.md)). This is the demo book, with invented data:

<p align="center"><img src="docs/img/dashboard-overview.png" alt="The Overview dashboard of the demo book in Fava: net worth, this month's spending, income, savings rate, transactions to decide; net worth by month; income and expenses by month; spending by category; the largest expenses" width="880"></p>

<details>
<summary>The Spending dashboard</summary>

<p align="center"><img src="docs/img/dashboard-spending.png" alt="The Spending dashboard of the demo book: this month, the monthly average, the year so far against last year, and spending by category for each of the last 12 months" width="880"></p>

</details>

Under the hood, as Claude runs it for you (you never type these lines): a test run of a bank file, a transaction
that waits for your decision, and a closed year that catches an edit. Every line of output is real.

<p align="center"><img src="docs/img/control.svg" alt="Terminal: a test run that would add 7 transactions with 1 waiting for a decision; an edit of the locked year 2024 makes check.all fail; git checkout undoes it" width="880"></p>

## What bookbot does, and what it replaces

**It does:**

- **Imports your transactions** from a CSV or OFX download, a Rocket Money or Mint export, or a SimpleFIN bank feed.
  A transaction that is already in the books is skipped, so overlapping files are fine.
- **Sorts them into categories** with your rules, first, before any AI. A transaction that no rule places waits for
  you, marked `!`, so nothing is guessed.
- **Checks the books** each time: the books add up, the balances match the bank, closed periods have not changed.
  If a check fails, the change is undone.
- **Seals closed months and years.** An edit of a sealed year makes the checks fail and names the entry.
- **Keeps the history.** Each import is a git commit. A daily run writes a short log and a morning summary.
- **Shows your money** in Fava, with starter dashboards: net worth, spending, income and expenses, cash and cards,
  and the transactions that wait for you.
- **Lets an agent help, safely.** Claude (or another MCP client) gets bookbot's operations as tools. Each tool that
  writes asks you for the word. An audit log records every call.

**It replaces:** the spreadsheet of your finances; the history that sits in a budgeting app (Mint closed in March
2024, and its export still imports); a pile of bank statements at tax time; categorizing by hand; and the hope that
last year's numbers did not change.

**It does not replace:** a budgeting app with envelopes and alerts, a phone app, bill negotiation or subscription
cancelling, invoicing and payroll, or books shared by several people. bookbot is for one person (or one small
business) on one computer.

## How it compares

Checked in December 2026. Prices and features change: see the sources below the table.

| | **bookbot** | **QuickBooks Online** | **Rocket Money** | **Claude Personal Finance** |
|---|---|---|---|---|
| What it is | Books as plain text on your computer, with an agent that you approve | Accounting software for businesses, in Intuit's cloud | A budgeting and subscription app | A read-only view of your bank data inside Claude (US beta) |
| Price | Free and open source (MIT). The guided setup and the agent use your Claude plan (or any MCP client, or none). SimpleFIN bank feed optional, about $15 a year | From $38 to $340 a month; a limited free tier | Free; paid tiers | Included in Claude Pro and higher |
| Setup | 30 to 60 minutes with Claude, in Terminal | Sign up online | Sign up, phone or web | Link banks in the Claude app |
| Bank connection | Downloaded files, or SimpleFIN (paid) | Built in | Built in | Built in (Plaid) |
| Phone app | No | Yes | Yes | The Claude app |
| Where your data lives | Files on your computer, in git | Intuit's cloud | Rocket Money's cloud | Anthropic and Plaid |
| Leaving | The files are the export | Excel reports and lists; read-only for a year after you cancel | A CSV of transactions | Chats; the dashboard is not in the data export yet |
| Double-entry books | Yes | Yes | No | No |
| How an AI changes your books | A test run first; then you type a word the agent cannot type | Intuit's agents propose and you approve in the app; its Claude connector asks before each write | Its assistant, Rowan, was developed with Anthropic | It does not: read-only |
| Closed periods | Sealed by a digest; an edit fails the checks | Closing date with a password | – | – |
| AI independence | Calls no model; any MCP client, or none | Intuit's AI platform; you can also connect Claude or another assistant | Its own assistant | Claude only |

**Pick another tool when:**

- you run a business with invoices, payroll, several users, or an accountant who works in QuickBooks: QuickBooks;
- you want subscription cancelling, bill negotiation and a phone app: Rocket Money;
- you only want to ask questions about your spending, with nothing to install: Claude Personal Finance. It reads; it
  keeps no books;
- you want a budget with envelopes: YNAB or Monarch;
- you want plain-text books and no agent: Beancount and Fava alone, or hledger, are enough. bookbot adds sealed
  periods, importers that skip what is already booked, and a refresh that undoes itself when a check fails. All of
  that works with no agent at all.

<details>
<summary>Sources (December 2026)</summary>

- QuickBooks Online: [pricing](https://quickbooks.intuit.com/pricing/),
  [the Claude connector](https://quickbooks.intuit.com/learn-support/en-us/help-article/accounting-bookkeeping/use-quickbooks-connector-claude/L3YBlo6Ht_US_en_US),
  [the accounting agent](https://quickbooks.intuit.com/global/resources/product-update/quickbooks-accounting-agent/),
  [after you cancel](https://quickbooks.intuit.com/learn-support/en-us/help-article/access-permissions/happens-quickbooks-online-data-cancel/L6qDpbE1B_US_en_US),
  [export](https://quickbooks.intuit.com/learn-support/en-ca/help-article/list-management/export-data-reports-lists-quickbooks-online/L1xleDrLp_CA_en_CA),
  [closing date](https://quickbooks.intuit.com/learn-support/en-us/help-articles/change-the-closing-date-password/00/239369),
  [GenOS models](https://www.intuit.com/blog/technology/accelerating-development-velocity-with-major-enhancements-to-genos/).
- Rocket Money: [pricing](https://help.rocketmoney.com/en/articles/2217739-how-much-does-rocket-money-cost),
  [export](https://help.rocketmoney.com/en/articles/10296106-exporting-transactions),
  [Rowan](https://www.rocketmoney.com/learn/personal-finance/what-is-rowan).
- Claude Personal Finance: [help center](https://support.claude.com/en/articles/18185620-use-personal-finance-in-claude),
  [Plaid](https://plaid.com/blog/plaid-anthropic-financial-insights-in-claude/).
- SimpleFIN Bridge: [bridge.simplefin.org](https://bridge.simplefin.org). Mint:
  [closing](https://www.nerdwallet.com/article/finance/mint-app-closing-what-it-means-how-to-pick-a-new-budget-service).

</details>

## Privacy

Your books stay on your computer, and in your git remote if you add one. When you use an agent, the agent sees each
tool result, and the MCP client sends it to the provider of the model. So balances, payees, amounts and account
names leave your machine. Use an agent only with a provider whose terms you accept for your books. `--read-only` does
not change what the agent can read. The audit log and the token file stay on your machine.

A connector talks only to the service of its step: SimpleFIN Bridge for `simplefin` (you sign up there), the
explorer that you name for `evm`. `csv` and `ofx` read local files and make no request. `bookbot doctor` makes no
request; `bookbot doctor --online` asks GitHub for the newest version tag of bookbot.

---

*The rest of this page is for people at ease with a terminal. If you set up with Claude, you can stop here: Claude
has the details.*

## Quickstart for the terminal (5 minutes)

For people at ease with a terminal. You need [uv](https://docs.astral.sh/uv/), git, and macOS or Linux (on Windows,
use WSL). You do not need Python: uv brings its own.

**bookbot is not on PyPI yet. The name `bookbot` on PyPI is another project: do not run `pip install bookbot`.** The
package is `bookbot-ledger`; the command and the import name are `bookbot`. Install it from the version tag:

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
years match the snapshot. Now try the lock: change the payee or the narration (a text in quotes) of one entry in
`books/personal/years/2024.beancount`, then:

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

Open <http://127.0.0.1:5077> and choose "Bookbot" in the sidebar (port 5000, Fava's default, is often taken by
AirPlay on a Mac). Ctrl-C stops Fava. Each button runs an operation. The buttons run dry runs only until you set
`fava: {writes: true}` in `books.yaml`. Read [SECURITY.md](SECURITY.md) before you do that.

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
word. That needs an MCP client that can ask the person (MCP form elicitation). [docs/mcp.md](docs/mcp.md) has the setup for
Claude Code and Claude Desktop, a test for your client, and the token commands.

**Already keep Beancount books?** Point `books.<id>.main` in `books.yaml` at your main file
([docs/config-reference.md](docs/config-reference.md)). Each step of a refresh writes only the files of its
`writes` list. `bookbot report.determinism` shows, month by month, how many imported transactions a rule
posted and how many a person decided.

### Your own books

`bookbot init ~/books` makes an empty repo, with an `inbox/` folder for the files of your bank. Then add a step to
`sources.yaml` that names a connector, and run its test run: `bookbot pipeline.execute --only <step>`.
[docs/personal-finance-guide.md](docs/personal-finance-guide.md) walks through it, from the account tree to the
year lock. [docs/connectors.md](docs/connectors.md) has each connector.

## Install

In a uv project (to pin the version in `uv.lock`):

```
uv add "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.5.0"
uv run bookbot init .
```

In a uv project, run each command with `uv run`. `bookbot init` sees the project (a `uv.lock` or a
`pyproject.toml`) and writes `.mcp.json` and `.pre-commit-config.yaml` with `uv run ...` (`--uv`, `--no-uv`; see
`docs/init.md`). When bookbot is on PyPI, the install line becomes
`uv tool install --with-executables-from beancount,beanquery,fava "bookbot-ledger[fava,mcp]"`.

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
| Any agent: `bookbot mcp setup --client opencode` and `--client generic`, and a guide for other agents and local models ([docs/agents.md](docs/agents.md)) | new in 0.5 |
| Six starter dashboards in Fava (fava-dashboards), written and turned on by `bookbot init` ([docs/dashboards.md](docs/dashboards.md)) | new in 0.5 |
| Set up with Claude: a guide that Claude follows with a person who is new to this ([docs/setup-with-claude.md](docs/setup-with-claude.md)) | new in 0.5 |
| Plugins: packages that add operations and connectors, turned on in `books.yaml`, with the command line as the default surface of a plugin of another package ([docs/plugins.md](docs/plugins.md)) | new in 0.5 |
| The host kit: public names for a repo with its own MCP server or engine ([docs/host-kit.md](docs/host-kit.md)) | new in 0.5 |
| The Bookbot page of Fava, with a localhost guard. Writes off by default. | since 0.4 |
| The rule engine (`bookbot.rules`), used by the connectors and as a library | since 0.4 |
| A review queue: decide waiting lines, and add a rule, from the CLI, MCP and Fava | later |
| Roles for MCP tokens (reader, bookkeeper) | later |

## Under the hood

- **Typed-word approval.** Each operation that writes is a dry run by default. Over MCP, a real write shows you the
  dry run and asks you to type a word (`RUN`, `REFRESH`). The agent cannot type it. A client that cannot ask you
  gets a refusal, and nothing is written. On the command line, a real write needs `--no-dry-run`.
- **Locked periods.** `bookbot periods.lock` locks a closed month or year with a digest of its entries. Then
  `bean-check` fails when an entry of that period changes, and the error names the file and the line. Only you lock
  and relock: `periods.lock` is a command for the terminal, not an MCP tool and not a Fava button.
- **An audit trail.** The books live in git. A refresh commits only the files on its allowlist. `audit.commits`
  lists the commits that changed other files and have no good signature. The MCP server writes each call to an
  insert-only audit log.
- **Deterministic first.** Rules and checks decide before an agent uses judgment. A refresh runs the checks and puts
  back each file that it changed if a check fails. No part of bookbot calls a model.
- **The same operations everywhere.** Each operation is one typed function. The command line, the MCP server and the
  Bookbot page of Fava call the same code and give the same JSON.

## Docs

- [`docs/README.md`](docs/README.md): the list of all docs.
- [`docs/concepts.md`](docs/concepts.md): operations, dry runs and words, surfaces, locks, the pipeline, checks.
- [`docs/agents.md`](docs/agents.md): any AI agent, a local model, or none; Windows with WSL.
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

bookbot is MIT ([LICENSE](LICENSE)). It imports Beancount, which is GPL-2.0, as a dependency. bookbot does not include code
of Beancount.
