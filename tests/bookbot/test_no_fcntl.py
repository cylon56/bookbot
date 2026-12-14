"""Without fcntl (Windows), the read commands work. A lock says that it needs POSIX. bookbot does not claim Windows
support beyond that: the locks, the background run and the process groups need Linux or macOS (or WSL)."""

import json
import subprocess
import sys
from pathlib import Path

from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
NO_FCNTL = "import sys; sys.modules['fcntl'] = None  # import fcntl now fails, as on Windows.\n"


def python(code, cwd):
    done = subprocess.run([sys.executable, "-c", NO_FCNTL + code], cwd=cwd, capture_output=True, text=True,
                          timeout=120, check=False, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout, done.stderr


def test_read_commands_work_without_fcntl(tmp_path):
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    (repo / ".git").mkdir()
    for args in (["help"], ["books.list"], ["check.all", "--no-commands"]):
        code, out, err = python(f"from bookbot.__main__ import main; sys.argv = ['bookbot', *{args!r}]; sys.exit(main())",
                                repo)
        assert code == 0, err
        if args != ["help"]:
            assert json.loads(out)["ok"] is True
    code, out, err = python("import bookbot.mcp.auth, bookbot.write.lock, bookbot.pipeline.status, bookbot.pipeline.ops",
                            repo)
    assert code == 0, err


def test_a_lock_without_fcntl_says_that_it_needs_posix(tmp_path):
    code, out, err = python(
        "from bookbot.write.lock import ledger_lock\n"
        "try:\n"
        f"    with ledger_lock({str(tmp_path)!r}, wait=0): pass\n"
        "except OSError as e:\n"
        "    print(e)\n", tmp_path)
    assert code == 0, err
    assert "POSIX" in out and "WSL" in out
