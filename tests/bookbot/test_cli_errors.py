"""A config error on the command line is one JSON line with `ok: false` and exit code 2, not a Python traceback."""

import json
import subprocess
import sys

import pytest

CASES = {
    "an unknown key": "books:\n  biz:\n    main: m.beancount\n    ledger_dir: l\n    nope: 1\n",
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
