#!/usr/bin/env python3
"""Immutable record types shared by the review-index helper.

The types in this module carry no Markdown parsing, rendering or
reconciliation behaviour. They distinguish the published review index from
the observations retained across a handoff, so policy code can decide what
must be reconciled. ``is_response_url`` lives here because every adapter that
builds a source or response identity applies the same URL rule.
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import re
from urllib.parse import urlsplit


ABSENT = "absent"
"""The lookup found no published index."""

FOUND = "found"
"""The lookup found exactly one index the caller may use."""

COMPETING = "competing"
"""The lookup found more than one possible index."""

AGREED_MISSING = "agreed-missing"
"""The agreed index comment ID was not found."""

CREATE = "create"
"""No index exists; the coordinator may create one."""

UPDATE = "update"
"""One editable index exists; the coordinator may update it."""

COORDINATE = "coordinate"
"""Recovery must coordinate with the index owner before writing."""

CONFIRMED = "confirmed"
"""A confirmation covers the candidate under assessment."""

CONFLICTED = "conflicted"
"""Retained evidence disagrees with the published row, or the row is missing."""

PENDING = "pending"
"""The published confirmation is still pending."""

STALE = "stale"
"""A confirmation covers a different candidate pair."""

UNAVAILABLE = "unavailable"
"""The published confirmation is unavailable or unreadable."""

UNKNOWN = "unknown"
"""A published disposition or supplemental record is unresolved."""

_RESPONSE_URL = re.compile(r"https?://[^\s()<>]+")

_HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def _valid_host(hostname: str) -> bool:
    """Return whether a parsed hostname is a DNS name or an IP literal.

    A DNS name uses dot-separated labels of letters, digits and inner
    hyphens. An all-numeric host must be a valid IPv4 address, and a host
    containing a colon must be a valid IPv6 address.
    """
    if ":" in hostname:
        try:
            ipaddress.IPv6Address(hostname)
        except ValueError:
            return False
        return True
    labels = hostname.split(".")
    if all(label.isdigit() for label in labels):
        try:
            ipaddress.IPv4Address(hostname)
        except ValueError:
            return False
        return True
    return all(_HOST_LABEL.fullmatch(label) is not None for label in labels)


def is_response_url(value: str) -> bool:
    """Return whether a value is one complete supported response URL.

    Parameters
    ----------
    value : str
        Candidate response permalink or source token.

    Returns
    -------
    bool
        True when the whole value is an ``http`` or ``https`` URL with a
        valid host and port, without whitespace, angle brackets or
        parentheses. A malformed token such as ``http-not-a-link``, a
        hostless URL such as ``https:///pull/326``, a non-numeric or
        out-of-range port, and an invalid DNS or IP host are rejected: a
        finding must keep a source the reader can follow.
    """
    if _RESPONSE_URL.fullmatch(value) is None:
        return False
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError:
        return False
    return bool(parsed.hostname) and _valid_host(parsed.hostname)


@dataclass(frozen=True)
class Candidate:
    """A review candidate identified by its base and head commits.

    Attributes
    ----------
    base : str
        Full base commit SHA the review covers.
    head : str
        Full head commit SHA the review covers.
    """

    base: str
    head: str


@dataclass(frozen=True)
class ConfirmationPair:
    """A response permalink retained with the candidate it covered.

    Attributes
    ----------
    url : str
        Supported response permalink.
    candidate : Candidate | None
        Candidate the response covered, or None when the response was
        recorded without a candidate.
    """

    url: str
    candidate: Candidate | None = None


@dataclass(frozen=True)
class Comment:
    """One issue comment from a GitHub discussion listing.

    Attributes
    ----------
    id : int
        GitHub issue-comment ID.
    body : str
        Markdown body returned by the issue-comment API.
    """

    id: int
    body: str


@dataclass(frozen=True)
class Finding:
    """One finding with its published row and retained observations.

    Published fields describe the maintained index row. The ``github_``
    fields retain observations from earlier GitHub reads or handoffs that
    must survive recovery even when the published row does not carry them.
    A consumer must not report a candidate as confirmed while ``conflicted``
    or ``missing_index_row`` is true; the confirmation state function
    enforces that rule.

    Attributes
    ----------
    source : str
        Published finding permalink; with ``label`` it forms the identity.
    label : str
        Short label distinguishing findings that share one source banner.
    disposition : str
        Published disposition, authoritative when an index row exists.
    evidence : str
        Published evidence or follow-up text.
    confirmation : str
        Published confirmation cell: ``pending``, ``unavailable`` or a
        supported response permalink.
    confirmed_candidate : Candidate | None
        Candidate bound by the published confirmation, when it binds one.
    request : str | None
        Published request link.
    confirmation_notes : tuple[str, ...]
        Published notes recovered from unrecognized confirmation cells.
    github_evidence : tuple[str, ...]
        Retained evidence observations from earlier GitHub reads.
    github_dispositions : tuple[str, ...]
        Retained supplied dispositions that differed from a published row.
    github_requests : tuple[str, ...]
        Retained competing request links.
    github_confirmations : tuple[ConfirmationPair, ...]
        Retained response pairs from earlier reads or handoffs.
    github_confirmation : str
        Primary retained response URL or auxiliary state from a handoff.
    github_confirmed_candidate : Candidate | None
        Candidate bound to ``github_confirmation`` when it was bound.
    conflicted : bool
        True when retained confirmation evidence disagrees with the published
        row. It persists across handoffs until the evidence is reconciled.
    missing_index_row : bool
        True when the finding had no matching index row. A restored matching
        row clears this blocker; a genuine ``conflicted`` flag remains.

    Notes
    -----
    Published row fields are ``source``, ``label``, ``disposition``,
    ``evidence``, ``confirmation``, ``confirmed_candidate``, ``request`` and
    ``confirmation_notes``. The ``github_*`` fields are retained observations;
    they are evidence to reconcile and never an authoritative replacement for
    the row. A consumer must not report the finding as confirmed while
    ``conflicted`` or ``missing_index_row`` is true.

    ``merge_pair`` may fill empty ``evidence`` and ``request`` values from the
    supplied finding and unions supplied ``confirmation_notes`` with the
    published notes. ``ledger_payload`` emits those enriched values unchanged,
    so the recovered fields are not always an exact readback of the maintained
    index row.
    """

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
    missing_index_row: bool = False

    @property
    def key(self) -> tuple[str, str]:
        """Return the stable identity of this finding within its source."""
        return (self.source, self.label)


@dataclass(frozen=True)
class Draft:
    """A local draft with its published permalink, when one exists.

    Attributes
    ----------
    body : str
        Draft comment body.
    published_url : str | None
        Permalink once the draft was published, or None while it is pending.
    """

    body: str
    published_url: str | None = None


@dataclass(frozen=True)
class LocalEvidence:
    """A local execution record tied to the revision it covers.

    Attributes
    ----------
    revision : str
        Commit or revision the evidence covers.
    summary : str
        Short execution result or command summary.
    """

    revision: str
    summary: str


@dataclass(frozen=True)
class IndexLookup:
    """The index the coordinator found and the action it should take.

    Attributes
    ----------
    state : str
        One of ``absent``, ``found``, ``competing`` or ``agreed-missing``.
    action : str
        One of ``create``, ``update`` or ``coordinate``.
    comment : Comment | None
        Selected index comment when exactly one usable index exists.
    matches : tuple[Comment, ...]
        Every index comment considered during the lookup.
    """

    state: str
    action: str
    comment: Comment | None
    matches: tuple[Comment, ...]


@dataclass(frozen=True)
class Conflict:
    """One reconciliation conflict, before it is rendered as a message.

    Attributes
    ----------
    finding : Finding
        Finding whose published row and retained evidence disagree.
    kind : str
        Conflict rule that produced the record: ``unavailable``,
        ``unavailable-aux``, ``differing``, ``competing-supplied``,
        ``retained-aux``, ``disposition``, ``notes``, ``request`` or
        ``request-missing``.
    supplied : str
        Supplied value the rule examined, when the rule names one.
    supplied_candidate : Candidate | None
        Candidate attached to ``supplied``, when any.
    published : str
        Published value the supplied value was compared with.
    published_candidate : Candidate | None
        Candidate attached to ``published``, when any.
    other : str
        Second supplied value for a competing-pair rule.
    other_candidate : Candidate | None
        Candidate attached to ``other``, when any.
    row_notes : tuple[str, ...]
        Published confirmation notes for the notes rule.
    new_notes : tuple[str, ...]
        Supplied confirmation notes for the notes rule.
    """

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
class RecoveredLedger:
    """The findings, drafts and retained evidence after recovery.

    Attributes
    ----------
    findings : tuple[Finding, ...]
        Recovered findings in GitHub order, then index-only rows.
    pending_drafts : tuple[Draft, ...]
        Drafts without a published permalink.
    evidence : tuple[LocalEvidence, ...]
        Retained local execution records.
    conflicts : tuple[Conflict, ...]
        Structured conflicts produced by this recovery.
    prior_conflicts : tuple[str, ...]
        Opaque conflict messages carried by a full-ledger handoff. They are
        preserved verbatim for operator context; matching uses the structured
        ``conflicts`` records instead.
    posted_drafts : tuple[Draft, ...]
        Drafts that already carry a published permalink.
    """

    findings: tuple[Finding, ...]
    pending_drafts: tuple[Draft, ...]
    evidence: tuple[LocalEvidence, ...]
    conflicts: tuple[Conflict, ...] = ()
    prior_conflicts: tuple[str, ...] = ()
    posted_drafts: tuple[Draft, ...] = ()