"""`bookbot mcp ...` and the `bookbot-mcp` command: serve the MCP server, and make, list and revoke its tokens.

  bookbot mcp serve [--root DIR] [--read-only]        serve on stdio (the MCP client starts this). When it cannot
                    [--no-fallback]                   start, it serves one tool, setup_problem, that says why.
  bookbot mcp token mint --name NAME [--days 90]      make an owner token. Only the token goes to stdout, one time.
  bookbot mcp token mint --name NAME --keychain [REF] make one and store it in the keychain (REF, default: books.yaml
                                                      mcp.token). It prints no secret: one JSON line.
  bookbot mcp setup --client claude-code|claude-desktop|opencode|generic [--scope project|local] [--no-dry-run]
                                                      write the config of an MCP client (bookbot.mcp.setup). A dry
                                                      run by default: it shows the diff.
  bookbot mcp token renew --name NAME [--keychain [REF]] [--days 90]
                                                      make a fresh token for NAME and revoke each older active token
                                                      of that name, in one step. With --keychain: no secret printed.
  bookbot mcp token list                              the tokens, never a secret (one JSON line). A token that ends
                                                      within 14 days gets a warning.
  bookbot mcp token revoke ID                         revoke a token (one JSON line)
  bookbot mcp lock-household [--unlock] [--no-dry-run]
                                                      after the setup: deny Claude Code the tools that run commands
                                                      or edit files in the books folder (bookbot.mcp.household). A
                                                      dry run by default.
  bookbot mcp client-check [--root DIR] [--json]      start the real server on a temporary copy (the demo book, or
                                                      a copy of DIR) and prove five promises end to end: reads, a
                                                      dry run, a refusal, a wrong word, the right word and the audit
                                                      log (bookbot.mcp.client_check). Exit 0 when all pass.

`bookbot-mcp` is the same command. With no command, or with options only, it serves: `bookbot-mcp --root DIR`.
The token commands need no MCP SDK. They take --root too. The token store is books.yaml `mcp.tokens_file`: it
holds a sha256 of each secret, never a secret.
"""

from __future__ import annotations

import argparse
import json
import sys

from bookbot.config import ConfigError

COMMANDS = ("serve", "setup", "token", "lock-household", "client-check")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="bookbot mcp", allow_abbrev=False, description=__doc__.splitlines()[0],
                                 epilog="See docs/mcp.md.")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("serve", allow_abbrev=False, help="serve the MCP server on stdio")
    s.add_argument("--root", default=None, help="the repo root (a folder with books.yaml). Default: the repo of the "
                                                "current folder. A tool caller can never change it.")
    s.add_argument("--read-only", action="store_true", help="serve the tools that read only: no write tool")
    s.add_argument("--no-fallback", action="store_true", help="when the server cannot start, exit 1. Default: serve "
                   "one tool, setup_problem, that tells the client why")
    s.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    s.add_argument("--host", default=None, help="HTTP bind host (default: books.yaml hosting.bind_host)")
    s.add_argument("--port", type=int, default=8080, help="HTTP port (default: %(default)s)")
    s.add_argument("--path", default="/mcp", help="HTTP MCP endpoint path (default: %(default)s)")
    from bookbot.mcp import setup  # No MCP SDK import.

    u = sub.add_parser("setup", allow_abbrev=False,
                       help="write the config of an MCP client for these books (a dry run by default)",
                       description=setup.__doc__,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    u.add_argument("--client", required=True, choices=["claude-code", "claude-desktop", "opencode", "generic"])
    u.add_argument("--scope", default="project", choices=["project", "local"],
                   help="claude-code: project (.mcp.json of the books, the default) or local (~/.claude.json)")
    u.add_argument("--root", default=None, help="the books folder (default: the repo of the current folder)")
    u.add_argument("--read-only", action="store_true", help="the server serves the tools that read only")
    u.add_argument("--command", dest="server_command", default="", help="the full path of bookbot-mcp (default: the one of this install)")
    u.add_argument("--no-dry-run", action="store_true", help="write the files. Default: show the diff only")
    u.add_argument("--json", action="store_true", help="one JSON line, for an agent")
    from bookbot.mcp import household

    h = sub.add_parser("lock-household", allow_abbrev=False,
                       help="after the setup: deny Claude Code the tools that run commands or edit files here "
                       "(a dry run by default)", description=household.__doc__,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    h.add_argument("--unlock", action="store_true", help="take the rules of the lock away again (for a setup task)")
    h.add_argument("--root", default=None, help="the books folder (default: the repo of the current folder)")
    h.add_argument("--no-dry-run", action="store_true", help="write the file. Default: show the diff only")
    h.add_argument("--json", action="store_true", help="one JSON line, for an agent")
    from bookbot.mcp import client_check  # No MCP SDK import until it runs.

    k = sub.add_parser("client-check", allow_abbrev=False,
                       help="prove the server's promises end to end on a temporary copy (the demo book by "
                       "default): never on your books", description=client_check.__doc__,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    k.add_argument("--root", default=None, help="check a temporary copy of this books folder instead of the demo book")
    k.add_argument("--json", action="store_true", help="one JSON line, for an agent")
    t = sub.add_parser("token", allow_abbrev=False, help="make, renew, list or revoke a token")
    tsub = t.add_subparsers(dest="token_command", required=True)
    m = tsub.add_parser("mint", allow_abbrev=False, help="make an owner token. Only the token goes to stdout, one time")
    m.add_argument("--name", required=True, help="the device or the client, for example laptop")
    m.add_argument("--days", type=int, default=90, help="valid for this many days (default: %(default)s)")
    m.add_argument("--keychain", nargs="?", const="", default=None, metavar="REF",
                   help="store the token in the keychain and print no secret. REF: keychain:NAME (default: "
                        "books.yaml mcp.token)")
    n = tsub.add_parser("renew", allow_abbrev=False,
                        help="a fresh token for NAME; each older active token of that name is revoked")
    n.add_argument("--name", required=True, help="the name of the token to renew, for example laptop")
    n.add_argument("--days", type=int, default=90, help="the new one is valid for this many days (default: %(default)s)")
    n.add_argument("--keychain", nargs="?", const="", default=None, metavar="REF",
                   help="store the new token in the keychain and print no secret. REF: keychain:NAME (default: "
                        "books.yaml mcp.token)")
    tsub.add_parser("list", allow_abbrev=False, help="the tokens, never a secret")
    r = tsub.add_parser("revoke", allow_abbrev=False, help="revoke a token")
    r.add_argument("id", help="the id of the token (see list)")
    r.add_argument("--db", action="store_true", help="revoke in SQLite mcp_revocations (audit_db) only")
    for p in (m, n, tsub.choices["list"], r):
        p.add_argument("--root", default=None, help="the repo root (a folder with books.yaml)")
    return ap


def _token(args) -> int:
    from bookbot.config import find_root, load_books
    from bookbot.mcp import auth

    try:
        books = load_books(args.root) if args.root else load_books(find_root())
        settings = auth.settings_from_config(books)  # Also refuses books.yaml with no mcp: section.
    except (ConfigError, FileNotFoundError, PermissionError, ValueError) as e:
        print(json.dumps({"ok": False, "error": f"{e}. See docs/mcp.md."}))
        return 2
    try:
        if args.token_command in ("mint", "renew") and args.keychain is not None:
            return _mint_to_keychain(books, settings, args, renew=args.token_command == "renew")
        if args.token_command == "renew":
            token_id, token, revoked = auth.renew(settings, args.name, days=args.days)
            gone = f"It revoked {', '.join(revoked)}." if revoked else f"There was no active token named {args.name}."
            print(f"Token {token_id} ({args.name}), valid {args.days} days. {gone} The new token is shown one time, "
                  f"on stdout: put it where the MCP client reads it (BOOKBOT_MCP_TOKEN), never in git. "
                  f"{settings.tokens_path.name} holds its hash only.", file=sys.stderr)
            print(token)
            return 0
        if args.token_command == "mint":
            token_id, token = auth.mint(settings, args.name, days=args.days)
            print(f"Token {token_id} ({args.name}), owner, valid {args.days} days. It is shown one time, on stdout. "
                  f"Put it in the env variable BOOKBOT_MCP_TOKEN of the MCP client, never in git. "
                  f"{settings.tokens_path.name} holds its hash only.", file=sys.stderr)
            print(token)
            return 0
        if args.token_command == "list":
            rows = [r | {"days_left": auth.days_left(r["expires_at"])} for r in auth.list_tokens(settings)]
            print(json.dumps({"ok": True, "tokens": rows, "warnings": auth.expiry_warnings(settings)}, sort_keys=True))
            return 0
        if getattr(args, "db", False):
            auth.revoke_in_db(settings, args.id, reason="cli")
            print(json.dumps({"ok": True, "id": args.id, "db": True}))
            return 0
        ok = auth.revoke(settings, args.id)
        print(json.dumps({"ok": ok, "id": args.id} | ({} if ok else {"error": f"no active token {args.id!r}"})))
        return 0 if ok else 1
    except ValueError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2


def _restore(secrets, ref: str, previous: str | None) -> str:
    """Put the secret that was at ref before back, after a failed store. A sentence that says what happened."""
    if previous is None:
        return ""
    try:
        secrets.store(ref, previous)
        if secrets.resolve(ref) != previous:
            raise secrets.SecretError("the keychain does not give it back")
    except secrets.SecretError as e:
        return (f"The keychain could not get its old token back at {ref} either ({e}): the server will not start "
                "until you make a new token with `bookbot mcp token mint --name <name> --keychain`.")
    return f"The old token is back in the keychain at {ref}."


def _mint_to_keychain(books, settings, args, renew: bool = False) -> int:
    """Mint a token and store it at a keychain reference. The token is never printed. If the keychain refuses it,
    the new token is revoked at once and the secret that was there before goes back (and with renew, the old tokens
    stay as they were). With renew, once the keychain holds the new token, each older active token of the same name is
    revoked; renew refuses a name with no active token."""
    from bookbot.connectors import secrets
    from bookbot.mcp import auth

    configured = books.mcp.token or ""
    ref = args.keychain or configured
    if not ref.startswith("keychain:"):
        print(json.dumps({"ok": False, "error": "where in the keychain? Give --keychain keychain:bookbot-mcp, or set "
                          "`token: keychain:bookbot-mcp` in the mcp: section of books.yaml. Nothing was made."}))
        return 2
    try:
        secrets.check_ref(ref)
    except secrets.SecretError as e:
        print(json.dumps({"ok": False, "error": f"{e}. Nothing was made."}))
        return 2
    role = auth.renew_role(settings, args.name) if renew else None  # ValueError: no active token by that name.
    try:
        previous = secrets.resolve(ref)  # The secret that is there now: it goes back if the new one fails.
    except secrets.SecretError:
        previous = None
    token_id, token = auth.mint(settings, args.name, days=args.days, role=role)
    try:
        secrets.store(ref, token)
        if secrets.resolve(ref) != token:
            raise secrets.SecretError("the keychain does not give back the stored token")
    except secrets.SecretError as e:
        auth.revoke(settings, token_id)
        back = _restore(secrets, ref, previous)
        kept = " The old tokens still work." if renew else ""
        print(json.dumps({"ok": False, "error": f"{e}. The new token {token_id} was revoked: nothing works with it."
                                                f"{kept} {back}".rstrip()}))
        return 2
    revoked = auth.revoke_named(settings, args.name, keep=token_id) if renew else []
    expires = next((r["expires_at"] for r in auth.list_tokens(settings) if r["id"] == token_id), "")
    notes = [f"The token {token_id} ({args.name}) is in the keychain at {ref}. It was not shown. It ends on "
             f"{expires[:10]}. {settings.tokens_path.name} holds its hash only: commit it."]
    if renew:
        notes.append(f"It revoked {', '.join(revoked)}.")
        notes.append("Quit your MCP client and start it again, so that the server reads the new token.")
    if configured != ref:
        notes.append(f"books.yaml mcp.token is {configured or 'not set'}: set it to {ref}, so that the server finds "
                     "the token.")
    print(json.dumps({"ok": True, "id": token_id, "name": args.name, "expires_at": expires, "stored": ref,
                      **({"revoked": revoked} if renew else {}), "message": " ".join(notes)}, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    from bookbot.__main__ import utf8_stdio

    utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv = ["serve", *argv]  # `bookbot-mcp --root DIR` serves.
    args = _parser().parse_args(argv)
    if args.command == "token":
        return _token(args)
    if args.command == "setup":
        from bookbot.mcp.setup import main as setup

        return setup(args)
    if args.command == "lock-household":
        from bookbot.mcp.household import main as lock

        return lock(args)
    if args.command == "client-check":
        from bookbot.mcp.client_check import main as client_check

        return client_check(args)
    if args.http:
        try:
            from bookbot.mcp.http_server import serve_http
        except ImportError as e:
            print(f"bookbot MCP: the HTTP server needs the MCP SDK: install bookbot-ledger[mcp] ({e})", file=sys.stderr)
            return 1
        return serve_http(args.root, read_only=args.read_only, host=args.host, port=args.port, path=args.path)
    try:
        from bookbot.mcp.server import serve
    except ImportError as e:
        print(f"bookbot MCP: the server needs the MCP SDK: install bookbot-ledger[mcp] ({e})", file=sys.stderr)
        return 1
    return serve(args.root, args.read_only, fallback=not args.no_fallback)


if __name__ == "__main__":
    sys.exit(main())
