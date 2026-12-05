"""Offline rehearsals for the stream-first PR CI wait.

The model under test lives in `scrutineer_ci_wait_support`; this module feeds it
recorded transcripts and holds every decision to the sentence in the
Scrutineer manifest that states it. No listener, GitHub request, or live pull
request is involved.
"""

from __future__ import annotations

import pytest

from scrutineer_ci_wait_support import (
    CHECKPOINT,
    CONTINUE,
    DEADLINE,
    FALLBACK,
    RATE_LIMITED,
    RECONCILE,
    STATUS_REFRESH,
    STOP_TERMINAL,
    SUPERSEDE,
    TRANSPORT_ERROR,
    Check,
    Checkpoint,
    LiveState,
    Transcript,
    decide,
)
from subagent_manifest import load_subagent_entry

MANIFEST_INSTRUCTIONS = str(load_subagent_entry("scrutineer")["instructions"])

#: The manifest sentence that grounds each decision the model can return.
DECISION_CITATIONS = {
    RECONCILE: "Read the live PR head and the complete applicable check set",
    STOP_TERMINAL: (
        "Stop waiting immediately when every applicable check is already "
        "terminal."
    ),
    CONTINUE: (
        "start another bounded call while work remains pending and budget "
        "remains"
    ),
    CHECKPOINT: "Treat exit status `8` as an observation checkpoint",
    SUPERSEDE: (
        "On a changed head or base, retain the earlier evidence as superseded"
    ),
    DEADLINE: (
        "An outer `timeout` status `124` is the assignment deadline when the "
        "chosen bound was the remaining assignment budget"
    ),
    FALLBACK: "Otherwise use the bounded polling fallback below",
    TRANSPORT_ERROR: (
        "Treat any other listener or API error as a transport failure, not a "
        "check verdict."
    ),
    STATUS_REFRESH: (
        "read uncovered commit statuses no more often than every 60 seconds "
        "while pending"
    ),
    RATE_LIMITED: "record incomplete evidence rather than a pass",
}


def _normalize(text: str) -> str:
    """Collapse prose wrapping before checking a contract phrase.

    Parameters
    ----------
    text : str
        Document or phrase to normalize.

    Returns
    -------
    str
        The text with every run of whitespace reduced to one space.
    """
    return " ".join(text.split())


def _check(status: str = "completed", name: str = "CI") -> Check:
    """Return one applicable check in the requested state.

    Parameters
    ----------
    status : str, optional
        GitHub status for the check.
    name : str, optional
        Check name used to distinguish multiple suites.

    Returns
    -------
    Check
        The constructed check.
    """
    conclusion = "success" if status == "completed" else ""
    return Check(name=name, status=status, conclusion=conclusion)


def _state(
    *,
    head: str = "head1",
    checks: tuple[Check, ...] | None = None,
    **overrides: object,
) -> LiveState:
    """Return a live candidate state with selected facts overridden.

    Parameters
    ----------
    head : str, optional
        Current pull-request head.
    checks : tuple of Check, optional
        Applicable checks; defaults to one pending suite.
    **overrides : object
        Additional `LiveState` fields to override.

    Returns
    -------
    LiveState
        The assembled live state.
    """
    return LiveState(
        head=head,
        checks=(_check("in_progress"),) if checks is None else checks,
        **overrides,
    )


def _attach(state: LiveState, *, at_seconds: int = 0) -> Checkpoint:
    """Return an attach-notice checkpoint for one live state."""
    return Checkpoint(kind="attach", state=state, at_seconds=at_seconds)


def _event(state: LiveState, *, at_seconds: int = 0) -> Checkpoint:
    """Return a stream-event checkpoint for one live state."""
    return Checkpoint(kind="event", state=state, at_seconds=at_seconds)


def test_every_decision_cites_a_manifest_sentence() -> None:
    """No rehearsal decision may outlive the manifest rule that grounds it."""
    stated = _normalize(MANIFEST_INSTRUCTIONS)
    for decision, citation in DECISION_CITATIONS.items():
        assert _normalize(citation) in stated, (
            f"the {decision!r} decision must stay grounded in Scrutineer's "
            f"instructions: {citation!r}"
        )


def test_terminal_checks_stop_immediately_after_attach() -> None:
    """Checks already done at attach must stop the wait, even on a timeout."""
    transcript = Transcript(
        checkpoints=(_attach(_state(checks=(_check(),))),),
        exit_status=8,
    )

    assert decide(transcript) == (RECONCILE, STOP_TERMINAL)


def test_one_successful_suite_leaves_other_pending_checks_pending() -> None:
    """One completion event is a prompt to refresh, not an all-green verdict."""
    pending = _check("in_progress", "Lint")
    transcript = Transcript(
        checkpoints=(
            _attach(_state(checks=(pending,))),
            _event(_state(checks=(pending, _check()))),
        ),
    )

    assert decide(transcript) == (RECONCILE, RECONCILE, CONTINUE)


def test_reconnect_catches_a_completion_missed_while_disconnected() -> None:
    """A reattach notice triggers the live read that recovers a missed event."""
    transcript = Transcript(
        checkpoints=(
            _attach(_state()),
            _attach(_state(checks=(_check(),))),
        ),
    )

    assert decide(transcript) == (RECONCILE, RECONCILE, STOP_TERMINAL)


def test_exit_8_is_a_checkpoint_not_a_failure() -> None:
    """A listener timeout refreshes live state and continues while pending."""
    transcript = Transcript(
        checkpoints=(_event(_state(budget_remaining=300)),),
        exit_status=8,
        exit_state=_state(budget_remaining=300),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        CONTINUE,
    )


def test_exit_8_after_budget_exhaustion_is_incomplete() -> None:
    """The same timeout becomes a deadline when no observation budget remains."""
    transcript = Transcript(
        checkpoints=(_event(_state(budget_remaining=0)),),
        exit_status=8,
        exit_state=_state(budget_remaining=0),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        DEADLINE,
    )


def test_outer_timeout_is_the_observation_deadline() -> None:
    """An outer `timeout` status 124 stops local observation."""
    transcript = Transcript(
        checkpoints=(_event(_state()),),
        exit_status=124,
        exit_state=_state(budget_remaining=0),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        DEADLINE,
    )


def test_outer_timeout_with_budget_remaining_is_a_checkpoint() -> None:
    """A per-call bound that expires first leaves the assignment running."""
    transcript = Transcript(
        checkpoints=(_event(_state()),),
        exit_status=124,
        exit_state=_state(budget_remaining=300),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        CONTINUE,
    )


def test_exit_budget_is_read_after_the_listener_exits() -> None:
    """A stale in-call budget cannot mask an exhausted exit-time budget."""
    transcript = Transcript(
        checkpoints=(_event(_state(budget_remaining=10)),),
        exit_status=8,
        exit_state=_state(budget_remaining=0),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        DEADLINE,
    )


def test_timeout_reconciliation_stops_when_checks_are_terminal() -> None:
    """The exit-time read can stop the wait even after a timeout."""
    transcript = Transcript(
        checkpoints=(_event(_state()),),
        exit_status=8,
        exit_state=_state(checks=(_check(),)),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        STOP_TERMINAL,
    )


def test_timeout_reconciliation_supersedes_a_moved_head() -> None:
    """The exit-time read reassesses a head that moved during the wait."""
    transcript = Transcript(
        initial_head="head1",
        checkpoints=(_event(_state()),),
        exit_status=8,
        exit_state=_state(head="head2"),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        SUPERSEDE,
        CONTINUE,
    )


def test_timeout_reconciliation_applies_rate_limit() -> None:
    """The exit-time read also checks whether the backoff fits the budget."""
    transcript = Transcript(
        checkpoints=(_event(_state()),),
        exit_status=8,
        exit_state=_state(rate_limit_seconds=900, budget_remaining=60),
    )

    assert decide(transcript) == (
        RECONCILE,
        CHECKPOINT,
        RECONCILE,
        RATE_LIMITED,
    )


def test_successful_exit_with_an_exhausted_budget_is_incomplete() -> None:
    """An event that leaves no budget and pending checks is not a pass."""
    transcript = Transcript(
        checkpoints=(_event(_state()),),
        exit_budget_remaining=0,
    )

    assert decide(transcript) == (RECONCILE, DEADLINE)


def test_changed_head_supersedes_old_evidence_and_reassesses() -> None:
    """A moved head discards the old candidate's eligibility."""
    transcript = Transcript(
        initial_head="head1",
        checkpoints=(_event(_state(head="head2")),),
        exit_status=8,
        exit_state=_state(head="head2"),
    )

    assert decide(transcript) == (
        RECONCILE,
        SUPERSEDE,
        CHECKPOINT,
        RECONCILE,
        CONTINUE,
    )


def test_changed_head_stops_when_the_new_candidate_is_terminal() -> None:
    """The new head is assessed on its own live checks."""
    transcript = Transcript(
        initial_head="head1",
        checkpoints=(_event(_state(head="head2", checks=(_check(),))),),
    )

    assert decide(transcript) == (RECONCILE, SUPERSEDE, STOP_TERMINAL)


def test_changed_base_supersedes_old_evidence() -> None:
    """A retarget discards the old candidate's eligibility as well."""
    transcript = Transcript(
        initial_base="main",
        checkpoints=(_event(_state(base="release")),),
        exit_status=8,
        exit_state=_state(base="release"),
    )

    assert decide(transcript) == (
        RECONCILE,
        SUPERSEDE,
        CHECKPOINT,
        RECONCILE,
        CONTINUE,
    )


@pytest.mark.parametrize(
    "state",
    [
        _state(gh_version=(2, 104, 0)),
        _state(github_com=False),
        _state(preview_enabled=False),
        _state(live_output=False),
        _state(can_interrupt_listener=False),
        _state(standalone_run=True),
    ],
    ids=[
        "older-cli",
        "non-github-host",
        "preview-unavailable",
        "no-live-output",
        "listener-not-interruptible",
        "standalone-actions-run",
    ],
)
def test_ineligible_streams_use_the_bounded_fallback(state: LiveState) -> None:
    """Every documented ineligibility selects polling rather than waiting."""
    transcript = Transcript(checkpoints=(_attach(state),))

    assert decide(transcript) == (FALLBACK,)


def test_commit_status_not_in_the_stream_gets_a_bounded_refresh() -> None:
    """An uncovered commit status keeps its own refresh checkpoint."""
    status = Check(name="legacy-status", status="in_progress")
    transcript = Transcript(
        checkpoints=(
            _event(
                _state(
                    checks=(_check(), status),
                    commit_status_pending=True,
                )
            ),
        ),
    )

    assert decide(transcript) == (RECONCILE, STATUS_REFRESH, CONTINUE)


def test_commit_status_refresh_is_rate_limited_to_each_minute() -> None:
    """Two pending reads one second apart produce only one status refresh."""
    status = Check(name="legacy-status", status="in_progress")
    state = _state(checks=(_check(), status), commit_status_pending=True)
    transcript = Transcript(
        checkpoints=(
            _event(state, at_seconds=0),
            _event(state, at_seconds=1),
        ),
    )

    assert decide(transcript) == (
        RECONCILE,
        STATUS_REFRESH,
        RECONCILE,
        CONTINUE,
    )


def test_commit_status_refresh_resumes_after_sixty_seconds() -> None:
    """A pending status is refreshed again once the interval has elapsed."""
    status = Check(name="legacy-status", status="in_progress")
    state = _state(checks=(_check(), status), commit_status_pending=True)
    transcript = Transcript(
        checkpoints=(
            _event(state, at_seconds=0),
            _event(state, at_seconds=60),
        ),
    )

    assert decide(transcript) == (
        RECONCILE,
        STATUS_REFRESH,
        RECONCILE,
        STATUS_REFRESH,
        CONTINUE,
    )


def test_rate_limit_longer_than_the_budget_is_incomplete() -> None:
    """A backoff that cannot fit in the budget records incomplete evidence."""
    transcript = Transcript(
        checkpoints=(
            _attach(_state(rate_limit_seconds=900, budget_remaining=300)),
        ),
    )

    assert decide(transcript) == (RECONCILE, RATE_LIMITED)


def test_rate_limit_on_a_later_checkpoint_is_incomplete() -> None:
    """A backoff first observed at a later read still stops the wait."""
    transcript = Transcript(
        checkpoints=(
            _attach(_state()),
            _event(_state(rate_limit_seconds=900, budget_remaining=60)),
        ),
    )

    assert decide(transcript) == (RECONCILE, RECONCILE, RATE_LIMITED)


def test_preview_denial_falls_back_without_retrying() -> None:
    """A recorded 403 selects the fallback and never retries the stream."""
    transcript = Transcript(
        checkpoints=(_attach(_state()),),
        error="preview-unavailable",
    )

    assert decide(transcript) == (RECONCILE, FALLBACK)


def test_transport_failure_is_not_a_check_verdict() -> None:
    """An API error is transport evidence, not a check conclusion."""
    transcript = Transcript(checkpoints=(_event(_state()),), exit_status=1)

    assert decide(transcript) == (RECONCILE, TRANSPORT_ERROR)


def test_empty_check_set_is_not_terminal() -> None:
    """Missing or unknown checks cannot be reported as an all-green wait."""
    transcript = Transcript(
        checkpoints=(_event(_state(checks=())),),
        exit_status=8,
    )

    assert decide(transcript) == (RECONCILE, CHECKPOINT, CONTINUE)


def test_preview_eligibility_flag_is_load_bearing() -> None:
    """The rehearsal distinguishes eligible from ineligible on preview alone."""
    terminal = _state(checks=(_check(),))
    enabled = Transcript(checkpoints=(_attach(terminal),), exit_status=8)
    disabled = Transcript(
        checkpoints=(_attach(_state(checks=(_check(),), preview_enabled=False)),),
        exit_status=8,
    )

    assert decide(enabled) == (RECONCILE, STOP_TERMINAL)
    assert decide(disabled) == (FALLBACK,)