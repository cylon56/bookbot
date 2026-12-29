"""No command takes a shortened flag. The deny rules of an agent name the whole flag (`Bash(*--no-dry-run*)`), so
`--no-dry` must never mean `--no-dry-run`: argparse takes an abbreviation unless each parser says allow_abbrev=False."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from bookbot import catalog, ops
from bookbot.launch import shortcut_main
from bookbot.mcp.cli import main as mcp_main
from bookbot.testing import copy_repo
from bookbot.update import main as update_main

PACKAGE = Path(__file__).resolve().parents[2] / "bookbot"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
FLAG = "--no-dry-run"
PREFIXES = [FLAG[:n] for n in range(len("--n"), len(FLAG))]  # --n, --no, ... --no-dry-ru
PARSERS = ("ops.py", "doctor.py", "launch.py", "snapshot.py", "mcp/cli.py", "connectors/run.py", "pipeline/runlock.py",
           "periods/month_lock.py", "dashboards/build.py", "dashboards/render.py", "starter/__init__.py",
           "starter/build_dashboards.py", "update.py")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "home").mkdir()
    root = copy_repo(FIXTURE, tmp_path / "home/repo")  # On Windows a command trusts a folder of the profile only.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.chdir(root)
    catalog.load_operations(root)
    return root


def files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts}


def refused(run, argv: list[str], capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        run(argv)
    assert stop.value.code == 2, argv
    assert "unrecognized arguments" in capsys.readouterr().err, argv


@pytest.mark.parametrize("flag", PREFIXES)
def test_no_writing_operation_takes_a_shortened_no_dry_run(repo, tmp_path, capsys, flag):
    before = files(tmp_path)
    writing = [spec.name for spec in ops.operations() if spec.writes and spec.on("cli")]
    assert {"pipeline.execute", "tx.add", "periods.lock", "snapshot.write"} <= set(writing)
    for name in writing:
        refused(ops.cli, [name, flag], capsys)
    refused(ops.cli, ["accounts.add", "--book", "biz", "--account", "Expenses:Pets", "--open-date", "2025-01-01", flag],
            capsys)
    assert files(tmp_path) == before


@pytest.mark.parametrize("flag", PREFIXES)
def test_the_commands_take_no_shortened_no_dry_run(repo, tmp_path, capsys, flag):
    before = files(tmp_path)
    root = ["--root", str(repo)]
    refused(mcp_main, ["lock-household", *root, flag], capsys)
    refused(mcp_main, ["lock-household", "--unlock", *root, flag], capsys)
    refused(mcp_main, ["setup", "--client", "claude-code", "--command", "/opt/bookbot-mcp", *root, flag], capsys)
    refused(shortcut_main, ["--dest", str(tmp_path / "desktop"), *root, flag], capsys)
    refused(shortcut_main, ["--sign-in", *root, flag], capsys)
    refused(update_main, ["--version", "9.9.9", *root, flag], capsys)
    assert files(tmp_path) == before


@pytest.mark.parametrize("args", [["accounts.add", "--book", "biz", "--account", "Expenses:Pets"],
                                  ["mcp", "lock-household"], ["shortcut", "--dest", "out"], ["update"]])
def test_the_real_command_exits_2_and_writes_nothing(repo, args):
    before = files(repo)
    done = subprocess.run([sys.executable, "-m", "bookbot", *args, "--no-dry"], cwd=repo, capture_output=True,
                          text=True, encoding="utf-8", timeout=120, check=False)
    assert done.returncode == 2 and "--no-dry" in done.stderr and files(repo) == before


def test_the_whole_flag_still_writes(repo, capsys):
    assert mcp_main(["lock-household", "--root", str(repo), FLAG]) == 0
    assert (repo / ".claude/settings.json").is_file()


@pytest.mark.parametrize("module, args", [("bookbot.snapshot", ["--wri"]),
                                          ("bookbot.snapshot", ["--write", "--allow-closed"]),
                                          ("bookbot.connectors.run", ["--ste", "x"])])
def test_a_module_takes_no_shortened_flag(repo, module, args):
    before = files(repo)
    done = subprocess.run([sys.executable, "-m", module, *args], cwd=repo, capture_output=True, text=True,
                          encoding="utf-8", timeout=120, check=False)
    assert done.returncode == 2 and "usage:" in done.stderr and files(repo) == before


@pytest.mark.parametrize("name", PARSERS)
def test_each_parser_and_each_subparser_says_allow_abbrev_false(name):
    """A subparser does not take the setting of its parent, so each add_parser says it too."""
    calls = [node for node in ast.walk(ast.parse((PACKAGE / name).read_text(encoding="utf-8")))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr in ("ArgumentParser", "add_parser")]
    assert calls, name
    for call in calls:
        given = {k.arg: k.value for k in call.keywords}.get("allow_abbrev")
        assert isinstance(given, ast.Constant) and given.value is False, f"{name}:{call.lineno}"
