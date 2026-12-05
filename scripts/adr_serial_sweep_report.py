"""Deterministic text rendering for the ADR serial namespace sweep."""

from __future__ import annotations

from adr_serial_sweep_model import Collision, SweepReport


def format_report(report: SweepReport) -> str:
    """Render a report as deterministic, human-readable text."""
    inventory = report.inventory
    detached = "yes" if inventory.detached_head is not None else "no"
    remotes = ", ".join(inventory.remote_names) if inventory.remote_names else "none"
    lines = [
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
        elif not evidence.title_from_heading:
            lines.append(
                "      title: not determinable (no level-one heading)"
            )
        lines.append(
            "      retrieve: git log --diff-filter=A --no-renames "
            "--full-history --format='%H %aI %cI' <REF> -- "
            f"{evidence.adr.path}"
        )
        lines.append(
            "      merge check: git log -m --diff-filter=A --no-renames "
            "--full-history --format='%H %aI %cI' <REF> -- "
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