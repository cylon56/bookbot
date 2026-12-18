"""The one-call check `check.all`, on a copy of the synthetic fixture repo."""


from pathlib import Path

import pytest

from bookbot import checks  # noqa: F401 (registers check.all)
from bookbot.ops import run
from bookbot.testing import copy_repo, no_gpg_env

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"  # The shared fixtures of the tests.
FIXTURE = FIXTURES / "bookbot_repo"


@pytest.fixture
def repo(tmp_path):
    return copy_repo(FIXTURE, tmp_path / "repo")


def check(repo, **kw):
    return run("check.all", {"root": str(repo), **kw})


def failed(out):
    return [(r["book"], r["check"]) for r in out["results"] if not r["ok"]]


def test_clean_copy_passes(repo):
    out = check(repo)
    assert out["ok"], out
    assert {(r["book"], r["check"]) for r in out["results"]} == {
        (b, c) for b in ("biz", "home") for c in ("load", "locks", "snapshot")}
    by = {(r["book"], r["check"]): r["detail"] for r in out["results"]}
    assert by[("biz", "locks")] == "1 locks hold"
    assert by[("home", "load")] == "0 errors"


def test_changed_amount_in_a_closed_year_fails_and_names_the_book(repo):
    path = repo / "biz" / "ledger" / "2024.beancount"
    path.write_text(path.read_text().replace("2400.00", "2500.00"))
    out = check(repo)
    assert not out["ok"]
    bad = failed(out)
    assert ("biz", "load") in bad and ("biz", "locks") in bad and ("biz", "snapshot") in bad
    assert not any(book == "home" for book, _ in bad)
    load = next(r for r in out["results"] if (r["book"], r["check"]) == ("biz", "load"))
    assert "errors" in load["detail"] and len(load["detail"]) <= checks.LOAD_DETAIL
    # The lock error is not cut at 200 characters: it says what to do in full, and the errors after it too.
    assert "Year 2024 is locked" in load["detail"] and "new lock" in load["detail"]
    assert len(load["detail"]) > 200 and not load["detail"].endswith("...")


def test_one_book_only(repo):
    path = repo / "biz" / "ledger" / "2024.beancount"
    path.write_text(path.read_text().replace("2400.00", "2500.00"))
    out = check(repo, books=["home"])
    assert out["ok"] and {r["book"] for r in out["results"]} == {"home"}


def test_unknown_book_is_an_op_error(repo):
    from bookbot.ops import OpError
    with pytest.raises(OpError):
        check(repo, books=["nope"])


def test_open_year_change_is_allowed(repo):
    path = repo / "home" / "ledger" / "2025.beancount"
    path.write_text(path.read_text().replace("92.10", "93.10").replace("8355.35", "8354.35"))
    assert check(repo)["ok"]


def test_failing_command_check(repo):
    cfg = repo / "books.yaml"
    cfg.write_text(cfg.read_text() + "\nchecks:\n  - id: always-fails\n    run: [\"false\"]\n")
    out = check(repo)
    assert not out["ok"]
    assert failed(out) == [("all", "always-fails")]


def test_passing_command_check_gives_the_last_line(repo):
    cfg = repo / "books.yaml"
    cfg.write_text(cfg.read_text() + "\nchecks:\n  - id: says-hi\n    run: [echo, hi]\n    books: [biz]\n")
    out = check(repo)
    assert out["ok"]
    hi = next(r for r in out["results"] if r["check"] == "says-hi")
    assert hi["detail"] == "hi" and hi["book"] == "biz"
    assert not any(r["check"] == "says-hi" for r in check(repo, books=["home"])["results"])


def test_commands_false_skips_commands(repo):
    cfg = repo / "books.yaml"
    cfg.write_text(cfg.read_text() + "\nchecks:\n  - id: always-fails\n    run: [\"false\"]\n")
    out = check(repo, commands=False)
    assert out["ok"]
    assert all(r["check"] != "always-fails" for r in out["results"])


def test_no_snapshot_file_is_skipped(repo):
    (repo / "tests" / "snapshots" / "books.json").unlink()
    out = check(repo)
    assert out["ok"]
    assert {r["detail"] for r in out["results"] if r["check"] == "snapshot"} == {"no snapshot"}


def test_no_gpg_env_turns_signing_off():
    env = no_gpg_env()
    assert env["GIT_CONFIG_COUNT"] == "2"
    assert env["GIT_CONFIG_KEY_0"] == "commit.gpgsign" and env["GIT_CONFIG_VALUE_0"] == "false"
    assert env["GIT_CONFIG_KEY_1"] == "tag.gpgsign" and env["GIT_CONFIG_VALUE_1"] == "false"


# For a repo that closes by month, or that has no year locks


def test_a_book_with_no_year_locks_passes_with_no_locks(tmp_path):
    """`locks` is optional in books.yaml. A book with no lock file and no lock entry says so and passes."""
    (tmp_path / "main.beancount").write_text(
        '2026-01-01 open Assets:Cash\n2026-01-01 open Income:Work\n'
        '2026-01-05 * "Pay"\n  Assets:Cash  10.00 USD\n  Income:Work  -10.00 USD\n')
    (tmp_path / "books.yaml").write_text("books:\n  one:\n    main: main.beancount\n    ledger_dir: .\n")
    out = check(tmp_path)
    assert out["ok"], out
    by = {r["check"]: r["detail"] for r in out["results"]}
    assert by["locks"] == "no locks" and by["load"] == "0 errors"
    from bookbot.config import load_books
    from bookbot.periods.closed import closed_years, last_closed_year
    book = load_books(tmp_path)["one"]
    assert book.locks_path is None and closed_years(book) == [] and last_closed_year(book, 2000) == 2000


def test_the_result_says_when_how_long_and_which_bookbot(repo):
    """The end time, the seconds of each check and of the run, and the bookbot version."""
    import datetime as dt

    import bookbot
    out = check(repo)
    at = dt.datetime.strptime(out["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    assert abs((dt.datetime.now(dt.UTC) - at).total_seconds()) < 120
    assert out["bookbot_version"] == bookbot.__version__
    assert all(isinstance(r["seconds"], float) and r["seconds"] >= 0 for r in out["results"])
    assert out["seconds"] >= max(r["seconds"] for r in out["results"])


def test_a_json_last_line_of_a_command_check_is_kept_as_data(repo):
    """The detail stays the (cut) text, and the object is next to it."""
    cfg = repo / "books.yaml"
    long = '{"ok": false, "changed": ["2026-03"], "note": "' + "x" * 300 + '"}'
    import yaml
    doc = yaml.safe_load(cfg.read_text())
    doc["checks"] = [{"id": "months", "run": ["sh", "-c", f"echo first; echo '{long}'; exit 1"]},
                     {"id": "plain", "run": ["echo", "[1, 2]"]}, {"id": "broken", "run": ["echo", "{not json"]}]
    cfg.write_text(yaml.safe_dump(doc))
    by = {r["check"]: r for r in check(repo)["results"]}
    assert by["months"]["data"]["changed"] == ["2026-03"] and not by["months"]["ok"]
    assert len(by["months"]["detail"]) == 200 and by["months"]["detail"].startswith('{"ok": false')
    assert by["plain"]["data"] is None and by["plain"]["detail"] == "[1, 2]"  # Only an object is kept.
    assert by["broken"]["data"] is None and by["broken"]["ok"]


def test_the_load_row_names_each_balance_entry_that_fails(repo):
    path = repo / "home" / "ledger" / "2025.beancount"
    path.write_text(path.read_text() + "\n2026-01-02 balance Assets:Bank:Checking  1.00 USD\n")
    out = check(repo, books=["home"], commands=False)
    load = next(r for r in out["results"] if r["check"] == "load")
    assert not load["ok"] and load["data"] == {"balance_failed": [{"account": "Assets:Bank:Checking", "date": "2026-01-02"}]}
    assert next(r for r in check(repo, books=["biz"])["results"] if r["check"] == "load")["data"] is None


# A file that an editor saved as "UTF-8 with BOM"


@pytest.mark.parametrize("name", ["biz/main.beancount", "biz/ledger/accounts.beancount"])
def test_the_load_row_names_a_file_with_a_bom_and_its_fix(repo, name):
    path = repo / name
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    out = check(repo, books=["biz"])
    row = next(r for r in out["results"] if r["check"] == "load")
    assert not row["ok"] and row["detail"].startswith(f"{name} starts with an invisible mark (a BOM)")
    assert 'save it as "UTF-8", not "UTF-8 with BOM"' in row["detail"] and "Invalid token" in row["detail"]


def test_a_load_error_with_no_bom_reads_as_before(repo):
    path = repo / "biz/ledger/accounts.beancount"
    path.write_text(path.read_text(encoding="utf-8") + "\nnot beancount\n", encoding="utf-8", newline="\n")
    row = next(r for r in check(repo, books=["biz"])["results"] if r["check"] == "load")
    assert not row["ok"] and "BOM" not in row["detail"] and row["detail"][0].isdigit()


def test_a_bom_does_not_hide_an_elicitation_hook(tmp_path):
    from bookbot.checks import agent_settings_warnings

    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.json").write_bytes(b'\xef\xbb\xbf{"hooks": {"Elicitation": []}}')
    (warning,) = agent_settings_warnings(tmp_path)
    assert "has a hook Elicitation" in warning and "cannot read" not in warning
