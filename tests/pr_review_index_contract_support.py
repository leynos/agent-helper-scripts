"""Section-local contract data and checks for the review-index guidance.

The review-index reference and its companion templates are prose, so their
contract is checked by reading the shipped documents. Each modelled rule names
the document and level-2 section that supplies its context; the check requires
the stated sentence there and forbids contrary guidance in that same section.
Keeping the table as data lets the tests delete or invert one rule at a time and
prove that the guard notices.
"""

from __future__ import annotations

from dataclasses import dataclass

from skill_contract_support import normalize, section


@dataclass(frozen=True)
class RuleCitation:
    """One modelled rule, the document section that states it, and its text."""

    document: str
    heading: str | None
    sentence: str


RULE_CITATIONS = {
    "github-authority": RuleCitation(
        "index",
        None,
        "GitHub's PR, issue comments, reviews and review threads are the source"
        " of truth for published findings, dispositions and confirmations.",
    ),
    "scratch-layout": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Use `active/pr-<number>-review/` for the ledger, ownership and unposted"
        " drafts, and `evidence/pr-<number>-review/` for retained logs and"
        " captures.",
    ),
    "find-index": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Find the existing index by the agreed comment ID or the"
        " `<!-- pr-review-index -->` marker.",
    ),
    "verify-ownership": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Verify that the matching comment belongs to this PR and is the"
        " maintained index.",
    ),
    "coordinate-competing": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Coordinate with the index owner when there are competing matches or"
        " the current identity cannot edit the comment.",
    ),
    "rebuild-no-edit": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Pass `--no-edit` to `rebuild` when the current identity cannot edit"
        " the selected index, and coordinate with the index owner before"
        " recovery.",
    ),
    "update-in-place": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Save the index ID and URL after readback and update that comment in"
        " place.",
    ),
    "helper-find": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Run `scripts/review_index.py find` over the saved paginated comment"
        " JSON before creating an index.",
    ),
    "helper-rebuild": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Use `rebuild` after a lost ledger to recover the published rows while"
        " keeping unsent drafts pending.",
    ),
    "helper-confirmation": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Use `confirmation` to report whether each recovered finding's"
        " confirmation still covers the candidate pair.",
    ),
    "helper-unindexed": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Pass any GitHub findings not yet in the index to `rebuild` so"
        " recovery preserves them.",
    ),
    "rebuild-from-github": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "If the ledger is lost, rebuild it from the current GitHub objects and"
        " available local execution evidence.",
    ),
    "preserve-unknown": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Preserve findings whose disposition is unknown.",
    ),
    "label-local-and-pending": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "Label any recovered local result as local and any unsent draft as"
        " pending.",
    ),
    "ambiguous-readback": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "An ambiguous create or edit requires a fresh readback before retrying.",
    ),
    "pr-identity": RuleCitation(
        "index",
        "Maintain the published index",
        "Name the pull request on its own line as `PR: #<number>`, so a lookup"
        " selects the complete number rather than a prefix.",
    ),
    "superseded-link": RuleCitation(
        "index",
        "Maintain the published index",
        "Link any materially superseded finding to its replacement.",
    ),
    "confirmation-candidate": RuleCitation(
        "index",
        "Maintain the published index",
        "A confirmation covers both the base and head of the candidate it"
        " assessed, so a retarget that changes the base invalidates it even"
        " when the head is unchanged.",
    ),
    "finding-label": RuleCitation(
        "index",
        "Maintain the published index",
        "When several findings share one source banner, add a short label after"
        " the permalink; the source and label pair is the finding identity.",
    ),
    "confirmation-cell": RuleCitation(
        "index",
        "Maintain the published index",
        "Write confirmation cells as"
        " `<response permalink> for <base>..<head>; request: <request"
        " permalink>`, `pending`, or `unavailable`",
    ),
    "agreed-id-missing": RuleCitation(
        "index",
        "Maintain the published index",
        "If an agreed index ID is not present, report it and coordinate rather"
        " than selecting another index.",
    ),
    "table-header": RuleCitation(
        "index",
        "Maintain the published index",
        "Recovery rejects an index whose table header is not recognized rather"
        " than returning no findings.",
    ),
    "supplied-evidence": RuleCitation(
        "index",
        "Maintain the published index",
        "When a supplied GitHub finding carries evidence or a candidate-bound"
        " response the index does not, preserve it beside the published state"
        " rather than overwriting the disposition.",
    ),
    "duplicate-reject": RuleCitation(
        "index",
        "Maintain the published index",
        "Reject duplicate supplied finding identities and report competing"
        " request links rather than producing a lossy ledger.",
    ),
    "supplied-difference": RuleCitation(
        "index",
        "Maintain the published index",
        "Report a supplied disposition or candidate that differs from the"
        " published record, and retain an unbound response URL as evidence"
        " without treating it as confirmation.",
    ),
    "confirmation-conflict": RuleCitation(
        "index",
        "Maintain the published index",
        "Report a confirmation conflict when a supplied response or candidate"
        " differs from the published pair, including a bound response edited"
        " to an unbound one.",
    ),
    "edit-route": RuleCitation(
        "index",
        "Find or recover the ledger and index",
        "To update the index in place, select the comment-token whose login"
        " matches the index author, scope it to the PATCH, and read the body"
        " back.",
    ),
    "unindexed-conflict": RuleCitation(
        "index",
        "Maintain the published index",
        "A supplied finding with no index row is retained but reported"
        " conflicted; a supplied record alone never confirms.",
    ),
    "confirmation-note": RuleCitation(
        "index",
        "Maintain the published index",
        "An unrecognized confirmation cell becomes `unavailable` and keeps its"
        " original text as a note",
    ),
    "pending-request-link": RuleCitation(
        "index",
        "Maintain the published index",
        "A pending cell may carry its request link; retain that link without"
        " treating it as a confirmation.",
    ),
    "retain-old-evidence": RuleCitation(
        "index",
        "Maintain the published index",
        "After a push or retarget, retain old evidence for that revision and"
        " check what needs reassessment.",
    ),
    "review-scope": RuleCitation(
        "index",
        "Maintain the published index",
        "Record the reviewer or tool, exact revision, inspected paths,"
        " conclusion and omissions.",
    ),
    "readiness-link": RuleCitation(
        "index",
        "Maintain the published index",
        "publish consequential decisions and link the index in the final"
        " readiness record.",
    ),
    "exact-source-types": RuleCitation(
        "comments",
        "Standalone responses",
        "Issue comments use `#issuecomment-…`, reviews use"
        " `#pullrequestreview-…`, and inline comments use `#discussion_r…`.",
    ),
    "omit-header-without-source": RuleCitation(
        "comments",
        "Standalone responses",
        "For a new question without an antecedent, omit the source header.",
    ),
    "pre-merge-source": RuleCitation(
        "comments",
        "Pre-merge checks",
        "In response to: <pre-merge summary or review permalink>",
    ),
    "pre-merge-index": RuleCitation(
        "comments",
        "Pre-merge checks",
        "Published review index: <issue comment permalink>.",
    ),
    "pre-merge-reciprocal": RuleCitation(
        "comments",
        "Pre-merge checks",
        "In your reply, link each source, each fix or evidence for its"
        " disposition, and the reviewed base/head; identify anything you could"
        " not reassess.",
    ),
    "approval-index": RuleCitation(
        "comments",
        "Final approval request",
        "Published review index: <issue comment permalink>.",
    ),
    "approval-open-items": RuleCitation(
        "comments",
        "Final approval request",
        "Coverage gaps, approved deferrals and pending confirmations:"
        " <links and state>.",
    ),
    "comenq-focused-source": RuleCitation(
        "comenq",
        "Review recovery handoff",
        "In response to: <source permalink>",
    ),
    "comenq-focused-reciprocal": RuleCitation(
        "comenq",
        "Review recovery handoff",
        "In your reply, link the source, the fix or evidence you reviewed, and"
        " the reviewed base/head; identify anything you could not reassess,"
        " and confirm or reject the disposition above.",
    ),
    "comenq-focused-index": RuleCitation(
        "comenq",
        "Review recovery handoff",
        "Published review index: <issue comment permalink>.",
    ),
    "comenq-premerge-source": RuleCitation(
        "comenq",
        "Pre-merge checks reconciliation",
        "In response to: <pre-merge summary or review permalink>",
    ),
    "comenq-premerge-reciprocal": RuleCitation(
        "comenq",
        "Pre-merge checks reconciliation",
        "In your reply, link each source, each fix or evidence for its"
        " disposition, and the reviewed base/head; identify anything you could"
        " not reassess.",
    ),
}

#: Guidance that would contradict a modelled rule if it appeared in the same
#: section. The mutation tests inject each clause to prove the guard notices.
FORBIDDEN_CLAUSES = {
    "coordinate-competing": (
        "create a new index comment",
        "post a competing index",
        "create a duplicate index",
    ),
    "update-in-place": (
        "create a new index comment instead",
        "post a second index",
    ),
    "preserve-unknown": (
        "drop findings whose disposition is unknown",
        "discard unresolved findings",
    ),
    "confirmation-candidate": (
        "a confirmation applies to any candidate",
        "carry the confirmation forward",
    ),
    "exact-source-types": (
        "link the PR homepage",
        "quote the comment id without a permalink",
    ),
}


def review_index_contract(
    index_text: str, comments_text: str, comenq_text: str
) -> None:
    """Require every rule in its governing section, and forbid its contrary.

    Parameters
    ----------
    index_text : str
        Contents of ``skills/pr-babysitting/references/review-index.md``.
    comments_text : str
        Contents of ``skills/pr-babysitting/references/comments.md``.
    comenq_text : str
        Contents of
        ``skills/comenq-coderabbit/references/evidence-and-rehearsal.md``.

    Raises
    ------
    AssertionError
        Raised when a rule's sentence is missing from the document or the
        section that supplies its context, or when that section states a
        forbidden contrary clause.
    """
    documents = {
        "index": index_text,
        "comments": comments_text,
        "comenq": comenq_text,
    }
    for rule, citation in RULE_CITATIONS.items():
        document = documents[citation.document]
        body = (
            normalize(document)
            if citation.heading is None
            else section(document, citation.heading)
        )
        assert normalize(citation.sentence) in body, (
            f"review index must state: {rule}"
        )
        lowered = body.casefold()
        for forbidden in FORBIDDEN_CLAUSES.get(rule, ()):
            assert normalize(forbidden).casefold() not in lowered, (
                f"review index must not state the contrary of: {rule}"
            )