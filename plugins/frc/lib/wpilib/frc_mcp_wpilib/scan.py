"""The usual-trouble scan, shared by the log server (`wpilog_scan`) and the live server (`nt4_scan`).

A scan checks a robot's own topics the same way every time and returns one small reply: errors and warnings in text topics, loop time,
battery sag and brownouts, Driver Station link numbers, CAN utilization and error counters, and signals that stopped. Each check says what it found or
why it could not run, so a quiet reply is never mistaken for a clean robot. The source differs (a whole log, or a few seconds of recording); the
rules do not. A source gives the topics, the rows of the topics `plan` asks for, and a `ScanContext`.
"""

import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .power import brownout_threshold, threshold_topic
from .reduce.stats import US_PER_S
from .scan_loop_can import can_check, counter_topics, loop_check, loop_topics
from .scan_roles import (
    LINK_SIGNALS,
    Choice,
    ScanTopic,
    battery_choice,
    brownout_choice,
    link_choices,
)
from .scan_rows import Row, Window, finite_numbers, text_lines
from .swerve import pick_pair

LOW_VOLTS = 10.0  # a resting battery should be higher; a load pulls it down
MIN_SILENT_UPDATES = 100  # a topic with fewer updates is event-driven; its silence says nothing
MIN_SILENT_S = 10.0
MANY_STOPPED = 5  # this many signals stopping early is read as one cause, not several faults
MANY_ENABLES = 6  # more enabled periods than this in one log is worth a look
MAX_EXAMPLES = 3
LINK_LIMITS = {"packet_loss_pct": 5.0, "trip_ms": 100.0, "cpu_pct": 90.0}  # a peak over this is a med flag
if set(LINK_LIMITS) != {signal.label for signal in LINK_SIGNALS}:  # not assert: python -O would drop it, and a missing limit crashes the scan
    raise RuntimeError("every link signal needs a peak limit")
FRACTION_LABELS = ("cpu_pct",)  # a SystemStats topic may be a 0-1 fraction (assumed, not seen on a real match log); the Driver Station log is percent
ALERT_LEVELS = {"errors": "error", "warnings": "warning"}  # the leaves of WPILib's `/SmartDashboard/Alerts/*` text arrays; `infos` is neither
_NUMBER = re.compile(r"\d+(\.\d+)?")
_ERROR_WORD = re.compile(r"\b(?:error|fault|exception)s?\b")  # whole words: "default" is not a fault

Visible = list[tuple[ScanTopic, str]]  # (topic, lower-case name) of the topics a check may look at, built once per scan
TopicRows = Mapping[str, Sequence[Row]]  # topic name -> its rows


@dataclass(frozen=True)
class ScanContext:
    """The facts about the source that a scan needs besides the rows."""

    end_us: int
    duration_s: float
    origin_us: int  # what time zero is, in the rows' clock
    label: str  # a short name for time zero, shown as `t0`
    windows: Sequence[Window] = ()  # the enabled periods; empty when unknown or never enabled
    enabled_known: bool = True  # False when the source cannot say when the robot was enabled (a live recording)
    enabled_note: str = "no Driver Station data, so the robot's enabled periods are unknown"
    cut_short_note: str | None = None  # set when the source ended abruptly (a log cut short)
    check_stopped: bool = True  # a recording too short to tell a stopped signal from a quiet one turns this off


@dataclass(frozen=True)
class ScanPlan:
    """The topics a scan will read, and the topic chosen for each role."""

    visible: Visible
    text_names: list[str]
    battery: Choice
    browned: Choice
    threshold: ScanTopic | None  # where the robot publishes its brownout setting, if it does
    links: dict[str, Choice]
    full_loop: ScanTopic | None
    user_loop: ScanTopic | None
    loop_names: list[str]
    buses: dict[str, dict[str, ScanTopic]]

    @property
    def names(self) -> list[str]:
        """Every topic whose rows the checks read, once each."""
        loops = [t for t in (self.full_loop, self.user_loop) if t is not None]
        wanted = [*self.text_names, *(t.name for t in self.battery.topics), *(t.name for t in self.browned.topics), *([self.threshold.name] if self.threshold else []),
                  *(t.name for choice in self.links.values() for t in choice.topics), *(t.name for t in loops),
                  *(t.name for fields in self.buses.values() for t in fields.values())]
        return list(dict.fromkeys(wanted))


def _nothing_found(out: dict[str, Any]) -> str:
    """The flag line when nothing was flagged: it names the checks that could not run, so a quiet scan is not read as a clean robot."""
    skipped = [name for name, block in out.items() if isinstance(block, dict) and block.get("checked") is False]
    if not skipped:
        return "none found by these checks"
    return f"none found, but {', '.join(skipped)} could not be checked (see each one's why)"


def plan(topics: Sequence[ScanTopic], text_names: Sequence[str], known: dict[str, ScanTopic], battery_topic: str | None = None, not_found_hint: str = "",
         *, packet_loss: str | None = None, trip: str | None = None, cpu: str | None = None) -> ScanPlan:
    """Choose the topics to read. `topics` are the ones a check may look at, `known` is every topic by name (an explicit name may be a hidden one).
    Raises ScanError for a named topic that is missing or not a number."""
    visible: Visible = [(t, t.name.lower()) for t in topics]
    shown = list(topics)
    full_loop, user_loop, loop_names = loop_topics(shown)
    return ScanPlan(visible, list(text_names), battery_choice(shown, battery_topic, known, not_found_hint), brownout_choice(shown), threshold_topic(shown),
                    link_choices(shown, known, not_found_hint, packet_loss=packet_loss, trip=trip, cpu=cpu), full_loop, user_loop, loop_names, counter_topics(shown))


def _is_bool(topic: ScanTopic) -> bool:
    return topic.type_str == "boolean"


def _numbers(rows: TopicRows, topic: ScanTopic) -> list[Row]:
    return finite_numbers(rows[topic.name])


def _held_s(rows: Sequence[Row], end_us: int, *tests: Callable[[Any], bool]) -> list[float]:
    """For each test, the seconds the held value passed it (each update holds until the next, the last until the log ends)."""
    if not rows:
        return [0.0 for _ in tests]
    ends = [r[0] for r in rows[1:]]
    ends.append(end_us)
    return [sum(max(0, nxt - t) for (t, v), nxt in zip(rows, ends, strict=True) if test(v)) / US_PER_S for test in tests]


def _messages(rows: TopicRows, names: list[str], origin: int) -> tuple[dict[str, Any], list[str]]:
    if not names:
        return {"checked": False, "why": "no text topics"}, []
    errors: list[tuple[float, str]] = []
    warnings: list[tuple[float, str]] = []
    overruns: list[float] = []
    repeats: Counter[str] = Counter()
    first_text: dict[str, str] = {}
    for name in names:
        # WPILib Alerts: the level is the topic (`.../Alerts/errors`), not a word in the text, so every entry of a text array counts
        level = ALERT_LEVELS.get(name.lower().rsplit("/", 1)[-1]) if "/alerts/" in name.lower() else None
        if level and not any(isinstance(v, (list, tuple)) for _, v in rows[name]):
            level = None  # a plain text topic that happens to be called `errors` is judged by its words
        for t, text in text_lines(rows[name]):
            low, at = text.lower(), round((t - origin) / US_PER_S, 1)
            if "overrun" in low:
                overruns.append(at)
            elif _ERROR_WORD.search(low) or level == "error":
                errors.append((at, text))
            elif "warn" in low or level == "warning":
                warnings.append((at, text))
            else:
                continue
            key = _NUMBER.sub("#", text)[:80]
            repeats[key] += 1
            first_text.setdefault(key, text[:100])
    errors.sort()
    warnings.sort()
    out: dict[str, Any] = {"errors": len(errors), "warnings": len(warnings), "overruns": len(overruns),
                           "lines": sum(len(rows[name]) for name in names), "searched": names[:MAX_EXAMPLES] + ([f"+{len(names) - MAX_EXAMPLES} more"] if len(names) > MAX_EXAMPLES else [])}
    if errors:
        out["first_errors"] = [[t, s[:120]] for t, s in errors[:MAX_EXAMPLES]]
    if warnings:
        out["first_warnings"] = [[t, s[:120]] for t, s in warnings[:MAX_EXAMPLES]]
    if overruns:
        out["first_overrun_s"] = overruns[0]
    top = [[n, first_text[key]] for key, n in repeats.most_common(MAX_EXAMPLES) if n >= 5]
    if top:
        out["repeated"] = top  # the same line again and again: a noisy fault, not many different ones
    flags = []
    if errors:
        flags.append(f"high: {len(errors)} error(s); first at {errors[0][0]} s: {errors[0][1][:80]}")
    if overruns:
        flags.append(f"med: {len(overruns)} loop overrun message(s); first at {overruns[0]} s")
    if warnings:
        flags.append(f"low: {len(warnings)} warning(s); first at {warnings[0][0]} s: {warnings[0][1][:80]}")
    return out, flags


def _battery(end_us: int, rows: TopicRows, battery_pick: Choice, browned_pick: Choice, origin: int, threshold: tuple[float, str]) -> tuple[dict[str, Any], list[str]]:
    flags: list[str] = []
    out: dict[str, Any] = {}
    brownout_v, basis = threshold
    battery: ScanTopic | None = battery_pick.topics[0] if battery_pick.topics else None
    browned = browned_pick.topics
    if battery:
        every = _numbers(rows, battery)
        readings = [(t, v) for t, v in every if float(v) > 0]  # 0 V is no battery (bench or simulation), not a brownout
        if not every:
            out["battery"] = {"checked": False, "topic": battery.name, "why": "the battery topic has no numeric readings"}
        elif readings:
            at_us, low = min(readings, key=lambda r: r[1])
            at = round((at_us - origin) / US_PER_S, 1)
            under, brown = _held_s(every, end_us, lambda v: 0 < v < LOW_VOLTS, lambda v: 0 < v < brownout_v)  # a 0 V stretch is not sag
            out["battery"] = {"topic": battery.name, "chosen_by": battery_pick.by, "min_v": round(low, 2), "min_at_s": at, "below_10v_s": round(under, 1), "below_brownout_s": round(brown, 1), "brownout_v": brownout_v, "brownout_basis": basis}
            if battery_pick.others:
                out["battery"]["others"] = battery_pick.others  # other topics that could be the battery: confirm which one is
            if low < brownout_v:
                flags.append(f"high: battery fell to {low:.1f} V at {at} s, below the {brownout_v:g} V brownout setting ({basis.split(' (')[0].split(':')[0]})")
            elif low < LOW_VOLTS:
                flags.append(f"med: battery fell to {low:.1f} V at {at} s; {under:.1f} s below 10 V")
        else:
            out["battery"] = {"checked": False, "topic": battery.name, "why": "battery reads 0 V (no battery connected?)"}
    else:
        out["battery"] = {"checked": False, "why": "no topic follows a battery name (a leaf BatteryVoltage, or Voltage under PowerDistribution, PDH, PDP or Battery)"}
        if battery_pick.others:
            out["battery"] |= {"candidates": battery_pick.others, "hint": "not used, a name is not proof; pass battery=<topic> to scan with one"}
    seen = {}
    for topic in browned:
        flag_rows = [r for r in rows[topic.name] if isinstance(r[1], bool)]
        if (secs := _held_s(flag_rows, end_us, bool)[0]) > 0:
            seen[topic.name] = round(secs, 1)
    if seen:
        out["brownout_s"] = seen
        flags.append(f"high: brownout flag true for {max(seen.values())} s ({next(iter(seen))})")
    elif browned:
        out["brownout_s"] = 0
    elif browned_pick.others:
        out["brownout_candidates"] = browned_pick.others  # named like a brownout flag but not a known one, so not used
    return out, flags


def _link(rows: TopicRows, links: dict[str, Choice]) -> tuple[dict[str, Any], list[str]]:
    out: dict[str, Any] = {}
    used: dict[str, str] = {}
    chosen: dict[str, str] = {}
    others: dict[str, list[str]] = {}
    candidates: dict[str, list[str]] = {}
    flags: list[str] = []
    for label, choice in links.items():
        if not choice.topics:
            if choice.others:
                candidates[label] = choice.others  # a suggestive name is not the signal
            continue
        topic = choice.topics[0]
        if not (values := _numbers(rows, topic)):
            continue
        peak = max(float(v) for _, v in values)
        if label in FRACTION_LABELS and topic.unit != "%" and peak <= 1.0 and "systemstats" in topic.name.lower():
            peak *= 100  # only SystemStats names are read as fractions: a unit-less percent below 1 stays as logged
        out[label] = round(peak, 1)
        used[label] = topic.name
        chosen[label] = choice.by
        if choice.others:
            others[label] = choice.others
        if peak > LINK_LIMITS[label]:
            flags.append(f"med: {label} peaked at {round(peak, 1)} ({topic.name})")
    if not out:
        out["checked"] = False
        out["why"] = "no Driver Station or SystemStats link topics"
    else:
        out["from"] = used
        out["chosen_by"] = chosen  # convention or an explicit name; a word in the name is not a choice
        if others:
            out["others"] = others
    if candidates:
        out["candidates"] = candidates
        out["hint"] = "not used, a name is not proof; pass packet_loss=, trip= or cpu= to scan with one"
    return out, flags


def _silent(visible: Visible, ctx: "ScanContext") -> tuple[list[list[Any]], list[str]]:
    """Busy topics whose last update came well before the recording ended."""
    limit_us = max(MIN_SILENT_S, ctx.duration_s * 0.1) * US_PER_S
    stopped = sorted((t for t, _ in visible if (t.is_numeric or _is_bool(t)) and t.updates >= MIN_SILENT_UPDATES and t.last_us is not None
                      and ctx.end_us - t.last_us > limit_us), key=lambda t: -t.updates)
    rows = [[t.name, round((t.last_us - ctx.origin_us) / US_PER_S, 1)] for t in stopped[:MAX_EXAMPLES]]  # type: ignore[operator]
    if not rows:
        return rows, []
    if len(stopped) >= MANY_STOPPED:  # a test sequence that finished, or an idle subsystem, stops many signals together: not that many faults
        return rows, [f"low: {len(stopped)} busy signals stopped early (e.g. {rows[0][0]} at {rows[0][1]} s); this many together is usually a finished test sequence or an idle subsystem"]
    return rows, [f"med: {len(stopped)} busy signal(s) stopped early, e.g. {rows[0][0]} at {rows[0][1]} s"]


def run(plan: ScanPlan, rows: TopicRows, ctx: ScanContext) -> dict[str, Any]:
    """The usual trouble: `flags` ranked high to low, then the numbers behind them. Times are seconds after `ctx.origin_us` (`t0` says what that is)."""
    out: dict[str, Any] = {"t0": ctx.label, "duration_s": round(ctx.duration_s, 1)}
    if ctx.enabled_known:
        out["enabled_periods"] = len(ctx.windows)
    flags: list[str] = []
    if ctx.cut_short_note:
        flags.append(f"med: {ctx.cut_short_note}")
    if len(ctx.windows) > MANY_ENABLES:
        flags.append(f"med: the robot was enabled {len(ctx.windows)} times (repeated enable/disable or mode changes)")
    if not ctx.windows:
        flags.append(f"low: {ctx.enabled_note}")
    out["messages"], more = _messages(rows, plan.text_names, ctx.origin_us)
    flags += more
    power, more = _battery(ctx.end_us, rows, plan.battery, plan.browned, ctx.origin_us, brownout_threshold(plan.threshold, rows[plan.threshold.name] if plan.threshold else ()))
    out.update(power)
    flags += more
    out["link"], more = _link(rows, plan.links)
    flags += more
    out["loop"], more = loop_check(rows, plan.full_loop, plan.user_loop, plan.loop_names, ctx.windows)
    flags += more
    can_rows, more = can_check(rows, plan.buses, ctx.windows)
    if can_rows:
        out["can_bus"] = can_rows
    flags += more
    if ctx.check_stopped:
        silent, more = _silent(plan.visible, ctx)
        if silent:
            out["stopped_early"] = silent
        flags += more
    order = {"high": 0, "med": 1, "low": 2}
    out["flags"] = sorted(flags, key=lambda f: (order[f.split(":", 1)[0]], "brownout flag" not in f)) or [_nothing_found(out)]  # a brownout leads its tier
    out["not_checked"] = "wiring, mechanisms, the drivetrain and signals not named above: query them directly"
    swerve = pick_pair({t.name: t.type_str for t, _ in plan.visible})
    if swerve.measured and swerve.setpoint:
        out["swerve_logged"] = f"{swerve.measured} and {swerve.setpoint}: run the swerve check on them"
    return out
