"""plugins.list and plugins.doctor: which plugins are installed, which are on, and what is wrong. Importing this module
registers them. See bookbot.plugins."""

import sys

from pydantic import BaseModel, Field

from bookbot import plugins
from bookbot.config import CONFIG_NAME
from bookbot.ops import op

ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"


class ListIn(BaseModel):
    root: str | None = Field(None, description=ROOT_HELP)


class Row(BaseModel):
    name: str
    dist: str
    version: str
    enabled: bool
    builtin: bool = False  # True: bookbot ships it.
    status: str  # available, ok, partial, error, disabled, missing
    summary: str = ""
    api: str = ""
    ops: list[str] = Field(default_factory=list)
    surfaces: list[str] = Field(default_factory=list)  # The surfaces that books.yaml grants (and the manifest allows).
    connectors: list[str] = Field(default_factory=list)
    capabilities: dict = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)


class ListOut(BaseModel):
    ok: bool  # False: a plugin that books.yaml turns on did not load, or lost an operation.
    api_version: str
    plugins: list[Row]
    problems: list[str] = Field(default_factory=list)  # Discovery problems that are not of one plugin.


@op("plugins.list", ListIn, ListOut, ui="Plugins")
def plugins_list(inp: ListIn) -> ListOut:
    """List the plugins: installed, turned on in books.yaml, and their state, operations, surfaces and errors."""
    cat = plugins.current(inp.root)
    rows = [Row(name=s.name, dist=s.dist, version=s.version, enabled=s.enabled, builtin=s.builtin, status=s.status,
                summary=s.summary, api=s.api, ops=s.ops, surfaces=s.surfaces, connectors=s.connectors,
                capabilities=s.capabilities, errors=s.errors)
            for s in cat.states.values()]
    return ListOut(ok=cat.ok, api_version=".".join(map(str, plugins.API_VERSION)), plugins=rows, problems=cat.problems)


class DoctorIn(BaseModel):
    root: str | None = Field(None, description=ROOT_HELP)
    deep: bool = Field(False, description="also import each module in a new process and report what the import does "
                                          "(files, network, programs)")


class Problem(BaseModel):
    plugin: str  # The plugin, or "-" for a problem of no one plugin.
    level: str  # error, warning, info
    text: str


class DoctorOut(BaseModel):
    ok: bool  # False: at least one problem of level error.
    problems: list[Problem]


def _connector_notes(cat: plugins.Catalog) -> list[Problem]:
    from bookbot.connectors import alias_connectors

    out = []
    for name, (_, dist) in sorted(alias_connectors().items()):
        out.append(Problem(plugin="-", level="info", text=f"connector {name!r} of {dist} comes from the older entry "
                           "point group bookbot.connectors. It works; the package should publish a bookbot.plugins "
                           "manifest (docs/plugins.md)."))
    return out


def _doctor_hook(cat: plugins.Catalog, state: plugins.PluginState) -> list[Problem]:
    manifest = cat.manifests.get(state.name)
    if manifest is None or not manifest.doctor:
        return []
    try:
        found = plugins._ref(manifest.doctor)(cat.root, cat.settings.get(state.name))
    except Exception as e:  # noqa: BLE001  A plugin's own check must not stop the doctor.
        return [Problem(plugin=state.name, level="error", text=f"its doctor check failed: {type(e).__name__}: {e}")]
    return [Problem(plugin=state.name, level="warning", text=str(t)) for t in found or ()]


@op("plugins.doctor", DoctorIn, DoctorOut, surfaces=("cli", "api"))
def plugins_doctor(inp: DoctorIn) -> DoctorOut:
    """Check the plugins: load errors, refused operations, versions, config, names, and (deep) import side effects."""
    cat = plugins.current(inp.root)
    out = [Problem(plugin="-", level="error", text=t) for t in cat.problems]
    for s in cat.states.values():
        out += [Problem(plugin=s.name, level="error", text=t) for t in s.errors]
        out += [Problem(plugin=s.name, level="warning", text=t) for t in s.warnings]
        if s.name in ("true", "false") and s.enabled:
            out.append(Problem(plugin=s.name, level="warning", text=f"{CONFIG_NAME} plugins has the key {s.name!r}: "
                               "YAML reads on, off, yes, no, true and false as a boolean. Quote the plugin name "
                               "(for example 'off':), or rename the plugin."))
        elif s.name in plugins.YAML_BOOLEANS:
            out.append(Problem(plugin=s.name, level="warning", text=f"the plugin name {s.name!r} is a boolean in "
                               f"YAML: write it in quotes in {CONFIG_NAME} ('{s.name}':)."))
        if s.status == "available":
            out.append(Problem(plugin=s.name, level="info", text=f"installed ({s.dist} {s.version}) but not turned "
                               f"on: add `plugins: {{{s.name}: {{}}}}` to {CONFIG_NAME} to use it"))
        if s.status in ("ok", "partial") and s.name != "repo" and not s.ops and s.modules:
            out.append(Problem(plugin=s.name, level="info", text="no operation is loaded (see the surfaces that "
                               f"{CONFIG_NAME} grants: {', '.join(s.surfaces) or 'none'})"))
        if s.status in ("ok", "partial"):
            out += _doctor_hook(cat, s)
        if inp.deep and s.enabled and s.status in ("ok", "partial") and not s.builtin:
            paths = [p for p in sys.path if p]  # The same packages as this process (the repo root last).
            manifest = cat.manifests.get(s.name)
            modules = [*([manifest.config.partition(":")[0]] if manifest and manifest.config else []), *s.modules]
            for module in dict.fromkeys(modules):
                got = plugins.import_effects(module, paths)
                for kind, what in got["events"]:
                    out.append(Problem(plugin=s.name, level="warning",
                                       text=f"importing {module} does {kind}: {what}. An import must do no IO."))
                if got["error"]:
                    out.append(Problem(plugin=s.name, level="warning", text=f"importing {module} alone fails: "
                                       f"{got['error']}"))
    out += _connector_notes(cat)
    return DoctorOut(ok=not any(p.level == "error" for p in out), problems=out)
