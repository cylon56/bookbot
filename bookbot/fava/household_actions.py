"""What the household server (bookbot.fava.household_wsgi) does with the books: the data of its GET routes, and the
writes of its POST routes. This module knows no HTTP: a method takes checked values, and returns plain data or raises
Refusal.

A write has two steps. `preview` runs the operation as a dry run and keeps what it saw: the session, the action, the
exact input, the HEAD commit and a digest of the whole dry run. `commit` takes the id of that preview, one time, within
PREVIEW_SECONDS. Under the ledger lock it runs the dry run again; when HEAD or the digest is another one, it writes
nothing and gives a new preview. Else it runs the operation for real, with one git commit.

- ALLOWLIST is the only list of actions: no lock, snapshot, task, plugin or books.yaml. An operation is found by its
  name in the registry of the repo, and only one of bookbot itself counts, never one of a plugin or of the repo. One
  that this bookbot does not have gives `action-unavailable`.
- The server sets `root`, `book`, `commit`, `dry_run`, `trigger` and the confirmation word (SERVER_KEYS). A request that
  has one of them is refused.
- One write at a time in this process (`gate`), besides the ledger lock. A refresh runs the steps in child processes,
  and tells them with an env variable that the lock is held. That variable is of the whole process: with no gate,
  another thread would read it and write with no lock.
- One book. A repo can have more than one, and Undo and the refresh are of the whole repo. So the last change can be
  taken back only when each of its files is of the book of this server, and a bank counts only when it writes there.
- The currency of the household only (`_household_only`): no other currency, no cost and no price, also in what an undo
  takes away or brings back. A book that does not name exactly one currency changes in no such way.
- A bank or a file is read by a connector of bookbot itself (BANKS). The list of the steps is filtered as data, before
  any other connector is looked up or imported (bank_pipeline). A refresh runs no command of sources.yaml, and it saves
  exactly what the connector of its step wrote, and its log (_Refresh).
- The preview says all of it (sentences_of): a long text goes on in the next line, and nothing is cut off. What cannot
  be shown in full is refused. An account has its name to show. A text of a person stays as it is (Ready).
- An error is a code and a fixed sentence (Refusal). The text of an exception never comes out: it can hold a path or
  bank text. `explain` picks the sentence.
- The setup token and the access URL of SimpleFIN go from the request to the keyring of the system. They are in no
  answer, no job, no log and no exception.
- The jobs (a check of one bank or of all, the accounts of a new connection, the morning check) are in
  bookbot.fava.household_jobs, and what the pages Data & Connections and Settings show is in bookbot.fava.connections.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, NamedTuple, NoReturn

import yaml
from beancount.core import data as bc
from pydantic import PrivateAttr

from bookbot import ops
from bookbot.config import CONFIG_NAME, load_books, names_of
from bookbot.dashboards import custom, prefs
from bookbot.dashboards.custom import PAGE_OPS, ShortForm, plain_yaml
from bookbot.edit import core
from bookbot.edit import ops as edit_ops
from bookbot.edit.core import Ledger
from bookbot.generated import ignored_folder, replace_bytes, replace_file
from bookbot.periods.ops import book_of
from bookbot.pipeline import gitfiles
from bookbot.pipeline.sources import SOURCES_NAME, Pipeline, Step
from bookbot.security import redact
from bookbot.write.lock import LedgerBusy, ledger_lock

ALLOWLIST = ("plan.apply", "cash.add", "review.decide", "tx.edit", "tx.add", "accounts.add", "rules.add",
             "changes.undo", "prefs.save", "pages.reset", "sources.add", "simplefin.connect")
SERVER_KEYS = frozenset({"root", "book", "commit", "dry_run", "confirm", "trigger", "surface"})
REFRESH = "refresh"  # The action of the preview of a refresh job. It is not in ALLOWLIST: `commit` never takes it.
PREVIEW_SECONDS = 10 * 60
PREVIEWS_MAX = 200
FRESH_NS = 2 * 10**9  # A file with a change this new is read again for the next answer.
PAGE = 50  # The default lines of one page of `waiting`.
PAGE_MAX = 500  # The most lines that one page of `waiting` may return.
SURE_TIMES = 3  # A store with this many earlier lines, all in one category, has a suggestion that can be accepted.
MEET_DAYS = 10  # The two sides of a payment between two accounts of the household are at most this far apart.
SENTENCE_MAX = 500  # A longer one goes on in the next line.
SENTENCES_MAX = 2000  # A change that needs more lines than a person can look through is refused, never cut.
UPLOAD_TYPES = ("csv", "ofx", "qfx", "qbo", "qif")
UPLOAD_MAX = 20 * 1024 * 1024
UPLOADS = "uploads"  # The staging folder, in the state folder (.ingest/).
UPLOADS_KEPT = 20  # The files of one session. One more is refused: no file that waits goes away for another one.
UPLOAD_SECONDS = 24 * 3600  # A staged file that is older goes at the next start.
UPLOADS_LIST = "staged.json"  # The names of the files that a server put in the staging folder. Only those ever go.
UPLOADS_HEAD = {"app": "bookbot", "list": "uploads", "version": 1}  # In that list: another file is not of bookbot.
UPLOAD_NAME = re.compile(rf"[0-9a-f]{{32}}\.(?:{'|'.join(UPLOAD_TYPES)})")
BANKS = ("simplefin", "csv", "ofx", "qif")  # The connectors that the browser may use: bookbot's own, for a bank.
STEP_RUN = "bookbot.connectors.run"  # The command of a step (runner.connector_command).
SAVE = "household-save"  # The note of the change that is saved now, in the same place (household_jobs.noted_save).
WORK = "household-job"  # The folder of the refresh that runs, in the state folder (household_jobs.work_folder).
MADE_ENV = "BOOKBOT_STEP_FILES"  # For the process of a step: the file for the list of what it writes (_Refresh).
# The settings of the pipeline that a refresh of the browser does not use: globs of a person, and commands.
NOT_USED: dict[str, Any] = {
    "writes": [],
    "preflight": [],
    "checks": [],
    "pre_commit": [],
    "push": False,
    "pre_pull": False,
    "derived_files": [],
    "commit_failed_log": False,
    "preflight_grace_days": 0,
    "log_dir": "",
    "log_copies": [],
}
JOBS_KEPT = 50
UPDATE_GATE_OPEN = False  # An install from the browser waits for a check on a real Windows PC.
SIMPLEFIN_SECRET = "keychain:bookbot-simplefin"  # The reference of the docs, when no step names one.
OTHER_BOOK = "Another book uses this bank connection, so it cannot change here."

# code -> (HTTP status, the sentence when there is no better one).
CODES = {
    "session-ended": (403, "Your session ended. Load the page again."),
    "changed-since-preview": (409, "The books changed after the preview, so nothing was saved. Look at the new "
                              "preview."),
    "busy": (409, "Another change of the books is in progress. Try again in a moment."),
    "check-failed": (422, "The checks of the books did not pass, so nothing was saved."),
    "action-unavailable": (409, "This version of bookbot cannot do that yet."),
    "closed-period": (422, "That day is in a closed month or year, so it cannot change here."),
    "not-allowed": (403, "This page cannot do that."),
    "update-gated": (403, "bookbot does not install an update from the browser yet. Update it the way you "
                           "installed it."),
}


class Refusal(Exception):
    """A request that is not done. code: one of CODES. sentence: plain words, with no path and no bank text."""

    def __init__(self, code: str, sentence: str = "", status: int = 0, **extra: Any) -> None:
        self.code, self.extra = code, extra
        self.status = status or CODES[code][0]
        self.sentence = sentence or CODES[code][1]
        super().__init__(f"{code}: {self.sentence}")


def refuse(code: str, sentence: str = "", status: int = 0) -> NoReturn:
    raise Refusal(code, sentence, status)


# (what the message of an operation holds, code, sentence). The first match counts. The sentences are fixed texts.
NOT_SAVED_YET = ("The books folder has a change that is not saved in its history yet. Save it or take it back first, "
                 "then try again.")
STAGED_DRAFT = ("The file of the pages has a version that is staged for the next save in the history, and it is not "
                "the one in the folder. It would be lost. Commit it or unstage it first (git restore --staged), then "
                "try again.")
NO_CURRENCY = ("Your books do not say which one currency they use (operating_currency), so bookbot cannot change this "
               "here. Nothing was changed.")
OTHER_CONNECTORS = ("The list of your banks and files (sources.yaml) names a connector that is not of bookbot, so "
                    "this page adds no rule. Add it with the rules.add command.")
SHORT_FORMS = ("The list of your banks and files (sources.yaml) uses the short forms & and * of YAML. This page does "
               "not read them, so it adds no rule. Add it with the rules.add command.")
RULES_SHORT_FORMS = ("The file with the rules for new lines uses the short forms & and * of YAML. This page does not "
                     "read them, so nothing was changed.")
RULES_UNREAD = "The file with the rules for new lines could not be read, so nothing was changed."
MAPPINGS_SHORT_FORMS = ("The file that says where the lines of your banks go (mappings.yaml) uses the short forms & "
                        "and * of YAML. This page does not read them. Write each value in full.")
MAPPINGS_UNREAD = "The file that says where the lines of your banks go (mappings.yaml) could not be read."
ODD_PLACES = ("The settings of the refresh (sources.yaml) name a place for its log or its state that this page may not "
              "write to, so it does not run.")
CHANGED_WHILE = ("A file of the books changed while the refresh ran, so the refresh saved nothing in the history. That "
                 "change is still there. Look at it, then try again.")
ODD_LIST = ("bookbot could not read its list of the uploaded files, so it did not take this file. Nothing was changed. "
            "Move the file staged.json out of the folder for uploads, then try again.")
OTHER_BANKS = ("The list of your banks and files (sources.yaml) names a connector that is not of bookbot, so this page "
               "adds no bank file. Add it with the sources.add command.")
EARLIER_LINES = ("The check would change lines that are in your books already, so it added nothing. Check this bank "
                 "yourself, and look at what it says.")
MEND = ("Undo the last change if it made this, or ask the person who helps you with the computer to run: bookbot "
        "check.all")
OTHER_MONEY = ("This one has another currency than your household, or it is an investment, so it cannot change here. "
               "Nothing was changed.")
# How a claim of a SimpleFIN token can fail: (the sentence, the HTTP status).
CLAIM_FAILED = {
    "blocked": ("The SimpleFIN site blocked this program. Your token is probably still good: do not make another one.",
                502),
    "used": ("SimpleFIN refused the token: it was used before, or it does not exist. If you did not use it, someone "
             "else may have. Turn it off at SimpleFIN and make a new one.", 502),
    "no answer": ("SimpleFIN did not answer as it should, so there is no connection yet. Try again later.", 502),
    "not kept": ("The keyring of this computer did not keep the access, so there is no connection. The token is used "
                 "up: make a new one at SimpleFIN when the keyring works.", 500),
}
EXPLAIN = tuple((re.compile(pattern, re.I | re.S), code, sentence) for pattern, code, sentence in (
    (r"ledger is busy|Try again when it is done|another git program", "busy", ""),
    (r"locked (?:year|month|period)|closed (?:period|year|month)", "closed-period", ""),
    (r"changed since it was listed|the file changed|changed while it was read|not as you saw it|no \w+ with the "
     r"import_id|earlier plan edited", "changed-since-preview",
     "The books changed after this page was loaded. Load the page again."),
    (r"the books changed since then", "changed-since-preview",
     "Something else changed in the books after that, so nothing was taken back."),
    (r"load errors?", "check-failed", "The books have a problem that must be fixed first. Open the help page."),
    (r"has a staged version", "not-allowed", STAGED_DRAFT),
    (r"not committed", "not-allowed", NOT_SAVED_YET),
    (r"not a git repo|not its top level|commit is refused", "not-allowed",
     "The books folder keeps no history of its own (git), so nothing can be saved or taken back here."),
    (r"preferences file", "not-allowed", "Your settings file could not be read, so bookbot did not write over it."),
    (r"custom.dashboards|pages file", "not-allowed", "The file of the pages could not be read or changed."),
    (r"add up to|do not balance", "not-allowed", "The parts do not add up to the total."),
    (r"is an investment|has an exchange rate or a price|more than one currency", "not-allowed", OTHER_MONEY),
    (r"does not have one bank or card side|nothing would say which side", "not-allowed",
     "This one is between two of your own accounts, so it cannot change here."),
    (r"is not a withdrawal", "not-allowed", "This is not cash that you took out of the bank."),
    (r"the bank wrote no name|when the bank gives no name", "not-allowed",
     "The bank wrote no name for this one, so bookbot cannot know the next one. Sort such lines one by one."),
    (r"is not a new category", "not-allowed", "This name cannot be a category. Choose another one."),
    (r"would not change|nothing to change|nothing would change", "not-allowed", "There is nothing to change."),
    (r"would be too big", "not-allowed", "These are more settings than the settings file can hold."),
    (r"does not wait for a decision", "not-allowed", "This line is sorted already. Load the page again."),
    (r"no open entry|opens on|was closed on", "not-allowed", "The books have no such category or account on that day."),
    (r"is an account of the book already", "not-allowed", "There is an account or a category with this name already."),
    (r"is for the payee", "not-allowed", "There is a rule for this store already."),
    (r"cannot undo|undoing the commit|the undo did not", "not-allowed", "The last change cannot be taken back here."),
    (r"bad input", "not-allowed", "The page sent something that bookbot does not accept, so nothing was changed."),
    (r"two accounts of the bank go to one", "not-allowed", "Two accounts of the bank cannot go to one account of the "
     "books."),
    (r"has lines from another source in the same days", "not-allowed", "This account has lines from another source in "
     "the same days, so each line would come two times. Choose a new account for it."),
    (r"no saved answer of the bank|not in the last answer of the bank", "changed-since-preview", "The list of the "
     "accounts is not of now. Ask for the accounts again."),
    (r"another currency than the books", "not-allowed", OTHER_MONEY),
    (r"is not an open bank or card account", "not-allowed", "That is not an open bank or card account of your books."),
    (r"is not one of the book \S+ alone", "not-allowed", "Another book uses this bank connection, so it cannot change "
     "here."),
    (r"SimpleFIN connection already", "not-allowed", "SimpleFIN is connected already. Load the page again."),
    (r"a name may hold no HTML|the name has a character|the name is 1 to 60|the name has 5 digits", "not-allowed",
     "This name cannot be used. Take letters, digits and spaces, at most 60, and no account number."),
    (r"reads no (?:CSV|OFX) file in|no OFX file in|no preset reads|file names? \w+ accounts?|a row of the file names",
     "not-allowed", "bookbot cannot read this file as it is. Ask for help with it: it needs a setup by hand."),
    (r"feeds \S+ with the same connector", "not-allowed", "You have this bank and this account already. Add the file "
     "to that bank."),
    (r"cannot edit this form of sources|sources.yaml (?:could not be read|does not load)|there is no sources.yaml",
     "check-failed", "The list of your banks and files (sources.yaml) has a form that this page cannot change."),
    (r"did not end in time", "check-failed", "Saving took too long, so nothing was changed. Try again."),
))


def explain(message: str) -> Refusal:
    """The refusal for the message of an operation: a fixed sentence, never the message itself."""
    for fixed in (gitfiles.NO_IDENTITY, gitfiles.NO_SIGNING):  # Written by bookbot, with the way out in them.
        if fixed in message:
            return Refusal("check-failed", fixed[0].upper() + fixed[1:] + ".")
    if gitfiles.HOOK_REFUSED in message:
        return Refusal("check-failed", "A check of the books folder refused the save, so nothing was changed.")
    for pattern, code, sentence in EXPLAIN:
        if pattern.search(message):
            return Refusal(code, sentence)
    return Refusal("not-allowed", "bookbot could not do that, and nothing was changed.")


# Texts for a person

ACCOUNT_IN_TEXT = re.compile(r"\b(?:Assets|Liabilities|Equity|Income|Expenses)(?::[A-Z0-9][A-Za-z0-9-]*)+")
ARROW = re.compile(rf"\s*->\s*(?=\(no category\)|{ACCOUNT_IN_TEXT.pattern})")  # In a preview line of an operation.
SUBJECTS = tuple((re.compile(pattern), words) for pattern, words in (
    (r"^bookbot review\.decide: 1 ", "Sorted 1 line"),
    (r"^bookbot review\.decide: (\d+) ", r"Sorted \1 lines"),
    (r"^bookbot tx\.edit", "Changed a transaction"),
    (r"^bookbot tx\.add", "Added a transaction"),
    (r"^bookbot accounts\.add", "Added an account or a category"),
    (r"^bookbot rules\.add", "Added a rule for a store"),
    (r"^bookbot plan\.apply", "Saved your changes"),
    (r"^bookbot cash\.add", "Recorded cash"),
    (r"^bookbot prefs\.save", "Changed the settings of the pages"),
    (r"^bookbot pages\.reset", "Put the standard pages back"),
    (r"^bookbot pages\.upgrade", "Updated the standard pages"),
    (r"^bookbot pages\.undo", "Went back to the pages from before"),
    (r"^bookbot dashboards\.save", "Saved a page of your own"),
    (r"^bookbot dashboards\.remove", "Removed a page of your own"),
    (r"^bookbot simplefin\.connect", "Connected a bank"),
    (r"^bookbot sources\.add", "Added a bank or a card"),
    (r"^bookbot (?:mapping|sources)\.", "Changed how a bank or card is read"),
    # The first commit of the books, in the words of README.md and of the guides.
    (r"^(?:bookbot init\b.*|bookbot demo|The demo books|Start the books)$", "Initial setup"),
    (r"^Add the imports of the refresh", "Added new lines from a bank or a file"),
))


def change_words(subject: str) -> str:
    """The subject of a commit in plain words. A subject that bookbot did not write is shown as it is."""
    inner = re.fullmatch(r'Revert "(.*)"', subject, re.S)
    if inner:
        return "Took back: " + change_words(inner.group(1))
    if subject.startswith("Put it back: "):  # The undo of an undo (bookbot.edit.history, PUT_BACK).
        return "Put back: " + change_words(subject.removeprefix("Put it back: "))
    for pattern, words in SUBJECTS:
        found = pattern.match(subject)
        if found:
            return found.expand(words)
    return "Changed outside these pages: " + redact(" ".join(subject.split()))[:120]


def full_name(account: str) -> str:
    """The whole account in plain words: "Expenses:Car:Fuel" is "Expenses > Car > Fuel"."""
    return prefs.full_name(account)


class Ready(str):
    """A line that is ready to show: its accounts have their names already, and the text of a person in it (a payee, a
    note) stays as it is, also when it looks like an account."""


def change_detail(subject: str) -> str:
    """What a save of many things did, from the subject that bookbot gave its commit: "changed 2 entries and added 1
    rule". "" for any other change."""
    found = re.search(r"(?:^|: |\")bookbot (?:plan\.apply|cash\.add): ([a-z0-9 ,]+)\"*$", subject)
    return found.group(1) if found else ""


def shown_names(names: dict[str, str]) -> Callable[[str], str]:
    """account -> its name to show, with the whole account after it when another one has the same name."""
    owners: dict[str, set[str]] = {}
    for account, name in names.items():
        owners.setdefault(name.casefold(), set()).add(account)

    def shown(account: str) -> str:
        name = names.get(account) or prefs.plain_name(account)
        return f"{name} ({full_name(account)})" if owners.get(name.casefold(), set()) - {account} else name

    return shown


def plain_text(text: str, shown: Callable[[str], str]) -> list[str]:
    """A line of a dry run with no account syntax: each account by its name to show. A long one gives more lines: no
    word goes away."""
    text = ARROW.sub(" goes to ", text)
    text = " ".join(ACCOUNT_IN_TEXT.sub(lambda m: shown(m.group()), text).split())
    return textwrap.wrap(text, SENTENCE_MAX, break_on_hyphens=False)


def ready_text(text: str) -> list[str]:
    """A Ready line in parts of at most SENTENCE_MAX characters. Joined, they are the whole text."""
    text = " ".join(text.splitlines())
    out = []
    while len(text) > SENTENCE_MAX:
        cut = text.rfind(" ", 1, SENTENCE_MAX) + 1 or SENTENCE_MAX
        out.append(text[:cut])
        text = text[cut:]
    return [*out, text] if text.strip() else out


Shown = Callable[[str], str]  # An account -> its name to show.


def with_names(text: str, shown: Shown) -> str:
    """A text of bookbot itself, with the name of each account in it."""
    return ACCOUNT_IN_TEXT.sub(lambda m: shown(m.group()), text)


def _new_entry(given: dict, currency: str, shown: Shown) -> list[str]:
    """What tx.add does, one line for each part of the entry. The dry run took the input, so it is right."""
    rows = [(str(p.get("account", "")).strip(), str(p.get("amount") or "").strip(),
             str(p.get("currency") or "").strip() or currency) for p in given.get("postings") or []]
    rest = -sum((Decimal(amount) for _, amount, _ in rows if amount), Decimal(0))
    said = [f"A new transaction on {str(given.get('date', '')).strip()}: \"{str(given.get('payee', '')).strip()}\"."]
    if str(given.get("narration") or "").strip():
        said.append(f"What it was: \"{str(given['narration']).strip()}\".")
    for account, amount, ccy in rows:
        said.append(f"{shown(account)}: {core.amount_text(Decimal(amount) if amount else rest)} {ccy}")
    return said + (["It will wait for you to say what it is."] if given.get("flag") == "!" else [])


def _new_account(given: dict, out: dict, currency: str) -> list[str]:
    """What accounts.add does. The day comes from its dry run: it picks one when none is given."""
    account = str(given.get("account", "")).strip()
    day = str((out.get("previews") or [""])[0])[:10]
    ccy = str(given.get("currency") or "").strip() or currency
    said = [f"A new {'category' if account.startswith(core.CATEGORY) else 'account'}: {full_name(account)}.",
            f"It opens on {day}" + (f", in {ccy}." if ccy else ".")]
    note = str(given.get("note") or "").strip()
    return said + ([f'Its note: "{note}".'] if note else [])


def _new_rule(given: dict, out: dict, shown: Shown) -> list[str]:
    """What rules.add does."""
    payee, account, note = (str(given.get(k) or "").strip() for k in ("payee", "account", "note"))
    paid_with = ", ".join(shown(str(a)) for a in given.get("accounts") or []) or "any account"
    said = [f'New lines from "{payee}" on {paid_with} will go to {shown(account)}, refunds too.',
            f"{out.get('matched_count', 0)} transactions in the books have this name. They stay as they are."]
    if out.get("conflict_count"):
        said.append(f"{out['conflict_count']} of them went somewhere else.")
    if out.get("also_matching"):
        said.append("The books have another rule that takes this store too. The new rule comes first.")
    return said + ([f'Its note: "{note}".'] if note else [])


LOOKS_ALIKE = re.compile(r"(?:Note: )?this looks like an entry that the books have already: ")
NEW_FILE = re.compile(r"\S.* is a new file \(an include of .* loads it\)")


def _note(text: str, shown: Shown) -> str:
    """A thing to look at, of edit/ops. Only the one about a like entry has a text of a person, and it names no
    account."""
    if NEW_FILE.fullmatch(text):  # It names two files.
        return "This is the first transaction of that year here, so bookbot makes a new file for the year."
    return text if LOOKS_ALIKE.match(text) else with_names(text, shown)


def _decided(lines: list[str], given: dict, shown: Shown) -> dict[str, str]:
    """Each line of the dry run of review.decide -> how to show it: "DAY  PAYEE  AMOUNT  -> ACCOUNT", then the new
    narration when one is given."""
    rows = [str(d.get("narration") or "").strip() for d in given.get("decisions") or []]
    out = {}
    for line, narration in zip([x for x in lines if not x.startswith("Note: ")], rows, strict=False):
        tail = f'  (narration "{narration}")' if narration else ""
        head, _, account = line.removesuffix(tail).rpartition("  -> ")
        payee, _, amount = head[10:].strip().rpartition("  ")
        out[line] = " ".join(x for x in (head[:10], payee, amount, "goes to", shown(account)) if x) + (
            f'. What it was: "{narration}"' if narration else "")
    return out


LEG = re.compile(r"(\S+)(?: (-?[0-9.]+) (\S+))?")  # A posting in core.one_line.


def _edited(line: str, shown: Shown) -> str:
    """A line of the dry run of tx.edit. "Before: " and "After:  " have the entry (core.one_line): its text, and then
    its postings in the last brackets. A posting with no amount gets the rest, as Beancount books it."""
    if line.startswith("The line no longer waits"):
        return "The line no longer waits."
    if not line.startswith(("Before: ", "After: ")):
        return _note(line, shown)
    text, _, legs = line.removesuffix("]").rpartition("  [")
    entry, rows = text[7:].strip(), [LEG.fullmatch(leg) for leg in legs.split("; ")]
    found = [(m.group(1), m.group(2), m.group(3)) for m in rows if m is not None]
    if len(found) != len(rows):
        legs = with_names(legs, shown)
    else:
        legs = "; ".join(_filled([(shown(a), Decimal(n) if n else None, c or "") for a, n, c in found]))
    return f"{text[:7].strip()} {entry[:10]} {entry[10:].strip()} [{legs}]"


def _filled(legs: list[tuple[str, Decimal | None, str]]) -> list[str]:
    """Each posting (the name of its account, its number, its currency) as a text. When one has no number, and the
    others have one currency, it is the rest of them."""
    known = [n for _, n, _ in legs if n is not None]
    currencies = {c for _, n, c in legs if n is not None}
    rest = f" {core.amount_text(-sum(known, Decimal(0)))} {min(currencies)}" if (
        len(currencies) == 1 and len(known) == len(legs) - 1) else ""
    return [f"{name} {number} {currency}" if number is not None else name + rest for name, number, currency in legs]


# What an undo takes away and brings back

Versions = tuple[Counter, Counter, dict[str, Any]]


def _versions(root: Path, file: str) -> Versions:
    """The entries of a ledger file before the newest commit and in it, by their printed form (how many of each), and
    one entry of each form. The log of a refresh is left out: it is no entry of the household."""
    from beancount.parser import parser, printer

    from bookbot.edit.history import UNDOABLE_CUSTOM

    entries: dict[str, Any] = {}
    counts = []
    for rev in ("HEAD^", "HEAD"):
        got = core.git(root, "show", f"{rev}:{file}")
        texts = [(printer.format_entry(e), e) for e in parser.parse_string(got.stdout if got.returncode == 0 else "")[0]
                 if not (isinstance(e, bc.Custom) and e.type in UNDOABLE_CUSTOM)]
        entries.update(texts)
        counts.append(Counter(text for text, _ in texts))
    return counts[0], counts[1], entries


def _entry_words(e, shown: Shown) -> str:
    """A whole entry in one line. A posting with no amount in the file gets the rest, as Beancount books it."""
    from beancount.parser import printer

    if isinstance(e, bc.Open):
        what = "category" if e.account.startswith(core.CATEGORY) else "account"
        note = str((e.meta or {}).get("note") or "")
        return (f"the {what} {shown(e.account)}, open from {e.date}"
                + (f", in {', '.join(e.currencies)}" if e.currencies else "")
                + (f' (its note: "{note}")' if note else ""))
    if isinstance(e, bc.Balance):
        return f"the balance of {shown(e.account)} on {e.date}: {e.amount.number} {e.amount.currency}"
    if isinstance(e, bc.Note):
        return f'the note of {e.date} on {shown(e.account)}: "{e.comment}"'
    if not isinstance(e, bc.Transaction):
        return with_names(" ".join(printer.format_entry(e).split()), shown)
    legs = []
    for p in e.postings:
        number, currency = (getattr(p.units, key, None) for key in ("number", "currency"))
        legs.append((shown(p.account), number if isinstance(number, Decimal) else None,
                     currency if isinstance(currency, str) else ""))
    who = " / ".join(x for x in (e.payee, e.narration) if x) or "(no payee)"
    marks = "".join([*(f" #{t}" for t in sorted(e.tags or ())), *(f" ^{x}" for x in sorted(e.links or ()))])
    return f"{e.date} {'! ' if e.flag == '!' else ''}{who}{marks} [{'; '.join(_filled(legs))}]"


def _one_entry(a, b) -> bool:
    """Two versions of one transaction: the same day, and the same id of the bank, name or bank side."""
    if not (isinstance(a, bc.Transaction) and isinstance(b, bc.Transaction)) or a.date != b.date:
        return False
    ids = [str((e.meta or {}).get("import-id") or "") for e in (a, b)]
    sides = [sorted((p.account, core.amount_line(p)) for p in core.funding(e)) for e in (a, b)]
    return ids[0] == ids[1] if any(ids) else (a.payee, a.narration) == (b.payee, b.narration) or sides[0] == sides[1]


def _details(now, then) -> list[str]:
    """The metadata that differs between two versions of an entry."""
    new, old = ({k: v for k, v in (e.meta or {}).items() if k not in ("filename", "lineno") and k[:2] != "__"}
                for e in (now, then))
    return [f'Its detail "{k}" goes back to "{old[k]}".' if k in old else f'Its detail "{k}" goes away: "{new[k]}".'
            for k in sorted({*new, *old}) if new.get(k) != old.get(k)]


def _undone(root: Path, files: list[str], shown: Shown) -> list[str]:
    """All that an undo of HEAD takes away or brings back, with each posting. (The preview of changes.undo names three
    entries, in short.)"""
    said: list[str] = []
    for file in files:
        before = len(said)
        if file.endswith(".beancount"):
            old, new, entries = _versions(root, file)
            gone, back = ([entries[text] for text in rows.elements()] for rows in (new - old, old - new))
            for e in back:
                same = next((x for x in gone if _one_entry(x, e)), None)
                if same is None:
                    said.append(f"Comes back: {_entry_words(e, shown)}")
                    continue
                gone = [x for x in gone if x is not same]
                now, then = _entry_words(same, shown), _entry_words(e, shown)
                said += [f"This will change back: {now}", f"To this: {then}"] if now != then else [
                    f"The details of this will change back: {then}", *_details(same, e)]
            said += [f"Goes away: {_entry_words(e, shown)}" for e in gone]
        elif file.endswith((".yaml", ".yml")):
            said += _undone_rules(root, file, shown)
        else:
            said.append("The notes of your decisions go back to how they were before the last change.")
        if len(said) == before and file.endswith(".beancount"):
            said.append("A comment or the log of a refresh goes back in a file of the books. No transaction changes "
                        "there.")
    return said


def _undone_rules(root: Path, file: str, shown: Shown) -> list[str]:
    """What an undo of HEAD does to a file with the rules for new lines. A file that cannot be read, or that has an
    anchor or an alias, is not compared."""
    unknown = ["The rules for new lines go back to how they were before the last change."]
    found: list[dict[str, dict]] = []
    for rev in ("HEAD^", "HEAD"):
        got = core.git(root, "show", f"{rev}:{file}")
        try:
            data = plain_yaml(got.stdout if got.returncode == 0 else "")
            rules = data.get("rules") if isinstance(data, dict) else None
            rules = [r for r in rules if isinstance(r, dict)] if isinstance(rules, list) else []
            found.append({str(r.get("id")): r for r in rules})
        except (yaml.YAMLError, ValueError, RecursionError):
            return unknown
    old, new = found
    said = []
    for what, rows, others in (("goes away", new, old), ("comes back", old, new)):
        for rule in (r for k, r in rows.items() if others.get(k) != r):
            if isinstance(rule.get("payee_exact"), str) and isinstance(rule.get("to"), str):
                said.append(f'The rule for new lines from "{rule["payee_exact"]}" {what}. It sends them to '
                            f"{shown(rule['to'])}.")
    return said or unknown


def sentences_of(name: str, out: dict, names: dict[str, str], given: dict, currency: str, root: Path) -> list[str]:
    """All that a real run does, in plain sentences: the ones of the operation, else its input or its preview lines in
    plain words. Refusal when there is nothing to say, or too much to read."""
    shown = shown_names(names)
    said = [str(s) for s in out.get("sentences") or []]
    lines = [str(p) for p in out.get("previews") or [] if not str(p).startswith("File: ")]
    if said:
        pass
    elif name == "tx.add":
        said = _new_entry(given, currency, shown)
    elif name == "accounts.add":
        said = _new_account(given, out, currency)
    elif name == "rules.add":
        said = _new_rule(given, out, shown)
    elif name == "review.decide":
        decided = _decided(lines, given, shown)
        said = [decided[x] if x in decided else _note(x, shown) for x in lines]
    elif name == "tx.edit":
        said = [_edited(x, shown) for x in lines]
    elif name == "changes.undo":
        said = _undone(root, [str(f) for f in out.get("files") or []], shown)
    else:
        return _shown_in_full(lines, names)
    return _shown_in_full([Ready(x) for x in said], names)


def warnings_of(name: str, out: dict, names: dict[str, str], given: dict) -> list[str]:
    """The warnings of a dry run, with no path and no text of an error."""
    shown = shown_names(names)
    lines = [str(w) for w in out.get("warnings") or []]
    if name == "rules.add":  # About sources.yaml. The words of the operation are for a person at a terminal.
        unread = any(x.startswith("cannot read ") for x in lines)
        lines = [("The list of your banks and files could not be read, so bookbot does not know if one of them uses "
                  "this rule." if unread else "No bank or file uses the rules of this book yet, so the rule decides "
                  "nothing for now.")] if lines else []
    elif name == "review.decide":
        decided = _decided([str(p) for p in out.get("previews") or []], given, shown)
        lines = [next((f"{decided[p]}: {_note(x[len(p) + 2:], shown)}" for p in decided if x.startswith(f"{p}: ")),
                      _note(x, shown)) for x in lines]
    elif name in ("tx.add", "tx.edit"):
        lines = [_note(x, shown) for x in lines]
    return _shown_in_full([Ready(x) for x in lines], names, False)


def _shown_in_full(lines: list[str], names: dict[str, str], needed: bool = True) -> list[str]:
    """The lines in plain words. Refusal when they are too many to read, or when there is none and one is needed."""
    shown = shown_names(names)
    out = [part for line in lines for part in (ready_text(line) if isinstance(line, Ready) else
                                               plain_text(line, shown))]
    if len(out) > SENTENCES_MAX or (needed and not out):
        refuse("not-allowed", "bookbot cannot show here all that this would change, so it does not do it.")
    return out


# The books of the household


def bank_side(e):
    """The posting that an entry is paid from or comes in to: the bank or the card; with none, the cash or the transfer
    account that the money left."""
    side = core.funding(e)
    own = [p for p in side if not core.is_transfer_target(p.account)]
    left = [p for p in side if isinstance(getattr(p.units, "number", None), Decimal) and p.units.number < 0]
    return next(iter(own or left or side), None)


def bank_pipeline(root: Path) -> Pipeline | None:
    """The pipeline of the repo with only the steps that the browser may know (BANKS), or None when there is no
    sources.yaml. The steps are filtered as data: to check a step, the pipeline imports its connector, and one of a
    plugin or of the repo is code that no page may start. Refusal when the file cannot be read."""
    path = root / SOURCES_NAME
    if not path.is_file():
        return None
    try:
        raw = plain_yaml(path.read_text(encoding="utf-8")) or {}
        if isinstance(raw, dict) and isinstance(raw.get("steps"), list):
            ids = [s.get("id") for s in raw["steps"] if isinstance(s, dict)]
            banks = [s for s in raw["steps"] if isinstance(s, dict) and s.get("connector") in BANKS]
            if any(ids.count(s.get("id")) > 1 for s in banks):
                raise ValueError("two steps have one id")
            # What a step needs is no part of a refresh of that step alone.
            raw["steps"] = [{k: v for k, v in s.items() if k != "needs"} for s in banks]
            plain_mappings(root, banks)
        return Pipeline.model_validate(raw, context={"root": root})
    except (ValueError, TypeError, OSError, RecursionError, yaml.YAMLError):
        pass
    raise Refusal("check-failed", "The list of your banks and files could not be read.")


def plain_mappings(root: Path, steps: Iterable[dict]) -> None:
    """Refusal when the mappings file of one of these steps has an anchor or an alias, or is not YAML. check_options
    reads it with a loader that takes aliases, and goes through all of it, so no step is checked before this. A path
    that leads out of the books folder is not opened: check_options refuses it."""
    options = [s["options"] for s in steps if isinstance(s.get("options"), dict)]
    for name in dict.fromkeys(o["mappings"] for o in options if isinstance(o.get("mappings"), str)):
        try:
            path = (root / name).resolve()
            if path.is_relative_to(root.resolve()) and path.is_file():
                plain_yaml(path.read_text(encoding="utf-8"))
        except ShortForm:
            raise Refusal("check-failed", MAPPINGS_SHORT_FORMS) from None
        except (OSError, ValueError, RecursionError, yaml.YAMLError):
            raise Refusal("check-failed", MAPPINGS_UNREAD) from None


def step_digest(pipeline: Pipeline, step: Step) -> str:
    """What the browser saw of a step: its definition and the settings of the refresh, without the ones that a refresh
    of the browser does not use (NOT_USED)."""
    return digest_of({"step": step.model_dump(), "settings": pipeline.pipeline.model_dump(exclude=set(NOT_USED))})


def foreign_connector(root: Path) -> bool:
    """True when a step of sources.yaml names a connector that is not of bookbot, or when the steps are no plain list.
    It reads the file as data: whoever reads the list with load_pipeline looks up each connector, and imports it.
    Refusal for a file with an anchor or an alias: load_pipeline can read it, and this function does not."""
    from bookbot.plugins import builtin_connectors

    try:
        raw = plain_yaml((root / SOURCES_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except ShortForm:
        raise Refusal("not-allowed", SHORT_FORMS) from None
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        return False  # load_pipeline cannot read it either, so it looks nothing up.
    steps = raw.get("steps") if isinstance(raw, dict) else None
    if steps is None:
        return False
    ours = builtin_connectors()
    return not isinstance(steps, list) or any(not isinstance(s, dict) or not (
        s.get("connector") in (None, "") or isinstance(s["connector"], str) and s["connector"] in ours) for s in steps)


def plain_rules(paths: Iterable[Path]) -> None:
    """Refusal when one of these files with rules has an anchor or an alias, or is not YAML. The operations and the
    connectors read them with a loader that takes aliases, so nothing that uses a rule runs before this."""
    for path in dict.fromkeys(paths):
        try:
            if path.is_file():  # Whoever needs a file that is not there says so.
                plain_yaml(path.read_text(encoding="utf-8"))
        except ShortForm:
            raise Refusal("not-allowed", RULES_SHORT_FORMS) from None
        except (OSError, ValueError, RecursionError, yaml.YAMLError):
            raise Refusal("check-failed", RULES_UNREAD) from None


def used_elsewhere(pipeline: Pipeline | None, ours: Iterable[Step], reference: str = SIMPLEFIN_SECRET) -> bool:
    """True when a SimpleFIN connection of another book keeps its access under this reference. ours: the steps of the
    book of this server."""
    mine = {s.id for s in ours}
    return any(s.id not in mine and (s.secret or SIMPLEFIN_SECRET) == reference
               for s in (pipeline.steps if pipeline is not None else []) if s.connector == "simplefin")


class Dry(NamedTuple):
    """What a refresh of one step would do."""

    digest: str  # Of the step and of all that it would add.
    said: list[str]  # In plain sentences.
    new: int = 0
    waits: int = 0
    accounts: tuple[str, ...] = ()  # The accounts of the household with new lines.


def run_bank_step(argv: list[str]) -> int:
    """`python -m bookbot.fava.household_actions DIGEST ...`: one step of a refresh of the browser, in a process of its
    own, as bookbot.connectors.run runs it. It reads the steps as bank_pipeline does, and it stops when the step is not
    the one of the preview (DIGEST)."""
    from bookbot.connectors import ConnectorError, run

    def load(root: Path, step_id: str) -> tuple[Pipeline, Step]:
        try:
            pipeline = bank_pipeline(root)
        except Refusal as e:
            raise ConnectorError(e.sentence) from None
        step = next((s for s in pipeline.steps if s.id == step_id), None) if pipeline is not None else None
        if pipeline is None or step is None or step_digest(pipeline, step) != argv[0]:
            raise ConnectorError("the step changed after the preview")
        return pipeline, step

    def write(path, text: str, *, dry_run: bool = False) -> bool:
        """write_generated, which first notes the file and the digest of its new text, for the parent."""
        if not dry_run and made and real(path, text, dry_run=True):
            seen = json.loads(Path(made).read_text(encoding="utf-8"))
            seen[str(Path(path).resolve())] = custom.digest(text.encode("utf-8"))
            replace_file(made, json.dumps(seen))
        return real(path, text, dry_run=dry_run)

    made, real, first = os.environ.get(MADE_ENV, ""), run.write_generated, run.load_step
    run.load_step, run.write_generated = load, write
    try:
        return run.main(argv[1:])
    finally:
        run.load_step, run.write_generated = first, real


# The log of a refresh

LOG_KEYS = "kind|run|started|trigger|status|seconds|committed|summary|partial|alerts|not_due|step|name|counts|message"
LOG_ENTRY = re.compile(r'^\d{4}-\d{2}-\d{2} custom "ingest-(run|step)" "(?:[^"\\\n]|\\.)*"\n'
                       rf'(?:  (?:{LOG_KEYS}): "(?:[^"\\\n]|\\.)*"\n)+', re.M)


def is_log(text: str) -> bool:
    """True for a text that holds comments, includes and the entries of a run log only."""
    from beancount.parser import parser

    entries, errors, _ = parser.parse_string(text)
    lines = LOG_ENTRY.sub("", text.replace("\r\n", "\n") + "\n").splitlines()
    plain = all(x.startswith((" ", "\t", ";", "include ")) or " custom " in x for x in lines if x.strip())
    return plain and not errors and all(isinstance(e, bc.Custom) and e.type in ("ingest-run", "ingest-step")
                                        for e in entries)


def log_grew(old: bytes | None, new: bytes | None, keep: int) -> bool:
    """True when the runner alone can have made new from old: whole entries came at the end, and the oldest runs went
    away when there are more than `keep`. Any other difference (a comment, a changed entry) is of somebody else."""
    from bookbot.pipeline.runner import LOG_HEADER

    if old == new:
        return True
    if new is None:
        return False
    try:
        before, after = ((x or b"").decode("utf-8").replace("\r\n", "\n") + "\n" for x in (old, new))
    except UnicodeDecodeError:
        return False
    rest, left = ([x for x in LOG_ENTRY.sub("", t).splitlines() if x.strip()] for t in (before, after))
    if left != (rest if old is not None else LOG_HEADER.splitlines()):
        return False
    was, now = ([m.group() for m in LOG_ENTRY.finditer(t)] for t in (before, after))
    gone = next(n for n in range(len(was) + 1) if now[:len(was) - n] == was[n:])
    runs = sum(' custom "ingest-run" ' in x.split("\n", 1)[0] for x in now)
    return not gone or runs >= keep


# State


@dataclass
class Session:
    id: str  # The value of the cookie.
    csrf: str
    used: float = 0.0
    uploads: dict[str, Path] = field(default_factory=dict)  # Opaque id -> the staged file.


@dataclass(frozen=True)
class Preview:
    session: str
    action: str
    name: str  # The operation that runs: another one than the action for an undo of the pages.
    data: str  # The exact input, as JSON.
    head: str
    digest: str
    made: float


@dataclass
class Job:
    id: str
    session: str
    kind: str  # preview or refresh.
    state: str = "running"  # running, done or failed.
    sentences: list[str] = field(default_factory=list)
    preview_id: str = ""
    code: str = ""
    progress: str = ""  # What it does now, in plain words.
    parts: list[dict[str, Any]] = field(default_factory=list)  # One for each bank (household_jobs).
    more: dict[str, Any] = field(default_factory=dict)  # The answer of a job of another kind, such as the accounts.
    # A refresh whose books changed since its preview fails, with changed-since-preview. When a new preview is possible,
    # preview_id is its id, and its sentences come after the one that says what happened.

    def data(self) -> dict:
        out: dict[str, Any] = {"ok": self.state != "failed", "id": self.id, "kind": self.kind, "state": self.state,
                               "sentences": self.sentences, "progress": self.progress,
                               "parts": [dict(p) for p in self.parts], **self.more}
        if self.preview_id:
            out["preview_id"] = self.preview_id
        if self.preview_id and self.state == "failed":  # A new preview, in the form that a commit gives it.
            out["preview"] = {"preview_id": self.preview_id, "sentences": self.sentences[1:], "warnings": []}
        if self.code:
            out["code"] = self.code
        return out


def digest_of(out: dict) -> str:
    return hashlib.sha256(json.dumps(out, sort_keys=True, ensure_ascii=True, default=str).encode("utf-8")).hexdigest()


def store_key(text: str) -> str:
    """The name of a store with no number in it: "MIXED MART 0123 TOWN" and "Mixed Mart 0456 Town" are one store."""
    from bookbot.rules import exact_key

    words = [w for w in exact_key(text).split() if not any(c.isdigit() for c in w)]
    return " ".join(words) or exact_key(text)


@dataclass
class _Store:
    """How the lines of one store were sorted before."""

    seen: dict[str, list] = field(default_factory=dict)  # Category or transfer account -> [how often, the last day].
    lines: int = 0  # The lines that are sorted, also one that went to an account of another kind.

    def rows(self, names: dict[str, str]) -> list[dict]:
        """The most frequent one first."""
        return [{"account": a, "name": names.get(a) or prefs.plain_name(a), "count": n, "last": day.isoformat()}
                for a, (n, day) in sorted(self.seen.items(), key=lambda x: (-x[1][0], -x[1][1].toordinal(), x[0]))]


class _OneStep(Pipeline):
    """The pipeline of one refresh. The runner commits, and puts back, only the files that `allowed` names."""

    _allowed: Callable[[str], bool] = PrivateAttr()

    def allowed(self, path: str) -> bool:
        return self._allowed(path)


class _Refresh:
    """One refresh of the browser: the shell of the runner, and what the runner may commit and put back.

    The process of the step notes each file that its connector writes, with the digest of the text (MADE_ENV). Only a
    file that still has that text is a file of the refresh. So a file of somebody else in the same folder is not
    committed and not removed, and neither is an import file that somebody saves in the meantime.

    The commit has exactly the versions that were checked and staged, from an index of its own. `git commit` takes all
    that is staged, and `git commit -- FILE` takes the file as it is at that moment; both can hold a change of somebody
    else. The hooks of the repo run as always. When the commit is not exactly as it should be, it does not stay.

    When something does not fit, the refresh fails, and what somebody else saved stays (end).

    answer: a saved answer of the bank. The step posts it, and makes no request. append_only: a file that is there may
    only get new text at its end (the morning check). The folder has what household_jobs.recover needs when this process
    is stopped in the middle."""

    def __init__(self, house: Household, pipeline: Pipeline, step: Step, folder: Path, head: str, answer: str = "",
                 append_only: bool = False, tell: Callable[[str], None] = lambda text: None) -> None:
        self.house, self.root, self.head = house, house.root, head
        self.answer, self.append_only, self.tell = answer, append_only, tell
        self.earlier = False  # The step changed text that was there: append_only refused it.
        self.globs, self.log, self.keep_runs = pipeline, pipeline.pipeline.log, pipeline.pipeline.keep_runs
        self.wanted = step_digest(pipeline, step)
        self.made_file, self.index = folder / "made.json", folder / "index"
        replace_file(self.made_file, "{}")
        replace_file(folder / "start.json", json.dumps({"head": head}))
        self.log_before = custom._pages_bytes(self.root / self.log) if self.log else None
        self.staged: dict[str, tuple[str, str]] = {}  # Path -> (mode, blob) of each version that is checked.
        self.log_staged = b""
        self.failed = False  # The step did not end well.
        self.tried = False  # The runner came to its commit.
        self.saved = False  # The commit is there, and it is as it should be.
        self.kept_before = self._kept()

    def pipeline(self) -> Pipeline:
        out = _OneStep.model_construct(pipeline=self.globs.pipeline, steps=self.globs.steps, sources=self.globs.sources)
        out._allowed = self.allowed
        return out

    def made(self) -> dict[str, str]:
        """Path -> the digest of what the connector wrote there. Only files that the step may write."""
        found = {core.rel_path(self.root, p): d for p, d in
                 json.loads(self.made_file.read_text(encoding="utf-8")).items()}
        return {p: d for p, d in found.items() if self.globs.allowed(p) and self.house._may_save(p)}

    def _now(self, path: str) -> str:
        """The digest of a file as it is. "" for one that cannot be read: that is no version of the refresh."""
        try:
            return custom.digest(custom._pages_bytes(self.root / path))
        except OSError:
            return ""

    def allowed(self, path: str) -> bool:
        wanted = self.made().get(path)
        return wanted is not None and self._now(path) == wanted

    def sh(self, cmd: list[str], cwd: Path | str, timeout: float = 120, **more: Any) -> tuple[int, str]:
        """The shell of the runner. A command that cannot run is one that failed: then the runner puts all back."""
        try:
            code, out = self._run(cmd, cwd, timeout, more)
        except (OSError, ValueError, subprocess.SubprocessError):
            code, out = 1, "a command of the refresh could not run"
        if code != 0 and self.tried and self.log:  # The runner puts its own version of the log back now.
            with contextlib.suppress(OSError):
                self._keep_log()
        return code, out

    def _keep_log(self) -> None:
        """Copy the log to the folder of the kept files, when somebody else has changed it."""
        now = custom._pages_bytes(self.root / self.log)
        if now is not None and not log_grew(custom._blob(self.root, f"HEAD:{self.log}"), now, self.keep_runs):
            replace_bytes(self._kept_folder() / f"log-{custom.digest(now)[:16]}" / self.log, now)

    def _run(self, cmd: list[str], cwd: Path | str, timeout: float, more: dict[str, Any]) -> tuple[int, str]:
        """The step runs through run_bank_step. `git add` and `git commit` are checked."""
        from bookbot.pipeline import proc

        is_git = PurePosixPath(str(cmd[0]).replace("\\", "/")).name.lower().removesuffix(".exe") == "git"
        if cmd[1:3] == ["-m", STEP_RUN]:
            # -P: no file of the books folder can stand in for a module.
            cmd = [cmd[0], "-P", "-m", "bookbot.fava.household_actions", self.wanted, *cmd[3:],
                   *(["--replay", self.answer] if self.answer else [])]
            self.tell("Adding the new lines")
            code, out = proc.sh(cmd, cwd, timeout, **{**more, "env": {**os.environ, MADE_ENV: str(self.made_file)}})
            self.failed = code != 0
            self.tell("Checking your books")
            return code, out
        if is_git and "add" in cmd and "--" in cmd:
            self.tried = True
            paths = [p.removeprefix(":(literal)") for p in cmd[cmd.index("--") + 1:]]
            blobs = self._checked(paths)
            if blobs is None:
                return 1, "a file changed, or a refresh may not save it"
            code, out = proc.sh(cmd, cwd, timeout, **more)
            index = gitfiles.index_entries(self.root, paths)
            for path, records in index.items() if code == 0 else ():
                mode, blob = (records[0].split()[:2] if len(records) == 1 else (b"", b""))
                if mode not in (b"100644", b"100755") or blob.decode("ascii") != blobs[path]:
                    return 1, "a file changed while it was staged"
                self.staged[path] = (mode.decode("ascii"), blobs[path])
            return code, out
        if is_git and "commit" in cmd and "-m" in cmd:
            self.tried = True
            return self._commit(cmd, cwd, timeout, more)
        return proc.sh(cmd, cwd, timeout, **more)

    def _checked(self, paths: list[str]) -> dict[str, str] | None:
        """Path -> the blob that git makes of the version that the connector wrote (or, for the log, that the runner
        wrote). None when a file is another one now, or when a file of the refresh is missing in paths."""
        made = self.made()
        if made and self.failed:  # A half of an import.
            return None
        for path in set(made) - set(paths):
            if self._now(path) != made[path] or core.git(self.root, "check-ignore", "-q", "--", path).returncode != 0:
                return None  # Else the books keep this file out of git.
        out = {}
        for path in paths:
            content = custom._pages_bytes(self.root / path)
            if content is None:
                return None
            if path == self.log:
                if not log_grew(custom._blob(self.root, f"HEAD:{path}"), content, self.keep_runs):
                    return None
                self.log_staged = content
            elif made.get(path) != custom.digest(content):
                return None
            elif self.append_only and not self._appended(path, content):
                self.earlier = True
                return None
            blob = gitfiles._git(self.root, "hash-object", "-w", "--path", path, "--stdin", data=content)
            if blob.returncode != 0:
                return None
            out[path] = blob.stdout.decode("ascii").strip()
        return out

    def _appended(self, path: str, content: bytes) -> bool:
        """The file has all that it had, byte for byte, and new text after it. Its notes about pending lines are no
        entries of the books: a run writes that file again each time."""
        before = custom._blob(self.root, f"HEAD:{path}")
        pending = {str(s.options.get("pending_out") or "") for s in self.globs.steps}
        return before is None or path in pending or content.startswith(before.rstrip(b"\r\n"))

    def _commit(self, cmd: list[str], cwd: Path | str, timeout: float, more: dict[str, Any]) -> tuple[int, str]:
        """The commit of the staged versions only. Any other change that is staged stays staged."""
        from bookbot.pipeline import proc

        def known(name: str) -> str:
            return core.git(self.root, "rev-parse", "-q", "--verify", name).stdout.strip()

        if not self.staged:
            return 1, "nothing to commit"
        if gitfiles.head(self.root) != self.head or any(map(known, ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"))):
            return 1, "another program works with the history"
        env = {**os.environ, "GIT_INDEX_FILE": str(self.index)}
        for args in (["read-tree", self.head or "--empty"], *(
                ["update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}"]
                for path, (mode, blob) in self.staged.items())):
            code, out = proc.sh(["git", *args], self.root, env=env)
            if code != 0:
                return code, out
        code, out = proc.sh(cmd, cwd, timeout, **{**more, "env": env})
        new = gitfiles.head(self.root)
        if new == self.head:
            return code or 1, out
        args = ["--no-commit-id", "--root", new] if not self.head else [self.head, new]
        raw = gitfiles._git(self.root, "diff-tree", "-r", "--raw", "-z", "--no-renames", "--no-abbrev", *args)
        fields = raw.stdout.decode("utf-8", "surrogateescape").split("\0")
        found = {path: (row.split()[1], row.split()[3]) for row, path in zip(fields[::2], fields[1::2], strict=False)}
        parents = core.git(self.root, "log", "-1", "--format=%P", new).stdout.split()
        parent = parents[0] if parents else ""
        if found == self.staged and parents == ([self.head] if self.head else []):
            self.saved = True
            return code, out
        subject = core.git(self.root, "log", "-1", "--format=%s", new).stdout.strip()
        if subject == cmd[cmd.index("-m") + 1].split("\n", 1)[0].strip():  # This commit, with something else in it.
            core.git(self.root, "update-ref", "-m", "bookbot: this refresh was not as it should be",
                     *(["HEAD", parent, new] if parent else ["-d", "HEAD", new]))
        return 1, "the commit was not as it should be"

    def _kept(self) -> set[Path]:
        """The folders with the newer bytes that a restore of the runner wrote over."""
        folder = self._kept_folder()
        return set(folder.iterdir()) if folder.is_dir() else set()

    def _kept_folder(self) -> Path:
        from bookbot.pipeline import runner, status

        return status.state_dir(self.globs, self.root) / runner.KEPT

    def end(self, ok: bool) -> bool:
        """After the run: put back what is left of a refresh that was not saved, and give each file that somebody else
        saved in the meantime its bytes again. (A copy of the log stays in the folder of the kept files: the log has the
        lines of this run now.) True when there was such a file, or such a commit."""
        made = self.made()
        dirty = gitfiles.changed(self.root)
        changed = any(self._now(p) != d and (ok or p in dirty) for p, d in made.items())
        if ok and self.tried and not self.saved:  # The runner took the commit of another program for its own.
            changed = True
            for path in (p for p, d in made.items() if self._now(p) == d):
                if not gitfiles._from_head(self.root, path):
                    (self.root / path).unlink(missing_ok=True)
            if self.log and custom._pages_bytes(self.root / self.log) == self.log_staged:
                if self.log_before is None:
                    (self.root / self.log).unlink(missing_ok=True)
                else:
                    replace_bytes(self.root / self.log, self.log_before)
            index = gitfiles.index_entries(self.root, self.staged)
            for path, (_, blob) in self.staged.items():
                if [r.split()[1] for r in index[path]] == [blob.encode("ascii")]:
                    core.git(self.root, "reset", "-q", "--", *gitfiles.literal([path]))
        for folder in self._kept() - self.kept_before:
            for copy in [p for p in folder.rglob("*") if p.is_file() and not p.is_symlink()]:
                path = copy.relative_to(folder).as_posix()
                changed = True
                with contextlib.suppress(OSError):  # Else the copy stays.
                    if path != self.log:
                        replace_bytes(self.root / path, copy.read_bytes())
                        copy.unlink()
            if not any(p.is_symlink() or p.is_file() for p in folder.rglob("*")):
                shutil.rmtree(folder, ignore_errors=True)
        return changed and not self.saved


class Household:
    """The books behind one household server: one repo, one book, one process."""

    def __init__(self, root: Path | str, book: str = "", *, clock: Callable[[], float] = time.monotonic) -> None:
        self.books = load_books(root)
        self.root = self.books.root.resolve()
        self.book = book_of(self.books, book or None)
        self.clock = clock
        self.gate = threading.Lock()  # Held by the one write that runs. See the text of the module.
        self.upgrade = custom.Upgrade("none")  # What the start did with the starter pages.
        self.writes = 0  # The real writes so far: Fava loads the book again after each one.
        self._lock = threading.Lock()  # For the maps below.
        self._previews: OrderedDict[str, Preview] = OrderedDict()
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._threads: list[threading.Thread] = []  # Of the jobs that run.
        self._closing = False
        self._files = threading.Lock()  # For the list of the staged files, and for checks.json.
        self._coming: set[str] = set()  # The uploads whose bytes are not all there yet.
        self.ticker: Any = None  # The clock of the morning check (bookbot.pipeline.autocheck.Ticker).
        self._loading = threading.Lock()
        self._loaded: tuple[tuple, int, Ledger] | None = None
        self._own_write_ns: int = 0
        self._sorted: tuple[Ledger, dict[str, _Store]] | None = None  # The stores of the ledger that was loaded last.
        self._made: set[str] = set()  # The commits that the pages of this server made.
        os.environ["GIT_OPTIONAL_LOCKS"] = "0"  # A `git status` for a GET does not write .git/index, whatever was set.

    @property
    def state(self) -> Path:
        """The folder of what this server keeps besides the books. It is not in git."""
        return self.root / names_of(self.root).lock_dir

    # Reading

    @staticmethod
    def _stamps(ledger: Ledger) -> tuple:
        """The time and the size of each file of the book, and of its folders (for a new file of an include glob)."""
        files = {Path(p) for p in ledger.options.get("include", [])} | {ledger.book.main_path}
        files |= {ledger.book.locks_path} if ledger.book.locks_path is not None else set()
        out = []
        for path in sorted(files | {p.parent for p in files}):
            try:
                st = path.stat()
                out.append((str(path), st.st_mtime_ns, st.st_size, st.st_ino))
            except OSError:
                out.append((str(path), 0, 0, 0))
        return tuple(out)

    def ledger(self) -> Ledger:
        """The book, loaded again when one of its files changed."""
        with self._loading:
            writes = self.writes
            if (self._loaded is not None and self._loaded[1] == writes
                    and self._stamps(self._loaded[2]) == self._loaded[0]):
                return self._loaded[2]
            ledger = core.load_ledger(self.books, self.book.id)
            stamps = self._stamps(ledger)
            # A file written just now outside this server can have changed after it was read: then this load is for one
            # answer only. Own commits bump self.writes, so concurrent post-save GETs share the fresh load.
            newest = max(s[1] for s in stamps)
            fresh = newest > time.time_ns() - FRESH_NS
            own = self._own_write_ns > 0 and newest <= self._own_write_ns + 50_000_000
            self._loaded = None if (fresh and not own) else (stamps, writes, ledger)
            return ledger

    def _names(self, ledger: Ledger) -> dict[str, str]:
        settings = prefs.of_ledger(ledger).prefs  # A withdrawal can open the category of untracked cash: name it too.
        return prefs.display_names(sorted({*ledger.opens, settings.cash.untracked}), settings)

    @staticmethod
    def _bank_text(e) -> str:
        """What the bank called the other side of an entry."""
        from bookbot.rules.engine import shown_payee

        meta = e.meta or {}
        return str(meta.get("bank-payee") or "") or shown_payee(
            e.payee, str(meta.get("raw-description") or e.narration or ""))

    def _row(self, ledger: Ledger, e, names: dict[str, str]) -> dict:
        meta = e.meta or {}
        counter = core.counter(e)
        main = bank_side(e) or next((p for p in e.postings if p is not counter), None)

        def amount(p) -> str:
            number = getattr(p.units, "number", None) if p is not None else None
            return format(number, "f") if number is not None else ""

        def named(p) -> dict:
            return {"account": p.account, "name": names.get(p.account) or prefs.plain_name(p.account),
                    "amount": amount(p), "currency": str(getattr(p.units, "currency", "") or "")}

        return {"tx_id": ledger.tx_id(e), "import_id": str(meta.get("import-id") or ""),
                "bank_payee": str(meta.get("bank-payee") or ""),
                "bank_text": core.bank_text(e) if core.import_id_of(e) else "", "withdrawal": self._withdrawal(e, main),
                "problem": self._why_not(ledger, e), "date": e.date.isoformat(), "flag": e.flag or "",
                "payee": e.payee or "", "narration": e.narration or "", "waiting": core.waiting(e),
                "locked": bool(ledger.locked(e.date)), "hint": str(meta.get("category") or ""),
                "account": main.account if main is not None else "", "amount": amount(main),
                "currency": str(getattr(main.units, "currency", "") or "") if main is not None else "",
                "postings": [named(p) for p in e.postings], "file": ledger.rel(meta.get("filename")),
                "line": int(meta.get("lineno") or 0)}

    @staticmethod
    def _withdrawal(e, main) -> bool:
        """True for cash that came out of a bank or card account, all of it to one place: the pages ask what became of
        the cash."""
        number = getattr(main.units, "number", None) if main is not None else None
        return (isinstance(number, Decimal) and number < 0 and len(e.postings) == 2
                and not core.is_transfer_target(main.account) and edit_ops.withdrawal(e))

    @staticmethod
    def _why_not(ledger: Ledger, e) -> str:
        """Why the pages cannot change this entry, in a plain sentence, or "" when they can. plan.apply decides: this
        only tells the person before they fill in a form."""
        currencies = [str(c) for c in ledger.options.get("operating_currency") or [] if str(c)]
        side = core.own_sides(e.postings)
        numbers = [getattr(p.units, "number", None) for p in e.postings]
        if ledger.locked(e.date):
            return "It is in a month or a year that is closed."
        if not currencies:
            return "Your books do not say which one currency they use."
        home = {currencies[0]}
        if any(p.cost is not None or p.price is not None for p in e.postings):
            return "It is an investment, or it has an exchange rate."
        if {getattr(p.units, "currency", None) for p in e.postings} != home:
            return "It is in another currency than your household."
        if len(side) != 1:
            return "It is between two of your own accounts, or it has no bank or card side."
        paid = numbers[side[0]]
        if not paid or any(n is None or (n > 0) == (paid > 0) for i, n in enumerate(numbers) if i != side[0]):
            return "Its parts go both ways: some money went out, and some came in."
        return ""

    def find(self, args: dict[str, str]):
        """(the book, the one entry) of a GET: by import_id, by tx_id, or by file, line and date. The file is compared
        with the places of the loaded entries: no path of a request is opened, or even looked up."""
        ways = [set(w) for w in (("import_id",), ("tx_id",), ("file", "line", "date"))]
        if set(args) not in ways or not all(args.values()):
            refuse("not-allowed", "Name the transaction by its id, or by its file, its line and its day.", 400)
        ledger = self.ledger()

        def meta(e, key: str) -> str:
            return str((e.meta or {}).get(key) or "")

        if "tx_id" in args:
            found = [e for e in [ledger.by_id().get(args["tx_id"].strip().lower())] if e is not None]
        elif "import_id" in args:
            found = [e for e in ledger.transactions() if meta(e, "import-id") == args["import_id"]]
        else:
            found = [e for e in ledger.transactions() if meta(e, "lineno") == args["line"]
                     and e.date.isoformat() == args["date"]
                     and args["file"] in (meta(e, "filename"), ledger.rel(meta(e, "filename")))]
        if not found:
            refuse("not-allowed", "There is no such transaction. The books may have changed: load the page again.", 404)
        if len(found) > 1:
            refuse("not-allowed", "Two transactions have this id, so bookbot cannot tell which one you mean.", 409)
        return ledger, found[0]

    def entry(self, args: dict[str, str]) -> dict:
        ledger, e = self.find(args)
        return {"ok": True, "entry": self._row(ledger, e, self._names(ledger))}

    def waiting(self, offset: int, limit: int = PAGE) -> dict:
        """A page of the lines that wait, and for each store on it how its lines were sorted before."""
        ledger = self.ledger()
        names, settings = self._names(ledger), prefs.of_ledger(ledger).prefs
        lines = sorted((e for e in ledger.transactions() if core.waiting(e)),
                       key=lambda e: (e.date, str(e.meta.get("filename", "")), int(e.meta.get("lineno") or 0)))
        size = min(max(1, limit), PAGE_MAX)
        page = lines[offset:offset + size]
        after = offset + len(page)
        sides = self._sides(ledger)
        items = [{**self._row(ledger, e, names), "store": store_key(self._bank_text(e)),
                  "other_sides": self._other_sides(e, sides, names)} for e in page]
        mixed = {store_key(s) for s in settings.mixed_stores}
        return {"ok": True, "total": len(lines), "offset": offset, "next_offset": after if after < len(lines) else None,
                "items": items, "stores": {key: self._suggestion(ledger, key, key in mixed, names)
                                           for key in {i["store"] for i in items}}}

    def _suggestion(self, ledger: Ledger, key: str, mixed: bool, names: dict[str, str]) -> dict:
        """What the earlier lines of a store say about the next one. account: "" when they say nothing. sure: at least
        SURE_TIMES earlier lines, all in one category, and not a store that sells many kinds of things."""
        store = self._stores(ledger).get(key) if key else None
        rows = store.rows(names) if store is not None and not mixed else []
        top = rows[0] if rows and not ledger.inactive(rows[0]["account"], core.today()) else None
        if store is None or top is None:
            return {"account": "", "name": "", "count": 0, "times": 0, "sure": False, "mixed": mixed}
        return {"account": top["account"], "name": top["name"], "count": top["count"], "times": store.lines,
                "sure": top["count"] == store.lines >= SURE_TIMES and len(rows) == 1, "mixed": False}

    def _stores(self, ledger: Ledger) -> dict[str, _Store]:
        """store_key -> how its lines were sorted before, by what the bank wrote and by the name of now."""
        if self._sorted is not None and self._sorted[0] is ledger:
            return self._sorted[1]
        out: dict[str, _Store] = {}
        for e in ledger.transactions():
            if core.waiting(e):
                continue
            paid = bank_side(e)  # Where the money came from says nothing about how the line was sorted.
            went = {p.account for p in e.postings if p is not paid and (
                p.account.startswith(core.CATEGORY) or core.is_transfer_target(p.account))}
            for key in {store_key(self._bank_text(e)), store_key(e.payee or "")} - {""}:
                store = out.setdefault(key, _Store())
                store.lines += 1
                for account in went:
                    row = store.seen.setdefault(account, [0, e.date])
                    row[0], row[1] = row[0] + 1, max(row[1], e.date)
        self._sorted = (ledger, out)
        return out

    @staticmethod
    def _sides(ledger: Ledger) -> dict[tuple[str, Decimal], list[tuple]]:
        """(currency, amount) -> each line of one bank or card account with that amount that waits or that went to a
        transfer account, as (account, the entry, the transfer account or ""): one side of a payment between two
        accounts of the household."""
        out: dict[tuple[str, Decimal], list[tuple]] = {}
        for e in ledger.transactions():
            own = [p for p in core.funding(e) if not core.is_transfer_target(p.account)]
            via = next((p.account for p in e.postings if p.account.startswith(core.TRANSFERS)), "")
            if len(own) != 1 or not (via or core.waiting(e)):
                continue
            number = getattr(own[0].units, "number", None)
            if isinstance(number, Decimal) and number:
                out.setdefault((own[0].units.currency, number), []).append((own[0].account, e, via))
        return out

    @staticmethod
    def _other_sides(e, sides: dict[tuple[str, Decimal], list[tuple]], names: dict[str, str]) -> list[dict]:
        """The other accounts of the household that have the other side of this line: the same amount the other way, at
        most MEET_DAYS apart. A side that met another line of this account already is not free any more."""
        main = bank_side(e)
        number = getattr(main.units, "number", None) if main is not None else None
        if main is None or not isinstance(number, Decimal) or core.is_transfer_target(main.account):
            return []

        def near(amount: Decimal) -> list[tuple]:
            rows = sides.get((main.units.currency, amount), [])
            return [x for x in rows if abs((x[1].date - e.date).days) <= MEET_DAYS]

        met = sum(1 for account, x, via in near(number) if account == main.account and via and x is not e)
        found: dict[str, list[tuple]] = {}
        for account, x, via in near(-number):
            if account != main.account:
                found.setdefault(account, []).append((x, via))
        out = []
        for account, rows in sorted(found.items()):
            if len(rows) > met:
                x, via = min(rows, key=lambda r: (abs((r[0].date - e.date).days), r[0].date))
                out.append({"account": account, "name": names.get(account) or prefs.plain_name(account),
                            "date": x.date.isoformat(), "waiting": core.waiting(x), "via": via})
        return out

    def categories(self) -> dict:
        ledger = self.ledger()
        settings = prefs.of_ledger(ledger).prefs
        accounts = ledger.open_categories()
        names = self._names(ledger)
        return {"ok": True, "categories": prefs.categories_of(accounts, settings), "groups": prefs.groups_of(settings),
                "names": names,  # Of every account, also a closed one and a bank: the pages show old entries too.
                "transfers": [{"account": a, "name": names[a]} for a in sorted(ledger.opens)
                              if core.is_transfer_target(a) and not ledger.inactive(a, core.today())],
                "accounts": [{"account": a, "name": names[a],
                              "kind": "card" if a.startswith("Liabilities:") else "bank"}
                             for a in self._own_accounts(ledger)]}

    @staticmethod
    def _own_accounts(ledger: Ledger) -> list[str]:
        """The bank and card accounts of the household that are open today and take its currency."""
        home = ledger.currency()
        return sorted({e.account for e in ledger.entries
                       if isinstance(e, bc.Open) and e.account.startswith(core.FUNDING)
                       and not core.is_transfer_target(e.account) and home in (e.currencies or [home])
                       and not ledger.inactive(e.account, core.today())})

    def store_history(self, args: dict[str, str]) -> dict:
        """How the lines of one store were sorted before: the category, how often, and the last day."""
        if set(args) == {"payee"} and args["payee"].strip():
            ledger, text = self.ledger(), args["payee"]
        else:
            ledger, e = self.find(args)
            text = self._bank_text(e)
        settings, names, wanted = prefs.of_ledger(ledger).prefs, self._names(ledger), store_key(text)
        store = self._stores(ledger).get(wanted, _Store())
        return {"ok": True, "store": " ".join(text.split()), "history": store.rows(names),
                "mixed": any(store_key(s) == wanted for s in settings.mixed_stores)}

    def pages(self, ledger: Ledger) -> list[custom.CustomPage]:
        try:
            return custom.load_spec(custom.spec_file(ledger), ledger.root).pages
        except ops.OpError:
            return []

    def prefs(self) -> dict:
        ledger = self.ledger()
        got = prefs.of_ledger(ledger)
        page, name = prefs.home_page(got.prefs, self.pages(ledger))
        return {"ok": True, "prefs": {**got.prefs.model_dump(), "groups": prefs.groups_of(got.prefs)},
                "home": {"id": page, "name": name}, "colors": list(prefs.COLORS), "state": got.state,
                "warning": got.warning}

    def _owners(self, path: str, loads: bool = False) -> set[str]:
        """The ids of the books that a file (from the root) belongs to: the one that books.yaml names it for, else the
        one with the nearest folder around it. More than one: nobody can tell. loads: also each other book that
        includes it."""
        from bookbot.connectors.connect import book_owners

        full = (self.root / path).resolve()
        out = book_owners(self.books, full)
        if loads:
            out |= {b.id for b in self.books if b.id not in (*out, self.book.id)
                    and full in core.load_ledger(self.books, b.id).loaded()}
        return out

    def _last_is_ours(self) -> bool:
        """True when the newest commit changed files of the book of this server only."""
        from bookbot.edit.history import head_commit

        if len(list(self.books)) < 2:
            return True
        head = head_commit(self.root)[0]
        return head is not None and bool(head.files) and all(
            self._owners(f, True) == {self.book.id} for f in head.files)

    def can_undo(self) -> bool:
        from bookbot.edit.history import undo_check

        try:
            if custom.pages_commit(self.root, self.ledger()):
                return True
            if undo_check(self.root, self.books).refused or not self._last_is_ours():
                return False
            self._household_only("changes.undo", {})
            return True
        except (ops.OpError, OSError, Refusal):
            return False

    def history(self, limit: int = 20) -> dict:
        from bookbot.edit.history import log_with_files

        if core.git_top_problem(self.root):
            return {"ok": True, "changes": [], "can_undo": False}
        many = len(list(self.books)) > 1

        other = "Changed another book"

        def words(commit: str, subject: str, names: list[str]) -> str:
            if not names and subject.startswith((custom.RESET, custom.UPGRADE, custom.UNDO)):
                file = custom.pages_file_of(self.root, commit)
                if not file:  # It does not say which pages it is for, so bookbot did not make it.
                    return "Changed outside these pages: " + redact(" ".join(subject.split()))[:120]
                names = [file]
            owners = set().union(*(self._owners(n) for n in names)) if many else set()
            return other if owners and self.book.id not in owners else change_words(subject)

        # here: made by the pages of this server. An import, a command and a change from before its start are not.
        rows = [{"date": day, "what": words(commit, subject, names), "detail": change_detail(subject), "commit": commit,
                 "here": commit in self._made}
                for commit, day, subject, names in log_with_files(self.root, limit)]
        for row in rows:
            row["detail"] = "" if row["what"] == other else row["detail"]
        return {"ok": True, "changes": rows, "can_undo": self.can_undo()}

    def _banks(self) -> tuple[Pipeline | None, list[Step]]:
        """(the pipeline, the steps of it that write to the book of this server, and to nothing else)."""
        pipeline = bank_pipeline(self.root)
        return pipeline, [s for s in pipeline.steps if self._is_ours(pipeline, s)] if pipeline is not None else []

    def _is_ours(self, pipeline: Pipeline, step: Step) -> bool:
        """True when the step books to the book of this server, into data files of that book only."""
        from bookbot.connectors import ConnectorError, check_options
        from bookbot.connectors.run import book_of as book_of_step

        try:
            opts: Any = check_options(step.connector, step.options, self.root, step.id)
            if book_of_step(self.root, pipeline, step, opts).id != self.book.id:
                return False
        except ConnectorError:  # Also a step that feeds the sources of two books.
            return False
        files = [opts.out, *([opts.pending_out] if opts.pending == "file" else [])]
        return all(self._may_save(f.replace("{year}", "2000")) for f in files if f)

    def _may_save(self, path: str) -> bool:
        """True when a refresh may write this file: data of this book. Never a main file, a lock, the snapshot, a
        hidden file or a file of settings (books.yaml, sources.yaml)."""
        from bookbot.edit.history import data_file

        plain = PurePosixPath(path)
        return (not plain.is_absolute() and ".." not in plain.parts and not data_file(self.books, plain.as_posix())
                and self._owners(path) == {self.book.id})

    def _log_problem(self, pipeline: Pipeline) -> bool:
        """True when the run log of sources.yaml is at a place that a refresh of the pages may not write: only a file of
        the log of this book alone. Never a protected file (_may_save), by whatever name; a file that a step or another
        book uses; or a file with something else in it."""
        from bookbot.connectors import ConnectorError, check_options

        log = pipeline.pipeline.log
        if not log:
            return False
        path = self.root / log
        if (log != PurePosixPath(log).as_posix() or "\\" in log or not log.endswith(".beancount")
                or not self._may_save(log) or self._owners(log, True) != {self.book.id}
                or os.path.normcase(path.resolve()) != os.path.normcase(path) or path.is_dir()):
            return True
        fixed = [self.root / SOURCES_NAME, self.root / CONFIG_NAME, self.root / self.books.names.snapshot_file]
        for book in self.books:
            fixed += [p for p in (book.main_path, book.locks_path, *book.rules_paths) if p is not None]
        for other in fixed:  # The same file with other letters (Macs, Windows), or a hard link.
            if str(other).casefold() == str(path).casefold() or (
                    path.exists() and other.exists() and path.samefile(other)):
                return True
        for step in pipeline.steps:
            try:
                opts: Any = check_options(step.connector, step.options, self.root, step.id)
            except ConnectorError:
                return True
            for out in (opts.out, getattr(opts, "pending_out", "")):
                year = re.escape(PurePosixPath(out).as_posix()).replace(re.escape("{year}"), r"\d{4}") if out else ""
                if out and re.fullmatch(year, log, re.I):
                    return True
        try:
            return path.exists() and not is_log(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True

    def _state_problem(self, name: str) -> bool:
        """True when the state folder of sources.yaml is no folder of its own inside the books folder: a run writes in
        it, and it keeps all of it out of git."""
        folder = (self.root / name).resolve()
        if (not name or "\\" in name or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts
                or folder == self.root or not folder.is_relative_to(self.root)
                or (folder.exists() and not folder.is_dir())
                or os.path.normcase(folder) != os.path.normcase(self.root / name)
                or ".git" in [x.lower() for x in folder.relative_to(self.root).parts]):
            return True
        for book in self.books:
            files = [p for p in (book.main_path, book.locks_path, *book.rules_paths) if p is not None]
            for used in {book.ledger_path.resolve(), *(p.resolve().parent for p in files)} - {self.root}:
                if folder.is_relative_to(used) or used.is_relative_to(folder):
                    return True
        known = gitfiles.tracked([folder.relative_to(self.root).as_posix()], self.root)
        return any(PurePosixPath(x).name not in (".gitignore", ".gitkeep") for x in known)

    def banks(self) -> dict:
        """The connections and their state. No secret, and no reference to one."""
        from bookbot.pipeline import status

        pipeline, steps = self._banks()
        if pipeline is None:
            return {"ok": True, "banks": []}
        from bookbot.fava import connections, household_jobs

        good, tried = household_jobs.last_good(self, pipeline), household_jobs.checks(self)
        ran = connections._last_run(pipeline, self.root)
        sources = {s.id: s for s in status.source_status(pipeline, self.root, core.today())}
        rows = []
        for step in steps:
            fed = [sources[f] for f in step.feeds if f in sources]
            rows.append({"id": step.id, "name": step.name or step.id,
                         "kind": "connection" if step.connector == "simplefin" else "file", "connector": step.connector,
                         "last_refresh": good[step.id].isoformat() if step.id in good else "",
                         "newest_line": max((s.last for s in fed), default=""),
                         "failed": connections.failed(ran.get(step.id), tried.get(step.id) or {}),
                         "state": next((x for x in ("missing", "old", "unknown", "current", "closed")
                                        if any(s.state == x for s in fed)), "unknown")})
        return {"ok": True, "banks": rows}

    def health(self) -> list[str]:
        """The health of the books in plain words: what is wrong first, each with what to do."""
        bad, said = self._health()
        return [*map(" ".join, bad), *said]

    def _health(self) -> tuple[list[tuple[str, str]], list[str]]:
        """(each thing that is wrong and what to do, what else there is to say). The built-in checks only: they read
        files and run no command."""
        from bookbot import checks

        rows = checks.check_book(self.book, self.root / self.books.names.snapshot_file, load=checks.load_uncached)
        bad = {r.check for r in rows if not r.ok}
        wrong = []
        if "load" in bad:
            wrong.append(("The books have a line that bookbot cannot read, or a balance that is not right.", MEND))
        if bad - {"load"}:
            wrong.append(("Something in a closed month or year changed. It must go back to how it was.", MEND))
        ledger = self.ledger()
        if not bad and not ledger.transactions():
            return [], ["Your books are empty and ready. Import your first statement to see your numbers."]
        said = [] if bad else ["Your books are fine: all checks pass."]
        waits = sum(1 for e in ledger.transactions() if core.waiting(e))
        if waits:
            said.append(f"{waits} {'line waits' if waits == 1 else 'lines wait'} for you to say what "
                        f"{'it is' if waits == 1 else 'they are'}.")
        return wrong, said

    # Writing

    def _resolve(self, action: str) -> tuple[str, dict[str, ops.Op]]:
        """(the operation, its registry) of an action. Refusal when this bookbot does not have it."""
        if action not in ALLOWLIST:
            refuse("not-allowed")
        if action in PAGE_OPS:
            return action, PAGE_OPS
        if action == "changes.undo":  # changes.undo takes back data only, and says so for a commit of the pages.
            with contextlib.suppress(ops.OpError):
                if custom.pages_commit(self.root, self.ledger()):
                    return "pages.undo", PAGE_OPS
            if not self._last_is_ours():
                refuse("not-allowed", "The last change is not one of this book alone, so it cannot be taken back here.")
        return self._core_op(action)

    def _core_op(self, name: str) -> tuple[str, dict[str, ops.Op]]:
        from bookbot import plugins

        registry = plugins.current(self.root).registry
        spec = registry.get(name)
        owner = "simplefin" if name == "simplefin.connect" else "core"  # That one is a plugin of bookbot itself.
        if spec is None or spec.plugin != owner or not spec.writes or not spec.on("api"):
            refuse("action-unavailable")
        if "book" not in spec.input.model_fields and name != "changes.undo" and len(list(self.books)) > 1:
            refuse("action-unavailable")  # It could not be told which book it is for.
        return name, registry

    def _home(self, ledger: Ledger) -> str:
        """The operating currency of the book (the first one when multiple are declared, matching docs/dashboards.md)."""
        found = [str(c) for c in ledger.options.get("operating_currency") or [] if str(c)]
        if not found and ledger.errors:  # A main file that cannot be read has no option either.
            raise explain("load errors")
        if not found:
            refuse("not-allowed", NO_CURRENCY)
        return found[0]

    def _household_only(self, name: str, data: dict) -> None:
        """Refusal for what the pages do not change: an entry with another currency than the one of the household, a
        cost or a price (an investment), and an account that takes only such things. For each entry and each account
        that the input names, at any depth; for an undo, each entry that it takes away or brings back."""
        if name in PAGE_OPS:
            return
        ledger = self.ledger()
        takes = {e.account: set(e.currencies or ()) for e in ledger.entries if isinstance(e, bc.Open)}
        if name == "changes.undo":
            self._undo_household_only(ledger, takes)
            return
        home = self._home(ledger)

        def plain(e) -> bool:
            used = {getattr(p.units, "currency", None) for p in e.postings}
            return all(p.cost is None and p.price is None for p in e.postings) and used == {home}

        def parts(key: str, value: Any) -> Iterator[tuple[str, str]]:
            """(key, text) of each text in the input. A text in a list has the key of the list."""
            if isinstance(value, str):
                yield key, value.strip()
            for k, x in value.items() if isinstance(value, dict) else ():
                yield from parts(k, x)
            for x in value if isinstance(value, list) else ():
                yield from parts(key, x)

        ids: set[str] = set()
        for key, text in parts("", data):
            if key == "currency" and text and text != home:
                refuse("not-allowed", OTHER_MONEY)
            if key not in ("payee", "narration", "note") and takes.get(text) and home not in takes[text]:
                refuse("not-allowed", OTHER_MONEY)
            if key in ("tx_id", "import_id") and text:
                ids.add(text)
        named = [ledger.by_id().get(i.lower()) for i in ids]
        named += [e for e in ledger.transactions() if ids and str((e.meta or {}).get("import-id") or "") in ids]
        if not all(plain(e) for e in named if e is not None):
            refuse("not-allowed", OTHER_MONEY)

    def _undo_household_only(self, ledger: Ledger, takes: dict[str, set[str]]) -> None:
        """_household_only for an undo of the newest commit. An entry comes from the parser here: a posting can have no
        amount, and then it has the currency of the others."""
        from bookbot.edit.history import head_commit

        head = head_commit(self.root)[0]
        for file in (f for f in (head.files if head is not None else []) if f.endswith(".beancount")):
            old, new, entries = _versions(self.root, file)
            for e in (entries[text] for text in (old - new) + (new - old)):
                home = self._home(ledger)
                used: set[Any] = set(getattr(e, "currencies", None) or ())
                used |= {getattr(e, "currency", None), getattr(getattr(e, "amount", None), "currency", None)}
                accounts = {getattr(e, "account", None), getattr(e, "source_account", None)}
                for p in getattr(e, "postings", None) or []:
                    if p.cost is not None or p.price is not None:
                        refuse("not-allowed", OTHER_MONEY)
                    used.add(getattr(p.units, "currency", None))
                    accounts.add(p.account)
                if {c for c in used if isinstance(c, str)} - {home} or any(
                        takes.get(a) and home not in takes[a] for a in accounts if a):
                    refuse("not-allowed", OTHER_MONEY)

    def _call(self, name: str, registry: dict[str, ops.Op], data: dict, *, dry_run: bool, opens: str = "") -> dict:
        """Run the operation with the values that only the server sets. opens: the new account of a new bank, that is
        opened in the same commit."""
        self._household_only(name, data)
        if name == "simplefin.connect" and data.get("step"):
            self._bank(data["step"])  # Refusal for a connection of another book.
        ruled = name == "rules.add" or name == "plan.apply" and bool(data.get("rules"))
        # The dry run of a rule looks which step of sources.yaml uses it, and for that it loads each connector there.
        if ruled and foreign_connector(self.root):
            refuse("not-allowed", OTHER_CONNECTORS)
        if ruled or name == "sources.add":  # The first look at a new bank file sorts its lines with the rules.
            # The last one: what a new bank gets when books.yaml names no file that it can use (add_source._rules_file).
            standard = self.root / self.book.ledger_dir / "rules" / "categorize.yaml"
            plain_rules([*self._rule_files(), *([standard] if name == "sources.add" else [])])
        if name == "pages.undo" and "expect" in data:  # changes.undo takes it, and the pages are taken back by it too.
            self._newest_is(data["expect"])
            data = {k: v for k, v in data.items() if k != "expect"}
        spec, given = registry[name], {}
        if name in ("plan.apply", "cash.add"):  # Their sentences name accounts: with the names of the pages.
            ledger = self.ledger()
            shown, settings = shown_names(self._names(ledger)), prefs.of_ledger(ledger).prefs
            # Not of a category that this plan makes: its name is saved in a step before, between two previews.
            known = {*ledger.opens, settings.cash.untracked}
            given = {account: shown(account) for account in known}
        fixed = {"root": str(self.root), "book": self.book.id, "commit": True, "trigger": "button",
                 "dry_run": dry_run}
        full = {**data, **{k: v for k, v in fixed.items() if k in spec.input.model_fields}}
        token = edit_ops.GIVEN_NAMES.set(given)
        try:
            if opens:
                from bookbot.fava import connections

                return connections.open_bank(self, data, dry_run)
            return ops.call(name, full, surface="api", confirm="" if dry_run else spec.confirm, registry=registry)
        except ops.OpError as e:
            raise explain(str(e)) from None
        finally:
            edit_ops.GIVEN_NAMES.reset(token)

    def _rule_files(self) -> list[Path]:
        """The files with the rules of this book: the ones of books.yaml, and the one that a new rule goes to."""
        files = list(self.book.rules_paths)
        with contextlib.suppress(ops.OpError):  # There is none: the operation says so.
            files.append(edit_ops.rules_file(self.ledger()))
        return files

    def _newest_is(self, expect: Any) -> None:
        """Refusal when the newest commit is not the one that `expect` names, as changes.undo refuses it."""
        from bookbot.edit.history import check_expect, wanted_commit

        try:
            check_expect(self.root, wanted_commit(str(expect)), gitfiles.head(self.root))
        except ops.OpError as e:
            raise explain(str(e)) from None

    @staticmethod
    def _failed(out: dict) -> Refusal:
        """The refusal for a result that is not ok."""
        refused = [(str(r.get("row", "")), explain(str(r.get("text", "")))) for r in out.get("refused") or []]
        if refused:  # plan.apply says it for each row: no check ran, and the first one is what the person must fix.
            first = refused[0][1]
            return Refusal(first.code, first.sentence, rows=[
                {"row": row, "code": why.code, "error": why.sentence} for row, why in refused])
        said = " ".join([str(out.get("summary", "")), *map(str, out.get("problems") or [])])
        found = explain(said)
        return found if found.code in ("busy", "check-failed", "closed-period") else Refusal("check-failed")

    def _keep(self, preview: Preview) -> str:
        preview_id = secrets.token_urlsafe(24)
        with self._lock:
            self._previews[preview_id] = preview
            while len(self._previews) > PREVIEWS_MAX:
                self._previews.popitem(last=False)
        return preview_id

    def preview(self, session: Session, action: str, data: dict) -> dict:
        """A dry run of an action, and the id to commit exactly it."""
        if action not in ALLOWLIST:
            refuse("not-allowed")
        if SERVER_KEYS & set(data):
            refuse("not-allowed", "The page may not set how bookbot saves. Nothing was changed.", 400)
        if self.gate.locked():  # The files are in the middle of a write.
            refuse("busy")
        with self._reset_noted(action), self._placed(session, action, data) as place:
            name, registry = self._resolve(action)
            head = gitfiles.head(self.root)
            out = self._call(name, registry, place.data, dry_run=True, **place.how)
            if not out.get("ok", True):
                raise self._failed(out)
        sentences = self._sentences(name, out, data)  # Before the id: what cannot be shown in full gets none.
        warnings = self._warnings(name, out, data)
        preview_id = self._keep(Preview(session.id, action, name, json.dumps(data, sort_keys=True), head,
                                        digest_of(out), self.clock()))
        return {"ok": True, "preview_id": preview_id, "sentences": sentences, "warnings": warnings}

    @contextlib.contextmanager
    def _placed(self, session: Session, action: str, data: dict) -> Iterator[Any]:
        """The input for the operation. For a bank file that was dropped, the file is in its folder for this time."""
        from bookbot.fava import connections

        if action != "sources.add":
            yield connections.Placed(data)
            return
        with connections.placed(self, session, data) as place:
            yield place

    def _warnings(self, name: str, out: dict, data: dict) -> list[str]:
        if name == "sources.add":
            from bookbot.fava import connections

            return connections.new_bank_warnings(out)
        return warnings_of(name, out, self._names(self.ledger()), data)

    def _sentences(self, name: str, out: dict, data: dict) -> list[str]:
        ledger = self.ledger()
        if name == "sources.add":
            from bookbot.fava import connections

            names = self._names(ledger)
            lines = connections.new_bank_words(data, out, shown_names(names))
            return _shown_in_full([Ready(x) for x in lines], names)
        return sentences_of(name, out, self._names(ledger), data, ledger.currency(), self.root)

    @contextlib.contextmanager
    def _reset_noted(self, action: str) -> Iterator[None]:
        """When the standard pages cannot take the place of the ones of the book, the help page says why."""
        try:
            yield
        except (Refusal, LedgerBusy) as e:
            said = e if isinstance(e, Refusal) else Refusal("busy")
            if action == "pages.reset" and (said.code in ("check-failed", "busy") or said.sentence in (
                    NOT_SAVED_YET, STAGED_DRAFT)):
                self.upgrade = custom.Upgrade("refused", said.sentence)
            raise

    def _young(self, preview: Preview) -> bool:
        """True while a preview may be saved."""
        return self.clock() - preview.made < PREVIEW_SECONDS

    def _look(self, session: Session, preview_id: str, refresh: bool) -> Preview:
        """The preview of this session with this id. It is still there after this."""
        with self._lock:
            found = self._previews.get(preview_id)
        if found is None or found.session != session.id or (found.action == REFRESH) != refresh:
            refuse("not-allowed", "This preview was used already, or it is not yours. Make a new one.")
        return found

    def _take(self, session: Session, preview_id: str, refresh: bool = False) -> Preview:
        """The preview, taken out: an id works one time."""
        found = self._look(session, preview_id, refresh)
        with self._lock:
            if self._previews.pop(preview_id, None) is None:
                refuse("not-allowed", "This preview was used already, or it is not yours. Make a new one.")
        return found

    def commit(self, session: Session, preview_id: str) -> dict:
        """Write what a preview showed, when nothing changed since."""
        from bookbot.fava.household_jobs import noted_save

        action = self._look(session, preview_id, False).action
        place: Any
        if not self.gate.acquire(blocking=False):
            refuse("busy")
        try:
            with self._reset_noted(action), ledger_lock(self.root, purpose="the household pages"):
                found = self._take(session, preview_id)
                data = json.loads(found.data)
                name, registry = self._resolve(found.action)
                same = self._young(found) and name == found.name and gitfiles.head(self.root) == found.head
                with self._placed(session, found.action, data) if same else contextlib.nullcontext() as place:
                    if same:
                        out = self._call(name, registry, place.data, dry_run=True, **place.how)
                        same = digest_of(out) == found.digest
                    if same:
                        said = self._sentences(name, out, data)  # The ones of the preview: the dry run is the same.
                        more = {"before": out["before"]} if name == "pages.reset" else {}  # Only over that file.
                        with noted_save(self):
                            out = self._call(name, registry, {**place.data, **more}, dry_run=False, **place.how)
                        self._own_write_ns = time.time_ns()
                        self.writes += 1
                        place.keep = bool(out.get("committed"))
                if same:
                    if out.get("committed"):
                        self._made.add(gitfiles.head(self.root))
                    if not out.get("ok", True):
                        raise self._failed(out)
                    if registry is PAGE_OPS and name.startswith("pages."):
                        self.upgrade = custom.Upgrade("none")  # What the start did is no news any more.
                    # commit: for `expect` of changes.undo, so that Undo takes back this change and no other.
                    return {"ok": True, "written": bool(out.get("written", True)), "sentences": said,
                            "commit": str(out.get("committed") or ""),
                            **({"step": str(out["step"])} if out.get("step") else {})}
        except LedgerBusy:
            raise Refusal("busy") from None
        finally:
            self.gate.release()
        try:
            again = self.preview(session, found.action, data)
        except Refusal:  # What the preview showed is not possible any more.
            raise Refusal("changed-since-preview", "The books changed after the preview, so nothing was saved. Load "
                          "the page again.") from None
        raise Refusal("changed-since-preview", preview={k: again[k] for k in ("preview_id", "sentences", "warnings")})

    # Files

    def _staging(self, make: bool = True) -> Path | None:
        """The staging folder. Each part of its path must be a real folder inside the books folder: that is checked
        before anything is made in it, and again after. make False: None when it is not there."""
        parts = [*PurePosixPath(names_of(self.root).lock_dir).parts, UPLOADS]

        def real() -> bool:
            """No part is a link, or leads somewhere else. A part that is not there is fine."""
            folder = self.root
            for part in parts:
                folder = folder / part
                place = os.path.normcase(folder.parent.resolve() / part)  # A junction of Windows is no symlink.
                if part in ("..", "/") or folder.is_symlink() or (folder.exists() and (
                        not folder.is_dir() or os.path.normcase(folder.resolve()) != place)):
                    return False
            # At last the whole path: on Windows, one part can be a drive, and then it is a path of its own.
            return folder.resolve().is_relative_to(self.root) and folder.resolve() != self.root

        folder = self.root.joinpath(*parts)
        if real():
            if make:
                ignored_folder(folder.parent)
                folder.mkdir(mode=0o700, exist_ok=True)
            if not folder.is_dir():
                return None
            if real():
                return folder
        refuse("not-allowed", "The folder for uploaded files is not in the books folder.")

    @staticmethod
    def _staged(folder: Path) -> set[str] | None:
        """The names of the files that a server of bookbot put in the folder. None: there is something else at the place
        of the list, or it is damaged. Then nothing writes over it."""
        path = folder / UPLOADS_LIST
        if not os.path.lexists(path):
            return set()
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() and not path.is_symlink() else None
        except (OSError, ValueError, RecursionError):
            return None
        names = data.pop("files", None) if isinstance(data, dict) else None
        if data != UPLOADS_HEAD or type(data["version"]) is not int or not isinstance(names, list) or not all(
                isinstance(n, str) and UPLOAD_NAME.fullmatch(n) for n in names):
            return None
        return set(names)

    def _list_staged(self, folder: Path, name: str = "", gone: Iterable[str] = ()) -> None:
        """Change the list of the staged files: a new name in it, others out. The first list is a new file: one that is
        there already, and is no such list, stays as it is. The caller holds `_files`."""
        path = folder / UPLOADS_LIST

        def text(names: set[str]) -> str:
            return json.dumps({**UPLOADS_HEAD, "files": sorted(names)}) + "\n"

        try:
            with open(path, "x", encoding="utf-8", newline="\n") as f:
                f.write(text(set()))
        except FileExistsError:
            pass
        names = self._staged(folder)
        if names is None:
            refuse("not-allowed", ODD_LIST, 409)
        replace_file(path, text((names | ({name} if name else set())) - set(gone)))

    def clean_uploads(self) -> None:
        """Remove the staged files that nobody used within UPLOAD_SECONDS, at the start and while the server runs. A
        file that no server of bookbot put there stays."""
        try:
            folder = self._staging(make=False)
        except Refusal:
            return
        if folder is None:
            return
        with self._files:
            names = self._staged(folder) or set()
            left = set(names)
            for name in names:
                with contextlib.suppress(OSError):
                    if not (folder / name).exists() and not (folder / name).is_symlink():
                        left.discard(name)
                    elif time.time() - (folder / name).lstat().st_mtime > UPLOAD_SECONDS:
                        (folder / name).unlink()
                        left.discard(name)
            if left != names:
                with contextlib.suppress(Refusal):
                    self._list_staged(folder, gone=names - left)

    def upload(self, session: Session, kind: str, body: BinaryIO, length: int) -> dict:
        """Keep one bank file in the staging folder, under a name that the server makes. The id says nothing."""
        from bookbot.fava import connections

        if kind not in UPLOAD_TYPES:
            refuse("not-allowed", connections.not_a_type(kind), 415)
        if not 0 < length <= UPLOAD_MAX:
            refuse("not-allowed", "The file is empty, or it has more than 20 MB.", 413 if length else 400)
        folder = self._staging()
        assert folder is not None  # It was made.
        with self._files:
            if self._staged(folder) is None:
                refuse("not-allowed", ODD_LIST, 409)
        upload_id = secrets.token_hex(16)
        path = folder / f"{upload_id}.{kind}"
        with self._lock:  # The place is taken before the file comes in: two uploads at once cannot share the last one.
            for old in [k for k, p in session.uploads.items() if not p.exists() and k not in self._coming]:
                del session.uploads[old]  # clean_uploads took it away after a day.
            if len(session.uploads) >= UPLOADS_KEPT:
                refuse("not-allowed", f"{UPLOADS_KEPT} files wait already, so bookbot did not take this one, and the "
                       "others are still there. To start again, close your books and open them.", 409)
            session.uploads[upload_id] = path
            self._coming.add(upload_id)
        try:
            self._receive(path, body, length)
            file = connections.bank_file(self, path)
        except BaseException:
            with self._lock:
                session.uploads.pop(upload_id, None)
            raise
        finally:
            with self._lock:
                self._coming.discard(upload_id)
        return {"ok": True, "upload_id": upload_id, "type": kind, "size": length, "file": file}

    def _receive(self, path: Path, body: BinaryIO, length: int) -> None:
        """Write the body to a new file. When it fails, the file goes away again, but never one that was there before:
        the open is refused then, and nothing is removed."""
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                with self._files:  # Before the bytes: a server that is stopped in the middle leaves a known file.
                    self._list_staged(path.parent, path.name)
                while length:
                    chunk = body.read(min(length, 64 * 1024))
                    if not chunk:
                        refuse("not-allowed", "The file did not come in whole. Try again.", 400)
                    out.write(chunk)
                    length -= len(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    # SimpleFIN

    def claim(self, token: str, step_id: str) -> dict:
        """Claim a setup token and put the access URL in the keyring. The caller never names the secret."""
        from bookbot.connectors import ConnectorError, check_options
        from bookbot.connectors.simplefin import DEFAULT_HOSTS, SimpleFINError, check_url, decode_setup_token

        reference, hosts = SIMPLEFIN_SECRET, list(DEFAULT_HOSTS)
        pipeline, ours = self._banks()
        steps = [s for s in ours if s.connector == "simplefin"]
        if step_id:
            steps = [s for s in steps if s.id == step_id]
            if not steps:
                refuse("not-allowed", "There is no such bank connection.")
        if len(steps) == 1:
            step = steps[0]
            reference = step.secret or reference
            try:
                hosts = getattr(check_options(step.connector, step.options, self.root, step.id), "allowed_hosts", hosts)
            except ConnectorError:
                raise Refusal("check-failed", "The settings of this bank connection could not be read.") from None
        elif steps:
            refuse("not-allowed", "There is more than one bank connection. Say which one the token is for.", 400)
        if not reference.startswith("keychain:"):
            refuse("not-allowed", "This connection does not keep its access in the keyring of the computer.")
        if used_elsewhere(pipeline, ours, reference):
            refuse("not-allowed", OTHER_BOOK)
        try:
            check_url(decode_setup_token(token), hosts, "claim URL")  # Before the one use of the token.
            good = True
        except SimpleFINError:
            good = False
        if not good:
            refuse("not-allowed", "This is not a setup token of SimpleFIN. Copy the whole token, and paste it again.",
                   400)
        if not self.gate.acquire(blocking=False):
            refuse("busy")
        try:  # The gate is held until the access is kept: the end of the server and another claim wait for it.
            why = self._claim(token, hosts, reference)
        finally:
            self.gate.release()
        if why:
            refuse("not-allowed", *CLAIM_FAILED[why])
        return {"ok": True, "sentences": ["The bank connection works. Its access is saved securely on this computer."]}

    @staticmethod
    def _claim(token: str, hosts: list[str], reference: str) -> str:
        """Use the token, keep the access and read it back. "" or a key of CLAIM_FAILED. An exception of the network or
        of the keyring can hold the access. So none leaves this method, and the caller raises its own when they are
        gone: an exception that is raised in an `except` keeps the first one, also with `from None`."""
        from bookbot.connectors import secrets as secret_refs
        from bookbot.connectors.simplefin import SimpleFINError, check_url, claim

        try:
            access = claim(token, hosts)
            check_url(access, hosts, "access URL")
        except SimpleFINError as e:
            blocked = re.search(r"block|probably still good", str(e), re.I)
            return "blocked" if blocked else "used" if "403" in str(e) else "no answer"
        except Exception:  # noqa: BLE001  Whatever the network code raised.
            return "no answer"
        try:
            secret_refs.store(reference, access)
            return "" if secret_refs.resolve(reference) == access else "not kept"
        except Exception:  # noqa: BLE001  Whatever the keyring raised.
            return "not kept"

    # Jobs

    def _bank(self, step_id: str) -> tuple[Pipeline, Step]:
        """The step of this id, when it is a bank or a file of this book, and the pipeline with that step only: what a
        run of it may write is then what this step names in `writes`, and the log. The commands of the pipeline do not
        run, and nothing is pushed (NOT_USED): a click does what its preview says. check.all runs as always."""
        pipeline, steps = self._banks()
        step = next((s for s in steps if s.id == step_id), None)
        if pipeline is None or step is None:  # Also a command of the repo, or a connector of a plugin.
            refuse("not-allowed", "There is no such bank or file.")
        if pipeline.pipeline.engine != "bookbot":
            refuse("action-unavailable", "These books are refreshed by a program of their own.")
        if self._log_problem(pipeline) or self._state_problem(pipeline.pipeline.state_dir):
            refuse("not-allowed", ODD_PLACES)
        settings = pipeline.pipeline.model_copy(update=NOT_USED)
        return pipeline.model_copy(update={"steps": [step], "pipeline": settings}), step

    def _refresh_ready(self, pipeline: Pipeline) -> None:
        """Refusal when a commit of the refresh would take a change that the refresh did not make: something is staged
        for the next commit, or a file that the step writes has a change that is not committed. The run log may have
        the lines of a run that failed: they wait there for the next commit. It may have no other change. The caller
        holds the ledger lock."""
        why = core.git_top_problem(self.root)
        if why:
            raise explain(why)
        status = core.git(self.root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
        if status.returncode != 0:
            refuse("check-failed", "The history of the books folder could not be read.")
        for xy, path in gitfiles.porcelain_records(status.stdout):
            if xy[0] not in " ?!" or (pipeline.allowed(path) and path != pipeline.pipeline.log):
                refuse("not-allowed", NOT_SAVED_YET)
        log = pipeline.pipeline.log
        if log and not log_grew(custom._blob(self.root, f"HEAD:{log}"), custom._pages_bytes(self.root / log),
                                pipeline.pipeline.keep_runs):
            refuse("not-allowed", NOT_SAVED_YET)

    def _refresh_dry(self, step_id: str, answer: str = "") -> Dry:
        """What a refresh would do. answer: the saved answer of the bank, for a bank that is asked over the network."""
        from bookbot.connectors import ConnectorError, load_connector
        from bookbot.connectors.run import run_step
        from bookbot.pipeline.due import plan
        from bookbot.pipeline.status import last_good_runs

        with ledger_lock(self.root, purpose="the household pages"):
            pipeline, step = self._bank(step_id)
            self._refresh_ready(pipeline)
            if isinstance(step.options.get("rules"), str):
                plain_rules([self.root / step.options["rules"]])
            seen = {"step": step_digest(pipeline, step)}
            if answer:
                seen["answer"] = custom.digest(Path(answer).read_bytes())
            elif not getattr(load_connector(step.connector, self.root), "offline", False):
                refuse("check-failed")  # household_jobs asks the bank first.
            log = pipeline.pipeline.log
            [row] = plan(pipeline, last_good_runs(self.root / log) if log else {}, core.today(), only=[step_id])
            try:
                out = run_step(self.root, pipeline, step, row.fetch_days or step.window.days, dry_run=True, save=False,
                               raw=Path(answer) if answer else None)
            except (ConnectorError, OSError, ValueError, ArithmeticError):
                raise Refusal("check-failed", "The answer of this bank could not be read, so nothing was added."
                              if answer else "The files of this bank could not be read, so nothing was "
                              "added.") from None
        if out.would_fail:
            refuse("check-failed")
        new = int(out.report.get("new") or 0)
        waits = int(out.report.get("waiting_total") or len(out.report.get("needs_decision") or []))
        said = [f"{new} new {'line comes' if new == 1 else 'lines come'} in." if new else "There is nothing new."]
        said += [f"{waits} of them will wait for you to say what they are."] if waits else []
        return Dry(digest_of({**seen, "files": out.files, "added": out.added, "report": out.report}), said, new, waits,
                   self._fed(out.added.values()))

    @staticmethod
    def _fed(texts: Iterable[str]) -> tuple[str, ...]:
        """The accounts of the household in new ledger text."""
        from beancount.parser import parser

        entries = [e for text in texts for e in parser.parse_string(text)[0] if isinstance(e, bc.Transaction)]
        sides = [bank_side(e) for e in entries]
        return tuple(dict.fromkeys(p.account for p in sides if p is not None))

    def _refresh_real(self, step_id: str, digest: str, head: str, answer: str = "", *, trigger: str = "button",
                      append_only: bool = False, tell: Callable[[str], None] = lambda text: None) -> tuple[int, int]:
        """Run the step, when nothing changed since its preview: (the new lines, the ones that wait). The caller holds
        the gate."""
        from bookbot.fava.household_jobs import work_folder
        from bookbot.pipeline import runner

        with ledger_lock(self.root, purpose="the household pages"):
            if gitfiles.head(self.root) != head or self._refresh_dry(step_id, answer).digest != digest:
                refuse("changed-since-preview")
            pipeline, step = self._bank(step_id)
            with work_folder(self) as folder:
                work = _Refresh(self, pipeline, step, folder, head, answer, append_only, tell)
                options = runner.Options(trigger=trigger, commit=True, only=[step_id])
                done = runner.run(self.root, work.pipeline(), options, sh=work.sh, say=lambda line: None)
                changed = work.end(done.ok)
            self._own_write_ns = time.time_ns()
            self.writes += 1
        if work.earlier:
            refuse("check-failed", EARLIER_LINES)
        if changed:
            refuse("check-failed", CHANGED_WHILE)
        if not done.ok or any(s.get("status") == "failed" for s in done.steps):
            if "busy" in done.status:
                refuse("busy")
            refuse("check-failed", "The refresh did not work, so it added nothing. The page of your banks says more.")
        return (sum(int((s.get("counts") or {}).get("new") or 0) for s in done.steps),
                sum(int(s.get("waiting_total") or len(s.get("needs_decision") or [])) for s in done.steps))

    def refresh(self, session: Session, step_id: str, preview_id: str, upload_id: str = "") -> dict:
        """Start a preview of one step or of all, or (with the id of that preview) the refresh itself."""
        from bookbot.fava import household_jobs

        return household_jobs.refresh(self, session, step_id, preview_id, upload_id)

    def _start(self, session: Session, kind: str, work: Callable[[Job], None]) -> dict:
        job = Job(secrets.token_urlsafe(18), session.id, kind)

        def run() -> None:
            state = "failed"
            try:
                work(job)
                state = "done"
            except Refusal as e:
                job.code, job.sentences = e.code, [e.sentence, *job.sentences]
            except LedgerBusy:
                job.code, job.sentences = "busy", [CODES["busy"][1]]
            except Exception:  # noqa: BLE001  No text of an exception comes out.
                job.code, job.sentences = "check-failed", ["The refresh did not work."]
            finally:
                job.progress = ""
                job.state = state  # Last: a reader that sees the end sees the rest too.

        # Not a daemon, also when a thread of the server (a daemon) starts it: the end waits for its rollback (close).
        thread = threading.Thread(target=run, name="bookbot-job", daemon=False)
        with self._lock:
            if self._closing:
                refuse("busy", "bookbot is closing.")
            thread.start()  # In the lock, so that close() finds only threads that started. An error: no job.
            self._threads = [t for t in self._threads if t.is_alive()] + [thread]
            self._jobs[job.id] = job
            while len(self._jobs) > JOBS_KEPT:
                self._jobs.popitem(last=False)
        return {"ok": True, "job": job.id, "state": "running"}

    def running(self) -> bool:
        """True while a job runs."""
        with self._lock:
            return any(j.state == "running" for j in self._jobs.values())

    def busy(self) -> bool:
        """True while something is saved, or a job runs."""
        return self.gate.locked() or self.running()

    def start_clock(self) -> None:
        """Start the thread that looks at the clock: for the morning check, for staged files that are too old, and for
        the look for a new version. The two that a person turns on are off until then."""
        from bookbot import update
        from bookbot.fava import household_jobs
        from bookbot.pipeline import autocheck, status

        hour = [0.0]

        def settings():
            return prefs.of_ledger(self.ledger()).prefs.automation

        def other(day) -> bool:
            pipeline, _ = self._banks()
            if pipeline is None:
                return False
            log = pipeline.pipeline.log
            return autocheck.other_run(self.root, status.state_dir(pipeline, self.root),
                                       self.root / log if log and not self._log_problem(pipeline) else None, day)

        def also() -> None:
            from bookbot.config import is_hosted

            if hour[0] and time.monotonic() - hour[0] < 3600:
                return
            hour[0] = time.monotonic()
            self.clean_uploads()
            if not is_hosted() and settings().update_check and not update.asked_on(self.state, core.today()):
                update.look(self.state)

        self.ticker = autocheck.Ticker(self.state, settings, lambda day: household_jobs.morning(self, day), other,
                                       also)
        self.ticker.start()

    def close(self) -> None:
        """The end of the server: no new job starts, each one that runs comes to its end (with its rollback), and so
        does a save or a claim. After this, no thread of this server writes."""
        if self.ticker is not None:
            self.ticker.stop()
        with self._lock:
            self._closing = True
            threads = list(self._threads)
        for thread in threads:
            thread.join()
        self.gate.acquire()  # For good: a request that is late finds it taken.

    def job(self, session: Session | None, job_id: str) -> dict:
        """The progress of a job of this session. "current": its newest one, so that a page that was loaded again finds
        it."""
        with self._lock:
            mine = [j for j in self._jobs.values() if session is not None and j.session == session.id]
            found = (mine[-1] if mine else None) if job_id == "current" else self._jobs.get(job_id)
        if session is not None and job_id == "current" and found is None:
            return {"ok": True, "id": "", "state": "none"}
        if session is None or found is None or found.session != session.id:
            refuse("not-allowed", "There is no such job.", 404)
        return found.data()

    def accounts(self, session: Session, step_id: str, again: bool) -> dict:
        """Start the list of the accounts of a SimpleFIN connection."""
        from bookbot.fava import household_jobs

        return household_jobs.accounts(self, session, step_id, again)

    def connections(self) -> dict:
        """The page Data & Connections."""
        from bookbot.fava import connections

        return connections.view(self)

    def doctor(self) -> dict:
        """"Is everything OK?" on the page Settings: the books, then the computer, the problems first."""
        from bookbot import doctor

        rows = doctor.household_rows(self.root)
        try:
            bad, said = self._health()
        except (ops.OpError, OSError, ValueError):
            bad, said = [("bookbot could not read the books.",
                          "Ask the person who helps you with the computer to run: bookbot doctor")], []
        books = [*({"status": "fail", "text": text, "fix": fix} for text, fix in bad),
                 *({"status": "ok", "text": text, "fix": ""} for text in said)]
        order = {"fail": 0, "warn": 1}
        return {"ok": True, "rows": sorted([*books, *rows], key=lambda r: order.get(r["status"], 2))}

    def version(self) -> dict:
        """What the page Settings says of updates: the version that runs, and the newest one that bookbot knows of."""
        from bookbot import update
        from bookbot.config import is_hosted

        if is_hosted():
            return {"ok": True, "running": update.__version__, "latest": "", "ready": False, "day": "", "steps": [],
                    "can_install": False, "hosted": True}
        return {"ok": True, **update.info(self.state), "can_install": UPDATE_GATE_OPEN}

    def look_for_version(self, session: Session) -> dict:
        """Ask GitHub one time for the newest release, because the person pressed the button."""
        from bookbot import update
        from bookbot.config import is_hosted

        if is_hosted():
            refuse("not-allowed", "Updates are disabled in hosted mode.", 403)

        def work(job: Job) -> None:
            job.progress = "Looking for a new version…"
            if not update.look(self.state):
                refuse("check-failed", "bookbot could not look for a new version. Try again later.")
            job.sentences = [update.words(update.info(self.state))]

        return self._start(session, "version", work)

    def update(self, version: str) -> dict:
        """Install a version. Refused while the gate is closed: then nothing starts."""
        from bookbot.config import is_hosted

        if is_hosted():
            refuse("not-allowed", "Updates are disabled in hosted mode.", 403)
        if not UPDATE_GATE_OPEN:
            refuse("update-gated")
        from bookbot import update

        try:
            update.start(self.root, self.book.id, version)
        except update.UpdateError:
            refused = True
        else:
            refused = False
        if refused:
            refuse("not-allowed", "This is not a version that bookbot can install.")
        return {"ok": True}


if __name__ == "__main__":
    sys.exit(run_bank_step(sys.argv[1:]))
