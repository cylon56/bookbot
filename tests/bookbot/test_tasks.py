"""Named tasks: task.list and task.run, on a small repo made in a temporary folder."""

import pytest
import yaml

from bookbot import tasks  # noqa: F401 (registers the operations)
from bookbot.ops import OpError, call, operations, run

LONG = "i=0; while [ $i -lt 30 ]; do echo $i-$(printf 'x%.0s' $(seq 1 250)); i=$((i+1)); done"
BOOKS = {
    "books": {"main": {"main": "main.beancount", "ledger_dir": "ledger", "locks": "ledger/locks.beancount"}},
    "tasks": [
        {"id": "touch", "run": ["sh", "-c", "echo made > made.txt && echo wrote"], "help": "Write a file.", "writes": True},
        {"id": "hello", "run": ["sh", "-c", "echo hello"], "help": "Say hello."},
        {"id": "fail", "run": ["sh", "-c", "echo bad >&2; exit 3"], "help": "Fail."},
        {"id": "long", "run": ["sh", "-c", LONG], "help": "Print 30 long lines."},
        {"id": "slow", "run": ["sleep", "5"], "help": "Sleep.", "timeout": 1},
    ],
}


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "books.yaml").write_text(yaml.safe_dump(BOOKS))
    return tmp_path


def do(repo, name, **kw):
    return run("task.run", {"name": name, "root": str(repo), **kw})


def test_list_shows_each_task_with_its_help(repo):
    out = run("task.list", {"root": str(repo)})
    assert [t["id"] for t in out["tasks"]] == ["touch", "hello", "fail", "long", "slow"]
    assert {t["id"]: t["help"] for t in out["tasks"]}["hello"] == "Say hello."
    assert {t["id"]: t["writes"] for t in out["tasks"]} == {"touch": True, "hello": False, "fail": False, "long": False,
                                                              "slow": False}


def test_a_task_that_does_not_write_runs_in_a_dry_run(repo):
    out = do(repo, "hello")
    assert out["dry_run"] is True and out["ran"] is True and out["ok"] is True
    assert out["exit_code"] == 0 and out["tail"] == ["hello"]


def test_a_dry_run_of_a_writing_task_shows_the_command_and_runs_nothing(repo):
    out = do(repo, "touch")
    assert out["ran"] is False and out["ok"] is True and out["exit_code"] is None
    assert out["command"][0] == "sh" and not (repo / "made.txt").exists()


def test_a_real_run_of_a_writing_task_writes_from_the_repo_root(repo):
    out = do(repo, "touch", dry_run=False)
    assert out["ran"] is True and out["ok"] is True and out["tail"] == ["wrote"]
    assert (repo / "made.txt").read_text() == "made\n"


def test_a_failing_task_gives_the_exit_code_and_the_tail(repo):
    out = do(repo, "fail")
    assert out["ok"] is False and out["exit_code"] == 3 and out["tail"] == ["bad"]


def test_the_tail_keeps_20_lines_of_200_characters(repo):
    out = do(repo, "long")
    assert len(out["tail"]) == 20 and all(len(x) <= 200 for x in out["tail"])
    assert out["tail"][-1].startswith("29-")


def test_a_timeout_is_not_ok(repo):
    out = do(repo, "slow")
    assert out["ok"] is False and out["exit_code"] is None and "timeout after 1 s" in out["tail"][-1]


def test_an_unknown_task_names_the_tasks(repo):
    with pytest.raises(OpError, match=r"no task 'nope'. Tasks: touch, hello"):
        do(repo, "nope")


def test_task_run_is_a_write_operation_with_the_word_run():
    specs = {o.name: o for o in operations()}
    assert specs["task.run"].writes and specs["task.run"].confirm == "RUN"
    assert not specs["task.list"].writes


def test_the_api_surface_needs_the_word_for_a_real_run(repo):
    data = {"name": "touch", "dry_run": False, "root": str(repo)}
    with pytest.raises(OpError, match="send the word 'RUN'"):
        call("task.run", data, surface="api")
    with pytest.raises(OpError, match="send the word 'RUN'"):
        call("task.run", data, surface="ui", confirm="BOOK")
    assert not (repo / "made.txt").exists()
    assert call("task.run", data, surface="api", confirm="RUN")["ok"] is True
    assert (repo / "made.txt").exists()


def test_the_api_surface_runs_a_dry_run_without_the_word(repo):
    assert call("task.run", {"name": "touch", "root": str(repo)}, surface="api")["ran"] is False
