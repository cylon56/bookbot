"""The state of the alerts of a pipeline: which are new, which stay, and which are gone. Pure functions.

A run prints the same alert each day until a person repairs its cause, so a new alert is hard to see. Each alert
gets a key that stays the same while its numbers move (alert_key). The alerts of the runs in time order then give,
for each key, the first and the last run that had it, the number of runs, and its state after the newest run
(alert_state).

The run log stores the alerts of a run in two forms (run_alerts): its own metadata value `alerts` (the texts joined
with SEPARATOR), and inside the `summary` text ("ALERTS: a; b. ..."), which is the only form in an older log.
"""

import datetime as dt
import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass

MARK = "#"  # What a number or a date becomes in a key.
SEPARATOR = "␞"  # Between two alerts in the `alerts` metadata value. An alert text can hold "; " and ". ".

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?")
# An amount: a currency sign, or a decimal point, or groups of three digits ("1,234"). "12.5%" too.
_AMOUNT = re.compile(r"(?<![\w.])-?(?:[$€£]\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*\.\d+|\d{1,3}(?:,\d{3})+)%?(?![\w])")
# A count: a whole number before a unit or "of" ("3 of 9 wallets", "33 days", "5%"), or after "of".
_UNITS = (r"days?|hours?|minutes?|seconds?|weeks?|months?|years?|wallets?|accounts?|lines?|runs?|times?|items?|"
          r"messages?|steps?|files?|entries|entry|tests?|rows?|of")
_COUNT = re.compile(rf"(?<![\w.-])\d+(?:%|(?=\s(?:{_UNITS})\b))|(?<=\bof\s)\d+\b")


def shorten(text: str, limit: int) -> str:
    """The text, at most `limit` characters. A longer one is cut at the end of a word and ends with "…". One word
    longer than the limit is cut inside it. For display only: the key of an alert is made from its whole text."""
    if len(text) <= limit:
        return text
    head = text[:limit - 1]
    if not head[-1:].isspace() and not text[limit - 1].isspace():  # The cut is inside a word: go to its start.
        start = head.rfind(" ")
        head = head[:start] if start > 0 else head
    return head.rstrip(" ,;:") + "…"


def alert_key(text: str, patterns: Iterable[str | re.Pattern] = ()) -> str:
    """A key for an alert that stays the same while its numbers move.

    Dates, amounts and counts become MARK: "BALANCE OLD: Bank One (balance date 2026-10-30)" has one key while the
    date moves, and "3 of 9 wallets" has the key of "2 of 9 wallets". A number that is part of a name stays
    ("Card 1111", "Card-1111", "invoice 2001"): two accounts must not share a key, because a merged key hides a new
    alert. patterns: more regular expressions of the caller, replaced first (for example a commit hash)."""
    key = " ".join(str(text).split())
    for pattern in patterns:
        key = re.sub(pattern, MARK, key)
    for rule in (_DATE, _AMOUNT, _COUNT):
        key = rule.sub(MARK, key)
    return key


@dataclass(frozen=True)
class AlertState:
    key: str
    text: str  # The newest text with this key.
    first_seen: str  # The label of the first run that had it.
    last_seen: str  # The label of the last run that had it.
    count: int  # The number of runs that had it.
    state: str  # new, still, cleared or gone.

    def as_dict(self) -> dict:
        return asdict(self)


_ORDER = {"new": 0, "cleared": 1, "still": 2, "gone": 3}


def alert_state(runs: Sequence[Iterable[str]], labels: Sequence[str] | None = None,
                patterns: Iterable[str | re.Pattern] = ()) -> list[AlertState]:
    """The state of each alert key after the newest run.

    runs: the alert texts of each run, the oldest run first. labels: a name for each run (its id or its date);
    without it, the position of the run as text. The states:
      new      the newest run is the first run that has it.
      still    the newest run has it, and an older run had it.
      cleared  the run before the newest had it, and the newest does not.
      gone     an older run had it, and the last two runs do not.
    The result is sorted: new, cleared, still, gone, then by key."""
    runs = [list(r) for r in runs]
    names = [str(x) for x in labels] if labels is not None else [str(i) for i in range(len(runs))]
    if len(names) != len(runs):
        raise ValueError("labels: one for each run")
    patterns = list(patterns)
    seen: dict[str, dict] = {}
    keyed = []
    for name, alerts in zip(names, runs, strict=True):
        keys = set()
        for text in alerts:
            key = alert_key(text, patterns)
            row = seen.setdefault(key, {"first": name, "count": 0})
            row["text"], row["last"] = str(text), name
            row["count"] += key not in keys
            keys.add(key)
        keyed.append(keys)
    newest = keyed[-1] if keyed else set()
    before = keyed[-2] if len(keyed) > 1 else set()
    out = []
    for key, row in seen.items():
        state = (("new" if row["count"] == 1 else "still") if key in newest
                 else "cleared" if key in before else "gone")
        out.append(AlertState(key, row["text"], row["first"], row["last"], row["count"], state))
    return sorted(out, key=lambda a: (_ORDER[a.state], a.key))


def join_alerts(alerts: Iterable[str]) -> str:
    """The alerts as one metadata value that splits safely (split_alerts)."""
    return SEPARATOR.join(" ".join(str(a).replace(SEPARATOR, " ").split()) for a in alerts)


def split_alerts(value: str) -> list[str]:
    return [a for a in str(value).split(SEPARATOR) if a.strip()]


_COUNTS_PART = re.compile(r"[a-z0-9][a-z0-9_-]*: ")  # The counts of one step: "bank: new 2, review 0".
_COUNTS_START = re.compile(r"\. (?=[a-z0-9][a-z0-9_-]*: )")


def alerts_from_summary(summary: str) -> list[str]:
    """The alerts in the `summary` text of a run: "... ALERTS: a; b. bank: new 2, review 0; mail: new 1".

    Best effort, for a run from before the `alerts` value. The summary joins the alerts with "; " and
    ends them with ". ", and an alert can hold both. So an alert with "; " inside comes back as two texts, and the
    counts of the steps at the end are cut off only when they have their usual form ("step: name number, ...")."""
    text = str(summary)
    if "ALERTS: " not in text:
        return []
    text = "; ".join(part for part in text.split("ALERTS: ")[1:])  # A summary can have the word two times.
    for cut in _COUNTS_START.finditer(text):  # The first ". " after which each part is the counts of a step.
        if all(_COUNTS_PART.match(part) for part in text[cut.end():].split("; ")):
            text = text[:cut.start()]
            break
    return [a.strip().rstrip(".").strip() for a in text.split("; ") if a.strip().rstrip(".").strip()]


def run_alerts(meta: dict) -> list[str] | None:
    """The alerts of one logged run (the metadata of its ingest-run entry). None: the run cannot be compared with
    the other runs, because it did not run the steps (status "not run: ...") or ran a part of them (`partial`)."""
    if meta.get("partial") or str(meta.get("status", "")).startswith("not run"):
        return None
    if "alerts" in meta:
        return split_alerts(meta["alerts"])
    return alerts_from_summary(str(meta.get("summary", "")))


def _started(entry) -> tuple:
    """A sort key for a run entry: its start time (the old logs have more than one time zone), then its id."""
    text = str(entry.meta.get("started", ""))
    try:
        when = dt.datetime.fromisoformat(text)
        when = when if when.tzinfo else when.replace(tzinfo=dt.UTC)
    except ValueError:
        when = dt.datetime.combine(entry.date, dt.time(), tzinfo=dt.UTC)
    return when, str(entry.meta.get("run", ""))


def sorted_runs(entries: Iterable) -> list:
    """The ingest-run entries of a log, the oldest first."""
    return sorted((e for e in entries if e.meta.get("kind") == "ingest-run"), key=_started)


def log_alert_state(entries: Iterable, patterns: Iterable[str | re.Pattern] = ()) -> list[AlertState]:
    """alert_state for a run log (the entries of bookbot.pipeline.status.log_entries). A run that cannot be compared
    (run_alerts gives None) is left out. The labels are the run ids."""
    labels, runs = [], []
    for e in sorted_runs(entries):
        alerts = run_alerts(e.meta)
        if alerts is not None:
            labels.append(str(e.meta.get("run", e.date)))
            runs.append(alerts)
    return alert_state(runs, labels, patterns)
