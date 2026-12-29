"""The setup guide and the setup script say commands that work: each command of the guide is read by the parser that it
goes to, and scripts/windows/setup-bookbot.cmd keeps the rules of a file that Windows runs with LF line ends."""

import argparse
import re
import shlex
import sys
from pathlib import Path

import pytest

import bookbot
from bookbot import __main__, catalog
from bookbot.starter import init

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs/setup-with-claude.md"
DEMO = ROOT / "docs/demo-household.md"
SCRIPT = ROOT / "scripts/windows/setup-bookbot.cmd"
FENCE = re.compile(r"^ *```(\w*)\n(.*?)^ *```$", re.M | re.S)


class Read(BaseException):
    """A parser took all the words of a command. No Exception: `bookbot` turns each one of those into a JSON line."""


def commands(text: str) -> list[list[str]]:
    """The words of each bookbot command in the shell blocks of a page, and of each one with its full path in a
    sentence. A placeholder (<name>) is a word."""
    lines = []
    for kind, block in FENCE.findall(text):
        if kind in ("", "sh", "powershell"):
            lines += re.sub(r"\\\n\s*", " ", block).splitlines()
    lines += [x.replace("\n", " ") for x in re.findall(r"`(~/\.local/bin/bookbot [^`]+)`", text)]
    out = []
    for line in lines:
        for part in re.split(r"&&|;", line):
            try:
                words = shlex.split(re.sub(r"<[^>]+>", "x", part.replace("\\", "/")), comments=True)
            except ValueError:
                continue
            words = words[1:] if words[:1] in (["!"], ["&"]) else words
            if words and words[0].rpartition("/")[2] in ("bookbot", "bookbot.exe"):
                out.append(words[1:])
    return out


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    folder = tmp_path_factory.mktemp("guide") / "books"
    assert init(folder, household=True, year=2026)["ok"]
    return folder


@pytest.fixture
def parsed(monkeypatch, books):
    """Run a command up to the end of its parser: the words that it got."""
    real = argparse.ArgumentParser.parse_args

    def parse_args(self, args=None, namespace=None):
        raise Read(real(self, args, namespace))

    monkeypatch.chdir(books)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_args)
    monkeypatch.setattr(catalog, "load_operations", lambda root=None: [])

    def run(words: list[str]) -> argparse.Namespace | None:
        if words in (["--version"], ["help"], ["--help"]):
            return None
        monkeypatch.setattr(sys, "argv", ["bookbot", *words])
        try:
            code = __main__.main()
        except Read as e:
            return e.args[0]
        raise AssertionError(f"no parser read it (exit {code})")

    return run


@pytest.mark.parametrize("words", sorted({tuple(c) for page in (GUIDE, DEMO) for c in commands(
    page.read_text(encoding="utf-8"))}), ids=" ".join)
def test_each_command_of_the_guide_is_one_that_bookbot_takes(parsed, words, capsys):
    try:
        parsed(list(words))
    except SystemExit:
        pytest.fail(capsys.readouterr().err[-300:])


def test_a_wrong_command_is_found(parsed, capsys):
    for words in (["open", "--no-such"], ["init"], ["shortcut", "--root"], ["check.all", "--rot", "x"]):
        with pytest.raises(SystemExit):
            parsed(words)
    assert commands("```sh\ncd ~/x && ~/.local/bin/bookbot open --root ~/x  # a note\n! bookbot doctor\n```\n") == [
        ["open", "--root", "~/x"], ["doctor"]]
    assert commands('```powershell\n& "$HOME\\.local\\bin\\bookbot.exe" check.all\n```\n') == [["check.all"]]


def section(title: str) -> str:
    text = GUIDE.read_text(encoding="utf-8")
    [body] = re.findall(rf"^## {re.escape(title)}\n(.*?)(?=^## )", text, re.M | re.S)
    return body


def test_the_demo_of_step_3_is_a_household_that_opens_in_the_browser(parsed):
    done = commands(section("Step 3. The demo"))
    assert done[0] == ["init", "~/bookbot-demo", "--household", "--demo"]
    first = [c[0] for c in done]
    assert first.index("init") < first.index("check.all") < first.index("open")
    got = parsed(done[0])
    assert got.household and got.demo


def test_the_section_about_the_desktop_app_on_windows_says_what_it_must():
    text = section("Claude Desktop App on Windows")
    flat = " ".join(text.split())
    for word in ("MSIX", "%APPDATA%", "UV_PYTHON_INSTALL_DIR", "UV_TOOL_DIR", "Terminal panel", "SmartScreen",
                 "More info", "Run anyway", "A Run button is not an answer", "Verify after every step",
                 "never into the chat", "Data & Connections"):
        assert word in flat, word
    for name in ("UV_PYTHON_INSTALL_DIR", "UV_TOOL_DIR"):
        [value] = re.findall(rf'\$env:{name} = "([^"]+)"', text)
        assert value.startswith("$HOME\\.bookbot\\") and "AppData" not in value
    order = [flat.index(x) for x in ("the books first (step 5)", "then `bookbot open`", "then the page **Data",
                                     "make the token at SimpleFIN")]
    assert order == sorted(order)
    assert f"/bookbot/v{bookbot.__version__}/scripts/windows/setup-bookbot.cmd" in text


def test_no_command_of_the_guide_has_a_token_in_it():
    for words in commands(GUIDE.read_text(encoding="utf-8")):
        assert not (words[0] == "simplefin.claim" and any("token" in w.lower() for w in words[1:])), words


# scripts/windows/setup-bookbot.cmd


def test_the_script_has_lf_line_ends_and_nothing_that_needs_a_label():
    data = SCRIPT.read_bytes()
    assert b"\r" not in data and data.endswith(b"\n") and data.isascii()
    text = data.decode("ascii")
    assert not re.search(r"goto|^\s*:|call\s+:", text, re.I | re.M)  # Windows finds no label in a file with LF.
    assert text.startswith("@echo off\n") and text.count("(") == text.count(")")
    assert max(map(len, text.splitlines())) <= 120


def lines() -> list[str]:
    return [x for x in SCRIPT.read_text(encoding="utf-8").splitlines() if x and not x.startswith("rem")]


def test_the_script_installs_the_pinned_release_with_no_administrator():
    text = "\n".join(lines())
    assert f'set "BOOKBOT_VERSION={bookbot.__version__}"' in text
    assert "@ git+https://github.com/cylon56/bookbot@v%BOOKBOT_VERSION%" in text and "--python 3.13" in text
    assert "--scope user" in text and "winget install --id Git.Git" in text and "--id astral-sh.uv" in text
    assert not re.search(r"runas|net session|--scope machine|setx|reg add|powershell|curl|http://", text, re.I)
    for name in ("UV_PYTHON_INSTALL_DIR", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR"):
        [value] = re.findall(rf'set "{name}=([^"]+)"', text)
        assert value.startswith("%USERPROFILE%\\") and "AppData" not in value


def outside_quotes(line: str) -> str:
    """The parts of a line that cmd reads outside of quotes: there, an & in the value of a variable ends the command."""
    return "".join(line.split('"')[::2])


def test_the_script_has_each_path_in_quotes():
    """A user folder can have an & in its name, for example C:\\Users\\R&D."""
    assert outside_quotes('echo in %DEMO%. "%PATH%" x') == "echo in %DEMO%.  x"
    plain = {"BOOKBOT_VERSION", "TAKE", "PARTS"}  # What this file sets, with no other variable in it.
    for name in plain:
        [value] = re.findall(rf'^set "{name}=([^"]*)"$', "\n".join(lines()), re.M)
        assert re.fullmatch(r"[\w. ,-]+", value), name
    for line in lines():
        assert line.count('"') % 2 == 0, line
        assert set(re.findall(r"%([^%\s]+)%", outside_quotes(line))) <= plain, line
    assert any('in "%DEMO%"' in x for x in lines())


def test_the_script_stops_at_the_first_error_and_can_run_two_times():
    code = lines()
    stops = [x for x in code if "exit /b 1" in x]
    assert len(stops) == 6 and all(re.search(r"\(echo [A-Za-z ]+.* & pause & exit /b 1\)$", x) for x in stops)
    assert code[-1] == "exit /b 0"
    order = [next(i for i, x in enumerate(code) if word in x) for word in (
        "winget install --id Git.Git", "winget install --id astral-sh.uv", "uv tool install", " init ", " open ")]
    assert order == sorted(order)
    for word, unless in (("winget install --id Git", "where git"), ("winget install --id astral", "where uv"),
                         ("uv tool install", "if not defined HAVE"), (" init \"%DEMO%\" --household", "if not exist"),
                         (" add -A", "rev-parse"), (" commit ", "rev-parse")):
        [line] = [x for x in code if word in x]
        assert unless in line.split(word)[0], word  # It is left out when it was done already.


def test_the_bookbot_commands_of_the_script_are_ones_that_bookbot_takes(parsed):
    done = [shlex.split(m.replace("\\", "/")) for x in lines() for m in re.findall(
        r'"%BOOKBOT%"((?: (?:"[^"]*"|[^ "|>&(]+))+)', x)]
    assert ["init", "%DEMO%", "--household", "--demo"] in done and ["open", "--root", "%DEMO%"] in done
    for words in done:
        parsed([w for w in words if w != "2"])
