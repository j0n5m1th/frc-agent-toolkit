"""The path `frc-mcp hook ask-outside` names is the path `wpilog_open` reads.

Before 9bad5d4 the hook judged the path argument while the server opened a file it found by searching a subfolder or by
following a link. `outside_path` is the one decision both use now.
"""

import io
import json
import sys
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError
from log_builder import build_sample_log

from frc_mcp_core import command
from frc_mcp_wpilog import store
from frc_mcp_wpilog.tools import file_tools

REASON = "Reads elsewhere. Allow it?"


def link(target: Path, name: Path) -> None:
    """A symlink, or skip when this machine does not let the test user make one."""
    try:
        name.symlink_to(target)
    except OSError:
        pytest.skip("cannot create symlinks here")


def hook_path(monkeypatch, capsys, project: Path, argument: str) -> Path | None:
    """The path ask-outside names for `argument`, or None when it stays quiet."""
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(project), "tool_input": {"path": argument}})))
    assert command.main(["hook", "ask-outside", REASON]) == 0
    out = capsys.readouterr().out
    if not out.strip():
        return None
    reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    prefix = f"{REASON} ("
    assert reason.startswith(prefix) and reason.endswith(")")
    return Path(reason[len(prefix):-1])


def prepare(kind: str, tmp_path: Path) -> tuple[Path, str, Path]:
    """(project, the argument, the outside file a search or a link would reach)."""
    project = tmp_path / "robot"
    (project / "logs").mkdir(parents=True)
    usb = tmp_path / "usb"
    usb.mkdir()
    real = build_sample_log(usb / "match.wpilog")
    if kind == "bare":  # the name is not at the project root; only a subfolder link points outside
        link(real, project / "logs" / "match.wpilog")
        return project, "match.wpilog", real
    if kind == "symlink":
        link(real, project / "link.wpilog")
        return project, "link.wpilog", real
    link(real, project / "logs" / "match.wpilog")  # the argument is the subfolder path itself
    return project, "logs/match.wpilog", real


@pytest.mark.parametrize("kind", ["bare", "symlink", "subfolder"])
async def test_the_path_the_hook_asks_about_is_the_path_wpilog_open_reads(kind, tmp_path, monkeypatch, capsys):
    project, argument, real = prepare(kind, tmp_path)
    monkeypatch.setenv("WPILOG_DIR", str(project))
    monkeypatch.setenv("WPILOG_ALLOW_OUTSIDE", "1")
    asked = hook_path(monkeypatch, capsys, project, argument)
    target = real.resolve()
    if kind == "bare":
        assert asked is None  # the argument stays inside the project, so the hook does not ask
        try:
            await file_tools.wpilog_open(argument)
        except ToolError as exc:
            assert "outside" in str(exc)
        else:
            raise AssertionError(f"wpilog_open read {store.logs.get().path} but ask-outside named nothing; the outside file is {target}")
        return
    await file_tools.wpilog_open(argument)
    assert asked == store.logs.get().path == target
