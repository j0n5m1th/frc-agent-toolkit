"""Lock helpers/drive.py to the verification feature map.

FEATURES must name the same journeys as features/*.md (except README.md). Each
feature file's driving commands and observable strings must stay in the matching
drive_* function, so a helper that drops a required check fails here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".cursor" / "skills" / "verify-frc-agent-toolkit"
DRIVE = SKILL / "helpers" / "drive.py"
FEATURES_DIR = SKILL / "features"

BACKTICK = re.compile(r"`([^`]+)`")
TOOL = re.compile(r"\b(?:nt4|wpilog|sim|wpilib)_[a-z0-9_]+\b")
SERVER = re.compile(r"\bmcp-wpilib-[a-z]+\b")
PLACEHOLDER = re.compile(r"<[^>]+>")
NUMERIC = re.compile(r"^[0-9]+(?:\.[0-9]+)?(?:e-?[0-9]+)?$")
SKIP_BULLET = re.compile(r"^(Drive the |Proof\.)")


def feature_ids() -> list[str]:
    return sorted(path.stem for path in FEATURES_DIR.glob("*.md") if path.name != "README.md")


def drive_source() -> str:
    return DRIVE.read_text(encoding="utf-8")


def parse_drive() -> tuple[tuple[str, ...], dict[str, str], dict[str, str]]:
    source = drive_source()
    tree = ast.parse(source)
    features: tuple[str, ...] | None = None
    drivers: dict[str, str] = {}
    functions: dict[str, str] = {}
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
            functions[node.name] = ast.get_source_segment(source, node) or ""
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
        if SKIP_BULLET.match(name):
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
        source = functions[drivers[feature]]
        required = required_from_feature((FEATURES_DIR / f"{feature}.md").read_text(encoding="utf-8"))
        assert required, f"{feature}.md produced no required drive checks"
        missing = [item for item in required if item not in source]
        if missing:
            problems.append(f"{feature}: {missing}")
    assert not problems, "drive.py is missing feature-file checks:\n" + "\n".join(problems)
