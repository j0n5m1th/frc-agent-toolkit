"""Shared paths and process helpers for verify-frc-agent-toolkit.

Scratch lives under the system temp dir and is deleted by cleanup. Proof lives
under a separate temp dir and is never deleted by cleanup.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
HELPERS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SKILL_DIR.parents[2]
SCRATCH_ROOT = Path(tempfile.gettempdir()) / "frc-verify"
PROOF_ROOT = Path(tempfile.gettempdir()) / "frc-agent-toolkit-verify-proof"
CURRENT_POINTER = SCRATCH_ROOT / "CURRENT"
UV = os.environ.get("UV", "uv")


def python_bin() -> Path:
    return REPO_ROOT / "plugins" / "frc" / ".venv" / "bin" / "python"


def frc_mcp_bin() -> Path:
    bindir = REPO_ROOT / "plugins" / "frc" / ".venv" / "bin"
    name = "frc-mcp.exe" if os.name == "nt" else "frc-mcp"
    return bindir / name


def script_bin(name: str) -> Path:
    bindir = REPO_ROOT / "plugins" / "frc" / ".venv" / "bin"
    exe = f"{name}.exe" if os.name == "nt" else name
    return bindir / exe


def run_id_from_env() -> str | None:
    value = os.environ.get("FRC_VERIFY_RUN_ID", "").strip()
    return value or None


def scratch_dir(run_id: str) -> Path:
    return SCRATCH_ROOT / run_id


def proof_dir(run_id: str) -> Path:
    return PROOF_ROOT / run_id


def state_path(run_id: str) -> Path:
    return scratch_dir(run_id) / "state.json"


def load_state(run_id: str | None = None) -> dict[str, Any]:
    rid = run_id or run_id_from_env()
    if not rid and CURRENT_POINTER.is_file():
        rid = CURRENT_POINTER.read_text(encoding="utf-8").strip()
    if not rid:
        raise SystemExit("No verification run is active. Run helpers/launch.py first, or set FRC_VERIFY_RUN_ID.")
    path = state_path(rid)
    if not path.is_file():
        raise SystemExit(f"Missing state file {path}. Run helpers/launch.py for this run id.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("run_id") != rid:
        raise SystemExit(f"State file run_id {data.get('run_id')!r} does not match {rid!r}.")
    return data


def save_state(state: dict[str, Any]) -> None:
    path = state_path(state["run_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    CURRENT_POINTER.parent.mkdir(parents=True, exist_ok=True)
    CURRENT_POINTER.write_text(state["run_id"] + "\n", encoding="utf-8")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def process_command(pid: int) -> str:
    if os.name == "nt":
        return ""
    cmdline = Path(f"/proc/{pid}/cmdline")
    if cmdline.is_file():
        return cmdline.read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    try:
        out = subprocess.check_output(["ps", "-p", str(pid), "-o", "command="], text=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""
    return out.strip()


def stop_pid(pid: int, expected_fragment: str, timeout_s: float = 10.0) -> None:
    """Stop one PID this run started. Never searches by process name."""
    if not pid_alive(pid):
        return
    command = process_command(pid)
    if expected_fragment and command and expected_fragment not in command:
        raise SystemExit(
            f"Refusing to stop pid {pid}: command {command!r} does not contain {expected_fragment!r}."
        )
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T"], check=False, capture_output=True)
    else:
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return
        time.sleep(0.1)
    if pid_alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, capture_output=True)
        else:
            os.kill(pid, signal.SIGKILL)
        time.sleep(0.2)


def uv_run(args: list[str], *, env: dict[str, str] | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    cmd = [UV, "run", "--project", str(REPO_ROOT / "plugins" / "frc"), "--python", "3.13", *args]
    merged = os.environ.copy()
    if env:
        merged.update(env)
    return subprocess.run(cmd, cwd=str(cwd or REPO_ROOT), env=merged, text=True, capture_output=True)


def write_proof(run_id: str, name: str, content: str) -> Path:
    folder = proof_dir(run_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def append_proof(run_id: str, name: str, content: str) -> Path:
    folder = proof_dir(run_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    with path.open("a", encoding="utf-8") as handle:
        handle.write(content)
        if not content.endswith("\n"):
            handle.write("\n")
    return path


def fail(message: str) -> None:
    print(f"FAIL  {message}", file=sys.stderr)
    raise SystemExit(1)
