"""Open the books with no terminal skills: `bookbot fava` starts Fava and opens the browser, `bookbot open` opens the
books that run already or starts them, and `bookbot shortcut` writes a double-click launcher.

  bookbot fava [--book ID] [--port 5077] [--strict-port] [--no-browser] [--household | --read-only] [--root DIR]
      Start Fava for the book on 127.0.0.1 only (never another address), on the port (1024 to 65535) or the next free
      one, print where it is, and open the Dashboards page in the browser. Ctrl+C (or a SIGTERM) stops it, and Fava
      with it. A book with no transaction yet opens the main page of Fava: fava-dashboards (2.x) refuses a book with
      no transaction ("no transactions found"), before the dashboards run. --strict-port: a port that is taken is an
      error, and no other port is tried.
      --household and --read-only serve one app from this process (bookbot.fava.household_wsgi): Fava, made read-only in
      both, behind a wall, and the routes of bookbot at /_bookbot/. With --household the pages of bookbot can save,
      after a preview. With --read-only nothing can: it is the one mode for a browser agent (SECURITY.md).
  bookbot open [--book ID] [--port 5077] [--strict-port] [--no-browser] [--root DIR]
      Open the books in the browser. When a server of this books folder runs on the port, open it. When nothing answers
      there, start `bookbot fava --household --strict-port` in the background, wait until it answers, and open it. When
      another program or another books folder has the port, say so and start nothing: it never tries another port, with
      --strict-port or without. After `bookbot update` it starts the server of the new version (bookbot.update).
  bookbot shortcut [--book ID] [--claude] [--dest DIR] [--platform auto|darwin|linux|win32] [--replace] [--no-dry-run]
                   [--root DIR] [--json]
      One launcher for the books folder: "My Books" runs `bookbot open`. --claude: one more, "My Books (Claude)", which
      opens Claude Code there. A dry run by default: it shows each file and writes nothing. macOS: .command files;
      Linux: .desktop files; Windows: .cmd files. The default folder is the Desktop. A launcher that is there already is
      never overwritten, unless --replace: then only a file that bookbot wrote (it holds MARKER), and only when each of
      them is: a file with no marker, a link or a folder at one of the paths, and nothing is written at all. --replace
      also removes the launchers of older versions (OLDER) that hold MARKER, and no other file.
  bookbot shortcut --sign-in [--remove] [--port 5077] [--no-dry-run] [--root DIR] [--book ID] [--json]
      Open the books in the background at each sign-in: a task of the Windows Task Scheduler, or a LaunchAgent of macOS
      (bookbot.pipeline.schedule). A dry run by default: it shows the definition. --remove takes it away again.

The launchers start Claude Code as a person would in a terminal: they never pass a flag that skips its questions
(no --dangerously-skip-permissions, no --permission-mode). A path with a control character (a new line, a tab) is
refused, so a launcher can never run a second command; on Windows a `"`, `%` or `^` is refused too, and the .cmd
file turns delayed expansion off (`!` stays a plain character). This module opens the browser only from `bookbot fava`
and `bookbot open`, commands that the person runs: the MCP server never does.
"""

from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path

HOST = "127.0.0.1"  # Fava listens here only.
PORT = 5077
PORTS_TRIED = 20  # The port and the next ones, until one is free.
WAIT = 20.0  # Seconds to wait for Fava to listen before the browser opens anyway.
OPEN_WAIT = 90.0  # Seconds that `bookbot open` waits for its new server: the first start can check and save new pages.
LOG_ENV = "BOOKBOT_SERVER_LOG"  # 1: the server writes its log to the file, as with no terminal (bookbot open sets it).
SILENT = {"silent": True}  # What ask_health says of a port that takes a connection and does not answer in time.
SILENT_WAIT = 20.0  # Seconds until `bookbot open` takes such a port for another program: a server of bookbot may start.
NO_FAVA = ("Fava is not installed. Install bookbot with the fava extra: uv tool install 'bookbot-ledger[fava,mcp]' "
           "(see the README of bookbot), then try again.")
EMPTY = "No transactions yet — import your first statement to see your dashboards."
PLATFORMS = ("darwin", "linux", "win32")
MARKER = "Written by `bookbot shortcut`"  # In each launcher: --replace overwrites only a file that holds it.
FORBIDDEN_FLAGS = ("--dangerously-skip-permissions", "--permission-mode", "--allow-dangerously-skip-permissions")
PORTS = (1024, 65535)  # --port: no port below 1024 (they need root).
TITLE = re.compile(r'^option\s+"title"\s+"((?:[^"\\]|\\.)*)"', re.M)
TXN = re.compile(r"^\d{4}-\d{2}-\d{2}\s+(?:\*|!|txn)(?:\s|$)", re.M)
DASHBOARDS_LINE = re.compile(r'^\d{4}-\d{2}-\d{2}\s+custom\s+"fava-extension"\s+"fava_dashboards"', re.M)


class LaunchError(Exception):
    """The command cannot go on. The message says why and what to do. Nothing was started or written."""


# bookbot fava


# The first parts of an address that Fava and bookbot use themselves: a book cannot have one of them as its address.
RESERVED_SLUGS = frozenset({"static", "jump", "toggle", "_bookbot"})


def slugify(text: str) -> str:
    """The part of the URL that Fava gives a book: its title, the way fava.util.slugify makes it."""
    text = re.sub(r"[^\s\w-]", "", unicodedata.normalize("NFKC", text)).strip().lower()
    return re.sub(r"[-\s]+", "-", text)


def free_port(start: int, taken: Callable[[int], bool] | None = None) -> int:
    """The first port from start that nothing listens on (bookbot.doctor.port_taken), on 127.0.0.1."""
    if taken is None:
        from bookbot.doctor import port_taken

        taken = port_taken
    for port in range(start, min(start + PORTS_TRIED, 65536)):
        if not taken(port):
            return port
    raise LaunchError(f"the ports {start} to {start + PORTS_TRIED - 1} are all taken. Close another Fava, or give "
                      "--port with another number")


def in_use(port: int) -> bool:
    """True when a program has the port of 127.0.0.1. The old connections of a server that ended just now do not count:
    a new server can take the port at once (household_wsgi.HouseholdServer binds in the same way)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":  # There this option would share the port of a running program.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
        except OSError:
            return True
    return _listening(port)


def one_port(port: int, taken: Callable[[int], bool] = in_use) -> int:
    """--strict-port: this port, or a LaunchError that names it."""
    if taken(port):
        raise LaunchError(f"the port {port} is taken. Close the program that uses it, or give --port with another "
                          "number")
    return port


def fava_command(which: Callable[[str], str | None] = shutil.which, executable: str | None = None) -> str | None:
    """The full path of fava: the one next to this Python (the same install as bookbot), else the one on the PATH."""
    here = Path(executable or sys.executable).parent
    for name in ("fava.exe", "fava") if sys.platform == "win32" else ("fava", "fava.exe"):
        if (here / name).is_file():
            return str(here / name)
    found = which("fava")
    return str(Path(found).absolute()) if found else None


def has_transactions(*folders: Path) -> bool:
    """True when a .beancount file in one of the folders (or below it) has a transaction. A text search, so a book of
    any size is checked fast. A file in two of the folders is read once."""
    paths = sorted({p.resolve() for folder in folders if folder.is_dir() for p in folder.rglob("*.beancount")})
    for path in paths:
        try:
            if TXN.search(path.read_text(encoding="utf-8", errors="replace")):
                return True
        except OSError:
            continue
    return False


def pick_book(root: Path | str, book: str = ""):
    """The book of books.yaml: the one named, or the only one. LaunchError for an unknown name, for no book, and for
    more than one book with no name."""
    from bookbot.config import load_books

    books = load_books(root)
    ids = list(books.books)
    if not ids:
        raise LaunchError("books.yaml has no book")
    if book and book not in books.books:
        raise LaunchError(f"no book {book!r} in books.yaml (books: {', '.join(ids)})")
    if not book and len(ids) > 1:
        raise LaunchError(f"books.yaml has more than one book: give --book ({', '.join(ids)})")
    return books.books[book or ids[0]]


def fava_plan(root: Path | str, book: str = "", port: int = PORT, *, taken: Callable[[int], bool] | None = None,
              fava: str | None = None, browser: bool = True, read_only: bool = False, household: bool = False,
              strict_port: bool = False) -> dict:
    """What `bookbot fava` runs, as data: the command, the port, the URL to open and the message. Starts nothing.
    mode: "" for a Fava of its own (`command` starts it), else the mode of the app that this process serves (then there
    is no command, and "/" leads to the first page of the preferences)."""
    if household and read_only:
        raise LaunchError("give --household or --read-only, not both")
    mode = "household" if household else "read-only" if read_only else ""
    if not PORTS[0] <= port <= PORTS[1]:
        raise LaunchError(f"--port is a number from {PORTS[0]} to {PORTS[1]}, not {port}")
    b = pick_book(root, book)
    main = b.main_path
    if not main.is_file():
        raise LaunchError(f"the main file of the book {b.id} is not there: {main}")
    text = main.read_text(encoding="utf-8", errors="replace")
    found = TITLE.search(text)
    slug = urllib.parse.quote(slugify(found.group(1))) if found else ""  # A title with é or a space: a safe URL.
    if taken is None and (mode or strict_port):
        taken = in_use
    chosen = one_port(port, taken or in_use) if strict_port else free_port(port, taken)
    base = f"http://{HOST}:{chosen}/"
    empty = not has_transactions(b.ledger_path, main.parent)
    page = base + (f"{slug}/" if slug else "")
    if slug and not empty and DASHBOARDS_LINE.search(text):
        page = f"{base}{slug}/extension/FavaDashboards/"
    if mode:
        page = base
    lines = [f"Opening your books in your browser at {page}" if browser else f"Your books are at {page}"]
    if chosen != port:
        lines.append(f"(The port {port} is taken, so this Fava uses {chosen}.)")
    if empty:
        lines.append(EMPTY)
    lines.append("Press Ctrl+C when you're done.")
    if read_only:
        lines.insert(-1, "Read-only: nothing can change through Fava (its editor and the Bookbot page are off).")
    if household:
        lines.insert(-1, f"If a page does not work, open {base}_bookbot/help")
    command = [fava, "--host", HOST, "--port", str(chosen), str(main)] if fava and not mode else []
    return {"ok": True, "book": b.id, "main": str(main), "port": chosen, "url": page, "empty": empty, "mode": mode,
            "command": command, "message": "\n".join(lines)}


def _listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        try:
            s.connect((HOST, port))
        except OSError:
            return False
    return True


def fava_main(argv: list[str] | None = None, *, popen: Callable = subprocess.Popen,
              opener: Callable[[str], object] = webbrowser.open, listening: Callable[[int], bool] = _listening,
              fava: str | None = None, serve: Callable[..., int] | None = None) -> int:
    """`bookbot fava`. popen, opener, listening, fava and serve: for a test."""
    ap = argparse.ArgumentParser(prog="bookbot fava", allow_abbrev=False, description=__doc__.splitlines()[0])
    ap.add_argument("--book", default="", help="the book id (default: the only book of books.yaml)")
    ap.add_argument("--port", type=int, default=PORT, help=f"the port to try first, {PORTS[0]} to {PORTS[1]} "
                    "(default: %(default)s)")
    ap.add_argument("--strict-port", action="store_true", help="a port that is taken is an error: try no other port")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--household", action="store_true", help="the pages of bookbot can save, after a preview. Fava "
                       "itself is read-only")
    modes.add_argument("--read-only", action="store_true", help="no change through Fava or bookbot at all (its editor "
                       "and the Bookbot page are off): the mode for a browser agent")
    ap.add_argument("--root", default=None, help="the books folder (default: the repo of the current folder)")
    args = ap.parse_args(argv)
    from bookbot.config import ConfigError, find_root

    try:
        root = Path(args.root).expanduser() if args.root else find_root()
        plan = fava_plan(root, args.book, args.port, fava=fava or fava_command(), browser=not args.no_browser,
                         read_only=args.read_only, household=args.household, strict_port=args.strict_port)
        if plan["mode"]:
            return (serve or serve_app)(root, plan, args.port, strict_port=args.strict_port,
                                        opener=None if args.no_browser else opener)
    except (LaunchError, ConfigError, FileNotFoundError, OSError) as e:
        print(f"bookbot fava: {e}", file=sys.stderr)
        return 2
    if not plan["command"]:
        print(f"bookbot fava: {NO_FAVA}", file=sys.stderr)
        return 2
    print(plan["message"], flush=True)
    process = popen(plan["command"])
    stopped = False
    previous = None

    def on_term(signum, frame):  # SIGTERM (a closed window, a service stop): stop as Ctrl+C does.
        raise KeyboardInterrupt

    try:
        previous = signal.signal(signal.SIGTERM, on_term)
    except (ValueError, OSError):  # Not the main thread: Ctrl+C and the finally still stop Fava.
        previous = None
    try:
        if not args.no_browser:
            end = time.monotonic() + WAIT
            while time.monotonic() < end and process.poll() is None and not listening(plan["port"]):
                time.sleep(0.25)
            if process.poll() is None:
                opener(plan["url"])
        code = process.wait()
        stopped = True
        return code
    except KeyboardInterrupt:
        return 0
    finally:
        if not stopped:  # Ctrl+C, a SIGTERM or an error: Fava is never left running alone.
            _stop(process)
            print("\nFava stopped. Your books are saved.")
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def _stop(process) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


# bookbot fava --household and --read-only: the app of bookbot, in this process


def serve_app(root: Path | str, plan: dict, first_port: int, *, strict_port: bool = False,
              opener: Callable[[str], object] | None = None, started: Callable[[object], None] | None = None) -> int:
    """Serve bookbot.fava.household_wsgi until Ctrl+C or a SIGTERM. started: for a test, called with the server when it
    listens. LaunchError when no port is free or Fava is not installed: then nothing listens."""
    try:
        import fava.application  # noqa: F401

        from bookbot.fava import household_wsgi
    except ImportError as e:
        raise LaunchError(NO_FAVA) from e
    from bookbot.config import load_books
    from bookbot.write.lock import held_names

    household = plan["mode"] == "household"
    folder = load_books(root).root
    to_file = household_wsgi.give_streams() or os.environ.get(LOG_ENV) == "1"
    state = folder / load_books(root).names.lock_dir
    # Read-only changes no file of the books folder at all, so it has no log file there, also with no terminal.
    household_wsgi.set_up_log(state if to_file and household else None)
    for name in held_names(folder):  # This server is no child of a writer: it takes the ledger lock itself.
        os.environ.pop(name, None)
    port, server = plan["port"], None
    while server is None:
        app = household_wsgi.make_app(folder, plan["book"], port, plan["mode"])
        try:
            server = household_wsgi.make_server(app)
        except OSError:  # Another program took the port since the plan.
            if strict_port or port + 1 >= min(first_port + PORTS_TRIED, PORTS[1] + 1):
                raise LaunchError(f"the port {port} is taken. Close the program that uses it, or give --port with "
                                  "another number") from None
            port = free_port(port + 1, in_use)
    message = plan["message"].replace(f"{HOST}:{plan['port']}/", f"{HOST}:{port}/")
    url = plan["url"].replace(f":{plan['port']}/", f":{port}/")
    previous = None
    ends: list[Callable[[], None]] = []

    def on_term(signum, frame):  # As Ctrl+C.
        raise KeyboardInterrupt

    try:
        previous = signal.signal(signal.SIGTERM, on_term)
    except (ValueError, OSError):  # Not the main thread.
        previous = None
    try:
        if household:
            from bookbot import update
            from bookbot.dashboards.custom import upgrade_pages
            from bookbot.fava.household_jobs import recover

            recover(app.house)  # What a server that was stopped in the middle of a refresh left.
            app.house.clean_uploads()
            app.house.upgrade = upgrade_pages(folder, plan["book"])
            ends.append(update.watch(state, port, server.shutdown))
            app.house.start_clock()
        print(message, flush=True)
        household_wsgi.log.info("started: bookbot %s, %s, port %s", household_wsgi.__version__, plan["mode"], port)
        if started is not None:
            started(server)
        if opener is not None:  # The port listens already, so the page waits for its answer.
            threading.Thread(target=opener, args=(url,), daemon=True).start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        for end in ends:
            end()
        if app.house.busy():  # The threads of the server end with Python: not in a write, and not in a job.
            print("\nbookbot still saves a change. It ends when that is done.", flush=True)
        app.house.close()
        household_wsgi.log.info("stopped")
        print("\nFava stopped. Your books are saved.", flush=True)
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
    return 0


# bookbot open


def ask_health(port: int, timeout: float = 3.0) -> dict | None:
    """What answers at the port of 127.0.0.1: the health of a bookbot server, SILENT when nothing comes in time, {} for
    anything else, and None when nothing listens. No proxy of the environment gets the request. No redirect is
    followed."""

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    if not _listening(port):
        return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(f"http://{HOST}:{port}/_bookbot/health", timeout=timeout) as answer:
            data = json.loads(answer.read(64 * 1024).decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException) as e:
        late = isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)
        return dict(SILENT) if late else {}
    return data if isinstance(data, dict) and data.get("app") == "bookbot" else {}


def server_command(root: Path, book: str, port: int, executable: str | None = None) -> list[str]:
    """The command of the background server. On Windows pythonw, so that no black window stays open. -P: no file of the
    books folder can stand in for a module."""
    python = Path(executable or sys.executable)
    quiet = python.with_name("pythonw.exe")
    if sys.platform == "win32" and quiet.is_file():
        python = quiet
    return [str(python), "-P", "-m", "bookbot", "fava", "--household", "--strict-port", "--no-browser", "--port",
            str(port), "--root", str(root), "--book", book]


def open_main(argv: list[str] | None = None, *, popen: Callable = subprocess.Popen,
              opener: Callable[[str], object] = webbrowser.open, health: Callable[[int], dict | None] = ask_health,
              wait: float = OPEN_WAIT, sleep: Callable[[float], None] = time.sleep) -> int:
    """`bookbot open`. popen, opener, health, wait and sleep: for a test."""
    ap = argparse.ArgumentParser(prog="bookbot open", allow_abbrev=False, description="Open the books in the browser: "
                                 "the ones that are open already, or a new server in the background.")
    ap.add_argument("--book", default="", help="the book id (default: the only book of books.yaml)")
    ap.add_argument("--port", type=int, default=PORT, help=f"the port, {PORTS[0]} to {PORTS[1]} (default: %(default)s)")
    ap.add_argument("--strict-port", action="store_true", help="use this port and no other. It always does")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--root", default=None, help="the books folder (default: the repo of the current folder)")
    args = ap.parse_args(argv)
    from bookbot.config import ConfigError, find_root

    def fail(why: object) -> int:
        print(f"bookbot open: {why}", file=sys.stderr)
        return 2

    try:
        if not PORTS[0] <= args.port <= PORTS[1]:
            raise LaunchError(f"--port is a number from {PORTS[0]} to {PORTS[1]}, not {args.port}")
        root = (Path(args.root).expanduser() if args.root else find_root()).resolve()
        book = pick_book(root, args.book)
        if not book.main_path.is_file():
            raise LaunchError(f"the main file of the book {book.id} is not there: {book.main_path}")
        if importlib.util.find_spec("fava") is None:
            raise LaunchError(NO_FAVA)
    except (LaunchError, ConfigError, FileNotFoundError, OSError) as e:
        return fail(e)
    from bookbot.fava.household_wsgi import folder_id

    url = f"http://{HOST}:{args.port}/"
    other = "Close it, or give --port with another number. Nothing was started"

    def show(found: dict) -> int:
        """The answer to a server on the port: 0 when it has these books (the browser opens), else 2."""
        if not found or found == SILENT:
            return fail(f"another program uses the port {args.port}. {other}")
        if found.get("folder") != folder_id(root):
            return fail(f"another books folder is open on the port {args.port}. {other}")
        if found.get("book") != folder_id(root, book.id):
            return fail(f"another book of this folder is open on the port {args.port}. {other}")
        note = " They are open for reading only." if found.get("mode") == "read-only" else ""
        print(f"Your books are open at {url}{note}", flush=True)
        if not args.no_browser:
            opener(url)
        return 0

    found = health(args.port)
    end = time.monotonic() + min(wait, SILENT_WAIT)
    while found == SILENT and time.monotonic() < end:
        sleep(0.25)
        found = health(args.port)
    if found is not None:
        return show(found)
    from bookbot import platform, update

    newer = update.python_now()
    env = {**(update.own_env() if newer else os.environ), LOG_ENV: "1"}
    process = popen(server_command(root, book.id, args.port, newer), cwd=str(root), stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, **platform.detached_kwargs())
    end = time.monotonic() + wait
    while time.monotonic() < end:
        ended = process.poll() is not None  # Before the question: a server that lost the port to another one of these.
        found = health(args.port)
        if found and found != SILENT:
            return show(found)
        if ended:
            return show(found) if found is not None else fail(
                "the books did not open. Run `bookbot doctor`, or `bookbot fava --household` to see why")
        sleep(0.25)
    _stop(process)
    return fail("the books did not open in time. Run `bookbot fava --household` to see why")


# bookbot shortcut


# (the launcher of the books, the one of Claude Code)
NAMES = {
    "darwin": ("My Books.command", "My Books (Claude).command"),
    "linux": ("my-books.desktop", "my-books-claude.desktop"),
    "win32": ("My Books.cmd", "My Books (Claude).cmd"),
}
# The launchers that bookbot 0.6 wrote besides the one of Claude Code. --replace removes them.
OLDER = {
    "darwin": ("My Books (Dashboards).command", "My Books (Summary).command"),
    "linux": ("my-books-dashboards.desktop", "my-books-summary.desktop"),
    "win32": ("My Books (Dashboards).cmd", "My Books (Summary).cmd"),
}
BOOKS_WHAT = "opens your books in the browser, on this computer only (bookbot open)."


def platform_of(given: str = "auto", current: str | None = None) -> str:
    current = current or sys.platform
    p = current if given == "auto" else given
    p = "linux" if p.startswith("linux") else p
    if p not in PLATFORMS:
        raise LaunchError(f"launchers are for macOS (darwin), Linux and Windows (win32), not {p}")
    return p


def safe_path(text: str, what: str, platform: str) -> str:
    """A path for a launcher. A control character (a new line, a tab, ...) is refused: in a launcher it could end
    the line and start another command. On Windows a `"` or a `%` is refused too (cmd.exe reads them)."""
    if any(unicodedata.category(c) == "Cc" for c in text):
        raise LaunchError(f"{what} has a control character (a new line or a tab): {text!r}. A launcher cannot use it")
    if platform == "win32" and any(c in text for c in '"%^'):
        raise LaunchError(f'{what} has a ", a % or a ^: {text!r}. A Windows launcher cannot use it safely')
    return text


def sh_quote(text: str) -> str:
    """A word for sh, in single quotes (a ' becomes '\\'')."""
    return "'" + text.replace("'", "'\\''") + "'"


def desktop_value(text: str) -> str:
    """A string value of a .desktop file (freedesktop Desktop Entry): a backslash is written \\\\."""
    return text.replace("\\", "\\\\")


def desktop_arg(text: str) -> str:
    """One argument of the Exec key of a .desktop file: in double quotes, with " ` $ \\ escaped by a backslash, then
    the string escape of the value (desktop_value), and % written %%."""
    quoted = '"' + re.sub(r'(["`$\\])', r"\\\1", text) + '"'
    return desktop_value(quoted).replace("%", "%%")


def _command_of(name: str, which: Callable[[str], str | None]) -> str:
    found = which(name)
    return str(Path(found).absolute()) if found else name


def bookbot_command(which: Callable[[str], str | None] = shutil.which, executable: str | None = None) -> str:
    """The full path of bookbot: the one next to this Python, else the one on the PATH, else `bookbot`."""
    here = Path(executable or sys.executable).parent
    for name in ("bookbot", "bookbot.exe"):
        if (here / name).is_file():
            return str(here / name)
    return _command_of("bookbot", which)


def launchers(root: Path | str, platform: str, *, claude: str = "", bookbot: str, book: str = "") -> dict[str, str]:
    """The launcher of the books, and with `claude` (its command) the one of Claude Code: file name -> text. Each path
    is checked (safe_path) and quoted for that platform. No launcher passes a flag that skips the questions of Claude
    Code: the arguments of each command are checked (FORBIDDEN_FLAGS), not the names of folders."""
    root = safe_path(str(Path(root)), "the books folder", platform)
    claude = safe_path(claude, "the claude command", platform)
    bookbot = safe_path(bookbot, "the bookbot command", platform)
    book = safe_path(book, "the book id", platform)
    claude_args: list[str] = []  # Claude Code as a person starts it: no argument at all.
    open_args = ["open", "--root", root, *(["--book", book] if book else [])]
    plain = {"open", "--root", "--book", book}  # Words of bookbot (a book id is [a-z0-9_-]): no quotes needed.

    def words(quote: Callable[[str], str], args: list[str]) -> str:
        return " ".join(a if a in plain else quote(a) for a in args)

    flags = [a.split("=")[0] for a in [*claude_args, *open_args] if a.startswith("--")]  # Not a folder.
    if any(flag in FORBIDDEN_FLAGS for flag in flags):
        raise LaunchError("a launcher would skip the questions of Claude Code: refused (a bug of bookbot)")
    books_name, claude_name = NAMES[platform]
    from bookbot import __version__

    by = f"{MARKER} (bookbot {__version__})."
    claude_what = "opens Claude Code in your books folder. It asks you before each change."
    if platform == "darwin":
        def command(title: str, run: str, what: str) -> str:
            return (f"#!/bin/sh\n# {title}: {what} {by}\n"
                    f"cd {sh_quote(root)} || {{ echo 'The books folder is not there.'; read -r _; exit 1; }}\n"
                    f"{run} || {{ echo; echo 'Something went wrong (see above). Press Return to close this "
                    "window.'; read -r _; }\n")

        out = {books_name: command("My Books", words(sh_quote, [bookbot, *open_args]), BOOKS_WHAT)}
        return {**out, claude_name: command("My Books (Claude)", sh_quote(claude), claude_what)} if claude else out
    if platform == "linux":
        def entry(title: str, exec_: str, what: str) -> str:
            return ("[Desktop Entry]\nType=Application\nVersion=1.0\n"
                    f"Name={title}\nComment={what[0].upper()}{what[1:]} {by}\n"
                    f"Path={desktop_value(root)}\nExec={exec_}\nTerminal=true\nCategories=Office;Finance;\n")

        out = {books_name: entry("My Books", words(desktop_arg, [bookbot, *open_args]), BOOKS_WHAT)}
        return {**out, claude_name: entry("My Books (Claude)", desktop_arg(claude), claude_what)} if claude else out

    def cmd(title: str, run: str, what: str) -> str:
        return (f"@echo off\r\nsetlocal DisableDelayedExpansion\r\nrem {title}: {what} {by}\r\nchcp 65001 >nul\r\n"
                f'cd /d "{root}" || goto failed\r\n'
                f"call {run}\r\nif errorlevel 1 goto failed\r\nexit /b 0\r\n"
                ":failed\r\necho.\r\necho Something went wrong (see above). Press any key to close this window.\r\n"
                "pause >nul\r\nexit /b 1\r\n")

    out = {books_name: cmd("My Books", words(lambda a: f'"{a}"', [bookbot, *open_args]), BOOKS_WHAT)}
    return {**out, claude_name: cmd("My Books (Claude)", f'"{claude}"', claude_what)} if claude else out


def shortcut_plan(root: Path | str, dest: Path | str, platform: str, *, book: str = "",
                  which: Callable[[str], str | None] = shutil.which, claude: bool = False) -> dict:
    """The launchers as data: where each goes, its text, and whether a file is there already. older: the launchers of
    bookbot there that this run does not write (--replace removes them). Writes nothing. LaunchError when books.yaml has
    more than one book and no book is given (pick_book)."""
    root = Path(root).resolve()
    if not (root / "books.yaml").is_file():
        raise LaunchError(f"no books.yaml in {root}. Run it in the books folder, or give --root")
    chosen = pick_book(root, book)
    dest = Path(dest).expanduser()
    safe_path(str(dest), "the folder of the launchers", platform)
    files = launchers(root, platform, claude=_command_of("claude", which) if claude else "",
                      bookbot=bookbot_command(which), book=chosen.id if book else "")
    older = [dest / name for name in (*OLDER[platform], *NAMES[platform]) if name not in files]
    return {"ok": True, "platform": platform, "root": str(root), "dest": str(dest), "book": chosen.id,
            "files": [{"path": str(dest / name), "text": text, "exists": os.path.lexists(dest / name)}
                      for name, text in files.items()], "older": [str(p) for p in older if ours(p)]}


def ours(path: Path | str) -> bool:
    """True when path is a plain file (not a link) that holds the MARKER of bookbot shortcut."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with open(path, "rb") as f:
            return MARKER.encode() in f.read(64 * 1024)
    except OSError:
        return False


def replace_problems(plan: dict) -> list[str]:
    """The launchers of a plan that --replace may not overwrite: a link, a folder, or a file with no MARKER."""
    return [f["path"] for f in plan["files"] if os.path.lexists(f["path"]) and not ours(f["path"])]


def write_launchers(plan: dict, replace: bool = False) -> list[str]:
    """Write the launchers of a plan (mode 0755). Without replace, refuse when one is there already; with replace,
    refuse when one there is not a launcher of bookbot (replace_problems), and remove the older ones after the new ones
    are there. A refusal writes nothing. A launcher that is replaced is written whole in one step, and a failure puts
    back what was there."""
    there = [f["path"] for f in plan["files"] if os.path.lexists(f["path"])]
    if there and not replace:
        raise LaunchError(f"{', '.join(there)} is there already. bookbot does not overwrite it: move it away first, or "
                          "give --replace (it overwrites only a launcher that bookbot wrote)")
    problems = replace_problems(plan) if replace else []
    if problems:
        raise LaunchError(f"{', '.join(problems)} is not a launcher that bookbot wrote (or is a link or a folder). "
                          "Nothing was written: move it away first")
    Path(plan["dest"]).mkdir(parents=True, exist_ok=True)
    from bookbot.generated import replace_bytes

    written: list[str] = []
    old: dict[str, bytes] = {f["path"]: Path(f["path"]).read_bytes() for f in plan["files"] if f["path"] in there}
    gone: dict[str, bytes] = {}
    try:
        for f in plan["files"]:
            data = f["text"].encode("utf-8")  # As bytes: a .cmd file keeps the CRLF line ends that its text has.
            if f["path"] in old:
                replace_bytes(f["path"], data)
            else:
                with open(f["path"], "xb") as out:
                    out.write(data)
            os.chmod(f["path"], 0o755)
            written.append(f["path"])
        for name in plan.get("older") or [] if replace else []:
            if ours(name):  # Again: it is looked at right before it goes.
                data = Path(name).read_bytes()
                Path(name).unlink()
                gone[name] = data
    except BaseException:
        for name, data in gone.items():
            replace_bytes(name, data)
            os.chmod(name, 0o755)
        for path in written:
            if path in old:
                replace_bytes(path, old[path])
            else:
                Path(path).unlink(missing_ok=True)
        raise
    return written


def _shell_word(text: str) -> str:
    """A word of a command to show: as it is when it is plain, else in quotes."""
    return text if re.fullmatch(r"[A-Za-z0-9_./:@%+=,-]+", text) else '"' + text.replace('"', '\\"') + '"'


def default_dest(home: Path | None = None) -> Path:
    home = home or Path.home()
    return home / "Desktop" if (home / "Desktop").is_dir() else home


def sign_in_command(root: Path, book: str, port: int, system: str, executable: str | None = None) -> list[str]:
    """What runs at sign-in: `bookbot open` with no browser. On Windows pythonw, so that no window opens."""
    python = executable or sys.executable
    if system == "win32":
        cut = max(python.rfind("\\"), python.rfind("/")) + 1
        python = python[:cut] + "pythonw.exe"
    return [python, "-P", "-m", "bookbot", "open", "--no-browser", "--strict-port", "--port", str(port), "--root",
            str(root), "--book", book]


def sign_in_text(root: Path, book: str, port: int, system: str, *, user: str = "", workdir: str = "",
                 executable: str | None = None) -> str:
    """The task of Windows or the LaunchAgent of macOS (bookbot.pipeline.schedule)."""
    from bookbot.pipeline import schedule

    argv = sign_in_command(root, book, port, system, executable)
    for text in (*argv, workdir, user):
        if any(unicodedata.category(c) == "Cc" for c in text):
            raise LaunchError("a path or a name has a control character (a new line or a tab), so it cannot be used "
                              "here")
    if system == "darwin":
        return schedule.macos_sign_in(argv, workdir or str(root))
    who = user or "\\".join(x for x in (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")) if x)
    return schedule.windows_sign_in(argv, workdir or str(root), who or "COMPUTER\\name")


def _system(run: Callable[..., subprocess.CompletedProcess], cmd: list[str]) -> bool:
    from bookbot import platform

    try:
        return run(cmd, capture_output=True, timeout=60, check=False, stdin=subprocess.DEVNULL,
                   **platform.headless_kwargs()).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def set_sign_in(root: Path, book: str, port: int, system: str, remove: bool, *, home: Path | None = None,
                run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
    """Add the definition to this computer, or take it away. LaunchError when that is not possible."""
    from bookbot.pipeline import schedule

    if system == "win32":
        tool = str(Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "schtasks.exe")
        if remove:
            if not _system(run, [tool, "/Delete", "/TN", schedule.TASK, "/F"]):
                raise LaunchError("Windows did not remove the task. Is it there?")
            return
        with tempfile.TemporaryDirectory(prefix="bookbot-task-") as folder:
            file = Path(folder) / "task.xml"
            file.write_bytes(sign_in_text(root, book, port, system).encode("utf-16"))  # With its BOM.
            if not _system(run, [tool, "/Create", "/F", "/TN", schedule.TASK, "/XML", str(file)]):
                raise LaunchError("Windows did not take the task. Nothing was added")
        return
    path = (home or Path.home()) / "Library" / "LaunchAgents" / f"{schedule.AGENT}.plist"
    if os.path.lexists(path) and not ours(path):
        raise LaunchError(f"{path} is not a file that bookbot wrote. Nothing was changed")
    where = f"gui/{getattr(os, 'getuid', lambda: 0)()}"
    there = path.is_file()
    if remove and not there:
        raise LaunchError("it is not there, so nothing was removed")
    if there:
        _system(run, ["/bin/launchctl", "bootout", f"{where}/{schedule.AGENT}"])
        path.unlink()
    if remove:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as f:
        f.write(sign_in_text(root, book, port, system))
    if not _system(run, ["/bin/launchctl", "bootstrap", where, str(path)]):
        path.unlink(missing_ok=True)
        raise LaunchError("macOS did not take it. Nothing was added")


def _sign_in_main(args: argparse.Namespace, root: Path, run: Callable[..., subprocess.CompletedProcess]) -> dict:
    system = platform_of(args.platform)
    if system == "linux":
        raise LaunchError("--sign-in is for Windows and macOS. On Linux, add `bookbot open --no-browser` to the "
                          "programs that your desktop starts")
    if not PORTS[0] <= args.port <= PORTS[1]:
        raise LaunchError(f"--port is a number from {PORTS[0]} to {PORTS[1]}, not {args.port}")
    root = root.resolve()
    book = pick_book(root, args.book).id
    text = sign_in_text(root, book, args.port, system)
    if args.no_dry_run:
        if system != platform_of():
            raise LaunchError(f"this computer is not {system}, so nothing can be added here")
        set_sign_in(root, book, args.port, system, args.remove, run=run)
    done = "removed" if args.remove else "added"
    return {"ok": True, "dry_run": not args.no_dry_run, "platform": system, "text": "" if args.remove else text,
            "message": f"Your books {'do not open' if args.remove else 'open'} in the background at each sign-in "
                       "from now on." if args.no_dry_run else
                       f"A dry run: nothing was {done}. To do it, give --no-dry-run."}


def shortcut_main(argv: list[str] | None = None, *, which: Callable[[str], str | None] = shutil.which,
                  run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> int:
    """`bookbot shortcut`."""
    ap = argparse.ArgumentParser(prog="bookbot shortcut", allow_abbrev=False,
                                 description="Write a double-click launcher for the books, \"My Books\". A dry run by "
                                 "default.")
    ap.add_argument("--book", default="", help="the book to open (needed when books.yaml has more than one book)")
    ap.add_argument("--claude", action="store_true", help="also a launcher that opens Claude Code in the books folder")
    ap.add_argument("--dest", default=None, help="the folder of the launchers (default: the Desktop)")
    ap.add_argument("--platform", default="auto", choices=["auto", *PLATFORMS])
    ap.add_argument("--no-dry-run", action="store_true", help="write the launchers. Default: show them only")
    ap.add_argument("--replace", action="store_true", help="overwrite a launcher that bookbot wrote, and remove its "
                    "older ones (and only such files)")
    ap.add_argument("--sign-in", action="store_true", help="in place of a launcher: open the books in the background "
                    "at each sign-in (Windows, macOS)")
    ap.add_argument("--remove", action="store_true", help="with --sign-in: take that away again")
    ap.add_argument("--port", type=int, default=PORT, help="with --sign-in: the port (default: %(default)s)")
    ap.add_argument("--root", default=None, help="the books folder (default: the repo of the current folder)")
    ap.add_argument("--json", action="store_true", help="one JSON line")
    args = ap.parse_args(argv)
    from bookbot.config import ConfigError, find_root

    if args.remove and not args.sign_in:
        ap.error("--remove goes with --sign-in")
    try:
        root = Path(args.root).expanduser() if args.root else find_root()
        if args.sign_in:
            done = _sign_in_main(args, root, run)
            print(json.dumps(done, sort_keys=True) if args.json else f"{done['text']}\n{done['message']}".strip())
            return 0
        plan = shortcut_plan(root, args.dest or default_dest(), platform_of(args.platform), book=args.book,
                             which=which, claude=args.claude)
        if args.replace and replace_problems(plan):
            raise LaunchError(f"{', '.join(replace_problems(plan))} is not a launcher that bookbot wrote (or is a link "
                              "or a folder): --replace leaves it alone, and writes nothing. Move it away first")
        written = write_launchers(plan, replace=args.replace) if args.no_dry_run else []
    except (LaunchError, ConfigError, FileNotFoundError, OSError) as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else f"bookbot shortcut: {e}")
        return 2
    out = {**plan, "dry_run": not args.no_dry_run, "written": written}
    if args.json:
        print(json.dumps(out, sort_keys=True))
        return 0
    lines = [f"bookbot shortcut: {'a dry run, nothing written' if out['dry_run'] else 'written'} "
             f"({plan['platform']})", ""]
    for f in plan["files"]:
        there = (" (there already: --replace overwrites it)" if args.replace else
                 " (there already: it will not be overwritten; --replace overwrites a launcher of bookbot)")
        lines += [f"{f['path']}{there if f['exists'] else ''}", "",
                  f["text"].replace("\r\n", "\n").rstrip("\n"), ""]
    if plan["older"] and args.replace:
        did = "Removed" if args.no_dry_run else "A real run removes"
        lines += [f"{did} the older launchers of bookbot:", *plan["older"], ""]
    elif plan["older"]:
        lines += ["Older launchers of bookbot are there. --replace removes them:", *plan["older"], ""]
    again = ["bookbot", "shortcut", *(["--claude"] if args.claude else []),
             *(["--dest", str(plan["dest"])] if args.dest else []),
             *(["--root", str(plan["root"])] if args.root else []), *(["--book", args.book] if args.book else []),
             *(["--platform", args.platform] if args.platform != "auto" else []),
             *(["--replace"] if args.replace else []), "--no-dry-run"]
    shown = " ".join(_shell_word(a) for a in again)
    lines.append(f"To write them, run: {shown}" if out["dry_run"] else
                 "Double-click “My Books” to open your books.")
    print("\n".join(lines))
    return 0
