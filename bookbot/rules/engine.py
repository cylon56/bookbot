"""The rule engine: typed rules, a neutral view of a line, and first match wins.

The engine is deterministic and has no IO. It does not know a book. A book gives two things:
  - a Profile: its conventions as data (the text that a pattern searches, the sign of the amount limits, how the
    account filter is compared);
  - an adapter function in the book's code that makes a Candidate from the book's own line type.

A rule has a match part and an outcome part. All conditions of the match part must hold. The engine carries the
outcome part (`to`, `action`, `extra`) and does not interpret it, except for the `{placeholder}` templates in `to`.
"""

import datetime as dt
import re
import unicodedata
from collections.abc import Iterable, Iterator
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

FLAGS = {"i": re.I, "m": re.M, "s": re.S, "x": re.X}
# The conditions, in the order that why_not() tests them.
CONDITIONS = ("since", "until", "text", "exact", "accounts", "categories", "multiple_of", "min", "max")


class RuleError(ValueError):
    """A rule or a rule file is not valid. The message names the file and the rule id."""


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Profile(_Model):
    """The conventions of one book, as data."""

    id: str
    # Rule text name -> the Candidate text fields that a pattern of that name searches, joined with `text_join`.
    # A name that is not here is the Candidate text field of the same name.
    text: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    text_join: str = " "
    flags: str = "i"  # The regex flags of a pattern that gives none (letters of FLAGS).
    # The sign of money out in the amount limits of the rules. A Candidate amount is always positive for money out.
    money_out: Literal["positive", "negative"] = "positive"
    amount: Literal["signed", "absolute"] = "signed"  # What min, max and multiple_of test.
    accounts: Literal["exact", "casefold"] = "exact"  # How the account and category filters compare a value.
    placeholders: tuple[str, ...] = ()  # The names that a `to` template can use.


class TextMatch(_Model):
    """A regex that is searched (not anchored) in one named text."""

    field: str = "payee"
    pattern: str
    flags: str = "i"
    _regex: re.Pattern = PrivateAttr()

    @model_validator(mode="after")
    def _compile(self) -> "TextMatch":
        unknown = sorted(set(self.flags) - set(FLAGS))
        if unknown:
            raise ValueError(f"unknown regex flag {unknown[0]!r} (use {', '.join(FLAGS)})")
        bits = 0
        for letter in self.flags:
            bits |= FLAGS[letter]
        try:
            self._regex = re.compile(self.pattern, bits)
        except re.error as e:
            raise ValueError(f"bad regex {self.pattern!r}: {e}") from None
        return self

    @property
    def regex(self) -> re.Pattern:
        return self._regex

    @classmethod
    def of(cls, field: str, regex: re.Pattern) -> "TextMatch":
        """A TextMatch from a compiled regex: the same pattern and the same flags (of FLAGS)."""
        return cls(field=field, pattern=regex.pattern, flags="".join(k for k, bit in FLAGS.items() if regex.flags & bit))


def exact_key(text: str) -> str:
    """The form that an exact text match compares: Unicode NFC, one space between words, case folded."""
    return " ".join(unicodedata.normalize("NFC", str(text)).split()).casefold()


# What a connector writes when the bank gives no text at all. Lines with nothing in common have it, so it is never the
# text of an exact match.
PLACEHOLDERS = frozenset({"(no description)", "qif entry"})  # As exact_key gives them.


def is_placeholder(text: str) -> bool:
    return exact_key(text) in PLACEHOLDERS


def shown_payee(payee: str | None, narration: str | None) -> str:
    """The text that a person takes as the payee of a line, for an exact match: its payee, or its narration when the
    payee is empty or blank (many banks give one text only). A narration never stands in for a payee that is there. ""
    for a placeholder of a connector. The engine and rules.add both use this, so a preview says what a rule does."""
    text = str(payee or "") if exact_key(payee or "") else str(narration or "")
    return "" if is_placeholder(text) else text


class ExactText(_Model):
    """A text that must equal one named Candidate text field as a whole: no regex, no search. Spaces between words
    and case do not count ("Trader  JOE'S" equals "trader joe's"); every other character does, so "Store" does not
    match "Store 2" and "AT&T (Wireless).*" matches only that text. It compares the Candidate field itself, not the
    joined text of Profile.text. The field `payee` of a line with no payee is its narration (shown_payee)."""

    field: str = "payee"
    value: str = Field(min_length=1)

    @model_validator(mode="after")
    def _not_blank(self) -> "ExactText":
        if not exact_key(self.value):
            raise ValueError("an exact text must not be blank")
        return self

    def text_of(self, candidate: "Candidate") -> str:
        """The text of the line that this condition compares."""
        if self.field == "payee":
            return shown_payee(candidate.text.get("payee"), candidate.text.get("narration"))
        return candidate.text.get(self.field, "")

    def matches(self, candidate: "Candidate") -> bool:
        return exact_key(self.text_of(candidate)) == exact_key(self.value)


class Match(_Model):
    """The conditions of a rule. An empty or missing condition always holds."""

    text: tuple[TextMatch, ...] = ()
    exact: tuple[ExactText, ...] = ()
    accounts: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    min: Decimal | None = None  # Inclusive.
    max: Decimal | None = None  # Inclusive.
    multiple_of: Decimal | None = Field(default=None, gt=0)
    since: dt.date | None = None  # The first day, inclusive.
    until: dt.date | None = None  # The last day, inclusive.

    @model_validator(mode="after")
    def _dates(self) -> "Match":
        if self.since and self.until and self.until < self.since:
            raise ValueError(f"`until` {self.until} is before `since` {self.since}")
        return self


class Rule(_Model):
    id: str = Field(min_length=1)
    match: Match = Field(default_factory=Match)
    to: str | None = None  # The target account. It can hold {placeholder} templates.
    action: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)  # Outcome fields of the book (share, payer, narration).


class Candidate(_Model):
    """The neutral view of one line. The adapter of a book fills it."""

    text: dict[str, str] = Field(default_factory=dict)
    account: str = ""  # The value that the `accounts` filter of the book compares.
    category: str = ""
    amount: Decimal  # Positive: money out. Negative: money in.
    date: dt.date
    placeholders: dict[str, str] = Field(default_factory=dict)  # The values for the `to` templates.


def text_of(name: str, candidate: Candidate, profile: Profile) -> str:
    """The text that a pattern with this name searches."""
    fields = profile.text.get(name)
    if fields is None:
        return candidate.text.get(name, "")
    return profile.text_join.join(candidate.text.get(f, "") for f in fields)


def rule_amount(candidate: Candidate, profile: Profile) -> Decimal:
    """The amount of the line as the rule limits of this profile see it."""
    if profile.amount == "absolute":
        return abs(candidate.amount)
    return candidate.amount if profile.money_out == "positive" else -candidate.amount


def _listed(value: str, allowed: tuple[str, ...], profile: Profile) -> bool:
    if profile.accounts == "casefold":
        return value.casefold() in {a.casefold() for a in allowed}
    return value in allowed


def _failures(rule: Rule, candidate: Candidate, profile: Profile) -> Iterator[tuple[str, int]]:
    """Each failed condition as (condition, index of the text pattern), in the order of CONDITIONS."""
    m = rule.match
    if m.since and candidate.date < m.since:
        yield "since", 0
    if m.until and candidate.date > m.until:
        yield "until", 0
    for i, t in enumerate(m.text):
        if not t.regex.search(text_of(t.field, candidate, profile)):
            yield "text", i
    for i, x in enumerate(m.exact):
        if not x.matches(candidate):
            yield "exact", i
    if m.accounts and not _listed(candidate.account, m.accounts, profile):
        yield "accounts", 0
    if m.categories and not _listed(candidate.category, m.categories, profile):
        yield "categories", 0
    if m.multiple_of is not None or m.min is not None or m.max is not None:
        amount = rule_amount(candidate, profile)
        if m.multiple_of is not None and amount % m.multiple_of != 0:
            yield "multiple_of", 0
        if m.min is not None and amount < m.min:
            yield "min", 0
        if m.max is not None and amount > m.max:
            yield "max", 0


def _reason(rule: Rule, candidate: Candidate, profile: Profile, condition: str, index: int) -> str:
    m = rule.match
    if condition == "since":
        return f"since: the date {candidate.date} is before {m.since}"
    if condition == "until":
        return f"until: the date {candidate.date} is after {m.until}"
    if condition == "text":
        t = m.text[index]
        return f"{t.field}: the text {text_of(t.field, candidate, profile)!r} does not match {t.pattern!r}"
    if condition == "exact":
        x = m.exact[index]
        return f"{x.field}: the text {x.text_of(candidate)!r} is not exactly {x.value!r}"
    if condition == "accounts":
        return f"accounts: {candidate.account!r} is not in {list(m.accounts)}"
    if condition == "categories":
        return f"categories: {candidate.category!r} is not in {list(m.categories)}"
    amount = rule_amount(candidate, profile)
    if condition == "multiple_of":
        return f"multiple_of: the amount {amount} is not a multiple of {m.multiple_of}"
    if condition == "min":
        return f"amount: {amount} is less than the min {m.min}"
    return f"amount: {amount} is more than the max {m.max}"


def matches(rule: Rule, candidate: Candidate, profile: Profile) -> bool:
    """True if all conditions of the rule hold for the line."""
    return next(_failures(rule, candidate, profile), None) is None


def why_not(rule: Rule, candidate: Candidate, profile: Profile) -> str | None:
    """The first failed condition as text (the order is CONDITIONS), or None if the rule matches."""
    failed = next(_failures(rule, candidate, profile), None)
    return _reason(rule, candidate, profile, *failed) if failed else None


def all_failures(rule: Rule, candidate: Candidate, profile: Profile) -> list[str]:
    """Each failed condition as text. An empty list: the rule matches."""
    return [_reason(rule, candidate, profile, c, i) for c, i in _failures(rule, candidate, profile)]


def first_match(rules: Iterable[Rule], candidate: Candidate, profile: Profile) -> Rule | None:
    """The first rule that matches, in the order given. No later rule is tried."""
    for rule in rules:
        if next(_failures(rule, candidate, profile), None) is None:
            return rule
    return None


def target(rule: Rule, candidate: Candidate) -> str | None:
    """The target account of the rule for this line: `to` with each {placeholder} of the line filled in."""
    to = rule.to
    if to is None:
        return None
    for name, value in candidate.placeholders.items():
        to = to.replace("{" + name + "}", value)
    return to


class RuleSet(_Model):
    """The rules of one book in file order, with the profile of the book."""

    profile: Profile
    rules: tuple[Rule, ...] = ()
    source: str = ""  # The file (and section) that the rules come from, for messages.

    @model_validator(mode="after")
    def _unique_ids(self) -> "RuleSet":
        seen: set[str] = set()
        for rule in self.rules:
            if rule.id in seen:
                raise ValueError(f"duplicate rule id {rule.id!r}")
            seen.add(rule.id)
        return self

    def get(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    def first_match(self, candidate: Candidate) -> Rule | None:
        """The first rule of the file that matches the line."""
        return first_match(self.rules, candidate, self.profile)

    def why_not(self, rule: Rule, candidate: Candidate) -> str | None:
        """The first failed condition of the rule for this line, or None if the rule matches."""
        return why_not(rule, candidate, self.profile)

    def target(self, rule: Rule, candidate: Candidate) -> str | None:
        return target(rule, candidate)

    def nearest(self, candidate: Candidate, n: int = 3) -> list[tuple[Rule, str]]:
        """The n rules that fail on the fewest conditions, each with its first failed condition. A rule whose text
        matches comes before a rule whose text does not. Ties keep the file order. A rule that matches is left out."""
        ranked = []
        for index, rule in enumerate(self.rules):
            failed = list(_failures(rule, candidate, self.profile))
            if failed:
                text_failed = any(c in ("text", "exact") for c, _ in failed)
                ranked.append((text_failed, len(failed), index, rule, _reason(rule, candidate, self.profile, *failed[0])))
        ranked.sort(key=lambda row: row[:3])
        return [(rule, reason) for *_, rule, reason in ranked[:n]]
