"""`bookbot fava` and `bookbot shortcut` (bookbot.launch): Fava on 127.0.0.1 only and the browser, and double-click
launchers that never skip the questions of Claude Code."""

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from bookbot import config, launch
from bookbot.starter import init


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "books"
    assert init(folder, year=2026, household=True)["ok"]
    return folder


def add_transaction(root):
    path = root / "books/personal/years/2026.beancount"
    path.write_text(path.read_text(encoding="utf-8") + '\n2026-01-05 * "Corner Shop" "Milk"\n'
                    "  Expenses:Groceries  3.50 USD\n  Assets:Bank:Checking\n", encoding="utf-8", newline="\n")


# bookbot fava


def test_the_plan_binds_127_0_0_1_and_opens_the_main_page_of_an_empty_book(root):
    plan = launch.fava_plan(root, fava="/x/fava", taken=lambda port: False)
    assert plan["command"] == ["/x/fava", "--host", "127.0.0.1", "--port", "5077",
                               str(root / "books/personal/main.beancount")]
    assert plan["empty"] and plan["url"] == "http://127.0.0.1:5077/the-personal-book/"
    assert launch.EMPTY in plan["message"] and "Press Ctrl+C when you're done." in plan["message"]
    assert plan["message"].startswith("Opening your books in your browser at http://127.0.0.1:5077/")


def test_a_book_with_a_transaction_opens_the_dashboards_on_the_next_free_port(root):
    add_transaction(root)
    plan = launch.fava_plan(root, port=5077, fava="fava", taken=lambda port: port < 5079)
    assert plan["port"] == 5079 and not plan["empty"]
    assert plan["url"] == "http://127.0.0.1:5079/the-personal-book/extension/FavaDashboards/"
    assert "(The port 5077 is taken, so this Fava uses 5079.)" in plan["message"]


def test_all_ports_taken_and_a_bad_book_are_clear_errors(root):
    with pytest.raises(launch.LaunchError, match="all taken"):
        launch.fava_plan(root, fava="fava", taken=lambda port: True)
    with pytest.raises(launch.LaunchError, match="no book 'nope'"):
        launch.fava_plan(root, "nope", fava="fava", taken=lambda port: False)


def test_the_slug_is_the_one_of_fava():
    assert launch.slugify("The personal book") == "the-personal-book"
    assert launch.slugify("Demo books (invented data from bean-example)") == "demo-books-invented-data-from-bean-example"
    assert launch.slugify("Café  — Ledger") == "café-ledger"


class FakeProcess:
    def __init__(self, interrupt=False):
        self.interrupt, self.terminated, self.waits = interrupt, False, 0

    def poll(self):
        return None

    def wait(self, timeout=None):
        self.waits += 1
        if self.interrupt and self.waits == 1:
            raise KeyboardInterrupt
        return 0

    def terminate(self):
        self.terminated = True

    def kill(self):
        pass


def test_bookbot_fava_starts_fava_then_opens_the_browser(root, capsys, monkeypatch):
    monkeypatch.setattr(launch, "free_port", lambda start, taken=None: start)
    started, opened = [], []
    process = FakeProcess()
    code = launch.fava_main(["--root", str(root)], popen=lambda cmd: started.append(cmd) or process,
                            opener=opened.append, listening=lambda port: True, fava="/bin/fava")
    assert code == 0 and started[0][:5] == ["/bin/fava", "--host", "127.0.0.1", "--port", "5077"]
    assert opened == ["http://127.0.0.1:5077/the-personal-book/"]
    assert "Opening your books in your browser" in capsys.readouterr().out


def test_no_browser_and_ctrl_c(root, capsys, monkeypatch):
    monkeypatch.setattr(launch, "free_port", lambda start, taken=None: start)
    opened = []
    process = FakeProcess(interrupt=True)
    code = launch.fava_main(["--root", str(root), "--no-browser"], popen=lambda cmd: process, opener=opened.append,
                            listening=lambda port: True, fava="/bin/fava")
    assert code == 0 and opened == [] and process.terminated
    assert "Fava stopped" in capsys.readouterr().out


def test_no_fava_installed_opens_nothing(root, capsys, monkeypatch):
    monkeypatch.setattr(launch, "fava_command", lambda: None)
    monkeypatch.setattr(launch, "free_port", lambda start, taken=None: start)
    opened = []
    code = launch.fava_main(["--root", str(root)], popen=lambda cmd: pytest.fail("no fava to start"),
                            opener=opened.append)
    assert code == 2 and opened == [] and "Fava is not installed" in capsys.readouterr().err


def test_the_mcp_server_never_opens_a_browser():
    """webbrowser is used by `bookbot fava` only: no module of the MCP server imports it."""
    from pathlib import Path

    folder = Path(launch.__file__).parent / "mcp"
    assert not [p.name for p in folder.glob("*.py") if "webbrowser" in p.read_text(encoding="utf-8")]


# bookbot shortcut


def which(name):
    return {"claude": "/opt/tools/claude", "bookbot": "/opt/tools/bookbot"}.get(name)


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_launchers_never_skip_the_questions_of_claude_code(root, tmp_path, platform):
    plan = launch.shortcut_plan(root, tmp_path / "Desktop", platform, which=which, claude=True)
    names = [os.path.basename(f["path"]) for f in plan["files"]]
    assert names == list(launch.NAMES[platform])
    for f in plan["files"]:
        assert not any(flag in f["text"] for flag in ("--dangerously-skip-permissions", "--permission-mode",
                                                      "bypassPermissions", "--yes"))
    books, claude = (re.sub(r"\\+", "/", f["text"]) for f in plan["files"])  # Windows: C:\\opt\\tools\\claude.
    assert "/opt/tools/claude" in claude and "bookbot" in books and " open --root " in books
    assert "/opt/tools/claude" not in books and " fava " not in books and " open --root" not in claude


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_there_is_one_launcher_and_the_one_of_claude_is_an_option(root, tmp_path, platform):
    [only] = launch.shortcut_plan(root, tmp_path / "Desktop", platform, which=which)["files"]
    assert Path(only["path"]).name == launch.NAMES[platform][0] and Path(only["path"]).stem in ("My Books", "my-books")
    assert "My Books" in only["text"] and launch.MARKER in only["text"] and "claude" not in only["text"].lower()


def test_macos_launchers_are_sh_scripts_that_quote_the_path(tmp_path):
    root = tmp_path / "Bob's books $HOME"
    files = launch.launchers(root, "darwin", claude="/opt/claude", bookbot="/opt/bookbot")
    text = files["My Books (Claude).command"]
    assert text.startswith("#!/bin/sh\n")
    cd = [line for line in text.splitlines() if line.startswith("cd ")][0]
    assert shlex.split(cd)[1] == str(root)  # One word, with the ' and the $ as they are.
    books = files["My Books.command"]
    run = [line for line in books.splitlines() if line.startswith("'/opt/bookbot'")][0].split(" || ")[0]
    assert shlex.split(run) == ["/opt/bookbot", "open", "--root", str(root)]


@pytest.mark.skipif(sys.platform == "win32", reason="runs a .command script with sh")
def test_a_written_macos_launcher_runs_in_the_books_folder(tmp_path, root):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    fake = bin_ / "claude"
    fake.write_text("#!/bin/sh\npwd > \"$OUT\"\necho \"$@\" >> \"$OUT\"\n", encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    plan = launch.shortcut_plan(root, tmp_path / "Desktop", "darwin", claude=True,
                                which=lambda n: str(fake) if n == "claude" else None)
    written = launch.write_launchers(plan)
    assert all(os.stat(p).st_mode & 0o777 == 0o755 for p in written)
    out = tmp_path / "out.txt"
    subprocess.run(["sh", written[1]], env={**os.environ, "OUT": str(out)}, check=True, timeout=30,
                   stdin=subprocess.DEVNULL)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert os.path.realpath(lines[0]) == os.path.realpath(root) and lines[1] == ""  # No argument: no flag at all.
    with pytest.raises(launch.LaunchError, match="there already"):
        launch.write_launchers(plan)


def test_linux_launchers_are_desktop_entries_with_escaped_values(tmp_path):
    root = tmp_path / 'a "q" $x `y` 100%\\z'
    files = launch.launchers(root, "linux", claude="/opt/claude", bookbot="/opt/bookbot")
    claude = files["my-books-claude.desktop"].splitlines()
    assert claude[0] == "[Desktop Entry]" and "Type=Application" in claude and "Terminal=true" in claude
    assert f"Path={str(root).replace(chr(92), chr(92) * 2)}" in claude and 'Exec="/opt/claude"' in claude
    exec_ = [line for line in files["my-books.desktop"].splitlines() if line.startswith("Exec=")][0]
    assert exec_.startswith('Exec="/opt/bookbot" open --root "')
    assert '\\\\"q\\\\"' in exec_ and "\\\\$x" in exec_ and "\\\\`y\\\\`" in exec_ and "100%%" in exec_
    assert "\\\\\\\\z" in exec_  # A backslash: four in the file (the quote rule, then the string rule).


def test_windows_launchers_are_cmd_files_that_pause_on_an_error(tmp_path):
    files = launch.launchers("C:\\Users\\Ann\\My Books", "win32", claude="C:\\npm\\claude.cmd",
                             bookbot="C:\\py\\Scripts\\bookbot.exe")
    claude = files["My Books (Claude).cmd"]
    lines = claude.split("\r\n")
    assert lines[0] == "@echo off" and 'cd /d "C:\\Users\\Ann\\My Books" || goto failed' in lines
    assert 'call "C:\\npm\\claude.cmd"' in lines and "pause >nul" in lines and "\n" not in claude.replace("\r\n", "")
    books = files["My Books.cmd"]
    assert 'call "C:\\py\\Scripts\\bookbot.exe" open --root "C:\\Users\\Ann\\My Books"' in books


@pytest.mark.parametrize("bad", ["books\nrm -rf ~", "books\rx", "books\tx", "books\x00x"])
@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_a_path_with_a_control_character_is_refused(bad, platform):
    with pytest.raises(launch.LaunchError, match="control character"):
        launch.launchers(bad, platform, claude="claude", bookbot="bookbot")


@pytest.mark.parametrize("bad", ['C:\\a"b', "C:\\100%x", "C:\\a^b"])
def test_a_windows_path_with_a_quote_or_a_percent_is_refused(bad):
    with pytest.raises(launch.LaunchError, match='", a % or a \\^'):
        launch.launchers(bad, "win32", claude="claude", bookbot="bookbot")


def test_shortcut_is_a_dry_run_by_default_and_writes_with_no_dry_run(root, tmp_path, capsys):
    dest = tmp_path / "Desktop"
    argv = ["--root", str(root), "--dest", str(dest), "--platform", "linux"]
    assert launch.shortcut_main(argv, which=which) == 0
    text = capsys.readouterr().out
    assert "a dry run, nothing written" in text and not dest.exists()
    hint = text.strip().splitlines()[-1]  # The command to write them names the same folders and platform.
    assert hint.startswith("To write them, run: bookbot shortcut --dest ") and hint.endswith(" --no-dry-run")
    assert str(dest) in hint and str(root) in hint and "--platform linux" in hint
    assert launch.shortcut_main([*argv, "--no-dry-run", "--json"], which=which) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] is False and os.listdir(dest) == [launch.NAMES["linux"][0]]
    assert launch.shortcut_main([*argv, "--no-dry-run", "--json"], which=which) == 2  # Never overwrites.
    assert "there already" in json.loads(capsys.readouterr().out)["error"]


def test_a_written_windows_launcher_keeps_its_crlf(root, tmp_path):
    plan = launch.shortcut_plan(root, tmp_path / "w", "win32", claude=True,
                                which=lambda n: {"claude": "C:\\c\\claude.exe"}.get(n))
    for path in launch.write_launchers(plan):
        data = open(path, "rb").read()
        assert b"\r\n" in data and b"\r\r\n" not in data and data.replace(b"\r\n", b"").count(b"\n") == 0


def test_the_platform_choice():
    assert launch.platform_of("auto", "linux2") == "linux" and launch.platform_of("win32", "darwin") == "win32"
    with pytest.raises(launch.LaunchError, match="not freebsd"):
        launch.platform_of("auto", "freebsd")


def test_the_cli_routes_fava_and_shortcut(root):
    done = subprocess.run([sys.executable, "-m", "bookbot", "shortcut", "--root", str(root), "--platform", "linux",
                           "--json", "--dest", str(root / "x")], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=60, check=False)
    assert done.returncode == 0 and json.loads(done.stdout)["platform"] == "linux"
    done = subprocess.run([sys.executable, "-m", "bookbot", "fava", "--help"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60, check=False)
    assert done.returncode == 0 and "--no-browser" in done.stdout


# The fixes of review gate 3


def two_books(root):
    import yaml

    conf = yaml.safe_load((root / "books.yaml").read_text(encoding="utf-8"))
    conf["books"]["biz"] = {**conf["books"]["personal"], "entity": "Biz"}
    (root / "books.yaml").write_text(yaml.safe_dump(conf), encoding="utf-8", newline="\n")
    config._load.cache_clear()  # load_books keeps a books.yaml per process.


def test_shortcut_with_two_books_needs_book_and_passes_it_on(root, tmp_path):
    two_books(root)
    with pytest.raises(launch.LaunchError, match="more than one book: give --book"):
        launch.shortcut_plan(root, tmp_path / "d", "darwin", which=which)
    plan = launch.shortcut_plan(root, tmp_path / "d", "darwin", book="biz", which=which, claude=True)
    books = plan["files"][0]["text"]
    assert plan["book"] == "biz" and f"open --root {launch.sh_quote(str(root))} --book biz" in books
    assert "--book" not in plan["files"][1]["text"]
    one = launch.shortcut_plan(root, tmp_path / "d", "win32", book="personal", which=which)["files"][0]["text"]
    assert f'open --root "{root}" --book personal' in one


def test_a_folder_name_with_a_flag_in_it_is_not_a_flag(tmp_path):
    files = launch.launchers(tmp_path / "--dangerously-skip-permissions books", "darwin", claude="/opt/claude",
                             bookbot="/opt/bookbot")
    claude = files["My Books (Claude).command"]
    run = [line for line in claude.splitlines() if line.startswith("'/opt/claude'")][0]
    assert run.split(" || ")[0] == "'/opt/claude'"  # Claude Code itself gets no argument.


def test_windows_launchers_turn_delayed_expansion_off():
    text = launch.launchers("C:\\Books!", "win32", claude="claude", bookbot="bookbot")["My Books (Claude).cmd"]
    assert text.split("\r\n")[:2] == ["@echo off", "setlocal DisableDelayedExpansion"]


@pytest.mark.parametrize("port", [0, 80, 1023, 65536])
def test_a_port_out_of_range_is_refused(root, port, capsys):
    with pytest.raises(launch.LaunchError, match="from 1024 to 65535"):
        launch.fava_plan(root, port=port, fava="fava", taken=lambda p: False)
    assert launch.fava_main(["--root", str(root), "--port", str(port)], fava="fava") == 2
    assert "from 1024 to 65535" in capsys.readouterr().err


def test_the_slug_is_url_encoded_and_the_main_folder_is_searched_too(tmp_path):
    root = tmp_path / "b"
    assert init(root, year=2026, name="home")["ok"]
    main = root / "books/home/main.beancount"
    main.write_text(main.read_text(encoding="utf-8").replace('"The home book"', '"Café books"'), encoding="utf-8",
                    newline="\n")
    (main.parent / "years/2026.beancount").write_text('2026-01-05 * "Shop"\n  Expenses:Food  1 USD\n'
                                                       "  Assets:Cash\n", encoding="utf-8", newline="\n")
    import yaml

    conf = yaml.safe_load((root / "books.yaml").read_text(encoding="utf-8"))
    conf["books"]["home"]["ledger_dir"] = "elsewhere"  # The transactions are next to the main file only.
    (root / "books.yaml").write_text(yaml.safe_dump(conf), encoding="utf-8", newline="\n")
    config._load.cache_clear()  # load_books keeps a books.yaml per process.
    plan = launch.fava_plan(root, fava="fava", taken=lambda p: False)
    assert not plan["empty"] and plan["url"] == "http://127.0.0.1:5077/caf%C3%A9-books/extension/FavaDashboards/"


def test_no_browser_says_where_and_read_only_serves_the_app_of_bookbot(root):
    plan = launch.fava_plan(root, fava="/x/fava", taken=lambda p: False, browser=False, read_only=True)
    assert plan["message"].startswith("Your books are at http://127.0.0.1:5077/")
    assert "in your browser" not in plan["message"] and "Read-only: nothing can change through Fava" in plan["message"]
    assert plan["mode"] == "read-only" and plan["command"] == []  # No Fava of its own: this process serves the wall.


@pytest.mark.parametrize("flags, mode", [([], ""), (["--read-only"], "read-only"), (["--household"], "household")])
def test_the_flags_pick_what_runs(root, monkeypatch, flags, mode):
    """Plain `bookbot fava` starts the fava command as v0.6.1 did, so it has no /_bookbot/."""
    monkeypatch.setattr(launch, "free_port", lambda start, taken=None: start)
    started, served = [], []

    def serve(folder, plan, first_port, **options):
        served.append((plan["mode"], first_port, options["strict_port"], options["opener"]))
        return 0

    code = launch.fava_main(["--root", str(root), "--no-browser", *flags], popen=lambda cmd: started.append(cmd)
                            or FakeProcess(), serve=serve, fava="/bin/fava")
    main = str(root / "books/personal/main.beancount")
    assert code == 0 and served == ([(mode, 5077, False, None)] if mode else [])
    assert started == ([] if mode else [["/bin/fava", "--host", "127.0.0.1", "--port", "5077", main]])


def test_household_and_read_only_together_are_refused(root, capsys):
    with pytest.raises(SystemExit) as stop:
        launch.fava_main(["--root", str(root), "--household", "--read-only"], fava="fava")
    assert stop.value.code == 2 and "not allowed with argument" in capsys.readouterr().err
    with pytest.raises(launch.LaunchError, match="not both"):
        launch.fava_plan(root, household=True, read_only=True, taken=lambda p: False)


@pytest.mark.parametrize("flags", [[], ["--read-only"], ["--household"]])
def test_a_strict_port_that_is_taken_is_an_error_and_no_other_port_is_tried(root, flags, capsys):
    import socket

    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        code = launch.fava_main(["--root", str(root), "--strict-port", "--port", str(port), "--no-browser", *flags],
                                popen=lambda cmd: pytest.fail("started"), serve=lambda *a, **k: pytest.fail("served"),
                                fava="/bin/fava")
    assert code == 2 and f"the port {port} is taken" in capsys.readouterr().err
    asked = []
    with pytest.raises(launch.LaunchError, match="5077 is taken"):
        launch.fava_plan(root, strict_port=True, taken=lambda p: asked.append(p) or True)
    assert asked == [5077]


@pytest.mark.parametrize("flags", [{"household": True}, {"read_only": True}])
def test_the_new_modes_open_the_first_page_of_the_preferences(root, flags):
    add_transaction(root)
    plan = launch.fava_plan(root, taken=lambda p: p == 5077, **flags)
    assert plan["url"] == "http://127.0.0.1:5078/" and plan["port"] == 5078  # "/" leads to it, whatever the title is.
    assert ("http://127.0.0.1:5078/_bookbot/help" in plan["message"]) is ("household" in flags)


def test_fava_is_stopped_when_bookbot_fava_fails_or_gets_sigterm(root, monkeypatch, capsys):
    import signal

    monkeypatch.setattr(launch, "free_port", lambda start, taken=None: start)

    class Process(FakeProcess):
        def __init__(self):
            super().__init__()
            self.alive = True

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.terminated, self.alive = True, False

    process = Process()

    def boom(url):
        raise RuntimeError("no browser")

    with pytest.raises(RuntimeError):
        launch.fava_main(["--root", str(root)], popen=lambda cmd: process, opener=boom, listening=lambda p: True,
                         fava="/bin/fava")
    assert process.terminated

    process = Process()

    def term_on_wait(timeout=None):
        if timeout is None:
            signal.raise_signal(signal.SIGTERM)  # The handler of bookbot fava turns it into a stop.
        return 0

    process.wait = term_on_wait
    before = signal.getsignal(signal.SIGTERM)
    code = launch.fava_main(["--root", str(root), "--no-browser"], popen=lambda cmd: process,
                            opener=lambda url: None, listening=lambda p: True, fava="/bin/fava")
    assert code == 0 and process.terminated and "Fava stopped" in capsys.readouterr().out
    assert signal.getsignal(signal.SIGTERM) == before  # The old handler is back.


# bookbot shortcut --replace


def _write_all(root, dest, *extra):
    return launch.shortcut_main(["--root", str(root), "--dest", str(dest), "--platform", "linux", "--claude", *extra,
                                 "--json"], which=which)


def test_replace_overwrites_only_launchers_that_bookbot_wrote(root, tmp_path, capsys):
    dest = tmp_path / "Desktop"
    assert _write_all(root, dest, "--no-dry-run") == 0
    capsys.readouterr()
    names = sorted(os.listdir(dest))
    first = {n: (dest / n).read_bytes() for n in names}
    for n in names:  # An old launcher of bookbot: another text, the marker kept.
        (dest / n).write_bytes(first[n].replace(b"Terminal=true", b"Terminal=false"))
    assert _write_all(root, dest, "--replace") == 0  # A dry run: nothing changes.
    assert json.loads(capsys.readouterr().out)["written"] == []
    assert all(b"Terminal=false" in (dest / n).read_bytes() for n in names)
    assert _write_all(root, dest, "--no-dry-run") == 2  # No --replace: never over a file.
    assert "--replace" in json.loads(capsys.readouterr().out)["error"]
    assert _write_all(root, dest, "--replace", "--no-dry-run") == 0
    assert sorted(json.loads(capsys.readouterr().out)["written"]) == sorted(str(dest / n) for n in names)
    assert {n: (dest / n).read_bytes() for n in names} == first
    assert all(os.access(dest / n, os.X_OK) for n in names) or sys.platform == "win32"


@pytest.mark.parametrize("kind", ["no marker", "marker without backticks", "folder", "link"])
def test_replace_writes_nothing_when_one_file_is_not_a_launcher_of_bookbot(root, tmp_path, capsys, kind):
    dest = tmp_path / "Desktop"
    assert _write_all(root, dest, "--no-dry-run") == 0
    capsys.readouterr()
    names = sorted(os.listdir(dest))
    for n in names:
        (dest / n).write_bytes((dest / n).read_bytes() + b"# old\n")
    target = dest / names[1]
    if kind == "no marker":
        target.write_text("my own launcher\n", encoding="utf-8", newline="\n")
    elif kind == "marker without backticks":
        target.write_text("Written by bookbot shortcut\n", encoding="utf-8", newline="\n")
    elif kind == "folder":
        target.unlink()
        target.mkdir()
    else:
        other = tmp_path / "elsewhere.desktop"
        other.write_bytes((dest / names[0]).read_bytes())  # A launcher of bookbot, but reached through a link.
        target.unlink()
        try:
            target.symlink_to(other)
        except OSError:
            pytest.skip("this system does not let the test make a link")
    before = {n: ((dest / n).read_bytes() if (dest / n).is_file() else None) for n in names}
    linked = (tmp_path / "elsewhere.desktop").read_bytes() if kind == "link" else b""
    for extra in ([], ["--no-dry-run"]):
        assert _write_all(root, dest, "--replace", *extra) == 2
        assert "not a launcher that bookbot wrote" in json.loads(capsys.readouterr().out)["error"]
        assert {n: ((dest / n).read_bytes() if (dest / n).is_file() else None) for n in names} == before
    if kind == "link":
        assert target.is_symlink() and (tmp_path / "elsewhere.desktop").read_bytes() == linked


OLD_TEXT = f"[Desktop Entry]\nComment=An older one. {launch.MARKER} (bookbot 0.6.1).\n"


def test_replace_removes_the_older_launchers_of_bookbot_and_no_other_file(root, tmp_path, capsys):
    dest = tmp_path / "Desktop"
    dest.mkdir()
    dash, summary, claude = (dest / n for n in (*launch.OLDER["linux"], launch.NAMES["linux"][1]))
    dash.write_text(OLD_TEXT, encoding="utf-8", newline="\n")
    summary.write_text("my own file with that name\n", encoding="utf-8", newline="\n")
    claude.write_text(OLD_TEXT, encoding="utf-8", newline="\n")
    other = dest / "notes.desktop"
    other.write_text(OLD_TEXT, encoding="utf-8", newline="\n")  # It has the marker, and it is not a name of a launcher.
    argv = ["--root", str(root), "--dest", str(dest), "--platform", "linux"]
    assert launch.shortcut_main([*argv, "--no-dry-run"], which=which) == 0  # With no --replace: nothing goes.
    assert "--replace removes them" in capsys.readouterr().out and dash.exists() and claude.exists()
    assert launch.shortcut_main([*argv, "--replace"], which=which) == 0  # A dry run says which ones.
    said = capsys.readouterr().out
    assert str(dash) in said and str(claude) in said and str(summary) not in said and dash.exists()
    assert launch.shortcut_main([*argv, "--replace", "--no-dry-run"], which=which) == 0
    assert sorted(p.name for p in dest.iterdir()) == sorted([launch.NAMES["linux"][0], summary.name, other.name])


def test_a_link_or_a_folder_with_an_older_name_is_not_removed(root, tmp_path):
    dest = tmp_path / "Desktop"
    dest.mkdir()
    (dest / launch.OLDER["darwin"][0]).mkdir()
    target = tmp_path / "elsewhere"
    target.write_text(OLD_TEXT, encoding="utf-8", newline="\n")
    try:
        (dest / launch.OLDER["darwin"][1]).symlink_to(target)
    except OSError:  # This Windows does not let the test make a link. The folder is still there.
        pass
    plan = launch.shortcut_plan(root, dest, "darwin", which=which)
    assert plan["older"] == []
    launch.write_launchers(plan, replace=True)
    assert (dest / launch.OLDER["darwin"][0]).is_dir() and target.exists()


def test_a_failure_brings_the_older_launchers_back(root, tmp_path, monkeypatch):
    dest = tmp_path / "Desktop"
    dest.mkdir()
    one, two = (dest / n for n in launch.OLDER["linux"])
    for path in (one, two):
        path.write_text(OLD_TEXT, encoding="utf-8", newline="\n")
    plan = launch.shortcut_plan(root, dest, "linux", which=which)
    real = Path.unlink

    def unlink(self, *args, **more):
        if self == two:
            raise OSError("no")
        return real(self, *args, **more)

    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(OSError):
        launch.write_launchers(plan, replace=True)
    monkeypatch.undo()
    assert one.read_text(encoding="utf-8") == two.read_text(encoding="utf-8") == OLD_TEXT
    assert sorted(p.name for p in dest.iterdir()) == sorted(launch.OLDER["linux"])
