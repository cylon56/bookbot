"""`bookbot mcp setup`: write the config of an MCP client so that it starts the bookbot server of these books.

  bookbot mcp setup --client claude-code [--scope project|local] [--root DIR] [--no-dry-run] [--json]
  bookbot mcp setup --client claude-desktop [--read-only] [--root DIR] [--no-dry-run] [--json]
  bookbot mcp setup --client opencode [--read-only] [--root DIR] [--no-dry-run] [--json]
  bookbot mcp setup --client generic [--read-only] [--root DIR] [--json]

A dry run by default: it shows each file that would change, as a diff, and changes nothing. With --no-dry-run it
writes them. It keeps a copy of each file that it changes (`<file>.bookbot-backup-<time>`, mode 0600; the starter
.gitignore of `bookbot init` keeps these copies out of git).

The server is the full path of `bookbot-mcp` (a client started from the Dock has no ~/.local/bin on its PATH), with
`--root`. No config gets a token: the server reads it from the keychain (books.yaml `mcp.token`, see
bookbot.mcp.server.token_from). So setup warns when books.yaml has no `mcp.token`, and says when the keychain has no
token yet.

  claude-code, project scope (the default)
      .mcp.json of the books: the server `books`, with the full path and `--root .`, no `env`.
      .claude/settings.local.json: `books` in `enabledMcpjsonServers`, so Claude Code does not ask to approve it.
      The full path is of this machine: the result has `commit_note`, which says not to commit that change of
      .mcp.json (another machine or a cloud session has another path). For a shared repo, use the local scope.
  claude-code, local scope (private to you; nothing in the repo's .mcp.json)
      ~/.claude.json: the server `bookbot` of this folder (`projects.<folder>.mcpServers`), with the full root.
      .claude/settings.local.json: `books` in `disabledMcpjsonServers`, so the project server does not start too.
  claude-desktop
      claude_desktop_config.json (macOS: ~/Library/Application Support/Claude/, Linux: ~/.config/Claude/): the server
      `bookbot`, with the full root. Other servers stay as they are.
  opencode
      opencode.json of the books: the server `books` (`mcp.servers.books`, the form that `opencode mcp add` writes),
      a local server with the full path and `--root .`. An opencode.jsonc (JSON with comments) is not rewritten: the
      result gives the entry to add by hand. The same commit note as .mcp.json.
  generic
      Writes nothing. It gives the server entry (the command and its arguments) for any MCP client that starts a
      local (stdio) server: see docs/agents.md.

The client reads its config when it starts: quit it and start it again.
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

CLIENTS = ("claude-code", "claude-desktop", "opencode", "generic")
SCOPES = ("project", "local")
PROJECT_SERVER = "books"  # The name of the server in .mcp.json (bookbot init writes it).
SERVER = "bookbot"  # The name of the server in a config of the person (local scope, Claude Desktop).
SETTINGS_LOCAL = ".claude/settings.local.json"


class SetupError(Exception):
    """setup cannot go on. Nothing was written."""


@dataclass
class Change:
    path: Path
    before: dict | None  # None: a new file.
    after: dict
    view: list[str] = field(default_factory=list)  # The keys to the part to show (the whole file: []).
    what: str = ""
    server: dict = field(default_factory=dict)  # The server entry that this change writes (if any).

    @property
    def changed(self) -> bool:
        return self.before != self.after

    def diff(self) -> str:
        def part(doc):
            for k in self.view:
                doc = (doc or {}).get(k) or {}
            return json.dumps(doc, indent=2, sort_keys=True).splitlines() if doc is not None else []

        where = "".join(f"[{json.dumps(k)}]" for k in self.view)
        name = f"{self.path}{where}"
        return "\n".join(difflib.unified_diff(part(self.before) if self.before is not None else [], part(self.after),
                                              f"{name} (now)" if self.before is not None else "(no file)",
                                              f"{name} (after)", lineterm=""))


def server_command(given: str = "") -> str:
    """The full path of bookbot-mcp: the one on the PATH when it is this install, else the one next to this Python."""
    if given:
        return str(Path(given).expanduser().absolute())
    here = Path(sys.executable).parent
    found = shutil.which("bookbot-mcp")
    if found and Path(found).resolve().parent == here.resolve():
        return str(Path(found).absolute())
    if (here / "bookbot-mcp").exists():
        return str(here / "bookbot-mcp")
    if found:
        return str(Path(found).absolute())
    raise SetupError("cannot find the command bookbot-mcp. Install bookbot with the [mcp] extra (the install line of "
                     "the README), or give --command /full/path/to/bookbot-mcp")


def desktop_config(home: Path, platform: str = sys.platform) -> Path:
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if platform.startswith("linux"):
        return home / ".config" / "Claude" / "claude_desktop_config.json"
    raise SetupError("Claude Desktop setup is for macOS and Linux. On Windows, see docs/mcp.md")


def _read(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text() or "{}")
    except (OSError, ValueError) as e:
        raise SetupError(f"cannot read {path}: {e}. Fix it or move it away. Nothing was written.") from None
    if not isinstance(doc, dict):
        raise SetupError(f"{path} is not a JSON object. Nothing was written.")
    return doc


def _with(doc: dict | None, keys: list[str], value) -> dict:
    """A copy of doc with doc[k1][k2]... = value."""
    out = json.loads(json.dumps(doc or {}))
    node = out
    for k in keys[:-1]:
        if not isinstance(node.get(k), dict):
            node[k] = {}
        node = node[k]
    node[keys[-1]] = value
    return out


def _listed(doc: dict | None, key: str, name: str, drop: str = "") -> dict:
    """A copy of doc with name in the list doc[key] (and name out of the list doc[drop])."""
    out = json.loads(json.dumps(doc or {}))
    items = out.get(key) if isinstance(out.get(key), list) else []
    out[key] = items if name in items else [*items, name]
    if drop and isinstance(out.get(drop), list):
        out[drop] = [x for x in out[drop] if x != name]
        if not out[drop]:
            del out[drop]
    return out


def plan(root: Path, client: str, scope: str = "project", *, home: Path | None = None, command: str = "",
         read_only: bool = False, platform: str = sys.platform, keep_env: bool = False) -> list[Change]:
    """The changes of the setup, as data. Nothing is written. keep_env: keep the `env` of the project server (books.yaml
    has no `mcp.token`, so the token still comes from the environment)."""
    if client not in CLIENTS:
        raise SetupError(f"--client is one of {', '.join(CLIENTS)}")
    if scope not in SCOPES:
        raise SetupError(f"--scope is one of {', '.join(SCOPES)}")
    root = Path(root).resolve()
    home = Path(home or Path.home())
    cmd = server_command(command)
    extra = ["--read-only"] if read_only else []
    if client == "generic":
        return []
    if client == "opencode":
        if (root / "opencode.jsonc").exists() and not (root / "opencode.json").exists():
            entry = json.dumps({"books": {"type": "local", "command": [cmd, "--root", ".", *extra]}})
            raise SetupError("opencode.jsonc is JSON with comments: bookbot does not rewrite it. Add this server under "
                             f'"mcp": {{"servers": ...}} by hand: {entry}')
        path = root / "opencode.json"
        before = _read(path)
        server = {"type": "local", "command": [cmd, "--root", ".", *extra]}
        return [Change(path, before, _with(before, ["mcp", "servers", PROJECT_SERVER], server),
                       view=["mcp", "servers"],
                       what=f"OpenCode starts the server `{PROJECT_SERVER}` of this folder", server=server)]
    if client == "claude-desktop":
        path = desktop_config(home, platform)
        before = _read(path)
        server = {"command": cmd, "args": ["--root", str(root), *extra]}
        return [Change(path, before, _with(before, ["mcpServers", SERVER], server),
                       what=f"Claude Desktop starts the server `{SERVER}` for {root}", server=server)]
    settings = root / SETTINGS_LOCAL
    if scope == "project":
        path = root / ".mcp.json"
        before = _read(path)
        server = {"type": "stdio", "command": cmd, "args": ["--root", ".", *extra]}
        env = ((before or {}).get("mcpServers") or {}).get(PROJECT_SERVER, {}).get("env") if keep_env else None
        if env:
            server["env"] = env
        local = _read(settings)
        return [Change(path, before, _with(before, ["mcpServers", PROJECT_SERVER], server),
                       what=f"Claude Code starts the server `{PROJECT_SERVER}` of this folder (the project server)",
                       server=server),
                Change(settings, local, _listed(local, "enabledMcpjsonServers", PROJECT_SERVER,
                                                drop="disabledMcpjsonServers"),
                       what=f"you approve the project server `{PROJECT_SERVER}`, so Claude Code does not ask")]
    path = home / ".claude.json"
    before = _read(path)
    server = {"type": "stdio", "command": cmd, "args": ["--root", str(root), *extra], "env": {}}
    local = _read(settings)
    return [Change(path, before, _with(before, ["projects", str(root), "mcpServers", SERVER], server),
                   view=["projects", str(root), "mcpServers"],
                   what=f"Claude Code starts the server `{SERVER}` in this folder (local scope: private to you)",
                   server=server),
            Change(settings, local, _listed(local, "disabledMcpjsonServers", PROJECT_SERVER,
                                            drop="enabledMcpjsonServers"),
                   what=f"the project server `{PROJECT_SERVER}` of .mcp.json stays off, so it does not start too")]


def _write(change: Change, stamp: str) -> str:
    """Write one change: a backup of the old file first (0600), then an atomic replace that keeps its mode."""
    path = change.path
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = ""
    mode = 0o600
    if path.exists():
        mode = path.stat().st_mode & 0o777
        backup = f"{path}.bookbot-backup-{stamp}"
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(path.read_bytes())
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(change.after, indent=2) + "\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return backup


def token_state(root: Path) -> tuple[str, str]:
    """(where the server finds its token, a note when it is not there yet). It never shows a token."""
    from bookbot.config import ConfigError, load_books
    from bookbot.connectors import secrets

    try:
        books = load_books(root)
    except (ConfigError, OSError, ValueError) as e:
        return "", f"books.yaml does not load: {e}"
    if books.mcp is None or books.owner is None:
        return "", "books.yaml has no `owner:` or no `mcp:` section: the server will not start (see docs/mcp.md)."
    ref = books.mcp.token or ""
    if not ref:
        return "", ("books.yaml has no `mcp.token`, so the server needs BOOKBOT_MCP_TOKEN in its environment, and "
                    "this config does not give it. Add `token: keychain:bookbot-mcp` to the mcp: section of "
                    "books.yaml, then run `bookbot mcp token mint --name laptop --keychain`.")
    try:
        secrets.resolve(ref)
    except secrets.SecretError:
        return ref, (f"no token at {ref} yet. Make one (it prints no secret): bookbot mcp token mint --name "
                     "laptop --keychain")
    return ref, ""


def in_git(path: Path) -> bool:
    """True when git tracks the file."""
    import subprocess

    try:
        done = subprocess.run(["git", "-C", str(path.parent), "ls-files", "--error-unmatch", path.name],
                              capture_output=True, text=True, timeout=10, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def commit_note(changes: list[Change]) -> str:
    """The project scope writes the full path of bookbot-mcp on this machine into .mcp.json: a file of the repo. Say
    not to commit that change. Empty: no note."""
    change = next((c for c in changes if c.path.name in (".mcp.json", "opencode.json") and c.changed), None)
    if change is None:
        return ""
    name = change.path.name
    tracked = in_git(change.path)
    if name == "opencode.json":
        return ((f"{name} is in git. " if tracked else "")
                + f"After this, {name} has the full path of bookbot-mcp on this machine. Do not commit that change: "
                "another machine or another person has another path. Commit files by name, not with `git add -A`.")
    return ((".mcp.json is in git. " if tracked else "")
            + "After this, .mcp.json has the full path of bookbot-mcp on this machine. Do not commit that change: "
            "another machine, a cloud session or another person has another path. "
            + ("Keep the version in git (`bookbot-mcp` with no path, as bookbot init wrote it), or "
               if tracked else "To keep the repo free of it, ")
            + "use `--scope local`: it writes only your own ~/.claude.json and leaves .mcp.json as it is.")


def run(root: Path, client: str, scope: str = "project", *, dry_run: bool = True, home: Path | None = None,
        command: str = "", read_only: bool = False) -> dict:
    """Plan the setup and, with dry_run false, write it. The result as data."""
    ref, note = token_state(Path(root))
    changes = plan(root, client, scope, home=home, command=command, read_only=read_only, keep_env=not ref)
    if client == "generic":
        server = {"command": server_command(command),
                  "args": ["--root", str(Path(root).resolve()), *(["--read-only"] if read_only else [])]}
        return {"ok": True, "dry_run": True, "client": client, "scope": "", "server": server, "changes": [],
                "backups": [], "token": ref, "token_note": note, "commit_note": "",
                "snippet": json.dumps({"mcpServers": {PROJECT_SERVER: server}}, indent=2),
                "next": ("Add this server to the MCP config of your agent (a local, stdio server; the key names differ "
                         "by agent: see docs/agents.md of bookbot), then start the agent again. No config needs the "
                         "token: the server reads it from the keychain.")}
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backups = []
    if not dry_run:
        backups = [b for c in changes if c.changed for b in [_write(c, stamp)] if b]
    restart = ("Quit Claude Desktop fully (Cmd-Q) and open it again. Its log: "
               "~/Library/Logs/Claude/mcp-server-bookbot.log." if client == "claude-desktop" else
               f"Start OpenCode again in the books folder: it reads opencode.json when it starts. The server is "
               f"`{PROJECT_SERVER}`." if client == "opencode" else
               "Quit Claude Code (/exit) and start it again in the books folder: `claude --continue`. Then /mcp shows "
               f"`{PROJECT_SERVER if scope == 'project' else SERVER}` as connected.")
    flags = f"--client {client}" + (f" --scope {scope}" if client == "claude-code" else "")
    return {"ok": True, "dry_run": dry_run, "client": client, "scope": scope if client == "claude-code" else "",
            "server": changes[0].server,
            "changes": [{"file": str(c.path), "what": c.what, "changed": c.changed, "new_file": c.before is None,
                         "diff": c.diff()} for c in changes],
            "backups": backups, "token": ref, "token_note": note, "commit_note": commit_note(changes),
            "next": (f"This was a dry run: nothing changed. To write it, run: bookbot mcp setup {flags} --no-dry-run"
                     if dry_run else restart)}


def text(out: dict) -> str:
    """The result for a person."""
    s = out["server"]
    lines = [f"bookbot mcp setup: {out['client']}{' (' + out['scope'] + ' scope)' if out['scope'] else ''}"
             f"{': a dry run, nothing changed' if out['dry_run'] and out['changes'] else ''}", "",
             "The server: " + " ".join(s["command"] if isinstance(s["command"], list) else [s["command"], *s["args"]]),
             f"The token: {'from the keychain (' + out['token'] + ')' if out['token'] else 'not set up'}. No file "
             "gets the token.", ""]
    if out.get("snippet"):
        lines += ["The entry, for a client with an `mcpServers` file:", "", out["snippet"], ""]
    for i, c in enumerate(out["changes"], 1):
        state = "no change" if not c["changed"] else "a new file" if c["new_file"] else "changes"
        lines += [f"{i}. {c['file']} ({state}): {c['what']}."]
        if c["changed"]:
            lines += ["", c["diff"], ""]
    if out["backups"]:
        lines += ["A copy of each old file: " + ", ".join(out["backups"]), ""]
    if out["token_note"]:
        lines += ["Note: " + out["token_note"], ""]
    if out.get("commit_note"):
        lines += ["Note: " + out["commit_note"], ""]
    lines.append(out["next"])
    return "\n".join(lines)


def main(args) -> int:
    """`bookbot mcp setup` (the parser is in bookbot.mcp.cli)."""
    from bookbot.config import find_root

    try:
        root = Path(args.root).expanduser() if args.root else find_root()
        if not (Path(root) / "books.yaml").is_file():
            raise SetupError(f"no books.yaml in {Path(root).resolve()}. Run it in the books folder, or give --root")
        out = run(root, args.client, args.scope, dry_run=not args.no_dry_run, command=args.server_command,
                  read_only=args.read_only)
    except (SetupError, FileNotFoundError, OSError) as e:
        out = {"ok": False, "error": str(e)}
        print(json.dumps(out) if args.json else f"bookbot mcp setup: {e}")
        return 2
    print(json.dumps(out, sort_keys=True) if args.json else text(out))
    return 0
