"""Every page of the six books, in each size, each zoom and both color modes: what a person sees, what stays away, and
that nothing scrolls sideways. And a picture of each page and each dialog of the demo books."""

import datetime as dt
import re

import books
import pytest


def test_the_books_are_what_they_say(library):
    """The matrix is worth nothing when two of its books are one."""
    from bookbot.dashboards import prefs
    from bookbot.ops import run

    count = {name: run("review.list", {"root": str(library(name)), "limit": 1})["total"] for name in books.BOOKS}
    assert count == {"demo": 5, "empty": 0, "waiting": 705, "closed": 5, "no-prefs": 5, "bad-prefs": 5}
    [lock] = run("periods.list", {"root": str(library("closed"))})["locks"]
    assert lock["period"] == "2025"
    assert not (library("no-prefs") / books.PREFS).exists() and prefs.load(
        library("bad-prefs") / books.PREFS, library("bad-prefs")).warning


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("name", books.BOOKS)
def test_every_page(book, serve, new_page, name, scheme):
    """In each size and zoom: the words, the width, the sizes of texts and targets, the contrast, and axe."""
    server = serve(book(name))
    page = new_page(scheme)
    for address, title in books.PAGES.items():
        books.fit(page, books.DESKTOP)
        books.go(page, server, address)
        assert page.evaluate("() => matchMedia('(prefers-color-scheme: dark)').matches") == (scheme == "dark")
        assert page.locator(".headerline a.active").inner_text() == title
        assert page.get_by_role("alert").filter(has_text=re.compile("wrong here")).count() == 0
        books.good_in_every_size(page)
        if name == "bad-prefs" and address == "overview":
            assert "dashboard-prefs.yaml" in page.locator("p.bb-warn").inner_text()
        if name == "closed" and address == "accounts":
            old = page.locator("tr", has_text="(old)")
            assert old.count() == 1 and "$160.00" in old.inner_text()
    page.goto(f"{server.origin}/_bookbot/help")
    books.good_in_every_size(page)


@pytest.mark.parametrize("name", ["demo", "empty", "bad-prefs"])
def test_the_read_only_pages_and_the_help(book, serve, new_page, name):
    server = serve(book(name), "read-only")
    page = new_page()
    for address in books.PAGES:
        books.go(page, server, address)
        for size, zoom in books.SIZES:
            books.fit(page, size, zoom)
            books.fits(page)
            books.plain(page)
        assert page.get_by_role("button", name="+ Add cash").count() == 0
    page.goto(f"{server.origin}/_bookbot/help")
    books.good_in_every_size(page)


STORE = "FLAGSHIP LEDGER"


def test_the_name_of_a_store_is_no_accounting_word_and_a_word_of_bookbot_is(book, serve, new_page):
    """The search for words leaves out what the bank wrote, and only that: a store can have any name."""
    root = book()
    day = dt.date.today()
    books.add_entries(root, f'{day} ! "{STORE}" "COMMIT NULL"\n  Liabilities:CreditCard  -41.30 USD\n'
                            f'  Expenses:Uncategorized  41.30 USD\n\n{day} ! "{STORE} 2" ""\n'
                            "  Liabilities:CreditCard  -9.10 USD\n  Expenses:Uncategorized  9.10 USD\n\n"
                            f'{day} * "{STORE}" ""\n  Liabilities:CreditCard  -9999.00 USD\n'
                            "  Expenses:Housing  9999.00 USD\n")
    page, server = new_page(), serve(root)
    own = {text for e in books.entries(root) for text in (e.payee, e.narration) if text}

    def looked_at():
        books.plain(page)
        said = page.evaluate("() => (document.querySelector('dialog[open]') || document.body).innerText")
        assert STORE in said and books.WORDS.search(said)
        marked = page.evaluate("""() => [...document.querySelectorAll('[data-bank-text="1"]')].map((e) =>
          e.textContent)""")
        assert marked and set(marked) <= own  # A mark is on a name alone, never on a sentence of bookbot.

    for address in ("overview", "transactions", "to-sort", "more-charts"):
        books.go(page, server, address)
        for size in (books.DESKTOP, books.PHONE):
            books.fit(page, size)
            looked_at()
    books.fit(page, books.DESKTOP)
    books.go(page, server, "to-sort")
    group = page.get_by_role("region", name=STORE).first
    show = group.get_by_role("button", name="Show the 2 lines")
    show.click()
    looked_at()
    books.press(group.get_by_role("group", name=f"All 2 lines of {STORE}"), "Category Choose a category")
    books.pick(group, "Gifts")
    books.press(page, "2 ready — Look them over")
    box = books.dialog(page)
    box.get_by_role("heading", name="This will change").wait_for()
    looked_at()
    books.open_row(page, server, "41.30")
    looked_at()
    # And a word of bookbot itself is found: as text, as a label, and right beside the name of the store.
    for spoil in ("document.querySelector('dialog h2').after('Your ledger')",
                  "document.querySelector('dialog button').setAttribute('aria-label', 'Close the ledger')",
                  "document.querySelector('dialog dd [data-bank-text]').before('ledger ')"):
        books.open_row(page, server, "41.30")
        books.plain(page)
        page.evaluate(f"() => {{ {spoil}; }}")
        with pytest.raises(AssertionError, match="ledger"):
            books.plain(page)


def test_a_mark_of_bank_text_hides_no_word_of_bookbot(book, serve, new_page):
    """The mark is on a name alone. So a title, a label or a text on the box around a name is always looked at."""
    root = book()
    books.add_entries(root, books.waiting_text(2, dt.date.today(), 1).replace(books.STORES[0], STORE))
    page, server = new_page(), serve(root)
    books.go(page, server, "to-sort")
    region = page.get_by_role("region", name=STORE)
    assert STORE in region.get_by_role("group", name=f"All 2 lines of {STORE}").get_attribute("aria-label")
    books.plain(page)  # The name of the store is in texts and in labels here, and it is no word of bookbot.
    group, name = page.locator(".bb-pick[role=group]").first, region.locator("h3 [data-bank-text]")
    for where, name_of, value in ((group, "title", "Show in the ledger"), (region, "title", "Show in the ledger"),
                                  (group, "aria-label", f"The ledger of {STORE}"), (name, "title", "A ledger line"),
                                  (group, "data-bank-text", "1"), (region, "data-bank-text", "1")):
        old = where.get_attribute(name_of)
        where.evaluate("(e, [k, v]) => e.setAttribute(k, v)", [name_of, value])
        if name_of == "data-bank-text":  # A mark on a whole box counts for nothing: a word in it is still found.
            books.plain(page)
            where.evaluate("(e) => e.append('Your ledger')")
        with pytest.raises(AssertionError, match="ledger"):
            books.plain(page)
        if name_of == "data-bank-text":
            where.evaluate("(e) => e.lastChild.remove()")
        where.evaluate("(e, [k, v]) => (v === null ? e.removeAttribute(k) : e.setAttribute(k, v))", [name_of, old])
        books.plain(page)
    odd = page.evaluate("""() => [...document.querySelectorAll('[data-bank-text]')].filter((e) => e.children.length
      || e.matches('[role], [title], [aria-label], a, button, input, label, select')).map((e) => e.outerHTML)""")
    assert odd == []


def test_the_example_in_the_search_is_whole(book, serve, new_page):
    page, server = new_page(), serve(book())
    for size in (books.DESKTOP, books.PHONE):
        books.fit(page, size)
        books.go(page, server, "transactions")
        need, room = page.get_by_label("Search", exact=True).evaluate("""(e) => {
          const style = getComputedStyle(e);
          const pen = document.createElement("canvas").getContext("2d");
          pen.font = `${style.fontSize} ${style.fontFamily}`;
          return [pen.measureText(e.placeholder).width,
                  e.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)];
        }""")
        assert 100 < need < room


def test_a_long_list_of_bank_accounts_says_that_it_goes_on(served_more, new_page):
    page = new_page()
    books.DIALOGS["connect-accounts"](page, served_more)
    box = books.dialog(page)
    cue = box.get_by_text("Scroll down for more")
    for size in (books.DESKTOP, books.PHONE):
        books.fit(page, size)
        box.locator(".bb-dialog-scroll").evaluate("(e) => e.scrollTo(0, 0)")
        cue.wait_for()
        books.reachable(page)
        box.locator(".bb-dialog-scroll").evaluate("(e) => e.scrollTo(0, 1e6)")
        cue.wait_for(state="hidden")
    books.fit(page, books.DESKTOP)
    for name in ("Everyday Checking", "Rewards Card"):  # With both closed, all of it is in view.
        box.get_by_role("checkbox", name=name).uncheck()
    cue.wait_for(state="hidden")


@pytest.mark.parametrize("name", ["demo", "waiting"])
def test_a_phone_shows_every_amount_and_every_name_of_a_chart(book, serve, new_page, name):
    root = book(name)
    server = serve(root)
    page = new_page(size=books.PHONE)
    seen = {}
    for address in books.PAGES:
        books.go(page, server, address)
        seen[address] = books.uncut(page)
    min_overview = 10 if name == "waiting" or dt.date.today().day >= 15 else 2  # Day 1 of a month has rent only in demo.
    assert seen["transactions"]["rows"] >= 200 and seen["overview"]["rows"] >= min_overview and seen["settings"]["rows"] >= 1
    assert seen["overview"]["names"] == 4 and seen["more-charts"]["names"] >= 10 and seen["accounts"]["names"] == 2
    books.go(page, server, "transactions")
    amounts = page.locator("tr.bb-press > .bb-num")
    assert amounts.count() == page.locator("tr.bb-press").count() == 100
    assert all(re.search(r"\$[\d,]+\.\d\d", text) for text in amounts.all_inner_texts())
    books.go(page, server, "overview")
    names = page.locator(".bb-legend li").all_inner_texts()
    assert "Went out (taxes included)" in names and "Came in" in names
    if name == "demo":
        books.go(page, server, "accounts")
        txns = books.entries(root)
        last_day = max(t.date for t in txns)
        cash_day = max(t.date for t in txns if any(p.account == "Assets:Cash" for p in t.postings))
        if (last_day - cash_day).days > 45:
            old = page.locator("tr", has_text="(old)")
            assert old.count() == 1 and "$160.00" in old.inner_text()
        else:
            assert page.locator("tr", has_text="(old)").count() == 0
            assert page.locator("tr", has_text="$160.00").count() == 1


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_picture_of_every_page(book, serve, new_page, scheme):
    """For the blind review. The books in them are the demo books only."""
    server = serve(book("demo"))
    for size, where in ((books.DESKTOP, "desktop"), (books.PHONE, "phone")):
        page = new_page(scheme, size)
        for i, (address, title) in enumerate(books.PAGES.items(), 1):
            books.go(page, server, address)
            if address == "money-flow":
                books.picture(page, f"page-{i}-{address}-{where}-{scheme}")
                books.press(page, "Show as a list")
                books.picture(page, f"page-{i}-{address}-list-{where}-{scheme}")
                continue
            books.picture(page, f"page-{i}-{address.replace('_', '-')}-{where}-{scheme}")
            assert title in page.locator(".headerline").inner_text()
        page.goto(f"{server.origin}/_bookbot/help")
        books.picture(page, f"page-9-help-{where}-{scheme}")
