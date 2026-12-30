"""File-name endings of a robot WPILOG: the plain log, AdvantageKit's compressed `.wpilogxz`, and a `.wpilog` packed with `xz`.

The log server opens these names, and the Systemcore server counts them as kind `wpilog`. Both import this list so a new
ending is added once. `tests/common/test_unique_helpers.py` fails if a second copy of the list appears.
"""

WPILOG = ".wpilog"
WPILOGXZ = ".wpilogxz"
WPILOG_XZ = ".wpilog.xz"  # what the `xz` command makes of a .wpilog
WPILOG_SUFFIXES = (".wpilog", ".wpilogxz", ".wpilog.xz")
WPILOGXZ_SUFFIXES = (".wpilogxz", ".wpilog.xz")
