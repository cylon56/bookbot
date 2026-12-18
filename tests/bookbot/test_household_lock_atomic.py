"""`bookbot mcp lock-household` when a run stops in the middle: a failure at each write, and a crash at each
write. At no point is there a lock that --unlock cannot take away, and a run that fails leaves both files as they
were."""

import json
import os
import tempfile
from pathlib import Path

import pytest

from bookbot import platform
from bookbot.mcp import household, setup
from bookbot.mcp.cli import main as mcp_cli
from bookbot.starter import init

OLD_DENY = ["Bash", "PowerShell", "Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch", "EnterWorktree"]
NEW_DENY = ["Artifact", "SendUserFile", "RemoteTrigger", "SendMessage", "PushNotification"]
NEW_READ = ("books_list", "snapshot_check")
OWN = {"permissions": {"deny": ["Read(.env)", "Bash"], "allow": ["mcp__books__whoami"]}, "model": "x"}


class Crash(BaseException):
    """The process ends here: nothing after it runs (no except, no finally: see crash_at)."""


def repo_of(tmp_path, settings: dict | None) -> Path:
    root = tmp_path / "b"
    root.mkdir()
    (root / "books.yaml").write_text("books: {}\n", encoding="utf-8", newline="\n")
    if settings is not None:
        (root / ".claude").mkdir()
        (root / household.SETTINGS).write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8", newline="\n")
    return root


def files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def bytes_of(root: Path) -> tuple[bytes | None, bytes | None]:
    return tuple((root / rel).read_bytes() if (root / rel).exists() else None  # type: ignore[return-value]
                 for rel in (household.SETTINGS, household.RECORD))


# Each system call that a run writes with. A test stops the run before (or right after) the n-th one.
CALLS = ((os, "open"), (tempfile, "mkstemp"), (os, "fsync"), (os, "chmod"), (os, "replace"), (os, "unlink"),
         (Path, "unlink"))


class Stop:
    """Count the calls of CALLS, and raise at the n-th: before it runs, or after it."""

    def __init__(self, monkeypatch, at: int, error: BaseException, *, after: bool = False, once: bool = True):
        self.n, self.at, self.error, self.after, self.once, self.names = 0, at, error, after, once, []
        for owner, name in CALLS:
            monkeypatch.setattr(owner, name, self.wrap(name, getattr(owner, name)))

    def wrap(self, name, real):
        def call(*args, **kwargs):
            self.n += 1
            self.names.append(name)
            hit = self.n == self.at or (not self.once and 0 < self.at < self.n)
            if hit and not self.after:
                raise self.error
            out = real(*args, **kwargs)
            if hit:
                raise self.error
            return out
        return call


def count_calls(tmp_path, settings, before_run, **kw) -> list[str]:
    """The names of the calls of one whole run."""
    folder = tmp_path / "count"
    folder.mkdir()
    root = repo_of(folder, settings)
    before_run(root)
    with pytest.MonkeyPatch.context() as m:
        stop = Stop(m, 0, OSError())
        household.run(root, dry_run=False, **kw)
    return stop.names


def nothing(root: Path) -> None:
    pass


def lock(root: Path) -> None:
    household.run(root, dry_run=False)


def old_lock(root: Path) -> None:
    """The lock of bookbot 0.6.0: the eight tools, with no tool of NEW_DENY and NEW_READ."""
    with pytest.MonkeyPatch.context() as m:
        m.setattr(household, "DENY", tuple(OLD_DENY))
        m.setattr(household, "READ_TOOLS", tuple(t for t in household.READ_TOOLS if t not in NEW_READ))
        household.run(root, dry_run=False)


CASES = {  # name -> (the settings of the owner, what ran before, the arguments of the run that stops)
    "lock": (OWN, nothing, {}),
    "lock with no settings file": (None, nothing, {}),
    "lock over a lock of 0.6.0": (OWN, old_lock, {}),
    "unlock": (OWN, lock, {"unlock": True}),
    "unlock that removes the file": (None, lock, {"unlock": True}),
}


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_failure_at_any_write_puts_both_files_back(tmp_path, case, after):
    settings, before_run, kw = CASES[case]
    names = count_calls(tmp_path, settings, before_run, **kw)
    assert names.count("replace") >= (1 if kw else 2), names  # The test sees the writes.
    for at in range(1, len(names) + 1):
        folder = tmp_path / f"{at}"
        folder.mkdir()
        root = repo_of(folder, settings)
        first = bytes_of(root)
        before_run(root)
        before = bytes_of(root)
        there = set(files(root))
        with pytest.MonkeyPatch.context() as m:
            Stop(m, at, OSError(28, "No space left on device"), after=after)
            try:
                household.run(root, dry_run=False, **kw)
                ended = True  # A clean-up call failed, and the run went on.
            except setup.SetupError as e:
                ended = False
                assert "No space left" in str(e) and "Nothing was changed" in str(e)
        if not ended:
            assert bytes_of(root) == before, (case, at, names[at - 1])
            if not after:  # No half-made copy stays (a call that worked and then failed may leave its own file).
                assert set(files(root)) == there, (case, at, names[at - 1])
        household.run(root, unlock=True, dry_run=False)
        assert bytes_of(root) == first, (case, at, names[at - 1])


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_crash_at_any_write_leaves_a_lock_that_unlock_takes_away(tmp_path, case, after):
    """The process is gone: each later call of the run fails too, so nothing is put back."""
    settings, before_run, kw = CASES[case]
    names = count_calls(tmp_path, settings, before_run, **kw)
    for at in range(1, len(names) + 1):
        folder = tmp_path / f"{at}"
        folder.mkdir()
        root = repo_of(folder, settings)
        first = bytes_of(root)
        before_run(root)
        with pytest.MonkeyPatch.context() as m:
            Stop(m, at, Crash(), after=after, once=False)
            with pytest.raises(Crash):
                household.run(root, dry_run=False, **kw)
        now, record = bytes_of(root)
        if now is not None:
            json.loads(now)  # Never half a file.
            added = set(json.loads(now).get("permissions", {}).get("deny", [])) - {"Read(.env)", "Bash"}
            assert record is not None or not added, (case, at, names[at - 1])  # A lock that is on has its record.
        household.run(root, unlock=True, dry_run=False)
        assert bytes_of(root) == first, (case, at, names[at - 1])


def test_the_record_is_written_before_the_settings(tmp_path, monkeypatch):
    root = repo_of(tmp_path, OWN)
    order = []
    real = platform.replace
    monkeypatch.setattr(platform, "replace", lambda tmp, target, **kw: (order.append(Path(target).name),
                                                                        real(tmp, target, **kw)))
    household.run(root, dry_run=False)
    assert order == ["bookbot-household-lock.json", "settings.json"]


def test_a_crash_after_the_record_then_a_second_lock_then_unlock(tmp_path):
    root = repo_of(tmp_path, OWN)
    first = bytes_of(root)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(setup, "_write", lambda *a: (_ for _ in ()).throw(Crash()))
        m.setattr(household._Before, "put_back", lambda self: None)
        with pytest.raises(Crash):
            household.run(root, dry_run=False)
    assert bytes_of(root)[0] == first[0] and bytes_of(root)[1] is not None
    household.run(root, dry_run=False)
    household.run(root, unlock=True, dry_run=False)
    assert bytes_of(root) == first


def test_when_the_files_cannot_be_put_back_the_error_names_unlock_and_the_record_stays(tmp_path, monkeypatch, capsys):
    root = repo_of(tmp_path, OWN)
    household.run(root, dry_run=False)
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(OSError("denied")))
    monkeypatch.setattr(household, "replace_bytes", lambda *a: (_ for _ in ()).throw(OSError("denied too")))
    assert mcp_cli(["lock-household", "--unlock", "--root", str(root), "--no-dry-run"]) == 2
    text = capsys.readouterr().out
    assert "could not be put back" in text and "--unlock --no-dry-run" in text
    assert (root / household.RECORD).is_file()


def test_a_failed_run_exits_2_and_says_that_nothing_changed(tmp_path, monkeypatch, capsys):
    root = repo_of(tmp_path, OWN)
    before = files(root)
    monkeypatch.setattr(setup._platform, "replace", lambda *a, **k: (_ for _ in ()).throw(PermissionError("in use")))
    assert mcp_cli(["lock-household", "--root", str(root), "--no-dry-run", "--json"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "in use" in out["error"] and "Nothing was changed" in out["error"]
    assert files(root) == before


def test_the_mode_of_the_settings_stays_after_a_failed_unlock(tmp_path, monkeypatch):
    root = repo_of(tmp_path, OWN)
    household.run(root, dry_run=False)
    (root / household.SETTINGS).chmod(0o600)
    before = bytes_of(root)
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(OSError("denied")))
    with pytest.raises(setup.SetupError, match="Nothing was changed"):
        household.run(root, unlock=True, dry_run=False)
    assert bytes_of(root) == before
    assert os.name == "nt" or (root / household.SETTINGS).stat().st_mode & 0o777 == 0o600  # Windows has no such modes.


# A lock of an older bookbot


def test_locking_again_adds_the_new_rules_and_unlock_gives_back_the_first_settings(tmp_path):
    root = tmp_path / "books"
    assert init(root, year=2026, household=True)["ok"]
    first = bytes_of(root)
    old_lock(root)
    old = json.loads((root / household.RECORD).read_text(encoding="utf-8"))
    assert old["deny"] == OLD_DENY
    out = household.run(root, dry_run=False)
    deny = json.loads((root / household.SETTINGS).read_text(encoding="utf-8"))["permissions"]["deny"]
    assert out["changed"] and deny[-len(NEW_DENY):] == NEW_DENY and set(OLD_DENY) <= set(deny)
    record = json.loads((root / household.RECORD).read_text(encoding="utf-8"))
    assert record["deny"] == OLD_DENY + NEW_DENY and record["allow"][:len(old["allow"])] == old["allow"]
    assert {k: record[k] for k in ("schema", "permissions", "file")} == {k: old[k] for k in ("schema", "permissions",
                                                                                           "file")}
    assert household.run(root, dry_run=False)["changed"] is False
    household.run(root, unlock=True, dry_run=False)
    assert bytes_of(root) == first


# A file that a Windows editor saved


def test_settings_and_a_record_with_a_bom_are_read_and_written_without_one(tmp_path):
    root = repo_of(tmp_path, OWN)
    plain = bytes_of(root)[0]
    path, record = root / household.SETTINGS, root / household.RECORD
    path.write_bytes(b"\xef\xbb\xbf" + plain)
    household.run(root, dry_run=False)
    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    record.write_bytes(b"\xef\xbb\xbf" + record.read_bytes())
    household.run(root, unlock=True, dry_run=False)
    assert bytes_of(root) == (plain, None)
