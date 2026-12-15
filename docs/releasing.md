# Releasing bookbot

The package `bookbot-ledger` goes to PyPI from GitHub Actions (`.github/workflows/release.yml`), with trusted
publishing. No PyPI token is stored anywhere. A tag `v<version>` starts the workflow. The upload waits until the
maintainer approves it.

The upload runs only when the repo variable `PYPI_PUBLISH` is `true`. Until then, a tag builds the package and makes
the GitHub Release with the files, and nothing goes to PyPI. Set the variable after the steps of part 1.

Part 1 is done one time, by the owner of the repo. Part 2 is the list for each release.

## Part 1: one-time setup

Do these steps in a browser, signed in as the owner. Some steps also have a `gh` command; use the one or the other.

### PyPI: a pending trusted publisher

1. Sign in to <https://pypi.org> with two-factor authentication on.
2. Make sure that the name is free: <https://pypi.org/project/bookbot-ledger/> must give "Not Found".
3. Open "Your account", then "Publishing". Under "Add a new pending publisher", choose "GitHub" and give:
   - PyPI Project Name: `bookbot-ledger`
   - Owner: `cylon56`
   - Repository name: `bookbot`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
4. Click "Add".

A pending publisher does not keep the name for you. The first upload makes the project. So do this step shortly
before the first release. After the first upload, the publisher is a normal publisher of the project
("Manage", then "Publishing").

The names must match the workflow exactly. If you rename `release.yml` or the environment, change the publisher too.

### GitHub: the `pypi` environment

1. Open Settings, then "Environments", then "New environment". Name: `pypi`.
2. Turn on "Required reviewers" and add yourself (`cylon56`). Do not turn on "Prevent self-review": you are the
   only reviewer.
3. Under "Deployment branches and tags", choose "Selected branches and tags". Add a rule of type "Tag" with the
   pattern `v*`. Then only a version tag can use the environment.
4. Add no secret. Trusted publishing needs none.
5. Open Settings, then "Secrets and variables", then "Actions", then "Variables". Add the repository variable
   `PYPI_PUBLISH` with the value `true`. Or: `gh variable set PYPI_PUBLISH --body true -R cylon56/bookbot`.

### GitHub: security settings

Open Settings, then "Advanced Security" (or "Code security").

1. "Private vulnerability reporting": Enable. `SECURITY.md` and the issue forms point to it.
2. "Dependabot alerts" and "Dependabot security updates": Enable.
3. "Secret Protection" (secret scanning): Enable. Then "Push protection": Enable.
4. "Code scanning", then "CodeQL analysis", then "Set up", then "Default". Keep the languages that it finds
   (Python and GitHub Actions) and the default query suite.

The same with `gh`:

```
gh api -X PUT repos/cylon56/bookbot/private-vulnerability-reporting
gh api -X PATCH repos/cylon56/bookbot \
  -f 'security_and_analysis[secret_scanning][status]=enabled' \
  -f 'security_and_analysis[secret_scanning_push_protection][status]=enabled'
gh api -X PUT repos/cylon56/bookbot/vulnerability-alerts
gh api -X PUT repos/cylon56/bookbot/automated-security-fixes
gh api -X PATCH repos/cylon56/bookbot/code-scanning/default-setup -f state=configured
```

### GitHub: Actions settings

Open Settings, then "Actions", then "General".

1. "Workflow permissions": "Read repository contents and packages permissions". Each workflow asks for more
   itself.
2. "Allow GitHub Actions to create and approve pull requests": off.
3. "Approval for running fork pull request workflows from contributors": "Require approval for all external
   contributors".

### GitHub: rules for `main` and the version tags

Open Settings, then "Rules", then "Rulesets".

1. A branch ruleset for the default branch: require a pull request, require the status checks `test (3.11)`,
   `test (3.13)`, `test (3.14)`, `test (3.15)`, `test-macos`, `test-windows`, `lint` and `secrets`, block force pushes and deletions. Add yourself to the
   bypass list if you push release commits directly.
2. A tag ruleset for `v*`: turn on "Restrict creations", "Restrict updates" and "Restrict deletions", and add
   yourself to the bypass list. A tag starts a release, so only the maintainer may make one. The `pypi`
   environment still waits for your approval.

### GitHub: features, description and topics

1. Settings, "General", "Features": turn on "Discussions", turn off "Wikis". In Discussions, keep the categories
   "Q&A", "Ideas", "Show and tell" and "Announcements". The issue forms send questions there.
2. On the repo page, "About" (the gear icon): set the description and the topics below. After the first release,
   set the website to <https://pypi.org/project/bookbot-ledger/> (or to the docs site, when there is one).

Suggested description (GitHub allows 350 characters):

> Beancount books that AI agents and people run together: locked periods, deterministic checks, MCP tools that ask
> the person before each write, and a Fava page.

Suggested topics (GitHub allows 20):

`beancount`, `fava`, `plaintext-accounting`, `double-entry-accounting`, `accounting`, `bookkeeping`,
`personal-finance`, `mcp`, `mcp-server`, `model-context-protocol`, `llm`, `ai-agents`, `python`

The same with `gh`:

```
gh repo edit cylon56/bookbot \
  --description "Beancount books that AI agents and people run together: locked periods, deterministic checks, MCP tools that ask the person before each write, and a Fava page." \
  --enable-discussions --enable-wiki=false \
  --add-topic beancount,fava,plaintext-accounting,double-entry-accounting,accounting,bookkeeping \
  --add-topic personal-finance,mcp,mcp-server,model-context-protocol,llm,ai-agents,python
```

## Part 2: each release

### Before the tag

1. Start from `main`, with CI green.
2. Make the release commit, `bookbot X.Y.Z`:
   - Set `__version__ = "X.Y.Z"` in `bookbot/__init__.py`.
   - In `CHANGELOG.md`, rename `## Unreleased` to `## X.Y.Z (YYYY-MM-DD)`. Start the part with one or two
     sentences: what the version is for, and whether the lock digests, the month digests of the snapshot and the
     run log text changed. Put "Changes that a repo must act on" first.
   - The install lines and the raw links of the docs name the new tag:
     `grep -rnE '@v[0-9]|/v[0-9][0-9.]*/docs/' README.md docs` shows `vX.Y.Z` only. The paste-in prompts of the
     README (macOS and Linux, and PowerShell) and the skill that `bookbot init` writes fetch
     `docs/setup-with-claude.md` of that tag.
   - Remove the notes for the time before the tag: `grep -rniE 'upcoming release|next release|after v?0\.[0-9]'
     README.md docs` lists them (the "Which version?" note of `docs/setup-with-claude.md`, the note at the top of the
     README, and "Windows (next release)"). Say what the released version does instead.
3. Check on your machine:

   ```
   uv run pytest -q
   uvx ruff@0.17.6 check .
   python3 scripts/changelog_section.py X.Y.Z     # The text of the GitHub Release.
   rm -rf dist && uv build --build-constraints scripts/build-constraints.txt --require-hashes
   unzip -l dist/bookbot_ledger-X.Y.Z-py3-none-any.whl   # bookbot/ and py.typed; no tests, no private files.
   tar -tzf dist/bookbot_ledger-X.Y.Z.tar.gz
   ```

   The release workflow runs the tests (with `uv.lock`, no Node) in one job, and the build in another job that runs
   no test and installs only the hashed build backend. `SOURCE_DATE_EPOCH` is the time of the commit, so the same
   commit gives the same files.
4. Run the private integration tests (the repos that use bookbot) against this commit.
5. Push the release commit to `main` and wait for CI.

### The tag

```
git tag -s vX.Y.Z -m "bookbot X.Y.Z"
git push origin vX.Y.Z
```

The tag must be `v` plus `__version__`, or the workflow stops. A signed tag is better; `-a` also works.

### The workflow

1. `test`: checks the tag, `__version__`, and the CHANGELOG part, and runs the test suite with `uv.lock` (no Node).
2. `build`: builds the sdist and wheel with hashed `build-constraints.txt` and checks the packaged files.
3. `smoke`: installs the built wheel on Ubuntu, macOS, and Windows and runs `bookbot --version`, `doctor`,
   `init --demo`, and `check.all --no-commands`.
4. `publish`: waits for you (when `PYPI_PUBLISH` is `true`). Open the run in the Actions tab, click "Review
   deployments", choose `pypi`, and approve. The job uploads to PyPI with trusted publishing and PEP 740 attestations.
5. `github-release`: makes the GitHub Release `vX.Y.Z` with the CHANGELOG part and the two files.

### After the release

1. Open <https://pypi.org/project/bookbot-ledger/>. Check the version, the text and the links.
2. Check that it installs and runs: `uvx --from bookbot-ledger==X.Y.Z bookbot help`. Check the install line of the
   README too, in a new Terminal window: `uv tool install ... @vX.Y.Z`, then `bookbot --version`, and the `curl`
   line of the paste-in prompt.
3. Check the attestations:

   ```
   uvx pypi-attestations verify pypi --repository https://github.com/cylon56/bookbot \
     pypi:bookbot_ledger-X.Y.Z-py3-none-any.whl
   ```

4. Check the GitHub Release text.
5. Move the pins of the repos that use bookbot to the new version.

### When something fails

- `build` fails: nothing was published. Fix the cause. If the tag is wrong, delete it (`git push origin
  :refs/tags/vX.Y.Z`, then `git tag -d vX.Y.Z`), and tag again.
- `publish` fails: read the log. A wrong publisher setting gives "invalid-publisher": compare it with Part 1. Then
  re-run the failed jobs.
- `github-release` fails after the upload: re-run that job only. Or make the release by hand, from the release
  commit: `python3 scripts/changelog_section.py X.Y.Z > notes.md`, then
  `gh release create vX.Y.Z dist/* --verify-tag --title "bookbot X.Y.Z" --notes-file notes.md`.
- A bad file is on PyPI: you cannot replace it, and you cannot use the version number again. Yank the version on
  PyPI ("Manage", "Releases", "Options", "Yank") and release X.Y.Z+1 with the fix.
