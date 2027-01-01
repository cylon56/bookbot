"""The pipeline standard: steps and sources are config, the due plan is a pure function, schedules are generated."""

import datetime as dt
import plistlib

import pytest
import yaml

from bookbot.pipeline import schedule
from bookbot.pipeline.due import fetch_window, is_due, plan, stale
from bookbot.pipeline.sources import Pipeline, Step, Window

D = dt.date
MON = D(2026, 11, 30)  # A Monday.

RAW = {"pipeline": {"run_at": "06:30", "weekly_on": "mon", "writes": ["home/log.beancount"]},
       "steps": [
           {"id": "holdings", "run": ["x"], "needs": ["bank"], "feeds": ["holdings"]},
           {"id": "bank", "run": ["x"], "feeds": ["bank-home"], "windowed": True, "writes": ["staging/*"]},
           {"id": "mail", "run": ["x"], "schedule": "weekly"},
           {"id": "tax", "run": ["x"], "schedule": "monthly"},
           {"id": "history", "run": ["x"], "schedule": "manual"}],
       "sources": [
           {"id": "bank-home", "book": "home", "files": ["home/sync/*.beancount"], "schedule": "daily", "stale_days": 10},
           {"id": "holdings", "book": "home", "files": ["home/holdings.beancount"], "schedule": "daily"},
           {"id": "export", "book": "home", "how": "download the CSV", "stale_days": 40},
           {"id": "old", "book": "home", "schedule": "closed", "stale_days": 5}]}


@pytest.fixture
def pipe():
    return Pipeline.model_validate(RAW)


def test_order_puts_a_step_after_what_it_needs(pipe):
    assert [s.id for s in pipe.ordered()][:2] == ["bank", "holdings"]


def test_bad_config_is_refused():
    for good_ref in ("file:/run/secrets/api", "keychain:bookbot-simplefin", "keychain:svc/acct", "env:MY_KEY"):
        assert Step(id="s", run=["x"], secret=good_ref).secret == good_ref
    for bad_ref in ("file:", "file:   ", "file:/tmp/a\x00b", "keychain:bad name"):
        with pytest.raises(ValueError, match="secret") as exc:
            Pipeline.model_validate({"steps": [{"id": "s", "run": ["x"], "secret": bad_ref}]})
        if bad_ref not in ("file:", "file:   "):
            msg = "; ".join(err["msg"] for err in exc.value.errors())
            assert bad_ref not in msg
            assert repr(bad_ref) not in msg
    with pytest.raises(ValueError, match="reference") as exc:
        Pipeline.model_validate({"steps": [{"id": "a", "run": ["x"], "secret": "hunter2"}]})
    assert "hunter2" not in "; ".join(err["msg"] for err in exc.value.errors())
    for step, message in [
        ({"id": "a"}, "give `run` or `connector`"),
        ({"id": "a", "run": ["x"], "connector": "m"}, "one of them"),
        ({"id": "a", "run": ["x"], "secret": "hunter2"}, "reference"),
        ({"id": "a", "run": ["x"], "needs": ["zz"]}, "unknown steps"),
        ({"id": "a", "run": ["x"], "feeds": ["zz"]}, "unknown sources"),
        ({"id": "a", "run": ["x"], "surprise": 1}, "surprise"),
    ]:
        with pytest.raises(ValueError, match=message):
            Pipeline.model_validate({"steps": [step]})
    with pytest.raises(ValueError, match="step ids used two times"):
        Pipeline.model_validate({"steps": [{"id": "a", "run": ["x"]}] * 2})
    with pytest.raises(ValueError, match="source ids used two times"):
        Pipeline.model_validate({"sources": [{"id": "a", "book": "b"}] * 2})
    with pytest.raises(ValueError, match="circle"):
        Pipeline.model_validate({"steps": [{"id": "a", "run": ["x"], "needs": ["c"]},
                                           {"id": "c", "run": ["x"], "needs": ["a"]}]})
    with pytest.raises(ValueError, match="HH:MM"):
        Pipeline.model_validate({"pipeline": {"run_at": "6am"}})
    normalized = Pipeline.model_validate({"pipeline": {"log_dir": "./runs/", "log_copies": ["./mirror/", "./a.beancount"]}})
    assert normalized.pipeline.log_dir == "runs"
    assert normalized.pipeline.log_copies == ["mirror", "a.beancount"]
    for bad_path in (".", "./", "./.", "..", "../runs", "/abs/runs"):
        with pytest.raises(ValueError, match="log_dir"):
            Pipeline.model_validate({"pipeline": {"log_dir": bad_path}})
        with pytest.raises(ValueError, match="log_copies"):
            Pipeline.model_validate({"pipeline": {"log_copies": [bad_path]}})
        with pytest.raises(ValueError, match="log_copies"):
            Pipeline.model_validate({"pipeline": {"log_dir": "runs", "log_copies": [bad_path]}})
        with pytest.raises(ValueError, match="derived_files"):
            Pipeline.model_validate({"pipeline": {"derived_files": [bad_path]}})
    derived = Pipeline.model_validate({"pipeline": {"derived_files": ["./derived.txt", "./sub//*.txt"]}})
    assert derived.pipeline.derived_files == ["derived.txt", "sub/*.txt"]
    with pytest.raises(ValueError, match=r"log_copies.*log_dir"):
        Pipeline.model_validate({"pipeline": {"log": "runs.beancount", "log_copies": ["mirror_runs"]}})
    single_copy = Pipeline.model_validate({"pipeline": {"log": "runs.beancount", "log_copies": ["./mirror.beancount"]}})
    assert single_copy.pipeline.log_copies == ["mirror.beancount"]


def test_allowlist_is_the_writes_of_the_pipeline_and_the_steps(pipe):
    assert pipe.allowlist() == ["home/log.beancount", "staging/*"]
    assert pipe.allowed("staging/a.yaml") and not pipe.allowed("home/sync/2026.beancount")


def test_is_due_by_schedule():
    daily = Step(id="d", run=["x"])
    weekly = Step(id="w", run=["x"], schedule="weekly")
    monthly = Step(id="m", run=["x"], schedule="monthly")
    assert is_due(daily, None, MON) == (True, "never run")
    assert is_due(daily, MON, MON) == (False, "ran today")
    assert is_due(daily, MON - dt.timedelta(1), MON)[0]
    assert is_due(weekly, D(2026, 11, 27), MON) == (True, "weekly")  # A Monday, last good run on Friday.
    assert is_due(weekly, D(2026, 11, 30), D(2026, 12, 2)) == (False, "weekly on mon")
    assert is_due(weekly, D(2026, 11, 23), D(2026, 12, 2))[0]  # The Monday run was missed: due on Wednesday.
    assert is_due(monthly, D(2026, 11, 3), MON) == (False, "ran this month")
    assert is_due(monthly, D(2026, 11, 3), D(2026, 12, 1)) == (True, "monthly")
    assert is_due(Step(id="x", run=["x"], schedule="manual"), None, MON) == (False, "manual")


def test_fetch_window_grows_after_an_outage_and_names_the_gap():
    w = Window()
    assert fetch_window(w, None, MON) == (30, None)
    assert fetch_window(w, 1, MON) == (30, None)
    assert fetch_window(w, 5, MON) == (30, None)
    assert fetch_window(w, 40, MON) == (47, None)
    days, gap = fetch_window(w, 120, MON)
    assert days == 90 and gap == (MON - dt.timedelta(120), MON - dt.timedelta(91))


def test_plan_runs_what_is_due_and_what_it_needs(pipe):
    yesterday = MON - dt.timedelta(1)
    rows = {r.step: r for r in plan(pipe, {"bank": yesterday, "holdings": yesterday, "mail": yesterday,
                                           "tax": yesterday}, MON)}
    assert [k for k, r in rows.items() if r.due] == ["bank", "holdings", "mail"]
    assert rows["bank"].fetch_days == 30 and rows["holdings"].fetch_days == 0  # Only a windowed step has a window.
    # holdings is due, and bank did not run today: bank runs first.
    rows = {r.step: r for r in plan(pipe, {"bank": MON, "holdings": yesterday, "mail": MON, "tax": MON}, MON)}
    assert [k for k, r in rows.items() if r.due] == ["holdings"]
    assert [r.step for r in plan(pipe, {}, MON, only=["tax"]) if r.due] == ["tax"]
    ran = {k: MON for k in ("bank", "holdings", "mail", "tax")}
    assert [r.step for r in plan(pipe, ran, MON, everything=True) if r.due] == ["bank", "holdings", "mail", "tax"]


def test_a_second_run_on_the_same_day_does_nothing(pipe):
    assert not [r for r in plan(pipe, {k: MON for k in ("bank", "holdings", "mail", "tax")}, MON) if r.due]


def test_stale_sources(pipe):
    data = {"bank-home": MON - dt.timedelta(11), "export": MON - dt.timedelta(40), "old": D(2020, 1, 1)}
    assert stale(pipe, data, MON) == [("bank-home", 11)]


def test_schedule_files_come_from_the_config(pipe):
    assert schedule.crontab(pipe, "/srv/my books").splitlines()[1] == (
        "30 6 * * * cd '/srv/my books' && uv run bookbot pipeline.execute --no-dry-run --commit --trigger cli")
    plist = plistlib.loads(schedule.launchd(pipe, "com.example.books", "/srv/books", "/tmp/books.log").encode())
    assert plist["StartCalendarInterval"] == {"Hour": 6, "Minute": 30}
    assert plist["ProgramArguments"][:3] == ["uv", "run", "bookbot"]
    workflow = yaml.safe_load(schedule.github_actions(pipe, utc_offset=5))
    assert workflow[True]["schedule"] == [{"cron": "30 11 * * 1"}] and "workflow_dispatch" in workflow[True]
    assert yaml.safe_load(schedule.github_actions(pipe, weekly_only=False))[True]["schedule"] == [{"cron": "30 6 * * *"}]
    late = Pipeline.model_validate({"pipeline": {"run_at": "20:00", "weekly_on": "sun"}})
    assert "0 1 * * 1" in schedule.github_actions(late, utc_offset=5)  # Sunday 20:00 at UTC-5 is Monday 01:00 UTC.
    assert "REFRESH RESULT:" in schedule.routine_prompt(pipe) and "Do not answer them" in schedule.routine_prompt(pipe)


def test_a_step_with_triggers_is_due_only_for_them(pipe):
    raw = {**RAW, "steps": [{**st, "triggers": ["cli"]} if st["id"] == "holdings" else st for st in RAW["steps"]]}
    p = Pipeline.model_validate(raw)

    def rows(**kw):
        return {r.step: (r.due, r.reason) for r in plan(p, {}, MON, **kw)}

    assert rows(trigger="cloud-daily")["holdings"] == (False, "not on trigger cloud-daily")
    assert rows(trigger="cloud-daily", everything=True)["holdings"][0] is False
    assert rows(trigger="cli")["holdings"][0] and rows()["holdings"][0]
    assert rows(trigger="cloud-daily", only=["holdings"])["holdings"][0]  # Asked by name: it runs.


def test_the_routine_prompt_gives_a_command_that_parses_and_the_prefix_of_the_repo(tmp_path):
    """The command in the prompt must run as written (`--json` with no value made argparse fail), and the result
    line has the prefix of books.yaml `names.result_prefix`."""
    import re

    from bookbot import ops
    from bookbot.catalog import load_operations

    load_operations(tmp_path)
    (tmp_path / "books.yaml").write_text("books: {}\nnames:\n  result_prefix: 'BOOKS DONE:'\n")
    (tmp_path / "sources.yaml").write_text("steps:\n  - {id: bank, run: [x]}\n")
    out = ops.run("schedule.render", {"root": str(tmp_path)})
    prompt = out["routine_prompt"]
    command = re.search(r"Run: `([^`]*)`", prompt).group(1).split()
    assert command[:3] == ["uv", "run", "bookbot"] and command[3] == "pipeline.execute"
    spec = {s.name: s for s in ops.operations()}["pipeline.execute"]
    ops._parser(spec).parse_args(command[4:])  # Exits (SystemExit) when an argument is bad.
    assert "BOOKS DONE:" in prompt and "REFRESH RESULT:" not in prompt
    assert "result_line" in prompt


def test_a_step_fed_elsewhere_is_never_due_but_runs_when_asked(pipe):
    raw = {**RAW, "steps": [*RAW["steps"], {"id": "inbox", "run": ["x"], "fed_by": "the mail agent", "feeds": ["export"]},
                            {"id": "report", "run": ["x"], "needs": ["inbox"]}]}
    p = Pipeline.model_validate(raw)
    assert is_due(p.step("inbox"), None, MON) == (False, "fed by the mail agent")
    rows = {r.step: (r.due, r.reason) for r in plan(p, {}, MON)}
    assert rows["inbox"] == (False, "fed by the mail agent") and rows["report"] == (True, "never run")  # Not pulled in.
    assert not {r.step: r.due for r in plan(p, {}, MON, everything=True)}["inbox"]
    assert {r.step: r.due for r in plan(p, {}, MON, only=["inbox"])}["inbox"]
    # Its source still goes old.
    assert stale(p, {"export": MON - dt.timedelta(41)}, MON) == [("export", 41)]
