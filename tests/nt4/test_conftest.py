"""The NT4 fixtures must not hide a missing pyntcore log helper on Windows CI."""

import importlib.util
import sys
from pathlib import Path

import pytest

# pytest imports every conftest.py as the module name `conftest`, so `import conftest`
# can bind a later folder's file. Load this folder's file by path.
_spec = importlib.util.spec_from_file_location(
    "nt4_conftest", Path(__file__).resolve().parent / "conftest.py"
)
assert _spec is not None and _spec.loader is not None
nt4_conftest = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nt4_conftest)


def test_missing_log_forwarder_fails_loudly_on_windows_ci(monkeypatch):
    monkeypatch.setattr(nt4_conftest, "_nt_log_forwarder", lambda: None)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="log forwarder is missing"):
        nt4_conftest._disable_ntcore_log_thread(monkeypatch)
