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
from typing import TextIO

from common import (
    PROOF_ROOT,
    REPO_ROOT,
    SCRATCH_ROOT,
    UV,
    fail,
    frc_mcp_bin,
    free_port,
    port_is_free,
    proof_dir,
    save_state,
    scratch_dir,
    stop_process,
    uv_run,
    write_proof,
)

FUNCTIONAL = REPO_ROOT / "functional_tests"
sys.path.insert(0, str(FUNCTIONAL))
from harness import make_project  # noqa: E402  # type: ignore[import-not-found]

PORT_ATTEMPTS = 3


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default=os.environ.get("FRC_VERIFY_RUN_ID") or uuid.uuid4().hex[:12])
    return parser.parse_args()


def wait_for_listen(log_path: Path, port: int, robot: subprocess.Popen[str], timeout_s: float = 20.0) -> str:
    deadline = time.monotonic() + timeout_s
    needle = f"fake robot listening on 127.0.0.1:{port}"
    while time.monotonic() < deadline:
        if log_path.is_file():
            text = log_path.read_text(encoding="utf-8", errors="replace")
            if needle in text:
                return text
        if robot.poll() is not None:
            text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
            raise RuntimeError(
                f"practice robot exited with {robot.returncode} before listening on port {port}. Log:\n{text}"
            )
        time.sleep(0.1)
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    raise RuntimeError(f"practice robot did not print {needle!r} within {timeout_s:.0f}s. Log:\n{text}")


def start_robot(port: int, run_id: str, persistence: Path, scratch: Path, robot_log: Path) -> tuple[subprocess.Popen[str], TextIO, list[str]]:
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
    if robot_log.exists():
        robot_log.unlink()
    log_handle = robot_log.open("w", encoding="utf-8")
    robot = subprocess.Popen(
        robot_cmd,
        cwd=str(scratch),
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        text=True,
    )
    return robot, log_handle, robot_cmd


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
    robot: subprocess.Popen[str] | None = None
    log_handle: TextIO | None = None
    ready = False

    def record(line: str) -> None:
        print(line)
        transcript.append(line)

    try:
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
            record(sync.stdout)
            record(sync.stderr)
            write_proof(run_id, "launch.txt", "\n".join(transcript) + "\n")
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

        port = 0
        robot_cmd: list[str] = []
        last_error = ""
        for attempt in range(1, PORT_ATTEMPTS + 1):
            port = free_port()
            if not port_is_free(port):
                last_error = f"port {port} was taken before the practice robot started"
                record(f"port attempt {attempt}: {last_error}")
                continue
            if log_handle is not None:
                log_handle.close()
                log_handle = None
            stop_process(robot)
            robot, log_handle, robot_cmd = start_robot(port, run_id, persistence, scratch, robot_log)
            record(f"$ {' '.join(robot_cmd)}")
            record(f"robot_pid={robot.pid}")
            save_state(
                {
                    "run_id": run_id,
                    "scratch": str(scratch),
                    "proof": str(proof),
                    "port": port,
                    "robot_pid": robot.pid,
                    "robot_cmd": robot_cmd,
                    "robot_log": str(robot_log),
                    "logs": str(logs),
                    "practice_log": str(logs / "practice.wpilog"),
                    "project": str(project),
                    "nt4_logs": str(nt4_logs),
                    "repo": str(REPO_ROOT),
                    "ready": False,
                }
            )
            try:
                wait_for_listen(robot_log, port, robot)
                break
            except RuntimeError as exc:
                last_error = str(exc)
                record(f"port attempt {attempt} failed: {last_error}")
                stop_process(robot)
                robot = None
        else:
            fail(f"practice robot did not become ready after {PORT_ATTEMPTS} port attempts. Last error: {last_error}")

        record("practice robot printed the listening line")

        check = uv_run(["frc-mcp", "nt4", "check", "--host", "127.0.0.1", "--port", str(port)])
        record(f"$ uv run --project plugins/frc --python 3.13 frc-mcp nt4 check --host 127.0.0.1 --port {port}")
        record(check.stdout.rstrip())
        if check.returncode != 0 or "Connected. Discovered" not in check.stdout:
            fail(f"nt4 check did not show a usable robot:\n{check.stdout}\n{check.stderr}")

        log_path = logs / "practice.wpilog"
        demo_log = uv_run(["frc-mcp", "demo", "log", "--out", str(log_path)])
        record("$ uv run --project plugins/frc --python 3.13 frc-mcp demo log --out <scratch>/logs/practice.wpilog")
        record(demo_log.stdout.rstrip())
        if demo_log.returncode != 0 or not log_path.is_file():
            fail(f"demo log failed:\n{demo_log.stdout}\n{demo_log.stderr}")

        log_check = uv_run(
            ["frc-mcp", "wpilog", "check", "practice.wpilog"],
            env={"WPILOG_DIR": str(logs)},
        )
        record("set WPILOG_DIR to this run's logs folder, then: uv run --project plugins/frc --python 3.13 frc-mcp wpilog check practice.wpilog")
        record(log_check.stdout.rstrip())
        if log_check.returncode != 0 or "30.0 s" not in log_check.stdout:
            fail(f"wpilog check did not show a usable practice log:\n{log_check.stdout}\n{log_check.stderr}")

        if robot is None:
            fail("practice robot process is missing after a successful listen")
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
            "ready": True,
        }
        save_state(state)
        write_proof(run_id, "state.json", json.dumps(state, indent=2) + "\n")
        if log_handle is not None:
            log_handle.flush()
            log_handle.close()
            log_handle = None
        shutil.copy2(robot_log, proof / "demo-robot.log")
        record(f"READY port={port} pid={robot.pid}")
        record(f"export FRC_VERIFY_RUN_ID={run_id}")
        write_proof(run_id, "launch.txt", "\n".join(transcript) + "\n")
        ready = True
        return 0
    finally:
        if not ready:
            stop_process(robot)
            if log_handle is not None:
                log_handle.close()
            launch_proof = proof / "launch.txt"
            if not launch_proof.is_file():
                write_proof(run_id, "launch.txt", "\n".join(transcript) + "\n")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None
