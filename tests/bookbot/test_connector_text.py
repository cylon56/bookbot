"""clean_text of the connectors: the text of a bank, fit to show. No invisible character, no control character."""

import sys
import unicodedata

import pytest

from bookbot.connectors import clean_text


@pytest.mark.parametrize("raw, shown", [
    ("SHOP\u202eTFIG", "SHOPTFIG"),  # A bidirectional override.
    ("PAY\u200bPAL", "PAYPAL"),  # A zero-width space.
    ("PAY\u200dPAL\ufeff", "PAYPAL"),
    ("soft\u00adhyphen", "softhyphen"),
    ("a\ue000b", "ab"),  # Private use.
    ("a\ud800b", "ab"),  # A lone surrogate.
    ("a\u2028b\u2029c", "a b c"),
    ("a\x00b\x1b[31mc\x7fd\x85e\x9bf", "a b [31mc d e f"),
    ("a\r\n\tb", "a b"),
    ("  two   words here ", "two words here"),
    ("Café Zürich 日本 \U0001f600", "Café Zürich 日本 \U0001f600"),  # Letters and emoji stay.
    ("\u200b\u202e", ""),
    (None, ""),
    (12.5, "12.5"),
])
def test_the_text_is_visible_and_on_one_line(raw, shown):
    assert clean_text(raw) == shown


def test_no_character_of_the_five_categories_or_a_control_character_is_left():
    bad = {"Cf", "Cs", "Co", "Zl", "Zp", "Cc"}
    every = "x".join(chr(n) for n in range(sys.maxunicode + 1) if unicodedata.category(chr(n)) in bad)
    out = clean_text(every, limit=len(every))
    assert not {unicodedata.category(c) for c in out} & bad


@pytest.mark.parametrize("text", ["a" * 9 + " b", "a\u200b" * 30, "\u2028 x" * 30, "ab \u202e cd ef gh", "plain"])
def test_it_is_idempotent_and_keeps_its_limit(text):
    once = clean_text(text, limit=10)
    assert len(once) <= 10 and clean_text(once, limit=10) == once
    assert len(clean_text("x" * 10_000)) == 200


def test_the_limit_counts_what_shows():
    assert clean_text("\u200b" * 500 + "SHOP") == "SHOP"
