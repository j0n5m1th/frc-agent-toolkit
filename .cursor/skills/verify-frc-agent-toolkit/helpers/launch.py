#!/usr/bin/env python3
"""Prepare an isolated verification instance: deps, practice robot, practice log, project folder."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from common import (
    PROOF_ROOT,
    REPO_ROOT,
    SCRATCH_ROOT,
    UV,
    fail,
    frc_mcp_bin,
    free_port,
    pid_alive,
    proof_dir,
    save_state,
    scratch_dir,
    uv_run,
    write_proof,
)

FUNCTIONAL = REPO_ROOT / "functional_tests"
sys.path.insert(0, str(FUNCTIONAL))
from harness import make_project  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default=os.environ.get("FRC_VERIFY_RUN_ID") or uuid.uuid4().hex[:12])
    return parser.parse_args()


def wait_for_listen(log_path: Path, port: int, timeout_s: float = 20.0) -> str:
    deadline = time.monotonic() + timeout_s
    needle = f"fake robot listening on 127.0.0.1:{port}"
    while time.monotonic() < deadline:
        if log_path.is_file():
            text = log_path.read_text(encoding="utf-8", errors="replace")
            if needle in text:
                return text
        time.sleep(0.1)
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    fail(f"practice robot did not print {needle!r} within {timeout_s:.0f}s. Log:\n{text}")
    return text


def main() -> int:
    args = parse_args()
    run_id = args.run_id
    scratch = scratch_dir(run_id)
    proof = proof_dir(run_id)
    if scratch.exists():
        fail(f"scratch {scratch} already exists. Run helpers/cleanup.py --run-id {run_id} first.")

    SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
    PROOF_ROOT.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True)
    proof.mkdir(parents=True, exist_ok=True)

    transcript: list[str] = []

    def record(line: str) -> None:
        print(line)
        transcript.append(line)

    record(f"RUN_ID={run_id}")
    record(f"SCRATCH={scratch}")
    record(f"PROOF={proof}")

    sync = subprocess.run(
        [UV, "sync", "--project", str(REPO_ROOT / "plugins" / "frc"), "--group", "dev", "--python", "3.13"],
        cwd=str(REPO_ROOT),
        text=True,
        capture_output=True,
    )
    record(f"$ uv sync --project plugins/frc --group dev --python 3.13\nexit={sync.returncode}")
    if sync.returncode != 0:
        write_proof(run_id, "launch.txt", "\n".join(transcript) + "\n" + sync.stdout + sync.stderr)
        fail(f"uv sync failed:\n{sync.stdout}\n{sync.stderr}")

    if not frc_mcp_bin().is_file():
        fail(f"{frc_mcp_bin()} is missing after uv sync")

    logs = scratch / "logs"
    logs.mkdir()
    project = scratch / "project"
    make_project(project)
    nt4_logs = scratch / "nt4-logs"
    nt4_logs.mkdir()
    robot_log = scratch / "demo-robot.log"
    persistence = scratch / "networktables.json"
    port = free_port()

    robot_cmd = [
        str(frc_mcp_bin()),
        "demo",
        "robot",
        "--port",
        str(port),
        "--run-id",
        run_id,
        "--persistence-file",
        str(persistence),
    ]
    log_handle = robot_log.open("w", encoding="utf-8")
    robot = subprocess.Popen(
        robot_cmd,
        cwd=str(scratch),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        text=True,
    )
    record(f"$ {' '.join(robot_cmd)}")
    record(f"robot_pid={robot.pid}")

    wait_for_listen(robot_log, port)
    record("practice robot printed the listening line")

    check = uv_run(["frc-mcp", "nt4", "check", "--host", "127.0.0.1", "--port", str(port)])
    record(f"$ uv run --project plugins/frc --python 3.13 frc-mcp nt4 check --host 127.0.0.1 --port {port}")
    record(check.stdout.rstrip())
    if check.returncode != 0 or "Connected. Discovered" not in check.stdout:
        stop = robot.pid
        log_handle.close()
        if pid_alive(stop):
            robot.terminate()
        fail(f"nt4 check did not show a usable robot:\n{check.stdout}\n{check.stderr}")

    log_path = logs / "practice.wpilog"
    demo_log = uv_run(["frc-mcp", "demo", "log", "--out", str(log_path)])
    record("$ uv run --project plugins/frc --python 3.13 frc-mcp demo log --out <scratch>/logs/practice.wpilog")
    record(demo_log.stdout.rstrip())
    if demo_log.returncode != 0 or not log_path.is_file():
        robot.terminate()
        log_handle.close()
        fail(f"demo log failed:\n{demo_log.stdout}\n{demo_log.stderr}")

    log_check = uv_run(
        ["frc-mcp", "wpilog", "check", "practice.wpilog"],
        env={"WPILOG_DIR": str(logs)},
    )
    record("$ WPILOG_DIR=<scratch>/logs uv run --project plugins/frc --python 3.13 frc-mcp wpilog check practice.wpilog")
    record(log_check.stdout.rstrip())
    if log_check.returncode != 0 or "30.0 s" not in log_check.stdout:
        robot.terminate()
        log_handle.close()
        fail(f"wpilog check did not show a usable practice log:\n{log_check.stdout}\n{log_check.stderr}")

    state = {
        "run_id": run_id,
        "scratch": str(scratch),
        "proof": str(proof),
        "port": port,
        "robot_pid": robot.pid,
        "robot_cmd": robot_cmd,
        "robot_log": str(robot_log),
        "logs": str(logs),
        "practice_log": str(log_path),
        "project": str(project),
        "nt4_logs": str(nt4_logs),
        "repo": str(REPO_ROOT),
    }
    save_state(state)
    write_proof(run_id, "launch.txt", "\n".join(transcript) + "\n")
    write_proof(run_id, "state.json", json.dumps(state, indent=2) + "\n")
    shutil.copy2(robot_log, proof / "demo-robot.log")
    record(f"READY port={port} pid={robot.pid}")
    record(f"export FRC_VERIFY_RUN_ID={run_id}")
    log_handle.flush()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
