"""Plugins (bookbot.plugins): discovery, the books.yaml allowlist, namespaces, surfaces, config, error isolation, the
repo plugin, the plugins of bookbot, connectors, plugins.list and plugins.doctor. Each plugin here is a package in a
temporary folder with a .dist-info (bookbot.testing.fake_dist), found through its entry point as pip would install it."""

import json
import os
import subprocess
import sys
import textwrap
import uuid
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from bookbot import config, ops, plugins
from bookbot.testing import OpHarness, fake_dist, make_repo

# A plugin of another package installed here must not change these tests (conftest.hermetic_plugins).
pytestmark = pytest.mark.usefixtures("hermetic_plugins")


def _pkg() -> str:
    return "bbp_" + uuid.uuid4().hex[:8]  # A new package name per test: sys.modules keeps imported modules.


MANIFEST = """
from bookbot.api import Plugin, Capabilities
PLUGIN = Plugin(name={name!r}, api={api!r}, summary="test plugin", ops=("{pkg}.ops",), config={config!r},
                connectors={connectors!r}, capabilities=Capabilities(writes={writes!r}))
"""

OPS = """
from pydantic import BaseModel, ConfigDict
from bookbot.api import op

class In(BaseModel):
    root: str | None = None

class SaveIn(BaseModel):
    dry_run: bool = True

class Out(BaseModel):
    ok: bool = True
    text: str = ""

@op("{name}.greet", In, Out, ui="Greet")
def greet(inp):
    "Say hello."
    return Out(text="hello")

@op("{name}.save", SaveIn, Out, writes=True)
def save(inp):
    "Write something."
    return Out(text="dry" if inp.dry_run else "wrote")

class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    greeting: str = "hello"
"""

CONNECTOR = """
from bookbot.connectors import Batch, PostingOptions, Snapshot

class Echo:
    name = "echo"
    source = "echo"
    Options = PostingOptions
    def fetch(self, ctx):
        return Snapshot(connector="echo", step=ctx.step, fetched_at="", start="", days=0)
    def normalize(self, snap, opts):
        return Batch()
"""


def make_plugin(site: Path, name: str = "hello", *, api=(1, 0), writes=True, config=True, extra_ops: str = "",
                manifest_extra: str = "", dist: str = "", version: str = "0.1.0", connectors=None) -> str:
    pkg = _pkg()
    files = {
        f"{pkg}/__init__.py": "",
        f"{pkg}/plugin.py": MANIFEST.format(name=name, api=api, pkg=pkg, config=f"{pkg}.ops:Settings" if config else "",
                                           writes=writes, connectors=connectors or {}) + manifest_extra,
        f"{pkg}/ops.py": OPS.format(name=name) + textwrap.dedent(extra_ops),
        f"{pkg}/conn.py": CONNECTOR,
    }
    fake_dist(site, dist or f"bookbot-{name}-{pkg}", version, {"bookbot.plugins": {name: f"{pkg}.plugin:PLUGIN"}},
              files)
    return pkg


@pytest.fixture
def site(tmp_path, monkeypatch):
    folder = tmp_path / "site"
    folder.mkdir()
    monkeypatch.syspath_prepend(str(folder))
    return folder


def repo_with(tmp_path: Path, plugins_yaml=None, operations=None, files=None) -> Path:
    return make_repo(tmp_path / "repo", plugins=plugins_yaml, operations=operations, files=files)


REPO_MODULE = '''
from pydantic import BaseModel
from bookbot.api import op
class I(BaseModel):
    pass
class O(BaseModel):
    ok: bool = True
'''


# Discovery and the allowlist.


def test_an_installed_plugin_that_is_not_turned_on_is_never_imported(tmp_path, site):
    pkg = make_plugin(site, manifest_extra="raise RuntimeError('imported!')\n")
    repo = repo_with(tmp_path)
    cat = plugins.load_catalog(repo)
    assert cat.states["hello"].status == "available"
    assert f"{pkg}.plugin" not in sys.modules
    assert not any(n.startswith("hello.") for n in cat.registry)
    doctor = OpHarness(repo).call("plugins.doctor")
    assert any(p["level"] == "info" and "not turned on" in p["text"] for p in doctor["problems"])


def test_a_turned_on_plugin_has_namespaced_ops_and_only_the_granted_surfaces(tmp_path, site):
    make_plugin(site)
    repo = repo_with(tmp_path, {"hello": {"surfaces": ["cli", "api", "ui"], "config": {"greeting": "hi"}}})
    h = OpHarness(repo)
    state = h.states["hello"]
    assert state.status == "ok", state.errors
    assert state.ops == ["hello.greet", "hello.save"] and state.surfaces == ["api", "cli", "ui"]
    greet = h.registry["hello.greet"]
    assert greet.plugin == "hello" and greet.surfaces == {"cli", "api", "ui"}
    assert h.catalog.settings["hello"].greeting == "hi"
    assert plugins.settings("hello", repo).greeting == "hi"
    assert h.call("hello.greet", surface="ui")["text"] == "hello"
    with pytest.raises(ops.OpError, match="not on the mcp surface"):
        h.call("hello.greet", surface="mcp")
    with pytest.raises(ops.OpError, match="not on the mcp surface"):
        ops.call("hello.greet", {}, surface="mcp", registry=h.registry)
    assert "check_all" in h.mcp_tools() and not any(n.startswith("hello_") for n in h.mcp_tools())

    class Server:
        def __init__(self):
            self.names = []

        def add_tool(self, fn, name, description):
            self.names.append(name)

    server = Server()
    ops.attach(server, registry=h.registry, read_only=True, fixed={"root": str(repo)})
    assert "check_all" in server.names and not any(n.startswith("hello_") for n in server.names)
    row = next(r for r in h.describe() if r["name"] == "hello.greet")
    assert row["plugin"] == "hello" and row["surfaces"] == ["api", "cli", "ui"] and row["cli_only"] is False


def test_the_default_grant_is_the_command_line_only(tmp_path, site):
    make_plugin(site)
    repo = repo_with(tmp_path, {"hello": {}})
    h = OpHarness(repo)
    assert h.registry["hello.greet"].surfaces == {"cli"} and h.registry["hello.greet"].ui == ""
    assert h.registry["hello.greet"].cli_only  # The property of v0.4 still answers.
    assert h.call("hello.greet")["text"] == "hello"
    with pytest.raises(ops.OpError, match="not on the api surface|command line only"):
        h.call("hello.greet", surface="api")


def test_mcp_must_be_granted_and_a_write_asks_the_person(tmp_path, site):
    make_plugin(site)
    repo = repo_with(tmp_path, {"hello": {"surfaces": ["cli", "mcp"]}})
    h = OpHarness(repo)
    assert {"hello_greet", "hello_save"} <= set(h.mcp_tools())
    assert h.call("hello.save", {}, surface="mcp")["text"] == "dry"
    with pytest.raises(PermissionError):
        h.call("hello.save", {"dry_run": False}, surface="mcp", person_types="NO")
    assert h.call("hello.save", {"dry_run": False}, surface="mcp", person_types="BOOK")["text"] == "wrote"


def test_the_manifest_can_narrow_the_surfaces(tmp_path, site):
    make_plugin(site, manifest_extra="import dataclasses\nPLUGIN = dataclasses.replace(PLUGIN, "
                                     "surfaces=frozenset({'cli', 'api'}))\n")
    repo = repo_with(tmp_path, {"hello": {"surfaces": ["cli", "mcp", "api"]}})
    state = plugins.load_catalog(repo).states["hello"]
    assert state.surfaces == ["api", "cli"]  # books.yaml asked for mcp, the manifest does not allow it.


# Error isolation.


def test_a_broken_plugin_does_not_stop_core_or_another_plugin(tmp_path, site):
    make_plugin(site, "good")
    make_plugin(site, "bad", manifest_extra="import no_such_module_xyz\n")
    repo = repo_with(tmp_path, {"good": {}, "bad": {}})
    cat = plugins.load_catalog(repo)
    assert cat.states["good"].status == "ok"
    assert cat.states["bad"].status == "error"
    assert "No module named 'no_such_module_xyz'" in cat.states["bad"].errors[0]
    assert "check.all" in cat.registry and "good.greet" in cat.registry
    listed = OpHarness(repo).call("plugins.list")
    assert listed["ok"] is False and {r["name"]: r["status"] for r in listed["plugins"]}["bad"] == "error"


def test_a_system_exit_at_import_is_a_plugin_error(tmp_path, site):
    make_plugin(site, "bad", extra_ops="raise SystemExit(3)\n")
    repo = repo_with(tmp_path, {"bad": {}})
    state = plugins.load_catalog(repo).states["bad"]
    assert state.status == "error" and "SystemExit" in state.errors[0]


def test_each_operation_is_checked_on_its_own(tmp_path, site):
    extra = '''
    @op("check.all", In, Out)
    def shadow(inp):
        "Take the name of a core operation."
        return Out()
    '''
    make_plugin(site, extra_ops=extra)
    repo = repo_with(tmp_path, {"hello": {}})
    state = plugins.load_catalog(repo).states["hello"]
    assert state.status == "partial"
    assert state.ops == ["hello.greet", "hello.save"]
    assert any("is named hello.<something>" in e for e in state.errors)


def test_a_write_needs_the_writes_capability(tmp_path, site):
    make_plugin(site, writes=False)
    repo = repo_with(tmp_path, {"hello": {}})
    cat = plugins.load_catalog(repo)
    assert "hello.greet" in cat.registry and "hello.save" not in cat.registry
    assert any("capabilities.writes" in e for e in cat.states["hello"].errors)


# The repo plugin (books.yaml `operations`).


def test_a_repo_module_that_takes_a_core_name_loses_that_one_operation(tmp_path):
    m = _pkg()
    repo = repo_with(tmp_path, operations=[m], files={f"{m}.py": REPO_MODULE + '''
@op("check.all", I, O)
def shadow(inp):
    "Same name as core."
    return O()
@op("x.ok", I, O)
def fine(inp):
    "Fine."
    return O()
'''})
    cat = plugins.load_catalog(repo)
    assert cat.states["repo"].status == "partial"
    assert cat.registry["check.all"].plugin == "core" and cat.registry["x.ok"].plugin == "repo"
    assert "core (bookbot.checks) already has" in cat.states["repo"].errors[0]


def test_a_repo_operation_in_a_reserved_namespace_is_a_warning(tmp_path):
    """A repo operation in a namespace of core (here rules.explain: core plans it) loads, and doctor warns before core
    takes the name. (review.decide was the example until core took it.)"""
    m = _pkg()
    repo = repo_with(tmp_path, operations=[m], files={f"{m}.py": REPO_MODULE + '''
@op("rules.explain", I, O)
def explain(inp):
    "A repo operation in a namespace of core."
    return O()
'''})
    cat = plugins.load_catalog(repo)
    assert cat.states["repo"].status == "ok" and "rules.explain" in cat.registry
    doctor = OpHarness(repo).call("plugins.doctor")
    warn = [p for p in doctor["problems"] if p["plugin"] == "repo" and p["level"] == "warning"]
    assert doctor["ok"] is True and "namespace 'rules'" in warn[0]["text"]


def test_an_mcp_tool_name_is_unique_across_repo_and_plugins(tmp_path, site):
    make_plugin(site, extra_ops='''
    @op("hello.a_b", In, Out)
    def ab(inp):
        "Tool name hello_a_b."
        return Out()
    ''')
    m = _pkg()
    repo = repo_with(tmp_path, {"hello": {}}, [m], {f"{m}.py": REPO_MODULE + '''
@op("hello_a.b", I, O)
def x(inp):
    "Tool name hello_a_b too."
    return O()
'''})
    cat = plugins.load_catalog(repo)
    assert "hello_a.b" in cat.registry and "hello.a_b" not in cat.registry  # The repo loads before the plugins.
    assert any("MCP tool name 'hello_a_b'" in e for e in cat.states["hello"].errors)


# Config, versions, names.


@pytest.mark.parametrize("cfg,expected", [
    ({"nope": 1}, "plugins.hello.config: nope: Extra inputs are not permitted"),
    ({"greeting": [1]}, "plugins.hello.config: greeting: Input should be a valid string"),
])
def test_the_plugin_config_is_checked_by_its_model(tmp_path, site, cfg, expected):
    make_plugin(site)
    repo = repo_with(tmp_path, {"hello": {"config": cfg}})
    state = plugins.load_catalog(repo).states["hello"]
    assert state.status == "error" and expected in state.errors[0]


def test_config_for_a_plugin_with_no_model_is_an_error(tmp_path, site):
    make_plugin(site, config=False)
    repo = repo_with(tmp_path, {"hello": {"config": {"x": 1}}})
    assert "takes no config" in plugins.load_catalog(repo).states["hello"].errors[0]


def test_a_bad_entry_in_books_yaml_is_a_config_error(tmp_path):
    repo = repo_with(tmp_path, {"hello": {"surfaces": ["cli", "telepathy"]}})
    with pytest.raises(config.ConfigError, match="plugins.hello.surfaces"):
        plugins.load_catalog(repo)


@pytest.mark.parametrize("api,text", [((2, 0), "needs the bookbot API 2.0"), ((1, 9), "Update bookbot"),
                                      ((0, 3), "Update bookbot-hello")])
def test_an_api_that_this_bookbot_does_not_have_is_refused(tmp_path, site, api, text):
    make_plugin(site, api=api)
    repo = repo_with(tmp_path, {"hello": {}})
    state = plugins.load_catalog(repo).states["hello"]
    assert state.status == "error" and text in state.errors[0]


def test_version_range_missing_and_disabled(tmp_path, site):
    make_plugin(site, version="0.2.5")
    make_plugin(site, "ranged", version="0.3.1")
    make_plugin(site, "badrange")
    repo = repo_with(tmp_path, {"hello": {"version": ">=0.3"}, "ranged": {"version": ">=0.3,<0.4"},
                                "badrange": {"version": "about 1"}, "gone": {}, "paused": {"enabled": False}})
    states = plugins.load_catalog(repo).states
    assert "wants >=0.3" in states["hello"].errors[0]
    assert states["ranged"].status == "ok"
    assert "not a version range" in states["badrange"].errors[0]
    assert states["gone"].status == "missing"
    assert states["paused"].status == "disabled" and not states["paused"].errors


def test_one_plugin_name_in_two_distributions_loads_neither(tmp_path, site):
    make_plugin(site, dist="bookbot-hello-a")
    make_plugin(site, dist="bookbot-hello-b")
    repo = repo_with(tmp_path, {"hello": {}})
    cat = plugins.load_catalog(repo)
    assert cat.states["hello"].status == "missing"
    assert "more than one package" in cat.problems[0] and "bookbot-hello-a" in cat.problems[0]


def test_a_package_cannot_take_a_name_of_bookbot(tmp_path, site):
    make_plugin(site, "review")
    make_plugin(site, "simplefin")
    cat = plugins.load_catalog(repo_with(tmp_path, {"review": {}}))
    assert any("'review'" in p and "keeps for itself" in p for p in cat.problems)
    assert any("'simplefin'" in p for p in cat.problems)
    assert cat.states["simplefin"].builtin and cat.states["simplefin"].dist == "bookbot-ledger"
    assert cat.states["review"].status == "missing"


def test_a_yaml_boolean_plugin_name_loads_and_the_doctor_says_to_quote_it(tmp_path):
    repo = make_repo(tmp_path / "repo")
    with (repo / "books.yaml").open("a") as f:
        f.write("plugins:\n  off: {}\n")
    assert "false" in config.load_books(repo).plugins  # books.yaml still loads.
    doctor = OpHarness(repo).call("plugins.doctor")
    assert any("Quote the plugin name" in p["text"] for p in doctor["problems"])


def test_a_secret_ref_takes_a_reference_only():
    class Settings(BaseModel):
        key: config.SecretRef

    assert Settings(key="keychain:stripe").key == "keychain:stripe"
    with pytest.raises(ValidationError, match="reference"):
        Settings(key="sk_live_123")


# The surfaces: CLI, check.all.


def _env(site: Path) -> dict:
    return {**os.environ, "PYTHONPATH": os.pathsep.join([str(site), os.environ.get("PYTHONPATH", "")])}


def test_the_cli_warns_on_stderr_and_strict_mode_stops(tmp_path, site):
    make_plugin(site, "bad", manifest_extra="raise RuntimeError('boom')\n")
    repo = repo_with(tmp_path, {"bad": {}})
    env = _env(site)
    done = subprocess.run([sys.executable, "-m", "bookbot", "books.list"], cwd=repo, env=env, capture_output=True,
                          text=True, check=False)
    assert done.returncode == 0 and json.loads(done.stdout)["ok"] is True
    assert "plugin bad: error" in done.stderr and "boom" in done.stderr and "Traceback" not in done.stderr
    env[plugins.STRICT_ENV] = "1"
    done = subprocess.run([sys.executable, "-m", "bookbot", "books.list"], cwd=repo, env=env, capture_output=True,
                          text=True, check=False)
    assert done.returncode == 2 and "plugins.doctor" in json.loads(done.stdout)["error"]


def test_the_strict_plugins_flag_stops_as_the_env_variable_does(tmp_path, site):
    """`bookbot --strict-plugins check.all`: the pre-commit hook of a new repo, with no `env` (Windows has none)."""
    make_plugin(site, "bad", manifest_extra="raise RuntimeError('boom')\n")
    repo = repo_with(tmp_path, {"bad": {}})
    env = _env(site)
    env.pop(plugins.STRICT_ENV, None)
    done = subprocess.run([sys.executable, "-m", "bookbot", "--strict-plugins", "books.list"], cwd=repo, env=env,
                          capture_output=True, text=True, check=False)
    assert done.returncode == 2 and "plugins.doctor" in json.loads(done.stdout)["error"]
    good = repo_with(tmp_path / "good", {})  # No plugin that fails: the flag changes nothing else.
    done = subprocess.run([sys.executable, "-m", "bookbot", "--strict-plugins", "books.list"], cwd=good, env=env,
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0 and json.loads(done.stdout)["ok"] is True, done.stderr


def test_the_cli_runs_a_plugin_operation_and_refuses_one_not_on_the_cli(tmp_path, site):
    make_plugin(site, extra_ops='''
    @op("hello.agent", In, Out, surfaces=("mcp",))
    def agent(inp):
        "For an agent only."
        return Out()
    ''')
    repo = repo_with(tmp_path, {"hello": {"surfaces": ["cli", "mcp"]}})
    run = [sys.executable, "-m", "bookbot"]
    done = subprocess.run([*run, "hello.greet"], cwd=repo, env=_env(site), capture_output=True, text=True, check=False)
    assert done.returncode == 0 and json.loads(done.stdout)["text"] == "hello"
    done = subprocess.run([*run, "hello.agent"], cwd=repo, env=_env(site), capture_output=True, text=True, check=False)
    assert done.returncode == 2 and "not on the command line" in json.loads(done.stdout)["error"]
    done = subprocess.run([*run, "help"], cwd=repo, env=_env(site), capture_output=True, text=True, check=False)
    assert "hello.greet" in done.stdout and "hello.agent" not in done.stdout


def test_check_all_has_a_plugins_row(tmp_path, site):
    make_plugin(site, "good")
    make_plugin(site, "bad", manifest_extra="raise RuntimeError('boom')\n")
    repo = repo_with(tmp_path, {"good": {}})
    out = OpHarness(repo).call("check.all")
    row = next(r for r in out["results"] if r["check"] == "plugins")
    assert row["ok"] is True and "good" in row["detail"]
    bad = repo_with(tmp_path / "b", {"good": {}, "bad": {}})
    out = OpHarness(bad).call("check.all")
    row = next(r for r in out["results"] if r["check"] == "plugins")
    assert out["ok"] is False and row["ok"] is False and "boom" in row["detail"] and row["data"]["failed"] == ["bad"]
    plain = make_repo(tmp_path / "plain")
    assert not [r for r in OpHarness(plain).call("check.all")["results"] if r["check"] == "plugins"]


# The plugins of bookbot: simplefin.


def test_simplefin_is_a_plugin_of_bookbot_that_is_on_by_default(tmp_path):
    cat = plugins.load_catalog(make_repo(tmp_path / "repo"))
    state = cat.states["simplefin"]
    assert state.builtin and state.status == "ok" and state.connectors == ["simplefin"]
    assert "simplefin.status" in cat.registry and cat.registry["simplefin.status"].plugin == "simplefin"
    assert cat.registry["simplefin.status"].on("mcp")
    assert cat.registry["simplefin.claim"].cli_only  # cli_only=True in its module still means the terminal only.


def test_simplefin_can_be_turned_off_or_narrowed(tmp_path):
    from bookbot.connectors import ConnectorError, load_connector

    off = make_repo(tmp_path / "off", plugins={"simplefin": {"enabled": False}})
    cat = plugins.load_catalog(off)
    assert cat.states["simplefin"].status == "disabled" and not any(n.startswith("simplefin.") for n in cat.registry)
    plugins.current(off, reload=True)
    with pytest.raises(ConnectorError, match="disabled"):
        load_connector("simplefin", off)
    narrow = make_repo(tmp_path / "narrow", plugins={"simplefin": {"surfaces": ["cli"]}})
    cat = plugins.load_catalog(narrow)
    assert cat.registry["simplefin.status"].surfaces == {"cli"}
    from bookbot.connectors.simplefin import SimpleFIN

    assert load_connector("simplefin") is SimpleFIN  # No books.yaml given: the plugins of bookbot are on.


def test_csv_and_ofx_are_on_by_default_and_evm_is_off_until_listed(tmp_path):
    """bookbot ships a plugin for each connector. The file connectors are on in each repo; evm is experimental (it
    sends wallet addresses to an explorer), so a repo turns it on by name."""
    from bookbot.connectors import ConnectorError, load_connector, names
    from bookbot.connectors.csvfile import CsvFile
    from bookbot.connectors.evm import Evm

    plain = make_repo(tmp_path / "plain")
    cat = plugins.current(plain, reload=True)
    assert {n: (s.builtin, s.status) for n, s in cat.states.items() if n in plugins.BUILTIN} == {
        "csv": (True, "ok"), "evm": (True, "available"), "ofx": (True, "ok"), "prices": (True, "available"),
        "qif": (True, "ok"), "simplefin": (True, "ok")}
    assert load_connector("csv", plain) is CsvFile and set(names(plain)) >= {"csv", "ofx", "simplefin"}
    with pytest.raises(ConnectorError, match=r"plugin 'evm' is not turned on in books.yaml. Add `plugins: \{evm"):
        load_connector("evm", plain)
    listed = make_repo(tmp_path / "listed", plugins={"evm": {}, "csv": {"enabled": False}})
    cat = plugins.current(listed, reload=True)
    assert cat.states["evm"].status == "ok" and cat.states["csv"].status == "disabled"
    assert load_connector("evm", listed) is Evm and "csv" not in names(listed)
    with pytest.raises(ConnectorError, match="disabled"):
        load_connector("csv", listed)
    typo = plugins.current(make_repo(tmp_path / "typo", plugins={"evn": {}}), reload=True).states["evn"]
    assert typo.status == "missing" and "no installed package" in typo.errors[0]
    assert {"csv", "evm", "ofx", "prices", "qif", "simplefin"} <= plugins.RESERVED


# Connectors of a plugin.


def _sources(root: Path, connector: str) -> Path:
    import yaml

    (root / "sources.yaml").write_text(yaml.safe_dump({"steps": [
        {"id": "s", "connector": connector, "options": {"out": "main/x.beancount"}}]}))
    return root / "sources.yaml"


def test_a_connector_of_a_plugin_is_plugin_dot_name_and_needs_the_plugin_on(tmp_path, site):
    from bookbot.connectors import ConnectorError, load_connector, names
    from bookbot.pipeline.sources import load_pipeline

    pkg = make_plugin(site, connectors={"echo": "{pkg}.conn:Echo"})
    plugin_file = site / pkg / "plugin.py"
    plugin_file.write_text(plugin_file.read_text().replace("{pkg}", pkg))
    on = repo_with(tmp_path, {"hello": {}})
    assert load_connector("hello.echo", on).name == "echo"
    assert "hello.echo" in names(on)
    assert load_pipeline(_sources(on, "hello.echo")).steps[0].connector == "hello.echo"
    off = make_repo(tmp_path / "off")
    plugins.current(off, reload=True)
    with pytest.raises(ConnectorError, match="not turned on"):
        load_connector("hello.echo", off)
    with pytest.raises(config.ConfigError, match="not turned on"):  # 0.4: sources.yaml problems are one ConfigError.
        load_pipeline(_sources(off, "hello.echo"))
    with pytest.raises(ConnectorError, match="no connector 'nope'"):
        load_connector("hello.nope", on)


def test_the_older_connector_group_still_works_and_the_doctor_says_so(tmp_path, site):
    from bookbot.connectors import load_connector

    pkg = _pkg()
    fake_dist(site, "bookbot-echo", "0.1.0", {"bookbot.connectors": {"echo": f"{pkg}.conn:Echo"}},
              {f"{pkg}/__init__.py": "", f"{pkg}/conn.py": CONNECTOR})
    repo = make_repo(tmp_path / "repo")
    assert load_connector("echo", repo).source == "echo"
    doctor = OpHarness(repo).call("plugins.doctor")
    assert any("older entry point group" in p["text"] and "bookbot-echo" in p["text"] for p in doctor["problems"])


def test_a_connector_path_needs_a_sources_yaml_of_this_user(tmp_path, monkeypatch):
    from bookbot.connectors import load_connector

    repo = make_repo(tmp_path / "repo")
    _sources(repo, "bookbot.connectors.simplefin:SimpleFIN")
    assert load_connector("bookbot.connectors.simplefin:SimpleFIN", repo).source == "simplefin"
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(repo / "sources.yaml").st_uid + 1)
    with pytest.raises(config.UntrustedRoot, match="sources.yaml belongs to another user"):
        load_connector("bookbot.connectors.simplefin:SimpleFIN", repo)


# Doctor.


def test_import_effects_finds_io_at_import(tmp_path, site):
    target = tmp_path / "written.txt"
    pkg = make_plugin(site, manifest_extra=f"open({str(target)!r}, 'w').write('x')\n")
    got = plugins.import_effects(f"{pkg}.plugin", [str(site)])
    assert ["write", str(target)] in got["events"]
    clean = make_plugin(site, "clean")
    assert plugins.import_effects(f"{clean}.plugin", [str(site)])["events"] == []


def test_doctor_deep_reports_io_at_import(tmp_path, site):
    target = tmp_path / "written.txt"
    make_plugin(site, extra_ops=f"open({str(target)!r}, 'w').write('x')\n")
    m = _pkg()
    repo = repo_with(tmp_path, {"hello": {}}, [m], {f"{m}.py": "import socket\nsocket.getaddrinfo('localhost', 80)\n"})
    doctor = OpHarness(repo).call("plugins.doctor", {"deep": True})
    texts = [(p["plugin"], p["text"]) for p in doctor["problems"] if p["level"] == "warning"]
    assert any(n == "hello" and f"does write: {target}" in t for n, t in texts), texts
    assert any(n == "repo" and "does network: localhost" in t for n, t in texts), texts
    assert not any("alone fails" in t for _, t in texts), texts


def test_the_doctor_runs_the_check_of_the_plugin(tmp_path, site):
    pkg = make_plugin(site, extra_ops='''
    def doctor(root, settings):
        return [f"greeting is {settings.greeting}"]
    ''')
    plugin_file = site / pkg / "plugin.py"
    plugin_file.write_text(plugin_file.read_text() + f"PLUGIN = __import__('dataclasses').replace(PLUGIN, "
                                                     f"doctor='{pkg}.ops:doctor')\n")
    repo = repo_with(tmp_path, {"hello": {"config": {"greeting": "hey"}}})
    plugins.current(repo, reload=True)
    doctor = OpHarness(repo).call("plugins.doctor")
    assert any(p["plugin"] == "hello" and p["text"] == "greeting is hey" for p in doctor["problems"])


def test_plugins_doctor_is_not_an_mcp_tool():
    from bookbot import pluginops  # noqa: F401  (registers the operations)

    spec = {o.name: o for o in ops.operations()}["plugins.doctor"]
    assert not spec.on("mcp") and spec.on("cli") and spec.on("api")


def test_the_default_grant_is_the_manifest_for_a_plugin_of_bookbot_and_cli_for_another_and_the_docs_say_so(
        tmp_path, site):
    """The CHANGELOG said "The default grant is `[cli]`", but the plugins of bookbot have the surfaces of their
    manifests. Each doc that names the default grant says both."""
    make_plugin(site)
    cat = plugins.load_catalog(repo_with(tmp_path, {"hello": {}, "simplefin": {}}))
    assert cat.states["hello"].surfaces == ["cli"]
    assert cat.states["simplefin"].surfaces == ["api", "cli", "mcp", "ui"]
    assert cat.registry["simplefin.status"].surfaces == {"api", "cli", "mcp", "ui"}
    unlisted = plugins.load_catalog(make_repo(tmp_path / "plain"))
    assert unlisted.states["simplefin"].surfaces == ["api", "cli", "mcp", "ui"]
    top = Path(__file__).resolve().parents[2]
    for name in ("CHANGELOG.md", "SECURITY.md", "docs/plugins.md", "docs/connectors.md", "docs/concepts.md"):
        text = " ".join((top / name).read_text().split())
        assert "The default grant is `[cli]`" not in text, name
        if "default grant" in text:
            assert "default grant of a plugin of another package is `[cli]`" in text, name
    assert "surfaces of their manifests" in " ".join((top / "docs/connectors.md").read_text().split())
