"""The verification skill's uv run commands pin Python 3.13, the same interpreter CI uses."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / ".cursor" / "skills" / "verify-frc-agent-toolkit"
MD_FILES = sorted(SKILL_DIR.rglob("*.md"))
UV_RUN = re.compile(r"\buv run\b")


def test_verification_skill_markdown_exists():
    assert MD_FILES, "verification skill markdown is missing"
    assert (SKILL_DIR / "SKILL.md").is_file()


def test_every_uv_run_in_the_verification_skill_pins_python_3_13():
    missing = []
    found = 0
    for path in MD_FILES:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if UV_RUN.search(line):
                found += 1
                if "--python 3.13" not in line:
                    missing.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert found, "no uv run commands found in the verification skill"
    assert not missing, "uv run without --python 3.13:\n" + "\n".join(missing)
