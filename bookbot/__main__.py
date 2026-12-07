"""`python -m bookbot <operation>` and the `bookbot` command."""

import json
import sys

from bookbot.catalog import load_operations, problems
from bookbot.config import ConfigError, UntrustedRoot
from bookbot.ops import cli
from bookbot.posix import NoPosixLocks


def main() -> int:
    """Run the command. A config problem (no books.yaml, a bad books.yaml, a books.yaml of another user) is one JSON
    line with `ok: false` and exit code 2, as an OpError is. So is a lock on a system with no POSIX locks.
    A module of books.yaml `operations` that does not load is one line on stderr; the other operations work.
    `bookbot init DIR` makes a new repo (bookbot.starter): it needs no books.yaml."""
    if sys.argv[1:2] == ["mcp"]:  # `bookbot mcp ...`: the MCP server and its tokens (bookbot.mcp.cli).
        from bookbot.mcp.cli import main as mcp_main

        return mcp_main(sys.argv[2:])
    if sys.argv[1:2] == ["init"]:
        from bookbot.starter import main as init

        return init(sys.argv[2:])
    try:
        load_operations()
        for line in problems():  # stderr: stdout stays one JSON line.
            print(f"bookbot: {line}", file=sys.stderr)
        return cli()
    except (UntrustedRoot, ConfigError, FileNotFoundError, NoPosixLocks) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
