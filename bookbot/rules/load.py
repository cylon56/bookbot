"""Read a rule file into a RuleSet. A repo says which keys its rule file has (a Format).

`payee` is a regex, searched. `payee_exact` (when the Format lists it) is a whole payee text, no regex: it matches a
line whose payee is that text, case and spaces between words aside. A rule has one of the two, not both.

A Format says which keys a rule of a file can have. An unknown key, a bad regex, a duplicate id and an `until`
before a `since` are errors. Each message names the file and the rule id.
"""

import datetime as dt
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from bookbot.rules.engine import ExactText, Match, Profile, Rule, RuleError, RuleSet, TextMatch

AMOUNT_KEYS = ("min", "max")
MATCH_KEYS = ("payee", "payee_exact", "accounts", "categories", "amount", "multiple_of", "since", "until")
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class Format(BaseModel):
    """The keys of one rule in a rule file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    match: tuple[str, ...]  # The match keys that the format has (a subset of MATCH_KEYS).
    # The keys that each rule needs. A format whose match has `payee_exact` takes it in place of a required `payee`.
    required: tuple[str, ...] = ("id", "payee")
    extra: tuple[str, ...] = ()  # Keys that go into Rule.extra as they are.
    actions: tuple[str, ...] = ()  # The values of `action`. Empty: the format has no `action` key.
    default_action: str | None = None  # The action of each rule, for a format with no `action` key.
    text_name: str = "payee"  # The Profile.text name that the `payee` pattern searches.

    @property
    def keys(self) -> set[str]:
        return {"id", "to", *self.match, *self.extra, *(("action",) if self.actions else ())}


def _decimal(value: Any, key: str) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"`{key}` is not a number: {value!r}") from None


def _date(value: Any, key: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"`{key}` is not a date (YYYY-MM-DD): {value!r}") from None


def _names(value: Any, key: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"`{key}` must be a list of names")
    return tuple(value)


def _rule(raw: Any, fmt: Format, profile: Profile) -> Rule:
    if not isinstance(raw, dict):
        raise ValueError("a rule must be a mapping")
    unknown = sorted(set(map(str, raw)) - fmt.keys)
    if unknown:
        raise ValueError(f"unknown field {unknown[0]!r} (fields: {', '.join(sorted(fmt.keys))})")
    exact = "payee_exact" in fmt.match and "payee_exact" in raw
    if exact and "payee" in raw:
        raise ValueError("give `payee` (a regex) or `payee_exact` (a whole payee text), not both")
    missing = [k for k in fmt.required if k not in raw and not (k == "payee" and exact)]
    if missing:
        raise ValueError(f"the field {missing[0]!r} is missing")
    amount = raw.get("amount") or {}
    if not isinstance(amount, dict):
        raise ValueError("`amount` must have `min` or `max`")
    unknown = sorted(set(map(str, amount)) - set(AMOUNT_KEYS))
    if unknown:
        raise ValueError(f"unknown field 'amount.{unknown[0]}' (fields: min, max)")
    action = raw.get("action", fmt.default_action)
    if fmt.actions and action not in fmt.actions:
        raise ValueError(f"`action` must be one of {', '.join(fmt.actions)}, not {action!r}")
    to = raw.get("to")
    if to is not None and not isinstance(to, str):
        raise ValueError(f"`to` must be an account name, not {to!r}")
    for name in PLACEHOLDER.findall(to or ""):
        if name not in profile.placeholders:
            raise ValueError(f"unknown placeholder {{{name}}} in `to` (placeholders: "
                             f"{', '.join(profile.placeholders) or 'none'})")
    if "payee" in raw and not isinstance(raw["payee"], str):
        raise ValueError(f"`payee` must be a regex text, not {raw['payee']!r}")
    if exact and not (isinstance(raw["payee_exact"], str) and raw["payee_exact"].strip()):
        raise ValueError(f"`payee_exact` must be a payee text, not {raw['payee_exact']!r}")
    match = Match(
        text=(TextMatch(field=fmt.text_name, pattern=raw["payee"], flags=profile.flags),) if "payee" in raw else (),
        exact=(ExactText(field="payee", value=raw["payee_exact"]),) if exact else (),
        accounts=_names(raw.get("accounts"), "accounts"),
        categories=_names(raw.get("categories"), "categories"),
        min=_decimal(amount["min"], "amount.min") if "min" in amount else None,
        max=_decimal(amount["max"], "amount.max") if "max" in amount else None,
        multiple_of=_decimal(raw["multiple_of"], "multiple_of") if "multiple_of" in raw else None,
        since=_date(raw["since"], "since") if "since" in raw else None,
        until=_date(raw["until"], "until") if "until" in raw else None,
    )
    return Rule(id=str(raw["id"]), match=match, to=to, action=action,
                extra={k: raw[k] for k in fmt.extra if k in raw})


def _message(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(e["msg"].removeprefix("Value error, ") for e in error.errors())
    return str(error)


def parse_rules(items: Any, fmt: Format, profile: Profile, source: str = "rules") -> RuleSet:
    """Make a RuleSet from the rule list of a file (YAML data). `source` names the file in each error message."""
    if items is None:
        items = []
    if not isinstance(items, list):
        raise RuleError(f"{source}: the rules must be a list")
    rules, seen = [], set()
    for number, raw in enumerate(items, 1):
        name = f"rule {raw['id']!r}" if isinstance(raw, dict) and raw.get("id") else f"rule number {number}"
        try:
            rule = _rule(raw, fmt, profile)
        except (ValueError, ValidationError) as e:
            raise RuleError(f"{source}: {name}: {_message(e)}") from None
        if rule.id in seen:
            raise RuleError(f"{source}: {name}: duplicate id")
        seen.add(rule.id)
        rules.append(rule)
    return RuleSet(profile=profile, rules=tuple(rules), source=source)


def load_yaml(path: Path | str, fmt: Format, profile: Profile, section: str = "rules", data: dict | None = None) -> RuleSet:
    """Read one section of a YAML rule file. `data`: the parsed file, if the caller has it (the file is not read)."""
    path = Path(path)
    if data is None:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return parse_rules(data.get(section), fmt, profile, source=f"{path} ({section})")
