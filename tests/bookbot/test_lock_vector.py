"""Frozen test vector for the year-lock digest (version 2).

Other repos store this digest in their locks files. If the format changes, every locked year in every
repo fails. So these values are literals: computed once with the code of 2026-12-02, never with the code
under test. Do not edit them to make a test pass. Change the digest only with a new lock version.

The digest covers: transaction, balance, pad, open, close (and the custom types named in the options).
It ignores: metadata, comments, line numbers, whitespace, note, document, price, and other custom types.
"""

from beancount import loader

from bookbot.periods import year_lock as yl

LEDGER = '''
option "operating_currency" "USD"

2024-01-01 open Assets:Bank USD
2024-01-01 open Assets:Crypto:BTC BTC "STRICT"
2024-01-01 open Income:Consulting
2024-01-01 open Expenses:Café
2024-01-01 open Equity:Opening
2024-01-02 pad Assets:Bank Equity:Opening
2024-01-03 * "Acme" "Bêta ünïcode narration, 日本"
  invoice: "9001"
  Assets:Bank  100.00 USD
    note: "first"
  Income:Consulting  -100.00 USD
2024-01-04 balance Assets:Bank 100.00 USD
2024-02-01 * "Exchange" "Buy BTC" #crypto ^trade-1
  Assets:Crypto:BTC  0.5 BTC {40000.00 USD, 2024-02-01}
  Assets:Bank  -20000.00 USD
2024-03-01 price BTC 41000.00 USD
2024-03-02 note Assets:Bank "A note"
2024-03-03 document Assets:Bank "/tmp/doc.pdf"
2024-04-01 custom "tax-return" "2024" "filed"
2024-04-02 custom "other-kind" "x"
2024-05-01 * "Exchange" "Sell BTC at price"
  Assets:Crypto:BTC  -0.1 BTC {40000.00 USD, 2024-02-01} @ 42000.00 USD
  Assets:Bank  4200.00 USD
  Income:Consulting
2024-12-31 close Expenses:Café
2025-01-05 * "Next year"
  Assets:Bank  1.00 USD
  Income:Consulting  -1.00 USD
'''

# Core: no options. Full: custom=tax-return.
CORE_2024 = "8b68a3d63f2222641c4dfcabbd37c89ea32d4e86af7d0bf972399a9fbf5ed5b1"
FULL_2024 = "52bb42ec94190f335747962883f544b418e2bcd180b1d659853c346995cd03b9"
CORE_2025 = "6fad163b223831939ef80cd37545430616ba6655ebc28001aad814932b44704f"
COUNT_CORE_2024, COUNT_FULL_2024, COUNT_2025 = 11, 12, 1
CUSTOMS = frozenset({"tax-return"})


def _digest(text, year, customs=frozenset()):
    entries, _errors, _ = loader.load_string(text)  # Load errors (a missing document file) do not matter here.
    prints = yl.fingerprints(entries, year, None, customs)
    return yl.digest_of(fp for fp, _ in prints), len(prints)


def test_core_digest_is_frozen():
    assert _digest(LEDGER, 2024) == (CORE_2024, COUNT_CORE_2024)
    assert _digest(LEDGER, 2025) == (CORE_2025, COUNT_2025)


def test_full_digest_is_frozen():
    assert _digest(LEDGER, 2024, CUSTOMS) == (FULL_2024, COUNT_FULL_2024)


def test_lock_entry_with_frozen_digest_passes_the_plugin():
    lock = f'\n2024-12-31 custom "year-lock" "2024" "{CORE_2024}"\n  version: "2"\n'
    entries, _, _ = loader.load_string(LEDGER + lock)
    _entries, errors = yl.year_lock(entries, {})
    assert errors == []
    bad = LEDGER.replace("-100.00 USD", "-101.00 USD") + lock
    entries, _, _ = loader.load_string(bad)
    assert len(yl.year_lock(entries, {})[1]) == 1


def test_digest_ignores_comments_lines_whitespace_and_order():
    assert _digest("; a comment\n\n\n" + LEDGER, 2024) == (CORE_2024, COUNT_CORE_2024)
    assert _digest(LEDGER.replace("\n  Assets:Bank  100.00 USD", "\n      Assets:Bank     100.00   USD"),
                   2024) == (CORE_2024, COUNT_CORE_2024)
    swapped = LEDGER.replace(
        "  Assets:Bank  100.00 USD\n    note: \"first\"\n  Income:Consulting  -100.00 USD",
        "  Income:Consulting  -100.00 USD\n  Assets:Bank  100.00 USD\n    note: \"first\"")
    assert swapped != LEDGER
    assert _digest(swapped, 2024) == (CORE_2024, COUNT_CORE_2024)


def test_digest_ignores_metadata_and_unlocked_entry_types():
    assert _digest(LEDGER.replace('invoice: "9001"', 'invoice: "9999"'), 2024)[0] == CORE_2024
    assert _digest(LEDGER.replace('note: "first"', 'note: "changed"'), 2024)[0] == CORE_2024
    assert _digest(LEDGER.replace("41000.00 USD", "99999.00 USD"), 2024)[0] == CORE_2024  # price
    assert _digest(LEDGER.replace('"A note"', '"Other"'), 2024)[0] == CORE_2024  # note
    assert _digest(LEDGER.replace('"other-kind" "x"', '"other-kind" "y"'), 2024, CUSTOMS)[0] == FULL_2024


def test_digest_sees_changes():
    for old, new in [
        ("-100.00 USD", "-100.01 USD"),  # amount
        ("2024-01-03 *", "2024-01-05 *"),  # date
        ("Income:Consulting  -100.00", "Income:Other  -100.00"),  # account
        ("ünïcode", "unicode"),  # narration
        ("#crypto", "#other"),  # tag
        ("^trade-1", "^trade-2"),  # link
        ("{40000.00 USD, 2024-02-01}\n  Assets:Bank", "{40001.00 USD, 2024-02-01}\n  Assets:Bank"),  # cost
        ("@ 42000.00 USD", "@ 42001.00 USD"),  # price
        ("balance Assets:Bank 100.00 USD", "balance Assets:Bank 101.00 USD"),  # balance
        ("close Expenses:Café", "close Expenses:Other"),  # close
    ]:
        assert old in LEDGER, old
        assert _digest(LEDGER.replace(old, new, 1), 2024)[0] != CORE_2024, old
    assert _digest(LEDGER.replace('"tax-return" "2024" "filed"', '"tax-return" "2024" "other"'), 2024, CUSTOMS)[0] \
        != FULL_2024


def test_a_change_in_one_year_leaves_the_other_year_alone():
    changed = LEDGER.replace("Next year", "Changed")
    assert _digest(changed, 2024)[0] == CORE_2024
    assert _digest(changed, 2025)[0] != CORE_2025


# The lock digest hashes the booked number of an elided posting. Beancount 3.2.1 and 3.2.2 interpolated with the
# finest tolerance of the transaction; 3.2.3 made that an option (`use_precise_interpolation`, off by default). So
# pyproject.toml excludes 3.2.1 and 3.2.2, and turning the option on in a book changes its locks (relock).

MIXED = '''
2024-01-01 open Assets:Bank
2024-01-01 open Expenses:Food
2024-03-01 * "Lunch"
  Expenses:Food  4.8 EUR
  Expenses:Food  2.97 EUR
  Assets:Bank
'''


def test_an_elided_posting_books_with_the_default_interpolation():
    entries, errors, _ = loader.load_string(MIXED)
    assert not errors
    txn = [e for e in entries if hasattr(e, "postings")][0]
    assert str(txn.postings[-1].units) == "-7.8 EUR"  # 3.2.1 and 3.2.2 give -7.77 EUR: every lock of it breaks.


def test_pyproject_excludes_the_beancount_versions_that_change_interpolation_and_the_fava_without_a_host_check():
    import tomllib
    from pathlib import Path

    meta = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text())["project"]
    beancount = next(d for d in meta["dependencies"] if d.startswith("beancount"))
    assert {"!=3.2.1", "!=3.2.2", ">=3"} <= set(beancount.removeprefix("beancount").replace(" ", "").split(","))
    # fava-dashboards 2.0.3: the first that gives query rows as objects with Fava 1.31 (the starter dashboards).
    assert meta["optional-dependencies"]["fava"] == ["fava>=1.31", "fava-dashboards>=2.0.3"]
