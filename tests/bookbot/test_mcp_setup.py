"""`bookbot mcp setup`: the config of an MCP client, in a temporary HOME. A dry run by default."""

import json
import os
import stat
from pathlib import Path

import pytest

from bookbot import config, posix
from bookbot.connectors import secrets
from bookbot.mcp import setup
from bookbot.mcp.cli import main as mcp_cli
from bookbot.starter import init

CMD = "/opt/bookbot/bin/bookbot-mcp"


@pytest.fixture
def books(tmp_path, monkeypatch):
    """A new repo from bookbot init, and a HOME of its own. The keychain has the token."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # The host does not leak in: a WSL host would refuse Claude Desktop, and a Windows host has its own APPDATA.
    monkeypatch.setattr(posix, "wsl", lambda *a, **kw: False)
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    root = tmp_path / "books"
    assert init(root, year=2026)["ok"]
    monkeypatch.setattr(secrets, "resolve", lambda ref, **kw: "bbt_x_y")
    return root.resolve(), home


def cli(root, *args):
    return mcp_cli(["setup", "--root", str(root), "--command", CMD, *args])


def files(folder: Path) -> dict:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_a_dry_run_writes_nothing_and_shows_the_diff(books, capsys):
    root, home = books
    before = files(root), files(home)
    assert cli(root, "--client", "claude-code") == 0
    out = capsys.readouterr().out
    assert (files(root), files(home)) == before
    assert "a dry run, nothing changed" in out and f'+      "command": "{CMD}"' in out
    assert "--no-dry-run" in out and "bbt_x_y" not in out
    assert cli(root, "--client", "claude-desktop") == 0
    assert (files(root), files(home)) == before


def test_claude_code_project_scope(books, capsys):
    root, home = books
    (root / ".claude" / "settings.local.json").write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]},
                                                                       "disabledMcpjsonServers": ["books"]}))
    assert cli(root, "--client", "claude-code", "--no-dry-run") == 0
    out = capsys.readouterr().out
    assert "Quit Claude Code" in out
    server = json.loads((root / ".mcp.json").read_text())["mcpServers"]["books"]
    assert server == {"type": "stdio", "command": CMD, "args": ["--root", "."]}  # No env, no token.
    local = json.loads((root / ".claude" / "settings.local.json").read_text())
    assert local == {"permissions": {"allow": ["Bash(ls)"]}, "enabledMcpjsonServers": ["books"]}
    backups = sorted(p.name for p in (root / ".claude").glob("settings.local.json.bookbot-backup-*"))
    assert len(backups) == 1
    assert stat.S_IMODE(os.stat(root / ".claude" / backups[0]).st_mode) == 0o600
    assert not (home / ".claude.json").exists()
    # A second run changes nothing.
    assert cli(root, "--client", "claude-code", "--no-dry-run", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert [c["changed"] for c in out["changes"]] == [False, False] and out["backups"] == []


def test_claude_code_local_scope_keeps_the_rest_of_claude_json(books, capsys):
    root, home = books
    other = {"numStartups": 3, "projects": {"/elsewhere": {"mcpServers": {"x": {"command": "x"}}},
                                            str(root): {"allowedTools": ["a"]}}}
    (home / ".claude.json").write_text(json.dumps(other))
    os.chmod(home / ".claude.json", 0o600)
    assert cli(root, "--client", "claude-code", "--scope", "local", "--no-dry-run") == 0
    doc = json.loads((home / ".claude.json").read_text())
    assert doc["numStartups"] == 3 and doc["projects"]["/elsewhere"] == other["projects"]["/elsewhere"]
    assert doc["projects"][str(root)]["allowedTools"] == ["a"]
    assert doc["projects"][str(root)]["mcpServers"]["bookbot"] == {
        "type": "stdio", "command": CMD, "args": ["--root", str(root)], "env": {}}
    assert stat.S_IMODE(os.stat(home / ".claude.json").st_mode) == 0o600
    assert json.loads((root / ".claude" / "settings.local.json").read_text()) == {"disabledMcpjsonServers": ["books"]}
    assert len(list(home.glob(".claude.json.bookbot-backup-*"))) == 1
    assert "/mcp shows `bookbot`" in capsys.readouterr().out


@pytest.mark.parametrize("platform,rel", [("darwin", "Library/Application Support/Claude/claude_desktop_config.json"),
                                          ("linux", ".config/Claude/claude_desktop_config.json")])
def test_claude_desktop_merges_its_config(books, platform, rel):
    root, home = books
    path = home / rel
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"mcpServers": {"other": {"command": "o"}}, "globalShortcut": "x"}))
    out = setup.run(root, "claude-desktop", dry_run=False, home=home, command=CMD) if platform == setup.sys.platform \
        else None
    changes = setup.plan(root, "claude-desktop", home=home, command=CMD, platform=platform, read_only=True)
    after = changes[0].after
    assert changes[0].path == path and after["globalShortcut"] == "x" and after["mcpServers"]["other"] == {"command": "o"}
    assert after["mcpServers"]["bookbot"] == {"command": CMD, "args": ["--root", str(root), "--read-only"]}
    if out is not None:
        assert json.loads(path.read_text())["mcpServers"]["bookbot"]["args"] == ["--root", str(root)]
        assert out["backups"] and "Cmd-Q" in out["next"]


def test_a_broken_config_is_not_touched(books, capsys):
    root, home = books
    (home / ".claude.json").write_text("{not json")
    assert cli(root, "--client", "claude-code", "--scope", "local", "--no-dry-run") == 2
    assert "cannot read" in capsys.readouterr().out and (home / ".claude.json").read_text() == "{not json"
    assert not (root / ".claude" / "settings.local.json").exists()


def test_it_says_when_the_token_is_not_there(books, monkeypatch, capsys):
    root, _ = books

    def missing(ref, **kw):
        raise secrets.SecretError("no secret")

    monkeypatch.setattr(secrets, "resolve", missing)
    assert cli(root, "--client", "claude-code", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["token"] == "keychain:bookbot-mcp" and "mint --name laptop --keychain" in out["token_note"]


def test_with_no_token_reference_the_env_of_the_project_server_stays(books, capsys):
    root, _ = books
    text = (root / "books.yaml").read_text().replace("  token: keychain:bookbot-mcp", "")
    (root / "books.yaml").write_text(text)
    config._load.cache_clear()  # load_books keeps each books.yaml that it read.
    mcp = json.loads((root / ".mcp.json").read_text())
    mcp["mcpServers"]["books"]["env"] = {"BOOKBOT_MCP_TOKEN": "${BOOKBOT_MCP_TOKEN}"}
    (root / ".mcp.json").write_text(json.dumps(mcp))
    assert cli(root, "--client", "claude-code", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["server"]["env"] == {"BOOKBOT_MCP_TOKEN": "${BOOKBOT_MCP_TOKEN}"} and "no `mcp.token`" in out["token_note"]


def test_outside_a_books_folder(tmp_path, capsys):
    assert mcp_cli(["setup", "--client", "claude-code", "--root", str(tmp_path)]) == 2
    assert "no books.yaml" in capsys.readouterr().out


def test_the_project_scope_says_not_to_commit_the_machine_path_of_mcp_json(books, capsys):
    """.mcp.json is a file of the repo, and the project scope puts the full path of this machine in it."""
    import subprocess

    root, home = books
    out = setup.run(root, "claude-code", command=CMD)
    assert out["commit_note"].startswith("After this, .mcp.json has the full path of bookbot-mcp on this machine. "
                                         "Do not commit that change")
    assert "--scope local" in out["commit_note"]
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", ".mcp.json"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    out = setup.run(root, "claude-code", command=CMD)
    assert out["commit_note"].startswith(".mcp.json is in git. ") and "Keep the version in git" in out["commit_note"]
    assert "Note: .mcp.json is in git." in setup.text(out)
    assert setup.run(root, "claude-code", "local", command=CMD, home=home)["commit_note"] == ""
    assert setup.run(root, "claude-desktop", command=CMD, home=home)["commit_note"] == ""
    assert cli(root, "--client", "claude-code", "--no-dry-run") == 0
    capsys.readouterr()
    assert setup.run(root, "claude-code", command=CMD)["commit_note"] == ""  # Written: no change, no note.


def test_opencode_gets_the_server_in_the_form_that_opencode_writes(books, capsys):
    """`opencode mcp add books -- <cmd> --root .` (OpenCode 2.4) writes mcp.servers.books, a local server with the
    command as one list. setup writes the same, and keeps the rest of opencode.json."""
    root, _ = books
    (root / "opencode.json").write_text(json.dumps({"model": "ollama/gpt-oss:20b"}))
    before = files(root)
    assert cli(root, "--client", "opencode") == 0
    assert files(root) == before  # a dry run
    assert cli(root, "--client", "opencode", "--no-dry-run") == 0
    doc = json.loads((root / "opencode.json").read_text())
    assert doc["model"] == "ollama/gpt-oss:20b"
    assert doc["mcp"]["servers"]["books"] == {"type": "local", "command": [CMD, "--root", "."]}
    assert "opencode.json" in capsys.readouterr().out


def test_opencode_jsonc_is_not_rewritten(books, capsys):
    root, _ = books
    (root / "opencode.jsonc").write_text('{\n  // mine\n  "model": "x"\n}\n')
    before = files(root)
    assert cli(root, "--client", "opencode", "--no-dry-run") == 2
    assert files(root) == before
    assert "by hand" in capsys.readouterr().out


def test_generic_writes_nothing_and_gives_the_entry(books, capsys):
    root, home = books
    before, before_home = files(root), files(home)
    assert cli(root, "--client", "generic", "--json") == 0
    out = json.loads(capsys.readouterr().out)
    assert files(root) == before and files(home) == before_home
    assert out["server"] == {"command": CMD, "args": ["--root", str(root)]}
    assert json.loads(out["snippet"]) == {"mcpServers": {"books": out["server"]}}
    assert "token" not in json.dumps(out["server"]).lower()


# Windows and WSL


def test_claude_desktop_on_windows_uses_appdata(tmp_path):
    appdata = tmp_path / "AppData" / "Roaming"
    path = setup.desktop_config(tmp_path, "win32", environ={"APPDATA": str(appdata)})
    assert path == appdata / "Claude" / "claude_desktop_config.json"
    fallback = setup.desktop_config(tmp_path, "win32", environ={})
    assert fallback == tmp_path / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"


def test_claude_desktop_plan_on_windows_writes_the_appdata_config(books):
    root, home = books
    changes = setup.plan(root, "claude-desktop", home=home, command=CMD, platform="win32")
    assert changes[0].path == home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    assert changes[0].after["mcpServers"]["bookbot"]["args"] == ["--root", str(root)]


def test_setup_on_native_windows_has_no_wsl_caveat_for_tokens(books):
    """Native Windows has the token store, its lock and the Credential Manager: no note sends the owner to WSL."""
    root, home = books
    out = setup.run(root, "claude-desktop", home=home, command=CMD, platform="win32")
    assert out["platform_note"] == "" and "WSL" not in setup.text(out)
    assert "%APPDATA%" in setup.run(root, "claude-desktop", home=home, command=CMD, dry_run=False,
                                    platform="win32")["next"]
    assert setup.run(root, "claude-desktop", home=home, command=CMD, platform="darwin")["platform_note"] == ""


@pytest.mark.parametrize("environ,version", [({"WSL_DISTRO_NAME": "Ubuntu"}, ""),
                                             ({}, "Linux version 5.15.153.1-microsoft-standard-WSL2")])
def test_claude_desktop_in_wsl_is_refused_with_what_to_do(tmp_path, environ, version):
    proc = tmp_path / "version"
    proc.write_text(version, encoding="utf-8")
    from bookbot import posix

    assert posix.wsl(environ, proc_version=str(proc))
    with pytest.raises(ValueError, match="WSL") as e:
        setup.desktop_config(tmp_path, "linux", environ=environ, in_wsl=posix.wsl(environ, proc_version=str(proc)))
    assert isinstance(e.value, setup.SetupError) and "--client claude-code" in str(e.value)
    assert not (tmp_path / ".config").exists()


def test_plain_linux_is_not_wsl(tmp_path):
    from bookbot import posix

    proc = tmp_path / "version"
    proc.write_text("Linux version 6.8.0-45-generic (buildd@lcy02-amd64)", encoding="utf-8")
    assert not posix.wsl({}, proc_version=str(proc))
    assert not posix.wsl({}, proc_version=str(tmp_path / "missing"))
    path = setup.desktop_config(tmp_path, "linux", environ={}, in_wsl=False)
    assert path == tmp_path / ".config" / "Claude" / "claude_desktop_config.json"


def test_claude_desktop_plan_in_wsl_is_refused_and_writes_nothing(books, monkeypatch):
    root, home = books
    monkeypatch.setattr(posix, "wsl", lambda *a, **kw: True)
    before = files(home)
    with pytest.raises(setup.SetupError, match="Claude Desktop runs on the Windows side"):
        setup.plan(root, "claude-desktop", home=home, command=CMD, platform="linux")
    assert files(home) == before


def test_server_command_finds_the_exe_next_to_python_on_windows(tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    (scripts / "python.exe").write_text("", encoding="utf-8")
    (scripts / "bookbot-mcp.exe").write_text("", encoding="utf-8")
    found = setup.server_command(executable=str(scripts / "python.exe"), platform="win32", which=lambda name: None)
    assert found == str(scripts / "bookbot-mcp.exe")


def test_server_command_prefers_the_one_on_the_path_of_this_install(tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    (scripts / "bookbot-mcp.exe").write_text("", encoding="utf-8")
    found = setup.server_command(executable=str(scripts / "python.exe"), platform="win32",
                                 which=lambda name: str(scripts / "bookbot-mcp.exe"))
    assert found == str((scripts / "bookbot-mcp.exe").absolute())
    with pytest.raises(setup.SetupError, match="cannot find"):
        setup.server_command(executable=str(tmp_path / "empty" / "python.exe"), platform="win32",
                             which=lambda name: None)


def test_a_client_config_with_a_bom_is_read_and_written_without_one(tmp_path):
    path = tmp_path / "c.json"
    path.write_bytes(b'\xef\xbb\xbf{"a": 1}')
    before = setup._read(path)
    assert before == {"a": 1}
    setup._write(setup.Change(path, before, {"a": 2}), "t")
    assert path.read_bytes() == b'{\n  "a": 2\n}\n'


@pytest.mark.parametrize("step", ["mkstemp", "replace"])
def test_a_write_that_fails_leaves_the_old_file_and_no_copy(tmp_path, monkeypatch, step):
    path = tmp_path / "c.json"
    path.write_bytes(b'{"a": 1}')

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(setup.tempfile if step == "mkstemp" else setup._platform, step, fail)
    with pytest.raises(OSError, match="disk full"):
        setup._write(setup.Change(path, {"a": 1}, {"a": 2}), "t")
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"] and path.read_bytes() == b'{"a": 1}'


def test_the_setup_works_with_no_git(tmp_path, monkeypatch):
    from bookbot.mcp import setup

    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path))
    assert setup.in_git(tmp_path / ".mcp.json") is False
