"""Read and store the secret of a step. A step names its secret by a reference, never by the value:

  keychain:NAME          The keychain of the system. macOS: the login keychain (`security`), service NAME,
                         account bookbot. Linux: the Secret Service (`secret-tool`), attributes service=bookbot,
                         name=NAME. Windows: the Credential Manager, a generic credential `bookbot@NAME`
                         (user bookbot).
  keychain:SERVICE/ACCT  The same, with the service SERVICE and the account ACCT. Linux: attributes
                         service=SERVICE, account=ACCT. Windows: the credential `ACCT@SERVICE` (user ACCT).
  env:NAME               The environment variable NAME. For a cloud or CI run. bookbot cannot store it.
  file:/path/to/secret   A UTF-8 file holding the secret (trimmed). For containers/Docker secrets. bookbot cannot store it.

The value goes to the process that needs it only (a connector, the MCP server). It is never in argv, in output or in
a file of the repo.

On Windows no program is run, so the value is never in a command line: bookbot calls the Credential Manager of the
user itself (advapi32 CredReadW / CredWriteW / CredDeleteW / CredFree, through ctypes of the standard library). A
credential is per user and stored by Windows with DPAPI (persist: local machine), so each Python on the machine (a uv
tool, a project's venv, the system Python) finds the same secret under the same name. A secret is at most 2,560 bytes
(as UTF-16), the limit of the Credential Manager.

On macOS the env variable BOOKBOT_KEYCHAIN_FILE names a keychain file to use in place of the default keychain: for a
test or a sandbox, never needed in daily use. It is still a keychain (made with `security create-keychain`), and
bookbot still calls `security` for it: it is not a plain file.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

SERVICE = "bookbot"  # The account (macOS) or the service attribute (Linux) of a keychain:NAME secret.
KEYCHAIN_FILE_ENV = "BOOKBOT_KEYCHAIN_FILE"
HOSTED_ENV = "BOOKBOT_HOSTED"
NAME = re.compile(r"^[A-Za-z0-9._@+-]{1,100}$")  # A service or an account name: no space, quote or slash.
_SLUG = re.compile(r"[^A-Za-z0-9]+")
Run = Callable[..., subprocess.CompletedProcess]


class SecretError(Exception):
    """A secret cannot be read or stored. The message never holds the value."""


def _upper_slug(text: str) -> str:
    return _SLUG.sub("_", text).strip("_").upper()


def _fallback_env_names(name: str) -> list[str]:
    """Deterministic environment variable fallbacks for a keychain: reference in hosted/headless Linux environments."""
    _service, _, account = name.partition("/")
    candidates = [f"BOOKBOT_SECRET_{_upper_slug(name)}"] if _upper_slug(name) else []
    if account:
        acct_slug = _upper_slug(account)
        if acct_slug:
            candidates.append(f"BOOKBOT_SECRET_{acct_slug}")
            candidates.append(acct_slug)
    else:
        name_slug = _upper_slug(name)
        if name_slug:
            candidates.append(name_slug)
    seen: set[str] = set()
    return [c for c in candidates if not (c in seen or seen.add(c))]


def _from_env_fallback(name: str, env: Mapping[str, str]) -> tuple[str | None, list[str]]:
    names = _fallback_env_names(name)
    for var in names:
        val = env.get(var, "").strip()
        if val:
            return val, names
    return None, names


def _split(ref: str) -> tuple[str, str]:
    kind, _, name = (ref or "").partition(":")
    if kind not in ("keychain", "env", "file") or not name:
        raise SecretError(f"{ref!r} is not a secret reference (keychain:NAME, keychain:SERVICE/ACCOUNT, env:NAME "
                          "or file:PATH)")
    if kind == "file":
        if not name.strip() or "\x00" in name:
            raise SecretError(f"{ref!r}: a file secret reference must be a non-empty path without NUL bytes")
        return kind, name.strip()
    if kind == "keychain" and not all(NAME.match(part) for part in name.split("/", 1)):
        raise SecretError(f"{ref!r}: a keychain name is letters, digits and . _ @ + - (and one / between the service "
                          "and the account)")
    return kind, name


def check_ref(ref: str) -> str:
    """The reference, if it is one (keychain:NAME, keychain:SERVICE/ACCOUNT, env:NAME or file:PATH). Else SecretError."""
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
            platform: str = sys.platform, hint: str = "for SimpleFIN: bookbot simplefin.claim",
            store_: CredentialManager | None = None) -> str:
    """The value of a secret reference. hint: how to store a missing keychain secret (in the error). store_: the
    Credential Manager to use on Windows (for a test; default: CredentialManager())."""
    kind, name = _split(ref)
    env = os.environ if env is None else env
    if kind == "env":
        value = env.get(name, "").strip()
        if not value:
            raise SecretError(f"the env variable {name} is not set")
        return value
    if kind == "file":
        path = Path(name)
        if not path.exists():
            raise SecretError(f"secret file {name!r} does not exist")
        if not path.is_file():
            raise SecretError(f"secret file {name!r} is not a regular file")
        try:
            value = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as e:
            raise SecretError(f"cannot read secret file {name!r} ({type(e).__name__})") from None
        if not value:
            raise SecretError(f"secret file {name!r} is empty")
        return value
    if env.get(HOSTED_ENV) == "1":
        fallback, tried = _from_env_fallback(name, env)
        if fallback is not None:
            return fallback
        raise SecretError(f"no secret {name!r} in hosted environment (set one of: {', '.join(tried)})")
    if platform == "win32":
        service, _, account = name.partition("/")
        stored = (CredentialManager() if store_ is None else store_).read(service, account or SERVICE)
        if not stored:
            raise SecretError(f"no secret {name!r} in the Credential Manager. Store it first"
                              + (f" ({hint})" if hint else ""))
        return stored
    linux = platform not in ("darwin", "win32")
    if linux and run is subprocess.run and shutil.which("secret-tool") is None:
        fallback, tried = _from_env_fallback(name, env)
        if fallback is not None:
            return fallback
        raise SecretError(f"no secret {name!r}: secret-tool is not available and none of {', '.join(tried)} is set")
    cmd = _keychain_cmd(name, platform, env)
    try:
        out = run(cmd, capture_output=True, text=True, check=False, timeout=30, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        if linux:
            fallback, tried = _from_env_fallback(name, env)
            if fallback is not None:
                return fallback
            raise SecretError(
                f"no secret {name!r}: {cmd[0]} is not available and none of {', '.join(tried)} is set") from None
        raise SecretError(f"cannot read the keychain ({cmd[0]}): FileNotFoundError") from None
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
          env: Mapping[str, str] | None = None, store_: CredentialManager | None = None) -> None:
    """Store a value at a keychain reference. The value goes to the tool on stdin, not in argv (on Windows to the
    Credential Manager through its API: no program runs). An item that is there already is replaced."""
    kind, name = _split(ref)
    if kind == "env":
        raise SecretError(f"bookbot cannot store {ref}: an env variable is set by the machine or the CI. Use a "
                          "keychain: reference to claim, then copy the value to the secret store of the CI")
    if kind == "file":
        raise SecretError(f"bookbot cannot store {ref}: a file secret is managed outside bookbot")
    if any(c.isspace() or c in "\"'\\" for c in value):
        raise SecretError("the value has a space or a quote. It was not stored")
    service, _, account = name.partition("/")
    if platform == "win32":
        (CredentialManager() if store_ is None else store_).write(service, account or SERVICE, value)
        return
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


# Windows: the Credential Manager


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2  # Kept for this user on this machine (across log-ons), protected by DPAPI.
CRED_MAX_CREDENTIAL_BLOB_SIZE = 2560  # Bytes: the largest secret that the Credential Manager keeps.
ERROR_NOT_FOUND = 1168


def target_name(service: str, account: str) -> str:
    """The name of the credential of SERVICE/ACCOUNT: `ACCOUNT@SERVICE` (the name that the package keyring gives a
    second user of a service, so a person who looks with keyring finds it too)."""
    return f"{account}@{service}"


def _credential_type():
    """CREDENTIALW of wincred.h, built when it is used (the layout of Windows; ctypes has it on every system)."""
    dword, lpwstr = ctypes.c_uint32, ctypes.c_wchar_p

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", dword), ("dwHighDateTime", dword)]

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [("Flags", dword), ("Type", dword), ("TargetName", lpwstr), ("Comment", lpwstr),
                    ("LastWritten", FILETIME), ("CredentialBlobSize", dword),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", dword),
                    ("AttributeCount", dword), ("Attributes", ctypes.c_void_p), ("TargetAlias", lpwstr),
                    ("UserName", lpwstr)]

    return CREDENTIALW


def declare(api, credential) -> None:
    """The signatures of the four advapi32 functions, so that ctypes passes each argument with its Windows type and
    reads each result as one (BOOL is an int; CredFree returns nothing)."""
    bool_, dword, lpcwstr = ctypes.c_int, ctypes.c_uint32, ctypes.c_wchar_p
    pcred = ctypes.POINTER(credential)
    api.CredReadW.argtypes = [lpcwstr, dword, dword, ctypes.POINTER(pcred)]
    api.CredReadW.restype = bool_
    api.CredWriteW.argtypes = [pcred, dword]
    api.CredWriteW.restype = bool_
    api.CredDeleteW.argtypes = [lpcwstr, dword, dword]
    api.CredDeleteW.restype = bool_
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None


class CredentialManager:
    """The Credential Manager of Windows through advapi32 (CredReadW, CredWriteW, CredDeleteW, CredFree), with ctypes
    of the standard library: one name and one kind of credential for every Python on the machine. A generic
    credential, persisted for this user on this machine. The secret is UTF-16-LE in the blob, as Windows keeps it.
    advapi32 and last_error: for a test. No message of this class holds a secret."""

    def __init__(self, advapi32=None, last_error: Callable[[], int] | None = None):
        if advapi32 is None:
            try:
                advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
            except (AttributeError, OSError) as e:
                raise SecretError(f"no Windows Credential Manager here ({type(e).__name__})") from None
        self.api = advapi32
        fallback: Callable[[], int] = getattr(ctypes, "get_last_error", lambda: 0)
        self.last_error: Callable[[], int] = last_error or fallback
        self.CREDENTIALW = _credential_type()
        declare(self.api, self.CREDENTIALW)

    def _read(self, target: str):
        """(user name, secret) of the credential `target`, or None when there is none."""
        found = ctypes.POINTER(self.CREDENTIALW)()
        if not self.api.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
            code = self.last_error()
            if code == ERROR_NOT_FOUND:
                return None
            raise SecretError(f"cannot read the Credential Manager (error {code})")
        try:
            cred = found.contents
            blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize) if cred.CredentialBlobSize else b""
            return cred.UserName or "", _decode(blob, target)
        finally:
            self.api.CredFree(found)

    def _targets(self, service: str, account: str) -> list[tuple[str, str]]:
        """The credentials of SERVICE/ACCOUNT that exist: ours (ACCOUNT@SERVICE), then the plain service name when its
        user is ACCOUNT (as keyring writes the first user of a service)."""
        out = []
        for target in (target_name(service, account), service):
            got = self._read(target)
            if got is not None and (target != service or got[0] == account):
                out.append((target, got[1]))
        return out

    def read(self, service: str, account: str) -> str | None:
        found = self._targets(service, account)
        return found[0][1] if found else None

    def write(self, service: str, account: str, value: str) -> None:
        data = value.encode("utf-16-le")
        if len(data) > CRED_MAX_CREDENTIAL_BLOB_SIZE:
            raise SecretError(f"the secret is {len(data)} bytes as UTF-16, more than the {CRED_MAX_CREDENTIAL_BLOB_SIZE} "
                              "that the Credential Manager keeps. It was not stored")
        blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data) if data else None
        cred = self.CREDENTIALW()
        cred.Type = CRED_TYPE_GENERIC
        cred.TargetName = target_name(service, account)
        cred.UserName = account
        cred.Comment = "bookbot"
        cred.CredentialBlobSize = len(data)
        cred.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte)) if blob is not None else None
        cred.Persist = CRED_PERSIST_LOCAL_MACHINE
        if not self.api.CredWriteW(ctypes.byref(cred), 0):
            raise SecretError(f"the Credential Manager refused the secret (error {self.last_error()})")

    def delete(self, service: str, account: str) -> bool:
        """Delete each credential of SERVICE/ACCOUNT (ours, and the plain service name when its user is ACCOUNT).
        True when one was there."""
        deleted = False
        for target, _ in self._targets(service, account):
            if self.api.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
                deleted = True
                continue
            code = self.last_error()
            if code != ERROR_NOT_FOUND:
                raise SecretError(f"cannot delete from the Credential Manager (error {code})")
        return deleted


def _decode(blob: bytes, target: str) -> str:
    """The text of a blob: UTF-16-LE as Windows writes it, else UTF-8 (a credential that another tool wrote). The error
    names the credential, never its bytes."""
    for encoding in ("utf-16-le", "utf-8"):
        try:
            return blob.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise SecretError(f"the credential {target!r} is not text (neither UTF-16 nor UTF-8)")
