#!/usr/bin/env python3
"""Confirmation reconciliation and state policy for the review index.

The policy compares published and supplied confirmation evidence and returns
structured :class:`review_index_types.Conflict` records.
"""

from __future__ import annotations

from dataclasses import dataclass

from review_index_states import confirmation_state_text
from review_index_types import (
    CONFIRMED,
    CONFLICTED,
    PENDING,
    STALE,
    UNAVAILABLE,
    Candidate,
    ConfirmationPair,
    Conflict,
    Finding,
    is_response_url,
)


def _bound(finding: Finding) -> bool:
    """Return whether a finding carries a supported response and candidate."""
    return (
        finding.confirmed_candidate is not None
        and is_response_url(finding.confirmation)
    )


@dataclass(frozen=True)
class ConfirmationMerge:
    """The confirmation evidence one matched finding retains through a merge."""

    conflicts: tuple[Conflict, ...]
    supplied_confirmation: str
    supplied_candidate: Candidate | None
    aux_confirmation: str
    aux_candidate: Candidate | None
    confirmations: tuple[ConfirmationPair, ...]


def _pairs_differ(row: Finding, finding: Finding) -> bool:
    """Return whether two findings carry different bound confirmations."""
    return (
        row.confirmation != finding.confirmation
        or row.confirmed_candidate != finding.confirmed_candidate
    )


def unavailable_conflict(
    row: Finding, finding: Finding
) -> tuple[Conflict, ...]:
    """Report supplied confirmation evidence a published row cannot confirm."""
    if row.confirmation != UNAVAILABLE:
        return ()
    if _bound(finding):
        return (
            Conflict(
                finding,
                "unavailable",
                supplied=finding.confirmation,
                supplied_candidate=finding.confirmed_candidate,
            ),
        )
    records: list[Conflict] = []
    seen: set[tuple[str, Candidate | None]] = set()
    if is_response_url(finding.confirmation):
        supplied = (finding.confirmation, None)
        seen.add(supplied)
        records.append(
            Conflict(
                finding,
                "unavailable-aux",
                supplied=supplied[0],
                supplied_candidate=supplied[1],
            )
        )
    if finding.github_confirmed_candidate is not None:
        supplied = (
            finding.github_confirmation,
            finding.github_confirmed_candidate,
        )
        seen.add(supplied)
        records.append(
            Conflict(
                finding,
                "unavailable-aux",
                supplied=supplied[0],
                supplied_candidate=supplied[1],
            )
        )
    elif (
        finding.github_confirmation
        and is_response_url(finding.github_confirmation)
    ):
        supplied = (finding.github_confirmation, None)
        seen.add(supplied)
        records.append(
            Conflict(
                finding,
                "unavailable-aux",
                supplied=supplied[0],
                supplied_candidate=None,
            )
        )
    for retained in finding.github_confirmations:
        key = (retained.url, retained.candidate)
        if key in seen:
            continue
        seen.add(key)
        records.append(
            Conflict(
                finding,
                "unavailable-aux",
                supplied=retained.url,
                supplied_candidate=retained.candidate,
            )
        )
    return tuple(records)


def differing_conflict(row: Finding, finding: Finding) -> tuple[Conflict, ...]:
    """Report a supplied response that differs from the published pair."""
    if not _bound(row):
        return ()
    if _bound(finding):
        if not _pairs_differ(row, finding):
            return ()
    elif not is_response_url(finding.confirmation):
        return ()
    return (
        Conflict(
            finding,
            "differing",
            supplied=finding.confirmation,
            supplied_candidate=finding.confirmed_candidate,
            published=row.confirmation,
            published_candidate=row.confirmed_candidate,
        ),
    )


def supplied_pair(
    row: Finding, finding: Finding
) -> tuple[str, Candidate | None]:
    """Return the supplied confirmation pair a merge must retain, if any."""
    if _bound(finding) and _pairs_differ(row, finding):
        return finding.confirmation, finding.confirmed_candidate
    if not _bound(finding) and finding.confirmation.startswith("http"):
        return finding.confirmation, None
    return "", None


def competing_supplied_conflict(
    finding: Finding,
    supplied_confirmation: str,
    supplied_candidate: Candidate | None,
) -> tuple[Conflict, ...]:
    """Report retained confirmation pairs that compete with each other."""
    pairs: list[ConfirmationPair] = []
    if supplied_confirmation:
        pairs.append(ConfirmationPair(supplied_confirmation, supplied_candidate))
    if (
        finding.github_confirmation
        and is_response_url(finding.github_confirmation)
    ):
        pairs.append(
            ConfirmationPair(
                finding.github_confirmation,
                finding.github_confirmed_candidate,
            )
        )
    pairs.extend(finding.github_confirmations)
    distinct = tuple(dict.fromkeys(pairs))
    if len(distinct) < 2:
        return ()
    first = distinct[0]
    return tuple(
        Conflict(
            finding,
            "competing-supplied",
            supplied=pair.url,
            supplied_candidate=pair.candidate,
            other=first.url,
            other_candidate=first.candidate,
        )
        for pair in distinct[1:]
    )


def retained_aux_conflict(
    row: Finding, finding: Finding, supplied_confirmation: str
) -> tuple[Conflict, ...]:
    """Report retained pairs the published row does not confirm."""
    if not _bound(row):
        return ()
    pairs: list[ConfirmationPair] = list(finding.github_confirmations)
    if (
        not supplied_confirmation
        and finding.github_confirmation
        and is_response_url(finding.github_confirmation)
    ):
        pairs.insert(
            0,
            ConfirmationPair(
                finding.github_confirmation,
                finding.github_confirmed_candidate,
            ),
        )
    records: list[Conflict] = []
    seen: set[tuple[str, Candidate | None]] = set()
    for pair in pairs:
        key = (pair.url, pair.candidate)
        if key in seen:
            continue
        seen.add(key)
        if (
            pair.url == row.confirmation
            and pair.candidate == row.confirmed_candidate
        ):
            continue
        records.append(
            Conflict(
                finding,
                "retained-aux",
                supplied=pair.url,
                supplied_candidate=pair.candidate,
                published=row.confirmation,
                published_candidate=row.confirmed_candidate,
            )
        )
    return tuple(records)


def retained_confirmations(
    finding: Finding,
    supplied_confirmation: str,
    supplied_candidate: Candidate | None,
) -> tuple[ConfirmationPair, ...]:
    """Return every supplied confirmation pair the merge must not lose."""
    observed = list(finding.github_confirmations)
    if supplied_confirmation:
        observed.append(ConfirmationPair(supplied_confirmation, supplied_candidate))
    if (
        finding.github_confirmation
        and is_response_url(finding.github_confirmation)
    ):
        observed.append(
            ConfirmationPair(
                finding.github_confirmation,
                finding.github_confirmed_candidate,
            )
        )
    return tuple(dict.fromkeys(observed))


def merge_confirmation(row: Finding, finding: Finding) -> ConfirmationMerge:
    """Reconcile one supplied finding's confirmation with its published row."""
    supplied_confirmation, supplied_candidate = supplied_pair(row, finding)
    conflicts = (
        *unavailable_conflict(row, finding),
        *differing_conflict(row, finding),
        *competing_supplied_conflict(
            finding, supplied_confirmation, supplied_candidate
        ),
        *retained_aux_conflict(row, finding, supplied_confirmation),
    )
    if supplied_confirmation:
        aux_confirmation = supplied_confirmation
        aux_candidate = supplied_candidate
    elif finding.github_confirmation:
        aux_confirmation = finding.github_confirmation
        aux_candidate = finding.github_confirmed_candidate
    else:
        aux_confirmation = ""
        aux_candidate = None
    return ConfirmationMerge(
        conflicts=conflicts,
        supplied_confirmation=supplied_confirmation,
        supplied_candidate=supplied_candidate,
        aux_confirmation=aux_confirmation,
        aux_candidate=aux_candidate,
        confirmations=retained_confirmations(
            finding, supplied_confirmation, supplied_candidate
        ),
    )


def retained_confirmation_differs(finding: Finding) -> bool:
    """Return whether retained evidence names a pair the row does not carry."""
    scalar_is_state = (
        confirmation_state_text(finding.github_confirmation) is not None
    )
    if (
        not scalar_is_state
        and (finding.github_confirmation or finding.github_confirmed_candidate)
    ) and (
        finding.github_confirmation != finding.confirmation
        or finding.github_confirmed_candidate != finding.confirmed_candidate
    ):
        return True
    return any(
        pair.url != finding.confirmation
        or pair.candidate != finding.confirmed_candidate
        for pair in finding.github_confirmations
    )


def confirmation_state(finding: Finding, candidate: Candidate) -> str:
    """Return the confirmation state for the candidate being assessed.

    Parameters
    ----------
    finding : Finding
        The finding whose confirmation is being read.
    candidate : Candidate
        Base and head under assessment. A retarget changes the base and
        therefore invalidates a confirmation that covered the older pair.

    Returns
    -------
    str
        ``confirmed`` only for the candidate pair the confirmation covered;
        ``stale`` when it covered another pair; otherwise the recorded
        ``pending`` or ``unavailable`` state, or ``conflicted`` when retained
        evidence disagrees with what the row records.
    """
    if finding.conflicted or finding.missing_index_row:
        return CONFLICTED
    state = confirmation_state_text(finding.confirmation)
    if state == PENDING:
        return PENDING
    if retained_confirmation_differs(finding):
        return CONFLICTED
    if state is not None:
        return state
    if not is_response_url(finding.confirmation):
        return UNAVAILABLE
    if finding.confirmed_candidate is None:
        return UNAVAILABLE
    if finding.confirmed_candidate == candidate:
        return CONFIRMED
    return STALE
