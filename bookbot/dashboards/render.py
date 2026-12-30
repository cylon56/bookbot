"""Render check of `dashboards.tsx` files against a read-only Fava, with no browser.

  python -m bookbot.dashboards.render --book LEDGER_MAIN[=DASHBOARDS.tsx] [--book ...] [--oldest]

It starts a read-only Fava on a free port with the ledger files, bundles each dashboards file for Node (with small
stand-ins for react and fava-dashboards), runs the function of every panel as fava-dashboards does in the browser, and
fails on an exception, a rejected query, NaN, Invalid Date, undefined, [object Object], the word null in a text, or an
error text of Fava. DASHBOARDS.tsx defaults to the dashboards.tsx next to the ledger file. Exit 0: no fault. Exit 1: faults
(one line each) or a setup error.

Needs: Node 18 or newer (global fetch) and npx (a pinned esbuild runs with `npx --yes`, network access once; or set
BOOKBOT_ESBUILD to the path of a local esbuild program, and nothing is downloaded), and the
`fava` command next to the Python of this process (or on PATH). With Fava 1.31, fava-dashboards 2.0.3 or newer (2.0.2
gives query rows as arrays; the check names that fault). Checked with fava-dashboards 2.0.3 and 2.1.0. The files of
the harness are in `node/` next to this module. It imports nothing of a book repo. Each failure line names the book, the dashboard, the panel and the fault.
"""

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from bookbot import platform
from bookbot.dashboards.build import esbuild_command, find_npx, node_env, node_names

HOST = "127.0.0.1"
NODE_DIR = Path(__file__).resolve().parent / "node"


class FavaUnavailable(RuntimeError):
    """The fava command is not installed here."""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


def render_env(npx):
    """Node environment of the harness. TZ is UTC, so that dates do not depend on the machine."""
    return {**node_env(npx), "TZ": "UTC"}


def find_node(npx):
    """The node command: on PATH, or next to npx (node.exe on Windows)."""
    return shutil.which("node") or str(Path(npx).parent / node_names()[0])


class FavaProcess:
    """A read only Fava on a free port. stop() ends the whole process group (on Windows the process tree), so that no
    child stays.

    Raise FavaUnavailable when fava is not installed, RuntimeError when it does not start.
    """

    def __init__(self, ledgers, log, cwd=None):
        from bookbot.launch import fava_command

        found = fava_command()  # fava (fava.exe on Windows) next to this Python, else on the PATH.
        if not found:
            raise FavaUnavailable("fava is not installed here")
        self.port = free_port()
        self.base = f"http://{HOST}:{self.port}"
        self.log = open(log, "w", encoding="utf-8", newline="\n")  # Closed in stop().
        self.log_path = log
        self.proc = subprocess.Popen(
            [found, "--read-only", "-H", HOST, "-p", str(self.port), *map(str, ledgers)],
            cwd=cwd, stdout=self.log, stderr=subprocess.STDOUT, **platform.group_kwargs(),
        )
        deadline = time.time() + 90
        while time.time() < deadline:
            if self.proc.poll() is not None:
                self.stop()
                raise RuntimeError(f"Fava stopped at start: {Path(log).read_text(encoding='utf-8')[-500:]}")
            try:
                urllib.request.urlopen(self.base + "/", timeout=2).read()
                return
            except OSError:
                time.sleep(0.3)
        self.stop()
        raise RuntimeError("Fava did not start in 90 s")

    def ledgers(self):
        """Map the Fava name of each ledger (the first part of a page address) to the file of the ledger.

        It asks Fava itself (`api/source` with no file gives the main file of the ledger), not fava-dashboards: the
        ledger data of fava-dashboards 2.1 has no account with a file name."""
        page = urllib.request.urlopen(self.base + "/", timeout=30).read().decode()
        found = {}
        for slug in sorted(set(re.findall(r'"/([a-z0-9_-]+)/', page)) - {"static"}):
            try:
                data = json.load(urllib.request.urlopen(f"{self.base}/{slug}/api/source", timeout=60))["data"]
            except (OSError, ValueError, KeyError, TypeError):  # Not a ledger name, for example a path in the page.
                continue
            if isinstance(data, dict) and isinstance(data.get("file_path"), str):
                found[slug] = str(Path(data["file_path"]).resolve())
        return found

    def slugs(self, mains):
        """Map each name in `mains` (name -> main file) to the Fava name of its ledger."""
        return {name: slug for slug, filename in self.ledgers().items() for name, main in mains.items()
                if filename.startswith(str(Path(main).resolve().parent))}

    def stop(self):
        if sys.platform == "win32":
            try:
                platform.stop_windows_tree(self.proc, 10)
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            finally:
                self.log.close()
            return
        try:
            if self.proc.poll() is None:
                os.killpg(self.proc.pid, signal.SIGTERM)
                try:
                    self.proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                    self.proc.wait(timeout=10)
        except ProcessLookupError:
            pass
        finally:
            self.log.close()


def bundle(npx, env, tmp, name, source):
    """Bundle a dashboards file for Node, with the stand-ins of react and fava-dashboards."""
    out = Path(tmp) / f"{name}.mjs"
    subprocess.run(
        [*esbuild_command(npx), str(source), "--bundle", "--format=esm", "--platform=node", "--loader:.tsx=tsx",
         f"--alias:react={NODE_DIR / 'render_react_stub.mjs'}",
         f"--alias:fava-dashboards={NODE_DIR / 'render_fava_stub.mjs'}", "--log-level=error", f"--outfile={out}"],
        check=True, env=env, timeout=180,
    )
    return out


def start_run(node_bin, env, bundle_path, base, slug, mode="default", answers=None):
    """answers: a JSON file with what bookbot answers at /_bookbot/ (route -> data). None: nobody answers there."""
    return subprocess.Popen(
        [node_bin, str(NODE_DIR / "render_run.mjs"), str(bundle_path), f"{base}/{slug}", mode, "6",
         *([str(answers)] if answers else [])],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, encoding="utf-8", errors="replace",
    )


def finish_run(proc):
    out, err = proc.communicate(timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"render harness failed: {err[-2000:]}")
    return json.loads(out)


def flatten(result, book):
    """One row per panel: (book, dashboard name, panel result)."""
    return [(book, dash["name"], panel) for dash in result["dashboards"] for panel in dash["panels"]]


def failures(rows, allowlist=None):
    """The faults of all panels that the allowlist does not cover, as readable lines.

    allowlist: keys (book, dashboard name, text class). The value tells why the text is true.
    """
    allowlist = allowlist or {}
    lines = []
    for book, dash, panel in rows:
        for problem in panel["problems"]:
            if (book, dash, problem["cls"]) in allowlist:
                continue
            title = re.sub(r"[^\x20-\x7e]", "", panel["title"])[:40]
            lines.append(f"{book} / {dash} / panel {panel['index']} ({panel['kind']}, {title}): {problem['cls']} in "
                         f"{problem['where']}: {problem['snippet']!r}")
    return lines


def check_books(books, tmp, passes=("default",), allowlist=None, fava=None, answers=None):
    """Run the render check. books: name -> (ledger main file, dashboards file). Return (fault lines, counts).

    counts: name -> (dashboards, panels) of the first pass. Starts its own Fava unless `fava` is given.
    answers: name -> a JSON file with what bookbot answers at /_bookbot/ (start_run).
    """
    npx = find_npx()
    if npx is None:
        raise FileNotFoundError("npx (node) is not installed")
    env, node_bin, tmp = render_env(npx), find_node(npx), Path(tmp)
    own = fava is None
    mains = {name: main for name, (main, _) in books.items()}
    if own:
        fava = FavaProcess(list(mains.values()), tmp / "fava.log")
    try:
        slugs = fava.slugs(mains)
        missing = sorted(set(books) - set(slugs))
        if missing:
            raise RuntimeError(f"Fava did not load the ledger of: {missing}")
        bundles = {name: bundle(npx, env, tmp, name, path) for name, (_, path) in books.items()}
        rows, counts = [], {}
        for mode in passes:
            procs = {name: start_run(node_bin, env, bundles[name], fava.base, slugs[name], mode,
                                     (answers or {}).get(name)) for name in books}
            for name, proc in procs.items():
                result = finish_run(proc)
                rows += flatten(result, name)
                if mode == passes[0]:
                    counts[name] = (len(result["dashboards"]), sum(len(d["panels"]) for d in result["dashboards"]))
    finally:
        if own:
            fava.stop()
    return failures(rows, allowlist), counts


def parse_book(text):
    """`MAIN` or `MAIN=DASHBOARDS`. The name of the book is the folder of MAIN."""
    main, _, dashboards = text.partition("=")
    main_path = Path(main).resolve()
    return main_path.parent.name, (main_path, Path(dashboards).resolve() if dashboards else main_path.parent / "dashboards.tsx")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bookbot.dashboards.render", allow_abbrev=False,
                                     description=__doc__.split("\n")[0])
    parser.add_argument("--book", action="append", required=True, metavar="MAIN[=DASHBOARDS]",
                        help="a ledger main file and its dashboards file (default: dashboards.tsx next to it); repeat for more books")
    parser.add_argument("--oldest", action="store_true", help="add a pass with the last (oldest) option of each variable")
    args = parser.parse_args(argv)
    books = dict(parse_book(text) for text in args.book)
    if len(books) != len(args.book):
        print("Two books have the same folder name. Put each ledger in its own folder.", file=sys.stderr)
        return 1
    for main_file, dash in books.values():
        for path in (main_file, dash):
            if not path.is_file():
                print(f"Not found: {path}", file=sys.stderr)
                return 1
    passes = ("default", "oldest") if args.oldest else ("default",)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            lines, counts = check_books(books, tmp, passes)
    except (RuntimeError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"Render check could not run: {exc}", file=sys.stderr)
        return 1
    for name, (dashboards, panels) in counts.items():
        print(f"{name}: {dashboards} dashboards, {panels} panels")
    if lines:
        print("\n".join(lines), file=sys.stderr)
        print(f"{len(lines)} fault(s).", file=sys.stderr)
        return 1
    print("No faults.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
