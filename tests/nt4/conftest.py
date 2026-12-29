"""Fixtures for the server tests: a real ntcore server on PORT and a FastMCP client connected to it.

The two isolation fixtures are opt-in (see `pytestmark` in the test_server_*.py files) so other test files keep a clean env.

Layout rule for this folder: the root holds `conftest.py`, the helper modules every cluster shares
(`nt_helpers.py`, `capture_helpers.py`) and the one-to-one tests of `frc_mcp_nt4`'s own root modules; each
source subpackage has a folder of the same name (`access/`, `capture/`, `tools/`, `session/`, `integration/`,
`evaluations/`).
"""

import gc
import logging
import os
import sys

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


def _windows_ci():
    """The native ntcore abort has only been seen on Windows CI, where GitHub Actions sets CI."""
    return sys.platform == "win32" and bool(os.environ.get("CI"))


def _disable_ntcore_log_thread(monkeypatch):
    """Skip starting pyntcore's per-instance log thread. Windows CI fails if the helper is gone."""
    forwarder = _nt_log_forwarder()
    if forwarder is None or not hasattr(forwarder, "onInstanceStart"):
        message = "pyntcore log forwarder is missing; NT4 tests may hit the Windows abort"
        if _windows_ci():
            pytest.fail(message)
        _log.warning(message)
        return
    monkeypatch.setattr(forwarder, "onInstanceStart", classmethod(lambda cls, instance: None))


@pytest.fixture(autouse=True)
def no_ntcore_log_thread(monkeypatch):
    """pyntcore starts a Python thread per instance that forwards ntcore's log, and destroying the instance closes its
    poller under that thread. CI on Windows aborted natively there (`Fatal Python error: Aborted` in `_logging_thread`,
    in nt_server teardown) on master and on this branch, about once in three runs. The tests read no ntcore log, so no
    instance starts the thread. If pyntcore moves the helper, Windows CI fails instead of skipping the patch; elsewhere
    the skip still warns so collection can run. onInstanceDestroy is safe when start never ran: it pops a missing
    forwarder and returns."""
    _disable_ntcore_log_thread(monkeypatch)


@pytest.fixture
def isolate_capture_logs(tmp_path, monkeypatch):
    """Tests must never create or rotate a user's actual capture logs."""
    monkeypatch.setenv("NT4_LOG_DIR", str(tmp_path / "capture-logs"))


@pytest.fixture
def allow_test_writes(monkeypatch):
    monkeypatch.setenv("NT4_ALLOW_WRITES", "1")
    monkeypatch.setenv("NT4_WRITE_PREFIXES", "/t,/ro,/Test,/idle,/i,/pp,/pq,/d,/ro2,/im,/gh,/ec,/rb,/bad,/ok")
    monkeypatch.delenv("NT4_READ_ONLY", raising=False)


@pytest.fixture
def nt_server(tmp_path):
    srv = ntcore.NetworkTableInstance.create()
    # persistent topics make ntcore save a file; an empty name would write ./.tmp into the repo
    srv.startServer(persist_filename=str(tmp_path / "nt.json"), listen_address="127.0.0.1", port3=0, port4=PORT)  # NT4 only
    yield srv
    session.disconnect()
    # A publisher a test left in a reference cycle must go while its instance still exists, and the listener stops
    # before the instance does. CI on Windows once aborted natively inside destroy() (once in about 3,100 tests; 300
    # create/destroy rounds did not repeat it locally), so teardown is as gentle as ntcore allows. A Python error here
    # is unexpected: destroy still runs, then the test fails instead of hiding the error.
    try:
        gc.collect()
        srv.stopServer()
    finally:
        ntcore.NetworkTableInstance.destroy(srv)


@pytest.fixture
async def client(nt_server):
    async with Client(mcp) as c:
        # startServer returns before the listener is necessarily accepting, and a full run under load has missed the
        # default 5 s; a server that never comes up still fails, just after this longer wait
        await c.call_tool("nt4_connection", {"host": "127.0.0.1", "port": PORT, "wait_s": 15})
        yield c
