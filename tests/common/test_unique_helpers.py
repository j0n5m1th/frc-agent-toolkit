"""`free_port` and `stop_process` each have one definition. Copies used to live in the verification helpers, the NT4
functional test, the demo test and the evaluation helpers; a second copy of either is a failure here.
"""

import ast
from pathlib import Path

from repo_layout import ROOT

# The copies this change removed, so a reintroduction is caught even if the repo scan is later narrowed.
_REINTRODUCED_FREE_PORT = '''\
import socket


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
'''

_REINTRODUCED_STOP_PROCESS = '''\
from subprocess import Popen, TimeoutExpired


def stop_process(proc: Popen, timeout: float = 10) -> None:
    """Terminate a child, escalating to kill if it does not exit within `timeout` seconds."""
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)
'''

_SKIP_DIRS = {"__pycache__", ".venv", ".git", "pytest-output", ".skill_eval_work", "node_modules"}


def function_defs(path: Path, name: str) -> list[str]:
    """Names of functions in `path` whose definition is `name`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node.name for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name]


def _python_sources() -> list[Path]:
    return [path for path in ROOT.rglob("*.py") if not _SKIP_DIRS & set(path.parts)]


def _found(name: str) -> list[str]:
    return [f"{path.relative_to(ROOT).as_posix()}:{fn}" for path in _python_sources() for fn in function_defs(path, name)]


def test_free_port_is_defined_once():
    assert sorted(_found("free_port")) == ["plugins/frc/lib/core/frc_mcp_core/network.py:free_port"]


def test_stop_process_is_defined_once():
    assert sorted(_found("stop_process")) == ["plugins/frc/lib/core/frc_mcp_core/processes.py:stop_process"]


def test_a_reintroduced_free_port_is_caught(tmp_path):
    copy = tmp_path / "nt4_server.py"
    copy.write_text(_REINTRODUCED_FREE_PORT, encoding="utf-8")
    assert function_defs(copy, "free_port") == ["free_port"]


def test_a_reintroduced_stop_process_is_caught(tmp_path):
    copy = tmp_path / "eval_common.py"
    copy.write_text(_REINTRODUCED_STOP_PROCESS, encoding="utf-8")
    assert function_defs(copy, "stop_process") == ["stop_process"]
