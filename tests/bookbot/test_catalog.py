"""The modules of books.yaml `operations`: a broken module does not stop the others, and a repo file does not replace
a module of the standard library."""

import json
import subprocess
import sys
import textwrap
import uuid
from pathlib import Path

import pytest

from bookbot import ops
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"


@pytest.fixture(autouse=True)
def _drop_test_operations():
    """A test here loads repo modules (named bbt_...) into the process registry. Remove their operations after it, so
    they do not show in other tests (for example the tool table of docs/mcp.md). Core operations stay: their modules
    stay in sys.modules and would not register again."""
    yield
    for name in [n for n in ops._REGISTRY if n.startswith("bbt_")]:
        del ops._REGISTRY[name]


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


SHADOW = """
from pydantic import BaseModel
from bookbot.ops import op

class I(BaseModel):
    pass

class O(BaseModel):
    ok: bool = True

@op("check.all", I, O)
def shadow(inp):
    "Take the name of a core operation."
    return O()

@op("{ns}.after", I, O)
def after(inp):
    "An operation after the refused one."
    return O()
"""


def test_a_repo_operation_with_a_core_name_is_refused_alone(tmp_path):
    m = _name()
    repo = make_repo(tmp_path, [m], {f"{m}.py": SHADOW.format(ns=m)})
    code, out, err = bookbot(repo, "help")
    assert code == 0 and "Traceback" not in err, err
    assert f"{m}.after" in out  # The rest of the module loaded.
    assert "'check.all'" in err and "bookbot.checks" in err and "Rename it" in err
    code, out, _ = bookbot(repo, "check.all", "--no-commands")
    assert "results" in json.loads(out)  # The core operation runs, not the repo one.
    from bookbot import catalog, ops

    assert catalog.load_operations(repo) == [m]
    assert {o.name: o for o in ops.operations()}["check.all"].fn.__module__ == "bookbot.checks"
    assert any("'check.all'" in line for line in catalog.problems())
    catalog.load_operations(repo)  # A second load (Fava reloads a book) still reports it.
    assert any("'check.all'" in line for line in catalog.problems())


def test_a_repo_operation_with_the_tool_name_of_another_is_refused_alone(tmp_path):
    m = _name()
    text = GOOD.format(ns=m).replace(f'"{m}.fine"', f'"{m}.a_b"') + textwrap.dedent(f'''
        @op("{m}_a.b", I, O)
        def clash(inp):
            "The same MCP tool name as {m}.a_b."
            return O()

        @op("{m}.later", I, O)
        def later(inp):
            "An operation after the refused one."
            return O()
        ''')
    repo = make_repo(tmp_path, [m], {f"{m}.py": text})
    code, out, err = bookbot(repo, "help")
    assert code == 0 and "Traceback" not in err, err
    assert f"{m}.a_b" in out and f"{m}.later" in out and f"{m}_a.b" not in out
    assert f"MCP tool name '{m}_a_b'" in err


def test_a_repo_file_does_not_replace_a_module_of_the_standard_library(tmp_path):
    """A repo file csv.py (or wave.py) must not replace the module of the standard library for the whole process."""
    m = _name()
    repo = make_repo(tmp_path, [m], {
        "wave.py": "raise SystemExit('the repo replaced the standard library')\n",
        "csv.py": "raise SystemExit('the repo replaced the standard library')\n",
        f"{m}.py": f"import helper_{m}\nimport wave\nimport csv\n",  # A repo module can still import a sibling.
        f"helper_{m}.py": "",
    })
    code = (f"from bookbot.catalog import load_operations, ERRORS; print(load_operations({str(repo)!r}), "
            "dict(ERRORS)); import wave, csv; print(wave.__file__); print(csv.__file__)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=120)
    assert done.returncode == 0, done.stderr
    loaded, wave_file, csv_file = done.stdout.splitlines()[-3:]
    assert loaded == f"['{m}'] {{}}"
    assert str(repo) not in wave_file and str(repo) not in csv_file


def test_sources_and_inbox_are_namespaces_of_bookbot(tmp_path):
    """sources.add is an operation of bookbot, and Iteration 5 adds inbox: a repo operation there gets the warning that
    a later bookbot may take its name, and a plugin of that name does not load."""
    from bookbot import catalog, plugins

    assert {"sources", "inbox"} <= plugins.RESERVED and "bookbot.pipeline.add_source" in catalog.BUILTIN
    name = _name()
    repo = make_repo(tmp_path, [name], {f"{name}.py": GOOD.format(ns="sources")})
    state = plugins.current(repo, reload=True).states["repo"]
    assert any("namespace 'sources'" in w for w in state.warnings), state.warnings
    assert "sources.fine" not in ops._REGISTRY  # Only the catalog of that repo has it.


def test_no_plugin_can_take_the_names_of_plan_and_cash():
    from bookbot import plugins

    assert {"plan", "cash"} <= plugins.RESERVED
    text = (Path(__file__).resolve().parents[2] / "docs/plugins.md").read_text(encoding="utf-8")
    listed = text.split("bookbot keeps for itself:")[1].split("### The manifest")[0]
    assert set(" ".join(listed.replace("`", " ").replace(",", " ").split()).split()) >= plugins.RESERVED
