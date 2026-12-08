#!/usr/bin/env python3
"""Find, recover and reconcile the published pull-request review index.

The `pr-babysitting` skill keeps one maintained issue comment as the published
review index and a local scratch ledger for coordination. This helper performs
the mechanical part an agent would otherwise re-derive: locate the one index
comment across paginated GitHub comment pages, decide whether to create,
update or coordinate, rebuild a lost ledger from the index table, and report
whether a confirmation still covers the candidate under assessment.

Input uses the JSON shapes GitHub's issue-comment API returns, so this adds no
new serialization. The helper never posts or edits anything. Feed it the
output of ``gh api --paginate --slurp .../issues/<n>/comments`` and apply the
result through the documented comment routes.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import sys


INDEX_MARKER = "<!-- pr-review-index -->"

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

TABLE_HEADER = ("finding", "disposition", "evidence or follow-up", "confirmation")
_SEPARATOR = re.compile(r":?-{3,}:?")
_PR_LINE = re.compile(r"(?m)^[ \t]*PR:[ \t]*#([0-9]+)[ \t]*$")
_CONFIRMED_FOR = re.compile(
    r"(?P<url>https?://\S+)\s+for\s+"
    r"(?P<base>[0-9a-f]{7,40})\.\.(?P<head>[0-9a-f]{7,40})"
    r"(?:\s*;\s*request:\s*(?P<request>https?://\S+))?",
    re.IGNORECASE,
)
_SOURCE_LINK = re.compile(
    r"^\[(?P<text>[^\]]*)\]\((?P<url>https?://[^)\s]+)\)\s*(?P<label>.*)$"
)
_REQUEST_URL = re.compile(r"https?://[^)\s>]+")
_RESPONSE_URL = re.compile(r"https?://[^\s()<>]+")
_FENCE_OPEN = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")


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


def names_pull_request(body: str, pr_number: int) -> bool:
    """Return whether an index body's own metadata names this pull request.

    Parameters
    ----------
    body : str
        Candidate index comment body.
    pr_number : int
        Pull request number the lookup is for.

    Returns
    -------
    bool
        True when a ``PR: #<number>`` metadata line names the same number.
        Matching captures complete digit runs, so ``#326`` does not adopt an
        index for ``#3260``. Links in evidence rows are not metadata: an index
        for one PR can cite findings on another without claiming to be that
        PR's index.
    """
    return any(
        int(match.group(1)) == pr_number for match in _PR_LINE.finditer(body)
    )


def find_index(
    pages: Sequence[Sequence[Comment]],
    pr_number: int,
    *,
    agreed_comment_id: int | None = None,
    can_edit: bool = True,
) -> IndexLookup:
    """Select the maintained index across paginated comments, or say why not.

    Parameters
    ----------
    pages : Sequence[Sequence[Comment]]
        Issue-comment pages in API order.
    pr_number : int
        Pull request number the index must name.
    agreed_comment_id : int | None, optional
        Comment ID agreed with the current index owner. Defaults to None.
    can_edit : bool, optional
        Whether the current identity may edit the selected comment. Defaults
        to true.

    Returns
    -------
    IndexLookup
        The selected index and the action to take. Competing or uneditable
        indexes return ``coordinate`` rather than allowing a duplicate.
    """
    comments = [comment for page in pages for comment in page]
    indexes = [
        comment
        for comment in comments
        if INDEX_MARKER in _outside_fences(comment.body)
        and names_pull_request(_outside_fences(comment.body), pr_number)
    ]
    if agreed_comment_id is not None:
        agreed = [comment for comment in indexes if comment.id == agreed_comment_id]
        if len(agreed) == 1:
            return _found_lookup(agreed[0], indexes, can_edit)
        return IndexLookup(AGREED_MISSING, COORDINATE, None, tuple(indexes))
    if not indexes:
        return IndexLookup(ABSENT, CREATE, None, ())
    if len(indexes) > 1:
        return IndexLookup(COMPETING, COORDINATE, None, tuple(indexes))
    return _found_lookup(indexes[0], indexes, can_edit)


def _found_lookup(
    comment: Comment,
    indexes: Sequence[Comment],
    can_edit: bool,
) -> IndexLookup:
    """Return the lookup for one selected index and its edit decision."""
    return IndexLookup(
        FOUND,
        UPDATE if can_edit else COORDINATE,
        comment,
        tuple(indexes),
    )


def _cells(line: str) -> list[str] | None:
    """Return the cells of one Markdown table row, or None for other lines.

    A leading pipe is required, while the trailing pipe is optional as it is
    in Markdown tables. A backslash-escaped pipe is a literal cell character,
    not a column divider, so a finding or evidence cell can carry Markdown
    prose without shifting the remaining columns.
    """
    stripped = line.strip()
    if "|" not in stripped:
        return None
    body = stripped[1:] if stripped.startswith("|") else stripped
    if body.endswith("|"):
        body = body[:-1]
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for character in body:
        if escaped:
            if character in "|\\":
                current.append(character)
            else:
                current.append("\\")
                current.append(character)
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(character)
    if escaped:
        current.append("\\")
    cells.append("".join(current).strip())
    return cells


def _outside_fences(body: str) -> str:
    """Return a comment body without fenced code examples.

    A closing fence must use the opening delimiter character, be at least as
    long, and carry no info text. An unclosed fence extends to the end of the
    comment.
    """
    lines = body.splitlines()
    kept: list[str] = []
    index = 0
    while index < len(lines):
        opening = _FENCE_OPEN.match(lines[index])
        if opening is None:
            kept.append(lines[index])
            index += 1
            continue
        _indent, delimiter, info = opening.groups()
        if delimiter[0] == "`" and "`" in info:
            kept.append(lines[index])
            index += 1
            continue
        closing = re.compile(
            rf"^ {{0,3}}{re.escape(delimiter[0])}{{{len(delimiter)},}}[ \t]*$"
        )
        index += 1
        while index < len(lines) and closing.match(lines[index]) is None:
            index += 1
        if index < len(lines):
            index += 1
        kept.append("")
    return "\n".join(kept)


def _is_separator(cells: Sequence[str]) -> bool:
    """Return whether a row is the table's header/body separator."""
    return bool(cells) and all(
        _SEPARATOR.fullmatch(cell.replace(" ", "")) is not None for cell in cells
    )


def _source_identity(cell: str) -> tuple[str, str] | None:
    """Return the permalink and label a finding cell carries.

    A cell may be a bare permalink or a Markdown link, optionally followed by
    a short label. The label distinguishes several findings that share one
    source banner. Unsupported cells return None.
    """
    text = cell.strip()
    link = _SOURCE_LINK.fullmatch(text)
    if link:
        return link.group("url"), link.group("label").strip()
    if text.startswith("http"):
        parts = text.split(None, 1)
        return parts[0], parts[1].strip() if len(parts) > 1 else ""
    return None


def _parse_confirmation(
    cell: str,
) -> tuple[str, Candidate | None, str | None, str]:
    """Read a confirmation cell into its state, candidate and request link.

    An explicit ``pending`` or ``unavailable`` cell wins over any URL it
    carries, so a request link cannot become a confirmation; a pending cell
    keeps its request link. A bound confirmation must match the documented
    ``<permalink> for <base>..<head>`` form; anything else stays unbound.
    """
    text = cell.strip()
    state = _confirmation_state_text(text)
    if state == PENDING:
        request_match = _REQUEST_URL.search(text)
        return (
            PENDING,
            None,
            request_match.group(0) if request_match else None,
            "",
        )
    if state == UNAVAILABLE:
        return UNAVAILABLE, None, None, ""
    match = _CONFIRMED_FOR.fullmatch(text)
    if match:
        return (
            match.group("url"),
            Candidate(match.group("base"), match.group("head")),
            match.group("request"),
            "",
        )
    return UNAVAILABLE, None, None, text


def parse_index_table(body: str) -> tuple[Finding, ...]:
    """Read the published index table from an index comment body.

    Parameters
    ----------
    body : str
        Issue comment body carrying the maintained index.

    Returns
    -------
    tuple[Finding, ...]
        One finding per table row, in published order. A source cell may be a
        bare permalink or a Markdown link. An empty disposition stays
        ``unknown``.

    Raises
    ------
    ValueError
        Raised when a row after the header cannot be read as a finding. A
        malformed row is reported rather than dropped, so recovery cannot
        silently lose a published finding.
    """
    findings: list[Finding] = []
    seen_sources: set[tuple[str, str]] = set()
    seen_header = False
    for line in _outside_fences(body).splitlines():
        cells = _cells(line)
        if cells is None:
            if seen_header:
                break
            continue
        if tuple(cell.casefold() for cell in cells[:4]) == TABLE_HEADER:
            seen_header = True
            continue
        if not seen_header or _is_separator(cells):
            continue
        findings.append(_row_finding(cells, seen_sources, line))
    if not seen_header:
        raise ValueError("index table header not recognized")
    return tuple(findings)


def _row_finding(
    cells: Sequence[str],
    seen_sources: set[tuple[str, str]],
    line: str,
) -> Finding:
    """Convert one index table row into a finding, rejecting malformed rows."""
    if len(cells) < 4:
        raise ValueError(f"index row has fewer than four columns: {line}")
    source, disposition, evidence, confirmation = cells[:4]
    identity = _source_identity(source)
    if identity is None:
        raise ValueError(f"index row has no source permalink: {line}")
    if identity in seen_sources:
        raise ValueError(f"index table repeats finding identity: {line}")
    seen_sources.add(identity)
    permalink, label = identity
    confirmation_text, candidate, request, note = _parse_confirmation(
        confirmation
    )
    return Finding(
        source=permalink,
        label=label,
        disposition=disposition or UNKNOWN,
        evidence=evidence,
        confirmation=confirmation_text,
        confirmed_candidate=candidate,
        request=request,
        confirmation_notes=(note,) if note else (),
    )


def _confirmation_state_text(text: str) -> str | None:
    """Return the explicit pending or unavailable state a cell states."""
    lowered = text.strip().casefold()
    if lowered.startswith(PENDING):
        return PENDING
    if not lowered or lowered in {"-", UNAVAILABLE}:
        return UNAVAILABLE
    return None


def _candidate_text(candidate: Candidate | None) -> str:
    """Return a readable candidate suffix for a conflict message."""
    if candidate is None:
        return "without a candidate"
    return f"for {candidate.base}..{candidate.head}"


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
    """Report two bound confirmations that name different candidates."""
    if not (_bound(row) and _bound(finding)):
        return ()
    if not _pairs_differ(row, finding):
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
    """Report an auxiliary confirmation that competes with the supplied pair."""
    if not (
        finding.github_confirmation
        and supplied_confirmation
        and (
            finding.github_confirmation != supplied_confirmation
            or finding.github_confirmed_candidate != supplied_candidate
        )
    ):
        return ()
    return (
        _Conflict(
            finding,
            "competing-supplied",
            supplied=finding.github_confirmation,
            supplied_candidate=finding.github_confirmed_candidate,
            other=supplied_confirmation,
            other_candidate=supplied_candidate,
        ),
    )


def _retained_aux_conflict(
    row: Finding, finding: Finding, supplied_confirmation: str
) -> tuple[_Conflict, ...]:
    """Report retained pairs the published row does not confirm."""
    if supplied_confirmation or not _bound(row):
        return ()
    pairs: list[ConfirmationPair] = []
    if finding.github_confirmation:
        pairs.append(
            ConfirmationPair(
                finding.github_confirmation,
                finding.github_confirmed_candidate,
            )
        )
    pairs.extend(finding.github_confirmations)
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
    """Reconcile request links without losing the competing supplied link."""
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
    supplied = tuple(
        dict.fromkeys(
            value
            for value in (finding.request, *observed)
            if row.request and value and value != row.request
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
        The index lookup. A competing or uneditable result is not a recovery
        subject and raises instead of returning an empty ledger.
    drafts : Iterable[Draft]
        Local drafts, each carrying its published permalink when it has one.
    local_evidence : Iterable[LocalEvidence]
        Retained local execution records and the revision each covers.
    github_findings : Iterable[Finding], optional
        Findings read from GitHub that may not yet appear in the index.
        Defaults to none.
    prior_conflicts : Iterable[str], optional
        Conflict records carried by a handoff document. Defaults to none.

    Returns
    -------
    RecoveredLedger
        The rebuilt findings, pending drafts and retained evidence.

    Raises
    ------
    ValueError
        Raised when the lookup is competing, because recovery needs the
        agreed index rather than a silent empty result.
    """
    if lookup.state == COMPETING:
        raise ValueError(
            "competing review indexes require coordination; pass the agreed ID"
        )
    if lookup.state == AGREED_MISSING:
        raise ValueError(
            "the agreed index ID was not found; coordinate before recovery"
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
        conflicts=tuple(dict.fromkeys((*prior_conflicts, *conflicts))),
        posted_drafts=tuple(
            draft for draft in draft_list if draft.published_url is not None
        ),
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
        ``pending`` or ``unavailable`` state.
    """
    if finding.conflicted:
        return CONFLICTED
    state = _confirmation_state_text(finding.confirmation)
    if state is not None:
        return state
    if (
        finding.github_confirmation or finding.github_confirmed_candidate
    ) and (
        finding.github_confirmation != finding.confirmation
        or finding.github_confirmed_candidate != finding.confirmed_candidate
    ):
        return CONFLICTED
    if _RESPONSE_URL.fullmatch(finding.confirmation) is None:
        return UNAVAILABLE
    if finding.confirmed_candidate is None:
        return UNAVAILABLE
    if finding.confirmed_candidate == candidate:
        return CONFIRMED
    return STALE


def _read_json(source: str) -> object:
    """Read one JSON document from a path, or from standard input for ``-``."""
    if source == "-":
        return json.load(sys.stdin)
    return json.loads(Path(source).read_text(encoding="utf-8"))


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


def main(argv: Sequence[str] | None = None) -> int:
    """Run one lookup, recovery or confirmation command and print its JSON."""
    parser = argparse.ArgumentParser(
        prog="review_index.py",
        description="Locate or recover the published PR review index.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    find = commands.add_parser("find", help="Locate the maintained index.")
    find.add_argument("--pr", type=int, required=True)
    find.add_argument("--agreed-id", type=int)
    find.add_argument("--no-edit", action="store_true")
    find.add_argument("pages", nargs="?", default="-")

    rebuild = commands.add_parser("rebuild", help="Rebuild a lost local ledger.")
    rebuild.add_argument("--pr", type=int, required=True)
    rebuild.add_argument("--agreed-id", type=int)
    rebuild.add_argument("--drafts")
    rebuild.add_argument("--evidence")
    rebuild.add_argument("--github-findings")
    rebuild.add_argument("pages", nargs="?", default="-")

    confirm = commands.add_parser(
        "confirmation", help="Report confirmation state for recovered findings."
    )
    confirm.add_argument("--base", required=True)
    confirm.add_argument("--head", required=True)
    confirm.add_argument("findings", nargs="?", default="-")

    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "confirmation":
            candidate = Candidate(arguments.base, arguments.head)
            states = [
                {
                    "source": finding.source,
                    "label": finding.label,
                    "state": confirmation_state(finding, candidate),
                }
                for finding in _findings(_read_json(arguments.findings))
            ]
            print(json.dumps(states, indent=2, sort_keys=True))
            return 0
        pages = _comment_pages(_read_json(arguments.pages))
        if arguments.command == "find":
            lookup = find_index(
                pages,
                arguments.pr,
                agreed_comment_id=arguments.agreed_id,
                can_edit=not arguments.no_edit,
            )
            print(json.dumps(_lookup_payload(lookup), indent=2, sort_keys=True))
            return 0
        lookup = find_index(
            pages, arguments.pr, agreed_comment_id=arguments.agreed_id
        )
        drafts = (
            _drafts(_read_json(arguments.drafts)) if arguments.drafts else ()
        )
        evidence = (
            _evidence(_read_json(arguments.evidence))
            if arguments.evidence
            else ()
        )
        github_payload = (
            _read_json(arguments.github_findings)
            if arguments.github_findings
            else None
        )
        github_findings = (
            _findings(github_payload)
            if github_payload is not None
            else ()
        )
        prior_conflicts = (
            _conflicts(github_payload)
            if github_payload is not None
            else ()
        )
        ledger = rebuild_ledger(
            lookup,
            drafts,
            evidence,
            github_findings,
            prior_conflicts,
        )
        payload = _ledger_payload(ledger)
        payload["lookup"] = _lookup_payload(lookup)
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError) as error:
        print(f"review_index: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())