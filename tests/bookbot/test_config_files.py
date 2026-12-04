"""Book.file (named config files) and Book.require_accounts (roles that code needs), from books.yaml."""


import pytest

from bookbot.config import Book


def book(**kw):
    return Book(id="b", main="main.beancount", ledger_dir="ledger", locks="ledger/locks.beancount", **kw)


def test_file_gives_the_path_under_the_root(tmp_path):
    b = book(files={"targets": "scripts/targets.yaml"}, root=tmp_path)
    assert b.file("targets") == tmp_path / "scripts" / "targets.yaml"


def test_an_unknown_file_name_fails_with_the_known_names():
    b = book(files={"targets": "x.yaml", "hints": "y.yaml"})
    with pytest.raises(KeyError, match=r"book b: no file named 'nope' in books.yaml \(files: hints, targets\)"):
        b.file("nope")


def test_a_book_with_no_files_says_none():
    with pytest.raises(KeyError, match="files: none"):
        book().file("targets")


def test_require_accounts_names_every_missing_role():
    b = book(accounts={"card": "Liabilities:Card"})
    assert b.require_accounts("card") == {"card": "Liabilities:Card"}
    with pytest.raises(KeyError, match="'owner_draws', 'review'"):
        b.require_accounts("card", "owner_draws", "review")
