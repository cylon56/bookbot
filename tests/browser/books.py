"""The books of the browser suite, a bank that is made up, and the real household server for them.

Every book is invented: the demo household of `bookbot init --household --demo`, and what is made of it here. No test
of this folder reads other books, and no request leaves this computer.

The server runs as a process of its own, as `bookbot open` starts it, so a test can stop it, kill it and start it
again. `python books.py serve ...` is that process: the real command `bookbot fava`, with two things in the place of
the world outside: SimpleFIN is the bank of this file (FakeBank, on 127.0.0.1), and the keyring is a file.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HOST = "127.0.0.1"
BOOK = "books/personal"
PREFS = f"{BOOK}/dashboard-prefs.yaml"
CLOSED_END = dt.date(2026, 3, 20)  # The last day of the book with a closed year: 2025 is locked in it.
WAITING_LINES = 700
SIMPLEFIN = "beta-bridge.simplefin.org"
CLAIM = f"https://{SIMPLEFIN}/simplefin/claim/DEMO-SETUP-TOKEN"
TOKEN = base64.b64encode(CLAIM.encode()).decode()
ACCESS = f"https://demo-user:demo-word@{SIMPLEFIN}/simplefin"
BANK_ENV, RING_ENV = "BOOKBOT_BROWSER_BANK", "BOOKBOT_BROWSER_KEYRING"
ATTACKER = "attacker.example"  # In the test browser this name leads to this computer.
HOSTILE = '<img src=x onerror=window.hacked=1><script>window.hacked=1</script>'  # A payee, as a bank could send it.


# ---- Git ----


def git_env() -> dict[str, str]:
    """No signing, the line ends as they are, and one name for each commit, whatever this computer has set."""
    values = {"commit.gpgsign": "false", "tag.gpgsign": "false", "core.autocrlf": "false", "user.name": "Demo",
              "user.email": "demo@example.com"}
    env = {"GIT_CONFIG_COUNT": str(len(values))}
    for i, (key, value) in enumerate(values.items()):
        env |= {f"GIT_CONFIG_KEY_{i}": key, f"GIT_CONFIG_VALUE_{i}": value}
    return env


def git(root: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env={**os.environ, **git_env()}, check=False)
    assert not check or done.returncode == 0, done.stderr
    return done.stdout


def head(root: Path) -> str:
    return git(root, "rev-parse", "HEAD").strip()


def commit_all(root: Path, message: str = "a change") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def files(root: Path) -> dict[str, bytes]:
    """The bytes of each file of the books folder. Not of .git (git makes files there when it only looks), and not of
    the state folder."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.relative_to(root).parts[0] not in (".git", ".ingest")}


def everything(root: Path) -> dict[str, bytes]:
    """The bytes of each file, also of .git and of the state folder. Not of the index: a look of git writes it."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.relative_to(root).as_posix() != ".git/index"}


# ---- The six books ----


def _start(root: Path, **more) -> Path:
    from bookbot.starter import init

    done = init(root, household=True, **more)
    assert done["ok"], done
    git(root, "init", "-q")
    commit_all(root, "bookbot init")
    return root


def demo(root: Path) -> Path:
    return _start(root, demo=True)


def empty(root: Path) -> Path:
    """A household on its first day: accounts and categories, and no entry."""
    return _start(root, year=dt.date.today().year)


def add_entries(root: Path, text: str, message: str = "more entries", day: dt.date | None = None) -> None:
    year = (day or dt.date.today()).year
    path = root / BOOK / f"years/{year}.beancount"
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    path.write_text(f"{old}\n{text}", encoding="utf-8", newline="\n")
    commit_all(root, message)


# 40 stores. With no digit in the name: bookbot reads "SHOP 12" and "SHOP 13" as one store.
STORES = [f"{a} {b}" for b in ("BAZAAR", "PANTRY", "WORKSHOP", "GALLERY", "DEPOT")
          for a in ("AMBER", "BIRCH", "COBALT", "DAMSON", "EMBER", "FENNEL", "GINGER", "HAZEL")]


def waiting_text(count: int, day: dt.date, stores: int = 40) -> str:
    """count lines that wait, all on one day, of invented stores."""
    out = []
    for i in range(count):
        amount = Decimal(300 + 37 * i % 9000) / 100
        out.append(f'{day} ! "{STORES[i % stores]}" "Card purchase {i + 1}"\n'
                   f"  Liabilities:CreditCard  {-amount} USD\n  Expenses:Uncategorized  {amount} USD\n")
    return "\n".join(out)


def waiting(root: Path) -> Path:
    demo(root)
    add_entries(root, waiting_text(WAITING_LINES, dt.date.today()), "many lines that wait")
    return root


def closed(root: Path) -> Path:
    """A demo of two years, and the first one is locked."""
    from bookbot.ops import run

    _start(root, demo=True, demo_end=CLOSED_END)
    done = run("periods.lock", {"root": str(root), "period": str(CLOSED_END.year - 1), "dry_run": False})
    assert done["ok"] and done["written"], done
    commit_all(root, "close the year")
    return root


def no_prefs(root: Path) -> Path:
    demo(root)
    (root / PREFS).unlink()
    commit_all(root, "no preferences")
    return root


def bad_prefs(root: Path) -> Path:
    demo(root)
    (root / PREFS).write_text("version: 1\nview: [this is not\n  a list: {\n", encoding="utf-8", newline="\n")
    commit_all(root, "damaged preferences")
    return root


BOOKS: dict[str, Callable[[Path], Path]] = {"demo": demo, "empty": empty, "waiting": waiting, "closed": closed,
                                            "no-prefs": no_prefs, "bad-prefs": bad_prefs}


def checks_pass(root: Path) -> None:
    """`bookbot check.all`, as a person runs it: exit 0."""
    done = subprocess.run([sys.executable, "-P", "-m", "bookbot", "check.all", "--root", str(root)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                          env={**os.environ, **git_env()})
    assert done.returncode == 0, done.stdout + done.stderr


def entries(root: Path) -> list[Any]:
    """The transactions of the book as they are in its files now, the oldest first."""
    from beancount import loader
    from beancount.core import data

    found, errors, _ = loader.load_file(str(root / BOOK / "main.beancount"))
    assert errors == []
    return [e for e in found if isinstance(e, data.Transaction)]


def last_month() -> dt.date:
    """The first day of the month before this one: the demo has all of it, on each day of the year."""
    return (dt.date.today().replace(day=1) - dt.timedelta(days=1)).replace(day=1)


def newest(root: Path, payee: str) -> Any:
    """The newest entry with this name. A line of a bank that nobody changed can have its name in the note."""
    return [e for e in entries(root) if payee in (e.payee, e.narration)][-1]


def waiting_count(root: Path) -> int:
    return sum(1 for e in entries(root) if e.flag == "!" or any("Uncategorized" in p.account for p in e.postings))


# ---- The bank ----


def noon(day: dt.date) -> int:
    return int(dt.datetime.combine(day, dt.time(12)).astimezone().timestamp())


class FakeBank:
    """A SimpleFIN server of an invented bank, on this computer. It gives the access for one token, one time."""

    def __init__(self) -> None:
        today = dt.date.today()
        self.asked: list[str] = []
        self.accounts = {"ACT-1": ("Everyday Checking", "1500.00"), "ACT-2": ("Rewards Card", "-80.25")}
        self.lines = [("ACT-1", "T-1", today - dt.timedelta(days=20), "-12.50", "CORNER SHOP"),
                      ("ACT-1", "T-2", today - dt.timedelta(days=9), "700.00", "PAYROLL"),
                      ("ACT-2", "T-3", today - dt.timedelta(days=5), "-80.25", "GARDEN CENTER")]
        bank = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, body: bytes) -> None:
                bank.asked.append(self.command)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                self.answer(ACCESS.encode())

            def do_GET(self) -> None:
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self.answer(bank.answer(int(query["start-date"][0]), int(query.get("end-date", ["99999999999"])[0])))

            def log_message(self, format: str, *args) -> None:
                pass

        self.server = ThreadingHTTPServer((HOST, 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, start: int, end: int) -> bytes:
        accounts = [{"id": ref, "name": name, "conn_id": "CON-1", "currency": "USD", "balance": balance,
                     "balance-date": noon(dt.date.today()), "transactions": [
                         {"id": line, "posted": noon(day), "amount": amount, "description": text, "payee": text}
                         for owner, line, day, amount, text in self.lines if owner == ref and start <= noon(day) < end]}
                    for ref, (name, balance) in self.accounts.items()]
        return json.dumps({"errlist": [], "accounts": accounts,
                           "connections": [{"conn_id": "CON-1", "name": "First Example Bank"}]}).encode()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def card_file(day: dt.date) -> bytes:
    """A bank file in the form of a known card, with two lines."""
    when = f"{day:%m/%d/%Y}"
    return ("Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
            f"{when},{when},TOY SHOP,Shopping,Sale,-9.99,\n{when},{when},BOOK CORNER,Shopping,Sale,-21.40,\n").encode()


# ---- The server ----


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


class Server:
    """`bookbot fava --household` (or --read-only) for a books folder, in a process of its own."""

    def __init__(self, root: Path, mode: str = "household", bank: FakeBank | None = None) -> None:
        self.root, self.mode, self.port, self.bank = root, mode, free_port(), bank
        self.process: subprocess.Popen | None = None
        self.start()

    @property
    def origin(self) -> str:
        return f"http://{HOST}:{self.port}"

    def start(self) -> None:
        """Start it, and wait until it answers. After stop() or kill(): the same books at the same address."""
        assert self.process is None
        ring = self.root.parent / f"{self.root.name}-keyring.json"
        env = {**os.environ, **git_env(), RING_ENV: str(ring), BANK_ENV: str(self.bank.port if self.bank else 0),
               "PYTHONUNBUFFERED": "1"}
        env.pop("BOOKBOT_SERVER_LOG", None)
        self.log = open(self.root.parent / f"{self.root.name}-server.log", "a", encoding="utf-8",  # noqa: SIM115
                        newline="\n")
        self.process = subprocess.Popen(
            [sys.executable, "-P", str(Path(__file__).resolve()), "serve", "--root", str(self.root), f"--{self.mode}",
             "--strict-port", "--no-browser", "--port", str(self.port)],
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log, env=env)
        end = time.monotonic() + 90
        while time.monotonic() < end:
            assert self.process.poll() is None, f"the server ended: {self.said()}"
            try:
                with urllib.request.urlopen(f"{self.origin}/_bookbot/health", timeout=5) as answer:
                    assert json.load(answer)["mode"] == self.mode
                    return
            except OSError:
                time.sleep(0.05)
        raise AssertionError(f"the server does not answer: {self.said()}")

    def said(self) -> str:
        return Path(self.log.name).read_text(encoding="utf-8", errors="replace")[-2000:]

    def _end(self, stop: Callable[[subprocess.Popen], None]) -> None:
        if self.process is None:
            return
        stop(self.process)
        try:
            self.process.wait(60)
        except subprocess.TimeoutExpired:
            self.process.kill()
            raise
        finally:
            self.log.close()
            self.process = None

    def stop(self) -> None:
        """As the end of the session: the server may finish what it does. Windows knows no such signal."""
        self._end(lambda p: p.send_signal(signal.SIGTERM))

    def kill(self) -> None:
        """As a computer that loses its power."""
        self._end(lambda p: p.kill())


def serve(argv: list[str]) -> int:
    """The process of the server. Its SimpleFIN is the bank of this file, and its keyring is a file."""
    from bookbot.connectors import secrets, simplefin
    from bookbot.launch import fava_main

    real, ring, bank = simplefin.urllib_http, Path(os.environ[RING_ENV]), os.environ[BANK_ENV]

    def http(req):
        path = re.sub(rf"^https://(?:[^/@]*@)?{re.escape(SIMPLEFIN)}/", "/", req.url)
        assert path.startswith("/") and bank != "0", "a request to another host"
        return real(simplefin.HttpRequest(req.method, f"http://{HOST}:{bank}{path}", req.headers, req.body,
                                          req.timeout))

    def store(ref: str, value: str, **_) -> None:
        kept = json.loads(ring.read_text(encoding="utf-8")) if ring.is_file() else {}
        ring.write_text(json.dumps({**kept, ref: value}), encoding="utf-8", newline="\n")

    def resolve(ref: str, **_) -> str:
        kept = json.loads(ring.read_text(encoding="utf-8")) if ring.is_file() else {}
        if ref not in kept:
            raise secrets.SecretError(f"no secret {ref}")
        return kept[ref]

    simplefin.urllib_http, secrets.store, secrets.resolve = http, store, resolve
    return fava_main(argv)


# ---- The pages, as a person uses them ----

# The name in the address, and the name on the tab.
PAGES = {"overview": "Overview", "money-flow": "Money flow", "transactions": "Transactions", "to-sort": "To sort",
         "accounts": "Accounts", "more-charts": "More charts", "data_connections": "Data & Connections",
         "settings": "Settings"}
DESKTOP, PHONE = (1366, 768), (390, 844)
READY = r"""() => {
  const loads = [...document.querySelectorAll(".bb p, .bb-dialog p")].some((e) => e.textContent === "One moment…");
  return !!document.querySelector(".headerline h3 a") && !!document.querySelector(".bb") && !loads;
}"""

# Each thing that is too wide for its place and can be scrolled sideways. A table or a chart has a box of its own
# (.bb-scroll) that may do that.
SIDEWAYS = r"""() => [document.documentElement, ...document.querySelectorAll("body, body *")].filter((e) => {
  if (e.scrollWidth <= e.clientWidth + 1 || !e.clientWidth || e.closest(".bb-scroll")) return false;
  if (["INPUT", "TEXTAREA", "SELECT"].includes(e.tagName)) return false;
  return e === document.documentElement || ["auto", "scroll"].includes(getComputedStyle(e).overflowX);
}).map((e) => `${e.tagName}.${e.className} ${e.scrollWidth} > ${e.clientWidth}`)"""

# What is on the screen: { small: text below 15px, tight: targets below 44px, pale: text with too little contrast }.
# With a dialog open, only the dialog: the page behind it takes no press.
MEASURE = r"""() => {
  const root = document.querySelector("dialog[open]") || document.body;
  const seen = (e) => {
    const box = e.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && e.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  };
  const name = (e) => `${e.tagName}.${e.className} "${(e.getAttribute("aria-label") || e.textContent || "").trim()
    .slice(0, 40)}"`;
  const rgb = (text) => (text.match(/[\d.]+/g) || []).map(Number);
  const light = ([r, g, b]) => [r, g, b].map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92
    : ((v + 0.055) / 1.055) ** 2.4)).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const behind = (e) => {
    for (let at = e; at; at = at.parentElement) {
      const color = rgb(getComputedStyle(at).backgroundColor);
      if (color.length === 3 || color[3] === 1) return color;
    }
    return rgb(getComputedStyle(document.documentElement).colorScheme === "dark" ? "18 18 18" : "255 255 255");
  };
  const out = { small: [], tight: [], pale: [], texts: 0, targets: 0 };
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const e = walk.currentNode.parentElement;
    if (!walk.currentNode.textContent.trim() || !e || !seen(e)) continue;
    if (e.closest("script, style, svg, datalist, option")) continue;
    out.texts += 1;
    const style = getComputedStyle(e);
    const size = parseFloat(style.fontSize);
    if (size < 15) out.small.push(`${name(e)} ${size}px`);
    const [a, b] = [light(rgb(style.color)), light(behind(e))].sort((x, y) => y - x);
    const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
    const ratio = (a + 0.05) / (b + 0.05);
    if (ratio < (large ? 3 : 4.5)) out.pale.push(`${name(e)} ${ratio.toFixed(2)}`);
  }
  const targets = "a[href], button, input, select, textarea, summary, [role=button], [role=option]";
  for (const e of root.querySelectorAll(targets)) {
    const target = ["checkbox", "radio"].includes(e.type) ? e.closest("label") || e : e;
    if (!seen(target)) continue;
    out.targets += 1;
    const box = target.getBoundingClientRect();
    const [wide, high] = [box.width.toFixed(1), box.height.toFixed(1)];
    if (wide < 44 || high < 44) out.tight.push(`${name(e)} ${wide}x${high}`);
  }
  return out;
}"""

# The names of the accounting parts, and what a page of a program that went wrong shows.
WORDS = re.compile(r"Expenses:|Assets:|narration|posting|\bflag|ledger|\bcommit|\bnull\b|undefined|\bNaN\b", re.I)
# What bookbot says on the page. A text that the bank wrote is left out: a store can have any name. The pages mark such
# a text with data-bank-text="1", on an element that holds that text and no other element. While the text is read, the
# marked elements are hidden: so all the rest is read as a person sees it. A mark on a button, on a group or around
# other elements counts for nothing. And no attribute is left out, on no element: only the exact texts of the bank go
# out of it ("All 2 lines of CORNER SHOP").
VISIBLE = r"""() => {
  const bank = [...document.querySelectorAll('[data-bank-text="1"]')]
    .filter((e) => !e.children.length && !e.matches("[role], a, button, input, label, option, select, textarea"));
  const before = bank.map((e) => e.style.visibility);
  bank.forEach((e) => { e.style.visibility = "hidden"; });
  const said = (document.querySelector("dialog[open]") || document.body).innerText;
  bank.forEach((e, i) => { e.style.visibility = before[i]; });
  const names = [...new Set(bank.map((e) => e.textContent.trim()))].filter(Boolean).sort((a, b) => b.length - a.length);
  const without = (text) => names.reduce((left, name) => left.split(name).join(" "), text);
  return said + "\n" + [...document.querySelectorAll("[aria-label], [placeholder], [title], [alt]")]
    .filter((e) => e.checkVisibility())
    .flatMap((e) => ["aria-label", "placeholder", "title", "alt"].map((n) => without(e.getAttribute(n) || "")))
    .join("\n");
}"""

# The buttons at the foot of the dialog: { count, main, hidden }. hidden: each one that is not wholly in the dialog and
# in the window, or that something else covers.
FOOT = r"""() => {
  const box = document.querySelector("dialog[open]");
  const buttons = [...box.querySelectorAll(".bb-actions button, .bb-actions a")].filter((e) => e.checkVisibility());
  const [outer, head] = [box, box.querySelector(".bb-dialog-head")].map((e) => e.getBoundingClientRect());
  const hidden = buttons.filter((e) => {
    const b = e.getBoundingClientRect();
    const inside = b.top >= Math.max(head.bottom, 0) && b.bottom <= Math.min(outer.bottom, window.innerHeight)
      && b.left >= Math.max(outer.left, 0) && b.right <= Math.min(outer.right, window.innerWidth);
    const seen = [[b.left + 6, b.top + 6], [b.right - 6, b.bottom - 6]]
      .map(([x, y]) => document.elementFromPoint(x, y));
    return !inside || !seen.every((s) => s && e.contains(s));
  }).map((e) => e.textContent);
  const main = buttons.filter((e) => e.matches(".bb-main")).map((e) => e.textContent);
  return { count: buttons.length, main, hidden };
}"""

# Each row of a table, and each name of a chart, that does not fit into its place. A chart draws no name itself.
CUT = r"""() => {
  const root = document.querySelector("dialog[open]") || document.body;
  const out = { rows: 0, names: 0, cut: [] };
  const fits = (e) => {
    const b = e.getBoundingClientRect();
    return b.left >= 0 && b.right <= window.innerWidth + 0.5;
  };
  for (const e of root.querySelectorAll(".bb-scroll")) {
    if (e.checkVisibility() && e.scrollWidth > e.clientWidth + 1) out.cut.push(`wide: ${e.textContent.slice(0, 60)}`);
  }
  for (const cell of root.querySelectorAll(".bb-table tbody tr > *")) {
    if (!cell.checkVisibility()) continue;
    out.rows += 1;
    if (!fits(cell) || cell.scrollWidth > cell.clientWidth + 1) out.cut.push(`cell: ${cell.textContent.slice(0, 60)}`);
  }
  for (const legend of root.querySelectorAll(".bb-legend")) {
    const drawn = legend.parentElement.querySelector("canvas");
    const [low, high] = [legend.getBoundingClientRect().bottom, drawn ? drawn.getBoundingClientRect().top : -1];
    if (low > high) out.cut.push("over a chart");
    for (const name of legend.children) {
      out.names += 1;
      if (!fits(name) || name.scrollWidth > name.clientWidth + 1) out.cut.push(`name: ${name.textContent}`);
    }
  }
  return out;
}"""
EXPERT = r"""() => [...document.querySelectorAll("a[href]")].filter((e) => e.checkVisibility()).map((e) => e.href)
  .filter((h) => /\/(journal|account|query|editor)(\/|$|\?|#)/.test(h))"""

# How the thing with the focus looks: a line around it that a person sees.
FOCUS = r"""() => {
  const e = document.activeElement;
  if (!e || e === document.body) return { name: "nothing", seen: false };
  const style = getComputedStyle(e);
  const box = e.getBoundingClientRect();
  return { name: `${e.tagName} ${(e.getAttribute("aria-label") || e.textContent || "").trim().slice(0, 40)}`,
           html: e.outerHTML.slice(0, 200), outline: style.outline, top: box.top, bottom: box.bottom,
           seen: style.outlineStyle !== "none" && parseFloat(style.outlineWidth) >= 2
             && box.bottom > 0 && box.top < window.innerHeight };
}"""


def fit(page, size: tuple[int, int], zoom: int = 100) -> None:
    """The size of the window and the zoom of the browser. At 200% a page has half of the width to lay itself out,
    and two dots for each pixel: that is what the zoom of a browser does."""
    width, height = size[0] * 100 // zoom, size[1] * 100 // zoom
    page.set_viewport_size({"width": width, "height": height})
    if not hasattr(page, "zoomer"):
        page.zoomer = page.context.new_cdp_session(page)
    page.zoomer.send("Emulation.setDeviceMetricsOverride", {"width": width, "height": height,
                                                          "deviceScaleFactor": zoom / 100, "mobile": False})


def settled(page) -> None:
    """Wait until each panel has its data, and each chart the width of its place."""
    page.wait_for_function(READY)
    page.wait_for_load_state("networkidle")
    page.evaluate("() => document.fonts.ready.then(() => null)")


def go(page, server: Server, name: str, **values: str) -> None:
    """Open a page by its address, as a bookmark does."""
    query = urllib.parse.urlencode({"dashboard": name, **values})
    page.goto(f"{server.origin}/books/extension/FavaDashboards/?{query}")
    settled(page)


def tab(page, name: str) -> None:
    """Open a page by its tab."""
    page.locator(".headerline a", has_text=re.compile(f"^{re.escape(name)}$")).click()
    settled(page)


def dialog(page):
    return page.locator("dialog[open]")


def panel(page, title: str):
    """The box of a panel, by its title."""
    return page.locator(".MuiCard-root").filter(has=page.locator("h3.title", has_text=re.compile(
        f"^{re.escape(title)}$")))


def press(where, name: str, exact: bool = True) -> None:
    where.get_by_role("button", name=name, exact=exact).click()


def pick(where, name: str, search: str = "") -> None:
    """Choose a category in the open list of a picker."""
    if search:
        where.get_by_role("combobox", name="Search the categories").fill(search)
    where.get_by_role("option", name=name, exact=True).click()


def message(page, text: str) -> None:
    """Wait for the message after a save."""
    page.locator(".bb-toast").filter(has_text=text).wait_for()


def with_more(root: Path) -> Path:
    """The demo, and one savings account that has a line and no starting balance. That change came from the command
    line, so the pages ask before they take it back."""
    from bookbot.ops import run

    demo(root)
    fixed = {"root": str(root), "dry_run": False, "commit": True}
    assert run("accounts.add", {"account": "Assets:Bank:Vacation", **fixed})["written"]
    day = dt.date.today() - dt.timedelta(days=3)
    assert run("tx.add", {"date": str(day), "payee": "Transfer to the vacation account", "postings": [
        {"account": "Assets:Bank:Vacation", "amount": "50.00"},
        {"account": "Assets:Bank:Checking", "amount": "-50.00"}], **fixed})["written"]
    return root


# ---- The dialogs. Each function opens one, from a page that is just loaded, on the book with_more ----


def open_row(page, server: Server, name: str) -> None:
    """The dialog of the newest transaction with this name."""
    go(page, server, "transactions", q=name)
    page.locator("tr.bb-press").first.click()
    dialog(page).get_by_text("What the bank wrote").wait_for()


def _details(page, server):
    open_row(page, server, "Juniper Lane")
    press(dialog(page), "Category Housing")


def _split(page, server):
    open_row(page, server, "Larkspur Market")
    box = dialog(page)
    press(box, "Split bill")
    box.get_by_label("Amount of part 1").fill("40")
    press(box, "Part 2 Choose a category")
    pick(box, "Dining")


def _look_over(page, server):
    open_row(page, server, "BLUEFINCH")
    box = dialog(page)
    press(box, "Category Choose a category")
    pick(box, "Home supplies")
    press(box, "Look it over")
    box.get_by_text("This will change").wait_for()


def _new_category(page, server):
    open_row(page, server, "ODDFELLOW")
    box = dialog(page)
    press(box, "Category Choose a category")
    press(box, "+ New category")
    box.get_by_label("Name of the new category").fill("Pet food")


def _withdrawal(page, server):
    open_row(page, server, "ATM WITHDRAWAL")
    press(dialog(page), "In my wallet")


def _not_saved(page, server):
    open_row(page, server, "MOBILE DEPOSIT")
    dialog(page).get_by_label("Name", exact=True).fill("Refund from a friend")
    page.keyboard.press("Escape")
    dialog(page).get_by_text("Your change is not saved yet.").wait_for()


def _list(page, server):
    go(page, server, "overview")
    panel(page, "At a glance").get_by_role("button", name="Waits for you").click()
    dialog(page).get_by_text("5 transactions").wait_for()


def _cash(page, server):
    go(page, server, "overview")
    press(page, "+ Add cash")
    box = dialog(page)
    box.get_by_label("How much").fill("20")
    box.get_by_label("Where").fill("Farmers market")


def _cash_look(page, server):
    _cash(page, server)
    box = dialog(page)
    press(box, "What for Choose a category")
    pick(box, "Groceries")
    press(box, "Look it over")
    box.get_by_text("This will change").wait_for()


def _wallet(page, server):
    go(page, server, "accounts")
    press(page, "Fix")
    dialog(page).get_by_label("How much do you have now?").fill("45.50")


def _start_balance(page, server):
    go(page, server, "accounts")
    page.get_by_role("button", name="Add the starting balance of Vacation").first.click()
    dialog(page).get_by_label("How much is in it now?").fill("250")


def _batch(page, server):
    go(page, server, "to-sort")
    group = page.get_by_role("region", name="CEDAR AND KITE STUDIO")
    press(group, "Category Choose a category")
    pick(group, "Personal")
    page.get_by_role("button", name=re.compile("ready — Look them over")).click()
    dialog(page).get_by_text("This will change").wait_for()


def _undo(page, server):
    go(page, server, "overview")
    panel(page, "Your books").get_by_role("button", name="Undo").click()
    dialog(page).get_by_text("This is what changes").wait_for()


def _token(page, server):
    go(page, server, "data_connections")
    press(page, "Connect a bank (SimpleFIN)")
    dialog(page).get_by_label("Setup token").wait_for()


def _bank_accounts(page, server):
    _token(page, server)
    box = dialog(page)
    box.get_by_label("Setup token").fill(TOKEN)
    press(box, "Connect")
    box.get_by_text("Your bank shows 2 accounts.").wait_for()


def _bank_look(page, server):
    _bank_accounts(page, server)
    press(dialog(page), "Look it over")
    dialog(page).get_by_text("This is what bookbot saves").wait_for()


def _file(page, server):
    go(page, server, "data_connections")
    press(page, "Add a bank file")
    dialog(page).get_by_text("Drop the file here").wait_for()


def _file_of(page, server):
    _file(page, server)
    box = dialog(page)
    box.locator("input[type=file]").set_input_files(
        {"name": "download.csv", "mimeType": "text/csv", "buffer": card_file(dt.date.today() - dt.timedelta(days=2))})
    box.get_by_text("This file has 2 lines").wait_for()
    box.get_by_label("The name of the bank or card").fill("Travel card")


def _file_look(page, server):
    _file_of(page, server)
    box = dialog(page)
    press(box, "Look it over")
    box.get_by_text("This is what bookbot saves").wait_for()


DIALOGS: dict[str, Callable[[Any, Server], None]] = {
    "transaction": _details, "transaction-split": _split, "transaction-preview": _look_over,
    "new-category": _new_category, "cash-from-the-bank": _withdrawal, "not-saved-yet": _not_saved,
    "list-of-transactions": _list, "add-cash": _cash, "add-cash-preview": _cash_look, "fix-wallet": _wallet,
    "starting-balance": _start_balance, "sort-preview": _batch, "undo-preview": _undo, "connect-bank": _token,
    "connect-accounts": _bank_accounts, "connect-preview": _bank_look, "add-file": _file, "add-file-bank": _file_of,
    "add-file-preview": _file_look}


def picture(page, name: str) -> None:
    """Save what the page shows, when the script wants pictures: the whole page, or the window with its dialog."""
    folder = os.environ.get("BOOKBOT_BROWSER_SHOTS")
    if not folder:
        return
    size = page.viewport_size
    page.mouse.move(0, 0)  # What was pressed last does not look pressed.
    if not dialog(page).count():  # Fava scrolls a part of the page, so the window gets the height of all of it.
        tall = page.evaluate("() => Math.max(...['article', 'main', 'body'].map((s) => { const e = "
                             "document.querySelector(s); return e ? e.scrollHeight + e.getBoundingClientRect().top "
                             ": 0; }))")
        page.set_viewport_size({"width": size["width"], "height": max(size["height"], min(int(tall) + 24, 16000))})
        if page.locator(".headerline").count():  # Not the help page.
            settled(page)
        page.wait_for_timeout(300)  # A chart draws itself again after its place got another size.
    page.screenshot(path=str(Path(folder) / f"{name}.png"))
    page.set_viewport_size(size)


# ---- What each page and each dialog must be ----

SIZES = [(size, zoom) for size in (DESKTOP, PHONE) for zoom in (100, 200)]


def plain(page) -> None:
    """No accounting word and no broken value in what the page says, and no link to a page of Fava for experts."""
    said = page.evaluate(VISIBLE)
    assert [said[max(0, m.start() - 40):m.end() + 40] for m in WORDS.finditer(said)] == []
    assert page.evaluate(EXPERT) == []


def fits(page) -> None:
    """Nothing scrolls sideways but a table or a chart in its own box. A chart takes a moment to get its new width."""
    for _ in range(200):
        wide = page.evaluate(SIDEWAYS)
        if not wide:
            return
        page.wait_for_timeout(50)
    assert wide == []


# A window that got another size keeps how far its dialog is scrolled. Here: as a person sees it who opened the dialog
# in this size, with the thing that has the focus in view, or with an open list or the parts of a split at the top (as
# the page does it). No line is cut at the top edge.
AFRESH = r"""() => {
  const box = document.querySelector("dialog[open] .bb-dialog-scroll");
  box.scrollTo(0, 0);
  const parts = box.querySelector(".bb-picker:has([aria-expanded=true])")
    || box.querySelector("fieldset:has(.bb-part)");
  if (parts) parts.scrollIntoView({ block: "start" });
  else if (box.contains(document.activeElement)) document.activeElement.scrollIntoView({ block: "nearest" });
  if (!box.scrollTop) return;
  const edge = box.getBoundingClientRect().top;
  const tops = [...box.querySelectorAll("p, dt, .bb-label, legend, button, h3")].filter((e) => e.checkVisibility())
    .map((e) => e.getBoundingClientRect().top - edge).filter((y) => y <= 13);
  if (tops.length && Math.max(...tops) < 0) box.scrollBy(0, Math.max(...tops) - 8);
}"""


def reachable(page) -> dict[str, Any]:
    """The buttons at the foot of the dialog that is open: each one is wholly in view, wherever the form is scrolled."""
    for place in ("0", "1e6"):  # As it is after the last step of the test, then at the top, and at the end.
        got = page.evaluate(FOOT)
        assert got["hidden"] == [], got
        page.evaluate(f"() => document.querySelector('.bb-dialog-scroll').scrollTo(0, {place})")
        page.wait_for_timeout(50)
    got = page.evaluate(FOOT)
    assert got["hidden"] == [], got
    return got


def uncut(page) -> dict[str, Any]:
    """On a phone, each row of a table shows all of its cells, so also the amount, and each name of a chart is whole and
    above the drawing."""
    for _ in range(100):  # A chart takes a moment to get its place.
        got = page.evaluate(CUT)
        if not got["cut"]:
            break
        page.wait_for_timeout(50)
    assert got["cut"] == []
    return got


def measured(page) -> None:
    """Text of 15px, targets of 44px, and the contrast of each text, computed from what the browser drew."""
    got = page.evaluate(MEASURE)
    assert got["texts"] >= 3 and got["targets"] >= 1, got  # It looked at something.
    assert (got["small"], got["tight"], got["pale"]) == ([], [], [])


def accessible(page) -> None:
    """axe looks at the page as a screen reader does: no serious and no critical problem."""
    from axe_playwright_python.sync_playwright import Axe

    found = Axe().run(page).response
    assert len(found["passes"]) > 5
    assert [f"{v['impact']} {v['id']}: {n['html'][:200]}" for v in found["violations"]
            if v["impact"] in ("serious", "critical") for n in v["nodes"]] == []


def good_in_every_size(page, picture_name: str = "") -> None:
    """All of the above, on a screen and on a phone, at 100% and at 200%. axe looks at each size at 100%."""
    for size, zoom in SIZES:
        fit(page, size, zoom)
        fits(page)
        if dialog(page).count():
            page.evaluate(AFRESH)
        plain(page)
        if zoom == 100:
            accessible(page)
        measured(page)
        if zoom == 100 and picture_name:
            picture(page, picture_name.format("desktop" if size == DESKTOP else "phone"))
        if zoom == 100 and size == PHONE:
            uncut(page)
        if zoom == 100 and dialog(page).count():
            reachable(page)


def copy_of(source: Path, target: Path) -> Path:
    shutil.copytree(source, target, symlinks=True)
    return target


if __name__ == "__main__":
    sys.exit(serve(sys.argv[2:]))
