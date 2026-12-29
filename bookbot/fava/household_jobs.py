"""The jobs of the household server: a check of one bank or of all, the accounts of a new connection, the morning check,
and what is left of a job that was stopped.

A check has two jobs, as each save of the pages has two steps. The first one is a preview: how many new lines, on which
accounts, what waits. The second one, with the id of that preview, adds exactly those lines.

- SimpleFIN is asked one time, in the preview. The raw answer is saved, and the second job posts that same answer: it
  sends no request and reads no secret. So a person who does not confirm has used one check of the day.
- One job at a time. It holds the run lock of the pipeline too (runlock), so a refresh in a terminal and a job never run
  together: the second one gets `busy`.
- Each bank is a change of its own: its lines come in with one commit, or none of them. When one bank fails, the others
  go on, and the job names the one that failed (`parts`).
- A job says little: fixed sentences of bookbot, names that the person gave, and counts. A text of the bank comes out
  in one place only, the list of the accounts of a new connection, and there it is data to show.
- `checks.json` in the state folder keeps when each bank was checked last, and how that went. It is not in git.
- `recover` runs at the start of the server. When the one before it was stopped in the middle of a refresh or a save, it
  takes back the files that were written and that nobody has changed since. So the books are as before, or the change
  is there with its commit.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bookbot.config import names_of
from bookbot.connectors import ConnectorError, check_options, connect
from bookbot.connectors.run import newest_snapshot
from bookbot.connectors.simplefin import SimpleFIN, trouble
from bookbot.dashboards import custom, prefs
from bookbot.edit import core
from bookbot.fava.household_actions import (
    OTHER_BOOK,
    REFRESH,
    SAVE,
    WORK,
    Dry,
    Job,
    Preview,
    Refusal,
    Session,
    refuse,
    used_elsewhere,
)
from bookbot.generated import ignored_folder, replace_file
from bookbot.pipeline import gitfiles, runlock, status
from bookbot.pipeline.due import plan
from bookbot.write.lock import LedgerBusy, ledger_lock

if TYPE_CHECKING:
    from bookbot.fava.household_actions import Household

ALL = "*"  # In the place of a step: each bank and each file.
MORNING = "morning"  # The trigger of the morning check.
CHECKS = "checks.json"
CHECKS_HEAD = {"app": "bookbot", "list": "checks", "version": 1}
REUSE_HOURS = 12  # The first check of a new connection posts the answer that the person just looked at.
ELSEWHERE = "A refresh or another change of the books is in progress. Try again in a moment."
NEW_ACCESS = ("refused", "no access")  # The codes of a check that failed for want of a good access: connect it again.
# Why there is no answer (connect.NoAnswer) -> what to say.
NO_ANSWER = {
    "limit": "All checks of today are used. bookbot can ask this bank again tomorrow.",
    "blocked": "The SimpleFIN site blocked this program. Your access is probably still good: do not make another "
               "token. Try again later or from another network.",
    "refused": "SimpleFIN refused the access: it was turned off there, or it ended. Make a new token at SimpleFIN and "
               "connect again.",
    "lapsed": "Your subscription at SimpleFIN ended. Renew it there, then check again.",
    "no answer": "SimpleFIN did not answer as it should. Try again later.",
    "no access": "This computer has no access for this bank. Connect it with a new token of SimpleFIN.",
    "odd answer": "The answer of SimpleFIN was not one that bookbot can keep. Try again later.",
}


# What each bank did last


def _state_file(house: Household) -> Path:
    return house.root / names_of(house.root).lock_dir / CHECKS


def checks(house: Household) -> dict[str, dict[str, Any]]:
    """step -> {tried, good, code, new, waits}: its last check, and the day of the last good one. A file that is not
    one of these is as no file."""
    try:
        data = json.loads(_state_file(house).read_text(encoding="utf-8"))
        rows = data.pop("steps")
        good = data == CHECKS_HEAD and isinstance(rows, dict) and all(isinstance(r, dict) for r in rows.values())
        # A list in the place of a word or a number is as nothing.
        return {str(k): {x: v for x, v in r.items() if isinstance(v, (str, int))} for k, r in rows.items()
                } if good else {}
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
        return {}


def note_check(house: Household, step_id: str, code: str = "", new: int = 0, waits: int = 0,
               done: bool = True) -> None:
    """Keep how a check of a step went. code: "" for a good one. done False: its lines wait for the person, so the books
    do not have them yet."""
    now = dt.datetime.now().astimezone()
    with house._files:
        rows = checks(house)
        good = now.date().isoformat() if not code and done else str(rows.get(step_id, {}).get("good") or "")
        rows[step_id] = {"tried": now.isoformat(timespec="seconds"), "good": good, "code": code, "new": new,
                         "waits": waits}
        _keep_checks(house, rows)


def note_access(house: Household, step_id: str) -> None:
    """The bank answered with the access of now, so a check that had none (NEW_ACCESS) is no news any more. The day of
    the last good check stays: no line came in."""
    with house._files:
        rows = checks(house)
        if rows.get(step_id, {}).get("code") in NEW_ACCESS:
            row = rows[step_id]
            now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
            _keep_checks(house, {**rows, step_id: {**row, "tried": now, "code": ""}})


def _keep_checks(house: Household, rows: dict[str, dict[str, Any]]) -> None:
    path = _state_file(house)
    with contextlib.suppress(OSError):  # It is news for a page, not a part of the books.
        replace_file(ignored_folder(path.parent) / path.name, json.dumps({**CHECKS_HEAD, "steps": rows}) + "\n")


def day_of(text: object) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def last_good(house: Household, pipeline) -> dict[str, dt.date]:
    """step -> the day of its last good run: of the run log, or of the pages of this server."""
    log = pipeline.pipeline.log
    out = dict(status.last_good_runs(house.root / log)) if log and not house._log_problem(pipeline) else {}
    for step_id, row in checks(house).items():
        day = day_of(row.get("good"))
        if day is not None:
            out[step_id] = max(out.get(step_id, day), day)
    return out


# One at a time


def busy_elsewhere(house: Household) -> None:
    """Refusal when another program works with the books now."""
    pipeline, _ = house._banks()
    if pipeline is not None and status.run_lock_held(status.state_dir(pipeline, house.root)):
        refuse("busy", ELSEWHERE)
    try:
        with ledger_lock(house.root, purpose="the household pages"):
            pass
    except LedgerBusy:
        raise Refusal("busy", ELSEWHERE) from None


@contextlib.contextmanager
def run_lock(house: Household) -> Iterator[None]:
    """The run lock of the pipeline, as a background run holds it. Refusal when another run has it."""
    from bookbot import platform

    pipeline, _ = house._banks()
    folder = ignored_folder(status.state_dir(pipeline, house.root) if pipeline is not None else
                            house.root / names_of(house.root).lock_dir)
    with open(folder / "run.lock", "a+", encoding="utf-8", newline="\n") as lock:
        if not runlock.take(lock):
            refuse("busy", ELSEWHERE)
        try:
            yield
        finally:
            platform.release_lock(lock)


# A check


def refresh(house: Household, session: Session, step_id: str, preview_id: str, upload_id: str = "") -> dict:
    """Start the preview of a check, or (with the id of the preview) the check itself."""
    steps = _steps(house, step_id)
    if house.running():
        refuse("busy")
    if not preview_id:
        if house.gate.locked():
            refuse("busy")
        busy_elsewhere(house)
        if upload_id:
            if step_id == ALL:
                refuse("not-allowed", "Say which bank the file is of.", 400)
            from bookbot.fava.connections import add_upload

            add_upload(house, session, step_id, upload_id)
        return house._start(session, "preview", lambda job: _preview_job(house, session, step_id, steps, job))
    if upload_id:
        refuse("not-allowed", "Add the file first, then look at the preview.", 400)
    found = house._look(session, preview_id, True)
    if json.loads(found.data)["step"] != step_id:
        refuse("not-allowed", "This preview is of another bank or file.")
    if not house.gate.acquire(blocking=False):
        refuse("busy")
    try:
        preview = house._take(session, preview_id, True)

        def work(job: Job) -> None:
            try:
                with run_lock(house):
                    _confirm(house, preview, job)
            except Refusal as e:
                if e.code == "changed-since-preview":
                    _offer_again(house, session, step_id, preview, job)
                raise
            finally:
                house.gate.release()

        return house._start(session, "refresh", work)
    except BaseException:  # The thread did not start, so it does not let the gate go.
        house.gate.release()
        raise


def _steps(house: Household, step_id: str) -> list[str]:
    """The ids of the steps to check. Refusal for one that is not of this book."""
    if step_id != ALL:
        house._bank(step_id)
        return [step_id]
    steps = [s.id for s in house._banks()[1]]
    if not steps:
        refuse("not-allowed", "There is no bank to check yet.")
    for one in steps:
        house._bank(one)
    return steps


def _part(house: Household, step_id: str) -> dict[str, Any]:
    _, step = house._bank(step_id)
    return {"id": step_id, "name": step.name or step_id, "state": "waiting", "sentences": [], "code": "", "new": 0,
            "waits": 0, "accounts": []}


def _each(house: Household, job: Job, steps: list[str], work: Callable[[dict, Callable[[str], None]], None]) -> None:
    """Do the work for each step. One that fails says why in its part, and the others go on. With one step only, its
    refusal is the one of the job."""
    job.parts = [_part(house, s) for s in steps]
    for n, part in enumerate(job.parts, 1):
        def tell(text: str, part=part, n=n) -> None:
            job.progress = f"{part['name']}: {text}" + (f" ({n} of {len(steps)})" if len(steps) > 1 else "") + "…"

        part["state"] = "running"
        try:
            work(part, tell)
            part["state"] = "done"
        except (Refusal, LedgerBusy) as e:
            why = e if isinstance(e, Refusal) else Refusal("busy", ELSEWHERE)
            part.update(state="failed", code=why.code, sentences=[why.sentence])
            if why.code not in ("busy", "changed-since-preview"):
                note_check(house, part["id"], str(why.extra.get("why") or why.code))
            if len(steps) == 1:
                raise why from None
        except Exception:  # noqa: BLE001  No text of an exception comes out.
            part.update(state="failed", code="check-failed", sentences=["This check did not work."])
            note_check(house, part["id"], "check-failed")
            if len(steps) == 1:
                raise


def look(house: Household, step_id: str, tell: Callable[[str], None] = lambda text: None) -> tuple[Dry, str]:
    """(what a check of this step would add, the saved answer that it is made from). It asks a bank one time."""
    pipeline, step = house._bank(step_id)
    answer = ""
    if step.connector == "simplefin":
        with ledger_lock(house.root, purpose="the household pages"):
            house._refresh_ready(pipeline)  # Before a request counts.
        tell("Asking your bank")
        answer = str(_ask(house, pipeline, step))
    tell("Looking at what is new")
    dry = house._refresh_dry(step_id, answer)
    return dry, answer


def _ask(house: Household, pipeline, step) -> Path:
    """The answer of the bank for a check, saved. The first check of a connection takes the one that the person saw when
    they connected it: it has the lines from the day of the starting balance on."""
    try:
        opts: Any = check_options(step.connector, step.options, house.root, step.id)
    except ConnectorError:
        raise Refusal("check-failed", "The settings of this bank connection could not be read.") from None
    state = status.state_dir(pipeline, house.root)
    good, today = last_good(house, pipeline), core.today()
    first = connect.last_answer(state, step.id) if step.id not in good else None
    looked = step.id in checks(house)
    [row] = plan(pipeline, good, today, only=[step.id])
    days = row.fetch_days or step.window.days
    if first is not None:
        path = newest_snapshot(state / "raw" / step.id)
        if path is not None and not looked and _hours_old(first.fetched_at) < REUSE_HOURS:
            return path
        days = min(max(days, (today - dt.date.fromisoformat(first.start)).days), step.window.catch_up_max)
    return ask_bank(house, state, step.id, step.secret, opts, days)


def ask_bank(house: Household, state: Path, step_id: str, secret: str, opts: Any, days: int = connect.WINDOW) -> Path:
    try:
        return connect.fetch(house.root, state, step_id, secret, opts, days=days)
    except connect.NoAnswer as e:
        why = e.why
    raise Refusal("check-failed", NO_ANSWER[why], why=why)


def _hours_old(when: str) -> float:
    try:
        then = dt.datetime.fromisoformat(when)
    except ValueError:
        return float("inf")
    hours = (dt.datetime.now().astimezone() - (then if then.tzinfo else then.astimezone())).total_seconds() / 3600
    return hours if hours >= 0 else float("inf")


def _show(house: Household, part: dict, dry: Dry) -> None:
    names = house._names(house.ledger())
    part.update(sentences=dry.said, new=dry.new, waits=dry.waits,
                accounts=[names.get(a) or prefs.plain_name(a) for a in dry.accounts])


def _preview_job(house: Household, session: Session, step_id: str, steps: list[str], job: Job) -> None:
    head = gitfiles.head(house.root)
    seen: list[dict[str, str]] = []

    def work(part: dict, tell: Callable[[str], None]) -> None:
        dry, answer = look(house, part["id"], tell)
        seen.append({"step": part["id"], "digest": dry.digest, "answer": answer})
        _show(house, part, dry)
        note_check(house, part["id"], "", dry.new, dry.waits, done=not dry.new)  # Nothing new: nothing to confirm.

    with run_lock(house):
        _each(house, job, steps, work)
    if not seen:
        refuse("check-failed", "No bank could be checked. Look at each one below.")
    data = json.dumps({"step": step_id, "parts": seen})
    job.preview_id = house._keep(Preview(session.id, REFRESH, REFRESH, data, head, "", house.clock()))
    job.sentences = job.parts[0]["sentences"] if len(steps) == 1 else _together(job.parts)


def _lines(n: int) -> str:
    return f"{n} new {'line' if n == 1 else 'lines'}"


def _together(parts: list[dict]) -> list[str]:
    """What all banks together would add, and the ones that failed."""
    new, waits = (sum(p[k] for p in parts) for k in ("new", "waits"))
    said = [f"{_lines(new)} {'comes' if new == 1 else 'come'} in." if new else "There is nothing new."]
    said += [f"{waits} of them will wait for you to say what they are."] if waits else []
    return said + [f"{p['name']} could not be checked." for p in parts if p["state"] == "failed"]


def _confirm(house: Household, preview: Preview, job: Job) -> None:
    """Add what the preview showed, one bank after the other. The caller holds the gate and the run lock."""
    if not house._young(preview) or gitfiles.head(house.root) != preview.head:
        refuse("changed-since-preview")
    seen = {p["step"]: p for p in json.loads(preview.data)["parts"]}
    head = [preview.head]

    def work(part: dict, tell: Callable[[str], None]) -> None:
        one = seen[part["id"]]
        part["new"], part["waits"] = house._refresh_real(part["id"], one["digest"], head[0], one["answer"], tell=tell)
        now = gitfiles.head(house.root)  # The next bank comes after the change of this one.
        if now != head[0]:
            house._made.add(now)  # The person confirmed it on the page. A morning check is not one of these.
        head[0] = now
        note_check(house, part["id"], "", part["new"], part["waits"])
        part["sentences"] = done_words(part["new"], part["waits"])

    _each(house, job, list(seen), work)
    failed = [p for p in job.parts if p["state"] == "failed"]
    if len(failed) == len(seen):
        refuse("check-failed", "No bank could add its lines. Look at each one below.")
    if len(seen) == 1:
        job.sentences = job.parts[0]["sentences"]
    else:
        new, waits = (sum(p[k] for p in job.parts) for k in ("new", "waits"))
        job.sentences = [*done_words(new, waits), *(f"{p['name']} added nothing. {p['sentences'][0]}" for p in failed)]


def done_words(new: int, waits: int) -> list[str]:
    return [f"The refresh is done: {_lines(new)}." if new else "The refresh is done. There was nothing new.",
            *([f"{waits} {'line waits' if waits == 1 else 'lines wait'} for you."] if waits else [])]


def _offer_again(house: Household, session: Session, step_id: str, preview: Preview, job: Job) -> None:
    """A new preview for a check of one bank whose books changed since its preview, from the same answer of the bank.
    Refusal when none is possible."""
    try:
        [old] = json.loads(preview.data)["parts"]
        head = gitfiles.head(house.root)
        dry = house._refresh_dry(old["step"], old["answer"])
        data = json.dumps({"step": step_id, "parts": [{**old, "digest": dry.digest}]})
        job.preview_id = house._keep(Preview(session.id, REFRESH, REFRESH, data, head, "", house.clock()))
        job.sentences = dry.said
    except Exception:  # noqa: BLE001  What the first preview showed is not possible any more.
        raise Refusal("changed-since-preview", "The books changed after the preview, so nothing was added. Load the "
                      "page again.") from None


# The accounts of a connection


def accounts(house: Household, session: Session, step_id: str, again: bool) -> dict:
    """Start a job that lists the accounts of a SimpleFIN connection, to choose from (bookbot.connectors.connect). An
    answer of today is used again, so that a person who comes back uses no other check. But not after a check that had
    no good access: then only a new answer shows that the new token works."""
    if house.running() or house.gate.locked():
        refuse("busy")
    busy_elsewhere(house)
    pipeline, steps = house._banks()
    mine = [s for s in steps if s.connector == "simplefin" and step_id in ("", s.id)]
    if step_id and not mine:
        refuse("not-allowed", "There is no such bank connection.")
    if len(mine) > 1:
        refuse("not-allowed", "There is more than one bank connection. Say which one.", 400)
    if not mine and used_elsewhere(pipeline, steps, connect.SECRET):  # Its access shows the accounts of that book.
        refuse("not-allowed", OTHER_BOOK)
    return house._start(session, "accounts", lambda job: _accounts_job(house, mine[0].id if mine else "", again, job))


def _accounts_job(house: Household, step_id: str, again: bool, job: Job) -> None:
    from bookbot.ops import OpError

    job.progress = "Asking your bank for its accounts…"
    with run_lock(house):
        try:
            raw, steps = connect.raw_steps(house.root)
        except OpError:
            raise Refusal("check-failed", "The list of your banks and files could not be read.") from None
        if step_id:
            one_bank, step = house._bank(step_id)
            state, secret = status.state_dir(one_bank, house.root), step.secret
            opts: Any = check_options(step.connector, step.options, house.root, step.id)
        else:
            pipeline, _ = house._banks()
            if pipeline is None:
                refuse("check-failed", "Your books have no list of banks and files (sources.yaml), so no bank can be "
                       "connected here.")
            if house._state_problem(pipeline.pipeline.state_dir):
                refuse("not-allowed")
            state, secret = status.state_dir(pipeline, house.root), connect.SECRET
            opts = connect.plain_options()
        place = step_id or connect.new_step_id(raw)
        fresh = again or checks(house).get(place, {}).get("code") in NEW_ACCESS
        snap = None if fresh else connect.last_answer(state, place)
        if snap is None or day_of(snap.fetched_at) != core.today():
            ask_bank(house, state, place, secret, opts)
            note_access(house, place)
            snap = connect.last_answer(state, place)
        if snap is None:
            refuse("check-failed", NO_ANSWER["odd answer"])
        ledger = house.ledger()
        one = next((s for s in steps if s.get("id") == step_id), None) if step_id else None
        known = connect.known_ids(house.root, one, snap) if one is not None else set()
        rows = connect.offers(ledger, snap, known)
        day, used = connect.first_day(ledger, snap), connect.used_accounts(ledger)
        names = house._names(ledger)
        job.more = {"connect": {
            "step": step_id, "day": day.isoformat(), "accounts": [vars(o) for o in rows],
            "choices": [{"account": a, "name": names.get(a) or prefs.plain_name(a), "empty": a not in used}
                        for a in house._own_accounts(ledger) if a not in used or used[a] < day]}}
        job.sentences = [f"{len(rows)} {'account' if len(rows) == 1 else 'accounts'} to choose from."]


# The morning check


def morning(house: Household, today: dt.date) -> dict[str, Any] | None:
    """The check that nobody watches: each bank that is due today, one time. It adds new lines at the end of the files
    of its step, and sorts them with the rules that are there. What was in the books stays byte for byte, or nothing
    comes in. Returns the news for the page, or None when another refresh runs now: then it did not start."""
    if house.running() or not house.gate.acquire(blocking=False):
        return None
    try:
        busy_elsewhere(house)
        with run_lock(house):
            return _morning(house, today)
    except Refusal as e:
        if e.code == "busy":
            return None
        return {"ok": False, "new": 0, "waits": 0, "parts": [], "said": [e.sentence]}
    finally:
        house.gate.release()


def _morning(house: Household, today: dt.date) -> dict[str, Any]:
    pipeline, steps = house._banks()
    parts: list[dict[str, Any]] = []
    due: set[str] = set()
    if pipeline is not None:
        only = pipeline.model_copy(update={"steps": steps})
        due = {r.step for r in plan(only, last_good(house, pipeline), today, trigger=MORNING) if r.due}
    for step in (s for s in steps if s.id in due):
        part: dict[str, Any] = {"name": step.name or step.id, "ok": False, "new": 0, "waits": 0, "said": ""}
        parts.append(part)
        try:
            head = gitfiles.head(house.root)
            dry, answer = look(house, step.id)
            if dry.new:
                part["new"], part["waits"] = house._refresh_real(step.id, dry.digest, head, answer, trigger=MORNING,
                                                                 append_only=True)
            part["ok"] = True
            note_check(house, step.id, "", part["new"], part["waits"])
        except (Refusal, LedgerBusy) as e:
            part["said"] = e.sentence if isinstance(e, Refusal) else ELSEWHERE
            note_check(house, step.id, str(e.extra.get("why") or e.code) if isinstance(e, Refusal) else "busy")
        except Exception:  # noqa: BLE001  No text of an exception comes out.
            part["said"] = "This check did not work, so it added nothing."
            note_check(house, step.id, "check-failed")
    return {"ok": all(p["ok"] for p in parts), "new": sum(p["new"] for p in parts),
            "waits": sum(p["waits"] for p in parts), "parts": parts,
            "said": [] if parts else ["No bank was due for a check."]}


# A job that was stopped in the middle


def _work_place(house: Household, name: str = WORK) -> Path:
    return house.root / names_of(house.root).lock_dir / name


@contextlib.contextmanager
def work_folder(house: Household) -> Iterator[Path]:
    """The folder of a refresh. When the process is stopped, it stays, and the next server finds it (recover)."""
    folder = _work_place(house)
    ignored_folder(folder.parent)
    _drop(folder)
    folder.mkdir(mode=0o700)
    try:
        yield folder
    finally:
        _drop(folder)


def _drop(folder: Path) -> None:
    if folder.is_symlink() or folder.is_file():
        folder.unlink()
    else:
        shutil.rmtree(folder, ignore_errors=True)


@contextlib.contextmanager
def noted_save(house: Household) -> Iterator[None]:
    """While a change is saved: a note in the state folder of the last commit, and of each file before it is written.
    A process that is killed between a file and its commit leaves the note, and the next server takes the files back."""
    folder = _work_place(house, SAVE)
    ignored_folder(folder.parent)
    _drop(folder)
    folder.mkdir(mode=0o700)
    made: dict[str, list[str]] = {}

    def note(path: Path, data: bytes | None) -> None:
        made.setdefault(str(path.resolve()), []).append(custom.digest(data))
        replace_file(folder / "made.json", json.dumps(made))

    replace_file(folder / "start.json", json.dumps({"head": gitfiles.head(house.root)}))
    token = gitfiles.WRITING.set(note)
    try:
        yield
    finally:
        gitfiles.WRITING.reset(token)
        _drop(folder)


def recover(house: Household) -> list[str]:
    """Take back what a refresh or a save wrote before its server was stopped: each file that still has the text of it,
    as long as no commit was made since. The names of the files that went back."""
    from bookbot.fava.connections import forget_placed
    from bookbot.ops import OpError

    back: list[str] = []
    for name, take_back in ((WORK, _take_back), (SAVE, _take_save_back)):
        folder = _work_place(house, name)
        if folder.is_symlink() or not folder.is_dir():
            continue
        # LedgerBusy: another program works with the books. OpError: git cannot read them now. The next start does it.
        with contextlib.suppress(LedgerBusy, OSError, OpError), ledger_lock(house.root, purpose="the household pages"):
            back += take_back(house, folder)
            _drop(folder)
    # After the files went back: a new bank of a save that was stopped is not in sources.yaml any more, so the folder of
    # its dropped file belongs to nobody.
    with contextlib.suppress(LedgerBusy, OSError, Refusal), ledger_lock(house.root, purpose="the household pages"):
        forget_placed(house)
    return back


def _notes(root: Path, folder: Path) -> tuple[str, dict[str, Any]]:
    """(the commit before the write, path -> what was noted of the file). ("", {}) for a damaged note."""
    try:
        head = json.loads((folder / "start.json").read_text(encoding="utf-8"))["head"]
        made = json.loads((folder / "made.json").read_text(encoding="utf-8"))
        return head, {core.rel_path(root, p): d for p, d in made.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return "", {}


def _parts_of(place: Path) -> list[Path]:
    """The temporary files of a write of this file that did not come to its end."""
    return [p for p in place.parent.glob(f".{place.name}.*.tmp") if not p.is_symlink()
            and re.fullmatch(rf"\.{re.escape(place.name)}\.[A-Za-z0-9_]+\.tmp", p.name)]


def _restore(root: Path, path: str) -> None:
    """The file as the last commit has it, in the folder and in the index."""
    core.git(root, "reset", "-q", "--", *gitfiles.literal([path]))
    if not gitfiles._from_head(root, path):
        (root / path).unlink(missing_ok=True)


def _take_back(house: Household, folder: Path) -> list[str]:
    root = house.root
    back: list[str] = []
    head, files = _notes(root, folder)
    for path in (p for p in files if house._may_save(p)):
        place = root / path
        for part in _parts_of(place):
            part.unlink(missing_ok=True)
        content = custom._pages_bytes(place)
        if gitfiles.head(root) != head or content is None or custom.digest(content) != files[path]:
            continue
        _restore(root, path)
        back.append(path)
    return back


def _take_save_back(house: Household, folder: Path) -> list[str]:
    """The same for a save. A file that it took away, or whose old one is gone and the new one is not there yet, comes
    back. A file with any other text is the work of somebody else, and it stays: also a temporary one."""
    root = house.root
    back: list[str] = []
    head, files = _notes(root, folder)
    if not files or gitfiles.head(root) != head:
        return back
    for path, known in files.items():
        place = root / path
        inside = not Path(path).is_absolute() and ".git" not in Path(path).parts and not place.is_symlink()
        if not isinstance(known, list) or not inside:
            continue
        for part in _parts_of(place):
            if custom.digest(part.read_bytes()) in known:
                part.unlink(missing_ok=True)
        content = gitfiles.content(place)
        if content is not None and custom.digest(content) not in known or not gitfiles.unlike(root, head, [path]):
            continue
        _restore(root, path)
        back.append(path)
    return back


def answer_news(house: Household, state: Path, step: Any) -> dict[str, Any]:
    """What the last saved answer of a connection says about it, with no text of the bank: how many of its accounts are
    not set up, and whether a bank needs a new sign-in at SimpleFIN."""
    path = newest_snapshot(state / "raw" / step.id)
    if path is None:
        return {"unmapped": 0, "sign_in": False, "why": ""}
    try:
        from bookbot.connectors import Snapshot

        snap = Snapshot.from_json(path.read_text(encoding="utf-8"))
        own: Any = check_options(step.connector, step.options, house.root, step.id)
        opts = SimpleFIN().named(own, snap)
        batch = SimpleFIN().normalize(snap, opts)
        errors = [str(e.get("code") or "") for r in snap.responses if isinstance(r.get("body"), dict)
                  for e in (r["body"].get("errlist") or []) if isinstance(e, dict)]
        why = trouble(snap)
    except (ConnectorError, OSError, ValueError, ArithmeticError, TypeError, LookupError, AttributeError,
            RecursionError):  # Not a saved answer, or a damaged one.
        return {"unmapped": 0, "sign_in": False, "why": "odd answer"}
    return {"unmapped": sum(1 for a in batch.accounts if not a.mapped and a.id not in opts.ignore_accounts),
            "sign_in": any(c.startswith(("con.auth", "gen.auth")) for c in errors), "why": why}
