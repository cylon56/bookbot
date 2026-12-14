"""`bookbot mcp client-check`: the real stdio server on a temporary copy, five promises checked end to end."""

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from bookbot.mcp import client_check
from bookbot.mcp.cli import main as mcp_cli
from bookbot.starter import init

pytest.importorskip("mcp")


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_the_demo_book_passes_all_five_checks_and_the_cli_says_so(capsys):
    assert mcp_cli(["client-check", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["error"] == "" and [c["number"] for c in out["checks"]] == [1, 2, 3, 4, 5]
    assert all(c["ok"] for c in out["checks"]), out["checks"]
    assert "ok > error > asked > error > asked > pending > ok" in out["checks"][4]["detail"]
    assert "typed ACCOUNT" in out["checks"][4]["detail"]


def test_root_is_copied_and_never_changed(tmp_path, capsys):
    root = tmp_path / "mine"
    assert init(root, year=2026)["ok"]
    before = tree(root)
    assert mcp_cli(["client-check", "--root", str(root)]) == 0
    text = capsys.readouterr().out
    assert f"a copy of {root.resolve()}" in text and "5 of 5 checks passed" in text
    assert text.count("PASS") == 5 and "FAIL" not in text
    assert tree(root) == before  # Not one byte of the real books, and no audit log or lock made there.
    assert not (root / ".ingest").exists()


def test_a_server_that_writes_on_any_word_fails_the_check(monkeypatch):
    """The checker is not a formality: when the "wrong" word is the real one, a write happens and checks 4 and 5
    fail."""
    monkeypatch.setattr(client_check, "WRONG_WORD", "ACCOUNT")
    report = client_check.run()
    assert not report.ok
    by_number = {c.number: c for c in report.checks}
    assert by_number[1].ok and by_number[2].ok and by_number[3].ok
    assert not by_number[4].ok and "changed" in by_number[4].detail
    assert not by_number[5].ok
    assert "Do not trust writes" in client_check.text(report)


def test_a_books_folder_with_no_mcp_section_cannot_be_checked(tmp_path, capsys):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "books.yaml").write_text("books: {}\n", encoding="utf-8")
    assert mcp_cli(["client-check", "--root", str(root), "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "mcp: section" in out["error"] and out["checks"] == []
    assert mcp_cli(["client-check", "--root", str(tmp_path / "nothing")]) == 1
    assert "no books.yaml" in capsys.readouterr().out


def test_the_word_of_a_question():
    assert client_check.word_of("... Type ACCOUNT to confirm. ...") == "ACCOUNT"
    assert client_check.word_of("Type CHANGE 2024 to confirm") == "CHANGE 2024"
    with pytest.raises(client_check.CheckError):
        client_check.word_of("no word here")
    assert client_check.changed_files({"a": "1", "b": "2"}, {"a": "1", "b": "3", "c": "4"}) == ["b", "c"]


def test_absolute_audit_and_token_paths_of_the_real_books_are_never_touched(tmp_path):
    """books.yaml may name an absolute audit log and token store (outside the folder). The copy gets fresh ones inside
    the temporary folder: the real files are not read or written, and a second run starts from an empty log again."""
    root = tmp_path / "mine"
    assert init(root, year=2026)["ok"]
    real = tmp_path / "real-state"
    real.mkdir()
    (real / "mcp.db").write_bytes(b"not a database: the check must not open it")
    (real / "tokens.yaml").write_text("tokens: []\n# the owner's real store\n", encoding="utf-8")
    raw = yaml.safe_load((root / "books.yaml").read_text(encoding="utf-8"))
    raw["mcp"]["audit_db"] = str(real / "mcp.db")
    raw["mcp"]["tokens_file"] = str(real / "tokens.yaml")
    (root / "books.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    (root / ".bookbot").mkdir()
    (root / ".bookbot" / "old.db").write_bytes(b"an old log in the folder")  # Copied along, never used.
    before_real, before_root = tree(real), tree(root)
    for _ in range(2):
        report = client_check.run(root)
        assert report.ok, client_check.text(report)
        assert "ok > error > asked > error > asked > pending > ok" in report.checks[4].detail
    assert tree(real) == before_real and tree(root) == before_root


def test_a_book_with_files_outside_the_folder_cannot_be_checked(tmp_path):
    root = tmp_path / "mine"
    assert init(root, year=2026)["ok"]
    raw = yaml.safe_load((root / "books.yaml").read_text(encoding="utf-8"))
    raw["books"]["personal"]["main"] = str(tmp_path / "elsewhere" / "main.beancount")
    (root / "books.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    report = client_check.run(root)
    assert not report.ok and "outside the books folder" in report.error and report.checks == []


def test_the_server_runs_with_no_current_folder_on_its_path(tmp_path):
    session = client_check.Session(tmp_path, "t", None, tmp_path / "log")
    args = session.params().args
    assert args[:2] == ["-P", "-c"] and "sys.path.append" in args[2] and args[3] == client_check.SRC
