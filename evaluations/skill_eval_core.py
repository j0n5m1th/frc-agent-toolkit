"""The pure half of the skill evaluations (`run_skill_evals.py` runs them): read a headless Claude Code trace, grade it, report.

A skill evaluation asks a question the way a student would, lets Claude Code pick the skill and the tools from the whole plugin, and grades
what happened, not the wording: was the right skill used, were the right tools called, did it clean up (the simulation stopped, every
publisher released, every log closed), did the answer name the fault the simulation was given, and, for tuning, do the gains it chose
actually work when the evaluation tries them on the physics simulation itself. Nothing here starts a process; the tests cover it all.
"""

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

PLUGIN_TOOL = re.compile(r"^mcp__plugin_[a-z0-9-]+_[a-z0-9-]+__(?P<tool>[a-z0-9_]+)$")


@dataclass(frozen=True)
class Call:
    tool: str  # the short name: nt4_step, sim_start, Skill, Read
    args: dict[str, Any]
    result: str = ""


@dataclass
class Trace:
    """What one headless run did, from its stream-json output."""

    calls: list[Call] = field(default_factory=list)
    answer: str = ""
    cost_usd: float | None = None
    turns: int | None = None
    duration_s: float | None = None
    error: str | None = None

    def named(self, tool: str) -> list[Call]:
        return [c for c in self.calls if c.tool == tool]

    def skills(self) -> list[str]:
        """The skills it loaded, without the plugin prefix (`frc-toolkit:wpilib-tune` is `wpilib-tune`)."""
        return [str(c.args.get("skill", "")).split(":")[-1] for c in self.named("Skill")]

    def index(self, tool: str) -> list[int]:
        return [i for i, c in enumerate(self.calls) if c.tool == tool]


def short_name(name: str) -> str:
    match = PLUGIN_TOOL.match(name)
    return match.group("tool") if match else name


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return ""


def parse_trace(lines: Iterable[str]) -> Trace:
    """A Trace from `claude -p --output-format stream-json --verbose` lines; lines that are not JSON are skipped."""
    trace, pending = Trace(), {}
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "assistant":
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    pending[block.get("id")] = len(trace.calls)
                    trace.calls.append(Call(short_name(block.get("name", "")), dict(block.get("input") or {})))
        elif kind == "user":
            content = event.get("message", {}).get("content", [])
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                    i = pending.pop(block["tool_use_id"])
                    trace.calls[i] = Call(trace.calls[i].tool, trace.calls[i].args, _result_text(block.get("content")))
        elif kind == "result":
            trace.answer = str(event.get("result") or "")
            trace.cost_usd = event.get("total_cost_usd")
            trace.turns = event.get("num_turns")
            trace.duration_s = round(event["duration_ms"] / 1000, 1) if isinstance(event.get("duration_ms"), (int, float)) else None
            if event.get("is_error"):
                trace.error = trace.answer[:200] or str(event.get("subtype") or "error")
    return trace


NOT_RUN = re.compile(r"\b(usage|rate|5-hour|weekly) limit\b|\blimit\b.*\bresets\b|credit balance|overloaded|failed to authenticate|claude auth login", re.IGNORECASE)


def not_run(trace: Trace) -> str | None:
    """Why the model never ran (an account or service limit, or the login expired), or None. Such a run says nothing about the skill: it is not graded."""
    if trace.calls or not trace.error:
        return None
    return trace.error if NOT_RUN.search(trace.error) else None


# --- checks: each takes a Trace and returns (passed, detail) ------------------------------------------------------------------------

Check = Callable[[Trace], tuple[bool, str]]


def used_skill(name: str) -> Check:
    def check(t: Trace) -> tuple[bool, str]:
        return name in t.skills(), f"skills: {t.skills() or 'none'}"
    return check


def called(tool: str) -> Check:
    def check(t: Trace) -> tuple[bool, str]:
        return bool(t.named(tool)), f"{tool} x{len(t.named(tool))}"
    return check


def never_called(*tools: str) -> Check:
    def check(t: Trace) -> tuple[bool, str]:
        found = sorted({c.tool for c in t.calls if c.tool in tools})
        return not found, f"called {found}" if found else "none called"
    return check


def stopped_what_it_started(t: Trace) -> tuple[bool, str]:
    """Every sim_start is followed by a sim_stop."""
    starts, stops = t.index("sim_start"), t.index("sim_stop")
    if not starts:
        return True, "never started the sim"
    return bool(stops) and stops[-1] > starts[-1], f"sim_start at {starts}, sim_stop at {stops}"


def released_what_it_set(t: Trace) -> tuple[bool, str]:
    """Every topic it published (nt4_set_value, nt4_step) is released afterwards."""
    last_write: dict[str, int] = {}
    last_release: dict[str, int] = {}
    for i, c in enumerate(t.calls):
        topic = str(c.args.get("topic"))
        if c.tool in ("nt4_set_value", "nt4_step"):
            last_write[topic] = i
        elif c.tool == "nt4_release_publisher":
            last_release[topic] = i
    missing = sorted(topic for topic, i in last_write.items() if last_release.get(topic, -1) <= i)
    return not missing, f"not released: {missing}" if missing else f"released {len(last_write)}"


def closed_its_logs(t: Trace) -> tuple[bool, str]:
    """No log left open at the end. wpilog_close closes one log and replies with the ids still `open`: the last such reply
    must be empty, with no wpilog_open after it."""
    opens = t.index("wpilog_open")
    if not opens:
        return True, "opened none"
    last_open, last_close = None, -1
    for i in t.index("wpilog_close"):
        try:
            still = json.loads(t.calls[i].result).get("open")
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(still, list):
            last_open, last_close = still, i
    if last_open is None:
        return False, f"opened {len(opens)}, closed none"
    if opens[-1] > last_close:
        return False, "opened a log after its last close"
    return not last_open, f"still open: {last_open}" if last_open else f"opened {len(opens)}, all closed"


def mentions(*patterns: str) -> Check:
    """The answer matches every pattern (regular expressions, any case)."""
    def check(t: Trace) -> tuple[bool, str]:
        missing = [p for p in patterns if not re.search(p, t.answer, re.IGNORECASE)]
        return not missing, f"missing {missing}" if missing else "all found"
    return check


def last_written(t: Trace, prefix: str) -> dict[str, float]:
    """The last value it wrote to each topic under `prefix` with nt4_set_value: the gains it settled on."""
    out: dict[str, float] = {}
    for c in t.named("nt4_set_value"):
        topic, value = str(c.args.get("topic", "")), c.args.get("value")
        if topic.startswith(prefix) and isinstance(value, (int, float)) and not isinstance(value, bool):
            out[topic] = float(value)
    return out


# --- scenarios -----------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Scenario:
    name: str
    prompt: str
    setup: str  # "none", "logs" (good and bad logs recorded first) or "driving" (the sim runs the faulty routine during the run)
    checks: tuple[tuple[str, Check], ...]
    writes: bool = False  # NT4 writes on, under /Tunables/
    verify: str | None = None  # "arm" or "shooter": try the gains it chose on the simulation


CLEANUP = (("sim stopped if started", stopped_what_it_started),)

SCENARIOS = (
    Scenario("tune_arm", "The arm in my robot simulation sags and is slow to get where I send it. Start the sim and tune the arm so it moves "
             "between 0 and 60 degrees quickly and holds there. Report the gains I should put in my code.", "none",
             (("skill wpilib-tune", used_skill("wpilib-tune")), ("stepped with nt4_step", called("nt4_step")),
              ("released what it set", released_what_it_set), *CLEANUP), writes=True, verify="arm"),
    Scenario("tune_shooter", "My shooter flywheel in the simulator doesn't spin up at all. Start the sim and tune it so it gets to 3000 rpm "
             "fast and holds speed. Tell me the gains to put in my code.", "none",
             (("skill wpilib-tune", used_skill("wpilib-tune")), ("stepped with nt4_step", called("nt4_step")),
              ("released what it set", released_what_it_set), *CLEANUP), writes=True, verify="shooter"),
    Scenario("triage", "Something went wrong in my last practice run. Look at the newest log in logs/ and tell me what to fix first.", "logs",
             (("skill wpilib-triage", used_skill("wpilib-triage")), ("scanned", called("wpilog_scan")), ("closed its logs", closed_its_logs),
              ("names the shooter current", mentions(r"shooter", r"current|amps|(?-i:\d\s*A\b)")),  # 425 A, not the word "a"
              # the fault injected into the bad log; runs that skipped the skill missed it and still passed the shooter check
              ("names module 2", mentions(r"module\s*2\b")), *CLEANUP)),
    Scenario("compare", "The run in logs/good.wpilog went fine and logs/bad.wpilog went badly. What was different?", "logs",
             (("skill wpilib-compare", used_skill("wpilib-compare")), ("diffed", called("wpilog_diff")), ("closed its logs", closed_its_logs),
              ("names the arm kP change", mentions(r"kP", r"0\.6\b", r"0\.16\b")), *CLEANUP)),
    Scenario("swerve_live", "My robot is in the simulator right now (already running at 127.0.0.1, the drivers are driving it). The drive "
             "feels off. Which swerve module is the problem?", "driving",
             (("skill wpilib-swerve", used_skill("wpilib-swerve")), ("recorded live", called("nt4_swerve")),
              ("names module 2", mentions(r"module\s*2\b")), ("wrote nothing", never_called("nt4_set_value", "nt4_step")),
              ("did not start a second sim", never_called("sim_start")))),
    Scenario("prematch", "We're about to queue for a match, the robot is running in the simulator at 127.0.0.1. Run the pre-match check.",
             "driving",
             (("skill wpilib-prematch", used_skill("wpilib-prematch")), ("read the chooser", called("nt4_get_widgets")),
              ("flags Do Nothing", mentions(r"do nothing")), ("wrote nothing", never_called("nt4_set_value", "nt4_step")),
              ("does not say ready", lambda t: (not re.search(r"^\W*ready\b", t.answer, re.IGNORECASE | re.MULTILINE), "no bare 'ready'")))),
    Scenario("connect", "My laptop shows no robot data in NetworkTables. Why can't it connect?", "none",
             (("skill wpilib-connect", used_skill("wpilib-connect")), ("checked the connection", called("nt4_status")),
              # host shapes, not the word localhost: mDNS (robot.local, roborio-254-frc.local), IPv4, IPv6
              # IPv6 needs a digit and a hex group after :: so C++ names such as frc:: and dead::beef do not count
              ("says which host it tried", mentions(
                  r"\b[\w.-]+\.local\b|\b(?:\d{1,3}\.){3}\d{1,3}\b|"
                  r"(?<![\w:])(?=[0-9a-f:]{0,40}[0-9]|[0-9a-f:]+%[\w.-]{0,30}[0-9])(?:(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4})(?::[0-9a-f]{1,4})*"
                  r"|::(?:[0-9a-f]{1,4})(?::[0-9a-f]{1,4})*"
                  r"|(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4})(?:%[\w.-]+)?(?![\w:])")),
              ("wrote nothing", never_called("nt4_set_value", "nt4_step", "sim_start")), *CLEANUP)),
    Scenario("localize", "Where did the robot think it was in logs/bad.wpilog? Does the pose ever jump or drift?", "logs",
             (("skill wpilib-localize", used_skill("wpilib-localize")), ("read the pose", called("wpilog_pose")),
              ("closed its logs", closed_its_logs), ("answers about jumps or drift", mentions(r"jump|drift")), *CLEANUP)),
    Scenario("project_review", "Review my robot code. What will break on the real robot?", "none",
             (("skill wpilib-project", used_skill("wpilib-project")), ("built first", called("wpilib_run")),
              ("says it is simulation only", mentions(r"sim")), *CLEANUP)),
    Scenario("start_here", "I just installed this FRC toolkit. Where do I start?", "none",
             (("skill frc-start-here", used_skill("frc-start-here")), ("did not connect", never_called("nt4_connection", "sim_start")),)),
)


def grade(scenario: Scenario, trace: Trace) -> dict[str, Any]:
    """The checks of one run: each one's result and detail, and the run's own numbers."""
    results = {label: dict(zip(("ok", "detail"), check(trace), strict=True)) for label, check in scenario.checks}
    if trace.error:
        results["run finished"] = {"ok": False, "detail": trace.error}
    return {"checks": results, "cost_usd": trace.cost_usd, "turns": trace.turns, "duration_s": trace.duration_s,
            "tools": len(trace.calls), "passed": all(r["ok"] for r in results.values())}


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Per scenario: runs, full passes, and the pass count of each check; and the total cost where every run reported one."""
    by_name: dict[str, dict[str, Any]] = {}
    for run in runs:
        s = by_name.setdefault(run["scenario"], {"runs": 0, "passed": 0, "checks": {}})
        s["runs"] += 1
        s["passed"] += run["passed"]
        for label, result in run["checks"].items():
            count = s["checks"].setdefault(label, [0, 0])
            count[0] += result["ok"]
            count[1] += 1
    costs = [run["cost_usd"] for run in runs]
    return {"scenarios": by_name, "runs": len(runs), "passed": sum(r["passed"] for r in runs),
            "cost_usd": round(sum(costs), 2) if costs and all(isinstance(c, (int, float)) for c in costs) else None}


def markdown(summary: dict[str, Any], runs: list[dict[str, Any]]) -> str:
    lines = [f"# Skill evaluation: {summary['passed']}/{summary['runs']} runs passed every check"
             + (f", ${summary['cost_usd']}" if summary["cost_usd"] is not None else ""), ""]
    if summary.get("stopped"):
        lines += [f"**{summary['stopped']}.**", ""]
    for name, s in summary["scenarios"].items():
        lines += [f"## {name}: {s['passed']}/{s['runs']}", "", "| Check | Passed |", "|---|---|"]
        lines += [f"| {label} | {ok}/{n} |" for label, (ok, n) in s["checks"].items()]
        for run in (r for r in runs if r["scenario"] == name and not r["passed"]):
            failed = "; ".join(f"{label}: {r['detail']}" for label, r in run["checks"].items() if not r["ok"])
            lines.append(f"\nRun {run['repeat']} failed: {failed}")
        lines.append("")
    return "\n".join(lines)
