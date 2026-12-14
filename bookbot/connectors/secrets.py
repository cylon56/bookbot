"""Read and store the secret of a step. A step names its secret by a reference, never by the value:

  keychain:NAME          The keychain of the system. macOS: the login keychain (`security`), service NAME,
                         account bookbot. Linux: the Secret Service (`secret-tool`), attributes service=bookbot,
                         name=NAME.
  keychain:SERVICE/ACCT  The same, with the service SERVICE and the account ACCT. Linux: attributes
                         service=SERVICE, account=ACCT.
  env:NAME               The environment variable NAME. For a cloud or CI run. bookbot cannot store it.

The value goes to the process that needs it only (a connector, the MCP server). It is never in argv, in output or in
a file of the repo.

On macOS the env variable BOOKBOT_KEYCHAIN_FILE names a keychain file to use in place of the default keychain: for a
test or a sandbox, never needed in daily use. It is still a keychain (made with `security create-keychain`), and
bookbot still calls `security` for it: it is not a plain file.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping

SERVICE = "bookbot"  # The account (macOS) or the service attribute (Linux) of a keychain:NAME secret.
KEYCHAIN_FILE_ENV = "BOOKBOT_KEYCHAIN_FILE"
NAME = re.compile(r"^[A-Za-z0-9._@+-]{1,100}$")  # A service or an account name: no space, quote or slash.
Run = Callable[..., subprocess.CompletedProcess]


class SecretError(Exception):
    """A secret cannot be read or stored. The message never holds the value."""


def _split(ref: str) -> tuple[str, str]:
    kind, _, name = (ref or "").partition(":")
    if kind not in ("keychain", "env") or not name:
        raise SecretError(f"{ref!r} is not a secret reference (keychain:NAME, keychain:SERVICE/ACCOUNT or env:NAME)")
    if kind == "keychain" and not all(NAME.match(part) for part in name.split("/", 1)):
        raise SecretError(f"{ref!r}: a keychain name is letters, digits and . _ @ + - (and one / between the service "
                          "and the account)")
    return kind, name


def check_ref(ref: str) -> str:
    """The reference, if it is one (keychain:NAME, keychain:SERVICE/ACCOUNT or env:NAME). Else SecretError."""
    _split(ref)
    return ref


def _keychain_cmd(name: str, platform: str, env: Mapping[str, str]) -> list[str]:
    """The command that prints the secret NAME (or SERVICE/ACCOUNT)."""
    service, _, account = name.partition("/")
    if platform == "darwin":
        file = env.get(KEYCHAIN_FILE_ENV, "")
        return ["security", "find-generic-password", "-s", service, "-a", account or SERVICE, "-w", *([file] if file else [])]
    if account:
        return ["secret-tool", "lookup", "service", service, "account", account]
    return ["secret-tool", "lookup", "service", SERVICE, "name", name]


def resolve(ref: str, *, env: Mapping[str, str] | None = None, run: Run = subprocess.run,
            platform: str = sys.platform, hint: str = "for SimpleFIN: bookbot simplefin.claim") -> str:
    """The value of a secret reference. hint: how to store a missing keychain secret (in the error)."""
    kind, name = _split(ref)
    env = os.environ if env is None else env
    if kind == "env":
        value = env.get(name, "").strip()
        if not value:
            raise SecretError(f"the env variable {name} is not set")
        return value
    cmd = _keychain_cmd(name, platform, env)
    try:
        out = run(cmd, capture_output=True, text=True, check=False, timeout=30, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SecretError(f"cannot read the keychain ({cmd[0]}): {type(e).__name__}") from None
    value = (out.stdout or "").strip()
    if out.returncode != 0 or not value:
        raise SecretError(f"no secret {name!r} in the keychain. Store it first" + (f" ({hint})" if hint else ""))
    return value


def read_secret(ref: str, *, hint: str = "", env: Mapping[str, str] | None = None) -> str:
    """The value of a secret reference, for code of a repo (bookbot.api.host.resolve_secret). hint: how to store a
    missing keychain secret, for the error. env: the environment to read an env: reference from (default: os.environ).
    SecretError when it cannot be read; the message never holds the value."""
    return resolve(ref, env=env, hint=hint)


def store(ref: str, value: str, *, run: Run = subprocess.run, platform: str = sys.platform,
          env: Mapping[str, str] | None = None) -> None:
    """Store a value at a keychain reference. The value goes to the tool on stdin, not in argv. An item that is there
    already is replaced."""
    kind, name = _split(ref)
    if kind == "env":
        raise SecretError(f"bookbot cannot store {ref}: an env variable is set by the machine or the CI. Use a "
                          "keychain: reference to claim, then copy the value to the secret store of the CI")
    if any(c.isspace() or c in "\"'\\" for c in value):
        raise SecretError("the value has a space or a quote. It was not stored")
    service, _, account = name.partition("/")
    if platform == "darwin":
        # Interactive mode reads the command from stdin, so the value is not in the process list.
        file = (os.environ if env is None else env).get(KEYCHAIN_FILE_ENV, "")
        if any(c.isspace() or c in "\"'\\" for c in file):
            raise SecretError(f"{KEYCHAIN_FILE_ENV} has a space or a quote")
        cmd = ["security", "-i"]
        stdin = (f'add-generic-password -U -s "{service}" -a "{account or SERVICE}" -w "{value}"'
                 + (f' "{file}"' if file else "") + "\n")
    elif account:
        cmd = ["secret-tool", "store", "--label", f"bookbot {name}", "service", service, "account", account]
        stdin = value
    else:
        cmd = ["secret-tool", "store", "--label", f"bookbot {name}", "service", SERVICE, "name", name]
        stdin = value
    try:
        out = run(cmd, input=stdin, capture_output=True, text=True, check=False, timeout=30, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SecretError(f"cannot write the keychain ({cmd[0]}): {type(e).__name__}") from None
    if out.returncode != 0:
        raise SecretError(f"the keychain refused the secret {name!r} (exit {out.returncode})")
