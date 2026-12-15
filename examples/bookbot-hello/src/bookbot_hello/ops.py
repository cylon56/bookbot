"""The operations of the plugin. Each name is hello.<op>. Import only from bookbot.api."""

from pathlib import Path

from pydantic import BaseModel, Field

from bookbot.api import OpError, find_root, ledger_lock, load_books, op, plugin_settings, replace_file

ROOT_HELP = "the repo root (default: the nearest folder with a books.yaml)"


class GreetIn(BaseModel):
    root: str | None = Field(None, description=ROOT_HELP)  # A surface fixes it: an agent cannot point it elsewhere.


class GreetOut(BaseModel):
    ok: bool
    text: str
    books: list[str]


@op("hello.greet", GreetIn, GreetOut, ui="Say hello")
def greet(inp: GreetIn) -> GreetOut:
    """Say hello, with the books of this repo."""
    books = load_books(inp.root)
    settings = plugin_settings("hello", books.root)
    return GreetOut(ok=True, text=f"{settings.greeting}, {len(books.books)} book(s)", books=sorted(books.books))


class NoteIn(BaseModel):
    text: str = Field(description="the line to add")
    dry_run: bool = Field(True, description="show the new file and write nothing")  # A write is never the default.
    root: str | None = Field(None, description=ROOT_HELP)


class NoteOut(BaseModel):
    ok: bool
    dry_run: bool
    file: str
    lines: int


@op("hello.note", NoteIn, NoteOut, writes=True, confirm="NOTE")
def note(inp: NoteIn) -> NoteOut:
    """Add a line to the notes file of the repo (books.yaml plugins.hello.config.notes_file)."""
    root = find_root(Path(inp.root) if inp.root else None)
    settings = plugin_settings("hello", root)
    if "\n" in inp.text or not inp.text.strip():
        raise OpError("text is one line, not empty")
    path = root / settings.notes_file
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    new = old + inp.text.strip() + "\n"
    if not inp.dry_run:
        with ledger_lock(root, purpose="hello.note"):  # One writer at a time, as bookbot's own writes.
            path.parent.mkdir(parents=True, exist_ok=True)
            replace_file(path, new)  # In one step: a reader never sees half a file.
    return NoteOut(ok=True, dry_run=inp.dry_run, file=settings.notes_file, lines=len(new.splitlines()))
