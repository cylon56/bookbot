"""Read and store the secret of a step. A step names its secret by a reference, never by the value:

  keychain:NAME   The keychain of the system. macOS: the login keychain (`security`), service NAME.
                  Linux: the Secret Service (`secret-tool`), attributes service=bookbot, name=NAME.
  env:NAME        The environment variable NAME. For a cloud or CI run. bookbot cannot store it.

NAME is 1 to 100 letters, digits, `.`, `_` or `-`. It goes into the command line of `security -i` on stdin, so a quote,
a space or a new line is refused.

The value goes to the connector process only. It is never in argv, in output or in a file of the repo.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping

SERVICE = "bookbot"  # The account (macOS) or the service attribute (Linux) of each stored secret.
Run = Callable[..., subprocess.CompletedProcess]
NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")


class SecretError(Exception):
    """A secret cannot be read or stored. The message never holds the value."""


def _split(ref: str) -> tuple[str, str]:
    kind, _, name = ref.partition(":")
    if kind not in ("keychain", "env") or not name:
        raise SecretError(f"{ref!r} is not a secret reference (keychain:NAME or env:NAME)")
    if not NAME.fullmatch(name):
        raise SecretError(f"the name of {kind}:{name[:40]!r} has a character that is not a letter, a digit, '.', '_' "
                          "or '-'")
    return kind, name


def resolve(ref: str, *, env: Mapping[str, str] | None = None, run: Run = subprocess.run,
            platform: str = sys.platform) -> str:
    """The value of a secret reference."""
    kind, name = _split(ref)
    if kind == "env":
        value = (os.environ if env is None else env).get(name, "").strip()
        if not value:
            raise SecretError(f"the env variable {name} is not set")
        return value
    if platform == "darwin":
        cmd = ["security", "find-generic-password", "-s", name, "-a", SERVICE, "-w"]
    else:
        cmd = ["secret-tool", "lookup", "service", SERVICE, "name", name]
    try:
        out = run(cmd, capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SecretError(f"cannot read the keychain ({cmd[0]}): {type(e).__name__}") from None
    value = (out.stdout or "").strip()
    if out.returncode != 0 or not value:
        raise SecretError(f"no secret {name!r} in the keychain. Store it first "
                          "(for SimpleFIN: bookbot simplefin.claim)")
    return value


def store(ref: str, value: str, *, run: Run = subprocess.run, platform: str = sys.platform) -> None:
    """Store a value at a keychain reference. The value goes to the tool on stdin, not in argv."""
    kind, name = _split(ref)
    if kind == "env":
        raise SecretError(f"bookbot cannot store {ref}: an env variable is set by the machine or the CI. Use a "
                          "keychain: reference to claim, then copy the value to the secret store of the CI")
    if any(c.isspace() or c in "\"'\\" for c in value):
        raise SecretError("the value has a space or a quote. It was not stored")
    if platform == "darwin":
        # Interactive mode reads the command from stdin, so the value is not in the process list.
        cmd = ["security", "-i"]
        stdin = f'add-generic-password -U -s "{name}" -a "{SERVICE}" -w "{value}"\n'
    else:
        cmd = ["secret-tool", "store", "--label", f"bookbot {name}", "service", SERVICE, "name", name]
        stdin = value
    try:
        out = run(cmd, input=stdin, capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SecretError(f"cannot write the keychain ({cmd[0]}): {type(e).__name__}") from None
    if out.returncode != 0:
        raise SecretError(f"the keychain refused the secret {name!r} (exit {out.returncode})")
