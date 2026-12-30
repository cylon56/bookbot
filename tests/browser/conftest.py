"""The setup of the browser suite. scripts/browser_check.py is the only way to start it.

A plain `pytest` does not collect this folder, so it needs no browser and shows no skip. The script gives Playwright and
axe in an environment of their own (BOOKBOT_BROWSER_SITE), and there a browser that is missing is a failure.
"""

import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ON = os.environ.get("BOOKBOT_BROWSER_CHECK") == "1"

if ON:
    sys.path.insert(0, str(HERE))
    # After the packages of bookbot: Playwright and axe never take the place of one of them.
    sys.path.append(os.environ["BOOKBOT_BROWSER_SITE"])
    pytest.register_assert_rewrite("books")  # So a failure there says what it saw.


def pytest_ignore_collect(collection_path, config):
    if not ON and collection_path.is_relative_to(HERE):
        return True
    return None


def pytest_pycollect_makemodule(module_path, parent):
    """Only a file that somebody names on the command line comes here with the check off: say how to run it."""
    if not ON and module_path.is_relative_to(HERE):
        raise pytest.UsageError("run these tests with: uv run python scripts/browser_check.py")


def pytest_collection_modifyitems(config, items):
    """The part of the tests that this process runs: "2/4" is the second of every four (scripts/browser_check.py)."""
    if ON and items:
        part, of = map(int, os.environ.get("BOOKBOT_BROWSER_PART", "1/1").split("/"))
        config.hook.pytest_deselected(items=[t for i, t in enumerate(items) if i % of != part - 1])
        items[:] = items[part - 1::of]


@pytest.fixture(autouse=True)
def quiet_git(monkeypatch):
    """Tests make git commits in temporary repos: with one name, and with no signature."""
    import books

    for key, value in books.git_env().items():
        monkeypatch.setenv(key, value)


@pytest.fixture(scope="session")
def browser():
    import books
    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        # No name of another computer has an address in this browser: a request to one cannot leave. The one name of an
        # attacker is this computer, as after a DNS rebinding.
        opened = play.chromium.launch(args=[
            f"--host-resolver-rules=MAP {books.ATTACKER} 127.0.0.1, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        yield opened
        opened.close()


@pytest.fixture(scope="session")
def library(tmp_path_factory):
    """library(name): a folder with one of the six books, made one time. Copy it before a change (`book`)."""
    import books

    made = {}

    def get(name):
        if name not in made:
            with pytest.MonkeyPatch.context() as patch:
                for key, value in books.git_env().items():
                    patch.setenv(key, value)
                made[name] = books.BOOKS[name](tmp_path_factory.mktemp("library") / name)
        return made[name]

    return get


@pytest.fixture
def book(library, tmp_path):
    """book(name): a copy of one of the six books, for this test alone."""
    import books

    return lambda name="demo", folder="home": books.copy_of(library(name), tmp_path / folder)


@pytest.fixture
def serve():
    """serve(root): the server for these books. It ends with the test."""
    import books

    running = []

    def start(root, mode="household", bank=None):
        running.append(books.Server(root, mode, bank))
        return running[-1]

    yield start
    for server in running:
        server.stop()


@pytest.fixture(scope="module")
def served_more(tmp_path_factory):
    """One server of the demo with one more account, and with a bank, for all the dialogs of a file. No test that uses
    it saves a thing."""
    import books

    bank = books.FakeBank()
    with pytest.MonkeyPatch.context() as patch:
        for key, value in books.git_env().items():
            patch.setenv(key, value)
        root = books.with_more(tmp_path_factory.mktemp("more") / "home")
        server = books.Server(root, "household", bank)
        before = books.head(root)
        yield server
        after = books.head(root)
    server.stop()
    bank.close()
    assert before == after


@pytest.fixture
def bank():
    import books

    made = books.FakeBank()
    yield made
    made.close()


class Watch:
    """What a page did that nobody sees: errors in the console, and each request. `allowed`: the texts of the errors
    that a test makes on purpose (a refused save is an error of the network for the console)."""

    def __init__(self):
        self.errors, self.requests, self.allowed, self.places = [], [], [], []
        self.hosts = ["http://127.0.0.1:", "data:", "blob:"]

    def look(self, page):
        page.on("console", lambda m: self.errors.append(f"{m.text} {m.location.get('url', '')}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(f"page error: {e}"))
        page.on("request", lambda r: self.requests.append(r.url))
        page.on("framenavigated", lambda f: self.places.append(f.url))

    def allow(self, *texts):
        self.allowed += texts

    def check(self):
        foreign = [url for url in self.requests if not url.startswith(tuple(self.hosts))]
        assert foreign == [], "a request to another host"
        assert [e for e in self.errors if not any(text in e for text in self.allowed)] == []


@pytest.fixture
def watch():
    """Every page of a test is watched: no error in the console, and no request to another host."""
    seen = Watch()
    yield seen
    seen.check()


@pytest.fixture
def new_page(browser, watch):
    """new_page(): a tab in a browser of its own (no cookie of another one). `context` for a second tab beside it."""
    import books

    contexts = []

    def make(scheme="light", size=books.DESKTOP, context=None):
        if context is None:
            context = browser.new_context(color_scheme=scheme, viewport={"width": size[0], "height": size[1]},
                                          reduced_motion="reduce")
            context.set_default_timeout(60_000)  # A computer of CI can be slow. Only a failure waits this long.
            contexts.append(context)
        page = context.new_page()
        watch.look(page)
        return page

    yield make
    for context in contexts:
        context.close()
