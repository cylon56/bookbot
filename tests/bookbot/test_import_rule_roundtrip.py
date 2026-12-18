"""Import a file, add a rule for what the person sees, import the next file: the new line of the same shop gets the
category. For each CSV preset (a new one is covered with no new test), and for OFX and QIF. And the preview of
rules.add counts what the rule engine would match. Every name and amount is invented."""

import csv
import datetime as dt
import io
from decimal import Decimal

import pytest
import yaml
from beancount import loader
from beancount.core import data

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.connectors import check_options
from bookbot.connectors.csvfile import PRESETS
from bookbot.connectors.run import load_step, run_step
from bookbot.ops import OpError

NOW = dt.datetime(2026, 12, 7, 6, 37, tzinfo=dt.UTC)
BANK = "Assets:Bank:Checking"
PAY = "Assets:Transfers:Card-Payments"
ACCOUNTS = [BANK, "Assets:Cash", "Assets:Transfers:Uncategorized", PAY, "Liabilities:Card", "Expenses:Uncategorized",
            "Income:Uncategorized", "Expenses:Hobbies", "Expenses:Groceries", "Equity:Opening-Balances"]
SHOP, OTHER = "Corner Shop 12", "Bean Cart"


def csv_text(preset: str, lines: list[tuple[dt.date, str, str]]) -> str:
    """A file that the preset reads, made from the definition of the preset: money out of 1.00, 2.00... for each
    (day, shop, id)."""
    opts = check_options("csv", {"files": ["x"], "out": "x/{year}.beancount", "preset": preset})
    cols = opts.columns
    names = list(dict.fromkeys([
        *opts.header_starts_with.split(","), *opts.header, cols.date, cols.amount, cols.debit, cols.credit,
        cols.direction, *cols.description, *cols.payee, cols.id, *cols.account, cols.currency, cols.balance,
        cols.category, cols.pending, *opts.only_when, *opts.skip_when]))
    names = [n for n in names if n]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    if opts.header_starts_with:
        out.write("A title of the bank\n")
    writer.writerow(names)
    for n, (day, shop, line_id) in enumerate(lines, start=1):
        row = dict.fromkeys(names, "")
        row |= dict.fromkeys([*opts.skip_when, *cols.account], "x")
        row |= {cols.date: day.strftime(opts.date_format[0]), cols.debit: f"{n}.00", cols.category: "Shops",
                cols.amount: f"{'' if opts.money_out == 'positive' or cols.direction else '-'}{n}.00",
                cols.direction: opts.out_values[0], cols.id: line_id, cols.currency: "USD", cols.pending: "posted"}
        row |= dict.fromkeys([*cols.description, *cols.payee], shop)
        row |= {k: v[0] for k, v in opts.only_when.items()}
        writer.writerow([row[n] for n in names])
    return out.getvalue()


def ofx_text(lines) -> str:
    rows = "".join(f"<STMTTRN><DTPOSTED>{d:%Y%m%d}<TRNAMT>-{n}.00<FITID>{i}<NAME>{shop}</STMTTRN>"
                   for n, (d, shop, i) in enumerate(lines, start=1))
    return ("<OFX><STMTRS><CURDEF>USD<BANKACCTFROM><ACCTID>991234<ACCTTYPE>CHECKING</BANKACCTFROM>"
            f"{rows}</STMTRS></OFX>")


def qif_text(lines, code: str) -> str:
    return "!Type:Bank\n" + "".join(f"D{d:%m/%d/%Y}\nT-{n}.00\n{code}{shop}\n^\n"
                                    for n, (d, shop, _) in enumerate(lines, start=1))


KINDS = [*(f"csv:{p}" for p in sorted(PRESETS)), "ofx", "qif", "qif:memo"]


def made(kind: str, lines) -> str:
    name, _, what = kind.partition(":")
    return csv_text(what, lines) if name == "csv" else ofx_text(lines) if name == "ofx" else \
        qif_text(lines, "M" if what else "P")


@pytest.fixture
def repo(tmp_path):
    load_operations(tmp_path)
    root = tmp_path / "repo"
    (root / "books/imports").mkdir(parents=True)
    (root / "books/rules").mkdir()

    def write(name: str, text: str) -> None:
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    write("books.yaml", "books:\n  home: {entity: Home, main: books/main.beancount, ledger_dir: books, "
                        "rules: [books/rules/categorize.yaml]}\n")
    write("books/main.beancount", 'option "operating_currency" "USD"\n' + "".join(
        f"2020-01-01 open {a} USD\n" for a in ACCOUNTS) + "2020-01-01 open Assets:Transfers:Old USD\n"
        "2021-01-01 close Assets:Transfers:Old\n" + 'include "20*.beancount"\ninclude "imports/*.beancount"\n')
    write("books/2026.beancount", "; entries\n")
    write("books/imports/empty.beancount", "; none\n")
    write("books/rules/categorize.yaml", "rules: []\n")
    return root


def connect(root, kind: str) -> None:
    name, _, what = kind.partition(":")
    options = {"files": ["inbox/*"], "out": "books/imports/{year}.beancount", "rules": "books/rules/categorize.yaml",
               "accounts": {"checking-1234": {"account": BANK}} if name == "ofx" else {
                   k: {"account": BANK} for k in ("default", "x", "x - x")}}
    if name == "csv":
        options["preset"] = what
    (root / "sources.yaml").write_text(yaml.safe_dump({
        "steps": [{"id": "bank", "connector": name, "options": options, "feeds": ["bank"], "schedule": "manual",
                   "writes": ["books/imports/*.beancount"]}],
        "sources": [{"id": "bank", "book": "home"}]}), encoding="utf-8")
    (root / "inbox").mkdir(exist_ok=True)


def run(root):
    pipeline, step = load_step(root, "bank")
    return run_step(root, pipeline, step, 14, now=NOW).report


def entries(root) -> list:
    found, errors, _ = loader.load_file(str(root / "books/main.beancount"))
    assert errors == []
    return [e for e in found if isinstance(e, data.Transaction)]


def add_rule(root, payee: str, account: str = "Expenses:Hobbies", **more) -> dict:
    return ops.run("rules.add", {"root": str(root), "payee": payee, "account": account, **more})


@pytest.mark.parametrize("kind", KINDS)
def test_a_rule_for_what_the_person_sees_takes_the_next_line_of_the_same_shop(repo, kind):
    connect(repo, kind)
    first = [(dt.date(2026, 11, 3), SHOP, "T1"), (dt.date(2026, 11, 4), OTHER, "T2")]
    (repo / "inbox/nov.txt").write_text(made(kind, first), encoding="utf-8", newline="\n")
    report = run(repo)
    assert report["new"] == 2 and not report["alerts"], report
    items = ops.run("review.list", {"root": str(repo)})["items"]
    (line,) = [i for i in items if SHOP in (i["payee"], i["narration"])]
    seen = line["payee"] or line["narration"]  # What the dashboards and the review show as the payee.
    dry = add_rule(repo, seen)
    assert dry["ok"] and dry["matched_count"] == 1 and dry["waiting_count"] == 1, dry
    assert add_rule(repo, seen, dry_run=False)["written"]
    second = [(dt.date(2026, 12, 1), SHOP, "T3"), (dt.date(2026, 12, 2), OTHER, "T4")]
    (repo / "inbox/dec.txt").write_text(made(kind, second), encoding="utf-8", newline="\n")
    assert run(repo)["new"] == 2
    new = {e.payee or e.narration: e for e in entries(repo) if e.date.month == 12}
    assert new[SHOP].flag == "*" and [p.account for p in new[SHOP].postings] == [BANK, "Expenses:Hobbies"]
    assert new[OTHER].flag == "!" and new[OTHER].postings[1].account == "Expenses:Uncategorized"
    again = run(repo)
    assert again.get("new", 0) == 0 and again["dupes"] == 4 and len(entries(repo)) == 4


def ledger(root, text: str) -> None:
    (root / "books/2026.beancount").write_text(text, encoding="utf-8", newline="\n")


def entry(day: str, head: str, other: str = "Expenses:Groceries", meta: str = "", amount: str = "5.00") -> str:
    return f"2026-11-{day} {head}\n{meta}  {BANK}  -{amount} USD\n  {other}  {amount} USD\n\n"


def test_the_preview_and_the_engine_agree_for_each_line(repo):
    """Each line of the ledger as the connector posts it, against the rule as it is written: the preview counts the
    line when, and only when, the engine matches it."""
    from bookbot.connectors.post import RULE_FORMAT, RULE_PROFILE
    from bookbot.rules import Candidate, parse_rules

    heads = [("* ", SHOP, "x"), ("* ", "", SHOP), ("! ", "", "corner  SHOP 12"), ("* ", "   ", SHOP),
             ("* ", OTHER, SHOP), ("* ", SHOP + " B", ""), ("* ", "", "x " + SHOP),
             ("* ", "", "(no description)"), ("* ", "", "QIF entry")]
    ledger(repo, "".join(entry(f"{n:02}", f'{flag}"{payee}" "{narration}"') for n, (flag, payee, narration)
                         in enumerate(heads, start=1)))
    out = add_rule(repo, SHOP)
    rules = parse_rules([{"id": "r", "payee_exact": SHOP, "to": "Expenses:Hobbies"}], RULE_FORMAT, RULE_PROFILE)
    hits = [n for n, (_, payee, narration) in enumerate(heads, start=1) if rules.first_match(Candidate(
        text={"payee": payee, "narration": narration}, amount=Decimal(5), date=dt.date(2026, 11, n)))]
    assert hits == [1, 2, 3, 4] and out["matched_count"] == 4 and out["waiting_count"] == 1
    assert [x[:10] for x in out["matched_examples"]] == [f"2026-11-0{n}" for n in reversed(hits)]
    assert [c[:10] for c in out["conflicts"]] == ["2026-11-04", "2026-11-02", "2026-11-01"]
    assert SHOP in out["matched_examples"][-1] and "when the bank gives no payee, whose description is" in \
        " ".join(out["previews"])


def test_an_entry_that_a_rule_renamed_counts_by_the_text_of_the_bank(repo):
    ledger(repo, entry("01", '* "Coffee at the corner"', meta=f'  raw-description: "{SHOP}"\n'))
    assert add_rule(repo, SHOP)["matched_count"] == 1 and add_rule(repo, "Coffee at the corner")["matched_count"] == 0


def test_a_regex_rule_for_a_line_with_no_payee_is_named(repo):
    (repo / "books/rules/categorize.yaml").write_text(
        'rules:\n  - {id: end, payee: "shop 12$", to: Expenses:Groceries}\n  - {id: no, payee: "^x", to: '
        "Expenses:Groceries}\n", encoding="utf-8")
    assert add_rule(repo, SHOP)["also_matching"] == ["end (to Expenses:Groceries)"]


@pytest.mark.parametrize("text", ["(no description)", "QIF entry", " qif  ENTRY ", "(No Description)"])
def test_a_placeholder_is_never_a_rule(repo, text):
    from bookbot.connectors.post import RULE_FORMAT, RULE_PROFILE
    from bookbot.rules import Candidate, parse_rules

    with pytest.raises(OpError, match="the bank gives no name for a line"):
        add_rule(repo, text)
    rules = parse_rules([{"id": "r", "payee_exact": text, "to": "Expenses:Hobbies"}], RULE_FORMAT, RULE_PROFILE)
    for line in ({"payee": "", "narration": text}, {"payee": text, "narration": ""}, {"payee": text, "narration": "x"}):
        assert rules.first_match(Candidate(text=line, amount=Decimal(1), date=dt.date(2026, 1, 1))) is None


def test_lines_with_no_text_wait_when_the_file_gives_none(repo):
    connect(repo, "qif")
    (repo / "books/rules/categorize.yaml").write_text(
        'rules:\n  - {id: r, payee_exact: "QIF entry", to: Expenses:Hobbies}\n', encoding="utf-8")
    (repo / "inbox/a.txt").write_text("!Type:Bank\nD11/03/2026\nT-1.00\n^\n", encoding="utf-8")
    assert run(repo)["new"] == 1 and [e.flag for e in entries(repo)] == ["!"]


def test_a_rule_to_a_transfer_account_is_a_transfer_and_not_spending(repo):
    connect(repo, "qif")
    ledger(repo, entry("01", '* "CARD PAYMENT"', PAY) + entry("02", '* "CARD PAYMENT"')
           + entry("03", '! "CARD PAYMENT"', "Expenses:Uncategorized"))
    out = add_rule(repo, "CARD PAYMENT", PAY)
    text = " ".join(out["previews"])
    assert "a transfer, not spending" in text and "refund" not in text and f"-> {PAY}" in text
    assert (out["matched_count"], out["conflict_count"], out["waiting_count"]) == (3, 1, 1)
    assert out["conflicts"][0].startswith("2026-11-02") and out["matched_examples"][-1].endswith(f"-5.00 USD  -> {PAY}")
    assert add_rule(repo, "CARD PAYMENT", PAY, dry_run=False)["written"]
    (repo / "inbox/a.txt").write_text(qif_text([(dt.date(2026, 12, 1), "Card Payment", "")], "P"), encoding="utf-8")
    assert run(repo)["new"] == 1
    last = entries(repo)[-1]
    assert last.flag == "*" and [p.account for p in last.postings] == [BANK, PAY]
    assert "a transfer" not in " ".join(add_rule(repo, SHOP)["previews"])


@pytest.mark.parametrize("account, why", [
    ("Assets:Cash", "not 'Assets:Cash'"), (BANK, "a transfer account"), ("Liabilities:Card", "a transfer account"),
    ("Equity:Opening-Balances", "a transfer account"), ("Expenses:Uncategorized", "lines that wait"),
    ("Assets:Transfers:Uncategorized", "an Expenses or Income account"), ("Assets:Transfers:Nope", "no open entry"),
    ("Assets:Transfers:Old", "was closed on 2021-01-01"), ("Expenses:Nope", "no open entry"),
])
def test_any_other_target_is_still_refused(repo, account, why):
    with pytest.raises(OpError, match=why):
        add_rule(repo, SHOP, account)
