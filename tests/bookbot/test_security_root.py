"""The repo root is never open to a caller, and the search for books.yaml stops at a safe place."""

import asyncio
import inspect
import os
from pathlib import Path

import pytest
from pydantic import BaseModel

from bookbot import config, ops
from bookbot.__main__ import main
from bookbot.catalog import load_operations
from bookbot.config import TRUST_ENV, UntrustedRoot, find_root
from bookbot.mcp.tools import confirming_tool

BOOKS = "books:\n  biz:\n    main: main.beancount\n    ledger_dir: ledger\n"


class RootIn(BaseModel):
    root: str | None = None
    trigger: str = "cli"
    dry_run: bool = True


class RootOut(BaseModel):
    ok: bool
    root: str
    trigger: str


@pytest.fixture
def reg():
    registry: dict = {}

    @ops.op("where.read", RootIn, RootOut, registry=registry)
    def read(inp: RootIn) -> RootOut:
        """Say the root."""
        return RootOut(ok=True, root=str(inp.root), trigger=inp.trigger)

    @ops.op("where.write", RootIn, RootOut, writes=True, registry=registry)
    def write(inp: RootIn) -> RootOut:
        """Say the root, as a write."""
        return RootOut(ok=True, root=str(inp.root), trigger=inp.trigger)

    return registry


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = (tmp_path / "repo").resolve()
    root.mkdir()
    (root / "books.yaml").write_text(BOOKS)
    monkeypatch.chdir(root)
    return root


# Item 1: an MCP tool never has an open `root` (or `trigger`).


def test_a_tool_without_a_fixed_root_gets_the_repo_of_the_server(reg, repo):
    tool = ops.as_tool(reg["where.read"], reg)
    assert list(inspect.signature(tool).parameters) == ["dry_run"]
    assert tool() == {"ok": True, "root": str(repo), "trigger": "mcp"}
    # A caller that sends the fields all the same does not change them.
    assert tool(root="/tmp/evil", trigger="cli") == {"ok": True, "root": str(repo), "trigger": "mcp"}


def test_attach_closes_the_root_of_each_tool(reg, repo, tmp_path, monkeypatch):
    class Server:
        def __init__(self):
            self.tools = {}

        def add_tool(self, fn, name, description):
            self.tools[name] = fn

    server = Server()
    ops.attach(server, reg, unconfirmed_writes=True)  # Plain tools, to call each one here. Root is closed either way.
    monkeypatch.chdir(tmp_path)  # The root was read at attach time. A later change of folder does not move it.
    for fn in server.tools.values():
        assert "root" not in inspect.signature(fn).parameters and "trigger" not in inspect.signature(fn).parameters
        assert fn(root=str(tmp_path))["root"] == str(repo)
    fixed = Server()
    ops.attach(fixed, reg, fixed={"root": "/srv/books"}, read_only=True)
    assert fixed.tools["where_read"]()["root"] == "/srv/books"

    async def confirm(ctx, word, message):
        return None

    monkeypatch.chdir(repo)
    confirming = Server()
    ops.attach(confirming, reg, confirm=confirm, context_type=object)
    write = confirming.tools["where_write"]
    assert "root" not in inspect.signature(write).parameters and "trigger" not in inspect.signature(write).parameters
    assert asyncio.run(write(dry_run=False, root=str(tmp_path), trigger="cli")) == {
        "ok": True, "root": str(repo), "trigger": "mcp"}


def test_a_confirming_tool_closes_root_and_trigger(reg, repo):
    async def confirm(ctx, word, message):
        return None

    tool = confirming_tool(reg["where.write"], confirm, object, registry=reg, defaults={"trigger": "mcp"})
    assert list(inspect.signature(tool).parameters) == ["dry_run", "ctx"]
    out = asyncio.run(tool(dry_run=False, root="/tmp/evil", trigger="cli"))
    assert out == {"ok": True, "root": str(repo), "trigger": "mcp"}
    fixed = confirming_tool(reg["where.write"], confirm, object, registry=reg, fixed={"root": "/srv/books", "trigger": "x"})
    assert asyncio.run(fixed(root="/tmp/evil", trigger="cli")) == {"ok": True, "root": "/srv/books", "trigger": "x"}


def test_a_tool_with_a_root_needs_a_repo(reg, tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    (empty / ".git").mkdir(parents=True)  # The search stops here: it cannot find a books.yaml of the machine.
    monkeypatch.chdir(empty)
    with pytest.raises(ops.OpError, match="fixed="):
        ops.as_tool(reg["where.read"], reg)


# Item 2: the search for books.yaml.


def test_an_explicit_root_is_used_as_given(repo, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(repo).st_uid + 1)  # We are another user now.
    assert find_root(repo) == repo
    assert config.load_books(repo).books["biz"].main == "main.beancount"


def test_the_search_goes_up_to_the_first_books_yaml(repo, monkeypatch):
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    assert find_root(sub) == repo
    monkeypatch.chdir(sub)
    assert find_root() == repo


def test_the_search_stops_at_the_git_top_level(repo):
    inner = repo / "vendor" / "other"
    (inner / ".git").mkdir(parents=True)
    (inner / "src").mkdir()
    with pytest.raises(FileNotFoundError, match="git top level"):
        find_root(inner / "src")
    (inner / "books.yaml").write_text(BOOKS)  # A books.yaml at the git top level itself is found.
    assert find_root(inner / "src") == inner


def test_the_search_stops_at_the_home_folder(tmp_path, monkeypatch):
    outer = tmp_path.resolve()
    (outer / "books.yaml").write_text(BOOKS)
    home = outer / "home" / "me"
    (home / "work").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    assert Path.home() == home
    with pytest.raises(FileNotFoundError):
        find_root(home / "work")
    (home / "books.yaml").write_text(BOOKS)  # A books.yaml in the home folder itself is found.
    assert find_root(home / "work") == home


@pytest.mark.parametrize("theirs", ["file", "folder"])
def test_a_books_yaml_of_another_user_is_refused(repo, monkeypatch, theirs):
    """The search finds a books.yaml of another user (for example /tmp/books.yaml on a shared machine)."""
    me, real = os.geteuid(), os.stat

    class Fake:
        def __init__(self, st, uid):
            self.st, self.st_uid = st, uid

        def __getattr__(self, name):
            return getattr(self.st, name)

    def stat(self, *args, **kwargs):
        st = real(self, *args, **kwargs)
        is_file = Path(self).name == "books.yaml"
        return Fake(st, me + 1) if is_file == (theirs == "file") and Path(self) in (repo, repo / "books.yaml") else st

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.delenv(TRUST_ENV, raising=False)
    sub = repo / "a"
    sub.mkdir()
    for start in (None, sub):  # From the current folder, and from a folder below the root.
        with pytest.raises(UntrustedRoot, match=TRUST_ENV):
            find_root(start)
    with pytest.raises(UntrustedRoot):  # No module of that books.yaml is imported.
        load_operations()
    assert find_root(repo) == repo  # The caller named it.
    monkeypatch.setenv(TRUST_ENV, "1")
    assert find_root() == repo and find_root(sub) == repo


def test_the_command_line_says_why_it_refuses(repo, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(repo).st_uid + 1)
    monkeypatch.delenv(TRUST_ENV, raising=False)
    monkeypatch.setattr("sys.argv", ["bookbot", "help"])
    assert main() == 2
    assert "belongs to another user" in capsys.readouterr().out
