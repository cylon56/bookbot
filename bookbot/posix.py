"""POSIX file locks, imported when a lock is taken and not when a module is imported.

`fcntl` exists on Linux and macOS only. A module that imports it at the top cannot be imported on Windows, and then
each command fails, also the ones that only read. So a module gets fcntl from here, at the time of the lock. bookbot
supports Linux and macOS. On Windows the read commands work; a lock (ledger lock, run lock, token store) does not.
"""


class NoPosixLocks(OSError):
    """This system has no POSIX file locks (fcntl)."""


def fcntl(purpose: str = "a lock"):
    """The fcntl module. Raise NoPosixLocks, with a plain message, where it does not exist."""
    try:
        import fcntl as module
    except ImportError:
        raise NoPosixLocks(f"{purpose} needs POSIX file locks (fcntl), so it runs on Linux or macOS only. On Windows, "
                           "run bookbot in WSL.") from None
    return module


def wsl(environ=None, proc_version: str = "/proc/version") -> bool:
    """True inside WSL (Windows Subsystem for Linux): WSL sets WSL_DISTRO_NAME, and its kernel names Microsoft in
    /proc/version. Then the Windows apps (Claude Desktop) run on the Windows side, with their own paths."""
    import os

    environ = os.environ if environ is None else environ
    if environ.get("WSL_DISTRO_NAME") or environ.get("WSL_INTEROP"):
        return True
    try:
        with open(proc_version, encoding="utf-8", errors="replace") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False
