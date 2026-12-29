"""The nine jobs of a household, each done as a person does it: with the mouse and the words on the screen, in the
simple view. No accounting page opens, nobody types a word to confirm, and no page shows raw data."""

import datetime as dt
import re

import books
import pytest

TODAY = dt.date.today()


@pytest.fixture(autouse=True)
def only_household_pages(watch):
    yield
    places = {re.sub(r"^http://127\.0\.0\.1:\d+/[^/]+|\?.*$", "", url) for url in watch.places if url != "about:blank"}
    assert places <= {"/extension/FavaDashboards/"}, places


def save(page, words="Saved."):
    """Look it over, then Save: the two presses of every change."""
    box = books.dialog(page)
    books.press(box, "Look it over")
    box.get_by_role("heading", name="This will change").wait_for()
    said = box.inner_text()
    books.press(box, "Save")
    books.message(page, words)
    return said


def moves(entry):
    return {p.account: str(p.units.number) for p in entry.postings}


def test_the_bookmark_opens_the_overview(book, serve, new_page):
    page, server = new_page(), serve(book())
    page.goto(f"{server.origin}/")  # The bookmark of the household.
    books.settled(page)
    assert page.locator(".headerline a.active").inner_text() == "Overview"
    glance = books.panel(page, "At a glance").inner_text()
    assert "Came in" in glance and "Went out" in glance and "Waits for you" in glance and "5 lines to sort" in glance
    assert page.title() and page.locator("aside").count() == page.locator("aside:not(:visible)").count()


def test_money_flow_and_another_month(book, serve, new_page):
    page, server = new_page(), serve(book())
    page.goto(f"{server.origin}/")
    books.settled(page)
    books.tab(page, "Money flow")
    flow = books.panel(page, "Where the money came from, and where it went")
    months = flow.get_by_role("group", name="Month").get_by_role("button")
    now = flow.locator(".bb-card-note").first.inner_text()
    assert flow.get_by_role("img").is_visible() and now == months.last.get_attribute("aria-label")
    card = flow.get_by_role("button", name=re.compile("^Came in"))
    before = card.inner_text()
    other = months.first if months.count() > 1 else flow.get_by_role("group", name="Year").get_by_role("button").first
    name = other.get_attribute("aria-label").removeprefix("All of ")
    other.click()
    flow.locator(".bb-card-note", has_text=name).first.wait_for()
    assert card.inner_text() != before and other.get_attribute("aria-pressed") == "true"
    page.go_back()  # The month is in the address, so the Back button works.
    flow.locator(".bb-card-note", has_text=now).first.wait_for()
    assert card.inner_text() == before


def test_details_from_the_picture_a_card_and_a_row(book, serve, new_page):
    page, server = new_page(), serve(book())
    month = f"{books.last_month():%Y-%m}"
    books.go(page, server, "money-flow", period=month)
    flow = books.panel(page, "Where the money came from, and where it went")
    # The largest source is the pay. It is at the left side of the picture, beside its name.
    picture = flow.get_by_role("img").locator("canvas")
    box = picture.bounding_box()
    picture.click(position={"x": 246, "y": box["height"] / 2})
    dialog = books.dialog(page)
    dialog.get_by_role("heading", name=re.compile("^Salary, ")).wait_for()
    dialog.get_by_text("2 transactions, together").wait_for()
    dialog.locator("tr.bb-press").first.click()
    dialog.get_by_text("Paid into").wait_for()
    assert "Wrenfield Design Co." in dialog.inner_text()
    books.press(dialog, "Back")
    dialog.get_by_text("2 transactions, together").wait_for()
    page.keyboard.press("Escape")
    dialog.wait_for(state="detached")
    flow.get_by_role("button", name=re.compile("^Went out")).click()
    dialog.get_by_role("heading", name=re.compile("^Went out, ")).wait_for()
    books.press(dialog, "Close")
    dialog.wait_for(state="detached")
    books.press(flow, "Show as a list")
    flow.locator("tbody").nth(1).get_by_role("button", name="Groceries").click()
    dialog.get_by_role("heading", name=re.compile("^Groceries, ")).wait_for()
    assert "Fernbrook Grocers" in dialog.inner_text()


def card_file(*lines):
    """A download of the everyday card: (days ago, what the bank wrote, amount)."""
    rows = [f"{TODAY - dt.timedelta(days=days)},{text},{amount}" for days, text, amount in lines]
    return {"name": "card.csv", "mimeType": "text/csv",
            "buffer": ("Date,Description,Amount\n" + "\n".join(rows) + "\n").encode()}


def test_a_store_gets_a_name_and_a_rule_and_the_next_line_is_sorted(book, serve, new_page):
    root = book()
    page, server = new_page(), serve(root)
    books.go(page, server, "data_connections")
    page.get_by_role("button", name="Check now: Everyday card").click()
    books.press(page, "Confirm: add 5 lines")
    page.get_by_text("The refresh is done: 5 new lines.").wait_for()
    books.open_row(page, server, "WILDMERE BOOKS")
    box = books.dialog(page)
    box.get_by_label("Name", exact=True).fill("Wildmere Books")
    books.press(box, "Category Choose a category")
    books.pick(box, "Personal")
    box.get_by_label("Always sort this store").check()
    assert "WILDMERE BOOKS" in save(page)
    first = books.newest(root, "Wildmere Books")
    assert first.flag == "*" and "Expenses:Personal" in moves(first)
    waits = books.waiting_count(root)

    books.go(page, server, "data_connections")
    page.get_by_role("button", name="Add a file: Everyday card").click()
    box.locator("input[type=file]").set_input_files(card_file((0, "WILDMERE BOOKS", "-18.05")))
    books.press(box, "Look at its lines")
    page.get_by_text("Your rules sort 1.").wait_for()
    books.press(page, "Confirm: add 1 line")
    page.get_by_text("The refresh is done: 1 new line.").wait_for()
    new = [e for e in books.entries(root) if "-18.05" in moves(e).values()]
    assert [(e.flag, moves(e)["Expenses:Personal"]) for e in new] == [("*", "18.05")]
    assert books.waiting_count(root) == waits
    books.go(page, server, "transactions", q="18.05")
    row = page.locator("tr.bb-press")
    assert row.count() == 1 and "Personal" in row.inner_text() and "Not sorted yet" not in row.inner_text()
    books.checks_pass(root)


def split(page, parts):
    """Fill the parts of the split that is open: (category or None, amount or None)."""
    box = books.dialog(page)
    for i, (category, amount) in enumerate(parts, 1):
        if box.get_by_label(f"Amount of part {i}").count() == 0:
            books.press(box, "+ Add a part")
        if category:
            box.get_by_role("button", name=re.compile(rf"^Part {i} ")).click()
            books.pick(box, category)
        if amount is not None:
            box.get_by_label(f"Amount of part {i}").fill(amount)
    return box


def test_a_bill_is_split_in_three_and_then_again(book, serve, new_page):
    root = book()
    day = TODAY - dt.timedelta(days=1)
    books.add_entries(root, f'{day} * "Bigbox Store" "Weekly shop"\n  Liabilities:CreditCard  -120.35 USD\n'
                            "  Expenses:Groceries  120.35 USD\n\n"
                            f'{day} * "Garden Fair" "Money back"\n  Liabilities:CreditCard  45.10 USD\n'
                            "  Expenses:Home-Supplies  -45.10 USD\n")
    page, server = new_page(), serve(root)
    books.open_row(page, server, "Bigbox Store")
    box = books.dialog(page)
    look = box.get_by_role("button", name="Look it over")
    books.press(box, "Split bill")
    split(page, [("Groceries", "80"), ("Personal", "50"), ("Gifts", "0")])
    # Too much.
    box.get_by_text("$9.65 too much").wait_for()
    assert look.is_disabled() and "The parts do not add up to the total yet." in box.inner_text()
    # Too little.
    box.get_by_label("Amount of part 2").fill("15.10")
    box.get_by_text("What's left: $25.25").wait_for()
    assert look.is_disabled()
    # The rest goes to the part where the person is.
    box.get_by_label("Amount of part 3").click()
    books.press(box, "Fill remaining")
    assert box.get_by_label("Amount of part 3").input_value() == "25.25"
    box.get_by_text("What's left: $0.00").wait_for()
    save(page)
    assert moves(books.newest(root, "Bigbox Store")) == {
        "Liabilities:CreditCard": "-120.35", "Expenses:Groceries": "80.00", "Expenses:Personal": "15.10",
        "Expenses:Gifts": "25.25"}

    # The same bill, a second time: its three parts are there.
    books.open_row(page, server, "Bigbox Store")
    box.get_by_text("Split $120.35").wait_for()
    assert [box.get_by_label(f"Amount of part {i}").input_value() for i in (1, 2, 3)] == ["80.00", "15.10", "25.25"]
    books.press(box, "Take part 2 away")
    box.get_by_label("Amount of part 1").click()
    books.press(box, "Fill remaining")
    save(page)
    assert moves(books.newest(root, "Bigbox Store")) == {
        "Liabilities:CreditCard": "-120.35", "Expenses:Groceries": "95.10", "Expenses:Gifts": "25.25"}

    # A refund.
    books.open_row(page, server, "Garden Fair")
    books.press(box, "Split bill")
    box.get_by_text("Refund of $45.10").wait_for()
    split(page, [(None, "20"), ("Gifts", None)])
    save(page)
    assert moves(books.newest(root, "Garden Fair")) == {
        "Liabilities:CreditCard": "45.10", "Expenses:Home-Supplies": "-20.00", "Expenses:Gifts": "-25.10"}
    books.checks_pass(root)


def test_twenty_lines_are_sorted_two_are_skipped_and_undo_goes_both_ways(book, serve, new_page):
    root = book()
    books.add_entries(root, books.waiting_text(17, TODAY, stores=4))
    page, server = new_page(), serve(root)
    before = books.files(root)
    books.go(page, server, "to-sort")
    for name in ("ATM WITHDRAWAL", "MOBILE DEPOSIT"):
        books.press(page.get_by_role("region", name=name), "Skip")
    assert "Skipped for now: 2 lines" in page.get_by_role("region", name="Skipped").inner_text()
    for name, category in (("AMBER BAZAAR", "Groceries"), ("BIRCH BAZAAR", "Dining"),
                           ("COBALT BAZAAR", "Gifts"), ("DAMSON BAZAAR", "Personal"),
                           ("ODDFELLOW MERCANTILE", "Home supplies"), ("BLUEFINCH ONLINE", "Personal"),
                           ("CEDAR AND KITE STUDIO", "Gifts")):
        group = page.get_by_role("region", name=name)
        books.press(group, "Category Choose a category")
        books.pick(group, category)
    books.press(page, "20 ready — Look them over")
    box = books.dialog(page)
    box.get_by_role("heading", name="This will change").wait_for()
    assert box.locator("li").count() == 20
    books.press(box, "Save")
    books.message(page, "Saved 20 lines.")
    assert books.waiting_count(root) == 2 and books.newest(root, "COBALT BAZAAR").flag == "*"
    after = books.files(root)
    books.press(page.locator(".bb-toast"), "Undo")
    books.message(page, "Taken back. Your books are as they were before.")
    assert books.files(root) == before and books.waiting_count(root) == 22
    books.press(page.locator(".bb-toast"), "Put it back")
    books.message(page, "Your change is in the books again.")
    assert books.files(root) == after and books.waiting_count(root) == 2
    page.get_by_role("region", name="ATM WITHDRAWAL").or_(page.get_by_role("region", name="Skipped")).first.wait_for()
    books.checks_pass(root)


def test_cash_and_the_three_answers_about_a_withdrawal(book, serve, new_page):
    root = book()
    days = [TODAY - dt.timedelta(days=n) for n in (1, 2)]
    books.add_entries(root, "\n".join(
        f'{day} ! "ATM WITHDRAWAL" "Branch {i}"\n  Assets:Bank:Checking  -{amount} USD\n'
        f"  Expenses:Uncategorized  {amount} USD\n" for i, (day, amount) in enumerate(zip(days, ("60.00", "40.00"),
                                                                                       strict=True))))
    page, server = new_page(), serve(root)
    books.go(page, server, "overview")
    books.press(page, "+ Add cash")
    box = books.dialog(page)
    box.get_by_label("How much").fill("20")
    box.get_by_label("Where").fill("Farmers market")
    books.press(box, "What for Choose a category")
    books.pick(box, "Groceries")
    save(page)
    assert moves(books.newest(root, "Farmers market")) == {"Assets:Cash": "-20.00", "Expenses:Groceries": "20.00"}

    books.tab(page, "To sort")
    group = page.get_by_role("region", name="ATM WITHDRAWAL")
    books.press(group, "Show the 3 lines")
    lines = group.locator(".bb-line")
    assert lines.count() == 3 and "What happened to this cash?" in lines.first.inner_text()
    for amount, answer in (("$80.00", "In my wallet"), ("$60.00", "Spent on one thing"),
                           ("$40.00", "I don’t remember")):
        line = lines.filter(has_text=amount)
        books.press(line, answer)
        if answer == "Spent on one thing":
            books.press(line, "What was it for? Choose a category")
            books.pick(line, "Gifts")
    books.press(page, "3 ready — Look them over")
    box.get_by_role("heading", name="This will change").wait_for()
    books.press(box, "Save")
    books.message(page, "Saved 3 lines.")
    got = [moves(e) for e in books.entries(root) if e.payee == "ATM WITHDRAWAL"]
    assert sorted((tuple(sorted(m)), max(m.values())) for m in got) == [
        (("Assets:Bank:Checking", "Assets:Cash"), "80.00"),
        (("Assets:Bank:Checking", "Expenses:Cash:Untracked"), "40.00"),
        (("Assets:Bank:Checking", "Expenses:Gifts"), "60.00")]
    books.checks_pass(root)


def test_a_bank_is_connected_and_then_a_file_makes_another_one(book, serve, new_page, bank):
    root = book("empty")
    page, server = new_page(), serve(root, bank=bank)
    books.go(page, server, "data_connections")
    assert "No bank is set up yet." in page.locator("article").inner_text()
    books.press(page, "Connect a bank (SimpleFIN)")
    box = books.dialog(page)
    field = box.get_by_label("Setup token")
    assert field.get_attribute("type") == "password"
    field.fill(books.TOKEN)
    books.press(box, "Connect")
    box.get_by_text("Your bank shows 2 accounts.").wait_for()
    said = box.inner_text()
    assert "you had $812.50. Right?" in said and "you owed $0.00. Right?" in said
    books.press(box, "Look it over")
    box.get_by_role("heading", name="This is what bookbot saves").wait_for()
    books.press(box, "Save")
    books.press(page, "Confirm: add 3 lines")
    page.get_by_text("The refresh is done: 3 new lines.").wait_for()
    assert bank.asked == ["POST", "GET"]
    balance = {}
    for e in books.entries(root):
        for p in e.postings:
            balance[p.account] = balance.get(p.account, 0) + p.units.number
    assert (str(balance["Assets:Bank:Checking"]), str(balance["Liabilities:CreditCard"])) == ("1500.00", "-80.25")

    books.press(page, "Add a bank file")
    box.locator("input[type=file]").set_input_files({"name": "download.csv", "mimeType": "text/csv", "buffer":
                                                     books.card_file(TODAY - dt.timedelta(days=2))})
    box.get_by_text("This file has 2 lines").wait_for()
    box.get_by_label("The name of the bank or card").fill("Corner Card")
    kind = box.get_by_label("What kind of account is it?")
    assert kind.input_value() == "Liabilities:CreditCard"  # The form of the file is the one of a card.
    before = books.files(root)
    books.press(box, "Look it over")
    box.get_by_role("heading", name="This is what bookbot saves").wait_for()
    said = box.inner_text()
    assert "bookbot opens a new account for it, a credit card, and its lines go there" in said and "$31.39" in said
    assert books.files(root) == before  # The account is in the preview, and not in the books yet.
    books.press(box, "Save")
    books.press(page, "Confirm: add 2 lines")
    page.get_by_text("The refresh is done: 2 new lines.").wait_for()
    page.get_by_role("heading", name="Corner Card").wait_for()
    assert set(moves(books.newest(root, "TOY SHOP"))) == {"Expenses:Uncategorized", "Liabilities:CreditCard-2"}
    assert "name: Corner Card" in (root / books.PREFS).read_text(encoding="utf-8")
    # No file, no address and no answer holds the token or the access.
    secrets = [books.TOKEN.encode(), books.ACCESS.encode(), b"demo-word"]
    assert [n for n, data in books.everything(root).items() if any(s in data for s in secrets)] == []
    books.checks_pass(root)


def test_a_group_keeps_its_new_name_after_a_restart(book, serve, new_page):
    root = book()
    page, server = new_page(), serve(root)
    books.go(page, server, "settings")
    names = books.panel(page, "Names and groups")
    names.get_by_label("Name of the group Food", exact=True).fill("Eating")
    books.press(names, "Look it over")
    names.get_by_role("heading", name="This will change").wait_for()
    books.press(names, "Save")
    books.message(page, "Saved. Your pages use it now.")
    books.settled(page)
    page.close()
    server.stop()
    server.start()
    page = new_page()
    books.go(page, server, "settings")
    assert page.get_by_label("Name of the group Eating", exact=True).input_value() == "Eating"
    books.go(page, server, "money-flow", period=f"{books.last_month():%Y-%m}")
    books.press(page, "Show as a list")
    assert page.get_by_role("button", name="Eating", exact=True).count() == 1
    assert page.get_by_role("button", name="Food", exact=True).count() == 0
    books.checks_pass(root)
