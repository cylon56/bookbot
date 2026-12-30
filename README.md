# bookbot

<!-- mcp-name: io.github.cylon56/bookbot -->

[v0.7.0](CHANGELOG.md) · [MIT](LICENSE) · [Beancount](https://beancount.github.io/) · [AI optional](docs/agents.md)

**Your money, in plain text, on your own computer.**

Turn bank downloads into double-entry books that you can read in a text editor. See where your money went in eight
dashboards. Let Claude help with the odd transactions, or run the whole thing locally without AI. **You keep the
pen.**

[Start with Claude](#start-with-claude) · [Five-minute demo](#terminal-demo) · [Keep it local](#keep-it-local)

<sub>macOS, Linux, and **provisional native Windows** (Intel and AMD, Python 3.11.5 to 3.14 — what a household
uses is tested in CI on Windows, awaiting real-world hand-testing). WSL is an untested Linux option, including on ARM
([docs/agents.md](docs/agents.md#windows)).</sub>

## See your month

<p align="center"><img src="docs/img/dashboard-overview.png" alt="The Overview dashboard of the demo book in Fava: net worth, this month's spending, income, savings rate, transactions to decide; net worth by month; income and expenses by month; spending by category; the largest expenses" width="880"></p>

The demo book in Fava (pictures of v0.6.1, from before the new pages of v0.7.0): two years of invented, fixed
transactions. December shows $958 of spending, through the newest entry. Is that typical?

<details>
<summary>How does spending compare with last year?</summary>

<p align="center"><img src="docs/img/dashboard-spending.png" alt="The Spending dashboard of the demo book: this month, the monthly average, the year so far against last year, and spending by category for each of the last 12 months" width="880"></p>

No. The monthly average of the 12 months before December is $3,569. December has no Home spending yet. The year
so far is $1,808 below the same months of 2024.

</details>

`bookbot init` adds eight pages to each new book: Overview, Money flow, Transactions, To sort, Accounts, More charts,
Data & Connections, and Settings ([docs/dashboards.md](docs/dashboards.md)). With `bookbot open` you can also sort,
rename and split transactions in the browser, add cash, and bring in new lines from your banks: a preview in plain
sentences, one click to save, and Undo. You can add a new bank connection or bank file there too. That one changes
`sources.yaml`, which no Undo takes back, and its preview says so before you save.

## Why bookbot

- **The files are the export.** Your books are Beancount files: plain text, double-entry, an open format. No
  account, no cloud, no subscription.
- **Your rules get first pass.** Bring CSV exports (presets for 16 banks and apps, from Chase to YNAB), OFX, QFX or
  QIF files, or an optional paid SimpleFIN feed. An import ID from each source skips lines already booked. A line
  that no rule knows gets the flag `!`. bookbot does not guess.
- **Change models without moving your books.** bookbot calls no AI model. It speaks MCP, an open standard. Use
  Claude, OpenCode, Codex, a local model on Ollama, or no AI at all.
- **You approve each change.** An import, an edit, a rule or an undo shows a preview first. In the browser you then
  click to save. With an AI app you type its word (`REFRESH`, `DECIDE`, ...) in a form from the bookbot server, which
  the app shows to you, not to the model. Never type it in the chat. A client with no form gets a refusal. On the
  command line `--no-dry-run` makes the write, and three commands need their word too (`--confirm APPLY`, `CASH` or
  `CONNECT`). The automatic morning check adds new lines without asking each time. It is off until you turn it on.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/how-it-works-dark.svg">
  <img src="docs/img/how-it-works-light.svg" width="880" alt="Outside your computer, the AI agent and the source of your transactions can be swapped. On your computer, bookbot tests every change, and only you let an MCP change into your books, by typing a word that the agent cannot type. Your books are plain text files in git, and closed years are locked.">
</picture>

<sub>The path with an assistant. A local model moves the agent onto your computer. With no AI, you run the
commands yourself.</sub>

## Pick your path

### Start with Claude

No terminal, Beancount or git experience needed. Claude Code (Claude in your terminal) types the commands and
explains each step. You decide.

- **Time:** 30 to 60 minutes, and a paid [Claude](https://claude.com/pricing) plan (Pro or higher).
- **Demo first.** You can stop after the demo.
- **Before real data,** read [What stays local](#what-stays-local).
- **Keep command approvals on.** Never paste a password, a bank login or a token.
- **For someone else?** A household book (`init --household`) adds plain accounts, double-click launchers and
  plain-words skills, then locks Claude Code down ([docs/init.md](docs/init.md#a-household---household)). To show
  it first, rehearse the household demo: [docs/demo-household.md](docs/demo-household.md).

Claude Code is tested and shows the form. Claude Desktop is not tested: keep it read-only until you check
its form ([docs/mcp.md](docs/mcp.md)).

<details>
<summary>The Terminal steps, one at a time</summary>

**1. Open Terminal.** On a Mac, press <kbd>⌘</kbd> <kbd>Space</kbd>, type `Terminal`, press <kbd>Return</kbd>. On
Linux, open your terminal app. On Windows (provisional), open PowerShell; on an ARM PC, or if you prefer Linux
tools, set up WSL first and open Ubuntu ([docs/agents.md](docs/agents.md#windows)).

**2. Install Claude Code.** It is a different program from the Claude app, but it uses the same plan and the same
sign-in. This line is Anthropic's official installer, from [claude.com/claude-code](https://claude.com/claude-code).
Copy it, paste it in Terminal (<kbd>⌘</kbd> <kbd>V</kbd> on a Mac), and press <kbd>Return</kbd>:

```
curl -fsSL https://claude.ai/install.sh | bash
```

In Windows PowerShell, the line is `irm https://claude.ai/install.ps1 | iex`.

Close the Terminal window (<kbd>⌘</kbd> <kbd>W</kbd>) and open a new one. On a Mac, if the new window says
`command not found: claude` at step 3, paste this line, press Return, and try step 3 again:

```
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zprofile && exec zsh -l
```

**3. Start the setup.** Copy this whole line, paste it in Terminal, press Return:

```
mkdir -p ~/books && cd ~/books && claude "Set up bookbot for me, step by step. I am new to the terminal. First read the whole guide with: curl -fsSL https://raw.githubusercontent.com/cylon56/bookbot/v0.7.0/docs/setup-with-claude.md and then follow it from step 0, stopping at each checkpoint. Never ask me for a password, a bank login or a token, and never make a real change to my books without my approval."
```

In Windows PowerShell, the start of the line differs. The books go in `C:\Users\<you>\books`, outside OneDrive:

```
mkdir ~\books -Force; cd ~\books; claude "Set up bookbot for me, step by step. I am new to the terminal. First read the whole guide with: curl.exe -fsSL https://raw.githubusercontent.com/cylon56/bookbot/v0.7.0/docs/setup-with-claude.md and then follow it from step 0, stopping at each checkpoint. Never ask me for a password, a bank login or a token, and never make a real change to my books without my approval."
```

That is the only line you paste to start. The first time, Claude Code asks you to pick colors (any choice is fine)
and to sign in (choose your Claude account with a subscription). Your browser opens: click Authorize, then come
back. When it asks whether you trust the folder `books`, say yes. It is empty, and it will hold your books.

Before each command, Claude Code asks **"Do you want to proceed?"** Press Return for **1. Yes**, or press Esc and
ask what it does. Do not choose "Yes, and don't ask again": those questions keep you in control.

If you stop halfway, open Terminal and type `cd ~/books && claude --continue`. If Claude says that you reached your
usage limit, nothing is broken: wait until the time it shows, then continue.

| | Claude does | You do |
|---|---|---|
| 1 | Checks your computer and installs what is missing (Apple's developer tools, uv, bookbot). It asks first. | Read what it will install, then approve (or ask first). Type your Mac password only in the macOS window if asked, never in chat. |
| 2 | Makes the demo book with invented data, and opens it in Fava, a web page on your computer. | Look around. |
| 3 | Asks about your banks and cards (names only), where your transactions come from, and the start date. | Answer. |
| 4 | Makes your books in `~/books`, with your accounts. | Check the account list. |
| 5 | Is instructed to read only the shape of your bank file (columns and categories, no amounts). Proposes a mapping and shows a test run. | Put the file in `inbox`. Approve the mapping. |
| 6 | Gives you the commands that connect Claude to your books. | Run them: type `!`, paste, press Return. If there is a token, it goes straight into your keychain. Claude never sees it. |
| 7 | Asks bookbot to import the file. | Read the test run in the form from bookbot, and type `REFRESH`. |
| 8 | Shows the lines that no rule could place, with a proposal for each. | Decide. When a decision repeats, Claude proposes a rule and you approve it. |
| 9 | For a household: shows the launchers and the lock-down, and gives you their commands. | Run them. Then Claude in that folder cannot run commands, change files or use the web. |

Claude follows [docs/setup-with-claude.md](docs/setup-with-claude.md). Read it first if you like: it lists what
Claude must never do.

</details>

<a id="terminal-demo"></a>

### Five-minute demo

For people at ease with a terminal. You need git and [uv](https://docs.astral.sh/uv/), which brings its own Python.

| | macOS | Linux | Windows (provisional) |
|---|---|---|---|
| git | `xcode-select --install` | `sudo apt install git` | `winget install --id Git.Git -e` |
| uv | `curl -LsSf https://astral.sh/uv/install.sh \| sh` | the same line | `irm https://astral.sh/uv/install.ps1 \| iex` |

**The name `bookbot` on PyPI is another project: never run `pip install bookbot`.** The package is
`bookbot-ledger`, and it is not on PyPI yet. Install it from the version tag (these blocks are for macOS, Linux or
Git Bash; in PowerShell, one line per command, `;` for `&&`):

```
uv tool install --python 3.13 --with-executables-from beancount,beanquery,fava \
  "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.7.0"
bookbot doctor           # checks the setup and says what to fix
```

Make the demo book and check it:

```
bookbot init mybooks --demo
cd mybooks
git init && git add -A && git commit -m "bookbot init --demo"
bookbot check.all
bookbot fava             # Fava on 127.0.0.1, port 5077 or the next free one
```

`check.all` prints one JSON line with `"ok": true`. `bookbot fava` opens the **Dashboards** page in your browser.
Ctrl-C stops Fava. For your own books, `bookbot open` starts the pages that can save, and opens them.

**Try breaking last year.** 2024 is locked. In any text editor, change a payee (a text in quotes) in
`books/personal/years/2024.beancount`, and save. Then:

```
bookbot check.all        # "ok": false. The error names the entry and the relock command.
git checkout -- books/personal/years/2024.beancount    # undo the edit of this one file
bookbot check.all        # "ok": true again
```

<details>
<summary>The Bookbot page in Fava, a uv project, and requirements</summary>

The Bookbot page runs operations from buttons. It loads code, so `init` does not turn it on:

```
echo '2024-01-01 custom "fava-extension" "bookbot.fava.ops_ext"' >> books/personal/accounts.beancount
```

In Windows PowerShell 5.1, add that line with a text editor instead: its `>>` writes UTF-16, which breaks a
`.beancount` file.

The buttons run dry runs only, until you set `fava: {writes: true}` in `books.yaml`. Read [SECURITY.md](SECURITY.md)
first. Use port 5077: port 5000, Fava's default, is often taken by AirPlay on a Mac.

To pin the version in a uv project (set `requires-python = ">=3.11.5"` in its `pyproject.toml`):

```
uv add "bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v0.7.0"
uv run bookbot init .
```

`bookbot init` sees the project and writes `.mcp.json` and `.pre-commit-config.yaml` with `uv run ...`
([docs/init.md](docs/init.md)).

- Python 3.11.5 or later, on Linux, macOS, or provisional native Windows (an ARM PC uses WSL —
  [docs/agents.md](docs/agents.md#windows)). The install line names `--python 3.13`: Beancount 3.2.3 ships wheels for
  Python 3.11 to 3.14, and with a newer Python uv builds it from source, which needs tools (`flex`, `m4`) that most
  computers do not have.
- On Windows, CI tests Python 3.13 automatically: file locks, writes and rollback, edit tools, Windows Credential
  Manager, MCP token store and `bookbot mcp client-check`, `connectors.peek`, mappings, custom dashboards,
  `init --demo` and `check.all`; the CSV, OFX and QIF imports, `sources.add`, `bookbot view`, `export`, `shortcut`
  and `lock-household` (and `--unlock`); and a household from `init --household` to a committed import, imported
  again with no new line; the server of the household pages, with a save and its undo, the connection of a bank with a
  made-up SimpleFIN server, the task at sign-in, and `bookbot update`. Not run on Windows CI: the real SimpleFIN
  service, `scripts/windows/setup-bookbot.cmd`, the tests of the pages in a real browser (Linux and macOS run them),
  and what needs Node (the build of the pages and the tests of their code). Native Windows support stays provisional
  in v0.7.0, until a person has used it on a physical Windows PC.
- bookbot sets no upper pin. It excludes Beancount 3.2.1 and 3.2.2 (they change lock digests), and it needs Fava
  1.31 or later and fava-dashboards 2.0.3 or later.

</details>

### Keep it local

**No AI at all.** Every operation is a command. `bookbot pipeline.execute --only <step>` previews an import, and
`--no-dry-run` makes it real. Rules, checks, locks and dashboards need no model.

**A model on your computer.** Run `gpt-oss:20b` on [Ollama](https://ollama.com) (16 GB of memory or more), through
OpenCode or `ollama launch claude`. Your books go to no model provider. It is slower, and best for the routine. A
full local session is not tested yet.

**Another cloud agent.** These are not local. Codex CLI, GitHub Copilot and Goose document the form, but are not
tested with bookbot yet; OpenCode's config is checked. Without a form, you make each change on the command line
([docs/agents.md](docs/agents.md)).

<details>
<summary>Connect an agent over MCP yourself</summary>

`init` wrote `.mcp.json`: an MCP server named `books` that runs `bookbot-mcp --root .`. Its token lives in your
computer's safe for secrets (the macOS Keychain, the Linux Secret Service, or the Windows Credential Manager), and no
file or environment variable holds it. On WSL without a keychain, use an
environment variable ([docs/agents.md](docs/agents.md#windows)).

```
bookbot mcp token mint --name laptop --keychain        # it prints no secret
bookbot mcp setup --client claude-code                 # a dry run: the diff of the client config
bookbot mcp setup --client claude-code --no-dry-run
```

The clients are `claude-code`, `claude-desktop`, `opencode` and `generic`. Start the agent in `mybooks` and ask:
"Call whoami, then run check_all." If the server cannot start, it serves one tool, `setup_problem`, that says why.
`bookbot mcp client-check` starts the real MCP server on a copy of the demo book (`--root .`: a copy of your books)
and proves its promises with a scripted MCP client; it does not test your AI app's form. [docs/mcp.md](docs/mcp.md)
has a test for your client.

</details>

## Can the books balance if I haven't decided what I bought?

**Yes. Can you lock that month? No.**

In this sample card import, 7 new charges arrive. Rules place 6. The seventh, `$38.99 at NEW HOBBY SHOP`, matches
no rule. bookbot posts it to `Expenses:Uncategorized` with the flag `!`. Both sides are there, so the books balance.
The line waits on the **To sort** dashboard, and `periods.lock` refuses its month until you decide.

<p align="center"><img src="docs/img/control.svg" alt="Terminal: a test run of a sample card import on a copy would add 7 transactions with 1 waiting for a decision; an edit of the locked year 2024 makes check.all fail; git checkout undoes it" width="880"></p>

<sub>A sample card import (not shipped with `init --demo`), tested on a copy. Then an edit of locked 2024, and the
undo.</sub>

### What stands behind the numbers

- **At import.** A test run checks the new lines on a copy. If a check fails on a real refresh, the tracked files
  that the run changed go back, and new allowlisted files it wrote are removed. A `BALANCE DRIFT` alert only warns:
  the bank's balance differs, and the checks can still pass. A `balance` entry in your books that fails stops the
  refresh.
- **At close.** Only you lock a period, with `bookbot periods.lock` in your terminal: no MCP tool, no Fava button.
  The lock holds a SHA-256 fingerprint. A snapshot of closed periods must also agree ([docs/locks.md](docs/locks.md)).
- **History.** The books live in git. A commit holds only allowlisted files, an undo is a new commit, and the MCP
  server keeps its own audit log.

bookbot is bookkeeping software, not tax or accounting advice.

## What stays local

Your books stay on your computer, and in your git remote if you add one. bookbot has no cloud service: its MCP
server runs on your computer. File imports (CSV, OFX, QFX, QIF) make no request. SimpleFIN, EVM and exchange-rate
steps talk only to their own service.

With a cloud AI, the model provider (for Claude, Anthropic) sees each tool result: balances, payees, amounts.
`--read-only` does not change that. With a local model, your books go to no model provider.

The typed word guards writes through MCP, not commands or file edits by the agent: your agent's approvals guard
those. [SECURITY.md](SECURITY.md) explains each guard and its limits.

`bookbot view` and `bookbot export` make a read-only page and a CPA pack
([docs/export-and-view.md](docs/export-and-view.md)). Use Claude in Chrome only on read-only pages, in a profile with
no bank sign-in ([why](docs/setup-with-claude.md#using-claude-with-chrome-optional)).

## When to use something else

- **Invoices, payroll, several users, or an accountant in QuickBooks:** use QuickBooks.
- **Budget envelopes, bill alerts, a phone app:** use YNAB, Monarch or Rocket Money.
- **Only questions about your spending:** Claude's Personal Finance reads, but keeps no books.
- **Plain-text books, nothing more:** Beancount and Fava alone, or hledger.

bookbot is for one person or one small business, on one computer ([two computers](docs/two-devices.md)). At tax
time, keep your bank statements: they stay the source.

## Already have a ledger?

Point `books.<id>.main` in `books.yaml` at your main file ([docs/config-reference.md](docs/config-reference.md)).
A refresh commits only the files listed in `writes`.
`bookbot report.determinism` shows, by month, how many imported lines a rule posted and how many a person decided.

The command line, the MCP server and the Fava page call the same typed operations and return the same JSON. Plugins
add operations and connectors ([docs/plugins.md](docs/plugins.md), [`examples/bookbot-hello`](examples/bookbot-hello)).

## Docs

- [All docs](docs/README.md) · [Concepts](docs/concepts.md) ·
  [Personal finance guide](docs/personal-finance-guide.md) · [Config reference](docs/config-reference.md) ·
  [Two devices](docs/two-devices.md)
- Data: [Connectors](docs/connectors.md) ([CSV](docs/connectors/csv.md), [OFX](docs/connectors/ofx.md),
  [QIF](docs/connectors/qif.md), [ECB exchange rates](docs/connectors/prices.md), [EVM](docs/connectors/evm.md)) ·
  [Dashboards](docs/dashboards.md) · [Export and view](docs/export-and-view.md) · [Locks](docs/locks.md) ·
  [Init](docs/init.md)
- Agents: [Any agent or none](docs/agents.md) · [MCP](docs/mcp.md) · [Setup with Claude](docs/setup-with-claude.md) ·
  [Household demo](docs/demo-household.md) · [Finding records](docs/finding-records.md) · [Host kit](docs/host-kit.md)
- Project: [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md) · [CONTRIBUTING.md](CONTRIBUTING.md)

**After an upgrade** of bookbot or Beancount, run the first check with `BEANCOUNT_DISABLE_LOAD_CACHE=1`, or delete
the `.picklecache` files. Beancount's load cache does not see new plugin code (Beancount issue #449).

## License

bookbot is MIT ([LICENSE](LICENSE)). It imports Beancount, which is GPL-2.0, as a dependency. bookbot does not
include code of Beancount.
