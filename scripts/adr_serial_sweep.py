"""Orchestrate the ADR serial namespace sweep and re-export its public names.

The scan is deliberately split at a port: `sweep` depends only on the
`GitReader` protocol, so its ordering and tie-break rules can be exercised
with an in-memory reader. `adr_serial_sweep_git.CuprumGitReader` is the adapter
that runs read-only Git commands through cuprum. Ordering lives in
``adr_serial_sweep_order`` and text rendering in ``adr_serial_sweep_report``.

The domain reports a `SweepStatus`:

``SweepStatus.CLEAN``
    The visible namespace has no collision and every Git command succeeded.
``SweepStatus.COLLISION``
    At least one serial is held by two or more distinct ADR paths.
``SweepStatus.INCOMPLETE``
    The scan was incomplete because a Git command failed, or because a
    collision's ordering evidence could not be retrieved. This status takes
    precedence over ``SweepStatus.COLLISION`` so a caller never mistakes an
    incomplete scan for a complete one. The CLI maps these statuses to its
    documented process exit codes.

A shallow clone is not a failed scan: committed trees are still complete, so
the namespace inventory is valid, but introduction commits may be missing or
may be the shallow boundary. In that case the tie-break is reported as
unresolved rather than guessed, and the status remains
``SweepStatus.COLLISION`` when a collision exists.
"""

from __future__ import annotations

from adr_serial_sweep_model import (
    ADR_DIRECTORY,
    ADR_PATH_PATTERN,
    AdrHolder,
    AdrPath,
    Collision,
    CommitInfo,
    GitReader,
    IntroductionEvidence,
    PathEvidence,
    RefInventory,
    RefTip,
    SerialEntry,
    SweepError,
    SweepReport,
    SweepStatus,
    TieBreak,
    extract_adr_title,
    parse_adr_path,
)
from adr_serial_sweep_order import decide_tie_break, gather_evidence
from adr_serial_sweep_report import format_report

__all__ = (
    "ADR_DIRECTORY",
    "ADR_PATH_PATTERN",
    "AdrHolder",
    "AdrPath",
    "Collision",
    "CommitInfo",
    "GitReader",
    "IntroductionEvidence",
    "PathEvidence",
    "RefInventory",
    "RefTip",
    "SerialEntry",
    "SweepError",
    "SweepReport",
    "SweepStatus",
    "TieBreak",
    "extract_adr_title",
    "format_report",
    "parse_adr_path",
    "sweep",
)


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
    tips = _tips_with_detached_head(inventory)
    serials = _inventory_serials(reader, tips)
    commit_by_ref = {tip.ref: tip.commit for tip in tips}
    collisions, errors = _collisions(reader, serials, commit_by_ref, shallow)
    return SweepReport(
        repository=reader.root,
        inventory=inventory,
        serials=serials,
        collisions=collisions,
        warnings=_warnings(inventory, shallow),
        errors=tuple(dict.fromkeys(errors)),
        shallow=shallow,
    )


def _tips_with_detached_head(inventory: RefInventory) -> list[RefTip]:
    """Return the ref tips plus a detached HEAD when one is checked out."""
    tips = list(inventory.tips)
    if inventory.detached_head is not None:
        tips.append(RefTip(ref="HEAD", commit=inventory.detached_head))
    return tips


def _inventory_serials(
    reader: GitReader, tips: list[RefTip]
) -> tuple[SerialEntry, ...]:
    """Read each distinct tree once and group canonical paths by serial."""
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
    return tuple(
        SerialEntry(
            serial=serial,
            holders=tuple(
                sorted(holders, key=lambda holder: holder.adr.path)
            ),
        )
        for serial, holders in sorted(serial_holders.items())
    )


def _collisions(
    reader: GitReader,
    serials: tuple[SerialEntry, ...],
    commit_by_ref: dict[str, str],
    shallow: bool,
) -> tuple[tuple[Collision, ...], list[str]]:
    """Collect ordering evidence for every serial with distinct paths."""
    collisions: list[Collision] = []
    errors: list[str] = []
    for entry in serials:
        if not entry.is_collision:
            continue
        evidences: list[PathEvidence] = []
        for holder in entry.holders:
            evidence, evidence_errors = gather_evidence(
                reader, holder, commit_by_ref
            )
            evidences.append(evidence)
            errors.extend(evidence_errors)
        tie_break, tie_errors = decide_tie_break(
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
    return tuple(collisions), errors


def _warnings(inventory: RefInventory, shallow: bool) -> tuple[str, ...]:
    """Return the advisory warnings for the visible scan."""
    warnings: list[str] = []
    if inventory.remote_count == 0:
        warnings.append(
            "no remote-tracking refs are visible; fetch the configured "
            "remotes before relying on this result, which covers only refs "
            "visible to this checkout and may miss unconfigured forks or "
            "refs outside the configured refspecs"
        )
    if shallow:
        warnings.append(
            "history is shallow; introduction evidence may be incomplete "
            "(run git fetch --unshallow before relying on the tie-break)"
        )
    return tuple(warnings)