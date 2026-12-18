"""The weekly loop of a household, as a person does it, on the demo with the household lock on, through the MCP
server: add a bank (sources_add), import its file, sort a line, add a rule, undo. Each write asks for its word, and
the test types it as a person would; a wrong word writes nothing."""

import asyncio
import datetime as dt
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from bookbot import catalog, config
from bookbot.edit import core
from bookbot.mcp import household
from bookbot.starter import init

END = dt.date(2026, 12, 10)  # --demo-end
TODAY = dt.date(2026, 12, 15)
STATEMENT = ("Details,Posting Date,Description,Amount,Type\n"
             "CREDIT,12/02/2026,INTEREST PAYMENT,1.25,ACH_CREDIT\n"
             "DEBIT,12/05/2026,CITY WATER DEPT,-40.00,ACH_DEBIT\n")
ADD = {"step": "savings", "name": "Savings account", "connector": "csv", "preset": "chase-bank", "folder": "savings",
       "account": "Assets:Bank:Savings"}
IMPORTED = """
2026-12-02 ! "INTEREST PAYMENT"
  import-id: "csv:savings/sha256:6cf803ffa4019519"
  Assets:Bank:Savings                              1.25 USD
  Income:Uncategorized                            -1.25 USD

2026-12-05 * "CITY WATER DEPT"
  import-id: "csv:savings/sha256:c2153735deec9859"
  decided: "2026-12-15"
  Assets:Bank:Savings                            -40.00 USD
  Expenses:Housing                                40.00 USD
"""


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          check=True).stdout


@pytest.fixture
def demo(tmp_path, monkeypatch):
    root = tmp_path / "books"
    assert init(root, household=True, demo=True, demo_end=END)["ok"]
    git(root, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                       ("core.autocrlf", "false")):
        git(root, "config", key, value)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    assert household.run(root, dry_run=False)["changed"]
    git(root, "commit", "-qm", "lock-household", "--", household.SETTINGS)
    monkeypatch.setattr(core, "today", lambda: TODAY)
    monkeypatch.chdir(root)
    config._load.cache_clear()
    catalog.load_operations(root)
    (root / "inbox/savings").mkdir()
    (root / "inbox/savings/dec.csv").write_text(STATEMENT, encoding="utf-8", newline="\n")
    return root


def server_of(root: Path):
    from bookbot.mcp.server import build_server, login, settings_for

    _, settings = settings_for(root)
    return build_server(root, login(settings, None, False))


def changed_files(root: Path, rev: str) -> list[str]:
    return sorted(git(root, "show", "--name-only", "--format=", rev).split())


def test_the_weekly_loop_with_the_lock_on_asks_for_each_word(demo):
    from mcp import Client
    from mcp.types import ElicitResult

    root = demo
    deny = json.loads((root / household.SETTINGS).read_text(encoding="utf-8"))["permissions"]["deny"]
    assert {"Bash", "Write", "Edit"} <= set(deny)  # The lock is on.
    sources_before = yaml.safe_load((root / "sources.yaml").read_text(encoding="utf-8"))
    head = git(root, "rev-parse", "HEAD").strip()
    asked: list[str] = []
    typed: list[str] = []

    async def person(ctx, params):
        word = re.match(r"If you type (\S+),", params.message).group(1)
        asked.append(word)
        answer = typed.pop(0) if typed else word
        return ElicitResult(action="accept", content={"confirm": answer})

    async def loop():
        async with Client(server_of(root), mode="legacy", elicitation_callback=person) as c:
            async def call(name: str, args: dict) -> dict:
                result = await c.call_tool(name, args)
                return {"error": result.content[0].text} if result.is_error else json.loads(result.content[0].text)

            dry = await call("sources_add", ADD)
            typed.append("source")  # A wrong word first: nothing is written.
            wrong = await call("sources_add", {**ADD, "dry_run": False})
            unchanged = git(root, "rev-parse", "HEAD").strip() == head and not (
                root / "books/personal/imports/savings-2026.beancount").exists()
            added = await call("sources_add", {**ADD, "dry_run": False})
            imported = await call("pipeline_execute", {"only": ["savings"], "dry_run": False, "commit": True})
            waiting = await call("review_list", {"limit": 500})
            water = next(i for i in waiting["items"] if i["narration"] == "CITY WATER DEPT")  # One text: narration.
            decided = await call("review_decide", {"decisions": [{"tx_id": water["tx_id"],
                                                                  "account": "Expenses:Housing"}],
                                                   "dry_run": False, "commit": True})
            rule = await call("rules_add", {"payee": "CITY WATER DEPT", "account": "Expenses:Housing",
                                            "dry_run": False, "commit": True})
            undone = await call("changes_undo", {"dry_run": False})
            return dry, wrong, unchanged, added, imported, waiting, decided, rule, undone

    dry, wrong, unchanged, added, imported, waiting, decided, rule, undone = asyncio.run(loop())

    # Each write asked for its own word, and a wrong one wrote nothing.
    assert asked == ["SOURCE", "SOURCE", "REFRESH", "DECIDE", "RULE", "UNDO"]
    assert "did not type SOURCE" in wrong["error"] and unchanged
    assert dry["dry_run"]
    assert dry["previews"][1] == "Lines go to: Assets:Bank:Savings, from 2025-01-01 on, book personal"
    assert dry["previews"][-1] == ("A first import would add 2 new lines (2 would wait to be sorted): 1 money out, "
                                   "40.00 USD; 1 money in, 1.25 USD")
    for out in (added, imported, decided, rule, undone):
        assert out.get("ok") and not out.get("dry_run"), out

    # The commits, newest first, and the files of each.
    log = git(root, "log", "--format=%h %s").splitlines()
    subjects = [line.split(" ", 1)[1] for line in log]
    assert subjects[0] == 'Revert "bookbot rules.add: "CITY WATER DEPT" -> Expenses:Housing"'
    assert subjects[1:4] == ['bookbot rules.add: "CITY WATER DEPT" -> Expenses:Housing',
                             "bookbot review.decide: 1 waiting line decided", subjects[3]]
    assert subjects[3].startswith("Add the imports of the refresh ")
    assert subjects[4:] == ["bookbot sources.add: step savings", "lock-household", "init"]
    shas = [line.split(" ", 1)[0] for line in log]
    assert changed_files(root, shas[4]) == ["sources.yaml"]
    assert "books/personal/imports/savings-2026.beancount" in changed_files(root, shas[3])
    assert changed_files(root, shas[2]) == ["books/personal/imports/savings-2026.beancount"]
    assert changed_files(root, shas[1]) == changed_files(root, shas[0]) == ["books/personal/rules/categorize.yaml"]
    assert git(root, "show", f"{shas[2]}:books/personal/rules/categorize.yaml") == git(
        root, "show", "HEAD:books/personal/rules/categorize.yaml")  # The undo took the rule back, and only it.

    # The lines and their ids.
    text = (root / "books/personal/imports/savings-2026.beancount").read_text(encoding="utf-8")
    assert text.split("\n\n", 1)[1] == IMPORTED.lstrip("\n")
    assert [i["narration"] for i in waiting["items"] if i["account"] == "Assets:Bank:Savings"] == [
        "INTEREST PAYMENT", "CITY WATER DEPT"]

    # sources.yaml: the old data and one step and one source; the lock is still on, and nothing is left over.
    after = yaml.safe_load((root / "sources.yaml").read_text(encoding="utf-8"))
    assert after["steps"][:-1] == sources_before["steps"] and after["steps"][-1]["id"] == "savings"
    assert after["sources"][:-1] == sources_before["sources"] and after["sources"][-1]["id"] == "savings"
    assert json.loads((root / household.SETTINGS).read_text(encoding="utf-8"))["permissions"]["deny"] == deny
    assert git(root, "status", "--porcelain") == ""
