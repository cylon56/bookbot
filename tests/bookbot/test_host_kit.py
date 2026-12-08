"""The host kit (bookbot.api.host): the names for a repo that runs its own MCP server or its own ingestion engine."""

import asyncio

from mcp import Client

from bookbot.api import host
from bookbot.mcp.server import KIND_KEY, build_server, check_kinds, login, settings_for
from bookbot.testing import make_repo

MCP = {"owner": {"name": "Test Owner", "email": "owner@example.com"},
       "mcp": {"token_prefix": "bbt", "tokens_file": "config/mcp-tokens.yaml", "audit_db": ".bookbot/mcp.db",
               "require_token": False}}


# K1: the tool table of a repo's own MCP server


def test_mcp_operations_are_the_ones_on_mcp_with_their_kinds(tmp_path):
    root = make_repo(tmp_path / "repo", settings=MCP)
    specs = host.mcp_operations(root)
    names = [s.name for s in specs]
    assert names == sorted(names)
    assert "plugins.list" in names and "simplefin.replay" in names and "task.run" in names
    assert "plugins.doctor" not in names  # surfaces cli and api: not mcp, though it is not cli_only.
    assert not {"simplefin.claim", "snapshot.write", "periods.lock"} & set(names)  # Command line only.
    kinds = {s.tool_name: host.tool_kind(s) for s in specs}
    assert kinds["plugins_list"] == "read" and kinds["simplefin_replay"] == "confirm" and kinds["task_run"] == "confirm"


def test_mcp_operations_hide_names_and_drop_writes_when_read_only(tmp_path):
    root = make_repo(tmp_path / "repo", settings=MCP)
    names = {s.name for s in host.mcp_operations(root, hidden={"task.run", "pipeline.execute"})}
    assert "task.run" not in names and "pipeline.execute" not in names and "task.list" in names
    reads = host.mcp_operations(root, read_only=True)
    assert reads and all(not s.writes for s in reads)


def test_a_plugin_narrowed_to_the_command_line_has_no_tool(tmp_path):
    root = make_repo(tmp_path / "repo", settings=MCP, plugins={"simplefin": {"surfaces": ["cli"]}})
    names = {s.name for s in host.mcp_operations(root)}
    assert not any(n.startswith("simplefin.") for n in names) and "plugins.list" in names


def test_the_table_is_the_one_that_bookbot_serves(tmp_path):
    """A repo server that builds its table with mcp_operations and tool_kind gets the tools and kinds of bookbot's own
    server (less whoami, which the server adds)."""
    root = make_repo(tmp_path / "repo", settings=MCP)
    _, settings = settings_for(root)
    server = build_server(root, login(settings, None, require_token=False))
    served = asyncio.run(check_kinds(server))

    async def listed():
        async with Client(server, mode="legacy") as c:
            return {t.name: t.meta[KIND_KEY] for t in (await c.list_tools()).tools}

    table = {s.tool_name: host.tool_kind(s) for s in host.mcp_operations(root)}
    assert table == {k: v for k, v in served.items() if k != "whoami"}
    assert asyncio.run(listed()) == served
