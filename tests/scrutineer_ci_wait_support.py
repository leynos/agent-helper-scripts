"""Executable specification of the documented stream-first PR CI wait.

The scrutineer manifest and the pr-babysitting operations reference document
the transport selection and reconciliation rules in prose. This module restates
those rules as a small decision model so the rehearsal tests can feed recorded
listener transcripts through them and name each observable decision once.

It is test support, not product code and not behavioural coverage: nothing here
starts a listener, calls GitHub, or observes a real PR. `test_scrutineer_ci_wait`
pairs every decision with the manifest sentence that states it, so the model
cannot outlive the prose it interprets.
"""

from __future__ import annotations

from dataclasses import dataclass

#: One live reconciliation read, taken after an attach notice or an event.
RECONCILE = "reconcile"
#: Every applicable check is terminal, so local waiting stops.
STOP_TERMINAL = "stop-terminal"
#: One event arrived or a checkpoint expired, but other checks remain pending.
CONTINUE = "continue"
#: A listener timeout is an observation checkpoint; refresh before continuing.
CHECKPOINT = "checkpoint"
#: The assignment budget expired without terminal evidence.
DEADLINE = "deadline"
#: No exit-time budget was recorded, so expiry is not established.
BUDGET_UNKNOWN = "budget-unknown"
#: The head or base moved, so earlier eligibility is superseded.
SUPERSEDE = "supersede"
#: The stream does not apply, so bounded polling is required.
FALLBACK = "fallback"
#: A listener or API error, kept separate from check conclusions.
TRANSPORT_ERROR = "transport-error"
#: A commit status not represented in the stream needs its own refresh.
STATUS_REFRESH = "status-refresh"
#: A rate limit outlasts the remaining observation budget.
RATE_LIMITED = "rate-limited"


@dataclass(frozen=True)
class Check:
    """One applicable check on the live candidate."""

    name: str
    status: str
    conclusion: str = ""

    @property
    def terminal(self) -> bool:
        """Return whether the check has reached a terminal status.

        Returns
        -------
        bool
            True when GitHub reports the check as completed.
        """
        return self.status == "completed"


@dataclass(frozen=True)
class LiveState:
    """The live candidate state read at one reconciliation checkpoint."""

    head: str
    base: str = "main"
    checks: tuple[Check, ...] = ()
    github_com: bool = True
    gh_version: tuple[int, ...] = (2, 105, 0)
    preview_enabled: bool = True
    live_output: bool = True
    can_interrupt_listener: bool = True
    standalone_run: bool = False
    commit_status_pending: bool = False
    budget_remaining: int = 600
    rate_limit_seconds: int = 0

    @property
    def all_terminal(self) -> bool:
        """Return whether every applicable result is terminal.

        Returns
        -------
        bool
            True only when at least one check was observed, every observed
            check is completed, and no uncovered commit status is pending. An
            empty or unknown set is not green.
        """
        return (
            bool(self.checks)
            and all(check.terminal for check in self.checks)
            and not self.commit_status_pending
        )


def eligible(state: LiveState) -> bool:
    """Return whether the documented stream eligibility holds.

    Parameters
    ----------
    state : LiveState
        The live candidate state recorded before listening.

    Returns
    -------
    bool
        True for a github.com pull request, `gh` 2.105.0 or later, enabled
        preview access, live listener output the observer can interrupt, and a
        PR-scoped assignment.
    """
    return all(
        (
            state.github_com,
            state.gh_version >= (2, 105, 0),
            state.preview_enabled,
            state.live_output,
            state.can_interrupt_listener,
            not state.standalone_run,
        )
    )


@dataclass(frozen=True)
class Checkpoint:
    """One live read prompted by an attach notice or a stream event."""

    kind: str
    state: LiveState
    at_seconds: int = 0


@dataclass(frozen=True)
class Transcript:
    """One recorded listener call and the checkpoints observed during it."""

    checkpoints: tuple[Checkpoint, ...]
    initial_head: str = "head1"
    initial_base: str = "main"
    exit_status: int = 0
    exit_budget_remaining: int | None = None
    exit_state: LiveState | None = None
    exit_at_seconds: int = 0
    error: str | None = None


def _final_budget(transcript: Transcript) -> int | None:
    """Return the observation budget recorded at the listener exit.

    Parameters
    ----------
    transcript : Transcript
        One recorded listener call.

    Returns
    -------
    int or None
        The exit-time budget when recorded, otherwise None. A checkpoint's
        budget is not reused: it may be stale by the time the listener exits.
    """
    if transcript.exit_state is not None:
        return transcript.exit_state.budget_remaining
    return transcript.exit_budget_remaining


def _rate_limited(state: LiveState) -> bool:
    """Return whether a positive backoff outlasts the remaining budget.

    Parameters
    ----------
    state : LiveState
        The live state at this checkpoint.

    Returns
    -------
    bool
        True only for a positive delay that exceeds the remaining budget.
    """
    return (
        state.rate_limit_seconds > 0
        and state.rate_limit_seconds > state.budget_remaining
    )


def _status_refresh_due(
    state: LiveState,
    checkpoint: Checkpoint,
    last_refresh: int | None,
) -> bool:
    """Return whether an uncovered commit status is due a refresh.

    Parameters
    ----------
    state : LiveState
        The live state at this checkpoint.
    checkpoint : Checkpoint
        The checkpoint carrying the observation time.
    last_refresh : int or None
        Time of the last status refresh, or None when none has run.

    Returns
    -------
    bool
        True when a pending status may be read under the 60-second interval.
    """
    if not state.commit_status_pending:
        return False
    if state.rate_limit_seconds > 0:
        return False
    return last_refresh is None or checkpoint.at_seconds - last_refresh >= 60


def _candidate_changed(
    state: LiveState,
    expected_head: str,
    expected_base: str,
) -> bool:
    """Return whether the observed candidate moved from the expected one.

    Parameters
    ----------
    state : LiveState
        The live state at this checkpoint.
    expected_head : str
        Head the observation was bound to.
    expected_base : str
        Base the observation was bound to.

    Returns
    -------
    bool
        True when either the head or base differs.
    """
    return state.head != expected_head or state.base != expected_base


def _checkpoint_decisions(
    transcript: Transcript,
) -> tuple[list[str], bool, int | None]:
    """Return reconciliation decisions for each recorded checkpoint.

    Parameters
    ----------
    transcript : Transcript
        One recorded listener call.

    Returns
    -------
    tuple
        The decisions in observation order, whether the wait is terminal, and
        the time of the last status refresh.
    """
    decisions: list[str] = []
    expected_head = transcript.initial_head
    expected_base = transcript.initial_base
    last_status_refresh: int | None = None
    for checkpoint in transcript.checkpoints:
        state = checkpoint.state
        decisions.append(RECONCILE)
        if _candidate_changed(state, expected_head, expected_base):
            decisions.append(SUPERSEDE)
            return decisions, True, last_status_refresh
        if state.all_terminal:
            decisions.append(STOP_TERMINAL)
            return decisions, True, last_status_refresh
        if _rate_limited(state):
            decisions.append(RATE_LIMITED)
            return decisions, True, last_status_refresh
        if _status_refresh_due(state, checkpoint, last_status_refresh):
            decisions.append(STATUS_REFRESH)
            last_status_refresh = checkpoint.at_seconds
    return decisions, False, last_status_refresh


def _exit_reconciliation(
    transcript: Transcript,
    decisions: list[str],
    last_status_refresh: int | None,
) -> tuple[int | None, bool]:
    """Append the exit-time live read and return its budget and stop state.

    Parameters
    ----------
    transcript : Transcript
        One recorded listener call.
    decisions : list of str
        Decisions already taken.
    last_status_refresh : int or None
        Time of the last status refresh before the listener exited.

    Returns
    -------
    tuple
        The exit-time budget, or None when none was recorded, and whether
        reconciliation already recorded a stop.
    """
    exit_state = transcript.exit_state
    if exit_state is None:
        return _final_budget(transcript), False
    decisions.append(RECONCILE)
    previous = (
        transcript.checkpoints[-1].state
        if transcript.checkpoints
        else LiveState(head=transcript.initial_head, base=transcript.initial_base)
    )
    if exit_state.head != previous.head or exit_state.base != previous.base:
        decisions.append(SUPERSEDE)
        return exit_state.budget_remaining, True
    if exit_state.all_terminal:
        decisions.append(STOP_TERMINAL)
        return exit_state.budget_remaining, True
    if _rate_limited(exit_state):
        decisions.append(RATE_LIMITED)
        return exit_state.budget_remaining, True
    if _status_refresh_due(
        exit_state,
        Checkpoint("exit", exit_state, transcript.exit_at_seconds),
        last_status_refresh,
    ):
        decisions.append(STATUS_REFRESH)
    return exit_state.budget_remaining, False


def _success_exit(
    transcript: Transcript,
    decisions: list[str],
    last_status_refresh: int | None,
) -> tuple[str, ...]:
    """Reconcile the live state after a successful listener exit.

    Parameters
    ----------
    transcript : Transcript
        One recorded listener call.
    decisions : list of str
        Decisions already taken.
    last_status_refresh : int or None
        Time of the last status refresh before the listener exited.

    Returns
    -------
    tuple of str
        The complete decision sequence; a terminal live state stops instead
        of starting another bounded call.
    """
    exit_state = transcript.exit_state
    if exit_state is None:
        budget = _final_budget(transcript)
        if budget is None:
            decisions.append(BUDGET_UNKNOWN)
        else:
            decisions.append(CONTINUE if budget > 0 else DEADLINE)
        return tuple(decisions)
    decisions.append(RECONCILE)
    previous = (
        transcript.checkpoints[-1].state
        if transcript.checkpoints
        else LiveState(head=transcript.initial_head, base=transcript.initial_base)
    )
    if exit_state.head != previous.head or exit_state.base != previous.base:
        decisions.append(SUPERSEDE)
        return tuple(decisions)
    if exit_state.all_terminal:
        decisions.append(STOP_TERMINAL)
        return tuple(decisions)
    if _rate_limited(exit_state):
        decisions.append(RATE_LIMITED)
        return tuple(decisions)
    if _status_refresh_due(
        exit_state,
        Checkpoint("exit", exit_state, transcript.exit_at_seconds),
        last_status_refresh,
    ):
        decisions.append(STATUS_REFRESH)
    decisions.append(CONTINUE if exit_state.budget_remaining > 0 else DEADLINE)
    return tuple(decisions)


def _transport_decisions(
    transcript: Transcript,
    decisions: list[str],
    last_status_refresh: int | None,
) -> tuple[str, ...]:
    """Append the documented outcome for the listener's exit or error.

    Parameters
    ----------
    transcript : Transcript
        One recorded listener call.
    decisions : list of str
        Reconciliation decisions already taken.
    last_status_refresh : int or None
        Time of the last status refresh before the listener exited.

    Returns
    -------
    tuple of str
        The complete decision sequence.
    """
    if transcript.error == "preview-unavailable":
        decisions.append(FALLBACK)
        return tuple(decisions)
    if transcript.error is not None:
        decisions.append(TRANSPORT_ERROR)
        return tuple(decisions)
    if transcript.exit_status in (8, 124):
        decisions.append(CHECKPOINT)
        budget, stopped = _exit_reconciliation(
            transcript, decisions, last_status_refresh
        )
        if stopped:
            return tuple(decisions)
        if budget is None:
            decisions.append(BUDGET_UNKNOWN)
        else:
            decisions.append(CONTINUE if budget > 0 else DEADLINE)
        return tuple(decisions)
    if transcript.exit_status != 0:
        decisions.append(TRANSPORT_ERROR)
        return tuple(decisions)
    return _success_exit(transcript, decisions, last_status_refresh)


def decide(transcript: Transcript) -> tuple[str, ...]:
    """Return the documented decisions for one recorded listener transcript.

    Parameters
    ----------
    transcript : Transcript
        The checkpoints observed during one bounded listener call, its exit
        status and exit-time budget, and any recorded transport error.

    Returns
    -------
    tuple of str
        The documented decisions in observation order.
    """
    first = transcript.checkpoints[0].state if transcript.checkpoints else None
    if first is not None and not eligible(first):
        return (FALLBACK,)
    decisions, terminal, last_status_refresh = _checkpoint_decisions(transcript)
    if terminal:
        return tuple(decisions)
    return _transport_decisions(transcript, decisions, last_status_refresh)