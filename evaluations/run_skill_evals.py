"""Run the skill evaluations: real headless Claude Code sessions with the whole plugin, against a WPILib physics simulation.

Each scenario (see `skill_eval_core.SCENARIOS`) asks a question the way a student would and grades what happened: the skill it picked,
the tools it called, its cleanup, what its answer names, and for tuning, whether the gains it chose work when this script tries them on
the simulation itself. Needs a WPILib 2027 install (its JDK), the Claude Code CLI logged in, and the Gradle wrapper of any 2027 robot
project (VS Code's "Create a new project" makes one):

    uv run --project plugins/frc python evaluations/run_skill_evals.py --gradle-from C:/path/to/any/2027/project
    uv run --project plugins/frc python evaluations/run_skill_evals.py --gradle-from ... --only tune_arm triage --repeat 3

Each run is a real model session and costs money (about $0.10-0.50 each; `--budget` caps one run). The robot in `evaluations/sim_robot`
starts with poor gains and can drive a routine with known faults. Work files go to `evaluations/.skill_eval_work/` (git-ignored); the
report to `evaluations/last_skill_eval.md` and `.json`. Only one simulation runs at a time, on port 5810: stop your own first.

The plugin copy has no PreToolUse hook: headless, nobody can answer its "ask", so every write would be denied. That copy is used only here.
"""

import argparse
import asyncio
import contextlib
import json
import os
import shutil
import socket
import subprocess  # nosec B404 - runs uv and the claude CLI with fixed argument lists, never a shell
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval_common import ROOT
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from skill_eval_core import (
    SCENARIOS,
    Scenario,
    Trace,
    grade,
    last_written,
    markdown,
    not_run,
    parse_trace,
    summarize,
)

from frc_mcp_wpilib.files import write_atomic

WORK = ROOT / "evaluations" / ".skill_eval_work"
ROBOT = ROOT / "evaluations" / "sim_robot"
SERVERS = ("nt4", "sim", "wpilog", "vscode")  # the servers the scenarios need; the others only cost tokens
NT_PORT = 5810
GOOD_GAINS = {"Arm/kG": 0.19, "Arm/kP": 0.16, "Shooter/kV": 0.00197, "Shooter/kP": 0.003}
LOG_SECONDS = 25


@dataclass(frozen=True)
class Tuned:
    """How the evaluation checks a tuned mechanism: the steps it makes itself, and the largest final error it accepts."""

    prefix: str
    goal: str
    measurement: str
    setpoint: str
    steps: tuple[float, ...]
    max_final_error: float


TUNED = {"arm": Tuned("/Tunables/Arm/", "/Tunables/Arm/GoalDeg", "/Arm/PositionDeg", "/Arm/SetpointDeg", (60.0, 0.0), 1.5),
         "shooter": Tuned("/Tunables/Shooter/", "/Tunables/Shooter/GoalRPM", "/Shooter/VelocityRPM", "/Shooter/SetpointRPM", (3000.0,), 45.0)}
MAX_OVERSHOOT_PCT, MAX_RISE_S = 10.0, 1.5


def server(name: str, env: dict[str, str]) -> Client:
    """A client for one of this environment's own servers (the evaluation's hands, separate from the plugin copy the model uses)."""
    command = shutil.which(name, path=str(Path(sys.executable).parent))
    if command is None:
        raise SystemExit(f"{name} is not installed here; run `uv sync --project plugins/frc` first.")
    return Client(StdioTransport(command=command, args=[], env={**os.environ, **env}))


async def tool(client: Client, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    result = await client.call_tool(name, args or {}, raise_on_error=False)
    text = str(getattr(result.content[0], "text", "{}")) if result.content else "{}"
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"error": text}


def port_open() -> bool:
    with contextlib.closing(socket.socket()) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", NT_PORT)) == 0


def wait_port_free(seconds: float = 60) -> bool:
    deadline = time.monotonic() + seconds
    while port_open():
        if time.monotonic() > deadline:
            return False
        time.sleep(1)
    return True


class Sim:
    """The evaluation's own simulation of the work project, with an NT4 client that may write /Tunables/."""

    def __init__(self, project: Path):
        self.sim = server("mcp-wpilib-sim", {"SIM_PROJECT_DIR": str(project)})
        self.nt = server("mcp-wpilib-nt4", {"NT4_HOST": "127.0.0.1", "NT4_ALLOW_WRITES": "1", "NT4_WRITE_PREFIXES": "/Tunables/"})
        self._closed = False

    async def __aenter__(self) -> "Sim":
        await self.sim.__aenter__()
        await self.nt.__aenter__()
        started = await tool(self.sim, "sim_start", {"wait_s": 300})
        if started.get("state") != "ready":
            await self.__aexit__(None, None, None)
            raise RuntimeError(f"the simulation did not start: {started}")
        await asyncio.sleep(2)
        return self

    async def set(self, values: dict[str, float]) -> None:
        for key, value in values.items():
            topic = key if key.startswith("/") else f"/Tunables/{key}"
            await tool(self.nt, "nt4_set_value", {"topic": topic, "value": value})

    async def __aexit__(self, *exc: object) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            await tool(self.nt, "nt4_connection", {"action": "disconnect"})
        with contextlib.suppress(Exception):
            await tool(self.sim, "sim_stop")
        await self.nt.__aexit__(None, None, None)
        await self.sim.__aexit__(None, None, None)


def prepare(gradle_from: Path) -> tuple[Path, Path]:
    """The work project (the sim robot plus a Gradle wrapper) and the plugin copy, with its environment synced."""
    project, plugin = WORK / "project", WORK / "plugin"
    for old in (project, plugin):
        if old.exists():
            shutil.rmtree(old)  # fails loudly if a shell or editor still has the folder open (Windows)
    shutil.copytree(ROBOT, project)
    for name in ("gradlew", "gradlew.bat"):
        shutil.copy2(gradle_from / name, project / name)
    shutil.copytree(gradle_from / "gradle", project / "gradle")
    shutil.copytree(ROOT / "plugins" / "frc", plugin, ignore=shutil.ignore_patterns(".venv", "__pycache__", "pytest-output"))
    hooks_file = plugin / "hooks" / "hooks.json"
    hooks = json.loads(hooks_file.read_text(encoding="utf-8"))
    hooks["hooks"].pop("PreToolUse", None)
    write_atomic(hooks_file, json.dumps(hooks, indent=2) + "\n")
    subprocess.run(["uv", "sync", "--project", str(plugin), "--frozen", "--no-dev", "--python", "3.13", "--quiet"], check=True)  # nosec B603 B607
    return project, plugin


def configure(plugin: Path, project: Path, writes: bool) -> None:
    """The plugin copy's servers: only the ones the scenarios need, with fixed settings (no user_config to fill in headless)."""
    original = json.loads((ROOT / "plugins" / "frc" / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    env = {"nt4": {"NT4_HOST": "127.0.0.1", **({"NT4_ALLOW_WRITES": "1", "NT4_WRITE_PREFIXES": "/Tunables/"} if writes else {"NT4_READ_ONLY": "0"})},
           "sim": {"SIM_PROJECT_DIR": str(project)}, "wpilog": {"WPILOG_DIR": str(project)}, "vscode": {"VSCODE_PROJECT_DIR": str(project)}}
    servers = {key: {**original[key], "env": env[key]} for key in SERVERS}
    write_atomic(plugin / ".mcp.json", json.dumps({"mcpServers": servers}, indent=2) + "\n")


def robot_logs(folder: Path) -> list[Path]:
    """The logs DataLogManager wrote: WPILIB_<time>.wpilog from 2027 (FRC_<time>.wpilog before)."""
    return [*folder.glob("WPILIB_*.wpilog"), *folder.glob("FRC_*.wpilog")]


async def record_logs(project: Path) -> None:
    """logs/good.wpilog (good gains, no faults) and logs/bad.wpilog (faults on, arm kP 0.6), recorded from the robot's own DataLogManager."""
    logs = project / "logs"
    shutil.rmtree(logs, ignore_errors=True)
    for name, extra in (("good", {}), ("bad", {"Arm/kP": 0.6, "Demo/Faults": 1.0})):
        async with Sim(project) as sim:
            await sim.set({**GOOD_GAINS, **extra, "Demo/Script": 1.0})
            await asyncio.sleep(LOG_SECONDS)
        newest = max(robot_logs(logs), key=lambda p: p.stat().st_mtime)
        newest.rename(logs / f"{name}.wpilog")
        wait_port_free()


def tidy_logs(project: Path) -> None:
    """Keep only good.wpilog and bad.wpilog, so 'the newest log' means bad.wpilog in every scenario."""
    for extra in robot_logs(project / "logs"):
        extra.unlink(missing_ok=True)
    bad = project / "logs" / "bad.wpilog"
    if bad.exists():
        os.utime(bad)


def run_claude(scenario: Scenario, project: Path, plugin: Path, model: str | None, budget: float, user_setup: bool) -> Trace:
    allowed = ["Skill", "Agent", "Read", "Grep", "Glob", *(f"mcp__plugin_frc-toolkit_{key}" for key in SERVERS)]
    # Without user settings the run sees only this plugin and Claude Code's own skills, as on a student's fresh install, and
    # not the plugins the person running the evaluation has installed (seen: 195 skills, two of them also named "triage").
    isolate = [] if user_setup else ["--setting-sources", "project"]
    argv = ["claude", "-p", "--plugin-dir", str(plugin), *isolate, "--permission-mode", "dontAsk", "--allowedTools", *allowed,
            "--max-budget-usd", str(budget), "--output-format", "stream-json", "--verbose", *(["--model", model] if model else []), scenario.prompt]
    try:
        done = subprocess.run(argv, cwd=project, capture_output=True, text=True, encoding="utf-8", timeout=1200, check=False)  # nosec B603 B607
    except subprocess.TimeoutExpired:
        return Trace(error="timed out after 20 minutes")
    trace = parse_trace(done.stdout.splitlines())
    if not trace.answer and not trace.error:
        trace.error = f"no result (exit {done.returncode}): {done.stderr.strip()[-300:]}"
    return trace


async def verify_gains(project: Path, kind: str, trace: Trace) -> tuple[bool, str]:
    """Put the gains it settled on into a fresh simulation and step the mechanism ourselves."""
    spec = TUNED[kind]
    gains = {topic: value for topic, value in last_written(trace, spec.prefix).items() if topic != spec.goal}
    if not gains:
        return False, "it wrote no gains"
    async with Sim(project) as sim:
        await sim.set(gains)
        await asyncio.sleep(1)
        problems, seen = [], []
        for value in spec.steps:
            out = await tool(sim.nt, "nt4_step", {"topic": spec.goal, "value": value, "measurement": spec.measurement,
                                                  "setpoint": spec.setpoint, "duration_s": 4})
            step = out.get("step", {})
            seen.append(step or out)
            if not step:
                problems.append(f"no step to {value}: {out.get('reason') or out}")
                continue
            if abs(step["final_error"]) > spec.max_final_error:
                problems.append(f"final error {step['final_error']} at {value}")
            if step["overshoot_pct"] > MAX_OVERSHOOT_PCT:
                problems.append(f"overshoot {step['overshoot_pct']}% at {value}")
            if step.get("rise_s", 99) > MAX_RISE_S:
                problems.append(f"rise {step.get('rise_s', 'never')} at {value}")
        with contextlib.suppress(Exception):
            await tool(sim.nt, "nt4_release_publisher", {"topic": spec.goal})
    detail = f"gains {gains}; " + ("; ".join(problems) if problems else f"steps {[(s.get('rise_s'), s.get('final_error')) for s in seen]}")
    return not problems, detail


async def run_one(scenario: Scenario, project: Path, plugin: Path, args: argparse.Namespace) -> dict[str, Any]:
    configure(plugin, project, scenario.writes)
    tidy_logs(project)
    driving: Sim | None = None
    try:
        if scenario.setup == "driving":
            driving = Sim(project)
            await driving.__aenter__()
            await driving.set({**GOOD_GAINS, "Demo/Script": 1.0, "Demo/Faults": 1.0})
            await tool(driving.nt, "nt4_connection", {"action": "disconnect"})  # its values stay; the model connects on its own
        trace = await asyncio.to_thread(run_claude, scenario, project, plugin, args.model, args.budget, args.user_setup)
    finally:
        if driving is not None:
            await driving.__aexit__(None, None, None)
    if why := not_run(trace):
        return {"not_run": why}
    result = grade(scenario, trace)
    left = not wait_port_free(30)
    result["checks"]["nothing left running"] = {"ok": not left, "detail": "port 5810 still open after the run" if left else "port free"}
    if scenario.verify:
        ok, detail = (await verify_gains(project, scenario.verify, trace)) if not left else (False, "skipped: a simulation was left running")
        result["checks"]["gains work on the sim"] = {"ok": ok, "detail": detail}
        wait_port_free()
    result["passed"] = all(r["ok"] for r in result["checks"].values())
    result["answer"] = trace.answer[-1500:]
    result["calls"] = [c.tool + (f":{c.args['skill']}" if c.tool == "Skill" else "") for c in trace.calls]  # to explain a failure without a rerun
    return result


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--gradle-from", type=Path, required=True, help="a WPILib 2027 robot project to copy the Gradle wrapper from")
    parser.add_argument("--only", nargs="+", choices=[s.name for s in SCENARIOS], help="run only these scenarios")
    parser.add_argument("--repeat", type=int, default=1, help="runs of each scenario (models vary from run to run)")
    parser.add_argument("--model", help="the model for claude -p (default: the CLI's)")
    parser.add_argument("--user-setup", action="store_true",
                        help="also load your own installed plugins and settings (a crowded setup), instead of this plugin alone")
    parser.add_argument("--budget", type=float, default=3.0, help="the most one run may cost, in dollars")
    args = parser.parse_args()
    if port_open():
        print(f"Something already listens on port {NT_PORT}: stop your simulation first.", file=sys.stderr)
        return 2
    chosen = [s for s in SCENARIOS if not args.only or s.name in args.only]
    project, plugin = prepare(args.gradle_from.resolve())
    if any(s.setup == "logs" for s in chosen):
        print("recording good and bad logs...", flush=True)
        await record_logs(project)
    runs: list[dict[str, Any]] = []
    stopped: str | None = None
    for repeat in range(1, args.repeat + 1):
        for scenario in chosen:
            if stopped:
                break
            print(f"{scenario.name} #{repeat}...", end=" ", flush=True)
            result = {"scenario": scenario.name, "repeat": repeat, **await run_one(scenario, project, plugin, args)}
            if "not_run" in result:  # an account or service limit: the rest would fail the same way, and none of it says anything about a skill
                stopped = result["not_run"]
                print(f"NOT RUN: {stopped}", flush=True)
                break
            runs.append(result)
            failed = [label for label, r in result["checks"].items() if not r["ok"]]
            print("pass" if result["passed"] else f"FAIL {failed}", f"(${result['cost_usd']})", flush=True)
    summary = summarize(runs)
    if stopped:
        summary["stopped"] = f"stopped early, the rest not run: {stopped}"
    write_atomic(ROOT / "evaluations" / "last_skill_eval.json", json.dumps({"summary": summary, "runs": runs}, indent=2) + "\n")
    write_atomic(ROOT / "evaluations" / "last_skill_eval.md", markdown(summary, runs) + "\n")
    print(f"{summary['passed']}/{summary['runs']} runs passed; report: evaluations/last_skill_eval.md" + (f"; {summary['stopped']}" if stopped else ""))
    return 3 if stopped else 0 if summary["passed"] == summary["runs"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
