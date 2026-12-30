"""The preferences of the dashboards: `dashboard-prefs.yaml`, next to the `dashboards.tsx` of a book.

  version: 1
  view: {home: overview, simple: true, spending_includes_taxes: true}
  accounts: []          # account, name, order, hidden
  categories: []        # account, name, group
  groups: []            # id, name, color: one of COLORS
  mixed_stores: []      # stores that sell many kinds of things: no automatic suggestion
  cash: {account: Assets:Cash, untracked: Expenses:Cash:Untracked}
  automation: {morning_check: false, time: "07:00", update_check: false}

The file is data, never code. A name is one line of visible text, checked as the title of a custom page is, with no
HTML, no CSS and no color value in it. A color is a name of COLORS: the pages know the value of each name, so that it
can be read in the light and in the dark theme.

Reading never fails (load): no file gives the defaults; a file that cannot be read, or one of a newer bookbot, gives
the defaults and a warning for a banner. Saving (prefs.save) never writes over such a file. A key that this version
does not know is not used, and a save keeps it.

prefs.save is not in the registry of the operations: the command line, MCP and the Bookbot page of Fava do not have
it. It is in PAGE_OPS, which only the household server uses (bookbot.fava.household_actions).
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, field_validator, model_validator

from bookbot.dashboards import custom
from bookbot.dashboards.custom import PAGE_OPS, errors_of
from bookbot.edit import core
from bookbot.edit.core import BOOK_HELP, COMMIT_HELP, DRY_HELP, ROOT_HELP, Ledger, Plan, WriteOut
from bookbot.ops import OpError, op

FILE_NAME = "dashboard-prefs.yaml"
VERSION = 1
MAX_BYTES = 256 * 1024  # As UTF-8, with the header: a bigger text is no file of preferences, and no save makes one.
COLORS = ("blue", "orange", "green", "red", "teal", "yellow", "purple", "pink", "brown", "gray")
OTHER_ID, OTHER_NAME = "everything-else", "Everything else"  # The group of each category that no group names.
HOME = "overview"
UNTRACKED_NAME = "Cash, not tracked"  # The category of cash that nobody remembers, when the file gives it no name.
ID = custom.SLUG
TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
# Refused in a name: HTML, a color value, CSS. A name is text, and no text of this file is ever markup or a style.
MARKUP = re.compile(r"[<>]|&(?:#\d+|#x[0-9a-f]+|[a-z]+[0-9]*);|javascript:", re.I)
HEX = re.compile(r"^\s*#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})\s*;?\s*$", re.I)
CSS = re.compile(r"^\s*@[a-z-]|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix|url|var|calc|expression|"
                 r"(?:linear|radial|conic)-gradient)\s*\(|[{};]|!important|/\*|\\[0-9a-f]|\bstyle\s*=", re.I)
# A CSS declaration, "margin: 0px". These names are of CSS only: refused with any value. In a family (a name that ends
# with "-*") each longer name counts too.
CSS_NAMES = """
    --* -webkit-* -moz-* -ms-* -o-* accent-color align-content align-items align-self animation animation-* aspect-ratio
    backdrop-filter backface-visibility background background-* behavior block-size border border-* box-decoration-break
    box-shadow box-sizing break-after break-before break-inside caption-side caret-color clip-path clip-rule color
    color-* column-count column-fill column-gap column-rule column-rule-* column-span column-width contain-* content-*
    counter-increment counter-reset counter-set cursor display dominant-baseline empty-cells fill-opacity fill-rule
    flex-basis flex-direction flex-flow flex-grow flex-shrink flex-wrap float flood-color flood-opacity font font-*
    grid-area grid-auto-* grid-column grid-column-* grid-row grid-row-* grid-template grid-template-* hyphens
    image-orientation image-rendering inline-size inset-* isolation justify-content justify-items justify-self
    letter-spacing line-break line-clamp line-height list-style list-style-* margin margin-* mask-* max-block-size
    max-height max-inline-size max-width min-block-size min-height min-inline-size min-width mix-blend-mode object-fit
    object-position offset-* opacity outline outline-* overflow overflow-* overscroll-* padding padding-*
    page-break-* paint-order perspective-origin place-content place-items place-self pointer-events position
    print-color-adjust row-gap ruby-* scroll-* scrollbar-* shape-* stop-color stop-opacity stroke-* tab-size
    table-layout text-align text-align-last text-anchor text-combine-upright text-decoration text-decoration-*
    text-emphasis text-emphasis-* text-indent text-justify text-orientation text-overflow text-rendering text-shadow
    text-size-adjust text-transform text-underline-* text-wrap text-wrap-* touch-action transform transform-*
    transition transition-* unicode-bidi user-select vertical-align view-transition-* visibility white-space
    white-space-* will-change word-break word-spacing word-wrap writing-mode z-index""".split()
COLOR_NAMES = """
    aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown
    burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan
    darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred
    darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink
    deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold
    goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki lavender lavenderblush
    lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen lightgrey
    lightpink lightsalmon lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue lightyellow
    lime limegreen linen magenta maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen
    mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin
    navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen paleturquoise
    palevioletred papayawhip peachpuff peru pink plum powderblue purple rebeccapurple red rosybrown royalblue
    saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue slategray slategrey snow
    springgreen steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen""".split()
# And these are also words of a person ("Top: shirts"): refused when all that follows is what CSS would take. The words
# that CSS takes for each one, besides the ones that it takes everywhere (CSS_VALUE).
_SIDES = "left right top bottom center"
_BOXES = "border-box padding-box content-box margin-box fill-box stroke-box view-box"
CSS_WORDS = {name: words.split() for names, words in {
    "all": "",
    "appearance": "button checkbox listbox menulist menulist-button meter progress-bar push-button radio searchfield "
                  "slider-horizontal square-button textarea textfield",
    "bottom height inset left right top width": "stretch",
    "clear": "left right both inline-start inline-end",
    "clip": "",
    "columns": "",
    "contain": "strict content size inline-size layout style paint",
    "container": "size inline-size scroll-state",
    "content": "open-quote close-quote no-open-quote no-close-quote",
    "direction": "ltr rtl",
    "fill stroke": "context-fill context-stroke currentcolor",
    "filter": "",
    "flex": "content",
    "gap": "",
    "grid": "auto-flow dense subgrid masonry",
    "mask": f"alpha luminance match-source add subtract intersect exclude no-clip no-repeat repeat repeat-x repeat-y "
            f"round space cover contain {_BOXES} {_SIDES}",
    "offset": "reverse",
    "order orphans perspective widows zoom": "reset",
    "page": "",
    "quotes": "",
    "resize": "horizontal vertical both block inline",
    "rotate scale translate": "x y z",
    "size": "a3 a4 a5 b4 b5 jis-b4 jis-b5 letter legal ledger landscape portrait",
}.items() for name in names.split()}
CSS_WORDS["fill"] += COLOR_NAMES
CSS_WORDS["stroke"] += COLOR_NAMES
CSS_UNIT = "px|r?em|r?ex|r?ch|r?lh|r?ic|r?cap|[sld]?v(?:w|h|i|b|min|max)|cq(?:w|h|i|b|min|max)|fr|deg|grad|rad|turn"
CSS_COLOR = r"#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})(?![\w-])"
CSS_CALL = r"[a-z-]+\("  # A function: its name and the bracket touch, as in "blur(4px)", not as in "lunch (work)".
CSS_CALLS = (r"(?:attr|blur|brightness|circle|clamp|contrast|counters?|cubic-bezier|drop-shadow|element|ellipse|env|"
             r"fit-content|grayscale|hue-rotate|image(?:-set)?|inset|invert|matrix(?:3d)?|max|min|minmax|opacity|path|"
             r"perspective|polygon|ray|rect|repeat|rotate(?:3d|[xyz])?|saturate|scale(?:3d|[xyz])?|sepia|skew[xy]?|"
             r"steps|symbols|translate(?:3d|[xyz])?|xywh)\(")
CSS_VALUE = (rf"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:%|[a-z]{{1,5}})?|{CSS_COLOR}|\"[^\"]*\"|'[^']*'|absolute|auto|baseline|"
             r"block|both|center|contain|contents|cover|dashed|dotted|fit-content|fixed|flex|grid|hidden|inherit|"
             r"initial|inline|inline-block|inline-flex|left|ltr|max-content|min-content|none|normal|relative|revert|"
             r"revert-layer|right|rtl|solid|static|sticky|stretch|transparent|unset|visible|wrap")


def _declarations() -> re.Pattern[str]:
    """A CSS declaration in a text: one of CSS_NAMES with any value; one of CSS_WORDS with a value of CSS to the end of
    the text, or with a function; and any name with a color, a size of CSS or a function of CSS after it."""
    names = "|".join(re.escape(n).replace(r"\*", "[a-z0-9-]+") for n in CSS_NAMES)
    ways = [rf"(?:{names})\s*:"]
    for name, words in CSS_WORDS.items():
        one = rf"(?:{'|'.join([CSS_VALUE, *map(re.escape, words)])})"
        ways.append(rf"{name}\s*:\s*(?:{one}(?:(?:\s*[,/]\s*|\s+){one})*\s*$|.*?(?<![\w-]){CSS_CALL})")
    ways.append(rf"[a-z][a-z-]*\s*:.*?(?:{CSS_COLOR}|(?<![\w.-])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:{CSS_UNIT})(?![\w-])|"
                rf"(?<![\w-]){CSS_CALLS})")
    return re.compile(rf"(?<![\w-])(?:{'|'.join(ways)})", re.I)


DECLARATION = _declarations()
HEADER = ("# How the dashboards of this book look: names, groups, the first page. Settings only, no code. See\n"
          "# docs/dashboards.md of bookbot. A save of bookbot writes this file in a fixed form, so a comment here\n"
          "# does not stay.\n")
UNREADABLE = (f"Your settings file ({FILE_NAME}) could not be read, so the standard settings are in use. bookbot did "
              "not change the file.")
NEWER = (f"Your settings file ({FILE_NAME}) comes from a newer version of bookbot, so the standard settings are in "
         "use. bookbot did not change the file.")


def text_field(value, what: str, limit: int = 60, required: bool = True) -> str:
    """A name of the preferences: one line of visible text (as the title of a custom page), with no HTML, no CSS and
    no color value. ValueError with no copy of the text."""
    if value is None:  # A key with nothing after it. A name that is not there is a key that is not there.
        raise ValueError(f"the {what} must be text")
    text = custom._text(value, what, limit, required)
    # NFKC: a wide letter, colon or bracket is checked as the plain one that it looks like. The text stays as it is.
    for seen in {text, unicodedata.normalize("NFKC", text)}:
        if MARKUP.search(seen):
            raise ValueError(f"the {what} may not hold HTML")
        if HEX.match(seen) or CSS.search(seen) or DECLARATION.search(seen):
            raise ValueError(f"the {what} may not hold a color value or CSS")
    return text


def account_field(value, roots: tuple[str, ...], what: str) -> str:
    if not isinstance(value, str) or not core.ACCOUNT.fullmatch(value) or not value.startswith(roots):
        raise ValueError(f"the {what} must be a full account name under {' or '.join(r.rstrip(':') for r in roots)}")
    return value


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


class View(_Part):
    home: str = HOME  # The id of a page. An unknown one gives Overview (home_page).
    simple: StrictBool = True
    spending_includes_taxes: StrictBool = True

    @field_validator("home", mode="before")
    @classmethod
    def _home(cls, v):
        if not isinstance(v, str) or not ID.fullmatch(v):
            raise ValueError("home is the id of a page: lowercase letters, digits and '-'")
        return v


class AccountPref(_Part):
    account: str
    name: str = ""
    order: int | None = Field(None, ge=0, le=9999, strict=True)
    hidden: StrictBool = False

    @field_validator("account", mode="before")
    @classmethod
    def _account(cls, v):
        return account_field(v, ("Assets:", "Liabilities:"), "account")

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        return text_field(v, "account name", required=False)


class CategoryPref(_Part):
    account: str
    name: str = ""
    group: str = ""

    @field_validator("account", mode="before")
    @classmethod
    def _account(cls, v):
        return account_field(v, ("Expenses:", "Income:"), "category")

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        return text_field(v, "category name", required=False)

    @field_validator("group", mode="before")
    @classmethod
    def _group(cls, v):
        if not isinstance(v, str) or (v and not ID.fullmatch(v)):
            raise ValueError("a group is the id of a group: lowercase letters, digits and '-'")
        return v


class GroupPref(_Part):
    id: str
    name: str
    color: str = "gray"

    @field_validator("id", mode="before")
    @classmethod
    def _id(cls, v):
        if not isinstance(v, str) or not ID.fullmatch(v):
            raise ValueError("a group id is 1 to 41 lowercase letters, digits and '-'")
        return v

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        return text_field(v, "group name")

    @field_validator("color", mode="before")
    @classmethod
    def _color(cls, v):
        if v not in COLORS:
            raise ValueError(f"a color is one of {', '.join(COLORS)}")
        return v


class CashPref(_Part):
    account: str = core.CASH
    untracked: str = "Expenses:Cash:Untracked"

    @field_validator("account", mode="before")
    @classmethod
    def _account(cls, v):
        return account_field(v, ("Assets:",), "cash account")

    @field_validator("untracked", mode="before")
    @classmethod
    def _untracked(cls, v):
        return account_field(v, ("Expenses:",), "category of untracked cash")


class Automation(_Part):
    morning_check: StrictBool = False  # Off until the person turns it on: nothing is fetched with nobody there.
    time: str = "07:00"
    update_check: StrictBool = False  # Ask once a day whether there is a new version of bookbot.

    @field_validator("time", mode="before")
    @classmethod
    def _time(cls, v):
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 24 * 60:
            v = f"{v // 60:02d}:{v % 60:02d}"  # YAML 1.1 reads 10:30 with no quotes as a number of base 60.
        if not isinstance(v, str) or not TIME.fullmatch(v):
            raise ValueError('time is a time of day such as "07:00"')
        return v


def _once(values: list[str], what: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{what} is in the list two times")


class Prefs(_Part):
    """The preferences in use: every key of the closed schema, with its default."""

    version: int = VERSION
    view: View = Field(default_factory=View)
    accounts: list[AccountPref] = Field(default_factory=list, max_length=500)
    categories: list[CategoryPref] = Field(default_factory=list, max_length=500)
    groups: list[GroupPref] = Field(default_factory=list, max_length=40)
    mixed_stores: list[str] = Field(default_factory=list, max_length=200)
    cash: CashPref = Field(default_factory=CashPref)
    automation: Automation = Field(default_factory=Automation)

    @field_validator("mixed_stores", mode="before")
    @classmethod
    def _stores(cls, v):
        if not isinstance(v, list):
            raise ValueError("mixed_stores is a list of store names")
        return [text_field(x, "store name", 80) for x in v]

    @model_validator(mode="after")
    def _unique(self):
        _once([a.account for a in self.accounts], "an account")
        _once([c.account for c in self.categories], "a category")
        _once([g.id for g in self.groups], "a group")
        return self


SECTIONS: dict[str, type[_Part]] = {"view": View, "cash": CashPref, "automation": Automation}
LISTS: dict[str, tuple[type[_Part], str]] = {"accounts": (AccountPref, "account"),
                                             "categories": (CategoryPref, "account"), "groups": (GroupPref, "id")}


def _known(raw: dict) -> dict:
    """The keys of the file that this version knows. A value of a wrong type stays, also an empty one (`view:` with
    nothing after it), so that the check refuses it."""
    out: dict[str, Any] = {k: v for k, v in raw.items() if k in Prefs.model_fields}
    for name, model in SECTIONS.items():
        if isinstance(out.get(name), dict):
            out[name] = {k: v for k, v in out[name].items() if k in model.model_fields}
    for name, (model, _) in LISTS.items():
        if isinstance(out.get(name), list):
            out[name] = [{k: v for k, v in item.items() if k in model.model_fields} if isinstance(item, dict) else item
                         for item in out[name]]
    return out


@dataclass(frozen=True)
class Loaded:
    prefs: Prefs
    state: str = "ok"  # ok, missing, corrupt or newer.
    warning: str = ""  # For a banner. It holds no text of the file and no path.
    raw: dict = field(default_factory=dict)  # The file as it is, with the keys that this version does not know.

    @property
    def saveable(self) -> bool:
        """False: the file is there and bookbot could not use it, so no save may write over it."""
        return self.state in ("ok", "missing")


class _Loader(yaml.SafeLoader):
    """The safe loader of YAML, which also refuses a key that is two times in one map, at any depth. YAML itself takes
    the last one and says nothing, so a part of the file would be lost at the next save."""

    def compose_mapping_node(self, anchor):
        node = super().compose_mapping_node(anchor)
        seen = set()
        for key, _ in node.value:
            merge = not isinstance(key, yaml.ScalarNode) or key.tag == "tag:yaml.org,2002:merge"
            what = (key.tag, str(key.value)) if merge else self.construct_object(key)
            if what in seen:
                raise yaml.constructor.ConstructorError(None, None, "a key is in a map two times", key.start_mark)
            seen.add(what)
        return node


def _data(text: str) -> Any:
    """The data of a YAML text. A text with nothing in it, or with comments only, is an empty map. A text that says
    `null` is no map: it gives None."""
    loader = _Loader(text)
    try:
        node = loader.get_single_node()
        return {} if node is None else loader.construct_document(node)
    finally:
        loader.dispose()


def too_big(text: str) -> bool:
    """The one limit of a load and of a save: the bytes of the whole file text."""
    return len(text.encode("utf-8")) > MAX_BYTES


def parse(text: str) -> Loaded:
    """The preferences in a file text. It never raises: a text that is not usable gives the defaults and a warning."""
    try:
        if too_big(text):
            return Loaded(Prefs(), "corrupt", UNREADABLE)
        raw = _data(text)
        if not isinstance(raw, dict):
            return Loaded(Prefs(), "corrupt", UNREADABLE)
        version = raw.get("version", VERSION)
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            return Loaded(Prefs(), "corrupt", UNREADABLE)
        if version > VERSION:
            return Loaded(Prefs(), "newer", NEWER)
        return Loaded(Prefs.model_validate(_known(raw)), raw=raw)
    except (yaml.YAMLError, ValidationError, ValueError, TypeError, RecursionError):
        return Loaded(Prefs(), "corrupt", UNREADABLE)


def load(path: Path, root: Path) -> Loaded:
    """The preferences in the file at path. No file: the defaults. A link out of the repo is not read."""
    try:
        if not path.exists() and not path.is_symlink():
            return Loaded(Prefs(), "missing")
        if not path.resolve().is_relative_to(Path(root).resolve()) or path.stat().st_size > MAX_BYTES:
            return Loaded(Prefs(), "corrupt", UNREADABLE)
        return parse(path.read_text(encoding="utf-8").removeprefix("\ufeff"))  # Some editors write a BOM first.
    except (OSError, ValueError, RuntimeError):
        return Loaded(Prefs(), "corrupt", UNREADABLE)


def prefs_file(ledger: Ledger) -> Path:
    """dashboard-prefs.yaml next to the dashboards.tsx of the book (next to its main file when that place is odd)."""
    try:
        return custom.dashboards_file(ledger)[0].parent / FILE_NAME
    except OpError:
        return ledger.book.main_path.parent / FILE_NAME


def of_ledger(ledger: Ledger) -> Loaded:
    return load(prefs_file(ledger), ledger.root)


# What the pages show


def home_page(prefs: Prefs, pages: list[custom.CustomPage]) -> tuple[str, str]:
    """(id, name) of the first page: view.home when it is a page of the book, else Overview. A page that has another
    name now is found by its old id too."""
    known = {p[0]: p[1] for p in custom.STARTER} | {p.id: p.name for p in pages}
    home = custom.RENAMED.get(prefs.view.home, prefs.view.home)
    return (home, known[home]) if home in known else (HOME, known[HOME])


# Two words that people write as one in the name of an account: "CreditCard", "CarLoans". Only before one of these
# words: "PayPal" and "McDonald" stay one word.
JOINED = re.compile(r"(?<=[a-z])(?=(?:Card|Loan|Account|Savings|Checking|Fund|Insurance|Payment)s?$)")


def plain_name(account: str) -> str:
    """The last part of an account in plain words: "Expenses:Home-Supplies" is "Home supplies", and
    "Liabilities:CreditCard" is "Credit card"."""
    first, *rest = [w for part in account.rsplit(":", 1)[-1].split("-") for w in JOINED.split(part)]
    return " ".join([first, *(w if w.isupper() or not w.isalpha() else w.lower() for w in rest if w)])


def full_name(account: str) -> str:
    """The whole account in plain words: "Expenses:Car:Fuel" is "Expenses > Car > Fuel"."""
    return " > ".join(plain_name(part) for part in account.split(":"))


def given_names(prefs: Prefs) -> dict[str, str]:
    """account -> its name, for each account that the preferences name, and for the category of untracked cash."""
    given = {prefs.cash.untracked: UNTRACKED_NAME}
    given |= {a.account: a.name for a in prefs.accounts if a.name}
    return given | {c.account: c.name for c in prefs.categories if c.name}


def display_names(accounts: list[str], prefs: Prefs) -> dict[str, str]:
    """account -> the name to show: the one of the preferences (given_names), else its last part in plain words. Two
    accounts that would show the same name get the part above it: "Fuel (Car)"."""
    given = given_names(prefs)
    names = {a: given.get(a) or plain_name(a) for a in accounts}
    seen = Counter(names.values())
    return {a: n if a in given or seen[n] == 1 or a.count(":") < 2 else f"{n} ({plain_name(a.rsplit(':', 1)[0])})"
            for a, n in names.items()}


def groups_of(prefs: Prefs) -> list[dict]:
    """The groups in their order, with "Everything else" at the end when the file does not name it."""
    groups = [g.model_dump() for g in prefs.groups]
    if OTHER_ID not in {g["id"] for g in groups}:
        groups.append({"id": OTHER_ID, "name": OTHER_NAME, "color": "gray"})
    return groups


def categories_of(accounts: list[str], prefs: Prefs) -> list[dict]:
    """Each category with its name to show and its group. One that no group names is in "Everything else"."""
    ids = {g["id"] for g in groups_of(prefs)}
    group = {c.account: c.group for c in prefs.categories if c.group in ids}
    names = display_names(accounts, prefs)
    return [{"account": a, "name": names[a], "group": group.get(a, OTHER_ID)} for a in accounts]


# prefs.save


class SaveIn(BaseModel):
    """The parts to change. A part that is not given stays as it is; in view, cash and automation, so does a key."""

    model_config = ConfigDict(extra="forbid")
    book: str = Field("", description=BOOK_HELP)
    view: View | None = None
    accounts: list[AccountPref] | None = Field(None, max_length=500)
    categories: list[CategoryPref] | None = Field(None, max_length=500)
    groups: list[GroupPref] | None = Field(None, max_length=40)
    mixed_stores: list[str] | None = Field(None, max_length=200)
    cash: CashPref | None = None
    automation: Automation | None = None
    commit: bool = Field(False, description=COMMIT_HELP)
    dry_run: bool = Field(True, description=DRY_HELP)
    root: str | None = Field(None, description=ROOT_HELP)


class SaveOut(WriteOut):
    sentences: list[str] = Field(default_factory=list)


def merged(raw: dict, inp: SaveIn) -> dict:
    """The data of the new file: the old data with the given parts in it. Keys that this version does not know stay,
    also in an item of a list (found by its account or its id)."""
    out = copy.deepcopy(raw)
    out = {"version": VERSION, **{k: v for k, v in out.items() if k != "version"}}
    for name, section in SECTIONS.items():
        given = getattr(inp, name)
        if given is not None:
            old: Any = out.get(name)
            out[name] = {**(old if isinstance(old, dict) else {}),
                         **given.model_dump(include=given.model_fields_set & set(section.model_fields))}
    for name, (model, key) in LISTS.items():
        items = getattr(inp, name)
        if items is not None:
            old_items = {i.get(key): i for i in out.get(name) or [] if isinstance(i, dict)}
            unknown = {i: {k: v for k, v in item.items() if k not in model.model_fields}
                       for i, item in old_items.items()}
            out[name] = [{**unknown.get(getattr(i, key), {}), key: getattr(i, key),
                          **i.model_dump(exclude_defaults=True)} for i in items]
    if inp.mixed_stores is not None:
        out["mixed_stores"] = list(inp.mixed_stores)
    return out


def render(data: dict) -> str:
    return HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100, default_flow_style=False)


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _changes(old: Prefs, new: Prefs, pages: list[custom.CustomPage]) -> list[str]:
    """What a save changes, in plain sentences."""
    out = []
    if old.view.home != new.view.home:
        out.append(f"The first page will be {home_page(new, pages)[1]}.")
    if old.view.simple != new.view.simple:
        out.append("The pages will show " + ("the simple view." if new.view.simple else "all details."))
    if old.view.spending_includes_taxes != new.view.spending_includes_taxes:
        out.append("Spending will " + ("include" if new.view.spending_includes_taxes else "leave out") + " taxes.")
    if old.accounts != new.accounts:
        hidden = sum(a.hidden for a in new.accounts)
        out.append(f"The names and the order of your accounts will change ({hidden} hidden).")
    if old.categories != new.categories:
        out.append("The names and the groups of your categories will change.")
    if old.groups != new.groups:
        out.append(f"You will have {_count(len(groups_of(new)), 'group', 'groups')}: "
                   f"{', '.join(g['name'] for g in groups_of(new))}.")
    if old.mixed_stores != new.mixed_stores:
        out.append("bookbot will suggest no category for " + (
            f"{_count(len(new.mixed_stores), 'store', 'stores')}: {', '.join(new.mixed_stores)}." if new.mixed_stores
            else "no store: it will suggest one for each store that it knows."))
    if old.cash != new.cash:
        out.append(f"Cash in your wallet will be in {full_name(new.cash.account)}. Cash that you do not remember will "
                   f"go to {full_name(new.cash.untracked)}.")
    if old.automation != new.automation:
        now, then = old.automation, new.automation
        if (now.morning_check, now.time) != (then.morning_check, then.time):
            out.append(f"The morning bank check will be on, at {then.time}." if then.morning_check else
                       "The morning bank check will be off.")
        if now.update_check != then.update_check:
            out.append("bookbot will ask once a day whether there is a new version. It sends nothing about you."
                       if then.update_check else "bookbot will not look for a new version on its own.")
    return out


def _save_plan(ledger: Ledger, inp: SaveIn) -> Plan:
    path = prefs_file(ledger)
    rel = core.rel_path(ledger.root, path)
    if path.is_symlink() or any(part.startswith(".") for part in Path(rel).parts):
        raise OpError("the preferences file is a link or a hidden file: refused")
    now = load(path, ledger.root)
    if not now.saveable:
        raise OpError("the preferences file cannot be read, so a save does not write over it. Nothing was written")
    data = merged(now.raw, inp)
    try:
        new = Prefs.model_validate(_known(data))
    except ValidationError as e:
        raise OpError(f"the preferences cannot be saved: {errors_of(e)}") from None
    ids = {g["id"] for g in groups_of(new)}
    if inp.categories is not None or inp.groups is not None:
        lost = sorted({c.group for c in new.categories if c.group and c.group not in ids})
        if lost:
            raise OpError(f"the preferences cannot be saved: a category is in a group that is not there "
                          f"({', '.join(lost[:5])})")
    if new == now.prefs and now.state == "ok":
        raise OpError("nothing to change: the preferences are saved as they are already")
    text = render(data)
    if too_big(text):
        raise OpError("the preferences would be too big for their file. Nothing was written")
    try:
        spec = custom.load_spec(path.parent / custom.FILE_NAME, ledger.root)
    except OpError:
        spec = custom.CustomDashboards()
    sentences = _changes(now.prefs, new, spec.pages) or ["Your settings will be saved."]

    def validate() -> list[str]:
        back = parse(text)
        return [] if back.state == "ok" and back.prefs == new else [f"the new {FILE_NAME} does not read back"]

    return Plan(changes={path: text}, head=f"save the settings of the dashboards in {rel}",
                done=f"saved the settings of the dashboards in {rel}", previews=list(sentences),
                message="bookbot prefs.save: the settings of the dashboards\n\n" + "\n".join(sentences),
                extra={"sentences": sentences}, validate=validate)


@op("prefs.save", SaveIn, SaveOut, writes=True, confirm="SETTINGS", surfaces=("api",), registry=PAGE_OPS)
def prefs_save(inp: SaveIn) -> dict:
    """Save preferences of the dashboards in dashboard-prefs.yaml. It changes no entry of the books."""
    return core.run_plan(inp, "prefs.save", lambda ledger: _save_plan(ledger, inp))
