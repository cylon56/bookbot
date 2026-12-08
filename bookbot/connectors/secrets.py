"""Read and store the secret of a step. A step names its secret by a reference, never by the value:

  keychain:NAME   The keychain of the system. macOS: the login keychain (`security`), service NAME, account
                  bookbot. Linux: the Secret Service (`secret-tool`), attributes service=bookbot, name=NAME.
  keychain:SERVICE/ACCOUNT
                  An item with its own account: an item that another tool stored, used as it is. macOS: service
                  SERVICE, account ACCOUNT (`security -s SERVICE -a ACCOUNT`). Linux: attributes service=bookbot,
                  name=SERVICE/ACCOUNT. The first / splits the two.
  env:NAME        The environment variable NAME. For a cloud or CI run. bookbot cannot store it.

NAME (and each of SERVICE and ACCOUNT) is 1 to 100 letters, digits, `.`, `_` or `-`. It goes into the command line
of `security -i` on stdin, so a quote, a space or a new line is refused.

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
        raise SecretError(f"{ref!r} is not a secret reference (keychain:NAME, keychain:SERVICE/ACCOUNT or env:NAME)")
    parts = name.split("/", 1) if kind == "keychain" else [name]
    if not all(NAME.fullmatch(part) for part in parts):
        raise SecretError(f"the name of {kind}:{name[:40]!r} has a character that is not a letter, a digit, '.', '_' "
                          "or '-' (keychain:SERVICE/ACCOUNT has one '/')")
    if kind == "keychain":
        _item(name)  # Check it.
    return kind, name


def _item(name: str) -> tuple[str, str]:
    """(service, account) of a keychain name: NAME is (NAME, bookbot); SERVICE/ACCOUNT is (SERVICE, ACCOUNT)."""
    if any(c in "\"\\" or ord(c) < 32 or ord(c) == 127 for c in name):
        raise SecretError(f"the keychain name {name!r} has a quote, a backslash or a control character")
    service, slash, account = name.partition("/")
    if slash and not (service.strip() and account.strip()):
        raise SecretError(f"keychain:{name} needs a service and an account (keychain:SERVICE/ACCOUNT)")
    return (service, account) if slash else (name, SERVICE)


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
        service, account = _item(name)
        cmd = ["security", "find-generic-password", "-s", service, "-a", account, "-w"]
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
        service, account = _item(name)
        cmd = ["security", "-i"]
        stdin = f'add-generic-password -U -s "{service}" -a "{account}" -w "{value}"\n'
    else:
        cmd = ["secret-tool", "store", "--label", f"bookbot {name}", "service", SERVICE, "name", name]
        stdin = value
    try:
        out = run(cmd, input=stdin, capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SecretError(f"cannot write the keychain ({cmd[0]}): {type(e).__name__}") from None
    if out.returncode != 0:
        raise SecretError(f"the keychain refused the secret {name!r} (exit {out.returncode})")
