"""Load every operation: the ones of bookbot, then the ones of the repo (books.yaml `operations`).

The CLI, the Fava extension and the MCP server all call load_operations(), so each surface has the same list.
"""

import importlib
import sys
from pathlib import Path

from bookbot.config import find_root, load_books

BUILTIN = ("bookbot.builtin", "bookbot.checks", "bookbot.periods.ops", "bookbot.pipeline.audit", "bookbot.pipeline.morning",
           "bookbot.pipeline.ops", "bookbot.report", "bookbot.tasks")


def load_operations(root: Path | str | None = None) -> list[str]:
    """Import the operation modules. Return the names of the repo modules that were loaded. A repo with no
    books.yaml has the bookbot operations only."""
    for name in BUILTIN:
        importlib.import_module(name)
    try:
        folder = find_root(Path(root) if root else None)
    except FileNotFoundError:
        return []
    modules = load_books(folder).operations
    if modules and str(folder) not in sys.path:
        sys.path.insert(0, str(folder))  # The repo modules are not installed: they are files of the repo.
    for name in modules:
        importlib.import_module(name)
    return list(modules)
