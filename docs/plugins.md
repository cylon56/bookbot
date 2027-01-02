# Plugins

A plugin is a Python package that adds operations (and connectors) to bookbot. It is installed like any package, and
it does nothing until the `books.yaml` of a repo turns it on. This page is for the owner of a repo (turn a plugin on,
see what is wrong) and for the author of a plugin (write, test and publish one).

When to write what:

- A command that fetches or converts files, run by the pipeline: a `run:` step in `sources.yaml`. No plugin needed.
- An operation for this one repo: a module in `books.yaml operations:` (the plugin `repo`, below).
- An operation or a connector that more than one repo can use: a plugin package.

## Turn a plugin on

Install the package in the environment of bookbot (for example `uv add bookbot-hello`), then list it in `books.yaml`:

```yaml
plugins:
  hello:
    version: ">=0.1,<0.2"          # optional: the versions of the package that this repo accepts
    surfaces: [cli, api, ui]       # optional: default [cli] (a plugin of bookbot: its manifest's surfaces)
    config:                        # optional: checked by the plugin's own model
      greeting: Good morning
  email-facts:
    enabled: false                 # listed, but never imported
```

The rules:

- A plugin that is installed but not listed is never imported. `bookbot plugins.list` shows it as `available`.
- The default grant of a plugin of another package is `[cli]`: the command line only. Installing a package (also
  as a dependency of another one, or in a tool environment that more than one repo uses) never adds an MCP tool or a
  Fava button. Add `mcp` to give an agent its operations as tools; add `api` and `ui` for the Fava page. The plugins
  of bookbot are different: they have the surfaces of their manifests (see below).
- An operation runs on a surface when the operation, the plugin's manifest and this grant all allow it.
- `config` is checked by the plugin's model when it loads. An error marks that plugin only, with the path:
  `plugins.hello.config: greetng: Extra inputs are not permitted`. The rest of `books.yaml` still works.
- Quote a plugin name that YAML reads as a boolean (`on`, `off`, `yes`, `no`, `true`, `false`): `'off': {}`.
  `plugins.doctor` warns about it.

bookbot ships six built-in plugins, one for each connector (see `docs/connectors.md`):

| Plugin | Default | Operations |
|---|---|---|
| `simplefin` | on | `simplefin.accounts`, `.status`, `.remap`, `.replay` (all surfaces); `.claim`, `.fetch_accounts` (command line only) |
| `csv` | on | none: a connector only |
| `ofx` | on | none: a connector only |
| `qif` | on | none: a connector only |
| `evm` | off until listed | none: a connector only |
| `prices` | off until listed | none: a connector only (it sends currency names to a public price service) |

A plugin of bookbot that is on needs no line in `books.yaml`, and it has all the surfaces of its manifest.
`plugins: {simplefin: {enabled: false}}` turns one off, and `surfaces:` narrows it (for example
`surfaces: [cli]` keeps the SimpleFIN tools away from agents). `evm` is experimental: it sends wallet addresses to an
explorer, and its options may change, so a repo turns it on by name with `plugins: {evm: {}}`. The names of these
plugins are kept: another package cannot use them.

## See what is wrong

- The command line prints one line per plugin that did not load, on stderr: `bookbot: plugin bad: error: ...`.
  stdout stays one JSON line, and the other operations work.
- `BOOKBOT_PLUGINS_STRICT=1` makes that an error: exit 2 on the command line, and `bookbot mcp serve` does not
  start. Set it in CI and in the pre-commit hook.
- `bookbot check.all` has a `plugins` row (when the repo has plugins or `operations:`). It fails when a plugin did not
  load or lost an operation.
- `bookbot plugins.list`: each plugin, its package and version, its state (`available`, `ok`, `partial`, `error`,
  `disabled`, `missing`), its operations, the surfaces granted, its capabilities and errors.
- `bookbot plugins.doctor`: every load error and refused operation, warnings (a repo operation in a namespace of
  bookbot, a YAML boolean name, deprecations at import), the plugin's own check, and the connectors that still come
  from the older `bookbot.connectors` group. `--deep` imports each module in a new process and reports what the
  import does (files written, network, programs). An import should do none of it. Not an MCP tool.
- The Fava page shows a note per failed plugin; its `operations` endpoint has `plugins` and `problems`.
- The MCP tool `whoami` lists the state of each plugin. A tool of a plugin has `bookbot/plugin: "<name>@<version>"`
  in its `_meta`.

## Write a plugin

`examples/bookbot-hello` in the bookbot repo is a complete plugin. Copy it to start. Its files:

```
bookbot-hello/
  pyproject.toml
  src/bookbot_hello/
    __init__.py
    plugin.py       # the manifest: cheap to import
    config.py       # the model of books.yaml plugins.hello.config
    ops.py          # the operations, hello.<op>
    doctor.py       # optional: problems for plugins.doctor
  tests/test_hello.py
```

### pyproject.toml

One entry point in the group `bookbot.plugins`: the plugin name, then the manifest.

```toml
[project]
name = "bookbot-hello"
version = "0.1.0"
requires-python = ">=3.11.5"
dependencies = ["bookbot-ledger>=0.5,<0.9"]   # The pip range. bookbot also checks the API version of the manifest.
keywords = ["bookbot-plugin", "beancount"]

[project.entry-points."bookbot.plugins"]
hello = "bookbot_hello.plugin:PLUGIN"
```

Name the package `bookbot-<name>` and the import package `bookbot_<name>`. A plugin name is lower case letters,
digits and `-`. It cannot be a name that bookbot keeps for itself: `accounts api audit books bookbot cash changes
check connectors core dashboards entries export fava help history inbox init mapping mcp periods pipeline plan plugins
report repo review rules schedule snapshot sources task tx view`, and the plugins of bookbot:
`csv evm ofx prices qif simplefin`.

### The manifest

```python
from bookbot.api import Capabilities, Plugin

PLUGIN = Plugin(
    name="hello",                              # the books.yaml key and the namespace: hello.<op>
    api=(1, 0),                                # the bookbot.api version it was built for
    summary="A greeting and a notes file: an example plugin.",
    config="bookbot_hello.config:Settings",    # checks books.yaml plugins.hello.config
    ops=("bookbot_hello.ops",),                # modules that register operations
    capabilities=Capabilities(writes=True),    # hello.note writes a file of the repo
    doctor="bookbot_hello.doctor:check",       # optional
)
```

bookbot imports the manifest only when `books.yaml` turns the plugin on, so the module must be cheap: strings and
this one call, no IO, no heavy imports. Every reference is a string that bookbot imports later.

| Field | What it is |
|---|---|
| `name` | The plugin name. The entry point name must be the same. |
| `api` | `(major, minor)` of `bookbot.api`. It loads when the major numbers are the same and its minor number is not higher than bookbot's. |
| `summary` | One line for `plugins.list`. |
| `config` | `"module:Model"`: a pydantic model, `extra="forbid"`. Empty: the plugin takes no config. |
| `ops` | Modules that register operations with `bookbot.api.op`. Every operation is named `<name>.<something>`. |
| `connectors` | `{name: "module:Class"}`. A step uses it as `connector: <plugin>.<name>` (below). |
| `surfaces` | The most surfaces that its operations may use. Default: all four. A plugin that must never be an MCP tool says `frozenset({"cli", "api", "ui"})`. |
| `capabilities` | What it does: `writes`, `network` (hosts), `secrets`, `subprocess`. A disclosure for the owner. bookbot checks `writes`: an operation that writes is refused without it. |
| `doctor` | `"module:function"`, called as `check(root, settings)`. It returns a list of problems (text). |

### Config

```python
from pydantic import BaseModel, ConfigDict

from bookbot.api import SecretRef

class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    greeting: str = "Hello"
    notes_file: str = "notes/hello.txt"
    # api_key: SecretRef                # only keychain:NAME or env:NAME, never a pasted secret
```

An operation reads it with `plugin_settings("hello", root)`.

### Operations

```python
from pathlib import Path

from pydantic import BaseModel, Field

from bookbot.api import OpError, find_root, ledger_lock, load_books, op, plugin_settings, replace_file

class GreetIn(BaseModel):
    root: str | None = Field(None, description="the repo root")

class GreetOut(BaseModel):
    ok: bool
    text: str
    books: list[str]

@op("hello.greet", GreetIn, GreetOut, ui="Say hello")
def greet(inp: GreetIn) -> GreetOut:
    """Say hello, with the books of this repo."""
    books = load_books(inp.root)
    settings = plugin_settings("hello", books.root)
    return GreetOut(ok=True, text=f"{settings.greeting}, {len(books.books)} book(s)", books=sorted(books.books))

class NoteIn(BaseModel):
    text: str = Field(description="the line to add")
    dry_run: bool = Field(True, description="show the new file and write nothing")
    root: str | None = Field(None, description="the repo root")

class NoteOut(BaseModel):
    ok: bool
    dry_run: bool
    file: str
    lines: int

@op("hello.note", NoteIn, NoteOut, writes=True, confirm="NOTE")
def note(inp: NoteIn) -> NoteOut:
    """Add a line to the notes file of the repo."""
    root = find_root(Path(inp.root) if inp.root else None)
    settings = plugin_settings("hello", root)
    if "\n" in inp.text or not inp.text.strip():
        raise OpError("text is one line, not empty")
    path = root / settings.notes_file
    new = (path.read_text() if path.is_file() else "") + inp.text.strip() + "\n"
    if not inp.dry_run:
        with ledger_lock(root, purpose="hello.note"):
            path.parent.mkdir(parents=True, exist_ok=True)
            replace_file(path, new)
    return NoteOut(ok=True, dry_run=inp.dry_run, file=settings.notes_file, lines=len(new.splitlines()))
```

The rules of an operation are the same as for bookbot's own:

- The first line of the docstring is the help text and the tool description.
- An operation that writes has `dry_run: bool = True`. A real write needs `--no-dry-run` on the command line (no
  word: the command line is the surface of the person), the word (`confirm=`) in the request on the api and ui
  surfaces, and on MCP the person typing the word: the question shows the arguments of the write, and the tool has
  `anthropic/requiresUserInteraction` in its `_meta`.
- A `root` field is fixed by the MCP server and by Fava (the repo they serve): a caller cannot point the operation at
  another folder. A `trigger` field is fixed too.
- `surfaces=("cli", "api")` limits where it may run; `cli_only=True` is short for `surfaces=("cli",)` (for example
  an operation that reads a secret from the terminal or makes a request that costs). A `cli_only` operation is never
  an MCP tool and never a Fava button, whatever `books.yaml` grants. `ui=` gives it a button.
- Two operations never share an MCP tool name (`hello.a_b` and `hello_a.b` are both `hello_a_b`): the second one is
  refused.

### Connectors

A plugin can carry a connector (see `docs/connectors.md` for the protocol):

```python
PLUGIN = Plugin(name="invoicing", api=(1, 0), connectors={"stripe": "bookbot_invoicing.stripe:Stripe"},
                capabilities=Capabilities(network=("api.stripe.com",), secrets=True))
```

A step uses it as `connector: invoicing.stripe`, and only while `books.yaml` turns `invoicing` on. bookbot looks a
connector name up in this order: a bare name of a plugin of bookbot that is on (`simplefin`, `csv`, `ofx`, `qif`,
and `evm` or `prices` when listed); `<plugin>.<name>` of a plugin that is on; a bare name in the older entry point
group
`bookbot.connectors` (it still works, and `plugins.doctor` says to publish a manifest); a path
`package.module:Class` (a connector of the repo: `sources.yaml` must belong to you).
The connector types are in `bookbot.api` but are provisional: they may change in a minor version until bookbot 1.0.

### Test it

`bookbot.testing` has a kit. No pip install is needed: `install_source` puts the package, with its entry point, in a
temporary folder.

```python
from pathlib import Path

import pytest

from bookbot.testing import OpHarness, assert_import_clean, install_source, make_repo

PROJECT = Path(__file__).resolve().parents[1]

@pytest.fixture
def site(tmp_path, monkeypatch):
    folder = install_source(tmp_path / "site", PROJECT)
    monkeypatch.syspath_prepend(str(folder))
    return folder

def test_the_manifest_does_no_io_at_import(site):
    assert_import_clean("bookbot_hello.plugin", [str(site)])

def test_note(tmp_path, site):
    repo = make_repo(tmp_path / "repo", plugins={"hello": {"surfaces": ["cli", "mcp"]}})
    h = OpHarness(repo)
    assert h.states["hello"].status == "ok"
    assert h.call("hello.note", {"text": "x"}, surface="mcp")["dry_run"]
    h.call("hello.note", {"text": "x", "dry_run": False}, surface="mcp", person_types="NOTE")
    assert "hello_note" in h.mcp_tools()
```

- `make_repo(folder, books=, plugins=, operations=, settings=, files=)`: a small repo, git-initialised.
- `fake_dist(site, dist, version, entry_points, files)`: an installed package, written by hand.
- `install_source(site, project)`: the package of a project folder (its `pyproject.toml` and `src/`).
- `OpHarness(root)`: the catalog of the repo, `states`, `registry`, `call(name, data, surface=, confirm=,
  person_types=)` with the rules of each surface, `mcp_tools()`, `describe()`.
- `assert_import_clean(module)`: the import writes no file, uses no network, starts no program.

## The API: bookbot.api

Import only from `bookbot.api` (and, for code that runs bookbot itself, `bookbot.api.host`: see `host-kit.md`).
Every other module of bookbot is internal and can change in any version.

- `API_VERSION = (1, 0)`, apart from the version of the package: the first version, in bookbot 0.5. It covers
  `bookbot.api` and `bookbot.api.host` (`host-kit.md`). A new name: the minor number goes up, and a plugin built for
  1.0 still loads. A name that is removed or changes so that a caller breaks: the major number goes up, after the
  name was in `DEPRECATED` (a `DeprecationWarning` on use, which `plugins.doctor` shows) for at least one minor
  version of bookbot.
- The names load on first use, so `import bookbot.api` loads no Beancount, Fava or MCP.
- `PROVISIONAL` lists the names that may still change in a minor version (the connector types).
- A test in bookbot freezes every name, the parameters of each function and the fields of each model.

## Security

The allowlist controls exposure, not trust. An enabled plugin runs in the bookbot process with your rights: Python
cannot sandbox code in the same process, and installing a package is already trust.

| Risk | What bookbot does |
|---|---|
| A package (or a dependency of one) adds agent tools or Fava buttons | Nothing is imported until `books.yaml` lists it; the default grant of a plugin of another package is `[cli]` |
| A plugin hides a write | An operation that writes needs `capabilities.writes` and a dry run by default; the word is needed on every surface but the command line; on MCP it is a confirming tool that shows the arguments |
| A plugin takes the name of a core operation | Refused, that operation only. Core keeps reserved namespaces, so a new bookbot never takes a plugin's name |
| Secrets in `books.yaml` | `SecretRef` fields take `keychain:`/`env:` references only |
| `sources.yaml` names code to import | `connector: package.module:Class` needs a `sources.yaml` of the current user |
| Malicious package code | Not covered by the allowlist. Pin versions (`version:` and hash-pinned installs), read `capabilities`, run `plugins.doctor --deep` |
| A name like `bookbot-hello` that is not the real one | `plugins.list` shows the package name next to the plugin name |

## The repo plugin: books.yaml operations

The modules of `books.yaml operations:` are the plugin `repo`. Their operations keep their names and have all four
surfaces (you wrote that code). What changed in 0.5:

- A module that fails to import is a line on stderr and a `check.all` row, not a traceback for every command.
- An operation whose name bookbot already has (or whose MCP tool name another operation has) is refused alone, with
  a message that names both. The rest of the module loads, and bookbot's operation keeps its name.
- An operation in a namespace that bookbot keeps (`review.*`, `rules.*`, `check.*`, ...) loads, with a warning in
  `plugins.doctor`: a later bookbot may add an operation of that name, and then the repo one stops loading. Rename it
  to your own namespace (for example `mybooks.decide`).
- The repo root is searched after the standard library and the installed packages: a file `csv.py` in the repo no
  longer replaces the module `csv`.
- Import `op` and `OpError` from `bookbot.api` (the old `bookbot.ops` still works).

Order of loading: core, the plugins of bookbot, `repo`, then the other plugins by name. The first one with a name
keeps it.

## Not there yet

Planned for a later version: hooks (`pipeline.after_run`, `ledger.validate`, ...), check providers for `check.all`,
rule formats, an `OpContext` argument for operations, the JSON Schema of `books.yaml` with each plugin's config,
lazy loading by namespace on the command line, dashboards and Fava panels of a plugin, and a plugin template.
