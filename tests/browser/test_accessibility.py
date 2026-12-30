"""The dialogs for a person who cannot see well, or who uses no mouse: axe, contrast and sizes in every dialog, light
and dark, where the focus goes, and three whole jobs with the keyboard alone. test_pages.py does the same for the pages.
"""

import re

import books
import pytest


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("name", books.DIALOGS)
def test_every_dialog(served_more, new_page, name, scheme):
    page = new_page(scheme)
    books.DIALOGS[name](page, served_more)
    assert books.dialog(page).count() == 1
    books.good_in_every_size(page, f"dialog-{name}-{{}}-{scheme}")
    # The one button that goes on is there, in view (good_in_every_size), and there is one. A file is chosen in a field.
    main = books.reachable(page)["main"]
    assert len(main) == (0 if name == "add-file" else 1), main


@pytest.mark.parametrize("name", books.DIALOGS)
def test_a_dialog_holds_the_focus_and_gives_it_back(served_more, new_page, name):
    """Tab stays in the dialog. Escape closes it, and the focus is where it was before."""
    page = new_page()
    books.DIALOGS[name](page, served_more)
    inside = "() => !!document.activeElement.closest('dialog[open]') || document.activeElement === document.body"
    for _ in range(12):
        page.keyboard.press("Tab")
        assert page.evaluate(inside)
    for _ in range(6):  # A list that is open closes first, and a change that is not saved is asked about.
        if not books.dialog(page).count():
            break
        drop = books.dialog(page).get_by_role("button", name="Drop the change")
        if drop.count():
            drop.click()
        else:
            page.keyboard.press("Escape")
        page.wait_for_timeout(200)
    assert books.dialog(page).count() == 0
    where = page.evaluate("""() => { const e = document.activeElement;
      return [e.matches("button, a") && !e.closest(".headerline"), e.outerHTML.slice(0, 200)]; }""")
    assert where[0], where[1]


# ---- The keyboard alone ----


class Keys:
    """A person with no mouse. After each key, the thing with the focus has a line around it that is seen."""

    def __init__(self, page):
        self.page = page

    def look(self):
        got = self.page.evaluate(books.FOCUS)
        assert got["seen"], got
        return got["name"]

    def to(self, name, most=200):
        """Press Tab until the focus is on the thing with this name."""
        for _ in range(most):
            self.page.keyboard.press("Tab")
            if self.page.evaluate("() => document.activeElement === document.body"):
                continue  # The way through the browser itself.
            at = self.look()
            if re.search(name, at):
                return
        raise AssertionError(f"Tab does not reach {name}")

    def press(self, key="Enter"):
        self.page.keyboard.press(key)

    def type(self, text):
        self.page.keyboard.type(text)
        self.look()

    def pick(self, name):
        """The list of a picker is open, with the focus in its search field."""
        self.page.get_by_role("combobox", name="Search the categories").wait_for()
        self.type(name)
        self.page.locator(".bb-option[aria-selected=true]", has_text=re.compile(f"^{name}$")).wait_for()
        self.press()

    def save(self):
        self.to("^BUTTON Look it over|ready — Look them over")
        self.press()
        self.page.get_by_role("heading", name="This will change").wait_for()
        self.to("^BUTTON Save$")
        self.press()


def focused_opener(page):
    """The tag, the place and the text of the button that has the focus. The rest of data-opener is the id of the entry,
    which comes from its postings: after a split it is another one, as soon as the page has the new numbers."""
    tag, opener, text = page.evaluate("""() => { const e = document.activeElement;
        return [e.tagName, e.dataset.opener || "", e.textContent.trim()]; }""")
    place = re.match(r"row \d+ (?=\S)", opener)
    return tag, place and place[0], text


def test_a_split_with_the_keyboard_alone(book, serve, new_page):
    root = book()
    page, server = new_page(), serve(root)
    books.go(page, server, "transactions", q="Larkspur Market")
    keys = Keys(page)
    keys.to(r"^BUTTON [A-Z][a-z]{2} \d+, \d{4}$")
    opener = focused_opener(page)
    assert opener[:2] == ("BUTTON", "row 0 ") and re.fullmatch(r"[A-Z][a-z]{2} \d+, \d{4}", opener[2]), opener
    keys.press()
    books.dialog(page).get_by_role("button", name="Split bill").wait_for()
    keys.to("^BUTTON Split bill")
    keys.press()
    keys.to("^INPUT")  # The focus was on a button that is gone, so it starts at the top of the dialog: the name.
    keys.to("^INPUT")
    keys.type("40")
    keys.to("Choose a category")
    keys.press("Space")
    keys.pick("Dining")
    keys.save()
    books.message(page, "Saved.")
    page.wait_for_function("() => document.activeElement.matches('[data-opener]')")
    assert focused_opener(page) == opener
    entry = books.newest(root, "Larkspur Market")
    assert sorted(p.account for p in entry.postings) == ["Expenses:Dining", "Expenses:Groceries",
                                                         "Liabilities:CreditCard"]
    books.checks_pass(root)


def test_a_sort_with_the_keyboard_alone(book, serve, new_page):
    root = book()
    page, server = new_page(), serve(root)
    books.go(page, server, "to-sort")
    keys = Keys(page)
    keys.to("Choose a category")
    keys.press()
    # Escape closes the list, and the focus is on its button again.
    page.get_by_role("combobox", name="Search the categories").wait_for()
    keys.press("Escape")
    assert "Choose a category" in keys.look()
    keys.press()
    page.get_by_role("combobox", name="Search the categories").wait_for()
    keys.press("ArrowDown")
    keys.press("ArrowUp")
    keys.pick("Groceries")
    assert "Groceries" in keys.look()
    keys.save()
    books.message(page, "Saved 1 line.")
    assert books.waiting_count(root) == 4
    books.checks_pass(root)


def test_a_cash_entry_with_the_keyboard_alone(book, serve, new_page):
    root = book()
    page, server = new_page(), serve(root)
    books.go(page, server, "overview")
    keys = Keys(page)
    keys.to(r"^BUTTON \+ Add cash")
    keys.press()
    books.dialog(page).get_by_label("How much").wait_for()
    keys.to("^INPUT")
    keys.type("20")
    # Escape asks before it drops what was typed, "Keep editing" goes back to the field, and it is still there.
    keys.press("Escape")
    books.dialog(page).get_by_text("Your change is not saved yet.").wait_for()
    assert "Keep editing" in keys.look()
    keys.press()
    assert page.evaluate("() => document.activeElement.value") == "20" and keys.look()
    keys.to("^INPUT")
    keys.type("Farmers market")
    keys.to("Choose a category")
    keys.press()
    keys.pick("Groceries")
    keys.save()
    books.message(page, "Saved.")
    page.wait_for_function("() => document.activeElement.textContent === '+ Add cash'")
    entry = books.newest(root, "Farmers market")
    assert {p.account: str(p.units.number) for p in entry.postings} == {"Assets:Cash": "-20.00",
                                                                        "Expenses:Groceries": "20.00"}
    books.checks_pass(root)
