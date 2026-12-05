"""Contract tests for tested-example markers in the published guides.

These tests read the five published, user-facing documents named in the
style guide's "Tested correctness" bullet directly from their shipped paths,
never from a copied fixture, and assert that each satisfies the contract in
full: every executable fence carries a marker, every identifier is unique
within its document, and no fence is left unterminated. The expected example
counts are 93 for the daisyUI guide, 14 for the Femtologging guide, 22 for the
scripting standards, 7 for the Rust doctest guide, and 7 for the documentation
style guide itself. A regression in any document's markers, or a bug in the
loader itself, fails one of these tests rather than surfacing only when a
downstream example-execution test silently stops running.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from scripting_standards_example_support import (
    ExampleExecutionLog,
    RunSelection,
    is_full_test_run,
)
from tested_example_test_support import TestedExample, load_tested_examples

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DAISYUI_GUIDE_PATH = REPOSITORY_ROOT / "documentation-library" / "daisyui-v5-guide.md"
FEMTOLOGGING_GUIDE_PATH = (
    REPOSITORY_ROOT / "documentation-library" / "femtologging-users-guide.md"
)
SCRIPTING_STANDARDS_PATH = (
    REPOSITORY_ROOT / "documentation-library" / "scripting-standards.md"
)
RUST_DOCTEST_DRY_GUIDE_PATH = (
    REPOSITORY_ROOT / "documentation-library" / "rust-doctest-dry-guide.md"
)
STYLE_GUIDE_PATH = (
    REPOSITORY_ROOT
    / "documentation-library"
    / "documentation-style-guide.md"
)

#: Measured fence counts for each published document, kept here so a change to
#: any document's example count is a deliberate, reviewed edit to this test
#: rather than a silent drift.
DAISYUI_EXPECTED_EXAMPLE_COUNT = 93
FEMTOLOGGING_EXPECTED_EXAMPLE_COUNT = 14
SCRIPTING_STANDARDS_EXPECTED_EXAMPLE_COUNT = 22
RUST_DOCTEST_DRY_GUIDE_EXPECTED_EXAMPLE_COUNT = 7
STYLE_GUIDE_EXPECTED_EXAMPLE_COUNT = 7


def _assert_contract_satisfied(
    examples: list[TestedExample], *, expected_count: int
) -> None:
    """Assert a loaded document's examples satisfy the tested-example contract."""
    assert len(examples) == expected_count, (
        f"expected {expected_count} tested examples, found {len(examples)}"
    )
    identifiers = [example.identifier for example in examples]
    assert len(identifiers) == len(set(identifiers)), (
        "tested-example identifiers must be unique within a document, "
        f"found duplicates in {identifiers!r}"
    )
    for example in examples:
        assert example.identifier, "an identifier must not be empty"
        assert example.language, (
            f"tested example {example.identifier!r} at line {example.line} "
            "has no fence language"
        )


def test_the_daisyui_guide_marks_every_html_and_css_fence() -> None:
    """The daisyUI guide's 86 html, 6 css and 1 jsx fences are marked and unique."""
    examples = load_tested_examples(DAISYUI_GUIDE_PATH)
    _assert_contract_satisfied(
        examples, expected_count=DAISYUI_EXPECTED_EXAMPLE_COUNT
    )
    language_counts = Counter(example.language for example in examples)
    assert language_counts == Counter({"html": 86, "css": 6, "jsx": 1}), (
        "expected exactly 86 html, 6 css and 1 jsx fences, found "
        f"{language_counts!r}"
    )


def test_the_femtologging_guide_marks_every_executable_fence_but_not_mermaid() -> None:
    """The femtologging guide marks its 14 code fences and skips its 2 diagrams."""
    examples = load_tested_examples(FEMTOLOGGING_GUIDE_PATH)
    _assert_contract_satisfied(
        examples, expected_count=FEMTOLOGGING_EXPECTED_EXAMPLE_COUNT
    )
    languages = {example.language for example in examples}
    assert languages == {"python", "bash", "rust"}, (
        f"expected python, bash and rust fences only, found {languages!r}"
    )
    assert "mermaid" not in languages, (
        "mermaid fences are outside the tested-example contract and must "
        "never be returned as tested examples"
    )


def test_scripting_standards_marks_every_python_and_yaml_fence() -> None:
    """The scripting standards mark all 21 Python examples and the YAML example."""
    examples = load_tested_examples(SCRIPTING_STANDARDS_PATH, include_illustrative=True)
    _assert_contract_satisfied(
        examples, expected_count=SCRIPTING_STANDARDS_EXPECTED_EXAMPLE_COUNT
    )
    language_counts = Counter(example.language for example in examples)
    assert language_counts == Counter({"python": 21, "yaml": 1}), (
        "expected exactly 21 python and 1 yaml fence, found "
        f"{language_counts!r}"
    )


def test_the_rust_doctest_guide_marks_every_rust_fence() -> None:
    """The Rust doctest guide marks its seven Rust fences, including the helper."""
    examples = load_tested_examples(RUST_DOCTEST_DRY_GUIDE_PATH)
    _assert_contract_satisfied(
        examples, expected_count=RUST_DOCTEST_DRY_GUIDE_EXPECTED_EXAMPLE_COUNT
    )
    languages = {example.language for example in examples}
    assert languages == {"rust"}, (
        f"expected only rust fences, found {languages!r}"
    )
    identifiers = {example.identifier for example in examples}
    assert "doctest-helpers-library" in identifiers, (
        "the Section 4.2 helper example must keep its stable identifier"
    )


def test_scripting_example_markers_match_execution_tests(
    request: pytest.FixtureRequest,
    execution_log: ExampleExecutionLog,
) -> None:
    """Collected example markers cover every tested scripting identifier.

    ``conftest.py`` records the ``executes_example`` markers on the tests
    pytest actually collected, so a marker left on a constant that no test
    uses declares nothing. A selective run skips this comparison rather than
    judging an incomplete marker set; the full suite enforces it.
    """
    if not is_full_test_run(RunSelection.from_config(request.config)):
        pytest.skip("selective run; the full suite enforces example coverage")
    examples = load_tested_examples(SCRIPTING_STANDARDS_PATH)
    tested = {example.identifier for example in examples}
    assert execution_log.collected_markers == tested, (
        "collected executes_example markers must cover every tested example"
    )


def test_the_migration_guide_skeleton_body_is_pinned() -> None:
    """The style guide's migration skeleton keeps its nested Rust placeholders."""
    examples = load_tested_examples(STYLE_GUIDE_PATH)
    skeleton = next(
        example
        for example in examples
        if example.identifier == "migration-guide-skeleton"
    )

    assert "```rust,no_run\n<old code>\n```" in skeleton.body
    assert "```rust,no_run\n<new code>\n```" in skeleton.body
    assert "## Migration checklist" in skeleton.body




def test_the_style_guide_marks_every_executable_fence() -> None:
    """The style guide marks its templates, Rust examples, and sweep command."""
    examples = load_tested_examples(STYLE_GUIDE_PATH)
    _assert_contract_satisfied(
        examples, expected_count=STYLE_GUIDE_EXPECTED_EXAMPLE_COUNT
    )
    language_counts = Counter(example.language for example in examples)
    assert language_counts == Counter(
        {"markdown": 4, "rust,no_run": 2, "sh": 1}
    ), (
        "expected four markdown templates, two rust examples and one shell "
        f"example, found {language_counts!r}"
    )
    identifiers = {example.identifier for example in examples}
    assert "adr-serial-namespace-sweep" in identifiers, (
        "the ADR serial namespace sweep example must keep its stable identifier"
    )
