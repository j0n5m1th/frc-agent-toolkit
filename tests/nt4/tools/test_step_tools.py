"""nt4_step's analysis of one recording: the step timed from the robot's setpoint (or from the send), and what it says when nothing happened."""

import asyncio
import json

import pytest

from frc_mcp_nt4.tools.step_tools import analyze

MS = 1000
SENT = 500 * MS  # the goal goes out half a second into the recording


def rows_at(values, every_ms=20, start_ms=0):
    return [((start_ms + i * every_ms) * MS, v) for i, v in enumerate(values)]


def recording(delay_ms=40, final=45.0, moving=False):
    """A setpoint that the robot takes `delay_ms` after the send, and a position that follows it in 0.4 s, stopping at `final`."""
    taken = SENT + delay_ms * MS
    setpoint = [(0, 0.0), (taken, 45.0)]
    position = [(t, (0.5 * t / MS / 100 if moving else 0.0) if t < taken else final * min(1.0, (t - taken) / (400 * MS)))
                for t, _ in rows_at(range(150))]
    volts = [(0, 0.0), (taken, 12.0), (taken + 400 * MS, 0.5)]
    return {"/Arm/Setpoint": setpoint, "/Arm/Position": position, "/Arm/Volts": volts}


def test_a_step_is_timed_from_the_robot_setpoint_and_reports_the_response():
    out = analyze(recording(), "/Arm/Position", ["/Arm/Volts"], SENT, 45.0, "/Arm/Setpoint")
    step = out["step"]
    assert out["before"] == {"setpoint": 0.0, "measurement": 0.0}
    assert step["from"] == 0.0 and step["to"] == 45.0 and step["delay_s"] == 0.04
    assert step["rise_s"] == pytest.approx(0.36) and step["overshoot_pct"] == 0.0 and step["final_error"] == 0.0 and step["final"] == 45.0
    assert out["also"]["/Arm/Volts"] == {"min": 0.5, "max": 12.0, "last": 0.5}
    assert "warning" not in step


def test_a_mechanism_that_stops_short_shows_the_final_error():
    step = analyze(recording(final=36.0), "/Arm/Position", [], SENT, 45.0, "/Arm/Setpoint")["step"]
    assert step["reached_pct"] == 80 and step["final_error"] == -9.0 and "settle_s" not in step


def test_without_a_setpoint_topic_the_step_starts_at_the_send():
    rec = recording(delay_ms=0)
    step = analyze(rec, "/Arm/Position", [], SENT, 45.0, None, goal_before=0.0)["step"]
    assert "delay_s" not in step and step["from"] == 0.0 and step["final"] == 45.0


def test_a_robot_that_never_took_the_goal_is_named():
    rec = recording()
    rec["/Arm/Setpoint"] = [(0, 0.0)]
    out = analyze(rec, "/Arm/Position", [], SENT, 45.0, "/Arm/Setpoint")
    assert out["status"] == "no_match" and "is the robot enabled" in out["reason"]


def test_a_goal_already_in_force_is_not_a_step():
    out = analyze(recording(), "/Arm/Position", [], SENT, 0.0, None, goal_before=0.0)
    assert out["status"] == "no_match" and "already 0.0" in out["reason"]


def test_a_mechanism_that_did_not_move_says_so():
    rec = recording()
    rec["/Arm/Position"] = [(0, 0.0)]  # NT sends only changes: nothing more arrives
    out = analyze(rec, "/Arm/Position", ["/Arm/Volts"], SENT, 45.0, "/Arm/Setpoint")
    assert out["status"] == "no_match" and "did not move" in out["reason"] and out["also"]["/Arm/Volts"]["max"] == 12.0


def test_a_step_taken_while_still_moving_is_flagged():
    step = analyze(recording(moving=True), "/Arm/Position", [], SENT, 45.0, "/Arm/Setpoint")["step"]
    assert "still moving" in step["warning"]


def test_a_setpoint_that_was_never_recorded_is_named():
    rec = recording()
    rec["/Arm/Setpoint"] = []
    out = analyze(rec, "/Arm/Position", [], SENT, 45.0, "/Arm/Setpoint")
    assert out["status"] == "no_match" and "/Arm/Setpoint" in out["reason"]


class _Op:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Val:
    def __init__(self, value):
        self._v = value

    def value(self):
        return self._v


class _Session:
    """Enough of the session for nt4_step's order of events: what was sent, and whether the recording ran to its end."""

    port = 5810

    def __init__(self, fail_send=False, goal=0.0):
        self.sent, self.fail_send, self.goal = [], fail_send, goal

    def operation(self):
        return _Op()

    async def get_values(self, topics, timeout_s):
        from frc_mcp_nt4.access.reading import Observed

        return {name: Observed("double", _Val(self.goal)) for name in topics}

    def set_value(self, topic, value, type_str, options):
        if self.fail_send:
            raise RuntimeError("send failed")
        self.sent.append((topic, value))


@pytest.fixture
def fast_step(monkeypatch):
    from frc_mcp_nt4.tools import step_tools

    monkeypatch.setenv("NT4_ALLOW_WRITES", "1")
    monkeypatch.setenv("NT4_WRITE_PREFIXES", "/Test")
    monkeypatch.delenv("NT4_READ_ONLY", raising=False)
    monkeypatch.setattr(step_tools, "BEFORE_S", 0.01)
    monkeypatch.setattr(step_tools, "topic_types", lambda: {"/Test/Goal": "double", "/Test/Pos": "double", "/Test/Sp": "double"})
    return step_tools


async def test_a_recording_that_fails_to_start_sends_nothing(fast_step, monkeypatch):
    fake = _Session()
    monkeypatch.setattr(fast_step, "session", fake)

    async def broken(names, seconds):
        raise RuntimeError("too many captures")

    monkeypatch.setattr(fast_step, "record_rows", broken)
    with pytest.raises(Exception, match="too many captures"):
        await fast_step.nt4_step("/Test/Goal", 1.0, "/Test/Pos", setpoint="/Test/Sp", duration_s=1)
    await asyncio.sleep(0.05)  # a send still pending in the background would land here
    assert fake.sent == []  # the robot was not moved with nothing recording


async def test_a_goal_already_in_force_is_refused_before_recording_or_publishing(fast_step, monkeypatch):
    fake = _Session(goal=1.0)
    monkeypatch.setattr(fast_step, "session", fake)
    recorded = []

    async def recording(names, seconds):
        recorded.append(True)
        return {}

    monkeypatch.setattr(fast_step, "record_rows", recording)
    result = await fast_step.nt4_step("/Test/Goal", 1.0, "/Test/Pos", duration_s=5)
    body = json.loads(result.content[0].text)
    assert body["status"] == "no_match" and "already 1.0" in body["reason"]
    assert fake.sent == [] and recorded == []  # no wait, no publisher


async def test_a_failed_send_stops_the_recording(fast_step, monkeypatch):
    monkeypatch.setattr(fast_step, "session", _Session(fail_send=True))
    finished = []

    async def recording(names, seconds):
        await asyncio.sleep(seconds)
        finished.append(True)
        return {}

    monkeypatch.setattr(fast_step, "record_rows", recording)
    with pytest.raises(Exception, match="send failed"):
        await fast_step.nt4_step("/Test/Goal", 1.0, "/Test/Pos", setpoint="/Test/Sp", duration_s=5)
    await asyncio.sleep(0.05)
    assert finished == []  # cancelled, not left running after the call
