# bookbot

bookbot is a framework for Beancount books that agents and people run together. It is highly capable through MCP and
LLMs, and as deterministic and independent of an LLM as possible.

It is a package of its own. It imports no code of the repo that uses it.

- What changed in each version: `CHANGELOG.md`.
- The threat model and the security settings: `SECURITY.md`. Read it before you use the Fava page or the MCP kit.
- License: MIT (`LICENSE`).

## Install

bookbot is not on PyPI. The name `bookbot` there is another project: do not run `pip install bookbot`. Install this
package, `bookbot-ledger`, from a version tag of the repo:

```
uv add "bookbot-ledger @ git+https://github.com/cylon56/bookbot@v0.3.0"
```

It needs Python 3.11 or later, and Linux or macOS (it uses POSIX file locks and process groups). Windows is not
supported: there the read commands work, and each lock (ledger, run, token store) stops with an error. Use WSL.

Core dependencies: `beancount`, `pydantic`, `pyyaml`. Extras: `bookbot-ledger[mcp]` for the MCP kit, `bookbot-ledger[fava]` for the
Fava kit and the dashboard render check. bookbot sets no upper pin: the repo that uses it pins what it needs. It
excludes Beancount 3.2.1 and 3.2.2 (their interpolation changes lock digests) and needs Fava 1.31 or later (the first
Fava with a Host check).

A repo gives its facts in a `books.yaml` at its root. Then `bookbot help` lists the operations, and
`bookbot help --json` gives them as data (with the `writes` flag of each).

## Versions

The version is `__version__` in `bookbot/__init__.py`. It changes only when bookbot changes, and each version has a
part in `CHANGELOG.md`. A repo that uses bookbot pins a version (or a commit) and moves the pin on purpose.

Contracts that a version must not break without a migration: the year lock digest (`tests/bookbot/test_lock_vector.py`),
the month lock digest and the month digests of the snapshot (`tests/bookbot/test_month_lock.py`), and the text of the
run log entries (`tests/bookbot/test_format_vectors.py`).

The lock digests hash the booked numbers. A book that turns on `option "use_precise_interpolation" "TRUE"` (Beancount
3.2.3 and later) can book an elided posting to another number. Treat that change as a relock of each closed period.
