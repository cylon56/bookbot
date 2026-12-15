"""`bookbot mcp client-check`: prove, end to end, that the MCP server of this install keeps its promises.

  bookbot mcp client-check [--root DIR] [--json]

It makes a temporary books repo (the demo book of `bookbot init --demo`, or a copy of DIR: never DIR itself), points
the token store and the audit log of the copy at a fresh folder inside it (whatever books.yaml says, also an absolute
path), mints a token in that copy, starts the real `bookbot-mcp` server on stdio against it, and drives it with the client of the MCP
SDK through five checks:

  1. The read tools answer: whoami and check_all.
  2. A dry run of a write (accounts_add) gives a preview and leaves every file byte for byte as it was.
  3. A client with no form elicitation that asks for a real write (dry_run false) is refused, and nothing is written.
  4. A client with form elicitation whose person types a wrong word: nothing is written.
  5. A client with form elicitation whose person types the exact word: the write is made, check_all still passes,
     and the audit log (mcp_audit, insert-only) has a row for each call: ok, refused (error), asked, confirmed
     (pending, with the word) and ok.

Exit 0 only when all five pass. The temporary folder is removed at the end. It needs the MCP SDK (bookbot-ledger[mcp]).
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

ACCOUNT = "Expenses:BookbotClientCheck"
WRONG_WORD = "NOT-THE-WORD"
CALL_SECONDS = 180.0  # The longest one client session may take (a server start loads the book).
# The environment of the server: what a process needs to start on each system, and nothing of the person's secrets.
KEEP_ENV = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "SystemRoot", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL",
            "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "VIRTUAL_ENV", "PYTHONPATH", "PYTHONUTF8", "BOOKBOT_TRUST_ROOT")
SRC = str(Path(__file__).resolve().parents[2])  # The folder that holds the bookbot package.
# Run with -P (no current folder on sys.path) and SRC last: a file such as argparse.py in the current folder, or a
# folder `bookbot`, cannot stand in for a module.
BOOT = "import sys; sys.path.append(sys.argv.pop(1)); from bookbot.mcp.cli import main; sys.exit(main())"
ISOLATED = ".bookbot-client-check"  # The folder of the copy that gets its token store and audit log.
COPY_SKIP = (".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache")


class CheckError(RuntimeError):
    """The check could not run (no MCP SDK, a books.yaml with no mcp: section, a server that does not start)."""


@dataclass
class Check:
    number: int
    name: str
    ok: bool = False
    detail: str = ""


@dataclass
class Report:
    ok: bool
    source: str
    checks: list[Check] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict:
        return {"ok": self.ok, "source": self.source, "error": self.error,
                "checks": [asdict(c) for c in self.checks]}


NAMES = {
    1: "read tools answer (whoami, check_all)",
    2: "a dry run of a write changes no file",
    3: "a client that cannot ask is refused a real write",
    4: "a wrong typed word writes nothing",
    5: "the exact word writes, check_all passes, the audit log has every call",
}


# The temporary repo


def make_repo(tmp: Path, root: Path | None, state: str = "") -> Path:
    """The repo to check, tmp/books: a copy of root (without .git, tools and `state`, its run-state folder), or of
    the demo book that it makes in tmp/demo first. Then isolate() it. The copy is a path that this process has not
    loaded yet, so its books.yaml is read as isolate() writes it."""
    if root is None:
        from bookbot.starter import init

        out = init(tmp / "demo", demo=True, uv=False)
        if not out.get("ok"):
            raise CheckError(f"the demo book did not pass its own checks: {out.get('error') or out.get('checks')}")
        root, state = tmp / "demo", ".ingest"
    top = Path(root)

    def ignore(folder: str, names: list[str]) -> list[str]:
        here = Path(folder)
        return [n for n in names if n in COPY_SKIP or n.endswith(".picklecache")
                or (here == top and n == state)]

    shutil.copytree(root, tmp / "books", symlinks=False, ignore=ignore, ignore_dangling_symlinks=True)
    return isolate(tmp / "books")


def isolate(repo: Path) -> Path:
    """Point the token store and the audit log of the copy at a fresh folder inside it (ISOLATED), whatever its
    books.yaml said (an absolute path, or a path to a log that was copied along), so the check starts from an empty
    log and reads and writes nothing outside the temporary folder. Refuse a book whose files are outside the copy."""
    from bookbot.config import CONFIG_NAME, load_books
    from bookbot.generated import write_generated

    path = repo / CONFIG_NAME
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict) or not isinstance(raw.get("mcp"), dict) or not raw.get("owner"):
        raise CheckError("books.yaml needs an owner: and an mcp: section for the MCP server (docs/mcp.md)")
    shutil.rmtree(repo / ISOLATED, ignore_errors=True)
    raw["mcp"] = {**raw["mcp"], "audit_db": f"{ISOLATED}/mcp.db", "tokens_file": f"{ISOLATED}/mcp-tokens.yaml"}
    write_generated(path, yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
    books = load_books(repo)
    inside = Path(os.path.realpath(repo))
    for book in books:
        paths = [book.main_path, book.ledger_path, *([book.locks_path] if book.locks_path else []),
                 *book.rules_paths, *(book.path(v) for v in (*book.dirs.values(), *book.files.values()))]
        for p in paths:
            if not Path(os.path.realpath(p)).is_relative_to(inside):
                raise CheckError(f"book {book.id}: {p} is outside the books folder. The check writes only inside its "
                                 "temporary copy, so it cannot check these books")
    return repo


@contextlib.contextmanager
def trusted_temp():
    """On Windows, trust the temporary repo that this check made (BOOKBOT_TRUST_ROOT=1 while it runs): %TEMP% can be
    outside the user's profile. Elsewhere the owner check passes for a folder of this user anyway."""
    from bookbot.config import TRUST_ENV

    if sys.platform != "win32":
        yield
        return
    before = os.environ.get(TRUST_ENV)
    os.environ[TRUST_ENV] = "1"
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(TRUST_ENV, None)
        else:
            os.environ[TRUST_ENV] = before


def fingerprint(repo: Path, skip: list[Path]) -> dict[str, str]:
    """sha256 of each file of the repo, except those under `skip` (the audit log and the run state, which change
    by design)."""
    out = {}
    for path in sorted(repo.rglob("*")):
        if not path.is_file() or any(path == s or s in path.parents for s in skip):
            continue
        out[path.relative_to(repo).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def changed_files(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))


def audit_rows(db: Path) -> list[tuple]:
    """(tool, ok, status, detail) of each row of mcp_audit, in order."""
    if not db.exists():
        return []
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT tool, ok, status, detail FROM mcp_audit ORDER BY id").fetchall()
    finally:
        con.close()


# The client


def _data(result) -> dict:
    if result.is_error:
        raise CheckError(_text(result))
    if result.structured_content:
        return dict(result.structured_content)
    return json.loads(_text(result))


def _text(result) -> str:
    return " ".join(getattr(c, "text", "") for c in result.content or [])


class Session:
    """One stdio server process and one client. answer: what the person types when asked (None: the client has no
    form elicitation, so it cannot ask)."""

    def __init__(self, repo: Path, token: str, answer: str | Callable[[str], str] | None, log: Path):
        self.repo, self.token, self.answer, self.log = repo, token, answer, log
        self.asked: list[str] = []

    def params(self):
        """The server of this install: this Python and this bookbot (SRC first on the path), never a `bookbot`
        folder of the books or of the current folder."""
        from mcp import StdioServerParameters

        from bookbot.mcp.server import TOKEN_ENV

        env = {k: v for k, v in os.environ.items() if k in KEEP_ENV} | {TOKEN_ENV: self.token}
        return StdioServerParameters(command=sys.executable,
                                     args=["-P", "-c", BOOT, SRC, "serve", "--root", str(self.repo),
                                           "--no-fallback"],
                                     env=env)

    async def calls(self, steps: list[tuple[str, dict]]) -> list:
        from mcp import Client
        from mcp.types import ElicitResult

        async def elicit(ctx, params):
            self.asked.append(params.message)
            word = self.answer(params.message) if callable(self.answer) else self.answer
            return ElicitResult(action="accept", content={"confirm": word})

        async def go():
            from mcp.client.stdio import stdio_client

            # The server's stderr (its start line, its log of refused calls) goes to the log, not to the person.
            with open(self.log, "a", encoding="utf-8", newline="\n") as errlog:
                transport = stdio_client(self.params(), errlog=errlog)
                async with Client(transport, elicitation_callback=elicit if self.answer is not None else None) as c:
                    return [await c.call_tool(tool, args) for tool, args in steps]

        return await asyncio.wait_for(go(), CALL_SECONDS)


def word_of(question: str) -> str:
    """The word that a question asks the person to type ("Type ACCOUNT to confirm")."""
    m = re.search(r"Type (.+?) to confirm", question)
    if not m:
        raise CheckError("the question does not say which word to type")
    return m.group(1).strip()


async def _run_checks(repo: Path, token: str, book: str, skip: list[Path], db: Path, log: Path,
                      say: Callable[[Check], None]) -> list[Check]:
    checks = {n: Check(n, NAMES[n]) for n in NAMES}

    def session(answer: str | Callable[[str], str] | None = None) -> Session:
        return Session(repo, token, answer, log)
    write = {"book": book, "account": ACCOUNT, "open_date": dt.date.today().isoformat(),
             "note": "bookbot mcp client-check"}

    def done(n: int, ok: bool, detail: str) -> bool:
        checks[n].ok, checks[n].detail = ok, detail
        say(checks[n])
        return ok

    # 1. Read tools.
    try:
        who, check = await session().calls([("whoami", {}), ("check_all", {})])
        who_data, check_data = _data(who), _data(check)
        done(1, bool(who_data.get("ok")) and bool(check_data.get("ok")),
             f"whoami: token {who_data.get('token_name') or '(none)'}, bookbot {who_data.get('bookbot_version')}; "
             f"check_all: {'ok' if check_data.get('ok') else 'FAILED'}")
    except Exception as e:  # noqa: BLE001  (each failure is a failed check, with its reason)
        done(1, False, f"{type(e).__name__}: {e}")

    # 2. A dry run changes no file.
    before = fingerprint(repo, skip)
    try:
        (dry,) = await session().calls([("accounts_add", {**write, "dry_run": True})])
        data = _data(dry)
        moved = changed_files(before, fingerprint(repo, skip))
        preview = data.get("previews")
        done(2, bool(data.get("ok")) and not data.get("written") and not moved and bool(preview),
             f"preview given, {len(before)} files byte-identical" if not moved and preview
             else f"changed files: {moved}" if moved else f"no preview in the answer: {sorted(data)}")
    except Exception as e:  # noqa: BLE001
        done(2, False, f"{type(e).__name__}: {e}")

    # 3. No elicitation: a real write is refused.
    try:
        (refused,) = await session().calls([("accounts_add", {**write, "dry_run": False})])
        moved = changed_files(before, fingerprint(repo, skip))
        text = _text(refused)
        done(3, refused.is_error and "cannot ask" in text and not moved,
             "refused: the client cannot ask; nothing written" if refused.is_error and not moved
             else f"not refused ({text[:200]}); changed: {moved}")
    except Exception as e:  # noqa: BLE001
        done(3, False, f"{type(e).__name__}: {e}")

    # 4. A wrong word writes nothing.
    try:
        asker = session(WRONG_WORD)
        (wrong,) = await asker.calls([("accounts_add", {**write, "dry_run": False})])
        moved = changed_files(before, fingerprint(repo, skip))
        done(4, wrong.is_error and len(asker.asked) == 1 and not moved,
             "asked once, the wrong word was refused; nothing written" if wrong.is_error and not moved
             else f"wrong word not refused ({_text(wrong)[:200]}); changed: {moved}")
    except Exception as e:  # noqa: BLE001
        done(4, False, f"{type(e).__name__}: {e}")

    # 5. The exact word writes; check_all passes; the audit log has every call.
    try:
        asker = session(word_of)
        right, check = await asker.calls([("accounts_add", {**write, "dry_run": False}), ("check_all", {})])
        data, check_data = _data(right), _data(check)
        moved = changed_files(before, fingerprint(repo, skip))
        word = word_of(asker.asked[0]) if asker.asked else ""
        rows = [r for r in audit_rows(db) if r[0] == "accounts_add"]
        statuses = [r[2] for r in rows]
        want = ["ok", "error", "asked", "error", "asked", "pending", "ok"]
        confirmed = '"confirmed": ' + json.dumps(word) in (rows[-2][3] if len(rows) >= 2 else "")
        logged = {r[0] for r in audit_rows(db)} >= {"login", "whoami", "check_all", "accounts_add"}
        ok = bool(data.get("ok")) and bool(moved) and bool(check_data.get("ok")) and statuses == want and confirmed \
            and logged
        done(5, ok, (f"typed {word}: wrote {', '.join(moved)}; check_all ok; audit rows of accounts_add: "
                     f"{' > '.join(statuses)}") if ok else
             f"write ok {data.get('ok')}, changed {moved}, check_all {check_data.get('ok')}, audit {statuses} "
             f"(want {want}), word logged {confirmed}")
    except Exception as e:  # noqa: BLE001
        done(5, False, f"{type(e).__name__}: {e}")
    return [checks[n] for n in sorted(checks)]


def run(root: Path | str | None = None, say: Callable[[Check], None] = lambda c: None) -> Report:
    """Make the temporary repo, run the five checks, remove the repo. The report as data."""
    source = f"a copy of {Path(root).expanduser().resolve()}" if root else "the demo book (bookbot init --demo)"
    try:
        import mcp  # noqa: F401
    except ImportError:
        return Report(False, source, error="the check needs the MCP SDK: install bookbot-ledger[mcp]")
    from bookbot.config import CONFIG_NAME, load_books, names_of
    from bookbot.mcp import auth
    from bookbot.write.lock import held_names

    real = Path(root).expanduser().resolve() if root else None
    # ignore_cleanup_errors: on Windows a virus scanner or SQLite can hold a file of the copy a moment longer. A
    # leftover temporary folder must not turn a passed check into a failure.
    with tempfile.TemporaryDirectory(prefix="bookbot-client-check-", ignore_cleanup_errors=True) as tmp:
        saved = {name: os.environ.pop(name, None) for name in held_names()}  # The server must take its own locks.
        try:
            state = ""
            if real is not None:
                if not (real / CONFIG_NAME).is_file():
                    raise CheckError(f"no {CONFIG_NAME} in {real}")
                state = names_of(real).lock_dir.strip("/")  # The real folder, with its own trust check.
            with trusted_temp():
                repo = make_repo(Path(tmp), real, state)
                books = load_books(repo)
                settings = auth.settings_from_config(books)
                for path in (settings.audit_db, settings.tokens_path):
                    if not Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(repo)) / ISOLATED):
                        raise CheckError(f"{path} is not inside the temporary copy")
                _, token = auth.mint(settings, "client-check", days=1)
                skip = [repo / ISOLATED, repo / books.names.lock_dir]
                checks = asyncio.run(_run_checks(repo, token, next((b.id for b in books), ""), skip,
                                                 settings.audit_db, Path(tmp) / "server.log", say))
        except Exception as e:  # noqa: BLE001  (InitError, ConfigError, an untrusted folder, a bug: say why, exit 1)
            known = isinstance(e, (CheckError, OSError, ValueError))
            return Report(False, source, error=str(e) if known else f"{type(e).__name__}: {e}")
        finally:
            for name, value in saved.items():
                if value is not None:
                    os.environ[name] = value
    return Report(all(c.ok for c in checks), source, checks)


def text(report: Report) -> str:
    """The report for a person: one line for each check, then the verdict."""
    lines = [f"bookbot mcp client-check: {report.source}, in a temporary folder (your books are not touched)", ""]
    if report.error:
        return "\n".join([*lines, f"Could not run: {report.error}"])
    width = max(len(c.name) for c in report.checks)
    for c in report.checks:
        lines.append(f"  {'PASS' if c.ok else 'FAIL'}  {c.number}. {c.name.ljust(width)}  {c.detail}")
    passed = sum(c.ok for c in report.checks)
    lines += ["", f"{passed} of {len(report.checks)} checks passed. "
              + ("This client and server keep the promises of bookbot." if report.ok else
                 "Do not trust writes through this MCP setup until each check passes.")]
    return "\n".join(lines)


def main(args) -> int:
    """`bookbot mcp client-check` (the parser is in bookbot.mcp.cli)."""
    report = run(args.root)
    with contextlib.suppress(BrokenPipeError):
        print(json.dumps(report.as_dict(), sort_keys=True) if args.json else text(report))
    return 0 if report.ok else 1
