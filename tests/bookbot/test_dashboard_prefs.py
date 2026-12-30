"""dashboard-prefs.yaml (bookbot.dashboards.prefs): a closed schema with plain names and named colors; a file that
cannot be used gives the defaults and is never written over; a save keeps what it does not know."""

import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from bookbot import ops
from bookbot.dashboards import custom, prefs
from bookbot.ops import OpError
from bookbot.starter import init

BOOK = "books/personal"


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    folder = tmp_path_factory.mktemp("template") / "home"
    assert init(folder, year=2026, household=True)["ok"]
    git(folder, "init", "-q")
    git(folder, "config", "user.name", "t")
    git(folder, "config", "user.email", "t@example.com")
    git(folder, "config", "core.autocrlf", "false")
    git(folder, "add", "-A")
    git(folder, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "start")
    return folder


@pytest.fixture
def root(template, tmp_path):
    folder = tmp_path / "home"
    shutil.copytree(template, folder, symlinks=True)
    assert git(folder, "status", "--porcelain") == ""  # And the index knows the files of the copy.
    return folder


def file(root: Path) -> Path:
    return root / BOOK / prefs.FILE_NAME


def save(root: Path, **data) -> dict:
    return ops.run("prefs.save", {"root": str(root), "dry_run": False, "commit": True, **data}, custom.PAGE_OPS)


def write(root: Path, text: str) -> None:
    file(root).write_text(text, encoding="utf-8", newline="\n")


SPEC = """
version: 1
view: {home: overview, simple: true, spending_includes_taxes: true}
accounts: []          # account, name, order, hidden
categories: []        # account, name, group
groups: []            # id, name, color: one of the named colors
mixed_stores: []      # stores that sell many kinds of things: no automatic suggestion
cash: {account: Assets:Cash, untracked: Expenses:Cash:Untracked}
automation: {morning_check: false, time: "07:00"}
"""


def test_the_defaults_are_the_ones_of_the_plan():
    got = prefs.parse(SPEC)
    assert got.state == "ok" and got.warning == "" and got.prefs == prefs.Prefs()
    wanted = yaml.safe_load(SPEC)
    wanted["automation"]["update_check"] = False  # The daily look for a new version, which came with the Settings page.
    assert got.prefs.model_dump() == wanted


def test_what_runs_with_nobody_there_is_off_until_a_person_turns_it_on():
    """The two of them, in a new file, in no file, and in a file that cannot be read. A wrong value turns nothing on."""
    for text in ("", SPEC, "version: [", 'automation: {morning_check: "true"}', "automation: {update_check: 1}",
                 "automation: {morning_check: yes, time: noon}"):
        got = prefs.parse(text).prefs.automation
        assert (got.morning_check, got.update_check) == (False, False), text
    starter = Path(prefs.__file__).parents[1] / "starter/files/household" / prefs.FILE_NAME
    assert prefs.parse(starter.read_text(encoding="utf-8")).prefs.automation == prefs.Automation()


def test_a_save_of_the_automatic_checks_says_only_what_changes(root):
    def said(**given):
        return prefs.prefs_save(prefs.SaveIn(automation=given, root=str(root)))["sentences"]

    assert said(morning_check=True) == ["The morning bank check will be on, at 07:00."]
    assert said(update_check=True) == [
        "bookbot will ask once a day whether there is a new version. It sends nothing about you."]
    assert prefs.prefs_save(prefs.SaveIn(automation={"update_check": True}, root=str(root), dry_run=False))["written"]
    assert said(update_check=False) == ["bookbot will not look for a new version on its own."]
    assert prefs.load(file(root), root).prefs.automation == prefs.Automation(update_check=True)


def test_a_missing_file_gives_the_defaults(tmp_path):
    got = prefs.load(tmp_path / prefs.FILE_NAME, tmp_path)
    assert (got.state, got.warning, got.prefs, got.saveable) == ("missing", "", prefs.Prefs(), True)
    assert prefs.parse("").prefs == prefs.Prefs() and prefs.parse("version: 1").state == "ok"


@pytest.mark.parametrize("text", [
    "version: [", "- 1", "3", "\x00", "version: 0", "version: true", "version: one", "view: 3", "view: {home: 3}",
    "view: {simple: 1}", "groups: {}", "groups: [{id: a}]", "accounts: [{account: Assets}]",
    "cash: {account: Expenses:X}",
    "automation: {time: noon}", 'automation: {time: "25:00"}', "mixed_stores: [3]", "a: &a [*a]\nview: *a",
    "accounts: [{account: Assets:Cash}, {account: Assets:Cash}]", "groups: [{id: a, name: A}, {id: a, name: B}]",
    "version: 2\nversion: 1\nview: {home: spending}", "version: 1\n'version': 1",
    "view: {home: spending, home: review}",
    "groups: [{id: a, name: A, name: B}]", "later: {x: [{y: 1, y: 2}]}", "view: null", "view:", "groups: null",
    "accounts: null", "categories: null", "mixed_stores: null", "cash: null", "automation: null", "version: null",
    "view: {home: null}", "view: {simple: null}", "accounts: [{account: Assets:Cash, name: null}]",
    "groups: [{id: a, name: A, color: null}]", "cash: {account: null}", "automation: {time: null}",
    "null", "~", "NULL\n", "# mine\nnull  # nothing\n", "--- ~\n", "!!null ''"])
def test_a_corrupt_file_gives_the_defaults_and_a_banner_and_is_never_written_over(root, text):
    write(root, text)
    got = prefs.load(file(root), root)
    assert (got.state, got.prefs, got.saveable) == ("corrupt", prefs.Prefs(), False)
    assert "standard settings" in got.warning and str(root) not in got.warning
    before = file(root).read_bytes()
    with pytest.raises(OpError, match="cannot be read, so a save does not write over it"):
        save(root, view={"home": "spending"})
    assert file(root).read_bytes() == before


@pytest.mark.parametrize("text", ["", "\n\n", "# only a comment\n", "\ufeff# mine\n"])
def test_a_file_with_nothing_in_it_is_no_corrupt_one(root, text):
    write(root, text)
    got = prefs.load(file(root), root)
    assert (got.state, got.warning, got.prefs, got.saveable) == ("ok", "", prefs.Prefs(), True)
    git(root, "commit", "-qam", "empty")
    assert save(root, view={"home": "spending"})["written"]


def test_a_newer_file_gives_the_defaults_and_is_never_written_over(root):
    write(root, "version: 2\nview: {home: spending}\n")
    got = prefs.load(file(root), root)
    assert got.state == "newer" and "newer version" in got.warning and got.prefs.view.home == "overview"
    with pytest.raises(OpError, match="cannot be read"):
        save(root, view={"home": "spending"})
    assert file(root).read_text(encoding="utf-8").startswith("version: 2")


def test_what_yaml_allows_is_still_read(root):
    """A key that this version does not know may be empty, a merge is no second key, and an editor may write a BOM."""
    assert prefs.parse("later: null\nview: {home: spending}").prefs.view.home == "spending"
    assert prefs.parse("a: &a {x: 1}\nb: {<<: *a, x: 2}\n").state == "ok"
    file(root).write_bytes(b"\xef\xbb\xbfview: {home: spending}\n")
    assert prefs.load(file(root), root).prefs.view.home == "spending"


def test_a_link_out_of_the_books_is_not_read(root, tmp_path):
    other = tmp_path / "other.yaml"
    other.write_text("view: {home: spending}\n", encoding="utf-8", newline="\n")
    file(root).unlink()
    try:
        file(root).symlink_to(other)
    except OSError:
        pytest.skip("this system does not let the test make a link")
    assert prefs.load(file(root), root).state == "corrupt"
    with pytest.raises(OpError, match="link or a hidden file"):
        save(root, view={"home": "spending"})


BAD = ["#ff0000", "#abc", "rgb(1, 2, 3)", "hsl(1 2% 3%)", "url(x)", "var(--x)", "red;", "color: red", "background:x",
       "<b>x</b>", "x > y", "&lt;b&gt;", "&#60;", "javascript:alert(1)", "a\nb", "a\u202eb", "x\u200by", "<<<", ">>>",
       "expression(1)", "a{b}", "margin: 0px", "Margin : 1em", "padding-left:2px", "width: 100%", "max-width: 3rem",
       "height: auto", "top: 0", "flex: 1 1 0", "gap: 4px", "z-index: 9", "opacity: .5", "border: 1px solid",
       "line-height: 1", "--x: 1", "-webkit-box-flex: 1", "display: none", "so margin: 0", "\\3c script",
       'style="x"', "a/**/b", "resize: horizontal", "fill: red", "fill:Red", "filter: blur(4px)",
       "width: min(5px, 6px)", "stroke: #123456", "content: 'x'", 'content: "x" / "y"', "clip: rect(0 0 0 0)",
       "clip: rect(...)", "size: A4", "size: a4 landscape", "behavior: x", "@import x", "@media print", "Home: #fff000",
       "Wall: #abc", "gapx: 5px", "Any: blur(2px)", "contain: strict", "rotate: 45deg", "mask: none", "zoom: 1.5",
       "so fill: red", "quotes: '<' '>'", "\uff4dargin: 0", "margin\uff1a 0", "\uff03fff", "\uff1cscript\uff1e",
       "\uff46ill\uff1a red", "width: min\uff085px\uff09"]


@pytest.mark.parametrize("bad", BAD)
def test_no_field_takes_a_color_value_css_or_html(bad):
    for model, data in ((prefs.GroupPref, {"id": "a", "name": bad}),
                        (prefs.GroupPref, {"id": "a", "name": "A", "color": bad}),
                        (prefs.GroupPref, {"id": bad, "name": "A"}),
                        (prefs.AccountPref, {"account": "Assets:Cash", "name": bad}),
                        (prefs.AccountPref, {"account": bad}),
                        (prefs.CategoryPref, {"account": "Expenses:Food", "name": bad}),
                        (prefs.CategoryPref, {"account": "Expenses:Food", "group": bad}),
                        (prefs.View, {"home": bad}), (prefs.CashPref, {"account": bad}),
                        (prefs.CashPref, {"untracked": bad}), (prefs.Automation, {"time": bad}),
                        (prefs.Prefs, {"mixed_stores": [bad]})):
        with pytest.raises(ValidationError):
            model.model_validate(data)


@pytest.mark.parametrize("bad", BAD)
def test_a_file_with_css_or_html_in_a_name_is_not_used(bad):
    for data in ({"groups": [{"id": "one", "name": bad}]}, {"mixed_stores": [bad]},
                 {"accounts": [{"account": "Assets:Cash", "name": bad}]},
                 {"categories": [{"account": "Expenses:Food", "name": bad}]}):
        assert prefs.parse(yaml.safe_dump(data)).state == "corrupt", data


@pytest.mark.parametrize("good", ["Food & drink", "Café", "Bills (monthly)", "#1 fun", "Kids: school", "A+B", "50% off",
                                  "日本", "Top: shirts", "Check-in: hotel", "Order: takeaway", "Savings: 10%",
                                  "Width: 3 ft shelves", "Table-tennis: club", "Content: books", "Left: overs",
                                  "Order: lunch", "Flat #204", "Order: lunch (work)", "Fill: gas", "Filter: coffee",
                                  "Size: large shoes", "Top: red shirts", "Order: Joe's", "Trip: 3 days", "Gym: 24/7",
                                  "a@b shop", "\u00bd price", "Caf\u00e9\uff1a lunch"])
def test_a_plain_name_is_fine(good):
    assert prefs.GroupPref(id="a", name=good).name == good
    assert prefs.parse(yaml.safe_dump({"groups": [{"id": "one", "name": good}]})).state == "ok"


def test_a_long_name_is_checked_in_no_time():
    start = time.perf_counter()
    for text in ("fill: " + "1111  " * 12 + "x", "width:" + "1   " * 18 + "!", "x:" + "1.1." * 19,
                 "fill: " + "'' " * 24, "a" * 40 + ": " + "a-" * 19, "left:" + " " * 70 + "!"):
        assert len(text) <= 80
        try:
            prefs.text_field(text, "store name", 80)
        except ValueError:
            pass
    assert time.perf_counter() - start < 2


def test_a_color_is_a_name_of_the_palette():
    assert [prefs.GroupPref(id="a", name="A", color=c).color for c in prefs.COLORS] == list(prefs.COLORS)
    for bad in ("Blue", "magenta", "", None, 3):
        with pytest.raises(ValidationError):
            prefs.GroupPref(id="a", name="A", color=bad)


def test_a_time_with_no_quotes_is_read_as_a_person_means_it():
    """YAML 1.1 reads 10:30 as a number of base 60 (630)."""
    assert prefs.parse("automation: {time: 10:30}").prefs.automation.time == "10:30"


def test_a_save_changes_its_part_and_keeps_what_it_does_not_know(root):
    write(root, "version: 1\nlater: {x: 1}\nview: {home: overview, density: small}\n"
                "groups:\n- {id: food, name: Food, icon: apple}\n- {id: old, name: Old}\n")
    git(root, "commit", "-qam", "mine")
    out = save(root, view={"simple": False}, groups=[{"id": "food", "name": "Meals", "color": "green"}])
    assert out["written"] and out["committed"], out
    data = yaml.safe_load(file(root).read_text(encoding="utf-8"))
    assert data == {"version": 1, "later": {"x": 1}, "view": {"home": "overview", "density": "small", "simple": False},
                    "groups": [{"id": "food", "name": "Meals", "icon": "apple", "color": "green"}]}
    assert git(root, "show", "--name-only", "--format=%s", "HEAD").split("\n")[2] == f"{BOOK}/{prefs.FILE_NAME}"
    assert prefs.load(file(root), root).prefs.view.home == "overview"  # Not given: as it was.


def test_a_save_in_a_book_with_no_file_makes_one(root):
    git(root, "rm", "-q", f"{BOOK}/{prefs.FILE_NAME}")
    git(root, "commit", "-qm", "no file")
    dry = save(root, view={"home": "to-sort"}, dry_run=True)
    assert dry["ok"] and dry["sentences"] == ["The first page will be To sort."] and not file(root).exists()
    assert save(root, view={"home": "to-sort"})["written"]
    assert yaml.safe_load(file(root).read_text(encoding="utf-8")) == {"version": 1, "view": {"home": "to-sort"}}


def big(size: int) -> dict:
    """Settings whose file text has this many bytes, with characters of three bytes in them."""
    data = {"categories": [{"account": f"Expenses:Item{n}", "name": "食" * 60} for n in range(500)],
            "accounts": [{"account": f"Assets:Item{n}", "name": "食" * 60, "order": n, "hidden": True}
                         for n in range(500)]}

    def over(stores: list[int], extra: str = "") -> int:
        data["mixed_stores"] = [f"S{n:03d}" + "食" * k for n, k in enumerate(stores)]
        data["mixed_stores"][0] += extra
        return len(prefs.render(prefs.merged({}, prefs.SaveIn(**data))).encode("utf-8")) - size

    less = -(-over([70] * 200) // 3)  # The characters that must go, then ASCII ones for the last bytes.
    stores = [70 - min(60, max(0, less - 60 * n)) for n in range(200)]
    assert over(stores, "x" * -over(stores)) == 0
    return data


def test_a_save_never_makes_a_file_that_a_load_refuses(root):
    git(root, "rm", "-q", f"{BOOK}/{prefs.FILE_NAME}")
    git(root, "commit", "-qm", "no file")
    head = git(root, "rev-parse", "HEAD")
    over = big(prefs.MAX_BYTES + 1)
    for dry_run in (True, False):
        with pytest.raises(OpError, match="too big"):
            save(root, dry_run=dry_run, **over)
    assert not file(root).exists() and git(root, "rev-parse", "HEAD") == head
    assert save(root, **big(prefs.MAX_BYTES))["written"]
    assert file(root).stat().st_size == prefs.MAX_BYTES and prefs.load(file(root), root).state == "ok"
    file(root).write_bytes(file(root).read_bytes() + b"\n")
    assert prefs.load(file(root), root).state == "corrupt"


def test_a_save_that_would_not_help_is_refused(root):
    with pytest.raises(OpError, match="nothing to change"):
        save(root, view={"home": "overview"})
    with pytest.raises(OpError, match="in a group that is not there"):
        save(root, categories=[{"account": "Expenses:Dining", "group": "nope"}])
    with pytest.raises(OpError, match="bad input"):
        save(root, view={"density": "small"})  # An unknown key of a request is no key of a file.
    with pytest.raises(OpError, match="two times"):
        save(root, groups=[{"id": "a", "name": "A"}, {"id": "a", "name": "B"}])


def test_prefs_save_is_on_no_other_surface():
    assert "prefs.save" not in ops._REGISTRY and custom.PAGE_OPS["prefs.save"].surfaces == frozenset({"api"})


def test_the_file_of_init_has_generic_groups_and_only_known_accounts(root):
    got = prefs.load(file(root), root)
    assert got.state == "ok" and [g.name for g in got.prefs.groups] == [
        "Home", "Food", "Getting around", "Health", "Fun", "Bills", "Everything else"]
    assert len({g.color for g in got.prefs.groups}) == 7
    opened = (root / BOOK / "accounts.beancount").read_text(encoding="utf-8")
    assert all(f" open {c.account} " in opened for c in got.prefs.categories)
    text = file(root).read_text(encoding="utf-8")
    assert text == prefs.render(yaml.safe_load(text)).replace("time: 07:00", 'time: "07:00"')  # The form of a save.
    defaults = prefs.Prefs()
    assert (got.prefs.view, got.prefs.cash, got.prefs.automation) == (defaults.view, defaults.cash, defaults.automation)


def test_an_unknown_home_gives_overview():
    panel = {"kind": "kpi_total", "title": "x", "accounts": ["Income"]}
    page = custom.CustomPage(id="travel", name="Trips", panels=[panel])
    for home, want in (("overview", "Overview"), ("spending", "Spending"), ("travel", "Trips"), ("nope", "Overview"),
                       ("review", "To sort"), ("cash-and-cards", "Accounts")):  # Two pages of 0.6 with a new name.
        assert prefs.home_page(prefs.Prefs(view={"home": home}), [page])[1] == want


def test_names_and_groups_to_show():
    settings = prefs.parse("categories:\n- {account: Expenses:Food:Fish, name: Seafood, group: food}\n"
                           "- {account: Expenses:Rent, group: gone}\ngroups:\n- {id: food, name: Food}\n").prefs
    accounts = ["Expenses:Food:Fish", "Expenses:Rent", "Expenses:Car:Fuel", "Expenses:Boat:Fuel", "Expenses:Pet-Care"]
    rows = {r["account"]: (r["name"], r["group"]) for r in prefs.categories_of(accounts, settings)}
    assert rows == {"Expenses:Food:Fish": ("Seafood", "food"), "Expenses:Rent": ("Rent", "everything-else"),
                    "Expenses:Car:Fuel": ("Fuel (Car)", "everything-else"),
                    "Expenses:Boat:Fuel": ("Fuel (Boat)", "everything-else"),
                    "Expenses:Pet-Care": ("Pet care", "everything-else")}
    assert prefs.groups_of(settings)[-1] == {"id": "everything-else", "name": "Everything else", "color": "gray"}


def test_cash_that_nobody_remembers_has_a_name_of_its_own():
    lost = "Expenses:Cash:Untracked"
    assert prefs.display_names([lost], prefs.Prefs()) == {lost: "Cash, not tracked"} == prefs.given_names(prefs.Prefs())
    named = prefs.parse(f"categories:\n- {{account: {lost}, name: Pocket money}}\n").prefs
    assert prefs.display_names([lost], named) == {lost: "Pocket money"}
    other = prefs.parse("cash: {untracked: Expenses:Odds}\naccounts:\n- {account: Assets:Cash, name: Purse}\n").prefs
    assert prefs.given_names(other) == {"Expenses:Odds": "Cash, not tracked", "Assets:Cash": "Purse"}


def test_the_docs_name_each_key_and_each_color():
    text = (Path(__file__).resolve().parents[2] / "docs/dashboards.md").read_text(encoding="utf-8")
    assert all(f"`{color}`" in text for color in prefs.COLORS)
    for key in ("version", "view.home", "view.simple", "view.spending_includes_taxes", "accounts",
                "categories", "groups", "mixed_stores", "cash.account", "cash.untracked",
                "automation.morning_check", "automation.time", "automation.update_check"):
        assert f"| `{key}` |" in text, key
