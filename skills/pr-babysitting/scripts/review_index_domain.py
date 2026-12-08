#!/usr/bin/env python3
"""Pure review-index records and reconciliation policy.

The policy decides which observations conflict and which values survive a
merge or handoff. Conflict records are rendered by
:mod:`review_index_messages`; GitHub and Markdown adaptation lives in
:mod:`review_index_github`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
import re

from review_index_messages import _format_conflict


ABSENT = "absent"


FOUND = "found"


COMPETING = "competing"


AGREED_MISSING = "agreed-missing"


CREATE = "create"


UPDATE = "update"


COORDINATE = "coordinate"


CONFIRMED = "confirmed"


CONFLICTED = "conflicted"


PENDING = "pending"


STALE = "stale"


UNAVAILABLE = "unavailable"


UNKNOWN = "unknown"


_RESPONSE_URL = re.compile(r"https?://[^\s()<>]+")


@dataclass(frozen=True)
class Candidate:
    """A review candidate identified by its base and head commits."""

    base: str
    head: str


@dataclass(frozen=True)
class ConfirmationPair:
    """A response permalink retained with the candidate it covered."""

    url: str
    candidate: Candidate | None = None


@dataclass(frozen=True)
class Comment:
    """One issue comment from a GitHub discussion listing."""

    id: int
    body: str


@dataclass(frozen=True)
class Finding:
    """One published finding and its separately tracked confirmation."""

    source: str
    label: str = ""
    disposition: str = UNKNOWN
    evidence: str = ""
    confirmation: str = UNAVAILABLE
    confirmed_candidate: Candidate | None = None
    request: str | None = None
    confirmation_notes: tuple[str, ...] = ()
    github_evidence: tuple[str, ...] = ()
    github_dispositions: tuple[str, ...] = ()
    github_requests: tuple[str, ...] = ()
    github_confirmations: tuple[ConfirmationPair, ...] = ()
    github_confirmation: str = ""
    github_confirmed_candidate: Candidate | None = None
    conflicted: bool = False

    @property
    def key(self) -> tuple[str, str]:
        """Return the stable identity of this finding within its source."""
        return (self.source, self.label)


@dataclass(frozen=True)
class Draft:
    """A local draft with its published permalink, when one exists."""

    body: str
    published_url: str | None = None


@dataclass(frozen=True)
class LocalEvidence:
    """A local execution record tied to the revision it covers."""

    revision: str
    summary: str


@dataclass(frozen=True)
class IndexLookup:
    """The index the coordinator found and the action it should take."""

    state: str
    action: str
    comment: Comment | None
    matches: tuple[Comment, ...]


@dataclass(frozen=True)
class RecoveredLedger:
    """The findings, drafts and retained evidence after recovery."""

    findings: tuple[Finding, ...]
    pending_drafts: tuple[Draft, ...]
    evidence: tuple[LocalEvidence, ...]
    conflicts: tuple[str, ...] = ()
    posted_drafts: tuple[Draft, ...] = ()


def _confirmation_state_text(text: str) -> str | None:
    """Return the explicit pending or unavailable state a cell states."""
    lowered = text.strip().casefold()
    if lowered.startswith(PENDING):
        return PENDING
    if not lowered or lowered in {"-", UNAVAILABLE}:
        return UNAVAILABLE
    return None


def _bound(finding: Finding) -> bool:
    """Return whether a finding carries a supported response and candidate."""
    return (
        finding.confirmed_candidate is not None
        and _RESPONSE_URL.fullmatch(finding.confirmation) is not None
    )


def _reject_duplicate(finding: Finding) -> None:
    """Reject a repeated supplied identity before a lossy merge can occur."""
    raise ValueError(
        f"duplicate supplied finding identity for"
        f" {finding.source} {finding.label}; reconcile before recovery"
    )


@dataclass(frozen=True)
class _Conflict:
    """One reconciliation conflict, before it is rendered as a message."""

    finding: Finding
    kind: str
    supplied: str = ""
    supplied_candidate: Candidate | None = None
    published: str = ""
    published_candidate: Candidate | None = None
    other: str = ""
    other_candidate: Candidate | None = None
    row_notes: tuple[str, ...] = ()
    new_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ConfirmationMerge:
    """The confirmation evidence one matched finding retains through a merge."""

    conflicts: tuple[_Conflict, ...]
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


def _unavailable_conflict(
    row: Finding, finding: Finding
) -> tuple[_Conflict, ...]:
    """Report supplied confirmation evidence a published row cannot confirm."""
    if row.confirmation != UNAVAILABLE:
        return ()
    if _bound(finding):
        return (
            _Conflict(
                finding,
                "unavailable",
                supplied=finding.confirmation,
                supplied_candidate=finding.confirmed_candidate,
            ),
        )
    records: list[_Conflict] = []
    seen: set[tuple[str, Candidate | None]] = set()
    if finding.github_confirmed_candidate is not None:
        supplied = (
            finding.github_confirmation,
            finding.github_confirmed_candidate,
        )
        seen.add(supplied)
        records.append(
            _Conflict(
                finding,
                "unavailable-aux",
                supplied=supplied[0],
                supplied_candidate=supplied[1],
            )
        )
    for retained in finding.github_confirmations:
        key = (retained.url, retained.candidate)
        if key in seen:
            continue
        seen.add(key)
        records.append(
            _Conflict(
                finding,
                "unavailable-aux",
                supplied=retained.url,
                supplied_candidate=retained.candidate,
            )
        )
    return tuple(records)


def _differing_conflict(row: Finding, finding: Finding) -> tuple[_Conflict, ...]:
    """Report a supplied response that differs from the published pair."""
    if not _bound(row):
        return ()
    if _bound(finding):
        if not _pairs_differ(row, finding):
            return ()
    elif _RESPONSE_URL.fullmatch(finding.confirmation) is None:
        return ()
    return (
        _Conflict(
            finding,
            "differing",
            supplied=finding.confirmation,
            supplied_candidate=finding.confirmed_candidate,
            published=row.confirmation,
            published_candidate=row.confirmed_candidate,
        ),
    )


def _supplied_pair(
    row: Finding, finding: Finding
) -> tuple[str, Candidate | None]:
    """Return the supplied confirmation pair a merge must retain, if any."""
    if _bound(finding) and _pairs_differ(row, finding):
        return finding.confirmation, finding.confirmed_candidate
    if not _bound(finding) and finding.confirmation.startswith("http"):
        return finding.confirmation, None
    return "", None


def _competing_supplied_conflict(
    finding: Finding,
    supplied_confirmation: str,
    supplied_candidate: Candidate | None,
) -> tuple[_Conflict, ...]:
    """Report retained confirmation pairs that compete with each other."""
    pairs: list[ConfirmationPair] = []
    if supplied_confirmation:
        pairs.append(ConfirmationPair(supplied_confirmation, supplied_candidate))
    if (
        finding.github_confirmation
        and _RESPONSE_URL.fullmatch(finding.github_confirmation) is not None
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
        _Conflict(
            finding,
            "competing-supplied",
            supplied=pair.url,
            supplied_candidate=pair.candidate,
            other=first.url,
            other_candidate=first.candidate,
        )
        for pair in distinct[1:]
    )


def _retained_aux_conflict(
    row: Finding, finding: Finding, supplied_confirmation: str
) -> tuple[_Conflict, ...]:
    """Report retained pairs the published row does not confirm."""
    if not _bound(row):
        return ()
    pairs: list[ConfirmationPair] = list(finding.github_confirmations)
    if (
        not supplied_confirmation
        and finding.github_confirmation
        and _RESPONSE_URL.fullmatch(finding.github_confirmation) is not None
    ):
        pairs.insert(
            0,
            ConfirmationPair(
                finding.github_confirmation,
                finding.github_confirmed_candidate,
            ),
        )
    records: list[_Conflict] = []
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
            _Conflict(
                finding,
                "retained-aux",
                supplied=pair.url,
                supplied_candidate=pair.candidate,
                published=row.confirmation,
                published_candidate=row.confirmed_candidate,
            )
        )
    return tuple(records)


def _retained_confirmations(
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
        and _RESPONSE_URL.fullmatch(finding.github_confirmation) is not None
    ):
        observed.append(
            ConfirmationPair(
                finding.github_confirmation,
                finding.github_confirmed_candidate,
            )
        )
    return tuple(dict.fromkeys(observed))


def _merge_confirmation(row: Finding, finding: Finding) -> _ConfirmationMerge:
    """Reconcile one supplied finding's confirmation with its published row."""
    supplied_confirmation, supplied_candidate = _supplied_pair(row, finding)
    conflicts = (
        *_unavailable_conflict(row, finding),
        *_differing_conflict(row, finding),
        *_competing_supplied_conflict(
            finding, supplied_confirmation, supplied_candidate
        ),
        *_retained_aux_conflict(row, finding, supplied_confirmation),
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
    return _ConfirmationMerge(
        conflicts=conflicts,
        supplied_confirmation=supplied_confirmation,
        supplied_candidate=supplied_candidate,
        aux_confirmation=aux_confirmation,
        aux_candidate=aux_candidate,
        confirmations=_retained_confirmations(
            finding, supplied_confirmation, supplied_candidate
        ),
    )


def _merge_disposition(
    row: Finding, finding: Finding
) -> tuple[tuple[_Conflict, ...], tuple[str, ...]]:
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
        _Conflict(
            finding,
            "disposition",
            supplied=value,
            published=row.disposition,
        )
        for value in supplied
    )
    return records, retained


def _merge_notes(
    row: Finding, finding: Finding
) -> tuple[tuple[_Conflict, ...], tuple[str, ...]]:
    """Reconcile confirmation notes, reporting notes the union would hide."""
    row_notes = tuple(row.confirmation_notes)
    new_notes = tuple(finding.confirmation_notes)
    notes = tuple(dict.fromkeys((*row_notes, *new_notes)))
    if row_notes and new_notes and not set(row_notes).issubset(new_notes):
        return (
            (
                _Conflict(
                    finding,
                    "notes",
                    row_notes=row_notes,
                    new_notes=new_notes,
                ),
            ),
            notes,
        )
    return (), notes


def _merge_evidence(row: Finding, finding: Finding) -> tuple[str, ...]:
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


def _merge_request(
    row: Finding, finding: Finding
) -> tuple[tuple[_Conflict, ...], tuple[str, ...]]:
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
            _Conflict(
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
        _Conflict(finding, "request-missing", supplied=value)
        for value in supplied
    )
    return records, retained


def _merge_pair(
    row: Finding, finding: Finding
) -> tuple[Finding, tuple[str, ...]]:
    """Merge one supplied finding into its published row and report conflicts."""
    confirmation = _merge_confirmation(row, finding)
    disposition_conflicts, dispositions = _merge_disposition(row, finding)
    github_evidence = _merge_evidence(row, finding)
    note_conflicts, notes = _merge_notes(row, finding)
    request_conflicts, requests = _merge_request(row, finding)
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
    )
    records = (
        *confirmation.conflicts,
        *disposition_conflicts,
        *note_conflicts,
        *request_conflicts,
    )
    conflicts = tuple(_format_conflict(record) for record in records)
    return merged, conflicts


def merge_findings(
    index_findings: Iterable[Finding],
    github_findings: Iterable[Finding],
) -> tuple[tuple[Finding, ...], tuple[str, ...]]:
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
    tuple[tuple[Finding, ...], tuple[str, ...]]
        One finding per source (GitHub order first, then index-only rows),
        and any competing supplied records that need reconciliation.
    """
    rows = {finding.key: finding for finding in index_findings}
    merged: list[Finding] = []
    conflicts: list[str] = []
    seen: set[tuple[str, str]] = set()
    for finding in github_findings:
        if finding.key in seen:
            _reject_duplicate(finding)
        seen.add(finding.key)
        row = rows.pop(finding.key, None)
        if row is None:
            merged.append(replace(finding, conflicted=True))
            continue
        pair, pair_conflicts = _merge_pair(row, finding)
        merged.append(pair)
        conflicts.extend(pair_conflicts)
    merged.extend(rows.values())
    return tuple(merged), tuple(conflicts)


def _retained_confirmation_differs(finding: Finding) -> bool:
    """Return whether retained evidence names a pair the row does not carry."""
    if (
        finding.github_confirmation or finding.github_confirmed_candidate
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
    if finding.conflicted:
        return CONFLICTED
    state = _confirmation_state_text(finding.confirmation)
    if state == PENDING:
        return PENDING
    if _retained_confirmation_differs(finding):
        return CONFLICTED
    if state is not None:
        return state
    if _RESPONSE_URL.fullmatch(finding.confirmation) is None:
        return UNAVAILABLE
    if finding.confirmed_candidate is None:
        return UNAVAILABLE
    if finding.confirmed_candidate == candidate:
        return CONFIRMED
    return STALE
