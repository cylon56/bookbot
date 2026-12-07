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
