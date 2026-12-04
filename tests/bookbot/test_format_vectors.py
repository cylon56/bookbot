"""Frozen test vectors for two formats that other repos read: the run log text and the books snapshot JSON.

The expected values are literals, computed once with the code of 2026-12-02. Do not edit them to make a test
pass. A change of a format needs a decision, because other repos and old logs depend on it.
"""

import json

from bookbot import snapshot
from bookbot.config import load_books
from bookbot.pipeline import runner

RUN = {"id": "20261202-0600", "started": "2026-12-02T06:00:00", "trigger": "weekly", "status": "failed",
       "seconds": 12, "commit": "abc1234", "summary": "bank: it said \"no\"; Café"}
STEPS = [
    {"id": "bank", "name": "Bank", "status": "ok", "seconds": 3, "counts": {"new": 2}},
    {"id": "mail", "name": "Mail", "status": "failed", "seconds": 9, "counts": {}, "message": "timeout after 9 s"},
]

LOG_TEXT = '''
2026-12-02 custom "ingest-run" "20261202-0600"
  kind: "ingest-run"
  run: "20261202-0600"
  started: "2026-12-02T06:00:00"
  trigger: "weekly"
  status: "failed"
  seconds: "12"
  committed: "abc1234"
  summary: "bank: it said 'no'; Café"
2026-12-02 custom "ingest-step" "20261202-0600 bank"
  kind: "ingest-step"
  run: "20261202-0600"
  step: "bank"
  name: "Bank"
  status: "ok"
  seconds: "3"
  counts: "{'new': 2}"
2026-12-02 custom "ingest-step" "20261202-0600 mail"
  kind: "ingest-step"
  run: "20261202-0600"
  step: "mail"
  name: "Mail"
  status: "failed"
  seconds: "9"
  counts: "{}"
  message: "timeout after 9 s"
'''

BOOKS_YAML = """books:
  tiny:
    main: main.beancount
    ledger_dir: ledger
    locks: locks.beancount
"""

TINY = '''include "locks.beancount"
2024-01-01 open Assets:Bank USD
2024-01-01 open Income:Consulting
2024-01-03 * "Acme" "Work"
  Assets:Bank  100.00 USD
  Income:Consulting  -100.00 USD
2025-01-03 * "Acme" "More work"
  Assets:Bank  5.00 USD
    note: "meta"
  Income:Consulting  -5.00 USD
'''

LOCKS = '2024-12-31 custom "year-lock" "2024" "x"\n  version: "2"\n'

SNAPSHOT_JSON = '''{
 "tiny": {
  "closed_upto": 2024,
  "errors": 0,
  "years": {
   "2024": {
    "core": "f01ee108ef243cff",
    "count": 3,
    "full": "f01ee108ef243cff"
   },
   "2025": {
    "core": "02857b3cfd51b7c3",
    "count": 1,
    "full": "8271e5eafa579030"
   }
  }
 }
}
'''


def test_run_log_text_is_frozen():
    assert runner.log_entries(RUN, STEPS) == LOG_TEXT


def test_run_log_text_has_no_message_for_a_good_step():
    text = runner.log_entries(RUN, STEPS[:1])
    assert "message:" not in text
    assert text.count("custom \"ingest-step\"") == 1


def test_snapshot_json_of_a_tiny_ledger_is_frozen(tmp_path):
    (tmp_path / "books.yaml").write_text(BOOKS_YAML)
    (tmp_path / "ledger").mkdir()
    (tmp_path / "main.beancount").write_text(TINY)
    (tmp_path / "locks.beancount").write_text(LOCKS)
    snap = snapshot.take(load_books(tmp_path))
    assert json.dumps(snap, indent=1, sort_keys=True) + "\n" == SNAPSHOT_JSON
