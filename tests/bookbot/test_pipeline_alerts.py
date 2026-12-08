"""The alert keys and states (bookbot.pipeline.alerts). All texts are invented."""

import datetime as dt
from types import SimpleNamespace

import pytest

from bookbot.pipeline import alerts
from bookbot.pipeline.alerts import MARK as M
from bookbot.pipeline.alerts import alert_key, alert_state

# Keys


def test_a_date_that_moves_keeps_the_key():
    a = alert_key("BALANCE OLD: Assets:Bank:One (balance date 2026-10-30)")
    assert a == alert_key("BALANCE OLD: Assets:Bank:One (balance date 2026-11-02)") == f"BALANCE OLD: Assets:Bank:One (balance date {M})"
    assert alert_key("OLD DATA: Paystubs (last 2026-11-01, limit 20 days)") == f"OLD DATA: Paystubs (last {M}, limit {M} days)"
    assert alert_key("read at 2026-12-02T06:30:00-05:00 ok") == f"read at {M} ok"


def test_another_account_gives_another_key():
    one = alert_key("BALANCE OLD: Assets:Bank:One (balance date 2026-10-30)")
    assert one != alert_key("BALANCE OLD: Assets:Bank:Two (balance date 2026-10-30)")
    # A number that is part of a name stays: two cards must not share a key.
    assert alert_key("ACCOUNT MISSING: Card 1111 (not in the response)") != alert_key("ACCOUNT MISSING: Card 2222 (not in the response)")
    assert alert_key("BALANCE OLD: Liabilities:Card:Blue-1111 (balance date 2026-10-30)") == f"BALANCE OLD: Liabilities:Card:Blue-1111 (balance date {M})"
    assert alert_key("REMINDER: invoice 2001 has no payment") != alert_key("REMINDER: invoice 2002 has no payment")


def test_amounts_and_counts_that_change_keep_the_key():
    assert alert_key("CRYPTO SNAPSHOT HELD: 3 of 9 wallets had errors (33%)") == alert_key(
        "CRYPTO SNAPSHOT HELD: 2 of 8 wallets had errors (25%)") == f"CRYPTO SNAPSHOT HELD: {M} of {M} wallets had errors ({M})"
    assert alert_key("PAY CHANGE: net pay 4,321.09 was 4,300.00") == f"PAY CHANGE: net pay {M} was {M}"
    assert alert_key("REMINDER: payment of $1,200 is 3 days late") == alert_key("REMINDER: payment of $950.50 is 12 days late")
    assert alert_key("FETCH GAP: bank last passed on 2026-08-01 (120 days ago)") == f"FETCH GAP: bank last passed on {M} ({M} days ago)"
    assert alert_key("5 line(s) wait") == f"{M} line(s) wait"


def test_spaces_and_the_patterns_of_the_caller():
    assert alert_key("  A   message \n here ") == "A message here"
    assert alert_key("OLD STAGING BRANCH: staging/weekly at abc1234", [r"\b[0-9a-f]{7}\b"]) == f"OLD STAGING BRANCH: staging/weekly at {M}"
    assert alert_key("OLD STAGING BRANCH: staging/weekly at abc1234") == "OLD STAGING BRANCH: staging/weekly at abc1234"


# States


def states(runs, labels=None):
    return {a.key: a for a in alert_state(runs, labels)}


def test_new_still_cleared_and_gone():
    runs = [["LOGIN: bank one", "OLD: mail (last 2026-11-01)", "GONE: once"],
            ["LOGIN: bank one", "OLD: mail (last 2026-11-01)", "FIXED: card"],
            ["LOGIN: bank one", "OLD: mail (last 2026-11-02)", "HELD: 3 of 9 wallets"]]
    s = states(runs, ["r1", "r2", "r3"])
    assert {k: a.state for k, a in s.items()} == {
        "LOGIN: bank one": "still", f"OLD: mail (last {M})": "still", f"HELD: {M} of {M} wallets": "new",
        "FIXED: card": "cleared", "GONE: once": "gone"}
    still = s[f"OLD: mail (last {M})"]
    assert (still.first_seen, still.last_seen, still.count, still.text) == ("r1", "r3", 3, "OLD: mail (last 2026-11-02)")
    assert (s["FIXED: card"].first_seen, s["FIXED: card"].last_seen, s["FIXED: card"].count) == ("r2", "r2", 1)
    assert [a.state for a in alert_state(runs)] == ["new", "cleared", "still", "still", "gone"]  # Sorted by state.
    assert alert_state(runs)[0].first_seen == "2"  # No labels: the position of the run.


def test_an_alert_that_comes_back_is_still_and_one_run_makes_each_alert_new():
    assert states([["A"], [], ["A"]])["A"].state == "still" and states([["A"], [], ["A"]])["A"].count == 2
    assert [a.state for a in alert_state([["A", "B"]])] == ["new", "new"]
    assert alert_state([]) == [] and alert_state([[], []]) == []
    assert states([["A", "A"]])["A"].count == 1  # One run counts one time.
    with pytest.raises(ValueError):
        alert_state([["A"]], ["r1", "r2"])


# The run log


def test_the_alerts_value_splits_safely():
    texts = ["LOGIN: bank; see the page. Then run again", "OLD: a. b"]
    value = alerts.join_alerts(texts)
    assert alerts.split_alerts(value) == texts and alerts.split_alerts("") == []
    assert alerts.run_alerts({"alerts": value, "summary": "ALERTS: other. x: n 1"}) == texts  # The value wins.
    assert alerts.run_alerts({"alerts": "", "summary": ""}) == []


def test_the_alerts_of_an_old_run_come_from_its_summary():
    summary = "failed: mail. skipped: bank. ALERTS: LOGIN: bank one; OLD DATA: Mail (last 2026-11-01, limit 21 days). bank: new 2, review 0; mail: new 1"
    assert alerts.alerts_from_summary(summary) == ["LOGIN: bank one", "OLD DATA: Mail (last 2026-11-01, limit 21 days)"]
    assert alerts.alerts_from_summary("ALERTS: one alert. ") == ["one alert"]
    assert alerts.alerts_from_summary("bank: new 2") == [] == alerts.alerts_from_summary("")
    # Best effort: an alert with "; " inside comes back as two texts.
    assert alerts.alerts_from_summary("ALERTS: a; b: c; d. ") == ["a", "b: c", "d"]


def test_a_run_that_did_not_run_all_steps_is_not_compared():
    assert alerts.run_alerts({"status": "not run: preflight tests failed", "summary": "1 failed"}) is None
    assert alerts.run_alerts({"status": "ok", "partial": "only: bank", "alerts": "A"}) is None
    assert alerts.run_alerts({"status": "ok", "summary": ""}) == []


def run(rid, started, status="ok", **meta):
    return SimpleNamespace(date=dt.date(2026, 12, 1), meta={"kind": "ingest-run", "run": rid, "started": started, "status": status, **meta})


def test_the_state_of_a_log_sorts_the_runs_by_their_start_and_leaves_out_partial_runs():
    entries = [run("r3", "2026-12-02T06:30:00-05:00", alerts=alerts.join_alerts(["A", "C"])),
               run("r1", "2026-12-01T12:00:00+00:00", summary="ALERTS: A; B. bank: new 1"),  # 07:00 in the book time zone.
               run("r2", "2026-12-01T09:00:00-05:00", alerts=alerts.join_alerts(["A", "B"])),
               run("r4", "2026-12-02T09:00:00-05:00", alerts="", partial="only: mail"),
               run("r5", "2026-12-02T10:00:00-05:00", status="not run: ledger busy"),
               SimpleNamespace(date=dt.date(2026, 12, 2), meta={"kind": "ingest-step", "run": "r3"})]
    assert [e.meta["run"] for e in alerts.sorted_runs(entries)] == ["r1", "r2", "r3", "r4", "r5"]
    s = {a.key: a for a in alerts.log_alert_state(entries)}
    assert {k: (a.state, a.first_seen, a.last_seen, a.count) for k, a in s.items()} == {
        "A": ("still", "r1", "r3", 3), "B": ("cleared", "r1", "r2", 2), "C": ("new", "r3", "r3", 1)}


def test_shorten_cuts_at_the_end_of_a_word():
    assert alerts.shorten("short text", 20) == "short text"
    assert alerts.shorten("one two three four", 12) == "one two…"  # Not "one two thr…".
    assert alerts.shorten("one two, three", 10) == "one two…"  # No comma before the mark.
    assert alerts.shorten("one two three", 8) == "one two…"  # The cut falls on a space: the words before it stay.
    assert alerts.shorten("x" * 30, 10) == "x" * 9 + "…"  # One long word: cut inside it.
    for n in range(2, 40):
        assert len(alerts.shorten("BALANCE OLD: Assets:Bank:Checking (balance date 2026-10-30)", n)) <= n
