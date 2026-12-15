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


@pytest.fixture
def hermetic_plugins(monkeypatch):
    """Only the plugins that a test makes (bookbot.testing.fake_dist) and those of bookbot: a third-party plugin that
    is installed in this environment (its entry point is there before the test) is hidden from bookbot.plugins and
    bookbot.connectors, so it cannot change the result of a test of bookbot."""
    from importlib import metadata

    from bookbot import connectors, plugins

    def where(ep) -> str:
        return str(getattr(ep.dist, "_path", "") or "")

    real = metadata.entry_points
    before = {(ep.group, ep.name, where(ep)) for group in (plugins.GROUP, connectors.GROUP)
              for ep in real(group=group)}

    def entry_points(**params):
        return metadata.EntryPoints(ep for ep in real(**params) if (ep.group, ep.name, where(ep)) not in before)

    monkeypatch.setattr(plugins.metadata, "entry_points", entry_points)
    monkeypatch.setattr(connectors.metadata, "entry_points", entry_points)
