"""The ledger lock: one thread at a time, and the env names of a parent that holds it."""

import os
import threading

import pytest

from bookbot.pipeline import runner
from bookbot.pipeline.sources import Pipeline
from bookbot.write import lock
from bookbot.write.lock import LedgerBusy, ledger_lock

OLD = "MYREPO_LEDGER_LOCK_HELD"
BOOKS = f"names:\n  held_env_legacy: [{OLD}]\nbooks: {{}}\n"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv(lock.HELD_ENV, raising=False)
    monkeypatch.delenv(OLD, raising=False)


def in_thread(fn):
    box = {}

    def work():
        try:
            box["value"] = fn()
        except BaseException as e:
            box["error"] = e

    t = threading.Thread(target=work)
    t.start()
    t.join(20)
    assert not t.is_alive()
    return box


def take(root, wait=0.0):
    with ledger_lock(root, wait=wait, purpose="second"):
        return "got"


def test_a_second_thread_does_not_get_the_lock(tmp_path):
    with ledger_lock(tmp_path, purpose="first"):
        with ledger_lock(tmp_path):  # The same thread: re-entrant.
            pass
        box = in_thread(lambda: take(tmp_path))
        assert isinstance(box.get("error"), LedgerBusy) and "first" in str(box["error"])
        box = in_thread(lambda: take(tmp_path, wait=0.3))  # It waits, then gives up.
        assert isinstance(box.get("error"), LedgerBusy)
    assert in_thread(lambda: take(tmp_path)) == {"value": "got"}  # Free again.
    assert take(tmp_path) == "got"


def test_a_second_thread_gets_the_lock_when_the_first_lets_go(tmp_path):
    entered, release = threading.Event(), threading.Event()

    def first():
        with ledger_lock(tmp_path, purpose="first"):
            entered.set()
            release.wait(10)

    t = threading.Thread(target=first)
    t.start()
    assert entered.wait(10)
    threading.Timer(0.3, release.set).start()
    assert take(tmp_path, wait=10) == "got"
    t.join(10)


def test_two_threads_never_write_at_the_same_time(tmp_path):
    inside, most, guard = [0], [0], threading.Lock()

    def work():
        for _ in range(20):
            with ledger_lock(tmp_path, wait=20):
                with guard:
                    inside[0] += 1
                    most[0] = max(most[0], inside[0])
                with guard:
                    inside[0] -= 1

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert most[0] == 1


def test_the_library_knows_one_env_name():
    assert lock.HELD_ENV == lock.GENERIC_HELD_ENV == "BOOKBOT_LEDGER_LOCK_HELD"
    assert lock.held_names() == ["BOOKBOT_LEDGER_LOCK_HELD"]
    import re
    assert set(re.findall(r"\w+_LEDGER_LOCK_HELD", open(lock.__file__, encoding="utf-8").read())) == {"BOOKBOT_LEDGER_LOCK_HELD"}


def test_a_repo_can_name_an_older_env_variable(tmp_path, monkeypatch):
    plain = tmp_path / "plain"
    plain.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "books.yaml").write_text(BOOKS, encoding="utf-8", newline="\n")
    assert lock.held_names(repo) == [lock.HELD_ENV, OLD] and lock.held_names(plain) == [lock.HELD_ENV]
    monkeypatch.setenv(OLD, "1")  # A parent that runs older code holds the lock.
    assert lock.held(repo) and not lock.held(plain) and not lock.held()
    with ledger_lock(repo):
        assert not (repo / ".ingest").exists()  # Not taken again.
    with ledger_lock(plain):
        assert (plain / ".ingest" / "ledger.lock").is_file()  # The old name means nothing in another repo.


def test_a_run_sets_each_name_for_its_steps_and_takes_them_away(tmp_path):
    (tmp_path / "books.yaml").write_text(BOOKS, encoding="utf-8", newline="\n")
    seen = {}

    def sh(cmd, root, timeout=0, group=False):
        seen.update({name: os.environ.get(name) for name in (lock.HELD_ENV, OLD)})
        return 0, ""

    p = Pipeline.model_validate({"steps": [{"id": "a", "run": ["true"]}]})
    runner.run(tmp_path, p, runner.Options(checks=False), sh=sh, say=lambda line: None, sleep=lambda s: None)
    assert seen == {lock.HELD_ENV: "1", OLD: "1"}
    assert lock.HELD_ENV not in os.environ and OLD not in os.environ
