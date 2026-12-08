# bookbot docs

These docs are for bookbot 0.4. Start with the quickstart in the main `README.md`.

## Start

- [`concepts.md`](concepts.md): operations, dry runs and confirm words, the surfaces (CLI, MCP, API, Fava),
  command-line-only operations, locks and the snapshot, the pipeline and the run log, checks.
- [`init.md`](init.md): `bookbot init`. The files of a new repo, the rules for agents, and the demo.
- [`personal-finance-guide.md`](personal-finance-guide.md): personal books, step by step. The account tree, history
  from bank files, rules, balance assertions, the monthly close, the year lock, Fava, agents, scheduling, backups.

## Reference

- [`config-reference.md`](config-reference.md): each key of `books.yaml` and `sources.yaml`, the step report, the
  environment variables and the conventions of the command line.
- [`locks.md`](locks.md): `periods.lock`, `periods.list`, relocks, and the load cache.
- [`mcp.md`](mcp.md): the MCP server, its tokens, the setup of Claude Code and Claude Desktop, and the audit log.
- [`connectors.md`](connectors.md) (0.5): connector steps. SimpleFIN bank sync, and the pages of
  [`csv`](connectors/csv.md), [`ofx`](connectors/ofx.md) and [`evm`](connectors/evm.md).
- [`plugins.md`](plugins.md) (0.5): turn a plugin on, see what is wrong, write one. The API in `bookbot.api`.
- [`host-kit.md`](host-kit.md) (0.5): for a repo with its own MCP server or ingestion engine. The names in
  `bookbot.api.host`.
- `bookbot help` and `bookbot help --json`: the operations of your repo, with their inputs.

## Project

- [`../SECURITY.md`](../SECURITY.md): the threat model and the security settings. Read it before you use the Fava
  page or the MCP server.
- [`../CHANGELOG.md`](../CHANGELOG.md): what changed in each version, and what a repo must do.
- [`../CONTRIBUTING.md`](../CONTRIBUTING.md): set up, test and send a change.
- [`releasing.md`](releasing.md): how the maintainer makes a release.
