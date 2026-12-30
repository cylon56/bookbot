"""Data mappings: which book account each bank or export account goes to, which account each category of an export
goes to, and which accounts to skip. A closed, data-only file that the owner (or an agent, with the owner's word)
edits with mapping.set, apart from the step config of sources.yaml.

  bookbot mapping.list                                                          the mappings of each connector step
  bookbot mapping.set --json '{"step": "card", "categories": {"Groceries": "Expenses:Food:Groceries"}}'  (a dry run)

The file (for example books/personal/rules/mappings.yaml):

  steps:
    card:                                   # the id of a step of sources.yaml
      accounts:
        "Example Checking": Assets:Bank:Checking      # or {account: Assets:Bank:Checking}
      categories:                                     # steps whose connector reads a category (csv, qif)
        Groceries: Expenses:Food:Groceries
        Credit Card Payment: Assets:Transfers:Card-Payments   # a transfer (Assets:Transfers:...)
        ATM Withdrawal: Assets:Cash                            # or cash; never another bank or card account
      ignore_accounts: ["Old Savings"]

Nothing else: every model forbids unknown keys, so a mappings file cannot name a command, a file, a connector, a
secret, a URL, a rule file or a date (run, files, out, connector, secret, url, rules, since, ...). Those stay in
sources.yaml, which only a person changes by review. A step reads the file when its options name it
(`mappings: books/personal/rules/mappings.yaml`, a path inside the repo); its inline `accounts`, `categories` and
`ignore_accounts` win over the file (merged). mapping.set writes only a mappings file in `<ledger_dir>/rules/` of a
book: a data file, so changes.undo can undo it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from bookbot.connectors import MAPPINGS_PATH, ConnectorError, PostingOptions
from bookbot.edit import core
from bookbot.edit.core import (
    BOOK_HELP,
    CATEGORY,
    COMMIT_HELP,
    DRY_HELP,
    FUNDING,
    ROOT_HELP,
    UNCATEGORIZED,
    Ledger,
    Plan,
)
from bookbot.ops import OpError, op

STEP_ID = r"^[a-z0-9][a-z0-9_-]{0,60}$"
LABEL_MAX = 120
DEFAULT_NAME = "mappings.yaml"
HEADER = ("# Data mappings of the connector steps (bookbot mapping.set writes this file; see docs/connectors.md\n"
          "# of bookbot). Data only: accounts, categories and accounts to skip, by step id. bookbot rewrites this\n"
          "# file in a fixed form, so a comment here does not stay.\n")


def _label(value, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"a {what} is text, not {type(value).__name__} {value!r}: put it in quotes")
    try:
        text = core.clean_text(value, what, required=True, limit=LABEL_MAX)
    except OpError as e:
        raise ValueError(str(e)) from None
    if "<<<" in text or ">>>" in text:
        raise ValueError(f"a {what} may not hold <<< or >>> (they mark the preview in the confirmation question)")
    return text


def q(text: str) -> str:
    """A label in a preview line: in JSON quotes, so it reads as data."""
    return json.dumps(text, ensure_ascii=False)


def funding_account(v) -> str:
    if not isinstance(v, str) or not core.ACCOUNT.fullmatch(v) or not v.startswith(FUNDING):
        raise ValueError(f"{str(v)[:80]!r} is not an Assets or Liabilities account name (for example "
                         "Assets:Bank:Checking)")
    return v


def category_account(v) -> str:
    """The target of a category of an export: the same set as review.decide. An Expenses or Income account, or a
    transfer: Assets:Transfers:... (a card payment) or Assets:Cash (an ATM withdrawal). Never another bank, card or
    equity account (a category could then book a line to its own bank side)."""
    if (not isinstance(v, str) or not core.ACCOUNT.fullmatch(v)
            or not (v.startswith(CATEGORY) or core.is_transfer_target(v))):
        raise ValueError(f"{str(v)[:80]!r} is not a category (an Expenses or Income account) or a transfer account "
                         "(Assets:Transfers:..., or Assets:Cash). For example Expenses:Food:Groceries, or "
                         "Assets:Transfers:Card-Payments for a card payment")
    if UNCATEGORIZED.match(v):
        raise ValueError(f"{v} is the account of lines that wait: map the category to a real category")
    return v


class AccountTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str

    @field_validator("account", mode="before")
    @classmethod
    def _account(cls, v):
        return funding_account(v)


class StepMappings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accounts: dict[str, AccountTarget] = Field(default_factory=dict, max_length=200)
    categories: dict[str, str] = Field(default_factory=dict, max_length=500)
    ignore_accounts: list[str] = Field(default_factory=list, max_length=200)

    @field_validator("accounts", mode="before")
    @classmethod
    def _accounts(cls, v):
        if not isinstance(v, dict):
            return v
        out = {}
        for label, target in v.items():
            out[_label(label, "bank account label")] = {"account": target} if isinstance(target, str) else target
        return out

    @field_validator("categories", mode="before")
    @classmethod
    def _categories(cls, v):
        if not isinstance(v, dict):
            return v
        out, seen = {}, set()
        for label, target in v.items():
            name = _label(label, "category label")
            if name.casefold() in seen:
                raise ValueError(f"the category {name!r} is in the list twice (case does not count)")
            seen.add(name.casefold())
            out[name] = category_account(target)
        return out

    @field_validator("ignore_accounts", mode="before")
    @classmethod
    def _ignore(cls, v):
        if not isinstance(v, list):
            return v
        out = [_label(x, "bank account label") for x in v]
        if len(set(out)) != len(out):
            raise ValueError("an account is in ignore_accounts twice")
        return out

    @model_validator(mode="after")
    def _apart(self):
        both = sorted(set(self.accounts) & set(self.ignore_accounts))
        if both:
            raise ValueError(f"{both[0]!r} is mapped and ignored: give one of the two")
        return self

    def empty(self) -> bool:
        return not (self.accounts or self.categories or self.ignore_accounts)


class MappingsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: dict[str, StepMappings] = Field(default_factory=dict, max_length=100)

    @field_validator("steps", mode="before")
    @classmethod
    def _steps(cls, v):
        if isinstance(v, dict):
            for key in v:
                if not isinstance(key, str) or not re.fullmatch(STEP_ID, key):
                    raise ValueError(f"{str(key)[:60]!r} is not a step id (lowercase letters, digits, '_' and '-')")
        return v


def errors_of(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, err['loc'])) or 'file'}: {err['msg']}".replace("Value error, ", "")
                     for err in e.errors()[:5])


def parse(text: str, where: str) -> MappingsFile:
    """The mappings of a file text. ValueError that names the file and the problems."""
    try:
        raw = yaml.safe_load(text) if text.strip() else {}
    except yaml.YAMLError as e:
        raise ValueError(f"{where} is not valid YAML: {' '.join(str(e).split())[:200]}") from None
    raw = {} if raw is None else raw
    if not isinstance(raw, dict):
        raise ValueError(f"{where} must be a mapping with a `steps` key")
    try:
        return MappingsFile.model_validate(raw)
    except ValidationError as e:
        raise ValueError(f"{where} is not a valid mappings file (data only: accounts, categories, "
                         f"ignore_accounts by step): {errors_of(e)}") from None


def render(doc: MappingsFile) -> str:
    """The text of a mappings file: the same text for the same mappings (steps and labels sorted)."""
    steps = {}
    for sid in sorted(doc.steps):
        m = doc.steps[sid]
        if m.empty():
            continue
        entry: dict = {}
        if m.accounts:
            entry["accounts"] = {k: m.accounts[k].account for k in sorted(m.accounts)}
        if m.categories:
            entry["categories"] = {k: m.categories[k] for k in sorted(m.categories, key=str.casefold)}
        if m.ignore_accounts:
            entry["ignore_accounts"] = sorted(m.ignore_accounts)
        steps[sid] = entry
    return HEADER + yaml.safe_dump({"steps": steps}, sort_keys=False, allow_unicode=True, width=120,
                                   default_flow_style=False)


def resolve(root: Path, rel: str) -> Path:
    """The path of a mappings file, checked: a plain relative path whose real place is inside the repo."""
    if not MAPPINGS_PATH.fullmatch(rel or "") or ".." in rel.split("/"):
        raise ValueError(f"the mappings file {rel!r} is not a .yaml path inside the repo")
    root = Path(root).resolve()
    path = root / rel
    if not path.resolve().is_relative_to(root):
        raise ValueError(f"the mappings file {rel} is outside the repo (a link): refused")
    return path


def merge_entry(cls: type[PostingOptions], opts: PostingOptions, step: str, entry: StepMappings) -> PostingOptions:
    """The options with the entry of the mappings file added. The inline options win: an account or a category
    (case does not count) that the options map keeps its inline target; the ignore lists are joined."""
    from bookbot.connectors import AccountMap

    accounts = {k: AccountMap(account=v.account) for k, v in entry.accounts.items()
                if k not in opts.accounts and k not in opts.ignore_accounts}
    ignore = [*opts.ignore_accounts, *(x for x in entry.ignore_accounts
                                       if x not in opts.ignore_accounts and x not in opts.accounts)]
    update = {"accounts": {**accounts, **opts.accounts}, "ignore_accounts": ignore}
    if entry.categories:
        if "categories" not in cls.model_fields:
            raise ConnectorError(f"step {step}: its connector reads no category column, so the `categories` of its "
                                 f"entry in {opts.mappings} cannot apply. Remove them")
        inline = getattr(opts, "categories", {}) or {}
        have = {k.casefold() for k in inline}
        update["categories"] = {**{k: v for k, v in entry.categories.items() if k.casefold() not in have}, **inline}
    return opts.model_copy(update=update)


def merged(cls: type[PostingOptions], opts: PostingOptions, step: str, root: Path) -> PostingOptions:
    """The options of a step with the entry of its mappings file (opts.mappings) merged in. No file, or no entry for
    the step: the options as they are. A file that is not valid, or a path outside the repo: ConnectorError."""
    try:
        path = resolve(root, opts.mappings)
        if not path.is_file():
            return opts
        doc = parse(path.read_text(encoding="utf-8"), opts.mappings)
    except (ValueError, OSError) as e:
        raise ConnectorError(f"step {step}: {e}") from None
    entry = doc.steps.get(step)
    return opts if entry is None else merge_entry(cls, opts, step, entry)


# The steps of sources.yaml


def _steps(root: Path) -> tuple[list, str]:
    """(the connector steps of sources.yaml, a warning). No sources.yaml: ([], why)."""
    from bookbot.pipeline.sources import SOURCES_NAME, load_pipeline

    path = root / SOURCES_NAME
    if not path.is_file():
        return [], f"there is no {SOURCES_NAME}, so no step reads a mappings file yet"
    try:
        steps = load_pipeline(path).steps
    except (ValueError, OSError) as e:
        raise OpError(f"cannot read {SOURCES_NAME}: {' '.join(str(e).split())[:300]}") from None
    return [s for s in steps if s.connector], ""


def step_book(root: Path, sid: str) -> str:
    """The book that a step of sources.yaml posts into: `book` of its options, or the one book of the sources that it
    feeds. "" when there is no such step or no one book."""
    from bookbot.pipeline.sources import SOURCES_NAME, load_pipeline

    path = Path(root) / SOURCES_NAME
    if not path.is_file():
        return ""
    try:
        pipeline = load_pipeline(path)
    except (ValueError, OSError):
        return ""
    step = next((s for s in pipeline.steps if s.id == sid and s.connector), None)
    if step is None:
        return ""
    book = str((step.options or {}).get("book") or "")
    if book:
        return book
    found = set()
    for f in step.feeds:
        try:
            found.add(pipeline.source(f).book)
        except (KeyError, ValueError):
            continue
    return found.pop() if len(found) == 1 else ""


def _inline(step) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """The inline accounts, categories and ignore_accounts of a step of sources.yaml, as plain data."""
    o = step.options or {}
    accounts = {}
    for k, v in (o.get("accounts") or {}).items():
        target = v.get("account") if isinstance(v, dict) else v
        accounts[str(k)] = str(target)
    cats = {str(k): str(v) for k, v in (o.get("categories") or {}).items()}
    return accounts, cats, [str(x) for x in o.get("ignore_accounts") or []]


# mapping.list


class ListIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str | None = Field(default=None, description=ROOT_HELP)


class StepMapping(BaseModel):
    step: str
    connector: str
    mappings_file: str = ""  # The `mappings` option of the step; empty: it reads no mappings file.
    file_exists: bool = False
    accounts: dict[str, str] = Field(default_factory=dict)  # Inline (sources.yaml): label -> account.
    categories: dict[str, str] = Field(default_factory=dict)
    ignore_accounts: list[str] = Field(default_factory=list)
    file_accounts: dict[str, str] = Field(default_factory=dict)  # From the mappings file (editable: mapping.set).
    file_categories: dict[str, str] = Field(default_factory=dict)
    file_ignore_accounts: list[str] = Field(default_factory=list)


class ListOut(BaseModel):
    ok: bool
    mappings: list[StepMapping]
    files: list[str] = Field(default_factory=list)  # The mappings files that a step names.
    summary: str
    warnings: list[str] = Field(default_factory=list)


@op("mapping.list", ListIn, ListOut, ui="Mappings", surfaces=("cli", "mcp", "api", "ui"))
def mapping_list(inp: ListIn) -> ListOut:
    """List the data mappings of each connector step: bank accounts, categories and skipped accounts, from
    sources.yaml (inline) and from its mappings file (which mapping.set edits)."""
    books = core.load_books(inp.root)
    root = books.root.resolve()
    steps, warning = _steps(root)
    warnings = [warning] if warning else []
    out, files, docs = [], [], {}
    for s in steps:
        accounts, cats, ignore = _inline(s)
        item = StepMapping(step=s.id, connector=s.connector, accounts=accounts, categories=cats,
                           ignore_accounts=ignore)
        rel = str((s.options or {}).get("mappings") or "")
        if rel:
            item.mappings_file = rel
            try:
                path = resolve(root, rel)
                item.file_exists = path.is_file()
                if rel not in docs:
                    docs[rel] = parse(path.read_text(encoding="utf-8"), rel) if item.file_exists else MappingsFile()
            except (ValueError, OSError) as e:
                warnings.append(f"step {s.id}: {e}")
                docs[rel] = MappingsFile()
            entry = docs[rel].steps.get(s.id)
            if entry is not None:
                item.file_accounts = {k: v.account for k, v in entry.accounts.items()}
                item.file_categories = dict(entry.categories)
                item.file_ignore_accounts = list(entry.ignore_accounts)
            if rel not in files:
                files.append(rel)
        out.append(item)
    known = {s.id for s in steps}
    for rel, doc in docs.items():
        for sid in sorted(set(doc.steps) - known):
            warnings.append(f"{rel} has mappings for the step {sid}, which is not a connector step of sources.yaml: "
                            "they do nothing")
    pointed = sum(1 for x in out if x.mappings_file)
    summary = (f"{len(out)} connector step{'s' if len(out) != 1 else ''}; {pointed} read{'s' if pointed == 1 else ''} "
               "a mappings file." if out else "No connector step yet.")
    return ListOut(ok=True, mappings=out, files=files, summary=summary, warnings=warnings)


# mapping.set


class SetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field(default="", description=BOOK_HELP)
    step: str = Field(description="the id of the connector step of sources.yaml", pattern=STEP_ID)
    accounts: dict[str, str] = Field(default_factory=dict, description="bank or export account label -> an open "
                                     "Assets or Liabilities account of the book; an empty value removes the mapping")
    categories: dict[str, str] = Field(default_factory=dict, description="category label of the export -> an open "
                                       "Expenses or Income account, or a transfer account (Assets:Transfers:..., "
                                       "Assets:Cash); never another bank, card or equity account. An empty value "
                                       "removes the mapping (steps that read a category: csv, qif)")
    ignore_accounts: list[str] | None = Field(default=None, description="bank or export account labels to skip")
    unignore_accounts: list[str] | None = Field(default=None, description="labels to take off the skip list")
    commit: bool = Field(default=False, description=COMMIT_HELP)
    dry_run: bool = Field(default=True, description=DRY_HELP)
    root: str | None = Field(default=None, description=ROOT_HELP)


class SetOut(core.WriteOut):
    step: str = ""
    mappings_file: str = ""


def _open(ledger: Ledger, account: str, label: str, what: str) -> None:
    why = ledger.inactive(account, core.today())
    if why:
        raise OpError(f"{what} {label!r}: {why}. Open it first with accounts.add")


def _label_of(value, what: str) -> str:
    try:
        return _label(value, what)
    except ValueError as e:
        raise OpError(str(e)) from None


def _set_plan(ledger: Ledger, inp: SetIn) -> Plan:
    from bookbot.connectors import load_connector

    if ledger.errors:
        raise OpError(f"the book {ledger.book.id} has {len(ledger.errors)} load errors. Fix them first (bookbot "
                      "check.all)")
    root = ledger.root
    sid = inp.step
    steps, warning = _steps(root)
    warnings = [warning] if warning else []
    step = None
    if steps or not warning:
        step = next((s for s in steps if s.id == sid), None)
        if step is None:
            raise OpError(f"no connector step {sid!r} in sources.yaml (the connector steps: "
                          f"{', '.join(s.id for s in steps) or 'none'}). Nothing was written")
    if step is not None:
        owner = step_book(root, sid)
        if owner and owner != ledger.book.id:
            raise OpError(f"the step {sid} posts into the book {owner}, not {ledger.book.id}: give book {owner}. "
                          "Nothing was written")
    default = ledger.book.ledger_path / "rules" / DEFAULT_NAME
    rel = str((step.options or {}).get("mappings") or "") if step else ""
    try:
        path = resolve(root, rel) if rel else default
    except ValueError as e:
        raise OpError(str(e)) from None
    if path.resolve().parent != (ledger.book.ledger_path / "rules").resolve() or path.is_symlink():
        raise OpError(f"mapping.set writes a mappings file in {core.rel_path(root, ledger.book.ledger_path)}/rules/ "
                      f"of the book {ledger.book.id} only (a data file), not {core.rel_path(root, path)}. Change the "
                      "`mappings` option of the step by review, or give the book of the step")
    target = core.rel_path(root, path)
    if step is not None and not rel:
        warnings.append(f"the step {sid} does not read {target} yet: these mappings do nothing until its options in "
                        f"sources.yaml name it (`mappings: {target}`), a change by review")
    inline_accounts, inline_cats, inline_ignore = _inline(step) if step else ({}, {}, [])
    has_categories = True
    if step is not None:
        try:
            has_categories = "categories" in load_connector(step.connector, root).Options.model_fields
        except ConnectorError:
            has_categories = False
    try:
        doc = parse(core.read_exact(path), target) if path.exists() else MappingsFile()
    except ValueError as e:
        raise OpError(f"{e}. Fix it by hand first. Nothing was written") from None
    entry = doc.steps.get(sid, StepMappings())
    # Label -> account text. Any: StepMappings reads a plain account text as an AccountTarget (a before-validator).
    accounts: dict[str, Any] = {k: v.account for k, v in entry.accounts.items()}
    cats = dict(entry.categories)
    ignore = list(entry.ignore_accounts)
    previews: list[str] = []
    for raw in inp.unignore_accounts or []:
        label = _label_of(raw, "bank account label")
        if label in ignore:
            ignore.remove(label)
            previews.append(f"Stop ignoring account: {q(label)}")
        elif label in inline_ignore:
            raise OpError(f"{label!r} is skipped by the step options in sources.yaml: change it there by review")
        else:
            warnings.append(f"{label!r} is not on the skip list of {target}")
    for raw in inp.ignore_accounts or []:
        label = _label_of(raw, "bank account label")
        if label in ignore or label in inline_ignore:
            warnings.append(f"{label!r} is skipped already")
            continue
        ignore.append(label)
        previews.append(f"Ignore account: {q(label)}")
    for raw, account in inp.accounts.items():
        label = _label_of(raw, "bank account label")
        if label in inline_accounts:
            raise OpError(f"the step options in sources.yaml map the account {label!r} already (to "
                          f"{inline_accounts[label]}), and they win: change it there by review")
        account = str(account).strip()
        if not account:
            if label in accounts:
                previews.append(f"Remove account {q(label)} (was {accounts.pop(label)})")
            else:
                warnings.append(f"{label!r} has no account mapping in {target}")
            continue
        try:
            funding_account(account)
        except ValueError as e:
            raise OpError(f"account {label!r}: {e}") from None
        _open(ledger, account, label, "account")
        was = accounts.get(label)
        if was == account:
            warnings.append(f"{label!r} goes to {account} already")
            continue
        accounts[label] = account
        previews.append(f"Account {q(label)} -> {account}" + (f" (was {was})" if was else ""))
    for raw, account in inp.categories.items():
        label = _label_of(raw, "category label")
        if step is not None and not has_categories:  # No step: has_categories is True.
            raise OpError(f"the step {sid} uses the {step.connector} connector, which reads no category column: "
                          "categories do not apply")
        if label.casefold() in {k.casefold() for k in inline_cats}:
            raise OpError(f"the step options in sources.yaml map the category {label!r} already, and they win: "
                          "change it there by review")
        key = next((k for k in cats if k.casefold() == label.casefold()), None)
        account = str(account).strip()
        if not account:
            if key is not None:
                previews.append(f"Remove category {q(key)} (was {cats.pop(key)})")
            else:
                warnings.append(f"{label!r} has no category mapping in {target}")
            continue
        try:
            category_account(account)
        except ValueError as e:
            raise OpError(f"category {label!r}: {e}") from None
        _open(ledger, account, label, "category")
        own = sorted({*inline_accounts.values(), *accounts.values()})
        if account in own:
            raise OpError(f"category {label!r}: {account} is a bank or card account of the step {sid} itself, so a "
                          "line would be booked to its own account. Choose a category or another transfer account. "
                          "Nothing was written")
        was = cats.pop(key) if key is not None else None
        if was == account and key == label:
            cats[label] = account
            warnings.append(f"{label!r} goes to {account} already")
            continue
        cats[label] = account
        previews.append(f"Category {q(label)} -> {account}" + (f" (was {was})" if was else ""))
    if not previews:
        raise OpError("nothing to change: give accounts, categories, ignore_accounts or unignore_accounts that "
                      "change the mappings. Nothing was written")
    clash = sorted((set(accounts) | set(inline_accounts)) & (set(ignore) | set(inline_ignore)))
    if clash:
        raise OpError(f"{clash[0]!r} would be mapped and ignored: unignore it (unignore_accounts) or remove its "
                      "mapping in the same call. Nothing was written")
    ignore.sort()  # As render() writes them: the file must read back as this entry.
    try:
        new_entry = StepMappings(accounts=accounts, categories=cats, ignore_accounts=ignore)
        steps_after = {**doc.steps, sid: new_entry}
        if new_entry.empty():
            steps_after.pop(sid)
        new_doc = MappingsFile(steps=steps_after)
    except ValidationError as e:
        raise OpError(f"the mappings are not valid: {errors_of(e)}. Nothing was written") from None
    new_text = render(new_doc)

    def validate() -> list[str]:
        try:
            back = parse(new_text, target)
        except ValueError as e:
            return [str(e)]
        if render(back) != new_text or back.steps.get(sid, StepMappings()) != (
                new_entry if not new_entry.empty() else StepMappings()):
            return [f"the new {target} does not read back as the mappings"]
        if step is not None:
            try:
                cls = load_connector(step.connector, root).Options
                opts = cls.model_validate(step.options or {})
                if not issubclass(cls, PostingOptions) or not isinstance(opts, PostingOptions):
                    return [f"the step {sid} ({step.connector}) does not use data mappings"]
                merge_entry(cls, opts, sid, back.steps.get(sid, StepMappings()))
            except (ConnectorError, ValidationError, ValueError) as e:
                return [f"the step {sid} cannot use the new mappings: {' '.join(str(e).split())[:200]}"]
        return []

    return Plan(changes={path: new_text}, head=f"update data mappings in {target}",
                done=f"updated the data mappings of the step {sid} in {target}", previews=previews,
                message=f"bookbot mapping.set: step {sid}\n\n" + "\n".join(previews), validate=validate,
                warnings=warnings, extra={"step": sid, "mappings_file": target})


@op("mapping.set", SetIn, SetOut, writes=True, confirm="MAPPING", surfaces=("cli", "mcp", "api"))
def mapping_set(inp: SetIn) -> dict:
    """Map bank or export accounts and categories of a connector step to accounts of the book, or skip accounts.

    It writes the data-only mappings file of the step (in <ledger_dir>/rules/), never sources.yaml. Every target must
    be an open account of the book: Assets or Liabilities for an account, Expenses or Income for a category (not
    Uncategorized). A mapping that sources.yaml makes inline wins and cannot be changed here."""
    from bookbot.config import load_books

    owner = step_book(load_books(inp.root).root.resolve(), inp.step)
    if owner and inp.book and inp.book != owner:
        raise OpError(f"the step {inp.step} posts into the book {owner}, not {inp.book}: give book {owner} (or no "
                      "book). Nothing was written")
    if owner and not inp.book:
        inp = inp.model_copy(update={"book": owner})
    return core.run_plan(inp, "mapping.set", lambda ledger: _set_plan(ledger, inp))
