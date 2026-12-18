"""The files that a run changed, and how to put them back; and why git refused a commit, in plain words
(commit_problem). All paths are relative to the repo root."""

import contextlib
import filecmp
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path

from bookbot import platform
from bookbot.generated import replace_bytes
from bookbot.security import redact

LOCK_WAIT = 2.0  # Seconds to wait for another git program that holds the index.


def literal(paths: Iterable[str]) -> list[str]:
    """The paths as git arguments with no pattern in them: "a[1].txt" is one file. Not `git --literal-pathspecs`: git
    gives that to its hooks in their environment, and a hook with a pattern ("*.py") then silently checks nothing."""
    return [f":(literal){p}" for p in paths]


def tracked(paths: Iterable[str], root: Path) -> set[str]:
    """The paths that git tracks (also when the file was removed from the work tree)."""
    paths = sorted(paths)
    if not paths:
        return set()
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *literal(paths)],
                       capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", check=False)
    return {p for p in r.stdout.split("\0") if p}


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
    r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(root), "status", "--porcelain=v1", "-z",
                        "--untracked-files=all"], capture_output=True, text=True, encoding="utf-8",
                       errors="surrogateescape", check=False)
    return parse_porcelain_z(r.stdout)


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
    paths = [p for p in touched if not keep(p)]
    back = tracked(paths, root)
    if back:  # Only tracked paths: one new (untracked) path would make git checkout restore nothing.
        r = _git(root, "checkout", "--", *literal(sorted(back)))
        if r.returncode != 0:  # For example another git program holds the index: the last commit has the bytes.
            back = {p for p in back if _from_head(root, p)}
        for path in back & set(before or {}):
            with contextlib.suppress(OSError):
                if not (root / path).is_symlink():
                    os.chmod(root / path, (before or {})[path])
    left = []
    for path in sorted(p for p in paths if p not in back):
        if allowed(path):
            (root / path).unlink(missing_ok=True)
        else:
            left.append(path)
    return left


def _git(root: Path, *args: str, data: bytes | None = None) -> subprocess.CompletedProcess:
    """A git command on raw bytes."""
    return subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True, check=False)


def _from_head(root: Path, path: str) -> bool:
    """Write the file as the last commit has it, with no lock of the index. False: the last commit does not have it."""
    entry = _git(root, "ls-tree", "-z", "HEAD", "--", *literal([path]))
    if entry.returncode != 0 or not entry.stdout:
        return False
    mode = entry.stdout.split(b" ", 1)[0]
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
    """True when the folder is in the work tree of a git repo."""
    r = _git(root, "rev-parse", "--is-inside-work-tree")
    return r.returncode == 0 and r.stdout.strip() == b"true"


def head(root: Path) -> str:
    """The hash of the last commit, or "" (no commit, or no git repo)."""
    r = _git(root, "rev-parse", "-q", "--verify", "HEAD")
    return r.stdout.decode("ascii", "replace").strip() if r.returncode == 0 else ""


def index_entries(root: Path, paths: Iterable[str] | None = None) -> dict[str, list[bytes]]:
    """What the index holds for each path: its `MODE SHA STAGE` records ([] when it holds none). None: for each path
    that it holds."""
    paths = sorted(paths) if paths is not None else None
    found: dict[str, list[bytes]] = {p: [] for p in paths or []}
    r = _git(root, "ls-files", "-s", "-z", "--", *literal(paths or [])) if paths != [] else None
    for record in r.stdout.split(b"\0") if r else ():
        info, tab, name = record.partition(b"\t")
        if tab:
            found.setdefault(name.decode("utf-8", "surrogateescape"), []).append(info)
    return found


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

    def restore_modes(self) -> None:
        """Give each file that is still there its read and write modes back, and leave its bytes and its executable
        mode alone (git sets that one)."""
        if os.name == "nt":
            return
        for name, (kind, _, mode) in self.copies.items():
            path = self.root / name
            with contextlib.suppress(OSError):
                if kind == "file" and path.is_file() and not path.is_symlink():
                    os.chmod(path, (path.stat().st_mode & 0o111) | (mode & 0o666))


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


def run(cmd: list[str], timeout: float, root: Path) -> subprocess.CompletedProcess:
    """Run a git command with a timeout. subprocess.run kills git at the timeout, and a killed git leaves its
    index.lock, which stops every later git command. So ask git to end first (it then takes its locks away).
    Windows has no such signal: there git and its hooks are killed, and the locks of this git are removed here.
    Raise subprocess.TimeoutExpired, when git is gone."""
    started = time.time()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            errors="replace", env={**os.environ, "LANGUAGE": "en"})  # English: see english().
    try:
        out, err = proc.communicate(timeout=timeout)
    except BaseException:
        platform.kill_windows_tree(proc)  # The hooks too: one that goes on could change files that were put back.
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        platform.drop_pipes(proc)  # A hook that still runs may hold them: do not wait for it.
        if os.name == "nt" or proc.returncode == -9:  # Killed with no goodbye: the lock that it made is nobody's.
            folder = Path(root) / ".git"  # A commit of some paths has a second lock, next-index-<pid>.lock.
            for lock in (folder / "index.lock", *folder.glob("next-index-*.lock")):
                with contextlib.suppress(OSError):
                    if lock.stat().st_mtime >= started:
                        lock.unlink()
        raise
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
