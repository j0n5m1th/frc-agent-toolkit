"""The functional tests (`functional_tests/`) name the tools each server must offer. Those lists must match the real servers.

The functional tests need real subprocesses and take a minute, so they are not part of this run, and a list that has gone stale only
shows up when someone runs them by hand. This test reads the same lists and compares them with the servers started in-process, so a new
or renamed tool fails here, in the normal run and in CI, with the name of the file to edit.
"""

import asyncio
import importlib
import sys
from pathlib import Path

import pytest
from fastmcp import Client

from frc_mcp_core import command
from frc_mcp_core.toolset import set_gate_visibility

FUNCTIONAL = Path(__file__).resolve().parents[2] / "functional_tests"

# server key -> (functional test module, expression for the tools it expects with every switch on and the full toolset)
EXPECTED = {
    "wpilog": ("wpilog_server", "TOOLS"),
    "nt4": ("nt4_server", "TOOLS"),
    "sim": ("sim_server", "TOOLS"),
    "jfr": ("jfr_server", "FULL_TOOLS | GATED_TOOLS"),
    "vscode": ("vscode_server", "FULL_TOOLS | GATED_TOOLS"),
    "systemcore": ("systemcore_server", "FULL_TOOLS"),
    "ctre-tools": ("ctre_tools_server", 'TOOLS | {"ctre_install"}'),  # ctre_install is behind CTRE_ALLOW_INSTALL
    "ctre-owlet": ("ctre_owlet_server", "OWLET"),
    "ctre-passerine": ("ctre_passerine_server", "TOOLS"),
    "ctre-caniv": ("ctre_caniv_server", "ALL"),
    "ctre-diag": ("ctre_diag_server", "TOOLS"),
}


def real_tools(key: str) -> set[str]:
    async def load() -> set[str]:
        spec = command.load_spec(key)
        mcp, _ = spec.load()
        set_gate_visibility(mcp, dict.fromkeys(spec.gates, True), core=False)
        async with Client(mcp) as client:
            return {tool.name for tool in await client.list_tools()}

    return asyncio.run(load())


def test_every_server_has_a_functional_tool_list():
    assert set(EXPECTED) == set(command.server_keys()), "a server was added or removed: add or drop its row in EXPECTED (and its functional test)"


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_the_functional_test_lists_every_tool_the_server_offers(key, monkeypatch):
    module_name, expression = EXPECTED[key]
    monkeypatch.syspath_prepend(str(FUNCTIONAL))
    monkeypatch.syspath_prepend(str(FUNCTIONAL.parent / "tests" / "systemcore"))  # the Systemcore fake imports its device helpers from here
    try:
        module = importlib.import_module(module_name)
        expected = set(eval(expression, vars(module)))  # noqa: S307  (a fixed expression from the table above)
    finally:
        sys.modules.pop(module_name, None)  # the functional modules are scripts: keep them out of the other tests' imports
    real = real_tools(key)
    assert expected == real, (
        f"functional_tests/{module_name}.py is out of date. Tools the server offers that the test does not list: {sorted(real - expected)}. "
        f"Tools the test lists that the server does not offer: {sorted(expected - real)}."
    )
