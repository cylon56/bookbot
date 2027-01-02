"""The books at sign-in: the task of the Windows Task Scheduler and the LaunchAgent of macOS. Nothing is added without
--no-dry-run. The definitions are checked on each system, and on Windows and macOS with the program that takes them."""

import json
import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from bookbot import launch
from bookbot.ops import OpError
from bookbot.pipeline import schedule
from bookbot.pipeline.ops import ScheduleIn, schedule_render
from bookbot.starter import init

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
BOOKS = "C:\\Users\\Ann & Bo\\my books"
PYTHON = "C:\\Users\\Ann & Bo\\tools\\python.exe"


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "my <books> & more" if sys.platform != "win32" else tmp_path / "my books & more"
    assert init(folder, household=True, year=2026)["ok"]
    return folder


def task(text: str) -> ElementTree.Element:
    return ElementTree.fromstring(text.replace('encoding="UTF-16"', 'encoding="UTF-8"').encode())


def value(tree: ElementTree.Element, path: str) -> str:
    [found] = tree.findall("/".join(f"t:{p}" for p in path.split("/")), NS)
    return found.text or ""


def test_the_task_of_windows_runs_as_the_person_with_no_window_and_one_time():
    argv = launch.sign_in_command(Path(BOOKS), "personal", 5077, "win32", PYTHON)
    tree = task(schedule.windows_sign_in(argv, BOOKS, "PC\\Ann & Bo"))
    for path, wanted in {
        "Principals/Principal/LogonType": "InteractiveToken", "Principals/Principal/RunLevel": "LeastPrivilege",
        "Principals/Principal/UserId": "PC\\Ann & Bo", "Triggers/LogonTrigger/UserId": "PC\\Ann & Bo",
        "Settings/MultipleInstancesPolicy": "IgnoreNew", "Settings/ExecutionTimeLimit": "PT0S",
        "Settings/DisallowStartIfOnBatteries": "false", "Settings/StopIfGoingOnBatteries": "false",
        "Actions/Exec/Command": "C:\\Users\\Ann & Bo\\tools\\pythonw.exe", "Actions/Exec/WorkingDirectory": BOOKS,
    }.items():
        assert value(tree, path) == wanted, path
    assert value(tree, "Actions/Exec/Arguments") == (
        f'-P -m bookbot open --no-browser --strict-port --port 5077 --root "{BOOKS}" --book personal')
    assert len(tree.findall("t:Triggers/*", NS)) == len(tree.findall("t:Actions/*", NS)) == 1
    text = ElementTree.tostring(tree, encoding="unicode")
    assert "HighestAvailable" not in text and "Password" not in text


def test_the_task_refuses_a_program_that_opens_a_window():
    with pytest.raises(ValueError, match="pythonw.exe"):
        schedule.windows_sign_in(["C:\\python.exe", "-V"], BOOKS, "PC\\Ann")


def test_the_agent_of_macos_runs_the_same_command(root):
    argv = launch.sign_in_command(root, "personal", 5078, "darwin")
    got = plistlib.loads(schedule.macos_sign_in(argv, str(root)).encode())
    assert got["ProgramArguments"] == argv and got["RunAtLoad"] is True and got["WorkingDirectory"] == str(root)
    assert argv[1:8] == ["-P", "-m", "bookbot", "open", "--no-browser", "--strict-port", "--port"]
    assert "KeepAlive" not in got and "StartInterval" not in got  # One time, at sign-in.


def test_render_gives_the_definition_and_how_to_add_and_remove_it(root):
    out = schedule_render(ScheduleIn(format="windows", root=str(root), user="PC\\Ann", port=5099))
    assert value(task(out.windows), "Triggers/LogonTrigger/UserId") == "PC\\Ann" and "--port 5099" in out.windows
    assert "schtasks /Create" in out.add[1] and "schtasks /Delete" in out.remove[1] and out.crontab == ""
    assert out.add[0] == "bookbot shortcut --sign-in --no-dry-run" and "Nothing was added" in out.notes[0]
    mac = schedule_render(ScheduleIn(format="macos", root=str(root)))
    assert plistlib.loads(mac.macos.encode())["Label"] == schedule.AGENT and "bootstrap" in mac.add[1]
    with pytest.raises(OpError, match="control character"):
        schedule_render(ScheduleIn(format="windows", root=str(root), user="a\nb"))
    plain = schedule_render(ScheduleIn(root=str(root)))
    assert plain.windows == plain.macos == "" and "--scheduled" in plain.crontab and "--scheduled" in plain.launchd
    assert "--scheduled" in plain.github_actions and "--scheduled" in plain.routine_prompt


def test_a_command_of_the_repo_gets_no_other_word():
    assert schedule.scheduled(["sh", "refresh.sh"]) == ["sh", "refresh.sh"]
    once = schedule.scheduled(["bookbot", "pipeline.execute"])
    assert once == ["bookbot", "pipeline.execute", "--scheduled"] == schedule.scheduled(once)


# bookbot shortcut --sign-in


def shortcut(root, *extra, run=None) -> tuple[int, list]:
    calls = []

    def real(cmd, **more):
        data = Path(cmd[-1]).read_bytes() if "/XML" in cmd else b""
        calls.append((cmd, data))
        return SimpleNamespace(returncode=0) if run is None else run(cmd)

    return launch.shortcut_main(["--sign-in", "--root", str(root), *extra], run=real), calls


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_a_dry_run_is_the_default_and_adds_nothing(root, capsys, platform):
    code, calls = shortcut(root, "--platform", platform)
    said = capsys.readouterr().out
    assert code == 0 and calls == [] and "nothing was added" in said and ("LogonTrigger" in said) is (
        platform == "win32")


def test_linux_says_what_to_do(root, capsys):
    assert shortcut(root, "--platform", "linux")[0] == 2 and "bookbot open --no-browser" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        launch.shortcut_main(["--remove", "--root", str(root)])


def test_the_task_goes_to_schtasks_as_utf_16_and_away_again(root, monkeypatch):
    calls = []

    def run(cmd, **more):
        calls.append((cmd, Path(cmd[-1]).read_bytes() if "/XML" in cmd else b""))
        return SimpleNamespace(returncode=0)

    launch.set_sign_in(root, "personal", 5077, "win32", False, run=run)
    launch.set_sign_in(root, "personal", 5077, "win32", True, run=run)
    (add, data), (gone, _) = calls
    assert add[1:-1] == ["/Create", "/F", "/TN", schedule.TASK, "/XML"] and Path(add[0]).name == "schtasks.exe"
    assert data[:2] in (b"\xff\xfe", b"\xfe\xff") and "<LogonTrigger>" in data.decode("utf-16")
    assert not Path(add[-1]).exists() and gone[1:] == ["/Delete", "/TN", schedule.TASK, "/F"]
    with pytest.raises(launch.LaunchError, match="Nothing was added"):
        launch.set_sign_in(root, "personal", 5077, "win32", False, run=lambda cmd, **m: SimpleNamespace(returncode=1))


def test_the_agent_is_a_file_that_only_bookbot_replaces_and_removes(root, tmp_path):
    good = lambda cmd, **more: SimpleNamespace(returncode=0)  # noqa: E731
    path = tmp_path / "Library/LaunchAgents" / f"{schedule.AGENT}.plist"
    for _ in range(2):  # Again: the old one goes first.
        launch.set_sign_in(root, "personal", 5077, "darwin", False, home=tmp_path, run=good)
        assert plistlib.loads(path.read_bytes())["Label"] == schedule.AGENT
    launch.set_sign_in(root, "personal", 5077, "darwin", True, home=tmp_path, run=good)
    assert not path.exists()
    with pytest.raises(launch.LaunchError, match="not there"):
        launch.set_sign_in(root, "personal", 5077, "darwin", True, home=tmp_path, run=good)
    path.write_text("mine", encoding="utf-8", newline="\n")
    for remove in (True, False):
        with pytest.raises(launch.LaunchError, match="not a file that bookbot wrote"):
            launch.set_sign_in(root, "personal", 5077, "darwin", remove, home=tmp_path, run=good)
    assert path.read_text(encoding="utf-8") == "mine"
    path.unlink()
    with pytest.raises(launch.LaunchError, match="Nothing was added"):
        launch.set_sign_in(root, "personal", 5077, "darwin", False, home=tmp_path,
                           run=lambda cmd, **more: SimpleNamespace(returncode=1))
    assert not path.exists()


def test_the_system_takes_the_definition(root, tmp_path):
    """On Windows, schtasks takes the task and gives it back. On macOS, plutil reads the agent."""
    if sys.platform == "win32":
        name = f"{schedule.TASK} test"
        file = tmp_path / "task.xml"
        file.write_bytes(launch.sign_in_text(root, "personal", 5077, "win32").encode("utf-16"))
        made = subprocess.run(["schtasks", "/Create", "/F", "/TN", name, "/XML", str(file)], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
        try:
            assert made.returncode == 0, made.stderr
            shown = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=60, check=True).stdout
            assert "IgnoreNew" in shown and "pythonw.exe" in shown and "HighestAvailable" not in shown
        finally:
            subprocess.run(["schtasks", "/Delete", "/TN", name, "/F"], capture_output=True, timeout=60, check=False)
    elif sys.platform == "darwin":
        file = tmp_path / "agent.plist"
        file.write_text(launch.sign_in_text(root, "personal", 5077, "darwin"), encoding="utf-8", newline="\n")
        assert subprocess.run(["plutil", "-lint", str(file)], capture_output=True, timeout=60,
                              check=False).returncode == 0
    else:
        with pytest.raises(launch.LaunchError):
            launch.platform_of("freebsd")


def test_open_takes_the_strict_port_of_the_definition(capsys):
    with pytest.raises(SystemExit) as e:
        launch.open_main(["--help"])
    assert e.value.code == 0 and "--strict-port" in capsys.readouterr().out


def test_json_of_the_sign_in(root, capsys):
    assert shortcut(root, "--platform", "win32", "--json")[0] == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["dry_run"] and "pythonw.exe" in out["text"]


def test_windows_task_xml_for_headless_pipeline_execute(root):
    (root / "sources.yaml").write_text("pipeline: {run_at: '06:30'}\nsteps:\n  - {id: a, run: [echo, ok]}\n",
                                       encoding="utf-8", newline="\n")
    out = schedule_render(ScheduleIn(root=str(root), user="PC\\Alice"))
    assert out.windows_task
    tree = task(out.windows_task)
    assert value(tree, "Triggers/CalendarTrigger/StartBoundary") == "2026-01-01T06:30:00"
    assert value(tree, "Triggers/CalendarTrigger/ScheduleByDay/DaysInterval") == "1"
    assert value(tree, "Principals/Principal/UserId") == "PC\\Alice"
    assert value(tree, "Principals/Principal/LogonType") == "InteractiveToken"
    assert value(tree, "Principals/Principal/RunLevel") == "LeastPrivilege"
    assert value(tree, "Settings/Hidden") == "true"
    assert value(tree, "Actions/Exec/Command") == "bookbot"
    assert value(tree, "Actions/Exec/Arguments") == "pipeline.execute --no-dry-run --commit --scheduled"
