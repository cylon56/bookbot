"""redact: token shapes with no keyword near them. All secrets here are invented."""

import base64
import json
import secrets

import pytest

from bookbot.mcp import auth
from bookbot.pipeline import runner
from bookbot.pipeline.sources import Pipeline
from bookbot.security import mask_credentials, redact

GHP = "ghp_" + "a1B2c3D4e5" * 3 + "F6g7H8"
PAT = "github_pat_" + "11ABCDEFG0" + "x" * 12 + "_" + "Y9" * 29
SK = "sk-" + "proj-" + "Ab3" * 12
SECRETS = [GHP, GHP.replace("ghp_", "ghs_"), PAT, SK, "sk-ant-api03-" + "Zz9_-" * 8]


@pytest.mark.parametrize("secret", SECRETS)
@pytest.mark.parametrize("frame", ["{}", "error: {} was refused", "fatal: https://example.org said {}.", '{{"alerts": ["{}"]}}'])
def test_a_token_with_a_known_shape_is_masked(secret, frame):
    text = frame.format(secret)
    for fn in (redact, mask_credentials):
        out = fn(text)
        assert secret not in out and "***" in out


def test_a_token_of_the_mcp_server_is_masked(tmp_path):
    s = auth.McpSettings(prefix="books", tokens_path=tmp_path / "t.yaml", audit_db=tmp_path / "a.db", owner="o")
    for _ in range(20):
        _, token = auth.mint(s, "laptop")
        out = redact(f"connect failed with {token}: 401")
        assert out == "connect failed with ***: 401"
    other = "x9_" + secrets.token_hex(4) + "_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    assert redact(other) == "***"  # Any prefix.


@pytest.mark.parametrize(("text", "expected"), [
    ("pwd: x", "pwd: ***"),
    ("PWD=hunter2 next", "PWD=*** next"),
    ("passwd = a,b", "passwd = ***,b"),
    ('{"note": "password: abc"}', '{"note": "password: ***"}'),
    ("passphrase:s3cret;", "passphrase:***;"),
])
def test_a_short_password_is_masked(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize("text", [
    "commit 3f2a9c1d4b5e6f708192a3b4c5d6e7f8091a2b3c on main",
    "the task-list has 20 items and a risk-free-rate-of-return-value",
    "books_2026_summary_of_the_month_of_november_for_the_owner",
    "run 20300101-010101: ok. 3 new, 0 failed",
    "ask-me-anything-about-the-long-file-name.txt",
    "the password of the account is not in this file",
    "cwd: /home/me/books",
    "ghp_short and sk-short stay",
    '{"counts": {"new": 3}, "skipped": false}',
])
def test_plain_text_stays(text):
    assert redact(text) == text and mask_credentials(text) == text


def test_redacted_json_is_still_json():
    data = {"alerts": [f"refused {GHP}", "pwd: x"], "token": SK, "n": 1}
    out = json.loads(redact(json.dumps(data)))
    assert out["n"] == 1 and GHP not in json.dumps(out) and SK not in json.dumps(out)


def test_the_docstrings_say_best_effort():
    import bookbot.security as security

    assert "Best effort" in security.__doc__ and "Best effort" in redact.__doc__


def test_the_run_log_and_the_commit_message_get_the_filter(tmp_path):
    """A step that prints a token in its alert and in the name of a count: neither the log nor the commit has it."""
    (tmp_path / "books.yaml").write_text("books: {}\n")
    (tmp_path / "a.txt").write_text("x")
    step_out = json.dumps({"alerts": [f"login refused for {GHP}"], f"key {SK}": 2})
    calls = []

    def sh(cmd, root, timeout=0, group=False):
        calls.append(cmd)
        if cmd[:2] == ["git", "commit"]:
            return 0, ""
        if cmd[:2] == ["git", "rev-parse"]:
            return 0, "abc1234"
        return 0, step_out if cmd == ["step"] else ""

    p = Pipeline.model_validate({"pipeline": {"log": "runs.beancount", "writes": ["a.txt"]},
                                 "steps": [{"id": "a", "run": ["step"], "writes": ["a.txt"]}]})
    import subprocess
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    report = runner.run(tmp_path, p, runner.Options(checks=False, commit=True), sh=sh, say=lambda line: None)
    log = (tmp_path / "runs.beancount").read_text()
    message = next(c for c in calls if c[:2] == ["git", "commit"])[-1]
    assert report.commit == "abc1234" and "key ***" in message
    for text in (log, message, json.dumps(report.alerts)):
        assert GHP not in text and SK not in text
