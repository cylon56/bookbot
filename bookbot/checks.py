"""The one-call check of a repo: `check.all`. It runs the built-in checks of each book, then the command checks.

Built-in checks, in process and deterministic:
  load      the book loads with no errors (the year-lock plugin errors count, so this covers bean-check and the locks).
  locks     each year-lock entry and each month-lock entry holds. A book with no year lock passes ("no locks").
  snapshot  the closed years equal the snapshot file, if the repo has one.

Then each `checks:` command of books.yaml runs from the repo root. Exit code 0 means that it passed. The last output
line is the detail; when it is a JSON object, the result also has it as `data`.

The result has the time of each check (`seconds`), the end time (`at`, UTC) and the bookbot version.

check_changes runs the built-in checks of a book as it would be after a write, on a temporary copy of the repo: a dry
run uses it to say that the real run would fail.
"""

import datetime as dt
import json
import subprocess
import time
from pathlib import Path

from beancount import loader
from beancount.core import data
from beancount.core.interpolate import BalanceError
from pydantic import BaseModel, Field

import bookbot
from bookbot import snapshot
from bookbot.config import Book, load_books
from bookbot.ops import OpError, op
from bookbot.periods import month_lock
from bookbot.periods.year_lock import digest, digest_of, fingerprints, parse_options
from bookbot.write.overlay import overlay

TIMEOUT = 300  # Seconds for each command check.
DETAIL = 200  # Characters in a detail.
LOAD_DETAIL = 2000  # Characters in the detail of the load row: a broken lock names its entry and the relock command.


class CheckIn(BaseModel):
    books: list[str] = Field(default_factory=list, description="the book ids to check (empty: all books)")
    commands: bool = Field(True, description="also run the command checks of books.yaml")
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class CheckResult(BaseModel):
    book: str
    check: str
    ok: bool
    detail: str = ""
    seconds: float = 0.0  # The time that the check took.
    data: dict | None = None  # A command check whose last output line is a JSON object: that object.


class CheckOut(BaseModel):
    ok: bool
    results: list[CheckResult]
    at: str = ""  # When the checks ended, in UTC (YYYY-MM-DDTHH:MM:SSZ).
    seconds: float = 0.0  # The time of all checks.
    bookbot_version: str = ""
    warnings: list[str] = Field(default_factory=list)  # Not a failure: something for the owner to look at.


AGENT_SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
ANSWER_HOOKS = ("Elicitation", "ElicitationResult")  # Claude Code hooks that can answer an MCP question.


def agent_settings_warnings(root) -> list[str]:
    """Warnings for the Claude Code settings of the repo: a hook that can answer the question of the MCP server in
    place of the person (Elicitation, ElicitationResult). A repo's settings can come with a clone or a pull."""
    out = []
    for rel in AGENT_SETTINGS:
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")  # A Windows editor may write a BOM: it must not hide a hook.
            hooks = (json.loads(text) or {}).get("hooks") or {}
        except (OSError, ValueError, AttributeError) as e:
            out.append(f"{rel}: cannot read it ({type(e).__name__}). Check that it has no Elicitation hook.")
            continue
        found = [h for h in ANSWER_HOOKS if isinstance(hooks, dict) and h in hooks]
        if found:
            out.append(f"{rel} has a hook {', '.join(found)}: it can answer the question of the MCP server in place "
                       "of the person, and a write needs the person's word. Remove it unless you wrote it and know "
                       "what it does (SECURITY.md).")
    return out


def mcp_token_warnings(books) -> list[str]:
    """A warning for each MCP token that ends within 14 days, and when every token has ended (bookbot.mcp.auth)."""
    if books.mcp is None or books.owner is None:
        return []
    import yaml

    from bookbot.mcp import auth  # No MCP SDK import.

    try:
        return auth.expiry_warnings(auth.settings_from_config(books))
    except (OSError, ValueError, yaml.YAMLError) as e:
        return [f"cannot read the MCP token store: {e}"]


def _seconds(start: float) -> float:
    return round(time.perf_counter() - start, 3)


def _json_object(line: str) -> dict | None:
    """The line as a JSON object, or None when it is not one."""
    if not line.lstrip().startswith("{"):
        return None
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _short(text: str, limit: int = DETAIL) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _lock_holds(entries, lock: data.Custom, scope, customs) -> bool:
    expected = str(lock.values[1].value)
    if lock.meta.get("version") == "2":
        return digest_of(fp for fp, _ in fingerprints(entries, int(lock.values[0].value), scope, customs)) == expected
    return digest(entries, lock.date)[0] == expected


def lock_results(entries, options) -> list[tuple[str, str, bool]]:
    """Each year lock and month lock of a loaded book: (kind "year" or "month", its period, it holds). The digests
    are computed here from the entries, with the options of the book, whether or not the main file loads the lock
    plugins: the check of check.all (the `locks` row), and of export.summary."""
    config = next((c for name, c in options.get("plugin", []) if name.endswith("year_lock")), None)
    scope, customs = parse_options(config)
    out = sorted((("year", str(e.values[0].value), _lock_holds(entries, e, scope, customs)) for e in entries
                  if isinstance(e, data.Custom) and e.type == "year-lock"), key=lambda x: x[1])
    # The month locks of a book that closes by month (periods/month_lock.py), with the options of that book.
    month_opts = month_lock.parse_options(month_lock.book_options(entries, options))
    for lock in month_lock.locks_of(entries):
        month = str(lock.values[0].value)
        prints = digest_of(fp for fp, _ in month_lock.fingerprints(entries, month, month_opts))
        out.append(("month", month, prints == str(lock.values[1].value)))
    return out


def balance_failures(errors) -> list[dict]:
    """The balance entries that fail, as {"account", "date"}: for a caller that names the cause."""
    out = []
    for e in errors:
        entry = getattr(e, "entry", None)
        if (isinstance(e, BalanceError) and isinstance(entry, data.Balance)
                and str(e.message).startswith("Balance failed")):
            out.append({"account": entry.account, "date": str(entry.date)})
    return out


def load_uncached(path: str):
    """Load a book with no pickle cache: (entries, errors, options). A temporary copy must not read or write the cache
    of the real book: with BEANCOUNT_LOAD_CACHE_FILENAME the cache can be one file for both. Public as
    bookbot.api.host.load_uncached."""
    load = getattr(loader, "_uncached_load_file", None)
    try:
        return load(path, None, None, None) if load else loader.load_file(path)
    except TypeError:  # Another version of Beancount: its own function.
        return loader.load_file(path)


BOM = b"\xef\xbb\xbf"


def files_with_bom(book: Book, options) -> list[str]:
    """The files of a loaded book (the main file and each included one) that start with a UTF-8 byte order mark, as
    paths from the repo root. Beancount reads the mark as a bad token and loses the first entry of the file."""
    out = []
    for name in sorted({str(book.main_path), *(options.get("include") or [])}):
        try:
            with open(name, "rb") as f:
                if f.read(len(BOM)) != BOM:
                    continue
        except OSError:
            continue
        path, root = Path(name).resolve(), Path(book.root).resolve()
        out.append(path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path))
    return out


def _bom_text(book: Book, options) -> str:
    """The cause and the fix of a load error that a byte order mark makes, or "" when no file has one."""
    files = files_with_bom(book, options)
    if not files:
        return ""
    return (f"{', '.join(files)} {'starts' if len(files) == 1 else 'start'} with an invisible mark (a BOM), so the "
            'first entry is lost. Open the file in your editor and save it as "UTF-8", not "UTF-8 with BOM". ')


def check_book(book: Book, snapshot_file: Path, load=loader.load_file) -> list[CheckResult]:
    """The built-in checks of one book. load: the function that loads the main file. The load row has `data`
    {"balance_failed": [{"account", "date"}, ...]} when a balance entry fails."""
    start = time.perf_counter()
    entries, errors, options = load(str(book.main_path))
    failed = balance_failures(errors)
    results = [CheckResult(
        book=book.id, check="load", ok=not errors, seconds=_seconds(start),
        detail="0 errors" if not errors else _short(
            _bom_text(book, options) + f"{len(errors)} error{'s' if len(errors) != 1 else ''}. "
            + " | ".join(str(e.message) for e in errors[:3]), LOAD_DETAIL),
        data={"balance_failed": failed} if failed else None)]

    start = time.perf_counter()
    states = lock_results(entries, options)
    locks = states
    broken = [period for _, period, holds in states if not holds]
    results.append(CheckResult(
        book=book.id, check="locks", ok=not broken, seconds=_seconds(start),
        detail=("no locks" if not locks else f"{len(locks)} locks hold") if not broken else
        f"{len(broken)} of {len(locks)} locks changed: {', '.join(broken)}"))

    if not snapshot_file.is_file():
        results.append(CheckResult(book=book.id, check="snapshot", ok=True, detail="no snapshot"))
    else:
        old = {k: v for k, v in snapshot.books_of(json.loads(snapshot_file.read_text(encoding="utf-8"))).items()
               if k == book.id}
        now = {book.id: snapshot.check_of(old.get(book.id), entries, errors, options)}  # The closed years only.
        diffs = snapshot.compare(old, now)
        match = "closed years and months match" if "months" in now[book.id] else "closed years match"
        results.append(CheckResult(
            book=book.id, check="snapshot", ok=not diffs,
            detail=match if not diffs else _short(f"{len(diffs)} differences. " + "; ".join(diffs[:3]))))
    return results


def check_changes(book: Book, root: Path, changes: dict[Path, str], snapshot_file: str,
                  skip: list[str] | tuple[str, ...] = ()) -> list[CheckResult]:
    """The built-in checks of a book as it would be after the changes (path -> new text). They run on a temporary
    copy of the repo (bookbot.write.overlay): the real files do not change. skip: folders to leave out of the copy
    (the state folder). A path of the copy in a detail is given as the path of the repo."""
    root = Path(root)
    with overlay(root, changes, skip) as tmp:
        results = check_book(book.model_copy(update={"root": tmp}), tmp / snapshot_file, load=load_uncached)
    real = str(root.resolve())
    for r in results:
        r.detail = r.detail.replace(str(tmp), real).replace(str(tmp.resolve()), real)
    return results


def run_command(check_id: str, run: list[str], root: Path, book: str) -> CheckResult:
    """Run one command check from the repo root. It passes when the exit code is 0."""
    start = time.perf_counter()
    try:
        done = subprocess.run(run, cwd=root, capture_output=True, text=True, timeout=TIMEOUT, check=False, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return CheckResult(book=book, check=check_id, ok=False, detail=f"timeout after {TIMEOUT} s", seconds=_seconds(start))
    except OSError as exc:
        return CheckResult(book=book, check=check_id, ok=False, detail=_short(f"cannot run: {exc}"), seconds=_seconds(start))
    lines = [x for x in (done.stdout + "\n" + done.stderr).splitlines() if x.strip()]
    last = lines[-1] if lines else ""
    return CheckResult(book=book, check=check_id, ok=done.returncode == 0, seconds=_seconds(start),
                       detail=_short(last or f"exit {done.returncode}"), data=_json_object(last))


def plugin_check(books) -> list[CheckResult]:
    """One `plugins` row when the repo has plugins or `operations` modules: not ok when one of them did not load or
    lost an operation (the CLI still works; this row makes CI and the pre-commit hook see it). No row otherwise."""
    from bookbot import plugins

    cat = plugins.current(books.root)
    if not (books.plugins or books.operations or cat.failed or cat.problems):
        return []
    failed = cat.lines()
    loaded = [s.name for s in cat.states.values() if s.status == "ok" and (s.name in books.plugins or s.name == "repo")]
    detail = "; ".join(failed) if failed else f"loaded: {', '.join(loaded) or 'none'}"
    return [CheckResult(book="all", check="plugins", ok=not failed, detail=_short(detail),
                        data={"failed": [s.name for s in cat.failed], "problems": cat.problems})]


def run_checks(books, chosen: list[Book], commands: bool = True, load=loader.load_file) -> list[CheckResult]:
    """The rows of check.all for the chosen books: the built-in checks of each, the command checks of books.yaml
    (commands), the plugins row. load: the function that loads a main file (a writer that just changed a file gives
    load_uncached: no pickle cache can hide its change)."""
    results: list[CheckResult] = []
    for book in chosen:
        results += check_book(book, books.root / books.names.snapshot_file, load=load)
    if commands:
        wanted = {b.id for b in chosen}
        for check in books.checks:
            if check.books and not wanted & set(check.books):
                continue
            results.append(run_command(check.id, check.run, books.root, ",".join(check.books) or "all"))
    return results + plugin_check(books)


@op("check.all", CheckIn, CheckOut, ui="Run all checks")
def check_all(inp: CheckIn) -> CheckOut:
    """Check the books in one call: load, year locks, snapshot, and the command checks. Exit 1 when one fails."""
    books = load_books(inp.root)
    try:
        chosen = [books[b] for b in inp.books] if inp.books else list(books)
    except KeyError as exc:
        raise OpError(str(exc.args[0])) from None
    start = time.perf_counter()
    results = run_checks(books, chosen, commands=inp.commands)
    return CheckOut(ok=all(r.ok for r in results), results=results, seconds=_seconds(start),
                    at=dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), bookbot_version=bookbot.__version__,
                    warnings=agent_settings_warnings(books.root) + mcp_token_warnings(books))
