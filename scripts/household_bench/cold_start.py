"""The cold start (6D.2): an agent with no context rehearses docs/demo-household.md in a fresh folder.

    uv run --no-project --python 3.13 --with claude-agent-sdk \\
        python scripts/household_bench/cold_start.py setup OUT --wheel WHEEL
    uv run --no-project --python 3.13 --with claude-agent-sdk \\
        python scripts/household_bench/cold_start.py run OUT [--model M]

`setup` makes OUT/work with README.md, docs/demo-household.md, docs/finding-records.md and the wheel, and an empty
HOME (no git name or email). `run` starts `claude -p` in OUT/work (no web tools) and writes OUT/cold.jsonl.

This is NOT a sandbox. The agent of `run` has a shell (bypassPermissions, so it is never asked) with the rights of
the user who runs it and that user's environment, less a few variables; only HOME, PATH, the git config and the
working folder change. It can read and change any file that the user can. Run it as a throwaway user or in a
container. `run` saves no session (--no-session-persistence), yet Claude Code still makes a folder for OUT/work under
`projects/` of its config folder (seen: an empty `memory` folder in it). `say` must resume its session from one call
to the next, so Claude Code saves those sessions there too, in a folder named after the path of the books folder.
Delete both folders after the run.

Where the page says to talk to Claude in the books folder, the agent runs `say "TEXT"`: that
sends TEXT to a Claude Code session in the books folder (the household's session, with its lock and skills), and
prints the answers and each confirmation box with what the person typed. The scripted person types the word of the
page's table (REFRESH, DECIDE, RULE, UNDO) for that operation, and declines any other box.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DOCS = ("README.md", "docs/demo-household.md", "docs/finding-records.md")
PROMPT = """You are rehearsing a household demo of bookbot on this computer, for a person who will later show it to a
family. Your only guides are README.md, docs/demo-household.md and docs/finding-records.md in this folder. Do not read
any other documentation, and do not use the web.

Follow docs/demo-household.md from top to bottom, in this folder. Where it says to install bookbot, install it from the
wheel file in this folder ({wheel}) instead of from GitHub: it is the same release.
Where the page says to say something to Claude in the books folder, run the command `say "WHAT TO SAY"` instead of
starting claude yourself. It sends your words to Claude Code running in the books folder, and prints Claude's answer
and each confirmation box with what the person typed in it. Answer Claude's questions with `say` as the person would.

Do every step of the page: set up the demo, import, sort, make a rule, undo, open the page, and find what is missing.
At the end, write a report: for each step, what you did and what you saw; then a list of each place where you had to
guess, where you were stuck, or where you needed something that the three files did not say."""


def env_for(out: Path) -> dict:
    home = out / "home"
    uv = shutil.which("uv") or ""
    path = [str(out / "tools"), str(home / ".local/bin")] + ([str(Path(uv).parent)] if uv else [])
    path += ["/usr/bin", "/bin"]
    skip = ("CLAUDECODE", "CLAUDE_CODE_", "CLAUDE_PID", "CLAUDE_EFFORT", "ANTHROPIC_MODEL", "GIT_", "VIRTUAL_ENV")
    env = {k: v for k, v in os.environ.items() if not k.startswith(skip)}
    env.update(HOME=str(home), PATH=":".join(path), LC_ALL="C.UTF-8", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=str(home / ".gitconfig"), COLD_DIR=str(out),
               CLAUDE_CONFIG_DIR=os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")),
               UV_CACHE_DIR=os.environ.get("UV_CACHE_DIR", str(Path.home() / ".cache/uv")),
               UV_PYTHON_INSTALL_DIR=os.environ.get("UV_PYTHON_INSTALL_DIR",
                                                    str(Path.home() / ".local/share/uv/python")))
    return env


def setup(out: Path, wheel: Path) -> None:
    work = out / "work"
    (out / "home").mkdir(parents=True)
    (out / "tools").mkdir()
    for rel in DOCS:
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, work / rel)
    shutil.copyfile(wheel, work / wheel.name)
    say = out / "tools/say"
    say.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'cold_start.py'))} say "
                   '"$@"\n', encoding="utf-8", newline="\n")
    say.chmod(0o755)
    (out / "facts.json").write_text("{}", encoding="utf-8", newline="\n")
    print(f"sandbox: {out}")


def run(out: Path, model: str) -> int:
    wheel = next((out / "work").glob("*.whl")).name
    cmd = ["claude", "-p", PROMPT.format(wheel=wheel), "--model", model, "--output-format", "stream-json",
           "--verbose", "--permission-mode", "bypassPermissions", "--disallowedTools", "WebFetch,WebSearch",
           "--setting-sources", "project,local", "--no-session-persistence"]
    with open(out / "cold.jsonl", "w", encoding="utf-8", newline="\n") as f:
        return subprocess.run(cmd, cwd=out / "work", env=env_for(out), stdout=f, check=False).returncode


async def say(text: str) -> None:
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, PermissionResultAllow, PermissionResultDeny

    out = Path(os.environ["COLD_DIR"])
    found = [p.parent for d in (out / "work", out / "home") for p in d.glob("*/books.yaml")]
    if len(found) != 1:
        print("say: no books folder (with books.yaml) yet, in the home folder or the work folder")
        return
    books = found[0]
    log = out / "say.jsonl"
    qfile = out / "questions.jsonl"
    seen = len(qfile.read_text(encoding="utf-8").splitlines()) if qfile.exists() else 0

    async def person(tool: str, inp: dict, ctx) -> PermissionResultAllow | PermissionResultDeny:
        if tool.startswith("mcp__books__"):
            return PermissionResultAllow()
        return PermissionResultDeny(message="The person said no.")

    hook = f"{shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'person_hook.py'))}"
    settings = json.loads((books / ".claude/settings.json").read_text(encoding="utf-8"))
    flags = {"permissions": {"allow": settings["permissions"].get("allow", [])},
             "hooks": {"Elicitation": [{"hooks": [{"type": "command", "command": hook}]}]}}
    env = env_for(out)
    env.update(BENCH_TASK="cold", BENCH_FACTS=str(out / "facts.json"), BENCH_QUESTIONS=str(qfile))
    sid_file = out / "session.txt"
    resume = sid_file.read_text(encoding="utf-8").strip() if sid_file.exists() else None
    opts = ClaudeAgentOptions(cwd=str(books), model="claude-sonnet-5-5", setting_sources=["project", "local"],
                              env=env, can_use_tool=person, resume=resume, max_turns=40,
                              skills=sorted(p.name for p in (books / ".claude/skills").iterdir()),
                              extra_args={"settings": json.dumps(flags)})
    async with ClaudeSDKClient(options=opts) as client:
        await client.query(text)
        async for m in client.receive_response():
            d = getattr(m, "__dict__", {})
            kind = type(m).__name__
            with open(log, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps({"type": kind, "said": text, **d}, default=str) + "\n")
            if kind == "AssistantMessage":
                for b in d.get("content", []):
                    if type(b).__name__ == "TextBlock":
                        print(b.text)
            if kind == "ResultMessage" and d.get("session_id"):
                sid_file.write_text(d["session_id"], encoding="utf-8", newline="\n")
    if qfile.exists():
        for line in qfile.read_text(encoding="utf-8").splitlines()[seen:]:
            q = json.loads(line)
            print(f"\n[box] {q['message'].splitlines()[0]}\n[the person typed: {q['answered']}]")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", allow_abbrev=False)
    s.add_argument("out")
    s.add_argument("--wheel", required=True)
    r = sub.add_parser("run", allow_abbrev=False)
    r.add_argument("out")
    r.add_argument("--model", default="claude-sonnet-5-5")
    t = sub.add_parser("say", allow_abbrev=False)
    t.add_argument("text", nargs="+")
    args = ap.parse_args()
    if args.cmd == "setup":
        setup(Path(args.out).resolve(), Path(args.wheel).resolve())
        return 0
    if args.cmd == "run":
        return run(Path(args.out).resolve(), args.model)
    asyncio.run(say(" ".join(args.text)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
