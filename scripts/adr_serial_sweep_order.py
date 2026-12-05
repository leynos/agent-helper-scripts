"""Introduction evidence and duplicate-serial ordering for the ADR sweep."""

from __future__ import annotations

from dataclasses import replace
from functools import cmp_to_key

from adr_serial_sweep_model import (
    AdrHolder,
    GitReader,
    IntroductionEvidence,
    PathEvidence,
    SweepError,
    TieBreak,
    extract_adr_title,
)


def gather_evidence(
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


def decide_tie_break(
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
        first_key = first.title.casefold()
        second_key = second.title.casefold()
        if first_key == second_key:
            return (
                None,
                f"both paths were introduced in {first_introduction.commit} "
                f"with the same title {first.title!r}; the title tie-break "
                "cannot order them",
                None,
            )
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