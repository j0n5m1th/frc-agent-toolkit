#!/usr/bin/env python3
"""Run Launch, Doctor, live-robot Drive, and Cleanup, and assert each outcome.

Used by CI on Linux, macOS, and Windows. Exit 0 only when every helper succeeds
and the live-robot proof still exists after Cleanup.
"""

from __future__ import annotations

import os
import subprocess
import sys

from common import HELPERS_DIR, fail, proof_dir, scratch_dir


def run_helper(name: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(HELPERS_DIR / name), *args]
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(cmd, env=merged, text=True, capture_output=True)


def require_ok(label: str, result: subprocess.CompletedProcess[str], marker: str) -> str:
    output = (result.stdout or "") + (result.stderr or "")
    print(output, end="" if output.endswith("\n") else "\n")
    if result.returncode != 0 or marker not in output:
        fail(f"{label} failed (exit {result.returncode}); expected {marker!r}")
    return output


def parse_run_id(launch_output: str) -> str:
    for line in launch_output.splitlines():
        if line.startswith("RUN_ID="):
            run_id = line.split("=", 1)[1].strip()
            if run_id:
                return run_id
        if line.startswith("export FRC_VERIFY_RUN_ID="):
            run_id = line.split("=", 1)[1].strip()
            if run_id:
                return run_id
    fail("Launch output did not include a run id")
    return ""


def main() -> int:
    launched = False
    run_id = ""
    status = 1
    try:
        launch = run_helper("launch.py")
        launch_output = require_ok("launch", launch, "READY ")
        run_id = parse_run_id(launch_output)
        launched = True
        env = {"FRC_VERIFY_RUN_ID": run_id}
        require_ok("doctor", run_helper("doctor.py", "--run-id", run_id, env=env), "DOCTOR_OK")
        require_ok("drive", run_helper("drive.py", "live-robot", "--run-id", run_id, env=env), "DRIVE_OK")
        cleanup = run_helper("cleanup.py", "--run-id", run_id, env=env)
        require_ok("cleanup", cleanup, "CLEANUP_OK")
        proof = proof_dir(run_id)
        if not (proof / "live-robot.json").is_file() or not (proof / "cleanup.json").is_file():
            fail(f"proof artifacts missing after cleanup in {proof}")
        if scratch_dir(run_id).exists():
            fail(f"scratch still exists after cleanup: {scratch_dir(run_id)}")
        print(f"SMOKE_OK run_id={run_id} proof={proof}")
        status = 0
        return 0
    except SystemExit as exc:
        status = exc.code if isinstance(exc.code, int) else 1
        raise
    finally:
        if launched and run_id and scratch_dir(run_id).exists():
            cleanup = run_helper("cleanup.py", "--run-id", run_id, env={"FRC_VERIFY_RUN_ID": run_id})
            output = (cleanup.stdout or "") + (cleanup.stderr or "")
            print(output, end="" if output.endswith("\n") else "\n")
            if cleanup.returncode != 0:
                print(f"FAIL  cleanup after a failed smoke step (exit {cleanup.returncode})", file=sys.stderr)
                status = 1
        if status != 0:
            raise SystemExit(status)


if __name__ == "__main__":
    raise SystemExit(main())
