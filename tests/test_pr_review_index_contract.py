"""Behavioural and contract tests for the published review index workflow.

The review-index reference describes a workflow that is executable as a small
model: find the single maintained index across paginated discussion pages,
coordinate competing markers instead of creating a duplicate, rebuild a lost
ledger without promoting drafts, and keep confirmations bound to the candidate
they covered. The tests below exercise those cases and require the shipped
references to keep stating every rule the model depends on.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from pr_review_index_model import (
    ABSENT,
    COMPETING,
    CONFIRMED,
    COORDINATE,
    CREATE,
    FOUND,
    PENDING,
    RULE_CITATIONS,
    STALE,
    UNAVAILABLE,
    UNKNOWN_DISPOSITION,
    UPDATE,
    Comment,
    Draft,
    Finding,
    LocalEvidence,
    build_readiness_record,
    confirmation_state,
    find_review_index,
    permalink_kind,
    readiness_summary,
    rebuild_ledger,
    review_index_contract,
    source_header,
)
from skill_contract_support import mutate_one_clause


SKILLS = Path(__file__).resolve().parents[1] / "skills"
REVIEW = SKILLS / "pr-babysitting"
INDEX = REVIEW / "references" / "review-index.md"
COMMENTS = REVIEW / "references" / "comments.md"


def _prose(path: Path) -> str:
    """Read the shipped text without making assertions depend on wrapping."""
    return " ".join(path.read_text(encoding="utf-8").split())


def _index_comment(comment_id: int, pr_number: int = 326) -> Comment:
    """Build a well-formed published index comment for the given PR."""
    return Comment(
        id=comment_id,
        body=(
            "<!-- pr-review-index -->\n\n"
            f"PR: #{pr_number}\n"
            "Repository: leynos/agent-helper-scripts\n"
            "| Finding | Disposition | Evidence or follow-up | Confirmation |"
        ),
    )


@pytest.mark.parametrize("skill", ["comenq-coderabbit", "pr-babysitting", "sdlc-implementation"])
def test_review_skills_link_the_same_index(skill: str) -> None:
    """Follow each skill's handoff to the same canonical index reference."""
    path = SKILLS / skill / "SKILL.md"
    text = _prose(path)
    relative = (
        "references/review-index.md"
        if skill == "pr-babysitting"
        else "../pr-babysitting/references/review-index.md"
    )
    assert f"]({relative})" in text
    assert (path.parent / relative).resolve() == INDEX


def test_standalone_templates_request_reciprocal_traceability() -> None:
    """The outbound examples name their sources and ask for reviewed scope."""
    text = _prose(COMMENTS)
    standalone = text.split("## Standalone responses", 1)[1].split("## Pre-merge checks", 1)[0]
    assert standalone.count("In response to:") >= 3
    for fragment in (
        "#issuecomment-…",
        "#pullrequestreview-…",
        "#discussion_r…",
        "link the source permalink",
        "reviewed candidate",
        "findings you could not reassess",
    ):
        assert fragment in standalone


def test_lost_local_ledger_remains_subordinate_to_published_evidence() -> None:
    """Recovery preserves unresolved findings and keeps unsent material local."""
    text = _prose(INDEX)
    for fragment in (
        "source of truth for published findings",
        "<!-- pr-review-index -->",
        "rebuild it from the current GitHub objects",
        "Preserve findings whose disposition is unknown.",
        "any unsent draft as pending.",
        "retain old evidence for that revision",
    ):
        assert fragment in text


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        ([[], []], ABSENT),
        ([[Comment(1, "an ordinary comment")], []], ABSENT),
        ([], ABSENT),
        ([[], [_index_comment(7)]], FOUND),
        ([[_index_comment(7), _index_comment(8)], []], COMPETING),
        ([[], [_index_comment(7), _index_comment(8)]], COMPETING),
    ],
    ids=[
        "empty-pages",
        "no-index-marker",
        "no-pages",
        "index-on-a-later-page",
        "two-indexes-on-one-page",
        "two-indexes-across-pages",
    ],
)
def test_find_review_index_across_paginated_pages(
    pages: Sequence[Sequence[Comment]], expected: str
) -> None:
    """Zero, one and multiple markers behave the same on any page."""
    lookup = find_review_index(pages, pr_number=326)
    assert lookup.state == expected
    if expected == ABSENT:
        assert lookup.action == CREATE
    elif expected == FOUND:
        assert lookup.action == UPDATE
    else:
        assert lookup.action == COORDINATE
        assert lookup.comment is None


def test_index_marker_for_another_pr_is_not_adopted() -> None:
    """A matching marker cannot be reused when it names a different PR."""
    lookup = find_review_index([[_index_comment(7, pr_number=999)]], pr_number=326)
    assert lookup.state == ABSENT
    assert lookup.action == CREATE


def test_agreed_comment_id_resolves_competing_markers() -> None:
    """The agreed ID selects the maintained index instead of duplicating it."""
    lookup = find_review_index(
        [[_index_comment(7), _index_comment(8)]],
        pr_number=326,
        agreed_comment_id=8,
    )
    assert lookup.state == FOUND
    assert lookup.action == UPDATE
    assert lookup.comment is not None
    assert lookup.comment.id == 8


def test_uneditable_index_is_coordinated_not_duplicated() -> None:
    """An identity that cannot edit the index must not create a rival one."""
    lookup = find_review_index([[_index_comment(7)]], pr_number=326, can_edit=False)
    assert lookup.state == FOUND
    assert lookup.action == COORDINATE


def test_lost_ledger_rebuild_preserves_unknown_findings_and_pending_drafts() -> None:
    """Recovery keeps unresolved findings, pending drafts and revision evidence."""
    head = "a" * 40
    findings = [
        Finding(source="https://example.test/pull/1#discussion_r1"),
        Finding(
            source="https://example.test/pull/1#issuecomment-2",
            disposition="fixed",
            evidence="commit abc123",
            confirmation="https://example.test/pull/1#issuecomment-3",
            confirmed_head=head,
        ),
    ]
    drafts = [
        Draft("unposted acknowledgement"),
        Draft("published reply", published_url="https://example.test/pull/1#issuecomment-4"),
    ]
    evidence = [
        LocalEvidence(revision=head, summary="gates passed"),
        LocalEvidence(revision="b" * 40, summary="spelling failed"),
    ]
    ledger = rebuild_ledger(findings, drafts, evidence)
    assert [finding.disposition for finding in ledger.findings] == [
        UNKNOWN_DISPOSITION,
        "fixed",
    ]
    assert [draft.body for draft in ledger.pending_drafts] == [
        "unposted acknowledgement"
    ]
    assert [item.revision for item in ledger.evidence] == [head, "b" * 40]
    retained = " ".join(item.summary for item in ledger.evidence)
    assert "unposted acknowledgement" not in retained
    assert "published reply" not in retained


def test_confirmation_is_bound_to_the_candidate_it_covered() -> None:
    """An approval for one head never transfers to a later candidate."""
    confirmed_head = "a" * 40
    finding = Finding(
        source="https://example.test/pull/1#pullrequestreview-1",
        disposition="fixed",
        confirmation="https://example.test/pull/1#issuecomment-2",
        confirmed_head=confirmed_head,
    )
    assert confirmation_state(finding, confirmed_head) == CONFIRMED
    assert confirmation_state(finding, "b" * 40) == STALE
    assert confirmation_state(Finding("source"), "b" * 40) == UNAVAILABLE
    assert confirmation_state(Finding("source", confirmation=PENDING), "b" * 40) == PENDING


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://github.com/o/r/issues/1#issuecomment-2", "issue-comment"),
        ("https://github.com/o/r/pull/1#pullrequestreview-2", "review"),
        ("https://github.com/o/r/pull/1#discussion_r2", "inline-comment"),
        ("https://github.com/o/r/pull/1", "other"),
    ],
)
def test_permalink_kind_matches_the_github_object(url: str, kind: str) -> None:
    """A response keeps the exact URL type of the object it answers."""
    assert permalink_kind(url) == kind


def test_standalone_header_omits_a_source_for_a_new_question() -> None:
    """New questions carry no invented antecedent."""
    assert source_header([]) == ()
    assert source_header(
        [
            "https://github.com/o/r/issues/1#issuecomment-2",
            "https://github.com/o/r/pull/1#pullrequestreview-3",
        ]
    ) == (
        "In response to: https://github.com/o/r/issues/1#issuecomment-2",
        "In response to: https://github.com/o/r/pull/1#pullrequestreview-3",
    )


def test_readiness_record_links_index_and_states_open_items() -> None:
    """The closeout record navigates from the index to every outstanding item."""
    record = build_readiness_record(
        index_url="https://github.com/o/r/pull/1#issuecomment-9",
        head="c" * 40,
        coverage_gaps=("docs review pending",),
        deferrals=("follow-up #9",),
        pending_confirmations=("https://github.com/o/r/pull/1#issuecomment-8",),
    )
    summary = readiness_summary(record)
    assert record.index_url in summary
    assert record.head in summary
    assert "docs review pending" in summary
    assert "follow-up #9" in summary
    assert "#issuecomment-8" in summary


def test_users_guide_documents_the_published_index() -> None:
    """Operators can find the index, ledger and response rules in the guide."""
    guide = _prose(Path(__file__).resolve().parents[1] / "docs/users-guide.md")
    section = guide.split("### Review index and scratch ledger", 1)[1].split(
        "### Conflicted or outdated PRs", 1
    )[0]
    for fragment in (
        "<!-- pr-review-index -->",
        "local scratch ledger",
        "In response to:",
        "coverage gaps",
        "pending confirmations",
        "v0-3-0-migration-guide.md#review-index-and-source-linked-responses",
    ):
        assert fragment in section


def test_review_references_state_every_modelled_rule() -> None:
    """The model cannot enforce a rule the shipped references no longer state."""
    review_index_contract(
        INDEX.read_text(encoding="utf-8"),
        COMMENTS.read_text(encoding="utf-8"),
    )


@pytest.mark.parametrize(
    ("rule", "sentence"),
    RULE_CITATIONS.items(),
    ids=list(RULE_CITATIONS),
)
def test_contract_notices_a_removed_rule(rule: str, sentence: str) -> None:
    """Deleting any cited sentence makes the contract fail with its rule name."""
    index_text = INDEX.read_text(encoding="utf-8")
    comments_text = COMMENTS.read_text(encoding="utf-8")
    if sentence in " ".join(index_text.split()):
        index_text = mutate_one_clause(index_text, sentence, "")
    else:
        comments_text = mutate_one_clause(comments_text, sentence, "")
    with pytest.raises(AssertionError, match=rule):
        review_index_contract(index_text, comments_text)