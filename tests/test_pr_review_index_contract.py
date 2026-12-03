"""Cross-skill contract for review index handoff and comment traceability."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest


SKILLS = Path(__file__).resolve().parents[1] / "skills"
REVIEW = SKILLS / "pr-babysitting"
INDEX = REVIEW / "references" / "review-index.md"
COMMENTS = REVIEW / "references" / "comments.md"


def _prose(path: Path) -> str:
    """Read the shipped text without making assertions depend on wrapping."""
    return " ".join(path.read_text(encoding="utf-8").split())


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
        "#issuecomment-…", "#pullrequestreview-…", "#discussion_r…",
        "link the source permalink", "reviewed candidate",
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
