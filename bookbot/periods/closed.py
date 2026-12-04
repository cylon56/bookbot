"""The closed years of a book. They come from the year-lock entries in the locks file of the book."""

from beancount.core import data
from beancount.parser import parser

from bookbot.config import Book

_cache: dict[tuple[str, float], list[int]] = {}


def closed_years(book: Book) -> list[int]:
    """The locked years of a book, sorted. An empty list when the book names no locks file, or the file is missing or has no lock."""
    path = book.locks_path
    if path is None:
        return []
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return []
    if key not in _cache:
        entries, _, _ = parser.parse_file(str(path))
        _cache[key] = sorted({e.date.year for e in entries if isinstance(e, data.Custom) and e.type == "year-lock"})
    return list(_cache[key])


def last_closed_year(book: Book, default: int | None = None) -> int | None:
    """The latest locked year, or default when the book has no lock."""
    years = closed_years(book)
    return years[-1] if years else default
