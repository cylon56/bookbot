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


# The date, the amount, the currency and the accounts of a ledger line are never masked

WORDS = ["PASSWORD:", "1PASSWORD: ", "My Password :", "TOKEN TRANSIT", "TOKEN", "SECRET", "Bearer", "pwd=",
         "x-api-key:", "Authorization: Token", "Authorization: Basic"]
LINES = [  # Each form of a line that bookbot shows or writes, with a whole amount and a long one.
    ("2026-10-12  {}  ", "{n} JPY  -> Expenses:Hobbies"),
    ("2026-10-12 {} ", "refund {n} JPY -> Expenses:Hobbies"),
    ("2026-10-12 ! {}: ", "{n} JPY, Assets:Bank:Checking to Expenses:Hobbies"),
    ("Before: 2026-10-12  {}  ", "[Expenses:Hobbies {n} JPY; Assets:Bank:Checking -{n} JPY]"),
    ("2026-10-12  {}  ", "Expenses:Hobbies {n} JPY; Assets:Bank:Checking -{n} JPY"),
    ("Other category: 2026-10-12  {}  ", "{n} JPY  -> Expenses:Hobbies, Income:Other"),
    ("2026-10-12 {}: ", "38.99 USD and more"),
]


@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("number", ["38", "1234567890123", "1,234,567,890.12"])
def test_a_payee_never_masks_the_amount_the_date_or_the_account_of_its_line(word, line, number):
    head, tail = line[0].format(word), line[1].replace("{n}", number)
    out = redact(head + tail)
    assert out.endswith(tail), out
    assert "2026-10-12" in out
    assert redact(json.dumps([head + tail])).endswith(tail + '"]')
    assert redact(out) == out or redact(out).endswith(tail)


def test_an_account_or_a_currency_with_a_secret_word_in_its_name_stays():
    for text in ("Expenses:Token 1234567890123 JPY", "Expenses:Password:Manager 3.00 USD", "Assets:Crypto:Secret",
                 "2026-01-01 price TOKEN 1234567890.12 USD", "2026-01-01 balance Assets:Token  1234567890.12 USD",
                 '2026-01-01 * "PASSWORD:" "x"\n  Expenses:Token   1234567890.12 USD\n  Assets:Cash  -1.00 USD'):
        assert redact(text) == text and redact(json.dumps(text)) == json.dumps(text)


def test_the_date_of_the_next_line_stays():
    assert redact("note: the password:\n2026-10-12 SHOP") == "note: the password:\n2026-10-12 SHOP"


@pytest.mark.parametrize("secret", [GHP, PAT, SK, "password: hunter2", "pwd=1234", "token abcdefghijkl1234",
                                    "x-api-key: 12345", "https://me:hunter2@example.org/x", "api_key=12345"])
@pytest.mark.parametrize("line", LINES)
def test_a_secret_in_a_payee_is_still_masked_next_to_an_amount(secret, line):
    tail = line[1].replace("{n}", "1234567890123")
    out = redact(line[0].format(secret) + tail)
    assert out.endswith(tail) and "***" in out
    for part in (GHP, PAT, SK, "hunter2", "1234 ", "abcdefghijkl1234", " 12345", "=12345"):
        assert part not in out.removesuffix(tail)


@pytest.mark.parametrize("text, expected", [
    ("password: 1234", "password: ***"), ("password: 1234 next", "password: *** next"),
    ("password:12.00", "password:***"), ("password:Assets:Secret", "password:***"),
])
def test_a_number_out_of_a_ledger_line_is_still_a_secret(text, expected):
    assert redact(text) == expected
