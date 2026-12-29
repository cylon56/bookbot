"""The recovery page of the household server, `/_bookbot/help`: plain HTML that this module writes itself.

It uses no dashboards.tsx, no React and no page of Fava, so it opens when one of them is broken, when the preferences
cannot be read, and when the book does not load or is empty. Each part reads the books on its own (`gather`): when one
fails, that part says so and the others still show.

The page has the health of the books in plain words, the last change with a button to undo it, the version, and a
button for the standard pages. In read-only mode it has the text and no button, and no script.

The page allows itself only: a Content-Security-Policy with one nonce for its style and its script. Each text of the
books is escaped in the HTML, and the script puts the texts of an answer in as text, never as HTML.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import metadata

from bookbot import __version__, update
from bookbot.dashboards import custom, prefs
from bookbot.edit import core
from bookbot.fava.household_actions import Household

PACKAGE = "bookbot-ledger"


def policy(nonce: str) -> str:
    """The Content-Security-Policy of the page."""
    return (f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


@dataclass
class Facts:
    read_only: bool
    health: list[str] = field(default_factory=list)
    last: str = ""
    can_undo: bool = False
    pages: str = ""  # What the start did with the starter pages, when the person should know.
    settings: str = ""  # The warning of the preferences.
    version: str = ""
    sort: str = ""  # The address of the page To sort, while lines wait there.


def installed_version() -> str:
    try:
        return metadata.version(PACKAGE)
    except metadata.PackageNotFoundError:
        return ""


def version_words(running: str = __version__, installed: str | None = None) -> str:
    """The notice of a new version: an update that is installed starts to work when the server starts again."""
    from packaging.version import InvalidVersion, Version

    installed = installed_version() if installed is None else installed
    try:
        newer = bool(installed) and Version(installed) > Version(running)
    except InvalidVersion:
        newer = False
    if newer:
        return (f"Version {installed} is ready. You still use version {running}: close your books (Ctrl+C in their "
                "window) and open them again.")
    return f"You use version {running} of bookbot."


PAGES_WORDS = {
    "done": "The standard pages are now the ones of this version. Undo brings the older ones back.",
    "edited": "You have your own version of the pages, so bookbot does not change them.",
    "waiting": "The pages are from an older version of bookbot. ",
    "refused": "The standard pages could not take the place of the ones that you have. ",
}


def day_words(day: str) -> str:
    """ "2026-12-29" as "Dec 29, 2026"."""
    year, month, number = day.split("-")
    return f"{custom.MONTH_NAMES[int(month) - 1]} {int(number)}, {year}"


def gather(house: Household, read_only: bool, slug: Callable[[], str] | None = None) -> Facts:
    """What the page says. Each part on its own: one that fails does not take the page away. slug: the address of the
    book in Fava."""
    facts = Facts(read_only, version=version_words())

    def part(read: Callable[[], None], failed: Callable[[], None]) -> None:
        try:
            read()
        except Exception:  # noqa: BLE001  The page must open whatever is wrong with the books.
            failed()

    def health() -> None:
        facts.health = house.health()

    def no_health() -> None:
        facts.health = ["bookbot could not read the books. Ask the person who helps you with the computer to run: "
                        "bookbot doctor"]

    def last() -> None:
        got = house.history(1)
        facts.can_undo = got["can_undo"]
        rows = got["changes"]
        facts.last = (f"The last change: {rows[0]['what']} ({day_words(rows[0]['date'])})." if rows else
                      "There is no change to undo yet.")

    def no_last() -> None:
        facts.last = "bookbot could not read the last changes."

    def settings() -> None:
        facts.settings = prefs.of_ledger(house.ledger()).warning

    def sort() -> None:
        if slug is not None and any(core.waiting(e) for e in house.ledger().transactions()):
            facts.sort = f"/{slug()}/extension/FavaDashboards/?dashboard=to-sort"

    part(health, no_health)
    part(sort, lambda: None)
    part(last, no_last)
    def news() -> None:
        found = update.info(house.state)
        if found["ready"]:  # What bookbot heard of when somebody asked last. This page asks nobody.
            facts.version += (f" Version {found['latest']} is ready. To get it, close your books and run in a "
                              "terminal: bookbot update --no-dry-run")

    part(settings, lambda: None)
    part(news, lambda: None)
    state = house.upgrade
    facts.pages = (PAGES_WORDS.get(state.state, "") + state.why).strip()
    return facts


STYLE = """
:root { color-scheme: light dark; --ink: #1d1e22; --soft: #55565c; --line: #c9cad0; --back: #ffffff; --act: #1f5f99; }
@media (prefers-color-scheme: dark) {
  :root { --ink: #ececef; --soft: #b4b5bb; --line: #4b4c54; --back: #1b1c20; --act: #8cc4f2; } }
body { margin: 0; background: var(--back); color: var(--ink); font: 17px/1.55 system-ui, sans-serif; }
main { max-width: 42rem; margin: 0 auto; padding: 1.5rem 1rem 3rem; }
h1 { font-size: 1.6rem; } h2 { font-size: 1.15rem; margin: 0 0 .4rem; }
section { border: 1px solid var(--line); border-radius: 10px; padding: 1rem 1.1rem; margin: 1rem 0; }
p, ul { margin: .4rem 0; } .soft { color: var(--soft); } a { color: var(--act); }
a { display: inline-flex; align-items: center; min-height: 44px; }
button { font: inherit; padding: .55rem 1rem; min-height: 44px; border-radius: 8px; border: 2px solid var(--act);
  background: transparent; color: var(--act); cursor: pointer; margin: .4rem .5rem 0 0; }
button:focus-visible, a:focus-visible { outline: 3px solid var(--act); outline-offset: 2px; }
button[disabled] { opacity: .55; cursor: default; }
"""

# The answers come in as text (textContent), so no text of the books is ever HTML here.
SCRIPT = """
(() => {
  const base = "/_bookbot/";
  let csrf = "";
  const ask = async (route, body) => {
    if (!csrf) csrf = (await (await fetch(base + "session", { cache: "no-store" })).json()).csrf || "";
    const answer = await fetch(base + route, { method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Bookbot-CSRF": csrf }, body: JSON.stringify(body) });
    const data = await answer.json();
    if (data.code === "session-ended") csrf = "";
    return data;
  };
  const show = (box, lines) => {
    box.replaceChildren(...lines.map((line) => {
      const p = document.createElement("p");
      p.textContent = line;
      return p;
    }));
  };
  const button = (text, act) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    b.addEventListener("click", act);
    return b;
  };
  for (const start of document.querySelectorAll("button[data-action]")) {
    const box = document.getElementById(start.dataset.box);
    const offer = (seen) => {
      show(box, [...seen.sentences, ...(seen.warnings || []).map((w) => "Note: " + w)]);
      const yes = button("Yes, do this", async () => {
        yes.disabled = no.disabled = true;
        const done = await ask("commit", { preview_id: seen.preview_id }).catch(() => null);
        if (done && done.preview) {
          offer(done.preview);
          box.prepend(Object.assign(document.createElement("p"), { textContent: done.error }));
          return;
        }
        start.disabled = !!(done && done.ok);
        show(box, [done ? (done.ok ? "Done. Load your books again to see it." : done.error)
          : "bookbot does not answer. Are your books still open?"]);
      });
      const no = button("No, leave it", () => { show(box, ["Nothing was changed."]); start.focus(); });
      box.append(yes, no);
      yes.focus();
    };
    start.addEventListener("click", async () => {
      show(box, ["One moment..."]);
      const seen = await ask("preview", { action: start.dataset.action, input: {} }).catch(() => null);
      if (seen && seen.ok) offer(seen);
      else show(box, [seen ? seen.error : "bookbot does not answer. Are your books still open?"]);
    });
  }
})();
"""


def _paragraphs(lines: list[str]) -> str:
    return "".join(f"<p>{html.escape(line)}</p>" for line in lines if line)


def page(facts: Facts, nonce: str) -> str:
    """The HTML of the page."""
    act = not facts.read_only

    def action(name: str, box: str, text: str) -> str:
        return (f'<button type="button" data-action="{name}" data-box="{box}">{html.escape(text)}</button>'
                f'<div id="{box}" role="status" aria-live="polite"></div>')

    health = _paragraphs(facts.health) + (
        f'<p><a href="{html.escape(facts.sort)}">Sort them on the page To sort</a></p>' if facts.sort else "")
    undo = _paragraphs([facts.last])
    if act and facts.can_undo:
        undo += action("changes.undo", "undo-box", "Undo the last change")
    elif act:
        undo += '<p class="soft">It cannot be undone here.</p>'
    pages = _paragraphs([facts.pages, facts.settings]) + (
        "<p>If your pages stay empty or look broken, the standard pages bring them back. Your books do not change.</p>")
    if act:
        pages += action("pages.reset", "pages-box", "Use the standard pages")
    note = ('<p class="soft">These books are open for reading only. To undo a change or to get the standard pages '
            "back, open them the usual way.</p>" if facts.read_only else "")
    script = f'<script nonce="{nonce}">{SCRIPT}</script>' if act else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Help with your books</title>'
        f'<style nonce="{nonce}">{STYLE}</style></head><body><main><h1>Help with your books</h1>{note}'
        f'<section aria-labelledby="h-health"><h2 id="h-health">How your books are</h2>{health}'
        f'</section><section aria-labelledby="h-undo"><h2 id="h-undo">The last change</h2>{undo}</section>'
        f'<section aria-labelledby="h-pages"><h2 id="h-pages">The pages</h2>{pages}</section>'
        f'<section aria-labelledby="h-version"><h2 id="h-version">The version</h2>{_paragraphs([facts.version])}'
        f'</section><p><a href="/">Back to your books</a></p></main>{script}</body></html>')


def fallback() -> str:
    """The page when even its own code fails: fixed text."""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Help with your books</title></head>'
            "<body><main><h1>Help with your books</h1><p>bookbot could not look at the books. Close them and open them "
            "again. If that does not help, ask the person who helps you with the computer to run: bookbot doctor</p>"
            "</main></body></html>")
