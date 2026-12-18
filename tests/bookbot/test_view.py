"""`bookbot view`: one static, read-only HTML page of the books.

- No <script>, no event handler, no request (a strict CSP), and every text of the books escaped.
- Accessible: a skip link, landmarks, headings in order, a label on each chart and its numbers in a table, light and
  dark themes with text contrast of 4.5:1 or more, a print style.
- An empty book gets a calm first-steps card, not an error or a broken chart.
- The default file is in .ingest/ (git ignores it), mode 0600; the browser opens only when the person runs the command.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import pytest

from bookbot import export, view
from bookbot.testing import make_repo

LEDGER = r"""2026-01-01 open Assets:Bank USD
2026-01-01 open Liabilities:Card USD
2026-01-01 open Income:Job USD
2026-01-01 open Expenses:Food:Groceries USD
2026-01-01 open Expenses:Taxes:State USD
2026-01-01 open Expenses:Uncategorized

2026-01-10 * "Job" "Pay"
  Assets:Bank        1000.00 USD
  Income:Job        -1000.00 USD

2026-02-10 * "Job" "Pay"
  Assets:Bank        1000.00 USD
  Income:Job        -1000.00 USD

2026-02-11 * "<script>alert('x')</script>" "<img src=x onerror=alert(1)>"
  Expenses:Food:Groceries  42.00 USD
  Liabilities:Card        -42.00 USD

2026-02-12 * "State" "Tax"
  Expenses:Taxes:State 100.00 USD
  Assets:Bank         -100.00 USD

2026-02-13 ! "\" onmouseover=\"alert(2)" "Card line"
  category: "Shop</td><script>"
  Expenses:Uncategorized 9.99 USD
  Liabilities:Card       -9.99 USD
"""

SPEC = """pages:
- id: food
  name: Food <b>bold</b>
  panels:
  - kind: kpi_total
    title: Groceries <script>x</script>
    accounts: [Expenses:Food]
  - kind: monthly_trend
    title: By month
    accounts: [Expenses:Food]
    months: 6
  - kind: category_breakdown
    title: Breakdown
    accounts: [Expenses]
  - kind: yoy_comparison
    title: Year on year
    accounts: [Expenses:Food]
  - kind: top_expenses
    title: Largest
    accounts: [Expenses]
    limit: 3
"""


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "books", books={"home": LEDGER}, files={"home/custom-dashboards.yaml": SPEC})


def run(*argv, opener=None) -> tuple[int, str, list[str]]:
    opened: list[str] = []
    code = view.main([*map(str, argv)], opener=opener or (lambda url: opened.append(url) or True))
    return code, "", opened


def page_of(repo) -> str:
    return view.render_html(view.view_data(repo, "home"))


# The command


def test_view_writes_the_default_file_in_the_state_folder_and_opens_it(repo, capsys):
    code, _, opened = run("--root", repo)
    out = capsys.readouterr().out
    path = (repo / ".ingest/bookbot-view-home.html").resolve()
    assert code == 0 and path.is_file()
    assert opened == [path.as_uri()]
    assert str(path) in out and "Opening it in your browser." in out
    assert "Read-only snapshot — nothing on this page can change your books." in out
    assert "bookbot fava --read-only" in out and "1 line waits for a decision" in out
    assert (repo / ".ingest/.gitignore").read_text(encoding="utf-8").strip() == "*"
    if sys.platform != "win32":
        assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_no_browser_opens_nothing_and_json_says_where(repo, capsys):
    code, _, opened = run("--root", repo, "--no-browser", "--json")
    res = json.loads(capsys.readouterr().out)
    assert code == 0 and opened == [] and res["ok"] and not res["opened"]
    assert res["file"].endswith("bookbot-view-home.html") and res["waiting"] == 1
    assert "Read-only snapshot" in res["message"]


def test_a_custom_out_file(repo, tmp_path, capsys):
    target = tmp_path / "elsewhere" / "my-books.html"
    code, _, opened = run("--root", repo, "--out", target, "--no-browser")
    assert code == 0 and target.is_file() and opened == []
    assert not (repo / ".ingest/bookbot-view-home.html").exists()


@pytest.mark.parametrize("where", ["page.txt", ".git/page.html", ".claude/page.html", "home"])
def test_a_bad_out_is_refused(repo, capsys, where):
    code, _, opened = run("--root", repo, "--out", repo / where, "--no-browser")
    err = capsys.readouterr().err
    assert code == 2 and err.startswith("bookbot view:") and opened == []


def test_a_link_at_the_out_path_is_refused(repo, tmp_path, capsys):
    link = tmp_path / "page.html"
    try:
        link.symlink_to(repo / "books.yaml")
    except OSError:
        pytest.skip("no symlinks here")
    code, _, _ = run("--root", repo, "--out", link, "--no-browser")
    assert code == 2 and "is a link" in capsys.readouterr().err
    assert "books:" in (repo / "books.yaml").read_text(encoding="utf-8")


def test_an_unknown_book_is_an_error_in_plain_words(repo, capsys):
    code, _, opened = run("--root", repo, "--book", "nope", "--json")
    res = json.loads(capsys.readouterr().out)
    assert code == 2 and not res["ok"] and "nope" in res["error"] and opened == []


def test_bookbot_view_runs_from_the_main_command(repo, monkeypatch, capsys):
    from bookbot.__main__ import main

    monkeypatch.setattr(sys, "argv", ["bookbot", "view", "--root", str(repo), "--no-browser"])
    assert main() == 0
    assert "Read-only snapshot" in capsys.readouterr().out


# Safe


def test_the_page_has_no_script_no_handler_no_request_and_escapes_the_books(repo):
    page = page_of(repo)
    assert "<script" not in page.lower()
    assert not re.search(r"<[^>]*\son[a-z]+\s*=", page, re.I)  # No event handler attribute.
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", page, re.I)  # Nothing from the network.
    assert f'<meta http-equiv="Content-Security-Policy" content="{export.CSP}">' in page
    assert export.CSP == "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none';"
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;" in page and "<img" not in page
    assert "&quot; onmouseover=&quot;alert(2)" in page
    assert "Shop&lt;/td&gt;&lt;script&gt;" in page  # The category hint of the app.
    assert "Food &lt;b&gt;bold&lt;/b&gt;" in page and "Groceries &lt;script&gt;x&lt;/script&gt;" in page


def test_no_date_of_the_page_can_wrap(tmp_path):
    """Each date of the page, in words ("Dec 17, 2026") or as a day ("2026-12-17"), is in an element of the class date,
    and that class does not wrap: also the card "Latest entry", whose value used to wrap at 900 to 1280 px."""
    from bookbot.starter import init

    root = tmp_path / "demo"
    assert init(root, household=True, demo=True, demo_end=dt.date(2026, 12, 17))["ok"]
    page = view.render_html(view.view_data(root, today=dt.date(2026, 12, 17)))
    assert re.search(r"\.date \{[^}]*white-space: nowrap", page) or re.search(
        r"\.num, \.date \{ white-space: nowrap; \}", page)
    assert '<dt>Latest entry</dt><dd class="big"><span class="date">Dec 17, 2026</span></dd>' in page
    body = re.sub(r"<style>.*?</style>", "", page, flags=re.S)
    text_parts = re.split(r"(<[^>]+>)", body)
    days = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2}, \d{4}\b|\b\d{4}-\d{2}-\d{2}\b")
    found = 0
    for i, part in enumerate(text_parts):
        if part.startswith("<") or not days.search(part):
            continue
        opened = text_parts[i - 1]
        for day in days.findall(part):
            found += 1
            whole = part.strip() == day
            assert whole and re.search(r'class="[^"]*\bdate\b', opened), (day, opened, part[:80])
    assert found >= 5  # The header, two cards, the tables of the demo.


def test_the_view_module_is_the_one_that_opens_a_browser():
    root = Path(view.__file__).resolve().parent
    assert "import webbrowser" in (root / "view.py").read_text(encoding="utf-8")
    for folder in ("mcp", "fava", "dashboards", "edit"):
        assert not [p.name for p in (root / folder).glob("*.py") if "webbrowser" in p.read_text(encoding="utf-8")]


# Accessible


def test_landmarks_and_headings_in_order(repo):
    page = page_of(repo)
    assert page.index('<a class="skip" href="#main">') < page.index("<nav") < page.index('<main id="main"')
    assert '<nav aria-label="Sections">' in page and '<html lang="en">' in page
    levels = [int(h) for h in re.findall(r"<h([1-6])[\s>]", page)]
    assert levels.count(1) == 1 and levels[0] == 1
    assert all(b <= a + 1 for a, b in zip(levels, levels[1:], strict=False)), levels
    ids = re.findall(r'<section id="([^"]+)" aria-labelledby="([^"]+)"', page)
    assert [i for i, _ in ids] == ["overview", "needs-you", "spending", "worth", "custom", "history"]
    assert all(f'id="{label}"' in page for _, label in ids)


def test_each_chart_is_valid_svg_with_a_label_and_a_table(repo):
    page = page_of(repo)
    figures = re.findall(r"<figure>(.*?)</figure>", page, re.S)
    assert len(figures) >= 6
    for fig in figures:
        svg = ET.fromstring(fig[:fig.index("</svg>") + 6])
        assert svg.get("role") == "img" and svg.get("aria-label")
        assert svg.find("{http://www.w3.org/2000/svg}title") is not None
        assert "<details><summary>The numbers of this chart</summary><div class=\"table-box\"><table>" in fig


def _luminance(hex_color: str) -> float:
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_contrast_is_at_least_4_5_in_light_and_dark():
    light = dict(re.findall(r"--([a-z]+): (#[0-9a-f]{6})", view.CSS.split("@media (prefers-color-scheme: dark)")[0]))
    dark = dict(re.findall(r"--([a-z]+): (#[0-9a-f]{6})",
                           view.CSS.split("@media (prefers-color-scheme: dark)")[1].split("}")[0]))
    for theme in (light, dark):
        for fg, bg in (("fg", "bg"), ("fg", "panel"), ("muted", "bg"), ("muted", "panel"), ("link", "bg"),
                       ("link", "panel"), ("note", "notebg"), ("ok", "bg"), ("ok", "panel"), ("badge", "panel")):
            assert _contrast(theme[fg], theme[bg]) >= 4.5, (fg, bg, theme[fg], theme[bg])
    assert "@media print" in view.CSS and "prefers-color-scheme: dark" in view.CSS


# What it shows


def test_the_six_parts_show_the_numbers(repo):
    d = view.view_data(repo, "home")
    o = d["overview"]
    assert (o["month"], o["money_in"], o["money_out"], o["spending"], o["taxes"]) == (
        "2026-02", "1000.00", "151.99", "51.99", "100.00")
    assert o["left"] == "848.01" and o["savings_rate"] == "84.8" and o["waiting_count"] == 1
    assert d["worth"]["net_worth"] == "1848.01" and d["worth"]["liabilities_total"] == "51.99"
    assert [c["category"] for c in d["spending"]["categories"]] == ["Food", "Uncategorized"]
    assert d["spending"]["taxes_total"] == "100.00"
    assert [p["kind"] for p in d["custom_pages"][0]["panels"]] == [
        "kpi_total", "monthly_trend", "category_breakdown", "yoy_comparison", "top_expenses"]
    assert d["history"] and d["history"][0]["subject"] == "repo"  # make_repo makes one commit.
    page = view.render_html(d)
    for words in ("Your month", "Needs you", "Spending and income", "Cash, cards and net worth",
                  "Your custom dashboards", "Recent history", "$1,000.00", "84.8%"):
        assert words in page, words
    # /books-review only when that skill is in the books folder (a household folder has it).
    assert "/books-review" not in page and "Ask Claude to help you sort them" in page
    skill = repo / ".claude/skills/books-review/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: books-review\n---\n", encoding="utf-8")
    assert "<code>/books-review</code>" in view.render_html(view.view_data(repo, "home"))


def test_an_empty_book_gets_a_calm_first_steps_card(tmp_path, capsys):
    root = make_repo(tmp_path / "books")
    code, _, _ = run("--root", root, "--no-browser")
    assert code == 0
    page = (root / ".ingest/bookbot-view-main.html").read_text(encoding="utf-8")
    assert "No transactions yet." in page and "Import your first bank or card statement" in page
    assert "<svg" not in page and "Nothing waits for a decision" in page
    assert "Traceback" not in page and "None" not in page


def test_unpriced_holdings_are_named_never_hidden(tmp_path):
    ledger = ('2026-01-01 open Assets:Broker\n2026-01-01 open Assets:Bank USD\n'
              '2026-01-02 * "Buy"\n  Assets:Broker  5 HOOL @ 100.00 USD\n  Assets:Bank  -500.00 USD\n')
    root = make_repo(tmp_path / "books", books={"home": ledger})  # No cost and no price: not priced (a lot with a
    page = page_of(root)  # cost in USD counts at its cost, never 0: bookbot.export.balances).
    assert "Not counted: no price in USD" in page and "5 HOOL in Assets:Broker" in page


def test_no_history_part_outside_git(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER}, git=False)
    (root / ".git").mkdir()
    page = page_of(root)
    assert 'id="history"' not in page and 'href="#history"' not in page


# Charts, notes and placement (review gate 7)


@pytest.mark.parametrize("where, ok", [("home/page.html", False), (".ingest/page.html", True), ("page.html", True),
                                       ("reports/page.html", True)])
def test_view_out_shares_the_placement_guard_of_export(repo, capsys, where, ok):
    code, _, _ = run("--root", repo, "--out", repo / where, "--no-browser")
    assert (code == 0) is ok and (repo / where).exists() is ok
    if not ok:
        assert "a folder of the ledger of the book home" in capsys.readouterr().err


def test_bars_have_value_ticks_room_for_the_legend_and_a_hatched_second_series():
    svg = view.bars("x", ["Jan", "Feb"], [("Income", [Decimal("100"), Decimal("50")], "income"),
                                          ("Expenses", [Decimal("80"), Decimal("20")], "expense")])
    root = ET.fromstring(svg)
    ticks = [t.text for t in root.iter("{http://www.w3.org/2000/svg}text") if t.get("text-anchor") == "end"]
    assert ticks == ["0", "25", "50", "75", "100"]  # Round values (Iteration 10).
    rects = [r for r in root.iter("{http://www.w3.org/2000/svg}rect")]
    hatched = [r for r in rects if "hatched-expense" in (r.get("class") or "")]
    assert len(hatched) == 3  # Two bars and the legend swatch: the same pattern.
    tallest = min(float(r.get("y")) for r in rects if r.get("class") == "income" and r.get("height") != "12")
    assert tallest >= 22  # Below the legend.
    assert "url(#hatch-expense)" in view.CSS and 'id="hatch-expense"' in view.PATTERNS


def test_all_zero_bars_sit_on_the_bottom_axis_and_no_categories_draw_no_chart():
    svg = ET.fromstring(view.bars("x", ["Jan"], [("A", [Decimal(0)], "spend")]))
    axis = next(e for e in svg.iter("{http://www.w3.org/2000/svg}line") if e.get("class") == "axis")
    assert float(axis.get("y1")) == 260 - 28  # The bottom of the plot, not the top.
    assert view.hbars("x", [], "USD") == ""
    assert "<svg" not in view.with_table("", "c", ["a", "b"], [["x", "1"]], {1})


def test_line_has_value_ticks():
    svg = ET.fromstring(view.line("x", ["Jan", "Feb"], [Decimal("-100"), Decimal("300")]))
    ticks = [t.text for t in svg.iter("{http://www.w3.org/2000/svg}text") if t.get("text-anchor") == "end"]
    assert ticks == ["-100", "0", "100", "200", "300"]  # Round values, zero among them.


def test_a_holding_with_no_price_in_earlier_months_is_noted_under_the_trend(tmp_path):
    ledger = ('2026-01-01 open Assets:Broker\n2026-01-01 open Assets:Bank USD\n2026-01-01 open Income:Job USD\n'
              '2026-01-02 * "Pay"\n  Assets:Bank  1000.00 USD\n  Income:Job  -1000.00 USD\n'
              '2026-01-03 * "Buy"\n  Assets:Broker  5 HOOL @ 100.00 USD\n  Assets:Bank  -500.00 USD\n'
              '2026-04-01 price HOOL 120.00 USD\n'
              '2026-04-02 * "Pay"\n  Assets:Bank  1000.00 USD\n  Income:Job  -1000.00 USD\n')
    root = make_repo(tmp_path / "books", books={"home": ledger})
    d = view.view_data(root, "home")
    assert d["worth"]["unpriced_months"] == 3 and d["worth"]["unpriced_trend_currencies"] == ["HOOL"]
    assert d["worth"]["unpriced_holdings"] == []  # Priced now.
    page = view.render_html(d)
    assert "3 months of this chart had holdings with no price in USD (HOOL)" in page


def test_print_resets_the_colors_and_shows_each_table_open(repo):
    printing = view.CSS.split("@media print")[1]
    assert "--bg: #ffffff" in printing and "--fg: #111111" in printing and "--muted: #444444" in printing
    # A <details> stays shut on paper: each chart's table comes again in a part that only print shows.
    assert "nav, .skip, details { display: none; }" in printing
    assert ".print-only { display: block; }" in printing and ".print-only { display: none; }" in view.CSS
    page = page_of(repo)
    figures = page.split("<figure>")[1:]
    assert figures and all('<div class="print-only"><div class="table-box"><table>' in f for f in figures)
    for f in figures:
        shown, printed = f.split("</details>")[0].split("<details>")[1], f.split('<div class="print-only">')[1]
        assert shown.split("</summary>")[1] == printed.split("</figure>")[0][:-len("</div>")]
    # No page half blank: a whole section is never kept on one page, only a row, a card or a chart.
    assert "avoid-page" not in view.CSS and "section { break-inside" not in view.CSS
    assert "<script" not in page.lower() and not re.search(r"<[^>]*\son[a-z]+\s*=", page, re.I)


# The clock bounds the page


AHEAD = """
2026-03-28 * "Plumber" "Planned"
  Expenses:Food:Groceries  70.00 USD
  Assets:Bank             -70.00 USD

2062-02-10 ! "Typo" "A wrong year"
  Expenses:Uncategorized  5000.00 USD
  Assets:Bank            -5000.00 USD
"""


def test_the_month_and_the_net_worth_stop_at_today(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER + AHEAD})
    d = view.view_data(root, "home", today=dt.date(2026, 3, 1))
    assert d["overview"]["month"] == "2026-02" and d["overview"]["as_of"] == "2026-02-13"
    assert d["overview"]["net_worth"] == "1848.01" and d["spending"]["months"] == ["2026-01", "2026-02"]
    assert [p["period"] for p in d["periods"]] == ["2026"]
    assert d["waiting"]["count"] == 2  # A line that waits is named, also one with a wrong year.
    assert any(w.startswith("2 entries are dated after today (2026-03-01)") for w in d["warnings"])
    page = view.render_html(d)
    assert "2 entries are dated after today" in page and "Plumber" not in page
    d = view.view_data(root, "home", today=dt.date(2026, 3, 28))  # Its day has come.
    assert d["overview"]["month"] == "2026-03" and d["overview"]["money_out"] == "70.00"
    assert any(w.startswith("1 entry is dated after today") for w in d["warnings"])


def test_a_book_with_no_later_entry_gives_the_same_page_on_any_later_day(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER})
    days = [dt.date(2026, 2, 13), dt.date(2026, 2, 28), dt.date(2026, 7, 1), dt.date(2031, 1, 1), dt.date(9999, 12, 31)]
    pages = {view.render_html(view.view_data(root, "home", today=day)) for day in days}
    assert len(pages) == 1 and "dated after today" not in pages.pop()


def test_a_book_with_only_later_entries_is_not_an_error(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER})
    d = view.view_data(root, "home", today=dt.date(2025, 12, 31))
    assert not d["empty"] and d["overview"]["month"] == "2025-12" and d["overview"]["net_worth"] == "0.00"
    assert "5 entries are dated after today" in view.render_html(d)


def test_a_custom_page_has_the_month_of_the_page(tmp_path):
    root = make_repo(tmp_path / "books", books={"home": LEDGER + AHEAD})
    main = next(root.rglob("*.beancount"))
    (main.parent / "custom-dashboards.yaml").write_text(
        "pages:\n- id: m\n  name: Month\n  panels:\n  - kind: kpi_total\n    title: Food\n"
        "    accounts: [Expenses:Food]\n    window: this_month\n", encoding="utf-8", newline="\n")
    (panel,) = view.view_data(root, "home", today=dt.date(2026, 3, 1))["custom_pages"][0]["panels"]
    assert panel["total"] == "42.00" and "Feb 2026" in panel["window"]


@pytest.mark.parametrize("flag", ["--no-b", "--no-browse", "--js", "--bo", "--ou"])
def test_a_shortened_flag_is_refused_and_writes_nothing(tmp_path, capsys, flag):
    root = make_repo(tmp_path / "books", books={"home": LEDGER})
    with pytest.raises(SystemExit) as e:
        view.main(["--root", str(root), flag, *(["x"] if flag in ("--bo", "--ou") else [])],
                  opener=lambda url: pytest.fail("the browser was opened"))
    assert e.value.code == 2 and "unrecognized arguments" in capsys.readouterr().err
    assert not (root / ".ingest").exists()


# Everyday words (4E)


HOUSEHOLD = r"""2025-01-01 open Assets:Wells-Fargo:Checking USD
2025-01-01 open Liabilities:PayPal USD
2025-01-01 open Liabilities:Card USD
2025-01-01 open Income:Salary USD
2025-01-01 open Income:Uncategorized USD
2025-01-01 open Expenses:Home-Supplies USD
2025-01-01 open Expenses:Housing USD
2025-01-01 open Expenses:Uncategorized USD
2025-01-01 open Equity:Opening-Balances USD

2026-10-01 * "Opening"
  Assets:Wells-Fargo:Checking   5000.00 USD
  Equity:Opening-Balances      -5000.00 USD

2026-10-02 * "Lee Rentals" "Rent"
  Expenses:Housing   1500.00 USD
  Assets:Wells-Fargo:Checking

2026-11-02 * "Lee Rentals" "Rent"
  Expenses:Housing   1510.00 USD
  Assets:Wells-Fargo:Checking

2026-12-02 * "Lee Rentals" "Rent"
  Expenses:Housing   1495.00 USD
  Assets:Wells-Fargo:Checking

2026-12-03 * "Acme Pay" "Pay"
  Assets:Wells-Fargo:Checking   3000.00 USD
  Income:Salary

2026-12-04 * "Hardware Barn" ""
  Expenses:Home-Supplies   40.00 USD
  Liabilities:PayPal

2026-12-05 * "Hardware Barn" "Refund and a credit"
  Liabilities:Card    326.26 USD
  Expenses:Home-Supplies

2026-12-06 ! "CARD PAYMENT" ""
  Expenses:Uncategorized   46.18 USD
  Assets:Wells-Fargo:Checking

2026-12-07 ! "MOBILE DEPOSIT" ""
  Assets:Wells-Fargo:Checking   120.00 USD
  Income:Uncategorized
"""


@pytest.fixture
def household(tmp_path):
    return make_repo(tmp_path / "books", books={"home": HOUSEHOLD})


def test_a_card_with_a_credit_is_money_in_your_favor_never_a_negative_debt(household):
    d = view.view_data(household, "home")
    page = view.render_html(d)
    worth = page.split('id="worth"')[1].split("</section>")[0]
    assert "-$326.26" not in page and "−$326.26" not in page and "You owe -" not in page
    assert '<th scope="row">In your favor</th><td>Card</td><td class="num">$326.26</td>' in worth
    assert '<th scope="row">You owe</th><td>PayPal (what you owe)</td><td class="num">$40.00</td>' in worth
    assert d["worth"]["liabilities_total"] == "-286.26"  # The data keep their sign; the page says it in words.
    assert "<dt>In your favor</dt><dd class=\"big\">$286.26</dd>" in worth and "<dt>Liabilities</dt>" not in worth


def test_names_keep_their_form_months_read_short_and_dates_do_not_wrap(household):
    page = page_of(household)
    for words in ("PayPal (what you owe)", "Home Supplies", "Dec 2026", "Oct 2026 to Dec 2026", "Dec 7, 2026"):
        assert words in page, words
    assert "Paypal" not in page and "Home supplies" not in page and "Home-Supplies" not in page
    assert re.search(r'<th scope="row" class="date">2026-12-06</th>', page)
    assert ".num, .date { white-space: nowrap; }" in view.CSS
    assert view.plain_account("Assets:Wells-Fargo") == "Wells Fargo" and view.plain_account(
        "Liabilities:CreditCard") == "Credit card (what you owe)"


def test_no_zero_taxes_and_no_draft_for_an_open_year_alone(household, tmp_path):
    page = page_of(household)
    assert "of taxes" not in page and "$0.00 of taxes" not in page and "taxes $0.00" not in page
    assert '<p class="draft">' in page and "2 lines are not sorted yet" in page  # Lines wait: a draft.
    calm = make_repo(tmp_path / "calm", books={"home": HOUSEHOLD.split("2026-12-06 !")[0]})
    d = view.view_data(calm, "home")
    assert [p["status"] for p in d["periods"]] == ["open"] and not d["draft"]
    assert '<p class="draft">' not in view.render_html(d) and "a year is still open" not in view.render_html(d)
    taxed = make_repo(tmp_path / "taxed", books={"home": LEDGER})
    assert "($100.00 of taxes in these months)" in page_of(taxed)


def test_money_not_sorted_yet_is_apart_and_the_parts_add_up(household):
    d = view.view_data(household, "home")
    o = d["overview"]
    assert (o["money_in"], o["money_out"]) == ("3120.00", "1254.92")  # The totals keep their meaning.
    assert (o["sorted_in"], o["unsorted_in"], o["sorted_out"], o["unsorted_out"]) == (
        "3000.00", "120.00", "1208.74", "46.18")
    assert D(o["sorted_in"]) + D(o["unsorted_in"]) - D(o["sorted_out"]) - D(o["unsorted_out"]) == D(o["left"])
    # Net worth counts every line, sorted or not: 5000 - 4505 + 3000 - 40 + 326.26 - 46.18 + 120.
    assert d["worth"]["net_worth"] == "3855.08"
    page = view.render_html(d)
    overview = page.split('id="overview"')[1].split("</section>")[0]
    assert "<dt>Money in</dt><dd class=\"big\">$3,000.00</dd>" in overview
    assert "<dt>Money out</dt><dd class=\"big\">$1,208.74</dd>" in overview
    assert "<dt>Not sorted yet</dt><dd class=\"big\">$120.00 in, $46.18 out</dd>" in overview
    spending = page.split('id="spending"')[1].split("</section>")[0]
    assert "Not sorted yet: $46.18, not in these numbers" in spending
    assert '<th scope="row">Dec 2026</th><td class="num">$3,000.00</td><td class="num">$1,208.74</td>' \
           '<td class="num">$120.00 in, $46.18 out</td>' in spending
    cats = re.findall(r'<th scope="row">([^<]+)</th><td class="num">([^<]+)</td></tr>', spending)
    assert ("Uncategorized", "$46.18") not in cats and ("All sorted spending", "$4,218.74") in cats
    assert sum(D(c["total"]) for c in d["spending"]["categories"]) == D(d["spending"]["spending_total"])


def D(text):  # noqa: N802 - short, as in test_golden_corpus.
    return Decimal(text)


def test_largest_expenses_group_a_payee_that_comes_back(household):
    d = view.view_data(household, "home")
    assert d["spending"]["payees"][0] == {"payee": "Lee Rentals", "count": 3, "total": "4505.00",
                                          "last": "2026-12-02", "accounts": ["Expenses:Housing"]}
    assert all(g["payee"] != "CARD PAYMENT" for g in d["spending"]["payees"])  # Not sorted yet: not an expense yet.
    page = view.render_html(d)
    assert ('<th scope="row">Lee Rentals</th><td class="num">3×</td><td>Housing</td><td class="num">$4,505.00</td>'
            in page)
    assert page.count('<th scope="row">Lee Rentals</th>') == 1


def test_net_worth_has_a_caveat_for_an_account_with_no_starting_balance(household, tmp_path):
    d = view.view_data(household, "home")
    assert d["worth"]["no_start"] == ["Liabilities:Card", "Liabilities:PayPal"]
    page = view.render_html(d)
    assert "No starting balance in the books for: Card (what you owe), PayPal (what you owe)." in page
    started = make_repo(tmp_path / "s", books={"home": LEDGER.replace(
        '2026-01-10 * "Job" "Pay"', '2026-01-01 open Equity:Opening-Balances USD\n\n2026-01-02 * "Start"\n'
        '  Assets:Bank  10.00 USD\n  Liabilities:Card  -10.00 USD\n  Equity:Opening-Balances  0.00 USD\n\n'
        '2026-01-10 * "Job" "Pay"')})
    assert view.view_data(started, "home")["worth"]["no_start"] == []
    assert "No starting balance" not in page_of(started)


def test_every_table_scrolls_in_its_own_box():
    """At 390 px only a table may scroll sideways, inside its box (the screenshots of the review show the page)."""
    assert ".table-box { overflow-x: auto; max-width: 100%; }" in view.CSS
    assert view.data_table("c", ["a"], [["x"]]).startswith('<div class="table-box"><table>')
    assert "h1, h2, h3 { overflow-wrap: anywhere; }" in view.CSS
