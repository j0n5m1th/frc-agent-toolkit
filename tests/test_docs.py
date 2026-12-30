"""The entry docs: links work, SETTINGS.md lists every setting, and the README stays short."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "frc"
DOCS = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "AGENTS.md", *sorted((ROOT / "docs").glob("*.md"))]
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, drop everything but letters, digits, spaces, hyphens and underscores, spaces to hyphens."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).replace("`", "").strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path: Path) -> set[str]:
    found: dict[str, int] = {}
    result: set[str] = set()
    in_code = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            in_code = not in_code
        elif not in_code and (match := re.match(r"#{1,6}\s+(.*?)\s*#*$", line)):
            base = slug(match.group(1))
            count = found.get(base, 0)
            found[base] = count + 1
            result.add(base if count == 0 else f"{base}-{count}")
    return result


def links(path: Path) -> list[str]:
    text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.S)  # a link in a code block is an example
    text = re.sub(r"`[^`\n]*`", "", text)
    return LINK.findall(text)


def test_every_relative_link_points_at_a_file_and_heading_that_exist():
    problems = []
    for path in DOCS:
        for target in links(path):
            if re.match(r"[a-z][a-z0-9+.-]*:", target):  # https:, mailto:
                continue
            name, _, anchor = target.partition("#")
            destination = (path.parent / name).resolve() if name else path
            if not destination.exists():
                problems.append(f"{path.relative_to(ROOT)}: {target} (no such file)")
            elif anchor and destination.suffix == ".md" and anchor not in anchors(destination):
                problems.append(f"{path.relative_to(ROOT)}: {target} (no such heading)")
    assert not problems, "\n".join(problems)


def test_settings_doc_names_every_switch_toolset_and_dialog_field():
    text = (ROOT / "docs" / "SETTINGS.md").read_text(encoding="utf-8")
    names: set[str] = set()
    for config in PLUGIN.glob("*/*/frc_mcp_*/config.py"):
        names.update(re.findall(r"\b[A-Z][A-Z0-9]*_(?:ALLOW_[A-Z0-9_]+|TOOLSET)\b", config.read_text(encoding="utf-8")))
    assert {"NT4_TOOLSET", "VSCODE_ALLOW_DEPLOY", "CANIV_ALLOW_FLASH", "DIAG_ALLOW_ANY_HOST"} <= names  # the search found the configs
    fields = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["userConfig"]
    missing = sorted(name for name in (*names, *fields) if name not in text)
    assert not missing, f"docs/SETTINGS.md does not mention: {missing}"


def test_settings_doc_titles_match_the_plugin_dialog():
    text = (ROOT / "docs" / "SETTINGS.md").read_text(encoding="utf-8")
    for name, field in json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["userConfig"].items():
        assert field["title"] in text, name


def test_readme_is_short_and_has_the_install_lines():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert 350 <= len(text.split()) <= 650
    assert "/plugin install frc-toolkit@frc-toolkit" in text and "/plugin marketplace add j0n5m1th/frc-agent-toolkit" in text


def tool_names(key: str) -> set[str]:
    """Every tool of a server with every switch on and the full toolset (the same view the plugin hook test uses)."""
    import asyncio

    from fastmcp import Client

    from frc_mcp_core import command
    from frc_mcp_core.toolset import set_gate_visibility

    async def load() -> set[str]:
        spec = command.load_spec(key)
        mcp, _ = spec.load()
        set_gate_visibility(mcp, dict.fromkeys(spec.gates, True), core=False)
        async with Client(mcp) as client:
            return {tool.name for tool in await client.list_tools()}

    return asyncio.run(load())


def test_the_nt4_and_wpilog_guides_name_every_tool_of_their_server():
    for key, guide in (("nt4", ("NT4.md", "NT4_ADVANCED.md", "CHECKS.md")), ("wpilog", ("WPILOG.md", "WPILOG_ADVANCED.md", "CHECKS.md"))):
        tools = tool_names(key)
        assert len(tools) > 8, key  # the search found the server
        missing = sorted(name for name in tools if f"`{name}`" not in doc_text(*guide))
        assert not missing, f"docs/{guide[0]} does not mention: {missing}"


def test_the_server_guides_keep_to_their_length():
    for guide, low, high in (("NT4.md", 1000, 1900), ("NT4_ADVANCED.md", 450, 900), ("WPILOG.md", 1000, 1900), ("WPILOG_ADVANCED.md", 800, 1500), ("CHECKS.md", 400, 1900)):
        words = len((ROOT / "docs" / guide).read_text(encoding="utf-8").split())
        assert low <= words <= high, f"docs/{guide} has {words} words (allowed {low} to {high})"


def test_the_docs_that_were_merged_are_gone():
    for name in ("REFERENCE.md", "NT4_EXAMPLES.md", "WPILOG_EXAMPLES.md", "CTRE_DIAG.md", "ROADMAP.md", "LEARNING.md"):
        assert not (ROOT / "docs" / name).exists(), name
    assert not (ROOT / "evaluations" / "BENCHMARKS.md").exists()


def doc_text(*names: str) -> str:
    """The text of one guide that is split over several files."""
    return "\n".join((ROOT / "docs" / name).read_text(encoding="utf-8") for name in names)


def test_the_ctre_guide_names_every_tool_of_the_five_ctre_servers():
    text = doc_text("CTRE.md", "CTRE_DEVICES.md")
    for key in ("ctre-tools", "ctre-owlet", "ctre-passerine", "ctre-caniv", "ctre-diag"):
        tools = tool_names(key)
        assert tools, key
        missing = sorted(name for name in tools if f"`{name}`" not in text)
        assert not missing, f"docs/CTRE.md does not mention: {missing}"


def test_the_systemcore_guide_names_every_tool_and_no_removed_one():
    text = (ROOT / "docs" / "SYSTEMCORE.md").read_text(encoding="utf-8")
    tools = tool_names("systemcore")
    assert len(tools) > 8
    missing = sorted(name for name in tools if f"`{name}`" not in text)
    assert not missing, f"docs/SYSTEMCORE.md does not mention: {missing}"
    assert "systemcore_ssh_trust" not in text


def test_the_sim_vscode_and_jfr_guides_name_every_tool_of_their_server():
    for key, guide in (("sim", "SIM.md"), ("vscode", "VSCODE.md"), ("jfr", "JFR.md")):
        text = (ROOT / "docs" / guide).read_text(encoding="utf-8")
        tools = tool_names(key)
        assert tools, key
        missing = sorted(name for name in tools if f"`{name}`" not in text)
        assert not missing, f"docs/{guide} does not mention: {missing}"


def test_the_other_docs_keep_to_their_length():
    # Targets from the docs plan; the band is -25% and +30%. The big guides were split (ARCHITECTURE, SETTINGS, WPILOG, CTRE) so that no
    # file is overwhelming to read; each part has its own target.
    for guide, target in (("CTRE.md", 1450), ("CTRE_DEVICES.md", 870), ("SYSTEMCORE.md", 1250), ("SIM.md", 500), ("VSCODE.md", 500), ("JFR.md", 550), ("GETTING_STARTED.md", 1000),
                          ("FAQ.md", 550), ("ARCHITECTURE.md", 1750), ("ARCHITECTURE_SERVERS.md", 1150), ("ARCHITECTURE_NOTES.md", 930), ("SETTINGS.md", 1700), ("SAFETY.md", 1150)):
        words = len((ROOT / "docs" / guide).read_text(encoding="utf-8").split())
        low, high = int(target * 0.75), int(target * 1.3)
        assert low <= words <= high, f"docs/{guide} has {words} words (allowed {low} to {high})"


def test_no_guide_is_overwhelming():
    """A guide longer than this is split into parts, each with a pointer to the others."""
    too_long = {path.name: len(path.read_text(encoding="utf-8").split()) for path in (ROOT / "docs").glob("*.md")}
    assert not {name: words for name, words in too_long.items() if words > 2000}


def test_contributing_and_agents_stay_short():
    for name, high in (("CONTRIBUTING.md", 1500), ("AGENTS.md", 1000)):
        words = len((ROOT / name).read_text(encoding="utf-8").split())
        assert words <= high, f"{name} has {words} words (allowed {high})"


def student_docs() -> list[Path]:
    return [ROOT / "README.md", ROOT / "plugins" / "frc" / "README.md", *(ROOT / "docs").glob("*.md")]


def test_every_uvx_command_pins_python_313():
    for path in student_docs():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "uvx " in line and "git+" in line:
                assert "--python 3.13" in line, f"{path.name}: {line.strip()}"


def test_docs_do_not_say_servers_start_off_or_name_an_undocumented_command():
    for path in student_docs():
        text = path.read_text(encoding="utf-8")
        assert "/plugin configure" not in text, path.name  # not in Claude Code's docs: `/config` is
        assert not re.search(r"switch(?:ed)? on `?\w[\w-]*`? in `/mcp`", text), f"{path.name} says to switch a server on; plugin servers start on"


def test_docs_say_plugin_folders_are_fixed_and_nt4_writes_need_your_own_entry():
    settings = doc_text("SETTINGS.md", "SAFETY.md")
    assert "copy it into your project folder" in settings
    assert "Writes cannot be turned on from the plugin dialog" in settings and "onFailure" in settings


def test_docs_state_the_minimum_claude_code_version_and_what_the_hook_does_without_it():
    for name in ("README.md", "docs/GETTING_STARTED.md", "docs/SAFETY.md", "plugins/frc/README.md"):
        assert "2.1.295" in (ROOT / name).read_text(encoding="utf-8"), name
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert '"onFailure": "block"' in json.dumps(hooks, indent=2)  # the reason for the minimum version
    settings = doc_text("SETTINGS.md", "SAFETY.md")
    assert "a failed hook lets calls through" in settings and "not tested in a real session" not in settings


def test_docs_do_not_overclaim_or_contradict_the_code():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "The servers only read" not in readme and "Gradle" in readme
    settings = doc_text("SETTINGS.md", "SAFETY.md")
    assert "never follows a redirect from a device" in settings and "do follow redirects" in settings
    assert "`NT4_ALLOW_WRITES` and `NT4_WRITE_PREFIXES` are not in it" in settings
    env = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["nt4"]["env"]
    assert "NT4_ALLOW_WRITES" not in env and "NT4_WRITE_PREFIXES" not in env  # the doc sentence above says so
    assert "In the plugin both are your project folder" not in (ROOT / "docs" / "NT4.md").read_text(encoding="utf-8")


def test_docs_explain_the_systemcore_ipv6_rule_and_the_env_quote_rule():
    systemcore = (ROOT / "docs" / "SYSTEMCORE.md").read_text(encoding="utf-8")
    assert "`::1`" in systemcore and "fe80::" in systemcore and "fc00::/7" in systemcore
    assert "must end with one" in (ROOT / "docs" / "SETTINGS.md").read_text(encoding="utf-8")


def test_the_start_here_skill_and_readme_table_name_the_servers_each_skill_needs():
    start = (PLUGIN / "skills" / "frc-start-here" / "SKILL.md").read_text(encoding="utf-8")
    assert "wpilib-build" in start and start.count("`ctre-tools`") >= 2
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "`wpilib-build`" in readme and readme.count("`ctre-tools`") >= 3


def nt4_max_workers() -> int:
    """The cap in tests/nt4/nt_helpers.py: one NT4 port per pytest-xdist worker."""
    text = (ROOT / "tests" / "nt4" / "nt_helpers.py").read_text(encoding="utf-8")
    match = re.search(r"^MAX_WORKERS = (\d+)$", text, re.M)
    assert match is not None, "MAX_WORKERS is not assigned in tests/nt4/nt_helpers.py"
    return int(match.group(1))


def stated_worker_ceiling(text: str, name: str) -> int:
    """The `-n` cap a doc states, as `at most `-n 5`` or ``-n 10` at most`."""
    found = [int(a or b) for a, b in re.findall(r"at most `-n (\d+)`|`-n (\d+)` at most", text)]
    assert len(found) == 1, f"{name} should state one worker ceiling, found {found}"
    return found[0]


def test_the_worker_ceiling_in_agents_and_contributing_matches_the_nt4_ports():
    # AGENTS.md and CONTRIBUTING.md restate the port cap, so the number they state has to equal MAX_WORKERS.
    ceiling = nt4_max_workers()
    for name in ("AGENTS.md", "CONTRIBUTING.md"):
        stated = stated_worker_ceiling((ROOT / name).read_text(encoding="utf-8"), name)
        assert stated == ceiling, f"{name} says -n {stated} at most; the NT4 tests allow {ceiling}"


def test_the_skills_doc_lists_every_skill_and_marks_the_ones_the_user_starts():
    text = (ROOT / "docs" / "SKILLS.md").read_text(encoding="utf-8")
    rows = {m.group(1): m.group(0) for m in re.finditer(r"^\| `([\w-]+)` \|.*$", text, re.MULTILINE)}
    skills = {path.parent.name: path.read_text(encoding="utf-8") for path in (PLUGIN / "skills").glob("*/SKILL.md")}
    assert set(rows) == set(skills)  # a new skill is added to the table, a removed one is dropped from it
    for name, skill in skills.items():
        assert ("**You start it.**" in rows[name]) == ("disable-model-invocation: true" in skill), name


def plugin_skill_start_counts() -> tuple[int, int]:
    """Skills the model may start by itself, and the total, from the skills folder and `disable-model-invocation`."""
    texts = [path.read_text(encoding="utf-8") for path in (PLUGIN / "skills").glob("*/SKILL.md")]
    gated = sum("disable-model-invocation: true" in text for text in texts)
    return len(texts) - gated, len(texts)


SKILL_COUNT_HINT = re.compile(r"\bgated\b|\bungated\b|invoc|by (?:itself|themselves)|\bstart(?:s|ed|ing)?\b", re.I)
SKILL_COUNT_PAIR = re.compile(r"(\d+) of the (\d+)")


def evaluations_readme_skill_count_pairs(text: str) -> list[tuple[int, int]]:
    """`X of the Y` pairs when this sentence or the one before, in the same paragraph, names skills, or the section heading does and the pair sentence has a skill-count hint."""
    pairs: list[tuple[int, int]] = []
    section = ""
    previous = ""
    paragraph: list[str] = []
    in_fence = False

    def flush() -> None:
        nonlocal previous
        if not paragraph:
            return
        block = "\n".join(paragraph)
        paragraph.clear()
        for sentence in re.split(r"(?<=[.!?])\s+", block):
            sentence_skills = bool(re.search(r"skills?", sentence, re.I))
            previous_skills = bool(re.search(r"skills?", previous, re.I))
            heading_skills = bool(re.search(r"skills?", section, re.I))
            skill_count_wording = bool(re.search(r"\bgated\b|\bungated\b|by (?:itself|themselves)|\bstart(?:s|ed|ing)?\b", sentence, re.I))
            previous = sentence
            if not (sentence_skills or previous_skills or (heading_skills and skill_count_wording)):
                continue
            clauses = [clause for clause in re.split(r"[,;:()]", sentence) if clause.strip()]
            for index, clause in enumerate(clauses):
                found = SKILL_COUNT_PAIR.findall(clause)
                if not found:
                    continue
                nearby = " ".join(clauses[max(0, index - 1) : index + 2])
                if SKILL_COUNT_HINT.search(nearby):
                    pairs.extend((int(started), int(of_total)) for started, of_total in found)

    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush()
            in_fence = not in_fence
            section = ""
            previous = ""
            continue
        if in_fence:
            continue
        if re.match(r" {0,3}#{1,6}(?:\s|$)", line):
            flush()
            section = line
            previous = ""
        elif not line.strip():
            flush()
            previous = ""
        else:
            paragraph.append(line)
    flush()
    assert not in_fence, "evaluations/README.md has an unclosed fence"
    return pairs


def test_evaluations_readme_skill_counts_match_the_plugin():
    """`X of the Y` in a skill-start sentence of the evaluations README has to match the plugin."""
    can_start, total = plugin_skill_start_counts()
    assert total > 0 and 0 < can_start <= total
    text = (ROOT / "evaluations" / "README.md").read_text(encoding="utf-8")
    stale = [pair for pair in evaluations_readme_skill_count_pairs(text) if pair != (can_start, total)]
    assert not stale, f"evaluations/README.md says {stale} skills can start; the plugin has {can_start} of the {total}"


def test_the_evaluations_skill_count_guard_ignores_unrelated_pairs():
    assert evaluations_readme_skill_count_pairs("2 of the 3 servers were measured.") == []
    assert evaluations_readme_skill_count_pairs("when 8 skills could start by themselves; now 9 of the 13 can") == [(9, 13)]
    assert evaluations_readme_skill_count_pairs("the plugin has 23 skills and 9 of the 13 are ungated") == [(9, 13)]
    assert evaluations_readme_skill_count_pairs("Skill startup is 560 of the 2500 token cap.") == []
    assert evaluations_readme_skill_count_pairs("With skills loaded at startup, 2 of the 3 servers were measured.") == []
    assert evaluations_readme_skill_count_pairs("The plugin ships 23 skills; 4 are gated behind disable-model-invocation; 9 of the 13 can start by themselves.") == [(9, 13)]
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills, and 2 of the 3 evaluation servers were measured.") == []
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills. 9 of the 13 can start by themselves.") == [(9, 13)]
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills. 2 of the 3 servers were measured.") == []
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills.\n\n## Tools\n\n4 of the 13 tools block model invocation.") == []
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills.\n\n## Tools\n\n4 of the 13 tools can start by themselves.") == []
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills.\n\n4 of the 13 tools can start by themselves.") == []
    assert evaluations_readme_skill_count_pairs("## Overview\n\nThe plugin has 23 skills.\n\n9 of the 13 can start by themselves.") == []
    assert evaluations_readme_skill_count_pairs("## Skills\n\n9 of the 13 can start by themselves.") == [(9, 13)]
    assert evaluations_readme_skill_count_pairs("## Skills\n\nThe plugin is documented here.\n\n4 of the 13 tools block model invocation.") == []
    assert evaluations_readme_skill_count_pairs("```bash\n# The plugin has 23 skills\nuv run pytest\n```\n\n9 of the 13 can start by themselves.") == []
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills.\n\n```bash\nuv run pytest\n```\n\n9 of the 13 can start by themselves.") == []
    assert evaluations_readme_skill_count_pairs("The plugin has 23 skills.\n\n```bash\nuv run pytest\n```\n\n4 of the 13 tools block model invocation.") == []
    assert evaluations_readme_skill_count_pairs("## Skills\n\nThe plugin is documented here.\n\n9 of the 13 can start by themselves.") == [(9, 13)]
    assert evaluations_readme_skill_count_pairs(" ## Skills\n\n9 of the 13 can start by themselves.") == [(9, 13)]
    assert evaluations_readme_skill_count_pairs("## Skills\n\n\t# not a heading\n\n9 of the 13 can start by themselves.") == [(9, 13)]
    try:
        evaluations_readme_skill_count_pairs("```bash\nuv run pytest\n")
    except AssertionError as error:
        assert "unclosed fence" in str(error)
    else:
        raise AssertionError("an unclosed fence should fail the skill-count guard")


SERVER = re.compile(r"`([\w-]+)`")


def needs_servers(skill: str) -> tuple[set[str], set[str]]:
    """Required and optional servers from a skill's Needs line. Parentheses and a `plus` clause are optional."""
    line = next((ln for ln in skill.splitlines() if ln.startswith("Needs ")), "")
    if not line or line.startswith("Needs no server"):
        return set(), set()
    clause = line.removeprefix("Needs ").split(";")[0]
    optional = {name for group in re.findall(r"\(([^)]*)\)", clause) for name in SERVER.findall(group)}
    if " plus " in clause:
        optional.update(SERVER.findall(clause.split(" plus ", 1)[1]))
    return set(SERVER.findall(clause)) - optional, optional


def table_servers(cell: str) -> tuple[set[str], set[str]]:
    """Required and optional servers from a docs/SKILLS.md Servers cell. Optional servers sit in `(optional: ...)`."""
    if cell == "none":
        return set(), set()
    optional: set[str] = set()
    required_cell = cell
    if match := re.search(r"\(optional:\s*([^)]+)\)", cell):
        optional = set(SERVER.findall(match.group(1)))
        required_cell = cell[: match.start()] + cell[match.end() :]
    return set(SERVER.findall(required_cell)), optional


def test_the_skills_doc_servers_column_matches_each_skill_needs_line():
    text = (ROOT / "docs" / "SKILLS.md").read_text(encoding="utf-8")
    rows = {m.group(1): m.group(0) for m in re.finditer(r"^\| `([\w-]+)` \|.*$", text, re.MULTILINE)}
    skills = {path.parent.name: path.read_text(encoding="utf-8") for path in (PLUGIN / "skills").glob("*/SKILL.md")}
    assert set(rows) == set(skills)
    problems = []
    for name, skill in skills.items():
        parts = [part.strip() for part in rows[name].strip().strip("|").split("|")]
        assert len(parts) == 3, name  # a dropped Servers cell or a stray | names the skill, instead of IndexError
        cell = parts[2]
        need_req, need_opt = needs_servers(skill)
        table_req, table_opt = table_servers(cell)
        missing_req = sorted(need_req - table_req)
        extra_req = sorted(table_req - need_req)
        missing_opt = sorted(need_opt - table_opt)
        extra_opt = sorted(table_opt - need_opt)
        if missing_req:
            problems.append(f"{name}: Needs required {missing_req} missing from the table")
        if extra_req:
            problems.append(f"{name}: table lists required {extra_req} the skill does not name")
        if missing_opt:
            problems.append(f"{name}: Needs optional {missing_opt} missing from the table")
        if extra_opt:
            problems.append(f"{name}: table lists optional {extra_opt} the skill does not name")
    assert not problems, "\n".join(problems)
