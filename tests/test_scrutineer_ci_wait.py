"""Offline rehearsals for the stream-first PR CI wait.

The model under test lives in `scrutineer_ci_wait_support`; this module feeds it
recorded transcripts and holds every decision to the sentence in the
Scrutineer manifest that states it. No listener, GitHub request, or live pull
request is involved.
"""

from __future__ import annotations

import pytest

from scrutineer_ci_wait_support import (
    BUDGET_UNKNOWN,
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
    BUDGET_UNKNOWN: (
        "report every pending or missing item as incomplete"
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
        exit_budget_remaining=300,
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


_STATUS_STATE = _state(
    checks=(_check(), Check(name="legacy-status", status="in_progress")),
    commit_status_pending=True,
)

_TRANSCRIPT_CASES = (
    pytest.param(
        Transcript(
            checkpoints=(_event(_state(budget_remaining=300)),),
            exit_status=8,
            exit_state=_state(budget_remaining=300),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, CONTINUE),
        id="exit-8-checkpoint",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state(budget_remaining=0)),),
            exit_status=8,
            exit_state=_state(budget_remaining=0),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, DEADLINE),
        id="exit-8-budget-exhausted",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state()),),
            exit_status=124,
            exit_state=_state(budget_remaining=0),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, DEADLINE),
        id="outer-timeout-deadline",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state()),),
            exit_status=124,
            exit_state=_state(budget_remaining=300),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, CONTINUE),
        id="outer-timeout-checkpoint",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state(budget_remaining=10)),),
            exit_status=8,
            exit_state=_state(budget_remaining=0),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, DEADLINE),
        id="exit-budget-read-at-exit",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state()),),
            exit_status=8,
            exit_state=_state(checks=(_check(),)),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, STOP_TERMINAL),
        id="timeout-reconciliation-terminal",
    ),
    pytest.param(
        Transcript(
            initial_head="head1",
            checkpoints=(_event(_state()),),
            exit_status=8,
            exit_state=_state(head="head2"),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, SUPERSEDE),
        id="timeout-reconciliation-supersedes-head",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state()),),
            exit_status=8,
            exit_state=_state(rate_limit_seconds=900, budget_remaining=60),
        ),
        (RECONCILE, CHECKPOINT, RECONCILE, RATE_LIMITED),
        id="timeout-reconciliation-rate-limited",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state()),),
            exit_budget_remaining=0,
        ),
        (RECONCILE, DEADLINE),
        id="successful-exit-budget-exhausted",
    ),
    pytest.param(
        Transcript(
            initial_head="head1",
            checkpoints=(_event(_state(head="head2")),),
            exit_status=8,
            exit_state=_state(head="head2"),
        ),
        (RECONCILE, SUPERSEDE),
        id="changed-head-supersedes",
    ),
    pytest.param(
        Transcript(
            initial_base="main",
            checkpoints=(_event(_state(base="release")),),
            exit_status=8,
            exit_state=_state(base="release"),
        ),
        (RECONCILE, SUPERSEDE),
        id="changed-base-supersedes",
    ),
    pytest.param(
        Transcript(
            checkpoints=(
                _event(_STATUS_STATE, at_seconds=0),
                _event(_STATUS_STATE, at_seconds=1),
            ),
            exit_budget_remaining=300,
        ),
        (RECONCILE, STATUS_REFRESH, RECONCILE, CONTINUE),
        id="commit-status-interval",
    ),
    pytest.param(
        Transcript(
            checkpoints=(
                _event(_STATUS_STATE, at_seconds=0),
                _event(_STATUS_STATE, at_seconds=60),
            ),
            exit_budget_remaining=300,
        ),
        (RECONCILE, STATUS_REFRESH, RECONCILE, STATUS_REFRESH, CONTINUE),
        id="commit-status-resume",
    ),
    pytest.param(
        Transcript(
            checkpoints=(
                _event(
                    _state(checks=(_check(),), commit_status_pending=True)
                ),
            ),
            exit_budget_remaining=300,
        ),
        (RECONCILE, STATUS_REFRESH, CONTINUE),
        id="pending-commit-status-keeps-wait-open",
    ),
    pytest.param(
        Transcript(
            checkpoints=(
                _event(
                    _state(
                        commit_status_pending=True,
                        rate_limit_seconds=30,
                        budget_remaining=300,
                    ),
                    at_seconds=0,
                ),
                _event(
                    _state(
                        commit_status_pending=True,
                        budget_remaining=300,
                    ),
                    at_seconds=60,
                ),
            ),
            exit_budget_remaining=300,
        ),
        (RECONCILE, RECONCILE, STATUS_REFRESH, CONTINUE),
        id="status-refresh-waits-out-backoff",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_STATUS_STATE, at_seconds=0),),
            exit_status=8,
            exit_state=_STATUS_STATE,
            exit_at_seconds=59,
            exit_budget_remaining=300,
        ),
        (RECONCILE, STATUS_REFRESH, CHECKPOINT, RECONCILE, CONTINUE),
        id="exit-status-refresh-not-due-at-59",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_STATUS_STATE, at_seconds=0),),
            exit_status=8,
            exit_state=_STATUS_STATE,
            exit_at_seconds=60,
            exit_budget_remaining=300,
        ),
        (RECONCILE, STATUS_REFRESH, CHECKPOINT, RECONCILE, STATUS_REFRESH,
         CONTINUE),
        id="exit-status-refresh-due-at-60",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state(budget_remaining=10)),),
            exit_status=8,
            exit_budget_remaining=-1,
        ),
        (RECONCILE, CHECKPOINT, DEADLINE),
        id="negative-exit-budget-records-deadline",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state(budget_remaining=10)),),
            exit_status=8,
        ),
        (RECONCILE, CHECKPOINT, BUDGET_UNKNOWN),
        id="missing-exit-budget-is-unknown",
    ),
    pytest.param(
        Transcript(
            checkpoints=(
                _event(
                    _state(
                        commit_status_pending=True,
                        budget_remaining=300,
                        rate_limit_seconds=900,
                    )
                ),
            ),
        ),
        (RECONCILE, RATE_LIMITED),
        id="rate-limit-before-status-refresh",
    ),
    pytest.param(
        Transcript(
            checkpoints=(_event(_state()),),
            exit_status=0,
            exit_state=_state(checks=(_check(),)),
        ),
        (RECONCILE, RECONCILE, STOP_TERMINAL),
        id="successful-exit-reconciles-terminal-state",
    ),
)


@pytest.mark.parametrize(("transcript", "expected"), _TRANSCRIPT_CASES)
def test_recorded_transcript_decisions(
    transcript: Transcript,
    expected: tuple[str, ...],
) -> None:
    """Each recorded transcript produces its documented decision sequence."""
    assert decide(transcript) == expected


def test_every_observed_decision_has_a_citation() -> None:
    """Every decision in the rehearsals must cite a manifest sentence."""
    observed = {
        decision
        for case in _TRANSCRIPT_CASES
        for decision in case.values[1]
    }
    observed.update(
        decision
        for case in _TRANSCRIPT_CASES
        for decision in decide(case.values[0])
    )

    assert observed <= set(DECISION_CITATIONS), (
        f"uncited decisions: {sorted(observed - set(DECISION_CITATIONS))}"
    )


def test_changed_head_stops_when_the_new_candidate_is_terminal() -> None:
    """The new head is assessed on its own live checks."""
    transcript = Transcript(
        initial_head="head1",
        checkpoints=(_event(_state(head="head2", checks=(_check(),))),),
    )

    assert decide(transcript) == (RECONCILE, SUPERSEDE)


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
        exit_budget_remaining=300,
    )

    assert decide(transcript) == (RECONCILE, STATUS_REFRESH, CONTINUE)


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
        exit_budget_remaining=300,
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