"""The input of an operation from a file or from standard input, and the short text for a person at a terminal."""

import io
import json
import os
import subprocess
import sys

import pytest
from pydantic import BaseModel, Field

from bookbot import ops

TEXT = 'Café "Été" 5 €'


class NoteIn(BaseModel):
    text: str
    rows: list[dict] = []
    dry_run: bool = True


class NoteOut(BaseModel):
    ok: bool
    dry_run: bool = True
    text: str = ""
    surface: str = ""
    summary: str = ""
    previews: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ListOut(BaseModel):
    ok: bool
    items: list[dict] = []
    total: int = 0


@pytest.fixture
def reg():
    registry: dict = {}

    @ops.op("note.write", NoteIn, NoteOut, writes=True, registry=registry)
    def write(inp: NoteIn) -> NoteOut:
        """Write a note."""
        return NoteOut(ok=True, dry_run=inp.dry_run, text=inp.text, surface=ops.current_surface(),
                       summary="Dry run: nothing changed." if inp.dry_run else "Done: wrote it.",
                       previews=[f"a note: {inp.text}"], warnings=["it is long"])

    @ops.op("note.list", NoteIn, ListOut, registry=registry)
    def find(inp: NoteIn) -> ListOut:
        """List the notes."""
        row = {"id": "7f", "day": "2026-01-02", "payee": inp.text, "locked": False, "waiting": True, "lines": 3}
        return ListOut(ok=inp.text != "bad", items=[row] * 25, total=25)

    @ops.op("note.fail", NoteIn, NoteOut, registry=registry)
    def fail(inp: NoteIn) -> NoteOut:
        """Fail."""
        raise ops.OpError("the note is \x1b[31mlocked. " + "Unlock it first. " * 20 + "The end")

    return registry


class Stdin:
    """Standard input as bytes, as a real process has it."""

    def __init__(self, raw: bytes) -> None:
        self.buffer = io.BytesIO(raw)


def out_of(capsys) -> dict:
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1, lines
    return json.loads(lines[0])


@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_a_file_and_standard_input_are_utf_8_with_or_without_a_bom(reg, capsys, tmp_path, monkeypatch, bom):
    raw = bom + json.dumps({"text": TEXT}, ensure_ascii=False).encode("utf-8")
    path = tmp_path / "an input.json"
    path.write_bytes(raw)
    assert ops.cli(["note.write", "--json-file", str(path)], reg) == 0
    assert out_of(capsys)["text"] == TEXT
    monkeypatch.setattr(sys, "stdin", Stdin(raw))
    assert ops.cli(["note.write", "--json", "-"], reg) == 0
    assert out_of(capsys)["text"] == TEXT


@pytest.mark.parametrize("args", [["--json", '{"text": "a"}', "--json-file", "F"], ["--json", "-", "--json-file", "F"],
                                  ["--json", '{"text": "a"}', "--json", '{"text": "b"}'],
                                  ["--json-file", "F", "--json-file", "F"]])
def test_two_sources_of_input_are_refused(reg, capsys, tmp_path, monkeypatch, args):
    path = tmp_path / "in.json"
    path.write_text('{"text": "x"}', encoding="utf-8", newline="\n")
    monkeypatch.setattr(sys, "stdin", Stdin(b'{"text": "x"}'))
    assert ops.cli(["note.write", *(str(path) if a == "F" else a for a in args), "--no-dry-run"], reg) == 2
    out = out_of(capsys)
    assert out["ok"] is False and "one time" in out["error"]


@pytest.mark.parametrize("raw, why", [(b"[1]", "is not a JSON object (give {...})"), (b"{", "is not a JSON object"),
                                      (b"", "is not a JSON object"),
                                      ('{"text": "x"}'.encode("utf-16"), "Set-Content -Encoding utf8")])
def test_a_bad_file_is_one_plain_error(reg, capsys, tmp_path, raw, why):
    path = tmp_path / "in.json"
    path.write_bytes(raw)
    assert ops.cli(["note.write", "--json-file", str(path)], reg) == 2
    assert why in out_of(capsys)["error"]


def test_a_file_that_is_not_there_is_one_plain_error(reg, capsys, tmp_path):
    assert ops.cli(["note.write", "--json-file", str(tmp_path / "no.json")], reg) == 2
    assert "cannot read --json-file" in out_of(capsys)["error"]


@pytest.mark.parametrize("value", [False, "false", 0, None])
def test_a_real_write_needs_the_flag_whatever_the_file_says(reg, capsys, tmp_path, monkeypatch, value):
    raw = json.dumps({"text": "x", "dry_run": value}).encode()
    path = tmp_path / "in.json"
    path.write_bytes(raw)
    for args in (["--json-file", str(path)], ["--json", "-"]):
        monkeypatch.setattr(sys, "stdin", Stdin(raw))
        assert ops.cli(["note.write", *args], reg) == 2
        assert "needs --no-dry-run" in out_of(capsys)["error"]
    assert ops.cli(["note.write", "--json-file", str(path), "--no-dry-run"], reg) == 0
    assert out_of(capsys)["dry_run"] is False
    assert ops.cli(["note.write", "--json-file", str(path), "--dry-run"], reg) == 0
    assert out_of(capsys)["dry_run"] is True


def test_a_flag_still_wins_over_the_file(reg, capsys, tmp_path):
    path = tmp_path / "in.json"
    path.write_text('{"text": "from the file"}', encoding="utf-8", newline="\n")
    assert ops.cli(["note.write", "--json-file", str(path), "--text", "from the flag"], reg) == 0
    assert out_of(capsys)["text"] == "from the flag"


def test_the_surface_is_the_one_of_the_caller(reg, capsys):
    assert ops.cli(["note.write", "--text", "x"], reg) == 0 and out_of(capsys)["surface"] == "cli"
    assert ops.call("note.write", {"text": "x"}, registry=reg)["surface"] == "api"
    assert ops.run("note.write", {"text": "x"}, reg)["surface"] == "" == ops.current_surface()


# A person at a terminal


@pytest.fixture
def terminal(capsys, monkeypatch):
    monkeypatch.setattr(ops, "on_terminal", lambda: True)
    return capsys


def test_a_terminal_gets_a_short_plain_text(reg, terminal):
    assert ops.cli(["note.write", "--text", "x\u202e\x1b[2J"], reg) == 0
    assert terminal.readouterr().out.splitlines() == [
        "Dry run: nothing changed.", "  - a note: x\\u202e\\u001b[2J", "Please look at this:", "  - it is long",
        "Nothing is saved yet. To save it, run the same command again with --no-dry-run."]
    assert ops.cli(["note.write", "--text", "x", "--no-dry-run"], reg) == 0
    assert terminal.readouterr().out.splitlines()[0] == "Done: wrote it."


def test_a_terminal_gets_the_lists_of_a_read_in_short_lines(reg, terminal):
    assert ops.cli(["note.list", "--text", "Corner Market"], reg) == 0
    lines = terminal.readouterr().out.splitlines()
    assert lines[:3] == ["Everything is fine.", "Items:", "  - 2026-01-02, Corner Market, waiting, lines: 3"]
    assert "  and 5 more" in lines and "{" not in "".join(lines[:-1])
    assert ops.cli(["note.list", "--text", "bad"], reg) == 1
    assert terminal.readouterr().out.startswith("Something is not right.")


def test_a_terminal_gets_a_whole_error_with_no_escape_codes(reg, terminal):
    assert ops.cli(["note.fail", "--text", "x"], reg) == 2
    text = terminal.readouterr().out
    assert text.startswith("This did not work: the note is \\u001b[31mlocked.") and text.endswith("The end\n")


def test_json_or_a_result_file_keeps_the_json_line_on_a_terminal(reg, terminal, tmp_path, monkeypatch):
    path = tmp_path / "in.json"
    path.write_text('{"text": "x"}', encoding="utf-8", newline="\n")
    monkeypatch.setattr(sys, "stdin", Stdin(b'{"text": "x"}'))
    for args in (["--json", '{"text": "x"}'], ["--json", "-"], ["--json-file", str(path)],
                 ["--text", "x", "--out", str(tmp_path / "out.json")]):
        assert ops.cli(["note.write", *args], reg) == 0
        assert out_of(terminal)["text"] == "x"


def test_a_pipe_keeps_the_json_line(reg, capsys):
    assert not ops.on_terminal()
    assert ops.cli(["note.write", "--text", "x"], reg) == 0
    assert set(out_of(capsys)) == set(NoteOut.model_fields)


@pytest.mark.skipif(sys.platform == "win32", reason="a pseudo terminal of POSIX")
def test_the_real_command_on_a_terminal_and_in_a_pipe(tmp_path):
    import pty

    (tmp_path / "books.yaml").write_text("books: {}\n", encoding="utf-8", newline="\n")
    command = [sys.executable, "-m", "bookbot", "books.list"]
    ours, theirs = pty.openpty()
    try:
        done = subprocess.run(command, cwd=tmp_path, stdout=theirs, stderr=subprocess.PIPE, timeout=120, check=False)
        shown = os.read(ours, 65536).decode("utf-8")
    finally:
        os.close(ours)
        os.close(theirs)
    assert done.returncode == 0 and shown.startswith("Everything is fine."), (shown, done.stderr)
    done = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, check=False)
    assert json.loads(done.stdout) == {"ok": True, "books": []}


# The writes that need their word here too


@pytest.fixture
def words(monkeypatch, reg):
    """note.write needs its word on the command line, as plan.apply and cash.add do."""
    monkeypatch.setattr(ops, "CLI_WORDS", frozenset({"note.write", "note.list"}))
    return reg


def test_only_the_new_writes_need_a_word_on_the_command_line(reg, capsys):
    assert ops.CLI_WORDS == {"plan.apply", "cash.add"}
    assert ops.cli(["note.write", "--text", "x", "--no-dry-run"], reg) == 0 and out_of(capsys)["dry_run"] is False
    with pytest.raises(SystemExit):  # An older write has no such flag.
        ops.cli(["note.write", "--text", "x", "--confirm", "BOOK"], reg)
    assert "--confirm" in capsys.readouterr().err


def test_a_real_write_with_no_word_is_refused_and_a_dry_run_is_not(words, capsys, tmp_path):
    out = tmp_path / "out.json"
    for more in ([], ["--confirm", "book"], ["--confirm", " BOOK"]):
        assert ops.cli(["note.write", "--text", "x", "--no-dry-run", "--out", str(out), *more], words) == 2
        said = out_of(capsys)
        assert said["ok"] is False and "add --confirm BOOK to --no-dry-run" in said["error"]
        assert json.loads(out.read_text(encoding="utf-8")) == said
    assert ops.cli(["note.write", "--json", '{"text": "x", "confirm": "BOOK"}', "--no-dry-run"], words) == 2
    assert "add --confirm BOOK" in out_of(capsys)["error"]  # The word is a flag: the input cannot hold it.
    assert ops.cli(["note.write", "--text", "x", "--no-dry-run", "--confirm", "BOOK"], words) == 0
    assert out_of(capsys)["dry_run"] is False
    for more in ([], ["--confirm", "BOOK"], ["--confirm", "no"], ["--dry-run"]):
        assert ops.cli(["note.write", "--text", "x", *more], words) == 0 and out_of(capsys)["dry_run"] is True
    assert ops.cli(["note.list", "--text", "x"], words) == 0 and out_of(capsys)["ok"]  # A read never needs one.


def test_a_terminal_names_the_word_after_a_dry_run(words, terminal):
    assert ops.cli(["note.write", "--text", "x"], words) == 0
    assert terminal.readouterr().out.splitlines()[-1] == (
        "Nothing is saved yet. To save it, run the same command again with --no-dry-run --confirm BOOK.")
    assert ops.cli(["note.write", "--text", "x", "--no-dry-run"], words) == 2
    assert "add --confirm BOOK to --no-dry-run" in terminal.readouterr().out
