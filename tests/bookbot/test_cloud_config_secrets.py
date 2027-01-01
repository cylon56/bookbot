"""Tests for Iteration 3 Step 1: hosting config, BOOKBOT_HOSTED=1, update disabling, and secrets.py fallbacks."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from bookbot import config, update
from bookbot.config import AccessConfig, ConfigError, HostingConfig, check_owner_file, find_root, is_hosted, load_books
from bookbot.connectors import secrets
from bookbot.fava import household_actions, household_wsgi
from bookbot.fava.household_actions import Refusal


def test_hosting_defaults_keep_local_mode_unchanged(tmp_path):
    (tmp_path / "books.yaml").write_text("books: {}\n", encoding="utf-8")
    config._load.cache_clear()
    books = load_books(tmp_path)
    assert books.hosting.mode == "local"
    assert books.hosting.bind_host == "127.0.0.1"
    assert books.hosting.access is None
    assert books.hosting.users_file == ""


def test_hosting_config_rejects_shared_ui_and_mcp_audience(tmp_path):
    with pytest.raises(ValueError, match="must not be the same audience"):
        AccessConfig(team_domain="acme.cloudflareaccess.com", ui_aud="shared-aud", mcp_aud="shared-aud")

    with pytest.raises(ValueError, match="must not be the same audience"):
        HostingConfig(
            mode="cloudflare-access",
            access=AccessConfig(team_domain="acme.cloudflareaccess.com", ui_aud="aud-1", mcp_aud="aud-1"),
        )

    (tmp_path / "books.yaml").write_text(
        "hosting:\n"
        "  mode: cloudflare-access\n"
        "  access:\n"
        "    team_domain: acme.cloudflareaccess.com\n"
        "    ui_aud: aud-same\n"
        "    mcp_aud: aud-same\n"
        "books: {}\n",
        encoding="utf-8",
    )
    config._load.cache_clear()
    with pytest.raises(ConfigError, match="same audience"):
        load_books(tmp_path)


def test_hosting_config_forbids_unknown_keys(tmp_path):
    (tmp_path / "books.yaml").write_text(
        "hosting:\n"
        "  mode: local\n"
        "  unexpected_flag: true\n"
        "books: {}\n",
        encoding="utf-8",
    )
    config._load.cache_clear()
    with pytest.raises(ConfigError, match="Extra inputs are not permitted"):
        load_books(tmp_path)


def test_hosted_env_allows_non_matching_uid_on_explicit_root_and_owner_file(tmp_path, monkeypatch):
    root = (tmp_path / "repo").resolve()
    sub = root / "nested"
    sub.mkdir(parents=True)
    books_file = root / "books.yaml"
    books_file.write_text("books: {}\n", encoding="utf-8")
    src = root / "sources.yaml"
    src.write_text("steps: []\n", encoding="utf-8")

    me = os.geteuid()
    real_stat = Path.stat

    class FakeStat:
        def __init__(self, st, uid):
            self._st = st
            self.st_uid = uid

        def __getattr__(self, name):
            return getattr(self._st, name)

    def fake_stat(self, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if Path(self) in (root, books_file, src):
            return FakeStat(st, me + 1)
        return st

    monkeypatch.setattr(Path, "stat", fake_stat)
    monkeypatch.delenv(config.TRUST_ENV, raising=False)
    monkeypatch.delenv(config.HOSTED_ENV, raising=False)

    # Implicit search and explicit walk still refuse mismatched UID when not hosted.
    with pytest.raises(config.UntrustedRoot):
        find_root(sub)
    with pytest.raises(config.UntrustedRoot):
        check_owner_file(src)

    # Hosted mode allows explicit start walk and check_owner_file(explicit_root=True),
    # while default check_owner_file(src) still enforces owner check.
    monkeypatch.setenv(config.HOSTED_ENV, "1")
    assert is_hosted() is True
    assert find_root(sub) == root
    with pytest.raises(config.UntrustedRoot):
        check_owner_file(src)
    check_owner_file(src, explicit_root=True)

    # Implicit cwd search (start=None) STILL enforces owner check!
    monkeypatch.chdir(sub)
    with pytest.raises(config.UntrustedRoot):
        find_root(None)


def test_hosted_env_disables_update_cli_and_actions(tmp_path, monkeypatch):
    monkeypatch.setenv(config.HOSTED_ENV, "1")

    with pytest.raises(update.UpdateError, match="BOOKBOT_HOSTED=1"):
        update.update(tmp_path, "acme", 5077, "0.9.0", "a" * 40)
    with pytest.raises(update.UpdateError, match="BOOKBOT_HOSTED=1"):
        update.start(tmp_path, "acme", "0.9.0")
    assert update.main(["--root", str(tmp_path)]) == 2

    house = object.__new__(household_actions.Household)
    ver = house.version()
    assert ver["can_install"] is False
    assert ver["hosted"] is True
    with pytest.raises(Refusal, match="hosted mode"):
        house.look_for_version(None)  # type: ignore[arg-type]
    with pytest.raises(Refusal, match="hosted mode"):
        house.update("0.9.0")


def test_hosted_env_blocks_household_update_routes(tmp_path, monkeypatch):
    from flask import Flask
    from flask.testing import Client

    monkeypatch.setenv(config.HOSTED_ENV, "1")
    # Build minimal HouseholdApp directly without full household repo scaffolding.
    app = household_wsgi.HouseholdApp(
        house=object(),  # type: ignore[arg-type]
        fava=Flask("stub"),
        port=5077,
        mode="household",
        slug=lambda: "acme",
    )
    client = Client(app)
    for route in ("update",):
        resp = client.get(f"/_bookbot/{route}", headers={"Host": "127.0.0.1:5077"})
        assert resp.status_code == 403
        assert "hosted mode" in resp.get_json()["error"].lower()


def test_secrets_file_reference_resolve_and_errors(tmp_path):
    secret_file = tmp_path / "api.secret"
    secret_file.write_text("  super-secret-value\n", encoding="utf-8")
    assert secrets.check_ref(f"file:{secret_file}") == f"file:{secret_file}"
    assert secrets.resolve(f"file:{secret_file}") == "super-secret-value"

    with pytest.raises(secrets.SecretError, match="managed outside bookbot"):
        secrets.store(f"file:{secret_file}", "new-val")

    with pytest.raises(secrets.SecretError, match="does not exist"):
        secrets.resolve(f"file:{tmp_path / 'missing.secret'}")

    empty_file = tmp_path / "empty.secret"
    empty_file.write_text("   \n", encoding="utf-8")
    with pytest.raises(secrets.SecretError, match="empty"):
        secrets.resolve(f"file:{empty_file}")

    with pytest.raises(secrets.SecretError, match="not a regular file"):
        secrets.resolve(f"file:{tmp_path}")

    with pytest.raises(secrets.SecretError):
        secrets.check_ref("file:")


def test_secrets_hosted_and_linux_fallback_env_vars(monkeypatch):
    # Hosted mode resolves deterministic env vars directly without invoking keychain tools.
    def fail_run(*args, **kwargs):
        raise AssertionError("keychain tool must not be called when BOOKBOT_HOSTED=1")

    env = {"BOOKBOT_HOSTED": "1", "BOOKBOT_SECRET_SIMPLEFIN_ACME": "sf-url-1"}
    assert secrets.resolve("keychain:simplefin/acme", env=env, run=fail_run, platform="darwin") == "sf-url-1"

    env_acct = {"BOOKBOT_HOSTED": "1", "ALICE_TOKEN": "tok-2"}
    assert secrets.resolve("keychain:bookbot/alice-token", env=env_acct, run=fail_run, platform="linux") == "tok-2"

    env_plain = {"BOOKBOT_HOSTED": "1", "BOOKBOT_SECRET_MY_KEY": "plain-3"}
    assert secrets.resolve("keychain:my-key", env=env_plain, run=fail_run, platform="win32") == "plain-3"

    with pytest.raises(secrets.SecretError, match="BOOKBOT_SECRET_MISSING_KEY"):
        secrets.resolve("keychain:missing-key", env={"BOOKBOT_HOSTED": "1"}, run=fail_run, platform="linux")

    # Non-hosted Linux falls back cleanly when secret-tool is missing on PATH.
    monkeypatch.setattr(secrets.shutil, "which", lambda _cmd: None)
    assert secrets.resolve(
        "keychain:simplefin/checking",
        env={"BOOKBOT_SECRET_CHECKING": "fallback-val"},
        run=subprocess.run,
        platform="linux",
    ) == "fallback-val"

    # Non-hosted Linux with custom run= still invokes the fake runner (existing test compatibility).
    called = []

    def fake_run(cmd, **_kwargs):
        called.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="from-runner\n", stderr="")

    assert secrets.resolve("keychain:bookbot/me", env={}, run=fake_run, platform="linux") == "from-runner"
    assert called and called[0][0] == "secret-tool"

    # Non-hosted Linux falls back if secret-tool raises FileNotFoundError.
    def missing_tool(*_args, **_kwargs):
        raise FileNotFoundError("secret-tool")

    assert secrets.resolve(
        "keychain:bookbot/me",
        env={"ME": "env-after-fnf"},
        run=missing_tool,
        platform="linux",
    ) == "env-after-fnf"
