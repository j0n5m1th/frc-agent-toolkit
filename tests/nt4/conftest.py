"""Fixtures for the server tests: a real ntcore server on PORT and a FastMCP client connected to it.

The two isolation fixtures are opt-in (see `pytestmark` in the test_server_*.py files) so other test files keep a clean env.

Layout rule for this folder: the root holds `conftest.py`, the helper modules every cluster shares
(`nt_helpers.py`, `capture_helpers.py`) and the one-to-one tests of `frc_mcp_nt4`'s own root modules; each
source subpackage has a folder of the same name (`access/`, `capture/`, `tools/`, `session/`, `integration/`,
`evaluations/`).
"""

import gc
import logging
import time

import ntcore
import pytest
from fastmcp import Client
from nt_helpers import PORT

from frc_mcp_nt4.session import session
from frc_mcp_nt4.spec import SPEC

mcp, _ = SPEC.load()
_log = logging.getLogger(__name__)


def _nt_log_forwarder():
    """The pyntcore class that starts the log thread, or None if this release moved or renamed it."""
    try:
        from ntcore import _logutil
    except ImportError:
        return None
    return getattr(_logutil, "NtLogForwarder", None)


@pytest.fixture(autouse=True)
def no_ntcore_log_thread(monkeypatch):
    """pyntcore starts a Python thread per instance that forwards ntcore's log, and destroying the instance closes its
    poller under that thread. CI on Windows aborted natively there (`Fatal Python error: Aborted` in `_logging_thread`,
    in nt_server teardown) on master and on this branch, about once in three runs. The tests read no ntcore log, so no
    instance starts the thread. If pyntcore moves the helper, skip the patch so collection still runs.
    onInstanceDestroy is safe when start never ran: it pops a missing forwarder and returns."""
    forwarder = _nt_log_forwarder()
    if forwarder is None or not hasattr(forwarder, "onInstanceStart"):
        _log.warning("pyntcore log forwarder is missing; NT4 tests may hit the Windows abort")
        return
    monkeypatch.setattr(forwarder, "onInstanceStart", classmethod(lambda cls, instance: None))


@pytest.fixture
def isolate_capture_logs(tmp_path, monkeypatch):
    """Tests must never create or rotate a user's actual capture logs."""
    monkeypatch.setenv("NT4_LOG_DIR", str(tmp_path / "capture-logs"))


@pytest.fixture
def allow_test_writes(monkeypatch):
    monkeypatch.setenv("NT4_ALLOW_WRITES", "1")
    monkeypatch.setenv("NT4_WRITE_PREFIXES", "/t,/ro,/Test,/idle,/i,/pp,/pq,/d,/ro2,/im,/gh,/ec,/rb,/bad,/ok")
    monkeypatch.delenv("NT4_READ_ONLY", raising=False)


def _wait_for_no_clients(srv, timeout=5.0):
    deadline = time.monotonic() + timeout
    while srv.getConnections():
        if time.monotonic() > deadline:
            _log.warning("nt_server teardown: a client was still connected after %.0f s", timeout)
            return
        time.sleep(0.01)


@pytest.fixture
def nt_server(tmp_path):
    srv = ntcore.NetworkTableInstance.create()
    # persistent topics make ntcore save a file; an empty name would write ./.tmp into the repo
    srv.startServer(persist_filename=str(tmp_path / "nt.json"), listen_address="127.0.0.1", port3=0, port4=PORT)  # NT4 only
    yield srv
    session.disconnect()
    # Destroying the client returns before the server's own threads have handled the drop. Stopping the server in the
    # middle of that is the likeliest cause of the native abort seen in stopServer on Windows CI (master, 2026-12-21),
    # so wait for the server to see no clients first. A wait that runs out is logged, not fatal.
    _wait_for_no_clients(srv)
    # A publisher a test left in a reference cycle must go while its instance still exists, and the listener stops
    # before the instance does. CI on Windows once aborted natively inside destroy() (once in about 3,100 tests; 300
    # create/destroy rounds did not repeat it locally), so teardown is as gentle as ntcore allows.
    try:
        gc.collect()
        srv.stopServer()
    except Exception:
        _log.exception("nt_server teardown mitigation failed")
    ntcore.NetworkTableInstance.destroy(srv)


@pytest.fixture
async def client(nt_server):
    async with Client(mcp) as c:
        # startServer returns before the listener is necessarily accepting, and a full run under load has missed the
        # default 5 s; a server that never comes up still fails, just after this longer wait
        await c.call_tool("nt4_connection", {"host": "127.0.0.1", "port": PORT, "wait_s": 15})
        yield c
