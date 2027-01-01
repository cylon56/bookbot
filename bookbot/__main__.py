"""`python -m bookbot <operation>` and the `bookbot` command."""

import json
import os
import sys

STRICT_FLAG = "--strict-plugins"  # `bookbot --strict-plugins check.all`: BOOKBOT_PLUGINS_STRICT=1 without `env`.
# The modules of the operations load only when an operation runs: `bookbot --version` imports nothing heavy.


def utf8_stdio() -> None:
    """Write stdout and stderr as UTF-8. On Windows the console and a pipe use the code page (cp1252), and a name
    like "Café" or "€" would stop the command with UnicodeEncodeError. A character that cannot be written becomes
    "?" (errors="replace"); the JSON line itself stays ASCII-safe."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass  # A stream that is closed or not a text file: leave it.


def strict_flag(argv: list[str]) -> list[str]:
    """Take --strict-plugins from the front of argv and set BOOKBOT_PLUGINS_STRICT=1 (also for the commands that
    check.all starts). The same as `env BOOKBOT_PLUGINS_STRICT=1 bookbot ...`, which needs a Unix shell."""
    while argv[:1] == [STRICT_FLAG]:
        from bookbot import plugins

        argv = argv[1:]
        os.environ[plugins.STRICT_ENV] = "1"
    return argv


def main() -> int:
    """Run the command. A config problem (no books.yaml, a bad books.yaml, a books.yaml of another user) is one JSON
    line with `ok: false` and exit code 2, as an OpError is. So is a lock on a system with no POSIX locks.
    A plugin (or a module of books.yaml `operations`) that does not load is one line on stderr; the other operations
    work. With BOOKBOT_PLUGINS_STRICT=1 (or `bookbot --strict-plugins ...`) it is an error: one JSON line, exit 2
    (for CI and the pre-commit hook).
    `bookbot init DIR` makes a new repo (bookbot.starter), and `bookbot doctor` checks the setup (bookbot.doctor):
    they need no books.yaml. `bookbot fava`, `bookbot open` and `bookbot shortcut` open the books with no terminal
    skills (bookbot.launch). `bookbot update` installs a newer version beside this one (bookbot.update). `bookbot
    export` writes the files of a CPA summary (bookbot.export), and `bookbot view` writes a read-only HTML page of the
    books and opens it (bookbot.view). `bookbot --version` prints the version."""
    utf8_stdio()
    if sys.argv[1:2] in (["--version"], ["version"]):  # Before any import of Beancount or of the operations.
        from bookbot import __version__

        print(f"bookbot {__version__}")
        return 0
    sys.argv[1:] = strict_flag(sys.argv[1:])
    if sys.argv[1:2] == ["mcp"]:  # `bookbot mcp ...`: the MCP server and its tokens (bookbot.mcp.cli).
        from bookbot.mcp.cli import main as mcp_main

        return mcp_main(sys.argv[2:])
    if sys.argv[1:2] == ["init"]:
        from bookbot.starter import main as init

        return init(sys.argv[2:])
    if sys.argv[1:2] == ["doctor"]:  # `bookbot doctor`: it needs no books.yaml (bookbot.doctor).
        from bookbot.doctor import main as doctor

        return doctor(sys.argv[2:])
    if sys.argv[1:2] == ["fava"]:  # `bookbot fava`: Fava on 127.0.0.1, and the browser (bookbot.launch).
        from bookbot.launch import fava_main

        return fava_main(sys.argv[2:])
    if sys.argv[1:2] == ["serve"]:  # `bookbot serve`: multi-book web gateway (bookbot.fava.web_gateway).
        from bookbot.fava.web_gateway import serve_main

        return serve_main(sys.argv[2:])
    if sys.argv[1:2] == ["lease"]:  # `bookbot lease`: single-writer lease (bookbot.storage.lease).
        from bookbot.storage.lease import main as lease_main

        return lease_main(sys.argv[2:])
    if sys.argv[1:2] == ["bundle"]:  # `bookbot bundle`: signed bundle publish/fetch (bookbot.storage.bundle).
        from bookbot.storage.bundle import main as bundle_main

        return bundle_main(sys.argv[2:])
    if sys.argv[1:2] == ["open"]:  # `bookbot open`: the books in the browser, started if needed (bookbot.launch).
        from bookbot.launch import open_main

        return open_main(sys.argv[2:])
    if sys.argv[1:2] == ["update"]:  # `bookbot update`: a newer version, side by side (bookbot.update).
        from bookbot.update import main as update_main

        return update_main(sys.argv[2:])
    if sys.argv[1:2] == ["shortcut"]:  # `bookbot shortcut`: double-click launchers (bookbot.launch).
        from bookbot.launch import shortcut_main

        return shortcut_main(sys.argv[2:])
    if sys.argv[1:2] == ["export"]:  # `bookbot export --out DIR`: the files of export.summary (bookbot.export).
        from bookbot.export import main as export_main

        return export_main(sys.argv[2:])
    if sys.argv[1:2] == ["view"]:  # `bookbot view`: a read-only HTML page of the books, no server (bookbot.view).
        from bookbot.view import main as view_main

        return view_main(sys.argv[2:])
    if sys.argv[1:2] in (["--version"], ["version"]):
        from bookbot import __version__

        print(f"bookbot {__version__}")
        return 0
    from bookbot import plugins
    from bookbot.catalog import load_operations, problems
    from bookbot.config import ConfigError, UntrustedRoot
    from bookbot.ops import cli
    from bookbot.posix import NoPosixLocks

    try:
        load_operations()
        for line in problems():  # stderr: stdout stays one JSON line.
            print(f"bookbot: {line}", file=sys.stderr)
        if problems() and plugins.strict():
            print(json.dumps({"ok": False, "error": f"a plugin did not load ({plugins.STRICT_ENV}=1). Run `bookbot "
                              "plugins.doctor` to see why."}))
            return 2
        return cli(registry=plugins.current().registry)
    except (UntrustedRoot, ConfigError, FileNotFoundError, NoPosixLocks) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception as e:  # noqa: BLE001  An error that bookbot did not foresee: one JSON line, never a traceback.
        detail = " ".join(str(e).split())[:500]
        print(json.dumps({"ok": False, "error": f"unexpected error ({type(e).__name__}): {detail or 'no detail'}. "
                          "Nothing more was done; run it again, and report it if it stays"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
