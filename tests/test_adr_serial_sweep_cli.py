"""Unit tests for the sweep CLI's injectable reader and exit mapping."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import sys

import pytest

_SCRIPTS_DIRECTORY = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIRECTORY))

import adr_serial_sweep
import adr_serial_sweep_cli
from adr_serial_sweep_fake_support import commit_info, make_fake_reader

COMMIT = "3" * 40
INTRO = commit_info(COMMIT, "2026-11-20T00:00:00+00:00")
PATHS = (
    "docs/adrs/adr-0084-alpha.md",
    "docs/adrs/adr-0084-beta.md",
)


def _clean_reader(tmp_path: Path) -> object:
    """Return a reader with an empty namespace."""
    return make_fake_reader(tmp_path, refs={}, trees={})


def _collision_reader(tmp_path: Path) -> object:
    """Return a reader whose two paths collide on one serial."""
    return make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": COMMIT},
        trees={COMMIT: PATHS},
        introductions={(COMMIT, path): (INTRO,) for path in PATHS},
        files={
            (COMMIT, PATHS[0]): "# ADR 0084: Alpha\n",
            (COMMIT, PATHS[1]): "# ADR 0084: Beta\n",
        },
    )


def _error_reader(tmp_path: Path) -> object:
    """Return a reader whose collision evidence cannot be retrieved."""
    return make_fake_reader(
        tmp_path,
        refs={"refs/heads/main": COMMIT},
        trees={COMMIT: PATHS},
        introductions={(COMMIT, PATHS[0]): (INTRO,)},
        files={(COMMIT, PATHS[0]): "# ADR 0084: Alpha\n"},
        fail_introductions_for=PATHS[1],
    )


@pytest.mark.parametrize(
    ("reader_factory", "expected"),
    (
        (_clean_reader, adr_serial_sweep_cli.EXIT_CLEAN),
        (_collision_reader, adr_serial_sweep_cli.EXIT_COLLISION),
        (_error_reader, adr_serial_sweep_cli.EXIT_ERROR),
    ),
    ids=("clean", "collision", "error"),
)
def test_execute_returns_the_report_status(
    tmp_path: Path,
    reader_factory: Callable[[Path], object],
    expected: int,
) -> None:
    """A fake reader drives the documented 0, 1 and 2 status mapping."""
    reader = reader_factory(tmp_path)

    status = adr_serial_sweep_cli.execute(
        Path("."), reader_factory=lambda repository: reader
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

    assert status == adr_serial_sweep_cli.EXIT_ERROR
    assert "cannot open repository" in capsys.readouterr().err