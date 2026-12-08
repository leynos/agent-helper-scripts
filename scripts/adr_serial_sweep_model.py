"""Domain model and read-only port for the ADR serial namespace sweep.

The module holds no process boundary. It defines the canonical path parser,
the report vocabulary, and the `GitReader` protocol that the orchestration
and the cuprum adapter share.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import re
from typing import Protocol

#: Canonical directory for ADRs, relative to the repository root.
ADR_DIRECTORY = "docs/adrs"

#: Canonical ADR path shape. The slug is ASCII kebab case, so a file that does
#: not follow the naming convention is not treated as an ADR candidate.
ADR_PATH_PATTERN = re.compile(
    r"^docs/adrs/adr-(?P<serial>[0-9]{4})-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)\.md$"
)

#: Prefix removed from a level-one ADR heading before comparing titles.
_ADR_TITLE_PREFIX_PATTERN = re.compile(
    r"^(?:Architectural decision record \(ADR\)\s+)?"
    r"(?:ADR[-\s]+)?[0-9]{4}\s*[—–:.\-]\s*(?P<title>.*)$",
    re.IGNORECASE,
)

#: An ADR prefix with no title, used when the prefix is a code span and the
#: title follows outside it.
_ADR_PREFIX_ONLY_PATTERN = re.compile(
    r"^(?:Architectural decision record \(ADR\)\s+)?"
    r"(?:ADR[-\s]+)?[0-9]{4}\s*[—–:.\-]\s*$",
    re.IGNORECASE,
)

#: A leading code span followed by the rest of the heading.
_LEADING_CODE_SPAN_PATTERN = re.compile(r"^`(?P<inner>[^`\n]+)`(?P<rest>.*)$")

#: A Markdown ATX closing hash sequence: hashes preceded by whitespace, or the
#: whole heading content. A trailing hash that is part of a word, such as the
#: one in ``C#``, is title content rather than a closing sequence.
_MARKDOWN_CLOSING_HASHES = re.compile(r"(?:^|\s+)#+\s*$")

#: Leading Markdown emphasis and code markers on a heading or title.
_MARKDOWN_LEADING_EMPHASIS = re.compile(r"^(?:\*\*|__|\*|_|`)+")

#: Leading Markdown emphasis markers only, used to expose a code-formatted
#: ADR prefix without consuming the backtick that opens its code span.
_MARKDOWN_LEADING_EMPHASIS_ONLY = re.compile(r"^(?:\*\*|__|\*|_)+")

#: Trailing Markdown emphasis and code markers on a heading or title.
_MARKDOWN_TRAILING_EMPHASIS = re.compile(r"(?:\*\*|__|\*|_|`)+$")

#: Matched emphasis spans inside a title. Underscore markers must sit on word
#: boundaries, because CommonMark does not emphasize inside a word.
_MARKDOWN_EMPHASIS_SPANS = (
    re.compile(r"\*\*(?P<inner>\S(?:.*?\S)?)\*\*"),
    re.compile(r"(?<![A-Za-z0-9])__(?P<inner>\S(?:.*?\S)?)__(?![A-Za-z0-9])"),
    re.compile(r"\*(?P<inner>\S(?:.*?\S)?)\*"),
    re.compile(r"(?<![A-Za-z0-9])_(?P<inner>\S(?:.*?\S)?)_(?![A-Za-z0-9])"),
)

#: A single-backtick code span. Its content renders literally, so emphasis and
#: closing-hash markers inside it must not be treated as decoration.
_MARKDOWN_CODE_SPAN = re.compile(r"`(?P<inner>[^`\n]+)`")

class SweepStatus(StrEnum):
    """Domain outcome of one visible-namespace scan."""

    #: The visible namespace is clean.
    CLEAN = "clean"

    #: At least two distinct paths share a serial.
    COLLISION = "collision"

    #: The scan could not complete, so the namespace is unknown.
    INCOMPLETE = "incomplete"


class SweepWarning(StrEnum):
    """Structured advisory facts about the visible scan."""

    #: No remote-tracking refs were visible.
    NO_REMOTE_REFS = "no-remote-refs"

    #: The repository has a shallow history.
    SHALLOW_HISTORY = "shallow-history"


class SweepOperation(StrEnum):
    """Domain operation whose failure is recorded as structured evidence."""

    #: Reading introduction commits.
    INTRODUCTIONS = "introductions"

    #: Reading a committed title.
    TITLE = "title"

    #: Comparing introduction ancestry.
    ANCESTRY = "ancestry"


@dataclass(frozen=True, slots=True)
class SweepFailure:
    """A typed domain failure with the adapter diagnostic as its detail."""

    operation: SweepOperation
    detail: str


class TieBreakReason(StrEnum):
    """Structured reasons that can affect the tie-break outcome."""

    #: The tie-break cannot rely on an incomplete shallow history.
    SHALLOW_HISTORY = "shallow-history"

    #: An introduction lookup failed with a recorded Git diagnostic.
    INTRODUCTION_ERROR = "introduction-error"

    #: No introduction commit is visible for a path.
    NO_INTRODUCTION = "no-introduction"

    #: More than one introduction commit is visible for a path.
    MULTIPLE_INTRODUCTIONS = "multiple-introductions"

    #: Three or more paths share the serial; maintainers must choose.
    MAINTAINER_CHOICE = "maintainer-choice"

    #: A same-commit title could not be read.
    SAME_COMMIT_TITLE_ERROR = "same-commit-title-error"

    #: A same-commit path has no level-one title heading.
    SAME_COMMIT_TITLE_MISSING = "same-commit-title-missing"

    #: Both same-commit paths have the same title.
    SAME_COMMIT_TITLE_DUPLICATE = "same-commit-title-duplicate"

    #: Same-commit titles provide an order.
    SAME_COMMIT_TITLE_ORDER = "same-commit-title-order"

    #: One introduction commit is an ancestor of the other.
    ANCESTOR_ORDER = "ancestor-order"

    #: The introduction commits are incomparable.
    INCOMPARABLE_COMMITS = "incomparable-commits"

    #: Each introduction commit is an ancestor of the other.
    MUTUAL_ANCESTRY = "mutual-ancestry"

    #: Comparing the introduction commits failed.
    COMPARISON_ERROR = "comparison-error"

    #: The pairwise decisions do not form a total order.
    TOTAL_ORDER_FAILURE = "total-order-failure"


@dataclass(frozen=True, slots=True)
class TieBreakReasonDetail:
    """One structured tie-break reason and its supporting data."""

    code: TieBreakReason
    paths: tuple[str, ...] = ()
    commits: tuple[str, ...] = ()
    titles: tuple[str, ...] = ()
    failure: SweepFailure | None = None
    pair_paths: tuple[str, ...] = ()


class SweepError(RuntimeError):
    """Raised when the namespace scan cannot complete."""


@dataclass(frozen=True, slots=True, order=True)
class AdrPath:
    """One canonical ADR path parsed into its numeric serial and title slug."""

    serial: int
    path: str
    slug: str


@dataclass(frozen=True, slots=True)
class RefTip:
    """One non-symbolic branch or remote-tracking ref and its commit."""

    ref: str
    commit: str


@dataclass(frozen=True, slots=True)
class RefInventory:
    """The refs the sweep can see, including an optional detached HEAD."""

    tips: tuple[RefTip, ...]
    detached_head: str | None
    local_count: int
    remote_count: int
    remote_names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CommitInfo:
    """Identity and dates for one commit reported by the Git history query."""

    commit: str
    author_datetime: datetime
    committer_datetime: datetime


class GitReader(Protocol):
    """Read-only Git operations the sweep needs from a repository."""

    @property
    def root(self) -> str:
        """Return the adapter-supplied repository label."""

    def inventory(self) -> RefInventory:
        """Return every non-symbolic branch and remote-tracking ref."""

    def adr_paths_at(self, commit: str) -> tuple[str, ...]:
        """Return repository-root-relative paths under :data:`ADR_DIRECTORY`."""

    def introductions(self, revision: str, path: str) -> tuple[CommitInfo, ...]:
        """Return additions of ``path`` reachable from ``revision``."""

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Return whether ``ancestor`` is an ancestor of ``descendant``."""

    def is_shallow(self) -> bool:
        """Return whether the repository has a shallow history."""

    def file_text(self, revision: str, path: str) -> str:
        """Return the committed contents of ``path`` at ``revision``."""


@dataclass(frozen=True, slots=True)
class AdrHolder:
    """One distinct ADR path and every ref that holds it."""

    adr: AdrPath
    refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SerialEntry:
    """The distinct ADR paths visible for one numeric serial."""

    serial: int
    holders: tuple[AdrHolder, ...]

    @property
    def paths(self) -> tuple[str, ...]:
        """Return the distinct ADR paths in stable order."""
        return tuple(holder.adr.path for holder in self.holders)

    @property
    def is_collision(self) -> bool:
        """Return whether distinct ADR paths share this serial."""
        return len(self.holders) > 1


@dataclass(frozen=True, slots=True)
class IntroductionEvidence:
    """One visible addition of an ADR path and the refs that expose it."""

    commit: str
    author_datetime: datetime
    committer_datetime: datetime
    refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PathEvidence:
    """Ordering evidence for one side of a serial collision."""

    adr: AdrPath
    refs: tuple[str, ...]
    introductions: tuple[IntroductionEvidence, ...]
    title: str
    title_from_heading: bool = False
    error: SweepFailure | None = None
    title_error: SweepFailure | None = None

    @property
    def determinate(self) -> bool:
        """Return whether exactly one introduction commit is visible."""
        return self.error is None and len(self.introductions) == 1


@dataclass(frozen=True, slots=True)
class TieBreak:
    """The result of applying the shared duplicate-serial tie-break."""

    retain: str | None
    renumber: tuple[str, ...]
    reasons: tuple[TieBreakReasonDetail, ...]
    ambiguous: bool


@dataclass(frozen=True, slots=True)
class Collision:
    """A serial held by two or more distinct ADR paths."""

    serial: int
    paths: tuple[PathEvidence, ...]
    tie_break: TieBreak


@dataclass(frozen=True, slots=True)
class SweepReport:
    """The complete result of one visible-namespace scan."""

    repository: str
    inventory: RefInventory
    serials: tuple[SerialEntry, ...]
    collisions: tuple[Collision, ...]
    warnings: tuple[SweepWarning, ...]
    errors: tuple[str, ...]
    shallow: bool

    @property
    def highest_serial(self) -> int | None:
        """Return the highest visible serial, or ``None`` for an empty namespace."""
        if not self.serials:
            return None
        return self.serials[-1].serial

    @property
    def ref_count(self) -> int:
        """Return the number of refs scanned, including a detached HEAD."""
        return len(self.inventory.tips) + (
            1 if self.inventory.detached_head is not None else 0
        )

    @property
    def status(self) -> SweepStatus:
        """Return the domain outcome for this report."""
        if self.errors:
            return SweepStatus.INCOMPLETE
        if self.collisions:
            return SweepStatus.COLLISION
        return SweepStatus.CLEAN


def parse_adr_path(path: str) -> AdrPath | None:
    """Parse a canonical ADR path, returning ``None`` for another path."""
    match = ADR_PATH_PATTERN.fullmatch(path)
    if match is None:
        return None
    return AdrPath(
        serial=int(match.group("serial")),
        path=path,
        slug=match.group("slug"),
    )


def _stash_code_spans(text: str) -> tuple[str, list[str]]:
    """Replace each code span with a sentinel and return its literal content."""
    code_spans: list[str] = []

    def stash(match: re.Match[str]) -> str:
        """Record the literal content and return a decoration-proof sentinel."""
        code_spans.append(match.group("inner"))
        return f"\x00{len(code_spans) - 1}\x00"

    return _MARKDOWN_CODE_SPAN.sub(stash, text), code_spans


def _restore_code_spans(text: str, code_spans: list[str]) -> str:
    """Replace stashed code-span sentinels with their literal content."""
    for index, inner in enumerate(code_spans):
        text = text.replace(f"\x00{index}\x00", inner)
    return text


def _normalize_markdown_decoration(text: str) -> str:
    """Remove closing hashes and matched emphasis spans from stashed text.

    Code spans must already be stashed, so their literal markers are never
    interpreted as decoration.
    """
    title = _MARKDOWN_CLOSING_HASHES.sub("", text).strip()
    while True:
        trimmed = title
        for pattern in _MARKDOWN_EMPHASIS_SPANS:
            trimmed = pattern.sub(
                lambda match: match.group("inner"), trimmed
            )
        trimmed = _MARKDOWN_CLOSING_HASHES.sub("", trimmed)
        trimmed = _MARKDOWN_LEADING_EMPHASIS.sub("", trimmed)
        trimmed = _MARKDOWN_TRAILING_EMPHASIS.sub("", trimmed)
        trimmed = trimmed.strip()
        if trimmed == title:
            return title
        title = trimmed


def _strip_markdown_title_decoration(text: str) -> str:
    """Return ``text`` without closing hashes or Markdown emphasis spans.

    Markdown closing hashes are removed first, so ``# ADR 0084: Alpha ###``
    compares as ``Alpha``. Matched emphasis spans are then unwrapped wherever
    they appear, so ``**Zulu** and more`` compares as ``Zulu and more``. Code
    spans render literally, so their content is stashed before normalization
    and restored afterwards: ``**`` inside backticks stays comparison text.
    A hash that is part of a word, such as ``C#``, never matches the
    closing-hash pattern, and underscores inside a word are not emphasis.
    """
    stashed, code_spans = _stash_code_spans(text)
    return _restore_code_spans(
        _normalize_markdown_decoration(stashed), code_spans
    )


def extract_adr_title_or_none(text: str) -> str | None:
    """Return the title from an ADR's first level-one heading, if any.

    The canonical heading is ``# Architectural decision record (ADR) nnnn:
    <title>``. Shorter headings such as ``# ADR nnnn: <title>`` and
    ``# ADR nnnn — <title>`` are accepted, including a prefix that renders as
    a code span. Markdown closing hashes and leading and trailing emphasis or
    code markers are removed before comparison. ``None`` means the first
    non-empty line is not a usable heading, or a recognized ADR prefix is
    followed by an empty title.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("# "):
            return None
        raw_heading = stripped[2:].strip()
        prefix_candidate = _MARKDOWN_LEADING_EMPHASIS_ONLY.sub(
            "", raw_heading
        ).strip()
        leading_span = _LEADING_CODE_SPAN_PATTERN.match(prefix_candidate)
        if leading_span is not None:
            inner = leading_span.group("inner").strip()
            rest = leading_span.group("rest").strip()
            if _ADR_PREFIX_ONLY_PATTERN.fullmatch(inner):
                title = _strip_markdown_title_decoration(rest)
                return title or None
            if not rest:
                complete = _ADR_TITLE_PREFIX_PATTERN.match(inner)
                if complete is not None:
                    title = _strip_markdown_title_decoration(
                        complete.group("title")
                    )
                    return title or None
        stashed, code_spans = _stash_code_spans(raw_heading)
        heading = _normalize_markdown_decoration(stashed)
        prefix_heading = _MARKDOWN_LEADING_EMPHASIS.sub("", heading).strip()
        match = _ADR_TITLE_PREFIX_PATTERN.match(prefix_heading)
        if match is not None:
            title = _normalize_markdown_decoration(match.group("title"))
            if not title:
                return None
        else:
            title = heading
        title = _restore_code_spans(title, code_spans)
        return title or None
    return None


def extract_adr_title(text: str, fallback: str) -> str:
    """Return the ADR heading title, or the fallback title slug."""
    title = extract_adr_title_or_none(text)
    return fallback if title is None else title