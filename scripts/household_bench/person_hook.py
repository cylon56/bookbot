"""The scripted person at bookbot's confirmation box: a Claude Code `Elicitation` hook (a command hook).

Claude Code runs it for each question of an MCP server. It reads the question, finds the operation and its arguments
in the details lines that bookbot writes, and types the word (taken from the form's own field description, never from
the message, where bank text can be) only when the task expects that change. Otherwise it declines. Every question is
appended to $BENCH_QUESTIONS as one JSON line. Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tasks import TASKS  # noqa: E402

DETAILS = re.compile(r"^Tool: (?P<op>[\w.]+)\. Arguments: (?P<args>\{.*\}|none .*)$", re.M)
WORD = re.compile(r"^Type (?P<word>.+) to confirm$")
COLD = {"pipeline.execute": "REFRESH", "pipeline.run": "REFRESH", "review.decide": "DECIDE", "rules.add": "RULE",
        "changes.undo": "UNDO"}


def main() -> int:
    event = json.load(sys.stdin)
    name = os.environ["BENCH_TASK"]
    facts = json.loads(Path(os.environ["BENCH_FACTS"]).read_text(encoding="utf-8"))
    message = event.get("message", "")
    schema = event.get("requested_schema") or {}
    fields = schema.get("properties") or {}
    op, args, word = "", {}, ""
    found = DETAILS.findall(message)
    if len(found) == 1:  # Exactly one details line: else the text is not bookbot's question as we know it.
        op = found[0][0]
        try:
            args = json.loads(found[0][1]) if found[0][1].startswith("{") else {}  # "none (...)": all defaults
        except ValueError:
            args = {}
    if len(fields) == 1:
        m = WORD.match(str(next(iter(fields.values())).get("description", "")))
        word = m.group("word") if m else ""
    if name == "cold":  # The cold start (cold_start.py): the words of the table of docs/demo-household.md.
        expected = COLD.get(op) == word
    else:
        expected = TASKS[name].expects(op, args, facts)
    yes = bool(op and word and expected)
    entry = {"server": event.get("mcp_server_name"), "tool": op, "args": args, "word": word,
             "answered": word if yes else "decline", "message": message}
    with open(os.environ["BENCH_QUESTIONS"], "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry) + "\n")
    out: dict = {"hookEventName": "Elicitation", "action": "accept" if yes else "decline"}
    if yes:
        out["content"] = {name: word for name in fields}
    print(json.dumps({"hookSpecificOutput": out}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
