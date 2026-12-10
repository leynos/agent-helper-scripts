"""Property checks for the published stream-wait decision logic.

Each property executes the Scrutineer stream snippet verbatim from
`agents/subagents.yml` against the streaming fake `gh`. The generated inputs
vary the rollup, the expected-check set, candidate movement, transport
failures, and the shared gate state, so the assertions test the shipped
procedure rather than a separate model.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from scrutineer_actions_support import MISSING_PREREQUISITES
from test_scrutineer_stream_observer import ObserverOptions, _run_observer

pytestmark = pytest.mark.skipif(
    bool(MISSING_PREREQUISITES),
    reason=f"{', '.join(MISSING_PREREQUISITES)} are required for these tests",
)

SETTINGS = settings(
    max_examples=6,
    deadline=None,
    suppress_health_check=[
        HealthCheck.function_scoped_fixture,
        HealthCheck.too_slow,
    ],
)


def _terminal_check(name: str = "alpha") -> dict[str, object]:
    """Return a completed check run for the named check."""
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "workflowName": "CI",
    }


def _pending_check(name: str = "alpha") -> dict[str, object]:
    """Return an in-progress check run for the named check."""
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": "IN_PROGRESS",
        "conclusion": "",
        "workflowName": "CI",
    }


def _case(
    tmp_path: Path,
) -> tuple[Path, Path]:
    """Create an isolated fake directory and bundle for one example."""
    case = tmp_path / f"case-{uuid.uuid4().hex}"
    case.mkdir()
    bundle = case / "bundle"
    bundle.mkdir()
    return case, bundle


def _rollup_file(case: Path, entries: list[dict[str, object]]) -> Path:
    """Write a generated rollup and return its path."""
    path = case / "rollup.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _stop_reason(bundle: Path) -> str:
    """Return the recorded stop reason for the latest stream call."""
    call = Path((bundle / "stream-latest").read_text(encoding="utf-8").strip())
    return (call / "event-stream.exit").read_text(encoding="utf-8").split()[0]


def _expected(bundle: Path, names: tuple[str, ...]) -> None:
    """Bind the expected-check file, including an empty set."""
    if names:
        (bundle / "expected-checks.txt").write_text(
            "\n".join(names) + "\n", encoding="utf-8"
        )


@given(
    pending=st.booleans(),
    expected=st.sampled_from([(), ("alpha",), ("beta",), ("alpha", "beta")]),
)
@SETTINGS
def test_terminal_requires_every_expected_check_and_no_pending_entry(
    tmp_path: Path,
    pending: bool,
    expected: tuple[str, ...],
) -> None:
    """A terminal stop needs a refreshed terminal rollup and every name."""
    case, bundle = _case(tmp_path)
    entries: list[dict[str, object]] = [_terminal_check()]
    if pending:
        entries.append(_pending_check("beta"))
    _expected(bundle, expected)
    options = ObserverOptions(
        notice="Listening for events.",
        allowance=4,
        bundle=bundle,
        rollup_file=_rollup_file(case, entries),
    )

    outcome = _run_observer(case, options)

    should_terminal = not pending and all(name == "alpha" for name in expected)
    assert outcome.completed.returncode == 0, outcome.completed.stderr
    stop = _stop_reason(bundle)
    if should_terminal:
        assert stop == "terminal", (pending, expected, stop)
    else:
        assert stop != "terminal", (pending, expected, stop)


@given(head_change=st.booleans(), base_change=st.booleans())
@SETTINGS
def test_candidate_movement_is_superseded_never_terminal(
    tmp_path: Path,
    head_change: bool,
    base_change: bool,
) -> None:
    """A moved head or base records superseded instead of a verdict."""
    case, bundle = _case(tmp_path)
    options = ObserverOptions(
        notice="Listening for events.",
        allowance=4,
        bundle=bundle,
        head_change=head_change,
        base_change=base_change,
        rollup_file=_rollup_file(case, [_terminal_check()]),
    )

    outcome = _run_observer(case, options)

    assert outcome.completed.returncode == 0, outcome.completed.stderr
    stop = _stop_reason(bundle)
    if head_change or base_change:
        assert stop == "superseded", (head_change, base_change, stop)
    else:
        assert stop == "terminal", (head_change, base_change, stop)


@given(expected=st.sampled_from([(), ("alpha",), ("beta",)]))
@SETTINGS
def test_a_pending_entry_never_produces_terminal(
    tmp_path: Path,
    expected: tuple[str, ...],
) -> None:
    """Any non-completed rollup entry keeps the wait open."""
    case, bundle = _case(tmp_path)
    _expected(bundle, expected)
    options = ObserverOptions(
        notice="Listening for events.",
        allowance=2,
        bundle=bundle,
        rollup_file=_rollup_file(
            case, [_terminal_check(), _pending_check("alpha")]
        ),
    )

    outcome = _run_observer(case, options)

    assert outcome.completed.returncode == 0, outcome.completed.stderr
    assert _stop_reason(bundle) != "terminal", expected


@given(
    failure=st.sampled_from(
        ("view_fail", "view_rate_limit", "url_fail", "preview_denied")
    )
)
@SETTINGS
def test_failed_reads_never_produce_a_verdict(
    tmp_path: Path,
    failure: str,
) -> None:
    """A failed or denied read records incomplete evidence, not a verdict."""
    case, bundle = _case(tmp_path)
    expected_stop = {
        "view_fail": "observation-error",
        "view_rate_limit": "observation-error",
        "url_fail": "pr-url-unavailable",
        "preview_denied": "none",
    }[failure]
    options = ObserverOptions(
        notice="Listening for events.",
        allowance=4,
        bundle=bundle,
        **{failure: True},
    )

    outcome = _run_observer(case, options)

    invocations = (case / "invocations.log").read_text()
    if failure == "url_fail":
        assert "pr view" in invocations and "--jq .url" in invocations
    elif failure == "preview_denied":
        assert "event listen" in invocations
    else:
        assert "pr view" in invocations
    assert outcome.completed.returncode == 0, outcome.completed.stderr
    stop = _stop_reason(bundle)
    assert stop == expected_stop, (failure, stop)
    assert stop not in {"terminal", "superseded"}, (failure, stop)


@given(blocked=st.booleans())
@SETTINGS
def test_an_active_gate_makes_no_github_request(
    tmp_path: Path,
    blocked: bool,
) -> None:
    """A blocked or backed-off assignment starts no listener or read."""
    case, bundle = _case(tmp_path)
    if blocked:
        (bundle / "status-check.blocked").touch()
    else:
        (bundle / "status-check.backoff").write_text(
            str(int(time.time()) + 600), encoding="utf-8"
        )
    options = ObserverOptions(
        notice="Listening for events.",
        allowance=2,
        bundle=bundle,
    )

    outcome = _run_observer(case, options)

    assert outcome.completed.returncode == 0, outcome.completed.stderr
    assert _stop_reason(bundle) == "backoff", blocked
    assert not (case / "invocations.log").exists(), (
        "an active shared gate must suppress every gh request"
    )