#!/usr/bin/env python3
"""Rebuild a lost local ledger from a selected index and handoff records.

Recovery parses the selected index, merges it with supplied findings and
returns structured conflicts for the JSON boundary to render.
"""

from __future__ import annotations

from collections.abc import Iterable

from review_index_domain import merge_findings
from review_index_parser import parse_index_table
from review_index_types import (
    AGREED_MISSING,
    COMPETING,
    COORDINATE,
    FOUND,
    Draft,
    Finding,
    IndexLookup,
    LocalEvidence,
    RecoveredLedger,
)


def rebuild_ledger(
    lookup: IndexLookup,
    drafts: Iterable[Draft],
    local_evidence: Iterable[LocalEvidence],
    github_findings: Iterable[Finding] = (),
    prior_conflicts: Iterable[str] = (),
) -> RecoveredLedger:
    """Rebuild the local ledger from a selected index and retained records.

    Published findings keep their disposition, including an unknown one.
    Drafts without a published permalink remain pending and never become
    evidence; local records retain the revision they cover.

    Parameters
    ----------
    lookup : IndexLookup
        The index lookup. A competing, uneditable or agreed-missing result is
        not a recovery subject and raises instead of returning a partial
        ledger.
    drafts : Iterable[Draft]
        Local drafts, each carrying its published permalink when it has one.
    local_evidence : Iterable[LocalEvidence]
        Retained local execution records and the revision each covers.
    github_findings : Iterable[Finding], optional
        Findings read from GitHub that may not yet appear in the index.
        Defaults to none.
    prior_conflicts : Iterable[str], optional
        Conflict messages carried by a full-ledger handoff. Defaults to none.

    Returns
    -------
    RecoveredLedger
        The rebuilt findings, pending drafts, retained evidence and structured
        conflicts, with any prior conflict messages kept separately.

    Raises
    ------
    ValueError
        Raised when the lookup is competing, uneditable or agreed-missing,
        because recovery needs the agreed editable index rather than a
        silent empty result.
    """
    if lookup.state == COMPETING:
        raise ValueError(
            "competing review indexes require coordination; pass the agreed ID"
        )
    if lookup.state == AGREED_MISSING:
        raise ValueError(
            "the agreed index ID was not found; coordinate before recovery"
        )
    if lookup.action == COORDINATE:
        raise ValueError(
            "the selected index is not editable by this identity;"
            " coordinate before recovery"
        )
    index_findings = (
        parse_index_table(lookup.comment.body)
        if lookup.state == FOUND and lookup.comment is not None
        else ()
    )
    draft_list = tuple(drafts)
    findings, conflicts = merge_findings(index_findings, github_findings)
    return RecoveredLedger(
        findings=findings,
        pending_drafts=tuple(
            draft for draft in draft_list if draft.published_url is None
        ),
        evidence=tuple(local_evidence),
        conflicts=tuple(dict.fromkeys(conflicts)),
        prior_conflicts=tuple(dict.fromkeys(prior_conflicts)),
        posted_drafts=tuple(
            draft for draft in draft_list if draft.published_url is not None
        ),
    )