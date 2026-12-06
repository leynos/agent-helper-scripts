"""Prove the executes_example guard rejects unexecuted or stale markers."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from scripting_standards_example_support import (
    COLLECTED_EXAMPLE_MARKERS,
    EXECUTED_EXAMPLES,
    invoke_example,
)

CONFTEST_PATH = Path(__file__).with_name("conftest.py")


@pytest.fixture(autouse=True)
def _preserve_collected_markers() -> Iterator[None]:
    """Restore the outer collection registry after in-process pytester runs."""
    saved = set(COLLECTED_EXAMPLE_MARKERS)
    yield
    COLLECTED_EXAMPLE_MARKERS.clear()
    COLLECTED_EXAMPLE_MARKERS.update(saved)


def _prepare_session(pytester: pytest.Pytester) -> None:
    """Register the marker and load the repository's real hooks and fixture."""
    pytester.makeini(
        "[pytest]\n"
        "markers =\n"
        "  executes_example(*identifiers): exercises the named examples\n"
    )
    pytester.makeconftest(
        "import importlib.util\n"
        "spec = importlib.util.spec_from_file_location(\n"
        f"    'agent_helper_conftest', {str(CONFTEST_PATH)!r}\n"
        ")\n"
        "real = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(real)\n"
        "pytest_collection_finish = real.pytest_collection_finish\n"
        "_marked_examples_must_execute = real._marked_examples_must_execute\n"
    )


def test_a_marker_without_an_execution_errors_the_run(
    pytester: pytest.Pytester,
) -> None:
    """A marked test that records nothing fails the run."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_probe=(
            "import pytest\n\n"
            "@pytest.mark.executes_example('never-executed')\n"
            "def test_marker_without_execution():\n"
            "    pass\n"
        )
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(
        ["*executes_example markers without a matching execution*never-executed*"]
    )


def test_another_tests_execution_does_not_satisfy_a_marker(
    pytester: pytest.Pytester,
) -> None:
    """A marker must be satisfied during its own test, not by an earlier one."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_a_first=(
            "from scripting_standards_example_support import invoke_example\n\n"
            "def test_record():\n"
            "    invoke_example('guard-probe-shared', lambda: None)\n"
        ),
        test_b_second=(
            "import pytest\n\n"
            "@pytest.mark.executes_example('guard-probe-shared')\n"
            "def test_stale_marker():\n"
            "    pass\n"
        ),
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(
        ["*executes_example markers without a matching execution*guard-probe-shared*"]
    )


def test_collection_only_does_not_run_the_guard(
    pytester: pytest.Pytester,
) -> None:
    """Collecting a marked test without running it is not an execution failure."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_probe=(
            "import pytest\n\n"
            "@pytest.mark.executes_example('never-executed')\n"
            "def test_marker_without_execution():\n"
            "    pass\n"
        )
    )
    result = pytester.runpytest_inprocess("--collect-only", "-q")
    assert result.ret == pytest.ExitCode.OK
    result.assert_outcomes()


def test_a_marked_constant_that_no_test_uses_declares_nothing(
    pytester: pytest.Pytester,
) -> None:
    """Declarations come from collected tests, not from module constants."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_probe=(
            "import pytest\n"
            "from scripting_standards_example_support import (\n"
            "    COLLECTED_EXAMPLE_MARKERS,\n"
            ")\n\n"
            "UNUSED_CASES = (\n"
            "    pytest.param(\n"
            "        'value', marks=pytest.mark.executes_example('orphan'),\n"
            "    ),\n"
            ")\n\n"
            "def test_a_constant_alone_declares_nothing():\n"
            "    assert 'orphan' not in COLLECTED_EXAMPLE_MARKERS\n"
        )
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(passed=1)


def _raise_runtime_error() -> None:
    """Raise for the failed-invocation probe."""
    raise RuntimeError("boom")


def test_invoke_example_records_only_after_a_successful_call() -> None:
    """A failing invocation must not leave an execution record."""
    before = len(EXECUTED_EXAMPLES)

    with pytest.raises(RuntimeError, match="boom"):
        invoke_example("guard-probe-failure", _raise_runtime_error)
    assert len(EXECUTED_EXAMPLES) == before

    invoke_example("guard-probe-success", lambda: None)
    assert EXECUTED_EXAMPLES[before:] == ["guard-probe-success"]