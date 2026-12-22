"""Contract tests for Firecrawl research routing and Alexandria budgets."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import pytest

from skill_contract_support import fenced_request, mutate_one_clause, normalize, section

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_PATH = REPO_ROOT / "skills" / "firecrawl-mcp" / "SKILL.md"
ALEXANDRIA_PATH = (
    REPO_ROOT / "skills" / "firecrawl-mcp" / "references" / "alexandria-options.md"
)
RESEARCH_PATH = (
    REPO_ROOT / "skills" / "firecrawl-mcp" / "references" / "research-options.md"
)
USER_GUIDE_PATH = REPO_ROOT / "docs" / "users-guide.md"

DOCUMENTS = {
    "skill": SKILL_PATH,
    "alexandria": ALEXANDRIA_PATH,
    "research": RESEARCH_PATH,
    "user guide": USER_GUIDE_PATH,
}

# Each clause is kept near the decision it governs. Mutating it independently
# proves that the matching assertion notices a missing instruction.
REQUIRED_CLAUSES = (
    (
        "skill",
        "Choosing the right tool",
        "academic questions route to the Research Index tool",
        "**Academic evidence** — use `firecrawl_research_search_papers`",
    ),
    (
        "skill",
        "Choosing the right tool",
        "implementation history routes to the Developer Index tool",
        "**Implementation history** — use `firecrawl_developer_search`",
    ),
    (
        "skill",
        "Choosing the right tool",
        "the skill requires clearance above ten credits or for unknown costs",
        "**Ask the user before exceeding 10 credits per Alexandria search** or "
        "proceeding with unknown cost.",
    ),
    (
        "skill",
        "Choosing the right tool",
        "the skill counts batches and follow-up calls together",
        "Count all related calls together, including batches and follow-up calls.",
    ),
    (
        "skill",
        "Choosing the right tool",
        "the skill distinguishes approval guidance from account billing limits",
        "This rule does not set an account billing limit.",
    ),
    (
        "alexandria",
        "Enforce the 10-credit cap before each call",
        "the Alexandria budget is cumulative across batches and follow-up calls",
        "Track one cumulative budget for the user's search across providers, "
        "batches, pages, retries, and follow-up calls.",
    ),
    (
        "alexandria",
        "Enforce the 10-credit cap before each call",
        "the budget check adds spending, reservations, and the next maximum",
        "spent plus reserved plus the next maximum",
    ),
    (
        "alexandria",
        "Enforce the 10-credit cap before each call",
        "execution stays within ten credits without approval",
        "at most 10 credits.",
    ),
    (
        "alexandria",
        "Enforce the 10-credit cap before each call",
        "an over-cap or unbounded search needs prior user approval",
        "If the total would exceed 10 credits or cannot be bounded, pause.",
    ),
    (
        "alexandria",
        "Enforce the 10-credit cap before each call",
        "the user must explicitly clear over-cap or unbounded spending",
        "Wait for explicit clearance.",
    ),
    (
        "alexandria",
        "Enforce the 10-credit cap before each call",
        "the guidance does not configure an account billing limit",
        "This guidance does not configure an account billing limit.",
    ),
    (
        "alexandria",
        "Enforce the 10-credit cap before each call",
        "the server does not aggregate spending across tools",
        "The server does not enforce a cumulative budget across tools.",
    ),
    (
        "alexandria",
        None,
        "paper records use the Research Index",
        "the Research Index for papers",
    ),
    (
        "alexandria",
        None,
        "implementation history uses the Developer Index",
        "the Developer Index for implementation history",
    ),
    (
        "research",
        None,
        "the academic workflow uses the Research Index",
        "Use the [Research Index]",
    ),
    (
        "research",
        "Check implementation experience",
        "the implementation workflow uses the Developer Index",
        "Use `firecrawl_developer_search`",
    ),
    (
        "user guide",
        "Firecrawl research",
        "the user guide routes academic searches to the Research Index",
        "academic papers in the Research Index",
    ),
    (
        "user guide",
        "Firecrawl research",
        "the user guide routes implementation searches to the Developer Index",
        "implementation history in the Developer Index",
    ),
    (
        "user guide",
        "Firecrawl research",
        "the user guide requires approval above ten credits or for unknown costs",
        "asks for approval before an Alexandria search exceeds 10 credits or "
        "when its cost cannot be bounded.",
    ),
    (
        "user guide",
        "Firecrawl research",
        "the user guide counts batches and follow-up calls together",
        "The total includes batches and follow-up calls.",
    ),
    (
        "user guide",
        "Firecrawl research",
        "the user guide says the rule does not configure account billing",
        "This guidance does not configure a billing limit on the account.",
    ),
)

REQUEST_ID_CLAUSES = (
    (
        "the skill requires a fresh UUID before the first call",
        "generate a fresh UUID for the top-level `requestId`.",
    ),
    (
        "the skill saves the request identifier with the payload before execution",
        "Save it with the exact payload before the first "
        "`alexandria_library_read` call.",
    ),
    (
        "the skill reuses the identifier only for the identical payload",
        "Retry an uncertain identical request with its original `requestId`.",
    ),
    (
        "the skill assigns a new identifier to a changed payload",
        "Use a new ID for a changed payload.",
    ),
)


def _read_documents() -> dict[str, str]:
    """Read the current Markdown for each contract source."""
    return {name: path.read_text(encoding="utf-8") for name, path in DOCUMENTS.items()}


def _assert_firecrawl_contract(documents: dict[str, str]) -> None:
    """Require each research and credit rule in its governing section."""
    for document_name, heading, concept, clause in REQUIRED_CLAUSES:
        body = (
            normalize(documents[document_name])
            if heading is None
            else section(documents[document_name], heading)
        )
        assert clause in body, f"{concept}: `{clause}`"

    alexandria = documents["alexandria"]
    execute = section(alexandria, "Execute and check")
    for concept, clause in REQUEST_ID_CLAUSES:
        assert clause in execute, f"{concept}: `{clause}`"

    request = json.loads(fenced_request(alexandria, "Execute and check"))
    request_id = request.get("requestId")
    assert isinstance(request_id, str), "the example must set a top-level requestId"
    try:
        uuid.UUID(request_id)
    except ValueError as exc:
        raise AssertionError("the example requestId must be a UUID") from exc
    calls = request.get("calls")
    assert isinstance(calls, list) and calls, (
        "the provider calls must remain alongside the requestId"
    )


def test_firecrawl_research_and_budget_contract() -> None:
    """Current skill, reference, and user guide retain research guardrails."""
    _assert_firecrawl_contract(_read_documents())


@pytest.mark.parametrize(
    ("document_name", "concept", "clause"),
    [
        pytest.param(document, concept, clause, id=f"{document}-{concept}")
        for document, _, concept, clause in REQUIRED_CLAUSES
    ]
    + [
        pytest.param("alexandria", concept, clause, id=concept)
        for concept, clause in REQUEST_ID_CLAUSES
    ],
)
def test_firecrawl_contract_rejects_missing_clause(
    document_name: str, concept: str, clause: str
) -> None:
    """Removing any required routing or budget clause must fail validation."""
    documents = _read_documents()
    documents[document_name] = mutate_one_clause(documents[document_name], clause, "")

    with pytest.raises(AssertionError, match=re.escape(concept)):
        _assert_firecrawl_contract(documents)
