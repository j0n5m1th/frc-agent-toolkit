"""Checks on the CI files. No network."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
GH = ROOT / ".github"
WORKFLOWS = sorted((GH / "workflows").glob("*.yml"))
SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
# Actions allowed without a SHA pin, with the reason. Empty when every pin was verified.
UNPINNED_ALLOWLIST: dict[str, str] = {}


def load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def uses(path: Path) -> list[str]:
    return re.findall(r"^\s*-?\s*uses:\s*(\S+)", path.read_text(encoding="utf-8"), re.M)


def test_workflows_exist():
    names = {p.name for p in WORKFLOWS}
    assert {"test.yml", "release.yml"} <= names


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_rules(path):
    text = path.read_text(encoding="utf-8")
    data = load(path)
    assert "permissions" in data, "set top-level permissions"
    assert "pull_request_target" not in text
    for ref in uses(path):
        assert SHA.match(ref) or ref in UNPINNED_ALLOWLIST, f"pin {ref} by commit SHA"
    for line in text.splitlines():
        if re.search(r"\buv (run|sync)\b", line):
            assert "--project plugins/frc" in line, line
            assert "--python 3.13" in line, line  # the interpreter the plugin runs on, not whatever uv finds first


def test_the_functional_harness_runs_on_linux_and_macos():
    """Windows cannot start the CTRE stand-in batch files (the runner uses CreateProcess, not a shell)."""
    steps = [step for step in load(GH / "workflows" / "test.yml")["jobs"]["test"]["steps"] if "functional_tests/cli.py" in step.get("run", "")]
    assert len(steps) == 1
    step = steps[0]
    assert "--target fake" in step["run"] and "--python 3.13" in step["run"]
    assert step.get("if") == "runner.os != 'Windows'"
    release = (GH / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "functional_tests/cli.py" in release and "--target fake" in release


def test_matrix_has_three_oses_and_runs_on_pull_requests():
    data = load(GH / "workflows" / "test.yml")
    assert set(data["jobs"]["test"]["strategy"]["matrix"]["os"]) == {"ubuntu-latest", "windows-latest", "macos-latest"}
    triggers = data[True] if True in data else data["on"]  # YAML 1.1 reads a bare `on` as True
    assert "pull_request" in triggers


def test_release_has_no_pypi():
    text = (GH / "workflows" / "release.yml").read_text(encoding="utf-8").lower()
    for word in ("pypi", "twine", "uv publish"):
        assert word not in text


def test_dependabot():
    data = load(GH / "dependabot.yml")
    kinds = {u["package-ecosystem"]: u["directory"] for u in data["updates"]}
    assert kinds == {"uv": "/plugins/frc", "github-actions": "/"}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_uv_and_claude_code_versions_are_pinned(path):
    steps = [step for job in load(path)["jobs"].values() for step in job["steps"]]
    for step in steps:
        if str(step.get("uses", "")).startswith("astral-sh/setup-uv@"):
            assert re.fullmatch(r"\d+\.\d+\.\d+", str(step.get("with", {}).get("version", ""))), "pin the uv version"
        if "npm install" in step.get("run", ""):
            assert re.search(r"@anthropic-ai/claude-code@\d+\.\d+\.\d+$", step["run"]), "pin the Claude Code version"


@pytest.mark.parametrize("name", ["test.yml", "release.yml"])
def test_ci_checks_that_the_lock_file_matches_pyproject(name):
    # The plugin runs `uv run --frozen`, which trusts uv.lock as it is. A stale lock would pass CI and break every server.
    text = (GH / "workflows" / name).read_text(encoding="utf-8")
    assert "uv lock --check --project plugins/frc" in text
    assert text.index("uv lock --check") < text.index("uv sync"), "check the lock before anything installs"


# Any way of starting pytest on one line. A prefix glued to the word (`python -m `, `uv run `) would miss
# `uv run --project plugins/frc pytest -n 20`, which is how this repo writes uv commands.
PYTEST_N = re.compile(r"pytest\b[^\n]*\s-n (\d+)\b")


def test_the_worker_count_pattern_sees_pytest_however_it_is_started():
    assert PYTEST_N.findall("uv run --project plugins/frc --python 3.13 python -m pytest -q -n 4") == ["4"]
    assert PYTEST_N.findall("uv run pytest -n 20") == ["20"]
    assert PYTEST_N.findall("pytest -n 20") == ["20"]
    assert PYTEST_N.findall("uv run --project plugins/frc pytest -n 8") == ["8"]
    assert PYTEST_N.findall("python -m pytest -q tests/test_versions.py") == []


def test_ci_pytest_workers_stay_within_the_nt4_port_ceiling():
    # The same cap tests/nt4/nt_helpers.py sets. More workers than that have no NT4 port.
    text = (ROOT / "tests" / "nt4" / "nt_helpers.py").read_text(encoding="utf-8")
    match = re.search(r"^MAX_WORKERS = (\d+)$", text, re.M)
    assert match is not None, "MAX_WORKERS is not assigned in tests/nt4/nt_helpers.py"
    ceiling = int(match.group(1))
    for name in ("test.yml", "release.yml"):
        workflow = (GH / "workflows" / name).read_text(encoding="utf-8")
        counts = [int(n) for n in PYTEST_N.findall(workflow)]
        assert counts, f"{name} does not run the suite with -n"
        over = [n for n in counts if n > ceiling]
        assert not over, f"{name} uses -n {over}; the NT4 tests allow {ceiling}"


# Full-suite pytest in CI. Skip the versions-only check and the NT4 flake-hunt loop.
SUITE_PYTEST = re.compile(r"python -m pytest\b(?![^\n]*tests/(?:test_versions\.py|nt4\b))[^\n]*")
# Flags every full-suite run in test.yml and release.yml must share.
SHARED_SUITE_FLAGS = ("-q", "-n 4")
CACHE_OFF = "-p no:cacheprovider"
# Seen on Windows CI when ntcore aborted in nt_server teardown (runs 50448349972, 50922330312, 52230734323).
NTCORE_ABORT_MARKERS = ("Fatal Python error: Aborted", "nt_server")


def workflow_text(name: str) -> str:
    return (GH / "workflows" / name).read_text(encoding="utf-8")


def run_tests_script() -> str:
    steps = [step for step in load(GH / "workflows" / "test.yml")["jobs"]["test"]["steps"] if step.get("name") == "Run tests"]
    assert len(steps) == 1, "test.yml needs one Run tests step"
    return steps[0]["run"]


def suite_pytest_commands(name: str) -> list[str]:
    return [match.group(0) for match in SUITE_PYTEST.finditer(workflow_text(name))]


def test_the_suite_pytest_pattern_skips_the_versions_and_nt4_only_runs():
    assert SUITE_PYTEST.findall("python -m pytest -q -p no:cacheprovider -n 4") == [
        "python -m pytest -q -p no:cacheprovider -n 4"
    ]
    assert SUITE_PYTEST.findall("python -m pytest -q tests/test_versions.py") == []
    assert SUITE_PYTEST.findall("python -m pytest tests/nt4 -q -p no:cacheprovider -n 4") == []


def test_test_and_release_share_the_full_suite_pytest_flags():
    # Both workflows run the same suite flags. Cache stays off unless test.yml uses --lf, which needs it.
    for name in ("test.yml", "release.yml"):
        commands = suite_pytest_commands(name)
        assert commands, f"{name} does not run the full suite with python -m pytest"
        for command in commands:
            missing = [flag for flag in SHARED_SUITE_FLAGS if flag not in command]
            assert not missing, f"{name} suite pytest is missing {missing}: {command}"
    for name in ("release.yml", "flake-hunt.yml"):
        assert CACHE_OFF in workflow_text(name), f"{name} must keep {CACHE_OFF}"
    test_text = workflow_text("test.yml")
    for command in suite_pytest_commands("test.yml"):
        if CACHE_OFF in command:
            continue
        # --lf reads last-failed from the cache plugin; -p no:cacheprovider makes --lf an unknown option.
        assert "--lf" in test_text and "last-failed cache" in test_text, (
            f"test.yml dropped {CACHE_OFF}; restore it, or keep --lf only with a documented cache exception: {command}"
        )


def test_test_yml_reruns_pytest_only_after_the_windows_ntcore_abort():
    """A failed first run must stay red unless the log shows the Windows ntcore abort."""
    run = run_tests_script()
    # One first $PYTEST is normal. --lf or a second $PYTEST is a rerun.
    reruns = "--lf" in run or len(re.findall(r"\$PYTEST\b", run)) > 1
    assert reruns, "the Windows ntcore abort rerun was removed"
    for marker in NTCORE_ABORT_MARKERS:
        assert marker in run, f"a pytest rerun must check the abort signature ({marker})"
    assert "RUNNER_OS" in run and "Windows" in run, "the abort rerun is Windows-only"
    first_rerun = run.find("--lf") if "--lf" in run else run.find("$PYTEST", run.find("$PYTEST") + 1)
    assert first_rerun != -1
    for marker in NTCORE_ABORT_MARKERS:
        assert run.find(marker) < first_rerun, f"{marker} must be checked before the rerun"
    # The PR #26 weed: rerun --lf whenever the first pytest failed, with no log check.
    assert not re.search(r"if ! \$PYTEST; then(?:(?!Fatal Python error: Aborted).)*--lf", run, re.S), (
        "do not rerun --lf after every pytest failure"
    )
