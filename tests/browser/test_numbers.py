"""The picture, the list, the cards and a query of the books say the same amounts, to the cent.

The amounts of the picture are the ones that a person sees: the pointer goes over the picture, and each little box of
text that comes up is read. The query runs in Python, on the files, and it knows nothing of the pages."""

import datetime as dt
import re
from decimal import Decimal

import books
import pytest

# (day of the month, from, to, amount) in each of two months. Each amount is large enough to be seen in the picture,
# and no sum of them is a round one.
LINES = [
    (1, "Income:Salary", "Assets:Bank:Checking", "2184.67"),
    (3, "Income:Other", "Assets:Bank:Checking", "300.19"),
    (4, "Assets:Bank:Checking", "Expenses:Housing", "712.43"),
    (6, "Assets:Bank:Checking", "Expenses:Groceries", "333.33"),
    (7, "Assets:Bank:Checking", "Expenses:Groceries", "0.01"),
    (8, "Assets:Bank:Checking", "Expenses:Dining", "210.07"),
    (9, "Assets:Bank:Checking", "Expenses:Home-Supplies", "154.29"),
    (10, "Assets:Bank:Checking", "Expenses:Gifts", "181.18"),
    (12, "Assets:Bank:Checking", "Expenses:Personal", "140.90"),
    (13, "Expenses:Travel", "Assets:Bank:Checking", "255.55"),  # More came back than went out: a refund.
    (14, "Assets:Bank:Checking", "Expenses:Uncategorized", "199.99"),
]


def cents(text):
    """The amount in a text of the page, in whole cents: "-$1,234.50" is -123450."""
    [found] = re.findall(r"-?\$[\d,]+\.\d\d", text)
    return int(re.sub(r"[$,.]", "", found))


def queried(root, first, last):
    """What BQL says: {account: cents that went out (less than 0: came in)} from the first to the last day."""
    from beancount import loader
    from beanquery import query

    entries, errors, options = loader.load_file(str(root / books.BOOK / "main.beancount"))
    assert errors == []
    _, rows = query.run_query(entries, options, "SELECT account, sum(number) AS n WHERE currency = 'USD' AND account ~ "
                              f"'^(Income|Expenses):' AND date >= {first} AND date <= {last} GROUP BY account")
    return {account: int(n * 100) for account, n in rows if n}


def listed(page):
    """The two halves of "Show as a list": [(name, cents, is a part of the one above)], and the sum of each half."""
    halves = []
    for body in page.locator(".bb-table tbody").all():
        rows = [(row.locator("th").inner_text(), row.locator("td").inner_text(), row.locator("th.bb-inner").count() > 0)
                for row in body.locator("tr").all()[1:]]
        *rows, (word, total, _) = rows
        assert word == "Together"
        halves.append(([(name, cents(text), inner) for name, text, inner in rows], cents(total)))
    return halves


def cards(page):
    return {card.locator(".bb-card-label").inner_text().removesuffix(" ›"): cents(
        card.locator(".bb-card-value").inner_text())
            for card in books.panel(page, "Where the money came from, and where it went").locator(".bb-card").all()}


def pictured(page):
    """Every text that comes up when the pointer goes over the bands of the picture: {(from, to): cents}."""
    canvas = page.locator("[role=img] canvas")
    canvas.scroll_into_view_if_needed()
    box = canvas.bounding_box()
    found = {}
    tip = """() => [...document.querySelectorAll("[role=img] span")].filter((e) => e.checkVisibility(
      { visibilityProperty: true, opacityProperty: true })).map((e) => e.textContent)"""
    for part in (1, 3, 5):  # In the middle between two of the four columns: what came in, all, the groups, their parts.
        x = box["x"] + 238 + (box["width"] - 476) * part / 6  # The names have 238 on each side.
        for y in range(2, int(box["height"]), 4):
            page.mouse.move(x, box["y"] + y)
            for text in page.evaluate(tip):
                if " → " in text:
                    names, amount = text.rsplit("  ", 1)
                    found[tuple(names.split(" → "))] = cents(amount)
    return found


def agree(root, page, first, last, names):
    """The list and the cards against the query. names: the name of an account on the pages."""
    asked = queried(root, first, last)
    if page.get_by_role("button", name="Show as a list").get_attribute("aria-pressed") == "false":
        books.press(page, "Show as a list")
    (sources, came), (targets, went) = listed(page)
    assert came == went == sum(n for _, n, inner in sources if not inner) == sum(
        n for _, n, inner in targets if not inner)
    waits = {a: n for a, n in asked.items() if a.endswith(":Uncategorized")}
    sorted_ = {a: n for a, n in asked.items() if a not in waits}
    side = {name: n for name, n, _ in sources} | {name: -n for name, n, _ in targets}
    for account, n in sorted_.items():
        assert side[names(account)] == -n, account
    assert side.get("Not sorted yet", 0) == -waits.get("Expenses:Uncategorized", 0)
    assert side.get("Not sorted yet: money in", 0) == -waits.get("Income:Uncategorized", 0)
    income = -sum(n for a, n in asked.items() if a.startswith("Income:"))
    spent = sum(n for a, n in asked.items() if a.startswith("Expenses:"))
    seen = cards(page)
    assert (seen["Came in"], seen["Went out"]) == (income, spent)
    left = income - spent
    assert seen["Left over" if left >= 0 else "Beyond money in"] == abs(left)
    assert seen["Not sorted yet"] == sum(map(abs, waits.values()))
    return sources, targets


def plain(account):
    from bookbot.dashboards import prefs

    return prefs.plain_name(account)


def month_end(first):
    return (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)


@pytest.fixture
def two_months(book):
    """An empty household with LINES in the last two whole months. In the second one each amount is 11 cents more."""
    root = book("empty")
    second = books.last_month()
    first = (second - dt.timedelta(days=1)).replace(day=1)
    path = root / books.BOOK / "accounts.beancount"
    path.write_text(re.sub(r"^\d{4}-\d\d-\d\d open", "2000-01-01 open", path.read_text(encoding="utf-8"), flags=re.M),
                    encoding="utf-8", newline="\n")
    for month, more in ((first, "0"), (second, "0.11")):
        text = "\n".join(f'{month.replace(day=day)} {"!" if "Uncategorized" in target else "*"} "Shop {day}" ""\n'
                         f"  {target}  {Decimal(amount) + Decimal(more)} USD\n  {source}\n"
                         for day, source, target, amount in LINES)
        books.add_entries(root, text, "a month", month)
    return root, first, second


def test_the_picture_the_list_the_cards_and_a_query_agree(two_months, serve, new_page):
    root, first, second = two_months
    page, server = new_page(size=(1366, 1200)), serve(root)
    for values, start, end in (
            ({"period": f"{first:%Y-%m}"}, first, month_end(first)),
            ({"period": f"{second:%Y-%m}"}, second, month_end(second)),
            # The filter of Fava in the address, with the whole year of that month: only that month counts.
            ({"period": f"{first:%Y}", "time": f"{first:%Y-%m}"}, first, month_end(first))):
        books.go(page, server, "money-flow", **values)
        bands = pictured(page)
        sources, targets = agree(root, page, start, end, plain)
        hub = "All the money"
        expected = {(name, hub): n for name, n, inner in sources if not inner}
        group = ""
        for name, n, inner in targets:
            group = group if inner else name
            expected[(group, name) if inner else (hub, name)] = n
        assert bands == expected
        assert bands[(hub, "Not sorted yet")] and bands[("Refunds", hub)] and ("Food", "Groceries") in bands


def test_every_month_of_the_demo_agrees_with_and_without_a_filter(book, serve, new_page):
    root = book()
    page, server = new_page(), serve(root)
    year = books.last_month().year
    days = [e.date for e in books.entries(root)]
    months = sorted({d.replace(day=1) for d in days})
    for month in months:
        books.go(page, server, "money-flow", period=f"{month:%Y-%m}")
        agree(root, page, month, month_end(month), plain)
    books.go(page, server, "money-flow", period=str(year))
    agree(root, page, dt.date(year, 1, 1), dt.date(year, 12, 31), plain)
    two = f"{months[-3]:%Y-%m} - {months[-2]:%Y-%m}"
    books.go(page, server, "money-flow", period=str(months[-2].year), time=two)
    assert "as the address of this page says" in books.panel(
        page, "Where the money came from, and where it went").inner_text()
    start = max(months[-3], dt.date(months[-2].year, 1, 1))
    agree(root, page, start, month_end(months[-2]), plain)


def test_the_transactions_and_the_overview_say_the_same(book, serve, new_page):
    """The totals of the page Transactions, of a card of the Overview with its list, and of the query. The last day of
    this book is a fixed one, so its last month has pay and bills on each day that the test runs."""
    root = book("closed")
    page, server = new_page(), serve(root)
    last = max(e.date for e in books.entries(root))
    first = last.replace(day=1)
    asked = queried(root, first, last)
    income = -sum(n for a, n in asked.items() if a.startswith("Income:"))
    spent = sum(n for a, n in asked.items() if a.startswith("Expenses:"))
    for time in ("", f"{first:%Y-%m}"):
        more = {"time": time} if time else {}
        books.go(page, server, "overview", **more)
        glance = books.panel(page, "At a glance")
        for word, amount in (("Came in", income), ("Went out", spent)):
            card = glance.get_by_role("button", name=re.compile(f"^{word}"))
            shown = card.locator(".bb-card-value").inner_text()
            assert int(re.sub(r"[$,]", "", shown)) == int((Decimal(amount) / 100).quantize(Decimal(1), "ROUND_HALF_UP"))
            card.click()
            together = books.dialog(page).get_by_text(re.compile("transactions?, together"))
            assert abs(cents(together.inner_text())) == amount
            page.keyboard.press("Escape")
        books.go(page, server, "transactions", **{"from": str(first), "to": str(last)}, **more)
        said = page.get_by_role("status").filter(has_text="Money in:").inner_text()
        into, out = re.search(r"Money in: (\S+\d)\. Money out: (\S+\d)\.", said).groups()
        assert (cents(into), cents(out)) == (income, spent)
