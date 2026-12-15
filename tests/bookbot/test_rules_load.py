"""bookbot.rules: a repo gives the keys of its rule file as a Format, and the loader reads the file. Invented rules only."""

import datetime as dt
from decimal import Decimal

import pytest
import yaml

from bookbot.rules import Candidate, Format, Profile, RuleError, load_yaml, parse_rules

DAY = dt.date(2026, 3, 2)
PROFILE = Profile(id="example", text={"payee": ("payee", "description")}, placeholders=("account",))
# An example format: a rule posts or is left out, and it can carry a note.
EXAMPLE = Format(name="example", match=("payee", "accounts", "amount", "since", "until"), required=("id", "payee", "action"),
                 extra=("note",), actions=("post", "exclude"))
# A format with no `action` key: each rule names a target account.
TARGETS = Format(name="targets", match=("payee",), required=("id", "payee", "to"), default_action="target")

TEXT = """
rules:
  - {id: reward, payee: "cash reward", accounts: [Card A], amount: {max: -0.01}, action: post, to: "Income:Other:{account}", note: Reward}
  - {id: phone, payee: "phone co", until: 2026-12-31, action: post, to: Expenses:Phone}
  - {id: private, payee: "gym", action: exclude}
fallback:
  - {id: f-food, payee: "cafe", to: Expenses:Food}
"""


def cand(payee, amount="25", account="Card A") -> Candidate:
    return Candidate(text={"payee": payee, "description": ""}, account=account, amount=Decimal(amount), date=DAY,
                     placeholders={"account": "A"})


def write(tmp_path, text):
    path = tmp_path / "rules.yaml"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_load_yaml_reads_a_section_in_file_order(tmp_path):
    path = write(tmp_path, TEXT)
    rules = load_yaml(path, EXAMPLE, PROFILE)
    assert [r.id for r in rules.rules] == ["reward", "phone", "private"]
    reward, phone, private = rules.rules
    assert reward.match.accounts == ("Card A",) and reward.match.max == Decimal("-0.01") and reward.match.min is None
    assert reward.action == "post" and reward.extra == {"note": "Reward"}
    assert phone.match.until == dt.date(2026, 12, 31) and phone.extra == {}
    assert private.action == "exclude" and private.to is None
    assert rules.source.endswith("rules.yaml (rules)") and rules.profile is PROFILE
    assert rules.first_match(cand("CASH REWARD", "-5")).id == "reward"  # The case is ignored: the flags of the profile.
    assert rules.first_match(cand("CASH REWARD", "5")) is None  # Money out: over the maximum.
    assert rules.target(reward, cand("CASH REWARD", "-5")) == "Income:Other:A"


def test_a_second_section_can_have_its_own_format(tmp_path):
    path = write(tmp_path, TEXT)
    fallback = load_yaml(path, TARGETS, PROFILE, "fallback")
    assert [(r.id, r.to, r.action) for r in fallback.rules] == [("f-food", "Expenses:Food", "target")]
    data = yaml.safe_load(TEXT)
    assert load_yaml("no-such-file.yaml", TARGETS, PROFILE, "fallback", data=data).rules == fallback.rules  # Not read.
    assert load_yaml(path, TARGETS, PROFILE, "missing").rules == ()


LOAD_ERRORS = [
    ("unknown field", {"id": "a", "payee": "x", "action": "post", "categories": ["X"]}, "rule 'a': unknown field 'categories'"),
    ("unknown amount field", {"id": "a", "payee": "x", "action": "post", "amount": {"mim": 1}}, "rule 'a': unknown field 'amount.mim'"),
    ("bad regex", {"id": "a", "payee": "(", "action": "post"}, "rule 'a': bad regex '('"),
    ("no id", {"payee": "x", "action": "post"}, "rule number 1: the field 'id' is missing"),
    ("no payee", {"id": "a", "action": "post"}, "rule 'a': the field 'payee' is missing"),
    ("bad action", {"id": "a", "payee": "x", "action": "book"}, "rule 'a': `action` must be one of post, exclude"),
    ("bad amount", {"id": "a", "payee": "x", "action": "post", "amount": {"min": "ten"}}, "rule 'a': `amount.min` is not a number"),
    ("bad date", {"id": "a", "payee": "x", "action": "post", "until": "soon"}, "rule 'a': `until` is not a date"),
    ("bad accounts", {"id": "a", "payee": "x", "action": "post", "accounts": "Card A"}, "rule 'a': `accounts` must be a list"),
    ("placeholder", {"id": "a", "payee": "x", "action": "post", "to": "Income:{other}"}, "rule 'a': unknown placeholder {other}"),
    ("until before since", {"id": "a", "payee": "x", "action": "post", "since": "2026-02-01", "until": "2026-01-31"},
     "rule 'a': `until` 2026-01-31 is before `since` 2026-02-01"),
    ("not a mapping", "text", "rule number 1: a rule must be a mapping"),
]


@pytest.mark.parametrize("name,raw,message", LOAD_ERRORS, ids=[e[0] for e in LOAD_ERRORS])
def test_a_load_error_names_the_file_and_the_rule(tmp_path, name, raw, message):
    path = write(tmp_path, yaml.safe_dump({"rules": [raw]}))
    with pytest.raises(RuleError) as e:
        load_yaml(path, EXAMPLE, PROFILE)
    assert str(path) in str(e.value) and message in str(e.value)


def test_a_duplicate_id_and_a_rule_list_that_is_no_list_are_errors():
    two = [{"id": "a", "payee": "x", "to": "X"}, {"id": "a", "payee": "y", "to": "Y"}]
    with pytest.raises(RuleError, match=r"invented\.yaml: rule 'a': duplicate id"):
        parse_rules(two, TARGETS, PROFILE, source="invented.yaml")
    with pytest.raises(RuleError, match="the rules must be a list"):
        parse_rules({"id": "a"}, TARGETS, PROFILE)
    assert parse_rules(None, TARGETS, PROFILE).rules == ()
