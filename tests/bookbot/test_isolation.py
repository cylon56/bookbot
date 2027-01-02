"""The boundary of bookbot: the package and its tests stand alone.

- The code of bookbot imports only itself, the standard library and the packages that its pyproject.toml names.
- The tests in this folder import only that, pytest, and a fixture. They import no code of a repo that uses bookbot.
"""

import ast
import sys
from pathlib import Path

import bookbot

PACKAGE = Path(bookbot.__file__).resolve().parent
TESTS = Path(__file__).resolve().parent
# The import names of the dependencies (core: beancount, packaging, pydantic, pyyaml; extras: mcp, fava and flask
# which fava brings, cloud: pyjwt/cryptography; HTTP MCP runtime: uvicorn which mcp brings; optional S3 store: boto3).
DEPENDENCIES = {
    "beancount", "packaging", "pydantic", "yaml",
    "mcp", "fava", "flask",
    "jwt", "cryptography", "uvicorn", "boto3",
}
ALLOWED = {"bookbot"} | DEPENDENCIES | set(sys.stdlib_module_names)
# beanquery (which fava brings) is the independent oracle of test_golden_corpus.py: the tests may import it, the code
# of bookbot may not (it is no dependency of bookbot).
ALLOWED_IN_TESTS = ALLOWED | {"pytest", "beanquery"}


def _imports(path: Path) -> list[str]:
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.append(node.module or "")
    return names


def _foreign(folder: Path, allowed: set[str]) -> list[str]:
    return [f"{path.relative_to(folder)}: {n}" for path in sorted(folder.rglob("*.py")) for n in _imports(path)
            if n.split(".")[0] not in allowed]


def test_bookbot_imports_nothing_outside_itself_and_its_dependencies():
    """bookbot must stay generic: it may not import the code of a repo that uses it."""
    assert not _foreign(PACKAGE, ALLOWED)


def test_the_tests_of_bookbot_import_no_code_of_a_repo():
    """A test that reads the repo that uses bookbot does not belong in this folder."""
    assert not _foreign(TESTS, ALLOWED_IN_TESTS)
