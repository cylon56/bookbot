"""Roles of MCP tokens: an optional field, and the pure function `allowed`. No server uses them yet."""

import pytest
import yaml

from bookbot.mcp import auth

KINDS = ("read", "dry-run", "draft", "confirm")


@pytest.fixture
def s(tmp_path):
    return auth.McpSettings(prefix="acme", tokens_path=tmp_path / "t" / "tokens.yaml",
                            audit_db=tmp_path / "d" / "mcp.db", owner="Ann <ann@example.com>")


def test_owner_may_do_all_even_in_a_closed_year():
    for kind in KINDS:
        assert auth.allowed("owner", kind) and auth.allowed("owner", kind, closed_year=True)


def test_no_role_means_owner():
    assert all(auth.allowed(None, k) for k in KINDS)
    assert auth.allowed(None, "confirm", closed_year=True)


def test_reader_may_only_read():
    assert [k for k in KINDS if auth.allowed("reader", k)] == ["read"]


def test_bookkeeper_may_do_all_but_a_change_of_a_closed_year():
    assert all(auth.allowed("bookkeeper", k) for k in KINDS)
    assert not auth.allowed("bookkeeper", "confirm", closed_year=True)
    assert not auth.allowed("bookkeeper", "read", closed_year=True)


def test_an_unknown_role_or_kind_is_refused():
    assert not auth.allowed("admin", "read")
    assert not auth.allowed("owner", "delete")


def test_a_token_without_a_role_is_an_owner_and_its_record_says_so(s):
    _, token = auth.mint(s, "laptop")
    assert auth.verify(s, token).role == "owner"
    assert yaml.safe_load(s.tokens_path.read_text())["tokens"][0]["role"] == "owner"
    assert auth.list_tokens(s)[0]["role"] == "owner"


def test_a_token_with_a_role_keeps_it(s):
    _, reader = auth.mint(s, "viewer", role="reader")
    _, plain = auth.mint(s, "laptop")
    assert auth.verify(s, reader).role == "reader"
    assert auth.verify(s, plain).role == "owner"
    assert [r.get("role") for r in auth.list_tokens(s)] == ["reader", "owner"]


def test_mint_refuses_an_unknown_role(s):
    with pytest.raises(ValueError, match="unknown role"):
        auth.mint(s, "x", role="admin")


def test_a_stored_unknown_role_fails_the_login(s):
    _, token = auth.mint(s, "x")
    rows = auth.load_tokens(s)
    rows[0]["role"] = "admin"
    auth.save_tokens(s, rows)
    with pytest.raises(auth.AuthError, match="unknown role"):
        auth.verify(s, token)
