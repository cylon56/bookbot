"""simplefin.connect: the accounts of a bank in the books, in one save, with no text of the bank as a key, a path or an
option. `Bank` is a SimpleFIN server that is made up: the tests of the jobs and of the morning check use it too."""

import base64
import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from bookbot.connectors import connect, secrets, simplefin
from bookbot.connectors.connect import ConnectIn
from bookbot.connectors.ops import simplefin_connect
from bookbot.connectors.simplefin import HttpRequest, HttpResponse, SimpleFINError, account_key
from bookbot.ops import OpError
from bookbot.starter import init

HOST = "beta-bridge.simplefin.org"
CLAIM = f"https://{HOST}/simplefin/claim/TOKEN-SECRET-0042"
TOKEN = base64.b64encode(CLAIM.encode()).decode()
USER, PASSWORD = "user-secret-17", "password-secret-99"
ACCESS = f"https://{USER}:{PASSWORD}@{HOST}/simplefin"
SECRETS = (TOKEN, CLAIM, "TOKEN-SECRET-0042", ACCESS, USER, PASSWORD,
           base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode())
BLOCK = b"error code: 1010"
CHECKING, CARD, OLD_AGE = "ACT-1", "ACT-2", "ACT-3"


def noon(day: dt.date) -> int:
    return int(dt.datetime.combine(day, dt.time(12)).astimezone().timestamp())


class Bank:
    """A SimpleFIN server. It counts what it is asked, and it can fail in each way."""

    def __init__(self) -> None:
        self.asked: list[HttpRequest] = []
        self.fails = ""  # blocked, refused, lapsed, timeout, broken, echo, header, user.
        self.names = {CHECKING: "Everyday Checking", CARD: "Rewards Visa", OLD_AGE: "Roth IRA"}
        self.balances = {CHECKING: "1500.00", CARD: "-80.25", OLD_AGE: "90000.00"}
        today = dt.date.today()
        self.lines = [(CHECKING, "T-1", today - dt.timedelta(days=20), "-12.50", "CORNER SHOP"),
                      (CHECKING, "T-2", today - dt.timedelta(days=9), "700.00", "PAYROLL"),
                      (CARD, "T-3", today - dt.timedelta(days=5), "-80.25", "GARDEN CENTER")]
        self.currency = "USD"

    @property
    def fetches(self) -> int:
        return sum(1 for r in self.asked if r.method == "GET")

    def add(self, line: str, day: dt.date, amount: str, name: str, account: str = CHECKING) -> None:
        """A new line at the bank, and the balance after it."""
        from decimal import Decimal

        self.lines.append((account, line, day, amount, name))
        self.balances[account] = str(Decimal(self.balances[account]) + Decimal(amount))

    def __call__(self, req: HttpRequest) -> HttpResponse:
        self.asked.append(req)
        if self.fails == "timeout":
            raise SimpleFINError(f"the request to {HOST} failed: TimeoutError")
        if self.fails == "crash":
            raise RuntimeError(f"a fault that names {ACCESS} and {CLAIM}")
        if self.fails == "blocked":
            return HttpResponse(403, BLOCK)
        if self.fails == "refused":
            return HttpResponse(403, b"Forbidden")
        if self.fails == "lapsed":
            return HttpResponse(402, b"")
        if req.method == "POST":
            return HttpResponse(200, ACCESS.encode())
        if self.fails == "header":  # The access in the form that the request had it.
            return HttpResponse(200, json.dumps({"accounts": [], "errors": [f"bad {req.headers}"]}).encode())
        if self.fails == "user":  # Only the first half of it.
            return HttpResponse(200, json.dumps({"accounts": [], "errors": [f"no such user {USER}"]}).encode())
        if self.fails == "broken":
            return HttpResponse(200, b"<html>not this</html>")
        day = int(re.search(r"start-date=(\d+)", req.url).group(1))
        until = int(m.group(1)) if (m := re.search(r"end-date=(\d+)", req.url)) else None
        accounts = [{"id": ref, "name": name, "conn_id": "CON-1", "currency": self.currency,
                     "balance": self.balances[ref], "balance-date": noon(dt.date.today()),
                     "transactions": [{"id": line, "posted": noon(when), "amount": amount, "description": text,
                                       "payee": text} for owner, line, when, amount, text in self.lines
                                      if owner == ref and noon(when) >= day and (until is None or noon(when) < until)]}
                    for ref, name in self.names.items()]
        errors = [{"code": "gen", "msg": f"see {ACCESS}"}] if self.fails == "echo" else []
        return HttpResponse(200, json.dumps({"errlist": errors, "accounts": accounts, "connections": [
            {"conn_id": "CON-1", "name": "First Example Bank"}]}).encode())


class Keyring(dict):
    """The keyring of the system."""

    broken = False

    def store(self, ref: str, value: str, **_) -> None:
        if self.broken:
            raise secrets.SecretError(f"no place for {value}")
        self[ref] = value

    def resolve(self, ref: str, **_) -> str:
        if self.broken or ref not in self:
            raise secrets.SecretError(f"no secret {ref}")
        return self[ref]


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def new_home(folder: Path) -> None:
    assert init(folder, household=True, year=dt.date.today().year)["ok"]
    git(folder, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("core.autocrlf", "false")):
        git(folder, "config", key, value)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "start")


def make_home(folder: Path) -> Path:
    """A new household in tmp_path / "home": a copy of the one that is made one time in a run of pytest, as in
    test_household_wsgi.make_books."""
    template = folder.parents[1] / "template-home"
    done = template.with_name("template-home.done")
    if not done.exists():
        new_home(template)
        done.touch()
    shutil.copytree(template, folder, symlinks=True)
    assert git(folder, "status", "--porcelain") == ""
    return folder


def plug_in(monkeypatch) -> tuple[Bank, Keyring]:
    """The made-up server and keyring in the place of the network and the keyring of the system."""
    bank, ring = Bank(), Keyring()
    monkeypatch.setattr(simplefin, "urllib_http", bank)
    monkeypatch.setattr(secrets, "store", ring.store)
    monkeypatch.setattr(secrets, "resolve", ring.resolve)
    return bank, ring


@pytest.fixture
def world(tmp_path, monkeypatch):
    bank, ring = plug_in(monkeypatch)
    root = make_home(tmp_path / "home")
    ring[connect.SECRET] = ACCESS
    return root, bank, ring


def ask(root: Path) -> None:
    connect.fetch(root, root / ".ingest", "bank", connect.SECRET, simplefin.Options(out="x.beancount"))


def offers(root: Path) -> dict[str, connect.Offer]:
    from bookbot.config import load_books
    from bookbot.edit import core

    snap = connect.last_answer(root / ".ingest", "bank")
    assert snap is not None
    return {o.name: o for o in connect.offers(core.load_ledger(load_books(root), ""), snap)}


def rows(root: Path, **names: str) -> list[dict]:
    return [{"ref": o.ref, "kind": o.kind, "name": names.get(o.kind, ""), "account": o.account, "balance": o.balance}
            for o in offers(root).values() if o.wanted]


def do(root: Path, accounts: list[dict], **more) -> dict:
    return simplefin_connect(ConnectIn(accounts=accounts, root=str(root), **{"dry_run": False, **more}))


def test_the_accounts_of_the_bank_with_a_proposal_for_each(world):
    root, bank, _ = world
    ask(root)
    got = offers(root)
    assert bank.fetches == 1 and list(got) == ["Everyday Checking", "Rewards Visa", "Roth IRA"]
    checking, card, old_age = got.values()
    # The balance of the bank less the lines since the first day.
    assert (checking.kind, checking.account, checking.balance, checking.wanted) == (
        "checking", "Assets:Bank:Checking", "812.50", True)
    assert (card.kind, card.account, card.balance) == ("card", "Liabilities:CreditCard", "0.00")
    assert not old_age.wanted and checking.ref == account_key(CHECKING) and CHECKING not in checking.ref


def test_one_commit_has_the_step_the_accounts_the_balances_and_the_names(world):
    root, bank, _ = world
    ask(root)
    before = git(root, "rev-list", "--count", "HEAD")
    dry = do(root, rows(root, checking="Our money"), dry_run=True)
    assert dry["ok"] and not dry["written"] and git(root, "status", "--porcelain") == ""
    out = do(root, rows(root, checking="Our money"))
    assert out["ok"] and out["written"] and out["committed"], out
    assert int(git(root, "rev-list", "--count", "HEAD")) == int(before) + 1 and git(root, "status", "--porcelain") == ""
    assert out["sentences"] == dry["sentences"] and "Our money" in out["sentences"][0]
    # The pages name an account as a person does. The preview of a command has its place in the books too.
    assert "its lines go to the account Checking in your books." in dry["sentences"][0]
    assert "its lines go to Assets > Bank > Checking" in dry["previews"][0] and not any(
        " > " in s for s in dry["sentences"])
    first = dt.date.today() - dt.timedelta(days=connect.WINDOW)
    changed = set(git(root, "show", "--name-only", "--format=", "HEAD").split())
    assert changed == {"sources.yaml", "books/personal/rules/mappings.yaml", "books/personal/dashboard-prefs.yaml",
                       f"books/personal/years/{first.year}.beancount"}
    data = yaml.safe_load((root / "sources.yaml").read_text(encoding="utf-8"))
    [step], [source] = data["steps"], data["sources"]
    assert (step["id"], step["connector"], step["secret"], step["schedule"]) == (
        "bank", "simplefin", connect.SECRET, "daily") and source["id"] == "bank"
    entry = yaml.safe_load((root / "books/personal/rules/mappings.yaml").read_text(encoding="utf-8"))["steps"]["bank"]
    assert entry == {"accounts": {account_key(CHECKING): "Assets:Bank:Checking",
                                  account_key(CARD): "Liabilities:CreditCard"},
                     "ignore_accounts": [account_key(OLD_AGE)]}
    year = (root / f"books/personal/years/{first.year}.beancount").read_text(encoding="utf-8")
    assert f'{first} * "Starting balance"' in year and "812.50 USD" in year


def test_no_text_of_the_bank_is_a_key_a_path_or_an_option(world):
    root, bank, _ = world
    odd = 'x"}: {run: [sh]}\n- ../../evil #&a *a'
    bank.names = {odd: "../../etc/passwd: {run: [evil]}", "&anchor": "<script>alert(1)</script> card"}
    bank.balances = {odd: "10.00", "&anchor": "-5.00"}
    bank.lines = [(odd, "T-9", dt.date.today(), "-1.00", "SHOP")]
    ask(root)
    assert do(root, [{**r, "account": ""} for r in rows(root)])["written"]
    for name in ("sources.yaml", "books/personal/rules/mappings.yaml", "books/personal/dashboard-prefs.yaml",
                 "books/personal/accounts.beancount"):
        text = (root / name).read_text(encoding="utf-8")
        assert not any(w in text for w in ("evil", "passwd", "<script", "anchor", "First Example")), name
    entry = yaml.safe_load((root / "books/personal/rules/mappings.yaml").read_text(encoding="utf-8"))["steps"]["bank"]
    assert all(re.fullmatch(r"acct-[0-9a-f]{32}", k) for k in entry["accounts"])
    assert set(entry["accounts"].values()) == {"Assets:Bank:Checking-2", "Liabilities:CreditCard-2"}


@pytest.mark.parametrize("change, said", [
    ({"ref": "acct-" + "0" * 32}, "not in the last answer"), ({"account": "Assets:Cash"}, "not an open bank"),
    ({"account": "Expenses:Groceries"}, "not an open bank"), ({"account": "Assets:Nowhere"}, "not an open bank"),
    ({"balance": "a lot"}, "starting balance"), ({"name": "<b>x</b>"}, "no HTML"), ({"name": "color: red"}, "no HTML")])
def test_what_is_refused_writes_nothing(world, change, said):
    root, _, _ = world
    ask(root)
    first, *others = rows(root)
    with pytest.raises(OpError, match=said):
        do(root, [{**first, **change}, *others])
    assert git(root, "status", "--porcelain") == ""


def test_the_input_takes_no_other_key_and_no_other_form_of_a_ref():
    good = {"ref": "acct-" + "0" * 32}
    for bad in ({**good, "ref": "ACT-1"}, {**good, "ref": good["ref"] + "\n"}, {**good, "secret": "env:X"},
                {**good, "kind": "run"}, {**good, "path": "x"}):
        with pytest.raises(ValueError):
            ConnectIn(accounts=[bad])
    for more in ({"secret": "env:X"}, {"out": "x"}, {"name": "x"}):
        with pytest.raises(ValueError):
            ConnectIn(accounts=[good], **more)


def test_two_accounts_never_go_to_one_account_of_the_books(world):
    root, _, _ = world
    ask(root)
    both = [{**r, "account": "Assets:Bank:Savings"} for r in rows(root)]
    with pytest.raises(OpError, match="one account of the books"):
        do(root, both)


def test_an_account_with_lines_of_another_source_in_these_days_is_refused(world):
    root, _, _ = world
    ask(root)
    path = root / f"books/personal/years/{dt.date.today().year}.beancount"
    path.write_text(path.read_text(encoding="utf-8") + f'\n{dt.date.today()} * "Shop" ""\n  Expenses:Groceries  1.00 '
                    "USD\n  Assets:Bank:Checking\n", encoding="utf-8", newline="\n")
    git(root, "commit", "-qam", "a line")
    assert offers(root)["Everyday Checking"].account == ""  # It is not proposed any more.
    with pytest.raises(OpError, match="two times"):
        do(root, [{**rows(root)[0], "account": "Assets:Bank:Checking"}])


def test_a_later_account_goes_into_the_mappings_only(world):
    root, bank, _ = world
    ask(root)
    assert do(root, rows(root))["written"]
    bank.names["ACT-4"], bank.balances["ACT-4"] = "Holiday Savings", "300.00"
    connect.fetch(root, root / ".ingest", "bank", connect.SECRET, simplefin.Options(out="x.beancount"))
    with pytest.raises(OpError, match="connection already"):
        do(root, [{"ref": account_key("ACT-4"), "kind": "savings"}])
    with pytest.raises(OpError, match="connected already"):
        do(root, [{"ref": account_key(CHECKING), "kind": "checking"}], step="bank")
    sources = (root / "sources.yaml").read_bytes()
    out = do(root, [{"ref": account_key("ACT-4"), "kind": "savings", "account": "Assets:Bank:Savings",
                     "balance": "300.00"}], step="bank")
    assert out["written"] and (root / "sources.yaml").read_bytes() == sources and not out["warnings"]
    from bookbot.edit.history import UndoIn, changes_undo

    assert changes_undo(UndoIn(root=str(root), dry_run=False))["written"]  # sources.yaml is not in it.


def test_a_failure_leaves_every_file_as_it_was(world, monkeypatch):
    from bookbot.edit import core

    root, _, _ = world
    ask(root)
    head = git(root, "rev-parse", "HEAD")
    monkeypatch.setattr(core, "check_all_now", lambda books: ["personal load: no"])
    out = do(root, rows(root))
    assert not out["ok"] and not out["written"]
    assert git(root, "rev-parse", "HEAD") == head and git(root, "status", "--porcelain") == ""


# More than one book in the repo


OTHER_BOOK = {
    "id": "biz-bank", "name": "Biz bank", "connector": "simplefin", "secret": "keychain:biz-simplefin",
    "schedule": "daily", "feeds": ["biz-bank"], "writes": ["books/biz/imports/biz-bank-*.beancount"],
    "options": {"book": "biz", "out": "books/biz/imports/biz-bank-{year}.beancount",
                "mappings": "books/biz/rules/mappings.yaml"}}
MAPPED = "steps:\n  biz-bank:\n    accounts: {}\n"


def add_other_book(root: Path, options: dict | None = None, book: str = "biz", **step) -> None:
    """A second book, "biz", with a SimpleFIN connection that has a saved answer. options and step: other values."""
    from bookbot import config

    shutil.copytree(root / "books/personal", root / "books/biz")
    path = root / "books.yaml"
    [one] = re.findall(r"^  personal:\n(?:    .*\n)+", path.read_text(encoding="utf-8"), re.M)
    text = path.read_text(encoding="utf-8").replace(one, one + one.replace("personal", "biz"))
    path.write_text(text, encoding="utf-8", newline="\n")
    given = {k: v for k, v in {**OTHER_BOOK["options"], **(options or {})}.items() if v is not None}
    data = {"steps": [{**OTHER_BOOK, **step, "options": given}],
            "sources": [{"id": "biz-bank", "book": book, "files": [*OTHER_BOOK["writes"]]}]}
    (root / "sources.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")
    for name in ("biz", "personal"):
        (root / f"books/{name}/rules/mappings.yaml").write_text(MAPPED, encoding="utf-8", newline="\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "two books")
    config._load.cache_clear()  # A process reads books.yaml one time.
    connect.fetch(root, root / ".ingest", "biz-bank", connect.SECRET, simplefin.Options(out="x.beancount"))


NEW_ONE = [{"ref": account_key(CHECKING), "kind": "checking"}]
OURS = {"book": "personal", "out": "books/personal/imports/biz-bank-{year}.beancount",
        "mappings": "books/personal/rules/mappings.yaml"}
OUR_WRITES = {"writes": ["books/personal/imports/biz-bank-*.beancount"]}


@pytest.mark.parametrize("options, more", [
    ({}, {}), ({"book": None}, {}),  # All of it. With no `book`, the source says of which book it is.
    ({**OURS, "mappings": OTHER_BOOK["options"]["mappings"]}, OUR_WRITES),  # Only the file that this would change.
    ({**OURS, "out": OTHER_BOOK["options"]["out"]}, OUR_WRITES), ({**OURS, "book": "biz"}, OUR_WRITES),
    ({**OURS, "pending": "file", "pending_out": "books/biz/pending.beancount"}, OUR_WRITES), (OURS, {}),
    ({**OURS, "mappings": "mappings.yaml"}, OUR_WRITES)])  # In no folder of a book.
def test_a_connection_of_another_book_is_refused_and_no_file_changes(world, options, more):
    root, _, _ = world
    add_other_book(root, options, **more)
    head, before = git(root, "rev-parse", "HEAD"), (root / "books/biz/rules/mappings.yaml").read_bytes()
    for dry_run in (True, False):
        with pytest.raises(OpError, match="is not one of the book personal alone"):
            do(root, NEW_ONE, step="biz-bank", book="personal", dry_run=dry_run)
    assert (root / "books/biz/rules/mappings.yaml").read_bytes() == before == MAPPED.encode()
    assert git(root, "rev-parse", "HEAD") == head and git(root, "status", "--porcelain") == ""


def test_a_connection_gets_accounts_of_its_own_book(world):
    root, _, _ = world
    add_other_book(root)
    ours = (root / "books/personal/rules/mappings.yaml").read_bytes()
    out = do(root, NEW_ONE, step="biz-bank", book="biz")
    assert out["written"] and out["committed"]
    entry = yaml.safe_load((root / "books/biz/rules/mappings.yaml").read_text(encoding="utf-8"))["steps"]["biz-bank"]
    assert account_key(CHECKING) in entry["accounts"]
    assert (root / "books/personal/rules/mappings.yaml").read_bytes() == ours


def test_a_connection_of_the_open_book_beside_another_book(world):
    root, _, _ = world
    add_other_book(root, OURS, book="personal", **OUR_WRITES)
    assert do(root, NEW_ONE, step="biz-bank", book="personal")["written"]


# The command line


def test_a_real_write_on_the_command_line_needs_the_word(world, capsys, monkeypatch, tmp_path):
    from bookbot import ops, plugins

    root, _, _ = world
    ask(root)
    registry = plugins.current(root).registry
    head, given = git(root, "rev-parse", "HEAD"), {"accounts": rows(root)}

    def run(*words: str, **more) -> tuple[int, dict]:
        code = ops.cli(["simplefin.connect", "--root", str(root), "--json", json.dumps({**given, **more}), *words],
                       registry)
        return code, json.loads(capsys.readouterr().out)

    for words in ((), ("--confirm", "CONNECT"), ("--confirm", "no")):  # A dry run needs none.
        code, out = run(*words)
        assert (code, out["ok"], out["dry_run"]) == (0, True, True)
    for words in ((), ("--confirm", "connect"), ("--confirm", "BOOK"), ("--confirm", "")):
        code, out = run("--no-dry-run", *words)
        assert code == 2 and "add --confirm CONNECT to --no-dry-run" in out["error"], words
    code, out = run("--no-dry-run", confirm="CONNECT")  # The word is a flag: the input cannot hold it.
    assert code == 2 and "add --confirm CONNECT" in out["error"]
    assert run("--confirm", "CONNECT", dry_run=False)[0] == 2  # Nor can it take the place of --no-dry-run.
    assert run("--no-dry-run", "--confirm", "CONNECT", confirm="CONNECT")[0] == 2
    assert git(root, "rev-parse", "HEAD") == head and git(root, "status", "--porcelain") == ""
    path = tmp_path / "input.json"
    path.write_text(json.dumps(given), encoding="utf-8", newline="\n")
    with monkeypatch.context() as on:  # A person at a terminal reads the whole command.
        on.setattr(ops, "on_terminal", lambda: True)
        on.setattr(ops, "json_input", lambda texts, files: given)
        assert ops.cli(["simplefin.connect", "--root", str(root)], registry) == 0
        assert capsys.readouterr().out.splitlines()[-1].endswith("again with --no-dry-run --confirm CONNECT.")
    code = ops.cli(["simplefin.connect", "--root", str(root), "--json-file", str(path), "--no-dry-run", "--confirm",
                    "CONNECT"], registry)
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["written"] and out["committed"] and git(root, "rev-parse", "HEAD") != head


# The answer of the server


@pytest.mark.parametrize("part", ["user-secret-17", "user%2Dsecret%2D17", "password-secret-99", "password%2Dsecret-99"])
def test_an_answer_with_a_half_of_the_access_in_it_is_not_kept(part):
    from urllib.parse import unquote

    user, password = (part, "x" * 9) if part.startswith("user") else ("x" * 9, part)
    access = f"https://{user}:{password}@{HOST}/simplefin"
    for text in (part, unquote(part)):
        assert connect._echoes(json.dumps({"errlist": [{"msg": f"no access for {text}"}]}), access)
    assert not connect._echoes('{"accounts": [{"name": "Everyday"}]}', access)
    assert not connect._echoes('{"org": "demo bank"}', f"https://demo:demo@{HOST}/simplefin")  # A word of any answer.


@pytest.mark.parametrize("fails, why", [("blocked", "blocked"), ("refused", "refused"), ("lapsed", "lapsed"),
                                        ("timeout", "no answer"), ("crash", "no answer"), ("broken", "no answer"),
                                        ("echo", "odd answer"), ("header", "odd answer"), ("user", "odd answer")])
def test_a_fetch_that_fails_says_a_word_and_keeps_no_secret(world, fails, why):
    root, bank, _ = world
    bank.fails = fails
    with pytest.raises(connect.NoAnswer) as e:
        ask(root)
    assert e.value.why == why and e.value.__cause__ is None and e.value.__context__ is None
    kept = b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())
    assert not any(s.encode() in kept for s in SECRETS)


def test_the_limit_of_the_day_is_the_one_of_the_connector(world):
    root, bank, ring = world
    for _ in range(6):
        ask(root)
    with pytest.raises(connect.NoAnswer, match="limit"):
        ask(root)
    assert bank.fetches == 6
    ring.clear()
    with pytest.raises(connect.NoAnswer, match="no access"):
        ask(root)


def test_who_turns_the_plugin_off_or_narrows_it_has_no_such_action(world):
    from bookbot import config, plugins
    from bookbot.fava.household_actions import Household, Refusal, Session

    root, _, _ = world
    text = (root / "books.yaml").read_text(encoding="utf-8")
    for more in ("{enabled: false}", "{surfaces: [cli]}"):
        (root / "books.yaml").write_text(f"{text}\nplugins:\n  simplefin: {more}\n", encoding="utf-8", newline="\n")
        config._load.cache_clear()  # load_books keeps a books.yaml per process.
        plugins.current(root, reload=True)
        with pytest.raises(Refusal) as e:
            Household(root).preview(Session("a", "b"), "simplefin.connect", {"accounts": []})
        assert e.value.code == "action-unavailable", more
    (root / "books.yaml").write_text(text, encoding="utf-8", newline="\n")
    config._load.cache_clear()
    spec = plugins.current(root, reload=True).registry["simplefin.connect"]
    assert (spec.plugin, spec.confirm, spec.writes) == ("simplefin", "CONNECT", True)


def test_the_window_is_one_request_on_each_day_and_hour(world):
    now = dt.datetime.now().astimezone()
    for hours in range(0, 24 * 400, 5):
        at = now + dt.timedelta(hours=hours)
        start = simplefin.stamp_of(at.date() - dt.timedelta(days=connect.WINDOW), None)
        assert len(simplefin.windows(start, int(at.timestamp()), simplefin.MAX_RANGE_DAYS)) == 1
