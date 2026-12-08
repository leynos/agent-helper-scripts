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
import os
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import pytest
from scrutineer_actions_support import (
    MISSING_PREREQUISITES,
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

FAKE_GH = """\
#!/usr/bin/env bash
set -u
case "$1 $2" in
  "pr view")
    if printf '%s\\n' "$*" | grep -q -- '--jq .url'; then
      : > "$FAKE_DIR/url-called"
      if [ "${FAKE_URL_RATE_LIMIT:-0}" = 1 ]; then
        printf 'HTTP 403: API rate limit exceeded.\\nRetry-After: 600\\n' >&2
        exit 1
      fi
      if [ "${FAKE_URL_FAIL:-0}" = 1 ]; then
        printf 'url resolution failed\\n' >&2
        exit 1
      fi
      if [ "${FAKE_URL_STALL:-0}" = 1 ]; then
        sleep 30 &
        sleeper=$!
        trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
        wait "$sleeper"
      fi
      printf '%s\\n' 'https://github.com/octo/example/pull/124'
      exit 0
    fi
    if [ "${FAKE_VIEW_FAIL:-0}" = 1 ]; then
      printf 'pr view failed\\n' >&2
      exit 1
    fi
    if [ "${FAKE_VIEW_RATE_LIMIT:-0}" = 1 ]; then
      printf 'HTTP 403: API rate limit exceeded.\\n' >&2
      exit 1
    fi
    if [ "${FAKE_VIEW_STALL:-0}" = 1 ]; then
      sleep 30 &
      sleeper=$!
      trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
      wait "$sleeper"
    fi
    if [ "${FAKE_VIEW_DELAY:-0}" -gt 0 ]; then
      sleep "$FAKE_VIEW_DELAY"
    fi
    count_file="$FAKE_DIR/view-count"
    count=$(cat "$count_file" 2>/dev/null || echo 0)
    count=$(( count + 1 ))
    printf '%s' "$count" > "$count_file"
    if [ "${FAKE_CONFIRM_RATE_LIMIT:-0}" = 1 ] && [ "$count" -eq 2 ]; then
      printf 'HTTP 429: rate limit exceeded. Retry-After: 600\\n' >&2
      exit 1
    fi
    head="head1"
    if [ "${FAKE_HEAD_CHANGE:-0}" = 1 ]; then
      head="head2"
    fi
    pending=0
    if [ "${FAKE_PENDING_FIRST:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_ALWAYS_PENDING:-0}" = 1 ]; then
      pending=1
    fi
    if [ "${FAKE_CONFIRM_PENDING_ONCE:-0}" = 1 ] && [ "$count" -eq 2 ]; then
      pending=1
    fi
    if [ "${FAKE_EXTERNAL_PROVIDERS:-0}" = 1 ]; then
      if [ "${FAKE_PROVIDER_NO_TARGET:-0}" = 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"Build",\
"state":"SUCCESS"}]'
      elif [ "${FAKE_PROVIDER_HISTORICAL:-0}" = 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"Build",\
"state":"SUCCESS","targetUrl":"https://status.example/build"}]'
      else
        rollup='[{"__typename":"CheckRun","name":"Build","status":"COMPLETED",\
"conclusion":"SUCCESS","workflowName":"",\
"detailsUrl":"https://app.example/build"}]'
      fi
    elif [ "${FAKE_STATUS_CONTEXT_EXPECTED:-0}" = 1 ]; then
      if [ "$count" -eq 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"legacy-status",\
"state":"EXPECTED"}]'
      else
        rollup='[{"__typename":"StatusContext","context":"legacy-status",\
"state":"SUCCESS"}]'
      fi
    elif [ "${FAKE_STATUS_CONTEXT_PENDING:-0}" = 1 ]; then
      if [ "$count" -eq 1 ]; then
        rollup='[{"__typename":"StatusContext","context":"legacy-status",\
"state":"PENDING"}]'
      else
        rollup='[{"__typename":"StatusContext","context":"legacy-status",\
"state":"SUCCESS"}]'
      fi
    elif [ "${FAKE_DUPLICATE_PENDING:-0}" = 1 ]; then
      rollup='[{"__typename":"CheckRun","name":"Makefile gates",\
"status":"COMPLETED","conclusion":"SUCCESS","workflowName":"CI"},\
{"__typename":"CheckRun","name":"Makefile gates","status":"IN_PROGRESS",\
"conclusion":"","workflowName":"Other"}]'
    elif [ "$pending" -eq 1 ]; then
      rollup='[{"__typename":"CheckRun","name":"Makefile gates",\
"status":"IN_PROGRESS","conclusion":"","workflowName":"CI"}]'
    else
      rollup='[{"__typename":"CheckRun","name":"Makefile gates",\
"status":"COMPLETED","conclusion":"SUCCESS","workflowName":"CI"}]'
    fi
    printf '{"state":"OPEN","isDraft":false,"headRefOid":"%s",\
"baseRefOid":"base1","url":"https://github.com/octo/example/pull/124",\
"statusCheckRollup":%s}\\n' "$head" "$rollup"
    ;;
  "pr checks")
    : > "$FAKE_DIR/checks-called"
    if [ "${FAKE_CHECKS_STALL:-0}" = 1 ]; then
      sleep 30 &
      sleeper=$!
      trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
      wait "$sleeper"
    fi
    count=$(cat "$FAKE_DIR/view-count" 2>/dev/null || echo 0)
    if [ "${FAKE_CHECKS_STALL_FIRST:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      sleep 30 &
      sleeper=$!
      trap 'kill "$sleeper" 2>/dev/null; exit 124' TERM
      wait "$sleeper"
    fi
    if [ "${FAKE_CHECKS_MIXED:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      printf 'Makefile gates\\tfail\\t1s\\t\\t\\nLint\\tpending\\t0\\t\\t\\n'
      exit 1
    fi
    if [ "${FAKE_CHECKS_EMPTY_FAIL:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      printf 'HTTP 500: server error\\n' >&2
      exit 1
    fi
    if [ "${FAKE_CHECKS_PARTIAL:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      printf 'Makefile gates\\tpass\\t1s\\t\\t\\n'
      exit 1
    fi
    pending=0
    if [ "${FAKE_PENDING_FIRST:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_ALWAYS_PENDING:-0}" = 1 ]; then
      pending=1
    fi
    if [ "${FAKE_CONFIRM_PENDING_ONCE:-0}" = 1 ] && [ "$count" -eq 2 ]; then
      pending=1
    fi
    if [ "${FAKE_STATUS_CONTEXT_EXPECTED:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_STATUS_CONTEXT_PENDING:-0}" = 1 ] && [ "$count" -eq 1 ]; then
      pending=1
    fi
    if [ "${FAKE_DUPLICATE_PENDING:-0}" = 1 ]; then
      printf 'Makefile gates\\tpass\\t1s\\t\\t\\nMakefile gates\\tpending\\t0\\t\\t\\n'
    elif [ "$pending" -eq 1 ]; then
      printf 'Makefile gates\\tpending\\t0\\t\\t\\n'
    else
      printf 'Makefile gates\\tpass\\t1s\\t\\t\\n'
    fi
    ;;
  "event listen")
    if [ "${FAKE_FAIL:-0}" = 1 ]; then
      printf 'event stream failed\\n' >&2
      exit 1
    fi
    if [ "${FAKE_PREVIEW_DENIED:-0}" = 1 ]; then
      printf 'HTTP 403: Event Streams preview access required\\n' >&2
      exit 1
    fi
    if [ "${FAKE_LISTEN_EXIT:-0}" -ne 0 ]; then
      printf '%s\\n' "${FAKE_NOTICE:-}" >&2
      exit "$FAKE_LISTEN_EXIT"
    fi
    sleeper=''
    trap 'kill "${sleeper:-}" 2>/dev/null || true; printf terminated > "$FAKE_DIR/listener-terminated"; exit 143' TERM
    printf '%s\\n' "${FAKE_NOTICE:-}" >&2
    sleep 30 &
    sleeper=$!
    wait "$sleeper"
    ;;
  "api repos/"*"/check-runs?per_page=100")
    if [ "${FAKE_PROVIDER_PENDING_DIFFERENT_URL:-0}" = 1 ]; then
      printf '[{"total_count":2,"check_runs":[\
{"name":"Build","status":"completed","app":{"slug":"app-a","name":"App A"},\
"html_url":"https://app.example/build"},\
{"name":"Build","status":"in_progress","app":{"slug":"app-a","name":"App A"},\
"html_url":"https://pending.example/build"}]}]\\n'
    elif [ "${FAKE_PROVIDER_PENDING_AND_COMPLETE:-0}" = 1 ]; then
      printf '[{"total_count":2,"check_runs":[\
{"name":"Build","status":"completed","app":{"slug":"app-a","name":"App A"},\
"html_url":"https://app.example/build"},\
{"name":"Build","status":"in_progress","app":{"slug":"app-a","name":"App A"},\
"html_url":"https://app.example/build"}]}]\\n'
    elif [ "${FAKE_PROVIDER_HISTORICAL:-0}" = 1 ]; then
      printf '[{"total_count":0,"check_runs":[]}]\\n'
    elif [ "${FAKE_PROVIDER_PENDING:-0}" = 1 ]; then
      printf '[{"total_count":1,"check_runs":[{"name":"Build","status":"in_progress",\
"app":{"slug":"app-a","name":"App A"},"html_url":"https://app.example/build"}]}]\\n'
    else
      printf '[{"total_count":1,"check_runs":[{"name":"Build","status":"completed",\
"app":{"slug":"app-a","name":"App A"},"html_url":"https://app.example/build"}]}]\\n'
    fi
    ;;
  "api repos/"*"/statuses?per_page=100")
    if [ "${FAKE_PROVIDER_NO_TARGET:-0}" = 1 ]; then
      printf '[[{"context":"Build","state":"success",\
"creator":{"login":"app-a"},"created_at":"2026-01-02T00:00:00Z"}]]\\n'
    elif [ "${FAKE_PROVIDER_HISTORICAL:-0}" = 1 ]; then
      printf '[[{"context":"Build","state":"success",\
"creator":{"login":"app-b"},"created_at":"2026-01-02T00:00:00Z",\
"target_url":"https://status.example/build"},\
{"context":"Build","state":"success","creator":{"login":"app-a"},\
"created_at":"2026-01-01T00:00:00Z",\
"target_url":"https://status.example/build"}]]\\n'
    else
      printf '[[]]\\n'
    fi
    ;;
  *)
    printf 'unexpected gh invocation: %s\\n' "$*" >&2
    exit 2
    ;;
esac
"""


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
    external_providers: bool = False
    provider_pending: bool = False
    provider_historical: bool = False
    provider_pending_and_complete: bool = False
    provider_no_target: bool = False
    provider_pending_different_url: bool = False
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
    environment = os.environ.copy()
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
            "FAKE_PROVIDER_NO_TARGET": (
                "1" if options.provider_no_target else "0"
            ),
            "FAKE_PROVIDER_PENDING_DIFFERENT_URL": (
                "1" if options.provider_pending_different_url else "0"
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
    settings = options or ObserverOptions()
    bundle = settings.bundle or (tmp_path / "bundle")
    bundle.mkdir(parents=True, exist_ok=True)
    if settings.expected_checks is not None:
        (bundle / "expected-checks.txt").write_text(
            settings.expected_checks + "\n", encoding="utf-8"
        )
    started = time.monotonic()
    completed = subprocess.run(  # noqa: S603 - fixed arguments.
        [
            BASH,
            "-c",
            _preamble(settings)
            + shared_rate_limit_snippet()
            + "\n"
            + snippet_containing("gh event listen"),
        ],
        env=_environment(tmp_path, bundle, settings),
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


def test_expected_workflow_name_is_matched(tmp_path: Path) -> None:
    """A workflow name in the expected list matches its check run."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            expected_checks="CI",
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


def test_incomplete_checks_read_prevents_a_terminal_stop(tmp_path: Path) -> None:
    """An exit-1 read with no table is incomplete, not a failed-check table."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            checks_empty_fail=True,
            status_checkpoint=1,
            reconcile_timeout=2,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="terminal")
    call = _latest_call(outcome.bundle)
    assert (call / "reconcile-0.tsv").read_text() == ""
    assert (call / "confirm-1.json").is_file()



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


def test_preview_denial_does_not_create_a_rate_limit_block(tmp_path: Path) -> None:
    """A 403 naming preview enablement is not a rate limit."""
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
            allowance=1,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_external_app_provider_is_distinguished(tmp_path: Path) -> None:
    """A creator-qualified expectation is not satisfied by another app."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            expected_checks="app-b::Build",
            allowance=2,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")


def test_external_app_provider_matches_when_present(tmp_path: Path) -> None:
    """A creator-qualified expectation matches the REST app identity."""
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
    """A REST check run must be completed before it satisfies an expectation."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_pending=True,
            expected_checks="app-a::Build",
            allowance=2,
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
            allowance=2,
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
            allowance=2,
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


def test_pending_run_at_a_different_url_keeps_the_wait_open(
    tmp_path: Path,
) -> None:
    """A pending same-provider run at another URL is not ignored."""
    outcome = _run_observer(
        tmp_path,
        ObserverOptions(
            notice="Listening for events.",
            external_providers=True,
            provider_pending_different_url=True,
            expected_checks="app-a::Build",
            allowance=2,
        ),
    )

    _assert_stop(tmp_path, outcome, reason="deadline")
