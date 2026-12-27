#!/usr/bin/env python3
"""Stop only this run's practice robot and delete only this run's scratch. Never delete proof."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

from common import (
    CURRENT_POINTER,
    load_state,
    proof_dir,
    scratch_dir,
    stop_pid,
    write_proof,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default=os.environ.get("FRC_VERIFY_RUN_ID"))
    return parser.parse_args()


def robot_pid_from_state(state: dict[str, object]) -> int | None:
    raw = state.get("robot_pid")
    if isinstance(raw, bool) or raw is None or raw == "":
        return None
    if not isinstance(raw, (int, str)):
        return None
    try:
        pid = int(raw)
    except ValueError:
        return None
    return pid if pid > 0 else None


def main() -> int:
    args = parse_args()
    try:
        state = load_state(args.run_id)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 1

    run_id = str(state["run_id"])
    pid = robot_pid_from_state(state)
    stop_error = ""
    try:
        if pid is not None:
            stop_pid(pid, "demo")
    except (SystemExit, OSError) as exc:
        stop_error = str(exc)
    finally:
        scratch = scratch_dir(run_id)
        if scratch.is_dir():
            shutil.rmtree(scratch)
        if CURRENT_POINTER.is_file() and CURRENT_POINTER.read_text(encoding="utf-8").strip() == run_id:
            CURRENT_POINTER.unlink()

    proof = proof_dir(run_id)
    surviving = sorted(p.name for p in proof.iterdir() if p.name != "cleanup.json") if proof.is_dir() else []
    report = {
        "run_id": run_id,
        "stopped_pid": pid,
        "stop_error": stop_error,
        "scratch_removed": not scratch.exists(),
        "proof_dir": str(proof),
        "proof_files": surviving,
    }
    write_proof(run_id, "cleanup.json", json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if stop_error:
        print(f"FAIL  could not stop practice robot: {stop_error}", file=sys.stderr)
        return 1
    if not surviving:
        print("FAIL  proof artifacts missing after cleanup", file=sys.stderr)
        return 1
    if scratch.exists():
        print("FAIL  scratch still exists", file=sys.stderr)
        return 1
    print(f"CLEANUP_OK proof={proof}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
