"""The snapshot file records the versions of bookbot and Beancount that wrote it, and still reads a file of bookbot
0.5.0 (no version keys). The digests ("years", "months") do not change."""

import json

import bookbot
from bookbot import checks, snapshot
from bookbot.config import load_books
from bookbot.starter import init

V050 = {"b": {"errors": 0, "closed_upto": 2025, "years": {"2025": {"count": 1, "core": "a", "full": "b"}}}}


def test_compare_and_closed_periods_ignore_the_version_keys():
    with_versions = {**V050, "bookbot_version": "9.9.9", "beancount_version": "3.2.0"}
    assert snapshot.books_of(with_versions) == V050
    assert snapshot.compare(V050, with_versions) == [] and snapshot.compare(with_versions, V050) == []
    assert snapshot.compare(with_versions, with_versions, everything=True) == []
    assert snapshot.closed_periods(with_versions) == ["b 2025"]
    assert snapshot.closed_changes(with_versions, V050) == []


def test_versions_are_strings_of_this_process():
    v = snapshot.versions()
    assert set(v) == set(snapshot.META_KEYS) and v["bookbot_version"] == bookbot.__version__ and v["beancount_version"]


def test_a_snapshot_of_0_5_0_still_checks_and_stays_as_it_is_until_a_digest_changes(tmp_path):
    root = tmp_path / "books"
    assert init(root, year=2026)["ok"]
    path = root / "books" / "snapshot.json"
    books = load_books(root)
    v050 = json.dumps(snapshot.take(books), indent=1, sort_keys=True) + "\n"  # As bookbot 0.5.0 wrote it.
    path.write_text(v050, encoding="utf-8", newline="\n")
    result = checks.check_all(checks.CheckIn(root=str(root), commands=False))
    assert result.ok and any(r.check == "snapshot" and r.ok for r in result.results)
    out = snapshot.write(books, path)
    assert out == {"refused": [], "changed": False, "differences": [], "unsealed": []}
    assert path.read_text(encoding="utf-8") == v050  # An upgrade alone does not change the file.
    year = root / "books" / "personal" / "years" / "2026.beancount"
    year.write_text(year.read_text(encoding="utf-8") + '\n2026-01-02 open Assets:Cash USD\n', encoding="utf-8",
                    newline="\n")
    out = snapshot.write(load_books(root), path)
    written = json.loads(path.read_text(encoding="utf-8"))
    assert out["changed"] and written["bookbot_version"] == bookbot.__version__ and written["beancount_version"]
    # The digest structure is the same; a written file now seals the prices too ({}: the book has none yet).
    assert set(written["personal"]) == {"closed_upto", "errors", "years", "prices"}
    assert written["personal"]["prices"] == {}
    assert checks.check_all(checks.CheckIn(root=str(root), commands=False)).ok


def _without_seals(path):
    """Make the snapshot file one of bookbot 0.5.0: no price seal, no versions. Its bytes."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    old = {b: {k: v for k, v in s.items() if k not in snapshot.PRICE_KEYS}
           for b, s in snapshot.books_of(doc).items()}
    path.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return path.read_bytes()


def test_seal_prices_adds_the_seals_to_a_snapshot_of_0_5_0_and_changes_no_digest(tmp_path):
    root = tmp_path / "books"
    assert init(root, demo=True)["ok"]  # 2024 is locked, with prices.
    path = root / "books" / "snapshot.json"
    sealed = path.read_bytes()
    v050 = _without_seals(path)
    books = load_books(root)
    plain = snapshot.write(books, path)
    assert (plain["changed"], plain["unsealed"]) == (False, ["personal"]) and path.read_bytes() == v050

    dry = snapshot.write(books, path, seal_prices=True, dry_run=True)
    assert (dry["changed"], dry["refused"], dry["unsealed"]) == (True, [], []) and path.read_bytes() == v050
    out = snapshot.write(books, path, seal_prices=True)
    assert out == dry
    new, old = json.loads(path.read_text(encoding="utf-8")), json.loads(v050)
    assert {k: v for k, v in new.items() if k not in snapshot.META_KEYS} == {
        "personal": {**old["personal"], "prices": new["personal"]["prices"]}}
    assert set(new["personal"]["prices"]) == {"2024"} and path.read_bytes() == sealed

    again = snapshot.write(books, path, seal_prices=True)  # A second run changes nothing.
    assert (again["changed"], again["unsealed"]) == (False, []) and path.read_bytes() == sealed


def test_the_new_seal_catches_a_price_that_changes_later(tmp_path):
    root = tmp_path / "books"
    assert init(root, demo=True)["ok"]
    path = root / "books" / "snapshot.json"
    _without_seals(path)
    prices = root / "books" / "personal" / "prices.beancount"

    def change():
        text = prices.read_text(encoding="utf-8")
        prices.write_text(text + "\n2024-06-30 price VBMPX 1.00 USD\n", encoding="utf-8", newline="\n")
        found = snapshot.compare(json.loads(path.read_text(encoding="utf-8")),
                                 snapshot.take(load_books(root), seal_all=True))
        prices.write_text(text, encoding="utf-8", newline="\n")
        return found

    assert change() == []
    assert snapshot.write(load_books(root), path, seal_prices=True)["changed"]
    assert change() == ["personal 2024: prices changed (digest)"]


def test_a_book_cannot_take_the_name_of_a_version_key(tmp_path):
    import pytest

    from bookbot.config import ConfigError

    for name in snapshot.META_KEYS:
        root = tmp_path / name
        root.mkdir()
        (root / "books.yaml").write_text(f"books:\n  {name}: {{main: m.beancount, ledger_dir: l}}\n", encoding="utf-8")
        with pytest.raises(ConfigError, match="reserved"):
            load_books(root)
