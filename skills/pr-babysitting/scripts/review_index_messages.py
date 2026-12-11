#!/usr/bin/env python3
"""Render structured review-index conflicts as ledger messages.

The module turns :class:`review_index_types.Conflict` records into the text
lines carried by a ledger. It is called by :mod:`review_index_payloads` when
rendering command output and by the conflict-message tests; it performs no
parsing or reconciliation.
"""

from __future__ import annotations

from review_index_types import Candidate, Conflict, Finding


def candidate_text(candidate: Candidate | None) -> str:
    """Return a readable candidate suffix for a conflict message."""
    if candidate is None:
        return "without a candidate"
    return f"for {candidate.base}..{candidate.head}"


def finding_conflict(finding: Finding, detail: str) -> str:
    """Return one conflict message prefixed with the finding's identity."""
    return f"{finding.source} {finding.label}: {detail}"


_CONFIRMATION_KINDS = frozenset(
    {
        "unavailable",
        "unavailable-aux",
        "differing",
        "competing-supplied",
        "retained-aux",
    }
)


def format_conflict(conflict: Conflict) -> str:
    """Render one structured conflict as the ledger's message."""
    if conflict.kind in _CONFIRMATION_KINDS:
        detail = confirmation_detail(conflict)
    else:
        detail = metadata_detail(conflict)
    return finding_conflict(conflict.finding, detail)


def confirmation_detail(conflict: Conflict) -> str:
    """Render the detail for a confirmation conflict."""
    match conflict.kind:
        case "unavailable":
            return (
                f"published confirmation unavailable but supplied"
                f" {conflict.supplied}"
                f" {candidate_text(conflict.supplied_candidate)}"
            )
        case "unavailable-aux":
            return (
                f"published confirmation unavailable but supplied auxiliary"
                f" {conflict.supplied or 'none'}"
                f" {candidate_text(conflict.supplied_candidate)}"
            )
        case "differing":
            return (
                f"supplied confirmation {conflict.supplied}"
                f" {candidate_text(conflict.supplied_candidate)} differs from"
                f" published {conflict.published}"
                f" {candidate_text(conflict.published_candidate)}"
            )
        case "competing-supplied":
            return (
                f"competing supplied confirmations {conflict.supplied}"
                f" {candidate_text(conflict.supplied_candidate)} and"
                f" {conflict.other}"
                f" {candidate_text(conflict.other_candidate)}"
            )
        case "retained-aux":
            return (
                f"retained auxiliary confirmation {conflict.supplied}"
                f" {candidate_text(conflict.supplied_candidate)}"
                f" differs from published {conflict.published}"
                f" {candidate_text(conflict.published_candidate)}"
            )
        case _:
            raise ValueError(f"unknown conflict kind: {conflict.kind}")


def metadata_detail(conflict: Conflict) -> str:
    """Render the detail for a disposition, note or request conflict."""
    match conflict.kind:
        case "disposition":
            return (
                f"supplied disposition {conflict.supplied} differs from"
                f" published {conflict.published}"
            )
        case "notes":
            return (
                f"differing confirmation notes {conflict.row_notes!r} and"
                f" {conflict.new_notes!r}"
            )
        case "request":
            return (
                f"competing request links {conflict.published} and"
                f" {conflict.supplied}"
            )
        case "request-missing":
            return (
                f"request link {conflict.supplied} has no published"
                f" counterpart"
            )
        case _:
            raise ValueError(f"unknown conflict kind: {conflict.kind}")
