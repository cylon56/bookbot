"""Load every operation: the ones of bookbot, the plugins of bookbot (simplefin), the ones of the repo (books.yaml
`operations`), then the plugins that books.yaml turns on (books.yaml `plugins`). See bookbot.plugins.

The CLI, the Fava extension and the MCP server each use the catalog of their repo (bookbot.plugins.current(root)):
its `registry` holds the operations of that repo only. load_operations() is the older door: it loads the same catalog
and also puts its operations in the global registry (bookbot.ops), for code that calls ops.run() with no registry.

A repo module or a plugin that fails to load does not stop the others or the bookbot operations. Each surface shows
why (problems()): the CLI on stderr, the MCP server on stderr, Fava on the Bookbot page, check.all in a `plugins` row.
"""

from pathlib import Path

BUILTIN = ("bookbot.builtin", "bookbot.checks", "bookbot.connectors.inbox", "bookbot.connectors.mappings",
           "bookbot.connectors.peek", "bookbot.dashboards.custom", "bookbot.edit.history", "bookbot.edit.ops",
           "bookbot.export",
           "bookbot.periods.ops", "bookbot.pipeline.audit", "bookbot.pipeline.add_source",
           "bookbot.pipeline.morning", "bookbot.pipeline.ops",
           "bookbot.pluginops", "bookbot.report", "bookbot.tasks")

ERRORS: dict[str, str] = {}  # The repo modules of the last load_operations() that did not load, with the reason.
_LAST: list[str] = []  # The lines of the last load_operations().
_COPIED: set[str] = set()  # The names that load_operations() put in the global registry.


def problems() -> list[str]:
    """One line for each repo module or plugin of the last load that did not load, or that lost an operation."""
    return list(_LAST)


def load_operations(root: Path | str | None = None) -> list[str]:
    """Load the catalog of the repo (a repo with no books.yaml has the bookbot operations only), and put its
    operations in the global registry. Return the names of the repo modules that loaded."""
    from bookbot import ops, plugins

    cat = plugins.current(root, reload=True)
    for name in _COPIED - set(cat.registry):
        if ops._REGISTRY.get(name) is not None and ops._REGISTRY[name].plugin != "core":
            del ops._REGISTRY[name]
    _COPIED.clear()
    for name, spec in cat.registry.items():
        if spec.plugin != "core":
            ops._REGISTRY[name] = spec
            _COPIED.add(name)
    ERRORS.clear()
    ERRORS.update(cat.repo_errors)
    _LAST[:] = cat.lines()
    repo = cat.states.get("repo")
    return [m for m in (repo.modules if repo else []) if m not in cat.repo_errors]
