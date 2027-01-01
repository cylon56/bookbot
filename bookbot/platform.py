"""File locks, process groups, file replaces and the place of git on Linux, macOS and Windows.

Each lock of bookbot (the ledger lock, the run lock, the token store) goes through acquire_lock and release_lock:

- Linux and macOS: fcntl.flock(fd, LOCK_EX | LOCK_NB), and LOCK_UN. A flock belongs to an open file, so two opens
  of the same file, also in one process, keep each other out.
- Windows: msvcrt.locking on one byte at LOCK_OFFSET (2**30), far after the text of the file. A Windows lock is
  mandatory (a read of a locked byte fails), so the lock byte is not one that the holder text at offset 0 uses:
  `holder()` still reads who holds the lock. A lock beyond the end of the file is allowed on Windows.
- Neither (a Python with no fcntl and no msvcrt): NoFileLocks, a NoPosixLocks, so code that catches that still works.

The modules are imported at the time of the lock, not when this module is imported: a test can take one away.

A process group: on Linux and macOS a new session (start_new_session) and os.killpg. On Windows a new process group
(CREATE_NEW_PROCESS_GROUP), CTRL_BREAK_EVENT to ask it to stop, then `taskkill /T /F` for the whole tree.

Git: each git call goes through git_command, the one lookup. It never looks in the current folder or in the books. On
Windows a new Git is not on the PATH of a program that was started before the install, so the two folders of its
installer count too (WINDOWS_GIT).
"""

from __future__ import annotations

import contextlib
import errno
import functools
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from bookbot import posix

LOCK_OFFSET = 2**30  # Windows: the byte that is locked. Far after any text that a lock file holds.
POLL_SECONDS = 0.05  # A blocking lock on Windows tries again after this many seconds.
# A replace on Windows fails with PermissionError while another program has the file open (Windows Defender, the
# search indexer, Fava, an editor). The waits before each new try, in seconds.
REPLACE_DELAYS = (0.025, 0.05, 0.1, 0.15, 0.2, 0.25)
CREATE_NEW_PROCESS_GROUP = 0x00000200  # subprocess.CREATE_NEW_PROCESS_GROUP, also where subprocess has none.
CREATE_NO_WINDOW = 0x08000000  # subprocess.CREATE_NO_WINDOW: a console of its own that is never shown.
CTRL_BREAK_EVENT = 1  # signal.CTRL_BREAK_EVENT.


class NoFileLocks(posix.NoPosixLocks):
    """This Python has no file locks: no fcntl (Linux, macOS) and no msvcrt (Windows)."""


class LockHeld(BlockingIOError):
    """Another process, or another open file, holds the lock."""


def _module(name: str):
    try:
        return __import__(name)
    except ImportError:
        return None


def backend() -> str | None:
    """The lock of this system: "fcntl", "msvcrt", or None."""
    if _module("fcntl") is not None:
        return "fcntl"
    if _module("msvcrt") is not None:
        return "msvcrt"
    return None


def require_locks(purpose: str = "a lock") -> str:
    """The backend. Raise NoFileLocks, with a plain message, when there is none."""
    found = backend()
    if found is None:
        raise NoFileLocks(f"{purpose} needs file locks: POSIX fcntl (Linux, macOS) or msvcrt (Windows), and this "
                          "Python has neither. Run bookbot with the Python of Linux, macOS, Windows or WSL.")
    return found


def _fd(f) -> int:
    return f if isinstance(f, int) else f.fileno()


def _windows_lock(msvcrt, fd: int, mode: int) -> None:
    """msvcrt.locking on the byte at LOCK_OFFSET. The position of the file is put back after."""
    here = os.lseek(fd, 0, os.SEEK_CUR)
    os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
    try:
        msvcrt.locking(fd, mode, 1)
    finally:
        os.lseek(fd, here, os.SEEK_SET)


def _busy(e: OSError) -> bool:
    """A Windows lock error that means "held by another": EACCES (LK_NBLCK) or EDEADLOCK (LK_LOCK)."""
    return e.errno in (errno.EACCES, getattr(errno, "EDEADLOCK", errno.EDEADLK), errno.EDEADLK)


def acquire_lock(f, purpose: str = "a lock", *, blocking: bool = False) -> None:
    """Take an exclusive lock on the open file f (a file object or a file descriptor). Not blocking: raise LockHeld
    when another holds it. Blocking: wait until it is free. NoFileLocks when this system has no file locks."""
    fd = _fd(f)
    fcntl = _module("fcntl")
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            raise LockHeld(f"{purpose} is held by another process") from None
        return
    msvcrt = _module("msvcrt")
    if msvcrt is None:
        require_locks(purpose)
    while True:
        try:
            _windows_lock(msvcrt, fd, msvcrt.LK_NBLCK)
            return
        except OSError as e:
            if not _busy(e):
                raise
            if not blocking:
                raise LockHeld(f"{purpose} is held by another process") from None
        time.sleep(POLL_SECONDS)


def release_lock(f) -> None:
    """Let the lock of acquire_lock go. A lock that is not held is no error. Closing the file lets it go too; on
    Windows the system may take a while for that, so call this first."""
    fd = _fd(f)
    fcntl = _module("fcntl")
    if fcntl is not None:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        return
    msvcrt = _module("msvcrt")
    if msvcrt is not None:
        with contextlib.suppress(OSError):
            _windows_lock(msvcrt, fd, msvcrt.LK_UNLCK)


def probe_lock(path: Path | str) -> bool | None:
    """Whether another holds the lock on the file at path: True or False, or None when it cannot be known (no file,
    no file locks). The probe takes the lock without waiting and lets it go at once; it does not create the file.
    A lock of this process on another open of the file counts as held."""
    if backend() is None:
        return None
    flags = os.O_RDWR if sys.platform == "win32" else os.O_RDONLY
    try:
        fd = os.open(path, flags)
    except PermissionError:
        if flags == os.O_RDONLY:
            return None
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return None
    except OSError:
        return None
    try:
        try:
            acquire_lock(fd, "the probe")
        except LockHeld:
            return True
        except OSError:
            return None
        release_lock(fd)
        return False
    finally:
        os.close(fd)


# Replace a file


@dataclass(frozen=True)
class NoLoss:
    """In place of a path, the first argument of replace(): a file of somebody else is never lost.

    The new file and the target change places, so the name of the new file then names what the target was at that very
    moment, also when an editor put another file there just before. The caller looks at it, and can swap() them back.
    fresh: no file may be at the target. When there is one, it stays, and replace() raises FileExistsError."""

    path: Path
    fresh: bool = False

    def __fspath__(self) -> str:
        return str(self.path)


def replace(tmp: Path | str | NoLoss, target: Path | str, *, system: str | None = None,
            delays: tuple[float, ...] = REPLACE_DELAYS, sleep: Callable[[float], None] = time.sleep) -> None:
    """os.replace(tmp, target). On Windows a PermissionError (another program has the target open for a moment) is
    tried again after each wait of `delays`; after the last one it raises a PermissionError that names the file.
    On Linux and macOS a PermissionError is a real one, and it is raised at once. A NoLoss: see there."""
    windows = (system or sys.platform) == "win32"
    waits = delays if windows else ()
    try:
        if not isinstance(tmp, NoLoss):
            _patient(os.replace, tmp, target, waits, sleep)
        elif tmp.fresh:
            _patient(_creator(system), tmp.path, Path(target), waits, sleep)
        elif system is None and delays is REPLACE_DELAYS and sleep is time.sleep:
            _swap(tmp.path, Path(target))
        else:
            _swap(tmp.path, Path(target), system=system, delays=delays, sleep=sleep)
    except PermissionError as e:
        if not windows:
            raise
        raise PermissionError(e.errno, f"cannot replace {target}: another program has it open (Fava, an "
                              "editor, a virus scanner or the search indexer). Close it and try again",
                              str(target)) from e


def _patient(step: Callable[..., None], old: Path | str, new: Path | str, waits: tuple[float, ...],
             sleep: Callable[[float], None]) -> None:
    """One step (a rename) on two names, tried again after each of the waits while another program has a file open."""
    for wait in waits:
        try:
            return step(old, new)
        except PermissionError:
            sleep(wait)
    step(old, new)


def swap(one: Path, two: Path, *, system: str | None = None) -> None:
    """The two files change places. A Windows program that has one of them open for a moment is waited for."""
    if system is None:
        _swap(one, two)
    else:
        _swap(one, two, system=system)


def create(new: Path, target: Path, *, system: str | None = None) -> None:
    """Rename a file to a name that no file has. FileExistsError when one has it: it stays, and so does `new`."""
    if (system or sys.platform) == "win32":
        os.rename(new, target)  # Never takes the place of a file there.
        return
    if _rename(new, target, 1, 4, system):  # RENAME_NOREPLACE, RENAME_EXCL.
        return
    try:
        os.link(new, target, follow_symlinks=False)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError):  # A disk with no hard links.
        _copy(new, target)
    os.unlink(new)


def _creator(system: str | None) -> Callable[..., None]:
    return create if system is None else functools.partial(create, system=system)


def _copy(old: Path, new: Path) -> None:
    """A copy, in a file that this makes. FileExistsError when there is one: it stays."""
    with open(old, "rb") as f, open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                                            0o600), "wb") as copy:
        try:
            shutil.copyfileobj(f, copy)
            os.chmod(copy.fileno() if os.chmod in os.supports_fd else new, os.fstat(f.fileno()).st_mode & 0o7777)
        except BaseException:  # Half a file (a full disk).
            copy.close()  # Windows takes no open file away.
            os.unlink(new)
            raise


def discard(path: Path, *, system: str | None = None) -> None:
    """Take a temporary file away. When another program holds it for longer than the waits, it stays."""
    waits = REPLACE_DELAYS if (system or sys.platform) == "win32" else ()
    with contextlib.suppress(OSError):
        _patient(lambda old, _: os.unlink(old), path, path, waits, time.sleep)


def _swap(one: Path, two: Path, *, system: str | None = None, delays: tuple[float, ...] = REPLACE_DELAYS,
          sleep: Callable[[float], None] = time.sleep) -> None:
    """In one step where the system has a call for it. Else `two` is moved aside first: for that moment its name is
    free, and a file that somebody makes there then stays (FileExistsError, and `one` is what `two` was).

    Each of those steps is tried again on its own (_patient), never the whole: after the first one, `two` is not there
    any more. From then on either all steps are done or `two` goes back to its name (_settle)."""
    if _rename(one, two, 2, 2, system):  # RENAME_EXCHANGE, RENAME_SWAP.
        return
    waits = delays if (system or sys.platform) == "win32" else ()
    aside = one.with_name(f"{one.name}.{os.urandom(4).hex()}")
    _patient(os.rename, two, aside, waits, sleep)
    try:
        _patient(_creator(system), one, two, waits, sleep)
    except BaseException as e:
        taken = e if isinstance(e, FileExistsError) else None
        if taken is None:
            try:
                _settle(_creator(system), aside, two, delays, sleep)
            except FileExistsError as newer:  # Somebody made a file there in this time.
                taken = newer
        if taken is None:
            raise
        # A program that holds one of the two for long: the text stays in `aside`.
        with contextlib.suppress(OSError):
            _patient(os.replace, aside, one, delays, sleep)
        if not isinstance(e, Exception):  # A stop.
            raise
        raise taken from None
    _settle(os.rename, aside, one, delays, sleep)


def _settle(step: Callable[..., None], aside: Path, name: Path, delays: tuple[float, ...],
            sleep: Callable[[float], None]) -> None:
    """Give the file that _swap moved aside a name again. That must not stop in the middle, so it waits on each system,
    a stop (Ctrl-C) comes after it, and a file that cannot be renamed is copied. FileExistsError: the name is taken."""
    stop: BaseException | None = None

    def wait(seconds: float) -> None:
        nonlocal stop
        try:
            sleep(seconds)
        except BaseException as e:
            stop = stop or e

    try:
        _patient(step, aside, name, delays, wait)
    except FileExistsError:
        raise
    except OSError as e:
        try:
            _copy(aside, name)
        except FileExistsError:
            raise
        except OSError:
            raise OSError(f"another program holds {aside}, and it has the text of a file that bookbot was about to "
                          f"replace. Close that program, then rename it to {name}") from e
        with contextlib.suppress(OSError):
            os.unlink(aside)
    if stop is not None:
        raise stop


def _rename(old: Path, new: Path, linux: int, mac: int, system: str | None = None) -> bool:
    """A rename with a flag of the system. False: this system, or this disk, does not have it."""
    if (system or sys.platform) == "win32":
        return False
    a, b = os.fsencode(old), os.fsencode(new)
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        here, text, flag = ctypes.c_int(-100), ctypes.c_char_p, ctypes.c_uint  # AT_FDCWD.
        if (system or sys.platform) == "darwin":
            failed = libc.renamex_np(text(a), text(b), flag(mac))
        else:
            failed = libc.renameat2(here, text(a), here, text(b), flag(linux))
    except (ImportError, OSError, AttributeError, TypeError):
        return False
    if not failed:
        return True
    code = ctypes.get_errno()
    if code in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM):
        return False
    raise OSError(code, os.strerror(code), str(new))


# Process groups


def group_kwargs(system: str | None = None) -> dict:
    """The Popen arguments that start a process in a group of its own, so that stop_tree can end it and its
    children. A signal of the terminal (Ctrl-C) does not reach the group."""
    if (system or sys.platform) == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP)}
    return {"start_new_session": True}


def detached_kwargs(system: str | None = None) -> dict:
    """The Popen arguments of a background process that outlives its parent: a new session, or on Windows a new
    process group with a hidden console of its own (no black window flashes up; CTRL_BREAK_EVENT can reach it)."""
    if (system or sys.platform) == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP)
                | getattr(subprocess, "CREATE_NO_WINDOW", CREATE_NO_WINDOW)}
    return {"start_new_session": True}


def has_console(system: str | None = None) -> bool:
    """Windows: this process has a console, shown or hidden, that a child can share. False in a program with no console
    (pythonw, a server that an app started): there each console program opens a black window of its own. Elsewhere
    True."""
    if (system or sys.platform) != "win32":
        return True
    try:
        import ctypes

        kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009  Only Windows has it.
        return bool(kernel32.GetConsoleProcessList((ctypes.c_uint32 * 1)(), 1))
    except (ImportError, AttributeError, OSError):
        return False


def headless_kwargs(system: str | None = None, *, group: bool = False, console: bool | None = None) -> dict:
    """The arguments of subprocess.run or Popen for a program that nobody looks at (git, a step of a run). On Windows,
    in a process with no console, CREATE_NO_WINDOW: no black window flashes up. A process that has a console shares it
    with the child: no window opens, git can still ask for a passphrase in the terminal, and CTRL_BREAK_EVENT reaches
    the child. group: also in a group of its own (group_kwargs). console: has_console(), for a test."""
    kwargs = group_kwargs(system) if group else {}
    if (system or sys.platform) == "win32" and not (has_console(system) if console is None else console):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW",
                                                                           CREATE_NO_WINDOW)
    return kwargs


# Git

WINGET_GIT = "winget install --id Git.Git -e --source winget"
# Where the installer of Git for Windows puts git.exe: for all users, and for one user.
WINDOWS_GIT = (("ProgramFiles", ("Git", "cmd")), ("LOCALAPPDATA", ("Programs", "Git", "cmd")))


class GitNotFound(FileNotFoundError):
    """git is not installed, or bookbot cannot find it. The message has the one step that fixes it."""


def git_missing(system: str | None = None) -> str:
    """What to tell a person when git cannot be started, with the one step to fix it."""
    system = system or sys.platform
    fix = (f"In PowerShell: {WINGET_GIT}. Then open a new PowerShell window" if system == "win32" else
           "In a terminal: xcode-select --install" if system == "darwin" else
           "Install the package `git` of your system")
    return f"Git is not installed, or bookbot cannot find it. {fix}"


def _real(path: Path) -> Path:
    """The path with its links followed, or as it is when that cannot be done."""
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path


def _plain_path(path: Path) -> str:
    """A path in the one form that two names of a folder share."""
    return os.path.normcase(str(_real(path))).rstrip("\\/").casefold()


def _up(path: Path) -> list[Path]:
    """The folder and each folder above it, as written and as resolved (a link)."""
    folders = [path, *path.parents]
    with contextlib.suppress(OSError, RuntimeError):
        real = path.resolve()
        folders += [p for p in (real, *real.parents) if p not in folders]
    return folders


def _books_above(path: Path) -> list[Path]:
    """The books folders (a books.yaml is in it) that the path is, or is in."""
    found = []
    for folder in _up(path):
        with contextlib.suppress(OSError):
            if (folder / "books.yaml").is_file():
                found.append(folder)
    return found


def find_program(name: str, *avoid: Path | str, system: str | None = None,
                 environ: Mapping[str, str] | None = None, extra: Sequence[Path] = ()) -> str | None:
    """The full path of `name`, or None: in the folders of the PATH, and then in `extra`.

    The current folder and the books are never looked in: a program that came with a folder of files would then run.
    (An empty or relative part of the PATH is the current folder, and Windows and shutil.which look there first.) So a
    folder of the PATH counts only when its path is absolute, neither it nor the folder of the program that a link in it
    leads to is the current folder, and neither it nor that program is in one of `avoid`, in the books that hold one of
    `avoid`, or in any other books folder (a books.yaml is in it)."""
    environ = os.environ if environ is None else environ
    windows = (system or sys.platform) == "win32"
    if windows:
        env = {k.upper(): v for k, v in environ.items()}  # Windows does not tell Path from PATH.
        folders = [Path(p.strip().strip('"')) for p in env.get("PATH", "").split(";") if p.strip().strip('"')]
    else:
        folders = [Path(p) for p in environ.get("PATH", os.defpath).split(os.pathsep) if p]
    folders += list(extra)
    here = _plain_path(Path("."))
    never = [_plain_path(p) for a in avoid for p in (Path(a), *_books_above(Path(os.path.abspath(a))))]

    def refused(path: Path) -> bool:
        place = _plain_path(path)
        return any(place == x or place.startswith((x + "/", x + "\\")) for x in never) or bool(_books_above(path))

    def in_here(program: Path) -> bool:
        """The program, or a link on the way to it, is in the current folder."""
        for _ in range(40):  # More links than a system follows.
            if _plain_path(program.parent) == here:
                return True
            if not program.is_symlink():
                break
            program = program.parent / os.readlink(program)
        return _plain_path(_real(program).parent) == here

    target = f"{name}.exe" if windows else name
    for folder in folders:
        if not folder.is_absolute() or _plain_path(folder) == here:
            continue
        with contextlib.suppress(OSError):
            # Not shutil.which: on Windows it looks in the current folder too.
            program = folder / target
            found = str(program) if program.is_file() and (windows or os.access(program, os.X_OK)) else None
            if found and not refused(folder) and not refused(Path(found)) and not in_here(Path(found)):
                return found
    return None


def find_git(*avoid: Path | str, system: str | None = None, environ: Mapping[str, str] | None = None) -> str | None:
    """The full path of git, or None: in the folders of the PATH, and on Windows then in WINDOWS_GIT."""
    environ = os.environ if environ is None else environ
    extra: list[Path] = []
    if (system or sys.platform) == "win32":
        env = {k.upper(): v for k, v in environ.items()}  # Windows does not tell Path from PATH.
        extra = [Path(env[name.upper()], *parts) for name, parts in WINDOWS_GIT if env.get(name.upper())]
    return find_program("git", *avoid, system=system, environ=environ, extra=extra)


def git_command(*avoid: Path | str, system: str | None = None, environ: Mapping[str, str] | None = None) -> str:
    """The program of a git command: its full path, so that no system looks for it again in other folders. Raise
    GitNotFound when there is none."""
    found = find_git(*avoid, system=system, environ=environ)
    if found is None:
        raise GitNotFound(git_missing(system))
    return found


def git_not_started(e: OSError) -> str:
    """What to tell a person when a git command did not start: Git is not there (git_missing), or it is there and the
    system refused the start (a command that is too long, no memory, no right to run it)."""
    if isinstance(e, FileNotFoundError) and getattr(e, "winerror", None) != 206:  # 206: the command is too long.
        return git_missing()
    return f"Git is installed, and this computer could not start it ({e.strerror or type(e).__name__})"


def taskkill_command(pid: int, environ=None) -> list[str]:
    """taskkill of the tree of pid, by its full path in the system folder (not a taskkill.exe of the PATH)."""
    environ = os.environ if environ is None else environ
    system_root = environ.get("SystemRoot") or environ.get("SYSTEMROOT") or r"C:\Windows"
    return [str(Path(system_root) / "System32" / "taskkill.exe"), "/T", "/F", "/PID", str(int(pid))]


def kill_windows_tree(proc, *, system: str | None = None, run: Callable[..., object] = subprocess.run) -> None:
    """Windows: kill proc and its children at once. The git.exe of the PATH can be a small starter of the real git: a
    kill of the starter alone leaves a git that still makes its commit. Elsewhere: nothing."""
    if (system or sys.platform) == "win32":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            run(taskkill_command(proc.pid), capture_output=True, check=False, timeout=30)


def drop_pipes(proc, system: str | None = None) -> None:
    """Let the pipes of a stopped process go, and never wait for a child of it that still holds them (a git
    hook). On Windows communicate() reads each pipe in a thread, and close() would wait for that read, so until the
    child ends: there the thread closes its pipe itself, at the end of the read."""
    if (system or sys.platform) == "win32":
        return
    for pipe in (proc.stdout, proc.stderr, getattr(proc, "stdin", None)):
        if pipe is not None:
            with contextlib.suppress(BrokenPipeError):  # A text that the process did not read any more.
                pipe.close()


def stop_windows_tree(proc, wait: float, *, run: Callable[..., object] = subprocess.run,
                      environ=None) -> None:
    """Stop proc and its children on Windows: CTRL_BREAK_EVENT to its group (a process with a console of its own, a
    Python, stops on it), up to `wait` seconds, then `taskkill /T /F` for the tree that is left. A process that has
    ended already is no error."""
    if proc.poll() is not None:
        return
    with contextlib.suppress(OSError, ValueError):  # No console to send it to: go to taskkill.
        proc.send_signal(getattr(__import__("signal"), "CTRL_BREAK_EVENT", CTRL_BREAK_EVENT))
    end = time.monotonic() + wait
    while time.monotonic() < end and proc.poll() is None:
        time.sleep(0.05)
    if proc.poll() is None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            run(taskkill_command(proc.pid, environ), capture_output=True, check=False, timeout=30)
    if proc.poll() is None:
        with contextlib.suppress(OSError):
            proc.kill()
