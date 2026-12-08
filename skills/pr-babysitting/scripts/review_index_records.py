#!/usr/bin/env python3
"""Convert review-index JSON records and render command payloads."""

from __future__ import annotations

from review_index_domain import (
    UNAVAILABLE,
    UNKNOWN,
    Candidate,
    Comment,
    ConfirmationPair,
    Draft,
    Finding,
    IndexLookup,
    LocalEvidence,
    RecoveredLedger,
    _RESPONSE_URL,
    _confirmation_state_text,
)


def _comment_pages(payload: object) -> tuple[tuple[Comment, ...], ...]:
    """Convert a slurped paginated listing or a flat listing into pages.

    Raises
    ------
    ValueError
        Raised for a non-list payload, a mixed page/flat shape, a non-object
        entry, or a comment without a numeric id.
    """
    if not isinstance(payload, list):
        raise ValueError("expected a JSON list of comments")
    if all(isinstance(page, list) for page in payload):
        pages = payload
    elif all(isinstance(item, dict) for item in payload):
        pages = [payload]
    else:
        raise ValueError("expected comment pages or a flat comment list")
    converted: list[tuple[Comment, ...]] = []
    for page in pages:
        comments: list[Comment] = []
        for item in page:
            if not isinstance(item, dict):
                raise ValueError("comment page contains a non-object entry")
            try:
                ident = int(item["id"])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError("comment is missing a numeric id") from error
            comments.append(Comment(id=ident, body=str(item.get("body", ""))))
        converted.append(tuple(comments))
    return tuple(converted)


def _drafts(payload: object) -> tuple[Draft, ...]:
    """Convert a JSON list of draft records into drafts.

    Raises
    ------
    ValueError
        Raised when the payload is not a list or an entry is not an object.
    """
    if not isinstance(payload, list):
        raise ValueError("expected a JSON list of drafts")
    drafts: list[Draft] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("draft record is not a JSON object")
        drafts.append(
            Draft(
                body=str(item.get("body", "")),
                published_url=item.get("published_url"),
            )
        )
    return tuple(drafts)


def _evidence(payload: object) -> tuple[LocalEvidence, ...]:
    """Convert a JSON list of evidence records into local evidence.

    Raises
    ------
    ValueError
        Raised when the payload is not a list or an entry is not an object.
    """
    if not isinstance(payload, list):
        raise ValueError("expected a JSON list of evidence records")
    evidence: list[LocalEvidence] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("evidence record is not a JSON object")
        evidence.append(
            LocalEvidence(
                revision=str(item.get("revision", "")),
                summary=str(item.get("summary", "")),
            )
        )
    return tuple(evidence)


def _conflicts(payload: object) -> tuple[str, ...]:
    """Return any prior conflict records carried by a handoff document.

    Raises
    ------
    ValueError
        Raised when the conflicts field is not a list of strings.
    """
    if not isinstance(payload, dict):
        return ()
    raw = payload.get("conflicts", [])
    if not isinstance(raw, list) or not all(
        isinstance(item, str) for item in raw
    ):
        raise ValueError("conflicts is not a JSON list of strings")
    return tuple(raw)


def _candidate_field(item: dict[str, object], key: str) -> Candidate | None:
    """Read a base/head candidate field, rejecting malformed values."""
    value = item.get(key)
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{key} is not a JSON object")
    try:
        return Candidate(str(value["base"]), str(value["head"]))
    except KeyError as error:
        raise ValueError(f"{key} is missing base or head") from error


def _confirmation_field(
    item: dict[str, object], confirmed: Candidate | None
) -> str:
    """Read a validated published confirmation string."""
    confirmation = str(item.get("confirmation", UNAVAILABLE))
    state = _confirmation_state_text(confirmation)
    if state is not None and confirmed is not None:
        raise ValueError("contradictory confirmation state and candidate")
    if (
        confirmation
        and state is None
        and _RESPONSE_URL.fullmatch(confirmation) is None
    ):
        raise ValueError("confirmation is not a supported response URL")
    return confirmation


def _notes_field(item: dict[str, object]) -> tuple[str, ...]:
    """Read confirmation notes, accepting the earlier single-note field."""
    raw_notes = item.get("confirmation_notes")
    if raw_notes is None:
        legacy_note = item.get("confirmation_note", "")
        raw_notes = [legacy_note] if legacy_note else []
    if isinstance(raw_notes, str):
        return (raw_notes,) if raw_notes else ()
    if isinstance(raw_notes, list) and all(
        isinstance(note, str) for note in raw_notes
    ):
        return tuple(raw_notes)
    raise ValueError("confirmation_notes is not a JSON list of strings")


def _github_confirmation_field(
    item: dict[str, object], supplied_candidate: Candidate | None
) -> str:
    """Read a validated auxiliary confirmation string."""
    github_confirmation = str(item.get("github_confirmation", ""))
    state = _confirmation_state_text(github_confirmation)
    if (
        github_confirmation
        and state is None
        and _RESPONSE_URL.fullmatch(github_confirmation) is None
    ):
        raise ValueError("supplied confirmation is not a supported response URL")
    if state is not None and supplied_candidate is not None:
        raise ValueError(
            "contradictory supplied confirmation state and candidate"
        )
    return github_confirmation


def _github_evidence_field(item: dict[str, object]) -> tuple[str, ...]:
    """Read retained auxiliary evidence, accepting the earlier joined string."""
    raw = item.get("github_evidence", [])
    if isinstance(raw, str):
        return (raw,) if raw else ()
    if isinstance(raw, list) and all(isinstance(entry, str) for entry in raw):
        return tuple(raw)
    raise ValueError("github_evidence is not a JSON list of strings")


def _github_dispositions_field(item: dict[str, object]) -> tuple[str, ...]:
    """Read retained dispositions, accepting the earlier single field."""
    raw = item.get("github_dispositions")
    if raw is None:
        legacy = item.get("github_disposition", "")
        if not isinstance(legacy, str):
            raise ValueError("github_disposition is not a string")
        return (legacy,) if legacy else ()
    if isinstance(raw, list) and all(isinstance(value, str) for value in raw):
        return tuple(raw)
    raise ValueError("github_dispositions is not a JSON list of strings")


def _github_requests_field(item: dict[str, object]) -> tuple[str, ...]:
    """Read retained request links, rejecting malformed values."""
    raw = item.get("github_requests", [])
    if isinstance(raw, list) and all(isinstance(value, str) for value in raw):
        return tuple(raw)
    raise ValueError("github_requests is not a JSON list of strings")


def _confirmation_pair(value: object) -> ConfirmationPair:
    """Convert one retained confirmation record into a pair."""
    if not isinstance(value, dict):
        raise ValueError("github_confirmations entry is not a JSON object")
    url = str(value.get("url", ""))
    if _RESPONSE_URL.fullmatch(url) is None:
        raise ValueError(
            "github_confirmations url is not a supported response URL"
        )
    return ConfirmationPair(
        url=url,
        candidate=_candidate_field(value, "candidate"),
    )


def _github_confirmations_field(
    item: dict[str, object],
) -> tuple[ConfirmationPair, ...]:
    """Read retained confirmation pairs, rejecting malformed values."""
    raw = item.get("github_confirmations", [])
    if not isinstance(raw, list):
        raise ValueError("github_confirmations is not a JSON list")
    return tuple(_confirmation_pair(value) for value in raw)


def _finding_record(item: dict[str, object]) -> Finding:
    """Convert one JSON finding record, validating every auxiliary field."""
    confirmed = _candidate_field(item, "confirmed_candidate")
    supplied_candidate = _candidate_field(item, "github_confirmed_candidate")
    confirmation = _confirmation_field(item, confirmed)
    github_confirmation = _github_confirmation_field(item, supplied_candidate)
    return Finding(
        source=str(item.get("source", "")),
        label=str(item.get("label", "")),
        disposition=str(item.get("disposition", UNKNOWN)),
        evidence=str(item.get("evidence", "")),
        confirmation=confirmation,
        confirmed_candidate=confirmed,
        request=item.get("request"),
        confirmation_notes=_notes_field(item),
        github_evidence=_github_evidence_field(item),
        github_dispositions=_github_dispositions_field(item),
        github_requests=_github_requests_field(item),
        github_confirmations=_github_confirmations_field(item),
        github_confirmation=github_confirmation,
        github_confirmed_candidate=supplied_candidate,
        conflicted=bool(item.get("conflicted", False)),
    )


def _findings(payload: object) -> tuple[Finding, ...]:
    """Convert a recovered-ledger JSON result into findings.

    Raises
    ------
    ValueError
        Raised when the payload is not a list or an object carrying one, or
        when a finding record is malformed.
    """
    if isinstance(payload, dict):
        payload = payload.get("findings")
    if not isinstance(payload, list):
        raise ValueError("expected a JSON list of findings")
    findings: list[Finding] = []
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("finding record is not a JSON object")
        findings.append(_finding_record(item))
    return tuple(findings)


def _lookup_payload(lookup: IndexLookup) -> dict[str, object]:
    """Render one lookup as the JSON result the command prints."""
    return {
        "state": lookup.state,
        "action": lookup.action,
        "comment_id": lookup.comment.id if lookup.comment is not None else None,
        "matches": [comment.id for comment in lookup.matches],
    }


def _ledger_payload(ledger: RecoveredLedger) -> dict[str, object]:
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
        "conflicts": list(ledger.conflicts),
    }
