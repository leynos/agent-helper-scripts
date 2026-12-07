"""Shared loader for the tested-example contract.

The documentation style guide's "Tested correctness" bullet
(``documentation-library/documentation-style-guide.md``) requires every
executable fenced example in a published, user-facing document to carry a
``<!-- tested-example: <identifier> -->`` marker on the line immediately
before its fence, so a shared loader can pull the example straight out of the
shipped Markdown and hand it to a test. Illustrative examples use
``<!-- illustrative-example: <identifier> | <reason> -->`` instead.

This module is that loader. It reads a Markdown file from disk, by path, and
returns the fenced examples the contract covers, or raises with a message
naming the file and line for every violation the contract forbids: an
executable fence with no marker, a marker with an empty identifier, an
illustrative marker without a reason, a duplicate identifier within the
document, and a fence that is never closed. Tested examples are returned by
default; ``include_illustrative=True`` also returns illustrative fences, while
both marker types are always validated.

Executable-language decision
-----------------------------
The guide names Mermaid diagrams as outside the contract; they are checked by
the separate diagram-rendering gate instead. Every other fence language,
including an empty (missing) language tag, is treated as executable and so
requires a marker. Two consequences follow from treating a missing language
as executable rather than silently exempting it:

* the style guide already requires every fence to declare a language, so a
  fence with none is far more likely to be an overlooked code sample than a
  deliberate diagram; and
* failing closed on it turns the omission into a test failure that names the
  file and line, rather than an example quietly falling outside the
  contract's coverage.

Only Mermaid is carved out, because it is the one language the guide
explicitly assigns to a different gate; nothing else gets a free pass.

Identifier scheme
------------------
This module does not derive identifiers; it only validates and reports the
ones already written in the document (see the two published guides for the
identifiers actually used, for example ``daisyui-avatar-basic`` and
``femtologging-handler-flush``). Callers are expected to name each marker
after the surrounding section or component, rather than a positional counter,
so that reordering a document does not renumber unrelated markers.

Marker placement
-----------------
The guide says a marker must sit "immediately" before its fence, and does
not say blank lines between the two are permitted, so this loader requires
strict adjacency: the marker comment must be the line directly above the
fence's opening line (matching indentation is not required, since a marker
may sit inside a list item at a different apparent depth than the source
line it decorates). A marker separated from its fence by a blank line, or by
any other content, does not count as marking that fence.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

__all__ = (
    "NON_EXECUTABLE_LANGUAGES",
    "TestedExample",
    "TestedExampleError",
    "load_marked_example",
    "load_tested_examples",
)

#: Languages the tested-example contract does not cover. Mermaid fences are
#: diagrams, checked by the repository's separate diagram-rendering gate, so
#: they neither require nor reject a ``tested-example`` marker.
NON_EXECUTABLE_LANGUAGES: frozenset[str] = frozenset({"mermaid"})

#: Matches a marker comment line, capturing its identifier text verbatim
#: (including the case where it is empty, which is rejected downstream with
#: a specific error rather than silently treating the line as prose).
_MARKER_RE = re.compile(
    r"^[ \t]*<!--\s*tested-example:\s*(?P<identifier>.*?)\s*-->\s*$"
)

_ILLUSTRATIVE_MARKER_RE = re.compile(
    r"^[ \t]*<!--\s*illustrative-example:\s*(?P<content>.*?)\s*-->\s*$"
)

#: Matches a fence's opening line, capturing the opening backtick run (three
#: or more, per CommonMark) and its language tag (which may be empty when
#: the author omitted one). The closing fence must use a run of backticks at
#: least as long as this one, so the captured run is threaded through to
#: `_read_fence_body`, which builds the matching close pattern.
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(?P<fence>`{3,})(?P<language>[^\s`]*)\s*$")


def _fence_close_pattern(fence: str) -> re.Pattern[str]:
    """Return a pattern matching a close run of at least ``len(fence)`` backticks.

    CommonMark requires a fence's closing run to be at least as long as its
    opening run, so a longer-fenced example can nest a shorter fenced
    example in its body without that inner fence being mistaken for the
    close.
    """
    return re.compile(rf"^[ \t]*`{{{len(fence)},}}\s*$")


@dataclass(frozen=True, slots=True)
class TestedExample:
    """One fenced example the tested-example contract covers.

    Attributes
    ----------
    identifier
        The stable identifier carried by the example's marker comment.
    language
        The fence's language tag, for example ``python`` or ``html``.
    body
        The fence's content, excluding the fence delimiters themselves.
    line
        The 1-indexed line number of the fence's opening line, for
        diagnostics.
    reason
        The stated reason for an illustrative fence, or None for a tested fence.
    """

    #: Not a pytest test class; the name matches the contract it models, so
    #: this stops pytest's collector from mistaking it for one.
    __test__ = False

    identifier: str
    language: str
    body: str
    line: int
    reason: str | None = None


class TestedExampleError(ValueError):
    """Raised when a document violates the tested-example contract."""

    #: Not a pytest test class; see the note on ``TestedExample`` above.
    __test__ = False


def load_tested_examples(
    path: Path, *, include_illustrative: bool = False
) -> list[TestedExample]:
    """Load every tested example from a published Markdown file.

    Parameters
    ----------
    path
        The Markdown file to read, from the document as shipped rather than
        a copied fixture.
    include_illustrative
        Also return illustrative fences. Both marker types are always validated.

    Returns
    -------
    list[TestedExample]
        The selected examples, in document order.

    Raises
    ------
    TestedExampleError
        If any executable fence lacks a marker, a marker has an empty
        identifier, an identifier is reused within the document, or a fence
        is never closed. The message names ``path`` and the offending line.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    examples: list[TestedExample] = []
    seen_at: dict[str, int] = {}

    index = 0
    while index < len(lines):
        example, index = _read_example(lines, index, path)
        if example is None:
            continue

        first_seen = seen_at.get(example.identifier)
        if first_seen is not None:
            raise TestedExampleError(
                f"{path}:{example.line}: duplicate tested-example identifier "
                f"{example.identifier!r} (first used at line {first_seen})"
            )
        seen_at[example.identifier] = example.line

        if example.reason is None or include_illustrative:
            examples.append(example)

    return examples


def _read_example(
    lines: list[str], index: int, path: Path
) -> tuple[TestedExample | None, int]:
    """Read the line at ``index`` and return its example, if any, and the next index.

    Plain prose advances one line. A fence advances past its body, and is
    returned only when it is executable and carries a marker.
    """
    fence_match = _FENCE_OPEN_RE.match(lines[index])
    if fence_match is None:
        return None, index + 1

    fence_line = index + 1
    fence = fence_match.group("fence")
    language = fence_match.group("language")
    marker = _marker_before(lines, index, path, fence_line)

    body_lines, body_end_index = _read_fence_body(lines, index, fence, path)
    next_index = body_end_index + 1

    if language in NON_EXECUTABLE_LANGUAGES:
        return None, next_index

    identifier, reason = _require_marker(marker, path, fence_line, language)
    return (
        TestedExample(
            identifier=identifier,
            language=language,
            body="\n".join(body_lines),
            line=fence_line,
            reason=reason,
        ),
        next_index,
    )


def _require_marker(
    marker: tuple[str, str | None] | None,
    path: Path,
    fence_line: int,
    language: str,
) -> tuple[str, str | None]:
    """Return an executable fence's marker, or raise naming the fence."""
    if marker is not None:
        return marker
    raise TestedExampleError(
        f"{path}:{fence_line}: executable fence (language "
        f"{language!r}) is missing a `tested-example` marker "
        "or an `illustrative-example` marker immediately before it"
    )


def _marker_before(
    lines: list[str], fence_index: int, path: Path, fence_line: int
) -> tuple[str, str | None] | None:
    """Return the adjacent marker's identifier and optional illustrative reason."""
    if fence_index == 0:
        return None
    line = lines[fence_index - 1]
    illustrative = _ILLUSTRATIVE_MARKER_RE.match(line)
    if illustrative is not None:
        return _parse_illustrative_marker(illustrative, path, fence_line)

    tested = _MARKER_RE.match(line)
    if tested is None:
        return None
    return _parse_tested_marker(tested, path, fence_line)


def _parse_illustrative_marker(
    match: re.Match[str], path: Path, fence_line: int
) -> tuple[str, str]:
    """Return an illustrative marker's identifier and required reason."""
    identifier, _, reason = match.group("content").partition("|")
    identifier = identifier.strip()
    reason = reason.strip()
    if not identifier or not reason:
        raise TestedExampleError(
            f"{path}:{fence_line}: `illustrative-example` marker "
            "requires an identifier and a reason"
        )
    return identifier, reason


def _parse_tested_marker(
    match: re.Match[str], path: Path, fence_line: int
) -> tuple[str, None]:
    """Return a tested marker's identifier when it is nonempty."""
    identifier = match.group("identifier")
    if not identifier:
        raise TestedExampleError(
            f"{path}:{fence_line}: `tested-example` marker has no identifier"
        )
    return identifier, None


def load_marked_example(path: Path, identifier: str) -> TestedExample:
    """Load one marked example by identifier.

    This focused loader is for a published document that is not yet under the
    document-wide marker contract, such as a migration guide. It finds the
    requested marker and its immediately following fence, but it does not
    validate or require markers on the document's other fences.

    Parameters
    ----------
    path
        Markdown file to scan from disk.
    identifier
        The stable identifier carried by the example's marker comment.

    Returns
    -------
    TestedExample
        The marked example.

    Raises
    ------
    TestedExampleError
        If no marker with ``identifier`` is followed immediately by a fence,
        the identifier appears more than once, or the fence is never closed.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    marker_lines: list[int] = []
    index = 0
    total = len(lines)
    while index < total:
        fence_match = _FENCE_OPEN_RE.match(lines[index])
        if fence_match is not None:
            # A marker-shaped line inside an illustrative example is part of
            # that example, not a marker for this document.
            _body, fence_end = _read_fence_body(
                lines, index, fence_match.group("fence"), path, index + 1
            )
            index = fence_end + 1
            continue
        marker = _MARKER_RE.match(lines[index])
        if marker is not None and marker.group("identifier") == identifier:
            marker_lines.append(index + 1)
        index += 1

    if not marker_lines:
        raise TestedExampleError(
            f"{path}: no tested-example marker {identifier!r} was found"
        )
    if len(marker_lines) > 1:
        first, second = marker_lines[0], marker_lines[1]
        raise TestedExampleError(
            f"{path}:{second}: duplicate tested-example identifier "
            f"{identifier!r} (first used at line {first})"
        )

    marker_index = marker_lines[0] - 1
    fence_index = marker_index + 1
    fence_match = (
        _FENCE_OPEN_RE.match(lines[fence_index])
        if fence_index < total
        else None
    )
    if fence_match is None:
        raise TestedExampleError(
            f"{path}:{marker_lines[0]}: marker {identifier!r} is not "
            "immediately followed by a fence"
        )
    body_lines, _end = _read_fence_body(
        lines,
        fence_index,
        fence_match.group("fence"),
        path,
        fence_index + 1,
    )
    return TestedExample(
        identifier=identifier,
        language=fence_match.group("language"),
        body="\n".join(body_lines),
        line=fence_index + 1,
    )




def _read_fence_body(
    lines: list[str], fence_index: int, fence: str, path: Path
) -> tuple[list[str], int]:
    """Return a fence's body lines and the index of its closing line.

    ``fence`` is the opening backtick run captured by `_FENCE_OPEN_RE`; the
    closing line must use a run at least as long, so a shorter backtick run
    inside the body (for example a nested three-backtick example inside a
    four-backtick fence) is not mistaken for the close.

    Raises when the fence is never closed before the document ends.
    """
    fence_line = fence_index + 1
    close_re = _fence_close_pattern(fence)
    cursor = fence_line
    total = len(lines)
    while cursor < total:
        if close_re.match(lines[cursor]):
            return lines[fence_index + 1 : cursor], cursor
        cursor += 1
    raise TestedExampleError(
        f"{path}:{fence_line}: fence opened here is never closed"
    )
