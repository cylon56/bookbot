"""`bookbot mcp ...` and the `bookbot-mcp` command: serve the MCP server, and make, list and revoke its tokens.

  bookbot mcp serve [--root DIR] [--read-only]        serve on stdio (the MCP client starts this)
  bookbot mcp token mint --name NAME [--days 90]      make an owner token. Only the token goes to stdout, one time.
  bookbot mcp token list                              the tokens, never a secret (one JSON line)
  bookbot mcp token revoke ID                         revoke a token (one JSON line)

`bookbot-mcp` is the same command. With no command, or with options only, it serves: `bookbot-mcp --root DIR`.
The token commands need no MCP SDK. They take --root too. The token store is books.yaml `mcp.tokens_file`: it
holds a sha256 of each secret, never a secret.
"""

from __future__ import annotations

import argparse
import json
import sys

from bookbot.config import ConfigError

COMMANDS = ("serve", "token")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="bookbot mcp", description=__doc__.splitlines()[0],
                                 epilog="See docs/mcp.md.")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("serve", help="serve the MCP server on stdio")
    s.add_argument("--root", default=None, help="the repo root (a folder with books.yaml). Default: the repo of the "
                                                "current folder. A tool caller can never change it.")
    s.add_argument("--read-only", action="store_true", help="serve the tools that read only: no write tool")
    t = sub.add_parser("token", help="make, list or revoke a token")
    tsub = t.add_subparsers(dest="token_command", required=True)
    m = tsub.add_parser("mint", help="make an owner token. Only the token goes to stdout, one time")
    m.add_argument("--name", required=True, help="the device or the client, for example laptop")
    m.add_argument("--days", type=int, default=90, help="valid for this many days (default: %(default)s)")
    tsub.add_parser("list", help="the tokens, never a secret")
    r = tsub.add_parser("revoke", help="revoke a token")
    r.add_argument("id", help="the id of the token (see list)")
    for p in (m, tsub.choices["list"], r):
        p.add_argument("--root", default=None, help="the repo root (a folder with books.yaml)")
    return ap


def _token(args) -> int:
    from bookbot.config import find_root, load_books
    from bookbot.mcp import auth

    try:
        books = load_books(args.root) if args.root else load_books(find_root())
        settings = auth.settings_from_config(books)
    except (ConfigError, FileNotFoundError, PermissionError, ValueError) as e:
        print(json.dumps({"ok": False, "error": f"{e}. See docs/mcp.md."}))
        return 2
    try:
        if args.token_command == "mint":
            token_id, token = auth.mint(settings, args.name, days=args.days)
            print(f"Token {token_id} ({args.name}), owner, valid {args.days} days. It is shown one time, on stdout. "
                  f"Put it in the env variable BOOKBOT_MCP_TOKEN of the MCP client, never in git. "
                  f"{settings.tokens_path.name} holds its hash only.", file=sys.stderr)
            print(token)
            return 0
        if args.token_command == "list":
            print(json.dumps({"ok": True, "tokens": auth.list_tokens(settings)}, sort_keys=True))
            return 0
        ok = auth.revoke(settings, args.id)
        print(json.dumps({"ok": ok, "id": args.id} | ({} if ok else {"error": f"no active token {args.id!r}"})))
        return 0 if ok else 1
    except ValueError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv = ["serve", *argv]  # `bookbot-mcp --root DIR` serves.
    args = _parser().parse_args(argv)
    if args.command == "token":
        return _token(args)
    try:
        from bookbot.mcp.server import serve
    except ImportError as e:
        print(f"bookbot MCP: the server needs the MCP SDK: install bookbot-ledger[mcp] ({e})", file=sys.stderr)
        return 1
    return serve(args.root, args.read_only)


if __name__ == "__main__":
    sys.exit(main())
