"""Shared pytest configuration for command-mocking and example-contract tests.

The module registers the cmd-mox pytest plugin so tests can request the
``cmd_mox`` fixture directly. Test modules should use that fixture when command
expectations can follow the plugin's automatic record, replay and verify
lifecycle.

It also enforces the scripting standards' ``executes_example`` contract for the
session. ``pytest_configure`` creates the execution log.
``pytest_collection_finish`` records the markers and module names of the tests
pytest collected. ``pytest_sessionfinish`` checks that a full run collected the
scripting runtime modules and that no collected marked item lacks a completion
record, so a skipped marked test fails the run; collection-only runs are
exempt. The autouse ``_marked_examples_must_execute`` fixture checks, per test,
that each marked item executed the examples it declares.

The log state lives in ``ExampleExecutionLog`` in
``tests/scripting_standards_example_support.py`` and is exposed through the
``execution_log`` fixture. The identifier-level comparison with the guide lives
in ``tests/test_tested_example_contract.py``.

It loads the suite's Hypothesis profile, which sets no per-example deadline, so
no property test fails because one example took too long. The ``too_slow`` health
check stays on. The module also re-exports the fixtures that more than one test
module requests from a sibling ``*_test_support`` module.
"""

from collections.abc import Iterator
import sys

from hypothesis import settings
import pytest

from gate_runner_test_support import gate_fixture
from scripting_standards_example_support import (
    ExampleExecutionLog,
    RunSelection,
    is_full_test_run,
    missing_runtime_modules,
)
from vendor_tagged_guides_test_support import vendor_fixture

pytest_plugins = ("cmd_mox.pytest_plugin", "pytester")
__all__ = ("gate_fixture", "vendor_fixture")

EXECUTION_LOG_KEY = pytest.StashKey[ExampleExecutionLog]()

# Loaded at import, before any test module reads the default settings. It
# inherits the profile already active, so example counts stay as they were.
settings.register_profile("repository", deadline=None)
settings.load_profile("repository")


def pytest_configure(config: pytest.Config) -> None:
    """Create the execution log for this pytest session."""
    config.stash[EXECUTION_LOG_KEY] = ExampleExecutionLog()


def _execution_log(config: pytest.Config) -> ExampleExecutionLog:
    """Return the session's execution log."""
    return config.stash[EXECUTION_LOG_KEY]


@pytest.fixture
def execution_log(request: pytest.FixtureRequest) -> ExampleExecutionLog:
    """Return the session's example execution log."""
    return _execution_log(request.config)


def pytest_collection_finish(session: pytest.Session) -> None:
    """Record the example declarations of the tests actually collected.

    The contract test compares this set with the guide, so a marker on a
    constant that no collected test uses cannot claim coverage. Completion is
    tracked per item node ID, so a skipped parameter remains visible.
    """
    marked_items: dict[str, list[str]] = {}
    for item in session.items:
        identifiers = [
            identifier
            for mark in item.iter_markers("executes_example")
            for identifier in mark.args
        ]
        if identifiers:
            marked_items[item.nodeid] = identifiers
    _execution_log(session.config).replace_collection(
        (
            identifier
            for identifiers in marked_items.values()
            for identifier in identifiers
        ),
        (item.module.__name__ for item in session.items),
        marked_items,
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the run when a full run is incomplete or a marked item did not run.

    The per-test fixture cannot see a marked test that pytest skips during
    setup, so the session check compares every collected marked item with the
    items that completed. A full run must also have collected the scripting
    runtime modules. Collection-only runs are exempt.
    """
    if session.config.getoption("collectonly"):
        return
    log = _execution_log(session.config)
    if is_full_test_run(RunSelection.from_config(session.config)):
        missing_modules = missing_runtime_modules(log.collected_modules)
        if missing_modules:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            print(
                "scripting runtime test modules were not collected in a full "
                f"run: {sorted(missing_modules)}",
                file=sys.stderr,
            )
            return
    missing = log.missing_marked_items()
    if not missing:
        return
    session.exitstatus = pytest.ExitCode.TESTS_FAILED
    print(
        "marked tests without a completed execution: "
        f"{sorted(missing)}",
        file=sys.stderr,
    )


@pytest.fixture(autouse=True)
def _marked_examples_must_execute(
    request: pytest.FixtureRequest,
    execution_log: ExampleExecutionLog,
) -> Iterator[None]:
    """Fail a marked test when its example did not run during that test.

    ``test_tested_example_contract.py`` proves that the document's tested
    identifiers and the collected ``executes_example`` markers agree. This
    fixture proves the other half: each marked test must record the example it
    claims, while that test runs, so an import or another test's execution
    cannot satisfy a stale marker. Collection-only runs never reach fixture
    teardown, so they are excluded naturally.
    """
    mark = execution_log.mark()
    yield
    declared = {
        identifier
        for mark in request.node.iter_markers("executes_example")
        for identifier in mark.args
    }
    missing = declared - execution_log.executed_since(mark)
    if missing:
        raise AssertionError(
            "executes_example markers without a matching execution: "
            f"{sorted(missing)}"
        )
    if declared:
        execution_log.complete_item(request.node.nodeid)
