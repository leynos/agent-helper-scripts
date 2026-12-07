"""Property tests for the documented CI-wait decision model.

The scenario tests in `test_scrutineer_ci_wait` are worked examples. These
properties check the invariants the model relies on across generated
transcripts: ineligible streams fall back, terminal or rate-limited
observations end the wait, supersession follows a candidate change, and a
transport outcome cannot manufacture a check verdict.
"""

from __future__ import annotations

import dataclasses as dc
from hypothesis import given, settings
from hypothesis import strategies as st

from scrutineer_ci_wait_support import (
    FALLBACK,
    RATE_LIMITED,
    STOP_TERMINAL,
    SUPERSEDE,
    TRANSPORT_ERROR,
    Check,
    Checkpoint,
    LiveState,
    Transcript,
    decide,
    eligible,
)

_STATUSES = st.sampled_from(["completed", "in_progress", "pending"])
_CHECKS = st.lists(
    st.builds(
        Check,
        name=st.text(max_size=8),
        status=_STATUSES,
        conclusion=st.sampled_from(["", "success", "failure"]),
    ),
    max_size=4,
).map(tuple)
_VERSIONS = st.tuples(
    st.integers(min_value=0, max_value=3),
    st.integers(min_value=0, max_value=200),
    st.integers(min_value=0, max_value=20),
)
_LIVE_STATES = st.builds(
    LiveState,
    head=st.text(max_size=8),
    base=st.text(max_size=8),
    checks=_CHECKS,
    github_com=st.booleans(),
    gh_version=_VERSIONS,
    preview_enabled=st.booleans(),
    live_output=st.booleans(),
    can_interrupt_listener=st.booleans(),
    standalone_run=st.booleans(),
    commit_status_pending=st.booleans(),
    budget_remaining=st.integers(min_value=-5, max_value=600),
    rate_limit_seconds=st.integers(min_value=0, max_value=600),
)
_CHECKPOINTS = st.builds(
    Checkpoint,
    kind=st.sampled_from(["attach", "event"]),
    state=_LIVE_STATES,
    at_seconds=st.integers(min_value=0, max_value=300),
)
_TRANSCRIPTS = st.builds(
    Transcript,
    checkpoints=st.lists(_CHECKPOINTS, max_size=4).map(tuple),
    initial_head=st.text(max_size=8),
    initial_base=st.text(max_size=8),
    exit_status=st.sampled_from([0, 1, 8, 124]),
    exit_budget_remaining=st.one_of(st.none(), st.integers(-5, 600)),
    exit_state=st.one_of(st.none(), _LIVE_STATES),
    error=st.one_of(
        st.none(),
        st.sampled_from(["preview-unavailable", "network"]),
    ),
)
#: States whose first checkpoint always selects the stream path, so properties
#: about eligible streams do not spend their example budget on early returns.
_ELIGIBLE_LIVE_STATES = st.builds(
    LiveState,
    head=st.text(max_size=8),
    base=st.text(max_size=8),
    checks=_CHECKS,
    github_com=st.just(True),
    gh_version=st.just((2, 105, 0)),
    preview_enabled=st.just(True),
    live_output=st.just(True),
    can_interrupt_listener=st.just(True),
    standalone_run=st.just(False),
    commit_status_pending=st.booleans(),
    budget_remaining=st.integers(min_value=-5, max_value=600),
    rate_limit_seconds=st.integers(min_value=0, max_value=600),
)
_ELIGIBLE_CHECKPOINTS = st.builds(
    Checkpoint,
    kind=st.sampled_from(["attach", "event"]),
    state=_ELIGIBLE_LIVE_STATES,
    at_seconds=st.integers(min_value=0, max_value=300),
)
def _anchor_initial(transcript: Transcript) -> Transcript:
    """Bind the initial candidate to the first observed checkpoint."""
    if not transcript.checkpoints:
        return transcript
    first = transcript.checkpoints[0].state
    return dc.replace(
        transcript, initial_head=first.head, initial_base=first.base
    )


_ELIGIBLE_TRANSCRIPTS = st.builds(
    Transcript,
    checkpoints=st.lists(
        _ELIGIBLE_CHECKPOINTS, min_size=1, max_size=4
    ).map(tuple),
    initial_head=st.text(max_size=8),
    initial_base=st.text(max_size=8),
    exit_status=st.sampled_from([0, 1, 8, 124]),
    exit_budget_remaining=st.one_of(st.none(), st.integers(-5, 600)),
    exit_state=st.one_of(st.none(), _LIVE_STATES),
    error=st.one_of(
        st.none(),
        st.sampled_from(["preview-unavailable", "network"]),
    ),
)


def _rate_limited(state: LiveState) -> bool:
    """Return whether a positive backoff outlasts the remaining budget."""
    return (
        state.rate_limit_seconds > 0
        and state.rate_limit_seconds > state.budget_remaining
    )


def _stopped_here(state: LiveState) -> bool:
    """Return whether this checkpoint ends the wait."""
    return state.all_terminal or _rate_limited(state)


def _changed_before_stop(transcript: Transcript) -> bool:
    """Return whether a candidate change precedes any terminal or rate stop."""
    expected_head = transcript.initial_head
    expected_base = transcript.initial_base
    for checkpoint in transcript.checkpoints:
        state = checkpoint.state
        if (state.head, state.base) != (expected_head, expected_base):
            return True
        if _stopped_here(state):
            return False
        expected_head, expected_base = state.head, state.base
    if (
        transcript.error is None
        and transcript.exit_status in (0, 8, 124)
        and transcript.exit_state is not None
    ):
        return (transcript.exit_state.head, transcript.exit_state.base) != (
            expected_head,
            expected_base,
        )
    return False


@settings(max_examples=100, deadline=None)
@given(transcript=_TRANSCRIPTS)
def test_ineligible_streams_fall_back(transcript: Transcript) -> None:
    """An ineligible first checkpoint selects only the polling fallback."""
    if transcript.checkpoints and not eligible(transcript.checkpoints[0].state):
        assert decide(transcript) == (FALLBACK,)


@settings(max_examples=100, deadline=None)
@given(transcript=_ELIGIBLE_TRANSCRIPTS)
def test_terminal_observation_ends_the_wait(transcript: Transcript) -> None:
    """The first terminal or changed checkpoint decides the final outcome."""
    expected_head = transcript.initial_head
    expected_base = transcript.initial_base
    for checkpoint in transcript.checkpoints:
        state = checkpoint.state
        if (state.head, state.base) != (expected_head, expected_base):
            assert decide(transcript)[-1] == SUPERSEDE
            return
        if state.all_terminal:
            assert decide(transcript)[-1] == STOP_TERMINAL
            return
        if _rate_limited(state):
            return
        expected_head, expected_base = state.head, state.base


@settings(max_examples=100, deadline=None)
@given(transcript=_ELIGIBLE_TRANSCRIPTS)
def test_rate_limit_ends_the_wait(transcript: Transcript) -> None:
    """The first over-budget backoff makes RATE_LIMITED the final decision."""
    expected_head = transcript.initial_head
    expected_base = transcript.initial_base
    for checkpoint in transcript.checkpoints:
        state = checkpoint.state
        if (state.head, state.base) != (expected_head, expected_base):
            return
        if state.all_terminal:
            return
        if _rate_limited(state):
            assert decide(transcript)[-1] == RATE_LIMITED
            return
        expected_head, expected_base = state.head, state.base


@settings(max_examples=100, deadline=None)
@given(transcript=_ELIGIBLE_TRANSCRIPTS)
def test_supersession_follows_a_candidate_change(transcript: Transcript) -> None:
    """SUPERSEDE appears exactly when a live candidate change is observed."""
    decisions = decide(transcript)
    assert (SUPERSEDE in decisions) == _changed_before_stop(transcript)


@settings(max_examples=100, deadline=None)
@given(transcript=_TRANSCRIPTS)
def test_transport_outcome_does_not_manufacture_a_verdict(
    transcript: Transcript,
) -> None:
    """A normal or preview-limited outcome cannot be a transport error."""
    decisions = decide(transcript)
    if transcript.error == "preview-unavailable":
        assert TRANSPORT_ERROR not in decisions
    if transcript.error is None and transcript.exit_status in (0, 8, 124):
        assert TRANSPORT_ERROR not in decisions