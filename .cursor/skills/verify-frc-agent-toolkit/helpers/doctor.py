#!/usr/bin/env python3
"""Read-only check: is this verification instance worth driving?"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from common import (
    REPO_ROOT,
    doctor_exit_acceptable,
    doctor_failed_servers,
    doctor_line_ok,
    fail,
    frc_mcp_bin,
    load_state,
    pid_alive,
    process_command,
    proof_dir,
    python_bin,
    scratch_dir,
    script_bin,
    uv_run,
    write_proof,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default=os.environ.get("FRC_VERIFY_RUN_ID"))
    return parser.parse_args()


def stream_detail(result_stdout: str, result_stderr: str, returncode: int) -> str:
    text = result_stdout.strip() or result_stderr.strip()
    if text:
        return text.splitlines()[0]
    return f"exit={returncode}"


def main() -> int:
    args = parse_args()
    state = load_state(args.run_id)
    run_id = state["run_id"]
    lines: list[str] = []
    ok = True

    def check(label: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        status = "ok" if passed else "FAIL"
        line = f"{status:4}  {label}" + (f"  ({detail})" if detail else "")
        print(line)
        lines.append(line)
        if not passed:
            ok = False

    py = python_bin()
    check("venv python exists", py.is_file(), str(py))
    version = uv_run(["python", "-c", "import sys; print(sys.version.split()[0])"])
    check("python is 3.13", version.returncode == 0 and version.stdout.strip().startswith("3.13"), version.stdout.strip() or f"exit={version.returncode}")

    for name in ("frc-mcp", "mcp-wpilib-nt4", "mcp-wpilib-wpilog", "mcp-wpilib-sim", "mcp-wpilib-vscode"):
        path = frc_mcp_bin() if name == "frc-mcp" else script_bin(name)
        check(f"{name} installed", path.is_file(), str(path))

    harness = REPO_ROOT / "functional_tests" / "harness.py"
    check("functional_tests harness present", harness.is_file(), str(harness))
    fake_robot = REPO_ROOT / "evaluations" / "fake_robot.py"
    fake_log = REPO_ROOT / "evaluations" / "fake_log.py"
    check("evaluations fake_robot.py present", fake_robot.is_file())
    check("evaluations fake_log.py present", fake_log.is_file())

    scratch = Path(state["scratch"])
    proof = Path(state["proof"])
    check("scratch belongs to this run", scratch == scratch_dir(run_id) and scratch.is_dir(), str(scratch))
    check("proof dir is outside scratch", proof == proof_dir(run_id) and scratch not in proof.parents and proof != scratch, str(proof))
    check("practice log exists", Path(state["practice_log"]).is_file(), state["practice_log"])
    check("minimal project exists", (Path(state["project"]) / "build.gradle").is_file(), state["project"])

    pid = int(state["robot_pid"])
    alive = pid_alive(pid)
    command = process_command(pid) if alive else ""
    check("practice robot pid is alive", alive, f"pid={pid}")
    check("pid is this run's demo robot", (not command) or ("demo" in command and "robot" in command), command)

    port = int(state["port"])
    nt4 = uv_run(["frc-mcp", "nt4", "check", "--host", "127.0.0.1", "--port", str(port)])
    check(
        "nt4 check reaches this run's practice robot",
        nt4.returncode == 0 and "Connected. Discovered" in nt4.stdout,
        nt4.stdout.strip().replace("\n", " | ") or nt4.stderr.strip() or f"exit={nt4.returncode}",
    )

    log_check = uv_run(
        ["frc-mcp", "wpilog", "check", "practice.wpilog"],
        env={"WPILOG_DIR": state["logs"]},
    )
    check(
        "wpilog check reads this run's practice log",
        log_check.returncode == 0 and "30.0 s" in log_check.stdout,
        stream_detail(log_check.stdout, log_check.stderr, log_check.returncode),
    )

    doctor = uv_run(["frc-mcp", "doctor"])
    doctor_text = doctor.stdout + doctor.stderr
    failed = doctor_failed_servers(doctor_text)
    check("frc-mcp doctor ran", "frc-mcp doctor:" in doctor_text, f"exit={doctor.returncode}")
    check("doctor reports wpilog ok", doctor_line_ok(doctor_text, "ok", "wpilog"), doctor.stdout.strip() or f"exit={doctor.returncode}")
    check("doctor reports jfr ok", doctor_line_ok(doctor_text, "ok", "jfr"), doctor.stdout.strip() or f"exit={doctor.returncode}")
    check("doctor skipped nt4 (network)", doctor_line_ok(doctor_text, "skipped", "nt4"), doctor.stdout.strip() or f"exit={doctor.returncode}")
    check(
        "doctor exit is 0 or only expected optional failures",
        doctor_exit_acceptable(doctor.returncode, doctor_text),
        f"exit={doctor.returncode} failed={sorted(failed)}",
    )

    report = {
        "run_id": run_id,
        "ok": ok,
        "port": port,
        "robot_pid": pid,
        "scratch": str(scratch),
        "proof": str(proof),
        "lines": lines,
        "doctor_stdout": doctor.stdout,
        "nt4_check_stdout": nt4.stdout,
        "wpilog_check_stdout": log_check.stdout,
    }
    write_proof(run_id, "doctor.json", json.dumps(report, indent=2) + "\n")
    write_proof(run_id, "doctor.txt", "\n".join(lines) + "\n\n--- frc-mcp doctor ---\n" + doctor.stdout)
    if not ok:
        fail("doctor found this instance is not worth driving")
    print(f"DOCTOR_OK run_id={run_id} port={port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
