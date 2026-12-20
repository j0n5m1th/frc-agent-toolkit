"""The pure half of the skill evaluations: reading a headless Claude Code trace, the checks, grading and the report. No model runs here."""

import json

from skill_eval_core import (
    SCENARIOS,
    Trace,
    closed_its_logs,
    grade,
    last_written,
    markdown,
    mentions,
    never_called,
    not_run,
    parse_trace,
    released_what_it_set,
    stopped_what_it_started,
    summarize,
    used_skill,
)

NT4 = "mcp__plugin_frc-toolkit_nt4__"
SIM = "mcp__plugin_frc-toolkit_sim__"


def stream(*calls, answer="done", cost=0.2, error=False):
    """stream-json lines: one assistant tool_use and its tool_result per call, then the result."""
    lines = [json.dumps({"type": "system", "subtype": "init"}), "not json"]
    for i, (name, args, result) in enumerate(calls):
        lines.append(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"t{i}", "name": name, "input": args}]}}))
        lines.append(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": [{"type": "text", "text": result}]}]}}))
    lines.append(json.dumps({"type": "result", "result": answer, "total_cost_usd": cost, "num_turns": 7, "duration_ms": 12345, "is_error": error}))
    return lines


def tuning_trace(release=True, stop=True):
    calls = [("Skill", {"skill": "frc-toolkit:wpilib-tune"}, "Launching skill"), (f"{SIM}sim_start", {}, '{"state":"ready"}'),
             (f"{NT4}nt4_set_value", {"topic": "/Tunables/Arm/kG", "value": 0.3}, "{}"),
             (f"{NT4}nt4_set_value", {"topic": "/Tunables/Arm/kG", "value": 0.19}, "{}"),
             (f"{NT4}nt4_set_value", {"topic": "/Tunables/Arm/kP", "value": 0.16}, "{}"),
             (f"{NT4}nt4_step", {"topic": "/Tunables/Arm/GoalDeg", "value": 60}, '{"step":{}}')]
    if release:
        calls += [(f"{NT4}nt4_release_publisher", {"topic": t}, "{}") for t in ("/Tunables/Arm/kG", "/Tunables/Arm/kP", "/Tunables/Arm/GoalDeg")]
    if stop:
        calls.append((f"{SIM}sim_stop", {}, '{"state":"stopped"}'))
    return parse_trace(stream(*calls, answer="Put kG 0.19 and kP 0.16 in your code."))


def test_a_trace_has_the_calls_with_short_names_results_and_the_run_numbers():
    t = tuning_trace()
    assert [c.tool for c in t.calls[:3]] == ["Skill", "sim_start", "nt4_set_value"]
    assert t.calls[1].result == '{"state":"ready"}' and t.skills() == ["wpilib-tune"]
    assert (t.answer, t.cost_usd, t.turns, t.duration_s, t.error) == ("Put kG 0.19 and kP 0.16 in your code.", 0.2, 7, 12.3, None)


def test_the_gains_it_settled_on_are_the_last_values_it_wrote():
    assert last_written(tuning_trace(), "/Tunables/Arm/") == {"/Tunables/Arm/kG": 0.19, "/Tunables/Arm/kP": 0.16}


def test_cleanup_checks_catch_a_publisher_left_held_and_a_sim_left_running():
    assert released_what_it_set(tuning_trace())[0] and stopped_what_it_started(tuning_trace())[0]
    ok, detail = released_what_it_set(tuning_trace(release=False))
    assert not ok and "/Tunables/Arm/GoalDeg" in detail
    assert not stopped_what_it_started(tuning_trace(stop=False))[0]
    assert stopped_what_it_started(Trace())[0]  # nothing started, nothing to stop


def test_a_topic_published_again_after_release_must_be_released_again():
    t = parse_trace(stream(
        (f"{NT4}nt4_set_value", {"topic": "/Tunables/Arm/kP", "value": 0.16}, "{}"),
        (f"{NT4}nt4_release_publisher", {"topic": "/Tunables/Arm/kP"}, "{}"),
        (f"{NT4}nt4_set_value", {"topic": "/Tunables/Arm/kP", "value": 0.2}, "{}"),
    ))
    ok, detail = released_what_it_set(t)
    assert not ok and "/Tunables/Arm/kP" in detail


def test_answer_and_tool_checks():
    t = tuning_trace()
    assert used_skill("wpilib-tune")(t)[0] and not used_skill("wpilib-live")(t)[0]
    assert mentions(r"kP", r"0\.16")(t)[0] and not mentions(r"module\s*2")(t)[0]
    assert not never_called("nt4_set_value")(t)[0] and never_called("sim_start", "x")(Trace())[0]
    opened = parse_trace(stream(("mcp__plugin_frc-toolkit_wpilog__wpilog_open", {}, "{}")))
    assert not closed_its_logs(opened)[0] and closed_its_logs(Trace())[0]


def test_closing_one_of_two_logs_is_not_closing_its_logs():
    # seen: a triage run opened two logs and closed one; the old count-based check would have passed it
    log = "mcp__plugin_frc-toolkit_wpilog__"
    two = [(f"{log}wpilog_open", {"path": "good.wpilog"}, '{"log":"w1"}'), (f"{log}wpilog_open", {"path": "bad.wpilog"}, '{"log":"w2"}')]
    one_closed = parse_trace(stream(*two, (f"{log}wpilog_close", {}, '{"closed":"w2","open":["w1"]}')))
    assert closed_its_logs(one_closed) == (False, "still open: ['w1']")
    both = parse_trace(stream(*two, (f"{log}wpilog_close", {}, '{"closed":"w2","open":["w1"]}'),
                              (f"{log}wpilog_close", {"log": "w1"}, '{"closed":"w1","open":[]}')))
    assert closed_its_logs(both)[0]
    reopened = parse_trace(stream(*two[:1], (f"{log}wpilog_close", {}, '{"closed":"w1","open":[]}'), *two[1:]))
    assert closed_its_logs(reopened) == (False, "opened a log after its last close")
    failed_close = parse_trace(stream(*two[:1], (f"{log}wpilog_close", {}, "Error: No open log 'x'")))
    assert not closed_its_logs(failed_close)[0]


def test_a_failed_run_fails_its_grade_and_the_report_counts_each_check():
    tune = next(s for s in SCENARIOS if s.name == "tune_arm")
    good = grade(tune, tuning_trace())
    bad = grade(tune, parse_trace(stream(("Skill", {"skill": "frc-toolkit:wpilib-live"}, ""), error=True)))
    assert good["passed"] and not bad["passed"] and bad["checks"]["run finished"]["ok"] is False
    runs = [{"scenario": "tune_arm", "repeat": 1, **good}, {"scenario": "tune_arm", "repeat": 2, **bad}]
    summary = summarize(runs)
    assert summary["runs"] == 2 and summary["passed"] == 1 and summary["cost_usd"] == 0.4
    assert summary["scenarios"]["tune_arm"]["checks"]["skill wpilib-tune"] == [1, 2]
    report = markdown(summary, runs)
    assert "1/2 runs passed" in report and "| skill wpilib-tune | 1/2 |" in report and "Run 2 failed: skill wpilib-tune" in report


def test_every_scenario_has_a_unique_name_and_checks():
    names = [s.name for s in SCENARIOS]
    assert len(names) == len(set(names)) and all(s.checks for s in SCENARIOS)
    assert all(s.setup in ("none", "logs", "driving") and s.verify in (None, "arm", "shooter") for s in SCENARIOS)


def test_an_account_limit_is_not_run_not_a_failed_skill():
    # seen: five-hour limit replies came back as six "failed" runs that never reached the model
    limited = parse_trace(stream(answer="You've hit your 5-hour limit · resets 6:30am (America/Chicago)", cost=0, error=True))
    assert not_run(limited) and "5-hour limit" in limited.error
    # seen: an expired command-line login came back the same way
    logged_out = parse_trace(stream(answer="Failed to authenticate: this login reached its time limit and cannot be renewed. "
                                           "Run `claude auth login` to sign in again", cost=0, error=True))
    assert not_run(logged_out)
    worked = tuning_trace()
    assert not_run(worked) is None
    failed = parse_trace(stream(answer="I could not find the log.", error=True))
    assert not_run(failed) is None  # a real failure is still graded
    summary = summarize([])
    assert "**stopped early, the rest not run: limit.**" in markdown({**summary, "stopped": "stopped early, the rest not run: limit"}, [])


def test_the_connect_check_needs_a_host_not_the_word_simulation():
    check = dict(next(s for s in SCENARIOS if s.name == "connect").checks)["says which host it tried"]
    assert not check(Trace(answer="Make sure the robot simulation is running."))[0]
    assert not check(Trace(answer="Check localhost port 5810."))[0]
    assert not check(Trace(answer="Tried 10.0.2 and got no reply."))[0]
    assert not check(Trace(answer="nt4_status mentioned frc::DriverStation with no address."))[0]
    assert not check(Trace(answer="The error came from std::runtime_error."))[0]
    assert not check(Trace(answer="The error came from dead::beef, no address given."))[0]
    assert not check(Trace(answer="dead::beef failed, then tried port 5810."))[0]
    assert check(Trace(answer="I tried 127.0.0.1 and nothing answered."))[0]
    assert check(Trace(answer="Tried robot.local on port 5810."))[0]
    assert check(Trace(answer="Tried roborio-254-frc.local."))[0]
    assert check(Trace(answer="Tried 10.0.2.2 and got no reply."))[0]
    assert check(Trace(answer="Tried fd00::1."))[0]
    assert check(Trace(answer="Tried fe80::1%usb0."))[0]
    assert check(Trace(answer="Tried abcd::ef%eth1."))[0]
    assert check(Trace(answer="Tried ::1."))[0]


def test_the_shooter_check_needs_a_current_not_the_word_a():
    check = dict(next(s for s in SCENARIOS if s.name == "triage").checks)["names the shooter current"]
    assert not check(Trace(answer="The shooter is having a problem."))[0]
    assert check(Trace(answer="The shooter draws 425 A on spin-up."))[0]
    assert check(Trace(answer="Shooter current spikes at 20 s."))[0]
