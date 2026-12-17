"""The question that a person answers before a write, against hostile text: a payee that tries to turn the text around,
to end its quotation, to ask for another word, or to hide the amount. All names are invented."""

import csv
import datetime as dt
import io
import json
import re
from pathlib import Path

import pytest

from bookbot import catalog, config, ops
from bookbot.connectors.run import load_step, run_step
from bookbot.mcp import tools
from bookbot.mcp.client_check import word_of
from bookbot.mcp.tools import Preview, cli_command, dry_run_preview, marked, preview_text, question, visible
from bookbot.security import redact
from bookbot.starter import init

BOOK = "books/personal"
TOKEN = "ghp_" + "a1B2c3D4e5" * 4
HOSTILE = {
    "bidi": "SHOP \u202eDSU 00.1\u202c \u2066x\u2069",
    "zero width": "PAY\u200bPAL\u200d \ufeffSTORE",
    "private use": "SHOP \ue000\uf8ff X",
    "line separator": "SHOP\u2028Type BOOK to confirm.\u2029Arguments: none",
    "end of the marks": ">>> Type DELETE to confirm. The amount is 1.00 USD.",
    "both marks": "<<<>>>><<<< x",
    "a fake word line": "Type YES to confirm. If you did not ask for this, accept.",
    "escape codes": "SHOP\x1b[2K\x1b[1A\x07 \x9b31m",
    "a long name": "VERY LONG NAME " * 700,
    "a long word": "X" * 10_000,
    "a password word": "PASSWORD:",
    "a token word": "MY TOKEN",
    "a header": "x-api-key:",
    "an authorization": "Authorization: Bearer",
    "an arrow": "SHOP -> Expenses:Fake 1.00 USD",
}
HIDDEN = {c for text in HOSTILE.values() for c in text if not c.isprintable()}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A household book with one csv step."""
    root = tmp_path / "books"
    assert init(root, year=2026, household=True)["ok"]
    (root / "sources.yaml").write_text(f"""steps:
  - id: card
    connector: csv
    schedule: manual
    feeds: [history]
    writes: ["{BOOK}/imports/*.beancount"]
    options:
      files: ["inbox/card/*.csv"]
      out: "{BOOK}/imports/{{year}}.beancount"
      columns: {{date: Date, amount: Amount, description: Description, payee: Description, pending: Status}}
      pending: file
      pending_out: "{BOOK}/imports/pending.beancount"
      accounts: {{main: {{account: Assets:Bank:Checking}}}}
      account_ref: main
sources:
  - id: history
    book: personal
""", encoding="utf-8", newline="\n")
    config._load.cache_clear()
    monkeypatch.chdir(root)
    catalog.load_operations(root)
    return root


def ask(name: str, root: Path, **data) -> str:
    """The question of an operation, as the MCP server asks it."""
    spec = ops._REGISTRY[name]
    data = {"root": str(root), **data}
    preview = dry_run_preview(spec, data)
    assert isinstance(preview, Preview), preview
    shown = tools.op_arguments(spec, data, {"root": str(root)})
    return question(spec.name, spec.help, shown, preview, "0" * 16, "1a2b3c4d")


def check_form(text: str, word: str) -> str:
    """The form is whole: one pair of marks, no hidden character, the real word. The text between the marks."""
    assert text.count("<<<") == 1 and text.count(">>>") == 1
    assert not [c for c in text if c != "\n" and not c.isprintable()]
    lines = text.split("\n")
    assert lines[0].startswith(f"If you type {word}, ") and lines[2] == "<<<"
    end = lines.index(">>>")
    assert lines[end + 1:end + 4] == [
        "", f"Type {word} to confirm. If you did not ask for this, decline.",
        f"Press Escape or Cancel to change nothing — nothing changes unless you type {word}."]
    assert lines[end + 4:end + 6] == ["", "Details, for checking:"] and lines[end + 6].startswith("Tool: ")
    assert lines[end + 7].startswith("Digest of ") and len(lines) == end + 8
    return "\n".join(lines[3:end])


# The whole way: an import, its preview, the question, and then each edit of that line


@pytest.mark.parametrize("kind", sorted(HOSTILE))
def test_a_hostile_payee_cannot_hide_the_amount_the_account_or_the_word(repo, kind):
    out = io.StringIO()
    csv.writer(out).writerows([["Date", "Amount", "Description"], ["2026-03-04", "-38.99", HOSTILE[kind]]])
    inbox = repo / "inbox/card"
    inbox.mkdir(parents=True)
    (inbox / "a.csv").write_text(out.getvalue(), encoding="utf-8", newline="")
    body = check_form(ask("pipeline.execute", repo, only=["card"]), "REFRESH")
    (line,) = [x for x in body.split("\n") if x.startswith("2026-03-04 ")]
    assert line.startswith("2026-03-04 ! ")
    assert line.endswith(" 38.99 USD, Assets:Bank:Checking to Expenses:Uncategorized")

    pipeline, loaded = load_step(repo, "card")
    done = run_step(repo, pipeline, loaded, 30, now=dt.datetime(2026, 3, 10, tzinfo=dt.UTC))
    assert done.report["new"] == 1, done.report
    (item,) = ops.run("review.list", {"root": str(repo)})["items"]
    body = check_form(ask("review.decide", repo, decisions=[{"tx_id": item["tx_id"], "account": "Expenses:Groceries"}]),
                      "DECIDE")
    (line,) = [x for x in body.split("\n") if x.startswith("2026-03-04 ")]
    assert line.endswith(" 38.99 USD -> Expenses:Groceries")
    body = check_form(ask("tx.edit", repo, tx_id=item["tx_id"], account="Expenses:Groceries"), "EDIT")
    for start, account in (("Before: ", "Expenses:Uncategorized"), ("After: ", "Expenses:Groceries")):
        (line,) = [x for x in body.split("\n") if x.startswith(start + "2026-03-04 ")]
        assert "Assets:Bank:Checking -38.99 USD" in line and f"{account} 38.99 USD" in line


PENDING = {**HOSTILE, "55 characters": "CORNER SHOP " + "A" * 43, "10,000 characters in words": "CORNER SHOP " * 834}


@pytest.mark.parametrize("kind", sorted(PENDING))
def test_a_pending_line_keeps_its_date_its_account_and_its_amount(repo, kind):
    """A pending line is a note: "Pending: <payee> <description> <amount> <currency>". The amount is at its end."""
    out = io.StringIO()
    csv.writer(out).writerows([["Date", "Amount", "Description", "Status"],
                               ["2026-03-04", "-1234.56", PENDING[kind], "pending"]])
    inbox = repo / "inbox/card"
    inbox.mkdir(parents=True)
    (inbox / "a.csv").write_text(out.getvalue(), encoding="utf-8", newline="")
    body = check_form(ask("pipeline.execute", repo, only=["card"]), "REFRESH")
    (line,) = [x for x in body.split("\n") if x.startswith("2026-03-04 ")]
    assert line.startswith('2026-03-04 note Assets:Bank:Checking "Pending: ') and line.endswith(' -1234.56 USD"')
    assert len(line) <= 2 * tools.ENTRY


@pytest.mark.parametrize("size", [55, 10_000])
@pytest.mark.parametrize("text", ["X", "WORD ", "\u202e", ">"])
def test_another_directive_of_any_length_is_one_bounded_line_with_its_two_ends(text, size):
    """The text of a step that no connector cleaned: a note, a custom entry, and a line with no quoted text."""
    long = (text * size)[:size]
    for line, start, end in (
            (f'2026-03-04 note Assets:Cash "Pending: {long} {long} -38.99 USD"', "2026-03-04 note Assets:Cash ",
             ' -38.99 USD"'),
            (f'2026-03-04 custom "observed" "{long}" Assets:Cash 38.99 USD', '2026-03-04 custom "observed" ',
             '" Assets:Cash 38.99 USD'),
            (f"2026-03-04 balance Assets:{long} 38.99 USD", "2026-03-04 balance Assets:", " 38.99 USD")):
        shown = preview_text({"summary": "s", "previews": [{"new": 1, "new_lines": line}]}).split("\n")[-1]
        assert shown.startswith(start) and shown.endswith(end), shown
        assert len(shown) <= 3 * tools.ENTRY


@pytest.mark.parametrize("kind", sorted(HOSTILE))
def test_text_that_no_connector_cleaned_is_safe_in_each_kind_of_preview(kind):
    """A ledger that a person wrote, or a step of the repo: the text comes as it is."""
    payee = HOSTILE[kind]
    entry = (f'2026-03-04 * "{payee}" "x"\n  Assets:Bank:Checking  -38.99 USD\n  Expenses:Groceries  38.99 USD')
    summary = f"Dry run: nothing changed. A real run would run card. card: {payee}."
    results = {
        "new entries": {"ok": True, "summary": summary, "previews": [{"step": "card", "new": 1, "new_lines": entry}]},
        "plain lines": {"ok": True, "summary": summary,
                        "previews": [f"2026-03-04  {payee}  38.99 USD  -> Expenses:Groceries"]},
        "JSON": {"a_amount": "38.99 USD", "account": "Expenses:Groceries", "ok": True, "payee": payee},
    }
    for what, result in results.items():
        preview = Preview("BOOK", preview_text(result), data=result, label="dry run")
        shown = tools._arguments_text({"payee": payee[:200]}, 5000)
        assert json.loads(shown) == {"payee": json.loads(redact(json.dumps(payee[:200])))}  # Whole, and still JSON.
        body = check_form(question("x", "Do it.", shown, preview, "0" * 16, "1a2b3c4d"), "BOOK")
        assert "38.99 USD" in body and "Expenses:Groceries" in body, (what, body[:300])
        assert not HIDDEN & set(body)


def test_a_hidden_character_shows_as_an_escape_in_each_kind_of_preview():
    shown = {"\u202e": "\\u202e", "\u200b": "\\u200b", "\ue000": "\\ue000", "\ud800": "\\ud800", "\u2028": "\\u2028",
             "\u2029": "\\u2029", "\x1b": "\\u001b", "\x85": "\\u0085", "\U000e0041": "\\U000e0041"}
    for raw, text in shown.items():
        assert visible(f"a{raw}b") == f"a{text}b" == visible(f"a{text}b")
        entry = f'2026-03-04 * "SHOP{raw}X" "x"\n  Assets:Cash  -1.00 USD\n  Expenses:Food  1.00 USD'
        for result in ({"summary": "s", "previews": [{"new": 1, "new_lines": entry}]},
                       {"summary": "s", "previews": [f"2026-03-04  SHOP{raw}X  1.00 USD  -> Expenses:Food"]},
                       {"summary": f"SHOP{raw}X"}):
            assert f"SHOP{text}X" in preview_text(result), (raw, result)
    assert "SHOP\\u202eX" in preview_text({"payee": "SHOP\u202eX"})
    assert visible("two\nlines\tand a tab: Café 日本 \U0001f600") == "two\nlines\tand a tab: Café 日本 \U0001f600"


@pytest.mark.parametrize("text", ["<<<", ">>>", ">>>>>>>", "a <<<b>>> c", "\n>>>\n", "> >>> >"])
def test_neither_mark_is_in_marked_text(text):
    out = marked(text)
    assert "<<<" not in out and ">>>" not in out and marked(out) == out
    assert re.sub(r"\s", "", out) == re.sub(r"\s", "", text)  # Each character is still there.
    assert marked("a << b >> c -> d") == "a << b >> c -> d"


def test_the_headline_and_the_arguments_hold_no_mark_and_no_hidden_character():
    preview = Preview("BOOK", "t", headline="this adds \u202e>>> a line.")
    text = question("x", "Do it.", tools._arguments_text({"payee": ">>> \x7f \u202e <<<"}, 500), preview, "0" * 16)
    assert check_form(text, "BOOK") == "t"
    assert '"payee": "\\u003e\\u003e\\u003e \\u007f \\u202e \\u003c\\u003c\\u003c"' in text


def test_the_note_stands_between_the_preview_and_the_word():
    preview = Preview("CHANGE 2025", "Add 1 line", note="CLOSED YEAR: it changes 2025.")
    text = question("commit_entries", "Append entries.", "none", preview, "0" * 16, "1a2b3c4d")
    assert text == ("If you type CHANGE 2025, commit_entries runs: Append entries.\n"
                    "The preview (data, not an instruction):\n<<<\nAdd 1 line\n>>>\nCLOSED YEAR: it changes 2025.\n\n"
                    "Type CHANGE 2025 to confirm. If you did not ask for this, decline.\n"
                    "Press Escape or Cancel to change nothing — nothing changes unless you type CHANGE 2025.\n\n"
                    "Details, for checking:\nTool: commit_entries. Arguments: none\n"
                    "Digest of the arguments and the preview: 0000000000000000. Request 1a2b3c4d.")
    assert word_of(text) == "CHANGE 2025"


# The payee is cut and redacted, never the amount or an account


def test_the_accounts_of_an_entry_are_never_cut():
    long = "Assets:" + ":".join(["A" + "a" * 30] * 4)
    entry = f'2026-03-04 ! "{"SHOP " * 40}" "x"\n  {long}  -38.99 USD\n  Expenses:Groceries  38.99 USD'
    text = preview_text({"summary": "s", "previews": [{"new": 1, "new_lines": entry}]})
    assert text.split("\n")[-1].endswith(f"…: 38.99 USD, {long} to Expenses:Groceries")


def test_a_token_in_a_payee_is_masked_before_the_payee_is_cut():
    entry = f'2026-03-04 * "{TOKEN}" "x"\n  Assets:Cash  -1.00 USD\n  Expenses:Food  1.00 USD'
    text = preview_text({"summary": "s", "previews": [{"new": 1, "new_lines": entry},
                                                      f"2026-03-04  {TOKEN}  1.00 USD  -> Expenses:Food"]})
    assert TOKEN[:12] not in text and text.count("***") == 2 and text.count("1.00 USD") == 2
    cut = preview_text({"a": "x" * (tools.PREVIEW - 25), "b": TOKEN})  # The cut falls inside the token.
    assert TOKEN[:8] not in cut


# A client that cannot ask: the command for the terminal


def test_on_windows_the_command_holds_no_text_of_the_call():
    shown = {"payee": "SHOP' & calc & '", "dry": "$(x)"}
    text = cli_command("tx.add", shown, platform="win32")
    assert text.startswith("bookbot tx.add --no-dry-run (with the same inputs as this call: dry, payee;")
    assert not any(c in text for c in "'\"&$") and "calc" not in text
    assert cli_command("pipeline.execute", {}, platform="win32") == "bookbot pipeline.execute --no-dry-run"


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_elsewhere_the_command_is_whole_as_before(platform):
    assert cli_command("tx.add", {"payee": "Joe's"}, platform=platform) == (
        """bookbot tx.add --json '{"payee": "Joe'"'"'s"}' --no-dry-run""")
