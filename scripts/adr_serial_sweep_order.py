"""Introduction evidence and duplicate-serial ordering for the ADR sweep.

`gather_evidence` reads each colliding path's introduction commits and
level-one title through the `GitReader` port, and `decide_tie_break` applies
the shared rule: ancestry first, then case-folded title order for paths
introduced in the same commit. A result is unresolved when the history is
shallow, three or more paths share the serial, a path has no single
introduction, or the introduction commits are incomparable. The orchestrator
in `adr_serial_sweep` calls both functions.
"""

from __future__ import annotations

from dataclasses import replace
from functools import cmp_to_key

from adr_serial_sweep_model import (
    AdrHolder,
    GitReader,
    IntroductionEvidence,
    PathEvidence,
    SweepError,
    SweepFailure,
    SweepOperation,
    TieBreak,
    TieBreakReason,
    TieBreakReasonDetail,
    extract_adr_title_or_none,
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
    introduction_failures: list[SweepFailure] = []
    title_errors: list[str] = []
    for commit in sorted(refs_by_commit):
        try:
            found = reader.introductions(commit, holder.adr.path)
        except SweepError as error:
            introduction_errors.append(f"{holder.adr.path}: {error}")
            introduction_failures.append(
                SweepFailure(
                    operation=SweepOperation.INTRODUCTIONS,
                    detail=str(error),
                )
            )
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
    title_from_heading = False
    title_error: SweepFailure | None = None
    if ordered:
        revision = ordered[0].commit
    else:
        revision = commit_by_ref[holder.refs[0]]
    try:
        extracted = extract_adr_title_or_none(
            reader.file_text(revision, holder.adr.path)
        )
        if extracted is not None:
            title = extracted
            title_from_heading = True
    except SweepError as error:
        title_error = SweepFailure(
            operation=SweepOperation.TITLE,
            detail=str(error),
        )
        title_errors.append(f"{holder.adr.path}: {title_error.detail}")

    evidence = PathEvidence(
        adr=holder.adr,
        refs=holder.refs,
        introductions=ordered,
        title=title,
        title_from_heading=title_from_heading,
        error=(
            introduction_failures[0] if introduction_failures else None
        ),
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
    """Apply the precedence rule to one collision.

    Ancestry orders distinct introduction commits, and the case-folded
    level-one title orders a same-commit pair. Author dates are reported as
    evidence only; incomparable introduction commits, shallow history, and
    three or more claimants remain unresolved.
    """
    paths = tuple(evidence.adr.path for evidence in evidences)
    if shallow:
        return (
            _unresolved(
                paths,
                (
                    TieBreakReasonDetail(
                        code=TieBreakReason.SHALLOW_HISTORY
                    ),
                ),
            ),
            (),
        )

    indeterminate = _indeterminate_reasons(evidences)
    if indeterminate:
        reasons = list(indeterminate)
        if len(evidences) > 2:
            reasons.append(
                TieBreakReasonDetail(
                    code=TieBreakReason.MAINTAINER_CHOICE
                )
            )
        return _unresolved(paths, tuple(reasons)), ()
    if len(evidences) > 2:
        return (
            _unresolved(
                paths,
                (
                    TieBreakReasonDetail(
                        code=TieBreakReason.MAINTAINER_CHOICE
                    ),
                ),
            ),
            (),
        )

    evidence_by_path = {
        evidence.adr.path: evidence for evidence in evidences
    }
    ordering, errors = _pairwise_ordering(reader, paths, evidence_by_path)
    ambiguous_pairs = [
        (first, second, reason)
        for (first, second), (earlier, reason) in ordering.items()
        if earlier is None
    ]
    if ambiguous_pairs:
        reasons = tuple(
            replace(reason, pair_paths=(first, second))
            for first, second, reason in ambiguous_pairs
        )
        return _unresolved(paths, reasons), tuple(errors)

    order, cycle_reason = _total_order(paths, ordering)
    if order is None:
        return _unresolved(paths, (cycle_reason,)), tuple(errors)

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


def _unresolved(
    paths: tuple[str, ...],
    reasons: tuple[TieBreakReasonDetail, ...],
) -> TieBreak:
    """Return the unresolved result shared by every ambiguous outcome."""
    return TieBreak(retain=None, renumber=paths, reasons=reasons, ambiguous=True)


def _indeterminate_reasons(
    evidences: tuple[PathEvidence, ...],
) -> tuple[TieBreakReasonDetail, ...]:
    """Return reasons for paths without exactly one introduction commit."""
    reasons: list[TieBreakReasonDetail] = []
    for evidence in evidences:
        if evidence.determinate:
            continue
        if evidence.error is not None:
            reasons.append(
                TieBreakReasonDetail(
                    code=TieBreakReason.INTRODUCTION_ERROR,
                    paths=(evidence.adr.path,),
                    failure=evidence.error,
                )
            )
        elif not evidence.introductions:
            reasons.append(
                TieBreakReasonDetail(
                    code=TieBreakReason.NO_INTRODUCTION,
                    paths=(evidence.adr.path,),
                )
            )
        else:
            reasons.append(
                TieBreakReasonDetail(
                    code=TieBreakReason.MULTIPLE_INTRODUCTIONS,
                    paths=(evidence.adr.path,),
                    commits=tuple(
                        introduction.commit
                        for introduction in evidence.introductions
                    ),
                )
            )
    return tuple(reasons)


def _pairwise_ordering(
    reader: GitReader,
    paths: tuple[str, ...],
    evidence_by_path: dict[str, PathEvidence],
) -> tuple[
    dict[tuple[str, str], tuple[str | None, TieBreakReasonDetail]],
    list[str],
]:
    """Compare every path pair and collect the ordering decisions."""
    ordering: dict[
        tuple[str, str], tuple[str | None, TieBreakReasonDetail]
    ] = {}
    errors: list[str] = []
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
    return ordering, errors


def _total_order(
    paths: tuple[str, ...],
    ordering: dict[
        tuple[str, str], tuple[str | None, TieBreakReasonDetail]
    ],
) -> tuple[tuple[str, ...] | None, TieBreakReasonDetail | None]:
    """Return a total order, or the structured reason the pairs form a cycle.

    The three-or-more guard leaves only two paths here, where a cycle is
    impossible. Keep the total-order check as a defensive invariant for any
    future change that admits more paths.
    """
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
                return (
                    None,
                    TieBreakReasonDetail(
                        code=TieBreakReason.TOTAL_ORDER_FAILURE,
                        paths=(first, second),
                    ),
                )
    return tuple(order), None


def _compare_pair(
    reader: GitReader,
    first: PathEvidence,
    second: PathEvidence,
) -> tuple[str | None, TieBreakReasonDetail, str | None]:
    """Compare two ADR paths with ancestry, then same-commit title order.

    Author dates are evidence only. Returns the earlier path, a structured
    reason, and an optional Git error. A ``None`` earlier path means the pair
    is genuinely ambiguous or the commits are incomparable.
    """
    first_introduction = first.introductions[0]
    second_introduction = second.introductions[0]
    if first_introduction.commit == second_introduction.commit:
        return _compare_same_commit(
            first, second, first_introduction.commit
        )
    return _compare_distinct_commits(
        reader, first, second, first_introduction, second_introduction
    )


def _compare_same_commit(
    first: PathEvidence,
    second: PathEvidence,
    commit: str,
) -> tuple[str | None, TieBreakReasonDetail, str | None]:
    """Order two ADRs introduced in the same commit by their titles."""
    if first.title_error is not None:
        return (
            None,
            TieBreakReasonDetail(
                code=TieBreakReason.SAME_COMMIT_TITLE_ERROR,
                paths=(first.adr.path,),
                failure=first.title_error,
            ),
            first.title_error.detail,
        )
    if second.title_error is not None:
        return (
            None,
            TieBreakReasonDetail(
                code=TieBreakReason.SAME_COMMIT_TITLE_ERROR,
                paths=(second.adr.path,),
                failure=second.title_error,
            ),
            second.title_error.detail,
        )
    if not first.title_from_heading or not second.title_from_heading:
        return (
            None,
            TieBreakReasonDetail(
                code=TieBreakReason.SAME_COMMIT_TITLE_MISSING
            ),
            None,
        )
    first_key = first.title.casefold()
    second_key = second.title.casefold()
    if first_key == second_key:
        return (
            None,
            TieBreakReasonDetail(
                code=TieBreakReason.SAME_COMMIT_TITLE_DUPLICATE,
                commits=(commit,),
                titles=(first.title,),
            ),
            None,
        )
    if first_key < second_key:
        return (
            first.adr.path,
            TieBreakReasonDetail(
                code=TieBreakReason.SAME_COMMIT_TITLE_ORDER,
                commits=(commit,),
                titles=(first.title, second.title),
            ),
            None,
        )
    return (
        second.adr.path,
        TieBreakReasonDetail(
            code=TieBreakReason.SAME_COMMIT_TITLE_ORDER,
            commits=(commit,),
            titles=(second.title, first.title),
        ),
        None,
    )


def _compare_distinct_commits(
    reader: GitReader,
    first: PathEvidence,
    second: PathEvidence,
    first_introduction: IntroductionEvidence,
    second_introduction: IntroductionEvidence,
) -> tuple[str | None, TieBreakReasonDetail, str | None]:
    """Order two ADRs introduced in distinct commits by ancestry only.

    The canonical precedence rule uses introducing-PR and stack facts for
    incomparable commits. The sweep cannot recover those facts offline, so it
    reports the pair as unresolved and leaves the author dates as evidence.
    """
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
            TieBreakReasonDetail(
                code=TieBreakReason.COMPARISON_ERROR,
                failure=SweepFailure(
                    operation=SweepOperation.ANCESTRY,
                    detail=str(error),
                ),
            ),
            str(error),
        )

    if first_is_ancestor and second_is_ancestor:
        return (
            None,
            TieBreakReasonDetail(
                code=TieBreakReason.MUTUAL_ANCESTRY
            ),
            None,
        )
    if first_is_ancestor:
        return (
            first.adr.path,
            TieBreakReasonDetail(
                code=TieBreakReason.ANCESTOR_ORDER,
                commits=(
                    first_introduction.commit,
                    second_introduction.commit,
                ),
            ),
            None,
        )
    if second_is_ancestor:
        return (
            second.adr.path,
            TieBreakReasonDetail(
                code=TieBreakReason.ANCESTOR_ORDER,
                commits=(
                    second_introduction.commit,
                    first_introduction.commit,
                ),
            ),
            None,
        )
    return (
        None,
        TieBreakReasonDetail(
            code=TieBreakReason.INCOMPARABLE_COMMITS
        ),
        None,
    )
