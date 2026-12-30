"""The browser check of the household pages: tests/browser/ in a real Chromium, with axe.

  uv run python scripts/browser_check.py                              all of it
  uv run python scripts/browser_check.py --screenshots-dir DIR        and a picture of each page and dialog in DIR
  uv run python scripts/browser_check.py test_journeys -k split       one file, or some of its tests
  uv run python scripts/browser_check.py --smoke                      a few tests of each kind, in a minute or two

This script is the only way to start those tests: a plain test run does not collect them. Playwright and axe come from
browser-requirements.txt, each file checked by its hash, into an environment of their own in the cache folder of the
user. bookbot itself never gets them. Chromium comes from Playwright, when it is not there yet.

A tool or a browser that is missing is a failure, never a skip. No test is tried a second time. A few processes share
the tests, each with a browser of its own. The books are invented, and no test asks another computer for anything.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests" / "browser"
NEEDS = ROOT / "scripts" / "browser-requirements.txt"
LAUNCH = """
import sys
sys.path.append(sys.argv[1])
import axe_playwright_python
from playwright.sync_api import sync_playwright
with sync_playwright() as play:
    browser = play.chromium.launch()
    print("Chromium", browser.version)
    browser.close()
"""


# --smoke: the first page, a save, a page and a dialog in each size, an attack, and a power cut. It shows that the pages
# work on a system at all. It takes the place of no full run.
SMOKE = ("bookmark_opens or group_keeps_its_new_name or (every_page and light and empty) or "
         "(every_dialog and light and (add-cash or transaction-split)) or wrong_sender or power")


def cache_folder() -> Path:
    """Where the environment of the tools is: one for each version of Python and of the requirements."""
    given = os.environ.get("BOOKBOT_BROWSER_HOME")
    if given:
        base = Path(given)
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "bookbot-browser-check"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "bookbot-browser-check"
    needs = NEEDS.read_text(encoding="utf-8")
    key = hashlib.sha256(f"{sys.version}\n{sys.platform}\n{needs}".encode()).hexdigest()[:16]
    return base.expanduser().resolve() / key


def run(*cmd: str | Path, **more) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], check=False, encoding="utf-8", errors="replace", **more)


def fail(why: str) -> int:
    print(f"browser check: {why}", file=sys.stderr, flush=True)
    return 1


def python_of(home: Path) -> Path:
    return home / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def install(home: Path) -> str:
    """Make the environment of the tools, with each file checked by its hash. Why it did not work, or ""."""
    if (home / "done").is_file():
        return ""
    shutil.rmtree(home, ignore_errors=True)
    uv = os.environ.get("UV") or shutil.which("uv")
    python = python_of(home)
    steps = [[uv, "venv", "--quiet", "--python", sys.executable, home],
             [uv, "pip", "install", "--quiet", "--python", python, "--require-hashes", "-r", NEEDS]] if uv else [
        [sys.executable, "-m", "venv", home],
        [python, "-m", "pip", "install", "--quiet", "--require-hashes", "-r", NEEDS]]
    for step in steps:
        if run(*step).returncode:
            return "Playwright and axe could not be installed"
    (home / "done").write_text("", encoding="utf-8", newline="\n")
    return ""


def site_of(home: Path) -> str:
    code = "import sysconfig; print(sysconfig.get_path('purelib'))"
    return run(python_of(home), "-c", code, stdout=subprocess.PIPE).stdout.strip()


def ready(home: Path, site: str, may_install: bool) -> str:
    """Start Chromium one time, and get it first when it is not there. Why it does not start, or ""."""
    look = [sys.executable, "-c", LAUNCH, site]
    first = run(*look, capture_output=True)
    if first.returncode and may_install:
        # The part with no window is all that the tests need.
        if run(python_of(home), "-m", "playwright", "install", "--only-shell", "chromium").returncode:
            return "Chromium could not be installed"
        first = run(*look, capture_output=True)
    print(first.stdout.strip() or first.stderr.strip()[-3000:], flush=True)
    return "Chromium does not start" if first.returncode else ""


def one_part(part: str, names: list[str], more: list[str], env: dict[str, str]) -> tuple[str, int, float, str]:
    """Run one part of the tests ("1/4": the first of every four) in a process of its own."""
    start = time.monotonic()
    done = run(sys.executable, "-m", "pytest", "-q", "-rs", "--durations=8", "-p", "no:cacheprovider",
               *(TESTS / f"{name}.py" for name in names), *more, cwd=ROOT, env={**env, "BOOKBOT_BROWSER_PART": part},
               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return part, done.returncode, time.monotonic() - start, done.stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", help="the names of the test files (default: all of them)")
    some = ap.add_mutually_exclusive_group()
    some.add_argument("-k", default="", help="only the tests with these words in their name")
    some.add_argument("--smoke", action="store_true", help="only a few tests of each kind: a quick look, no full check")
    ap.add_argument("--screenshots-dir", type=Path, help="save a picture of each page and dialog here, light and dark")
    ap.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1),
                    help="how many processes share the tests (default: 4, or fewer on a small computer)")
    ap.add_argument("--no-install", action="store_true", help="do not get Playwright, axe or Chromium: fail instead")
    args = ap.parse_args(argv)
    words = SMOKE if args.smoke else args.k
    if any(importlib.util.find_spec(name) is None for name in ("bookbot", "fava", "pytest")):
        return fail("run it in the environment of bookbot: uv run python scripts/browser_check.py")
    there = {p.stem for p in TESTS.glob("test_*.py")}
    names = [Path(name).stem for name in args.files] or sorted(there)
    if not set(names) <= there:
        return fail(f"there is no such file. There are: {', '.join(sorted(there))}")

    home = cache_folder()
    if args.no_install and not (home / "done").is_file():
        return fail(f"Playwright and axe are not in {home}")
    why = install(home)
    site = "" if why else site_of(home)
    why = why or ready(home, site, not args.no_install)
    if why:
        return fail(why)
    env = {**os.environ, "BOOKBOT_BROWSER_CHECK": "1", "BOOKBOT_BROWSER_SITE": site, "PYTHONUTF8": "1"}
    env.pop("BOOKBOT_BROWSER_SHOTS", None)
    if args.screenshots_dir:
        args.screenshots_dir.mkdir(parents=True, exist_ok=True)
        env["BOOKBOT_BROWSER_SHOTS"] = str(args.screenshots_dir.resolve())
    start, bad = time.monotonic(), []
    parts = [f"{i}/{args.workers}" for i in range(1, max(1, args.workers) + 1)]
    more, empty = ["-k", words] if words else [], 0
    with ThreadPoolExecutor(len(parts)) as pool:
        for part, code, took, said in pool.map(lambda p: one_part(p, names, more, env), parts):
            print(f"\n---- part {part}: {took:.0f} s ----\n{said}", flush=True)
            empty += code == 5
            if code not in ((0, 5) if words or args.files else (0,)):  # 5: this part has no test with these words.
                bad.append(part)
    if empty == len(parts):
        return fail("no test has these words in its name")
    print(f"browser check: {'failed in part ' + ', '.join(bad) if bad else 'all passed'}, "
          f"{time.monotonic() - start:.0f} s", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # A console of Windows with an old code page.
    sys.exit(main())
