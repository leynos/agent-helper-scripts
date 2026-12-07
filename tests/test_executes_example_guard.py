"""Prove the scripting-example execution contract rejects stale markers.

The module drives the real pytest hooks in nested ``pytester`` sessions. Each
probe covers one failure mode: a marker with no execution, a marked test
skipped during setup, a marker satisfied only by an unmarked or earlier test,
a lost runtime module, and a selective or partial contract run. It also checks
that the invocation helpers record only successful work.

``_preserve_log_state`` restores the injected execution log around each nested
session, so these probes cannot leak state into the outer suite.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from scripting_standards_example_support import (
    ExampleExecutionLog,
    RunSelection,
    invoked_test_modules,
    is_full_test_run,
    missing_runtime_modules,
)

CONFTEST_PATH = Path(__file__).with_name("conftest.py")
CONTRACT_PATH = Path(__file__).with_name("test_tested_example_contract.py")
SCRIPTING_EXAMPLES_PATH = Path(__file__).with_name(
    "test_scripting_standards_examples.py"
)
CYCLOPTS_EXAMPLES_PATH = Path(__file__).with_name(
    "test_scripting_standards_cyclopts_examples.py"
)


@pytest.fixture(autouse=True)
def _preserve_log_state(execution_log: ExampleExecutionLog) -> Iterator[None]:
    """Restore the injected log after a nested pytester session."""
    state = execution_log.snapshot()
    yield
    execution_log.restore(state)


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
        "pytest_configure = real.pytest_configure\n"
        "pytest_collection_finish = real.pytest_collection_finish\n"
        "pytest_sessionfinish = real.pytest_sessionfinish\n"
        "_marked_examples_must_execute = real._marked_examples_must_execute\n"
        "execution_log = real.execution_log\n"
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
            "def test_record(execution_log):\n"
            "    execution_log.invoke('guard-probe-shared', lambda: None)\n"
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


def test_a_skipped_marker_fails_the_session(
    pytester: pytest.Pytester,
) -> None:
    """A marked test skipped during setup cannot claim execution coverage."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_probe=(
            "import pytest\n\n"
            "@pytest.mark.skip(reason='probe')\n"
            "@pytest.mark.executes_example('skipped-example')\n"
            "def test_skipped():\n"
            "    pass\n"
        )
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(skipped=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stderr.fnmatch_lines(
        ["*marked tests without a completed execution*test_skipped*"]
    )


def test_the_contract_test_runs_when_selected_alone(
    pytester: pytest.Pytester,
) -> None:
    """A selective contract run skips the collection comparison."""
    result = pytester.runpytest_subprocess(str(CONTRACT_PATH))
    result.assert_outcomes(passed=6, skipped=1)


def test_a_partial_selection_from_both_runtime_modules_skips_the_comparison(
    pytester: pytest.Pytester,
) -> None:
    """Node IDs from both runtime modules still count as a selective run."""
    result = pytester.runpytest_subprocess(
        str(CONTRACT_PATH),
        f"{SCRIPTING_EXAMPLES_PATH}::"
        "test_capture_output_example_keeps_nonzero_results_explicit",
        f"{CYCLOPTS_EXAMPLES_PATH}::"
        "test_scripts_declare_their_standalone_runtime[cyclopts-cli]",
    )
    result.assert_outcomes(passed=8, skipped=1)


def test_a_skipped_marker_with_an_unmarked_execution_still_fails(
    pytester: pytest.Pytester,
) -> None:
    """An unmarked record cannot cover a skipped marked test."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_a_unmarked=(
            "def test_unmarked_execution(execution_log):\n"
            "    execution_log.invoke('skipped-shared-probe', lambda: None)\n"
        ),
        test_b_marked=(
            "import pytest\n\n"
            "@pytest.mark.skip(reason='probe')\n"
            "@pytest.mark.executes_example('skipped-shared-probe')\n"
            "def test_skipped():\n"
            "    pass\n"
        ),
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(passed=1, skipped=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stderr.fnmatch_lines(
        ["*marked tests without a completed execution*test_b_marked.py::test_skipped*"]
    )


def test_a_skipped_marked_sibling_cannot_be_covered(
    pytester: pytest.Pytester,
) -> None:
    """Completion is per item, so a sibling case cannot cover a skipped one."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_siblings=(
            "import pytest\n\n"
            "@pytest.mark.executes_example('sibling-example')\n"
            "def test_ran(execution_log):\n"
            "    execution_log.invoke('sibling-example', lambda: None)\n\n"
            "@pytest.mark.skip(reason='probe')\n"
            "@pytest.mark.executes_example('sibling-example')\n"
            "def test_skipped():\n"
            "    pass\n"
        )
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(passed=1, skipped=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stderr.fnmatch_lines(
        ["*marked tests without a completed execution*test_skipped*"]
    )


def test_full_run_detection_requires_every_on_disk_test_module(
    tmp_path: Path,
) -> None:
    """A full run names every on-disk test module and no selector."""
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    first = tests_dir / "test_first.py"
    second = tests_dir / "test_second.py"
    first.write_text("", encoding="utf-8")
    second.write_text("", encoding="utf-8")

    assert is_full_test_run(
        RunSelection(
            args=(str(first), str(second)),
            invocation_dir=tmp_path,
            tests_dir=tests_dir,
        )
    )
    assert not is_full_test_run(
        RunSelection(
            args=(str(first),),
            invocation_dir=tmp_path,
            tests_dir=tests_dir,
        )
    )
    assert not is_full_test_run(
        RunSelection(
            args=(f"{first}::test_one", f"{second}::test_two"),
            invocation_dir=tmp_path,
            tests_dir=tests_dir,
        )
    )
    assert not is_full_test_run(
        RunSelection(
            args=(str(first), str(second)),
            invocation_dir=tmp_path,
            keyword="capture",
            tests_dir=tests_dir,
        )
    )
    assert not is_full_test_run(
        RunSelection(
            args=(str(first), str(second)),
            invocation_dir=tmp_path,
            last_failed=True,
            tests_dir=tests_dir,
        )
    )


def test_a_repository_root_argument_is_a_full_run(tmp_path: Path) -> None:
    """``pytest .`` recurses into the tests directory's modules."""
    root = tmp_path / "repo"
    tests_dir = root / "tests"
    tests_dir.mkdir(parents=True)
    first = tests_dir / "test_first.py"
    second = tests_dir / "test_second.py"
    first.write_text("", encoding="utf-8")
    second.write_text("", encoding="utf-8")

    selection = RunSelection(
        args=(".",),
        invocation_dir=root,
        tests_dir=tests_dir,
    )
    assert is_full_test_run(selection)
    assert invoked_test_modules(selection) == {first.resolve(), second.resolve()}


def test_missing_runtime_modules_are_reported() -> None:
    """A full run can name the runtime module the collection lost."""
    assert missing_runtime_modules({"test_scripting_standards_examples"}) == {
        "test_scripting_standards_cyclopts_examples"
    }


def test_a_last_failed_rerun_over_a_non_runtime_module_passes(
    pytester: pytest.Pytester,
) -> None:
    """A last-failed rerun is selective and does not report missing modules."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_probe=(
            "from pathlib import Path\n"
            "import pytest\n\n"
            "def test_rerun():\n"
            "    state = Path(__file__).with_name('state')\n"
            "    if not state.exists():\n"
            "        state.write_text('x', encoding='utf-8')\n"
            "        pytest.fail('first run')\n"
        )
    )
    first = pytester.runpytest_inprocess()
    first.assert_outcomes(failed=1)

    second = pytester.runpytest_inprocess("--lf")
    second.assert_outcomes(passed=1)
    assert second.ret == pytest.ExitCode.OK


def test_a_marked_constant_that_no_test_uses_declares_nothing(
    pytester: pytest.Pytester,
) -> None:
    """Declarations come from collected tests, not from module constants."""
    _prepare_session(pytester)
    pytester.makepyfile(
        test_probe=(
            "import pytest\n\n"
            "UNUSED_CASES = (\n"
            "    pytest.param(\n"
            "        'value', marks=pytest.mark.executes_example('orphan'),\n"
            "    ),\n"
            ")\n\n"
            "def test_a_constant_alone_declares_nothing(execution_log):\n"
            "    assert 'orphan' not in execution_log.collected_markers\n"
        )
    )
    result = pytester.runpytest_inprocess()
    result.assert_outcomes(passed=1)


def _raise_runtime_error() -> None:
    """Raise for the failed-invocation probe."""
    raise RuntimeError("boom")


def test_invoke_example_records_only_after_a_successful_call(
    execution_log: ExampleExecutionLog,
) -> None:
    """A failing invocation must not leave an execution record."""
    mark = execution_log.mark()

    with pytest.raises(RuntimeError, match="boom"):
        execution_log.invoke("guard-probe-failure", _raise_runtime_error)
    assert execution_log.executed_since(mark) == set()

    execution_log.invoke("guard-probe-success", lambda: None)
    assert execution_log.executed_since(mark) == {"guard-probe-success"}