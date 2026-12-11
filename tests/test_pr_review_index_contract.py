"""Contract tests for the published review index guidance.

The review-index reference and its companion templates are prose. These tests
require each rule in the section that governs it, forbid contrary guidance in
that section, and pin the response templates and documentation anchors. The
executable lookup and recovery logic is tested at its shipped helper boundary
in the `test_review_index_*` modules and `test_review_index_gh_boundary.py`.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from pr_review_index_contract_support import (
    FORBIDDEN_CLAUSES,
    RULE_CITATIONS,
    review_index_contract,
)
from skill_contract_support import (
    fenced_request,
    mutate_one_clause,
    raw_section,
)


ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
REVIEW = SKILLS / "pr-babysitting"
INDEX = REVIEW / "references" / "review-index.md"
COMMENTS = REVIEW / "references" / "comments.md"
COMENQ = SKILLS / "comenq-coderabbit" / "references" / "evidence-and-rehearsal.md"
GUIDE = ROOT / "docs" / "users-guide.md"
MIGRATION = ROOT / "docs" / "v0-3-0-migration-guide.md"


def _text(path: Path) -> str:
    """Read one shipped document."""
    return path.read_text(encoding="utf-8")


def _documents() -> dict[str, str]:
    """Read the three documents the index contract covers."""
    return {
        "index": _text(INDEX),
        "comments": _text(COMMENTS),
        "comenq": _text(COMENQ),
    }


def _insert_into_section(markdown: str, heading: str, clause: str) -> str:
    """Append a contrary clause inside one level-2 section's body."""
    body = raw_section(markdown, heading)
    return markdown.replace(body, body + "\n" + clause + "\n", 1)


def _remove_citation(markdown: str, heading: str | None, sentence: str) -> str:
    """Delete one cited sentence from the document or its governing section."""
    if heading is None:
        return mutate_one_clause(markdown, sentence, "")
    body = raw_section(markdown, heading)
    return markdown.replace(body, mutate_one_clause(body, sentence, ""), 1)


def _slug(heading: str) -> str:
    """Return the GitHub anchor for a Markdown heading."""
    cleaned = re.sub(r"[^a-z0-9 -]", "", heading.lower())
    return cleaned.replace(" ", "-")


@pytest.mark.parametrize(
    "skill", ["comenq-coderabbit", "pr-babysitting", "sdlc-implementation"]
)
def test_review_skills_link_the_same_index(skill: str) -> None:
    """Follow each skill's handoff to the same canonical index reference."""
    path = SKILLS / skill / "SKILL.md"
    text = " ".join(_text(path).split())
    relative = (
        "references/review-index.md"
        if skill == "pr-babysitting"
        else "../pr-babysitting/references/review-index.md"
    )
    assert f"]({relative})" in text
    assert (path.parent / relative).resolve() == INDEX


def test_review_references_state_every_modelled_rule() -> None:
    """Each shipped rule remains in the section that supplies its context."""
    documents = _documents()
    review_index_contract(
        documents["index"], documents["comments"], documents["comenq"]
    )


@pytest.mark.parametrize("rule", list(RULE_CITATIONS))
def test_contract_notices_a_removed_rule(rule: str) -> None:
    """Deleting any cited sentence makes the contract fail with its rule name."""
    citation = RULE_CITATIONS[rule]
    documents = _documents()
    documents[citation.document] = _remove_citation(
        documents[citation.document], citation.heading, citation.sentence
    )
    with pytest.raises(AssertionError, match=rule):
        review_index_contract(
            documents["index"], documents["comments"], documents["comenq"]
        )


def test_contract_notices_a_rule_moved_out_of_its_section() -> None:
    """A clause in the wrong section no longer supplies its context."""
    citation = RULE_CITATIONS["update-in-place"]
    mutated = mutate_one_clause(_text(INDEX), citation.sentence, "", move=True)
    with pytest.raises(AssertionError, match="update-in-place"):
        review_index_contract(mutated, _text(COMMENTS), _text(COMENQ))


@pytest.mark.parametrize(
    ("rule", "clause"),
    [
        (rule, clause)
        for rule, clauses in FORBIDDEN_CLAUSES.items()
        for clause in clauses
    ],
    ids=[
        f"{rule}:{index}"
        for rule, clauses in FORBIDDEN_CLAUSES.items()
        for index, _ in enumerate(clauses)
    ],
)
def test_contract_notices_a_contrary_rule(rule: str, clause: str) -> None:
    """Contrary guidance inside the governing section fails the contract."""
    citation = RULE_CITATIONS[rule]
    assert citation.heading is not None
    documents = _documents()
    documents[citation.document] = _insert_into_section(
        documents[citation.document], citation.heading, clause
    )
    with pytest.raises(AssertionError, match="contrary"):
        review_index_contract(
            documents["index"], documents["comments"], documents["comenq"]
        )


def test_standalone_templates_open_with_their_sources() -> None:
    """Each standalone template puts its source before the CodeRabbit mention."""
    text = _text(COMMENTS)
    standalone = text.split("## Standalone responses", 1)[1].split(
        "## Review-banner findings", 1
    )[0]
    banner = text.split("## Review-banner findings", 1)[1].split(
        "## Pre-merge checks", 1
    )[0]
    for section_text in (standalone, banner):
        fences = re.findall(r"^```text\n(.*?)^```", section_text, re.M | re.S)
        assert fences, "each response section must ship a template"
        for fence in fences:
            assert fence.index("In response to:") < fence.index("@coderabbitai")


def test_pre_merge_template_links_source_index_and_candidate() -> None:
    """A copied pre-merge reconciliation carries its source, index and head."""
    template = fenced_request(_text(COMMENTS), "Pre-merge checks")
    for field in (
        "In response to: <pre-merge summary or review permalink>",
        "Published review index: <issue comment permalink>.",
        "link each source, each fix or evidence for its disposition",
        "identify anything you could not reassess",
    ):
        assert field in template


def test_final_approval_template_names_index_and_open_items() -> None:
    """The readiness template links the index and states every open item."""
    template = fenced_request(_text(COMMENTS), "Final approval request")
    for field in (
        "Published review index: <issue comment permalink>.",
        "Coverage gaps, approved deferrals and pending confirmations:",
        "Published head: <full SHA>; base: <full SHA>.",
    ):
        assert field in template


@pytest.mark.parametrize(
    ("heading", "fields"),
    [
        (
            "Review recovery handoff",
            (
                "In response to: <source permalink>",
                "link the source, the fix or evidence you reviewed",
                "confirm or reject the disposition above",
                "Published review index: <issue comment permalink>.",
            ),
        ),
        (
            "Pre-merge checks reconciliation",
            (
                "In response to: <pre-merge summary or review permalink>",
                "each fix or evidence for its disposition",
            ),
        ),
    ],
)
def test_comenq_templates_request_reciprocal_traceability(
    heading: str, fields: tuple[str, ...]
) -> None:
    """The CodeRabbit skill's copied templates identify their source in turn."""
    template = fenced_request(_text(COMENQ), heading)
    for field in fields:
        assert field in template


def test_users_guide_documents_the_published_index() -> None:
    """Operators can find the index, ledger and response rules in the guide."""
    guide = " ".join(_text(GUIDE).split())
    section_text = guide.split("### Review index and scratch ledger", 1)[1].split(
        "### Conflicted or outdated PRs", 1
    )[0]
    for fragment in (
        "<!-- pr-review-index -->",
        "local scratch ledger",
        "In response to:",
        "coverage gaps",
        "pending confirmations",
        "scripts/review_index.py",
        "assumes the selected index is editable",
        "--no-edit",
    ):
        assert fragment in section_text


def test_migration_guide_heading_supplies_the_linked_anchor() -> None:
    """The users' guide anchor resolves to a real migration-guide heading."""
    heading = "Review index and source-linked responses"
    assert f"### {heading}" in _text(MIGRATION)
    assert f"#{_slug(heading)}" in _text(GUIDE)