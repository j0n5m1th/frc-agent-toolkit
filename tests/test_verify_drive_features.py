"""Lock helpers/drive.py to the verification feature map.

FEATURES must name the same journeys as features/*.md (except README.md). Each
feature file's driving commands and observable strings must stay in the matching
drive_* function, so a helper that drops a required check fails here.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".cursor" / "skills" / "verify-frc-agent-toolkit"
DRIVE = SKILL / "helpers" / "drive.py"
FEATURES_DIR = SKILL / "features"

BACKTICK = re.compile(r"`([^`]+)`")
TOOL = re.compile(r"\b(?:nt4|wpilog|sim|wpilib)_[a-z0-9_]+\b")
SERVER = re.compile(r"\bmcp-wpilib-[a-z]+\b")
PLACEHOLDER = re.compile(r"<[^>]+>")
NUMERIC = re.compile(r"^[0-9]+(?:\.[0-9]+)?(?:e-?[0-9]+)?$")
# Non-driving bullets, named exactly so a real step such as "Drive the robot to ..."
# still enters the required set.
NON_DRIVING_BULLETS = frozenset(
    {
        "Drive the live feature.",
        "Drive the log feature.",
        "Drive the setup feature.",
        "Drive the project feature.",
        "Drive the safety feature.",
        "Proof.",
    }
)


def feature_ids() -> list[str]:
    return sorted(path.stem for path in FEATURES_DIR.glob("*.md") if path.name != "README.md")


def drive_source() -> str:
    return DRIVE.read_text(encoding="utf-8")


def parse_drive() -> tuple[tuple[str, ...], dict[str, str], dict[str, ast.AsyncFunctionDef]]:
    source = drive_source()
    tree = ast.parse(source)
    features: tuple[str, ...] | None = None
    drivers: dict[str, str] = {}
    functions: dict[str, ast.AsyncFunctionDef] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "FEATURES":
                    value = ast.literal_eval(node.value)
                    features = tuple(value)
                if isinstance(target, ast.Name) and target.id == "DRIVERS" and isinstance(node.value, ast.Dict):
                    for key, val in zip(node.value.keys, node.value.values, strict=True):
                        if isinstance(key, ast.Constant) and isinstance(val, ast.Name):
                            drivers[str(key.value)] = val.id
        if isinstance(node, ast.AsyncFunctionDef):
            functions[node.name] = node
    assert features is not None, "drive.py must define FEATURES"
    return features, drivers, functions


def driving_section(text: str) -> str:
    match = re.search(r"^## Driving it with functional_tests\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, "feature file is missing the Driving section"
    return match.group(1)


def action_bullets(section: str) -> list[str]:
    bullets: list[str] = []
    for line in section.splitlines():
        if line.startswith("- **"):
            bullets.append(line)
        elif bullets and line.startswith("  "):
            bullets[-1] += " " + line.strip()
    kept: list[str] = []
    for bullet in bullets:
        label = re.match(r"- \*\*(.+?)\*\*", bullet)
        name = label.group(1) if label else ""
        if name in NON_DRIVING_BULLETS:
            continue
        kept.append(bullet)
    return kept


def normalize_cli(command: str) -> str | None:
    start = command.find("frc-mcp")
    if start < 0:
        return None
    text = PLACEHOLDER.sub("", command[start:])
    return re.sub(r"\s+", " ", text).strip()


def distinctive(token: str) -> bool:
    if "<" in token or ">" in token or '"' in token:
        return False
    if token.endswith((".json", ".txt", ".md", ".py")):
        return False
    if "drive.py" in token or "functional_tests" in token or "tempfile" in token:
        return False
    if NUMERIC.match(token):
        return False
    return (" " in token) or token.startswith("/") or (":" in token) or ("." in token) or token == "tools/list"


def required_from_feature(text: str) -> list[str]:
    required: list[str] = []
    seen: set[str] = set()
    for bullet in action_bullets(driving_section(text)):
        for token in BACKTICK.findall(bullet):
            if "<" in token or ">" in token:
                continue
            items: list[str] = []
            cli = normalize_cli(token)
            if cli:
                items.append(cli)
            items.extend(TOOL.findall(token))
            items.extend(SERVER.findall(token))
            if token.startswith("{") or (distinctive(token) and "frc-mcp" not in token):
                items.append(token)
            for item in items:
                if item not in seen:
                    seen.add(item)
                    required.append(item)
    return required


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _joined_string_list(node: ast.AST) -> str | None:
    """Join a uv_run argv list. None if any element is not a constant string."""
    if not isinstance(node, ast.List):
        return None
    parts: list[str] = []
    for elt in node.elts:
        if not (isinstance(elt, ast.Constant) and isinstance(elt.value, str)):
            return None
        parts.append(elt.value)
    return " ".join(parts) if parts else None


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def drive_evidence(fn: ast.AsyncFunctionDef) -> dict[str, Any]:
    """Collect the executable commands, tool calls, and assertion strings in one drive_* function."""
    uv_commands: list[str] = []
    incomplete_uv_run = False
    call_tools: list[str] = []
    call_args: list[Any] = []
    empty_calls = False
    clients: list[str] = []
    assertion_strings: list[str] = []
    lists_tools = False
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if name == "uv_run" and node.args:
            command = _joined_string_list(node.args[0])
            if command:
                uv_commands.append(command)
            else:
                incomplete_uv_run = True
        elif name == "call" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            call_tools.append(str(node.args[1].value))
            if len(node.args) == 2:
                empty_calls = True
            elif len(node.args) >= 3:
                value = _literal(node.args[2])
                call_args.append(value)
                if value == {}:
                    empty_calls = True
        elif name == "client" and node.args and isinstance(node.args[0], ast.Constant):
            clients.append(str(node.args[0].value))
        elif name == "tool_names":
            lists_tools = True
        elif name == "record" and len(node.args) >= 4:
            for sub in ast.walk(node.args[3]):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    assertion_strings.append(sub.value)
    return {
        "uv_commands": uv_commands,
        "incomplete_uv_run": incomplete_uv_run,
        "call_tools": call_tools,
        "call_args": call_args,
        "empty_calls": empty_calls,
        "clients": clients,
        "assertion_strings": assertion_strings,
        "lists_tools": lists_tools,
    }


def item_represented(item: str, evidence: dict[str, Any]) -> bool:
    in_assertion = any(item in text for text in evidence["assertion_strings"])
    # CLI commands have no colon; a doctor stdout line such as
    # "frc-mcp doctor: looking at this computer only" is an observable.
    if item.startswith("frc-mcp") and ":" not in item:
        return any(item in command for command in evidence["uv_commands"])
    if TOOL.fullmatch(item):
        if item in evidence["call_tools"]:
            return True
        # safety-defaults names listed tools in the tools/list assertion, not a call.
        return bool(evidence["lists_tools"]) and in_assertion
    if SERVER.fullmatch(item):
        return item in evidence["clients"]
    if item == "tools/list":
        return bool(evidence["lists_tools"])
    if item == "{}":
        return bool(evidence["empty_calls"])
    if item.startswith("{"):
        try:
            wanted = json.loads(item)
        except json.JSONDecodeError:
            return False
        return wanted in evidence["call_args"]
    return in_assertion


def test_drive_features_match_the_feature_files():
    features, drivers, functions = parse_drive()
    ids = feature_ids()
    assert set(features) == set(ids)
    assert set(drivers) == set(features)
    for feature in features:
        expected = "drive_" + feature.replace("-", "_")
        assert drivers[feature] == expected
        assert expected in functions, f"drive.py is missing {expected}"


def test_the_feature_parser_finds_the_required_setup_and_log_checks():
    setup = required_from_feature((FEATURES_DIR / "setup-check.md").read_text(encoding="utf-8"))
    match = required_from_feature((FEATURES_DIR / "match-log.md").read_text(encoding="utf-8"))
    assert "frc-mcp wpilog check practice.wpilog" in setup
    assert "30.0 s" in setup
    assert "30.0 s" in match
    assert "enabled in auto: 2.0 s to 17.0 s" in match
    assert "enabled in teleop: 19.0 s to 29.0 s" in match


def test_each_feature_drive_represents_required_commands_and_assertions():
    _features, drivers, functions = parse_drive()
    problems: list[str] = []
    for feature in feature_ids():
        path = FEATURES_DIR / f"{feature}.md"
        required = required_from_feature(path.read_text(encoding="utf-8"))
        assert required, (
            f"{path} produced no required drive checks from '## Driving it with functional_tests'. "
            "Each driving bullet must contain a backticked command or a literal observable string."
        )
        evidence = drive_evidence(functions[drivers[feature]])
        missing = [item for item in required if not item_represented(item, evidence)]
        required_cli = [item for item in required if item.startswith("frc-mcp") and ":" not in item]
        if evidence["incomplete_uv_run"] and required_cli:
            problems.append(f"{feature}: a uv_run argv list has a non-constant element")
        if missing:
            problems.append(f"{feature}: {missing}")
    assert not problems, "drive.py is missing feature-file checks:\n" + "\n".join(problems)
