"""sources.add: add a bank to a locked household without an edit of sources.yaml by hand.

  bookbot sources.add --json '{"step": "chase-card", "name": "Chase card", "connector": "csv", "preset": "chase-card",
                               "folder": "chase card", "account": "Liabilities:CreditCard"}'      (a dry run)

sources.yaml is code, so the bounds are the feature. It adds ONE import step and ONE source, both written by bookbot
from a fixed template; the caller gives only the inputs of SourceAddIn. It never changes or removes a step, and never
writes `run`, `secret`, `triggers`, `pre_commit`, `checks`, `command` or a connector of code. A real run holds the
ledger lock, makes inbox/<folder>/ when it is missing, writes sources.yaml, runs check.all and commits sources.yaml
only; a failure puts the file back (only when it still holds the bytes of this run) and takes away the folder that it
made. On MCP and on the api surface a real run needs the word SOURCE. changes.undo never takes this commit back.

The file keeps every line: the new text is the old text with the new lines, and nothing else (the two characters `[]`
of an empty list go, and a last line gets a line end). It must read back as the old data plus exactly one step and one
source, and pass the validation of load_pipeline. A form that it cannot edit safely is refused in plain words.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

import yaml
from beancount.core import data as bdata
from beancount.parser import parser as bparser
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bookbot import checks, dates, platform
from bookbot.config import BookSet, load_books
from bookbot.edit import core
from bookbot.ops import OpError, op
from bookbot.pipeline import gitfiles
from bookbot.pipeline.sources import SOURCES_NAME, Pipeline
from bookbot.write.lock import LedgerBusy, ledger_lock

INBOX = "inbox"
WORD = "SOURCE"
STEP = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
FOLDER = re.compile(r"[A-Za-z0-9]+(?:[ _-][A-Za-z0-9]+)*")
PLAIN_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")
FIVE_DIGITS = re.compile(r"\d{5}")
NAME_SIGNS = frozenset(" &'.,()+-/")
# Letters that nobody sees (Hangul fillers): a name of them looks empty.
BLANK_LETTERS = frozenset("\u115f\u1160\u3164\uffa0")
DEVICES = frozenset({"con", "prn", "aux", "nul", *(f"{p}{n}" for p in ("com", "lpt") for n in range(10))})
GLOBS = {"csv": ("*.csv", "*.CSV"), "qif": ("*.qif", "*.QIF"),
         "ofx": ("*.ofx", "*.OFX", "*.qfx", "*.QFX", "*.qbo", "*.QBO")}
STALE_DAYS = 35
MAX_FILE_MB = 20  # The default limit of the file connectors (max_file_mb).
SHOWN_FILES = 5
KEY_MAX = 120
YEAR_GLOB = "[0-9][0-9][0-9][0-9]"
NO_FORM = "bookbot cannot edit this form of sources.yaml safely"
SETUP = "This is a setup task (books-setup), not one for sources.add. Nothing was written"
ROOT_HELP = core.ROOT_HELP


class SourceAddIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field("", strict=True, description=core.BOOK_HELP)
    step: str = Field(strict=True, description="the id of the new step: 2 to 40 lowercase letters, digits and single "
                                                "dashes, starting with a letter (chase-card)")
    name: str = Field(strict=True, description="the name of the bank or card, as the owner says it (Chase card)")
    connector: Literal["csv", "ofx", "qif"] = Field(description="csv, ofx (also QFX, QBO) or qif")
    preset: str = Field("", strict=True, description="csv: the preset that reads the file (connectors.peek suggests "
                                                     "it); ofx, qif: none")
    folder: str = Field(strict=True, description="the name of one folder directly in inbox/ (no `inbox/`)")
    account: str = Field(strict=True, description="an open bank or card account of the book (Assets or Liabilities)")
    since: str = Field("", strict=True, description="csv, qif: the first day, YYYY-MM-DD (default: the day the "
                                                    "account opens, after the locked periods); ofx: none")
    account_key: str = Field("", strict=True, description="ofx: the account key that connectors.peek shows for the "
                                                          "file in the folder (checking-1234); csv, qif: none")
    dry_run: bool = Field(True, description=core.DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class SourceAddOut(core.WriteOut):
    step: str = ""
    folder: str = ""  # inbox/<folder>
    made_folder: bool = False  # The real run made the folder (a dry run: it would).
    sources_digest: str = ""  # sha256 of the bytes of sources.yaml before the change.
    new_lines: int = 0  # The lines that a first import would add (a dry run).


def _refuse(text: str) -> OpError:
    return OpError(f"{text}. Nothing was written")


# The inputs.


def check_step(value: str) -> str:
    if not (2 <= len(value) <= 40 and STEP.fullmatch(value)):
        raise _refuse("a step id is 2 to 40 lowercase letters, digits and single dashes, and starts with a letter "
                      "(chase-card)")
    _common(value, "step id")
    return value


def check_folder(value: str) -> str:
    if value.casefold().startswith(INBOX + "/") or "/" in value or "\\" in value:
        raise _refuse(f"give the name of the folder only, without {INBOX}/ (for example: card)")
    if not (len(value) <= 40 and FOLDER.fullmatch(value)):
        raise _refuse(f"the folder is one folder directly in {INBOX}/: ASCII letters, digits, and single spaces, _ or "
                      "- between them (at most 40 characters)")
    _common(value, "folder")
    return value


def _common(value: str, what: str) -> None:
    if FIVE_DIGITS.search(value):
        raise _refuse(f"the {what} has 5 digits in a row: never put an account number in it")
    if value.casefold() in DEVICES:
        raise _refuse(f"the {what} {value!r} is the name of a device in Windows: choose another one")


def check_name(value: str) -> str:
    text = re.sub(" +", " ", unicodedata.normalize("NFC", value)).strip(" ")
    bad = sorted({f"U+{ord(c):04X}" for c in text if c in BLANK_LETTERS or not (
        c in NAME_SIGNS or unicodedata.category(c)[0] in "LM" or unicodedata.category(c) == "Nd")})
    if bad:
        raise _refuse(f"the name has a character that is not allowed ({', '.join(bad[:5])}): letters, digits, spaces "
                      "and & ' . , ( ) + - / only")
    if not 1 <= len(text) <= 60 or not any(unicodedata.category(c)[0] == "L" or c.isdigit() for c in text):
        raise _refuse("the name is 1 to 60 characters, with at least one letter or digit")
    _common(text, "name")
    return text


def app_presets() -> frozenset[str]:
    """The csv presets of an app export: the file names its own accounts (an account column)."""
    from bookbot.connectors.csvfile import PRESETS

    return frozenset(k for k, v in PRESETS.items() if v.get("columns", {}).get("account"))


def _inputs(inp: SourceAddIn) -> tuple[str, str, str]:
    """(step, name, folder), checked, and the rules of preset, since and account_key by connector."""
    from bookbot.connectors.csvfile import PRESETS
    from bookbot.connectors.peek import OFX_KEY

    step, name, folder = check_step(inp.step), check_name(inp.name), check_folder(inp.folder)
    if inp.connector == "csv":
        if inp.preset not in PRESETS:
            raise _refuse("give the preset of the csv file (connectors.peek suggests one): "
                          f"{', '.join(sorted(PRESETS))}. A CSV that no preset reads is a setup task")
    elif inp.preset:
        raise _refuse(f"the {inp.connector} connector takes no preset")
    if inp.connector == "ofx":
        if inp.since:
            raise _refuse("the ofx connector has no first day: it reads every line of the file. Leave since out")
        if not OFX_KEY.fullmatch(inp.account_key):
            raise _refuse("give the account key that connectors.peek shows for the OFX file in the folder (for "
                          "example checking-1234)")
    elif inp.account_key:
        raise _refuse(f"the {inp.connector} connector takes no account key")
    return step, name, folder


# The edit of sources.yaml.


@dataclass
class Form:
    """sources.yaml as bookbot edits it: its lines (with no line end), the line end, the BOM, and where the new items
    go."""

    lines: list[str]
    eol: str
    bom: bool
    last_eol: bool
    data: dict
    spots: dict[str, tuple[str, int, int]] = field(default_factory=dict)  # key -> (kind, line, indent)


def read_form(raw: bytes) -> Form:
    """The form of the bytes of sources.yaml. OpError (in plain words) for a form that bookbot does not edit."""
    def no(why: str) -> OpError:
        return _refuse(f"{NO_FORM}: {why}. {SETUP.split('. ')[0]}")

    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw[3 if bom else 0:].decode("utf-8")
    except UnicodeDecodeError:
        raise no("it is not UTF-8 text") from None
    if any(c in text for c in "\x85\u2028\u2029"):
        raise no("it has a line or paragraph separator (U+0085, U+2028 or U+2029)")
    crlf = "\r\n" in text
    if crlf and text.replace("\r\n", "").count("\n") or "\r" in text.replace("\r\n", ""):
        raise no("its lines end in two ways (LF and CRLF), or it has a lone CR")
    text = text.replace("\r\n", "\n")
    if any(unicodedata.category(c) == "Cc" and c not in "\n\t" for c in text):
        raise no("it has a control character")
    try:
        tokens = list(yaml.scan(text, Loader=yaml.SafeLoader))
        nodes = list(yaml.compose_all(text, Loader=yaml.SafeLoader))
    except yaml.YAMLError as e:
        raise no(f"it is not valid YAML ({' '.join(str(e).split())[:160]})") from None
    kinds = {yaml.AnchorToken: "an anchor (&)", yaml.AliasToken: "an alias (*)", yaml.TagToken: "a tag (!)",
             yaml.DirectiveToken: "a % directive", yaml.DocumentEndToken: "a document end (...)"}
    for t in tokens:
        if type(t) in kinds:
            raise no(f"it has {kinds[type(t)]}")
    starts = [t for t in tokens if isinstance(t, yaml.DocumentStartToken)]
    if len(nodes) > 1 or len(starts) > 1:
        raise no("it has more than one document")
    if starts and any(t.start_mark.index < starts[0].start_mark.index for t in tokens
                      if not isinstance(t, yaml.StreamStartToken)):
        raise no("its --- is not at its start")
    node = nodes[0] if nodes else None
    if node is not None:
        _no_twice(node, no)
    lines = text.split("\n")
    last_eol = text.endswith("\n") or not text
    if last_eol:
        lines.pop()
    form = Form(lines=lines, eol="\r\n" if crlf else "\n", bom=bom, last_eol=last_eol, data={})
    if node is None or (isinstance(node, yaml.ScalarNode) and node.value == "" and node.tag.endswith(":null")):
        form.data = {}
        form.spots = {k: ("end", len(lines), 0) for k in ("steps", "sources")}
        return form
    if not isinstance(node, yaml.MappingNode) or node.flow_style or node.start_mark.column != 0:
        raise no("the file is not a block mapping at the start of its lines (pipeline, steps, sources)")
    form.data = yaml.safe_load(text) or {}
    for key in ("steps", "sources"):
        form.spots[key] = _spot(node, key, lines, no)
    return form


def _no_twice(node, no) -> None:
    if isinstance(node, yaml.MappingNode):
        seen: set[str] = set()
        for k, v in node.value:
            if not isinstance(k, yaml.ScalarNode):
                raise no("a key is not plain text")
            if k.value == "<<":
                raise no("it has a merge key (<<)")
            if k.value in seen:
                raise no(f"the key {k.value[:40]!r} is in one mapping two times")
            seen.add(k.value)
            _no_twice(v, no)
    elif isinstance(node, yaml.SequenceNode):
        for v in node.value:
            _no_twice(v, no)


def _spot(root, key: str, lines: list[str], no) -> tuple[str, int, int]:
    """Where the new item of `key` goes: ("end", line, 0) a new key at the end; ("below", line, 2) right below the
    key line of an empty list; ("after", line, indent) after the last item of a block list."""
    found = [(k, v) for k, v in root.value if k.value == key]
    if not found:
        return ("end", len(lines), 0)
    k, v = found[0]
    line = k.start_mark.line
    if k.start_mark.column != 0:
        raise no(f"`{key}` is not at the start of its line")
    if isinstance(v, yaml.ScalarNode):
        if v.value == "" and v.style is None and v.tag.endswith(":null") and v.start_mark.line == line:
            return ("below", line + 1, 2)
        raise no(f"`{key}` is not a list")
    if not isinstance(v, yaml.SequenceNode):
        raise no(f"`{key}` is not a list")
    if v.flow_style:
        if v.value or v.start_mark.line != line or v.end_mark.line != line or not re.fullmatch(
                rf"{key}:[ ]+\[\][ ]*(?:#.*)?", lines[line]):
            raise no(f"`{key}` is a list in [ ] with items, or over more than one line: write it as a block list")
        return ("empty", line + 1, 2)
    indent = v.start_mark.column
    end = _last_line(v) + 1
    while end < len(lines) and re.match(rf"[ ]{{{indent + 1},}}#", lines[end]):
        end += 1  # A comment that is indented deeper belongs to the last item.
    return ("after", end, indent)


def _last_line(node) -> int:
    """The last line that holds text of a node (0-based)."""
    if isinstance(node, yaml.ScalarNode):
        end = node.end_mark
        return end.line - 1 if end.column == 0 and end.line > node.start_mark.line else end.line
    if not node.value:
        return node.end_mark.line
    items = node.value if isinstance(node, yaml.SequenceNode) else [v for kv in node.value for v in kv]
    last = max(_last_line(n) for n in items)
    return max(last, node.end_mark.line) if node.flow_style else last


def q(text: str) -> str:
    """A YAML string in double quotes: the JSON form, which YAML reads as the same text."""
    return json.dumps(text, ensure_ascii=False)


def step_text(step: dict, indent: int) -> list[str]:
    """The lines of the new step (a fixed template: each value is checked before). A step with the connector simplefin
    is the one of simplefin.connect."""
    o = step["options"]
    pad, inner = " " * indent, " " * (indent + 4)
    if step["connector"] == "simplefin":
        return [f"{pad}- id: {q(step['id'])}", f"{pad}  name: {q(step['name'])}", f"{pad}  connector: simplefin",
                f"{pad}  secret: {q(step['secret'])}", f"{pad}  schedule: daily", f"{pad}  windowed: true",
                f"{pad}  window: {{days: {step['window']['days']}}}", f"{pad}  feeds: [{q(step['feeds'][0])}]",
                f"{pad}  writes: [{q(step['writes'][0])}]", f"{pad}  options:",
                *(f"{inner}{k}: {q(o[k])}" for k in ("book", "out", "rules", "mappings") if k in o)]
    lines = [f"{pad}- id: {q(step['id'])}", f"{pad}  name: {q(step['name'])}", f"{pad}  connector: {step['connector']}",
             f"{pad}  schedule: manual", f"{pad}  feeds: [{q(step['feeds'][0])}]",
             f"{pad}  writes: [{q(step['writes'][0])}]", f"{pad}  options:", f"{inner}book: {q(o['book'])}"]
    if "preset" in o:
        lines.append(f"{inner}preset: {q(o['preset'])}")
    lines.append(f"{inner}files: [{', '.join(q(f) for f in o['files'])}]")
    lines.append(f"{inner}out: {q(o['out'])}")
    lines += [f"{inner}{k}: {q(o[k])}" for k in ("rules", "mappings", "account_ref", "currency", "since") if k in o]
    (key, target), = o["accounts"].items()
    lines.append(f"{inner}accounts: {{{q(key)}: {{account: {q(target['account'])}}}}}")
    return lines


def source_text(source: dict, indent: int) -> list[str]:
    pad = " " * indent
    return [f"{pad}- id: {q(source['id'])}", f"{pad}  name: {q(source['name'])}", f"{pad}  book: {q(source['book'])}",
            f"{pad}  files: [{q(source['files'][0])}]", f"{pad}  schedule: {source['schedule']}",
            f"{pad}  stale_days: {source['stale_days']}", f"{pad}  how: {q(source['how'])}"]


def edited(form: Form, step: dict, source: dict) -> bytes:
    """The new bytes of sources.yaml: the old lines with the step and the source. Raise OpError when the proof fails."""
    lines = list(form.lines)
    inserts = []
    for key, item in (("steps", step), ("sources", source)):
        kind, at, indent = form.spots[key]
        body = step_text(item, indent) if key == "steps" else source_text(item, indent)
        inserts.append((kind, at, [f"{key}:", *body] if kind == "end" else body, key))
    for kind, at, body, _ in sorted(inserts, key=lambda x: (x[1], x[3] == "sources"), reverse=True):
        if kind == "empty":
            lines[at - 1] = lines[at - 1].replace("[]", "", 1)
        lines[at:at] = body
    text = form.eol.join(lines) + form.eol
    new = (b"\xef\xbb\xbf" if form.bom else b"") + text.encode("utf-8")
    problems = proof(form, new, step, source)
    if problems:
        raise _refuse(f"{NO_FORM}: {problems[0]}. {SETUP.split('. ')[0]}")
    return new


def proof(form: Form, new: bytes, step: dict, source: dict) -> list[str]:
    """Why the new bytes are not the old file with one step and one source more (empty: they are). The text part: no
    old line is changed or gone, except `[]` of an empty list. The data part: the data is the old data and the two
    items, nothing else."""
    text = new.removeprefix(b"\xef\xbb\xbf").decode("utf-8").replace(form.eol, "\n")
    old_lines, new_lines = form.lines, text.split("\n")[:-1]
    emptied = {at - 1 for kind, at, _ in form.spots.values() if kind == "empty"}
    i = added = 0
    for line in new_lines:  # Each old line in its order; any other line is a new one.
        here = old_lines[i] if i < len(old_lines) else None
        if here is not None and (line == here or (i in emptied and line == here.replace("[]", "", 1))):
            i += 1
        else:
            added += 1
    want = len(step_text(step, 0)) + len(source_text(source, 0)) + sum(
        1 for kind, _, _ in form.spots.values() if kind == "end")
    if i != len(old_lines) or added != want:
        return [f"line {i + 1} of the old file would change"]
    try:
        back = yaml.safe_load(text)
    except yaml.YAMLError:
        return ["the new text is not valid YAML"]
    want = json.loads(json.dumps(form.data, default=str))
    for key, item in (("steps", step), ("sources", source)):
        want[key] = [*(want.get(key) or []), item]
    if not isinstance(back, dict) or repr(_plain(back)) != repr(_plain(want)) or list(back) != list(
            dict.fromkeys([*form.data, "steps", "sources"])):
        return ["the new text does not read back as the old data with one step and one source more"]
    return []


def _plain(value):
    """Data as JSON writes it (a date as its text), to compare two loads."""
    return json.loads(json.dumps(value, default=str, sort_keys=False))


# Which steps read the folder, and which accounts they feed.


MAGIC = re.compile(r"[*?[]")


def _texts(value) -> Iterator[str]:
    if isinstance(value, str):
        yield value
        if "=" in value:
            yield value.rsplit("=", 1)[1]
    elif isinstance(value, dict):
        for v in value.values():
            yield from _texts(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _texts(v)


def _match(parts: list[str], target: list[str]) -> bool:
    if not parts:
        return not target
    if parts[0] == "**":
        return any(_match(parts[1:], target[i:]) for i in range(len(target) + 1))
    return bool(target) and fnmatchcase(target[0], parts[0]) and _match(parts[1:], target[1:])


def _parts_of(text: str, root: Path) -> list[list[str]] | None:
    """The forms of a path text from the root, casefolded: as written, and with the real path of its plain start (a
    link). None: it cannot be told (`..` after a wildcard). []: not a path of the repo."""
    path = text.replace("\\", "/").strip()
    if path.startswith("~"):
        path = os.path.expanduser(path).replace("\\", "/")
    real_root = root.resolve()
    if path.startswith("/") or re.match(r"[A-Za-z]:/", path):
        for base in (str(root), str(real_root)):
            base = base.replace("\\", "/").rstrip("/") + "/"
            if path.casefold().startswith(base.casefold()):
                path = path[len(base):]
                break
        else:
            return []
    parts = [p for p in path.split("/") if p not in ("", ".")]
    plain: list[str] = []
    for p in parts:
        if MAGIC.search(p):
            break
        plain.append(p)
    if ".." in parts[len(plain):]:
        return None
    forms = []
    try:
        start = (root / Path(*plain)).resolve() if plain else real_root
        if start.is_relative_to(real_root):
            forms.append([*start.relative_to(real_root).parts, *parts[len(plain):]])
    except (OSError, RuntimeError, ValueError):
        pass
    norm = os.path.normpath("/".join(plain)).replace("\\", "/") if plain else ""
    if not norm.startswith(".."):
        forms.append([p for p in norm.split("/") if p not in ("", ".")] + parts[len(plain):])
    return [[p.casefold() for p in f] for f in forms]


SHELL_SIGNS = re.compile(r"[;|&<>()`]+")


def shell_words(text: str, depth: int = 0) -> list[str] | None:
    """The words of a command text, as a shell splits them (quotes, `\\` as `/`), each also split at `; | & < > ( )`
    and after `=`; a word with spaces in it (the text of `sh -c "..."`) is split again. None: the quotes do not
    close, so it cannot be told."""
    try:
        parts = shlex.split(text, posix=True)
    except ValueError:
        return None
    out: list[str] = []
    for part in parts:
        for piece in SHELL_SIGNS.split(part.replace("\\", "/")):
            if not piece:
                continue
            out.append(piece)
            if "=" in piece:
                out.append(piece.rsplit("=", 1)[1])
            if any(c.isspace() for c in piece) and depth < 4:
                inner = shell_words(piece, depth + 1)
                if inner is None:
                    return None
                out += inner
    return out


NAME_CHAR = re.compile(r"[a-z0-9_.-]")
PART_END = re.compile(r"[/\s\"'`,;|&<>(){}\[\]:=*?$]")


def run_reads(run: list[str], root: Path, folder: str) -> bool | None:
    """True when a `run` step may read inbox/<folder>. A rule that is safe by its form, on R, the whole text of the
    step (its arguments joined), casefolded, with `\\ ` as a space and `\\` as `/`:
      1. R holds inbox/<folder> with no letter, digit, `_`, `-` or `.` after it: the folder is read.
      2. A word of the step (shell_words) reaches the folder, or inbox itself: read.
      3. Each other place of `inbox` in R must name a different folder or file directly in inbox (a plain name, not a
         link to the folder). A place that does not (inbox alone, a wildcard, a variable, `.`): None, cannot tell."""
    text = " ".join(run)
    flat = text.casefold().replace("\\ ", " ").replace("\\", "/")
    name = folder.casefold()
    for m in re.finditer(re.escape(f"{INBOX}/") + "/*" + re.escape(name), flat):
        after = flat[m.end():m.end() + 1]
        if not after or not NAME_CHAR.match(after):
            return True
    words = shell_words(text) or []
    if any(_reads(w.strip(), root, folder) for w in dict.fromkeys(words) if w.strip()):
        return True
    real = (root / INBOX / folder).resolve()
    for m in re.finditer(INBOX, flat):
        rest = flat[m.end():]
        if rest[:1] and NAME_CHAR.match(rest[:1]):
            continue  # A longer name ("inboxes"): not the folder inbox.
        if not rest.startswith("/"):
            return None  # inbox itself.
        part = rest.lstrip("/")
        stop = PART_END.search(part)
        x, sign = (part[:stop.start()], part[stop.start()]) if stop else (part, "")
        if not x or x in (".", "..") or sign in ("*", "?", "[", "{", "$") or "$" in x:
            return None
        try:
            if (root / INBOX / x).resolve() == real:
                return True
        except (OSError, RuntimeError, ValueError):
            return None
    return False


def reads_folder(text: str, root: Path, folder: str) -> bool | None:
    """True when a path text of the options of a step reads inbox/<folder>: a file in it, the folder, or inbox itself.
    The part after `=` (`--in=inbox/card`) counts too. None: it cannot be told (a glob with `..` after a wildcard). A
    `run` step: run_reads."""
    flat = text.replace("\\", "/").strip()
    parts = [flat, flat.rsplit("=", 1)[-1]]
    found = [_reads(part.strip(), root, folder) for part in dict.fromkeys(parts) if part.strip()]
    return None if None in found else any(found)


def _reads(flat: str, root: Path, folder: str) -> bool | None:
    if "/" not in flat:
        return flat.casefold() == INBOX
    forms = _parts_of(flat, root)
    if forms is None:
        return None
    t = [INBOX, folder.casefold()]
    for parts in forms:
        if _match(parts, t) or _match(parts, t[:1]):
            return True
        if parts and parts[-1] != "**" and _match(parts[:-1], t):
            return True
        if parts and parts[-1] == "**" and _match(parts, [*t, "x"]):
            return True
    return False


# The plan.


@dataclass
class SourcePlan:
    head: str
    previews: list[str]
    warnings: list[str]
    old: bytes
    new: bytes
    folder: Path
    made: list[Path]  # The folders that a real run makes, the outer first.
    step: str
    book: str
    new_lines: int
    message: str


def _entries(path: Path) -> list[os.DirEntry]:
    try:
        with os.scandir(path) as it:
            return list(it)
    except OSError:
        return []


def _folder_place(root: Path, name: str, where: str) -> tuple[Path, bool]:
    """(the folder, whether it exists). It must be a real folder of exactly this name (no other case, no link)."""
    path = root / name
    same = [e.name for e in _entries(root) if unicodedata.normalize("NFC", e.name).casefold() == name.casefold()]
    other = [n for n in same if n != name]
    if other:
        raise _refuse(f"{where} has {other[0]!r}, which is the same name in another case or form: give that name "
                      "exactly, or rename the folder")
    if not same:
        return path, False
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or getattr(path, "is_junction", lambda: False)():
        raise _refuse(f"{core.rel_path(root, path) if path != root else name} is a link: bank files must be in a "
                      "real folder of the books")
    if not stat.S_ISDIR(st.st_mode):
        raise _refuse(f"{name} in {where} is not a folder")
    if os.path.normcase(os.path.realpath(path)) != os.path.normcase(os.path.join(os.path.realpath(root), name)):
        raise _refuse(f"{name} in {where} leads to another place (a link or a junction)")
    return path, True


def _git_ready(root: Path) -> None:
    why = core.git_top_problem(root)
    if why:
        raise _refuse(f"sources.add commits sources.yaml, and {why}")
    if SOURCES_NAME not in gitfiles.tracked([SOURCES_NAME], root):
        raise _refuse(f"{SOURCES_NAME} is not saved in git yet: commit it first")
    if SOURCES_NAME in gitfiles.changed(root) or gitfiles.unlike(root, gitfiles.head(root), [SOURCES_NAME]):
        raise _refuse(f"{SOURCES_NAME} has changes that are not committed (or staged; or git was told not to look at "
                      f"it). Save them with a commit, or undo them (git restore --staged --worktree {SOURCES_NAME}), "
                      "first")


def _rules_file(root: Path, book) -> str:
    for rel in [*book.rules, f"{book.ledger_dir}/rules/categorize.yaml"]:
        if PLAIN_PATH.fullmatch(rel) and ".." not in rel.split("/") and (root / rel).is_file():
            return rel
    return ""


def _currency(ledger: core.Ledger, account: str) -> str:
    for e in ledger.entries:
        if isinstance(e, bdata.Open) and e.account == account and e.currencies and len(e.currencies) == 1:
            return str(e.currencies[0])
    return ledger.currency() or "USD"


def after_locks(ledger: core.Ledger) -> dt.date | None:
    """The first day after the last locked year or month of the book (None: nothing is locked). A line of an import
    on or after it never falls in a locked period."""
    ends = [dt.date(ledger.last_locked_year, 12, 31)] if ledger.last_locked_year else []
    for month in ledger.locked_months:
        year, number = int(month[:4]), int(month[5:7])
        ends.append(dt.date(year + number // 12, number % 12 + 1, 1) - dt.timedelta(days=1))
    return max(ends) + dt.timedelta(days=1) if ends else None


def _first_day(ledger: core.Ledger, account: str, given: str) -> str:
    """The first day of the step: the day the account opens, or the first day after the last locked period when that
    is later. A given day must be in that range, and not after today."""
    opens = ledger.opens[account]
    free = after_locks(ledger)
    today = core.today()
    if given:
        day = dates.date_of(given, "since")
        if day < opens:
            raise _refuse(f"the first day {day} is before {account} opens ({opens}): give {opens} or later")
        if day > today:
            raise _refuse(f"the first day {day} is in the future")
        if free is not None and day < free:
            raise _refuse(f"the first day {day} is not after the locked periods (a line of a locked year or month "
                          f"would be refused): give {free} or later")
        return day.isoformat()
    return max(opens, free or opens).isoformat()


def _app_key(root: Path, files: list[Path], preset: str) -> str:
    """The one account that every row of every file names, as the connector makes it. OpError otherwise."""
    from bookbot.connectors import Batch, clean_text
    from bookbot.connectors.csvfile import CsvFile, Options
    from bookbot.connectors.peek import INSTRUCTION

    opts = Options.model_validate({"files": ["x"], "out": "x/{year}.beancount", "preset": preset, "account_ref": ""})
    conn = CsvFile()
    keys: set[str] = set()
    for path in files:
        raw = path.read_bytes()
        try:
            text = raw.decode(opts.encoding)
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
        rows = conn._rows(text, path.name, opts, Batch()) or []
        for _, day, row in rows:
            try:
                txn, _, _ = conn._line(row, day, opts, {}, {})
            except ValueError:
                continue
            if txn is not None:
                keys.add(txn.account_ref)
    if "" in keys:
        raise _refuse("a row of the file names no account. With this preset each row must name one; this is a setup "
                      "task")
    if len(keys) != 1:
        raise _refuse(f"the files name {len(keys) or 'no'} accounts{'' if keys else ' (no row was read)'}: sources.add "
                      "takes an export of one account. Several accounts are a setup task")
    key = keys.pop()
    if (clean_text(key, KEY_MAX + 1) != key or len(key) > KEY_MAX or not key.isprintable() or FIVE_DIGITS.search(key)
            or "<" in key or ">" in key or INSTRUCTION.search(key)):
        raise _refuse("the account name in the file has characters or digits that bookbot does not copy into "
                      "sources.yaml (an account number, a mark, or words of an instruction). This is a setup task")
    return key


def _files_found(root: Path, folder: Path, there: bool, connector: str) -> list[Path]:
    """The files that the step would read: directly in the folder, by its globs. A link is refused, and so is a file
    over the limit of the connector."""
    if not there:
        return []
    found = []
    for e in sorted(_entries(folder), key=lambda e: e.name):
        if e.is_symlink():
            raise _refuse(f"{INBOX}/{folder.name}/ has a link ({e.name!r}): put the file itself there")
        if not any(fnmatchcase(e.name, g) for g in GLOBS[connector]) or not e.is_file(follow_symlinks=False):
            continue
        if e.stat(follow_symlinks=False).st_size > MAX_FILE_MB * 1024 * 1024:
            raise _refuse(f"{e.name!r} is over {MAX_FILE_MB} MB, the limit of the connector")
        found.append(Path(e.path))
    return found


def _peek(root: Path, rel: str):
    from bookbot.connectors.peek import PeekIn, peek

    return peek(PeekIn(path=rel, root=str(root))).files[0]


def _feeds(root: Path, pipeline: Pipeline, conn: str) -> tuple[list[tuple[str, str, str, str]], set[str]]:
    """((step, connector, preset, account) for each account that a connector step feeds; the account keys of the
    steps of this connector, casefolded)."""
    from bookbot.connectors import ConnectorError, check_options

    fed, keys = [], set()
    for s in pipeline.steps:
        if not s.connector:
            continue
        try:
            opts = check_options(s.connector, s.options, root, s.id)
        except (ConnectorError, ValueError, OSError):
            opts = None
        accounts = getattr(opts, "accounts", {}) or {}
        preset = str((s.options or {}).get("preset") or "")
        for key, target in accounts.items():
            fed.append((s.id, s.connector, preset, getattr(target, "account", "")))
            if s.connector == conn:
                keys.add(str(key).casefold())
        if s.connector == conn:
            keys |= {str(x).casefold() for x in getattr(opts, "ignore_accounts", []) or []}
            ref = getattr(opts, "account_ref", "")
            if ref:
                keys.add(str(ref).casefold())
    return fed, keys


def _last_line_of(ledger: core.Ledger, account: str) -> dt.date | None:
    days = [e.date for e in ledger.transactions() if any(p.account == account for p in e.postings)]
    return max(days, default=None)


def _mapping_entries(root: Path, pipeline: Pipeline, books: BookSet) -> set[str]:
    """The step ids that a mappings file of the repo has an entry for, casefolded."""
    from bookbot.connectors.mappings import DEFAULT_NAME, parse

    paths = {str((s.options or {}).get("mappings")) for s in pipeline.steps if (s.options or {}).get("mappings")}
    paths |= {f"{b.ledger_dir}/rules/{DEFAULT_NAME}" for b in books}
    found = set()
    for rel in paths:
        path = root / rel
        if PLAIN_PATH.fullmatch(rel) and path.is_file():
            try:
                found |= {k.casefold() for k in parse(path.read_text(encoding="utf-8"), rel).steps}
            except (ValueError, OSError):
                continue
    return found


def make_plan(books: BookSet, inp: SourceAddIn, *, preview: bool) -> SourcePlan:
    from bookbot.connectors import ConnectorError, check_options, load_connector
    from bookbot.connectors.peek import _money_out, shown_paths
    from bookbot.connectors.post import load_rules
    from bookbot.pipeline.sources import load_pipeline

    step_id, name, folder_name = _inputs(inp)
    root = books.root.resolve()
    ledger = core.load_ledger(books, inp.book)
    if ledger.errors:
        raise _refuse(f"the book {ledger.book.id} has {len(ledger.errors)} load errors. Fix them first (bookbot "
                      "check.all)")
    book = ledger.book
    account = inp.account
    why = ledger.inactive(account, core.today()) if account in ledger.opens else "it is not open"
    if why or not account.startswith(core.FUNDING) or core.is_transfer_target(account):
        raise _refuse(f"{account!r} is not an open bank or card account of the book {book.id} (Assets or "
                      "Liabilities, not a transfer or cash account). Open it first with accounts.add")
    if not PLAIN_PATH.fullmatch(book.ledger_dir) or ".." in book.ledger_dir.split("/"):
        raise _refuse(f"the folder of the book {book.id} ({book.ledger_dir!r}) is not a plain path. {SETUP}")
    imports = book.ledger_path / "imports"
    if not core.includes_match(ledger, imports / f"{step_id}-2000.beancount"):
        raise _refuse(f"{book.main} does not include {book.ledger_dir}/imports/*.beancount. {SETUP}")
    old_files = [e.name for e in _entries(imports)
                 if re.fullmatch(rf"{re.escape(step_id)}-\d{{4}}\.beancount", e.name, re.I)]
    if old_files:
        raise _refuse(f"{book.ledger_dir}/imports/{old_files[0]} exists already (a step of this id before): choose "
                      "another id")
    _git_ready(root)
    path = root / SOURCES_NAME
    if not path.exists():
        raise _refuse(f"there is no {SOURCES_NAME}. {SETUP}")
    if path.is_symlink() or not path.is_file():
        raise _refuse(f"{SOURCES_NAME} is a link or not a plain file. {SETUP}")
    old = path.read_bytes()
    form = read_form(old)
    try:
        pipeline = load_pipeline(path)
    except (ValueError, OSError) as e:
        raise _refuse(f"{SOURCES_NAME} does not load now: {' '.join(str(e).split())[:200]}") from None
    if pipeline.pipeline.engine != "bookbot":
        raise _refuse(f"this repo runs its own pipeline (engine: external). {SETUP}")
    try:
        load_connector(inp.connector, root)
    except ConnectorError as e:
        raise _refuse(f"{e}. {SETUP}") from None
    taken = {s.id.casefold() for s in pipeline.steps} | {s.id.casefold() for s in pipeline.sources}
    if step_id.casefold() in taken:
        raise _refuse(f"a step or a source with the id {step_id!r} exists (case does not count): choose another id")
    if step_id.casefold() in _mapping_entries(root, pipeline, books):
        raise _refuse(f"a mappings file has an entry for {step_id!r} already: choose another id")

    inbox, inbox_there = _folder_place(root, INBOX, "the books folder")
    folder, there = _folder_place(inbox, folder_name, f"{INBOX}/") if inbox_there else (inbox / folder_name, False)
    for s in pipeline.steps:
        for text, hit in [*((t, reads_folder(t, root, folder_name)) for t in _texts(s.options or {})),
                          *([(" ".join(s.run), run_reads(s.run, root, folder_name))] if s.run else [])]:
            if hit is None:
                raise _refuse(f"the step {s.id} names inbox in a way that bookbot cannot read for sure "
                              f"({text[:80]!r}), so it cannot tell whether that step reads {INBOX}/{folder_name}/. A "
                              "person can add this bank by hand (books-setup)")
            if hit:
                raise _refuse(f"the step {s.id} reads {INBOX}/{folder_name}/ already: use another folder for this "
                              "bank")

    files = _files_found(root, folder, there, inp.connector)
    rel = f"{INBOX}/{folder_name}"
    found = [_peek(root, f"{rel}/{f.name}") for f in files]
    warnings: list[str] = []
    key = step_id
    if inp.connector == "csv":
        with_lines = [f for f in found if f.rows]
        if with_lines and not any(inp.preset in f.suggested_presets for f in with_lines):
            hint = sorted({p for f in with_lines for p in f.suggested_presets})
            raise _refuse(f"the preset {inp.preset} reads no CSV file in {rel}/ (peek suggests: "
                          f"{', '.join(hint) or 'none'}). A CSV that no preset reads is a setup task")
        others = [f for f in with_lines if inp.preset not in f.suggested_presets]
        if others:
            warnings.append(f"the preset {inp.preset} does not read {len(others)} of the CSV files in the folder")
        signs = {_money_out(p) for f in with_lines for p in f.suggested_presets} - {""}
        if len(signs) > 1:
            warnings.append("the presets that read this file differ on the sign of money out: check the money out and "
                            "the money in below")
        if inp.preset in app_presets():
            if not files:
                raise _refuse(f"this preset reads an app export that names its own accounts: put the file in {rel}/ "
                              "first, so that bookbot can see which one account it names")
            key = _app_key(root, files, inp.preset)
    elif inp.connector == "ofx":
        if not any(inp.account_key in f.account_keys for f in found):
            shown = sorted({k for f in found for k in f.account_keys})
            raise _refuse(f"no OFX file in {rel}/ has the account key {inp.account_key!r} "
                          f"({'its keys: ' + ', '.join(shown) if shown else 'put the file in the folder first'})")
        key = inp.account_key
    fed, keys = _feeds(root, pipeline, inp.connector)
    if key.casefold() in keys:
        raise _refuse(f"another {inp.connector} step uses the account key {key!r}: both would make the same "
                      "import-ids. This is a setup task")
    for sid, conn, preset, acc in fed:
        if acc != account:
            continue
        if conn == inp.connector and (conn == "qif" or (conn == "csv" and preset == inp.preset)):
            raise _refuse(f"the step {sid} feeds {account} with the same connector{' and preset' if preset else ''} "
                          "already: put the new file in the folder of that step")
        last = _last_line_of(ledger, account)
        warnings.append(f"the step {sid} feeds {account} already: two sources of the same days give each line twice"
                        + (f". To start after its last line, give the first day {last + dt.timedelta(days=1)}"
                           if last and inp.connector != "ofx" else ""))
        break

    since = "" if inp.connector == "ofx" else _first_day(ledger, account, inp.since)
    rules = _rules_file(root, book)
    out_rel = f"{book.ledger_dir}/imports/{step_id}-{{year}}.beancount"
    writes = f"{book.ledger_dir}/imports/{step_id}-{YEAR_GLOB}.beancount"
    options: dict[str, Any] = {"book": book.id}
    if inp.preset:
        options["preset"] = inp.preset
    options["files"] = [f"{rel}/{g}" for g in GLOBS[inp.connector]]
    options["out"] = out_rel
    if rules:
        options["rules"] = rules
    options["mappings"] = f"{book.ledger_dir}/rules/mappings.yaml"
    if inp.connector != "ofx":
        options["account_ref"] = step_id
        options["currency"] = _currency(ledger, account)
        options["since"] = since
    options["accounts"] = {key: {"account": account}}
    step = {"id": step_id, "name": name, "connector": inp.connector, "schedule": "manual", "feeds": [step_id],
            "writes": [writes], "options": options}
    source = {"id": step_id, "name": name, "book": book.id, "files": [writes], "schedule": "manual",
              "stale_days": STALE_DAYS, "how": f"Put a new file of this bank in {rel}/, then ask for an import"}
    new = edited(form, step, source)
    new_data = yaml.safe_load(new.removeprefix(b"\xef\xbb\xbf").decode("utf-8"))
    try:
        new_pipeline = Pipeline.model_validate(new_data, context={"root": root})
        opts = check_options(inp.connector, options, root, step_id)
        load_rules(root, opts)  # type: ignore[arg-type]  # A file connector: PostingOptions.
    except (ValidationError, ConnectorError, ValueError, OSError) as e:
        raise _refuse(f"the new step does not load: {' '.join(str(e).split())[:300]}") from None

    previews = [f"New bank: {q(name)} (step {step_id}, {inp.connector}"
                + (f", preset {inp.preset})" if inp.preset else ")"),
                f"Lines go to: {account}" + (f", from {since} on" if since else ", every line of the file")
                + f", book {book.id}",
                f"Folder: {rel}/" + ("" if there else " (new)")]
    if key != step_id and inp.connector == "csv":
        previews.append(f"The account in the file: {q(key)}")
    shown_names = shown_paths([Path(f.path).name for f in found[:SHOWN_FILES]], "")  # The rule of inbox.status.
    for f, label in zip(found[:SHOWN_FILES], shown_names, strict=True):
        what = f"{f.kind}, {f.rows} lines" + (f", {f.date_min} to {f.date_max}" if f.date_min else "")
        if f.suggested_presets:
            what += f"; presets {', '.join(f.suggested_presets)}"
        if f.account_keys:
            what += f"; keys {', '.join(f.account_keys)}"
        previews.append(f"Found: {q(label)}: {what}")
    if len(found) > SHOWN_FILES:
        previews.append(f"and {len(found) - SHOWN_FILES} more files")
    if not found:
        previews.append("No file there yet: the step does nothing until one is there.")
    new_lines = 0
    if preview:
        problems = core.failing(checks.run_checks(books, list(books), commands=False, load=checks.load_uncached))
        if problems:
            raise _refuse("the checks of the books fail now, so a real run would be undone: " + "; ".join(problems[:3]))
        if found:
            line, new_lines = _first_import(root, new_pipeline, step_id, account)
            previews.append(line)
    previews += [f"Note: {w}." for w in warnings]
    head = f"add one import step to {SOURCES_NAME} for {account}, then commit that file"
    message = (f"bookbot sources.add: step {step_id}\n\n{inp.connector} files in {rel}/ go to {account} "
               f"(book {book.id}).")
    made = [p for p in (inbox, folder) if not p.exists()]
    return SourcePlan(head=head, previews=previews, warnings=warnings, old=old, new=new, folder=folder, made=made,
                      step=step_id, book=book.id, new_lines=new_lines, message=message)


def _first_import(root: Path, pipeline: Pipeline, step_id: str, account: str) -> tuple[str, int]:
    """A line on the first import of the new step (a dry run that keeps nothing), and its number of new lines."""
    from bookbot.connectors import ConnectorError
    from bookbot.connectors.run import held_back, run_step

    step = pipeline.step(step_id)
    try:
        out = run_step(root, pipeline, step, step.window.days, dry_run=True, save=False)
    except (ConnectorError, OSError, ValueError, ArithmeticError) as why:
        return f"A first import cannot run yet: {' '.join(str(why).split())[:200]}", 0
    report = out.report
    new, waits = int(report.get("new", 0) or 0), int(report.get("waiting_total", 0) or 0)
    money: dict[str, list] = {"out": [0, {}], "in": [0, {}]}
    for text in out.added.values():
        entries, _, _ = bparser.parse_string(text)
        for e in entries:
            if not isinstance(e, bdata.Transaction):
                continue
            for p in e.postings:
                if p.account == account and p.units is not None and isinstance(p.units.number, Decimal):
                    side = money["out" if p.units.number < 0 else "in"]
                    side[0] += 1
                    side[1][p.units.currency] = side[1].get(p.units.currency, Decimal(0)) + abs(p.units.number)
    parts = []
    for way in ("out", "in"):
        count, sums = money[way]
        amounts = ", ".join(f"{core.amount_text(n)} {c}" for c, n in sorted(sums.items())) or "0.00"
        parts.append(f"{count} money {way}, {amounts}")
    kinds: dict[str, int] = {}
    for a in report.get("alerts") or []:
        m = re.match(r"([A-Z][A-Z ]+[A-Z]):", a)
        kind = m.group(1) if m else "OTHER"
        kinds[kind] = kinds.get(kind, 0) + 1
    held = held_back(report, waits)  # Lines that look like ones in the books: the import does not add them.
    also = f", and {held} possible duplicate{'s' if held > 1 else ''} would wait for a decision" if held else ""
    line = (f"A first import would add {new} new lines ({waits - held} would wait to be sorted{also}): "
            + "; ".join(parts)
            + (". Alerts: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())) if kinds else ""))
    return line, new


# The operation.


def _put_back(path: Path, old: bytes, new: bytes, made: list[Path]) -> list[str]:
    """Put the file back when it still holds the bytes of this run, and take away the folders that this run made (only
    when they are empty). What could not be done, in words."""
    said = []
    try:
        if not gitfiles.install(path, old, new) and gitfiles.content(path) != old:
            said.append(f"{SOURCES_NAME} changed while bookbot worked (it was saved in another program): it stays as "
                        "it is. Look at it")
    except OSError as e:
        said.append(f"{SOURCES_NAME} could not be put back ({e})")
    for folder in reversed(made):
        with contextlib.suppress(OSError):
            folder.rmdir()
    return said


def _blob(root: Path) -> bytes | None:
    r = subprocess.run([platform.git_command(root), "-C", str(root), "cat-file", "blob", f"HEAD:{SOURCES_NAME}"],
                       capture_output=True, check=False, **platform.headless_kwargs())
    return r.stdout if r.returncode == 0 else None


def _write(books: BookSet, plan: SourcePlan, result: dict, start: gitfiles.Tip) -> dict:
    with gitfiles.OwnCommit(books.root.resolve(), [SOURCES_NAME], start) as own:
        return _write_and_commit(books, plan, result, own)


def _write_and_commit(books: BookSet, plan: SourcePlan, result: dict, own: gitfiles.OwnCommit) -> dict:
    from bookbot.pipeline.sources import load_pipeline

    root = own.root
    path = root / SOURCES_NAME
    notes: list[str] = []
    for folder in plan.made:
        folder.mkdir()
    try:
        if not gitfiles.install(path, plan.new, plan.old):
            said = _put_back(path, plan.old, plan.new, plan.made)
            return {**result, "ok": False, "problems": [f"{SOURCES_NAME} changed while bookbot read it", *said],
                    "summary": f"Nothing was written: {SOURCES_NAME} changed meanwhile. Try again."}
        load_pipeline(path)
        live, commands = core.checks_apart(books, own)
        bad = core.check_all_now(live)
        if bad:
            said = _put_back(path, plan.old, plan.new, plan.made)
            return {**result, "ok": False, "problems": [f"check.all fails after the write: {'; '.join(bad[:3])}",
                                                        *said],
                    "summary": "Nothing was written (the file is back as it was): check.all fails with the new step."}
        if path.read_bytes() != plan.new:
            said = _put_back(path, plan.old, plan.new, plan.made)
            return {**result, "ok": False, "problems": [f"{SOURCES_NAME} changed while the checks ran", *said],
                    "summary": f"No commit: {SOURCES_NAME} was saved in another program while the checks ran. Its "
                               "text stays as it is."}
        committed, why = core.commit_files(root, [SOURCES_NAME], plan.message, own=own, ours={SOURCES_NAME: plan.new},
                                           notes=notes, commands=commands)
    except BaseException:  # An interrupt too. A commit that was made stays; else nothing stays written.
        if not own.made() and _blob(root) != plan.new:  # Else the commit of another program took the new text.
            _put_back(path, plan.old, plan.new, plan.made)
        raise
    if not committed and _blob(root) == plan.new:
        return {**result, "ok": False, "problems": [why],
                "summary": f"The new step is in {SOURCES_NAME}, in a commit that another program made at the same "
                           f"time, not in one of its own: {why}. Look at history.list."}
    if not committed:
        said = _put_back(path, plan.old, plan.new, plan.made)
        return {**result, "ok": False, "problems": [why, *said],
                "summary": f"Nothing was written (the file is back as it was): the commit failed: {why}."}
    warnings = [*(result.get("warnings") or []), *notes, *own.notes()]
    if gitfiles.content(path) != plan.new:
        warnings.append(f"{SOURCES_NAME} was saved in another program at the same time: that text stays, it is not in "
                        f"the commit {committed}, and no check saw it. It may not have the new step. Look at it")
    return {**result, "written": True, "committed": committed, "warnings": warnings, "made_folder": bool(plan.made),
            "summary": f"Done: added the step {plan.step} to {SOURCES_NAME}. check.all passes. Commit {committed}."}


@op("sources.add", SourceAddIn, SourceAddOut, writes=True, confirm=WORD, surfaces=("cli", "mcp", "api"))
def sources_add(inp: SourceAddIn) -> dict:
    """Add a bank or card: one import step and its source in sources.yaml, written by bookbot (a csv, ofx or qif file
    in one folder of inbox/, to one open account), then check.all and a commit of sources.yaml only.

    It only adds: it refuses an id that exists, a folder that another step reads and an account that another step of
    the same kind feeds. A file of a form that it cannot edit safely is refused. changes.undo does not take it back."""
    books = load_books(inp.root)
    root = books.root.resolve()
    try:
        with contextlib.nullcontext() if inp.dry_run else ledger_lock(root, purpose="sources.add"):
            start = gitfiles.Tip("HEAD", "")
            with contextlib.suppress(OSError):  # With no git, make_plan says so.
                start = gitfiles.tip(root)
            plan = make_plan(books, inp, preview=inp.dry_run)
            result = {**SourceAddOut(ok=True, dry_run=inp.dry_run, book=plan.book,
                                     files=[SOURCES_NAME], previews=plan.previews, warnings=plan.warnings,
                                     step=plan.step, folder=f"{INBOX}/{plan.folder.name}",
                                     made_folder=bool(plan.made), new_lines=plan.new_lines,
                                     sources_digest=hashlib.sha256(plan.old).hexdigest()).model_dump()}
            if inp.dry_run:
                return {**result, "summary": f"Dry run: nothing changed. A real run would {plan.head}. The checks "
                                             "pass."}
            return _write(books, plan, result, start)
    except LedgerBusy as e:
        raise OpError(f"{e} Try again when it is done. Nothing was written") from None
