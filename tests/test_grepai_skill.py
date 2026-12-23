"""Contract tests for the GrepAI skill's scope separation.

GrepAI is for intent-based search when symbol names are unknown. Its scope
section must keep that boundary distinct from known-symbol navigation through
`leta` and exact textual search through ripgrep-like tools, and its discovery
description must not claim a default or every code task.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from skill_contract_support import mutate_one_clause, normalize, section

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_PATH = REPO_ROOT / "skills" / "grepai" / "SKILL.md"

INTENT_ANCHOR = (
    "Use `grepai search` when the code's behaviour is known but its symbol "
    "names are not, for example \"where authentication is enforced\"."
)
LETAS_ANCHOR = (
    "For symbol navigation with known names, use the `leta` skill for "
    "definitions, references, and call hierarchies."
)
RIPGREP_ANCHOR = (
    "For an exact textual occurrence, such as a literal, config key, import, "
    "or comment text, use ripgrep-like tools."
)
EXACT_TEXT_EXAMPLES = (
    "Exact-text examples (use ripgrep-like tools, not semantic search):"
)
OVERLAPPING_DESCRIPTION = (
    "Find code by behaviour or intent with GrepAI workspace semantic search."
)


def _read(path: Path) -> str:
    """Read one skill document as UTF-8 text."""
    return path.read_text(encoding="utf-8")


def _description(markdown: str) -> str:
    """Return the normalized manifest description."""
    assert markdown.startswith("---\n"), "the skill must open with frontmatter"
    _, raw, _ = markdown.split("---", maxsplit=2)
    parsed = yaml.safe_load(raw)
    assert isinstance(parsed, dict), "skill frontmatter must be a mapping"
    return normalize(str(parsed["description"]))


def _assert_grepai_scope(markdown: str) -> None:
    """Require the scope to keep GrepAI, leta, and ripgrep separate."""
    scope = section(markdown, "Scope")
    assert INTENT_ANCHOR in scope, "scope must limit GrepAI to unknown symbol names"
    assert LETAS_ANCHOR in scope, "scope must route known-symbol navigation to leta"
    assert RIPGREP_ANCHOR in scope, "scope must route exact text to ripgrep-like tools"


def _assert_exact_text_examples(markdown: str) -> None:
    """Require exact-text examples to name both ripgrep and leta."""
    normalized = normalize(markdown)
    assert EXACT_TEXT_EXAMPLES in normalized, "the exact-text examples must stay"
    assert (
        "exact function name in a textual occurrence (symbol navigation uses `leta`)"
        in normalized
    ), "exact-text examples must distinguish textual occurrence from symbol navigation"


def test_grepai_scope_routes_known_symbols_and_exact_text_separately() -> None:
    """The scope section separates intent search from navigation and literals."""
    markdown = _read(SKILL_PATH)

    _assert_grepai_scope(markdown)
    for clause in (INTENT_ANCHOR, LETAS_ANCHOR, RIPGREP_ANCHOR):
        mutated = mutate_one_clause(markdown, clause, "")
        with pytest.raises(AssertionError, match="scope must"):
            _assert_grepai_scope(mutated)


def test_grepai_exact_text_examples_do_not_route_symbols_to_ripgrep() -> None:
    """Exact-text examples keep symbol navigation with leta."""
    markdown = _read(SKILL_PATH)

    _assert_exact_text_examples(markdown)
    mutated = mutate_one_clause(
        markdown,
        "exact function name in a textual occurrence (symbol navigation uses `leta`)",
        "exact function name",
    )
    with pytest.raises(AssertionError, match="distinguish textual occurrence"):
        _assert_exact_text_examples(mutated)


def test_grepai_description_does_not_claim_a_global_default() -> None:
    """The discovery description states intent-based search only."""
    markdown = _read(SKILL_PATH)

    assert _description(markdown) == OVERLAPPING_DESCRIPTION, (
        "the grepai description must lead with intent-based discovery"
    )
    assert "primary" not in _description(markdown).lower(), (
        "the grepai description must not claim primary-tool status"
    )
    assert "default" not in _description(markdown).lower(), (
        "the grepai description must not claim a global default"
    )
