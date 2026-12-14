"""The server that says why the real one cannot start.

An MCP client such as Claude Code shows a server that stops at start only as "Failed to connect". The reason (no
token, a bad books.yaml, ...) goes to stderr, which the person does not see and the agent cannot read. So when the
real server cannot start, `bookbot mcp serve` serves this one in its place. It has one tool, `setup_problem` (kind
read): the reason and the fix, in plain words. It serves no other tool and reads no book: it gives nothing that the
token would guard. The agent reads the tool and tells the person what to do. After the fix, the client starts the
server again (Claude Code: /mcp, then reconnect; or quit and start it again).

`bookbot mcp serve --no-fallback` exits with code 1 in place of serving this.
"""

from __future__ import annotations

import sys

from bookbot import __version__
from bookbot.security import redact

KIND_KEY = "bookbot/kind"
INSTRUCTIONS = """The bookbot MCP server could not start, so it serves one tool only: setup_problem. Call it, then tell
the person in plain words what went wrong and what to do. You cannot read or change the books through this server
until the problem is fixed and the client starts the server again. Never ask the person for a token in the chat."""
RESTART = ("Then start the server again: restart the MCP client (in Claude Code type /mcp and reconnect `books`, or "
           "quit it and start it again; in Claude Desktop quit it fully and open it again).")
MINT = ("In a terminal in the books folder, the owner runs: bookbot mcp token mint --name laptop --keychain "
        "(in Claude Code they can type ! and then the command; with another agent, in a terminal window). It stores a new token in the keychain and shows no "
        "secret. Never paste a token in the chat.")

# (words in the reason, the fix). The first match wins.
FIXES: list[tuple[tuple[str, ...], str]] = [
    (("no token", "no secret"), "The server has no token. " + MINT),
    (("invalid token", "token expired", "token revoked", "not a ", "no valid expiry"),
     "The token is not good any more: it ended, it was revoked, or config/mcp-tokens.yaml changed. " + MINT),
    (("cannot read the keychain",), "The keychain could not be read. On a Mac, unlock the login keychain (log in "
                                    "again) and check that `security` works. Or set the env variable "
                                    "BOOKBOT_MCP_TOKEN for the server."),
    (("needs an `owner:` and an `mcp:`",), "books.yaml has no `owner:` or no `mcp:` section. The owner adds them (see "
                                           "docs/mcp.md of bookbot): a new repo from `bookbot init` has both."),
    (("no books.yaml",), "The client starts the server in a folder with no books.yaml. In the books folder, run "
                         "`bookbot mcp setup --client <client>` (claude-code, opencode, or generic for any other "
                         "client; a dry run) to see the right setting, then run it with --no-dry-run."),
    (("books.yaml", "sources.yaml"), "A config file of the books has an error. The owner fixes the line that the "
                                     "error names. `bookbot check.all` in a terminal shows the same error."),
    (("PydanticInvalidForJsonSchema", "JsonSchema"),
     "This bookbot does not work with this Python yet. Reinstall it with an older Python: uv tool install --force "
     "--python 3.13 ... (the install line of the README, with --python 3.13)."),
    (("plugin",), "A plugin did not load. In a terminal in the books folder, run `bookbot plugins.doctor`."),
    (("MCP SDK", "No module named"), "bookbot was installed without its MCP part. Reinstall with the [mcp] extra (the "
                                     "install line of the README)."),
]
OTHER = "In a terminal in the books folder, run `bookbot doctor`: it checks the setup and says what to fix."


def fix_for(reason: str) -> str:
    """The fix of a start problem, in plain words."""
    for words, fix in FIXES:
        if any(w in reason for w in words):
            return f"{fix} {RESTART}"
    return f"{OTHER} {RESTART}"


def problem_server(reason: str, root: str = ""):
    """An MCP server with the one read tool setup_problem."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    reason = redact(reason)
    result = {"ok": False, "problem": f"The bookbot MCP server could not start: {reason}", "fix": fix_for(reason),
              "books_folder": root, "bookbot_version": __version__,
              "note": "This server serves no other tool until the problem is fixed and the server starts again."}
    server = MCPServer("bookbot", instructions=INSTRUCTIONS, version=__version__)

    def setup_problem() -> dict:
        """Why the bookbot MCP server could not start, and how to fix it. Call it, then tell the person."""
        return result

    server.add_tool(setup_problem, name="setup_problem", description=(setup_problem.__doc__ or "") + "\n\nKind: read.",
                    annotations=ToolAnnotations(read_only_hint=True), meta={KIND_KEY: "read"})
    return server


def serve_problem(reason: str, root: str = "") -> int:
    """Serve the problem server on stdio until the client closes it. Exit code 1: the real server did not start."""
    try:
        server = problem_server(reason, root)
    except Exception as e:  # noqa: BLE001  (the reason is on stderr already)
        print(f"bookbot MCP: the server that shows the problem did not start either: {type(e).__name__}",
              file=sys.stderr)
        return 1
    print("bookbot MCP: serving the tool setup_problem only, so that the client can show why", file=sys.stderr)
    server.run("stdio")
    return 1
