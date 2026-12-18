"""The operations that every repo with a books.yaml has. Importing this module registers them."""

import json
from contextlib import nullcontext

from pydantic import BaseModel, Field

from bookbot import snapshot
from bookbot.config import load_books
from bookbot.ops import OpError, op
from bookbot.write.lock import ledger_lock

ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"


class NoInput(BaseModel):
    pass


class BooksIn(BaseModel):
    root: str | None = Field(None, description=ROOT_HELP)


class BookInfo(BaseModel):
    id: str
    entity: str
    main: str
    closed_upto: int
    load_errors: int


class BooksOut(BaseModel):
    ok: bool
    books: list[BookInfo]


@op("books.list", BooksIn, BooksOut, ui="Books")
def books_list(inp: BooksIn) -> BooksOut:
    """List the books of this repo, with the last closed year and the number of load errors of each."""
    from beancount import loader

    books = load_books(inp.root)
    rows = []
    for b in books:  # The last closed year and the errors only: no digest of the snapshot.
        entries, errors, _ = loader.load_file(str(b.main_path))
        rows.append(BookInfo(id=b.id, entity=b.entity, main=b.main, closed_upto=snapshot.closed_upto(entries),
                             load_errors=len(errors)))
    return BooksOut(ok=all(r.load_errors == 0 for r in rows), books=rows)


class SnapshotIn(BaseModel):
    everything: bool = Field(False, description="also compare the open years and the metadata")
    file: str | None = Field(None, description="the snapshot file (default: tests/snapshots/books.json)")
    root: str | None = Field(None, description=ROOT_HELP)


class SnapshotOut(BaseModel):
    ok: bool
    differences: list[str]


@op("snapshot.check", SnapshotIn, SnapshotOut, ui="Check closed years")
def snapshot_check(inp: SnapshotIn) -> SnapshotOut:
    """Compare the booked output of each book with the saved snapshot. A closed year must not change."""
    books = load_books(inp.root)
    path = (books.root / (inp.file or books.names.snapshot_file)).resolve()
    if not path.is_relative_to(books.root.resolve()):
        raise OpError("the snapshot file must be inside the repo")
    old = json.loads(path.read_text(encoding="utf-8"))
    diffs = snapshot.compare(old, snapshot.take(books, None if inp.everything else old), everything=inp.everything)
    return SnapshotOut(ok=not diffs, differences=diffs)


class SnapshotWriteIn(BaseModel):
    allow_closed_change: bool = Field(False, description="write also when a closed year or month changed (only after "
                                                         "the owner approved that change)")
    first: bool = Field(False, description="the first snapshot of books that have closed periods: there is no file yet")
    seal_prices: bool = Field(False, description="add the price seals of the closed periods to a snapshot that has "
                                                 "none (one of bookbot 0.5.0); its digests stay the same")
    file: str | None = Field(None, description="the snapshot file (default: names.snapshot_file of books.yaml)")
    dry_run: bool = Field(True, description="show what would change and write nothing")
    root: str | None = Field(None, description=ROOT_HELP)


class SnapshotWriteOut(BaseModel):
    ok: bool
    dry_run: bool
    file: str
    written: bool  # True: the file changed on disk.
    changed: bool  # True: the snapshot is new or differs from the file.
    refused: list[str]  # The closed years and months that changed. Not empty: nothing is written.
    differences: list[str]  # Each difference from the file, open years and metadata too.
    unsealed: list[str]  # The books with closed periods and no price seal in the file (a dry run: after a real one).


@op("snapshot.write", SnapshotWriteIn, SnapshotWriteOut, writes=True, confirm="SNAPSHOT", cli_only=True)
def snapshot_write(inp: SnapshotWriteIn) -> SnapshotWriteOut:
    """Write the snapshot of the closed years and months (after a lock). It refuses a change of a closed period.

    With no snapshot file and closed periods in the books, it refuses unless `first` (the first snapshot).
    A snapshot of bookbot 0.5.0 seals no price, and it stays as it is until a digest changes: `seal_prices` adds the
    seals now."""
    books = load_books(inp.root)
    path = (books.root / (inp.file or books.names.snapshot_file)).resolve()
    if not path.is_relative_to(books.root.resolve()):
        raise OpError("the snapshot file must be inside the repo")
    with nullcontext() if inp.dry_run else ledger_lock(books.root, purpose="snapshot.write"):
        result = snapshot.write(books, path, allow_closed_change=inp.allow_closed_change, dry_run=inp.dry_run,
                                first=inp.first, seal_prices=inp.seal_prices)
    refused = result["refused"]
    return SnapshotWriteOut(ok=not refused, dry_run=inp.dry_run, file=str(path.relative_to(books.root.resolve())),
                            written=result["changed"] and not inp.dry_run and not refused, changed=result["changed"],
                            refused=refused, differences=result["differences"], unsealed=result["unsealed"])
