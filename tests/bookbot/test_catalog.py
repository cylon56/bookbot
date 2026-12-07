"""The modules of books.yaml `operations`: a broken module does not stop the others, and a repo file does not replace
a module of the standard library."""

import json
import subprocess
import sys
import textwrap
import uuid
from pathlib import Path

from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"


def _name() -> str:
    return "bbt_" + uuid.uuid4().hex[:8]  # A new module name per test: sys.modules keeps imported modules.


GOOD = """
from pydantic import BaseModel
from bookbot.ops import op

class I(BaseModel):
    pass

class O(BaseModel):
    ok: bool = True

@op("{ns}.fine", I, O)
def fine(inp):
    "A repo operation that loads."
    return O()
"""


def make_repo(tmp_path: Path, modules: list[str], files: dict[str, str]) -> Path:
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    (repo / ".git").mkdir(exist_ok=True)  # The search for books.yaml stops here.
    with (repo / "books.yaml").open("a") as f:
        f.write(f"\noperations: [{', '.join(modules)}]\n")
    for rel, text in files.items():
        (repo / rel).write_text(textwrap.dedent(text))
    return repo


def bookbot(folder: Path, *args: str):
    done = subprocess.run([sys.executable, "-m", "bookbot", *args], cwd=folder, capture_output=True, text=True,
                          timeout=120, check=False)
    return done.returncode, done.stdout, done.stderr


def test_a_module_that_does_not_import_is_one_line_on_stderr(tmp_path):
    bad, good = _name(), _name()
    repo = make_repo(tmp_path, [bad, good], {f"{bad}.py": "import no_such_module_xyz\n",
                                             f"{good}.py": GOOD.format(ns=good)})
    for args in (["help"], ["books.list"], [f"{good}.fine"]):
        code, out, err = bookbot(repo, *args)
        assert "Traceback" not in err, err
        assert code == 0, (out, err)
        lines = [line for line in err.splitlines() if line.strip()]
        assert len(lines) == 1 and repr(bad) in lines[0] and "no_such_module_xyz" in lines[0], err
    _, out, _ = bookbot(repo, "help")
    assert "books.list" in out and f"{good}.fine" in out  # Core and the other module still work.
    code, out, _ = bookbot(repo, "books.list")
    assert json.loads(out)["ok"] is True


def test_load_operations_returns_the_modules_that_loaded(tmp_path):
    bad, good = _name(), _name()
    repo = make_repo(tmp_path, [bad, good], {f"{bad}.py": "raise SystemExit('stop')\n",
                                             f"{good}.py": GOOD.format(ns=good)})
    from bookbot import catalog

    assert catalog.load_operations(repo) == [good]
    assert list(catalog.ERRORS) == [bad] and "SystemExit: stop" in catalog.ERRORS[bad]
    assert bad in catalog.problems()[0]
