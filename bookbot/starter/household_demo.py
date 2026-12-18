"""The data of `bookbot init DIR --household --demo`: about six months of an invented household.

Everything comes from the fixed tables below, not from a generator: the people, the shops, the employer and the bank
are invented, and no account number is in it. The dates count back from the last day (`--demo-end`, default today),
so the same last day gives the same bytes on every system.

What it holds, so that each screen has something to show:
  - opening balances on the first day, in Equity:Opening-Balances;
  - pay twice a month, rent and the bills, groceries, meals, fuel and the like, mostly on the card, and the card paid
    in full each month from the bank;
  - one receipt that is split over three categories;
  - five transactions that wait for a decision (the flag !, an Uncategorized account), in the last two weeks;
  - one import step that is ready (`everyday-card`, a plain CSV), its rules, and a sample CSV in inbox/ that it reads
    and that adds new lines (some sorted by a rule, some waiting).
"""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

TITLE = "Demo household (invented data)"
STEP = "everyday-card"
INBOX = f"inbox/{STEP}/sample-statement.csv"
CHECKING, SAVINGS, CASH = "Assets:Bank:Checking", "Assets:Bank:Savings", "Assets:Cash"
CARD, OPENING = "Liabilities:CreditCard", "Equity:Opening-Balances"
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")  # Not strftime: its names follow the locale, and the bytes must not.
MONTHS = 6  # The first day is the first day of the month six months before the month of the last day.

# Starting balances on the first day (the card: what is owed).
OPENING_BALANCES = ((CHECKING, "3418.22"), (SAVINGS, "8250.00"), (CASH, "60.00"), (CARD, "-286.40"))

# Each month: (day, payee, narration, from, to, amounts). The amount of month i is amounts[i % len(amounts)]: so the
# rent and the bills change a little from month to month, as real ones do. {month} is the name of the month.
MONTHLY = (
    (1, "Juniper Lane Apartments", "Rent and water, {month}", CHECKING, "Expenses:Housing",
     ("1712.40", "1706.85", "1719.10", "1709.35", "1714.90", "1703.60", "1716.25")),
    (5, "Wrenfield Design Co.", "Pay", "Income:Salary", CHECKING, ("2184.60",)),
    (20, "Wrenfield Design Co.", "Pay", "Income:Salary", CHECKING, ("2184.60", "2184.60", "2391.15", "2184.60")),
    (6, "Lumenwick Energy", "Electricity, {month}", CHECKING, "Expenses:Housing",
     ("98.42", "87.15", "104.60", "121.88", "133.07", "118.54", "96.31")),
    (9, "Skybramble Internet", "Home internet", CARD, "Expenses:Subscriptions", ("64.99",)),
    (12, "Kestrel Mobile", "Phone plan", CARD, "Expenses:Subscriptions", ("45.00", "45.00", "52.30")),
    (14, "Thistledown Streaming", "", CARD, "Expenses:Subscriptions", ("11.99",)),
    (15, "Quillstone Insurance", "Car insurance", CHECKING, "Expenses:Transport", ("118.20",)),
    (25, "Transfer to savings", "", CHECKING, SAVINGS, ("400.00",)),
    (28, "Larkspur Savings", "Interest", "Income:Other", SAVINGS, ("6.84", "7.02", "7.19", "7.31", "7.48", "7.66")),
)
# Everyday spending on the card: (day, payees, narration, category, amounts). Each month takes the next payee and the
# next amount of its lists.
EVERYDAY = (
    (3, ("Fernbrook Grocers", "Larkspur Market"), "", "Expenses:Groceries",
     ("112.37", "96.84", "121.05", "88.62", "104.19", "117.73", "92.40")),
    (10, ("Larkspur Market", "Fernbrook Grocers"), "", "Expenses:Groceries",
     ("84.15", "109.66", "97.28", "126.41", "91.07", "102.93")),
    (17, ("Fernbrook Grocers",), "", "Expenses:Groceries", ("118.52", "93.70", "106.38", "99.14", "124.86")),
    (24, ("Larkspur Market", "Fernbrook Grocers"), "", "Expenses:Groceries",
     ("101.29", "87.43", "115.92", "94.66", "108.05", "121.37", "90.18")),
    (7, ("Pinwheel Cafe", "Tallow & Rye Bakery"), "", "Expenses:Dining", ("23.40", "18.75", "31.10", "26.85")),
    (19, ("Saffron Lantern Kitchen", "Pinwheel Cafe"), "", "Expenses:Dining", ("64.20", "38.90", "71.35", "47.60")),
    (11, ("Copperline Fuel",), "", "Expenses:Transport", ("48.12", "52.67", "44.30", "57.04", "50.81")),
    (26, ("Copperline Fuel", "Harborline Transit"), "", "Expenses:Transport", ("46.95", "27.50", "53.18", "27.50")),
    (13, ("Marigold Hardware",), "", "Expenses:Home-Supplies", ("34.18", "12.99", "58.40", "21.75", "17.60")),
    (16, ("Quillstone Pharmacy",), "", "Expenses:Health", ("18.40", "42.15", "9.85", "26.30")),
    (21, ("Hazelmere Outfitters", "Brightcomb Salon"), "", "Expenses:Personal", ("72.50", "45.00", "38.95", "45.00")),
)
# Once in the six months: (month index, day, payee, narration, from, to, amount).
ONCE = (
    (2, 8, "Bramblewood Lodge", "Two nights at the lake", CARD, "Expenses:Travel", "412.00"),
    (2, 8, "Harborline Rail", "Train to the lake and back", CARD, "Expenses:Travel", "86.50"),
    (3, 18, "Wren & Willow Flowers", "Birthday flowers", CARD, "Expenses:Gifts", "54.00"),
    (4, 9, "Northgate Clinic", "Check-up, after insurance", CHECKING, "Expenses:Health", "35.00"),
    (5, 2, "Cash withdrawal", "", CHECKING, CASH, "100.00"),
)
# The receipt split over three categories, 8 days before the last day.
SPLIT = ("Fernbrook Superstore", "Groceries, a lamp and shampoo",
         (("Expenses:Groceries", "61.35"), ("Expenses:Home-Supplies", "24.90"), ("Expenses:Personal", "18.49")))
# The transactions that wait for a decision: (days before the last day, payee, narration, bank side, waiting
# account, amount into the waiting account). The text is as a bank would send it.
WAITING = (
    (2, "ODDFELLOW MERCANTILE", "Card purchase", CARD, "Expenses:Uncategorized", "46.18"),
    (4, "ATM WITHDRAWAL", "Main Street branch", CHECKING, "Expenses:Uncategorized", "80.00"),
    (6, "MOBILE DEPOSIT", "Deposit", CHECKING, "Income:Uncategorized", "-120.00"),
    (9, "BLUEFINCH ONLINE", "Card purchase", CARD, "Expenses:Uncategorized", "63.75"),
    (12, "CEDAR AND KITE STUDIO", "Debit card", CHECKING, "Expenses:Uncategorized", "35.00"),
)
# The sample statement of the card in inbox/: (days before the last day, description, amount; money out is negative).
STATEMENT = (
    (5, "FERNBROOK GROCERS", "-57.36"),
    (4, "PINWHEEL CAFE", "-14.80"),
    (3, "COPPERLINE FUEL", "-49.22"),
    (1, "WILDMERE BOOKS", "-27.95"),
    (0, "HARBORLINE TRANSIT", "-27.50"),
)
# The rules of the import step: the shops of the sample statement that bookbot sorts by itself.
RULES = (
    ("groceries", "FERNBROOK|LARKSPUR MARKET", "Expenses:Groceries"),
    ("dining", "PINWHEEL|TALLOW", "Expenses:Dining"),
    ("fuel", "COPPERLINE", "Expenses:Transport"),
)


@dataclass(frozen=True)
class Entry:
    date: dt.date
    flag: str
    payee: str
    narration: str
    postings: tuple[tuple[str, Decimal], ...]

    def text(self) -> str:
        words = f'"{self.payee}" "{self.narration}"' if self.payee else f'"{self.narration}"'
        head = f"{self.date.isoformat()} {self.flag} {words}"
        return "\n".join([head, *(f"  {account:<32} {amount:>9} USD" for account, amount in self.postings)])


def add_months(day: dt.date, k: int) -> dt.date:
    """The first day of the month k months after the month of day."""
    i = day.year * 12 + day.month - 1 + k
    return dt.date(i // 12, i % 12 + 1, 1)


def first_day(end: dt.date) -> dt.date:
    return add_months(end, -MONTHS)


def _on(month: dt.date, day: int) -> dt.date:
    return month.replace(day=min(day, calendar.monthrange(month.year, month.month)[1]))


def _move(date, payee, narration, source, target, amount, flag="*") -> Entry:
    """Money from source to target."""
    value = Decimal(amount)
    return Entry(date, flag, payee, narration, ((target, value), (source, -value)))


def _planned(end: dt.date) -> Iterator[tuple[dt.date, int, Entry]]:
    """Every entry but the card payments, with a number that keeps the order of one day the same."""
    start = first_day(end)
    n = 0
    yield start, n, Entry(start, "*", "", "Starting balances",
                          (*((a, Decimal(v)) for a, v in OPENING_BALANCES),
                           (OPENING, -sum((Decimal(v) for _, v in OPENING_BALANCES), Decimal(0)))))
    for i in range(MONTHS + 1):
        month = add_months(start, i)
        name = MONTH_NAMES[month.month - 1]
        for day, payee, narration, source, target, bills in MONTHLY:
            n += 1
            yield _on(month, day), n, _move(_on(month, day), payee, narration.format(month=name), source, target,
                                            bills[i % len(bills)])
        for day, payees, narration, category, spent in EVERYDAY:
            n += 1
            yield _on(month, day), n, _move(_on(month, day), payees[i % len(payees)], narration, CARD, category,
                                            spent[i % len(spent)])
        for index, day, payee, narration, source, target, amount in ONCE:
            if index == i:
                n += 1
                yield _on(month, day), n, _move(_on(month, day), payee, narration, source, target, amount)
    split = end - dt.timedelta(days=8)
    total = sum((Decimal(v) for _, v in SPLIT[2]), Decimal(0))
    yield split, n + 1, Entry(split, "*", SPLIT[0], SPLIT[1], (*((a, Decimal(v)) for a, v in SPLIT[2]), (CARD, -total)))
    for k, (days, payee, narration, side, account, amount) in enumerate(WAITING):
        date = end - dt.timedelta(days=days)
        yield date, n + 2 + k, _move(date, payee, narration, side, account, amount, flag="!")


def entries(end: dt.date) -> list[Entry]:
    """The entries of the demo, oldest first: none before the first day and none after the last day. On the 22nd the
    card is paid in full: what it owed before that month began (in the first month: its opening balance)."""
    start = first_day(end)
    planned = [(date, n, e) for date, n, e in _planned(end) if start <= date <= end]
    payments: list[tuple[dt.date, int, Entry]] = []
    for i in range(MONTHS + 1):
        day = _on(add_months(start, i), 22)
        if day > end:
            break
        before = max(add_months(start, i), start + dt.timedelta(days=1))
        owed = -sum((amount for date, _, e in [*planned, *payments] if date < before
                     for account, amount in e.postings if account == CARD), Decimal(0))
        payments.append((day, -1, _move(day, "Card payment", "", CHECKING, CARD, str(owed))))
    return [e for _, _, e in sorted([*planned, *payments], key=lambda x: (x[0], x[1]))]


def year_texts(end: dt.date) -> dict[int, str]:
    """{year: the entries of that year as ledger text}."""
    years: dict[int, list[str]] = {}
    for entry in entries(end):
        years.setdefault(entry.date.year, []).append(entry.text())
    return {year: "\n\n".join(texts) + "\n" for year, texts in sorted(years.items())}


def statement(end: dt.date) -> str:
    """The sample CSV of the card in inbox/: lines that the book does not have yet."""
    rows = [f"{(end - dt.timedelta(days=days)).isoformat()},{text},{amount}" for days, text, amount in STATEMENT]
    return "Date,Description,Amount\n" + "\n".join(rows) + "\n"


def rules_text(header: str) -> str:
    """The rules file: the header of the starter rules, then the rules of the demo."""
    lines = [f'  - id: {rule}\n    payee: "{pattern}"\n    to: {account}' for rule, pattern, account in RULES]
    return header.replace("rules: []\n", "rules:\n" + "\n".join(lines) + "\n")


def sources_text(header: str, name: str, since: str) -> str:
    """sources.yaml: the comments at the top of the starter file, then the step of the card and its source."""
    top = header.split("\npipeline:", 1)[0]
    return f"""{top}
pipeline:
  run_at: "06:37"  # not on the hour: bank services ask clients to spread their requests

# The card of the demo: put a CSV download of the card in inbox/{STEP}/, then ask Claude to import it (or run
# `bookbot pipeline.execute --only {STEP}`: a dry run that shows the new lines and writes nothing).
steps:
  - id: {STEP}
    name: Everyday card (sample)
    connector: csv
    schedule: manual
    feeds: [{STEP}]
    writes: ["books/{name}/imports/*.beancount"]
    options:
      files: ["inbox/{STEP}/*.csv", "inbox/{STEP}/*.CSV"]
      out: "books/{name}/imports/{{year}}.beancount"
      rules: "books/{name}/rules/categorize.yaml"
      mappings: "books/{name}/rules/mappings.yaml"
      since: {since}
      date_format: "%Y-%m-%d"
      money_out: negative
      columns: {{date: Date, amount: Amount, description: Description}}
      accounts: {{default: {{account: {CARD}}}}}

sources:
  - id: {STEP}
    name: Everyday card
    book: {name}
    files: ["books/{name}/imports/*.beancount"]
    schedule: manual
    stale_days: 35
    how: "Download the card's transactions as a CSV into inbox/{STEP}/, then ask Claude to import them"
"""
