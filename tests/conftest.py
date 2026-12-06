"""Shared pytest configuration for command-mocking tests.

The module registers the cmd-mox pytest plugin so tests can request the
``cmd_mox`` fixture directly. Test modules should use that fixture when command
expectations can follow the plugin's automatic record, replay and verify
lifecycle.

It also re-exports the fixtures that more than one test module requests from a
sibling ``*_test_support`` module, so a test module names the fixture without
importing the support module's other contents.
"""

from collections.abc import Iterator
import sys

import pytest

from gate_runner_test_support import gate_fixture
from scripting_standards_example_support import (
    COLLECTED_EXAMPLE_MARKERS,
    COLLECTED_TEST_MODULES,
    COMPLETED_MARKED_EXAMPLES,
    EXECUTED_EXAMPLES,
    RunSelection,
    is_full_test_run,
    missing_runtime_modules,
)
from vendor_tagged_guides_test_support import vendor_fixture

pytest_plugins = ("cmd_mox.pytest_plugin", "pytester")
__all__ = ("gate_fixture", "vendor_fixture")


def pytest_collection_finish(session: pytest.Session) -> None:
    """Record the example declarations of the tests actually collected.

    The contract test compares this set with the guide, so a marker on a
    constant that no collected test uses cannot claim coverage.
    """
    COLLECTED_EXAMPLE_MARKERS.clear()
    COLLECTED_EXAMPLE_MARKERS.update(
        identifier
        for item in session.items
        for mark in item.iter_markers("executes_example")
        for identifier in mark.args
    )
    COLLECTED_TEST_MODULES.clear()
    COLLECTED_TEST_MODULES.update(item.module.__name__ for item in session.items)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the run when a collected marker never completed an execution.

    The per-test fixture cannot see a marked test that pytest skips during
    setup, so this session check compares every collected marker with the
    session's completed executions. Collection-only runs are exempt.
    """
    if session.config.getoption("collectonly"):
        return
    if is_full_test_run(RunSelection.from_config(session.config)):
        missing_modules = missing_runtime_modules(COLLECTED_TEST_MODULES)
        if missing_modules:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            print(
                "scripting runtime test modules were not collected in a full "
                f"run: {sorted(missing_modules)}",
                file=sys.stderr,
            )
            return
    missing = COLLECTED_EXAMPLE_MARKERS - COMPLETED_MARKED_EXAMPLES
    if not missing:
        return
    session.exitstatus = pytest.ExitCode.TESTS_FAILED
    print(
        "executes_example markers without a completed marked execution: "
        f"{sorted(missing)}",
        file=sys.stderr,
    )


@pytest.fixture(autouse=True)
def _marked_examples_must_execute(
    request: pytest.FixtureRequest,
) -> Iterator[None]:
    """Fail a marked test when its example did not run during that test.

    ``test_tested_example_contract.py`` proves that the document's tested
    identifiers and the collected ``executes_example`` markers agree. This
    fixture proves the other half: each marked test must record the example it
    claims, while that test runs, so an import or another test's execution
    cannot satisfy a stale marker. Collection-only runs never reach fixture
    teardown, so they are excluded naturally.
    """
    before = len(EXECUTED_EXAMPLES)
    yield
    declared = {
        identifier
        for mark in request.node.iter_markers("executes_example")
        for identifier in mark.args
    }
    missing = declared - set(EXECUTED_EXAMPLES[before:])
    if missing:
        raise AssertionError(
            "executes_example markers without a matching execution: "
            f"{sorted(missing)}"
        )
    COMPLETED_MARKED_EXAMPLES.update(declared)
