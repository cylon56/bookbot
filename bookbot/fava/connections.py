"""What the pages Data & Connections and Settings show, and how a bank file that a person dropped gets to its bank.

- `view`: each connection of sources.yaml that is of this book, bank and file, with its last good check, its newest
  line, its missing months, the requests of today, and what is wrong, each with the one thing to do. A sentence is of
  bookbot; the only other text is a name that a person gave. A connection whose last check failed never reads as up to
  date.
- `look_at`: what is in a file that was dropped, from the code of connectors.peek. No payee and no amount.
- `placed`: sources.add works on a file in `inbox/<folder>/`. A dropped file is in the staging folder, so it goes there
  for the time of the dry run and is taken away again. A save that worked leaves it there.
- `bank_file`: a PDF or an Excel file under the name of a bank file goes away at once. It never comes to `inbox/`.
- `open_bank`: a new bank file with a new account: the account, its name and the bank in one commit, or nothing.
- `add_upload`: a new file for a bank that is there already goes into the folder of its step.

The name of a folder, a file and a step is made here, of the name that the person gave the bank and of the id of the
upload. No name of the dropped file is ever used. Each YAML file is read with no anchor and no alias, and no connector
of a plugin or of the repo is loaded (bank_pipeline).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import re
import tempfile
import unicodedata
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bookbot.config import load_books
from bookbot.connectors import ConnectorError, check_options, connect, inbox, peek
from bookbot.connectors.simplefin import Budget
from bookbot.dashboards import custom, prefs
from bookbot.edit import core
from bookbot.fava import household_jobs
from bookbot.fava.household_actions import (
    OTHER_BANKS,
    Refusal,
    Session,
    foreign_connector,
    refuse,
    used_elsewhere,
)
from bookbot.ops import OpError
from bookbot.pipeline import add_source, autocheck, gitfiles, status
from bookbot.pipeline.sources import SOURCES_NAME
from bookbot.write import overlay
from bookbot.write.lock import LedgerBusy, ledger_lock

if TYPE_CHECKING:
    from bookbot.fava.household_actions import Household

CONNECTOR = {"csv": "csv", "ofx": "ofx", "qfx": "ofx", "qbo": "ofx", "qif": "qif"}  # The type of an upload.
BANK_KINDS = ("csv", "ofx", "qif")  # What connectors.peek calls a file that a connector reads.
BANK_FILE_KEYS = frozenset({"upload_id", "name", "account", "preset", "account_key", "since", "new_account"})
# The accounts that the page opens for a new bank file, and what they are in the words of a person.
NEW_ACCOUNT = re.compile(r"(Assets:Bank:Checking|Assets:Bank:Savings|Liabilities:CreditCard)(?:-[1-9][0-9]{0,2})?")
NEW_KINDS = {"Assets:Bank:Checking": "a checking account", "Assets:Bank:Savings": "a savings account",
             "Liabilities:CreditCard": "a credit card"}
# A file that bookbot does not read, by its type -> what to do.
INSTEAD = "Go back to your bank and download the same days as CSV, OFX, QFX or QIF, then drop that file here."
NOT_READ = {
    "pdf": f"This is a PDF: a picture of a statement, with no lines that bookbot can read. {INSTEAD}",
    "excel": f"This is an Excel file, and bookbot does not read those. {INSTEAD}",
    "unknown": f"This is not a file of a bank that bookbot can read. {INSTEAD}",
}
EXCEL = ("xls", "xlsx", "xlsm", "numbers", "ods")
OLD_OFFICE, ZIP = b"\xd0\xcf\x11\xe0", b"PK\x03\x04"  # How an .xls file starts, and an .xlsx, .numbers or .ods file.
SHEETS = (b"xl/", b"Index/", b"application/vnd.oasis.opendocument.spreadsheet")  # In a ZIP file: it is one of those.


# Files that a person dropped


def not_a_type(kind: str) -> str:
    """What to say for a type that is not in the list of the uploads."""
    return NOT_READ["pdf" if kind == "pdf" else "excel" if kind in EXCEL else "unknown"]


def _other_kind(data: bytes) -> str:
    """The kind (a key of NOT_READ) of a file that its first bytes say is no file of a bank, or ""."""
    if data[:1024].lstrip(b"\xef\xbb\xbf\x00 \t\r\n").startswith(b"%PDF"):  # A PDF reader takes these before it too.
        return "pdf"
    if data.startswith(OLD_OFFICE):
        return "excel"
    return ("excel" if any(s in data for s in SHEETS) else "unknown") if data.startswith(ZIP) else ""


def look_at(path: Path) -> dict[str, Any]:
    """What is in a staged file: {kind, lines, first_day, last_day, presets, keys, problem}. problem: why bookbot cannot
    read it, or ""."""
    try:
        data = path.read_bytes()
    except OSError:
        refuse("not-allowed", "The file could not be read. Try again.")
    other = _other_kind(data)
    if other:
        return {"kind": "pdf" if other == "pdf" else "unknown", "lines": 0, "first_day": "", "last_day": "",
                "presets": [], "keys": [], "problem": NOT_READ[other]}
    file = peek._look(path.name, data).file(path.name)
    out: dict[str, Any] = {"kind": file.kind, "lines": file.rows, "first_day": file.date_min, "last_day": file.date_max,
                           "presets": list(file.suggested_presets), "keys": [], "problem": ""}
    if file.kind == "ofx":
        out["keys"] = [k for k in file.account_keys if peek.OFX_KEY.fullmatch(k)]
    if file.kind not in BANK_KINDS:
        out["problem"] = NOT_READ.get(file.kind, NOT_READ["unknown"])
    elif not file.rows:
        out["problem"] = f"bookbot finds no line in this file. {INSTEAD}"
    elif file.kind == "csv" and not out["presets"]:
        out["problem"] = ("bookbot does not know the columns of this CSV file. Try OFX or QFX from the same bank, or "
                          "ask for help with the setup of this bank.")
    return out


def bank_file(house: Household, path: Path) -> dict[str, Any]:
    """look_at, for a file in the staging folder. Refusal for one that is no file of a bank, whatever its name says: it
    leaves the staging folder."""
    file = look_at(path)
    if file["kind"] in BANK_KINDS:
        return file
    _unstage(house, path)
    refuse("not-allowed", file["problem"], 415)


def _staged(house: Household, session: Session, upload_id: Any) -> Path:
    """The dropped file with this id. What is in it is looked at again: this is the way into inbox/."""
    path = session.uploads.get(upload_id) if isinstance(upload_id, str) else None
    if path is None or path.is_symlink() or not path.is_file():
        refuse("not-allowed", "The file is not here any more. Drop it again.", 404)
    try:
        bank_file(house, path)
    except Refusal:
        if not path.exists():
            session.uploads.pop(upload_id, None)
        raise
    return path


def slug_of(name: str) -> str:
    """A name of a person as the id of a step: "Söhne Card" is "sohne-card". "bank-file" when nothing is left."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:30].strip("-")
    slug = f"bank-{slug}" if slug[:1].isdigit() else slug
    return slug if len(slug) > 1 and slug not in add_source.DEVICES else "bank-file"


def _free_step(house: Household, name: str) -> str:
    """The id for a new bank file: no step, no source, no folder in inbox/ and no import file has it."""
    try:
        raw, _ = connect.raw_steps(house.root)
    except OpError:
        raise Refusal("check-failed", "The list of your banks and files could not be read.") from None
    base = slug_of(name)
    taken = {str(x.get("id")).casefold() for key in ("steps", "sources") for x in raw.get(key) or []
             if isinstance(x, dict)}
    taken |= {p.name.casefold() for p in _entries(house.root / add_source.INBOX)}
    imports = _entries(house.book.ledger_path / "imports")
    taken |= {re.sub(r"-\d{4}\.beancount$", "", p.name.casefold()) for p in imports}
    names = (base if n == 1 else f"{base}-{n}" for n in range(1, len(taken) + 2))
    return next(x for x in names if x not in taken)


def _entries(folder: Path) -> list[Path]:
    try:
        return list(folder.iterdir())
    except OSError:
        return []


def _file_name(path: Path) -> str:
    """The name of a dropped file in inbox/: of the id that the server made."""
    return f"upload-{path.stem[:12]}{path.suffix}"


def _put(root: Path, folder: str, source: Path) -> tuple[Path, list[Path]]:
    """Copy a staged file into inbox/<folder>/: (the copy, the folders that this made). No part of the way is a link."""
    made: list[Path] = []
    try:
        box, there = add_source._folder_place(root, add_source.INBOX, "the books folder")
        if not there:
            box.mkdir()
            made.append(box)
        place, there = add_source._folder_place(box, folder, "inbox/")
        if not there:
            place.mkdir()
            made.append(place)
        target = place / _file_name(source)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(source.read_bytes())
        return target, made
    except FileExistsError:
        why = "This file is in the folder of this bank already."
    except (OpError, OSError):
        why = "The file could not be put into the folder for bank files (inbox)."
    _away(None, made)
    raise Refusal("not-allowed", why)


def _away(file: Path | None, made: list[Path]) -> None:
    with contextlib.suppress(OSError):
        if file is not None:
            file.unlink()
    for folder in reversed(made):
        with contextlib.suppress(OSError):  # Somebody put another file there: it stays.
            folder.rmdir()


class Placed:
    """The input of sources.add, while the dropped file is in its folder. keep: a save worked, so it stays there.
    how: {"opens": the new account that the save opens for it}, or nothing (Household._call)."""

    def __init__(self, data: dict, opens: str = "") -> None:
        self.data, self.keep = data, False
        self.how = {"opens": opens} if opens else {}


@contextlib.contextmanager
def placed(house: Household, session: Session, given: dict) -> Iterator[Placed]:
    """Put the dropped file where sources.add looks for it, for the time of this block."""
    if not {"upload_id", "name", "account"} <= set(given) <= BANK_FILE_KEYS or not all(
            isinstance(v, str) for v in given.values()):
        refuse("not-allowed", "The page sent something that bookbot does not accept, so nothing was changed.", 400)
    house._banks()  # Refusal for a list that cannot be read, or one with an alias, before sources.add reads it.
    if foreign_connector(house.root):
        refuse("not-allowed", OTHER_BANKS)
    source = _staged(house, session, given["upload_id"])
    try:
        with ledger_lock(house.root, purpose="the household pages"):
            step_id, opens = _free_step(house, given["name"]), _to_open(house, given)
            file, made = _put(house.root, step_id, source)
            more = {k: given[k] for k in ("preset", "account_key", "since") if given.get(k)}
            out = Placed({"step": step_id, "folder": step_id, "name": given["name"],
                          "account": opens or given["account"], "connector": CONNECTOR[source.suffix[1:]], **more},
                         opens)
            try:
                yield out
            finally:
                if out.keep:
                    _used(house, session, given["upload_id"])
                else:
                    _away(file, made)
    except LedgerBusy:
        raise Refusal("busy") from None


def _to_open(house: Household, given: dict) -> str:
    """The account that is opened for this file (new_account): the one that the page names, else the first one of that
    kind that the books do not have. "" when the lines go to an account that is there."""
    if not given.get("new_account"):
        return ""
    account, there = given["account"], house.ledger().opens
    if not NEW_ACCOUNT.fullmatch(account):
        refuse("not-allowed", "The page sent something that bookbot does not accept, so nothing was changed.", 400)
    kind = re.sub(r"-\d+$", "", account)
    names = (account, kind, *(f"{kind}-{n}" for n in range(2, len(there) + 3)))
    return next(a for a in names if a not in there)


def open_bank(house: Household, data: dict, dry_run: bool) -> dict:
    """sources.add for a bank whose account is new. The account, its name on the pages and the bank are one change: one
    commit has all of it, or no file changes. data: the input of sources.add."""
    inp = add_source.SourceAddIn.model_validate(
        {**data, "book": house.book.id, "root": str(house.root), "dry_run": dry_run})
    return core.run_plan(inp, "sources.add", lambda ledger: _open_bank_plan(house, ledger, inp), commit=True)


def _open_bank_plan(house: Household, ledger: core.Ledger, inp: add_source.SourceAddIn) -> core.Plan:
    from bookbot.edit import ops as edit_ops

    edit_ops._loads(ledger)
    file, opened, _ = edit_ops._new_account(ledger, inp.account, "", "", "")
    warnings: list[str] = []
    changes = {file: edit_ops._with_account(core.read_exact(file), opened),
               **connect._with_names(ledger, {inp.account: inp.name.strip()}, warnings)}
    with _copy_with(house, changes) as copy:  # sources.add takes only an account that is open.
        bank = add_source.make_plan(load_books(copy), inp, preview=inp.dry_run)
    sources = house.root / SOURCES_NAME
    changes[sources] = bank.new.decode("utf-8")

    def validate() -> list[str]:
        same = gitfiles.content(sources) == bank.old
        return [] if same else [f"{SOURCES_NAME} changed while bookbot read it"]

    return core.Plan(
        changes=changes, head=f"open {inp.account} and add one import step for it",
        done=f"opened {inp.account} and added the step {bank.step}", previews=bank.previews,
        message=f"{bank.message} This opens that account.",
        extra={"step": bank.step, "folder": f"{add_source.INBOX}/{bank.folder.name}", "new_lines": bank.new_lines},
        warnings=[*bank.warnings, *warnings], validate=validate)


@contextlib.contextmanager
def _copy_with(house: Household, changes: dict[Path, str]) -> Iterator[Path]:
    """A copy of the books in a temporary folder, with these changes (path -> the new text). The books stay as they are.
    The copy has no history but one commit of its own."""
    skip = {*overlay.SKIP_DIRS, house.state.name, ".ingest"}
    with tempfile.TemporaryDirectory(prefix="bookbot-new-bank-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve() / "books"
        root.mkdir()
        for entry in _entries(house.root):  # With no link in the copy: a write there never comes to a real file.
            if entry.name not in skip:
                overlay._copy(entry, root / entry.name, frozenset({os.path.realpath(house.root)}))
        for path, text in changes.items():
            (root / core.rel_path(house.root, path)).write_bytes(text.encode("utf-8"))
        own = ("-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", "-c",
               "user.name=bookbot", "-c", "user.email=bookbot@localhost")
        for args in (("init", "-q"), ("add", "--", SOURCES_NAME), (*own, "commit", "-q", "-m", "a copy")):
            if core.git(root, *args).returncode:
                refuse("check-failed", "bookbot could not try this with a new account. Nothing was changed.")
        yield root


def _used(house: Household, session: Session, upload_id: str) -> None:
    """The file is in the folder of its bank now, so it leaves the staging folder."""
    path = session.uploads.pop(upload_id, None)
    if path is not None:
        _unstage(house, path)


def _unstage(house: Household, path: Path) -> None:
    with contextlib.suppress(OSError, Refusal):
        path.unlink(missing_ok=True)
        with house._files:
            house._list_staged(path.parent, gone=[path.name])


def forget_placed(house: Household) -> None:
    """At the start of a server: take the copy of a staged file out of inbox/ again, when the server before this one was
    stopped during the dry run of sources.add. A folder that a step reads is left alone."""
    staging = house._staging(make=False)
    if staging is None:
        return
    names = {_file_name(staging / name) for name in house._staged(staging) or ()}
    pipeline, _ = house._banks()
    used = {parts[1] for s in (pipeline.steps if pipeline is not None else []) for parts in inbox._patterns(
        s.options)[0]}
    for folder in _entries(house.root / add_source.INBOX):
        if folder.name in used or folder.is_symlink() or not folder.is_dir():
            continue
        for file in _entries(folder):
            if file.name in names and not file.is_symlink():
                _away(file, [folder])


def add_upload(house: Household, session: Session, step_id: str, upload_id: str) -> None:
    """Put a dropped file into the folder of a bank that is there already. It waits there for the check."""
    _, step = house._bank(step_id)
    source = _staged(house, session, upload_id)
    if step.connector != CONNECTOR[source.suffix[1:]]:
        refuse("not-allowed", "This file is of another kind than the files of this bank.")
    folders = []
    for parts in inbox._patterns(step.options)[0]:
        if len(parts) == 3 and not any(c in "*?[" for c in parts[1]) and inbox._matches(
                parts, [inbox.INBOX, parts[1], _file_name(source)]):
            folders.append(parts[1])
    if not folders:
        refuse("not-allowed", "bookbot cannot tell where the files of this bank go. Put the file there yourself.")
    try:
        with ledger_lock(house.root, purpose="the household pages"):
            _put(house.root, folders[0], source)
    except LedgerBusy:
        raise Refusal("busy") from None
    _used(house, session, upload_id)


def _side(count: str, sums: str) -> str:
    """One side of a first import: "2 lines, $31.39", or "nothing"."""
    if count == "0":
        return "nothing"
    found = [re.fullmatch(r"([0-9.]+) (\S+)", part) for part in sums.split(", ")]
    amounts = ", ".join(custom.money(Decimal(m.group(1)), m.group(2)) for m in found if m)
    return f"{count} {'line' if count == '1' else 'lines'}, {amounts if all(found) else sums}"


def new_bank_words(given: dict, out: dict, shown) -> list[str]:
    """What sources.add does, in plain sentences. (Its own lines are for a person who knows sources.yaml.)"""
    lines = [str(p) for p in out.get("previews") or []]
    since = next((m.group(1) for p in lines if (m := re.search(r", from (\d{4}-\d{2}-\d{2}) on, book ", p))), "")
    account = str(given.get("account", ""))
    kind = NEW_KINDS.get(re.sub(r"-\d+$", "", account)) if given.get("new_account") else None
    said = [f'A new bank or card: "{str(given.get("name", "")).strip()}". '
            + (f"bookbot opens a new account for it, {kind}, and its lines go there" if kind else
               f"Its lines go to {shown(account)}")
            + (f", from {connect._day_words(dt.date.fromisoformat(since))} on." if since else ".")]
    new = int(out.get("new_lines") or 0)
    said.append(f"The file has {new} new {'line' if new == 1 else 'lines'}. They come in with the next step, after a "
                "preview.")
    first = next((p for p in lines if p.startswith("A first import would add")), "")
    money = re.search(r": (\d+) money out, (.+?); (\d+) money in, (.+?)(?:\. Alerts: .*)?$", first)
    if money:
        said.append(f"Money out: {_side(money.group(1), money.group(2))}. Money in: "
                    f"{_side(money.group(3), money.group(4))}. If that is the wrong way round, do not save it.")
    return said + ["bookbot reads new files of this bank from its folder, or from this page."]


def new_bank_warnings(out: dict) -> list[str]:
    said = ["Undo does not take a new bank back."]
    for text in map(str, out.get("warnings") or []):
        said.append("Another bank or file feeds this account already. The same days from two places give each line two "
                    "times." if "two sources of the same days" in text else
                    "bookbot is not sure how this file writes money out. Look at the numbers above." if
                    "differ on the sign" in text else text if text.startswith("Your settings file could not be") else
                    "Some files of this bank could not be read.")
    return list(dict.fromkeys(said))


# The page Data & Connections


def _problem(text: str, todo: str = "", act: str = "") -> dict[str, str]:
    """act: the button for it (check, accounts, connect, drop, sort), or ""."""
    return {"text": text, "todo": todo, "act": act}


# The start of an alert of a refresh (bookbot.connectors.post, bookbot.pipeline.runner) -> what to say of it. The text
# of an alert itself can hold a text of the bank, so it never comes out.
ALERTS = (
    ("BALANCE DRIFT", "The balance of the bank is another one than in your books.",
     "Look for a line that is missing or that is there two times, on the page Transactions."),
    ("BALANCE OLD", "The bank sent no new balance for some days.",
     "Open SimpleFIN and see if that bank needs a new sign-in."),
    ("CLOSED PERIOD", "New lines are in a month or a year that is closed, so they did not come in.",
     "Ask the person who helps you with your books."),
    ("FETCH GAP", "Some days may be missing, because there was no refresh for a long time.",
     "Download a file of those days from your bank and add it."),
    ("LATE LINE", "A line came in with a day from before a balance that was checked.",
     "Look at the newest lines on the page Transactions."),
    ("NOT OPEN", "A line did not come in, because its account is not open on that day.",
     "Ask the person who helps you with your books."),
    ("SELF POSTING", "A rule sends a line to its own account, so the line waits for you.",
     "Sort it, then fix the rule."),
    ("FUTURE DATE", "Some lines have a day that is far ahead, so they did not come in.",
     "Look at the file of the bank."),
    ("BAD AMOUNT", "A line has an amount that bookbot cannot read, so it did not come in.",
     "Look for it on the page of your bank."),
)
FAILED = {  # The code of a check that failed (household_jobs.note_check) -> (what to do, the button).
    "refused": ("Make a new token at SimpleFIN and connect again.", "connect"),
    "no access": ("Connect it with a new token of SimpleFIN.", "connect"),
    "lapsed": ("Renew the subscription at SimpleFIN, then check again.", "check"),
    "limit": ("Check again tomorrow.", ""),
    "check-failed": ("Check again. If it fails again, open Settings and look at “Is everything OK?”.", "check"),
}
AGAIN = ("Check again later.", "check")


def view(house: Household) -> dict[str, Any]:
    """The data of the page."""
    pipeline, steps = house._banks()
    ledger = house.ledger()
    today, state = core.today(), house.root / ".ingest"
    rows: list[dict[str, Any]] = []
    wrong = 0
    if pipeline is not None:
        state = status.state_dir(pipeline, house.root)
        only = pipeline.model_copy(update={"steps": steps})
        good = household_jobs.last_good(house, pipeline)
        tries = household_jobs.checks(house)
        ran = _last_run(pipeline, house.root)
        fed = {s.id: s for s in status.source_status(pipeline, house.root, today)}
        found = inbox.look(house.root, only, today)
        files = {r.step: r for r in found.steps}
        wrong = len(found.wrong_place)
        for step in steps:
            rows.append(_row(house, step, state, today, good.get(step.id), tries.get(step.id) or {},
                             [fed[f] for f in step.feeds if f in fed], files.get(step.id), ran.get(step.id)))
    settings = prefs.of_ledger(ledger).prefs.automation
    names = house._names(ledger)
    return {"ok": True, "today": today.isoformat(), "banks": rows, "wrong_place": wrong, "waits": sum(
                1 for e in ledger.transactions() if core.waiting(e)),
            "can_connect": pipeline is not None and not any(r["kind"] == "connection" for r in rows)
            and not used_elsewhere(pipeline, steps, connect.SECRET),
            "accounts": [{"account": a, "name": names.get(a) or prefs.plain_name(a)}
                         for a in house._own_accounts(ledger)],
            "automatic": {"on": settings.morning_check, "time": settings.time,
                          "runs": [_run(r) for r in reversed(autocheck.load(house.state))]}}


def _last_run(pipeline: Any, root: Path) -> dict[str, dict[str, Any]]:
    """step -> {at, failed, alerts}: what the last refresh of this computer said, also one of a scheduler. A value of
    another kind than the runner writes is as nothing."""
    state = status.read_state(pipeline, root)
    if state.get("running") or not isinstance(state.get("steps"), list):
        return {}

    def text(value: Any) -> str:
        return value if isinstance(value, str) else ""

    def texts(value: Any) -> list[str]:
        return [a for a in value if isinstance(a, str)] if isinstance(value, list) else []

    bad = not text(state.get("status")).startswith("ok")
    return {s["id"]: {"at": text(state.get("started")), "failed": bad or s.get("status") == "failed",
                      "alerts": texts(s.get("alerts"))}
            for s in state["steps"] if isinstance(s, dict) and isinstance(s.get("id"), str)}


def _later(one: str, two: str) -> bool:
    """True when the time `one` is after `two`. A text that is no time is never later."""
    try:
        return bool(one) and (not two or dt.datetime.fromisoformat(one) > dt.datetime.fromisoformat(two))
    except (ValueError, TypeError):
        return False


def failed(ran: dict | None, tried: dict) -> bool:
    """True when the last check of a bank did not work: one of the pages, or a later refresh of a scheduler."""
    return bool(tried.get("code")) or bool(ran and ran["failed"] and _later(ran["at"], str(tried.get("tried") or "")))


def _run(run: dict) -> dict[str, Any]:
    """An automatic check of the state file. A value of another kind is as nothing."""
    def text(value: Any, most: int) -> str:
        return value[:most] if isinstance(value, str) else ""

    def rows(key: str) -> list[Any]:
        value = run.get(key)
        return value if isinstance(value, list) else []

    parts = [{"name": text(p.get("name"), 80), "ok": p.get("ok") is True, "said": text(p.get("said"), 300)}
             for p in rows("parts") if isinstance(p, dict)]

    def count(key: str) -> int:
        value = run.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    return {"day": text(run.get("day"), 10), "at": text(run.get("at"), 16)[11:], "ok": run.get("ok") is True,
            "new": count("new"), "waits": count("waits"), "parts": parts,
            "said": [x[:300] for x in rows("said") if isinstance(x, str)]}


def _row(house: Household, step: Any, state: Path, today: dt.date, good: dt.date | None, tried: dict,
         fed: list[status.SourceStatus], files: inbox.StepRow | None, ran: dict | None = None) -> dict[str, Any]:
    connection = step.connector == "simplefin"
    newest = max((s.last for s in fed), default="")
    code = str(tried.get("code") or "")
    if not code and failed(ran, tried):
        code = "check-failed"
    problems: list[dict[str, str]] = []
    budget = None
    if code:
        todo, act = FAILED.get(code, AGAIN)
        why = household_jobs.NO_ANSWER.get(code, "It added nothing.")
        problems.append(_problem(f"The last check did not work. {why}", todo, act))
    elif good is None:
        problems.append(_problem("This one was never checked yet.", "Press Check now.", "check"))
    unmapped = 0
    if connection:
        limit = 0
        with contextlib.suppress(ConnectorError):
            opts: Any = check_options(step.connector, step.options, house.root, step.id)
            limit = opts.max_requests_per_day
        used = Budget(state, step.id, limit, today).used
        budget = {"used": used, "limit": limit}
        news = household_jobs.answer_news(house, state, step)
        unmapped = news["unmapped"]
        if unmapped:
            many = f"{unmapped} {'account' if unmapped == 1 else 'accounts'}"
            problems.append(_problem(f"{many} at your bank {'is' if unmapped == 1 else 'are'} not in your books.",
                                     "Choose what to do with it." if unmapped == 1 else "Choose what to do with them.",
                                     "accounts"))
        if news["sign_in"]:
            problems.append(_problem("A bank of this connection needs a new sign-in, so it may send no new lines.",
                                     "Open SimpleFIN and connect that bank again.", ""))
    ages = [s.age for s in fed if s.state == "old" and s.age is not None]
    if ages and not code:
        problems.append(_problem(f"Its newest line is {min(ages)} days old.", "Press Check now. If nothing comes, look "
                                 "at the bank itself." if connection else "Download a new file from your bank and add "
                                 "it.", "check" if connection else "drop"))
    for start, text, todo in ALERTS:
        if any(a.startswith(start) for a in (ran or {}).get("alerts", ())):
            problems.append(_problem(f"The last refresh said: {text}", todo))
    if files is not None and files.waiting:
        n = len(files.waiting)
        problems.append(_problem(f"{n} {'file waits' if n == 1 else 'files wait'} in the folder of this bank.",
                                 "Press Check now.", "check"))
    if files is not None and files.unread:
        n = len(files.unread)
        kinds = {f.kind for f in files.unread}
        why = NOT_READ["pdf"] if kinds == {"pdf"} else INSTEAD
        problems.append(_problem(f"bookbot cannot read {n} {'file' if n == 1 else 'files'} of this bank.", why, "drop"))
    quiet = [_month(m) for m in files.quiet_months] if files is not None else []
    if quiet:
        problems.append(_problem(f"No lines for {', '.join(quiet)}: a quiet month, or a missing file.",
                                 "If you used this account then, drop the file of that month.", "drop"))
    return {"id": step.id, "name": step.name or step.id, "kind": "connection" if connection else "file",
            "connector": step.connector,
            "last_good": good.isoformat() if good else "", "last_try": str(tried.get("tried") or "")[:16],
            "failed": bool(code), "newest_line": newest, "quiet": quiet, "budget": budget, "unmapped": unmapped,
            "problems": problems}


def _month(text: str) -> str:
    year, month = text.split("-")
    return f"{inbox.MONTH_NAMES[int(month) - 1]} {year}"
