"""simplefin.connect: the accounts of a SimpleFIN connection in the books, in one save.

  bookbot simplefin.connect --json '{"accounts": [{"ref": "acct-...", "kind": "checking", "name": "Everyday",
                                                   "balance": "1200.00"}]}'          (a dry run)
  the same with --no-dry-run --confirm CONNECT                                       (it writes)

It works from the last saved answer of the server (`fetch` saves one; the page Data & Connections asks for it).
`offers` lists the accounts of that answer, each with the name that bookbot gives it (its `ref`) and what was in it on
the first day. The caller sends back the accounts to use: a ref, a kind, a name and a balance.

One commit has all of it, and check.all passes on it, else nothing is written:
  sources.yaml            one step and one source from a fixed template (bookbot.pipeline.add_source), when the
                          connection is new. The caller gives no value of it.
  rules/mappings.yaml     ref -> account of the book, and the refs of the accounts that stay out
  accounts.beancount      the accounts that are new in the books, with names of a fixed list (KINDS)
  years/YYYY.beancount    the starting balances
  dashboard-prefs.yaml    the names that the person gave

No text of the bank becomes a key, a path or an option. The server's id of an account is in none of these files: a ref
is a digest of it (simplefin.account_key). The name of an account of the books comes from KINDS and a number. A name
that the person gave is a value of the preferences only, checked there as each name is.

A connection that is there already (`step`) gets the accounts that it does not have yet. Then sources.yaml stays as it
is. It must be one of the book that is open: a repo can have more books, and this writes to one of them.
changes.undo does not take back a commit that has sources.yaml.
"""

from __future__ import annotations

import base64
import datetime as dt
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bookbot.config import BookSet
from bookbot.connectors import ConnectorError, FetchContext, Snapshot, check_options
from bookbot.connectors import secrets as secret_refs
from bookbot.connectors.run import newest_snapshot, save_snapshot
from bookbot.connectors.simplefin import (
    ACCOUNT_KEY,
    MAX_RANGE_DAYS,
    Options,
    SimpleFIN,
    account_key,
    refs_of,
    trouble,
)
from bookbot.edit import core
from bookbot.edit.core import BOOK_HELP, DRY_HELP, ROOT_HELP, Ledger, Plan, WriteOut
from bookbot.ops import OpError
from bookbot.pipeline import add_source
from bookbot.pipeline.sources import SOURCES_NAME, Pipeline

STEP = "bank"
STEP_NAME = "My banks"
SECRET = "keychain:bookbot-simplefin"  # Where a claim keeps the access of a connection that has no step yet.
WINDOW = MAX_RANGE_DAYS - 2  # Days. With the hours of today, and a day of 25 hours, it is one request.
STALE_DAYS = 10
MOST = 50  # Accounts in one save.
# kind -> (the account of the books, its name to show, words of a bank that say so).
KINDS: dict[str, tuple[str, str, str]] = {
    "savings": ("Assets:Bank:Savings", "Savings account", r"sav(?:ings?|er)|money market|certificate|\bcds?\b"),
    "loan": ("Liabilities:Loan", "Loan", r"loan|mortgage|heloc|line of credit|auto finance"),
    "card": ("Liabilities:CreditCard", "Credit card", r"card|visa|mastercard|amex|credit"),
    "checking": ("Assets:Bank:Checking", "Checking account", r"check(?:ing)?|chequing|current|everyday|spend"),
    "other": ("Assets:Bank:Account", "Account", r"(?!)"),
}
INVESTED = re.compile(r"\b(?:401\s?\(?k\)?|403\s?\(?b\)?|457|529|ira|roth|sep|hsa|rrsp|tfsa|isa|sipp|pension|retire\w*|"
                      r"invest\w*|broker\w*|securities|annuity|stocks?|portfolio|crypto\w*)\b", re.I)
Kind = Literal["checking", "savings", "card", "loan", "other"]


class NoAnswer(Exception):
    """A fetch gave no accounts. why: a word of simplefin.trouble, "no access" or "odd answer". It holds no text of the
    server and no secret."""

    def __init__(self, why: str) -> None:
        self.why = why
        super().__init__(why)


# The answer of the server


def plain_options(refs: Iterable[str] = ()) -> Options:
    """The options for a look at an answer. No line of it is posted, so the accounts and the file are only examples."""
    return Options.model_validate({"out": "x.beancount", "accounts": {r: {"account": "Assets:X"} for r in refs}})


def fetch(root: Path, state_dir: Path, step: str, secret: str, opts: Options, now: dt.datetime | None = None,
          resolve: Callable[[str], str] | None = None, days: int = WINDOW) -> Path:
    """Ask the server one time for the accounts and their lines of these days, and save the answer as a run of the step
    saves it. It counts in the budget of the step. NoAnswer when it is not good. No exception of the keyring or of the
    network leaves this function: it could hold the access."""
    now = now or dt.datetime.now().astimezone()
    why, snap, access = "", None, ""
    try:
        access = (resolve or secret_refs.resolve)(secret)
    except Exception:  # noqa: BLE001  Whatever the keyring raised.
        why = "no access"
    if not why:
        ctx = FetchContext(step=step, root=root, days=days, today=now.date(), state_dir=state_dir,
                           secret=lambda: access, options=opts, now=now)
        try:
            snap = SimpleFIN().fetch(ctx)
        except Exception:  # noqa: BLE001  Whatever the network code raised.
            why = "no answer"
    if snap is None:
        raise NoAnswer(why)
    why = trouble(snap)
    if why:
        raise NoAnswer(why)
    if _echoes(snap.to_json(), access):
        raise NoAnswer("odd answer")
    try:
        return save_snapshot(state_dir / "raw" / step, snap, now, opts.raw_keep_days)
    except (ConnectorError, OSError):
        pass
    raise NoAnswer("odd answer")


def _echoes(text: str, access: str) -> bool:
    """True when an answer has the access in it, in one of the forms that a request has it, or a half of it: the server
    makes the user up too. (save_snapshot refuses each URL with a password.) A user or a password as short as the "demo"
    of the demo bank can be a word of the answer."""
    user, _, password = access.partition("://")[2].partition("@")[0].partition(":")
    forms = [base64.b64encode(unquote(f"{user}:{password}").encode()).decode(), user, unquote(user), password,
             unquote(password)]
    return any(len(x) >= 8 and x in text for x in forms)


def last_answer(folder: Path, step: str) -> Snapshot | None:
    """The newest saved answer of a connection, when all of it is good."""
    path = newest_snapshot(folder / "raw" / step)
    if path is None:
        return None
    try:
        snap = Snapshot.from_json(path.read_text(encoding="utf-8"))
    except (ConnectorError, ValueError, OSError, RecursionError):
        return None
    return snap if snap.connector == SimpleFIN.name and not trouble(snap) else None


# What a person chooses from


@dataclass(frozen=True)
class Offer:
    """One account of the answer, and what bookbot proposes for it. name and bank are texts of the bank, to show."""

    ref: str
    name: str
    bank: str
    kind: str
    wanted: bool  # False for a retirement or investment account: it starts turned off.
    account: str  # An open account of the book that has no line yet, or "": a new one.
    balance: str  # On the first day, or "" when the bank gave none.
    currency: str
    problem: str = ""  # "currency": not the one of the household.


def first_day(ledger: Ledger, snap: Snapshot) -> dt.date:
    """The day of the starting balances: the first day of the answer, after the locked periods."""
    start = dt.date.fromisoformat(snap.start)
    return max(start, add_source.after_locks(ledger) or start)


def kind_of(text: str) -> str:
    return next((k for k, (_, _, words) in KINDS.items() if re.search(words, text, re.I)), "checking")


def _numbers(snap: Snapshot, refs: list[str], start: dt.date) -> dict[str, Decimal]:
    """id -> what was in the account at the start of the day: the balance of the bank less the lines since."""
    batch = SimpleFIN().normalize(snap, plain_options(refs))
    out: dict[str, Decimal] = {}
    for b in batch.balances:
        since = sum((t.amount for t in batch.txns if t.account_ref == b.account_ref and not t.pending
                     and start <= t.date < b.on), Decimal(0))
        out[b.account_ref] = b.amount - since
    return out


def used_accounts(ledger: Ledger) -> dict[str, dt.date]:
    """account -> the day of its newest entry."""
    out: dict[str, dt.date] = {}
    for e in ledger.transactions():
        for p in e.postings:
            out[p.account] = max(out.get(p.account, e.date), e.date)
    return out


def offers(ledger: Ledger, snap: Snapshot, known: Collection[str] = ()) -> list[Offer]:
    """The accounts of the answer that the connection does not have yet. known: the ids that it has."""
    home, start, used = ledger.currency(), first_day(ledger, snap), set(used_accounts(ledger))
    batch = SimpleFIN().normalize(snap, plain_options())
    rows = [a for a in batch.accounts if a.id not in known]
    numbers = _numbers(snap, [a.id for a in rows], start)
    free = [a for a in ledger.opens if a not in used and not ledger.inactive(a, core.today())]
    out = []
    for a in rows:
        text = f"{a.name} {a.connection}"
        kind = kind_of(a.name)
        account = KINDS[kind][0]
        if account in free:
            free.remove(account)
        else:
            account = ""
        number = numbers.get(a.id)
        out.append(Offer(ref=account_key(a.id), name=a.name, bank=a.connection, kind=kind,
                         wanted=not INVESTED.search(text) and a.currency == home, account=account,
                         balance=core.amount_text(number) if number is not None else "", currency=a.currency,
                         problem="" if a.currency == home else "currency"))
    return out


# simplefin.connect


class ConnectAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(strict=True, pattern=r"^acct-[0-9a-f]{32}$", max_length=37,
                     description="the name that bookbot gave the account of the bank")
    kind: Kind = Field(default="other", description="what a new account of the books is")
    name: str = Field("", strict=True, max_length=200, description="the name to show, as the person says it")
    account: str = Field("", strict=True, max_length=200, description="an open bank or card account of the book. "
                                                                      "Empty: a new one of this kind")
    balance: str = Field("", strict=True, max_length=40, description="what was in it at the start of the first day "
                                                                     "(less than 0: owed). Empty: no starting balance")


class ConnectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    step: str = Field("", strict=True, description="the connection to add accounts to. Empty: a new one")
    accounts: list[ConnectAccount] = Field(min_length=1, max_length=MOST, description="the accounts to use. The others "
                                           "of the bank stay out")
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class ConnectOut(WriteOut):
    sentences: list[str] = Field(default_factory=list)
    step: str = ""


def raw_steps(root: Path) -> tuple[dict, list[dict]]:
    """(the data of sources.yaml, its steps), read as data: no connector is looked up. OpError when it is not usable."""
    from bookbot.dashboards.custom import plain_yaml

    try:
        raw = plain_yaml((root / SOURCES_NAME).read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        raise OpError(f"there is no {SOURCES_NAME}. Nothing was written") from None
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        raise OpError(f"{SOURCES_NAME} could not be read. Nothing was written") from None
    steps = (raw.get("steps") or []) if isinstance(raw, dict) else None
    if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
        raise OpError(f"{SOURCES_NAME} could not be read. Nothing was written")
    return raw, steps


def new_step_id(raw: dict) -> str:
    """The id of a new connection: "bank", or the first free one of "bank-2", "bank-3", ..."""
    taken = {str(x.get("id")).casefold() for key in ("steps", "sources") for x in raw.get(key) or []
             if isinstance(x, dict)}
    names = (STEP if n == 1 else f"{STEP}-{n}" for n in range(1, len(taken) + 2))
    return next(x for x in names if x not in taken)


def template(ledger: Ledger, step_id: str) -> tuple[dict, dict]:
    """(the step, the source) of a new connection. Each value is of bookbot or of books.yaml."""
    book = ledger.book
    folder = book.ledger_dir
    writes = f"{folder}/imports/{step_id}-{add_source.YEAR_GLOB}.beancount"
    options = {"book": book.id, "out": f"{folder}/imports/{step_id}-{{year}}.beancount"}
    rules = add_source._rules_file(ledger.root, book)
    if rules:
        options["rules"] = rules
    options["mappings"] = f"{folder}/rules/mappings.yaml"
    step = {"id": step_id, "name": STEP_NAME, "connector": "simplefin", "secret": SECRET, "schedule": "daily",
            "windowed": True, "window": {"days": WINDOW}, "feeds": [step_id], "writes": [writes], "options": options}
    source = {"id": step_id, "name": STEP_NAME, "book": book.id, "files": [writes], "schedule": "daily",
              "stale_days": STALE_DAYS, "how": "Press Check now on the page Data & Connections"}
    return step, source


def _new_name(ledger: Ledger, kind: str, taken: set[str]) -> str:
    base = KINDS[kind][0]
    names = (base if n == 1 else f"{base}-{n}" for n in range(1, len(ledger.opens) + len(taken) + 3))
    return next(x for x in names if x not in ledger.opens and x not in taken)


def book_owners(books: BookSet, path: Path) -> set[str]:
    """The ids of the books that a file belongs to: the one that books.yaml names it for, else the one with the nearest
    folder around it. More than one: nobody can tell. None: it is in no folder of a book."""
    full = path.resolve()
    near: dict[str, int] = {}
    for book in books:
        named = [p.resolve() for p in (book.main_path, book.locks_path, *book.rules_paths) if p is not None]
        folders = (*named, book.ledger_path.resolve(), book.main_path.resolve().parent)
        near[book.id] = max((len(f.parts) for f in folders if full.is_relative_to(f)), default=0)
    return {book_id for book_id, depth in near.items() if depth and depth == max(near.values())}


def _is_ours(ledger: Ledger, raw: dict, step: dict) -> bool:
    """True when a step books to the book that is open, and each of its files is of that book: what it writes, and its
    mappings, which this changes. With one book in the repo, there is no other one."""
    if len(list(ledger.books)) < 2:
        return True

    def rows(value: Any) -> list[Any]:
        return value if isinstance(value, list) else []

    mine, options, feeds = {ledger.book.id}, step["options"], rows(step.get("feeds"))
    fed = {str(s.get("book")) for s in rows(raw.get("sources")) if isinstance(s, dict) and s.get("id") in feeds}
    if ({str(options["book"])} if options.get("book") else fed) != mine:
        return False
    names = [options.get("out"), options.get("mappings"), *([options.get("pending_out")] if options.get(
        "pending") == "file" else [])]
    if not all(isinstance(n, str) and book_owners(ledger.books, ledger.root / n.replace("{year}", "2000")) == mine
               for n in names):
        return False
    return all(isinstance(g, str) and book_owners(ledger.books, ledger.root / g) <= mine
               for g in rows(step.get("writes")))


def _connection(ledger: Ledger, inp: ConnectIn) -> tuple[dict, dict | None, str]:
    """(the step, its source when it is new, the mappings file)."""
    root, book = ledger.root, ledger.book
    raw, steps = raw_steps(root)
    if inp.step:
        step = next((s for s in steps if s.get("id") == inp.step and s.get("connector") == "simplefin"), None)
        options = step.get("options") if step is not None else None
        if step is None or not isinstance(options, dict):
            raise OpError(f"there is no SimpleFIN connection {inp.step[:60]!r}. Nothing was written")
        rel = options.get("mappings")
        if not isinstance(rel, str) or not rel:
            raise OpError("this connection names no mappings file, so its accounts are in sources.yaml. A person can "
                          "add one there. Nothing was written")
        if not _is_ours(ledger, raw, step):
            raise OpError(f"the connection {inp.step[:60]!r} is not one of the book {ledger.book.id} alone. Open the "
                          "book that it is of (--book). Nothing was written")
        return step, None, rel
    if any(s.get("connector") == "simplefin" and (s.get("secret") or SECRET) == SECRET for s in steps):
        raise OpError("there is a SimpleFIN connection already: give its id as `step`. Nothing was written")
    if not add_source.PLAIN_PATH.fullmatch(book.ledger_dir) or ".." in book.ledger_dir.split("/"):
        raise OpError("the folder of the book is not a plain path. Nothing was written")
    step_id = new_step_id(raw)
    imports = book.ledger_path / "imports"
    if not core.includes_match(ledger, imports / f"{step_id}-2000.beancount"):
        raise OpError(f"{book.main} does not include {book.ledger_dir}/imports/*.beancount. Nothing was written")
    if any(imports.glob(f"{step_id}-*.beancount")):
        raise OpError(f"{book.ledger_dir}/imports has files of an older connection {step_id}. Nothing was written")
    step, source = template(ledger, step_id)
    return step, source, step["options"]["mappings"]


def _mappings(root: Path, rel: str):
    from bookbot.connectors import mappings
    from bookbot.dashboards.custom import plain_yaml

    try:
        path = mappings.resolve(root, rel)
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        plain_yaml(text)
        return path, mappings.parse(text, rel)
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        raise OpError("the file with the mappings could not be read. Nothing was written") from None


def known_ids(root: Path, step: dict, snap: Snapshot) -> set[str]:
    """The ids of the answer that this connection maps or leaves out already."""
    try:
        opts = SimpleFIN().named(_options(root, step), snap)
    except ConnectorError:
        raise OpError("the settings of this connection could not be read. Nothing was written") from None
    return {r for r in refs_of(snap) if r in opts.accounts or r in opts.ignore_accounts}


def _options(root: Path, step: dict) -> Any:
    return check_options("simplefin", step["options"], root, str(step.get("id")))


def _day_words(day: dt.date) -> str:
    from bookbot.dashboards import custom

    return f"{custom.MONTH_NAMES[day.month - 1]} {day.day}, {day.year}"


def _balance_words(amount: Decimal, currency: str, account: str, day: dt.date) -> str:
    from bookbot.dashboards import custom

    verb = "you owed" if account.startswith("Liabilities:") else "you had"
    shown = amount.copy_negate() if account.startswith("Liabilities:") else amount
    return f"On {_day_words(day)} {verb} {custom.money(shown, currency)}."


def _connect_plan(ledger: Ledger, inp: ConnectIn) -> Plan:
    from bookbot.connectors import mappings
    from bookbot.dashboards import prefs
    from bookbot.edit import ops as edit_ops

    edit_ops._loads(ledger)
    root, home = ledger.root, ledger.currency()
    if not home:
        raise OpError("the book has no operating_currency. Nothing was written")
    step, source, rel = _connection(ledger, inp)
    step_id = str(step["id"])
    raw, _ = raw_steps(root)
    state = (raw.get("pipeline") or {}).get("state_dir") or ".ingest"
    snap = last_answer(root / str(state), step_id)
    if snap is None:
        raise OpError("there is no saved answer of the bank to work from. Ask for the accounts first. Nothing was "
                      "written")
    known = known_ids(root, step, snap) if source is None else set()
    found = {o.ref: o for o in offers(ledger, snap, known)}
    day = first_day(ledger, snap)
    path, doc = _mappings(root, rel)
    entry = doc.steps.get(step_id) or mappings.StepMappings()
    refs = [a.ref for a in inp.accounts]
    if len(set(refs)) != len(refs):
        raise OpError("an account of the bank is in the list two times. Nothing was written")
    if set(refs) - set(found):
        raise OpError("an account is not in the last answer of the bank, or it is connected already. Nothing was "
                      "written")

    changes: dict[Path, str] = {}
    texts: dict[Path, str] = {}  # The files that get more than one new part.
    said: list[str] = []
    exact: list[str] = []
    now_called = prefs.display_names(sorted(ledger.opens), prefs.of_ledger(ledger).prefs)
    used = used_accounts(ledger)
    targets: dict[str, str] = {}  # ref -> account of the books.
    names: dict[str, str] = {}  # account of the books -> the name that the person gave.
    opened: set[str] = set()

    def open_account(account: str) -> None:
        opens = min(edit_ops._default_open(ledger), day).isoformat()
        file, text, _ = edit_ops._new_account(ledger, account, opens, home, "")
        texts[file] = edit_ops._with_account(texts.get(file) or core.read_exact(file), text)
        opened.add(account)

    equity = next((a for a in ledger.opens if re.match(r"Equity:(?:.*:)?Opening", a)
                   and not ledger.inactive(a, day)), "Equity:Opening-Balances")
    for a in inp.accounts:
        offer = found[a.ref]
        if offer.problem:
            raise OpError("an account has another currency than the books. Nothing was written")
        account = a.account
        if account:
            why = "it is not open" if account not in ledger.opens else (
                ledger.inactive(account, day) or ledger.inactive(account, core.today()))
            if why or not account.startswith(core.FUNDING) or core.is_transfer_target(account):
                raise OpError(f"{account[:80]!r} is not an open bank or card account of the book on {day}. Nothing was "
                              "written")
            if account in used and used[account] >= day:
                raise OpError(f"{account} has lines from another source in the same days, so each line would come two "
                              "times. Choose a new account. Nothing was written")
        else:
            account = _new_name(ledger, a.kind, opened | set(targets.values()))
            open_account(account)
        if account in targets.values() or account in {t.account for t in entry.accounts.values()}:
            raise OpError("two accounts of the bank go to one account of the books. Nothing was written")
        targets[a.ref] = account
        if a.name.strip():
            names[account] = a.name.strip()
        shown = f'"{a.name.strip()}"' if a.name.strip() else prefs.plain_name(account)
        fresh = account in opened
        full = f"{shown}: its lines go to {prefs.full_name(account)}" + (", a new account." if fresh else ".")
        words = [f"{shown}: " + ("a new account in your books." if fresh else
                                f"its lines go to the account {now_called[account]} in your books.")]
        if a.balance.strip():
            if account in used:
                raise OpError(f"{account} has entries already, so it needs no starting balance. Nothing was written")
            amount = core.number_of(a.balance, "starting balance")
            if equity not in ledger.opens and equity not in opened:
                open_account(equity)
            legs = [(account, amount, home), (equity, amount.copy_negate(), home)]
            file, text = edit_ops._new_entry(ledger, day, "*", "Starting balance", "What was there at the start", legs)
            before = texts.get(file) or (core.read_exact(file) if file.exists() else None)
            texts[file] = edit_ops._with_entry(ledger, before, day, text)
            words.append(_balance_words(amount, home, account, day))
        elif account not in used:
            words.append("It gets no starting balance.")
        said.append(" ".join(words))
        exact.append(" ".join([full, *words[1:]]))
    pages = len(said)  # The lines above name an account as a person does. A preview line has its place in the books.
    out = [r for r in found if r not in targets]
    if out:
        said.append(f"{len(out)} {'account' if len(out) == 1 else 'accounts'} of the bank will stay out of your books.")

    warnings: list[str] = []
    step_text = b""
    if source is not None:
        old = (root / SOURCES_NAME).read_bytes()
        step_text = add_source.edited(add_source.read_form(old), step, source)
        changes[root / SOURCES_NAME] = step_text.decode("utf-8")
        said.append("bookbot may ask SimpleFIN for new lines, at most 6 times a day. The access is saved securely on "
                    "this computer, never in your books.")
        warnings.append("Undo does not take a new connection back.")
    ignored = [*entry.ignore_accounts, *(r for r in out if r not in entry.ignore_accounts)]
    kept = {**entry.accounts, **{ref: mappings.AccountTarget(account=account) for ref, account in targets.items()}}
    doc.steps[step_id] = entry.model_copy(update={"accounts": kept, "ignore_accounts": ignored})
    changes[path] = mappings.render(doc)
    changes |= texts
    if names:
        changes |= _with_names(ledger, names, warnings)

    def validate() -> list[str]:
        try:
            back = mappings.parse(changes[path], rel)
            if back.steps[step_id].accounts != kept or back.steps[step_id].ignore_accounts != sorted(ignored):
                return ["the new mappings do not read back"]
            if source is not None:
                Pipeline.model_validate({"steps": [step],
                                         "sources": [source]}, context={"root": root})
        except (ValidationError, ConnectorError, ValueError, KeyError):
            return ["the new connection does not load"]
        return []

    many = f"{len(targets)} {'account' if len(targets) == 1 else 'accounts'}"
    return Plan(changes=changes, head=f"connect {many} of a bank", done=f"connected {many} of a bank",
                previews=[*exact, *said[pages:]], warnings=warnings, validate=validate,
                message=f"bookbot simplefin.connect: {many} (step {step_id})\n",
                extra={"sentences": said, "step": step_id})


def _with_names(ledger: Ledger, names: dict[str, str], warnings: list[str]) -> dict[Path, str]:
    """The preferences with the names of the new accounts. A file that cannot be read stays as it is."""
    from bookbot.dashboards import prefs

    path = prefs.prefs_file(ledger)
    now = prefs.load(path, ledger.root)
    if not now.saveable or path.is_symlink():
        warnings.append("Your settings file could not be read, so the names of the accounts are not saved.")
        return {}
    old = {a.account: a.model_dump(exclude_none=True) for a in now.prefs.accounts}
    try:
        rows = [*(a for k, a in old.items() if k not in names),
                *({**old.get(k, {}), "account": k, "name": name} for k, name in names.items())]
        text = prefs.render(prefs.merged(now.raw, prefs.SaveIn.model_validate({"accounts": rows})))
    except (ValidationError, ValueError):
        raise OpError("a name may hold no HTML, no color value and no style, and at most 60 characters. Nothing was "
                      "written") from None
    if prefs.too_big(text) or prefs.parse(text).state != "ok":
        raise OpError("the preferences cannot be saved with these names. Nothing was written")
    return {path: text}


def connect(inp: ConnectIn) -> dict:
    """The work of simplefin.connect (bookbot.connectors.ops)."""
    if not all(ACCOUNT_KEY.fullmatch(a.ref) for a in inp.accounts):
        raise OpError("an account is not one of the last answer of the bank. Nothing was written")
    return core.run_plan(inp, "simplefin.connect", lambda ledger: _connect_plan(ledger, inp), commit=True)
