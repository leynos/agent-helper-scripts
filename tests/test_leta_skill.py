"""Contract tests for the leta skill's plain wording, scope, and fallback.

The leta skill is prose that tells agents when to use LSP navigation, when to
use ripgrep or GrepAI instead, and what to do when leta is unavailable. These
tests pin that contract against silent drift: shouted wording must not return,
the fallback must cover both a missing binary or language server and an
unregistered workspace, and the description must stay a plain known-symbol
summary that does not overlap the GrepAI description.

Each guard is paired with a mutation that seeds the defect it should catch, so
a passing test demonstrates it discriminates rather than merely restating the
text.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from skill_contract_support import mutate_one_clause, normalize, section

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_PATH = REPO_ROOT / "skills" / "leta" / "SKILL.md"
GREPAI_SKILL_PATH = REPO_ROOT / "skills" / "grepai" / "SKILL.md"

SHOUTED_MARKERS = (
    "ALWAYS",
    "NEVER",
    "STOP AND THINK",
    "Golden Rule",
    "killer feature",
    "USE THIS INSTEAD",
    "USE THIS TO",
    "⭐",
    "⚠️",
    "always use leta",
    "Default to leta",
    "primary tool",
)

LETAS_SCOPE_ANCHOR = (
    "Use leta for symbol navigation when the symbol name is known, or when "
    "structural answers are needed about code: where a function is defined, "
    "what references it, what it calls, and which types implement an "
    "interface."
)
RIPGREP_SCOPE_ANCHOR = (
    "Use ripgrep for exact-text searches: string literals, comments, config "
    "values, textual occurrences of a symbol name, and text in files leta "
    "doesn't parse (Markdown, YAML, and so on)."
)
GREPAI_SCOPE_ANCHOR = (
    "Use GrepAI for intent-based search when the symbol name is unknown (see "
    "the `grepai` skill)."
)
FALLBACK_ANCHOR = (
    "If leta is unavailable or still returns unusable results after the "
    "checks below:"
)
MISSING_BINARY_FALLBACK = (
    "If the binary is missing or a query fails because the language server is "
    "unavailable, fall back to ripgrep for symbol names and scoped file reads "
    "for definitions. This applies whether the failure appears at "
    "`leta workspace add .` or at a later query, because registration can "
    "succeed before the language server is started."
)
MISSING_WORKSPACE_FALLBACK = (
    "If the error instead reports a missing workspace, register it with "
    "`leta workspace add .` and retry once before falling back."
)


def _read(path: Path) -> str:
    """Read one skill document as UTF-8 text."""
    return path.read_text(encoding="utf-8")


def _frontmatter(markdown: str) -> tuple[dict[str, object], str]:
    """Return the skill's parsed YAML frontmatter and body."""
    assert markdown.startswith("---\n"), "the skill must open with frontmatter"
    _, raw, body = markdown.split("---", maxsplit=2)
    parsed = yaml.safe_load(raw)
    assert isinstance(parsed, dict), "skill frontmatter must be a mapping"
    return parsed, body


def _assert_plain_wording(markdown: str) -> None:
    """Reject shouted or blanket-preference wording in the skill."""
    for marker in SHOUTED_MARKERS:
        assert marker not in markdown, f"shouted wording remains: {marker!r}"


def _assert_scope_separation(markdown: str) -> None:
    """Require the scope section to separate leta, ripgrep, and GrepAI."""
    scope = section(markdown, "Scope")
    assert LETAS_SCOPE_ANCHOR in scope, "leta scope must name known-symbol navigation"
    assert RIPGREP_SCOPE_ANCHOR in scope, "leta scope must name ripgrep for non-symbols"
    assert GREPAI_SCOPE_ANCHOR in scope, "leta scope must direct unknown symbols to GrepAI"


def _assert_fallback_policy(markdown: str) -> None:
    """Require the fallback to cover binary, language server, and workspace."""
    body = section(markdown, "Fallback Policy")
    assert FALLBACK_ANCHOR in body, "the fallback must open with its trigger"
    assert MISSING_BINARY_FALLBACK in body, (
        "the fallback must cover a missing binary or unavailable language server"
    )
    assert MISSING_WORKSPACE_FALLBACK in body, (
        "the fallback must cover an unregistered workspace with one retry"
    )


def _assert_descriptions_distinct(leta: str, grepai: str) -> None:
    """Reject overlapping discovery descriptions."""
    leta_description = normalize(str(_frontmatter(leta)[0]["description"]))
    grepai_description = normalize(str(_frontmatter(grepai)[0]["description"]))
    leta_terms = set(re.findall(r"[a-z]+", leta_description.lower()))
    grepai_terms = set(re.findall(r"[a-z]+", grepai_description.lower()))
    shared = leta_terms & grepai_terms - {"with", "and", "the", "for", "by", "to"}
    assert not shared, f"descriptions share terms: {sorted(shared)}"
    assert leta_description.startswith("Navigate known symbols"), (
        "the leta description must lead with known-symbol navigation"
    )
    assert grepai_description.startswith("Find code by behaviour or intent"), (
        "the grepai description must lead with intent-based discovery"
    )


def test_leta_skill_has_no_shouted_or_blanket_wording() -> None:
    """The skill states its rules plainly without shouted emphasis."""
    markdown = _read(SKILL_PATH)

    _assert_plain_wording(markdown)
    for clause in (
        "ALWAYS",
        "STOP AND THINK",
        "killer feature",
        "⭐",
        "⚠️",
    ):
        mutated = markdown + f"\n{clause} use leta for everything\n"
        with pytest.raises(AssertionError, match="shouted wording remains"):
            _assert_plain_wording(mutated)


def test_leta_scope_separates_known_symbols_ripgrep_and_grepai() -> None:
    """The scope section assigns each tool its own search mode."""
    markdown = _read(SKILL_PATH)

    _assert_scope_separation(markdown)
    for clause in (LETAS_SCOPE_ANCHOR, RIPGREP_SCOPE_ANCHOR, GREPAI_SCOPE_ANCHOR):
        mutated = mutate_one_clause(markdown, clause, "")
        with pytest.raises(AssertionError, match="scope must"):
            _assert_scope_separation(mutated)


def test_leta_fallback_covers_missing_binary_and_unregistered_workspace() -> None:
    """The fallback names ripgrep for binary or language-server failures."""
    markdown = _read(SKILL_PATH)

    _assert_fallback_policy(markdown)
    for clause in (FALLBACK_ANCHOR, MISSING_BINARY_FALLBACK, MISSING_WORKSPACE_FALLBACK):
        mutated = mutate_one_clause(markdown, clause, "")
        with pytest.raises(AssertionError, match="fallback must"):
            _assert_fallback_policy(mutated)


def test_leta_and_grepai_descriptions_do_not_overlap() -> None:
    """Discovery descriptions lead with distinct purposes."""
    leta = _read(SKILL_PATH)
    grepai = _read(GREPAI_SKILL_PATH)

    _assert_descriptions_distinct(leta, grepai)
    mutated = mutate_one_clause(
        leta,
        "Navigate known symbols (definitions, references, calls) through LSP.",
        "Find code by behaviour or intent through LSP.",
    )
    with pytest.raises(AssertionError, match="descriptions share terms"):
        _assert_descriptions_distinct(mutated, grepai)
