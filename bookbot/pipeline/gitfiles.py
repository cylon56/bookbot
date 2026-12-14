"""The files that a run changed, and how to put them back. All paths are relative to the repo root."""

import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path


def tracked(paths: Iterable[str], root: Path) -> set[str]:
    """The paths that git tracks (also when the file was removed from the work tree)."""
    paths = sorted(paths)
    if not paths:
        return set()
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *paths], capture_output=True, text=True,
                       encoding="utf-8", errors="surrogateescape", check=False)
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
    fields = out.split("\0")
    paths: set[str] = set()
    i = 0
    while i < len(fields):
        record = fields[i]
        i += 1
        if len(record) < 4:  # The empty field after the last NUL.
            continue
        xy, path = record[:2], record[3:]
        paths.add(path)
        if "R" in xy or "C" in xy:
            if i < len(fields) and fields[i]:
                paths.add(fields[i])
            i += 1
    return paths


def undo(root: Path, touched: Iterable[str], allowed: Callable[[str], bool], keep: Callable[[str], bool]) -> list[str]:
    """Remove what a run made, after a failed check. touched: the paths that changed in the run.
    Tracked files are put back (git checkout), also a file that the run removed. New files that the run may write
    (allowed) are deleted: with them the tree is in a state that no check passed. Files that `keep` names stay (the
    run log). Return the new files that are not allowed: they are not deleted, because the run does not know them."""
    paths = [p for p in touched if not keep(p)]
    back = tracked(paths, root)
    if back:  # Only tracked paths: one new (untracked) path would make git checkout restore nothing.
        subprocess.run(["git", "-C", str(root), "checkout", "--", *sorted(back)], capture_output=True, check=False)
    left = []
    for path in sorted(p for p in paths if p not in back):
        if allowed(path):
            (root / path).unlink(missing_ok=True)
        else:
            left.append(path)
    return left
