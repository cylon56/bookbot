"""Test setup of the bookbot tests. It needs nothing outside bookbot, so the tests run in a repo of their own."""

import pytest

from bookbot.testing import no_gpg_env
from bookbot.write.lock import HELD_ENV


@pytest.fixture(autouse=True)
def no_commit_signing(monkeypatch):
    """Tests make git commits in temporary repos. Do not sign them (signing can ask for a passphrase)."""
    for key, value in no_gpg_env().items():
        monkeypatch.setenv(key, value)


@pytest.fixture(autouse=True)
def no_held_ledger_lock(monkeypatch):
    """A run that holds the ledger lock can start the tests. Tests must not inherit that."""
    monkeypatch.delenv(HELD_ENV, raising=False)


def pytest_configure(config):
    config.addinivalue_line("markers", "subprocess: a test that starts bookbot as a process (for example the MCP "
                                       "server on stdio). Deselect with -m 'not subprocess'.")


@pytest.fixture(autouse=True)
def no_terminal(monkeypatch, tmp_path_factory):
    """A real write on the command line asks the person at /dev/tty. A test must never wait there: in a test the
    process has no terminal, unless the test gives `ask=` or a terminal of its own (a pty)."""
    monkeypatch.setattr("bookbot.ops.TTY", str(tmp_path_factory.getbasetemp() / "no-terminal"))
