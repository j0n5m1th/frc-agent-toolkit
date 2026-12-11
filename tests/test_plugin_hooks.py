"""The plugin's hooks (plugins/frc/hooks/hooks.json): a quiet `uv sync` at session start so the first server start is not slow, and two PreToolUse
hooks. The confirm matcher is every tool tagged `gated` or `confirm`. The outside matcher is every tool tagged `outside`. A tool that writes a
project file or opens a path outside its allowlist with none of those tags (and not the `allowlist` exception) fails the check."""

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastmcp import Client
from hook_scan import scan_servers, scan_sources

from frc_mcp_core import command
from frc_mcp_core.hooks import (
    ALLOWLIST_TAG,
    CONFIRM_TAG,
    OUTSIDE_TAG,
    PLUGIN_TOOL_PREFIX,
    confirm_matcher,
    needs_confirm,
    outside_matcher,
)
from frc_mcp_core.toolset import GATED_TAG, set_gate_visibility

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "frc"
HOOKS = PLUGIN / "hooks"
SHELL_CHARS = set("&|;<>`()*?!~#\"'\\")  # no shell runs this command, so none of these may be needed


def config() -> dict:
    return json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]


def handler() -> dict:
    (entry,) = config()["SessionStart"]
    (hook,) = entry["hooks"]
    return hook


def mcp_flags() -> list[str]:
    servers = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    return next(iter(servers.values()))["args"][1:-2]  # after `run`, before `frc-mcp <key>`


def test_hooks_folder_holds_only_hooks_json_and_it_is_valid():
    assert [path.name for path in HOOKS.iterdir()] == ["hooks.json"]
    assert isinstance(json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8")), dict)


def test_only_session_start_and_pre_tool_use_command_hooks():
    assert list(config()) == ["SessionStart", "PreToolUse"]
    assert handler()["type"] == "command"
    assert all(hook["type"] == "command" for event in config().values() for entry in event for hook in entry["hooks"])
    assert "\"prompt\"" not in (HOOKS / "hooks.json").read_text(encoding="utf-8")  # no prompt-type hooks


def test_exec_form_runs_uv_sync_quietly_with_the_same_flags_as_the_servers():
    hook = handler()
    assert hook["command"] == "uv" and hook["args"][0] == "sync"
    assert "--quiet" in hook["args"] and "${CLAUDE_PLUGIN_ROOT}" in hook["args"]
    flags = [arg for arg in hook["args"][1:] if arg != "--quiet"]
    assert flags == mcp_flags()  # same --project --frozen --no-dev --python 3.13, so `uv run` finds nothing to do
    assert "shell" not in hook and "async" not in hook


def test_no_shell_syntax_anywhere_in_the_command():
    hook = handler()
    for text in [hook["command"], *hook["args"]]:
        assert not (set(text) & SHELL_CHARS), text
        assert " " not in text and chr(10) not in text, text
    assert hook["command"] == "uv"


def test_timeout_is_generous_but_not_endless():
    assert 60 <= handler()["timeout"] <= 600


# ---- PreToolUse confirmation hook ----

# sim_start, wpilib_run and wpilib_tool run the project's own fixed Gradle commands. Their boundary is the project-folder
# allowlist (AGENTS.md), not the confirm hook. A new one is named here and tagged `allowlist`; the tag and this set must match.
PROJECT_ALLOWLIST = {"sim_start", "wpilib_run", "wpilib_tool"}
PREFIX = PLUGIN_TOOL_PREFIX


def pre_tool_entry() -> dict:
    return config()["PreToolUse"][0]  # the confirm-first entry; the second one asks about logs outside the project


def pre_tool_hook() -> dict:
    (hook,) = pre_tool_entry()["hooks"]
    return hook


async def plugin_tools() -> dict[str, list[tuple[str, set[str]]]]:
    """Server key -> (tool name, tags) of every tool, with every switch on and the full toolset (what the hook has to cover)."""
    found: dict[str, list[tuple[str, set[str]]]] = {}
    for key in command.server_keys():
        spec = command.load_spec(key)
        mcp, _ = spec.load()
        set_gate_visibility(mcp, dict.fromkeys(spec.gates, True), core=False)
        async with Client(mcp) as client:
            found[key] = [(tool.name, set(tool.meta.get("fastmcp", {}).get("tags", []) if tool.meta else [])) for tool in await client.list_tools()]
    return found


@pytest.fixture(scope="module")
def tools() -> dict[str, list[tuple[str, set[str]]]]:
    return asyncio.run(plugin_tools())


def _rows(tools: dict[str, list[tuple[str, set[str]]]]) -> list[tuple[str, set[str]]]:
    return [(name, tags) for found in tools.values() for name, tags in found]


def _confirm(tools: dict[str, list[tuple[str, set[str]]]]) -> set[str]:
    return {name for name, tags in _rows(tools) if needs_confirm(tags)}


def _require_decisions(editors: dict[str, str], decided: set[str]) -> None:
    missing = {name: why for name, why in sorted(editors.items()) if name not in decided}
    assert not missing, "these tools write a project file and have no confirm, gated or allowlist tag: " + "; ".join(
        f"{name} ({why})" for name, why in missing.items())


def test_the_server_keys_are_the_real_ones(tools):
    assert set(tools) == {"nt4", "wpilog", "sim", "vscode", "systemcore", "jfr", "ctre-tools", "ctre-owlet", "ctre-passerine", "ctre-caniv", "ctre-diag"}
    assert set(tools) == set(json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"])


def test_the_matcher_is_an_anchored_regex_over_the_full_plugin_tool_names():
    matcher = pre_tool_entry()["matcher"]
    assert re.fullmatch(r"[A-Za-z0-9_\-| ,]+", matcher) is None  # a plain list would be compared as exact names: a pattern needs regex characters
    assert matcher.startswith("^" + PREFIX) and matcher.endswith(")$")  # Claude Code's regex is not anchored on its own
    re.compile(matcher)


def test_the_matcher_matches_every_confirm_tool_under_its_real_name_and_nothing_else(tools):
    matcher = re.compile(pre_tool_entry()["matcher"])
    confirm = _confirm(tools)
    names = {key: [name for name, _tags in found] for key, found in tools.items()}
    assert {name for found in names.values() for name in found} >= confirm, "a confirm tag names no tool any more"
    for key, found in names.items():
        for name in found:
            assert bool(matcher.search(f"{PREFIX}{key}__{name}")) == (name in confirm), f"{key}/{name}"
    for text in ("nt4_set_value", f"{PREFIX}nt4__nt4_set_value_more", "mcp__other_nt4__nt4_set_value", f"x{PREFIX}nt4__nt4_set_value", "Bash"):
        assert not matcher.search(text), text


def test_the_confirm_matcher_is_built_from_the_gated_and_confirm_tags(tools):
    confirm = _confirm(tools)
    assert confirm and pre_tool_entry()["matcher"] == confirm_matcher(confirm)
    gated = {name for name, tags in _rows(tools) if GATED_TAG in tags}
    assert gated <= confirm
    assert not any(CONFIRM_TAG in tags and GATED_TAG in tags for _, tags in _rows(tools))


def test_the_allowlist_exception_is_exactly_the_three_gradle_tools(tools):
    found = {name for name, tags in _rows(tools) if ALLOWLIST_TAG in tags}
    assert found == PROJECT_ALLOWLIST
    assert not (found & _confirm(tools))


def test_a_project_file_edit_without_a_tag_decision_fails(tools):
    editors = scan_servers().project_editors
    decided = {name for name, tags in _rows(tools) if tags & {CONFIRM_TAG, GATED_TAG, ALLOWLIST_TAG}}
    _require_decisions(editors, decided)
    assert {"wpilib_set_team", "wpilib_vendordep"} <= set(editors)


_BODY = """
from pathlib import Path

@mcp.tool()
async def wpilib_add_button(name: str) -> None:
    Path(name).write_text("class Button {}")
"""

_DELEGATED = """
from pathlib import Path

def save(path: Path) -> None:
    path.write_text("class Button {}")

@mcp.tool()
async def wpilib_add_button(project: Path) -> None:
    save(project / "Button.java")
"""

_THROUGH_PROJECT = {
    "project": """
from pathlib import Path

def add_button(project: Path) -> None:
    (project / "Button.java").write_text("class Button {}")
""",
    "tools.edit_tools": """
from .. import project as files

@mcp.tool()
async def wpilib_add_button(name: str) -> None:
    files.add_button(name)
""",
}

# A direct call of a function imported from the package must still count, or an untagged editor slips the scan.
_PACKAGE_FUNCTION = {
    "tools.__init__": """
from pathlib import Path

def save(path: Path) -> None:
    path.write_text("class Button {}")
""",
    "tools.edit_tools": """
from pathlib import Path

from . import save

@mcp.tool()
async def wpilib_add_button(project: Path) -> None:
    save(project / "Button.java")
""",
}

_DEFINED_IN_INIT = {
    "__init__": """
from pathlib import Path

def add_button(project: Path) -> None:
    (project / "Button.java").write_text("class Button {}")
""",
    "edit_tools": """
from . import add_button

@mcp.tool()
async def wpilib_add_button(name: str) -> None:
    add_button(name)
""",
}

_REEXPORTED = {
    "__init__": """
from .project import add_button
""",
    "project": """
from pathlib import Path

def add_button(project: Path) -> None:
    (project / "Button.java").write_text("class Button {}")
""",
    "edit_tools": """
from . import add_button

@mcp.tool()
async def wpilib_add_button(name: str) -> None:
    add_button(name)
""",
}


@pytest.mark.parametrize("modules", [{"tools.extra": _BODY}, {"tools.extra": _DELEGATED}, _THROUGH_PROJECT, _PACKAGE_FUNCTION, _DEFINED_IN_INIT, _REEXPORTED],
                         ids=["writes-in-the-tool", "delegates-the-write", "calls-a-project-writer", "imports-a-package-function", "imported-from-package-init", "reexported-by-package-init"])
def test_an_untagged_file_editing_tool_fails_the_check(modules):
    editors = scan_sources(modules, "vscode").project_editors
    with pytest.raises(AssertionError, match="wpilib_add_button"):
        _require_decisions(editors, set())


@pytest.mark.parametrize("call", [
    'Path("Button.java").write_text("class Button {}")',
    'Path("Button.java").write_bytes(b"class Button {}")',
    'write_atomic(Path("Button.java"), "class Button {}")',
    'Path("Button.java").unlink()',
    'Path("Button.java").mkdir()',
    'copyfile("a", "Button.java")',
    'copy2("a", "Button.java")',
    'open("Button.java", "w")',
    'open("Button.java", "ab")',
    'Path("Button.java").open("xb")',
    'open("Button.java", mode="r+")',
])
def test_each_documented_write_call_is_a_project_edit(call):
    source = f'@mcp.tool()\ndef wpilib_add_button() -> None:\n    {call}\n'
    assert "wpilib_add_button" in scan_sources({"tools.extra": source}, "vscode").project_editors


@pytest.mark.parametrize("call", ['open("Button.java", "rb")', 'Path("Button.java").open("rb")', 'Path("Button.java").read_text()', 'subprocess.run(["gradlew", "build"])'])
def test_a_read_or_a_subprocess_is_not_a_project_edit(call):
    source = f'@mcp.tool()\ndef wpilib_read_team() -> None:\n    {call}\n'
    assert scan_sources({"tools.extra": source}, "vscode").project_editors == {}


def test_reading_a_project_file_is_not_treated_as_an_edit():
    source = """
from pathlib import Path

@mcp.tool()
async def wpilib_read_team(project: Path) -> str:
    return (project / "prefs.json").read_text()
"""
    assert scan_sources({"tools.extra": source}, "vscode").project_editors == {}


def test_a_matcher_refuses_an_empty_tool_list():
    with pytest.raises(ValueError):
        confirm_matcher(())
    with pytest.raises(ValueError):
        outside_matcher({})


def test_the_outside_matcher_names_each_server_when_two_qualify():
    got = outside_matcher({"wpilog": {"wpilog_open", "wpilog_list"}, "sim": {"sim_open"}})
    assert got == ("^(?:mcp__plugin_frc-toolkit_sim__(sim_open)|mcp__plugin_frc-toolkit_wpilog__(wpilog_list|wpilog_open))$")


def test_read_only_tools_never_match(tools):
    matcher = re.compile(pre_tool_entry()["matcher"])
    quiet = [f"{PREFIX}{key}__{name}" for key, found in tools.items() for name, _tags in found
             if name.split("_", 1)[1] in {"status", "versions", "list", "read", "query", "summary", "info", "check"} or name in {"nt4_watch", "nt4_connection"}]
    assert quiet and not any(matcher.search(name) for name in quiet)


def test_the_pre_tool_use_hook_asks_in_exec_form_with_the_same_flags_as_the_servers():
    hook = pre_tool_hook()
    assert hook["command"] == "uv" and hook["args"][0] == "run"
    assert hook["args"][1:-4] == mcp_flags()  # same --project --frozen --no-dev --python 3.13 as the servers, so the environment is shared
    assert hook["args"][-4:-1] == ["frc-mcp", "hook", "ask"]
    assert "shell" not in hook and "async" not in hook and "if" not in hook
    assert 5 <= hook["timeout"] <= 60
    assert hook["onFailure"] == "block"  # Claude Code v2.1.295+: a hook that cannot start, times out or errors blocks the call instead of letting it through
    for text in [hook["command"], *hook["args"][:-1]]:
        assert not (set(text) & SHELL_CHARS) and " " not in text, text


def test_the_command_prints_one_valid_ask_line_with_a_one_line_reason():
    reason = pre_tool_hook()["args"][-1]
    assert chr(10) not in reason and 10 < len(reason) < 120
    out = subprocess.run([sys.executable, "-c", "import sys; from frc_mcp_core.command import main; sys.exit(main(sys.argv[1:]))", "hook", "ask", reason],
                         capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=60, check=True).stdout
    assert out.count(chr(10)) == 1
    assert json.loads(out) == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": reason}}


def test_the_command_refuses_anything_but_ask_with_one_reason(capsys):
    for bad in ([], ["allow", "x"], ["ask"], ["ask", ""], ["ask", "a" + chr(10) + "b"], ["ask", "a", "b"]):
        assert command.main(["hook", *bad]) == 2
    assert capsys.readouterr().out == ""


# ---- PreToolUse hook for logs outside the project folder ----


def outside_entry() -> dict:
    entry = config()["PreToolUse"][1]
    assert len(config()["PreToolUse"]) == 2
    return entry


def test_the_outside_matcher_is_built_from_the_outside_tag(tools):
    facts = scan_servers()
    tagged = {key: {name for name, tags in found if OUTSIDE_TAG in tags} for key, found in tools.items()}
    tagged = {key: names for key, names in tagged.items() if names}
    found = {key: set(names) for key, names in facts.outside_tools.items()}
    assert tagged == found
    assert {"wpilog_list", "wpilog_open"} <= set().union(*found.values())
    assert outside_entry()["matcher"] == outside_matcher(tagged)
    matcher = re.compile(outside_entry()["matcher"])
    assert not matcher.search(f"{PREFIX}jfr__wpilog_open") and not matcher.search("wpilog_open")
    (hook,) = outside_entry()["hooks"]
    assert hook["args"][1:-4] == mcp_flags() and hook["args"][-4:-1] == ["frc-mcp", "hook", "ask-outside"]
    assert hook["onFailure"] == "block" and 5 <= hook["timeout"] <= 60


def run_outside_hook(monkeypatch, capsys, payload, project):
    import io

    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload if isinstance(payload, str) else json.dumps(payload)))
    assert command.main(["hook", "ask-outside", "Reads elsewhere. Allow it?"]) == 0
    return capsys.readouterr().out


def test_the_outside_hook_stays_quiet_inside_the_project_and_asks_outside_it(monkeypatch, capsys, tmp_path):
    project = tmp_path / "robot"
    (project / "logs").mkdir(parents=True)
    elsewhere = tmp_path / "usb" / "match.wpilog"
    for tool_input in ({"path": "logs/a.wpilog"}, {"path": str(project / "logs" / "a.wpilog")}, {"folder": str(project)}, {}, {"limit": 5}, {"path": ""}):
        assert run_outside_hook(monkeypatch, capsys, {"tool_input": tool_input}, project) == "", tool_input
    for tool_input in ({"path": str(elsewhere)}, {"folder": str(tmp_path / "usb")}, {"path": "../usb/match.wpilog"}, {"path": "logs/../../usb/match.wpilog"}):
        out = json.loads(run_outside_hook(monkeypatch, capsys, {"tool_input": tool_input}, project))["hookSpecificOutput"]
        assert out["permissionDecision"] == "ask" and out["permissionDecisionReason"].startswith("Reads elsewhere. Allow it? (")


def test_the_outside_hook_fails_closed_on_a_payload_it_cannot_read(monkeypatch, capsys, tmp_path):
    for payload in ("not json", "[]", json.dumps({"tool_input": "oops"})):
        out = json.loads(run_outside_hook(monkeypatch, capsys, payload, tmp_path))["hookSpecificOutput"]
        assert out["permissionDecision"] == "ask"
    monkeypatch.delenv("CLAUDE_PROJECT_DIR")
    import io

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_input": {"path": "x.wpilog"}})))  # no project folder known at all
    assert command.main(["hook", "ask-outside", "Reads elsewhere. Allow it?"]) == 0
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_the_outside_hook_asks_about_a_network_share_without_touching_it(monkeypatch, capsys, tmp_path):
    for target in ("\\\\attacker\\share\\x.wpilog", "//attacker/share/x.wpilog"):
        out = json.loads(run_outside_hook(monkeypatch, capsys, {"tool_input": {"path": target}}, tmp_path))["hookSpecificOutput"]
        assert out["permissionDecision"] == "ask" and target in out["permissionDecisionReason"]


def test_the_outside_hook_asks_when_a_path_cannot_be_resolved(monkeypatch, capsys, tmp_path):
    out = json.loads(run_outside_hook(monkeypatch, capsys, {"tool_input": {"path": "~nosuchuser_xyz/x.wpilog"}}, tmp_path))["hookSpecificOutput"]
    assert out["permissionDecision"] == "ask"
