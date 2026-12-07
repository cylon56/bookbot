"""Load every operation: the ones of bookbot, then the ones of the repo (books.yaml `operations`).

The CLI, the Fava extension and the MCP server all call load_operations(), so each surface has the same list.

A repo module that fails to import does not stop the others or the bookbot operations. Its error is in ERRORS (module
name -> message), and each surface shows it: the CLI on stderr, the MCP server on stderr, Fava on the Bookbot page.
"""

import importlib
import sys
from pathlib import Path

from bookbot.config import find_root, load_books

BUILTIN = ("bookbot.builtin", "bookbot.checks", "bookbot.periods.ops", "bookbot.pipeline.audit", "bookbot.pipeline.morning",
           "bookbot.pipeline.ops", "bookbot.report", "bookbot.tasks")

ERRORS: dict[str, str] = {}  # The repo modules of the last load_operations() that did not load, with the reason.


def problems() -> list[str]:
    """One line for each repo module of the last load that did not load."""
    return [f"the operations module {name!r} (books.yaml `operations`) did not load: {why}. The other operations "
            "work. Fix the module, or take it out of books.yaml."
            for name, why in ERRORS.items()]


def load_operations(root: Path | str | None = None) -> list[str]:
    """Import the operation modules. Return the names of the repo modules that were loaded. A repo with no
    books.yaml has the bookbot operations only. A repo module that fails to import is left out (see ERRORS)."""
    ERRORS.clear()
    for name in BUILTIN:
        importlib.import_module(name)
    try:
        folder = find_root(Path(root) if root else None)
    except FileNotFoundError:
        return []
    modules = load_books(folder).operations
    if modules and str(folder) not in sys.path:
        sys.path.insert(0, str(folder))  # The repo modules are not installed: they are files of the repo.
    loaded = []
    for name in modules:
        try:
            importlib.import_module(name)
        except (Exception, SystemExit) as e:  # noqa: BLE001  Any error of a repo module: it must not stop the rest.
            ERRORS[name] = f"{type(e).__name__}: {e}"
        else:
            loaded.append(name)
    return loaded
