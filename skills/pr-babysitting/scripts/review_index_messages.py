#!/usr/bin/env python3
"""Render review-index conflict records into ledger messages."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from review_index_domain import Candidate, Finding, _Conflict


def _candidate_text(candidate: Candidate | None) -> str:
    """Return a readable candidate suffix for a conflict message."""
    if candidate is None:
        return "without a candidate"
    return f"for {candidate.base}..{candidate.head}"


def _finding_conflict(finding: Finding, detail: str) -> str:
    """Return one conflict message prefixed with the finding's identity."""
    return f"{finding.source} {finding.label}: {detail}"


def _format_conflict(conflict: _Conflict) -> str:
    """Render one structured conflict as the ledger's message."""
    match conflict.kind:
        case "unavailable":
            detail = (
                f"published confirmation unavailable but supplied"
                f" {conflict.supplied}"
                f" {_candidate_text(conflict.supplied_candidate)}"
            )
        case "unavailable-aux":
            detail = (
                f"published confirmation unavailable but supplied auxiliary"
                f" {conflict.supplied or 'none'}"
                f" {_candidate_text(conflict.supplied_candidate)}"
            )
        case "differing":
            detail = (
                f"supplied confirmation {conflict.supplied}"
                f" {_candidate_text(conflict.supplied_candidate)} differs from"
                f" published {conflict.published}"
                f" {_candidate_text(conflict.published_candidate)}"
            )
        case "competing-supplied":
            detail = (
                f"competing supplied confirmations {conflict.supplied}"
                f" {_candidate_text(conflict.supplied_candidate)} and"
                f" {conflict.other}"
                f" {_candidate_text(conflict.other_candidate)}"
            )
        case "retained-aux":
            detail = (
                f"retained auxiliary confirmation {conflict.supplied}"
                f" {_candidate_text(conflict.supplied_candidate)}"
                f" differs from published {conflict.published}"
                f" {_candidate_text(conflict.published_candidate)}"
            )
        case "disposition":
            detail = (
                f"supplied disposition {conflict.supplied} differs from"
                f" published {conflict.published}"
            )
        case "notes":
            detail = (
                f"differing confirmation notes {conflict.row_notes!r} and"
                f" {conflict.new_notes!r}"
            )
        case "request":
            detail = (
                f"competing request links {conflict.published} and"
                f" {conflict.supplied}"
            )
        case _:
            raise ValueError(f"unknown conflict kind: {conflict.kind}")
    return _finding_conflict(conflict.finding, detail)
