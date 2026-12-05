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
#: `gh event listen --timeout` exited 8: an observation checkpoint.
CHECKPOINT = "checkpoint"
#: The observation budget expired without terminal evidence.
DEADLINE = "deadline"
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
    standalone_run: bool = False
    commit_status_pending: bool = False
    budget_remaining: int = 600
    rate_limit_seconds: int = 0

    @property
    def all_terminal(self) -> bool:
        """Return whether every applicable check is terminal.

        Returns
        -------
        bool
            True only when at least one check was observed and every observed
            check is completed. An empty or unknown set is not green.
        """
        return bool(self.checks) and all(check.terminal for check in self.checks)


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
        preview access, live listener output, and a PR-scoped assignment.
    """
    return (
        state.github_com
        and state.gh_version >= (2, 105, 0)
        and state.preview_enabled
        and state.live_output
        and not state.standalone_run
    )


@dataclass(frozen=True)
class Checkpoint:
    """One live read prompted by an attach notice or a stream event."""

    kind: str
    state: LiveState


@dataclass(frozen=True)
class Transcript:
    """One recorded listener call and the checkpoints observed during it."""

    checkpoints: tuple[Checkpoint, ...]
    initial_head: str = "head1"
    exit_status: int = 0
    error: str | None = None


def decide(transcript: Transcript) -> tuple[str, ...]:
    """Return the documented decisions for one recorded listener transcript.

    Parameters
    ----------
    transcript : Transcript
        The checkpoints observed during one bounded listener call, its exit
        status, and any recorded transport error.

    Returns
    -------
    tuple of str
        The documented decisions in observation order.
    """
    first = transcript.checkpoints[0].state if transcript.checkpoints else None
    if first is not None and not eligible(first):
        return (FALLBACK,)
    if first is not None and first.rate_limit_seconds > first.budget_remaining:
        return (RATE_LIMITED,)

    decisions: list[str] = []
    expected_head = transcript.initial_head
    for checkpoint in transcript.checkpoints:
        state = checkpoint.state
        decisions.append(RECONCILE)
        if state.commit_status_pending:
            decisions.append(STATUS_REFRESH)
        if state.head != expected_head:
            decisions.append(SUPERSEDE)
            expected_head = state.head
        if state.all_terminal:
            decisions.append(STOP_TERMINAL)
            return tuple(decisions)

    if transcript.error == "preview-unavailable":
        decisions.append(FALLBACK)
        return tuple(decisions)
    if transcript.error is not None:
        decisions.append(TRANSPORT_ERROR)
        return tuple(decisions)
    if transcript.exit_status == 8:
        decisions.append(CHECKPOINT)
        final_budget = (
            transcript.checkpoints[-1].state.budget_remaining
            if transcript.checkpoints
            else 0
        )
        decisions.append(DEADLINE if final_budget <= 0 else CONTINUE)
        return tuple(decisions)
    if transcript.exit_status == 124:
        decisions.append(DEADLINE)
        return tuple(decisions)
    if transcript.exit_status != 0:
        decisions.append(TRANSPORT_ERROR)
        return tuple(decisions)

    decisions.append(CONTINUE)
    return tuple(decisions)