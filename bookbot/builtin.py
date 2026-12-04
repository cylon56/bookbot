"""The operations that every repo with a books.yaml has. Importing this module registers them."""

import json

from pydantic import BaseModel, Field

from bookbot import snapshot
from bookbot.config import load_books
from bookbot.ops import OpError, op


class NoInput(BaseModel):
    pass


class BookInfo(BaseModel):
    id: str
    entity: str
    main: str
    closed_upto: int
    load_errors: int


class BooksOut(BaseModel):
    ok: bool
    books: list[BookInfo]


@op("books.list", NoInput, BooksOut, ui="Books")
def books_list(_: NoInput) -> BooksOut:
    """List the books of this repo, with the last closed year and the number of load errors of each."""
    books = load_books()
    snap = snapshot.take(books)
    rows = [BookInfo(id=b.id, entity=b.entity, main=b.main, closed_upto=snap[b.id]["closed_upto"],
                     load_errors=snap[b.id]["errors"]) for b in books]
    return BooksOut(ok=all(r.load_errors == 0 for r in rows), books=rows)


class SnapshotIn(BaseModel):
    everything: bool = Field(False, description="also compare the open years and the metadata")
    file: str | None = Field(None, description="the snapshot file (default: tests/snapshots/books.json)")


class SnapshotOut(BaseModel):
    ok: bool
    differences: list[str]


@op("snapshot.check", SnapshotIn, SnapshotOut, ui="Check closed years")
def snapshot_check(inp: SnapshotIn) -> SnapshotOut:
    """Compare the booked output of each book with the saved snapshot. A closed year must not change."""
    books = load_books()
    path = (books.root / (inp.file or books.names.snapshot_file)).resolve()
    if not path.is_relative_to(books.root.resolve()):
        raise OpError("the snapshot file must be inside the repo")
    diffs = snapshot.compare(json.loads(path.read_text()), snapshot.take(books), everything=inp.everything)
    return SnapshotOut(ok=not diffs, differences=diffs)
