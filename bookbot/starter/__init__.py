"""`bookbot init DIR [--demo] [--household] [--name NAME] [--title TEXT]`: a new repo of books that `bookbot check.all`
passes at once.

  bookbot init mybooks                 an empty book "personal": books.yaml, the ledger files, the agent rules
  bookbot init mybooks --demo          the same, with two years of invented data, 2024 locked, and a snapshot
  bookbot init mybooks --name home     the book id is "home"
  bookbot init mybooks --household     a household starter kit: ~20 plain everyday accounts opened on 1 January of
                                       the year before this year (so that a statement from last December imports),
                                       the MCP server with no token (books.yaml mcp.require_token false: one person,
                                       one computer, stdio), and plain-words Claude Code skills
                                       (.claude/skills/books-household, books-import, books-review, books-edit,
                                       books-month, books-undo, books-dashboard, books-find-records)
  bookbot init mybooks --household --demo [--demo-end YYYY-MM-DD]
                                       the household kit with about six months of an invented household up to that
                                       day (default: today): household_demo.py. The same day gives the same files
  bookbot init mybooks --title "Our money"   the title of the book (default: "The <name> book")
  bookbot init mybooks --uv            .mcp.json and the pre-commit hook run `uv run ...` (a uv project). The default
                                       is --uv when the folder has a uv.lock or a pyproject.toml; --no-uv turns it off

It writes these files. It refuses when one of them exists, and then it writes nothing:

  books.yaml, sources.yaml            the facts of the repo and the refresh pipeline (no step yet)
  books/<name>/main.beancount         options, plugins and includes, and the lines that turn on the dashboards, make
                                      them the first page of Fava and link each of them in its sidebar
  books/<name>/dashboards.tsx         the starter Fava dashboards (fava-dashboards 2.x): overview, money flow,
                                      transactions, to sort, accounts, more charts, data & connections, settings
  books/<name>/dashboard-prefs.yaml   with --household: how the dashboards look (names, groups, the first page)
  books/<name>/accounts.beancount     open entries and commodities
  books/<name>/prices.beancount       prices
  books/<name>/locks.beancount        the year and month locks (bookbot periods.lock writes them)
  books/<name>/years/<year>.beancount one file for each year, included by a glob
  books/<name>/imports/<year>.beancount the lines that a connector imports (empty), included by a glob
  books/<name>/rules/categorize.yaml  a rules stub
  books/snapshot.json                 the digests of the closed periods (bookbot snapshot.write)
  docs/decisions.md                   the owner decisions, one dated row each
  AGENTS.md, CLAUDE.md                the rules for agents
  .gitignore, .gitattributes, .mcp.json, .pre-commit-config.yaml
  .claude/settings.json               Claude Code: deny rules, so an agent cannot run a real write, a lock, a
                                      snapshot or a token command, or edit the locks and the config files
  .claude/skills/books-setup/SKILL.md a Claude Code skill: how to guide an owner who is new to this through a setup
                                      task. It names docs/setup-with-claude.md of this version of bookbot

The demo data comes from Beancount's own generator (`bean-example`, beancount.scripts.example) with a fixed seed and
fixed dates, so it is the same on each run with the same Beancount version. It needs no network. Its names and
amounts are invented by that generator. A file of the generator is split: open and commodity entries to
accounts.beancount, prices to prices.beancount, the rest to the file of its year.

Without --demo, the year file is that of the current year (or --year), so that the include glob matches a file.

It ends with a short summary in plain words: what it made, whether the checks pass, and one next step. --json prints
one JSON line instead (the data of init()).

The templates are in files/. AGENTS.md and CLAUDE.md end in .tmpl there, so that an agent that works on bookbot
does not read them as its own rules.
"""

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Any

from bookbot.starter import household_demo

FILES = Path(__file__).resolve().parent / "files"
DASHBOARDS = Path(__file__).resolve().parent / "dashboards" / "dashboards.tsx"  # Built from dashboards/src (build_dashboards).
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
# Names of devices in Windows: no file or folder there can have one. Refused on every system, because a books folder can
# move to Windows later.
WINDOWS_NAMES = frozenset({"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))})
# The demo data: bean-example with these arguments. Two full years; the first one is locked.
DEMO: dict[str, Any] = {"begin": "2024-01-01", "end": "2025-12-31", "birth": "1980-05-12", "seed": 2024}
DEMO_LOCK: dict[str, Any] = {"period": "2024", "on": "2025-04-15", "reason": "Demo: the books of 2024 are final"}
DEMO_TITLE = "Demo books (invented data from bean-example)"
ENTRY = re.compile(r"^(\d{4})-\d{2}-\d{2}\s+(\S+)")
GENERATOR = "import sys; from beancount.scripts.example import main; sys.exit(main())"


class InitError(Exception):
    """bookbot init cannot go on. The message says why. Nothing was written, or the message says what was."""


def _template(file: str, **values: str) -> str:
    """The text of a template with each {{key}} replaced, in one pass: a value that holds "{{" stays as it is."""
    text = (FILES / file).read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), text)


TITLE_MAX = 80


def quoted_title(title: str) -> str:
    """A title for the two places that hold it in double quotes (`option "title"` of the main file and `entity` of
    books.yaml): a backslash and a quote are escaped, the same way in both. InitError for an empty or long title, and
    for a line break, a control or an invisible character: a file must not break, and a title is one plain line."""
    if not title.strip() or len(title) > TITLE_MAX:
        raise InitError(f"the title is 1 to {TITLE_MAX} characters, not {len(title)}")
    if any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp") for c in title):
        raise InitError("the title is one line of plain text: no line break, tab, control or invisible character")
    from bookbot.launch import RESERVED_SLUGS, slugify

    slug = slugify(title)  # The address of the book in Fava, and the start of each link that init writes.
    if not slug:
        raise InitError(f"the title {title!r} has no letter and no digit. Fava makes the address of the book from "
                        'them: add one, for example "Our books"')
    if slug in RESERVED_SLUGS:
        raise InitError(f"the title {title!r} gives the book the address /{slug}/, which Fava or bookbot uses for its "
                        f'own files. Use another title, for example "{title.strip()} books"')
    return title.replace("\\", "\\\\").replace('"', '\\"')


def uv_project(target: Path) -> bool:
    """True when target is (or will be) a uv project: it has a uv.lock or a pyproject.toml."""
    return (target / "uv.lock").is_file() or (target / "pyproject.toml").is_file()


def _uv_files(files: dict[str, str]) -> dict[str, str]:
    """.mcp.json and .pre-commit-config.yaml for a uv project: each runs bookbot with `uv run`."""
    mcp = json.loads(files[".mcp.json"])
    for server in mcp["mcpServers"].values():
        server["args"] = ["run", server["command"], *server["args"]]
        server["command"] = "uv"
    hook = files[".pre-commit-config.yaml"]
    hook = "\n".join(line for line in hook.split("\n") if not line.startswith("# In a uv project"))
    hook = hook.replace("entry: bookbot --strict-plugins check.all", "entry: uv run bookbot --strict-plugins check.all")
    return {**files, ".mcp.json": json.dumps(mcp, indent=2) + "\n", ".pre-commit-config.yaml": hook}


HOUSEHOLD = FILES / "household"
HOUSEHOLD_SKILLS = ("books-household", "books-import", "books-review", "books-edit", "books-month", "books-undo",
                    "books-dashboard", "books-find-records")
MCP_BLOCK = re.compile(r"^# The MCP server .*?^  token: [^\n]*\n", re.M | re.S)  # The mcp: section of books.yaml.


def _household(files: dict[str, str], name: str, v: dict[str, str]) -> dict[str, str]:
    """The files of --household: the starter accounts of a household, the MCP server with no token (one person, one
    computer, stdio: mcp.require_token false), and the plain-words skills of Claude Code."""
    book = f"books/{name}"
    books_yaml, n = MCP_BLOCK.subn(_template("household/mcp.yaml", **v).replace("\\", "\\\\"), files["books.yaml"])
    if n != 1:
        raise InitError("the books.yaml template has no mcp: section to replace (a bug of bookbot)")
    out = {**files, "books.yaml": books_yaml,
           f"{book}/accounts.beancount": _template("household/accounts.beancount", **v),
           f"{book}/dashboard-prefs.yaml": _template("household/dashboard-prefs.yaml", **v)}
    for skill in HOUSEHOLD_SKILLS:
        out[f".claude/skills/{skill}/SKILL.md"] = _template(f"household/{skill}.md", **v)
    return out


def sidebar_links(title: str, year: int) -> str:
    """The lines of the main file that link each starter page in the sidebar of Fava, in the order of the tabs. Fava
    takes a link as it is, so it is the whole address: the book (Fava makes it from the title) and the page."""
    from bookbot.dashboards.custom import STARTER, fava_slug
    from bookbot.launch import slugify

    slug = urllib.parse.quote(slugify(title))  # Never empty and never an address of Fava itself: quoted_title.
    return "\n".join(f'{year}-01-01 custom "fava-sidebar-link" "{name}" '
                     f'"/{slug}/extension/FavaDashboards/?dashboard={fava_slug(name)}"' for _, name, _ in STARTER)


def plan(name: str, *, year: int, title: str, uv: bool = False, household: bool = False) -> dict[str, str]:
    """The files of a new repo with an empty book: path (from the repo root) -> text. uv: a uv project (_uv_files).
    household: the household starter kit (_household), whose accounts open on 1 January of the year before. title:
    plain text (quoted_title escapes it)."""
    book = f"books/{name}"
    from bookbot import __version__

    opens = str(year - 1 if household else year)
    v = {"name": name, "title": quoted_title(title), "year": str(year), "version": __version__, "opens": opens,
         "since": opens, "links": sidebar_links(title, year)}
    from bookbot.periods.ops import HEADER  # The header that periods.lock writes in a new locks file.

    files = {
        "books.yaml": _template("books.yaml", **v),
        "sources.yaml": _template("sources.yaml", **v),
        f"{book}/main.beancount": _template("main.beancount", **v),
        f"{book}/dashboards.tsx": DASHBOARDS.read_text(encoding="utf-8"),
        f"{book}/accounts.beancount": _template("accounts.beancount", **v),
        f"{book}/prices.beancount": _template("prices.beancount", **v),
        f"{book}/locks.beancount": HEADER,
        f"{book}/years/{year}.beancount": _template("year.beancount", **v),
        f"{book}/imports/{year}.beancount": _template("imports.beancount", **v),
        f"{book}/rules/categorize.yaml": _template("categorize.yaml", **v),
        "docs/decisions.md": _template("decisions.md", **v),
        "AGENTS.md": _template("AGENTS.md.tmpl", **v),
        "CLAUDE.md": _template("CLAUDE.md.tmpl", **v),
        ".gitignore": _template("gitignore", **v),
        ".gitattributes": _template("gitattributes", **v),
        ".mcp.json": _template("mcp.json", **v),
        ".pre-commit-config.yaml": _template("pre-commit-config.yaml", **v),
        ".claude/settings.json": _template("claude-settings.json", **v),
        ".claude/skills/books-setup/SKILL.md": _template("books-setup-skill.md", **v),
    }
    if household:
        files = _household(files, name, v)
    return _uv_files(files) if uv else files


def generate_example() -> str:
    """The text of bean-example with the fixed DEMO arguments, from the Beancount of this Python. No network."""
    args = ["--date-begin", DEMO["begin"], "--date-end", DEMO["end"], "--date-birth", DEMO["birth"],
            "--seed", str(DEMO["seed"])]
    try:
        done = subprocess.run([sys.executable, "-c", GENERATOR, *args], capture_output=True, text=True, timeout=300,
                              check=False, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise InitError(f"bean-example did not run: {e}") from None
    if done.returncode != 0 or not done.stdout.strip():
        tail = " ".join((done.stderr or "").strip().splitlines()[-3:])
        raise InitError(f"bean-example failed (exit {done.returncode}): {tail}")
    return done.stdout


def split_example(text: str) -> tuple[str, str, dict[int, str]]:
    """(accounts, prices, {year: entries}) of a bean-example file. Each entry keeps its text as the generator wrote
    it. Options, comments and headings are left out: the main file has its own options."""
    accounts: list[list[str]] = []
    prices: list[list[str]] = []
    years: dict[int, list[list[str]]] = {}
    block: list[str] | None = None
    for line in text.splitlines():
        m = ENTRY.match(line)
        if m:
            kind = m.group(2)
            target = accounts if kind in ("open", "close", "commodity") else prices if kind == "price" else (
                years.setdefault(int(m.group(1)), []))
            block = [line]
            target.append(block)
        elif block is not None and line[:1] in (" ", "\t") and line.strip():
            block.append(line)
        else:
            block = None

    def text_of(blocks, sep: str) -> str:
        return sep.join("\n".join(b) for b in blocks) + "\n"

    return text_of(accounts, "\n\n"), text_of(prices, "\n"), {y: text_of(b, "\n\n") for y, b in sorted(years.items())}


def demo_files(name: str, uv: bool = False, title: str = DEMO_TITLE) -> dict[str, str]:
    """The files of the demo book: those of plan(), with the data of bean-example."""
    accounts, prices, years = split_example(generate_example())
    note = (f"; Demo data: invented by Beancount's generator (bean-example, seed {DEMO['seed']}, "
            f"{DEMO['begin']} to {DEMO['end']}).\n")
    files = plan(name, year=min(years), title=title, uv=uv)
    book = f"books/{name}"
    waiting = (f"; The accounts of the lines that wait for a decision of the owner: a connector posts a line that no rule\n"
               f"; decides to one of them, with the flag !.\n"
               f"{DEMO['begin']} open Expenses:Uncategorized  USD\n{DEMO['begin']} open Income:Uncategorized  USD\n")
    files[f"{book}/accounts.beancount"] = (_template("accounts.beancount", name=name) + "\n" + note + "\n" + accounts
                                           + "\n" + waiting)
    files[f"{book}/prices.beancount"] = _template("prices.beancount", name=name) + note + "\n" + prices
    for year, text in years.items():
        head = _template("year.beancount", name=name, year=str(year))
        files[f"{book}/years/{year}.beancount"] = head + note + "\n" + text
    return files


def household_demo_files(name: str, end: dt.date, title: str, uv: bool = False) -> dict[str, str]:
    """The files of `--household --demo`: those of the household kit, with the data of household_demo up to end."""
    start = household_demo.first_day(end)
    files = plan(name, year=start.year, title=title, uv=uv, household=True)
    book = f"books/{name}"
    note = (f"; Demo data: an invented household (bookbot.starter.household_demo), {start.isoformat()} to "
            f"{end.isoformat()}. No name or number in it is of a real person or account.\n")
    for year, text in household_demo.year_texts(end).items():
        head = _template("year.beancount", name=name, year=str(year))
        files[f"{book}/years/{year}.beancount"] = head + note + "\n" + text
    files[f"{book}/rules/categorize.yaml"] = household_demo.rules_text(files[f"{book}/rules/categorize.yaml"])
    files["sources.yaml"] = household_demo.sources_text(files["sources.yaml"], name, f"{start.year - 1}-01-01")
    files[household_demo.INBOX] = household_demo.statement(end)
    return files


def init(target: Path | str, *, name: str = "personal", demo: bool = False, year: int | None = None,
         dry_run: bool = False, uv: bool | None = None, household: bool = False, title: str | None = None,
         demo_end: dt.date | None = None) -> dict:
    """Write a new repo in target (a new or an existing folder). Return the result as data. Raise InitError when the
    name is bad or a file exists (then nothing is written). uv: run bookbot with `uv run` in .mcp.json and the
    pre-commit hook; None: when target is a uv project (uv_project). household: the household starter kit; with demo,
    the invented household of household_demo up to demo_end (default: today). Without household, demo is the data of
    bean-example. title: the title of the book (quoted_title)."""
    if demo_end is not None and not (demo and household):
        raise InitError("--demo-end is for the household demo: bookbot init DIR --household --demo --demo-end DAY")
    if demo and household and year is not None:
        raise InitError("--year is not for the household demo: its days come from --demo-end")
    if demo_end is not None and not 1971 <= demo_end.year <= 9998:
        raise InitError(f"--demo-end is a day from 1971 to 9998, not {demo_end.isoformat()}")
    if not NAME.match(name):
        raise InitError(f"the book name is lower case letters, digits, '-' and '_', and starts with a letter: "
                        f"not {name!r}")
    if name in WINDOWS_NAMES:
        raise InitError(f"the book name {name!r} is the name of a device in Windows, so no folder there can have it "
                        "(and a books folder can move to Windows later). Use another name, for example home")
    target = Path(target)
    if target.exists() and not target.is_dir():
        raise InitError(f"{target} exists and is not a folder")
    home_demo = demo and household
    title = title if title is not None else household_demo.TITLE if home_demo else DEMO_TITLE if demo \
        else f"The {name} book"
    uv = uv_project(target) if uv is None else uv
    end = demo_end or dt.date.today()
    if home_demo:
        files = household_demo_files(name, end, title, uv)
    elif demo:
        files = demo_files(name, uv, title)
    else:
        files = plan(name, year=year or dt.date.today().year, title=title, uv=uv, household=household)
    snapshot_rel = "books/snapshot.json"
    there = sorted(p for p in [*files, snapshot_rel] if (target / p).exists() or (target / p).is_symlink())
    if there:
        raise InitError(f"{target} has {len(there)} of the files already ({', '.join(there[:5])}"
                        f"{', ...' if len(there) > 5 else ''}). bookbot init does not overwrite a file. Use a new "
                        "folder, or move those files away")
    out: dict[str, Any] = {"ok": True, "root": str(target), "book": name, "demo": demo, "household": household,
                           "dry_run": dry_run,
           "uv": uv, "files": sorted([*files, snapshot_rel]), "locked": [], "checks": None}
    if home_demo:
        out["demo_days"] = [household_demo.first_day(end).isoformat(), end.isoformat()]
    if dry_run:
        return out
    for rel, text in files.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8", newline="\n") as f:  # "x": never over a file that came between the check and the write.
            f.write(text)
    (target / "inbox").mkdir(exist_ok=True)  # Where the exports of banks and apps go. Not in git (.gitignore).
    done = {**out, **_finish(target.resolve(), name, demo and not household, out["files"])}
    return {**done, "next": [*done["next"], *HOUSEHOLD_NEXT]} if household and "next" in done else done


NEXT = ["git init (if this folder is not a repo yet), then commit the files", "bookbot check.all",
        "pre-commit install (optional: it runs bookbot check.all before each commit)",
        "read AGENTS.md: the rules for an agent in this repo"]
HOUSEHOLD_NEXT = [
    "bookbot mcp setup --client claude-code --no-dry-run (no token needed: books.yaml has mcp.require_token false)",
    "bookbot shortcut (a dry run), then bookbot shortcut --no-dry-run: double-click launchers for Claude and the "
    "dashboards",
    "after the setup: bookbot mcp lock-household (a dry run), then --no-dry-run: Claude Code in this folder can then no "
    "longer run commands, edit files, use the web or make worktrees (its read tools, and other MCP servers or "
    "connectors that you turned on, are not covered)"]


def _finish(root: Path, name: str, demo: bool, files: list[str]) -> dict:
    """Lock the first demo year, write the snapshot, and run the built-in checks."""
    from bookbot import checks, snapshot
    from bookbot.config import load_books
    from bookbot.ops import OpError
    from bookbot.periods.ops import LockIn, periods_lock

    locked = []
    if demo:
        try:
            out = periods_lock(LockIn(book=name, dry_run=False, root=str(root), **DEMO_LOCK))
        except OpError as e:
            return {"ok": False, "error": f"the files are written, but the lock of {DEMO_LOCK['period']} failed: {e}"}
        locked, files = [DEMO_LOCK["period"]], sorted([*files, out.prints_file])
    books = load_books(root)
    snapshot.write(books, books.root / books.names.snapshot_file, first=True)
    result = checks.check_all(checks.CheckIn(root=str(root), commands=False))
    return {"ok": result.ok, "files": files, "locked": locked, "next": NEXT,
            "checks": [f"{r.book} {r.check}: {r.detail}" for r in result.results]}


def _word(text: str) -> str:
    """A word of a command to show: as it is when it is plain, else in double quotes."""
    return text if re.fullmatch(r"[A-Za-z0-9_./:@%+=,~-]+", text) else '"' + text.replace('"', '\\"') + '"'


def _day_name(iso: str) -> str:
    day = dt.date.fromisoformat(iso)
    return f"{day.day} {household_demo.MONTH_NAMES[day.month - 1]} {day.year}"


def summary(out: dict) -> str:
    """The result of init for a person: what was made, whether the checks pass, and one next step."""
    if "error" in out:  # The files are written, but a step after them failed: the text says which.
        return f"bookbot init: {out['error']}.\nNext: bookbot check.all --root {_word(out['root'])} says what to fix."
    where = out["root"]
    if out.get("demo_days"):
        kind = (f"a household book with invented sample data, {_day_name(out['demo_days'][0])} to "
                f"{_day_name(out['demo_days'][1])}")
    elif out["demo"]:
        kind = "a demo book with two years of invented data (2024 is locked)"
    elif out["household"]:
        kind = "an empty household book, with plain everyday accounts"
    else:
        kind = "an empty book"
    if out["dry_run"]:
        return "\n".join([f"A dry run: nothing was written. It would make {len(out['files'])} files in {where}: "
                          f"{kind}.", "Next: run it again without --dry-run."])
    lines = [f"Made {kind}: {len(out['files'])} files in {where}."]
    if out["ok"]:
        lines.append(f"Checks: all {len(out.get('checks') or [])} pass.")
    else:
        lines += ["Checks: they do not all pass.", *(f"  {c}" for c in out.get("checks") or [])]
    root = _word(where)
    if not out["ok"]:
        nxt = f"bookbot check.all --root {root} says what to fix."
    elif out["demo"]:
        nxt = f"see it in your browser: bookbot view --root {root}"
    else:
        nxt = f"bookbot doctor --root {root} checks the setup and says what to do first."
    return "\n".join([*lines, f"Next: {nxt}"])


def _day(text: str) -> dt.date:
    """A day of the command line: YYYY-MM-DD only (fromisoformat alone takes 20261217 too)."""
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return dt.date.fromisoformat(text)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(f"a day as YYYY-MM-DD, not {text!r}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bookbot init", allow_abbrev=False, description=__doc__.splitlines()[0],
                                 epilog="It ends with a short summary (--json: one JSON line). Exit 0, 1 (a check "
                                        "failed) or 2 (nothing written).")
    ap.add_argument("dir", help="the folder of the new repo (new, or one without these files)")
    ap.add_argument("--demo", action="store_true", help="fill the book with invented data. Alone: two years of "
                    "bean-example, 2024 locked, a snapshot. With --household: about six months of an invented "
                    "household")
    ap.add_argument("--household", action="store_true", help="a household starter kit: plain everyday accounts, "
                    "the MCP server with no token (one person, one computer), and plain-words Claude Code skills")
    ap.add_argument("--demo-end", type=_day, default=None, metavar="YYYY-MM-DD",
                    help="the last day of the household demo (default: today)")
    ap.add_argument("--name", default="personal", help="the book id (default: personal)")
    ap.add_argument("--title", default=None, help='the title of the book (default: "The <name> book")')
    ap.add_argument("--year", type=int, default=None, help="the first year file (default: this year; not with --demo)")
    ap.add_argument("--dry-run", action="store_true", help="list the files and write nothing")
    ap.add_argument("--uv", action=argparse.BooleanOptionalAction, default=None,
                    help=".mcp.json and the pre-commit hook run `uv run ...` (default: when DIR has a uv.lock or a "
                         "pyproject.toml)")
    ap.add_argument("--json", action="store_true", help="print one JSON line, not the summary")
    args = ap.parse_args(argv)
    try:
        out = init(args.dir, name=args.name, demo=args.demo, year=args.year, dry_run=args.dry_run, uv=args.uv,
                   household=args.household, title=args.title, demo_end=args.demo_end)
    except InitError as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else f"bookbot init: {e}. Nothing was written.")
        return 2
    print(json.dumps(out, sort_keys=True) if args.json else summary(out))
    return 0 if out["ok"] else 1
