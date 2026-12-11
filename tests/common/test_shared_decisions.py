"""Reporting paths call the shared decision instead of resolving it again.

The ask-outside hook and `wpilog_open` share `outside_path`. `nt4` status and `check_writable` share `write_restriction`.
`sim_status` reports through `status_default_task`, which calls `default_task`.
"""

import ast
from pathlib import Path

from repo_layout import FRC

COMMAND = FRC / "lib/core/frc_mcp_core/command.py"
WPILOG = FRC / "servers/wpilog/frc_mcp_wpilog/config.py"
NT4_CONFIG = FRC / "servers/nt4/frc_mcp_nt4/config.py"
NT4_SESSION = FRC / "servers/nt4/frc_mcp_nt4/session.py"
SIM_CONFIG = FRC / "servers/sim/frc_mcp_sim/config.py"
SIM_SESSION = FRC / "servers/sim/frc_mcp_sim/session.py"


def _function(path: Path, name: str, class_name: str | None = None) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    body = tree.body
    if class_name:
        body = next(node.body for node in body if isinstance(node, ast.ClassDef) and node.name == class_name)
    found = [node for node in body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name]
    assert len(found) == 1, (path.name, class_name, name)
    return found[0]


def _calls(path: Path, name: str, class_name: str | None = None) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(_function(path, name, class_name)):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                found.add(func.id)
            elif isinstance(func, ast.Attribute):
                found.add(func.attr)
    return found


def _source(path: Path, name: str, class_name: str | None = None) -> str:
    text = path.read_text(encoding="utf-8")
    segment = ast.get_source_segment(text, _function(path, name, class_name))
    assert segment is not None
    return segment


def test_the_hook_and_the_opener_call_outside_path_instead_of_resolving_the_argument_again():
    hook = _source(COMMAND, "_ask_outside")
    opener = _source(WPILOG, "resolve_log")
    listing = _source(WPILOG, "search_roots")
    assert "outside_path" in _calls(COMMAND, "_ask_outside")
    assert "is_relative_to" not in hook and "is_absolute" not in hook
    assert "outside_path" in _calls(WPILOG, "resolve_log") and "is_absolute" not in opener
    assert "named_path" in _calls(WPILOG, "search_roots") and "is_absolute" not in listing


def test_status_reports_call_the_shared_decision():
    assert "write_restriction" in _calls(NT4_CONFIG, "check_writable")
    assert "write_restriction" in _calls(NT4_SESSION, "status", "NT4Session")
    assert "CONTROLLER_PORT" not in _source(NT4_SESSION, "status", "NT4Session")
    assert "default_task" in _calls(SIM_CONFIG, "status_default_task")
    assert "status_default_task" in _calls(SIM_SESSION, "status", "Session")
    assert "default_task" not in _calls(SIM_SESSION, "status", "Session")
