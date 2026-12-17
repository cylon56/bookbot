"""The history of the books (git), in plain words, and an undo of the last change.

  bookbot history.list                 the last commits: when, what, which files, and whether the last one can be undone
  bookbot changes.undo                 a dry run: the commit that an undo reverts, and whether the checks pass
  bookbot changes.undo --no-dry-run    revert it (a new commit; history is never rewritten)

changes.undo undoes data only: a commit that changed only ledger files (.beancount, not a main file and not a lock),
rules files of a book, or docs/decisions.md. It refuses a commit that touched code, config or security files
(books.yaml, sources.yaml, .claude/, .mcp.json, config/, scripts/, the snapshot, the locks, .pre-commit-config.yaml,
...), a merge, the first commit, and a work tree with changes that are not committed. One exception: a setup file
(SETUP_FILES: the settings of the agent programs, which those programs and lock-household change) may have a change
that is not committed and not staged. An undo never reads or writes it.

Its dry run checks the books as they would be after the undo, on a copy; a real undo runs `git revert --no-commit HEAD`
under the ledger lock, then check.all, and commits only the files of the undone commit, and only when the checks pass.
Else put_back restores those files from the bytes that they had, and nothing else. The preview says in words which
entries go and which come back. On MCP and on the api surface a real undo needs the word UNDO.
"""

from __future__ import annotations

import sqlite3
import subprocess
from collections import Counter
from collections.abc import Iterable
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any

from beancount.core import data
from beancount.parser import parser, printer
from pydantic import BaseModel, ConfigDict, Field

from bookbot import checks
from bookbot.config import Book, BookSet, load_books
from bookbot.edit.core import (
    COMMIT_TIMEOUT,
    DRY_HELP,
    FUNDING,
    ROOT_HELP,
    WriteOut,
    check_all_now,
    failing,
    git,
    git_top_problem,
    is_git_repo,
    load_ledger,
)
from bookbot.ops import OpError, op
from bookbot.periods import month_close, month_lock
from bookbot.periods.closed import last_closed_year
from bookbot.pipeline import gitfiles
from bookbot.pipeline.alerts import shorten
from bookbot.write.guard import FORBIDDEN_LINE
from bookbot.write.lock import LedgerBusy, ledger_lock
from bookbot.write.overlay import overlay

SEP = "\x1f"
DECISIONS = "docs/decisions.md"
MAX_FILES = 20
REGULAR = ("100644", "100755", "000000")  # A file (or none: added or removed). Not a link (120000), not a submodule.
LOCK_TYPES = ("year-lock", "month-lock", "month-lock-options", month_close.CLOSE_TYPE)
# Custom entries that an undo may take back: the log of a refresh (pipeline.log, `runs.beancount`). They decide
# nothing that a book loads or locks. Every other custom entry (a lock, a period close, month-lock-options, a
# fava-extension, ...) is refused.
UNDOABLE_CUSTOM = frozenset({"ingest-run", "ingest-step"})
LOCK_RECORD = ".claude/bookbot-household-lock.json"  # The record of lock-household: git-ignored, never tracked.
# Settings of the agent programs. A change of one that is not committed does not stop an undo: a fixed list, so that
# no other file of the repo is ever left out of the check of the work tree.
SETUP_FILES = frozenset({".mcp.json", ".claude/settings.json", ".claude/settings.local.json", "opencode.json"})
SHOWN_ENTRIES = 3  # Entries that the preview of an undo names. The others are counted.


class HeadCommit(BaseModel):
    hash: str
    short: str
    date: str
    subject: str
    files: list[str]
    modes: dict[str, list[str]] = Field(default_factory=dict)  # Path -> [old mode, new mode] (git file modes).


def parse_raw(out: str) -> dict[str, list[str]]:
    """Path -> [old mode, new mode] from `git diff-tree --raw -z`: records ":OLD NEW SHA SHA STATUS\0PATH\0"."""
    fields = out.split("\0")
    found: dict[str, list[str]] = {}
    i = 0
    while i + 1 < len(fields):
        meta, path = fields[i], fields[i + 1]
        i += 2
        if not meta.startswith(":"):
            continue
        parts = meta[1:].split()
        found[path] = parts[:2]
    return found


def head_commit(root: Path, rev: str = "HEAD") -> tuple[HeadCommit | None, int]:
    """The commit and its number of parents. (None, 0) when the repo has no commit."""
    r = git(root, "rev-list", "--parents", "-n", "1", rev)
    if r.returncode != 0 or not r.stdout.strip():
        return None, 0
    parts = r.stdout.split()
    log = git(root, "log", "-1", f"--format=%H{SEP}%cs{SEP}%s", parts[0])
    sha, day, subject = (log.stdout.rstrip("\n").split(SEP) + ["", "", ""])[:3]
    raw = git(root, "diff-tree", "--no-commit-id", "--raw", "-r", "-z", "--no-renames", "--root", parts[0])
    modes = parse_raw(raw.stdout)
    return (HeadCommit(hash=sha, short=sha[:7], date=day, subject=subject, files=sorted(modes), modes=modes),
            len(parts) - 1)


def data_file(books: BookSet, path: str) -> str:
    """Why an undo may not change this file, or "" when it is a data file of the books."""
    p = PurePosixPath(path)
    if any(part.startswith(".") for part in p.parts):
        return "a hidden file or folder (settings of tools and agents)"
    if path == PurePosixPath(books.names.snapshot_file).as_posix():
        return "the snapshot of the closed periods"
    for book in books:
        if path == PurePosixPath(book.main).as_posix():
            return "the main file of a book (includes, options and plugins)"
        if book.locks:
            locks = PurePosixPath(book.locks)
            if path == locks.as_posix() or p.is_relative_to(locks.parent / "locks"):
                return "a lock of a closed period"
    if p.name.lower().startswith("locks"):
        return "a lock of a closed period"
    if p.suffix == ".beancount":
        for book in books:
            if p.is_relative_to(PurePosixPath(book.ledger_dir)) or p.is_relative_to(PurePosixPath(book.main).parent):
                return ""
        return "a .beancount file outside the folders of the books"
    for book in books:
        rules = {PurePosixPath(r).as_posix() for r in book.rules}
        folder = PurePosixPath(book.ledger_dir) / "rules"
        if path in rules or (p.suffix in (".yaml", ".yml") and p.parent == folder):
            return ""
    if path == DECISIONS:
        return ""
    return "not a data file of the books (code, config or settings)"


class UndoCheck(BaseModel):
    commit: HeadCommit | None = None
    refused: str = ""  # Why changes.undo cannot undo HEAD. Empty: it can.


def undo_check(root: Path, books: BookSet, *, tree: bool = True) -> UndoCheck:
    """Can changes.undo revert HEAD? tree: also check that no tracked file has changes."""
    why = git_top_problem(root)
    if why:
        return UndoCheck(refused=why)
    head, parents = head_commit(root)
    if head is None:
        return UndoCheck(refused="the repo has no commit")
    if parents == 0:
        return UndoCheck(commit=head, refused="the last commit is the first commit of the repo: there is nothing "
                                              "before it to go back to")
    if parents > 1:
        return UndoCheck(commit=head, refused="the last commit is a merge: undo it by review")
    bad = [f"{f} ({why})" for f in head.files if (why := data_file(books, f))]
    if bad and all(f.endswith((".tsx", "custom-dashboards.yaml")) for f in head.files):  # What dashboards.save writes.
        return UndoCheck(commit=head, refused="the last commit changed files that are not data of the books: a "
                                              f"dashboard page ({', '.join(head.files[:5])}). To take a page away, "
                                              "use dashboards_remove (bookbot dashboards.remove)")
    if bad:
        return UndoCheck(commit=head, refused="the last commit changed files that are not data of the books: "
                                              + "; ".join(bad[:5]) + ". Undo it by review")
    if not head.files:
        return UndoCheck(commit=head, refused="the last commit changed no file")
    odd = [f"{f} (mode {' to '.join(m)})" for f, m in head.modes.items() if any(x not in REGULAR for x in m)]
    if odd:
        return UndoCheck(commit=head, refused="the last commit changed a link or a submodule, not a plain file: "
                                              + "; ".join(odd[:5]) + ". Undo it by review")
    changed = directive_changes(root, head.files)
    if changed:
        return UndoCheck(commit=head, refused="the last commit changed lines that decide what the books load or "
                                              "lock (" + "; ".join(changed[:5]) + "). Undo it by review")
    if tree:
        r = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=no")
        dirty = sorted({path for xy, path in gitfiles.porcelain_records(r.stdout)
                        if not (path in SETUP_FILES and xy[0] == " ")})  # A staged one would go into a commit.
        if dirty:
            hint = (f" ({LOCK_RECORD} should not be in git: `git rm --cached {LOCK_RECORD}`, then commit; init "
                    "git-ignores it)") if LOCK_RECORD in dirty else ""
            return UndoCheck(commit=head, refused=f"files have changes that are not committed "
                                                  f"({', '.join(dirty[:5])}). Commit or undo them first{hint}")
    return UndoCheck(commit=head)


# history.list


class HistoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(20, ge=1, le=100, description="the number of commits, the newest first")
    root: str | None = Field(None, description=ROOT_HELP)


class Change(BaseModel):
    hash: str
    short: str
    date: str
    subject: str
    files: list[str]
    more_files: int = 0


class ToolCall(BaseModel):
    at: str
    tool: str
    status: str


class HistoryOut(BaseModel):
    ok: bool
    changes: list[Change]
    can_undo: bool  # changes.undo can revert the newest commit.
    undo_refused: str = ""  # Why it cannot.
    tool_calls: list[ToolCall] = Field(default_factory=list)  # The last calls of the MCP server (its audit log).
    summary: str
    warnings: list[str] = Field(default_factory=list)


def _tool_calls(books: BookSet, most: int = 10) -> tuple[list[ToolCall], str]:
    if books.mcp is None:
        return [], ""
    path = books.root / books.mcp.audit_db
    if not path.is_file():
        return [], ""
    try:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            rows = db.execute("SELECT at, tool, status FROM mcp_audit ORDER BY id DESC LIMIT ?", (most,)).fetchall()
        finally:
            db.close()
    except sqlite3.Error as e:
        return [], f"cannot read the MCP audit log: {e}"
    return [ToolCall(at=str(a), tool=str(t), status=str(s)) for a, t, s in rows], ""


RECORD = "\x1e"  # Starts each commit of log_with_files.


def log_with_files(root: Path, limit: int) -> list[tuple[str, str, str, list[str]]]:
    """(hash, day, subject, the files it changed) of the last commits, in one git call (not one per commit). The
    files are those of `git diff-tree -r --root`: a root commit lists its files, a merge none, no rename detection."""
    r = git(root, "-c", "log.showRoot=true", "log", "-n", str(limit), "-z", "--name-only", "--no-renames",
            "--no-ext-diff", "--no-show-signature",
            f"--format={RECORD}%H{SEP}%cs{SEP}%s")
    out = []
    for record in r.stdout.split(RECORD):
        if not record:
            continue
        head, _, rest = record.partition("\0")
        sha, day, subject = (head.split(SEP) + ["", "", ""])[:3]
        if not sha:
            continue
        rest = rest[1:] if rest.startswith("\n") else rest
        out.append((sha, day, subject, [f for f in rest.split("\0") if f]))
    return out


@op("history.list", HistoryIn, HistoryOut, ui="History", surfaces=("cli", "mcp", "api", "ui"))
def history_list(inp: HistoryIn) -> HistoryOut:
    """List the last changes of the books (git commits) in plain words, and whether changes.undo can undo the last."""
    books = load_books(inp.root)
    root = books.root
    if not is_git_repo(root):
        raise OpError("the books folder is not a git repo, so it has no history")
    out = [Change(hash=sha, short=sha[:7], date=day, subject=subject, files=names[:MAX_FILES],
                  more_files=max(0, len(names) - MAX_FILES)) for sha, day, subject, names in log_with_files(root,
                                                                                                    inp.limit)]
    check = undo_check(root, books)
    calls, warning = _tool_calls(books)
    if not out:
        summary = "The repo has no commit yet."
    else:
        last = out[0]
        n = len(last.files) + last.more_files
        summary = (f"{len(out)} recent change{'s' if len(out) != 1 else ''}. The last: {last.date} \"{last.subject}\" "
                   f"({n} file{'s' if n != 1 else ''}). "
                   + ("changes.undo can undo it." if not check.refused else f"changes.undo cannot undo it: "
                                                                            f"{check.refused}."))
    return HistoryOut(ok=True, changes=out, can_undo=not check.refused, undo_refused=check.refused,
                      tool_calls=calls, summary=summary, warnings=[warning] if warning else [])


# changes.undo


class UndoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class UndoOut(WriteOut):
    reverted: str = ""  # The hash of the commit that the undo reverts.
    subject: str = ""  # Its message.


def _parent_text(root: Path, path: str) -> str:
    """The text of the file before HEAD; "" when HEAD added it (the undo removes it)."""
    r = git(root, "show", f"HEAD^:{path}")
    return r.stdout if r.returncode == 0 else ""


def _head_text(root: Path, path: str) -> str:
    r = git(root, "show", f"HEAD:{path}")
    return r.stdout if r.returncode == 0 else ""


def _entries_of(text: str) -> tuple[Counter, dict[str, data.Directive]]:
    """The entries of a ledger text by their printed form (no file, no line): how many of each (two equal entries
    count two), and one entry of each form."""
    entries, _, _ = parser.parse_string(text)
    printed = [(printer.format_entry(e), e) for e in entries]
    return Counter(k for k, _ in printed), dict(printed)


def directive_changes(root: Path, files: list[str]) -> list[str]:
    """What an undo of HEAD would change in the lines that decide what a book loads or locks: an include, option,
    plugin or other FORBIDDEN_LINE line, or a custom entry (a lock, a period close, a fava-extension), in a ledger file
    of HEAD. The log of a refresh (ingest-run and ingest-step entries, UNDOABLE_CUSTOM) may change: an undo of an
    import takes its log entries back too. Each item names the file and what differs."""
    out = []
    for f in files:
        if not f.endswith(".beancount"):
            continue
        before, after = _parent_text(root, f), _head_text(root, f)
        lines = [Counter(x.strip() for x in t.splitlines() if FORBIDDEN_LINE.match(x)) for t in (before, after)]
        if lines[0] != lines[1]:
            out.append(f"{f}: include, option or plugin lines")
        customs = []
        for t in (before, after):
            entries, _, _ = parser.parse_string(t)
            customs.append(Counter(printer.format_entry(e) for e in entries
                                   if isinstance(e, data.Custom) and e.type not in UNDOABLE_CUSTOM))
        if customs[0] != customs[1]:
            out.append(f"{f}: custom entries (locks, period closes, extensions)")
    return out


def locked_changes(root: Path, books: BookSet, files: list[str]) -> list[str]:
    """The locked periods that undoing HEAD would change: an entry of a locked year or month of a book that differs
    between HEAD and its parent, in one of the ledger files of HEAD."""
    ledgers = [load_ledger(books, b.id) for b in books]
    found: set[str] = set()
    for f in files:
        if not f.endswith(".beancount"):
            continue
        (before, one), (after, two) = _entries_of(_parent_text(root, f)), _entries_of(_head_text(root, f))
        path = (root / f).resolve()
        mine = [x for x in ledgers if path.is_relative_to(x.book.ledger_path.resolve())
                or path.is_relative_to(x.book.main_path.resolve().parent)] or ledgers
        for key in (before - after) + (after - before):
            entry = one.get(key) or two.get(key)
            assert entry is not None  # key is in the Counter of one text or the other.
            for ledger in mine:
                why = ledger.locked(entry.date)
                if why:
                    found.add(f"{ledger.book.id}: {why}")
    return sorted(found)


def lock_state(book: Book) -> tuple[int | None, frozenset[str], Counter]:
    """The closed periods of a book as it loads: the last locked year, the locked or closed months, and its lock and
    close entries (how many of each)."""
    entries, _, _ = checks.load_uncached(str(book.main_path))
    years = []
    for e in entries:
        if isinstance(e, data.Custom) and e.type == "year-lock" and e.values:
            try:
                years.append(int(str(e.values[0].value)))
            except ValueError:
                pass
    file_year = last_closed_year(book)
    years += [file_year] if file_year is not None else []
    months = frozenset(month_close.closed_months(entries)
                       | {str(e.values[0].value) for e in month_lock.locks_of(entries)})
    customs = Counter(printer.format_entry(e) for e in entries if isinstance(e, data.Custom) and e.type in LOCK_TYPES)
    return (max(years) if years else None), months, customs


def unlocks(books: BookSet, changes: dict[Path, str]) -> list[str]:
    """What the books would lose of their closed periods after the changes (the state after the undo, on a copy): a
    locked year or month that is no longer locked, or a lock or close entry that is added, removed or changed."""
    out = []
    now = {b.id: lock_state(b) for b in books}
    with overlay(books.root, changes, skip=(books.names.lock_dir,)) as tmp:
        after = {b.id: lock_state(b.model_copy(update={"root": tmp})) for b in books}
    for book in books:
        (year, months, customs), (year2, months2, customs2) = now[book.id], after[book.id]
        if year is not None and (year2 is None or year2 < year):
            out.append(f"{book.id}: {year} would no longer be a locked year")
        gone = sorted(months - months2)
        if gone:
            out.append(f"{book.id}: {', '.join(gone)} would no longer be closed")
        if customs != customs2:
            out.append(f"{book.id}: a lock or period-close entry would change")
    return out


def _head(root: Path) -> str:
    return git(root, "rev-parse", "-q", "--verify", "HEAD").stdout.strip()


def _reverting(root: Path) -> bool:
    return git(root, "rev-parse", "-q", "--verify", "REVERT_HEAD").returncode == 0


def put_back(root: Path, saved: gitfiles.Saved, index: dict[str, list[bytes]]) -> None:
    """Undo a `git revert --no-commit` that is not committed: the files of the undone commit, their place in the index
    and REVERT_HEAD as they were. saved and index: those files before the revert. No other file is read or written (a
    `git reset --hard` would throw away a setup file that the person changed). OpError when a file or the index cannot
    go back: then the person must know."""
    failed = saved.restore()
    if _reverting(root):
        git(root, "revert", "--quit")
    unstaged = gitfiles.restore_index(root, index)
    if failed or not unstaged:
        what = ", ".join(failed) if failed else "the list of files for the next commit (the git index)"
        raise OpError(f"the undo did not work, and bookbot could not put back {what}: another program holds it. Close "
                      "other programs that use this folder, then run history.list and check.all")


def _money(e: data.Transaction) -> str:
    """The amount of an entry as a person reads it: what the bank or card side moved. "" when that is not clear (two
    currencies, two accounts that moved different amounts): no amount is better than a wrong one.

    The entry comes from the parser, so one posting can have no number (Beancount fills it in). When that is the bank
    or card side, or there is no such side, the amount is the sum of the others."""
    from bookbot.dashboards import custom

    known: list[tuple[str, Decimal, object]] = []  # (account, number, currency) of each posting with a number.
    left_out: list[str] = []  # The accounts of the others.
    plain = True  # No cost and no price: the numbers add up as they are.
    for p in e.postings:
        number = getattr(p.units, "number", None)
        if isinstance(number, Decimal):
            known.append((p.account, number, getattr(p.units, "currency", None)))
            plain = plain and p.cost is None and p.price is None
        else:
            left_out.append(p.account)
    bank = [leg for leg in known if leg[0].startswith(FUNDING)]
    legs, moved = bank, Decimal(0)
    if len(left_out) == 1 and (not bank or left_out[0].startswith(FUNDING)):
        legs, moved = known, abs(sum((n for _, n, _ in known), Decimal(0))) if plain else Decimal(0)
    elif len(left_out) <= 1 and bank:
        numbers = [n for _, n, _ in bank]
        if len({n > 0 for n in numbers}) == 1:  # One side, or a payment from two accounts.
            moved = abs(sum(numbers, Decimal(0)))
        elif len(numbers) == 2 and sum(numbers, Decimal(0)) == 0:  # A transfer.
            moved = abs(numbers[0])
    elif not left_out and plain:
        legs, moved = known, sum((n for _, n, _ in known if n > 0), Decimal(0))
    currencies = {c for _, _, c in legs}
    currency = currencies.pop() if len(currencies) == 1 else None
    return custom.money(moved, currency) if moved and isinstance(currency, str) else ""


def entry_words(e: data.Directive) -> str:
    """An entry in a few plain words: "Coffee, $4.00, Dec 12"."""
    from bookbot.dashboards import custom

    day = f"{custom.MONTH_NAMES[e.date.month - 1]} {e.date.day}"
    if isinstance(e, data.Transaction):
        who = shorten(" ".join((e.payee or e.narration or "").split()), 60) or "(no payee)"
        return ", ".join(x for x in (who, _money(e), day) if x)
    if isinstance(e, data.Open):
        return f"the new account {e.account}, {day}"
    if isinstance(e, data.Balance):
        return f"the balance of {e.account}, {day}"
    return f"a {type(e).__name__.lower()} entry, {day}"


def _changed_accounts(old: data.Transaction, new: data.Transaction) -> str:
    """" (from Expenses:Hobbies to Expenses:Uncategorized)" when an entry goes to another account, else ""."""
    was, now = Counter(p.account for p in old.postings), Counter(p.account for p in new.postings)
    gone, back = sorted((was - now).elements()), sorted((now - was).elements())
    return f" (from {', '.join(gone)} to {', '.join(back)})" if gone and back else ""


def undo_words(root: Path, files: Iterable[str]) -> list[str]:
    """What an undo of HEAD does, in words, a line for each entry: "undo: ..." for an entry that HEAD added (it goes),
    "bring back: ..." for one that HEAD removed, "change back: ..." for one that it changed. After SHOWN_ENTRIES
    entries, the number of the others. The log of a refresh is left out."""
    rows: list[tuple[Any, int, str]] = []
    for f in files:
        if not f.endswith(".beancount"):
            continue
        (before, one), (after, two) = _entries_of(_parent_text(root, f)), _entries_of(_head_text(root, f))
        added = [two[k] for k in (after - before).elements()]
        removed = [one[k] for k in (before - after).elements()]
        for e in removed:
            same = next((a for a in added if type(a) is type(e) and entry_words(a) == entry_words(e)
                         and a.date == e.date), None)
            if same is not None:
                added.remove(same)
                moved = (_changed_accounts(same, e) if isinstance(same, data.Transaction)
                         and isinstance(e, data.Transaction) else "")
                rows.append((e.date, len(rows), f"change back: {entry_words(e)}{moved}"))
            else:
                rows.append((e.date, len(rows), f"bring back: {entry_words(e)}"))
        rows += [(e.date, len(rows) + n, f"undo: {entry_words(e)}") for n, e in enumerate(added)
                 if not (isinstance(e, data.Custom) and e.type in UNDOABLE_CUSTOM)]
    rows.sort(key=lambda r: r[:2])
    more = len(rows) - SHOWN_ENTRIES
    words = [text for _, _, text in rows[:SHOWN_ENTRIES]]
    return words + ([f"and {more} more {'entry' if more == 1 else 'entries'}"] if more > 0 else [])


def _undo(books: BookSet, dry_run: bool) -> dict:
    root = books.root
    check = undo_check(root, books)
    if check.refused:
        raise OpError(f"changes.undo cannot undo the last change: {check.refused}. Nothing was changed")
    head = check.commit
    assert head is not None  # undo_check sets the commit whenever it does not refuse.
    files = head.files
    changes = {root / f: _parent_text(root, f) for f in files}
    locked = locked_changes(root, books, files) + unlocks(books, changes)
    if locked:
        raise OpError(f"undoing the commit {head.short} would change a locked period ({'; '.join(locked)}). A change "
                      "of a closed period is not a task: the owner decides it, outside bookbot. Nothing was changed")
    base: dict[str, Any] = {
        "ok": True, "dry_run": dry_run, "files": files, "reverted": head.hash, "subject": head.subject,
        "previews": [f"Undo {head.short} ({head.date}): {head.subject}", *undo_words(root, files),
                     *(f"File: {f}" for f in files)]}
    result = {**WriteOut(**base).model_dump(), **base}
    if dry_run:
        problems = []
        for book in books:
            problems += failing(checks.check_changes(book, root, changes, books.names.snapshot_file,
                                                     skip=(books.names.lock_dir,)))
        rest = ("The checks pass on a copy of the books without that change." if not problems else
                "The checks fail on a copy of the books without that change, so a real run would change nothing: "
                + "; ".join(problems[:3]) + ".")
        return {**result, "ok": not problems, "problems": problems,
                "summary": f"Dry run: nothing changed. A real run would undo the commit {head.short} with a new "
                           f"commit. {rest}"}
    with gitfiles.Saved(root, files) as saved:
        return _revert(books, head, result, saved)


def _revert(books: BookSet, head: HeadCommit, result: dict, saved: gitfiles.Saved) -> dict:
    """The real undo (_undo made the checks): revert, check, commit. saved: the files of the commit as they are now."""
    root, files = books.root, head.files
    index = gitfiles.index_entries(root, files)
    before = _head(root)
    message = f'Revert "{head.subject}"\n\nThis reverts commit {head.hash}.\nUndone with bookbot changes.undo.\n'
    try:
        r = git(root, "revert", "--no-commit", head.hash)
        if r.returncode != 0:
            put_back(root, saved, index)
            why = gitfiles.commit_problem(r.stderr or r.stdout)
            raise OpError(f"the undo did not start, so nothing changed: {why}")
        bad = check_all_now(books)
        if bad:
            put_back(root, saved, index)
            return {**result, "ok": False, "problems": bad,
                    "summary": "Nothing changed (the undo was put back): check.all fails without that change: "
                               + "; ".join(bad[:3]) + "."}
        # Only the files of the undone commit, whatever else is staged by now. (gitfiles.literal: a flag of git for the
        # same would reach the hooks, and change what their own patterns find.)
        r = git(root, "commit", "-q", "-m", message, "--", *gitfiles.literal(files), timeout=COMMIT_TIMEOUT)
        if r.returncode != 0:
            put_back(root, saved, index)
            why = gitfiles.commit_problem(f"{r.stdout}\n{r.stderr}")
            return {**result, "ok": False, "problems": [why],
                    "summary": f"Nothing changed (the undo was put back): {why}."}
    except subprocess.TimeoutExpired:
        if _head(root) == before:  # Else the commit was made before the time was over.
            put_back(root, saved, index)
            raise OpError("git did not end in time (a check of this folder, or the signing waited for an answer), so "
                          "the undo was put back. Nothing changed") from None
    except OpError:
        if _reverting(root):  # Raised between the revert and the commit, not after a put_back.
            put_back(root, saved, index)
        raise
    except BaseException:
        if _head(root) == before:
            put_back(root, saved, index)
        raise
    saved.restore_modes()  # git made the files again with the umask of the process.
    sha = git(root, "rev-parse", "--short", "HEAD").stdout.strip()
    return {**result, "written": True, "committed": sha,
            "summary": f"Done: undid the commit {head.short} (\"{head.subject}\") with the new commit {sha}. "
                       "check.all passes."}


@op("changes.undo", UndoIn, UndoOut, writes=True, confirm="UNDO", surfaces=("cli", "mcp", "api"))
def changes_undo(inp: UndoIn) -> dict:
    """Undo the last change of the books (the newest commit) with a new commit that reverts it. Data changes only.

    It refuses a commit that touched code, config or security files, links, includes, plugins or lock and close
    entries; a merge, the first commit, a work tree with uncommitted changes (but for the settings of the agent
    programs, such as .mcp.json, which it never touches), a repo whose top level is not the books folder, and any undo
    that would change or reopen a closed period. check.all must pass after the undo, else nothing changes."""
    books = load_books(inp.root)
    try:
        with nullcontext() if inp.dry_run else ledger_lock(books.root, purpose="changes.undo"):
            return _undo(books, inp.dry_run)
    except LedgerBusy as e:
        raise OpError(f"{e} Try again when it is done. Nothing was changed") from None
