"""nt4_get_widgets reads its bases at the same time: a call with many bases waits once, not once per base."""

import time

from frc_mcp_nt4.tools import read_tools


async def test_the_bases_are_read_together_and_keep_their_order(monkeypatch):
    async def slow_group(base, wait_s, fields, include_age):
        import asyncio

        await asyncio.sleep(0.3)
        return {"base": base}

    monkeypatch.setattr(read_tools, "_read_group", slow_group)
    start = time.monotonic()
    out = await read_tools._read_groups(["/a", "/b", "/c", "/d"], 1.0, None, False)
    assert time.monotonic() - start < 0.9  # four sequential reads would take 1.2 s
    assert list(out) == ["/a", "/b", "/c", "/d"] and out["/c"] == {"base": "/c"}
