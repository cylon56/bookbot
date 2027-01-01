"""Update bookbot, side by side, with a way back.

  bookbot update [--version X.Y.Z] [--root DIR] [--book ID] [--port 5077] [--no-dry-run] [--json]

A dry run by default: it says which version there is and what a real run would do. A real run:

  1. installs the version in ~/.bookbot/versions/<version>/, with a Python of its own (`uv tool install`, files copied).
     The version that runs is never changed. Nothing goes into AppData: Windows gives an app from its store another one.
  2. lets the new version run `check.all` on the books. It only reads. When that fails, nothing is switched.
  3. switches: ~/.bookbot/current.json names the new version, and `bookbot open` starts that one from then on.
  4. starts a helper of the new version. It asks the server of the books to close, starts the new one, and asks its
     `/_bookbot/health`. With no good answer in HEALTH_SECONDS, it goes back to the old version and says so.

What may be installed: a release tag (vX.Y.Z) of the public repository of bookbot, over https. The person can give the
number of a version, and nothing else: no address, no branch, no commit. bookbot asks the repository for its tags and
installs the commit of that tag. The question is `git ls-remote` with no settings of the person, no name of the computer
and no credential in it.

The books do not change here. The start of a new household server can save its new standard pages, as always.

A server closes for the helper with a file, not with a signal: Windows has none that a program can answer. `watch`
looks for `server-stop.json` in the state folder. It counts only when it names this very server, by the id that
`server-PORT.json` has.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bookbot import __version__, net, platform
from bookbot.generated import ignored_folder, replace_file

REPO = "https://github.com/cylon56/bookbot"  # The one place that a version comes from.
PACKAGE = "bookbot-ledger"
SPEC = PACKAGE + "[fava,mcp] @ git+" + REPO + "@{sha}"
VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")  # With fullmatch: ASCII digits only.
TAG = re.compile(r"([0-9a-f]{40})\trefs/tags/v([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})(\^\{\})?")
PYTHON = "3.13"
HOME = ".bookbot"  # In the home folder of the person.
POINTER = "current.json"
NEWS = "update.json"  # In the state folder of the books: the newest version that bookbot knows of.
NEWS_HEAD = {"app": "bookbot", "list": "update", "version": 1}
STOP = "server-stop.json"
HEALTH_SECONDS = 60.0
CLOSE_SECONDS = 120.0  # A server first ends the save or the check that it is in.
INSTALL_SECONDS = 1800
CHECK_SECONDS = 600
WENT_BACK = 3  # The exit code of the helper when the old version runs again.
Run = Callable[..., subprocess.CompletedProcess]


class UpdateError(Exception):
    """The update did not happen. The message says why, in plain words, and what runs now."""


def home_folder(home: Path | None = None) -> Path:
    return (home or Path.home()) / HOME


def key_of(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


def checked(version: str) -> str:
    """A version number, when it is one. Never an address, a branch or a path."""
    text = version[1:] if version[:1] == "v" else version
    if not VERSION.fullmatch(text):
        raise UpdateError("--version is the number of a release, for example 0.7.1. An address, a branch or a commit "
                          "is not taken")
    return ".".join(str(int(x)) for x in text.split("."))


# Which versions there are


def _question_env() -> dict[str, str]:
    """The environment of the question to GitHub: with no git settings of the person (they can hold a name, a token or
    another address), and no question at a terminal."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    bundle = net.validated_ca_bundle()
    ca = {"GIT_SSL_CAINFO": str(bundle), "SSL_CERT_FILE": str(bundle)} if bundle is not None else {}
    return {**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_USER_AGENT": "bookbot", "LC_ALL": "C", **ca}


def releases(run: Run = subprocess.run) -> dict[str, str]:
    """version -> the commit of its release tag. {}: bookbot cannot tell (no network, no Git)."""
    env = _question_env()
    try:
        with tempfile.TemporaryDirectory(prefix="bookbot-update-") as folder:  # No settings of a repo count there.
            out = run([platform.git_command(), "ls-remote", "--tags", REPO], cwd=folder, env=env,
                      capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
                      stdin=subprocess.DEVNULL, **platform.headless_kwargs())
    except (OSError, subprocess.SubprocessError):
        return {}
    if out.returncode != 0:
        return {}
    found: dict[str, str] = {}
    for line in out.stdout.splitlines():
        m = TAG.fullmatch(line)
        if m and (m.group(3) or m.group(2) not in found):  # "^{}": the commit behind a signed tag.
            found[m.group(2)] = m.group(1)
    return found


def look(state: Path, run: Run = subprocess.run, today: dt.date | None = None) -> bool:
    """Ask for the newest release and keep the answer for the page Settings. Only when the person asked, or once a day
    after they turned that on: the caller sees to it. False when there is no answer."""
    day = (today or dt.date.today()).isoformat()
    try:
        found = releases(run)
    except net.TLSError:
        return False
    latest = max(found, key=key_of, default="") or _news(state).get("latest", "")
    with contextlib.suppress(OSError):
        replace_file(ignored_folder(state) / NEWS, json.dumps({**NEWS_HEAD, "day": day, "latest": latest,
                                                               "good": bool(found)}) + "\n")
    return bool(found)


def _news(state: Path) -> dict[str, Any]:
    try:
        data = json.loads((state / NEWS).read_text(encoding="utf-8"))
        good = {k: data.get(k) for k in NEWS_HEAD} == NEWS_HEAD
        latest, day = str(data.get("latest", "")), str(data.get("day", ""))
        return {"latest": latest if VERSION.fullmatch(latest) else "", "good": data.get("good") is True,
                "day": day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""} if good else {}
    except (OSError, ValueError, AttributeError, RecursionError):
        return {}


def asked_on(state: Path, day: dt.date) -> bool:
    return _news(state).get("day") == day.isoformat()


def info(state: Path) -> dict[str, Any]:
    """{running, latest, ready, day, steps}: what the page says. It asks nobody."""
    news = _news(state)
    latest = news.get("latest", "")
    ready = bool(latest) and key_of(latest) > key_of(__version__)
    steps = ["Close this page.", "Open a terminal: on Windows PowerShell, on a Mac the app Terminal.",
             "Type: bookbot update --no-dry-run",
             "Wait for “Done”. If something does not work, bookbot goes back to the version that you have now.",
             "Open your books again with “My Books”."] if ready else []
    return {"running": __version__, "latest": latest, "ready": ready, "day": news.get("day", ""), "steps": steps}


def words(facts: dict[str, Any]) -> str:
    return (f"Version {facts['latest']} is ready. You use version {facts['running']}." if facts["ready"] else
            f"You use version {facts['running']}, and there is no newer one.")


# The versions on this computer


def place(version: str, home: Path | None = None) -> Path:
    return home_folder(home) / "versions" / checked(version)


def python_of(folder: Path, system: str | None = None) -> Path:
    """The Python of an installed version. On Windows pythonw is next to it (launch.server_command takes that one)."""
    tool = folder / "tools" / PACKAGE
    return tool / "Scripts" / "python.exe" if (system or sys.platform) == "win32" else tool / "bin" / "python"


def current(home: Path | None = None) -> str:
    """The version that ~/.bookbot/current.json names, when it is installed. The file names a number, never a path."""
    try:
        version = str(json.loads((home_folder(home) / POINTER).read_text(encoding="utf-8"))["version"])
        return version if VERSION.fullmatch(version) and python_of(place(version, home)).is_file() else ""
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return ""


def python_now(home: Path | None = None) -> str | None:
    """The Python of the version that `bookbot open` starts, or None: this one. An older one than this never counts."""
    version = current(home)
    return str(python_of(place(version, home))) if version and key_of(version) > key_of(__version__) else None


def in_use(home: Path | None = None) -> tuple[str, str]:
    """(the version that the books open with now, its Python): the one of the pointer, or this one."""
    python = python_now(home)
    return (current(home), python) if python is not None else (__version__, sys.executable)


def point_to(version: str, home: Path | None = None) -> None:
    """The switch, in one step. "": no version of this folder, so the one that the person installed."""
    path = home_folder(home) / POINTER
    if version:
        replace_file(path, json.dumps({"version": checked(version)}) + "\n")
    else:
        path.unlink(missing_ok=True)


def find_uv(environ: dict[str, str] | None = None, system: str | None = None, home: Path | None = None) -> str:
    """The full path of uv: in the places of its installers, and in the folders of the PATH. Never in this folder."""
    env = dict(os.environ) if environ is None else environ
    windows = (system or sys.platform) == "win32"
    name = "uv.exe" if windows else "uv"
    folders = [(home or Path.home()) / ".local" / "bin"]
    if windows and env.get("LOCALAPPDATA"):
        folders.append(Path(env["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Links")
    folders += [Path(p) for p in env.get("PATH", "").split(";" if windows else ":") if p]
    here = Path.cwd().resolve()
    for folder in folders:
        with contextlib.suppress(OSError):
            if folder.is_absolute() and folder.resolve() != here and (folder / name).is_file():
                return str(folder / name)
    raise UpdateError("uv is not installed, or bookbot cannot find it. It installs bookbot: see step 1 of "
                      "docs/setup-with-claude.md")


def own_env(**more: str) -> dict[str, str]:
    """The environment for the Python of another version: with no word of this one about where modules are."""
    return {**{k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}, **more}


def install_command(uv: str, sha: str) -> list[str]:
    return [uv, "tool", "install", "--force", "--python", PYTHON, "--with-executables-from", "beancount,beanquery,fava",
            SPEC.format(sha=sha)]


def install_env(folder: Path, home: Path | None = None) -> dict[str, str]:
    """All of a version goes into its own folder, and its Python too stays out of AppData. Copies, no links into a
    cache."""
    bundle = net.validated_ca_bundle()
    ca = {"GIT_SSL_CAINFO": str(bundle), "SSL_CERT_FILE": str(bundle)} if bundle is not None else {}
    return own_env(UV_TOOL_DIR=str(folder / "tools"), UV_TOOL_BIN_DIR=str(folder / "bin"),
                   UV_PYTHON_INSTALL_DIR=str(home_folder(home) / "python"), UV_LINK_MODE="copy", **ca)


def _say(text: str) -> None:
    print(text, flush=True)


def _quiet(run: Run, cmd: list[str], cwd: Path, env: dict[str, str], seconds: float) -> tuple[int, str]:
    try:
        out = run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                  timeout=seconds, check=False, stdin=subprocess.DEVNULL, **platform.headless_kwargs())
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return out.returncode, out.stdout or ""


def install(version: str, sha: str, home: Path | None = None, run: Run = subprocess.run,
            command: Callable[[str, str], list[str]] | None = None) -> Path:
    """Install a version in its own folder: its folder. command: for a test. A half of an install does not stay."""
    folder = place(version, home)
    ready = folder / "ready.json"
    if ready.is_file() and _version_of(folder, run) == version:
        return folder
    if folder.is_symlink() or folder.is_file():
        raise UpdateError(f"{folder} is in the way. Nothing was changed")
    if __file__ and Path(__file__).resolve().is_relative_to(folder.resolve()):
        raise UpdateError("this version runs now, so it is not installed again")
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        cmd = command(version, sha) if command is not None else install_command(find_uv(home=home), sha)
        code, _ = _quiet(run, cmd, folder, install_env(folder, home), INSTALL_SECONDS)
        if code != 0:
            raise UpdateError(f"version {version} could not be installed. Is there a network, and room on the disk? "
                              f"You still use version {in_use(home)[0]}")
        if _version_of(folder, run) != version:
            raise UpdateError(f"what was installed is not version {version}, so it is not used. You still use version "
                              f"{in_use(home)[0]}")
        replace_file(ready, json.dumps({"version": version, "commit": sha}) + "\n")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def _version_of(folder: Path, run: Run) -> str:
    code, out = _quiet(run, [str(python_of(folder)), "-P", "-m", "bookbot", "--version"], folder, own_env(), 60)
    return out.strip().removeprefix("bookbot ") if code == 0 else ""


def check(folder: Path, root: Path, run: Run = subprocess.run) -> None:
    """The new version reads the books and checks them. No command of books.yaml runs, and nothing is written."""
    env = own_env(BEANCOUNT_DISABLE_LOAD_CACHE="1", PYTHONDONTWRITEBYTECODE="1")
    code, out = _quiet(run, [str(python_of(folder)), "-P", "-m", "bookbot", "check.all", "--root", str(root),
                             "--no-commands"], folder, env, CHECK_SECONDS)
    try:
        good = code == 0 and json.loads(out.strip().splitlines()[-1]).get("ok") is True
    except (ValueError, IndexError, AttributeError):
        good = False
    if not good:
        raise UpdateError("the new version does not read your books without a problem, so bookbot did not switch to "
                          "it. You still use the version that you had. Run `bookbot check.all` to see if the books "
                          "are fine")


# The server


def server_file(state: Path, port: int) -> Path:
    return state / f"server-{port}.json"


def watch(state: Path, port: int, stop: Callable[[], None], every: float = 0.5) -> Callable[[], None]:
    """For a server that starts: keep its id in the state folder, and call stop when STOP names that id. Returns what
    ends the watch."""
    me, done = secrets.token_urlsafe(18), threading.Event()
    ignored_folder(state)
    replace_file(server_file(state, port), json.dumps({"id": me, "version": __version__}) + "\n")

    def look_for_it() -> None:
        while not done.wait(every):
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError, RecursionError):
                if json.loads((state / STOP).read_text(encoding="utf-8"))["id"] == me:
                    (state / STOP).unlink(missing_ok=True)
                    stop()
                    return

    threading.Thread(target=look_for_it, name="bookbot-stop", daemon=True).start()

    def end() -> None:
        done.set()
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, RecursionError):
            if json.loads(server_file(state, port).read_text(encoding="utf-8"))["id"] == me:
                server_file(state, port).unlink(missing_ok=True)

    return end


def ask_to_close(state: Path, port: int) -> bool:
    """Ask the server on the port to close. False when it left no id: then it is not one that can be asked."""
    try:
        it = json.loads(server_file(state, port).read_text(encoding="utf-8"))["id"]
        replace_file(ignored_folder(state) / STOP, json.dumps({"id": str(it)}) + "\n")
        return True
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False


class Restart:
    """The work of the helper: close the old server, start the new one, and go back when it gives no good answer."""

    def __init__(self, root: Path, book: str, port: int, version: str, old_python: str, old_version: str, before: str,
                 home: Path | None = None, popen: Callable[..., Any] = subprocess.Popen,
                 health: Callable[[int], dict | None] | None = None, seconds: float = HEALTH_SECONDS,
                 close_seconds: float = CLOSE_SECONDS, sleep: Callable[[float], None] = time.sleep) -> None:
        from bookbot.config import names_of
        from bookbot.launch import ask_health

        self.root, self.book, self.port, self.version = root, book, port, version
        self.old_python, self.old_version, self.before, self.home = old_python, old_version, before, home
        self.popen, self.health, self.sleep = popen, health or ask_health, sleep
        self.seconds, self.close_seconds = seconds, close_seconds
        self.state = root / names_of(root).lock_dir

    def ours(self) -> dict[str, Any]:
        """The health of the server of these books on the port, or {}."""
        from bookbot.fava.household_wsgi import folder_id

        found = self.health(self.port) or {}
        return found if found.get("folder") == folder_id(self.root) and found.get("mode") == "household" else {}

    def _start(self, python: str) -> Any:
        from bookbot.launch import LOG_ENV, server_command

        return self.popen(server_command(self.root, self.book, self.port, python), cwd=str(self.root),
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          env=own_env(**{LOG_ENV: "1"}), **platform.detached_kwargs())

    def _wait(self, good: Callable[[], bool], seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if good():
                return True
            self.sleep(0.25)
        return good()

    def _close(self) -> bool:
        return ask_to_close(self.state, self.port) and self._wait(lambda: self.health(self.port) is None,
                                                                  self.close_seconds)

    def run(self) -> str:
        """"": the new version runs. Else why it does not, in plain words: then the old one does."""
        was_open = bool(self.ours())
        if not was_open and self.health(self.port) is not None:
            return self._back(None, False, f"another program uses the port {self.port}")
        if was_open and not self._close():
            return self._back(None, False, "your open books did not close")
        process = self._start(sys.executable)
        good = self._wait(lambda: self.ours().get("version") == self.version, self.seconds)
        if not good:
            return self._back(process, was_open, "the new version did not open your books")
        if not was_open:
            self._close()
        return ""

    def _back(self, process: Any, reopen: bool, why: str) -> str:
        """Go back to the old version."""
        point_to(self.before, self.home)
        if process is not None and process.poll() is None:
            if not (self.ours() and self._close()):
                if sys.platform == "win32":
                    platform.stop_windows_tree(process, 10)
                else:
                    from bookbot.launch import _stop

                    _stop(process)
        if reopen:
            self._wait(lambda: self.health(self.port) is None, 10)
            self._start(self.old_python)
            if not self._wait(lambda: self.ours().get("version") == self.old_version, self.seconds):
                why += ", and the old one did not open them again: open your books yourself"
        return why


def _helper(argv: list[str]) -> int:
    """`python -m bookbot.update --restart ...`, in the new version. Not for a person."""
    ap = argparse.ArgumentParser(prog="python -m bookbot.update", allow_abbrev=False)
    ap.add_argument("--restart", action="store_true", required=True)
    for name in ("--root", "--book", "--old-python", "--old-version"):
        ap.add_argument(name, required=True)
    ap.add_argument("--before", default="")
    ap.add_argument("--port", type=int, required=True)
    args = ap.parse_args(argv)
    why = Restart(Path(args.root), args.book, args.port, __version__, args.old_python, args.old_version,
                  args.before).run()
    _say(json.dumps({"ok": not why, "why": why}))
    return WENT_BACK if why else 0


# The command


def _refuse_if_hosted() -> None:
    from bookbot.config import is_hosted

    if is_hosted():
        raise UpdateError("self-update is disabled when BOOKBOT_HOSTED=1")


def update(root: Path, book: str, port: int, version: str, sha: str, *, home: Path | None = None,
           run: Run = subprocess.run, command: Callable[[str, str], list[str]] | None = None,
           say: Callable[[str], None] = _say) -> str:
    """Do it: install, check, switch, restart. The text for the person. UpdateError when the old version stays."""
    _refuse_if_hosted()
    before, (old_version, old_python) = current(home), in_use(home)
    say(f"Installing version {version} beside the one that you have. This can take some minutes.")
    folder = install(version, sha, home, run, command)
    say("The new version checks your books. It changes nothing.")
    check(folder, root, run)
    point_to(version, home)
    say("Opening your books with the new version.")
    here = Restart(root, book, port, version, old_python, old_version, before, home)
    was_open = bool(here.ours())
    helper = [str(python_of(folder)), "-P", "-m", "bookbot.update", "--restart", "--root", str(root), "--book", book,
              "--port", str(port), "--old-python", old_python, "--old-version", old_version, "--before", before]
    code, out = _quiet(run, helper, folder, own_env(), CLOSE_SECONDS + 3 * HEALTH_SECONDS + 60)
    if code == 0:
        return f"Done. Your books open with version {version} from now on."
    point_to(before, home)  # Also when the helper itself did not run to its end.
    try:
        why = str(json.loads(out.strip().splitlines()[-1])["why"])
    except (ValueError, IndexError, KeyError, TypeError):
        why = "the new version did not start"
        if was_open and not here.ours():  # The helper stopped after it had closed the old server.
            why = here._back(None, True, why)
    raise UpdateError(f"{why}. bookbot went back, and you still use version {old_version}")


def start(root: Path, book: str, version: str, popen: Callable[..., Any] = subprocess.Popen) -> None:
    """Start `bookbot update` in the background, for the page. The household server calls it only while its gate is open
    (household_actions.UPDATE_GATE_OPEN)."""
    _refuse_if_hosted()
    popen([sys.executable, "-P", "-m", "bookbot", "update", "--version", checked(version), "--root", str(root),
           "--book", book, "--no-dry-run"], cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL, **platform.detached_kwargs())


def main(argv: list[str] | None = None, *, run: Run = subprocess.run, home: Path | None = None,
         command: Callable[[str, str], list[str]] | None = None) -> int:
    """`bookbot update`. run, home and command: for a test."""
    from bookbot.launch import PORT, PORTS, LaunchError, pick_book

    ap = argparse.ArgumentParser(prog="bookbot update", allow_abbrev=False, description="Install a newer version of "
                                 "bookbot beside this one, check it, and switch to it. A dry run by default.")
    ap.add_argument("--version", default="", help="the number of a release (default: the newest one)")
    ap.add_argument("--root", default=None, help="the books folder (default: the repo of the current folder)")
    ap.add_argument("--book", default="", help="the book id (default: the only book of books.yaml)")
    ap.add_argument("--port", type=int, default=PORT, help="the port of your open books (default: %(default)s)")
    ap.add_argument("--no-dry-run", action="store_true", help="do it. Default: only say what would happen")
    ap.add_argument("--json", action="store_true", help="one JSON line at the end")
    args = ap.parse_args(argv)
    from bookbot.config import ConfigError, find_root

    out: dict[str, Any] = {"ok": False, "running": __version__, "version": "", "dry_run": not args.no_dry_run,
                           "updated": False, "message": ""}

    def end(message: str, code: int, **more: Any) -> int:
        out.update(message=message, ok=code == 0, **more)
        print(json.dumps(out, sort_keys=True) if args.json else f"bookbot update: {message}" if code else message)
        return code

    try:
        _refuse_if_hosted()
        wanted = checked(args.version) if args.version else ""
        if not PORTS[0] <= args.port <= PORTS[1]:
            raise UpdateError(f"--port is a number from {PORTS[0]} to {PORTS[1]}")
        root = (Path(args.root).expanduser() if args.root else find_root()).resolve()
        book = pick_book(root, args.book).id
        found = releases(run)
        if not found:
            raise UpdateError("bookbot could not look for a new version: there is no network, or no Git. Try again "
                              "later")
        version = wanted or max(found, key=key_of)
        if version not in found:
            raise UpdateError(f"there is no release {version} of bookbot")
        out["version"], used = version, in_use(home)[0]
        out["running"] = used
        if key_of(version) <= key_of(used):
            if wanted and version != used:
                raise UpdateError(f"version {version} is older than the one that you use ({used})")
            return end(f"You use version {used}, and there is no newer one.", 0)
        if not args.no_dry_run:
            return end(f"Version {version} is ready. You use version {used}. Nothing was changed. A real run "
                       f"installs it in {place(version, home)}, checks your books with it, and goes back when "
                       "something does not work. To do it, run: bookbot update --no-dry-run", 0)
        say = (lambda text: None) if args.json else _say
        said = update(root, book, args.port, version, found[version], home=home, run=run, command=command, say=say)
        return end(said, 0, updated=True)
    except (UpdateError, LaunchError, ConfigError, FileNotFoundError, net.TLSError) as e:
        return end(f"{e}.", 2)
    except OSError as e:
        return end(f"this computer refused a step ({e.strerror or type(e).__name__}). You still use version "
                   f"{in_use(home)[0]}.", 2)


if __name__ == "__main__":
    sys.exit(_helper(sys.argv[1:]))
