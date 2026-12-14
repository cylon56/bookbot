"""The core of bookbot: the config model refuses unknown keys, and the snapshot compare names a changed closed year."""

import json

import pytest

from bookbot import snapshot
from bookbot.config import Book


def test_unknown_config_key_is_refused():
    with pytest.raises(ValueError):
        Book(id="x", main="m", ledger_dir="l", locks="k", surprise=1)


def test_compare_names_a_changed_closed_year_only():
    old = {"b": {"errors": 0, "closed_upto": 2025, "years": {
        "2025": {"count": 1, "core": "a", "full": "a"}, "2026": {"count": 1, "core": "a", "full": "a"}}}}
    new = json.loads(json.dumps(old))
    new["b"]["years"]["2026"]["core"] = "z"
    assert snapshot.compare(old, new) == []
    assert snapshot.compare(old, new, everything=True) == ["b 2026: changed (core)"]
    new["b"]["years"]["2025"]["count"] = 2
    assert snapshot.compare(old, new) == ["b 2025: changed (count)"]


def test_the_core_needs_no_extra():
    """bookbot[mcp] and bookbot[fava] are extras (pyproject.toml). Only their own modules may import them at the top."""
    import ast
    from pathlib import Path

    import bookbot
    extra = {"fava": ("fava", "flask"), "mcp": ("mcp",)}
    allowed = {"fava": ("fava/ops_ext.py",), "mcp": ("mcp/server.py",)}
    root = Path(bookbot.__file__).parent
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        tops = {n.names[0].name.split(".")[0] for n in tree.body if isinstance(n, ast.Import)}
        tops |= {(n.module or "").split(".")[0] for n in tree.body if isinstance(n, ast.ImportFrom) and not n.level}
        for name, modules in extra.items():
            if tops & set(modules):
                assert path.relative_to(root).as_posix() in allowed[name], f"{path} imports {name} at the top"
