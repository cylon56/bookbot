"""`bookbot doctor [--root DIR] [--online] [--json]`: check the setup of this machine and of the books, and say what
to fix, in plain words. It reads only: it writes no file, and it never reads or shows a secret (it asks the keychain
whether the token is there).

  bookbot doctor              one line per check (ok, warn, fail, info) and the fix of each problem
  bookbot doctor --json       the same as one JSON line, for an agent
  bookbot doctor --online     also look for a newer release of bookbot (git ls-remote of GitHub, 5 seconds at most)

The checks: the Python of bookbot, uv, git (and Apple's developer tools), ~/.local/bin on the PATH, the version of
bookbot against the newest release tag (with --online only: by default doctor makes no network call), books.yaml,
the books load (the
built-in checks of check.all), the MCP part (the SDK, owner: and mcp:, the token in the keychain or the env, its
expiry), the config of a client (Claude Code, Claude Desktop), Fava, port 5000 (and what listens on it: a Fava of
these books is fine; without lsof a socket probe), the books folder (not in a cloud-synced folder such as
OneDrive, Dropbox, Google Drive or iCloud Drive; in WSL not on a Windows drive under /mnt/c), secret-tool on
Linux when the books use keychain: secrets, and the plugins. For git: the books folder is the top of a git repo, the
name and the email of git are set (it says whether, never what they are), and commits that are signed (the signing can
ask for a passphrase where nobody sees it). Also fava-dashboards next to Fava, the state of `bookbot mcp
lock-household`, prices of a closed period that no snapshot seals, and a household book whose main file does not lead
Fava to the dashboards (the first page and the links of the sidebar).
A repo with its own MCP server (books.yaml `mcp.server: own`, or a client that runs a file of the repo) is fine: the
client row names "the repo's own server", and the token row checks `mcp.token`.
It works outside a books folder too: then it checks the machine only. Exit 0, or 1 when a check fails.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import bookbot
from bookbot import platform as system
from bookbot.config import BookSet

REPO_URL = "https://github.com/cylon56/bookbot"
MIN_PYTHON = (3, 11, 5)
TESTED = ((3, 11), (3, 15))  # The Pythons of CI: from, to.
WINGET_GIT = system.WINGET_GIT
INSTALL = ('uv tool install --force --with-executables-from beancount,beanquery,fava '
           '"bookbot-ledger[fava,mcp] @ git+https://github.com/cylon56/bookbot@v{v}"')


@dataclass
class Row:
    check: str
    status: str  # ok, warn, fail, info
    detail: str
    fix: str = ""


def _run(cmd: list[str], timeout: float = 10, avoid: Sequence[Path] = ()) -> tuple[int, str]:
    """(exit code, output) of a program. (-1, the kind of the error) when it cannot be started or does not end. A
    command "git" is found as every git call of bookbot; avoid: the books folder, where it is never looked for."""
    try:
        if cmd[0] == "git":
            cmd = [system.git_command(*avoid, *(cmd[2:3] if cmd[1:2] == ["-C"] else [])), *cmd[1:]]
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False,
                              stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", **system.headless_kwargs())
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, type(e).__name__
    return done.returncode, (done.stdout or done.stderr or "").strip()


# The machine


def python_row(version=sys.version_info) -> Row:
    v = tuple(version[:2])
    v3 = tuple(version[:3])
    text = f"Python {version[0]}.{version[1]}.{version[2]} ({sys.executable})"
    if v3 < MIN_PYTHON:
        return Row("python", "fail", text,
                   "bookbot needs Python 3.11.5 or later. Reinstall with uv: it brings its own.")
    if v > TESTED[1]:
        return Row("python", "warn", f"{text}: newer than the Pythons that bookbot is tested on",
                   "If something fails, reinstall with --python 3.13 (uv tool install --force --python 3.13 ...).")
    return Row("python", "ok", text)


def uv_row(which: Callable[[str], str | None] = shutil.which, platform: str = sys.platform) -> Row:
    local = Path.home() / ".local" / "bin" / ("uv.exe" if platform == "win32" else "uv")
    found = which("uv") or (str(local) if local.exists() else None)
    if not found:
        return Row("uv", "warn", "uv is not installed (it installs and updates bookbot)",
                   "Install it, in PowerShell: winget install --id astral-sh.uv -e. Then open a new PowerShell window."
                   if platform == "win32" else "Install it: curl -LsSf https://astral.sh/uv/install.sh | sh")
    code, out = _run([found, "--version"])
    return Row("uv", "ok" if code == 0 else "warn", out if code == 0 else f"{found} does not run: {out}")


def git_row(which: Callable[[str], str | None] | None = None, platform: str = sys.platform,
            avoid: Sequence[Path] = ()) -> Row:
    """Is git there, and does it run? avoid: the books folder. A git in it is not run, not even to ask its version."""
    found = which("git") if which is not None else system.find_git(*avoid, system=platform)
    if not found:
        return Row("git", "fail", "git is not installed. bookbot keeps each version of the books with git.",
                   f"In PowerShell: {WINGET_GIT}. Then open a new PowerShell window." if platform == "win32" else
                   "On a Mac: xcode-select --install (Apple's developer tools). On Linux: the git package.")
    code, out = _run([found, "--version"])
    if code != 0:
        fix = ("Apple's developer tools are missing: run xcode-select --install, click Install, and wait."
               if platform == "darwin" else f"Install git again, in PowerShell: {WINGET_GIT}" if platform == "win32"
               else "Reinstall git.")
        return Row("git", "fail", f"git does not run: {out[:200]}", fix)
    return Row("git", "ok", out)


def _git(root: Path | None, *args: str) -> tuple[int, str]:
    """(exit code, output) of a git command that only reads, in the folder root (None: the current one)."""
    return _run(["git", *(["-C", str(root)] if root is not None else []), *args])


def _no_git(code: int, out: str) -> bool:
    """The answer of _run for a git that could not be started."""
    return code == -1 and out != subprocess.TimeoutExpired.__name__


def repo_row(root: Path, git: Callable[..., tuple[int, str]] = _git) -> Row:
    """Is the books folder the top of a git repo? Without one the books have no history, and nothing can be undone."""
    code, out = git(root, "rev-parse", "--show-toplevel")
    if _no_git(code, out):  # Not "not a git repo": the folder may be one.
        return Row("git repo", "warn", "Git is not installed or not found, so bookbot cannot tell whether the books "
                   "folder is a git repo: no history and no undo until then", f"{system.git_missing()}.")
    if code == 0 and out and Path(out).resolve() == Path(root).resolve():
        return Row("git repo", "ok", "the books folder is a git repo: it keeps each version of the books")
    if code != 0 and "dubious ownership" in out:
        return Row("git repo", "warn", "git does not read the books folder, because it belongs to another user of this "
                   "computer: no history and no undo",
                   "Use the user account that made the folder, or move the books to a folder of your own.")
    inside = code == 0 and bool(out)
    return Row("git repo", "warn", ("the books folder is inside another git repo, and not its top folder" if inside else
                                    "the books folder is not a git repo") + ": no history and no undo",
               ("Move the books to a folder of their own. There, in" if inside else "In") + " a terminal in the books "
               'folder: git init, then git add . and then git commit -m "The first version of my books"')


def identity_row(root: Path | None, git: Callable[..., tuple[int, str]] = _git) -> Row:
    """Are the name and the email of git set? It says whether, never what they are."""
    found = {key: git(root, "config", "--get", key) for key in ("user.name", "user.email")}
    if any(_no_git(code, value) for code, value in found.values()):
        return Row("git identity", "warn", "Git is not installed or not found, so bookbot cannot tell whether it has a "
                   "name and an email for your commits", f"{system.git_missing()}.")
    missing = [key for key, (code, value) in found.items() if code != 0 or not value.strip()]
    if not missing:
        return Row("git identity", "ok", "git has a name and an email for your commits")
    example = {"user.name": '"Your Name"', "user.email": '"you@example.com"'}
    return Row("git identity", "warn", f"git does not know who you are ({' and '.join(missing)} not set), so it cannot "
               "save a version of the books", "In a terminal: " + " and then ".join(
                   f"git config --global {key} {example[key]}" for key in missing))


def signing_row(root: Path, git: Callable[..., tuple[int, str]] = _git) -> Row:
    """Does git sign the commits of the books? Then the signing can ask for a passphrase, and a server that a client
    started has no window to show the question in."""
    code, out = git(root, "config", "--type=bool", "--get", "commit.gpgsign")
    if _no_git(code, out):
        return Row("signing", "warn", "Git is not installed or not found, so bookbot cannot tell whether commits are "
                   "signed", f"{system.git_missing()}.")
    if code != 0 or out.strip() != "true":
        return Row("signing", "ok", "commits are not signed, so no passphrase is needed to save")
    return Row("signing", "warn", "commits are signed, and the signing can ask for a passphrase where nobody sees it: "
               "a save from Claude then waits and fails",
               "After each start of the computer, make the first commit in a terminal: the question shows there, and "
               "the passphrase is remembered for a while. Or turn the signing off for this folder only: "
               "git config commit.gpgsign false")


def path_row(environ=os.environ, platform: str = sys.platform) -> Row:
    here = Path(sys.argv[0]).expanduser()
    windows = platform == "win32"

    def same(folder: Path) -> str:  # Windows takes C:\Users and c:/users/ for one folder.
        return str(folder).replace("\\", "/").rstrip("/").casefold() if windows else str(folder)

    folders = [same(Path(p).expanduser()) for p in environ.get("PATH", "").split(";" if windows else ":") if p]
    local = Path.home() / ".local" / "bin"
    command = local / ("bookbot.exe" if windows else "bookbot")
    if command.exists() and same(local) not in folders:
        # The uv installer (uv in ~/.local/bin) adds the folder for new windows. uv from Homebrew, winget or another
        # place does not: then `uv tool update-shell` does.
        window = "PowerShell" if windows else "Terminal"
        fix = (f"Open a new {window} window (the uv installer added it for new windows). If bookbot is still not "
               "found there, run `uv tool update-shell` once, then open a new window."
               if (local / ("uv.exe" if windows else "uv")).exists() else
               f"Run `uv tool update-shell` once (it adds the folder to the PATH of new {window} windows), then open a "
               f"new {window} window.")
        return Row("path", "warn", f"{local} is not on the PATH of this shell, so `bookbot` is not found by name",
                   f"{fix} Or use the full path {command}.")
    return Row("path", "ok", f"bookbot runs from {here.parent if here.parent != Path('.') else 'the PATH'}")


def newest_tag(url: str = REPO_URL, timeout: float = 5, avoid: Sequence[Path] = ()) -> str:
    """The newest vX.Y.Z tag of the repo, or "" when it cannot tell (offline, no git)."""
    from packaging.version import InvalidVersion, Version

    code, out = _run(["git", "ls-remote", "--tags", "--refs", url], timeout=timeout, avoid=avoid)
    if code != 0:
        return ""
    tags = []
    for m in re.finditer(r"refs/tags/v(\d+\.\d+\.\d+)$", out, re.M):
        try:
            tags.append(Version(m.group(1)))
        except InvalidVersion:
            continue
    return str(max(tags)) if tags else ""


def version_row(online: bool = False, latest: Callable[..., str] = newest_tag, avoid: Sequence[Path] = ()) -> Row:
    """The version of bookbot. With online, against the newest vX.Y.Z tag of the repo."""
    from packaging.version import Version

    here = bookbot.__version__
    if not online:
        return Row("version", "info", f"bookbot {here} (the newest release was not checked: `bookbot doctor --online` "
                   "checks it)")
    tag = latest(avoid=avoid) if avoid else latest()
    if not tag:
        return Row("version", "info", f"bookbot {here} (could not check the newest release: no network, or no "
                   "release tag)")
    if Version(tag) > Version(here):
        return Row("version", "warn", f"bookbot {here}; the newest release is {tag}",
                   f"Read CHANGELOG.md of {tag}, then: {INSTALL.format(v=tag)}")
    if Version(tag) < Version(here):
        return Row("version", "info", f"bookbot {here}: not released yet (the newest release tag is v{tag})")
    return Row("version", "ok", f"bookbot {here} (the newest release)")


def cli_version_rows(which: Callable[[str], str | None] | None = None, home: Path | None = None,
                     run: Callable[..., tuple[int, str]] = _run, avoid: Sequence[Path] = (),
                     platform: str = sys.platform) -> list[Row]:
    """Warn if `bookbot` on PATH points to an older version than ~/.bookbot/current.json."""
    from bookbot import update

    try:
        pointer = json.loads((update.home_folder(home) / update.POINTER).read_text(encoding="utf-8"))
        cur = str(pointer.get("version", ""))
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        return []
    if not update.VERSION.fullmatch(cur):
        return []
    cmd = which("bookbot") if which is not None else system.find_program("bookbot", *avoid, system=platform)
    if not cmd:
        return []
    code, out = run([cmd, "--version"], timeout=5)
    m = re.search(r"([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})", out) if code == 0 else None
    if not m:
        return []
    found = m.group(1)
    if update.key_of(found) < update.key_of(cur):
        return [Row("cli version", "warn",
                    f"bookbot on PATH ({cmd}) is version {found}, older than ~/.bookbot/current.json ({cur})",
                    f"Update the bookbot command on your PATH to {cur}: {INSTALL.format(v=cur)}")]
    return []


def listener(port: int) -> tuple[str, str] | None:
    """(command line, working folder) of the process that listens on the port of 127.0.0.1, or None when it cannot
    tell (no lsof, a process of another user)."""
    if not shutil.which("lsof"):
        return None
    code, out = _run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], timeout=5)
    pid = out.split()[0] if code == 0 and out.split() else ""
    if not pid.isdigit():
        return None
    code, cmd = _run(["ps", "-o", "command=", "-p", pid], timeout=5)
    if code != 0 or not cmd:
        return None
    code, out = _run(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"], timeout=5)
    cwd = next((line[1:] for line in out.splitlines() if line.startswith("n")), "") if code == 0 else ""
    return cmd, cwd


def port_taken(port: int, host: str = "127.0.0.1") -> bool:
    """True when something has the port. A socket probe, with no other program (no lsof): the port is taken when a
    bind to it fails, or when a connect to it succeeds (a server on another address of the same port, which some
    systems let a bind share)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        try:
            s.connect((host, port))
        except OSError:
            return False
    return True


def port_row(port: int = 5000, root: Path | None = None,
             who: Callable[[int], tuple[str, str] | None] = listener,
             taken: Callable[[int], bool] = port_taken,
             which: Callable[[str], str | None] = shutil.which) -> Row:
    """Is the port of Fava free? When it is taken, say by what: a Fava of these books (fine), another Fava, AirPlay
    Receiver (macOS), or something else. The command line of that process is never shown. Without lsof (Windows,
    a small Linux), the socket probe still says whether the port is free; the row says that it cannot tell by what."""
    if not taken(port):
        return Row("port", "ok", f"port {port} is free for Fava")
    other = "Start Fava on another free port: bookbot fava (it takes 5077 or the next free one)"
    if who is listener and not which("lsof"):
        return Row("port", "info", f"port {port} is taken (lsof is not installed here, so doctor cannot say by what; "
                   "it may be a Fava of these books)", other)
    found = who(port)
    cmd, cwd = found if found else ("", "")
    if "fava" in cmd.lower():
        root = Path(root).resolve() if root else None
        if root and (str(root) in cmd or (cwd and _in(Path(cwd), root))):
            return Row("port", "ok", f"a Fava of these books listens on port {port}")
        return Row("port", "info", f"another Fava (not of these books) listens on port {port}", other)
    if "ControlCenter" in cmd or "AirPlay" in cmd:
        return Row("port", "info", f"port {port} is taken by AirPlay Receiver (macOS)",
                   other + ". Or turn off AirPlay Receiver (System Settings, General, AirDrop & Handoff).")
    return Row("port", "info", f"port {port} is taken: something listens on it", other)


# A sync client writes a file of its own while git or a lock writes it: conflict copies, a half file, a lock that
# does not hold. A folder name (casefolded) that is one of these names, or one of them followed by " -" or " (":
# "OneDrive - Contoso", "Dropbox (Personal)", "Google Drive", "My Drive", macOS's "Mobile Documents" (iCloud Drive)
# and "CloudStorage" (the folder of the sync apps since macOS 12.3). Not "dropbox-importer" or "onedrive-backup".
# iCloud's "Desktop & Documents" sync of ~/Documents has no such folder name: doctor cannot see it.
SYNCED = {"onedrive": "OneDrive", "dropbox": "Dropbox", "google drive": "Google Drive", "googledrive": "Google Drive",
          "my drive": "Google Drive", "icloud drive": "iCloud Drive", "mobile documents": "iCloud Drive",
          "com~apple~clouddocs": "iCloud Drive", "cloudstorage": "a cloud sync app", "box sync": "Box",
          "pcloud drive": "pCloud"}


def synced_by(path: Path) -> str:
    """The name of the sync service of a folder (OneDrive, Dropbox, Google Drive, iCloud Drive), or "" for none."""
    for part in Path(path).parts:
        low = part.casefold()
        for name, service in SYNCED.items():
            if low == name or low.startswith((name + " -", name + " (")):
                return service
    return ""


def folder_row(root: Path | None, platform: str = sys.platform, in_wsl: Callable[[], bool] | None = None) -> list[Row]:
    """Is the books folder in a place that breaks git and the locks? A cloud-synced folder (OneDrive, Dropbox, Google
    Drive, iCloud Drive), or in WSL a Windows drive (/mnt/c: drvfs, slow, no Linux owners, unsure locks)."""
    if root is None:
        return []
    from bookbot import posix

    root = Path(root)
    rows = []
    name = synced_by(root)
    if name:
        rows.append(Row("folder", "warn", f"the books are in a folder that {name} syncs ({root}): a sync client can "
                        "write a conflict copy or half a file while git or a lock writes it",
                        "Move the books to a folder that is not synced (for example ~/books) and let git (a private "
                        "remote) be the sync."))
    wsl = posix.wsl() if in_wsl is None else in_wsl()
    if platform.startswith("linux") and wsl and re.match(r"^/mnt/[a-zA-Z](/|$)", root.as_posix()):
        rows.append(Row("folder", "warn", f"the books are on a Windows drive inside WSL ({root}): drvfs is slow, has no "
                        "Linux owners (each file belongs to you, or to no one), and its file locks are not sure",
                        "Clone the books into the Linux home of WSL (for example ~/books, not /mnt/c/...). Windows "
                        "apps can still open them at \\\\wsl$\\<distro>\\home\\<you>\\books."))
    return rows if rows else [Row("folder", "ok", f"the books are not in a known synced folder ({root})")]


def _uses_keychain(books) -> bool:
    """True when books.yaml (mcp.token) or sources.yaml (a step `secret:`) names a keychain: reference."""
    if books is None:
        return False
    if books.mcp is not None and str(books.mcp.token or "").startswith("keychain:"):
        return True
    try:
        text = (Path(books.root) / "sources.yaml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return bool(re.search(r"^[^#\n]*\bkeychain:", text, re.M))


def keychain_row(books, platform: str = sys.platform, which: Callable[[str], str | None] = shutil.which,
                 in_wsl: Callable[[], bool] | None = None) -> list[Row]:
    """On Linux a keychain: secret is read with secret-tool (libsecret). Not installed: each keychain secret fails."""
    if not platform.startswith("linux") or not _uses_keychain(books):
        return []
    from bookbot import posix

    if which("secret-tool"):
        return [Row("keychain", "ok", "secret-tool is installed (the keychain: secrets of these books)")]
    wsl = posix.wsl() if in_wsl is None else in_wsl()
    fix = ("Install it: sudo apt install libsecret-tools (Debian, Ubuntu), sudo dnf install libsecret (Fedora). "
           + ("WSL has no keyring by default: use an env: reference instead, for the MCP token "
              "`mcp.token: env:BOOKBOT_MCP_TOKEN` (docs/agents.md#windows)." if wsl
              else "It needs a running keyring (GNOME Keyring or KWallet)."))
    return [Row("keychain", "warn", "the books use keychain: secrets, and secret-tool (libsecret) is not installed, "
                "so bookbot cannot read them", fix)]


def fava_row() -> Row:
    try:
        import fava  # noqa: F401
    except ImportError:
        return Row("fava", "info", "Fava is not installed with bookbot (the web page of the books)",
                   "Reinstall with the [fava] extra (the install line of the README).")
    return Row("fava", "ok", "Fava is installed")


def dashboards_row(has: Callable[[str], object] = importlib.util.find_spec) -> list[Row]:
    """Fava with no fava-dashboards: the books open, and their Dashboards page does not. No Fava: no row (fava_row)."""
    if not has("fava"):
        return []
    if has("fava_dashboards"):
        return [Row("dashboards", "ok", "fava-dashboards is installed (the Dashboards page of Fava)")]
    return [Row("dashboards", "warn", "Fava is installed and fava-dashboards is not, so the Dashboards page of the "
                "books does not open",
                "Reinstall with the [fava] extra: it has both (the install line of the README).")]


# The books


def books_rows(root: Path | None) -> tuple[list[Row], BookSet | None]:
    from bookbot.config import ConfigError, find_root, load_books

    try:
        folder = find_root(root)
    except FileNotFoundError:
        return [Row("books.yaml", "info", "no books.yaml here (this checks the machine only)",
                    "Run doctor in the books folder, or give --root.")], None
    except (OSError, ConfigError) as e:
        return [Row("books.yaml", "fail", str(e))], None
    try:
        books = load_books(folder)
    except (ConfigError, ValueError) as e:
        return [Row("books.yaml", "fail", str(e)[:400], "Fix the line that the error names in books.yaml.")], None
    rows = [Row("books.yaml", "ok", f"{folder / 'books.yaml'}: {len(list(books))} book(s)")]
    from bookbot import checks

    try:
        result = checks.check_all(checks.CheckIn(root=str(folder), commands=False))
    except Exception as e:  # noqa: BLE001  (a book that does not load is a row, not a crash)
        rows.append(Row("books", "fail", f"{type(e).__name__}: {e}"[:400], "Run `bookbot check.all` for the detail."))
        return rows, books
    bad = [f"{r.book} {r.check}: {r.detail}" for r in result.results if not r.ok and r.check != "plugins"]
    rows.append(Row("books", "fail" if bad else "ok", "; ".join(bad)[:400] if bad else
                    f"the books load and the locks hold ({len(result.results)} checks)",
                    "Run `bookbot check.all` for the detail. When a locked period changed, look first at what changed: "
                    "`git diff -- books`. Then copy the books folder to another place, so that no work is lost, before "
                    "you put anything back."
                    if bad else ""))
    plugin_bad = [r.detail for r in result.results if r.check == "plugins" and not r.ok]
    rows.append(Row("plugins", "warn" if plugin_bad else "ok", "; ".join(plugin_bad)[:300] if plugin_bad else
                    "the plugins load", "Run `bookbot plugins.doctor`." if plugin_bad else ""))
    for w in result.warnings:
        rows.append(Row("warning", "warn", w[:400]))
    rows += month_lock_rows(books)
    rows += unsealed_rows(books)
    return rows, books


HOUSEHOLD_SKILL = ".claude/skills/books-household/SKILL.md"  # `bookbot init --household` writes it.


def first_page_rows(books) -> list[Row]:
    """For each household book with the dashboards on: a row when its main file does not name the dashboards as the
    first page of Fava, or lacks the link of a starter page in the sidebar, with the lines to add. A book of an older
    bookbot has neither."""
    from beancount import loader
    from beancount.core import data

    from bookbot.dashboards import custom, prefs
    from bookbot.starter import sidebar_links

    rows = []
    for book in books:
        if not (Path(books.root) / HOUSEHOLD_SKILL).is_file() and not (
                book.main_path.parent / prefs.FILE_NAME).is_file():
            continue
        try:
            entries, _, options = loader.load_file(str(book.main_path))
        except Exception:  # noqa: BLE001  (a book that does not load has its row above)
            continue
        found = [(e.type, [str(v.value) for v in e.values or []]) for e in entries if isinstance(e, data.Custom)]
        if not any(kind == "fava-extension" and values[:1] == ["fava_dashboards"] for kind, values in found):
            continue
        year = next((e.date.year for e in entries), 1970)
        lines = [] if any(kind == "fava-option" and values[:1] == ["default-page"] for kind, values in found) else [
            f'{year}-01-01 custom "fava-option" "default-page" "extension/FavaDashboards/"']
        there = " ".join(values[1] for kind, values in found if kind == "fava-sidebar-link" and len(values) > 1) + " "
        links = sidebar_links(str(options.get("title") or ""), year).splitlines()
        lines += [line for line, page in zip(links, custom.STARTER, strict=True)
                  if page in custom.TABS and f"dashboard={custom.fava_slug(page[1])} " not in there]
        if lines:
            rows.append(Row("first page", "info", f"the main file of the book {book.id} does not lead Fava to all of "
                            "its dashboards (the first page, and a link in the sidebar for each page)",
                            "\n".join([f"Add to {book.main}:", *lines])))
    return rows


def unsealed_rows(books) -> list[Row]:
    """A warning for each book with prices in a closed period that the snapshot does not seal: a change of such a price
    changes a closed report, and no check sees it. The snapshot has no file, is older than the lock, or is of bookbot
    0.5.0 (no price seal)."""
    from beancount import loader

    from bookbot import snapshot
    from bookbot.periods import month_close

    rows = []
    try:
        path = Path(books.root) / books.names.snapshot_file
        sealed = snapshot.books_of(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else {}
    except (OSError, ValueError, AttributeError):
        return []  # A snapshot that cannot be read fails check.all: it has its row above.
    for book in books:
        try:
            entries, _, _ = loader.load_file(str(book.main_path))
        except Exception:  # noqa: BLE001  (a book that does not load has its row above)
            continue
        was = sealed.get(book.id) or {}
        closed = snapshot.closed_upto(entries)
        until = int(was.get("closed_upto", 0) or 0) if was.get("prices") is not None else 0
        months = snapshot.price_month_digests(entries, month_close.closed_months(entries))
        have = set(was.get("price_months") or {}) if was.get("prices") is not None else set()
        open_to_change = [y for y in snapshot.price_digests(entries, closed) if int(y) > until]
        open_to_change += [m for m, found in months.items()
                           if found and int(m[:4]) > max(closed, until) and m not in have]
        if open_to_change:
            shown = ", ".join(open_to_change[:5]) + (", ..." if len(open_to_change) > 5 else "")
            rows.append(Row("unsealed prices", "warn", f"the book {book.id} has prices in a closed period that no "
                            f"snapshot seals ({shown}): a change of them would not be seen",
                            "Check that these prices are right. Then in a terminal: bookbot snapshot.write "
                            "--seal-prices (a dry run), then bookbot snapshot.write --seal-prices --no-dry-run. "
                            "Without --seal-prices, bookbot snapshot.write --no-dry-run leaves the snapshot of an "
                            "older bookbot as it is until an entry changes."))
    return rows


def household_row(root: Path | None) -> list[Row]:
    """Is `bookbot mcp lock-household` on in the books folder? Information only: on, off, or on with rules missing (a
    lock of an older bookbot, or a rule that somebody took away)."""
    if root is None:
        return []
    from bookbot.mcp import household

    try:
        doc = json.loads((Path(root) / household.SETTINGS).read_text(encoding="utf-8-sig"))
        perms = doc.get("permissions") or {}
        deny, allow = perms.get("deny") or [], perms.get("allow") or []
        denied = [rule for rule in household.DENY if rule not in deny]
        unasked = [rule for rule in household.allow_rules() if rule not in allow]
    except FileNotFoundError:
        denied, unasked = list(household.DENY), []
    except (OSError, ValueError, AttributeError, TypeError) as e:
        return [Row("household lock", "info", f"cannot read {household.SETTINGS} ({type(e).__name__}), so doctor "
                    "cannot say if the lock is on", "Open the file and correct it: it must be one JSON object.")]
    recorded = (Path(root) / household.RECORD).is_file()
    again = "In a terminal: bookbot mcp lock-household (a dry run), then with --no-dry-run."
    # A clone has the rules and not the record (git ignores it): the rules say what Claude Code can do.
    can_act = {"Bash", "PowerShell", "Write", "Edit"} & set(denied)
    if len(denied) == len(household.DENY) or (can_act and not recorded):
        return [Row("household lock", "info", "off: Claude Code in this folder can run commands and change files (it "
                    "asks first)", f"When the setup is done, turn it on. {again}")]
    if denied or (recorded and unasked):
        what = [f"{len(denied)} blocked tool(s) ({', '.join(denied)})"] if denied else []
        what += [f"{len(unasked)} read tool(s) that need no question"] if unasked else []
        return [Row("household lock", "info", f"on, with rules of this version missing: {' and '.join(what)}",
                    f"Lock again to add them. {again}")]
    return [Row("household lock", "info", "on: Claude Code in this folder cannot run commands or change files")]


def month_lock_rows(books) -> list[Row]:
    """A warning for each book with month locks whose main file does not load the plugin
    bookbot.periods.month_lock: then bean-check (and Fava) do not check those locks; only bookbot check.all does."""
    import re

    from beancount import loader

    from bookbot.periods import month_lock

    rows = []
    for book in books:
        try:
            entries, _, options = loader.load_file(str(book.main_path))
        except Exception:  # noqa: BLE001  (a book that does not load has its row above)
            continue
        if not month_lock.locks_of(entries):
            continue
        names = [name for name, _ in options.get("plugin", [])]
        if not any(re.search(r"(^|\.)month_lock$", n) for n in names):
            rows.append(Row("month locks", "warn", f"the book {book.id} has month locks, but {book.main} does not load "
                            "the plugin bookbot.periods.month_lock: bean-check and Fava do not check them (bookbot "
                            "check.all does)", f'Add to {book.main}: plugin "bookbot.periods.month_lock"'))
    return rows


def mcp_rows(books, environ=os.environ) -> list[Row]:
    """The MCP part: the SDK, owner: and mcp:, the token (is it there? when does it end?)."""
    try:
        import mcp  # noqa: F401
    except ImportError:
        return [Row("mcp", "warn", "the MCP part is not installed: no agent can connect to the books",
                    "Reinstall with the [mcp] extra (the install line of the README).")]
    if books is None:
        return [Row("mcp", "ok", "the MCP part is installed")]
    if books.mcp is None or books.owner is None:
        return [Row("mcp", "warn", "books.yaml has no `owner:` or no `mcp:` section: no MCP server",
                    "See docs/mcp.md (a repo from bookbot init has both).")]
    from bookbot.connectors import secrets
    from bookbot.mcp import auth

    settings = auth.settings_from_config(books)
    rows = []
    own = books.mcp.server == "own"
    # The repo's own server reads its own env variable, not BOOKBOT_MCP_TOKEN: check the reference of books.yaml.
    raw = "" if own else (environ.get("BOOKBOT_MCP_TOKEN") or "").strip()
    ref = books.mcp.token or ""
    token = raw if raw and not raw.startswith("${") else ""
    where = "the env variable BOOKBOT_MCP_TOKEN"
    if not token and ref:
        where = ref
        try:
            token = secrets.resolve(ref, env=environ)
        except secrets.SecretError:
            token = ""
    mint = "In a terminal in the books folder: bookbot mcp token mint --name laptop --keychain"
    if not token and own and not ref:
        rows.append(Row("mcp token", "info", "the repo's own server finds its token in its own way, and books.yaml has "
                        "no mcp.token, so doctor cannot check it",
                        "Add `token: <reference>` (keychain:SERVICE/ACCOUNT or env:NAME: where your server reads it) "
                        "to the mcp: section of books.yaml."))
    elif not token and not books.mcp.require_token:
        rows.append(Row("mcp token", "ok", "not required (require_token: false): the server starts with no token "
                        "(one person, one computer, stdio)"))
    elif not token:
        rows.append(Row("mcp token", "fail",
                        f"no token at {where}" if ref or raw else
                        "no token: books.yaml has no mcp.token, and BOOKBOT_MCP_TOKEN is not set",
                        mint if ref else "Add `token: keychain:bookbot-mcp` to the mcp: section of books.yaml, then: "
                        + mint.split(": ", 1)[1]))
    else:
        try:
            t = auth.verify(settings, token)
            left = auth.days_left(t.expires_at)
            soon = auth.expiry_warning({"id": t.id, "name": t.name, "expires_at": t.expires_at})
            rows.append(Row("mcp token", "warn" if soon else "ok",
                            f"the token {t.id} ({t.name}) from {where} is good; it ends in {left} days", soon))
        except auth.AuthError as e:
            rows.append(Row("mcp token", "fail", f"the token from {where} is refused: {e}", mint))
    return rows


def _runs_bookbot(server: dict) -> bool:
    return "bookbot-mcp" in str(server.get("command", "")) + " " + " ".join(map(str, server.get("args", [])))


def _in(path: Path, root: Path) -> bool:
    """True when path is root or in it: as written (a link of the repo, such as .venv/bin/python) or resolved."""
    try:
        return any(p == root or p.is_relative_to(root) for p in (Path(os.path.abspath(path)), path.resolve()))
    except OSError:
        return False


def _of_repo(server: dict, root: Path) -> bool:
    """True when a server entry points at the repo: it runs a file or a Python module of the repo (`bash
    scripts/mcp.sh`, `python -m mybooks.mcp.server`, `<root>/.venv/bin/python`), names the folder of the repo
    (`uv run --directory <root> ...`), or has the repo as its `cwd`. Then it is the repo's own server."""
    cwd = str(server.get("cwd") or "")
    if cwd and Path(cwd).expanduser().is_absolute() and _in(Path(cwd).expanduser(), root):
        return True
    words = [str(server.get("command", "")), *map(str, server.get("args", []))]
    for i, word in enumerate(words):
        module = words[i + 1] if word == "-m" and i + 1 < len(words) else ""
        if module and ((root / module.split(".")[0]).is_dir() or (root / f"{module.split('.')[0]}.py").is_file()):
            return True
        path = Path(word).expanduser()
        if path.is_absolute():
            if path.exists() and _in(path, root):
                return True
            continue
        if word.startswith("-") or ("/" not in word and not word.endswith((".sh", ".py"))):
            continue  # A bare word (`.`, `run`, a package name) does not say which folder.
        if (root / path).is_file() and _in(root / path, root):
            return True
    return False


def client_rows(root: Path | None, home: Path | None = None, platform: str = sys.platform,
                own: bool = False) -> list[Row]:
    """Which client starts the server of these books, and with which command. A server that runs a file or a module
    of the repo, not bookbot-mcp, is the repo's own server. own (books.yaml `mcp.server: own`): each other server of
    the repo's .mcp.json is the repo's own server too."""
    if root is None:
        return []
    from bookbot.mcp.setup import desktop_config

    home = home or Path.home()
    root = Path(root).resolve()
    found = []  # (label, server, the repo's own server?)

    def load(path: Path) -> dict:
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))  # A Windows editor may write a BOM.
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}

    def servers(doc: dict) -> dict:
        got = doc.get("mcpServers") if isinstance(doc, dict) else None
        return {n: s for n, s in got.items() if isinstance(s, dict)} if isinstance(got, dict) else {}

    local = load(root / ".claude" / "settings.local.json")
    off = local.get("disabledMcpjsonServers") or []
    for name, server in servers(load(root / ".mcp.json")).items():
        if name in off:
            continue
        label = "Claude Code (project, .mcp.json)" if name == "books" else f"Claude Code (project, .mcp.json: {name})"
        if name == "books" or _runs_bookbot(server):
            found.append((label, server, not _runs_bookbot(server) and (own or _of_repo(server, root))))
        elif own or _of_repo(server, root):
            found.append((label, server, True))
    oc = load(root / "opencode.json").get("mcp")
    for name, entry in ((oc.get("servers") if isinstance(oc, dict) else None) or {}).items():
        cmd = entry.get("command") if isinstance(entry, dict) else None
        if isinstance(cmd, list) and cmd:
            server = {"command": cmd[0], "args": cmd[1:]}
            if name == "books" or _runs_bookbot(server) or own or _of_repo(server, root):
                found.append((f"OpenCode (project, opencode.json: {name})", server,
                              not _runs_bookbot(server) and (own or _of_repo(server, root))))
    mine = (load(home / ".claude.json").get("projects") or {}).get(str(root)) or {}
    for name, server in servers(mine).items():
        if _runs_bookbot(server) or _of_repo(server, root):
            found.append((f"Claude Code (local, ~/.claude.json: {name})", server, not _runs_bookbot(server)))
    try:
        desk = servers(load(desktop_config(home, platform)))
    except Exception:  # noqa: BLE001  (no Claude Desktop on this system)
        desk = {}
    for name, server in desk.items():
        if str(root) in [str(a) for a in server.get("args", [])]:
            found.append((f"Claude Desktop ({name})", server, not _runs_bookbot(server)))
    if not found:
        if own:
            return [Row("client", "warn", "no MCP client starts the repo's own server (books.yaml: mcp.server: own)",
                        "Add your server to the config of your MCP client (.mcp.json of the repo for Claude Code). "
                        "`bookbot mcp setup` writes bookbot-mcp, not your server.")]
        return [Row("client", "warn", "no MCP client starts the server of these books",
                    "Run `bookbot mcp setup --client claude-code` (or opencode; generic prints the entry for any "
                    "other client), a dry run, then with --no-dry-run.")]
    rows = []
    for label, server, repo_own in found:
        cmd = str(server.get("command", ""))
        ok = Path(cmd).is_absolute() and Path(cmd).exists() or bool(shutil.which(cmd))
        env = server.get("env") or {}
        who = "the repo's own server: " if repo_own else ""
        rows.append(Row("client", "ok" if ok else "warn",
                        f"{label}: {who}{cmd} {' '.join(map(str, server.get('args', [])))}"
                        + ("; it gives BOOKBOT_MCP_TOKEN from the environment" if env and not repo_own else ""),
                        "" if ok else f"{cmd} is not found. " + (
                            "Fix the command of your server in the config of the client." if repo_own else
                            "Run `bookbot mcp setup` again: it writes the full path.")))
    return rows


def books_folder(root: Path | None) -> Path | None:
    """The books folder that doctor looks at, also when its books.yaml cannot be read. None: there is none."""
    from bookbot.config import ConfigError, find_root

    try:
        return find_root(root)
    except (OSError, ConfigError):
        return root


def run(root: Path | str | None = None, online: bool = False) -> dict:
    root = Path(root).expanduser() if root else None
    place = books_folder(root)  # Before the first git: a git in the books is never run.
    avoid = [place] if place is not None else []
    git = git_row(avoid=avoid)
    rows = [python_row(), uv_row(), git, path_row(), version_row(online, avoid=avoid), *cli_version_rows(avoid=avoid)]
    book_rows, books = books_rows(root)
    folder = Path(books.root) if books is not None else None
    if git.status == "ok":
        rows.append(identity_row(folder))
        if folder is not None:
            repo = repo_row(folder)
            rows += [repo, *([signing_row(folder)] if repo.status == "ok" else [])]
    rows += book_rows
    rows += mcp_rows(books)
    own = books is not None and books.mcp is not None and books.mcp.server == "own"
    rows += client_rows(folder, own=own)
    rows += household_row(folder)
    rows += folder_row(folder)
    rows += keychain_row(books)
    rows += [fava_row(), *dashboards_row(), *(first_page_rows(books) if books is not None else []),
             port_row(root=folder)]
    return {"ok": all(r.status != "fail" for r in rows), "bookbot_version": bookbot.__version__,
            "root": str(books.root) if books is not None else "", "checks": [asdict(r) for r in rows]}


# What a household reads on the page Settings, "Is everything OK?": check -> (what is wrong, the one thing to do), for a
# row that is no "ok". No path, no name and no command output comes out.
PLAIN = {
    "git": ("Git is not installed, or bookbot cannot find it. Without it nothing can be saved or taken back.",
            "Install Git, then close your books and open them again."),
    "git repo": ("Your books folder keeps no history yet, so nothing can be saved or taken back here.",
                 "Ask for help with step 5 of the setup guide: it starts the history."),
    "git identity": ("Git does not know your name yet, so it cannot save a change.",
                     "Ask for help with step 1 of the setup guide: it takes a name and an email."),
    "signing": ("Each save is signed, and the question for the passphrase may not be seen.",
                "If a save takes long, look for a window that asks for a passphrase."),
    "folder": ("Your books are in a folder that is synced or shared. That can damage them.",
               "Move the books to a plain folder on this computer, for example in your user folder."),
    "keychain": ("This computer has no keyring that bookbot can use, so it cannot keep the access to a bank.",
                 "Install the keyring of your system (on Linux: libsecret)."),
}
PLAIN_OK = "Your books are in a good place, and each change is saved in their history."


def household_rows(root: Path) -> list[dict[str, str]]:
    """The checks of the computer that matter to a household, in plain words, the problems first: {status, text, fix}.
    They read, and they ask git. The books themselves are checked by the page."""
    from bookbot.config import load_books

    git = git_row(avoid=[root])
    rows = [git]
    if git.status == "ok":
        repo = repo_row(root)
        rows += [repo, identity_row(root), *([signing_row(root)] if repo.status == "ok" else [])]
    rows += [*folder_row(root), *keychain_row(load_books(root))]
    order = {"fail": 0, "warn": 1}
    bad = sorted((r for r in rows if r.status in order and r.check in PLAIN), key=lambda r: order[r.status])
    said = [{"status": r.status, "text": PLAIN[r.check][0], "fix": PLAIN[r.check][1]} for r in bad]
    return said or [{"status": "ok", "text": PLAIN_OK, "fix": ""}]


MARK = {"ok": "ok  ", "warn": "WARN", "fail": "FAIL", "info": "info"}


def text(out: dict) -> str:
    lines = [f"bookbot doctor ({out['bookbot_version']})" + (f": {out['root']}" if out["root"] else ""), ""]
    for r in out["checks"]:
        lines.append(f"{MARK[r['status']]}  {r['check']}: {r['detail']}")
        if r["fix"] and r["status"] != "ok":
            lines.append(f"      fix: {r['fix']}".replace("\n", "\n           "))
    bad = [r for r in out["checks"] if r["status"] in ("fail", "warn")]
    lines += ["", "All good." if not bad else
              f"{sum(r['status'] == 'fail' for r in bad)} problem(s) and {sum(r['status'] == 'warn' for r in bad)} "
              "warning(s). Each one has its fix above."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bookbot doctor", allow_abbrev=False, description=__doc__.splitlines()[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("--root", default=None, help="the books folder (default: the repo of the current folder)")
    ap.add_argument("--online", action="store_true", help="also look for a newer release of bookbot (network)")
    ap.add_argument("--offline", action="store_true", help=argparse.SUPPRESS)  # The default since 0.5.0; still taken.
    ap.add_argument("--json", action="store_true", help="one JSON line, for an agent")
    args = ap.parse_args(argv)
    out = run(args.root, online=args.online and not args.offline)
    print(json.dumps(out, sort_keys=True) if args.json else text(out))
    return 0 if out["ok"] else 1
