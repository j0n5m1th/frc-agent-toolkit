"""The NT4 fixtures must not hide a missing pyntcore log helper on Windows CI."""

import sys
from pathlib import Path

import pytest

_NT4_CONFTEST = Path(__file__).resolve().parent / "conftest.py"


def _nt4_conftest(pytestconfig):
    """The tests/nt4/conftest.py module pytest already imported.

    pytest names every conftest.py `conftest`, so `sys.modules["conftest"]` can be a
    later folder's file, and the NT4 copy may no longer be in sys.modules. The plugin
    manager still holds it. Reuse that module so this file is not executed twice.
    """
    for plugin in pytestconfig.pluginmanager.get_plugins():
        filename = getattr(plugin, "__file__", None)
        if filename is not None and Path(filename).resolve() == _NT4_CONFTEST:
            return plugin
    raise AssertionError(f"pytest did not load {_NT4_CONFTEST}")


def test_missing_log_forwarder_fails_loudly_on_windows_ci(monkeypatch, pytestconfig):
    nt4_conftest = _nt4_conftest(pytestconfig)
    monkeypatch.setattr(nt4_conftest, "_nt_log_forwarder", lambda: None)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="log forwarder is missing"):
        nt4_conftest._disable_ntcore_log_thread(monkeypatch)
