"""Names that a repo may set in books.yaml `names`. The defaults are fixed: a repo in use has them."""

import pytest

from bookbot.config import Names, names_of
from bookbot.pipeline import runner
from bookbot.write import lock

BOOKS_YAML = """names:
  lock_dir: .state
  lock_file: my.lock
  result_prefix: "RUN RESULT:"
books:
  tiny:
    main: main.beancount
    ledger_dir: ledger
    locks: locks.beancount
"""


def test_the_defaults_are_the_present_values():
    n = Names()
    assert (n.lock_dir, n.lock_file) == (".ingest", "ledger.lock")
    assert n.result_prefix == "REFRESH RESULT:"
    assert n.snapshot_file == "tests/snapshots/books.json"
    assert lock.HELD_ENV == "BOOKBOT_LEDGER_LOCK_HELD" and n.held_env_legacy == []


def test_a_folder_without_books_yaml_gets_the_defaults(tmp_path):
    assert names_of(tmp_path) == Names()
    with lock.ledger_lock(tmp_path, purpose="t"):
        assert (tmp_path / ".ingest" / "ledger.lock").is_file()


def test_the_result_line_default_is_byte_equal():
    assert runner.result_line({}, "", "abc1234", []) == "REFRESH RESULT: OK. Commit abc1234."
    assert runner.result_line({"bank": "boom"}, "", "", ["mail"]) == "REFRESH RESULT: FAILED. bank: boom. 1 skipped: mail. Not committed."


def test_a_repo_can_set_its_names(tmp_path):
    (tmp_path / "books.yaml").write_text(BOOKS_YAML)
    n = names_of(tmp_path)
    assert (n.lock_dir, n.lock_file, n.result_prefix) == (".state", "my.lock", "RUN RESULT:")
    with lock.ledger_lock(tmp_path, purpose="t"):
        assert (tmp_path / ".state" / "my.lock").is_file()
    assert not (tmp_path / ".ingest").exists()
    assert runner.result_line({}, "", "", [], n.result_prefix) == "RUN RESULT: OK. Not committed."


@pytest.mark.parametrize("name", [lock.HELD_ENV, lock.GENERIC_HELD_ENV])
def test_the_lock_is_not_taken_again_when_a_parent_holds_it(tmp_path, monkeypatch, name):
    monkeypatch.delenv(lock.HELD_ENV, raising=False)
    monkeypatch.delenv(lock.GENERIC_HELD_ENV, raising=False)
    assert not lock.held()
    monkeypatch.setenv(name, "1")
    assert lock.held()
    with lock.ledger_lock(tmp_path):
        assert not (tmp_path / ".ingest").exists()
