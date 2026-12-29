"""Which files are robot logs is written down in more than one place. The Systemcore server cannot import the log server (servers never
import each other), and the texts an assistant reads are plain words, so these tests keep them all in step."""

import pytest
from repo_layout import FRC

from frc_mcp_systemcore import logs
from frc_mcp_wpilib import wpilog_writer
from frc_mcp_wpilog import xzlog
from frc_mcp_wpilog.spec import server_instructions

TEXTS = {
    "server instructions (full)": lambda: server_instructions(False),
    "server instructions (core)": lambda: server_instructions(True),
    **{name: lambda name=name: (FRC / name).read_text(encoding="utf-8")
       for name in ("skills/wpilib-log-analysis/SKILL.md", "agents/match-log-analyst.md", ".claude-plugin/plugin.json", "skills/systemcore/references/tools.md")},
}


def test_the_systemcore_counts_the_files_the_log_server_opens_as_wpilogs():
    assert set(logs._WPILOG_SUFFIXES) == {wpilog_writer.SUFFIX, *xzlog.SUFFIXES}


@pytest.mark.parametrize("name", sorted(TEXTS))
def test_the_texts_an_assistant_reads_name_the_compressed_log(name):
    assert xzlog.SUFFIX in TEXTS[name]()
