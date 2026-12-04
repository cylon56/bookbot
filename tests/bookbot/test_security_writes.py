"""Whole-file writes go through a temp file with a random name and a replace. A failed write leaves the old file."""

import json
import os
import stat

import pytest
from pydantic import BaseModel

from bookbot import generated, ops
from bookbot.periods import month_lock
from bookbot.pipeline import runner, status
from bookbot.pipeline.sources import Pipeline
from bookbot.write.guard import FileBackup


@pytest.fixture
def broken_replace(monkeypatch):
    """The replace fails: as when the disk is full or the process stops between the two steps."""

    def fail(src, dst):
        raise OSError("no replace")

    monkeypatch.setattr(generated.os, "replace", fail)


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_out_does_not_follow_a_symlink_and_has_no_name_to_guess(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    out = tmp_path / "out" / "result.json"
    out.parent.mkdir()
    out.symlink_to(victim)
    # The old temp name was <file>.<pid>.tmp. A link with that name must not be written through.
    guess = out.with_name(f"{out.name}.{os.getpid()}.tmp")
    guess.symlink_to(victim)
    ops.write_out(str(out), '{"ok": true}')
    assert victim.read_text() == "keep me"
    assert not out.is_symlink() and out.read_text() == '{"ok": true}\n'
    assert names(out.parent) == ["result.json", guess.name]  # No temp file stays.


def test_the_out_option_of_the_command_line(tmp_path, capsys):
    class In(BaseModel):
        pass

    class Out(BaseModel):
        ok: bool

    reg: dict = {}

    @ops.op("x.read", In, Out, registry=reg)
    def read(inp: In) -> Out:
        """Read."""
        return Out(ok=True)

    target = tmp_path / "deep" / "r.json"
    assert ops.cli(["x.read", "--out", str(target)], reg) == 0
    assert json.loads(target.read_text()) == {"ok": True} and names(target.parent) == ["r.json"]


def restore_old(path):
    backup = FileBackup([path])  # It holds "old".
    path.write_text("changed")
    backup.restore()


RUN = {"id": "r1", "started": "2030-01-02T03:04:05", "trigger": "cli", "status": "ok"}


@pytest.mark.parametrize("write", [lambda p: ops.write_out(str(p), "new"), lambda p: runner.write_log(p, RUN, [], 5), restore_old],
                         ids=["out", "run log", "restore"])
def test_a_failed_write_keeps_a_whole_file_and_leaves_no_temp_file(tmp_path, broken_replace, write):
    target = tmp_path / "f.txt"
    target.write_text("old\n")
    with pytest.raises(OSError, match="no replace"):
        write(target)
    assert names(tmp_path) == ["f.txt"]
    assert target.read_text() in ("old\n", "changed")  # The file before the write, whole. Never half of the new one.


def test_the_backup_restores_in_one_step(tmp_path):
    a, gone = tmp_path / "a.beancount", tmp_path / "new.beancount"
    a.write_text("A\n")
    os.chmod(a, 0o600)
    backup = FileBackup([a, gone])
    a.write_text("changed")
    gone.write_text("made by the write")
    backup.restore()
    assert a.read_text() == "A\n" and not gone.exists()
    assert stat.S_IMODE(a.stat().st_mode) == 0o600 and names(tmp_path) == ["a.beancount"]


def test_the_run_log_and_the_status_file(tmp_path):
    (tmp_path / "books.yaml").write_text("books: {}\n")
    p = Pipeline.model_validate({"pipeline": {"log": "log/runs.beancount"}, "steps": [{"id": "a", "run": ["true"]}]})
    report = runner.run(tmp_path, p, runner.Options(checks=False), sh=lambda *a, **k: (0, ""), say=lambda line: None)
    assert report.ok
    assert names(tmp_path / "log") == ["runs.beancount"]
    assert 'custom "ingest-run"' in (tmp_path / "log" / "runs.beancount").read_text()
    state = status.state_dir(p, tmp_path)
    assert json.loads((state / "status.json").read_text())["running"] is False
    assert not [n for n in names(state) if n.endswith(".tmp")]


def test_the_status_file_is_never_half_written(tmp_path, broken_replace):
    state = runner._State(tmp_path, {"run": "r1"})
    (tmp_path / "status.json").write_text('{"run": "r0"}')
    with pytest.raises(OSError):
        state.write(phase="x")
    assert json.loads((tmp_path / "status.json").read_text()) == {"run": "r0"} and names(tmp_path) == ["status.json"]


def test_the_month_lock_writes_its_fingerprint_file_in_one_step(tmp_path, capsys):
    ledger = tmp_path / "main.beancount"
    ledger.write_text('2030-01-01 open Assets:Bank\n2030-01-01 open Income:Work\n'
                      '2030-01-05 * "Pay"\n  Assets:Bank  10 USD\n  Income:Work\n')
    prints = tmp_path / "locks"
    assert month_lock.main([str(ledger), "2030-01", "--prints-dir", str(prints)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert names(prints) == ["2030-01.txt"] and out["prints_file"].endswith("2030-01.txt")
    assert len((prints / "2030-01.txt").read_text().splitlines()) == out["count"] > 0


def test_the_log_of_a_background_run_is_private(tmp_path):
    p = Pipeline.model_validate({"pipeline": {"command": ["sh", "-c", "echo out"]}, "steps": [{"id": "a", "run": ["true"]}]})
    log = tmp_path / ".ingest" / "last-run.log"
    log.parent.mkdir()
    log.write_text("an old run")
    os.chmod(log, 0o644)
    os.waitpid(status.start(p, tmp_path, "cli"), 0)
    assert log.read_text() == "out\n" and stat.S_IMODE(log.stat().st_mode) == 0o600
