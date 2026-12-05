"""Scan every visible Git ref for architectural decision record serial collisions.

Architectural decision record (ADR) serials are allocated from a namespace
shared by every open branch, but a checkout sees only the refs it has fetched.
This module reads the committed trees of every non-symbolic local branch and
remote-tracking ref, plus a detached ``HEAD``, and reports which refs hold which
canonical ``docs/adrs/adr-nnnn-title-slug.md`` paths. It never checks out a
branch, changes a ref, or renumbers a file.

The scan is deliberately split at a port. `sweep` depends only on the
`GitReader` protocol, so its ordering and tie-break rules can be exercised with
an in-memory reader. `CuprumGitReader` is the adapter that runs read-only Git
commands through cuprum.

Exit statuses are part of the command's contract:

``EXIT_CLEAN`` (0)
    The visible namespace has no collision and every Git command succeeded.
``EXIT_COLLISION`` (1)
    At least one serial is held by two or more distinct ADR paths.
``EXIT_ERROR`` (2)
    The scan was incomplete because a Git command failed, or because a
    collision's ordering evidence could not be retrieved. This status takes
    precedence over ``EXIT_COLLISION`` so a caller never mistakes an incomplete
    scan for a complete one.

A shallow clone is not a failed scan: committed trees are still complete, so
the namespace inventory is valid, but introduction commits may be missing or
may be the shallow boundary. In that case the tie-break is reported as
unresolved rather than guessed, and the exit status remains
``EXIT_COLLISION`` when a collision exists.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cmp_to_key
from pathlib import Path
import re
from typing import Protocol

from cuprum import (
    GIT,
    CommandResult,
    ExecutionContext,
    ProgramCatalogue,
    RunOutputOptions,
    scoped,
    sh,
)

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
    r"(?:ADR[-\s]+)?[0-9]{4}\s*[—–:.\-]\s*(?P<title>.+)$",
    re.IGNORECASE,
)

#: Status for a complete scan with no collisions.
EXIT_CLEAN = 0

#: Status for a complete scan that found at least one collision.
EXIT_COLLISION = 1

#: Status for an incomplete scan or a failed Git command.
EXIT_ERROR = 2

#: Wall-clock limit for one Git command, in seconds.
COMMAND_TIMEOUT_SECONDS = 120.0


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


class CuprumGitReader:
    """Read Git objects through cuprum without checking out a branch."""

    def __init__(self, repository: Path) -> None:
        """Resolve ``repository`` to a Git root and build the Git catalogue."""
        self._requested = repository.expanduser().resolve()
        self._catalogue = ProgramCatalogue.from_programs(
            GIT, name="adr-serial-sweep"
        )
        self._make = sh.make(GIT, catalogue=self._catalogue)
        self._root = self._resolve_root()

    @property
    def root(self) -> Path:
        """Return the resolved repository root or bare Git directory."""
        return self._root

    def _resolve_root(self) -> Path:
        """Return the work-tree root, falling back to a bare repository path."""
        if not self._requested.exists():
            raise SweepError(
                f"repository path does not exist: {self._requested}"
            )
        top_level = self._run_command(
            self._requested,
            "rev-parse",
            "--show-toplevel",
            allow_failure=True,
        )
        if top_level.ok and top_level.stdout.strip():
            return Path(top_level.stdout.strip()).resolve()
        git_directory = self._run_command(
            self._requested,
            "rev-parse",
            "--absolute-git-dir",
            allow_failure=True,
        )
        if git_directory.ok and git_directory.stdout.strip():
            return Path(git_directory.stdout.strip()).resolve()
        detail = (top_level.stderr or git_directory.stderr or "").strip()
        suffix = f" ({detail})" if detail else ""
        raise SweepError(f"not a Git repository: {self._requested}{suffix}")

    def _run_command(
        self,
        cwd: Path,
        *args: str,
        allow_failure: bool = False,
    ) -> CommandResult:
        """Run one read-only Git command and capture its output.

        Parameters
        ----------
        cwd
            Directory in which Git runs.
        *args
            Git subcommand and arguments.
        allow_failure
            Return a non-zero result instead of raising. Callers that inspect a
            documented non-zero status, such as ``merge-base --is-ancestor``,
            set this.

        Returns
        -------
        CommandResult
            The captured process result.

        Raises
        ------
        SweepError
            If Git cannot be started, times out, or exits non-zero while
            ``allow_failure`` is false.
        """
        command = self._make(*args)
        try:
            with scoped(catalogue=self._catalogue):
                result = command.run_sync(
                    context=ExecutionContext(
                        cwd=cwd,
                        env={
                            "GIT_OPTIONAL_LOCKS": "0",
                            "GIT_PAGER": "cat",
                            "GIT_TERMINAL_PROMPT": "0",
                            "LC_ALL": "C",
                        },
                        timeout=COMMAND_TIMEOUT_SECONDS,
                    ),
                    output=RunOutputOptions(capture=True),
                )
        except FileNotFoundError as error:
            raise SweepError(
                "git is required, but was not found on PATH"
            ) from error
        except OSError as error:
            raise SweepError(f"cannot run git: {error}") from error

        if getattr(result, "timed_out", False):
            raise SweepError(
                f"git {' '.join(args)} timed out after "
                f"{COMMAND_TIMEOUT_SECONDS:g}s"
            )
        if not allow_failure and not result.ok:
            raise SweepError(self._failure(args, result))
        return result

    def _run(
        self, *args: str, allow_failure: bool = False
    ) -> CommandResult:
        """Run a read-only Git command in the resolved repository root."""
        return self._run_command(self._root, *args, allow_failure=allow_failure)

    @staticmethod
    def _failure(args: Iterable[str], result: CommandResult) -> str:
        """Return one deterministic diagnostic for a failed Git command."""
        detail = (result.stderr or "").strip()
        command = " ".join(args)
        if detail:
            return (
                f"git {command} failed with status {result.exit_code}: {detail}"
            )
        return f"git {command} failed with status {result.exit_code}"

    def inventory(self) -> RefInventory:
        """Return every non-symbolic branch and remote-tracking ref."""
        result = self._run(
            "for-each-ref",
            "--format=%(refname)%09%(objectname)%09%(symref)",
            "refs/heads",
            "refs/remotes",
        )
        tips: list[RefTip] = []
        local_count = 0
        remote_count = 0
        remote_names: set[str] = set()
        for line in result.stdout.splitlines():
            if not line:
                continue
            fields = line.split("\t")
            if len(fields) != 3:
                raise SweepError(
                    f"unexpected git for-each-ref output: {line!r}"
                )
            ref, commit, symref = fields
            if symref:
                continue
            tips.append(RefTip(ref=ref, commit=commit))
            if ref.startswith("refs/heads/"):
                local_count += 1
            elif ref.startswith("refs/remotes/"):
                remote_count += 1
                remainder = ref[len("refs/remotes/") :]
                if "/" in remainder:
                    remote_names.add(remainder.split("/", 1)[0])
        tips.sort(key=lambda tip: tip.ref)
        return RefInventory(
            tips=tuple(tips),
            detached_head=self._detached_head(),
            local_count=local_count,
            remote_count=remote_count,
            remote_names=tuple(sorted(remote_names)),
        )

    def _detached_head(self) -> str | None:
        """Return the detached ``HEAD`` commit, or ``None`` when attached."""
        symbolic = self._run(
            "symbolic-ref", "--quiet", "HEAD", allow_failure=True
        )
        if symbolic.ok:
            return None
        if symbolic.exit_code != 1:
            raise SweepError(self._failure(("symbolic-ref", "--quiet", "HEAD"), symbolic))
        head = self._run(
            "rev-parse",
            "--verify",
            "--quiet",
            "HEAD",
            allow_failure=True,
        )
        if head.ok and head.stdout.strip():
            return head.stdout.strip()
        if head.exit_code == 1:
            return None
        raise SweepError(
            self._failure(("rev-parse", "--verify", "--quiet", "HEAD"), head)
        )

    def adr_paths_at(self, commit: str) -> tuple[str, ...]:
        """Return every tree path under :data:`ADR_DIRECTORY` at ``commit``."""
        result = self._run(
            "ls-tree",
            "-r",
            "--name-only",
            "--full-tree",
            commit,
            "--",
            ADR_DIRECTORY,
        )
        return tuple(line for line in result.stdout.splitlines() if line)

    def introductions(self, revision: str, path: str) -> tuple[CommitInfo, ...]:
        """Return every addition of ``path`` reachable from ``revision``."""
        result = self._run(
            "log",
            "--diff-filter=A",
            "--no-renames",
            "--format=%H%x09%aI%x09%cI",
            revision,
            "--",
            path,
        )
        introductions: list[CommitInfo] = []
        for line in result.stdout.splitlines():
            if not line:
                continue
            fields = line.split("\t")
            if len(fields) != 3:
                raise SweepError(
                    f"unexpected git log output for {path!r}: {line!r}"
                )
            commit, author_date, committer_date = fields
            introductions.append(
                CommitInfo(
                    commit=commit,
                    author_datetime=datetime.fromisoformat(author_date),
                    committer_datetime=datetime.fromisoformat(committer_date),
                )
            )
        return tuple(introductions)

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Return whether ``ancestor`` is an ancestor of ``descendant``."""
        result = self._run(
            "merge-base",
            "--is-ancestor",
            ancestor,
            descendant,
            allow_failure=True,
        )
        if result.exit_code == 0:
            return True
        if result.exit_code == 1:
            return False
        raise SweepError(
            self._failure(
                ("merge-base", "--is-ancestor", ancestor, descendant), result
            )
        )

    def is_shallow(self) -> bool:
        """Return whether the repository has a shallow history."""
        result = self._run("rev-parse", "--is-shallow-repository")
        value = result.stdout.strip()
        if value == "true":
            return True
        if value == "false":
            return False
        raise SweepError(
            f"unexpected git rev-parse --is-shallow-repository output: "
            f"{value!r}"
        )

    def file_text(self, revision: str, path: str) -> str:
        """Return the committed contents of ``path`` at ``revision``."""
        result = self._run("show", f"{revision}:{path}")
        return result.stdout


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
    def exit_code(self) -> int:
        """Return the documented exit status for this report."""
        if self.errors:
            return EXIT_ERROR
        if self.collisions:
            return EXIT_COLLISION
        return EXIT_CLEAN


def parse_adr_path(path: str) -> AdrPath | None:
    """Parse a canonical ADR path, returning ``None`` for another path."""
    match = ADR_PATH_PATTERN.match(path)
    if match is None:
        return None
    return AdrPath(
        serial=int(match.group("serial")),
        path=path,
        slug=match.group("slug"),
    )


def extract_adr_title(text: str, fallback: str) -> str:
    """Return the title from an ADR's first level-one heading.

    The canonical heading is ``# Architectural decision record (ADR) nnnn:
    <title>``. A shorter ``# ADR nnnn: <title>`` heading is accepted, and the
    fallback title slug is returned when the first non-empty line is not a
    usable heading.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("# "):
            return fallback
        heading = stripped[2:].strip()
        match = _ADR_TITLE_PREFIX_PATTERN.match(heading)
        return match.group("title").strip() if match else heading
    return fallback


def sweep(reader: GitReader) -> SweepReport:
    """Scan every visible ref and return the serial namespace report.

    Parameters
    ----------
    reader
        Read-only Git port for the target repository.

    Returns
    -------
    SweepReport
        The inventory, collisions, warnings, and any evidence errors.

    Raises
    ------
    SweepError
        If ref enumeration or committed-tree listing fails. Evidence failures
        are recorded in the report instead so the collision still reaches the
        caller.
    """
    inventory = reader.inventory()
    shallow = reader.is_shallow()
    tips = list(inventory.tips)
    if inventory.detached_head is not None:
        tips.append(RefTip(ref="HEAD", commit=inventory.detached_head))

    commit_paths: dict[str, tuple[str, ...]] = {}
    path_refs: dict[AdrPath, set[str]] = {}
    for tip in tips:
        paths = commit_paths.get(tip.commit)
        if paths is None:
            paths = reader.adr_paths_at(tip.commit)
            commit_paths[tip.commit] = paths
        for path in paths:
            adr = parse_adr_path(path)
            if adr is not None:
                path_refs.setdefault(adr, set()).add(tip.ref)

    serial_holders: dict[int, list[AdrHolder]] = {}
    for adr, refs in path_refs.items():
        serial_holders.setdefault(adr.serial, []).append(
            AdrHolder(adr=adr, refs=tuple(sorted(refs)))
        )
    serials = tuple(
        SerialEntry(
            serial=serial,
            holders=tuple(
                sorted(holders, key=lambda holder: holder.adr.path)
            ),
        )
        for serial, holders in sorted(serial_holders.items())
    )

    warnings: list[str] = []
    if inventory.remote_count == 0:
        warnings.append(
            "no remote-tracking refs are visible; fetch all configured "
            "remotes before treating this as an estate-wide check"
        )
    if shallow:
        warnings.append(
            "history is shallow; introduction evidence may be incomplete "
            "(run git fetch --unshallow before relying on the tie-break)"
        )

    commit_by_ref = {tip.ref: tip.commit for tip in tips}
    collisions: list[Collision] = []
    errors: list[str] = []
    for entry in serials:
        if not entry.is_collision:
            continue
        evidences: list[PathEvidence] = []
        for holder in entry.holders:
            evidence, evidence_errors = _gather_evidence(
                reader, holder, commit_by_ref
            )
            evidences.append(evidence)
            errors.extend(evidence_errors)
        tie_break, tie_errors = _decide_tie_break(
            reader, tuple(evidences), shallow
        )
        errors.extend(tie_errors)
        collisions.append(
            Collision(
                serial=entry.serial,
                paths=tuple(evidences),
                tie_break=tie_break,
            )
        )

    return SweepReport(
        repository=reader.root,
        inventory=inventory,
        serials=serials,
        collisions=tuple(collisions),
        warnings=tuple(warnings),
        errors=tuple(dict.fromkeys(errors)),
        shallow=shallow,
    )


def _gather_evidence(
    reader: GitReader,
    holder: AdrHolder,
    commit_by_ref: dict[str, str],
) -> tuple[PathEvidence, tuple[str, ...]]:
    """Collect introduction and title evidence for one colliding path."""
    refs_by_commit: dict[str, set[str]] = {}
    for ref in holder.refs:
        commit = commit_by_ref[ref]
        refs_by_commit.setdefault(commit, set()).add(ref)

    introductions: dict[str, IntroductionEvidence] = {}
    introduction_errors: list[str] = []
    title_errors: list[str] = []
    for commit in sorted(refs_by_commit):
        try:
            found = reader.introductions(commit, holder.adr.path)
        except SweepError as error:
            introduction_errors.append(f"{holder.adr.path}: {error}")
            continue
        for info in found:
            refs = tuple(sorted(refs_by_commit[commit]))
            existing = introductions.get(info.commit)
            if existing is None:
                introductions[info.commit] = IntroductionEvidence(
                    commit=info.commit,
                    author_datetime=info.author_datetime,
                    committer_datetime=info.committer_datetime,
                    refs=refs,
                )
            else:
                introductions[info.commit] = replace(
                    existing, refs=tuple(sorted(set(existing.refs) | set(refs)))
                )

    ordered = tuple(
        sorted(
            introductions.values(),
            key=lambda evidence: (evidence.author_datetime, evidence.commit),
        )
    )

    title = holder.adr.slug
    title_error: str | None = None
    if ordered:
        revision = ordered[0].commit
    else:
        revision = commit_by_ref[holder.refs[0]]
    try:
        title = extract_adr_title(
            reader.file_text(revision, holder.adr.path),
            fallback=holder.adr.slug,
        )
    except SweepError as error:
        title_error = str(error)
        title_errors.append(f"{holder.adr.path}: {title_error}")

    evidence = PathEvidence(
        adr=holder.adr,
        refs=holder.refs,
        introductions=ordered,
        title=title,
        error=introduction_errors[0] if introduction_errors else None,
        title_error=title_error,
    )
    return evidence, tuple([*introduction_errors, *title_errors])


def _pair_key(first: str, second: str) -> tuple[str, str]:
    """Return an orientation-independent key for a pair of ADR paths."""
    return (first, second) if first < second else (second, first)


def _decide_tie_break(
    reader: GitReader,
    evidences: tuple[PathEvidence, ...],
    shallow: bool,
) -> tuple[TieBreak, tuple[str, ...]]:
    """Apply the ancestry, author-date, and title tie-break to one collision."""
    paths = tuple(evidence.adr.path for evidence in evidences)
    errors: list[str] = []

    if shallow:
        return (
            TieBreak(
                retain=None,
                renumber=paths,
                reasons=(
                    "the repository has a shallow history, so introduction "
                    "commits are incomplete; run git fetch --unshallow and "
                    "repeat the sweep",
                ),
                ambiguous=True,
            ),
            (),
        )

    indeterminate = [
        evidence for evidence in evidences if not evidence.determinate
    ]
    if indeterminate:
        reasons: list[str] = []
        for evidence in indeterminate:
            if evidence.error is not None:
                reasons.append(f"{evidence.adr.path}: {evidence.error}")
            elif not evidence.introductions:
                reasons.append(
                    f"{evidence.adr.path}: no introduction commit is visible"
                )
            else:
                commits = ", ".join(
                    introduction.commit
                    for introduction in evidence.introductions
                )
                reasons.append(
                    f"{evidence.adr.path}: multiple introduction commits are "
                    f"visible ({commits})"
                )
        return (
            TieBreak(
                retain=None,
                renumber=paths,
                reasons=tuple(reasons),
                ambiguous=True,
            ),
            tuple(errors),
        )

    evidence_by_path = {
        evidence.adr.path: evidence for evidence in evidences
    }
    ordering: dict[tuple[str, str], tuple[str | None, str]] = {}
    for index, first in enumerate(paths):
        for second in paths[index + 1 :]:
            earlier, reason, pair_error = _compare_pair(
                reader,
                evidence_by_path[first],
                evidence_by_path[second],
            )
            ordering[_pair_key(first, second)] = (earlier, reason)
            if pair_error is not None:
                errors.append(pair_error)

    ambiguous_pairs = [
        (first, second, reason)
        for (first, second), (earlier, reason) in ordering.items()
        if earlier is None
    ]
    if ambiguous_pairs:
        reasons = tuple(
            f"{first} and {second}: {reason}"
            for first, second, reason in ambiguous_pairs
        )
        return (
            TieBreak(
                retain=None,
                renumber=paths,
                reasons=reasons,
                ambiguous=True,
            ),
            tuple(errors),
        )

    wins: dict[str, set[str]] = {path: set() for path in paths}
    for (first, second), (earlier, _reason) in ordering.items():
        loser = second if earlier == first else first
        wins[earlier].add(loser)

    def compare(first: str, second: str) -> int:
        """Compare two paths by their resolved pair ordering."""
        if second in wins[first]:
            return -1
        if first in wins[second]:
            return 1
        return 0

    order = sorted(paths, key=cmp_to_key(compare))
    for index, first in enumerate(order):
        for second in order[index + 1 :]:
            if second not in wins[first]:
                reason = (
                    f"{first} and {second} are not totally ordered by the "
                    "available ancestry and author-date evidence"
                )
                return (
                    TieBreak(
                        retain=None,
                        renumber=paths,
                        reasons=(reason,),
                        ambiguous=True,
                    ),
                    tuple(errors),
                )

    reasons = tuple(
        ordering[_pair_key(first, second)][1]
        for index, first in enumerate(order)
        for second in order[index + 1 :]
    )
    return (
        TieBreak(
            retain=order[0],
            renumber=tuple(order[1:]),
            reasons=reasons,
            ambiguous=False,
        ),
        tuple(errors),
    )


def _compare_pair(
    reader: GitReader,
    first: PathEvidence,
    second: PathEvidence,
) -> tuple[str | None, str, str | None]:
    """Compare two ADR paths with ancestry, author date, then title order.

    Returns the earlier path, a human-readable reason, and an optional Git
    error. A ``None`` earlier path means the pair is genuinely ambiguous.
    """
    first_introduction = first.introductions[0]
    second_introduction = second.introductions[0]
    if first_introduction.commit == second_introduction.commit:
        if first.title_error is not None:
            return (
                None,
                f"cannot read the title of {first.adr.path}: {first.title_error}",
                first.title_error,
            )
        if second.title_error is not None:
            return (
                None,
                f"cannot read the title of {second.adr.path}: {second.title_error}",
                second.title_error,
            )
        first_key = (first.title.casefold(), first.adr.path)
        second_key = (second.title.casefold(), second.adr.path)
        if first_key < second_key:
            return (
                first.adr.path,
                f"both paths were introduced in {first_introduction.commit}; "
                f"title {first.title!r} sorts before {second.title!r}",
                None,
            )
        return (
            second.adr.path,
            f"both paths were introduced in {first_introduction.commit}; "
            f"title {second.title!r} sorts before {first.title!r}",
            None,
        )

    try:
        first_is_ancestor = reader.is_ancestor(
            first_introduction.commit, second_introduction.commit
        )
        second_is_ancestor = reader.is_ancestor(
            second_introduction.commit, first_introduction.commit
        )
    except SweepError as error:
        return (
            None,
            f"cannot compare introduction commits: {error}",
            str(error),
        )

    if first_is_ancestor and second_is_ancestor:
        return (
            None,
            "each introduction commit is an ancestor of the other",
            None,
        )
    if first_is_ancestor:
        return (
            first.adr.path,
            f"introduction commit {first_introduction.commit} is an ancestor "
            f"of {second_introduction.commit}",
            None,
        )
    if second_is_ancestor:
        return (
            second.adr.path,
            f"introduction commit {second_introduction.commit} is an ancestor "
            f"of {first_introduction.commit}",
            None,
        )
    if first_introduction.author_datetime < second_introduction.author_datetime:
        return (
            first.adr.path,
            f"author date {first_introduction.author_datetime.isoformat()} "
            f"precedes {second_introduction.author_datetime.isoformat()}; "
            "the histories are incomparable",
            None,
        )
    if second_introduction.author_datetime < first_introduction.author_datetime:
        return (
            second.adr.path,
            f"author date {second_introduction.author_datetime.isoformat()} "
            f"precedes {first_introduction.author_datetime.isoformat()}; "
            "the histories are incomparable",
            None,
        )
    return (
        None,
        "the author dates are equal and neither introduction commit is an "
        "ancestor of the other",
        None,
    )


def format_report(report: SweepReport) -> str:
    """Render a report as deterministic, human-readable text."""
    inventory = report.inventory
    detached = "yes" if inventory.detached_head is not None else "no"
    remotes = ", ".join(inventory.remote_names) if inventory.remote_names else "none"
    lines = [
        "ADR serial namespace sweep",
        f"repository: {report.repository}",
        (
            f"refs scanned: {len(inventory.tips)} "
            f"(local branches: {inventory.local_count}, "
            f"remote-tracking: {inventory.remote_count}, "
            f"detached HEAD: {detached})"
        ),
        f"remotes: {remotes}",
        f"history: {'shallow' if report.shallow else 'complete'}",
    ]
    if report.warnings:
        lines.append("warnings:")
        lines.extend(f"  - {warning}" for warning in report.warnings)
    lines.append("")
    lines.append("serials:")
    if report.serials:
        for entry in report.serials:
            for index, holder in enumerate(entry.holders):
                if index == 0:
                    lines.append(f"  {entry.serial:04d}  {holder.adr.path}")
                else:
                    lines.append(f"        {holder.adr.path}")
                lines.append(f"        refs: {', '.join(holder.refs)}")
    else:
        lines.append("  (empty namespace)")
    lines.append("")
    lines.append("collisions:")
    if report.collisions:
        for collision in report.collisions:
            lines.extend(_format_collision(collision))
    else:
        lines.append("  none")
    lines.append("")
    if report.highest_serial is None:
        lines.append("highest visible serial: none (empty namespace)")
    else:
        lines.append(f"highest visible serial: {report.highest_serial:04d}")
    if report.errors:
        lines.append("")
        lines.append("errors:")
        lines.extend(f"  - {error}" for error in report.errors)
    return "\n".join(lines)


def _format_collision(collision: Collision) -> list[str]:
    """Render one collision and its tie-break evidence."""
    lines = [
        f"  {collision.serial:04d}: {len(collision.paths)} distinct ADR paths"
    ]
    for evidence in collision.paths:
        lines.append(f"    {evidence.adr.path}")
        lines.append(f"      refs: {', '.join(evidence.refs)}")
        if evidence.error is not None:
            lines.append(
                f"      introduction: unavailable ({evidence.error})"
            )
        elif not evidence.introductions:
            lines.append(
                "      introduction: not determinable from the visible history"
            )
        elif len(evidence.introductions) == 1:
            introduction = evidence.introductions[0]
            lines.append(
                f"      introduction: {introduction.commit} "
                f"{introduction.author_datetime.isoformat()} "
                f"(author date; seen on {', '.join(introduction.refs)})"
            )
        else:
            lines.append(
                "      introduction: multiple additions visible; evidence is "
                "ambiguous"
            )
            for introduction in evidence.introductions:
                lines.append(
                    f"        - {introduction.commit} "
                    f"{introduction.author_datetime.isoformat()} "
                    f"(seen on {', '.join(introduction.refs)})"
                )
        if evidence.title_error is not None:
            lines.append(f"      title: unavailable ({evidence.title_error})")
        lines.append(
            "      retrieve: git log --diff-filter=A --no-renames "
            "--format='%H %aI %cI' <REF> -- "
            f"{evidence.adr.path}"
        )
    tie_break = collision.tie_break
    if tie_break.ambiguous:
        lines.append("    tie-break: unresolved")
        for reason in tie_break.reasons:
            lines.append(f"      reason: {reason}")
        lines.append(
            "      action: resolve the order by hand before publication; "
            "the sweep does not renumber files"
        )
    else:
        lines.append(f"    tie-break: {tie_break.retain} is earlier")
        for reason in tie_break.reasons:
            lines.append(f"      reason: {reason}")
        lines.append(f"      retain: {tie_break.retain}")
        lines.append(f"      renumber: {', '.join(tie_break.renumber)}")
    return lines