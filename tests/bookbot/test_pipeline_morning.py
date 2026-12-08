"""The morning summary (bookbot.pipeline.morning, the operation pipeline.morning). All data is invented."""

import datetime as dt
from pathlib import Path

import pytest
from beancount.parser import parser

from bookbot import ops
from bookbot.catalog import load_operations
from bookbot.pipeline import alerts, morning, status
from bookbot.testing import copy_repo

FIXTURES = Path(__file__).parents[1] / "fixtures"

FIXTURE = FIXTURES / "bookbot_repo"
TODAY = dt.date(2026, 12, 3)
SOURCES = """
pipeline:
  log: log.beancount
steps:
  - {id: bank, run: [x], feeds: [bank-biz]}
  - {id: mail, run: [x]}
  - {id: prices, run: [x], schedule: weekly}
sources:
  - {id: bank-biz, name: Bank, book: biz, files: ["biz/ledger/2025.beancount"], schedule: daily, stale_days: 10, how: run it}
"""


def run(rid, day, clock, trigger, state="ok", steps=(), **meta):
    """The log text of one run with its steps: steps are (id, status)."""
    lines = [f'{day} custom "ingest-run" "{rid}"', '  kind: "ingest-run"', f'  run: "{rid}"',
             f'  started: "{day}T{clock}-05:00"', f'  trigger: "{trigger}"', f'  status: "{state}"']
    lines += [f'  {k}: "{v}"' for k, v in meta.items()]
    for sid, s in steps:
        lines += [f'{day} custom "ingest-step" "{rid} {sid}"', '  kind: "ingest-step"', f'  run: "{rid}"', f'  step: "{sid}"',
                  f'  status: "{s}"']
    return "\n".join(lines) + "\n"


def joined(*texts):
    return alerts.join_alerts(texts)


RUNS = [
    run("r1", "2026-11-30", "06:30:00", "cloud-daily", steps=[("bank", "ok")], summary="ALERTS: LOGIN: bank one; OLD: mail (last 2026-11-20). bank: new 1"),
    run("r2", "2026-12-01", "06:30:00", "cloud-daily", steps=[("bank", "ok")], alerts=joined("LOGIN: bank one", "OLD: mail (last 2026-11-20)", "HELD: 3 of 9 wallets")),
    run("r3", "2026-12-01", "18:00:00", "button", steps=[("bank", "ok")], alerts=joined("LOGIN: bank one"), partial="only: bank"),
    run("r4", "2026-12-02", "09:00:00", "weekly", state="ok, some steps failed", steps=[("bank", "failed"), ("mail", "skipped")],
          alerts=joined("LOGIN: bank one", "OLD: mail (last 2026-11-21)", "PAY CHANGE: net pay 10.00 was 9.00"), not_due="prices"),
    run("r5", "2026-12-02", "09:30:00", "weekly", steps=[("points", "ok")], partial="record")]
LOG = "".join(RUNS)


@pytest.fixture
def repo(tmp_path):
    root = copy_repo(FIXTURE, tmp_path / "repo")
    (root / "sources.yaml").write_text(SOURCES)
    (root / "log.beancount").write_text(LOG)
    load_operations(root)
    return root


def test_the_summary_of_a_log():
    s = morning.summarize(parse(LOG), TODAY)
    assert s.newest.run == "r4" and s.newest.status == "ok, some steps failed"  # r5 was logged for another program.
    assert [(r.trigger, r.run) for r in s.last_runs] == [("weekly", "r5"), ("button", "r3"), ("cloud-daily", "r2")]
    assert s.cloud_days == 2 and s.alerts_run == "r4"
    assert [a.text for a in s.new.items] == ["PAY CHANGE: net pay 10.00 was 9.00"] and s.new.count == 1
    assert [a.text for a in s.cleared.items] == ["HELD: 3 of 9 wallets"]  # r3 ran one step only: not compared.
    assert [(a.text, a.first_seen, a.last_seen, a.runs) for a in s.still.items] == [
        ("LOGIN: bank one", "r1", "r4", 3), ("OLD: mail (last 2026-11-21)", "r1", "r4", 3)]
    assert (s.failed.items, s.skipped.items, s.not_due.items) == (["bank"], ["mail"], ["prices"])


def parse(text):
    return parser.parse_string(text)[0]


def test_an_empty_log_and_a_log_with_no_cloud_run():
    empty = morning.summarize([], TODAY)
    assert empty.newest is None and empty.cloud_days is None and empty.new.count == 0
    assert "The run log has no run." in morning.render(empty, morning.OldSources())
    s = morning.summarize(parse(run("r1", "2026-12-02", "09:00:00", "cli", alerts="")), TODAY)
    assert s.cloud_days is None and "Last cloud run: none in the run log" in morning.render(s, morning.OldSources())


def test_a_list_has_at_most_20_items_and_a_more_number():
    texts = [f"ALERT kind {chr(97 + n // 26)}{chr(97 + n % 26)}" for n in range(27)]
    log = run("r1", "2026-12-01", "06:30:00", "cli", alerts="") + run("r2", "2026-12-02", "06:30:00", "cli", alerts=joined(*texts),
                                                                      not_due=",".join(f"s{n}" for n in range(25)))
    s = morning.summarize(parse(log), TODAY)
    assert (s.new.count, len(s.new.items), s.new.more) == (27, 20, 7)
    assert (s.not_due.count, len(s.not_due.items), s.not_due.more) == (25, 20, 5)
    text = morning.render(s, morning.OldSources())
    assert "New alerts (27):" in text and "- and 23 more" in text and len(text.splitlines()) <= 16


def test_the_operation_reads_the_log_and_the_sources(repo):
    out = ops.run("pipeline.morning", {"root": str(repo), "today": str(TODAY)})
    assert out["ok"] and out["newest"]["run"] == "r4" and out["cloud_days"] == 2
    assert out["new"]["count"] == 1 and out["cleared"]["count"] == 1 and out["still"]["count"] == 2
    assert out["failed"]["items"] == ["bank"] and out["not_due"]["items"] == ["prices"]
    assert [s["source"] for s in out["old_sources"]["items"]] == ["bank-biz"] and out["old_sources"]["items"][0]["age"] > 10
    lines = out["text"].splitlines()
    assert lines[0] == "Morning summary 2026-12-03" and len(lines) <= 16
    assert lines[1] == "Newest run: r4 (weekly), ok, some steps failed, started 2026-12-02T09:00:00-05:00"
    assert "Last cloud run: 2 days ago" in lines and "Failed steps: bank" in lines and "Steps not due: prices" in lines
    assert lines[lines.index("New alerts (1):") + 1] == "- PAY CHANGE: net pay 10.00 was 9.00"
    assert "Alerts that stay: 2 (the oldest since run r1)" in lines and "Old sources (1):" in lines


def test_the_operation_reads_a_log_of_run_files_and_writes_nothing(repo):
    (repo / "runs").mkdir()
    for n, text in enumerate(RUNS):  # One file for each run, as the refresh writes them.
        (repo / "runs" / f"r{n + 1}.beancount").write_text(text)
    (repo / "log.beancount").write_text('include "runs/*.beancount"\n')
    assert len(status.log_entries(repo / "log.beancount")) == len(parse(LOG))
    before = sorted((p.name, p.stat().st_mtime_ns) for p in repo.rglob("*") if p.is_file())
    out = ops.run("pipeline.morning", {"root": str(repo), "today": str(TODAY)})
    assert out["newest"]["run"] == "r4" and out["new"]["count"] == 1
    assert sorted((p.name, p.stat().st_mtime_ns) for p in repo.rglob("*") if p.is_file()) == before


def test_the_operation_is_a_read_operation_with_no_button():
    load_operations()
    spec = {o.name: o for o in ops.operations()}["pipeline.morning"]
    assert not spec.writes and spec.ui == "" and spec.tool_name == "pipeline_morning"


def test_a_log_of_the_bookbot_runner_does_not_claim_that_every_step_was_due():
    """bookbot's own runner logs no `not_due` (the run log text is a contract, so it stays as it is). The summary must
    not say "Steps not due: none" for such a log: it does not know."""
    from bookbot.pipeline import runner

    rec = {"id": "r1", "started": "2026-12-02T06:30:00-05:00", "trigger": "cli", "status": "ok", "summary": ""}
    text = runner.log_entries(rec, [{"id": "bank", "name": "Bank", "status": "ok", "counts": {}}])
    s = morning.summarize(parse(text), TODAY)
    assert s.not_due_logged is False and s.not_due.count == 0
    lines = morning.render(s, morning.OldSources()).splitlines()
    assert "Steps not due: not in the run log" in lines and "Steps not due: none" not in lines
    logged = morning.summarize(parse(run("r1", "2026-12-02", "09:00:00", "cli", not_due="")), TODAY)
    assert logged.not_due_logged is True
    assert "Steps not due: none" in morning.render(logged, morning.OldSources())


def test_a_step_fed_elsewhere_is_not_reported_as_skipped_or_not_due(repo):
    log = run("r1", "2026-12-02", "06:30:00", "cloud-daily", steps=[("bank", "ok"), ("mail", "skipped")],
              alerts="", not_due="prices,mail")
    s = morning.summarize(parse(log), TODAY, fed={"mail": "the mail agent"})
    assert s.skipped.count == 0 and s.not_due.items == ["prices"]
    assert s.fed_elsewhere.items == ["mail fed by the mail agent"]
    text = morning.render(s, morning.OldSources())
    assert "Skipped steps: none" in text and "Fed elsewhere, never due: mail fed by the mail agent" in text
    # The operation reads fed_by from sources.yaml; the source of the step still goes old.
    (repo / "sources.yaml").write_text(SOURCES.replace("  - {id: mail, run: [x]}",
                                                       "  - {id: mail, run: [x], fed_by: the mail agent, feeds: [bank-biz]}"))
    (repo / "log.beancount").write_text(log)
    out = ops.run("pipeline.morning", {"root": str(repo), "today": str(TODAY)})
    assert out["skipped"]["count"] == 0 and out["fed_elsewhere"]["items"] == ["mail fed by the mail agent"]
    assert [x["source"] for x in out["old_sources"]["items"]] == ["bank-biz"]


def test_the_morning_and_the_plan_give_one_due_state_for_one_trigger(repo):
    """The live test: the plan (no trigger) said onchain was due, and the morning (a cloud run, which does not run
    onchain) said it was not. The morning now gives the steps due now for the trigger of the newest run, from the
    same plan as pipeline.plan, and pipeline.plan takes the trigger."""
    (repo / "sources.yaml").write_text(SOURCES.replace("steps:\n",
                                                       "steps:\n  - {id: onchain, run: [x], triggers: [cli, button]}\n"))
    (repo / "log.beancount").write_text(LOG + run("r6", "2026-12-03", "06:30:00", "cloud-daily",
                                                  steps=[("bank", "ok")], not_due="onchain,prices"))
    today = {"root": str(repo), "today": str(TODAY)}
    out = ops.run("pipeline.morning", today)
    assert out["newest"]["trigger"] == "cloud-daily" and out["not_due"]["items"] == ["onchain", "prices"]
    cloud = ops.run("pipeline.plan", {**today, "trigger": "cloud-daily"})
    assert cloud["trigger"] == "cloud-daily"
    assert out["due_now"] == {"trigger": "cloud-daily", "steps": {
        "count": len(cloud["due"]), "items": [d["step"] for d in cloud["due"]], "more": 0}}
    assert "onchain" not in out["due_now"]["steps"]["items"]
    assert {"step": "onchain", "reason": "not on trigger cloud-daily", "fetch_days": 0} in cloud["not_due_steps"]
    for trigger in ("cli", None):  # No trigger: cli, the person who runs the command.
        plan = ops.run("pipeline.plan", {**today, **({"trigger": trigger} if trigger else {})})
        assert plan["trigger"] == "cli" and "onchain" in [d["step"] for d in plan["due"]]
    anyone = ops.run("pipeline.plan", {**today, "trigger": ""})  # Empty: any trigger.
    assert anyone["trigger"] == "" and "onchain" in [d["step"] for d in anyone["due"]]
    line = next(x for x in out["text"].splitlines() if x.startswith("Due now for "))
    assert line == "Due now for cloud-daily (as pipeline.plan --trigger cloud-daily): " + (
        ", ".join(out["due_now"]["steps"]["items"]) or "none")


def test_with_no_run_the_morning_and_the_plan_both_plan_for_cli(repo):
    """The live test: with no trigger, pipeline.plan planned for any trigger. Now both default to cli."""
    (repo / "sources.yaml").write_text(SOURCES.replace("steps:\n", "steps:\n  - {id: onchain, run: [x], triggers: [button]}\n"))
    (repo / "log.beancount").write_text("")
    today = {"root": str(repo), "today": str(TODAY)}
    out, plan = ops.run("pipeline.morning", today), ops.run("pipeline.plan", today)
    assert out["due_now"]["trigger"] == plan["trigger"] == "cli"
    assert out["due_now"]["steps"]["items"] == [d["step"] for d in plan["due"]] and "onchain" not in out["due_now"]["steps"]["items"]
    assert {"step": "onchain", "reason": "not on trigger cli", "fetch_days": 0} in plan["not_due_steps"]


def test_who_feeds_a_step_can_have_brackets_and_none_are_nested():
    """The live test: "email-business (fed by Valet (docs/runbooks/ingestion.md step 2))"."""
    s = morning.summarize([], TODAY, fed={"email-business": "Valet (docs/runbooks/ingestion.md step 2)",
                                          "mail": "the mail agent"})
    assert s.fed_elsewhere.items == ["email-business fed by Valet (docs/runbooks/ingestion.md step 2)",
                                     "mail fed by the mail agent"]
    log = run("r1", "2026-12-02", "06:30:00", "cloud-daily", steps=[("bank", "ok")], not_due="")
    text = morning.render(morning.summarize(parse(log), TODAY, fed={"email-business": "Valet (docs/x.md step 2)",
                                                                    "mail": "the mail agent"}), morning.OldSources())
    assert ("Fed elsewhere, never due: email-business fed by Valet (docs/x.md step 2); mail fed by the mail agent"
            in text.splitlines())


def test_a_long_alert_is_cut_at_the_end_of_a_word():
    long = "BALANCE DRIFT: " + " ".join(["Assets:Bank:Checking-Example"] * 20)
    log = run("r1", "2026-12-02", "06:30:00", "cloud-daily", steps=[("bank", "ok")], alerts=joined(long))
    (row,) = morning.summarize(parse(log), TODAY).new.items
    assert len(row.text) <= 300 and row.text.endswith("Assets:Bank:Checking-Example…")
    assert long.startswith(row.text[:-1])
