"""A Python with no file locks at all (no fcntl and no msvcrt): the read commands work, and a lock says that it needs
file locks. Linux and macOS lock with fcntl, Windows with msvcrt (tests/bookbot/test_platform.py fakes msvcrt).

The child takes the locks away from bookbot only (bookbot.platform._module finds no lock module). It leaves
sys.modules alone: on Windows, `msvcrt = None` in sys.modules breaks the import of subprocess itself (it then falls
back to _posixsubprocess, which Windows does not have)."""

import json
import subprocess
import sys
from pathlib import Path

from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
NO_LOCKS = ("import sys\nimport bookbot.platform\n"
            "bookbot.platform._module = lambda name: None  # No file locks of any kind, for bookbot.\n")


def python(code, cwd):
    done = subprocess.run([sys.executable, "-c", NO_LOCKS + code], cwd=cwd, capture_output=True, text=True,
                          timeout=120, check=False, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout, done.stderr


def test_read_commands_work_without_file_locks(tmp_path):
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    (repo / ".git").mkdir()
    for args in (["help"], ["books.list"], ["check.all", "--no-commands"]):
        code, out, err = python(f"from bookbot.__main__ import main; sys.argv = ['bookbot', *{args!r}]; sys.exit(main())",
                                repo)
        assert code == 0, err
        if args != ["help"]:
            assert json.loads(out)["ok"] is True
    code, out, err = python("import bookbot.mcp.auth, bookbot.write.lock, bookbot.pipeline.status, bookbot.pipeline.ops, "
                            "bookbot.platform", repo)
    assert code == 0, err


def test_a_lock_without_file_locks_says_what_it_needs_and_is_a_no_posix_locks(tmp_path):
    code, out, err = python(
        "from bookbot.posix import NoPosixLocks\n"
        "from bookbot.write.lock import ledger_lock\n"
        "try:\n"
        f"    with ledger_lock({str(tmp_path)!r}, wait=0): pass\n"
        "except NoPosixLocks as e:\n"
        "    print(type(e).__name__, e)\n", tmp_path)
    assert code == 0, err
    assert out.startswith("NoFileLocks ") and "fcntl" in out and "msvcrt" in out and "WSL" in out


def test_the_simulation_leaves_the_import_system_alone(tmp_path):
    """As on Windows, where there is no _posixsubprocess: after NO_LOCKS, subprocess still imports and runs a child,
    and the real lock modules stay as they are in sys.modules."""
    code, out, err = python(
        "sys.modules['_posixsubprocess'] = None  # From here on, as on Windows: it cannot be imported.\n"
        "import importlib, subprocess\n"
        "subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"
        "print(sys.modules.get('fcntl', 'absent') is not None, sys.modules.get('msvcrt', 'absent') is not None)\n"
        "print(bookbot.platform.backend())\n", tmp_path)
    assert code == 0, err
    assert out.split() == ["True", "True", "None"]


def test_the_run_lock_probe_does_not_know_without_file_locks(tmp_path):
    (tmp_path / "run.lock").write_text("", encoding="utf-8")
    code, out, err = python("from bookbot.pipeline.status import run_lock_held\n"
                            f"print(run_lock_held({str(tmp_path)!r}))\n", tmp_path)
    assert code == 0, err
    assert out.strip() == "None"
