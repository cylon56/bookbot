"""What holds only when the parts of 0.6.1 are together: no parser takes a shortened flag, the new clean_text moves no
import-id of 0.6.0, an undo works in a folder that was just locked, and CI runs what the docs promise."""

import ast
import datetime as dt
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.connectors import clean_text
from bookbot.connectors.run import load_step, run_step
from bookbot.mcp import household
from bookbot.ops import OpError
from bookbot.starter import init

ROOT = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent
NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)


def calls(path: Path) -> list[ast.Call]:
    return [n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.Call)]


def name_of(call: ast.Call) -> str:
    """`x` for x(...) and for a.b.x(...)."""
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


# Flags


def test_no_parser_of_the_package_takes_a_shortened_flag():
    """Every module, also one that a later change adds. A subparser does not take the setting of its parent."""
    found, wrong = 0, []
    for path in sorted((ROOT / "bookbot").rglob("*.py")):
        for call in calls(path):
            if name_of(call) not in ("ArgumentParser", "add_parser"):
                continue
            found += 1
            given = {k.arg: k.value for k in call.keywords}.get("allow_abbrev")
            if not (isinstance(given, ast.Constant) and given.value is False):
                wrong.append(f"{path.relative_to(ROOT).as_posix()}:{call.lineno}")
    assert found > 20 and wrong == []


# Import-ids (section 2.5 of the plan): a book of 0.6.0, and the same files again


ACCOUNT = "Joint\u200e Check\ufeffing"
LONG = "B" * 79 + " tail"  # Its cut at 80 characters ends on a space.
FILES = {
    "csv": "Date,Description,Amount,Account\n"
           f"12/01/2026,CAF\u00c9\u200b SHOP,-1.00,{ACCOUNT}\n12/02/2026,\u202eSHOP,-2.00,{LONG}\n",
    "ofx": "<OFX><STMTRS><CURDEF>USD<BANKACCTFROM><ACCTID>0012\u200e34<ACCTTYPE>CHECK\u200eING</BANKACCTFROM>"
           "<STMTTRN><DTPOSTED>20261201<TRNAMT>-5.00<FITID>F\u200b1<NAME>A\u00adB</STMTTRN>"
           "<STMTTRN><DTPOSTED>20261202<TRNAMT>-6.00<NAME>SH\u00adOP<MEMO>m\ufeff</STMTTRN></STMTRS></OFX>",
    "qif": f"!Account\nN{ACCOUNT}\n^\n!Type:Bank\nD12/01/2026\nT-5.00\nPSH\u00adOP\nN1\u200b\n^\n"
           "D12/02/2026\nT-6.00\nP\u200b\nMmemo\ufeff\n^\n",
}
REFS = {"csv": [ACCOUNT, LONG[:80]], "ofx": ["check\u200eing-2\u200e34"], "qif": [ACCOUNT]}
# (day, payee and narration, import-id, amount) that 0.6.0 itself booked for these files. Never change one.
BOOKED = {
    "csv": [("01", '"CAF\u00c9\u200b SHOP"', f"csv:{ACCOUNT}/sha256:8a69da38cda7caba", "1.00"),
            ("02", '"\u202eSHOP"', f"csv:{LONG[:80]}/sha256:8b3adbff91d54379", "2.00")],
    "ofx": [("01", '"A\u00adB"', "ofx:check\u200eing-2\u200e34/F\u200b1", "5.00"),
            ("02", '"SH\u00adOP m\ufeff"', "ofx:check\u200eing-2\u200e34/sha256:9ab2c504c98295f9", "6.00")],
    "qif": [("01", '"SH\u00adOP" ""', f"qif:{ACCOUNT}/sha256:30e51bf553d1f010", "5.00"),
            ("02", '"\u200b" "memo\ufeff"', f"qif:{ACCOUNT}/sha256:e794aaaf600aad88", "6.00")],
}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def book(root: Path, kind: str, refs: list[str]) -> Path:
    """A book with one step of this kind, its file in inbox/, and no imported line yet."""
    opened = "".join(f"2026-01-01 open {a}\n" for a in ("Assets:Bank", "Expenses:Uncategorized"))
    write(root / "books.yaml", "books: {home: {main: books/main.beancount, ledger_dir: books}}\n")
    write(root / "books/main.beancount", f'option "operating_currency" "USD"\n{opened}include "imports/*.beancount"\n')
    write(root / "books/imports/empty.beancount", "; none\n")
    options = {"files": [f"inbox/*.{kind}"], "out": f"books/imports/{kind}-{{year}}.beancount",
               "accounts": {ref: {"account": "Assets:Bank"} for ref in refs}}
    if kind == "csv":
        options |= {"date_format": "%m/%d/%Y", "columns": {"date": "Date", "amount": "Amount", "account": "Account",
                                                           "description": "Description"}}
    write(root / "sources.yaml", yaml.safe_dump({
        "steps": [{"id": kind, "connector": kind, "options": options, "feeds": ["bank"], "schedule": "manual",
                   "writes": ["books/imports/*.beancount"]}], "sources": [{"id": "bank", "book": "home"}]}))
    write(root / f"inbox/a.{kind}", FILES[kind])
    load_operations(root)
    return root


def imported(root: Path, kind: str) -> dict:
    pipeline, step = load_step(root, kind)
    return run_step(root, pipeline, step, 14, now=NOW).report


@pytest.mark.parametrize("kind", sorted(FILES))
def test_a_file_that_0_6_0_imported_adds_no_line(tmp_path, kind):
    root = book(tmp_path / "books", kind, REFS[kind])
    ledger = root / f"books/imports/{kind}-2026.beancount"
    write(ledger, "".join(f'2026-12-{day} ! {words}\n  import-id: "{iid}"\n  Assets:Bank  -{amount} USD\n'
                          f"  Expenses:Uncategorized  {amount} USD\n\n" for day, words, iid, amount in BOOKED[kind]))
    before = ledger.read_bytes()
    report = imported(root, kind)
    assert report.get("new", 0) == 0 and report["dupes"] == 2 and not report["alerts"], report
    assert ledger.read_bytes() == before


@pytest.mark.parametrize("kind", sorted(FILES))
def test_a_new_book_gets_the_ids_of_0_6_0_and_text_that_shows(tmp_path, kind):
    """The account key as an alert shows it (with no invisible character) maps the account too."""
    root = book(tmp_path / "books", kind, [clean_text(ref, 80) for ref in REFS[kind]])
    assert imported(root, kind)["new"] == 2
    text = (root / f"books/imports/{kind}-2026.beancount").read_text(encoding="utf-8")
    assert re.findall(r'import-id: "(.*)"', text) == [iid for _, _, iid, _ in BOOKED[kind]]
    heads = [line for line in text.splitlines() if line.startswith("2026-12-")]
    assert len(heads) == 2 and all(line.isprintable() for line in heads), ascii(heads)


# The household lock and the undo


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def test_an_undo_works_after_lock_household_with_the_settings_not_committed(tmp_path):
    root = tmp_path / "books"
    assert init(root, year=2026, household=True)["ok"]
    load_operations(root)
    git(root, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("core.autocrlf", "false")):
        git(root, "config", key, value)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "start")
    settings = root / household.SETTINGS
    first = settings.read_bytes()
    added = ops.run("accounts.add", {"root": str(root), "account": "Expenses:Hobbies:Chess", "dry_run": False,
                                     "commit": True})
    assert added["ok"] and added["written"], added
    said = household.run(root, dry_run=False)["next"]
    assert "changes.undo works before this commit too" in said and "never this one" in said
    assert "clean folder" not in said
    locked = settings.read_bytes()
    assert locked != first and household.SETTINGS in git(root, "status", "--porcelain=v1")
    out = ops.run("changes.undo", {"root": str(root), "dry_run": False})
    assert out["ok"] and out["written"], out
    assert "Expenses:Hobbies:Chess" not in "".join(
        p.read_text(encoding="utf-8") for p in (root / "books").rglob("*.beancount"))
    assert settings.read_bytes() == locked and (root / household.RECORD).is_file()  # Still locked.
    assert household.SETTINGS in git(root, "status", "--porcelain=v1")  # And still not committed.
    # The commit of the settings is never undone: the text of the lock says so.
    git(root, "commit", "-q", "-m", "lock-household", "--", household.SETTINGS)
    with pytest.raises(OpError, match="not data of the books"):
        ops.run("changes.undo", {"root": str(root)})
    household.run(root, unlock=True, dry_run=False)
    assert settings.read_bytes() == first and not (root / household.RECORD).exists()


# CI: what runs, and no silent skip


NODE_HELPERS = ("test_custom_dashboards.py", "test_dashboards_build.py", "test_fava_page_js.py",
                "test_starter_dashboards.py")


def load_module(name: str):
    spec = importlib.util.spec_from_file_location(f"node_helper_{Path(name).stem}", TESTS / name)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name", NODE_HELPERS)
def test_a_node_skip_is_a_failure_when_node_is_required(monkeypatch, name):
    module = load_module(name)
    names = ("_npx_or_skip", "_esbuild_or_skip", "node_or_skip")
    (helper,) = [getattr(module, n) for n in names if hasattr(module, n)]
    monkeypatch.setenv("BOOKBOT_NO_NODE", "1")
    monkeypatch.delenv("BOOKBOT_REQUIRE_NODE", raising=False)
    with pytest.raises(pytest.skip.Exception):
        helper()
    monkeypatch.setenv("BOOKBOT_REQUIRE_NODE", "1")
    with pytest.raises(pytest.fail.Exception, match="BOOKBOT_REQUIRE_NODE=1, but "):
        helper()


def test_each_skip_for_node_goes_through_the_helper_that_can_fail():
    """A new `pytest.skip("node is not here")` would be a silent skip in CI."""
    direct = [f"{path.name}:{call.lineno}" for path in sorted(TESTS.glob("test_*.py")) for call in calls(path)
              if name_of(call) in ("skip", "skipif") and path != Path(__file__).resolve()
              and re.search(r"\b(node|npx|esbuild|BOOKBOT_NO_NODE)\b", ast.unparse(call), re.I)]
    assert direct == []


WINDOWS = """
    test_view test_export test_launch test_mcp_household test_connector_csv test_connector_ofx
    test_connector_qif test_import_rule_roundtrip test_commit_failures test_undo_setup_files
    test_relock_overlap test_import_integrity test_cli_abbrev test_connector_text test_confirm_question
    test_household_lock_atomic test_integration_v061
""".split()
VECTORS = ["test_format_vectors", "test_lock_vector", "test_month_lock"]


def test_the_windows_job_runs_the_files_of_a_household_with_the_settings_of_windows():
    jobs = yaml.safe_load((ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8"))["jobs"]
    assert set(jobs) == {"test", "test-macos", "test-windows", "lint", "secrets"}  # The branch rules name them.
    job = jobs["test-windows"]
    assert job["env"]["PYTHONUTF8"] == "0" and job["timeout-minutes"] == 30
    steps = job["steps"]
    assert "core.autocrlf true" in steps[0]["run"]
    tests = [(step, re.findall(r"tests/bookbot/(\w+)\.py", step["run"])) for step in steps if "pytest" in
             step.get("run", "")]
    (_, files), (utf8, vectors) = tests
    assert set(WINDOWS) <= set(files) and len(files) == len(set(files)) and vectors == VECTORS
    assert not set(files) & set(VECTORS) and utf8["env"] == {"PYTHONUTF8": "1"}
    assert [f for f in files + vectors if not (TESTS / f"{f}.py").is_file()] == []
    for name in ("test", "test-macos"):
        (run,) = [step for step in jobs[name]["steps"] if "pytest" in step.get("run", "")]
        assert run["env"] == {"BOOKBOT_REQUIRE_NODE": "1"} and "-rs" in run["run"], json.dumps(run)
