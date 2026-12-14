"""Plugins on the surfaces that serve a repo: the MCP server and the Fava extension use the catalog of their own repo,
grant by grant, and a broken plugin never stops them."""

import asyncio
import json
import uuid
from pathlib import Path

import pytest
from fava.application import create_app
from mcp import Client

from bookbot import plugins
from bookbot.mcp.server import PLUGIN_KEY, StartError, build_server, check_kinds, login, settings_for
from bookbot.testing import fake_dist, make_repo

# A plugin of another package installed here must not change these tests (conftest.hermetic_plugins).
pytestmark = pytest.mark.usefixtures("hermetic_plugins")

LOCAL = {"Host": "127.0.0.1:5000"}

MANIFEST = """
from bookbot.api import Plugin
PLUGIN = Plugin(name={name!r}, api=(1, 0), summary="test", ops=("{pkg}.ops",))
"""

OPS = """
from pydantic import BaseModel
from bookbot.api import op

class In(BaseModel):
    root: str | None = None

class Out(BaseModel):
    ok: bool = True
    root: str = ""

@op("{name}.greet", In, Out, ui="Greet")
def greet(inp):
    "Say hello, and the repo."
    return Out(root=inp.root or "")
"""


def plugin(site: Path, name: str, extra: str = "") -> None:
    pkg = "bbs_" + uuid.uuid4().hex[:8]
    fake_dist(site, f"bookbot-{name}-{pkg}", "0.2.0", {"bookbot.plugins": {name: f"{pkg}.plugin:PLUGIN"}},
              {f"{pkg}/__init__.py": "", f"{pkg}/plugin.py": MANIFEST.format(name=name, pkg=pkg) + extra,
               f"{pkg}/ops.py": OPS.format(name=name)})


@pytest.fixture
def site(tmp_path, monkeypatch):
    folder = tmp_path / "site"
    folder.mkdir()
    monkeypatch.syspath_prepend(str(folder))
    return folder


MCP = {"owner": {"name": "Test Owner", "email": "owner@example.com"},
       "mcp": {"token_prefix": "bbt", "tokens_file": "config/mcp-tokens.yaml", "audit_db": ".bookbot/mcp.db",
               "require_token": False}}


def tools(root: Path) -> dict:
    _, settings = settings_for(root)
    server = build_server(root, login(settings, None, require_token=False))
    asyncio.run(check_kinds(server))

    async def listed():
        async with Client(server, mode="legacy") as c:
            got = {t.name: t for t in (await c.list_tools()).tools}
            who = await c.call_tool("whoami", {})
            greet = await c.call_tool("hello_greet", {}) if "hello_greet" in got else None
            return got, who, greet

    return asyncio.run(listed())


def _json(result) -> dict:
    return result.structured_content or json.loads(result.content[0].text)


def test_the_mcp_server_has_a_plugin_tool_only_when_books_yaml_grants_mcp(tmp_path, site):
    plugin(site, "hello")
    cli_only = make_repo(tmp_path / "a", plugins={"hello": {}}, settings=MCP)
    listed, who, _ = tools(cli_only)
    assert "check_all" in listed and "hello_greet" not in listed
    granted = make_repo(tmp_path / "b", plugins={"hello": {"surfaces": ["cli", "mcp"]}}, settings=MCP)
    listed, who, greet = tools(granted)
    assert listed["hello_greet"].meta[PLUGIN_KEY] == "hello@0.2.0" and PLUGIN_KEY not in listed["check_all"].meta
    assert _json(greet)["root"] == str(granted)  # The root is fixed, for a plugin too.
    states = {p["name"]: p for p in _json(who)["plugins"]}
    assert states["hello"]["status"] == "ok" and states["hello"]["surfaces"] == ["cli", "mcp"]


def test_the_mcp_server_starts_without_a_broken_plugin_unless_strict(tmp_path, site, monkeypatch, capsys):
    plugin(site, "hello")
    plugin(site, "bad", "raise RuntimeError('boom')\n")
    root = make_repo(tmp_path / "repo", plugins={"hello": {"surfaces": ["mcp"]}, "bad": {"surfaces": ["mcp"]}},
                     settings=MCP)
    plugins.current(root, reload=True)
    listed, who, _ = tools(root)
    assert "hello_greet" in listed and not any(n.startswith("bad_") for n in listed)
    assert {p["name"]: p["status"] for p in _json(who)["plugins"]}["bad"] == "error"
    assert "plugin bad: error" in capsys.readouterr().err
    monkeypatch.setenv(plugins.STRICT_ENV, "1")
    _, settings = settings_for(root)
    with pytest.raises(StartError, match="plugins.doctor"):
        build_server(root, login(settings, None, require_token=False))


def _ledger(root: Path) -> Path:
    main = root / "main" / "main.beancount"
    main.write_text(main.read_text() + '\n2020-01-01 custom "fava-extension" "bookbot.fava.ops_ext"\n')
    return main


def test_fava_gives_each_ledger_the_operations_of_its_own_repo(tmp_path, site):
    """Two repos in one Fava process: each ledger has its own grants and its own root."""
    plugin(site, "hello")
    plugin(site, "bad", "raise RuntimeError('boom')\n")
    granted = make_repo(tmp_path / "granted", plugins={"hello": {"surfaces": ["cli", "api", "ui"]}, "bad": {}},
                        books={"main": "2026-01-01 open Assets:Cash USD\n"})
    plain = make_repo(tmp_path / "plain", plugins={"hello": {}})
    app = create_app([str(_ledger(granted)), str(_ledger(plain))])
    app.testing = True
    c = app.test_client()
    slugs = list(app.config["LEDGERS"].ledgers_by_slug)
    assert len(slugs) == 2
    by_root = {}
    for slug in slugs:
        r = c.get(f"/{slug}/extension/BookbotOps/operations", headers=LOCAL)
        assert r.status_code == 200
        body = r.get_json()
        names = {o["name"] for o in body["operations"]}
        by_root["granted" if "hello.greet" in names else "plain"] = (slug, body, names)
    slug, body, names = by_root["granted"]
    assert "check.all" in names and {p["name"]: p["status"] for p in body["plugins"]}["bad"] == "error"
    assert any("plugin bad" in p and "boom" in p for p in body["problems"])
    page = c.get(f"/{slug}/extension/BookbotOps/", headers=LOCAL)
    assert b"plugin bad" in page.data and b"plugins.doctor" in page.data
    r = c.post(f"/{slug}/extension/BookbotOps/run", headers=LOCAL, json={"name": "hello.greet", "surface": "ui"})
    assert r.status_code == 200 and r.get_json()["root"] == str(granted)
    slug, body, names = by_root["plain"]
    assert "hello.greet" not in names and "check.all" in names  # The grant is [cli] here: not on the page.
    r = c.post(f"/{slug}/extension/BookbotOps/run", headers=LOCAL, json={"name": "hello.greet"})
    assert r.status_code == 400 and "command line only" in r.get_json()["error"]


def test_the_older_load_operations_still_fills_the_global_registry(tmp_path, site):
    from bookbot import ops
    from bookbot.catalog import load_operations

    plugin(site, "hello")
    root = make_repo(tmp_path / "repo", plugins={"hello": {}})
    load_operations(root)
    assert ops.run("hello.greet", {})["ok"] is True  # Code that calls ops.run() with no registry still finds it.
    load_operations(make_repo(tmp_path / "other"))
    with pytest.raises(ops.OpError, match="no operation"):
        ops.run("hello.greet", {})  # The next load replaces the plugin operations of the last one.


# The rules of 0.4 hold for a plugin: the question shows the arguments, the confirm tool asks in Claude Code too, and a
# cli_only operation is never a tool, whatever books.yaml grants.

WRITE_MANIFEST = """
from bookbot.api import Capabilities, Plugin
PLUGIN = Plugin(name="note", api=(1, 0), ops=("{pkg}.ops",), capabilities=Capabilities(writes=True))
"""

WRITE_OPS = """
from pydantic import BaseModel
from bookbot.api import op

class In(BaseModel):
    text: str
    dry_run: bool = True

class Out(BaseModel):
    ok: bool = True
    dry_run: bool = True

@op("note.write", In, Out, writes=True, confirm="NOTE")
def write(inp):
    "Write a note."
    return Out(dry_run=inp.dry_run)

@op("note.secret", In, Out, writes=True, confirm="NOTE", cli_only=True)
def secret(inp):
    "Read a secret at the terminal."
    return Out(dry_run=inp.dry_run)
"""


def test_a_write_of_a_plugin_on_mcp_asks_with_its_arguments_and_a_cli_only_one_is_no_tool(tmp_path, site):
    from mcp.types import ElicitResult

    from bookbot.mcp.server import KIND_KEY, USER_INTERACTION_KEY

    pkg = "bbs_" + uuid.uuid4().hex[:8]
    fake_dist(site, f"bookbot-note-{pkg}", "0.3.0", {"bookbot.plugins": {"note": f"{pkg}.plugin:PLUGIN"}},
              {f"{pkg}/__init__.py": "", f"{pkg}/plugin.py": WRITE_MANIFEST.format(pkg=pkg),
               f"{pkg}/ops.py": WRITE_OPS})
    root = make_repo(tmp_path / "repo", plugins={"note": {"surfaces": ["cli", "mcp"]}}, settings=MCP)
    plugins.current(root, reload=True)
    _, settings = settings_for(root)
    server = build_server(root, login(settings, None, require_token=False))
    asyncio.run(check_kinds(server))
    asked = []

    async def decline(ctx, params):
        asked.append(params.message)
        return ElicitResult(action="decline")

    async def go():
        async with Client(server, mode="legacy", elicitation_callback=decline) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            result = await c.call_tool("note_write", {"text": "hello", "dry_run": False})
            return listed, result

    listed, result = asyncio.run(go())
    assert "note_secret" not in listed  # cli_only: never a tool, also with mcp granted.
    assert listed["note_write"].meta == {KIND_KEY: "confirm", USER_INTERACTION_KEY: True, PLUGIN_KEY: "note@0.3.0"}
    assert len(asked) == 1 and 'Arguments: {"text": "hello"}' in asked[0] and "NOTE" in asked[0]
    assert result.is_error  # Declined: nothing was written.
