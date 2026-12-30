"""Which files are robot logs is one list in `frc_mcp_core.log_files`. The texts an assistant reads are plain words, so these
tests keep them in step with that list. The 250-character server instructions cannot name every spelling, so they must name
the suffix family: `.wpilog` and compressed `.wpilogxz`.
"""

import pytest
from repo_layout import FRC, ROOT

from frc_mcp_core.log_files import WPILOG, WPILOG_SUFFIXES, WPILOGXZ
from frc_mcp_systemcore import logs
from frc_mcp_wpilog import config
from frc_mcp_wpilog.spec import server_instructions

TEXTS = {
    "server instructions (full)": lambda: server_instructions(False),
    "server instructions (core)": lambda: server_instructions(True),
    **{name: lambda name=name: (FRC / name).read_text(encoding="utf-8")
       for name in ("skills/wpilib-log-analysis/SKILL.md", "agents/match-log-analyst.md", ".claude-plugin/plugin.json",
                    "skills/systemcore/references/tools.md")},
}

DOCS = {
    "docs/SYSTEMCORE.md": lambda: (ROOT / "docs" / "SYSTEMCORE.md").read_text(encoding="utf-8"),
    "skills/systemcore/references/tools.md": lambda: (FRC / "skills/systemcore/references/tools.md").read_text(encoding="utf-8"),
}

# The old assistant-facing wording, before compressed logs were named.
_OLD_INSTRUCTION = "Recorded robot logs (.wpilog, Driver Station): what happened in a match, past values, faults."
_OLD_TOOLS = "- `systemcore_logs`: `kind` is `wpilog`, `hoot` or `other`; `limit` up to 200."


def test_the_log_server_and_systemcore_use_the_shared_suffix_list():
    for suffix in WPILOG_SUFFIXES:
        name = f"match{suffix}"
        assert config._is_log(name), name
        assert logs.kind_of(name) == "wpilog", name
    assert not config._is_log("notes.xz")
    assert logs.kind_of("notes.xz") == "other"


@pytest.mark.parametrize("name", sorted(TEXTS))
def test_the_texts_an_assistant_reads_name_the_compressed_log(name):
    text = TEXTS[name]()
    assert WPILOG in text, name
    assert WPILOGXZ in text, name


def test_the_old_instruction_wording_fails_the_suffix_family_check():
    assert WPILOG in _OLD_INSTRUCTION
    assert WPILOGXZ not in _OLD_INSTRUCTION


@pytest.mark.parametrize("name", sorted(DOCS))
def test_the_systemcore_docs_count_compressed_logs_as_wpilog(name):
    text = DOCS[name]()
    assert WPILOGXZ in text, name
    assert "wpilog" in text, name


def test_the_old_systemcore_skill_reference_fails_the_docs_check():
    assert WPILOGXZ not in _OLD_TOOLS
