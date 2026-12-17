"""`bookbot init DIR [--demo] [--name NAME]`: a new repo of books that `bookbot check.all` passes at once.

  bookbot init mybooks                 an empty book "personal": books.yaml, the ledger files, the agent rules
  bookbot init mybooks --demo          the same, with two years of invented data, 2024 locked, and a snapshot
  bookbot init mybooks --name home     the book id is "home"
  bookbot init mybooks --household     a household starter kit: ~20 plain everyday accounts opened on 1 January of
                                       this year, the MCP server with no token (books.yaml mcp.require_token false:
                                       one person, one computer, stdio), and plain-words Claude Code skills
                                       (.claude/skills/books-household, books-import, books-review, books-edit,
                                       books-month, books-undo, books-dashboard). Not with --demo
  bookbot init mybooks --uv            .mcp.json and the pre-commit hook run `uv run ...` (a uv project). The default
                                       is --uv when the folder has a uv.lock or a pyproject.toml; --no-uv turns it off

It writes these files. It refuses when one of them exists, and then it writes nothing:

  books.yaml, sources.yaml            the facts of the repo and the refresh pipeline (no step yet)
  books/<name>/main.beancount         options, plugins and includes, and the line that turns on the dashboards
  books/<name>/dashboards.tsx         the starter Fava dashboards (fava-dashboards 2.x): overview, net worth,
                                      spending, income and expenses, cash and cards, review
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

The templates are in files/. AGENTS.md and CLAUDE.md end in .tmpl there, so that an agent that works on bookbot
does not read them as its own rules.
"""

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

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
    text = (FILES / file).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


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
                    "books-dashboard")
MCP_BLOCK = re.compile(r"^# The MCP server .*?^  token: [^\n]*\n", re.M | re.S)  # The mcp: section of books.yaml.


def _household(files: dict[str, str], name: str, v: dict[str, str]) -> dict[str, str]:
    """The files of --household: the starter accounts of a household, the MCP server with no token (one person, one
    computer, stdio: mcp.require_token false), and the plain-words skills of Claude Code."""
    book = f"books/{name}"
    books_yaml, n = MCP_BLOCK.subn(_template("household/mcp.yaml", **v).replace("\\", "\\\\"), files["books.yaml"])
    if n != 1:
        raise InitError("the books.yaml template has no mcp: section to replace (a bug of bookbot)")
    out = {**files, "books.yaml": books_yaml, f"{book}/accounts.beancount": _template("household/accounts.beancount", **v)}
    for skill in HOUSEHOLD_SKILLS:
        out[f".claude/skills/{skill}/SKILL.md"] = _template(f"household/{skill}.md", **v)
    return out


def plan(name: str, *, year: int, title: str, uv: bool = False, household: bool = False) -> dict[str, str]:
    """The files of a new repo with an empty book: path (from the repo root) -> text. uv: a uv project (_uv_files).
    household: the household starter kit (_household)."""
    book = f"books/{name}"
    from bookbot import __version__

    v = {"name": name, "title": title, "year": str(year), "version": __version__}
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


def demo_files(name: str, uv: bool = False) -> dict[str, str]:
    """The files of the demo book: those of plan(), with the data of bean-example."""
    accounts, prices, years = split_example(generate_example())
    note = (f"; Demo data: invented by Beancount's generator (bean-example, seed {DEMO['seed']}, "
            f"{DEMO['begin']} to {DEMO['end']}).\n")
    files = plan(name, year=min(years), title=DEMO_TITLE, uv=uv)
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


def init(target: Path | str, *, name: str = "personal", demo: bool = False, year: int | None = None,
         dry_run: bool = False, uv: bool | None = None, household: bool = False) -> dict:
    """Write a new repo in target (a new or an existing folder). Return the result as data. Raise InitError when the
    name is bad or a file exists (then nothing is written). uv: run bookbot with `uv run` in .mcp.json and the
    pre-commit hook; None: when target is a uv project (uv_project). household: the household starter kit (not with
    demo: the demo has its own accounts)."""
    if demo and household:
        raise InitError("--household and --demo do not go together: the demo has its own invented accounts. Use one")
    if not NAME.match(name):
        raise InitError(f"the book name is lower case letters, digits, '-' and '_', and starts with a letter: "
                        f"not {name!r}")
    if name in WINDOWS_NAMES:
        raise InitError(f"the book name {name!r} is the name of a device in Windows, so no folder there can have it "
                        "(and a books folder can move to Windows later). Use another name, for example home")
    target = Path(target)
    if target.exists() and not target.is_dir():
        raise InitError(f"{target} exists and is not a folder")
    title = DEMO_TITLE if demo else f"The {name} book"
    uv = uv_project(target) if uv is None else uv
    files = demo_files(name, uv) if demo else plan(name, year=year or dt.date.today().year, title=title, uv=uv,
                                                   household=household)
    snapshot_rel = "books/snapshot.json"
    there = sorted(p for p in [*files, snapshot_rel] if (target / p).exists() or (target / p).is_symlink())
    if there:
        raise InitError(f"{target} has {len(there)} of the files already ({', '.join(there[:5])}"
                        f"{', ...' if len(there) > 5 else ''}). bookbot init does not overwrite a file. Use a new "
                        "folder, or move those files away")
    out: dict[str, Any] = {"ok": True, "root": str(target), "book": name, "demo": demo, "household": household,
                           "dry_run": dry_run,
           "uv": uv, "files": sorted([*files, snapshot_rel]), "locked": [], "checks": None}
    if dry_run:
        return out
    for rel, text in files.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8", newline="\n") as f:  # "x": never over a file that came between the check and the write.
            f.write(text)
    (target / "inbox").mkdir(exist_ok=True)  # Where the exports of banks and apps go. Not in git (.gitignore).
    done = {**out, **_finish(target.resolve(), name, demo, out["files"])}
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bookbot init", allow_abbrev=False, description=__doc__.splitlines()[0],
                                 epilog="It prints one JSON line. Exit 0, 1 (a check failed) or 2 (nothing written).")
    ap.add_argument("dir", help="the folder of the new repo (new, or one without these files)")
    kind = ap.add_mutually_exclusive_group()
    kind.add_argument("--demo", action="store_true", help="fill the book with invented data, lock 2024, write a "
                      "snapshot")
    kind.add_argument("--household", action="store_true", help="a household starter kit: plain everyday accounts, "
                      "the MCP server with no token (one person, one computer), and plain-words Claude Code skills")
    ap.add_argument("--name", default="personal", help="the book id (default: personal)")
    ap.add_argument("--year", type=int, default=None, help="the first year file (default: this year; not with --demo)")
    ap.add_argument("--dry-run", action="store_true", help="list the files and write nothing")
    ap.add_argument("--uv", action=argparse.BooleanOptionalAction, default=None,
                    help=".mcp.json and the pre-commit hook run `uv run ...` (default: when DIR has a uv.lock or a "
                         "pyproject.toml)")
    args = ap.parse_args(argv)
    try:
        out = init(args.dir, name=args.name, demo=args.demo, year=args.year, dry_run=args.dry_run, uv=args.uv,
                   household=args.household)
    except InitError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 2
    print(json.dumps(out, sort_keys=True))
    return 0 if out["ok"] else 1
