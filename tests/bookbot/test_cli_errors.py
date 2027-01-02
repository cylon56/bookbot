"""A config error on the command line is one JSON line with `ok: false` and exit code 2, not a Python traceback."""

import json
import subprocess
import sys

import pytest

CASES = {
    "an unknown key": "books:\n  biz:\n    main: m.beancount\n    ledger_dir: l\n    nope: 1\n",
    "an unknown top-level key": "books: {}\nbogus: 1\n",
    "bad YAML": "books: [\n",
    "a wrong type": "books:\n  biz:\n    main: [1, 2]\n    ledger_dir: l\n",
    "not a mapping": "- a\n- b\n",
}


def bookbot(folder, *args):
    done = subprocess.run([sys.executable, "-m", "bookbot", *args], cwd=folder, capture_output=True, text=True,
                          timeout=60, check=False)
    return done.returncode, done.stdout, done.stderr


@pytest.mark.parametrize("case", sorted(CASES))
@pytest.mark.parametrize("args", [["help"], ["books.list"], ["check.all", "--no-commands"]])
def test_a_bad_books_yaml_is_one_json_line(tmp_path, case, args):
    (tmp_path / ".git").mkdir()  # The search for books.yaml stops here.
    (tmp_path / "books.yaml").write_text(CASES[case])
    code, out, err = bookbot(tmp_path, *args)
    assert "Traceback" not in err, err
    assert code == 2
    line = json.loads(out.strip().splitlines()[-1])
    assert line["ok"] is False and "books.yaml" in line["error"]


def test_a_missing_books_yaml_is_one_json_line(tmp_path):
    (tmp_path / ".git").mkdir()
    code, out, err = bookbot(tmp_path, "books.list")
    assert "Traceback" not in err, err
    assert code == 2 and json.loads(out)["ok"] is False and "no books.yaml" in json.loads(out)["error"]
    code, out, _ = bookbot(tmp_path, "help")  # A folder with no books.yaml has the bookbot operations.
    assert code == 0 and "books.list" in out


def test_the_error_names_the_key_and_the_book(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "books.yaml").write_text(CASES["an unknown key"])
    _, out, _ = bookbot(tmp_path, "books.list")
    assert "books.biz.nope" in json.loads(out)["error"]


@pytest.mark.parametrize("key", ["id", "root"])
def test_a_book_with_id_or_root_is_one_json_line(tmp_path, key):
    """It was a TypeError traceback ("got multiple values for keyword argument")."""
    (tmp_path / ".git").mkdir()
    (tmp_path / "books.yaml").write_text(f"books:\n  biz:\n    main: m.beancount\n    ledger_dir: l\n    {key}: x\n")
    code, out, err = bookbot(tmp_path, "books.list")
    assert "Traceback" not in err, err
    assert code == 2 and f"books.biz: {key}: not a key of a book" in json.loads(out)["error"]


SOURCES = {
    "an unknown key": ("pipeline:\n  bogus: 1\n", "pipeline.bogus"),
    "a secret value": ("steps:\n  - {id: s, run: [x], secret: abc123}\n", "reference"),
    "bad YAML": ("steps: [\n", "not valid YAML"),
    "not a mapping": ("- a\n", "must be a mapping"),
}


@pytest.mark.parametrize("case", sorted(SOURCES))
@pytest.mark.parametrize("args", [["pipeline.plan"], ["schedule.render"], ["pipeline.execute"]])
def test_a_bad_sources_yaml_is_one_json_line(tmp_path, case, args):
    """It was a Python traceback with exit 1."""
    (tmp_path / ".git").mkdir()
    (tmp_path / "books.yaml").write_text("books: {}\n")
    text, words = SOURCES[case]
    (tmp_path / "sources.yaml").write_text(text)
    code, out, err = bookbot(tmp_path, *args)
    assert "Traceback" not in err, err
    line = json.loads(out.strip().splitlines()[-1])
    assert code == 2 and line["ok"] is False and "sources.yaml" in line["error"] and words in line["error"]


def test_the_error_of_a_secret_value_does_not_show_the_value(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "books.yaml").write_text("books: {}\n")
    (tmp_path / "sources.yaml").write_text(SOURCES["a secret value"][0])
    _, out, _ = bookbot(tmp_path, "pipeline.plan")
    assert "abc123" not in out


def test_a_file_input_that_cannot_be_read_is_one_json_line(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "books.yaml").write_text("books: {}\n", encoding="utf-8", newline="\n")
    (tmp_path / "in.json").write_bytes(b"\xff\xfe{\x00}\x00")  # What `>` of PowerShell 5.1 writes: UTF-16.
    for args, why in ((["--json-file", "no.json"], "cannot read"), (["--json-file", "in.json"], "not UTF-8"),
                      (["--json", "{}", "--json-file", "in.json"], "one time")):
        code, out, err = bookbot(tmp_path, "books.list", *args)
        assert code == 2 and "Traceback" not in err
        assert why in json.loads(out)["error"]


def test_standard_input_gives_the_input(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "books.yaml").write_text("books: {}\n", encoding="utf-8", newline="\n")
    done = subprocess.run([sys.executable, "-m", "bookbot", "history.list", "--json", "-"], cwd=tmp_path, check=False,
                          input="\ufeff{\"limit\": \"Été\"}".encode(), capture_output=True, timeout=60)
    assert done.returncode == 2 and "limit" in json.loads(done.stdout)["error"], done.stderr
