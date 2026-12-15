"""Reports about how the books are kept. Importing this module registers the operations.

report.determinism: the share of imported lines that a rule posted with no person and no model. It should
rise over time: each repeated decision should become a rule.
"""

import datetime as dt
from collections import Counter
from pathlib import Path

from beancount import loader
from beancount.core import data
from pydantic import BaseModel, Field

from bookbot.bean import is_waiting
from bookbot.config import Book, load_books
from bookbot.ops import OpError, op

KINDS = ("rule", "learned", "decided", "waiting")
# The metadata key that review.decide writes (bookbot.edit) when a book names no decision_keys. Always a decision.
DECIDED_KEY = "decided"


def classify(entry: data.Transaction, book: Book) -> str:
    """rule (a rule posted it), learned (posted from earlier decisions), decided (a person decided it), waiting
    (flagged ! or posted to an Uncategorized account: it waits for a decision) or other (not an imported line: an
    invoice, a hand entry, history).

    A decision key (`decided`, and each of provenance.decision_keys) wins over the `rule` key: a line that a rule
    posted and a person decided later counts as decided."""
    p, meta = book.provenance, entry.meta or {}
    if is_waiting(entry):  # The flag !, or an Uncategorized posting: the rule of review.list.
        return "waiting"
    rule = meta.get(p.rule_key)
    if any(k in meta for k in (DECIDED_KEY, *p.decision_keys)) or (rule is not None and str(rule) in p.decided_rules):
        return "decided"
    if rule is None:
        return "other"
    return "learned" if str(rule) in p.learned_rules else "rule"


def determinism(entries, book: Book, year: int) -> dict[str, Counter]:
    """Month (YYYY-MM) -> the count of each kind, for the transactions of the year."""
    months: dict[str, Counter] = {}
    for e in entries:
        if isinstance(e, data.Transaction) and e.date.year == year:
            months.setdefault(f"{e.date:%Y-%m}", Counter())[classify(e, book)] += 1
    return dict(sorted(months.items()))


def share(counts: Counter) -> float | None:
    """The share of imported lines that needed no person: (rule + learned) / (rule + learned + decided + waiting)."""
    total = sum(counts[k] for k in KINDS)
    return round((counts["rule"] + counts["learned"]) / total, 3) if total else None


class DeterminismIn(BaseModel):
    books: list[str] = Field(default_factory=list, description="the book ids (empty: all books)")
    year: int | None = Field(None, description="the year (default: this year)")
    root: str | None = Field(None, description="the repo root (default: the nearest folder with a books.yaml)")


class MonthRow(BaseModel):
    book: str
    month: str
    rule: int
    learned: int
    decided: int
    waiting: int
    other: int
    share: float | None


class DeterminismOut(BaseModel):
    ok: bool
    year: int
    totals: list[MonthRow] = Field(description="one row for each book, month 'all'")
    months: list[MonthRow]


def _row(book: str, month: str, c: Counter) -> MonthRow:
    return MonthRow(book=book, month=month, rule=c["rule"], learned=c["learned"], decided=c["decided"],
                    waiting=c["waiting"], other=c["other"], share=share(c))


@op("report.determinism", DeterminismIn, DeterminismOut, ui="Automation share")
def report_determinism(inp: DeterminismIn) -> DeterminismOut:
    """Show, for each book and month, how many imported lines a rule posted and how many a person decided.

    share = (rule + learned) / (rule + learned + decided + waiting). `other` lines are not imports (invoices, hand
    entries) and are not in the share. A rising share means less work for a person or a model."""
    books = load_books(Path(inp.root) if inp.root else None)
    unknown = [b for b in inp.books if b not in books.books]
    if unknown:
        raise OpError(f"no book {', '.join(unknown)}. Books: {', '.join(books.books)}")
    year = inp.year or dt.date.today().year
    totals, months = [], []
    for book in books:
        if inp.books and book.id not in inp.books:
            continue
        entries, _, _ = loader.load_file(str(book.main_path))
        by_month = determinism(entries, book, year)
        months += [_row(book.id, m, c) for m, c in by_month.items()]
        totals.append(_row(book.id, "all", sum(by_month.values(), Counter())))
    return DeterminismOut(ok=True, year=year, totals=totals, months=months)
