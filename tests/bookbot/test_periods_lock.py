"""periods.lock writes the year and month locks that the plugins check; periods.list shows them.
snapshot.write is the operation of `python -m bookbot.snapshot --write`. Both are for the command line only."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from beancount import loader

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.config import _load
from bookbot.ops import OpError
from bookbot.testing import copy_repo

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bookbot_repo"
BEAN_CHECK = Path(sys.executable).parent / "bean-check"


@pytest.fixture
def repo(tmp_path):
    root = copy_repo(FIXTURE, tmp_path / "repo")
    (root / ".git").mkdir()  # The search for books.yaml stops here.
    load_operations(root)
    return root


def lock(repo, **data):
    return ops.run("periods.lock", {"root": str(repo), "book": "home", "on": "2026-02-01", **data})


def bean_check(main: Path) -> subprocess.CompletedProcess:
    return subprocess.run([str(BEAN_CHECK), str(main)], capture_output=True, text=True, timeout=120, check=False)


def errors(main: Path) -> list[str]:
    return [str(e.message) for e in loader.load_file(str(main))[1]]


def check_all(repo) -> dict:
    return ops.run("check.all", {"root": str(repo), "commands": False})


def test_a_dry_run_shows_the_lock_and_writes_nothing(repo):
    locks = repo / "home/ledger/locks.beancount"
    before = locks.read_text()
    out = lock(repo, period="2025", reason="Return filed")
    assert out["ok"] and out["dry_run"] and not out["written"]
    assert out["entries"] == 9 and out["text"].startswith('2025-12-31 custom "year-lock" "2025" "')
    assert locks.read_text() == before and not (repo / "home/ledger/locks/2025.txt").exists()
    assert not (repo / ".ingest").exists()  # A dry run takes no lock.


def test_lock_then_bean_check_passes(repo):
    out = lock(repo, period="2025", reason="Return filed", dry_run=False)
    assert out["written"] and out["prints_file"] == "home/ledger/locks/2025.txt"
    text = (repo / "home/ledger/locks.beancount").read_text()
    assert out["text"] in text and 'reason: "Return filed"' in text and 'locked_on: "2026-02-01"' in text
    done = bean_check(repo / "home/main.beancount")
    assert done.returncode == 0, done.stdout + done.stderr
    assert check_all(repo)["ok"]
    rows = ops.run("periods.list", {"root": str(repo), "book": "home"})["locks"]
    assert [(r["period"], r["holds"], r["entries"], r["reason"]) for r in rows] == [
        ("2024", True, 16, "Synthetic fixture"), ("2025", True, 9, "Return filed")]


def test_a_changed_locked_entry_fails_the_check_and_names_it(repo):
    lock(repo, period="2025", dry_run=False)
    year = repo / "home/ledger/2025.beancount"
    text = year.read_text()
    assert "Sample Landlord" in text
    year.write_text(text.replace("Sample Landlord", "Other Landlord", 1))
    done = bean_check(repo / "home/main.beancount")
    assert done.returncode != 0
    assert "Year 2025 is locked" in done.stdout + done.stderr
    assert "2025.beancount:" in done.stdout + done.stderr and "Other Landlord" in done.stdout + done.stderr
    result = check_all(repo)
    assert not result["ok"]
    assert any(r["check"] == "locks" and not r["ok"] and "2025" in r["detail"] for r in result["results"])
    assert not ops.run("periods.list", {"root": str(repo)})["ok"]


def test_a_relock_needs_a_reason_and_keeps_the_history(repo):
    year = repo / "home/ledger/2025.beancount"
    lock(repo, period="2025", reason="Return filed", dry_run=False)
    old = (repo / "home/ledger/locks.beancount").read_text()
    year.write_text(year.read_text().replace("Sample Landlord", "Other Landlord", 1))
    with pytest.raises(OpError, match="2025 is locked already"):
        lock(repo, period="2025", reason="x", dry_run=False)
    with pytest.raises(OpError, match="a relock needs --reason"):
        lock(repo, period="2025", relock=True, dry_run=False)
    with pytest.raises(OpError, match="a relock needs --reason"):
        lock(repo, period="2025", relock=True, reason="   ", dry_run=False)
    assert (repo / "home/ledger/locks.beancount").read_text() == old

    out = lock(repo, period="2025", relock=True, reason="Owner approved: payee fix", on="2026-03-01", dry_run=False)
    assert out["written"] and out["old_digest"] and out["old_digest"] != out["digest"]
    text = (repo / "home/ledger/locks.beancount").read_text()
    assert f"; 2026-03-01: relocked 2025. Old digest {out['old_digest']}. Reason: Owner approved: payee fix" in text
    assert text.count('custom "year-lock" "2025"') == 1 and text.count('custom "year-lock" "2024"') == 1
    assert errors(repo / "home/main.beancount") == []
    with pytest.raises(OpError, match="nothing to do"):  # The lock holds again.
        lock(repo, period="2025", relock=True, reason="again", dry_run=False)


def test_the_lock_refusals(repo):
    with pytest.raises(OpError, match="2024 is locked already"):
        lock(repo, period="2024")
    with pytest.raises(OpError, match="is not locked"):
        lock(repo, period="2025", relock=True, reason="why")
    with pytest.raises(OpError, match="has not ended"):
        lock(repo, period="2025", on="2025-12-31")
    with pytest.raises(OpError, match="YYYY"):
        lock(repo, period="25")
    with pytest.raises(OpError, match="Give --book"):
        ops.run("periods.lock", {"root": str(repo), "period": "2025"})
    year = repo / "home/ledger/2025.beancount"
    year.write_text(year.read_text() + '\n2025-06-01 ! "Unknown shop"\n  Expenses:Groceries  1.00 USD\n'
                    '  Assets:Bank:Checking\n')
    with pytest.raises(OpError, match="has 1 line that still waits for a decision"):
        lock(repo, period="2025")
    year.write_text(year.read_text() + "\n2025-06-02 * \"Bad\"\n  Expenses:Nope  1.00 USD\n  Assets:Bank:Checking\n")
    with pytest.raises(OpError, match="load errors"):
        lock(repo, period="2025")


def test_periods_lock_scopes_waiting_refusal_to_year_lock_scope(repo):
    main = repo / "home/main.beancount"
    main.write_text(
        main.read_text().replace(
            'plugin "bookbot.periods.year_lock"\n',
            'plugin "bookbot.periods.year_lock" "scope=^Expenses:Utilities"\n',
        )
    )
    # Remove the pre-existing unscoped 2024 lock from the fixture copy.
    (repo / "home/ledger/locks.beancount").write_text("; empty\n")
    year = repo / "home/ledger/2025.beancount"
    base = year.read_text()
    # Waiting line outside scope=^Expenses:Utilities does not block locking.
    year.write_text(base + '\n2025-06-01 ! "Outside shop"\n  Expenses:Groceries  1.00 USD\n'
                    '  Assets:Bank:Checking\n')
    out = lock(repo, period="2025")
    assert out["ok"] and out["dry_run"]
    # Waiting line matching scope=^Expenses:Utilities DOES block locking.
    year.write_text(base + '\n2025-06-01 ! "Scoped utility"\n  Expenses:Utilities  1.00 USD\n'
                    '  Assets:Bank:Checking\n')
    with pytest.raises(OpError, match="has 1 line that still waits"):
        lock(repo, period="2025")


def test_scoped_month_lock_still_refuses_out_of_scope_waiting_line(repo):
    main = repo / "home/main.beancount"
    plugins = 'plugin "bookbot.periods.year_lock"\n'
    main.write_text(
        main.read_text().replace(plugins, plugins + 'plugin "bookbot.periods.month_lock" "scope=^Expenses:Utilities"\n')
    )
    year = repo / "home/ledger/2025.beancount"
    text = year.read_text().replace(
        "2025-03-31 balance Assets:Bank:Checking   8355.35 USD",
        "2025-03-31 balance Assets:Bank:Checking   8354.35 USD",
    )
    year.write_text(text + '\n2025-02-15 ! "Outside shop"\n  Expenses:Groceries  1.00 USD\n'
                    '  Assets:Bank:Checking\n')
    with pytest.raises(OpError, match="has 1 line that still waits"):
        lock(repo, period="2025-02", on="2025-03-05")


def test_a_book_with_no_locks_file_is_refused(repo):
    _load.cache_clear()  # books.yaml is read one time for each root.
    (repo / "books.yaml").write_text((repo / "books.yaml").read_text().replace(
        "    locks: home/ledger/locks.beancount\n", ""))
    with pytest.raises(OpError, match="no locks file"):
        lock(repo, period="2025")


def test_a_failed_check_after_the_write_puts_every_file_back(repo):
    """The locks file is not included by the main file: the new lock cannot hold, so nothing stays written."""
    main = repo / "home/main.beancount"
    main.write_text(main.read_text().replace('include "ledger/locks.beancount"\n', ""))
    before = (repo / "home/ledger/locks.beancount").read_text()
    with pytest.raises(OpError, match="nothing written"):
        lock(repo, period="2025", dry_run=False)
    assert (repo / "home/ledger/locks.beancount").read_text() == before
    assert not (repo / "home/ledger/locks/2025.txt").exists()


def test_a_month_lock_writes_the_close_and_the_lock(repo):
    main = repo / "home/main.beancount"
    out = lock(repo, period="2025-02", on="2025-03-05")
    assert any("bookbot.periods.month_lock" in w for w in out["warnings"])
    plugins = 'plugin "bookbot.periods.year_lock"\n'
    main.write_text(main.read_text().replace(plugins, plugins + 'plugin "bookbot.periods.month_lock"\n'))
    out = lock(repo, period="2025-02", on="2025-03-05", dry_run=False)
    assert out["written"] and not out["warnings"] and out["kind"] == "month"
    text = (repo / "home/ledger/locks.beancount").read_text()
    assert '2025-03-05 custom "period-close" "2025-02"' in text
    assert '2025-02-28 custom "month-lock" "2025-02"' in text
    assert (repo / "home/ledger/locks/2025-02.txt").is_file()
    assert errors(main) == [] and check_all(repo)["ok"]

    year = repo / "home/ledger/2025.beancount"
    feb = next(ln for ln in year.read_text().splitlines() if ln.startswith("2025-02-"))
    year.write_text(year.read_text().replace(feb, feb + " ^approved", 1))  # A link is locked text.
    assert any("Month 2025-02 is locked" in m and "periods.lock" in m for m in errors(main))
    out = lock(repo, period="2025-02", relock=True, reason="Owner approved a link", on="2025-04-01", dry_run=False)
    text = (repo / "home/ledger/locks.beancount").read_text()
    assert text.count('custom "period-close" "2025-02"') == 1  # The close of the month stays.
    assert text.count('custom "month-lock" "2025-02"') == 1 and "relocked 2025-02" in text
    assert errors(main) == []


def test_lock_and_snapshot_write_are_for_the_command_line_only(repo):
    for name in ("periods.lock", "snapshot.write"):
        spec = {s.name: s for s in ops.operations()}[name]
        assert spec.cli_only and spec.writes
        with pytest.raises(OpError, match="command line only"):
            ops.call(name, {"root": str(repo)}, surface="api")
        row = next(r for r in ops.describe() if r["name"] == name)
        assert row["cli_only"] is True
    assert "none (command line only)" in ops.render_docs()

    class Server:
        def __init__(self):
            self.names = []

        def add_tool(self, fn, name, description):
            self.names.append(name)

    server = Server()
    ops.attach(server, read_only=True, fixed={"root": str(repo)})
    assert "periods_list" in server.names
    assert "periods_lock" not in server.names and "snapshot_write" not in server.names


def test_a_cli_only_op_has_no_button():
    def fn(inp):
        """Do x."""

    with pytest.raises(ValueError, match="no button"):
        ops.op("x.y", ops.BaseModel, ops.BaseModel, ui="X", cli_only=True, registry={})(fn)


def test_the_cli_writes_only_with_no_dry_run(repo, capsys):
    def bookbot(*args):  # A process with no terminal (a new session), as cron runs it.
        done = subprocess.run([sys.executable, "-m", "bookbot", *args], cwd=repo, capture_output=True, text=True,
                              timeout=120, check=False, start_new_session=True)
        return done.returncode, json.loads(done.stdout.strip().splitlines()[-1])

    lock = ["periods.lock", "--book", "home", "--period", "2025", "--on", "2026-02-01"]
    before = ops.run("periods.list", {"root": str(repo)})
    code, out = bookbot(*lock)
    assert code == 0 and out["written"] is False and ops.run("periods.list", {"root": str(repo)}) == before
    code, out = bookbot(*lock, "--no-dry-run")
    assert code == 0 and out["written"] is True
    relock = ["periods.lock", "--book", "home", "--period", "2025", "--relock", "--root", str(repo), "--no-dry-run"]
    assert ops.cli(relock) == 2 and "needs --reason" in json.loads(capsys.readouterr().out)["error"]
    year = repo / "home/ledger/2025.beancount"
    year.write_text(year.read_text() + '\n2025-12-30 * "Corner Market" "Groceries"\n  Expenses:Groceries  5.00 USD\n'
                    '  Assets:Bank:Checking\n')
    assert ops.cli([*relock, "--reason", "fix"]) == 0
    assert json.loads(capsys.readouterr().out)["written"] is True


# snapshot.write


def test_snapshot_write_dry_run_then_write(repo):
    snap = repo / "tests/snapshots/books.json"
    before = snap.read_text()
    year = repo / "home/ledger/2025.beancount"
    year.write_text(year.read_text() + '\n2025-12-30 * "Corner Market" "Groceries"\n  Expenses:Groceries  5.00 USD\n'
                    '  Assets:Bank:Checking\n')
    out = ops.run("snapshot.write", {"root": str(repo)})
    assert out["ok"] and out["dry_run"] and out["changed"] and not out["written"]
    assert out["differences"] == ["home 2025: changed (count, core, full)"]
    assert snap.read_text() == before
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False})
    assert out["ok"] and out["written"] and out["file"] == "tests/snapshots/books.json"
    assert json.loads(snap.read_text())["home"]["years"]["2025"]["count"] == 10
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False})
    assert out["ok"] and not out["changed"] and not out["written"]


def test_snapshot_write_refuses_a_closed_change(repo):
    snap = repo / "tests/snapshots/books.json"
    before = snap.read_text()
    year = repo / "home/ledger/2024.beancount"
    year.write_text(year.read_text().replace("Sample Landlord", "Other Landlord", 1))
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False})
    assert not out["ok"] and not out["written"] and out["refused"] == ["home 2024: changed (core)"]
    assert snap.read_text() == before
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False, "allow_closed_change": True})
    assert out["ok"] and out["written"] and snap.read_text() != before


def test_seal_prices_refuses_a_closed_change_and_writes_only_with_no_dry_run(repo):
    snap = repo / "tests/snapshots/books.json"
    doc = json.loads(snap.read_text(encoding="utf-8"))
    old = {b: {k: v for k, v in s.items() if k not in ("prices", "price_months")} for b, s in doc.items()
           if isinstance(s, dict)}
    snap.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    before = snap.read_bytes()
    closed = sorted(b for b, s in old.items() if s["closed_upto"] or s.get("months"))
    assert closed
    year = repo / "home/ledger/2024.beancount"
    text = year.read_text(encoding="utf-8")
    year.write_text(text.replace("Sample Landlord", "Other Landlord", 1), encoding="utf-8", newline="\n")
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False, "seal_prices": True})
    assert not out["ok"] and not out["written"] and out["refused"] == ["home 2024: changed (core)"]
    assert out["unsealed"] == closed and snap.read_bytes() == before
    year.write_text(text, encoding="utf-8", newline="\n")
    plain = ops.run("snapshot.write", {"root": str(repo), "dry_run": False})
    assert plain["ok"] and not plain["written"] and plain["unsealed"] == closed and snap.read_bytes() == before
    dry = ops.run("snapshot.write", {"root": str(repo), "seal_prices": True})
    assert dry["ok"] and dry["changed"] and not dry["written"] and snap.read_bytes() == before
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False, "seal_prices": True})
    assert out["ok"] and out["written"] and out["unsealed"] == []
    new = json.loads(snap.read_text(encoding="utf-8"))
    for book, digests in old.items():
        assert {k: v for k, v in new[book].items() if k not in ("prices", "price_months")} == digests
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False, "seal_prices": True})
    assert out["ok"] and not out["changed"] and not out["written"]


def test_seal_prices_does_not_replace_the_first_snapshot(repo):
    """With no file it refuses, as a plain write does: a deleted file must not let a closed change through."""
    ops.run("periods.lock", {"root": str(repo), "book": "home", "period": "2025", "on": "2026-02-01",
                             "dry_run": False})
    snap = repo / "tests/snapshots/books.json"
    snap.unlink()
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False, "seal_prices": True})
    assert not out["ok"] and "no snapshot file" in out["refused"][0] and "home" in out["unsealed"]
    assert not snap.exists()


def test_snapshot_write_stays_in_the_repo(repo):
    with pytest.raises(OpError, match="inside the repo"):
        ops.run("snapshot.write", {"root": str(repo), "file": "../x.json"})


def test_snapshot_write_with_no_file_and_a_locked_year_needs_first(repo):
    """The op refuses with no file when a period is locked, unless `first` is given."""
    ops.run("periods.lock", {"root": str(repo), "book": "home", "period": "2025", "on": "2026-02-01",
                             "dry_run": False})
    snap = repo / "tests/snapshots/books.json"
    snap.unlink()
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False})
    assert not out["ok"] and not out["written"] and "no snapshot file" in out["refused"][0] and not snap.exists()
    out = ops.run("snapshot.write", {"root": str(repo), "dry_run": False, "first": True})
    assert out["ok"] and out["written"] and snap.exists()
