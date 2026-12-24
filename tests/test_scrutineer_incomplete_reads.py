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
from scrutineer_diagnostics import outcome
from scrutineer_harness import MISSING_PREREQUISITES
from scrutineer_script_steps import SCRIPTS_DIR
from test_scrutineer_scripts import (
    _alive,
    _arguments,
    _bundle,
    _call_dir,
    _calls,
    _comments_page,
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

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert completed.stdout == "candidate_state=run-unread\n", outcome(
        tmp_path,
        completed,
        "an unread run must be reported as candidate_state=run-unread: "
        f"{completed.stdout}",
    )
    assert _read(tmp_path, "verification.incomplete") == (
        f"candidate read failed: exit={status}\n"
    ), outcome(
        tmp_path,
        completed,
        "the incomplete marker must name the failed candidate read and its exit status",
    )


def test_a_hung_candidate_read_is_bounded(tmp_path: Path) -> None:
    """The first read of a verification ends at the reconcile timeout."""
    completed = _step(
        tmp_path, "scrutineer-verify-run", _HANG, "--reconcile-timeout", "1"
    )

    assert completed.stdout == "candidate_state=run-unread\n", outcome(
        tmp_path, completed
    )
    assert "exit=124" in _read(tmp_path, "verification.incomplete"), outcome(
        tmp_path,
        completed,
        "a hung candidate read must be bounded and recorded with exit=124",
    )


def _assert_runs_unknown(
    tmp_path: Path, completed: subprocess.CompletedProcess[str], recorded: str
) -> None:
    """Require an incomplete resolution that leaves no answer behind."""
    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert completed.stdout == "resolution=incomplete\n", outcome(
        tmp_path,
        completed,
        f"unknown runs must report resolution=incomplete: {completed.stdout}",
    )
    assert recorded in _read(tmp_path, "resolution.failed"), outcome(
        tmp_path,
        completed,
        f"the unknown-run failure {recorded!r} must be recorded in resolution.failed",
    )
    bundle = tmp_path / "bundle"
    for answer in (
        "candidate-runs.txt",
        "non-actions-checks.txt",
        "candidates.missing",
    ):
        assert not (bundle / answer).exists(), outcome(
            tmp_path,
            completed,
            answer,
        )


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

    _assert_runs_unknown(tmp_path, completed, "exit=124")


def test_a_hung_commit_resolution_is_not_an_empty_run_list(tmp_path: Path) -> None:
    """A timed-out listing neither names runs nor says there are none."""
    completed = _step(
        tmp_path,
        "scrutineer-resolve-commit-runs",
        _HANG,
        "--reconcile-timeout",
        "1",
    )

    _assert_runs_unknown(tmp_path, completed, "exit=124")
    assert "exit=124" in _read(tmp_path, "run-list.failed"), outcome(
        tmp_path,
        completed,
        "a hung commit resolution must be recorded with exit=124, not as an empty run "
        "list",
    )


def _failed_run(tmp_path: Path) -> None:
    """Snapshot a completed, failed run into the bundle."""
    (_bundle(tmp_path) / "run.json").write_text(
        '{"status":"completed","conclusion":"failure"}\n'
    )
    (tmp_path / "bundle" / "snapshot.state").write_text("current\n")


@pytest.mark.parametrize(
    "bound",
    [
        lambda: ("--log-timeout", "1"),
        lambda: ("--call-deadline", str(int(time.time()) + 3)),
    ],
    ids=("log-timeout", "call-deadline"),
)
def test_a_hung_log_download_is_bounded(
    tmp_path: Path, bound: typ.Callable[[], tuple[str, str]]
) -> None:
    """The download ends at its own bound or at the call deadline."""
    _failed_run(tmp_path)
    started = time.monotonic()
    completed = _step(tmp_path, "scrutineer-failed-log", _HANG, *bound())

    assert time.monotonic() - started < 20, outcome(
        tmp_path,
        completed,
        "a hung log download must be bounded to under 20 seconds",
    )
    assert completed.stdout == "logs_status=124\n", outcome(tmp_path, completed)
    assert "exit=124" in _read(tmp_path, "failed-log.incomplete"), outcome(
        tmp_path,
        completed,
        "a hung log download must be recorded with exit=124",
    )


def test_a_passed_call_deadline_starts_no_log_download(tmp_path: Path) -> None:
    """With no time left the gap is recorded and ``gh`` is not started."""
    _failed_run(tmp_path)
    completed = _step(tmp_path, "scrutineer-failed-log", _HANG, "--call-deadline", "1")

    assert completed.stdout == "logs_status=124\n", outcome(tmp_path, completed)
    assert "call deadline" in _read(tmp_path, "failed-log.incomplete"), outcome(
        tmp_path,
        completed,
        "a passed call deadline must be recorded in failed-log.incomplete",
    )
    assert _calls(tmp_path) == [], outcome(
        tmp_path,
        completed,
        "a passed call deadline must start no log download",
    )
    assert not (tmp_path / "bundle" / "failed.log").exists(), outcome(
        tmp_path,
        completed,
        "a passed call deadline must leave no failed.log behind",
    )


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
        assert process.wait(timeout=10) == 143, outcome(
            tmp_path,
            None,
            "a SIGTERM must end the script with status 143 and not be deferred by a "
            "bounded read",
        )

    time.sleep(0.5)
    assert not _alive(child), outcome(
        tmp_path,
        None,
        "the read outlived the script",
    )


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

    assert completed.returncode == 5, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    assert "collection=incomplete" in completed.stdout, outcome(
        tmp_path,
        completed,
        "a thread of unknown resolution must make the collection incomplete: "
        f"{completed.stdout}",
    )
    assert not (_call_dir(bundle) / "unresolved-threads.json").exists(), outcome(
        tmp_path,
        completed,
        "an incomplete collection must write no unresolved-threads.json",
    )


def test_a_thread_with_no_resolution_field_is_incomplete(tmp_path: Path) -> None:
    """A missing field is not a resolved thread."""
    thread = _thread("T1", "false", 1, "").replace('"isResolved":false,', "")
    completed, _ = _review_threads(tmp_path, {"first": _threads_page(thread, "")})

    assert completed.returncode == 5, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )


def _pr_reads(view: str, checks: str) -> str:
    """Return a fake ``gh`` answering ``pr view`` and ``pr checks``."""
    return f'case "$1 $2" in\n"pr view") {view} ;;\n"pr checks") {checks} ;;\nesac\n'


_ROW = "printf 'ci\\tfail\\t1m\\thttps://github.com/o/r/actions/runs/7/job/1\\t\\n'"


@pytest.mark.parametrize(
    "body",
    [
        _pr_reads("echo 'HTTP 502' >&2; exit 1", _ROW),
        _pr_reads("echo 'HTTP 429: rate limit' >&2; exit 1", _ROW),
        _pr_reads("echo '{}'", "echo 'HTTP 401' >&2; exit 1"),
        _pr_reads("echo '{}'", "echo 'connection reset' >&2; exit 8"),
        _pr_reads("echo '{}'", "echo 'run gh auth login' >&2; exit 4"),
        _pr_reads("echo '{}'", "echo 'HTTP 429: rate limit' >&2; exit 1"),
        _pr_reads("echo '{}'", "exit 0"),
    ],
    ids=(
        "view-5xx",
        "view-rate-limit",
        "checks-auth",
        "checks-network",
        "checks-status-4",
        "checks-rate-limit",
        "checks-silent",
    ),
)
def test_a_failed_pr_resolution_is_not_an_empty_run_list(
    tmp_path: Path, body: str
) -> None:
    """A read that failed leaves the candidates unknown."""
    (_bundle(tmp_path) / "candidate-runs.txt").write_text("1\n")
    completed = _step(tmp_path, "scrutineer-resolve-pr-runs", body)

    _assert_runs_unknown(tmp_path, completed, "exit=")


@pytest.mark.parametrize(
    ("checks", "runs"),
    [
        (f"{_ROW}; exit 1", "7\n"),
        (f"{_ROW}; exit 8", "7\n"),
        ("echo \"no checks reported on the 'x' branch\" >&2; exit 1", ""),
    ],
    ids=("failing", "pending", "none-reported"),
)
def test_a_nonzero_check_listing_that_answers_is_resolved(
    tmp_path: Path, checks: str, runs: str
) -> None:
    """Failing, pending and absent checks are answers, not failed reads."""
    completed = _step(
        tmp_path,
        "scrutineer-resolve-pr-runs",
        _pr_reads("echo '{}'", checks),
    )

    assert completed.stdout == "resolution=done\n", outcome(tmp_path, completed)
    assert _read(tmp_path, "candidate-runs.txt") == runs, outcome(
        tmp_path,
        completed,
        "a check listing that answers must resolve its runs, even with a nonzero exit",
    )
    assert not (tmp_path / "bundle" / "resolution.failed").exists(), outcome(
        tmp_path,
        completed,
        "a check listing that answers must not be recorded as a failed resolution",
    )


@pytest.mark.parametrize(
    "body",
    [
        "echo 'HTTP 502' >&2; exit 1\n",
        "echo 'HTTP 429: rate limit' >&2; exit 1\n",
        "exit 0\n",
        "echo 'not json'\n",
    ],
    ids=("5xx", "rate-limit", "silent", "not-json"),
)
def test_a_failed_commit_resolution_is_not_an_empty_run_list(
    tmp_path: Path, body: str
) -> None:
    """A listing that was not read neither names runs nor says there are none."""
    (_bundle(tmp_path) / "candidate-runs.txt").write_text("1\n")
    completed = _step(tmp_path, "scrutineer-resolve-commit-runs", body)

    _assert_runs_unknown(tmp_path, completed, "exit=")
    assert "exit=" in _read(tmp_path, "run-list.failed"), outcome(
        tmp_path,
        completed,
        "a failed commit resolution must record its exit status, not an empty run list",
    )


def test_an_empty_listing_that_was_read_is_an_answer(tmp_path: Path) -> None:
    """An empty array says the commit has no runs."""
    completed = _step(tmp_path, "scrutineer-resolve-commit-runs", "echo '[]'\n")

    assert completed.stdout == "resolution=done\n", outcome(tmp_path, completed)
    assert (tmp_path / "bundle" / "candidates.missing").exists(), outcome(
        tmp_path,
        completed,
        "an empty run listing that was read must write candidates.missing",
    )


def test_a_recheck_without_an_attempt_is_incomplete(tmp_path: Path) -> None:
    """A reply that names no attempt cannot say the evidence is current."""
    completed = _step(tmp_path, "scrutineer-recheck-attempt", "echo '{}'\n")

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert "exit=0" in _read(tmp_path, "verification.incomplete"), outcome(
        tmp_path,
        completed,
        "a recheck without an attempt must be recorded as incomplete with exit=0",
    )


def test_a_failed_log_download_is_marked_incomplete(tmp_path: Path) -> None:
    """An empty log from a failed download is not a log without failures."""
    _failed_run(tmp_path)
    completed = _step(
        tmp_path, "scrutineer-failed-log", "echo 'HTTP 502' >&2; exit 1\n"
    )

    assert completed.stdout == "logs_status=1\n", outcome(tmp_path, completed)
    assert "exit=1" in _read(tmp_path, "failed-log.incomplete"), outcome(
        tmp_path,
        completed,
        "a failed log download must be recorded with its exit status, exit=1",
    )


def _reply(**changes: str | None) -> str:
    """Return a ``run view`` reply; ``None`` leaves a field out."""
    fields = {
        "headSha": '"head1"',
        "event": '"push"',
        "status": '"completed"',
        "conclusion": '"success"',
        "attempt": "1",
    } | changes
    body = ",".join(f'"{key}":{value}' for key, value in fields.items() if value)
    return f"echo '{{{body}}}'\n"


#: Attempt numbers that name no attempt.
_UNUSABLE = pytest.mark.parametrize(
    "attempt",
    [None, "null", '""', "0", '"abc"', "1.5"],
    ids=("missing", "null", "empty", "zero", "text", "fraction"),
)


@_UNUSABLE
def test_a_run_with_no_usable_attempt_is_not_verified(
    tmp_path: Path, attempt: str | None
) -> None:
    """The right commit is not enough to file evidence under an attempt."""
    completed = _step(tmp_path, "scrutineer-verify-run", _reply(attempt=attempt))

    assert completed.stdout == "candidate_state=run-unread\n", outcome(
        tmp_path, completed
    )
    assert "exit=0" in _read(tmp_path, "verification.incomplete"), outcome(
        tmp_path,
        completed,
        "a run with no usable attempt must be recorded as incomplete with exit=0",
    )


def test_a_run_with_no_event_is_not_verified(tmp_path: Path) -> None:
    """Without the event a synthetic merge cannot be told from the commit."""
    completed = _step(tmp_path, "scrutineer-verify-run", _reply(event=None))

    assert completed.stdout == "candidate_state=run-unread\n", outcome(
        tmp_path, completed
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"attempt": None},
        {"attempt": '"1"'},
        {"attempt": "2"},
        {"status": None},
        {"status": '""'},
    ],
    ids=("no-attempt", "text-attempt", "other-attempt", "no-status", "empty-status"),
)
def test_a_snapshot_reply_that_cannot_be_used_is_a_failed_snapshot(
    tmp_path: Path, changes: dict[str, str | None]
) -> None:
    """It must not replace the evidence or let a log be chosen from it."""
    completed = _step(tmp_path, "scrutineer-snapshot-attempt", _reply(**changes))

    assert completed.returncode == 0, outcome(tmp_path, completed)
    bundle = tmp_path / "bundle"
    assert (bundle / "run.snapshot.failed").exists(), outcome(
        tmp_path,
        completed,
        "an unusable snapshot reply must be marked run.snapshot.failed",
    )
    assert not (bundle / "run.json").exists(), outcome(
        tmp_path,
        completed,
        "an unusable snapshot reply must not leave a run.json behind",
    )
    assert "snapshot reply" in _read(tmp_path, "verification.incomplete"), outcome(
        tmp_path,
        completed,
        "an unusable snapshot reply must be named in verification.incomplete",
    )


@_UNUSABLE
def test_a_recheck_with_no_usable_attempt_is_incomplete(
    tmp_path: Path, attempt: str | None
) -> None:
    """An unusable number is neither the same attempt nor a newer one."""
    completed = _step(tmp_path, "scrutineer-recheck-attempt", _reply(attempt=attempt))

    assert completed.returncode == 0, outcome(tmp_path, completed)
    assert "exit=0" in _read(tmp_path, "verification.incomplete"), outcome(
        tmp_path,
        completed,
        "a recheck with no usable attempt must be recorded as incomplete with exit=0",
    )
    assert not (tmp_path / "bundle" / "attempt.superseded").exists(), outcome(
        tmp_path,
        completed,
        "a recheck with no usable attempt must not mark the evidence superseded",
    )


#: ``pageInfo`` objects that do not say whether another page follows.
_SILENT_PAGES = {
    "missing": "",
    "null": ',"pageInfo":{"hasNextPage":null,"endCursor":"c9"}',
    "text-true": ',"pageInfo":{"hasNextPage":"true","endCursor":"c9"}',
    "text-false": ',"pageInfo":{"hasNextPage":"false","endCursor":"c9"}',
    "zero": ',"pageInfo":{"hasNextPage":0,"endCursor":"c9"}',
}


def _without_page_info(page: str, replacement: str) -> str:
    """Replace the last ``pageInfo`` of a canned reply."""
    start = page.rindex(',"pageInfo":')
    end = page.index("}", start) + 1
    return page[:start] + replacement + page[end:]


@pytest.mark.parametrize("info", _SILENT_PAGES.values(), ids=_SILENT_PAGES)
@pytest.mark.parametrize("level", ["outer", "thread", "comment-page"])
def test_a_page_must_say_whether_another_follows(
    tmp_path: Path, level: str, info: str
) -> None:
    """Only a boolean ``hasNextPage`` can end a connection."""
    pages = {"first": _threads_page(_thread("T1", "false", 1, ""), "")}
    if level == "outer":
        pages["first"] = _without_page_info(pages["first"], info)
    elif level == "thread":
        thread = _without_page_info(_thread("T1", "false", 1, ""), info)
        pages["first"] = _threads_page(thread, "")
    else:
        pages["first"] = _threads_page(_thread("T1", "false", 1, "C1"), "")
        pages["C1"] = _without_page_info(_comments_page(2, ""), info)
    pages["c9"] = _comments_page(9, "")

    completed, bundle = _review_threads(tmp_path, pages)

    assert completed.returncode == 5, outcome(
        tmp_path,
        completed,
        completed.stdout + completed.stderr,
    )
    assert "collection=incomplete" in completed.stdout, outcome(
        tmp_path,
        completed,
        "a page that does not say whether another follows must make the collection "
        f"incomplete: {completed.stdout}",
    )
    assert not (_call_dir(bundle) / "unresolved-threads.json").exists(), outcome(
        tmp_path,
        completed,
        "an incomplete collection must write no unresolved-threads.json",
    )
