"""Error handling for the fallback commit-status checkpoint.

The fallback ships `scrutineer-watch-run`, which refreshes commit statuses
around each bounded watcher call. These tests execute it against the
argument-validating `gh` double with failed reads, failing checks, and
rate-limit responses, so a missing status result cannot be recorded as a
completed checkpoint and a complete failed-check table is not mistaken for one.
"""

from __future__ import annotations

import dataclasses as dc
import json
import shlex
import time
import typing as typ
from pathlib import Path

import pytest
from cmd_mox import CmdMox, EnvironmentManager, skip_if_unsupported
from scrutineer_gh_double import GhDouble
from scrutineer_gh_fixtures import (
    PENDING_ROLLUP,
    PR_CHECKS_TSV,
    TERMINAL_ROLLUP,
    Assignment,
    GhDoubleOptions,
)
from scrutineer_harness import (
    MISSING_PREREQUISITES,
    assert_gh_is_doubled,
    child_environment,
    preamble,
    run_script,
)
from scrutineer_script_steps import (
    shared_libraries,
    script_step,
)

skip_if_unsupported()

if MISSING_PREREQUISITES:  # pragma: no cover - environment guard.
    pytest.skip(
        f"{', '.join(MISSING_PREREQUISITES)} are required to run the fallback "
        "status tests",
        allow_module_level=True,
    )


def _api_host(call: list[str]) -> str | None:
    """Return the --hostname value carried by a doubled call."""
    if "--hostname" not in call:
        return None
    return call[call.index("--hostname") + 1]


def _run_fallback(
    tmp_path: Path,
    options: dict[str, typ.Any],
    *,
    bundle: Path | None = None,
    budget: int = 300,
    steps: typ.Sequence[str] = ("scrutineer-watch-run",),
    bindings: str = "",
    assignment: Assignment | None = None,
    expected_exit: int = 0,
    environment_extra: dict[str, str] | None = None,
) -> tuple[GhDouble, Path]:
    """Run the selected fallback scripts once, in order."""
    assignment = assignment or Assignment()
    bundle = bundle or (tmp_path / "bundle")
    bundle.mkdir(parents=True, exist_ok=True)
    double = GhDouble(
        assignment,
        GhDoubleOptions(**options),
        bundle_dir=bundle,
    )
    manager = EnvironmentManager()
    with CmdMox(environment=manager) as mox:
        mox.stub("gh").runs(double.handler())
        mox.replay()
        environment = child_environment(bundle, **(environment_extra or {}))
        shim_dir = manager.shim_dir
        assert shim_dir is not None, "cmd-mox must expose its shim directory"
        assert_gh_is_doubled(environment, shim_dir)
        completed = run_script(
            bindings
            + preamble(assignment, deadline_offset=budget)
            + shared_libraries()
            + "\n"
            + "\n".join(script_step(name) for name in steps),
            bundle_dir=bundle,
            environment=environment,
        )
    assert completed.returncode == expected_exit, completed.stderr
    assert double.violations == [], double.violations
    return double, bundle


def test_failed_status_read_keeps_the_checkpoint_due(tmp_path: Path) -> None:
    """A failed read preserves an error and does not advance the checkpoint."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 1,
            "pr_checks_stderr": "HTTP 500: server error\n",
        },
    )

    assert double.calls("run", "watch"), "the watcher still runs after a 500"
    assert (bundle / "status-check.due").is_file()
    assert not (bundle / "status-check.last").exists()
    errors = list(bundle.glob("status-check-*.error"))
    assert errors, "the failed read must be preserved"
    assert "HTTP 500" in errors[0].read_text()


def test_failed_check_table_is_a_valid_read(tmp_path: Path) -> None:
    """Exit 1 with a complete table is a failed check, not a read error."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "Makefile gates\tfail\t1m11s\t\t\n",
            "pr_checks_exit": 1,
        },
    )

    assert (bundle / "status-check.last").is_file()
    assert not (bundle / "status-check.due").exists()
    assert not list(bundle.glob("status-check-*.error")), (
        "a complete table with a failing check is a successful read"
    )


def test_rate_limit_backs_off_before_the_watcher(tmp_path: Path) -> None:
    """A rate-limited refresh defers the watcher and retries after backoff."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 1,
            "pr_checks_stderr": (
                "HTTP 403: API rate limit exceeded. Retry-After: 60\n"
            ),
        },
    )

    assert double.calls("run", "watch") == [], (
        "an active backoff must defer the next API call"
    )
    assert (bundle / "status-check.backoff").is_file()
    watch_dir = Path(
        (bundle / "watch-latest").read_text(encoding="utf-8").strip()
    )
    assert (watch_dir / "backoff").is_file()
    assert (watch_dir / "watch.bound").read_text().split()[0] == "124"

    (bundle / "status-check.backoff").write_text(
        str(int(time.time()) - 1), encoding="utf-8"
    )
    retry, _ = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "Makefile gates\tpass\t1s\t\t\n",
            "pr_checks_exit": 8,
        },
        bundle=bundle,
    )

    assert retry.calls("run", "watch"), "the watcher resumes after backoff"
    assert (bundle / "status-check.last").is_file()
    assert not (bundle / "status-check.due").exists()


def test_primary_rate_limit_uses_the_reset(tmp_path: Path) -> None:
    """A primary rate limit backs off until `x-ratelimit-reset`."""
    reset_at = int(time.time()) + 120
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 8,
            "pr_checks_stderr": (
                "HTTP 403: API rate limit exceeded. x-ratelimit-remaining: 0\n"
                f"x-ratelimit-reset: {reset_at}\n"
            ),
        },
        steps=(
            "scrutineer-watch-run",
            "scrutineer-snapshot-attempt",
            "scrutineer-recheck-attempt",
            "scrutineer-failed-log",
        ),
    )

    assert double.calls("run", "watch") == [], (
        "a primary rate limit must defer the next API call"
    )
    assert int((bundle / "status-check.backoff").read_text()) == reset_at
    watch_dir = Path(
        (bundle / "watch-latest").read_text(encoding="utf-8").strip()
    )
    assert (watch_dir / "backoff").is_file()
    assert (watch_dir / "watch.bound").read_text().split()[0] == "124"
    assert double.calls("run", "view") == [], (
        "an active backoff must defer every later API read"
    )
    assert "backoff" in (bundle / "view.deferred").read_text()
    assert (bundle / "recheck.deferred").is_file()
    assert (bundle / "failed-log.deferred").is_file()

    before_reset, _ = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "Makefile gates\tpass\t1s\t\t\n",
            "pr_checks_exit": 8,
        },
        bundle=bundle,
    )

    assert before_reset.calls("pr", "checks") == [], (
        "the reset must suppress API reads, not only the watcher"
    )
    assert before_reset.calls("run", "watch") == []
    assert not (bundle / "status-check.last").exists()


def test_backoff_uses_the_later_limit(tmp_path: Path) -> None:
    """A Retry-After later than the primary reset sets the backoff."""
    started = int(time.time())
    reset_at = started + 60
    _, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 8,
            "pr_checks_stderr": (
                "HTTP 403: API rate limit exceeded.\n"
                f"x-ratelimit-reset: {reset_at}\n"
                "Retry-After: 600\n"
            ),
        },
    )

    backoff = int((bundle / "status-check.backoff").read_text())
    assert backoff >= started + 600
    assert backoff <= started + 630


def test_rate_limit_without_reset_blocks_retries(tmp_path: Path) -> None:
    """A rate limit with no reset or Retry-After stops further API calls."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 8,
            "pr_checks_stderr": "HTTP 403: API rate limit exceeded.\n",
        },
        steps=(
            "scrutineer-watch-run",
            "scrutineer-snapshot-attempt",
            "scrutineer-recheck-attempt",
            "scrutineer-failed-log",
        ),
    )

    assert double.calls("run", "view") == [], (
        "an unresolved block must defer every later API read"
    )
    assert "blocked" in (bundle / "view.deferred").read_text()
    assert (bundle / "recheck.deferred").is_file()
    assert (bundle / "failed-log.deferred").is_file()
    assert (bundle / "status-check.blocked").is_file()
    assert not (bundle / "status-check.backoff").exists()
    errors = list(bundle.glob("status-check-*.error"))
    assert errors, "the unusable rate-limit response must be preserved"
    assert "without a usable reset" in errors[0].read_text()
    watch_dir = Path(
        (bundle / "watch-latest").read_text(encoding="utf-8").strip()
    )
    assert (watch_dir / "blocked").is_file()
    assert (watch_dir / "watch.bound").read_text().split()[0] == "124"

    blocked, _ = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "Makefile gates\tpass\t1s\t\t\n",
            "pr_checks_exit": 8,
        },
        bundle=bundle,
    )

    assert blocked.calls("pr", "checks") == [], (
        "a blocked status read must not spend further API calls"
    )
    assert blocked.calls("run", "watch") == []
    assert (bundle / "status-check.due").is_file()

_PENDING_DUPLICATE_ROLLUP = [
    {
        "__typename": "CheckRun",
        "name": "Makefile gates",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "workflowName": "CI",
    },
    {
        "__typename": "CheckRun",
        "name": "Makefile gates",
        "status": "IN_PROGRESS",
        "conclusion": "",
        "workflowName": "Other",
    },
]
_TERMINAL_OTHER_ROLLUP = [
    {
        "__typename": "CheckRun",
        "name": "Other",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "workflowName": "Other CI",
    },
]
_STATUS_ONLY_CHECKS = "legacy-status\tpass\t1s\t\t\n"


def test_status_only_refresh_reconciles_the_complete_rollup(
    tmp_path: Path,
) -> None:
    """A pending duplicate provider keeps the status-only wait open."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup_sequence": [
                list(_PENDING_DUPLICATE_ROLLUP),
                list(TERMINAL_ROLLUP),
            ],
            "pr_checks": _STATUS_ONLY_CHECKS,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert len(double.calls("pr", "view")) == 4
    assert (bundle / "status-check.last").is_file()
    assert (bundle / "status-only.stop").read_text().strip() == "terminal"
    assert "reads=2" in (bundle / "status-only.bound").read_text()


def test_status_only_refresh_requires_the_expected_check(
    tmp_path: Path,
) -> None:
    """A terminal table without the expected check does not stop the wait."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    expected = bundle / "expected-checks.txt"
    expected.write_text("Makefile gates\n", encoding="utf-8")
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(_TERMINAL_OTHER_ROLLUP),
            "pr_checks": _STATUS_ONLY_CHECKS,
        },
        bundle=bundle,
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings=(
            "status_checkpoint_seconds=1\n"
            f"expected_checks_file={shlex.quote(str(expected))}\n"
        ),
    )

    assert (bundle / "status-only.stop").read_text().strip() == "deadline"
    assert "reads=" in (bundle / "status-only.bound").read_text()


def test_status_only_refresh_records_supersession(tmp_path: Path) -> None:
    """A changed head during the wait is recorded before any terminal stop."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_view_head_sequence": [Assignment().expected_sha, "head2"],
            "status_check_rollup_sequence": [
                list(PENDING_ROLLUP),
                list(TERMINAL_ROLLUP),
            ],
            "pr_checks": _STATUS_ONLY_CHECKS,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert len(double.calls("pr", "view")) == 2
    assert (bundle / "attempt.superseded").is_file()
    assert (bundle / "status-only.stop").read_text().strip() == "superseded"


def test_status_only_refresh_stops_on_a_block(tmp_path: Path) -> None:
    """An unresolved block ends a status-only refresh without another read."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_view_exit": 1,
            "pr_view_stderr": "HTTP 403: API rate limit exceeded.\n",
            "pr_checks": _STATUS_ONLY_CHECKS,
        },
        budget=30,
        steps=("scrutineer-status-wait",),
    )

    assert len(double.calls("pr", "view")) == 1
    assert (bundle / "status-check.blocked").is_file()
    assert (bundle / "status-check.deferred").is_file()
    assert (bundle / "status-only.stop").read_text().strip() == "blocked"
    assert (bundle / "status-only.bound").read_text().startswith("reads=1")


def test_status_only_refresh_preserves_the_interval_across_calls(
    tmp_path: Path,
) -> None:
    """A second call waits for the checkpoint interval before reading again."""
    options: dict[str, typ.Any] = {
        "status_check_rollup_sequence": [
            list(PENDING_ROLLUP),
            list(TERMINAL_ROLLUP),
        ],
        "pr_checks": _STATUS_ONLY_CHECKS,
    }
    first, bundle = _run_fallback(
        tmp_path,
        options,
        budget=300,
        steps=("scrutineer-status-wait",),
        bindings="execution_allowance_seconds=2\nstatus_checkpoint_seconds=5\n",
    )

    assert len(first.calls("pr", "view")) == 1
    assert (bundle / "status-only.stop").read_text().strip() == "bounded-call"

    sequence = options.get("status_check_rollup_sequence")
    if sequence and len(sequence) > 1:
        options["status_check_rollup_sequence"] = sequence[1:]
    last_refresh = int((bundle / "status-check.last").read_text())
    started = time.monotonic()
    started_wall = time.time()
    second, _ = _run_fallback(
        tmp_path,
        options,
        bundle=bundle,
        budget=300,
        steps=("scrutineer-status-wait",),
        bindings="execution_allowance_seconds=10\nstatus_checkpoint_seconds=5\n",
    )
    elapsed = time.monotonic() - started
    remaining = max(0.0, last_refresh + 5 - started_wall)

    assert len(second.calls("pr", "view")) == 3
    first_resumed_read = min(second.call_times("pr", "view"))
    assert first_resumed_read >= last_refresh + 5 - 1.0, (
        "the first resumed read must wait out the checkpoint interval"
    )
    if remaining > 1.0:
        assert elapsed >= remaining - 1.0, (
            "the second call must wait out the remaining checkpoint interval"
        )
    assert (bundle / "status-only.stop").read_text().strip() == "terminal"


def test_status_only_refresh_discovers_new_actions_runs(tmp_path: Path) -> None:
    """A run that appears before the terminal stop is not lost."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(TERMINAL_ROLLUP),
            "pr_checks": PR_CHECKS_TSV,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
    )

    assert len(double.calls("pr", "checks")) == 1
    assert (bundle / "status-only.stop").read_text().strip() == "new-runs"
    runs = (bundle / "candidate-runs.txt").read_text().split()
    assert "34537499940" in runs


def test_status_only_refresh_records_a_bounded_call(tmp_path: Path) -> None:
    """A short foreground allowance is a bounded call, not the deadline."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(PENDING_ROLLUP),
            "pr_checks": _STATUS_ONLY_CHECKS,
        },
        budget=300,
        steps=("scrutineer-status-wait",),
        bindings="execution_allowance_seconds=2\n",
    )

    assert (bundle / "status-only.stop").read_text().strip() == "bounded-call"


def test_status_only_link_refresh_failure_is_incomplete(tmp_path: Path) -> None:
    """A failed run-link refresh does not become a terminal observation."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(TERMINAL_ROLLUP),
            "pr_checks_output": "",
            "pr_checks_exit": 2,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
    )

    assert (bundle / "status-only.stop").read_text().strip() == "observation-error"


def test_status_only_pending_row_keeps_the_wait_open(tmp_path: Path) -> None:
    """A pending row in the later table continues the status-only wait."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(TERMINAL_ROLLUP),
            "pr_checks_sequence": [
                "legacy-status\tpending\t0\t\t\n",
                "legacy-status\tpass\t1s\t\t\n",
            ],
        },
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert len(double.calls("pr", "checks")) == 2
    assert (bundle / "status-only.stop").read_text().strip() == "terminal"


def test_watcher_rate_limit_defers_the_snapshot(tmp_path: Path) -> None:
    """A rate-limited watcher records shared state before the snapshot."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "watch_exit": 1,
            "watch_stderr": "HTTP 403: API rate limit exceeded. Retry-After: 600\n",
            "pr_checks_output": "Makefile gates\tpass\t1s\t\t\n",
            "pr_checks_exit": 8,
        },
        steps=("scrutineer-watch-run", "scrutineer-snapshot-attempt"),
    )

    assert (bundle / "status-check.backoff").is_file()
    assert double.calls("run", "view") == []
    assert (bundle / "view.deferred").is_file()


def test_status_only_revalidates_the_candidate_before_stopping(
    tmp_path: Path,
) -> None:
    """A head change during the link refresh stops as superseded."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(TERMINAL_ROLLUP),
            "pr_checks": _STATUS_ONLY_CHECKS,
            "pr_view_head_sequence": [Assignment().expected_sha, "head2"],
        },
        budget=10,
        steps=("scrutineer-status-wait",),
    )

    assert (bundle / "status-only.stop").read_text().strip() == "superseded"
    assert (bundle / "attempt.superseded").is_file()


def test_status_only_confirmation_rate_limit_is_recorded(
    tmp_path: Path,
) -> None:
    """A rate-limited status-only confirmation records shared state."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(TERMINAL_ROLLUP),
            "pr_checks": _STATUS_ONLY_CHECKS,
            "pr_view_rate_limit_after": 1,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert (bundle / "status-check.backoff").is_file()
    assert (bundle / "status-only.stop").read_text().strip() != "terminal"


def test_status_only_confirmation_requires_both_ids(tmp_path: Path) -> None:
    """A confirmation without a base ID is incomplete, not terminal."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": list(TERMINAL_ROLLUP),
            "pr_checks": _STATUS_ONLY_CHECKS,
            "pr_view_omit_base_after": 1,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert (bundle / "status-only.stop").read_text().strip() == "observation-error"


def test_status_only_discovers_a_pending_new_run(tmp_path: Path) -> None:
    """A newly appeared pending run is handed off before it is terminal."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": [
                {
                    "__typename": "CheckRun",
                    "name": "Makefile gates",
                    "status": "IN_PROGRESS",
                    "conclusion": "",
                    "workflowName": "CI",
                }
            ],
            "pr_checks": PR_CHECKS_TSV,
            "pr_checks_exit": 8,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert (bundle / "status-only.stop").read_text().strip() == "new-runs"
    runs = (bundle / "candidate-runs.txt").read_text().split()
    assert "34537499940" in runs


def test_status_only_confirmation_discovers_a_new_run(tmp_path: Path) -> None:
    """A run first visible in the confirmation rollup is handed off."""
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup_sequence": [
                [
                    {
                        "__typename": "CheckRun",
                        "name": "Makefile gates",
                        "status": "COMPLETED",
                        "conclusion": "SUCCESS",
                        "workflowName": "CI",
                    }
                ],
                [
                    {
                        "__typename": "CheckRun",
                        "name": "Makefile gates",
                        "status": "COMPLETED",
                        "conclusion": "SUCCESS",
                        "workflowName": "CI",
                        "detailsUrl": (
                            "https://github.com/octo/example/actions/runs/"
                            "34537499940/job/1"
                        ),
                    }
                ],
            ],
            "pr_checks": "legacy-status\tpass\t1s\t\t\n",
            "pr_checks_exit": 8,
        },
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert (bundle / "status-only.stop").read_text().strip() == "new-runs"
    runs = (bundle / "candidate-runs.txt").read_text().split()
    assert "34537499940" in runs


@pytest.mark.parametrize(
    "confirmation_exits",
    [None, [0, 1, 0, 0]],
    ids=("immediate-confirmation", "failed-confirmation"),
)
def test_status_only_discovered_run_is_verified(
    tmp_path: Path,
    confirmation_exits: list[int] | None,
) -> None:
    """A discovered run survives confirmation and is verified next."""
    terminal = {
        "__typename": "CheckRun",
        "name": "Makefile gates",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "workflowName": "CI",
    }
    discovered_run = "34537499940"
    with_link = dict(terminal)
    with_link["detailsUrl"] = (
        f"https://github.com/octo/example/actions/runs/{discovered_run}/job/1"
    )
    options: dict[str, typ.Any] = {
        "status_check_rollup_sequence": [[terminal], [with_link]],
        "pr_checks": "legacy-status\tpass\t1s\t\t\n",
    }
    if confirmation_exits is not None:
        options["pr_view_exit_sequence"] = confirmation_exits
    double, bundle = _run_fallback(
        tmp_path,
        options,
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings="status_checkpoint_seconds=1\n",
    )

    assert (bundle / "status-only.stop").read_text().strip() == "new-runs"
    runs = (bundle / "candidate-runs.txt").read_text().split()
    assert runs
    discovered = runs[0]
    assert discovered == discovered_run
    if confirmation_exits is not None:
        assert len(double.calls("pr", "view")) >= 4, (
            "the failed confirmation must be followed by a successful retry"
        )
    verify, _ = _run_fallback(
        tmp_path,
        {"watch_exit": 1},
        bundle=bundle,
        budget=10,
        steps=(
            "scrutineer-verify-run",
            "scrutineer-watch-run",
            "scrutineer-snapshot-attempt",
            "scrutineer-recheck-attempt",
            "scrutineer-failed-log",
        ),
        assignment=dc.replace(Assignment(), run_id=discovered),
    )

    view_calls = verify.calls("run", "view")
    assert any(discovered in call for call in view_calls)
    log_calls = [call for call in view_calls if "--log-failed" in call]
    assert log_calls
    assert all(discovered in call for call in log_calls)
    assert all("--attempt" in call for call in log_calls)
    snapshot_calls = [
        call
        for call in view_calls
        if "--attempt" in call and "--log-failed" not in call
    ]
    assert snapshot_calls
    assert all(discovered in call for call in snapshot_calls)
    assert {
        call[call.index("--attempt") + 1] for call in snapshot_calls
    } == {Assignment().attempt}
    candidate = json.loads((bundle / "candidate.json").read_text())
    assert candidate["databaseId"] == int(discovered)
    snapshot = json.loads((bundle / "run.json").read_text())
    assert snapshot["attempt"] == int(Assignment().attempt)
    assert (bundle / "recheck.json").is_file()
    assert (bundle / "failed.log").is_file()

def test_rate_limit_without_headers_uses_the_endpoint(tmp_path: Path) -> None:
    """A headerless rate limit waits at least the secondary minimum."""
    started = int(time.time())
    reset_at = started + 10
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 1,
            "pr_checks_stderr": "HTTP 403: API rate limit exceeded.\n",
            "rate_limit_reset": reset_at,
        },
        environment_extra={"SCRUTINEER_NOW": str(started)},
    )

    backoff = int((bundle / "status-check.backoff").read_text())
    assert backoff >= started + 60
    assert backoff <= started + 90
    reset_calls = double.calls("api", "rate_limit")
    assert reset_calls
    assert all(_api_host(call) == "github.com" for call in reset_calls)


def test_blocked_state_defers_failure_logs(tmp_path: Path) -> None:
    """A live block defers failure-log capture without a request."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "run.json").write_text(
        json.dumps({"status": "completed", "conclusion": "failure"}),
        encoding="utf-8",
    )
    (bundle / "snapshot.state").write_text("current\n", encoding="utf-8")
    (bundle / "status-check.blocked").touch()
    double, _ = _run_fallback(
        tmp_path,
        {},
        bundle=bundle,
        steps=("scrutineer-failed-log",),
    )

    assert double.calls("run", "view") == []
    assert (bundle / "failed-log.deferred").is_file()


def test_verification_rejects_a_run_built_for_another_base(
    tmp_path: Path,
) -> None:
    """A run built against a different base is superseded."""
    _, bundle = _run_fallback(
        tmp_path,
        {"run_base": "older-base"},
        budget=10,
        steps=("scrutineer-verify-run",),
    )

    superseded = (bundle / "attempt.superseded").read_text()
    assert "run base older-base" in superseded


def test_verification_rejects_a_run_without_a_bound_base(
    tmp_path: Path,
) -> None:
    """A run with no run-bound base is rejected with a stated reason."""
    _, bundle = _run_fallback(
        tmp_path,
        {"run_base": ""},
        budget=10,
        steps=("scrutineer-verify-run",),
    )

    reason = (bundle / "verification.incomplete").read_text()
    assert "no run-bound base" in reason


def test_verification_run_base_rate_limit_is_incomplete(
    tmp_path: Path,
) -> None:
    """A rate-limited run base read records backoff and incomplete evidence."""
    _, bundle = _run_fallback(
        tmp_path,
        {"run_base_rate_limit": True},
        budget=10,
        steps=("scrutineer-verify-run",),
    )

    assert (bundle / "verification.incomplete").is_file()
    assert (bundle / "status-check.backoff").is_file()


def test_verification_records_a_base_mismatch(tmp_path: Path) -> None:
    """A changed PR base marks the attempt superseded."""
    _, bundle = _run_fallback(
        tmp_path,
        {"pr_view_base": "release"},
        budget=10,
        steps=("scrutineer-verify-run",),
    )

    assert (bundle / "attempt.superseded").is_file()


def test_near_term_reset_without_retry_after_uses_the_minimum(
    tmp_path: Path,
) -> None:
    """A reset under a minute still waits the secondary minimum."""
    started = int(time.time())
    reset_at = started + 10
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 8,
            "pr_checks_stderr": (
                "HTTP 403: API rate limit exceeded.\n"
                f"x-ratelimit-reset: {reset_at}\n"
            ),
        },
        environment_extra={"SCRUTINEER_NOW": str(started)},
    )

    backoff = int((bundle / "status-check.backoff").read_text())
    assert backoff >= started + 60
    assert backoff <= started + 90


def test_recheck_timed_backoff_skips_the_base_read(tmp_path: Path) -> None:
    """A timed rate limit from the recheck read defers the base read."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "recheck_exit": 1,
            "recheck_stderr": (
                "HTTP 429: API rate limit exceeded. Retry-After: 600\n"
            ),
        },
        budget=10,
        steps=("scrutineer-recheck-attempt",),
    )

    assert (bundle / "status-check.backoff").is_file()
    assert double.calls("pr", "view") == []
    assert (bundle / "recheck-base.deferred").is_file()


def test_rate_limited_refresh_does_not_advance_status_last(
    tmp_path: Path,
) -> None:
    """A rate-limited refresh persists backoff without a checkpoint stamp."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "pr_checks_output": "",
            "pr_checks_exit": 8,
            "pr_checks_stderr": (
                "HTTP 429: API rate limit exceeded. Retry-After: 600\n"
            ),
        },
        budget=10,
    )

    assert (bundle / "status-check.backoff").is_file()
    assert not (bundle / "status-check.last").exists()
    assert double.calls("api", "rate_limit") == []


def test_recheck_block_skips_the_base_read(tmp_path: Path) -> None:
    """A blocked recheck does not issue the PR base request."""
    double, bundle = _run_fallback(
        tmp_path,
        {
            "watch_exit": 0,
            "recheck_exit": 1,
            "recheck_stderr": "HTTP 403: API rate limit exceeded.\n",
        },
        steps=(
            "scrutineer-watch-run",
            "scrutineer-snapshot-attempt",
            "scrutineer-recheck-attempt",
            "scrutineer-failed-log",
        ),
    )

    assert double.calls("pr", "view") == []
    assert (bundle / "failed-log.deferred").is_file()


def test_status_only_provider_pending_run_keeps_the_wait_open(
    tmp_path: Path,
) -> None:
    """The status-only path also rejects a pending same-provider run."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    expected = bundle / "expected-checks.txt"
    expected.write_text("app-a::Build\n", encoding="utf-8")
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": [
                {
                    "__typename": "CheckRun",
                    "name": "Build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "workflowName": "",
                    "detailsUrl": "https://app.example/build",
                }
            ],
            "pr_checks": _STATUS_ONLY_CHECKS,
            "graphql_rollup": [
                {
                    "__typename": "CheckRun",
                    "name": "Build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "checkSuite": {"app": {"slug": "app-a", "name": "App A"}},
                },
                {
                    "__typename": "CheckRun",
                    "name": "Build",
                    "status": "IN_PROGRESS",
                    "conclusion": "",
                    "checkSuite": {"app": {"slug": "app-a", "name": "App A"}},
                },
            ],
        },
        bundle=bundle,
        budget=5,
        steps=("scrutineer-status-wait",),
        bindings=(
            "status_checkpoint_seconds=1\n"
            f"expected_checks_file={shlex.quote(str(expected))}\n"
        ),
    )

    stop = (bundle / "status-only.stop").read_text().strip()
    assert stop == "deadline", stop


@pytest.mark.parametrize(
    "rate_limited_call",
    [1, 2],
    ids=("initial-read", "confirmation-read"),
)
def test_status_only_provider_rate_limit_holds(
    tmp_path: Path,
    rate_limited_call: int,
) -> None:
    """A rate-limited provider read at either phase records backoff."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    expected = bundle / "expected-checks.txt"
    expected.write_text("app-a::Build\n", encoding="utf-8")
    _, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": [
                {
                    "__typename": "CheckRun",
                    "name": "Build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "workflowName": "",
                }
            ],
            "pr_checks": _STATUS_ONLY_CHECKS,
            "graphql_rollup": [
                {
                    "__typename": "CheckRun",
                    "name": "Build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "checkSuite": {"app": {"slug": "app-a", "name": "App A"}},
                }
            ],
            "graphql_rate_limit_calls": (rate_limited_call,),
        },
        bundle=bundle,
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings=(
            "status_checkpoint_seconds=1\n"
            f"expected_checks_file={shlex.quote(str(expected))}\n"
        ),
    )

    assert (bundle / "status-only.stop").read_text().strip() != "terminal"
    assert (bundle / "status-check.backoff").is_file()

def test_status_only_provider_present_run_matches(tmp_path: Path) -> None:
    """A completed GraphQL check run satisfies a provider expectation."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    expected = bundle / "expected-checks.txt"
    expected.write_text("app-a::Build\n", encoding="utf-8")
    double, bundle = _run_fallback(
        tmp_path,
        {
            "status_check_rollup": [
                {
                    "__typename": "CheckRun",
                    "name": "Build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "workflowName": "",
                    "detailsUrl": "https://app.example/build",
                }
            ],
            "pr_checks": _STATUS_ONLY_CHECKS,
            "graphql_rollup": [
                {
                    "__typename": "CheckRun",
                    "name": "Build",
                    "status": "COMPLETED",
                    "conclusion": "SUCCESS",
                    "checkSuite": {"app": {"slug": "app-a", "name": "App A"}},
                }
            ],
        },
        bundle=bundle,
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings=(
            "status_checkpoint_seconds=1\n"
            f"expected_checks_file={shlex.quote(str(expected))}\n"
        ),
    )

    assert (bundle / "status-only.stop").read_text().strip() == "terminal"
    graphql_calls = double.calls("api", "graphql")
    assert graphql_calls
    assert all(_api_host(call) == "github.com" for call in graphql_calls)


def _run_status_only_provider(
    tmp_path: Path, **overrides: typ.Any
) -> tuple[GhDouble, Path]:
    """Run the status-only path with a provider-resolved expectation."""
    bundle = tmp_path / "bundle"
    bundle.mkdir(exist_ok=True)
    expected = bundle / "expected-checks.txt"
    expected.write_text("app-a::Build\n", encoding="utf-8")
    options: dict[str, typ.Any] = {
        "status_check_rollup": [
            {
                "__typename": "CheckRun",
                "name": "Build",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "workflowName": "",
                "detailsUrl": "https://app.example/build",
            }
        ],
        "pr_checks": _STATUS_ONLY_CHECKS,
        "graphql_rollup": [
            {
                "__typename": "CheckRun",
                "name": "Build",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "checkSuite": {"app": {"slug": "app-a", "name": "App A"}},
            }
        ],
    }
    options.update(overrides)
    return _run_fallback(
        tmp_path,
        options,
        bundle=bundle,
        budget=10,
        steps=("scrutineer-status-wait",),
        bindings=(
            "status_checkpoint_seconds=1\n"
            f"expected_checks_file={shlex.quote(str(expected))}\n"
        ),
    )


def test_status_only_provider_path_rechecks_identity_before_terminal(
    tmp_path: Path,
) -> None:
    """A provider-resolved rollup still revalidates the live candidate."""
    double, bundle = _run_status_only_provider(
        tmp_path,
        pr_view_head_sequence=[
            Assignment().expected_sha,
            Assignment().expected_sha,
            Assignment().expected_sha,
        ],
    )

    assert (bundle / "status-only.stop").read_text().strip() == "terminal"
    assert len(double.calls("pr", "view")) == 3


def test_status_only_provider_path_stops_on_candidate_movement(
    tmp_path: Path,
) -> None:
    """A head change after the provider snapshot stops as superseded."""
    _, bundle = _run_status_only_provider(
        tmp_path,
        pr_view_head_sequence=[
            Assignment().expected_sha,
            Assignment().expected_sha,
            "head2",
        ],
    )

    assert (bundle / "status-only.stop").read_text().strip() == "superseded"
    assert (bundle / "attempt.superseded").is_file()


def test_status_only_provider_path_holds_on_final_read_failure(
    tmp_path: Path,
) -> None:
    """A failed final identity read is incomplete, not terminal."""
    _, bundle = _run_status_only_provider(
        tmp_path,
        pr_view_rate_limit_after=2,
    )

    stop = (bundle / "status-only.stop").read_text().strip()
    assert stop != "terminal", stop
    assert (bundle / "status-check-status-only-live.stderr").is_file()
    assert (bundle / "status-check.backoff").is_file()
