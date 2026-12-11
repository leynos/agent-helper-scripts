#!/usr/bin/env python3
"""Convert review-index records into JSON-ready command payloads.

The module turns an :class:`review_index_types.IndexLookup` or
:class:`review_index_types.RecoveredLedger` into the mappings printed by
``review_index.py``. It uses :mod:`review_index_messages` for conflict text and
:mod:`review_index_types` for record shapes; it performs no input parsing or
reconciliation.
"""

from __future__ import annotations

from review_index_messages import format_conflict
from review_index_types import IndexLookup, RecoveredLedger



def lookup_payload(lookup: IndexLookup) -> dict[str, object]:
    """Render one lookup as the JSON result the command prints."""
    return {
        "state": lookup.state,
        "action": lookup.action,
        "comment_id": lookup.comment.id if lookup.comment is not None else None,
        "matches": [comment.id for comment in lookup.matches],
    }


def ledger_payload(ledger: RecoveredLedger) -> dict[str, object]:
    """Render one recovered ledger as the JSON result the command prints."""
    return {
        "findings": [
            {
                "source": finding.source,
                "label": finding.label,
                "disposition": finding.disposition,
                "evidence": finding.evidence,
                "confirmation": finding.confirmation,
                "confirmation_notes": list(finding.confirmation_notes),
                "request": finding.request,
                "conflicted": finding.conflicted,
                "missing_index_row": finding.missing_index_row,
                "github_evidence": list(finding.github_evidence),
                "github_dispositions": list(finding.github_dispositions),
                "github_requests": list(finding.github_requests),
                "github_confirmations": [
                    {
                        "url": pair.url,
                        "candidate": (
                            None
                            if pair.candidate is None
                            else {
                                "base": pair.candidate.base,
                                "head": pair.candidate.head,
                            }
                        ),
                    }
                    for pair in finding.github_confirmations
                ],
                "github_confirmation": finding.github_confirmation,
                "github_confirmed_candidate": (
                    None
                    if finding.github_confirmed_candidate is None
                    else {
                        "base": finding.github_confirmed_candidate.base,
                        "head": finding.github_confirmed_candidate.head,
                    }
                ),
                "confirmed_candidate": (
                    None
                    if finding.confirmed_candidate is None
                    else {
                        "base": finding.confirmed_candidate.base,
                        "head": finding.confirmed_candidate.head,
                    }
                ),
            }
            for finding in ledger.findings
        ],
        "pending_drafts": [
            {"body": draft.body} for draft in ledger.pending_drafts
        ],
        "evidence": [
            {"revision": item.revision, "summary": item.summary}
            for item in ledger.evidence
        ],
        "posted_drafts": [
            {"body": draft.body, "published_url": draft.published_url}
            for draft in ledger.posted_drafts
        ],
        "conflicts": list(
            dict.fromkeys(
                [
                    *ledger.prior_conflicts,
                    *(
                        format_conflict(conflict)
                        for conflict in ledger.conflicts
                    ),
                ]
            )
        ),
    }
