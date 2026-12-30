"""`bookbot update`: only a release of bookbot, beside the version that runs, checked before the switch, and back when
the new one does not open the books. `uv` and Git are made up here. The servers and the helper are real."""

import datetime as dt
import json
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import bookbot
from bookbot import launch, update
from bookbot.fava import household_actions
from bookbot.fava.household_actions import Household, Refusal
from bookbot.starter import init
from bookbot.update import UpdateError

NEW, NEWER = "9.1.0", "9.2.0"
SHA = "a" * 40
SOURCE = str(Path(bookbot.__file__).resolve().parents[1])


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    folder = tmp_path_factory.mktemp("template") / "books"
    assert init(folder, household=True, year=dt.date.today().year)["ok"]
    for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@example.com"],
                 ["add", "-A"], ["-c", "commit.gpgsign=false", "commit", "-q", "-m", "start"]):
        subprocess.run(["git", "-C", str(folder), *args], check=True)
    return folder


@pytest.fixture
def root(template, tmp_path):
    folder = tmp_path / "home" / "books"
    shutil.copytree(template, folder, symlinks=True)
    assert subprocess.check_output(["git", "-C", str(folder), "status", "--porcelain"]) == b""
    return folder


def answer(text: str, code: int = 0):
    return lambda cmd, **more: SimpleNamespace(returncode=code, stdout=text, stderr="")


TAGS = "\n".join([f"{'1' * 40}\trefs/tags/v0.6.1", f"{'2' * 40}\trefs/tags/v{NEW}", f"{SHA}\trefs/tags/v{NEW}^{{}}",
                  f"{'3' * 40}\trefs/tags/v{NEWER}", f"{'4' * 40}\trefs/tags/v9.3.0-rc1", f"{'5' * 40}\trefs/tags/v9",
                  f"{'6' * 40}\trefs/heads/v9.9.9", f"{'7' * 40}\trefs/tags/v9.4.0;x", "junk"]) + "\n"


# What may be installed


@pytest.mark.parametrize("bad", ["https://example.com/x", "main", "HEAD", "../../x", "0.7", "0.7.1.2", "0.7.1 ",
                                 " 0.7.1", "0.7.1\n", "0.7.1rc1", "٠.٧.١", "-1.2.3", "v", "vv0.7.1", "0.7.1@evil",
                                 "12345.1.1",
                                 "0.7.1; rm -rf ~", "git+https://github.com/evil/bookbot"])
def test_a_version_is_a_number_and_nothing_else(root, bad, capsys):
    with pytest.raises(UpdateError, match="number of a release"):
        update.checked(bad)

    def never(*args, **more):
        raise AssertionError("a program was started")

    assert update.main([f"--version={bad}", "--root", str(root), "--no-dry-run"], run=never) == 2
    assert "not taken" in capsys.readouterr().out


def test_only_release_tags_count_and_a_signed_tag_is_its_commit():
    assert update.releases(answer(TAGS)) == {"0.6.1": "1" * 40, NEW: SHA, NEWER: "3" * 40}
    assert update.releases(answer(TAGS, 128)) == {} == update.releases(answer(""))


def test_the_question_goes_to_the_one_repository_over_https_and_holds_nothing_of_the_person(monkeypatch):
    seen = []
    monkeypatch.setenv("GIT_ASKPASS", "/bin/secret")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'http.extraheader=Authorization: secret'")

    def run(cmd, **more):
        seen.append((cmd, more))
        return answer(TAGS)(cmd)

    update.releases(run)
    [(cmd, more)] = seen
    assert cmd[1:] == ["ls-remote", "--tags", "https://github.com/cylon56/bookbot"]
    env = more["env"]
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull and env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_USER_AGENT"] == "bookbot" and "GIT_ASKPASS" not in env and "GIT_CONFIG_PARAMETERS" not in env
    assert not Path(more["cwd"]).is_relative_to(Path.cwd()) and more["stdin"] == subprocess.DEVNULL


def test_the_install_is_of_that_commit_beside_this_version_and_out_of_appdata(tmp_path):
    cmd = update.install_command("/x/uv", SHA)
    assert cmd[-1] == f"bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@{SHA}"
    folder = update.place(NEW, tmp_path)
    env = update.install_env(folder, tmp_path)
    assert folder == tmp_path / ".bookbot/versions" / NEW and env["UV_LINK_MODE"] == "copy"
    plain = Path("C:/Users/example")  # tmp_path itself is in AppData on Windows. This home is not.
    there = update.install_env(update.place(NEW, plain), plain)
    for key in ("UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_PYTHON_INSTALL_DIR"):
        assert Path(env[key]).is_relative_to(tmp_path / ".bookbot")
        assert "AppData" not in Path(env[key]).relative_to(tmp_path).parts
        assert Path(there[key]).is_relative_to(plain / ".bookbot") and "AppData" not in there[key]


def test_a_dry_run_is_the_default_and_installs_nothing(root, tmp_path, capsys):
    asked = []

    def run(cmd, **more):
        asked.append(cmd)
        return answer(TAGS)(cmd)

    assert update.main(["--root", str(root)], run=run, home=tmp_path) == 0
    text = capsys.readouterr().out
    assert f"Version {NEWER} is ready" in text and "Nothing was changed" in text and "--no-dry-run" in text
    assert len(asked) == 1 and not (tmp_path / ".bookbot").exists()
    assert update.main(["--root", str(root), "--version", "9.8.7", "--no-dry-run"], run=run, home=tmp_path) == 2
    assert "no release 9.8.7" in capsys.readouterr().out
    assert update.main(["--root", str(root), "--version", "0.5.0"], run=answer(f"{SHA}\trefs/tags/v0.5.0"),
                       home=tmp_path) == 2
    assert "older" in capsys.readouterr().out and not (tmp_path / ".bookbot").exists()


# The gate of the browser


def test_the_gate_is_one_constant_that_is_false():
    source = Path(household_actions.__file__).read_text(encoding="utf-8")
    assert household_actions.UPDATE_GATE_OPEN is False and source.count("\nUPDATE_GATE_OPEN = ") == 1
    assert "UPDATE_GATE_OPEN = False" in source and "UPDATE_GATE_OPEN" not in Path(update.__file__).read_text(
        encoding="utf-8").replace("(household_actions.UPDATE_GATE_OPEN)", "")


@pytest.mark.parametrize("version", [NEW, "", "x", "https://example.com"])
def test_while_the_gate_is_closed_no_process_starts(root, monkeypatch, version):
    house = Household(root)

    def never(*args, **more):
        raise AssertionError("a process was started")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, never)
    monkeypatch.setattr(os, "system", never)
    monkeypatch.setattr(update, "start", never)
    with pytest.raises(Refusal) as e:
        house.update(version)
    assert (e.value.code, e.value.status) == ("update-gated", 403) and not house._jobs


def test_an_open_gate_starts_this_command_and_takes_a_number_only(root, monkeypatch):
    house, started = Household(root), []
    monkeypatch.setattr(household_actions, "UPDATE_GATE_OPEN", True)
    monkeypatch.setattr(update.start, "__defaults__", (lambda cmd, **more: started.append(cmd),))
    assert house.update(NEW) == {"ok": True}
    assert started[0][1:7] == ["-P", "-m", "bookbot", "update", "--version", NEW]
    with pytest.raises(Refusal, match="not a version"):
        house.update("main")
    assert len(started) == 1


# The news on the page


def test_the_page_knows_of_a_version_only_after_somebody_asked(root, tmp_path):
    state = tmp_path / "state"
    today = dt.date(2026, 12, 20)
    assert update.info(state) == {"running": bookbot.__version__, "latest": "", "ready": False, "day": "", "steps": []}
    assert update.look(state, answer(TAGS), today) and update.asked_on(state, today)
    got = update.info(state)
    assert (got["latest"], got["ready"], got["day"]) == (NEWER, True, "2026-12-20") and len(got["steps"]) == 5
    assert update.words(got).startswith(f"Version {NEWER} is ready.")
    assert not update.look(state, answer("", 1), today + dt.timedelta(days=1))  # No network: the old news stays.
    assert update.info(state)["latest"] == NEWER and update.asked_on(state, today + dt.timedelta(days=1))


def test_the_daily_look_is_off_until_the_person_turns_it_on(root, monkeypatch):
    from bookbot.pipeline import autocheck

    looks, tickers = [], []
    monkeypatch.setattr(update, "look", lambda state: looks.append(state))
    monkeypatch.setattr(autocheck.Ticker, "start", lambda self: tickers.append(self))
    house = Household(root)
    house.start_clock()
    tickers[0].also()
    assert looks == [] and house.prefs()["prefs"]["automation"]["update_check"] is False
    path = root / "books/personal/dashboard-prefs.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "  update_check: true\n", encoding="utf-8", newline="\n")
    house.start_clock()
    tickers[1].also()
    tickers[1].also()  # Not again within the hour.
    assert len(looks) == 1


# The whole way. A version is a folder with a Python: here a script that runs this bookbot with another number.


STARTER = """\
#!{python}
import os, sys
sys.path.insert(0, {source!r})
import bookbot
bookbot.__version__ = {version!r}
fault = {fault!r}
argv = sys.argv[1:]
while argv[:1] == ["-P"]:
    argv = argv[1:]
module, sys.argv = argv[1], [argv[1], *argv[2:]]
sys.executable = {me!r}
if fault == "books" and "check.all" in sys.argv:
    print('{{"ok": false}}')
    sys.exit(1)
if fault == "server" and "fava" in sys.argv:
    sys.exit(1)
if fault == "silent" and "fava" in sys.argv:
    import time
    time.sleep(60)
if module == "bookbot":
    from bookbot.__main__ import main
    sys.exit(main())
from bookbot import update
update.__version__, update.HEALTH_SECONDS = {version!r}, 60.0
if fault == "helper":
    update.Restart._start = lambda self, python: os._exit(7)
if fault == "silent":
    real = update.Restart
    update.Restart = lambda *a: real(*a, seconds=3.0)
sys.exit(update._helper(sys.argv[1:]))
"""


def fake_uv(version: str, fault: str = ""):
    """The command in the place of `uv tool install`: it makes the folder of a version that works, or has a fault."""
    def command(wanted: str, sha: str) -> list[str]:
        code = textwrap.dedent("""
            import os, sys
            from pathlib import Path
            python = Path(os.environ["UV_TOOL_DIR"]) / "bookbot-ledger" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.write_text(sys.argv[1].replace("@ME@", str(python)), encoding="utf-8")
            python.chmod(0o755)
        """)
        text = STARTER.format(python=sys.executable, source=SOURCE, version=version, fault=fault, me="@ME@")
        return [sys.executable, "-c", code, text]
    return command


def tagged(cmd, **more):
    """subprocess.run, but Git answers with the made-up tags."""
    return answer(TAGS)(cmd) if "ls-remote" in cmd else subprocess.run(cmd, **more)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def books(root):
    """The household server of this bookbot on a port, and its end."""
    port = free_port()
    cmd = launch.server_command(root, "personal", port)
    env = {**os.environ, "BOOKBOT_SERVER_LOG": "1", "PYTHONPATH": SOURCE}
    process = subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    wait_for(port, bookbot.__version__)
    yield SimpleNamespace(root=root, port=port, process=process)
    update.ask_to_close(root / ".ingest", port)
    end = time.monotonic() + 30
    while launch.ask_health(port) is not None and time.monotonic() < end:
        time.sleep(0.1)
    process.kill()
    process.wait()


def wait_for(port: int, version: str) -> None:
    end = time.monotonic() + 60
    while (launch.ask_health(port) or {}).get("version") != version:
        assert time.monotonic() < end, launch.ask_health(port)
        time.sleep(0.1)


def go(books, home: Path, command, *extra: str) -> int:
    return update.main(["--root", str(books.root), "--port", str(books.port), "--version", NEW, "--no-dry-run", *extra],
                       run=tagged, home=home, command=command)


def contents(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()
            and not {".git", ".ingest"} & set(p.relative_to(root).parts)}


def test_from_one_version_to_the_next_with_the_books_open(books, tmp_path, capsys):
    if sys.platform == "win32":
        assert update.python_of(Path("x")).name == "python.exe"  # A script is no program there: CI has its own step.
        return
    before = contents(books.root)
    assert go(books, tmp_path, fake_uv(NEW)) == 0, capsys.readouterr().out
    assert f"Done. Your books open with version {NEW} from now on." in capsys.readouterr().out
    assert (launch.ask_health(books.port) or {})["version"] == NEW and books.process.wait(30) == 0
    assert update.current(tmp_path) == NEW and update.python_now(tmp_path) == str(
        update.python_of(update.place(NEW, tmp_path)))
    assert contents(books.root) == before  # The books did not change.


@pytest.mark.parametrize("fault, why", [("server", "did not open your books"), ("silent", "did not open your books")])
def test_a_version_whose_server_does_not_answer_goes_back(books, tmp_path, capsys, fault, why):
    if sys.platform == "win32":
        return
    before = contents(books.root)
    assert go(books, tmp_path, fake_uv(NEW, fault), "--json") == 2
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert why in got["message"] and f"you still use version {bookbot.__version__}" in got["message"], got
    assert (launch.ask_health(books.port) or {})["version"] == bookbot.__version__  # The old one runs again.
    assert update.current(tmp_path) == "" and contents(books.root) == before


def test_when_the_helper_itself_crashes_the_old_version_opens_the_books_again(books, tmp_path, capsys):
    if sys.platform == "win32":
        return
    assert go(books, tmp_path, fake_uv(NEW, "helper")) == 2
    assert "did not start. bookbot went back" in capsys.readouterr().out and books.process.wait(30) == 0
    assert (launch.ask_health(books.port) or {})["version"] == bookbot.__version__ and update.current(tmp_path) == ""


def test_a_version_that_cannot_read_the_books_is_never_switched_to(books, tmp_path, capsys):
    if sys.platform == "win32":
        return
    assert go(books, tmp_path, fake_uv(NEW, "books")) == 2
    assert "did not switch" in capsys.readouterr().out and update.current(tmp_path) == ""
    assert books.process.poll() is None and (launch.ask_health(books.port) or {})["version"] == bookbot.__version__


@pytest.mark.parametrize("how", ["fails", "another version", "a stop"])
def test_an_install_that_fails_leaves_no_half(root, tmp_path, capsys, how):
    def command(version, sha):
        if how == "a stop":
            raise KeyboardInterrupt
        return [sys.executable, "-c", "raise SystemExit(1)"] if how == "fails" else fake_uv("9.9.9")(version, sha)

    argv = ["--root", str(root), "--version", NEW, "--no-dry-run", "--port", str(free_port())]
    if how == "a stop":
        with pytest.raises(KeyboardInterrupt):
            update.main(argv, run=tagged, home=tmp_path, command=command)
    else:
        assert update.main(argv, run=tagged, home=tmp_path, command=command) == 2
        assert f"still use version {bookbot.__version__}" in capsys.readouterr().out
    assert not update.place(NEW, tmp_path).exists() and update.current(tmp_path) == ""


@pytest.mark.parametrize("text", ["", "{", "[]", '{"version": "../../evil"}', '{"version": "9.1.0"}',
                                  '{"version": "9.1.0", "path": "/bin/sh"}', '{"version": 9}'])
def test_the_pointer_names_a_number_of_an_installed_version_or_nothing(tmp_path, text):
    folder = tmp_path / ".bookbot"
    folder.mkdir()
    (folder / "current.json").write_text(text, encoding="utf-8", newline="\n")
    assert update.current(tmp_path) == "" and update.python_now(tmp_path) is None


def test_open_starts_the_newer_version_and_never_an_older_one(tmp_path):
    for version in ("0.0.1", NEW):
        python = update.python_of(update.place(version, tmp_path))
        python.parent.mkdir(parents=True)
        python.write_text("x", encoding="utf-8", newline="\n")
    update.point_to("0.0.1", tmp_path)
    assert update.current(tmp_path) == "0.0.1" and update.python_now(tmp_path) is None
    update.point_to(NEW, tmp_path)
    assert update.python_now(tmp_path) == str(python)
    update.point_to("", tmp_path)
    assert update.python_now(tmp_path) is None


def test_only_the_file_with_the_id_of_this_server_closes_it(tmp_path):
    stopped = []
    end = update.watch(tmp_path, 5077, lambda: stopped.append(1), every=0.01)
    for text in ("", "{", '{"id": "x"}', "[]"):
        (tmp_path / update.STOP).write_text(text, encoding="utf-8", newline="\n")
        time.sleep(0.05)
    assert stopped == [] and not update.ask_to_close(tmp_path, 5078)
    assert update.ask_to_close(tmp_path, 5077)
    limit = time.monotonic() + 10
    while not stopped and time.monotonic() < limit:
        time.sleep(0.01)
    assert stopped == [1] and not (tmp_path / update.STOP).exists()
    end()
    assert not update.server_file(tmp_path, 5077).exists() and not update.ask_to_close(tmp_path, 5077)


def test_uv_is_never_taken_from_the_current_folder(tmp_path, monkeypatch):
    here = tmp_path / "here"
    here.mkdir()
    for folder in (here, tmp_path / "good"):
        folder.mkdir(exist_ok=True)
        (folder / "uv").write_text("x", encoding="utf-8", newline="\n")
    monkeypatch.chdir(here)
    path = os.pathsep.join([".", "", str(here), str(tmp_path / "good")]) if sys.platform != "win32" else ""
    if path:
        assert update.find_uv({"PATH": path}, "linux", tmp_path) == str(tmp_path / "good" / "uv")
    with pytest.raises(UpdateError, match="uv is not installed"):
        update.find_uv({"PATH": str(here)}, "linux", tmp_path)
    shutil.rmtree(tmp_path / "good")
