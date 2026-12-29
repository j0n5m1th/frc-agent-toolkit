"""File tools: wpilog_list (which logs exist), wpilog_open (read one's index), wpilog_sync (several on one clock) and wpilog_close."""

import asyncio
from typing import Annotated, Literal

from fastmcp.tools import ToolResult
from pydantic import Field

from frc_mcp_core.folders import file_row
from frc_mcp_core.hooks import OUTSIDE_TAG
from frc_mcp_core.reply import reply

from .. import config, store, sync
from ..app import (
    FULL_ONLY_TAG,
    READ_ONLY_LOCAL,
    Limit,
    LogId,
    NameContains,
    mcp,
    tool_errors,
)
from ..overview import overview
from ..store import logs


@mcp.tool(annotations={**READ_ONLY_LOCAL, "title": "List logs"}, output_schema=None, tags={OUTSIDE_TAG})
@tool_errors
async def wpilog_list(
    name_contains: NameContains = None,
    limit: Limit = 20,
    folder: Annotated[str | None, Field(description="Another folder to search")] = None,
) -> ToolResult:
    """Match logs (.wpilog, .wpilogxz, Driver Station .dslog) this server may read, newest first (name, size, date). Open one with wpilog_open. `folder` lists another folder (asks you first)."""
    roots = await asyncio.to_thread(config.search_roots, folder)
    found = await asyncio.to_thread(config.find_logs, roots, name_contains)
    rows = [file_row(path, [] if folder else roots) for path in found[:limit]]  # another folder's files show their full path, which wpilog_open takes
    out: dict[str, object] = {"total": len(found), "logs": rows}
    if len(found) > limit:
        out["omitted"] = len(found) - limit
    if not found:
        out["hint"] = f"No logs under {', '.join(str(r) for r in roots)}. {config.HOW_TO_FIND}"
    elif not folder and (notice := config.default_root_notice()):
        out["hint"] = notice
    return reply(out)


@mcp.tool(annotations={**READ_ONLY_LOCAL, "title": "Open log"}, output_schema=None, tags={OUTSIDE_TAG})
@tool_errors
async def wpilog_open(path: Annotated[str, Field(description="File name or path of a .wpilog, .wpilogxz or .dslog (see wpilog_list)")]) -> ToolResult:
    """Open a log: duration, when the robot was enabled (auto/teleop/test), match info and the busiest topics. Becomes the default log. Reopening a file that changed on disk re-reads it. A path outside the project asks you first."""
    resolved = config.resolve_log(path)
    log_id, log = await asyncio.to_thread(logs.open, resolved)
    return reply(await asyncio.to_thread(overview, log, log_id, logs.take_reloaded(log_id)))


@mcp.tool(annotations={**READ_ONLY_LOCAL, "title": "Close log"}, output_schema=None, tags={FULL_ONLY_TAG})
@tool_errors
async def wpilog_close(log: LogId = None) -> ToolResult:
    """Close a log and free its memory."""
    closed = await asyncio.to_thread(logs.close, log)  # release waits for a running query: not on the event loop
    return reply({"closed": closed, "open": logs.ids})


@mcp.tool(annotations={**READ_ONLY_LOCAL, "title": "Sync logs"}, output_schema=None, tags={FULL_ONLY_TAG})
@tool_errors
async def wpilog_sync(
    logs: Annotated[list[str], Field(min_length=2, max_length=4, description="Open log ids, e.g. a robot log, its Driver Station log, a converted hoot; the first sets the clock")],
    method: Annotated[Literal["auto", "clock", "enable"], Field(description="auto | clock (wall-clock time both logs know) | enable (line up enable/disable edges)")] = "auto",
    offsets_ms: Annotated[list[Annotated[float, Field(allow_inf_nan=False)]] | None, Field(description="Skip detection: ms to add to each log after the first")] = None,
) -> ToolResult:
    """Sync open logs to the first one's clock and open them as one log (id s1, ...): every tool then works across them, including `also` conditions on topics from different files. Names in more than one log get a `<log id>:` prefix."""
    def make(view_id: str, parts: dict) -> sync.SyncedLog:
        view, placed = sync.build(view_id, parts, method, offsets_ms)
        made["placed"] = placed
        return view

    made: dict = {}
    view_id, view = await asyncio.to_thread(store.logs.add_view, logs, make)
    assert isinstance(view, sync.SyncedLog)
    out = await asyncio.to_thread(overview, view, view_id)
    out.pop("file", None)
    out["synced"] = [{"log": p.log_id, "file": view.parts[p.log_id].path.name, "method": p.method,
                      **({"offset_ms": round(p.offset_us / 1000, 1)} if p.method != "reference" else {}), **p.notes}
                     for p in made["placed"]]
    if view.renamed:
        out["renamed"] = {log_id: f"{n} topic names also in an earlier log now start with '{log_id}:'" for log_id, n in view.renamed.items()}
    return reply(out)
