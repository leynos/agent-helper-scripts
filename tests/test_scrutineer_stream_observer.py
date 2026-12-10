"""Behavioural tests for the published foreground stream observer.

The scrutineer manifest publishes the stream wait as one foreground shell
procedure. These tests extract that procedure verbatim and run it against a
fake `gh` that streams an attach notice before sleeping, so reconciliation must
happen while the listener is still attached. The fake also exercises the
complete check rollup, expected-check validation, candidate changes, read
failures, bounded reconciliation, per-call evidence, and a transport failure.

No real GitHub request or preview stream is involved.
"""

from __future__ import annotations

import dataclasses as dc
import json
import os
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import pytest
from scrutineer_actions_support import (
    MISSING_PREREQUISITES,
    assert_gh_is_doubled,
    shared_rate_limit_snippet,
    snippet_containing,
)

BASH = shutil.which("bash")
if MISSING_PREREQUISITES:  # pragma: no cover - environment guard.
    pytest.skip(
        f"{', '.join(MISSING_PREREQUISITES)} are required to run the stream "
        "observer tests",
        allow_module_level=True,
    )

FAKE_GH_PATH = Path(__file__).parent / "fixtures" / "scrutineer_stream_fake_gh.sh"
FAKE_GH = FAKE_GH_PATH.read_text(encoding="utf-8")


@dc.dataclass(frozen=True)
class ObserverOptions:
    """Options for one observer rehearsal."""

    notice: str = ""
    pending_first: bool = False
    always_pending: bool = False
    duplicate_pending: bool = False
    checks_mixed: bool = False
    status_context_pending: bool = False
    status_context_expected: bool = False
    head_change: bool = False
    base_change: bool = False
    rollup_file: Path | None = None
    view_fail: bool = False
    view_rate_limit: bool = False
    view_stall: bool = False
    view_delay: int = 0
    checks_stall: bool = False
    checks_stall_first: bool = False
    checks_empty_fail: bool = False
    checks_partial: bool = False
    confirm_pending_once: bool = False
    url_stall: bool = False
    url_fail: bool = False
    url_rate_limit: bool = False
    confirm_rate_limit: bool = False
    preview_denied: bool = False
    listen_rate_limit: bool = False
    external_providers: bool = False
    provider_pending: bool = False
    provider_historical: bool = False
    provider_pending_and_complete: bool = False
    provider_paginated: bool = False
    provider_missing_cursor: bool = False
    provider_stuck_cursor: bool = False
    provider_rate_limit_first: bool = False
    provider_rate_limit_confirm: bool = False
    provider_slow_then_stall: bool = False
    provider_extra_pending: bool = False
    live_head_change: bool = False
    live_read_fail: bool = False
    provider_no_target: bool = False
    fail: bool = False
    listen_exit: int = 0
    status_checkpoint: int = 60
    allowance: int = 60
    reconcile_timeout: int = 30
    expected_checks: str | None = None
    bundle: Path | None = None


@dc.dataclass(frozen=True)
class Outcome:
    """A completed observer rehearsal."""

    completed: subprocess.CompletedProcess[str]
    elapsed: float
    bundle: Path


def _write_fake_gh(tmp_path: Path) -> Path:
    """Write the streaming fake `gh` and return its directory."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake_gh = bin_dir / "gh"
    fake_gh.write_text(FAKE_GH, encoding="utf-8")
    fake_gh.chmod(0o755)
    return bin_dir


def _environment(
    tmp_path: Path,
    bundle: Path,
    options: ObserverOptions,
) -> dict[str, str]:
    """Return the child environment for the fake and the observer."""
    bin_dir = _write_fake_gh(tmp_path)
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("BASH_FUNC_")
    }
    environment.pop("BASH_ENV", None)
    environment.update(
        {
            "PATH": f"{bin_dir}:{environment.get('PATH', '')}",
            "BUNDLE_DIR": str(bundle),
            "FAKE_DIR": str(tmp_path),
            "FAKE_NOTICE": options.notice,
            "FAKE_PENDING_FIRST": "1" if options.pending_first else "0",
            "FAKE_ALWAYS_PENDING": "1" if options.always_pending else "0",
            "FAKE_DUPLICATE_PENDING": "1" if options.duplicate_pending else "0",
            "FAKE_CHECKS_MIXED": "1" if options.checks_mixed else "0",
            "FAKE_STATUS_CONTEXT_PENDING": (
                "1" if options.status_context_pending else "0"
            ),
            "FAKE_STATUS_CONTEXT_EXPECTED": (
                "1" if options.status_context_expected else "0"
            ),
            "FAKE_HEAD_CHANGE": "1" if options.head_change else "0",
            "FAKE_BASE_CHANGE": "1" if options.base_change else "0",
            "FAKE_ROLLUP_FILE": str(options.rollup_file or ""),
            "FAKE_VIEW_FAIL": "1" if options.view_fail else "0",
            "FAKE_VIEW_RATE_LIMIT": "1" if options.view_rate_limit else "0",
            "FAKE_VIEW_STALL": "1" if options.view_stall else "0",
            "FAKE_VIEW_DELAY": str(options.view_delay),
            "FAKE_CHECKS_STALL": "1" if options.checks_stall else "0",
            "FAKE_CHECKS_STALL_FIRST": "1" if options.checks_stall_first else "0",
            "FAKE_CHECKS_EMPTY_FAIL": (
                "1" if options.checks_empty_fail else "0"
            ),
            "FAKE_CHECKS_PARTIAL": "1" if options.checks_partial else "0",
            "FAKE_CONFIRM_PENDING_ONCE": (
                "1" if options.confirm_pending_once else "0"
            ),
            "FAKE_URL_STALL": "1" if options.url_stall else "0",
            "FAKE_URL_FAIL": "1" if options.url_fail else "0",
            "FAKE_URL_RATE_LIMIT": "1" if options.url_rate_limit else "0",
            "FAKE_CONFIRM_RATE_LIMIT": (
                "1" if options.confirm_rate_limit else "0"
            ),
            "FAKE_PREVIEW_DENIED": "1" if options.preview_denied else "0",
            "FAKE_LISTEN_RATE_LIMIT": (
                "1" if options.listen_rate_limit else "0"
            ),
            "FAKE_EXTERNAL_PROVIDERS": (
                "1" if options.external_providers else "0"
            ),
            "FAKE_PROVIDER_PENDING": (
                "1" if options.provider_pending else "0"
            ),
            "FAKE_PROVIDER_HISTORICAL": (
                "1" if options.provider_historical else "0"
            ),
            "FAKE_PROVIDER_PENDING_AND_COMPLETE": (
                "1" if options.provider_pending_and_complete else "0"
            ),
            "FAKE_PROVIDER_PAGINATED": (
                "1" if options.provider_paginated else "0"
            ),
            "FAKE_PROVIDER_MISSING_CURSOR": (
                "1" if options.provider_missing_cursor else "0"
            ),
            "FAKE_PROVIDER_STUCK_CURSOR": (
                "1" if options.provider_stuck_cursor else "0"
            ),
            "FAKE_PROVIDER_RATE_LIMIT_FIRST": (
                "1" if options.provider_rate_limit_first else "0"
            ),
            "FAKE_PROVIDER_RATE_LIMIT_CONFIRM": (
                "1" if options.provider_rate_limit_confirm else "0"
            ),
            "FAKE_PROVIDER_SLOW_THEN_STALL": (
                "1" if options.provider_slow_then_stall else "0"
            ),
            "FAKE_PROVIDER_EXTRA_PENDING": (
                "1" if options.provider_extra_pending else "0"
            ),
            "FAKE_LIVE_HEAD_CHANGE": (
                "1" if options.live_head_change else "0"
            ),
            "FAKE_LIVE_READ_FAIL": "1" if options.live_read_fail else "0",
            "FAKE_PROVIDER_NO_TARGET": (
                "1" if options.provider_no_target else "0"
            ),
            "FAKE_FAIL": "1" if options.fail else "0",
            "FAKE_LISTEN_EXIT": str(options.listen_exit),
            "STATUS_CHECKPOINT": str(options.status_checkpoint),
        },
    )
    return environment


def _preamble(options: ObserverOptions) -> str:
    """Return the observer's bound variable prelude."""
    return textwrap.dedent(
        f"""\
        set -eu
        repo="octo/example"
        pr_number="124"
        pr_url="https://github.com/octo/example/pull/124"
        bundle_dir="$BUNDLE_DIR"
        deadline_epoch=$(( $(date +%s) + 120 ))
        execution_allowance_seconds={options.allowance}
        status_checkpoint_seconds="$STATUS_CHECKPOINT"
        reconcile_timeout_seconds={options.reconcile_timeout}
        expected_head="head1"
        expected_base="base1"
        """,
    )


def _run_observer(
    tmp_path: Path,
    options: ObserverOptions | None = None,
) -> Outcome:
    """Run the published observer against the streaming fake `gh`."""
    return _run_composed(
        tmp_path,
        ("gh event listen",),
        options or ObserverOptions(),
    )


def _run_composed(
    tmp_path: Path,
    needles: tuple[str, ...],
    options: ObserverOptions,
) -> Outcome:
    """Run published snippets in order in one shell."""
    bundle = options.bundle or (tmp_path / "bundle")
    bundle.mkdir(parents=True, exist_ok=True)
    if options.expected_checks is not None:
        (bundle / "expected-checks.txt").write_text(
            options.expected_checks + "\n", encoding="utf-8"
        )
    environment = _environment(tmp_path, bundle, options)
    bin_dir = tmp_path / "bin"
    assert_gh_is_doubled(environment, bin_dir)
    started = time.monotonic()
    completed = subprocess.run(  # noqa: S603 - fixed arguments.
        [
            BASH,
            "-c",
            _preamble(options)
            + shared_rate_limit_snippet()
            + "\n"
            + "\n".join(snippet_containing(needle) for needle in needles),
        ],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    return Outcome(
        completed=completed,
        elapsed=time.monotonic() - started,
        bundle=bundle,
    )


def _latest_call(bundle: Path) -> Path:
    """Return the call directory named by the bundle's `stream-latest`."""
    return Path((bundle / "stream-latest").read_text(encoding="utf-8").strip())


def _exit_fields(bundle: Path) -> list[str]:
    """Return the stop reason, listener status, and timestamp fields."""
    return (_latest_call(bundle) / "event-stream.exit").read_text().split()


def _assert_stop(
    tmp_path: Path,
    outcome: Outcome,
    *,
    reason: str,
    terminated: bool = True,
) -> None:
    """Assert the observer completed with the expected stop outcome."""
    assert outcome.completed.returncode == 0, outcome.completed.stderr
    assert outcome.elapsed < 15
    assert _exit_fields(outcome.bundle)[0] == reason, _exit_fields(outcome.bundle)
    assert (tmp_path / "listener-terminated").is_file() is terminated


def test_attach_notice_reconciles_before_listener_exit(tmp_path: Path) -> None:
    """The observer reads live checks while the listener is still attached."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(notice="Listening for events."),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert "pass" in (call / "reconcile-0.tsv").read_text()
    assert "Listening for events." in (call / "event-stream.stderr").read_text()


def test_resubscription_notice_reconciles(tmp_path: Path) -> None:
    """The resubscription notice is an attachment notice too."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(notice="Listening for events on a new subscription."),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    assert "Listening for events on a new subscription." in (
        _latest_call(outcome.bundle) / "event-stream.stderr"
    ).read_text()


def test_status_checkpoint_wakes_without_a_suite_event(tmp_path: Path) -> None:
    """A commit status that completes without an event still ends the wait."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(pending_first=True, status_checkpoint=1),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert "pending" in (call / "reconcile-0.tsv").read_text()
    assert "pass" in (call / "reconcile-1.tsv").read_text()


def test_status_context_transition_ends_the_wait(tmp_path: Path) -> None:
    """A StatusContext pending-to-success transition ends the wait."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            status_context_pending=True,
            status_checkpoint=1,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert "PENDING" in (call / "reconcile-0.json").read_text()
    assert "SUCCESS" in (call / "reconcile-1.json").read_text()


def test_expected_status_context_stays_pending(tmp_path: Path) -> None:
    """An EXPECTED commit status is pending, not a terminal success."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            status_context_expected=True,
            status_checkpoint=1,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert "EXPECTED" in (call / "reconcile-0.json").read_text()
    assert "SUCCESS" in (call / "reconcile-1.json").read_text()


def test_pending_row_under_a_failing_exit_keeps_the_wait_open(
    tmp_path: Path,
) -> None:
    """A failed-but-pending table must not end on the earlier terminal read."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            checks_mixed=True,
            status_checkpoint=1,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert "pending" in (call / "reconcile-0.tsv").read_text()
    assert "pass" in (call / "reconcile-1.tsv").read_text()


def test_workflow_name_alone_does_not_match_a_plain_expectation(
    tmp_path: Path,
) -> None:
    """A plain expectation names a check, not the workflow that owns it."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            expected_checks="CI",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_plain_check_name_is_matched(tmp_path: Path) -> None:
    """A plain expectation still matches a check with that exact name."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            expected_checks="Makefile gates",
            allowance=5,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")


def test_slow_first_read_and_stalled_second_read_are_bounded(
    tmp_path: Path,
) -> None:
    """A stalled checks read is bounded and cannot produce a terminal stop."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            view_delay=1,
            checks_stall=True,
            reconcile_timeout=2,
            allowance=10,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")
    status = (_latest_call(outcome.bundle) / "reconcile-0.status").read_text()
    assert "view=0" in status, status
    assert "checks=124" in status, status


def test_duplicate_provider_names_do_not_hide_pending_checks(
    tmp_path: Path,
) -> None:
    """The complete rollup keeps a same-name pending check visible."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            duplicate_pending=True,
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_missing_expected_check_prevents_terminal_stop(tmp_path: Path) -> None:
    """A named expected check must appear before the set is terminal."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            expected_checks="Missing check",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_candidate_head_change_records_superseded(tmp_path: Path) -> None:
    """A moved head stops the observer before it can call the checks terminal."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(notice="Listening for events.", head_change=True),
    )

    _assert_stop(tmp_path, outcome, reason="superseded")


def test_failed_pr_read_records_observation_error(tmp_path: Path) -> None:
    """A failed PR read is not a terminal or a check verdict."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(notice="Listening for events.", view_fail=True),
    )

    _assert_stop(tmp_path, outcome, reason="observation-error")


def test_rate_limited_view_skips_the_checks_read(tmp_path: Path) -> None:
    """A rate-limited PR read is recorded before any second request."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(notice="Listening for events.", view_rate_limit=True),
    )

    _assert_stop(tmp_path, outcome, reason="observation-error")
    call = _latest_call(outcome.bundle)
    assert (call / "reconcile-0.rate-limited").is_file()
    assert not (tmp_path / "checks-called").exists()


def test_stalled_reconciliation_is_bounded(tmp_path: Path) -> None:
    """A stalled PR read is bounded and still cleans up the listener."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            view_stall=True,
            reconcile_timeout=2,
            allowance=10,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="observation-error")


def test_url_resolution_at_the_deadline_is_bounded(tmp_path: Path) -> None:
    """A stalled URL resolution cannot outlive a short foreground allowance."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(url_stall=True, allowance=1),
    )

    _assert_stop(
        tmp_path,
        outcome,
        reason="deadline",
        terminated=False,
    )
    assert outcome.elapsed < 5


def test_url_resolution_failure_records_transport_error(tmp_path: Path) -> None:
    """A failed URL resolution with budget left is a transport outcome."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(url_fail=True, allowance=10),
    )

    _assert_stop(
        tmp_path,
        outcome,
        reason="pr-url-unavailable",
        terminated=False,
    )
    assert _exit_fields(outcome.bundle)[1] == "1"


def test_transport_error_is_recorded_separately(tmp_path: Path) -> None:
    """A listener error is not reported as a terminal or a check verdict."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(fail=True),
    )

    _assert_stop(tmp_path, outcome, reason="none", terminated=False)
    assert _exit_fields(outcome.bundle)[1] == "1"


def test_bounded_calls_preserve_evidence(tmp_path: Path) -> None:
    """Two exit-8 calls keep separate evidence directories."""
    first = _run_observer(
        tmp_path,
        ObserverOptions(notice="Listening for events.", listen_exit=8),
    )
    assert first.completed.returncode == 0, first.completed.stderr

    second = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            listen_exit=8,
            bundle=first.bundle,
        ),
    )
    assert second.completed.returncode == 0, second.completed.stderr

    calls = sorted(second.bundle.glob("stream-call-*"))
    assert len(calls) == 2, calls
    for call in calls:
        assert (call / "event-stream.stderr").read_text()
        assert (call / "event-stream.exit").read_text().split()[1] == "8"


def test_existing_backoff_prevents_url_resolution(tmp_path: Path) -> None:
    """A recorded backoff stops the call before any GitHub request."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "status-check.backoff").write_text(
        str(int(time.time()) + 600), encoding="utf-8"
    )
    outcome = _run_observer(tmp_path, ObserverOptions(bundle=bundle))

    _assert_stop(tmp_path, outcome, reason="backoff", terminated=False)
    assert not (tmp_path / "url-called").exists()


def test_url_rate_limit_records_shared_state(tmp_path: Path) -> None:
    """A rate-limited URL read is persisted and starts no listener."""
    outcome = _run_observer(tmp_path, ObserverOptions(url_rate_limit=True))

    _assert_stop(tmp_path, outcome, reason="backoff", terminated=False)
    assert int((outcome.bundle / "status-check.backoff").read_text()) > time.time()


def test_stalled_checks_read_prevents_a_terminal_stop(tmp_path: Path) -> None:
    """A timed-out checks read keeps the wait open for another checkpoint."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            checks_stall_first=True,
            status_checkpoint=1,
            reconcile_timeout=1,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert "checks=124" in (call / "reconcile-0.status").read_text()
    assert (call / "confirm-1.json").is_file()


def test_confirm_rate_limit_records_shared_state(tmp_path: Path) -> None:
    """A rate-limited confirmation read is persisted before the call stops."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            confirm_rate_limit=True,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="observation-error")
    assert (outcome.bundle / "status-check.backoff").is_file()


def test_unexplained_empty_checks_read_is_an_observation_error(
    tmp_path: Path,
) -> None:
    """An exit-1 read with no table and an error is a failed read."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            checks_empty_fail=True,
            status_checkpoint=1,
            reconcile_timeout=2,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="observation-error")
    call = _latest_call(outcome.bundle)
    assert (call / "reconcile-0.tsv").read_text() == ""
    assert not (call / "confirm-0.json").exists()



def test_partial_checks_table_cannot_terminal_on_a_pending_rollup(
    tmp_path: Path,
) -> None:
    """A non-empty partial table still cannot terminal on a pending rollup."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            checks_partial=True,
            confirm_pending_once=True,
            status_checkpoint=1,
            reconcile_timeout=2,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert "pass" in (call / "reconcile-0.tsv").read_text()
    assert "IN_PROGRESS" in (call / "confirm-0.json").read_text()
    assert "COMPLETED" in (call / "confirm-1.json").read_text()


def test_listener_rate_limit_gates_reconciliation(tmp_path: Path) -> None:
    """A listener rate limit is recorded before any status read."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            listen_rate_limit=True,
            allowance=3,
        ),
    )

    assert outcome.completed.returncode == 0, outcome.completed.stderr
    assert (outcome.bundle / "status-check.backoff").is_file()
    call = _latest_call(outcome.bundle)
    assert not list(call.glob("reconcile-*.json"))
    assert (call / "event-stream.exit").read_text().split()[0] != "terminal"


def test_preview_denial_does_not_create_a_rate_limit_block(tmp_path: Path) -> None:
    """A 403 naming pinned-CLI preview denial is not a rate limit."""
    outcome = _run_observer(tmp_path, ObserverOptions(preview_denied=True))

    _assert_stop(tmp_path, outcome, reason="none", terminated=False)
    assert not (outcome.bundle / "status-check.backoff").exists()
    assert not (outcome.bundle / "status-check.blocked").exists()


def test_expected_provider_distinguishes_duplicate_names(
    tmp_path: Path,
) -> None:
    """A provider-qualified expectation is not satisfied by another provider."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            expected_checks="Other::Makefile gates",
            allowance=5,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")
    assert (tmp_path / "graphql-count").is_file(), (
        "the provider mismatch must be inspected before termination"
    )


def test_qualified_entry_requires_the_exact_check_name(tmp_path: Path) -> None:
    """A workflow sibling cannot satisfy both halves of `Build::Build`."""
    case = tmp_path
    (case / "rollup.json").write_text(
        '[{"__typename":"CheckRun","name":"Lint","status":"COMPLETED",'
        '"conclusion":"SUCCESS","workflowName":"Build"}]',
        encoding="utf-8",
    )
    outcome = _run_observer(
        case,
        ObserverOptions(
            notice="Listening for events.",
            expected_checks="Build::Build",
            allowance=2,
            rollup_file=case / "rollup.json",
        ),
    )

    call = Path((outcome.bundle / "stream-latest").read_text().strip())
    assert outcome.completed.returncode == 0, outcome.completed.stderr
    assert (call / "event-stream.exit").read_text().split()[0] != "terminal"


def test_external_app_provider_is_distinguished(tmp_path: Path) -> None:
    """A creator-qualified expectation is not satisfied by another app."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            expected_checks="app-b::Build",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_external_app_provider_matches_when_present(tmp_path: Path) -> None:
    """A creator-qualified expectation matches the check-suite app identity."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            expected_checks="app-a::Build",
            allowance=10,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")


def test_pending_provider_check_does_not_satisfy_the_expectation(
    tmp_path: Path,
) -> None:
    """A check run must be completed before it satisfies an expectation."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_pending=True,
            expected_checks="app-a::Build",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_historical_status_from_another_creator_does_not_match(
    tmp_path: Path,
) -> None:
    """Only the newest status for a context supplies its creator."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_historical=True,
            expected_checks="app-a::Build",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_completed_and_pending_same_name_run_do_not_match(tmp_path: Path) -> None:
    """A pending run for the same provider keeps the expectation open."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_pending_and_complete=True,
            expected_checks="app-a::Build",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_status_without_target_url_still_matches(tmp_path: Path) -> None:
    """A status without a target URL is matched by context, creator and state."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_no_target=True,
            expected_checks="app-a::Build",
            allowance=10,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    provider = (call / "provider.json").read_text()
    assert '"StatusContext"' in provider
    assert '"CheckRun"' not in provider


def test_provider_rollup_follows_pagination(tmp_path: Path) -> None:
    """The provider reader follows the rollup cursor to a terminal entry."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_paginated=True,
            expected_checks="app-a::Build",
            allowance=10,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    pages = (call / "provider-pages.jsonl").read_text().splitlines()
    assert len(pages) == 2
    assert "COMPLETED" in (call / "provider.json").read_text()


def test_provider_rollup_without_a_cursor_is_incomplete(
    tmp_path: Path,
) -> None:
    """A truncated page with no cursor keeps the expectation open."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_missing_cursor=True,
            expected_checks="app-a::Build",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_provider_rollup_with_a_stuck_cursor_is_incomplete(
    tmp_path: Path,
) -> None:
    """A cursor that does not advance stops the reader as incomplete."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_stuck_cursor=True,
            expected_checks="app-a::Build",
            allowance=3,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")
    call = _latest_call(outcome.bundle)
    pages = (call / "provider-pages.jsonl").read_text().splitlines()
    assert len(pages) == 2, "the reader must stop at the repeated cursor"


def test_preview_denial_falls_through_to_the_status_only_fallback(
    tmp_path: Path,
) -> None:
    """A preview denial leaves the composed fallback runnable."""
    outcome = _run_composed(
        tmp_path,
        ("gh event listen", "Status-only pull requests"),
        ObserverOptions(
            notice="Listening for events.",
            preview_denied=True,
            allowance=10,
        ),
    )

    assert outcome.completed.returncode == 0, outcome.completed.stderr
    assert _exit_fields(outcome.bundle)[0] == "none"
    assert (outcome.bundle / "status-only.stop").read_text().strip() == "terminal"
    assert not (outcome.bundle / "status-check.backoff").exists()
    assert not (outcome.bundle / "status-check.blocked").exists()


@pytest.mark.parametrize(
    "needles",
    [
        ("gh event listen", "Status-only pull requests"),
        ("Status-only pull requests", "gh event listen"),
    ],
    ids=("stream-then-status-only", "status-only-then-stream"),
)
def test_both_procedures_share_one_shell_in_either_order(
    tmp_path: Path,
    needles: tuple[str, str],
) -> None:
    """Both published procedures can run in sequence in one shell."""
    outcome = _run_composed(
        tmp_path,
        needles,
        ObserverOptions(notice="Listening for events.", allowance=10),
    )

    assert outcome.completed.returncode == 0, outcome.completed.stderr
    assert _exit_fields(outcome.bundle)[0] == "terminal"
    assert (outcome.bundle / "status-only.stop").read_text().strip() == "terminal"


def test_provider_second_page_is_bounded_by_the_call_deadline(
    tmp_path: Path,
) -> None:
    """A slow page followed by a stalled page cannot outlive the call."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_slow_then_stall=True,
            expected_checks="app-a::Build",
            allowance=4,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")
    call = _latest_call(outcome.bundle)
    pages = (call / "provider-pages.jsonl").read_text().splitlines()
    assert len(pages) == 1
    assert not (call / "provider.json").exists()
    assert "after=cursor-1" in (tmp_path / "invocations.log").read_text()
    assert outcome.elapsed < 8, (
        "the second page must be bounded by the call deadline, not a fresh "
        f"ten-second request: {outcome.elapsed:.1f}s"
    )


def test_workflow_match_holds_on_a_newer_provider_pending_snapshot(
    tmp_path: Path,
) -> None:
    """A workflow match cannot terminal when the newer provider rollup pends."""
    case = tmp_path
    rollup = case / "rollup.json"
    rollup.write_text(
        json.dumps(
            {
                "statusCheckRollup": [
                    {
                        "__typename": "CheckRun",
                        "name": "Build",
                        "status": "COMPLETED",
                        "conclusion": "SUCCESS",
                        "workflowName": "CI",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    outcome = _run_observer(
        case,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_extra_pending=True,
            expected_checks="CI::Build",
            allowance=4,
            rollup_file=rollup,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")
    call = _latest_call(outcome.bundle)
    assert "IN_PROGRESS" in (call / "provider.json").read_text()


def test_newer_provider_pending_check_keeps_the_wait_open(
    tmp_path: Path,
) -> None:
    """A newer provider rollup with pending work cannot stop as terminal."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_extra_pending=True,
            expected_checks="app-a::Build",
            allowance=4,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")
    call = _latest_call(outcome.bundle)
    assert "IN_PROGRESS" in (call / "provider.json").read_text()


def test_candidate_movement_during_the_final_provider_read_is_superseded(
    tmp_path: Path,
) -> None:
    """A head move during the final provider read supersedes the result."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            live_head_change=True,
            expected_checks="app-a::Build",
            allowance=10,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="superseded")


def test_failed_final_live_read_holds_the_wait(tmp_path: Path) -> None:
    """A failed final live read records incomplete evidence, not terminal."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            live_read_fail=True,
            expected_checks="app-a::Build",
            allowance=4,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


@pytest.mark.parametrize(
    ("option", "allowance"),
    [
        ("provider_rate_limit_first", 5),
        ("provider_rate_limit_confirm", 10),
    ],
    ids=("initial-read", "confirmation-read"),
)
def test_provider_rate_limit_stops_with_backoff(
    tmp_path: Path,
    option: str,
    allowance: int,
) -> None:
    """A rate-limited provider read, initial or confirm, records backoff."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            expected_checks="app-a::Build",
            allowance=allowance,
            **{option: True},
        ),
    )

    _assert_stop(tmp_path, outcome, reason="observation-error")
    assert (outcome.bundle / "status-check.backoff").is_file()
