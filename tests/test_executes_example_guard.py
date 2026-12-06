"""Prove the executes_example guard rejects unexecuted or stale markers."""

from __future__ import annotations

from pathlib import Path

import pytest

CONFTEST_PATH = Path(__file__).with_name("conftest.py")


def _prepare_session(pytester: pytest.Pytester) -> None:
    """Register the marker and load the repository's real guard fixture."""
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
            "from scripting_standards_example_support import (\n"
            "    record_executed_example,\n"
            ")\n\n"
            "def test_record():\n"
            "    record_executed_example('guard-probe-shared')\n"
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