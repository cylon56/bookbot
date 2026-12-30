"""Custom dashboard pages: a closed, data-only spec in `custom-dashboards.yaml`, next to the `dashboards.tsx` of a book.

  bookbot dashboards.list                                      the starter pages and the custom pages of the book
  bookbot dashboards.save --json '{"page": {"id": "travel", "name": "Travel", "panels": [...]}}'   (a dry run)
  bookbot dashboards.remove --id travel                        (a dry run)

A custom page is data, never code: a page has an id, a name and 1 to 12 panels; a panel has one of five kinds
(kpi_total, monthly_trend, category_breakdown, yoy_comparison, top_expenses), a title, 1 to 20 account names or
roots, and a few closed choices (window, months, chart, payee, tag, limit, width). Every model forbids unknown keys.
No text of a spec ever becomes code or a query: the accounts are checked names, and the payee and the tag filter
the rows after the query, in Python (here) and in the browser (src/pages/custom.tsx of the starter dashboards).

The numbers of a panel are computed here in pure Python from the loaded entries (evaluate_page): the dry run of
dashboards.save shows them, with no Node and no Fava. The page of the starter dashboards computes the same numbers
in the browser from the same spec, which bookbot writes into `dashboards.tsx` as one JSON string literal between
the two marker lines (START, END). Only that one line changes; the rest of the file (and any hand edit) stays.

The rules of the numbers (docs/dashboards.md):
- A posting counts when its account is one of the accounts of the panel, or below one ("Expenses:Travel" takes
  "Expenses:Travel:Hotels"). Its amount is converted to the operating currency at the price of its date (as BQL
  `convert(position, ccy, date)`); a posting that has no such price is left out.
- Natural sign: Income, Liabilities and Equity count with the sign changed, so money earned, an amount charged to a
  card and an expense are each positive.
- "This month" is the month of the newest transaction of the book. this_month, last_month, ytd (January to this
  month), last_12_months (this month and the 11 before), all_time.
- payee: the transaction counts when its payee (or, with no payee, its narration) holds the text, in any case. tag:
  the transaction has that tag.
- The category of a posting is the next part of its account below the account of the panel that takes it
  ("Expenses:Food:Groceries" under "Expenses:Food" is "Groceries"; under "Expenses" it is "Food").

The starter pages themselves (the end of this module). bundle_state says whether a dashboards.tsx is a bundle of
bookbot that nobody edited. upgrade_pages replaces an older one that nobody edited, in a commit of its own, at the
start of `bookbot fava --household`. pages.reset gives the standard pages back in place of a file that the owner
edited, and pages.undo takes such a commit back. They keep the custom pages. Both are in PAGE_OPS, not in the registry
of the operations: only the household server has them (bookbot.fava.household_actions).
"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import re
import subprocess
from collections.abc import Callable
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from beancount.core import convert, data, position, prices
from beancount.core.amount import Amount
from beancount.core.position import Cost
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from bookbot.config import load_books, names_of
from bookbot.dashboards.build import END, SLOT, START, VARIABLE, body_hash, read_stamp
from bookbot.edit import core
from bookbot.edit.core import BOOK_HELP, COMMIT_HELP, DRY_HELP, ROOT_HELP, Ledger, Plan, WriteOut
from bookbot.generated import ignored_folder, replace_bytes
from bookbot.ops import Op, OpError, op
from bookbot.pipeline import gitfiles
from bookbot.security import redact
from bookbot.write.guard import WriteRejected, guarded_write
from bookbot.write.lock import LedgerBusy, ledger_lock

PAGE_OPS: dict[str, Op] = {}  # The operations of the pages that only the household server has.
FILE_NAME = "custom-dashboards.yaml"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
TAG = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ROOTS = ("Assets", "Liabilities", "Equity", "Income", "Expenses")
CREDIT_ROOTS = ("Income", "Liabilities", "Equity")  # Counted with the sign changed (natural sign).
DEBIT_ROOTS = ("Assets", "Expenses")
FENCE = ("<<<", ">>>")  # They mark the preview in the MCP question: no text of a spec may hold them.
# The fields that only some kinds use: a set value on another kind is ignored (dashboards.save warns).
USED_BY = {"window": ("kpi_total", "category_breakdown", "top_expenses"), "months": ("monthly_trend",),
           "chart": ("monthly_trend",), "limit": ("top_expenses",)}
KINDS = ("kpi_total", "monthly_trend", "category_breakdown", "yoy_comparison", "top_expenses")
WINDOWS = ("this_month", "last_month", "ytd", "last_12_months", "all_time")
MAX_PAGES = 20
MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# The pages of the starter dashboards, in the order of the tabs: (id, name, what it shows).
TABS = (
    ("overview", "Overview", "what came in, what went out, what is left and what waits, this month"),
    ("money-flow", "Money flow", "where the money of a month or a year came from, and where it went"),
    ("transactions", "Transactions", "every transaction, with a search and filters"),
    ("to-sort", "To sort", "the lines that wait for a decision, by store, to sort many in one save"),
    ("accounts", "Accounts", "your bank accounts, your cash, your cards and loans, and your net worth"),
    ("more-charts", "More charts", "net worth, spending by category, and income and expenses by month"),
    ("connections", "Data & Connections", "your banks and files: check them, connect one, add a file"),
    ("settings", "Settings", "names and groups, recent changes, is everything OK, updates"),
)
# Three pages of bookbot 0.6 are parts of More charts now. Their addresses still work: a bookmark, a link in the main
# file and `view.home` lead to those charts (kit/link.tsx MOVED).
MOVED = (
    ("net-worth", "Net worth", "a part of More charts: assets, liabilities and net worth by month, and each account"),
    ("spending", "Spending", "a part of More charts: spending by category and month, and the largest expenses"),
    ("income-and-expenses", "Income and expenses", "a part of More charts: income, expenses and the savings rate"),
)
# Two pages of bookbot 0.6 have another name now: old address -> the page (src/pages/index.tsx RENAMED). A bookmark, a
# link in the main file and `view.home` lead to the page as it is called now.
RENAMED = {"review": "to-sort", "cash-and-cards": "accounts"}
STARTER = (*TABS, *MOVED)  # Each page and part that has a link of its own in the sidebar of a new book.
# The starter pages that bookbot 0.6 did not have. A custom page of that time can have one of these ids or names. It
# still loads, with " (custom)" after its name (free_name), and only a new page like that is refused (_save_plan).
NEW_STARTER = frozenset({"money-flow", "transactions", "to-sort", "accounts", "more-charts", "connections",
                         "settings"})
# A new custom page may not take the id or the name of an address that leads to a page of bookbot.
RESERVED_IDS = frozenset({p[0] for p in STARTER} | set(RENAMED) | {"data", "custom", "index", "kit"})


def fava_slug(name: str) -> str:
    """The name of a dashboard as fava-dashboards puts it in a link (kit/link.tsx dashboardUrl): each character that
    is not an ASCII letter or digit becomes "-" (per UTF-16 code unit, as in JavaScript), each run of two or more "-"
    becomes "_", then lower case."""
    out = "".join(c if c.isascii() and c.isalnum() else "-" * (2 if ord(c) > 0xFFFF else 1) for c in name)
    return re.sub(r"-{2,}", "_", out).lower()


RESERVED_SLUGS = frozenset({fava_slug(p[1]) for p in STARTER} | set(RENAMED))


def free_name(name: str, taken: set[str]) -> str:
    """The name of a custom page of a file, with " (custom)" after it when its link is taken (kit: customPages)."""
    out, n = name, 1
    while fava_slug(out) in taken:
        out, n = f"{name} (custom{f' {n}' if n > 1 else ''})", n + 1
    return out


KIND_WORDS = {"kpi_total": "a total", "monthly_trend": "a monthly trend", "category_breakdown": "a breakdown by "
              "category", "yoy_comparison": "this year against last year", "top_expenses": "the largest items"}
HEADER = ("# Custom dashboard pages of this book (bookbot dashboards.save and dashboards.remove write this file).\n"
          "# Data only: no code, no query. See docs/dashboards.md of bookbot. bookbot rewrites this file in a fixed\n"
          "# form, so a comment here does not stay.\n")


def _text(value, what: str, limit: int, required: bool) -> str:
    """clean_text of bookbot.edit.core as a check of a model: a ValueError, not an OpError."""
    if value is not None and not isinstance(value, str):
        raise ValueError(f"the {what} must be text")
    try:
        text = core.clean_text(value, what, required=required, limit=limit)
    except OpError as e:
        raise ValueError(str(e)) from None
    if any(f in text for f in FENCE):
        raise ValueError(f"the {what} may not hold <<< or >>> (they mark the preview in the confirmation question)")
    return text


class ShortForm(yaml.YAMLError):
    """A YAML text has an anchor (&) or an alias (*)."""


class _PlainLoader(yaml.SafeLoader):
    """The safe loader of YAML that also refuses anchors and aliases. An alias stands for the whole value of its
    anchor, so a few lines of aliases of aliases are billions of values for whoever goes through them."""

    def compose_node(self, parent, index):
        event = self.peek_event()
        if getattr(event, "anchor", None) is not None:  # Of an anchor, and of an alias too.
            raise ShortForm("it uses the short forms & and * of YAML (anchors and aliases), which bookbot does not "
                            "read here")
        return super().compose_node(parent, index)


def plain_yaml(text: str) -> Any:
    """The data of a YAML text with no anchor and no alias. yaml.YAMLError, ValueError or RecursionError for a text
    that is not usable; ShortForm for an anchor or an alias."""
    return yaml.load(text, Loader=_PlainLoader)  # noqa: S506  A SafeLoader.


def _said(value: Any) -> str:
    """A wrong value of a spec in an error: the start of a text or a number, and only the type of anything else. The
    text of a list can be endless."""
    plain = value is None or isinstance(value, (str, int, float))
    return repr(str(value)[:60]) if plain else f"a {type(value).__name__}"


def q(text: str) -> str:
    """A text of a spec in a preview line: in JSON quotes, so it reads as data."""
    return json.dumps(text, ensure_ascii=False)


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def account_ok(name: str) -> bool:
    """A root (Assets, Liabilities, Income, Expenses, Equity) or a full account name: nothing else."""
    return isinstance(name, str) and (name in ROOTS or bool(core.ACCOUNT.fullmatch(name)))


# The spec


class CustomPanel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["kpi_total", "monthly_trend", "category_breakdown", "yoy_comparison", "top_expenses"]
    title: str
    accounts: list[str] = Field(min_length=1, max_length=20)
    window: Literal["this_month", "last_month", "ytd", "last_12_months", "all_time"] = "ytd"
    months: Literal[6, 12, 24] = 12
    chart: Literal["bar", "line"] = "bar"
    payee: str = ""
    tag: str = ""
    limit: int = Field(15, ge=1, le=50)
    width: Literal["full", "half", "third"] = "half"

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, v):
        return _text(v, "panel title", 80, True)

    @field_validator("payee", mode="before")
    @classmethod
    def _payee(cls, v):
        return _text(v, "payee filter", 80, False)

    @field_validator("tag", mode="before")
    @classmethod
    def _tag(cls, v):
        v = "" if v is None else v
        if not isinstance(v, str) or (v and not TAG.fullmatch(v)):
            raise ValueError(f"a tag is 1 to 40 letters, digits, '_' or '-', with no '#': not {_said(v)}")
        return v

    @field_validator("limit", mode="before")
    @classmethod
    def _limit(cls, v):
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("limit is a whole number from 1 to 50")
        return v

    @field_validator("accounts")
    @classmethod
    def _accounts(cls, v: list[str]) -> list[str]:
        for name in v:
            if not account_ok(name):
                raise ValueError(f"{name[:80]!r} is not an account: give a root (Assets, Liabilities, Income, "
                                 "Expenses, Equity) or a full account name such as Expenses:Travel")
        if len(set(v)) != len(v):
            raise ValueError("an account is in the list twice")
        roots = {a.split(":", 1)[0] for a in v}
        if roots & set(CREDIT_ROOTS) and roots & set(DEBIT_ROOTS):
            raise ValueError("a panel cannot mix Income, Liabilities or Equity with Assets or Expenses: they count "
                             "with opposite signs (money earned and money spent are both positive here), so their "
                             "amounts would add together instead of netting. Make two panels, or use the page "
                             "Overview or More charts")
        return v

    def ignored(self) -> list[str]:
        """The fields that the caller set and that this kind does not use (with a value that is not the default)."""
        fields = type(self).model_fields
        return [k for k, kinds in USED_BY.items() if self.kind not in kinds and k in self.model_fields_set
                and getattr(self, k) != fields[k].default]


TAKEN_ID = "{id!r} is the id of a starter page or a part of the starter dashboards: choose another"
TAKEN_NAME = "{name!r} reads as the name of a starter page in a Fava link ({slug}): choose another"


class CustomPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    panels: list[CustomPanel] = Field(min_length=1, max_length=12)

    @field_validator("id", mode="before")
    @classmethod
    def _id(cls, v):
        if not isinstance(v, str) or not SLUG.fullmatch(v):
            raise ValueError(f"a page id is 1 to 41 lowercase letters, digits and '-', starting with a letter or a "
                             f"digit (for example travel-and-subscriptions): not {_said(v)}")
        if v in RESERVED_IDS - NEW_STARTER:
            raise ValueError(TAKEN_ID.format(id=v))
        return v

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        name = _text(v, "page name", 60, True)
        slug = fava_slug(name)
        if not re.search(r"[a-z0-9]", slug):
            raise ValueError(f"{name!r} has no ASCII letter or digit: Fava builds the link of a dashboard from the "
                             "ASCII letters and digits of its name. Add some (for example \"Travel 2026\")")
        if slug in RESERVED_SLUGS - NEW_STARTER:
            raise ValueError(TAKEN_NAME.format(name=name, slug=slug))
        return name


class CustomDashboards(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pages: list[CustomPage] = Field(default_factory=list, max_length=MAX_PAGES)

    @model_validator(mode="after")
    def _unique(self):
        ids = [p.id for p in self.pages]
        names = [fava_slug(p.name) for p in self.pages]
        if len(set(ids)) != len(ids):
            raise ValueError("two pages have the same id")
        if len(set(names)) != len(names):
            raise ValueError("two pages have the same name in a Fava link (only ASCII letters and digits count)")
        return self


def with_free_names(spec: CustomDashboards) -> CustomDashboards:
    """The pages of a file as Fava shows them: each with a name that no starter page has (free_name)."""
    taken = set(RESERVED_SLUGS) | {fava_slug(p.name) for p in spec.pages} - NEW_STARTER
    if not any(fava_slug(p.name) in RESERVED_SLUGS for p in spec.pages):
        return spec
    return CustomDashboards(pages=[p if fava_slug(p.name) not in RESERVED_SLUGS else
                                   p.model_copy(update={"name": free_name(p.name, taken)}) for p in spec.pages])


def errors_of(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, err['loc'])) or 'spec'}: {err['msg']}".replace("Value error, ", "")
                     for err in e.errors()[:5])


def parse_spec(text: str, where: str) -> CustomDashboards:
    """The spec of a custom-dashboards.yaml text. OpError that names the file and the problems."""
    try:
        raw = plain_yaml(text) if text.strip() else {}
    except ShortForm as e:
        raise OpError(f"{where} cannot be read: {e}") from None
    except (yaml.YAMLError, ValueError, RecursionError) as e:
        raise OpError(f"{where} is not valid YAML: {' '.join(str(e).split())[:200]}") from None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise OpError(f"{where} must be a mapping with a `pages` list")
    try:
        return with_free_names(CustomDashboards.model_validate(raw))
    except ValidationError as e:
        raise OpError(f"{where} is not a valid custom dashboards file: {errors_of(e)}") from None


def render_spec(spec: CustomDashboards) -> str:
    """The text of custom-dashboards.yaml for a spec: always the same text for the same spec."""
    doc = {"pages": [p.model_dump(mode="json", exclude_defaults=True) for p in spec.pages]}
    body = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=100, default_flow_style=False)
    return HEADER + body


# The slot in dashboards.tsx


class NoSlot(Exception):
    """dashboards.tsx has no slot for the custom pages (it predates them), or the slot is not as bookbot writes it."""


def js_literal(text: str) -> str:
    """A JavaScript string literal of the text that no content can break out of: JSON string escapes, every
    character that is not ASCII as \\uXXXX (U+2028 and U+2029 too), and <, > and & as \\u003c, \\u003e, \\u0026 (no
    </script>, no <!--). Each of them stays the same text for JSON.parse."""
    out = json.dumps(text, ensure_ascii=True)
    return out.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def payload(spec: CustomDashboards) -> str:
    """The JSON of the pages, as the browser reads it: compact, keys sorted."""
    return json.dumps(spec.model_dump(mode="json")["pages"], ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"))


def _slot(lines: list[str]) -> int:
    """The index of the slot line (the one line between the markers). NoSlot when it is not there exactly once."""
    starts = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == START]
    ends = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == END]
    if not starts and not ends:
        raise NoSlot("it has no custom-page slot (the marker lines). It is older than the custom pages")
    if len(starts) != 1 or len(ends) != 1 or ends[0] != starts[0] + 2:
        raise NoSlot("its custom-page marker lines are not one START line, one line, one END line")
    if not SLOT.fullmatch(lines[starts[0] + 1].rstrip("\r\n")):
        raise NoSlot(f"the line between its custom-page markers is not `const {VARIABLE} = \"...\";`")
    return starts[0] + 1


def embedded(text: str) -> str:
    """The JSON text in the slot of a dashboards.tsx text. NoSlot when there is none."""
    lines = text.splitlines(keepends=True)
    m = SLOT.fullmatch(lines[_slot(lines)].rstrip("\r\n"))
    assert m is not None  # _slot raised NoSlot otherwise.
    try:
        value = json.loads(m.group(2))
    except ValueError:
        raise NoSlot("the string in its custom-page slot is not one bookbot wrote") from None
    if not isinstance(value, str):
        raise NoSlot("the string in its custom-page slot is not one bookbot wrote")
    return value


def splice(text: str, json_text: str) -> str:
    """The dashboards.tsx text with the slot line holding json_text. Only that line changes (its line end stays)."""
    lines = text.splitlines(keepends=True)
    i = _slot(lines)
    line = lines[i]
    eol = line[len(line.rstrip("\r\n")):]
    m = SLOT.fullmatch(line.rstrip("\r\n"))
    assert m is not None  # _slot raised NoSlot otherwise.
    keyword = m.group(1)
    lines[i] = f"{keyword} {VARIABLE} = {js_literal(json_text)};{eol}"
    return "".join(lines)


# Where the files are


def dashboards_file(ledger: Ledger) -> tuple[Path, bool]:
    """(the dashboards.tsx of the book, True when the main file turns fava-dashboards on). The path is the `config`
    of the fava-extension entry, from the folder of the main file (as fava-dashboards reads it), else
    dashboards.tsx next to the main file. OpError for a path outside the repo or not a .tsx file."""
    folder = ledger.book.main_path.parent
    found, on = folder / "dashboards.tsx", False
    for e in ledger.entries:
        if not (isinstance(e, data.Custom) and e.type == "fava-extension" and e.values):
            continue
        if str(e.values[0].value) != "fava_dashboards":
            continue
        on = True
        if len(e.values) > 1:
            try:
                config = ast.literal_eval(str(e.values[1].value))
            except (ValueError, SyntaxError):
                config = None
            if isinstance(config, dict) and isinstance(config.get("config"), str):
                found = folder / config["config"]
    path = found.resolve()
    if not path.is_relative_to(ledger.root) or path.suffix != ".tsx":
        raise OpError(f"the dashboards file of the book {ledger.book.id} ({found}) is not a .tsx file inside the repo")
    return found, on


def spec_file(ledger: Ledger) -> Path:
    return dashboards_file(ledger)[0].parent / FILE_NAME


def load_spec(path: Path, root: Path) -> CustomDashboards:
    """The spec in the file, or no pages when there is no file. A file whose real place is outside the repo (a link)
    is refused, and never read."""
    if not path.exists() and not path.is_symlink():
        return CustomDashboards()
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise OpError(f"{core.rel_path(root, path)} is a link to a file outside the repo: refused (it is not read)")
    if not path.exists():
        return CustomDashboards()
    try:
        text = core.read_exact(path)
    except UnicodeDecodeError:
        raise OpError(f"{core.rel_path(root, path)} is not a UTF-8 text file") from None
    return parse_spec(text, core.rel_path(root, path))


# The numbers (pure Python)


@dataclass(frozen=True)
class Row:
    """One posting, ready to count: its value in the operating currency with the natural sign. An unpriced posting
    (no price in the operating currency) has the value 0 and its own currency."""

    date: dt.date
    month: tuple[int, int]
    payee: str
    narration: str
    tags: frozenset
    account: str
    value: Decimal
    currency: str


@dataclass
class Facts:
    currency: str
    this_month: tuple[int, int] | None
    rows: list[Row]
    unpriced: list[Row] = field(default_factory=list)  # Left out of the numbers: no price in the currency.


def _sign(account: str) -> Decimal:
    return Decimal(-1) if account.split(":", 1)[0] in CREDIT_ROOTS else Decimal(1)


def facts_of(entries: list, currency: str) -> Facts:
    """The postings of the transactions, each converted to the currency at the price of its date (as BQL
    `convert(position, currency, date)`), and the month of the newest transaction. A posting with no price is left
    out of the numbers and kept in `unpriced`, so a panel can say so."""
    price_map = prices.build_price_map(entries)
    rows: list[Row] = []
    unpriced: list[Row] = []
    newest: dt.date | None = None
    for e in entries:
        if not isinstance(e, data.Transaction):
            continue
        newest = e.date if newest is None or e.date > newest else newest
        for p in e.postings:
            if not isinstance(getattr(p.units, "number", None), Decimal):
                continue
            # units holds a number (checked above); cost is a booked Cost or None in loaded entries.
            held = position.Position(cast(Amount, p.units), cast("Cost | None", p.cost))
            amount = convert.convert_position(held, currency, price_map, e.date)
            if amount.currency != currency or not isinstance(amount.number, Decimal):
                target, value, ccy = unpriced, Decimal(0), str(amount.currency)
            else:
                target, value, ccy = rows, amount.number * _sign(p.account), currency
            target.append(Row(date=e.date, month=(e.date.year, e.date.month), payee=e.payee or "",
                              narration=e.narration or "", tags=frozenset(e.tags or ()), account=p.account,
                              value=value, currency=ccy))
    return Facts(currency=currency, this_month=(newest.year, newest.month) if newest else None, rows=rows,
                 unpriced=unpriced)


def add_months(month: tuple[int, int], k: int) -> tuple[int, int]:
    i = month[0] * 12 + month[1] - 1 + k
    return i // 12, i % 12 + 1


def month_text(month: tuple[int, int]) -> str:
    return f"{month[0]:04d}-{month[1]:02d}"


def month_name(month: tuple[int, int]) -> str:
    return f"{MONTH_NAMES[month[1] - 1]} {month[0]}"


def window_months(window: str, now: tuple[int, int]) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """(first month, last month) of a window, both in it. None: all time."""
    if window == "this_month":
        return now, now
    if window == "last_month":
        last = add_months(now, -1)
        return last, last
    if window == "ytd":
        return (now[0], 1), now
    if window == "last_12_months":
        return add_months(now, -11), now
    return None


def window_label(window: str, now: tuple[int, int] | None) -> str:
    if now is None:
        return "no entries yet"
    span = window_months(window, now)
    if span is None:
        return "all time"
    first, last = span
    if first == last:
        return month_name(first)
    if window == "ytd":
        return f"{MONTH_NAMES[0]} to {MONTH_NAMES[now[1] - 1]} {now[0]}"
    return f"{month_name(first)} to {month_name(last)}"


def prefix_of(account: str, accounts: list[str]) -> str | None:
    """The longest account of the panel that takes this account (it, or an account above it), or None."""
    best = None
    for a in accounts:
        if (account == a or account.startswith(a + ":")) and (best is None or len(a) > len(best)):
            best = a
    return best


def category_of(account: str, prefix: str) -> str:
    """The next part of the account below the prefix; the last part of the prefix when it is the account itself."""
    rest = account[len(prefix) + 1:] if account != prefix else ""
    return rest.split(":", 1)[0] if rest else prefix.rsplit(":", 1)[-1]


def selected(panel: CustomPanel, rows: list[Row]) -> list[tuple[Row, str]]:
    """The rows that the panel takes (by account, payee and tag), each with its matching account of the panel."""
    needle = panel.payee.lower()
    out = []
    for r in rows:
        prefix = prefix_of(r.account, panel.accounts)
        if prefix is None:
            continue
        if needle and needle not in (r.payee or r.narration).lower():
            continue
        if panel.tag and panel.tag not in r.tags:
            continue
        out.append((r, prefix))
    return out


def in_scope(panel: CustomPanel, now: tuple[int, int]):
    """A test of the months that the panel counts: its window, its months (monthly_trend), or the same months of
    this year and last year (yoy_comparison)."""
    if panel.kind == "monthly_trend":
        first = add_months(now, -(panel.months - 1))
        return lambda r: first <= r.month <= now
    if panel.kind == "yoy_comparison":
        return lambda r: r.month[1] <= now[1] and r.month[0] in (now[0], now[0] - 1)
    span = window_months(panel.window, now)
    return lambda r: in_window(r, span)


def unpriced_note(count: int, currencies: list[str], ccy: str) -> str:
    """The same words as the page in Fava (custom.tsx unpricedNote)."""
    return f"{plural(count, 'posting', 'postings')} in {', '.join(currencies)} left out (no price in {ccy})"


def in_window(r: Row, span) -> bool:
    return span is None or span[0] <= r.month <= span[1]


def money(value: Decimal, currency: str) -> str:
    """A plain amount for a preview line: "$1,240.00", "-€12.50", "1,000.00 POINTS"."""
    q = value.quantize(Decimal("0.01"))
    if q == 0:
        q = abs(q)
    symbol = {"USD": "$", "EUR": "€", "GBP": "£", "CAD": "CA$", "AUD": "A$", "JPY": "¥"}.get(currency)
    text = f"{abs(q):,.2f}"
    sign = "-" if q < 0 else ""
    return f"{sign}{symbol}{text}" if symbol else f"{sign}{text} {currency}"


def number(value: Decimal) -> str:
    """An exact amount as plain digits ("0" for zero, never "-0")."""
    return format(value, "f") if value else "0"


class Point(BaseModel):
    label: str  # A month (YYYY-MM), a category, or a month number (01..12) of yoy_comparison.
    value: str  # Exact, plain digits (this year for yoy_comparison).
    previous: str = ""  # yoy_comparison: the same month of last year.


class TopRow(BaseModel):
    date: str
    payee: str
    account: str
    value: str


class PanelResult(BaseModel):
    kind: str
    title: str
    currency: str
    window: str = ""  # In words: "Jan to Mar 2026".
    total: str = "0"  # Exact: the sum of the panel (this year for yoy_comparison).
    previous_total: str = ""  # yoy_comparison: the same months of last year.
    count: int = 0  # The postings counted.
    points: list[Point] = Field(default_factory=list)
    rows: list[TopRow] = Field(default_factory=list)
    unpriced_count: int = 0  # Postings that the panel would take but that have no price in the currency.
    unpriced_currencies: list[str] = Field(default_factory=list)
    line: str = ""  # One plain line for a preview.


def evaluate_panel(panel: CustomPanel, facts: Facts) -> PanelResult:
    """The numbers of one panel, exact (Decimal), from the facts of the book."""
    ccy, now = facts.currency, facts.this_month
    out = PanelResult(kind=panel.kind, title=panel.title, currency=ccy)
    if now is None:
        out.window, out.line = "no entries yet", f"{q(panel.title)}: no entries yet"
        return out
    scope = in_scope(panel, now)
    rows = [(r, prefix) for r, prefix in selected(panel, facts.rows) if scope(r)]
    left_out = [r for r, _ in selected(panel, facts.unpriced) if scope(r)]
    out.unpriced_count = len(left_out)
    out.unpriced_currencies = sorted({r.currency for r in left_out})
    title = q(panel.title)
    if panel.kind == "kpi_total":
        total = sum((r.value for r, _ in rows), Decimal(0))
        out.window, out.total, out.count = window_label(panel.window, now), number(total), len(rows)
        out.line = f"{title}: {money(total, ccy)} ({out.window}, {plural(len(rows), 'entry', 'entries')})"
    elif panel.kind == "monthly_trend":
        months = [add_months(now, -k) for k in range(panel.months - 1, -1, -1)]
        by_month = {m: Decimal(0) for m in months}
        for r, _ in rows:
            by_month[r.month] += r.value
        total = sum(by_month.values(), Decimal(0))
        out.window = f"{month_name(months[0])} to {month_name(months[-1])}"
        out.points = [Point(label=month_text(m), value=number(by_month[m])) for m in months]
        out.total, out.count = number(total), len(rows)
        out.line = f"{title}: {panel.months} months ({out.window}), total {money(total, ccy)}"
    elif panel.kind == "category_breakdown":
        sums: dict[str, Decimal] = {}
        for r, prefix in rows:
            key = category_of(r.account, prefix)
            sums[key] = sums.get(key, Decimal(0)) + r.value
        items = sorted(((k, v) for k, v in sums.items() if abs(v) >= Decimal("0.005")), key=lambda x: (-x[1], x[0]))
        total = sum((v for _, v in items), Decimal(0))
        out.window, out.total, out.count = window_label(panel.window, now), number(total), len(rows)
        out.points = [Point(label=k, value=number(v)) for k, v in items]
        first = f", the largest {items[0][0]} {money(items[0][1], ccy)}" if items else ""
        out.line = f"{title}: {plural(len(items), 'category', 'categories')} ({out.window}){first}"
    elif panel.kind == "yoy_comparison":
        year, upto = now
        this = {m: Decimal(0) for m in range(1, upto + 1)}
        last = {m: Decimal(0) for m in range(1, upto + 1)}
        for r, _ in rows:
            (this if r.month[0] == year else last)[r.month[1]] += r.value
        t1, t0 = sum(this.values(), Decimal(0)), sum(last.values(), Decimal(0))
        out.window = f"{MONTH_NAMES[0]} to {MONTH_NAMES[upto - 1]}, {year} against {year - 1}"
        out.points = [Point(label=f"{m:02d}", value=number(this[m]), previous=number(last[m]))
                      for m in range(1, upto + 1)]
        out.total, out.previous_total, out.count = number(t1), number(t0), len(rows)
        out.line = f"{title}: {year} so far {money(t1, ccy)}, the same months of {year - 1} {money(t0, ccy)}"
    else:  # top_expenses
        taken = sorted((r for r, _ in rows),
                       key=lambda r: (-r.value, -r.date.toordinal(), r.account, r.payee or r.narration))
        top = taken[:panel.limit]
        out.window, out.count = window_label(panel.window, now), len(taken)
        out.total = number(sum((r.value for r in top), Decimal(0)))
        out.rows = [TopRow(date=r.date.isoformat(), payee=r.payee or r.narration, account=r.account,
                           value=number(r.value)) for r in top]
        first = f", the largest {money(top[0].value, ccy)}" if top else ""
        out.line = f"{title}: {plural(len(top), 'row', 'rows')} ({out.window}){first}"
    if out.unpriced_count:
        out.line += "; " + unpriced_note(out.unpriced_count, out.unpriced_currencies, ccy)
    return out


def evaluate_page(page: CustomPage, entries: list, currency: str, facts: Facts | None = None) -> list[PanelResult]:
    """The numbers of each panel of the page, from the loaded entries of a book, in pure Python (no Node, no Fava).
    facts: the facts_of the same entries and currency, when the caller has them already (bookbot view, many pages)."""
    facts = facts_of(entries, currency) if facts is None else facts
    return [evaluate_panel(p, facts) for p in page.panels]


def describe(page: CustomPage) -> str:
    kinds = ", ".join(KIND_WORDS[p.kind] for p in page.panels)
    n = len(page.panels)
    return f"{plural(n, 'panel', 'panels')}: {kinds}"


# dashboards.list


class ListIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    evaluate: bool = Field(False, description="also compute the numbers of each custom page (one line per panel)")
    root: str | None = Field(None, description=ROOT_HELP)


class PageInfo(BaseModel):
    id: str
    name: str
    kind: Literal["starter", "custom"]
    panels: int = 0  # The panels of a custom page (0 for a starter page: see the dashboards file).
    description: str = ""


class ListOut(BaseModel):
    ok: bool
    book: str
    dashboards_file: str
    custom_file: str
    turned_on: bool  # The main file turns fava-dashboards on.
    slot: bool  # dashboards.tsx has the slot for the custom pages.
    in_sync: bool  # The pages in dashboards.tsx are the pages of the custom file.
    pages: list[PageInfo]
    previews: list[str] = Field(default_factory=list)  # With evaluate: one line per panel.
    summary: str
    warnings: list[str] = Field(default_factory=list)


NO_CURRENCY = ("the book has no operating currency (an `option \"operating_currency\"` line in its main file), so "
               "the panels have nothing to count in. Add it by review first")


def _slot_state(path: Path, spec: CustomDashboards) -> tuple[bool, bool, str]:
    """(has a slot, the slot holds the spec, why it has no slot)."""
    if not path.is_file():
        return False, not spec.pages, "there is no dashboards file"
    try:
        current = embedded(core.read_exact(path))
    except NoSlot as e:
        return False, not spec.pages, str(e)
    if current != payload(spec):
        try:  # A page with the name of a new starter page: the browser shows it with the name of the spec.
            pages = with_free_names(CustomDashboards.model_validate({"pages": json.loads(current)}))
        except (ValueError, RecursionError):  # A ValidationError is a ValueError.
            return True, False, ""
        return True, pages == spec, ""
    return True, True, ""


def refresh_hint(rel_tsx: str) -> str:
    return (f"{rel_tsx} has no slot for custom pages (it is older than them), so Fava does not show them yet. To add "
            "the slot without losing a change of your own: keep a copy of the file, then either copy the starter "
            "bundle of this bookbot over it (bookbot/starter/dashboards/dashboards.tsx) and run dashboards.save "
            "again, or add the three lines between `// BOOKBOT-CUSTOM-DASHBOARDS-START` and "
            "`// BOOKBOT-CUSTOM-DASHBOARDS-END` of that bundle (and the custom page code) to your file. bookbot never "
            "overwrites a dashboards file that you edited")


@op("dashboards.list", ListIn, ListOut, ui="Dashboards", surfaces=("cli", "mcp", "api", "ui"))
def dashboards_list(inp: ListIn) -> ListOut:
    """List the dashboard pages of a book: the starter pages and the custom pages (custom-dashboards.yaml)."""
    books = core.load_books(inp.root)
    ledger = core.load_ledger(books, inp.book)
    tsx, on = dashboards_file(ledger)
    path = tsx.parent / FILE_NAME
    spec = load_spec(path, ledger.root)
    slot, in_sync, why = _slot_state(tsx, spec)
    rel_tsx, rel = core.rel_path(ledger.root, tsx), core.rel_path(ledger.root, path)
    pages = [PageInfo(id=i, name=n, kind="starter", description=d) for i, n, d in TABS]
    pages += [PageInfo(id=p.id, name=p.name, kind="custom", panels=len(p.panels), description=describe(p))
              for p in spec.pages]
    warnings = []
    if not on:
        warnings.append(f"the main file of the book {ledger.book.id} does not turn fava-dashboards on (a "
                        "`custom \"fava-extension\" \"fava_dashboards\"` line), so Fava shows no dashboards")
    if not tsx.is_file():
        warnings.append(f"there is no {rel_tsx}")
    elif spec.pages and not slot:
        warnings.append(refresh_hint(rel_tsx) + f" ({why})")
    elif slot and not in_sync:
        warnings.append(f"the custom pages in {rel_tsx} are not the ones of {rel}: run dashboards.save for a page "
                        "to write them again")
    previews = []
    if inp.evaluate and spec.pages and not ledger.currency():
        warnings.append(NO_CURRENCY)
    elif inp.evaluate and spec.pages:
        facts = facts_of(ledger.entries, ledger.currency())
        for p in spec.pages:
            previews += [f"{q(p.name)}: {evaluate_panel(x, facts).line}" for x in p.panels]
    n = len(spec.pages)
    summary = (f"{len(TABS)} starter pages and {n} custom page{'s' if n != 1 else ''} in the book "
               f"{ledger.book.id}." + (" Fava shows them." if on and tsx.is_file() and (slot and in_sync or not n)
                                       else ""))
    return ListOut(ok=True, book=ledger.book.id, dashboards_file=rel_tsx, custom_file=rel, turned_on=on, slot=slot,
                   in_sync=in_sync, pages=pages, previews=previews, summary=summary, warnings=warnings)


# dashboards.save and dashboards.remove


class SaveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    page: CustomPage = Field(description="the page: id (a slug), name, and 1 to 12 panels. A page with the id of a "
                                         "custom page replaces it")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class RemoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    id: str = Field(description="the id of the custom page to remove")
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class SaveOut(WriteOut):
    page: str = ""  # The id of the page.
    custom_file: str = ""
    dashboards_file: str = ""
    slot: bool = False  # dashboards.tsx has the slot: Fava shows the page.
    results: list[PanelResult] = Field(default_factory=list)  # The numbers of each panel (save only).


def _loads(ledger: Ledger) -> None:
    if ledger.errors:
        first = " ".join(str(ledger.errors[0].message).split())
        raise OpError(f"the book {ledger.book.id} has {len(ledger.errors)} load errors. Fix them first (bookbot "
                      f"check.all). The first: {first[:200]}")


def matched_accounts(ledger: Ledger, name: str) -> int:
    """How many accounts of the book (opened) are the name or below it."""
    return sum(1 for a in ledger.opens if a == name or a.startswith(name + ":"))


def _plan(ledger: Ledger, new: CustomDashboards, *, head: str, done: str, previews: list[str], message: str,
          extra: dict, warnings: list[str]) -> Plan:
    """The plan of a change of the custom pages: custom-dashboards.yaml, and the slot line of dashboards.tsx when it
    has one (else a warning, and the yaml only)."""
    tsx, on = dashboards_file(ledger)
    path = tsx.parent / FILE_NAME
    root = ledger.root
    rel, rel_tsx = core.rel_path(root, path), core.rel_path(root, tsx)
    for p in (path, tsx):
        if p.is_symlink() or any(part.startswith(".") for part in Path(core.rel_path(root, p)).parts):
            raise OpError(f"{core.rel_path(root, p)} is a link or a hidden file: refused")
    text = render_spec(new)
    json_text = payload(new)
    changes = {path: text}
    slot = False
    if tsx.is_file():
        try:
            changes[tsx] = splice(core.read_exact(tsx), json_text)
            slot = True
        except NoSlot as e:
            warnings.append(refresh_hint(rel_tsx) + f" ({e}). Only {rel} changes now")
    else:
        warnings.append(f"there is no {rel_tsx}, so Fava shows no dashboards. Only {rel} changes now")
    if not on:
        warnings.append(f"the main file of the book {ledger.book.id} does not turn fava-dashboards on, so Fava shows "
                        "no dashboards")
    if all(p.exists() and core.read_exact(p) == t for p, t in changes.items()):
        raise OpError("nothing to change: the custom pages are saved as they are already")

    def validate() -> list[str]:
        try:
            back = CustomDashboards.model_validate(plain_yaml(text))
        except (yaml.YAMLError, ValidationError, TypeError) as e:
            return [f"the new {rel} does not read back: {' '.join(str(e).split())[:200]}"]
        if back != new:
            return [f"the new {rel} does not read back as the pages"]
        if slot:
            try:
                if embedded(changes[tsx]) != json_text:
                    return [f"the new {rel_tsx} does not read back as the pages"]
            except NoSlot as e:
                return [f"the new {rel_tsx}: {e}"]
            old_lines = core.read_exact(tsx).splitlines(keepends=True)
            new_lines = changes[tsx].splitlines(keepends=True)
            i = _slot(old_lines)
            same = old_lines[:i] + old_lines[i + 1:] == new_lines[:i] + new_lines[i + 1:]
            if len(old_lines) != len(new_lines) or not same:
                return [f"the change of {rel_tsx} is more than its custom-page line"]
        return []

    return Plan(changes=changes, head=head.format(file=rel), done=done.format(file=rel), previews=previews,
                message=message, validate=validate, warnings=warnings,
                extra={"custom_file": rel, "dashboards_file": rel_tsx, "slot": slot, **extra})


def _save_plan(ledger: Ledger, inp: SaveIn) -> Plan:
    _loads(ledger)
    page = inp.page
    path = spec_file(ledger)
    old = load_spec(path, ledger.root)
    before = next((p for p in old.pages if p.id == page.id), None)
    slug = fava_slug(page.name)
    if before is None and page.id in NEW_STARTER:
        raise OpError("the page cannot be saved: " + TAKEN_ID.format(id=page.id))
    if slug in NEW_STARTER:
        if before is None or before.name != free_name(page.name, {slug}):
            raise OpError("the page cannot be saved: " + TAKEN_NAME.format(name=page.name, slug=slug))
        page = page.model_copy(update={"name": before.name})  # A page from before the starter page had this name.
    pages = [page if p.id == page.id else p for p in old.pages] if before else [*old.pages, page]
    try:
        new = CustomDashboards(pages=pages)
    except ValidationError as e:
        raise OpError(f"the page cannot be saved: {errors_of(e)}") from None
    if not ledger.currency():
        raise OpError(NO_CURRENCY + ". Nothing was written")
    warnings = []
    for panel in page.panels:
        for name in panel.accounts:
            if matched_accounts(ledger, name) == 0:
                warnings.append(f"the panel {q(panel.title)}: {name} matches no account of the book "
                                f"{ledger.book.id}, so it shows nothing (open the account with accounts.add, or "
                                "check the name)")
        ignored = panel.ignored()
        if ignored:
            warnings.append(f"the panel {q(panel.title)} ({panel.kind}) does not use {', '.join(ignored)}: they "
                            "are saved but change nothing")
    results = evaluate_page(page, ledger.entries, ledger.currency())
    for r in results:
        if r.unpriced_count:
            warnings.append(f"the panel {q(r.title)}: "
                            + unpriced_note(r.unpriced_count, r.unpriced_currencies, r.currency)
                            + " (add a price entry to count them)")
    verb = "Update" if before else "New"
    previews = [f"{verb} custom page {page.id} {q(page.name)}: {describe(page)}"
                + (f" (it had {len(before.panels)})" if before else "")]
    previews += [r.line for r in results]
    return _plan(ledger, new, head="save 1 custom dashboard page in {file}",
                 done="saved the custom dashboard page " + page.id + " in {file}", previews=previews,
                 message=f"bookbot dashboards.save: {page.id}\n\n" + "\n".join(previews),
                 extra={"page": page.id, "results": [r.model_dump() for r in results]}, warnings=warnings)


def _remove_plan(ledger: Ledger, inp: RemoveIn) -> Plan:
    page_id = str(inp.id).strip()
    if not SLUG.fullmatch(page_id):
        raise OpError(f"{page_id[:60]!r} is not the id of a page")
    path = spec_file(ledger)
    old = load_spec(path, ledger.root)
    gone = next((p for p in old.pages if p.id == page_id), None)
    if gone is None:
        ids = ", ".join(p.id for p in old.pages) or "none"
        raise OpError(f"there is no custom page {page_id!r} (the custom pages: {ids}). A starter page cannot be "
                      "removed here")
    new = CustomDashboards(pages=[p for p in old.pages if p.id != page_id])
    previews = [f"Remove custom page {gone.id} {q(gone.name)} ({describe(gone)})"]
    return _plan(ledger, new, head="remove 1 custom dashboard page from {file}",
                 done="removed the custom dashboard page " + page_id + " from {file}", previews=previews,
                 message=f"bookbot dashboards.remove: {page_id}\n\n" + "\n".join(previews),
                 extra={"page": page_id}, warnings=[])


@op("dashboards.save", SaveIn, SaveOut, writes=True, confirm="DASHBOARD", surfaces=("cli", "mcp", "api"))
def dashboards_save(inp: SaveIn) -> dict:
    """Save a custom dashboard page (a closed spec of panels: totals, trends, breakdowns) for Fava.

    It writes custom-dashboards.yaml and the one custom-page line of dashboards.tsx (never any other line). The dry
    run computes the numbers of each panel in Python and shows them. A page with the id of a custom page replaces
    it; a new page with the id or the name of a starter page is refused. Every account must be a root or an account
    name."""
    return core.run_plan(inp, "dashboards.save", lambda ledger: _save_plan(ledger, inp))


@op("dashboards.remove", RemoveIn, SaveOut, writes=True, confirm="DASHBOARD", surfaces=("cli", "mcp", "api"))
def dashboards_remove(inp: RemoveIn) -> dict:
    """Remove a custom dashboard page by its id, from custom-dashboards.yaml and dashboards.tsx."""
    return core.run_plan(inp, "dashboards.remove", lambda ledger: _remove_plan(ledger, inp))


# The starter pages: which bundle a book has, a newer one, and the standard one again

# The bundles from before the stamp (build.read_stamp): the body_hash of the whole file.
OLD_BUNDLES = {
    "3a545a63d7d754f3cb617e86b0923a8dcb8420791207d2e3bffde71de4e2be2d": "0.5.0",
    "c6d63a80a075d37eaf0b4a8d90257595bcd99b3420608ff57827f818fb04b396": "0.6.0",
    "a82d0b435bef4ea484345b552e0c7e8d2699d06b68bfb690d04530c76a2d38d5": "0.6.1",
}
RESET, UPGRADE, UNDO = "bookbot pages.reset", "bookbot pages.upgrade", "bookbot pages.undo"  # Starts of a subject.
# The bytes of the pages file from before a commit of this part, when the last commit did not have them (an edit that
# was not committed, other line ends). They are a blob of the repo. A line of the commit message names it, and the next
# line names the pages file (as JSON, from the root): the blob is for that file, and never for the one of another book.
# A ref keeps the blob: git removes one that nothing names. With no such ref, bookbot did not write the line, or the
# commit came from another copy of the books. NO_FILE: there was no file.
BEFORE_LINE = re.compile(r"^Bookbot-Before: ([0-9a-f]{40}|[0-9a-f]{64}|none)$")
FILE_LINE = re.compile(r"^Bookbot-File: (\".*\")$")
BEFORE_REF = "refs/bookbot/pages/"
NO_FILE = "none"  # Also in place of the digest of a pages file that is not there.
OTHER_CHANGES = "the books folder has other changes that are not committed. Commit or undo them first"


def starter_bundle() -> str:
    """The dashboards.tsx of this bookbot."""
    from bookbot.starter import DASHBOARDS

    return DASHBOARDS.read_text(encoding="utf-8")


def _version(text: str) -> Version | None:
    try:
        return Version(text)
    except InvalidVersion:
        return None


def bundle_state(text: str) -> tuple[str, str]:
    """(state, version) of a dashboards.tsx text. current: the pages of this bookbot. older, newer: a bundle of
    another version that nobody edited. edited: anything else (then the version is ""). A custom page is no edit."""
    stamp = read_stamp(text)
    if stamp is None:
        version = OLD_BUNDLES.get(body_hash(text), "")
        return ("older", version) if version else ("edited", "")
    version, said, body = stamp
    if body_hash(body) != said:
        return "edited", ""
    ours = read_stamp(starter_bundle())
    assert ours is not None  # A test checks the stamp of the shipped bundle.
    if said == ours[1]:
        return "current", version
    mine, theirs = _version(ours[0]), _version(version)
    if mine is None or theirs is None:
        return "edited", ""
    return ("older" if theirs <= mine else "newer"), version


def _pages_bytes(path: Path) -> bytes | None:
    """The pages file as it is, or None when there is none."""
    return path.read_bytes() if path.is_file() else None


def _state_of(content: bytes) -> tuple[str, str]:
    """bundle_state of the bytes of a file. Bytes that are no text in UTF-8 are not of bookbot."""
    try:
        return bundle_state(content.decode("utf-8"))
    except UnicodeDecodeError:
        return "edited", ""


def digest(content: bytes | None) -> str:
    """The sha256 of a file, or NO_FILE when there is none."""
    return NO_FILE if content is None else hashlib.sha256(content).hexdigest()


def _bundle_path(ledger: Ledger) -> tuple[Path, str]:
    """(dashboards.tsx of the book, its path from the root). OpError for a link or a hidden file."""
    path = dashboards_file(ledger)[0]
    rel = core.rel_path(ledger.root, path)
    if path.is_symlink() or any(part.startswith(".") for part in Path(rel).parts):
        raise OpError(f"{rel} is a link or a hidden file: refused")
    return path, rel


def _write_bundle(ledger: Ledger, old: bytes | None, new: bytes | None, *, subject: str, sentences: list[str],
                  what: str, dry_run: bool, warnings: list[str] | None = None) -> dict:
    """core.apply_plan for the pages file: a dry run on a copy, or one guarded write (the caller holds the ledger lock),
    check.all and one commit. When one of them fails, the file, the index and HEAD are as before.

    old and new: the bytes before and after (None: no file). The pages file is not always text, and its owner can have a
    change in it that is not committed. So the bytes are written as they are, and old is kept (BEFORE_LINE) when the
    last commit does not have it: pages.undo brings back exactly old. A file that somebody saves in the meantime is not
    replaced, and it stays as it is. A version that is staged, and is no other one, would be lost: refused."""
    path, rel = _bundle_path(ledger)
    root = ledger.root
    why = core.git_top_problem(root)
    if why:  # With no commit there is no way back.
        raise OpError(f"commit is refused: {why}. Nothing was written")
    index = gitfiles.index_entries(root, [rel])
    if _staged_draft(root, rel, old, index[rel]):
        raise OpError(f"{rel} has a staged version that is neither the file nor the last commit, and it would be lost. "
                      f"Commit it, or take it out with `git restore --staged {rel}`, then try again. Nothing was "
                      "written")
    plan = Plan(changes={path: (new or b"").decode("utf-8", "replace")}, head=f"{what} in {rel}",
                done=f"{what} in {rel}", previews=list(sentences), message=f"{subject}\n\n" + "\n".join(sentences),
                warnings=list(warnings or []),
                extra={"sentences": sentences, "before": digest(old), "after": digest(new)})
    if dry_run:
        return core.apply_plan(ledger, plan, dry_run=True, commit=False)
    result = {**WriteOut(ok=True, dry_run=False, book=ledger.book.id, files=[rel], previews=plan.previews,
                         warnings=plan.warnings).model_dump(), **plan.extra}

    def failed(why: str) -> dict:
        return {**result, "ok": False, "problems": [why],
                "summary": f"Nothing was written (every file is back as it was): {why}."}

    def put(content: bytes | None) -> None:
        if content is None:
            path.unlink(missing_ok=True)
        else:
            replace_bytes(path, content)

    newer: list[bytes | None] = []  # What somebody saved while this ran. guarded_write puts its own copy back first.

    def not_mine() -> OpError:
        newer.append(_pages_bytes(path))
        return OpError(f"{rel}: the file changed. Nothing was written")

    def write() -> None:
        if _pages_bytes(path) != old:  # Its owner saved it just now, in an editor that knows no lock.
            raise not_mine()
        if gitfiles.index_entries(root, [rel]) != index:
            raise OpError(f"{rel}: the file changed (its staged version). Nothing was written")
        if old is not None or new is None:
            put(new)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        try:  # There was no file. One that appears at this moment is not written over.
            with open(path, "xb") as f:
                f.write(new)
        except FileExistsError:
            raise not_mine() from None

    def check() -> str:
        bad = core.check_all_now(ledger.books)
        if _pages_bytes(path) != new:
            raise not_mine()
        return ("check.all fails after the write: " + "; ".join(bad[:5])) if bad else ""

    message, ref = _keep_before(root, rel, old, plan.message)
    written = False
    committed = ""
    try:
        guarded_write([path], write, check)
        written = True
        committed, why = _commit_bundle(root, rel, message)
        return failed(f"the commit failed: {why}") if not committed else {
            **result, "written": True, "committed": committed,
            "summary": f"Done: {plan.done}. check.all passes. Commit {committed}."}
    except WriteRejected as e:
        return failed(str(e))
    finally:
        if not committed:
            if written:
                with suppress(OSError):  # A hook of the commit, or a person, can have written it again.
                    _keep_newer(root, path, new)
                put(old)
            elif newer:
                put(newer[0])
            gitfiles.restore_index(root, index)
            if ref:
                core.git(root, "update-ref", "-d", ref)


def _blob(root: Path, name: str) -> bytes | None:
    """The bytes of a blob of the repo (its hash, or COMMIT:PATH), with no filter. None when it is not there."""
    got = gitfiles._git(root, "cat-file", "blob", name)
    return got.stdout if got.returncode == 0 else None


def _staged_draft(root: Path, rel: str, old: bytes | None, staged: list[bytes]) -> bool:
    """True when the index holds a version of the pages file that is not the one of HEAD and not old, the file as it is:
    no other place has that version, so a commit of the file would lose it."""
    held = [record.split()[1].decode("ascii") for record in staged]
    last = core.git(root, "rev-parse", "-q", "--verify", f"HEAD:{rel}").stdout.strip()
    if held == ([last] if last else []):
        return False
    if old is None or len(held) != 1:
        return True
    same = gitfiles._git(root, "hash-object", "--path", rel, "--stdin", data=old).stdout.decode("ascii").strip()
    return held != [same] and _blob(root, held[0]) != old


def _keep_newer(root: Path, path: Path, known: bytes | None) -> None:
    """Copy the pages file to the state folder when it is not the known one, before the old one takes its place."""
    now = _pages_bytes(path)
    if now is not None and now != known:
        folder = ignored_folder(root / names_of(root).lock_dir) / "kept"
        replace_bytes(folder / f"{digest(now)[:16]}-{path.name}", now)


def _keep_before(root: Path, rel: str, old: bytes | None, message: str) -> tuple[str, str]:
    """(the message of the commit, the new ref) that keep old, when HEAD does not have the file like that. OpError when
    git cannot keep it: then nothing may replace it."""
    if _blob(root, f"HEAD:{rel}") == old:
        return message, ""

    def named(name: str) -> str:
        lines = f"Bookbot-Before: {name}\nBookbot-File: {json.dumps(rel)}"
        if redact(lines) != lines:  # The commit message goes through this filter.
            raise OpError(f"cannot undo a change of {rel} here: its path looks like a secret. Nothing was written")
        return f"{message}\n\n{lines}"

    if old is None:
        return named(NO_FILE), ""
    made = gitfiles._git(root, "hash-object", "-w", "--stdin", data=old)
    name = made.stdout.decode("ascii", "replace").strip()
    ref = BEFORE_REF + name
    known = made.returncode == 0 and core.git(root, "rev-parse", "-q", "--verify", ref).returncode == 0
    if made.returncode != 0 or (not known and core.git(root, "update-ref", ref, name).returncode != 0):
        raise OpError(f"cannot undo a change of {rel} here: git could not keep the file from before. Nothing was "
                      "written")
    return named(name), "" if known else ref


def _commit_bundle(root: Path, rel: str, message: str) -> tuple[str, str]:
    """core.commit_files for the pages file. An edit that was never committed can go back to what HEAD has: then the
    commit changes no file, and it is made all the same, because its message has the way back (BEFORE_LINE)."""
    if core.git(root, "ls-files", "--error-unmatch", "--", rel).returncode != 0 or core.git(
            root, "diff", "--quiet", "HEAD", "--", rel).returncode != 0:
        return core.commit_files(root, [rel], message)
    before = gitfiles.head(root)
    try:
        r = core.git(root, "commit", "-q", "--allow-empty", "-m", redact(message), "--", rel,
                     timeout=core.COMMIT_TIMEOUT)
        why = gitfiles.commit_problem(f"{r.stdout}\n{r.stderr}") if r.returncode != 0 else ""
    except subprocess.TimeoutExpired:
        why = "git commit did not end in time" if gitfiles.head(root) == before else ""
    return ("", why) if why else (core.git(root, "rev-parse", "--short", "HEAD").stdout.strip(), "")


@dataclass(frozen=True)
class Upgrade:
    """What upgrade_pages did. state: none (nothing to do), done, edited (the owner's pages stay), kept (the owner took
    an upgrade back), waiting (an older bundle stays), failed (the books could not be read) or refused (the server: the
    last pages.reset changed nothing). why: the reason in plain words, with no path."""

    state: str
    why: str = ""


def upgrade_pages(root: Path | str, book: str = "") -> Upgrade:
    """Replace an older bundle that nobody edited with the pages of this bookbot, with the custom pages of the book put
    back, in one commit of its own. When something is in the way, the old bundle stays. It never raises."""
    try:
        books = load_books(root)
        path = _bundle_path(core.load_ledger(books, book))[0]
        content = _pages_bytes(path)
        state = _state_of(content)[0] if content is not None else "none"
        if state != "older":  # Nothing to do, so no lock.
            return Upgrade("edited" if state == "edited" else "none")
        with ledger_lock(books.root, purpose="pages.upgrade"):
            return _upgrade(core.load_ledger(books, book))
    except LedgerBusy:
        return Upgrade("waiting", "Another change of the books was in progress. Close your books and open them again.")
    except Exception:  # noqa: BLE001  The server starts with the old pages, whatever is wrong with the books.
        return Upgrade("failed", "The books have a problem, so the pages stay as they are for now.")


def _upgrade(ledger: Ledger) -> Upgrade:
    """upgrade_pages under the ledger lock."""
    path, rel = _bundle_path(ledger)
    old = _pages_bytes(path)
    state, version = _state_of(old) if old is not None else ("none", "")
    if state != "older":  # Another writer was first.
        return Upgrade("none")
    root = ledger.root
    if core.git_top_problem(root):
        return Upgrade("waiting", "The books folder keeps no history (git), so bookbot does not replace a file in it.")
    if core.git(root, "log", "-1", "--format=%s", "--", rel).stdout.startswith(UNDO):
        return Upgrade("kept", "You went back to the older pages, so they stay.")
    if gitfiles.changed(root):
        return Upgrade("waiting", "The books folder has a change that is not saved in its history yet. Save it or take "
                                  "it back, then open your books again.")
    try:
        spec = load_spec(path.parent / FILE_NAME, root)
    except OpError:
        return Upgrade("waiting", "The file of your own pages could not be read, so bookbot does not touch the pages.")
    out = _write_bundle(ledger, old, splice(starter_bundle(), payload(spec)).encode("utf-8"), dry_run=False,
                        subject=f"{UPGRADE}: the pages of a newer bookbot", what="update the standard pages",
                        sentences=[f"The pages of bookbot {version} became the ones of this version."])
    if out["ok"] and out["written"]:
        return Upgrade("done")
    return Upgrade("waiting", "The checks of the books or the save in their history did not pass, so nothing changed.")


class PagesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class PagesOut(WriteOut):
    sentences: list[str] = Field(default_factory=list)
    before: str = ""  # The sha256 of the pages file that goes away. NO_FILE: there is none.
    after: str = ""  # The one of the file that takes its place, with the custom pages in it.


class ResetIn(PagesIn):
    before: str | None = Field(None, pattern=r"^([0-9a-f]{64}|none)$",
                               description="the sha256 of the pages file that the person saw (`before` of the dry "
                                           "run), or `none` for no file: another file is not replaced")


def _reset(ledger: Ledger, inp: ResetIn) -> dict:
    path, rel = _bundle_path(ledger)
    root, old = ledger.root, _pages_bytes(path)
    if inp.before is not None and digest(old) != inp.before:
        raise OpError(f"{rel}: the file changed since the preview. Nothing was written")
    if not inp.dry_run and not inp.commit:
        raise OpError("pages.reset needs commit: with no commit, nothing could bring your pages back")
    warnings: list[str] = []
    try:
        spec = load_spec(path.parent / FILE_NAME, root)
    except OpError:
        spec = CustomDashboards()
        warnings.append("The file of your own pages could not be read, so they will not show. The file stays as it is")
    new = splice(starter_bundle(), payload(spec)).encode("utf-8")
    if old is not None and old.replace(b"\r\n", b"\n") == new:
        raise OpError("nothing to change: the book has the standard pages already")
    if not core.git_top_problem(root) and gitfiles.changed(root) - {rel}:
        raise OpError(f"{OTHER_CHANGES}. Nothing was written")
    sentences = ["The standard pages of bookbot will take the place of the pages that you have now."]
    if old is None:
        sentences = ["The standard pages of bookbot will come back. There is no pages file now."]
    elif _state_of(old)[0] == "edited":
        sentences.append("The changes that you or someone else made in the pages file go away. Undo brings them back.")
    if spec.pages:
        sentences.append(f"Your own pages stay: {', '.join(p.name for p in spec.pages)}.")
    return _write_bundle(ledger, old, new, subject=f"{RESET}: the standard pages again", sentences=sentences,
                         what="put the standard pages back", dry_run=inp.dry_run, warnings=warnings)


def _named_before(root: Path, rev: str = "HEAD") -> tuple[str, str]:
    """(what the BEFORE_LINE of a commit names, the pages file that it is for), or ("", "") with no such line. The file
    is "" when the line does not say which one: then it is for none. A hook may have added lines after the two."""
    lines = [x.rstrip() for x in core.git(root, "log", "-1", "--format=%B", rev, "--").stdout.splitlines()]
    found = [(m.group(1), n) for n, line in enumerate(lines) if (m := BEFORE_LINE.fullmatch(line))]
    if not found:
        return "", ""
    name, at = found[-1]
    file = FILE_LINE.fullmatch(lines[at + 1]) if at + 1 < len(lines) else None
    try:
        return name, str(json.loads(file.group(1))) if file else ""
    except ValueError:
        return name, ""


def pages_file_of(root: Path, commit: str) -> str:
    """The pages file (from the root) that a commit with no changed file is for: see _commit_bundle. "" when it says
    none."""
    return _named_before(root, commit)[1]


def _pages_before(root: Path, rel: str) -> tuple[bool, bytes | None]:
    """(True, the pages file from before the newest commit: its bytes, or None when there was no file), or (False,
    None) when the repo does not have it any more, or when the commit names it for another file."""
    named, file = _named_before(root)
    if named and file != rel:
        return False, None
    if named == NO_FILE:
        return True, None
    if named and core.git(root, "rev-parse", "-q", "--verify", BEFORE_REF + named).stdout.strip() != named:
        return False, None
    before = _blob(root, named or f"HEAD^:{rel}")
    if before is None and not named:  # No such file in the commit before: this commit added it.
        return core.git(root, "ls-tree", "--name-only", "HEAD^", "--", rel).stdout.strip() == "", None
    return before is not None, before


def pages_commit(root: Path, ledger: Ledger) -> bool:
    """True when the newest commit is one that this part made (a new bundle, or the old one again), it changed the
    dashboards.tsx of the book and no other file, and the file from before can come back: then pages.undo does that."""
    from bookbot.edit.history import REGULAR, head_commit

    head, parents = head_commit(root)
    if head is None or parents != 1 or not head.subject.startswith((RESET, UPGRADE, UNDO)):
        return False
    path, rel = _bundle_path(ledger)
    # No file at all: an edit that was not committed went away, and the file is again the one of the commit before.
    mine = (all(m in REGULAR for m in head.modes[rel]) if head.files == [rel] else
            not head.files and _named_before(root)[1] == rel)
    return mine and path.is_file() and _pages_before(root, rel)[0]


def _undo(ledger: Ledger, inp: PagesIn) -> dict:
    root = ledger.root
    path, rel = _bundle_path(ledger)
    if core.git_top_problem(root) or not pages_commit(root, ledger):
        raise OpError("the last change is not a change of the standard pages. Nothing was changed")
    if rel in gitfiles.changed(root):
        raise OpError(f"{rel} has changes that are not committed. Commit or undo them first. Nothing was changed")
    if not inp.dry_run and not inp.commit:
        raise OpError("pages.undo needs commit: it takes a commit back with a new one")
    before = _pages_before(root, rel)[1]
    sentences = ["The pages that you had before come back, with the changes that were in them." if before is not None
                 else "The pages file goes away again: there was none before."]
    return _write_bundle(ledger, _pages_bytes(path), before, subject=f"{UNDO}: the pages from before",
                         sentences=sentences, what="put the pages from before back", dry_run=inp.dry_run)


def _run_pages(inp: PagesIn, purpose: str, work: Callable[[Ledger], dict]) -> dict:
    """A dry run with no lock, or a real run under the ledger lock."""
    books = load_books(inp.root)
    try:
        with nullcontext() if inp.dry_run else ledger_lock(books.root, purpose=purpose):
            return work(core.load_ledger(books, inp.book))
    except LedgerBusy as e:
        raise OpError(f"{e} Try again when it is done. Nothing was written") from None


@op("pages.reset", ResetIn, PagesOut, writes=True, confirm="PAGES", surfaces=("api",), registry=PAGE_OPS)
def pages_reset(inp: ResetIn) -> dict:
    """Use the standard pages of bookbot in place of the dashboards.tsx of the book. The custom pages stay."""
    return _run_pages(inp, "pages.reset", lambda ledger: _reset(ledger, inp))


@op("pages.undo", PagesIn, PagesOut, writes=True, confirm="UNDO", surfaces=("api",), registry=PAGE_OPS)
def pages_undo(inp: PagesIn) -> dict:
    """Take back the newest commit when it is a pages.reset or an upgrade of the pages: the old pages come back."""
    return _run_pages(inp, "pages.undo", lambda ledger: _undo(ledger, inp))
