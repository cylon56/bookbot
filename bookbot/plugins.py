"""Plugins: code of another package (or of the repo) that adds operations and connectors to bookbot.

A plugin package names one manifest (a bookbot.api.Plugin) in the entry point group `bookbot.plugins`:

  [project.entry-points."bookbot.plugins"]
  invoicing = "bookbot_invoicing.plugin:PLUGIN"

Discovery reads the entry points and imports nothing. A plugin loads only when books.yaml lists it:

  plugins:
    invoicing:
      version: ">=0.3,<0.4"       # optional: a range of the package version
      surfaces: [cli, api, ui]    # default [cli]: an agent gets no tool of the plugin unless mcp is listed
      config: {ar_account: Assets:Receivable}   # checked by the plugin's own model

The operations of a plugin are named `<plugin>.<op>`. Their surfaces are the ones of the operation, of the manifest
and of the books.yaml grant, all three. The modules of books.yaml `operations` are the plugin `repo`: their names
stay as they are, and they have all surfaces. bookbot ships some plugins (BUILTIN: simplefin, csv, ofx, qif, evm,
prices): they are on unless books.yaml says `enabled: false` (evm, which is experimental, and prices, which asks a
public service, are off until books.yaml lists them: BUILTIN_OFF), and they have the surfaces of their manifest
unless books.yaml narrows them.

Order: core, the plugins of bookbot, repo, then the other plugins by name. The first one with a name keeps it; a later
operation with that name (or with its MCP tool name) is refused alone, with a message that names both.

Each load step is isolated. An error marks one plugin (or one operation) as failed; core and the other plugins keep
working. The CLI prints one line per failed plugin on stderr; BOOKBOT_PLUGINS_STRICT=1 makes it exit 2. check.all has
a `plugins` row. `bookbot plugins.list` and `bookbot plugins.doctor` show the state.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import os
import re
import subprocess
import sys
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ValidationError

from bookbot import ops, platform
from bookbot.config import CONFIG_NAME, PluginEntry, find_root, load_books

GROUP = "bookbot.plugins"
API_VERSION = (1, 0)  # bookbot.api: (major, minor). A plugin built for (1, n) works with (1, m) when n <= m.
STRICT_ENV = "BOOKBOT_PLUGINS_STRICT"  # 1: a plugin that fails to load stops the CLI (exit 2) and the MCP server.
NAME = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
# Words that YAML 1.1 (PyYAML) reads as a boolean when they are a key: `off:` is False, not "off".
YAML_BOOLEANS = frozenset({"yes", "no", "true", "false", "on", "off"})
# The plugins that bookbot ships. Name -> its manifest. On by default; books.yaml can turn one off or narrow it.
BUILTIN = {"csv": "bookbot.connectors.plugin:CSV", "evm": "bookbot.connectors.plugin:EVM",
           "ofx": "bookbot.connectors.plugin:OFX", "prices": "bookbot.connectors.plugin:PRICES",
           "qif": "bookbot.connectors.plugin:QIF", "simplefin": "bookbot.connectors.plugin:PLUGIN"}
# The plugins of bookbot that stay off until books.yaml lists them (`plugins: {evm: {}}`). evm is experimental: its
# options may change, it sends wallet addresses to a third-party explorer, and it may move to a package of its own.
# prices sends the names of the currencies to a public service, so a repo turns it on by name too.
BUILTIN_OFF = frozenset({"evm", "prices"})
# Namespaces of core and of the plugins of bookbot: no other plugin may take one. Core adds operations only in these
# namespaces, so a new version of bookbot never takes the name of an operation of a plugin.
RESERVED = frozenset({"accounts", "api", "audit", "books", "bookbot", "cash", "changes", "check", "connectors", "core",
                      "dashboards", "entries", "export", "fava", "help", "history", "inbox", "init", "mapping",
                      "mcp", "periods", "pipeline", "plan", "plugins", "report", "repo", "review", "rules", "schedule",
                      "snapshot", "sources", "task", "tx", "view", *BUILTIN})
ALL = ops.ALL_SURFACES


@dataclass(frozen=True)
class Capabilities:
    """What a plugin says that it does. Shown to the owner (plugins.list); checked where bookbot can check it (an
    operation that writes needs `writes`). It is a disclosure, not a sandbox."""

    writes: bool = False  # It has operations that write files of the repo.
    network: tuple[str, ...] = ()  # The hosts that it contacts.
    secrets: bool = False  # It reads secrets (keychain: or env: references).
    subprocess: bool = False  # It starts programs.


@dataclass(frozen=True, eq=False)
class Plugin:
    """The manifest of a plugin. Its module must be cheap to import: strings and this one call, no IO, no heavy
    imports. Every reference is a string, "module" or "module:attr", imported only when the plugin loads."""

    name: str  # The books.yaml key and the namespace of its operations: lower case, digits and '-'.
    api: tuple[int, int]  # The bookbot.api version that it was built for.
    summary: str = ""
    ops: tuple[str, ...] = ()  # Modules that register operations (bookbot.api.op), all named `<name>.<op>`.
    config: str = ""  # "module:Model": the pydantic model of books.yaml plugins.<name>.config. Empty: no config.
    connectors: dict[str, str] = field(default_factory=dict)  # name -> "module:Class". sources.yaml: `<plugin>.<name>`.
    surfaces: frozenset = ALL  # The most surfaces that its operations may use.
    capabilities: Capabilities = Capabilities()
    doctor: str = ""  # "module:function" (root, settings) -> list of problems, for plugins.doctor. Optional.


@dataclass
class Found:
    """An installed plugin: its entry point, read without an import."""

    name: str
    value: str  # "module:attr" of the manifest.
    dist: str
    version: str
    ep: Any = None  # The entry point. None for a plugin of bookbot.
    builtin: bool = False


@dataclass
class PluginState:
    name: str
    dist: str = ""
    version: str = ""
    enabled: bool = False
    builtin: bool = False
    status: str = "available"  # available, ok, partial, error, disabled, missing
    summary: str = ""
    api: str = ""
    ops: list[str] = field(default_factory=list)
    surfaces: list[str] = field(default_factory=list)
    connectors: list[str] = field(default_factory=list)
    capabilities: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)  # Load errors and refused operations.
    warnings: list[str] = field(default_factory=list)  # Things to fix that do not stop it (doctor shows them).
    modules: list[str] = field(default_factory=list)


@dataclass
class Catalog:
    """The operations of one repo (core, its plugins and its own modules) and the state of each plugin."""

    root: Path | None
    registry: dict[str, ops.Op]
    states: dict[str, PluginState]
    problems: list[str] = field(default_factory=list)  # Discovery problems, not of one plugin.
    settings: dict[str, BaseModel] = field(default_factory=dict)  # Checked config of each plugin that has one.
    manifests: dict[str, Plugin] = field(default_factory=dict)  # The manifest of each plugin that loaded.
    repo_errors: dict[str, str] = field(default_factory=dict)  # Module of books.yaml `operations` -> its error.

    @property
    def failed(self) -> list[PluginState]:
        """The plugins (repo too) with an error: turned on but not loaded, or with a refused operation."""
        return [s for s in self.states.values() if s.errors]

    @property
    def ok(self) -> bool:
        return not self.failed and not self.problems

    def lines(self) -> list[str]:
        """One line for each failed plugin and each discovery problem. For stderr."""
        return [*self.problems, *(f"plugin {s.name}: {s.status}: {'; '.join(s.errors)}" for s in self.failed)]

    def connector(self, name: str) -> str:
        """The "module:Class" of the connector `<plugin>.<name>`, or of a bare name of a plugin of bookbot (simplefin, csv).
        Raise LookupError with a message that says what to do."""
        if "." in name:
            plugin, _, conn = name.partition(".")
        else:
            plugin = next((b for b in sorted(BUILTIN) if name in _builtin_connectors(b)), "")
            conn = name
            if not plugin:
                raise LookupError(f"no connector {name!r} in bookbot")
        state = self.states.get(plugin)
        if state is None:
            raise LookupError(f"connector {name!r}: no plugin {plugin!r} is installed")
        if state.status == "available":
            raise LookupError(f"connector {name!r}: plugin {plugin!r} is not turned on in {CONFIG_NAME}. Add "
                              f"`plugins: {{{plugin}: {{}}}}` to use it")
        if state.status in ("disabled", "missing", "error") or plugin not in self.manifests:
            raise LookupError(f"connector {name!r}: plugin {plugin!r} is {state.status}"
                              + (f": {'; '.join(state.errors)}" if state.errors else ""))
        manifest = self.manifests[plugin]
        if conn not in manifest.connectors:
            raise LookupError(f"connector {name!r}: plugin {plugin!r} has no connector {conn!r} (it has: "
                              f"{', '.join(sorted(manifest.connectors)) or 'none'})")
        return manifest.connectors[conn]


# Discovery: entry points only, no import.


def discover() -> tuple[dict[str, Found], list[str]]:
    """The installed plugins (entry point group bookbot.plugins) and the plugins of bookbot, by name. A name in two
    distributions is in neither: the problem says which ones. Never raises."""
    from bookbot import __version__

    found = {name: Found(name, value, "bookbot-ledger", __version__, builtin=True) for name, value in BUILTIN.items()}
    problems: list[str] = []
    try:
        eps = list(metadata.entry_points(group=GROUP))
    except Exception as e:  # noqa: BLE001  Broken metadata of some other package must not stop bookbot.
        return found, [f"cannot read the entry points of {GROUP}: {_err(e)}"]
    by_name: dict[str, dict[str, Found]] = {}
    for ep in eps:
        try:
            dist, version = (ep.dist.metadata["Name"], ep.dist.version) if ep.dist else ("?", "")
        except Exception as e:  # noqa: BLE001
            problems.append(f"cannot read the package of the plugin {ep.name!r}: {_err(e)}")
            continue
        by_name.setdefault(ep.name, {}).setdefault(dist, Found(ep.name, ep.value, dist, version, ep))
    for name, dists in sorted(by_name.items()):
        if name in RESERVED:
            problems.append(f"{', '.join(sorted(dists))} has a plugin named {name!r}, a name that bookbot keeps for "
                            "itself: it is not loaded")
        elif len(dists) > 1:
            problems.append(f"plugin {name!r} is in more than one package ({', '.join(sorted(dists))}): none of them "
                            "loads. Uninstall one.")
        else:
            found[name] = next(iter(dists.values()))
    return found, problems


# Small checks.


def _builtin_connectors(name: str) -> dict[str, str]:
    """The connectors of a plugin of bookbot: its manifest is bookbot's own, so the import is cheap and safe."""
    return _ref(BUILTIN[name]).connectors


def builtin_connectors() -> dict[str, str]:
    """Bare connector name -> "module:Class", for the plugins of bookbot."""
    return {c: t for b in sorted(BUILTIN) for c, t in _builtin_connectors(b).items()}


def api_compatible(wanted: tuple[int, ...], have: tuple[int, int] = API_VERSION) -> bool:
    return len(wanted) == 2 and wanted[0] == have[0] and wanted[1] <= have[1]


def version_ok(version: str, spec: str) -> bool:
    """True when version is in the range spec (PEP 440, for example ">=0.3,<0.4"). ValueError for a bad range."""
    try:
        return SpecifierSet(spec).contains(Version(version), prereleases=True)
    except InvalidSpecifier:
        raise ValueError(f"{spec!r} is not a version range (for example \">=0.3,<0.4\")") from None
    except InvalidVersion:
        return False


def _ref(target: str) -> Any:
    module, _, attr = target.partition(":")
    obj = importlib.import_module(module)
    for part in attr.split(".") if attr else ():
        obj = getattr(obj, part)
    return obj


def _err(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"


def strict(environ=None) -> bool:
    return (os.environ if environ is None else environ).get(STRICT_ENV) == "1"


# Import with staging, so that each operation is checked on its own.

_MODULE_OPS: dict[str, list[ops.Op]] = {}  # Module -> the operations that its import registered. A module imports once.
_SEEN: list[ops.Op] = []  # Every operation that a staged import registered.


@contextmanager
def _staged() -> Iterator[list[ops.Op]]:
    """While it runs, op() adds each operation to the list it gives, not to the global registry."""
    got: list[ops.Op] = []
    token = ops.STAGING.set(got)
    try:
        yield got
    finally:
        ops.STAGING.reset(token)
        _SEEN.extend(got)


def _of(spec: ops.Op, module: str) -> bool:
    name = getattr(spec.fn, "__module__", "") or ""
    return name == module or name.startswith(module + ".")


def _collect(module: str) -> tuple[list[ops.Op], list[str]]:
    """The operations that a module registers (its submodules too), and the warnings of its import (for example a
    DeprecationWarning). An import error raises. Call it inside _staged()."""
    if module in _MODULE_OPS:
        return list(_MODULE_OPS[module]), []
    caught: list = []
    if module not in sys.modules:
        with _staged() as got, warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            importlib.import_module(module)
        mine = got
    else:  # Imported before: by another module of the plugin (its config model), by a test, or outside bookbot.
        mine = [s for s in [*_SEEN, *(ops.STAGING.get() or [])] if _of(s, module)]
        mine += [s for s in ops._REGISTRY.values()
                 if s.plugin == "core" and _of(s, module) and s.name not in {m.name for m in mine}]
    _MODULE_OPS[module] = mine
    return list(mine), [f"{module}: {w.category.__name__}: {w.message}" for w in caught]


def _owner(spec: ops.Op) -> str:
    return f"{spec.plugin} ({getattr(spec.fn, '__module__', '?')})"


def _merge(registry: dict[str, ops.Op], spec: ops.Op, state: PluginState) -> bool:
    module = getattr(spec.fn, "__module__", "?")
    other = registry.get(spec.name)
    if other is not None:
        state.errors.append(f"operation {spec.name!r} of {module} is not loaded: {_owner(other)} already has an "
                            "operation of that name. Rename it.")
        return False
    other = next((o for o in registry.values() if o.tool_name == spec.tool_name), None)
    if other is not None:
        state.errors.append(f"operation {spec.name!r} of {module} is not loaded: it has the MCP tool name "
                            f"{spec.tool_name!r}, and so has {other.name!r} of {_owner(other)}. Rename one of them.")
        return False
    registry[spec.name] = spec
    state.ops.append(spec.name)
    return True


def _finish(state: PluginState) -> None:
    state.status = ("partial" if state.ops else "error") if state.errors else "ok"


def _guard(state: PluginState, what: str, fn, *args):
    """Run one load step. An error (SystemExit too, never KeyboardInterrupt) goes to the state, and gives None."""
    try:
        return fn(*args)
    except KeyboardInterrupt:
        raise
    except BaseException as e:  # noqa: BLE001  A plugin must never stop bookbot.
        state.errors.append(f"{what}: {_err(e)}")
        return None


# The repo: books.yaml `operations`.


def _load_repo(folder: Path, modules: list[str], registry: dict[str, ops.Op], repo_errors: dict[str, str]) -> PluginState:
    state = PluginState(name="repo", dist=f"({CONFIG_NAME} operations)", enabled=True, surfaces=sorted(ALL),
                        modules=list(modules))
    if str(folder) not in sys.path:
        # The repo modules are not installed: they are files of the repo. The root goes last, so a file of the repo
        # named like a module of the standard library or of an installed package (csv.py) cannot replace it.
        sys.path.append(str(folder))
    with _staged():
        for module in modules:
            try:
                staged, notes = _collect(module)
            except KeyboardInterrupt:
                raise
            except BaseException as e:  # noqa: BLE001  SystemExit at import too: a repo module must not stop the rest.
                repo_errors[module] = _err(e)
                state.errors.append(f"the operations module {module!r} ({CONFIG_NAME} `operations`) did not load: "
                                    f"{_err(e)}. The other operations work. Fix the module, or take it out of "
                                    f"{CONFIG_NAME}.")
                continue
            state.warnings += notes
            for spec in staged:
                if _merge(registry, dataclasses.replace(spec, plugin="repo"), state):
                    space = spec.name.split(".", 1)[0]
                    if space in RESERVED:
                        state.warnings.append(
                            f"operation {spec.name!r} is in the namespace {space!r}, which bookbot keeps for its own "
                            "operations: a later bookbot may add an operation of that name, and then this one stops "
                            "loading. Rename it (for example to <your package>." + spec.name.split(".", 1)[-1] + ").")
    _finish(state)
    return state


# A plugin.


def _load_plugin(found: Found, entry: PluginEntry, registry: dict[str, ops.Op], state: PluginState,
                 settings: dict[str, BaseModel], manifests: dict[str, Plugin]) -> None:
    with _staged():  # All of it: the config model may import an operations module (that lesson is in the tests).
        _load_plugin_staged(found, entry, registry, state, settings, manifests)
    _finish(state)


def _load_plugin_staged(found: Found, entry: PluginEntry, registry: dict[str, ops.Op], state: PluginState,
                        settings: dict[str, BaseModel], manifests: dict[str, Plugin]) -> None:
    name = found.name
    if not found.builtin and (not NAME.match(name) or name in RESERVED):
        state.errors.append(f"the name {name!r} is not allowed (lower case, digits, '-'; not one of bookbot: "
                            f"{', '.join(sorted(RESERVED))})")
        return
    if entry.version and not found.builtin:
        try:
            if not version_ok(found.version, entry.version):
                state.errors.append(f"{found.dist} {found.version} is installed; {CONFIG_NAME} wants {entry.version}")
                return
        except ValueError as e:
            state.errors.append(f"{CONFIG_NAME} plugins.{name}.version: {e}")
            return
    manifest = _guard(state, f"cannot load the manifest {found.value}", found.ep.load if found.ep else _ref,
                      *(() if found.ep else (found.value,)))
    if manifest is None:
        return
    if not isinstance(manifest, Plugin):
        state.errors.append(f"{found.value} is not a bookbot.api.Plugin")
        return
    if manifest.name != name:
        state.errors.append(f"the entry point is {name!r} but the manifest says {manifest.name!r}")
        return
    state.summary, state.api = manifest.summary, ".".join(map(str, manifest.api))
    state.capabilities = dataclasses.asdict(manifest.capabilities)
    if not api_compatible(tuple(manifest.api)):
        update = "bookbot" if tuple(manifest.api) > API_VERSION else found.dist
        state.errors.append(f"it needs the bookbot API {state.api}; this bookbot has {API_VERSION[0]}.{API_VERSION[1]}. "
                            f"Update {update}.")
        return
    if manifest.config:
        model = _guard(state, f"cannot load the config model {manifest.config}", _ref, manifest.config)
        if model is None:
            return
        try:
            settings[name] = model.model_validate(entry.config)
        except ValidationError as e:
            state.errors.append(f"{CONFIG_NAME} plugins.{name}.config: " + "; ".join(
                f"{'.'.join(map(str, x['loc'])) or 'config'}: {x['msg']}" for x in e.errors()))
            return
    elif entry.config:
        state.errors.append(f"{CONFIG_NAME} plugins.{name}.config: this plugin takes no config")
        return
    wanted = entry.surfaces if entry.surfaces is not None else (manifest.surfaces if found.builtin else ("cli",))
    grant = frozenset(wanted) & frozenset(manifest.surfaces)
    state.surfaces = sorted(grant)
    state.modules = list(manifest.ops)
    state.connectors = sorted(c if found.builtin else f"{name}.{c}" for c in manifest.connectors)
    manifests[name] = manifest
    for module in manifest.ops:
        got = _guard(state, module, _collect, module)
        if got is None:
            continue
        staged, notes = got
        state.warnings += notes
        for spec in staged:
            if not spec.name.startswith(name + "."):
                state.errors.append(f"operation {spec.name!r} is not loaded: an operation of this plugin is named "
                                    f"{name}.<something>")
                continue
            if spec.writes and not manifest.capabilities.writes:
                state.errors.append(f"operation {spec.name!r} writes, but the manifest does not say "
                                    "capabilities.writes: it is not loaded")
                continue
            surfaces = spec.surfaces & grant
            if not surfaces:
                state.warnings.append(f"{spec.name}: no surface is granted ({CONFIG_NAME} plugins.{name}.surfaces)")
                continue
            _merge(registry, dataclasses.replace(spec, surfaces=surfaces, plugin=name,
                                                 ui=spec.ui if "ui" in surfaces else ""), state)


# The catalog.


def core_modules() -> tuple[str, ...]:
    from bookbot.catalog import BUILTIN as CORE

    return CORE


def load_catalog(root: Path | str | None = None) -> Catalog:
    """Core, the plugins of bookbot, the repo modules, then the plugins that books.yaml turns on. Never raises for a
    plugin problem. A problem of books.yaml itself (bad YAML, a root of another user) still raises."""
    core = core_modules()
    for module in core:
        importlib.import_module(module)
    registry = {n: s for n, s in ops._REGISTRY.items() if s.plugin == "core" and getattr(s.fn, "__module__", "") in core}
    found, problems = discover()
    try:
        folder = find_root(Path(root) if root else None)
    except FileNotFoundError:
        folder = None
    books = load_books(folder) if folder is not None else None
    entries = dict(books.plugins) if books else {}
    states: dict[str, PluginState] = {}
    settings: dict[str, BaseModel] = {}
    manifests: dict[str, Plugin] = {}
    repo_errors: dict[str, str] = {}

    def load(name: str, entry: PluginEntry) -> None:
        f = found.get(name)
        state = states[name] = PluginState(name=name, enabled=entry.enabled, builtin=bool(f and f.builtin))
        if f is not None:
            state.dist, state.version = f.dist, f.version
        if not entry.enabled:
            state.status = "disabled"
        elif f is None:
            state.status = "missing"
            hint = (f" `{name}` is how YAML reads a boolean: quote the name in {CONFIG_NAME}."
                    if name in ("true", "false") else "")
            state.errors.append(f"{CONFIG_NAME} turns on {name!r}, but no installed package has it (entry point group "
                                f"{GROUP}).{hint}")
        else:
            _load_plugin(f, entry, registry, state, settings, manifests)

    for name in sorted(BUILTIN):
        entry = entries.pop(name, None)
        if entry is not None or name not in BUILTIN_OFF:  # One of BUILTIN_OFF that is not listed stays available.
            load(name, entry or PluginEntry())
    if books is not None and folder is not None and books.operations:  # books is not None: folder is not None.
        states["repo"] = _load_repo(folder, books.operations, registry, repo_errors)
    if "repo" in entries:
        entries.pop("repo")
        problems.append(f"{CONFIG_NAME} plugins: `repo` is the name of the modules of `operations`; it takes no entry")
    for name in sorted(entries):
        load(name, entries[name])
    for name, f in found.items():
        states.setdefault(name, PluginState(name=name, dist=f.dist, version=f.version, builtin=f.builtin))
    return Catalog(folder, registry, dict(sorted(states.items())), problems, settings, manifests, repo_errors)


_CACHE: dict[str, Catalog] = {}


def current(root: Path | str | None = None, reload: bool = False) -> Catalog:
    """The catalog of the repo at root (default: the repo of the current folder), loaded once per process.
    reload=True loads it again (Fava does on each load of a book; a module is still imported only once)."""
    try:
        key = str(find_root(Path(root) if root else None))
    except FileNotFoundError:
        key = ""
    if reload or key not in _CACHE:
        _CACHE[key] = load_catalog(key or None)
    return _CACHE[key]


def settings(name: str, root: Path | str | None = None) -> BaseModel:
    """The checked config of a plugin (books.yaml plugins.<name>.config), for the code of that plugin."""
    try:
        return current(root).settings[name]
    except KeyError:
        raise KeyError(f"plugin {name!r} has no loaded config in this repo (is it on in {CONFIG_NAME}, and does its "
                       "manifest name a config model?)") from None


# Side effects at import, measured in a child process with an audit hook (plugins.doctor --deep).

_PROBE = r"""
import json, os, sys
sys.dont_write_bytecode = True
sys.path[:0] = json.loads(sys.argv[2])
events = []
WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
def hook(event, args):
    if event == "open":
        path, mode, flags = (list(args) + [None, None, 0])[:3]
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (mode is None and (flags or 0) & WRITE):
            events.append(["write", str(path)])
    elif event in ("socket.connect", "socket.getaddrinfo"):
        events.append(["network", str(args[1] if event == "socket.connect" else args[0])])
    elif event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn"):
        events.append(["process", str(args[1] if event == "subprocess.Popen" else args[0])[:120]])
    elif event in ("os.remove", "os.rename", "os.mkdir", "shutil.rmtree"):
        events.append(["filesystem", f"{event} {args[0]}"])
sys.addaudithook(hook)
import importlib
error = ""
try:
    importlib.import_module(sys.argv[1])
except BaseException as e:
    error = f"{type(e).__name__}: {e}"
print(json.dumps({"events": events, "error": error}))
"""


def import_effects(module: str, paths: list[str] | None = None, timeout: int = 60) -> dict:
    """Import a module in a new process and list what the import did: files written, network, programs. A manifest
    or an operation module should do none of it. {"events": [[kind, what], ...], "error": ""}"""
    done = subprocess.run([sys.executable, "-c", _PROBE, module, json.dumps(paths or [])], capture_output=True,
                          text=True, timeout=timeout, check=False, encoding="utf-8", errors="replace",
                          **platform.headless_kwargs())
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"events": [], "error": (done.stderr.strip().splitlines() or ["no output"])[-1]}
