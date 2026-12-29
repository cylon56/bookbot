# bookbot docs

These docs are for bookbot 0.6. Start with the main `README.md`: "Start with Claude" if you are new to the
terminal, else the quickstart.

## Start

- [`concepts.md`](concepts.md): operations, dry runs and confirm words, the surfaces (CLI, MCP, API, Fava),
  command-line-only operations, locks and the snapshot, the pipeline and the run log, checks.
- [`agents.md`](agents.md): use bookbot with any AI agent (OpenCode, Codex, Copilot, ...), a local model, or none;
  and the paths for Windows (native, or WSL).
- [`setup-with-claude.md`](setup-with-claude.md): the guide for an agent that sets up the books with a person who is
  new to this, on macOS, Linux or Windows: alone, or a helper for a household. Bank exports and SimpleFIN, the
  guided monthly routine, the Claude desktop app on Windows, and Claude with Chrome. The paste-in prompt of the README
  fetches it.
- [`finding-records.md`](finding-records.md): where bank and card statements are, four ways to find them
  (Downloads, Google Drive, email receipts, Claude in Chrome), who does what, and the limits.
- [`demo-household.md`](demo-household.md): rehearse the household demo: what to press in the browser, what to say to
  Claude, what appears, what to do when it does not, and a hands-on checklist for Windows.
- [`two-devices.md`](two-devices.md): two computers (Linux and Windows, or a Mac) without merge conflicts: one primary
  device, a one-way backup, a read-only view on the other, and how to move the primary device.
- [`init.md`](init.md): `bookbot init`. The files of a new repo, the rules for agents, and the demo. The launcher "My
  Books", the books at sign-in, and `bookbot update`.
- [`dashboards.md`](dashboards.md) (0.5): the starter dashboards in Fava that `init` writes. What each page shows, how
  the numbers are made, and how to change them. Your banks and files, automatic checks and settings in the browser.
- [`export-and-view.md`](export-and-view.md): a summary of a year for your CPA (`export.summary`, `bookbot export`:
  CSV files and a printable page) and `bookbot view`, a read-only page of the books with no server.
- [`personal-finance-guide.md`](personal-finance-guide.md): personal books, step by step, in a terminal (the guide
  for power users). The account tree, history
  from bank files, rules, balance assertions, the monthly close, the year lock, Fava, agents, scheduling, backups.

## Reference

- [`config-reference.md`](config-reference.md): each key of `books.yaml` and `sources.yaml`, the step report, the
  environment variables and the conventions of the command line.
- [`locks.md`](locks.md): `periods.lock`, `periods.list`, relocks, and the load cache.
- [`mcp.md`](mcp.md): the MCP server, its tokens, the setup of Claude Code and Claude Desktop, and the audit log.
- [`connectors.md`](connectors.md) (0.5): connector steps. SimpleFIN bank sync, and the pages of
  [`csv`](connectors/csv.md) (16 presets of banks and apps), [`ofx`](connectors/ofx.md) (OFX and QFX),
  [`qif`](connectors/qif.md) (Quicken, Microsoft Money, GnuCash), [`prices`](connectors/prices.md) (the exchange rates
  of the European Central Bank) and [`evm`](connectors/evm.md).
- [`plugins.md`](plugins.md) (0.5): turn a plugin on, see what is wrong, write one. The API in `bookbot.api`. An
  example plugin: [`../examples/bookbot-hello`](../examples/bookbot-hello).
- [`host-kit.md`](host-kit.md) (0.5): for a repo with its own MCP server or ingestion engine. The names in
  `bookbot.api.host`.
- `bookbot help` and `bookbot help --json`: the operations of your repo, with their inputs.
- `bookbot doctor`: checks the machine and the books, and says what to fix.

## Project

- [`../SECURITY.md`](../SECURITY.md): the threat model and the security settings. Read it before you use the Fava
  page or the MCP server.
- [`../CHANGELOG.md`](../CHANGELOG.md): what changed in each version, and what a repo must do.
- [`../CONTRIBUTING.md`](../CONTRIBUTING.md): set up, test and send a change.
- [`releasing.md`](releasing.md): how the maintainer makes a release.
