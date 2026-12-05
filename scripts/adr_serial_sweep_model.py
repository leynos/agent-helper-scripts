"""Domain model and read-only port for the ADR serial namespace sweep.

The module holds no process boundary. It defines the canonical path parser,
the report vocabulary, and the `GitReader` protocol that the orchestration
and the cuprum adapter share.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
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

#: Leading or trailing Markdown emphasis and code markers on a heading title.
_MARKDOWN_EDGE_EMPHASIS = re.compile(r"^(?:\*\*|__|\*|_|`)+|(?:\*\*|__|\*|_|`)+$")

#: Status for a complete scan with no collisions.
EXIT_CLEAN = 0

#: Status for a complete scan that found at least one collision.
EXIT_COLLISION = 1

#: Status for an incomplete scan or a failed Git command.
EXIT_ERROR = 2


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
    """Identity and dates for one commit reported by ``git log``."""

    commit: str
    author_datetime: datetime
    committer_datetime: datetime


class GitReader(Protocol):
    """Read-only Git operations the sweep needs from a repository."""

    @property
    def root(self) -> Path:
        """Return the repository root the reader operates in."""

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
    error: str | None = None
    title_error: str | None = None

    @property
    def determinate(self) -> bool:
        """Return whether exactly one introduction commit is visible."""
        return self.error is None and len(self.introductions) == 1


@dataclass(frozen=True, slots=True)
class TieBreak:
    """The result of applying the shared duplicate-serial tie-break."""

    retain: str | None
    renumber: tuple[str, ...]
    reasons: tuple[str, ...]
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

    repository: Path
    inventory: RefInventory
    serials: tuple[SerialEntry, ...]
    collisions: tuple[Collision, ...]
    warnings: tuple[str, ...]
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
    def exit_code(self) -> int:
        """Return the documented exit status for this report."""
        if self.errors:
            return EXIT_ERROR
        if self.collisions:
            return EXIT_COLLISION
        return EXIT_CLEAN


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


def extract_adr_title_or_none(text: str) -> str | None:
    """Return the title from an ADR's first level-one heading, if any.

    The canonical heading is ``# Architectural decision record (ADR) nnnn:
    <title>``. Shorter headings such as ``# ADR nnnn: <title>`` and
    ``# ADR nnnn — <title>`` are accepted. Leading and trailing Markdown
    emphasis or code markers are removed before comparison. ``None`` means the
    first non-empty line is not a usable heading.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("# "):
            return None
        heading = stripped[2:].strip()
        filtered_heading = _MARKDOWN_EDGE_EMPHASIS.sub("", heading).strip()
        match = _ADR_TITLE_PREFIX_PATTERN.match(filtered_heading)
        if match is not None:
            title = match.group("title").strip()
            if not title:
                return None
        else:
            title = heading
        title = _MARKDOWN_EDGE_EMPHASIS.sub("", title).strip()
        return title or None
    return None


def extract_adr_title(text: str, fallback: str) -> str:
    """Return the ADR heading title, or the fallback title slug."""
    title = extract_adr_title_or_none(text)
    return fallback if title is None else title