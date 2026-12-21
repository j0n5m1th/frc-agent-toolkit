"""nt4_get_widgets reads its bases at the same time: a call with many bases waits once, not once per base."""

import asyncio

import pytest

from frc_mcp_nt4.tools import read_tools


async def test_the_bases_are_read_together_and_keep_their_order(monkeypatch):
    entered = 0
    all_started = asyncio.Event()
    release = asyncio.Event()

    async def slow_group(base, wait_s, fields, include_age):
        nonlocal entered
        entered += 1
        if entered == 4:
            all_started.set()
        await asyncio.wait_for(release.wait(), timeout=2)
        return {"base": base}

    monkeypatch.setattr(read_tools, "_read_group", slow_group)
    task = asyncio.create_task(read_tools._read_groups(["/a", "/b", "/c", "/d"], 1.0, None, False))
    await asyncio.wait_for(all_started.wait(), timeout=2)  # sequential reads would stall on the first base
    release.set()
    out = await task
    assert list(out) == ["/a", "/b", "/c", "/d"] and out["/c"] == {"base": "/c"}


async def test_a_failed_base_cancels_the_other_reads(monkeypatch):
    cancelled = asyncio.Event()

    async def maybe_fail(base, wait_s, fields, include_age):
        if base == "/bad":
            raise RuntimeError("bad base")
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return {"base": base}

    monkeypatch.setattr(read_tools, "_read_group", maybe_fail)
    with pytest.raises(RuntimeError, match="bad base"):
        await read_tools._read_groups(["/good", "/bad"], 1.0, None, False)
    assert cancelled.is_set()
