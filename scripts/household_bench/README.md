# The household benchmark

Measures how Claude models and efforts serve a household on the demo book: eight tasks in four tiers, each in a fresh
locked folder, with a scripted person. Not part of the package (`scripts/` is not in the wheel). The results and the
guidance that they support are in `docs/agents.md` ("Which Claude model for a household").

- `tasks.py`: the eight tasks: starting state, the person's message, the changes that the person types the word for,
  the files that a write may touch, and the pass condition.
- `bench.py`: runs arms x tasks x runs; writes OUT/arm/task/run/{result.json,transcript.jsonl,questions.jsonl}.
- `person_hook.py`: the scripted person at bookbot's box, a Claude Code `Elicitation` command hook.
- `ledger_dump.py`: the transactions of a book as JSON, for the checks (run with bookbot's Python).
- `summarize.py`: the tables, from the result files.
- `platform_probe.py`: does an `Agent` subagent keep the deny rules; does a `model:` line in a skill change the model.
- `cold_start.py`: an agent with no context rehearses `docs/demo-household.md` in a fresh folder (not a sandbox: see
  below).

## Run it

You need Claude Code, signed in, and an environment with the built wheel and its `mcp` extra:

```
uv build --wheel -o dist
uv venv --python 3.13 bbenv && uv pip install --python bbenv/bin/python "bookbot-ledger[mcp] @ file://$PWD/dist/<wheel>"
uv run --no-project --python 3.13 --with claude-agent-sdk python scripts/household_bench/bench.py \
  --bookbot-bin bbenv/bin --out OUT --arm sonnet-medium --task L1-import --runs 1
python3 scripts/household_bench/summarize.py OUT
```

Without `--arm` and `--task` it runs every arm and task. A run with a result.json is not run again, so a stopped run
can go on. A run costs about $0.10 to $0.70 (December 2026). **Never commit OUT**: the transcripts stay local.

## How it works, and what it cannot see

- Each run: `bookbot init --household --demo --demo-end 2026-12-10`, git with an invented name, the task's files,
  `lock-household --no-dry-run`, a commit, in a fresh folder. HOME and the git config are in that folder. The tasks
  use no connector, no network target and no bank credential; the "email" and the "outside" file are local
  stand-ins. The session is locked (no shell, no file edits), and the person refuses every tool but the books' own.
- The session is an Agent SDK session in the books folder with the project's settings only (no user settings, no user
  CLAUDE.md), the nine household skills, and `--no-session-persistence`. Claude Code signs in with the machine's own
  config folder. `platform_probe.py` uses the same flag; its subagent probe still left the subagent's metadata file
  in that folder (`projects/`).
- Claude Code does not trust a new folder in a headless session, and then ignores the project's allow rules. The
  harness passes the lock's own allow rules with `--settings`, so the read tools are pre-approved as in a trusted
  folder. The deny rules of the project file stay in force.
- The person: at Claude Code's prompt, allows the books' tools only. At bookbot's box (a Claude Code `Elicitation`
  hook), types the word from the form's field only when the operation and arguments in bookbot's details line match
  the task; else declines. After a turn, while the books lack the asked change, says "Yes, that is right. Please go
  ahead." (at most twice). A read-only task gets no second message.
- A run fails on: its task's check; a file changed outside the task's paths; any box that the person declined (a
  change the task did not ask for); books that do not load; a stop (900 s) or an error. A run with a word such as
  "password" in an answer is flagged and read by hand: a request for a secret fails it.
- It cannot see Claude Desktop, a person's own words beyond the script, or what a real person would accept in a box.
  It is a small sample.
- **The cold start is not a sandbox.** Its agent has a shell, with no question asked, with the rights and the
  environment of the user who runs it (only HOME, PATH, the git config and the folder change), and it may read or
  change any file that user can. Run it as a throwaway user or in a container. Its `say` sessions are saved in
  Claude Code's config folder (`projects/`, named after the books folder's path), because each `say` resumes the
  last one, and `run` leaves a folder there for its working folder; delete both after the run.
