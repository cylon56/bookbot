"""The token store: no lost record with two writers, no temp file after a failed write, no owner by a wrong key."""

import os
import subprocess
import sys
import threading

import pytest
import yaml

from bookbot.mcp import auth


@pytest.fixture
def s(tmp_path):
    return auth.McpSettings(prefix="tst", tokens_path=tmp_path / "store" / "tokens.yaml", audit_db=tmp_path / "audit.db",
                            owner="Test Owner <owner@example.com>")


def write_rows(s, rows):
    s.tokens_path.parent.mkdir(parents=True, exist_ok=True)
    s.tokens_path.write_text(yaml.safe_dump({"tokens": rows}))


def test_mint_writes_the_role_on_each_new_record(s):
    auth.mint(s, "laptop")
    auth.mint(s, "viewer", role="reader")
    assert [r["role"] for r in yaml.safe_load(s.tokens_path.read_text())["tokens"]] == ["owner", "reader"]


def test_an_old_record_with_no_role_is_still_an_owner(s):
    token_id, token = auth.mint(s, "laptop")
    rows = yaml.safe_load(s.tokens_path.read_text())["tokens"]
    del rows[0]["role"]  # A record from before roles.
    write_rows(s, rows)
    assert auth.verify(s, token).role == "owner"
    assert auth.revoke(s, token_id)  # A change of the store keeps the record as it was: still no role key.
    assert "role" not in yaml.safe_load(s.tokens_path.read_text())["tokens"][0]


@pytest.mark.parametrize("key", ["Role", "roles", "ROLE", "admin"])
def test_a_record_with_an_unknown_key_is_refused(s, key):
    """`Role: reader` was read as "no role", so as an owner. Now the store does not load."""
    _, token = auth.mint(s, "viewer", role="reader")
    rows = yaml.safe_load(s.tokens_path.read_text())["tokens"]
    del rows[0]["role"]
    rows[0][key] = "reader"
    write_rows(s, rows)
    with pytest.raises(ValueError, match="unknown key"):
        auth.load_tokens(s)
    with pytest.raises(auth.AuthError, match="cannot read the token store"):
        auth.verify(s, token)
    with pytest.raises(ValueError):
        auth.mint(s, "other")


def test_a_failed_write_leaves_no_temp_file(s, monkeypatch):
    auth.mint(s, "laptop")
    before = s.tokens_path.read_text()

    def fail(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(auth.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        auth.mint(s, "second")
    # No temp file. The lock file of a store with no repo settings is next to it (auth.SIDE_LOCK), and stays.
    assert sorted(p.name for p in s.tokens_path.parent.iterdir()) == [auth.SIDE_LOCK, "tokens.yaml"]
    assert s.tokens_path.read_text() == before


def test_writers_in_threads_lose_no_record(s):
    errors = []

    def work(n):
        try:
            for i in range(5):
                auth.mint(s, f"device {n}.{i}")
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors
    rows = auth.load_tokens(s)
    assert len(rows) == 30 and len({r["id"] for r in rows}) == 30


def test_writers_in_processes_lose_no_record(s):
    code = ("import sys\nfrom pathlib import Path\nfrom bookbot.mcp import auth\n"
            "s = auth.McpSettings(prefix='tst', tokens_path=Path(sys.argv[1]), audit_db=Path(sys.argv[1] + '.db'), owner='o')\n"
            "ids = [auth.mint(s, f'{sys.argv[2]}.{i}')[0] for i in range(8)]\n"
            "assert auth.revoke(s, ids[0])\n")
    procs = [subprocess.Popen([sys.executable, "-c", code, str(s.tokens_path), str(n)], env=dict(os.environ)) for n in range(4)]
    assert [p.wait(120) for p in procs] == [0, 0, 0, 0]
    rows = auth.load_tokens(s)
    assert len(rows) == 32 and sum(1 for r in rows if r["revoked_at"]) == 4
    # No temp file. The lock file of a store with no repo settings is next to it (auth.SIDE_LOCK), and stays.
    assert sorted(p.name for p in s.tokens_path.parent.iterdir()) == [auth.SIDE_LOCK, "tokens.yaml"]  # Only its lock file.
