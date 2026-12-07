"""Unit tests for the sweep CLI's injectable reader and exit mapping."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys

import pytest

_SCRIPTS_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIRECTORY))

import adr_serial_sweep
import adr_serial_sweep_cli
from adr_serial_sweep_model import (
    AdrPath,
    Collision,
    PathEvidence,
    RefInventory,
    SweepReport,
    TieBreak,
)

INVENTORY = RefInventory(
    tips=(),
    detached_head=None,
    local_count=0,
    remote_count=0,
    remote_names=(),
)

CLEAN = SweepReport(
    repository=Path("."),
    inventory=INVENTORY,
    serials=(),
    collisions=(),
    warnings=(),
    errors=(),
    shallow=False,
)

ADR = AdrPath(
    serial=84,
    path="docs/adrs/adr-0084-alpha.md",
    slug="alpha",
)
COLLISION_REPORT = replace(
    CLEAN,
    collisions=(
        Collision(
            serial=84,
            paths=(
                PathEvidence(
                    adr=ADR,
                    refs=(),
                    introductions=(),
                    title="Alpha",
                ),
            ),
            tie_break=TieBreak(
                retain=None,
                renumber=(ADR.path,),
                reasons=("test collision",),
                ambiguous=True,
            ),
        ),
    ),
)
ERROR_REPORT = replace(CLEAN, errors=("git log failed",))


@pytest.mark.parametrize(
    ("report", "expected"),
    (
        (CLEAN, adr_serial_sweep.EXIT_CLEAN),
        (COLLISION_REPORT, adr_serial_sweep.EXIT_COLLISION),
        (ERROR_REPORT, adr_serial_sweep.EXIT_ERROR),
    ),
    ids=("clean", "collision", "error"),
)
def test_execute_returns_the_report_status(
    monkeypatch: pytest.MonkeyPatch,
    report: SweepReport,
    expected: int,
) -> None:
    """A fake reader drives the documented 0, 1 and 2 status mapping."""
    monkeypatch.setattr(adr_serial_sweep, "sweep", lambda reader: report)

    status = adr_serial_sweep_cli.execute(
        Path("."), reader_factory=lambda repository: object()
    )

    assert status == expected


def test_execute_maps_a_sweep_error_to_status_two(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A reader failure is an incomplete scan, not a clean one."""

    def failing_factory(repository: Path) -> object:
        """Raise a sweep error for every repository."""
        raise adr_serial_sweep.SweepError("cannot open repository")

    status = adr_serial_sweep_cli.execute(
        Path("."), reader_factory=failing_factory
    )

    assert status == adr_serial_sweep.EXIT_ERROR
    assert "cannot open repository" in capsys.readouterr().err