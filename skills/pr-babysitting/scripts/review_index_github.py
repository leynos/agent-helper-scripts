#!/usr/bin/env python3
"""Read and recover the published review index from GitHub comments."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
import re

from review_index_domain import (
    ABSENT,
    AGREED_MISSING,
    COMPETING,
    COORDINATE,
    CREATE,
    FOUND,
    PENDING,
    UNKNOWN,
    UNAVAILABLE,
    UPDATE,
    Candidate,
    Comment,
    Draft,
    Finding,
    IndexLookup,
    LocalEvidence,
    RecoveredLedger,
    _confirmation_state_text,
    merge_findings,
)


INDEX_MARKER = "<!-- pr-review-index -->"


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


_FENCE_OPEN = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")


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
