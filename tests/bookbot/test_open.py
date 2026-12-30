"""`bookbot open`: the books that are open already, or a new server in the background. And the server itself, as
`bookbot fava --household` runs it: with no terminal (pythonw), on another port than asked, and to its end."""

import http.client
import http.server
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from bookbot import __version__, launch
from bookbot.fava import household_wsgi
from bookbot.fava.household_wsgi import LOG_NAME, folder_id
from bookbot.starter import init


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    folder = tmp_path_factory.mktemp("template") / "books"
    assert init(folder, year=2026, household=True)["ok"]
    for args in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@example.com"],
                 ["config", "core.autocrlf", "false"], ["add", "-A"],
                 ["-c", "commit.gpgsign=false", "commit", "-q", "-m", "start"]):
        subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)
    return folder


@pytest.fixture
def root(template, tmp_path):
    folder = tmp_path / "books"
    shutil.copytree(template, folder, symlinks=True)
    assert subprocess.check_output(["git", "-C", str(folder), "status", "--porcelain"]) == b""
    return folder.resolve()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def two_free_ports() -> int:
    """A port that is free, and the next one is free too. Windows keeps blocks of ports for itself (Hyper-V): nothing
    can have them, and the port that the system gives can be the last one before such a block."""
    start = free_port()
    return next(port for port in (*range(start, 65535), *range(20000, start))
                if not launch.in_use(port) and not launch.in_use(port + 1))


class FakeServer:
    """What popen gives: a process that ends when `code` is set."""

    def __init__(self, code=None):
        self.code, self.stopped = code, False

    def poll(self):
        return self.code

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return 0


def go(root, *flags, answers, process=None, **more):
    """Run `bookbot open`; answers: what the port says, one after the other (the last one stays)."""
    started, opened, asked = [], [], []

    def health(port):
        asked.append(port)
        return answers[min(len(asked), len(answers)) - 1]

    def popen(command, **kwargs):
        started.append((command, kwargs))
        return process or FakeServer()

    code = launch.open_main(["--root", str(root), *flags], popen=popen, opener=opened.append, health=health,
                            sleep=lambda s: None, **more)
    return code, started, opened


def ours(root, **more) -> dict:
    return {"ok": True, "app": "bookbot", "mode": "household", "folder": folder_id(root),
            "book": folder_id(root, "personal"), **more}


def test_books_that_are_open_already_only_open_the_browser(root, capsys):
    code, started, opened = go(root, answers=[ours(root)])
    assert (code, started, opened) == (0, [], ["http://127.0.0.1:5077/"])
    assert "Your books are open at http://127.0.0.1:5077/" in capsys.readouterr().out
    code, _, opened = go(root, "--no-browser", "--port", "6000", answers=[ours(root, mode="read-only")])
    assert code == 0 and opened == [] and "for reading only" in capsys.readouterr().out


def test_nothing_on_the_port_starts_the_server_and_waits_for_its_answer(root):
    code, started, opened = go(root, answers=[None, None, dict(launch.SILENT), {}, ours(root)])
    [(command, kwargs)] = started
    assert code == 0 and opened == ["http://127.0.0.1:5077/"]
    assert command[1:] == ["-P", "-m", "bookbot", "fava", "--household", "--strict-port", "--no-browser", "--port",
                           "5077", "--root", str(root), "--book", "personal"]
    assert kwargs["env"][launch.LOG_ENV] == "1" and kwargs["stdin"] == kwargs["stdout"] == subprocess.DEVNULL
    assert kwargs.get("start_new_session") or kwargs.get("creationflags")  # It outlives this command.


@pytest.mark.parametrize("answer, words", [
    ({}, "another program uses the port 5077"), ({"app": "bookbot", "folder": "x"}, "another books folder is open"),
    (dict(launch.SILENT), "another program uses the port 5077")])
def test_somebody_else_on_the_port_starts_nothing(root, capsys, monkeypatch, answer, words):
    monkeypatch.setattr(launch, "SILENT_WAIT", 0.05)
    code, started, opened = go(root, answers=[answer])
    said = capsys.readouterr().err
    assert (code, started, opened) == (2, [], []) and words in said and "Nothing was started" in said


def test_another_book_of_the_folder_starts_nothing(root, capsys):
    code, started, _ = go(root, answers=[ours(root, book=folder_id(root, "biz"))])
    assert code == 2 and started == [] and "another book of this folder" in capsys.readouterr().err


def test_a_server_that_is_still_starting_is_waited_for(root):
    code, started, opened = go(root, answers=[dict(launch.SILENT), dict(launch.SILENT), ours(root)])
    assert code == 0 and started == [] and len(opened) == 1


def test_a_server_that_ends_or_never_answers_is_an_error(root, capsys):
    code, _, opened = go(root, answers=[None], process=FakeServer(code=2))
    assert code == 2 and opened == [] and "did not open" in capsys.readouterr().err
    process = FakeServer()
    code, _, _ = go(root, answers=[None], process=process, wait=0.05)
    assert code == 2 and process.stopped and "in time" in capsys.readouterr().err


def test_the_loser_of_a_race_opens_the_books_of_the_winner(root):
    """Two double clicks: the second server ends at once (--strict-port), and the first one has the same books."""
    code, _, opened = go(root, answers=[None, ours(root)], process=FakeServer(code=2))
    assert code == 0 and len(opened) == 1


def test_bad_input_is_a_clear_error(root, tmp_path, capsys):
    for flags, words in ((["--port", "80"], "from 1024 to 65535"), (["--book", "nope"], "no book 'nope'")):
        code, started, _ = go(root, *flags, answers=[None])
        assert code == 2 and started == [] and words in capsys.readouterr().err
    with pytest.raises(SystemExit):
        launch.open_main(["--no-brow"])  # No flag is taken in a short form.


def test_with_no_fava_nothing_starts_and_the_message_says_what_to_install(root, monkeypatch, capsys):
    for name in [m for m in sys.modules if m.split(".")[0] in ("fava", "flask")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "fava", None)
    monkeypatch.setitem(sys.modules, "flask", None)
    assert launch.open_main(["--root", str(root)], popen=None, opener=None, health=lambda port: None) == 2
    assert "Fava is not installed" in capsys.readouterr().err
    assert launch.fava_main(["--root", str(root), "--household", "--no-browser"]) == 2
    assert "Fava is not installed" in capsys.readouterr().err


def test_the_command_uses_pythonw_on_windows(root, tmp_path, monkeypatch):
    python = tmp_path / "python.exe"
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(launch.sys, "platform", "win32")
    assert launch.server_command(root, "personal", 5077, str(python))[0] == str(tmp_path / "pythonw.exe")
    (tmp_path / "pythonw.exe").unlink()
    assert launch.server_command(root, "personal", 5077, str(python))[0] == str(python)


# What the port says


class Other(http.server.BaseHTTPRequestHandler):
    status, body, where = 200, b"{}", ""

    def do_GET(self):
        self.send_response(self.status)
        if self.where:
            self.send_header("Location", self.where)
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


@pytest.mark.parametrize("status, body, where", [
    (404, b"not found", ""), (200, b"<html>", ""), (200, b"[1]", ""), (200, b'{"app": "x"}', ""), (200, b"\xff", ""),
    (302, b"", "/_bookbot/health2"), (500, b'{"app": "bookbot"}', "")])
def test_another_program_is_not_taken_for_bookbot(monkeypatch, status, body, where):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")  # A proxy of the environment never gets the question.
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("H", (Other,), {
        "status": status, "body": body, "where": where}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert launch.ask_health(server.server_port) == {}
    finally:
        server.shutdown()
        server.server_close()


def test_a_free_port_and_a_silent_one():
    assert launch.ask_health(free_port()) is None
    with socket.socket() as quiet:
        quiet.bind(("127.0.0.1", 0))
        quiet.listen()
        assert launch.ask_health(quiet.getsockname()[1], timeout=0.2) == launch.SILENT


# The real thing


def stop(pid: int) -> None:
    os.kill(pid, signal.SIGTERM)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: the test stops the background server with a signal")
def test_open_starts_a_real_server_in_the_background_and_finds_it_again(root, monkeypatch, capsys):
    port, pids, opened = free_port(), [], []

    def popen(command, **kwargs):
        process = subprocess.Popen(command, **kwargs)
        pids.append(process)
        return process

    argv = ["--root", str(root), "--port", str(port)]
    try:
        assert launch.open_main(argv, popen=popen, opener=opened.append) == 0, capsys.readouterr().err
        assert launch.open_main(argv, popen=lambda *a, **k: pytest.fail("a second server"), opener=opened.append) == 0
        assert opened == [f"http://127.0.0.1:{port}/"] * 2
        got = launch.ask_health(port)
        assert got["version"] == __version__ and got["mode"] == "household" and pids[0].poll() is None
        other = root.parent / "other"
        assert init(other, year=2026)["ok"]
        assert launch.open_main(["--root", str(other), "--port", str(port)], opener=opened.append,
                                popen=lambda *a, **k: pytest.fail("started")) == 2
        assert "another books folder" in capsys.readouterr().err
    finally:
        for process in pids:
            stop(process.pid)
            assert process.wait(timeout=60) == 0
    log = (root / ".ingest" / LOG_NAME).read_text(encoding="utf-8")
    assert "started: bookbot" in log and "GET health 200" in log and "stopped" in log and str(root) not in log


NO_TERMINAL = """
import sys, threading
sys.stdout = sys.stderr = None  # As pythonw starts a program.
from bookbot import launch
def started(server):
    port = server.server_port
    def ask():
        health = launch.ask_health(port)
        open(sys.argv[2], "w", encoding="utf-8", newline="\\n").write(repr(health))
        server.shutdown()
    threading.Thread(target=ask, daemon=True).start()
def serve(*args, **kwargs):
    return launch.serve_app(*args, started=started, **kwargs)
sys.exit(launch.fava_main([sys.argv[4], "--no-browser", "--root", sys.argv[1], "--port", sys.argv[3]], serve=serve))
"""


def with_no_terminal(root: Path, out: Path, mode: str, **env: str) -> subprocess.CompletedProcess:
    """Start the server with no standard streams, ask its health one time (into out), and end it."""
    kept = {k: v for k, v in os.environ.items() if k != launch.LOG_ENV}
    return subprocess.run([sys.executable, "-c", NO_TERMINAL, str(root), str(out), str(free_port()), mode], timeout=120,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                          env={**kept, **env})


@pytest.mark.parametrize("asked", [{}, {launch.LOG_ENV: "1"}])
def test_the_read_only_mode_writes_no_log_and_no_other_file(root, tmp_path, asked):
    """From before the start until after the end, each file and each folder of the books stays as it is, with those of
    .git, also when there is no terminal or a log was asked for."""
    def state() -> dict:
        return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}

    before = state()
    done = with_no_terminal(root, tmp_path / "health.txt", "--read-only", **asked)
    assert done.returncode == 0 and done.stdout == done.stderr == "", done.stderr
    assert "'mode': 'read-only'" in (tmp_path / "health.txt").read_text(encoding="utf-8")
    assert state() == before and not (root / ".ingest" / LOG_NAME).exists()


def test_with_no_standard_output_the_server_writes_to_its_log_file(root, tmp_path):
    out = tmp_path / "health.txt"
    done = with_no_terminal(root, out, "--household")
    assert done.returncode == 0 and done.stdout == done.stderr == "", done.stderr
    assert "'app': 'bookbot'" in out.read_text(encoding="utf-8")
    log = (root / ".ingest" / LOG_NAME).read_text(encoding="utf-8")
    assert "started: bookbot" in log and "GET health 200" in log


def started(server) -> None:
    """End the server as soon as it serves."""
    threading.Thread(target=server.shutdown, daemon=True).start()


def test_the_books_open_again_at_once_on_the_same_port(root):
    """The connections of a server that ended stay in the system for a minute. They are no program on the port."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
            server.accept()[0].close()  # The server closes first, as the one of bookbot does.
            assert client.recv(1) == b""
        assert launch.fava_plan(root, port=port, household=True)["port"] != port  # While it runs, it has the port.
        with pytest.raises(launch.LaunchError, match=str(port)):
            launch.fava_plan(root, port=port, household=True, strict_port=True)
    for flags in ({"household": True}, {"read_only": True}, {"strict_port": True}):
        assert launch.fava_plan(root, port=port, **flags)["port"] == port


def test_a_port_that_is_lost_after_the_plan(root, monkeypatch, capsys):
    """Another program takes the port between the look and the bind: the next free one, or an error (--strict-port)."""
    plan = launch.fava_plan(root, port=two_free_ports(), household=True, taken=lambda p: False)
    real, tried = household_wsgi.make_server, []

    def make_server(app):
        tried.append(app.port)
        if len(tried) == 1:
            raise OSError("taken")
        return real(app)

    monkeypatch.setattr(household_wsgi, "make_server", make_server)
    monkeypatch.setattr(household_wsgi, "set_up_log", lambda folder: None)
    with pytest.raises(launch.LaunchError, match=f"{plan['port']} is taken"):
        launch.serve_app(root, plan, plan["port"], strict_port=True)
    tried.clear()

    assert launch.serve_app(root, plan, plan["port"], started=started) == 0
    assert tried[0] == plan["port"] < tried[1]
    assert f"http://127.0.0.1:{tried[1]}/" in capsys.readouterr().out  # The message names the port that it got.


def test_the_start_replaces_the_old_pages_and_ignores_a_lock_variable_of_a_parent(root, monkeypatch):
    from bookbot.dashboards import custom
    from bookbot.write.lock import HELD_ENV

    monkeypatch.setenv(HELD_ENV, "1")  # The server is no child of a writer: it takes the lock itself.
    monkeypatch.setattr(household_wsgi, "set_up_log", lambda folder: None)
    seen = []

    def upgrade(folder, book):
        seen.append((Path(folder), book, HELD_ENV in os.environ))
        return custom.Upgrade("done")

    monkeypatch.setattr(custom, "upgrade_pages", upgrade)

    for mode in ("household", "read_only"):
        plan = launch.fava_plan(root, port=free_port(), taken=lambda p: False, **{mode: True})
        assert launch.serve_app(root, plan, plan["port"], started=started) == 0
    assert seen == [(root, "personal", False)]  # In household mode only: read-only changes no file.


def test_a_job_that_runs_at_the_end_is_not_cut_off(root, monkeypatch, capsys):
    """A request starts the job, in a thread of the server, which is a daemon. The thread of the job is none, and the
    end of the server waits for it (and for its rollback). A job that comes later does not start."""
    from types import SimpleNamespace

    from bookbot.fava.household_actions import Dry, Household, Refusal, Session

    monkeypatch.setattr(household_wsgi, "set_up_log", lambda folder: None)
    working, seen, done = threading.Event(), [], []

    def slow(house, step_id, answer=""):
        thread = threading.current_thread()
        seen.append((thread.name, thread.daemon))
        working.set()
        time.sleep(1)
        done.append(step_id)
        return Dry("digest", ["Nothing."])

    monkeypatch.setattr(Household, "_refresh_dry", slow)
    monkeypatch.setattr(Household, "_bank", lambda house, step_id: (None, SimpleNamespace(
        id=step_id, name="Card", connector="csv")))
    houses, threads = [], []

    def ask(server) -> None:
        port = server.server_port
        page = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        page.request("GET", "/_bookbot/session")
        answer = page.getresponse()
        cookie, csrf = answer.headers["Set-Cookie"].split(";")[0], json.loads(answer.read())["csrf"]
        page.request("POST", "/_bookbot/jobs/refresh", json.dumps({"step": "card"}), {
            "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}", "Cookie": cookie,
            "Sec-Fetch-Site": "same-origin", "X-Bookbot-CSRF": csrf})
        threads.append(page.getresponse().status)
        assert working.wait(60)
        houses.append(server.get_app().house)
        server.shutdown()

    plan = launch.fava_plan(root, port=free_port(), taken=lambda p: False, household=True)
    code = launch.serve_app(root, plan, plan["port"],
                            started=lambda server: threading.Thread(target=ask, args=(server,), daemon=True).start())
    assert code == 0 and threads == [202] and seen == [("bookbot-job", False)]
    assert done == ["card"] and not houses[0].running()  # It was done when the server said that it ended.
    assert "still saves a change" in capsys.readouterr().out
    with pytest.raises(Refusal, match="closing"):
        houses[0]._start(Session("a", "b"), "preview", lambda job: done.append("late"))
    assert done == ["card"]


def test_the_end_waits_for_a_write(root, monkeypatch, capsys):
    """The threads of the server are daemons: with no wait, Python would end in the middle of a write."""
    monkeypatch.setattr(household_wsgi, "set_up_log", lambda folder: None)
    done, real = [], household_wsgi.make_app

    def make_app(*args):
        app = real(*args)
        assert app.house.gate.acquire(blocking=False)  # A write that runs.
        threading.Timer(0.5, lambda: (done.append(1), app.house.gate.release())).start()
        return app

    monkeypatch.setattr(household_wsgi, "make_app", make_app)
    plan = launch.fava_plan(root, port=free_port(), taken=lambda p: False, read_only=True)
    assert launch.serve_app(root, plan, plan["port"], started=started) == 0
    assert done == [1] and "still saves a change" in capsys.readouterr().out


def test_the_command_is_dispatched(root):
    done = subprocess.run([sys.executable, "-m", "bookbot", "open", "--help"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60, check=False)
    assert done.returncode == 0 and "bookbot open" in done.stdout and "--no-browser" in done.stdout
    done = subprocess.run([sys.executable, "-m", "bookbot", "open", "--root", str(root), "--port", "1"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    assert done.returncode == 2 and "from 1024 to 65535" in done.stderr and json.dumps("") not in done.stdout
