"""Tests of the generic helpers in bookbot (bean, generated, dates, fava.guard)."""

import datetime as dt
from types import SimpleNamespace

from bookbot.bean import quote
from bookbot.dates import book_date, book_timestamp
from bookbot.fava.guard import check, hostname
from bookbot.generated import write_generated


def test_quote_escapes():
    assert quote('a"b\\c') == '"a\\"b\\\\c"'
    assert quote('a"b\nc', apostrophe=True, oneline=True) == "\"a'b c\""
    assert quote(5) == '"5"'


def test_write_generated(tmp_path):
    p = tmp_path / "sub" / "x.txt"
    assert write_generated(p, "a", dry_run=True) is True
    assert not p.exists()
    assert write_generated(p, "a") is True
    assert write_generated(p, "a") is False
    assert write_generated(p, "b") is True
    assert p.read_text(encoding="utf-8") == "b"
    assert [f.name for f in p.parent.iterdir()] == ["x.txt"]


def test_dates_take_a_time_zone():
    day = dt.date(2025, 1, 1)
    stamp = book_timestamp(day, "Europe/Berlin")
    assert stamp == 1735686000  # 2024-12-31 23:00 UTC.
    assert book_date(stamp, "Europe/Berlin") == day
    assert book_date(stamp + 12 * 3600, "Asia/Tokyo") == day  # 11:00 UTC is 20:00 in Tokyo.
    assert book_date(stamp + 18 * 3600, "Asia/Tokyo") == dt.date(2025, 1, 2)  # 17:00 UTC is the next day in Tokyo.


def test_guard():
    assert hostname("[::1]:8080") == "[::1]"
    assert hostname("localhost:5000") == "localhost"
    get = SimpleNamespace(host="127.0.0.1:5000", headers={})
    assert check(get, False) is None
    assert check(SimpleNamespace(host="evil.example", headers={}), False) == "bad host"
    post = SimpleNamespace(host="localhost:5000", headers={"X-A": "1", "Origin": "http://localhost:5000",
                                                           "Content-Type": "application/json; charset=utf-8"})
    assert check(post, True) is None
    assert check(post, True, "X-A", "1") is None
    assert check(post, True, "X-A", "2") == "missing header"


def test_the_guard_needs_json_for_each_caller_also_with_a_custom_header():
    """The downstream trial: a repo extension that passed its own header (X-Ingest: run) and sent no body got a 403
    in 0.4. The rule is for each caller of guard.check, as the CHANGELOG says. The fix: send JSON."""
    headers = {"X-Ingest": "run", "Origin": "http://127.0.0.1:5000"}
    old = SimpleNamespace(host="127.0.0.1:5000", headers=headers)
    assert check(old, True, "X-Ingest", "run") == "the body must be JSON (Content-Type: application/json)"
    new = SimpleNamespace(host="127.0.0.1:5000", headers={**headers, "Content-Type": "application/json"})
    assert check(new, True, "X-Ingest", "run") is None
