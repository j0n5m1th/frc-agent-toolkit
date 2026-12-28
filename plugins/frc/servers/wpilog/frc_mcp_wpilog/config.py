"""Settings of the log server (WPILOG_*), read at call time. The list is in docs/SETTINGS.md.

WPILOG_DIR names the folders logs may be read from (`.wpilog`, `.wpilogxz`, `.dslog`, `.dsevents`); nothing outside them is ever opened. Name
one explicitly: the default is the folder the server started in, which may be a huge tree such as the home folder.
WPILOG_TOOLSET=core hides `wpilog_diff`, `wpilog_close` and `wpilog_sync`.
"""

from pathlib import Path

from frc_mcp_core.folders import (
    AllowedFolders,
    check_size,
    expanded,
    inside,
    named_path,
    newest_first,
    outside_path,
    too_broad,
    walk_folders,
)
from frc_mcp_core.settings import Capability, env_megabytes, nonblank
from frc_mcp_core.toolset import Toolset
from frc_mcp_wpilib.wpilog_writer import SUFFIX

from . import dslog, xzlog
from .errors import WPILogError

FOLDERS = AllowedFolders("WPILOG_DIR", WPILogError)  # the shared rule for which folders may be read from

DEFAULT_MAX_MB = 2048

# Logs elsewhere (a USB stick, the Driver Station's folder) are read only with this on. The plugin turns it on and Claude Code asks the person before each such call
# (`frc-mcp hook ask-outside`); the server still opens only `.wpilog`, `.wpilogxz`, `.dslog` and `.dsevents` files, read-only.
OUTSIDE = Capability("WPILOG_ALLOW_OUTSIDE", "Reading logs outside the project folder", WPILogError, why="in the plugin, turn on \"Read logs from other folders\"; it asks you before each such read", getenv=nonblank, expects="1 or 0")


TOOLSET = Toolset("WPILOG_TOOLSET", WPILogError)  # read it with TOOLSET.current(); `create_server` makes the server's apply_toolset from it


# What to do about a log the server may not read: copy it in, or (plugin) turn on reading other folders; a person running the server names more folders.
HOW_TO_ALLOW = "Copy the file into the project folder, or turn on \"Read logs from other folders\" in the plugin. (If you run the server yourself, add its folder to WPILOG_DIR or set WPILOG_ALLOW_OUTSIDE=1.)"
HOW_TO_FIND = "Put the logs in the project folder. (If you run the server yourself, set WPILOG_DIR to the folder that has them.)"


def log_roots() -> list[Path]:
    """The folders logs may be read from (WPILOG_DIR, else the working directory)."""
    return FOLDERS.roots()


def default_root_notice() -> str | None:
    """A nudge to set WPILOG_DIR when the server is searching its working directory instead, else None."""
    if FOLDERS.is_set():
        return None
    return (f"WPILOG_DIR is not set, so the server is searching the folder it was started in ({Path.cwd().resolve()}). "
            "Set WPILOG_DIR to the folder that holds your logs.")  # only when it is unset: someone running the server themselves


def max_log_bytes() -> int:
    return env_megabytes("WPILOG_MAX_MB", DEFAULT_MAX_MB, 1, 65536, WPILogError)


def _is_log(file_name: str) -> bool:
    return file_name.lower().endswith((SUFFIX, *xzlog.SUFFIXES, *dslog.SUFFIXES))


def search_roots(folder: str | None) -> list[Path]:
    """The folders `wpilog_list` searches: the allowed ones, or `folder` alone (outside them only with WPILOG_ALLOW_OUTSIDE; never a drive root or the home folder)."""
    roots = log_roots()
    if not folder:
        return roots
    chosen = named_path(folder, roots[0])  # the same resolution ask-outside uses, so a relative folder is under the project
    if not chosen.is_dir():
        raise WPILogError(f"{folder!r} is not a folder.")
    if not inside(chosen, roots):
        OUTSIDE.require()
        if too_broad(chosen):
            raise WPILogError(f"{chosen} is a drive root or your home folder, which is too broad to search. Name the folder that holds the logs.")
    return [chosen]


def find_logs(roots: list[Path] | None = None, name_contains: str | None = None) -> list[Path]:
    """Every `.wpilog`, compressed `.wpilogxz` and Driver Station session under the roots (a few folders deep), newest first.

    A Driver Station session is listed once, by its `.dslog` (or its `.dsevents` when it has no `.dslog`)."""
    found: list[Path] = []
    sessions: dict[tuple[str, str], list[Path]] = {}  # (folder, lower-case stem) -> the session's files as on disk
    needle = (name_contains or "").lower()
    for folder, files in walk_folders(roots or log_roots()):
        for f in files:
            path = folder / f
            if dslog.is_ds(path):
                sessions.setdefault((str(folder), path.stem.lower()), []).append(path)
            elif _is_log(f) and needle in f.lower():
                found.append(path)
    for session in sessions.values():  # one entry per session, by its .dslog when it has one; either file name matches
        if any(needle in f.name.lower() for f in session):
            found.append(min(session, key=lambda f: f.suffix.lower() != dslog.DSLOG))
    return newest_first(found)


def resolve_log(name: str) -> Path:
    """The file a user-given name or path refers to, checked to be a log inside an allowed folder.
    Raises WPILogError: wrong suffix, path outside the allowed folders, missing or ambiguous name, or over WPILOG_MAX_MB.
    """
    roots = log_roots()
    where = ", ".join(str(r) for r in roots)
    if not _is_log(name):
        raise WPILogError(f"Only {', '.join((SUFFIX, *xzlog.SUFFIXES, dslog.DSLOG))} and {dslog.DSEVENTS} files can be opened; {name!r} is not one.")
    given = expanded(name, WPILogError)

    def same(p: Path) -> bool:  # a session is listed by one of its two files; either name finds it
        if dslog.is_ds(given):
            return dslog.is_ds(p) and p.stem.lower() == given.stem.lower()
        return p.name == given.name

    located = FOLDERS.locate(name, lambda: (p for p in find_logs(roots) if same(p)), roots=roots)
    matches, outside = located.inside, located.outside
    named = named_path(name, roots[0])  # the path ask-outside judges for this argument, inside or not
    asked = outside_path(name, roots[0])  # that path when it leaves the folder, else None: the hook stays quiet and names nothing
    allowed = [p for p in outside if p == asked] if OUTSIDE.enabled() else []  # a log found by searching, or through another link, was never asked about
    matches, outside = matches + allowed, [p for p in outside if p not in allowed]
    if dslog.is_ds(given):  # either file of a session opens the session; its other file is judged too (it may be a link out)
        canonical = [dslog.canonical(m).resolve() for m in matches]
        # every file the session reads (the .dslog AND the .dsevents) must resolve inside the folders, or (with the setting) beside the named one:
        # a link out of the folder is never followed, so a planted .dsevents cannot lead somewhere the person was not asked about
        def together(c: Path) -> bool:
            files = [f.resolve() for f in dslog.pair(c) if f is not None]
            if all(inside(f, roots) for f in files):
                return True
            return OUTSIDE.enabled() and c.parent == named.parent and all(f.parent == c.parent for f in files)  # beside the file the person was asked about

        safe = [c for c in canonical if together(c)]
        matches, outside = safe, outside + [c for c in canonical if c not in safe]
    if outside:
        raise WPILogError(f"{name!r} is outside the folders this server may read ({where}). {HOW_TO_ALLOW}")
    unique = sorted(set(matches))
    if not unique:
        raise WPILogError(f"No log named {name!r} under {where}. Use wpilog_list to see the logs.")
    if len(unique) > 1:
        raise WPILogError(f"{name!r} matches {len(unique)} logs; give a longer path: " + ", ".join(str(p) for p in unique[:3]))
    if not _is_log(unique[0].name):  # a link named like a log may point at some other file
        raise WPILogError(f"{name!r} leads to {unique[0].name}, which is not a log file.")
    check_size(unique[0], max_log_bytes(), "WPILOG_MAX_MB", WPILogError, "open this log")
    if dslog.is_ds(unique[0]):  # a session is opened as `.dslog` + `.dsevents` together, so the limit is on both
        try:
            total = sum(p.stat().st_size for p in dslog.pair(unique[0]) if p is not None)
        except OSError as e:
            raise WPILogError(f"Cannot read {unique[0].name} and its partner file: {e}.") from e
        if total > max_log_bytes():
            raise WPILogError(f"{unique[0].name} and its partner file are {total / 2**20:.0f} MB together, over the WPILOG_MAX_MB limit; raise it to open this log.")
    return unique[0]
