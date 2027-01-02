"""`bookbot doctor`: plain checks of the machine and the books. It reads only."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from bookbot import config, doctor
from bookbot.connectors import secrets
from bookbot.mcp import auth
from bookbot.mcp.server import settings_for
from bookbot.starter import init


@pytest.fixture
def books(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("BOOKBOT_MCP_TOKEN", raising=False)
    root = tmp_path / "books"
    assert init(root, year=2026)["ok"]
    return root.resolve(), home


def by_check(out):
    return {r["check"]: r for r in out["checks"]}


def files(folder):
    return {str(p): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_a_new_repo_with_no_token_says_how_to_make_one(books, monkeypatch):
    root, home = books

    def missing(ref, **kw):
        raise secrets.SecretError("no secret")

    monkeypatch.setattr(secrets, "resolve", missing)
    before = files(root), files(home)
    out = doctor.run(root)
    assert (files(root), files(home)) == before  # It reads only.
    rows = by_check(out)
    assert not out["ok"] and rows["mcp token"]["status"] == "fail"
    assert "mint --name laptop --keychain" in rows["mcp token"]["fix"]
    assert rows["books"]["status"] == "ok" and rows["books.yaml"]["status"] == "ok"
    assert rows["version"]["status"] == "info" and "--online" in rows["version"]["detail"]
    assert rows["client"]["status"] == "ok" and "project, .mcp.json" in rows["client"]["detail"]


def test_a_token_that_ends_soon_is_a_warning(books, monkeypatch):
    root, _ = books
    _, settings = settings_for(root)
    _, token = auth.mint(settings, "laptop", days=3)
    monkeypatch.setattr(secrets, "resolve", lambda ref, **kw: token)
    row = by_check(doctor.run(root))["mcp token"]
    assert row["status"] == "warn" and "from keychain:bookbot-mcp is good" in row["detail"]
    assert "ends in" in row["fix"]
    _, token = auth.mint(settings, "laptop", days=90)
    out = doctor.run(root)
    assert by_check(out)["mcp token"]["status"] == "ok"
    auth.revoke(settings, token.split("_")[1])
    assert "revoked" in by_check(doctor.run(root))["mcp token"]["detail"]


def test_a_broken_lock_fails(books):
    root, _ = books
    year = root / "books/personal/years/2026.beancount"
    year.write_text(year.read_text() + "\n2026-01-01 open Assets:X USD\n2026-01-01 open Assets:X USD\n")
    row = by_check(doctor.run(root))["books"]
    assert row["status"] == "fail" and "check.all" in row["fix"]


def test_no_client_says_to_run_setup(books):
    root, _ = books
    (root / ".mcp.json").unlink()
    row = by_check(doctor.run(root))["client"]
    assert row["status"] == "warn" and "bookbot mcp setup --client claude-code" in row["fix"]


def test_outside_a_books_folder_it_checks_the_machine(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    out = doctor.run(None)
    rows = by_check(out)
    assert rows["books.yaml"]["status"] == "info" and "client" not in rows and out["root"] == ""


def test_each_row_says_what_to_do():
    assert doctor.python_row((3, 10, 1)).status == "fail"
    assert doctor.python_row((3, 11, 4)).status == "fail"
    assert doctor.python_row((3, 11, 5)).status == "ok"
    assert doctor.python_row((3, 16, 0)).status == "warn"
    assert doctor.python_row((3, 13, 2)).status == "ok"
    assert doctor.git_row(which=lambda name: None).status == "fail"
    assert "xcode-select --install" in doctor.git_row(which=lambda name: None, platform="darwin").fix
    newer = doctor.version_row(True, latest=lambda: "99.0.0")
    assert newer.status == "warn" and "@v99.0.0" in newer.fix
    # The upgrade line keeps fava, bean-check and bean-query: `uv tool install --force` drops what it does not name.
    assert "--with-executables-from beancount,beanquery,fava" in newer.fix



@pytest.mark.parametrize("uv_here", [True, False])
def test_the_path_row_says_update_shell_when_uv_came_from_elsewhere(tmp_path, monkeypatch, uv_here):
    """The uv installer (uv in ~/.local/bin) adds the folder for new windows. uv from Homebrew does not."""
    monkeypatch.setenv("HOME", str(tmp_path))
    local = tmp_path / ".local" / "bin"
    local.mkdir(parents=True)
    (local / "bookbot").write_text("")
    if uv_here:
        (local / "uv").write_text("")
    row = doctor.path_row({"PATH": "/usr/bin:/bin"})
    assert row.status == "warn" and "uv tool update-shell" in row.fix and f"{local}/bookbot" in row.fix
    assert row.fix.startswith("Open a new Terminal window" if uv_here else "Run `uv tool update-shell` once")
    assert doctor.path_row({"PATH": str(local)}).status == "ok"
def test_doctor_is_offline_by_default_and_says_when_it_could_not_check(tmp_path, monkeypatch):
    """By default doctor makes no network call. The live test said "the newest release is 0.3.0" for an unreleased
    0.5.0 (the public repo had no newer tag): it now says that the version is not released yet."""
    from bookbot import __version__

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    asked = []
    monkeypatch.setattr(doctor, "newest_tag", lambda *a, **k: asked.append(1) or "0.0.1")
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=10: (asked.append(cmd), (0, ""))[1])
    row = doctor.version_row(latest=lambda: asked.append(1) or "9.9.9")
    assert asked == [] and row.status == "info" and "not checked" in row.detail and "--online" in row.detail
    out = doctor.run(None)
    assert not any("ls-remote" in str(c) for c in asked)
    assert {r["check"]: r for r in out["checks"]}["version"]["detail"] == row.detail
    gone = doctor.version_row(True, latest=lambda: "")
    assert gone.status == "info" and "could not check the newest release" in gone.detail
    older = doctor.version_row(True, latest=lambda: "0.3.0")
    assert older.status == "info" and older.detail == f"bookbot {__version__}: not released yet (the newest release " \
        "tag is v0.3.0)" and "the newest release is" not in older.detail
    assert doctor.version_row(True, latest=lambda: __version__).status == "ok"


def test_the_command(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    done = subprocess.run([sys.executable, "-m", "bookbot", "doctor", "--json", "--root", str(tmp_path)],
                          capture_output=True, text=True, check=False, timeout=120, cwd=tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout)["checks"][0]["check"] == "python"
    done = subprocess.run([sys.executable, "-m", "bookbot", "--version"], capture_output=True, text=True, check=True)
    assert done.stdout.startswith("bookbot ")


# A repo with its own MCP server


def own_server(root, *, flag=True, ref="keychain:my-books/MY_TOKEN"):
    text = (root / "books.yaml").read_text()
    text = text.replace("  token: keychain:bookbot-mcp", f"  token: {ref}" if ref else "")
    if flag:
        text = text.replace("mcp:\n", "mcp:\n  server: own\n")
    (root / "books.yaml").write_text(text)
    config._load.cache_clear()  # init loaded the old books.yaml.
    (root / "scripts").mkdir()
    (root / "scripts/mcp-books.sh").write_text("#!/bin/sh\nexec python -m mybooks.mcp.server\n")
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"my-books": {
        "type": "stdio", "command": "bash", "args": ["scripts/mcp-books.sh"]}}}))


def test_a_client_that_starts_a_server_of_the_repo_is_fine(books, monkeypatch):
    """A repo server (bash scripts/mcp-books.sh) is not bookbot-mcp. doctor said "no MCP client starts the server"."""
    root, _ = books
    own_server(root, flag=False)
    row = by_check(doctor.run(root))["client"]
    assert row["status"] == "ok", row
    assert row["detail"] == "Claude Code (project, .mcp.json: my-books): the repo's own server: bash scripts/mcp-books.sh"
    # A module of the repo is the repo's server too; a server of another package is not.
    (root / "mybooks").mkdir()
    module = {"command": "uv", "args": ["run", "python", "-m", "mybooks.mcp.server"]}
    other = {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]}
    assert doctor._of_repo(module, root) and not doctor._of_repo(other, root)
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"github": other}}))
    row = by_check(doctor.run(root))["client"]
    assert row["status"] == "warn" and row["detail"] == "no MCP client starts the server of these books"


def test_mcp_server_own_names_each_server_of_the_repo_and_its_token_reference(books, monkeypatch):
    root, _ = books
    own_server(root)
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"my-books": {"command": "sh", "args": ["-c", "x"]}}}))
    _, settings = settings_for(root)
    _, token = auth.mint(settings, "laptop", days=90)
    asked = []

    def resolve(ref, **kw):
        asked.append(ref)
        return token

    monkeypatch.setattr(secrets, "resolve", resolve)
    monkeypatch.setenv("BOOKBOT_MCP_TOKEN", "books_bad_token")  # Read by bookbot-mcp only, not by the repo server.
    out = doctor.run(root)
    rows = by_check(out)
    assert rows["client"]["status"] == "ok" and "the repo's own server: sh -c x" in rows["client"]["detail"]
    assert rows["mcp token"]["status"] == "ok" and "from keychain:my-books/MY_TOKEN is good" in rows["mcp token"][
        "detail"]
    assert asked == ["keychain:my-books/MY_TOKEN"]
    (root / ".mcp.json").unlink()
    row = by_check(doctor.run(root))["client"]
    assert row["status"] == "warn" and "the repo's own server" in row["detail"] and "your server" in row["fix"]


def test_a_repo_server_with_no_token_reference_is_an_info_row(books):
    root, _ = books
    own_server(root, ref="")
    row = by_check(doctor.run(root))["mcp token"]
    assert row["status"] == "info" and "doctor cannot check it" in row["detail"] and "token:" in row["fix"]


def test_any_server_entry_that_points_at_the_repo_is_its_own_server(books):
    """Not only a server named `books`: an entry of .mcp.json, ~/.claude.json or Claude Desktop that runs a file of
    the repo, its venv Python, `uv run --directory <root>`, or has the repo as its cwd."""
    root, home = books
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/python").symlink_to(sys.executable)
    (root / "srv.py").write_text("")
    yes = [{"command": str(root / ".venv/bin/python"), "args": ["srv.py"]},
           {"command": "uv", "args": ["run", "--directory", str(root), "python", "-c", "x"]},
           {"command": "node", "args": ["server.js"], "cwd": str(root)},
           {"command": "python", "args": ["srv.py"]}]
    no = [{"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "."]},
          {"command": "python", "args": ["-c", "x"], "cwd": str(home)},
          {"command": sys.executable, "args": ["-m", "json.tool"]}]
    assert [doctor._of_repo(s, root) for s in yes] == [True] * 4
    assert [doctor._of_repo(s, root) for s in no] == [False] * 3
    (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"ledger": yes[0], "fs": no[0]}}))
    (home / ".claude.json").write_text(json.dumps({"projects": {str(root): {"mcpServers": {"mine": yes[1]}}}}))
    rows = [r for r in doctor.run(root)["checks"] if r["check"] == "client"]
    assert [(r["status"], r["detail"].split(":")[0]) for r in rows] == [
        ("ok", "Claude Code (project, .mcp.json"), ("ok", "Claude Code (local, ~/.claude.json")]
    assert all("the repo's own server" in r["detail"] for r in rows) and "fs" not in rows[0]["detail"]


def test_the_port_row_says_what_listens_and_blames_airplay_only_when_it_is_airplay(tmp_path):
    import socket

    root = tmp_path.resolve()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]

        def row(cmd, cwd=""):
            return doctor.port_row(port, root, who=lambda p: (cmd, cwd) if p == port else None)

        mine = row(f"python -m fava {root}/books/personal/main.beancount")
        assert (mine.status, mine.detail) == ("ok", f"a Fava of these books listens on port {port}")
        assert row("python scripts/fava_service.py", str(root)).status == "ok"
        other = row("fava /elsewhere/main.beancount --password-file x", "/elsewhere")
        assert other.status == "info" and other.detail.startswith("another Fava") and "password" not in other.detail
        airplay = row("/System/Library/CoreServices/ControlCenter.app/Contents/MacOS/ControlCenter")
        assert "AirPlay Receiver" in airplay.detail
        for unknown in (row("node server.js"), doctor.port_row(port, root, who=lambda p: None)):
            assert unknown.detail == f"port {port} is taken: something listens on it" and "AirPlay" not in unknown.fix
    assert doctor.port_row(port, root, who=lambda p: None).status == "ok"  # Free again.


# The books folder: a cloud-synced folder, a Windows drive in WSL


@pytest.mark.parametrize("path,name", [
    ("/Users/me/Library/CloudStorage/OneDrive-Contoso/books", "a cloud sync app"),
    ("C:/Users/me/OneDrive - Contoso/books", "OneDrive"),
    ("/home/me/Dropbox (Personal)/books", "Dropbox"),
    ("/Users/me/Google Drive/My Drive/books", "Google Drive"),
    ("/Users/me/Library/Mobile Documents/com~apple~CloudDocs/books", "iCloud Drive"),
    ("C:/Users/me/OneDrive/books", "OneDrive"),
    ("/Users/me/books", ""),
    ("/home/me/code/drop/books", ""),
    # Not a sync folder: a name that only starts like one.
    ("/home/me/code/dropbox-importer/books", ""),
    ("/srv/onedrive-backup/books", ""),
    ("/home/me/Dropboxes/books", ""),
    ("/home/me/my drive-thru/books", ""),
])
def test_synced_by_names_the_sync_service(path, name):
    assert doctor.synced_by(Path(path)) == name


def test_a_books_folder_in_onedrive_is_a_warning(tmp_path):
    rows = doctor.folder_row(tmp_path / "OneDrive" / "books", platform="win32", in_wsl=lambda: False)
    assert [r.status for r in rows] == ["warn"] and "OneDrive" in rows[0].detail and "not synced" in rows[0].fix


def test_a_books_folder_under_mnt_c_in_wsl_is_a_warning():
    rows = doctor.folder_row(Path("/mnt/c/Users/me/books"), platform="linux", in_wsl=lambda: True)
    assert [r.status for r in rows] == ["warn"] and "WSL" in rows[0].detail and "~/books" in rows[0].fix
    assert doctor.folder_row(Path("/mnt/c/Users/me/books"), platform="linux", in_wsl=lambda: False)[0].status == "ok"
    assert doctor.folder_row(Path("/mnt/data/books"), platform="linux", in_wsl=lambda: True)[0].status == "ok"


def test_a_local_books_folder_is_ok_and_no_folder_is_no_row(tmp_path):
    rows = doctor.folder_row(tmp_path, platform="darwin", in_wsl=lambda: False)
    assert [r.status for r in rows] == ["ok"] and "not in a known synced folder" in rows[0].detail
    assert doctor.folder_row(None) == []


def test_the_folder_row_is_in_the_report(books):
    root, _ = books
    assert by_check(doctor.run(root))["folder"]["status"] == "ok"


# secret-tool on Linux


def test_linux_with_keychain_secrets_and_no_secret_tool_says_how_to_install_it(books):
    root, _ = books
    loaded = config.load_books(root)  # A new repo: mcp.token is keychain:bookbot-mcp.
    rows = doctor.keychain_row(loaded, platform="linux", which=lambda name: None, in_wsl=lambda: False)
    assert [r.status for r in rows] == ["warn"] and "libsecret-tools" in rows[0].fix
    wsl = doctor.keychain_row(loaded, platform="linux", which=lambda name: None, in_wsl=lambda: True)
    assert "env:BOOKBOT_MCP_TOKEN" in wsl[0].fix and "docs/agents.md#windows" in wsl[0].fix
    ok = doctor.keychain_row(loaded, platform="linux", which=lambda name: f"/usr/bin/{name}", in_wsl=lambda: False)
    assert [r.status for r in ok] == ["ok"]
    assert doctor.keychain_row(loaded, platform="darwin", which=lambda name: None) == []  # macOS: `security`.
    assert doctor.keychain_row(None, platform="linux", which=lambda name: None) == []


def test_no_keychain_reference_means_no_secret_tool_row(books):
    root, _ = books
    text = (root / "books.yaml").read_text()
    (root / "books.yaml").write_text(text.replace("token: keychain:bookbot-mcp", "token: env:BOOKS_TOKEN"))
    config._load.cache_clear()  # load_books keeps each root it read.
    loaded = config.load_books(root)
    assert loaded.mcp.token == "env:BOOKS_TOKEN"
    assert doctor.keychain_row(loaded, platform="linux", which=lambda name: None) == []
    (root / "sources.yaml").write_text("steps:\n  - id: bank\n    secret: keychain:bookbot-simplefin\n")
    assert doctor.keychain_row(loaded, platform="linux", which=lambda name: None)[0].status == "warn"
    (root / "sources.yaml").write_text("# secret: keychain:bookbot-simplefin (a comment)\nsteps: []\n")
    assert doctor.keychain_row(loaded, platform="linux", which=lambda name: None) == []


# The port without lsof


def test_the_port_row_without_lsof_says_it_is_taken_but_not_by_what():
    row = doctor.port_row(5000, None, taken=lambda port: True, which=lambda name: None)
    assert row.status == "info" and "lsof is not installed" in row.detail and "bookbot fava" in row.fix
    assert doctor.port_row(5000, None, taken=lambda port: False, which=lambda name: None).status == "ok"


def test_the_port_probe_sees_a_listener_without_lsof():
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        assert doctor.port_taken(port)
    assert not doctor.port_taken(port)


# git: the repo, the name and the email, the signing


def git_answers(**answers):
    """A git that gives these answers (the last word of the command -> (code, output)), and the commands it got."""
    asked = []

    def git(root, *args):
        asked.append(args)
        return answers.get(args[-1].replace("-", "_").strip("_").replace(".", "_"), (1, ""))

    return git, asked


def test_a_folder_that_is_not_the_top_of_a_git_repo_has_no_undo(tmp_path):
    root = tmp_path / "home" / "books"
    root.mkdir(parents=True)
    git, _ = git_answers(show_toplevel=(0, root.as_posix()))
    assert doctor.repo_row(root, git).status == "ok"
    git, _ = git_answers(show_toplevel=(128, "fatal: not a git repository"))
    row = doctor.repo_row(root, git)
    assert row.status == "warn" and "no history and no undo" in row.detail and "git init" in row.fix
    git, _ = git_answers(show_toplevel=(0, root.parent.as_posix()))
    row = doctor.repo_row(root, git)
    assert row.status == "warn" and "inside another git repo" in row.detail and "folder of their own" in row.fix
    git, _ = git_answers(show_toplevel=(128, "fatal: detected dubious ownership in repository"))
    row = doctor.repo_row(root, git)
    assert row.status == "warn" and "belongs to another user" in row.detail


def test_the_identity_row_says_whether_never_what():
    git, _ = git_answers(user_name=(0, "Ann Example"), user_email=(0, "ann@example.org"))
    row = doctor.identity_row(None, git)
    assert row.status == "ok" and "Ann" not in str(row) and "example.org" not in str(row)
    git, _ = git_answers(user_name=(0, "Ann Example"))
    row = doctor.identity_row(None, git)
    assert row.status == "warn" and "user.email not set" in row.detail and "Ann" not in str(row)
    assert "git config --global user.email" in row.fix and "user.name" not in row.fix
    git, _ = git_answers(user_name=(0, "  "), user_email=(1, ""))
    row = doctor.identity_row(None, git)
    assert "user.name and user.email not set" in row.detail and "user.name" in row.fix and "user.email" in row.fix


@pytest.mark.parametrize("answer, status", [((0, "true"), "warn"), ((0, "false"), "ok"), ((1, ""), "ok")])
def test_signed_commits_are_a_warning(tmp_path, answer, status):
    git, asked = git_answers(commit_gpgsign=answer)
    row = doctor.signing_row(tmp_path, git)
    assert row.status == status and len(asked) == 1  # It asks for no key.
    if status == "warn":
        assert "passphrase where nobody sees it" in row.detail and "in a terminal" in row.fix


def test_the_git_rows_of_a_real_repo_are_in_the_report(books, monkeypatch):
    root, home = books
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)
    for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):  # Only the config of the folder counts.
        monkeypatch.setenv(key, str(home / "none"))
    rows = by_check(doctor.run(root))
    assert rows["git repo"]["status"] == "warn" and "signing" not in rows
    assert rows["git identity"]["status"] == "warn"

    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.name", "Ann Example")
    git("config", "user.email", "ann@example.org")
    git("config", "commit.gpgsign", "yes")
    before = files(root)
    out = doctor.run(root)
    rows = by_check(out)
    assert files(root) == before  # It reads only.
    assert rows["git repo"]["status"] == "ok" and rows["git identity"]["status"] == "ok"
    assert rows["signing"]["status"] == "warn" and "ann@example.org" not in json.dumps(out)


def test_with_no_git_there_are_no_git_rows_but_the_first(books, monkeypatch):
    monkeypatch.setattr(doctor, "git_row", lambda **_: doctor.Row("git", "fail", "git is not installed"))
    assert not {"git repo", "git identity", "signing"} & set(by_check(doctor.run(books[0])))


# Fava with no dashboards


def test_fava_with_no_fava_dashboards_is_a_warning():
    (row,) = doctor.dashboards_row(lambda name: name == "fava")
    assert row.status == "warn" and "fava-dashboards is not" in row.detail and "[fava]" in row.fix
    assert doctor.dashboards_row(lambda name: True)[0].status == "ok"
    assert doctor.dashboards_row(lambda name: False) == []  # The fava row says it.


def test_a_household_book_with_no_first_page_and_no_links_gets_the_lines_to_add(tmp_path):
    from beancount import loader

    from bookbot.config import load_books
    from bookbot.dashboards import custom

    root = tmp_path / "home"
    assert init(root, year=2026, household=True, title='The "Lee" home')["ok"]
    main = root / "books/personal/main.beancount"
    whole = main.read_text(encoding="utf-8")
    assert doctor.first_page_rows(load_books(root)) == []  # A new book has all of them.

    def without(*words):
        text = "".join(x for x in whole.splitlines(keepends=True) if not any(w in x for w in words))
        main.write_text(text, encoding="utf-8", newline="\n")
        return doctor.first_page_rows(load_books(root)), text

    (row,), text = without("fava-option", "fava-sidebar-link")  # The main file of a book of bookbot 0.6.
    assert row.status == "info" and "first page" in row.detail and "books/personal/main.beancount" in row.fix
    lines = row.fix.splitlines()[1:]
    assert len(lines) == 1 + len(custom.TABS) and 'default-page" "extension/FavaDashboards/"' in lines[0]
    assert [line.split('"')[3] for line in lines[1:]] == [name for _, name, _ in custom.TABS]
    main.write_text(text + "\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert loader.load_file(str(main))[1] == [] and doctor.first_page_rows(load_books(root)) == []
    shown = doctor.text({"bookbot_version": "0", "root": "", "checks": [vars(row)]})
    assert all(f"           {line}" in shown.splitlines() for line in lines)

    (row,), _ = without("Money flow")
    assert row.fix.count("custom ") == 1 and "?dashboard=money-flow" in row.fix and "/the-lee-home/" in row.fix
    assert without("fava_dashboards")[0] == []  # The dashboards are off: there is nothing to lead to.


def test_a_book_that_is_no_household_gets_no_first_page_row(books):
    from bookbot.config import load_books

    main = books[0] / "books/personal/main.beancount"
    text = main.read_text(encoding="utf-8")
    main.write_text("".join(x for x in text.splitlines(keepends=True) if "fava-option" not in x), encoding="utf-8",
                    newline="\n")
    assert doctor.first_page_rows(load_books(books[0])) == [] and "first page" not in by_check(doctor.run(books[0]))


# The household lock


def test_the_household_row_says_off_on_and_on_with_rules_missing(books, monkeypatch):
    from bookbot.mcp import household

    root, _ = books

    def row():
        (found,) = doctor.household_row(root)
        assert found.status == "info" and found.check == "household lock"
        return found

    assert row().detail.startswith("off:") and "lock-household" in row().fix
    with pytest.MonkeyPatch.context() as m:  # The lock of an older bookbot.
        m.setattr(household, "DENY", household.DENY[:8])
        m.setattr(household, "READ_TOOLS", household.READ_TOOLS[:-2])
        household.run(root, dry_run=False)
    old = row()
    assert old.detail.startswith("on, with rules of this version missing: 5 blocked tool(s) (Artifact, SendUserFile, "
                                 "RemoteTrigger, SendMessage, PushNotification)")
    assert "4 read tool(s)" in old.detail and "Lock again" in old.fix
    household.run(root, dry_run=False)
    assert row().detail.startswith("on: ") and row().fix == ""
    path = root / household.SETTINGS
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert row().detail.startswith("on: ")  # A BOM of a Windows editor.
    household.run(root, unlock=True, dry_run=False)
    assert row().detail.startswith("off:")
    path.write_text("{", encoding="utf-8")
    assert "cannot read" in row().detail
    path.unlink()
    assert row().detail.startswith("off:") and doctor.household_row(None) == []


def test_a_clone_of_a_folder_that_an_older_bookbot_locked_is_not_off(books):
    """The record of the lock is not in git. So a clone has the deny rules of the lock and no record: Claude Code in it
    cannot run commands, and the row must not say that it can."""
    root, _ = books
    path = root / ".claude/settings.json"
    v060 = ["Bash", "PowerShell", "Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch", "EnterWorktree"]

    def row(deny):
        path.write_text(json.dumps({"permissions": {"deny": deny}}), encoding="utf-8")
        assert not (root / ".claude/bookbot-household-lock.json").exists()
        (found,) = doctor.household_row(root)
        return found.detail

    assert row(v060).startswith("on, with rules of this version missing: 5 blocked tool(s) (Artifact, SendUserFile, "
                                "RemoteTrigger, SendMessage, PushNotification)")
    assert row(v060[:4]).startswith("on, with rules of this version missing: 9 blocked tool(s)")
    for rule in v060[:4]:  # One way to run a command or to change a file is open.
        assert row([r for r in v060 if r != rule]).startswith("off:"), rule


# Prices of a closed period


def test_prices_of_a_closed_period_that_no_snapshot_seals_are_a_warning(tmp_path, monkeypatch):
    from bookbot import snapshot

    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "demo"
    assert init(root, demo=True)["ok"]  # 2024 is locked, with prices, and the snapshot seals them.

    def rows():
        config._load.cache_clear()
        return doctor.unsealed_rows(config.load_books(root))

    assert rows() == []
    path = root / "books/snapshot.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    old = {k: {a: b for a, b in v.items() if a not in snapshot.PRICE_KEYS} if isinstance(v, dict) else v
           for k, v in doc.items()}  # As bookbot 0.5.0 wrote it.
    path.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    (row,) = rows()
    assert row.status == "warn" and "(2024)" in row.detail and "snapshot.write --no-dry-run" in row.fix
    assert by_check(doctor.run(root))["unsealed prices"]["status"] == "warn"
    # The fix is true: no change leaves the old file, and after a new entry the snapshot seals the prices.
    books = config.load_books(root)
    assert not snapshot.write(books, path)["changed"] and len(rows()) == 1
    year = root / "books/personal/years/2025.beancount"
    year.write_text(year.read_text(encoding="utf-8") + "\n2025-12-31 open Expenses:New\n", encoding="utf-8")
    assert snapshot.write(books, path)["changed"] and rows() == []
    path.unlink()
    assert len(rows()) == 1  # No snapshot at all.


def test_a_book_with_no_closed_period_has_no_price_row(books):
    root, _ = books
    prices = root / "books/personal/prices.beancount"
    prices.write_text(prices.read_text(encoding="utf-8") + "\n2026-01-02 price EUR 1.08 USD\n", encoding="utf-8")
    assert doctor.unsealed_rows(config.load_books(root)) == []


# The fixes on Windows


def test_the_fixes_for_uv_and_git_on_windows_are_for_powershell(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    uv = doctor.uv_row(which=lambda name: None, platform="win32")
    assert "winget install --id astral-sh.uv" in uv.fix and "curl" not in uv.fix and "PowerShell" in uv.fix
    git = doctor.git_row(which=lambda name: None, platform="win32")
    assert "winget install --id Git.Git" in git.fix and "xcode" not in git.fix and "Linux" not in git.fix
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=10: (1, "broken"))
    assert "winget" in doctor.git_row(which=lambda name: "git.exe", platform="win32").fix
    assert "curl" in doctor.uv_row(which=lambda name: None, platform="linux").fix
    (tmp_path / ".local/bin").mkdir(parents=True)
    (tmp_path / ".local/bin/uv.exe").write_text("")
    assert "does not run" in doctor.uv_row(which=lambda name: None, platform="win32").detail  # It found uv.exe.


@pytest.mark.parametrize("uv_here", [True, False])
def test_the_path_row_on_windows_names_bookbot_exe_and_powershell(tmp_path, monkeypatch, uv_here):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    local = tmp_path / ".local" / "bin"
    local.mkdir(parents=True)
    (local / "bookbot.exe").write_text("")
    if uv_here:
        (local / "uv.exe").write_text("")
    row = doctor.path_row({"PATH": "C:\\Windows;C:\\Windows\\System32"}, platform="win32")
    assert row.status == "warn" and "uv tool update-shell" in row.fix and "PowerShell window" in row.fix
    assert "Terminal" not in row.fix and str(local / "bookbot.exe") in row.fix
    there = str(local).replace("/", "\\").upper() + "\\"  # Windows does not tell case or slashes apart.
    assert doctor.path_row({"PATH": f"C:\\Windows;{there}"}, platform="win32").status == "ok"


def test_doctor_never_suggests_a_command_that_deletes_work(books):
    root, _ = books
    year = root / "books/personal/years/2026.beancount"
    year.write_text(year.read_text() + "\n2026-01-01 open Assets:X USD\n2026-01-01 open Assets:X USD\n")
    fix = by_check(doctor.run(root))["books"]["fix"]
    assert "git checkout" not in fix and fix.index("git diff -- books") < fix.index("copy the books folder")
    source = Path(doctor.__file__).read_text(encoding="utf-8")
    assert "git checkout" not in source and "git reset" not in source and "git restore" not in source


def test_a_git_that_is_missing_is_not_a_folder_with_no_repo(tmp_path):
    git, _ = git_answers(show_toplevel=(-1, "GitNotFound"), user_name=(-1, "GitNotFound"))
    row = doctor.repo_row(tmp_path, git)
    assert row.status == "warn" and "Git is not installed or not found" in row.detail
    assert "is not a git repo" not in row.detail and "git init" not in row.fix
    assert "Git is not installed or not found" in doctor.identity_row(None, git).detail
    git, _ = git_answers(show_toplevel=(-1, "TimeoutExpired"))
    assert "Git is not installed" not in doctor.repo_row(tmp_path, git).detail


def test_doctor_finds_git_where_its_windows_installer_puts_it(tmp_path, monkeypatch):
    from bookbot import platform

    place = tmp_path / "Programs/Git/cmd"
    place.mkdir(parents=True)
    (place / "git.exe").write_bytes(b"")
    found = platform.find_git(system="win32", environ={"PATH": "", "LOCALAPPDATA": str(tmp_path)})
    monkeypatch.setattr(platform, "find_git", lambda *a, **k: found)
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=10: (0, f"git version 2 from {cmd[0]}"))
    row = doctor.git_row(platform="win32")
    assert row.status == "ok" and str(place / "git.exe") in row.detail


def test_cli_version_warns_when_path_bookbot_is_older_than_current_json(tmp_path):
    assert doctor.cli_version_rows(which=lambda n: "/usr/bin/bookbot", home=tmp_path,
                                   run=lambda cmd, timeout=5: (0, "bookbot 0.5.0")) == []
    folder = tmp_path / ".bookbot"
    folder.mkdir()
    (folder / "current.json").write_text(json.dumps({"version": "0.8.0"}), encoding="utf-8")
    [row] = doctor.cli_version_rows(which=lambda n: "/usr/bin/bookbot", home=tmp_path,
                                    run=lambda cmd, timeout=5: (0, "bookbot 0.7.0"))
    assert row.check == "cli version" and row.status == "warn"
    assert "0.7.0" in row.detail and "0.8.0" in row.detail
    assert doctor.cli_version_rows(which=lambda n: "/usr/bin/bookbot", home=tmp_path,
                                   run=lambda cmd, timeout=5: (0, "bookbot 0.8.0")) == []
    assert doctor.cli_version_rows(which=lambda n: "/usr/bin/bookbot", home=tmp_path,
                                   run=lambda cmd, timeout=5: (0, "bookbot 0.9.0")) == []
    assert doctor.cli_version_rows(which=lambda n: None, home=tmp_path,
                                   run=lambda cmd, timeout=5: (0, "bookbot 0.7.0")) == []


def test_doctor_never_runs_bookbot_from_books_folder(tmp_path, monkeypatch):
    books = tmp_path / "books"
    books.mkdir()
    (books / "books.yaml").write_text("books: {}\n", encoding="utf-8")
    fake = books / "bookbot"
    fake.write_text("#!/bin/sh\necho 'bookbot 0.1.0'\n", encoding="utf-8")
    fake.chmod(0o755)
    home = tmp_path / "home"
    (home / ".bookbot").mkdir(parents=True)
    (home / ".bookbot" / "current.json").write_text(json.dumps({"version": "0.8.0"}), encoding="utf-8")
    called = []

    def record(cmd, timeout=5):
        called.append(cmd)
        return (0, "bookbot 0.1.0")

    monkeypatch.setenv("PATH", str(books))
    monkeypatch.chdir(books)
    assert doctor.cli_version_rows(home=home, run=record, avoid=[books], platform="linux") == []
    assert called == []
    monkeypatch.setenv("PATH", ".")
    assert doctor.cli_version_rows(home=home, run=record, avoid=[books], platform="linux") == []
    assert called == []
    monkeypatch.setattr(doctor, "_run", record)
    monkeypatch.setenv("PATH", str(books))
    monkeypatch.setattr(doctor.Path, "home", staticmethod(lambda: home))
    report = doctor.run(books)
    assert not any(str(fake) in str(c[0]) for c in called)
    assert report is not None
