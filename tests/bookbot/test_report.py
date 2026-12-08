"""The determinism report: the share of imported lines that a rule posted with no person."""

from collections import Counter
from pathlib import Path

import pytest
from beancount.parser import parser

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.config import Book, Provenance
from bookbot.report import classify, determinism, share
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"  # The shared fixtures of the tests.
FIXTURE = FIXTURES / "bookbot_repo"
BOOK = Book(id="b", main="m", ledger_dir="l", locks="k",
            provenance=Provenance(decided_rules=["owner"], learned_rules=["history"], decision_keys=["decision"]))
TEXT = """
2025-01-05 * "A" ""
  rule: "software"
  Expenses:X  1 USD
  Assets:Y   -1 USD
2025-01-06 * "B" ""
  rule: "history"
  Expenses:X  1 USD
  Assets:Y   -1 USD
2025-01-07 * "C" ""
  rule: "owner"
  Expenses:X  1 USD
  Assets:Y   -1 USD
2025-02-01 * "D" ""
  rule: "software"
  decision: "Owner: business"
  Expenses:X  1 USD
  Assets:Y   -1 USD
2025-02-02 ! "E" ""
  rule: "software"
  Expenses:X  1 USD
  Assets:Y   -1 USD
2025-02-03 * "F" "an invoice"
  Expenses:X  1 USD
  Assets:Y   -1 USD
2024-12-31 * "G" "another year"
  rule: "software"
  Expenses:X  1 USD
  Assets:Y   -1 USD
"""


def test_classify_and_count_by_month():
    entries, errors, _ = parser.parse_string(TEXT)
    assert not errors
    assert [classify(e, BOOK) for e in entries] == ["rule", "rule", "learned", "decided", "decided", "waiting", "other"]  # Sorted by date.
    months = determinism(entries, BOOK, 2025)
    assert months == {"2025-01": Counter(rule=1, learned=1, decided=1), "2025-02": Counter(decided=1, waiting=1, other=1)}
    assert share(months["2025-01"]) == 0.667 and share(months["2025-02"]) == 0.0
    assert share(Counter(other=5)) is None  # No imported line: no share.


def test_the_report_operation_on_a_repo(tmp_path):
    load_operations(tmp_path)
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    out = ops.run("report.determinism", {"root": str(repo), "year": 2025})
    assert out["ok"] and [r["book"] for r in out["totals"]] == ["biz", "home"]
    assert all(r["share"] is None and r["other"] > 0 for r in out["totals"])  # The fixture has no rule metadata.
    with pytest.raises(ops.OpError, match="no book zz"):
        ops.run("report.determinism", {"root": str(repo), "books": ["zz"]})


def test_schedule_render_gives_each_scheduler_file(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "no-bin"))  # No uv on the PATH: the command stays as it is.
    load_operations(tmp_path)
    repo = copy_repo(FIXTURE, tmp_path / "repo")
    (repo / "sources.yaml").write_text("pipeline: {run_at: '07:15'}\nsteps:\n  - {id: a, run: [x]}\n")
    out = ops.run("schedule.render", {"root": str(repo), "workdir": "/srv/books", "utc_offset": 6})
    assert out["crontab"].splitlines()[1].startswith("15 7 * * * cd /srv/books && uv run bookbot pipeline.execute")
    assert "<integer>7</integer>" in out["launchd"] and 'cron: "15 13 * * 1"' in out["github_actions"]
    assert "REFRESH RESULT:" in out["routine_prompt"]
