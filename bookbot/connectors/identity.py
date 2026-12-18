"""The text that names a line or an account of a file: the parts of an import-id, the input of a hash, an account ref.

An import-id is how bookbot knows a line that it has. When the same file gives another id in a newer version, each of
its lines is imported a second time. So the functions here are frozen: they do what bookbot 0.6.0 did, for ever, also
when the display text of a line (bookbot.connectors.clean_text) changes. A connector uses them for:
  - each part of an import-id, and each text that goes into the hash of one;
  - the account ref, which is in the import-id, in the account map of a step and in connectors.peek;
  - a comparison that decides which id a line gets, or which account of the map it belongs to.
Text that a person reads (a payee, a narration, an alert) is not identity: it goes through clean_text.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import TypeVar

from bookbot.connectors import clean_text

T = TypeVar("T")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
LEGACY = "import-id-0.6.0"  # The key of ImportedTxn.extra for an older id of the same line (see legacy_id).


def identity_text(value: object, limit: int = 200) -> str:
    """The text for an id, a hash or an account ref: control characters become spaces, one space between words, at
    most `limit` characters. Frozen: this is clean_text of bookbot 0.6.0, and its result must never change."""
    text = " ".join(_CONTROL.sub(" ", str(value or "")).split())
    return text[:limit]


def line_id(value: str) -> str:
    """The id cell of a CSV for an import-id: each control character and line or paragraph separator (Cc, Zl, Zp)
    becomes a space. The id is never shortened: two long ids with the same start are two lines. An id of ordinary text
    stays as it is. An id that changes here gets "~" and 8 hex digits of its raw text, so that it can never become the
    id of another line."""
    clean = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in value)
    if clean == value:
        return value
    return f"{clean}~{hashlib.sha256(value.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}"


def legacy_id(import_id: str) -> str:
    """An import-id made of the raw id cell, as the ledger of bookbot 0.6.0 has it (a line feed was written as a
    space). A line whose older id is in the book is known: see bookbot.connectors.post."""
    return import_id.replace("\n", " ")


def for_account(accounts: Mapping[str, T], ref: str) -> T | None:
    """What a step maps the account ref to: its own key, or the key as an alert shows it. A ref can hold a character
    that nobody sees (a direction mark in a bank name): the person copies the key from the alert, without it."""
    found = accounts.get(ref)
    return accounts.get(clean_text(ref)) if found is None else found


def is_ignored(ignored: Iterable[str], ref: str) -> bool:
    """True when ignore_accounts of a step lists the account ref, as it is or as an alert shows it."""
    names = set(ignored)
    return ref in names or clean_text(ref) in names
