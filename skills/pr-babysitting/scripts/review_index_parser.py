#!/usr/bin/env python3
"""Parse the published review-index Markdown table.

The parser validates the table syntax, source identity and confirmation cell
before returning immutable :class:`review_index_types.Finding` records. It
performs no GitHub access or reconciliation.
"""

from __future__ import annotations

from collections.abc import Sequence
import re

from review_index_states import confirmation_state_text
from review_index_types import (
    PENDING,
    UNAVAILABLE,
    UNKNOWN,
    Candidate,
    Finding,
    is_response_url,
)


TABLE_HEADER = ("finding", "disposition", "evidence or follow-up", "confirmation")


_SEPARATOR = re.compile(r":?-{3,}:?")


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


def _trim_closing_pipe(body: str) -> str:
    """Remove a final unescaped pipe while preserving an escaped one."""
    if not body.endswith("|"):
        return body
    backslashes = len(body[:-1]) - len(body[:-1].rstrip("\\"))
    if backslashes % 2 == 0:
        return body[:-1]
    return body


def cells(line: str) -> list[str] | None:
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
    body = _trim_closing_pipe(body)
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


def outside_fences(body: str) -> str:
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
        url = link.group("url")
        if not is_response_url(url):
            return None
        return url, link.group("label").strip()
    if text.startswith("http"):
        parts = text.split(None, 1)
        if not is_response_url(parts[0]):
            return None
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
    state = confirmation_state_text(text)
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
        url = match.group("url")
        if not is_response_url(url):
            return UNAVAILABLE, None, None, text
        return (
            url,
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
    for line in outside_fences(body).splitlines():
        row_cells = cells(line)
        if row_cells is None:
            if seen_header:
                break
            continue
        if tuple(cell.casefold() for cell in row_cells[:4]) == TABLE_HEADER:
            seen_header = True
            continue
        if not seen_header or _is_separator(row_cells):
            continue
        findings.append(row_finding(row_cells, seen_sources, line))
    if not seen_header:
        raise ValueError("index table header not recognized")
    return tuple(findings)


def row_finding(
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
