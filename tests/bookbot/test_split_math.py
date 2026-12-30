"""The amounts of a split bill (bookbot/starter/dashboards/src/kit/money.tsx), run in Node and checked with Decimal: 1
to 20 parts, totals from 0.01 to 9,999,999.99, refunds, and what a person types or pastes. The sum is exact every
time."""

import json
import os
import random
import re
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import NoReturn

import pytest

from bookbot.dashboards import build, render

MONEY = Path(__file__).resolve().parents[2] / "bookbot/starter/dashboards/src/kit/money.tsx"
CENT = Decimal("0.01")


def _no_node(why: str = "npx or esbuild is not available here") -> NoReturn:
    """Skip, or fail with BOOKBOT_REQUIRE_NODE=1 (the CI jobs that have Node): no such test is skipped unseen."""
    if os.environ.get("BOOKBOT_REQUIRE_NODE") == "1":
        pytest.fail(f"BOOKBOT_REQUIRE_NODE=1, but {why}")
    pytest.skip(why)


def _npx_or_skip() -> str | None:
    if os.environ.get("BOOKBOT_NO_NODE"):
        _no_node()
    npx = build.find_npx()
    try:
        probe = subprocess.run([*build.esbuild_command(npx), "--version"], capture_output=True, text=True, timeout=60,
                               env=build.node_env(npx), check=False, encoding="utf-8", errors="replace")
    except OSError:
        _no_node()
    if probe.returncode != 0:
        _no_node()
    return npx


RUN = """
import { readFileSync } from "node:fs";
const money = await import(process.argv[2]);
const calls = JSON.parse(readFileSync(process.argv[3], "utf-8"));
console.log(JSON.stringify(calls.map(([name, ...args]) => money[name](...args) ?? null)));
"""


@pytest.fixture(scope="module")
def money(tmp_path_factory):
    """run(calls): each call is [name of a function of money.tsx, its arguments]. The results, in the same order."""
    npx = _npx_or_skip()
    env, tmp = render.render_env(npx), tmp_path_factory.mktemp("money")
    out = tmp / "money.mjs"
    subprocess.run([*build.esbuild_command(npx), str(MONEY), "--bundle", "--format=esm", "--log-level=error",
                    f"--outfile={out}"], check=True, env=env, timeout=180)
    script, given = tmp / "run.mjs", tmp / "calls.json"
    script.write_text(RUN, encoding="utf-8", newline="\n")

    def run(calls: list) -> list:
        given.write_text(json.dumps(calls), encoding="utf-8", newline="\n")
        done = subprocess.run([render.find_node(npx), str(script), out.as_uri(), str(given)], capture_output=True,
                              text=True, timeout=120, env=env, check=False, encoding="utf-8", errors="replace")
        assert done.returncode == 0, done.stderr[-2000:]
        return json.loads(done.stdout)

    return run


def text_of(cents: int) -> str:
    return format(Decimal(cents) * CENT, ".2f")


def test_the_file_has_no_import_and_no_fraction():
    """It holds whole cents only: a number with a fraction comes in at one place (toCents)."""
    source = MONEY.read_text(encoding="utf-8")
    code = re.sub(r"//.*", "", source)
    assert "import" not in code and "parseFloat" not in code and "toFixed" not in code
    assert code.count("* 100") == 3 and re.search(r"function toCents.*?\* 100.*?\* 100.*?^}", code, re.S | re.M)


@pytest.mark.node
def test_what_a_person_types_or_pastes_is_read_exactly(money):
    good = {"12.50": 1250, "12": 1200, "12.5": 1250, "0.01": 1, ".5": 50, "5.": 500, "0": 0, "0.00": 0, "$12.50": 1250,
            " $ 1,234.56 ": 123456, "1,234": 123400, "1,234,567.89": 123456789, "9,999,999.99": 999999999,
            "1 234.50": 123450, "1\u00a0234,50": 123450, "1.234,56": 123456, "12,50": 1250, "12,5": 1250,
            "1.234.567": 123456700, "1'234.50": 123450, "€12,50": 1250, "12.50€": 1250, "£3": 300, "１２.５０": 1250,
            "\t7.25\n": 725, "007.10": 710}
    bad = ["", " ", "$", ".", ",", "-5", "$-5", "(5.00)", "5-", "1e3", "abc", "12.50 USD", "1.234", "12.345", "0,123",
           "1,23,456", "1,2345.00", "1.2.3", "12,345,67", "1,234.567", "1..2", "--1", "NaN", "Infinity", "0x10",
           "9" * 30, "<b>5</b>", "5;6", "1/2"]
    got = money([["parseCents", t] for t in [*good, *bad]])
    assert dict(zip(good, got, strict=False)) == good
    assert dict(zip(bad, got[len(good):], strict=True)) == dict.fromkeys(bad)


@pytest.mark.node
def test_an_amount_of_the_books_becomes_the_same_cents_as_decimal(money):
    rng = random.Random(7)
    texts = [text_of(rng.choice([1, -1]) * rng.randint(0, 999999999)) for _ in range(3000)]
    texts += ["0.01", "-0.01", "9999999.99", "-9999999.99", "1.005", "-1.005", "2.675", "0.1", "0.29", "1.15", "8.2"]

    def cents(text: str) -> int:
        n = Decimal(text) / CENT
        return int(n.quantize(Decimal(1), rounding="ROUND_HALF_UP"))

    want = [cents(t) for t in texts]
    assert money([["toCents", t] for t in texts]) == want
    assert money([["toCents", float(t)] for t in texts]) == want  # As a query gives it: a number of JSON.
    assert money([["centsText", c] for c in want]) == [text_of(c) if c or t[0] != "-" else "0.00"
                                                      for c, t in zip(want, texts, strict=True)]
    assert money([["toCents", x] for x in ("", None, "n/a", "1,5")]) == [None] * 4


def cases(rng: random.Random):
    """(total in cents, rows, what each touched row has): 1 to 20 parts, with a comma, a space or a pasted sign."""
    totals = [1, 2, 99, 100, 101, 999999999]
    for n in range(1, 21):
        for total in [*totals, *(rng.randint(1, 999999999) for _ in range(12))]:
            cuts = sorted(rng.randint(0, total) for _ in range(n - 1))
            parts = [b - a for a, b in zip([0, *cuts], [*cuts, total], strict=True)]
            shown = [rng.choice([text_of(p), f"{p // 100:,}.{p % 100:02d}", f"${p // 100:,}.{p % 100:02d}",
                                 f" $ {text_of(p)} "]) for p in parts]
            yield total, parts, [{"category": f"Expenses:C{rng.randint(1, 6)}", "text": t, "touched": True}
                                 for t in shown]


@pytest.mark.node
def test_the_parts_add_up_to_the_total_in_every_case(money):
    rng = random.Random(42)
    # free: the row that the person did not touch, so it fills itself.
    every = [(total, parts, rows, rng.randrange(len(rows))) for total, parts, rows in cases(rng)]
    assert len(every) == 20 * 18
    calls = []
    for total, _, rows, free in every:
        auto = [{**r, "text": "", "touched": False} if i == free else r for i, r in enumerate(rows)]
        filled = [{**r, "text": ""} if i == free else r for i, r in enumerate(rows)]
        calls += [["rowCents", rows, total], ["leftOf", rows, total], ["splitParts", rows, total],
                  ["rowCents", auto, total], ["leftOf", auto, total], ["fillRow", filled, free, total],
                  ["leftOf", filled, total], ["splitProblem", rows, total]]
    got = iter(money(calls))
    for total, parts, rows, free in every:
        cents, left, merged, auto, auto_left, filled, open_left, problem = (next(got) for _ in range(8))
        assert cents == parts and left == 0 and problem == ""
        assert auto == parts and auto_left == 0  # The row that nobody touched takes exactly the rest.
        # The parts that are saved: one for each category, none of zero, and the sum of the texts is the total.
        assert len({p["category"] for p in merged}) == len(merged) and all(p["cents"] > 0 for p in merged)
        assert sum(Decimal(text_of(p["cents"])) for p in merged) == Decimal(total) * CENT
        want: dict[str, int] = {}
        for row, n in zip(rows, parts, strict=True):
            want[row["category"]] = want.get(row["category"], 0) + n
        assert {p["category"]: p["cents"] for p in merged} == {k: v for k, v in want.items() if v}
        # Fill remaining: the row takes what is left, as a text with two digits after the point.
        assert open_left == parts[free]
        assert filled[free]["text"] == (text_of(parts[free]) if parts[free] else "")
        assert [r for i, r in enumerate(filled) if i != free] == [r for i, r in enumerate(rows) if i != free]


@pytest.mark.node
def test_what_is_left_and_what_is_too_much(money):
    def row(text: str, touched: bool = True, category: str = "Expenses:A") -> dict:
        return {"category": category, "text": text, "touched": touched}

    total = 10000
    over = [row("60"), row("50")]
    got = money([
        ["leftOf", over, total], ["splitProblem", over, total],
        ["leftOf", [row("60"), row("")], total], ["splitProblem", [row("60"), row("")], total],
        ["leftOf", [row("60"), row("", False), row("50")], total],  # The free row never goes below zero.
        ["splitProblem", [row("60"), row("40", category="")], total],
        ["splitProblem", [row("100"), row("0", category="")], total],  # A row of zero needs no category: it goes.
        ["splitParts", [row("100"), row("0", category="Expenses:B")], total],
        ["splitProblem", [row("60"), row("4o")], total],
        ["rowCents", [row("60"), row("", False), row("", False)], total],  # Only the last free row fills itself.
        ["fillRow", over, 1, total], ["fillRow", [row("60"), row("", False), row("", False)], 1, total],
    ])
    assert got[0] == -1000 and got[1] == "The parts do not add up to the total yet."
    assert got[2] == 4000 and got[3] == got[1] and got[4] == -1000
    assert got[5] == "Choose a category for each part." and got[6] == ""
    assert got[7] == [{"category": "Expenses:A", "cents": 10000}]
    assert "not a number" in got[8] and got[9] == [6000, 0, 4000]
    assert got[10] == [row("60"), row("40.00")]
    assert got[11] == [row("60"), row("40.00"), row("", False)]
