<!-- Thank you. Read CONTRIBUTING.md first. A security fix: send a private report before you open a pull request. -->

## What and why

<!-- What does this change do, and why? Link the issue: "Fixes #123". -->

## Checks

- [ ] `uv run pytest -q` passes.
- [ ] `uvx ruff@0.17.6 check .` passes. I did not run `ruff format`.
- [ ] New or changed behavior has a test.
- [ ] CHANGELOG.md has a line for this change (in the part at the top). I did not change `__version__`.
- [ ] Contracts: the year and month lock digests, the month digests of the snapshot and the run log text did not
      change. If one changed, the CHANGELOG has a migration note under "Changes that a repo must act on".
- [ ] No private data: no real account names, payees, amounts, names or tokens in code, tests or fixtures.

## AI use

<!-- Did you use an AI tool for this change? Say which one and for what (for example "Claude Code wrote the first
draft of the tests"). "None" is a fine answer. You must understand each line and be able to explain it. -->

AI use:
