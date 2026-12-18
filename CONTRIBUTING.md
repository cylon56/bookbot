# Contributing to bookbot

Thank you for your help. This file tells you how to set up, test and send a change.

- A question or an early idea: use Discussions.
- A bug or a feature: open an issue with the form.
- A security problem: do not open a public issue. Send a private report (see `SECURITY.md`).
- A large change: open an issue first, so that we agree on the plan before you write the code.

All people in this project follow the `CODE_OF_CONDUCT.md`.

## Set up

You need Python 3.11.5 or later, Linux, macOS, or Windows (provisional; WSL is an untested option), and
[uv](https://docs.astral.sh/uv/).

```
git clone https://github.com/cylon56/bookbot
cd bookbot
uv sync
```

`uv sync` installs bookbot with its extras (`fava`, `mcp`) and the `dev` group (pytest).

`uv.lock` pins the versions of the dependencies for CI and the release. It is not a pin for users: the package sets
no upper pins. Update it with `uv lock --upgrade` in a commit of its own, after the tests pass. The weekly CI run tests
the newest versions. `scripts/build-constraints.txt` pins the build backend (hatchling) by hash. Update it with
`printf 'hatchling\n' | uv pip compile - --universal --generate-hashes --python-version 3.11 --no-header -o scripts/build-constraints.txt`.

Some tests need Node 22 or later and `npx` (they build the dashboards with esbuild). Without them, these tests
skip.

## Run the tests

```
uv run pytest -q
```

Two markers:

- `node`: a test that starts Node or `npx`. It can need a download. It skips when `npx` or esbuild is not available.
  Set `BOOKBOT_NO_NODE=1` to skip it always, or run `uv run pytest -q -m "not node"`.
  Set `BOOKBOT_REQUIRE_NODE=1` to make such a skip a failure, as CI does on Linux and macOS.
- `live`: a test that reads live books, not a copy. This repo has no such test. A repo that holds bookbot uses the
  marker for its own tests against its real books. Do not add a live test here.

Each test that you add uses temporary files and made-up data only.

## Lint

```
uvx ruff@0.17.6 check .
```

CI runs the same command. The rules are in `pyproject.toml`. Do not run `ruff format`: the code is not formatted by
a tool, and a format of the whole tree makes the history hard to read. Keep lines at 120 columns or less.

To run the checks before each commit, install the pre-commit hooks (ruff, YAML check, end of file, gitleaks):

```
uvx pre-commit install
uvx pre-commit run --all-files
```

## Contracts that must not break

A repo that uses bookbot keeps lock digests and run logs in git. A change of these makes its old periods fail:

- the year lock digest (`tests/bookbot/test_lock_vector.py`),
- the month lock digest and the month digests of the snapshot (`tests/bookbot/test_month_lock.py`),
- the text of the run log entries (`tests/bookbot/test_format_vectors.py`).

Do not change an expected value in these tests to make your change pass. If a change must break a contract, open an
issue first. The change then needs a migration note in `CHANGELOG.md`, under "Changes that a repo must act on".

Also be careful with the security defaults in `SECURITY.md` (localhost only, writes off on the Fava page, a typed
word before each MCP write). A change that makes a default less safe needs an issue first.

## CHANGELOG and version

- A change that a user can see adds a line to `CHANGELOG.md`, in the part at the top. If the part at the top is a
  released version, start a part `## Unreleased` above it.
- Do not change `__version__` in `bookbot/__init__.py`. The maintainer sets the version and the date in the release
  commit (see `docs/releasing.md`).
- Write the line for a user: what changed, and what a repo must do, if anything.

## Commits and pull requests

- One topic for each pull request. Keep it small.
- A commit message says what changed and why.
- Signed commits are welcome (`git commit -S`), but not required.
- Fill in the pull request template: tests, CHANGELOG, contracts, AI use.

## Use of AI tools

You may use AI tools to write code, tests or docs. You are the author of what you send:

- You understand each line, and you can explain it in the review.
- You ran the tests and read the diff before you sent it.
- You say in the pull request which tool you used and for what.

Do not let an agent open issues or pull requests on its own. A change that the author cannot explain is closed.

## Write docs in plain English

The docs use short sentences and common words, close to Simplified Technical English. One idea in each sentence.
Use the active voice. Say what to do, then why. Use the same word for the same thing each time.

## For maintainers: the privacy pre-push hook

`scripts/hooks/pre-push` stops a push that adds a private word (for example a name or an account of the
maintainer's own books). It reads the words from a file outside the repo: `~/.config/bookbot/private-words.txt`, or
the file that `BOOKBOT_PRIVATE_WORDS` names. Put one word or phrase on each line (`#` starts a comment). Install it
once in each clone with `ln -s ../../scripts/hooks/pre-push .git/hooks/pre-push`. On a match it prints the file and
line, not the word, and the push does not run. A ref name or a path that has a word is never printed: it is counted,
with a command to list them in your own terminal. It reads binary files and files marked `-diff` too, and the author
and committer. If the scan fails, the push does not run. Without the list file it prints a warning and lets the push
go.
Never commit the word list, and never paste it in an issue or a log.
