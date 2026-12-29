"""The files that a run changed, and how to put them back; one commit of bookbot, made aside and then published in one
step (OwnCommit); and why git refused a commit, in plain words (commit_problem). All paths are relative to the repo
root."""

import contextlib
import filecmp
import io
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from bookbot import platform
from bookbot.generated import replace_bytes
from bookbot.ops import OpError
from bookbot.security import redact

NOT_A_REPO = "the books folder is not a git repo"
LOCK_WAIT = 2.0  # Seconds to wait for another git program that holds the index.
REF_WAIT = 60.0  # Seconds for git to move a branch.
# What each git command here gets, but for a commit, and a checkout in the folder of the books. No hook of the repo runs
# for the bookkeeping (post-index-change runs for each index, also for a temporary one): the folder of the hooks is one
# that is not there. And no command that only reads takes a lock or writes the index (git status does, to note the times
# of the files).
QUIET = ("--no-optional-locks", "-c", f"core.hooksPath={(Path(__file__).resolve().parent / 'no-hooks').as_posix()}",
         "-c", "core.fsmonitor=false")
_ENV: ContextVar[Mapping[str, str] | None] = ContextVar("bookbot_git_env", default=None)  # See OwnCommit.index.
_LAND: ContextVar["OwnCommit | None"] = ContextVar("bookbot_git_land", default=None)  # See OwnCommit.committing.


class GitFailed(OpError):
    """git could not read something. That is never the same as "there is nothing": a file that git cannot read is not a
    file that was removed."""


def problem(root: Path) -> str:
    """Why git cannot work for this folder, in plain words, or "": git cannot be started (git_not_started), or the
    folder is not in a git repo. The two are never mixed up: each has another fix."""
    try:
        r = _git(root, "rev-parse", "--is-inside-work-tree")
    except OSError as e:
        return platform.git_not_started(e)
    if r.returncode == 0 and r.stdout.strip() == b"true":
        return ""
    if b"xcode-select" in r.stderr or b"xcrun: error" in r.stderr:  # macOS: a starter with no git behind it.
        return platform.git_missing()
    return NOT_A_REPO


def literal(paths: Iterable[str]) -> list[str]:
    """The paths as git arguments with no pattern in them: "a[1].txt" is one file. Not `git --literal-pathspecs`: git
    gives that to its hooks in their environment, and a hook with a pattern ("*.py") then silently checks nothing."""
    return [f":(literal){p}" for p in paths]


def tracked(paths: Iterable[str], root: Path) -> set[str]:
    """The paths that git tracks (also when the file was removed from the work tree)."""
    paths = sorted(paths)
    if not paths:
        return set()
    return {p for p in _path_text(_read(root, "ls-files", "-z", "--", *literal(paths))).split("\0") if p}


def _path_text(out: bytes) -> str:
    """The NUL-separated paths that git wrote, as text. A name that is not UTF-8 keeps its own bytes (surrogateescape):
    two files never get one name, and the path still opens the file."""
    return out.decode("utf-8", "surrogateescape")


def stageable(paths: Iterable[str], root: Path) -> list[str]:
    """The paths that git add can take: files that exist, and tracked files that were removed. A path that is
    neither would make git add fail for all the paths."""
    paths = sorted(paths)
    known = tracked([p for p in paths if not (root / p).exists()], root)
    return [p for p in paths if (root / p).exists() or p in known]


def changed(root: Path) -> set[str]:
    """Changed and new files that git tracks or would track (.gitignore applies). A rename gives both paths, the new
    one and the old one: each of them changed.

    The output is the NUL-separated porcelain v1 format (-z) with core.quotepath off: a path with a space, a quote or
    a non-ASCII letter ("Café.beancount") is the path as it is, never a quoted "Caf\\303\\251" string, and a rename
    is "XY NEW\\0OLD\\0" (no " -> " to split). The bytes are UTF-8 (git's path encoding), on every system."""
    return parse_porcelain_z(_path_text(_read(root, "-c", "core.quotepath=off", "status", "--porcelain=v1", "-z",
                                              "--untracked-files=all")))


def parse_porcelain_z(out: str) -> set[str]:
    """The paths of `git status --porcelain=v1 -z`: each record is "XY PATH\\0"; a rename or a copy (R or C in X or
    Y) has one more field, the old path ("XY NEW\\0OLD\\0")."""
    return {path for _, path in porcelain_records(out)}


def porcelain_records(out: str) -> list[tuple[str, str]]:
    """(XY, path) for each path of `git status --porcelain=v1 -z`. X is the state in the index (" ": not staged), Y the
    state in the work tree. The old path of a rename or a copy is a record of its own, with the same XY."""
    fields = out.split("\0")
    found: list[tuple[str, str]] = []
    i = 0
    while i < len(fields):
        record = fields[i]
        i += 1
        if len(record) < 4:  # The empty field after the last NUL.
            continue
        xy, path = record[:2], record[3:]
        found.append((xy, path))
        if "R" in xy or "C" in xy:
            if i < len(fields) and fields[i]:
                found.append((xy, fields[i]))
            i += 1
    return found


def modes(root: Path) -> dict[str, int]:
    """Path -> mode of each tracked file in the work tree, for undo. Empty on Windows, which has no such modes."""
    if os.name == "nt":
        return {}
    r = _git(root, "ls-files", "-z")
    found = {}
    for name in {n.decode("utf-8", "surrogateescape") for n in r.stdout.split(b"\0") if n}:
        with contextlib.suppress(OSError):
            st = os.lstat(root / name)
            if stat.S_ISREG(st.st_mode):
                found[name] = stat.S_IMODE(st.st_mode)
    return found


def undo(root: Path, touched: Iterable[str], allowed: Callable[[str], bool], keep: Callable[[str], bool],
         before: Mapping[str, int] | None = None) -> list[str]:
    """Remove what a run made, after a failed check or a failed commit. touched: the paths that changed in the run.
    Tracked files are put back (git checkout), also a file that the run removed. New files that the run may write
    (allowed) are deleted: with them the tree is in a state that no check passed. Files that `keep` names stay (the
    run log). Return the new files that are not allowed: they are not deleted, because the run does not know them.

    git checkout restores from the index: a file that the run staged is unstaged first (restore_index). It also makes
    each file again with the umask of the process, so a private ledger (0600) would be open to others: before (modes,
    from before the run) gives each file its mode back."""
    paths, unknown = [p for p in touched if not keep(p)], []
    back = tracked(paths, root)
    if back:  # Only tracked paths: one new (untracked) path would make git checkout restore nothing.
        r = _git(root, "checkout", "--", *literal(sorted(back)), quiet=False)  # It changes files, so its hook runs.
        if r.returncode != 0:  # For example another git program holds the index: the last commit has the bytes.
            there = set()
            for p in sorted(back):
                try:
                    there |= {p} if _from_head(root, p) else set()
                except GitFailed:  # Not known, so it is not deleted.
                    unknown.append(p)
            back = there
        for path in back & set(before or {}):
            with contextlib.suppress(OSError):
                if not (root / path).is_symlink():
                    os.chmod(root / path, (before or {})[path])
    left = []
    for path in sorted(p for p in paths if p not in back):
        if allowed(path) and path not in unknown:
            (root / path).unlink(missing_ok=True)
        else:
            left.append(path)
    return left


def _git(root: Path, *args: str, data: bytes | None = None, quiet: bool = True) -> subprocess.CompletedProcess:
    """A git command on raw bytes. quiet: with QUIET (a command that asks where the hooks are, or what is set, goes
    without)."""
    more = _ENV.get()
    return subprocess.run([platform.git_command(root), "-C", str(root), *(QUIET if quiet else ()), *args], input=data,
                          capture_output=True, check=False, env={**os.environ, **more} if more else None,
                          **platform.headless_kwargs())


def _has_git(root: Path) -> bool:
    """There is a git folder for this folder (also when the work tree of the command is another folder)."""
    return _git(root, "rev-parse", "--git-dir").returncode == 0


def _read(root: Path, *args: str, quiet: bool = True) -> bytes:
    """What a git command that only reads says. GitFailed when it fails; nothing for a folder that is in no repo."""
    r = _git(root, *args, quiet=quiet)
    if r.returncode != 0 and _has_git(root):
        raise GitFailed(f"git could not read this folder: {commit_problem(r.stderr.decode('utf-8', 'replace'))}")
    return r.stdout if r.returncode == 0 else b""


def _from_head(root: Path, path: str) -> bool:
    """Write the file as the last commit has it, with no lock of the index. False: the last commit does not have it."""
    records = tree_entries(root, head(root), [path])[path]
    if not records:
        return False
    mode = records[0].split(b" ", 1)[0]
    r = _git(root, "cat-file", *(["--filters"] if mode != b"120000" else ["blob"]), f"HEAD:{path}")
    if r.returncode != 0 or mode == b"160000":
        return True  # A submodule is a repo of its own.
    if mode == b"120000":
        (root / path).unlink(missing_ok=True)
        (root / path).symlink_to(os.fsdecode(r.stdout))
    else:
        _write(root / path, r.stdout, 0o755 if mode == b"100755" else None)
    return True


def _write(path: Path, content: bytes, mode: int | None = None) -> None:
    if path.is_symlink() or not path.is_file() or path.read_bytes() != content:
        replace_bytes(path, content)
    if mode is not None and path.stat().st_mode & 0o7777 != mode:
        os.chmod(path, mode)


def is_repo(root: Path) -> bool:
    """True when the folder is in the work tree of a git repo. OSError when git cannot be started (see problem)."""
    r = _git(root, "rev-parse", "--is-inside-work-tree")
    return r.returncode == 0 and r.stdout.strip() == b"true"


def head(root: Path) -> str:
    """The hash of the last commit, or "" (no commit, or no git repo)."""
    r = _git(root, "rev-parse", "-q", "--verify", "HEAD")
    if r.returncode not in (0, 1) and _has_git(root):  # 1: no commit yet.
        raise GitFailed(f"git could not read the last commit: {commit_problem(r.stderr.decode('utf-8', 'replace'))}")
    return r.stdout.decode("ascii", "replace").strip() if r.returncode == 0 else ""


def index_entries(root: Path, paths: Iterable[str] | None = None) -> dict[str, list[bytes]]:
    """What the index holds for each path: its `MODE SHA STAGE` records ([] when it holds none). None: for each path
    that it holds."""
    paths = sorted(paths) if paths is not None else None
    found: dict[str, list[bytes]] = {p: [] for p in paths or []}
    out = _read(root, "ls-files", "-s", "-z", "--", *literal(paths or [])) if paths != [] else b""
    for record in out.split(b"\0"):
        info, tab, name = record.partition(b"\t")
        if tab:
            found.setdefault(name.decode("utf-8", "surrogateescape"), []).append(info)
    return found


def tree_entries(root: Path, rev: str, paths: Iterable[str]) -> dict[str, list[bytes]]:
    """What a commit holds for each path, in the form of index_entries ([] when it has no such file). rev "": no commit
    at all."""
    paths = sorted(paths)
    found: dict[str, list[bytes]] = {p: [] for p in paths}
    out = _read(root, "ls-tree", "-z", rev, "--", *literal(paths)) if rev and paths else b""
    for record in out.split(b"\0"):
        info, tab, name = record.partition(b"\t")
        if tab:
            mode, _, sha = info.split(b" ")
            found[name.decode("utf-8", "surrogateescape")] = [b"%s %s 0" % (mode, sha)]
    return found


def content(path: Path) -> bytes | None:
    """The bytes of a file, or None when there is none."""
    try:
        return path.read_bytes() if path.is_file() else None
    except FileNotFoundError:  # Taken away at this moment.
        return None


# Who hears of each file that install is about to write, with its new bytes. The household server keeps a note of them
# (household_jobs.noted_save), so that the next start can take back a save that was stopped in the middle.
WRITING: ContextVar[Callable[[Path, bytes | None], None] | None] = ContextVar("bookbot_writing", default=None)


def install(path: Path, data: bytes | None, known: bytes | None, mode: int | None = None) -> bool:
    """Give a file these bytes (None: take it away) in one step, and only while it still has the bytes `known` (None:
    there is no file). False: somebody else saved it, and it is as they left it. OSError when it cannot be written.
    mode: its new mode (default: the one that it has).

    The file is looked at right before the replace, and again right after it: the new file and the old one change places
    (platform.NoLoss), so what was replaced is still there. When that is a text that an editor saved at the very same
    time, into the file or as a new file in its place, it goes back."""
    if content(path) != known or known is None and os.path.lexists(path):
        return False
    try:
        if data == known:
            if data is not None and mode is not None and path.stat().st_mode & 0o7777 != mode:
                os.chmod(path, mode)
            return True
        right = (mode if mode is not None else 0o644 if data is None or known is None else
                 path.stat().st_mode & 0o7777)
    except FileNotFoundError:  # Somebody took it away.
        return False
    note = WRITING.get()
    if note is not None:
        note(path, data)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.parent / f".{path.name}.{os.urandom(6).hex()}.tmp"
    moved = mine = kept = False
    try:
        if data is not None:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            with open(os.open(new, flags, 0o600), "wb") as f:
                f.write(data)
            os.chmod(new, right)
        try:
            if known is None:
                try:
                    os.link(new, path)  # Unlike a replace, this never takes the place of a file.
                except FileExistsError:
                    raise
                except OSError:  # A disk with no hard links.
                    platform.replace(platform.NoLoss(new, fresh=True), path)
                return True
            if content(path) != known:
                return False
            moved = True
            if data is None:
                platform.replace(path, new)
            else:
                platform.replace(platform.NoLoss(new), path)
        except FileExistsError:  # Somebody made a file there at this moment.
            moved = False
            return False
        except FileNotFoundError:  # Somebody took it away.
            moved = False
            return data is None and not os.path.lexists(path)
    finally:
        try:
            mine = not moved or _give_back(path, new, data, known)
        except OSError as e:
            kept = os.path.lexists(new) and content(new) not in (data, known)
            if kept:  # A text of somebody else that is in no other file.
                raise OSError(f"another program holds {path}, so a text that was saved there at the same time could "
                              f"not go back. It is in {new}: look at it") from e
            raise
        except BaseException:  # A stop (Ctrl-C): the same text stays, and the stop goes on.
            kept = os.path.lexists(new) and content(new) not in (data, known)
            raise
        finally:
            if not kept and os.path.lexists(new):
                platform.discard(new)
    return mine


def _give_back(path: Path, new: Path, data: bytes | None, known: bytes | None) -> bool:
    """`new` names what install replaced. When that is another text than `known`, it goes back to its place. True: it is
    not. A text that is saved at that place while this runs is newer: then that one stays. OSError: another program
    holds one of the files, and `new` still has the text."""
    if not os.path.lexists(new) or (there := content(new)) is not None and there in (data, known):
        return True
    if data is None:
        with contextlib.suppress(FileExistsError):
            platform.replace(platform.NoLoss(new, fresh=True), path)
        return False
    last: bytes | None = data
    for _ in range(100):
        theirs = content(new)
        try:
            platform.swap(new, path)
        except FileNotFoundError:
            with contextlib.suppress(FileExistsError):
                platform.replace(platform.NoLoss(new, fresh=True), path)
            return False
        except FileExistsError:
            return False
        if content(new) == last:
            break
        last = theirs
    return False


def unlike(root: Path, rev: str, paths: Iterable[str]) -> list[str]:
    """The files that are not as the commit has them, whatever git was told to leave out of its status: also a file
    that is there and not in the commit when .gitignore names it, and one that is marked as unchanged in the index."""
    paths = sorted(paths)
    if not paths:
        return []
    with tempfile.TemporaryDirectory(prefix="bookbot-look-", ignore_cleanup_errors=True) as folder:
        token = _ENV.set({"GIT_INDEX_FILE": str(Path(folder) / "index"), **_config(PLAIN_INDEX)})
        try:
            entries = tree_entries(root, rev, paths)
            known = {p for p, records in entries.items() if records}
            if not restore_index(root, {p: entries[p] for p in known}, 0):  # An index with these files only.
                raise GitFailed("git could not make a temporary list of files")
            _git(root, "update-index", "-q", "--refresh")  # Else each file counts as changed: the index knows no times.
            out = _read(root, "diff-files", "--name-only", "-z")
        finally:
            _ENV.reset(token)
    other = {p for p in _path_text(out).split("\0") if p}
    return [p for p in paths if p in other or p not in known and os.path.lexists(root / p)]


def restore_index(root: Path, entries: dict[str, list[bytes]], wait: float = LOCK_WAIT) -> bool:
    """Unstage: give the index back what index_entries read before `git add`. Only these paths change, and a path that
    a person had staged is staged again as it was. Wait a little for another git program. True when it is done."""
    if not entries:
        return True
    lines = []
    nothing = b"0" * (len(head(root)) or 40)  # A repo can name its objects with 64 digits (sha256).
    for path, records in sorted(entries.items()):
        name = path.encode("utf-8", "surrogateescape")
        lines.append(b"0 " + nothing + b"\t" + name + b"\0")  # Out first: then its old records, if any.
        lines += [info + b"\t" + name + b"\0" for info in records]
    end = time.monotonic() + wait
    while True:
        with contextlib.suppress(GitFailed):
            if index_entries(root, entries) == entries:
                return True
        if _git(root, "update-index", "-z", "--index-info", data=b"".join(lines)).returncode == 0:
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)


class Saved:
    """Copies of some files as they are now (the bytes, the mode, or that there is no file), to put them back later:
    git has no copy of a change that is not committed. The copies are in a private temporary folder, so a big file
    does not stay in memory. Use it in a `with`: the copies go at the end. A folder in the list is left alone.

    expected: the files that the work between the copy and the restore may write (None: all of them). When another
    file has other bytes at the restore, a person or a program may have saved it in that time: those bytes are kept in
    `newer` first, and newer_copies names the copy. When they cannot be kept, the file stays as it is."""

    def __init__(self, root: Path, paths: Iterable[str], expected: Callable[[str], bool] | None = None,
                 newer: Path | None = None) -> None:
        self.root = Path(root)
        self.expected, self.newer = expected, newer
        self.newer_copies: dict[str, Path] = {}  # path -> the copy of its newer bytes.
        self.paths = sorted(set(paths))
        self.copies: dict[str, tuple[str, str | Path, int]] = {}  # path -> (file, link or none, copy or target, mode)
        self.folder: Path | None = None

    def __enter__(self) -> "Saved":
        for n, name in enumerate(self.paths):
            path = self.root / name
            try:
                if path.is_symlink():
                    self.copies[name] = ("link", os.readlink(path), 0)
                elif path.is_file():
                    self.folder = self.folder or Path(tempfile.mkdtemp(prefix="bookbot-keep-"))
                    copy = self.folder / str(n)
                    shutil.copyfile(path, copy)
                    self.copies[name] = ("file", copy, path.stat().st_mode & 0o7777)
                elif not path.exists():
                    self.copies[name] = ("none", "", 0)
            except OSError:
                continue  # A file that cannot be read is not changed by a restore.
        return self

    def __exit__(self, *_: object) -> None:
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)

    def content(self, name: str) -> bytes | None:
        """The bytes of the copy. None: there was no file."""
        kind, kept, _ = self.copies.get(name, ("none", "", 0))
        return content(Path(kept)) if kind == "file" else None

    def take(self, name: str, rev: str, records: list[bytes]) -> None:
        """From now on the copy of this file is what the commit `rev` has (records: of tree_entries). When git cannot
        give its bytes there is no copy, and restore() names the file."""
        git_mode = records[0].split(b" ")[0] if records else b""
        if git_mode not in (b"", b"100644", b"100755"):  # A link or a submodule: it stays as it is.
            self.copies.pop(name, None)
            return
        if not records:
            self.copies[name] = ("none", "", 0)
            return
        kind, _, mode = self.copies.get(name, ("none", "", 0))
        mode = (mode if kind == "file" else 0o644) & 0o666
        mode |= (mode & 0o444) >> 2 if git_mode == b"100755" else 0
        self.folder = self.folder or Path(tempfile.mkdtemp(prefix="bookbot-keep-"))
        copy = self.folder / f"{self.paths.index(name)}.{rev}"
        r = _git(self.root, "cat-file", "--filters", f"{rev}:{name}")
        if r.returncode == 0:
            copy.write_bytes(r.stdout)
        self.copies[name] = ("file", copy, mode)

    def restore(self) -> list[str]:
        """Put each file back as it was. Return the paths that could not be put back."""
        failed = []
        for name, (kind, kept, mode) in self.copies.items():
            path = self.root / name
            try:
                if self._changed(path, kind, kept) and self.expected is not None and not self.expected(name):
                    self.keep_newer(name)
                if kind == "file":
                    _write(path, Path(kept).read_bytes(), mode)
                elif kind == "none":
                    path.unlink(missing_ok=True)
                elif not path.is_symlink() or os.readlink(path) != kept:
                    path.unlink(missing_ok=True)
                    path.symlink_to(kept)
            except OSError:
                failed.append(name)
        return failed

    @staticmethod
    def _changed(path: Path, kind: str, kept: str | Path) -> bool:
        """There is a file now, and it is not the one of the copy: a restore would lose its bytes."""
        if path.is_symlink():
            return kind != "link" or os.readlink(path) != kept
        return path.is_file() and (kind != "file" or not filecmp.cmp(path, kept, shallow=False))

    def keep_newer(self, name: str) -> None:
        """Copy the file as it is now into `newer`, readable by its owner only. Raise OSError when that fails."""
        path = self.root / name
        if self.newer is None or not (path.is_file() or path.is_symlink()):
            return
        copy = self.newer / name
        copy.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.is_symlink():
            copy.symlink_to(os.readlink(path))
        else:
            with open(os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out, path.open("rb") as now:
                shutil.copyfileobj(now, out)
        self.newer_copies[name] = copy


def put_back(root: Path, start: "Tip | None", saved: "Saved",
             ours: Mapping[str, bytes | None]) -> tuple[list[str], list[str]]:
    """Take a write back that did not become a commit. ours: the bytes that bookbot wrote in each file (a file that is
    not in it was not written yet, and it stays as it is).

    A file goes back to its copy in `saved`; when another commit changed it since `start` (None: no git), to what that
    commit has. A file with any other bytes is the work of somebody else: it stays, also when it is saved while this
    runs (install). (the files that are now as somebody else has them, the files that could not go back)."""
    left, failed = [], []
    now, old, new = "", {}, {}
    for _ in range(3 if start is not None else 0):
        try:
            now = head(root)
            if start is not None and now != start.sha:
                old, new = tree_entries(root, start.sha, saved.paths), tree_entries(root, now, saved.paths)
            break
        except GitFailed:  # Then a file goes back to its copy. What another commit has is in git.
            old, new = {}, {}
    for path in saved.paths:
        if path not in ours or path not in saved.copies:
            continue
        here, was = content(root / path), saved.content(path)
        if here not in (was, ours[path]):
            left.append(path)
            continue
        if old.get(path) != new.get(path):
            saved.take(path, now, new[path])
            if path not in saved.copies:
                continue
            if was != ours[path] == saved.content(path):  # That commit took the new text with it.
                left.append(path)
        kind, _, mode = saved.copies[path]
        text = saved.content(path)
        if kind == "link" or kind == "file" and text is None:
            failed += [path] if kind == "file" else []
            continue
        try:
            if not install(root / path, text, here, mode if kind == "file" else None) and path not in left:
                left.append(path)
        except OSError:
            failed.append(path)
    return left, failed


# One commit of bookbot, made aside and then published in one step.

OTHER_COMMIT = "another program made a commit in this folder at the same time; look at history.list, then try again"
OTHER_BRANCH = ("another program went to another branch in this folder at the same time; look at history.list, then "
                "try again")
UNFINISHED = ("a merge, a revert or a cherry-pick in this folder is not finished, and a commit would end it; finish it "
              "or stop it first")
INDEX_HELD = ("another program holds the list of staged files of git (the index), so bookbot could not write it; close "
              "other programs that use this folder, then try again")
# The hooks that git runs for a commit before it is made. post-commit runs when the commit is published.
COMMIT_HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg")
TOOL_FOLDERS = (".venv", "venv", "node_modules")  # The programs of hooks and checks. They are never in a commit.
# What a filter (git-lfs, git-crypt) or git itself looks for in the git folder, besides the parts that OwnCommit makes.
SHARED = ("info", "shallow", "lfs", "git-crypt", "annex", "modules")
PLAIN_INDEX = {"core.splitIndex": "false", "core.fsmonitor": "false"}  # An index file that needs nothing beside it.
# A hook may add a file to the commit, such as a list that it makes. Not one that decides what the books, bookbot or git
# load: no check saw it.
LOADED = (".beancount", ".bean", ".yaml", ".yml", ".json", ".toml", ".ini", ".cfg", ".py", ".tsx")


def hook_changed(paths: Iterable[str]) -> str:
    return f"a commit hook of this folder changed {', '.join(paths)} in the commit, and nothing checked that text"


@dataclass(frozen=True)
class Tip:
    """Where a write starts: the branch that HEAD names ("HEAD" when it names none) and its last commit ("": none)."""

    ref: str
    sha: str


def tip(root: Path) -> Tip:
    r = _git(root, "symbolic-ref", "-q", "HEAD")
    if r.returncode not in (0, 1) and _has_git(root):  # 1: HEAD names no branch.
        raise GitFailed(f"git could not read its branch: {commit_problem(r.stderr.decode('utf-8', 'replace'))}")
    return Tip(_path_text(r.stdout).strip() or "HEAD", head(root))


def unfinished(root: Path) -> bool:
    """A person is in the middle of a merge, a revert or a cherry-pick. The next commit, with any index, ends it."""
    codes = [_git(root, "rev-parse", "-q", "--verify", name).returncode
             for name in ("MERGE_HEAD", "REVERT_HEAD", "CHERRY_PICK_HEAD")]
    if not set(codes) <= {0, 1}:
        raise GitFailed("git could not say whether a merge or a revert in this folder is finished")
    return 0 in codes


def _config(values: Mapping[str, str]) -> dict[str, str]:
    """The environment that gives these settings to a git command, after the ones that the environment has."""
    n = os.environ.get("GIT_CONFIG_COUNT", "")
    first = int(n) if n.isdecimal() else 0
    env = {"GIT_CONFIG_COUNT": str(first + len(values))}
    for i, (key, value) in enumerate(values.items(), first):
        env |= {f"GIT_CONFIG_KEY_{i}": key, f"GIT_CONFIG_VALUE_{i}": value}
    return env


def _settings(root: Path) -> dict[str, str]:
    """Each setting of git here, from every file, as the last one of them has it."""
    out = _path_text(_read(root, "config", "--list", "-z", quiet=False))
    return {key: value if eq else "true" for key, eq, value in (x.partition("\n") for x in out.split("\0") if x)}


def _setting_text(key: str, value: str) -> str:
    """A setting as the text of a git config file."""
    def quoted(text: str) -> str:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t") + '"'

    section, _, rest = key.partition(".")
    middle, dot, name = rest.rpartition(".")
    return f"[{section}{f' {quoted(middle)}' if dot else ''}]\n\t{name} = {quoted(value)}\n"


def _link(source: Path, target: Path) -> None:
    """A link to a file or a folder. Where Windows lets nobody make one: a junction to the folder, a copy of the
    file."""
    try:
        target.symlink_to(source, target_is_directory=source.is_dir())
    except OSError:
        with contextlib.suppress(OSError, ImportError, AttributeError):
            if source.is_dir():
                getattr(__import__("_winapi"), "CreateJunction")(str(source), str(target))  # noqa: B009
            else:
                shutil.copyfile(source, target)


class _IndexLock:
    """The lock file of the index of the repo, by the rule of git itself: who makes <index>.lock owns the index. No git
    command can stage or commit until it is gone (drop). In that time put() gives the index its new content in one step,
    and back() takes that away again."""

    def __init__(self, index: Path) -> None:
        self.index, self.file, self.held, self.changed = index, Path(f"{index}.lock"), False, False
        name = f"{index}.{os.urandom(6).hex()}"
        self.next, self.old = Path(f"{name}.new"), Path(f"{name}.old")

    def take(self, wait: float) -> bool:
        end = time.monotonic() + wait
        while True:
            try:
                os.close(os.open(self.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
                self.held = True
                return True
            except OSError:
                if time.monotonic() >= end:
                    return False
            time.sleep(0.1)

    def fill(self, data: bytes) -> None:
        """The new content, for put(). The old one is kept with its time: git compares that with the times of the
        files."""
        self.next.write_bytes(data)
        if self.index.exists():
            shutil.copy2(self.index, self.old)
            with contextlib.suppress(OSError):
                os.chmod(self.next, self.index.stat().st_mode & 0o7777)

    def put(self) -> None:
        self.changed = True
        platform.replace(self.next, self.index)

    def back(self) -> bool:
        """The index is as it was before put(). False: another program keeps bookbot from it."""
        try:
            if not self.changed or content(self.index) == content(self.old):
                pass
            elif self.old.exists():
                platform.replace(self.old, self.index)
            else:
                self.index.unlink()
        except OSError:
            return False
        self.changed = False
        return True

    def drop(self) -> None:
        for path in (self.next, self.old, *([self.file] if self.held else [])):
            with contextlib.suppress(OSError):
                path.unlink()
        self.held = False


def _end(proc: subprocess.Popen) -> None:
    """Ask git, and the hook that it waits for, to end: git then takes its locks away. Kill it when it does not."""
    if proc.poll() is None:
        if sys.platform == "win32":
            platform.kill_windows_tree(proc)
        else:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)  # It has a group of its own.
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


@contextlib.contextmanager
def _no_stop() -> Iterator[None]:
    """Ctrl-C, SIGTERM and SIGHUP wait until this short block is over. Only the main thread can hold them."""
    came: list[tuple[int, object]] = []
    old: dict[int, object] = {}
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            number = getattr(signal, name, None)
            if number is not None and callable(signal.getsignal(number)):
                old[number] = signal.signal(number, lambda n, frame: came.append((n, frame)))
    try:
        yield
    finally:
        for number, handler in old.items():
            signal.signal(number, handler)  # type: ignore[arg-type]
    for number, frame in came:
        handler = old[number]
        if callable(handler):
            handler(number, frame)


class OwnCommit:
    """One commit of bookbot: the files of `start`, with exactly the checked bytes in the files that bookbot wrote.

    It is made aside: in a git folder of its own (only the objects are those of the repo), with an index and a work
    tree in a temporary folder. The hooks and the signing of the repo apply. A hook sees the repo and its branch, with
    the files of the commit in place of the work tree: what an editor saves is not in the commit, and what a hook
    writes is not in the folder of the books.

    Then it is looked at (_other_bytes) and published (_publish). While bookbot owns the index of the repo, one
    transaction of git moves the branch from the commit of `start` to the new one, and only when HEAD still names that
    branch and that commit. So a commit that cannot count is never on a branch, and no other commit is taken away. The
    index gets the files of the commit in the same step, while git holds the branch and just before it moves: when one
    of the two cannot be done, neither is. What is staged of other files stays staged.

    start: where the write began. Then the files must not be staged in another version than the one of `start`. None:
    now, and a staged version of the files gives way to the commit. trial: for a dry run, the repo gets no object. Use
    it in a `with`: the temporary folder goes."""

    def __init__(self, root: Path, paths: Iterable[str], start: Tip | None = None, trial: bool = False) -> None:
        self.root, self.paths, self.trial = Path(root), sorted(set(paths)), trial
        self.start = tip(self.root) if start is None else start
        self.staged = (index_entries(self.root, self.paths) if start is None else
                       tree_entries(self.root, start.sha, self.paths))
        self.records: dict[str, list[bytes]] = {}  # path -> what the commit must hold.
        self.sha = ""  # The commit, when it is on its branch.
        self.why = ""  # Why a commit that was made is not published.
        self.extra: list[str] = []  # Other files in the commit: a hook added them.
        self.behind: list[str] = []  # Those of them that the folder does not have as the commit has them.
        # Why the other files that a hook put in the commit (extra) may not stay in it, or "" (bookbot.edit.core).
        self.review: Callable[[OwnCommit, str], str] | None = None
        # A line of the message, and the start of a ref that says the same of the commit when a hook took the line away.
        self.line, self.ref = "", ""
        self.folder: Path | None = None
        self._where: dict[str, Path] = {}

    def __enter__(self) -> "OwnCommit":
        return self

    def __exit__(self, *_: object) -> None:
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)

    def place(self, name: str) -> Path:
        """A folder with this name in the temporary folder."""
        self.folder = self.folder or Path(tempfile.mkdtemp(prefix="bookbot-commit-")).resolve()
        (self.folder / name).mkdir(exist_ok=True)
        return self.folder / name

    @property
    def tree(self) -> Path:
        """A work tree in the temporary folder, for a git command that writes files or reads the checked bytes."""
        return self.place("tree")

    def where(self, name: str) -> Path:
        """A part of the git folder of the repo: "git" (the folder), "objects", "hooks", "config" or "index"."""
        if not self._where:
            names = ("objects", "hooks", "config", "index")
            out = _read(self.root, "rev-parse", "--absolute-git-dir", *(x for n in names for x in ("--git-path", n)),
                        quiet=False)
            self._where = dict(zip(("git", *names), (Path(os.path.abspath(self.root / x)) for x in
                                                    _path_text(out).splitlines()), strict=True))
        return self._where[name]

    @contextlib.contextmanager
    def _with(self, env: Mapping[str, str]) -> Iterator[None]:
        token = _ENV.set(env)
        try:
            yield
        finally:
            _ENV.reset(token)

    def _index_env(self, work_tree: Path | None, name: str) -> dict[str, str]:
        env = {"GIT_INDEX_FILE": str(self.place("tree").parent / name), **_config(PLAIN_INDEX)}
        if work_tree is not None:
            env["GIT_WORK_TREE"] = str(work_tree)
        if self.trial:
            env |= {"GIT_OBJECT_DIRECTORY": str(self.place("objects")),
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(self.where("objects"))}
        return env

    @contextlib.contextmanager
    def index(self, work_tree: Path | None = None, name: str = "index") -> Iterator[None]:
        """Each git command of this module in this block uses the temporary index, in the repo. work_tree: and this
        work tree, not the one of the repo."""
        self.where("git")
        with self._with(self._index_env(work_tree, name)):
            yield

    @contextlib.contextmanager
    def aside(self, work_tree: Path) -> Iterator[None]:
        """Each git command in this block uses the git folder of this commit too: it has the settings of the repo, and
        HEAD and its branch as they are at `start`. A commit or a revert there is not seen in the repo."""
        env = {**self._index_env(work_tree, "index"), "GIT_DIR": str(self._git_folder()),
               "GIT_OBJECT_DIRECTORY": str(self.where("objects"))}
        with self._with(env):
            yield

    @contextlib.contextmanager
    def committing(self) -> Iterator[None]:
        """In this block `git commit` (gitfiles.run) makes the commit aside and publishes it: see made()."""
        with self.aside(self.place("empty")):
            token = _LAND.set(self)
            try:
                yield
            finally:
                _LAND.reset(token)

    def _git_folder(self) -> Path:
        here = self.place("git")
        if (here / "config").exists():
            return here
        common = self.where("config").parent
        for name in ("refs", "objects"):
            (here / name).mkdir()
        for name in SHARED:
            if (common / name).exists():
                _link(common / name, here / name)
        ref, sha = (x.encode("utf-8", "surrogateescape") for x in (self.start.ref, self.start.sha))
        if ref == b"HEAD":
            (here / "HEAD").write_bytes(sha + b"\n")
        else:
            (here / "HEAD").write_bytes(b"ref: " + ref + b"\n")
            if sha:
                (here / "packed-refs").write_bytes(sha + b" " + ref + b"\n")
        r = _git(self.root, "hash-object", "-t", "tree", "--stdin", data=b"")
        digits = len(r.stdout.strip())
        if r.returncode != 0:
            raise GitFailed("git could not say how it names its objects")
        config = here / "config"
        text = "".join(_setting_text(k, v) for k, v in {
            "core.repositoryformatversion": "1" if digits == 64 else "0",
            **({"extensions.objectformat": "sha256"} if digits == 64 else {}), "core.bare": "false",
            "include.path": self.where("config").as_posix()}.items())
        config.write_text(text, encoding="utf-8", errors="surrogateescape", newline="\n")
        config.chmod(0o600)
        # A condition of a config file (includeIf) can depend on the git folder: what it gives the repo counts here too.
        want = _settings(self.root)
        with self._with({"GIT_DIR": str(here)}):
            have = _settings(self.root)
        more = {k: v for k, v in want.items() if have.get(k) != v and not k.startswith(
            ("include.", "includeif.", "extensions.", "core.repositoryformatversion", "core.bare", "core.worktree"))}
        more |= {**PLAIN_INDEX, "core.hooksPath": self.place("hooks").as_posix(), "gc.auto": "0",
                 "maintenance.auto": "false"}
        text += "".join(_setting_text(k, v) for k, v in more.items())
        config.write_text(text, encoding="utf-8", errors="surrogateescape", newline="\n")
        return here

    def _hook(self, name: str) -> Path | None:
        path = self.where("hooks") / name
        return path if path.is_file() and (os.name == "nt" or os.access(path, os.X_OK)) else None

    def _hooks(self) -> str:
        """Prepare the hooks of the commit: each one runs in the repo as always, with the index and the work tree of
        this commit. Why that cannot be done, or ""."""
        found = {name: path for name in COMMIT_HOOKS if (path := self._hook(name)) is not None}
        if not found:
            return ""
        tree, why = self.checkout("work")
        if not (tree / ".git").exists():
            _link(self.where("git"), tree / ".git")
        self._tools(tree)
        env = {name: os.environ.get(name) for name in ("GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE")}
        if not (tree / ".git" / "HEAD").exists() or "core.worktree" in _settings(self.root):
            env |= {"GIT_DIR": self.where("git").as_posix(), "GIT_WORK_TREE": tree.as_posix()}
        # Else git finds the repo from the folder, as in every hook: a git command for another folder works too.
        lines = [f"unset {name}" if value is None else f"export {name}={shlex.quote(value)}"
                 for name, value in env.items()]
        for name, path in found.items():
            wrapper = self.place("hooks") / name
            wrapper.write_text("\n".join(("#!/bin/sh", f"cd {shlex.quote(tree.as_posix())} || exit 1", *lines,
                                          f"exec {shlex.quote(path.as_posix())} \"$@\"", "")),
                               encoding="utf-8", errors="surrogateescape", newline="\n")
            wrapper.chmod(0o755)
        return why

    def checkout(self, name: str, rev: str | None = None) -> tuple[Path, str]:
        """(a folder with all files as this commit is to have them, or as the commit `rev` has them ("": none); why it
        is not complete, or "")."""
        tree, index = self.place(name), "index" if rev is None else f"{name}-index"
        r = None
        with self.index(tree, index):
            if rev is not None:
                r = _git(self.root, "read-tree", rev or "--empty")
            if r is None or r.returncode == 0:
                r = _git(self.root, "checkout-index", "-a", "-f", "-u")
        return tree, commit_problem(r.stderr.decode("utf-8", "replace")) if r.returncode != 0 else ""

    def _tools(self, tree: Path) -> None:
        """A hook or a command check runs in this folder: it has the TOOL_FOLDERS of the repo."""
        for tools in TOOL_FOLDERS:
            if (self.root / tools).is_dir() and not (tree / tools).exists():
                (tree / tools).mkdir()  # Not a link: .gitignore may name it as a folder.
                for item in (self.root / tools).iterdir():
                    _link(item, tree / tools / item.name)

    def apart(self, name: str) -> Path:
        """The folder of checkout(name), with a git repo of its own for the commands that check the books. It has the
        commits, the branches, the settings and the staged files that a hook of this commit sees. Whatever a command
        stages, commits, sets or writes in its .git stays there: the repo gets nothing of it."""
        tree = self.place(name)
        here, common = tree / ".git", self.where("config").parent
        if here.exists():
            return tree
        self._tools(tree)
        for folder in ("refs", "objects/info"):
            (here / folder).mkdir(parents=True)
        for part in ("info", "git-crypt"):
            if (common / part).is_dir():
                shutil.copytree(common / part, here / part)
        if (common / "shallow").is_file():
            shutil.copyfile(common / "shallow", here / "shallow")
        (here / "objects/info/alternates").write_text(f"{self.where('objects').as_posix()}\n", encoding="utf-8",
                                                      errors="surrogateescape", newline="\n")
        ref, sha = (x.encode("utf-8", "surrogateescape") for x in (self.start.ref, self.start.sha))
        (here / "HEAD").write_bytes(sha + b"\n" if ref == b"HEAD" else b"ref: " + ref + b"\n")
        refs = [line for line in _read(self.root, "for-each-ref", "--format=%(objectname) %(refname)").splitlines()
                if line.partition(b" ")[2] != ref]
        refs += [sha + b" " + ref] if sha and ref != b"HEAD" else []
        (here / "packed-refs").write_bytes(b"".join(line + b"\n" for line in refs))
        config = here / "config"
        shutil.copyfile(self._git_folder() / "config", config)
        with config.open("a", encoding="utf-8", errors="surrogateescape", newline="\n") as f:
            f.write(_setting_text("core.hooksPath", (here / "hooks").as_posix())  # Not the ones of the commit.
                    + _setting_text("core.worktree", tree.as_posix()))
        index = tree.parent / (f"{name}-index" if (tree.parent / f"{name}-index").exists() else "index")
        shutil.copy2(index, here / "index")
        return tree

    def beside(self, name: str) -> Path:
        """A copy of the folder of the books as it is now, with a git repo of its own as in apart(): also what is not
        committed, what git ignores (as links) and the empty folders. A command that passes in the folder passes here,
        and the repo gets nothing of what it does."""
        tree, root = self.place(name), self.root.resolve()
        if (tree / ".git").exists():
            return tree
        self.apart(name)
        out = _read(root, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z")
        ignored = {p.rstrip("/") for p in _path_text(out).split("\0") if p}

        def fill(folder: str) -> None:
            for item in os.scandir(root / folder):
                rel = f"{folder}{item.name}"
                source, target = root / rel, tree / rel
                if os.path.lexists(target):  # .git, and the TOOL_FOLDERS.
                    continue
                if item.is_symlink():
                    real = source.resolve()
                    with contextlib.suppress(OSError):
                        if real.is_relative_to(root) and not os.path.isabs(os.readlink(source)):
                            target.symlink_to(os.readlink(source), target_is_directory=real.is_dir())
                            continue
                    _link(real, target)
                elif rel in ignored or item.is_dir() and (source / ".git").exists():  # Or a repo of its own.
                    _link(source, target)
                elif item.is_dir():
                    target.mkdir()
                    with contextlib.suppress(PermissionError):  # A folder that nobody can read.
                        fill(f"{rel}/")
                elif item.is_file():
                    try:
                        shutil.copy2(source, target)
                    except (PermissionError, FileNotFoundError):  # One that nobody can read, or that went away.
                        target.unlink(missing_ok=True)

        fill("")
        return tree

    def left_out(self) -> list[str]:
        """The other files of the folder that are not as the commit has them, but for the ones that git ignores."""
        # A small letter or an S: git was told not to look at that file.
        marked = [x[2:] for x in _path_text(_read(self.root, "ls-files", "-v", "-z")).split("\0")
                  if x and (x[0].islower() or x[0] == "S")]
        return sorted((changed(self.root) | set(unlike(self.root, self.start.sha, marked))) - set(self.paths))

    def moved(self) -> str:
        """Why the repo is not at `start` any more, or ""."""
        now = tip(self.root)
        return "" if now == self.start else OTHER_COMMIT if now.ref == self.start.ref else OTHER_BRANCH

    def fill(self, records: Mapping[str, list[bytes]]) -> str:
        """The temporary index gets the files of `start`, with these records in it. Why it cannot, or ""."""
        with self.index():
            r = _git(self.root, "read-tree", self.start.sha or "--empty")
            if r.returncode != 0:
                return commit_problem(r.stderr.decode("utf-8", "replace"))
            return "" if restore_index(self.root, dict(records), 0) else GIT_BUSY

    def _not_free(self) -> str:
        """Why the commit may not go on the branch now, or ""."""
        why = self.moved() or (UNFINISHED if unfinished(self.root) else "")
        if why:
            return why
        now = index_entries(self.root, self.paths)  # The very version of the commit is no other one.
        other = [p for p in self.paths if now[p] != self.staged[p] and now[p] != self.records.get(p)]
        return (f"another program staged a version of {', '.join(other)} at the same time. That version stays staged. "
                "Look at it, then try again") if other else ""

    def prepare(self, records: Mapping[str, list[bytes]]) -> str:
        """The commit is to hold these records (of index_entries). Why it may not be made now, or ""."""
        self.records = dict(records)
        return self._not_free() or self.fill(records) or self._hooks()

    def stage(self, ours: Mapping[str, bytes | None]) -> tuple[dict[str, list[bytes]], str]:
        """(the records of these bytes, why git does not take them). None: no such file. git reads them from the
        temporary work tree, so they get the same line ends and filters as with `git add` in the repo."""
        why = self.fill({p: [] for p, data in ours.items() if data is None})
        there = {p: data for p, data in ours.items() if data is not None}
        if why:
            return {}, why
        old = tree_entries(self.root, self.start.sha, there)
        for path, data in there.items():
            copy, real = self.tree / path, self.root / path
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(data)
            runs = old[path][0].startswith(b"100755") if old[path] else os.name != "nt" and os.access(real, os.X_OK)
            copy.chmod(0o755 if runs else 0o644)
        with self.index(self.tree):
            r = _git(self.root, "add", "-f", "--", *literal(there)) if there else None
            records = index_entries(self.root, ours)
        failed = r is not None and r.returncode != 0
        return records, commit_problem(r.stderr.decode("utf-8", "replace")) if r is not None and failed else ""

    def prepare_bytes(self, ours: Mapping[str, bytes | None]) -> str:
        """prepare for the bytes of each file (stage)."""
        records, why = self.stage(ours)
        return why or self.prepare(records)

    def made(self) -> str:
        """The commit, when it is on its branch: the index of the repo then knows it too. Else "", and `why` says why a
        commit that git made is not there. Also after a timeout or a stop: a commit is published or it is not."""
        return self.sha

    def land(self, timeout: float) -> None:
        """git made the commit aside: look at it, and publish it when it holds what was checked."""
        with self._with({}):
            token = _LAND.set(None)
            try:
                if self.sha or self.why:
                    return
                with self.aside(self.place("empty")):
                    if not head(self.root):
                        return
                    out = _read(self.root, "rev-list", "--parents", "-n", "1", "HEAD")
                    message = _read(self.root, "log", "-1", "--format=%B", "HEAD").decode("utf-8", "replace")
                sha, *parents = out.decode("ascii", "replace").split() or [""]
                if not sha or sha == self.start.sha:
                    return
                self.why = (self._other_bytes(sha) if parents == [self.start.sha][:bool(self.start.sha)] else
                            "a commit hook of this folder made another commit") or self._publish(sha, message)
                if self.sha:
                    self._bring()
                    self._after(timeout)
            except (GitFailed, OSError) as e:  # Before the commit was on its branch: then it does not go there.
                self.why = self.why or (str(e) if isinstance(e, GitFailed) else
                                        f"bookbot could not write a file ({e.strerror or type(e).__name__})")
            finally:
                _LAND.reset(token)

    def _other_bytes(self, sha: str) -> str:
        """Why a commit does not hold what was checked, or ""."""
        out = _read(self.root, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "--no-renames", "--root", sha)
        self.extra = sorted({p for p in _path_text(out).split("\0") if p} - set(self.records))
        held = tree_entries(self.root, sha, self.records)
        other = [p for p in sorted(self.records) if held[p] != self.records[p]]
        other += [p for p in self.extra if p.lower().endswith(LOADED) or any(
            part.startswith(".") or part in TOOL_FOLDERS for part in p.split("/"))]
        if other:
            return hook_changed(other)
        return self.review(self, sha) if self.extra and self.review is not None else ""

    def _publish(self, sha: str, message: str) -> str:
        """Put the commit on the branch and its files in the index of the repo, both or none. Why not, or ""."""
        lock = _IndexLock(Path(os.path.realpath(self.where("index"))))
        with _no_stop():
            try:
                if not lock.take(LOCK_WAIT):
                    return GIT_BUSY
                why = self._not_free()
                if why:
                    return why
                new = self.place("tree").parent / "live-index"
                if lock.index.exists():
                    shutil.copy2(lock.index, new)  # With its time: git compares it with the times of the files in it.
                staged, was = index_entries(self.root, self.extra), tree_entries(self.root, self.start.sha, self.extra)
                self.behind = [p for p in self.extra if staged[p] != was[p]]  # A version of a person stays staged.
                paths = [*self.records, *(p for p in self.extra if p not in self.behind)]
                with self._with({"GIT_INDEX_FILE": str(new), **_config(PLAIN_INDEX)}):
                    if not restore_index(self.root, tree_entries(self.root, sha, paths), 0):
                        return GIT_BUSY
                lock.fill(new.read_bytes())
                why = stopped = "a stop"
                try:
                    why = self._advance(sha, message, lock)
                finally:
                    if not why or why is stopped and self._on(sha):
                        self.sha = sha
                    elif not lock.back():
                        why = (f"{why}. git could not take the files out of its list of staged files either: run `git "
                               f"reset -- {' '.join(self.paths[:5])}`")
                return why
            finally:
                lock.drop()

    def _on(self, sha: str) -> bool:
        """The commit is on the branch of `start`. When git cannot say, it is asked again."""
        for _ in range(5):
            code = _git(self.root, "merge-base", "--is-ancestor", sha, self.start.ref).returncode
            if code in (0, 1):
                return code == 0
            if _git(self.root, "rev-parse", "-q", "--verify", self.start.ref).returncode == 1:
                break  # A branch with no commit.
        return False

    def _advance(self, sha: str, message: str, lock: _IndexLock) -> str:
        """Move the branch from the commit of `start` to this one, in one transaction of git. git holds the branch and
        HEAD from "prepare" on, so what HEAD names then is still so at "commit". Between the two the index gets the new
        files: when it cannot, the branch does not move. Why not, or ""."""
        lines = message.splitlines() or [""]
        ref = self.start.ref.encode("utf-8", "surrogateescape")
        old = self.start.sha or "0" * len(sha)
        steps = ([b"option no-deref"] if ref == b"HEAD" else []) + [b"update %s %s %s" % (
            ref, sha.encode("ascii"), old.encode("ascii"))]
        if self.line and self.line not in lines:
            steps.append(f"update {self.ref}{sha} {sha}".encode("ascii"))
        errors = self.place("tree").parent / "errors"  # Not a pipe: a program that a hook starts could keep it open.
        with errors.open("wb") as err:
            proc = subprocess.Popen([platform.git_command(self.root), "-C", str(self.root), "update-ref", "-m",
                                     f"commit: {lines[0][:200]}", "--stdin"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=err, env={**os.environ, "LANGUAGE": "en"},
                                    **platform.headless_kwargs(group=True))
        assert proc.stdin is not None and proc.stdout is not None
        started, late = time.time(), threading.Event()

        def end() -> None:  # A hook of the repo (reference-transaction) can wait for ever.
            late.set()
            _end(proc)

        watch = threading.Timer(REF_WAIT, end)
        watch.start()
        why = ""
        try:
            def said(word: bytes) -> bool:
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(word + b"\n")
                proc.stdin.flush()
                return proc.stdout.readline().strip() == word + b": ok"

            with contextlib.suppress(OSError):  # git ended: it says why in its messages.
                if said(b"start"):
                    proc.stdin.write(b"".join(step + b"\n" for step in steps))
                    if said(b"prepare"):
                        now = _git(self.root, "symbolic-ref", "-q", "HEAD").stdout.strip() or b"HEAD"
                        why = OTHER_BRANCH if now != ref else ""
                        if not why:
                            try:
                                lock.put()
                            except OSError:
                                why = INDEX_HELD
                        if why:
                            said(b"abort")
                        elif said(b"commit"):
                            return ""
        finally:
            with contextlib.suppress(OSError):
                proc.stdin.close()
            proc.wait()
            watch.cancel()
            platform.drop_pipes(proc)
            if late.is_set() and (os.name == "nt" or proc.returncode == -9):
                self._free_refs(sha, started)
        error = errors.read_text(encoding="utf-8", errors="replace")
        if self._on(sha):  # Done, and git could not say so.
            return ""
        if "unknown command" in error:
            return "this git is too old: bookbot needs git 2.27 or later to save a change"
        if late.is_set():
            return (f"git did not end in {REF_WAIT:g} s (a hook of this folder, reference-transaction, may wait for "
                    "something)")
        return why or self.moved() or commit_problem(error)

    def _free_refs(self, sha: str, started: float) -> None:
        """git was killed with no goodbye while a hook ran, so its locks of the branch and of HEAD are still there. The
        lock of a ref has the hash of this commit in it: no other program has that one. HEAD is locked after its branch,
        and with nothing in it, so that lock counts only beside the one of the branch, and when it is as new."""
        names = [n for n in (self.start.ref, f"{self.ref}{sha}" if self.ref else "") if n and n != "HEAD"]
        asked = [x for n in (*names, "HEAD") for x in ("--git-path", f"{n}.lock")]
        out = _path_text(_git(self.root, "rev-parse", *asked).stdout).splitlines()
        *refs, last = (Path(os.path.abspath(self.root / x)) for x in out or ["HEAD.lock"])
        mine = [path for path in refs if content(path) == f"{sha}\n".encode("ascii")]
        with contextlib.suppress(OSError):
            held = content(last)
            if held == f"{sha}\n".encode("ascii") or held == b"" and mine and last.stat().st_mtime >= started - 1:
                mine.append(last)
        for path in mine:
            with contextlib.suppress(OSError):
                path.unlink()

    def _bring(self) -> None:
        """The files that a hook added to the commit: the folder gets them too, when nobody changed them there."""
        try:
            old, new = (tree_entries(self.root, rev, self.extra) for rev in (self.start.sha, self.sha))
        except GitFailed:
            self.behind = list(self.extra)
            return
        for path in self.extra:
            texts: list[bytes | None] = []
            plain = True
            for rev, records in ((self.start.sha, old[path]), (self.sha, new[path])):
                plain = plain and (not records or records[0][:6] in (b"100644", b"100755"))
                r = _git(self.root, "cat-file", "--filters", f"{rev}:{path}") if records and plain else None
                plain = plain and (r is None or r.returncode == 0)
                texts.append(r.stdout if r is not None else None)
            done = False
            with contextlib.suppress(OSError):
                mode = 0o755 if new[path] and new[path][0].startswith(b"100755") else None
                done = plain and install(self.root / path, texts[1], texts[0], mode)
            if not done and path not in self.behind:
                self.behind.append(path)

    def _after(self, timeout: float) -> None:
        """The post-commit hook, in the repo, now that the commit is there. It cannot refuse anything."""
        hook = self._hook("post-commit")
        if hook is not None:  # An alias: git then starts it with its own shell, on each system.
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                run(["git", "-C", str(self.root), "-c", f"alias.bookbot-post-commit=!{shlex.quote(hook.as_posix())}",
                     "bookbot-post-commit"], timeout, self.root)

    def notes(self) -> list[str]:
        """What a person should know about the commit that was made."""
        short = self.sha[:7]
        return [*([f"the commit {short} holds other changes than bookbot wrote ({', '.join(self.extra[:5])}: a commit "
                   "hook of this folder made them): look at the commit"] if self.extra else []),
                *([f"{', '.join(self.behind[:5])} in this folder is not as the commit {short} has it: a commit hook "
                   "changed it in the commit, and another version is saved or staged here"] if self.behind else [])]


# Running a git command that may wait long.


@contextlib.contextmanager
def english() -> Iterator[None]:
    """The git commands started in this block give English messages: commit_problem knows those. LANGUAGE changes the
    messages only, not the encoding, so a hook runs as it always does. For the runner, whose shell takes no
    environment; it has a process of its own."""
    before = os.environ.get("LANGUAGE")
    os.environ["LANGUAGE"] = "en"
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("LANGUAGE", None)
        else:
            os.environ["LANGUAGE"] = before


def run(cmd: list[str], timeout: float, root: Path, data: str | None = None) -> subprocess.CompletedProcess:
    """Run a git command (cmd[0] is "git") with a timeout. subprocess.run kills git at the timeout, and a killed git
    leaves its index.lock, which stops every later git command. So ask git to end first (it then takes its locks away).
    Windows has no such signal: there git and its hooks are killed, and the locks of this git are removed here.
    Raise subprocess.TimeoutExpired, when git is gone. data: a text for its standard input, with its line ends as they
    are (a long commit message: a system limits the size of an argument). In OwnCommit.committing, a commit that git
    made is published before this returns."""
    started = time.time()
    proc = subprocess.Popen([platform.git_command(root), *cmd[1:]], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=None if data is None else subprocess.PIPE, text=True, encoding="utf-8",
                            errors="replace", env={**os.environ, **(_ENV.get() or {}), "LANGUAGE": "en"},
                            **platform.headless_kwargs())  # English: see english().
    if isinstance(proc.stdin, io.TextIOWrapper):
        proc.stdin.reconfigure(newline="\n")
    try:
        out, err = proc.communicate(data, timeout=timeout)
    except BaseException:
        platform.kill_windows_tree(proc)  # The hooks too: one that goes on could change files that were put back.
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        platform.drop_pipes(proc)  # A hook that still runs may hold them: do not wait for it.
        # Killed with no goodbye: the lock that it made is nobody's. (Not with an index of its own: OwnCommit.)
        if not _ENV.get() and (os.name == "nt" or proc.returncode == -9):
            folder = Path(root) / ".git"  # A commit of some paths has a second lock, next-index-<pid>.lock.
            for lock in (folder / "index.lock", *folder.glob("next-index-*.lock")):
                with contextlib.suppress(OSError):
                    if lock.stat().st_mtime >= started:
                        lock.unlink()
        raise
    own = _LAND.get()
    if own is not None and proc.returncode == 0:
        own.land(timeout)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


# Why a commit failed, in plain words.

PROBLEM_MAX = 300
NO_SIGNING = ("the signing was cancelled or could not run; nothing is wrong with the books; try again, and answer the "
              "question of the signing program")
NO_IDENTITY = ('git does not know who you are; run these two commands once, with your own name and email, then try '
               'again: git config --global user.name "Your Name" and git config --global user.email "you@example.com"')
GIT_BUSY = "another git program is busy in this folder; try again in a moment"
HOOK_REFUSED = "a check of this folder refused the save"
NO_REASON = "git did not save the change and gave no reason (a check of this folder may have refused it)"

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_IDENTITY = re.compile(r"tell me who you are|unable to auto-detect email address|empty ident name|auto-detection is "
                       r"disabled|identity unknown", re.I)
_BUSY = re.compile(r"another git process seems to be running|unable to create '.*\.lock': File exists", re.I)
_SIGNING = re.compile(r"failed to sign the data|^gpg: |gpg: signing failed|cannot run gpg|user\.signingkey|"
                      r"gpg\.ssh\.|load public key|no private key found|agent refused operation|incorrect passphrase|"
                      r"signing operation failed|ssh-keygen", re.I | re.M)
_STORAGE = re.compile(r"insufficient permission|unable to (?:write|create)|no space left|disk quota", re.I)
# The messages of git itself. Any other text of a failed commit is the output of a hook: git adds nothing to it.
_GIT_SAYS = re.compile(r"^(?:fatal: |error: (?:pathspec|insufficient permission|unable to|cannot |could not |"
                       r"committing is not possible|your local changes|open\())|nothing (?:added )?to commit|"
                       r"no changes added to commit|not a git repository", re.I | re.M)
_NOISE = re.compile(r"^(?:hint:|\(no gpg output\)|on branch |- (?:hook id|exit code|duration):)", re.I)


def commit_problem(stderr: str) -> str:
    """Why git refused a commit (or an add, or a revert), from its output: one plain sentence, never empty. The status
    lines of gpg ([GNUPG:]) never come out, and a line of git or of a hook goes through redact."""
    lines = [" ".join(_ANSI.sub("", line).split()) for line in str(stderr or "").splitlines()]
    lines = [line for line in lines if not line.startswith("[GNUPG:]")]
    text = "\n".join(lines)
    if _IDENTITY.search(text):
        return NO_IDENTITY
    if _BUSY.search(text):
        return GIT_BUSY
    unsigned = "failed to write commit object" in text and not _STORAGE.search(text)
    if unsigned or _SIGNING.search(text) and "fatal: " in text:
        return NO_SIGNING
    useful = [line for line in lines if not _NOISE.match(line) and any(c.isalnum() for c in line)]
    if not useful:
        return NO_REASON
    last = redact("".join(c if c.isprintable() else " " for c in useful[-1]))
    if _GIT_SAYS.search(text):
        said = [line for line in useful if re.match(r"(?:fatal|error): ", line)]
        last = redact("".join(c if c.isprintable() else " " for c in said[-1])) if said else last
        return _cut(re.sub(r"^(?:fatal|error): ", "git says: ", last))
    return _cut(f"{HOOK_REFUSED}: {last}")


def _cut(text: str) -> str:
    return text if len(text) <= PROBLEM_MAX else text[:PROBLEM_MAX - 1].rstrip() + "…"
