"""Shared pytest configuration for command-mocking tests.

The module registers the cmd-mox pytest plugin so tests can request the
``cmd_mox`` fixture directly. Test modules should use that fixture when command
expectations can follow the plugin's automatic record, replay and verify
lifecycle.

It also re-exports the fixtures that more than one test module requests from a
sibling ``*_test_support`` module, so a test module names the fixture without
importing the support module's other contents.
"""

import sys

import pytest

from gate_runner_test_support import gate_fixture
from scripting_standards_example_support import EXECUTED_EXAMPLES
from vendor_tagged_guides_test_support import vendor_fixture

pytest_plugins = ("cmd_mox.pytest_plugin",)
__all__ = ("gate_fixture", "vendor_fixture")


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the run when a collected example marker never executed.

    ``test_tested_example_contract.py`` proves that the document's tested
    identifiers and the collected ``executes_example`` markers agree. This hook
    adds the other half: every collected marker must name an example that
    actually ran, so deleting the execution while keeping the marker fails.
    """
    declared = {
        identifier
        for item in session.items
        for mark in item.iter_markers("executes_example")
        for identifier in mark.args
    }
    missing = declared - EXECUTED_EXAMPLES
    if not missing:
        return
    session.exitstatus = pytest.ExitCode.TESTS_FAILED
    print(
        "executes_example markers without a matching execution: "
        f"{sorted(missing)}",
        file=sys.stderr,
    )
