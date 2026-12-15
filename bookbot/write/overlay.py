"""A temporary view of a repo with some files changed: a dry run checks what it would write here.

overlay(root, changes) makes a temporary folder with the folders of the repo and, for each file, a link to the real
file. Each changed file is a real file in the temporary folder, with its new text. So the book loads there as it
would after the write, and the real files are never opened for writing. The folder is removed at the end, also
after an error.

Left out: `.git`, the folders of tools (`.venv`, `node_modules`, caches), the folders that the caller names (the
state folder of the pipeline) and Beancount's pickle caches (a cache of the real book would give its old entries).
A link to a folder of the repo is made a real folder before a changed file goes in it. Where a link cannot be made,
the file is copied.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

SKIP_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
                       ".ruff_cache"})
CACHE_SUFFIX = ".picklecache"


def _link(src: Path, dst: Path) -> None:
    try:
        os.symlink(src, dst, target_is_directory=src.is_dir())
    except OSError:  # No links here (Windows with no Developer Mode): a copy.
        _copy(src, dst)


def _copy(src: Path, dst: Path, seen: frozenset[str] = frozenset()) -> None:
    """A copy of src (a file, or a folder that a link of the repo names) at dst, with no link in it: a link in the
    copy could not be made either. A link inside is copied as what it points to; a broken link is left out, and so is
    a link back to a folder on the way (a loop). The folders of tools and the pickle caches are left out, as in
    _mirror."""
    real = os.path.realpath(src)
    if not os.path.exists(real):  # A broken link: a load would find nothing there either.
        return
    if not os.path.isdir(real):
        shutil.copy2(real, dst)
        return
    if real in seen:
        return
    os.makedirs(dst, exist_ok=True)
    for entry in os.scandir(real):
        if entry.name.endswith(CACHE_SUFFIX) or (entry.name in SKIP_DIRS and entry.is_dir()):
            continue
        _copy(Path(entry.path), Path(dst) / entry.name, seen | {real})


def _mirror(src: Path, dst: Path, skip: frozenset[str], top: Path) -> None:
    """Make dst a real folder with a link for each file and each linked folder of src."""
    dst.mkdir(exist_ok=True)
    for entry in os.scandir(src):
        path = Path(entry.path)
        if (entry.is_dir(follow_symlinks=False) and (entry.name in SKIP_DIRS
                                                     or path.relative_to(top).as_posix() in skip)):
            continue
        if entry.name.endswith(CACHE_SUFFIX):
            continue
        if entry.is_dir(follow_symlinks=False):
            _mirror(path, dst / entry.name, skip, top)
        else:
            _link(path, dst / entry.name)


def _real_folder(tmp: Path, rel: Path) -> Path:
    """The folder of tmp at rel, with no link on the way: a linked folder becomes a real folder of links."""
    here = tmp
    for part in rel.parts:
        here = here / part
        if here.is_symlink():
            target = Path(os.path.realpath(here))
            here.unlink()
            _mirror(target, here, frozenset(), target)
        else:
            here.mkdir(exist_ok=True)
    return here


@contextmanager
def overlay(root: Path | str, changes: dict[Path, str], skip: Iterable[str] = ()) -> Iterator[Path]:
    """A temporary copy of the repo at root (links to its files) with the changes: path -> new text. A path must be
    in the repo. skip: folders from the root to leave out. Yields the temporary root; removes it at the end."""
    given = Path(os.path.abspath(root))
    root = Path(root).resolve()
    tmp = Path(tempfile.mkdtemp(prefix="bookbot-check-"))
    try:
        _mirror(root, tmp, frozenset(Path(s).as_posix().strip("/") for s in skip if s), root)
        for path, text in changes.items():
            try:
                rel = Path(os.path.abspath(path)).relative_to(given)
            except ValueError:
                rel = Path(path).resolve().relative_to(root)  # A path outside the repo: ValueError.
            folder = _real_folder(tmp, rel.parent)
            target = folder / rel.name
            if target.is_symlink() or target.exists():
                target.unlink()  # The link only: the real file stays as it is.
            target.write_text(text, encoding="utf-8", newline="\n")
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
