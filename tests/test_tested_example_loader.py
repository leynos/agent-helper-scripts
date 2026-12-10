"""Negative tests for the tested-example loader's contract enforcement.

Each test builds a small inline document string, rather than reading a real
library file, so the failure it targets is isolated from the two published
guides' content. Every assertion checks the specific diagnostic the loader
raises, not merely that some exception was raised, so a future change that
swaps one violation's error for another's is caught here rather than in a
downstream document.
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings, strategies as st
import pytest

from tested_example_test_support import (
    TestedExampleError,
    load_marked_example,
    load_tested_examples,
)

DOCUMENT_NAME = "inline-document.md"


def _write_document(tmp_path: Path, content: str) -> Path:
    """Write ``content`` to a scratch Markdown file and return its path."""
    document_path = tmp_path / DOCUMENT_NAME
    document_path.write_text(content, encoding="utf-8")
    return document_path


def test_an_unmarked_executable_fence_is_rejected(tmp_path: Path) -> None:
    """A python fence with no preceding marker fails, naming its line."""
    document_path = _write_document(
        tmp_path,
        "# Heading\n\n```python\nprint('hi')\n```\n",
    )
    with pytest.raises(TestedExampleError) as excinfo:
        load_tested_examples(document_path)
    message = str(excinfo.value)
    assert f"{document_path}:3" in message, message
    assert "missing a `tested-example` marker" in message, message


def test_a_marker_with_a_missing_identifier_is_rejected(tmp_path: Path) -> None:
    """A marker comment with no identifier text fails, naming its fence's line."""
    document_path = _write_document(
        tmp_path,
        "<!-- tested-example:  -->\n```bash\necho hi\n```\n",
    )
    with pytest.raises(TestedExampleError) as excinfo:
        load_tested_examples(document_path)
    message = str(excinfo.value)
    assert f"{document_path}:2" in message, message
    assert "has no identifier" in message, message


def test_a_duplicate_identifier_is_rejected(tmp_path: Path) -> None:
    """Reusing an identifier within a document fails, naming both lines."""
    document_path = _write_document(
        tmp_path,
        (
            "<!-- tested-example: shared-name -->\n"
            "```bash\necho one\n```\n\n"
            "<!-- tested-example: shared-name -->\n"
            "```bash\necho two\n```\n"
        ),
    )
    with pytest.raises(TestedExampleError) as excinfo:
        load_tested_examples(document_path)
    message = str(excinfo.value)
    assert "duplicate tested-example identifier 'shared-name'" in message, message
    assert "first used at line 2" in message, message
    assert f"{document_path}:7" in message, message


def test_an_unterminated_fence_is_rejected(tmp_path: Path) -> None:
    """A fence with no closing delimiter fails, naming its opening line."""
    document_path = _write_document(
        tmp_path,
        "<!-- tested-example: never-closed -->\n```python\nprint('hi')\n",
    )
    with pytest.raises(TestedExampleError) as excinfo:
        load_tested_examples(document_path)
    message = str(excinfo.value)
    assert f"{document_path}:2" in message, message
    assert "is never closed" in message, message


def test_a_mermaid_fence_needs_no_marker_and_is_not_returned(
    tmp_path: Path,
) -> None:
    """An unmarked mermaid fence is accepted and excluded from the results."""
    document_path = _write_document(
        tmp_path,
        "```mermaid\nflowchart TD\n  A --> B\n```\n",
    )
    examples = load_tested_examples(document_path)
    assert examples == [], (
        "a mermaid fence must never be returned as a tested example, even "
        "when it carries no marker"
    )


def test_a_marked_mermaid_fence_is_also_accepted_and_not_returned(
    tmp_path: Path,
) -> None:
    """A mermaid fence carrying a marker is accepted but still excluded."""
    document_path = _write_document(
        tmp_path,
        "<!-- tested-example: diagram-that-is-not-tested -->\n"
        "```mermaid\nflowchart TD\n  A --> B\n```\n",
    )
    examples = load_tested_examples(document_path)
    assert examples == [], (
        "a marker before a mermaid fence must not cause it to be returned, "
        "since mermaid fences neither require nor reject a marker"
    )


def test_a_marked_example_is_loaded_by_identifier(tmp_path: Path) -> None:
    """The focused loader ignores unmarked fences and returns the requested one."""
    document_path = _write_document(
        tmp_path,
        "```python\nprint('unmarked')\n```\n\n"
        "<!-- tested-example: chosen -->\n"
        "```bash\necho chosen\n```\n",
    )

    example = load_marked_example(document_path, "chosen")

    assert example.identifier == "chosen"
    assert example.language == "bash"
    assert example.body == "echo chosen"


def test_a_missing_marked_example_is_reported(tmp_path: Path) -> None:
    """The focused loader names the document when the identifier is absent."""
    document_path = _write_document(
        tmp_path,
        "<!-- tested-example: present -->\n```bash\necho present\n```\n",
    )

    with pytest.raises(
        TestedExampleError, match="no tested-example marker 'missing'"
    ):
        load_marked_example(document_path, "missing")


def test_a_marker_inside_an_unmarked_fence_is_not_selected(
    tmp_path: Path,
) -> None:
    """A marker-shaped line inside a fence is illustrative content, not a marker."""
    document_path = _write_document(
        tmp_path,
        "````markdown\n"
        "<!-- tested-example: chosen -->\n"
        "```bash\necho nested\n```\n"
        "````\n\n"
        "<!-- tested-example: chosen -->\n"
        "```bash\necho chosen\n```\n",
    )

    example = load_marked_example(document_path, "chosen")

    assert example.body == "echo chosen", example.body
    assert example.line == 9, example.line


def test_the_focused_loader_rejects_a_duplicate_identifier(
    tmp_path: Path,
) -> None:
    """Reusing an identifier fails, naming both marker lines."""
    document_path = _write_document(
        tmp_path,
        "<!-- tested-example: shared-name -->\n"
        "```bash\necho one\n```\n\n"
        "<!-- tested-example: shared-name -->\n"
        "```bash\necho two\n```\n",
    )

    with pytest.raises(TestedExampleError) as excinfo:
        load_marked_example(document_path, "shared-name")
    message = str(excinfo.value)
    assert "duplicate tested-example identifier 'shared-name'" in message, message
    assert "first used at line 1" in message, message
    assert f"{document_path}:6" in message, message


def test_a_four_backtick_fence_is_recognised_and_returned(
    tmp_path: Path,
) -> None:
    """A marked four-backtick fence is recognised, closing on its own run.

    The nested three-backtick fence in the body must not be mistaken for
    the close, and must survive into the returned body untouched.
    """
    document_path = _write_document(
        tmp_path,
        "<!-- tested-example: nested-fence-example -->\n"
        "````markdown\n"
        "```python\nprint('hi')\n```\n"
        "````\n",
    )
    examples = load_tested_examples(document_path)
    assert len(examples) == 1, examples
    example = examples[0]
    assert example.identifier == "nested-fence-example"
    assert example.language == "markdown"
    assert example.body == "```python\nprint('hi')\n```"


def test_illustrative_examples_are_opt_in(tmp_path: Path) -> None:
    """Illustrations remain available to syntax checks and carry their reasons."""
    document = _write_document(
        tmp_path,
        "<!-- illustrative-example: fragment | Needs an enclosing function. -->\n"
        "```python\npass\n```\n",
    )
    assert load_tested_examples(document) == []
    (example,) = load_tested_examples(document, include_illustrative=True)
    assert example.identifier == "fragment"
    assert example.reason == "Needs an enclosing function."


@pytest.mark.parametrize("marker", ["fragment", "fragment | ", " | reason"])
def test_an_ill_formed_illustrative_marker_is_rejected(
    tmp_path: Path, marker: str
) -> None:
    """An illustrative marker requires a nonempty identifier and reason."""
    document = _write_document(
        tmp_path, f"<!-- illustrative-example: {marker} -->\n```python\npass\n```\n"
    )
    with pytest.raises(TestedExampleError, match="requires an identifier and a reason"):
        load_tested_examples(document)


def test_an_identifier_is_unique_across_marker_types(tmp_path: Path) -> None:
    """An illustrative identifier cannot collide with a tested identifier."""
    document = _write_document(
        tmp_path,
        "<!-- illustrative-example: repeated | Needs a repository. -->\n"
        "```python\npass\n```\n\n"
        "<!-- tested-example: repeated -->\n```python\npass\n```\n",
    )
    with pytest.raises(TestedExampleError, match="duplicate tested-example identifier"):
        load_tested_examples(document)


#: Marker text without the comment delimiters, a pipe, or a line break, so the
#: generated identifier or reason survives the single-line marker grammar.
_MARKER_TEXT = st.from_regex(
    r"[A-Za-z0-9][A-Za-z0-9 ._-]*[A-Za-z0-9]", fullmatch=True
)


@settings(derandomize=True, deadline=None)
@given(identifier=_MARKER_TEXT, reason=_MARKER_TEXT)
def test_illustrative_marker_text_round_trips(
    tmp_path_factory: pytest.TempPathFactory,
    identifier: str,
    reason: str,
) -> None:
    """Any delimiter-free identifier and reason round-trip unchanged."""
    document = _write_document(
        tmp_path_factory.mktemp("illustrative-round-trip"),
        f"<!-- illustrative-example: {identifier} | {reason} -->\n"
        "```python\npass\n```\n",
    )
    (example,) = load_tested_examples(document, include_illustrative=True)
    assert example.identifier == identifier
    assert example.reason == reason


@settings(derandomize=True, deadline=None)
@given(
    identifier=st.text(alphabet=" \t", min_size=0),
    reason=st.text(alphabet=" \t", min_size=0),
)
def test_an_illustrative_marker_with_a_blank_side_is_rejected(
    tmp_path_factory: pytest.TempPathFactory,
    identifier: str,
    reason: str,
) -> None:
    """A marker whose identifier or reason is blank is always rejected."""
    document = _write_document(
        tmp_path_factory.mktemp("illustrative-blank-side"),
        f"<!-- illustrative-example: {identifier} | {reason} -->\n"
        "```python\npass\n```\n",
    )
    with pytest.raises(TestedExampleError, match="requires an identifier and a reason"):
        load_tested_examples(document)
