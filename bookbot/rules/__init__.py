"""bookbot.rules: one deterministic rule engine for the payee rules of every book.

  from bookbot.rules import Candidate, Format, Profile, RuleSet, load_yaml

  fmt = Format(name="payees", match=("payee", "amount"), required=("id", "payee", "to"), default_action="target")
  rules = load_yaml(path, fmt, profile)          # A RuleSet, in file order.
  rule = rules.first_match(candidate)            # First match wins. None: no rule.
  rules.why_not(rules.get("travel"), candidate)  # The first failed condition as text.
"""

from bookbot.rules.engine import (
    CONDITIONS,
    Candidate,
    ExactText,
    Match,
    Profile,
    Rule,
    RuleError,
    RuleSet,
    TextMatch,
    all_failures,
    exact_key,
    first_match,
    matches,
    rule_amount,
    target,
    text_of,
    why_not,
)
from bookbot.rules.load import (
    Format,
    load_yaml,
    parse_rules,
)

__all__ = [
    "CONDITIONS", "Candidate", "ExactText", "Format", "Match", "Profile", "Rule", "RuleError", "RuleSet", "TextMatch",
    "all_failures", "exact_key", "first_match", "load_yaml", "matches", "parse_rules", "rule_amount", "target",
    "text_of", "why_not",
]
