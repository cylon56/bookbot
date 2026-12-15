"""Helpers for the tests of a book repo and of a plugin. Import them from your own tests.

  from bookbot.testing import copy_repo, no_gpg_env

  def test_x(tmp_path, monkeypatch):
      repo = copy_repo(FIXTURE, tmp_path / "repo")
      for key, value in no_gpg_env().items():
          monkeypatch.setenv(key, value)

For a plugin (see docs/plugins.md):

  from bookbot.testing import OpHarness, install_source, make_repo

  def test_greet(tmp_path, monkeypatch):
      site = install_source(tmp_path / "site", PROJECT)     # the plugin, found through its entry point, no pip
      monkeypatch.syspath_prepend(str(site))
      repo = make_repo(tmp_path / "repo", plugins={"hello": {"surfaces": ["cli", "mcp"]}})
      h = OpHarness(repo)
      assert h.states["hello"].status == "ok"
      assert h.call("hello.greet", {}, surface="mcp")["ok"]
      assert "hello_greet" in h.mcp_tools()
"""

from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import yaml


def copy_repo(src: Path | str, dst: Path | str) -> Path:
    """Copy a fixture repo to dst (a temporary folder) and return dst. Caches and the .git folder stay out."""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", ".git", ".pytest_cache"))
    return Path(dst)


def no_gpg_env() -> dict[str, str]:
    """The environment variables that turn off the signing of git commits and tags in a test."""
    return {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "commit.gpgsign",
        "GIT_CONFIG_VALUE_0": "false",
        "GIT_CONFIG_KEY_1": "tag.gpgsign",
        "GIT_CONFIG_VALUE_1": "false",
    }


def make_repo(folder: Path | str, *, books: dict[str, str] | None = None, plugins: dict[str, Any] | None = None,
              operations: list[str] | None = None, settings: dict[str, Any] | None = None,
              files: dict[str, str] | None = None, git: bool = True) -> Path:
    """A small books repo in folder: books.yaml, a main file per book, and the files you give. Returns folder.

    books:      book id -> the ledger text of that book (default: one book `main` with one open account).
    plugins:    books.yaml `plugins` (for example {"hello": {"surfaces": ["cli", "mcp"], "config": {...}}}).
    operations: books.yaml `operations` (modules of the repo; give their text in files).
    settings:   other top-level keys of books.yaml (for example {"fava": {"writes": True}}).
    files:      path from the repo root -> text.
    git:        make it a git repo with one commit (signing off). It also stops the search for books.yaml here."""
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    books = books if books is not None else {"main": "2026-01-01 open Assets:Cash USD\n"}
    config: dict[str, Any] = {
        "books": {b: {"main": f"{b}/main.beancount", "ledger_dir": b} for b in books},
        **(settings or {}),
    }
    if plugins is not None:
        config["plugins"] = plugins
    if operations is not None:
        config["operations"] = operations
    (root / "books.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8", newline="\n")
    for book, text in books.items():
        (root / book).mkdir(exist_ok=True)
        (root / book / "main.beancount").write_text('option "operating_currency" "USD"\n\n' + text, encoding="utf-8", newline="\n")
    for rel, text in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="\n")
    if git:
        env = {**os.environ, **no_gpg_env()}
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit",
                                                      "-q", "-m", "repo"]):
            subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env)
    return root


def fake_dist(site: Path | str, dist: str, version: str, entry_points: dict[str, dict[str, str]],
              files: dict[str, str] | None = None) -> Path:
    """Write an installed distribution into the folder `site` (its .dist-info and its files), so that a test finds a
    plugin through its entry points without pip. Put `site` on sys.path (monkeypatch.syspath_prepend(site)).

      fake_dist(tmp_path, "bookbot-hello", "0.1.0", {"bookbot.plugins": {"hello": "bookbot_hello.plugin:PLUGIN"}},
                {"bookbot_hello/__init__.py": "", "bookbot_hello/plugin.py": "..."})"""
    site = Path(site)
    info = site / f"{dist.replace('-', '_')}-{version}.dist-info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n", encoding="utf-8", newline="\n")
    groups = [f"[{group}]\n" + "".join(f"{k} = {v}\n" for k, v in eps.items()) for group, eps in entry_points.items()]
    (info / "entry_points.txt").write_text("\n".join(groups), encoding="utf-8", newline="\n")
    for rel, text in (files or {}).items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(text, encoding="utf-8", newline="\n")
    importlib.invalidate_caches()
    return site


def install_source(site: Path | str, project: Path | str) -> Path:
    """Install a plugin project from its source folder into `site` for a test, without pip: its name, version and
    entry points from pyproject.toml, and the .py files of its packages (from src/, or from the project folder).
    Put `site` on sys.path. Returns site."""
    project = Path(project)
    meta = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    src = project / "src" if (project / "src").is_dir() else project
    files = {str(p.relative_to(src)): p.read_text(encoding="utf-8") for p in sorted(src.rglob("*.py"))
             if "tests" not in p.relative_to(src).parts}
    return fake_dist(site, meta["name"], meta.get("version", "0"), meta.get("entry-points", {}), files)


class OpHarness:
    """The operations of a repo as each surface runs them: the catalog of the repo (core, its plugins, its own
    modules), and call() with the rules of the surface.

      cli   `bookbot <name>` in the repo folder: the operation must be on cli.
      api   bookbot.ops.call (Fava): a real write needs the word (confirm=).
      ui    the same, for an operation with a button.
      mcp   the tool: root and trigger fixed, a real write asks the person, who types person_types."""

    def __init__(self, root: Path | str):
        from bookbot import plugins

        self.root = Path(root)
        self.catalog = plugins.current(self.root, reload=True)

    @property
    def states(self):
        return self.catalog.states

    @property
    def registry(self):
        return self.catalog.registry

    def call(self, name: str, data: dict | None = None, *, surface: str = "cli", confirm: str = "",
             person_types: str = "") -> dict:
        from bookbot import ops

        reg = self.registry
        spec = reg.get(name)
        if spec is None:
            raise ops.OpError(f"no operation {name!r}. Operations: {', '.join(sorted(reg))}")
        data = dict(data or {})
        if surface == "cli":  # As `bookbot <name>` in the repo folder: root is the repo unless the caller gives it.
            if not spec.on("cli"):
                raise ops.OpError(f"{name} is not on the command line")
            if "root" in spec.input.model_fields:
                data.setdefault("root", str(self.root))
            return ops.run(name, data, reg)
        if surface in ("api", "ui"):
            if "root" in spec.input.model_fields:
                data["root"] = str(self.root)
            if "trigger" in spec.input.model_fields:
                data["trigger"] = "button" if surface == "ui" else "api"
            return ops.call(name, data, surface=surface, confirm=confirm, registry=reg)
        if surface != "mcp":
            raise ops.OpError(f"no surface {surface!r}")
        if not spec.on("mcp"):
            raise ops.OpError(f"{name} is not on the mcp surface")
        if spec.writes and data.get("dry_run", True) is not True and person_types != spec.confirm:
            raise PermissionError(f"The person did not type {spec.confirm}. Nothing was written.")
        data = {k: v for k, v in data.items() if k not in ("root", "trigger")}
        return ops.run(name, {**data, **ops.surface_fixed(spec, {"root": str(self.root)})}, reg)

    def mcp_tools(self) -> list[str]:
        """The tool names that `bookbot mcp serve` gives for this repo."""
        return sorted(s.tool_name for s in self.registry.values() if s.on("mcp"))

    def describe(self) -> list[dict]:
        from bookbot import ops

        return ops.describe(self.registry)


def assert_import_clean(module: str, paths: list[str] | None = None) -> None:
    """Fail when importing module (in a new process) writes a file, uses the network or starts a program. A manifest
    and an operations module must do none of it at import."""
    from bookbot.plugins import import_effects

    got = import_effects(module, paths)
    assert not got["error"], f"importing {module} fails: {got['error']}"
    assert not got["events"], f"importing {module} does IO: {got['events']}"
