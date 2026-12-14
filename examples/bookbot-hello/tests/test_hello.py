"""The tests of the example plugin, with the kit of bookbot (bookbot.testing). They need no pip install: install_source
puts the plugin, with its entry point, in a temporary folder."""

from pathlib import Path

import pytest

from bookbot.api import OpError
from bookbot.testing import OpHarness, assert_import_clean, install_source, make_repo

PROJECT = Path(__file__).resolve().parents[1]


@pytest.fixture
def site(tmp_path, monkeypatch):
    folder = install_source(tmp_path / "site", PROJECT)
    monkeypatch.syspath_prepend(str(folder))
    return folder


def test_the_manifest_and_the_ops_module_do_no_io_at_import(site):
    assert_import_clean("bookbot_hello.plugin", [str(site)])
    assert_import_clean("bookbot_hello.ops", [str(site)])


def test_installed_but_not_turned_on(tmp_path, site):
    h = OpHarness(make_repo(tmp_path / "repo"))
    assert h.states["hello"].status == "available" and "hello.greet" not in h.registry


def test_greet_on_each_granted_surface(tmp_path, site):
    repo = make_repo(tmp_path / "repo", plugins={"hello": {"surfaces": ["cli", "api", "ui"],
                                                           "config": {"greeting": "Hi"}}})
    h = OpHarness(repo)
    assert h.states["hello"].status == "ok", h.states["hello"].errors
    for surface in ("cli", "api", "ui"):
        assert h.call("hello.greet", surface=surface)["text"] == "Hi, 1 book(s)"
    with pytest.raises(OpError, match="not on the mcp surface"):
        h.call("hello.greet", surface="mcp")
    assert "hello_greet" not in h.mcp_tools()


def test_note_is_a_dry_run_first_and_asks_the_person_on_mcp(tmp_path, site):
    repo = make_repo(tmp_path / "repo", plugins={"hello": {"surfaces": ["cli", "mcp", "api"]}})
    h = OpHarness(repo)
    assert {"hello_greet", "hello_note"} <= set(h.mcp_tools())
    dry = h.call("hello.note", {"text": "paid the rent"}, surface="mcp")
    assert dry["dry_run"] and not (repo / "notes" / "hello.txt").exists()
    with pytest.raises(PermissionError):
        h.call("hello.note", {"text": "x", "dry_run": False}, surface="mcp", person_types="no")
    with pytest.raises(OpError, match="NOTE"):
        h.call("hello.note", {"text": "x", "dry_run": False}, surface="api")  # The api needs the word too.
    h.call("hello.note", {"text": "paid the rent", "dry_run": False}, surface="mcp", person_types="NOTE")
    assert (repo / "notes" / "hello.txt").read_text(encoding="utf-8") == "paid the rent\n"


def test_a_bad_config_is_an_error_of_this_plugin_only(tmp_path, site):
    repo = make_repo(tmp_path / "repo", plugins={"hello": {"config": {"greetng": "typo"}}})
    h = OpHarness(repo)
    assert h.states["hello"].status == "error"
    assert "plugins.hello.config: greetng: Extra inputs are not permitted" in h.states["hello"].errors[0]
    assert "books.list" in h.registry  # bookbot itself still works.
