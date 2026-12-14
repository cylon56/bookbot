"""bookbot on Linux, macOS and Windows: the same bytes, the same digests, and no harm from a read.

- Each file that bookbot writes is UTF-8 with LF line ends, on every system (Windows would write cp1252 and CRLF by
  default). A ledger digest is taken over the parsed entries: a CRLF inside a multi-line string changes it, so a books
  repo pins LF in .gitattributes (bookbot init writes it).
- A read of the run status (pipeline.plan, pipeline.status) never ends a process: on Windows os.kill(pid, 0) calls
  TerminateProcess.
- On Windows a books folder outside the user's profile is not trusted (there is no owner id to check).
"""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from beancount import loader

from bookbot import __main__ as cli_main
from bookbot import config, plugins, snapshot
from bookbot.generated import replace_file, write_generated
from bookbot.pipeline import status
from bookbot.starter import init

REPO = Path(__file__).resolve().parents[2]

LEDGER = """\
2025-01-01 open Assets:Cash USD
2025-01-01 open Expenses:Food USD

2025-02-01 * "Shop" "line one
line two"
  Expenses:Food  5 USD
  Assets:Cash
"""


# LF and CRLF


def test_a_multi_line_narration_with_crlf_changes_the_digest_and_lf_normalization_restores_it():
    """Why .gitattributes says eol=lf: a CRLF checkout (git's core.autocrlf on Windows) puts "\\r\\n" inside a
    multi-line string, the entry changes, and so does the digest of its year: check.all would report a changed
    closed year that no one changed. The same text with LF gives the same digest again."""
    lf_entries, errors, _ = loader.load_string(LEDGER)
    assert not errors
    crlf_entries, errors, _ = loader.load_string(LEDGER.replace("\n", "\r\n"))
    assert not errors
    assert [e.narration for e in crlf_entries if hasattr(e, "narration")] == ["line one\r\nline two"]
    assert snapshot.digests(crlf_entries) != snapshot.digests(lf_entries)
    normalized, _, _ = loader.load_string(LEDGER.replace("\n", "\r\n").replace("\r\n", "\n"))
    assert snapshot.digests(normalized) == snapshot.digests(lf_entries)


def test_single_line_entries_have_the_same_digest_with_crlf():
    """Outside a string, a line end is a line end: only a multi-line string carries the \\r into an entry."""
    text = LEDGER.replace('"line one\nline two"', '"one line"')
    lf, _, _ = loader.load_string(text)
    crlf, _, _ = loader.load_string(text.replace("\n", "\r\n"))
    assert snapshot.digests(lf) == snapshot.digests(crlf)


def test_generated_files_are_utf8_with_lf_only(tmp_path):
    text = "; Café €\n2025-01-01 open Assets:Café USD\n"
    path = tmp_path / "a.beancount"
    assert write_generated(path, text)
    assert path.read_bytes() == text.encode("utf-8") and b"\r\n" not in path.read_bytes()
    assert not write_generated(path, text)  # Read back as UTF-8: the same text, nothing written.
    replace_file(tmp_path / "b.json", json.dumps({"name": "Zoë"}, ensure_ascii=False, indent=1))
    assert b"\r" not in (tmp_path / "b.json").read_bytes()
    assert (tmp_path / "b.json").read_bytes().decode("utf-8").count("Zoë") == 1


def test_bookbot_init_writes_lf_only_and_a_gitattributes_that_pins_lf(tmp_path):
    root = tmp_path / "books"
    out = init(root, year=2026)
    assert out["ok"], out
    for rel in out["files"]:
        assert b"\r" not in (root / rel).read_bytes(), rel
    attributes = (root / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "* text=auto eol=lf" in attributes and "*.beancount text eol=lf" in attributes


def test_the_repo_pins_lf_too():
    attributes = (REPO / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "* text=auto eol=lf" in attributes and "*.beancount text eol=lf" in attributes


def test_git_checks_out_lf_with_autocrlf_on(tmp_path):
    """A clone with core.autocrlf=true (the Windows default of Git for Windows) still gets LF: .gitattributes wins."""
    src = tmp_path / "src"
    init(src, year=2026)

    def git(cwd, *args):
        return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "core.autocrlf=true",
                               "-c", "commit.gpgsign=false", *args], cwd=cwd, capture_output=True, text=True,
                              check=True, encoding="utf-8", errors="replace")

    git(src, "init", "-q")
    year = src / "books/personal/years/2026.beancount"
    year.write_bytes(year.read_bytes() + LEDGER.split("\n\n")[1].encode("utf-8"))
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", "start")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(src), str(clone))
    assert b"\r" not in (clone / "books/personal/years/2026.beancount").read_bytes()


# UTF-8 output


def test_utf8_stdio_writes_a_name_that_cp1252_cannot(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="\n")  # No CRLF on Windows.
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(sys, "stderr", io.StringIO())  # No reconfigure on a StringIO: left as it is.
    cli_main.utf8_stdio()
    print("Zoë paid 5 € — ✓")
    stream.flush()
    assert raw.getvalue().decode("utf-8") == "Zoë paid 5 € — ✓\n"


def test_the_cli_prints_utf8_when_python_would_use_another_encoding(tmp_path):
    env = {**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"}
    done = subprocess.run([sys.executable, "-c", "from bookbot.__main__ import utf8_stdio; utf8_stdio(); print('€')"],
                          env=env, capture_output=True, check=False)
    assert done.returncode == 0 and done.stdout.decode("utf-8").strip() == "€"


# --strict-plugins


def test_strict_flag_sets_the_env_variable_and_leaves_the_rest(monkeypatch):
    monkeypatch.setenv(plugins.STRICT_ENV, "0")  # Recorded, so the 1 that strict_flag sets is undone after the test.
    monkeypatch.delenv(plugins.STRICT_ENV)
    assert cli_main.strict_flag(["check.all", "--strict-plugins"]) == ["check.all", "--strict-plugins"]
    assert not plugins.strict()
    assert cli_main.strict_flag(["--strict-plugins", "check.all", "--no-commands"]) == ["check.all", "--no-commands"]
    assert plugins.strict() and os.environ[plugins.STRICT_ENV] == "1"


def test_the_starter_hook_uses_the_flag_and_no_env_command():
    text = (REPO / "bookbot/starter/files/pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "entry: bookbot --strict-plugins check.all --no-commands" in text
    assert "entry: env " not in text


# The run status: a read never ends a process


@pytest.fixture
def no_kill(monkeypatch):
    calls = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: calls.append((pid, sig)))
    return calls


def test_running_never_calls_os_kill_on_windows(monkeypatch, no_kill, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    assert status.running({"running": True, "pid": os.getpid()}) is False
    assert status.running({"running": True, "pid": 4}, tmp_path) is False
    assert no_kill == []


def test_running_without_posix_locks_and_without_getuid_never_signals(monkeypatch, no_kill, tmp_path):
    """Windows as the module sees it: no fcntl, no os.getuid. Also with sys.platform not set to win32."""
    monkeypatch.setitem(sys.modules, "fcntl", None)
    monkeypatch.delattr(os, "getuid", raising=False)
    (tmp_path / "run.lock").write_text("", encoding="utf-8")
    assert status.run_lock_held(tmp_path) is None
    assert status.running({"running": True, "pid": os.getpid()}, tmp_path) is False
    assert no_kill == []


def test_running_is_false_for_a_status_with_no_pid_a_bad_pid_or_not_running(no_kill, tmp_path):
    for state in ({}, {"running": False, "pid": os.getpid()}, {"running": True}, {"running": True, "pid": 0},
                  {"running": True, "pid": -5}, {"running": True, "pid": "x"}, {"running": True, "pid": None}):
        assert status.running(state, tmp_path) is False, state
    assert no_kill == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: signal 0 checks a process")
def test_running_on_posix_checks_the_pid_with_signal_0():
    assert status.running({"running": True, "pid": os.getpid()}) is True
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True,
                          check=True, encoding="utf-8", errors="replace")
    assert status.running({"running": True, "pid": int(done.stdout)}) is False  # It ended.


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file locks")
def test_the_run_lock_probe_sees_a_lock_of_another_process_and_lets_a_free_lock_go(tmp_path):
    assert status.run_lock_held(tmp_path) is None  # No run.lock: nothing to probe, and it is not created.
    assert not (tmp_path / "run.lock").exists()
    (tmp_path / "run.lock").write_text("", encoding="utf-8")
    assert status.run_lock_held(tmp_path) is False
    assert status.run_lock_held(tmp_path) is False  # The probe let it go.
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time\n"
                               f"f = open({str(tmp_path / 'run.lock')!r}, 'w')\n"
                               "fcntl.flock(f, fcntl.LOCK_EX)\nprint('held', flush=True)\ntime.sleep(30)\n"],
                              stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    try:
        assert holder.stdout.readline().strip() == "held"
        assert status.run_lock_held(tmp_path) is True
        # A status file with a pid that is gone (the run was started in the background): the lock says it runs.
        assert status.running({"running": True, "pid": 2**22 + 12345}, tmp_path) is True
    finally:
        holder.kill()
        holder.wait()
    assert status.run_lock_held(tmp_path) is False
    assert status.running({"running": True, "pid": 2**22 + 12345}, tmp_path) is False


# Trust on Windows: inside the profile, or BOOKBOT_TRUST_ROOT=1


@pytest.fixture
def windows(monkeypatch, tmp_path):
    """No os.geteuid (as on Windows), and a user profile in tmp_path/profile."""
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.delattr(os, "geteuid", raising=False)
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.delenv(config.TRUST_ENV, raising=False)
    return profile


def _books(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "books.yaml").write_text("books: {}\n", encoding="utf-8")
    return folder


def test_windows_trusts_a_books_folder_inside_the_profile(windows):
    root = _books(windows / "Documents" / "books")
    config.check_owner(root)
    config.check_owner_file(root / "books.yaml")


def test_windows_refuses_a_books_folder_outside_the_profile(windows, tmp_path):
    root = _books(tmp_path / "shared" / "books")
    with pytest.raises(config.UntrustedRoot, match=config.TRUST_ENV) as e:
        config.check_owner(root)
    assert "outside your user profile" in str(e.value)
    with pytest.raises(config.UntrustedRoot, match=config.TRUST_ENV):
        config.check_owner_file(root / "books.yaml")


def test_windows_trust_root_lets_a_folder_outside_the_profile_in(windows, tmp_path, monkeypatch):
    root = _books(tmp_path / "shared" / "books")
    monkeypatch.setenv(config.TRUST_ENV, "1")
    config.check_owner(root)
    config.check_owner_file(root / "books.yaml")


def test_windows_profile_check_is_not_fooled_by_a_name_that_starts_the_same(windows):
    """C:\\Users\\me-evil is not inside C:\\Users\\me: the check compares path parts, not text."""
    root = _books(windows.parent / (windows.name + "-evil") / "books")
    with pytest.raises(config.UntrustedRoot):
        config.check_owner(root)


def test_windows_profile_check_ignores_case():
    assert config._inside(Path("/Users/Me/Books"), Path("/users/me"))
    assert not config._inside(Path("/users/meX/books"), Path("/users/me"))


def test_windows_profile_falls_back_to_the_home_folder(windows, monkeypatch):
    monkeypatch.delenv("USERPROFILE")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: windows))
    config.check_owner(_books(windows / "books"))


def test_find_root_on_windows_refuses_a_found_books_yaml_outside_the_profile(windows, tmp_path):
    root = _books(tmp_path / "elsewhere")
    (root / ".git").mkdir()
    (root / "sub").mkdir()
    with pytest.raises(config.UntrustedRoot):
        config.find_root(root / "sub")


def test_running_refuses_a_bool_or_an_infinite_pid(no_kill, tmp_path):
    for pid in (True, False, float("inf"), float("-inf"), float("nan")):
        assert status.running({"running": True, "pid": pid}, tmp_path) is False, pid
    assert no_kill == []


def _fake_pipeline(argv):
    from types import SimpleNamespace

    return SimpleNamespace(pipeline=SimpleNamespace(state_dir=".ingest", argv=lambda trigger: argv))


class _FlakyFlock:
    """fcntl with a flock that fails `fails` times (a probe holds the lock), then works."""

    def __init__(self, fails):
        import fcntl

        self.real, self.fails, self.tries = fcntl, fails, 0
        self.LOCK_EX, self.LOCK_NB, self.LOCK_UN = fcntl.LOCK_EX, fcntl.LOCK_NB, fcntl.LOCK_UN

    def flock(self, f, how):
        self.tries += 1
        if self.tries <= self.fails:
            raise BlockingIOError("held by a probe")
        return self.real.flock(f, how)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file locks")
def test_start_tries_again_when_a_probe_holds_the_run_lock(tmp_path, monkeypatch):
    flaky = _FlakyFlock(fails=2)
    monkeypatch.setattr(status.posix, "fcntl", lambda purpose="": flaky)
    monkeypatch.setattr(status, "LOCK_RETRY_SECONDS", 0)
    pid = status.start(_fake_pipeline([sys.executable, "-c", "pass"]), tmp_path, "cli")
    assert pid > 0 and flaky.tries == 3
    os.waitpid(pid, 0)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file locks")
def test_start_is_busy_when_the_lock_stays_held(tmp_path, monkeypatch):
    flaky = _FlakyFlock(fails=99)
    monkeypatch.setattr(status.posix, "fcntl", lambda purpose="": flaky)
    monkeypatch.setattr(status, "LOCK_RETRY_SECONDS", 0)
    with pytest.raises(status.RunBusy):
        status.start(_fake_pipeline([sys.executable, "-c", "pass"]), tmp_path, "cli")
    assert flaky.tries == status.LOCK_TRIES


def test_windows_refuses_a_profile_that_is_a_drive_root(windows, monkeypatch, tmp_path):
    """USERPROFILE=C:\\ (or /) would make every folder "inside the profile": refuse, and say why."""
    root = _books(tmp_path / "books")
    monkeypatch.setenv("USERPROFILE", tmp_path.anchor)
    with pytest.raises(config.UntrustedRoot, match="drive root"):
        config.check_owner(root)
    monkeypatch.setenv(config.TRUST_ENV, "1")
    config.check_owner(root)


def test_windows_fails_closed_when_a_path_cannot_be_resolved(windows, monkeypatch):
    root = _books(windows / "broken" / "books")
    real = Path.resolve

    def resolve(self, strict=False):
        if "broken" in self.parts:
            raise OSError("a link loop")
        return real(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(config.UntrustedRoot, match="cannot resolve"):
        config.check_owner(root)
    with pytest.raises(config.UntrustedRoot, match="cannot resolve"):
        config.check_owner_file(root / "books.yaml")


# A guardrail for the code: ruff's PLW1514 sees open() and Path(...).read_text(), but not `(root / "x").read_text()`
# or a parameter typed Path. This walk sees each call by its name.


def _text_io_problems(path: Path) -> list[str]:
    """The text I/O calls of a file with no encoding= (and text writes with no newline=), and subprocess calls with
    text=True and no encoding=. A binary mode ("rb", "wb", "ab", "r+b") or a mode that is not a constant is left."""
    import ast

    def mode_of(call, index):
        if len(call.args) > index:
            arg = call.args[index]
            return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
        for k in call.keywords:
            if k.arg == "mode":
                return k.value.value if isinstance(k.value, ast.Constant) else None
        return "r"

    problems = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        kws = {k.arg: k.value for k in node.keywords}
        if None in kws:  # **kwargs: cannot tell.
            continue
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
        where = f"{path.relative_to(REPO) if path.is_relative_to(REPO) else path.name}:{node.lineno} {name}"
        text = kws.get("text") or kws.get("universal_newlines")
        if isinstance(text, ast.Constant) and text.value is True and "encoding" not in kws:
            problems.append(f"{where}: text=True with no encoding=")
            continue
        if name in ("read_text", "write_text"):
            mode = "r" if name == "read_text" else "w"
        elif name == "open" and isinstance(fn, ast.Name) or name == "fdopen":
            mode = mode_of(node, 1)
        elif name == "open" and isinstance(fn, ast.Attribute):
            receiver = fn.value
            if isinstance(receiver, ast.Name) and receiver.id in ("os", "io", "webbrowser"):
                continue
            if node.args and not (isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                continue  # Not Path.open(mode): urllib's opener.open(request), and the like.
            mode = mode_of(node, 0)
        else:
            continue
        if mode is None or "b" in mode:
            continue
        if "encoding" not in kws:
            problems.append(f"{where}: no encoding=")
        if any(c in mode for c in "wax+") and "newline" not in kws:
            problems.append(f"{where}: a text write with no newline=")
    return problems


def test_each_text_read_and_write_of_bookbot_names_its_encoding_and_line_end():
    files = sorted((REPO / "bookbot").rglob("*.py")) + sorted((REPO / "examples").rglob("src/**/*.py"))
    assert len(files) > 50
    problems = [p for f in files for p in _text_io_problems(f)]
    assert problems == [], "\n".join(problems)


def test_the_guardrail_sees_what_ruff_does_not(tmp_path):
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import os, subprocess\n"
        "def f(root, fd):\n"
        "    (root / 'a').read_text()\n"
        "    (root / 'a').write_text('x', encoding='utf-8')\n"
        "    (root / 'a').open('w', encoding='utf-8')\n"
        "    os.fdopen(fd, 'w')\n"
        "    subprocess.run(['x'], text=True)\n"
        "    (root / 'a').read_bytes(); open(root, 'rb'); (root / 'a').open('ab')\n"
        "    (root / 'a').read_text(encoding='utf-8')\n"
        "    open(root, 'w', encoding='utf-8', newline='\\n')\n", encoding="utf-8", newline="\n")
    found = [p.split(" ", 1)[1] for p in _text_io_problems(sample)]
    assert found == ["read_text: no encoding=", "write_text: a text write with no newline=",
                     "open: a text write with no newline=", "fdopen: no encoding=",
                     "fdopen: a text write with no newline=", "run: text=True with no encoding="]
