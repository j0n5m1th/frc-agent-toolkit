"""The plugin's PreToolUse matchers, built from tool tags rather than a handwritten list of names.

`confirm` — the tool changes the robot, a device, this computer or a project file, and it has no `*_ALLOW_*` gate.
`outside` — the tool takes a path or folder the server may open outside its allowlist. In the plugin, `WPILOG_ALLOW_OUTSIDE` is on,
so Claude Code has to ask; the server still opens only log files, and only read-only.
`allowlist` — the tool runs the project's own fixed Gradle commands (`sim_start`, `wpilib_run`, `wpilib_tool`). The project-folder
allowlist is the boundary, not this hook. See AGENTS.md.
A tool tagged `gated` is asked about too: its switch is the first lock and the hook is the second.

`tests/test_plugin_hooks.py` fails when a matcher disagrees with these tags, and when a tool writes a project file or opens an
outside path without one of them.
"""

import re
from collections.abc import Iterable, Mapping

from .toolset import GATED_TAG

CONFIRM_TAG = "confirm"
OUTSIDE_TAG = "outside"
ALLOWLIST_TAG = "allowlist"
PLUGIN_TOOL_PREFIX = "mcp__plugin_frc-toolkit_"
_TOOL_NAME = re.compile(r"[a-z0-9_]+")
_SERVER_KEY = re.compile(r"[a-z0-9-]+")

__all__ = ["ALLOWLIST_TAG", "CONFIRM_TAG", "OUTSIDE_TAG", "PLUGIN_TOOL_PREFIX", "confirm_matcher", "needs_confirm", "outside_matcher"]


def needs_confirm(tags: Iterable[str]) -> bool:
    """True when the confirm-first hook must name this tool: it is gated, or it carries `confirm`."""
    found = set(tags)
    return GATED_TAG in found or CONFIRM_TAG in found


def _names(label: str, names: Iterable[str]) -> list[str]:
    ordered = sorted(set(names))
    if not ordered or any(_TOOL_NAME.fullmatch(name) is None for name in ordered):
        raise ValueError(f"{label} matcher needs tool names, got {ordered!r}")
    return ordered


def confirm_matcher(names: Iterable[str]) -> str:
    """Anchored regex for the confirm-first hook: any server key, then one of `names`.

    Claude Code's matcher is not anchored on its own, so the `^` and `$` are part of the pattern. Tool names do not collide
    across servers, so the server key stays a class rather than one alternative per server.
    """
    body = "|".join(_names("confirm", names))
    return f"^{PLUGIN_TOOL_PREFIX}[a-z0-9-]+__({body})$"


def outside_matcher(by_server: Mapping[str, Iterable[str]]) -> str:
    """Anchored regex for the outside-path hook. The server key is part of the name, so one group cannot borrow another's tool."""
    parts: list[str] = []
    for server in sorted(by_server):
        if _SERVER_KEY.fullmatch(server) is None:
            raise ValueError(f"outside matcher server key must look like a plugin server, got {server!r}")
        ordered = sorted(set(by_server[server]))
        if not ordered:
            continue
        body = "|".join(_names("outside", ordered))
        parts.append(f"{PLUGIN_TOOL_PREFIX}{server}__({body})")
    if not parts:
        raise ValueError("the outside hook needs at least one tool")
    if len(parts) == 1:
        return f"^{parts[0]}$"
    return "^(?:" + "|".join(parts) + ")$"
