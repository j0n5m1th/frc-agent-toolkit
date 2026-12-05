"""One polling wait, shared by the test folders (importable as `wait_helpers`)."""

import asyncio


async def wait_until(predicate, timeout=8.0, step=0.1):
    """Poll `predicate` until it is true; return False if `timeout` seconds pass first."""
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        if predicate():
            return True
        await asyncio.sleep(step)
    return False
