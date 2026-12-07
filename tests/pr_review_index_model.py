"""Executable specification of the documented review-index workflow.

The review-index reference states how a babysitter finds one published index
comment across paginated discussion pages, when competing markers must be
coordinated rather than duplicated, and how a lost local ledger is rebuilt
without promoting drafts or stale confirmations. This module restates those
rules so the contract tests can exercise zero, one and many markers, lost
ledger recovery and candidate-bound confirmations by name instead of matching
sentences.

It is a specification rehearsal, not skill enforcement. Every rule the model
depends on appears in :data:`RULE_CITATIONS` with the shipped sentence that
states it; the contract tests require those sentences in the references and
delete each one in turn to prove the guard notices. Nothing here talks to
GitHub, runs Git or changes a PR.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from skill_contract_support import normalize


INDEX_MARKER = "<!-- pr-review-index -->"

ABSENT = "absent"
FOUND = "found"
COMPETING = "competing"

CREATE = "create"
UPDATE = "update"
COORDINATE = "coordinate"

CONFIRMED = "confirmed"
PENDING = "pending"
STALE = "stale"
UNAVAILABLE = "unavailable"
UNKNOWN_DISPOSITION = "unknown"

LookupState = Literal["absent", "found", "competing"]
IndexAction = Literal["create", "update", "coordinate"]
ConfirmationState = Literal["confirmed", "pending", "stale", "unavailable"]

#: The shipped sentence that states each rule the model enforces. The
#: contract tests require every one in the review references and delete each
#: in turn, so a model rule cannot outlive the text that states it.
RULE_CITATIONS = {
    "find-index": (
        "Find the existing index by the agreed comment ID or the"
        " `<!-- pr-review-index -->` marker."
    ),
    "verify-ownership": (
        "Verify that the matching comment belongs to this PR and is the"
        " maintained index."
    ),
    "coordinate-competing": (
        "Coordinate with the index owner when there are competing matches or"
        " the current identity cannot edit the comment."
    ),
    "rebuild-from-github": (
        "If the ledger is lost, rebuild it from the current GitHub objects and"
        " available local execution evidence."
    ),
    "preserve-unknown": "Preserve findings whose disposition is unknown.",
    "label-local-and-pending": (
        "Label any recovered local result as local and any unsent draft as"
        " pending."
    ),
    "confirmation-candidate": "Confirmations carry the candidate they covered.",
    "retain-old-evidence": (
        "After a push or retarget, retain old evidence for that revision and"
        " check what needs reassessment."
    ),
    "exact-source-types": (
        "Issue comments use `#issuecomment-…`, reviews use"
        " `#pullrequestreview-…`, and inline comments use `#discussion_r…`."
    ),
    "omit-header-without-source": (
        "For a new question without an antecedent, omit the source header."
    ),
}


@dataclass(frozen=True)
class Comment:
    """One issue comment in a paginated GitHub discussion listing."""

    id: int
    body: str
    author: str = "coderabbitai[bot]"


@dataclass(frozen=True)
class IndexLookup:
    """The index the coordinator found and the action it should take."""

    state: LookupState
    action: IndexAction
    comment: Comment | None
    matches: tuple[Comment, ...]


@dataclass(frozen=True)
class Finding:
    """One published finding and its separately tracked confirmation."""

    source: str
    disposition: str = UNKNOWN_DISPOSITION
    evidence: str = ""
    confirmation: str = UNAVAILABLE
    confirmed_head: str | None = None


@dataclass(frozen=True)
class Draft:
    """An unposted local draft and, when known, its published permalink."""

    body: str
    published_url: str | None = None


@dataclass(frozen=True)
class LocalEvidence:
    """A local execution record tied to the revision it actually covers."""

    revision: str
    summary: str


@dataclass(frozen=True)
class RecoveredLedger:
    """The published findings, pending drafts and retained evidence."""

    findings: tuple[Finding, ...]
    pending_drafts: tuple[Draft, ...]
    evidence: tuple[LocalEvidence, ...]


@dataclass(frozen=True)
class ReadinessRecord:
    """The closeout record that links the index and states open items."""

    index_url: str
    head: str
    coverage_gaps: tuple[str, ...]
    deferrals: tuple[str, ...]
    pending_confirmations: tuple[str, ...]


def _belongs_to_pr(comment: Comment, pr_number: int) -> bool:
    """Return whether a comment names this PR rather than another one."""
    return f"PR: #{pr_number}" in comment.body or f"/pull/{pr_number}" in comment.body


def review_index_contract(index_text: str, comments_text: str) -> None:
    """Require the shipped references to state every rule the model enforces.

    Parameters
    ----------
    index_text : str
        Contents of ``skills/pr-babysitting/references/review-index.md``.
    comments_text : str
        Contents of ``skills/pr-babysitting/references/comments.md``.

    Raises
    ------
    AssertionError
        Raised when a rule's sentence is missing from the references.
    """
    prose = normalize(index_text + "\n" + comments_text)
    for rule, sentence in RULE_CITATIONS.items():
        assert normalize(sentence) in prose, f"review index must state: {rule}"


def find_review_index(
    pages: Sequence[Sequence[Comment]],
    *,
    pr_number: int,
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
        if INDEX_MARKER in comment.body and _belongs_to_pr(comment, pr_number)
    ]
    if agreed_comment_id is not None:
        agreed = [comment for comment in indexes if comment.id == agreed_comment_id]
        if len(agreed) == 1:
            return IndexLookup(
                state=FOUND,
                action=UPDATE if can_edit else COORDINATE,
                comment=agreed[0],
                matches=tuple(indexes),
            )
    if not indexes:
        return IndexLookup(state=ABSENT, action=CREATE, comment=None, matches=())
    if len(indexes) > 1:
        return IndexLookup(
            state=COMPETING, action=COORDINATE, comment=None, matches=tuple(indexes)
        )
    return IndexLookup(
        state=FOUND,
        action=UPDATE if can_edit else COORDINATE,
        comment=indexes[0],
        matches=tuple(indexes),
    )


def rebuild_ledger(
    published_findings: Iterable[Finding],
    drafts: Iterable[Draft],
    local_evidence: Iterable[LocalEvidence],
) -> RecoveredLedger:
    """Rebuild the local ledger from GitHub objects and retained records.

    Published findings keep their disposition, including an unknown one.
    Drafts without a published permalink remain pending and never become
    evidence; local records retain the revision they cover.

    Parameters
    ----------
    published_findings : Iterable[Finding]
        Findings recovered from the current GitHub objects.
    drafts : Iterable[Draft]
        Local drafts, each carrying its published permalink when it has one.
    local_evidence : Iterable[LocalEvidence]
        Retained local execution records and the revision each covers.

    Returns
    -------
    RecoveredLedger
        The rebuilt findings, pending drafts and retained evidence.
    """
    return RecoveredLedger(
        findings=tuple(published_findings),
        pending_drafts=tuple(
            draft for draft in drafts if draft.published_url is None
        ),
        evidence=tuple(local_evidence),
    )


def confirmation_state(finding: Finding, head: str) -> ConfirmationState:
    """Return the confirmation state for the candidate being assessed.

    Parameters
    ----------
    finding : Finding
        The finding whose confirmation is being read.
    head : str
        Full SHA of the candidate under assessment.

    Returns
    -------
    ConfirmationState
        ``confirmed`` only for the candidate the confirmation covered;
        ``stale`` when it covered another candidate; otherwise the recorded
        ``pending`` or ``unavailable`` state.
    """
    if finding.confirmed_head is None:
        return PENDING if finding.confirmation == PENDING else UNAVAILABLE
    if finding.confirmed_head == head:
        return CONFIRMED
    return STALE


def source_header(sources: Sequence[str]) -> tuple[str, ...]:
    """Render one source line per permalink, or none for a new question.

    Parameters
    ----------
    sources : Sequence[str]
        Exact permalinks of the objects the response answers.

    Returns
    -------
    tuple[str, ...]
        One ``In response to:`` line per source, in the given order.
    """
    return tuple(f"In response to: {source}" for source in sources)


def permalink_kind(url: str) -> str:
    """Classify a GitHub permalink by the exact object it addresses.

    Parameters
    ----------
    url : str
        Candidate permalink.

    Returns
    -------
    str
        ``issue-comment``, ``review``, ``inline-comment``, or ``other``.
    """
    for fragment, kind in (
        ("#issuecomment-", "issue-comment"),
        ("#pullrequestreview-", "review"),
        ("#discussion_r", "inline-comment"),
    ):
        if fragment in url:
            return kind
    return "other"


def build_readiness_record(
    *,
    index_url: str,
    head: str,
    coverage_gaps: Iterable[str] = (),
    deferrals: Iterable[str] = (),
    pending_confirmations: Iterable[str] = (),
) -> ReadinessRecord:
    """Build the closeout record that links the index and states open items.

    Parameters
    ----------
    index_url : str
        Permalink of the maintained published review index.
    head : str
        Full SHA of the accepted candidate.
    coverage_gaps : Iterable[str], optional
        Known review-scope gaps. Defaults to no gaps.
    deferrals : Iterable[str], optional
        Authorized deferrals and their follow-up links. Defaults to none.
    pending_confirmations : Iterable[str], optional
        Confirmation requests still awaiting a substantive answer. Defaults to
        none.

    Returns
    -------
    ReadinessRecord
        The candidate-bound readiness record.
    """
    return ReadinessRecord(
        index_url=index_url,
        head=head,
        coverage_gaps=tuple(coverage_gaps),
        deferrals=tuple(deferrals),
        pending_confirmations=tuple(pending_confirmations),
    )


def readiness_summary(record: ReadinessRecord) -> str:
    """Render the readiness record as the navigable text the PR publishes.

    Parameters
    ----------
    record : ReadinessRecord
        The record to render.

    Returns
    -------
    str
        One line linking the index and naming the candidate and open items.
    """
    gaps = ", ".join(record.coverage_gaps) or "none"
    deferrals = ", ".join(record.deferrals) or "none"
    pending = ", ".join(record.pending_confirmations) or "none"
    return (
        f"Review index: {record.index_url}. Candidate: {record.head}. "
        f"Coverage gaps: {gaps}. Approved deferrals: {deferrals}. "
        f"Pending confirmations: {pending}."
    )