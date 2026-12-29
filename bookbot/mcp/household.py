"""`bookbot mcp lock-household`: after the setup, take from Claude Code the tools that run commands, change files,
reach the web or send a file away, in a books folder.

  bookbot mcp lock-household [--root DIR] [--no-dry-run] [--json]            lock
  bookbot mcp lock-household --unlock [--root DIR] [--no-dry-run] [--json]   undo the lock (for a setup task)

A dry run by default: it shows the change of .claude/settings.json as a diff and changes nothing. With --no-dry-run
it writes it (a copy of the old file first, `<file>.bookbot-backup-<time>`, as `bookbot mcp setup` does). It is a
command for the owner, in a terminal: never an MCP tool, and the deny rules of `bookbot init` keep Claude Code from
running it with --no-dry-run.

What it writes, and why. In Claude Code, an `allow` rule only skips a question: it is not a boundary. A `deny` rule
is: the tool is blocked, in every permission mode. So the lock is made of denies:
  deny    the tools that run commands, change files, reach the web, publish or send a file, start a remote run, send a
          message or a notification, or make a worktree (DENY). The deny rules that were there stay.
  allow   the bookbot tools that only read (READ_TOOLS), for the server `books` (.mcp.json) and `bookbot` (the local
          scope and Claude Desktop): Claude Code does not ask before each of these.
The write tools of bookbot (review_decide, tx_edit, tx_add, plan_apply, cash_add, accounts_add, rules_add,
changes_undo, pipeline_execute, dashboards_save, mapping_set, ...) are not in the allow list: each one still runs its
dry run and asks you to type its word.

What it does not cover: Claude Code's own read tools (Read, Grep, Glob) still work, and so does any other MCP server
or connector that you turned on (this file does not name them). It locks the Claude Code sessions of this folder; it
is not a wall in the computer: a program of the same user (or the person at the keyboard) can still change the files.
For that, keep the books in their own user account of the system.

--unlock takes away only the rules that the lock added. The lock writes them to RECORD (.claude/
bookbot-household-lock.json, next to the settings, so that .claude/settings.json keeps only keys that Claude Code
knows). A rule that was there before the lock is never taken away. With no record, --unlock changes nothing.

The order of the writes keeps that true when a run stops in the middle (a crash, a full disk, a closed window). The
lock writes the record first and the settings last; --unlock writes the settings first and takes the record away last.
So a lock that is on always has its record. A step that fails puts both files back as they were.

The text for a person ends with a short summary: what changed, whether the checks of the books pass (bookbot check.all
with no command checks), and one next step. --json prints the result as data (with no checks), as before.

It warns when the settings have a hook that can answer the question of the MCP server (bookbot.checks
agent_settings_warnings). It does not take the hook away: the hook is yours.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from bookbot import platform
from bookbot.generated import replace_bytes
from bookbot.mcp import setup

SETTINGS = ".claude/settings.json"
RECORD = ".claude/bookbot-household-lock.json"  # The rules that the lock added: --unlock takes away these only.
# Whole tools: a deny rule is a real block. Commands, file changes, the web (payee text must not leave the computer
# in a URL), a new worktree, and the tools that can carry the books off the computer: Artifact publishes a page,
# SendUserFile sends a file, RemoteTrigger starts a run on another computer, SendMessage writes to another Claude
# session (one that may not be locked), PushNotification sends text to a phone.
DENY = ("Bash", "PowerShell", "Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch", "EnterWorktree", "Artifact",
        "SendUserFile", "RemoteTrigger", "SendMessage", "PushNotification")
READ_TOOLS = ("whoami", "check_all", "review_list", "tx_find", "history_list", "pipeline_plan", "pipeline_status",
              "pipeline_morning", "periods_list", "report_determinism", "setup_problem", "dashboards_list",
              "mapping_list", "export_summary", "connectors_peek", "books_list", "snapshot_check", "inbox_status")
SERVERS = (setup.PROJECT_SERVER, setup.SERVER)  # books (.mcp.json) and bookbot (local scope, Claude Desktop).
SCHEMA = "https://json.schemastore.org/claude-code-settings.json"
NOTE = ("This locks the Claude Code sessions of this folder. It denies the tools " + ", ".join(DENY[:-1]) + " and "
        + DENY[-1] + ": Claude cannot run a command, change a file, fetch or search the web, make a worktree, publish "
        "or send a file, start a remote run, or send a message or a notification, and each bookbot write still asks "
        "you to type its word. It does not cover Claude's read tools (it can still read the files here), or any other "
        "MCP server or connector that you turned on: this file does not name them. It is not a wall in the computer: "
        "anyone who uses this user account can still change the files. For that, keep the books in their own user "
        "account. To do a setup task later, run `bookbot mcp lock-household --unlock --no-dry-run` in a terminal, do "
        "it, then lock again.")
UNLOCK_NOTE = ("This takes away only the rules that the lock added: Claude Code in this folder may again run commands "
               "and change files, and it asks you first. A rule that was there before the lock stays. Lock again "
               "when the setup task is done: `bookbot mcp lock-household --no-dry-run` in a terminal.")


def commit_step(unlock: bool) -> str:
    """The step after a real lock or unlock: commit the settings. changes.undo works before that commit too (it leaves
    the settings as they are), but it never takes that commit back, so the last change of the books is out of its reach
    after it."""
    message = "lock-household --unlock" if unlock else "lock-household"
    return (f'Then commit {SETTINGS} (git add {SETTINGS} && git commit -m "{message}"), so that the change is '
            "saved with the books. changes.undo works before this commit too, and leaves the settings as they are. It "
            "takes back only the newest commit, and never this one: undo a wrong change of the books first.")


def allow_rules() -> list[str]:
    """The pre-approvals: each read tool of READ_TOOLS, for each server name."""
    return [f"mcp__{server}__{tool}" for server in SERVERS for tool in READ_TOOLS]


def _permissions(doc: dict | None, path: Path) -> dict:
    """The permissions of the settings, checked: a dict whose deny and allow are lists (or not there)."""
    perms = (doc or {}).get("permissions", {})
    if not isinstance(perms, dict):
        raise setup.SetupError(f"{path}: `permissions` is not a JSON object. Fix it by hand; nothing was written.")
    for key in ("deny", "allow"):
        if key in perms and not isinstance(perms[key], list):
            raise setup.SetupError(f"{path}: `permissions.{key}` is not a list. Fix it by hand; nothing was written.")
    return perms


def locked(doc: dict | None, path: Path = Path(SETTINGS)) -> tuple[dict, dict]:
    """(a copy of the settings with the lock, what the lock added). Each rule of DENY and allow_rules() is added once;
    every rule that was there stays, also one that is not a string."""
    perms = _permissions(doc, path)
    out = json.loads(json.dumps(doc or {}))
    added = {"deny": [], "allow": [], "schema": "$schema" not in out, "permissions": "permissions" not in out}
    out.setdefault("$schema", SCHEMA)
    perms = json.loads(json.dumps(perms))
    for key, rules in (("deny", DENY), ("allow", allow_rules())):
        have = list(perms.get(key) or [])
        new = [r for r in rules if r not in have]
        perms[key] = [*have, *new]
        added[key] = new
    out["permissions"] = perms
    return out, added


def unlocked(doc: dict | None, added: dict, path: Path = Path(SETTINGS)) -> dict:
    """A copy of the settings with the rules in `added` (the record of the lock) taken away, and nothing else. A list,
    or the permissions that the lock made and that is empty again goes too, and the $schema that it added."""
    perms = _permissions(doc, path)
    out = json.loads(json.dumps(doc or {}))
    perms = json.loads(json.dumps(perms))
    for key in ("deny", "allow"):
        ours = set(added.get(key) or [])
        if key in perms:
            perms[key] = [r for r in perms[key] if not (isinstance(r, str) and r in ours)]
            if not perms[key] and ours:
                del perms[key]
    if "permissions" in out:
        out["permissions"] = perms
        if not perms and added.get("permissions"):
            del out["permissions"]
    if added.get("schema") and out.get("$schema") == SCHEMA:
        del out["$schema"]
    return out


def read_record(root: Path) -> dict | None:
    """The record of the lock (the rules that it added), or None when there is none."""
    path = root / RECORD
    if not path.exists():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))  # A Windows editor may write a BOM.
    except (OSError, ValueError) as e:
        raise setup.SetupError(f"cannot read {path}: {e}. Nothing was written.") from None
    if not isinstance(doc, dict) or not all(isinstance(doc.get(k, []), list) for k in ("deny", "allow")):
        raise setup.SetupError(f"{path} is not a record of bookbot. Nothing was written.")
    return doc


def _write_record(root: Path, record: dict) -> None:
    """Write the record in one step, and wait until it is on the disk: the settings change only after that."""
    path = root / RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        platform.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@dataclass(frozen=True)
class _Before:
    """A file as it was before a run: its bytes (None: no file)."""

    path: Path
    data: bytes | None

    @classmethod
    def of(cls, path: Path) -> _Before:
        return cls(path, path.read_bytes() if path.exists() else None)

    def put_back(self) -> None:
        """Make the file as it was. A file that did not change is not written."""
        if self.data is None:
            self.path.unlink(missing_ok=True)
        elif not self.path.exists() or self.path.read_bytes() != self.data:
            replace_bytes(self.path, self.data)


def _apply(root: Path, change: setup.Change | None, *, record: dict | None, remove: bool) -> list[str]:
    """Do the writes of a lock (record: its new record) or of an unlock (record None: take the record away), in the
    order that the module text gives. change: the new settings (None: they stay); remove: take the settings file away.
    The backups that it made. When a step fails, both files are as they were, and no backup stays."""
    settings, old_record = root / SETTINGS, root / RECORD
    before = (_Before.of(settings), _Before.of(old_record))
    mode = settings.stat().st_mode & 0o777 if settings.exists() else None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")  # Two runs in one second: two copies.
    backup = ""
    try:
        if record is not None:
            _write_record(root, record)
        if change is not None and remove:
            platform.replace(settings, f"{settings}.bookbot-backup-{stamp}")
            backup = f"{settings}.bookbot-backup-{stamp}"
        elif change is not None:
            backup = setup._write(change, stamp)
        if record is None:
            old_record.unlink(missing_ok=True)
    except BaseException as e:
        try:
            for file in before:  # The settings first: while they have the lock, its record must be there.
                file.put_back()
            if mode is not None:
                os.chmod(settings, mode)
        except OSError as again:
            raise setup.SetupError(f"{e}. Then {SETTINGS} and {RECORD} could not be put back ({again}). Run `bookbot "
                                   "mcp lock-household --unlock --no-dry-run` to take the lock away, or look at the "
                                   f"copies {SETTINGS}.bookbot-backup-*") from e
        if backup:
            with contextlib.suppress(OSError):
                os.unlink(backup)
        if isinstance(e, OSError):
            raise setup.SetupError(f"{e}. Nothing was changed: {SETTINGS} and {RECORD} are as they were.") from e
        raise
    return [backup] if backup else []


def run(root: Path | str, *, unlock: bool = False, dry_run: bool = True) -> dict:
    """Plan the change of .claude/settings.json and, with dry_run false, write it (and the record of the lock). The
    result as data."""
    from bookbot.checks import agent_settings_warnings

    root = Path(root).resolve()
    if not (root / "books.yaml").is_file():
        raise setup.SetupError(f"no books.yaml in {root}. Run it in the books folder, or give --root")
    path = root / SETTINGS
    before = setup._read(path)
    record = read_record(root)
    warnings = agent_settings_warnings(root)
    new_record = None
    if unlock:
        what = "the rules of the lock are taken away: Claude Code may again run commands and edit files (it asks first)"
        if record is None:
            after = before
            warnings.append(f"there is no record of a lock of bookbot ({RECORD}), so nothing is taken away: a rule "
                            "that you wrote yourself stays. Take a rule away by hand if you want to.")
        else:
            after = unlocked(before, record, path)
    else:
        what = "Claude Code may not run commands, change files, use the web, send a file away or make worktrees"
        after, added = locked(before, path)
        if record is not None:  # Locked before: keep what that lock added, with what this one adds.
            added = {**added, **record, **{k: [*record.get(k, []), *(r for r in added[k] if r not in record.get(k, []))]
                                           for k in ("deny", "allow")}}
        new_record = {"deny": added["deny"], "allow": added["allow"], "schema": bool(added["schema"]),
                      "permissions": bool(added["permissions"]), "file": bool(added.get("file", before is None))}
    remove = bool(unlock and record is not None and record.get("file") and after == {})
    change = setup.Change(path, before, after if after is not None else {}, what=what)
    changed = before is not None and change.changed if unlock else change.changed
    backups: list[str] = []
    if not dry_run and (new_record is not None or record is not None):
        backups = _apply(root, change if changed else None, record=new_record, remove=remove)
    flags = "--unlock " if unlock else ""
    next_step = (f"This was a dry run: nothing changed. To write it, run in a terminal: bookbot mcp lock-household "
                 f"{flags}--no-dry-run" if dry_run and changed else
                 "Nothing to change." if not changed else
                 "Quit Claude Code (/exit) and start it again in the books folder, so that it reads the new rules. "
                 + commit_step(unlock))
    return {"ok": True, "dry_run": dry_run, "unlock": unlock, "file": str(path), "changed": changed,
            "new_file": before is None, "removed_file": remove and changed, "diff": change.diff() if changed
            else "", "what": what, "backups": backups, "deny": list(DENY), "allow": allow_rules(),
            "record": str(root / RECORD), "warning": " ".join(warnings), "note": UNLOCK_NOTE if unlock else NOTE,
            "next": next_step}


def checks_line(root: Path | str) -> str:
    """Whether the built-in checks of the books pass, in a few words (no command check runs)."""
    from bookbot.checks import CheckIn, check_all

    try:
        result = check_all(CheckIn(root=str(root), commands=False))
    except Exception as e:  # noqa: BLE001 - the lock is written; a check that cannot run is told, not raised.
        return f"Checks: they could not run ({e}). Run bookbot check.all to see why."
    bad = [f"{r.book} {r.check}: {r.detail}" for r in result.results if not r.ok]
    return (f"Checks: all {len(result.results)} pass." if result.ok else
            "Checks: they do not all pass: " + "; ".join(bad) + ". Run bookbot check.all to see what to fix.")


def summary(out: dict, checks: str) -> list[str]:
    """The last lines of the text: what changed, the checks, and one next step."""
    if out["dry_run"] and out["changed"]:
        done = "Nothing changed yet (a dry run)."
        step = f"bookbot mcp lock-household {'--unlock ' if out['unlock'] else ''}--no-dry-run, in a terminal."
    elif not out["changed"]:
        done = ("Nothing to change: there is no lock to take away." if out["unlock"] else
                "Nothing to change: the lock is on already.")
        step = "nothing." if out["unlock"] else "open Claude in the books folder, as before."
    elif out["unlock"]:
        done = "Unlocked: Claude Code in this folder may again run commands and change files (it asks first)."
        step = "do the setup task, then lock again: bookbot mcp lock-household --no-dry-run."
    else:
        done = "Locked: Claude Code in this folder can no longer run commands, change files or use the web."
        step = "quit Claude Code (/exit) and start it again in the books folder."
    return ["Summary:", f"  {done}", f"  {checks}", f"  Next: {step}"]


def text(out: dict, checks: str = "") -> str:
    """The result for a person. checks: the line of checks_line() for the summary at the end (none: no summary)."""
    head = "bookbot mcp lock-household" + (" --unlock" if out["unlock"] else "")
    lines = [f"{head}{': a dry run, nothing changed' if out['dry_run'] and out['changed'] else ''}", "",
             f"{out['file']} ({'no change' if not out['changed'] else 'a new file' if out['new_file'] else 'changes'})"
             f": {out['what']}."]
    if out["changed"]:
        lines += ["", out["diff"], ""]
    if out["backups"]:
        lines += ["A copy of the old file: " + ", ".join(out["backups"]), ""]
    if out.get("warning"):
        lines += ["Warning: " + out["warning"], ""]
    lines += ["Note: " + out["note"], "", out["next"]]
    if checks:
        lines += ["", *summary(out, checks)]
    return "\n".join(lines)


def main(args) -> int:
    """`bookbot mcp lock-household` (the parser is in bookbot.mcp.cli)."""
    from bookbot.config import ConfigError, find_root

    try:
        root = Path(args.root).expanduser() if args.root else find_root()
        out = run(root, unlock=args.unlock, dry_run=not args.no_dry_run)
    except (setup.SetupError, ConfigError, FileNotFoundError, OSError) as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else f"bookbot mcp lock-household: {e}")
        return 2
    print(json.dumps(out, sort_keys=True) if args.json else text(out, checks_line(root)))
    return 0
