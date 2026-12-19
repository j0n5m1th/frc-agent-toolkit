"""Which JDK a robot project is built and run with: the same Java for every WPILib server that launches Gradle."""

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frc_mcp_core.settings import env_str

from ..errors import WPILibMCPError

JAVA_HOME_ENV = "WPILIB_JAVA_HOME"  # an explicit choice: wins over everything below
WPILIB_HOME_ENV = "WPILIB_HOME"
PREFS_PATH = Path(".wpilib") / "wpilib_preferences.json"  # the one name of the project's preferences file
_JAVA = "java.exe" if os.name == "nt" else "java"
FALLBACK = "JAVA_HOME or PATH"


@dataclass(frozen=True)
class Jdk:
    """The JDK chosen for a project: where it is and why (`source` is an environment variable or 'WPILib install')."""

    home: Path
    source: str

    def __str__(self) -> str:
        return f"{self.home} (from {self.source})"


def describe(jdk: Jdk | None) -> str:
    """The choice in words, for a status line: the JDK and its source, or where Java comes from when none was chosen."""
    return str(jdk) if jdk else FALLBACK


_YEAR = re.compile(r"\d{4}(?:_[A-Za-z0-9]+)?")  # "2026", or a pre-release's "2027_alpha7" (the folder name the installer makes)


def safe_year(value: Any) -> str | None:
    """`projectYear` from the preferences as a folder name, or None when it is missing or not shaped like one (it goes into a path, so `..` or `/` must never pass)."""
    text = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    return text if _YEAR.fullmatch(text) else None


def wpilib_home(year: str | None = None) -> Path:
    """The WPILib install folder: WPILIB_HOME, else the installer's default for this system.

    On Linux the 2027 installer uses `$XDG_DATA_HOME/wpilib` (`~/.local/share/wpilib` when unset) and 2026 and earlier use `~/wpilib`, and both can exist.
    With `year`, the first default folder that has that year's install is chosen (an explicit WPILIB_HOME always wins); with no year, or when none has it, the first default.
    """
    if configured := env_str(WPILIB_HOME_ENV):
        return Path(configured).expanduser()
    if sys.platform == "win32":
        roots = [Path("C:/Users/Public/wpilib")]
    else:
        roots = [Path.home() / "wpilib"]
        if sys.platform.startswith("linux"):
            xdg = Path(env_str("XDG_DATA_HOME") or Path.home() / ".local" / "share").expanduser() / "wpilib"
            roots = [xdg, *roots] if xdg.is_dir() else roots
    return next((root for root in roots if year and (root / year).is_dir()), roots[0])


def read_preferences(project: Path) -> dict[str, Any]:
    """The project's `.wpilib/wpilib_preferences.json` as a dict, or {} when it is missing or not a JSON object."""
    try:
        data = json.loads((project / PREFS_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _has_java(home: Path) -> bool:
    return (home / "bin" / _JAVA).is_file()


def select(project: Path, error: type[WPILibMCPError], prefs: dict[str, Any] | None = None) -> Jdk | None:
    """The JDK to run this project's Gradle with; None means "use the environment as it is". Order:
    1. WPILIB_JAVA_HOME if set (always wins; a folder without bin/java is an error).
    2. The JDK the WPILib installer put next to the project's year (`<WPILIB_HOME>/<projectYear>/jdk`), which is what the VS Code
       extension uses, so every server sees the same Java.
    3. Nothing: JAVA_HOME and PATH as started.
    `prefs` is the project's preferences if already read. `error` is required: the calling server's own error class.
    """
    if configured := env_str(JAVA_HOME_ENV):
        home = Path(configured).expanduser()
        if not _has_java(home):
            raise error(f"{JAVA_HOME_ENV} is {configured!r}, which has no bin/{_JAVA}. Point it at a JDK folder, or unset it.")
        return Jdk(home, JAVA_HOME_ENV)
    year = safe_year((prefs if prefs is not None else read_preferences(project)).get("projectYear"))
    if year and _has_java(home := wpilib_home(str(year)) / str(year) / "jdk"):
        return Jdk(home, "WPILib install")
    return None
