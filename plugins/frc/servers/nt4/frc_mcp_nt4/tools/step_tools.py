"""nt4_step: change a goal and measure how the mechanism answered, in one call, for tuning a control loop.

Tuning needs the response measured from the moment the setpoint changed. An assistant that publishes with nt4_set_value and then
starts nt4_watch loses the first seconds to its own thinking, so a fast loop has finished before the recording starts. This tool
records for half a second, publishes, and keeps recording. Given the robot's own setpoint topic, the step is timed from that topic
changing, so it also says when the robot never acted on the new goal (disabled, or reading another topic); without one, from the
send. It writes, so it has nt4_set_value's switch.
"""

import asyncio
import contextlib
from statistics import fmean
from typing import Annotated, Any

from fastmcp.tools import ToolResult
from pydantic import Field

from frc_mcp_core.reply import no_match, reply
from frc_mcp_core.toolset import gated_by
from frc_mcp_wpilib.mechanism import SETTLE_BAND, STEP_MIN_SAMPLES, measure_step
from frc_mcp_wpilib.reduce.stats import US_PER_S
from frc_mcp_wpilib.scan_roles import NUMBER_HINT, NUMBER_TYPES
from frc_mcp_wpilib.scan_rows import Row, finite_numbers, value_at

from .. import clock as nt_clock
from .. import config
from ..access.publishing import PublishOptions
from ..access.reading import ReadMiss
from ..app import FULL_ONLY_TAG, WRITE, mcp, tool_errors
from ..config import allow_writes
from ..errors import NT4Error
from ..session import session
from .check_tools import require_types
from .live import record_rows, topic_types

BEFORE_S = 0.5  # recorded before the goal changes, so the step starts from a known value
CLOCK_SLACK_US = 50_000  # the send is placed on the recording's clock from outside the capture; a robot setpoint stamped this much earlier still counts
MAX_REPORT = 4


def _changed_at(setpoint: list[Row], after_us: int, before: float) -> tuple[int, float] | None:
    """The first setpoint update from `after_us` on that differs from `before`: when the robot took the new goal, and the value it took."""
    return next(((t, float(v)) for t, v in setpoint if t >= after_us and float(v) != before), None)


def _extremes(rows: dict[str, list[Row]], names: list[str], t0: int) -> dict[str, Any]:
    """min, max and last of each topic from `t0` on, counting the value it already held then (NT sends only changes)."""
    out = {}
    for name in names:
        numbers = finite_numbers(rows[name])
        held = value_at(numbers, t0)
        values = ([float(held)] if held is not None else []) + [float(v) for t, v in numbers if t > t0]
        if values:
            out[name] = {"min": round(min(values), 3), "max": round(max(values), 3), "last": round(values[-1], 3)}
    return out


def analyze(rows: dict[str, list[Row]], measurement: str, also: list[str], published_us: int, target: float,
            setpoint: str | None = None, goal_before: float | None = None) -> dict[str, Any]:
    """The step reply from the recording: the values before, the step, and the extremes of the `also` topics. Pure, for tests.
    `published_us` is when the goal was sent, on the recording's clock (just before the send). With the robot's `setpoint` topic the
    step is timed from that topic changing; without one, from the send, starting at `goal_before` (a client cannot time its own
    publish from its own recording)."""
    meas = finite_numbers(rows[measurement])
    meas_before = [float(v) for t, v in meas if t < published_us]
    looked_from = published_us - CLOCK_SLACK_US
    sp_before = value_at(finite_numbers(rows[setpoint]), looked_from) if setpoint else goal_before
    before = {"before": {"setpoint": sp_before, "measurement": round(fmean(meas_before), 4) if meas_before else None}}
    if sp_before is None:
        return no_match(before, f"no value of {setpoint} was recorded; is the name right and is the robot program running?")
    if float(sp_before) == target:
        return no_match(before, f"the setpoint was already {target}: step to a different value")
    t0, new = published_us, target
    if setpoint:
        changed = _changed_at(finite_numbers(rows[setpoint]), looked_from, float(sp_before))
        if changed is None:
            return no_match(before, f"{setpoint} never changed: is the robot enabled, and does its code read the topic you changed?")
        t0, new = changed
    extremes = {"also": found} if (found := _extremes(rows, also, t0)) else {}
    start = value_at(meas, t0)
    seen = ([(t0, start)] if start is not None else []) + [r for r in meas if r[0] > t0]
    if len(seen) < STEP_MIN_SAMPLES:
        return no_match({**before, **extremes}, f"{measurement} hardly changed after the step (NT sends only changes): the mechanism did not move. "
                                                "Is the robot enabled, and is its output not zero (all gains 0)?")
    step: dict[str, Any] = {"from": float(sp_before), "to": target}
    if setpoint:
        step["delay_s"] = round(max(0, t0 - published_us) / US_PER_S, 2)  # from the send until the robot's setpoint moved
    if new != target:
        step["setpoint_took"] = new  # a profiled setpoint moves toward the goal in small steps
    step.update(measure_step(float(sp_before), target, t0, seen))
    step["final"] = round(step["final_error"] + target, 4)
    if meas_before and max(meas_before) - min(meas_before) > SETTLE_BAND * abs(target - float(sp_before)):
        step["warning"] = "it was still moving before the change, so rise and settling mix two motions: let it settle, then step again"
    return {**before, "step": step, **extremes}


@mcp.tool(annotations={**WRITE, "title": "Step a goal and measure"}, output_schema=None, tags={FULL_ONLY_TAG, *gated_by(allow_writes)})
@tool_errors
async def nt4_step(
    topic: Annotated[str, Field(description="Goal topic to change")],
    value: Annotated[float, Field(description="The new goal")],
    measurement: Annotated[str, Field(description="Measured value, same units")],
    setpoint: Annotated[str | None, Field(description="Robot's setpoint topic, if not `topic`")] = None,
    duration_s: Annotated[float, Field(gt=0, le=30, description="Seconds after the change")] = 5.0,
    report: Annotated[list[str] | None, Field(max_length=MAX_REPORT, description="Topics to give min/max of (amps, volts)")] = None,
) -> ToolResult:
    """Tuning: set a goal and measure the response from that moment (overshoot, rise, settling, final error). Keeps the publisher."""
    others = [name for name in dict.fromkeys(report or []) if name not in (setpoint, measurement)]
    names = list(dict.fromkeys([*([setpoint] if setpoint else []), measurement, *others]))
    async with session.operation():
        config.check_writable(topic, session.port)  # refuse before recording, not after
        require_types(topic_types(), [topic, *names], NUMBER_TYPES, NUMBER_HINT)
        goal_before = None
        if setpoint is None:
            read = (await session.get_values([topic], timeout_s=1.0))[topic]
            if isinstance(read, ReadMiss):
                raise NT4Error(f"Could not read {topic} before changing it: {read.hint}")
            goal_before = float(read.value.value())
            if goal_before == value:
                return reply({"topic": topic, "sent": value, "measurement": measurement,
                              **no_match({"before": {"setpoint": goal_before, "measurement": None}},
                                         f"the setpoint was already {value}: step to a different value")})
        # the recording starts first and the goal goes out only while it runs: a failed start must not move the robot
        started = _now_us()
        recording = asyncio.create_task(record_rows(names, BEFORE_S + duration_s))
        try:
            await asyncio.sleep(BEFORE_S)
            if recording.done():
                await recording  # it failed to start or stopped early: raise its error before anything is sent
            published_us = _now_us() - started  # on the recording's clock, which starts with the capture (see CLOCK_SLACK_US)
            session.set_value(topic, value, None, PublishOptions())
            rows = await recording
        except BaseException:
            recording.cancel()  # a failed send leaves no recording running after the operation ends
            with contextlib.suppress(BaseException):
                await recording
            raise
    out = analyze(rows, measurement, others, published_us, value, setpoint, goal_before)
    return reply({"topic": topic, "sent": value, **({"setpoint": setpoint} if setpoint else {}), "measurement": measurement, **out})


def _now_us() -> int:
    """NT's local clock, which recordings are timed on; the event loop's clock when this ntcore cannot read it."""
    now = nt_clock.local_now_us()
    return now if now is not None else round(asyncio.get_running_loop().time() * US_PER_S)
