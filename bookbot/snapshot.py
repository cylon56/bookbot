"""A digest of the booked output of each book, to prove that a code change did not change the books.

  uv run python -m bookbot.snapshot            compare with tests/snapshots/books.json (exit 1 on a difference)
  uv run python -m bookbot.snapshot --write    write the snapshot (only when a change of the books is intended)

`--write` refuses when a closed year or a closed month of the old snapshot changed. Add `--allow-closed-change` only
after the owner of the books approved that change.
  uv run python -m bookbot.snapshot --all      also compare the open years and the metadata (for a refactor: take
                                               the --all snapshot before the change, compare after it)

For each book and year there are two digests of the transactions, balances, pads, opens and closes:
  core: the entry with no metadata (as the year lock sees it, but for every account).
  full: the entry with its metadata.
The default check compares the core digest of the closed years. They change only with owner approval.

A book that closes by month (`custom "period-close" "YYYY-MM"` entries, see periods/month_close.py) also has a
"months" key next to "years": the same two digests for each closed month. The default check compares them too. A
book with no period-close entry has no "months" key, so its snapshot does not change. The month digests cover the
entries that the month lock covers (periods/month_lock.py: the options of the plugin, or of the
`custom "month-lock-options"` entry). With no options they cover every entry, as the year digests do.

A written snapshot also seals the prices, which KINDS and the digests above leave out: "prices" (a digest for each
closed year that has price entries; {} with none) and, for a book that closes by month, "price_months" (a digest for
each closed month, "" with no price). The default check compares the closed years and the closed months only, so a
price added today in an open month is no change. A file of bookbot 0.5.0 has neither key: it seals no price, and it
stays as it is until a digest changes, or until the owner asks for the seal: `bookbot snapshot.write --seal-prices`.

The file also records the versions that wrote it, at the top level: "bookbot_version" and "beancount_version"
(META_KEYS). They are no book: books_of() leaves them out, and compare() looks at the books only. A write that changes
no digest keeps the file as it is (also its versions, or no versions in a file of bookbot 0.5.0 and older), so an
upgrade alone does not change the file.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from beancount import loader
from beancount.core import data
from beancount.parser import printer

from bookbot import __version__
from bookbot.config import RESERVED_BOOK_IDS, BookSet, load_books
from bookbot.generated import write_generated
from bookbot.periods import month_close, month_lock

KINDS = (data.Transaction, data.Balance, data.Pad, data.Open, data.Close)
SNAPSHOT = "tests/snapshots/books.json"
SKIP_META = {"filename", "lineno", "__tolerances__", "__automatic__"}
PRICE_KEYS = ("prices", "price_months")  # The price seal of a book snapshot (of_book).
META_KEYS = RESERVED_BOOK_IDS  # Top-level keys of the file that are not a book; config refuses them as book ids.


def versions() -> dict[str, str]:
    """The versions of bookbot and Beancount of this process, as the snapshot file records them."""
    import beancount

    return {"bookbot_version": __version__, "beancount_version": str(getattr(beancount, "__version__", ""))}


def books_of(snap: dict) -> dict[str, dict]:
    """The books of a snapshot (book id -> its digests), without the version keys of the file (META_KEYS)."""
    return {k: v for k, v in (snap or {}).items() if k not in META_KEYS and isinstance(v, dict)}


def _strip(entry, keep_meta: bool):
    meta = {k: v for k, v in sorted((entry.meta or {}).items()) if k not in SKIP_META} if keep_meta else {}
    if isinstance(entry, data.Transaction):
        postings = [p._replace(meta={k: v for k, v in sorted((p.meta or {}).items()) if k not in SKIP_META}
                               if keep_meta else None) for p in entry.postings]
        return entry._replace(meta=meta, postings=postings)
    return entry._replace(meta=meta)


def _hash(texts: list[str]) -> str:
    return hashlib.sha256("".join(sorted(texts)).encode()).hexdigest()[:16]


def digests(entries, *, core_only: bool = False, upto: int | None = None) -> dict[str, dict]:
    """Year -> {"count", "core", "full"}. The entries of a year are sorted, so a move between files changes nothing.

    A fast path for the default check (it compares the count and the core digest of the closed years only):
    core_only leaves out "full", and upto leaves out the years after it. The digests that it gives are the same."""
    years: dict[int, tuple[list[str], list[str]]] = {}
    for e in entries:
        if not isinstance(e, KINDS) or (upto is not None and e.date.year > upto):
            continue
        core, full = years.setdefault(e.date.year, ([], []))
        core.append(printer.format_entry(_strip(e, False)))
        if not core_only:
            full.append(printer.format_entry(_strip(e, True)))
    out = {}
    for year, (core, full) in sorted(years.items()):
        out[str(year)] = {"count": len(core), "core": _hash(core)}
        if not core_only:
            out[str(year)]["full"] = _hash(full)
    return out


def price_digests(entries, upto: int | None = None) -> dict[str, str]:
    """Year -> the digest of the price entries of that year (16 hex), for the years up to `upto` (the closed years;
    None: every year). A year with no price entry has no key. KINDS and the year digests leave prices out, so this
    is the only seal of the prices."""
    years: dict[int, list[str]] = {}
    for e in entries:
        if isinstance(e, data.Price) and (upto is None or e.date.year <= upto):
            years.setdefault(e.date.year, []).append(printer.format_entry(_strip(e, False)))
    return {str(year): _hash(texts) for year, texts in sorted(years.items())}


def price_month_digests(entries, months) -> dict[str, str]:
    """Closed month ("YYYY-MM") -> the digest of the price entries of that month ("" with none): a month that closes
    seals its prices, and the open months of the same year stay free (a price added today is not a change)."""
    texts: dict[str, list[str]] = {m: [] for m in months}
    for e in entries:
        if isinstance(e, data.Price):
            found = texts.get(month_lock.month_of(e.date))
            if found is not None:
                found.append(printer.format_entry(_strip(e, False)))
    return {m: (_hash(t) if t else "") for m, t in sorted(texts.items())}


def prices_digest(entries, until=None) -> str:
    """One digest of every price entry dated on or before `until` (all of them with no until): the prices that a
    report converts with. "" when there is none."""
    texts = [printer.format_entry(_strip(e, False)) for e in entries
             if isinstance(e, data.Price) and (until is None or e.date <= until)]
    return _hash(texts) if texts else ""


def price_differences(was: dict, now: dict, everything: bool = False, until=None) -> list[tuple[str, str]]:
    """(period, what) for each sealed price period of a book snapshot `was` that differs in `now`: each closed year
    (up to its closed_upto, the "prices" key) and each closed month (the "price_months" key). A snapshot with no
    "prices" key (bookbot 0.5.0 and older) seals nothing. everything: every year and month that either records.
    until: only the periods on or before that day (the prices a report up to that day uses)."""
    old_years = was.get("prices")
    if old_years is None:
        return []
    new_years = now.get("prices", {})
    upto = int(was.get("closed_upto", 0) or 0)
    years = sorted(y for y in set(old_years) | set(new_years) if everything or int(y) <= upto)
    old_months, new_months = was.get("price_months", {}), now.get("price_months", {})
    months = sorted(set(old_months) | set(new_months)) if everything else sorted(old_months)
    if until is not None:
        years = [y for y in years if int(y) <= until.year]
        months = [m for m in months if m <= f"{until:%Y-%m}"]

    def what(old: dict, new: dict, key: str) -> str:
        return "missing" if key not in new else "new" if key not in old else "digest"

    return ([(y, what(old_years, new_years, y)) for y in years if old_years.get(y) != new_years.get(y)]
            + [(m, what(old_months, new_months, m)) for m in months if old_months.get(m) != new_months.get(m)])


def prices_sealed(was: dict, until) -> bool:
    """The snapshot of a book seals the prices that a report up to `until` uses: its year is closed, or its month."""
    if was.get("prices") is None:
        return False
    return until.year <= int(was.get("closed_upto", 0) or 0) or f"{until:%Y-%m}" in was.get("price_months", {})


def closed_upto(entries) -> int:
    years = [int(e.values[0].value) for e in entries if isinstance(e, data.Custom) and e.type == "year-lock"]
    return max(years, default=0)


def _pair(core: list[str], full: list[str]) -> dict:
    return {"count": len(core),
            "core": hashlib.sha256("".join(sorted(core)).encode()).hexdigest()[:16],
            "full": hashlib.sha256("".join(sorted(full)).encode()).hexdigest()[:16]}


def month_digests(entries, options: str | None = None, *, core_only: bool = False) -> dict[str, dict]:
    """Closed month ("YYYY-MM") -> {"count", "core", "full"}, for each month with a period-close entry.

    `options` is the option text of the month lock (scope, custom, flag, meta). It limits the entries. A closed
    month with no entry has the count 0, so a later entry in that month is a change."""
    opts = month_lock.parse_options(options)
    months: dict[str, tuple[list[str], list[str]]] = {m: ([], []) for m in month_close.closed_months(entries)}
    for e in entries:
        texts = months.get(month_lock.month_of(e.date))
        if texts is None or not month_lock.covers(e, opts):
            continue
        texts[0].append(printer.format_entry(_strip(e, False)))
        if not core_only:
            texts[1].append(printer.format_entry(_strip(e, True)))
    if core_only:
        return {month: {"count": len(core), "core": _hash(core)} for month, (core, _) in sorted(months.items())}
    return {month: _pair(core, full) for month, (core, full) in sorted(months.items())}


def of_book(entries, errors, options_map=None, *, core_only: bool = False, upto: int | None = None,
            prices: bool = False, seal_all: bool = False) -> dict:
    """The snapshot of one loaded book. The "months" key is there only when the book has a closed month.

    prices (take): add the seal of the prices when the book has a price entry: "prices" (a digest for each closed
    year with price entries) and, with closed months, "price_months" (a digest for each closed month, "" with no
    price). seal_all (a written snapshot, check_of): add them also with no price entry at all ("prices": {}), so a
    price added later to a closed period is a difference. With neither, the keys are those of bookbot 0.5.0.
    core_only and upto: the fast path of the default check (digests); a written snapshot never uses it."""
    snap: dict[str, Any] = {"errors": len(errors), "closed_upto": closed_upto(entries),
            "years": digests(entries, core_only=core_only, upto=upto)}
    months = month_digests(entries, month_lock.book_options(entries, options_map), core_only=core_only)
    if months:
        snap["months"] = months
    if prices and (seal_all or any(isinstance(e, data.Price) for e in entries)):
        snap["prices"] = price_digests(entries, snap["closed_upto"])
        closed = month_close.closed_months(entries)
        if closed:
            snap["price_months"] = price_month_digests(entries, closed)
    return snap


def check_of(old_book: dict | None, entries, errors, options_map=None) -> dict:
    """The snapshot of a book for the default compare with old_book (its entry of the snapshot file): only the
    closed years of old_book, core digests only. The same differences as a full snapshot, in less time."""
    upto = int((old_book or {}).get("closed_upto", 0) or 0)
    return of_book(entries, errors, options_map, core_only=True, upto=upto, prices=True, seal_all=True)


def take(books: BookSet, check: dict | None = None, seal_all: bool = False) -> dict:
    """The snapshot of every book. check: an old snapshot to compare with by default (not everything): then only
    what that compare reads is computed (check_of), never a snapshot to write. seal_all: the price seal of every book,
    also of a book with no price entry yet (write)."""
    snap = {}
    old = books_of(check) if check is not None else None
    for book in books:
        entries, errors, options_map = loader.load_file(str(book.main_path))
        snap[book.id] = (check_of(old.get(book.id), entries, errors, options_map) if old is not None
                         else of_book(entries, errors, options_map, prices=True, seal_all=seal_all))
    return snap


def compare(old: dict, new: dict, everything: bool = False) -> list[str]:
    """The differences. Default: the core digest of the closed years and closed months of the old snapshot."""
    diffs = []
    old, new = books_of(old), books_of(new)
    for book_id, was in old.items():
        now = new.get(book_id)
        if now is None:
            diffs.append(f"{book_id}: the book is gone")
            continue
        if now["errors"] != was["errors"]:
            diffs.append(f"{book_id}: {was['errors']} load errors before, {now['errors']} now")
        for year, d in was["years"].items():
            if not everything and int(year) > was["closed_upto"]:
                continue
            n = now["years"].get(year)
            keys = ("count", "core", "full") if everything else ("count", "core")
            if n is None or any(n[k] != d[k] for k in keys):
                what = "missing" if n is None else ", ".join(k for k in keys if n[k] != d[k])
                diffs.append(f"{book_id} {year}: changed ({what})")
        if everything:
            diffs += [f"{book_id} {y}: new year" for y in now["years"] if y not in was["years"]]
        diffs += _compare_months(book_id, was.get("months"), now.get("months", {}), everything)
        diffs += _compare_prices(book_id, was, now, everything)
    return diffs


def _compare_prices(book_id: str, was: dict, now: dict, everything: bool) -> list[str]:
    """The sealed price periods that changed (price_differences): the closed years and the closed months."""
    return [f"{book_id} {period}: prices changed ({what})" for period, what in price_differences(was, now, everything)]


def _compare_months(book_id: str, was: dict | None, now: dict, everything: bool) -> list[str]:
    """The differences of the closed months. Each month of the old snapshot is closed, so each is compared.

    A snapshot with no "months" key did not record months: then only `everything` reports the closed months."""
    diffs = []
    keys = ("count", "core", "full") if everything else ("count", "core")
    for month, d in (was or {}).items():
        n = now.get(month)
        if n is None or any(n[k] != d[k] for k in keys):
            what = "missing" if n is None else ", ".join(k for k in keys if n[k] != d[k])
            diffs.append(f"{book_id} {month}: closed month changed ({what})")
    if was is not None or everything:
        diffs += [f"{book_id} {m}: closed month is not in the snapshot" for m in now if m not in (was or {})]
    return diffs


def closed_changes(old: dict, new: dict) -> list[str]:
    """The closed years and closed months of the old snapshot that changed or are gone. A new close is not one."""
    return [d for d in compare(old, new) if "changed (" in d or d.endswith("the book is gone")]


def closed_periods(snap: dict) -> list[str]:
    """The closed years and months of a snapshot, as "<book> <period>"."""
    out = []
    for book_id, s in sorted(books_of(snap).items()):
        out += [f"{book_id} {y}" for y in sorted(s["years"]) if int(y) <= s["closed_upto"]]
        out += [f"{book_id} {m}" for m in sorted(s.get("months", {}))]
    return out


def _without_seal(new: dict, old: dict) -> dict:
    """new, with no price seal on each book whose entry in old has none (a snapshot of bookbot 0.5.0)."""
    return {b: ({k: v for k, v in s.items() if k not in PRICE_KEYS} if "prices" not in (old.get(b) or {}) else s)
            for b, s in new.items()}


def unsealed(now: dict, snap: dict) -> list[str]:
    """The ids of the books that have a closed year or month in `now` (the books as they are) and no price seal in
    `snap` (the snapshot file), sorted."""
    have = books_of(snap)
    return sorted(b for b, s in books_of(now).items()
                  if (s["closed_upto"] or s.get("months")) and "prices" not in have.get(b, {}))


def write(books: BookSet, path: Path, *, allow_closed_change: bool = False, dry_run: bool = False,
          first: bool = False, seal_prices: bool = False) -> dict:
    """Take the snapshot of the books and write it to path (`--write`, and the operation snapshot.write).

    It refuses when a closed year or a closed month of the old snapshot changed, unless allow_closed_change (only
    after the owner approved that change). It also refuses when there is no old snapshot and the books have closed
    periods, unless first (the first snapshot of books that are locked already) or allow_closed_change: else a
    deleted file would let any change of a closed period through. With dry_run it writes nothing.

    seal_prices: write the price seals also when no digest changed (a file of bookbot 0.5.0 has none). The digests that
    the file has stay the same then. It refuses what a plain write refuses. The result:
      refused      the closed changes that stop the write (empty: no refusal)
      changed      the file is new or its text changes
      differences  each difference from the old snapshot, open years and metadata too
      unsealed     the books with closed periods and no price seal, in the file as this write leaves it (a dry run: as
                   a real one would)
    The file gets the versions of bookbot and Beancount (versions()) when its digests change; else it stays as it is."""
    new = take(books, seal_all=True)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    old = books_of(raw) if raw is not None else None
    refused = closed_changes(old, new) if old is not None and not allow_closed_change else []
    closed = closed_periods(new) if old is None and not (first or allow_closed_change) else []
    if closed:
        refused = [f"no snapshot file ({path.name}), but the books have closed periods ({', '.join(closed[:5])}"
                   f"{', ...' if len(closed) > 5 else ''}). Nothing to compare with. If this is the first snapshot "
                   "of these books, give first (--first). If the file was deleted, restore it from git"]
    differences = compare(old, new, everything=True) if old is not None else []
    # No digest changed: keep the file. A file of bookbot 0.5.0 (no price seal) stays as it is too, until a digest
    # changes or seal_prices asks for it; then the new file seals the prices.
    same = old is not None and (old == new or (not seal_prices and old == _without_seal(new, old)))
    kept = raw if raw is not None and same else {**new, **versions()}
    text = json.dumps(kept, indent=1, sort_keys=True) + "\n"
    changed = write_generated(path, text, dry_run=dry_run or bool(refused))
    return {"refused": refused, "changed": changed, "differences": differences,
            "unsealed": unsealed(new, (raw or {}) if refused else kept)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--allow-closed-change", action="store_true",
                    help="with --write: write also when a closed year or month changed (owner approval first)")
    ap.add_argument("--first", action="store_true",
                    help="with --write: the first snapshot of books that have closed periods (no file yet)")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--file", default=None, help="snapshot file (default: tests/snapshots/books.json)")
    args = ap.parse_args(argv)
    books = load_books()
    path = Path(args.file) if args.file else books.root / books.names.snapshot_file
    if args.write:
        refused = write(books, path, allow_closed_change=args.allow_closed_change, first=args.first)["refused"]
        if refused:
            print(json.dumps({"ok": False, "written": None, "refused": refused}))
            return 1
        print(json.dumps({"ok": True, "written": str(path)}))
        return 0
    old = json.loads(path.read_text(encoding="utf-8"))
    diffs = compare(old, take(books, None if args.all else old), everything=args.all)
    print(json.dumps({"ok": not diffs, "differences": diffs}))
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
