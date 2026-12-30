#!/usr/bin/env python3
"""Drive one mapped feature through the functional_tests MCP harness and write proof."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from common import (
    REPO_ROOT,
    doctor_exit_acceptable,
    doctor_line_ok,
    fail,
    load_state,
    uv_run,
    write_proof,
)

FUNCTIONAL = REPO_ROOT / "functional_tests"
sys.path.insert(0, str(FUNCTIONAL))
from harness import call, client, is_unknown_tool, tool_names  # noqa: E402  # type: ignore[import-not-found]

FEATURES = ("live-robot", "match-log", "setup-check", "robot-project", "safety-defaults")


def has_exc(value: Any) -> bool:
    """True when the harness error key EXC appears on this value or inside a nested object."""
    if isinstance(value, dict):
        return "EXC" in value or any(has_exc(item) for item in value.values())
    if isinstance(value, list):
        return any(has_exc(item) for item in value)
    return False


def tool_ok(reply: dict[str, Any]) -> bool:
    """Harness errors come back as {'EXC': message}."""
    return not has_exc(reply)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feature", choices=FEATURES)
    parser.add_argument("--run-id", default=os.environ.get("FRC_VERIFY_RUN_ID"))
    return parser.parse_args()


class Proof:
    def __init__(self, run_id: str, feature: str) -> None:
        self.run_id = run_id
        self.feature = feature
        self.steps: list[dict[str, Any]] = []
        self.ok = True

    def record(self, action: str, command: str, observed: Any, passed: bool) -> None:
        step = {"action": action, "command": command, "observed": observed, "passed": passed}
        self.steps.append(step)
        mark = "PASS" if passed else "FAIL"
        print(f"{mark}  {action}")
        if not passed:
            self.ok = False
            print(f"      -> {observed}")

    def save(self) -> Path:
        payload = {"run_id": self.run_id, "feature": self.feature, "ok": self.ok, "steps": self.steps}
        path = write_proof(self.run_id, f"{self.feature}.json", json.dumps(payload, indent=2, default=str) + "\n")
        lines = [f"feature={self.feature}", f"ok={self.ok}"]
        for step in self.steps:
            lines.append(f"{'PASS' if step['passed'] else 'FAIL'}  {step['action']}")
            lines.append(f"  command: {step['command']}")
            lines.append(f"  observed: {json.dumps(step['observed'], default=str)[:2000]}")
        write_proof(self.run_id, f"{self.feature}.txt", "\n".join(lines) + "\n")
        return path


async def drive_live_robot(state: dict[str, Any], proof: Proof) -> None:
    port = int(state["port"])
    check = uv_run(["frc-mcp", "nt4", "check", "--host", "127.0.0.1", "--port", str(port)])
    proof.record(
        "CLI connection check against the practice robot",
        f"uv run --project plugins/frc --python 3.13 frc-mcp nt4 check --host 127.0.0.1 --port {port}",
        {"exit": check.returncode, "stdout": check.stdout, "stderr": check.stderr},
        check.returncode == 0 and "Connected. Discovered" in check.stdout,
    )
    env = {
        "NT4_HOST": "127.0.0.1",
        "NT4_PORT": str(port),
        "NT4_READ_ONLY": "1",
        "NT4_LOG_DIR": state["nt4_logs"],
    }
    async with client("mcp-wpilib-nt4", env) as session:
        connected = await call(session, "nt4_connection")
        proof.record(
            "assistant connects to the practice robot",
            "MCP nt4_connection {}",
            connected,
            connected.get("connected") is True,
        )
        listing = await call(session, "nt4_list_topics", {"prefix": "/Fake/", "limit": 100})
        topics = listing.get("topics", {})
        proof.record(
            "user asks what topics the robot has",
            'MCP nt4_list_topics {"prefix": "/Fake/", "limit": 100}',
            listing,
            "/Fake/Elevator/Current" in topics and "/Fake/Arm/Angle" in topics and "/Fake/Tunable/Gain" in topics,
        )
        values = await call(session, "nt4_get_values", {"topics": ["/Fake/Tunable/Gain", "/Fake/Arm/Angle"]})
        gain = values.get("/Fake/Tunable/Gain", {}).get("v")
        proof.record(
            "user asks for the current gain and arm angle",
            'MCP nt4_get_values {"topics": ["/Fake/Tunable/Gain", "/Fake/Arm/Angle"]}',
            values,
            gain == 2.0 and isinstance(values.get("/Fake/Arm/Angle", {}).get("v"), (int, float)),
        )
        widget = await call(session, "nt4_get_widgets", {"bases": ["/Fake/Auto Chooser"]})
        proof.record(
            "user asks what the Auto Chooser says",
            'MCP nt4_get_widgets {"bases": ["/Fake/Auto Chooser"]}',
            widget,
            all(option in str(widget) for option in ("Left", "Center", "Right")),
        )
        disconnected = await call(session, "nt4_connection", {"action": "disconnect"})
        proof.record(
            "disconnect from the practice robot",
            'MCP nt4_connection {"action": "disconnect"}',
            disconnected,
            tool_ok(disconnected) and disconnected.get("connected") is False,
        )


async def drive_match_log(state: dict[str, Any], proof: Proof) -> None:
    check = uv_run(
        ["frc-mcp", "wpilog", "check", "practice.wpilog"],
        env={"WPILOG_DIR": state["logs"]},
    )
    proof.record(
        "CLI check of the practice log",
        "set WPILOG_DIR to this run's logs folder, then uv run --project plugins/frc --python 3.13 frc-mcp wpilog check practice.wpilog",
        {"exit": check.returncode, "stdout": check.stdout},
        check.returncode == 0
        and "30.0 s" in check.stdout
        and "enabled in auto: 2.0 s to 17.0 s" in check.stdout
        and "enabled in teleop: 19.0 s to 29.0 s" in check.stdout,
    )
    env = {"WPILOG_DIR": state["logs"]}
    async with client("mcp-wpilib-wpilog", env) as session:
        listing = await call(session, "wpilog_list")
        files = {entry.get("file") for entry in listing.get("logs", [])}
        proof.record(
            "user lists logs in the project folder",
            "MCP wpilog_list {}",
            listing,
            "practice.wpilog" in files,
        )
        opened = await call(session, "wpilog_open", {"path": "practice.wpilog"})
        modes = [phase.get("mode") for phase in opened.get("enabled", [])]
        proof.record(
            "user opens practice.wpilog",
            'MCP wpilog_open {"path": "practice.wpilog"}',
            opened,
            opened.get("log") == "l1" and opened.get("duration_s") == 30.0 and modes == ["auto", "teleop"],
        )
        values = await call(
            session,
            "wpilog_get_values",
            {"topics": ["/Fake/Arm/Angle", "/Fake/Drive/Pose"], "at_ms": 2500},
        )
        angle = values.get("/Fake/Arm/Angle", {}).get("v")
        proof.record(
            "user asks for the arm angle at 2.5 s",
            'MCP wpilog_get_values {"topics": ["/Fake/Arm/Angle", "/Fake/Drive/Pose"], "at_ms": 2500}',
            values,
            isinstance(angle, (int, float)) and abs(float(angle) - 30.0) < 0.5,
        )
        battery = await call(session, "wpilog_query", {"topics": ["/Fake/Battery/Voltage"], "reduce": "summary"})
        lowest = battery.get("data", {}).get("/Fake/Battery/Voltage", {}).get("min")
        proof.record(
            "user asks for the lowest battery voltage",
            'MCP wpilog_query {"topics": ["/Fake/Battery/Voltage"], "reduce": "summary"}',
            battery,
            isinstance(lowest, (int, float)) and abs(float(lowest) - 11.475) < 1e-6,
        )
        spikes = await call(
            session,
            "wpilog_when",
            {"topic": "/Fake/Elevator/Current", "op": ">", "value": 40, "align": "auto", "since_ms": 0, "until_ms": 15000},
        )
        proof.record(
            "user asks when elevator current went over 40 A in auto",
            'MCP wpilog_when {"topic": "/Fake/Elevator/Current", "op": ">", "value": 40, "align": "auto"}',
            spikes,
            spikes.get("n") == 3,
        )
        error = await call(session, "wpilog_text", {"name_contains": "ERROR"})
        items = error.get("items") or []
        proof.record(
            "user searches the log for ERROR",
            'MCP wpilog_text {"name_contains": "ERROR"}',
            error,
            error.get("n") == 1 and bool(items) and isinstance(items[0], dict) and items[0].get("t_ms") == 22000.0,
        )
        closed = await call(session, "wpilog_close")
        proof.record("close the log", "MCP wpilog_close {}", closed, tool_ok(closed))


async def drive_setup_check(state: dict[str, Any], proof: Proof) -> None:
    help_run = uv_run(["frc-mcp", "--help"])
    proof.record(
        "user asks what frc-mcp can do",
        "uv run --project plugins/frc --python 3.13 frc-mcp --help",
        {"exit": help_run.returncode, "stdout": help_run.stdout},
        help_run.returncode == 0 and "frc-mcp doctor" in help_run.stdout and "demo robot|log" in help_run.stdout,
    )
    doctor = uv_run(["frc-mcp", "doctor"])
    text = doctor.stdout
    proof.record(
        "user runs the local setup check",
        "uv run --project plugins/frc --python 3.13 frc-mcp doctor",
        {"exit": doctor.returncode, "stdout": text},
        "frc-mcp doctor: looking at this computer only" in text
        and doctor_line_ok(text, "ok", "wpilog")
        and doctor_line_ok(text, "ok", "jfr")
        and doctor_line_ok(text, "skipped", "nt4")
        and doctor_exit_acceptable(doctor.returncode, text),
    )
    log_check = uv_run(
        ["frc-mcp", "wpilog", "check", "practice.wpilog"],
        env={"WPILOG_DIR": state["logs"]},
    )
    proof.record(
        "user checks the log server against the practice log",
        "set WPILOG_DIR to this run's logs folder, then uv run --project plugins/frc --python 3.13 frc-mcp wpilog check practice.wpilog",
        {"exit": log_check.returncode, "stdout": log_check.stdout, "stderr": log_check.stderr},
        log_check.returncode == 0 and "30.0 s" in log_check.stdout,
    )
    sim = uv_run(["frc-mcp", "sim", "check"], env={"SIM_PROJECT_DIR": state["project"]})
    proof.record(
        "user checks the simulation server against the practice project",
        "set SIM_PROJECT_DIR to this run's project folder, then uv run --project plugins/frc --python 3.13 frc-mcp sim check",
        {"exit": sim.returncode, "stdout": sim.stdout, "stderr": sim.stderr},
        sim.returncode == 0 and "would run:" in sim.stdout,
    )
    vscode = uv_run(["frc-mcp", "vscode", "check"], env={"VSCODE_PROJECT_DIR": state["project"]})
    proof.record(
        "user checks the VS Code server against the practice project",
        "set VSCODE_PROJECT_DIR to this run's project folder, then uv run --project plugins/frc --python 3.13 frc-mcp vscode check",
        {"exit": vscode.returncode, "stdout": vscode.stdout, "stderr": vscode.stderr},
        vscode.returncode == 0 and "(team " in vscode.stdout,
    )


async def drive_robot_project(state: dict[str, Any], proof: Proof) -> None:
    env = {"VSCODE_PROJECT_DIR": state["project"], "SIM_PROJECT_DIR": state["project"], "SIM_NT_PORT": "58997"}
    async with client("mcp-wpilib-vscode", env) as session:
        info = await call(session, "wpilib_info")
        starting_team = info.get("team")
        proof.record(
            "user asks what this robot project is",
            "MCP wpilib_info {}",
            info,
            starting_team == 2559 and info.get("year") == "2025" and info.get("language") == "java",
        )
        written = await call(session, "wpilib_set_team", {"team": 1234})
        proof.record(
            "user sets the team number to 1234",
            'MCP wpilib_set_team {"team": 1234}',
            written,
            starting_team == 2559 and written.get("team") == 1234 and written.get("was") == starting_team,
        )
        again = await call(session, "wpilib_info")
        proof.record(
            "user reads the project facts again",
            "MCP wpilib_info {}",
            again,
            again.get("team") == 1234,
        )
        prefs = Path(state["project"]) / ".wpilib" / "wpilib_preferences.json"
        disk = json.loads(prefs.read_text(encoding="utf-8"))
        proof.record(
            "team number persisted on disk",
            f"read {prefs}",
            disk,
            disk.get("teamNumber") == 1234,
        )
    async with client("mcp-wpilib-sim", env) as session:
        status = await call(session, "sim_status")
        proof.record(
            "user asks whether a simulation is running",
            "MCP sim_status {}",
            status,
            status.get("state") == "idle" and status.get("nt_port_open") is False,
        )


async def drive_safety_defaults(state: dict[str, Any], proof: Proof) -> None:
    nt4_env = {
        "NT4_HOST": "127.0.0.1",
        "NT4_PORT": str(state["port"]),
        "NT4_LOG_DIR": state["nt4_logs"],
    }
    async with client("mcp-wpilib-nt4", nt4_env) as session:
        names = await tool_names(session)
        proof.record(
            "write tools are absent with default NT4 settings",
            "MCP tools/list on mcp-wpilib-nt4",
            sorted(names),
            "nt4_set_value" not in names and "nt4_get_values" in names,
        )
        hidden = await call(session, "nt4_set_value", {"topic": "/Fake/Tunable/Setpoint", "value": 9.0, "type_str": "double"})
        proof.record(
            "calling the hidden write tool by name fails",
            'MCP nt4_set_value {"topic": "/Fake/Tunable/Setpoint", "value": 9.0}',
            hidden,
            is_unknown_tool(hidden, "nt4_set_value"),
        )
        read = await call(session, "nt4_get_values", {"topics": ["/Fake/Tunable/Setpoint"]})
        proof.record(
            "reads still work while writes are hidden",
            'MCP nt4_get_values {"topics": ["/Fake/Tunable/Setpoint"]}',
            read,
            read.get("/Fake/Tunable/Setpoint", {}).get("v") == 1.0,
        )
    async with client("mcp-wpilib-vscode", {"VSCODE_PROJECT_DIR": state["project"]}) as session:
        names = await tool_names(session)
        proof.record(
            "deploy is hidden until VSCODE_ALLOW_DEPLOY=1",
            "MCP tools/list on mcp-wpilib-vscode",
            sorted(names),
            "wpilib_deploy" not in names and "wpilib_info" in names,
        )
        hidden = await call(session, "wpilib_deploy")
        proof.record(
            "calling deploy by name fails while the switch is off",
            "MCP wpilib_deploy {}",
            hidden,
            is_unknown_tool(hidden, "wpilib_deploy"),
        )


DRIVERS = {
    "live-robot": drive_live_robot,
    "match-log": drive_match_log,
    "setup-check": drive_setup_check,
    "robot-project": drive_robot_project,
    "safety-defaults": drive_safety_defaults,
}


async def amain() -> int:
    args = parse_args()
    state = load_state(args.run_id)
    proof = Proof(state["run_id"], args.feature)
    try:
        await DRIVERS[args.feature](state, proof)
    except Exception as exc:  # noqa: BLE001 - a drive crash is a failed proof, not a missing artifact
        proof.record("drive crashed", args.feature, {"error": f"{type(exc).__name__}: {exc}"}, False)
    path = proof.save()
    print(f"PROOF={path}")
    if not proof.ok:
        fail(f"feature {args.feature} failed")
    print(f"DRIVE_OK feature={args.feature}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(amain()))
