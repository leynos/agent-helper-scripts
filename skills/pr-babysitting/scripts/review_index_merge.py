#!/usr/bin/env python3
"""Disposition, evidence, note and request reconciliation for review rows.

:func:`merge_findings` is the composition point: it pairs supplied findings
with their published rows and delegates confirmation to
:mod:`review_index_confirmation`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from review_index_confirmation import merge_confirmation
from review_index_types import UNKNOWN, Conflict, Finding


def _reject_duplicate(finding: Finding) -> None:
    """Reject a repeated supplied identity before a lossy merge can occur."""
    raise ValueError(
        f"duplicate supplied finding identity for"
        f" {finding.source} {finding.label}; reconcile before recovery"
    )


def merge_disposition(
    row: Finding, finding: Finding
) -> tuple[tuple[Conflict, ...], tuple[str, ...]]:
    """Reconcile a supplied disposition without overwriting the published one."""
    observed = tuple(finding.github_dispositions)
    retained = tuple(
        dict.fromkeys(
            (*observed, finding.disposition)
            if finding.disposition != UNKNOWN
            and finding.disposition != row.disposition
            else observed
        )
    )
    supplied = tuple(
        dict.fromkeys(
            value
            for value in (finding.disposition, *observed)
            if value != UNKNOWN and value != row.disposition
        )
    )
    records = tuple(
        Conflict(
            finding,
            "disposition",
            supplied=value,
            published=row.disposition,
        )
        for value in supplied
    )
    return records, retained


def merge_notes(
    row: Finding, finding: Finding
) -> tuple[tuple[Conflict, ...], tuple[str, ...]]:
    """Reconcile confirmation notes, reporting notes the union would hide."""
    row_notes = tuple(row.confirmation_notes)
    new_notes = tuple(finding.confirmation_notes)
    notes = tuple(dict.fromkeys((*row_notes, *new_notes)))
    if row_notes and new_notes and not set(row_notes).issubset(new_notes):
        return (
            (
                Conflict(
                    finding,
                    "notes",
                    row_notes=row_notes,
                    new_notes=new_notes,
                ),
            ),
            notes,
        )
    return (), notes


def merge_evidence(row: Finding, finding: Finding) -> tuple[str, ...]:
    """Return retained evidence as stable, deduplicated complete entries."""
    supplied = (
        finding.evidence
        if finding.evidence and finding.evidence != row.evidence
        else ""
    )
    return tuple(
        dict.fromkeys(
            entry
            for entry in (supplied, *finding.github_evidence)
            if entry
        )
    )


def merge_request(
    row: Finding, finding: Finding
) -> tuple[tuple[Conflict, ...], tuple[str, ...]]:
    """Reconcile request links without losing a competing or dropped link."""
    observed = tuple(finding.github_requests)
    retained = tuple(
        dict.fromkeys(
            (*observed, finding.request)
            if row.request
            and finding.request
            and finding.request != row.request
            else observed
        )
    )
    if row.request:
        supplied = tuple(
            dict.fromkeys(
                value
                for value in (finding.request, *observed)
                if value and value != row.request
            )
        )
        records = tuple(
            Conflict(
                finding,
                "request",
                supplied=value,
                published=row.request,
            )
            for value in supplied
        )
        return records, retained
    supplied = tuple(
        dict.fromkeys(
            value
            for value in (finding.request, *observed)
            if value
        )
    )
    records = tuple(
        Conflict(finding, "request-missing", supplied=value)
        for value in supplied
    )
    return records, retained


def merge_pair(
    row: Finding, finding: Finding
) -> tuple[Finding, tuple[Conflict, ...]]:
    """Merge one supplied finding into its published row and report conflicts."""
    confirmation = merge_confirmation(row, finding)
    disposition_conflicts, dispositions = merge_disposition(row, finding)
    github_evidence = merge_evidence(row, finding)
    note_conflicts, notes = merge_notes(row, finding)
    request_conflicts, requests = merge_request(row, finding)
    merged = replace(
        row,
        evidence=row.evidence or finding.evidence,
        confirmation=row.confirmation,
        confirmed_candidate=row.confirmed_candidate,
        request=row.request or finding.request,
        confirmation_notes=notes,
        github_evidence=github_evidence,
        github_dispositions=dispositions,
        github_requests=requests,
        github_confirmations=confirmation.confirmations,
        github_confirmation=confirmation.aux_confirmation,
        github_confirmed_candidate=confirmation.aux_candidate,
        conflicted=finding.conflicted or bool(confirmation.conflicts),
        missing_index_row=False,
    )
    records = (
        *confirmation.conflicts,
        *disposition_conflicts,
        *note_conflicts,
        *request_conflicts,
    )
    return merged, records


def merge_findings(
    index_findings: Iterable[Finding],
    github_findings: Iterable[Finding],
) -> tuple[tuple[Finding, ...], tuple[Conflict, ...]]:
    """Merge published index rows with GitHub findings by source identity.

    The index is authoritative for a source it names. A finding that exists
    on GitHub but not yet in the index is preserved, so recovery cannot lose
    an unresolved finding that no one has indexed. Where the index row exists
    but its disposition is still ``unknown``, the GitHub finding's evidence,
    disposition and confirmation are retained as auxiliary records without
    changing the published row.

    Parameters
    ----------
    index_findings : Iterable[Finding]
        Rows parsed from the published index.
    github_findings : Iterable[Finding]
        Findings read from the current GitHub discussion objects.

    Returns
    -------
    tuple[tuple[Finding, ...], tuple[Conflict, ...]]
        One finding per source (GitHub order first, then index-only rows),
        and any competing supplied records that need reconciliation.
    """
    rows = {finding.key: finding for finding in index_findings}
    merged: list[Finding] = []
    conflicts: list[Conflict] = []
    seen: set[tuple[str, str]] = set()
    for finding in github_findings:
        if finding.key in seen:
            _reject_duplicate(finding)
        seen.add(finding.key)
        row = rows.pop(finding.key, None)
        if row is None:
            merged.append(
                replace(finding, missing_index_row=True)
            )
            continue
        pair, pair_conflicts = merge_pair(row, finding)
        merged.append(pair)
        conflicts.extend(pair_conflicts)
    merged.extend(rows.values())
    return tuple(merged), tuple(conflicts)
