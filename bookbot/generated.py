"""Write generated files."""

import contextlib
import os
import tempfile
from pathlib import Path

from bookbot import platform


def replace_file(path, text: str) -> None:
    """Write text to path through a temp file with a random name in the same folder, then replace the file in one
    step. A reader never sees half a file. A symlink at the path is replaced, not followed. A failed write leaves
    the old file and no temp file."""
    replace_bytes(path, text.encode("utf-8"))


def replace_bytes(path, content: bytes) -> None:
    """replace_file for bytes, written as they are (a restore puts back the exact old bytes, CRLF too)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        os.chmod(tmp, path.stat().st_mode & 0o7777 if path.exists() else 0o644)
        platform.replace(tmp, path)  # On Windows: tried again while another program has the file open.
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def ignored_folder(folder) -> Path:
    """Make a folder of run state (the lock folder, .ingest/) with a .gitignore of `*` in it, so it stays out of git
    in every copy of the repo. Return it."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder / ".gitignore"
    if not ignore.exists():
        write_generated(ignore, "*\n")
    return folder


def write_generated(path, text: str, *, dry_run: bool = False) -> bool:
    """Write text to path through a temp file in the same folder, then replace the file.

    Return True when the content changed (or the file is new). Write nothing when it is the same or dry_run is set.
    """
    path = Path(path)
    try:
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return False
    except (OSError, UnicodeDecodeError):
        pass  # A file that cannot be read as text is not this text: write it.
    if dry_run:
        return True
    replace_file(path, text)
    return True
