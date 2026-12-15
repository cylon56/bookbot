"""The MCP token in the keychain: books.yaml `mcp.token`, `bookbot mcp token mint --keychain`, and the warnings for a
token that ends soon. The keychain is a fake here: no test touches a real keychain."""

import asyncio
import datetime as dt
import json
import subprocess
import textwrap

import pytest

from bookbot import checks, ops  # noqa: F401 (checks registers check.all)
from bookbot.config import ConfigError, load_books
from bookbot.connectors import secrets
from bookbot.mcp import auth
from bookbot.mcp.cli import main as mcp_cli
from bookbot.mcp.server import StartError, build_server, check_kinds, login, settings_for, token_from


def make_repo(folder, token_ref="keychain:bookbot-mcp"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "books.yaml").write_text(textwrap.dedent(f"""\
        owner: {{name: Test Owner, email: owner@example.com}}
        mcp:
          token_prefix: bbt
          tokens_file: config/mcp-tokens.yaml
          audit_db: .ingest/mcp.db
          {"token: " + token_ref if token_ref else ""}
        books: {{}}
        """))
    return folder


class FakeKeychain:
    """secrets.store and secrets.resolve on a dict."""

    def __init__(self, refuse=False):
        self.items, self.refuse = {}, refuse

    def store(self, ref, value, **kw):
        if self.refuse:
            raise secrets.SecretError("the keychain refused the secret 'bookbot-mcp' (exit 51)")
        self.items[ref] = value

    def resolve(self, ref, env=None, hint="", **kw):
        if ref.startswith("env:"):
            return (env or {}).get(ref[4:]) or ""
        if ref not in self.items:
            raise secrets.SecretError(f"no secret {ref[9:]!r} in the keychain. Store it first ({hint})")
        return self.items[ref]


@pytest.fixture
def keychain(monkeypatch):
    fake = FakeKeychain()
    monkeypatch.setattr(secrets, "store", fake.store)
    monkeypatch.setattr(secrets, "resolve", fake.resolve)
    return fake


class FakeRun:
    def __init__(self, out=""):
        self.calls, self.out = [], out

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw.get("input")))
        return subprocess.CompletedProcess(cmd, 0, self.out, "")


# The reference


def test_a_keychain_reference_can_name_the_service_and_the_account():
    run = FakeRun(out="v")
    assert secrets.resolve("keychain:bookbot-mcp/me", run=run, platform="darwin", env={}) == "v"
    assert run.calls[-1][0] == ["security", "find-generic-password", "-s", "bookbot-mcp", "-a", "me", "-w"]
    secrets.resolve("keychain:bookbot-mcp", run=run, platform="darwin", env={"BOOKBOT_KEYCHAIN_FILE": "/t/k.db"})
    assert run.calls[-1][0] == ["security", "find-generic-password", "-s", "bookbot-mcp", "-a", "bookbot", "-w",
                                "/t/k.db"]
    secrets.resolve("keychain:bookbot-mcp/me", run=run, platform="linux", env={})
    assert run.calls[-1][0] == ["secret-tool", "lookup", "service", "bookbot-mcp", "account", "me"]
    secrets.store("keychain:bookbot-mcp/me", "bbt_1_x", run=run, platform="darwin", env={"BOOKBOT_KEYCHAIN_FILE": "/t/k.db"})
    cmd, stdin = run.calls[-1]
    assert cmd == ["security", "-i"] and stdin == 'add-generic-password -U -s "bookbot-mcp" -a "me" -w "bbt_1_x" "/t/k.db"\n'
    secrets.store("keychain:bookbot-mcp/me", "bbt_1_x", run=run, platform="linux")
    assert run.calls[-1] == (["secret-tool", "store", "--label", "bookbot bookbot-mcp/me", "service", "bookbot-mcp",
                              "account", "me"], "bbt_1_x")
    for bad in ("keychain:a b", 'keychain:a"b', "keychain:a/b/c", "keychain:", "token:x", "bbt_1_secret"):
        with pytest.raises(secrets.SecretError):
            secrets.check_ref(bad)


def test_books_yaml_takes_a_reference_never_a_token(tmp_path):
    assert load_books(make_repo(tmp_path / "a")).mcp.token == "keychain:bookbot-mcp"
    assert load_books(make_repo(tmp_path / "b", "env:MY_TOKEN")).mcp.token == "env:MY_TOKEN"
    assert load_books(make_repo(tmp_path / "c", "")).mcp.token is None
    with pytest.raises(ConfigError, match="Never put the token itself"):
        load_books(make_repo(tmp_path / "d", "bbt_0a1b2c3d_secretsecret"))


# The server finds its token


def test_the_env_variable_wins_then_the_reference(tmp_path, keychain):
    root = make_repo(tmp_path / "repo")
    books, settings = settings_for(root)
    with pytest.raises(StartError, match="mcp.token is keychain:bookbot-mcp.*mint --name <device> --keychain"):
        token_from(books, {})
    _, token = auth.mint(settings, "laptop")
    keychain.items["keychain:bookbot-mcp"] = token
    assert token_from(books, {}) == token
    assert token_from(books, {"BOOKBOT_MCP_TOKEN": "${BOOKBOT_MCP_TOKEN}"}) == token  # Not expanded: not set.
    assert token_from(books, {"BOOKBOT_MCP_TOKEN": "bbt_other_x"}) == "bbt_other_x"
    assert login(settings, token_from(books, {})).token.name == "laptop"
    env_books, _ = settings_for(make_repo(tmp_path / "env", "env:MY_TOKEN"))
    assert token_from(env_books, {"MY_TOKEN": token}) == token
    assert token_from(settings_for(make_repo(tmp_path / "none", ""))[0], {}) is None


# mint --keychain


def test_mint_to_the_keychain_prints_no_secret(tmp_path, keychain, capsys):
    root = make_repo(tmp_path / "repo")
    assert mcp_cli(["token", "mint", "--name", "claude-code", "--keychain", "--root", str(root)]) == 0
    out = capsys.readouterr()
    token = keychain.items["keychain:bookbot-mcp"]
    assert token.startswith("bbt_") and token not in out.out and token not in out.err
    result = json.loads(out.out)
    assert result["ok"] and result["stored"] == "keychain:bookbot-mcp" and result["name"] == "claude-code"
    assert "set it to" not in result["message"]  # books.yaml names this reference already.
    _, settings = settings_for(root)
    assert auth.verify(settings, token).id == result["id"]
    # Another reference than books.yaml: it says to set it.
    assert mcp_cli(["token", "mint", "--name", "x", "--keychain", "keychain:other", "--root", str(root)]) == 0
    assert "set it to keychain:other" in json.loads(capsys.readouterr().out)["message"]


def test_mint_to_the_keychain_needs_a_reference(tmp_path, keychain, capsys):
    root = make_repo(tmp_path / "repo", "")
    assert mcp_cli(["token", "mint", "--name", "x", "--keychain", "--root", str(root)]) == 2
    assert "token: keychain:bookbot-mcp" in json.loads(capsys.readouterr().out)["error"]
    assert mcp_cli(["token", "mint", "--name", "x", "--keychain", "env:X", "--root", str(root)]) == 2
    capsys.readouterr()
    assert not (root / "config/mcp-tokens.yaml").exists()  # Nothing was made.


def test_a_token_that_the_keychain_refuses_is_revoked(tmp_path, keychain, capsys):
    root = make_repo(tmp_path / "repo")
    keychain.refuse = True
    assert mcp_cli(["token", "mint", "--name", "x", "--keychain", "--root", str(root)]) == 2
    assert "was revoked" in json.loads(capsys.readouterr().out)["error"]
    _, settings = settings_for(root)
    assert [r["revoked_at"] is not None for r in auth.list_tokens(settings)] == [True]


# A token that ends soon


def test_a_token_that_ends_soon_gets_a_warning(tmp_path, keychain, capsys):
    root = make_repo(tmp_path / "repo")
    _, settings = settings_for(root)
    auth.mint(settings, "old", days=90)
    assert auth.expiry_warnings(settings) == []
    token_id, token = auth.mint(settings, "laptop", days=5)
    (warning,) = auth.expiry_warnings(settings)
    assert f"token {token_id} (laptop) ends in 4 days" in warning or f"token {token_id} (laptop) ends in 5 days" in warning
    assert "token renew --name laptop --keychain" in warning and f"revokes {token_id}" in warning
    assert mcp_cli(["token", "list", "--root", str(root)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["warnings"] == [warning] and {t["name"]: t["days_left"] for t in listed["tokens"]}["laptop"] in (4, 5)
    out = ops.run("check.all", {"root": str(root)})
    assert warning in out["warnings"]
    # whoami says the days left.
    server = build_server(root, login(settings, token))
    asyncio.run(check_kinds(server))
    from mcp import Client

    async def who():
        async with Client(server) as c:
            return json.loads((await c.call_tool("whoami", {})).content[0].text)

    data = asyncio.run(who())
    assert data["token_days_left"] in (4, 5) and data["warnings"] == [warning]


def test_every_token_ended(tmp_path):
    root = make_repo(tmp_path / "repo")
    _, settings = settings_for(root)
    token_id, _ = auth.mint(settings, "laptop", days=1)
    later = dt.datetime.now(dt.UTC) + dt.timedelta(days=3)
    assert any("Every MCP token has ended" in w for w in auth.expiry_warnings(settings, now=later))
    end = dt.datetime.fromisoformat(auth.list_tokens(settings)[0]["expires_at"])
    same_day = dt.datetime.combine(end.date(), dt.time(0), dt.UTC) if end.time() != dt.time(0) else end
    assert auth.expiry_warnings(settings, now=same_day)[0].startswith(
        f"The MCP token {token_id} (laptop) ends {'today' if same_day < end else 'tomorrow'}")


def test_the_days_left_count_by_the_calendar():
    """A new token of 90 days says 90 (whoami), not 89. The day that it ends says 0, and after its end it is negative."""
    made = dt.datetime(2026, 12, 8, 19, 59, 18, tzinfo=dt.UTC)
    end = (made + dt.timedelta(days=90)).isoformat()
    assert auth.days_left(end, made) == 90
    assert auth.days_left(end, made + dt.timedelta(seconds=1)) == 90
    assert auth.days_left(end, made + dt.timedelta(days=89, hours=4)) == 1
    assert auth.days_left(end, made + dt.timedelta(days=89, hours=4, minutes=1)) == 0  # 2027-03-08, before 19:59.
    assert auth.days_left(end, made + dt.timedelta(days=90, seconds=1)) == -1  # It ended earlier today.
    assert auth.days_left(end, made + dt.timedelta(days=92)) == -2
    assert auth.days_left("not a date", made) is None
