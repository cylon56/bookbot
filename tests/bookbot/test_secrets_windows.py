"""keychain: secrets on Windows: the Credential Manager through advapi32 (ctypes of the standard library), the one
path for every Python on the machine.

The Win32 calls are faked here with the real CREDENTIALW layout, so the code that runs on Windows (the signatures,
the struct, the UTF-16 blob, the size limit, the error codes, CredFree) runs on every system. One test at the end
uses the real Credential Manager, on Windows only. No program is run: nothing is in an argv.
"""

import ctypes
import os
import subprocess
import sys

import pytest

from bookbot.connectors import secrets


class Fn:
    """A function of the fake DLL: callable, and it takes argtypes and restype as a ctypes function does."""

    def __init__(self, fn):
        self.fn, self.argtypes, self.restype = fn, None, "unset"

    def __call__(self, *args):
        return self.fn(*args)


class FakeAdvapi32:
    """CredReadW, CredWriteW, CredDeleteW and CredFree over a dict: target -> (user, blob bytes, type, persist)."""

    def __init__(self):
        self.vault: dict[str, tuple] = {}
        self.error = 0
        self.freed = 0
        self.kept = []  # The structs that CredReadW hands out stay alive until CredFree.
        self.CREDENTIALW = secrets._credential_type()
        self.CredWriteW, self.CredReadW = Fn(self._write), Fn(self._read)
        self.CredDeleteW, self.CredFree = Fn(self._delete), Fn(self._free)

    def last_error(self):
        return self.error

    def _write(self, ref, flags):
        cred = ref._obj
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize) if cred.CredentialBlobSize else b""
        self.vault[cred.TargetName] = (cred.UserName, blob, cred.Type, cred.Persist)
        return 1

    def _read(self, target, kind, flags, ref):
        if target not in self.vault or self.vault[target][2] != kind:
            self.error = secrets.ERROR_NOT_FOUND
            return 0
        user, blob, kind, persist = self.vault[target]
        buf = (ctypes.c_ubyte * max(len(blob), 1)).from_buffer_copy(blob or b"\0")
        cred = self.CREDENTIALW(Type=kind, TargetName=target, UserName=user, CredentialBlobSize=len(blob),
                                CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)), Persist=persist)
        self.kept += [buf, cred]
        ref._obj.contents = cred
        return 1

    def _delete(self, target, kind, flags):
        if self.vault.pop(target, None) is None:
            self.error = secrets.ERROR_NOT_FOUND
            return 0
        return 1

    def _free(self, pointer):
        self.freed += 1


@pytest.fixture
def api():
    return FakeAdvapi32()


@pytest.fixture
def manager(api):
    return secrets.CredentialManager(api, api.last_error)


def no_program(*a, **kw):
    raise AssertionError(f"no program may run for a Windows secret: {a}")


def test_the_four_functions_get_their_windows_signatures(api, manager):
    pcred = ctypes.POINTER(manager.CREDENTIALW)
    assert api.CredReadW.argtypes == [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(pcred)]
    assert api.CredWriteW.argtypes == [pcred, ctypes.c_uint32]
    assert api.CredDeleteW.argtypes == [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    assert api.CredFree.argtypes == [ctypes.c_void_p] and api.CredFree.restype is None
    assert api.CredReadW.restype is api.CredWriteW.restype is api.CredDeleteW.restype is ctypes.c_int


def test_store_and_resolve_go_to_the_credential_manager_with_no_program(api, manager):
    secrets.store("keychain:bookbot-mcp", "bbt_1_secret", platform="win32", run=no_program, store_=manager)
    user, blob, kind, persist = api.vault["bookbot@bookbot-mcp"]
    assert (user, kind, persist) == ("bookbot", secrets.CRED_TYPE_GENERIC, secrets.CRED_PERSIST_LOCAL_MACHINE)
    assert blob == "bbt_1_secret".encode("utf-16-le")  # UTF-16, as Windows keeps it.
    assert secrets.resolve("keychain:bookbot-mcp", platform="win32", run=no_program, store_=manager) == "bbt_1_secret"
    assert api.freed == 1  # Each read frees its credential.
    secrets.store("keychain:simplefin/me", "https://x.example/a", platform="win32", run=no_program, store_=manager)
    assert api.vault["me@simplefin"][0] == "me"
    assert secrets.resolve("keychain:simplefin/me", platform="win32", run=no_program, store_=manager).startswith("https")


def test_a_second_store_replaces_and_a_missing_secret_says_how_to_store_it(manager):
    secrets.store("keychain:bookbot-mcp", "old", platform="win32", store_=manager)
    secrets.store("keychain:bookbot-mcp", "new", platform="win32", store_=manager)
    assert secrets.resolve("keychain:bookbot-mcp", platform="win32", store_=manager) == "new"
    with pytest.raises(secrets.SecretError, match="no secret 'other' in the Credential Manager.*mint"):
        secrets.resolve("keychain:other", platform="win32", store_=manager, hint="bookbot mcp token mint")


def test_a_secret_over_the_limit_of_the_credential_manager_is_refused_before_the_call(api, manager):
    limit = secrets.CRED_MAX_CREDENTIAL_BLOB_SIZE // 2  # UTF-16: two bytes for each of these characters.
    secrets.store("keychain:big", "x" * limit, platform="win32", store_=manager)
    with pytest.raises(secrets.SecretError, match="2562 bytes.*2560") as e:
        secrets.store("keychain:bigger", "y" * (limit + 1), platform="win32", store_=manager)
    assert "yyy" not in str(e.value) and "bookbot@bigger" not in api.vault


def test_a_blob_that_is_not_utf16_is_read_as_utf8_and_a_blob_that_is_no_text_names_no_byte(api, manager):
    api.vault["bookbot@odd"] = ("bookbot", b"tok3n", 1, 2)  # Five bytes: no UTF-16.
    assert manager.read("odd", "bookbot") == "tok3n"
    api.vault["bookbot@raw"] = ("bookbot", b"\xff\xfe\xfd", 1, 2)
    with pytest.raises(secrets.SecretError, match="not text") as e:
        manager.read("raw", "bookbot")
    assert "\\xff" not in str(e.value) and "xff" not in str(e.value)


def test_a_credential_written_under_the_plain_service_name_is_found_and_deleted(api, manager):
    """keyring keeps the first user of a service under the plain service name. bookbot reads it when the user
    matches, and its delete removes it too."""
    api.vault["bookbot-mcp"] = ("bookbot", "from-keyring".encode("utf-16-le"), 1, 2)
    api.vault["other-svc"] = ("someone-else", "x".encode("utf-16-le"), 1, 2)
    assert manager.read("bookbot-mcp", "bookbot") == "from-keyring"
    assert manager.read("other-svc", "bookbot") is None
    manager.write("bookbot-mcp", "bookbot", "ours")
    assert manager.read("bookbot-mcp", "bookbot") == "ours"  # Ours first.
    assert manager.delete("bookbot-mcp", "bookbot") is True
    assert "bookbot-mcp" not in api.vault and "bookbot@bookbot-mcp" not in api.vault
    assert manager.delete("bookbot-mcp", "bookbot") is False
    assert manager.delete("other-svc", "bookbot") is False and "other-svc" in api.vault  # Not ours: kept.


def test_errors_of_the_credential_manager_name_no_secret(api, manager):
    manager.write("svc", "acct", "topsecret")
    real_read = api.CredReadW.fn
    api.CredReadW.fn = lambda *a: 0
    api.error = 5  # ERROR_ACCESS_DENIED
    with pytest.raises(secrets.SecretError, match="error 5") as e:
        manager.read("svc", "acct")
    assert "topsecret" not in str(e.value)
    api.CredReadW.fn = real_read
    api.CredWriteW.fn = lambda *a: 0
    with pytest.raises(secrets.SecretError, match="refused the secret") as e:
        secrets.store("keychain:svc/acct", "othersecret", platform="win32", store_=manager)
    assert "othersecret" not in str(e.value)


def test_the_rules_of_a_value_hold_on_windows_too(manager):
    with pytest.raises(secrets.SecretError, match="space or a quote"):
        secrets.store("keychain:x", "a b", platform="win32", store_=manager)
    with pytest.raises(secrets.SecretError, match="cannot store env:"):
        secrets.store("env:X", "v", platform="win32", store_=manager)


def test_no_credential_manager_off_windows():
    if hasattr(ctypes, "WinDLL"):
        pytest.skip("this is Windows: the real advapi32 is there")
    with pytest.raises(secrets.SecretError, match="no Windows Credential Manager"):
        secrets.CredentialManager()


def test_other_systems_still_run_their_tool():
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="v\n", stderr="")

    assert secrets.resolve("keychain:x", platform="darwin", run=run, env={}) == "v"
    assert calls[0][0] == "security"


@pytest.mark.skipif(sys.platform != "win32", reason="the real Windows Credential Manager")
def test_the_real_credential_manager_writes_reads_and_deletes_a_throwaway_secret():
    manager = secrets.CredentialManager()
    service = f"bookbot-ci-test-{os.getpid()}"
    try:
        assert manager.read(service, "bookbot") is None
        secrets.store(f"keychain:{service}", "bbt_ci_value", platform="win32", run=no_program, store_=manager)
        assert secrets.resolve(f"keychain:{service}", platform="win32", run=no_program, store_=manager) == "bbt_ci_value"
        secrets.store(f"keychain:{service}", "bbt_ci_second", platform="win32", store_=manager)
        assert manager.read(service, "bookbot") == "bbt_ci_second"
    finally:
        manager.delete(service, "bookbot")
    assert manager.read(service, "bookbot") is None and manager.delete(service, "bookbot") is False
