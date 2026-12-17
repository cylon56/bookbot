"""The starter dashboards: `bookbot init` writes them and turns them on, and the shipped bundle is the build of its
sources (bookbot/starter/dashboards/src). The users of bookbot need no Node: only the maintainers rebuild."""

import ast
import os
import re
import subprocess
from typing import NoReturn

import pytest
from beancount import loader
from beancount.core import data

from bookbot.dashboards import build
from bookbot.starter import DASHBOARDS, build_dashboards, init, plan

IMPORT_RE = re.compile(r"""^\s*import\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]""", re.MULTILINE)
NAMES = ["Overview", "Net worth", "Spending", "Income and expenses", "Cash and cards", "Review"]


def _no_node(why: str = "npx or esbuild is not available here") -> NoReturn:
    """Skip, or fail with BOOKBOT_REQUIRE_NODE=1 (the CI jobs that have Node): no such test is skipped unseen."""
    if os.environ.get("BOOKBOT_REQUIRE_NODE") == "1":
        pytest.fail(f"BOOKBOT_REQUIRE_NODE=1, but {why}")
    pytest.skip(why)


def _esbuild_or_skip():
    """Skip when no esbuild can run: no npx (and no local esbuild of BOOKBOT_ESBUILD), or BOOKBOT_NO_NODE is set."""
    if os.environ.get("BOOKBOT_NO_NODE"):
        _no_node()
    npx = build.find_npx()
    try:
        probe = subprocess.run([*build.esbuild_command(npx), "--version"], capture_output=True, text=True, timeout=60,
                               env=build.node_env(npx), check=False)
    except (OSError, FileNotFoundError):
        _no_node()
    if probe.returncode != 0:
        _no_node()


def test_the_bundle_is_one_file_for_fava_dashboards():
    text = DASHBOARDS.read_text()
    assert text.startswith("// The starter dashboards of bookbot")
    assert set(IMPORT_RE.findall(text)) == {"fava-dashboards", "react"}  # The only imports that Fava resolves.
    assert "@kit" not in text  # The kit is inlined.
    # Preserved JSX compiles to React.createElement in the browser: React must stay imported under that name.
    assert re.search(r'^import React from "react";$', text, re.MULTILINE)
    for name in NAMES:
        assert f'name: "{name}"' in text, name


@pytest.mark.node
def test_the_shipped_bundle_is_a_fresh_build_of_its_sources():
    """A change of the sources needs `python -m bookbot.starter.build_dashboards` (and its bundle in the commit)."""
    _esbuild_or_skip()
    assert not build.differs(build_dashboards.SOURCES / "pages", DASHBOARDS, **build_dashboards.options()), (
        "bookbot/starter/dashboards/dashboards.tsx is out of date: run python -m bookbot.starter.build_dashboards")


def _fava_line(main):
    entries, errors, _ = loader.load_file(str(main))
    assert not errors, errors
    return [e for e in entries if isinstance(e, data.Custom) and e.type == "fava-extension"]


@pytest.mark.parametrize("demo", [False, True])
def test_init_writes_the_dashboards_and_turns_them_on(tmp_path, demo):
    root = tmp_path / "books"
    out = init(root, demo=demo, year=None if demo else 2026)
    assert out["ok"], out
    book = root / "books/personal"
    assert "books/personal/dashboards.tsx" in out["files"]
    assert (book / "dashboards.tsx").read_text() == DASHBOARDS.read_text()  # A copy: the user may edit it.
    [line] = _fava_line(book / "main.beancount")
    assert [v.value for v in line.values] == ["fava_dashboards", "{'config': 'dashboards.tsx'}"]
    # Fava reads the config with ast.literal_eval, and fava-dashboards joins the path to the folder of the main file.
    assert ast.literal_eval(line.values[1].value) == {"config": "dashboards.tsx"}


def test_the_plan_lists_the_dashboards_with_no_placeholder():
    files = plan("home", year=2026, title="The home book")
    assert files["books/home/dashboards.tsx"] == DASHBOARDS.read_text()
    assert "{{" not in files["books/home/main.beancount"]
    assert '2026-01-01 custom "fava-extension" "fava_dashboards"' in files["books/home/main.beancount"]


def test_fava_dashboards_finds_the_file_of_a_new_book(tmp_path):
    """The extension loads in Fava, and its config path is the dashboards.tsx next to the main file."""
    pytest.importorskip("fava_dashboards")
    from fava.core import FavaLedger

    root = tmp_path / "books"
    assert init(root, year=2026)["ok"]
    ledger = FavaLedger(str(root / "books/personal/main.beancount"))
    ext = ledger.extensions.get_extension("FavaDashboards")
    assert ext is not None and not ledger.errors, ledger.errors
    assert ext.read_ext_config().dashboards_path == root / "books/personal/dashboards.tsx"


@pytest.mark.node
def test_every_panel_renders_on_the_demo_book(tmp_path):
    """The render check (bookbot.dashboards.render) of the demo: every panel runs against a real Fava, no fault."""
    _esbuild_or_skip()
    pytest.importorskip("fava_dashboards")
    from bookbot.dashboards import render

    root = tmp_path / "demo"
    assert init(root, demo=True)["ok"]
    book = root / "books/personal"
    try:
        lines, counts = render.check_books({"personal": (book / "main.beancount", book / "dashboards.tsx")}, tmp_path)
    except render.FavaUnavailable:
        pytest.skip("fava is not installed here")
    assert counts == {"personal": (len(NAMES), counts["personal"][1])} and counts["personal"][1] >= 20
    assert lines == []
