"""The NT4 fixtures must not hide a missing pyntcore log helper on Windows CI."""

import sys

import conftest as nt4_conftest
import pytest


def test_missing_log_forwarder_fails_loudly_on_windows_ci(monkeypatch):
    monkeypatch.setattr(nt4_conftest, "_nt_log_forwarder", lambda: None)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="log forwarder is missing"):
        nt4_conftest._disable_ntcore_log_thread(monkeypatch)
