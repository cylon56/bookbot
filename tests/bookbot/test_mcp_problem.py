"""When the MCP server cannot start, it serves one tool, setup_problem, that says why (bookbot.mcp.problem)."""

import asyncio
import json
import os
import subprocess
import sys
import textwrap

import pytest
from mcp import Client, StdioServerParameters

from bookbot.mcp.problem import fix_for, problem_server


def make_repo(folder, books_yaml=None):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "books.yaml").write_text(books_yaml or textwrap.dedent("""\
        owner: {name: Test Owner, email: owner@example.com}
        mcp: {token_prefix: bbt, tokens_file: config/mcp-tokens.yaml, audit_db: .ingest/mcp.db}
        books: {}
        """))
    return folder


async def tools_and_problem(server):
    async with Client(server, mode="legacy") as c:
        names = [t.name for t in (await c.list_tools()).tools]
        result = await c.call_tool("setup_problem", {})
        prompts = (await c.list_prompts()).prompts
        resources = (await c.list_resources()).resources
        return names, json.loads(result.content[0].text), prompts, resources


def test_the_problem_server_has_one_read_tool_and_nothing_else():
    names, data, prompts, resources = asyncio.run(tools_and_problem(problem_server("no token. Set it", "/b")))
    assert names == ["setup_problem"] and prompts == [] and resources == []
    assert data["ok"] is False and data["problem"].endswith("no token. Set it") and data["books_folder"] == "/b"
    assert "bookbot mcp token mint --name claude-code --keychain" in data["fix"] and "/mcp" in data["fix"]


@pytest.mark.parametrize("reason,words", [
    ("no token: books.yaml mcp.token is keychain:bookbot-mcp, and no secret 'bookbot-mcp' in the keychain", "--keychain"),
    ("token expired. Make a token", "not good any more"),
    ("invalid token", "not good any more"),
    ("no books.yaml in /x", "bookbot mcp setup"),
    ("/x/books.yaml needs an `owner:` and an `mcp:` section for the MCP server", "`owner:`"),
    ("/x/books.yaml: books.personal.main: Field required", "check.all"),
    ("PydanticInvalidForJsonSchema: Cannot generate a JsonSchema", "--python 3.13"),
    ("something new", "bookbot doctor"),
])
def test_each_reason_has_a_fix_in_plain_words(reason, words):
    assert words in fix_for(reason)


def test_the_problem_is_redacted():
    token = "bbt_0a1b2c3d_" + "s" * 43
    _, data, _, _ = asyncio.run(tools_and_problem(problem_server(f"bad {token}")))
    assert token not in json.dumps(data)


def _env() -> dict:
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "SYSTEMROOT", "TMPDIR", "LANG")}
    return keep  # No BOOKBOT_MCP_TOKEN.


def _over_stdio(root):
    params = StdioServerParameters(command=sys.executable, args=["-m", "bookbot", "mcp", "serve", "--root", str(root)],
                                   env=_env())
    return asyncio.run(tools_and_problem(params))


@pytest.mark.subprocess
def test_a_server_with_no_token_says_why_over_stdio(tmp_path):
    names, data, _, _ = _over_stdio(make_repo(tmp_path / "repo"))
    assert names == ["setup_problem"]
    assert "no token" in data["problem"] and "--keychain" in data["fix"]
    assert data["books_folder"] == str(tmp_path / "repo")


@pytest.mark.subprocess
def test_a_bad_books_yaml_says_why_over_stdio(tmp_path):
    names, data, _, _ = _over_stdio(make_repo(tmp_path / "repo", "books: {personal: {}}\nowner: 3\n"))
    assert names == ["setup_problem"] and "books.yaml" in data["problem"]


@pytest.mark.subprocess
def test_no_fallback_exits(tmp_path):
    done = subprocess.run([sys.executable, "-m", "bookbot.mcp.cli", "--root", str(make_repo(tmp_path / "r")),
                           "--no-fallback"], env=_env(), check=False, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL)
    assert done.returncode == 1 and done.stdout == "" and "refusing to start: no token" in done.stderr
    # With the fallback and no client (stdin closed), it says why on stderr and ends with 1 too.
    done = subprocess.run([sys.executable, "-m", "bookbot.mcp.cli", "--root", str(tmp_path / "r")], env=_env(),
                          check=False, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert done.returncode == 1 and "refusing to start: no token" in done.stderr.splitlines()[0]
