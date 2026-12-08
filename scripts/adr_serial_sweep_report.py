"""Deterministic text rendering for the ADR serial namespace sweep.

`format_report` renders a `SweepReport` from `adr_serial_sweep_model` as
stable, human-readable text. `adr_serial_sweep_cli` prints that output, and the
snapshot tests in `tests/test_adr_serial_sweep_report.py` pin its exact shape.
"""

from __future__ import annotations

from collections.abc import Sequence

from adr_serial_sweep_model import (
    Collision,
    PathEvidence,
    SerialEntry,
    SweepReport,
    SweepWarning,
    TieBreak,
    TieBreakReason,
    TieBreakReasonDetail,
)

#: Operator-facing text for each structured warning.
_WARNING_TEXT = {
    SweepWarning.NO_REMOTE_REFS: (
        "no remote-tracking refs are visible; fetch the configured "
        "remotes before relying on this result, which covers only refs "
        "visible to this checkout and may miss unconfigured forks or "
        "refs outside the configured refspecs"
    ),
    SweepWarning.SHALLOW_HISTORY: (
        "history is shallow; introduction evidence may be incomplete "
        "(run git fetch --unshallow before relying on the tie-break)"
    ),
}



def format_report(report: SweepReport) -> str:
    """Render a report as deterministic, human-readable text."""
    lines = _header_lines(report)
    lines.extend(_warning_lines(report.warnings))
    lines.append("")
    lines.append("serials:")
    lines.extend(_serial_lines(report.serials))
    lines.append("")
    lines.append("collisions:")
    lines.extend(_collision_lines(report.collisions))
    lines.append("")
    lines.append(_highest_line(report))
    lines.extend(_error_lines(report.errors))
    return "\n".join(lines)


def _header_lines(report: SweepReport) -> list[str]:
    """Return the report header before warnings and inventory."""
    inventory = report.inventory
    detached = "yes" if inventory.detached_head is not None else "no"
    remotes = (
        ", ".join(inventory.remote_names)
        if inventory.remote_names
        else "none"
    )
    return [
        "ADR serial namespace sweep",
        f"repository: {report.repository}",
        (
            f"refs scanned: {report.ref_count} "
            f"(local branches: {inventory.local_count}, "
            f"remote-tracking: {inventory.remote_count}, "
            f"detached HEAD: {detached})"
        ),
        f"remotes: {remotes}",
        f"history: {'shallow' if report.shallow else 'complete'}",
    ]


def _warning_lines(warnings: Sequence[SweepWarning]) -> list[str]:
    """Return the warning block, or nothing when there are no warnings."""
    if not warnings:
        return []
    return [
        "warnings:",
        *(f"  - {_WARNING_TEXT[warning]}" for warning in warnings),
    ]


def _serial_lines(serials: Sequence[SerialEntry]) -> list[str]:
    """Return the serial inventory block."""
    if not serials:
        return ["  (empty namespace)"]
    lines: list[str] = []
    for entry in serials:
        for index, holder in enumerate(entry.holders):
            if index == 0:
                lines.append(f"  {entry.serial:04d}  {holder.adr.path}")
            else:
                lines.append(f"        {holder.adr.path}")
            lines.append(f"        refs: {', '.join(holder.refs)}")
    return lines


def _collision_lines(collisions: Sequence[Collision]) -> list[str]:
    """Return the collision block, or the explicit none line."""
    if not collisions:
        return ["  none"]
    lines: list[str] = []
    for collision in collisions:
        lines.extend(_format_collision(collision))
    return lines


def _highest_line(report: SweepReport) -> str:
    """Return the highest-visible-serial summary line."""
    if report.highest_serial is None:
        return "highest visible serial: none (empty namespace)"
    return f"highest visible serial: {report.highest_serial:04d}"


def _error_lines(errors: Sequence[str]) -> list[str]:
    """Return the trailing errors block, or nothing when the scan was clean."""
    if not errors:
        return []
    return ["", "errors:", *(f"  - {error}" for error in errors)]


def _format_collision(collision: Collision) -> list[str]:
    """Render one collision and its tie-break evidence."""
    lines = [
        f"  {collision.serial:04d}: {len(collision.paths)} distinct ADR paths"
    ]
    for evidence in collision.paths:
        lines.extend(_format_evidence(evidence))
    lines.extend(_format_tie_break(collision.tie_break))
    return lines


def _format_evidence(evidence: PathEvidence) -> list[str]:
    """Render one path's holders, introduction evidence, and retrieval hints."""
    lines = [
        f"    {evidence.adr.path}",
        f"      refs: {', '.join(evidence.refs)}",
    ]
    lines.extend(_format_introduction(evidence))
    lines.extend(_format_title(evidence))
    lines.append(
        "      retrieve: git log --no-follow --diff-filter=A --no-renames "
        "--full-history --root --format='%H %aI %cI' <REF> -- "
        f"{evidence.adr.path}"
    )
    lines.append(
        "      merge check: git log --no-follow -m --diff-filter=A "
        "--no-renames --full-history --root --format='%H %aI %cI' <REF> -- "
        f"{evidence.adr.path}"
    )
    return lines


def _format_introduction(evidence: PathEvidence) -> list[str]:
    """Render the introduction-evidence lines for one path."""
    if evidence.error is not None:
        return [
            "      introduction: unavailable "
            f"({evidence.adr.path}: {evidence.error.detail})"
        ]
    if not evidence.introductions:
        return [
            "      introduction: not determinable from the visible history"
        ]
    if len(evidence.introductions) == 1:
        introduction = evidence.introductions[0]
        return [
            f"      introduction: {introduction.commit} "
            f"{introduction.author_datetime.isoformat()} "
            f"(author date; seen on {', '.join(introduction.refs)})"
        ]
    lines = [
        "      introduction: multiple additions visible; evidence is "
        "ambiguous"
    ]
    lines.extend(
        f"        - {introduction.commit} "
        f"{introduction.author_datetime.isoformat()} "
        f"(seen on {', '.join(introduction.refs)})"
        for introduction in evidence.introductions
    )
    return lines


def _format_title(evidence: PathEvidence) -> list[str]:
    """Render a missing or unreadable title note, when applicable."""
    if evidence.title_error is not None:
        return [
            "      title: unavailable "
            f"({evidence.title_error.detail})"
        ]
    if not evidence.title_from_heading:
        return ["      title: not determinable (no level-one heading)"]
    return []


def _format_tie_break(tie_break: TieBreak) -> list[str]:
    """Render the resolved or unresolved tie-break result."""
    if tie_break.ambiguous:
        return [
            "    tie-break: unresolved",
            *(
                f"      reason: {_tie_break_reason_text(reason)}"
                for reason in tie_break.reasons
            ),
            (
                "      action: resolve the order by hand before publication; "
                "the sweep does not renumber files"
            ),
        ]
    return [
        f"    tie-break: {tie_break.retain} is earlier",
        *(
            f"      reason: {_tie_break_reason_text(reason)}"
            for reason in tie_break.reasons
        ),
        f"      retain: {tie_break.retain}",
        f"      renumber: {', '.join(tie_break.renumber)}",
    ]


def _tie_break_reason_text(reason: TieBreakReasonDetail) -> str:
    """Render one structured tie-break reason.

    Raises
    ------
    AssertionError
        If the domain adds a reason code without a renderer mapping.
    """
    try:
        renderer = _TIE_BREAK_RENDERERS[reason.code]
    except KeyError as error:
        raise AssertionError(
            f"unmapped tie-break reason: {reason.code!r}"
        ) from error
    body = renderer(reason)
    if reason.pair_paths:
        return (
            f"{reason.pair_paths[0]} and {reason.pair_paths[1]}: {body}"
        )
    return body


def _render_shallow_history(reason: TieBreakReasonDetail) -> str:
    """Render the shallow-history reason."""
    return (
        "the repository has a shallow history, so introduction "
        "commits are incomplete; run git fetch --unshallow and "
        "repeat the sweep"
    )


def _render_introduction_error(reason: TieBreakReasonDetail) -> str:
    """Render a recorded introduction lookup failure."""
    detail = reason.failure.detail if reason.failure is not None else ""
    return f"{reason.paths[0]}: {detail}"


def _render_no_introduction(reason: TieBreakReasonDetail) -> str:
    """Render a path with no visible introduction commit."""
    return f"{reason.paths[0]}: no introduction commit is visible"


def _render_multiple_introductions(reason: TieBreakReasonDetail) -> str:
    """Render a path with more than one visible introduction commit."""
    commits = ", ".join(reason.commits)
    return (
        f"{reason.paths[0]}: multiple introduction commits are "
        f"visible ({commits})"
    )


def _render_maintainer_choice(reason: TieBreakReasonDetail) -> str:
    """Render the three-or-more maintainer decision."""
    return (
        "three or more ADR paths share this serial; the naming "
        "convention requires maintainers to choose the retained "
        "document"
    )


def _render_same_commit_title_error(reason: TieBreakReasonDetail) -> str:
    """Render a failed same-commit title read."""
    detail = reason.failure.detail if reason.failure is not None else ""
    return f"cannot read the title of {reason.paths[0]}: {detail}"


def _render_same_commit_title_missing(reason: TieBreakReasonDetail) -> str:
    """Render a missing same-commit title heading."""
    return (
        "one or both paths have no level-one title heading; the title "
        "tie-break cannot order them"
    )


def _render_same_commit_title_duplicate(reason: TieBreakReasonDetail) -> str:
    """Render duplicate same-commit titles."""
    return (
        f"both paths were introduced in {reason.commits[0]} with the "
        f"same title {reason.titles[0]!r}; the title tie-break cannot "
        "order them"
    )


def _render_same_commit_title_order(reason: TieBreakReasonDetail) -> str:
    """Render the same-commit title order."""
    return (
        f"both paths were introduced in {reason.commits[0]}; title "
        f"{reason.titles[0]!r} sorts before {reason.titles[1]!r}"
    )


def _render_ancestor_order(reason: TieBreakReasonDetail) -> str:
    """Render an ancestry decision."""
    return (
        f"introduction commit {reason.commits[0]} is an ancestor of "
        f"{reason.commits[1]}"
    )


def _render_incomparable_commits(reason: TieBreakReasonDetail) -> str:
    """Render incomparable introduction commits."""
    return (
        "the introduction commits are incomparable; the canonical "
        "precedence rule requires introducing-PR or stack facts, which "
        "the sweep cannot recover offline (author dates are reported as "
        "evidence only)"
    )


def _render_mutual_ancestry(reason: TieBreakReasonDetail) -> str:
    """Render the impossible mutual-ancestry outcome."""
    return "each introduction commit is an ancestor of the other"


def _render_comparison_error(reason: TieBreakReasonDetail) -> str:
    """Render a failed ancestry comparison."""
    detail = reason.failure.detail if reason.failure is not None else ""
    return f"cannot compare introduction commits: {detail}"


def _render_total_order_failure(reason: TieBreakReasonDetail) -> str:
    """Render a failure to form a total order."""
    return (
        f"{reason.paths[0]} and {reason.paths[1]} are not totally "
        "ordered by the available ancestry and title evidence"
    )


#: One renderer per structured tie-break reason code.
_TIE_BREAK_RENDERERS = {
    TieBreakReason.SHALLOW_HISTORY: _render_shallow_history,
    TieBreakReason.INTRODUCTION_ERROR: _render_introduction_error,
    TieBreakReason.NO_INTRODUCTION: _render_no_introduction,
    TieBreakReason.MULTIPLE_INTRODUCTIONS: _render_multiple_introductions,
    TieBreakReason.MAINTAINER_CHOICE: _render_maintainer_choice,
    TieBreakReason.SAME_COMMIT_TITLE_ERROR: _render_same_commit_title_error,
    TieBreakReason.SAME_COMMIT_TITLE_MISSING: _render_same_commit_title_missing,
    TieBreakReason.SAME_COMMIT_TITLE_DUPLICATE: (
        _render_same_commit_title_duplicate
    ),
    TieBreakReason.SAME_COMMIT_TITLE_ORDER: _render_same_commit_title_order,
    TieBreakReason.ANCESTOR_ORDER: _render_ancestor_order,
    TieBreakReason.INCOMPARABLE_COMMITS: _render_incomparable_commits,
    TieBreakReason.MUTUAL_ANCESTRY: _render_mutual_ancestry,
    TieBreakReason.COMPARISON_ERROR: _render_comparison_error,
    TieBreakReason.TOTAL_ORDER_FAILURE: _render_total_order_failure,
}
