"""Connectors: code that fetches lines from a bank or another service, for a step of the pipeline.

A connector has three parts. Only the first one uses the network.
  fetch       Ask the service for data. The result is a Snapshot: the raw responses, saved to a file that is not in
              git (STATE_DIR/raw/<step>/). A replay reads that file again, with no network.
  normalize   Pure. A Snapshot in, a Batch out: neutral records (ImportedTxn, BalanceObs) and alerts.
  posting     Shared code (bookbot.connectors.post): the Batch, the book and the rules give the ledger text.

A step names its connector in sources.yaml (`connector: simplefin`) and gives its settings in `options`. The name is
looked up in this order (load_connector):
  1. A bare name of a plugin of bookbot (simplefin, csv, ofx, qif; evm and prices when books.yaml lists them), unless
     books.yaml turns that plugin off.
  2. `<plugin>.<name>`: a connector in the manifest of a plugin (bookbot.plugins) that books.yaml turns on.
  3. A bare name in the entry point group `bookbot.connectors`: the older way for a package to add a connector. It
     still works; plugins.doctor says to publish a `bookbot.plugins` manifest in its place.
  4. A path "package.module:Class" (a connector of the repo). sources.yaml must belong to the current user.
The runner runs the step as a command, `python -m bookbot.connectors.run` (see run.py), so a connector step has the
same contract as any other step: the last output line is the JSON step report.

  class Example:
      name = "example"
      source = "example"            # The first part of each import-id: "example:<account ref>/<line id>".
      Options = PostingOptions      # Or a subclass with the settings of the service. extra="forbid".
      window_days = 14              # Optional: the days of a daily fetch when the step does not set window.days.
      def fetch(self, ctx: FetchContext) -> Snapshot: ...  # ctx.options holds the checked options.
      def normalize(self, snap: Snapshot, opts) -> Batch: ...

The import-id of a line is "<source>:<account ref>/<line id>". The account ref is the id of the account at the
service (ImportedTxn.account_ref). When a service gives an account a new id (a reconnect), the book records
`custom "<source>-remap" "<old ref>" "<new ref>"`, and the posting code treats the two refs as one account: an id that
the book has under the old ref is a known id under the new one (bookbot.connectors.post.Remaps).

A connector that reads files and needs no secret sets `needs_secret = False`. A line may suggest its other account in
`extra["to"]` (and say why in `extra["why"]`): the posting code uses it when no rule matches. A connector whose
records are not lines of an account (prices) gives `post_batch(batch, book, root, opts, *, writes, today, idx)`: the
step calls it in place of the shared posting (bookbot.connectors.run).
"""

from __future__ import annotations

import datetime as dt
import importlib
import json
import os
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from importlib import metadata
from pathlib import Path
from typing import Any, ClassVar, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from bookbot import bean

GROUP = "bookbot.connectors"  # The older entry point group (an alias): a plugin manifest is the way now.
ACCOUNT = bean.ACCOUNT  # The one account rule of bookbot (bookbot.bean): use fullmatch.
CURRENCY = re.compile(r"^[A-Z][A-Z0-9'._-]{0,22}[A-Z0-9]$")
META_KEY = re.compile(r"^[a-z][a-zA-Z0-9_-]*$")
RESERVED_EXTRA_META = frozenset({
    "import-id", "filename", "lineno", "rule", "raw-description", "transacted", "category",
})
# The `mappings` option: a relative POSIX path inside the repo to a .yaml or .yml file, each part plain (no "..", no
# hidden part, no drive, no backslash).
MAPPINGS_PATH = re.compile(r"^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.ya?ml$")


class ConnectorError(Exception):
    """A connector cannot do its work. The message says what to fix. It never holds a secret."""


# Records. They are plain data: a connector makes them, the posting code reads them.


@dataclass(frozen=True)
class ImportedTxn:
    """One line of a service, before a rule or a book sees it."""

    import_id: str  # "<source>:<id>". Unique in the whole ledger. Opaque.
    account_ref: str  # The id of the account at the service. The step options map it to a book account.
    date: dt.date  # The posted date (the bank statement date).
    amount: Decimal  # Positive: money into the account.
    currency: str
    narration: str  # The description of the service, cleaned.
    payee: str | None = None
    pending: bool = False
    transacted: dt.date | None = None  # The day of the purchase, when the service gives it.
    extra: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class BalanceObs:
    """A balance that the service reported. `amount` is the balance at the start of `on` (the day after the balance
    date): the lines of the balance day that posted after the balance time are added, because a Beancount balance
    entry counts every line of the days before it."""

    account_ref: str
    on: dt.date
    amount: Decimal
    currency: str
    reported_at: dt.datetime | None = None


@dataclass(frozen=True)
class AccountInfo:
    """One account of the service, for the accounts list and the status."""

    id: str
    name: str
    connection: str
    currency: str
    balance: str
    balance_date: str
    mapped: str = ""  # The book account, or "".


@dataclass
class Batch:
    """The result of normalize."""

    txns: list[ImportedTxn] = field(default_factory=list)
    balances: list[BalanceObs] = field(default_factory=list)
    accounts: list[AccountInfo] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)  # Every import-id in the responses (posted lines), mapped or not.
    window_start: dt.date | None = None  # The first day that the responses cover.
    skipped: bool = False  # True: the fetch got no data (a refused request, a used budget).
    counts: dict[str, int] = field(default_factory=dict)


@dataclass
class Snapshot:
    """The raw result of a fetch. Saved as JSON, mode 0600, not in git. It holds no credential."""

    connector: str
    step: str
    fetched_at: str  # ISO time.
    start: str  # The first day asked for, YYYY-MM-DD.
    days: int
    responses: list[dict] = field(default_factory=list)  # {"what", "params", "status", "body"}
    alerts: list[str] = field(default_factory=list)
    skipped: bool = False

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=1, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> Snapshot:
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ConnectorError("the snapshot is not a JSON object")
        try:
            return cls(**{k: data[k] for k in ("connector", "step", "fetched_at", "start", "days")},
                       responses=list(data.get("responses") or []), alerts=list(data.get("alerts") or []),
                       skipped=bool(data.get("skipped")))
        except (KeyError, TypeError) as e:
            raise ConnectorError(f"the snapshot is not one of bookbot: {e}") from None


@dataclass
class FetchContext:
    """What fetch gets. `secret` is a function, so that a replay never reads the secret."""

    step: str
    root: Path
    days: int
    today: dt.date
    state_dir: Path  # STATE_DIR of the pipeline, from the repo root.
    secret: Callable[[], str]
    options: Any = None  # The checked Options of the connector.
    now: dt.datetime | None = None


# Options. Each connector has an Options model. PostingOptions has the settings of the shared posting code.


class AccountMap(BaseModel):
    """How one account of the service goes into the book."""

    model_config = ConfigDict(extra="forbid")
    account: str
    invert: bool = False  # True: change the sign of each amount and balance.
    currency: str = ""  # The currency to use when the service gives none, or a URL (a custom currency).
    balances: bool = True  # False: never write a balance entry for this account.

    @field_validator("account")
    @classmethod
    def _account(cls, v: str) -> str:
        if not ACCOUNT.fullmatch(v):
            raise ValueError(f"{v!r} is not a Beancount account name")
        return v

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        if v and not CURRENCY.match(v):
            raise ValueError(f"{v!r} is not a Beancount currency")
        return v


class KnownId(BaseModel):
    """Ids that an older importer wrote: an entry of the book with the metadata `meta` counts as a line that is booked.

    form is the shape of the value, with {line} for the id of the line at the service and, if the value has it,
    {account} for the account id. "sfin:{line}": the value sfin:TRN-1 is the line TRN-1 of any account of the step
    (an import-id <source>:<any account>/TRN-1). "{account}/{line}": the line of that account only."""

    model_config = ConfigDict(extra="forbid")
    meta: str
    form: str = "{line}"

    @field_validator("meta")
    @classmethod
    def _meta(cls, v: str) -> str:
        if not META_KEY.match(v):
            raise ValueError(f"{v!r} is not a Beancount metadata key (a lower-case letter, then letters, digits, - or _)")
        return v

    @field_validator("form")
    @classmethod
    def _form(cls, v: str) -> str:
        rest = v.replace("{line}", "").replace("{account}", "")
        if v.count("{line}") != 1 or v.count("{account}") > 1 or "{" in rest or "}" in rest:
            raise ValueError(f"{v!r}: a form has {{line}} one time, {{account}} at most one time, and no other {{ }}")
        return v

    def pattern(self) -> re.Pattern:
        parts = re.split(r"(\{line\}|\{account\})", self.form)
        return re.compile("".join("(?P<line>.+)" if p == "{line}" else "(?P<account>[^/]+)" if p == "{account}"
                                  else re.escape(p) for p in parts))


class PostingOptions(BaseModel):
    """The settings of the shared posting code (bookbot.connectors.post)."""

    model_config = ConfigDict(extra="forbid")
    book: str = ""  # The book. Empty: the book of the sources that the step feeds (there must be one).
    out: str  # The generated file, from the repo root. "{year}" becomes the year of the entry.
    pending: Literal["skip", "file"] = "skip"  # file: write pending lines as notes to pending_out.
    pending_out: str = ""
    balances: Literal["verify", "observe", "off"] = "verify"
    balance_every_days: int = Field(default=7, ge=1)  # At most one balance entry for an account in this many days.
    accounts: dict[str, AccountMap] = Field(default_factory=dict)  # Account id at the service -> book account.
    ignore_accounts: list[str] = Field(default_factory=list)  # Account ids to leave out, with no alert.
    rules: str = ""  # A rule file (YAML, section `rules`), from the repo root. Empty: no rules.
    unmatched_out: str = "Expenses:Uncategorized"  # The other account of money out that no rule matches.
    unmatched_in: str = "Income:Uncategorized"  # The other account of money in that no rule matches.
    # A new id with the same account, amount and text within this many days of a line whose id is gone from the
    # response: a possible duplicate.
    rotation_days: int = Field(default=3, ge=0)
    timezone: str = ""  # The time zone of the dates (IANA name). Empty: the time zone of this machine.
    known_ids: list[KnownId] = Field(default_factory=list)  # Ids that an older importer wrote (KnownId).
    # A data-only mappings file (bookbot.connectors.mappings), from the repo root: its entry for this step adds to
    # `accounts`, `categories` (csv) and `ignore_accounts`. Empty: none.
    mappings: str = ""
    # Metadata keys from ImportedTxn.extra to render safely onto posted Beancount transactions.
    extra_meta: list[str] = Field(default_factory=list)

    @field_validator("extra_meta")
    @classmethod
    def _extra_meta(cls, v: list[str]) -> list[str]:
        for key in v:
            if not isinstance(key, str) or not META_KEY.fullmatch(key):
                raise ValueError(f"{key!r} is not a Beancount metadata key (a lower-case letter, then letters, "
                                 "digits, - or _)")
            if key in RESERVED_EXTRA_META:
                raise ValueError(f"{key!r} is reserved and cannot be listed in extra_meta")
        return list(dict.fromkeys(v))

    @field_validator("unmatched_out", "unmatched_in")
    @classmethod
    def _account(cls, v: str) -> str:
        if not ACCOUNT.fullmatch(v):
            raise ValueError(f"{v!r} is not a Beancount account name")
        return v

    @field_validator("mappings")
    @classmethod
    def _mappings(cls, v: str) -> str:
        if v and (not MAPPINGS_PATH.fullmatch(v) or ".." in v.split("/")):
            raise ValueError("`mappings` is a .yaml path inside the repo, from its root (for example "
                             "books/personal/rules/mappings.yaml)")
        return v

    @field_validator("out")
    @classmethod
    def _out(cls, v: str) -> str:
        if not v.endswith(".beancount") or v.startswith("/") or ".." in Path(v).parts:
            raise ValueError("`out` is a .beancount path inside the repo")
        return v


class Connector(Protocol):
    name: ClassVar[str]
    source: ClassVar[str]
    Options: ClassVar[type[BaseModel]]

    def fetch(self, ctx: FetchContext) -> Snapshot: ...  # ctx.options holds the checked options.

    def normalize(self, snap: Snapshot, opts: Any) -> Batch: ...


# Lookup.


def alias_connectors() -> dict[str, tuple[str, str]]:
    """Name -> ("module:Class", package) of the entry point group bookbot.connectors. Broken metadata: none."""
    try:
        return {ep.name: (ep.value, ep.dist.metadata["Name"] if ep.dist else "?")
                for ep in metadata.entry_points(group=GROUP)}
    except Exception:  # noqa: BLE001  Broken metadata of another package: no alias connectors.
        return {}


def names(root: Path | str | None = None) -> list[str]:
    """The names of the connectors that a step can use: those of bookbot, of the plugins that books.yaml of root turns
    on, and of the older group bookbot.connectors."""
    from bookbot import plugins

    out = set(alias_connectors())
    try:
        cat = plugins.current(root)
    except Exception:  # noqa: BLE001  A list for a message: a bad books.yaml shows elsewhere.
        cat = None
    if cat is None:
        out |= {c for b in plugins.BUILTIN if b not in plugins.BUILTIN_OFF for c in plugins._builtin_connectors(b)}
    for state in cat.states.values() if cat else ():
        if state.status in ("ok", "partial"):
            out |= set(state.connectors)
    return sorted(out)


def _target(name: str, root: Path | None) -> str:
    from bookbot import plugins
    from bookbot.config import CONFIG_NAME, check_owner_file

    if ":" in name:  # A connector of the repo. sources.yaml names code to import: it must be the user's own.
        if root is not None and (root / "sources.yaml").is_file():
            check_owner_file(root / "sources.yaml")
        return name
    builtin = plugins.builtin_connectors()
    if "." in name or name in builtin:
        try:
            return plugins.current(root).connector(name)
        except LookupError as e:
            raise ConnectorError(str(e)) from None
        except FileNotFoundError:
            if name in builtin and not set(plugins.BUILTIN_OFF) & {p for p in plugins.BUILTIN
                                                                   if name in plugins._builtin_connectors(p)}:
                return builtin[name]  # No books.yaml: the plugins of bookbot are on (not those of BUILTIN_OFF).
            raise ConnectorError(f"connector {name!r} is of a plugin, and no {CONFIG_NAME} turns it on") from None
    alias = alias_connectors().get(name)
    if alias:
        return alias[0]
    raise ConnectorError(f"no connector {name!r}. Connectors: {', '.join(names(root)) or 'none'}. A connector of a "
                         "plugin is <plugin>.<name>; a connector of the repo is a path package.module:Class")


def load_connector(name: str, root: Path | str | None = None) -> type[Connector]:
    """The connector class for a name (see the lookup order at the top), for the repo at root (default: the repo of
    the current folder)."""
    target = _target(name, Path(root) if root else None)
    module, _, attr = target.partition(":")
    try:
        cls = getattr(importlib.import_module(module), attr)
    except (ImportError, AttributeError) as e:
        raise ConnectorError(f"connector {name!r}: cannot load {target}: {e}") from None
    for need in ("Options", "fetch", "normalize", "source"):
        if not hasattr(cls, need):
            raise ConnectorError(f"connector {name!r}: {target} has no `{need}`")
    return cls


def check_options(name: str, options: dict, root: Path | str | None = None, step: str = "") -> BaseModel:
    """The options of a step, checked by the Options model of its connector. With the step id and the root, the
    entry of the step in its `mappings` file (if the options name one and it exists) is merged in
    (bookbot.connectors.mappings.merged): the inline options win."""
    cls = load_connector(name, root)
    try:
        opts = cls.Options.model_validate(options or {})
    except ValidationError as e:
        raise ConnectorError(f"connector {name}: bad options: " + "; ".join(
            f"{'.'.join(map(str, err['loc'])) or 'options'}: {err['msg']}" for err in e.errors())) from None
    if (step and root is not None and isinstance(opts, PostingOptions)
            and issubclass(cls.Options, PostingOptions) and opts.mappings):
        from bookbot.connectors.mappings import merged

        opts = merged(cls.Options, opts, step, Path(root))
    return opts


# Small shared helpers.

# Unicode categories. An invisible character goes: a format character (zero-width, bidirectional, soft hyphen), a lone
# surrogate, a private-use character. A line break or a control character becomes a space.
_INVISIBLE = frozenset({"Cf", "Cs", "Co"})
_BREAK = frozenset({"Cc", "Zl", "Zp"})
MAX_DIGITS = 15  # Digits before the point of an amount. More is not a real amount (and Beancount rounds it).


def amount_of(value: object) -> Decimal:
    """An amount of a service ("12.34", 12.34, "1E-7"). Raise ValueError for text that is not a number, for NaN and
    Infinity, and for more than MAX_DIGITS digits before the point."""
    try:
        n = Decimal(str(value).strip())
    except (ArithmeticError, ValueError):
        raise ValueError("not a number") from None
    if not n.is_finite():
        raise ValueError("not a finite number")
    if n and n.adjusted() >= MAX_DIGITS:
        raise ValueError("too big")
    return n


def clean_text(value: object, limit: int = 200) -> str:
    """Text of a service to show, safe for one Beancount string: no control character and no invisible one, one space
    between words, at most `limit` characters. Cleaning it again changes nothing. The text is still untrusted: it is
    data for a rule, never an instruction."""
    text = str(value or "")
    if not text.isprintable():  # The fast path: most texts have none of these characters.
        kinds = ((c, unicodedata.category(c)) for c in text)
        text = "".join(" " if kind in _BREAK else c for c, kind in kinds if kind not in _INVISIBLE)
    return " ".join(text.split())[:limit].rstrip()


def write_private(path: Path, text: str) -> None:
    """Write a new file with mode 0600, in a folder with mode 0700. The file must not exist."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
