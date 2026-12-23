"""A read that did not happen is incomplete evidence, never a finding.

A failed or timed-out ``gh`` call must not be reported as the wrong commit, as
a pull request with no runs, or as a complete review collection. Every ``gh``
call here is a fake; nothing reaches GitHub.
"""

from __future__ import annotations

import signal
import subprocess
import time
import typing as typ

import pytest
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import (
    _alive,
    _arguments,
    _bundle,
    _call_dir,
    _environment,
    _fake_gh,
    _review_threads,
    _run,
    _thread,
    _threads_page,
    _wait_for,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

#: A ``gh`` that records its process ID and then never answers.
_HANG = """\
printf '%s\\n' "$$" > "$FAKE_DIR/child.pid"
exec sleep 40
"""


def _step(
    tmp_path: Path, name: str, body: str, *extra: str
) -> subprocess.CompletedProcess[str]:
    """Run one script with its minimal options against a fake ``gh``."""
    _fake_gh(tmp_path / "bin", body)
    arguments = [*_arguments(name, _bundle(tmp_path)), *extra]
    return _run(SCRIPTS_DIR / name, arguments, _environment(tmp_path))


def _read(tmp_path: Path, name: str) -> str:
    """Return one file of the evidence bundle."""
    return (tmp_path / "bundle" / name).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ("echo 'HTTP 502' >&2\nexit 1\n", 1),
        ("echo 'not json'\n", 0),
    ],
    ids=("gh-fails", "no-head-sha"),
)
def test_an_unread_run_is_not_the_wrong_commit(
    tmp_path: Path, body: str, status: int
) -> None:
    """A run that could not be read is incomplete, not rejected."""
    completed = _step(tmp_path, "scrutineer-verify-run", body)

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "candidate_state=run-unread\n"
    assert _read(tmp_path, "verification.incomplete") == (
        f"candidate read failed: exit={status}\n"
    )


def test_a_hung_candidate_read_is_bounded(tmp_path: Path) -> None:
    """The first read of a verification ends at the reconcile timeout."""
    completed = _step(
        tmp_path, "scrutineer-verify-run", _HANG, "--reconcile-timeout", "1"
    )

    assert completed.stdout == "candidate_state=run-unread\n", completed.stderr
    assert "exit=124" in _read(tmp_path, "verification.incomplete")


@pytest.mark.parametrize(
    "body",
    [_HANG, 'case "$1 $2" in "pr view") echo "{}" ;; *) ' + _HANG + " ;; esac\n"],
    ids=("pr-view", "pr-checks"),
)
def test_a_hung_pr_resolution_is_not_an_empty_run_list(
    tmp_path: Path, body: str
) -> None:
    """Either read timing out leaves the candidates unknown."""
    (_bundle(tmp_path) / "candidate-runs.txt").write_text("1\n")
    completed = _step(
        tmp_path, "scrutineer-resolve-pr-runs", body, "--reconcile-timeout", "1"
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "resolution=incomplete\n"
    assert "exit=124" in _read(tmp_path, "resolution.failed")
    assert not (tmp_path / "bundle" / "candidate-runs.txt").exists()
    assert not (tmp_path / "bundle" / "non-actions-checks.txt").exists()


def test_a_hung_commit_resolution_is_not_an_empty_run_list(tmp_path: Path) -> None:
    """A timed-out listing neither names runs nor says there are none."""
    completed = _step(
        tmp_path,
        "scrutineer-resolve-commit-runs",
        _HANG,
        "--reconcile-timeout",
        "1",
    )

    assert completed.stdout == "resolution=incomplete\n", completed.stderr
    assert "exit=124" in _read(tmp_path, "run-list.failed")
    assert not (tmp_path / "bundle" / "candidate-runs.txt").exists()
    assert not (tmp_path / "bundle" / "candidates.missing").exists()


@pytest.mark.parametrize(
    "bound",
    [
        ("--log-timeout", "1"),
        ("--call-deadline", "1"),
    ],
    ids=("log-timeout", "call-deadline"),
)
def test_a_hung_log_download_is_bounded(
    tmp_path: Path, bound: tuple[str, str]
) -> None:
    """The download ends at its own bound or at the call deadline."""
    (_bundle(tmp_path) / "run.json").write_text(
        '{"status":"completed","conclusion":"failure"}\n'
    )
    started = time.monotonic()
    completed = _step(tmp_path, "scrutineer-failed-log", _HANG, *bound)

    assert time.monotonic() - started < 20
    assert completed.stdout == "logs_status=124\n", completed.stderr
    assert "exit=124" in _read(tmp_path, "failed-log.incomplete")


def test_a_signal_is_not_deferred_by_a_bounded_read(tmp_path: Path) -> None:
    """A script waiting on a read stops at once and takes the read with it."""
    name = "scrutineer-resolve-commit-runs"
    _fake_gh(tmp_path / "bin", _HANG)
    with subprocess.Popen(  # noqa: S603 - fixed test arguments.
        [str(SCRIPTS_DIR / name), *_arguments(name, _bundle(tmp_path))],
        env=_environment(tmp_path),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        child = int(_wait_for(tmp_path / "child.pid"))
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 143

    time.sleep(0.5)
    assert not _alive(child), "the read outlived the script"


@pytest.mark.parametrize(
    "resolved",
    ["null", '"false"', '"true"', "0"],
    ids=("null", "string-false", "string-true", "number"),
)
def test_a_thread_of_unknown_resolution_is_incomplete(
    tmp_path: Path, resolved: str
) -> None:
    """Only a boolean says whether a thread is resolved."""
    completed, bundle = _review_threads(
        tmp_path, {"first": _threads_page(_thread("T1", resolved, 1, ""), "")}
    )

    assert completed.returncode == 5, completed.stdout + completed.stderr
    assert "collection=incomplete" in completed.stdout
    assert not (_call_dir(bundle) / "unresolved-threads.json").exists()


def test_a_thread_with_no_resolution_field_is_incomplete(tmp_path: Path) -> None:
    """A missing field is not a resolved thread."""
    thread = _thread("T1", "false", 1, "").replace('"isResolved":false,', "")
    completed, _ = _review_threads(tmp_path, {"first": _threads_page(thread, "")})

    assert completed.returncode == 5, completed.stdout + completed.stderr
