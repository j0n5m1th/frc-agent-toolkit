"""Shared paths and process helpers for verify-frc-agent-toolkit.

Scratch lives under the system temp dir and is deleted by cleanup. Proof lives
under a separate temp dir and is never deleted by cleanup.
"""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, NoReturn

SKILL_DIR = Path(__file__).resolve().parent.parent
HELPERS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SKILL_DIR.parents[2]
if not (REPO_ROOT / "functional_tests").is_dir() or not (REPO_ROOT / "plugins" / "frc").is_dir():
    raise SystemExit(
        f"skill directory moved; REPO_ROOT detection is wrong ({REPO_ROOT}). "
        "Keep this skill at .cursor/skills/verify-frc-agent-toolkit/."
    )

SCRATCH_ROOT = Path(tempfile.gettempdir()) / "frc-verify"
PROOF_ROOT = Path(tempfile.gettempdir()) / "frc-agent-toolkit-verify-proof"
CURRENT_POINTER = SCRATCH_ROOT / "CURRENT"
UV = os.environ.get("UV", "uv")

# Product doctor FAILED lines that are normal on a verification machine with no
# optional CTRE tools installed and no robot project in the toolkit repo root.
EXPECTED_DOCTOR_FAILURES = frozenset({"ctre-owlet", "ctre-passerine", "sim", "vscode"})


def venv_scripts() -> Path:
    root = REPO_ROOT / "plugins" / "frc" / ".venv"
    return root / ("Scripts" if os.name == "nt" else "bin")


def python_bin() -> Path:
    name = "python.exe" if os.name == "nt" else "python"
    return venv_scripts() / name


def frc_mcp_bin() -> Path:
    name = "frc-mcp.exe" if os.name == "nt" else "frc-mcp"
    return venv_scripts() / name


def script_bin(name: str) -> Path:
    exe = f"{name}.exe" if os.name == "nt" else name
    return venv_scripts() / exe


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
        raise SystemExit(
            "No verification run is active. Run helpers/launch.py first, then pass --run-id "
            "or set FRC_VERIFY_RUN_ID to the id Launch printed."
        )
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


def port_is_free(port: int) -> bool:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) is not a liveness check on Windows: only CTRL_* events are valid signals.
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            # 5 = ERROR_ACCESS_DENIED: the process exists but this user cannot query it.
            return ctypes.get_last_error() == 5  # type: ignore[attr-defined]
        exit_code = ctypes.c_ulong()
        still_active = 259
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        kernel32.CloseHandle(handle)
        return bool(ok) and exit_code.value == still_active
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.is_file():
        try:
            stat = stat_path.read_text(encoding="utf-8", errors="replace")
            state = stat[stat.rfind(")") + 2]
        except (OSError, IndexError):
            return True
        if state == "Z":
            return False
    return True


def process_command(pid: int) -> str:
    if os.name == "nt":
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine",
                ],
                text=True,
            )
        except (subprocess.CalledProcessError, FileNotFoundError, OSError):
            return ""
        return out.strip()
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
    if expected_fragment and not command:
        if not pid_alive(pid):
            return
        raise RuntimeError(f"Could not read the command line for pid {pid}; refusing to stop an unconfirmed process.")
    if expected_fragment and expected_fragment not in command:
        raise RuntimeError(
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


def stop_process(proc: subprocess.Popen[str] | None, timeout_s: float = 10.0) -> None:
    """Terminate a child this helper started, wait, then kill if it is still alive."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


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


def doctor_failed_servers(text: str) -> set[str]:
    return set(re.findall(r"^FAILED\s+(\S+)", text, flags=re.MULTILINE))


def doctor_line_ok(text: str, status: str, server: str) -> bool:
    return re.search(rf"^{re.escape(status)}\s+{re.escape(server)}\b", text, flags=re.MULTILINE) is not None


def doctor_exit_acceptable(returncode: int, text: str) -> bool:
    if returncode == 0:
        return True
    if returncode != 1:
        return False
    failed = doctor_failed_servers(text)
    return bool(failed) and failed <= EXPECTED_DOCTOR_FAILURES


def fail(message: str) -> NoReturn:
    print(f"FAIL  {message}", file=sys.stderr)
    raise SystemExit(1)
